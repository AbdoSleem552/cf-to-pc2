from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..cf_parser import is_valid_submission_source

SUPPORTED_PC2_EXTENSIONS = {".cpp", ".cc", ".cxx", ".c++", ".c", ".py", ".java"}
NON_AC_REJECTION_VERDICTS = frozenset({"WA", "RE", "TLE"})


@dataclass(frozen=True)
class BucketCheckSpec:
    """Configuration defining how a non-AC solution bucket is checked in PC^2."""

    bucket: str
    step_key: str
    step_label: str
    expected_verdict: str
    acceptable_verdicts: frozenset[str]
    require_ans: bool
    add_tl_margin: bool


BUCKET_CHECK_SPECS: dict[str, BucketCheckSpec] = {
    "WA": BucketCheckSpec(
        bucket="WA",
        step_key="check_wa",
        step_label="Check WA (PC^2)",
        expected_verdict="WA",
        acceptable_verdicts=NON_AC_REJECTION_VERDICTS,
        require_ans=True,
        add_tl_margin=True,
    ),
    "TLE": BucketCheckSpec(
        bucket="TLE",
        step_key="check_tle",
        step_label="Check TLE (PC^2)",
        expected_verdict="TLE",
        acceptable_verdicts=NON_AC_REJECTION_VERDICTS,
        require_ans=False,
        add_tl_margin=False,
    ),
    "RE": BucketCheckSpec(
        bucket="RE",
        step_key="check_re",
        step_label="Check RE (PC^2)",
        expected_verdict="RE",
        acceptable_verdicts=NON_AC_REJECTION_VERDICTS,
        require_ans=False,
        add_tl_margin=True,
    ),
}


def preview_text(text: str, limit: int = 180) -> str:
    """Truncate text for compact diagnostic messages."""
    clean = text.strip().replace("\r\n", "\n")
    return clean if len(clean) <= limit else clean[:limit] + "..."


def parse_epsilon(raw: Any) -> float | None:
    """Parse epsilon tolerance from numeric or LaTeX/caret string forms."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) and val > 0 else None

    text = str(raw).strip()
    if not text:
        return None

    pow_match = re.search(r"10\s*\^\s*\{?\s*(-?\d+)\s*\}?", text)
    if pow_match:
        return float(10.0 ** int(pow_match.group(1)))

    sci_match = re.search(r"(\d+(?:\.\d+)?)\s*[eE]\s*([+-]?\d+)", text)
    if sci_match:
        return float(f"{sci_match.group(1)}e{sci_match.group(2)}")

    dec_match = re.search(r"\b(0\.\d+)\b", text)
    if dec_match:
        val = float(dec_match.group(1))
        return val if val > 0 else None

    return None


def parse_time_limit_seconds(
    problem_dir: Path,
    default_sec: int = 5,
    *,
    add_margin: bool = True,
) -> int:
    """Read time limit from problem.json (with optional +1s safety margin)."""
    prob_json = problem_dir / "problem.json"
    if not prob_json.is_file():
        return default_sec
    try:
        data = json.loads(prob_json.read_text(encoding="utf-8"))
        raw_tl = str(data.get("time_limit") or "")
        m = re.search(r"([\d.]+)", raw_tl)
        if m:
            sec = float(m.group(1))
            if "ms" in raw_tl.lower() or "millisecond" in raw_tl.lower():
                sec /= 1000.0
            base = max(1, math.ceil(sec))
            return max(2, base + 1) if add_margin else base
    except (OSError, json.JSONDecodeError, ValueError):
        pass
    return default_sec


def resolve_problem_verification_mode(
    problem_dir: Path,
) -> tuple[str, float | None, bool]:
    """Return `(mode, eps, case_insensitive_yes_no)` from problem_type.json / statement.md."""
    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        try:
            pt = json.loads(pt_path.read_text(encoding="utf-8"))
            ptype = str(pt.get("problem_type") or "standard").lower()
            checker = str(pt.get("checker_type") or "").lower()
            eps = parse_epsilon(pt.get("float_epsilon"))
            if ptype == "float_tolerance" or checker == "float_tolerance" or eps is not None:
                return ("float_tolerance", eps or 1e-6, False)
            if checker == "yes_no_case_insensitive":
                return ("standard", None, True)
            return (ptype, None, False)
        except (OSError, json.JSONDecodeError):
            pass

    stmt_path = problem_dir / "statement.md"
    if stmt_path.is_file():
        text = stmt_path.read_text(encoding="utf-8")
        if re.search(r"absolute\s+or\s+relative\s+error", text, re.IGNORECASE):
            eps = parse_epsilon(text) or 1e-6
            return ("float_tolerance", eps, False)

    return ("standard", None, False)


def _is_valid_runnable_solution(path: Path) -> bool:
    if not path.is_file() or path.suffix.lower() not in SUPPORTED_PC2_EXTENSIONS:
        return False
    try:
        return is_valid_submission_source(
            path.read_text(encoding="utf-8", errors="replace")
        )
    except OSError:
        return False


def find_solutions_by_bucket(
    problem_dir: Path,
    bucket: str,
    *,
    max_solutions: int | None = None,
) -> list[Path]:
    """Pick runnable solution files from `<problem_dir>/solutions/<bucket>/`."""
    bucket_norm = bucket.strip().upper()
    bucket_dir = problem_dir / "solutions" / bucket_norm
    if not bucket_dir.is_dir():
        return []

    ordered: list[Path] = []
    seen: set[Path] = set()

    manifest = problem_dir / "solutions" / "manifest.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            for item in data.get("solutions") or []:
                if str(item.get("bucket") or "").upper() != bucket_norm:
                    continue
                rel = str(item.get("file") or "")
                candidate = (problem_dir / "solutions" / rel).resolve()
                if _is_valid_runnable_solution(candidate) and candidate not in seen:
                    seen.add(candidate)
                    ordered.append(candidate)
        except (OSError, json.JSONDecodeError):
            pass

    for path in sorted(bucket_dir.iterdir()):
        resolved = path.resolve()
        if _is_valid_runnable_solution(resolved) and resolved not in seen:
            seen.add(resolved)
            ordered.append(resolved)

    if max_solutions is not None:
        return ordered[: max(1, int(max_solutions))]
    return ordered


def find_ac_solutions(problem_dir: Path, max_solutions: int = 4) -> list[Path]:
    """Pick 1..4 runnable AC solution files from `<problem_dir>/solutions/AC/`."""
    limit = max(1, min(4, int(max_solutions)))
    return find_solutions_by_bucket(problem_dir, "AC", max_solutions=limit)


def classify_pc2_verdict(verdict_line: str) -> str:
    """Classify a raw PC^2 verdict string into AC, WA, TLE, RE, CE, PENDING, MISSING, or OTHER."""
    text = verdict_line.strip()
    if not text or text.upper() == "MISSING":
        return "MISSING"
    match = re.search(r"\bby\s+\S+\s+(.+?)(?:\s+custom\b|$)", text, re.IGNORECASE)
    verdict_part = (match.group(1) if match else text).strip().lower()

    if any(
        tok in verdict_part
        for tok in ("new", "being_judged", "queued", "pending", "judging")
    ):
        return "PENDING"
    if "compilation error" in verdict_part or "compilation-error" in verdict_part:
        return "CE"
    if "time limit exceeded" in verdict_part or "time-limit-exceeded" in verdict_part:
        return "TLE"
    if (
        "run-time error" in verdict_part
        or "runtime error" in verdict_part
        or "run-time-error" in verdict_part
    ):
        return "RE"
    if (
        "wrong answer" in verdict_part
        or "wrong-answer" in verdict_part
        or "excessive output" in verdict_part
        or "output format error" in verdict_part
    ):
        return "WA"
    if re.search(r"\b(?:yes|accepted)\b", verdict_part):
        return "AC"
    return "OTHER"


def format_bucket_check_detail(data: dict[str, Any]) -> str:
    """Format a compact status string from a WA/TLE/RE check summary dict."""
    bucket = str(data.get("bucket") or "?")
    matched = int(data.get("matched_count", 0))
    total = int(data.get("checked_count", 0))
    warn_cnt = int(data.get("warning_count", 0))
    unexp_ac = int(data.get("unexpected_ac_count", 0))
    if warn_cnt:
        extra = f" ({unexp_ac} got AC!)" if unexp_ac else ""
        return f"{matched}/{total} {bucket} matched, {warn_cnt} warning(s){extra}"
    return f"{matched}/{total} {bucket} matched"
