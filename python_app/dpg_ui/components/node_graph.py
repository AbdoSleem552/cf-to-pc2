"""Interactive Dear PyGui node-editor workflow graph across all 5 problem branches."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import dearpygui.dearpygui as dpg

from ...dumper import ProblemFlowState, StepRecord
from ..theme import PALETTE, STATUS_RGBA, ThemeHandles

_NODE_POSITIONS: dict[str, tuple[float, float]] = {
    # Prepare row (top)
    "fetch_statement": (16, 16),
    "save_files": (186, 16),
    "save_samples": (356, 16),
    "download_images": (526, 16),
    "detect_type": (696, 16),
    "pdf_extract": (866, 16),
    # Standard branch row
    "generate_tests": (16, 134),
    "dump_solutions": (186, 134),
    "run_ac_pc2": (356, 134),
    "verify_outputs": (526, 134),
    "check_wa": (696, 134),
    "check_tle": (866, 134),
    "check_re": (1036, 134),
    # Scripted branch rows
    "checker_setup": (186, 250),
    "checker_test_ac": (356, 250),
    "checker_test_wrong": (526, 250),
    "interactive_setup": (186, 360),
    "interactive_test_ac": (356, 360),
    "interactive_test_wrong": (526, 360),
    "comm_setup": (186, 470),
    "comm_test_ac": (356, 470),
    "comm_test_wrong": (526, 470),
    "output_only_setup": (186, 580),
    "output_only_test_ac": (356, 580),
    "output_only_test_wrong": (526, 580),
    "finish": (1206, 250),
}

_SHORT_TITLES: dict[str, str] = {
    "fetch_statement": "Fetch Statement",
    "save_files": "Save Problem",
    "save_samples": "Save Samples",
    "download_images": "Images",
    "detect_type": "Detect Type (AI)",
    "pdf_extract": "PDF Extract (AI)",
    "generate_tests": "Gen Tests (AI)",
    "dump_solutions": "Dump Solutions",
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
    "finish": "Complete",
}


class WorkflowNodeGraph:
    """Interactive Dear PyGui `node_editor` synced to a problem's `ProblemFlowState`."""

    def __init__(
        self,
        parent: int | str,
        themes: ThemeHandles,
        *,
        on_select_step: Callable[[str], None] | None = None,
        height: int = 340,
    ) -> None:
        self.themes = themes
        self._on_select_step = on_select_step
        self._flow: ProblemFlowState | None = None
        self._selected_key: str = "detect_type"

        self._node_ids: dict[str, int | str] = {}
        self._in_attrs: dict[str, int | str] = {}
        self._out_attrs: dict[str, int | str] = {}
        self._status_btns: dict[str, int | str] = {}
        self._link_ids: list[int | str] = []
        self._rendered_keys: tuple[str, ...] = ()

        with dpg.group(parent=parent):
            with dpg.group(horizontal=True):
                self.summary_text = dpg.add_text(
                    "Pipeline Graph — click any node to inspect, run, or start from that step",
                    color=PALETTE["muted"],
                )
            self.editor = dpg.add_node_editor(
                height=height,
                minimap=True,
                minimap_location=dpg.mvNodeMiniMap_Location_BottomRight,
            )

    def _clear_editor(self) -> None:
        for link_id in self._link_ids:
            if dpg.does_item_exist(link_id):
                dpg.delete_item(link_id)
        for node_id in self._node_ids.values():
            if dpg.does_item_exist(node_id):
                dpg.delete_item(node_id)
        self._link_ids.clear()
        self._node_ids.clear()
        self._in_attrs.clear()
        self._out_attrs.clear()
        self._status_btns.clear()
        self._rendered_keys = ()

    def _compute_layout(self, steps: list[StepRecord]) -> dict[str, tuple[float, float]]:
        pos: dict[str, tuple[float, float]] = {}
        # Compact vertical rows to only branches present in `steps`
        present = {s.key for s in steps}
        row_y = 14.0
        for row_keys in (
            ("fetch_statement", "save_files", "save_samples", "download_images", "detect_type", "pdf_extract"),
            ("dump_solutions", "generate_tests", "run_ac_pc2", "verify_outputs", "check_wa", "check_tle", "check_re"),
            ("checker_setup", "checker_test_ac", "checker_test_wrong"),
            ("interactive_setup", "interactive_test_ac", "interactive_test_wrong"),
            ("comm_setup", "comm_test_ac", "comm_test_wrong"),
            ("output_only_setup", "output_only_test_ac", "output_only_test_wrong"),
        ):
            visible = [k for k in row_keys if k in present]
            if not visible:
                continue
            for idx, key in enumerate(visible):
                pos[key] = (14.0 + idx * 154.0, row_y)
            row_y += 98.0

        for step in steps:
            if step.key not in pos:
                if step.key == "finish":
                    pos["finish"] = (14.0 + 3 * 154.0, max(112.0, row_y - 98.0))
                else:
                    pos[step.key] = _NODE_POSITIONS.get(step.key, (14.0, row_y))
        return pos

    def _on_node_btn_click(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self._handle_click(user_data)

    def _handle_click(self, step_key: str) -> None:
        self._selected_key = step_key
        if self._on_select_step is not None:
            self._on_select_step(step_key)

    def render_flow(self, flow: ProblemFlowState, *, selected_key: str | None = None) -> None:
        self._flow = flow
        if selected_key:
            self._selected_key = selected_key

        keys = tuple(s.key for s in flow.steps)
        if keys != self._rendered_keys:
            self._clear_editor()
            positions = self._compute_layout(flow.steps)
            for step in flow.steps:
                title = _SHORT_TITLES.get(step.key, step.label)
                node_id = dpg.add_node(
                    parent=self.editor,
                    label=title,
                    pos=list(positions.get(step.key, (18.0, 16.0))),
                    user_data=step.key,
                )
                in_attr = dpg.add_node_attribute(
                    parent=node_id, attribute_type=dpg.mvNode_Attr_Input
                )
                out_attr = dpg.add_node_attribute(
                    parent=node_id, attribute_type=dpg.mvNode_Attr_Output
                )
                btn = dpg.add_button(
                    parent=out_attr,
                    label=f"[{step.status.upper()}]",
                    width=122,
                    user_data=step.key,
                    callback=self._on_node_btn_click,
                )
                self._node_ids[step.key] = node_id
                self._in_attrs[step.key] = in_attr
                self._out_attrs[step.key] = out_attr
                self._status_btns[step.key] = btn

            self._rendered_keys = keys

        # Rebuild edges
        for link_id in self._link_ids:
            if dpg.does_item_exist(link_id):
                dpg.delete_item(link_id)
        self._link_ids.clear()

        if flow.edges:
            for edge in flow.edges:
                src = str(edge.get("src") if isinstance(edge, dict) else getattr(edge, "src", "") or "")
                dst = str(edge.get("dst") if isinstance(edge, dict) else getattr(edge, "dst", "") or "")
                if src in self._out_attrs and dst in self._in_attrs:
                    lid = dpg.add_node_link(
                        self._out_attrs[src], self._in_attrs[dst], parent=self.editor
                    )
                    self._link_ids.append(lid)
        else:
            for a, b in zip(flow.steps, flow.steps[1:]):
                if a.key in self._out_attrs and b.key in self._in_attrs:
                    lid = dpg.add_node_link(
                        self._out_attrs[a.key], self._in_attrs[b.key], parent=self.editor
                    )
                    self._link_ids.append(lid)

        # Update node visuals & status labels
        for step in flow.steps:
            node_id = self._node_ids.get(step.key)
            btn_id = self._status_btns.get(step.key)
            if node_id is None or btn_id is None:
                continue
            theme = self.themes.node_themes.get(
                step.status, self.themes.node_themes["pending"]
            )
            dpg.bind_item_theme(node_id, theme)
            detail_preview = step.detail.replace("\n", " ")[:18] if step.detail else step.status
            marker = "> " if step.key == self._selected_key else ""
            dpg.configure_item(btn_id, label=f"{marker}{detail_preview}"[:22])

        cycle_suffix = f" | Repair cycles: {flow.cycle_count}" if flow.cycle_count else ""
        status_col = STATUS_RGBA.get(flow.overall_status, PALETTE["muted"])
        dpg.configure_item(
            self.summary_text,
            default_value=(
                f"Branch: {flow.current_step_label}{cycle_suffix}"
                f"  |  Selected node: {_SHORT_TITLES.get(self._selected_key, self._selected_key)}"
            ),
            color=status_col,
        )

    def poll_node_selection(self) -> None:
        """Sync native DPG node clicks into step selection."""
        if not dpg.does_item_exist(self.editor):
            return
        try:
            selected = dpg.get_selected_nodes(self.editor)
        except Exception:  # noqa: BLE001
            return
        if selected:
            key = dpg.get_item_user_data(selected[0])
            if isinstance(key, str) and key and key != self._selected_key:
                self._selected_key = key
                if self._on_select_step is not None:
                    self._on_select_step(key)
                if self._flow is not None:
                    self.render_flow(self._flow, selected_key=key)

    def node_map(self) -> dict[str, Any]:
        return dict(self._node_ids)
