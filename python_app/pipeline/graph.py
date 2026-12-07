from __future__ import annotations

import asyncio
import itertools
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..cf_parser import (
    DetectedContest,
    DetectedProblem,
    ParsedTarget,
    sanitize_filename,
)
from ..server import CodeforcesBridgeServer
from .cache import (
    is_cached_step_valid,
    load_problem_step_cache,
    save_problem_step_cache,
)
from .models import (
    ChatEntry,
    DumpOptions,
    GraphTransition,
    PipelineEdge,
    PipelineStep,
    ProblemContext,
    ProblemFlowState,
    SkipStep,
    StepRecord,
    resolve_active_branch,
)

STEP_BRANCH_MAP: dict[str, str] = {
    "pdf_extract": "pdf_only",
    "generate_tests": "standard",
    "run_ac_pc2": "standard",
    "verify_outputs": "standard",
    "check_wa": "standard",
    "check_tle": "standard",
    "check_re": "standard",
    "checker_setup": "custom_checker",
    "checker_test_ac": "custom_checker",
    "checker_test_wrong": "custom_checker",
    "interactive_setup": "interactive",
    "interactive_test_ac": "interactive",
    "interactive_test_wrong": "interactive",
    "comm_setup": "communication",
    "comm_test_ac": "communication",
    "comm_test_wrong": "communication",
    "output_only_setup": "output_only",
    "output_only_test_ac": "output_only",
    "output_only_test_wrong": "output_only",
}


def is_step_valid_for_branch(
    step_key: str,
    active_branch: str,
    steps: list[PipelineStep] | None = None,
) -> tuple[bool, str]:
    """Return `(True, '')` if `step_key` can execute on `active_branch`, else `(False, reason)`."""
    clean_key = "generate_tests" if step_key == "update_generator" else step_key
    req_branch = ""
    lbl = clean_key
    if steps is not None:
        matched = next((s for s in steps if s.key == clean_key), None)
        if matched is not None:
            req_branch = matched.branch
            lbl = matched.label
    if not req_branch:
        req_branch = STEP_BRANCH_MAP.get(clean_key, "")
    if req_branch and req_branch != active_branch:
        return (
            False,
            f"Step '{lbl}' belongs to '{req_branch}' problems (current problem is '{active_branch}').",
        )
    return True, ""


def build_pipeline_edges(steps: list[PipelineStep]) -> list[PipelineEdge]:
    """Build directed forward/branch edges and feedback cycle edges for a step list."""
    edges: list[PipelineEdge] = []
    present = {s.key for s in steps}
    branch_names: list[str] = []
    for s in steps:
        if s.branch and s.branch not in branch_names:
            branch_names.append(s.branch)
    has_branches = len(branch_names) >= 2

    if not has_branches:
        for src, dst in itertools.pairwise(steps):
            edges.append(PipelineEdge(source=src.key, target=dst.key, kind="next"))
    else:
        trunk: list[PipelineStep] = []
        lanes: dict[str, list[PipelineStep]] = {name: [] for name in branch_names}
        tail: list[PipelineStep] = []
        seen_branch = False
        for s in steps:
            if s.branch:
                lanes[s.branch].append(s)
                seen_branch = True
            elif not seen_branch:
                trunk.append(s)
            else:
                tail.append(s)

        for src, dst in itertools.pairwise(trunk):
            edges.append(PipelineEdge(source=src.key, target=dst.key, kind="next"))
        for lane_name in branch_names:
            lane = lanes[lane_name]
            if not lane:
                continue
            if trunk:
                edges.append(
                    PipelineEdge(
                        source=trunk[-1].key,
                        target=lane[0].key,
                        kind="branch",
                        label=lane_name,
                    )
                )
            for src, dst in itertools.pairwise(lane):
                edges.append(PipelineEdge(source=src.key, target=dst.key, kind="next"))
            if tail:
                edges.append(
                    PipelineEdge(source=lane[-1].key, target=tail[0].key, kind="next")
                )
        for src, dst in itertools.pairwise(tail):
            edges.append(PipelineEdge(source=src.key, target=dst.key, kind="next"))

    default_cycles = {
        "check_wa": ("generate_tests", "WA passed"),
        "check_tle": ("generate_tests", "TLE passed"),
        "check_re": ("generate_tests", "RE passed"),
        "checker_test_ac": ("checker_setup", "AC failed"),
        "checker_test_wrong": ("checker_setup", "Wrong passed"),
        "interactive_test_ac": ("interactive_setup", "AC failed"),
        "interactive_test_wrong": ("interactive_setup", "Wrong passed"),
        "comm_test_ac": ("comm_setup", "AC failed"),
        "comm_test_wrong": ("comm_setup", "Wrong passed"),
        "output_only_test_ac": ("output_only_setup", "AC failed"),
        "output_only_test_wrong": ("output_only_setup", "Wrong passed"),
    }
    for step in steps:
        if step.cycle_targets:
            for target_key in step.cycle_targets:
                if target_key in present:
                    edges.append(
                        PipelineEdge(
                            source=step.key,
                            target=target_key,
                            kind="cycle",
                            label=default_cycles.get(step.key, (target_key, "retry"))[1],
                        )
                    )
        elif step.key in default_cycles:
            target_key, lbl = default_cycles[step.key]
            if target_key in present:
                edges.append(
                    PipelineEdge(
                        source=step.key,
                        target=target_key,
                        kind="cycle",
                        label=lbl,
                    )
                )
    return edges


def reset_downstream_for_cycle(
    prob_dir: Path,
    steps: list[PipelineStep],
    flow: ProblemFlowState,
    target_idx: int,
) -> None:
    """Reset test-dependent nodes from `target_idx` onward and drop stale summaries."""
    stale_files = [
        prob_dir / "ac_outputs" / "summary.json",
        prob_dir / "verification_report.json",
        prob_dir / "check_outputs" / "WA" / "summary.json",
        prob_dir / "check_outputs" / "TLE" / "summary.json",
        prob_dir / "check_outputs" / "RE" / "summary.json",
        prob_dir / "interactive" / "ac_summary.json",
        prob_dir / "interactive" / "wrong_summary.json",
        prob_dir / "custom_checker" / "ac_summary.json",
        prob_dir / "custom_checker" / "wrong_summary.json",
        prob_dir / "communication" / "ac_summary.json",
        prob_dir / "communication" / "wrong_summary.json",
        prob_dir / "output_only" / "ac_summary.json",
        prob_dir / "output_only" / "wrong_summary.json",
    ]
    for stale in stale_files:
        stale.unlink(missing_ok=True)

    active_branch = resolve_active_branch(prob_dir)
    for idx in range(target_idx, len(steps)):
        rec = flow.steps[idx]
        step_def = steps[idx]
        if rec.key == "dump_solutions" and rec.status == "done":
            continue
        if step_def.branch and step_def.branch != active_branch:
            continue
        rec.status = "pending"
        rec.detail = ""


def cached_check_cycle_feedback(
    prob_dir: Path, step_key: str
) -> GraphTransition | None:
    """Return a GraphTransition if a cached check/validator summary needs generator/judge repair."""
    scripted_specs: dict[str, tuple[str, str, bool, str]] = {
        "interactive_test_ac": ("interactive", "interactive_setup", True, "Interactive"),
        "interactive_test_wrong": ("interactive", "interactive_setup", False, "Interactive"),
        "checker_test_ac": ("custom_checker", "checker_setup", True, "Custom Checker"),
        "checker_test_wrong": ("custom_checker", "checker_setup", False, "Custom Checker"),
        "comm_test_ac": ("communication", "comm_setup", True, "Communication"),
        "comm_test_wrong": ("communication", "comm_setup", False, "Communication"),
        "output_only_test_ac": ("output_only", "output_only_setup", True, "Output-Only"),
        "output_only_test_wrong": ("output_only", "output_only_setup", False, "Output-Only"),
    }
    if step_key in scripted_specs:
        subdir, setup_key, expect_ac, lbl = scripted_specs[step_key]
        sum_name = "ac_summary.json" if expect_ac else "wrong_summary.json"
        sum_file = prob_dir / subdir / sum_name
        if not sum_file.is_file():
            return None
        try:
            data = json.loads(sum_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if expect_ac:
            failed = [
                item for item in (data.get("solutions") or []) if not item.get("matched")
            ]
            if not failed:
                return None
            names = ", ".join(str(x.get("solution") or "") for x in failed)
            return GraphTransition(
                detail=f"{data.get('matched_count', 0)}/{data.get('checked_count', 0)} AC passed",
                jump_to=setup_key,
                reason=f"{lbl} AC failed cached judge: {names}",
                feedback={"mode": "ac_failed", "solutions": failed},
            )
        escaping = [
            item
            for item in (data.get("solutions") or [])
            if item.get("status") == "unexpected_ac"
        ]
        if not escaping:
            return None
        names = ", ".join(str(x.get("solution") or "") for x in escaping)
        return GraphTransition(
            detail=f"{data.get('matched_count', 0)}/{data.get('checked_count', 0)} Wrong rejected",
            jump_to=setup_key,
            reason=f"Wrong solution(s) passed cached {lbl} judge (42): {names}",
            feedback={"mode": "wrong_passed", "solutions": escaping},
        )

    bucket_map = {"check_wa": "WA", "check_tle": "TLE", "check_re": "RE"}
    bucket = bucket_map.get(step_key)
    if bucket is None:
        return None
    summary_file = prob_dir / "check_outputs" / bucket / "summary.json"
    if not summary_file.is_file():
        return None
    try:
        data = json.loads(summary_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    escaping = [
        {
            "bucket": bucket,
            "solution": str(item.get("solution") or ""),
            "rel_path": f"solutions/{bucket}/{item.get('solution') or ''}",
            "verdict_line": str(item.get("verdict_line") or ""),
            "actual_verdict": str(item.get("actual_verdict") or "AC"),
        }
        for item in (data.get("solutions") or [])
        if item.get("status") == "unexpected_ac"
    ]
    if not escaping:
        return None
    names = ", ".join(e["solution"] for e in escaping)
    matched = int(data.get("matched_count", 0))
    total = int(data.get("checked_count", 0))
    warn_cnt = int(data.get("warning_count", 0))
    detail = f"{matched}/{total} {bucket} matched, {warn_cnt} warning(s) ({len(escaping)} got AC!)"
    return GraphTransition(
        detail=detail,
        jump_to="generate_tests",
        reason=f"{bucket} passed cached tests: {names}",
        feedback={"bucket": bucket, "escaping": escaping},
    )


def build_initial_problem_flows(
    contest: DetectedContest,
    contest_dir: Path,
    steps: list[PipelineStep],
    *,
    selected_indices: set[str] | None = None,
    options: DumpOptions,
) -> dict[str, ProblemFlowState]:
    """Initialize UI/execution flow state per problem, hydrating valid disk cache entries."""
    graph_edges = [e.to_dict() for e in build_pipeline_edges(steps)]
    flows: dict[str, ProblemFlowState] = {}
    for prob in contest.problems:
        is_selected = selected_indices is None or prob.index in selected_indices
        prob_dir = contest_dir / sanitize_filename(prob.index, fallback="problem")
        cache_data = load_problem_step_cache(prob_dir, prob) if options.use_cache else {}
        cached_steps = dict(cache_data.get("steps") or {})

        step_records: list[StepRecord] = []
        for step in steps:
            c_info = cached_steps.get(step.key)
            if (
                is_selected
                and isinstance(c_info, dict)
                and is_cached_step_valid(
                    step.key,
                    str(c_info.get("status") or ""),
                    prob_dir,
                    prob,
                    options,
                )
            ):
                step_records.append(
                    StepRecord(
                        key=step.key,
                        label=step.label,
                        status=str(c_info["status"]),
                        detail=str(c_info.get("detail") or "Cached"),
                        duration_ms=c_info.get("duration_ms"),
                        visits=int(c_info.get("visits") or 1),
                    )
                )
            else:
                step_records.append(
                    StepRecord(
                        key=step.key,
                        label=step.label,
                        status="pending" if is_selected else "skipped",
                    )
                )

        all_cached = bool(step_records) and all(
            r.status in {"done", "skipped"} for r in step_records
        )
        if not is_selected:
            overall = "skipped"
            current_lbl = "Skipped"
        elif all_cached and any(r.status == "done" for r in step_records):
            overall = "done"
            current_lbl = "Cached"
        else:
            overall = "queued"
            current_lbl = "Queued"

        raw_chat = cache_data.get("chat_log") or []
        chat_entries = [
            ChatEntry(
                timestamp=str(c.get("timestamp") or ""),
                role=str(c.get("role") or "step"),
                step_label=str(c.get("step_label") or ""),
                text=str(c.get("text") or ""),
                details=str(c.get("details") or ""),
            )
            for c in raw_chat
            if isinstance(c, dict)
        ]

        flows[prob.index] = ProblemFlowState(
            index=prob.index,
            overall_status=overall,
            current_step_label=current_lbl,
            steps=step_records,
            edges=graph_edges,
            output_dir=prob_dir,
            saved_files=[str(f) for f in (cache_data.get("saved_files") or [])],
            chat_log=chat_entries,
            cycle_count=int(cache_data.get("cycle_count") or 0),
            cycle_history=[
                dict(item)
                for item in (cache_data.get("cycle_history") or [])
                if isinstance(item, dict)
            ],
        )
    return flows


async def execute_problem_steps(
    server: CodeforcesBridgeServer,
    contest: DetectedContest,
    prob: DetectedProblem,
    flow: ProblemFlowState,
    steps: list[PipelineStep],
    *,
    contest_dir: Path,
    options: DumpOptions | None = None,
    use_cache: bool = True,
    force_from_key: str | None = None,
    stop_on_error: bool = False,
    on_progress: Callable[[str], None] | None = None,
    on_problem_update: Callable[[str, ProblemFlowState], None] | None = None,
) -> ProblemFlowState:
    """Execute a problem's branched workflow graph, following repair cycle edges up to `max_repair_cycles`."""
    opts = options or DumpOptions(use_cache=use_cache)
    assert flow.output_dir is not None
    rec_by_key = {r.key: r for r in flow.steps}
    cached_steps: dict[str, Any] = {}
    if opts.use_cache:
        cached_steps = dict(
            load_problem_step_cache(flow.output_dir, prob).get("steps") or {}
        )

    reconciled: list[StepRecord] = []
    for s in steps:
        existing_rec = rec_by_key.get(s.key)
        if existing_rec is not None and (
            existing_rec.status != "pending" or s.key not in cached_steps
        ):
            reconciled.append(existing_rec)
            continue
        c_info = cached_steps.get(s.key) if opts.use_cache else None
        if isinstance(c_info, dict) and is_cached_step_valid(
            s.key,
            str(c_info.get("status") or ""),
            flow.output_dir,
            prob,
            opts,
        ):
            reconciled.append(
                StepRecord(
                    key=s.key,
                    label=s.label,
                    status=str(c_info["status"]),
                    detail=str(c_info.get("detail") or "Cached"),
                    duration_ms=c_info.get("duration_ms"),
                    visits=int(c_info.get("visits") or 1),
                )
            )
        else:
            reconciled.append(existing_rec or StepRecord(key=s.key, label=s.label))

    flow.steps = reconciled
    flow.edges = [e.to_dict() for e in build_pipeline_edges(steps)]
    flow.overall_status = "running"
    flow.error = None
    flow.active_edge = None

    target = ParsedTarget(
        kind=contest.kind,
        contest_id=contest.contest_id,
        group_id=contest.group_id,
        explicit_kind=True,
    )

    def emit_prob() -> None:
        if on_problem_update:
            on_problem_update(prob.index, flow.copy())

    def emit_prog(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    ctx = ProblemContext(
        contest=contest,
        problem=prob,
        target=target,
        contest_dir=contest_dir,
        problem_dir=flow.output_dir,
        server=server,
        options=opts,
        flow=flow,
        on_update=emit_prob,
        cycle_count=0,
        max_cycles=max(0, int(opts.max_repair_cycles)),
    )

    key_to_idx = {s.key: i for i, s in enumerate(steps)}
    step_idx = 0
    if force_from_key and force_from_key in key_to_idx:
        cur_branch = resolve_active_branch(flow.output_dir)
        ok_branch, reason = is_step_valid_for_branch(force_from_key, cur_branch, steps)
        if not ok_branch:
            raise ValueError(reason)
        step_idx = key_to_idx[force_from_key]

    cycles_this_run = 0
    aborted = False

    def _apply_cycle_jump(
        src_step: PipelineStep,
        src_rec: StepRecord,
        transition: GraphTransition,
        target_idx: int,
    ) -> int:
        nonlocal cycles_this_run, force_from_key
        target_key = transition.jump_to
        assert target_key is not None
        assert flow.output_dir is not None
        cycles_this_run += 1
        flow.cycle_count += 1
        ctx.cycle_count = cycles_this_run
        ctx.pending_cycle_feedback = transition.feedback
        flow.active_edge = (src_step.key, target_key)
        src_rec.status = "done"
        flow.cycle_history.append(
            {
                "cycle": flow.cycle_count,
                "from": src_step.key,
                "to": target_key,
                "reason": transition.reason or transition.detail,
            }
        )
        ctx.emit_chat(
            "retry",
            f"Cycle #{flow.cycle_count}/{ctx.max_cycles}: "
            f"{src_step.label} -> {steps[target_idx].label} "
            f"({transition.reason or transition.detail})",
            step_label=src_step.label,
            force_emit=True,
        )
        reset_downstream_for_cycle(flow.output_dir, steps, flow, target_idx)
        force_from_key = None
        save_problem_step_cache(contest.contest_id, flow.output_dir, flow)
        emit_prob()
        return target_idx

    while step_idx < len(steps):
        step = steps[step_idx]
        record = flow.steps[step_idx]

        active_branch = resolve_active_branch(flow.output_dir)
        if step.branch and step.branch != active_branch:
            record.status = "skipped"
            record.detail = f"Inactive branch ({active_branch} path)"
            ctx.emit_chat(
                "step",
                f"Branch skipped ({active_branch} path): {step.label}",
                step_label=step.label,
                force_emit=True,
            )
            save_problem_step_cache(contest.contest_id, flow.output_dir, flow)
            emit_prob()
            step_idx += 1
            continue

        def _next_active_key(cur: int, branch_name: str = active_branch) -> str | None:
            for cand in steps[cur + 1 :]:
                if not cand.branch or cand.branch == branch_name:
                    return cand.key
            return None

        bypass_cache = force_from_key is not None and step_idx >= key_to_idx.get(
            force_from_key, len(steps)
        )
        already_dumped_in_cycle = (
            cycles_this_run > 0
            and step.key == "dump_solutions"
            and record.status == "done"
        )
        if already_dumped_in_cycle or (
            not bypass_cache
            and opts.use_cache
            and is_cached_step_valid(
                step.key, record.status, flow.output_dir, prob, opts
            )
        ):
            cached_transition = (
                cached_check_cycle_feedback(flow.output_dir, step.key)
                if (
                    not already_dumped_in_cycle
                    and cycles_this_run == 0
                    and cycles_this_run < ctx.max_cycles
                )
                else None
            )
            if (
                cached_transition is not None
                and cached_transition.jump_to is not None
                and cached_transition.jump_to in key_to_idx
                and key_to_idx[cached_transition.jump_to] < step_idx
            ):
                step_idx = _apply_cycle_jump(
                    step,
                    record,
                    cached_transition,
                    key_to_idx[cached_transition.jump_to],
                )
                continue

            flow.current_step_label = f"Cached: {step.label}"
            ctx.emit_chat(
                "step",
                f"Cached ({record.status}): {record.detail or step.label}",
                step_label=step.label,
                force_emit=True,
            )
            nxt_key = _next_active_key(step_idx)
            flow.active_edge = (step.key, nxt_key) if nxt_key else None
            emit_prob()
            step_idx += 1
            continue

        record.status = "running"
        record.visits += 1
        flow.current_step_label = step.label
        flow.active_edge = None
        emit_prog(f"[{prob.index}] {step.label}...")
        visit_tag = f" (visit #{record.visits})" if record.visits > 1 else ""
        ctx.emit_chat(
            "step",
            f"Started: {step.label}{visit_tag}",
            step_label=step.label,
            force_emit=True,
        )
        emit_prob()

        t0 = time.perf_counter()
        try:
            outcome = await step.handler(ctx)
            record.duration_ms = int((time.perf_counter() - t0) * 1000)

            if isinstance(outcome, GraphTransition):
                record.detail = outcome.detail
                jump_target = outcome.jump_to
                if (
                    jump_target
                    and jump_target in key_to_idx
                    and key_to_idx[jump_target] < step_idx
                ):
                    target_idx = key_to_idx[jump_target]
                    if cycles_this_run < ctx.max_cycles:
                        step_idx = _apply_cycle_jump(
                            step, record, outcome, target_idx
                        )
                        continue

                    record.status = "done"
                    ctx.emit_chat(
                        "retry",
                        f"Max repair cycles ({ctx.max_cycles}) reached after {step.label}; continuing pipeline.",
                        step_label=step.label,
                        force_emit=True,
                    )
                else:
                    record.status = "done"
            else:
                record.status = "done"
                record.detail = outcome

            ctx.emit_chat(
                "step",
                f"Done ({record.duration_ms} ms): {record.detail}",
                step_label=step.label,
                force_emit=True,
            )
            save_problem_step_cache(contest.contest_id, flow.output_dir, flow)
        except SkipStep as skip_exc:
            record.duration_ms = int((time.perf_counter() - t0) * 1000)
            record.status = "skipped"
            record.detail = str(skip_exc)
            ctx.emit_chat(
                "step",
                f"Skipped: {skip_exc}",
                step_label=step.label,
                force_emit=True,
            )
            save_problem_step_cache(contest.contest_id, flow.output_dir, flow)
        except asyncio.CancelledError:
            record.duration_ms = int((time.perf_counter() - t0) * 1000)
            record.status = "failed"
            record.detail = "Stopped by user"
            flow.overall_status = "failed"
            flow.error = "Stopped by user"
            flow.current_step_label = f"Stopped at {step.label}"
            ctx.emit_chat(
                "error",
                f"Stopped by user during {step.label}",
                step_label=step.label,
                force_emit=True,
            )
            save_problem_step_cache(contest.contest_id, flow.output_dir, flow)
            emit_prob()
            raise
        except Exception as exc:
            record.duration_ms = int((time.perf_counter() - t0) * 1000)
            record.status = "failed"
            record.detail = str(exc)
            flow.overall_status = "failed"
            flow.error = str(exc)
            flow.current_step_label = f"Failed at {step.label}"
            ctx.emit_chat(
                "error",
                f"Failed: {exc}",
                step_label=step.label,
                force_emit=True,
            )
            aborted = True
            for rest_idx in range(step_idx + 1, len(steps)):
                flow.steps[rest_idx].status = "skipped"
                flow.steps[rest_idx].detail = "Skipped due to previous step failure"
            emit_prob()
            if stop_on_error:
                raise
            break

        post_branch = resolve_active_branch(flow.output_dir)
        nxt_key = _next_active_key(step_idx, post_branch)
        flow.active_edge = (step.key, nxt_key) if nxt_key else None
        emit_prob()
        step_idx += 1

    if not aborted:
        flow.overall_status = "done"
        flow.active_edge = None
        flow.current_step_label = (
            f"Completed ({flow.cycle_count} cycle(s))"
            if flow.cycle_count
            else "Completed"
        )
        emit_prob()
    return flow
