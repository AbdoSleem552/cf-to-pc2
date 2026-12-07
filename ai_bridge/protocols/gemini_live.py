from __future__ import annotations

import json
import re
from typing import Any

from ..base import ModelBackend, ModelRequest, emit_text_chunk, emit_thought_chunk
from ..code_extract import extract_json_object, extract_python_code

_LIVE_JSON_PROMPTS = frozenset({"detect_problem_type", "extract_pdf_statement"})
_LIVE_SINGLE_CODE_PROMPTS = frozenset({"generate_tests_standard", "update_generator"})
_LIVE_DUAL_CODE_PROMPTS = frozenset(
    {"custom_checker", "interactive_validator", "communication_runner", "output_only"}
)
_LIVE_STRUCTURED_PROMPTS = (
    _LIVE_JSON_PROMPTS | _LIVE_SINGLE_CODE_PROMPTS | _LIVE_DUAL_CODE_PROMPTS
)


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
            emit_text_chunk(self.req, text, self.out_chunks)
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
            emit_thought_chunk(self.req, preamble)
        self._lead_buf.clear()
        if structured_tail:
            emit_text_chunk(self.req, structured_tail, self.out_chunks)

    def flush(self) -> None:
        if not self.started and self._lead_buf:
            leftover = "".join(self._lead_buf)
            self._lead_buf.clear()
            self.started = True
            emit_text_chunk(self.req, leftover, self.out_chunks)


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
                    emit_thought_chunk(req, str(part.text))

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
    is_live = True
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
