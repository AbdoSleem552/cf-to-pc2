"""Backend contest filesystem seeding and Problem DB export helpers."""

from __future__ import annotations

import json
import shutil
import zlib
from pathlib import Path
from typing import Any

from ai_bridge import get_pdf_page_count, split_pdf_pages

from ..cf import (
    DetectedAttachment,
    DetectedContest,
    DetectedProblem,
    extract_standings_teams,
    load_cached_contest_standings,
    sanitize_filename,
)
from ..library import ProblemDatabase, ProblemDBEntry
from ..pipeline import (
    ContestDumper,
    ProblemFlowState,
    StepRecord,
)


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
    done_only: bool = False,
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

    if done_only:
        indices = [
            idx
            for idx in indices
            if (fl := problem_flows.get(idx)) is not None and fl.overall_status == "done"
        ]

    if not indices:
        return []

    saved: list[ProblemDBEntry] = []
    contest_dir = dumper.contest_output_dir(contest, output_root)
    standings_cached = load_cached_contest_standings(contest_dir)
    if standings_cached is not None:
        problem_db.save_contest_standings(
            contest.kind, contest.contest_id, standings_cached
        )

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


def save_contest_standings_to_db(
    contest: DetectedContest,
    standings_payload: dict[str, Any],
    problem_db: ProblemDatabase,
) -> Path:
    """Persist fetched contest standings snapshot into `ProblemDatabase`."""
    return problem_db.save_contest_standings(
        contest.kind, contest.contest_id, standings_payload
    )


def build_gym_overview_flow(
    contest: DetectedContest,
    problem_flows: dict[str, ProblemFlowState],
    standings_step: StepRecord,
    virtual_json_step: StepRecord | None = None,
    build_contest_step: StepRecord | None = None,
    *,
    standings_enabled: bool = True,
) -> ProblemFlowState:
    """Build contest-only DAG (`gym_source` -> `dump_standings` -> `virtual_json` + `completed_problems` -> `build_contest` -> `gym_ready`)."""
    st_record = standings_step.copy()
    if not standings_enabled and st_record.status == "pending":
        st_record.status = "skipped"
        st_record.detail = "Disabled in Preferences"

    vj_record = (
        virtual_json_step.copy()
        if virtual_json_step is not None
        else StepRecord(key="virtual_json", label="Virtual JSON (Wrong Times)")
    )
    if not standings_enabled and vj_record.status == "pending":
        vj_record.status = "skipped"
        vj_record.detail = "Disabled in Preferences"

    build_record = (
        build_contest_step.copy()
        if build_contest_step is not None
        else StepRecord(key="build_contest", label="Build Contest")
    )

    prob_count = len(contest.problems)
    source_step = StepRecord(
        key="gym_source",
        label=f"{contest.kind.title()} #{contest.contest_id}",
        status="done",
        detail=f"{prob_count} problem(s) detected",
    )

    done_probs = 0
    running_probs = 0
    failed_probs = 0
    for prob in contest.problems:
        pflow = problem_flows.get(prob.index)
        if pflow is None:
            continue
        status = pflow.overall_status or "pending"
        if status == "done":
            done_probs += 1
        elif status == "running":
            running_probs += 1
        elif status == "failed":
            failed_probs += 1

    if prob_count > 0 and done_probs == prob_count:
        probs_status = "done"
    elif running_probs > 0:
        probs_status = "running"
    elif failed_probs > 0:
        probs_status = "failed"
    else:
        probs_status = "pending"

    probs_parts = [f"{done_probs}/{prob_count} completed"]
    if running_probs > 0:
        probs_parts.append(f"{running_probs} running")
    if failed_probs > 0:
        probs_parts.append(f"{failed_probs} failed")

    problems_step = StepRecord(
        key="completed_problems",
        label=f"Completed Problems ({done_probs}/{prob_count})",
        status=probs_status,
        detail=", ".join(probs_parts),
    )

    any_running = (
        running_probs > 0
        or st_record.status == "running"
        or vj_record.status == "running"
        or build_record.status == "running"
    )
    any_failed = (
        failed_probs > 0
        or st_record.status == "failed"
        or vj_record.status == "failed"
        or build_record.status == "failed"
    )
    if build_record.status == "done" and (prob_count == 0 or done_probs == prob_count):
        ready_status = "done"
    elif any_running:
        ready_status = "running"
    elif any_failed:
        ready_status = "failed"
    else:
        ready_status = "pending"

    ready_step = StepRecord(
        key="gym_ready",
        label="Completed",
        status=ready_status,
        detail=f"{done_probs}/{prob_count} problems | build: {build_record.status}",
    )

    steps: list[StepRecord] = [
        source_step,
        st_record,
        vj_record,
        problems_step,
        build_record,
        ready_step,
    ]
    edges: list[dict[str, str]] = [
        {"source": "gym_source", "target": "dump_standings", "kind": "branch"},
        {"source": "dump_standings", "target": "virtual_json", "kind": "next"},
        {"source": "gym_source", "target": "completed_problems", "kind": "branch"},
        {"source": "virtual_json", "target": "build_contest", "kind": "next"},
        {"source": "completed_problems", "target": "build_contest", "kind": "next"},
        {"source": "build_contest", "target": "gym_ready", "kind": "next"},
    ]

    overall = (
        "running"
        if any_running
        else "done"
        if ready_status == "done"
        else "failed"
        if any_failed
        else "pending"
    )
    return ProblemFlowState(
        index="__overview__",
        overall_status=overall,
        current_step_label=contest.title or f"{contest.kind.title()} #{contest.contest_id}",
        steps=steps,
        edges=edges,
    )


def format_contest_overview_statement(contest: DetectedContest) -> str:
    """Format contest/gym summary markdown for the Workbench overview inspector."""
    lines = [
        f"# {contest.title or f'{contest.kind.title()} #{contest.contest_id}'}",
        f"Source: {contest.url}",
        f"Problems: {len(contest.problems)}",
        "",
        "## Problems in Contest",
    ]
    for prob in contest.problems:
        limits = prob.limits_summary() or "-"
        lines.append(f"- {prob.index}. {prob.name}  ({limits})")
    return "\n".join(lines)


def format_contest_standings_info(
    contest: DetectedContest,
    standings_payload: dict[str, Any] | None,
    contest_dir: Path | None = None,
) -> str:
    """Format dumped Codeforces standings / virtual_teams.json preview for Workbench."""
    header = [
        f"Contest     : {contest.title or contest.contest_id} ({contest.kind} #{contest.contest_id})",
        f"Contest Dir : {contest_dir}" if contest_dir else "Contest Dir : (not saved yet)",
    ]
    if not standings_payload:
        header.extend(
            [
                "",
                "Standings not dumped yet.",
                "Select 'Dump Standings' in the Gym Overview graph and click 'Run This Step Only' or 'Run Full Pipeline'.",
            ]
        )
        return "\n".join(header)

    teams = extract_standings_teams(standings_payload)
    src = standings_payload.get("source") or "cache"
    prob_idx = ", ".join(standings_payload.get("problem_indices") or []) or "-"
    sub_teams = sum(1 for t in teams if isinstance(t, dict) and isinstance(t.get("subs"), list))
    total_subs = sum(
        len(t["subs"])
        for t in teams
        if isinstance(t, dict) and isinstance(t.get("subs"), list)
    )
    lines = [
        *header,
        f"Source      : {src}",
        f"Problems    : {prob_idx}",
        f"Teams Saved : {len(teams)} (excluded Practice upsolves)",
        f"Timelines   : {sub_teams} team(s), {total_subs} wrong/AC submission timestamp(s)",
        f"Fetched At  : {standings_payload.get('fetched_at') or '-'}",
        "",
        "Preview (first 20 teams in virtual.json):",
    ]
    for idx, team in enumerate(teams[:20], start=1):
        if isinstance(team.get("subs"), list):
            subs_list = team["subs"]
            sub_parts = [
                f"{s.get('problem')}:{s.get('verdict')}@{s.get('time', 0)}m"
                for s in subs_list[:10]
            ]
            if len(subs_list) > 10:
                sub_parts.append(f"+{len(subs_list) - 10} more")
            summary_str = ", ".join(sub_parts)
        else:
            solves = team.get("solves") or {}
            solved_parts = [
                f"{k}:{'+' if v.get('accepted') else '-'}{v.get('wrong', 0) if not v.get('accepted') else ''}({v.get('time', 0)}m)"
                for k, v in solves.items()
            ]
            summary_str = ", ".join(solved_parts)
        lines.append(f"  {idx:>2}. {team.get('team', 'Virtual')}  ->  {summary_str}")
    if len(teams) > 20:
        lines.append(f"  ... and {len(teams) - 20} more team(s)")
    return "\n".join(lines)


def stage_local_pdf_contest_dir(
    pdf_paths: list[Path],
    output_root: Path,
    *,
    contest_title_hint: str = "",
) -> tuple[int, Path, list[Path]]:
    """Copy uploaded PDF(s) into `<output_root>/<contest_id>/attachments/` and return staged paths."""
    clean_pdfs = [Path(p) for p in pdf_paths if Path(p).is_file()]
    if not clean_pdfs:
        raise FileNotFoundError("Select at least one existing PDF file to import.")

    sig_parts = [contest_title_hint.strip().lower()]
    for p in clean_pdfs:
        try:
            sz = p.stat().st_size
        except OSError:
            sz = 0
        sig_parts.append(f"{p.name.lower()}:{sz}")
    crc = zlib.crc32("|".join(sig_parts).encode("utf-8"))
    contest_id = 900000 + (crc % 99999)

    contest_dir = output_root / str(contest_id)
    att_dir = contest_dir / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)

    staged: list[Path] = []
    used_names: set[str] = set()
    for src in clean_pdfs:
        safe_name = sanitize_filename(src.name, fallback="statement.pdf")
        if not safe_name.lower().endswith(".pdf"):
            safe_name += ".pdf"
        stem = Path(safe_name).stem
        candidate = safe_name
        suffix_num = 2
        while candidate.lower() in used_names:
            candidate = f"{stem}_{suffix_num}.pdf"
            suffix_num += 1
        used_names.add(candidate.lower())

        dest = att_dir / candidate
        try:
            same_file = dest.is_file() and src.resolve() == dest.resolve()
        except OSError:
            same_file = False
        if not same_file:
            shutil.copy2(src, dest)
        staged.append(dest)

    return contest_id, contest_dir, staged


def build_local_pdf_contest(
    contest_id: int,
    contest_dir: Path,
    staged_pdfs: list[Path],
    parsed_result: dict[str, Any],
) -> DetectedContest:
    """Split contest PDF(s) into per-problem PDFs and seed minimal problem metadata for Workbench."""
    contest_title = (
        str(parsed_result.get("contest_title") or "").strip()
        or (staged_pdfs[0].stem if staged_pdfs else f"PDF Contest #{contest_id}")
    )
    raw_problems = [
        item
        for item in (parsed_result.get("problems") or [])
        if isinstance(item, dict) and str(item.get("index") or "").strip()
    ]
    if not raw_problems:
        raise ValueError("No problems were extracted from the uploaded PDF(s).")

    by_name = {p.name.lower(): p for p in staged_pdfs}
    by_stem = {p.stem.lower(): p for p in staged_pdfs}
    page_counts = {p: get_pdf_page_count(p) for p in staged_pdfs}

    def _resolve_source_pdf(raw_src: str, pos_i: int) -> Path | None:
        if raw_src:
            matched = by_name.get(raw_src.lower()) or by_stem.get(
                Path(raw_src).stem.lower()
            )
            if matched is not None:
                return matched
        if len(staged_pdfs) == 1:
            return staged_pdfs[0]
        if len(staged_pdfs) == len(raw_problems):
            return staged_pdfs[pos_i]
        return staged_pdfs[0] if staged_pdfs else None

    resolved_items: list[tuple[dict[str, Any], Path | None, int | None, int | None]] = []
    for pos_i, item in enumerate(raw_problems):
        src_pdf = _resolve_source_pdf(str(item.get("source_pdf") or "").strip(), pos_i)
        s_pg = item.get("start_page")
        e_pg = item.get("end_page")
        s_int = int(s_pg) if isinstance(s_pg, int) and s_pg >= 1 else None
        e_int = int(e_pg) if isinstance(e_pg, int) and e_pg >= 1 else None
        resolved_items.append((item, src_pdf, s_int, e_int))

    # Fill missing end_page cleanly from the next problem sharing the same source PDF
    for i, (item, src_pdf, s_int, e_int) in enumerate(resolved_items):
        if src_pdf is None:
            continue
        tot_pg = page_counts.get(src_pdf, 1)
        if s_int is not None and e_int is None:
            next_start: int | None = None
            for _, next_pdf, next_s, _ in resolved_items[i + 1 :]:
                if next_pdf == src_pdf and next_s is not None:
                    next_start = next_s
                    break
            e_int = max(s_int, (next_start - 1) if next_start and next_start > s_int else tot_pg)
            resolved_items[i] = (item, src_pdf, s_int, e_int)

    detected_problems: list[DetectedProblem] = []
    for item, src_pdf, s_int, e_int in resolved_items:
        idx = str(item.get("index") or "").strip()
        name = str(item.get("name") or f"Problem {idx}").strip()
        safe_idx = sanitize_filename(idx, fallback="problem")

        prob = DetectedProblem(
            index=idx,
            name=name,
            url=f"local-pdf://{contest_id}/{idx}",
        )
        detected_problems.append(prob)

        prob_dir = contest_dir / safe_idx
        prob_dir.mkdir(parents=True, exist_ok=True)
        (prob_dir / "problem.json").write_text(
            json.dumps(prob.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        split_rel = ""
        if src_pdf is not None and src_pdf.is_file():
            dest_pdf = prob_dir / "attachments" / f"{safe_idx}.pdf"
            split_pdf_pages(src_pdf, dest_pdf, start_page=s_int, end_page=e_int)
            split_rel = f"attachments/{dest_pdf.name}"

        pt_payload: dict[str, Any] = {
            "problem_index": idx,
            "problem_name": name,
            "problem_type": "pdf_only",
            "is_interactive": False,
            "extracted_from_pdf": False,
            "source_pdf": src_pdf.name if src_pdf is not None else "",
            "start_page": s_int,
            "end_page": e_int,
            "split_pdf": split_rel,
        }
        (prob_dir / "problem_type.json").write_text(
            json.dumps(pt_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    attachments = [
        DetectedAttachment(title=p.name, url=p.as_uri()) for p in staged_pdfs
    ]
    contest = DetectedContest(
        contest_id=contest_id,
        kind="local_pdf",
        title=contest_title,
        url=f"local-pdf://{contest_id}",
        base_path=f"/local_pdf/{contest_id}",
        problems=detected_problems,
        attachments=attachments,
        source="pdf_ai",
    )
    (contest_dir / "contest.json").write_text(
        json.dumps(contest.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return contest
