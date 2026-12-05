from __future__ import annotations

import datetime as dt
import html
import itertools
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .cf_parser import (
    DetectedContest,
    DetectedProblem,
    ParsedTarget,
    is_cloudflare_or_login_wall,
    is_valid_submission_source,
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
    use_cache: bool = True
    max_repair_cycles: int = 2


STEP_CACHE_FILENAME = "step_cache.json"


@dataclass(frozen=True)
class PipelineEdge:
    """Directed edge between pipeline step nodes (normal flow or repair cycle)."""

    source: str
    target: str
    kind: str = "next"  # next | cycle
    label: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "source": self.source,
            "target": self.target,
            "kind": self.kind,
            "label": self.label,
        }


@dataclass
class GraphTransition:
    """Optional graph routing result returned by a PipelineStep handler."""

    detail: str
    jump_to: str | None = None
    reason: str = ""
    feedback: dict[str, Any] | None = None


@dataclass
class StepRecord:
    """Execution state of a single step for one problem."""

    key: str
    label: str
    status: str = "pending"  # pending | running | done | skipped | failed
    detail: str = ""
    duration_ms: int | None = None
    visits: int = 0

    def copy(self) -> StepRecord:
        return StepRecord(
            key=self.key,
            label=self.label,
            status=self.status,
            detail=self.detail,
            duration_ms=self.duration_ms,
            visits=self.visits,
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
    """Tracks the cyclic graph execution status of a single problem."""

    index: str
    overall_status: str = "pending"  # pending | queued | running | done | skipped | failed
    current_step_label: str = ""
    steps: list[StepRecord] = field(default_factory=list)
    edges: list[dict[str, str]] = field(default_factory=list)
    output_dir: Path | None = None
    saved_files: list[str] = field(default_factory=list)
    chat_log: list[ChatEntry] = field(default_factory=list)
    cycle_count: int = 0
    active_edge: tuple[str, str] | None = None
    cycle_history: list[dict[str, Any]] = field(default_factory=list)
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
        parts = [
            f"{symbols.get(step.status, '○')} {step.label}"
            f"{f' ×{step.visits}' if step.visits > 1 else ''}"
            for step in self.steps
        ]
        summary = " → ".join(parts)
        if self.cycle_count > 0:
            summary += f"  [↺ {self.cycle_count} cycle{'s' if self.cycle_count > 1 else ''}]"
        return summary

    def copy(self) -> ProblemFlowState:
        return ProblemFlowState(
            index=self.index,
            overall_status=self.overall_status,
            current_step_label=self.current_step_label,
            steps=[s.copy() for s in self.steps],
            edges=[dict(e) for e in self.edges],
            output_dir=self.output_dir,
            saved_files=list(self.saved_files),
            chat_log=[c.copy() for c in self.chat_log],
            cycle_count=self.cycle_count,
            active_edge=self.active_edge,
            cycle_history=[dict(item) for item in self.cycle_history],
            error=self.error,
        )


@dataclass
class ProblemContext:
    """Context passed through every node of a problem's workflow graph."""

    contest: DetectedContest
    problem: DetectedProblem
    target: ParsedTarget
    contest_dir: Path
    problem_dir: Path
    server: CodeforcesBridgeServer
    options: DumpOptions
    flow: ProblemFlowState
    on_update: Callable[[], None] | None = None
    cycle_count: int = 0
    max_cycles: int = 2
    pending_cycle_feedback: dict[str, Any] | None = None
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
    """Definition of one node in the per-problem workflow graph."""

    key: str
    label: str
    handler: Callable[[ProblemContext], Awaitable[str | GraphTransition]]
    cycle_targets: tuple[str, ...] = ()
    branch: str = ""  # "" | "standard" | "interactive"


def is_interactive_problem_dir(prob_dir: Path) -> bool:
    """Return True when `problem_type.json` marks the problem as interactive."""
    pt_file = prob_dir / "problem_type.json"
    if not pt_file.is_file():
        return False
    try:
        data = json.loads(pt_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    ptype = str(data.get("problem_type") or "").lower()
    return bool(data.get("is_interactive")) or ptype == "interactive"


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


def _infer_disk_cache(prob_dir: Path, prob: DetectedProblem) -> dict[str, Any]:
    """Infer completed step records from pre-existing files on disk when no step_cache.json exists."""
    if not prob_dir.is_dir():
        return {}
    steps: dict[str, dict[str, Any]] = {}
    saved_files: list[str] = []

    if (prob_dir / "problem.json").is_file():
        saved_files.append("problem.json")
        steps["fetch_statement"] = {
            "status": "done",
            "detail": "Cached on disk (problem.json)",
            "duration_ms": 0,
        }
        if (prob_dir / "statement.html").is_file():
            saved_files.append("statement.html")
        if (prob_dir / "statement.md").is_file():
            saved_files.append("statement.md")
        steps["save_files"] = {
            "status": "done",
            "detail": "Cached on disk",
            "duration_ms": 0,
        }

    samples_dir = prob_dir / "samples"
    if samples_dir.is_dir():
        sample_files = sorted(p.name for p in samples_dir.iterdir() if p.is_file())
        if any(name.endswith(".in") for name in sample_files):
            saved_files.extend(f"samples/{name}" for name in sample_files)
            steps["save_samples"] = {
                "status": "done",
                "detail": "Cached on disk (samples/)",
                "duration_ms": 0,
            }

    images_dir = prob_dir / "images"
    if images_dir.is_dir():
        img_files = sorted(p.name for p in images_dir.iterdir() if p.is_file())
        if img_files:
            saved_files.extend(f"images/{name}" for name in img_files)
            steps["download_images"] = {
                "status": "done",
                "detail": f"Cached on disk ({len(img_files)} image(s))",
                "duration_ms": 0,
            }

    pt_file = prob_dir / "problem_type.json"
    if pt_file.is_file():
        saved_files.append("problem_type.json")
        detail = "Cached on disk"
        try:
            pt_data = json.loads(pt_file.read_text(encoding="utf-8"))
            ptype = str(pt_data.get("problem_type") or "unknown")
            tag = " [INTERACTIVE]" if pt_data.get("is_interactive") else ""
            detail = f"{ptype}{tag}"
        except (OSError, json.JSONDecodeError):
            pass
        steps["detect_type"] = {"status": "done", "detail": detail, "duration_ms": 0}

    inputs_dir = prob_dir / "inputs"
    if (prob_dir / "generator.py").is_file() and inputs_dir.is_dir():
        in_files = sorted(p.name for p in inputs_dir.glob("*.in") if p.is_file())
        if in_files:
            saved_files.append("generator.py")
            saved_files.extend(f"inputs/{name}" for name in in_files)
            steps["generate_tests"] = {
                "status": "done",
                "detail": f"Generated {len(in_files)} input(s) in inputs/",
                "duration_ms": 0,
            }

    manifest_file = prob_dir / "solutions" / "manifest.json"
    if manifest_file.is_file() and _manifest_solutions_valid(prob_dir):
        saved_files.append("solutions/manifest.json")
        detail = "Cached on disk (solutions/)"
        try:
            m_data = json.loads(manifest_file.read_text(encoding="utf-8"))
            c = m_data.get("counts") or {}
            detail = f"AC:{c.get('AC', 0)} WA:{c.get('WA', 0)} TLE:{c.get('TLE', 0)} RE:{c.get('RE', 0)}"
            for sol in m_data.get("solutions") or []:
                rel = sol.get("file")
                if rel:
                    saved_files.append(f"solutions/{rel}")
        except (OSError, json.JSONDecodeError):
            pass
        steps["dump_solutions"] = {"status": "done", "detail": detail, "duration_ms": 0}

    ac_summary_file = prob_dir / "ac_outputs" / "summary.json"
    if ac_summary_file.is_file():
        saved_files.append("ac_outputs/summary.json")
        detail = "Cached on disk (ac_outputs/)"
        try:
            ac_data = json.loads(ac_summary_file.read_text(encoding="utf-8"))
            detail = (
                f"Ran {ac_data.get('ac_count', 0)} AC on "
                f"{ac_data.get('input_count', 0)} input(s)"
            )
            for sol in ac_data.get("solutions") or []:
                for rel in (sol.get("outputs") or {}).values():
                    if rel and rel not in saved_files:
                        saved_files.append(rel)
        except (OSError, json.JSONDecodeError):
            pass
        steps["run_ac_pc2"] = {"status": "done", "detail": detail, "duration_ms": 0}

    verify_report_file = prob_dir / "verification_report.json"
    if verify_report_file.is_file():
        saved_files.append("verification_report.json")
        detail = "Cached verification_report.json"
        try:
            vr = json.loads(verify_report_file.read_text(encoding="utf-8"))
            matched = int(vr.get("matched_tests", 0))
            total = int(vr.get("total_tests", 0))
            warn_cnt = int(vr.get("warning_count", 0))
            mode = str(vr.get("mode") or "standard")
            eps = vr.get("eps")
            mode_tag = f"float(eps={eps:g})" if isinstance(eps, (int, float)) else mode
            detail = (
                f"{matched}/{total} matched, {warn_cnt} warning(s) [{mode_tag}]"
                if warn_cnt
                else f"{matched}/{total} matched [{mode_tag}]"
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
        outputs_dir = prob_dir / "outputs"
        if outputs_dir.is_dir():
            for ans in sorted(outputs_dir.glob("*.ans")):
                saved_files.append(f"outputs/{ans.name}")
        if inputs_dir.is_dir():
            for ans in sorted(inputs_dir.glob("*.ans")):
                saved_files.append(f"inputs/{ans.name}")
        steps["verify_outputs"] = {"status": "done", "detail": detail, "duration_ms": 0}

    for bucket, step_key in (("WA", "check_wa"), ("TLE", "check_tle"), ("RE", "check_re")):
        chk_summary = prob_dir / "check_outputs" / bucket / "summary.json"
        if not chk_summary.is_file():
            continue
        saved_files.append(f"check_outputs/{bucket}/summary.json")
        detail = f"Cached on disk (check_outputs/{bucket}/)"
        try:
            chk_data = json.loads(chk_summary.read_text(encoding="utf-8"))
            matched = int(chk_data.get("matched_count", 0))
            total = int(chk_data.get("checked_count", 0))
            warn_cnt = int(chk_data.get("warning_count", 0))
            unexp_ac = int(chk_data.get("unexpected_ac_count", 0))
            if warn_cnt:
                extra = f" ({unexp_ac} got AC!)" if unexp_ac else ""
                detail = f"{matched}/{total} {bucket} matched, {warn_cnt} warning(s){extra}"
            else:
                detail = f"{matched}/{total} {bucket} matched"
            for sol in chk_data.get("solutions") or []:
                for rel in (sol.get("outputs") or {}).values():
                    if rel and rel not in saved_files:
                        saved_files.append(rel)
                vfile = sol.get("verdict_file")
                if vfile and vfile not in saved_files:
                    saved_files.append(vfile)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
        steps[step_key] = {"status": "done", "detail": detail, "duration_ms": 0}

    val_file = prob_dir / "interactive" / "validator.py"
    igen_file = prob_dir / "interactive" / "generator.py"
    if val_file.is_file() and igen_file.is_file() and inputs_dir.is_dir():
        in_files = sorted(p.name for p in inputs_dir.glob("*.in") if p.is_file())
        if in_files:
            saved_files.extend(["interactive/generator.py", "interactive/validator.py"])
            steps["interactive_setup"] = {
                "status": "done",
                "detail": f"Validator + {len(in_files)} interactive input(s)",
                "duration_ms": 0,
            }

    for fname, step_key, prefix_lbl in (
        ("ac_summary.json", "interactive_test_ac", "AC"),
        ("wrong_summary.json", "interactive_test_wrong", "Wrong"),
    ):
        isum = prob_dir / "interactive" / fname
        if isum.is_file():
            saved_files.append(f"interactive/{fname}")
            detail = f"Cached interactive {prefix_lbl} runs"
            try:
                idata = json.loads(isum.read_text(encoding="utf-8"))
                matched = int(idata.get("matched_count", 0))
                total = int(idata.get("checked_count", 0))
                warn_cnt = int(idata.get("warning_count", 0))
                detail = (
                    f"{matched}/{total} {prefix_lbl} passed, {warn_cnt} warning(s)"
                    if warn_cnt
                    else f"{matched}/{total} {prefix_lbl} matched"
                )
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                pass
            steps[step_key] = {"status": "done", "detail": detail, "duration_ms": 0}

    if not steps:
        return {}
    return {"steps": steps, "saved_files": saved_files, "chat_log": []}


def load_problem_step_cache(
    prob_dir: Path, prob: DetectedProblem | None = None
) -> dict[str, Any]:
    cache_path = prob_dir / STEP_CACHE_FILENAME
    data: dict[str, Any] = {}
    if cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            data = {}

    if prob is None:
        return data

    inferred = _infer_disk_cache(prob_dir, prob)
    if not data:
        return inferred
    if not inferred:
        return data

    merged_steps = dict(inferred.get("steps") or {})
    merged_steps.update(dict(data.get("steps") or {}))
    merged_files = list(data.get("saved_files") or [])
    for rel in inferred.get("saved_files") or []:
        if rel not in merged_files:
            merged_files.append(rel)
    data = dict(data)
    data["steps"] = merged_steps
    data["saved_files"] = merged_files
    return data


def save_problem_step_cache(
    contest_id: int,
    prob_dir: Path,
    flow: ProblemFlowState,
) -> Path:
    prob_dir.mkdir(parents=True, exist_ok=True)
    cache_path = prob_dir / STEP_CACHE_FILENAME
    existing = load_problem_step_cache(prob_dir)

    merged_steps: dict[str, dict[str, Any]] = dict(existing.get("steps") or {})
    for step in flow.steps:
        if step.status in {"done", "skipped"}:
            merged_steps[step.key] = {
                "label": step.label,
                "status": step.status,
                "detail": step.detail,
                "duration_ms": step.duration_ms,
                "visits": step.visits,
            }
        elif step.status in {"failed", "pending"} and step.key in merged_steps:
            merged_steps.pop(step.key, None)

    merged_files: list[str] = list(existing.get("saved_files") or [])
    for fname in flow.saved_files:
        if fname not in merged_files:
            merged_files.append(fname)

    payload = {
        "contest_id": contest_id,
        "problem_index": flow.index,
        "updated_at": dt.datetime.now().astimezone().isoformat(),
        "cycle_count": flow.cycle_count,
        "cycle_history": list(flow.cycle_history[-20:]),
        "steps": merged_steps,
        "saved_files": merged_files,
        "chat_log": [
            {
                "timestamp": c.timestamp,
                "role": c.role,
                "step_label": c.step_label,
                "text": c.text,
            }
            for c in flow.chat_log[-80:]
        ],
    }
    cache_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return cache_path


def clear_contest_step_cache(contest_id: int, output_dir: Path) -> int:
    contest_dir = output_dir / sanitize_filename(str(contest_id), fallback=str(contest_id))
    if not contest_dir.is_dir():
        return 0
    removed = 0
    for cache_file in contest_dir.glob(f"*/{STEP_CACHE_FILENAME}"):
        cache_file.unlink(missing_ok=True)
        removed += 1
    return removed


def _manifest_solutions_valid(prob_dir: Path) -> bool:
    """Return False if manifest is missing or any dumped solution file contains 'N/A'/invalid source."""
    manifest_file = prob_dir / "solutions" / "manifest.json"
    if not manifest_file.is_file():
        return False
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    for item in data.get("solutions") or []:
        rel = str(item.get("file") or "")
        if not rel:
            return False
        sol_path = prob_dir / "solutions" / rel
        if not sol_path.is_file():
            return False
        try:
            if not is_valid_submission_source(
                sol_path.read_text(encoding="utf-8", errors="replace")
            ):
                return False
        except OSError:
            return False
    return True


def _is_cached_step_valid(
    step_key: str,
    status: str,
    prob_dir: Path,
    prob: DetectedProblem,
    opts: DumpOptions,
) -> bool:
    if status not in {"done", "skipped"}:
        return False
    if step_key == "fetch_statement":
        return status == "done" and (
            prob.has_statement or (prob_dir / "problem.json").is_file()
        )
    if step_key == "save_files":
        if status != "done" or not (prob_dir / "problem.json").is_file():
            return False
        if opts.save_html and prob.statement_html and not (prob_dir / "statement.html").is_file():
            return False
        return not (
            opts.save_markdown
            and prob.statement_text
            and not (prob_dir / "statement.md").is_file()
        )
    if step_key == "save_samples":
        if status == "skipped":
            return not prob.samples or not opts.save_samples
        samples_dir = prob_dir / "samples"
        return samples_dir.is_dir() and any(samples_dir.glob("*.in"))
    if step_key == "download_images":
        if status == "skipped":
            return True
        images_dir = prob_dir / "images"
        return images_dir.is_dir() and any(images_dir.iterdir())
    if step_key == "detect_type":
        if status == "skipped":
            return True
        return (prob_dir / "problem_type.json").is_file()
    if step_key == "generate_tests":
        if status == "skipped":
            return True
        inputs_dir = prob_dir / "inputs"
        return (
            (prob_dir / "generator.py").is_file()
            and inputs_dir.is_dir()
            and any(inputs_dir.glob("*.in"))
        )
    if step_key == "dump_solutions":
        if status == "skipped":
            return True
        return _manifest_solutions_valid(prob_dir)
    if step_key == "run_ac_pc2":
        if status == "skipped":
            return True
        return (prob_dir / "ac_outputs" / "summary.json").is_file()
    if step_key == "verify_outputs":
        if status == "skipped":
            return True
        return (prob_dir / "verification_report.json").is_file()
    check_bucket_map = {"check_wa": "WA", "check_tle": "TLE", "check_re": "RE"}
    if step_key in check_bucket_map:
        if status == "skipped":
            return True
        bucket = check_bucket_map[step_key]
        return (prob_dir / "check_outputs" / bucket / "summary.json").is_file()
    if step_key == "interactive_setup":
        if status == "skipped":
            return True
        inputs_dir = prob_dir / "inputs"
        return (
            (prob_dir / "interactive" / "validator.py").is_file()
            and (prob_dir / "interactive" / "generator.py").is_file()
            and inputs_dir.is_dir()
            and any(inputs_dir.glob("*.in"))
        )
    if step_key == "interactive_test_ac":
        if status == "skipped":
            return True
        return (prob_dir / "interactive" / "ac_summary.json").is_file()
    if step_key == "interactive_test_wrong":
        if status == "skipped":
            return True
        return (prob_dir / "interactive" / "wrong_summary.json").is_file()
    return True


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

    @staticmethod
    def get_pipeline_edges(steps: list[PipelineStep]) -> list[PipelineEdge]:
        """Build directed forward/branch edges and feedback cycle edges for a step list."""
        edges: list[PipelineEdge] = []
        present = {s.key for s in steps}
        has_branches = any(s.branch == "standard" for s in steps) and any(
            s.branch == "interactive" for s in steps
        )

        if not has_branches:
            for src, dst in itertools.pairwise(steps):
                edges.append(PipelineEdge(source=src.key, target=dst.key, kind="next"))
        else:
            trunk: list[PipelineStep] = []
            std_branch: list[PipelineStep] = []
            int_branch: list[PipelineStep] = []
            tail: list[PipelineStep] = []
            seen_branch = False
            for s in steps:
                if s.branch == "standard":
                    std_branch.append(s)
                    seen_branch = True
                elif s.branch == "interactive":
                    int_branch.append(s)
                    seen_branch = True
                elif not seen_branch:
                    trunk.append(s)
                else:
                    tail.append(s)

            for src, dst in itertools.pairwise(trunk):
                edges.append(PipelineEdge(source=src.key, target=dst.key, kind="next"))
            for lane_name, lane in (("standard", std_branch), ("interactive", int_branch)):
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
            if not std_branch and not int_branch and trunk and tail:
                edges.append(
                    PipelineEdge(source=trunk[-1].key, target=tail[0].key, kind="next")
                )
            for src, dst in itertools.pairwise(tail):
                edges.append(PipelineEdge(source=src.key, target=dst.key, kind="next"))

        default_cycles = {
            "check_wa": ("generate_tests", "WA passed"),
            "check_tle": ("generate_tests", "TLE passed"),
            "check_re": ("generate_tests", "RE passed"),
            "interactive_test_ac": ("interactive_setup", "AC failed"),
            "interactive_test_wrong": ("interactive_setup", "Wrong passed"),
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
        steps = self.get_pipeline_steps(extra_steps)
        graph_edges = [e.to_dict() for e in self.get_pipeline_edges(steps)]
        flows: dict[str, ProblemFlowState] = {}
        for prob in contest.problems:
            is_selected = selected_indices is None or prob.index in selected_indices
            prob_dir = contest_dir / sanitize_filename(prob.index, fallback="problem")
            cache_data = (
                load_problem_step_cache(prob_dir, prob)
                if (use_cache and opts.use_cache)
                else {}
            )
            cached_steps: dict[str, Any] = dict(cache_data.get("steps") or {})

            step_records: list[StepRecord] = []
            for step in steps:
                c_info = cached_steps.get(step.key)
                if (
                    use_cache
                    and opts.use_cache
                    and isinstance(c_info, dict)
                    and _is_cached_step_valid(
                        step.key,
                        str(c_info.get("status") or ""),
                        prob_dir,
                        prob,
                        opts,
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
                saved_files=[
                    str(f) for f in (cache_data.get("saved_files") or [])
                ],
                chat_log=chat_entries,
                cycle_count=int(cache_data.get("cycle_count") or 0),
                cycle_history=[
                    dict(item)
                    for item in (cache_data.get("cycle_history") or [])
                    if isinstance(item, dict)
                ],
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

    @staticmethod
    def _reset_downstream_for_cycle(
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
        ]
        for stale in stale_files:
            stale.unlink(missing_ok=True)

        active_branch = (
            "interactive" if is_interactive_problem_dir(prob_dir) else "standard"
        )
        for idx in range(target_idx, len(steps)):
            rec = flow.steps[idx]
            step_def = steps[idx]
            # Keep already-dumped CF submissions and inactive branch steps untouched across cycles.
            if rec.key == "dump_solutions" and rec.status == "done":
                continue
            if step_def.branch and step_def.branch != active_branch:
                continue
            rec.status = "pending"
            rec.detail = ""

    @staticmethod
    def _cached_check_cycle_feedback(
        prob_dir: Path, step_key: str
    ) -> GraphTransition | None:
        """Return a GraphTransition if a cached check/validator summary needs generator/validator repair."""
        if step_key == "interactive_test_ac":
            sum_file = prob_dir / "interactive" / "ac_summary.json"
            if not sum_file.is_file():
                return None
            try:
                data = json.loads(sum_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None
            failed = [
                item
                for item in (data.get("solutions") or [])
                if not item.get("matched")
            ]
            if not failed:
                return None
            names = ", ".join(str(x.get("solution") or "") for x in failed)
            return GraphTransition(
                detail=f"{data.get('matched_count', 0)}/{data.get('checked_count', 0)} AC passed",
                jump_to="interactive_setup",
                reason=f"Interactive AC failed cached validator: {names}",
                feedback={"mode": "ac_failed", "solutions": failed},
            )

        if step_key == "interactive_test_wrong":
            sum_file = prob_dir / "interactive" / "wrong_summary.json"
            if not sum_file.is_file():
                return None
            try:
                data = json.loads(sum_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None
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
                jump_to="interactive_setup",
                reason=f"Wrong solution(s) passed interactive validator (42): {names}",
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
        """Execute a problem's workflow graph, following repair cycle edges up to `max_repair_cycles`."""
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
            if isinstance(c_info, dict) and _is_cached_step_valid(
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
                reconciled.append(
                    existing_rec or StepRecord(key=s.key, label=s.label)
                )
        flow.steps = reconciled
        flow.edges = [e.to_dict() for e in self.get_pipeline_edges(steps)]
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
            server=self.server,
            options=opts,
            flow=flow,
            on_update=emit_prob,
            cycle_count=0,
            max_cycles=max(0, int(opts.max_repair_cycles)),
        )

        key_to_idx = {s.key: i for i, s in enumerate(steps)}
        step_idx = 0
        if force_from_key and force_from_key in key_to_idx:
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
            self._reset_downstream_for_cycle(
                flow.output_dir, steps, flow, target_idx
            )
            # After a cycle triggers, normal cache checks resume per reset.
            force_from_key = None
            save_problem_step_cache(contest.contest_id, flow.output_dir, flow)
            emit_prob()
            return target_idx

        while step_idx < len(steps):
            step = steps[step_idx]
            record = flow.steps[step_idx]

            active_branch = (
                "interactive"
                if is_interactive_problem_dir(flow.output_dir)
                else "standard"
            )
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
                and _is_cached_step_valid(
                    step.key, record.status, flow.output_dir, prob, opts
                )
            ):
                cached_transition = (
                    self._cached_check_cycle_feedback(flow.output_dir, step.key)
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

            post_branch = (
                "interactive"
                if is_interactive_problem_dir(flow.output_dir)
                else "standard"
            )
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

        steps = self.get_pipeline_steps(extra_steps)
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

        # Strict sequential problem-by-problem execution through the workflow graph.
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
