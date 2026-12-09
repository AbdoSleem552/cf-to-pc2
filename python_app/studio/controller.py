"""Framework-agnostic StudioController, reactive store, and async bridge runtime."""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import logging
import os
import queue
import threading
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, Literal

from ai_bridge.backends import list_google_models, test_model_profile
from ai_bridge.models import ApiKeyEntry, ModelProfile
from pc2_bridge.runner import verify_pc2_contest_load

from .ai_agent import chat_with_ai_about_problem
from .cf_parser import DetectedContest, DetectedProblem
from .config import (
    CONFIG_PATH,
    DUMP_OPTION_CONFIG_FIELDS,
    PIPELINE_NODE_CONFIG_FIELDS,
    REPO_ROOT,
    AppConfig,
    load_config,
    remove_api_key,
    remove_model_profile,
    resolve_active_model_profile,
    save_config,
    set_first_api_key,
    upsert_api_key,
    upsert_model_profile,
)
from .dumper import (
    DEFAULT_STEPS,
    ContestDumper,
    DumpOptions,
    ProblemFlowState,
    SkipStep,
    StepRecord,
    clear_contest_step_cache,
    resolve_active_branch,
    save_problem_step_cache,
)
from .models import BridgeError
from .pipeline import is_step_valid_for_branch
from .problem_db import ProblemDatabase, ProblemDBEntry, add_problem_from_url_to_db
from .server import CodeforcesBridgeServer
from .services import (
    PipelineRunConfig,
    build_fallback_pipeline_steps,
    build_pipeline_steps,
    build_single_step_spec,
    ensure_problem_dir_seeded,
    save_contest_problems_to_db,
)
from .solutions_dumper import SolutionDumpConfig, SolutionFetcher

logger = logging.getLogger("cf_bridge.studio")

StageName = Literal["import", "workbench", "export", "system"]
SystemSubtab = Literal["models", "credentials", "settings"]


class TaskCancelledError(RuntimeError):
    """Raised when the user stops a running background task."""


class AsyncBridgeRuntime:
    """Runs `CodeforcesBridgeServer` & background coroutines and queues UI callbacks."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self.server = CodeforcesBridgeServer(host=host, port=port)
        self.dumper = ContestDumper(self.server)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._startup_error: Exception | None = None
        self._active_future: concurrent.futures.Future[Any] | None = None
        self._ui_queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        if self._thread.is_alive():
            return
        self._thread.start()
        self._ready.wait(timeout=5.0)
        if self._startup_error is not None:
            raise self._startup_error

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self.server.start())
        except OSError as exc:
            self._startup_error = exc
            self._ready.set()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(self.server.stop())
            except RuntimeError as exc:
                logger.debug("Loop stop error: %s", exc)
            loop.close()

    def enqueue_ui(self, fn: Callable[[], None]) -> None:
        self._ui_queue.put(fn)

    def drain_ui_events(self, max_events: int = 200) -> int:
        processed = 0
        while processed < max_events:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                logger.exception("UI callback failed")
            processed += 1
        return processed

    def submit(
        self,
        coro: Coroutine[Any, Any, Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        if self._loop is None:
            on_error(RuntimeError("Background asyncio loop is not running."))
            return
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        self._active_future = fut

        def _done(done_fut: Any) -> None:
            if self._active_future is done_fut:
                self._active_future = None
            try:
                res = done_fut.result()
                self.enqueue_ui(functools.partial(on_success, res))
            except (concurrent.futures.CancelledError, asyncio.CancelledError):
                self.enqueue_ui(
                    functools.partial(on_error, TaskCancelledError("Stopped by user."))
                )
            except (
                BridgeError,
                SkipStep,
                ValueError,
                OSError,
                RuntimeError,
                LookupError,
            ) as exc:
                self.enqueue_ui(functools.partial(on_error, exc))

        fut.add_done_callback(_done)

    def cancel_active(self) -> bool:
        fut = self._active_future
        if fut is None or fut.done():
            return False
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(fut.cancel)
        else:
            fut.cancel()
        return True

    def stop(self) -> None:
        self.cancel_active()
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)


def open_path_in_os(target: Path) -> None:
    """Open a local folder or file using the OS default handler (Win/macOS/Linux)."""
    import subprocess
    import sys

    resolved = target.resolve()
    if os.name == "nt":
        os.startfile(str(resolved))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(resolved)])
    else:
        subprocess.Popen(["xdg-open", str(resolved)])


class StudioController:
    """Reactive store + orchestrator decoupled from Dear PyGui widgets."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        default_output_dir: Path | None = None,
        config_path: Path | None = None,
        start_server: bool = True,
    ) -> None:
        self.config_path = config_path or CONFIG_PATH
        self.config: AppConfig = load_config(self.config_path)

        eff_host = self.config.bridge_host or host
        eff_port = port if port == 0 else (self.config.bridge_port or port)
        self.runtime = AsyncBridgeRuntime(host=eff_host, port=eff_port)
        self.solution_fetcher = SolutionFetcher(self.runtime.server)

        raw_out = str(
            default_output_dir or self.config.output_dir or (REPO_ROOT / "dumps")
        ).strip()
        p_out = Path(raw_out)
        self.output_dir: Path = p_out if p_out.is_absolute() else (REPO_ROOT / p_out)

        raw_db = str(self.config.problem_db_dir or "problems_db").strip() or "problems_db"
        p_db = Path(raw_db)
        if default_output_dir is not None and self.config_path != CONFIG_PATH:
            p_db = default_output_dir / "problems_db"
        elif not p_db.is_absolute():
            p_db = REPO_ROOT / p_db
        self.problem_db = ProblemDatabase(p_db)

        self.active_stage: StageName = "import"
        self.system_subtab: SystemSubtab = "models"
        self.busy: bool = False
        self.busy_text: str = "Ready"
        self.progress: float = 0.0
        self.extension_connected: bool = False

        self.current_contest: DetectedContest | None = None
        self.selected_indices: set[str] = set()
        self.active_problem_index: str | None = None
        self.selected_step_key: str = "detect_type"
        self.problem_flows: dict[str, ProblemFlowState] = {}
        self.last_dump_dir: Path | None = None
        self.user_hints: str = ""

        self.db_selected_order: list[str] = []
        self.last_export_root: Path | None = None
        self.last_cdp_config_dir: Path | None = None
        self.export_busy: bool = False
        self.export_op: str = ""
        self.export_progress: float = 0.0
        self.export_status_text: str = (
            "Select problems from the library to build a PC^2 CDP."
        )
        self.export_status_level: str = "muted"

        self.discovered_google_models: dict[str, dict[str, Any]] = {}
        self._listeners: dict[str, list[Callable[[Any], None]]] = {}

        if start_server:
            self.runtime.start()

    # ── Event Bus ──────────────────────────────────────────────────────────────

    def subscribe(self, topic: str, callback: Callable[[Any], None]) -> None:
        self._listeners.setdefault(topic, []).append(callback)

    def emit(self, topic: str, payload: Any = None) -> None:
        for cb in list(self._listeners.get(topic, ())):
            try:
                cb(payload)
            except Exception:
                logger.exception("Listener error on topic %r", topic)

    def notify(self, title: str, message: str, *, level: str = "info") -> None:
        self.emit("toast", {"title": title, "message": message, "level": level})

    def poll_tick(self) -> None:
        """Pump UI callbacks queued by background asyncio tasks and monitor extension."""
        self.runtime.drain_ui_events()
        conn = self.runtime.server.is_connected
        if conn != self.extension_connected:
            self.extension_connected = conn
            self.emit("connection", conn)

    def stop(self) -> None:
        self.runtime.stop()

    # ── Computed Config Helpers ────────────────────────────────────────────────

    def active_profile(self) -> ModelProfile:
        return resolve_active_model_profile(config_path=self.config_path)

    def selected_model_ref(self) -> str:
        return self.config.active_model_profile or self.config.gemini_model

    def dump_options(self) -> DumpOptions:
        return DumpOptions(
            save_html=self.config.save_html,
            save_markdown=self.config.save_markdown,
            save_samples=self.config.save_samples,
            download_attachments=self.config.download_attachments,
            download_images=self.config.download_images,
            use_cache=self.config.use_cache,
        )

    def solution_config(self) -> SolutionDumpConfig:
        langs = [
            tok.strip()
            for tok in self.config.solution_languages.split(",")
            if tok.strip()
        ] or None
        return SolutionDumpConfig(
            ac_count=self.config.solutions_ac_count,
            wa_count=self.config.solutions_wa_count,
            tle_count=self.config.solutions_tle_count,
            re_count=self.config.solutions_re_count,
            languages=langs,
            request_delay_s=self.config.solutions_request_delay_s
            if hasattr(self.config, "solutions_request_delay_s")
            else 1.2,
        )

    def pc2_override_path(self) -> Path | None:
        raw = self.config.pc2_dir.strip()
        if not raw:
            return None
        p = Path(raw)
        return p if p.is_absolute() else (REPO_ROOT / p)

    def serialize_output_dir(self) -> str:
        try:
            rel = self.output_dir.resolve().relative_to(REPO_ROOT.resolve())
            return rel.as_posix() or "dumps"
        except ValueError:
            return str(self.output_dir)

    def pipeline_run_config(self) -> PipelineRunConfig:
        return PipelineRunConfig(
            model_ref=self.selected_model_ref(),
            pc2_dir=self.pc2_override_path(),
            max_ac=self.config.max_ac_for_verify,
            solution_config=self.solution_config(),
            solution_fetcher=self.solution_fetcher,
            bridge_server=self.runtime.server,
            enable_ai_detect_type=self.config.enable_ai_detect_type,
            enable_pdf_extract=self.config.enable_pdf_extract,
            enable_ai_generate_tests=self.config.enable_ai_generate_tests,
            enable_dump_solutions=self.config.enable_dump_solutions,
            enable_run_ac_pc2=self.config.enable_run_ac_pc2,
            enable_verify_outputs=self.config.enable_verify_outputs,
            enable_check_wa=self.config.enable_check_wa,
            enable_check_tle=self.config.enable_check_tle,
            enable_check_re=self.config.enable_check_re,
            enable_custom_checker_pipeline=self.config.enable_custom_checker_pipeline,
            enable_interactive_pipeline=self.config.enable_interactive_pipeline,
            enable_communication_pipeline=self.config.enable_communication_pipeline,
            enable_output_only_pipeline=self.config.enable_output_only_pipeline,
        )

    def persist_config(self) -> Path:
        self.config.output_dir = self.serialize_output_dir()
        path = save_config(self.config, self.config_path)
        self.emit("config", self.config)
        return path

    def set_stage(self, stage: StageName) -> None:
        if stage not in {"import", "workbench", "export", "system"}:
            return
        if self.active_stage != stage:
            self.active_stage = stage
            self.emit("stage", stage)

    def open_system_tab(self, subtab: SystemSubtab) -> None:
        if subtab not in {"models", "credentials", "settings"}:
            return
        self.system_subtab = subtab
        if self.active_stage != "system":
            self.active_stage = "system"
        self.emit("stage", "system")
        self.emit("system_subtab", subtab)

    def set_busy(self, busy: bool, text: str, progress: float | None = None) -> None:
        self.busy = busy
        self.busy_text = text
        if progress is not None:
            self.progress = progress
        self.emit("status", {"busy": busy, "text": text, "progress": self.progress})

    # ── Stage 1: Import & Detection ────────────────────────────────────────────

    def detect_contest(self, raw_input: str, kind: str = "Auto") -> None:
        if self.busy:
            return
        cleaned = raw_input.strip()
        if not cleaned:
            self.notify("Missing Input", "Enter a Contest ID, Gym ID, or URL.", level="warn")
            return
        if not self.runtime.server.is_connected:
            self.notify(
                "Extension Not Connected",
                "Connect the Codeforces Chrome extension before detecting.",
                level="warn",
            )
            return

        explicit_kind = None if kind == "Auto" else kind.lower()
        self.set_busy(True, "Detecting contest & parsing problems...", 0.0)

        def _ok(contest: DetectedContest) -> None:
            self.apply_detected_contest(contest)
            self.set_busy(False, f"Detected {len(contest.problems)} problem(s)", 1.0)
            self.notify(
                "Contest Loaded",
                f"Detected {len(contest.problems)} problem(s) in {contest.title}.",
                level="info",
            )

        def _err(exc: Exception) -> None:
            self.set_busy(False, f"Detection failed: {exc}", 0.0)
            self.notify("Detection Failed", str(exc), level="error")

        self.runtime.submit(
            self.runtime.dumper.detect_contest(
                cleaned, kind_hint=explicit_kind or "auto", fetch_statements=True
            ),
            _ok,
            _err,
        )

    def grab_active_tab(self) -> None:
        if self.busy:
            return
        if not self.runtime.server.is_connected:
            self.notify(
                "Extension Not Connected",
                "Load and enable the Chrome extension first.",
                level="warn",
            )
            return
        self.set_busy(True, "Reading active Codeforces tab...")

        def _ok(info: dict[str, Any]) -> None:
            self.set_busy(False, "Ready")
            tab_url = str(info.get("url") or "")
            if tab_url and (
                "/contest/" in tab_url
                or "/gym/" in tab_url
                or "/problemset/problem/" in tab_url
            ):
                self.emit("grabbed_url", tab_url)
                self.detect_contest(tab_url, kind="Auto")
            else:
                self.notify(
                    "Active Codeforces Tab",
                    f"Active CF tab is:\n{tab_url or '(none)'}\n\nOpen a contest or problem page in Chrome.",
                    level="info",
                )

        def _err(exc: Exception) -> None:
            self.set_busy(False, f"Error: {exc}")
            self.notify("Tab Read Failed", str(exc), level="error")

        self.runtime.submit(self.runtime.server.get_page_info(), _ok, _err)

    def apply_detected_contest(self, contest: DetectedContest) -> None:
        self.current_contest = contest
        self.selected_indices = {p.index for p in contest.problems}
        self.active_problem_index = contest.problems[0].index if contest.problems else None
        self.rebuild_flows()
        self.emit("contest", contest)

    def rebuild_flows(self) -> None:
        if not self.current_contest:
            return
        self.problem_flows = self.runtime.dumper.build_initial_flows(
            self.current_contest,
            self.output_dir,
            selected_indices=self.selected_indices,
            extra_steps=build_pipeline_steps(self.pipeline_run_config()),
            options=self.dump_options(),
            use_cache=self.config.use_cache,
        )
        self.emit("flows_rebuilt", self.problem_flows)

    def toggle_problem_selected(self, index: str, selected: bool | None = None) -> None:
        if selected is None:
            if index in self.selected_indices:
                self.selected_indices.remove(index)
            else:
                self.selected_indices.add(index)
        elif selected:
            self.selected_indices.add(index)
        else:
            self.selected_indices.discard(index)
        self.emit("contest", self.current_contest)

    def select_all_problems(self, select_all: bool) -> None:
        if not self.current_contest:
            return
        if select_all:
            self.selected_indices = {p.index for p in self.current_contest.problems}
        else:
            self.selected_indices.clear()
        self.emit("contest", self.current_contest)

    def open_problem_in_workbench(self, index: str) -> None:
        if not self.current_contest:
            return
        if index not in self.problem_flows:
            return
        self.active_problem_index = index
        self.set_stage("workbench")
        self.emit("active_problem", index)

    def dump_selected_contest(self) -> None:
        if self.busy or not self.current_contest:
            return
        if not self.selected_indices and not (
            self.config.download_attachments and self.current_contest.attachments
        ):
            self.notify("No Selection", "Select at least one problem to dump.", level="warn")
            return
        if not self.runtime.server.is_connected:
            self.notify(
                "Extension Not Connected",
                "Connect the Chrome extension before dumping.",
                level="warn",
            )
            return

        self.set_busy(True, "Running dump pipeline...", 0.0)

        def _on_progress(msg: str, done: int, total: int) -> None:
            pct = done / max(1, total)
            self.runtime.enqueue_ui(
                functools.partial(self.set_busy, True, msg, pct)
            )

        def _on_prob_upd(idx: str, flow: ProblemFlowState) -> None:
            snap = flow.copy()
            self.runtime.enqueue_ui(
                functools.partial(self._apply_flow_snapshot, idx, snap)
            )

        extra = build_pipeline_steps(self.pipeline_run_config())
        coro = self.runtime.dumper.dump_contest(
            self.current_contest,
            self.output_dir,
            selected_indices=set(self.selected_indices),
            options=self.dump_options(),
            extra_steps=extra,
            on_progress=_on_progress,
            on_problem_update=_on_prob_upd,
        )

        def _ok(dump_path: Path) -> None:
            self.last_dump_dir = dump_path
            self.set_busy(False, f"Saved to {dump_path}", 1.0)
            self.notify("Dump Complete", f"Saved contest to:\n{dump_path}", level="info")

        def _err(exc: Exception) -> None:
            self.set_busy(False, f"Dump stopped: {exc}", 0.0)
            self.notify("Dump Error", str(exc), level="error")

        self.runtime.submit(coro, _ok, _err)

    # ── Stage 2: Workbench (Flow, Steps, AI Chat) ──────────────────────────────

    def _apply_flow_snapshot(self, index: str, flow: ProblemFlowState) -> None:
        self.problem_flows[index] = flow
        self.emit("flow_updated", index)

    def ensure_active_problem_seeded(self, index: str) -> tuple[DetectedProblem, ProblemFlowState, Path] | None:
        if not self.current_contest:
            return None
        prob = next((p for p in self.current_contest.problems if p.index == index), None)
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return None
        prob_dir = ensure_problem_dir_seeded(
            self.current_contest, prob, flow, self.runtime.dumper, self.output_dir
        )
        return prob, flow, prob_dir

    def run_problem_graph(
        self, index: str, *, force_from_key: str | None = None
    ) -> bool:
        if self.busy:
            self.notify("Busy", "Wait for the current task to finish.", level="warn")
            return False
        seeded = self.ensure_active_problem_seeded(index)
        if seeded is None or self.current_contest is None:
            return False
        contest = self.current_contest
        prob, flow, prob_dir = seeded
        cfg = self.pipeline_run_config()
        extra = build_pipeline_steps(cfg) or build_fallback_pipeline_steps(cfg, prob_dir)
        steps = [*DEFAULT_STEPS, *extra]

        if force_from_key:
            branch = resolve_active_branch(prob_dir)
            valid, reason = is_step_valid_for_branch(force_from_key, branch, steps)
            if not valid:
                self.notify("Invalid Start Step", reason, level="warn")
                return False

        contest_dir = self.runtime.dumper.contest_output_dir(contest, self.output_dir)
        msg = (
            f"[{index}] Running from {force_from_key}..."
            if force_from_key
            else f"[{index}] Running workflow pipeline..."
        )
        self.set_busy(True, msg)

        def _on_prog(text: str) -> None:
            self.runtime.enqueue_ui(functools.partial(self.set_busy, True, text))

        def _on_upd(p_idx: str, p_flow: ProblemFlowState) -> None:
            snap = p_flow.copy()
            self.runtime.enqueue_ui(
                functools.partial(self._apply_flow_snapshot, p_idx, snap)
            )

        coro = self.runtime.dumper.run_problem_steps(
            contest,
            prob,
            flow,
            steps,
            contest_dir=contest_dir,
            options=self.dump_options(),
            force_from_key=force_from_key,
            on_progress=_on_prog,
            on_problem_update=_on_upd,
        )

        def _ok(done_flow: ProblemFlowState) -> None:
            self._apply_flow_snapshot(index, done_flow.copy())
            self.set_busy(False, f"[{index}] {done_flow.current_step_label}", 1.0)

        def _err(exc: Exception) -> None:
            if isinstance(exc, TaskCancelledError):
                self._apply_flow_snapshot(index, flow.copy())
                self.set_busy(False, f"[{index}] Stopped", 0.0)
                return
            self.set_busy(False, f"[{index}] Pipeline failed", 0.0)
            self.notify("Pipeline Error", str(exc), level="error")

        self.runtime.submit(coro, _ok, _err)
        return True

    def run_single_step(self, index: str, step_key: str) -> bool:
        if self.busy:
            self.notify("Busy", "Wait for the current task to finish.", level="warn")
            return False
        seeded = self.ensure_active_problem_seeded(index)
        if seeded is None or self.current_contest is None:
            return False
        contest = self.current_contest
        _prob, flow, prob_dir = seeded
        spec = build_single_step_spec(
            step_key,
            contest=contest,
            index=index,
            cfg=self.pipeline_run_config(),
            user_hints=self.user_hints if step_key in {"generate_tests", "update_generator"} else "",
        )
        if spec is None:
            return False
        if spec.require_extension and not self.runtime.server.is_connected:
            self.notify(
                "Extension Not Connected",
                f"Connect the Chrome extension before running '{spec.step_label}'.",
                level="warn",
            )
            return False

        self.set_busy(True, f"[{index}] {spec.step_label}...")
        step_rec = next((s for s in flow.steps if s.key == spec.step_key), None)
        if step_rec is None:
            step_rec = StepRecord(key=spec.step_key, label=spec.step_label)
            flow.steps.append(step_rec)
        step_rec.status = "running"
        step_rec.detail = ""
        flow.overall_status = "running"
        flow.current_step_label = spec.step_label
        self.emit("flow_updated", index)

        def _on_chat(role: str, text: str, append: bool) -> None:
            self.runtime.enqueue_ui(
                functools.partial(
                    self._append_chat_message,
                    index,
                    flow,
                    role,
                    text,
                    append,
                    step_label=spec.step_label,
                )
            )

        def _ok(result: dict[str, Any]) -> None:
            detail = spec.finish_handler(result, flow)
            step_rec.status = "done"
            step_rec.detail = detail
            flow.overall_status = "done"
            flow.current_step_label = f"{spec.step_label} complete"
            flow.error = None
            save_problem_step_cache(contest.contest_id, prob_dir, flow)
            self._apply_flow_snapshot(index, flow.copy())
            self.set_busy(False, f"[{index}] {spec.step_label} done", 1.0)

        def _err(exc: Exception) -> None:
            if isinstance(exc, SkipStep):
                step_rec.status = "skipped"
                step_rec.detail = str(exc)
                flow.overall_status = "done"
                flow.current_step_label = str(exc)
                save_problem_step_cache(contest.contest_id, prob_dir, flow)
                self._apply_flow_snapshot(index, flow.copy())
                self.set_busy(False, f"[{index}] {spec.step_label} skipped")
                return
            if isinstance(exc, TaskCancelledError):
                step_rec.status = "failed"
                step_rec.detail = "Stopped by user"
                flow.overall_status = "failed"
                flow.current_step_label = f"{spec.step_label} stopped"
                self._apply_flow_snapshot(index, flow.copy())
                self.set_busy(False, f"[{index}] Stopped")
                return
            step_rec.status = "failed"
            step_rec.detail = str(exc)
            flow.overall_status = "failed"
            flow.current_step_label = f"{spec.step_label} failed"
            flow.error = str(exc)
            save_problem_step_cache(contest.contest_id, prob_dir, flow)
            self._apply_flow_snapshot(index, flow.copy())
            self.set_busy(False, f"[{index}] {spec.step_label} failed")
            self.notify(f"{spec.step_label} Error", str(exc), level="error")

        self.runtime.submit(spec.coro_factory(prob_dir, _on_chat), _ok, _err)
        return True

    def stop_active_task(self) -> bool:
        cancelled = self.runtime.cancel_active()
        if cancelled:
            self.set_busy(True, "Stopping...")
        return cancelled

    def _append_chat_message(
        self,
        index: str,
        flow: ProblemFlowState,
        role: str,
        text: str,
        append: bool,
        *,
        step_label: str = "",
    ) -> None:
        live_flow = self.problem_flows.get(index, flow)
        live_flow.append_chat(role, step_label, text, append_to_last=append)
        self.emit("chat_updated", index)

    def send_chat_message(
        self,
        index: str,
        message: str,
        *,
        include_context: set[str] | None = None,
    ) -> bool:
        if self.busy:
            self.notify("Busy", "Wait for the current AI task to finish.", level="warn")
            return False
        seeded = self.ensure_active_problem_seeded(index)
        if seeded is None or self.current_contest is None:
            self.notify(
                "No Problem Selected",
                "Import a contest and select a problem first before sending a message.",
                level="warn",
            )
            return False
        contest = self.current_contest
        _prob, flow, prob_dir = seeded
        clean = message.strip()
        if not clean:
            return False

        history: list[tuple[str, str]] = [
            (entry.role, entry.text)
            for entry in flow.chat_log[-10:]
            if entry.role in {"user", "model"} and entry.text.strip()
        ]
        ctx_list = ", ".join(sorted(include_context)) if include_context else "none"
        user_details = (
            f"Model: {self.selected_model_ref()}\n"
            f"Attached Context: {ctx_list}\n\n"
            f"=== My Message ===\n{clean}"
        )
        flow.append_chat("user", "Chat", clean, details=user_details)
        self.emit("chat_updated", index)
        self.set_busy(True, f"[{index}] Asking {self.selected_model_ref()}...")

        def _on_chat(role: str, text: str, append: bool) -> None:
            self.runtime.enqueue_ui(
                functools.partial(
                    self._append_chat_message,
                    index,
                    flow,
                    role,
                    text,
                    append,
                    step_label="Chat",
                )
            )

        coro = chat_with_ai_about_problem(
            prob_dir,
            clean,
            context_keys=include_context,
            history=history or None,
            model=self.selected_model_ref(),
            config_path=self.config_path,
            bridge_server=self.runtime.server,
            on_chat_event=_on_chat,
        )

        def _ok(_reply: dict[str, Any]) -> None:
            save_problem_step_cache(contest.contest_id, prob_dir, flow)
            self.emit("chat_updated", index)
            self.set_busy(False, f"[{index}] Reply received")

        def _err(exc: Exception) -> None:
            if isinstance(exc, TaskCancelledError):
                self._append_chat_message(index, flow, "retry", "Stopped by user.", False, step_label="Chat")
                self.set_busy(False, f"[{index}] Chat stopped")
                return
            self._append_chat_message(index, flow, "error", str(exc), False, step_label="Chat")
            self.set_busy(False, f"[{index}] Chat failed")

        self.runtime.submit(coro, _ok, _err)
        return True

    def clear_problem_chat(self, index: str) -> None:
        flow = self.problem_flows.get(index)
        if flow is None:
            return
        flow.chat_log.clear()
        if self.current_contest and flow.output_dir is not None:
            save_problem_step_cache(self.current_contest.contest_id, flow.output_dir, flow)
        self.emit("chat_updated", index)

    def clear_problem_cache(self) -> None:
        if self.current_contest is not None:
            clear_contest_step_cache(self.current_contest.contest_id, self.output_dir)
        elif self.output_dir.is_dir():
            for cache_file in self.output_dir.rglob("step_cache.json"):
                cache_file.unlink(missing_ok=True)
        self.rebuild_flows()
        self.notify("Cache Cleared", "Removed saved step caches in output folder.", level="info")

    # ── Stage 3: Problem DB & PC² Contest Export ───────────────────────────────

    def save_contest_to_db(self, *, use_selected_only: bool = True) -> list[ProblemDBEntry]:
        if not self.current_contest:
            self.notify(
                "No Contest Loaded",
                "Import a contest or add a problem by URL first.",
                level="warn",
            )
            return []
        saved = save_contest_problems_to_db(
            self.current_contest,
            self.problem_flows,
            self.runtime.dumper,
            self.output_dir,
            self.problem_db,
            selected_indices=self.selected_indices,
            active_index=self.active_problem_index,
            use_selected_only=use_selected_only,
        )
        if saved:
            for entry in saved:
                if entry.id not in self.db_selected_order:
                    self.db_selected_order.append(entry.id)
            self.emit("db", self.problem_db.list_entries())
            ready = sum(1 for e in saved if e.pc2_ready)
            self.notify(
                "Saved to Problem DB",
                f"Saved {len(saved)} problem(s) ({ready} PC^2 ready).",
                level="info",
            )
        return saved

    def toggle_db_entry_in_contest(self, entry_id: str) -> None:
        if entry_id in self.db_selected_order:
            self.db_selected_order.remove(entry_id)
        else:
            self.db_selected_order.append(entry_id)
        self.emit("db", self.problem_db.list_entries())

    def move_db_selected(self, entry_id: str, delta: int) -> None:
        if entry_id not in self.db_selected_order:
            return
        idx = self.db_selected_order.index(entry_id)
        new_idx = idx + delta
        if 0 <= new_idx < len(self.db_selected_order):
            self.db_selected_order[idx], self.db_selected_order[new_idx] = (
                self.db_selected_order[new_idx],
                self.db_selected_order[idx],
            )
            self.emit("db", self.problem_db.list_entries())

    def clear_db_selected(self) -> None:
        self.db_selected_order.clear()
        self.emit("db", self.problem_db.list_entries())

    def remove_db_entry(self, entry_id: str) -> bool:
        removed = self.problem_db.remove_entry(entry_id)
        if removed:
            if entry_id in self.db_selected_order:
                self.db_selected_order.remove(entry_id)
            self.emit("db", self.problem_db.list_entries())
        return removed

    def import_dumps_to_db(self) -> int:
        added = self.problem_db.import_from_dumps_dir(self.output_dir)
        self.emit("db", self.problem_db.list_entries())
        self.notify("DB Refreshed", f"Imported {len(added)} problem(s) from dumps.", level="info")
        return len(added)

    def add_local_problem_dir_to_db(self, folder: Path) -> ProblemDBEntry | None:
        try:
            entry = self.problem_db.add_from_problem_dir(folder)
        except (ValueError, FileNotFoundError, OSError) as exc:
            self.notify("Import Failed", str(exc), level="error")
            return None
        if entry.id not in self.db_selected_order:
            self.db_selected_order.append(entry.id)
        self.emit("db", self.problem_db.list_entries())
        return entry

    def add_url_problem_to_db(
        self,
        url: str,
        *,
        run_setup: bool = False,
    ) -> None:
        if self.busy:
            return
        clean_url = url.strip()
        if not clean_url:
            self.notify("Missing URL", "Paste a Codeforces problem URL first.", level="warn")
            return
        if not self.runtime.server.is_connected:
            self.notify(
                "Extension Not Connected",
                "Connect the Chrome extension before importing a problem URL.",
                level="warn",
            )
            return

        self.set_busy(True, f"Importing problem from {clean_url[:48]}...")

        def _on_log(msg: str) -> None:
            self.runtime.enqueue_ui(functools.partial(self.set_busy, True, msg))

        def _on_upd(idx: str, fl: ProblemFlowState) -> None:
            snap = fl.copy()
            self.runtime.enqueue_ui(
                functools.partial(self._apply_flow_snapshot, idx, snap)
            )

        extra = build_pipeline_steps(self.pipeline_run_config()) if run_setup else []
        coro = add_problem_from_url_to_db(
            self.runtime.dumper,
            self.problem_db,
            clean_url,
            work_output_dir=self.output_dir,
            extra_steps=extra,
            options=self.dump_options(),
            on_progress=_on_log,
            on_problem_update=_on_upd,
        )

        def _ok(entry: ProblemDBEntry) -> None:
            if entry.id not in self.db_selected_order:
                self.db_selected_order.append(entry.id)
            self.emit("db", self.problem_db.list_entries())
            self.set_busy(False, f"Added {entry.title} to Problem DB", 1.0)
            self.notify(
                "Problem Imported",
                f"Saved '{entry.title}' (PC^2 ready: {entry.pc2_ready}).",
                level="info",
            )

        def _err(exc: Exception) -> None:
            self.set_busy(False, f"Import failed: {exc}", 0.0)
            self.notify("Import Failed", str(exc), level="error")

        self.runtime.submit(coro, _ok, _err)

    def _emit_export_progress(
        self,
        progress: float,
        status_text: str,
        *,
        busy: bool,
        op: str = "",
        level: str = "active",
    ) -> None:
        self.export_busy = busy
        self.export_op = op
        self.export_progress = max(0.0, min(1.0, float(progress)))
        self.export_status_text = status_text
        self.export_status_level = level
        first_line = status_text.splitlines()[0] if status_text else "Ready"
        self.set_busy(busy, first_line, self.export_progress)
        self.emit(
            "export_progress",
            {
                "busy": self.export_busy,
                "op": self.export_op,
                "progress": self.export_progress,
                "text": self.export_status_text,
                "level": self.export_status_level,
            },
        )

    def build_pc2_contest_export(
        self,
        export_dir: Path,
        *,
        contest_name: str,
        short_name: str,
        duration: str = "5:00:00",
        team_count: int = 20,
        judge_count: int = 5,
        include_submissions: bool = True,
        create_zip: bool = True,
        on_progress: Callable[[float, str], None] | None = None,
    ) -> dict[str, Any]:
        res = self.problem_db.build_pc2_contest(
            list(self.db_selected_order),
            export_dir,
            contest_name=contest_name.strip() or "Custom PC^2 Contest",
            short_name=short_name.strip() or "CFPC2",
            duration=duration.strip() or "5:00:00",
            team_count=max(1, team_count),
            judge_count=max(1, judge_count),
            include_submissions=include_submissions,
            create_zip=create_zip,
            on_progress=on_progress,
        )
        self.last_export_root = export_dir
        self.last_cdp_config_dir = Path(res["config_dir"])
        self.emit("export_ready", res)
        return res

    def start_build_pc2_contest_export(
        self,
        export_dir: Path,
        *,
        contest_name: str,
        short_name: str,
        duration: str = "5:00:00",
        team_count: int = 20,
        judge_count: int = 5,
        include_submissions: bool = True,
        create_zip: bool = True,
        on_done: Callable[[dict[str, Any]], None] | None = None,
        on_fail: Callable[[Exception], None] | None = None,
    ) -> None:
        if self.busy:
            return
        entry_ids = list(self.db_selected_order)
        if not entry_ids:
            self.notify(
                "No Problems Selected",
                "Select one or more PC^2-ready problems from the library.",
                level="warn",
            )
            return

        self._emit_export_progress(
            0.02,
            f"Building PC^2 CDP for {len(entry_ids)} problem(s)...",
            busy=True,
            op="build",
            level="active",
        )

        def _on_prog(pct: float, msg: str) -> None:
            self.runtime.enqueue_ui(
                functools.partial(
                    self._emit_export_progress,
                    pct,
                    msg,
                    busy=True,
                    op="build",
                    level="active",
                )
            )

        coro = asyncio.to_thread(
            self.problem_db.build_pc2_contest,
            entry_ids,
            export_dir,
            contest_name=contest_name.strip() or "Custom PC^2 Contest",
            short_name=short_name.strip() or "CFPC2",
            duration=duration.strip() or "5:00:00",
            team_count=max(1, team_count),
            judge_count=max(1, judge_count),
            include_submissions=include_submissions,
            create_zip=create_zip,
            on_progress=_on_prog,
        )

        def _ok(res: dict[str, Any]) -> None:
            self.last_export_root = export_dir
            self.last_cdp_config_dir = Path(res["config_dir"])
            zip_note = f"\nZIP: {res['zip_path']}" if res.get("zip_path") else ""
            summary = (
                f"Generated {res['problem_count']} problem(s) in {res['config_dir']}{zip_note}\n"
                f"Import via: pc2server --load \"{res['config_dir']}\""
            )
            self._emit_export_progress(
                1.0,
                summary,
                busy=False,
                op="build",
                level="success",
            )
            self.emit("export_ready", res)
            self.notify(
                "PC^2 Contest Built",
                f"Exported {res['problem_count']} problem(s) cleanly.",
                level="info",
            )
            if on_done is not None:
                on_done(res)

        def _err(exc: Exception) -> None:
            self._emit_export_progress(
                0.0,
                f"Error: {exc}",
                busy=False,
                op="build",
                level="error",
            )
            self.notify("Generate Contest Error", str(exc), level="error")
            if on_fail is not None:
                on_fail(exc)

        self.runtime.submit(coro, _ok, _err)

    def verify_last_pc2_contest(self) -> None:
        if self.busy:
            return
        if self.last_cdp_config_dir is None or not self.last_cdp_config_dir.is_dir():
            self.notify("Build CDP First", "Build the PC^2 CDP before verifying.", level="warn")
            return
        cdp_dir = self.last_cdp_config_dir
        self._emit_export_progress(
            0.05,
            "Starting PC^2 Server & checking contest load...",
            busy=True,
            op="verify",
            level="active",
        )

        def _on_prog(pct: float, msg: str) -> None:
            self.runtime.enqueue_ui(
                functools.partial(
                    self._emit_export_progress,
                    pct,
                    msg,
                    busy=True,
                    op="verify",
                    level="active",
                )
            )

        def _on_log(msg: str) -> None:
            self.runtime.enqueue_ui(functools.partial(self.set_busy, True, msg, self.export_progress))

        coro = asyncio.to_thread(
            verify_pc2_contest_load,
            cdp_dir,
            pc2_dir=self.pc2_override_path(),
            config_path=self.config_path,
            on_log=_on_log,
            on_progress=_on_prog,
        )

        def _ok(problems: list[str]) -> None:
            joined = ", ".join(problems) if problems else "(none listed)"
            self._emit_export_progress(
                1.0,
                f"Verified in PC^2 Server ({len(problems)} problem(s)): {joined}",
                busy=False,
                op="verify",
                level="success",
            )
            self.notify(
                "PC^2 Verification Complete",
                f"PC^2 Server loaded {len(problems)} problem(s): {joined}",
                level="info",
            )

        def _err(exc: Exception) -> None:
            self._emit_export_progress(
                0.0,
                f"PC^2 verify failed: {exc}",
                busy=False,
                op="verify",
                level="error",
            )
            self.notify("PC^2 Verification Failed", str(exc), level="error")

        self.runtime.submit(coro, _ok, _err)

    # ── Stage 4: System (Models & Settings) ────────────────────────────────────

    def save_model_profile(
        self, profile: ModelProfile, *, activate: bool = True
    ) -> ModelProfile:
        upsert_model_profile(self.config, profile, set_active=activate)
        self.persist_config()
        self.emit("models", self.config.models)
        return profile

    def select_model_profile(self, profile_id: str) -> None:
        for m in self.config.models:
            if m.id == profile_id or m.model_id == profile_id:
                self.config.active_model_profile = m.id
                self.config.gemini_model = m.model_id
                self.persist_config()
                self.emit("models", self.config.models)
                break

    def delete_model_profile(self, profile_id: str) -> None:
        if len(self.config.models) <= 1:
            self.notify("Cannot Remove", "At least one model must stay configured.", level="warn")
            return
        remove_model_profile(self.config, profile_id)
        self.persist_config()
        self.emit("models", self.config.models)

    def save_api_key_entry(
        self, entry: ApiKeyEntry, *, make_first: bool = False
    ) -> ApiKeyEntry:
        upsert_api_key(self.config, entry, make_first=make_first)
        self.persist_config()
        self.emit("api_keys", self.config.api_keys)
        self.emit("models", self.config.models)
        return entry

    def promote_api_key_first(self, key_id: str) -> None:
        set_first_api_key(self.config, key_id)
        self.persist_config()
        self.emit("api_keys", self.config.api_keys)
        self.emit("models", self.config.models)

    def delete_api_key_entry(self, key_id: str) -> None:
        remove_api_key(self.config, key_id)
        self.persist_config()
        self.emit("api_keys", self.config.api_keys)
        self.emit("models", self.config.models)

    def save_ai_retry_policy(
        self, *, api_retries: int, busy_attempts: int, busy_delay_sec: float
    ) -> None:
        self.config.ai_max_api_retries = max(0, min(20, int(api_retries)))
        self.config.ai_busy_retry_attempts = max(1, min(20, int(busy_attempts)))
        self.config.ai_busy_retry_initial_delay_s = max(
            0.5, min(120.0, float(busy_delay_sec))
        )
        self.persist_config()

    def test_model_profile_async(
        self,
        profile: ModelProfile,
        *,
        prompt: str | None = None,
        on_done: Callable[[dict[str, Any]], None],
        on_fail: Callable[[Exception], None],
    ) -> None:
        if self.busy:
            return
        self.set_busy(True, f"Testing {profile.model_id} [{profile.backend}]...")

        def _ok(res: dict[str, Any]) -> None:
            self.set_busy(False, f"Model OK ({res.get('elapsed_ms', 0)} ms)")
            on_done(res)

        def _err(exc: Exception) -> None:
            self.set_busy(False, f"Model test failed: {exc}")
            on_fail(exc)

        self.runtime.submit(
            test_model_profile(
                profile, config_path=self.config_path, prompt=prompt
            ),
            _ok,
            _err,
        )

    def fetch_google_catalog_async(self) -> None:
        if self.busy:
            return
        self.set_busy(True, "Fetching Google Gemini model catalog...")

        def _ok(items: list[dict[str, Any]]) -> None:
            self.discovered_google_models = {str(item["id"]): item for item in items}
            self.set_busy(False, f"Loaded {len(items)} Google models")
            self.emit("models_catalog", items)

        def _err(exc: Exception) -> None:
            self.set_busy(False, f"Catalog fetch failed: {exc}")
            self.notify("Catalog Error", str(exc), level="error")

        self.runtime.submit(list_google_models(config_path=self.config_path), _ok, _err)

    def set_node_toggle(self, attr_key: str, enabled: bool) -> None:
        if attr_key in PIPELINE_NODE_CONFIG_FIELDS:
            setattr(self.config, attr_key, bool(enabled))
            self.persist_config()
            self.rebuild_flows()

    def enable_all_nodes(self) -> None:
        for attr_key in PIPELINE_NODE_CONFIG_FIELDS:
            setattr(self.config, attr_key, True)
        self.persist_config()
        self.rebuild_flows()

    def set_dump_option(self, opt_key: str, enabled: bool) -> None:
        if opt_key in DUMP_OPTION_CONFIG_FIELDS:
            setattr(self.config, opt_key, bool(enabled))
            self.persist_config()
            self.rebuild_flows()
