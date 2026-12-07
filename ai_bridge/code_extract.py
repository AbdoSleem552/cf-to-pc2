from __future__ import annotations

import ast
import asyncio
import json
import re
import shutil
import sys
import zlib
from pathlib import Path
from typing import Any

from .client import ChatEventCallback


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw model output (supports fenced code blocks and pre/post prose)."""
    text = raw_text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        parsed = json.loads(fenced.group(1))
    else:
        start = text.find("{")
        if start != -1:
            parsed, _ = json.JSONDecoder().raw_decode(text[start:])
        else:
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


def extract_two_python_scripts(
    raw_text: str,
    *,
    primary_name: str = "generator.py",
    judge_name: str = "validator.py",
    judge_markers: tuple[str, ...] = (
        "validator",
        "checker",
        "harness",
        "sys.exit(42)",
        "judgemessage.txt",
    ),
) -> tuple[str, str]:
    """Extract and syntax-check `(primary_script, judge_script)` from AI output."""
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
                f"Script block has invalid Python syntax: {exc}"
            ) from exc

    if len(valid) < 2:
        raise ValueError(
            f"AI output must contain two valid ```python``` blocks: {primary_name} and {judge_name}."
        )

    primary_code: str | None = None
    judge_code: str | None = None
    for code in valid:
        head = "\n".join(code.splitlines()[:6]).lower()
        is_judge = any(marker in head or marker in code for marker in judge_markers)
        if is_judge:
            if judge_code is None:
                judge_code = code
            elif primary_code is None:
                primary_code = code
        else:
            if primary_code is None:
                primary_code = code
            elif judge_code is None:
                judge_code = code

    return (primary_code or valid[0], judge_code or valid[1])


def extract_interactive_scripts(raw_text: str) -> tuple[str, str]:
    """Extract and syntax-check `(generator_code, validator_code)` from AI output."""
    return extract_two_python_scripts(
        raw_text, primary_name="generator.py", judge_name="validator.py"
    )


def _decode_pdf_literal_strings(data: bytes) -> list[str]:
    """Extract readable PDF text fragments from raw/decompressed PDF content operators."""
    chunks: list[str] = []
    for m in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*(?:Tj|'|\"|TJ)?", data):
        raw_tok = m.group(1)
        unescaped = (
            raw_tok.replace(rb"\(", b"(")
            .replace(rb"\)", b")")
            .replace(rb"\\", b"\\")
            .replace(rb"\n", b"\n")
            .replace(rb"\r", b" ")
            .replace(rb"\t", b" ")
        )
        txt = unescaped.decode("latin-1", errors="ignore").strip()
        if txt and any(ch.isalnum() for ch in txt):
            chunks.append(txt)
    return chunks


def extract_local_pdf_text(pdf_path: Path, *, max_chars: int = 24000) -> str:
    """Best-effort PDF text extraction using optional `pypdf` or stdlib FlateDecode."""
    try:
        import pypdf  # type: ignore[import-not-found]
    except ImportError:
        pypdf = None

    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(str(pdf_path))
            pages = [page.extract_text() or "" for page in reader.pages]
            joined = "\n\n".join(p.strip() for p in pages if p.strip())
            if joined:
                return joined[:max_chars]
        except (OSError, ValueError, RuntimeError):
            # Fall back to stdlib PDF literal/stream parsing if pypdf fails on malformed PDF.
            pass

    try:
        raw_bytes = pdf_path.read_bytes()
    except OSError as exc:
        return f"[Failed to read {pdf_path.name}: {exc}]"

    collected: list[str] = []
    collected.extend(_decode_pdf_literal_strings(raw_bytes))
    for sm in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, re.DOTALL):
        payload = sm.group(1)
        for cand in (payload,):
            try:
                decompressed = zlib.decompress(cand)
            except zlib.error:
                continue
            collected.extend(_decode_pdf_literal_strings(decompressed))

    text = " ".join(collected)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_chars:
        return text[:max_chars] + "\n... [truncated]"
    return text or f"[No extractable plain text in {pdf_path.name} ({len(raw_bytes)} bytes)]"


def _resolve_python_executable() -> str:
    if not getattr(sys, "frozen", False):
        return sys.executable
    return shutil.which("python") or shutil.which("python3") or sys.executable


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
        _resolve_python_executable(),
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
    except TimeoutError as exc:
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
