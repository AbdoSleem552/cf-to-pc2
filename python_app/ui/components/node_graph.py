"""Interactive vector canvas workflow graph with zero-marquee pan, entity drag & zoom."""

from __future__ import annotations

import contextlib
import itertools
import math
from collections.abc import Callable
from typing import Any, Literal

import dearpygui.dearpygui as dpg

from ...pipeline import ProblemFlowState, StepRecord, resolve_active_branch
from ..theme import PALETTE, STATUS_RGBA, ThemeHandles

_TRUNK_KEYS: tuple[str, ...] = (
    "fetch_statement",
    "save_files",
    "save_samples",
    "download_images",
    "pdf_extract",
    "detect_type",
)

_SOLUTION_KEYS: tuple[str, ...] = ("dump_solutions", "generate_solution")

_LANE_KEYS: dict[str, tuple[str, ...]] = {
    "standard": (
        "dump_solutions",
        "generate_solution",
        "generate_tests",
        "run_ac_pc2",
        "verify_outputs",
        "check_wa",
        "check_tle",
        "check_re",
    ),
    "custom_checker": (
        "dump_solutions",
        "generate_solution",
        "checker_setup",
        "checker_test_ac",
        "checker_test_wrong",
    ),
    "interactive": (
        "dump_solutions",
        "generate_solution",
        "interactive_setup",
        "interactive_test_ac",
        "interactive_test_wrong",
    ),
    "communication": (
        "dump_solutions",
        "generate_solution",
        "comm_setup",
        "comm_test_ac",
        "comm_test_wrong",
    ),
    "output_only": (
        "dump_solutions",
        "generate_solution",
        "output_only_setup",
        "output_only_test_ac",
        "output_only_test_wrong",
    ),
}

_BRANCH_STAGE_SPECS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...], str]] = {
    "standard": (
        "generate_tests",
        ("run_ac_pc2", "verify_outputs"),
        ("check_wa", "check_tle", "check_re"),
        "STAGE 2 · PC^2 VERIFY & CHECKS",
    ),
    "custom_checker": (
        "checker_setup",
        (),
        ("checker_test_ac", "checker_test_wrong"),
        "STAGE 2 · CUSTOM CHECKER VERIFY",
    ),
    "interactive": (
        "interactive_setup",
        (),
        ("interactive_test_ac", "interactive_test_wrong"),
        "STAGE 2 · INTERACTIVE JUDGE VERIFY",
    ),
    "communication": (
        "comm_setup",
        (),
        ("comm_test_ac", "comm_test_wrong"),
        "STAGE 2 · COMMUNICATION VERIFY",
    ),
    "output_only": (
        "output_only_setup",
        (),
        ("output_only_test_ac", "output_only_test_wrong"),
        "STAGE 2 · OUTPUT-ONLY VERIFY",
    ),
}

_SHORT_TITLES: dict[str, str] = {
    "fetch_statement": "1. Statement",
    "save_files": "2. Save Files",
    "save_samples": "3. Samples",
    "download_images": "4. Images",
    "pdf_extract": "5. Extract PDF",
    "detect_type": "6. Detect Type",
    "gym_source": "Contest Source",
    "dump_standings": "Dump Standings",
    "virtual_json": "Virtual JSON",
    "completed_problems": "Completed Probs",
    "build_contest": "Build Contest",
    "gym_ready": "Completed",
    "dump_solutions": "Dump Solutions",
    "generate_solution": "Gen Solution",
    "generate_tests": "Gen Tests (AI)",
    "run_ac_pc2": "Run AC (PC^2)",
    "verify_outputs": "Verify Outputs",
    "check_wa": "Check WA",
    "check_tle": "Check TLE",
    "check_re": "Check RE",
    "checker_setup": "Checker Setup",
    "checker_test_ac": "Checker AC",
    "checker_test_wrong": "Checker Wrong",
    "interactive_setup": "Interact Setup",
    "interactive_test_ac": "Interact AC",
    "interactive_test_wrong": "Interact Wrong",
    "comm_setup": "Comm Setup",
    "comm_test_ac": "Comm AC",
    "comm_test_wrong": "Comm Wrong",
    "output_only_setup": "Out-Only Setup",
    "output_only_test_ac": "Out-Only AC",
    "output_only_test_wrong": "Out-Only Wrong",
    "polygon_testlib": "Polygon Testlib",
    "finish": "Complete",
}

_STATUS_LABEL: dict[str, str] = {
    "pending": "Pending",
    "queued": "Queued",
    "running": "Running",
    "done": "Done",
    "skipped": "Skipped",
    "failed": "Failed",
}

_HEADER_FILL: dict[str, tuple[int, int, int, int]] = {
    "pending": (44, 44, 40, 255),
    "queued": (44, 44, 40, 255),
    "running": (150, 74, 48, 255),
    "done": (22, 86, 62, 255),
    "skipped": (38, 38, 35, 255),
    "failed": (122, 38, 42, 255),
}

LmbMode = Literal["none", "entity", "pan", "ignore"]


class WorkflowNodeGraph:
    """Interactive vector canvas graph: empty grab pans grid, node grab moves entity, zero marquee."""

    _CARD_W: float = 146.0
    _CARD_H: float = 58.0
    _PITCH_X: float = 182.0
    _PITCH_Y: float = 92.0
    _COMPACT_PITCH_Y: float = 72.0
    _LANE_PAD_X: float = 14.0
    _LANE_PAD_TOP: float = 26.0
    _LANE_PAD_BOT: float = 14.0
    _CONTAINER_MIN_GAP: float = 24.0
    _CONTAINER_MIN_GAP_X: float = 28.0
    _STAGE_GUTTER_GAP: float = _LANE_PAD_BOT + _CONTAINER_MIN_GAP + _LANE_PAD_TOP
    _OVERVIEW_PITCH_Y: float = _CARD_H + _LANE_PAD_BOT + _CONTAINER_MIN_GAP + _LANE_PAD_TOP
    _ORIGIN_X: float = 28.0
    _ORIGIN_Y: float = 22.0
    _DEFAULT_PAN: tuple[float, float] = (14.0, 14.0)
    _MIN_ZOOM: float = 0.50
    _OVERVIEW_MIN_ZOOM: float = 0.22
    _MAX_ZOOM: float = 1.50

    def __init__(
        self,
        parent: int | str,
        themes: ThemeHandles,
        *,
        on_select_step: Callable[[str], None] | None = None,
        on_toggle_fullscreen: Callable[[], None] | None = None,
        on_run_step: Callable[[str], Any] | None = None,
        on_start_from_step: Callable[[str], Any] | None = None,
        on_stop_run: Callable[[], Any] | None = None,
        on_open_overview_problem: Callable[[str], Any] | None = None,
        can_start_from_step: Callable[[str], bool] | None = None,
        is_busy: Callable[[], bool] | None = None,
        controls_parent: int | str | None = None,
        height: int = 340,
    ) -> None:
        self.themes = themes
        self._on_select_step = on_select_step
        self._on_toggle_fullscreen = on_toggle_fullscreen
        self._on_run_step = on_run_step
        self._on_start_from_step = on_start_from_step
        self._on_stop_run = on_stop_run
        self._on_open_overview_problem = on_open_overview_problem
        self._can_start_from_step = can_start_from_step
        self._is_busy = is_busy
        self._flow: ProblemFlowState | None = None
        self._selected_key: str = "detect_type"
        self._menu_step_key: str = "detect_type"
        self._hovered_key: str | None = None
        self._active_only: bool = True
        self._is_fullscreen: bool = False
        self._active_branch: str = "standard"

        self._node_ids: dict[str, int | str] = {}
        self._logical_pos: dict[str, tuple[float, float]] = {}
        self._step_map: dict[str, StepRecord] = {}
        self._visible_edges: list[tuple[str, str, str]] = []
        self._link_ids: list[int | str] = []
        self._rendered_keys: tuple[str, ...] = ()
        self._edge_sig: tuple[tuple[str, str, str], ...] = ()
        self._visible_keys: set[str] = set()
        self._stage_gutter_y: float | None = None
        self._stage1_keys: set[str] = set()
        self._stage2_keys: set[str] = set()

        self._graph_zoom: float = 1.0
        self._ui_scale: float = float(getattr(themes, "ui_scale", 1.0) or 1.0)
        self._global_font_scale: float = 1.0
        self._pan_x: float = self._DEFAULT_PAN[0]
        self._pan_y: float = self._DEFAULT_PAN[1]
        self._viewport_size: tuple[float, float] = (820.0, float(height))
        self._dirty_canvas: bool = True

        self._panning_active: bool = False
        self._lmb_was_down: bool = False
        self._lmb_mode: LmbMode = "none"
        self._dragged_key: str | None = None
        self._rmb_was_down: bool = False
        self._rmb_hit_key: str | None = None
        self._rmb_dragged: bool = False
        self._rmb_start_pos: tuple[float, float] = (0.0, 0.0)
        self._last_mouse_pos: tuple[float, float] = (0.0, 0.0)

        with dpg.group(parent=parent) as self.root:
            if controls_parent is None:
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
                        self.summary_text = dpg.add_text("", color=PALETTE["warn"])
                        ctrl_slot: int | str = dpg.add_group(horizontal=True)
            else:
                self.summary_text = dpg.add_text(
                    "", parent=controls_parent, color=PALETTE["warn"]
                )
                ctrl_slot = controls_parent

            with dpg.group(parent=ctrl_slot, horizontal=True) as self.controls_group:
                self.focus_btn = dpg.add_button(
                    label="Active Branch",
                    callback=self._toggle_active_only,
                )
                dpg.bind_item_theme(self.focus_btn, themes.subtab_active)

                self.zoom_out_btn = dpg.add_image_button(
                    themes.icons["zoom_out"],
                    width=16,
                    height=16,
                    callback=self.graph_zoom_out,
                )
                dpg.bind_item_theme(self.zoom_out_btn, themes.compact_icon_btn)
                with dpg.tooltip(self.zoom_out_btn):
                    dpg.add_text("Zoom Out Graph Nodes (Alt+Wheel)")

                self.zoom_pct_btn = dpg.add_button(
                    label="100%",
                    callback=self.reset_graph_zoom,
                )
                dpg.bind_item_theme(self.zoom_pct_btn, themes.subtle_btn)
                with dpg.tooltip(self.zoom_pct_btn):
                    dpg.add_text("Reset Graph Zoom to 100%")

                self.zoom_in_btn = dpg.add_image_button(
                    themes.icons["zoom_in"],
                    width=16,
                    height=16,
                    callback=self.graph_zoom_in,
                )
                dpg.bind_item_theme(self.zoom_in_btn, themes.compact_icon_btn)
                with dpg.tooltip(self.zoom_in_btn):
                    dpg.add_text("Zoom In Graph Nodes (Alt+Wheel)")

                self.fit_btn = dpg.add_button(
                    label="Fit",
                    callback=self.fit_to_view,
                )
                dpg.bind_item_theme(self.fit_btn, themes.subtle_btn)
                with dpg.tooltip(self.fit_btn):
                    dpg.add_text("Fit Entire Graph Inside Canvas")

                self.reset_btn = dpg.add_image_button(
                    themes.icons["reset"],
                    width=16,
                    height=16,
                    callback=self.reset_layout,
                )
                dpg.bind_item_theme(self.reset_btn, themes.compact_icon_btn)
                with dpg.tooltip(self.reset_btn):
                    dpg.add_text(
                        "Reset Layout (Drag grid: pan | Drag node: move | Right-click node: actions)"
                    )

                self.fullscreen_btn = dpg.add_image_button(
                    themes.icons["fullscreen"],
                    width=16,
                    height=16,
                    callback=self._handle_toggle_fullscreen,
                )
                dpg.bind_item_theme(
                    self.fullscreen_btn, themes.compact_icon_btn
                )
                with dpg.tooltip(self.fullscreen_btn):
                    dpg.add_text("Full Screen Graph (Esc to exit)")

            with dpg.child_window(
                width=-1,
                height=height,
                border=False,
                no_scrollbar=True,
                no_scroll_with_mouse=True,
            ) as self.canvas_viewport:
                dpg.bind_item_theme(self.canvas_viewport, themes.transparent_child)
                self.editor = dpg.add_drawlist(width=820, height=max(160, height))
                self.grid_layer = dpg.add_draw_layer(parent=self.editor)
                self.swimlanes_layer = dpg.add_draw_layer(parent=self.editor)
                self.links_layer = dpg.add_draw_layer(parent=self.editor)

        # Floating context menu shown when right-clicking / double-clicking any step node
        self.step_menu = dpg.add_window(
            popup=True,
            no_title_bar=True,
            no_move=True,
            no_resize=True,
            autosize=True,
            show=False,
        )
        dpg.bind_item_theme(self.step_menu, themes.popup_window)
        self.menu_title_txt = dpg.add_text(
            "Selected Step", parent=self.step_menu, color=PALETTE["text"]
        )
        if themes.heading_font is not None:
            dpg.bind_item_font(self.menu_title_txt, themes.heading_font)
        self.menu_status_txt = dpg.add_text(
            "pending", parent=self.step_menu, color=PALETTE["muted"]
        )
        dpg.add_separator(parent=self.step_menu)
        self.menu_run_btn = dpg.add_button(
            label="Run This Step Only",
            width=215,
            parent=self.step_menu,
            callback=self._on_menu_run_step,
        )
        dpg.bind_item_theme(self.menu_run_btn, themes.secondary_btn)
        self.menu_start_from_btn = dpg.add_button(
            label="Start Pipeline From Here ->",
            width=215,
            parent=self.step_menu,
            callback=self._on_menu_start_from_step,
        )
        dpg.bind_item_theme(self.menu_start_from_btn, themes.primary_btn)
        self.menu_open_prob_btn = dpg.add_button(
            label="Open Problem View ->",
            width=215,
            show=False,
            parent=self.step_menu,
            callback=self._on_menu_open_problem,
        )
        dpg.bind_item_theme(self.menu_open_prob_btn, themes.secondary_btn)
        self.menu_stop_btn = dpg.add_button(
            label="Stop Active Run",
            width=215,
            show=False,
            parent=self.step_menu,
            callback=self._on_menu_stop_run,
        )
        dpg.bind_item_theme(self.menu_stop_btn, themes.danger_btn)

        with dpg.handler_registry():
            dpg.add_mouse_wheel_handler(callback=self._on_mouse_wheel)

    @property
    def scroll_offset(self) -> tuple[float, float]:
        return (self._pan_x, self._pan_y)

    @property
    def graph_zoom(self) -> float:
        return self._graph_zoom

    def set_height(self, height: int) -> None:
        if dpg.does_item_exist(self.canvas_viewport):
            dpg.configure_item(self.canvas_viewport, height=height)
            if height > 20 and dpg.does_item_exist(self.editor):
                dpg.configure_item(self.editor, height=height)
                self._viewport_size = (self._viewport_size[0], float(height))
            self._sync_editor_size()
            self._dirty_canvas = True
            self._redraw_canvas()

    def _sync_editor_size(self) -> bool:
        if not dpg.does_item_exist(self.canvas_viewport) or not dpg.does_item_exist(self.editor):
            return False
        with contextlib.suppress(Exception):
            vw_raw, vh_raw = dpg.get_item_rect_size(self.canvas_viewport)
            if vw_raw and vh_raw and vw_raw > 10 and vh_raw > 10:
                tw = max(100, int(vw_raw))
                th = max(100, int(vh_raw))
                if (
                    abs(float(tw) - self._viewport_size[0]) > 1.0
                    or abs(float(th) - self._viewport_size[1]) > 1.0
                ):
                    self._viewport_size = (float(tw), float(th))
                    dpg.configure_item(self.editor, width=tw, height=th)
                    self._dirty_canvas = True
                    return True
        return False

    @property
    def _effective_zoom(self) -> float:
        return self._ui_scale * self._graph_zoom

    def apply_zoom(self, scale: float, *, font_global_scale: float = 1.0) -> None:
        """Apply overall OS DPI & studio UI zoom to graph toolbar icons, popup buttons, and nodes."""
        self._ui_scale = max(0.75, float(scale))
        self._global_font_scale = max(0.5, float(font_global_scale))
        icon_px = max(14, round(16 * self._ui_scale))
        for btn in (self.zoom_out_btn, self.zoom_in_btn, self.reset_btn, self.fullscreen_btn):
            if dpg.does_item_exist(btn):
                dpg.configure_item(btn, width=icon_px, height=icon_px)
        menu_w = max(180, round(215 * self._ui_scale))
        for mb in (
            self.menu_run_btn,
            self.menu_start_from_btn,
            self.menu_open_prob_btn,
            self.menu_stop_btn,
        ):
            if dpg.does_item_exist(mb):
                dpg.configure_item(mb, width=menu_w)
        self._dirty_canvas = True
        self._sync_editor_size()
        self._redraw_canvas()

    def get_node_pos(self, step_key: str) -> tuple[float, float]:
        """Return screen coordinates `(x, y)` of the node's top-left corner."""
        wx, wy = self._logical_pos.get(step_key, (0.0, 0.0))
        ez = self._effective_zoom
        return (self._pan_x + wx * ez, self._pan_y + wy * ez)

    def set_node_pos(self, step_key: str, sx: float, sy: float) -> None:
        """Move an individual node via screen coordinates `(sx, sy)` and redraw cleanly."""
        ez = max(0.01, self._effective_zoom)
        self._logical_pos[step_key] = ((sx - self._pan_x) / ez, (sy - self._pan_y) / ez)
        self._dirty_canvas = True
        self._sync_editor_size()
        self._redraw_canvas()

    def _toggle_active_only(self) -> None:
        self._active_only = not self._active_only
        dpg.configure_item(
            self.focus_btn,
            label="Active Branch" if self._active_only else "All 5 Branches",
        )
        dpg.bind_item_theme(
            self.focus_btn,
            self.themes.subtab_active if self._active_only else self.themes.secondary_btn,
        )
        if self._flow is not None:
            self.render_flow(self._flow, selected_key=self._selected_key, force_layout=True)
            self.reset_layout()

    def _handle_toggle_fullscreen(self) -> None:
        if self._on_toggle_fullscreen is not None:
            self._on_toggle_fullscreen()

    def set_fullscreen_state(self, is_full: bool, *, editor_height: int) -> None:
        self._is_fullscreen = is_full
        self.set_height(editor_height)
        icon_key = "exit_fullscreen" if is_full else "fullscreen"
        dpg.configure_item(self.fullscreen_btn, texture_tag=self.themes.icons[icon_key])
        dpg.bind_item_theme(
            self.fullscreen_btn,
            self.themes.compact_icon_btn_active
            if is_full
            else self.themes.compact_icon_btn,
        )
        if self._flow is not None:
            self.reset_layout()

    def _min_zoom_for_current_flow(self) -> float:
        if self._flow is not None and self._is_overview_flow(self._flow.steps):
            return self._OVERVIEW_MIN_ZOOM
        return self._MIN_ZOOM

    def set_graph_zoom(
        self,
        scale: float,
        *,
        anchor_screen: tuple[float, float] | None = None,
    ) -> float:
        old_z = self._graph_zoom
        new_z = round(
            min(self._MAX_ZOOM, max(self._min_zoom_for_current_flow(), float(scale))), 2
        )
        if anchor_screen is None:
            anchor_screen = (
                self._viewport_size[0] * 0.5,
                self._viewport_size[1] * 0.5,
            )
        ax, ay = anchor_screen
        old_ez = self._ui_scale * old_z
        new_ez = self._ui_scale * new_z
        if old_ez > 0.01:
            world_ax = (ax - self._pan_x) / old_ez
            world_ay = (ay - self._pan_y) / old_ez
            self._pan_x = ax - world_ax * new_ez
            self._pan_y = ay - world_ay * new_ez
        self._graph_zoom = new_z
        if dpg.does_item_exist(self.zoom_pct_btn):
            dpg.configure_item(self.zoom_pct_btn, label=f"{round(new_z * 100)}%")
        self._dirty_canvas = True
        self._sync_editor_size()
        self._redraw_canvas()
        return new_z

    def graph_zoom_in(self) -> float:
        return self.set_graph_zoom(self._graph_zoom + 0.15)

    def graph_zoom_out(self) -> float:
        return self.set_graph_zoom(self._graph_zoom - 0.15)

    def reset_graph_zoom(self) -> float:
        return self.set_graph_zoom(1.0)

    def reset_layout(self) -> None:
        self._pan_x, self._pan_y = self._DEFAULT_PAN
        if self._flow is not None:
            self._logical_pos = self._compute_layout(self._flow.steps)
            if self._is_overview_flow(self._flow.steps) or self._active_only:
                self.fit_to_view()
                return
        self._graph_zoom = 1.0
        if dpg.does_item_exist(self.zoom_pct_btn):
            dpg.configure_item(self.zoom_pct_btn, label="100%")
        self._dirty_canvas = True
        self._sync_editor_size()
        self._redraw_canvas()

    def fit_to_view(self) -> None:
        """Zoom and pan cleanly so every visible node fits inside the graph canvas."""
        self._sync_editor_size()
        vw, vh = self._viewport_size
        if not self._visible_keys or vw < 80.0 or vh < 80.0:
            self._pan_x, self._pan_y = self._DEFAULT_PAN
            self._graph_zoom = 1.0
            if dpg.does_item_exist(self.zoom_pct_btn):
                dpg.configure_item(self.zoom_pct_btn, label="100%")
            self._dirty_canvas = True
            self._redraw_canvas()
            return

        xs = [self._logical_pos[k][0] for k in self._visible_keys if k in self._logical_pos]
        ys = [self._logical_pos[k][1] for k in self._visible_keys if k in self._logical_pos]
        if not xs or not ys:
            return

        pad = 12.0
        min_x = min(xs) - (self._LANE_PAD_X + 4.0)
        max_x = max(xs) + self._CARD_W + (self._LANE_PAD_X + 4.0)
        min_y = min(ys) - (self._LANE_PAD_TOP + 6.0)
        max_y = max(ys) + self._CARD_H + (self._LANE_PAD_BOT + 6.0)
        world_w = max(120.0, max_x - min_x)
        world_h = max(80.0, max_y - min_y)

        avail_w = max(80.0, vw - pad * 2.0)
        avail_h = max(60.0, vh - pad * 2.0)
        raw_zoom = min(avail_w / (world_w * self._ui_scale), avail_h / (world_h * self._ui_scale))
        new_z = round(
            min(1.0, max(self._min_zoom_for_current_flow(), raw_zoom)), 2
        )
        self._graph_zoom = new_z
        ez = self._ui_scale * new_z
        self._pan_x = (vw - world_w * ez) * 0.5 - min_x * ez
        self._pan_y = (vh - world_h * ez) * 0.5 - min_y * ez
        if dpg.does_item_exist(self.zoom_pct_btn):
            dpg.configure_item(self.zoom_pct_btn, label=f"{round(new_z * 100)}%")
        self._dirty_canvas = True
        self._redraw_canvas()

    def _pan_by(self, dx: float, dy: float) -> None:
        if abs(dx) < 0.01 and abs(dy) < 0.01:
            return
        self._pan_x += dx
        self._pan_y += dy
        self._dirty_canvas = True
        self._sync_editor_size()
        self._redraw_canvas()

    def _canvas_bounds(self) -> tuple[float, float, float, float]:
        if not dpg.does_item_exist(self.editor):
            return (0.0, 0.0, self._viewport_size[0], self._viewport_size[1])
        with contextlib.suppress(Exception):
            rmin = dpg.get_item_rect_min(self.editor)
            rsize = dpg.get_item_rect_size(self.editor)
            if rmin and rsize and rsize[0] > 4 and rsize[1] > 4:
                return (float(rmin[0]), float(rmin[1]), float(rsize[0]), float(rsize[1]))
        return (0.0, 0.0, self._viewport_size[0], self._viewport_size[1])

    def _is_in_canvas(self, mx: float, my: float) -> bool:
        if not dpg.does_item_exist(self.editor):
            return False
        hovered = bool(
            dpg.is_item_hovered(self.editor) or dpg.is_item_hovered(self.canvas_viewport)
        )
        rx, ry, rw, rh = self._canvas_bounds()
        return hovered or (rx <= mx <= rx + rw and ry <= my <= ry + rh)

    def _node_at_mouse(self, mx: float, my: float) -> str | None:
        """Return step key under global mouse position `(mx, my)`, or None for empty canvas."""
        rx, ry, rw, rh = self._canvas_bounds()
        lx = mx - rx
        ly = my - ry
        if lx < 0.0 or ly < 0.0 or lx > rw or ly > rh:
            return None
        z = self._effective_zoom
        cw = self._CARD_W * z
        ch = self._CARD_H * z
        ordered = [k for k in self._rendered_keys if k in self._visible_keys]
        if self._selected_key in ordered:
            ordered.remove(self._selected_key)
            ordered.append(self._selected_key)
        for key in reversed(ordered):
            sx, sy = self.get_node_pos(key)
            if (sx - 4.0) <= lx <= (sx + cw + 4.0) and (sy - 4.0) <= ly <= (sy + ch + 4.0):
                return key
        return None

    def _any_node_hovered_or_active(self) -> bool:
        return self._hovered_key is not None or self._dragged_key is not None

    def _on_mouse_wheel(self, _sender: int | str, app_data: Any) -> None:
        if not dpg.does_item_exist(self.editor):
            return
        try:
            mx, my = dpg.get_mouse_pos(local=False)
        except Exception:  # noqa: BLE001
            return
        if not (
            dpg.is_item_hovered(self.editor)
            or dpg.is_item_hovered(self.canvas_viewport)
        ):
            return
        if dpg.is_key_down(dpg.mvKey_LControl) or dpg.is_key_down(dpg.mvKey_RControl):
            return
        delta = float(app_data or 0.0)
        if delta == 0.0:
            return
        rx, ry, _rw, _rh = self._canvas_bounds()
        if dpg.is_key_down(dpg.mvKey_LAlt) or dpg.is_key_down(dpg.mvKey_RAlt):
            step = 0.15 if delta > 0 else -0.15
            self.set_graph_zoom(
                self._graph_zoom + step,
                anchor_screen=(float(mx) - rx, float(my) - ry),
            )
            return
        shift_held = bool(
            dpg.is_key_down(dpg.mvKey_LShift) or dpg.is_key_down(dpg.mvKey_RShift)
        )
        if shift_held:
            self._pan_by(delta * 56.0, 0.0)
        else:
            self._pan_by(0.0, delta * 48.0)

    def _select_step_key(self, key: str) -> None:
        if key == self._selected_key:
            return
        self._selected_key = key
        if self._on_select_step is not None:
            self._on_select_step(key)
        self._dirty_canvas = True
        self._sync_editor_size()
        self._redraw_canvas()

    def open_step_context_menu(
        self, step_key: str, *, pos: tuple[float, float] | None = None
    ) -> None:
        """Open the step action context popup for `step_key` near `pos`."""
        self._menu_step_key = step_key
        step = self._step_map.get(step_key)
        base_label = step.label if step is not None else _SHORT_TITLES.get(step_key, step_key)
        title = f"{base_label} · {step_key}" if base_label != step_key else step_key
        status = step.status.upper() if step is not None else "PENDING"
        col = STATUS_RGBA.get(step.status, PALETTE["muted"]) if step is not None else PALETTE["muted"]
        dpg.configure_item(self.menu_title_txt, default_value=title)
        dpg.configure_item(self.menu_status_txt, default_value=f"Status: {status}", color=col)

        is_bookend = step_key in {"gym_source", "gym_ready"}
        busy = bool(self._is_busy()) if self._is_busy is not None else False
        can_start = (
            bool(self._can_start_from_step(step_key))
            if (self._can_start_from_step is not None and not is_bookend)
            else (not is_bookend)
        )
        run_label = (
            "Run All Problems"
            if step_key == "completed_problems"
            else "Dump Wrong Times"
            if step_key == "virtual_json"
            else "Build Contest Now"
            if step_key == "build_contest"
            else "Run This Step Only"
        )
        start_label = (
            "Run Contest Pipeline ->"
            if step_key in {"dump_standings", "virtual_json", "completed_problems", "build_contest"}
            else "Start Pipeline From Here ->"
        )
        dpg.configure_item(
            self.menu_run_btn,
            label=run_label,
            enabled=(not is_bookend) and (not busy),
        )
        dpg.configure_item(
            self.menu_start_from_btn,
            label=start_label,
            enabled=can_start and not busy,
        )
        dpg.configure_item(self.menu_open_prob_btn, show=False)

        dpg.configure_item(self.menu_stop_btn, show=busy)
        if pos is not None:
            dpg.set_item_pos(
                self.step_menu, [max(8, round(pos[0] + 6)), max(8, round(pos[1] + 6))]
            )
        dpg.configure_item(self.step_menu, show=True)

    def _on_menu_run_step(self) -> None:
        dpg.configure_item(self.step_menu, show=False)
        if self._on_run_step is not None:
            self._on_run_step(self._menu_step_key)

    def _on_menu_open_problem(self) -> None:
        dpg.configure_item(self.step_menu, show=False)
        if self._menu_step_key.startswith("prob:") and self._on_open_overview_problem is not None:
            self._on_open_overview_problem(self._menu_step_key.split(":", 1)[1])

    def _on_menu_start_from_step(self) -> None:
        dpg.configure_item(self.step_menu, show=False)
        if self._on_start_from_step is not None:
            self._on_start_from_step(self._menu_step_key)

    def _on_menu_stop_run(self) -> None:
        dpg.configure_item(self.step_menu, show=False)
        if self._on_stop_run is not None:
            self._on_stop_run()

    def _poll_mouse_pan(self) -> None:
        if not dpg.does_item_exist(self.editor):
            return
        if self._sync_editor_size():
            self._redraw_canvas()
        if dpg.does_item_exist(self.step_menu) and dpg.is_item_shown(self.step_menu):
            return
        rx, ry, rw, rh = self._canvas_bounds()

        try:
            rmb = dpg.is_mouse_button_down(dpg.mvMouseButton_Right)
            mmb = dpg.is_mouse_button_down(dpg.mvMouseButton_Middle)
            lmb = dpg.is_mouse_button_down(dpg.mvMouseButton_Left)
            lmb_dbl = dpg.is_mouse_button_double_clicked(dpg.mvMouseButton_Left)
            space_held = dpg.is_key_down(dpg.mvKey_Spacebar)
            mx, my = dpg.get_mouse_pos(local=False)
            hovered_canvas = bool(
                dpg.is_item_hovered(self.editor)
                or dpg.is_item_hovered(self.canvas_viewport)
            )
        except Exception:  # noqa: BLE001
            return

        if not self._lmb_was_down and not rmb and not mmb:
            new_hover = self._node_at_mouse(float(mx), float(my)) if hovered_canvas else None
            if new_hover != self._hovered_key:
                self._hovered_key = new_hover
                self._dirty_canvas = True
                self._redraw_canvas()

        # Track Right-Click vs Right-Drag cleanly: short RMB click on a node opens actions popup
        if rmb and not self._rmb_was_down:
            self._rmb_was_down = True
            self._rmb_dragged = False
            self._rmb_start_pos = (float(mx), float(my))
            self._rmb_hit_key = (
                self._node_at_mouse(float(mx), float(my))
                if hovered_canvas and (rx <= mx <= rx + rw and ry <= my <= ry + rh)
                else None
            )
            if self._rmb_hit_key is not None:
                self._select_step_key(self._rmb_hit_key)

        if (
            rmb
            and self._rmb_was_down
            and math.hypot(
                float(mx) - self._rmb_start_pos[0],
                float(my) - self._rmb_start_pos[1],
            )
            >= 5.0
        ):
            self._rmb_dragged = True

        if not rmb and self._rmb_was_down:
            hit_rmb = self._rmb_hit_key
            was_drag = self._rmb_dragged
            self._rmb_was_down = False
            self._rmb_hit_key = None
            self._rmb_dragged = False
            if not was_drag and hit_rmb is not None:
                self._panning_active = False
                self.open_step_context_menu(hit_rmb, pos=(float(mx), float(my)))
                return

        if lmb_dbl and hovered_canvas:
            dbl_hit = self._node_at_mouse(float(mx), float(my))
            if dbl_hit is not None:
                self._lmb_mode = "ignore"
                self._lmb_was_down = True
                self._dragged_key = None
                self._select_step_key(dbl_hit)
                self.open_step_context_menu(dbl_hit, pos=(float(mx), float(my)))
                return

        if not lmb and self._lmb_was_down:
            self._lmb_mode = "none"
            self._lmb_was_down = False
            self._dragged_key = None
            if not (rmb or mmb):
                self._panning_active = False

        if lmb and not self._lmb_was_down:
            self._lmb_was_down = True
            in_bounds = hovered_canvas and (rx <= mx <= rx + rw and ry <= my <= ry + rh)
            if in_bounds:
                hit = self._node_at_mouse(float(mx), float(my))
                if hit is not None and not space_held:
                    self._lmb_mode = "entity"
                    self._dragged_key = hit
                    self._last_mouse_pos = (float(mx), float(my))
                    self._select_step_key(hit)
                else:
                    self._lmb_mode = "pan"
                    self._panning_active = True
                    self._last_mouse_pos = (float(mx), float(my))
            else:
                self._lmb_mode = "ignore"
            return

        if lmb and self._lmb_mode == "entity" and self._dragged_key is not None:
            dx = float(mx) - self._last_mouse_pos[0]
            dy = float(my) - self._last_mouse_pos[1]
            self._last_mouse_pos = (float(mx), float(my))
            if abs(dx) >= 0.01 or abs(dy) >= 0.01:
                z = max(0.01, self._effective_zoom)
                wx, wy = self._logical_pos.get(self._dragged_key, (0.0, 0.0))
                self._logical_pos[self._dragged_key] = (wx + dx / z, wy + dy / z)
                self._dirty_canvas = True
                self._redraw_canvas()
            return

        want_pan = (self._lmb_mode == "pan" and lmb) or (rmb and self._rmb_dragged) or mmb
        if not self._panning_active:
            if want_pan and hovered_canvas:
                self._panning_active = True
                self._last_mouse_pos = (float(mx), float(my))
            return

        if not want_pan:
            self._panning_active = False
            return

        dx = float(mx) - self._last_mouse_pos[0]
        dy = float(my) - self._last_mouse_pos[1]
        self._last_mouse_pos = (float(mx), float(my))
        self._pan_by(dx, dy)

    def _clear_editor(self) -> None:
        for node_layer in self._node_ids.values():
            if dpg.does_item_exist(node_layer):
                dpg.delete_item(node_layer)
        if dpg.does_item_exist(self.links_layer):
            dpg.delete_item(self.links_layer, children_only=True)
        if dpg.does_item_exist(self.swimlanes_layer):
            dpg.delete_item(self.swimlanes_layer, children_only=True)
        if dpg.does_item_exist(self.grid_layer):
            dpg.delete_item(self.grid_layer, children_only=True)
        self._link_ids.clear()
        self._node_ids.clear()
        self._logical_pos.clear()
        self._step_map.clear()
        self._visible_edges.clear()
        self._rendered_keys = ()
        self._edge_sig = ()

    def _resolve_branch(self, flow: ProblemFlowState) -> str:
        if flow.output_dir is not None and flow.output_dir.is_dir():
            return resolve_active_branch(flow.output_dir)
        for st in flow.steps:
            if st.status in {"running", "done", "failed"}:
                for b_name in ("interactive", "custom_checker", "communication", "output_only"):
                    if st.key in _LANE_KEYS[b_name] and st.key not in _SOLUTION_KEYS:
                        return b_name
        return "standard"

    @staticmethod
    def _is_overview_flow(steps: list[StepRecord]) -> bool:
        return any(s.key == "gym_source" for s in steps)

    def _compute_visible_keys(self, steps: list[StepRecord], branch: str) -> set[str]:
        all_keys = {s.key for s in steps}
        if "gym_source" in all_keys:
            return all_keys
        if not self._active_only:
            return all_keys
        wanted = (
            set(_TRUNK_KEYS)
            | set(_LANE_KEYS.get(branch, _LANE_KEYS["standard"]))
            | {"polygon_testlib", "finish"}
        )
        for st in steps:
            if st.status in {"running", "done", "failed"}:
                wanted.add(st.key)
        return all_keys & wanted

    def _compute_overview_layout(self, steps: list[StepRecord]) -> dict[str, tuple[float, float]]:
        self._stage_gutter_y = None
        self._stage1_keys = set()
        self._stage2_keys = set()
        pos: dict[str, tuple[float, float]] = {}
        col_gap = self._CARD_W + self._LANE_PAD_X * 2.0 + self._CONTAINER_MIN_GAP_X
        row_gap = self._OVERVIEW_PITCH_Y
        top_y = self._ORIGIN_Y + 20.0
        bot_y = top_y + row_gap
        mid_y = (top_y + bot_y) * 0.5

        pos["gym_source"] = (self._ORIGIN_X, mid_y)
        pos["dump_standings"] = (self._ORIGIN_X + col_gap, top_y)
        pos["completed_problems"] = (self._ORIGIN_X + col_gap, bot_y)
        pos["virtual_json"] = (self._ORIGIN_X + col_gap * 2.0, top_y)
        pos["build_contest"] = (self._ORIGIN_X + col_gap * 3.0, mid_y)
        pos["gym_ready"] = (self._ORIGIN_X + col_gap * 4.0, mid_y)

        extra_y = bot_y + row_gap
        extra_idx = 0
        for st in steps:
            if st.key not in pos:
                pos[st.key] = (
                    self._ORIGIN_X + (extra_idx % 5) * col_gap,
                    extra_y + (extra_idx // 5) * row_gap,
                )
                extra_idx += 1
        return pos

    def _compute_single_branch_layout(
        self,
        steps: list[StepRecord],
        visible: set[str],
        branch: str,
    ) -> dict[str, tuple[float, float]]:
        pos: dict[str, tuple[float, float]] = {}
        setup_key, pre_check_seq, check_seq, _ = _BRANCH_STAGE_SPECS.get(
            branch, _BRANCH_STAGE_SPECS["standard"]
        )

        has_fetch = "fetch_statement" in visible
        prep_keys: list[str] = [
            k for k in ("save_files", "save_samples", "download_images") if k in visible
        ]
        has_pdf = "pdf_extract" in visible
        has_detect = "detect_type" in visible
        stage1_tail = [k for k in (*_SOLUTION_KEYS, setup_key) if k in visible]

        stage2_linear = [k for k in pre_check_seq if k in visible]
        stage2_checks = [k for k in check_seq if k in visible]
        tail_keys: list[str] = [k for k in ("polygon_testlib", "finish") if k in visible]

        known_ordered = (
            (["fetch_statement"] if has_fetch else [])
            + prep_keys
            + (["pdf_extract"] if has_pdf else [])
            + (["detect_type"] if has_detect else [])
            + stage1_tail
            + stage2_linear
            + stage2_checks
            + tail_keys
        )
        extras = [s.key for s in steps if s.key in visible and s.key not in known_ordered]

        # Very short custom graphs (<= 5 visible steps) stay a single crisp sequence.
        if len(known_ordered) <= 5 and not extras:
            row_y = self._ORIGIN_Y + 26.0
            for col_i, key in enumerate(known_ordered):
                pos[key] = (self._ORIGIN_X + col_i * self._PITCH_X, row_y)
            self._stage_gutter_y = None
            self._stage1_keys = set(known_ordered)
            self._stage2_keys = set()
            return pos

        row_pitch = self._COMPACT_PITCH_Y
        inline_pdf = bool(has_pdf and "save_files" in prep_keys)
        prep_rows = (
            max(len(prep_keys), 1)
            if inline_pdf
            else len(prep_keys) + (1 if has_pdf else 0)
        )
        s1_rows = max(prep_rows, len(stage1_tail), 1)
        s1_top_y = self._ORIGIN_Y + 12.0
        s1_mid_y = s1_top_y + (s1_rows - 1) * row_pitch * 0.5

        col = 0
        s1_keys: set[str] = set()
        if has_fetch:
            pos["fetch_statement"] = (self._ORIGIN_X + col * self._PITCH_X, s1_mid_y)
            s1_keys.add("fetch_statement")
            col += 1

        if inline_pdf:
            for r_i, pk in enumerate(prep_keys):
                pos[pk] = (self._ORIGIN_X + col * self._PITCH_X, s1_top_y + r_i * row_pitch)
                s1_keys.add(pk)
            pos["pdf_extract"] = (self._ORIGIN_X + (col + 1) * self._PITCH_X, s1_top_y)
            s1_keys.add("pdf_extract")
            col += 2
        elif prep_keys or has_pdf:
            prep_all: list[str] = list(prep_keys) + (["pdf_extract"] if has_pdf else [])
            prep_start_y = s1_top_y + (s1_rows - len(prep_all)) * row_pitch * 0.5
            for r_i, pk in enumerate(prep_all):
                pos[pk] = (
                    self._ORIGIN_X + col * self._PITCH_X,
                    prep_start_y + r_i * row_pitch,
                )
                s1_keys.add(pk)
            col += 1

        if has_detect:
            pos["detect_type"] = (self._ORIGIN_X + col * self._PITCH_X, s1_mid_y)
            s1_keys.add("detect_type")
            col += 1

        if stage1_tail:
            if len(stage1_tail) == 1:
                pos[stage1_tail[0]] = (self._ORIGIN_X + col * self._PITCH_X, s1_mid_y)
                s1_keys.add(stage1_tail[0])
            else:
                pos[stage1_tail[0]] = (self._ORIGIN_X + col * self._PITCH_X, s1_top_y)
                pos[stage1_tail[1]] = (
                    self._ORIGIN_X + col * self._PITCH_X,
                    s1_top_y + (s1_rows - 1) * row_pitch,
                )
                s1_keys.update(stage1_tail)
            col += 1

        s1_cols = max(1, col)
        s1_bottom = s1_top_y + (s1_rows - 1) * row_pitch + self._CARD_H
        s2_top_y = s1_bottom + self._STAGE_GUTTER_GAP
        self._stage_gutter_y = (
            s1_bottom + self._LANE_PAD_BOT + self._CONTAINER_MIN_GAP * 0.5
        )

        s2_cols = (
            len(stage2_linear)
            + (1 if stage2_checks else 0)
            + len(tail_keys)
        )
        s2_rows = max(len(stage2_checks), 1)
        s2_mid_y = s2_top_y + (s2_rows - 1) * row_pitch * 0.5
        s2_col = max(0, s1_cols - s2_cols)

        s2_keys: set[str] = set()
        for lk in stage2_linear:
            pos[lk] = (self._ORIGIN_X + s2_col * self._PITCH_X, s2_mid_y)
            s2_keys.add(lk)
            s2_col += 1
        if stage2_checks:
            for c_i, ck in enumerate(stage2_checks):
                pos[ck] = (
                    self._ORIGIN_X + s2_col * self._PITCH_X,
                    s2_top_y + c_i * row_pitch,
                )
                s2_keys.add(ck)
            s2_col += 1
        for tk in tail_keys:
            pos[tk] = (self._ORIGIN_X + s2_col * self._PITCH_X, s2_mid_y)
            s2_keys.add(tk)
            s2_col += 1

        self._stage1_keys = s1_keys
        self._stage2_keys = s2_keys

        extra_y = (
            (s2_top_y + (s2_rows - 1) * row_pitch if s2_keys else s1_bottom - self._CARD_H)
            + self._PITCH_Y
        )
        extra_idx = 0
        for step in steps:
            if step.key not in pos:
                pos[step.key] = (
                    self._ORIGIN_X + (extra_idx % 5) * self._PITCH_X,
                    extra_y + (extra_idx // 5) * row_pitch,
                )
                extra_idx += 1
        return pos

    def _compute_all_branches_layout(
        self,
        steps: list[StepRecord],
        visible: set[str],
    ) -> dict[str, tuple[float, float]]:
        self._stage_gutter_y = None
        self._stage1_keys = set()
        self._stage2_keys = set()
        pos: dict[str, tuple[float, float]] = {}
        row_pitch = self._COMPACT_PITCH_Y

        has_fetch = "fetch_statement" in visible
        prep_keys: list[str] = [
            k for k in ("save_files", "save_samples", "download_images") if k in visible
        ]
        has_pdf = "pdf_extract" in visible
        inline_pdf = bool(has_pdf and "save_files" in prep_keys)

        branch_defs: list[tuple[str, ...]] = [
            tuple(k for k in _LANE_KEYS["standard"] if k not in _SOLUTION_KEYS),
            tuple(k for k in _LANE_KEYS["custom_checker"] if k not in _SOLUTION_KEYS),
            tuple(k for k in _LANE_KEYS["interactive"] if k not in _SOLUTION_KEYS),
            tuple(k for k in _LANE_KEYS["communication"] if k not in _SOLUTION_KEYS),
            tuple(k for k in _LANE_KEYS["output_only"] if k not in _SOLUTION_KEYS),
        ]
        active_lanes = [
            [k for k in lane if k in visible]
            for lane in branch_defs
            if any(k in visible for k in lane)
        ]

        col = 0
        if has_fetch:
            col += 1
        if inline_pdf:
            col += 2
        elif prep_keys or has_pdf:
            col += 1
        if "detect_type" in visible:
            col += 1
        for sk in _SOLUTION_KEYS:
            if sk in visible:
                col += 1
        start_branch_x = (
            self._ORIGIN_X
            + max(0, col - 1) * self._PITCH_X
            + self._CARD_W
            + self._LANE_PAD_X * 2.0
            + self._CONTAINER_MIN_GAP_X
            if col > 0
            else self._ORIGIN_X
        )
        lane_gap = self._CONTAINER_MIN_GAP

        top_y = self._ORIGIN_Y + 14.0
        cur_y = top_y
        max_branch_right = start_branch_x
        lane_centers: list[float] = []

        for lane in active_lanes:
            std_checks = [k for k in ("check_wa", "check_tle", "check_re") if k in lane]
            if std_checks and any(
                k in lane for k in ("generate_tests", "run_ac_pc2", "verify_outputs")
            ):
                front = [k for k in lane if k not in std_checks]
                lane_mid_y = cur_y + (len(std_checks) - 1) * row_pitch * 0.5
                for f_i, fk in enumerate(front):
                    pos[fk] = (
                        start_branch_x + f_i * self._PITCH_X,
                        lane_mid_y,
                    )
                chk_x = start_branch_x + len(front) * self._PITCH_X
                for c_i, ck in enumerate(std_checks):
                    pos[ck] = (
                        chk_x,
                        cur_y + c_i * row_pitch,
                    )
                max_branch_right = max(max_branch_right, chk_x + self._CARD_W)
                lane_centers.append(lane_mid_y)
                cur_y += (
                    (len(std_checks) - 1) * row_pitch
                    + self._CARD_H
                    + self._LANE_PAD_BOT
                    + self._LANE_PAD_TOP
                    + lane_gap
                )
            else:
                for l_col, lane_key in enumerate(lane):
                    pos[lane_key] = (
                        start_branch_x + l_col * self._PITCH_X,
                        cur_y,
                    )
                if lane:
                    max_branch_right = max(
                        max_branch_right,
                        start_branch_x + (len(lane) - 1) * self._PITCH_X + self._CARD_W,
                    )
                lane_centers.append(cur_y)
                cur_y += (
                    self._CARD_H
                    + self._LANE_PAD_BOT
                    + self._LANE_PAD_TOP
                    + lane_gap
                )

        mid_y = (
            (lane_centers[0] + lane_centers[-1]) * 0.5
            if lane_centers
            else top_y
        )

        # Place compact trunk centered beside the branch bands
        t_col = 0
        if has_fetch:
            pos["fetch_statement"] = (self._ORIGIN_X + t_col * self._PITCH_X, mid_y)
            t_col += 1
        if inline_pdf:
            prep_top = mid_y - (len(prep_keys) - 1) * row_pitch * 0.5
            for p_i, pk in enumerate(prep_keys):
                pos[pk] = (
                    self._ORIGIN_X + t_col * self._PITCH_X,
                    prep_top + p_i * row_pitch,
                )
            pos["pdf_extract"] = (self._ORIGIN_X + (t_col + 1) * self._PITCH_X, prep_top)
            t_col += 2
        elif prep_keys or has_pdf:
            prep_all: list[str] = list(prep_keys) + (["pdf_extract"] if has_pdf else [])
            prep_top = mid_y - (len(prep_all) - 1) * row_pitch * 0.5
            for p_i, pk in enumerate(prep_all):
                pos[pk] = (
                    self._ORIGIN_X + t_col * self._PITCH_X,
                    prep_top + p_i * row_pitch,
                )
            t_col += 1
        if "detect_type" in visible:
            pos["detect_type"] = (self._ORIGIN_X + t_col * self._PITCH_X, mid_y)
            t_col += 1
        for sk in _SOLUTION_KEYS:
            if sk in visible:
                pos[sk] = (self._ORIGIN_X + t_col * self._PITCH_X, mid_y)
                t_col += 1

        tail_x = max_branch_right + self._LANE_PAD_X * 2.0 + self._CONTAINER_MIN_GAP_X
        for tail_i, tk in enumerate(
            [k for k in ("polygon_testlib", "finish") if k in visible]
        ):
            pos[tk] = (tail_x + tail_i * self._PITCH_X, mid_y)

        extra_y = cur_y + 20.0
        extra_idx = 0
        for step in steps:
            if step.key not in pos:
                pos[step.key] = (
                    self._ORIGIN_X + (extra_idx % 6) * self._PITCH_X,
                    extra_y + (extra_idx // 6) * self._PITCH_Y,
                )
                extra_idx += 1
        return pos

    def _compute_layout(self, steps: list[StepRecord]) -> dict[str, tuple[float, float]]:
        if self._is_overview_flow(steps):
            return self._compute_overview_layout(steps)

        visible = self._visible_keys or {s.key for s in steps}
        branch_defs: list[tuple[str, ...]] = [
            tuple(k for k in _LANE_KEYS["standard"] if k not in _SOLUTION_KEYS),
            tuple(k for k in _LANE_KEYS["custom_checker"] if k not in _SOLUTION_KEYS),
            tuple(k for k in _LANE_KEYS["interactive"] if k not in _SOLUTION_KEYS),
            tuple(k for k in _LANE_KEYS["communication"] if k not in _SOLUTION_KEYS),
            tuple(k for k in _LANE_KEYS["output_only"] if k not in _SOLUTION_KEYS),
        ]
        active_lanes = [
            [k for k in lane if k in visible]
            for lane in branch_defs
            if any(k in visible for k in lane)
        ]
        if len(active_lanes) <= 1:
            return self._compute_single_branch_layout(
                steps, visible, self._active_branch or "standard"
            )
        return self._compute_all_branches_layout(steps, visible)

    def _compute_problem_display_edges(
        self,
        flow: ProblemFlowState,
        visible: set[str],
    ) -> list[tuple[str, str, str]]:
        """Derive clean logical dependency edges for problem steps matching the 2D layout."""
        raw_edges = [self._extract_edge_fields(e) for e in flow.edges]
        out: list[tuple[str, str, str]] = []
        seen: set[tuple[str, str, str]] = set()

        def _add(src: str, dst: str, kind: str = "next") -> None:
            if src == dst or src not in visible or dst not in visible:
                return
            edge = (src, dst, kind)
            if edge not in seen:
                seen.add(edge)
                out.append(edge)

        has_fetch = "fetch_statement" in visible
        prep_keys: list[str] = [
            k for k in ("save_files", "save_samples", "download_images") if k in visible
        ]
        has_pdf = "pdf_extract" in visible
        inline_pdf = bool(has_pdf and "save_files" in prep_keys)
        has_detect = "detect_type" in visible
        sol_keys = [k for k in _SOLUTION_KEYS if k in visible]
        has_dump_sols = bool(sol_keys)

        if has_fetch:
            for pk in prep_keys:
                _add("fetch_statement", pk, "next")
            if has_pdf and not inline_pdf:
                _add("fetch_statement", "pdf_extract", "next")

        if inline_pdf:
            _add("save_files", "pdf_extract", "next")

        # Determine entry target after statement prep / PDF OCR
        setup_candidates = [
            k
            for k in (
                "generate_tests",
                "checker_setup",
                "interactive_setup",
                "comm_setup",
                "output_only_setup",
            )
            if k in visible
        ]
        post_prep_targets = (
            ["detect_type"]
            if has_detect
            else [k for k in (*_SOLUTION_KEYS, *setup_candidates) if k in visible]
        )

        if inline_pdf:
            prep_feeders = [k for k in prep_keys if k != "save_files"] + ["pdf_extract"]
        else:
            prep_feeders = prep_keys + (["pdf_extract"] if has_pdf else [])
        if not prep_feeders and has_fetch:
            prep_feeders = ["fetch_statement"]

        for src in prep_feeders:
            for dst in post_prep_targets:
                _add(src, dst, "next")

        tail_keys: list[str] = [k for k in ("polygon_testlib", "finish") if k in visible]
        tail_entry = tail_keys[0] if tail_keys else None
        for a, b in itertools.pairwise(tail_keys):
            _add(a, b, "next")

        # Determine single-branch vs multi-branch wiring after detect_type
        is_multi_branch = len(setup_candidates) >= 2
        if is_multi_branch:
            if has_detect and has_dump_sols:
                for sk in sol_keys:
                    _add("detect_type", sk, "next")
            trunk_exit = (
                sol_keys
                if has_dump_sols
                else ["detect_type"]
                if has_detect
                else prep_feeders
            )
            for s_key in setup_candidates:
                for t_src in trunk_exit:
                    _add(t_src, s_key, "branch")
            for b_name, (setup_k, pre_seq, chk_seq, _) in _BRANCH_STAGE_SPECS.items():
                if b_name == "standard" and setup_k in visible:
                    chain = [setup_k] + [k for k in pre_seq if k in visible]
                    for a, b in itertools.pairwise(chain):
                        _add(a, b, "next")
                    chks = [k for k in chk_seq if k in visible]
                    last = chain[-1]
                    for ck in chks:
                        _add(last, ck, "next")
                        if tail_entry:
                            _add(ck, tail_entry, "next")
                    if not chks and tail_entry:
                        _add(last, tail_entry, "next")
                elif setup_k in visible:
                    seq = (
                        [setup_k]
                        + [k for k in chk_seq if k in visible]
                        + ([tail_entry] if tail_entry else [])
                    )
                    for a, b in itertools.pairwise(seq):
                        _add(a, b, "next")
        else:
            branch = (
                self._active_branch
                if self._active_branch in _BRANCH_STAGE_SPECS
                else "standard"
            )
            setup_k, pre_seq, chk_seq, _ = _BRANCH_STAGE_SPECS[branch]
            s1_out = [k for k in (*_SOLUTION_KEYS, setup_k) if k in visible]
            if has_detect:
                for dst in s1_out:
                    _add(
                        "detect_type",
                        dst,
                        "branch" if dst == setup_k else "next",
                    )
            s2_lin = [k for k in pre_seq if k in visible]
            s2_chks = [k for k in chk_seq if k in visible]
            s1_sources = s1_out or (["detect_type"] if has_detect else prep_feeders)

            if s2_lin:
                for a, b in itertools.pairwise(s2_lin):
                    _add(a, b, "next")
                for src in s1_sources:
                    _add(src, s2_lin[0], "next")
                last_lin = s2_lin[-1]
                for ck in s2_chks:
                    _add(last_lin, ck, "next")
                if not s2_chks and tail_entry:
                    _add(last_lin, tail_entry, "next")
            elif s2_chks:
                for src in s1_sources:
                    for ck in s2_chks:
                        _add(src, ck, "next")
            elif tail_entry:
                for src in s1_sources:
                    _add(src, tail_entry, "next")

            for ck in s2_chks:
                if tail_entry:
                    _add(ck, tail_entry, "next")

        # Keep all cycle repair arcs & any custom-step edges from flow.edges
        known_all = (
            {
                "fetch_statement",
                "save_files",
                "save_samples",
                "download_images",
                "pdf_extract",
                "detect_type",
                "dump_solutions",
                "generate_solution",
                "polygon_testlib",
                "finish",
            }
            | {
                k
                for spec in _BRANCH_STAGE_SPECS.values()
                for k in (spec[0], *spec[1], *spec[2])
            }
        )
        for src, dst, kind in raw_edges:
            if src not in visible or dst not in visible:
                continue
            if kind == "cycle" or src not in known_all or dst not in known_all:
                _add(src, dst, kind)
        return out

    @staticmethod
    def _extract_edge_fields(edge: Any) -> tuple[str, str, str]:
        if isinstance(edge, dict):
            src = str(edge.get("source") or edge.get("src") or "")
            dst = str(edge.get("target") or edge.get("dst") or "")
            kind = str(edge.get("kind") or "next")
        else:
            src = str(getattr(edge, "source", "") or getattr(edge, "src", "") or "")
            dst = str(getattr(edge, "target", "") or getattr(edge, "dst", "") or "")
            kind = str(getattr(edge, "kind", "next") or "next")
        return src, dst, kind

    def _redraw_grid(self, vw: float, vh: float) -> None:
        if not dpg.does_item_exist(self.grid_layer):
            return
        dpg.delete_item(self.grid_layer, children_only=True)
        dpg.draw_rectangle(
            [0.0, 0.0],
            [vw, vh],
            color=PALETTE["border"],
            fill=(19, 19, 17, 255),
            rounding=8.0,
            thickness=1.0,
            parent=self.grid_layer,
        )
        z = self._effective_zoom
        step = max(12.0, 26.0 * z)
        start_ix = math.floor(-self._pan_x / step)
        ix = start_ix
        while True:
            x = self._pan_x + ix * step
            if x > vw:
                break
            if x >= -1.0:
                col = (40, 40, 35, 255) if (ix % 4 == 0) else (28, 28, 25, 255)
                dpg.draw_line([x, 0.0], [x, vh], color=col, thickness=1.0, parent=self.grid_layer)
            ix += 1

        start_iy = math.floor(-self._pan_y / step)
        iy = start_iy
        while True:
            y = self._pan_y + iy * step
            if y > vh:
                break
            if y >= -1.0:
                col = (40, 40, 35, 255) if (iy % 4 == 0) else (28, 28, 25, 255)
                dpg.draw_line([0.0, y], [vw, y], color=col, thickness=1.0, parent=self.grid_layer)
            iy += 1

    def _redraw_swimlanes(self) -> None:
        if not dpg.does_item_exist(self.swimlanes_layer):
            return
        dpg.delete_item(self.swimlanes_layer, children_only=True)
        if not self._visible_keys:
            return

        z = self._effective_zoom
        cw = self._CARD_W * z
        ch = self._CARD_H * z

        def _draw_lane_band(
            label: str,
            keys: list[str],
            *,
            accent: tuple[int, int, int, int],
            fill: tuple[int, int, int, int],
        ) -> None:
            pts = [self.get_node_pos(k) for k in keys if k in self._visible_keys]
            if not pts:
                return
            x0 = min(p[0] for p in pts) - self._LANE_PAD_X * z
            x1 = max(p[0] for p in pts) + cw + self._LANE_PAD_X * z
            lbl_px, lbl_font = self._pick_crisp_font(max(9.0, 11.5 * z))
            top_pad = max(
                self._LANE_PAD_TOP * z,
                lbl_px * self._global_font_scale + 6.0,
            )
            y0 = min(p[1] for p in pts) - top_pad
            y1 = max(p[1] for p in pts) + ch + self._LANE_PAD_BOT * z
            dpg.draw_rectangle(
                [x0, y0],
                [x1, y1],
                color=(accent[0], accent[1], accent[2], 70),
                fill=fill,
                rounding=8.0 * z,
                thickness=1.0,
                parent=self.swimlanes_layer,
            )
            dpg.draw_rectangle(
                [x0, y0],
                [x0 + 4.0 * z, y1],
                color=(0, 0, 0, 0),
                fill=accent,
                rounding=4.0 * z,
                parent=self.swimlanes_layer,
            )
            tid = dpg.draw_text(
                [round(x0 + 10.0 * z), round(y0 + 3.0 * z)],
                label,
                color=accent,
                size=lbl_px,
                parent=self.swimlanes_layer,
            )
            if lbl_font is not None:
                with contextlib.suppress(Exception):
                    dpg.bind_item_font(tid, lbl_font)

        if "gym_source" in self._visible_keys:
            standings_keys: list[str] = [
                k for k in ("dump_standings", "virtual_json") if k in self._visible_keys
            ]
            if standings_keys:
                _draw_lane_band(
                    "STANDINGS · TEAMS & WRONG TIMES",
                    standings_keys,
                    accent=PALETTE["teal"],
                    fill=(20, 32, 30, 110),
                )
            if "completed_problems" in self._visible_keys:
                cp_step = self._step_map.get("completed_problems")
                cp_status = cp_step.status if cp_step is not None else "pending"
                cp_accent = (
                    PALETTE["error"]
                    if cp_status == "failed"
                    else PALETTE["accent"]
                    if cp_status == "running"
                    else PALETTE["success"]
                    if cp_status == "done"
                    else (170, 166, 152, 220)
                )
                _draw_lane_band(
                    "PROBLEMS",
                    ["completed_problems"],
                    accent=cp_accent,
                    fill=(26, 26, 23, 125),
                )
            if "build_contest" in self._visible_keys:
                bc_step = self._step_map.get("build_contest")
                bc_status = bc_step.status if bc_step is not None else "pending"
                bc_accent = (
                    PALETTE["error"]
                    if bc_status == "failed"
                    else PALETTE["accent"]
                    if bc_status == "running"
                    else PALETTE["success"]
                    if bc_status == "done"
                    else PALETTE["blue"]
                )
                _draw_lane_band(
                    "EXPORT",
                    ["build_contest"],
                    accent=bc_accent,
                    fill=(22, 26, 32, 115),
                )
        elif not self._active_only:
            trunk_keys: list[str] = [
                k
                for k in (
                    "fetch_statement",
                    "save_files",
                    "save_samples",
                    "download_images",
                    "pdf_extract",
                    "detect_type",
                    "dump_solutions",
                    "generate_solution",
                )
                if k in self._visible_keys
            ]
            if trunk_keys:
                _draw_lane_band(
                    "INGEST & ANALYSIS",
                    trunk_keys,
                    accent=PALETTE["teal"],
                    fill=(20, 30, 28, 105),
                )
            lane_specs = (
                ("STANDARD VERIFY", _LANE_KEYS["standard"], PALETTE["blue"]),
                ("CUSTOM CHECKER", _LANE_KEYS["custom_checker"], PALETTE["accent"]),
                ("INTERACTIVE", _LANE_KEYS["interactive"], PALETTE["teal"]),
                ("COMMUNICATION", _LANE_KEYS["communication"], PALETTE["warn"]),
                ("OUTPUT-ONLY", _LANE_KEYS["output_only"], PALETTE["muted"]),
            )
            for lbl, raw_keys, accent in lane_specs:
                lkeys = [k for k in raw_keys if k not in _SOLUTION_KEYS and k in self._visible_keys]
                if lkeys:
                    _draw_lane_band(lbl, lkeys, accent=accent, fill=(24, 24, 21, 110))
        else:
            s1 = [k for k in self._stage1_keys if k in self._visible_keys]
            s2 = [k for k in self._stage2_keys if k in self._visible_keys]
            if s1 and s2:
                _draw_lane_band(
                    "STAGE 1 · STATEMENT & SETUP",
                    s1,
                    accent=PALETTE["teal"],
                    fill=(20, 30, 28, 100),
                )
                branch_accent = {
                    "standard": PALETTE["blue"],
                    "custom_checker": PALETTE["accent"],
                    "interactive": PALETTE["teal"],
                    "communication": PALETTE["warn"],
                    "output_only": PALETTE["muted"],
                }.get(self._active_branch, PALETTE["blue"])
                _, _, _, s2_label = _BRANCH_STAGE_SPECS.get(
                    self._active_branch, _BRANCH_STAGE_SPECS["standard"]
                )
                _draw_lane_band(
                    s2_label,
                    s2,
                    accent=branch_accent,
                    fill=(22, 25, 30, 110),
                )

    @staticmethod
    def _rounded_polyline_points(
        waypoints: list[list[float]], *, radius: float, steps_per_corner: int = 5
    ) -> list[list[float]]:
        if len(waypoints) <= 2 or radius <= 0.5:
            return waypoints
        pts: list[list[float]] = [waypoints[0]]
        for idx in range(1, len(waypoints) - 1):
            a = waypoints[idx - 1]
            b = waypoints[idx]
            c = waypoints[idx + 1]
            v1x, v1y = a[0] - b[0], a[1] - b[1]
            v2x, v2y = c[0] - b[0], c[1] - b[1]
            l1 = math.hypot(v1x, v1y)
            l2 = math.hypot(v2x, v2y)
            if l1 < 1.0 or l2 < 1.0:
                pts.append(b)
                continue
            d = min(radius, l1 * 0.45, l2 * 0.45)
            p_in = [b[0] + (v1x / l1) * d, b[1] + (v1y / l1) * d]
            p_out = [b[0] + (v2x / l2) * d, b[1] + (v2y / l2) * d]
            for step in range(steps_per_corner + 1):
                u = step / steps_per_corner
                inv = 1.0 - u
                pts.append(
                    [
                        inv * inv * p_in[0] + 2.0 * inv * u * b[0] + u * u * p_out[0],
                        inv * inv * p_in[1] + 2.0 * inv * u * b[1] + u * u * p_out[1],
                    ]
                )
        pts.append(waypoints[-1])
        return pts

    def _draw_arrowhead(
        self,
        p_end: list[float],
        tx: float,
        ty: float,
        col: tuple[int, int, int, int],
        arrow_len: float,
        z: float,
    ) -> None:
        tlen = math.hypot(tx, ty) or 1.0
        ux, uy = tx / tlen, ty / tlen
        px, py = -uy, ux
        tip = [p_end[0] - ux * 2.0 * z, p_end[1] - uy * 2.0 * z]
        b1 = [
            tip[0] - ux * arrow_len + px * (arrow_len * 0.55),
            tip[1] - uy * arrow_len + py * (arrow_len * 0.55),
        ]
        b2 = [
            tip[0] - ux * arrow_len - px * (arrow_len * 0.55),
            tip[1] - uy * arrow_len - py * (arrow_len * 0.55),
        ]
        dpg.draw_triangle(tip, b1, b2, color=col, fill=col, parent=self.links_layer)

    def _redraw_links(self) -> None:
        if not dpg.does_item_exist(self.links_layer):
            return
        dpg.delete_item(self.links_layer, children_only=True)
        self._link_ids.clear()
        z = self._effective_zoom
        cw = self._CARD_W * z
        ch = self._CARD_H * z
        thick = max(1.1, 2.0 * z)
        arrow_len = max(4.2, 6.2 * z)

        gutter_edges = [
            (src, dst)
            for src, dst, kind in self._visible_edges
            if kind != "cycle"
            and src in self._visible_keys
            and dst in self._visible_keys
            and self.get_node_pos(dst)[1] - self.get_node_pos(src)[1] > ch * 0.7
            and self.get_node_pos(dst)[0] < self.get_node_pos(src)[0] + cw
        ]
        gutter_edges.sort(key=lambda pair: self.get_node_pos(pair[0])[1])
        gutter_idx_map = {pair: i for i, pair in enumerate(gutter_edges)}

        cycle_edges = [
            (src, dst)
            for src, dst, kind in self._visible_edges
            if kind == "cycle" and src in self._visible_keys and dst in self._visible_keys
        ]
        cycle_idx_map = {pair: i for i, pair in enumerate(cycle_edges)}

        for src, dst, kind in self._visible_edges:
            if src not in self._visible_keys or dst not in self._visible_keys:
                continue
            x1_0, y1_0 = self.get_node_pos(src)
            x2_0, y2_0 = self.get_node_pos(dst)
            p_start = [x1_0 + cw, y1_0 + ch * 0.52]
            p_end = [x2_0, y2_0 + ch * 0.52]
            col = (
                (232, 134, 102, 235)
                if kind == "cycle"
                else (45, 212, 191, 235)
                if kind == "branch"
                else (126, 122, 112, 210)
            )
            dx = p_end[0] - p_start[0]
            dy = p_end[1] - p_start[1]

            # 1) Inter-tier forward bridge: exit right -> glide cleanly along middle gutter -> enter left
            if (src, dst) in gutter_idx_map and self._stage_gutter_y is not None:
                lane_i = gutter_idx_map[(src, dst)]
                n_lanes = max(1, len(gutter_edges))
                gy_base = self._pan_y + self._stage_gutter_y * z
                gy = gy_base + (lane_i - (n_lanes - 1) * 0.5) * 5.0 * z
                out_x = p_start[0] + (14.0 + (n_lanes - 1 - lane_i) * 7.0) * z
                in_x = p_end[0] - (16.0 + lane_i * 5.5) * z
                waypoints = [
                    p_start,
                    [out_x, p_start[1]],
                    [out_x, gy],
                    [in_x, gy],
                    [in_x, p_end[1]],
                    p_end,
                ]
                pts = self._rounded_polyline_points(waypoints, radius=7.5 * z)
                bid = dpg.draw_polyline(pts, color=col, thickness=thick, parent=self.links_layer)
                self._link_ids.append(bid)
                self._draw_arrowhead(
                    p_end,
                    p_end[0] - pts[-2][0],
                    p_end[1] - pts[-2][1],
                    col,
                    arrow_len,
                    z,
                )
                continue

            # 2) Upward repair cycle between Tier 2 check and Tier 1 setup/generator
            if self._stage_gutter_y is not None and kind == "cycle" and dy < -ch * 0.7:
                c_i = cycle_idx_map.get((src, dst), 0)
                if dx >= -8.0 * z:
                    chan_x = p_start[0] + (7.5 + c_i * 4.5) * z
                    waypoints = [
                        p_start,
                        [chan_x, p_start[1]],
                        [chan_x, p_end[1]],
                        p_end,
                    ]
                else:
                    gy_base = self._pan_y + self._stage_gutter_y * z
                    gy = gy_base + (c_i - 1) * 2.0 * z
                    chan_x = p_start[0] + (8.0 + c_i * 4.0) * z
                    in_x = p_end[0] - (10.0 + c_i * 4.0) * z
                    waypoints = [
                        p_start,
                        [chan_x, p_start[1]],
                        [chan_x, gy],
                        [in_x, gy],
                        [in_x, p_end[1]],
                        p_end,
                    ]
                pts = self._rounded_polyline_points(waypoints, radius=4.5 * z)
                bid = dpg.draw_polyline(pts, color=col, thickness=thick, parent=self.links_layer)
                self._link_ids.append(bid)
                self._draw_arrowhead(
                    p_end,
                    p_end[0] - pts[-2][0],
                    p_end[1] - pts[-2][1],
                    col,
                    arrow_len,
                    z,
                )
                continue

            # 3) Same-tier backwards cycle or horizontal Bezier link
            if kind == "cycle" or dx < -18.0 * z:
                if dy > ch * 0.5:
                    # Source sits ABOVE target (e.g. check_wa -> generate_tests): arch over middle cards
                    ctrl_y = min(p_start[1], p_end[1]) - max(18.0, 22.0 * z)
                else:
                    arc_h = max(16.0, 18.0 * z) if dy < -ch * 0.5 else max(22.0, 26.0 * z)
                    ctrl_y = max(p_start[1], p_end[1]) + arc_h
                c1 = [
                    p_start[0] + max(18.0 * z, abs(dx) * 0.14),
                    ctrl_y,
                ]
                c2 = [
                    p_end[0] - max(18.0 * z, abs(dx) * 0.14),
                    ctrl_y,
                ]
            elif src == "dump_standings" and dst == "gym_ready" and dx > self._PITCH_X * 1.5 * z:
                arch_y = p_start[1] - max(28.0, 40.0 * z)
                c1 = [p_start[0] + dx * 0.28, arch_y]
                c2 = [p_end[0] - dx * 0.28, arch_y]
            elif abs(dy) > 12.0 * z and dx > self._PITCH_X * z:
                if src in {"gym_source", "dump_solutions", "generate_solution", "fetch_statement", "detect_type", "verify_outputs"}:
                    c1 = [p_start[0] + min(dx * 0.4, 52.0 * z), p_start[1] + dy * 0.85]
                    c2 = [p_end[0] - 40.0 * z, p_end[1]]
                else:
                    c1 = [p_start[0] + 40.0 * z, p_start[1]]
                    c2 = [p_end[0] - min(dx * 0.4, 52.0 * z), p_end[1] - dy * 0.85]
            else:
                handle = max(12.0 * z, abs(dx) * 0.42)
                c1 = [p_start[0] + handle, p_start[1]]
                c2 = [p_end[0] - handle, p_end[1]]

            bid = dpg.draw_bezier_cubic(
                p_start, c1, c2, p_end, color=col, thickness=thick, parent=self.links_layer
            )
            self._link_ids.append(bid)
            self._draw_arrowhead(
                p_end,
                p_end[0] - c2[0],
                p_end[1] - c2[1],
                col,
                arrow_len,
                z,
            )

    def _pick_crisp_font(self, target_px: float) -> tuple[float, int | str | None]:
        """Select the nearest 1:1 rasterized font to eliminate bilinear downscale blur."""
        fonts = self.themes.graph_fonts or {}
        if not fonts:
            return round(max(8.0, target_px / self._global_font_scale)), None
        best_sz = min(fonts.keys(), key=lambda sz: abs(sz - target_px))
        return float(best_sz) / self._global_font_scale, fonts[best_sz]

    def _redraw_node(self, step: StepRecord) -> None:
        layer_id = self._node_ids.get(step.key)
        if layer_id is None or not dpg.does_item_exist(layer_id):
            return
        dpg.delete_item(layer_id, children_only=True)
        if step.key not in self._visible_keys:
            return

        z = self._effective_zoom
        cw = self._CARD_W * z
        ch = self._CARD_H * z
        hdr_h = float(max(16, round(25.0 * z)))
        rad = max(3.5, 6.5 * z)
        sx, sy = self.get_node_pos(step.key)
        sx_i, sy_i = float(round(sx)), float(round(sy))
        is_sel = step.key == self._selected_key
        is_hov = step.key == self._hovered_key and not is_sel

        # Subtle drop shadow
        dpg.draw_rectangle(
            [sx + 2.0 * z, sy + 2.5 * z],
            [sx + cw + 2.0 * z, sy + ch + 2.5 * z],
            color=(0, 0, 0, 0),
            fill=(8, 8, 7, 120),
            rounding=rad,
            parent=layer_id,
        )

        # Card background & header band
        body_fill = (43, 36, 32, 255) if is_sel else (34, 34, 30, 255) if is_hov else (27, 27, 24, 255)
        dpg.draw_rectangle(
            [sx, sy],
            [sx + cw, sy + ch],
            color=(0, 0, 0, 0),
            fill=body_fill,
            rounding=rad,
            parent=layer_id,
        )
        hdr_fill = _HEADER_FILL.get(step.status, _HEADER_FILL["pending"])
        dpg.draw_rectangle(
            [sx, sy],
            [sx + cw, sy + hdr_h],
            color=(0, 0, 0, 0),
            fill=hdr_fill,
            rounding=rad,
            parent=layer_id,
        )
        dpg.draw_rectangle(
            [sx, sy + hdr_h * 0.5],
            [sx + cw, sy + hdr_h],
            color=(0, 0, 0, 0),
            fill=hdr_fill,
            rounding=0.0,
            parent=layer_id,
        )

        # Card outline
        border_col = (
            PALETTE["accent_hover"]
            if is_sel
            else PALETTE["teal"]
            if is_hov
            else PALETTE["border"]
        )
        border_thick = max(1.0, (2.2 if is_sel else 1.5 if is_hov else 1.1) * z)
        dpg.draw_rectangle(
            [sx, sy],
            [sx + cw, sy + ch],
            color=border_col,
            thickness=border_thick,
            rounding=rad,
            parent=layer_id,
        )

        # Input & output pins
        pin_r = max(2.0, 3.2 * z)
        pin_col = PALETTE["accent_hover"] if is_sel else PALETTE["accent"]
        dpg.draw_circle([sx, sy + ch * 0.52], pin_r, color=pin_col, fill=pin_col, parent=layer_id)
        dpg.draw_circle(
            [sx + cw, sy + ch * 0.52],
            pin_r,
            color=PALETTE["teal"],
            fill=PALETTE["teal"],
            parent=layer_id,
        )

        # Crisp 1:1 native-size title & status text snapped to integer pixels
        pad_x = max(6.0, round(9.0 * z))
        title_target_px = 16.0 * z
        sub_target_px = 14.0 * z
        title_px, title_font = self._pick_crisp_font(title_target_px)
        sub_px, sub_font = self._pick_crisp_font(sub_target_px)
        title = _SHORT_TITLES.get(step.key, step.label)
        max_chars = max(9, int((cw - pad_x * 1.5) / max(5.0, title_target_px * 0.50)))
        if len(title) > max_chars:
            title = title[: max(1, max_chars - 2)] + ".."
        title_tid = dpg.draw_text(
            [round(sx_i + pad_x), round(sy_i + max(2.0, (hdr_h - title_target_px) * 0.45))],
            title,
            color=PALETTE["text"],
            size=title_px,
            parent=layer_id,
        )
        if title_font is not None:
            with contextlib.suppress(Exception):
                dpg.bind_item_font(title_tid, title_font)

        dot_r = max(2.4, 3.5 * z)
        st_col = STATUS_RGBA.get(step.status, PALETTE["muted"])
        row_mid_y = sy_i + hdr_h + (ch - hdr_h) * 0.5
        dpg.draw_circle(
            [round(sx_i + pad_x + dot_r), round(row_mid_y)],
            dot_r,
            color=st_col,
            fill=st_col,
            parent=layer_id,
        )
        st_text = _STATUS_LABEL.get(step.status, step.status.title())
        if step.key in {"completed_problems", "virtual_json"} and step.detail:
            frac = step.detail.split(",", 1)[0].split()[0]
            if "/" in frac:
                st_text = f"{frac} · {st_text}"
        elif step.visits > 1:
            st_text = f"{st_text} x{step.visits}"
        st_tid = dpg.draw_text(
            [round(sx_i + pad_x + dot_r * 2.5 + 4.0 * z), round(row_mid_y - sub_target_px * 0.52)],
            st_text,
            color=PALETTE["accent"] if is_sel else st_col,
            size=sub_px,
            parent=layer_id,
        )
        if sub_font is not None:
            with contextlib.suppress(Exception):
                dpg.bind_item_font(st_tid, sub_font)

    def _redraw_canvas(self) -> None:
        if not self._dirty_canvas or not dpg.does_item_exist(self.editor):
            return
        self._dirty_canvas = False
        _rx, _ry, bounds_w, bounds_h = self._canvas_bounds()
        vw = max(bounds_w, self._viewport_size[0])
        vh = max(bounds_h, self._viewport_size[1])
        self._redraw_grid(vw, vh)
        self._redraw_swimlanes()
        self._redraw_links()
        for key in self._rendered_keys:
            step = self._step_map.get(key)
            if step is not None:
                self._redraw_node(step)

    def render_flow(
        self,
        flow: ProblemFlowState,
        *,
        selected_key: str | None = None,
        force_layout: bool = False,
    ) -> None:
        self._flow = flow
        if selected_key:
            self._selected_key = selected_key

        is_overview = self._is_overview_flow(flow.steps)
        if dpg.does_item_exist(self.focus_btn):
            dpg.configure_item(self.focus_btn, show=not is_overview)

        self._active_branch = "overview" if is_overview else self._resolve_branch(flow)
        new_visible = self._compute_visible_keys(flow.steps, self._active_branch)
        vis_changed = new_visible != self._visible_keys
        self._visible_keys = new_visible
        self._step_map = {s.key: s for s in flow.steps}

        keys = tuple(s.key for s in flow.steps)
        keys_changed = keys != self._rendered_keys
        if keys_changed:
            self._clear_editor()
            self._pan_x, self._pan_y = self._DEFAULT_PAN
            positions = self._compute_layout(flow.steps)
            self._logical_pos = dict(positions)
            self._step_map = {s.key: s for s in flow.steps}
            for step in flow.steps:
                layer = dpg.add_draw_layer(
                    parent=self.editor,
                    show=step.key in self._visible_keys,
                )
                self._node_ids[step.key] = layer
            self._rendered_keys = keys
            force_layout = True

        if vis_changed or force_layout:
            if vis_changed:
                positions = self._compute_layout(flow.steps)
                self._logical_pos.update(positions)
            for key, layer_id in self._node_ids.items():
                if dpg.does_item_exist(layer_id):
                    dpg.configure_item(layer_id, show=key in self._visible_keys)

        if is_overview:
            if flow.edges:
                parsed_edges = [self._extract_edge_fields(e) for e in flow.edges]
            else:
                parsed_edges = [
                    (a.key, b.key, "next") for a, b in zip(flow.steps, flow.steps[1:])
                ]
            visible_edges = [
                (src, dst, kind)
                for src, dst, kind in parsed_edges
                if src in self._visible_keys
                and dst in self._visible_keys
                and src in self._node_ids
                and dst in self._node_ids
            ]
        else:
            visible_edges = [
                (src, dst, kind)
                for src, dst, kind in self._compute_problem_display_edges(
                    flow, self._visible_keys
                )
                if src in self._node_ids and dst in self._node_ids
            ]
        edge_sig = tuple(visible_edges)
        if edge_sig != self._edge_sig or force_layout:
            self._visible_edges = visible_edges
            self._edge_sig = edge_sig

        summary_str = f"Repair cycles: {flow.cycle_count}" if flow.cycle_count else ""
        dpg.configure_item(
            self.summary_text,
            default_value=summary_str,
            color=PALETTE["warn"] if flow.cycle_count else PALETTE["muted"],
        )
        if keys_changed or vis_changed:
            if is_overview or self._active_only:
                self.fit_to_view()
                return
            if keys_changed:
                self._graph_zoom = 1.0
                if dpg.does_item_exist(self.zoom_pct_btn):
                    dpg.configure_item(self.zoom_pct_btn, label="100%")
        self._dirty_canvas = True
        self._sync_editor_size()
        self._redraw_canvas()

    def poll_node_selection(self) -> None:
        """Process vector canvas hover, grab-to-pan, and individual entity dragging."""
        self._poll_mouse_pan()

    def node_map(self) -> dict[str, Any]:
        return dict(self._node_ids)
