"""Stage 1: Source Intake, Getting-Started Checklist, and Problem Queue."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import dearpygui.dearpygui as dpg

from ai_bridge.models import backend_requires_api_key

from ...studio import StudioController
from ..theme import PALETTE, ThemeHandles
from ..widgets import (
    card,
    heading_text,
    set_item_enabled,
    status_badge,
    toolbar_row,
)
from .system.helpers import has_usable_key_for_profile

EXAMPLE_SOURCES: tuple[tuple[str, str], ...] = (
    ("Contest 1950", "https://codeforces.com/contest/1950"),
    ("Single Problem (1950A)", "https://codeforces.com/contest/1950/problem/A"),
    ("Gym 104857", "https://codeforces.com/gym/104857"),
)

_IMPORT_SUBTABS: tuple[tuple[str, str], ...] = (
    ("link", "Codeforces Link"),
    ("pdf", "Upload PDFs (AI CLI)"),
)

_CLI_BACKENDS: frozenset[str] = frozenset(
    {"antigravity_cli", "codex_cli", "qoder_cli", "opencode_cli"}
)


def _open_os_pdf_picker() -> list[str]:
    """Open a native OS multi-file picker for selecting one or more PDF files."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        picked = filedialog.askopenfilenames(
            title="Select Contest or Problem PDF File(s)",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
        )
        return [str(p) for p in picked if str(p).strip()]
    finally:
        root.destroy()


def _parse_pdf_paths_text(raw: str) -> list[str]:
    """Split semicolon- or newline-delimited PDF path strings cleanly."""
    out: list[str] = []
    seen: set[str] = set()
    for line in raw.replace(";", "\n").splitlines():
        cleaned = line.strip().strip('"').strip("'")
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            out.append(cleaned)
    return out


class ImportView:
    """First workflow stage: detect a Codeforces contest/gym/group/problem and select problems."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._zoom: float = 1.0
        self._table_rows: list[int | str] = []
        self._rendered_sig: tuple[object, ...] = ()
        self._example_btns: dict[str, int | str] = {}
        self.active_subtab: str = "link"
        self._subtab_btns: dict[str, int | str] = {}
        self._subtab_panels: dict[str, int | str] = {}
        self._pdf_paths: list[str] = []
        self._pdf_model_map: dict[str, str] = {}
        self._pdf_models_sig: tuple[object, ...] = ()

        with dpg.group(parent=parent) as self.root:
            # Top Intake Card with segmented Link / Upload PDFs sub-tabs (auto-sized so boxes never clip)
            with card(
                themes, kind="card", height=0, auto_resize_y=True
            ) as self.intake_card:
                with toolbar_row():
                    heading_text("1 · Import Contest Source", themes)
                    with dpg.group(horizontal=True):
                        for tab_key, tab_lbl in _IMPORT_SUBTABS:
                            tbtn = dpg.add_button(
                                label=tab_lbl,
                                user_data=tab_key,
                                callback=self._on_subtab_clicked,
                            )
                            self._subtab_btns[tab_key] = tbtn

                # Sub-tab 1: Codeforces Link / ID
                with dpg.group(show=True) as self.link_panel:
                    self._subtab_panels["link"] = self.link_panel
                    dpg.add_text(
                        "Paste a contest, gym, group, or problem URL / ID (detected automatically).",
                        color=PALETTE["muted"],
                    )
                    with toolbar_row():
                        self.input_field = dpg.add_input_text(
                            width=-1,
                            hint="1950, 104857, /group/.../contest/720395, or /contest/1950/problem/A",
                            on_enter=True,
                            callback=self._on_detect,
                        )
                        self.detect_btn = dpg.add_button(
                            label="Detect Source",
                            callback=self._on_detect,
                        )
                        dpg.bind_item_theme(self.detect_btn, themes.primary_btn)

                # Sub-tab 2: Upload Single or Multiple PDFs -> AI CLI problem extractor
                with dpg.group(show=False) as self.pdf_panel:
                    self._subtab_panels["pdf"] = self.pdf_panel
                    with toolbar_row():
                        self.pdf_title_input = dpg.add_input_text(
                            width=-1,
                            hint="Optional contest title (auto-detected from PDF cover if blank)",
                        )
                        with dpg.group(horizontal=True):
                            dpg.add_text("AI CLI / Model:", color=PALETTE["muted"])
                            self.pdf_model_combo = dpg.add_combo(
                                items=["Auto (Active Model)"],
                                default_value="Auto (Active Model)",
                                width=240,
                            )
                    with toolbar_row():
                        self.pdf_paths_input = dpg.add_input_text(
                            width=-1,
                            hint="Click 'Add PDF(s)...' or paste one or more .pdf paths (separated by ';')",
                            callback=self._on_pdf_paths_typed,
                        )
                        with dpg.group(horizontal=True):
                            self.pdf_add_btn = dpg.add_button(
                                label="Add PDF(s)...",
                                callback=self._on_pick_pdfs,
                            )
                            dpg.bind_item_theme(self.pdf_add_btn, themes.secondary_btn)
                            self.pdf_clear_btn = dpg.add_button(
                                label="Clear",
                                callback=self._on_clear_pdfs,
                            )
                            dpg.bind_item_theme(self.pdf_clear_btn, themes.subtle_btn)
                            self.pdf_extract_btn = dpg.add_button(
                                label="Extract Problems (AI)",
                                callback=self._on_import_pdfs,
                            )
                            dpg.bind_item_theme(
                                self.pdf_extract_btn, themes.primary_btn
                            )
                    self.pdf_summary_txt = dpg.add_text(
                        "Select 1 contest PDF or multiple per-problem PDFs to extract problem labels & names for Workbench.",
                        color=PALETTE["muted"],
                    )

            # Spacious Problem Queue Card (or Getting-Started Onboarding when empty)
            with card(themes, kind="card", scrollable=True) as self.queue_card:
                # Borderless inline contest header (visible once a contest is detected)
                with dpg.group(show=False) as self.contest_hdr_group:
                    with toolbar_row():
                        with dpg.group(horizontal=True):
                            self.contest_title_text = heading_text("", themes)
                            dpg.add_spacer(width=14)
                            self.contest_meta_text = dpg.add_text(
                                "", color=PALETTE["muted"]
                            )
                        self.select_all_chk = dpg.add_checkbox(
                            label="Select All",
                            default_value=True,
                            callback=self._on_toggle_select_all,
                        )
                    dpg.add_separator()

                # Guided Getting-Started Onboarding State when no contest is loaded
                with dpg.group() as self.empty_state_group:
                    dpg.add_spacer(height=6)
                    heading_text("Getting Started Checklist", themes)
                    dpg.add_text(
                        "Verify your browser bridge and AI model below, then paste a Codeforces link above (or try an example).",
                        color=PALETTE["muted"],
                    )
                    dpg.add_spacer(height=6)

                    with card(themes, kind="subcard", auto_resize_y=True):
                        # Checklist Row 1: Browser Extension
                        with toolbar_row():
                            with dpg.group():
                                dpg.add_text(
                                    "1. Chrome / Edge Extension Bridge",
                                    color=PALETTE["text"],
                                )
                                self.onboard_ext_txt = dpg.add_text(
                                    "", color=PALETTE["warn"]
                                )
                            dpg.add_text(
                                "chrome://extensions", color=PALETTE["subtle"]
                            )

                        dpg.add_separator()

                        # Checklist Row 2: Active AI Model
                        with toolbar_row():
                            with dpg.group():
                                dpg.add_text(
                                    "2. Active AI Model",
                                    color=PALETTE["text"],
                                )
                                self.onboard_model_txt = dpg.add_text(
                                    "", color=PALETTE["success"]
                                )
                            self.change_model_btn = dpg.add_button(
                                label="Change Model ->",
                                callback=lambda: self.ctrl.open_system_tab("models"),
                            )
                            dpg.bind_item_theme(
                                self.change_model_btn, themes.secondary_btn
                            )

                        dpg.add_separator()

                        # Checklist Row 3: Quick Example Sources
                        dpg.add_text(
                            "3. Quick Example Sources (click to fill input above)",
                            color=PALETTE["text"],
                        )
                        with dpg.group(horizontal=True):
                            for lbl, url in EXAMPLE_SOURCES:
                                ebtn = dpg.add_button(
                                    label=lbl,
                                    user_data=url,
                                    callback=self._on_fill_example,
                                )
                                dpg.bind_item_theme(ebtn, themes.secondary_btn)
                                self._example_btns[lbl] = ebtn

                self.problems_table = dpg.add_table(
                    header_row=True,
                    resizable=True,
                    scrollY=True,
                    show=False,
                    height=-1,
                    policy=dpg.mvTable_SizingStretchProp,
                    borders_innerH=True,
                    borders_outerH=True,
                    borders_innerV=True,
                    borders_outerV=True,
                )
                dpg.add_table_column(
                    parent=self.problems_table, label="Use", init_width_or_weight=0.06
                )
                dpg.add_table_column(
                    parent=self.problems_table, label="ID", init_width_or_weight=0.06
                )
                dpg.add_table_column(
                    parent=self.problems_table,
                    label="Problem Name",
                    init_width_or_weight=0.38,
                )
                dpg.add_table_column(
                    parent=self.problems_table,
                    label="Samples",
                    init_width_or_weight=0.09,
                )
                dpg.add_table_column(
                    parent=self.problems_table,
                    label="Pipeline Status",
                    init_width_or_weight=0.26,
                )
                dpg.add_table_column(
                    parent=self.problems_table,
                    label="Action",
                    init_width_or_weight=0.15,
                )

                # Contextual Bottom Bar (only shown after problems are selected or while busy)
                with dpg.group(show=False) as self.actions_bar:
                    dpg.add_separator()
                    with toolbar_row():
                        with dpg.group(horizontal=True):
                            self.selected_count_text = dpg.add_text(
                                "", color=PALETTE["accent"]
                            )
                            dpg.add_spacer(width=8)
                            self.sel_none_btn = dpg.add_button(
                                label="Clear",
                                callback=self._on_select_none,
                            )
                            dpg.bind_item_theme(self.sel_none_btn, themes.subtle_btn)
                        with dpg.group(horizontal=True):
                            self.workbench_btn = dpg.add_button(
                                label="Open Workbench ->",
                                callback=self._open_first_selected,
                            )
                            dpg.bind_item_theme(
                                self.workbench_btn, themes.primary_btn
                            )

                            self.dump_btn = dpg.add_button(
                                label="Dump & Run Pipeline",
                                callback=self.ctrl.dump_selected_contest,
                            )
                            dpg.bind_item_theme(self.dump_btn, themes.success_btn)

                            self.save_db_btn = dpg.add_button(
                                label="Save Selected to DB",
                                callback=self._on_save_selected_db,
                            )
                            dpg.bind_item_theme(
                                self.save_db_btn, themes.secondary_btn
                            )

                            self.stop_btn = dpg.add_button(
                                label="Stop",
                                show=False,
                                callback=self.ctrl.stop_active_task,
                            )
                            dpg.bind_item_theme(self.stop_btn, themes.danger_btn)

        self.select_subtab("link")
        self.refresh_pdf_models()
        self.refresh_onboarding()

    def _actions_bar_offset(self) -> int:
        return max(46, round(54 * self._zoom))

    def apply_zoom(self, scale: float) -> None:
        self._zoom = scale
        if dpg.does_item_exist(self.pdf_model_combo):
            dpg.configure_item(
                self.pdf_model_combo, width=max(190, round(240 * scale))
            )
        if self.ctrl.current_contest is not None:
            show_actions = bool(self.ctrl.selected_indices) or self.ctrl.busy
            dpg.configure_item(
                self.problems_table,
                height=-self._actions_bar_offset() if show_actions else -1,
            )

    def _on_subtab_clicked(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data in self._subtab_panels:
            self.select_subtab(user_data)

    def select_subtab(self, key: str) -> None:
        if key not in self._subtab_panels:
            return
        self.active_subtab = key
        for tab_k, panel_id in self._subtab_panels.items():
            dpg.configure_item(panel_id, show=(tab_k == key))
        for tab_k, btn_id in self._subtab_btns.items():
            dpg.bind_item_theme(
                btn_id,
                self.themes.subtab_active
                if tab_k == key
                else self.themes.subtab_idle,
            )

    def refresh_pdf_models(self) -> None:
        """Populate the PDF import AI CLI / Model selector from configured profiles."""
        if not dpg.does_item_exist(self.pdf_model_combo):
            return
        active_prof = self.ctrl.active_profile()
        enabled_profiles = [p for p in self.ctrl.config.models if p.enabled]
        cli_first = sorted(
            enabled_profiles,
            key=lambda p: (0 if p.backend in _CLI_BACKENDS else 1, p.name.lower()),
        )
        sig = (
            active_prof.id,
            active_prof.backend,
            tuple((p.id, p.name, p.backend) for p in cli_first),
        )
        if sig == self._pdf_models_sig:
            return
        self._pdf_models_sig = sig

        auto_lbl = f"Auto ({active_prof.name} [{active_prof.backend}])"
        items: list[str] = [auto_lbl]
        mapping: dict[str, str] = {auto_lbl: ""}
        for prof in cli_first:
            tag = "CLI" if prof.backend in _CLI_BACKENDS else prof.backend
            lbl = f"[{tag}] {prof.name} ({prof.backend})"
            if lbl not in mapping:
                items.append(lbl)
                mapping[lbl] = prof.id

        cur_val = str(dpg.get_value(self.pdf_model_combo) or "")
        self._pdf_model_map = mapping
        dpg.configure_item(self.pdf_model_combo, items=items)
        if cur_val not in mapping:
            dpg.set_value(self.pdf_model_combo, auto_lbl)

    def _sync_pdf_summary(self) -> None:
        if not self._pdf_paths:
            dpg.configure_item(
                self.pdf_summary_txt,
                default_value=(
                    "Select 1 contest PDF or multiple per-problem PDFs to extract "
                    "problem labels & names for Workbench."
                ),
                color=PALETTE["muted"],
            )
            return
        names = [Path(p).name for p in self._pdf_paths]
        preview = ", ".join(names[:5])
        if len(names) > 5:
            preview += f", +{len(names) - 5} more"
        dpg.configure_item(
            self.pdf_summary_txt,
            default_value=f"● {len(names)} PDF(s) queued: {preview}",
            color=PALETTE["teal"],
        )

    def set_pdf_paths(self, paths: list[str], *, append: bool = False) -> None:
        """Update selected PDF paths cleanly (deduplicated) and refresh input + summary."""
        base = list(self._pdf_paths) if append else []
        seen = {p.lower() for p in base}
        for raw in paths:
            cleaned = str(raw).strip().strip('"').strip("'")
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                base.append(cleaned)
        self._pdf_paths = base
        dpg.set_value(self.pdf_paths_input, "; ".join(self._pdf_paths))
        self._sync_pdf_summary()

    def _on_pdf_paths_typed(self, _sender: int | str, app_data: Any) -> None:
        self._pdf_paths = _parse_pdf_paths_text(str(app_data or ""))
        self._sync_pdf_summary()

    def _on_pick_pdfs(self) -> None:
        if self.ctrl.busy:
            return
        try:
            picked = _open_os_pdf_picker()
        except Exception as exc:  # noqa: BLE001
            self.ctrl.notify(
                "File Picker Unavailable",
                f"Could not open OS file picker ({exc}). Paste .pdf paths directly separated by ';'.",
                level="warn",
            )
            return
        if picked:
            self.set_pdf_paths(picked, append=True)

    def _on_clear_pdfs(self) -> None:
        if self.ctrl.busy:
            return
        self.set_pdf_paths([], append=False)

    def _on_import_pdfs(self) -> None:
        if self.ctrl.busy:
            return
        raw_paths = str(dpg.get_value(self.pdf_paths_input) or "")
        paths = _parse_pdf_paths_text(raw_paths)
        self._pdf_paths = paths
        self._sync_pdf_summary()
        title = str(dpg.get_value(self.pdf_title_input) or "").strip()
        sel_lbl = str(dpg.get_value(self.pdf_model_combo) or "")
        model_ref = self._pdf_model_map.get(sel_lbl, "")
        self.ctrl.import_pdf_contest(
            paths,
            contest_title=title,
            model_ref=model_ref,
        )

    def _on_fill_example(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.select_subtab("link")
            dpg.set_value(self.input_field, user_data)
            dpg.focus_item(self.input_field)

    def _on_toggle_select_all(self, _sender: int | str, app_data: Any) -> None:
        self.ctrl.select_all_problems(bool(app_data))

    def _on_select_none(self) -> None:
        self.ctrl.select_all_problems(False)

    def _on_save_selected_db(self) -> None:
        self.ctrl.save_contest_to_db(use_selected_only=True)

    def _on_toggle_problem(
        self, _sender: int | str, app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.toggle_problem_selected(user_data, bool(app_data))

    def _on_open_problem(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.open_problem_in_workbench(user_data)

    def _on_detect(self) -> None:
        if self.ctrl.busy:
            return
        raw = str(dpg.get_value(self.input_field) or "")
        self.ctrl.detect_contest(raw, kind="Auto")

    def _open_first_selected(self) -> None:
        contest = self.ctrl.current_contest
        if not contest or not contest.problems:
            self.ctrl.set_stage("workbench")
            return
        self.ctrl.open_gym_overview()

    def set_grabbed_url(self, url: str) -> None:
        self.select_subtab("link")
        dpg.set_value(self.input_field, url)

    def refresh_onboarding(self) -> None:
        """Refresh live extension and AI model readiness inside the empty-state checklist."""
        ws_url = self.ctrl.runtime.server.ws_url
        if self.ctrl.extension_connected:
            dpg.configure_item(
                self.onboard_ext_txt,
                default_value=f"● Connected on {ws_url} — ready to fetch Codeforces contests & Gyms.",
                color=PALETTE["success"],
            )
        else:
            dpg.configure_item(
                self.onboard_ext_txt,
                default_value=f"○ Offline ({ws_url}) — Load unpacked extension/ in Chrome and open codeforces.com.",
                color=PALETTE["warn"],
            )

        prof = self.ctrl.active_profile()
        needs_key = backend_requires_api_key(prof.backend) and not (
            has_usable_key_for_profile(self.ctrl, prof)
        )
        if needs_key:
            dpg.configure_item(
                self.onboard_model_txt,
                default_value=f"! {prof.name} [{prof.backend}] — API key required (add one in Settings -> API Keys).",
                color=PALETTE["warn"],
            )
        else:
            dpg.configure_item(
                self.onboard_model_txt,
                default_value=f"● {prof.name} [{prof.backend}] — Ready",
                color=PALETTE["success"],
            )

    def refresh_busy_state(self) -> None:
        """Keep Detect, PDF import, Dump, Save, and Stop buttons gated accurately while tasks run."""
        busy = bool(self.ctrl.busy)
        set_item_enabled(self.detect_btn, not busy)
        set_item_enabled(self.pdf_add_btn, not busy)
        set_item_enabled(self.pdf_clear_btn, not busy)
        set_item_enabled(self.pdf_extract_btn, not busy)
        set_item_enabled(self.dump_btn, not busy)
        set_item_enabled(self.save_db_btn, not busy)
        set_item_enabled(self.stop_btn, busy)

        contest = self.ctrl.current_contest
        if contest is None:
            dpg.configure_item(self.actions_bar, show=False)
            return
        sel_count = len(self.ctrl.selected_indices)
        show_actions = sel_count > 0 or busy
        dpg.configure_item(self.actions_bar, show=show_actions)
        dpg.configure_item(
            self.problems_table,
            height=-self._actions_bar_offset() if show_actions else -1,
        )
        dpg.configure_item(self.stop_btn, show=busy)
        if not sel_count and busy:
            dpg.configure_item(
                self.selected_count_text, default_value="Running task..."
            )

    def refresh(self, *, force: bool = False) -> None:
        self.refresh_pdf_models()
        self.refresh_onboarding()
        self.refresh_busy_state()

        contest = self.ctrl.current_contest
        if contest is None:
            dpg.configure_item(self.contest_hdr_group, show=False)
            dpg.configure_item(self.problems_table, show=False)
            dpg.configure_item(self.actions_bar, show=False)
            dpg.configure_item(self.empty_state_group, show=True)
            dpg.configure_item(self.contest_title_text, default_value="")
            dpg.configure_item(self.contest_meta_text, default_value="")
            if self._rendered_sig != ("empty",):
                for row in self._table_rows:
                    if dpg.does_item_exist(row):
                        dpg.delete_item(row)
                self._table_rows.clear()
                self._rendered_sig = ("empty",)
            return

        sel_count = len(self.ctrl.selected_indices)
        total_count = len(contest.problems)
        all_selected = total_count > 0 and sel_count == total_count
        show_actions = sel_count > 0 or self.ctrl.busy

        dpg.configure_item(self.empty_state_group, show=False)
        dpg.configure_item(self.contest_hdr_group, show=True)
        dpg.configure_item(self.actions_bar, show=show_actions)
        dpg.configure_item(
            self.problems_table,
            show=True,
            height=-self._actions_bar_offset() if show_actions else -1,
        )

        dpg.configure_item(
            self.contest_title_text,
            default_value=f"{contest.title} ({contest.kind} #{contest.contest_id})",
        )
        dpg.configure_item(
            self.contest_meta_text,
            default_value=(
                f"{sel_count}/{total_count} selected"
                f"  |  Attachments: {len(contest.attachments)}"
            ),
        )
        dpg.set_value(self.select_all_chk, all_selected)
        dpg.configure_item(
            self.selected_count_text,
            default_value=f"{sel_count} selected" if sel_count else "Running task...",
        )
        dpg.configure_item(self.sel_none_btn, show=sel_count > 0)
        dpg.configure_item(self.workbench_btn, show=sel_count > 0)
        dpg.configure_item(
            self.dump_btn,
            show=sel_count > 0,
            label=f"Dump & Run ({sel_count})" if sel_count else "Dump & Run Pipeline",
        )
        dpg.configure_item(self.save_db_btn, show=sel_count > 0)
        dpg.configure_item(self.stop_btn, show=self.ctrl.busy)

        flow_sigs: list[tuple[str, str, str]] = []
        for p in contest.problems:
            fl = self.ctrl.problem_flows.get(p.index)
            flow_sigs.append(
                (p.index, fl.overall_status, fl.current_step_label)
                if fl is not None
                else (p.index, "pending", "")
            )
        sig = (
            contest.contest_id,
            contest.title,
            tuple(sorted(self.ctrl.selected_indices)),
            tuple(flow_sigs),
        )
        if not force and sig == self._rendered_sig:
            return
        self._rendered_sig = sig

        for row in self._table_rows:
            if dpg.does_item_exist(row):
                dpg.delete_item(row)
        self._table_rows.clear()

        for prob in contest.problems:
            flow = self.ctrl.problem_flows.get(prob.index)
            status_lbl = flow.current_step_label if flow else ""
            overall = flow.overall_status if flow else "pending"

            with dpg.table_row(parent=self.problems_table) as row_id:
                self._table_rows.append(row_id)
                dpg.add_checkbox(
                    default_value=prob.index in self.ctrl.selected_indices,
                    user_data=prob.index,
                    callback=self._on_toggle_problem,
                )
                dpg.add_text(prob.index, color=PALETTE["accent"])
                dpg.add_text(prob.name, color=PALETTE["text"])
                dpg.add_text(str(len(prob.samples)), color=PALETTE["muted"])
                status_badge(overall, status_lbl, max_len=38)
                btn = dpg.add_button(
                    label="Workbench ->",
                    user_data=prob.index,
                    callback=self._on_open_problem,
                )
                dpg.bind_item_theme(btn, self.themes.secondary_btn)
