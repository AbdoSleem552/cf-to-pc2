from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..base import (
    ModelBackend,
    ModelRequest,
    combine_system_and_user_prompt,
    emit_text_chunk,
    emit_thought_chunk,
)

_EFFORT_MAP: dict[str, str] = {
    "MINIMAL": "low",
    "LOW": "low",
    "MEDIUM": "medium",
    "HIGH": "high",
    "XHIGH": "xhigh",
}

_DEFAULT_MODEL_ALIASES = frozenset({"", "default", "agy", "agy-default", "antigravity-cli"})
_WIN32_SAFE_CMD_LIMIT = 29_000


def find_agy_executable(explicit_path: str = "") -> str:
    """Locate the Antigravity CLI (`agy`) binary from PATH or `~/.gemini/bin`."""
    custom = explicit_path.strip()
    if custom:
        resolved = shutil.which(custom)
        if resolved:
            return resolved
        cand = Path(custom).expanduser()
        if cand.is_file():
            return str(cand)
        raise FileNotFoundError(f"Configured `agy` CLI executable not found: {custom}")

    in_path = shutil.which("agy")
    if in_path:
        return in_path

    for cand in (
        Path.home() / ".gemini" / "bin" / "agy.exe",
        Path.home() / ".gemini" / "bin" / "agy",
    ):
        if cand.is_file():
            return str(cand)

    raise FileNotFoundError(
        "Could not find `agy` CLI. Make sure Antigravity CLI is installed "
        "or add ~/.gemini/bin to PATH."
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
        if os.name == "nt" and len(prompt) > _WIN32_SAFE_CMD_LIMIT:
            raise RuntimeError(
                f"Prompt length ({len(prompt)} chars) exceeds Windows CLI limit for `agy -p`."
            )

        cmd = [agy_bin, "-p", prompt, "--output-format", "stream-json"]
        model_id = req.profile.model_id.strip()
        if model_id.lower() not in _DEFAULT_MODEL_ALIASES:
            cmd.extend(["--model", model_id])

        effort = _EFFORT_MAP.get(req.profile.thinking_level.strip().upper(), "")
        if effort:
            cmd.extend(["--effort", effort])

        if req.workspace_dir is not None:
            cmd.extend(["--add-dir", str(req.workspace_dir)])

        spawn_kwargs: dict[str, Any] = {}
        if os.name == "nt":
            spawn_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NO_WINDOW", 0x08000000
            )
        if req.workspace_dir is not None:
            spawn_kwargs["cwd"] = str(req.workspace_dir)

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024,
            **spawn_kwargs,
        )
        assert proc.stdout is not None
        assert proc.stderr is not None

        chunks: list[str] = []
        plain_lines: list[str] = []
        final_result = ""
        event_error = ""

        async def _read_stdout() -> None:
            nonlocal final_result, event_error
            assert proc.stdout is not None
            while True:
                line_bytes = await proc.stdout.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    plain_lines.append(line)
                    emit_text_chunk(req, line + "\n", chunks)
                    continue

                if not isinstance(event, dict):
                    continue

                err_msg = _extract_error_message(event)
                if err_msg:
                    event_error = err_msg

                thought_delta = _extract_thought_delta(event)
                if thought_delta:
                    emit_thought_chunk(req, thought_delta)

                text, is_final = extract_text_from_stream_event(event)
                if is_final:
                    if text:
                        final_result = text
                elif text:
                    emit_text_chunk(req, text, chunks)

        async def _read_stderr() -> str:
            assert proc.stderr is not None
            data = await proc.stderr.read()
            return data.decode("utf-8", errors="replace").strip()

        try:
            _, stderr_text = await asyncio.gather(_read_stdout(), _read_stderr())
            rc = await proc.wait()
        except BaseException:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
            raise

        if rc != 0:
            detail = stderr_text or event_error or "\n".join(plain_lines) or "unknown CLI error"
            raise RuntimeError(f"Antigravity CLI (`agy`) failed with code {rc}: {detail}")

        streamed = "".join(chunks)
        if final_result:
            if not streamed:
                emit_text_chunk(req, final_result, chunks)
            elif final_result.startswith(streamed) and len(final_result) > len(streamed):
                emit_text_chunk(req, final_result[len(streamed) :], chunks)
            return final_result
        if streamed:
            return streamed.rstrip("\n") if plain_lines and not final_result else streamed
        if event_error:
            raise RuntimeError(f"Antigravity CLI (`agy`) reported error: {event_error}")
        return ""
