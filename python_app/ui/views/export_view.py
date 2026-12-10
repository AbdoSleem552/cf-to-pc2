"""Stage 3: Problem Database & Multi-Problem PC^2 Contest Builder."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import dearpygui.dearpygui as dpg

from pc2_bridge.cdp import sanitize_cdp_short_name

from ...library import POLYGON_ENV_KEY, POLYGON_ENV_SECRET, ProblemDBEntry
from ...studio import StudioController, open_path_in_os
from ..theme import PALETTE, ThemeHandles
from ..widgets import (
    ConfirmDialog,
    card,
    empty_state,
    heading_text,
    set_item_enabled,
    toolbar_row,
)

_EXPORT_SUBTABS: tuple[tuple[str, str], ...] = (
    ("pc2", "PC^2 Contest"),
    ("polygon", "Polygon"),
)


class ExportView:
    """Third workflow stage: curate saved problems and package ready-to-import PC^2 CDPs."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
        *,
        confirm_dialog: ConfirmDialog | None = None,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._confirm = confirm_dialog
        self._db_rows: list[int | str] = []
        self._sel_rows: list[int | str] = []
        self._rendered_sig: tuple[object, ...] = ()
        self._last_tick_dot_phase: int = -1
        self.active_subtab: str = "pc2"
        self._subtab_btns: dict[str, int | str] = {}
        self._subtab_panels: dict[str, int | str] = {}

        with dpg.group(parent=parent) as self.root, dpg.group(horizontal=True):
            # Left: Problem DB Library
            with card(
                themes, kind="card", width=-555, scrollable=True
            ) as self.left_card:
                with dpg.group(horizontal=True):
                    heading_text("3A. Saved Problem Library", themes)
                    dpg.add_spacer(width=12)
                    self.save_cur_btn = dpg.add_button(
                        label="Save Loaded Contest",
                        callback=self._save_loaded_contest,
                    )
                    dpg.bind_item_theme(self.save_cur_btn, themes.secondary_btn)
                    self.scan_btn = dpg.add_button(
                        label="Scan Dumps Folder",
                        callback=self.ctrl.import_dumps_to_db,
                    )
                    dpg.bind_item_theme(self.scan_btn, themes.secondary_btn)

                dpg.add_text(
                    "Select problems to include in your multi-problem PC^2 contest package or import a URL directly.",
                    color=PALETTE["muted"],
                )

                with dpg.group(horizontal=True):
                    self.add_url_input = dpg.add_input_text(
                        width=-225,
                        hint="https://codeforces.com/contest/1950/problem/A",
                    )
                    self.add_q_btn = dpg.add_button(
                        label="Add URL",
                        callback=self._on_add_url_only,
                    )
                    dpg.bind_item_theme(self.add_q_btn, themes.secondary_btn)
                    self.add_full_btn = dpg.add_button(
                        label="Add + Setup AI",
                        callback=self._on_add_url_setup,
                    )
                    dpg.bind_item_theme(self.add_full_btn, themes.primary_btn)

                dpg.add_separator()
                self.db_empty_group = empty_state(
                    "No problems in library yet.",
                    "Save prepared problems from 1 · Import or 2 · Workbench, click 'Scan Dumps Folder' above, "
                    "or paste a Codeforces problem URL and click 'Add + Setup AI'.",
                    themes,
                )
                self.db_table = dpg.add_table(
                    header_row=True,
                    resizable=True,
                    scrollY=True,
                    show=False,
                    policy=dpg.mvTable_SizingStretchProp,
                    borders_innerH=True,
                    borders_outerH=True,
                )
                dpg.add_table_column(
                    parent=self.db_table, label="Use", init_width_or_weight=0.08
                )
                dpg.add_table_column(
                    parent=self.db_table, label="Title", init_width_or_weight=0.38
                )
                dpg.add_table_column(
                    parent=self.db_table, label="Type", init_width_or_weight=0.18
                )
                dpg.add_table_column(
                    parent=self.db_table, label="PC^2 Ready", init_width_or_weight=0.16
                )
                dpg.add_table_column(
                    parent=self.db_table, label="Actions", init_width_or_weight=0.20
                )

            # Right: Multi-Problem Contest Builder (PC^2) & Polygon Exporter
            with card(
                themes, kind="card", width=545, scrollable=True
            ) as self.right_card:
                with toolbar_row():
                    heading_text("3B. Export & Publish", themes)
                    with dpg.group(horizontal=True):
                        for tab_key, tab_lbl in _EXPORT_SUBTABS:
                            tbtn = dpg.add_button(
                                label=tab_lbl,
                                user_data=tab_key,
                                callback=self._on_subtab_clicked,
                            )
                            self._subtab_btns[tab_key] = tbtn

                with dpg.group(show=True) as self.pc2_panel:
                    self._subtab_panels["pc2"] = self.pc2_panel
                    with card(themes, kind="subcard", height=258) as self.meta_box:
                        with dpg.table(
                            header_row=False,
                            policy=dpg.mvTable_SizingStretchProp,
                            borders_innerH=False,
                            borders_outerH=False,
                            borders_innerV=False,
                            borders_outerV=False,
                        ):
                            dpg.add_table_column(init_width_or_weight=0.52)
                            dpg.add_table_column(init_width_or_weight=0.24)
                            dpg.add_table_column(init_width_or_weight=0.24)
                            with dpg.table_row():
                                with dpg.group():
                                    dpg.add_text("Contest Name", color=PALETTE["muted"])
                                    self.contest_name_input = dpg.add_input_text(
                                        default_value="Custom PC^2 Contest", width=-1
                                    )
                                with dpg.group():
                                    dpg.add_text("Short Name", color=PALETTE["muted"])
                                    self.short_name_input = dpg.add_input_text(
                                        default_value="CFPC2", width=-1
                                    )
                                with dpg.group():
                                    dpg.add_text("Duration", color=PALETTE["muted"])
                                    self.duration_input = dpg.add_input_text(
                                        default_value="5:00:00", width=-1
                                    )
                        with dpg.table(
                            header_row=False,
                            policy=dpg.mvTable_SizingStretchProp,
                            borders_innerH=False,
                            borders_outerH=False,
                            borders_innerV=False,
                            borders_outerV=False,
                        ):
                            dpg.add_table_column(init_width_or_weight=0.60)
                            dpg.add_table_column(init_width_or_weight=0.20)
                            dpg.add_table_column(init_width_or_weight=0.20)
                            with dpg.table_row():
                                with dpg.group():
                                    dpg.add_text("Export Folder", color=PALETTE["muted"])
                                    self.export_dir_input = dpg.add_input_text(
                                        default_value="",
                                        hint="(auto pc2_contests/<short>)",
                                        width=-1,
                                    )
                                with dpg.group():
                                    dpg.add_text("Teams", color=PALETTE["muted"])
                                    self.teams_input = dpg.add_input_int(
                                        default_value=20, min_value=1, step=0, width=-1
                                    )
                                with dpg.group():
                                    dpg.add_text("Judges", color=PALETTE["muted"])
                                    self.judges_input = dpg.add_input_int(
                                        default_value=5, min_value=1, step=0, width=-1
                                    )
                        with dpg.group(horizontal=True):
                            self.include_subs_chk = dpg.add_checkbox(
                                label="Include AC/WA submissions", default_value=True
                            )
                            self.include_standings_chk = dpg.add_checkbox(
                                label="Standings (index.php)", default_value=True
                            )
                        self.virtual_teams_input = dpg.add_input_text(
                            default_value="",
                            hint="Optional Virtual.json path (blank = standard Virtual.json)",
                            width=-1,
                        )

                    with dpg.group(horizontal=True):
                        dpg.add_text("Contest Problem Order", color=PALETTE["teal"])
                        dpg.add_spacer(width=12)
                        clr_btn = dpg.add_button(
                            label="Clear Order",
                            callback=self.ctrl.clear_db_selected,
                        )
                        dpg.bind_item_theme(clr_btn, themes.secondary_btn)

                    with card(
                        themes, kind="transparent", height=-118, scrollable=True
                    ) as self.sel_host:
                        self.sel_empty_group = empty_state(
                            "No contest problems selected.",
                            "Check 'Use' next to PC^2-ready problems in 3A on the left to assign contest slots A, B, C...",
                            themes,
                            wrap=470,
                        )
                        self.sel_table = dpg.add_table(
                            header_row=True,
                            height=-1,
                            scrollY=True,
                            show=False,
                            policy=dpg.mvTable_SizingStretchProp,
                            borders_innerH=True,
                            borders_outerH=True,
                        )
                        dpg.add_table_column(
                            parent=self.sel_table, label="Slot", init_width_or_weight=0.10
                        )
                        dpg.add_table_column(
                            parent=self.sel_table,
                            label="Problem",
                            init_width_or_weight=0.46,
                        )
                        dpg.add_table_column(
                            parent=self.sel_table, label="Type", init_width_or_weight=0.18
                        )
                        dpg.add_table_column(
                            parent=self.sel_table, label="Order", init_width_or_weight=0.26
                        )

                    with dpg.group(horizontal=True):
                        self.build_btn = dpg.add_button(
                            label="Build PC^2 CDP",
                            callback=self.generate_contest,
                        )
                        dpg.bind_item_theme(self.build_btn, themes.primary_btn)
                        self.verify_btn = dpg.add_button(
                            label="Verify in PC^2 Server",
                            callback=self.ctrl.verify_last_pc2_contest,
                        )
                        dpg.bind_item_theme(self.verify_btn, themes.success_btn)
                        open_exp_btn = dpg.add_button(
                            label="Open Export",
                            callback=self._open_export_folder,
                        )
                        dpg.bind_item_theme(open_exp_btn, themes.secondary_btn)
                        self.open_standings_btn = dpg.add_button(
                            label="Standings",
                            callback=self._open_standings_folder,
                        )
                        dpg.bind_item_theme(self.open_standings_btn, themes.secondary_btn)

                # Sub-tab 2: Polygon Folder Export & Direct API Upload
                with dpg.group(show=False) as self.polygon_panel:
                    self._subtab_panels["polygon"] = self.polygon_panel
                    with card(themes, kind="subcard", height=0, auto_resize_y=True):
                        dpg.add_text(
                            "Export selected problem(s) as a Polygon folder (statement TeX, tests, solutions, problem.json) or push directly via the Polygon HTTP API.",
                            color=PALETTE["muted"],
                            wrap=485,
                        )
                        self.polygon_target_txt = dpg.add_text(
                            "Target: select problem(s) in 3A or open one in Workbench.",
                            color=PALETTE["teal"],
                            wrap=485,
                        )
                        dpg.add_separator()
                        dpg.add_text(
                            "Polygon API Key (Polygon -> Settings -> API keys)",
                            color=PALETTE["muted"],
                        )
                        self.polygon_key_input = dpg.add_input_text(
                            default_value=(
                                self.ctrl.config.polygon_api_key
                                or os.environ.get(POLYGON_ENV_KEY, "")
                            ),
                            hint="POLYGON_API_KEY",
                            width=-1,
                        )
                        dpg.add_text("Polygon API Secret", color=PALETTE["muted"])
                        with toolbar_row():
                            self.polygon_secret_input = dpg.add_input_text(
                                default_value=(
                                    self.ctrl.config.polygon_api_secret
                                    or os.environ.get(POLYGON_ENV_SECRET, "")
                                ),
                                hint="POLYGON_API_SECRET",
                                password=True,
                                width=-1,
                            )
                            self.polygon_save_keys_btn = dpg.add_button(
                                label="Save Keys",
                                callback=self._on_save_polygon_keys,
                            )
                            dpg.bind_item_theme(
                                self.polygon_save_keys_btn, themes.secondary_btn
                            )

                        with dpg.table(
                            header_row=False,
                            policy=dpg.mvTable_SizingStretchProp,
                            borders_innerH=False,
                            borders_outerH=False,
                            borders_innerV=False,
                            borders_outerV=False,
                        ):
                            dpg.add_table_column(init_width_or_weight=0.58)
                            dpg.add_table_column(init_width_or_weight=0.42)
                            with dpg.table_row():
                                with dpg.group():
                                    dpg.add_text(
                                        "Problem Name (optional)", color=PALETTE["muted"]
                                    )
                                    self.polygon_problem_name_input = dpg.add_input_text(
                                        default_value="",
                                        hint="blank = auto from title",
                                        width=-1,
                                    )
                                with dpg.group():
                                    dpg.add_text(
                                        "Problem ID (optional)", color=PALETTE["muted"]
                                    )
                                    self.polygon_problem_id_input = dpg.add_input_text(
                                        default_value="",
                                        hint="blank = create new",
                                        width=-1,
                                    )

                        dpg.add_text(
                            "Export Folder (optional)", color=PALETTE["muted"]
                        )
                        self.polygon_out_dir_input = dpg.add_input_text(
                            default_value="",
                            hint="(auto polygon_exports/<name>)",
                            width=-1,
                        )

                        with dpg.group(horizontal=True):
                            self.polygon_verify_chk = dpg.add_checkbox(
                                label="Verify solutions", default_value=True
                            )
                            self.polygon_full_chk = dpg.add_checkbox(
                                label="Full package", default_value=False
                            )
                            self.polygon_wait_chk = dpg.add_checkbox(
                                label="Wait for build", default_value=False
                            )
                        with dpg.group(horizontal=True):
                            self.polygon_grant_cf_chk = dpg.add_checkbox(
                                label="Add 'codeforces' manager", default_value=True
                            )
                            self.polygon_grant_cf_level = dpg.add_combo(
                                items=["READ", "WRITE"],
                                default_value="READ",
                                width=84,
                            )
                        dpg.add_text(
                            "Uses C++ testlib.h validator / interactor / checker generated by the Workbench 'Polygon Testlib' step.",
                            color=PALETTE["subtle"],
                            wrap=485,
                        )

                    dpg.add_spacer(height=4)
                    with dpg.group(horizontal=True):
                        self.polygon_export_btn = dpg.add_button(
                            label="Export Polygon Folder",
                            callback=self._on_export_polygon_folder,
                        )
                        dpg.bind_item_theme(self.polygon_export_btn, themes.secondary_btn)
                        self.polygon_push_btn = dpg.add_button(
                            label="Push to Polygon",
                            callback=self._on_push_polygon,
                        )
                        dpg.bind_item_theme(self.polygon_push_btn, themes.primary_btn)
                        self.polygon_dry_btn = dpg.add_button(
                            label="Dry Run",
                            callback=self._on_dry_run_polygon,
                        )
                        dpg.bind_item_theme(self.polygon_dry_btn, themes.subtle_btn)
                        self.polygon_open_btn = dpg.add_button(
                            label="Open Dir",
                            callback=self._open_polygon_folder,
                        )
                        dpg.bind_item_theme(self.polygon_open_btn, themes.secondary_btn)

                self.progress_bar = dpg.add_progress_bar(
                    default_value=0.0,
                    width=-1,
                    height=20,
                    overlay="Ready",
                )

                self.export_status_txt = dpg.add_text(
                    "Select problems from the library to build a PC^2 CDP.",
                    color=PALETTE["muted"],
                    wrap=505,
                )

        self.select_subtab("pc2")

    def apply_zoom(self, scale: float) -> None:
        right_w = max(430, round(545 * scale))
        dpg.configure_item(self.right_card, width=right_w)
        dpg.configure_item(self.left_card, width=-(right_w + 10))
        dpg.configure_item(self.meta_box, height=max(216, round(258 * scale)))
        dpg.configure_item(self.sel_host, height=-max(98, round(118 * scale)))
        dpg.configure_item(self.progress_bar, height=max(18, round(20 * scale)))

    def _save_loaded_contest(self) -> None:
        self.ctrl.save_contest_to_db(use_selected_only=False)

    def _on_add_url_only(self) -> None:
        self._add_url(run_setup=False)

    def _on_add_url_setup(self) -> None:
        self._add_url(run_setup=True)

    def _on_toggle_db_entry(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.toggle_db_entry_in_contest(user_data)

    def _on_open_db_dir(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, Path):
            open_path_in_os(user_data)

    def _on_remove_db_entry(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if not isinstance(user_data, str) or not user_data:
            return
        eid = user_data
        entries = self.ctrl.problem_db.list_entries()
        entry = next((e for e in entries if e.id == eid), None)
        label = f"'{entry.title}' ({eid})" if entry is not None else f"'{eid}'"
        if self._confirm is not None:
            self._confirm.ask(
                title="Remove from Library?",
                message=f"Delete saved library problem {label} and its local DB copy?",
                confirm_label="Remove Problem",
                on_confirm=lambda: self._remove_db_entry_now(eid),
            )
        else:
            self._remove_db_entry_now(eid)

    def _remove_db_entry_now(self, entry_id: str) -> None:
        self.ctrl.remove_db_entry(entry_id)

    def _on_move_db_up(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.move_db_selected(user_data, -1)

    def _on_move_db_down(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.move_db_selected(user_data, 1)

    def _add_url(self, *, run_setup: bool) -> None:
        if self.ctrl.busy:
            return
        url = str(dpg.get_value(self.add_url_input) or "").strip()
        if url:
            dpg.set_value(self.add_url_input, "")
            self.ctrl.add_url_problem_to_db(url, run_setup=run_setup)

    def _resolve_export_dir(self) -> Path:
        raw = str(dpg.get_value(self.export_dir_input) or "").strip()
        short_raw = str(dpg.get_value(self.short_name_input) or "")
        short = sanitize_cdp_short_name(short_raw, "cfpc2")
        base_parent = self.ctrl.output_dir.parent / "pc2_contests"
        if not raw:
            return base_parent / short
        p = Path(raw)
        return p if p.is_absolute() else (base_parent / p)

    def refresh_progress(self) -> None:
        """Sync ExportView progress bar, button loading states, and status text from controller."""
        pct = max(0.0, min(1.0, float(self.ctrl.export_progress)))
        busy = bool(self.ctrl.busy)
        op_busy = bool(self.ctrl.export_busy)
        op = self.ctrl.export_op
        level = self.ctrl.export_status_level
        status_txt = self.ctrl.export_status_text or "Ready"

        for btn in (
            self.save_cur_btn,
            self.scan_btn,
            self.add_q_btn,
            self.add_full_btn,
            self.polygon_export_btn,
            self.polygon_push_btn,
            self.polygon_dry_btn,
            self.polygon_save_keys_btn,
        ):
            set_item_enabled(btn, not busy)

        dpg.configure_item(
            self.polygon_export_btn,
            label="Exporting..."
            if (op_busy and op == "polygon_export")
            else "Export Polygon Folder",
            enabled=not busy,
        )
        dpg.configure_item(
            self.polygon_push_btn,
            label="Pushing..."
            if (op_busy and op == "polygon_push")
            else "Push to Polygon",
            enabled=not busy,
        )

        dpg.configure_item(
            self.build_btn,
            label="Building..."
            if (op_busy and op == "build")
            else "Build PC^2 CDP",
            enabled=not busy,
        )
        dpg.configure_item(
            self.verify_btn,
            label="Testing PC^2..."
            if (op_busy and op == "verify")
            else "Verify in PC^2 Server",
            enabled=not busy,
        )

        first_line = status_txt.splitlines()[0] if status_txt else "Ready"
        if op_busy:
            phase = int(time.monotonic() * 3) % 3 + 1
            self._last_tick_dot_phase = phase
            dots = "." * phase
            base_msg = first_line.rstrip(".")
            overlay = f"{base_msg[:34]}{dots} {round(pct * 100)}%"
        elif level == "success":
            overlay = f"{'Verified' if op == 'verify' else 'Complete'} 100%"
        elif level == "error":
            overlay = "Failed"
        else:
            overlay = "Ready"

        dpg.configure_item(self.progress_bar, default_value=pct, overlay=overlay)

        status_col = (
            PALETTE["blue"]
            if level == "active"
            else PALETTE["success"]
            if level == "success"
            else PALETTE["error"]
            if level == "error"
            else PALETTE["muted"]
        )
        dpg.configure_item(
            self.export_status_txt, default_value=status_txt, color=status_col
        )

    def tick(self) -> None:
        """Animate loading dots in the export progress overlay while running."""
        if not self.ctrl.export_busy:
            return
        phase = int(time.monotonic() * 3) % 3 + 1
        if phase != self._last_tick_dot_phase:
            self.refresh_progress()

    def generate_contest(self) -> None:
        if not self.ctrl.db_selected_order:
            self.ctrl.notify(
                "No Problems Selected",
                "Select one or more PC^2-ready problems from the library.",
                level="warn",
            )
            return
        vt_raw = str(dpg.get_value(self.virtual_teams_input) or "").strip()
        self.ctrl.start_build_pc2_contest_export(
            self._resolve_export_dir(),
            contest_name=str(dpg.get_value(self.contest_name_input) or ""),
            short_name=str(dpg.get_value(self.short_name_input) or ""),
            duration=str(dpg.get_value(self.duration_input) or "5:00:00"),
            team_count=int(dpg.get_value(self.teams_input) or 20),
            judge_count=int(dpg.get_value(self.judges_input) or 5),
            include_submissions=bool(dpg.get_value(self.include_subs_chk)),
            include_standings=bool(dpg.get_value(self.include_standings_chk)),
            virtual_teams=vt_raw or None,
        )

    def _open_export_folder(self) -> None:
        target = self.ctrl.last_export_root or self._resolve_export_dir()
        target.mkdir(parents=True, exist_ok=True)
        open_path_in_os(target)

    def _open_standings_folder(self) -> None:
        base = self.ctrl.last_export_root or self._resolve_export_dir()
        xsl_dir = base / "data" / "xsl"
        target = xsl_dir if xsl_dir.is_dir() else base
        target.mkdir(parents=True, exist_ok=True)
        open_path_in_os(target)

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
        self._refresh_polygon_target_label()

    def _refresh_polygon_target_label(self) -> None:
        if not dpg.does_item_exist(self.polygon_target_txt):
            return
        targets = self.ctrl.resolve_polygon_target_dirs()
        if not targets:
            dpg.configure_item(
                self.polygon_target_txt,
                default_value="Target: check problem(s) in 3A (or open a problem in Workbench).",
                color=PALETTE["muted"],
            )
            return
        preview_items: list[str] = []
        for lbl, pdir in targets[:3]:
            poly_dir = pdir / "polygon"
            cpps = (
                sorted(p.name for p in poly_dir.glob("*.cpp"))
                if poly_dir.is_dir()
                else []
            )
            tag = f" [{', '.join(cpps)}]" if cpps else ""
            preview_items.append(f"{lbl[:24]}{tag}")
        preview = ", ".join(preview_items)
        if len(targets) > 3:
            preview += f", +{len(targets) - 3} more"
        dpg.configure_item(
            self.polygon_target_txt,
            default_value=f"● Ready ({len(targets)} problem(s)): {preview}",
            color=PALETTE["teal"],
        )

    def _on_save_polygon_keys(self) -> None:
        self.ctrl.save_polygon_credentials(
            str(dpg.get_value(self.polygon_key_input) or ""),
            str(dpg.get_value(self.polygon_secret_input) or ""),
        )

    def _on_export_polygon_folder(self) -> None:
        self.ctrl.export_selected_to_polygon(
            dest_root=str(dpg.get_value(self.polygon_out_dir_input) or ""),
            problem_name=str(dpg.get_value(self.polygon_problem_name_input) or ""),
            verify_package=bool(dpg.get_value(self.polygon_verify_chk)),
            full_package=bool(dpg.get_value(self.polygon_full_chk)),
        )

    def _selected_codeforces_access(self) -> str:
        if not bool(dpg.get_value(self.polygon_grant_cf_chk)):
            return ""
        return str(dpg.get_value(self.polygon_grant_cf_level) or "READ").strip().upper()

    def _on_push_polygon(self) -> None:
        self.ctrl.push_selected_to_polygon(
            dest_root=str(dpg.get_value(self.polygon_out_dir_input) or ""),
            api_key=str(dpg.get_value(self.polygon_key_input) or ""),
            api_secret=str(dpg.get_value(self.polygon_secret_input) or ""),
            problem_name=str(dpg.get_value(self.polygon_problem_name_input) or ""),
            problem_id=str(dpg.get_value(self.polygon_problem_id_input) or ""),
            verify_package=bool(dpg.get_value(self.polygon_verify_chk)),
            full_package=bool(dpg.get_value(self.polygon_full_chk)),
            wait_for_build=bool(dpg.get_value(self.polygon_wait_chk)),
            grant_codeforces=self._selected_codeforces_access(),
            dry_run=False,
        )

    def _on_dry_run_polygon(self) -> None:
        self.ctrl.push_selected_to_polygon(
            dest_root=str(dpg.get_value(self.polygon_out_dir_input) or ""),
            problem_name=str(dpg.get_value(self.polygon_problem_name_input) or ""),
            problem_id=str(dpg.get_value(self.polygon_problem_id_input) or ""),
            verify_package=bool(dpg.get_value(self.polygon_verify_chk)),
            full_package=bool(dpg.get_value(self.polygon_full_chk)),
            grant_codeforces=self._selected_codeforces_access(),
            dry_run=True,
        )

    def _open_polygon_folder(self) -> None:
        raw = str(dpg.get_value(self.polygon_out_dir_input) or "").strip()
        if self.ctrl.last_polygon_export_dir and self.ctrl.last_polygon_export_dir.is_dir():
            target = self.ctrl.last_polygon_export_dir
        elif raw:
            p = Path(raw).expanduser()
            target = p if p.is_absolute() else (self.ctrl.output_dir.parent / p)
        else:
            target = self.ctrl.output_dir.parent / "polygon_exports"
        target.mkdir(parents=True, exist_ok=True)
        open_path_in_os(target)

    def refresh(self, *, force: bool = False) -> None:
        self.refresh_progress()
        self._refresh_polygon_target_label()
        entries: list[ProblemDBEntry] = self.ctrl.problem_db.list_entries()
        entry_map = {e.id: e for e in entries}
        sig = (
            tuple((e.id, e.pc2_ready, e.problem_type, e.title) for e in entries),
            tuple(self.ctrl.db_selected_order),
        )
        if not force and sig == self._rendered_sig:
            return
        self._rendered_sig = sig

        has_entries = bool(entries)
        dpg.configure_item(self.db_empty_group, show=not has_entries)
        dpg.configure_item(self.db_table, show=has_entries)

        for r in self._db_rows:
            if dpg.does_item_exist(r):
                dpg.delete_item(r)
        self._db_rows.clear()

        for entry in entries:
            selected = entry.id in self.ctrl.db_selected_order
            ready_txt = "● Ready" if entry.pc2_ready else "! Incomplete"
            ready_col = PALETTE["success"] if entry.pc2_ready else PALETTE["warn"]
            with dpg.table_row(parent=self.db_table) as row_id:
                self._db_rows.append(row_id)
                dpg.add_checkbox(
                    default_value=selected,
                    user_data=entry.id,
                    callback=self._on_toggle_db_entry,
                )
                dpg.add_text(entry.title[:34], color=PALETTE["text"])
                dpg.add_text(entry.problem_type, color=PALETTE["muted"])
                dpg.add_text(ready_txt, color=ready_col)
                with dpg.group(horizontal=True):
                    entry_path = entry.entry_dir(self.ctrl.problem_db.db_dir)
                    opn = dpg.add_button(
                        label="Dir",
                        user_data=entry_path,
                        callback=self._on_open_db_dir,
                    )
                    dpg.bind_item_theme(opn, self.themes.secondary_btn)
                    rm = dpg.add_button(
                        label="Del",
                        user_data=entry.id,
                        callback=self._on_remove_db_entry,
                    )
                    dpg.bind_item_theme(rm, self.themes.danger_btn)

        for r in self._sel_rows:
            if dpg.does_item_exist(r):
                dpg.delete_item(r)
        self._sel_rows.clear()

        valid_order = [eid for eid in self.ctrl.db_selected_order if eid in entry_map]
        self.ctrl.db_selected_order = valid_order
        has_sel = bool(valid_order)
        dpg.configure_item(self.sel_empty_group, show=not has_sel)
        dpg.configure_item(self.sel_table, show=has_sel)

        for idx, eid in enumerate(valid_order):
            entry = entry_map[eid]
            letter = chr(ord("A") + idx) if idx < 26 else f"P{idx + 1}"
            with dpg.table_row(parent=self.sel_table) as row_id:
                self._sel_rows.append(row_id)
                dpg.add_text(letter, color=PALETTE["accent"])
                dpg.add_text(entry.title[:28], color=PALETTE["text"])
                dpg.add_text(entry.problem_type, color=PALETTE["muted"])
                with dpg.group(horizontal=True):
                    up_btn = dpg.add_button(
                        label="^",
                        user_data=eid,
                        callback=self._on_move_db_up,
                    )
                    dn_btn = dpg.add_button(
                        label="v",
                        user_data=eid,
                        callback=self._on_move_db_down,
                    )
                    rm_btn = dpg.add_button(
                        label="x",
                        user_data=eid,
                        callback=self._on_toggle_db_entry,
                    )
                    dpg.bind_item_theme(up_btn, self.themes.secondary_btn)
                    dpg.bind_item_theme(dn_btn, self.themes.secondary_btn)
                    dpg.bind_item_theme(rm_btn, self.themes.danger_btn)
