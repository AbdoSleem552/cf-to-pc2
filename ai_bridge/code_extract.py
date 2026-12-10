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
    if not text:
        raise ValueError("AI returned an empty response (expected a JSON object).")

    decoder = json.JSONDecoder()
    # 1) Try any ```json ... ``` or ``` ... ``` fenced blocks first
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE):
        try:
            parsed = json.loads(m.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # 2) Scan candidate `{` offsets with raw_decode (handles prose before/after JSON)
    pos = 0
    while True:
        start = text.find("{", pos)
        if start == -1:
            break
        try:
            parsed, _ = decoder.raw_decode(text[start:])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
        pos = start + 1

    preview = text[:240].replace("\n", " ")
    raise ValueError(f"AI response did not contain a valid JSON object (preview: {preview!r}).")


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


_CPP_FENCE_RE = re.compile(
    r"```(?:c\+\+|cpp|cxx|cc|c)\b[^\n]*\r?\n(.*?)(?:\r?\n```|$)",
    re.DOTALL | re.IGNORECASE,
)


def extract_cpp_code(raw_text: str) -> str:
    """Extract a C++ solution source block from model output."""
    if not raw_text or not raw_text.strip():
        raise ValueError("AI returned an empty response instead of C++ code.")

    matches = [m.strip() for m in _CPP_FENCE_RE.findall(raw_text) if m.strip()]
    if matches:
        best = max(matches, key=len)
        return best + "\n"

    generic = re.findall(r"```\s*\r?\n(.*?)(?:\r?\n```|$)", raw_text, re.DOTALL)
    cpp_generic = [
        b.strip()
        for b in generic
        if b.strip() and ("#include" in b or "int main" in b)
    ]
    if cpp_generic:
        return max(cpp_generic, key=len) + "\n"

    lines = raw_text.splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith("#include"):
            tail = "\n".join(lines[i:]).strip()
            if "main" in tail:
                return tail + "\n"

    raise ValueError("AI response did not contain a valid C++ code block.")


def extract_named_cpp_files(
    raw_text: str,
    allowed_names: tuple[str, ...] = ("validator.cpp", "interactor.cpp", "checker.cpp"),
) -> dict[str, str]:
    """Extract named C++ files preceded by headings like `### validator.cpp` from AI output."""
    if not raw_text or not raw_text.strip():
        raise ValueError("AI returned an empty response instead of C++ files.")

    found: dict[str, str] = {}
    allowed_lower = {name.lower(): name for name in allowed_names}

    pattern = re.compile(
        r"(?:#+\s*|FILE\s*:\s*|\*\*)?`?("
        + "|".join(re.escape(n) for n in allowed_names)
        + r")`?(?:\*\*)?[^\n]*\r?\n\s*```(?:c\+\+|cpp|cxx|cc|c)?[^\n]*\r?\n(.*?)(?:\r?\n```|$)",
        re.DOTALL | re.IGNORECASE,
    )
    for match in pattern.finditer(raw_text):
        fname = allowed_lower.get(match.group(1).lower())
        body = match.group(2).strip()
        if fname and body:
            found[fname] = body + "\n"

    if not found and len(allowed_names) == 1:
        found[allowed_names[0]] = extract_cpp_code(raw_text)

    if not found:
        raise ValueError(
            f"AI response did not contain any expected C++ blocks ({', '.join(allowed_names)})."
        )
    return found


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


def _sanitize_extracted_text(text: str) -> str:
    """Strip embedded NUL and non-printable control characters unsafe for subprocess CLI args."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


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
        if unescaped.startswith(b"\xfe\xff"):
            txt = unescaped[2:].decode("utf-16-be", errors="ignore")
        else:
            txt = unescaped.decode("latin-1", errors="ignore")
        txt = _sanitize_extracted_text(txt).strip()
        if txt and any(ch.isalnum() for ch in txt):
            chunks.append(txt)
    return chunks


def extract_local_pdf_pages(pdf_path: Path) -> list[str]:
    """Extract cleaned per-page text from a PDF using PyMuPDF (`fitz`), `pypdf`, or stdlib fallback."""
    try:
        import fitz
    except ImportError:
        fitz = None

    if fitz is not None:
        try:
            with fitz.open(str(pdf_path)) as doc:
                pages = [
                    _sanitize_extracted_text(str(page.get_text("text") or "")).strip()
                    for page in doc
                ]
                if any(pages):
                    return pages
        except (OSError, ValueError, RuntimeError):
            pass

    try:
        import pypdf
    except ImportError:
        pypdf = None

    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(str(pdf_path))
            pages = [
                _sanitize_extracted_text(page.extract_text() or "").strip()
                for page in reader.pages
            ]
            if any(pages):
                return pages
        except (OSError, ValueError, RuntimeError):
            pass

    try:
        raw_bytes = pdf_path.read_bytes()
    except OSError as exc:
        return [f"[Failed to read {pdf_path.name}: {exc}]"]

    collected: list[str] = []
    collected.extend(_decode_pdf_literal_strings(raw_bytes))
    for sm in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, re.DOTALL):
        payload = sm.group(1)
        try:
            decompressed = zlib.decompress(payload)
        except zlib.error:
            continue
        collected.extend(_decode_pdf_literal_strings(decompressed))

    text = _sanitize_extracted_text(" ".join(collected))
    text = re.sub(r"\s+", " ", text).strip()
    return [text or f"[No extractable plain text in {pdf_path.name} ({len(raw_bytes)} bytes)]"]


def get_pdf_page_count(pdf_path: Path) -> int:
    """Return the number of pages in a PDF (falling back to 1 if unreadable)."""
    try:
        import fitz
    except ImportError:
        fitz = None
    if fitz is not None:
        try:
            with fitz.open(str(pdf_path)) as doc:
                return max(1, int(doc.page_count))
        except (OSError, ValueError, RuntimeError):
            pass

    try:
        import pypdf
    except ImportError:
        pypdf = None
    if pypdf is not None:
        try:
            return max(1, len(pypdf.PdfReader(str(pdf_path)).pages))
        except (OSError, ValueError, RuntimeError):
            pass

    return 1


def split_pdf_pages(
    src_pdf: Path,
    dest_pdf: Path,
    start_page: int | None = None,
    end_page: int | None = None,
) -> Path:
    """Write 1-based inclusive `[start_page, end_page]` slice of `src_pdf` to `dest_pdf`."""
    dest_pdf.parent.mkdir(parents=True, exist_ok=True)

    try:
        import fitz
    except ImportError:
        fitz = None

    if fitz is not None:
        try:
            with fitz.open(str(src_pdf)) as src_doc:
                total = int(src_doc.page_count)
                if total > 0:
                    s_pg = max(1, min(total, int(start_page or 1)))
                    e_pg = max(s_pg, min(total, int(end_page or total)))
                    if s_pg == 1 and e_pg == total:
                        shutil.copy2(src_pdf, dest_pdf)
                        return dest_pdf
                    out_doc = fitz.open()
                    try:
                        out_doc.insert_pdf(src_doc, from_page=s_pg - 1, to_page=e_pg - 1)
                        out_doc.save(str(dest_pdf))
                    finally:
                        out_doc.close()
                    return dest_pdf
        except (OSError, ValueError, RuntimeError):
            pass

    try:
        import pypdf
    except ImportError:
        pypdf = None

    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(str(src_pdf))
            total = len(reader.pages)
            if total > 0:
                s_pg = max(1, min(total, int(start_page or 1)))
                e_pg = max(s_pg, min(total, int(end_page or total)))
                if s_pg == 1 and e_pg == total:
                    shutil.copy2(src_pdf, dest_pdf)
                    return dest_pdf
                writer = pypdf.PdfWriter()
                for page_idx in range(s_pg - 1, e_pg):
                    writer.add_page(reader.pages[page_idx])
                with dest_pdf.open("wb") as fh:
                    writer.write(fh)
                return dest_pdf
        except (OSError, ValueError, RuntimeError):
            pass

    shutil.copy2(src_pdf, dest_pdf)
    return dest_pdf


def extract_local_pdf_images(
    pdf_path: Path,
    output_dir: Path,
    *,
    min_dim: int = 16,
    max_images: int = 24,
) -> list[str]:
    """Extract embedded raster images from `pdf_path` into `output_dir`, returning saved filenames."""
    try:
        import fitz
    except ImportError:
        fitz = None

    if fitz is None or not pdf_path.is_file():
        return []

    saved_names: list[str] = []
    seen_xrefs: set[int] = set()
    try:
        with fitz.open(str(pdf_path)) as doc:
            for page_idx, page in enumerate(doc, start=1):
                for img_idx, img_info in enumerate(page.get_images(full=True), start=1):
                    if len(saved_names) >= max_images:
                        return saved_names
                    xref = int(img_info[0])
                    if xref <= 0 or xref in seen_xrefs:
                        continue
                    seen_xrefs.add(xref)
                    extracted = doc.extract_image(xref)
                    if not isinstance(extracted, dict):
                        continue
                    img_bytes = extracted.get("image")
                    if not isinstance(img_bytes, (bytes, bytearray)) or not img_bytes:
                        continue
                    width = int(extracted.get("width") or 0)
                    height = int(extracted.get("height") or 0)
                    if (width and width < min_dim) or (height and height < min_dim):
                        continue
                    ext = str(extracted.get("ext") or "png").lower().lstrip(".")
                    if ext not in {"png", "jpg", "jpeg", "webp", "bmp", "gif"}:
                        ext = "png"
                    output_dir.mkdir(parents=True, exist_ok=True)
                    fname = f"page_{page_idx}_img_{img_idx}.{ext}"
                    (output_dir / fname).write_bytes(bytes(img_bytes))
                    saved_names.append(fname)
    except (OSError, ValueError, RuntimeError):
        return saved_names

    return saved_names


def extract_local_pdf_text(
    pdf_path: Path,
    *,
    max_chars: int = 24000,
    include_page_markers: bool = False,
) -> str:
    """Best-effort PDF text extraction using PyMuPDF, optional `pypdf`, or stdlib FlateDecode."""
    pages = extract_local_pdf_pages(pdf_path)
    total = len(pages)
    if include_page_markers and total >= 1:
        joined = "\n\n".join(
            f"--- PAGE {idx} of {total} ---\n{p}" for idx, p in enumerate(pages, start=1) if p
        )
    else:
        joined = "\n\n".join(p for p in pages if p)
    if len(joined) > max_chars:
        return joined[:max_chars] + "\n... [truncated]"
    return joined or f"[No extractable plain text in {pdf_path.name}]"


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
