"""PipelineStep factories for AI problem classification, test generation, and branch setup."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..cf import SampleTest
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
    """Create a trunk PipelineStep extracting statement, samples & images when `problem_type == 'pdf_only'`."""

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
        # Keep in-memory DetectedProblem synchronized so Workbench Statement/Limits refresh immediately
        stmt_md = str(res.get("statement_markdown") or "").strip()
        if stmt_md:
            ctx.problem.statement_text = stmt_md
        if res.get("problem_name") and not ctx.problem.name:
            ctx.problem.name = str(res["problem_name"]).strip()
        if res.get("time_limit") and not ctx.problem.time_limit:
            ctx.problem.time_limit = str(res["time_limit"]).strip()
        if res.get("memory_limit") and not ctx.problem.memory_limit:
            ctx.problem.memory_limit = str(res["memory_limit"]).strip()
        if res.get("input_output") and not ctx.problem.input_output:
            ctx.problem.input_output = str(res["input_output"]).strip()
        samples_raw = res.get("samples") or []
        if isinstance(samples_raw, list) and samples_raw:
            ctx.problem.samples = [
                SampleTest(
                    index=i,
                    input_text=str(item.get("input") or ""),
                    output_text=str(item.get("output") or ""),
                )
                for i, item in enumerate(samples_raw, start=1)
                if isinstance(item, dict)
            ]
        saved_images = list(res.get("saved_images") or [])
        if saved_images:
            ctx.problem.image_urls = saved_images

        saved_rels = [
            "problem.json",
            "statement.md",
            "problem_type.json",
            *(["statement.html"] if res.get("statement_html_saved") else []),
            *(res.get("saved_samples") or []),
            *saved_images,
        ]
        for rel in saved_rels:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        n_samples = len(res.get("samples") or [])
        n_imgs = len(saved_images)
        extra_bits = [f"{n_samples} sample(s)"]
        if n_imgs:
            extra_bits.append(f"{n_imgs} image(s)")
        detail = f"Extracted statement ({', '.join(extra_bits)}) from PDF"
        ctx.emit_chat("step", detail, step_label="Extract PDF (AI)", force_emit=True)
        return detail

    return PipelineStep("pdf_extract", "Extract PDF (AI)", _step_pdf_extract)


def make_generate_solution_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a trunk PipelineStep generating a verified AC C++17 solution and filling missing limits."""

    async def _step_generate_solution(ctx: ProblemContext) -> str:
        def _forward_chat(role: str, text: str, append: bool) -> None:
            ctx.emit_chat(
                role, text, step_label="Generate Solution (AI)", append_to_last=append
            )

        res = await generation.generate_reference_solution_with_ai(
            ctx.problem_dir,
            api_key=api_key,
            model=model,
            prompts_dir=prompts_dir,
            on_chat_event=_forward_chat,
        )
        if res.get("time_limit") and not ctx.problem.time_limit:
            ctx.problem.time_limit = str(res["time_limit"])
        if res.get("memory_limit") and not ctx.problem.memory_limit:
            ctx.problem.memory_limit = str(res["memory_limit"])
        if res.get("input_output") and not ctx.problem.input_output:
            ctx.problem.input_output = str(res["input_output"])

        for rel in res.get("saved_files") or []:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        tl = str(res.get("time_limit") or "")
        ml = str(res.get("memory_limit") or "")
        v_cnt = int(res.get("verified_samples") or 0)
        parts = ["ai_solution.cpp"]
        if v_cnt > 0:
            parts.append(f"{v_cnt} sample(s) OK")
        elif res.get("compiled"):
            parts.append("compiled OK")
        if tl or ml:
            parts.append(f"{tl} / {ml}".strip(" /"))
        detail = " · ".join(parts)
        ctx.emit_chat("step", detail, step_label="Generate Solution (AI)", force_emit=True)
        return detail

    return PipelineStep(
        "generate_solution", "Generate Solution (AI)", _step_generate_solution
    )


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


def make_polygon_testlib_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a tail PipelineStep generating Polygon C++ `testlib.h` validator/interactor/checker."""

    async def _step_polygon_testlib(ctx: ProblemContext) -> str:
        if not (ctx.problem_dir / "statement.md").is_file() and not (
            ctx.problem_dir / "problem.json"
        ).is_file():
            raise SkipStep("No dumped statement files for Polygon testlib generation")

        def _forward_chat(role: str, text: str, append: bool) -> None:
            ctx.emit_chat(
                role, text, step_label="Polygon Testlib (AI)", append_to_last=append
            )

        res = await generation.generate_polygon_testlib_files_with_ai(
            ctx.problem_dir,
            api_key=api_key,
            model=model,
            prompts_dir=prompts_dir,
            on_chat_event=_forward_chat,
        )
        generated = list(res.get("generated") or [])
        for rel in generated:
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        if res.get("skipped"):
            poly_dir = ctx.problem_dir / "polygon"
            existing = (
                sorted(p.name for p in poly_dir.glob("*.cpp"))
                if poly_dir.is_dir()
                else []
            )
            detail = (
                f"Ready: {', '.join(existing)}" if existing else "Testlib C++ already present"
            )
        else:
            names = ", ".join(Path(r).name for r in generated)
            detail = f"Generated {names}" if names else "Generated Polygon testlib C++"

        ctx.emit_chat("step", detail, step_label="Polygon Testlib (AI)", force_emit=True)
        return detail

    return PipelineStep("polygon_testlib", "Polygon Testlib (AI)", _step_polygon_testlib)


__all__ = [
    "make_checker_setup_pipeline_step",
    "make_comm_setup_pipeline_step",
    "make_detect_type_pipeline_step",
    "make_generate_solution_pipeline_step",
    "make_generate_tests_pipeline_step",
    "make_interactive_setup_pipeline_step",
    "make_output_only_setup_pipeline_step",
    "make_pdf_extract_pipeline_step",
    "make_polygon_testlib_pipeline_step",
]
