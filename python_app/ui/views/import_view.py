"""Stage 1: Source Intake and Problem Queue."""

from __future__ import annotations

from typing import Any

import dearpygui.dearpygui as dpg

from ...app_state import StudioController
from ..theme import PALETTE, STATUS_RGBA, ThemeHandles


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

        with dpg.group(parent=parent) as self.root:
            # Top Intake Card (compact, single-line auto-detected URL/ID bar)
            with dpg.child_window(
                height=104, border=True, no_scrollbar=True, no_scroll_with_mouse=True
            ) as self.intake_card:
                dpg.bind_item_theme(self.intake_card, themes.card_child)
                with dpg.group(horizontal=True):
                    h = dpg.add_text("1. Import Codeforces Source", color=PALETTE["text"])
                    if themes.heading_font is not None:
                        dpg.bind_item_font(h, themes.heading_font)
                    dpg.add_spacer(width=14)
                    dpg.add_text(
                        "Enter a contest, gym, group, or problem URL / ID (detected automatically).",
                        color=PALETTE["muted"],
                    )

                with dpg.table(
                    header_row=False,
                    policy=dpg.mvTable_SizingStretchProp,
                    borders_innerH=False,
                    borders_outerH=False,
                    borders_innerV=False,
                    borders_outerV=False,
                ):
                    dpg.add_table_column(init_width_or_weight=1.0)
                    dpg.add_table_column(width_fixed=True)
                    with dpg.table_row():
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

            # Spacious Problem Queue Card (header + contextual actions appear only when relevant)
            with dpg.child_window(border=True) as self.queue_card:
                dpg.bind_item_theme(self.queue_card, themes.card_child)

                # Borderless inline contest header (visible once a contest is detected)
                with dpg.group(show=False) as self.contest_hdr_group:
                    with dpg.table(
                        header_row=False,
                        policy=dpg.mvTable_SizingStretchProp,
                        borders_innerH=False,
                        borders_outerH=False,
                        borders_innerV=False,
                        borders_outerV=False,
                    ):
                        dpg.add_table_column(init_width_or_weight=1.0)
                        dpg.add_table_column(width_fixed=True)
                        with dpg.table_row():
                            with dpg.group(horizontal=True):
                                self.contest_title_text = dpg.add_text(
                                    "", color=PALETTE["text"]
                                )
                                if themes.heading_font is not None:
                                    dpg.bind_item_font(
                                        self.contest_title_text, themes.heading_font
                                    )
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

                # Calm empty state when no contest is loaded
                with dpg.group() as self.empty_state_group:
                    dpg.add_spacer(height=16)
                    empty_h = dpg.add_text(
                        "No contest detected yet.", color=PALETTE["text"]
                    )
                    if themes.heading_font is not None:
                        dpg.bind_item_font(empty_h, themes.heading_font)
                    dpg.add_text(
                        "Paste a Codeforces contest, gym, group, or problem link above and click Detect Source.\n"
                        "Workspace folder and dump output options are configured in 5. Settings.",
                        color=PALETTE["muted"],
                    )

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
                    parent=self.problems_table, label="Samples", init_width_or_weight=0.09
                )
                dpg.add_table_column(
                    parent=self.problems_table,
                    label="Pipeline Status",
                    init_width_or_weight=0.26,
                )
                dpg.add_table_column(
                    parent=self.problems_table, label="Action", init_width_or_weight=0.15
                )

                # Contextual Bottom Bar (only shown after problems are selected or while busy)
                with dpg.group(show=False) as self.actions_bar:
                    dpg.add_separator()
                    with dpg.table(
                        header_row=False,
                        policy=dpg.mvTable_SizingStretchProp,
                        borders_innerH=False,
                        borders_outerH=False,
                        borders_innerV=False,
                        borders_outerV=False,
                    ):
                        dpg.add_table_column(init_width_or_weight=1.0)
                        dpg.add_table_column(width_fixed=True)
                        with dpg.table_row():
                            with dpg.group(horizontal=True):
                                self.selected_count_text = dpg.add_text(
                                    "", color=PALETTE["accent"]
                                )
                                dpg.add_spacer(width=8)
                                self.sel_none_btn = dpg.add_button(
                                    label="Clear",
                                    callback=self._on_select_none,
                                )
                                dpg.bind_item_theme(
                                    self.sel_none_btn, themes.subtle_btn
                                )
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

    def _actions_bar_offset(self) -> int:
        return max(46, round(54 * self._zoom))

    def apply_zoom(self, scale: float) -> None:
        self._zoom = scale
        dpg.configure_item(self.intake_card, height=max(88, round(104 * scale)))
        if self.ctrl.current_contest is not None:
            show_actions = bool(self.ctrl.selected_indices) or self.ctrl.busy
            dpg.configure_item(
                self.problems_table,
                height=-self._actions_bar_offset() if show_actions else -1,
            )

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
        raw = str(dpg.get_value(self.input_field) or "")
        self.ctrl.detect_contest(raw, kind="Auto")

    def _open_first_selected(self) -> None:
        contest = self.ctrl.current_contest
        if not contest or not contest.problems:
            self.ctrl.set_stage("workbench")
            return
        idx = self.ctrl.active_problem_index
        if not idx or idx not in {p.index for p in contest.problems}:
            selected = [
                p.index for p in contest.problems if p.index in self.ctrl.selected_indices
            ]
            idx = selected[0] if selected else contest.problems[0].index
        self.ctrl.open_problem_in_workbench(idx)

    def set_grabbed_url(self, url: str) -> None:
        dpg.set_value(self.input_field, url)

    def refresh_busy_state(self) -> None:
        """Keep the contextual action bar & Stop button synced when background tasks start/finish."""
        contest = self.ctrl.current_contest
        if contest is None:
            dpg.configure_item(self.actions_bar, show=False)
            return
        sel_count = len(self.ctrl.selected_indices)
        show_actions = sel_count > 0 or self.ctrl.busy
        dpg.configure_item(self.actions_bar, show=show_actions)
        dpg.configure_item(
            self.problems_table,
            height=-self._actions_bar_offset() if show_actions else -1,
        )
        dpg.configure_item(self.stop_btn, show=self.ctrl.busy)
        if not sel_count and self.ctrl.busy:
            dpg.configure_item(self.selected_count_text, default_value="Running task...")

    def refresh(self, *, force: bool = False) -> None:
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
