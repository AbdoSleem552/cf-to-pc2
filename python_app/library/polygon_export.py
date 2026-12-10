"""Polygon folder exporter and HTTP API uploader (based on Polygon's signed HTTP API)."""

from __future__ import annotations

import hashlib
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

_BUCKET_TO_POLYGON_TAG: dict[str, str] = {
    "AC": "OK",
    "WA": "WA",
    "TLE": "TL",
    "RE": "RE",
}


class PolygonError(Exception):
    """Raised on local Polygon package validation errors or Polygon API `FAILED` responses."""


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
            raise PolygonError(f"{method}: {comment or 'unknown failure'}")

    def create_problem(self, name: str) -> str:
        result = self.call("problem.create", {"name": name})
        if not isinstance(result, dict) or "id" not in result:
            raise PolygonError("problem.create did not return a problem id.")
        self.problem_id = str(result["id"])
        return self.problem_id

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


def _markdown_to_polygon_tex(md_text: str) -> str:
    """Convert light Markdown formatting into Polygon-friendly TeX."""
    text = md_text.replace("\r\n", "\n").strip()
    if not text:
        return ""
    # Bold **text** -> \textbf{text}
    text = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", text)
    # Inline code `code` -> \t{code}
    text = re.sub(r"`([^`\n]+)`", r"\\t{\1}", text)
    return text


def split_statement_markdown_for_polygon(stmt_md: str) -> dict[str, str]:
    """Split `statement.md` into Polygon statement TeX sections (legend/input/output/interaction/notes)."""
    clean = stmt_md.replace("\r\n", "\n").strip()
    if not clean:
        return {}

    lines = clean.splitlines()
    # Drop leading H1 problem title (Polygon renders `name` separately)
    if lines and lines[0].lstrip().startswith("# "):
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
    is_interactive = bool(pt.get("is_interactive")) or ptype == "interactive"
    is_communication = ptype == "communication"

    time_limit_ms = _parse_time_limit_ms(str(pj.get("time_limit") or ""))
    memory_limit_mb = _parse_memory_limit_mb(str(pj.get("memory_limit") or ""))
    in_file_name, out_file_name = _parse_io_files(str(pj.get("input_output") or ""))

    tags_raw = pj.get("tags") or []
    tags_str = (
        ", ".join(str(t).strip() for t in tags_raw if str(t).strip())
        if isinstance(tags_raw, list)
        else str(tags_raw).strip()
    )

    dest_dir.mkdir(parents=True, exist_ok=True)
    stmt_en_dir = dest_dir / "statement" / "english"
    files_dir = dest_dir / "files"
    sols_dir = dest_dir / "solutions"
    tests_dir = dest_dir / "tests"
    for d in (stmt_en_dir, files_dir, sols_dir, tests_dir):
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

    # 2) Tests: samples first (marked as sampleCount), then deduplicated inputs/*.in
    test_payloads: list[tuple[str, bool]] = []
    seen_hashes: set[str] = set()

    def _add_test(content: str, is_sample: bool) -> None:
        norm = content.replace("\r\n", "\n")
        if not norm.endswith("\n"):
            norm += "\n"
        h = hashlib.sha256(norm.encode("utf-8")).hexdigest()
        if not is_sample and h in seen_hashes:
            return
        seen_hashes.add(h)
        test_payloads.append((norm, is_sample))

    samples_src_dir = problem_dir / "samples"
    if samples_src_dir.is_dir():
        for sf in sorted(samples_src_dir.glob("*.in")):
            _add_test(sf.read_text(encoding="utf-8", errors="replace"), is_sample=True)
    elif isinstance(pj.get("samples"), list):
        for s_item in pj["samples"]:
            if isinstance(s_item, dict):
                s_in = str(s_item.get("input_text") or s_item.get("input") or "")
                if s_in.strip():
                    _add_test(s_in, is_sample=True)

    sample_count = sum(1 for _txt, is_s in test_payloads if is_s)

    inputs_src_dir = problem_dir / "inputs"
    if inputs_src_dir.is_dir():
        for inf in sorted(inputs_src_dir.glob("*.in")):
            _add_test(inf.read_text(encoding="utf-8", errors="replace"), is_sample=False)

    pad_w = max(2, len(str(len(test_payloads))))
    for idx, (txt, _is_s) in enumerate(test_payloads, start=1):
        (tests_dir / f"{idx:0{pad_w}d}.txt").write_text(txt, encoding="utf-8")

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
        (problem_dir / "custom_checker" / "checker.cpp", "checker.cpp", "checker"),
        (problem_dir / "output_only" / "checker.cpp", "checker.cpp", "checker"),
        (problem_dir / "interactive" / "interactor.cpp", "interactor.cpp", "interactor"),
        (problem_dir / "validator.cpp", "validator.cpp", "validator"),
    )
    has_custom_checker_cpp = False
    for src_p, out_name, role in cpp_candidates:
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
    config.setdefault("package", {})

    for entry in [*config["sources"], *config["solutions"]]:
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

    builtin_chk = str(config.get("checker") or "").strip()
    if builtin_chk and not checker_set:
        steps.append(
            PolygonStep(
                "problem.setChecker",
                {"checker": builtin_chk},
                f"Set built-in checker: {builtin_chk}",
            )
        )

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
            steps.append(
                PolygonStep(
                    "problem.saveTest",
                    t_params,
                    f"Upload test {idx}/{len(test_files)}"
                    + (" [sample]" if idx <= sample_count else "")
                    + (" (overwrite)" if idx <= existing_tests else ""),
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

    if build_package:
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
    if client.problem_id is None:
        _emit(0.04, f"Creating Polygon problem '{config['name']}'...")
        client.create_problem(str(config["name"]))
    else:
        _emit(0.04, f"Inspecting existing Polygon problem #{client.problem_id}...")
        current_tests = (
            client.call(
                "problem.tests",
                {"testset": str(config.get("testset") or "tests"), "noInputs": True},
            )
            or []
        )
        existing_tests = len(current_tests) if isinstance(current_tests, list) else 0

    steps = build_polygon_steps(
        config,
        folder,
        existing_tests=existing_tests,
        build_package=build_package,
    )
    total = max(1, len(steps))
    package_info: dict[str, Any] | None = None

    for idx, step in enumerate(steps, start=1):
        pct = 0.08 + (0.78 if wait_for_build else 0.90) * (idx / total)
        _emit(pct, f"[{idx}/{total}] {step.note}...")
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
