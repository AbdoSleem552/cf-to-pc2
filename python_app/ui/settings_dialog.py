from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any

from ..dumper import DumpOptions, clear_contest_step_cache
from ..solutions_dumper import SolutionDumpConfig
from .theme import PALETTE, enable_windows_polish, make_button


def open_settings_dialog(app: Any) -> None:
    """Display the two-column Pipeline Settings modal and apply updated options to `app`."""
    dlg = tk.Toplevel(app.root)
    enable_windows_polish(dlg)
    dlg.title("Pipeline Settings")
    dlg.geometry("690x540")
    dlg.resizable(False, False)
    dlg.configure(bg=PALETTE["bg"])
    dlg.transient(app.root)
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

    dump_card = _section(left_col, "DUMP & CACHE")
    v_html = tk.BooleanVar(value=app.dump_options.save_html)
    v_md = tk.BooleanVar(value=app.dump_options.save_markdown)
    v_samp = tk.BooleanVar(value=app.dump_options.save_samples)
    v_att = tk.BooleanVar(value=app.dump_options.download_attachments)
    v_img = tk.BooleanVar(value=app.dump_options.download_images)
    v_cache = tk.BooleanVar(value=app.dump_options.use_cache)
    for lbl, var in (
        ("Save HTML statements", v_html),
        ("Save Markdown statements", v_md),
        ("Save sample tests (.in / .ans)", v_samp),
        ("Download attachments / PDFs", v_att),
        ("Download statement images", v_img),
        ("Cache completed steps on disk", v_cache),
    ):
        _add_check(dump_card, lbl, var)

    ai_card = _section(left_col, "AI & REPAIR CYCLES")
    v_detect = tk.BooleanVar(value=app.enable_ai_detect_type)
    v_gen = tk.BooleanVar(value=app.enable_ai_generate_tests)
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
    max_cycles_var = tk.StringVar(value=str(app.max_repair_cycles))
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

    pc2_card = _section(right_col, "SOLUTIONS & PC^2 GRAPH")
    v_sols = tk.BooleanVar(value=app.enable_dump_solutions)
    v_ac_pc2 = tk.BooleanVar(value=app.enable_run_ac_pc2)
    v_verify = tk.BooleanVar(value=app.enable_verify_outputs)
    v_chk_wa = tk.BooleanVar(value=app.enable_check_wa)
    v_chk_tle = tk.BooleanVar(value=app.enable_check_tle)
    v_chk_re = tk.BooleanVar(value=app.enable_check_re)
    v_int = tk.BooleanVar(value=app.enable_interactive_pipeline)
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
        ("AC", app.solution_config.ac_count),
        ("WA", app.solution_config.wa_count),
        ("TLE", app.solution_config.tle_count),
        ("RE", app.solution_config.re_count),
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
    lang_var = tk.StringVar(value=",".join(app.solution_config.languages or []))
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
    max_ac_var = tk.StringVar(value=str(app.max_ac_for_verify))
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
    pc2_dir_var = tk.StringVar(value=app.pc2_dir_override)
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

    make_button(pc2_row, "...", _browse_pc2, padx=8, pady=2).pack(side="left")

    btn_row = tk.Frame(root_pad, bg=PALETTE["bg"])
    btn_row.pack(fill="x", pady=(6, 0))

    def _clear_cache() -> None:
        if not app.current_contest:
            return
        removed = clear_contest_step_cache(
            app.current_contest.contest_id, app._current_output_dir()
        )
        app._rebuild_flows()
        app._refresh_problem_tree()
        messagebox.showinfo(
            "Cache Cleared",
            f"Cleared {removed} cached problem step file(s) for #{app.current_contest.contest_id}.",
            parent=dlg,
        )

    def _parse_int(raw_val: str, fallback: int) -> int:
        try:
            return max(0, int(raw_val.strip()))
        except ValueError:
            return fallback

    def _save() -> None:
        app.max_repair_cycles = min(
            5, max(0, _parse_int(max_cycles_var.get(), app.max_repair_cycles))
        )
        app.dump_options = DumpOptions(
            save_html=v_html.get(),
            save_markdown=v_md.get(),
            save_samples=v_samp.get(),
            download_attachments=v_att.get(),
            download_images=v_img.get(),
            use_cache=v_cache.get(),
            max_repair_cycles=app.max_repair_cycles,
        )
        app.enable_ai_detect_type = v_detect.get()
        app.enable_ai_generate_tests = v_gen.get()
        app.enable_dump_solutions = v_sols.get()
        app.enable_run_ac_pc2 = v_ac_pc2.get()
        app.enable_verify_outputs = v_verify.get()
        app.enable_check_wa = v_chk_wa.get()
        app.enable_check_tle = v_chk_tle.get()
        app.enable_check_re = v_chk_re.get()
        app.enable_interactive_pipeline = v_int.get()
        app.max_ac_for_verify = min(
            4, max(1, _parse_int(max_ac_var.get(), app.max_ac_for_verify))
        )
        app.pc2_dir_override = pc2_dir_var.get().strip()
        langs = [tok.strip() for tok in lang_var.get().split(",") if tok.strip()]
        app.solution_config = SolutionDumpConfig(
            ac_count=_parse_int(count_vars["AC"].get(), app.solution_config.ac_count),
            wa_count=_parse_int(count_vars["WA"].get(), app.solution_config.wa_count),
            tle_count=_parse_int(count_vars["TLE"].get(), app.solution_config.tle_count),
            re_count=_parse_int(count_vars["RE"].get(), app.solution_config.re_count),
            languages=langs or None,
        )
        if app.current_contest and not app._busy:
            app._rebuild_flows()
            app._refresh_problem_tree()
        dlg.destroy()

    make_button(btn_row, "Clear Contest Cache", _clear_cache).pack(side="left")
    make_button(
        btn_row,
        "Save Settings",
        _save,
        bg=PALETTE["accent"],
        hover_bg=PALETTE["accent_hover"],
    ).pack(side="right")
    make_button(btn_row, "Cancel", dlg.destroy).pack(side="right", padx=(0, 8))
