from __future__ import annotations

import ast
import asyncio
import json
import re
import sys
from pathlib import Path
from typing import Any

from .client import ChatEventCallback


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


def _collect_fenced_blocks(raw_text: str) -> list[str]:
    """Extract code contents from ```python / ``` fenced blocks (including EOF unclosed)."""
    lines = raw_text.splitlines()
    blocks: list[str] = []
    in_fence = False
    cur: list[str] = []
    for line in lines:
        s = line.strip()
        if not in_fence:
            if re.match(r"^```(?:python|py)?\s*$", s, re.IGNORECASE):
                in_fence = True
                cur = []
        else:
            if re.match(r"^```\s*$", s):
                blocks.append("\n".join(cur).strip())
                in_fence = False
                cur = []
            else:
                cur.append(line)
    if in_fence and cur:
        blocks.append("\n".join(cur).strip())

    if not blocks:
        regex_blocks = re.findall(
            r"```(?:python|py)?[^\n]*\r?\n(.*?)(?:\r?\n```|$)",
            raw_text,
            flags=re.DOTALL | re.IGNORECASE,
        )
        blocks.extend(b.strip() for b in regex_blocks if b.strip())
    return blocks


def extract_python_code(raw_text: str) -> str:
    """Extract and syntax-check Python generator code from model output."""
    candidates = _collect_fenced_blocks(raw_text)

    valid_blocks: list[str] = []
    first_syntax_err: SyntaxError | None = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            ast.parse(candidate)
            valid_blocks.append(candidate)
        except SyntaxError as exc:
            if first_syntax_err is None:
                first_syntax_err = exc

    if valid_blocks:
        return max(valid_blocks, key=len) + "\n"

    if first_syntax_err is not None:
        raise ValueError(
            f"Python code block does not contain valid Python: {first_syntax_err}"
        ) from first_syntax_err

    stripped = raw_text.strip()
    if stripped:
        try:
            ast.parse(stripped)
            return stripped + "\n"
        except SyntaxError:
            pass

        lines = raw_text.splitlines()
        for i, line in enumerate(lines):
            if re.match(
                r"^(?:import\s+\w+|from\s+\w+\s+import|def\s+\w+|#!/usr/bin/env\s+python)",
                line.strip(),
            ):
                tail = "\n".join(lines[i:]).strip()
                try:
                    ast.parse(tail)
                    return tail + "\n"
                except SyntaxError as exc:
                    raise ValueError(
                        f"AI output did not contain valid Python code: {exc}"
                    ) from exc

    raise ValueError(
        "AI output did not contain a ```python``` code block (prose only)."
    )


def extract_interactive_scripts(raw_text: str) -> tuple[str, str]:
    """Extract and syntax-check `(generator_code, validator_code)` from AI output."""
    blocks = _collect_fenced_blocks(raw_text)

    valid: list[str] = []
    for block in blocks:
        if not block:
            continue
        try:
            ast.parse(block)
            valid.append(block + "\n")
        except SyntaxError as exc:
            raise ValueError(
                f"Interactive script block has invalid Python syntax: {exc}"
            ) from exc

    if len(valid) < 2:
        raise ValueError(
            "AI output must contain two valid ```python``` blocks: generator.py and validator.py."
        )

    gen_code: str | None = None
    val_code: str | None = None
    for code in valid:
        head = "\n".join(code.splitlines()[:6]).lower()
        if "validator" in head or "sys.exit(42)" in code or "judgemessage.txt" in code:
            if val_code is None:
                val_code = code
            elif gen_code is None:
                gen_code = code
        else:
            if gen_code is None:
                gen_code = code
            elif val_code is None:
                val_code = code

    return (gen_code or valid[0], val_code or valid[1])


async def run_python_generator_file(
    generator_path: Path,
    inputs_dir: Path,
    cwd: Path,
    *,
    timeout_s: float = 60.0,
    clear_outputs_dir: Path | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> list[str]:
    """Clear stale test files and run a Python generator script into `inputs_dir`."""
    inputs_dir.mkdir(parents=True, exist_ok=True)
    for pattern in ("*.in", "*.ans"):
        for stale in inputs_dir.glob(pattern):
            stale.unlink(missing_ok=True)
    if clear_outputs_dir is not None and clear_outputs_dir.is_dir():
        for stale in clear_outputs_dir.glob("*.ans"):
            stale.unlink(missing_ok=True)
    (cwd / "verification_report.json").unlink(missing_ok=True)

    if on_chat_event is not None:
        on_chat_event("tool", f"Running {generator_path.name} -> {inputs_dir}", False)

    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(generator_path),
        str(inputs_dir),
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_s
        )
    except asyncio.TimeoutError as exc:
        proc.kill()
        await proc.communicate()
        raise RuntimeError(
            f"{generator_path.name} timed out after {timeout_s:.0f}s."
        ) from exc

    stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

    if on_chat_event is not None and stdout_text:
        on_chat_event("tool", f"{generator_path.name} output:\n{stdout_text}", False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"{generator_path.name} failed (exit {proc.returncode}): {stderr_text or stdout_text}"
        )

    generated_files = sorted(p.name for p in inputs_dir.glob("*.in") if p.is_file())
    if not generated_files:
        raise RuntimeError(
            f"{generator_path.name} exited cleanly but produced no .in files in {inputs_dir}."
        )
    return generated_files
