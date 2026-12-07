"""Stage 2: 3-Pane Claude-Style Problem Workbench (Rail | Graph & Docs | Agent Chat)."""

from __future__ import annotations

from typing import Any, Literal

import dearpygui.dearpygui as dpg

from ...app_state import StudioController, open_path_in_os
from ...cf_parser import DetectedProblem
from ...dumper import ProblemFlowState, resolve_active_branch
from ...pipeline import is_step_valid_for_branch
from ...services import (
    build_fallback_pipeline_steps,
    build_pipeline_steps,
    format_problem_files_info,
    format_problem_samples,
    format_problem_scripts,
    format_problem_statement,
)
from ..components import AgentChatPanel, WorkflowNodeGraph
from ..theme import PALETTE, STATUS_RGBA, ThemeHandles

WorkbenchSubtab = Literal["pipeline", "statement", "scripts"]

_WB_SUBTABS: tuple[tuple[WorkbenchSubtab, str], ...] = (
    ("pipeline", "Pipeline & Steps"),
    ("statement", "Statement & Samples"),
    ("scripts", "Scripts & PC^2 Reports"),
)


class WorkbenchView:
    """Core problem workspace unifying workflow node graph, docs/scripts, and AI chat."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._rail_btns: dict[str, int | str] = {}
        self._step_rows: list[int | str] = []
        self._subtab_btns: dict[WorkbenchSubtab, int | str] = {}
        self._subtab_panels: dict[WorkbenchSubtab, int | str] = {}
        self.active_subtab: WorkbenchSubtab = "pipeline"
        self._chat_visible: bool = True
        self._rail_sig: tuple[object, ...] = ()
        self._steps_sig: tuple[object, ...] = ()
        self._docs_sig: tuple[object, ...] = ()

        with dpg.group(parent=parent) as self.root, dpg.group(horizontal=True):
            # Left Rail: Problem Switcher & Global Problem Actions
            with dpg.child_window(
                width=225, border=True, no_scrollbar=True, no_scroll_with_mouse=True
            ) as rail:
                dpg.bind_item_theme(rail, themes.card_child)
                rh = dpg.add_text("Problems", color=PALETTE["text"])
                if themes.heading_font is not None:
                    dpg.bind_item_font(rh, themes.heading_font)
                self.rail_contest_lbl = dpg.add_text("No contest loaded", color=PALETTE["muted"])
                dpg.add_separator()
                self.rail_list = dpg.add_child_window(height=-196, border=False)
                dpg.add_separator()

                run_btn = dpg.add_button(
                    label="Run Full Pipeline",
                    width=-1,
                    callback=self._run_full_graph,
                )
                dpg.bind_item_theme(run_btn, themes.primary_btn)
                stop_btn = dpg.add_button(
                    label="Stop Active Run",
                    width=-1,
                    callback=self.ctrl.stop_active_task,
                )
                dpg.bind_item_theme(stop_btn, themes.danger_btn)
                save_btn = dpg.add_button(
                    label="Save to Problem DB",
                    width=-1,
                    callback=self._save_to_db,
                )
                dpg.bind_item_theme(save_btn, themes.secondary_btn)
                open_btn = dpg.add_button(
                    label="Open Problem Folder",
                    width=-1,
                    callback=self._open_active_folder,
                )
                dpg.bind_item_theme(open_btn, themes.secondary_btn)
                clr_cache_btn = dpg.add_button(
                    label="Clear Step Cache",
                    width=-1,
                    callback=self.ctrl.clear_problem_cache,
                )
                dpg.bind_item_theme(clr_cache_btn, themes.secondary_btn)

            # Center Workspace: Active Banner + Segmented Sub-Tabs
            self.center_pane = dpg.add_child_window(
                width=-395, border=False, no_scrollbar=True, no_scroll_with_mouse=True
            )
            dpg.bind_item_theme(self.center_pane, themes.transparent_child)
            with dpg.group(parent=self.center_pane):
                with dpg.child_window(
                    height=60, border=True, no_scrollbar=True, no_scroll_with_mouse=True
                ) as banner:
                    dpg.bind_item_theme(banner, themes.card_child)
                    with dpg.group(horizontal=True):
                        self.problem_title_txt = dpg.add_text(
                            "Select a problem from 1. Import or the left rail",
                            color=PALETTE["text"],
                        )
                        if themes.heading_font is not None:
                            dpg.bind_item_font(self.problem_title_txt, themes.heading_font)
                        dpg.add_spacer(width=12)
                        self.branch_badge_txt = dpg.add_text("Branch: -", color=PALETTE["teal"])
                        dpg.add_spacer(width=12)
                        self.toggle_chat_btn = dpg.add_button(
                            label="Hide AI Chat",
                            callback=self._toggle_chat,
                        )
                        dpg.bind_item_theme(self.toggle_chat_btn, themes.secondary_btn)

                # Segmented Sub-Tab Strip
                with dpg.group(horizontal=True):
                    for key, lbl in _WB_SUBTABS:
                        tbtn = dpg.add_button(
                            label=lbl,
                            user_data=key,
                            callback=self._on_subtab_clicked,
                        )
                        self._subtab_btns[key] = tbtn

                # Sub-panel 1: Workflow Pipeline & Step Inspector
                with dpg.group() as pipe_panel:
                    self._subtab_panels["pipeline"] = pipe_panel
                    self.graph = WorkflowNodeGraph(
                        parent=pipe_panel,
                        themes=themes,
                        on_select_step=self._on_select_step,
                        height=295,
                    )

                    # Selected Step Inspector + AI Hints
                    with dpg.child_window(
                        height=178,
                        border=True,
                        no_scrollbar=True,
                        no_scroll_with_mouse=True,
                    ) as step_card:
                        dpg.bind_item_theme(step_card, themes.card_child)
                        with dpg.group(horizontal=True):
                            self.sel_step_title = dpg.add_text(
                                "Selected Step: Detect Type (AI)", color=PALETTE["accent"]
                            )
                            dpg.add_spacer(width=12)
                            self.sel_step_status = dpg.add_text("pending", color=PALETTE["muted"])

                        self.sel_step_detail = dpg.add_text("", color=PALETTE["text"])
                        with dpg.group(horizontal=True):
                            self.run_step_btn = dpg.add_button(
                                label="Run Selected Step Only",
                                callback=self._run_selected_step,
                            )
                            dpg.bind_item_theme(self.run_step_btn, themes.secondary_btn)
                            self.start_from_btn = dpg.add_button(
                                label="Start Pipeline From Here ->",
                                callback=self._start_from_selected_step,
                            )
                            dpg.bind_item_theme(self.start_from_btn, themes.primary_btn)
                            stop_inline = dpg.add_button(
                                label="Stop",
                                callback=self.ctrl.stop_active_task,
                            )
                            dpg.bind_item_theme(stop_inline, themes.danger_btn)

                        self.hints_field = dpg.add_input_text(
                            multiline=True,
                            height=54,
                            width=-1,
                            hint="Optional AI hints or wrong-solution failure notes (used by Generate Tests / Update Generator)...",
                            callback=self._on_hints_changed,
                        )

                    # Steps Ledger Table
                    with dpg.child_window(border=True) as ledger:
                        dpg.bind_item_theme(ledger, themes.card_child)
                        self.steps_table = dpg.add_table(
                            header_row=True,
                            resizable=True,
                            scrollY=True,
                            policy=dpg.mvTable_SizingStretchProp,
                            borders_innerH=True,
                            borders_outerH=True,
                        )
                        dpg.add_table_column(parent=self.steps_table, label="Step", init_width_or_weight=0.28)
                        dpg.add_table_column(parent=self.steps_table, label="Status", init_width_or_weight=0.14)
                        dpg.add_table_column(parent=self.steps_table, label="Detail", init_width_or_weight=0.44)
                        dpg.add_table_column(parent=self.steps_table, label="Select", init_width_or_weight=0.14)

                # Sub-panel 2: Statement & Samples
                with dpg.group(show=False) as stmt_panel:
                    self._subtab_panels["statement"] = stmt_panel
                    with dpg.child_window(height=340, border=True) as stmt_card:
                        dpg.bind_item_theme(stmt_card, themes.card_child)
                        dpg.add_text("Problem Statement", color=PALETTE["accent"])
                        self.stmt_input = dpg.add_input_text(
                            multiline=True,
                            readonly=True,
                            width=-1,
                            height=-1,
                        )
                    with dpg.child_window(border=True) as samp_card:
                        dpg.bind_item_theme(samp_card, themes.card_child)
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
                    with dpg.child_window(height=340, border=True) as scr_card:
                        dpg.bind_item_theme(scr_card, themes.card_child)
                        dpg.add_text("Generated Python Scripts", color=PALETTE["accent"])
                        self.scripts_input = dpg.add_input_text(
                            multiline=True,
                            readonly=True,
                            width=-1,
                            height=-1,
                        )
                        if themes.mono_font is not None:
                            dpg.bind_item_font(self.scripts_input, themes.mono_font)
                    with dpg.child_window(border=True) as info_card:
                        dpg.bind_item_theme(info_card, themes.card_child)
                        dpg.add_text("Files, Manifests & PC^2 Verification Reports", color=PALETTE["teal"])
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
            )

        self.select_subtab("pipeline")

    def select_subtab(self, tab: WorkbenchSubtab) -> None:
        if tab not in self._subtab_panels:
            return
        self.active_subtab = tab
        for k, panel in self._subtab_panels.items():
            dpg.configure_item(panel, show=(k == tab))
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
        self.ctrl.save_contest_to_db(use_selected_only=False)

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

    def _toggle_chat(self) -> None:
        self._chat_visible = not self._chat_visible
        dpg.configure_item(self.chat_container, show=self._chat_visible)
        dpg.configure_item(self.center_pane, width=-395 if self._chat_visible else -1)
        dpg.configure_item(
            self.toggle_chat_btn,
            label="Hide AI Chat" if self._chat_visible else "Show AI Chat",
        )

    def _on_hints_changed(self, _sender: int | str, app_data: Any) -> None:
        self.ctrl.user_hints = str(app_data or "")

    def _on_select_step(self, step_key: str) -> None:
        self.ctrl.selected_step_key = step_key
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
        if self.ctrl.active_problem_index:
            self.ctrl.run_problem_graph(self.ctrl.active_problem_index)

    def _run_selected_step(self) -> None:
        if self.ctrl.active_problem_index and self.ctrl.selected_step_key:
            self.ctrl.run_single_step(
                self.ctrl.active_problem_index, self.ctrl.selected_step_key
            )

    def _start_from_selected_step(self) -> None:
        if self.ctrl.active_problem_index and self.ctrl.selected_step_key:
            self.ctrl.run_problem_graph(
                self.ctrl.active_problem_index,
                force_from_key=self.ctrl.selected_step_key,
            )

    def _open_active_folder(self) -> None:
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
        key = self.ctrl.selected_step_key
        pair = self._active_pair()
        if pair is None:
            dpg.configure_item(self.sel_step_title, default_value=f"Selected Step: {key}")
            dpg.configure_item(self.sel_step_status, default_value="idle", color=PALETTE["muted"])
            dpg.configure_item(self.sel_step_detail, default_value="")
            return

        _, flow = pair
        step = next((s for s in flow.steps if s.key == key), None)
        if step is None:
            dpg.configure_item(self.sel_step_title, default_value=f"Selected Step: {key}")
            dpg.configure_item(self.sel_step_status, default_value="not in plan", color=PALETTE["muted"])
            dpg.configure_item(self.sel_step_detail, default_value="")
            return

        col = STATUS_RGBA.get(step.status, PALETTE["muted"])
        dpg.configure_item(
            self.sel_step_title, default_value=f"Selected Step: {step.label} ({step.key})"
        )
        dpg.configure_item(self.sel_step_status, default_value=step.status.upper(), color=col)
        dpg.configure_item(self.sel_step_detail, default_value=step.detail or "Ready to run.")

        if flow.output_dir is not None and flow.output_dir.is_dir():
            branch = resolve_active_branch(flow.output_dir)
            cfg = self.ctrl.pipeline_run_config()
            steps = build_pipeline_steps(cfg) or build_fallback_pipeline_steps(cfg, flow.output_dir)
            valid, _ = is_step_valid_for_branch(step.key, branch, steps)
            dpg.configure_item(self.start_from_btn, enabled=valid)
        else:
            dpg.configure_item(self.start_from_btn, enabled=True)

    def refresh(self, *, force: bool = False) -> None:
        self.graph.poll_node_selection()
        contest = self.ctrl.current_contest
        if contest is None:
            dpg.configure_item(self.rail_contest_lbl, default_value="No contest loaded")
            if self._rail_sig != ("empty",):
                dpg.delete_item(self.rail_list, children_only=True)
                self._rail_btns.clear()
                self._rail_sig = ("empty",)
            dpg.configure_item(
                self.problem_title_txt,
                default_value="Detect or import a contest in 1. Import first.",
            )
            self.chat_panel.render_flow(None, force=True)
            return

        rail_statuses: list[tuple[str, str]] = []
        for p in contest.problems:
            fl_r = self.ctrl.problem_flows.get(p.index)
            rail_statuses.append((p.index, fl_r.overall_status if fl_r is not None else "pending"))
        rail_sig = (
            contest.contest_id,
            self.ctrl.active_problem_index,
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
            for prob in contest.problems:
                flow_opt = self.ctrl.problem_flows.get(prob.index)
                tag = flow_opt.overall_status[:3].upper() if flow_opt else "IDL"
                btn = dpg.add_button(
                    parent=self.rail_list,
                    label=f"{prob.index} · {prob.name[:16]} [{tag}]",
                    width=-1,
                    user_data=prob.index,
                    callback=self._on_open_rail_problem,
                )
                theme = (
                    self.themes.nav_active
                    if prob.index == self.ctrl.active_problem_index
                    else self.themes.secondary_btn
                )
                dpg.bind_item_theme(btn, theme)
                self._rail_btns[prob.index] = btn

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
                col = STATUS_RGBA.get(step.status, PALETTE["muted"])
                with dpg.table_row(parent=self.steps_table) as row_id:
                    self._step_rows.append(row_id)
                    dpg.add_text(step.label, color=PALETTE["text"])
                    dpg.add_text(step.status, color=col)
                    dpg.add_text((step.detail or "")[:48], color=PALETTE["muted"])
                    sel_btn = dpg.add_button(
                        label="Selected" if step.key == self.ctrl.selected_step_key else "Inspect",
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
