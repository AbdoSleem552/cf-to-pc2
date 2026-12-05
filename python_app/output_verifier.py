from __future__ import annotations

import asyncio
import datetime as dt
import json
import math
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pc2_bridge import (
    SubmissionSpec,
    extension_to_pc2_language,
    run_interactive_in_pc2,
    run_solutions_in_pc2,
)

from .cf_parser import is_valid_submission_source
from .config import load_config
from .dumper import (
    GraphTransition,
    PipelineStep,
    ProblemContext,
    SkipStep,
    is_interactive_problem_dir,
)

SUPPORTED_PC2_EXTENSIONS = {".cpp", ".cc", ".cxx", ".c++", ".c", ".py", ".java"}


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
    """Return (mode, eps, case_insensitive_yes_no) from problem_type.json / statement.md."""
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
        return is_valid_submission_source(path.read_text(encoding="utf-8", errors="replace"))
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


async def _execute_solutions_in_pc2(
    problem_dir: Path,
    solution_files: list[Path],
    output_dir: Path,
    rel_prefix: str,
    *,
    pc2_dir: Path | None = None,
    add_tl_margin: bool = True,
    allow_missing_ans: bool = True,
    on_log: Callable[[str], None] | None = None,
) -> tuple[list[Path], list[Any], list[dict[str, Any]], list[str]]:
    inputs_dir = problem_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    cfg = load_config()
    effective_pc2 = pc2_dir or (Path(cfg.pc2_dir) if cfg.pc2_dir else None)
    timeout_sec = parse_time_limit_seconds(
        problem_dir, default_sec=5, add_margin=add_tl_margin
    )

    specs = [
        SubmissionSpec(path=p, language=extension_to_pc2_language(p))
        for p in solution_files
    ]
    results = await asyncio.to_thread(
        run_solutions_in_pc2,
        inputs_dir,
        specs,
        output_dir=output_dir,
        pc2_dir=effective_pc2,
        timeout_sec=timeout_sec,
        allow_missing_ans=allow_missing_ans,
        on_log=on_log,
    )

    summary_items: list[dict[str, Any]] = []
    saved_files: list[str] = []
    for res in results:
        sol_name = res.solution_path.stem
        outputs_rel = {
            tc_stem: f"{rel_prefix}/{sol_name}/{tc_stem}.out"
            for tc_stem in sorted(res.testcase_outputs.keys())
        }
        saved_files.extend(outputs_rel.values())
        verdict_rel = f"{rel_prefix}/{sol_name}/verdict.txt"
        if (output_dir / sol_name / "verdict.txt").is_file():
            saved_files.append(verdict_rel)
        summary_items.append(
            {
                "solution": res.solution_path.name,
                "stem": sol_name,
                "language": res.language,
                "run_id": res.run_id,
                "verdict_line": res.verdict_line,
                "compile_error": res.compile_error,
                "verdict_file": verdict_rel,
                "outputs": outputs_rel,
            }
        )

    return in_files, results, summary_items, saved_files


async def run_ac_solutions_in_pc2_for_problem(
    problem_dir: Path,
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run 1..4 AC solutions on `inputs/*.in` inside PC^2 and save outputs to `ac_outputs/`."""
    inputs_dir = problem_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    if not in_files:
        raise SkipStep("No generated inputs in inputs/")

    ac_files = find_ac_solutions(problem_dir, max_solutions=max_ac)
    if not ac_files:
        raise SkipStep("No runnable AC solutions in solutions/AC/")

    ac_out_dir = problem_dir / "ac_outputs"
    in_files, results, summary_items, saved_files = await _execute_solutions_in_pc2(
        problem_dir,
        ac_files,
        ac_out_dir,
        "ac_outputs",
        pc2_dir=pc2_dir,
        add_tl_margin=True,
        allow_missing_ans=True,
        on_log=on_log,
    )

    summary_payload = {
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "input_count": len(in_files),
        "ac_count": len(results),
        "solutions": summary_items,
    }
    summary_path = ac_out_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    saved_files.append("ac_outputs/summary.json")

    return {
        "summary_path": str(summary_path),
        "ac_count": len(results),
        "input_count": len(in_files),
        "solutions": summary_items,
        "saved_files": saved_files,
    }


def _try_parse_float(tok: str) -> float | None:
    try:
        val = float(tok)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def _preview_text(text: str, limit: int = 180) -> str:
    clean = text.strip().replace("\r\n", "\n")
    return clean if len(clean) <= limit else clean[:limit] + "..."


def _collect_ac_outputs_by_solution(problem_dir: Path) -> dict[str, dict[str, str]]:
    """Return {solution_name: {testcase_stem: raw_output_text}} from `ac_outputs/`."""
    ac_out_dir = problem_dir / "ac_outputs"
    if not ac_out_dir.is_dir():
        return {}

    collected: dict[str, dict[str, str]] = {}
    summary_path = ac_out_dir / "summary.json"
    sol_dirs: list[tuple[str, Path]] = []

    if summary_path.is_file():
        try:
            data = json.loads(summary_path.read_text(encoding="utf-8"))
            for item in data.get("solutions") or []:
                stem = str(item.get("stem") or "")
                name = str(item.get("solution") or stem)
                if stem and (ac_out_dir / stem).is_dir():
                    sol_dirs.append((name, ac_out_dir / stem))
        except (OSError, json.JSONDecodeError):
            pass

    if not sol_dirs:
        for d in sorted(ac_out_dir.iterdir()):
            if d.is_dir():
                sol_dirs.append((d.name, d))

    for sol_name, s_dir in sol_dirs:
        tc_map: dict[str, str] = {}
        for out_file in sorted(s_dir.glob("*.out")):
            tc_map[out_file.stem] = out_file.read_text(
                encoding="utf-8", errors="replace"
            )
        if tc_map:
            collected[sol_name] = tc_map

    return collected


def verify_ac_outputs_for_problem(
    problem_dir: Path,
    *,
    eps_override: float | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Compare 1..4 AC outputs per testcase, average floats, and warn if diff > EPS."""
    inputs_dir = problem_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    if not in_files:
        raise SkipStep("No generated inputs in inputs/")

    sol_outputs = _collect_ac_outputs_by_solution(problem_dir)
    if not sol_outputs:
        raise SkipStep("No AC solution outputs found in ac_outputs/")

    mode, detected_eps, case_insensitive = resolve_problem_verification_mode(problem_dir)
    eps = eps_override if eps_override is not None else detected_eps
    is_float = mode == "float_tolerance" or eps is not None
    if is_float and eps is None:
        eps = 1e-6

    outputs_dir = problem_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)

    sol_names = list(sol_outputs.keys())
    warnings: list[dict[str, Any]] = []
    per_test: list[dict[str, Any]] = []
    saved_files: list[str] = []

    def warn(msg: str) -> None:
        if on_warning:
            on_warning(msg)

    for in_file in in_files:
        stem = in_file.stem
        present: list[tuple[str, str]] = [
            (name, sol_outputs[name][stem])
            for name in sol_names
            if stem in sol_outputs[name]
        ]

        if not present:
            w = {
                "testcase": in_file.name,
                "reason": "missing_all_outputs",
                "message": f"No AC solution produced output for {in_file.name}",
            }
            warnings.append(w)
            warn(f"[WARNING] {in_file.name}: {w['message']}")
            per_test.append({"testcase": in_file.name, "status": "missing"})
            continue

        if len(present) < len(sol_names):
            missing_sols = [n for n in sol_names if stem not in sol_outputs[n]]
            msg = (
                f"{in_file.name}: missing output from {', '.join(missing_sols)}"
            )
            warnings.append(
                {
                    "testcase": in_file.name,
                    "reason": "missing_solution_output",
                    "missing_solutions": missing_sols,
                    "message": msg,
                }
            )
            warn(f"[WARNING] {msg}")

        canonical_text = present[0][1]
        test_status = "match"
        test_max_diff: float | None = None

        if is_float:
            assert eps is not None
            tokenized = [(name, txt.split()) for name, txt in present]
            lengths = {len(toks) for _, toks in tokenized}
            if len(lengths) != 1:
                test_status = "warning_mismatch"
                diff_entries = [
                    {
                        "solution": name,
                        "token_count": len(toks),
                        "output": _preview_text(txt),
                    }
                    for name, txt in present
                    for toks in [txt.split()]
                ]
                msg = (
                    f"{in_file.name}: float token count mismatch across AC solutions: "
                    + " | ".join(
                        f"{d['solution']}={d['output']!r}" for d in diff_entries
                    )
                )
                warnings.append(
                    {
                        "testcase": in_file.name,
                        "reason": "token_count_mismatch",
                        "solutions": diff_entries,
                        "message": msg,
                    }
                )
                warn(f"[WARNING] {msg}")
            else:
                num_tokens = len(tokenized[0][1])
                averaged_tokens: list[str] = []
                tc_max_diff = 0.0
                tc_differing: list[dict[str, Any]] = []

                for tok_idx in range(num_tokens):
                    raw_col = [(name, toks[tok_idx]) for name, toks in tokenized]
                    parsed_col = [
                        (name, tok, _try_parse_float(tok))
                        for name, tok in raw_col
                    ]
                    if all(val is not None for _, _, val in parsed_col):
                        vals = [float(val) for _, _, val in parsed_col if val is not None]
                        avg = sum(vals) / len(vals)
                        denom = max(1.0, abs(avg))
                        for name, raw_tok, val in parsed_col:
                            assert val is not None
                            err = abs(val - avg) / denom
                            tc_max_diff = max(tc_max_diff, err)
                            if err > eps:
                                tc_differing.append(
                                    {
                                        "token_index": tok_idx,
                                        "solution": name,
                                        "value": raw_tok,
                                        "avg": avg,
                                        "diff": err,
                                        "eps": eps,
                                        "output": _preview_text(sol_outputs[name][stem]),
                                    }
                                )
                        averaged_tokens.append(f"{avg:.15g}")
                    else:
                        first_tok = raw_col[0][1]
                        for name, raw_tok in raw_col[1:]:
                            cmp_a = first_tok.upper() if case_insensitive else first_tok
                            cmp_b = raw_tok.upper() if case_insensitive else raw_tok
                            if cmp_a != cmp_b:
                                tc_differing.append(
                                    {
                                        "token_index": tok_idx,
                                        "solution": name,
                                        "value": raw_tok,
                                        "expected_token": first_tok,
                                        "output": _preview_text(sol_outputs[name][stem]),
                                    }
                                )
                        averaged_tokens.append(first_tok)

                canonical_text = " ".join(averaged_tokens) + ("\n" if averaged_tokens else "")
                test_max_diff = tc_max_diff
                if tc_differing:
                    test_status = "warning_eps_exceeded"
                    details_str = " | ".join(
                        f"{d['solution']}={d['output']!r} "
                        f"(tok#{d['token_index']}={d['value']!r}, diff={d['diff']:.3g})"
                        if isinstance(d.get("diff"), float)
                        else f"{d['solution']}={d['output']!r} (tok#{d['token_index']}={d['value']!r})"
                        for d in tc_differing
                    )
                    msg = (
                        f"{in_file.name}: float diff > EPS ({eps:g}): {details_str}"
                    )
                    warnings.append(
                        {
                            "testcase": in_file.name,
                            "reason": "eps_exceeded",
                            "eps": eps,
                            "max_diff": tc_max_diff,
                            "differing_solutions": tc_differing,
                            "message": msg,
                        }
                    )
                    warn(f"[WARNING] {msg}")
        else:
            # Standard exact-token (or case-insensitive YES/NO) comparison.
            normalized_lists = [
                (
                    name,
                    [t.upper() if case_insensitive else t for t in txt.split()],
                    txt,
                )
                for name, txt in present
            ]
            signatures = [tuple(toks) for _, toks, _ in normalized_lists]
            counts = Counter(signatures)
            majority_sig, _ = counts.most_common(1)[0]
            # Pick canonical text from a solution matching the majority signature.
            for _name, toks, raw_txt in normalized_lists:
                if tuple(toks) == majority_sig:
                    norm_txt = raw_txt.replace("\r\n", "\n")
                    canonical_text = norm_txt if norm_txt.endswith("\n") else norm_txt + "\n"
                    break

            if len(counts) > 1:
                test_status = "warning_mismatch"
                diff_entries = [
                    {
                        "solution": name,
                        "matches_majority": tuple(toks) == majority_sig,
                        "output": _preview_text(raw_txt),
                    }
                    for name, toks, raw_txt in normalized_lists
                    if tuple(toks) != majority_sig
                ]
                if not diff_entries:
                    diff_entries = [
                        {"solution": name, "output": _preview_text(raw_txt)}
                        for name, _, raw_txt in normalized_lists
                    ]
                ref_preview = _preview_text(canonical_text)
                msg = (
                    f"{in_file.name}: differing AC output vs {ref_preview!r}: "
                    + " | ".join(
                        f"{d['solution']}={d['output']!r}" for d in diff_entries
                    )
                )
                warnings.append(
                    {
                        "testcase": in_file.name,
                        "reason": "standard_output_mismatch",
                        "expected_preview": ref_preview,
                        "differing_solutions": diff_entries,
                        "message": msg,
                    }
                )
                warn(f"[WARNING] {msg}")

        out_ans_path = outputs_dir / f"{stem}.ans"
        out_ans_path.write_text(canonical_text, encoding="utf-8")
        saved_files.append(f"outputs/{stem}.ans")

        in_ans_path = inputs_dir / f"{stem}.ans"
        in_ans_path.write_text(canonical_text, encoding="utf-8")
        saved_files.append(f"inputs/{stem}.ans")

        per_test.append(
            {
                "testcase": in_file.name,
                "status": test_status,
                "solutions_checked": len(present),
                "max_diff": test_max_diff,
            }
        )

    matched_count = sum(1 for t in per_test if t["status"] == "match")
    report = {
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "mode": "float_tolerance" if is_float else mode,
        "eps": eps,
        "solutions_used": sol_names,
        "total_tests": len(in_files),
        "matched_tests": matched_count,
        "warning_count": len(warnings),
        "warnings": warnings,
        "per_test": per_test,
    }
    report_path = problem_dir / "verification_report.json"
    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    saved_files.append("verification_report.json")

    return {
        "mode": report["mode"],
        "eps": eps,
        "solutions_used": sol_names,
        "total_tests": len(in_files),
        "matched_tests": matched_count,
        "warning_count": len(warnings),
        "warnings": warnings,
        "report_path": str(report_path),
        "saved_files": saved_files,
    }


def make_run_ac_pc2_pipeline_step(
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep that runs 1..4 AC solutions on `inputs/*.in` using PC^2."""

    async def _step_run_ac_pc2(ctx: ProblemContext) -> str:
        res = await run_ac_solutions_in_pc2_for_problem(
            ctx.problem_dir,
            max_ac=max_ac,
            pc2_dir=pc2_dir,
            on_log=lambda m: ctx.emit_chat("tool", m, step_label="Run AC (PC^2)"),
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        summary = f"Ran {res['ac_count']} AC on {res['input_count']} input(s)"
        ctx.emit_chat("step", summary, step_label="Run AC (PC^2)", force_emit=True)
        return summary

    return PipelineStep(
        "run_ac_pc2",
        "Run AC (PC^2)",
        _step_run_ac_pc2,
        branch="standard",
    )


def make_verify_outputs_pipeline_step(
    *,
    eps_override: float | None = None,
) -> PipelineStep:
    """Create a PipelineStep comparing AC outputs (averaging floats + EPS warnings)."""

    async def _step_verify_outputs(ctx: ProblemContext) -> str:
        res = verify_ac_outputs_for_problem(
            ctx.problem_dir,
            eps_override=eps_override,
            on_warning=lambda w: ctx.emit_chat(
                "retry", w, step_label="Verify Outputs", force_emit=True
            ),
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        warn_cnt = int(res["warning_count"])
        total = int(res["total_tests"])
        matched = int(res["matched_tests"])
        mode_tag = f"float(eps={res['eps']:g})" if res["eps"] is not None else res["mode"]
        summary = (
            f"{matched}/{total} matched, {warn_cnt} warning(s) [{mode_tag}]"
            if warn_cnt
            else f"{matched}/{total} matched [{mode_tag}]"
        )
        ctx.emit_chat("step", summary, step_label="Verify Outputs", force_emit=True)
        return summary

    return PipelineStep(
        "verify_outputs",
        "Verify Outputs",
        _step_verify_outputs,
        branch="standard",
    )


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


_NON_AC_REJECTION_VERDICTS = frozenset({"WA", "RE", "TLE"})

BUCKET_CHECK_SPECS: dict[str, BucketCheckSpec] = {
    "WA": BucketCheckSpec(
        bucket="WA",
        step_key="check_wa",
        step_label="Check WA (PC^2)",
        expected_verdict="WA",
        acceptable_verdicts=_NON_AC_REJECTION_VERDICTS,
        require_ans=True,
        add_tl_margin=True,
    ),
    "TLE": BucketCheckSpec(
        bucket="TLE",
        step_key="check_tle",
        step_label="Check TLE (PC^2)",
        expected_verdict="TLE",
        acceptable_verdicts=_NON_AC_REJECTION_VERDICTS,
        require_ans=False,
        add_tl_margin=False,
    ),
    "RE": BucketCheckSpec(
        bucket="RE",
        step_key="check_re",
        step_label="Check RE (PC^2)",
        expected_verdict="RE",
        acceptable_verdicts=_NON_AC_REJECTION_VERDICTS,
        require_ans=False,
        add_tl_margin=True,
    ),
}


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
    if "compilation error" in verdict_part:
        return "CE"
    if "time limit exceeded" in verdict_part:
        return "TLE"
    if "run-time error" in verdict_part or "runtime error" in verdict_part:
        return "RE"
    if (
        "wrong answer" in verdict_part
        or "excessive output" in verdict_part
        or "output format error" in verdict_part
    ):
        return "WA"
    if re.search(r"\byes\b", verdict_part):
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


async def check_solutions_in_pc2_for_problem(
    problem_dir: Path,
    bucket: str,
    *,
    max_solutions: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped WA, TLE, or RE solutions against `inputs/*.in` in PC^2 and check verdicts."""
    bucket_norm = bucket.strip().upper()
    spec = BUCKET_CHECK_SPECS.get(bucket_norm)
    if spec is None:
        raise ValueError(
            f"Unsupported solution check bucket {bucket!r}; expected WA, TLE, or RE."
        )

    inputs_dir = problem_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    if not in_files:
        raise SkipStep("No generated inputs in inputs/")

    if spec.require_ans:
        missing_ans = [f.name for f in in_files if not f.with_suffix(".ans").is_file()]
        if missing_ans:
            raise SkipStep(
                "Missing matching .ans files in inputs/ (run Verify Outputs first)"
            )

    sol_files = find_solutions_by_bucket(
        problem_dir, spec.bucket, max_solutions=max_solutions
    )
    if not sol_files:
        raise SkipStep(f"No runnable {spec.bucket} solutions in solutions/{spec.bucket}/")

    out_dir = problem_dir / "check_outputs" / spec.bucket
    rel_prefix = f"check_outputs/{spec.bucket}"
    in_files, _results, summary_items, saved_files = await _execute_solutions_in_pc2(
        problem_dir,
        sol_files,
        out_dir,
        rel_prefix,
        pc2_dir=pc2_dir,
        add_tl_margin=spec.add_tl_margin,
        allow_missing_ans=not spec.require_ans,
        on_log=on_log,
    )

    warnings: list[dict[str, Any]] = []
    matched_count = 0
    unexpected_ac_count = 0

    def warn(msg: str) -> None:
        if on_warning:
            on_warning(msg)

    for item in summary_items:
        actual = classify_pc2_verdict(str(item.get("verdict_line") or ""))
        matched = actual in spec.acceptable_verdicts
        item["expected_verdict"] = spec.expected_verdict
        item["actual_verdict"] = actual
        item["matched"] = matched

        sol_name = str(item.get("solution") or "")
        verdict_line = str(item.get("verdict_line") or "")
        if matched:
            matched_count += 1
            item["status"] = (
                "matched" if actual == spec.expected_verdict else "rejected_non_ac"
            )
            if actual != spec.expected_verdict and on_log:
                on_log(
                    f"[OK] {sol_name}: rejected as {actual} (non-AC is valid for {spec.bucket})"
                )
        elif actual == "AC":
            unexpected_ac_count += 1
            item["status"] = "unexpected_ac"
            msg = (
                f"[WARNING] {spec.bucket} solution {sol_name} unexpectedly got ACCEPTED (Yes) "
                f"on all {len(in_files)} input(s)! Your test suite did not catch it ({verdict_line})."
            )
            warnings.append(
                {
                    "solution": sol_name,
                    "reason": "unexpected_ac",
                    "expected_verdict": spec.expected_verdict,
                    "actual_verdict": actual,
                    "verdict_line": verdict_line,
                    "message": msg,
                }
            )
            warn(msg)
        else:
            item["status"] = "verdict_mismatch"
            ce = str(item.get("compile_error") or "").strip()
            ce_note = f" | compile error: {_preview_text(ce, 120)}" if ce else ""
            msg = (
                f"[WARNING] {spec.bucket} solution {sol_name} got {actual} instead of "
                f"{spec.expected_verdict} ({verdict_line}){ce_note}"
            )
            warnings.append(
                {
                    "solution": sol_name,
                    "reason": "verdict_mismatch",
                    "expected_verdict": spec.expected_verdict,
                    "actual_verdict": actual,
                    "verdict_line": verdict_line,
                    "compile_error": ce,
                    "message": msg,
                }
            )
            warn(msg)

    summary_payload: dict[str, Any] = {
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "bucket": spec.bucket,
        "expected_verdict": spec.expected_verdict,
        "input_count": len(in_files),
        "checked_count": len(summary_items),
        "matched_count": matched_count,
        "unexpected_ac_count": unexpected_ac_count,
        "warning_count": len(warnings),
        "warnings": warnings,
        "solutions": summary_items,
    }
    summary_path = out_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    saved_files.append(f"{rel_prefix}/summary.json")
    summary_payload["summary_path"] = str(summary_path)
    summary_payload["saved_files"] = saved_files
    return summary_payload


def make_check_bucket_pipeline_step(
    bucket: str,
    *,
    max_solutions: int | None = None,
    pc2_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep checking dumped WA, TLE, or RE solutions inside PC^2."""
    bucket_norm = bucket.strip().upper()
    spec = BUCKET_CHECK_SPECS.get(bucket_norm)
    if spec is None:
        raise ValueError(
            f"Unsupported solution check bucket {bucket!r}; expected WA, TLE, or RE."
        )

    async def _step_check_bucket(ctx: ProblemContext) -> str | GraphTransition:
        res = await check_solutions_in_pc2_for_problem(
            ctx.problem_dir,
            spec.bucket,
            max_solutions=max_solutions,
            pc2_dir=pc2_dir,
            on_log=lambda m: ctx.emit_chat("tool", m, step_label=spec.step_label),
            on_warning=lambda w: ctx.emit_chat(
                "retry", w, step_label=spec.step_label, force_emit=True
            ),
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        summary = format_bucket_check_detail(res)
        ctx.emit_chat("step", summary, step_label=spec.step_label, force_emit=True)

        escaping = [
            {
                "bucket": spec.bucket,
                "solution": str(item.get("solution") or ""),
                "rel_path": f"solutions/{spec.bucket}/{item.get('solution') or ''}",
                "verdict_line": str(item.get("verdict_line") or ""),
                "actual_verdict": str(item.get("actual_verdict") or "AC"),
            }
            for item in (res.get("solutions") or [])
            if item.get("status") == "unexpected_ac"
        ]
        has_gen_node = any(s.key == "generate_tests" for s in ctx.flow.steps)
        if escaping and has_gen_node and ctx.cycle_count < ctx.max_cycles:
            names = ", ".join(e["solution"] for e in escaping)
            return GraphTransition(
                detail=summary,
                jump_to="generate_tests",
                reason=f"{spec.bucket} passed tests: {names}",
                feedback={"bucket": spec.bucket, "escaping": escaping},
            )
        return summary

    return PipelineStep(
        spec.step_key,
        spec.step_label,
        _step_check_bucket,
        cycle_targets=("generate_tests",),
        branch="standard",
    )


def make_check_wa_pipeline_step(
    *, max_solutions: int | None = None, pc2_dir: Path | None = None
) -> PipelineStep:
    return make_check_bucket_pipeline_step(
        "WA", max_solutions=max_solutions, pc2_dir=pc2_dir
    )


def make_check_tle_pipeline_step(
    *, max_solutions: int | None = None, pc2_dir: Path | None = None
) -> PipelineStep:
    return make_check_bucket_pipeline_step(
        "TLE", max_solutions=max_solutions, pc2_dir=pc2_dir
    )


def make_check_re_pipeline_step(
    *, max_solutions: int | None = None, pc2_dir: Path | None = None
) -> PipelineStep:
    return make_check_bucket_pipeline_step(
        "RE", max_solutions=max_solutions, pc2_dir=pc2_dir
    )


async def _run_interactive_bucket_check(
    problem_dir: Path,
    buckets: tuple[str, ...],
    *,
    expect_ac: bool,
    out_subdir: str,
    summary_filename: str,
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    inputs_dir = problem_dir / "inputs"
    in_files = sorted(inputs_dir.glob("*.in")) if inputs_dir.is_dir() else []
    if not in_files:
        raise SkipStep("No generated inputs in inputs/")

    validator_path = problem_dir / "interactive" / "validator.py"
    if not validator_path.is_file():
        raise SkipStep("Missing interactive/validator.py (run Interactive Setup first)")

    tagged_files: list[tuple[str, Path]] = []
    for bucket in buckets:
        for path in find_solutions_by_bucket(
            problem_dir, bucket, max_solutions=max_per_bucket
        ):
            tagged_files.append((bucket, path))
    if not tagged_files:
        b_str = "/".join(buckets)
        raise SkipStep(f"No runnable solutions found in solutions/{{{b_str}}}/")

    cfg = load_config()
    effective_pc2 = pc2_dir or (Path(cfg.pc2_dir) if cfg.pc2_dir else None)
    timeout_sec = parse_time_limit_seconds(problem_dir, default_sec=5)

    specs = [
        SubmissionSpec(path=p, language=extension_to_pc2_language(p))
        for _bucket, p in tagged_files
    ]
    inter_dir = problem_dir / "interactive"
    run_out_dir = inter_dir / out_subdir
    cdp_dir = inter_dir / "cdp" / "config"

    results = await asyncio.to_thread(
        run_interactive_in_pc2,
        inputs_dir,
        specs,
        validator_path,
        output_dir=run_out_dir,
        pc2_dir=effective_pc2,
        cdp_dir=cdp_dir,
        timeout_sec=timeout_sec,
        on_log=on_log,
    )

    warnings: list[dict[str, Any]] = []
    summary_items: list[dict[str, Any]] = []
    saved_files: list[str] = []
    matched_count = 0
    unexpected_ac_count = 0

    def warn(msg: str) -> None:
        if on_warning:
            on_warning(msg)

    for (bucket, sol_path), res in zip(tagged_files, results, strict=True):
        sol_name = sol_path.name
        sol_stem = sol_path.stem
        rel_sub = f"solutions/{bucket}/{sol_name}"
        verdict_line = res.verdict_line
        actual = classify_pc2_verdict(verdict_line)
        j_msg = str(getattr(res, "judge_message", "") or "").strip()

        if res.output_dir is not None:
            for tc_stem, tc_path in sorted(res.testcase_outputs.items()):
                _ = tc_path
                saved_files.append(f"interactive/{out_subdir}/{sol_stem}/{tc_stem}.interaction.log")
            if (res.output_dir / "verdict.txt").is_file():
                saved_files.append(f"interactive/{out_subdir}/{sol_stem}/verdict.txt")
            if (res.output_dir / "judgemessage.txt").is_file():
                saved_files.append(f"interactive/{out_subdir}/{sol_stem}/judgemessage.txt")

        if expect_ac:
            matched = actual == "AC"
            status = "matched" if matched else "ac_failed"
            if matched:
                matched_count += 1
            else:
                msg = (
                    f"[WARNING] Interactive AC solution {sol_name} failed ({actual}: {verdict_line})"
                    + (f" | {j_msg}" if j_msg else "")
                )
                warnings.append(
                    {
                        "bucket": bucket,
                        "solution": sol_name,
                        "actual_verdict": actual,
                        "verdict_line": verdict_line,
                        "judge_message": j_msg,
                        "message": msg,
                    }
                )
                warn(msg)
        else:
            matched = actual in _NON_AC_REJECTION_VERDICTS
            if matched:
                matched_count += 1
                status = "matched" if actual == bucket else "rejected_non_ac"
                if actual != bucket and on_log:
                    on_log(
                        f"[OK] Interactive {bucket} solution {sol_name}: rejected as {actual} (non-AC is valid)"
                    )
            elif actual == "AC":
                unexpected_ac_count += 1
                status = "unexpected_ac"
                msg = (
                    f"[WARNING] Interactive {bucket} solution {sol_name} passed validator with exit 42 (Yes)!"
                    + (f" | {j_msg}" if j_msg else "")
                )
                warnings.append(
                    {
                        "bucket": bucket,
                        "solution": sol_name,
                        "reason": "unexpected_ac",
                        "actual_verdict": actual,
                        "verdict_line": verdict_line,
                        "judge_message": j_msg,
                        "message": msg,
                    }
                )
                warn(msg)
            else:
                status = "verdict_mismatch"
                ce = str(res.compile_error or "").strip()
                note = j_msg or (_preview_text(ce, 120) if ce else "")
                msg = (
                    f"[WARNING] Interactive {bucket} solution {sol_name} finished with {actual} "
                    f"({verdict_line})" + (f" | {note}" if note else "")
                )
                warnings.append(
                    {
                        "bucket": bucket,
                        "solution": sol_name,
                        "reason": "verdict_mismatch",
                        "actual_verdict": actual,
                        "verdict_line": verdict_line,
                        "judge_message": j_msg,
                        "message": msg,
                    }
                )
                warn(msg)

        summary_items.append(
            {
                "bucket": bucket,
                "solution": sol_name,
                "stem": sol_stem,
                "rel_path": rel_sub,
                "language": res.language,
                "run_id": res.run_id,
                "verdict_line": verdict_line,
                "actual_verdict": actual,
                "matched": matched,
                "status": status,
                "judge_message": j_msg,
                "compile_error": res.compile_error,
            }
        )

    payload: dict[str, Any] = {
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "expect_ac": expect_ac,
        "input_count": len(in_files),
        "checked_count": len(summary_items),
        "matched_count": matched_count,
        "unexpected_ac_count": unexpected_ac_count,
        "warning_count": len(warnings),
        "warnings": warnings,
        "solutions": summary_items,
    }
    summary_path = inter_dir / summary_filename
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    saved_files.append(f"interactive/{summary_filename}")
    payload["summary_path"] = str(summary_path)
    payload["saved_files"] = saved_files
    return payload


async def test_interactive_ac_for_problem(
    problem_dir: Path,
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped AC solutions against `interactive/validator.py` (expect exit 42)."""
    return await _run_interactive_bucket_check(
        problem_dir,
        ("AC",),
        expect_ac=True,
        out_subdir="ac_runs",
        summary_filename="ac_summary.json",
        max_per_bucket=max(1, min(4, int(max_ac))),
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


async def test_interactive_wrong_for_problem(
    problem_dir: Path,
    *,
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run dumped WA/TLE/RE solutions against `interactive/validator.py` (expect non-AC)."""
    return await _run_interactive_bucket_check(
        problem_dir,
        ("WA", "TLE", "RE"),
        expect_ac=False,
        out_subdir="wrong_runs",
        summary_filename="wrong_summary.json",
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
        on_log=on_log,
        on_warning=on_warning,
    )


def make_interactive_test_ac_pipeline_step(
    *, max_ac: int = 4, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep validating PC^2 interactive validator on AC solutions (exit 42)."""

    async def _step(ctx: ProblemContext) -> str | GraphTransition:
        res = await test_interactive_ac_for_problem(
            ctx.problem_dir,
            max_ac=max_ac,
            pc2_dir=pc2_dir,
            on_log=lambda m: ctx.emit_chat(
                "tool", m, step_label="Test Interactive AC (PC^2)"
            ),
            on_warning=lambda w: ctx.emit_chat(
                "retry", w, step_label="Test Interactive AC (PC^2)", force_emit=True
            ),
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        matched = int(res["matched_count"])
        total = int(res["checked_count"])
        warn_cnt = int(res["warning_count"])
        summary = (
            f"{matched}/{total} AC passed, {warn_cnt} warning(s)"
            if warn_cnt
            else f"{matched}/{total} AC passed (exit 42)"
        )
        ctx.emit_chat(
            "step", summary, step_label="Test Interactive AC (PC^2)", force_emit=True
        )
        failed = [s for s in (res.get("solutions") or []) if not s.get("matched")]
        has_setup = any(s.key == "interactive_setup" for s in ctx.flow.steps)
        if failed and has_setup and ctx.cycle_count < ctx.max_cycles:
            names = ", ".join(str(x.get("solution") or "") for x in failed)
            return GraphTransition(
                detail=summary,
                jump_to="interactive_setup",
                reason=f"AC failed interactive validator: {names}",
                feedback={"mode": "ac_failed", "solutions": failed},
            )
        return summary

    return PipelineStep(
        "interactive_test_ac",
        "Test Interactive AC (PC^2)",
        _step,
        cycle_targets=("interactive_setup",),
        branch="interactive",
    )


def make_interactive_test_wrong_pipeline_step(
    *, max_per_bucket: int | None = None, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep testing PC^2 interactive validator against WA/TLE/RE solutions."""

    async def _step(ctx: ProblemContext) -> str | GraphTransition:
        res = await test_interactive_wrong_for_problem(
            ctx.problem_dir,
            max_per_bucket=max_per_bucket,
            pc2_dir=pc2_dir,
            on_log=lambda m: ctx.emit_chat(
                "tool", m, step_label="Test Interactive Wrong (PC^2)"
            ),
            on_warning=lambda w: ctx.emit_chat(
                "retry", w, step_label="Test Interactive Wrong (PC^2)", force_emit=True
            ),
        )
        for rel in res["saved_files"]:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        matched = int(res["matched_count"])
        total = int(res["checked_count"])
        warn_cnt = int(res["warning_count"])
        unexp_ac = int(res["unexpected_ac_count"])
        summary = (
            f"{matched}/{total} Wrong rejected, {warn_cnt} warning(s)"
            + (f" ({unexp_ac} got 42!)" if unexp_ac else "")
            if warn_cnt
            else f"{matched}/{total} Wrong rejected"
        )
        ctx.emit_chat(
            "step", summary, step_label="Test Interactive Wrong (PC^2)", force_emit=True
        )
        escaping = [
            s
            for s in (res.get("solutions") or [])
            if s.get("status") == "unexpected_ac"
        ]
        has_setup = any(s.key == "interactive_setup" for s in ctx.flow.steps)
        if escaping and has_setup and ctx.cycle_count < ctx.max_cycles:
            names = ", ".join(str(x.get("solution") or "") for x in escaping)
            return GraphTransition(
                detail=summary,
                jump_to="interactive_setup",
                reason=f"Wrong solution(s) got exit 42: {names}",
                feedback={"mode": "wrong_passed", "solutions": escaping},
            )
        return summary

    return PipelineStep(
        "interactive_test_wrong",
        "Test Interactive Wrong (PC^2)",
        _step,
        cycle_targets=("interactive_setup",),
        branch="interactive",
    )


def make_finish_pipeline_step() -> PipelineStep:
    """Create the terminal End node where both standard and interactive branches converge."""

    async def _step_finish(ctx: ProblemContext) -> str:
        branch_lbl = (
            "interactive" if is_interactive_problem_dir(ctx.problem_dir) else "standard"
        )
        return f"Completed ({branch_lbl} path)"

    return PipelineStep("finish", "End", _step_finish, branch="")
