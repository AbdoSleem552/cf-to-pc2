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
    CLIStreamState,
    find_cli_executable,
    run_streaming_json_cli,
)

_DEFAULT_MODEL_ALIASES = frozenset({"", "default", "codex", "codex-default", "codex-cli"})


def _codex_fallback_paths() -> tuple[Path, ...]:
    paths: list[Path] = []
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "")
        localappdata = os.environ.get("LOCALAPPDATA", "")
        if appdata:
            paths.extend(
                [
                    Path(appdata) / "npm" / "codex.cmd",
                    Path(appdata) / "npm" / "codex.exe",
                ]
            )
        paths.append(Path(r"C:\nvm4w\nodejs\codex.cmd"))
        if localappdata:
            paths.append(Path(localappdata) / "Programs" / "codex" / "codex.exe")
        paths.extend(
            [
                Path.home() / ".cargo" / "bin" / "codex.exe",
                Path.home() / ".codex" / "bin" / "codex.exe",
            ]
        )
    else:
        paths.extend(
            [
                Path.home() / ".npm-global" / "bin" / "codex",
                Path.home() / ".cargo" / "bin" / "codex",
                Path.home() / ".local" / "bin" / "codex",
                Path("/usr/local/bin/codex"),
                Path("/usr/bin/codex"),
            ]
        )
    return tuple(paths)


def find_codex_executable(explicit_path: str = "") -> str:
    """Locate the OpenAI Codex CLI (`codex`) executable from PATH or install locations."""
    return find_cli_executable(
        "codex",
        _codex_fallback_paths(),
        explicit_path=explicit_path,
        install_hint="Install OpenAI Codex CLI (`npm i -g @openai/codex`) and ensure it is on PATH.",
    )


def extract_text_from_codex_event(event: dict[str, Any]) -> tuple[str, bool]:
    """Return `(text, is_final_message)` from a `codex exec --json` JSONL event."""
    ev_type = str(event.get("type") or "")
    item = event.get("item")

    if isinstance(item, dict) and str(item.get("type") or "") == "agent_message":
        if ev_type == "item.completed":
            text = item.get("text")
            if isinstance(text, str) and text:
                return text, True
        elif ev_type in {"item.updated", "item.delta"}:
            delta = item.get("delta") or event.get("delta")
            if isinstance(delta, str) and delta:
                return delta, False
        return "", ev_type == "item.completed"

    if ev_type in {"item.updated", "item.delta"}:
        delta = event.get("delta")
        if isinstance(delta, str) and delta:
            return delta, False

    return "", False


def _extract_codex_reasoning(event: dict[str, Any]) -> str:
    ev_type = str(event.get("type") or "")
    item = event.get("item")
    if not isinstance(item, dict) or str(item.get("type") or "") != "reasoning":
        return ""
    if ev_type in {"item.completed", "item.updated", "item.delta"}:
        for key in ("delta", "text"):
            val = item.get(key)
            if isinstance(val, str) and val.strip():
                return val
    return ""


def _extract_codex_error(event: dict[str, Any]) -> str:
    ev_type = str(event.get("type") or "")
    if ev_type in {"error", "turn.failed"}:
        for key in ("message", "detail"):
            val = event.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        err = event.get("error")
        if isinstance(err, str) and err.strip():
            return err.strip()
        if isinstance(err, dict):
            msg = err.get("message") or err.get("detail")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()
    item = event.get("item")
    if isinstance(item, dict) and str(item.get("type") or "") == "error":
        msg = item.get("message") or item.get("text")
        if isinstance(msg, str) and msg.strip():
            return msg.strip()
    return ""


class CodexCLIBackend(ModelBackend):
    """Local OpenAI Codex CLI (`codex exec --json -`) backend using Codex's own auth session."""

    name = "codex_cli"
    label = "OpenAI Codex CLI (Local codex)"
    description = (
        "Executes `codex exec --json -` locally via Codex CLI auth (no Gemini/OpenAI key needed here)."
    )
    is_live = False
    supports_tools = False
    supports_streaming = True

    async def generate(self, req: ModelRequest) -> str:
        codex_bin = find_codex_executable(req.profile.base_url)
        prompt = combine_system_and_user_prompt(req.system_instructions, req.user_message)
        cmd = [
            codex_bin,
            "exec",
            "--skip-git-repo-check",
            "--json",
            "--ephemeral",
            "-s",
            "workspace-write" if req.allow_write else "read-only",
        ]

        model_id = req.profile.model_id.strip()
        if model_id.lower() not in _DEFAULT_MODEL_ALIASES:
            cmd.extend(["--model", model_id])

        effort = EFFORT_MAP.get(req.profile.thinking_level.strip().upper(), "")
        if effort:
            cmd.extend(["-c", f"model_reasoning_effort={effort}"])

        if req.workspace_dir is not None:
            cmd.extend(["-C", str(req.workspace_dir)])

        cmd.append("-")

        def _on_event(event: dict[str, Any], state: CLIStreamState) -> None:
            err_msg = _extract_codex_error(event)
            if err_msg:
                state.event_error = err_msg

            thought = _extract_codex_reasoning(event)
            if thought:
                emit_thought_chunk(req, thought)

            text, is_final = extract_text_from_codex_event(event)
            if is_final:
                if text:
                    msgs = state.extra.setdefault("messages", [])
                    msgs.append(text)
            elif text:
                emit_text_chunk(req, text, state.chunks)

        def _finalize(state: CLIStreamState) -> str:
            msgs = state.extra.get("messages")
            if isinstance(msgs, list) and msgs:
                return "\n\n".join(str(m) for m in msgs)
            return ""

        return await run_streaming_json_cli(
            cmd,
            req,
            on_event=_on_event,
            stdin_text=prompt,
            cli_label="OpenAI Codex CLI (`codex`)",
            finalize_result=_finalize,
        )
