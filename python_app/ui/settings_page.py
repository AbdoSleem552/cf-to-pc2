from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any

from ..config import CONFIG_PATH, PIPELINE_NODE_CONFIG_FIELDS, load_config, save_config
from ..dumper import DumpOptions, clear_contest_step_cache
from ..solutions_dumper import SolutionDumpConfig
from .theme import PALETTE, make_button


class ToggleSwitch(tk.Canvas):
    """Smooth modern pill toggle switch replacing native Tk Checkbutton."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        initial: bool = True,
        on_change: Callable[[bool], None] | None = None,
        track_bg: str = PALETTE["card"],
    ) -> None:
        super().__init__(
            parent,
            width=42,
            height=22,
            bg=track_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=1,
        )
        self._value = bool(initial)
        self._hovered = False
        self._on_change = on_change
        self.bind("<Button-1>", self._on_click)
        self.bind("<space>", self._on_click)
        self.bind("<Return>", self._on_click)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self._draw()

    def get(self) -> bool:
        return self._value

    def set(self, value: bool, *, notify: bool = False) -> None:
        new_val = bool(value)
        if new_val == self._value and not notify:
            return
        self._value = new_val
        self._draw()
        if notify and self._on_change is not None:
            self._on_change(self._value)

    def toggle(self) -> None:
        self.set(not self._value, notify=True)

    def _on_click(self, _event: tk.Event[tk.Misc]) -> str:
        self.toggle()
        return "break"

    def _on_enter(self, _event: tk.Event[tk.Misc]) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _event: tk.Event[tk.Misc]) -> None:
        self._hovered = False
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        if self._value:
            fill = "#e38464" if self._hovered else PALETTE["accent"]
            outline = fill
            thumb_x = 22
        else:
            fill = "#42423d" if self._hovered else "#363632"
            outline = "#50504a"
            thumb_x = 4

        # Rounded pill via left/right circles + center rect
        self.create_oval(1, 2, 19, 20, fill=fill, outline=outline)
        self.create_oval(23, 2, 41, 20, fill=fill, outline=outline)
        self.create_rectangle(10, 2, 32, 20, fill=fill, outline=outline)
        self.create_rectangle(10, 3, 32, 19, fill=fill, outline=fill)

        # Thumb knob
        self.create_oval(
            thumb_x,
            4,
            thumb_x + 14,
            18,
            fill="#faf9f4",
            outline="",
        )


_WORKFLOW_NODE_ROWS: tuple[tuple[str, str, str], ...] = (
    (
        "enable_ai_detect_type",
        "Detect Problem Type (AI)",
        "Classify standard, custom checker, interactive, communication, output-only, or pdf-only.",
    ),
    (
        "enable_pdf_extract",
        "Extract PDF Statement (AI)",
        "Parse contest attachments/*.pdf into statement.md & true problem_type for PDF-only tasks.",
    ),
    (
        "enable_dump_solutions",
        "Dump Solutions",
        "Download AC, WA, TLE, and RE submissions from Codeforces.",
    ),
    (
        "enable_ai_generate_tests",
        "Generate Tests (AI)",
        "Create Python generator script and populate inputs/*.in.",
    ),
    (
        "enable_run_ac_pc2",
        "Run AC Solutions in PC^2",
        "Execute up to 1–4 AC solutions inside PC^2 on generated tests.",
    ),
    (
        "enable_verify_outputs",
        "Verify AC Outputs",
        "Compare AC runs across tests, average floats within EPS, and write .ans.",
    ),
    (
        "enable_check_wa",
        "Check WA Solutions",
        "Ensure WA solutions fail; refine generator in a repair cycle if one passes.",
    ),
    (
        "enable_check_tle",
        "Check TLE Solutions",
        "Ensure TLE solutions time out; refine generator if one passes.",
    ),
    (
        "enable_check_re",
        "Check RE Solutions",
        "Ensure RE solutions error out; refine generator if one passes.",
    ),
    (
        "enable_custom_checker_pipeline",
        "Custom Checker Branch",
        "Special Judge path for multi-valid-answer problems (checker.py exit 42=AC / 43=WA).",
    ),
    (
        "enable_interactive_pipeline",
        "Interactive Branch",
        "Enable custom stdio interactor validator, AC (42) / Wrong (43) checks.",
    ),
    (
        "enable_communication_pipeline",
        "Communication Branch",
        "Two-run / multi-pass communication judge harness + AC/Wrong checks.",
    ),
    (
        "enable_output_only_pipeline",
        "Output-Only Branch",
        "Fixed input extractor & CLICS output checker for output-only problems.",
    ),
)

_DUMP_OPTION_ROWS: tuple[tuple[str, str, str], ...] = (
    ("save_html", "Save HTML Statements", "Keep raw Codeforces statement HTML in problem.html."),
    ("save_markdown", "Save Markdown Statements", "Export formatted statement prose to statement.md."),
    ("save_samples", "Save Sample Tests", "Extract problem sample .in and .ans files into samples/."),
    (
        "download_attachments",
        "Download Attachments / PDFs",
        "Save contest PDFs and tutorial attachments when available.",
    ),
    (
        "download_images",
        "Download Statement Images",
        "Mirror embedded images locally inside assets/ for offline reading.",
    ),
    (
        "use_cache",
        "Cache Completed Steps",
        "Persist step status & chat logs in step_cache.json for instant resume.",
    ),
)


class SettingsPage(tk.Frame):
    """Full-page scrollable Settings view with auto-saved toggle switches."""

    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent, bg=PALETTE["bg"])
        self.app = app
        self.node_switches: dict[str, ToggleSwitch] = {}
        self.dump_switches: dict[str, ToggleSwitch] = {}
        self._api_key_hidden = True
        self._loading = False
        self._saved_reset_job: str | None = None

        self._build_ui()
        self.sync_from_app()

    def _build_ui(self) -> None:
        # Clean page top bar
        header = tk.Frame(self, bg=PALETTE["bg"], padx=28, pady=16)
        header.pack(fill="x")

        title_col = tk.Frame(header, bg=PALETTE["bg"])
        title_col.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_col,
            text="Settings",
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            font=("Segoe UI", 16, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text="All switches and preferences save automatically to config.json",
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        actions = tk.Frame(header, bg=PALETTE["bg"])
        actions.pack(side="right")

        self.saved_pill = tk.Label(
            actions,
            text="● Auto-save on",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.saved_pill.pack(side="left", padx=(0, 8))

        make_button(
            actions,
            "Enable All Nodes",
            self._enable_all_nodes,
            padx=10,
            pady=5,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 6))

        make_button(
            actions,
            "Clear Contest Cache",
            self._clear_cache,
            padx=10,
            pady=5,
            font=("Segoe UI", 8),
        ).pack(side="left")

        tk.Frame(self, bg=PALETTE["border"], height=1).pack(fill="x")

        # Scrollable centered body
        body_wrap = tk.Frame(self, bg=PALETTE["bg"])
        body_wrap.pack(fill="both", expand=True)

        self._canvas = tk.Canvas(
            body_wrap,
            bg=PALETTE["bg"],
            highlightthickness=0,
            bd=0,
        )
        vbar = ttk.Scrollbar(body_wrap, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=vbar.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        vbar.pack(side="right", fill="y")

        self._inner = tk.Frame(self._canvas, bg=PALETTE["bg"], padx=28, pady=18)
        self._window_id = self._canvas.create_window(
            (0, 0), window=self._inner, anchor="nw"
        )

        self._inner.bind("<Configure>", self._on_inner_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._canvas.bind("<Enter>", self._bind_wheel)
        self._canvas.bind("<Leave>", self._unbind_wheel)
        self.bind("<Destroy>", self._on_destroy)

        self._build_ai_card()
        self._build_nodes_card()
        self._build_dump_card()
        self._build_pc2_card()

    def _on_destroy(self, _e: tk.Event[tk.Misc]) -> None:
        self._unbind_wheel(None)

    def _on_inner_configure(self, _e: tk.Event[tk.Misc]) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event[tk.Misc]) -> None:
        target_w = max(480, int(event.width))
        self._canvas.itemconfigure(self._window_id, width=target_w)
        self._canvas.xview_moveto(0.0)

    def _bind_wheel(self, _e: tk.Event[tk.Misc] | None) -> None:
        self._canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _unbind_wheel(self, _e: tk.Event[tk.Misc] | None) -> None:
        try:
            self._canvas.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass

    def _on_mousewheel(self, event: tk.Event[tk.Misc]) -> None:
        delta = int(getattr(event, "delta", 0))
        if delta:
            self._canvas.yview_scroll(int(-1 * (delta / 120)), "units")

    def _make_section(self, heading: str, subtitle: str) -> tk.Frame:
        wrap = tk.Frame(self._inner, bg=PALETTE["bg"])
        wrap.pack(fill="x", pady=(0, 18))

        tk.Label(
            wrap,
            text=heading.upper(),
            bg=PALETTE["bg"],
            fg=PALETTE["accent"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            wrap,
            text=subtitle,
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(anchor="w", pady=(1, 8))

        card = tk.Frame(
            wrap,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        card.pack(fill="x")
        return card

    def _add_row(
        self,
        card: tk.Frame,
        title: str,
        desc: str,
        *,
        is_first: bool = False,
    ) -> tk.Frame:
        if not is_first:
            tk.Frame(card, bg=PALETTE["border"], height=1).pack(fill="x", padx=14)
        row = tk.Frame(card, bg=PALETTE["card"], padx=16, pady=11)
        row.pack(fill="x")

        txt = tk.Frame(row, bg=PALETTE["card"])
        txt.pack(side="left", fill="x", expand=True, padx=(0, 14))
        tk.Label(
            txt,
            text=title,
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            txt,
            text=desc,
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(anchor="w", pady=(1, 0))

        ctrl = tk.Frame(row, bg=PALETTE["card"])
        ctrl.pack(side="right")
        return ctrl

    def _styled_entry(
        self,
        parent: tk.Misc,
        var: tk.StringVar,
        *,
        width: int = 26,
        show: str = "",
        on_commit: Callable[[], None] | None = None,
    ) -> tk.Entry:
        box = tk.Frame(
            parent,
            bg=PALETTE["surface"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=8,
            pady=4,
        )
        box.pack(side="left")
        entry = tk.Entry(
            box,
            textvariable=var,
            width=width,
            show=show,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            bd=0,
            font=("Consolas", 9),
        )
        entry.pack()

        def _focus_in(_e: tk.Event[tk.Misc]) -> None:
            box.configure(highlightbackground=PALETTE["accent"])

        def _focus_out(_e: tk.Event[tk.Misc]) -> None:
            box.configure(highlightbackground=PALETTE["border"])
            if on_commit is not None and not self._loading:
                on_commit()

        def _return(_e: tk.Event[tk.Misc]) -> None:
            if on_commit is not None and not self._loading:
                on_commit()

        entry.bind("<FocusIn>", _focus_in)
        entry.bind("<FocusOut>", _focus_out)
        entry.bind("<Return>", _return)
        return entry

    def _styled_stepper(
        self,
        parent: tk.Misc,
        var: tk.IntVar,
        *,
        min_val: int,
        max_val: int,
        on_change: Callable[[], None],
    ) -> None:
        box = tk.Frame(
            parent,
            bg=PALETTE["surface"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        box.pack(side="left")

        val_lbl = tk.Label(
            box,
            text=str(var.get()),
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            width=3,
            font=("Consolas", 9, "bold"),
        )

        def _sync_lbl(*_args: object) -> None:
            val_lbl.configure(text=str(var.get()))

        var.trace_add("write", _sync_lbl)

        def _step(delta: int) -> None:
            nxt = min(max_val, max(min_val, var.get() + delta))
            if nxt != var.get():
                var.set(nxt)
                if not self._loading:
                    on_change()

        make_button(
            box, "−", lambda: _step(-1), padx=7, pady=2, font=("Segoe UI", 9, "bold")
        ).pack(side="left")
        val_lbl.pack(side="left", padx=2)
        make_button(
            box, "+", lambda: _step(1), padx=7, pady=2, font=("Segoe UI", 9, "bold")
        ).pack(side="left")

    def _build_ai_card(self) -> None:
        card = self._make_section(
            "AI & Model", "Configure your Gemini key, active model, and repair loop behavior."
        )

        # Gemini API Key
        self.api_key_var = tk.StringVar()
        c_key = self._add_row(
            card,
            "Gemini API Key",
            "Used for AI problem analysis, generator creation, validator setup, and chat.",
            is_first=True,
        )
        self.api_key_entry = self._styled_entry(
            c_key,
            self.api_key_var,
            width=26,
            show="•",
            on_commit=self._commit_api_key,
        )
        self.reveal_btn = make_button(
            c_key,
            "Show",
            self._toggle_api_key_visibility,
            padx=8,
            pady=3,
            font=("Segoe UI", 8),
        )
        self.reveal_btn.pack(side="left", padx=(6, 0))

        # Active Model
        self.model_var = tk.StringVar()
        c_model = self._add_row(
            card,
            "Gemini Model",
            "Select a configured model or manage Google Live & external models in Models.",
        )
        self.model_combo = ttk.Combobox(
            c_model,
            textvariable=self.model_var,
            values=(
                "gemini-4-hydrogen",
                "gemini-4-carbon",
                "gemini-4-live",
                "gemini-3.8-live",
                "gemini-3.5-flash-lite",
            ),
            width=26,
            style="Dark.TCombobox",
            font=("Consolas", 9),
        )
        self.model_combo.pack(side="left")
        self.model_combo.bind("<<ComboboxSelected>>", lambda _e: self._commit_text_settings())
        self.model_combo.bind("<FocusOut>", lambda _e: self._commit_text_settings())
        self.model_combo.bind("<Return>", lambda _e: self._commit_text_settings())
        make_button(
            c_model,
            "Models →",
            lambda: self.app.show_page("models"),
            padx=8,
            pady=3,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(6, 0))

        # Max Repair Cycles
        self.max_cycles_var = tk.IntVar(value=2)
        c_cyc = self._add_row(
            card,
            "Max Repair Cycles",
            "Maximum automatic generator refinements when WA/TLE/RE passes (0–5).",
        )
        self._styled_stepper(
            c_cyc,
            self.max_cycles_var,
            min_val=0,
            max_val=5,
            on_change=self._commit_text_settings,
        )

    def _build_nodes_card(self) -> None:
        card = self._make_section(
            "Workflow Nodes",
            "All nodes start ON by default. Turning a switch updates the graph and saves instantly.",
        )

        def _make_node_cb(attr_key: str) -> Callable[[bool], None]:
            return lambda val: self._on_node_switch(attr_key, val)

        for idx, (attr_key, title, desc) in enumerate(_WORKFLOW_NODE_ROWS):
            ctrl = self._add_row(card, title, desc, is_first=(idx == 0))
            sw = ToggleSwitch(
                ctrl,
                initial=True,
                on_change=_make_node_cb(attr_key),
                track_bg=PALETTE["card"],
            )
            sw.pack(side="right")
            self.node_switches[attr_key] = sw

    def _build_dump_card(self) -> None:
        card = self._make_section(
            "Dump & Storage",
            "Control what Codeforces files are saved and where contest folders live.",
        )

        def _make_dump_cb(opt_key: str) -> Callable[[bool], None]:
            return lambda val: self._on_dump_switch(opt_key, val)

        for idx, (opt_key, title, desc) in enumerate(_DUMP_OPTION_ROWS):
            ctrl = self._add_row(card, title, desc, is_first=(idx == 0))
            sw = ToggleSwitch(
                ctrl,
                initial=True,
                on_change=_make_dump_cb(opt_key),
                track_bg=PALETTE["card"],
            )
            sw.pack(side="right")
            self.dump_switches[opt_key] = sw

        # Output directory
        self.output_dir_var = tk.StringVar()
        c_out = self._add_row(
            card,
            "Output Folder",
            "Root folder where <contest>/<problem>/ dumps and test suites are written.",
        )
        self._styled_entry(
            c_out,
            self.output_dir_var,
            width=26,
            on_commit=self._commit_output_dir,
        )
        make_button(
            c_out,
            "Browse...",
            self._browse_output_dir,
            padx=8,
            pady=3,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(6, 0))

    def _build_pc2_card(self) -> None:
        card = self._make_section(
            "PC^2 & Solutions",
            "Configure local PC^2 auto-judging paths and per-verdict download limits.",
        )

        # PC^2 Directory
        self.pc2_dir_var = tk.StringVar()
        c_pc2 = self._add_row(
            card,
            "PC^2 Installation Directory",
            "Folder containing bin/pc2server.bat and pc2v9.ini.",
            is_first=True,
        )
        self._styled_entry(
            c_pc2,
            self.pc2_dir_var,
            width=26,
            on_commit=self._commit_text_settings,
        )
        make_button(
            c_pc2,
            "Browse...",
            self._browse_pc2_dir,
            padx=8,
            pady=3,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(6, 0))

        # AC count to verify
        self.max_ac_var = tk.IntVar(value=4)
        c_ac = self._add_row(
            card,
            "AC Solutions to Verify",
            "Run 1–4 independent AC solutions inside PC^2 to cross-check outputs.",
        )
        self._styled_stepper(
            c_ac,
            self.max_ac_var,
            min_val=1,
            max_val=4,
            on_change=self._commit_text_settings,
        )

        # Dump counts
        c_cnt = self._add_row(
            card,
            "Submissions per Verdict",
            "Max solutions fetched from Codeforces status for AC, WA, TLE, and RE.",
        )
        self.count_vars: dict[str, tk.IntVar] = {}
        for bucket in ("AC", "WA", "TLE", "RE"):
            tk.Label(
                c_cnt,
                text=f"{bucket}:",
                bg=PALETTE["card"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 8, "bold"),
            ).pack(side="left", padx=(4, 2))
            v = tk.IntVar(value=2)
            self.count_vars[bucket] = v
            self._styled_stepper(
                c_cnt,
                v,
                min_val=0,
                max_val=10,
                on_change=self._commit_text_settings,
            )

        # Languages filter
        self.langs_var = tk.StringVar()
        c_lang = self._add_row(
            card,
            "Language Filter",
            "Optional comma-separated filter (blank downloads any supported language).",
        )
        self._styled_entry(
            c_lang,
            self.langs_var,
            width=26,
            on_commit=self._commit_text_settings,
        )

    def sync_from_app(self) -> None:
        """Populate every switch and field from `app` and `config.json` without firing writes."""
        self._loading = True
        try:
            cfg = load_config(getattr(self.app, "config_path", CONFIG_PATH))
            self.api_key_var.set(cfg.gemini_api_key)
            combo_values = tuple(dict.fromkeys([m.model_id for m in cfg.models] + [self.app.active_model]))
            self.model_combo.configure(values=combo_values)
            self.model_var.set(self.app.active_model)
            self.max_cycles_var.set(int(self.app.max_repair_cycles))
            self.output_dir_var.set(self.app.output_var.get().strip())
            self.pc2_dir_var.set(self.app.pc2_dir_override)
            self.max_ac_var.set(int(self.app.max_ac_for_verify))
            self.langs_var.set(",".join(self.app.solution_config.languages or []))

            self.count_vars["AC"].set(int(self.app.solution_config.ac_count))
            self.count_vars["WA"].set(int(self.app.solution_config.wa_count))
            self.count_vars["TLE"].set(int(self.app.solution_config.tle_count))
            self.count_vars["RE"].set(int(self.app.solution_config.re_count))

            for attr_key, sw in self.node_switches.items():
                sw.set(bool(getattr(self.app, attr_key, True)), notify=False)
            for opt_key, sw in self.dump_switches.items():
                sw.set(bool(getattr(self.app.dump_options, opt_key, True)), notify=False)
        finally:
            self._loading = False

    def _flash_saved(self, msg: str = "✓ Saved to config.json") -> None:
        self.saved_pill.configure(text=msg, fg=PALETTE["success"])
        if self._saved_reset_job is not None:
            try:
                self.after_cancel(self._saved_reset_job)
            except tk.TclError:
                pass
        self._saved_reset_job = self.after(
            2400, lambda: self.saved_pill.configure(text="● Auto-save on", fg=PALETTE["muted"])
        )

    def _on_node_switch(self, attr_key: str, val: bool) -> None:
        if self._loading:
            return
        self.app._on_node_toggled(attr_key, val)
        self._flash_saved()

    def _on_dump_switch(self, opt_key: str, val: bool) -> None:
        if self._loading:
            return
        self.app.dump_options = DumpOptions(
            save_html=self.dump_switches["save_html"].get(),
            save_markdown=self.dump_switches["save_markdown"].get(),
            save_samples=self.dump_switches["save_samples"].get(),
            download_attachments=self.dump_switches["download_attachments"].get(),
            download_images=self.dump_switches["download_images"].get(),
            use_cache=self.dump_switches["use_cache"].get(),
            max_repair_cycles=self.app.max_repair_cycles,
        )
        _ = opt_key, val
        self.app.save_app_config()
        if self.app.current_contest and not self.app._busy:
            self.app._rebuild_flows()
            self.app._refresh_problem_tree()
        self._flash_saved()

    def _enable_all_nodes(self) -> None:
        for attr_key in PIPELINE_NODE_CONFIG_FIELDS:
            setattr(self.app, attr_key, True)
            if attr_key in self.node_switches:
                self.node_switches[attr_key].set(True, notify=False)
        self.app.sync_node_toggles()
        self.app.save_app_config()
        if self.app.current_contest and not self.app._busy:
            self.app._rebuild_flows()
            self.app._refresh_problem_tree()
        self._flash_saved("✓ All nodes enabled & saved")

    def _clear_cache(self) -> None:
        if not self.app.current_contest:
            self._flash_saved("No active contest loaded")
            return
        removed = clear_contest_step_cache(
            self.app.current_contest.contest_id, self.app._current_output_dir()
        )
        self.app._rebuild_flows()
        self.app._refresh_problem_tree()
        self._flash_saved(f"✓ Cleared {removed} cache file(s)")

    def _toggle_api_key_visibility(self) -> None:
        self._api_key_hidden = not self._api_key_hidden
        self.api_key_entry.configure(show="•" if self._api_key_hidden else "")
        self.reveal_btn.configure(text="Show" if self._api_key_hidden else "Hide")

    def _commit_api_key(self) -> None:
        cfg_path = getattr(self.app, "config_path", CONFIG_PATH)
        cfg = load_config(cfg_path)
        new_key = self.api_key_var.get().strip()
        if new_key != cfg.gemini_api_key:
            cfg.gemini_api_key = new_key
            save_config(cfg, cfg_path)
            self._flash_saved("✓ API key saved")

    def _commit_output_dir(self) -> None:
        chosen = self.output_dir_var.get().strip()
        if not chosen:
            return
        if chosen != self.app.output_var.get().strip():
            self.app.output_var.set(chosen)
            self.app._on_output_dir_edited()
            self._flash_saved("✓ Output folder saved")

    def _browse_output_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.output_dir_var.get() or ".")
        if chosen:
            self.output_dir_var.set(chosen)
            self._commit_output_dir()

    def _browse_pc2_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.pc2_dir_var.get() or ".")
        if chosen:
            self.pc2_dir_var.set(chosen)
            self._commit_text_settings()

    def _commit_text_settings(self) -> None:
        model = self.model_var.get().strip() or self.app.active_model
        if hasattr(self.app, "set_active_model_profile"):
            self.app.set_active_model_profile(model, save=False)
        else:
            self.app.active_model = model
            self.app.workspace_panel.set_model_name(model)
        self.app.max_repair_cycles = min(5, max(0, int(self.max_cycles_var.get())))
        self.app.dump_options.max_repair_cycles = self.app.max_repair_cycles
        self.app.max_ac_for_verify = min(4, max(1, int(self.max_ac_var.get())))
        self.app.pc2_dir_override = self.pc2_dir_var.get().strip()
        langs = [tok.strip() for tok in self.langs_var.get().split(",") if tok.strip()]
        self.app.solution_config = SolutionDumpConfig(
            ac_count=max(0, int(self.count_vars["AC"].get())),
            wa_count=max(0, int(self.count_vars["WA"].get())),
            tle_count=max(0, int(self.count_vars["TLE"].get())),
            re_count=max(0, int(self.count_vars["RE"].get())),
            languages=langs or None,
        )
        self.app.save_app_config()
        if self.app.current_contest and not self.app._busy:
            self.app._rebuild_flows()
            self.app._refresh_problem_tree()
        self._flash_saved()


def validate_pc2_path_hint(raw_path: str) -> bool:
    if not raw_path.strip():
        return False
    p = Path(raw_path).expanduser()
    return (p / "bin" / "pc2server.bat").is_file() and (p / "pc2v9.ini").is_file()
