from __future__ import annotations

import datetime as dt
import html
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

from .cf_parser import (
    DetectedContest,
    DetectedProblem,
    ParsedTarget,
    is_cloudflare_or_login_wall,
    parse_contest_input,
    parse_contest_list_page,
    parse_problems_statements_html,
    sanitize_filename,
)
from .models import BridgeError
from .server import CodeforcesBridgeServer

HTML_WRAPPER_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>{title}</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      max-width: 900px;
      margin: 32px auto;
      padding: 0 20px;
      line-height: 1.6;
      color: #111827;
    }}
    .problem-statement .header {{
      text-align: center;
      margin-bottom: 24px;
    }}
    .problem-statement .header .title {{
      font-size: 1.5rem;
      font-weight: 700;
      margin-bottom: 6px;
    }}
    .problem-statement .section-title {{
      font-size: 1.15rem;
      font-weight: 700;
      margin-top: 20px;
      margin-bottom: 8px;
    }}
    .problem-statement .sample-test {{
      border: 1px solid #cbd5e1;
      border-radius: 6px;
      margin-top: 12px;
      overflow: hidden;
    }}
    .problem-statement .sample-test .title {{
      background: #f1f5f9;
      padding: 4px 10px;
      font-weight: 600;
      font-size: 0.9rem;
      border-bottom: 1px solid #cbd5e1;
    }}
    .problem-statement pre {{
      background: #f8fafc;
      margin: 0;
      padding: 10px 12px;
      overflow-x: auto;
      font-family: Consolas, ui-monospace, monospace;
      font-size: 0.9rem;
    }}
  </style>
</head>
<body>
{body}
</body>
</html>
"""


class SkipStep(Exception):
    """Raised inside a pipeline step when the step does not apply and should be skipped."""


@dataclass
class DumpOptions:
    """Configuration flags for problem dumping steps."""

    save_html: bool = True
    save_markdown: bool = True
    save_samples: bool = True
    download_attachments: bool = True
    download_images: bool = True


@dataclass
class StepRecord:
    """Execution state of a single step for one problem."""

    key: str
    label: str
    status: str = "pending"  # pending | running | done | skipped | failed
    detail: str = ""
    duration_ms: int | None = None

    def copy(self) -> StepRecord:
        return StepRecord(
            key=self.key,
            label=self.label,
            status=self.status,
            detail=self.detail,
            duration_ms=self.duration_ms,
        )


@dataclass
class ChatEntry:
    """Single live chat message between a pipeline step and the AI model."""

    timestamp: str
    role: str  # step | prompt | thought | model | tool | retry | error
    step_label: str
    text: str

    def copy(self) -> ChatEntry:
        return ChatEntry(
            timestamp=self.timestamp,
            role=self.role,
            step_label=self.step_label,
            text=self.text,
        )


@dataclass
class ProblemFlowState:
    """Tracks the ordered single-flow execution status of a single problem."""

    index: str
    overall_status: str = "pending"  # pending | queued | running | done | skipped | failed
    current_step_label: str = ""
    steps: list[StepRecord] = field(default_factory=list)
    output_dir: Path | None = None
    saved_files: list[str] = field(default_factory=list)
    chat_log: list[ChatEntry] = field(default_factory=list)
    error: str | None = None

    def append_chat(
        self,
        role: str,
        step_label: str,
        text: str,
        *,
        append_to_last: bool = False,
    ) -> None:
        if (
            append_to_last
            and self.chat_log
            and self.chat_log[-1].role == role
            and self.chat_log[-1].step_label == step_label
        ):
            self.chat_log[-1].text += text
            return

        stamp = dt.datetime.now().astimezone().strftime("%H:%M:%S")
        self.chat_log.append(
            ChatEntry(
                timestamp=stamp,
                role=role,
                step_label=step_label,
                text=text,
            )
        )

    def step_path_summary(self) -> str:
        symbols = {
            "pending": "○",
            "running": "●",
            "done": "✓",
            "skipped": "–",
            "failed": "✕",
        }
        return " → ".join(
            f"{symbols.get(step.status, '○')} {step.label}" for step in self.steps
        )

    def copy(self) -> ProblemFlowState:
        return ProblemFlowState(
            index=self.index,
            overall_status=self.overall_status,
            current_step_label=self.current_step_label,
            steps=[s.copy() for s in self.steps],
            output_dir=self.output_dir,
            saved_files=list(self.saved_files),
            chat_log=[c.copy() for c in self.chat_log],
            error=self.error,
        )


@dataclass
class ProblemContext:
    """Context passed through every step of a problem's sequential flow."""

    contest: DetectedContest
    problem: DetectedProblem
    target: ParsedTarget
    contest_dir: Path
    problem_dir: Path
    server: CodeforcesBridgeServer
    options: DumpOptions
    flow: ProblemFlowState
    on_update: Callable[[], None] | None = None
    _last_stream_emit: float = field(default=0.0, repr=False)

    def emit_chat(
        self,
        role: str,
        text: str,
        *,
        step_label: str | None = None,
        append_to_last: bool = False,
        force_emit: bool = False,
    ) -> None:
        label = step_label or self.flow.current_step_label or "Pipeline"
        self.flow.append_chat(role, label, text, append_to_last=append_to_last)
        if self.on_update is None:
            return
        now = time.monotonic()
        if not append_to_last or force_emit or (now - self._last_stream_emit) >= 0.06:
            self._last_stream_emit = now
            self.on_update()


@dataclass
class PipelineStep:
    """Definition of one ordered step in the per-problem flow."""

    key: str
    label: str
    handler: Callable[[ProblemContext], Awaitable[str]]


def _is_cf_host_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = parsed.hostname or ""
        return parsed.scheme == "https" and (
            host == "codeforces.com" or host.endswith(".codeforces.com")
        )
    except ValueError:
        return False


def _filename_from_response(
    url: str, headers: dict[str, str], fallback_title: str
) -> str:
    cd = headers.get("content-disposition", "")
    match = re.search(
        r'filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', cd, re.IGNORECASE
    )
    if match and match.group(1):
        return sanitize_filename(unquote(match.group(1)))

    path_name = unquote(urlparse(url).path.rstrip("/").rsplit("/", 1)[-1])
    if path_name and "." in path_name and not path_name.isdigit():
        return sanitize_filename(path_name)

    base = sanitize_filename(fallback_title, fallback="attachment")
    ct = headers.get("content-type", "").lower()
    if "pdf" in ct and not base.lower().endswith(".pdf"):
        return f"{base}.pdf"
    if "zip" in ct and not base.lower().endswith(".zip"):
        return f"{base}.zip"
    return base


def _merge_statement(target_prob: DetectedProblem, parsed: DetectedProblem) -> None:
    if parsed.name and (not target_prob.name or target_prob.name == target_prob.index):
        target_prob.name = parsed.name
    if parsed.time_limit:
        target_prob.time_limit = parsed.time_limit
    if parsed.memory_limit:
        target_prob.memory_limit = parsed.memory_limit
    if parsed.input_output:
        target_prob.input_output = parsed.input_output
    if parsed.samples:
        target_prob.samples = parsed.samples
    if parsed.statement_html:
        target_prob.statement_html = parsed.statement_html
    if parsed.statement_text:
        target_prob.statement_text = parsed.statement_text
    if parsed.image_urls:
        target_prob.image_urls = parsed.image_urls


async def _step_fetch_statement(ctx: ProblemContext) -> str:
    prob = ctx.problem
    if prob.has_statement:
        return f"Loaded ({len(prob.samples)} sample(s))"

    resp = await ctx.server.get(f"{ctx.contest.base_path}/problem/{prob.index}")
    wall = is_cloudflare_or_login_wall(resp.body, resp.status)
    if wall:
        raise BridgeError(wall)
    if not resp.ok:
        raise BridgeError(
            f"HTTP {resp.status} while fetching problem {prob.index}: {resp.error or resp.status_text}"
        )

    parsed_map = parse_problems_statements_html(
        resp.body, ctx.target, fallback_index=prob.index
    )
    if prob.index in parsed_map:
        _merge_statement(prob, parsed_map[prob.index])
        return f"Fetched statement ({len(prob.samples)} sample(s))"

    raise SkipStep("No HTML statement (PDF-only or empty)")


async def _step_save_files(ctx: ProblemContext) -> str:
    prob = ctx.problem
    ctx.problem_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []

    prob_json = ctx.problem_dir / "problem.json"
    prob_json.write_text(
        json.dumps(prob.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    saved.append("problem.json")

    if ctx.options.save_html and prob.statement_html:
        wrapped = HTML_WRAPPER_TEMPLATE.format(
            title=html.escape(f"{prob.index}. {prob.name}"),
            body=prob.statement_html,
        )
        (ctx.problem_dir / "statement.html").write_text(wrapped, encoding="utf-8")
        saved.append("statement.html")

    if ctx.options.save_markdown and prob.statement_text:
        (ctx.problem_dir / "statement.md").write_text(
            prob.statement_text, encoding="utf-8"
        )
        saved.append("statement.md")

    ctx.flow.saved_files.extend(saved)
    return f"Saved {', '.join(saved)}"


async def _step_save_samples(ctx: ProblemContext) -> str:
    if not ctx.options.save_samples:
        raise SkipStep("Disabled in options")
    if not ctx.problem.samples:
        raise SkipStep("No sample tests")

    samples_dir = ctx.problem_dir / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    for sample in ctx.problem.samples:
        in_name = f"samples/{sample.index}.in"
        ans_name = f"samples/{sample.index}.ans"
        (ctx.problem_dir / in_name).write_text(sample.input_text, encoding="utf-8")
        (ctx.problem_dir / ans_name).write_text(sample.output_text, encoding="utf-8")
        ctx.flow.saved_files.extend([in_name, ans_name])

    return f"Saved {len(ctx.problem.samples)} sample pair(s)"


async def _step_download_images(ctx: ProblemContext) -> str:
    if not ctx.options.download_images:
        raise SkipStep("Disabled in options")
    cf_images = [u for u in ctx.problem.image_urls if _is_cf_host_url(u)]
    if not cf_images:
        raise SkipStep("No images")

    images_dir = ctx.problem_dir / "images"
    downloaded = 0
    for img_idx, img_url in enumerate(cf_images, start=1):
        img_resp = await ctx.server.get(
            img_url,
            response_type="base64",
            context="background",
            timeout_ms=8000,
        )
        if img_resp.ok and img_resp.body:
            images_dir.mkdir(parents=True, exist_ok=True)
            fname = _filename_from_response(
                img_url, img_resp.headers, f"image_{img_idx}.png"
            )
            (images_dir / fname).write_bytes(img_resp.decoded_bytes())
            ctx.flow.saved_files.append(f"images/{fname}")
            downloaded += 1

    if downloaded == 0:
        raise SkipStep("No images downloaded")
    return f"Downloaded {downloaded} image(s)"


DEFAULT_STEPS: tuple[PipelineStep, ...] = (
    PipelineStep("fetch_statement", "Fetch Statement", _step_fetch_statement),
    PipelineStep("save_files", "Save Files", _step_save_files),
    PipelineStep("save_samples", "Save Samples", _step_save_samples),
    PipelineStep("download_images", "Download Images", _step_download_images),
)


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
        self, extra_steps: list[PipelineStep] | None = None
    ) -> list[PipelineStep]:
        return [*DEFAULT_STEPS, *self.extra_steps, *(extra_steps or [])]

    def build_initial_flows(
        self,
        contest: DetectedContest,
        output_dir: Path,
        *,
        selected_indices: set[str] | None = None,
        extra_steps: list[PipelineStep] | None = None,
    ) -> dict[str, ProblemFlowState]:
        contest_dir = self.contest_output_dir(contest, output_dir)
        steps = self.get_pipeline_steps(extra_steps)
        flows: dict[str, ProblemFlowState] = {}
        for prob in contest.problems:
            is_selected = selected_indices is None or prob.index in selected_indices
            prob_dir = contest_dir / sanitize_filename(prob.index, fallback="problem")
            flows[prob.index] = ProblemFlowState(
                index=prob.index,
                overall_status="queued" if is_selected else "skipped",
                current_step_label="Queued" if is_selected else "Skipped",
                steps=[
                    StepRecord(
                        key=s.key,
                        label=s.label,
                        status="pending" if is_selected else "skipped",
                    )
                    for s in steps
                ],
                output_dir=prob_dir,
            )
        return flows

    @staticmethod
    def contest_output_dir(contest: DetectedContest, output_dir: Path) -> Path:
        return output_dir / sanitize_filename(
            str(contest.contest_id), fallback=f"{contest.kind}_{contest.contest_id}"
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

        if not problems and not attachments and not resp.ok:
            raise BridgeError(
                f"Failed to load {target.url} (HTTP {resp.status}: {resp.error or resp.status_text})."
            )

        if fetch_statements and problems:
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
                    _merge_statement(by_index[idx], parsed_prob)

            missing = [p for p in problems if not p.has_statement]
            if missing and not parsed_map:
                first = missing[0]
                log(f"Checking problem {first.index}...")
                one_resp = await self.server.get(
                    f"{target.base_path}/problem/{first.index}"
                )
                one_map = (
                    parse_problems_statements_html(
                        one_resp.body, target, fallback_index=first.index
                    )
                    if one_resp.ok
                    else {}
                )
                if first.index in one_map:
                    _merge_statement(first, one_map[first.index])
                    for prob in missing[1:]:
                        log(f"Fetching problem {prob.index}...")
                        p_resp = await self.server.get(
                            f"{target.base_path}/problem/{prob.index}"
                        )
                        if p_resp.ok:
                            p_map = parse_problems_statements_html(
                                p_resp.body, target, fallback_index=prob.index
                            )
                            if prob.index in p_map:
                                _merge_statement(prob, p_map[prob.index])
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
        )

        contest_dir = self.contest_output_dir(contest, output_dir)
        contest_dir.mkdir(parents=True, exist_ok=True)

        steps = self.get_pipeline_steps(extra_steps)
        flows = self.build_initial_flows(
            contest,
            output_dir,
            selected_indices=selected_indices,
            extra_steps=extra_steps,
        )

        selected_problems = [
            p
            for p in contest.problems
            if selected_indices is None or p.index in selected_indices
        ]
        total_units = max(
            1,
            len(selected_problems)
            + (len(contest.attachments) if opts.download_attachments else 0),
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

        if opts.download_attachments and contest.attachments:
            att_dir = contest_dir / "attachments"
            att_dir.mkdir(parents=True, exist_ok=True)
            for idx, att in enumerate(contest.attachments, start=1):
                emit_progress(f"Downloading attachment: {att.title}...")
                if _is_cf_host_url(att.url):
                    att_resp = await self.server.get(
                        att.url, response_type="base64", context="background"
                    )
                    if att_resp.ok and att_resp.body:
                        fname = _filename_from_response(
                            att.url, att_resp.headers, f"{idx}_{att.title}"
                        )
                        (att_dir / fname).write_bytes(att_resp.decoded_bytes())
                done_units += 1
                emit_progress(f"Finished attachment: {att.title}")

        target = ParsedTarget(
            kind=contest.kind,
            contest_id=contest.contest_id,
            group_id=contest.group_id,
            explicit_kind=True,
        )

        # Strict sequential problem-by-problem execution in contest order.
        for prob in contest.problems:
            if selected_indices is not None and prob.index not in selected_indices:
                continue

            flow = flows[prob.index]
            assert flow.output_dir is not None
            flow.overall_status = "running"
            flow.error = None

            def _notify_this_problem(p_idx: str = prob.index) -> None:
                emit_problem(p_idx)

            ctx = ProblemContext(
                contest=contest,
                problem=prob,
                target=target,
                contest_dir=contest_dir,
                problem_dir=flow.output_dir,
                server=self.server,
                options=opts,
                flow=flow,
                on_update=_notify_this_problem,
            )

            aborted = False
            for step, record in zip(steps, flow.steps, strict=True):
                if aborted:
                    record.status = "skipped"
                    record.detail = "Skipped due to previous step failure"
                    continue

                record.status = "running"
                flow.current_step_label = step.label
                emit_progress(f"[{prob.index}] {step.label}...")
                ctx.emit_chat("step", f"Started: {step.label}", step_label=step.label)

                t0 = time.perf_counter()
                try:
                    detail = await step.handler(ctx)
                    record.duration_ms = int((time.perf_counter() - t0) * 1000)
                    record.status = "done"
                    record.detail = detail
                    ctx.emit_chat(
                        "step",
                        f"Done ({record.duration_ms} ms): {detail}",
                        step_label=step.label,
                        force_emit=True,
                    )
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
                    if stop_on_error:
                        emit_problem(prob.index)
                        raise

                emit_problem(prob.index)

            if not aborted:
                flow.overall_status = "done"
                flow.current_step_label = "Completed"
                emit_problem(prob.index)

            done_units += 1
            emit_progress(
                f"Finished {prob.index} ({len(prob.samples)} samples) -> {flow.overall_status}"
            )

        (contest_dir / "contest.json").write_text(
            json.dumps(contest.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return contest_dir
