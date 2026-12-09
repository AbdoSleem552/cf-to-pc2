"""PipelineStep factories for PC^2 solution execution, output comparison, and verdict checks."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..pipeline.models import (
    GraphTransition,
    PipelineStep,
    ProblemContext,
    resolve_active_branch,
)
from . import pc2_checks
from .interactive import (
    test_communication_ac_for_problem,
    test_communication_wrong_for_problem,
    test_custom_checker_ac_for_problem,
    test_custom_checker_wrong_for_problem,
    test_interactive_ac_for_problem,
    test_interactive_wrong_for_problem,
    test_output_only_ac_for_problem,
    test_output_only_wrong_for_problem,
)
from .specs import BUCKET_CHECK_SPECS, format_bucket_check_detail
from .standard import verify_ac_outputs_for_problem


def make_run_ac_pc2_pipeline_step(
    *,
    max_ac: int = 4,
    pc2_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep that runs 1..4 AC solutions on `inputs/*.in` using PC^2."""

    async def _step_run_ac_pc2(ctx: ProblemContext) -> str:
        res = await pc2_checks.run_ac_solutions_in_pc2_for_problem(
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
        res = await pc2_checks.check_solutions_in_pc2_for_problem(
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


__all__ = [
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
]
