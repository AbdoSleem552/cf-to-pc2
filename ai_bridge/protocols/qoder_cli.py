from __future__ import annotations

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
    CLIStreamState,
    find_cli_executable,
    prepare_win32_cli_prompt,
    run_streaming_json_cli,
)

_DEFAULT_MODEL_ALIASES = frozenset({"", "default", "qoder", "qodercli", "qoder-cli"})


def find_qoder_executable(explicit_path: str = "") -> str:
    """Locate the Qoder CLI (`qodercli`) executable from PATH or `~/.qoder/bin/qodercli`."""
    custom = explicit_path.strip()
    if custom:
        return find_cli_executable(
            "qodercli",
            (),
            explicit_path=custom,
            install_hint="Install Qoder CLI or add ~/.qoder/bin/qodercli to PATH.",
        )

    fallbacks = (
        Path.home() / ".qoder" / "bin" / "qodercli" / "qodercli.exe",
        Path.home() / ".qoder" / "bin" / "qodercli" / "qodercli",
    )
    try:
        return find_cli_executable(
            "qodercli",
            fallbacks,
            install_hint="Install Qoder CLI or add ~/.qoder/bin/qodercli to PATH.",
        )
    except FileNotFoundError:
        return find_cli_executable(
            "qoder",
            fallbacks,
            install_hint="Install Qoder CLI or add ~/.qoder/bin/qodercli to PATH.",
        )


def extract_text_from_qoder_event(event: dict[str, Any]) -> tuple[str, bool]:
    """Return `(text, is_final_result)` from a `qodercli --output-format stream-json` event."""
    ev_type = str(event.get("type") or event.get("event") or "")

    if ev_type in ("text", "delta", "content_block_delta"):
        delta = event.get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("text"), str):
            return delta["text"], False
        if isinstance(delta, str):
            return delta, False
        if isinstance(event.get("text"), str):
            return event["text"], False

    if ev_type == "stream_event":
        inner = event.get("event")
        if isinstance(inner, dict):
            return extract_text_from_qoder_event(inner)

    if ev_type == "assistant":
        msg = event.get("message")
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, list):
                parts = [
                    str(block.get("text", ""))
                    for block in content
                    if isinstance(block, dict) and block.get("type") == "text"
                ]
                return "".join(parts), False
            if isinstance(content, str):
                return content, False
        if isinstance(event.get("text"), str):
            return event["text"], False

    if ev_type == "result" and isinstance(event.get("result"), str):
        return event["result"], True

    return "", False


def _extract_qoder_thinking(event: dict[str, Any]) -> str:
    ev_type = str(event.get("type") or event.get("event") or "")
    if ev_type in ("thinking", "thinking_delta"):
        val = event.get("thinking") or event.get("text")
        if isinstance(val, str) and val:
            return val
    if ev_type == "content_block_delta":
        delta = event.get("delta")
        if isinstance(delta, dict) and str(delta.get("type") or "") == "thinking_delta":
            val = delta.get("thinking") or delta.get("text")
            if isinstance(val, str) and val:
                return val
    if ev_type == "stream_event":
        inner = event.get("event")
        if isinstance(inner, dict):
            return _extract_qoder_thinking(inner)
    if ev_type == "assistant":
        msg = event.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), list):
            parts = [
                str(block.get("thinking") or block.get("text") or "")
                for block in msg["content"]
                if isinstance(block, dict) and block.get("type") == "thinking"
            ]
            return "".join(parts)
    return ""


def _extract_qoder_error(event: dict[str, Any]) -> str:
    ev_type = str(event.get("type") or event.get("event") or "")
    if ev_type == "error" or event.get("is_error"):
        for key in ("error", "result", "message", "detail"):
            val = event.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, dict):
                msg = val.get("message") or val.get("detail")
                if isinstance(msg, str) and msg.strip():
                    return msg.strip()
    return ""


class QoderCLIBackend(ModelBackend):
    """Local headless Qoder CLI (`qodercli`) backend requiring zero API keys here."""

    name = "qoder_cli"
    label = "Qoder CLI (Local qodercli No-Key)"
    description = (
        "Executes `qodercli -p --output-format stream-json` locally using Qoder CLI auth."
    )
    is_live = False
    supports_tools = False
    supports_streaming = True

    async def generate(self, req: ModelRequest) -> str:
        qoder_bin = find_qoder_executable(req.profile.base_url)
        prompt = combine_system_and_user_prompt(req.system_instructions, req.user_message)

        def _on_event(event: dict[str, Any], state: CLIStreamState) -> None:
            err_msg = _extract_qoder_error(event)
            if err_msg:
                state.event_error = err_msg

            thought = _extract_qoder_thinking(event)
            if thought:
                emit_thought_chunk(req, thought)

            text, is_final = extract_text_from_qoder_event(event)
            if is_final:
                if text:
                    state.final_result = text
            elif text:
                emit_text_chunk(req, text, state.chunks)

        with prepare_win32_cli_prompt(
            prompt, req.workspace_dir, cli_flag_label="qodercli -p"
        ) as cli_prompt:
            cmd = [
                qoder_bin,
                "-p",
                "--output-format",
                "stream-json",
                "--no-session-persistence",
            ]
            model_id = req.profile.model_id.strip()
            if model_id.lower() not in _DEFAULT_MODEL_ALIASES:
                cmd.extend(["--model", model_id])

            effort = EFFORT_MAP.get(req.profile.thinking_level.strip().upper(), "")
            if effort:
                cmd.extend(["--reasoning-effort", effort])

            if req.workspace_dir is not None:
                cmd.extend(["--cwd", str(req.workspace_dir)])

            cmd.append(cli_prompt)

            return await run_streaming_json_cli(
                cmd,
                req,
                on_event=_on_event,
                use_devnull_stdin=True,
                cli_label="Qoder CLI (`qodercli`)",
            )
