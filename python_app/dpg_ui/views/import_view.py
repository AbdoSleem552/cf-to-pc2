"""Stage 1: Source Intake, Options, Attachments, and Problem Queue."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import dearpygui.dearpygui as dpg

from ...app_state import StudioController, open_path_in_os
from ...config import REPO_ROOT
from ..theme import PALETTE, STATUS_RGBA, ThemeHandles


class ImportView:
    """First workflow stage: connect extension, detect CF contest/problem, choose scope."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._table_rows: list[int | str] = []
        self._rendered_sig: tuple[object, ...] = ()

        with dpg.group(parent=parent) as self.root:
            # Top Intake Card
            with dpg.child_window(
                height=176, border=True, no_scrollbar=True, no_scroll_with_mouse=True
            ) as intake_card:
                dpg.bind_item_theme(intake_card, themes.card_child)
                with dpg.group(horizontal=True):
                    h = dpg.add_text(
                        "1. Import Contest, Gym, Group, or Problem", color=PALETTE["text"]
                    )
                    if themes.heading_font is not None:
                        dpg.bind_item_font(h, themes.heading_font)
                    dpg.add_spacer(width=16)
                    dpg.add_text(
                        "Step 1: Load Chrome extension   ->   Step 2: Detect source   ->   Step 3: Open Workbench",
                        color=PALETTE["teal"],
                    )

                dpg.add_text(
                    "Load any Codeforces source via ID, URL, or your active Chrome tab, then inspect or run the pipeline.",
                    color=PALETTE["muted"],
                )

                with dpg.group(horizontal=True):
                    self.input_field = dpg.add_input_text(
                        width=470,
                        hint="1950, 104857, /group/.../contest/720395, or /contest/1950/problem/A",
                        on_enter=True,
                        callback=self._on_detect,
                    )
                    self.kind_combo = dpg.add_combo(
                        items=["Auto", "Contest", "Gym", "Group", "Problemset"],
                        default_value="Auto",
                        width=115,
                    )
                    self.detect_btn = dpg.add_button(
                        label="Detect Source",
                        callback=self._on_detect,
                    )
                    dpg.bind_item_theme(self.detect_btn, themes.primary_btn)
                    self.tab_btn = dpg.add_button(
                        label="Grab Active Tab",
                        callback=self.ctrl.grab_active_tab,
                    )
                    dpg.bind_item_theme(self.tab_btn, themes.secondary_btn)

                with dpg.group(horizontal=True):
                    dpg.add_text("Workspace Dir:", color=PALETTE["muted"])
                    self.output_dir_field = dpg.add_input_text(
                        width=320,
                        default_value=self.ctrl.serialize_output_dir(),
                        on_enter=True,
                        callback=self._apply_output_dir,
                    )
                    apply_dir_btn = dpg.add_button(
                        label="Set Dir",
                        callback=self._apply_output_dir,
                    )
                    dpg.bind_item_theme(apply_dir_btn, themes.secondary_btn)
                    open_dir_btn = dpg.add_button(
                        label="Open Folder",
                        callback=self._open_output_dir,
                    )
                    dpg.bind_item_theme(open_dir_btn, themes.secondary_btn)

                    dpg.add_spacer(width=14)
                    self.opt_html = dpg.add_checkbox(
                        label="HTML",
                        default_value=self.ctrl.config.save_html,
                        user_data="save_html",
                        callback=self._on_opt_changed,
                    )
                    self.opt_md = dpg.add_checkbox(
                        label="Markdown",
                        default_value=self.ctrl.config.save_markdown,
                        user_data="save_markdown",
                        callback=self._on_opt_changed,
                    )
                    self.opt_samples = dpg.add_checkbox(
                        label="Samples",
                        default_value=self.ctrl.config.save_samples,
                        user_data="save_samples",
                        callback=self._on_opt_changed,
                    )
                    self.opt_attach = dpg.add_checkbox(
                        label="Attachments",
                        default_value=self.ctrl.config.download_attachments,
                        user_data="download_attachments",
                        callback=self._on_opt_changed,
                    )
                    self.opt_img = dpg.add_checkbox(
                        label="Images",
                        default_value=self.ctrl.config.download_images,
                        user_data="download_images",
                        callback=self._on_opt_changed,
                    )
                    self.opt_cache = dpg.add_checkbox(
                        label="Step Cache",
                        default_value=self.ctrl.config.use_cache,
                        user_data="use_cache",
                        callback=self._on_opt_changed,
                    )

            # Summary + Primary CTA Bar
            with dpg.child_window(
                height=92, border=True, no_scrollbar=True, no_scroll_with_mouse=True
            ) as summary_card:
                dpg.bind_item_theme(summary_card, themes.card_child)
                with dpg.group(horizontal=True):
                    self.contest_title_text = dpg.add_text(
                        "No contest detected yet.", color=PALETTE["text"]
                    )
                    dpg.add_spacer(width=16)
                    self.contest_meta_text = dpg.add_text("", color=PALETTE["muted"])

                with dpg.group(horizontal=True):
                    sel_all_btn = dpg.add_button(
                        label="Select All",
                        callback=self._on_select_all,
                    )
                    dpg.bind_item_theme(sel_all_btn, themes.secondary_btn)
                    sel_none_btn = dpg.add_button(
                        label="Select None",
                        callback=self._on_select_none,
                    )
                    dpg.bind_item_theme(sel_none_btn, themes.secondary_btn)
                    dpg.add_spacer(width=14)

                    self.workbench_btn = dpg.add_button(
                        label="Open Workbench ->",
                        callback=self._open_first_selected,
                    )
                    dpg.bind_item_theme(self.workbench_btn, themes.primary_btn)

                    self.dump_btn = dpg.add_button(
                        label="Dump & Run Pipeline (Selected)",
                        callback=self.ctrl.dump_selected_contest,
                    )
                    dpg.bind_item_theme(self.dump_btn, themes.success_btn)

                    self.save_db_btn = dpg.add_button(
                        label="Save Selected to DB",
                        callback=self._on_save_selected_db,
                    )
                    dpg.bind_item_theme(self.save_db_btn, themes.secondary_btn)

                    self.stop_btn = dpg.add_button(
                        label="Stop",
                        callback=self.ctrl.stop_active_task,
                    )
                    dpg.bind_item_theme(self.stop_btn, themes.danger_btn)

            # Problem Queue Table
            with dpg.child_window(border=True) as queue_card:
                dpg.bind_item_theme(queue_card, themes.card_child)
                self.problems_table = dpg.add_table(
                    header_row=True,
                    resizable=True,
                    scrollY=True,
                    policy=dpg.mvTable_SizingStretchProp,
                    borders_innerH=True,
                    borders_outerH=True,
                    borders_innerV=True,
                    borders_outerV=True,
                )
                dpg.add_table_column(parent=self.problems_table, label="Use", init_width_or_weight=0.06)
                dpg.add_table_column(parent=self.problems_table, label="#", init_width_or_weight=0.06)
                dpg.add_table_column(parent=self.problems_table, label="Problem Name", init_width_or_weight=0.38)
                dpg.add_table_column(parent=self.problems_table, label="Samples", init_width_or_weight=0.09)
                dpg.add_table_column(parent=self.problems_table, label="Pipeline Status", init_width_or_weight=0.26)
                dpg.add_table_column(parent=self.problems_table, label="Action", init_width_or_weight=0.15)

    def _on_opt_changed(
        self, _sender: int | str, app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.set_dump_option(user_data, bool(app_data))

    def _on_select_all(self) -> None:
        self.ctrl.select_all_problems(True)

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
        raw = str(dpg.get_value(self.input_field) or "")
        kind = str(dpg.get_value(self.kind_combo) or "Auto")
        self.ctrl.detect_contest(raw, kind=kind)

    def _apply_output_dir(self) -> None:
        raw = str(dpg.get_value(self.output_dir_field) or "").strip() or "dumps"
        p = Path(raw)
        self.ctrl.output_dir = p if p.is_absolute() else (REPO_ROOT / p)
        self.ctrl.persist_config()
        self.ctrl.rebuild_flows()

    def _open_output_dir(self) -> None:
        self.ctrl.output_dir.mkdir(parents=True, exist_ok=True)
        open_path_in_os(self.ctrl.output_dir)

    def _open_first_selected(self) -> None:
        contest = self.ctrl.current_contest
        if not contest or not contest.problems:
            self.ctrl.set_stage("workbench")
            return
        idx = self.ctrl.active_problem_index
        if not idx or idx not in {p.index for p in contest.problems}:
            selected = [p.index for p in contest.problems if p.index in self.ctrl.selected_indices]
            idx = selected[0] if selected else contest.problems[0].index
        self.ctrl.open_problem_in_workbench(idx)

    def set_grabbed_url(self, url: str) -> None:
        dpg.set_value(self.input_field, url)
        dpg.set_value(self.kind_combo, "Auto")

    def sync_config(self) -> None:
        dpg.set_value(self.output_dir_field, self.ctrl.serialize_output_dir())
        dpg.set_value(self.opt_html, self.ctrl.config.save_html)
        dpg.set_value(self.opt_md, self.ctrl.config.save_markdown)
        dpg.set_value(self.opt_samples, self.ctrl.config.save_samples)
        dpg.set_value(self.opt_attach, self.ctrl.config.download_attachments)
        dpg.set_value(self.opt_img, self.ctrl.config.download_images)
        dpg.set_value(self.opt_cache, self.ctrl.config.use_cache)

    def refresh(self, *, force: bool = False) -> None:
        contest = self.ctrl.current_contest
        if contest is None:
            dpg.configure_item(
                self.contest_title_text, default_value="No contest detected yet."
            )
            dpg.configure_item(self.contest_meta_text, default_value="")
            if self._rendered_sig != ("empty",):
                for row in self._table_rows:
                    if dpg.does_item_exist(row):
                        dpg.delete_item(row)
                self._table_rows.clear()
                self._rendered_sig = ("empty",)
            return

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
        dpg.configure_item(
            self.contest_title_text,
            default_value=f"{contest.title} ({contest.kind} #{contest.contest_id})",
        )
        dpg.configure_item(
            self.contest_meta_text,
            default_value=(
                f"{len(self.ctrl.selected_indices)}/{len(contest.problems)} selected"
                f"  |  Attachments: {len(contest.attachments)}"
            ),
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
            status_lbl = flow.current_step_label if flow else "Idle"
            overall = flow.overall_status if flow else "pending"
            status_col = STATUS_RGBA.get(overall, PALETTE["muted"])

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
                dpg.add_text(f"[{overall.upper()}] {status_lbl}"[:36], color=status_col)
                btn = dpg.add_button(
                    label="Workbench ->",
                    user_data=prob.index,
                    callback=self._on_open_problem,
                )
                dpg.bind_item_theme(btn, self.themes.secondary_btn)
