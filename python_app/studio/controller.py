"""Framework-agnostic StudioController and reactive state store."""

from __future__ import annotations

import asyncio
import datetime as dt
import functools
import json
import logging
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ai_bridge.backends import list_google_models, test_model_profile
from ai_bridge.models import ApiKeyEntry, ModelProfile
from pc2_bridge.cdp import sanitize_cdp_short_name
from pc2_bridge.models import (
    CUSTOM_PC2_RELEASE_TAG,
    DEFAULT_PC2_DIR_NAME,
    install_custom_pc2,
)
from pc2_bridge.runner import verify_pc2_contest_load

from ..ai import chat_with_ai_about_problem, import_pdf_contest_with_ai
from ..cf import (
    DetectedContest,
    DetectedProblem,
    SampleTest,
    SolutionDumpConfig,
    SolutionFetcher,
    extract_standings_teams,
    load_cached_contest_standings,
)
from ..core import (
    CONFIG_PATH,
    DUMP_OPTION_CONFIG_FIELDS,
    PIPELINE_NODE_CONFIG_FIELDS,
    REPO_ROOT,
    AppConfig,
    SkipStep,
    TaskCancelledError,
    load_config,
    remove_api_key,
    remove_model_profile,
    resolve_active_model_profile,
    save_config,
    set_first_api_key,
    upsert_api_key,
    upsert_model_profile,
)
from ..library import (
    POLYGON_API_BASE,
    ProblemDatabase,
    ProblemDBEntry,
    add_problem_from_url_to_db,
    export_problem_to_polygon_folder,
    push_polygon_folder,
)
from ..pipeline import (
    DumpOptions,
    ProblemFlowState,
    StepRecord,
    clear_contest_step_cache,
    is_step_valid_for_branch,
    resolve_active_branch,
    save_problem_step_cache,
)
from ..services import (
    PipelineRunConfig,
    build_fallback_pipeline_steps,
    build_local_pdf_contest,
    build_pipeline_steps,
    build_single_step_spec,
    ensure_problem_dir_seeded,
    save_contest_problems_to_db,
    save_contest_standings_to_db,
    stage_local_pdf_contest_dir,
)
from .runtime import AsyncBridgeRuntime

logger = logging.getLogger("cf_bridge.studio")

StageName = Literal["import", "workbench", "export", "system"]
SystemSubtab = Literal["models", "credentials", "settings"]
WorkbenchScope = Literal["overview", "problem"]
MAX_NOTIFICATION_HISTORY = 50


@dataclass(slots=True)
class NotificationEntry:
    """Single timestamped toast/notification record stored in Studio history."""

    timestamp: str
    level: str
    title: str
    message: str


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
        self.workbench_scope: WorkbenchScope = "overview"
        self.selected_step_key: str = "detect_type"
        self.selected_overview_key: str = "dump_standings"
        self.standings_step: StepRecord = StepRecord(
            key="dump_standings", label="Dump Standings"
        )
        self.virtual_json_step: StepRecord = StepRecord(
            key="virtual_json", label="Virtual JSON (Wrong Times)"
        )
        self.build_contest_step: StepRecord = StepRecord(
            key="build_contest", label="Build Contest"
        )
        self.standings_payload: dict[str, Any] | None = None
        self.problem_flows: dict[str, ProblemFlowState] = {}
        self.last_dump_dir: Path | None = None
        self.user_hints: str = ""

        self.db_selected_order: list[str] = []
        self.last_export_root: Path | None = None
        self.last_cdp_config_dir: Path | None = None
        self.last_polygon_export_dir: Path | None = None
        self.export_busy: bool = False
        self.export_op: str = ""
        self.export_progress: float = 0.0
        self.export_status_text: str = (
            "Select problems from the library to build a PC^2 CDP."
        )
        self.export_status_level: str = "muted"

        self.discovered_google_models: dict[str, dict[str, Any]] = {}
        self.notification_history: list[NotificationEntry] = []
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
        stamp = dt.datetime.now().astimezone().strftime("%H:%M:%S")
        entry = NotificationEntry(
            timestamp=stamp,
            level=level,
            title=title,
            message=message,
        )
        self.notification_history.append(entry)
        if len(self.notification_history) > MAX_NOTIFICATION_HISTORY:
            del self.notification_history[:-MAX_NOTIFICATION_HISTORY]
        payload = {
            "timestamp": stamp,
            "title": title,
            "message": message,
            "level": level,
        }
        self.emit("toast", payload)
        self.emit("notifications", list(self.notification_history))

    def clear_notifications(self) -> None:
        self.notification_history.clear()
        self.emit("notifications", [])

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
            enable_dump_standings=self.config.enable_dump_standings,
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
            enable_polygon_testlib=self.config.enable_polygon_testlib,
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

    def import_pdf_contest(
        self,
        pdf_paths: Sequence[str | Path],
        *,
        contest_title: str = "",
        model_ref: str = "",
    ) -> bool:
        """Stage one or more PDF files and use the AI CLI/model to list problems for Workbench."""
        if self.busy:
            self.notify("Busy", "Wait for the current task to finish.", level="warn")
            return False

        resolved: list[Path] = []
        seen: set[str] = set()
        missing: list[str] = []
        for raw_p in pdf_paths:
            txt = str(raw_p).strip().strip('"').strip("'")
            if not txt:
                continue
            p = Path(txt).expanduser()
            if not p.is_file():
                missing.append(txt)
                continue
            key = str(p.resolve()).lower()
            if key not in seen:
                seen.add(key)
                resolved.append(p)

        if missing:
            self.notify(
                "PDF File Not Found",
                f"Could not find PDF file(s):\n{', '.join(missing[:4])}",
                level="warn",
            )
            return False
        if not resolved:
            self.notify(
                "No PDF Selected",
                "Add at least one PDF file before extracting problems.",
                level="warn",
            )
            return False

        eff_model = model_ref.strip() or self.selected_model_ref()
        title_hint = contest_title.strip()
        self.set_busy(
            True,
            f"Extracting problems from {len(resolved)} PDF(s) with AI...",
            0.15,
        )

        async def _run_pdf_import() -> DetectedContest:
            contest_id, contest_dir, staged = stage_local_pdf_contest_dir(
                resolved,
                self.output_dir,
                contest_title_hint=title_hint,
            )

            def _on_chat(role: str, text: str, _is_delta: bool) -> None:
                if role in {"tool", "step", "retry"} and text.strip():
                    first_line = text.strip().splitlines()[0][:72]
                    self.runtime.enqueue_ui(
                        functools.partial(self.set_busy, True, f"PDF AI: {first_line}", 0.55)
                    )

            parsed = await import_pdf_contest_with_ai(
                staged,
                workspace_dir=contest_dir,
                contest_title_hint=title_hint,
                model=eff_model,
                config_path=self.config_path,
                on_chat_event=_on_chat,
            )
            return build_local_pdf_contest(contest_id, contest_dir, staged, parsed)

        def _ok(contest: DetectedContest) -> None:
            self.apply_detected_contest(contest)
            self.set_busy(
                False,
                f"Imported {len(contest.problems)} problem(s) from {len(resolved)} PDF(s)",
                1.0,
            )
            self.notify(
                "PDF Contest Ready",
                f"Extracted {len(contest.problems)} problem(s) in '{contest.title}'. Ready for Workbench.",
                level="info",
            )

        def _err(exc: Exception) -> None:
            if isinstance(exc, TaskCancelledError):
                self.set_busy(False, "PDF import stopped", 0.0)
                return
            self.set_busy(False, f"PDF import failed: {exc}", 0.0)
            self.notify("PDF Import Failed", str(exc), level="error")

        self.runtime.submit(_run_pdf_import(), _ok, _err)
        return True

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

    def _sync_standings_from_disk(self) -> None:
        contest = self.current_contest
        if contest is None:
            self.standings_payload = None
            self.standings_step = StepRecord(
                key="dump_standings", label="Dump Standings"
            )
            self.virtual_json_step = StepRecord(
                key="virtual_json", label="Virtual JSON (Wrong Times)"
            )
            return
        contest_dir = self.runtime.dumper.contest_output_dir(contest, self.output_dir)
        cached = (
            load_cached_contest_standings(contest_dir)
            or self.problem_db.load_contest_standings(contest.kind, contest.contest_id)
        )
        self.standings_payload = cached
        if cached is not None:
            teams = extract_standings_teams(cached)
            cnt = int(cached.get("team_count") or len(teams))
            src = str(cached.get("source") or "cache")
            self.standings_step = StepRecord(
                key="dump_standings",
                label="Dump Standings",
                status="done",
                detail=f"{cnt} virtual team(s) ({src})",
                visits=1,
            )
            sub_teams = int(
                cached.get("subs_team_count")
                or sum(1 for t in teams if isinstance(t, dict) and isinstance(t.get("subs"), list))
            )
            total_subs = int(
                cached.get("subs_count")
                or sum(
                    len(t["subs"])
                    for t in teams
                    if isinstance(t, dict) and isinstance(t.get("subs"), list)
                )
            )
            wrong_subs = int(
                cached.get("wrong_subs_count")
                or sum(
                    1
                    for t in teams
                    if isinstance(t, dict) and isinstance(t.get("subs"), list)
                    for s in t["subs"]
                    if isinstance(s, dict) and str(s.get("verdict") or "").upper() != "AC"
                )
            )
            tot_parts = int(cached.get("total_participants") or cnt or sub_teams)
            if sub_teams > 0:
                self.virtual_json_step = StepRecord(
                    key="virtual_json",
                    label="Virtual JSON (Wrong Times)",
                    status="done",
                    detail=f"{sub_teams}/{tot_parts} teams · {total_subs} subs ({wrong_subs} wrong)",
                    visits=1,
                )
            elif not self.config.enable_dump_standings:
                self.virtual_json_step = StepRecord(
                    key="virtual_json",
                    label="Virtual JSON (Wrong Times)",
                    status="skipped",
                    detail="Disabled in Preferences",
                )
            else:
                self.virtual_json_step = StepRecord(
                    key="virtual_json",
                    label="Virtual JSON (Wrong Times)",
                    detail=f"0/{tot_parts} teams" if tot_parts > 0 else "Run to fetch wrong/AC timestamps",
                )
        elif contest.kind not in {"contest", "gym", "group"}:
            self.standings_step = StepRecord(
                key="dump_standings",
                label="Dump Standings",
                status="skipped",
                detail=f"Not applicable for {contest.kind}",
            )
            self.virtual_json_step = StepRecord(
                key="virtual_json",
                label="Virtual JSON (Wrong Times)",
                status="skipped",
                detail=f"Not applicable for {contest.kind}",
            )
        elif not self.config.enable_dump_standings:
            self.standings_step = StepRecord(
                key="dump_standings",
                label="Dump Standings",
                status="skipped",
                detail="Disabled in Preferences",
            )
            self.virtual_json_step = StepRecord(
                key="virtual_json",
                label="Virtual JSON (Wrong Times)",
                status="skipped",
                detail="Disabled in Preferences",
            )
        else:
            self.standings_step = StepRecord(
                key="dump_standings", label="Dump Standings"
            )
            self.virtual_json_step = StepRecord(
                key="virtual_json", label="Virtual JSON (Wrong Times)"
            )

    def apply_detected_contest(self, contest: DetectedContest) -> None:
        self.current_contest = contest
        self.selected_indices = {p.index for p in contest.problems}
        self.active_problem_index = contest.problems[0].index if contest.problems else None
        self.workbench_scope = "overview"
        self.selected_overview_key = "dump_standings"
        self.build_contest_step = StepRecord(
            key="build_contest", label="Build Contest"
        )
        self._sync_standings_from_disk()
        self.rebuild_flows()
        self.emit("contest", contest)

    def rebuild_flows(self) -> None:
        if not self.current_contest:
            return
        self.problem_flows = self.runtime.dumper.build_initial_flows(
            self.current_contest,
            self.output_dir,
            selected_indices=self.selected_indices,
            extra_steps=build_pipeline_steps(
                self.pipeline_run_config(), contest_kind=self.current_contest.kind
            ),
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

    def open_gym_overview(self) -> None:
        if not self.current_contest:
            return
        self.workbench_scope = "overview"
        self.set_stage("workbench")
        self.emit("workbench_scope", "overview")

    def open_problem_in_workbench(self, index: str) -> None:
        if not self.current_contest:
            return
        if index not in self.problem_flows:
            return
        self.active_problem_index = index
        self.workbench_scope = "problem"
        self.set_stage("workbench")
        self.emit("active_problem", index)

    def dump_contest_standings(
        self, *, force: bool = True, include_subs: bool = False
    ) -> bool:
        """Fetch Codeforces standings snapshot (and optionally `subs`) into `virtual_teams.json`."""
        if self.busy:
            self.notify("Busy", "Wait for the current task to finish.", level="warn")
            return False
        if not self.current_contest:
            self.notify("No Contest Loaded", "Detect a contest or gym first.", level="warn")
            return False
        if not self.runtime.server.is_connected:
            self.notify(
                "Extension Not Connected",
                "Connect the Chrome extension before dumping standings.",
                level="warn",
            )
            return False

        contest = self.current_contest
        if contest.kind not in {"contest", "gym", "group"}:
            self.standings_step.status = "skipped"
            self.standings_step.detail = f"Not applicable for {contest.kind}"
            self.virtual_json_step.status = "skipped"
            self.virtual_json_step.detail = f"Not applicable for {contest.kind}"
            self.emit("standings_updated", self.standings_payload)
            return False

        self.set_busy(
            True, f"Dumping standings for {contest.kind} #{contest.contest_id}...", 0.05
        )
        self.standings_step.status = "running"
        self.standings_step.detail = "Fetching Codeforces standings..."
        self.standings_step.visits += 1
        self.emit("standings_updated", self.standings_payload)

        def _on_log(msg: str) -> None:
            self.runtime.enqueue_ui(functools.partial(self.set_busy, True, msg))

        def _on_prog(pct: float, msg: str) -> None:
            self.runtime.enqueue_ui(functools.partial(self.set_busy, True, msg, pct))

        coro = self.runtime.dumper.dump_standings(
            contest,
            self.output_dir,
            include_subs=include_subs,
            use_cache=not force,
            on_log=_on_log,
            on_progress=_on_prog,
        )

        def _ok(payload: dict[str, Any]) -> None:
            self.standings_payload = payload
            save_contest_standings_to_db(contest, payload, self.problem_db)
            self._sync_standings_from_disk()
            cnt = int(
                payload.get("team_count")
                or len(extract_standings_teams(payload))
            )
            src = str(payload.get("source") or "api")
            self.standings_step.status = "done"
            self.standings_step.detail = f"{cnt} virtual team(s) ({src})"
            self.set_busy(False, f"Dumped {cnt} virtual team(s)", 1.0)
            self.emit("standings_updated", payload)
            self.notify(
                "Standings Dumped",
                f"Saved {cnt} virtual team(s) into virtual.json ({src}).",
                level="info",
            )

        def _err(exc: Exception) -> None:
            if isinstance(exc, TaskCancelledError):
                self.standings_step.status = "failed"
                self.standings_step.detail = "Stopped by user"
                self.set_busy(False, "Standings dump stopped", 0.0)
                self.emit("standings_updated", self.standings_payload)
                return
            self.standings_step.status = "failed"
            self.standings_step.detail = str(exc)
            self.set_busy(False, "Standings dump failed", 0.0)
            self.emit("standings_updated", self.standings_payload)
            self.notify("Standings Error", str(exc), level="error")

        self.runtime.submit(coro, _ok, _err)
        return True

    def dump_virtual_json_details(self, *, force: bool = True) -> bool:
        """Fetch wrong & accepted submission timestamps into `virtual.json` / `virtual_teams.json`."""
        if self.busy:
            self.notify("Busy", "Wait for the current task to finish.", level="warn")
            return False
        if not self.current_contest:
            self.notify("No Contest Loaded", "Detect a contest or gym first.", level="warn")
            return False
        if not self.runtime.server.is_connected:
            self.notify(
                "Extension Not Connected",
                "Connect the Chrome extension before fetching submission timelines.",
                level="warn",
            )
            return False

        contest = self.current_contest
        if contest.kind not in {"contest", "gym", "group"}:
            self.virtual_json_step.status = "skipped"
            self.virtual_json_step.detail = f"Not applicable for {contest.kind}"
            self.emit("standings_updated", self.standings_payload)
            return False

        self.set_busy(
            True,
            f"Fetching wrong & AC times for {contest.kind} #{contest.contest_id}...",
            0.05,
        )
        self.virtual_json_step.status = "running"
        self.virtual_json_step.detail = "Fetching /api/contest.status..."
        self.virtual_json_step.visits += 1
        self.emit("standings_updated", self.standings_payload)

        def _on_log(msg: str) -> None:
            self.runtime.enqueue_ui(functools.partial(self.set_busy, True, msg))

        def _on_prog(pct: float, msg: str) -> None:
            self.runtime.enqueue_ui(functools.partial(self.set_busy, True, msg, pct))

        def _on_team_prog(done_cnt: int, total_cnt: int, _team_name: str) -> None:
            def _update_node() -> None:
                self.virtual_json_step.detail = f"{done_cnt}/{total_cnt} teams"
                self.emit("standings_updated", self.standings_payload)

            self.runtime.enqueue_ui(_update_node)

        coro = self.runtime.dumper.dump_standings_details(
            contest,
            self.output_dir,
            use_cache=not force,
            on_log=_on_log,
            on_progress=_on_prog,
            on_team_progress=_on_team_prog,
        )

        def _ok(payload: dict[str, Any]) -> None:
            self.standings_payload = payload
            save_contest_standings_to_db(contest, payload, self.problem_db)
            self._sync_standings_from_disk()
            teams = extract_standings_teams(payload)
            sub_teams = int(
                payload.get("subs_team_count")
                or sum(1 for t in teams if isinstance(t, dict) and isinstance(t.get("subs"), list))
            )
            tot_parts = int(payload.get("total_participants") or len(teams) or sub_teams)
            total_subs = int(
                payload.get("subs_count")
                or sum(
                    len(t["subs"])
                    for t in teams
                    if isinstance(t, dict) and isinstance(t.get("subs"), list)
                )
            )
            wrong_subs = int(
                payload.get("wrong_subs_count")
                or sum(
                    1
                    for t in teams
                    if isinstance(t, dict) and isinstance(t.get("subs"), list)
                    for s in t["subs"]
                    if isinstance(s, dict) and str(s.get("verdict") or "").upper() != "AC"
                )
            )
            if self.standings_step.status != "done":
                self.standings_step.status = "done"
                self.standings_step.detail = (
                    f"{len(teams)} virtual team(s) ({payload.get('source') or 'data/standings'})"
                )
            self.virtual_json_step.status = "done"
            self.virtual_json_step.detail = (
                f"{sub_teams}/{tot_parts} teams · {total_subs} subs ({wrong_subs} wrong)"
                if tot_parts > 0
                else "0 eligible teams (Practice excluded)"
            )
            self.set_busy(False, f"Virtual JSON ready ({sub_teams}/{tot_parts} teams)", 1.0)
            self.emit("standings_updated", payload)
            self.notify(
                "Virtual JSON Saved",
                f"Saved {total_subs} submission timestamp(s) ({wrong_subs} wrong) across {sub_teams}/{tot_parts} team(s) into virtual.json.",
                level="info",
            )

        def _err(exc: Exception) -> None:
            if isinstance(exc, TaskCancelledError):
                self.virtual_json_step.status = "failed"
                self.virtual_json_step.detail = "Stopped by user"
                self.set_busy(False, "Virtual JSON stopped", 0.0)
                self.emit("standings_updated", self.standings_payload)
                return
            self.virtual_json_step.status = "failed"
            self.virtual_json_step.detail = str(exc)
            self.set_busy(False, "Virtual JSON failed", 0.0)
            self.emit("standings_updated", self.standings_payload)
            self.notify("Virtual JSON Error", str(exc), level="error")

        self.runtime.submit(coro, _ok, _err)
        return True

    def build_active_contest(self, *, create_zip: bool = False) -> bool:
        """Save done contest problems to DB and build the PC^2 CDP + `Virtual.json` package."""
        if self.busy:
            self.notify("Busy", "Wait for the current task to finish.", level="warn")
            return False
        contest = self.current_contest
        if contest is None:
            self.notify("No Contest Loaded", "Detect a contest or gym first.", level="warn")
            return False

        saved = save_contest_problems_to_db(
            contest,
            self.problem_flows,
            self.runtime.dumper,
            self.output_dir,
            self.problem_db,
            selected_indices=set(self.selected_indices),
            active_index=self.active_problem_index,
            use_selected_only=True,
            done_only=True,
        )
        ready_entries = [entry for entry in saved if entry.pc2_ready]
        if not ready_entries:
            self.build_contest_step.status = "failed"
            self.build_contest_step.detail = "0 Done & PC^2-ready problems"
            self.emit("standings_updated", self.standings_payload)
            self.notify(
                "No Done Problems Ready",
                "Finish at least one problem pipeline (status Done) before building the contest.",
                level="warn",
            )
            return False

        self.db_selected_order = [entry.id for entry in ready_entries]
        self.emit("db", None)

        contest_title = contest.title or f"{contest.kind.title()} #{contest.contest_id}"
        short_fallback = f"{contest.kind}_{contest.contest_id}"
        short_name = sanitize_cdp_short_name(contest_title, short_fallback)
        export_dir = self.output_dir.parent / "pc2_contests" / short_name

        self.build_contest_step.status = "running"
        self.build_contest_step.detail = f"Building {len(ready_entries)} problem(s)..."
        self.build_contest_step.visits += 1
        self.emit("standings_updated", self.standings_payload)

        def _on_done(res: dict[str, Any]) -> None:
            self.build_contest_step.status = "done"
            self.build_contest_step.detail = (
                f"{res['problem_count']} prob(s) -> {Path(res['export_dir']).name}"
            )
            self.emit("standings_updated", self.standings_payload)

        def _on_fail(exc: Exception) -> None:
            self.build_contest_step.status = "failed"
            self.build_contest_step.detail = str(exc)
            self.emit("standings_updated", self.standings_payload)

        vt_payload: dict[str, Any] | None = (
            self.standings_payload
            if self.standings_payload is not None
            else self.problem_db.load_contest_standings(contest.kind, contest.contest_id)
        )
        self.start_build_pc2_contest_export(
            export_dir,
            contest_name=contest_title,
            short_name=short_name,
            virtual_teams=vt_payload,
            create_zip=create_zip,
            on_done=_on_done,
            on_fail=_on_fail,
        )
        return True

    def dump_selected_contest(self) -> None:
        if self.busy or not self.current_contest:
            return
        if not self.selected_indices and not (
            self.config.download_attachments and self.current_contest.attachments
        ):
            self.notify("No Selection", "Select at least one problem to dump.", level="warn")
            return
        if (
            self.current_contest.kind != "local_pdf"
            and not self.runtime.server.is_connected
        ):
            self.notify(
                "Extension Not Connected",
                "Connect the Chrome extension before dumping.",
                level="warn",
            )
            return

        self.set_busy(True, "Running dump pipeline...", 0.0)
        contest = self.current_contest
        if (
            self.config.enable_dump_standings
            and contest.kind in {"contest", "gym", "group"}
        ):
            self.standings_step.status = "running"
            self.standings_step.detail = "Fetching Codeforces standings..."
            self.emit("standings_updated", self.standings_payload)

        def _on_progress(msg: str, done: int, total: int) -> None:
            pct = done / max(1, total)

            def _ui_tick() -> None:
                self.set_busy(True, msg, pct)
                if "standings" in msg.lower():
                    self._sync_standings_from_disk()
                    if self.standings_payload is not None and self.current_contest is not None:
                        save_contest_standings_to_db(
                            self.current_contest, self.standings_payload, self.problem_db
                        )
                    self.emit("standings_updated", self.standings_payload)

            self.runtime.enqueue_ui(_ui_tick)

        def _on_prob_upd(idx: str, flow: ProblemFlowState) -> None:
            snap = flow.copy()
            self.runtime.enqueue_ui(
                functools.partial(self._apply_flow_snapshot, idx, snap)
            )

        extra = build_pipeline_steps(
            self.pipeline_run_config(), contest_kind=self.current_contest.kind
        )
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
            self._sync_standings_from_disk()
            if self.standings_payload is not None and self.current_contest is not None:
                save_contest_standings_to_db(
                    self.current_contest, self.standings_payload, self.problem_db
                )
            self.emit("standings_updated", self.standings_payload)
            self.set_busy(False, f"Saved to {dump_path}", 1.0)
            self.notify("Dump Complete", f"Saved contest to:\n{dump_path}", level="info")

        def _err(exc: Exception) -> None:
            self._sync_standings_from_disk()
            self.emit("standings_updated", self.standings_payload)
            self.set_busy(False, f"Dump stopped: {exc}", 0.0)
            self.notify("Dump Error", str(exc), level="error")

        self.runtime.submit(coro, _ok, _err)

    # ── Stage 2: Workbench (Flow, Steps, AI Chat) ──────────────────────────────

    def _sync_problem_from_disk(self, index: str, prob_dir: Path) -> None:
        """Reload `problem.json` / `statement.md` into the in-memory `DetectedProblem`."""
        if not self.current_contest:
            return
        prob = next((p for p in self.current_contest.problems if p.index == index), None)
        if prob is None:
            return
        pj_path = prob_dir / "problem.json"
        if pj_path.is_file():
            try:
                pj = json.loads(pj_path.read_text(encoding="utf-8"))
                if isinstance(pj, dict):
                    if pj.get("name"):
                        prob.name = str(pj["name"])
                    if pj.get("time_limit"):
                        prob.time_limit = str(pj["time_limit"])
                    if pj.get("memory_limit"):
                        prob.memory_limit = str(pj["memory_limit"])
                    if pj.get("input_output"):
                        prob.input_output = str(pj["input_output"])
                    if pj.get("statement_text"):
                        prob.statement_text = str(pj["statement_text"])
                    if isinstance(pj.get("image_urls"), list) and pj["image_urls"]:
                        prob.image_urls = [str(u) for u in pj["image_urls"]]
                    raw_s = pj.get("samples")
                    if isinstance(raw_s, list) and raw_s:
                        prob.samples = [
                            SampleTest(
                                index=int(s.get("index") or i),
                                input_text=str(s.get("input_text") or s.get("input") or ""),
                                output_text=str(s.get("output_text") or s.get("output") or ""),
                            )
                            for i, s in enumerate(raw_s, start=1)
                            if isinstance(s, dict)
                        ]
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                pass
        stmt_md = prob_dir / "statement.md"
        if not prob.statement_text and stmt_md.is_file():
            prob.statement_text = stmt_md.read_text(encoding="utf-8", errors="replace").strip()
        if self.active_problem_index == index:
            self.emit("active_problem", index)

    def _apply_flow_snapshot(self, index: str, flow: ProblemFlowState) -> None:
        prev = self.problem_flows.get(index)
        prev_status = prev.overall_status if prev is not None else None
        self.problem_flows[index] = flow
        if (
            self.build_contest_step.status == "done"
            and flow.overall_status == "done"
            and prev_status != "done"
        ):
            self.build_contest_step.status = "pending"
            self.build_contest_step.detail = "New problem done — rebuild contest"
            self.emit("standings_updated", self.standings_payload)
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
        extra = build_pipeline_steps(
            cfg, contest_kind=contest.kind
        ) or build_fallback_pipeline_steps(cfg, prob_dir)
        steps = self.runtime.dumper.get_pipeline_steps(
            extra, contest_kind=contest.kind
        )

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
            self._sync_problem_from_disk(index, prob_dir)
            self._sync_existing_db_entry_from_dir(prob_dir)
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
            if spec.step_key in {"pdf_extract", "generate_solution"}:
                self._sync_problem_from_disk(index, prob_dir)
            if spec.step_key in {
                "polygon_testlib",
                "generate_tests",
                "verify_outputs",
                "checker_setup",
                "interactive_setup",
                "comm_setup",
                "output_only_setup",
                "generate_solution",
            }:
                self._sync_existing_db_entry_from_dir(prob_dir)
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
            cdir = self.runtime.dumper.contest_output_dir(
                self.current_contest, self.output_dir
            )
            (cdir / "standings.json").unlink(missing_ok=True)
            (cdir / "virtual_teams.json").unlink(missing_ok=True)
            (cdir / "virtual.json").unlink(missing_ok=True)
        elif self.output_dir.is_dir():
            for cache_file in self.output_dir.rglob("step_cache.json"):
                cache_file.unlink(missing_ok=True)
        self.build_contest_step = StepRecord(
            key="build_contest", label="Build Contest"
        )
        self._sync_standings_from_disk()
        self.rebuild_flows()
        self.emit("standings_updated", self.standings_payload)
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
        include_standings: bool = True,
        virtual_teams: dict[str, Any] | list[Any] | str | Path | None = None,
        create_zip: bool = False,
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
            include_standings=include_standings,
            virtual_teams=virtual_teams,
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
        include_standings: bool = True,
        virtual_teams: dict[str, Any] | list[Any] | str | Path | None = None,
        create_zip: bool = False,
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
            include_standings=include_standings,
            virtual_teams=virtual_teams,
            create_zip=create_zip,
            on_progress=_on_prog,
        )

        def _ok(res: dict[str, Any]) -> None:
            self.last_export_root = export_dir
            self.last_cdp_config_dir = Path(res["config_dir"])
            zip_note = f"\nZIP: {res['zip_path']}" if res.get("zip_path") else ""
            standings_note = (
                f"\nStandings (data/xsl): \"{res['standings_dir']}\""
                if res.get("standings_dir")
                else ""
            )
            summary = (
                f"Generated {res['problem_count']} problem(s) in {res['config_dir']}{zip_note}\n"
                f"Import via: pc2server --load \"{res['config_dir']}\"{standings_note}"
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

    def save_polygon_credentials(self, api_key: str, api_secret: str) -> None:
        self.config.polygon_api_key = api_key.strip()
        self.config.polygon_api_secret = api_secret.strip()
        self.persist_config()
        self.notify(
            "Polygon Keys Saved",
            "Saved Polygon API key & secret to config.json.",
            level="info",
        )

    def _sync_existing_db_entry_from_dir(self, prob_dir: Path) -> None:
        """If `prob_dir` already matches a saved Problem DB entry, refresh its DB copy."""
        if not prob_dir.is_dir():
            return
        try:
            pj_path = prob_dir / "problem.json"
            pj = (
                json.loads(pj_path.read_text(encoding="utf-8"))
                if pj_path.is_file()
                else {}
            )
            url = str(pj.get("url") or "").strip() if isinstance(pj, dict) else ""
            idx = str(pj.get("index") or prob_dir.name).strip() if isinstance(pj, dict) else prob_dir.name
            cid_str = prob_dir.parent.name if prob_dir.parent else ""
            for entry in self.problem_db.list_entries():
                url_match = bool(url and entry.source_url and url == entry.source_url)
                cid_match = bool(
                    entry.contest_id is not None
                    and str(entry.contest_id) == cid_str
                    and entry.problem_index.upper() == idx.upper()
                )
                if url_match or cid_match:
                    self.problem_db.add_from_problem_dir(
                        prob_dir,
                        source_url=entry.source_url or url,
                        title_override=entry.title,
                        problem_id=entry.id,
                    )
                    self.emit("db", self.problem_db.list_entries())
                    break
        except (OSError, json.JSONDecodeError, ValueError):
            pass

    def _sync_polygon_assets_from_dumps(self, entry: ProblemDBEntry, db_dir: Path) -> None:
        """Pull newer `polygon/*.cpp` (validator/interactor/checker) from live `dumps/` into `db_dir`."""
        candidates: list[Path] = []
        if entry.contest_id is not None and entry.problem_index:
            candidates.append(
                self.output_dir / str(entry.contest_id) / entry.problem_index
            )
        if self.current_contest is not None:
            for prob in self.current_contest.problems:
                same_url = bool(entry.source_url and prob.url == entry.source_url)
                same_cid = bool(
                    entry.contest_id is not None
                    and self.current_contest.contest_id == entry.contest_id
                    and prob.index.upper() == entry.problem_index.upper()
                )
                if same_url or same_cid:
                    fl = self.problem_flows.get(prob.index)
                    if fl is not None and fl.output_dir is not None:
                        candidates.append(fl.output_dir)

        for src_dir in candidates:
            src_poly = src_dir / "polygon"
            if not src_poly.is_dir():
                continue
            dst_poly = db_dir / "polygon"
            dst_poly.mkdir(parents=True, exist_ok=True)
            for cpp_file in sorted(src_poly.glob("*.cpp")):
                dst_file = dst_poly / cpp_file.name
                if (
                    not dst_file.is_file()
                    or cpp_file.stat().st_mtime > dst_file.stat().st_mtime
                ):
                    shutil.copy2(cpp_file, dst_file)
            src_imgs = src_dir / "images"
            if src_imgs.is_dir() and any(src_imgs.iterdir()):
                dst_imgs = db_dir / "images"
                dst_imgs.mkdir(parents=True, exist_ok=True)
                for img_f in src_imgs.iterdir():
                    if img_f.is_file() and not (dst_imgs / img_f.name).is_file():
                        shutil.copy2(img_f, dst_imgs / img_f.name)
            break

    def resolve_polygon_target_dirs(self) -> list[tuple[str, Path]]:
        """Return `[(label, problem_dir)]` from DB selection or active Workbench problem."""
        targets: list[tuple[str, Path]] = []
        for eid in self.db_selected_order:
            entry = self.problem_db.get_entry(eid)
            if entry is not None:
                pdir = entry.entry_dir(self.problem_db.db_dir)
                if pdir.is_dir():
                    self._sync_polygon_assets_from_dumps(entry, pdir)
                    targets.append((entry.title or entry.id, pdir))
        if targets:
            return targets

        if self.current_contest and self.active_problem_index:
            prob = next(
                (
                    p
                    for p in self.current_contest.problems
                    if p.index == self.active_problem_index
                ),
                None,
            )
            flow = self.problem_flows.get(self.active_problem_index)
            if prob is not None and flow is not None and flow.output_dir and flow.output_dir.is_dir():
                targets.append((f"{prob.index}. {prob.name}", flow.output_dir))
        return targets

    def export_selected_to_polygon(
        self,
        *,
        dest_root: str = "",
        problem_name: str = "",
        verify_package: bool = True,
        full_package: bool = False,
        on_done: Callable[[list[dict[str, Any]]], None] | None = None,
        on_fail: Callable[[Exception], None] | None = None,
    ) -> None:
        """Export selected problem(s) into Polygon-push-ready local folder(s)."""
        if self.busy:
            self.notify("Busy", "Wait for the current task to finish.", level="warn")
            return
        targets = self.resolve_polygon_target_dirs()
        if not targets:
            self.notify(
                "No Problem Selected",
                "Select at least one problem in 3A (or open a problem in Workbench).",
                level="warn",
            )
            return

        base_out = (
            Path(dest_root.strip()).expanduser()
            if dest_root.strip()
            else (REPO_ROOT / "polygon_exports")
        )
        if not base_out.is_absolute():
            base_out = REPO_ROOT / base_out

        self._emit_export_progress(
            0.05,
            f"Exporting {len(targets)} problem(s) to Polygon folder...",
            busy=True,
            op="polygon_export",
            level="active",
        )

        def _work() -> list[dict[str, Any]]:
            results: list[dict[str, Any]] = []
            custom_name = problem_name.strip()
            n_tot = max(1, len(targets))
            for idx, (label, pdir) in enumerate(targets, start=1):
                eff_name = (
                    (custom_name if n_tot == 1 else f"{custom_name}-{idx}")
                    if custom_name
                    else label
                )
                pct = 0.08 + 0.86 * (idx / n_tot)
                self.runtime.enqueue_ui(
                    functools.partial(
                        self._emit_export_progress,
                        pct,
                        f"Exporting {eff_name} ({idx}/{len(targets)})...",
                        busy=True,
                        op="polygon_export",
                        level="active",
                    )
                )
                slug = sanitize_cdp_short_name(eff_name, f"problem_{idx}")
                out_dir = base_out if len(targets) == 1 and dest_root.strip() else (base_out / slug)
                results.append(
                    export_problem_to_polygon_folder(
                        pdir,
                        out_dir,
                        problem_name=eff_name,
                        verify_package=verify_package,
                        full_package=full_package,
                    )
                )
            return results

        def _ok(results: list[dict[str, Any]]) -> None:
            self.last_polygon_export_dir = (
                Path(results[0]["folder"]) if len(results) == 1 else base_out.resolve()
            )
            total_tests = sum(int(r.get("test_count") or 0) for r in results)
            total_sols = sum(int(r.get("solution_count") or 0) for r in results)
            warns = [w for r in results for w in (r.get("warnings") or [])]
            summary = (
                f"Exported {len(results)} Polygon folder(s) ({total_tests} test(s), "
                f"{total_sols} solution(s)) -> {self.last_polygon_export_dir}"
            )
            if warns:
                summary += f"\nNote: {warns[0]}"
            self._emit_export_progress(
                1.0, summary, busy=False, op="polygon_export", level="success"
            )
            self.emit("polygon_ready", results)
            self.notify("Polygon Folder Exported", summary, level="info")
            if on_done is not None:
                on_done(results)

        def _err(exc: Exception) -> None:
            self._emit_export_progress(
                0.0,
                f"Polygon export error: {exc}",
                busy=False,
                op="polygon_export",
                level="error",
            )
            self.notify("Polygon Export Error", str(exc), level="error")
            if on_fail is not None:
                on_fail(exc)

        self.runtime.submit(asyncio.to_thread(_work), _ok, _err)

    def push_selected_to_polygon(
        self,
        *,
        dest_root: str = "",
        api_key: str = "",
        api_secret: str = "",
        problem_name: str = "",
        problem_id: str = "",
        verify_package: bool = True,
        full_package: bool = False,
        wait_for_build: bool = False,
        grant_codeforces: str = "",
        dry_run: bool = False,
        base_url: str = POLYGON_API_BASE,
        on_done: Callable[[list[dict[str, Any]]], None] | None = None,
        on_fail: Callable[[Exception], None] | None = None,
    ) -> None:
        """Export selected problem(s) and upload directly to Polygon via its signed HTTP API."""
        if self.busy:
            self.notify("Busy", "Wait for the current task to finish.", level="warn")
            return
        targets = self.resolve_polygon_target_dirs()
        if not targets:
            self.notify(
                "No Problem Selected",
                "Select at least one problem in 3A (or open a problem in Workbench).",
                level="warn",
            )
            return

        eff_key = api_key.strip() or self.config.polygon_api_key.strip()
        eff_secret = api_secret.strip() or self.config.polygon_api_secret.strip()
        base_out = (
            Path(dest_root.strip()).expanduser()
            if dest_root.strip()
            else (REPO_ROOT / "polygon_exports")
        )
        if not base_out.is_absolute():
            base_out = REPO_ROOT / base_out

        action_lbl = "Dry-running Polygon push" if dry_run else "Pushing to Polygon API"
        self._emit_export_progress(
            0.03,
            f"{action_lbl} for {len(targets)} problem(s)...",
            busy=True,
            op="polygon_push",
            level="active",
        )

        def _work() -> list[dict[str, Any]]:
            results: list[dict[str, Any]] = []
            custom_name = problem_name.strip()
            n_tot = max(1, len(targets))
            for idx, (label, pdir) in enumerate(targets, start=1):
                eff_name = (
                    (custom_name if n_tot == 1 else f"{custom_name}-{idx}")
                    if custom_name
                    else label
                )
                slug = sanitize_cdp_short_name(eff_name, f"problem_{idx}")
                out_dir = base_out if n_tot == 1 and dest_root.strip() else (base_out / slug)
                exp_info = export_problem_to_polygon_folder(
                    pdir,
                    out_dir,
                    problem_name=eff_name,
                    verify_package=verify_package,
                    full_package=full_package,
                )

                def _on_sub(sub_pct: float, msg: str, i: int = idx, lbl: str = eff_name) -> None:
                    overall = ((i - 1) + sub_pct) / n_tot
                    self.runtime.enqueue_ui(
                        functools.partial(
                            self._emit_export_progress,
                            overall,
                            f"[{i}/{n_tot} {lbl}] {msg}",
                            busy=True,
                            op="polygon_push",
                            level="active",
                        )
                    )

                pid_for_item = problem_id.strip() if n_tot == 1 else ""
                push_info = push_polygon_folder(
                    out_dir,
                    api_key=eff_key,
                    api_secret=eff_secret,
                    problem_id=pid_for_item or None,
                    base_url=base_url,
                    dry_run=dry_run,
                    wait_for_build=wait_for_build,
                    full_package=full_package,
                    verify_package=verify_package,
                    grant_codeforces=grant_codeforces,
                    on_progress=_on_sub,
                )
                results.append({"export": exp_info, "push": push_info})
            return results

        def _ok(results: list[dict[str, Any]]) -> None:
            self.last_polygon_export_dir = (
                Path(results[0]["export"]["folder"])
                if len(results) == 1
                else base_out.resolve()
            )
            if dry_run:
                total_steps = sum(int(r["push"].get("step_count") or 0) for r in results)
                summary = (
                    f"Polygon dry-run OK: {len(results)} problem(s), "
                    f"{total_steps} planned API call(s) -> {self.last_polygon_export_dir}"
                )
            else:
                ids = ", ".join(
                    f"#{r['push'].get('problem_id')}" for r in results if r["push"].get("problem_id")
                )
                skip_notes = [
                    str(r["push"].get("package_skipped_reason") or "").strip()
                    for r in results
                    if str(r["push"].get("package_skipped_reason") or "").strip()
                ]
                summary = f"Pushed {len(results)} problem(s) to Polygon ({ids})."
                if skip_notes:
                    summary += f"\nNote: {skip_notes[0]}"
            self._emit_export_progress(
                1.0, summary, busy=False, op="polygon_push", level="success"
            )
            self.emit("polygon_ready", results)
            self.notify("Polygon Push Complete", summary, level="info")
            if on_done is not None:
                on_done(results)

        def _err(exc: Exception) -> None:
            self._emit_export_progress(
                0.0,
                f"Polygon push failed: {exc}",
                busy=False,
                op="polygon_push",
                level="error",
            )
            self.notify("Polygon Push Failed", str(exc), level="error")
            if on_fail is not None:
                on_fail(exc)

        self.runtime.submit(asyncio.to_thread(_work), _ok, _err)

    # ── Stage 4: System (Models & Settings) ────────────────────────────────────

    def serialize_pc2_dir(self, target: Path) -> str:
        try:
            rel = target.resolve().relative_to(REPO_ROOT.resolve())
            return rel.as_posix() or DEFAULT_PC2_DIR_NAME
        except ValueError:
            return str(target.resolve())

    def install_custom_pc2_async(
        self,
        dest_dir: Path | None = None,
        *,
        on_done: Callable[[Path], None] | None = None,
        on_fail: Callable[[Exception], None] | None = None,
    ) -> None:
        """Download and install custom PC^2 v9.11build-6262 on the background runtime."""
        if self.busy:
            return
        target = dest_dir or (REPO_ROOT / DEFAULT_PC2_DIR_NAME)
        start_msg = f"Downloading custom PC^2 ({CUSTOM_PC2_RELEASE_TAG})..."
        self.set_busy(True, start_msg, 0.02)
        self.emit(
            "pc2_install_progress",
            {"progress": 0.02, "text": start_msg, "busy": True, "level": "active"},
        )

        def _on_prog(pct: float, msg: str) -> None:
            def _apply() -> None:
                self.set_busy(True, msg, pct)
                self.emit(
                    "pc2_install_progress",
                    {"progress": pct, "text": msg, "busy": True, "level": "active"},
                )

            self.runtime.enqueue_ui(_apply)

        coro = asyncio.to_thread(
            install_custom_pc2,
            target,
            on_progress=_on_prog,
        )

        def _ok(installed_path: Path) -> None:
            self.config.pc2_dir = self.serialize_pc2_dir(installed_path)
            self.persist_config()
            self.set_busy(False, "Ready", 0.0)
            done_msg = f"Installed {CUSTOM_PC2_RELEASE_TAG} -> {self.config.pc2_dir}"
            self.emit("config", self.config)
            self.emit(
                "pc2_install_progress",
                {"progress": 1.0, "text": done_msg, "busy": False, "level": "success"},
            )
            self.notify("Custom PC^2 Installed", done_msg, level="info")
            if on_done is not None:
                on_done(installed_path)

        def _err(exc: Exception) -> None:
            self.set_busy(False, "Ready", 0.0)
            err_msg = f"Install failed: {exc}"
            self.emit(
                "pc2_install_progress",
                {"progress": 0.0, "text": err_msg, "busy": False, "level": "error"},
            )
            self.notify("Custom PC^2 Install Failed", str(exc), level="error")
            if on_fail is not None:
                on_fail(exc)

        self.runtime.submit(coro, _ok, _err)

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
