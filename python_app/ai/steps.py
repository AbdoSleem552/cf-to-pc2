"""PipelineStep factories for AI problem classification, test generation, and branch setup."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.errors import SkipStep
from ..pipeline.models import PipelineStep, ProblemContext
from . import generation


def make_detect_type_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep for ContestDumper that runs AI problem-type detection."""

    async def _step_detect_type(ctx: ProblemContext) -> str:
        if not (ctx.problem_dir / "statement.md").is_file() and not (
            ctx.problem_dir / "problem.json"
        ).is_file():
            raise SkipStep("No dumped statement files to inspect")

        def _forward_chat(role: str, text: str, append: bool) -> None:
            ctx.emit_chat(
                role, text, step_label="Detect Type (AI)", append_to_last=append
            )

        result = await generation.detect_problem_type_with_ai(
            ctx.problem_dir,
            api_key=api_key,
            model=model,
            save_json=True,
            prompts_dir=prompts_dir,
            on_chat_event=_forward_chat,
        )
        ctx.emit_chat(
            "step",
            f"Saved problem_type.json -> {result.get('problem_type')} "
            f"(interactive={result.get('is_interactive')})",
            step_label="Detect Type (AI)",
            force_emit=True,
        )
        ctx.flow.saved_files.append("problem_type.json")
        ptype = str(result.get("problem_type") or "unknown")
        interactive_tag = " [INTERACTIVE]" if result.get("is_interactive") else ""
        return f"{ptype}{interactive_tag}"

    return PipelineStep("detect_type", "Detect Type (AI)", _step_detect_type)


def make_generate_tests_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep that builds or cycle-refines `generator.py` and `inputs/*.in`."""

    async def _step_generate_tests(ctx: ProblemContext) -> str:
        if not (ctx.problem_dir / "statement.md").is_file() and not (
            ctx.problem_dir / "problem.json"
        ).is_file():
            raise SkipStep("No dumped statement files to inspect")

        def _forward_chat(role: str, text: str, append: bool) -> None:
            ctx.emit_chat(
                role, text, step_label="Generate Tests (AI)", append_to_last=append
            )

        feedback = ctx.pending_cycle_feedback
        ctx.pending_cycle_feedback = None
        if feedback and feedback.get("escaping"):
            escaping = list(feedback["escaping"])
            bucket = str(feedback.get("bucket") or "WA")
            names = ", ".join(str(e.get("solution") or "") for e in escaping)
            ctx.emit_chat(
                "retry",
                f"Refining generator.py via prompts/update_generator.md to catch {bucket}: {names}",
                step_label="Generate Tests (AI)",
                force_emit=True,
            )
            res = await generation.update_generator_with_ai(
                ctx.problem_dir,
                escaping,
                api_key=api_key,
                model=model,
                prompts_dir=prompts_dir,
                on_chat_event=_forward_chat,
            )
            detail = f"Refined {res['count']} test(s) to catch {bucket} ({names})"
        else:
            res = await generation.generate_standard_tests_with_ai(
                ctx.problem_dir,
                api_key=api_key,
                model=model,
                prompts_dir=prompts_dir,
                on_chat_event=_forward_chat,
            )
            detail = f"Generated {res['count']} test(s) in inputs/"

        if "generator.py" not in ctx.flow.saved_files:
            ctx.flow.saved_files.append("generator.py")
        for fname in res["files"]:
            rel = f"inputs/{fname}"
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        ctx.emit_chat(
            "step",
            detail,
            step_label="Generate Tests (AI)",
            force_emit=True,
        )
        return detail

    return PipelineStep(
        "generate_tests",
        "Generate Tests (AI)",
        _step_generate_tests,
        branch="standard",
    )


def _make_dual_script_setup_step(
    *,
    step_key: str,
    step_label: str,
    branch: str,
    prompt_file: str,
    subdir_name: str,
    primary_filename: str,
    judge_filename: str,
    validation_mode: str,
    runner: Callable[..., Any],
) -> PipelineStep:
    async def _step_fn(ctx: ProblemContext) -> str:
        if not (ctx.problem_dir / "statement.md").is_file() and not (
            ctx.problem_dir / "problem.json"
        ).is_file():
            raise SkipStep("No dumped statement files to inspect")

        def _forward_chat(role: str, text: str, append: bool) -> None:
            ctx.emit_chat(role, text, step_label=step_label, append_to_last=append)

        feedback = ctx.pending_cycle_feedback
        ctx.pending_cycle_feedback = None
        if feedback:
            mode = str(feedback.get("mode") or "")
            sols = ", ".join(
                str(x.get("solution") or "")
                for x in (feedback.get("solutions") or [])
            )
            ctx.emit_chat(
                "retry",
                f"Repairing {branch} scripts ({mode}: {sols}) via prompts/{prompt_file}",
                step_label=step_label,
                force_emit=True,
            )

        res = await runner(
            ctx.problem_dir, feedback=feedback, on_chat_event=_forward_chat
        )

        from pc2_bridge import build_cdp

        cdp_dir = ctx.problem_dir / subdir_name / "cdp" / "config"
        judge_path = Path(str(res["validator_path"]))
        build_cdp(
            cdp_dir,
            ctx.problem_dir / "inputs",
            timeout_sec=5,
            allow_missing_ans=True,
            interactive_validator=judge_path,
            validation_mode=validation_mode,
            execution_mode=branch,
        )

        for rel in (
            f"{subdir_name}/{primary_filename}",
            f"{subdir_name}/{judge_filename}",
            f"{subdir_name}/cdp/config/custom/problem.yaml",
        ):
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)
        for fname in res["files"]:
            rel = f"inputs/{fname}"
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        action_word = "Repaired" if feedback else "Built"
        detail = f"{action_word} {judge_filename} + {res['count']} {branch} test(s)"
        ctx.emit_chat("step", detail, step_label=step_label, force_emit=True)
        return detail

    return PipelineStep(step_key, step_label, _step_fn, branch=branch)


def make_pdf_extract_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a trunk PipelineStep extracting statement & samples when `problem_type == 'pdf_only'`."""

    async def _step_pdf_extract(ctx: ProblemContext) -> str:
        def _forward_chat(role: str, text: str, append: bool) -> None:
            ctx.emit_chat(
                role, text, step_label="Extract PDF (AI)", append_to_last=append
            )

        res = await generation.extract_pdf_statement_with_ai(
            ctx.problem_dir,
            api_key=api_key,
            model=model,
            prompts_dir=prompts_dir,
            on_chat_event=_forward_chat,
        )
        for rel in (
            "statement.md",
            "problem_type.json",
            *(res.get("saved_samples") or []),
        ):
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)
        detail = f"Extracted {res.get('problem_type', 'standard')} statement from PDF"
        ctx.emit_chat("step", detail, step_label="Extract PDF (AI)", force_emit=True)
        return detail

    return PipelineStep("pdf_extract", "Extract PDF (AI)", _step_pdf_extract)


def make_checker_setup_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep for multi-answer (`custom_checker`) generator.py + CLICS checker.py."""

    async def _run(prob_dir: Path, **kw: Any) -> dict[str, Any]:
        return await generation.generate_custom_checker_suite_with_ai(
            prob_dir, api_key=api_key, model=model, prompts_dir=prompts_dir, **kw
        )

    return _make_dual_script_setup_step(
        step_key="checker_setup",
        step_label="Checker Gen & Judge (AI)",
        branch="custom_checker",
        prompt_file="custom_checker.md",
        subdir_name="custom_checker",
        primary_filename="generator.py",
        judge_filename="checker.py",
        validation_mode="custom",
        runner=_run,
    )


def make_interactive_setup_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep for interactive problems (AI generator.py + PC^2 CLICS validator.py)."""

    async def _run(prob_dir: Path, **kw: Any) -> dict[str, Any]:
        return await generation.generate_interactive_suite_with_ai(
            prob_dir, api_key=api_key, model=model, prompts_dir=prompts_dir, **kw
        )

    return _make_dual_script_setup_step(
        step_key="interactive_setup",
        step_label="Interactive Gen & Validator (AI)",
        branch="interactive",
        prompt_file="interactive_validator.md",
        subdir_name="interactive",
        primary_filename="generator.py",
        judge_filename="validator.py",
        validation_mode="custom interactive",
        runner=_run,
    )


def make_comm_setup_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep for communication problems (AI generator.py + two-pass harness.py)."""

    async def _run(prob_dir: Path, **kw: Any) -> dict[str, Any]:
        return await generation.generate_communication_suite_with_ai(
            prob_dir, api_key=api_key, model=model, prompts_dir=prompts_dir, **kw
        )

    return _make_dual_script_setup_step(
        step_key="comm_setup",
        step_label="Comm Gen & Harness (AI)",
        branch="communication",
        prompt_file="communication_runner.md",
        subdir_name="communication",
        primary_filename="generator.py",
        judge_filename="harness.py",
        validation_mode="custom",
        runner=_run,
    )


def make_output_only_setup_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep for output-only problems (fixed input extractor.py + checker.py)."""

    async def _run(prob_dir: Path, **kw: Any) -> dict[str, Any]:
        return await generation.generate_output_only_suite_with_ai(
            prob_dir, api_key=api_key, model=model, prompts_dir=prompts_dir, **kw
        )

    return _make_dual_script_setup_step(
        step_key="output_only_setup",
        step_label="Output-Only Prep & Judge (AI)",
        branch="output_only",
        prompt_file="output_only.md",
        subdir_name="output_only",
        primary_filename="extractor.py",
        judge_filename="checker.py",
        validation_mode="custom",
        runner=_run,
    )


__all__ = [
    "make_checker_setup_pipeline_step",
    "make_comm_setup_pipeline_step",
    "make_detect_type_pipeline_step",
    "make_generate_tests_pipeline_step",
    "make_interactive_setup_pipeline_step",
    "make_output_only_setup_pipeline_step",
    "make_pdf_extract_pipeline_step",
]
