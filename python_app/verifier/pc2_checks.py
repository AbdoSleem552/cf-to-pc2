"""PC^2 execution of AC and WA/TLE/RE solutions for standard problem verification."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pc2_bridge import (
    SubmissionSpec,
    extension_to_pc2_language,
    run_solutions_in_pc2,
)

from ..core.config import load_config
from ..core.errors import SkipStep
from .specs import (
    BUCKET_CHECK_SPECS,
    classify_pc2_verdict,
    find_ac_solutions,
    find_solutions_by_bucket,
    parse_time_limit_seconds,
    preview_text,
)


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


async def check_solutions_in_pc2_for_problem(
    problem_dir: Path,
    bucket: str,
    *,
    max_solutions: int | None = None,
    pc2_dir: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Judge dumped WA, TLE, or RE solutions in PC^2 and flag any unexpected verdict / pass."""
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
            ce_note = f" | compile error: {preview_text(ce, 120)}" if ce else ""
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


__all__ = [
    "check_solutions_in_pc2_for_problem",
    "run_ac_solutions_in_pc2_for_problem",
]
