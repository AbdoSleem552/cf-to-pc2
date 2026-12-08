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


_PYTHON_FENCE_INFO_RE = re.compile(
    r"^(?:python(?:3)?|py)?(?:$|[\s:#].*|[^\s]*\.py\b.*)",
    re.IGNORECASE,
)


def _collect_fenced_entries(raw_text: str) -> list[tuple[str, str, str]]:
    """Extract `(info_string, preceding_line, code_body)` from Python/untagged fenced blocks."""
    lines = raw_text.splitlines()
    entries: list[tuple[str, str, str]] = []
    in_fence = False
    fence_char = "`"
    fence_len = 3
    cur_info = ""
    cur_context = ""
    cur_lines: list[str] = []
    last_nonempty = ""

    for line in lines:
        s = line.strip()
        if not in_fence:
            m_open = re.match(r"^(`{3,}|~{3,})(.*)$", s)
            if m_open:
                in_fence = True
                fence_char = m_open.group(1)[0]
                fence_len = len(m_open.group(1))
                cur_info = m_open.group(2).strip()
                cur_context = last_nonempty
                cur_lines = []
                continue
            if s:
                last_nonempty = s
        else:
            close_pat = rf"^{re.escape(fence_char)}{{{fence_len},}}\s*$"
            if re.match(close_pat, s):
                body = "\n".join(cur_lines).strip()
                if body and _PYTHON_FENCE_INFO_RE.match(cur_info):
                    entries.append((cur_info, cur_context, body))
                in_fence = False
                cur_info = ""
                cur_context = ""
                cur_lines = []
            else:
                cur_lines.append(line)

    if in_fence and cur_lines:
        body = "\n".join(cur_lines).strip()
        if body and _PYTHON_FENCE_INFO_RE.match(cur_info):
            entries.append((cur_info, cur_context, body))

    if not entries:
        regex_blocks = re.findall(
            r"```(?:python(?:3)?|py)?[^\n]*\r?\n(.*?)(?:\r?\n```|$)",
            raw_text,
            flags=re.DOTALL | re.IGNORECASE,
        )
        for b in regex_blocks:
            stripped = b.strip()
            if stripped:
                entries.append(("", "", stripped))
    return entries


def _collect_fenced_blocks(raw_text: str) -> list[str]:
    """Extract code contents from ```python / ``` fenced blocks (including EOF unclosed)."""
    return [body for _info, _ctx, body in _collect_fenced_entries(raw_text)]


def extract_python_code(raw_text: str) -> str:
    """Extract and syntax-check Python generator code from model output."""
    candidates = _collect_fenced_blocks(raw_text)

    valid_blocks: list[str] = []
    first_syntax_err: SyntaxError | None = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            tree = ast.parse(candidate)
            if tree.body:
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


def _split_combined_dual_scripts(
    text: str, primary_name: str, judge_name: str
) -> list[tuple[str, str, str]]:
    """Split single-block or unfenced output at explicit `# === FILE: ... ===` markers."""
    marker_re = re.compile(
        rf"^(?:#+\s*(?:===+\s*)?(?:FILE\s*:\s*)?`?({re.escape(primary_name)}|{re.escape(judge_name)})`?\s*(?:===+)?\s*)$",
        re.IGNORECASE | re.MULTILINE,
    )
    matches = list(marker_re.finditer(text))
    if len(matches) < 2:
        return []
    parts: list[tuple[str, str, str]] = []
    for idx, match in enumerate(matches):
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if body:
            parts.append((match.group(1), match.group(0), body))
    return parts


def _parse_json_dual_scripts(
    raw_text: str, primary_name: str, judge_name: str
) -> tuple[str, str] | None:
    try:
        obj = extract_json_object(raw_text)
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
    p_stem = Path(primary_name).stem.lower()
    j_stem = Path(judge_name).stem.lower()
    p_code = next(
        (
            str(v)
            for k, v in obj.items()
            if isinstance(v, str) and k.strip().lower() in {primary_name.lower(), p_stem}
        ),
        None,
    )
    j_code = next(
        (
            str(v)
            for k, v in obj.items()
            if isinstance(v, str) and k.strip().lower() in {judge_name.lower(), j_stem}
        ),
        None,
    )
    if not p_code or not j_code:
        return None
    try:
        pt = ast.parse(p_code)
        jt = ast.parse(j_code)
    except SyntaxError:
        return None
    if not pt.body or not jt.body:
        return None
    return (p_code.strip() + "\n", j_code.strip() + "\n")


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
    entries = _collect_fenced_entries(raw_text)
    if len(entries) == 1:
        split_single = _split_combined_dual_scripts(
            entries[0][2], primary_name, judge_name
        )
        if len(split_single) >= 2:
            entries = split_single
    elif not entries:
        split_raw = _split_combined_dual_scripts(raw_text, primary_name, judge_name)
        if len(split_raw) >= 2:
            entries = split_raw

    valid: list[tuple[str, str, str]] = []
    first_syntax_err: SyntaxError | None = None
    for info, ctx, block in entries:
        if not block:
            continue
        try:
            tree = ast.parse(block)
            if tree.body:
                valid.append((info, ctx, block + "\n"))
        except SyntaxError as exc:
            if first_syntax_err is None:
                first_syntax_err = exc

    if len(valid) < 2:
        json_pair = _parse_json_dual_scripts(raw_text, primary_name, judge_name)
        if json_pair is not None:
            return json_pair
        if first_syntax_err is not None:
            raise ValueError(
                f"Script block has invalid Python syntax: {first_syntax_err}"
            ) from first_syntax_err
        raise ValueError(
            f"AI output must contain two valid ```python``` blocks: {primary_name} and {judge_name}."
        )

    p_low = primary_name.lower()
    j_low = judge_name.lower()
    primary_code: str | None = None
    judge_code: str | None = None

    for info, ctx, code in valid:
        head = "\n".join(code.splitlines()[:8]).lower()
        meta = f"{info} {ctx} {head}".lower()
        says_primary = p_low in meta and j_low not in info.lower() and j_low not in ctx.lower()
        says_judge = (
            j_low in info.lower()
            or j_low in ctx.lower()
            or any(marker in meta or marker in code for marker in judge_markers)
        )
        if says_judge and not says_primary:
            if judge_code is None:
                judge_code = code
            elif primary_code is None:
                primary_code = code
        else:
            if primary_code is None:
                primary_code = code
            elif judge_code is None:
                judge_code = code

    return (primary_code or valid[0][2], judge_code or valid[1][2])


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
