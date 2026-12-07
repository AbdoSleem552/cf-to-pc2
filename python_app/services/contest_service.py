"""Backend contest filesystem seeding and Problem DB export helpers."""

from __future__ import annotations

import json
from pathlib import Path

from ..cf_parser import DetectedContest, DetectedProblem
from ..dumper import ContestDumper, ProblemFlowState
from ..problem_db import ProblemDatabase, ProblemDBEntry


def ensure_problem_dir_seeded(
    contest: DetectedContest,
    prob: DetectedProblem,
    flow: ProblemFlowState,
    dumper: ContestDumper,
    output_root: Path,
) -> Path:
    """Create `<contest_dir>/<index>/` and seed `problem.json` and `statement.md` if absent."""
    prob_dir = flow.output_dir or (
        dumper.contest_output_dir(contest, output_root) / prob.index
    )
    prob_dir.mkdir(parents=True, exist_ok=True)
    flow.output_dir = prob_dir

    if not (prob_dir / "problem.json").is_file():
        (prob_dir / "problem.json").write_text(
            json.dumps(prob.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        if "problem.json" not in flow.saved_files:
            flow.saved_files.append("problem.json")
    if prob.statement_text and not (prob_dir / "statement.md").is_file():
        (prob_dir / "statement.md").write_text(prob.statement_text, encoding="utf-8")
        if "statement.md" not in flow.saved_files:
            flow.saved_files.append("statement.md")
    return prob_dir


def save_contest_problems_to_db(
    contest: DetectedContest,
    problem_flows: dict[str, ProblemFlowState],
    dumper: ContestDumper,
    output_root: Path,
    problem_db: ProblemDatabase,
    *,
    selected_indices: set[str],
    active_index: str | None = None,
    use_selected_only: bool = True,
) -> list[ProblemDBEntry]:
    """Persist selected or active contest problems into `ProblemDatabase`."""
    if use_selected_only and selected_indices:
        indices = [p.index for p in contest.problems if p.index in selected_indices]
    elif active_index:
        indices = [active_index]
    elif selected_indices:
        indices = [p.index for p in contest.problems if p.index in selected_indices]
    else:
        indices = [contest.problems[0].index] if contest.problems else []

    saved: list[ProblemDBEntry] = []
    for idx in indices:
        prob = next((p for p in contest.problems if p.index == idx), None)
        flow = problem_flows.get(idx)
        if prob is None or flow is None:
            continue
        prob_dir = ensure_problem_dir_seeded(contest, prob, flow, dumper, output_root)
        saved.append(
            problem_db.add_from_problem_dir(
                prob_dir,
                source_url=prob.url,
                title_override=prob.name,
            )
        )
    return saved


def format_problem_statement(problem: DetectedProblem) -> str:
    """Format problem statement markdown or fallback header if statement wasn't fetched."""
    if problem.statement_text:
        return problem.statement_text
    limits = problem.limits_summary() or "Limits not parsed"
    return (
        f"{problem.index}. {problem.name}\n"
        f"URL: {problem.url}\n"
        f"Limits: {limits}\n\n"
        "Statement has not been fetched yet or this problem uses a PDF statement."
    )


def format_problem_samples(problem: DetectedProblem) -> str:
    """Format sample inputs and outputs for display."""
    if not problem.samples:
        return "No sample tests detected for this problem."
    blocks: list[str] = []
    for idx, s in enumerate(problem.samples, start=1):
        if isinstance(s, tuple) and len(s) >= 2:
            s_idx, inp, out = idx, str(s[0]), str(s[1])
        else:
            s_idx = getattr(s, "index", idx)
            inp = str(getattr(s, "input_text", ""))
            out = str(getattr(s, "output_text", ""))
        blocks.append(
            f"=== Sample {s_idx} Input ===\n{inp.rstrip()}\n\n"
            f"=== Sample {s_idx} Output ===\n{out.rstrip()}\n"
        )
    return "\n".join(blocks)


def format_problem_scripts(prob_dir: Path | None) -> str:
    """Read generated Python generators, validators, checkers, and harnesses from disk."""
    if prob_dir is None or not prob_dir.is_dir():
        return "No problem directory created yet."
    chunks: list[str] = []
    for rel in (
        "generator.py",
        "custom_checker/generator.py",
        "custom_checker/checker.py",
        "interactive/generator.py",
        "interactive/validator.py",
        "communication/generator.py",
        "communication/harness.py",
        "output_only/extractor.py",
        "output_only/checker.py",
    ):
        p = prob_dir / rel
        if p.is_file():
            txt = p.read_text(encoding="utf-8", errors="replace").rstrip()
            chunks.append(f"=== {rel} ===\n{txt}")
    return (
        "\n\n".join(chunks)
        if chunks
        else "No generated scripts yet.\nRun 'Generate Tests (AI)' or a scripted setup step to inspect scripts here."
    )


def _append_disk_reports(info_lines: list[str], prob_dir: Path) -> None:
    pt_file = prob_dir / "problem_type.json"
    if pt_file.is_file():
        info_lines.extend(
            ["", "Detected Problem Type (problem_type.json):", pt_file.read_text(encoding="utf-8")]
        )

    sol_manifest = prob_dir / "solutions" / "manifest.json"
    if sol_manifest.is_file():
        try:
            m_data = json.loads(sol_manifest.read_text(encoding="utf-8"))
            c = m_data.get("counts") or {}
            info_lines.extend(
                [
                    "",
                    (
                        f"Dumped Solutions (AC:{c.get('AC', 0)} WA:{c.get('WA', 0)} "
                        f"TLE:{c.get('TLE', 0)} RE:{c.get('RE', 0)}):"
                    ),
                    *[
                        f"  {s.get('file')} ({s.get('language')}, passed={s.get('passed_test_count')})"
                        for s in (m_data.get("solutions") or [])
                    ],
                ]
            )
        except (OSError, json.JSONDecodeError):
            pass

    ac_summary = prob_dir / "ac_outputs" / "summary.json"
    if ac_summary.is_file():
        try:
            ac_data = json.loads(ac_summary.read_text(encoding="utf-8"))
            info_lines.extend(
                [
                    "",
                    (
                        f"PC^2 AC Runs ({ac_data.get('ac_count', 0)} solution(s), "
                        f"{ac_data.get('input_count', 0)} input(s)):"
                    ),
                    *[
                        f"  {s.get('solution')} [{s.get('language')}]: {s.get('verdict_line') or 'done'}"
                        for s in (ac_data.get("solutions") or [])
                    ],
                ]
            )
        except (OSError, json.JSONDecodeError):
            pass

    verify_report = prob_dir / "verification_report.json"
    if verify_report.is_file():
        try:
            vr = json.loads(verify_report.read_text(encoding="utf-8"))
            eps_val = vr.get("eps")
            eps_str = f", eps={eps_val:g}" if isinstance(eps_val, (int, float)) else ""
            info_lines.extend(
                [
                    "",
                    (
                        f"Verification Report (mode={vr.get('mode')}{eps_str}, "
                        f"matched={vr.get('matched_tests', 0)}/{vr.get('total_tests', 0)}, "
                        f"warnings={vr.get('warning_count', 0)}):"
                    ),
                    *[f"  [WARNING] {w.get('message')}" for w in (vr.get("warnings") or [])],
                ]
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass

    for bucket in ("WA", "TLE", "RE"):
        chk_summary = prob_dir / "check_outputs" / bucket / "summary.json"
        if not chk_summary.is_file():
            continue
        try:
            chk_data = json.loads(chk_summary.read_text(encoding="utf-8"))
            info_lines.extend(
                [
                    "",
                    (
                        f"PC^2 {bucket} Check ({chk_data.get('matched_count', 0)}/"
                        f"{chk_data.get('checked_count', 0)} matched, "
                        f"warnings={chk_data.get('warning_count', 0)}):"
                    ),
                    *[
                        f"  {s.get('solution')} [{s.get('actual_verdict')}]: {s.get('verdict_line') or 'done'}"
                        for s in (chk_data.get("solutions") or [])
                    ],
                    *[f"  {w.get('message')}" for w in (chk_data.get("warnings") or [])],
                ]
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass

    for title_lbl, fname in (
        ("Interactive AC Validator Test (expect 42)", "ac_summary.json"),
        ("Interactive Wrong Validator Test (expect non-42)", "wrong_summary.json"),
    ):
        int_sum = prob_dir / "interactive" / fname
        if not int_sum.is_file():
            continue
        try:
            idata = json.loads(int_sum.read_text(encoding="utf-8"))
            info_lines.extend(
                [
                    "",
                    (
                        f"{title_lbl} ({idata.get('matched_count', 0)}/"
                        f"{idata.get('checked_count', 0)} matched, "
                        f"warnings={idata.get('warning_count', 0)}):"
                    ),
                    *[
                        (
                            f"  {s.get('solution')} [{s.get('actual_verdict')}]: "
                            f"{s.get('verdict_line') or 'done'}"
                            + (
                                f" ({s.get('judge_message')})"
                                if s.get("judge_message")
                                else ""
                            )
                        )
                        for s in (idata.get("solutions") or [])
                    ],
                    *[f"  {w.get('message')}" for w in (idata.get("warnings") or [])],
                ]
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass


def format_problem_files_info(problem: DetectedProblem, flow: ProblemFlowState) -> str:
    """Build the readable Files & Info summary report from disk JSONs and flow state."""
    limits = problem.limits_summary() or "Limits not parsed"
    folder_str = str(flow.output_dir) if flow.output_dir else "(not set)"
    tags_str = ", ".join(problem.tags) if problem.tags else "-"
    saved_str = "\n  ".join(flow.saved_files) if flow.saved_files else "(none yet)"
    images_str = "\n  ".join(problem.image_urls) if problem.image_urls else "(none)"
    info_lines = [
        f"Problem    : {problem.index}. {problem.name}",
        f"URL        : {problem.url}",
        f"Limits     : {limits}",
        f"I/O        : {problem.input_output or '-'}",
        f"Rating     : {problem.rating if problem.rating is not None else '-'}",
        f"Tags       : {tags_str}",
        f"Status     : {flow.overall_status} ({flow.current_step_label})",
        f"Output Dir : {folder_str}",
        "",
        "Saved Files:",
        f"  {saved_str}",
        "",
        "Detected Image URLs:",
        f"  {images_str}",
    ]
    if flow.output_dir is not None:
        _append_disk_reports(info_lines, flow.output_dir)
    if flow.error:
        info_lines.extend(["", f"Error: {flow.error}"])
    return "\n".join(info_lines)
