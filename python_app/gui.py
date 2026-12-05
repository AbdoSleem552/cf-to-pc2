"""Desktop GUI application entrypoint backed by `python_app.ui`."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import tkinter as tk
from collections.abc import Callable, Coroutine
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Literal

from .ai_agent import (
    detect_problem_type_with_ai,
    generate_interactive_suite_with_ai,
    generate_standard_tests_with_ai,
    make_detect_type_pipeline_step,
    make_generate_tests_pipeline_step,
    make_interactive_setup_pipeline_step,
    update_generator_with_ai,
)
from .cf_parser import DetectedContest, ParsedTarget
from .config import REPO_ROOT, load_config
from .dumper import (
    DEFAULT_STEPS,
    DumpOptions,
    PipelineStep,
    ProblemFlowState,
    SkipStep,
    StepRecord,
    is_interactive_problem_dir,
    save_problem_step_cache,
)
from .models import ExtensionNotConnectedError
from .output_verifier import (
    BUCKET_CHECK_SPECS,
    check_solutions_in_pc2_for_problem,
    format_bucket_check_detail,
    make_check_bucket_pipeline_step,
    make_finish_pipeline_step,
    make_interactive_test_ac_pipeline_step,
    make_interactive_test_wrong_pipeline_step,
    make_run_ac_pc2_pipeline_step,
    make_verify_outputs_pipeline_step,
    run_ac_solutions_in_pc2_for_problem,
    test_interactive_ac_for_problem,
    test_interactive_wrong_for_problem,
    verify_ac_outputs_for_problem,
)
from .solutions_dumper import (
    SolutionDumpConfig,
    SolutionFetcher,
    make_dump_solutions_pipeline_step,
)
from .ui import (
    PALETTE,
    STATUS_COLORS,
    BridgeRuntime,
    PipelineGraphCanvas,
    ProblemDetailWindow,
    enable_windows_polish,
    make_button,
    open_local_path,
    open_settings_dialog,
    setup_ttk_styles,
)

_BridgeRuntime = BridgeRuntime

__all__ = [
    "PALETTE",
    "STATUS_COLORS",
    "BridgeRuntime",
    "CodeforcesDumperApp",
    "PipelineGraphCanvas",
    "ProblemDetailWindow",
    "launch_gui",
]


class CodeforcesDumperApp:
    """Simple single-screen desktop GUI listing problems and dynamic per-problem flow status."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        default_output_dir: Path | None = None,
    ) -> None:
        self.root = tk.Tk()
        enable_windows_polish(self.root)
        self.root.title("Codeforces Contest & Gym Dumper")
        self.root.geometry("980x680")
        self.root.minsize(780, 520)
        self.root.configure(bg=PALETTE["bg"])

        self.runtime = BridgeRuntime(host=host, port=port)
        self.runtime.start()

        cfg = load_config()
        cfg_out = Path(cfg.output_dir)
        if not cfg_out.is_absolute():
            cfg_out = REPO_ROOT / cfg_out
        self.default_output = default_output_dir or cfg_out
        self.current_contest: DetectedContest | None = None
        self.selected_indices: set[str] = set()
        self.problem_flows: dict[str, ProblemFlowState] = {}
        self.detail_windows: dict[str, ProblemDetailWindow] = {}
        self.last_dump_dir: Path | None = None
        self._busy = False
        self._last_connected_state: bool | None = None

        self.max_repair_cycles: int = cfg.max_repair_cycles
        self.dump_options = DumpOptions(max_repair_cycles=self.max_repair_cycles)
        self.enable_ai_detect_type = False
        self.enable_ai_generate_tests = False
        self.enable_dump_solutions = False
        self.enable_run_ac_pc2 = False
        self.enable_verify_outputs = False
        self.enable_check_wa = False
        self.enable_check_tle = False
        self.enable_check_re = False
        self.enable_interactive_pipeline = False
        self.pc2_dir_override: str = cfg.pc2_dir
        self.max_ac_for_verify: int = cfg.max_ac_for_verify
        langs = [tok.strip() for tok in cfg.solution_languages.split(",") if tok.strip()]
        self.solution_config = SolutionDumpConfig(
            ac_count=cfg.solutions_ac_count,
            wa_count=cfg.solutions_wa_count,
            tle_count=cfg.solutions_tle_count,
            re_count=cfg.solutions_re_count,
            languages=langs or None,
        )
        self.solution_fetcher = SolutionFetcher(self.runtime.server)
        setup_ttk_styles(self.root)
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_connection_status()

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=PALETTE["bg"], padx=16, pady=14)
        outer.pack(fill="both", expand=True)

        header = tk.Frame(outer, bg=PALETTE["bg"])
        header.pack(fill="x", pady=(0, 10))

        title_col = tk.Frame(header, bg=PALETTE["bg"])
        title_col.pack(side="left", fill="x", expand=True)

        tk.Label(
            title_col,
            text="Codeforces Contest & Gym Dumper",
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            font=("Segoe UI", 15, "bold"),
        ).pack(anchor="w")

        tk.Label(
            title_col,
            text=f"Bridge: {self.runtime.server.ws_url}",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Consolas", 9),
        ).pack(anchor="w")

        status_col = tk.Frame(header, bg=PALETTE["bg"])
        status_col.pack(side="right")

        self.conn_pill = tk.Label(
            status_col,
            text="● Waiting for extension...",
            bg=PALETTE["surface"],
            fg=PALETTE["warn"],
            padx=11,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        )
        self.conn_pill.pack(side="left", padx=(0, 8))

        self.active_tab_btn = make_button(
            status_col,
            "Active CF Tab",
            self._detect_from_active_tab,
        )
        self.active_tab_btn.pack(side="left", padx=(0, 6))

        make_button(status_col, "Settings", self._open_options_dialog).pack(side="left")

        ctrl_card = tk.Frame(
            outer,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        ctrl_card.pack(fill="x", pady=(0, 10))

        row1 = tk.Frame(ctrl_card, bg=PALETTE["card"])
        row1.pack(fill="x", pady=(0, 8))

        tk.Label(
            row1,
            text="Contest / Gym",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9, "bold"),
            width=12,
            anchor="w",
        ).pack(side="left")

        self.input_var = tk.StringVar()
        self.input_entry = tk.Entry(
            row1,
            textvariable=self.input_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Consolas", 10),
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        self.input_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self.input_entry.bind("<Return>", lambda _e: self._on_detect_clicked())

        self.kind_var = tk.StringVar(value="Auto")
        ttk.Combobox(
            row1,
            textvariable=self.kind_var,
            values=("Auto", "Contest", "Gym"),
            state="readonly",
            width=9,
            style="Dark.TCombobox",
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 8))

        self.detect_btn = make_button(
            row1,
            "Detect Problems",
            self._on_detect_clicked,
            bg=PALETTE["accent"],
            hover_bg=PALETTE["accent_hover"],
            padx=14,
            pady=6,
        )
        self.detect_btn.pack(side="left")

        row2 = tk.Frame(ctrl_card, bg=PALETTE["card"])
        row2.pack(fill="x")

        tk.Label(
            row2,
            text="Save Folder",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9, "bold"),
            width=12,
            anchor="w",
        ).pack(side="left")

        self.output_var = tk.StringVar(value=str(self.default_output))
        out_entry = tk.Entry(
            row2,
            textvariable=self.output_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Consolas", 9),
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        out_entry.pack(side="left", fill="x", expand=True, ipady=4, padx=(0, 8))

        make_button(row2, "Browse", self._browse_output, padx=10, pady=5).pack(
            side="left", padx=(0, 6)
        )
        make_button(row2, "Open", self._open_output_folder, padx=10, pady=5).pack(
            side="left", padx=(0, 8)
        )

        self.dump_btn = make_button(
            row2,
            "Dump (0)",
            self._on_dump_clicked,
            bg=PALETTE["success"],
            hover_bg=PALETTE["success_hover"],
            padx=16,
            pady=6,
        )
        self.dump_btn.pack(side="left")

        main_card = tk.Frame(
            outer,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        main_card.pack(fill="both", expand=True, pady=(0, 10))

        contest_bar = tk.Frame(main_card, bg=PALETTE["card"])
        contest_bar.pack(fill="x", pady=(0, 8))

        self.kind_badge = tk.Label(
            contest_bar,
            text="READY",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=8,
            pady=2,
            font=("Segoe UI", 8, "bold"),
        )
        self.kind_badge.pack(side="left", padx=(0, 8))

        self.contest_title_label = tk.Label(
            contest_bar,
            text="Enter a Contest/Gym ID or URL and click Detect Problems",
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        )
        self.contest_title_label.pack(side="left", fill="x", expand=True)

        self.attachments_btn = make_button(
            contest_bar,
            "Attachments (0)",
            self._show_attachments_dialog,
            padx=9,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        )
        self.attachments_btn.pack(side="right", padx=(6, 0))

        make_button(
            contest_bar, "None", self._select_none, padx=8, pady=3, font=("Segoe UI", 8, "bold")
        ).pack(side="right", padx=(4, 0))
        make_button(
            contest_bar, "All", self._select_all, padx=8, pady=3, font=("Segoe UI", 8, "bold")
        ).pack(side="right")

        tree_frame = tk.Frame(main_card, bg=PALETTE["card"])
        tree_frame.pack(fill="both", expand=True)

        columns = ("selected", "index", "name", "samples", "step_path", "status")
        self.problems_tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            show="headings",
            style="Dark.Treeview",
            selectmode="browse",
        )
        col_specs: tuple[tuple[str, str, int, Literal["center", "w"], bool], ...] = (
            ("selected", "Dump", 52, "center", False),
            ("index", "#", 48, "center", False),
            ("name", "Problem", 230, "w", True),
            ("samples", "Samples", 65, "center", False),
            ("step_path", "Flow Path", 330, "w", True),
            ("status", "Status", 165, "w", False),
        )
        for col, heading, width, anchor, stretch in col_specs:
            self.problems_tree.heading(col, text=heading)
            self.problems_tree.column(col, width=width, anchor=anchor, stretch=stretch)

        for status_name, color in STATUS_COLORS.items():
            self.problems_tree.tag_configure(status_name, foreground=color)

        scroll = ttk.Scrollbar(
            tree_frame, orient="vertical", command=self.problems_tree.yview
        )
        self.problems_tree.configure(yscrollcommand=scroll.set)
        self.problems_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.problems_tree.bind("<Button-1>", self._on_tree_click)
        self.problems_tree.bind("<Return>", self._on_tree_enter)
        self.problems_tree.bind("<space>", self._on_tree_space)

        tk.Label(
            main_card,
            text="Click a problem row to open details, statement tabs & step flow status • Click 'Dump' column to toggle selection",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(6, 0))

        footer = tk.Frame(outer, bg=PALETTE["bg"])
        footer.pack(fill="x")

        self.progress = ttk.Progressbar(
            footer,
            style="Accent.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
        )
        self.progress.pack(side="left", fill="x", expand=True, padx=(0, 12))

        self.status_label = tk.Label(
            footer,
            text="Ready",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
            width=36,
            anchor="e",
        )
        self.status_label.pack(side="right")

    def _poll_connection_status(self) -> None:
        connected = self.runtime.server.is_connected
        if connected != self._last_connected_state:
            self._last_connected_state = connected
            if connected:
                self.conn_pill.configure(
                    text="● Extension Connected", fg=PALETTE["success"]
                )
            else:
                self.conn_pill.configure(
                    text="● Waiting for extension...", fg=PALETTE["warn"]
                )
        self.root.after(500, self._poll_connection_status)

    def _set_busy(self, busy: bool, status_text: str) -> None:
        self._busy = busy
        self.status_label.configure(text=status_text)
        state: Literal["disabled", "normal"] = "disabled" if busy else "normal"
        self.detect_btn.configure(state=state)
        self.dump_btn.configure(state=state)
        self.active_tab_btn.configure(state=state)

    def _current_output_dir(self) -> Path:
        return Path(self.output_var.get().strip() or str(self.default_output))

    def _pc2_override_path(self) -> Path | None:
        return (
            Path(self.pc2_dir_override).expanduser()
            if self.pc2_dir_override.strip()
            else None
        )

    def _detect_from_active_tab(self) -> None:
        if self._busy:
            return
        if not self.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "Load and enable the Chrome extension first, then try again.",
            )
            return
        self._set_busy(True, "Reading active CF tab...")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def _ok(info: dict[str, Any]) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._set_busy(False, "Ready")
            tab_url = str(info.get("url") or "")
            if tab_url and (
                "/contest/" in tab_url
                or "/gym/" in tab_url
                or "/problemset/problem/" in tab_url
            ):
                self.input_var.set(tab_url)
                self.kind_var.set("Auto")
                self._on_detect_clicked()
            else:
                messagebox.showinfo(
                    "Active Codeforces Tab",
                    f"Active CF tab is:\n{tab_url or '(none)'}\n\nOpen a contest or gym page in Chrome, or paste its URL/ID manually.",
                )

        def _err(exc: Exception) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._set_busy(False, f"Error: {exc}")
            messagebox.showerror("Error", str(exc))

        self.runtime.submit(self.runtime.server.get_page_info(), self.root, _ok, _err)

    def _on_detect_clicked(self) -> None:
        if self._busy:
            return
        raw = self.input_var.get().strip()
        if not raw:
            messagebox.showwarning(
                "Missing Input", "Enter a Codeforces contest/gym ID or URL."
            )
            return
        if not self.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "The Chrome extension is not connected yet.\nStart Chrome with the extension loaded and wait for the green status pill.",
            )
            return

        self._set_busy(True, "Detecting problems...")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def _on_progress(msg: str) -> None:
            def _apply(text: str = msg) -> None:
                self.status_label.configure(text=text[:38])

            self.root.after(0, _apply)

        coro = self.runtime.dumper.detect_contest(
            raw,
            kind_hint=self.kind_var.get().lower(),
            fetch_statements=True,
            use_api=True,
            on_progress=_on_progress,
        )

        def _ok(contest: DetectedContest) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100)
            self._set_busy(False, f"Detected {len(contest.problems)} problem(s)")
            self._apply_detected_contest(contest)

        def _err(exc: Exception) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._set_busy(False, "Detection failed")
            messagebox.showerror("Detection Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _extra_steps(self) -> list[PipelineStep]:
        steps: list[PipelineStep] = []
        pc2_path = self._pc2_override_path()
        if self.enable_ai_detect_type:
            steps.append(make_detect_type_pipeline_step())

        def _append_dump_solutions() -> None:
            if self.enable_dump_solutions:
                steps.append(
                    make_dump_solutions_pipeline_step(
                        self.runtime.server,
                        config=self.solution_config,
                        fetcher=self.solution_fetcher,
                    )
                )

        if self.enable_interactive_pipeline:
            _append_dump_solutions()
        if self.enable_ai_generate_tests:
            steps.append(make_generate_tests_pipeline_step())
        if not self.enable_interactive_pipeline:
            _append_dump_solutions()
        if self.enable_run_ac_pc2:
            steps.append(
                make_run_ac_pc2_pipeline_step(
                    max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                )
            )
        if self.enable_verify_outputs:
            steps.append(make_verify_outputs_pipeline_step())
        for bucket, enabled in (
            ("WA", self.enable_check_wa),
            ("TLE", self.enable_check_tle),
            ("RE", self.enable_check_re),
        ):
            if enabled:
                steps.append(make_check_bucket_pipeline_step(bucket, pc2_dir=pc2_path))

        if self.enable_interactive_pipeline:
            steps.extend(
                [
                    make_interactive_setup_pipeline_step(),
                    make_interactive_test_ac_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_interactive_test_wrong_pipeline_step(pc2_dir=pc2_path),
                    make_finish_pipeline_step(),
                ]
            )
        return steps

    def _rebuild_flows(self) -> None:
        if not self.current_contest:
            return
        self.problem_flows = self.runtime.dumper.build_initial_flows(
            self.current_contest,
            self._current_output_dir(),
            selected_indices=self.selected_indices,
            extra_steps=self._extra_steps(),
            options=self.dump_options,
            use_cache=self.dump_options.use_cache,
        )

    def _apply_detected_contest(self, contest: DetectedContest) -> None:
        self.current_contest = contest
        self.selected_indices = {p.index for p in contest.problems}
        self._rebuild_flows()

        badge_color = (
            PALETTE["warn"]
            if contest.kind == "gym"
            else PALETTE["accent"]
            if contest.kind == "contest"
            else PALETTE["success"]
        )
        self.kind_badge.configure(text=contest.kind.upper(), fg=badge_color)
        self.contest_title_label.configure(
            text=f"{contest.title}  (#{contest.contest_id})"
        )
        self.attachments_btn.configure(
            text=f"Attachments ({len(contest.attachments)})"
        )
        self._refresh_problem_tree()

    def _format_status_cell(self, flow: ProblemFlowState) -> str:
        if flow.overall_status == "running":
            return f"Running: {flow.current_step_label}"
        if flow.overall_status == "done":
            return "Done"
        if flow.overall_status == "failed":
            return f"Failed: {flow.error or flow.current_step_label}"
        if flow.overall_status == "queued":
            return "Ready"
        if flow.overall_status == "skipped":
            return "Skipped"
        return flow.overall_status.title()

    def _refresh_problem_tree(self) -> None:
        for item in self.problems_tree.get_children():
            self.problems_tree.delete(item)
        if not self.current_contest:
            self.dump_btn.configure(text="Dump (0)")
            return

        for prob in self.current_contest.problems:
            flow = self.problem_flows.get(prob.index)
            if flow is None:
                continue
            mark = "[✓]" if prob.index in self.selected_indices else "[ ]"
            self.problems_tree.insert(
                "",
                "end",
                iid=prob.index,
                values=(
                    mark,
                    prob.index,
                    prob.name,
                    len(prob.samples),
                    flow.step_path_summary(),
                    self._format_status_cell(flow),
                ),
                tags=(flow.overall_status,),
            )

        self.dump_btn.configure(text=f"Dump ({len(self.selected_indices)})")

    def _update_single_problem_row(
        self, index: str, flow: ProblemFlowState
    ) -> None:
        self.problem_flows[index] = flow
        if not self.current_contest:
            return
        prob = next(
            (p for p in self.current_contest.problems if p.index == index), None
        )
        if prob is None:
            return

        if self.problems_tree.exists(index):
            mark = "[✓]" if index in self.selected_indices else "[ ]"
            self.problems_tree.item(
                index,
                values=(
                    mark,
                    prob.index,
                    prob.name,
                    len(prob.samples),
                    flow.step_path_summary(),
                    self._format_status_cell(flow),
                ),
                tags=(flow.overall_status,),
            )

        if index in self.detail_windows:
            self.detail_windows[index].update_state(prob, flow)

    def _toggle_problem_index(self, index: str) -> None:
        if self._busy or not self.current_contest:
            return
        if index in self.selected_indices:
            self.selected_indices.remove(index)
        else:
            self.selected_indices.add(index)
        self._rebuild_flows()
        self._refresh_problem_tree()

    def _open_problem_detail(self, index: str) -> None:
        if not self.current_contest:
            return
        prob = next(
            (p for p in self.current_contest.problems if p.index == index), None
        )
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return

        existing = self.detail_windows.get(index)
        if existing is not None:
            existing.update_state(prob, flow)
            existing.focus()
            return

        def _on_detail_close(closed_idx: str) -> None:
            self.detail_windows.pop(closed_idx, None)

        self.detail_windows[index] = ProblemDetailWindow(
            self.root,
            prob,
            flow,
            _on_detail_close,
            on_run_step=self._run_step_for_problem,
            on_run_graph=self._run_graph_for_problem,
        )

    def _run_step_for_problem(self, index: str, step_key: str) -> None:
        contest = self.current_contest
        if not contest:
            return
        pc2_path = self._pc2_override_path()

        if step_key == "dump_solutions":
            target = ParsedTarget(
                kind=contest.kind,
                contest_id=contest.contest_id,
                group_id=contest.group_id,
                explicit_kind=True,
            )

            def _coro_dump(
                prob_dir: Path, on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                async def _run() -> dict[str, Any]:
                    res = await self.solution_fetcher.dump_solutions_for_problem(
                        contest,
                        target,
                        index,
                        prob_dir,
                        config=self.solution_config,
                        on_log=lambda msg: on_chat("tool", msg, False),
                    )
                    if int(res["total"]) == 0:
                        raise SkipStep(
                            "No viewable AC/WA/TLE/RE sources found (enable Coach Mode on Gym if hidden)"
                        )
                    return res

                return _run()

            def _finish_dump(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                c = result.get("counts") or {}
                return f"AC:{c.get('AC', 0)} WA:{c.get('WA', 0)} TLE:{c.get('TLE', 0)} RE:{c.get('RE', 0)}"

            self._run_single_ai_step(
                index=index,
                step_key="dump_solutions",
                step_label="Dump Solutions",
                coro_factory=_coro_dump,
                finish_handler=_finish_dump,
                require_extension=True,
            )
            return

        if step_key == "detect_type":
            def _finish_detect(result: dict[str, Any], flow: ProblemFlowState) -> str:
                if "problem_type.json" not in flow.saved_files:
                    flow.saved_files.append("problem_type.json")
                ptype = str(result.get("problem_type") or "unknown")
                interactive_tag = " [INTERACTIVE]" if result.get("is_interactive") else ""
                return f"{ptype}{interactive_tag}"

            self._run_single_ai_step(
                index=index,
                step_key="detect_type",
                step_label="Detect Type (AI)",
                coro_factory=lambda prob_dir, on_chat: detect_problem_type_with_ai(
                    prob_dir, on_chat_event=on_chat
                ),
                finish_handler=_finish_detect,
            )
            return

        if step_key in {"generate_tests", "update_generator"}:
            is_update = step_key == "update_generator"
            lbl = "Update Generator (AI)" if is_update else "Generate Tests (AI)"

            def _coro_gen(
                prob_dir: Path, on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                if is_update:
                    return update_generator_with_ai(prob_dir, on_chat_event=on_chat)
                return generate_standard_tests_with_ai(prob_dir, on_chat_event=on_chat)

            def _finish_gen(result: dict[str, Any], flow: ProblemFlowState) -> str:
                if "generator.py" not in flow.saved_files:
                    flow.saved_files.append("generator.py")
                for fname in result.get("files") or []:
                    rel = f"inputs/{fname}"
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                if is_update:
                    targets = ", ".join(result.get("updated_for") or [])
                    return f"Refined {result.get('count', 0)} test(s) ({targets})"
                return f"Generated {result.get('count', 0)} test(s) in inputs/"

            self._run_single_ai_step(
                index=index,
                step_key="generate_tests",
                step_label=lbl,
                coro_factory=_coro_gen,
                finish_handler=_finish_gen,
            )
            return

        if step_key == "run_ac_pc2":
            max_ac = self.max_ac_for_verify

            def _finish_ac(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                return f"Ran {result.get('ac_count', 0)} AC on {result.get('input_count', 0)} input(s)"

            self._run_single_ai_step(
                index=index,
                step_key="run_ac_pc2",
                step_label="Run AC (PC^2)",
                coro_factory=lambda prob_dir, on_chat: run_ac_solutions_in_pc2_for_problem(
                    prob_dir,
                    max_ac=max_ac,
                    pc2_dir=pc2_path,
                    on_log=lambda msg: on_chat("tool", msg, False),
                ),
                finish_handler=_finish_ac,
            )
            return

        if step_key == "verify_outputs":
            def _coro_verify(
                prob_dir: Path, on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                async def _run() -> dict[str, Any]:
                    return await asyncio.to_thread(
                        verify_ac_outputs_for_problem,
                        prob_dir,
                        on_warning=lambda w: on_chat("retry", w, False),
                    )

                return _run()

            def _finish_verify(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                warn_cnt = int(result.get("warning_count", 0))
                total = int(result.get("total_tests", 0))
                matched = int(result.get("matched_tests", 0))
                eps = result.get("eps")
                mode = str(result.get("mode") or "standard")
                mode_tag = f"float(eps={eps:g})" if isinstance(eps, (int, float)) else mode
                return (
                    f"{matched}/{total} matched, {warn_cnt} warning(s) [{mode_tag}]"
                    if warn_cnt
                    else f"{matched}/{total} matched [{mode_tag}]"
                )

            self._run_single_ai_step(
                index=index,
                step_key="verify_outputs",
                step_label="Verify Outputs",
                coro_factory=_coro_verify,
                finish_handler=_finish_verify,
            )
            return

        bucket_map = {"check_wa": "WA", "check_tle": "TLE", "check_re": "RE"}
        if step_key in bucket_map:
            spec = BUCKET_CHECK_SPECS[bucket_map[step_key]]

            def _finish_check(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                return format_bucket_check_detail(result)

            self._run_single_ai_step(
                index=index,
                step_key=spec.step_key,
                step_label=spec.step_label,
                coro_factory=lambda prob_dir, on_chat: check_solutions_in_pc2_for_problem(
                    prob_dir,
                    spec.bucket,
                    pc2_dir=pc2_path,
                    on_log=lambda msg: on_chat("tool", msg, False),
                    on_warning=lambda w: on_chat("retry", w, False),
                ),
                finish_handler=_finish_check,
            )
            return

        if step_key == "interactive_setup":
            def _coro_int_setup(
                prob_dir: Path, on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                async def _run() -> dict[str, Any]:
                    from pc2_bridge import build_cdp

                    res = await generate_interactive_suite_with_ai(
                        prob_dir, on_chat_event=on_chat
                    )
                    build_cdp(
                        prob_dir / "interactive" / "cdp" / "config",
                        prob_dir / "inputs",
                        timeout_sec=5,
                        allow_missing_ans=True,
                        interactive_validator=Path(str(res["validator_path"])),
                    )
                    return res

                return _run()

            def _finish_int_setup(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in (
                    "interactive/generator.py",
                    "interactive/validator.py",
                    "interactive/cdp/config/custom/problem.yaml",
                ):
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                for fname in result.get("files") or []:
                    rel = f"inputs/{fname}"
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                return f"Built validator + {result.get('count', 0)} interactive test(s)"

            self._run_single_ai_step(
                index=index,
                step_key="interactive_setup",
                step_label="Interactive Gen & Validator (AI)",
                coro_factory=_coro_int_setup,
                finish_handler=_finish_int_setup,
            )
            return

        if step_key == "interactive_test_ac":
            max_ac = self.max_ac_for_verify

            def _finish_int_ac(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                matched = int(result.get("matched_count", 0))
                total = int(result.get("checked_count", 0))
                warn_cnt = int(result.get("warning_count", 0))
                return (
                    f"{matched}/{total} AC passed, {warn_cnt} warning(s)"
                    if warn_cnt
                    else f"{matched}/{total} AC passed (exit 42)"
                )

            self._run_single_ai_step(
                index=index,
                step_key="interactive_test_ac",
                step_label="Test Interactive AC (PC^2)",
                coro_factory=lambda prob_dir, on_chat: test_interactive_ac_for_problem(
                    prob_dir,
                    max_ac=max_ac,
                    pc2_dir=pc2_path,
                    on_log=lambda msg: on_chat("tool", msg, False),
                    on_warning=lambda w: on_chat("retry", w, False),
                ),
                finish_handler=_finish_int_ac,
            )
            return

        if step_key == "interactive_test_wrong":
            def _finish_int_wrong(result: dict[str, Any], flow: ProblemFlowState) -> str:
                for rel in result.get("saved_files") or []:
                    if rel not in flow.saved_files:
                        flow.saved_files.append(rel)
                matched = int(result.get("matched_count", 0))
                total = int(result.get("checked_count", 0))
                warn_cnt = int(result.get("warning_count", 0))
                unexp_ac = int(result.get("unexpected_ac_count", 0))
                return (
                    f"{matched}/{total} Wrong rejected, {warn_cnt} warning(s)"
                    + (f" ({unexp_ac} got 42!)" if unexp_ac else "")
                    if warn_cnt
                    else f"{matched}/{total} Wrong rejected"
                )

            self._run_single_ai_step(
                index=index,
                step_key="interactive_test_wrong",
                step_label="Test Interactive Wrong (PC^2)",
                coro_factory=lambda prob_dir, on_chat: test_interactive_wrong_for_problem(
                    prob_dir,
                    pc2_dir=pc2_path,
                    on_log=lambda msg: on_chat("tool", msg, False),
                    on_warning=lambda w: on_chat("retry", w, False),
                ),
                finish_handler=_finish_int_wrong,
            )
            return

        if step_key == "finish":
            def _coro_finish(
                prob_dir: Path, _on_chat: Callable[[str, str, bool], None]
            ) -> Coroutine[Any, Any, dict[str, Any]]:
                async def _run() -> dict[str, Any]:
                    branch = (
                        "interactive"
                        if is_interactive_problem_dir(prob_dir)
                        else "standard"
                    )
                    return {"branch": branch}

                return _run()

            self._run_single_ai_step(
                index=index,
                step_key="finish",
                step_label="End",
                coro_factory=_coro_finish,
                finish_handler=lambda r, _f: f"Completed ({r.get('branch', 'standard')} path)",
            )

    def _run_graph_for_problem(self, index: str) -> None:
        if self._busy or not self.current_contest:
            messagebox.showinfo(
                "Busy",
                "Wait for the current operation to finish before running the graph.",
            )
            return
        contest = self.current_contest
        prob = next((p for p in contest.problems if p.index == index), None)
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return

        contest_dir = self.runtime.dumper.contest_output_dir(
            contest, self._current_output_dir()
        )
        prob_dir = flow.output_dir or (contest_dir / index)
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
            (prob_dir / "statement.md").write_text(
                prob.statement_text, encoding="utf-8"
            )
            if "statement.md" not in flow.saved_files:
                flow.saved_files.append("statement.md")

        extra = self._extra_steps()
        if not extra:
            pc2_path = self._pc2_override_path()
            extra = [make_detect_type_pipeline_step()]
            if self.runtime.server.is_connected or (
                prob_dir / "solutions" / "manifest.json"
            ).is_file():
                extra.append(
                    make_dump_solutions_pipeline_step(
                        self.runtime.server,
                        config=self.solution_config,
                        fetcher=self.solution_fetcher,
                    )
                )
            extra.extend(
                [
                    make_generate_tests_pipeline_step(),
                    make_run_ac_pc2_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_verify_outputs_pipeline_step(),
                    make_check_bucket_pipeline_step("WA", pc2_dir=pc2_path),
                    make_check_bucket_pipeline_step("TLE", pc2_dir=pc2_path),
                    make_check_bucket_pipeline_step("RE", pc2_dir=pc2_path),
                    make_interactive_setup_pipeline_step(),
                    make_interactive_test_ac_pipeline_step(
                        max_ac=self.max_ac_for_verify, pc2_dir=pc2_path
                    ),
                    make_interactive_test_wrong_pipeline_step(pc2_dir=pc2_path),
                    make_finish_pipeline_step(),
                ]
            )

        steps = [*DEFAULT_STEPS, *extra]

        self._set_busy(True, f"[{index}] Running workflow graph...")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        def _on_progress(msg: str) -> None:
            def _apply_status(text: str = msg) -> None:
                self.status_label.configure(text=text[:38])

            self.root.after(0, _apply_status)

        def _on_prob_upd(p_idx: str, p_flow: ProblemFlowState) -> None:
            def _apply_row(idx_s: str = p_idx, fl: ProblemFlowState = p_flow) -> None:
                self._update_single_problem_row(idx_s, fl)

            self.root.after(0, _apply_row)

        coro = self.runtime.dumper.run_problem_steps(
            contest,
            prob,
            flow,
            steps,
            contest_dir=contest_dir,
            options=self.dump_options,
            force_from_key=None,
            on_progress=_on_progress,
            on_problem_update=_on_prob_upd,
        )

        def _ok(done_flow: ProblemFlowState) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100)
            self._update_single_problem_row(index, done_flow.copy())
            self._set_busy(False, f"[{index}] {done_flow.current_step_label}")

        def _err(exc: Exception) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._set_busy(False, f"[{index}] Graph failed")
            messagebox.showerror("Workflow Graph Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _run_single_ai_step(
        self,
        *,
        index: str,
        step_key: str,
        step_label: str,
        coro_factory: Callable[
            [Path, Callable[[str, str, bool], None]],
            Coroutine[Any, Any, dict[str, Any]],
        ],
        finish_handler: Callable[[dict[str, Any], ProblemFlowState], str],
        require_extension: bool = False,
    ) -> None:
        if self._busy or not self.current_contest:
            messagebox.showinfo(
                "Busy",
                "Wait for the current operation to finish before running this step.",
            )
            return
        if require_extension and not self.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "Connect the browser extension first before fetching Codeforces submissions.",
            )
            return
        contest = self.current_contest
        prob = next((p for p in contest.problems if p.index == index), None)
        flow = self.problem_flows.get(index)
        if prob is None or flow is None:
            return

        prob_dir = flow.output_dir or (
            self.runtime.dumper.contest_output_dir(contest, self._current_output_dir())
            / index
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
            (prob_dir / "statement.md").write_text(
                prob.statement_text, encoding="utf-8"
            )
            if "statement.md" not in flow.saved_files:
                flow.saved_files.append("statement.md")

        step_rec = next((s for s in flow.steps if s.key == step_key), None)
        if step_rec is None:
            step_rec = StepRecord(key=step_key, label=step_label)
            flow.steps.append(step_rec)

        step_rec.status = "running"
        step_rec.visits += 1
        step_rec.detail = f"Running {step_label}..."
        flow.overall_status = "running"
        flow.current_step_label = step_label
        flow.error = None
        flow.append_chat("step", step_label, f"Started {step_label}...")
        self._update_single_problem_row(index, flow.copy())

        self._set_busy(True, f"[{index}] {step_label}...")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)

        last_emit = [0.0]

        def _on_chat(role: str, text: str, append: bool) -> None:
            def _apply() -> None:
                flow.append_chat(role, step_label, text, append_to_last=append)
                now = time.monotonic()
                if not append or (now - last_emit[0]) >= 0.06:
                    last_emit[0] = now
                    self._update_single_problem_row(index, flow.copy())

            self.root.after(0, _apply)

        t0 = time.perf_counter()
        coro = coro_factory(prob_dir, _on_chat)

        def _ok(result: dict[str, Any]) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100)
            elapsed = int((time.perf_counter() - t0) * 1000)
            summary = finish_handler(result, flow)

            step_rec.status = "done"
            step_rec.duration_ms = elapsed
            step_rec.detail = summary
            flow.overall_status = "done"
            flow.current_step_label = f"Completed ({summary})"
            flow.append_chat("step", step_label, f"Done ({elapsed} ms): {summary}")
            save_problem_step_cache(contest.contest_id, prob_dir, flow)
            self._update_single_problem_row(index, flow.copy())
            self._set_busy(False, f"[{index}] {summary}")

        def _err(exc: Exception) -> None:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            elapsed = int((time.perf_counter() - t0) * 1000)
            if isinstance(exc, SkipStep):
                step_rec.status = "skipped"
                step_rec.duration_ms = elapsed
                step_rec.detail = str(exc)
                flow.overall_status = "done"
                flow.current_step_label = f"Skipped {step_label}"
                flow.append_chat("step", step_label, f"Skipped: {exc}")
                save_problem_step_cache(contest.contest_id, prob_dir, flow)
                self._update_single_problem_row(index, flow.copy())
                self._set_busy(False, f"[{index}] Skipped {step_label}")
                return

            step_rec.status = "failed"
            step_rec.duration_ms = elapsed
            step_rec.detail = str(exc)
            flow.overall_status = "failed"
            flow.error = str(exc)
            flow.current_step_label = f"Failed at {step_label}"
            flow.append_chat("error", step_label, f"Failed: {exc}")
            self._update_single_problem_row(index, flow.copy())
            self._set_busy(False, f"[{index}] {step_label} failed")
            messagebox.showerror(f"{step_label} Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _on_tree_click(self, event: tk.Event[Any]) -> None:
        region = self.problems_tree.identify("region", event.x, event.y)
        col = self.problems_tree.identify_column(event.x)
        row_id = self.problems_tree.identify_row(event.y)
        if region != "cell" or not row_id:
            return
        self.problems_tree.selection_set(row_id)
        self.problems_tree.focus(row_id)
        if col == "#1":
            self._toggle_problem_index(row_id)
        else:
            self._open_problem_detail(row_id)

    def _on_tree_enter(self, _event: tk.Event[Any]) -> None:
        sel = self.problems_tree.selection()
        if sel:
            self._open_problem_detail(sel[0])

    def _on_tree_space(self, _event: tk.Event[Any]) -> None:
        sel = self.problems_tree.selection()
        if sel:
            self._toggle_problem_index(sel[0])

    def _select_all(self) -> None:
        if self._busy or not self.current_contest:
            return
        self.selected_indices = {p.index for p in self.current_contest.problems}
        self._rebuild_flows()
        self._refresh_problem_tree()

    def _select_none(self) -> None:
        if self._busy or not self.current_contest:
            return
        self.selected_indices.clear()
        self._rebuild_flows()
        self._refresh_problem_tree()

    def _browse_output(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.output_var.get() or ".")
        if chosen:
            self.output_var.set(chosen)
            if self.current_contest and not self._busy:
                self._rebuild_flows()
                self._refresh_problem_tree()

    def _open_output_folder(self) -> None:
        if self.last_dump_dir is not None:
            target = self.last_dump_dir
        elif self.current_contest is not None:
            target = self.runtime.dumper.contest_output_dir(
                self.current_contest, self._current_output_dir()
            )
        else:
            target = self._current_output_dir()
        target.mkdir(parents=True, exist_ok=True)
        open_local_path(target, self.root)

    def _open_options_dialog(self) -> None:
        open_settings_dialog(self)

    def _show_attachments_dialog(self) -> None:
        atts = self.current_contest.attachments if self.current_contest else []
        if not atts:
            messagebox.showinfo(
                "Attachments", "No contest/gym attachments detected."
            )
            return
        lines = [f"• {a.title}\n  {a.url}" for a in atts]
        messagebox.showinfo("Detected Attachments / PDFs", "\n\n".join(lines))

    def _on_dump_clicked(self) -> None:
        if self._busy:
            return
        if not self.current_contest:
            messagebox.showwarning(
                "Nothing Detected", "Detect a contest or gym first before dumping."
            )
            return
        if not self.selected_indices and not (
            self.dump_options.download_attachments and self.current_contest.attachments
        ):
            messagebox.showwarning(
                "No Problems Selected", "Select at least one problem to dump."
            )
            return
        if not self.runtime.server.is_connected:
            messagebox.showwarning(
                "Extension Not Connected",
                "Connect the browser extension before dumping.",
            )
            return

        out_dir = self._current_output_dir()
        self._set_busy(True, "Starting problem-by-problem dump...")
        self.progress.configure(mode="determinate", value=0)

        def _on_progress(msg: str, done: int, total: int) -> None:
            pct = int((done / max(1, total)) * 100)

            def _apply(text: str = msg, progress_pct: int = pct) -> None:
                self.progress.configure(value=progress_pct)
                self.status_label.configure(text=text[:38])

            self.root.after(0, _apply)

        def _on_problem_update(idx: str, flow: ProblemFlowState) -> None:
            def _apply(p_idx: str = idx, p_flow: ProblemFlowState = flow) -> None:
                self._update_single_problem_row(p_idx, p_flow)

            self.root.after(0, _apply)

        coro = self.runtime.dumper.dump_contest(
            self.current_contest,
            out_dir,
            selected_indices=set(self.selected_indices),
            options=self.dump_options,
            extra_steps=self._extra_steps(),
            on_progress=_on_progress,
            on_problem_update=_on_problem_update,
        )

        def _ok(dump_path: Path) -> None:
            self.last_dump_dir = dump_path
            self.progress.configure(value=100)
            self._set_busy(False, f"Saved to {dump_path}")
            messagebox.showinfo(
                "Dump Complete", f"Saved contest dump to:\n{dump_path}"
            )

        def _err(exc: Exception) -> None:
            self._set_busy(False, "Dump failed")
            if isinstance(exc, ExtensionNotConnectedError):
                messagebox.showerror(
                    "Disconnected", "Browser extension disconnected during dump."
                )
            else:
                messagebox.showerror("Dump Error", str(exc))

        self.runtime.submit(coro, self.root, _ok, _err)

    def _on_close(self) -> None:
        for win in list(self.detail_windows.values()):
            with contextlib.suppress(tk.TclError):
                win.win.destroy()
        self.detail_windows.clear()
        self.runtime.stop()
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0


def launch_gui(host: str = "127.0.0.1", port: int = 8765) -> int:
    app = CodeforcesDumperApp(host=host, port=port)
    return app.run()
