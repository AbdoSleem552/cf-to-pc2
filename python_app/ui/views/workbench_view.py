"""Stage 2: 3-Pane Claude-Style Problem Workbench (Rail | Graph & Docs | Agent Chat)."""

from __future__ import annotations

import time
from typing import Any, Literal

import dearpygui.dearpygui as dpg

from ...cf import DetectedProblem, extract_standings_teams
from ...pipeline import (
    ProblemFlowState,
    is_step_valid_for_branch,
    resolve_active_branch,
)
from ...services import (
    build_fallback_pipeline_steps,
    build_gym_overview_flow,
    build_pipeline_steps,
    format_contest_overview_statement,
    format_contest_standings_info,
    format_problem_files_info,
    format_problem_samples,
    format_problem_scripts,
    format_problem_statement,
)
from ...studio import StudioController, open_path_in_os
from ..components import AgentChatPanel, WorkflowNodeGraph
from ..theme import PALETTE, ThemeHandles
from ..widgets import (
    STATUS_GLYPHS,
    ConfirmDialog,
    card,
    format_status_badge,
    heading_text,
    set_item_enabled,
    status_badge,
    toolbar_row,
)

WorkbenchSubtab = Literal["pipeline", "statement", "scripts"]

_WB_SUBTABS: tuple[tuple[WorkbenchSubtab, str], ...] = (
    ("pipeline", "Pipeline"),
    ("statement", "Statement"),
    ("scripts", "Scripts"),
)


class WorkbenchView:
    """Core problem workspace unifying workflow node graph, docs/scripts, and AI chat."""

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
        self._rail_btns: dict[str, int | str] = {}
        self.overview_btn: int | str | None = None
        self._step_rows: list[int | str] = []
        self._subtab_btns: dict[WorkbenchSubtab, int | str] = {}
        self._subtab_panels: dict[WorkbenchSubtab, int | str] = {}
        self.active_subtab: WorkbenchSubtab = "pipeline"
        self._chat_visible: bool = True
        self._chat_side: Literal["right", "left"] = "right"
        self._steps_expanded: bool = True
        self._graph_fullscreen: bool = False
        self._zoom_scale: float = 1.0
        self._last_tick_dot_phase: int = 0
        self._rail_sig: tuple[object, ...] = ()
        self._steps_sig: tuple[object, ...] = ()
        self._docs_sig: tuple[object, ...] = ()

        with (
            dpg.group(parent=parent) as self.root,
            dpg.group(horizontal=True) as self.workspace_row,
        ):
            # Left Rail: Problem Switcher & Global Problem Actions
            with card(themes, kind="card", width=235) as self.left_rail:
                heading_text("Problems", themes)
                self.rail_contest_lbl = dpg.add_text(
                    "No contest loaded", color=PALETTE["muted"]
                )
                dpg.add_separator()
                self.rail_list = dpg.add_child_window(height=-196, border=False)
                dpg.add_separator()

                self.run_btn = dpg.add_button(
                    label="Run Full Pipeline",
                    width=-1,
                    callback=self._run_full_graph,
                )
                dpg.bind_item_theme(self.run_btn, themes.primary_btn)
                self.stop_btn = dpg.add_button(
                    label="Stop Active Run",
                    width=-1,
                    enabled=False,
                    callback=self.ctrl.stop_active_task,
                )
                dpg.bind_item_theme(self.stop_btn, themes.danger_btn)
                self.save_btn = dpg.add_button(
                    label="Save to Problem DB",
                    width=-1,
                    callback=self._save_to_db,
                )
                dpg.bind_item_theme(self.save_btn, themes.secondary_btn)
                self.open_btn = dpg.add_button(
                    label="Open Problem Folder",
                    width=-1,
                    callback=self._open_active_folder,
                )
                dpg.bind_item_theme(self.open_btn, themes.secondary_btn)
                self.clr_cache_btn = dpg.add_button(
                    label="Clear Step Cache",
                    width=-1,
                    callback=self._on_clear_cache_clicked,
                )
                dpg.bind_item_theme(self.clr_cache_btn, themes.secondary_btn)

            # Center Workspace: Active Banner + Segmented Sub-Tabs
            self.center_pane = dpg.add_child_window(
                width=-395, border=False, no_scrollbar=True, no_scroll_with_mouse=True
            )
            dpg.bind_item_theme(self.center_pane, themes.transparent_child)
            with dpg.group(parent=self.center_pane):
                with (
                    card(themes, kind="card", height=60) as self.banner_card,
                    toolbar_row(),
                ):
                    with dpg.group(horizontal=True):
                        self.problem_title_txt = heading_text(
                            "Select a problem from 1 · Import or the left rail",
                            themes,
                        )
                        dpg.add_spacer(width=12)
                        self.branch_badge_txt = dpg.add_text(
                            "", color=PALETTE["teal"]
                        )
                    with dpg.group(horizontal=True):
                        self.dock_chat_btn = dpg.add_image_button(
                            themes.icons["dock_left"],
                            width=18,
                            height=18,
                            callback=self.toggle_chat_side,
                        )
                        dpg.bind_item_theme(self.dock_chat_btn, themes.icon_btn)
                        with dpg.tooltip(self.dock_chat_btn):
                            dpg.add_text("Move Agent Chat Left / Right")
                        self.toggle_chat_btn = dpg.add_image_button(
                            themes.icons["chevron_right"],
                            width=18,
                            height=18,
                            callback=self._toggle_chat,
                        )
                        dpg.bind_item_theme(self.toggle_chat_btn, themes.icon_btn)
                        with dpg.tooltip(self.toggle_chat_btn):
                            dpg.add_text("Show / Hide Agent Chat")

                # Segmented Sub-Tab Strip (left) + Inline Graph Toolbar Controls (right)
                with dpg.group() as self.subtab_strip, toolbar_row():
                    with dpg.group(horizontal=True):
                        for key, lbl in _WB_SUBTABS:
                            tbtn = dpg.add_button(
                                label=lbl,
                                user_data=key,
                                callback=self._on_subtab_clicked,
                            )
                            self._subtab_btns[key] = tbtn
                    self.subtab_controls_slot = dpg.add_group(horizontal=True)

                # Sub-panel 1: Workflow Pipeline & Steps Ledger
                with dpg.group() as pipe_panel:
                    self._subtab_panels["pipeline"] = pipe_panel

                    with (
                        card(
                            themes, kind="subcard", height=54, show=False
                        ) as self.fs_bar,
                        toolbar_row(),
                    ):
                        with dpg.group(horizontal=True):
                            exit_fs_btn = dpg.add_button(
                                label="<- Exit Full Screen (Esc)",
                                callback=self._exit_graph_fullscreen,
                            )
                            dpg.bind_item_theme(exit_fs_btn, themes.secondary_btn)
                            dpg.add_spacer(width=10)
                            self.fs_status_txt = dpg.add_text(
                                "Full Screen Pipeline Graph", color=PALETTE["text"]
                            )
                            dpg.add_spacer(width=14)
                            self.fs_run_all = dpg.add_button(
                                label="Run Full Pipeline",
                                callback=self._run_full_graph,
                            )
                            dpg.bind_item_theme(self.fs_run_all, themes.primary_btn)
                            self.fs_run_one = dpg.add_button(
                                label="Run Selected",
                                callback=self._run_selected_step,
                            )
                            dpg.bind_item_theme(self.fs_run_one, themes.secondary_btn)
                            self.fs_start_here = dpg.add_button(
                                label="Start From Selected ->",
                                callback=self._start_from_selected_step,
                            )
                            dpg.bind_item_theme(
                                self.fs_start_here, themes.primary_btn
                            )
                            self.fs_stop = dpg.add_button(
                                label="Stop",
                                enabled=False,
                                callback=self.ctrl.stop_active_task,
                            )
                            dpg.bind_item_theme(self.fs_stop, themes.danger_btn)
                        self.fs_controls_slot = dpg.add_group(horizontal=True)

                    self.progress_bar = dpg.add_progress_bar(
                        default_value=0.0, width=-1, height=20, overlay="Ready"
                    )

                    self.graph = WorkflowNodeGraph(
                        parent=pipe_panel,
                        themes=themes,
                        on_select_step=self._on_select_step,
                        on_toggle_fullscreen=self.toggle_graph_fullscreen,
                        on_run_step=self._run_step,
                        on_start_from_step=self._start_from_step,
                        on_stop_run=self.ctrl.stop_active_task,
                        on_open_overview_problem=self._on_open_overview_problem,
                        can_start_from_step=self._can_start_from_step,
                        is_busy=lambda: self.ctrl.busy,
                        controls_parent=self.subtab_controls_slot,
                        height=415,
                    )

                    # Collapsible Bottom Steps Ledger Drawer
                    with card(
                        themes, kind="card", scrollable=True
                    ) as self.ledger_card:
                        with toolbar_row():
                            self.steps_header_txt = dpg.add_text(
                                "Steps", color=PALETTE["text"]
                            )
                            self.steps_toggle_btn = dpg.add_image_button(
                                themes.icons["chevron_down"],
                                width=18,
                                height=18,
                                callback=self.toggle_steps_drawer,
                            )
                            dpg.bind_item_theme(self.steps_toggle_btn, themes.icon_btn)
                            with dpg.tooltip(self.steps_toggle_btn):
                                dpg.add_text("Collapse / Expand Steps List")
                        self.steps_table = dpg.add_table(
                            header_row=True,
                            resizable=True,
                            scrollY=True,
                            policy=dpg.mvTable_SizingStretchProp,
                            borders_innerH=True,
                            borders_outerH=True,
                        )
                        dpg.add_table_column(
                            parent=self.steps_table,
                            label="Step",
                            init_width_or_weight=0.28,
                        )
                        dpg.add_table_column(
                            parent=self.steps_table,
                            label="Status",
                            init_width_or_weight=0.16,
                        )
                        dpg.add_table_column(
                            parent=self.steps_table,
                            label="Detail",
                            init_width_or_weight=0.42,
                        )
                        dpg.add_table_column(
                            parent=self.steps_table,
                            label="Select",
                            init_width_or_weight=0.14,
                        )

                # Sub-panel 2: Statement & Samples
                with dpg.group(show=False) as stmt_panel:
                    self._subtab_panels["statement"] = stmt_panel
                    with card(themes, kind="card", height=340, scrollable=True):
                        dpg.add_text("Problem Statement", color=PALETTE["accent"])
                        self.stmt_input = dpg.add_input_text(
                            multiline=True,
                            readonly=True,
                            width=-1,
                            height=-1,
                        )
                    with card(themes, kind="card", scrollable=True):
                        dpg.add_text("Parsed Samples", color=PALETTE["teal"])
                        self.samples_input = dpg.add_input_text(
                            multiline=True,
                            readonly=True,
                            width=-1,
                            height=-1,
                        )
                        if themes.mono_font is not None:
                            dpg.bind_item_font(self.samples_input, themes.mono_font)

                # Sub-panel 3: Generated Scripts & Reports
                with dpg.group(show=False) as scr_panel:
                    self._subtab_panels["scripts"] = scr_panel
                    with card(themes, kind="card", height=340, scrollable=True):
                        dpg.add_text(
                            "Generated Python Scripts", color=PALETTE["accent"]
                        )
                        self.scripts_input = dpg.add_input_text(
                            multiline=True,
                            readonly=True,
                            width=-1,
                            height=-1,
                        )
                        if themes.mono_font is not None:
                            dpg.bind_item_font(self.scripts_input, themes.mono_font)
                    with card(themes, kind="card", scrollable=True):
                        dpg.add_text(
                            "Files, Manifests & PC^2 Verification Reports",
                            color=PALETTE["teal"],
                        )
                        self.files_input = dpg.add_input_text(
                            multiline=True,
                            readonly=True,
                            width=-1,
                            height=-1,
                        )
                        if themes.mono_font is not None:
                            dpg.bind_item_font(self.files_input, themes.mono_font)

            # Right Rail: Claude Streaming Agent Trace & Chat
            self.chat_container = dpg.add_child_window(
                width=385, border=False, no_scrollbar=True, no_scroll_with_mouse=True
            )
            dpg.bind_item_theme(self.chat_container, themes.transparent_child)
            self.chat_panel = AgentChatPanel(
                parent=self.chat_container,
                themes=themes,
                on_send=self._handle_send_chat,
                on_clear=self._handle_clear_chat,
                on_dock_toggle=self.toggle_chat_side,
                on_collapse=self._toggle_chat,
            )

        self.select_subtab("pipeline")
        self.refresh_busy_state()

    def _is_overview_mode(self) -> bool:
        return (
            self.ctrl.current_contest is not None
            and self.ctrl.workbench_scope == "overview"
        )

    def _current_flow_for_render(self) -> ProblemFlowState | None:
        contest = self.ctrl.current_contest
        if contest is None:
            return None
        if self._is_overview_mode():
            return build_gym_overview_flow(
                contest,
                self.ctrl.problem_flows,
                self.ctrl.standings_step,
                self.ctrl.virtual_json_step,
                self.ctrl.build_contest_step,
                standings_enabled=self.ctrl.config.enable_dump_standings,
            )
        pair = self._active_pair()
        return pair[1] if pair is not None else None

    def refresh_busy_state(self) -> None:
        """Enable Stop only while a background task is active; disable Run actions while busy."""
        busy = bool(self.ctrl.busy)
        in_overview = self._is_overview_mode()
        has_contest = self.ctrl.current_contest is not None
        has_prob = bool(self.ctrl.current_contest and self.ctrl.active_problem_index)
        can_run = (not busy) and (has_contest if in_overview else has_prob)
        set_item_enabled(self.run_btn, can_run)
        set_item_enabled(self.stop_btn, busy)
        set_item_enabled(self.save_btn, (not busy) and has_contest and (in_overview or has_prob))
        set_item_enabled(self.open_btn, has_contest and (in_overview or has_prob))
        set_item_enabled(self.clr_cache_btn, (not busy) and has_contest and (in_overview or has_prob))
        set_item_enabled(self.fs_run_all, can_run)
        set_item_enabled(self.fs_run_one, can_run)
        set_item_enabled(self.fs_start_here, can_run)
        set_item_enabled(self.fs_stop, busy)
        if in_overview:
            dpg.configure_item(self.run_btn, label="Run Gym Pipeline")
            dpg.configure_item(self.open_btn, label="Open Contest Folder")
            dpg.configure_item(self.fs_run_all, label="Run Gym Pipeline")
        else:
            dpg.configure_item(self.run_btn, label="Run Full Pipeline")
            dpg.configure_item(self.open_btn, label="Open Problem Folder")
            dpg.configure_item(self.fs_run_all, label="Run Full Pipeline")
        self.refresh_progress()

    def _on_clear_cache_clicked(self) -> None:
        if self._confirm is not None:
            self._confirm.ask(
                title="Clear Step Cache?",
                message="Clear cached step outputs for the active contest so steps re-run cleanly?",
                confirm_label="Clear Cache",
                on_confirm=self.ctrl.clear_problem_cache,
            )
        else:
            self.ctrl.clear_problem_cache()

    def select_subtab(self, tab: WorkbenchSubtab) -> None:
        if tab not in self._subtab_panels:
            return
        self.active_subtab = tab
        for k, panel in self._subtab_panels.items():
            dpg.configure_item(panel, show=(k == tab))
        dpg.configure_item(self.subtab_controls_slot, show=(tab == "pipeline"))
        for k, btn in self._subtab_btns.items():
            dpg.bind_item_theme(
                btn,
                self.themes.subtab_active if k == tab else self.themes.subtab_idle,
            )

    def _on_subtab_clicked(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if user_data in {"pipeline", "statement", "scripts"}:
            self.select_subtab(user_data)

    def _save_to_db(self) -> None:
        self.ctrl.save_contest_to_db(use_selected_only=self._is_overview_mode())

    def _on_open_overview(self) -> None:
        self.ctrl.open_gym_overview()

    def _on_open_overview_problem(self, index: str) -> None:
        if index:
            self.ctrl.open_problem_in_workbench(index)

    def _on_open_rail_problem(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.open_problem_in_workbench(user_data)

    def _on_ledger_select(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self._on_select_step(user_data)

    @property
    def is_graph_fullscreen(self) -> bool:
        return self._graph_fullscreen

    def toggle_graph_fullscreen(self) -> None:
        self.set_graph_fullscreen(not self._graph_fullscreen)

    def _exit_graph_fullscreen(self) -> None:
        self.set_graph_fullscreen(False)

    def _embedded_graph_height(self) -> int:
        if not self._steps_expanded:
            return -max(52, round(62 * self._zoom_scale))
        target = max(310, round(415 * self._zoom_scale))
        if dpg.is_viewport_ok():
            vh = int(dpg.get_viewport_client_height() or 0)
            if vh > 200:
                reserve = round(406 * self._zoom_scale)
                target = min(
                    target, max(round(220 * self._zoom_scale), vh - reserve)
                )
        return target

    def apply_zoom(self, scale: float, *, font_global_scale: float = 1.0) -> None:
        self._zoom_scale = scale
        icon_px = max(16, round(18 * scale))
        for btn in (self.dock_chat_btn, self.toggle_chat_btn, self.steps_toggle_btn):
            if dpg.does_item_exist(btn):
                dpg.configure_item(btn, width=icon_px, height=icon_px)
        dpg.configure_item(self.left_rail, width=max(190, round(235 * scale)))
        dpg.configure_item(self.rail_list, height=-max(155, round(196 * scale)))
        dpg.configure_item(self.banner_card, height=max(50, round(60 * scale)))
        dpg.configure_item(self.fs_bar, height=max(46, round(54 * scale)))
        dpg.configure_item(self.chat_container, width=max(310, round(385 * scale)))
        if not self._steps_expanded:
            dpg.configure_item(self.ledger_card, height=max(46, round(56 * scale)))
        if dpg.does_item_exist(self.progress_bar):
            dpg.configure_item(self.progress_bar, height=max(16, round(20 * scale)))
        if not self._graph_fullscreen:
            self.graph.set_height(self._embedded_graph_height())
        self._update_center_pane_width()
        self.graph.apply_zoom(scale, font_global_scale=font_global_scale)
        self.chat_panel.apply_zoom(scale)

    def set_graph_fullscreen(self, enabled: bool) -> None:
        self._graph_fullscreen = enabled
        if enabled:
            self.select_subtab("pipeline")
        dpg.configure_item(self.left_rail, show=not enabled)
        dpg.configure_item(self.banner_card, show=not enabled)
        dpg.configure_item(self.subtab_strip, show=not enabled)
        dpg.configure_item(self.ledger_card, show=not enabled)
        dpg.configure_item(self.fs_bar, show=enabled)
        dpg.move_item(
            self.graph.controls_group,
            parent=self.fs_controls_slot if enabled else self.subtab_controls_slot,
        )

        show_chat = (not enabled) and self._chat_visible
        dpg.configure_item(self.chat_container, show=show_chat)
        self._update_center_pane_width()
        self.graph.set_fullscreen_state(
            enabled,
            editor_height=-1 if enabled else self._embedded_graph_height(),
        )

    def _update_center_pane_width(self) -> None:
        if (
            self._graph_fullscreen
            or not self._chat_visible
            or self._chat_side == "left"
        ):
            dpg.configure_item(self.center_pane, width=-1)
        else:
            dpg.configure_item(
                self.center_pane, width=-max(320, round(395 * self._zoom_scale))
            )

    def _sync_chat_icons(self) -> None:
        self.chat_panel.set_dock_side(self._chat_side)
        dpg.configure_item(
            self.dock_chat_btn,
            texture_tag=self.themes.icons[
                "dock_right" if self._chat_side == "left" else "dock_left"
            ],
        )
        if self._chat_visible:
            chev = "chevron_left" if self._chat_side == "left" else "chevron_right"
        else:
            chev = "chevron_right" if self._chat_side == "left" else "chevron_left"
        dpg.configure_item(self.toggle_chat_btn, texture_tag=self.themes.icons[chev])

    def toggle_chat_side(self) -> None:
        new_side: Literal["right", "left"] = (
            "left" if self._chat_side == "right" else "right"
        )
        self.set_chat_side(new_side)

    def set_chat_side(self, side: Literal["right", "left"]) -> None:
        self._chat_side = side
        if side == "left":
            dpg.move_item(self.chat_container, before=self.center_pane)
        else:
            dpg.move_item(self.center_pane, before=self.chat_container)
        self._update_center_pane_width()
        self._sync_chat_icons()

    def toggle_steps_drawer(self) -> None:
        self.set_steps_drawer_expanded(not self._steps_expanded)

    def set_steps_drawer_expanded(self, expanded: bool) -> None:
        self._steps_expanded = expanded
        dpg.configure_item(self.steps_table, show=expanded)
        dpg.configure_item(
            self.ledger_card,
            height=0 if expanded else max(46, round(56 * self._zoom_scale)),
        )
        dpg.configure_item(
            self.steps_toggle_btn,
            texture_tag=self.themes.icons[
                "chevron_down" if expanded else "chevron_up"
            ],
        )
        if not self._graph_fullscreen:
            self.graph.set_height(self._embedded_graph_height())

    def _toggle_chat(self) -> None:
        self._chat_visible = not self._chat_visible
        show_chat = self._chat_visible and not self._graph_fullscreen
        dpg.configure_item(self.chat_container, show=show_chat)
        self._update_center_pane_width()
        self._sync_chat_icons()

    def _on_select_step(self, step_key: str) -> None:
        if self._is_overview_mode():
            self.ctrl.selected_overview_key = step_key
            ov_flow = self._current_flow_for_render()
            if ov_flow is not None:
                self.graph.render_flow(ov_flow, selected_key=step_key)
            self._refresh_step_inspector()
            return
        self.ctrl.selected_step_key = step_key
        pair = self._active_pair()
        if pair is not None:
            self.graph.render_flow(pair[1], selected_key=step_key)
        self._refresh_step_inspector()

    def _active_pair(self) -> tuple[DetectedProblem, ProblemFlowState] | None:
        contest = self.ctrl.current_contest
        idx = self.ctrl.active_problem_index
        if not contest or not idx:
            return None
        prob = next((p for p in contest.problems if p.index == idx), None)
        flow = self.ctrl.problem_flows.get(idx)
        if prob is None or flow is None:
            return None
        return prob, flow

    def _run_full_graph(self) -> None:
        if self.ctrl.busy:
            return
        if self._is_overview_mode():
            self.ctrl.dump_selected_contest()
            return
        if self.ctrl.active_problem_index:
            self.ctrl.run_problem_graph(self.ctrl.active_problem_index)

    def _can_start_from_step(self, step_key: str) -> bool:
        if self._is_overview_mode():
            return step_key in {
                "dump_standings",
                "virtual_json",
                "completed_problems",
                "build_contest",
            }
        pair = self._active_pair()
        if pair is None:
            return True
        _, flow = pair
        if flow.output_dir is not None and flow.output_dir.is_dir():
            branch = resolve_active_branch(flow.output_dir)
            cfg = self.ctrl.pipeline_run_config()
            steps = build_pipeline_steps(cfg) or build_fallback_pipeline_steps(
                cfg, flow.output_dir
            )
            valid, _ = is_step_valid_for_branch(step_key, branch, steps)
            return valid
        return True

    def _run_step(self, step_key: str) -> None:
        if self._is_overview_mode():
            self.ctrl.selected_overview_key = step_key
            if self.ctrl.busy or not step_key:
                return
            if step_key == "dump_standings":
                self.ctrl.dump_contest_standings(force=True, include_subs=False)
                return
            if step_key == "virtual_json":
                self.ctrl.dump_virtual_json_details(force=True)
                return
            if step_key == "completed_problems":
                self.ctrl.dump_selected_contest()
                return
            if step_key == "build_contest":
                self.ctrl.build_active_contest()
                return
            if step_key.startswith("prob:"):
                idx = step_key.split(":", 1)[1]
                self.ctrl.open_problem_in_workbench(idx)
            return
        self.ctrl.selected_step_key = step_key
        if not self.ctrl.busy and self.ctrl.active_problem_index and step_key:
            self.ctrl.run_single_step(self.ctrl.active_problem_index, step_key)

    def _start_from_step(self, step_key: str) -> None:
        if self._is_overview_mode():
            self.ctrl.selected_overview_key = step_key
            if self.ctrl.busy or not step_key:
                return
            if step_key in {"dump_standings", "completed_problems"}:
                self.ctrl.dump_selected_contest()
                return
            if step_key == "virtual_json":
                self.ctrl.dump_virtual_json_details(force=True)
                return
            if step_key == "build_contest":
                self.ctrl.build_active_contest()
                return
            if step_key.startswith("prob:"):
                idx = step_key.split(":", 1)[1]
                self.ctrl.run_problem_graph(idx)
            return
        self.ctrl.selected_step_key = step_key
        if not self.ctrl.busy and self.ctrl.active_problem_index and step_key:
            self.ctrl.run_problem_graph(
                self.ctrl.active_problem_index, force_from_key=step_key
            )

    def _run_selected_step(self) -> None:
        key = (
            self.ctrl.selected_overview_key
            if self._is_overview_mode()
            else self.ctrl.selected_step_key
        )
        self._run_step(key)

    def _start_from_selected_step(self) -> None:
        key = (
            self.ctrl.selected_overview_key
            if self._is_overview_mode()
            else self.ctrl.selected_step_key
        )
        self._start_from_step(key)

    def _open_active_folder(self) -> None:
        if self._is_overview_mode() and self.ctrl.current_contest is not None:
            cdir = self.ctrl.runtime.dumper.contest_output_dir(
                self.ctrl.current_contest, self.ctrl.output_dir
            )
            cdir.mkdir(parents=True, exist_ok=True)
            open_path_in_os(cdir)
            return
        pair = self._active_pair()
        if pair is None:
            return
        _, flow = pair
        if flow.output_dir is not None:
            flow.output_dir.mkdir(parents=True, exist_ok=True)
            open_path_in_os(flow.output_dir)

    def _handle_send_chat(self, message: str, ctx: set[str]) -> bool:
        if not self.ctrl.active_problem_index:
            self.ctrl.notify(
                "No Problem Selected",
                "Import a contest and select a problem first before chatting with AI.",
                level="warn",
            )
            return False
        return self.ctrl.send_chat_message(
            self.ctrl.active_problem_index, message, include_context=ctx
        )

    def _handle_clear_chat(self) -> None:
        if self.ctrl.active_problem_index:
            self.ctrl.clear_problem_chat(self.ctrl.active_problem_index)

    def _refresh_step_inspector(self) -> None:
        in_overview = self._is_overview_mode()
        key = (
            self.ctrl.selected_overview_key
            if in_overview
            else self.ctrl.selected_step_key
        )
        flow = self._current_flow_for_render()
        if flow is None:
            dpg.configure_item(self.steps_header_txt, default_value="Steps")
            return

        step = next((s for s in flow.steps if s.key == key), None)
        if step is None:
            dpg.configure_item(self.steps_header_txt, default_value="Steps")
            return

        badge_txt, col = format_status_badge(step.status, max_len=20)
        prefix = "Gym Overview" if in_overview else "Steps"
        dpg.configure_item(
            self.steps_header_txt,
            default_value=f"{prefix}  ·  Selected: {step.label}  ({badge_txt})",
        )
        scope_tag = "Gym" if in_overview else (self.ctrl.active_problem_index or "-")
        dpg.configure_item(
            self.fs_status_txt,
            default_value=f"{scope_tag}: {step.label} ({badge_txt})",
            color=col,
        )

    def refresh_progress(self) -> None:
        """Update the Workbench progress bar for live tasks or contest/problem progress."""
        if not dpg.does_item_exist(self.progress_bar):
            return
        if self.ctrl.busy:
            pct = max(0.0, min(1.0, float(self.ctrl.progress)))
            phase = int(time.monotonic() * 3) % 3 + 1
            self._last_tick_dot_phase = phase
            dots = "." * phase
            base_msg = (self.ctrl.busy_text or "Working").splitlines()[0].rstrip(".")
            overlay = f"{base_msg[:44]}{dots} {round(pct * 100)}%"
            dpg.configure_item(self.progress_bar, default_value=pct, overlay=overlay)
            return

        contest = self.ctrl.current_contest
        if contest is None:
            dpg.configure_item(self.progress_bar, default_value=0.0, overlay="Ready")
            return

        if self._is_overview_mode():
            tot_probs = len(contest.problems)
            done_probs = sum(
                1
                for p in contest.problems
                if (fl := self.ctrl.problem_flows.get(p.index)) is not None
                and fl.overall_status == "done"
            )
            st_done = self.ctrl.standings_step.status in {"done", "skipped"}
            vj_done = self.ctrl.virtual_json_step.status in {"done", "skipped"}
            bc_done = self.ctrl.build_contest_step.status == "done"
            prob_frac = (done_probs / tot_probs) if tot_probs > 0 else 1.0
            pct = (
                (0.20 if st_done else 0.0)
                + (0.20 if vj_done else 0.0)
                + 0.40 * prob_frac
                + (0.20 if bc_done else 0.0)
            )
            pct = max(0.0, min(1.0, pct))
            if bc_done and (tot_probs == 0 or done_probs == tot_probs):
                overlay = "Contest Build Complete 100%"
            else:
                overlay = (
                    f"Standings {'Done' if st_done else 'Pending'} · "
                    f"Virtual JSON {'Done' if vj_done else 'Pending'} · "
                    f"Problems {done_probs}/{tot_probs} · "
                    f"Build {'Done' if bc_done else 'Pending'} ({round(pct * 100)}%)"
                )
            dpg.configure_item(self.progress_bar, default_value=pct, overlay=overlay)
            return

        pair = self._active_pair()
        if pair is None:
            dpg.configure_item(self.progress_bar, default_value=0.0, overlay="Ready")
            return
        prob, flow = pair
        tot_s = max(1, len(flow.steps))
        done_s = sum(1 for s in flow.steps if s.status in {"done", "skipped"})
        pct = max(0.0, min(1.0, done_s / tot_s))
        overlay = (
            f"Problem {prob.index}: Complete 100%"
            if flow.overall_status == "done"
            else f"Problem {prob.index}: {done_s}/{len(flow.steps)} steps ({round(pct * 100)}%)"
        )
        dpg.configure_item(self.progress_bar, default_value=pct, overlay=overlay)

    def tick(self) -> None:
        """Animate Workbench progress bar overlay dots while a task is running."""
        if not self.ctrl.busy:
            return
        phase = int(time.monotonic() * 3) % 3 + 1
        if phase != self._last_tick_dot_phase:
            self.refresh_progress()

    def refresh(self, *, force: bool = False) -> None:
        self.graph.poll_node_selection()
        self.refresh_busy_state()

        contest = self.ctrl.current_contest
        if contest is None:
            dpg.configure_item(self.rail_contest_lbl, default_value="No contest loaded")
            if self._rail_sig != ("empty",):
                dpg.delete_item(self.rail_list, children_only=True)
                self._rail_btns.clear()
                self.overview_btn = None
                self._rail_sig = ("empty",)
            dpg.configure_item(
                self.problem_title_txt,
                default_value="Detect or import a contest in 1 · Import first.",
            )
            self.chat_panel.render_flow(None, force=True)
            return

        in_overview = self._is_overview_mode()
        rail_statuses: list[tuple[str, str, str]] = []
        for p in contest.problems:
            fl_r = self.ctrl.problem_flows.get(p.index)
            rail_statuses.append(
                (
                    p.index,
                    fl_r.overall_status if fl_r is not None else "pending",
                    fl_r.current_step_label if fl_r is not None else "",
                )
            )
        rail_sig = (
            contest.contest_id,
            self.ctrl.workbench_scope,
            self.ctrl.active_problem_index,
            self.ctrl.standings_step.status,
            self.ctrl.standings_step.detail,
            tuple(rail_statuses),
        )
        dpg.configure_item(
            self.rail_contest_lbl,
            default_value=f"{contest.kind} #{contest.contest_id}",
        )
        if force or rail_sig != self._rail_sig:
            self._rail_sig = rail_sig
            dpg.delete_item(self.rail_list, children_only=True)
            self._rail_btns.clear()

            ov_glyph = STATUS_GLYPHS.get(self.ctrl.standings_step.status.lower(), "○")
            self.overview_btn = dpg.add_button(
                parent=self.rail_list,
                label=f"{ov_glyph}  Gym Overview",
                width=-1,
                callback=self._on_open_overview,
            )
            dpg.bind_item_theme(
                self.overview_btn,
                self.themes.nav_active if in_overview else self.themes.secondary_btn,
            )
            st_badge, st_col = format_status_badge(
                self.ctrl.standings_step.status, self.ctrl.standings_step.detail
            )
            with dpg.tooltip(self.overview_btn):
                dpg.add_text(
                    contest.title or f"{contest.kind.title()} #{contest.contest_id}",
                    color=PALETTE["text"],
                )
                dpg.add_text(f"Standings: {st_badge}", color=st_col)
            dpg.add_separator(parent=self.rail_list)

            for prob in contest.problems:
                flow_opt = self.ctrl.problem_flows.get(prob.index)
                overall = flow_opt.overall_status if flow_opt else "pending"
                step_lbl = flow_opt.current_step_label if flow_opt else ""
                glyph = STATUS_GLYPHS.get(overall.lower(), "○")
                short_name = (
                    prob.name if len(prob.name) <= 20 else f"{prob.name[:19]}…"
                )
                btn = dpg.add_button(
                    parent=self.rail_list,
                    label=f"{glyph}  {prob.index} · {short_name}",
                    width=-1,
                    user_data=prob.index,
                    callback=self._on_open_rail_problem,
                )
                theme = (
                    self.themes.nav_active
                    if (not in_overview and prob.index == self.ctrl.active_problem_index)
                    else self.themes.secondary_btn
                )
                dpg.bind_item_theme(btn, theme)
                badge_txt, badge_col = format_status_badge(overall, step_lbl)
                with dpg.tooltip(btn):
                    dpg.add_text(
                        f"{prob.index}. {prob.name}", color=PALETTE["text"]
                    )
                    dpg.add_text(badge_txt, color=badge_col)
                    if prob.url:
                        dpg.add_text(prob.url, color=PALETTE["muted"])
                self._rail_btns[prob.index] = btn

        if in_overview:
            ov_flow = self._current_flow_for_render()
            if ov_flow is None:
                return
            done_cnt = sum(
                1
                for fl in self.ctrl.problem_flows.values()
                if fl.overall_status == "done"
            )
            dpg.configure_item(
                self.problem_title_txt,
                default_value=f"Gym Overview  ·  {contest.title or f'{contest.kind.title()} #{contest.contest_id}'}",
            )
            st_lbl = self.ctrl.standings_step.detail or self.ctrl.standings_step.status
            dpg.configure_item(
                self.branch_badge_txt,
                default_value=f"Standings: {st_lbl}  |  Problems: {done_cnt}/{len(contest.problems)} Done",
            )
            if force and not self._graph_fullscreen:
                self.graph.set_height(self._embedded_graph_height())
            self.graph.render_flow(
                ov_flow, selected_key=self.ctrl.selected_overview_key
            )
            self._refresh_step_inspector()

            ov_steps_sig = (
                "overview",
                contest.contest_id,
                tuple((s.key, s.status, s.detail) for s in ov_flow.steps),
                self.ctrl.selected_overview_key,
            )
            if force or ov_steps_sig != self._steps_sig:
                self._steps_sig = ov_steps_sig
                for r in self._step_rows:
                    if dpg.does_item_exist(r):
                        dpg.delete_item(r)
                self._step_rows.clear()

                # Compact Contest Overview ledger:
                # Contest Source, Dump Standings, Virtual JSON, Completed Problems, Build Contest, Completed, then 1 summary row per problem
                ledger_entries: list[tuple[str, str, str, str, str, str]] = []
                for step in ov_flow.steps:
                    act_kind = (
                        "dump_standings"
                        if step.key == "dump_standings"
                        else "virtual_json"
                        if step.key == "virtual_json"
                        else "run_problems"
                        if step.key == "completed_problems"
                        else "build_contest"
                        if step.key == "build_contest"
                        else "inspect"
                    )
                    ledger_entries.append(
                        (step.key, step.label, step.status, step.detail, act_kind, "")
                    )
                for prob in contest.problems:
                    pfl = self.ctrl.problem_flows.get(prob.index)
                    p_status = pfl.overall_status if pfl is not None else "pending"
                    done_s = sum(1 for s in pfl.steps if s.status == "done") if pfl else 0
                    tot_s = len(pfl.steps) if pfl else 0
                    ledger_entries.append(
                        (
                            f"prob:{prob.index}",
                            f"{prob.index}. {prob.name}",
                            p_status,
                            f"{done_s}/{tot_s} steps complete",
                            "open_prob",
                            prob.index,
                        )
                    )

                for step_k, lbl, st_val, det_val, act_kind, prob_idx in ledger_entries:
                    with dpg.table_row(parent=self.steps_table) as row_id:
                        self._step_rows.append(row_id)
                        dpg.add_text(lbl, color=PALETTE["text"])
                        status_badge(st_val, max_len=18)
                        dpg.add_text((det_val or "")[:48], color=PALETTE["muted"])
                        if act_kind == "open_prob":
                            act_btn = dpg.add_button(
                                label="Open ->",
                                user_data=prob_idx,
                                callback=self._on_open_rail_problem,
                            )
                            dpg.bind_item_theme(act_btn, self.themes.primary_btn)
                        elif act_kind == "run_problems":
                            is_sel_st = step_k == self.ctrl.selected_overview_key
                            act_btn = dpg.add_button(
                                label="Run All" if is_sel_st else "Inspect",
                                user_data=step_k,
                                callback=(
                                    (lambda: self.ctrl.dump_selected_contest())
                                    if is_sel_st
                                    else self._on_ledger_select
                                ),
                            )
                            dpg.bind_item_theme(
                                act_btn,
                                self.themes.primary_btn if is_sel_st else self.themes.secondary_btn,
                            )
                        elif act_kind == "dump_standings":
                            is_sel_st = step_k == self.ctrl.selected_overview_key
                            act_btn = dpg.add_button(
                                label="Dump Now" if is_sel_st else "Inspect",
                                user_data=step_k,
                                callback=(
                                    (lambda: self.ctrl.dump_contest_standings(force=True, include_subs=False))
                                    if is_sel_st
                                    else self._on_ledger_select
                                ),
                            )
                            dpg.bind_item_theme(
                                act_btn,
                                self.themes.primary_btn if is_sel_st else self.themes.secondary_btn,
                            )
                        elif act_kind == "virtual_json":
                            is_sel_st = step_k == self.ctrl.selected_overview_key
                            act_btn = dpg.add_button(
                                label="Dump Wrong" if is_sel_st else "Inspect",
                                user_data=step_k,
                                callback=(
                                    (lambda: self.ctrl.dump_virtual_json_details(force=True))
                                    if is_sel_st
                                    else self._on_ledger_select
                                ),
                            )
                            dpg.bind_item_theme(
                                act_btn,
                                self.themes.primary_btn if is_sel_st else self.themes.secondary_btn,
                            )
                        elif act_kind == "build_contest":
                            is_sel_st = step_k == self.ctrl.selected_overview_key
                            act_btn = dpg.add_button(
                                label="Build Now" if is_sel_st else "Inspect",
                                user_data=step_k,
                                callback=(
                                    (lambda: self.ctrl.build_active_contest())
                                    if is_sel_st
                                    else self._on_ledger_select
                                ),
                            )
                            dpg.bind_item_theme(
                                act_btn,
                                self.themes.primary_btn if is_sel_st else self.themes.secondary_btn,
                            )
                        else:
                            is_sel_st = step_k == self.ctrl.selected_overview_key
                            act_btn = dpg.add_button(
                                label="Selected" if is_sel_st else "Inspect",
                                user_data=step_k,
                                callback=self._on_ledger_select,
                            )
                            dpg.bind_item_theme(
                                act_btn,
                                self.themes.nav_active if is_sel_st else self.themes.secondary_btn,
                            )

            st_teams = len(extract_standings_teams(self.ctrl.standings_payload))
            ov_docs_sig = (
                "overview",
                contest.contest_id,
                self.ctrl.standings_step.status,
                self.ctrl.virtual_json_step.status,
                self.ctrl.build_contest_step.status,
                st_teams,
                len(contest.problems),
            )
            if force or ov_docs_sig != self._docs_sig:
                self._docs_sig = ov_docs_sig
                cdir = self.ctrl.runtime.dumper.contest_output_dir(
                    contest, self.ctrl.output_dir
                )
                dpg.set_value(
                    self.stmt_input, format_contest_overview_statement(contest)
                )
                st_info = format_contest_standings_info(
                    contest, self.ctrl.standings_payload, cdir
                )
                dpg.set_value(self.samples_input, st_info)
                dpg.set_value(
                    self.scripts_input,
                    "Select a problem in the left rail (or click Open -> below) to inspect its Python generator, validator, and scripts.",
                )
                dpg.set_value(self.files_input, st_info)

            active_pair = self._active_pair()
            self.chat_panel.render_flow(
                active_pair[1] if active_pair is not None else None, force=force
            )
            return

        pair = self._active_pair()
        if pair is None:
            return
        prob, flow = pair

        branch = (
            resolve_active_branch(flow.output_dir)
            if flow.output_dir is not None and flow.output_dir.is_dir()
            else "standard"
        )
        dpg.configure_item(
            self.problem_title_txt,
            default_value=f"{prob.index}. {prob.name}",
        )
        dpg.configure_item(
            self.branch_badge_txt,
            default_value=f"Branch: {branch}  |  Cycles: {flow.cycle_count}",
        )

        if force and not self._graph_fullscreen:
            self.graph.set_height(self._embedded_graph_height())
        self.graph.render_flow(flow, selected_key=self.ctrl.selected_step_key)
        self._refresh_step_inspector()

        steps_sig = (
            prob.index,
            tuple((s.key, s.status, s.detail) for s in flow.steps),
            self.ctrl.selected_step_key,
        )
        if force or steps_sig != self._steps_sig:
            self._steps_sig = steps_sig
            for r in self._step_rows:
                if dpg.does_item_exist(r):
                    dpg.delete_item(r)
            self._step_rows.clear()
            for step in flow.steps:
                with dpg.table_row(parent=self.steps_table) as row_id:
                    self._step_rows.append(row_id)
                    dpg.add_text(step.label, color=PALETTE["text"])
                    status_badge(step.status, max_len=18)
                    detail_txt = (
                        ""
                        if (step.detail or "").strip().lower().startswith("cached")
                        else (step.detail or "")[:48]
                    )
                    dpg.add_text(detail_txt, color=PALETTE["muted"])
                    sel_btn = dpg.add_button(
                        label="Selected"
                        if step.key == self.ctrl.selected_step_key
                        else "Inspect",
                        user_data=step.key,
                        callback=self._on_ledger_select,
                    )
                    dpg.bind_item_theme(
                        sel_btn,
                        self.themes.nav_active
                        if step.key == self.ctrl.selected_step_key
                        else self.themes.secondary_btn,
                    )

        docs_sig = (
            prob.index,
            flow.overall_status,
            tuple(flow.saved_files),
            str(flow.output_dir or ""),
        )
        if force or docs_sig != self._docs_sig:
            self._docs_sig = docs_sig
            dpg.set_value(self.stmt_input, format_problem_statement(prob))
            dpg.set_value(self.samples_input, format_problem_samples(prob))
            dpg.set_value(self.scripts_input, format_problem_scripts(flow.output_dir))
            dpg.set_value(self.files_input, format_problem_files_info(prob, flow))

        self.chat_panel.render_flow(flow, force=force)
