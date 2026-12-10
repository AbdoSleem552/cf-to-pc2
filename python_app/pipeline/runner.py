"""Contest/gym detector and branched workflow pipeline backed by `python_app.pipeline`."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..bridge import CodeforcesBridgeServer
from ..cf import (
    DetectedContest,
    DetectedProblem,
    ParsedTarget,
    fetch_and_save_contest_standings,
    fetch_and_save_contest_standings_details,
    is_cloudflare_or_login_wall,
    parse_contest_input,
    parse_contest_list_page,
    parse_problems_statements_html,
    sanitize_filename,
)
from ..core.errors import BridgeError
from .cache import (
    clear_contest_step_cache,
    is_cached_step_valid,
    load_problem_step_cache,
    save_problem_step_cache,
)
from .default_steps import (
    DEFAULT_STEPS,
    HTML_WRAPPER_TEMPLATE,
    filename_from_response,
    is_cf_host_url,
    merge_statement,
)
from .graph import (
    build_initial_problem_flows,
    build_pipeline_edges,
    cached_check_cycle_feedback,
    execute_problem_steps,
    reset_downstream_for_cycle,
)
from .models import (
    STEP_CACHE_FILENAME,
    ChatEntry,
    DumpOptions,
    GraphTransition,
    PipelineEdge,
    PipelineStep,
    ProblemContext,
    ProblemFlowState,
    SkipStep,
    StepRecord,
    is_interactive_problem_dir,
    is_pdf_only_problem_dir,
    resolve_active_branch,
)

__all__ = [
    "DEFAULT_STEPS",
    "HTML_WRAPPER_TEMPLATE",
    "STEP_CACHE_FILENAME",
    "ChatEntry",
    "ContestDumper",
    "DumpOptions",
    "GraphTransition",
    "PipelineEdge",
    "PipelineStep",
    "ProblemContext",
    "ProblemFlowState",
    "SkipStep",
    "StepRecord",
    "_is_cached_step_valid",
    "clear_contest_step_cache",
    "is_interactive_problem_dir",
    "is_pdf_only_problem_dir",
    "load_problem_step_cache",
    "resolve_active_branch",
    "save_problem_step_cache",
]

_is_cached_step_valid = is_cached_step_valid


class ContestDumper:
    """Detects contests/gyms and dumps each problem sequentially through an ordered flow."""

    def __init__(
        self,
        server: CodeforcesBridgeServer,
        extra_steps: list[PipelineStep] | None = None,
    ) -> None:
        self.server = server
        self.extra_steps: list[PipelineStep] = list(extra_steps or [])

    def get_pipeline_steps(
        self,
        extra_steps: list[PipelineStep] | None = None,
        *,
        contest_kind: str = "contest",
    ) -> list[PipelineStep]:
        extra = list(extra_steps or [])
        if contest_kind == "local_pdf" and extra and extra[0].key == "pdf_extract":
            return [*self.extra_steps, *extra]
        return [*DEFAULT_STEPS, *self.extra_steps, *extra]

    @staticmethod
    def get_pipeline_edges(steps: list[PipelineStep]) -> list[PipelineEdge]:
        """Build directed forward/branch edges and feedback cycle edges for a step list."""
        return build_pipeline_edges(steps)

    def build_initial_flows(
        self,
        contest: DetectedContest,
        output_dir: Path,
        *,
        selected_indices: set[str] | None = None,
        extra_steps: list[PipelineStep] | None = None,
        options: DumpOptions | None = None,
        use_cache: bool = True,
    ) -> dict[str, ProblemFlowState]:
        opts = options or DumpOptions(use_cache=use_cache)
        contest_dir = self.contest_output_dir(contest, output_dir)
        steps = self.get_pipeline_steps(extra_steps, contest_kind=contest.kind)
        return build_initial_problem_flows(
            contest,
            contest_dir,
            steps,
            selected_indices=selected_indices,
            options=opts,
        )

    @staticmethod
    def contest_output_dir(contest: DetectedContest, output_dir: Path) -> Path:
        return output_dir / sanitize_filename(
            str(contest.contest_id), fallback=f"{contest.kind}_{contest.contest_id}"
        )

    async def dump_standings(
        self,
        contest: DetectedContest,
        output_dir: Path,
        *,
        include_subs: bool = True,
        use_cache: bool = True,
        on_log: Callable[[str], None] | None = None,
        on_progress: Callable[[float, str], None] | None = None,
    ) -> dict[str, Any]:
        """Fetch contest/gym/group standings from Codeforces into `<contest_dir>/virtual_teams.json`."""
        contest_dir = self.contest_output_dir(contest, output_dir)
        return await fetch_and_save_contest_standings(
            self.server,
            contest,
            contest_dir,
            include_subs=include_subs,
            use_cache=use_cache,
            on_log=on_log,
            on_progress=on_progress,
        )

    async def dump_standings_details(
        self,
        contest: DetectedContest,
        output_dir: Path,
        *,
        use_cache: bool = False,
        on_log: Callable[[str], None] | None = None,
        on_progress: Callable[[float, str], None] | None = None,
        on_team_progress: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Fetch exact per-participant wrong & accepted submission timestamps into `virtual.json`."""
        contest_dir = self.contest_output_dir(contest, output_dir)
        return await fetch_and_save_contest_standings_details(
            self.server,
            contest,
            contest_dir,
            use_cache=use_cache,
            on_log=on_log,
            on_progress=on_progress,
            on_team_progress=on_team_progress,
        )

    async def detect_contest(
        self,
        raw_input: str,
        *,
        kind_hint: str = "auto",
        fetch_statements: bool = True,
        use_api: bool = True,
        on_progress: Callable[[str], None] | None = None,
    ) -> DetectedContest:
        def log(msg: str) -> None:
            if on_progress:
                on_progress(msg)

        target = parse_contest_input(raw_input, kind_hint=kind_hint)
        log(f"Fetching {target.url} via browser extension...")
        resp = await self.server.get(target.base_path)

        wall = is_cloudflare_or_login_wall(resp.body, resp.status)
        if wall:
            raise BridgeError(wall)

        if resp.url:
            if f"/gym/{target.contest_id}" in resp.url:
                target = ParsedTarget(
                    kind="gym",
                    contest_id=target.contest_id,
                    problem_index=target.problem_index,
                    explicit_kind=True,
                )
            elif f"/contest/{target.contest_id}" in resp.url and target.kind == "gym":
                target = ParsedTarget(
                    kind="contest",
                    contest_id=target.contest_id,
                    problem_index=target.problem_index,
                    explicit_kind=True,
                )

        title, problems, attachments = parse_contest_list_page(resp.body, target)

        if not problems and not target.explicit_kind:
            alt = target.alternate_contest_or_gym()
            if alt is not None:
                log(f"No problems at {target.base_path}; trying {alt.base_path}...")
                alt_resp = await self.server.get(alt.base_path)
                alt_wall = is_cloudflare_or_login_wall(alt_resp.body, alt_resp.status)
                if not alt_wall and alt_resp.ok:
                    alt_title, alt_problems, alt_attachments = parse_contest_list_page(
                        alt_resp.body, alt
                    )
                    if alt_problems or alt_attachments:
                        target = alt
                        resp = alt_resp
                        title = alt_title
                        problems = alt_problems
                        attachments = alt_attachments

        source_parts = ["html"] if problems else []

        if use_api and target.kind in {"contest", "gym"}:
            log(f"Checking Codeforces API for {target.kind} {target.contest_id}...")
            api_resp = await self.server.get(
                "/api/contest.standings",
                params={
                    "contestId": str(target.contest_id),
                    "from": "1",
                    "count": "1",
                    "showUnofficial": "true",
                },
            )
            if (
                api_resp.ok
                and isinstance(api_resp.json, dict)
                and api_resp.json.get("status") == "OK"
            ):
                source_parts.append("api")
                result = api_resp.json.get("result") or {}
                contest_meta = result.get("contest") or {}
                api_name = str(contest_meta.get("name") or "").strip()
                if api_name and (
                    not title or title == f"{target.kind.title()} {target.contest_id}"
                ):
                    title = api_name

                api_problems = result.get("problems") or []
                by_index = {p.index: p for p in problems}
                for item in api_problems:
                    idx = str(item.get("index") or "").strip()
                    if not idx:
                        continue
                    tags = [str(t) for t in (item.get("tags") or [])]
                    rating = item.get("rating")
                    if idx in by_index:
                        by_index[idx].tags = tags
                        by_index[idx].rating = (
                            int(rating) if isinstance(rating, int) else None
                        )
                        if not by_index[idx].name and item.get("name"):
                            by_index[idx].name = str(item["name"])
                    else:
                        prob = DetectedProblem(
                            index=idx,
                            name=str(item.get("name") or idx),
                            url=f"{target.url}/problem/{idx}",
                            tags=tags,
                            rating=int(rating) if isinstance(rating, int) else None,
                        )
                        problems.append(prob)
                        by_index[idx] = prob

        if target.problem_index:
            want = target.problem_index.strip().upper()
            matched = [p for p in problems if p.index.strip().upper() == want]
            if matched:
                problems = matched
            else:
                prob_path = f"{target.base_path}/problem/{target.problem_index}"
                log(f"Fetching single problem page {prob_path}...")
                p_resp = await self.server.get(prob_path)
                p_wall = is_cloudflare_or_login_wall(p_resp.body, p_resp.status)
                if p_wall:
                    raise BridgeError(p_wall)
                if p_resp.ok:
                    p_map = parse_problems_statements_html(
                        p_resp.body, target, fallback_index=target.problem_index
                    )
                    direct = p_map.get(target.problem_index) or next(
                        (v for k, v in p_map.items() if k.upper() == want),
                        None,
                    )
                    if direct is not None:
                        problems = [direct]
                        source_parts.append("problem")

        if not problems and not attachments and not resp.ok:
            raise BridgeError(
                f"Failed to load {target.url} (HTTP {resp.status}: {resp.error or resp.status_text})."
            )

        if fetch_statements and problems:
            if len(problems) == 1 and not problems[0].has_statement:
                prob = problems[0]
                log(f"Fetching statement for problem {prob.index}...")
                p_resp = await self.server.get(
                    f"{target.base_path}/problem/{prob.index}"
                )
                if p_resp.ok:
                    p_map = parse_problems_statements_html(
                        p_resp.body, target, fallback_index=prob.index
                    )
                    if prob.index in p_map:
                        merge_statement(prob, p_map[prob.index])
            elif any(not p.has_statement for p in problems):
                log(f"Fetching statements at {target.base_path}/problems...")
                all_resp = await self.server.get(f"{target.base_path}/problems")
                parsed_map: dict[str, DetectedProblem] = {}
                if all_resp.ok and not is_cloudflare_or_login_wall(
                    all_resp.body, all_resp.status
                ):
                    parsed_map = parse_problems_statements_html(all_resp.body, target)

                by_index = {p.index: p for p in problems}
                for idx, parsed_prob in parsed_map.items():
                    if idx in by_index:
                        merge_statement(by_index[idx], parsed_prob)

                missing = [p for p in problems if not p.has_statement]
                if missing and not parsed_map:
                    if problems and all(not p.has_statement for p in problems):
                        log(
                            f"Falling back to per-problem pages for {len(missing)} problem(s)..."
                        )
                        for prob in missing:
                            p_resp = await self.server.get(
                                f"{target.base_path}/problem/{prob.index}"
                            )
                            if p_resp.ok:
                                p_map = parse_problems_statements_html(
                                    p_resp.body, target, fallback_index=prob.index
                                )
                                if prob.index in p_map:
                                    merge_statement(prob, p_map[prob.index])
                    elif attachments:
                        log("No HTML statements found (gym appears to use PDF statements).")

        return DetectedContest(
            contest_id=target.contest_id,
            kind=target.kind,
            group_id=target.group_id,
            title=title,
            url=target.url,
            base_path=target.base_path,
            problems=problems,
            attachments=attachments,
            source="+".join(source_parts) or "html",
        )

    @staticmethod
    def _reset_downstream_for_cycle(
        prob_dir: Path,
        steps: list[PipelineStep],
        flow: ProblemFlowState,
        target_idx: int,
    ) -> None:
        reset_downstream_for_cycle(prob_dir, steps, flow, target_idx)

    @staticmethod
    def _cached_check_cycle_feedback(
        prob_dir: Path, step_key: str
    ) -> GraphTransition | None:
        return cached_check_cycle_feedback(prob_dir, step_key)

    async def run_problem_steps(
        self,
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
        return await execute_problem_steps(
            self.server,
            contest,
            prob,
            flow,
            steps,
            contest_dir=contest_dir,
            options=options,
            use_cache=use_cache,
            force_from_key=force_from_key,
            stop_on_error=stop_on_error,
            on_progress=on_progress,
            on_problem_update=on_problem_update,
        )

    async def dump_contest(
        self,
        contest: DetectedContest,
        output_dir: Path,
        *,
        selected_indices: set[str] | None = None,
        options: DumpOptions | None = None,
        save_html: bool = True,
        save_markdown: bool = True,
        save_samples: bool = True,
        download_attachments: bool = True,
        download_images: bool = True,
        use_cache: bool = True,
        extra_steps: list[PipelineStep] | None = None,
        stop_on_error: bool = False,
        on_progress: Callable[[str, int, int], None] | None = None,
        on_problem_update: Callable[[str, ProblemFlowState], None] | None = None,
    ) -> Path:
        opts = options or DumpOptions(
            save_html=save_html,
            save_markdown=save_markdown,
            save_samples=save_samples,
            download_attachments=download_attachments,
            download_images=download_images,
            use_cache=use_cache,
        )

        contest_dir = self.contest_output_dir(contest, output_dir)
        contest_dir.mkdir(parents=True, exist_ok=True)

        steps = self.get_pipeline_steps(extra_steps, contest_kind=contest.kind)
        flows = self.build_initial_flows(
            contest,
            output_dir,
            selected_indices=selected_indices,
            extra_steps=extra_steps,
            options=opts,
            use_cache=opts.use_cache,
        )

        selected_problems = [
            p
            for p in contest.problems
            if selected_indices is None or p.index in selected_indices
        ]
        total_units = max(
            1,
            len(selected_problems)
            + (len(contest.attachments) if opts.download_attachments else 0)
            + (1 if opts.enable_dump_standings and contest.kind in {"contest", "gym", "group"} else 0),
        )
        done_units = 0

        def emit_progress(msg: str) -> None:
            if on_progress:
                on_progress(msg, done_units, total_units)

        def emit_problem(prob_index: str) -> None:
            if on_problem_update:
                on_problem_update(prob_index, flows[prob_index].copy())

        for prob in contest.problems:
            emit_problem(prob.index)

        (contest_dir / "contest.json").write_text(
            json.dumps(contest.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

        if opts.enable_dump_standings and contest.kind in {"contest", "gym", "group"}:
            try:
                standings_res = await self.dump_standings(
                    contest,
                    output_dir,
                    use_cache=opts.use_cache,
                    on_log=emit_progress,
                )
                done_units += 1
                emit_progress(
                    f"Saved standings ({standings_res.get('team_count', 0)} virtual team(s))."
                )
            except Exception as exc:  # noqa: BLE001
                done_units += 1
                emit_progress(f"Standings dump skipped: {exc}")

        if opts.download_attachments and contest.attachments:
            att_dir = contest_dir / "attachments"
            att_dir.mkdir(parents=True, exist_ok=True)
            for idx, att in enumerate(contest.attachments, start=1):
                emit_progress(f"Downloading attachment: {att.title}...")
                if is_cf_host_url(att.url):
                    att_resp = await self.server.get(
                        att.url, response_type="base64", context="background"
                    )
                    if att_resp.ok and att_resp.body:
                        fname = filename_from_response(
                            att.url, att_resp.headers, f"{idx}_{att.title}"
                        )
                        (att_dir / fname).write_bytes(att_resp.decoded_bytes())
                done_units += 1
                emit_progress(f"Finished attachment: {att.title}")

        for prob in contest.problems:
            if selected_indices is not None and prob.index not in selected_indices:
                continue

            flow = flows[prob.index]
            await self.run_problem_steps(
                contest,
                prob,
                flow,
                steps,
                contest_dir=contest_dir,
                options=opts,
                use_cache=opts.use_cache,
                stop_on_error=stop_on_error,
                on_progress=emit_progress,
                on_problem_update=on_problem_update,
            )

            done_units += 1
            emit_progress(
                f"Finished {prob.index} ({len(prob.samples)} samples) -> {flow.overall_status}"
            )

        (contest_dir / "contest.json").write_text(
            json.dumps(contest.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return contest_dir
