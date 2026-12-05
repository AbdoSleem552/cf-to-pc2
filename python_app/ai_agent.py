from __future__ import annotations

import ast
import asyncio
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import load_config, resolve_gemini_api_key, resolve_gemini_model
from .dumper import PipelineStep, ProblemContext, SkipStep

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

ChatEventCallback = Callable[[str, str, bool], None]  # (role, text, append_to_last)

_TRANSIENT_BUSY_MARKERS = (
    "429",
    "502",
    "503",
    "504",
    "busy",
    "resource_exhausted",
    "resource exhausted",
    "rate limit",
    "rate_limit",
    "quota",
    "overload",
    "overloaded",
    "capacity",
    "unavailable",
    "try again",
    "too many requests",
    "temporarily",
    "timeout",
    "timed out",
    "connection reset",
    "broken pipe",
    "internal error",
)


def list_prompts(prompts_dir: Path | None = None) -> list[str]:
    root = prompts_dir or PROMPTS_DIR
    if not root.exists():
        return []
    return sorted(
        p.stem
        for p in root.iterdir()
        if p.is_file()
        and p.suffix.lower() in {".md", ".txt"}
        and p.name.lower() != "readme.md"
    )


def load_prompt(prompt_name: str, prompts_dir: Path | None = None) -> str:
    root = prompts_dir or PROMPTS_DIR
    clean = prompt_name.strip()
    if not clean:
        raise ValueError("Prompt name must not be empty.")

    candidates = [
        root / clean,
        root / f"{clean}.md",
        root / f"{clean}.txt",
    ]
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8")

    available = ", ".join(list_prompts(root)) or "(none)"
    raise FileNotFoundError(
        f"Prompt {prompt_name!r} not found in {root}. Available prompts: {available}"
    )


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw model output (supports fenced code blocks)."""
    text = raw_text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise TypeError("Expected JSON object in AI response.")
    return parsed


_DAILY_QUOTA_MARKERS = (
    "per day",
    "perday",
    "free_tier_requests",
    "freetier",
    "generate_content_free_tier_requests",
    "generaterequestsperday",
    "plan and billing details",
)


def is_daily_quota_exhausted_error(exc: BaseException) -> bool:
    """Return True when Gemini API rejects due to daily/free-tier quota exhaustion."""
    parts = [type(exc).__name__, str(exc)]
    cause = getattr(exc, "__cause__", None)
    if cause is not None:
        parts.extend([type(cause).__name__, str(cause)])
    combined = " ".join(parts).lower()
    if any(marker in combined for marker in _DAILY_QUOTA_MARKERS):
        return True
    delay_match = re.search(r"retry\s*delay[:=\s]+(\d+)s", combined)
    if delay_match and int(delay_match.group(1)) >= 300:
        return True
    hour_match = re.search(r"retry in\s+(\d+)\s*h", combined)
    return bool(hour_match and int(hour_match.group(1)) >= 1)


def is_transient_busy_error(exc: BaseException) -> bool:
    """Return True when an exception looks like a short-lived busy/rate-limit error."""
    if is_daily_quota_exhausted_error(exc):
        return False
    parts = [type(exc).__name__, str(exc)]
    cause = getattr(exc, "__cause__", None)
    if cause is not None:
        parts.extend([type(cause).__name__, str(cause)])
    combined = " ".join(parts).lower()
    return any(marker in combined for marker in _TRANSIENT_BUSY_MARKERS)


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
    """Run any prompt from `prompts/` via the Antigravity SDK with busy-model retries & streaming."""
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


def build_problem_analysis_message(problem_dir: Path) -> str:
    """Build the user message containing dumped problem files for AI classification."""
    problem_json_path = problem_dir / "problem.json"
    statement_md_path = problem_dir / "statement.md"

    parts: list[str] = [f"Analyze the Codeforces problem located in: {problem_dir}"]

    if problem_json_path.is_file():
        meta = json.loads(problem_json_path.read_text(encoding="utf-8"))
        compact_meta = {
            "index": meta.get("index"),
            "name": meta.get("name"),
            "url": meta.get("url"),
            "time_limit": meta.get("time_limit"),
            "memory_limit": meta.get("memory_limit"),
            "input_output": meta.get("input_output"),
            "tags": meta.get("tags"),
            "sample_count": len(meta.get("samples") or []),
        }
        parts.append(
            "## problem.json\n" + json.dumps(compact_meta, indent=2, ensure_ascii=False)
        )

    if statement_md_path.is_file():
        parts.append("## statement.md\n" + statement_md_path.read_text(encoding="utf-8"))
    elif not problem_json_path.is_file():
        raise FileNotFoundError(
            f"Neither problem.json nor statement.md found in {problem_dir}"
        )

    parts.append("Classify this problem and return only the JSON schema.")
    return "\n\n".join(parts)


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


STANDARD_COMPATIBLE_TYPES = {"standard", "custom_checker", "float_tolerance"}


def extract_python_code(raw_text: str) -> str:
    """Extract and syntax-check Python generator code from model output."""
    candidates: list[str] = []

    # 1. Prefer line-anchored fenced blocks (including unclosed trailing fence at EOF).
    lines = raw_text.splitlines()
    in_fence = False
    current_lines: list[str] = []
    for line in lines:
        stripped_line = line.strip()
        if not in_fence:
            if re.match(r"^```(?:python|py)?\s*$", stripped_line, re.IGNORECASE):
                in_fence = True
                current_lines = []
        else:
            if re.match(r"^```\s*$", stripped_line):
                candidates.append("\n".join(current_lines).strip())
                in_fence = False
                current_lines = []
            else:
                current_lines.append(line)
    if in_fence and current_lines:
        candidates.append("\n".join(current_lines).strip())

    # 2. Fallback inline/fenced regex if opening fence had extra trailing text.
    if not candidates:
        regex_blocks = re.findall(
            r"```(?:python|py)?[^\n]*\r?\n(.*?)(?:\r?\n```|$)",
            raw_text,
            flags=re.DOTALL | re.IGNORECASE,
        )
        candidates.extend(b.strip() for b in regex_blocks if b.strip())

    valid_blocks: list[str] = []
    first_syntax_err: SyntaxError | None = None
    for candidate in candidates:
        if not candidate:
            continue
        try:
            ast.parse(candidate)
            valid_blocks.append(candidate)
        except SyntaxError as exc:
            if first_syntax_err is None:
                first_syntax_err = exc

    if valid_blocks:
        return max(valid_blocks, key=len) + "\n"

    if first_syntax_err is not None:
        raise ValueError(
            f"Python code block does not contain valid Python: {first_syntax_err}"
        ) from first_syntax_err

    # 3. Last resort: check if raw_text itself (or from first import/def line) is Python.
    stripped = raw_text.strip()
    if stripped:
        try:
            ast.parse(stripped)
            return stripped + "\n"
        except SyntaxError:
            pass

        for i, line in enumerate(lines):
            if re.match(r"^(?:import\s+\w+|from\s+\w+\s+import|def\s+\w+|#!/usr/bin/env\s+python)", line.strip()):
                tail = "\n".join(lines[i:]).strip()
                try:
                    ast.parse(tail)
                    return tail + "\n"
                except SyntaxError as exc:
                    raise ValueError(
                        f"AI output did not contain valid Python code: {exc}"
                    ) from exc

    raise ValueError(
        "AI output did not contain a ```python``` code block (prose only)."
    )


def build_test_generator_message(problem_dir: Path) -> str:
    """Build the user message for generating standard problem corner & stress test cases."""
    parts: list[str] = [
        f"Generate a complete Python 3 test generator for the problem in: {problem_dir}"
    ]

    problem_json_path = problem_dir / "problem.json"
    if problem_json_path.is_file():
        meta = json.loads(problem_json_path.read_text(encoding="utf-8"))
        compact_meta = {
            "index": meta.get("index"),
            "name": meta.get("name"),
            "url": meta.get("url"),
            "time_limit": meta.get("time_limit"),
            "memory_limit": meta.get("memory_limit"),
            "input_output": meta.get("input_output"),
        }
        parts.append(
            "## problem.json\n" + json.dumps(compact_meta, indent=2, ensure_ascii=False)
        )

    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        parts.append("## problem_type.json\n" + pt_path.read_text(encoding="utf-8"))

    stmt_md_path = problem_dir / "statement.md"
    if stmt_md_path.is_file():
        parts.append("## statement.md\n" + stmt_md_path.read_text(encoding="utf-8"))
    elif not problem_json_path.is_file():
        raise FileNotFoundError(
            f"Neither statement.md nor problem.json found in {problem_dir}"
        )

    samples_dir = problem_dir / "samples"
    if samples_dir.is_dir():
        sample_inputs = sorted(samples_dir.glob("*.in"))[:2]
        for s_path in sample_inputs:
            content = s_path.read_text(encoding="utf-8")
            if len(content) <= 2000:
                parts.append(f"## samples/{s_path.name}\n```\n{content.rstrip()}\n```")

    parts.append(
        "Write one complete Python 3 generator script in a ```python``` block that writes 12-20 "
        ".in files (covering small, corner, adversarial, and max-constraint large cases) into sys.argv[1]."
    )
    return "\n\n".join(parts)


def _collect_escaping_solutions_from_disk(problem_dir: Path) -> list[dict[str, Any]]:
    """Read any `unexpected_ac` entries from `check_outputs/{WA,TLE,RE}/summary.json`."""
    found: list[dict[str, Any]] = []
    for bucket in ("WA", "TLE", "RE"):
        summary_file = problem_dir / "check_outputs" / bucket / "summary.json"
        if not summary_file.is_file():
            continue
        try:
            data = json.loads(summary_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for item in data.get("solutions") or []:
            if item.get("status") == "unexpected_ac":
                sol_name = str(item.get("solution") or "")
                found.append(
                    {
                        "bucket": bucket,
                        "solution": sol_name,
                        "rel_path": f"solutions/{bucket}/{sol_name}",
                        "verdict_line": str(item.get("verdict_line") or ""),
                        "actual_verdict": str(item.get("actual_verdict") or "AC"),
                    }
                )
    return found


def build_generator_update_message(
    problem_dir: Path,
    escaping_solutions: list[dict[str, Any]],
) -> str:
    """Build prompt input with problem statement, old `generator.py`, and passing wrong solutions."""
    parts: list[str] = [
        f"Update the Python 3 test generator for the problem in: {problem_dir}"
    ]

    problem_json_path = problem_dir / "problem.json"
    if problem_json_path.is_file():
        meta = json.loads(problem_json_path.read_text(encoding="utf-8"))
        compact_meta = {
            "index": meta.get("index"),
            "name": meta.get("name"),
            "url": meta.get("url"),
            "time_limit": meta.get("time_limit"),
            "memory_limit": meta.get("memory_limit"),
            "input_output": meta.get("input_output"),
        }
        parts.append(
            "## problem.json\n" + json.dumps(compact_meta, indent=2, ensure_ascii=False)
        )

    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        parts.append("## problem_type.json\n" + pt_path.read_text(encoding="utf-8"))

    stmt_md_path = problem_dir / "statement.md"
    if stmt_md_path.is_file():
        parts.append("## statement.md\n" + stmt_md_path.read_text(encoding="utf-8"))

    gen_path = problem_dir / "generator.py"
    if gen_path.is_file():
        parts.append(
            f"## Existing generator.py\n```python\n{gen_path.read_text(encoding='utf-8').rstrip()}\n```"
        )
    else:
        parts.append("## Existing generator.py\n(Not created yet — generate full initial + hack tests.)")

    inputs_dir = problem_dir / "inputs"
    if inputs_dir.is_dir():
        existing_ins = sorted(p.name for p in inputs_dir.glob("*.in") if p.is_file())
        if existing_ins:
            parts.append("## Current inputs/*.in\n" + ", ".join(existing_ins))

    sol_blocks: list[str] = []
    for entry in escaping_solutions[:4]:
        bucket = str(entry.get("bucket") or "WA")
        sol_name = str(entry.get("solution") or "")
        rel_path = str(entry.get("rel_path") or f"solutions/{bucket}/{sol_name}")
        sol_file = problem_dir / rel_path
        src = ""
        if sol_file.is_file():
            src = sol_file.read_text(encoding="utf-8", errors="replace")
            if len(src) > 10000:
                src = src[:10000] + "\n# ... [truncated]"
        ext = sol_file.suffix.lstrip(".") or "txt"
        verdict_line = str(entry.get("verdict_line") or "Yes")
        sol_blocks.append(
            f"### Escaping {bucket} solution: `{sol_name}` (PC^2 verdict: `{verdict_line}`)\n"
            f"```{ext}\n{src.rstrip()}\n```"
        )
    if sol_blocks:
        parts.append("## Escaping Solutions That Unexpectedly Passed\n\n" + "\n\n".join(sol_blocks))

    parts.append(
        "Update `generator.py` to keep existing valid test cases AND add targeted hack tests that break "
        "every escaping solution above (WA -> wrong output, TLE -> exceeds time limit, RE -> runtime crash). "
        "Output ONLY ONE ```python``` fenced code block."
    )
    return "\n\n".join(parts)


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


async def _run_python_generator_file(
    generator_path: Path,
    inputs_dir: Path,
    cwd: Path,
    *,
    timeout_s: float = 60.0,
    clear_outputs_dir: Path | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> list[str]:
    """Clear stale test files and run a Python generator script into `inputs_dir`."""
    inputs_dir.mkdir(parents=True, exist_ok=True)
    for pattern in ("*.in", "*.ans"):
        for stale in inputs_dir.glob(pattern):
            stale.unlink(missing_ok=True)
    if clear_outputs_dir is not None and clear_outputs_dir.is_dir():
        for stale in clear_outputs_dir.glob("*.ans"):
            stale.unlink(missing_ok=True)
    (cwd / "verification_report.json").unlink(missing_ok=True)

    if on_chat_event is not None:
        on_chat_event("tool", f"Running {generator_path.name} -> {inputs_dir}", False)

    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(generator_path),
        str(inputs_dir),
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_s
        )
    except asyncio.TimeoutError as exc:
        proc.kill()
        await proc.communicate()
        raise RuntimeError(f"{generator_path.name} timed out after {timeout_s:.0f}s.") from exc

    stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

    if on_chat_event is not None and stdout_text:
        on_chat_event("tool", f"{generator_path.name} output:\n{stdout_text}", False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"{generator_path.name} failed (exit {proc.returncode}): {stderr_text or stdout_text}"
        )

    generated_files = sorted(p.name for p in inputs_dir.glob("*.in") if p.is_file())
    if not generated_files:
        raise RuntimeError(
            f"{generator_path.name} exited cleanly but produced no .in files in {inputs_dir}."
        )
    return generated_files


def extract_interactive_scripts(raw_text: str) -> tuple[str, str]:
    """Extract and syntax-check `(generator_code, validator_code)` from AI output."""
    lines = raw_text.splitlines()
    blocks: list[str] = []
    in_fence = False
    cur: list[str] = []
    for line in lines:
        s = line.strip()
        if not in_fence:
            if re.match(r"^```(?:python|py)?\s*$", s, re.IGNORECASE):
                in_fence = True
                cur = []
        else:
            if re.match(r"^```\s*$", s):
                blocks.append("\n".join(cur).strip())
                in_fence = False
                cur = []
            else:
                cur.append(line)
    if in_fence and cur:
        blocks.append("\n".join(cur).strip())

    if len(blocks) < 2:
        blocks = [
            b.strip()
            for b in re.findall(
                r"```(?:python|py)?[^\n]*\r?\n(.*?)(?:\r?\n```|$)",
                raw_text,
                flags=re.DOTALL | re.IGNORECASE,
            )
            if b.strip()
        ]

    valid: list[str] = []
    for b in blocks:
        if not b:
            continue
        try:
            ast.parse(b)
            valid.append(b + "\n")
        except SyntaxError as exc:
            raise ValueError(f"Interactive script block has invalid Python syntax: {exc}") from exc

    if len(valid) < 2:
        raise ValueError(
            "AI output must contain two valid ```python``` blocks: generator.py and validator.py."
        )

    gen_code: str | None = None
    val_code: str | None = None
    for code in valid:
        head = "\n".join(code.splitlines()[:6]).lower()
        if "validator" in head or "sys.exit(42)" in code or "judgemessage.txt" in code:
            if val_code is None:
                val_code = code
            elif gen_code is None:
                gen_code = code
        else:
            if gen_code is None:
                gen_code = code
            elif val_code is None:
                val_code = code

    return (gen_code or valid[0], val_code or valid[1])


def build_interactive_validator_message(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
) -> str:
    """Build user prompt message for generating or repairing interactive generator + PC^2 validator."""
    parts: list[str] = [
        f"Build/update PC^2 interactive test generator.py and CLICS validator.py for: {problem_dir}"
    ]

    problem_json_path = problem_dir / "problem.json"
    if problem_json_path.is_file():
        meta = json.loads(problem_json_path.read_text(encoding="utf-8"))
        compact_meta = {
            "index": meta.get("index"),
            "name": meta.get("name"),
            "url": meta.get("url"),
            "time_limit": meta.get("time_limit"),
            "memory_limit": meta.get("memory_limit"),
            "input_output": meta.get("input_output"),
        }
        parts.append("## problem.json\n" + json.dumps(compact_meta, indent=2, ensure_ascii=False))

    pt_path = problem_dir / "problem_type.json"
    if pt_path.is_file():
        parts.append("## problem_type.json\n" + pt_path.read_text(encoding="utf-8"))

    stmt_md_path = problem_dir / "statement.md"
    if stmt_md_path.is_file():
        parts.append("## statement.md\n" + stmt_md_path.read_text(encoding="utf-8"))

    samples_dir = problem_dir / "samples"
    if samples_dir.is_dir():
        for s_path in sorted(samples_dir.glob("*.in"))[:2]:
            content = s_path.read_text(encoding="utf-8")
            if len(content) <= 2000:
                parts.append(f"## samples/{s_path.name}\n```\n{content.rstrip()}\n```")

    if feedback:
        old_gen = problem_dir / "interactive" / "generator.py"
        old_val = problem_dir / "interactive" / "validator.py"
        if old_gen.is_file():
            parts.append(
                f"## Existing interactive/generator.py\n```python\n{old_gen.read_text(encoding='utf-8').rstrip()}\n```"
            )
        if old_val.is_file():
            parts.append(
                f"## Existing interactive/validator.py\n```python\n{old_val.read_text(encoding='utf-8').rstrip()}\n```"
            )

        mode = str(feedback.get("mode") or "")
        sols = list(feedback.get("solutions") or [])
        fb_blocks: list[str] = []
        for item in sols[:3]:
            sol_name = str(item.get("solution") or "")
            rel = str(item.get("rel_path") or "")
            verdict_line = str(item.get("verdict_line") or "")
            judge_msg = str(item.get("judge_message") or "")
            src = ""
            if rel and (problem_dir / rel).is_file():
                src = (problem_dir / rel).read_text(encoding="utf-8", errors="replace")[:9000]
            fb_blocks.append(
                f"### {sol_name} (verdict: `{verdict_line}`)\n"
                + (f"Validator feedback: `{judge_msg}`\n" if judge_msg else "")
                + f"```\n{src.rstrip()}\n```"
            )
        header = (
            "## REPAIR REQUIRED: Valid AC solution(s) failed against validator.py!\n"
            "Fix protocol/flush/range bugs in `validator.py` so ALL valid AC solutions exit 42."
            if mode == "ac_failed"
            else "## REPAIR REQUIRED: Wrong solution(s) passed with exit code 42 (Yes)!\n"
            "Update `generator.py` and/or `validator.py` so these solutions are rejected (exit 43 / TLE / RE)."
        )
        parts.append(header + "\n\n" + "\n\n".join(fb_blocks))

    return "\n\n".join(parts)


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
        else _collect_escaping_solutions_from_disk(problem_dir)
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

        # Also materialize an authentic PC^2 interactive CDP package for reference/Linux PC^2.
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
