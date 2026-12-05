"""AI prompt orchestration and workflow step factories backed by `python_app.ai`."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .ai import (
    PROMPTS_DIR,
    ChatEventCallback,
    build_generator_update_message,
    build_interactive_validator_message,
    build_problem_analysis_message,
    build_problem_chat_message,
    build_test_generator_message,
    collect_escaping_solutions_from_disk,
    extract_interactive_scripts,
    extract_json_object,
    extract_python_code,
    is_daily_quota_exhausted_error,
    is_transient_busy_error,
    list_prompts,
    load_prompt,
    run_python_generator_file,
)
from .config import load_config, resolve_gemini_api_key, resolve_gemini_model
from .dumper import PipelineStep, ProblemContext, SkipStep

STANDARD_COMPATIBLE_TYPES = {"standard", "custom_checker", "float_tolerance"}

_run_python_generator_file = run_python_generator_file

__all__ = [
    "PROMPTS_DIR",
    "STANDARD_COMPATIBLE_TYPES",
    "ChatEventCallback",
    "build_generator_update_message",
    "build_interactive_validator_message",
    "build_problem_analysis_message",
    "build_problem_chat_message",
    "build_test_generator_message",
    "chat_with_ai_about_problem",
    "detect_problem_type_with_ai",
    "extract_interactive_scripts",
    "extract_json_object",
    "extract_python_code",
    "generate_interactive_suite_with_ai",
    "generate_standard_tests_with_ai",
    "is_daily_quota_exhausted_error",
    "is_transient_busy_error",
    "list_prompts",
    "load_prompt",
    "make_detect_type_pipeline_step",
    "make_generate_tests_pipeline_step",
    "make_interactive_setup_pipeline_step",
    "run_prompt_with_agent",
    "update_generator_with_ai",
]


async def run_prompt_with_agent(
    prompt_name: str,
    user_message: str,
    *,
    workspace_dir: Path | None = None,
    api_key: str | None = None,
    model: str | None = None,
    allow_write: bool = False,
    prompts_dir: Path | None = None,
    max_api_retries: int | None = None,
    busy_retry_attempts: int | None = None,
    busy_retry_initial_delay_s: float | None = None,
    on_token: Callable[[str], None] | None = None,
    on_tool_call: Callable[[str, Any], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> str:
    """Run any prompt from `prompts/` via the Antigravity SDK with busy-model retries & daily-quota fail-fast."""
    try:
        from google.antigravity import Agent, CapabilitiesConfig, LocalAgentConfig
        from google.antigravity.types import (
            ModelAPIRetryConfig,
            ModelOutputRetryConfig,
            RetryConfig,
            Text,
            Thought,
            ToolCall,
            ToolResult,
        )
    except ImportError as exc:
        raise RuntimeError(
            "google-antigravity SDK is not installed in this Python environment. "
            "Install it with: pip install google-antigravity"
        ) from exc

    cfg = load_config()
    system_instructions = load_prompt(prompt_name, prompts_dir=prompts_dir)
    key = resolve_gemini_api_key(api_key)
    selected_model = resolve_gemini_model(model)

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

    config = LocalAgentConfig(
        api_key=key,
        model=selected_model,
        retry_config=RetryConfig(
            api_retry=ModelAPIRetryConfig(
                max_retries=sdk_retries,
                initial_sleep_duration_ms=2000,
                exponential_multiplier=2.0,
                jitter_range=0.25,
            ),
            model_output_retry=ModelOutputRetryConfig(max_retries=5),
        ),
        system_instructions=system_instructions,
        capabilities=CapabilitiesConfig() if allow_write else None,
        workspaces=[str(workspace_dir)] if workspace_dir is not None else None,
    )

    if on_chat_event:
        preview = (
            user_message
            if len(user_message) <= 600
            else user_message[:600] + "\n... [truncated]"
        )
        on_chat_event(
            "prompt",
            f"[System: prompts/{prompt_name}.md | Model: {selected_model}]\n{preview}",
            False,
        )

    for attempt in range(1, outer_attempts + 1):
        chunks: list[str] = []
        try:
            async with Agent(config) as agent:
                response = await agent.chat(user_message)
                async for chunk in response.chunks:
                    if isinstance(chunk, Text):
                        chunks.append(chunk.text)
                        if on_token:
                            on_token(chunk.text)
                        if on_chat_event:
                            on_chat_event("model", chunk.text, True)
                    elif isinstance(chunk, Thought):
                        if on_chat_event:
                            on_chat_event("thought", chunk.text, True)
                    elif isinstance(chunk, ToolCall):
                        if on_tool_call:
                            on_tool_call(str(chunk.name), chunk.args)
                        if on_chat_event:
                            args_str = json.dumps(chunk.args, ensure_ascii=False)
                            on_chat_event(
                                "tool", f"Call {chunk.name}({args_str})", False
                            )
                    elif isinstance(chunk, ToolResult) and on_chat_event:
                        detail = (
                            f"Error: {chunk.error}"
                            if chunk.error
                            else str(chunk.result)
                        )
                        if len(detail) > 400:
                            detail = detail[:400] + "..."
                        on_chat_event("tool", f"Result {chunk.name}: {detail}", False)

            return "".join(chunks)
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
        (problem_dir / "problem_type.json").write_text(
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
    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        try:
            pt_data = json.loads(pt_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pt_data = {}
        ptype = str(pt_data.get("problem_type") or "").lower()
        is_int = bool(pt_data.get("is_interactive")) or ptype == "interactive"
        if pt_data and not is_int:
            raise SkipStep(f"Not an interactive problem (type={ptype or 'standard'})")

    inter_dir = problem_dir / "interactive"
    inter_dir.mkdir(parents=True, exist_ok=True)
    generator_path = inter_dir / "generator.py"
    validator_path = inter_dir / "validator.py"
    inputs_dir = problem_dir / "inputs"

    base_msg = build_interactive_validator_message(problem_dir, feedback=feedback)
    current_msg = base_msg
    extra_kwargs: dict[str, Any] = {}
    if on_chat_event is not None:
        extra_kwargs["on_chat_event"] = on_chat_event

    last_error: Exception | None = None
    for attempt in range(1, max(1, max_code_attempts) + 1):
        raw_output = await run_prompt_with_agent(
            "interactive_validator",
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
            gen_code, val_code = extract_interactive_scripts(raw_output)
            generator_path.write_text(gen_code, encoding="utf-8")
            validator_path.write_text(val_code, encoding="utf-8")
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
                "validator_path": str(validator_path),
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
                    f"Interactive generator/validator invalid ({exc}). Retrying ({attempt + 1}/{max_code_attempts})...",
                    False,
                )
            prev_tail = raw_output.strip()[-1200:]
            current_msg = (
                f"{base_msg}\n\n"
                "## Repair Required\n"
                f"Previous response failed: {exc}\n"
                "Output TWO valid self-contained ```python``` fenced blocks: generator.py and validator.py.\n"
                f"Previous output tail:\n{prev_tail}"
            )

    assert last_error is not None
    raise last_error


async def generate_standard_tests_with_ai(
    problem_dir: Path,
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Generate `generator.py` via AI and execute it to populate `<problem_dir>/inputs/*.in`."""
    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        try:
            pt_data = json.loads(pt_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pt_data = {}
        ptype = str(pt_data.get("problem_type") or "standard").lower()
        if pt_data.get("is_interactive") or (
            ptype and ptype not in STANDARD_COMPATIBLE_TYPES
        ):
            raise SkipStep(f"Not a standard-input problem (type={ptype})")

    base_msg = build_test_generator_message(problem_dir)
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
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
    timeout_s: float = 60.0,
    max_code_attempts: int = 3,
) -> dict[str, Any]:
    """Update existing `generator.py` using AI to break passing WA/TLE/RE solutions."""
    targets = (
        list(escaping_solutions)
        if escaping_solutions is not None
        else collect_escaping_solutions_from_disk(problem_dir)
    )
    if not targets:
        raise SkipStep("No escaping WA/TLE/RE solutions found to refine against")

    base_msg = build_generator_update_message(problem_dir, targets)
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
    res["updated_for"] = [str(t.get("solution") or "") for t in targets]
    return res


async def chat_with_ai_about_problem(
    problem_dir: Path,
    question: str,
    *,
    context_keys: set[str] | None = None,
    history: list[tuple[str, str]] | None = None,
    api_key: str | None = None,
    model: str | None = None,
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


def make_interactive_setup_pipeline_step(
    *,
    api_key: str | None = None,
    model: str | None = None,
    prompts_dir: Path | None = None,
) -> PipelineStep:
    """Create a PipelineStep for interactive problems (AI generator.py + PC^2 CLICS validator.py)."""

    async def _step_interactive_setup(ctx: ProblemContext) -> str:
        if not (ctx.problem_dir / "statement.md").is_file() and not (
            ctx.problem_dir / "problem.json"
        ).is_file():
            raise SkipStep("No dumped statement files to inspect")

        def _forward_chat(role: str, text: str, append: bool) -> None:
            ctx.emit_chat(
                role,
                text,
                step_label="Interactive Gen & Validator (AI)",
                append_to_last=append,
            )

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
                f"Repairing interactive validator/generator ({mode}: {sols}) via prompts/interactive_validator.md",
                step_label="Interactive Gen & Validator (AI)",
                force_emit=True,
            )

        res = await generate_interactive_suite_with_ai(
            ctx.problem_dir,
            feedback=feedback,
            api_key=api_key,
            model=model,
            prompts_dir=prompts_dir,
            on_chat_event=_forward_chat,
        )

        from pc2_bridge import build_cdp

        cdp_dir = ctx.problem_dir / "interactive" / "cdp" / "config"
        val_path = Path(str(res["validator_path"]))
        build_cdp(
            cdp_dir,
            ctx.problem_dir / "inputs",
            timeout_sec=5,
            allow_missing_ans=True,
            interactive_validator=val_path,
        )

        for rel in (
            "interactive/generator.py",
            "interactive/validator.py",
            "interactive/cdp/config/custom/problem.yaml",
        ):
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)
        for fname in res["files"]:
            rel = f"inputs/{fname}"
            if rel not in ctx.flow.saved_files:
                ctx.flow.saved_files.append(rel)

        action_word = "Repaired" if feedback else "Built"
        detail = f"{action_word} validator + {res['count']} interactive test(s)"
        ctx.emit_chat(
            "step",
            detail,
            step_label="Interactive Gen & Validator (AI)",
            force_emit=True,
        )
        return detail

    return PipelineStep(
        "interactive_setup",
        "Interactive Gen & Validator (AI)",
        _step_interactive_setup,
        branch="interactive",
    )
