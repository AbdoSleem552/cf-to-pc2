from __future__ import annotations

import asyncio
import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import aiohttp

from ..config import ModelProfile, resolve_gemini_api_key, resolve_model_api_key
from .client import ChatEventCallback
from .code_extract import extract_json_object, extract_python_code

_LIVE_JSON_PROMPTS = frozenset({"detect_problem_type", "extract_pdf_statement"})
_LIVE_SINGLE_CODE_PROMPTS = frozenset({"generate_tests_standard", "update_generator"})
_LIVE_DUAL_CODE_PROMPTS = frozenset(
    {"custom_checker", "interactive_validator", "communication_runner", "output_only"}
)
_LIVE_STRUCTURED_PROMPTS = (
    _LIVE_JSON_PROMPTS | _LIVE_SINGLE_CODE_PROMPTS | _LIVE_DUAL_CODE_PROMPTS
)


@dataclass(slots=True)
class ModelRequest:
    """Normalized prompt execution request passed to any `ModelBackend` adapter."""

    prompt_name: str
    system_instructions: str
    user_message: str
    profile: ModelProfile
    api_key: str = ""
    workspace_dir: Path | None = None
    allow_write: bool = False
    max_api_retries: int = 20
    on_token: Callable[[str], None] | None = None
    on_tool_call: Callable[[str, Any], None] | None = None
    on_chat_event: ChatEventCallback | None = None


def _emit_text_chunk(req: ModelRequest, text: str, chunks: list[str]) -> None:
    if not text:
        return
    chunks.append(text)
    if req.on_token is not None:
        req.on_token(text)
    if req.on_chat_event is not None:
        req.on_chat_event("model", text, True)


def _emit_thought_chunk(req: ModelRequest, text: str) -> None:
    if text and req.on_chat_event is not None:
        req.on_chat_event("thought", text, True)


def _build_thinking_config(types_mod: Any, raw_level: str) -> Any | None:
    clean = raw_level.strip().upper()
    if not clean:
        return None
    enum_cls = getattr(types_mod, "ThinkingLevel", None)
    level_val: Any = clean
    if enum_cls is not None:
        try:
            level_val = enum_cls(clean)
        except ValueError:
            level_val = clean
    return types_mod.ThinkingConfig(thinking_level=level_val)


def is_live_interaction_done(
    server_content: Any,
    interaction_status_enum: Any | None = None,
) -> bool:
    """Return True when a Gemini Live turn (and background thinking) has finished."""
    status = getattr(server_content, "interaction_status", None)
    if status is not None and interaction_status_enum is not None:
        unspec = getattr(
            interaction_status_enum, "INTERACTION_STATUS_UNSPECIFIED", None
        )
        idle = getattr(interaction_status_enum, "IDLE", None)
        if status != unspec:
            return bool(status == idle)
    elif status is not None:
        status_name = str(getattr(status, "name", status)).upper()
        if status_name and status_name != "INTERACTION_STATUS_UNSPECIFIED":
            return status_name == "IDLE"
    return bool(getattr(server_content, "turn_complete", False))


class ModelBackend(ABC):
    """Abstract adapter interface separating each model protocol's transport."""

    name: str
    label: str
    description: str
    supports_tools: bool = False

    @abstractmethod
    async def generate(self, req: ModelRequest) -> str:
        """Execute a single prompt turn against this backend and return final text."""


class AntigravityBackend(ModelBackend):
    """Local Google Antigravity harness adapter with workspace & tool support."""

    name = "antigravity"
    label = "Antigravity Agent (Workspace Tools)"
    description = "Runs Gemini models through the Antigravity harness with local file reading/editing tools."
    supports_tools = True

    async def generate(self, req: ModelRequest) -> str:
        try:
            from google.antigravity import Agent, CapabilitiesConfig, LocalAgentConfig
            from google.antigravity.types import (
                ModelAPIRetryConfig,
                ModelOutputRetryConfig,
                RetryConfig,
                Text,
                Thought,
                ToolCall,
                ToolResult,
            )
        except ImportError as exc:
            raise RuntimeError(
                "google-antigravity SDK is not installed in this Python environment. "
                "Install it with: pip install google-antigravity"
            ) from exc

        cfg = LocalAgentConfig(
            api_key=req.api_key,
            model=req.profile.model_id,
            retry_config=RetryConfig(
                api_retry=ModelAPIRetryConfig(
                    max_retries=req.max_api_retries,
                    initial_sleep_duration_ms=2000,
                    exponential_multiplier=2.0,
                    jitter_range=0.25,
                ),
                model_output_retry=ModelOutputRetryConfig(max_retries=5),
            ),
            system_instructions=req.system_instructions,
            capabilities=CapabilitiesConfig() if req.allow_write else None,
            workspaces=[str(req.workspace_dir)] if req.workspace_dir is not None else None,
        )

        chunks: list[str] = []
        async with Agent(cfg) as agent:
            response = await agent.chat(req.user_message)
            async for chunk in response.chunks:
                if isinstance(chunk, Text):
                    _emit_text_chunk(req, chunk.text, chunks)
                elif isinstance(chunk, Thought):
                    _emit_thought_chunk(req, chunk.text)
                elif isinstance(chunk, ToolCall):
                    if req.on_tool_call is not None:
                        req.on_tool_call(str(chunk.name), chunk.args)
                    if req.on_chat_event is not None:
                        args_str = json.dumps(chunk.args, ensure_ascii=False)
                        req.on_chat_event("tool", f"Call {chunk.name}({args_str})", False)
                elif isinstance(chunk, ToolResult) and req.on_chat_event is not None:
                    detail = f"Error: {chunk.error}" if chunk.error else str(chunk.result)
                    if len(detail) > 400:
                        detail = detail[:400] + "..."
                    req.on_chat_event("tool", f"Result {chunk.name}: {detail}", False)
        return "".join(chunks)


class _StructuredLiveStreamFilter:
    """Route any conversational intro spoken before `{` or fenced/python code into thought trace."""

    _CODE_LINE_RE = re.compile(
        r"(?:^|\n)[ \t]*(?:import\s+\w+|from\s+\w+\s+import|def\s+\w+|#!/)"
    )

    def __init__(self, req: ModelRequest, out_chunks: list[str]) -> None:
        self.req = req
        self.out_chunks = out_chunks
        self.structured = req.prompt_name in _LIVE_STRUCTURED_PROMPTS
        self.json_only = req.prompt_name in _LIVE_JSON_PROMPTS
        self.started = not self.structured
        self._lead_buf: list[str] = []

    def _find_structure_start(self, buf: str) -> int:
        candidates: list[int] = []
        fence_idx = buf.find("```")
        if fence_idx != -1:
            candidates.append(fence_idx)
        if self.json_only:
            brace_idx = buf.find("{")
            if brace_idx != -1:
                candidates.append(brace_idx)
        else:
            m = self._CODE_LINE_RE.search(buf)
            if m is not None:
                start_idx = m.start() + (1 if buf[m.start() : m.start() + 1] == "\n" else 0)
                candidates.append(start_idx)
        return min(candidates) if candidates else -1

    def push(self, text: str) -> None:
        if not text:
            return
        if self.started:
            _emit_text_chunk(self.req, text, self.out_chunks)
            return

        self._lead_buf.append(text)
        joined = "".join(self._lead_buf)
        start_idx = self._find_structure_start(joined)
        if start_idx == -1:
            return

        self.started = True
        preamble = joined[:start_idx]
        structured_tail = joined[start_idx:]
        if preamble.strip():
            _emit_thought_chunk(self.req, preamble)
        self._lead_buf.clear()
        if structured_tail:
            _emit_text_chunk(self.req, structured_tail, self.out_chunks)

    def flush(self) -> None:
        if not self.started and self._lead_buf:
            leftover = "".join(self._lead_buf)
            self._lead_buf.clear()
            self.started = True
            _emit_text_chunk(self.req, leftover, self.out_chunks)


def _needs_live_continuation(raw_text: str, prompt_name: str) -> bool:
    """Return True when a structured Live response looks cut off mid-JSON or mid-code."""
    stripped = raw_text.strip()
    if not stripped or prompt_name not in _LIVE_STRUCTURED_PROMPTS:
        return False

    if prompt_name in _LIVE_JSON_PROMPTS:
        try:
            extract_json_object(stripped)
            return False
        except (ValueError, TypeError, json.JSONDecodeError):
            return True

    if stripped.count("```") % 2 == 1:
        return True

    closed_blocks = re.findall(r"```[^\n]*\n.*?```", stripped, flags=re.DOTALL)
    if prompt_name in _LIVE_DUAL_CODE_PROMPTS:
        return len(closed_blocks) < 2

    try:
        extract_python_code(stripped)
        return False
    except ValueError:
        return True


async def _receive_live_turn(
    req: ModelRequest,
    session: Any,
    types_mod: Any,
    stream_filter: _StructuredLiveStreamFilter,
) -> int:
    """Consume one complete server turn (and any background thinking) and return chars emitted."""
    before_len = sum(len(c) for c in stream_filter.out_chunks)
    async for response in session.receive():
        server_content = getattr(response, "server_content", None)
        if server_content is None:
            continue

        model_turn = getattr(server_content, "model_turn", None)
        if model_turn is not None:
            for part in getattr(model_turn, "parts", None) or []:
                if getattr(part, "thought", False) and getattr(part, "text", None):
                    _emit_thought_chunk(req, str(part.text))

        out_tx = getattr(server_content, "output_transcription", None)
        out_text = getattr(out_tx, "text", None) if out_tx is not None else None
        if out_text:
            stream_filter.push(str(out_text))

        if is_live_interaction_done(server_content, types_mod.InteractionStatus):
            break
    return sum(len(c) for c in stream_filter.out_chunks) - before_len


class GeminiLiveBackend(ModelBackend):
    """Google Gemini Live WebSocket (`v1beta`) adapter with audio transcription & thinking."""

    name = "genai_live"
    label = "Google Gemini Live (v1beta WebSocket)"
    description = "Streams text output via output_audio_transcription over google.genai aio.live.connect."
    supports_tools = False

    async def generate(self, req: ModelRequest) -> str:
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise RuntimeError(
                "google-genai SDK is not installed in this Python environment. "
                "Install it with: pip install google-genai"
            ) from exc

        api_version = req.profile.api_version.strip() or "v1beta"
        client = genai.Client(
            api_key=req.api_key,
            http_options={"api_version": api_version},
        )

        config_kwargs: dict[str, Any] = {
            "response_modalities": ["AUDIO"],
            "output_audio_transcription": types.AudioTranscriptionConfig(),
        }
        # gemini-3.8-live does not accept thinking_config on session setup
        if req.profile.model_id.strip().lower() != "gemini-3.8-live":
            thinking_cfg = _build_thinking_config(types, req.profile.thinking_level)
            if thinking_cfg is not None:
                config_kwargs["thinking_config"] = thinking_cfg

        sys_text = req.system_instructions.strip()
        if req.prompt_name in _LIVE_STRUCTURED_PROMPTS:
            if req.prompt_name in _LIVE_JSON_PROMPTS:
                live_rule = (
                    "\n\n[LIVE OUTPUT RULE]\n"
                    "Output ONLY the raw JSON object directly from the first token. "
                    "Do NOT speak greetings, filler sentences, or commentary."
                )
            else:
                live_rule = (
                    "\n\n[LIVE OUTPUT RULE]\n"
                    "Output ONLY a concise fenced ```python ... ``` code block directly from the first token. "
                    "Omit docstrings and long comments so the entire script completes cleanly in one turn. "
                    "Do NOT speak greetings, UI labels, or commentary."
                )
            sys_text = f"{sys_text}{live_rule}" if sys_text else live_rule.strip()
        if sys_text:
            config_kwargs["system_instruction"] = types.Content(
                parts=[types.Part(text=sys_text)]
            )
        live_config = types.LiveConnectConfig(**config_kwargs)

        chunks: list[str] = []
        stream_filter = _StructuredLiveStreamFilter(req, chunks)
        async with client.aio.live.connect(
            model=req.profile.model_id,
            config=live_config,
        ) as session:
            await session.send_client_content(
                turns=types.Content(
                    role="user",
                    parts=[types.Part(text=req.user_message)],
                ),
                turn_complete=True,
            )
            await _receive_live_turn(req, session, types, stream_filter)

            if req.prompt_name in _LIVE_STRUCTURED_PROMPTS:
                for _hop in range(5):
                    stream_filter.flush()
                    cur_text = "".join(chunks)
                    if not _needs_live_continuation(cur_text, req.prompt_name):
                        break
                    tail_ctx = cur_text[-200:].strip()
                    await session.send_client_content(
                        turns=types.Content(
                            role="user",
                            parts=[
                                types.Part(
                                    text=(
                                        "Your previous output was cut off before completing valid "
                                        f"JSON/code. It ended with:\n{tail_ctx}\n\n"
                                        "Continue immediately from the exact character where you stopped "
                                        "until the closing brace or closing ``` fence. Do not repeat "
                                        "earlier text or add commentary."
                                    )
                                )
                            ],
                        ),
                        turn_complete=True,
                    )
                    gained = await _receive_live_turn(req, session, types, stream_filter)
                    if gained <= 0 and stream_filter.started:
                        break

            stream_filter.flush()

        return "".join(chunks)


async def _consume_interactions_stream(req: ModelRequest, stream: Any, chunks: list[str]) -> None:
    async for event in stream:
        ev_type = str(getattr(event, "event_type", "") or "")
        if ev_type == "step.delta":
            delta = getattr(event, "delta", None)
            delta_type = str(getattr(delta, "type", "") or "")
            if delta_type == "text":
                text_val = getattr(delta, "text", None)
                if text_val:
                    _emit_text_chunk(req, str(text_val), chunks)
            elif delta_type == "thought_summary":
                thought_content = getattr(delta, "content", None)
                thought_text = (
                    getattr(thought_content, "text", None)
                    if thought_content is not None
                    else None
                )
                if thought_text:
                    _emit_thought_chunk(req, str(thought_text))
        elif ev_type == "interaction.completed":
            interaction = getattr(event, "interaction", None)
            status = str(getattr(interaction, "status", "") or "").lower()
            if status != "requires_continuation":
                break
        elif ev_type in {"error", "interaction.failed"}:
            err_obj = getattr(event, "error", None) or getattr(
                getattr(event, "interaction", None), "error", None
            )
            raise RuntimeError(f"Interactions API error: {err_obj or event}")


class GeminiStandardBackend(ModelBackend):
    """Google GenAI Interactions API (`client.aio.interactions.create`) streaming adapter."""

    name = "genai_standard"
    label = "Google Gemini Interactions API (Streaming)"
    description = "Direct text & reasoning streaming via google.genai Interactions API."
    supports_tools = False

    async def generate(self, req: ModelRequest) -> str:
        try:
            from google import genai
        except ImportError as exc:
            raise RuntimeError(
                "google-genai SDK is not installed in this Python environment. "
                "Install it with: pip install google-genai"
            ) from exc

        client_kwargs: dict[str, Any] = {"api_key": req.api_key}
        api_version = req.profile.api_version.strip()
        if api_version:
            client_kwargs["http_options"] = {"api_version": api_version}
        client = genai.Client(**client_kwargs)

        create_kwargs: dict[str, Any] = {
            "model": req.profile.model_id,
            "input": req.user_message,
            "stream": True,
            "store": False,
        }
        if req.system_instructions.strip():
            create_kwargs["system_instruction"] = req.system_instructions
        thinking_level = req.profile.thinking_level.strip().lower()
        if thinking_level:
            create_kwargs["generation_config"] = {"thinking_level": thinking_level}

        chunks: list[str] = []
        stream = await client.aio.interactions.create(**create_kwargs)
        if hasattr(stream, "__aenter__"):
            async with stream:
                await _consume_interactions_stream(req, stream, chunks)
        else:
            await _consume_interactions_stream(req, stream, chunks)
        return "".join(chunks)


def _extract_openai_message_text(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("OpenAI-compatible endpoint returned no choices.")
    first = choices[0]
    message = first.get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        return "".join(parts)
    if first.get("text"):
        return str(first["text"])
    return ""


class OpenAICompatibleBackend(ModelBackend):
    """Generic HTTP JSON `/chat/completions` adapter for OpenAI, Ollama, vLLM, OpenRouter, etc."""

    name = "openai_compatible"
    label = "OpenAI-Compatible HTTP (External / Local)"
    description = "Connects to any OpenAI-compatible /v1/chat/completions endpoint via aiohttp."
    supports_tools = False

    async def generate(self, req: ModelRequest) -> str:
        raw_base = (req.profile.base_url or "https://api.openai.com/v1").strip().rstrip("/")
        url = raw_base if raw_base.endswith("/chat/completions") else f"{raw_base}/chat/completions"

        messages: list[dict[str, str]] = []
        if req.system_instructions.strip():
            messages.append({"role": "system", "content": req.system_instructions})
        messages.append({"role": "user", "content": req.user_message})

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if req.api_key:
            headers["Authorization"] = f"Bearer {req.api_key}"

        body: dict[str, Any] = {
            "model": req.profile.model_id,
            "messages": messages,
            "stream": False,
        }

        timeout = aiohttp.ClientTimeout(total=180)
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.post(url, headers=headers, json=body) as resp,
        ):
                raw_text = await resp.text()
                if resp.status >= 400:
                    raise RuntimeError(
                        f"HTTP {resp.status} from {url}: {raw_text[:400]}"
                    )
                payload = json.loads(raw_text)

        reply_text = _extract_openai_message_text(payload)
        chunks: list[str] = []
        _emit_text_chunk(req, reply_text, chunks)
        return "".join(chunks)


_BACKENDS: dict[str, ModelBackend] = {}


def register_backend(backend: ModelBackend) -> None:
    """Register or override a named `ModelBackend` adapter in the global registry."""
    _BACKENDS[backend.name] = backend


def get_backend(name: str) -> ModelBackend:
    """Return a registered `ModelBackend` adapter by protocol name."""
    key = name.strip()
    if key not in _BACKENDS:
        available = ", ".join(sorted(_BACKENDS))
        raise ValueError(
            f"Unknown model backend {name!r}. Registered backends: {available}"
        )
    return _BACKENDS[key]


def list_backends() -> list[ModelBackend]:
    """Return all registered `ModelBackend` adapters."""
    return list(_BACKENDS.values())


for _builtin_backend in (
    AntigravityBackend(),
    GeminiLiveBackend(),
    GeminiStandardBackend(),
    OpenAICompatibleBackend(),
):
    register_backend(_builtin_backend)


async def list_google_models(
    api_key: str | None = None,
    *,
    api_version: str = "v1beta",
    config_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Fetch available models from the Google Gemini API and classify Live vs Standard."""
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError(
            "google-genai SDK is not installed in this Python environment. "
            "Install it with: pip install google-genai"
        ) from exc

    resolved_key = resolve_gemini_api_key(api_key, config_path=config_path)
    client = genai.Client(
        api_key=resolved_key,
        http_options={"api_version": api_version},
    )
    pager = await client.aio.models.list()
    results: list[dict[str, Any]] = []
    async for model in pager:
        raw_name = str(getattr(model, "name", "") or "").strip()
        if not raw_name:
            continue
        model_id = raw_name.removeprefix("models/")
        display_name = str(getattr(model, "display_name", "") or model_id).strip()
        description = str(getattr(model, "description", "") or "").strip()
        actions = [str(a) for a in (getattr(model, "supported_actions", None) or [])]
        is_live = (
            "bidiGenerateContent" in actions
            or "live" in model_id.lower()
        )
        results.append(
            {
                "id": model_id,
                "name": display_name,
                "description": description,
                "supported_actions": actions,
                "recommended_backend": "genai_live" if is_live else "genai_standard",
                "api_version": api_version if is_live else "",
                "thinking_level": "MEDIUM" if is_live else "",
            }
        )
    results.sort(key=lambda item: (0 if "live" in item["id"].lower() else 1, item["id"]))
    return results


async def test_model_profile(
    profile: ModelProfile,
    *,
    api_key: str | None = None,
    config_path: Path | None = None,
    timeout_s: float = 35.0,
) -> dict[str, Any]:
    """Run a lightweight connectivity check against a `ModelProfile` using its adapter."""
    resolved_key = resolve_model_api_key(
        profile, explicit_key=api_key, config_path=config_path
    )
    backend = get_backend(profile.backend)
    req = ModelRequest(
        prompt_name="connectivity_test",
        system_instructions="You are a concise assistant. Reply with OK.",
        user_message="Reply with exactly OK.",
        profile=profile,
        api_key=resolved_key,
        max_api_retries=1,
    )
    t0 = time.monotonic()
    reply = await asyncio.wait_for(backend.generate(req), timeout=timeout_s)
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "backend": backend.name,
        "model_id": profile.model_id,
        "reply": reply.strip(),
        "elapsed_ms": elapsed_ms,
    }
