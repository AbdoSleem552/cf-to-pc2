from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .code_extract import extract_local_pdf_text


def _append_problem_sections(
    parts: list[str],
    problem_dir: Path,
    *,
    include_extras: bool = False,
    include_type: bool = False,
    include_samples: bool = False,
    require_any_source: bool = False,
) -> None:
    """Append compact problem.json, optional problem_type.json, statement.md, and samples."""
    problem_json_path = problem_dir / "problem.json"
    if problem_json_path.is_file():
        meta = json.loads(problem_json_path.read_text(encoding="utf-8"))
        compact_meta: dict[str, Any] = {
            "index": meta.get("index"),
            "name": meta.get("name"),
            "url": meta.get("url"),
            "time_limit": meta.get("time_limit"),
            "memory_limit": meta.get("memory_limit"),
            "input_output": meta.get("input_output"),
        }
        if include_extras:
            compact_meta["tags"] = meta.get("tags")
            compact_meta["sample_count"] = len(meta.get("samples") or [])
        parts.append(
            "## problem.json\n" + json.dumps(compact_meta, indent=2, ensure_ascii=False)
        )

    if include_type:
        pt_path = problem_dir / "problem_type.json"
        if pt_path.is_file():
            parts.append("## problem_type.json\n" + pt_path.read_text(encoding="utf-8"))

    stmt_md_path = problem_dir / "statement.md"
    if stmt_md_path.is_file():
        parts.append("## statement.md\n" + stmt_md_path.read_text(encoding="utf-8"))
    elif require_any_source and not problem_json_path.is_file():
        raise FileNotFoundError(
            f"Neither problem.json nor statement.md found in {problem_dir}"
        )

    if include_samples:
        samples_dir = problem_dir / "samples"
        if samples_dir.is_dir():
            for s_path in sorted(samples_dir.glob("*.in"))[:2]:
                content = s_path.read_text(encoding="utf-8")
                if len(content) <= 2000:
                    parts.append(
                        f"## samples/{s_path.name}\n```\n{content.rstrip()}\n```"
                    )


def build_problem_analysis_message(problem_dir: Path) -> str:
    """Build the user message containing dumped problem files for AI classification."""
    parts: list[str] = [f"Analyze the Codeforces problem located in: {problem_dir}"]
    _append_problem_sections(
        parts, problem_dir, include_extras=True, require_any_source=True
    )
    parts.append("Classify this problem and return only the JSON schema.")
    return "\n\n".join(parts)


def build_test_generator_message(
    problem_dir: Path,
    *,
    user_hints: str = "",
) -> str:
    """Build prompt input for `generate_tests_standard.md`."""
    parts: list[str] = [
        f"Generate a complete Python 3 test generator for the problem in: {problem_dir}"
    ]
    _append_problem_sections(
        parts,
        problem_dir,
        include_type=True,
        include_samples=True,
        require_any_source=True,
    )
    if user_hints.strip():
        parts.append("## User Hints & Feedback\n" + user_hints.strip())
    parts.append(
        "Write one complete Python 3 generator script in a ```python``` block that writes 12-20 "
        ".in files (covering small, corner, adversarial, and max-constraint large cases) into sys.argv[1]."
    )
    return "\n\n".join(parts)


def collect_escaping_solutions_from_disk(problem_dir: Path) -> list[dict[str, Any]]:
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


def collect_wrong_feedback_from_disk(problem_dir: Path) -> list[dict[str, Any]]:
    """Collect verification warnings or wrong/failing solution results from disk."""
    feedback: list[dict[str, Any]] = []
    vrep = problem_dir / "verification_report.json"
    if vrep.is_file():
        try:
            data = json.loads(vrep.read_text(encoding="utf-8"))
            warnings = [str(w) for w in (data.get("warnings") or []) if str(w).strip()]
            if warnings:
                feedback.append(
                    {
                        "bucket": "AC_VERIFY",
                        "solution": "verification_report.json",
                        "verdict_line": f"{len(warnings)} AC output warning(s)",
                        "detail": "\n".join(warnings[:8]),
                    }
                )
        except (OSError, json.JSONDecodeError):
            pass

    for bucket in ("WA", "TLE", "RE"):
        summary_file = problem_dir / "check_outputs" / bucket / "summary.json"
        if not summary_file.is_file():
            continue
        try:
            data = json.loads(summary_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for item in data.get("solutions") or []:
            status = str(item.get("status") or "")
            if status in {"mismatch", "compile_error"}:
                sol_name = str(item.get("solution") or "")
                feedback.append(
                    {
                        "bucket": bucket,
                        "solution": sol_name,
                        "rel_path": f"solutions/{bucket}/{sol_name}",
                        "verdict_line": str(item.get("verdict_line") or status),
                        "detail": str(item.get("compile_error") or item.get("detail") or ""),
                    }
                )
    return feedback


def build_generator_update_message(
    problem_dir: Path,
    escaping_solutions: list[dict[str, Any]],
    *,
    user_hints: str = "",
    wrong_feedback: list[dict[str, Any]] | None = None,
) -> str:
    """Build prompt input with statement, old `generator.py`, passing/wrong solutions, and user hints."""
    parts: list[str] = [
        f"Update the Python 3 test generator for the problem in: {problem_dir}"
    ]
    _append_problem_sections(parts, problem_dir, include_type=True)

    gen_path = problem_dir / "generator.py"
    if gen_path.is_file():
        parts.append(
            f"## Existing generator.py\n```python\n{gen_path.read_text(encoding='utf-8').rstrip()}\n```"
        )
    else:
        parts.append(
            "## Existing generator.py\n(Not created yet — generate full initial + hack tests.)"
        )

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
        parts.append(
            "## Escaping Solutions That Unexpectedly Passed\n\n"
            + "\n\n".join(sol_blocks)
        )

    wrong_blocks: list[str] = []
    for entry in (wrong_feedback or [])[:4]:
        bucket = str(entry.get("bucket") or "WRONG")
        sol_name = str(entry.get("solution") or "")
        verdict_line = str(entry.get("verdict_line") or "")
        detail = str(entry.get("detail") or "").strip()
        rel_path = str(entry.get("rel_path") or "")
        src = ""
        if rel_path and (problem_dir / rel_path).is_file():
            src = (problem_dir / rel_path).read_text(encoding="utf-8", errors="replace")
            if len(src) > 6000:
                src = src[:6000] + "\n# ... [truncated]"
        ext = Path(sol_name).suffix.lstrip(".") or "txt"
        block = f"### {bucket}: `{sol_name}` ({verdict_line})"
        if detail:
            block += f"\n```\n{detail[:1500]}\n```"
        if src:
            block += f"\n```{ext}\n{src.rstrip()}\n```"
        wrong_blocks.append(block)
    if wrong_blocks:
        parts.append(
            "## Solutions / Verification Feedback (Got Wrong or Failed)\n\n"
            + "\n\n".join(wrong_blocks)
        )

    if user_hints.strip():
        parts.append("## User Hints & Feedback\n" + user_hints.strip())

    parts.append(
        "Update `generator.py` to keep valid test cases AND address the escaping solutions, "
        "wrong/failing feedback, and user hints above. "
        "Output ONLY ONE ```python``` fenced code block."
    )
    return "\n\n".join(parts)


def _build_dual_script_message(
    problem_dir: Path,
    *,
    intro: str,
    subdir_name: str,
    primary_filename: str,
    judge_filename: str,
    fix_ac_msg: str,
    fix_wrong_msg: str,
    feedback: dict[str, Any] | None = None,
) -> str:
    """Shared prompt builder for two-script PC^2 problem modes (interactive, custom_checker, communication, output_only)."""
    parts: list[str] = [f"{intro}: {problem_dir}"]
    _append_problem_sections(
        parts, problem_dir, include_type=True, include_samples=True
    )

    if feedback:
        old_primary = problem_dir / subdir_name / primary_filename
        old_judge = problem_dir / subdir_name / judge_filename
        if old_primary.is_file():
            parts.append(
                f"## Existing {subdir_name}/{primary_filename}\n```python\n"
                f"{old_primary.read_text(encoding='utf-8').rstrip()}\n```"
            )
        if old_judge.is_file():
            parts.append(
                f"## Existing {subdir_name}/{judge_filename}\n```python\n"
                f"{old_judge.read_text(encoding='utf-8').rstrip()}\n```"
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
                src = (problem_dir / rel).read_text(
                    encoding="utf-8", errors="replace"
                )[:9000]
            fb_blocks.append(
                f"### {sol_name} (verdict: `{verdict_line}`)\n"
                + (f"Judge feedback: `{judge_msg}`\n" if judge_msg else "")
                + f"```\n{src.rstrip()}\n```"
            )
        header = (
            f"## Cycle Repair Feedback: Valid AC solution(s) failed!\n{fix_ac_msg}"
            if mode == "ac_failed"
            else f"## Cycle Repair Feedback: Wrong solution(s) passed (exit 42)!\n{fix_wrong_msg}"
        )
        parts.append(header + "\n\n" + "\n\n".join(fb_blocks))
    else:
        ac_dir = problem_dir / "solutions" / "AC"
        if ac_dir.is_dir():
            for sol_p in sorted(ac_dir.iterdir())[:1]:
                if sol_p.is_file():
                    src = sol_p.read_text(encoding="utf-8", errors="replace")[:3500]
                    parts.append(
                        f"## Reference Accepted Submission ({sol_p.name})\n```\n{src.rstrip()}\n```"
                    )

    parts.append(
        "## Strict Response Contract\n"
        "Do NOT write/edit files on disk and do NOT call tools or run commands. "
        "Reply ONLY with TWO complete ```python fenced code blocks (and zero prose outside):\n"
        f"1. `# === FILE: {primary_filename} ===`\n"
        f"2. `# === FILE: {judge_filename} ===`"
    )

    return "\n\n".join(parts)


def build_interactive_validator_message(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
) -> str:
    """Build user prompt message for generating or repairing interactive generator + PC^2 validator."""
    return _build_dual_script_message(
        problem_dir,
        intro="Build/update PC^2 interactive test generator.py and CLICS validator.py for",
        subdir_name="interactive",
        primary_filename="generator.py",
        judge_filename="validator.py",
        fix_ac_msg="Fix protocol/flush/range bugs in `validator.py` so ALL valid AC solutions exit 42.",
        fix_wrong_msg="Update `generator.py` and/or `validator.py` so wrong solutions are rejected (exit 43 / TLE / RE).",
        feedback=feedback,
    )


def build_custom_checker_message(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
) -> str:
    """Build prompt message for multi-valid-answer (`custom_checker`) generator + CLICS output checker."""
    return _build_dual_script_message(
        problem_dir,
        intro="Build/update PC^2 special-judge test generator.py and CLICS output checker.py for",
        subdir_name="custom_checker",
        primary_filename="generator.py",
        judge_filename="checker.py",
        fix_ac_msg="Fix overly strict checks in `checker.py` so ALL valid AC outputs are accepted with exit 42.",
        fix_wrong_msg="Update `generator.py` and/or tighten `checker.py` validation so invalid solutions fail (exit 43 / TLE / RE).",
        feedback=feedback,
    )


def build_communication_runner_message(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
) -> str:
    """Build prompt message for two-run/multi-pass `communication` generator + judge harness."""
    return _build_dual_script_message(
        problem_dir,
        intro="Build/update PC^2 communication test generator.py and two-pass judge harness.py for",
        subdir_name="communication",
        primary_filename="generator.py",
        judge_filename="harness.py",
        fix_ac_msg="Fix encoding/decoding protocol framing in `harness.py` so valid AC solutions exit 42.",
        fix_wrong_msg="Strengthen `generator.py` and/or `harness.py` checks so wrong submissions fail with exit 43.",
        feedback=feedback,
    )


def build_output_only_message(
    problem_dir: Path,
    feedback: dict[str, Any] | None = None,
) -> str:
    """Build prompt message for `output_only` fixed input extractor + CLICS output checker."""
    return _build_dual_script_message(
        problem_dir,
        intro="Build/update PC^2 output-only fixed input extractor.py and CLICS output checker.py for",
        subdir_name="output_only",
        primary_filename="extractor.py",
        judge_filename="checker.py",
        fix_ac_msg="Fix input extraction or `checker.py` validation so valid AC outputs exit 42.",
        fix_wrong_msg="Tighten `extractor.py` and/or `checker.py` so invalid outputs exit 43.",
        feedback=feedback,
    )


def build_pdf_extract_message(problem_dir: Path) -> str:
    """Build prompt message with contest PDF attachment text for extracting `pdf_only` problems."""
    parts: list[str] = [
        f"Extract the statement, limits, samples, and true problem type for the problem in: {problem_dir}"
    ]
    _append_problem_sections(parts, problem_dir, include_extras=True, include_type=True)

    pdf_candidates: list[Path] = []
    for root in (problem_dir / "attachments", problem_dir.parent / "attachments"):
        if root.is_dir():
            pdf_candidates.extend(sorted(root.glob("*.pdf")))

    if pdf_candidates:
        for pdf_p in pdf_candidates[:3]:
            extracted = extract_local_pdf_text(pdf_p, max_chars=22000)
            parts.append(f"## PDF Attachment: {pdf_p.name}\n```text\n{extracted}\n```")
    else:
        parts.append("No local *.pdf attachment files were found alongside this problem directory.")

    parts.append("Return ONLY valid JSON following the extract_pdf_statement schema.")
    return "\n\n".join(parts)


def build_problem_chat_message(
    problem_dir: Path,
    question: str,
    *,
    context_keys: set[str] | None = None,
    history: list[tuple[str, str]] | None = None,
) -> str:
    """Build a focused user prompt for free-form problem Q&A in the Agent Chat panel."""
    keys = context_keys if context_keys is not None else {"statement", "generator", "validator", "reports"}
    parts: list[str] = [f"Workspace problem directory: {problem_dir}"]

    if "statement" in keys:
        _append_problem_sections(
            parts,
            problem_dir,
            include_extras=True,
            include_type=True,
            include_samples=True,
        )

    if "generator" in keys:
        for rel in (
            "generator.py",
            "interactive/generator.py",
            "custom_checker/generator.py",
            "communication/generator.py",
            "output_only/extractor.py",
        ):
            gen_p = problem_dir / rel
            if gen_p.is_file():
                src = gen_p.read_text(encoding="utf-8", errors="replace")[:9000]
                parts.append(f"## {rel}\n```python\n{src.rstrip()}\n```")

    if "validator" in keys:
        for rel in (
            "interactive/validator.py",
            "custom_checker/checker.py",
            "communication/harness.py",
            "output_only/checker.py",
        ):
            val_p = problem_dir / rel
            if val_p.is_file():
                src = val_p.read_text(encoding="utf-8", errors="replace")[:9000]
                parts.append(f"## {rel}\n```python\n{src.rstrip()}\n```")

    if "solutions" in keys:
        sol_root = problem_dir / "solutions"
        if sol_root.is_dir():
            for bucket in ("AC", "WA", "TLE", "RE"):
                bdir = sol_root / bucket
                if not bdir.is_dir():
                    continue
                for sol_file in sorted(bdir.iterdir())[:1]:
                    if sol_file.is_file():
                        src = sol_file.read_text(encoding="utf-8", errors="replace")[:5000]
                        parts.append(
                            f"## solutions/{bucket}/{sol_file.name}\n```\n{src.rstrip()}\n```"
                        )

    if "reports" in keys:
        report_candidates = (
            "verification_report.json",
            "check_outputs/WA/summary.json",
            "check_outputs/TLE/summary.json",
            "check_outputs/RE/summary.json",
            "interactive/ac_summary.json",
            "interactive/wrong_summary.json",
            "custom_checker/ac_summary.json",
            "custom_checker/wrong_summary.json",
            "communication/ac_summary.json",
            "communication/wrong_summary.json",
            "output_only/ac_summary.json",
            "output_only/wrong_summary.json",
        )
        for rel in report_candidates:
            rfile = problem_dir / rel
            if rfile.is_file():
                raw = rfile.read_text(encoding="utf-8", errors="replace")[:3500]
                parts.append(f"## {rel}\n```json\n{raw.rstrip()}\n```")

    if history:
        turns = [f"**{role}:** {text.strip()[:1200]}" for role, text in history[-6:] if text.strip()]
        if turns:
            parts.append("## Recent Conversation\n" + "\n\n".join(turns))

    parts.append(f"## User Question\n{question.strip()}")
    return "\n\n".join(parts)

