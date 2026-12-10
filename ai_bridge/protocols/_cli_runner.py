from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..base import ModelRequest, emit_text_chunk

EFFORT_MAP: dict[str, str] = {
    "MINIMAL": "low",
    "LOW": "low",
    "MEDIUM": "medium",
    "HIGH": "high",
    "XHIGH": "xhigh",
}

WIN32_SAFE_CMD_LIMIT = 29_000


@contextlib.contextmanager
def prepare_win32_cli_prompt(
    prompt: str,
    workspace_dir: Path | None,
    *,
    cli_flag_label: str,
    limit: int = WIN32_SAFE_CMD_LIMIT,
) -> Iterator[str]:
    """Return a Windows-safe CLI prompt, spilling oversized prompts into `workspace_dir`."""
    prompt = prompt.replace("\x00", "")
    if os.name != "nt" or len(prompt) <= limit:
        yield prompt
        return

    if workspace_dir is None:
        raise RuntimeError(
            f"Prompt length ({len(prompt)} chars) exceeds Windows CLI limit for `{cli_flag_label}`."
        )

    workspace_dir.mkdir(parents=True, exist_ok=True)
    spill_name = f".cf_cli_prompt_{uuid.uuid4().hex[:8]}.md"
    spill_path = workspace_dir / spill_name
    spill_path.write_text(prompt, encoding="utf-8")
    pointer_prompt = (
        f"Read the complete instructions and input context from `{spill_name}` "
        f"(full path: `{spill_path}`) in the current workspace directory.\n"
        "Follow every requirement and output format schema inside that file verbatim, "
        "and return ONLY the requested final output."
    )
    try:
        yield pointer_prompt
    finally:
        with contextlib.suppress(OSError):
            spill_path.unlink(missing_ok=True)


def _prefer_win32_runnable(resolved: str) -> str:
    """If `which` returns a `.ps1` shim on Windows, prefer sibling `.cmd`/`.exe` for CreateProcessW."""
    if os.name != "nt":
        return resolved
    p = Path(resolved)
    if p.suffix.lower() == ".ps1":
        for ext in (".exe", ".cmd", ".bat"):
            cand = p.with_suffix(ext)
            if cand.is_file():
                return str(cand)
    return resolved


def find_cli_executable(
    binary_name: str,
    fallback_paths: tuple[Path, ...],
    *,
    explicit_path: str = "",
    install_hint: str = "",
) -> str:
    """Locate a local CLI executable by override, PATH, or platform fallback paths."""
    custom = explicit_path.strip()
    if custom:
        resolved = shutil.which(custom)
        if resolved:
            return _prefer_win32_runnable(resolved)
        cand = Path(custom).expanduser()
        if cand.is_file():
            return _prefer_win32_runnable(str(cand))
        raise FileNotFoundError(
            f"Configured `{binary_name}` CLI executable not found: {custom}"
        )

    probe_names = (
        (f"{binary_name}.exe", f"{binary_name}.cmd", binary_name)
        if os.name == "nt"
        else (binary_name,)
    )
    for name in probe_names:
        in_path = shutil.which(name)
        if in_path:
            return _prefer_win32_runnable(in_path)

    for cand in fallback_paths:
        if cand.is_file():
            return str(cand)

    hint = f" {install_hint}" if install_hint else ""
    raise FileNotFoundError(f"Could not find `{binary_name}` CLI.{hint}")


@dataclass(slots=True)
class CLIStreamState:
    """Mutable state collected while streaming NDJSON lines from a CLI subprocess."""

    chunks: list[str] = field(default_factory=list)
    plain_lines: list[str] = field(default_factory=list)
    final_result: str = ""
    event_error: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


async def run_streaming_json_cli(
    cmd: list[str],
    req: ModelRequest,
    *,
    on_event: Callable[[dict[str, Any], CLIStreamState], None],
    stdin_text: str | None = None,
    use_devnull_stdin: bool = False,
    cli_label: str = "CLI",
    finalize_result: Callable[[CLIStreamState], str] | None = None,
) -> str:
    """Execute a streaming-JSON CLI subprocess cleanly with cancellation & stream reconciliation."""
    spawn_kwargs: dict[str, Any] = {}
    if os.name == "nt":
        spawn_kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0x08000000
        )
    if req.workspace_dir is not None:
        spawn_kwargs["cwd"] = str(req.workspace_dir)

    stdin_cfg = (
        asyncio.subprocess.PIPE
        if stdin_text is not None
        else (asyncio.subprocess.DEVNULL if use_devnull_stdin else None)
    )
    safe_cmd = [arg.replace("\x00", "") for arg in cmd]
    proc = await asyncio.create_subprocess_exec(
        *safe_cmd,
        stdin=stdin_cfg,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
        **spawn_kwargs,
    )
    assert proc.stdout is not None
    assert proc.stderr is not None

    state = CLIStreamState()

    async def _write_stdin() -> None:
        if stdin_text is None or proc.stdin is None:
            return
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            proc.stdin.write(stdin_text.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()

    async def _read_stdout() -> None:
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
                state.plain_lines.append(line)
                emit_text_chunk(req, line + "\n", state.chunks)
                continue

            if isinstance(event, dict):
                on_event(event, state)

    async def _read_stderr() -> str:
        assert proc.stderr is not None
        data = await proc.stderr.read()
        return data.decode("utf-8", errors="replace").strip()

    try:
        if stdin_text is not None:
            _, _, stderr_text = await asyncio.gather(
                _write_stdin(), _read_stdout(), _read_stderr()
            )
        else:
            _, stderr_text = await asyncio.gather(_read_stdout(), _read_stderr())
        rc = await proc.wait()
    except BaseException:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
        raise

    if rc != 0:
        detail = (
            stderr_text
            or state.event_error
            or "\n".join(state.plain_lines)
            or "unknown CLI error"
        )
        raise RuntimeError(f"{cli_label} failed with code {rc}: {detail}")

    if finalize_result is not None:
        final_override = finalize_result(state)
        if final_override:
            state.final_result = final_override

    streamed = "".join(state.chunks)
    if state.final_result:
        if not streamed:
            emit_text_chunk(req, state.final_result, state.chunks)
        elif state.final_result.startswith(streamed) and len(state.final_result) > len(
            streamed
        ):
            emit_text_chunk(req, state.final_result[len(streamed) :], state.chunks)
        return state.final_result
    if streamed:
        return streamed.rstrip("\n") if state.plain_lines else streamed
    if state.event_error:
        raise RuntimeError(f"{cli_label} reported error: {state.event_error}")
    return ""
