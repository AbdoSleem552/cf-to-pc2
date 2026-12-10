"""AI prompt orchestration and workflow step factories backed by outer `ai_bridge`."""

from __future__ import annotations

import asyncio
import html as _html
import json
import math
import shutil
import tempfile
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
    build_pdf_contest_import_message,
    build_pdf_extract_message,
    build_polygon_testlib_message,
    build_problem_analysis_message,
    build_problem_chat_message,
    build_solution_generator_message,
    build_test_generator_message,
    collect_escaping_solutions_from_disk,
    collect_wrong_feedback_from_disk,
    extract_cpp_code,
    extract_interactive_scripts,
    extract_json_object,
    extract_local_pdf_images,
    extract_local_pdf_text,
    extract_named_cpp_files,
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

from ..core.config import (
    load_config,
    resolve_active_model_profile,
    resolve_model_api_key,
)
from ..core.errors import SkipStep
from ..pipeline.default_steps import HTML_WRAPPER_TEMPLATE
from ..pipeline.models import CHAT_DETAILS_MARKER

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
    "build_pdf_contest_import_message",
    "build_pdf_extract_message",
    "build_polygon_testlib_message",
    "build_problem_analysis_message",
    "build_problem_chat_message",
    "build_solution_generator_message",
    "build_test_generator_message",
    "detect_problem_type_with_ai",
    "extract_cpp_code",
    "extract_interactive_scripts",
    "extract_json_object",
    "extract_local_pdf_images",
    "extract_local_pdf_text",
    "extract_named_cpp_files",
    "extract_pdf_statement_with_ai",
    "extract_python_code",
    "extract_two_python_scripts",
    "generate_communication_suite_with_ai",
    "generate_custom_checker_suite_with_ai",
    "generate_interactive_suite_with_ai",
    "generate_output_only_suite_with_ai",
    "generate_polygon_testlib_files_with_ai",
    "generate_reference_solution_with_ai",
    "generate_standard_tests_with_ai",
    "get_backend",
    "import_pdf_contest_with_ai",
    "is_daily_quota_exhausted_error",
    "is_transient_busy_error",
    "list_backends",
    "list_google_models",
    "list_prompts",
    "load_prompt",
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
    max_attempts: int = 2,
) -> dict[str, Any]:
    """Extract statement.md, statement.html, samples, embedded images, and problem_type.json from PDF."""
    ptype, _checker, _is_int = _read_problem_type_info(problem_dir)
    stmt_file = problem_dir / "statement.md"
    prob_att = problem_dir / "attachments"
    parent_att = problem_dir.parent / "attachments"
    prob_pdfs = sorted(prob_att.glob("*.pdf")) if prob_att.is_dir() else []
    has_pdfs = bool(prob_pdfs) or (parent_att.is_dir() and any(parent_att.glob("*.pdf")))
    if ptype != "pdf_only" and stmt_file.is_file() and stmt_file.read_text(encoding="utf-8").strip():
        raise SkipStep(f"Not a pdf_only problem (type={ptype or 'standard'})")
    if ptype != "pdf_only" and not has_pdfs:
        raise SkipStep("No contest PDF attachments found for extraction")

    # Extract embedded diagrams/images from this problem's split PDF first so the AI can reference them
    saved_images: list[str] = []
    images_dir = problem_dir / "images"
    for pdf_p in prob_pdfs[:2]:
        for img_name in extract_local_pdf_images(pdf_p, images_dir):
            rel = f"images/{img_name}"
            if rel not in saved_images:
                saved_images.append(rel)

    base_msg = build_pdf_extract_message(problem_dir)
    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    parsed: dict[str, Any] | None = None
    current_msg = base_msg
    for attempt in range(1, max(1, max_attempts) + 1):
        raw_output = await run_prompt_with_agent(
            "extract_pdf_statement",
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
            parsed = extract_json_object(raw_output)
            break
        except (ValueError, json.JSONDecodeError) as exc:
            if attempt >= max(1, max_attempts):
                raise
            if on_chat_event is not None:
                on_chat_event(
                    "retry",
                    f"PDF extract response was not valid JSON ({exc}). Retrying ({attempt + 1}/{max_attempts})...",
                    False,
                )
            current_msg = (
                f"{base_msg}\n\n"
                "## Format Correction\n"
                f"Previous response failed JSON parsing ({exc}). "
                "Output ONLY ONE raw valid JSON object matching the extract_pdf_statement schema."
            )

    assert parsed is not None

    stmt_md = str(parsed.get("statement_markdown") or "").strip()
    statement_html_saved = False
    if stmt_md:
        stmt_file.write_text(stmt_md + "\n", encoding="utf-8")
        title_str = str(parsed.get("problem_name") or parsed.get("problem_index") or "Problem")
        html_body = (
            '<div class="problem-statement"><pre style="white-space:pre-wrap;font-family:inherit">'
            + _html.escape(stmt_md)
            + "</pre>"
            + "".join(
                f'<p><img src="{_html.escape(rel)}" alt="{_html.escape(Path(rel).name)}" style="max-width:100%" /></p>'
                for rel in saved_images
            )
            + "</div>"
        )
        wrapped_html = HTML_WRAPPER_TEMPLATE.format(
            title=_html.escape(title_str),
            body=html_body,
        )
        (problem_dir / "statement.html").write_text(wrapped_html, encoding="utf-8")
        statement_html_saved = True

    saved_samples: list[str] = []
    structured_samples: list[dict[str, Any]] = []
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
            structured_samples.append(
                {
                    "index": s_idx,
                    "input_text": in_txt,
                    "output_text": out_txt,
                }
            )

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
                pj["time_limit"] = str(parsed["time_limit"]).strip()
            if parsed.get("memory_limit") and not pj.get("memory_limit"):
                pj["memory_limit"] = str(parsed["memory_limit"]).strip()
            if parsed.get("input_output") and not pj.get("input_output"):
                pj["input_output"] = str(parsed["input_output"]).strip()
            if parsed.get("problem_name") and not pj.get("name"):
                pj["name"] = str(parsed["problem_name"]).strip()
            if stmt_md:
                pj["statement_text"] = stmt_md
            if structured_samples:
                pj["samples"] = structured_samples
            if saved_images:
                pj["image_urls"] = list(saved_images)
            pj_path.write_text(json.dumps(pj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass

    parsed["saved_samples"] = saved_samples
    parsed["saved_images"] = saved_images
    parsed["statement_html_saved"] = statement_html_saved
    return parsed


def _index_label_from_number(num: int) -> str:
    """Map 0 -> 'A', 1 -> 'B', ..., 25 -> 'Z', 26 -> 'AA'."""
    out = ""
    n = num
    while True:
        out = chr(ord("A") + (n % 26)) + out
        n = n // 26 - 1
        if n < 0:
            break
    return out


async def import_pdf_contest_with_ai(
    pdf_paths: list[Path],
    *,
    workspace_dir: Path | None = None,
    contest_title_hint: str = "",
    api_key: str | None = None,
    model: str | None = None,
    backend: str | None = None,
    config_path: Path | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    max_attempts: int = 2,
) -> dict[str, Any]:
    """Use the AI CLI/model to index contest name, problem letters/names, and PDF page ranges only."""
    clean_paths = [Path(p) for p in pdf_paths if Path(p).is_file()]
    if not clean_paths:
        raise FileNotFoundError("No valid PDF files were provided for import.")

    base_msg = build_pdf_contest_import_message(
        clean_paths,
        contest_title_hint=contest_title_hint,
        workspace_dir=workspace_dir,
    )
    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    parsed: dict[str, Any] | None = None
    current_msg = base_msg
    last_err: Exception | None = None
    for attempt in range(1, max(1, max_attempts) + 1):
        raw_output = await run_prompt_with_agent(
            "import_pdf_contest",
            current_msg,
            workspace_dir=workspace_dir or clean_paths[0].parent,
            api_key=api_key,
            model=model,
            backend=backend,
            config_path=config_path,
            allow_write=False,
            prompts_dir=prompts_dir,
            on_token=on_token,
            **extra_kwargs,
        )
        try:
            candidate = extract_json_object(raw_output)
            raw_probs = candidate.get("problems")
            if not isinstance(raw_probs, list) or not raw_probs:
                raise ValueError(
                    "AI JSON response did not include a non-empty `problems` list."
                )
            parsed = candidate
            break
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            last_err = exc
            if attempt >= max(1, max_attempts):
                raise ValueError(f"Failed to parse PDF contest index JSON: {exc}") from exc
            if on_chat_event is not None:
                on_chat_event(
                    "retry",
                    f"AI response was not valid JSON ({exc}). Retrying ({attempt + 1}/{max_attempts})...",
                    False,
                )
            current_msg = (
                f"{base_msg}\n\n"
                "## Format Correction\n"
                f"Previous output could not be parsed as JSON ({exc}). "
                "Output ONLY ONE raw JSON object with `contest_title` and `problems` "
                "(each with `index`, `name`, `source_pdf`, `start_page`, `end_page`)."
            )

    assert parsed is not None or last_err is not None
    if parsed is None:
        assert last_err is not None
        raise last_err

    def _to_pos_int(val: Any) -> int | None:
        if isinstance(val, bool) or val is None:
            return None
        try:
            n = int(str(val).strip())
            return n if n >= 1 else None
        except (ValueError, TypeError):
            return None

    used_indices: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for pos_i, item in enumerate(parsed.get("problems") or []):
        if not isinstance(item, dict):
            continue
        raw_idx = str(
            item.get("index")
            or item.get("label")
            or item.get("letter")
            or item.get("id")
            or ""
        ).strip()
        if raw_idx.lower().startswith("problem "):
            raw_idx = raw_idx[8:].strip()
        raw_idx = raw_idx.rstrip(".:- ").upper()
        if not raw_idx or raw_idx in used_indices:
            seq = pos_i
            while _index_label_from_number(seq) in used_indices:
                seq += 1
            raw_idx = _index_label_from_number(seq)
        used_indices.add(raw_idx)

        raw_name = str(
            item.get("name") or item.get("title") or f"Problem {raw_idx}"
        ).strip()
        if not raw_name:
            raw_name = f"Problem {raw_idx}"

        s_page = _to_pos_int(item.get("start_page") or item.get("page_start") or item.get("page"))
        e_page = _to_pos_int(item.get("end_page") or item.get("page_end"))
        if s_page is not None and e_page is not None and e_page < s_page:
            e_page = s_page

        normalized.append(
            {
                "index": raw_idx,
                "name": raw_name,
                "source_pdf": str(item.get("source_pdf") or "").strip(),
                "start_page": s_page,
                "end_page": e_page,
            }
        )

    if not normalized:
        raise ValueError("AI response contained no valid problem entries.")

    default_title = (
        contest_title_hint.strip()
        or str(parsed.get("contest_title") or "").strip()
        or clean_paths[0].stem
    )
    return {
        "contest_title": default_title,
        "problems": normalized,
    }


def _tokens_match_sample(
    actual: str,
    expected: str,
    *,
    eps: float | None = None,
    case_insensitive: bool = False,
) -> bool:
    """Compare solution stdout against sample expected output (exact, float EPS, or case-insensitive)."""
    a_toks = actual.split()
    e_toks = expected.split()
    if len(a_toks) != len(e_toks):
        return False
    for a_tok, e_tok in zip(a_toks, e_toks, strict=True):
        if case_insensitive:
            if a_tok.lower() == e_tok.lower():
                continue
            return False
        if eps is not None:
            try:
                av = float(a_tok)
                ev = float(e_tok)
                if math.isfinite(av) and math.isfinite(ev):
                    if abs(av - ev) <= eps * max(1.0, abs(ev)):
                        continue
                    return False
            except ValueError:
                pass
        if a_tok != e_tok:
            return False
    return True


async def _compile_and_check_cpp_solution(
    sol_path: Path,
    problem_dir: Path,
    *,
    problem_type: str,
    checker_type: str,
    float_eps: float | None,
    timeout_s: float = 10.0,
    on_chat_event: ChatEventCallback | None = None,
) -> tuple[bool, int, str]:
    """Compile `sol_path` with `g++` (if available) and verify on samples for standard problems.

    Returns `(compiled_ok_or_skipped, samples_passed, error_feedback)`.
    """
    gpp = shutil.which("g++")
    if not gpp:
        return False, 0, ""

    with tempfile.TemporaryDirectory(prefix="cf_sol_") as tmp_dir:
        exe_path = Path(tmp_dir) / ("solution.exe" if shutil.which("cmd") else "solution")
        comp = await asyncio.create_subprocess_exec(
            gpp,
            "-std=c++17",
            "-O2",
            str(sol_path),
            "-o",
            str(exe_path),
            cwd=str(problem_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _c_out, c_err = await asyncio.wait_for(comp.communicate(), timeout=30.0)
        except TimeoutError:
            comp.kill()
            await comp.communicate()
            return False, 0, "g++ compilation timed out after 30s."

        if comp.returncode != 0:
            err_txt = c_err.decode("utf-8", errors="replace").strip()[:3000]
            return False, 0, f"Compilation failed (`g++ -std=c++17 -O2`):\n```\n{err_txt}\n```"

        if on_chat_event is not None:
            on_chat_event("tool", f"Compiled {sol_path.name} cleanly with g++ -std=c++17 -O2", False)

        # Only run standalone stdin/stdout sample checks for standard / float_tolerance problems
        if problem_type and problem_type not in STANDARD_COMPATIBLE_TYPES:
            return True, 0, ""
        if checker_type == "any_valid_answer":
            return True, 0, ""

        samples_dir = problem_dir / "samples"
        in_files = sorted(samples_dir.glob("*.in")) if samples_dir.is_dir() else []
        passed = 0
        eff_eps = (
            float_eps
            if isinstance(float_eps, (int, float))
            else (1e-6 if problem_type == "float_tolerance" or checker_type == "float_tolerance" else None)
        )
        ci = checker_type == "yes_no_case_insensitive"

        for in_f in in_files:
            ans_f = in_f.with_suffix(".ans")
            if not ans_f.is_file():
                continue
            in_bytes = in_f.read_bytes()
            expected = ans_f.read_text(encoding="utf-8", errors="replace")
            run_proc = await asyncio.create_subprocess_exec(
                str(exe_path),
                cwd=str(problem_dir),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out_b, err_b = await asyncio.wait_for(
                    run_proc.communicate(input=in_bytes), timeout=timeout_s
                )
            except TimeoutError:
                run_proc.kill()
                await run_proc.communicate()
                return (
                    True,
                    passed,
                    f"Solution timed out (>{timeout_s:.0f}s) on sample `{in_f.name}`.",
                )

            actual = out_b.decode("utf-8", errors="replace")
            if run_proc.returncode != 0:
                err_s = err_b.decode("utf-8", errors="replace").strip()[:800]
                return (
                    True,
                    passed,
                    f"Runtime error (exit {run_proc.returncode}) on `{in_f.name}`: {err_s}",
                )

            if not _tokens_match_sample(actual, expected, eps=eff_eps, case_insensitive=ci):
                in_preview = in_bytes.decode("utf-8", errors="replace")[:800]
                return (
                    True,
                    passed,
                    (
                        f"Wrong answer on sample `{in_f.name}`.\n"
                        f"Input:\n```\n{in_preview}\n```\n"
                        f"Expected:\n```\n{expected[:800]}\n```\n"
                        f"Actual:\n```\n{actual[:800]}\n```"
                    ),
                )
            passed += 1

        if passed > 0 and on_chat_event is not None:
            on_chat_event("tool", f"{sol_path.name} passed {passed}/{passed} extracted sample(s).", False)
        return True, passed, ""


def _update_solutions_manifest_for_ai(problem_dir: Path, rel_solution_file: str) -> None:
    """Register `solutions/AC/ai_solution.cpp` in `solutions/manifest.json` while keeping existing entries."""
    sol_root = problem_dir / "solutions"
    sol_root.mkdir(parents=True, exist_ok=True)
    manifest_path = sol_root / "manifest.json"
    existing: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = {}

    entries: list[dict[str, Any]] = [
        item
        for item in (existing.get("solutions") or [])
        if isinstance(item, dict) and str(item.get("file") or "") != rel_solution_file
    ]
    entries.insert(
        0,
        {
            "bucket": "AC",
            "file": rel_solution_file,
            "language": "GNU C++17",
            "verdict": "OK",
            "source": "ai_generated",
        },
    )
    counts = {"AC": 0, "WA": 0, "TLE": 0, "RE": 0}
    for item in entries:
        b = str(item.get("bucket") or "").upper()
        if b in counts:
            counts[b] += 1

    existing["counts"] = counts
    existing["total"] = len(entries)
    existing["solutions"] = entries
    manifest_path.write_text(
        json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


async def generate_reference_solution_with_ai(
    problem_dir: Path,
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    max_attempts: int = 3,
    verify_with_compiler: bool = True,
) -> dict[str, Any]:
    """Generate `solutions/AC/ai_solution.cpp` and fill missing time/memory limits in `problem.json`."""
    if not (problem_dir / "statement.md").is_file() and not (
        problem_dir / "problem.json"
    ).is_file():
        raise SkipStep("No extracted statement or problem.json to solve")

    ptype, checker, _is_int = _read_problem_type_info(problem_dir)
    float_eps: float | None = None
    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        try:
            pt_raw = json.loads(pt_path.read_text(encoding="utf-8"))
            if isinstance(pt_raw.get("float_epsilon"), (int, float)):
                float_eps = float(pt_raw["float_epsilon"])
        except (OSError, json.JSONDecodeError):
            pass

    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    ac_dir = problem_dir / "solutions" / "AC"
    ac_dir.mkdir(parents=True, exist_ok=True)
    sol_path = ac_dir / "ai_solution.cpp"

    feedback = ""
    meta: dict[str, Any] = {}
    compiled = False
    verified_samples = 0

    for attempt in range(1, max(1, max_attempts) + 1):
        msg = build_solution_generator_message(problem_dir, feedback=feedback)
        raw_output = await run_prompt_with_agent(
            "generate_solution",
            msg,
            workspace_dir=problem_dir,
            api_key=api_key,
            model=model,
            allow_write=False,
            prompts_dir=prompts_dir,
            on_token=on_token,
            **extra_kwargs,
        )

        # Metadata JSON is optional if the model only emitted C++; parse best-effort
        try:
            parsed_meta = extract_json_object(raw_output)
            if isinstance(parsed_meta, dict):
                meta = parsed_meta
        except (ValueError, json.JSONDecodeError):
            pass

        try:
            cpp_code = extract_cpp_code(raw_output)
        except ValueError as exc:
            feedback = str(exc)
            if attempt >= max(1, max_attempts):
                raise
            if on_chat_event is not None:
                on_chat_event(
                    "retry",
                    f"Missing C++ block ({exc}); retrying ({attempt + 1}/{max_attempts})...",
                    False,
                )
            continue

        sol_path.write_text(cpp_code, encoding="utf-8")

        if verify_with_compiler:
            compiled, verified_samples, check_err = await _compile_and_check_cpp_solution(
                sol_path,
                problem_dir,
                problem_type=ptype,
                checker_type=checker,
                float_eps=float_eps,
                on_chat_event=on_chat_event,
            )
            if check_err:
                feedback = check_err
                if attempt >= max(1, max_attempts):
                    raise RuntimeError(
                        f"Generated reference solution failed verification after {attempt} attempt(s): {check_err}"
                    )
                if on_chat_event is not None:
                    on_chat_event(
                        "retry",
                        f"ai_solution.cpp failed check ({check_err.splitlines()[0]}); retrying ({attempt + 1}/{max_attempts})...",
                        False,
                    )
                continue
        break

    # Fill any missing time_limit, memory_limit, input_output in problem.json
    time_limit = str(meta.get("time_limit") or "").strip()
    memory_limit = str(meta.get("memory_limit") or "").strip()
    input_output = str(meta.get("input_output") or "").strip()
    pj_path = problem_dir / "problem.json"
    if pj_path.is_file():
        try:
            pj = json.loads(pj_path.read_text(encoding="utf-8"))
            if not str(pj.get("time_limit") or "").strip():
                pj["time_limit"] = time_limit or "2 seconds"
            if not str(pj.get("memory_limit") or "").strip():
                pj["memory_limit"] = memory_limit or "256 megabytes"
            if not str(pj.get("input_output") or "").strip():
                pj["input_output"] = input_output or "standard input / standard output"
            time_limit = str(pj["time_limit"])
            memory_limit = str(pj["memory_limit"])
            input_output = str(pj["input_output"])
            pj_path.write_text(
                json.dumps(pj, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except (OSError, json.JSONDecodeError):
            pass
    else:
        time_limit = time_limit or "2 seconds"
        memory_limit = memory_limit or "256 megabytes"
        input_output = input_output or "standard input / standard output"

    _update_solutions_manifest_for_ai(problem_dir, "AC/ai_solution.cpp")

    return {
        "solution_path": str(sol_path),
        "rel_path": "solutions/AC/ai_solution.cpp",
        "time_limit": time_limit,
        "memory_limit": memory_limit,
        "input_output": input_output,
        "compiled": compiled,
        "verified_samples": verified_samples,
        "complexity": str(meta.get("complexity") or "").strip(),
        "notes": str(meta.get("notes") or "").strip(),
        "saved_files": [
            "solutions/AC/ai_solution.cpp",
            "solutions/manifest.json",
            "problem.json",
        ],
    }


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


async def generate_polygon_testlib_files_with_ai(
    problem_dir: Path,
    *,
    force: bool = False,
    api_key: str | None = None,
    model: str | None = None,
    config_path: Path | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    max_attempts: int = 2,
) -> dict[str, Any]:
    """Generate Polygon `testlib.h` C++ `validator.cpp` (and `interactor.cpp`/`checker.cpp` if needed)."""
    ptype, _checker, is_int = _read_problem_type_info(problem_dir)
    is_comm = ptype == "communication"
    is_interactive = ptype == "interactive" or (is_int and not is_comm)
    needs_checker = ptype in {"custom_checker", "output_only"}

    wanted: list[str] = ["validator.cpp"]
    if is_interactive:
        wanted.append("interactor.cpp")
    if needs_checker:
        wanted.append("checker.cpp")

    poly_dir = problem_dir / "polygon"
    existing_checks: dict[str, tuple[Path, ...]] = {
        "validator.cpp": (poly_dir / "validator.cpp", problem_dir / "validator.cpp"),
        "interactor.cpp": (
            poly_dir / "interactor.cpp",
            problem_dir / "interactive" / "interactor.cpp",
            problem_dir / "interactor.cpp",
        ),
        "checker.cpp": (
            poly_dir / "checker.cpp",
            problem_dir / "custom_checker" / "checker.cpp",
            problem_dir / "output_only" / "checker.cpp",
            problem_dir / "checker.cpp",
        ),
    }

    missing = [
        fname
        for fname in wanted
        if force or not any(p.is_file() for p in existing_checks[fname])
    ]
    if not missing:
        return {"generated": [], "skipped": True, "polygon_dir": str(poly_dir)}

    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    req_tuple = tuple(missing)
    base_msg = build_polygon_testlib_message(problem_dir, req_tuple)
    current_msg = base_msg
    extracted: dict[str, str] = {}

    for attempt in range(1, max(1, max_attempts) + 1):
        raw_output = await run_prompt_with_agent(
            "polygon_testlib",
            current_msg,
            workspace_dir=problem_dir,
            api_key=api_key,
            model=model,
            config_path=config_path,
            allow_write=False,
            prompts_dir=prompts_dir,
            on_token=on_token,
            **extra_kwargs,
        )
        try:
            got = extract_named_cpp_files(raw_output, allowed_names=req_tuple)
            extracted.update(got)
            still_missing = [f for f in missing if f not in extracted]
            if not still_missing:
                break
            if attempt >= max(1, max_attempts):
                break
            current_msg = (
                f"{base_msg}\n\n## Missing Files\n"
                f"Previous response missed: {', '.join(still_missing)}. "
                "Output ONLY `### `<filename>`` + ```cpp``` blocks for those missing files."
            )
        except ValueError:
            if attempt >= max(1, max_attempts):
                raise

    poly_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    for fname, code in extracted.items():
        (poly_dir / fname).write_text(code, encoding="utf-8")
        saved.append(f"polygon/{fname}")

    return {
        "generated": saved,
        "skipped": False,
        "polygon_dir": str(poly_dir),
    }
