from __future__ import annotations

import datetime as dt
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..bridge import CodeforcesBridgeServer
from ..cf import DetectedContest, DetectedProblem, ParsedTarget
from ..core.errors import SkipStep

STEP_CACHE_FILENAME = "step_cache.json"
CHAT_DETAILS_MARKER = "\n<!--DETAILS-->\n"


@dataclass
class DumpOptions:
    """Configuration flags for problem dumping steps."""

    save_html: bool = True
    save_markdown: bool = True
    save_samples: bool = True
    download_attachments: bool = True
    download_images: bool = True
    enable_dump_standings: bool = True
    use_cache: bool = True
    max_repair_cycles: int = 2


@dataclass(frozen=True)
class PipelineEdge:
    """Directed edge between pipeline step nodes (normal flow, branch, or repair cycle)."""

    source: str
    target: str
    kind: str = "next"  # next | branch | cycle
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
    role: str  # user | step | prompt | thought | model | tool | retry | error
    step_label: str
    text: str
    details: str = ""

    def copy(self) -> ChatEntry:
        return ChatEntry(
            timestamp=self.timestamp,
            role=self.role,
            step_label=self.step_label,
            text=self.text,
            details=self.details,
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
        details: str = "",
        append_to_last: bool = False,
    ) -> None:
        clean_text = text
        clean_details = details
        if not clean_details and CHAT_DETAILS_MARKER in clean_text:
            clean_text, clean_details = clean_text.split(CHAT_DETAILS_MARKER, 1)

        if (
            append_to_last
            and self.chat_log
            and self.chat_log[-1].role == role
            and self.chat_log[-1].step_label == step_label
        ):
            self.chat_log[-1].text += clean_text
            if clean_details:
                self.chat_log[-1].details += clean_details
            return

        stamp = dt.datetime.now().astimezone().strftime("%H:%M:%S")
        self.chat_log.append(
            ChatEntry(
                timestamp=stamp,
                role=role,
                step_label=step_label,
                text=clean_text,
                details=clean_details,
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
        details: str = "",
        append_to_last: bool = False,
        force_emit: bool = False,
    ) -> None:
        label = step_label or self.flow.current_step_label or "Pipeline"
        self.flow.append_chat(
            role, label, text, details=details, append_to_last=append_to_last
        )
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


def resolve_active_branch(prob_dir: Path) -> str:
    """Resolve the active execution branch ('interactive' | 'custom_checker' | 'communication' | 'output_only' | 'standard')."""
    pt_file = prob_dir / "problem_type.json"
    if not pt_file.is_file():
        return "standard"
    try:
        data = json.loads(pt_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "standard"
    ptype = str(data.get("problem_type") or "standard").strip().lower()
    checker = str(data.get("checker_type") or "").strip().lower()
    if ptype == "communication":
        return "communication"
    if ptype == "output_only":
        return "output_only"
    if bool(data.get("is_interactive")) or ptype == "interactive" or checker == "custom_interactor":
        return "interactive"
    if ptype == "custom_checker" or checker == "any_valid_answer":
        return "custom_checker"
    return "standard"


def is_interactive_problem_dir(prob_dir: Path) -> bool:
    """Return True when `problem_type.json` marks the problem as interactive."""
    return resolve_active_branch(prob_dir) == "interactive"


def is_pdf_only_problem_dir(prob_dir: Path) -> bool:
    """Return True when `problem_type.json` indicates `pdf_only` or statement.md is empty with PDFs present."""
    pt_file = prob_dir / "problem_type.json"
    if pt_file.is_file():
        try:
            data = json.loads(pt_file.read_text(encoding="utf-8"))
            if str(data.get("problem_type") or "").strip().lower() == "pdf_only":
                return True
        except (OSError, json.JSONDecodeError):
            pass
    stmt = prob_dir / "statement.md"
    has_stmt = stmt.is_file() and bool(
        stmt.read_text(encoding="utf-8", errors="replace").strip()
    )
    has_pdfs = any(
        root.is_dir() and any(root.glob("*.pdf"))
        for root in (prob_dir / "attachments", prob_dir.parent / "attachments")
    )
    return (not has_stmt) and has_pdfs


__all__ = [
    "CHAT_DETAILS_MARKER",
    "STEP_CACHE_FILENAME",
    "ChatEntry",
    "DumpOptions",
    "GraphTransition",
    "PipelineEdge",
    "PipelineStep",
    "ProblemContext",
    "ProblemFlowState",
    "SkipStep",
    "StepRecord",
    "is_interactive_problem_dir",
    "is_pdf_only_problem_dir",
    "resolve_active_branch",
]
