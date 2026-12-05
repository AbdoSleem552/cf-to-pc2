from __future__ import annotations

import asyncio
import contextlib
import ctypes
import json
import logging
import os
import sys
import threading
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
from .cf_parser import DetectedContest, DetectedProblem, ParsedTarget
from .config import REPO_ROOT, load_config
from .dumper import (
    DEFAULT_STEPS,
    ContestDumper,
    DumpOptions,
    PipelineStep,
    ProblemFlowState,
    SkipStep,
    StepRecord,
    clear_contest_step_cache,
    is_interactive_problem_dir,
    save_problem_step_cache,
)
from .graph_widget import PipelineGraphCanvas
from .models import BridgeError, ExtensionNotConnectedError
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
from .server import CodeforcesBridgeServer
from .solutions_dumper import (
    SolutionDumpConfig,
    SolutionFetcher,
    make_dump_solutions_pipeline_step,
)

logger = logging.getLogger("cf_bridge.gui")

PALETTE = {
    "bg": "#0b0e14",
    "card": "#12161f",
    "surface": "#181d29",
    "surface_alt": "#222938",
    "border": "#262e3f",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "success": "#059669",
    "success_hover": "#047857",
    "warn": "#f59e0b",
    "error": "#ef4444",
    "text": "#f1f5f9",
    "muted": "#8896ab",
}

STATUS_COLORS = {
    "pending": PALETTE["muted"],
    "queued": PALETTE["muted"],
    "running": "#60a5fa",
    "done": "#10b981",
    "skipped": "#64748b",
    "failed": PALETTE["error"],
}


def _enable_windows_polish(root: tk.Misc) -> None:
    if sys.platform != "win32":
        return
    with contextlib.suppress(OSError, AttributeError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    with contextlib.suppress(OSError, AttributeError):
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4
        )


def _open_local_path(path: Path, parent: tk.Misc) -> None:
    if not path.exists():
        messagebox.showinfo("Folder Not Created Yet", str(path), parent=parent)
        return
    try:
        if sys.platform == "win32":
            os.startfile(str(path))
        else:
            messagebox.showinfo("Path", str(path), parent=parent)
    except OSError as exc:
        messagebox.showerror("Open Folder Error", str(exc), parent=parent)


def _make_button(
    parent: tk.Misc,
    text: str,
    command: Callable[[], None],
    *,
    bg: str = PALETTE["surface"],
    hover_bg: str = PALETTE["surface_alt"],
    fg: str = PALETTE["text"],
    padx: int = 12,
    pady: int = 6,
    font: tuple[str, int, str] | tuple[str, int] = ("Segoe UI", 9, "bold"),
    outline: bool = True,
) -> tk.Button:
    is_accent = bg != PALETTE["surface"]
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        relief="flat",
        bd=0,
        highlightthickness=1 if (outline and not is_accent) else 0,
        highlightbackground=PALETTE["border"],
        padx=padx,
        pady=pady,
        cursor="hand2",
        font=font,
    )
    btn.bind(
        "<Enter>",
        lambda _e: btn.configure(bg=hover_bg) if btn["state"] != "disabled" else None,
    )
    btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
    return btn


def _make_readonly_text(parent: tk.Misc) -> tuple[tk.Frame, tk.Text]:
    frame = tk.Frame(parent, bg=PALETTE["card"])
    txt = tk.Text(
        frame,
        bg=PALETTE["bg"],
        fg=PALETTE["text"],
        insertbackground=PALETTE["text"],
        relief="flat",
        wrap="word",
        padx=12,
        pady=12,
        font=("Consolas", 10),
        state="disabled",
    )
    scroll = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
    txt.configure(yscrollcommand=scroll.set)
    txt.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    return frame, txt


def _set_text(widget: tk.Text, content: str) -> None:
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", content)
    widget.configure(state="disabled")


class _BridgeRuntime:
    """Runs CodeforcesBridgeServer inside a background asyncio thread."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.server = CodeforcesBridgeServer(host=host, port=port)
        self.dumper = ContestDumper(self.server)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._startup_error: Exception | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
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

    def submit(
        self,
        coro: Coroutine[Any, Any, Any],
        tk_root: tk.Tk,
        on_success: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        if self._loop is None:
            on_error(RuntimeError("Background asyncio loop is not running."))
            return
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)

        def _done(done_fut: Any) -> None:
            try:
                res = done_fut.result()

                def _deliver_ok() -> None:
                    on_success(res)

                tk_root.after(0, _deliver_ok)
            except (BridgeError, ValueError, OSError, RuntimeError, LookupError) as exc:

                def _deliver_err(captured: Exception = exc) -> None:
                    on_error(captured)

                tk_root.after(0, _deliver_err)

        fut.add_done_callback(_done)

    def stop(self) -> None:
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=3.0)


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
        _enable_windows_polish(self.win)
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

        # Clean single-row header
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
            _make_button(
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

            self.step_menu_btn = _make_button(
                right,
                "Run Step ▾",
                self._open_step_menu,
                padx=10,
                pady=4,
            )
            self.step_menu_btn.pack(side="left", padx=(0, 6))

        _make_button(
            right,
            "Open Folder",
            self._open_problem_folder,
            padx=10,
            pady=4,
        ).pack(side="left")

        # Interactive Workflow Graph Panel
        self.graph_canvas = PipelineGraphCanvas(
            outer, on_node_click=self._on_graph_node_click
        )
        self.graph_canvas.pack(fill="x", pady=(0, 10))

        # Tabs
        self.notebook = ttk.Notebook(outer, style="Dark.TNotebook")
        self.notebook.pack(fill="both", expand=True)

        stmt_frame, self.statement_text = _make_readonly_text(self.notebook)
        samples_frame, self.samples_text = _make_readonly_text(self.notebook)
        steps_frame = tk.Frame(self.notebook, bg=PALETTE["card"], padx=8, pady=8)
        self.chat_tab, self.chat_text = _make_readonly_text(self.notebook)
        files_frame, self.files_text = _make_readonly_text(self.notebook)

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
        self.steps_tree.heading("order", text="#")
        self.steps_tree.heading("step", text="Node")
        self.steps_tree.heading("visits", text="Runs")
        self.steps_tree.heading("status", text="Status")
        self.steps_tree.heading("duration", text="Time")
        self.steps_tree.heading("detail", text="Detail")

        self.steps_tree.column("order", width=36, anchor="center", stretch=False)
        self.steps_tree.column("step", width=148, anchor="w", stretch=False)
        self.steps_tree.column("visits", width=48, anchor="center", stretch=False)
        self.steps_tree.column("status", width=80, anchor="center", stretch=False)
        self.steps_tree.column("duration", width=68, anchor="center", stretch=False)
        self.steps_tree.column("detail", width=340, anchor="w", stretch=True)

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
        if step_key in actionable_keys:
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
        self.chat_text.tag_configure(
            "role_step", foreground="#38bdf8", font=("Consolas", 10, "bold")
        )
        self.chat_text.tag_configure(
            "role_prompt", foreground="#fbbf24", font=("Consolas", 10, "bold")
        )
        self.chat_text.tag_configure(
            "role_thought", foreground="#94a3b8", font=("Consolas", 9, "italic")
        )
        self.chat_text.tag_configure(
            "role_model", foreground="#4ade80", font=("Consolas", 10, "bold")
        )
        self.chat_text.tag_configure(
            "role_tool", foreground="#c084fc", font=("Consolas", 10, "bold")
        )
        self.chat_text.tag_configure(
            "role_retry", foreground="#fb923c", font=("Consolas", 10, "bold")
        )
        self.chat_text.tag_configure(
            "role_error", foreground="#f87171", font=("Consolas", 10, "bold")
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
                text_body = entry.text if entry.text.endswith("\n") else entry.text + "\n"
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
            _open_local_path(self.flow.output_dir, self.win)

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

        # Steps & Cycles table
        for item in self.steps_tree.get_children():
            self.steps_tree.delete(item)
        for idx, step in enumerate(flow.steps, start=1):
            dur = f"{step.duration_ms} ms" if step.duration_ms is not None else "-"
            runs_txt = f"×{step.visits}" if step.visits > 0 else "-"
            self.steps_tree.insert(
                "",
                "end",
                values=(idx, step.label, runs_txt, step.status.upper(), dur, step.detail or "-"),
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

        # Statement tab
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
            _set_text(self.statement_text, stmt_body)

        # Samples tab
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
            _set_text(self.samples_text, samples_body)

        # Files & Info tab
        tags_str = ", ".join(problem.tags) if problem.tags else "-"
        saved_str = "\n  ".join(flow.saved_files) if flow.saved_files else "(none yet)"
        images_str = "\n  ".join(problem.image_urls) if problem.image_urls else "(none)"
        info_lines = [
            f"Index      : {problem.index}",
            f"Name       : {problem.name}",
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
            pt_file = flow.output_dir / "problem_type.json"
            if pt_file.is_file():
                info_lines.extend(
                    ["", "Detected Problem Type (problem_type.json):", pt_file.read_text(encoding="utf-8")]
                )
            sol_manifest = flow.output_dir / "solutions" / "manifest.json"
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
            ac_summary = flow.output_dir / "ac_outputs" / "summary.json"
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
            verify_report = flow.output_dir / "verification_report.json"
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
                chk_summary = flow.output_dir / "check_outputs" / bucket / "summary.json"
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
                int_sum = flow.output_dir / "interactive" / fname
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
        if flow.error:
            info_lines.extend(["", f"Error: {flow.error}"])
        files_body = "\n".join(info_lines)
        if files_body != self._last_files_content:
            self._last_files_content = files_body
            _set_text(self.files_text, files_body)

        # Live Chat tab
        self._render_chat_log(flow)


class CodeforcesDumperApp:
    """Simple single-screen desktop GUI listing problems and dynamic per-problem flow status."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        default_output_dir: Path | None = None,
    ) -> None:
        self.root = tk.Tk()
        _enable_windows_polish(self.root)
        self.root.title("Codeforces Contest & Gym Dumper")
        self.root.geometry("980x680")
        self.root.minsize(780, 520)
        self.root.configure(bg=PALETTE["bg"])

        self.runtime = _BridgeRuntime(host=host, port=port)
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
        langs = [
            tok.strip()
            for tok in cfg.solution_languages.split(",")
            if tok.strip()
        ]
        self.solution_config = SolutionDumpConfig(
            ac_count=cfg.solutions_ac_count,
            wa_count=cfg.solutions_wa_count,
            tle_count=cfg.solutions_tle_count,
            re_count=cfg.solutions_re_count,
            languages=langs or None,
        )
        self.solution_fetcher = SolutionFetcher(self.runtime.server)
        self._setup_styles()
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_connection_status()

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")

        style.configure(
            "Dark.Treeview",
            background=PALETTE["card"],
            foreground=PALETTE["text"],
            fieldbackground=PALETTE["card"],
            borderwidth=0,
            rowheight=34,
            font=("Segoe UI", 9),
        )
        style.map(
            "Dark.Treeview",
            background=[("selected", PALETTE["surface_alt"])],
            foreground=[("selected", PALETTE["text"])],
        )
        style.configure(
            "Dark.Treeview.Heading",
            background=PALETTE["surface"],
            foreground=PALETTE["muted"],
            relief="flat",
            borderwidth=0,
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Dark.Treeview.Heading",
            background=[("active", PALETTE["surface_alt"])],
        )

        style.configure(
            "Dark.TNotebook",
            background=PALETTE["bg"],
            borderwidth=0,
        )
        style.configure(
            "Dark.TNotebook.Tab",
            background=PALETTE["surface"],
            foreground=PALETTE["muted"],
            padding=[14, 7],
            borderwidth=0,
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Dark.TNotebook.Tab",
            background=[("selected", PALETTE["card"]), ("active", PALETTE["surface_alt"])],
            foreground=[("selected", PALETTE["text"]), ("active", PALETTE["text"])],
        )

        style.configure(
            "Dark.TCombobox",
            fieldbackground=PALETTE["surface"],
            background=PALETTE["surface"],
            foreground=PALETTE["text"],
            arrowcolor=PALETTE["text"],
            borderwidth=1,
            padding=4,
        )
        style.map(
            "Dark.TCombobox",
            fieldbackground=[("readonly", PALETTE["surface"])],
            foreground=[("readonly", PALETTE["text"])],
        )

        style.configure(
            "Accent.Horizontal.TProgressbar",
            troughcolor=PALETTE["surface"],
            background=PALETTE["accent"],
            borderwidth=0,
            thickness=7,
        )

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=PALETTE["bg"], padx=16, pady=14)
        outer.pack(fill="both", expand=True)

        # Header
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

        self.active_tab_btn = _make_button(
            status_col,
            "Active CF Tab",
            self._detect_from_active_tab,
        )
        self.active_tab_btn.pack(side="left", padx=(0, 6))

        _make_button(
            status_col,
            "Settings",
            self._open_options_dialog,
        ).pack(side="left")

        # Controls Card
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

        self.detect_btn = _make_button(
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

        _make_button(row2, "Browse", self._browse_output, padx=10, pady=5).pack(
            side="left", padx=(0, 6)
        )
        _make_button(row2, "Open", self._open_output_folder, padx=10, pady=5).pack(
            side="left", padx=(0, 8)
        )

        self.dump_btn = _make_button(
            row2,
            "Dump (0)",
            self._on_dump_clicked,
            bg=PALETTE["success"],
            hover_bg=PALETTE["success_hover"],
            padx=16,
            pady=6,
        )
        self.dump_btn.pack(side="left")

        # Main Card: ONLY Problems & Dynamic Status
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

        self.attachments_btn = _make_button(
            contest_bar,
            "Attachments (0)",
            self._show_attachments_dialog,
            padx=9,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        )
        self.attachments_btn.pack(side="right", padx=(6, 0))

        _make_button(
            contest_bar, "None", self._select_none, padx=8, pady=3, font=("Segoe UI", 8, "bold")
        ).pack(side="right", padx=(4, 0))
        _make_button(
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
        self.problems_tree.heading("selected", text="Dump")
        self.problems_tree.heading("index", text="#")
        self.problems_tree.heading("name", text="Problem")
        self.problems_tree.heading("samples", text="Samples")
        self.problems_tree.heading("step_path", text="Flow Path")
        self.problems_tree.heading("status", text="Status")

        self.problems_tree.column("selected", width=52, anchor="center", stretch=False)
        self.problems_tree.column("index", width=48, anchor="center", stretch=False)
        self.problems_tree.column("name", width=230, anchor="w", stretch=True)
        self.problems_tree.column("samples", width=65, anchor="center", stretch=False)
        self.problems_tree.column("step_path", width=330, anchor="w", stretch=True)
        self.problems_tree.column("status", width=165, anchor="w", stretch=False)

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

        # Footer Progress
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
                    max_ac=self.max_ac_for_verify,
                    pc2_dir=pc2_path,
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

    def _pc2_override_path(self) -> Path | None:
        return (
            Path(self.pc2_dir_override).expanduser()
            if self.pc2_dir_override.strip()
            else None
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
            self._set_busy(
                False,
                f"[{index}] {done_flow.current_step_label}",
            )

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
        _open_local_path(target, self.root)

    def _open_options_dialog(self) -> None:
        dlg = tk.Toplevel(self.root)
        _enable_windows_polish(dlg)
        dlg.title("Pipeline Settings")
        dlg.geometry("690x515")
        dlg.resizable(False, False)
        dlg.configure(bg=PALETTE["bg"])
        dlg.transient(self.root)
        dlg.grab_set()

        root_pad = tk.Frame(dlg, bg=PALETTE["bg"], padx=16, pady=14)
        root_pad.pack(fill="both", expand=True)

        cols = tk.Frame(root_pad, bg=PALETTE["bg"])
        cols.pack(fill="both", expand=True)
        left_col = tk.Frame(cols, bg=PALETTE["bg"])
        left_col.pack(side="left", fill="both", expand=True, padx=(0, 8))
        right_col = tk.Frame(cols, bg=PALETTE["bg"])
        right_col.pack(side="left", fill="both", expand=True, padx=(8, 0))

        def _section(parent: tk.Misc, title: str) -> tk.Frame:
            card = tk.Frame(
                parent,
                bg=PALETTE["card"],
                highlightbackground=PALETTE["border"],
                highlightthickness=1,
                padx=12,
                pady=10,
            )
            card.pack(fill="x", pady=(0, 10))
            tk.Label(
                card,
                text=title,
                bg=PALETTE["card"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            ).pack(fill="x", pady=(0, 6))
            return card

        def _add_check(card: tk.Misc, text: str, var: tk.BooleanVar) -> None:
            tk.Checkbutton(
                card,
                text=text,
                variable=var,
                bg=PALETTE["card"],
                fg=PALETTE["text"],
                activebackground=PALETTE["card"],
                activeforeground=PALETTE["text"],
                selectcolor=PALETTE["surface"],
                highlightthickness=0,
                bd=0,
                font=("Segoe UI", 9),
                anchor="w",
            ).pack(fill="x", pady=2)

        # Left 1: Dump & Cache
        dump_card = _section(left_col, "DUMP & CACHE")
        v_html = tk.BooleanVar(value=self.dump_options.save_html)
        v_md = tk.BooleanVar(value=self.dump_options.save_markdown)
        v_samp = tk.BooleanVar(value=self.dump_options.save_samples)
        v_att = tk.BooleanVar(value=self.dump_options.download_attachments)
        v_img = tk.BooleanVar(value=self.dump_options.download_images)
        v_cache = tk.BooleanVar(value=self.dump_options.use_cache)
        for lbl, var in (
            ("Save HTML statements", v_html),
            ("Save Markdown statements", v_md),
            ("Save sample tests (.in / .ans)", v_samp),
            ("Download attachments / PDFs", v_att),
            ("Download statement images", v_img),
            ("Cache completed steps on disk", v_cache),
        ):
            _add_check(dump_card, lbl, var)

        # Left 2: AI & Cycle Repair
        ai_card = _section(left_col, "AI & REPAIR CYCLES")
        v_detect = tk.BooleanVar(value=self.enable_ai_detect_type)
        v_gen = tk.BooleanVar(value=self.enable_ai_generate_tests)
        _add_check(ai_card, "Detect problem type (AI)", v_detect)
        _add_check(ai_card, "Generate / refine tests (AI)", v_gen)

        cyc_row = tk.Frame(ai_card, bg=PALETTE["card"])
        cyc_row.pack(fill="x", pady=(6, 0))
        tk.Label(
            cyc_row,
            text="Max repair cycles (0–5):",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 8))
        max_cycles_var = tk.StringVar(value=str(self.max_repair_cycles))
        tk.Entry(
            cyc_row,
            textvariable=max_cycles_var,
            width=4,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            justify="center",
            font=("Consolas", 9),
        ).pack(side="left", ipady=2)

        # Right: Solutions & PC^2 Verification
        pc2_card = _section(right_col, "SOLUTIONS & PC^2 GRAPH")
        v_sols = tk.BooleanVar(value=self.enable_dump_solutions)
        v_ac_pc2 = tk.BooleanVar(value=self.enable_run_ac_pc2)
        v_verify = tk.BooleanVar(value=self.enable_verify_outputs)
        v_chk_wa = tk.BooleanVar(value=self.enable_check_wa)
        v_chk_tle = tk.BooleanVar(value=self.enable_check_tle)
        v_chk_re = tk.BooleanVar(value=self.enable_check_re)
        v_int = tk.BooleanVar(value=self.enable_interactive_pipeline)
        for lbl, var in (
            ("Dump AC / WA / TLE / RE solutions", v_sols),
            ("Run 1–4 AC solutions in PC^2", v_ac_pc2),
            ("Verify AC outputs (avg floats / EPS)", v_verify),
            ("Check WA solutions (↺ cycle if passed)", v_chk_wa),
            ("Check TLE solutions (↺ cycle if passed)", v_chk_tle),
            ("Check RE solutions (↺ cycle if passed)", v_chk_re),
            ("Interactive branch + End (validator & AC/Wrong)", v_int),
        ):
            _add_check(pc2_card, lbl, var)

        sol_row = tk.Frame(pc2_card, bg=PALETTE["card"])
        sol_row.pack(fill="x", pady=(8, 4))
        count_vars: dict[str, tk.StringVar] = {}
        for label, val in (
            ("AC", self.solution_config.ac_count),
            ("WA", self.solution_config.wa_count),
            ("TLE", self.solution_config.tle_count),
            ("RE", self.solution_config.re_count),
        ):
            tk.Label(
                sol_row,
                text=f"{label}:",
                bg=PALETTE["card"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 8, "bold"),
            ).pack(side="left", padx=(0, 3))
            var_s = tk.StringVar(value=str(val))
            count_vars[label] = var_s
            tk.Entry(
                sol_row,
                textvariable=var_s,
                width=3,
                bg=PALETTE["surface"],
                fg=PALETTE["text"],
                insertbackground=PALETTE["text"],
                relief="flat",
                justify="center",
                font=("Consolas", 9),
            ).pack(side="left", padx=(0, 8), ipady=2)

        lang_row = tk.Frame(pc2_card, bg=PALETTE["card"])
        lang_row.pack(fill="x", pady=4)
        tk.Label(
            lang_row,
            text="Languages:",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 6))
        lang_var = tk.StringVar(value=",".join(self.solution_config.languages or []))
        tk.Entry(
            lang_row,
            textvariable=lang_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Consolas", 9),
        ).pack(side="left", fill="x", expand=True, ipady=2)

        ac_row = tk.Frame(pc2_card, bg=PALETTE["card"])
        ac_row.pack(fill="x", pady=4)
        tk.Label(
            ac_row,
            text="AC to run (1–4):",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 6))
        max_ac_var = tk.StringVar(value=str(self.max_ac_for_verify))
        tk.Entry(
            ac_row,
            textvariable=max_ac_var,
            width=4,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            justify="center",
            font=("Consolas", 9),
        ).pack(side="left", ipady=2)

        pc2_row = tk.Frame(pc2_card, bg=PALETTE["card"])
        pc2_row.pack(fill="x", pady=(4, 0))
        tk.Label(
            pc2_row,
            text="PC^2 Dir:",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 6))
        pc2_dir_var = tk.StringVar(value=self.pc2_dir_override)
        tk.Entry(
            pc2_row,
            textvariable=pc2_dir_var,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            font=("Consolas", 9),
        ).pack(side="left", fill="x", expand=True, ipady=2, padx=(0, 6))
        def _browse_pc2() -> None:
            chosen = filedialog.askdirectory(initialdir=pc2_dir_var.get() or ".")
            if chosen:
                pc2_dir_var.set(chosen)

        _make_button(
            pc2_row,
            "...",
            _browse_pc2,
            padx=8,
            pady=2,
        ).pack(side="left")

        btn_row = tk.Frame(root_pad, bg=PALETTE["bg"])
        btn_row.pack(fill="x", pady=(6, 0))

        def _clear_cache() -> None:
            if not self.current_contest:
                return
            removed = clear_contest_step_cache(
                self.current_contest.contest_id, self._current_output_dir()
            )
            self._rebuild_flows()
            self._refresh_problem_tree()
            messagebox.showinfo(
                "Cache Cleared",
                f"Cleared {removed} cached problem step file(s) for #{self.current_contest.contest_id}.",
                parent=dlg,
            )

        def _parse_int(raw_val: str, fallback: int) -> int:
            try:
                return max(0, int(raw_val.strip()))
            except ValueError:
                return fallback

        def _save() -> None:
            self.max_repair_cycles = min(
                5, max(0, _parse_int(max_cycles_var.get(), self.max_repair_cycles))
            )
            self.dump_options = DumpOptions(
                save_html=v_html.get(),
                save_markdown=v_md.get(),
                save_samples=v_samp.get(),
                download_attachments=v_att.get(),
                download_images=v_img.get(),
                use_cache=v_cache.get(),
                max_repair_cycles=self.max_repair_cycles,
            )
            self.enable_ai_detect_type = v_detect.get()
            self.enable_ai_generate_tests = v_gen.get()
            self.enable_dump_solutions = v_sols.get()
            self.enable_run_ac_pc2 = v_ac_pc2.get()
            self.enable_verify_outputs = v_verify.get()
            self.enable_check_wa = v_chk_wa.get()
            self.enable_check_tle = v_chk_tle.get()
            self.enable_check_re = v_chk_re.get()
            self.enable_interactive_pipeline = v_int.get()
            self.max_ac_for_verify = min(
                4, max(1, _parse_int(max_ac_var.get(), self.max_ac_for_verify))
            )
            self.pc2_dir_override = pc2_dir_var.get().strip()
            langs = [
                tok.strip()
                for tok in lang_var.get().split(",")
                if tok.strip()
            ]
            self.solution_config = SolutionDumpConfig(
                ac_count=_parse_int(count_vars["AC"].get(), self.solution_config.ac_count),
                wa_count=_parse_int(count_vars["WA"].get(), self.solution_config.wa_count),
                tle_count=_parse_int(count_vars["TLE"].get(), self.solution_config.tle_count),
                re_count=_parse_int(count_vars["RE"].get(), self.solution_config.re_count),
                languages=langs or None,
            )
            if self.current_contest and not self._busy:
                self._rebuild_flows()
                self._refresh_problem_tree()
            dlg.destroy()

        _make_button(btn_row, "Clear Contest Cache", _clear_cache).pack(side="left")
        _make_button(
            btn_row,
            "Save Settings",
            _save,
            bg=PALETTE["accent"],
            hover_bg=PALETTE["accent_hover"],
        ).pack(side="right")
        _make_button(btn_row, "Cancel", dlg.destroy).pack(side="right", padx=(0, 8))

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
