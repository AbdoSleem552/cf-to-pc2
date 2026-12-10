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
    CLIStreamState,
    find_cli_executable,
    prepare_win32_cli_prompt,
    run_streaming_json_cli,
)

_DEFAULT_MODEL_ALIASES = frozenset(
    {"", "default", "opencode", "opencode-default", "opencode-cli"}
)


def _opencode_fallback_paths() -> tuple[Path, ...]:
    paths: list[Path] = []
    if os.name == "nt":
        paths.append(Path(r"C:\nvm4w\nodejs\opencode.cmd"))
        appdata = os.environ.get("APPDATA", "")
        localappdata = os.environ.get("LOCALAPPDATA", "")
        if appdata:
            paths.extend(
                [
                    Path(appdata) / "npm" / "opencode.cmd",
                    Path(appdata) / "npm" / "opencode.exe",
                ]
            )
        if localappdata:
            paths.append(Path(localappdata) / "Programs" / "opencode" / "opencode.exe")
        paths.extend(
            [
                Path.home() / ".opencode" / "bin" / "opencode.exe",
                Path.home() / ".opencode" / "bin" / "opencode.cmd",
            ]
        )
    else:
        paths.extend(
            [
                Path.home() / ".opencode" / "bin" / "opencode",
                Path.home() / ".npm-global" / "bin" / "opencode",
                Path.home() / ".local" / "bin" / "opencode",
                Path("/usr/local/bin/opencode"),
                Path("/usr/bin/opencode"),
            ]
        )
    return tuple(paths)


def _prefer_opencode_binary(resolved: str) -> str:
    """Resolve npm `.cmd` shim to its native `@opencode/cli` `.exe` when present."""
    if os.name != "nt":
        return resolved
    p = Path(resolved)
    if p.suffix.lower() in {".cmd", ".bat"}:
        native = p.parent / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
        if native.is_file():
            return str(native)
    return resolved


def find_opencode_executable(explicit_path: str = "") -> str:
    """Locate the OpenCode CLI (`opencode`) executable from PATH or install paths."""
    resolved = find_cli_executable(
        "opencode",
        _opencode_fallback_paths(),
        explicit_path=explicit_path,
        install_hint="Install OpenCode CLI or add opencode to PATH / C:\\nvm4w\\nodejs\\opencode.cmd.",
    )
    return _prefer_opencode_binary(resolved)


def extract_text_from_opencode_event(event: dict[str, Any]) -> str:
    """Extract text from an `opencode run --format json` JSONL event."""
    ev_type = str(event.get("type") or "")
    if ev_type == "text":
        part = event.get("part")
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            return part["text"]
        if isinstance(event.get("text"), str):
            return event["text"]
    if ev_type in ("delta", "content_block_delta"):
        delta = event.get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("text"), str):
            return delta["text"]
        if isinstance(delta, str):
            return delta
        if isinstance(event.get("text"), str):
            return event["text"]
    return ""


def _extract_opencode_thinking(event: dict[str, Any]) -> str:
    ev_type = str(event.get("type") or "")
    if ev_type in ("reasoning", "thinking", "thinking_delta"):
        part = event.get("part")
        if isinstance(part, dict):
            val = part.get("text") or part.get("thinking")
            if isinstance(val, str) and val:
                return val
        val = event.get("thinking") or event.get("text")
        if isinstance(val, str) and val:
            return val
    return ""


def _extract_opencode_error(event: dict[str, Any]) -> str:
    ev_type = str(event.get("type") or "")
    if ev_type == "error" or event.get("is_error") or event.get("error"):
        for key in ("error", "message", "detail"):
            val = event.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
            if isinstance(val, dict):
                data = val.get("data")
                if isinstance(data, dict) and isinstance(data.get("message"), str):
                    msg = data["message"].strip()
                    if msg:
                        return msg
                for subkey in ("message", "detail", "name"):
                    sub = val.get(subkey)
                    if isinstance(sub, str) and sub.strip():
                        return sub.strip()
    return ""


class OpenCodeCLIBackend(ModelBackend):
    """Local headless OpenCode CLI (`opencode run`) backend requiring zero API keys here."""

    name = "opencode_cli"
    label = "OpenCode CLI (Local opencode No-Key)"
    description = (
        "Executes `opencode run --format json` locally using OpenCode CLI providers."
    )
    is_live = False
    supports_tools = False
    supports_streaming = True

    async def generate(self, req: ModelRequest) -> str:
        opencode_bin = find_opencode_executable(req.profile.base_url)
        prompt = combine_system_and_user_prompt(req.system_instructions, req.user_message)

        def _on_event(event: dict[str, Any], state: CLIStreamState) -> None:
            err_msg = _extract_opencode_error(event)
            if err_msg:
                state.event_error = err_msg

            thought = _extract_opencode_thinking(event)
            if thought:
                emit_thought_chunk(req, thought)

            text = extract_text_from_opencode_event(event)
            if text:
                emit_text_chunk(req, text, state.chunks)

        with prepare_win32_cli_prompt(
            prompt, req.workspace_dir, cli_flag_label="opencode run"
        ) as cli_prompt:
            cmd = [
                opencode_bin,
                "run",
                "--format",
                "json",
            ]
            model_id = req.profile.model_id.strip()
            if model_id.lower() not in _DEFAULT_MODEL_ALIASES:
                cmd.extend(["--model", model_id])

            if req.profile.thinking_level.strip():
                cmd.append("--thinking")

            cmd.append(cli_prompt)

            return await run_streaming_json_cli(
                cmd,
                req,
                on_event=_on_event,
                use_devnull_stdin=True,
                cli_label="OpenCode CLI (`opencode`)",
            )
