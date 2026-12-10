"""Pure-Python pipeline step assembly and single-step dispatch (no UI imports)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..ai import (
    detect_problem_type_with_ai,
    extract_pdf_statement_with_ai,
    generate_communication_suite_with_ai,
    generate_custom_checker_suite_with_ai,
    generate_interactive_suite_with_ai,
    generate_output_only_suite_with_ai,
    generate_polygon_testlib_files_with_ai,
    generate_reference_solution_with_ai,
    generate_standard_tests_with_ai,
    make_checker_setup_pipeline_step,
    make_comm_setup_pipeline_step,
    make_detect_type_pipeline_step,
    make_generate_solution_pipeline_step,
    make_generate_tests_pipeline_step,
    make_interactive_setup_pipeline_step,
    make_output_only_setup_pipeline_step,
    make_pdf_extract_pipeline_step,
    make_polygon_testlib_pipeline_step,
    update_generator_with_ai,
)
from ..bridge import CodeforcesBridgeServer
from ..cf import DetectedContest, ParsedTarget, SolutionDumpConfig, SolutionFetcher
from ..pipeline import (
    PipelineStep,
    ProblemFlowState,
    SkipStep,
    make_dump_solutions_pipeline_step,
    resolve_active_branch,
)
from ..verifier import (
    BUCKET_CHECK_SPECS,
    check_solutions_in_pc2_for_problem,
    format_bucket_check_detail,
    make_check_bucket_pipeline_step,
    make_checker_test_ac_pipeline_step,
    make_checker_test_wrong_pipeline_step,
    make_comm_test_ac_pipeline_step,
    make_comm_test_wrong_pipeline_step,
    make_finish_pipeline_step,
    make_interactive_test_ac_pipeline_step,
    make_interactive_test_wrong_pipeline_step,
    make_output_only_test_ac_pipeline_step,
    make_output_only_test_wrong_pipeline_step,
    make_run_ac_pc2_pipeline_step,
    make_verify_outputs_pipeline_step,
    run_ac_solutions_in_pc2_for_problem,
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

ChatFn = Callable[[str, str, bool], None]
CoroFactory = Callable[[Path, ChatFn], Coroutine[Any, Any, dict[str, Any]]]
FinishHandler = Callable[[dict[str, Any], ProblemFlowState], str]


@dataclass(slots=True)
class PipelineRunConfig:
    """Backend configuration snapshot used to build contest DAG steps."""

    model_ref: str
    pc2_dir: Path | None
    max_ac: int
    solution_config: SolutionDumpConfig
    solution_fetcher: SolutionFetcher
    bridge_server: CodeforcesBridgeServer
    enable_ai_detect_type: bool = True
    enable_pdf_extract: bool = True
    enable_ai_generate_tests: bool = True
    enable_dump_solutions: bool = True
    enable_run_ac_pc2: bool = True
    enable_verify_outputs: bool = True
    enable_check_wa: bool = True
    enable_check_tle: bool = True
    enable_check_re: bool = True
    enable_custom_checker_pipeline: bool = True
    enable_interactive_pipeline: bool = True
    enable_communication_pipeline: bool = True
    enable_output_only_pipeline: bool = True
    enable_polygon_testlib: bool = True


@dataclass(slots=True)
class SingleStepSpec:
    """Executable specification for running an individual pipeline node."""

    step_key: str
    step_label: str
    coro_factory: CoroFactory
    finish_handler: FinishHandler
    require_extension: bool = False


def build_pipeline_steps(
    cfg: PipelineRunConfig, *, contest_kind: str = "contest"
) -> list[PipelineStep]:
    """Assemble the ordered list of enabled `PipelineStep` nodes for a contest run."""
    steps: list[PipelineStep] = []
    pc2_path = cfg.pc2_dir
    model_ref = cfg.model_ref

    if contest_kind == "local_pdf":
        # Dedicated PDF-native workflow across all 5 problem types:
        # 1) Extract statement/samples/images from split PDF
        # 2) Detect problem type
        # 3) Generate verified AC C++17 reference solution + fill missing limits
        # 4) Branch: generate tests/judge + run AC solution to verify & build answers
        steps.append(make_pdf_extract_pipeline_step(model=model_ref))
        if cfg.enable_ai_detect_type:
            steps.append(make_detect_type_pipeline_step(model=model_ref))
        steps.append(make_generate_solution_pipeline_step(model=model_ref))

        if cfg.enable_ai_generate_tests:
            steps.append(make_generate_tests_pipeline_step(model=model_ref))
        if cfg.enable_run_ac_pc2:
            steps.append(
                make_run_ac_pc2_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path)
            )
        if cfg.enable_verify_outputs:
            steps.append(make_verify_outputs_pipeline_step())

        if cfg.enable_custom_checker_pipeline:
            steps.extend(
                [
                    make_checker_setup_pipeline_step(model=model_ref),
                    make_checker_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
                ]
            )
        if cfg.enable_interactive_pipeline:
            steps.extend(
                [
                    make_interactive_setup_pipeline_step(model=model_ref),
                    make_interactive_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
                ]
            )
        if cfg.enable_communication_pipeline:
            steps.extend(
                [
                    make_comm_setup_pipeline_step(model=model_ref),
                    make_comm_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
                ]
            )
        if cfg.enable_output_only_pipeline:
            steps.extend(
                [
                    make_output_only_setup_pipeline_step(model=model_ref),
                    make_output_only_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
                ]
            )
        if cfg.enable_polygon_testlib:
            steps.append(make_polygon_testlib_pipeline_step(model=model_ref))
        steps.append(make_finish_pipeline_step())
        return steps

    if cfg.enable_pdf_extract:
        steps.append(make_pdf_extract_pipeline_step(model=model_ref))
    if cfg.enable_ai_detect_type:
        steps.append(make_detect_type_pipeline_step(model=model_ref))

    any_scripted_branch = any(
        (
            cfg.enable_custom_checker_pipeline,
            cfg.enable_interactive_pipeline,
            cfg.enable_communication_pipeline,
            cfg.enable_output_only_pipeline,
        )
    )

    def _append_dump_solutions() -> None:
        if cfg.enable_dump_solutions:
            steps.append(
                make_dump_solutions_pipeline_step(
                    cfg.bridge_server,
                    config=cfg.solution_config,
                    fetcher=cfg.solution_fetcher,
                )
            )

    if any_scripted_branch:
        _append_dump_solutions()
    if cfg.enable_ai_generate_tests:
        steps.append(make_generate_tests_pipeline_step(model=model_ref))
    if not any_scripted_branch:
        _append_dump_solutions()
    if cfg.enable_run_ac_pc2:
        steps.append(
            make_run_ac_pc2_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path)
        )
    if cfg.enable_verify_outputs:
        steps.append(make_verify_outputs_pipeline_step())
    for bucket, enabled in (
        ("WA", cfg.enable_check_wa),
        ("TLE", cfg.enable_check_tle),
        ("RE", cfg.enable_check_re),
    ):
        if enabled:
            steps.append(make_check_bucket_pipeline_step(bucket, pc2_dir=pc2_path))

    if cfg.enable_custom_checker_pipeline:
        steps.extend(
            [
                make_checker_setup_pipeline_step(model=model_ref),
                make_checker_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
                make_checker_test_wrong_pipeline_step(pc2_dir=pc2_path),
            ]
        )
    if cfg.enable_interactive_pipeline:
        steps.extend(
            [
                make_interactive_setup_pipeline_step(model=model_ref),
                make_interactive_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
                make_interactive_test_wrong_pipeline_step(pc2_dir=pc2_path),
            ]
        )
    if cfg.enable_communication_pipeline:
        steps.extend(
            [
                make_comm_setup_pipeline_step(model=model_ref),
                make_comm_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
                make_comm_test_wrong_pipeline_step(pc2_dir=pc2_path),
            ]
        )
    if cfg.enable_output_only_pipeline:
        steps.extend(
            [
                make_output_only_setup_pipeline_step(model=model_ref),
                make_output_only_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
                make_output_only_test_wrong_pipeline_step(pc2_dir=pc2_path),
            ]
        )
    if cfg.enable_polygon_testlib:
        steps.append(make_polygon_testlib_pipeline_step(model=model_ref))
    if any_scripted_branch:
        steps.append(make_finish_pipeline_step())
    return steps


def build_fallback_pipeline_steps(cfg: PipelineRunConfig, prob_dir: Path) -> list[PipelineStep]:
    """Build default fallback steps when the user triggers the graph with all nodes off."""
    pc2_path = cfg.pc2_dir
    steps: list[PipelineStep] = [make_detect_type_pipeline_step(model=cfg.model_ref)]
    if cfg.bridge_server.is_connected or (prob_dir / "solutions" / "manifest.json").is_file():
        steps.append(
            make_dump_solutions_pipeline_step(
                cfg.bridge_server,
                config=cfg.solution_config,
                fetcher=cfg.solution_fetcher,
            )
        )
    steps.extend(
        [
            make_generate_tests_pipeline_step(model=cfg.model_ref),
            make_run_ac_pc2_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
            make_verify_outputs_pipeline_step(),
            make_check_bucket_pipeline_step("WA", pc2_dir=pc2_path),
            make_check_bucket_pipeline_step("TLE", pc2_dir=pc2_path),
            make_check_bucket_pipeline_step("RE", pc2_dir=pc2_path),
            make_interactive_setup_pipeline_step(model=cfg.model_ref),
            make_interactive_test_ac_pipeline_step(max_ac=cfg.max_ac, pc2_dir=pc2_path),
            make_interactive_test_wrong_pipeline_step(pc2_dir=pc2_path),
            make_finish_pipeline_step(),
        ]
    )
    return steps


def _append_saved_files(flow: ProblemFlowState, rels: list[str] | tuple[str, ...]) -> None:
    for rel in rels:
        if rel not in flow.saved_files:
            flow.saved_files.append(rel)


def build_single_step_spec(
    step_key: str,
    *,
    contest: DetectedContest,
    index: str,
    cfg: PipelineRunConfig,
    user_hints: str = "",
) -> SingleStepSpec | None:
    """Return a `SingleStepSpec` for running one pipeline node standalone."""
    pc2_path = cfg.pc2_dir
    model_ref = cfg.model_ref

    if step_key == "dump_solutions":
        target = ParsedTarget(
            kind=contest.kind,
            contest_id=contest.contest_id,
            group_id=contest.group_id,
            explicit_kind=True,
        )

        def _coro_dump(prob_dir: Path, on_chat: ChatFn) -> Coroutine[Any, Any, dict[str, Any]]:
            async def _run() -> dict[str, Any]:
                if contest.kind == "local_pdf":
                    raise SkipStep(
                        "Local PDF contest (add reference solutions in solutions/AC/)"
                    )
                res = await cfg.solution_fetcher.dump_solutions_for_problem(
                    contest,
                    target,
                    index,
                    prob_dir,
                    config=cfg.solution_config,
                    force_refresh=True,
                    on_log=lambda msg: on_chat("tool", msg, False),
                )
                if int(res["total"]) == 0:
                    raise SkipStep(
                        "No viewable AC/WA/TLE/RE sources found (enable Coach Mode on Gym if hidden)"
                    )
                return res

            return _run()

        def _finish_dump(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(flow, result.get("saved_files") or [])
            c = result.get("counts") or {}
            return f"AC:{c.get('AC', 0)} WA:{c.get('WA', 0)} TLE:{c.get('TLE', 0)} RE:{c.get('RE', 0)}"

        return SingleStepSpec(
            step_key="dump_solutions",
            step_label="Dump Solutions",
            coro_factory=_coro_dump,
            finish_handler=_finish_dump,
            require_extension=contest.kind != "local_pdf",
        )

    if step_key == "detect_type":
        def _finish_detect(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(flow, ("problem_type.json",))
            ptype = str(result.get("problem_type") or "unknown")
            interactive_tag = " [INTERACTIVE]" if result.get("is_interactive") else ""
            return f"{ptype}{interactive_tag}"

        return SingleStepSpec(
            step_key="detect_type",
            step_label="Detect Type (AI)",
            coro_factory=lambda prob_dir, on_chat: detect_problem_type_with_ai(
                prob_dir, model=model_ref, on_chat_event=on_chat
            ),
            finish_handler=_finish_detect,
        )

    if step_key in {"generate_tests", "update_generator"}:
        is_update = step_key == "update_generator"
        lbl = "Update Generator (AI)" if is_update else "Generate Tests (AI)"

        def _coro_gen(prob_dir: Path, on_chat: ChatFn) -> Coroutine[Any, Any, dict[str, Any]]:
            if is_update:
                return update_generator_with_ai(
                    prob_dir,
                    user_hints=user_hints,
                    model=model_ref,
                    on_chat_event=on_chat,
                )
            return generate_standard_tests_with_ai(
                prob_dir,
                user_hints=user_hints,
                model=model_ref,
                on_chat_event=on_chat,
            )

        def _finish_gen(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(
                flow,
                ["generator.py", *[f"inputs/{fname}" for fname in (result.get("files") or [])]],
            )
            if is_update:
                targets = ", ".join(result.get("updated_for") or [])
                return f"Refined {result.get('count', 0)} test(s) ({targets})"
            return f"Generated {result.get('count', 0)} test(s) in inputs/"

        return SingleStepSpec(
            step_key="generate_tests",
            step_label=lbl,
            coro_factory=_coro_gen,
            finish_handler=_finish_gen,
        )

    if step_key == "run_ac_pc2":
        def _finish_ac(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(flow, result.get("saved_files") or [])
            return f"Ran {result.get('ac_count', 0)} AC on {result.get('input_count', 0)} input(s)"

        return SingleStepSpec(
            step_key="run_ac_pc2",
            step_label="Run AC (PC^2)",
            coro_factory=lambda prob_dir, on_chat: run_ac_solutions_in_pc2_for_problem(
                prob_dir,
                max_ac=cfg.max_ac,
                pc2_dir=pc2_path,
                on_log=lambda msg: on_chat("tool", msg, False),
            ),
            finish_handler=_finish_ac,
        )

    if step_key == "verify_outputs":
        def _coro_verify(prob_dir: Path, on_chat: ChatFn) -> Coroutine[Any, Any, dict[str, Any]]:
            async def _run() -> dict[str, Any]:
                return await asyncio.to_thread(
                    verify_ac_outputs_for_problem,
                    prob_dir,
                    on_warning=lambda w: on_chat("retry", w, False),
                )

            return _run()

        def _finish_verify(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(flow, result.get("saved_files") or [])
            warn_cnt = int(result.get("warning_count", 0))
            total = int(result.get("total_tests", 0))
            matched = int(result.get("matched_tests", 0))
            eps = result.get("eps")
            mode = str(result.get("mode") or "standard")
            mode_tag = f"float(eps={eps:g})" if isinstance(eps, (int, float)) else mode
            return (
                f"{matched}/{total} matched, {warn_cnt} warning(s) [{mode_tag}]"
                if warn_cnt
                else f"{matched}/{total} matched [{mode_tag}]"
            )

        return SingleStepSpec(
            step_key="verify_outputs",
            step_label="Verify Outputs",
            coro_factory=_coro_verify,
            finish_handler=_finish_verify,
        )

    bucket_map = {"check_wa": "WA", "check_tle": "TLE", "check_re": "RE"}
    if step_key in bucket_map:
        spec = BUCKET_CHECK_SPECS[bucket_map[step_key]]

        def _finish_check(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(flow, result.get("saved_files") or [])
            return format_bucket_check_detail(result)

        return SingleStepSpec(
            step_key=spec.step_key,
            step_label=spec.step_label,
            coro_factory=lambda prob_dir, on_chat: check_solutions_in_pc2_for_problem(
                prob_dir,
                spec.bucket,
                pc2_dir=pc2_path,
                on_log=lambda msg: on_chat("tool", msg, False),
                on_warning=lambda w: on_chat("retry", w, False),
            ),
            finish_handler=_finish_check,
        )

    if step_key == "pdf_extract":
        def _finish_pdf(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(
                flow,
                [
                    "problem.json",
                    "statement.md",
                    "problem_type.json",
                    *(["statement.html"] if result.get("statement_html_saved") else []),
                    *(result.get("saved_samples") or []),
                    *(result.get("saved_images") or []),
                ],
            )
            n_samples = len(result.get("samples") or [])
            n_imgs = len(result.get("saved_images") or [])
            bits = [f"{n_samples} sample(s)"]
            if n_imgs:
                bits.append(f"{n_imgs} image(s)")
            return f"Extracted statement ({', '.join(bits)}) from PDF"

        return SingleStepSpec(
            step_key="pdf_extract",
            step_label="Extract PDF (AI)",
            coro_factory=lambda prob_dir, on_chat: extract_pdf_statement_with_ai(
                prob_dir, model=model_ref, on_chat_event=on_chat
            ),
            finish_handler=_finish_pdf,
        )

    if step_key == "generate_solution":
        def _finish_sol(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(flow, result.get("saved_files") or [])
            tl = str(result.get("time_limit") or "")
            ml = str(result.get("memory_limit") or "")
            v_cnt = int(result.get("verified_samples") or 0)
            parts = ["ai_solution.cpp"]
            if v_cnt > 0:
                parts.append(f"{v_cnt} sample(s) OK")
            elif result.get("compiled"):
                parts.append("compiled OK")
            if tl or ml:
                parts.append(f"{tl} / {ml}".strip(" /"))
            return " · ".join(parts)

        return SingleStepSpec(
            step_key="generate_solution",
            step_label="Generate Solution (AI)",
            coro_factory=lambda prob_dir, on_chat: generate_reference_solution_with_ai(
                prob_dir, model=model_ref, on_chat_event=on_chat
            ),
            finish_handler=_finish_sol,
        )

    if step_key == "polygon_testlib":
        def _finish_poly(result: dict[str, Any], flow: ProblemFlowState) -> str:
            generated = list(result.get("generated") or [])
            _append_saved_files(flow, generated)
            names = ", ".join(Path(r).name for r in generated)
            return f"Generated {names}" if names else "Polygon testlib C++ ready"

        return SingleStepSpec(
            step_key="polygon_testlib",
            step_label="Polygon Testlib (AI)",
            coro_factory=lambda prob_dir, on_chat: generate_polygon_testlib_files_with_ai(
                prob_dir, force=True, model=model_ref, on_chat_event=on_chat
            ),
            finish_handler=_finish_poly,
        )

    scripted_setup_specs: dict[str, tuple[str, str, str, str, str, Any]] = {
        "interactive_setup": (
            "Interactive Gen & Validator (AI)",
            "interactive",
            "generator.py",
            "validator.py",
            "custom interactive",
            generate_interactive_suite_with_ai,
        ),
        "checker_setup": (
            "Checker Gen & Judge (AI)",
            "custom_checker",
            "generator.py",
            "checker.py",
            "custom",
            generate_custom_checker_suite_with_ai,
        ),
        "comm_setup": (
            "Comm Gen & Harness (AI)",
            "communication",
            "generator.py",
            "harness.py",
            "custom",
            generate_communication_suite_with_ai,
        ),
        "output_only_setup": (
            "Output-Only Prep & Judge (AI)",
            "output_only",
            "extractor.py",
            "checker.py",
            "custom",
            generate_output_only_suite_with_ai,
        ),
    }
    if step_key in scripted_setup_specs:
        lbl, subdir, p_file, j_file, v_mode, setup_coro_fn = scripted_setup_specs[step_key]

        def _coro_scripted_setup(
            prob_dir: Path, on_chat: ChatFn
        ) -> Coroutine[Any, Any, dict[str, Any]]:
            async def _run() -> dict[str, Any]:
                from pc2_bridge import build_cdp

                res: dict[str, Any] = await setup_coro_fn(
                    prob_dir, model=model_ref, on_chat_event=on_chat
                )
                build_cdp(
                    prob_dir / subdir / "cdp" / "config",
                    prob_dir / "inputs",
                    timeout_sec=5,
                    allow_missing_ans=True,
                    interactive_validator=Path(str(res["validator_path"])),
                    validation_mode=v_mode,
                    execution_mode=subdir,
                )
                return res

            return _run()

        def _finish_scripted_setup(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(
                flow,
                (
                    f"{subdir}/{p_file}",
                    f"{subdir}/{j_file}",
                    f"{subdir}/cdp/config/custom/problem.yaml",
                    *[f"inputs/{fname}" for fname in (result.get("files") or [])],
                ),
            )
            return f"Built {j_file} + {result.get('count', 0)} {subdir} test(s)"

        return SingleStepSpec(
            step_key=step_key,
            step_label=lbl,
            coro_factory=_coro_scripted_setup,
            finish_handler=_finish_scripted_setup,
        )

    scripted_ac_specs: dict[str, tuple[str, Any]] = {
        "interactive_test_ac": ("Test Interactive AC (PC^2)", test_interactive_ac_for_problem),
        "checker_test_ac": ("Test Checker AC (PC^2)", test_custom_checker_ac_for_problem),
        "comm_test_ac": ("Test Comm AC (PC^2)", test_communication_ac_for_problem),
        "output_only_test_ac": ("Test Out-Only AC (PC^2)", test_output_only_ac_for_problem),
    }
    if step_key in scripted_ac_specs:
        lbl, runner_ac = scripted_ac_specs[step_key]

        def _finish_scripted_ac(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(flow, result.get("saved_files") or [])
            matched = int(result.get("matched_count", 0))
            total = int(result.get("checked_count", 0))
            warn_cnt = int(result.get("warning_count", 0))
            return (
                f"{matched}/{total} AC passed, {warn_cnt} warning(s)"
                if warn_cnt
                else f"{matched}/{total} AC passed (exit 42)"
            )

        return SingleStepSpec(
            step_key=step_key,
            step_label=lbl,
            coro_factory=lambda prob_dir, on_chat: runner_ac(
                prob_dir,
                max_ac=cfg.max_ac,
                pc2_dir=pc2_path,
                on_log=lambda msg: on_chat("tool", msg, False),
                on_warning=lambda w: on_chat("retry", w, False),
            ),
            finish_handler=_finish_scripted_ac,
        )

    scripted_wrong_specs: dict[str, tuple[str, Any]] = {
        "interactive_test_wrong": ("Test Interactive Wrong (PC^2)", test_interactive_wrong_for_problem),
        "checker_test_wrong": ("Test Checker Wrong (PC^2)", test_custom_checker_wrong_for_problem),
        "comm_test_wrong": ("Test Comm Wrong (PC^2)", test_communication_wrong_for_problem),
        "output_only_test_wrong": ("Test Out-Only Wrong (PC^2)", test_output_only_wrong_for_problem),
    }
    if step_key in scripted_wrong_specs:
        lbl, runner_wrong = scripted_wrong_specs[step_key]

        def _finish_scripted_wrong(result: dict[str, Any], flow: ProblemFlowState) -> str:
            _append_saved_files(flow, result.get("saved_files") or [])
            matched = int(result.get("matched_count", 0))
            total = int(result.get("checked_count", 0))
            warn_cnt = int(result.get("warning_count", 0))
            unexp_ac = int(result.get("unexpected_ac_count", 0))
            return (
                f"{matched}/{total} Wrong rejected, {warn_cnt} warning(s)"
                + (f" ({unexp_ac} got 42!)" if unexp_ac else "")
                if warn_cnt
                else f"{matched}/{total} Wrong rejected"
            )

        return SingleStepSpec(
            step_key=step_key,
            step_label=lbl,
            coro_factory=lambda prob_dir, on_chat: runner_wrong(
                prob_dir,
                pc2_dir=pc2_path,
                on_log=lambda msg: on_chat("tool", msg, False),
                on_warning=lambda w: on_chat("retry", w, False),
            ),
            finish_handler=_finish_scripted_wrong,
        )

    if step_key == "finish":
        def _coro_finish(prob_dir: Path, _on_chat: ChatFn) -> Coroutine[Any, Any, dict[str, Any]]:
            async def _run() -> dict[str, Any]:
                return {"branch": resolve_active_branch(prob_dir)}

            return _run()

        return SingleStepSpec(
            step_key="finish",
            step_label="End",
            coro_factory=_coro_finish,
            finish_handler=lambda r, _f: f"Completed ({r.get('branch', 'standard')} path)",
        )

    return None
