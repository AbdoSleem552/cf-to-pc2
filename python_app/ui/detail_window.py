from __future__ import annotations

import json
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import Literal

from ..cf_parser import DetectedProblem
from ..dumper import ProblemFlowState
from ..pipeline import is_step_valid_for_branch, resolve_active_branch
from .agent_chat import AgentChatPanel
from .graph_widget import PipelineGraphCanvas
from .theme import (
    PALETTE,
    STATUS_COLORS,
    enable_windows_polish,
    make_button,
    make_readonly_text,
    open_local_path,
    set_text,
)


def _format_files_info_body(problem: DetectedProblem, flow: ProblemFlowState) -> str:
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
                    *[
                        f"  [WARNING] {w.get('message')}"
                        for w in (vr.get("warnings") or [])
                    ],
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
                    *[
                        f"  {w.get('message')}"
                        for w in (chk_data.get("warnings") or [])
                    ],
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
                    *[
                        f"  {w.get('message')}"
                        for w in (idata.get("warnings") or [])
                    ],
                ]
            )
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass


def _format_scripts_body(prob_dir: Path | None) -> str:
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
        else "No generated scripts yet.\nRun 'Generate Tests (AI)' or 'Interactive Gen & Validator (AI)' to inspect scripts here."
    )


class ProblemWorkspacePanel(tk.Frame):
    """Simple single-page problem workspace switching cleanly between Workflow, Docs, and Agent Chat."""

    _ACTIONABLE_STEPS: tuple[tuple[str, str], ...] = (
        ("detect_type", "Detect Type (AI)"),
        ("pdf_extract", "Extract PDF (AI)"),
        ("generate_tests", "Generate Tests (AI)"),
        ("update_generator", "Update Generator (Cycle AI)"),
        ("dump_solutions", "Dump Solutions"),
        ("run_ac_pc2", "Run AC (PC^2)"),
        ("verify_outputs", "Verify Outputs"),
        ("check_wa", "Check WA (PC^2)"),
        ("check_tle", "Check TLE (PC^2)"),
        ("check_re", "Check RE (PC^2)"),
        ("checker_setup", "Checker Gen & Judge (AI)"),
        ("checker_test_ac", "Test Checker AC (42)"),
        ("checker_test_wrong", "Test Checker Wrong (43)"),
        ("interactive_setup", "Interactive Gen & Validator (AI)"),
        ("interactive_test_ac", "Test Interactive AC (42)"),
        ("interactive_test_wrong", "Test Interactive Wrong (43)"),
        ("comm_setup", "Comm Gen & Harness (AI)"),
        ("comm_test_ac", "Test Comm AC (42)"),
        ("comm_test_wrong", "Test Comm Wrong (43)"),
        ("output_only_setup", "Output-Only Prep & Judge (AI)"),
        ("output_only_test_ac", "Test Out-Only AC (42)"),
        ("output_only_test_wrong", "Test Out-Only Wrong (43)"),
    )
    NODE_TOGGLE_SPECS: tuple[tuple[str, str], ...] = (
        ("enable_ai_detect_type", "Type"),
        ("enable_pdf_extract", "PDF"),
        ("enable_dump_solutions", "Solutions"),
        ("enable_ai_generate_tests", "Gen Tests"),
        ("enable_run_ac_pc2", "Run AC"),
        ("enable_verify_outputs", "Verify"),
        ("enable_check_wa", "Check WA"),
        ("enable_check_tle", "Check TLE"),
        ("enable_check_re", "Check RE"),
        ("enable_custom_checker_pipeline", "Checker"),
        ("enable_interactive_pipeline", "Interactive"),
        ("enable_communication_pipeline", "Comm"),
        ("enable_output_only_pipeline", "Output-Only"),
    )

    def __init__(
        self,
        parent: tk.Misc,
        *,
        model_name: str = "gemini",
        backend_name: str = "",
        on_run_step: Callable[[str, str], None] | None = None,
        on_run_graph: Callable[[str], None] | None = None,
        on_run_from_step: Callable[[str, str], None] | None = None,
        on_stop_run: Callable[[], None] | None = None,
        on_send_chat: Callable[[str, str, set[str]], None] | None = None,
        on_clear_chat: Callable[[str], None] | None = None,
        on_popout: Callable[[str], None] | None = None,
        on_toggle_node: Callable[[str, bool], None] | None = None,
        on_open_models: Callable[[], None] | None = None,
        node_states: dict[str, bool] | None = None,
    ) -> None:
        super().__init__(parent, bg=PALETTE["bg"])
        self.problem: DetectedProblem | None = None
        self.flow: ProblemFlowState | None = None
        self._on_run_step = on_run_step
        self._on_run_graph = on_run_graph
        self._on_run_from_step = on_run_from_step
        self._on_stop_run = on_stop_run
        self._on_send_chat = on_send_chat
        self._on_clear_chat = on_clear_chat
        self._on_popout = on_popout
        self._on_toggle_node = on_toggle_node
        self._on_open_models = on_open_models
        self._backend_name = backend_name
        self._node_states: dict[str, bool] = {
            key: True if node_states is None else bool(node_states.get(key, True))
            for key, _ in self.NODE_TOGGLE_SPECS
        }
        self.node_buttons: dict[str, tk.Button] = {}

        self._graph_visible = True
        self._docs_visible = True
        self._view_mode: Literal["workflow", "docs", "chat"] = "workflow"
        self._last_stmt_content: str | None = None
        self._last_samples_content: str | None = None
        self._last_files_content: str | None = None
        self._last_scripts_content: str | None = None
        self._last_cycles_content: str | None = None

        self.win: tk.Misc = self
        self._build_ui(model_name)

    def _build_ui(self, model_name: str) -> None:
        # Workspace Top Header
        hdr = tk.Frame(self, bg=PALETTE["card"], padx=16, pady=10)
        hdr.pack(fill="x")

        left = tk.Frame(hdr, bg=PALETTE["card"])
        left.pack(side="left", fill="x", expand=True)

        self.title_lbl = tk.Label(
            left,
            text="Select a problem from the sidebar",
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Segoe UI", 12, "bold"),
            anchor="w",
        )
        self.title_lbl.pack(anchor="w")

        self.meta_lbl = tk.Label(
            left,
            text="Detect a contest/gym or click a problem row on the left to inspect its workflow, docs & agent chat",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.meta_lbl.pack(anchor="w", pady=(2, 0))

        right = tk.Frame(hdr, bg=PALETTE["card"])
        right.pack(side="right")

        self.cycle_pill = tk.Label(
            right,
            text="↺ 0",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=8,
            pady=4,
            font=("Consolas", 8, "bold"),
        )
        self.cycle_pill.pack(side="left", padx=(0, 6))

        self.status_pill = tk.Label(
            right,
            text="READY",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.status_pill.pack(side="left", padx=(0, 8))

        self.graph_toggle_btn = make_button(
            right,
            "▾ Graph",
            self._toggle_graph,
            padx=9,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.graph_toggle_btn.pack(side="left", padx=(0, 6))

        if self._on_run_graph is not None:
            self.run_graph_btn = make_button(
                right,
                "▸ Run Graph",
                self._trigger_run_graph,
                bg=PALETTE["accent"],
                hover_bg=PALETTE["accent_hover"],
                fg="#ffffff",
                padx=12,
                pady=4,
            )
            self.run_graph_btn.pack(side="left", padx=(0, 6))

        if self._on_run_from_step is not None:
            self.start_from_menu = tk.Menu(
                self,
                tearoff=0,
                bg=PALETTE["surface"],
                fg=PALETTE["text"],
                activebackground=PALETTE["accent"],
                activeforeground="#ffffff",
                disabledforeground=PALETTE["muted"],
                relief="flat",
                bd=1,
                font=("Segoe UI", 9),
            )
            self.start_from_btn = make_button(
                right,
                "Start From ▾",
                self._open_start_from_menu,
                padx=10,
                pady=4,
            )
            self.start_from_btn.pack(side="left", padx=(0, 6))

        if self._on_stop_run is not None:
            self.stop_btn = make_button(
                right,
                "⏹ Stop",
                self._trigger_stop,
                bg=PALETTE["error"],
                hover_bg="#dc2626",
                fg="#ffffff",
                padx=10,
                pady=4,
                font=("Segoe UI", 8, "bold"),
            )
            self.stop_btn.configure(state="disabled")
            self.stop_btn.pack(side="left", padx=(0, 6))

        if self._on_run_step is not None:
            self.step_menu = tk.Menu(
                self,
                tearoff=0,
                bg=PALETTE["surface"],
                fg=PALETTE["text"],
                activebackground=PALETTE["accent"],
                activeforeground="#ffffff",
                relief="flat",
                bd=1,
                font=("Segoe UI", 9),
            )
            for s_key, s_label in self._ACTIONABLE_STEPS:
                def _pick(key: str = s_key) -> None:
                    self._trigger_single_step(key)

                self.step_menu.add_command(label=s_label, command=_pick)

            self.step_menu_btn = make_button(
                right,
                "Run Step ▾",
                self._open_step_menu,
                padx=10,
                pady=4,
            )
            self.step_menu_btn.pack(side="left", padx=(0, 6))

        make_button(
            right,
            "Folder",
            self._open_problem_folder,
            padx=9,
            pady=4,
        ).pack(side="left")

        tk.Frame(self, bg=PALETTE["border"], height=1).pack(fill="x")

        # Single-page container: displays one focused view at a time ("workflow" | "docs" | "chat")
        self.content_stage = tk.Frame(self, bg=PALETTE["bg"])
        self.content_stage.pack(fill="both", expand=True)

        # Page View 1: Workflow (Nodes bar + Graph Canvas + Steps & Cycle History)
        self.workflow_view = tk.Frame(self.content_stage, bg=PALETTE["bg"])

        self.graph_wrap = tk.Frame(self.workflow_view, bg=PALETTE["bg"], padx=12, pady=8)
        self.graph_wrap.pack(fill="x")

        if self._on_toggle_node is not None:
            self.nodes_bar = tk.Frame(self.graph_wrap, bg=PALETTE["bg"])
            self.nodes_bar.pack(fill="x", padx=6, pady=(0, 6))
            row1 = tk.Frame(self.nodes_bar, bg=PALETTE["bg"])
            row1.pack(fill="x", pady=(0, 3))
            row2 = tk.Frame(self.nodes_bar, bg=PALETTE["bg"])
            row2.pack(fill="x")
            tk.Label(
                row1,
                text="NODES",
                bg=PALETTE["bg"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 8, "bold"),
            ).pack(side="left", padx=(0, 8))

            def _make_node_cmd(node_key: str) -> Callable[[], None]:
                return lambda: self._handle_node_toggle(node_key)

            for idx, (attr_key, short_lbl) in enumerate(self.NODE_TOGGLE_SPECS):
                target_row = row1 if idx < 9 else row2
                btn = tk.Button(
                    target_row,
                    text=short_lbl,
                    command=_make_node_cmd(attr_key),
                    relief="flat",
                    bd=0,
                    padx=8,
                    pady=2,
                    cursor="hand2",
                    font=("Segoe UI", 8),
                )
                btn.pack(side="left", padx=(0, 5))
                self.node_buttons[attr_key] = btn
            self._refresh_node_pills()

        self.graph_canvas = PipelineGraphCanvas(
            self.graph_wrap, on_node_click=self._on_graph_node_click
        )
        self.graph_canvas.pack(fill="x")

        # Optional User Hints / Wrong Code Feedback bar for AI generator refinement
        fb_bar = tk.Frame(
            self.graph_wrap,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=10,
            pady=6,
        )
        fb_bar.pack(fill="x", pady=(6, 0))
        tk.Label(
            fb_bar,
            text="HINTS / WRONG CODE",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 8))
        self.hints_text = tk.Text(
            fb_bar,
            height=2,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            wrap="word",
            font=("Consolas", 8),
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        self.hints_text.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.refine_feedback_btn = make_button(
            fb_bar,
            "Refine w/ Feedback",
            lambda: self._trigger_single_step("update_generator"),
            bg=PALETTE["surface"],
            hover_bg=PALETTE["accent"],
            fg=PALETTE["text"],
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.refine_feedback_btn.pack(side="right")

        self.steps_frame = tk.Frame(self.workflow_view, bg=PALETTE["bg"], padx=14, pady=8)
        self.steps_frame.pack(fill="both", expand=True)

        steps_top = tk.Frame(self.steps_frame, bg=PALETTE["bg"])
        steps_top.pack(fill="both", expand=True)

        self.steps_tree = ttk.Treeview(
            steps_top,
            columns=("order", "step", "visits", "status", "duration", "detail"),
            show="headings",
            style="Dark.Treeview",
        )
        col_specs: tuple[tuple[str, str, int, Literal["center", "w"], bool], ...] = (
            ("order", "#", 32, "center", False),
            ("step", "Node", 148, "w", False),
            ("visits", "Runs", 48, "center", False),
            ("status", "Status", 82, "center", False),
            ("duration", "Time", 68, "center", False),
            ("detail", "Detail", 240, "w", True),
        )
        for col, heading, width, anchor, stretch in col_specs:
            self.steps_tree.heading(col, text=heading)
            self.steps_tree.column(col, width=width, anchor=anchor, stretch=stretch)

        for status_name, color in STATUS_COLORS.items():
            self.steps_tree.tag_configure(status_name, foreground=color)

        steps_scroll = ttk.Scrollbar(
            steps_top, orient="vertical", command=self.steps_tree.yview
        )
        self.steps_tree.configure(yscrollcommand=steps_scroll.set)
        self.steps_tree.pack(side="left", fill="both", expand=True)
        steps_scroll.pack(side="right", fill="y")

        cycles_box = tk.Frame(
            self.steps_frame,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=12,
            pady=8,
        )
        cycles_box.pack(fill="x", pady=(8, 0))
        tk.Label(
            cycles_box,
            text="CYCLE HISTORY",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x")
        self.cycles_lbl = tk.Label(
            cycles_box,
            text="No feedback cycles triggered yet.",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Consolas", 8),
            anchor="w",
            justify="left",
        )
        self.cycles_lbl.pack(fill="x", pady=(2, 0))

        # Page View 2: Docs & Code (Statement, Samples, Scripts, Files & Info)
        self.docs_pane = tk.Frame(self.content_stage, bg=PALETTE["bg"], padx=10, pady=8)
        self.notebook = ttk.Notebook(self.docs_pane, style="Dark.TNotebook")
        self.notebook.pack(fill="both", expand=True)

        stmt_frame, self.statement_text = make_readonly_text(
            self.notebook, font=("Segoe UI", 10)
        )
        samples_frame, self.samples_text = make_readonly_text(self.notebook)
        scripts_frame, self.scripts_text = make_readonly_text(self.notebook)
        files_frame, self.files_text = make_readonly_text(self.notebook)

        self.notebook.add(stmt_frame, text="Statement")
        self.notebook.add(samples_frame, text="Samples")
        self.notebook.add(scripts_frame, text="Scripts")
        self.notebook.add(files_frame, text="Files & Info")

        # Page View 3: Focused Agent Chat Page
        self.chat_panel = AgentChatPanel(
            self.content_stage,
            model_name=model_name,
            backend_name=self._backend_name,
            on_send=self._handle_send_chat,
            on_clear=self._handle_clear_chat,
            on_toggle_focus=None,
            on_open_models=self._on_open_models,
        )
        self.chat_text = self.chat_panel.chat_text

        self.set_view_mode("workflow")

    def set_view_mode(self, mode: Literal["workflow", "docs", "chat"]) -> None:
        """Show only one simple, focused workspace view at a time."""
        self._view_mode = mode
        for view in (self.workflow_view, self.docs_pane, self.chat_panel):
            view.pack_forget()
        if mode == "workflow":
            self.workflow_view.pack(fill="both", expand=True)
        elif mode == "docs":
            self.docs_pane.pack(fill="both", expand=True)
            self._docs_visible = True
        else:
            self.chat_panel.pack(fill="both", expand=True)
            self._docs_visible = False

    def _toggle_graph(self) -> None:
        self._graph_visible = not self._graph_visible
        if self._graph_visible:
            self.graph_wrap.pack(fill="x", before=self.steps_frame)
            self.graph_toggle_btn.configure(text="▾ Graph")
        else:
            self.graph_wrap.pack_forget()
            self.graph_toggle_btn.configure(text="▸ Graph")

    def _handle_node_toggle(self, attr_key: str) -> None:
        new_val = not self._node_states.get(attr_key, True)
        self._node_states[attr_key] = new_val
        self._refresh_node_pills()
        if self._on_toggle_node is not None:
            self._on_toggle_node(attr_key, new_val)

    def sync_node_toggles(self, node_states: dict[str, bool]) -> None:
        for attr_key, _ in self.NODE_TOGGLE_SPECS:
            if attr_key in node_states:
                self._node_states[attr_key] = bool(node_states[attr_key])
        self._refresh_node_pills()

    def get_ai_hints(self) -> str:
        """Return optional user hints / pasted wrong-code feedback for AI generator steps."""
        return str(self.hints_text.get("1.0", "end")).strip()

    def _refresh_node_pills(self) -> None:
        for attr_key, short_lbl in self.NODE_TOGGLE_SPECS:
            btn = self.node_buttons.get(attr_key)
            if btn is None:
                continue
            active = self._node_states.get(attr_key, True)
            btn.configure(
                text=f"● {short_lbl}" if active else f"○ {short_lbl}",
                bg="#332722" if active else PALETTE["surface"],
                fg=PALETTE["text"] if active else PALETTE["muted"],
                activebackground="#3d2d26" if active else PALETTE["surface_alt"],
                activeforeground=PALETTE["text"],
                highlightthickness=1,
                highlightbackground=PALETTE["accent"] if active else PALETTE["border"],
            )

    def _toggle_docs_pane(self) -> None:
        self._docs_visible = not self._docs_visible
        self.set_view_mode("docs" if self._docs_visible else "chat")

    def _handle_send_chat(self, prompt_text: str, context_keys: set[str]) -> None:
        if self.problem is not None and self._on_send_chat is not None:
            self._on_send_chat(self.problem.index, prompt_text, context_keys)

    def _handle_clear_chat(self) -> None:
        if self.problem is not None and self._on_clear_chat is not None:
            self._on_clear_chat(self.problem.index)

    def _trigger_popout(self) -> None:
        if self.problem is not None and self._on_popout is not None:
            self._on_popout(self.problem.index)

    def _open_step_menu(self) -> None:
        if self.problem is None:
            return
        bx = self.step_menu_btn.winfo_rootx()
        by = self.step_menu_btn.winfo_rooty() + self.step_menu_btn.winfo_height()
        self.step_menu.tk_popup(bx, by)

    def _active_branch_name(self) -> str:
        if self.flow is not None and self.flow.output_dir is not None:
            return resolve_active_branch(self.flow.output_dir)
        return "standard"

    def _refresh_start_from_menu(self) -> None:
        if self._on_run_from_step is None or not hasattr(self, "start_from_menu"):
            return
        self.start_from_menu.delete(0, "end")
        branch = self._active_branch_name()
        for s_key, s_label in self._ACTIONABLE_STEPS:
            if s_key == "update_generator":
                continue
            valid, _ = is_step_valid_for_branch(s_key, branch)

            def _pick(key: str = s_key) -> None:
                self._trigger_run_from_step(key)

            self.start_from_menu.add_command(
                label=s_label if valid else f"{s_label} ({branch} only)",
                state="normal" if valid else "disabled",
                command=_pick,
            )

    def _open_start_from_menu(self) -> None:
        if self.problem is None:
            return
        self._refresh_start_from_menu()
        bx = self.start_from_btn.winfo_rootx()
        by = self.start_from_btn.winfo_rooty() + self.start_from_btn.winfo_height()
        self.start_from_menu.tk_popup(bx, by)

    def _trigger_run_from_step(self, step_key: str) -> None:
        if self.problem is not None and self._on_run_from_step is not None:
            self.set_view_mode("workflow")
            self._on_run_from_step(self.problem.index, step_key)

    def _trigger_stop(self) -> None:
        if self._on_stop_run is not None:
            self._on_stop_run()

    def set_running_busy(self, busy: bool) -> None:
        if hasattr(self, "stop_btn"):
            self.stop_btn.configure(state="normal" if busy else "disabled")
        if hasattr(self, "run_graph_btn"):
            self.run_graph_btn.configure(state="disabled" if busy else "normal")
        if hasattr(self, "start_from_btn"):
            self.start_from_btn.configure(state="disabled" if busy else "normal")
        if hasattr(self, "step_menu_btn"):
            self.step_menu_btn.configure(state="disabled" if busy else "normal")

    def _on_graph_node_click(self, step_key: str) -> None:
        if self.problem is None:
            return
        actionable_keys = {k for k, _ in self._ACTIONABLE_STEPS}
        if step_key in actionable_keys or step_key == "finish":
            self._trigger_single_step(step_key)

    def _trigger_run_graph(self) -> None:
        if self.problem is not None and self._on_run_graph is not None:
            self.set_view_mode("workflow")
            self._on_run_graph(self.problem.index)

    def _trigger_single_step(self, step_key: str) -> None:
        if self.problem is not None and self._on_run_step is not None:
            self.set_view_mode("workflow")
            self._on_run_step(self.problem.index, step_key)

    def show_live_chat_tab(self) -> None:
        self.chat_panel.input_text.focus_set()

    def focus(self) -> None:
        self.chat_panel.input_text.focus_set()

    def _open_problem_folder(self) -> None:
        if self.flow is not None and self.flow.output_dir is not None:
            open_local_path(self.flow.output_dir, self)

    def set_model_name(self, model_name: str, *, backend_name: str = "") -> None:
        self._backend_name = backend_name
        self.chat_panel.set_model_name(model_name, backend_name=backend_name)

    def clear_selection(self) -> None:
        self.problem = None
        self.flow = None
        self.title_lbl.configure(text="Select a problem from the sidebar")
        self.meta_lbl.configure(
            text="Detect a contest/gym or click a problem row on the left to inspect its workflow, docs & agent chat"
        )
        self.status_pill.configure(text="READY", fg=PALETTE["muted"])
        self.cycle_pill.configure(text="↺ 0", fg=PALETTE["muted"])

    def update_state(
        self, problem: DetectedProblem, flow: ProblemFlowState, *, force_chat: bool = False
    ) -> None:
        self.problem = problem
        self.flow = flow

        self.title_lbl.configure(text=f"{problem.index}. {problem.name}")
        limits = problem.limits_summary() or "Limits not parsed"
        folder_str = str(flow.output_dir) if flow.output_dir else "(not set)"
        self.meta_lbl.configure(text=f"{limits}   •   {folder_str}")

        status_color = STATUS_COLORS.get(flow.overall_status, PALETTE["muted"])
        self.status_pill.configure(
            text=flow.overall_status.upper(),
            fg=status_color,
        )
        cycle_fg = PALETTE["warn"] if flow.cycle_count > 0 else PALETTE["muted"]
        self.cycle_pill.configure(
            text=f"↺ {flow.cycle_count} cycle{'s' if flow.cycle_count != 1 else ''}",
            fg=cycle_fg,
        )
        self.graph_canvas.update_flow(flow)

        for item in self.steps_tree.get_children():
            self.steps_tree.delete(item)
        for idx, step in enumerate(flow.steps, start=1):
            dur = f"{step.duration_ms} ms" if step.duration_ms is not None else "-"
            runs_txt = f"×{step.visits}" if step.visits > 0 else "-"
            self.steps_tree.insert(
                "",
                "end",
                values=(
                    idx,
                    step.label,
                    runs_txt,
                    step.status.upper(),
                    dur,
                    step.detail or "-",
                ),
                tags=(step.status,),
            )

        if flow.cycle_history:
            cycles_txt = "\n".join(
                f"Cycle #{c.get('cycle')}: {c.get('from')} ↺ {c.get('to')} — {c.get('reason')}"
                for c in flow.cycle_history
            )
            cycles_fg = PALETTE["warn"]
        else:
            cycles_txt = "No feedback cycles triggered yet."
            cycles_fg = PALETTE["muted"]
        if cycles_txt != self._last_cycles_content:
            self._last_cycles_content = cycles_txt
            self.cycles_lbl.configure(text=cycles_txt, fg=cycles_fg)

        stmt_body = (
            problem.statement_text
            if problem.statement_text
            else f"{problem.index}. {problem.name}\n"
            f"URL: {problem.url}\n"
            f"Limits: {limits}\n\n"
            "Statement has not been fetched yet or this problem uses a PDF statement."
        )
        if stmt_body != self._last_stmt_content:
            self._last_stmt_content = stmt_body
            set_text(self.statement_text, stmt_body)

        if problem.samples:
            blocks = [
                f"=== Sample {s.index} Input ===\n{s.input_text.rstrip()}\n\n"
                f"=== Sample {s.index} Output ===\n{s.output_text.rstrip()}\n"
                for s in problem.samples
            ]
            samples_body = "\n".join(blocks)
        else:
            samples_body = "No sample tests detected for this problem."
        if samples_body != self._last_samples_content:
            self._last_samples_content = samples_body
            set_text(self.samples_text, samples_body)

        scripts_body = _format_scripts_body(flow.output_dir)
        if scripts_body != self._last_scripts_content:
            self._last_scripts_content = scripts_body
            set_text(self.scripts_text, scripts_body)

        files_body = _format_files_info_body(problem, flow)
        if files_body != self._last_files_content:
            self._last_files_content = files_body
            set_text(self.files_text, files_body)

        self.chat_panel.render_flow(flow, force=force_chat)


class ProblemDetailWindow:
    """Optional standalone popped-out window wrapping `ProblemWorkspacePanel`."""

    def __init__(
        self,
        master: tk.Tk,
        problem: DetectedProblem,
        flow: ProblemFlowState,
        on_close: Callable[[str], None],
        *,
        model_name: str = "gemini",
        on_run_step: Callable[[str, str], None] | None = None,
        on_run_graph: Callable[[str], None] | None = None,
        on_run_from_step: Callable[[str, str], None] | None = None,
        on_stop_run: Callable[[], None] | None = None,
        on_send_chat: Callable[[str, str, set[str]], None] | None = None,
        on_clear_chat: Callable[[str], None] | None = None,
        on_toggle_node: Callable[[str, bool], None] | None = None,
        node_states: dict[str, bool] | None = None,
    ) -> None:
        self.problem = problem
        self.flow = flow
        self._on_close_cb = on_close

        self.win = tk.Toplevel(master)
        enable_windows_polish(self.win)
        self.win.title(f"{problem.index} — {problem.name}")
        try:
            self.win.state("zoomed")
        except tk.TclError:
            self.win.geometry("1280x820")
        self.win.minsize(820, 580)
        self.win.configure(bg=PALETTE["bg"])
        self.win.protocol("WM_DELETE_WINDOW", self._handle_close)

        self.panel = ProblemWorkspacePanel(
            self.win,
            model_name=model_name,
            on_run_step=on_run_step,
            on_run_graph=on_run_graph,
            on_send_chat=on_send_chat,
            on_clear_chat=on_clear_chat,
            on_toggle_node=on_toggle_node,
            node_states=node_states,
        )
        self.panel.pack(fill="both", expand=True)

        self.status_pill = self.panel.status_pill
        self.cycle_pill = self.panel.cycle_pill
        self.graph_canvas = self.panel.graph_canvas
        self.chat_text = self.panel.chat_text
        self.steps_tree = self.panel.steps_tree

        self.update_state(problem, flow)

    def show_live_chat_tab(self) -> None:
        self.panel.show_live_chat_tab()

    def focus(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def _handle_close(self) -> None:
        self._on_close_cb(self.problem.index)
        self.win.destroy()

    def update_state(
        self, problem: DetectedProblem, flow: ProblemFlowState, *, force_chat: bool = False
    ) -> None:
        self.problem = problem
        self.flow = flow
        self.panel.update_state(problem, flow, force_chat=force_chat)
