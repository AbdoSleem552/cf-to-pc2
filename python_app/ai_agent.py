from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import load_config, resolve_gemini_api_key, resolve_gemini_model
from .dumper import PipelineStep, ProblemContext, SkipStep

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

ChatEventCallback = Callable[[str, str, bool], None]  # (role, text, append_to_last)

_TRANSIENT_BUSY_MARKERS = (
    "429",
    "502",
    "503",
    "504",
    "busy",
    "resource_exhausted",
    "resource exhausted",
    "rate limit",
    "rate_limit",
    "quota",
    "overload",
    "overloaded",
    "capacity",
    "unavailable",
    "try again",
    "too many requests",
    "temporarily",
    "timeout",
    "timed out",
    "connection reset",
    "broken pipe",
    "internal error",
)


def list_prompts(prompts_dir: Path | None = None) -> list[str]:
    root = prompts_dir or PROMPTS_DIR
    if not root.exists():
        return []
    return sorted(
        p.stem
        for p in root.iterdir()
        if p.is_file()
        and p.suffix.lower() in {".md", ".txt"}
        and p.name.lower() != "readme.md"
    )


def load_prompt(prompt_name: str, prompts_dir: Path | None = None) -> str:
    root = prompts_dir or PROMPTS_DIR
    clean = prompt_name.strip()
    if not clean:
        raise ValueError("Prompt name must not be empty.")

    candidates = [
        root / clean,
        root / f"{clean}.md",
        root / f"{clean}.txt",
    ]
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")

    available = ", ".join(list_prompts(root)) or "(none)"
    raise FileNotFoundError(
        f"Prompt {prompt_name!r} not found in {root}. Available prompts: {available}"
    )


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw model output (supports fenced code blocks)."""
    text = raw_text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise TypeError("Expected JSON object in AI response.")
    return parsed


def is_transient_busy_error(exc: BaseException) -> bool:
    """Return True when an exception looks like a busy/rate-limit/transient error."""
    parts = [type(exc).__name__, str(exc)]
    cause = getattr(exc, "__cause__", None)
    if cause is not None:
        parts.extend([type(cause).__name__, str(cause)])
    combined = " ".join(parts).lower()
    return any(marker in combined for marker in _TRANSIENT_BUSY_MARKERS)


async def run_prompt_with_agent(
    prompt_name: str,
    user_message: str,
    *,
    workspace_dir: Path | None = None,
    api_key: str | None = None,
    model: str | None = None,
    allow_write: bool = False,
    prompts_dir: Path | None = None,
    max_api_retries: int | None = None,
    busy_retry_attempts: int | None = None,
    busy_retry_initial_delay_s: float | None = None,
    on_token: Callable[[str], None] | None = None,
    on_tool_call: Callable[[str, Any], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> str:
    """Run any prompt from `prompts/` via the Antigravity SDK with busy-model retries & streaming."""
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

    cfg = load_config()
    system_instructions = load_prompt(prompt_name, prompts_dir=prompts_dir)
    key = resolve_gemini_api_key(api_key)
    selected_model = resolve_gemini_model(model)

    sdk_retries = (
        max_api_retries if max_api_retries is not None else cfg.ai_max_api_retries
    )
    outer_attempts = max(
        1,
        busy_retry_attempts
        if busy_retry_attempts is not None
        else cfg.ai_busy_retry_attempts,
    )
    base_delay = max(
        0.5,
        busy_retry_initial_delay_s
        if busy_retry_initial_delay_s is not None
        else cfg.ai_busy_retry_initial_delay_s,
    )

    config = LocalAgentConfig(
        api_key=key,
        model=selected_model,
        retry_config=RetryConfig(
            api_retry=ModelAPIRetryConfig(
                max_retries=sdk_retries,
                initial_sleep_duration_ms=2000,
                exponential_multiplier=2.0,
                jitter_range=0.25,
            ),
            model_output_retry=ModelOutputRetryConfig(max_retries=5),
        ),
        system_instructions=system_instructions,
        capabilities=CapabilitiesConfig() if allow_write else None,
        workspaces=[str(workspace_dir)] if workspace_dir is not None else None,
    )

    if on_chat_event:
        preview = (
            user_message
            if len(user_message) <= 600
            else user_message[:600] + "\n... [truncated]"
        )
        on_chat_event(
            "prompt",
            f"[System: prompts/{prompt_name}.md | Model: {selected_model}]\n{preview}",
            False,
        )

    for attempt in range(1, outer_attempts + 1):
        chunks: list[str] = []
        try:
            async with Agent(config) as agent:
                response = await agent.chat(user_message)
                async for chunk in response.chunks:
                    if isinstance(chunk, Text):
                        chunks.append(chunk.text)
                        if on_token:
                            on_token(chunk.text)
                        if on_chat_event:
                            on_chat_event("model", chunk.text, True)
                    elif isinstance(chunk, Thought):
                        if on_chat_event:
                            on_chat_event("thought", chunk.text, True)
                    elif isinstance(chunk, ToolCall):
                        if on_tool_call:
                            on_tool_call(str(chunk.name), chunk.args)
                        if on_chat_event:
                            args_str = json.dumps(chunk.args, ensure_ascii=False)
                            on_chat_event(
                                "tool", f"Call {chunk.name}({args_str})", False
                            )
                    elif isinstance(chunk, ToolResult) and on_chat_event:
                        detail = (
                            f"Error: {chunk.error}"
                            if chunk.error
                            else str(chunk.result)
                        )
                        if len(detail) > 400:
                            detail = detail[:400] + "..."
                        on_chat_event("tool", f"Result {chunk.name}: {detail}", False)

            return "".join(chunks)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if attempt >= outer_attempts or not is_transient_busy_error(exc):
                raise
            delay = min(45.0, base_delay * (2 ** (attempt - 1)))
            if on_chat_event:
                on_chat_event(
                    "retry",
                    f"Model busy or transient error ({exc}). Retrying in {delay:.1f}s "
                    f"(attempt {attempt + 1}/{outer_attempts})...",
                    False,
                )
            await asyncio.sleep(delay)

    raise RuntimeError("Exhausted AI retry attempts.")


def build_problem_analysis_message(problem_dir: Path) -> str:
    """Build the user message containing dumped problem files for AI classification."""
    problem_json_path = problem_dir / "problem.json"
    statement_md_path = problem_dir / "statement.md"

    parts: list[str] = [f"Analyze the Codeforces problem located in: {problem_dir}"]

    if problem_json_path.is_file():
        meta = json.loads(problem_json_path.read_text(encoding="utf-8"))
        compact_meta = {
            "index": meta.get("index"),
            "name": meta.get("name"),
            "url": meta.get("url"),
            "time_limit": meta.get("time_limit"),
            "memory_limit": meta.get("memory_limit"),
            "input_output": meta.get("input_output"),
            "tags": meta.get("tags"),
            "sample_count": len(meta.get("samples") or []),
        }
        parts.append(
            "## problem.json\n" + json.dumps(compact_meta, indent=2, ensure_ascii=False)
        )

    if statement_md_path.is_file():
        parts.append("## statement.md\n" + statement_md_path.read_text(encoding="utf-8"))
    elif not problem_json_path.is_file():
        raise FileNotFoundError(
            f"Neither problem.json nor statement.md found in {problem_dir}"
        )

    parts.append("Classify this problem and return only the JSON schema.")
    return "\n\n".join(parts)


async def detect_problem_type_with_ai(
    problem_dir: Path,
    *,
    api_key: str | None = None,
    model: str | None = None,
    save_json: bool = True,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> dict[str, Any]:
    """Use prompts/detect_problem_type.md to classify a dumped problem (e.g., interactive)."""
    user_msg = build_problem_analysis_message(problem_dir)
    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    raw_output = await run_prompt_with_agent(
        "detect_problem_type",
        user_msg,
        workspace_dir=problem_dir,
        api_key=api_key,
        model=model,
        allow_write=False,
        prompts_dir=prompts_dir,
        on_token=on_token,
        **extra_kwargs,
    )
    result = extract_json_object(raw_output)
    if save_json:
        (problem_dir / "problem_type.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    return result


def make_detect_type_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep for ContestDumper that runs AI problem-type detection."""

    async def _step_detect_type(ctx: ProblemContext) -> str:
        if not (ctx.problem_dir / "statement.md").is_file() and not (
            ctx.problem_dir / "problem.json"
        ).is_file():
            raise SkipStep("No dumped statement files to inspect")

        def _forward_chat(role: str, text: str, append: bool) -> None:
            ctx.emit_chat(role, text, step_label="Detect Type (AI)", append_to_last=append)

        result = await detect_problem_type_with_ai(
            ctx.problem_dir,
            api_key=api_key,
            model=model,
            save_json=True,
            prompts_dir=prompts_dir,
            on_chat_event=_forward_chat,
        )
        ctx.emit_chat(
            "step",
            f"Saved problem_type.json -> {result.get('problem_type')} "
            f"(interactive={result.get('is_interactive')})",
            step_label="Detect Type (AI)",
            force_emit=True,
        )
        ctx.flow.saved_files.append("problem_type.json")
        ptype = str(result.get("problem_type") or "unknown")
        interactive_tag = " [INTERACTIVE]" if result.get("is_interactive") else ""
        return f"{ptype}{interactive_tag}"

    return PipelineStep("detect_type", "Detect Type (AI)", _step_detect_type)
