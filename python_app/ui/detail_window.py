from __future__ import annotations

import json
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk
from typing import Literal

from ..cf_parser import DetectedProblem
from ..dumper import ProblemFlowState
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


class ProblemDetailWindow:
    """Clean developer detail window showing interactive workflow graph, live chat, and files."""

    _ACTIONABLE_STEPS: tuple[tuple[str, str], ...] = (
        ("detect_type", "Detect Type (AI)"),
        ("generate_tests", "Generate Tests (AI)"),
        ("update_generator", "Update Generator (Cycle AI)"),
        ("dump_solutions", "Dump Solutions"),
        ("run_ac_pc2", "Run AC (PC^2)"),
        ("verify_outputs", "Verify Outputs"),
        ("check_wa", "Check WA (PC^2)"),
        ("check_tle", "Check TLE (PC^2)"),
        ("check_re", "Check RE (PC^2)"),
        ("interactive_setup", "Interactive Gen & Validator (AI)"),
        ("interactive_test_ac", "Test Interactive AC (42)"),
        ("interactive_test_wrong", "Test Interactive Wrong (43)"),
    )

    def __init__(
        self,
        master: tk.Tk,
        problem: DetectedProblem,
        flow: ProblemFlowState,
        on_close: Callable[[str], None],
        on_run_step: Callable[[str, str], None] | None = None,
        on_run_graph: Callable[[str], None] | None = None,
    ) -> None:
        self.problem = problem
        self.flow = flow
        self._on_close_cb = on_close
        self._on_run_step = on_run_step
        self._on_run_graph = on_run_graph
        self._last_chat_sig: tuple[int, int] = (-1, -1)
        self._last_stmt_content: str | None = None
        self._last_samples_content: str | None = None
        self._last_files_content: str | None = None
        self._last_cycles_content: str | None = None

        self.win = tk.Toplevel(master)
        enable_windows_polish(self.win)
        self.win.title(f"{problem.index} — {problem.name}")
        self.win.geometry("940x710")
        self.win.minsize(740, 560)
        self.win.configure(bg=PALETTE["bg"])
        self.win.protocol("WM_DELETE_WINDOW", self._handle_close)

        self._build_ui()
        self.update_state(problem, flow)

    def _build_ui(self) -> None:
        outer = tk.Frame(self.win, bg=PALETTE["bg"], padx=16, pady=14)
        outer.pack(fill="both", expand=True)

        hdr = tk.Frame(outer, bg=PALETTE["bg"])
        hdr.pack(fill="x", pady=(0, 10))

        left = tk.Frame(hdr, bg=PALETTE["bg"])
        left.pack(side="left", fill="x", expand=True)

        self.title_lbl = tk.Label(
            left,
            text="",
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        )
        self.title_lbl.pack(anchor="w")

        self.meta_lbl = tk.Label(
            left,
            text="",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        )
        self.meta_lbl.pack(anchor="w", pady=(2, 0))

        right = tk.Frame(hdr, bg=PALETTE["bg"])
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
            text="PENDING",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.status_pill.pack(side="left", padx=(0, 8))

        if self._on_run_graph is not None:
            make_button(
                right,
                "Run Graph",
                self._trigger_run_graph,
                bg=PALETTE["accent"],
                hover_bg=PALETTE["accent_hover"],
                padx=12,
                pady=4,
            ).pack(side="left", padx=(0, 6))

        if self._on_run_step is not None:
            self.step_menu = tk.Menu(
                self.win,
                tearoff=0,
                bg=PALETTE["surface"],
                fg=PALETTE["text"],
                activebackground=PALETTE["accent"],
                activeforeground=PALETTE["text"],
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
            "Open Folder",
            self._open_problem_folder,
            padx=10,
            pady=4,
        ).pack(side="left")

        self.graph_canvas = PipelineGraphCanvas(
            outer, on_node_click=self._on_graph_node_click
        )
        self.graph_canvas.pack(fill="x", pady=(0, 10))

        self.notebook = ttk.Notebook(outer, style="Dark.TNotebook")
        self.notebook.pack(fill="both", expand=True)

        stmt_frame, self.statement_text = make_readonly_text(self.notebook)
        samples_frame, self.samples_text = make_readonly_text(self.notebook)
        steps_frame = tk.Frame(self.notebook, bg=PALETTE["card"], padx=8, pady=8)
        self.chat_tab, self.chat_text = make_readonly_text(self.notebook)
        files_frame, self.files_text = make_readonly_text(self.notebook)

        self.notebook.add(stmt_frame, text="Statement")
        self.notebook.add(samples_frame, text="Samples")
        self.notebook.add(steps_frame, text="Steps & Cycles")
        self.notebook.add(self.chat_tab, text="Live Chat")
        self.notebook.add(files_frame, text="Files & Info")

        self._configure_chat_tags()

        steps_top = tk.Frame(steps_frame, bg=PALETTE["card"])
        steps_top.pack(fill="both", expand=True)

        self.steps_tree = ttk.Treeview(
            steps_top,
            columns=("order", "step", "visits", "status", "duration", "detail"),
            show="headings",
            style="Dark.Treeview",
        )
        col_specs: tuple[tuple[str, str, int, Literal["center", "w"], bool], ...] = (
            ("order", "#", 36, "center", False),
            ("step", "Node", 148, "w", False),
            ("visits", "Runs", 48, "center", False),
            ("status", "Status", 80, "center", False),
            ("duration", "Time", 68, "center", False),
            ("detail", "Detail", 340, "w", True),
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
            steps_frame,
            bg=PALETTE["bg"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=10,
            pady=6,
        )
        cycles_box.pack(fill="x", pady=(8, 0))
        tk.Label(
            cycles_box,
            text="CYCLE HISTORY",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(fill="x")
        self.cycles_lbl = tk.Label(
            cycles_box,
            text="No feedback cycles triggered yet.",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Consolas", 8),
            anchor="w",
            justify="left",
        )
        self.cycles_lbl.pack(fill="x", pady=(2, 0))

    def _open_step_menu(self) -> None:
        bx = self.step_menu_btn.winfo_rootx()
        by = self.step_menu_btn.winfo_rooty() + self.step_menu_btn.winfo_height()
        self.step_menu.tk_popup(bx, by)

    def _on_graph_node_click(self, step_key: str) -> None:
        actionable_keys = {k for k, _ in self._ACTIONABLE_STEPS}
        if step_key in actionable_keys or step_key == "finish":
            self._trigger_single_step(step_key)

    def _trigger_run_graph(self) -> None:
        if self._on_run_graph is not None:
            self.show_live_chat_tab()
            self._on_run_graph(self.problem.index)

    def _trigger_single_step(self, step_key: str) -> None:
        if self._on_run_step is not None:
            self.show_live_chat_tab()
            self._on_run_step(self.problem.index, step_key)

    def _configure_chat_tags(self) -> None:
        self.chat_text.tag_configure("meta", foreground=PALETTE["muted"])
        for tag, color in (
            ("role_step", "#38bdf8"),
            ("role_prompt", "#fbbf24"),
            ("role_model", "#4ade80"),
            ("role_tool", "#c084fc"),
            ("role_retry", "#fb923c"),
            ("role_error", "#f87171"),
        ):
            self.chat_text.tag_configure(
                tag, foreground=color, font=("Consolas", 10, "bold")
            )
        self.chat_text.tag_configure(
            "role_thought", foreground="#94a3b8", font=("Consolas", 9, "italic")
        )
        self.chat_text.tag_configure("body", foreground=PALETTE["text"])
        self.chat_text.tag_configure(
            "thought_body", foreground="#94a3b8", font=("Consolas", 9, "italic")
        )

    def show_live_chat_tab(self) -> None:
        self.notebook.select(self.chat_tab)

    def _render_chat_log(self, flow: ProblemFlowState) -> None:
        sig = (
            len(flow.chat_log),
            len(flow.chat_log[-1].text) if flow.chat_log else 0,
        )
        if sig == self._last_chat_sig:
            return
        self._last_chat_sig = sig

        at_bottom = self.chat_text.yview()[1] >= 0.95 or len(flow.chat_log) <= 1
        self.chat_text.configure(state="normal")
        self.chat_text.delete("1.0", "end")

        if not flow.chat_log:
            self.chat_text.insert(
                "end",
                "No step or model chat yet.\n"
                "Run Dump or click 'Detect Type (AI)' above to watch live interaction between each step and the model.\n",
                "meta",
            )
        else:
            role_labels = {
                "step": "STEP",
                "prompt": "STEP -> MODEL",
                "thought": "MODEL THINKING",
                "model": "MODEL",
                "tool": "TOOL",
                "retry": "RETRY",
                "error": "ERROR",
            }
            for entry in flow.chat_log:
                label = role_labels.get(entry.role, entry.role.upper())
                role_tag = f"role_{entry.role}"
                body_tag = "thought_body" if entry.role == "thought" else "body"
                self.chat_text.insert("end", f"[{entry.timestamp}] ", "meta")
                self.chat_text.insert("end", f"[{label}] ", role_tag)
                self.chat_text.insert("end", f"({entry.step_label})\n", "meta")
                text_body = (
                    entry.text if entry.text.endswith("\n") else entry.text + "\n"
                )
                self.chat_text.insert("end", text_body + "\n", body_tag)

        if at_bottom:
            self.chat_text.see("end")
        self.chat_text.configure(state="disabled")

    def focus(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def _open_problem_folder(self) -> None:
        if self.flow.output_dir is not None:
            open_local_path(self.flow.output_dir, self.win)

    def _handle_close(self) -> None:
        self._on_close_cb(self.problem.index)
        self.win.destroy()

    def update_state(self, problem: DetectedProblem, flow: ProblemFlowState) -> None:
        self.problem = problem
        self.flow = flow

        self.title_lbl.configure(text=f"{problem.index}. {problem.name}")
        limits = problem.limits_summary() or "Limits not parsed"
        folder_str = str(flow.output_dir) if flow.output_dir else "(not set)"
        self.meta_lbl.configure(text=f"{limits}   •   Folder: {folder_str}")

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

        files_body = _format_files_info_body(problem, flow)
        if files_body != self._last_files_content:
            self._last_files_content = files_body
            set_text(self.files_text, files_body)

        self._render_chat_log(flow)
