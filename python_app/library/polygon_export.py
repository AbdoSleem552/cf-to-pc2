"""Polygon folder exporter and HTTP API uploader (based on Polygon's signed HTTP API)."""

from __future__ import annotations

import hashlib
import html as _html
import json
import os
import random
import re
import shutil
import string
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..cf import sanitize_filename

POLYGON_API_BASE = "https://polygon.codeforces.com/api/"
POLYGON_USER_AGENT = "cf-to-pc2-polygon/2.0 (+python urllib)"
POLYGON_ENV_KEY = "POLYGON_API_KEY"
POLYGON_ENV_SECRET = "POLYGON_API_SECRET"

STATEMENT_FILES: tuple[tuple[str, str], ...] = (
    ("legend", "legend.tex"),
    ("input", "input.tex"),
    ("output", "output.tex"),
    ("scoring", "scoring.tex"),
    ("interaction", "interaction.tex"),
    ("notes", "notes.tex"),
    ("tutorial", "tutorial.tex"),
)

_EXT_TO_POLYGON_SOURCE_TYPE: dict[str, str] = {
    ".cpp": "cpp.g++17",
    ".cc": "cpp.g++17",
    ".cxx": "cpp.g++17",
    ".c": "c.gcc",
    ".py": "python.3",
    ".java": "java.21",
    ".kt": "kotlin",
    ".rs": "rust",
    ".go": "go",
}

# Polygon's strict WA/TL/RE tags reject a package build if a wrong solution gets
# a *different* failure verdict on any test (e.g. a CF RE submission getting WA
# or a CF WA submission hitting TL). Tagging all non-AC buckets as "RJ"
# (Rejected / Incorrect) verifies every wrong solution fails without false
# package build failures.
_BUCKET_TO_POLYGON_TAG: dict[str, str] = {
    "AC": "OK",
    "WA": "RJ",
    "TLE": "RJ",
    "RE": "RJ",
}


class PolygonError(RuntimeError):
    """Raised on local Polygon package validation errors or Polygon API `FAILED` responses."""


def _format_polygon_error(method: str, comment: str) -> str:
    """Build a concise, actionable error message while preserving Polygon's raw detail."""
    raw = comment.strip() or "unknown failure"
    low = raw.lower()
    base = f"{method}: {raw}"
    if "wrong apisig" in low or "invalid apikey" in low or "apikey" in low:
        return f"{base} — Check your Polygon API Key and Secret in 3B -> Polygon."
    if "permission denied" in low or "access denied" in low or "not allowed" in low:
        return f"{base} — Ensure your Polygon API key has Write access and you own this problem."
    if "already have such problem" in low or "already exists" in low:
        return (
            f"{base} — Enter the existing Problem ID in 3B -> Polygon to update it, "
            "or rename the problem."
        )
    if method != "problem.create" and "not found" in low and "problem" in low:
        return f"{base} — Clear Problem ID to create a new problem, or verify the ID."
    return base


# ── Polygon API Request Signing ────────────────────────────────────────────────


def _param_text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        raise PolygonError("List values must be expanded by signed_pairs().")
    return str(value)


def signed_pairs(params: dict[str, Any]) -> list[tuple[str, str]]:
    """Expand and lexicographically sort request parameters for Polygon SHA-512 signing."""
    pairs: list[tuple[str, str]] = []
    for name, value in params.items():
        if name == "apiSig" or value is None:
            continue
        if isinstance(value, (list, tuple)):
            for item in value:
                pairs.append((name, _param_text(item)))
        else:
            pairs.append((name, _param_text(value)))
    pairs.sort(key=lambda pair: (pair[0], pair[1]))
    return pairs


def canonical_string(
    method: str, params: dict[str, Any], rand: str, secret: str
) -> str:
    query = "&".join(f"{name}={value}" for name, value in signed_pairs(params))
    return f"{rand}/{method}?{query}#{secret}"


def make_rand(length: int = 6) -> str:
    alphabet = string.ascii_lowercase + string.digits
    rng = random.SystemRandom()
    return "".join(rng.choice(alphabet) for _ in range(length))


def api_signature(
    method: str,
    params: dict[str, Any],
    secret: str,
    *,
    rand: str | None = None,
) -> tuple[str, str]:
    """Compute `(apiSig, canonical_string)` for a Polygon API call."""
    prefix = rand or make_rand()
    canon = canonical_string(method, params, prefix, secret)
    digest = hashlib.sha512(canon.encode("utf-8")).hexdigest()
    return prefix + digest, canon


# ── Polygon HTTP API Client ────────────────────────────────────────────────────


@dataclass(slots=True)
class PolygonStep:
    """Single Polygon HTTP API request in an upload plan."""

    method: str
    params: dict[str, Any]
    note: str = ""


class PolygonClient:
    """Zero-dependency Polygon HTTP API client with automatic retries & rate pacing."""

    def __init__(
        self,
        key: str,
        secret: str,
        *,
        base: str = POLYGON_API_BASE,
        problem_id: str | int | None = None,
        timeout: float = 180.0,
        pause: float = 0.4,
        retries: int = 3,
    ) -> None:
        self.key = key.strip()
        self.secret = secret.strip()
        self.base = base if base.endswith("/") else base + "/"
        self.problem_id: str | None = (
            str(problem_id).strip() if problem_id not in (None, "") else None
        )
        self.timeout = timeout
        self.pause = pause
        self.retries = retries
        self.calls = 0

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        raw: bool = False,
    ) -> Any:
        req_params: dict[str, Any] = dict(params or {})
        req_params.pop("apiSig", None)
        req_params.pop("apiKey", None)
        req_params.pop("time", None)
        if self.problem_id is not None and method.startswith("problem."):
            req_params.setdefault("problemId", self.problem_id)

        attempt = 0
        while True:
            attempt += 1
            signed = dict(req_params)
            signed["apiKey"] = self.key
            signed["time"] = str(int(time.time()))
            signature, _canon = api_signature(method, signed, self.secret)
            body = urllib.parse.urlencode(
                [*signed_pairs(signed), ("apiSig", signature)]
            ).encode("utf-8")
            req = urllib.request.Request(
                self.base + method,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "User-Agent": POLYGON_USER_AGENT,
                },
            )
            self.calls += 1
            if self.pause > 0:
                time.sleep(self.pause)

            status: int | None = None
            payload = b""
            failure: str | None = None
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    status = resp.getcode()
                    payload = resp.read()
            except urllib.error.HTTPError as exc:
                status = exc.code
                payload = exc.read()
            except urllib.error.URLError as exc:
                failure = f"network error: {exc.reason}"
            except (TimeoutError, OSError) as exc:
                failure = f"connection error: {exc}"

            if failure is None and raw and method == "problem.package" and status == 200:
                return payload

            data: dict[str, Any] | None = None
            if payload:
                try:
                    loaded = json.loads(payload.decode("utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except (ValueError, UnicodeDecodeError):
                    data = None

            if failure is not None:
                if attempt <= self.retries:
                    time.sleep(min(10, 2**attempt))
                    continue
                raise PolygonError(f"{method}: {failure}")

            if data is None:
                msg = f"HTTP {status} with non-JSON response"
                if attempt <= self.retries and status is not None and (status >= 500 or status == 429):
                    time.sleep(min(10, 2**attempt))
                    continue
                raise PolygonError(f"{method}: {msg}")

            if data.get("status") == "OK":
                return data.get("result")

            comment = str(data.get("comment") or "").strip()
            low = comment.lower()
            retryable = any(
                tok in low
                for tok in (
                    "rate limit",
                    "too many requests",
                    "try again later",
                    "did not finish",
                    "internal error",
                )
            )
            if retryable and attempt <= self.retries:
                time.sleep(5 * attempt)
                continue
            raise PolygonError(_format_polygon_error(method, comment))

    def create_problem(self, name: str) -> str:
        result = self.call("problem.create", {"name": name})
        if not isinstance(result, dict) or "id" not in result:
            raise PolygonError("problem.create did not return a problem id.")
        self.problem_id = str(result["id"])
        return self.problem_id

    def find_problem_by_name(self, name: str) -> str | None:
        """Look up an existing non-deleted Polygon problem by exact name via `problems.list`."""
        target = name.strip().lower()
        if not target:
            return None
        res = self.call("problems.list", {"name": name.strip(), "showDeleted": False})
        if not isinstance(res, list):
            return None
        for item in res:
            if not isinstance(item, dict):
                continue
            if item.get("deleted"):
                continue
            if str(item.get("name") or "").strip().lower() == target and item.get("id") is not None:
                return str(item["id"])
        return None

    def packages(self) -> list[dict[str, Any]]:
        res = self.call("problem.packages")
        return list(res) if isinstance(res, list) else []


# ── Problem Directory -> Polygon Folder Conversion ─────────────────────────────


def _parse_time_limit_ms(raw: str, default_ms: int = 2000) -> int:
    text = (raw or "").strip().lower()
    if not text:
        return default_ms
    m = re.search(r"(\d+(?:\.\d+)?)\s*(ms|millisecond|s|sec|second)?", text)
    if not m:
        return default_ms
    val = float(m.group(1))
    unit = (m.group(2) or "s").lower()
    ms = round(val) if unit.startswith("ms") else round(val * 1000)
    ms = round(ms / 50) * 50
    return max(250, min(15000, ms))


def _parse_memory_limit_mb(raw: str, default_mb: int = 256) -> int:
    text = (raw or "").strip().lower()
    if not text:
        return default_mb
    m = re.search(r"(\d+(?:\.\d+)?)\s*(gb|gigabyte|mb|megabyte|kb|kilobyte)?", text)
    if not m:
        return default_mb
    val = float(m.group(1))
    unit = (m.group(2) or "mb").lower()
    if unit.startswith("g"):
        mb = round(val * 1024)
    elif unit.startswith("k"):
        mb = max(4, round(val / 1024))
    else:
        mb = round(val)
    return max(4, min(1024, mb))


def _parse_io_files(raw: str) -> tuple[str, str]:
    text = (raw or "").strip()
    if not text or "standard" in text.lower() or "stdin" in text.lower():
        return "stdin", "stdout"
    parts = [p.strip() for p in re.split(r"[/,\n]+", text) if p.strip()]
    if len(parts) >= 2 and "." in parts[0] and "." in parts[1]:
        return parts[0], parts[1]
    return "stdin", "stdout"


_MATH_SPAN_RE = re.compile(
    r"(\$\$.*?\$\$|\$(?:\\.|[^$\n])+\$|\\\[.*?\\\]|\\\(.*?\\\))",
    re.DOTALL,
)

_UNICODE_TEX_MAP: tuple[tuple[str, str], ...] = (
    ("≤", r"$\le$"),
    ("≥", r"$\ge$"),
    ("≠", r"$\ne$"),
    ("×", r"$\times$"),
    ("→", r"$\to$"),
    ("←", r"$\leftarrow$"),
    ("·", r"$\cdot$"),
    ("…", r"\dots"),
    ("−", "-"),
    ("“", "``"),
    ("”", "''"),
    ("‘", "`"),
    ("’", "'"),
)


def _escape_tex_prose(segment: str) -> str:
    """Format a non-math prose segment according to Polygon's LaTeX linter rules."""
    s = _html.unescape(segment)
    # Remove Markdown image embeds ![alt](path) (Polygon API does not accept binary images)
    s = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", s)
    # Remove stray triple-backtick fences (keep inner text cleanly)
    s = re.sub(r"```[A-Za-z0-9_+-]*\n?", "", s)

    # Protect inline code spans `...` and convert to \t{...} with escaped specials
    code_placeholders: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        inner = m.group(1)
        inner = re.sub(r"(?<!\\)([%&#_])", r"\\\1", inner)
        token = f"\x00CODE{len(code_placeholders)}\x00"
        code_placeholders.append(f"\\t{{{inner}}}")
        return token

    s = re.sub(r"`([^`\n]+)`", _stash_code, s)

    # Convert **bold** -> \textbf{...}
    s = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", s)

    # Convert straight double quotes "text" -> ``text'' (Polygon linter rule)
    s = re.sub(r'"([^"\n]+)"', r"``\1''", s)
    # Any remaining lone straight quote -> ''
    s = s.replace('"', "''")

    # Convert typographic dashes: " - ", "—", "–" -> " --- " (Polygon linter rule)
    s = re.sub(r"[ \t]+(?:—|–|-)[ \t]+", " --- ", s)
    s = s.replace("—", "---").replace("–", "--")

    # Escape unescaped TeX specials outside math mode (including stray lone `$` so
    # Polygon's TeX transformer never fails with "Unclosed math text")
    s = re.sub(r"(?<!\\)([%&#_$])", r"\\\1", s)

    # Replace common Unicode math/typography characters
    for ch, rep in _UNICODE_TEX_MAP:
        if ch in s:
            s = s.replace(ch, rep)

    for idx, code_tex in enumerate(code_placeholders):
        s = s.replace(f"\x00CODE{idx}\x00", code_tex)
    return s


def _normalize_cf_math_delimiters(text: str) -> str:
    """Convert Codeforces MathJax `$$$...$$$` / `$$$$$$...$$$$$$` to standard Polygon LaTeX."""
    display_stash: list[str] = []

    def _stash_display(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        tok = f"\x00CFDISP{len(display_stash)}\x00"
        display_stash.append(f"$${inner}$$")
        return tok

    # 1) Codeforces display math: $$$$$$...$$$$$$ -> $$...$$
    text = re.sub(
        r"(?<!\$)\${6}((?:(?!\${3}).)+?)\${6}(?!\$)",
        _stash_display,
        text,
        flags=re.DOTALL,
    )
    # 2) Codeforces inline math: $$$...$$$ -> $...$
    #    Insert a space if two inline spans were immediately adjacent ($$$a$$$$$$b$$$)
    #    so they never merge into a display-math `$$`.
    text = re.sub(
        r"\${3}((?:(?!\${3}).)+?)\${3}(?=\${3})",
        r"$\1$ ",
        text,
        flags=re.DOTALL,
    )
    text = re.sub(
        r"\${3}((?:(?!\${3}).)+?)\${3}",
        r"$\1$",
        text,
        flags=re.DOTALL,
    )
    for idx, disp in enumerate(display_stash):
        text = text.replace(f"\x00CFDISP{idx}\x00", disp)
    return text


def _sanitize_math_span(seg: str) -> str:
    """Normalize a matched math span for Polygon's pdflatex/HTML renderer."""
    if seg.startswith(r"\[") and seg.endswith(r"\]"):
        seg = f"$${seg[2:-2]}$$"
    elif seg.startswith(r"\(") and seg.endswith(r"\)"):
        seg = f"${seg[2:-2]}$"
    # MathJax-only \lt / \gt macros are undefined in standard pdflatex used by Polygon
    seg = re.sub(r"\\lt\b", "<", seg)
    seg = re.sub(r"\\gt\b", ">", seg)
    return seg


def _convert_markdown_bullets(text: str) -> str:
    """Convert contiguous Markdown bullet lines into LaTeX `itemize` blocks."""
    out_lines: list[str] = []
    in_list = False
    for line in text.splitlines():
        m = re.match(r"^\s*[-*]\s+(.+)$", line)
        if m:
            if not in_list:
                out_lines.append(r"\begin{itemize}")
                in_list = True
            out_lines.append(f"  \\item {m.group(1).strip()}")
        else:
            if in_list:
                out_lines.append(r"\end{itemize}")
                in_list = False
            out_lines.append(line)
    if in_list:
        out_lines.append(r"\end{itemize}")
    return "\n".join(out_lines)


def _markdown_to_polygon_tex(md_text: str) -> str:
    """Convert Markdown statement text into Polygon-compliant TeX (preserving math spans)."""
    text = md_text.replace("\r\n", "\n").strip()
    if not text:
        return ""
    text = _normalize_cf_math_delimiters(text)
    text = _convert_markdown_bullets(text)
    parts = _MATH_SPAN_RE.split(text)
    rendered: list[str] = []
    for idx, seg in enumerate(parts):
        if not seg:
            continue
        # Odd indices are matched math spans ($...$, $$...$$, \[...\], \(...\))
        rendered.append(_sanitize_math_span(seg) if idx % 2 == 1 else _escape_tex_prose(seg))
    return "".join(rendered).strip()


def split_statement_markdown_for_polygon(stmt_md: str) -> dict[str, str]:
    """Split `statement.md` into Polygon statement TeX sections (legend/input/output/interaction/notes)."""
    clean = stmt_md.replace("\r\n", "\n").strip()
    if not clean:
        return {}

    lines = clean.splitlines()
    # Drop leading H1 problem title (Polygon renders `name` separately)
    if lines and lines[0].lstrip().startswith("# "):
        lines = lines[1:]
    # Drop Studio metadata banner (**Time Limit:** ... | **Memory Limit:** ...)
    while lines and not lines[0].strip():
        lines = lines[1:]
    if lines and re.match(
        r"^\*\*Time Limit:\*\*.*\*\*Memory Limit:\*\*", lines[0].strip(), re.IGNORECASE
    ):
        lines = lines[1:]

    section_map: dict[str, str] = {
        "input": "input",
        "input format": "input",
        "input specification": "input",
        "output": "output",
        "output format": "output",
        "output specification": "output",
        "interaction": "interaction",
        "interaction protocol": "interaction",
        "communication": "interaction",
        "note": "notes",
        "notes": "notes",
        "explanation": "notes",
        "scoring": "scoring",
        "subtasks": "scoring",
        "example": "_examples",
        "examples": "_examples",
        "sample": "_examples",
        "samples": "_examples",
        "sample tests": "_examples",
    }

    buckets: dict[str, list[str]] = {
        "legend": [],
        "input": [],
        "output": [],
        "interaction": [],
        "scoring": [],
        "notes": [],
        "_examples": [],
    }
    current = "legend"
    for line in lines:
        stripped = line.strip()
        heading_match = re.match(r"^#{2,4}\s+(.+?)\s*$", stripped)
        key_cand = heading_match.group(1).strip().rstrip(":").lower() if heading_match else ""
        if not key_cand and stripped.rstrip(":").lower() in section_map:
            key_cand = stripped.rstrip(":").lower()
        if key_cand in section_map:
            current = section_map[key_cand]
            continue
        buckets[current].append(line)

    out: dict[str, str] = {}
    for key in ("legend", "input", "output", "interaction", "scoring", "notes"):
        body = _markdown_to_polygon_tex("\n".join(buckets[key]))
        if body:
            out[key] = body
    return out


def _select_polygon_builtin_checker(ptype: str, checker_type: str, float_eps: float | None) -> str:
    """Pick the best built-in Polygon `std::*.cpp` checker for standard/float problems."""
    if ptype == "float_tolerance" or checker_type == "float_tolerance" or float_eps is not None:
        eps = float(float_eps) if isinstance(float_eps, (int, float)) else 1e-6
        if eps <= 1e-9:
            return "std::rcmp9.cpp"
        if eps <= 1e-6:
            return "std::rcmp6.cpp"
        return "std::rcmp4.cpp"
    if checker_type == "yes_no_case_insensitive":
        return "std::yesno.cpp"
    return "std::wcmp.cpp"


def _slugify_polygon_problem_name(raw_name: str, fallback: str = "problem") -> str:
    """Create a valid Polygon short problem slug (lowercase letters, digits, hyphens)."""
    slug = re.sub(r"[^a-z0-9-]+", "-", raw_name.strip().lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return slug[:60] or fallback


def export_problem_to_polygon_folder(
    problem_dir: Path,
    dest_dir: Path,
    *,
    problem_name: str = "",
    commit_message: str = "",
    verify_package: bool = True,
    full_package: bool = False,
    access_grants: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Convert a CF-to-PC2 problem directory into a Polygon-push-ready folder."""
    if not problem_dir.is_dir():
        raise FileNotFoundError(f"Problem directory not found: {problem_dir}")

    pj: dict[str, Any] = {}
    pj_path = problem_dir / "problem.json"
    if pj_path.is_file():
        try:
            loaded = json.loads(pj_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                pj = loaded
        except (OSError, json.JSONDecodeError):
            pj = {}

    pt: dict[str, Any] = {}
    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        try:
            loaded = json.loads(pt_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                pt = loaded
        except (OSError, json.JSONDecodeError):
            pt = {}

    raw_title = (
        problem_name.strip()
        or str(pj.get("name") or "").strip()
        or str(pt.get("problem_name") or "").strip()
        or problem_dir.name
    )
    polygon_slug = _slugify_polygon_problem_name(raw_title, fallback=sanitize_filename(problem_dir.name, "problem").lower())
    ptype = str(pt.get("problem_type") or "standard").strip().lower()
    checker_type = str(pt.get("checker_type") or "exact_token").strip().lower()
    raw_eps = pt.get("float_epsilon")
    float_eps = float(raw_eps) if isinstance(raw_eps, (int, float)) else None
    is_communication = ptype == "communication"
    is_interactive = (ptype == "interactive") or (
        bool(pt.get("is_interactive")) and not is_communication
    )

    time_limit_ms = _parse_time_limit_ms(str(pj.get("time_limit") or ""))
    memory_limit_mb = _parse_memory_limit_mb(str(pj.get("memory_limit") or ""))
    in_file_name, out_file_name = _parse_io_files(str(pj.get("input_output") or ""))

    tags_raw = pj.get("tags") or []
    tags_str = (
        ", ".join(str(t).strip() for t in tags_raw if str(t).strip())
        if isinstance(tags_raw, list)
        else str(tags_raw).strip()
    )
    if not tags_str:
        tags_str = "interactive" if is_interactive else "implementation"

    dest_dir.mkdir(parents=True, exist_ok=True)
    stmt_en_dir = dest_dir / "statement" / "english"
    files_dir = dest_dir / "files"
    sols_dir = dest_dir / "solutions"
    tests_dir = dest_dir / "tests"
    val_tests_dir = dest_dir / "validator_tests"
    for d in (stmt_en_dir, files_dir, sols_dir, tests_dir, val_tests_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    # 1) Statement TeX sections
    stmt_md_path = problem_dir / "statement.md"
    stmt_md = (
        stmt_md_path.read_text(encoding="utf-8", errors="replace")
        if stmt_md_path.is_file()
        else str(pj.get("statement_text") or "")
    )
    sections = split_statement_markdown_for_polygon(stmt_md)
    (stmt_en_dir / "name.txt").write_text(raw_title + "\n", encoding="utf-8")
    if not sections:
        sections["legend"] = raw_title
    for key, fname in STATEMENT_FILES:
        if key in sections and sections[key].strip():
            (stmt_en_dir / fname).write_text(sections[key].strip() + "\n", encoding="utf-8")

    # 2) Tests:
    #    - Standard/checker/output_only: samples first (marked sampleCount), then deduplicated inputs/*.in
    #    - Interactive: when secret inputs/*.in exist, use them as the actual validator-checked tests
    #      and attach samples/*.{in,ans} as statement interaction transcripts (testInputForStatements /
    #      testOutputForStatements) so validator.cpp never fails on statement transcripts.
    test_payloads: list[tuple[str, bool]] = []
    seen_hashes: set[str] = set()

    def _norm_nl(content: str) -> str:
        norm = content.replace("\r\n", "\n")
        if not norm.endswith("\n"):
            norm += "\n"
        return norm

    def _add_test(content: str, is_sample: bool) -> None:
        norm = _norm_nl(content)
        h = hashlib.sha256(norm.encode("utf-8")).hexdigest()
        if not is_sample and h in seen_hashes:
            return
        seen_hashes.add(h)
        test_payloads.append((norm, is_sample))

    sample_pairs: list[tuple[str, str]] = []
    samples_src_dir = problem_dir / "samples"
    if samples_src_dir.is_dir():
        for sf in sorted(samples_src_dir.glob("*.in")):
            s_in = sf.read_text(encoding="utf-8", errors="replace")
            ans_f = sf.with_suffix(".ans")
            if not ans_f.is_file():
                ans_f = sf.with_suffix(".out")
            s_out = ans_f.read_text(encoding="utf-8", errors="replace") if ans_f.is_file() else ""
            sample_pairs.append((s_in, s_out))
    elif isinstance(pj.get("samples"), list):
        for s_item in pj["samples"]:
            if isinstance(s_item, dict):
                s_in = str(s_item.get("input_text") or s_item.get("input") or "")
                s_out = str(s_item.get("output_text") or s_item.get("output") or "")
                if s_in.strip():
                    sample_pairs.append((s_in, s_out))

    inputs_src_dir = problem_dir / "inputs"
    input_files = sorted(inputs_src_dir.glob("*.in")) if inputs_src_dir.is_dir() else []

    stmt_overrides: dict[int, tuple[str, str]] = {}
    if is_interactive and input_files:
        for inf in input_files:
            _add_test(inf.read_text(encoding="utf-8", errors="replace"), is_sample=False)
        sample_count = min(len(sample_pairs), len(test_payloads))
        for s_idx in range(sample_count):
            stmt_overrides[s_idx + 1] = sample_pairs[s_idx]
    else:
        for s_in, _s_out in sample_pairs:
            _add_test(s_in, is_sample=True)
        sample_count = sum(1 for _txt, is_s in test_payloads if is_s)
        for inf in input_files:
            _add_test(inf.read_text(encoding="utf-8", errors="replace"), is_sample=False)

    pad_w = max(2, len(str(len(test_payloads))))
    for idx, (txt, _is_s) in enumerate(test_payloads, start=1):
        stem = f"{idx:0{pad_w}d}"
        (tests_dir / f"{stem}.txt").write_text(txt, encoding="utf-8")
        if idx in stmt_overrides:
            s_in_ov, s_out_ov = stmt_overrides[idx]
            if s_in_ov.strip():
                (tests_dir / f"{stem}.stmt.in").write_text(_norm_nl(s_in_ov), encoding="utf-8")
            if s_out_ov.strip():
                (tests_dir / f"{stem}.stmt.out").write_text(_norm_nl(s_out_ov), encoding="utf-8")

    # 3) Solutions from solutions/{AC,WA,TLE,RE}/
    polygon_solutions: list[dict[str, str]] = []
    seen_sol_names: set[str] = set()
    main_assigned = False
    sol_root = problem_dir / "solutions"
    for bucket in ("AC", "WA", "TLE", "RE"):
        bdir = sol_root / bucket
        if not bdir.is_dir():
            continue
        for sol_f in sorted(bdir.iterdir()):
            if not sol_f.is_file():
                continue
            ext = sol_f.suffix.lower()
            src_type = _EXT_TO_POLYGON_SOURCE_TYPE.get(ext)
            if src_type is None:
                continue
            dest_name = sol_f.name
            if dest_name in seen_sol_names:
                dest_name = f"{bucket.lower()}_{sol_f.name}"
            seen_sol_names.add(dest_name)
            shutil.copy2(sol_f, sols_dir / dest_name)
            if bucket == "AC" and not main_assigned:
                tag = "MA"
                main_assigned = True
            else:
                tag = _BUCKET_TO_POLYGON_TAG[bucket]
            polygon_solutions.append(
                {
                    "path": f"solutions/{dest_name}",
                    "name": dest_name,
                    "sourceType": src_type,
                    "tag": tag,
                }
            )

    # 4) Checker / interactor / validator sources
    sources: list[dict[str, str]] = []
    warnings: list[str] = []
    builtin_checker = _select_polygon_builtin_checker(ptype, checker_type, float_eps)

    # Check if user/problem already has native C++ checker/interactor/validator files
    cpp_candidates = (
        (problem_dir / "polygon" / "checker.cpp", "checker.cpp", "checker"),
        (problem_dir / "custom_checker" / "checker.cpp", "checker.cpp", "checker"),
        (problem_dir / "output_only" / "checker.cpp", "checker.cpp", "checker"),
        (problem_dir / "checker.cpp", "checker.cpp", "checker"),
        (problem_dir / "polygon" / "interactor.cpp", "interactor.cpp", "interactor"),
        (problem_dir / "interactive" / "interactor.cpp", "interactor.cpp", "interactor"),
        (problem_dir / "interactor.cpp", "interactor.cpp", "interactor"),
        (problem_dir / "polygon" / "validator.cpp", "validator.cpp", "validator"),
        (problem_dir / "validator.cpp", "validator.cpp", "validator"),
    )
    has_custom_checker_cpp = False
    added_roles: set[str] = set()
    for src_p, out_name, role in cpp_candidates:
        if role in added_roles:
            continue
        if src_p.is_file():
            shutil.copy2(src_p, files_dir / out_name)
            sources.append(
                {
                    "path": f"files/{out_name}",
                    "name": out_name,
                    "sourceType": "cpp.g++17",
                    "role": role,
                }
            )
            added_roles.add(role)
            if role == "checker":
                has_custom_checker_cpp = True

    if ptype in {"custom_checker", "output_only"} and not has_custom_checker_cpp:
        py_chk = (
            problem_dir / "custom_checker" / "checker.py"
            if ptype == "custom_checker"
            else problem_dir / "output_only" / "checker.py"
        )
        if py_chk.is_file():
            shutil.copy2(py_chk, files_dir / "clics_checker.py")
            warnings.append(
                "Polygon checkers require testlib.h C++; saved Python checker at files/clics_checker.py for reference and defaulted checker to std::wcmp.cpp."
            )

    if is_interactive and not any(s.get("role") == "interactor" for s in sources):
        py_val = problem_dir / "interactive" / "validator.py"
        if py_val.is_file():
            shutil.copy2(py_val, files_dir / "clics_validator.py")
            warnings.append(
                "Polygon interactors require testlib.h C++; saved Python validator at files/clics_validator.py for reference."
            )

    # 5) Validator tests (eliminates Polygon's "No validator tests" warning)
    polygon_validator_tests: list[dict[str, str]] = []
    if "validator" in added_roles:
        custom_vt_dir = problem_dir / "polygon" / "validator_tests"
        if custom_vt_dir.is_dir():
            for vt_idx, vtf in enumerate(sorted(custom_vt_dir.iterdir()), start=1):
                if not vtf.is_file():
                    continue
                suf = vtf.suffix.lower()
                if suf == ".valid":
                    verdict = "VALID"
                elif suf == ".invalid":
                    verdict = "INVALID"
                else:
                    continue
                out_name = f"{vt_idx:02d}_{verdict.lower()}.txt"
                content = _norm_nl(vtf.read_text(encoding="utf-8", errors="replace"))
                (val_tests_dir / out_name).write_text(content, encoding="utf-8")
                polygon_validator_tests.append(
                    {"path": f"validator_tests/{out_name}", "verdict": verdict}
                )
        if not polygon_validator_tests and test_payloads:
            # Pick the smallest valid test input as a guaranteed VALID test, and append an extra
            # garbage line after it to guarantee an INVALID test (triggers inf.readEof() failure).
            smallest_valid = min((txt for txt, _is_s in test_payloads), key=len)
            (val_tests_dir / "01_valid.txt").write_text(smallest_valid, encoding="utf-8")
            polygon_validator_tests.append(
                {"path": "validator_tests/01_valid.txt", "verdict": "VALID"}
            )
            invalid_txt = (
                smallest_valid.rstrip("\n")
                + "\n__INVALID_EXTRA_LINE__ -999999999999999999\n"
            )
            (val_tests_dir / "02_invalid.txt").write_text(invalid_txt, encoding="utf-8")
            polygon_validator_tests.append(
                {"path": "validator_tests/02_invalid.txt", "verdict": "INVALID"}
            )

    if not polygon_validator_tests and val_tests_dir.exists():
        shutil.rmtree(val_tests_dir)

    if (problem_dir / "images").is_dir() and any((problem_dir / "images").iterdir()):
        img_dest = dest_dir / "images"
        if img_dest.exists():
            shutil.rmtree(img_dest)
        shutil.copytree(problem_dir / "images", img_dest)
        warnings.append(
            "Polygon API only uploads text statement resources; copied images/ locally for manual upload in Polygon."
        )

    polygon_cfg: dict[str, Any] = {
        "name": polygon_slug,
        "displayName": raw_title,
        "timeLimit": time_limit_ms,
        "memoryLimit": memory_limit_mb,
        "inputFile": in_file_name,
        "outputFile": out_file_name,
        "wellFormed": True,
        "interactive": is_interactive,
        "runTwice": is_communication,
        "tags": tags_str,
        "testset": "tests",
        "sampleCount": sample_count,
        "commitMessage": commit_message.strip() or f"Import from CF-to-PC2 Studio: {raw_title}",
        "statement": {
            "lang": "english",
            "dir": "statement/english",
            "encoding": "UTF-8",
        },
        "sources": sources,
        "solutions": polygon_solutions,
        "tests": {"dir": "tests"},
        "validatorTests": polygon_validator_tests,
        "accesses": list(access_grants or []),
        "package": {"full": bool(full_package), "verify": bool(verify_package)},
    }
    if not has_custom_checker_cpp:
        polygon_cfg["checker"] = builtin_checker

    cfg_path = dest_dir / "problem.json"
    cfg_path.write_text(
        json.dumps(polygon_cfg, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    return {
        "folder": str(dest_dir.resolve()),
        "config_path": str(cfg_path.resolve()),
        "name": polygon_slug,
        "display_name": raw_title,
        "problem_type": ptype,
        "time_limit_ms": time_limit_ms,
        "memory_limit_mb": memory_limit_mb,
        "test_count": len(test_payloads),
        "sample_count": sample_count,
        "solution_count": len(polygon_solutions),
        "validator_test_count": len(polygon_validator_tests),
        "checker": (
            next((s["name"] for s in sources if s.get("role") == "checker"), builtin_checker)
        ),
        "warnings": warnings,
    }


# ── Polygon Folder -> API Steps & Push Execution ───────────────────────────────


def load_polygon_folder(folder: Path) -> dict[str, Any]:
    """Load and validate a Polygon push folder containing `problem.json`."""
    if not folder.is_dir():
        raise PolygonError(f"Polygon folder not found: {folder}")
    cfg_path = folder / "problem.json"
    if not cfg_path.is_file():
        raise PolygonError(f"Missing problem.json in: {folder}")
    try:
        config = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PolygonError(f"Invalid problem.json: {exc}") from exc
    if not isinstance(config, dict) or not str(config.get("name") or "").strip():
        raise PolygonError('problem.json must contain a non-empty "name".')

    config.setdefault("timeLimit", 2000)
    config.setdefault("memoryLimit", 256)
    config.setdefault("inputFile", "stdin")
    config.setdefault("outputFile", "stdout")
    config.setdefault("wellFormed", True)
    config.setdefault("testset", "tests")
    config.setdefault("sampleCount", 0)
    config.setdefault("commitMessage", "Import from CF-to-PC2 Studio")
    config.setdefault("sources", [])
    config.setdefault("solutions", [])
    config.setdefault("statement", {})
    config.setdefault("tests", {})
    config.setdefault("validatorTests", [])
    config.setdefault("accesses", [])
    config.setdefault("package", {})

    for entry in [*config["sources"], *config["solutions"], *config["validatorTests"]]:
        rel = Path(str(entry["path"]))
        full = rel if rel.is_absolute() else (folder / rel)
        if not full.is_file():
            raise PolygonError(f"Missing file referenced in problem.json: {full}")

    return config


def build_polygon_steps(
    config: dict[str, Any],
    folder: Path,
    *,
    existing_tests: int = 0,
    build_package: bool = True,
) -> list[PolygonStep]:
    """Turn a loaded Polygon folder config into ordered Polygon HTTP API calls."""
    steps: list[PolygonStep] = []

    info: dict[str, Any] = {}
    for field in (
        "inputFile",
        "outputFile",
        "timeLimit",
        "memoryLimit",
        "wellFormed",
        "interactive",
        "runTwice",
    ):
        if field in config:
            info[field] = config[field]
    steps.append(PolygonStep("problem.updateInfo", info, "Update limits & I/O"))

    if str(config.get("tags") or "").strip():
        steps.append(
            PolygonStep("problem.saveTags", {"tags": str(config["tags"]).strip()}, "Save tags")
        )

    role_methods = {
        "checker": "problem.setChecker",
        "validator": "problem.setValidator",
        "interactor": "problem.setInteractor",
    }
    checker_set = False
    interactor_set = False
    validator_set = False
    for src in config.get("sources") or []:
        rel = Path(str(src["path"]))
        full = rel if rel.is_absolute() else (folder / rel)
        name = str(src.get("name") or full.name)
        params: dict[str, Any] = {
            "type": "source",
            "name": name,
            "file": full.read_text(encoding="utf-8", errors="replace"),
            "checkExisting": False,
        }
        if src.get("sourceType"):
            params["sourceType"] = str(src["sourceType"])
        steps.append(PolygonStep("problem.saveFile", params, f"Upload source: {name}"))
        role = str(src.get("role") or "").strip()
        if role:
            if role not in role_methods:
                raise PolygonError(f"Unknown source role {role!r} for {name}")
            steps.append(
                PolygonStep(role_methods[role], {role: name}, f"Set {role}: {name}")
            )
            if role == "checker":
                checker_set = True
            elif role == "interactor":
                interactor_set = True
            elif role == "validator":
                validator_set = True

    builtin_chk = str(config.get("checker") or "").strip()
    if builtin_chk and not checker_set:
        steps.append(
            PolygonStep(
                "problem.setChecker",
                {"checker": builtin_chk},
                f"Set built-in checker: {builtin_chk}",
            )
        )
    explicit_interactor = str(config.get("interactor") or "").strip()
    if explicit_interactor and not interactor_set:
        steps.append(
            PolygonStep(
                "problem.setInteractor",
                {"interactor": explicit_interactor},
                f"Set interactor: {explicit_interactor}",
            )
        )
        interactor_set = True

    stmt_cfg = config.get("statement") or {}
    if isinstance(stmt_cfg, dict) and stmt_cfg:
        s_rel = Path(str(stmt_cfg.get("dir") or "statement/english"))
        s_dir = s_rel if s_rel.is_absolute() else (folder / s_rel)
        if s_dir.is_dir():
            lang = str(stmt_cfg.get("lang") or "english")
            s_params: dict[str, Any] = {
                "lang": lang,
                "encoding": str(stmt_cfg.get("encoding") or "UTF-8"),
            }
            name_file = s_dir / "name.txt"
            s_params["name"] = (
                name_file.read_text(encoding="utf-8", errors="replace").strip()
                if name_file.is_file()
                else str(config.get("displayName") or config["name"])
            )
            for field, fname in STATEMENT_FILES:
                f_path = s_dir / fname
                if f_path.is_file():
                    s_params[field] = f_path.read_text(encoding="utf-8", errors="replace")
            steps.append(
                PolygonStep("problem.saveStatement", s_params, f"Upload statement ({lang})")
            )

    t_cfg = config.get("tests") or {}
    t_rel = Path(str(t_cfg.get("dir") or "tests")) if isinstance(t_cfg, dict) else Path("tests")
    t_dir = t_rel if t_rel.is_absolute() else (folder / t_rel)
    if t_dir.is_dir():
        testset = str(config.get("testset") or "tests")
        sample_count = int(config.get("sampleCount") or 0)
        test_files = sorted(p for p in t_dir.iterdir() if p.is_file() and p.suffix == ".txt")
        for idx, tf in enumerate(test_files, start=1):
            t_params: dict[str, Any] = {
                "testset": testset,
                "testIndex": idx,
                "testInput": tf.read_text(encoding="utf-8", errors="replace"),
                "checkExisting": False,
            }
            desc_file = tf.with_suffix(".desc")
            if desc_file.is_file():
                t_params["testDescription"] = desc_file.read_text(
                    encoding="utf-8", errors="replace"
                ).strip()
            if idx <= sample_count:
                t_params["testUseInStatements"] = True
            stmt_in_f = tf.with_name(f"{tf.stem}.stmt.in")
            stmt_out_f = tf.with_name(f"{tf.stem}.stmt.out")
            if stmt_in_f.is_file():
                t_params["testInputForStatements"] = stmt_in_f.read_text(
                    encoding="utf-8", errors="replace"
                )
            if stmt_out_f.is_file():
                t_params["testOutputForStatements"] = stmt_out_f.read_text(
                    encoding="utf-8", errors="replace"
                )
            steps.append(
                PolygonStep(
                    "problem.saveTest",
                    t_params,
                    f"Upload test {idx}/{len(test_files)}"
                    + (" [sample]" if idx <= sample_count else "")
                    + (" (overwrite)" if idx <= existing_tests else ""),
                )
            )

    val_tests = list(config.get("validatorTests") or [])
    if validator_set and val_tests:
        for vt_idx, vt in enumerate(val_tests, start=1):
            rel = Path(str(vt["path"]))
            full = rel if rel.is_absolute() else (folder / rel)
            verdict = str(vt.get("verdict") or "VALID").upper()
            if verdict not in {"VALID", "INVALID"}:
                verdict = "VALID"
            steps.append(
                PolygonStep(
                    "problem.saveValidatorTest",
                    {
                        "testIndex": vt_idx,
                        "testInput": full.read_text(encoding="utf-8", errors="replace"),
                        "testVerdict": verdict,
                        "checkExisting": False,
                    },
                    f"Upload validator test {vt_idx}/{len(val_tests)} [{verdict}]",
                )
            )

    for sol in config.get("solutions") or []:
        rel = Path(str(sol["path"]))
        full = rel if rel.is_absolute() else (folder / rel)
        name = str(sol.get("name") or full.name)
        sol_params: dict[str, Any] = {
            "name": name,
            "file": full.read_text(encoding="utf-8", errors="replace"),
            "checkExisting": False,
        }
        if sol.get("sourceType"):
            sol_params["sourceType"] = str(sol["sourceType"])
        if sol.get("tag"):
            sol_params["tag"] = str(sol["tag"])
        steps.append(
            PolygonStep(
                "problem.saveSolution",
                sol_params,
                f"Upload solution: {name} [{sol.get('tag', 'OK')}]",
            )
        )

    steps.append(
        PolygonStep(
            "problem.commitChanges",
            {
                "message": str(config.get("commitMessage") or "Import from CF-to-PC2 Studio"),
                "minorChanges": False,
            },
            "Commit Polygon working copy",
        )
    )

    for grant in config.get("accesses") or []:
        if not isinstance(grant, dict):
            continue
        login = str(grant.get("login") or grant.get("user") or "").strip()
        access_type = str(
            grant.get("accessType") or grant.get("permission") or "READ"
        ).strip().upper()
        if login and access_type in {"READ", "WRITE", "NONE"}:
            steps.append(
                PolygonStep(
                    "problem.setAccess",
                    {"login": login, "accessType": access_type},
                    f"Grant {access_type} access to '{login}'",
                )
            )

    missing_interactor = bool(config.get("interactive")) and not interactor_set
    if build_package and not missing_interactor:
        pkg = config.get("package") or {}
        steps.append(
            PolygonStep(
                "problem.buildPackage",
                {
                    "full": bool(pkg.get("full", False)),
                    "verify": bool(pkg.get("verify", True)),
                },
                "Build Polygon package",
            )
        )

    return steps


def push_polygon_folder(
    folder: Path,
    *,
    api_key: str = "",
    api_secret: str = "",
    problem_id: str | int | None = None,
    base_url: str = POLYGON_API_BASE,
    dry_run: bool = False,
    build_package: bool = True,
    wait_for_build: bool = False,
    full_package: bool | None = None,
    verify_package: bool | None = None,
    grant_codeforces: str = "",
    pause: float = 0.4,
    poll_interval: float = 8.0,
    on_progress: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """Push a Polygon folder to Polygon via its signed HTTP API."""

    def _emit(pct: float, msg: str) -> None:
        if on_progress is not None:
            on_progress(max(0.0, min(1.0, float(pct))), msg)

    config = load_polygon_folder(folder)
    if full_package is not None:
        config["package"]["full"] = bool(full_package)
    if verify_package is not None:
        config["package"]["verify"] = bool(verify_package)
    cf_level = grant_codeforces.strip().upper()
    if cf_level in {"READ", "WRITE"}:
        existing_accesses = [
            a
            for a in (config.get("accesses") or [])
            if isinstance(a, dict) and str(a.get("login") or "").strip().lower() != "codeforces"
        ]
        existing_accesses.append({"login": "codeforces", "accessType": cf_level})
        config["accesses"] = existing_accesses

    if dry_run:
        steps = build_polygon_steps(
            config, folder, existing_tests=0, build_package=build_package
        )
        _emit(1.0, f"Dry-run ready: {len(steps)} Polygon API call(s) planned.")
        return {
            "dry_run": True,
            "folder": str(folder.resolve()),
            "problem_name": config["name"],
            "problem_id": str(problem_id) if problem_id else None,
            "step_count": len(steps),
            "steps": [{"method": s.method, "note": s.note} for s in steps],
        }

    eff_key = api_key.strip() or os.environ.get(POLYGON_ENV_KEY, "").strip()
    eff_secret = api_secret.strip() or os.environ.get(POLYGON_ENV_SECRET, "").strip()
    if not eff_key or not eff_secret:
        raise PolygonError(
            "Polygon API Key and Secret are required (set them in Polygon Export or "
            f"{POLYGON_ENV_KEY} / {POLYGON_ENV_SECRET})."
        )

    client = PolygonClient(
        eff_key,
        eff_secret,
        base=base_url,
        problem_id=problem_id,
        pause=pause,
    )

    existing_tests = 0
    current_tests: list[Any] = []
    testset_name = str(config.get("testset") or "tests")
    if client.problem_id is None:
        base_name = str(config["name"]).strip()
        _emit(0.04, f"Creating Polygon problem '{base_name}'...")
        try:
            client.create_problem(base_name)
        except PolygonError as exc:
            err_low = str(exc).lower()
            if "already have such problem" not in err_low and "already exists" not in err_low:
                raise
            # Never overwrite an existing Polygon problem without an explicit Problem ID.
            # Do a read-only lookup so the UI error message includes the exact ID if found.
            found_id: str | None = None
            try:
                found_id = client.find_problem_by_name(base_name)
            except PolygonError:
                found_id = None
            if found_id:
                raise PolygonError(
                    f"Polygon problem '{base_name}' already exists (Problem ID: {found_id}). "
                    f"Enter {found_id} in Problem ID to update it, or rename the problem."
                ) from exc
            raise PolygonError(
                f"Polygon problem '{base_name}' already exists on Polygon (or is in your trash). "
                "Enter its Problem ID to update it, or rename the problem."
            ) from exc
    else:
        _emit(0.05, f"Inspecting existing Polygon problem #{client.problem_id}...")
        raw_tests = (
            client.call(
                "problem.tests",
                {"testset": testset_name, "noInputs": True},
            )
            or []
        )
        current_tests = list(raw_tests) if isinstance(raw_tests, list) else []
        existing_tests = len(current_tests)

    steps = build_polygon_steps(
        config,
        folder,
        existing_tests=existing_tests,
        build_package=build_package,
    )

    # When re-uploading tests to an existing Polygon problem, Polygon rejects any
    # saveTest whose content matches another slot ("Test coincides with test #K").
    # Clear the old testset first via problem.deleteTest so new indices & counts
    # replace cleanly without collisions or stale trailing tests.
    has_new_tests = any(s.method == "problem.saveTest" for s in steps)
    if client.problem_id is not None and existing_tests > 0 and has_new_tests:
        existing_indices = sorted(
            int(t["index"])
            for t in (current_tests if isinstance(current_tests, list) else [])
            if isinstance(t, dict) and t.get("index") is not None
        ) or list(range(1, existing_tests + 1))
        _emit(
            0.06,
            f"Clearing {len(existing_indices)} existing test(s) on Polygon #{client.problem_id}...",
        )
        try:
            client.call(
                "problem.deleteTest",
                {
                    "testset": testset_name,
                    "testIndices": ",".join(str(i) for i in existing_indices),
                },
            )
            existing_tests = 0
            steps = build_polygon_steps(
                config,
                folder,
                existing_tests=0,
                build_package=build_package,
            )
        except PolygonError:
            pass

    total = max(1, len(steps))
    package_info: dict[str, Any] | None = None
    _coincide_re = re.compile(r"coincides with test #(\d+)", re.IGNORECASE)

    for idx, step in enumerate(steps, start=1):
        pct = 0.08 + (0.78 if wait_for_build else 0.90) * (idx / total)
        _emit(pct, f"[{idx}/{total}] {step.note}...")
        if step.method == "problem.saveTest":
            # Fallback collision resolver in case deleteTest could not clear old slots:
            # temporarily swap the colliding slot with a unique placeholder, then retry.
            for _attempt in range(4):
                try:
                    res = client.call(step.method, step.params)
                    break
                except PolygonError as exc:
                    m = _coincide_re.search(str(exc))
                    cur_idx = int(step.params.get("testIndex") or 0)
                    if not m:
                        raise
                    other_idx = int(m.group(1))
                    if other_idx == cur_idx:
                        raise
                    client.call(
                        "problem.saveTest",
                        {
                            "testset": str(step.params.get("testset") or testset_name),
                            "testIndex": other_idx,
                            "testInput": f"__cf2pc2_swap_{other_idx}_{make_rand()}__\n",
                            "checkExisting": False,
                        },
                    )
            else:
                res = client.call(step.method, step.params)
        elif step.method == "problem.setAccess":
            try:
                res = client.call(step.method, step.params)
            except PolygonError as exc:
                low_exc = str(exc).lower()
                if "user" in low_exc or "permission" in low_exc:
                    res = client.call(
                        step.method,
                        {
                            "user": step.params.get("login", ""),
                            "permission": step.params.get("accessType", "READ"),
                        },
                    )
                else:
                    raise
        else:
            res = client.call(step.method, step.params)
        if step.method == "problem.buildPackage" and isinstance(res, dict):
            package_info = res

    if wait_for_build and package_info is not None and package_info.get("id") is not None:
        pkg_id = str(package_info["id"])
        deadline = time.time() + 1800.0
        while True:
            pkgs = client.packages()
            cur = next((p for p in pkgs if str(p.get("id")) == pkg_id), None)
            state = str((cur or {}).get("state") or "PENDING")
            _emit(0.92, f"Polygon package #{pkg_id} state: {state}...")
            if state in {"READY", "FAILED"}:
                package_info = cur or package_info
                if state == "FAILED":
                    comment = str(package_info.get("comment") or "Package build failed")
                    raise PolygonError(f"Polygon package #{pkg_id} FAILED: {comment}")
                break
            if time.time() > deadline:
                raise PolygonError(
                    f"Polygon package #{pkg_id} did not finish within 30 minutes."
                )
            time.sleep(max(0.5, poll_interval))

    package_skipped_reason = ""
    if build_package and not any(s.method == "problem.buildPackage" for s in steps):
        package_skipped_reason = (
            "Skipped problem.buildPackage: interactive problem has no C++ testlib.h "
            "interactor.cpp yet (statement, tests, and solutions were committed cleanly)."
        )

    _emit(1.0, f"Pushed to Polygon problem #{client.problem_id} ({client.calls} API calls).")
    return {
        "dry_run": False,
        "folder": str(folder.resolve()),
        "problem_id": client.problem_id,
        "problem_name": config["name"],
        "url": f"https://polygon.codeforces.com/p/{client.problem_id}",
        "api_calls": client.calls,
        "step_count": len(steps),
        "package": package_info,
        "package_skipped_reason": package_skipped_reason,
    }


__all__ = [
    "POLYGON_API_BASE",
    "POLYGON_ENV_KEY",
    "POLYGON_ENV_SECRET",
    "PolygonClient",
    "PolygonError",
    "PolygonStep",
    "api_signature",
    "build_polygon_steps",
    "canonical_string",
    "export_problem_to_polygon_folder",
    "load_polygon_folder",
    "make_rand",
    "push_polygon_folder",
    "signed_pairs",
    "split_statement_markdown_for_polygon",
]
