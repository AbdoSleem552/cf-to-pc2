"""Solution judging & verification facade backed by `python_app.verifier`."""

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

from .config import load_config
from .dumper import (
    GraphTransition,
    PipelineStep,
    ProblemContext,
    SkipStep,
    resolve_active_branch,
)
from .verifier import (
    BUCKET_CHECK_SPECS,
    SUPPORTED_PC2_EXTENSIONS,
    BucketCheckSpec,
    classify_pc2_verdict,
    find_ac_solutions,
    find_solutions_by_bucket,
    format_bucket_check_detail,
    parse_epsilon,
    parse_time_limit_seconds,
    preview_text,
    resolve_problem_verification_mode,
    test_communication_ac_for_problem,
    test_communication_wrong_for_problem,
    test_custom_checker_ac_for_problem,
    test_custom_checker_wrong_for_problem,
    test_interactive_ac_for_problem,
    test_interactive_wrong_for_problem,
    test_output_only_ac_for_problem,
    test_output_only_wrong_for_problem,
    verify_ac_outputs_for_problem,
)

__all__ = [
    "BUCKET_CHECK_SPECS",
    "SUPPORTED_PC2_EXTENSIONS",
    "BucketCheckSpec",
    "check_solutions_in_pc2_for_problem",
    "classify_pc2_verdict",
    "find_ac_solutions",
    "find_solutions_by_bucket",
    "format_bucket_check_detail",
    "make_check_bucket_pipeline_step",
    "make_check_re_pipeline_step",
    "make_check_tle_pipeline_step",
    "make_check_wa_pipeline_step",
    "make_checker_test_ac_pipeline_step",
    "make_checker_test_wrong_pipeline_step",
    "make_comm_test_ac_pipeline_step",
    "make_comm_test_wrong_pipeline_step",
    "make_finish_pipeline_step",
    "make_interactive_test_ac_pipeline_step",
    "make_interactive_test_wrong_pipeline_step",
    "make_output_only_test_ac_pipeline_step",
    "make_output_only_test_wrong_pipeline_step",
    "make_run_ac_pc2_pipeline_step",
    "make_verify_outputs_pipeline_step",
    "parse_epsilon",
    "parse_time_limit_seconds",
    "resolve_problem_verification_mode",
    "run_ac_solutions_in_pc2_for_problem",
    "test_communication_ac_for_problem",
    "test_communication_wrong_for_problem",
    "test_custom_checker_ac_for_problem",
    "test_custom_checker_wrong_for_problem",
    "test_interactive_ac_for_problem",
    "test_interactive_wrong_for_problem",
    "test_output_only_ac_for_problem",
    "test_output_only_wrong_for_problem",
    "verify_ac_outputs_for_problem",
]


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
        mode_tag = (
            f"float(eps={res['eps']:g})" if res["eps"] is not None else res["mode"]
        )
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


def _make_scripted_test_ac_step(
    *,
    step_key: str,
    step_label: str,
    branch: str,
    setup_key: str,
    mode_name: str,
    runner: Callable[..., Any],
    max_ac: int = 4,
    pc2_dir: Path | None = None,
) -> PipelineStep:
    async def _step(ctx: ProblemContext) -> str | GraphTransition:
        res = await runner(
            ctx.problem_dir,
            max_ac=max_ac,
            pc2_dir=pc2_dir,
            on_log=lambda m: ctx.emit_chat("tool", m, step_label=step_label),
            on_warning=lambda w: ctx.emit_chat(
                "retry", w, step_label=step_label, force_emit=True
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
        ctx.emit_chat("step", summary, step_label=step_label, force_emit=True)
        failed = [s for s in (res.get("solutions") or []) if not s.get("matched")]
        has_setup = any(s.key == setup_key for s in ctx.flow.steps)
        if failed and has_setup and ctx.cycle_count < ctx.max_cycles:
            names = ", ".join(str(x.get("solution") or "") for x in failed)
            return GraphTransition(
                detail=summary,
                jump_to=setup_key,
                reason=f"AC failed {mode_name} judge: {names}",
                feedback={"mode": "ac_failed", "solutions": failed},
            )
        return summary

    return PipelineStep(
        step_key,
        step_label,
        _step,
        cycle_targets=(setup_key,),
        branch=branch,
    )


def _make_scripted_test_wrong_step(
    *,
    step_key: str,
    step_label: str,
    branch: str,
    setup_key: str,
    mode_name: str,
    runner: Callable[..., Any],
    max_per_bucket: int | None = None,
    pc2_dir: Path | None = None,
) -> PipelineStep:
    async def _step(ctx: ProblemContext) -> str | GraphTransition:
        res = await runner(
            ctx.problem_dir,
            max_per_bucket=max_per_bucket,
            pc2_dir=pc2_dir,
            on_log=lambda m: ctx.emit_chat("tool", m, step_label=step_label),
            on_warning=lambda w: ctx.emit_chat(
                "retry", w, step_label=step_label, force_emit=True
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
        ctx.emit_chat("step", summary, step_label=step_label, force_emit=True)
        escaping = [
            s
            for s in (res.get("solutions") or [])
            if s.get("status") == "unexpected_ac"
        ]
        has_setup = any(s.key == setup_key for s in ctx.flow.steps)
        if escaping and has_setup and ctx.cycle_count < ctx.max_cycles:
            names = ", ".join(str(x.get("solution") or "") for x in escaping)
            return GraphTransition(
                detail=summary,
                jump_to=setup_key,
                reason=f"Wrong solution(s) passed {mode_name} judge (42): {names}",
                feedback={"mode": "wrong_passed", "solutions": escaping},
            )
        return summary

    return PipelineStep(
        step_key,
        step_label,
        _step,
        cycle_targets=(setup_key,),
        branch=branch,
    )


def make_interactive_test_ac_pipeline_step(
    *, max_ac: int = 4, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep validating PC^2 interactive validator on AC solutions (exit 42)."""
    return _make_scripted_test_ac_step(
        step_key="interactive_test_ac",
        step_label="Test Interactive AC (PC^2)",
        branch="interactive",
        setup_key="interactive_setup",
        mode_name="interactive",
        runner=test_interactive_ac_for_problem,
        max_ac=max_ac,
        pc2_dir=pc2_dir,
    )


def make_interactive_test_wrong_pipeline_step(
    *, max_per_bucket: int | None = None, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep testing PC^2 interactive validator against WA/TLE/RE solutions."""
    return _make_scripted_test_wrong_step(
        step_key="interactive_test_wrong",
        step_label="Test Interactive Wrong (PC^2)",
        branch="interactive",
        setup_key="interactive_setup",
        mode_name="interactive",
        runner=test_interactive_wrong_for_problem,
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
    )


def make_checker_test_ac_pipeline_step(
    *, max_ac: int = 4, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep validating PC^2 custom checker on AC solutions (exit 42)."""
    return _make_scripted_test_ac_step(
        step_key="checker_test_ac",
        step_label="Test Checker AC (PC^2)",
        branch="custom_checker",
        setup_key="checker_setup",
        mode_name="custom_checker",
        runner=test_custom_checker_ac_for_problem,
        max_ac=max_ac,
        pc2_dir=pc2_dir,
    )


def make_checker_test_wrong_pipeline_step(
    *, max_per_bucket: int | None = None, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep testing PC^2 custom checker against WA/TLE/RE solutions."""
    return _make_scripted_test_wrong_step(
        step_key="checker_test_wrong",
        step_label="Test Checker Wrong (PC^2)",
        branch="custom_checker",
        setup_key="checker_setup",
        mode_name="custom_checker",
        runner=test_custom_checker_wrong_for_problem,
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
    )


def make_comm_test_ac_pipeline_step(
    *, max_ac: int = 4, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep validating PC^2 communication harness on AC solutions (exit 42)."""
    return _make_scripted_test_ac_step(
        step_key="comm_test_ac",
        step_label="Test Comm AC (PC^2)",
        branch="communication",
        setup_key="comm_setup",
        mode_name="communication",
        runner=test_communication_ac_for_problem,
        max_ac=max_ac,
        pc2_dir=pc2_dir,
    )


def make_comm_test_wrong_pipeline_step(
    *, max_per_bucket: int | None = None, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep testing PC^2 communication harness against WA/TLE/RE solutions."""
    return _make_scripted_test_wrong_step(
        step_key="comm_test_wrong",
        step_label="Test Comm Wrong (PC^2)",
        branch="communication",
        setup_key="comm_setup",
        mode_name="communication",
        runner=test_communication_wrong_for_problem,
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
    )


def make_output_only_test_ac_pipeline_step(
    *, max_ac: int = 4, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep validating output-only checker on AC solutions (exit 42)."""
    return _make_scripted_test_ac_step(
        step_key="output_only_test_ac",
        step_label="Test Out-Only AC (PC^2)",
        branch="output_only",
        setup_key="output_only_setup",
        mode_name="output_only",
        runner=test_output_only_ac_for_problem,
        max_ac=max_ac,
        pc2_dir=pc2_dir,
    )


def make_output_only_test_wrong_pipeline_step(
    *, max_per_bucket: int | None = None, pc2_dir: Path | None = None
) -> PipelineStep:
    """Create a PipelineStep testing output-only checker against WA/TLE/RE solutions."""
    return _make_scripted_test_wrong_step(
        step_key="output_only_test_wrong",
        step_label="Test Out-Only Wrong (PC^2)",
        branch="output_only",
        setup_key="output_only_setup",
        mode_name="output_only",
        runner=test_output_only_wrong_for_problem,
        max_per_bucket=max_per_bucket,
        pc2_dir=pc2_dir,
    )


def make_finish_pipeline_step() -> PipelineStep:
    """Create the terminal End node where all problem-type branches converge."""

    async def _step_finish(ctx: ProblemContext) -> str:
        branch_lbl = resolve_active_branch(ctx.problem_dir)
        return f"Completed ({branch_lbl} path)"

    return PipelineStep("finish", "End", _step_finish, branch="")
