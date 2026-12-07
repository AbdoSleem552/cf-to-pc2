from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..base import (
    ModelBackend,
    ModelRequest,
    combine_system_and_user_prompt,
    emit_text_chunk,
    emit_thought_chunk,
)
from ._cli_runner import (
    EFFORT_MAP,
    WIN32_SAFE_CMD_LIMIT,
    CLIStreamState,
    find_cli_executable,
    run_streaming_json_cli,
)

_DEFAULT_MODEL_ALIASES = frozenset({"", "default", "agy", "agy-default", "antigravity-cli"})


def find_agy_executable(explicit_path: str = "") -> str:
    """Locate the Antigravity CLI (`agy`) binary from PATH or `~/.gemini/bin`."""
    return find_cli_executable(
        "agy",
        (
            Path.home() / ".gemini" / "bin" / "agy.exe",
            Path.home() / ".gemini" / "bin" / "agy",
        ),
        explicit_path=explicit_path,
        install_hint="Make sure Antigravity CLI is installed or add ~/.gemini/bin to PATH.",
    )


def extract_text_from_stream_event(event: dict[str, Any]) -> tuple[str, bool]:
    """Return `(text, is_final_result)` from an `agy --output-format stream-json` event."""
    ev_name = str(event.get("event") or "")

    if ev_name == "step_update":
        step = event.get("step_update")
        if isinstance(step, dict):
            delta = step.get("text_delta")
            if isinstance(delta, str) and delta:
                return delta, False
        return "", False

    if ev_name == "result":
        res = event.get("result")
        if isinstance(res, dict) and isinstance(res.get("response"), str):
            return res["response"], True
        return "", True

    return "", False


def _extract_thought_delta(event: dict[str, Any]) -> str:
    if str(event.get("event") or "") != "step_update":
        return ""
    step = event.get("step_update")
    if not isinstance(step, dict):
        return ""
    for key in ("thought_delta", "thinking_delta"):
        val = step.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


def _extract_error_message(event: dict[str, Any]) -> str:
    err = event.get("error")
    if isinstance(err, str) and err.strip():
        return err.strip()
    if isinstance(err, dict):
        msg = err.get("message") or err.get("detail")
        if isinstance(msg, str) and msg.strip():
            return msg.strip()
    res = event.get("result")
    if isinstance(res, dict) and res.get("is_error"):
        for key in ("error", "response", "message"):
            val = res.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


class AntigravityCLIBackend(ModelBackend):
    """Local headless Antigravity CLI (`agy`) protocol requiring zero API keys."""

    name = "antigravity_cli"
    label = "Antigravity CLI (Local agy No-Key)"
    description = (
        "Executes `agy -p --output-format stream-json` locally without requiring a Gemini API key."
    )
    is_live = False
    supports_tools = False
    supports_streaming = True

    async def generate(self, req: ModelRequest) -> str:
        agy_bin = find_agy_executable(req.profile.base_url)
        prompt = combine_system_and_user_prompt(req.system_instructions, req.user_message)
        if os.name == "nt" and len(prompt) > WIN32_SAFE_CMD_LIMIT:
            raise RuntimeError(
                f"Prompt length ({len(prompt)} chars) exceeds Windows CLI limit for `agy -p`."
            )

        cmd = [agy_bin, "-p", prompt, "--output-format", "stream-json"]
        model_id = req.profile.model_id.strip()
        if model_id.lower() not in _DEFAULT_MODEL_ALIASES:
            cmd.extend(["--model", model_id])

        effort = EFFORT_MAP.get(req.profile.thinking_level.strip().upper(), "")
        if effort:
            cmd.extend(["--effort", effort])

        if req.workspace_dir is not None:
            cmd.extend(["--add-dir", str(req.workspace_dir)])

        def _on_event(event: dict[str, Any], state: CLIStreamState) -> None:
            err_msg = _extract_error_message(event)
            if err_msg:
                state.event_error = err_msg

            thought_delta = _extract_thought_delta(event)
            if thought_delta:
                emit_thought_chunk(req, thought_delta)

            text, is_final = extract_text_from_stream_event(event)
            if is_final:
                if text:
                    state.final_result = text
            elif text:
                emit_text_chunk(req, text, state.chunks)

        return await run_streaming_json_cli(
            cmd,
            req,
            on_event=_on_event,
            cli_label="Antigravity CLI (`agy`)",
        )
