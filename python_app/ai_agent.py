"""AI prompt orchestration and workflow step factories backed by outer `ai_bridge`."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ai_bridge import (
    PROMPTS_DIR,
    ChatEventCallback,
    ModelRequest,
    build_communication_runner_message,
    build_custom_checker_message,
    build_generator_update_message,
    build_interactive_validator_message,
    build_output_only_message,
    build_pdf_extract_message,
    build_problem_analysis_message,
    build_problem_chat_message,
    build_test_generator_message,
    collect_escaping_solutions_from_disk,
    collect_wrong_feedback_from_disk,
    extract_interactive_scripts,
    extract_json_object,
    extract_local_pdf_text,
    extract_python_code,
    extract_two_python_scripts,
    get_backend,
    is_daily_quota_exhausted_error,
    is_transient_busy_error,
    list_backends,
    list_google_models,
    list_prompts,
    load_prompt,
    register_backend,
    run_python_generator_file,
    test_model_profile,
)

from .config import (
    load_config,
    resolve_active_model_profile,
    resolve_model_api_key,
)
from .dumper import PipelineStep, ProblemContext, SkipStep
from .pipeline.models import CHAT_DETAILS_MARKER

STANDARD_COMPATIBLE_TYPES = {"standard", "float_tolerance"}

_run_python_generator_file = run_python_generator_file

__all__ = [
    "PROMPTS_DIR",
    "STANDARD_COMPATIBLE_TYPES",
    "ChatEventCallback",
    "ModelRequest",
    "build_communication_runner_message",
    "build_custom_checker_message",
    "build_generator_update_message",
    "build_interactive_validator_message",
    "build_output_only_message",
    "build_pdf_extract_message",
    "build_problem_analysis_message",
    "build_problem_chat_message",
    "build_test_generator_message",
    "chat_with_ai_about_problem",
    "detect_problem_type_with_ai",
    "extract_interactive_scripts",
    "extract_json_object",
    "extract_local_pdf_text",
    "extract_pdf_statement_with_ai",
    "extract_python_code",
    "extract_two_python_scripts",
    "generate_communication_suite_with_ai",
    "generate_custom_checker_suite_with_ai",
    "generate_interactive_suite_with_ai",
    "generate_output_only_suite_with_ai",
    "generate_standard_tests_with_ai",
    "get_backend",
    "is_daily_quota_exhausted_error",
    "is_transient_busy_error",
    "list_backends",
    "list_google_models",
    "list_prompts",
    "load_prompt",
    "make_checker_setup_pipeline_step",
    "make_comm_setup_pipeline_step",
    "make_detect_type_pipeline_step",
    "make_generate_tests_pipeline_step",
    "make_interactive_setup_pipeline_step",
    "make_output_only_setup_pipeline_step",
    "make_pdf_extract_pipeline_step",
    "register_backend",
    "run_prompt_with_agent",
    "test_model_profile",
    "update_generator_with_ai",
]


async def run_prompt_with_agent(
    prompt_name: str,
    user_message: str,
    *,
    workspace_dir: Path | None = None,
    api_key: str | None = None,
    model: str | None = None,
    backend: str | None = None,
    config_path: Path | None = None,
    bridge_server: Any = None,
    allow_write: bool = False,
    prompts_dir: Path | None = None,
    max_api_retries: int | None = None,
    busy_retry_attempts: int | None = None,
    busy_retry_initial_delay_s: float | None = None,
    on_token: Callable[[str], None] | None = None,
    on_tool_call: Callable[[str, Any], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> str:
    """Run any prompt from `prompts/` via the configured `ModelBackend` with busy-model retries."""
    cfg = load_config(config_path)
    system_instructions = load_prompt(prompt_name, prompts_dir=prompts_dir)
    profile = resolve_active_model_profile(
        explicit_model=model,
        explicit_backend=backend,
        config_path=config_path,
    )
    selected_model = profile.model_id
    adapter = get_backend(profile.backend)
    key = resolve_model_api_key(profile, explicit_key=api_key, config_path=config_path)

    sdk_retries = (
        max_api_retries if max_api_retries is not None else cfg.ai_max_api_retries
    )
    outer_attempts = max(
        1,
        busy_retry_attempts
        if busy_retry_attempts is not None
        else cfg.ai_busy_retry_attempts,
    )
    base_delay = max(
        0.5,
        busy_retry_initial_delay_s
        if busy_retry_initial_delay_s is not None
        else cfg.ai_busy_retry_initial_delay_s,
    )

    if on_chat_event:
        clean_user = user_message.strip()
        preview = (
            clean_user
            if len(clean_user) <= 360
            else clean_user[:360].rstrip() + " ..."
        )
        summary_text = (
            f"[Prompt: prompts/{prompt_name}.md | Backend: {adapter.name} | "
            f"Model: {selected_model}]\n{preview}"
        )
        full_details = (
            f"Backend: {adapter.name}\n"
            f"Model: {selected_model}\n"
            f"Template: prompts/{prompt_name}.md\n\n"
            f"=== System Instructions ===\n{system_instructions.strip()}\n\n"
            f"=== Full Message Sent to AI ===\n{clean_user}"
        )
        on_chat_event(
            "prompt",
            f"{summary_text}{CHAT_DETAILS_MARKER}{full_details}",
            False,
        )

    req = ModelRequest(
        prompt_name=prompt_name,
        system_instructions=system_instructions,
        user_message=user_message,
        profile=profile,
        api_key=key,
        workspace_dir=workspace_dir,
        allow_write=allow_write,
        max_api_retries=sdk_retries,
        on_token=on_token,
        on_tool_call=on_tool_call,
        on_chat_event=on_chat_event,
        bridge_server=bridge_server,
    )

    for attempt in range(1, outer_attempts + 1):
        try:
            return await adapter.generate(req)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if is_daily_quota_exhausted_error(exc):
                quota_msg = (
                    f"Daily API quota exhausted for model '{selected_model}' (Free Tier / daily limit reached). "
                    "Switch 'gemini_model' or API key in config.json, enable billing, or wait for daily reset."
                )
                if on_chat_event:
                    on_chat_event("error", quota_msg, False)
                raise RuntimeError(f"{quota_msg}\nOriginal error: {exc}") from exc
            if attempt >= outer_attempts or not is_transient_busy_error(exc):
                raise
            delay = min(45.0, base_delay * (2 ** (attempt - 1)))
            if on_chat_event:
                on_chat_event(
                    "retry",
                    f"Model busy or transient error ({exc}). Retrying in {delay:.1f}s "
                    f"(attempt {attempt + 1}/{outer_attempts})...",
                    False,
                )
            await asyncio.sleep(delay)

    raise RuntimeError("Exhausted AI retry attempts.")


async def detect_problem_type_with_ai(
    problem_dir: Path,
    *,
    api_key: str | None = None,
    model: str | None = None,
    save_json: bool = True,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> dict[str, Any]:
    """Use prompts/detect_problem_type.md to classify a dumped problem (e.g., interactive)."""
    user_msg = build_problem_analysis_message(problem_dir)
    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    raw_output = await run_prompt_with_agent(
        "detect_problem_type",
        user_msg,
        workspace_dir=problem_dir,
        api_key=api_key,
        model=model,
        allow_write=False,
        prompts_dir=prompts_dir,
        on_token=on_token,
        **extra_kwargs,
    )
    result = extract_json_object(raw_output)
    if save_json:
        pt_path = problem_dir / "problem_type.json"
        if pt_path.is_file():
            try:
                prev_pt = json.loads(pt_path.read_text(encoding="utf-8"))
                if isinstance(prev_pt, dict) and prev_pt.get("extracted_from_pdf"):
                    result.setdefault("extracted_from_pdf", True)
            except (OSError, json.JSONDecodeError):
                pass
        pt_path.write_text(
            json.dumps(result, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    return result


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
            ctx.emit_chat(role, text, step_label="Detect Type (AI)", append_to_last=append)

        result = await detect_problem_type_with_ai(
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


async def _generate_and_run_script(
    problem_dir: Path,
    prompt_name: str,
    base_msg: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    generator_path = problem_dir / "generator.py"
    inputs_dir = problem_dir / "inputs"
    last_error: Exception | None = None
    current_msg = base_msg

    for attempt in range(1, max(1, max_code_attempts) + 1):
        raw_output = await run_prompt_with_agent(
            prompt_name,
            current_msg,
            workspace_dir=problem_dir,
            api_key=api_key,
            model=model,
            allow_write=False,
            prompts_dir=prompts_dir,
            on_token=on_token,
            **extra_kwargs,
        )

        try:
            code = extract_python_code(raw_output)
            generator_path.write_text(code, encoding="utf-8")
            generated_files = await _run_python_generator_file(
                generator_path,
                inputs_dir,
                problem_dir,
                timeout_s=timeout_s,
                clear_outputs_dir=problem_dir / "outputs",
                on_chat_event=on_chat_event,
            )
            return {
                "generator_path": str(generator_path),
                "inputs_dir": str(inputs_dir),
                "files": generated_files,
                "count": len(generated_files),
            }
        except (ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt >= max_code_attempts:
                raise
            if on_chat_event is not None:
                on_chat_event(
                    "retry",
                    f"Generator invalid ({exc}). Requesting clean Python code "
                    f"(attempt {attempt + 1}/{max_code_attempts})...",
                    False,
                )
            prev_tail = raw_output.strip()[-1200:]
            current_msg = (
                f"{base_msg}\n\n"
                "## Repair Required\n"
                f"Your previous response failed with error:\n{exc}\n\n"
                "Output ONLY ONE complete, valid, self-contained Python 3 script inside "
                "a ```python ... ``` fenced block (under ~240 lines, closed with ```). "
                "Do NOT write any prose outside the code block.\n"
                f"Previous partial output tail:\n{prev_tail}"
            )

    assert last_error is not None
    raise last_error


def _read_problem_type_info(problem_dir: Path) -> tuple[str, str, bool]:
    pt_path = problem_dir / "problem_type.json"
    if not pt_path.is_file():
        return ("", "", False)
    try:
        pt_data = json.loads(pt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ("", "", False)
    ptype = str(pt_data.get("problem_type") or "").lower()
    checker = str(pt_data.get("checker_type") or "").lower()
    is_int = bool(pt_data.get("is_interactive")) or ptype == "interactive"
    return (ptype, checker, is_int)


async def _generate_dual_script_suite_with_ai(
    problem_dir: Path,
    *,
    prompt_name: str,
    subdir_name: str,
    primary_filename: str,
    judge_filename: str,
    expected_mode_name: str,
    mode_check: Callable[[str, str, bool], bool],
    message_builder: Callable[[Path, dict[str, Any] | None], str],
    feedback: dict[str, Any] | None = None,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Shared orchestrator for two-script PC^2 problem modes (interactive, custom_checker, communication, output_only)."""
    ptype, checker, is_int = _read_problem_type_info(problem_dir)
    if (ptype or checker or is_int) and not mode_check(ptype, checker, is_int):
        raise SkipStep(f"Not a {expected_mode_name} problem (type={ptype or 'standard'})")

    sub_dir = problem_dir / subdir_name
    sub_dir.mkdir(parents=True, exist_ok=True)
    primary_path = sub_dir / primary_filename
    judge_path = sub_dir / judge_filename
    inputs_dir = problem_dir / "inputs"

    base_msg = message_builder(problem_dir, feedback)
    current_msg = base_msg
    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    last_error: Exception | None = None
    for attempt in range(1, max(1, max_code_attempts) + 1):
        raw_output = await run_prompt_with_agent(
            prompt_name,
            current_msg,
            workspace_dir=problem_dir,
            api_key=api_key,
            model=model,
            allow_write=False,
            prompts_dir=prompts_dir,
            on_token=on_token,
            **extra_kwargs,
        )
        try:
            primary_code, judge_code = extract_two_python_scripts(
                raw_output,
                primary_name=primary_filename,
                judge_name=judge_filename,
            )
            primary_path.write_text(primary_code, encoding="utf-8")
            judge_path.write_text(judge_code, encoding="utf-8")
            generated_files = await _run_python_generator_file(
                primary_path,
                inputs_dir,
                problem_dir,
                timeout_s=timeout_s,
                clear_outputs_dir=problem_dir / "outputs",
                on_chat_event=on_chat_event,
            )
            return {
                "generator_path": str(primary_path),
                "validator_path": str(judge_path),
                "inputs_dir": str(inputs_dir),
                "files": generated_files,
                "count": len(generated_files),
            }
        except (ValueError, RuntimeError) as exc:
            last_error = exc
            if attempt >= max_code_attempts:
                raise
            if on_chat_event is not None:
                on_chat_event(
                    "retry",
                    f"{expected_mode_name} scripts invalid ({exc}). Retrying ({attempt + 1}/{max_code_attempts})...",
                    False,
                )
            prev_tail = raw_output.strip()[-1200:]
            current_msg = (
                f"{base_msg}\n\n"
                "## Repair Required\n"
                f"Previous response failed: {exc}\n"
                "Do NOT call tools or write files. Output ONLY TWO valid self-contained "
                "`python` fenced code blocks with zero extra text:\n"
                f"```python\n# === FILE: {primary_filename} ===\n# ...\n```\n"
                f"```python\n# === FILE: {judge_filename} ===\n# ...\n```\n"
                f"Previous output tail:\n{prev_tail}"
            )

    assert last_error is not None
    raise last_error


async def generate_interactive_suite_with_ai(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Generate/update `interactive/generator.py`, `interactive/validator.py`, and `inputs/*.in`."""
    return await _generate_dual_script_suite_with_ai(
        problem_dir,
        prompt_name="interactive_validator",
        subdir_name="interactive",
        primary_filename="generator.py",
        judge_filename="validator.py",
        expected_mode_name="interactive",
        mode_check=lambda ptype, checker, is_int: is_int or ptype == "interactive" or checker == "custom_interactor",
        message_builder=build_interactive_validator_message,
        feedback=feedback,
        api_key=api_key,
        model=model,
        prompts_dir=prompts_dir,
        on_token=on_token,
        on_chat_event=on_chat_event,
        timeout_s=timeout_s,
        max_code_attempts=max_code_attempts,
    )


async def generate_custom_checker_suite_with_ai(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Generate/update `custom_checker/generator.py`, `custom_checker/checker.py`, and `inputs/*.in`."""
    return await _generate_dual_script_suite_with_ai(
        problem_dir,
        prompt_name="custom_checker",
        subdir_name="custom_checker",
        primary_filename="generator.py",
        judge_filename="checker.py",
        expected_mode_name="custom_checker",
        mode_check=lambda ptype, checker, is_int: (not is_int) and (
            ptype == "custom_checker" or checker == "any_valid_answer"
        ),
        message_builder=build_custom_checker_message,
        feedback=feedback,
        api_key=api_key,
        model=model,
        prompts_dir=prompts_dir,
        on_token=on_token,
        on_chat_event=on_chat_event,
        timeout_s=timeout_s,
        max_code_attempts=max_code_attempts,
    )


async def generate_communication_suite_with_ai(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Generate/update `communication/generator.py`, `communication/harness.py`, and `inputs/*.in`."""
    return await _generate_dual_script_suite_with_ai(
        problem_dir,
        prompt_name="communication_runner",
        subdir_name="communication",
        primary_filename="generator.py",
        judge_filename="harness.py",
        expected_mode_name="communication",
        mode_check=lambda ptype, _checker, _is_int: ptype == "communication",
        message_builder=build_communication_runner_message,
        feedback=feedback,
        api_key=api_key,
        model=model,
        prompts_dir=prompts_dir,
        on_token=on_token,
        on_chat_event=on_chat_event,
        timeout_s=timeout_s,
        max_code_attempts=max_code_attempts,
    )


async def generate_output_only_suite_with_ai(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Generate/update `output_only/extractor.py`, `output_only/checker.py`, and `inputs/*.in`."""
    return await _generate_dual_script_suite_with_ai(
        problem_dir,
        prompt_name="output_only",
        subdir_name="output_only",
        primary_filename="extractor.py",
        judge_filename="checker.py",
        expected_mode_name="output_only",
        mode_check=lambda ptype, _checker, _is_int: ptype == "output_only",
        message_builder=build_output_only_message,
        feedback=feedback,
        api_key=api_key,
        model=model,
        prompts_dir=prompts_dir,
        on_token=on_token,
        on_chat_event=on_chat_event,
        timeout_s=timeout_s,
        max_code_attempts=max_code_attempts,
    )


async def extract_pdf_statement_with_ai(
    problem_dir: Path,
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> dict[str, Any]:
    """Extract statement.md, samples, and true problem_type.json from contest PDF attachments."""
    ptype, _checker, _is_int = _read_problem_type_info(problem_dir)
    stmt_file = problem_dir / "statement.md"
    has_pdfs = any(
        root.is_dir() and any(root.glob("*.pdf"))
        for root in (problem_dir / "attachments", problem_dir.parent / "attachments")
    )
    if ptype != "pdf_only" and stmt_file.is_file() and stmt_file.read_text(encoding="utf-8").strip():
        raise SkipStep(f"Not a pdf_only problem (type={ptype or 'standard'})")
    if ptype != "pdf_only" and not has_pdfs:
        raise SkipStep("No contest PDF attachments found for extraction")

    msg = build_pdf_extract_message(problem_dir)
    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    raw_output = await run_prompt_with_agent(
        "extract_pdf_statement",
        msg,
        workspace_dir=problem_dir,
        api_key=api_key,
        model=model,
        allow_write=False,
        prompts_dir=prompts_dir,
        on_token=on_token,
        **extra_kwargs,
    )
    parsed = extract_json_object(raw_output)

    stmt_md = str(parsed.get("statement_markdown") or "").strip()
    if stmt_md:
        stmt_file.write_text(stmt_md + "\n", encoding="utf-8")

    saved_samples: list[str] = []
    samples_raw = parsed.get("samples") or []
    if isinstance(samples_raw, list) and samples_raw:
        samples_dir = problem_dir / "samples"
        samples_dir.mkdir(parents=True, exist_ok=True)
        for s_idx, item in enumerate(samples_raw, start=1):
            if not isinstance(item, dict):
                continue
            in_txt = str(item.get("input") or "")
            out_txt = str(item.get("output") or "")
            (samples_dir / f"sample_{s_idx}.in").write_text(in_txt, encoding="utf-8")
            (samples_dir / f"sample_{s_idx}.ans").write_text(out_txt, encoding="utf-8")
            saved_samples.extend([f"samples/sample_{s_idx}.in", f"samples/sample_{s_idx}.ans"])

    new_ptype = str(parsed.get("problem_type") or "standard")
    pt_path = problem_dir / "problem_type.json"
    pt_payload: dict[str, Any] = {}
    if pt_path.is_file():
        try:
            pt_payload = json.loads(pt_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pt_payload = {}
    pt_payload.update(
        {
            "problem_index": parsed.get("problem_index") or pt_payload.get("problem_index"),
            "problem_name": parsed.get("problem_name") or pt_payload.get("problem_name"),
            "problem_type": new_ptype,
            "is_interactive": bool(parsed.get("is_interactive", new_ptype == "interactive")),
            "has_multiple_test_cases": bool(parsed.get("has_multiple_test_cases", False)),
            "checker_type": str(
                parsed.get("checker_type") or pt_payload.get("checker_type") or "exact_token"
            ),
            "float_epsilon": parsed.get("float_epsilon", pt_payload.get("float_epsilon")),
            "evidence": parsed.get("evidence") or pt_payload.get("evidence") or [],
            "extracted_from_pdf": True,
        }
    )
    pt_path.write_text(json.dumps(pt_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    pj_path = problem_dir / "problem.json"
    if pj_path.is_file():
        try:
            pj = json.loads(pj_path.read_text(encoding="utf-8"))
            if parsed.get("time_limit") and not pj.get("time_limit"):
                pj["time_limit"] = parsed["time_limit"]
            if parsed.get("memory_limit") and not pj.get("memory_limit"):
                pj["memory_limit"] = parsed["memory_limit"]
            if parsed.get("problem_name") and not pj.get("name"):
                pj["name"] = parsed["problem_name"]
            pj_path.write_text(json.dumps(pj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass

    parsed["saved_samples"] = saved_samples
    return parsed


async def generate_standard_tests_with_ai(
    problem_dir: Path,
    *,
    user_hints: str = "",
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Generate `generator.py` via AI and execute it to populate `<problem_dir>/inputs/*.in`."""
    ptype, checker, is_int = _read_problem_type_info(problem_dir)
    if is_int or checker == "any_valid_answer" or (
        ptype and ptype not in STANDARD_COMPATIBLE_TYPES
    ):
        raise SkipStep(f"Not a standard-input problem (type={ptype or checker})")

    base_msg = build_test_generator_message(problem_dir, user_hints=user_hints)
    return await _generate_and_run_script(
        problem_dir,
        "generate_tests_standard",
        base_msg,
        api_key=api_key,
        model=model,
        prompts_dir=prompts_dir,
        on_token=on_token,
        on_chat_event=on_chat_event,
        timeout_s=timeout_s,
        max_code_attempts=max_code_attempts,
    )


async def update_generator_with_ai(
    problem_dir: Path,
    escaping_solutions: list[dict[str, Any]] | None = None,
    *,
    user_hints: str = "",
    wrong_feedback: list[dict[str, Any]] | None = None,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Update existing `generator.py` using AI from escaping solutions, wrong feedback, or user hints."""
    targets = (
        list(escaping_solutions)
        if escaping_solutions is not None
        else collect_escaping_solutions_from_disk(problem_dir)
    )
    extra_wrong = (
        list(wrong_feedback)
        if wrong_feedback is not None
        else collect_wrong_feedback_from_disk(problem_dir)
    )
    if not targets and not extra_wrong and not user_hints.strip():
        raise SkipStep(
            "No escaping solutions, wrong-verdict feedback, or user hints provided to refine against"
        )

    base_msg = build_generator_update_message(
        problem_dir,
        targets,
        user_hints=user_hints,
        wrong_feedback=extra_wrong,
    )
    res = await _generate_and_run_script(
        problem_dir,
        "update_generator",
        base_msg,
        api_key=api_key,
        model=model,
        prompts_dir=prompts_dir,
        on_token=on_token,
        on_chat_event=on_chat_event,
        timeout_s=timeout_s,
        max_code_attempts=max_code_attempts,
    )
    updated_labels = [str(t.get("solution") or "") for t in targets]
    if extra_wrong and not updated_labels:
        updated_labels.extend(str(w.get("solution") or w.get("bucket") or "") for w in extra_wrong)
    if user_hints.strip() and not updated_labels:
        updated_labels.append("user_hints")
    res["updated_for"] = [lbl for lbl in updated_labels if lbl]
    return res


async def chat_with_ai_about_problem(
    problem_dir: Path,
    question: str,
    *,
    context_keys: set[str] | None = None,
    history: list[tuple[str, str]] | None = None,
    api_key: str | None = None,
    model: str | None = None,
    config_path: Path | None = None,
    bridge_server: Any = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> dict[str, Any]:
    """Run an interactive Agent Chat turn grounded in the active problem workspace."""
    msg = build_problem_chat_message(
        problem_dir,
        question,
        context_keys=context_keys,
        history=history,
    )
    extra_kw: dict[str, Any] = {}
    if config_path is not None:
        extra_kw["config_path"] = config_path
    if bridge_server is not None:
        extra_kw["bridge_server"] = bridge_server
    reply = await run_prompt_with_agent(
        "problem_chat",
        msg,
        workspace_dir=problem_dir,
        api_key=api_key,
        model=model,
        allow_write=False,
        prompts_dir=prompts_dir,
        on_token=on_token,
        on_chat_event=on_chat_event,
        **extra_kw,
    )
    return {"reply": reply, "char_count": len(reply)}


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
            res = await update_generator_with_ai(
                ctx.problem_dir,
                escaping,
                api_key=api_key,
                model=model,
                prompts_dir=prompts_dir,
                on_chat_event=_forward_chat,
            )
            detail = f"Refined {res['count']} test(s) to catch {bucket} ({names})"
        else:
            res = await generate_standard_tests_with_ai(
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

        res = await runner(ctx.problem_dir, feedback=feedback, on_chat_event=_forward_chat)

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

        res = await extract_pdf_statement_with_ai(
            ctx.problem_dir,
            api_key=api_key,
            model=model,
            prompts_dir=prompts_dir,
            on_chat_event=_forward_chat,
        )
        for rel in ("statement.md", "problem_type.json", *(res.get("saved_samples") or [])):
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
        return await generate_custom_checker_suite_with_ai(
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
        return await generate_interactive_suite_with_ai(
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
        return await generate_communication_suite_with_ai(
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
        return await generate_output_only_suite_with_ai(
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
