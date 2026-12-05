from __future__ import annotations

import itertools
import tkinter as tk
from collections.abc import Callable
from typing import Any

from ..dumper import ProblemFlowState, StepRecord

GRAPH_PALETTE = {
    "canvas_bg": "#1b1b19",
    "card_bg": "#242421",
    "card_hover": "#2f2f2b",
    "border": "#363631",
    "border_hover": "#57554d",
    "text": "#ecebe4",
    "muted": "#8e8c82",
    "subtext": "#a8a69c",
    "accent": "#d97757",
    "success": "#10b981",
    "warn": "#f59e0b",
    "error": "#f87171",
    "skipped": "#5c5a52",
    "edge_next": "#44443e",
    "edge_active": "#d97757",
    "edge_cycle": "#57554d",
    "edge_cycle_active": "#f59e0b",
}

_SHORT_LABELS = {
    "fetch_statement": "Fetch",
    "save_files": "Files",
    "save_samples": "Samples",
    "download_images": "Images",
    "detect_type": "Type (AI)",
    "pdf_extract": "PDF (AI)",
    "generate_tests": "Gen Tests",
    "dump_solutions": "Dump Sols",
    "run_ac_pc2": "Run AC",
    "verify_outputs": "Verify",
    "check_wa": "Check WA",
    "check_tle": "Check TLE",
    "check_re": "Check RE",
    "checker_setup": "Chk Gen+Val",
    "checker_test_ac": "Chk AC (42)",
    "checker_test_wrong": "Chk Wrong",
    "interactive_setup": "Int Gen+Val",
    "interactive_test_ac": "Int AC (42)",
    "interactive_test_wrong": "Int Wrong",
    "comm_setup": "Com Gen+Run",
    "comm_test_ac": "Com AC (42)",
    "comm_test_wrong": "Com Wrong",
    "output_only_setup": "Out Prep+Chk",
    "output_only_test_ac": "Out AC (42)",
    "output_only_test_wrong": "Out Wrong",
    "finish": "End",
}

_ROW1_KEYS = {
    "fetch_statement",
    "save_files",
    "save_samples",
    "download_images",
    "detect_type",
    "pdf_extract",
}

_KEY_TO_DEFAULT_LANE: dict[str, str] = {
    "generate_tests": "standard",
    "run_ac_pc2": "standard",
    "verify_outputs": "standard",
    "check_wa": "standard",
    "check_tle": "standard",
    "check_re": "standard",
    "checker_setup": "custom_checker",
    "checker_test_ac": "custom_checker",
    "checker_test_wrong": "custom_checker",
    "interactive_setup": "interactive",
    "interactive_test_ac": "interactive",
    "interactive_test_wrong": "interactive",
    "comm_setup": "communication",
    "comm_test_ac": "communication",
    "comm_test_wrong": "communication",
    "output_only_setup": "output_only",
    "output_only_test_ac": "output_only",
    "output_only_test_wrong": "output_only",
}

_LANE_META: tuple[tuple[str, str, float], ...] = (
    ("standard", "STD", 104.0),
    ("custom_checker", "CHK", 118.0),
    ("interactive", "INT", 118.0),
    ("communication", "COM", 118.0),
    ("output_only", "OUT", 118.0),
)


def _edge_attr(edge: Any, key: str, default: str = "") -> str:
    """Read an edge field uniformly whether stored as dict or dataclass."""
    if isinstance(edge, dict):
        return str(edge.get(key) or default)
    return str(getattr(edge, key, default) or default)

_STATUS_ACCENTS = {
    "pending": (GRAPH_PALETTE["card_bg"], GRAPH_PALETTE["muted"], GRAPH_PALETTE["border"]),
    "queued": (GRAPH_PALETTE["card_bg"], GRAPH_PALETTE["muted"], GRAPH_PALETTE["border"]),
    "running": ("#2f241f", GRAPH_PALETTE["accent"], GRAPH_PALETTE["accent"]),
    "done": ("#182923", GRAPH_PALETTE["success"], "#265341"),
    "skipped": ("#1e1e1c", GRAPH_PALETTE["skipped"], GRAPH_PALETTE["border"]),
    "failed": ("#2c1b1c", GRAPH_PALETTE["error"], "#733034"),
}


def _rounded_rect_points(
    x1: float, y1: float, x2: float, y2: float, r: float
) -> list[float]:
    return [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]


class PipelineGraphCanvas(tk.Frame):
    """Minimal interactive vector graph showing pipeline steps and feedback repair cycles."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_node_click: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(
            parent,
            bg=GRAPH_PALETTE["canvas_bg"],
            highlightbackground=GRAPH_PALETTE["border"],
            highlightthickness=1,
        )
        self._on_node_click = on_node_click
        self._flow: ProblemFlowState | None = None
        self._hovered_key: str | None = None
        self._node_boxes: dict[str, tuple[float, float, float, float]] = {}

        self.canvas = tk.Canvas(
            self,
            bg=GRAPH_PALETTE["canvas_bg"],
            highlightthickness=0,
            bd=0,
            height=188,
        )
        self.canvas.pack(fill="x", expand=True, padx=6, pady=(6, 0))

        self.info_lbl = tk.Label(
            self,
            text="Workflow graph ready • Click any node to run or inspect that step",
            bg=GRAPH_PALETTE["canvas_bg"],
            fg=GRAPH_PALETTE["subtext"],
            font=("Segoe UI", 8),
            anchor="w",
            padx=10,
            pady=5,
        )
        self.info_lbl.pack(fill="x")

        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<Motion>", self._on_mouse_move)
        self.canvas.bind("<Leave>", self._on_mouse_leave)
        self.canvas.bind("<Button-1>", self._on_mouse_click)

    def update_flow(self, flow: ProblemFlowState) -> None:
        self._flow = flow
        self.redraw()
        self._refresh_info_bar()

    def _refresh_info_bar(self) -> None:
        flow = self._flow
        if flow is None:
            return
        if self._hovered_key:
            step = next((s for s in flow.steps if s.key == self._hovered_key), None)
            if step is not None:
                visits = f" • runs={step.visits}" if step.visits > 0 else ""
                detail = f" • {step.detail}" if step.detail else ""
                self.info_lbl.configure(
                    text=f"{step.label} [{step.status.upper()}]{visits}{detail}",
                    fg=GRAPH_PALETTE["text"],
                )
                return

        if flow.cycle_history:
            last = flow.cycle_history[-1]
            self.info_lbl.configure(
                text=(
                    f"Cycles: {flow.cycle_count} • Last jump: "
                    f"{last.get('from')} ↺ {last.get('to')} ({last.get('reason')})"
                ),
                fg=GRAPH_PALETTE["warn"],
            )
        else:
            self.info_lbl.configure(
                text=f"Status: {flow.current_step_label or flow.overall_status} • Click a node to run its step",
                fg=GRAPH_PALETTE["subtext"],
            )

    def _hit_test(self, x: float, y: float) -> str | None:
        for key, (x1, y1, x2, y2) in self._node_boxes.items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return key
        return None

    def _on_mouse_move(self, event: tk.Event[Any]) -> None:
        hit = self._hit_test(float(event.x), float(event.y))
        if hit != self._hovered_key:
            self._hovered_key = hit
            self.canvas.configure(cursor="hand2" if hit else "")
            self.redraw()
            self._refresh_info_bar()

    def _on_mouse_leave(self, _event: tk.Event[Any]) -> None:
        if self._hovered_key is not None:
            self._hovered_key = None
            self.canvas.configure(cursor="")
            self.redraw()
            self._refresh_info_bar()

    def _on_mouse_click(self, event: tk.Event[Any]) -> None:
        hit = self._hit_test(float(event.x), float(event.y))
        if hit and self._on_node_click is not None:
            self._on_node_click(hit)

    def redraw(self) -> None:
        c = self.canvas
        c.delete("all")
        self._node_boxes.clear()

        flow = self._flow
        if flow is None or not flow.steps:
            return

        has_branches = any(_edge_attr(e, "kind") == "branch" for e in flow.edges) or any(
            (_KEY_TO_DEFAULT_LANE.get(s.key, "standard") != "standard" and s.key in _KEY_TO_DEFAULT_LANE)
            or s.key == "finish"
            for s in flow.steps
        )
        lane_count = self._count_active_lanes(flow) if has_branches else 0
        desired_h = max(210, 86 + lane_count * 68) if has_branches else 188
        try:
            current_h = int(float(str(c.cget("height"))))
        except (TypeError, ValueError):
            current_h = 188
        if current_h != desired_h:
            c.configure(height=desired_h)

        if has_branches:
            positions = self._layout_branched(flow)
            self._node_boxes = positions
            self._draw_branched_edges(flow, positions)
        else:
            positions = self._layout_linear(flow)
            if not positions:
                return
            self._node_boxes = positions
            self._draw_linear_edges(flow, positions)

        used_cycles = {
            (str(item.get("from")), str(item.get("to")))
            for item in flow.cycle_history
        }
        self._draw_cycle_edges(flow, positions, used_cycles, branched=has_branches)

        for step in flow.steps:
            if step.key in positions:
                self._draw_node(step, positions[step.key])

    def _layout_linear(
        self, flow: ProblemFlowState
    ) -> dict[str, tuple[float, float, float, float]]:
        c = self.canvas
        w = max(560, c.winfo_width() if c.winfo_width() > 20 else 800)
        row1 = [s for s in flow.steps if s.key in _ROW1_KEYS]
        row2 = [s for s in flow.steps if s.key not in _ROW1_KEYS]
        rows = [r for r in (row1, row2) if r]
        if not rows:
            return {}

        node_h = 44
        node_ys = [18, 86] if len(rows) == 2 else [52]
        pad_x = 18

        positions: dict[str, tuple[float, float, float, float]] = {}
        for row_idx, row_steps in enumerate(rows):
            n = len(row_steps)
            avail = w - 2 * pad_x
            gap = min(22, max(10, int(avail * 0.02)))
            node_w = min(116, max(72, (avail - gap * max(0, n - 1)) / max(1, n)))
            total_row_w = n * node_w + max(0, n - 1) * gap
            start_x = (w - total_row_w) / 2.0
            y1 = float(node_ys[row_idx])
            y2 = y1 + node_h
            for i, step in enumerate(row_steps):
                x1 = start_x + i * (node_w + gap)
                x2 = x1 + node_w
                positions[step.key] = (x1, y1, x2, y2)
        return positions

    def _partition_branched(
        self, flow: ProblemFlowState
    ) -> tuple[list[StepRecord], list[tuple[str, str, float, list[StepRecord]]], StepRecord | None]:
        key_lane = dict(_KEY_TO_DEFAULT_LANE)
        for edge in flow.edges:
            if _edge_attr(edge, "kind") == "branch":
                lbl = _edge_attr(edge, "label").lower()
                tgt = _edge_attr(edge, "target")
                if lbl and tgt:
                    key_lane[tgt] = lbl

        step_keys = {s.key for s in flow.steps}
        for _pass in range(len(flow.steps)):
            for edge in flow.edges:
                if _edge_attr(edge, "kind") == "next":
                    src_k = _edge_attr(edge, "source")
                    tgt_k = _edge_attr(edge, "target")
                    if src_k in key_lane and tgt_k in step_keys and tgt_k != "finish":
                        key_lane.setdefault(tgt_k, key_lane[src_k])

        trunk = [
            s for s in flow.steps if s.key not in key_lane and s.key != "finish"
        ]
        finish_step = next((s for s in flow.steps if s.key == "finish"), None)
        lanes: list[tuple[str, str, float, list[StepRecord]]] = []
        for lane_id, tag_lbl, max_w in _LANE_META:
            items = [s for s in flow.steps if key_lane.get(s.key) == lane_id]
            if items:
                lanes.append((lane_id, tag_lbl, max_w, items))
        return trunk, lanes, finish_step

    def _count_active_lanes(self, flow: ProblemFlowState) -> int:
        _t, lanes, _f = self._partition_branched(flow)
        return max(1, len(lanes))

    def _layout_branched(
        self, flow: ProblemFlowState
    ) -> dict[str, tuple[float, float, float, float]]:
        c = self.canvas
        w = float(max(680, c.winfo_width() if c.winfo_width() > 20 else 920))
        node_h = 40.0
        pad_x = 18.0
        lane_left = 56.0

        trunk, lanes, finish_step = self._partition_branched(flow)
        positions: dict[str, tuple[float, float, float, float]] = {}

        if trunk:
            n = len(trunk)
            avail = w - 2 * pad_x
            gap = min(18.0, max(6.0, avail * 0.015))
            node_w = min(110.0, max(62.0, (avail - gap * max(0, n - 1)) / n))
            total_w = n * node_w + max(0, n - 1) * gap
            start_x = (w - total_w) / 2.0
            for i, step in enumerate(trunk):
                x1 = start_x + i * (node_w + gap)
                positions[step.key] = (x1, 12.0, x1 + node_w, 12.0 + node_h)

        finish_x1 = w - pad_x
        if finish_step is not None:
            finish_w = 78.0
            finish_x2 = w - pad_x
            finish_x1 = finish_x2 - finish_w
            first_y = 72.0
            last_y = first_y + max(0, len(lanes) - 1) * 68.0
            finish_y1 = (first_y + last_y) / 2.0
            positions[finish_step.key] = (
                finish_x1,
                finish_y1,
                finish_x2,
                finish_y1 + node_h,
            )

        lane_right = (finish_x1 - 28.0) if finish_step is not None else (w - pad_x)
        lane_avail = max(320.0, lane_right - lane_left)

        for lane_idx, (_lane_id, tag_lbl, max_w, lane_steps) in enumerate(lanes):
            y1 = 72.0 + lane_idx * 68.0
            n_lane = len(lane_steps)
            gap_l = 12.0 if n_lane <= 3 else 9.0
            w_l = min(
                max_w,
                max(64.0, (lane_avail - gap_l * max(0, n_lane - 1)) / n_lane),
            )
            self._draw_lane_tag(8.0, y1 + node_h / 2.0, tag_lbl, lane_steps)
            for i, step in enumerate(lane_steps):
                x1 = lane_left + i * (w_l + gap_l)
                positions[step.key] = (x1, y1, x1 + w_l, y1 + node_h)

        return positions

    def _draw_lane_tag(
        self, x1: float, cy: float, label: str, steps: list[StepRecord]
    ) -> None:
        active = any(s.status != "skipped" for s in steps)
        fill = "#282825" if active else "#1e1e1c"
        border = "#45443e" if active else "#2e2e2a"
        fg = GRAPH_PALETTE["subtext"] if active else GRAPH_PALETTE["muted"]
        pts = _rounded_rect_points(x1, cy - 9.0, x1 + 30.0, cy + 9.0, 4.0)
        self.canvas.create_polygon(
            pts, smooth=True, fill=fill, outline=border, width=0.8
        )
        self.canvas.create_text(
            x1 + 15.0,
            cy,
            text=label,
            fill=fg,
            font=("Segoe UI", 7, "bold"),
        )

    def _draw_linear_edges(
        self,
        flow: ProblemFlowState,
        positions: dict[str, tuple[float, float, float, float]],
    ) -> None:
        c = self.canvas
        active_edge = flow.active_edge
        for src, dst in itertools.pairwise(flow.steps):
            if src.key not in positions or dst.key not in positions:
                continue
            _sx1, sy1, sx2, sy2 = positions[src.key]
            dx1, dy1, _dx2, _dy2 = positions[dst.key]
            is_act = active_edge == (src.key, dst.key)
            col = GRAPH_PALETTE["edge_active"] if is_act else GRAPH_PALETTE["edge_next"]
            lw = 2 if is_act else 1.3

            if abs(sy1 - dy1) < 5:
                cy = (sy1 + sy2) / 2.0
                c.create_line(
                    sx2 + 1,
                    cy,
                    dx1 - 2,
                    cy,
                    fill=col,
                    width=lw,
                    arrow=tk.LAST,
                    arrowshape=(6, 7, 3),
                )
            else:
                start_mx = sx2 + 2
                start_my = (sy1 + sy2) / 2.0
                mid_y = (sy2 + dy1) / 2.0
                end_mx = dx1 + (positions[dst.key][2] - dx1) / 2.0
                c.create_line(
                    [
                        start_mx,
                        start_my,
                        start_mx + 10,
                        start_my,
                        start_mx + 10,
                        mid_y,
                        end_mx,
                        mid_y,
                        end_mx,
                        dy1 - 2,
                    ],
                    fill=col,
                    width=lw,
                    arrow=tk.LAST,
                    arrowshape=(6, 7, 3),
                )

    def _draw_branched_edges(
        self,
        flow: ProblemFlowState,
        positions: dict[str, tuple[float, float, float, float]],
    ) -> None:
        c = self.canvas
        step_by_key = {s.key: s for s in flow.steps}
        active_edge = flow.active_edge
        fwd_edges = [e for e in flow.edges if _edge_attr(e, "kind") in {"next", "branch"}]

        # Draw inactive/dimmed edges first, normal next edges second, active edge last.
        def _edge_priority(edge: Any) -> int:
            pair = (_edge_attr(edge, "source"), _edge_attr(edge, "target"))
            if pair == active_edge:
                return 2
            dst_step = step_by_key.get(pair[1])
            src_step = step_by_key.get(pair[0])
            if (dst_step and dst_step.status == "skipped") or (
                src_step and src_step.status == "skipped"
            ):
                return 0
            return 1

        for edge in sorted(fwd_edges, key=_edge_priority):
            s_key = _edge_attr(edge, "source")
            t_key = _edge_attr(edge, "target")
            if s_key not in positions or t_key not in positions:
                continue
            sx1, sy1, sx2, sy2 = positions[s_key]
            dx1, dy1, _dx2, dy2 = positions[t_key]
            s_cy = (sy1 + sy2) / 2.0
            d_cy = (dy1 + dy2) / 2.0

            is_act = active_edge == (s_key, t_key)
            dst_step = step_by_key.get(t_key)
            src_step = step_by_key.get(s_key)
            is_dim = (
                (dst_step is not None and dst_step.status == "skipped")
                or (src_step is not None and src_step.status == "skipped")
            )

            if is_act:
                col = GRAPH_PALETTE["edge_active"]
                lw = 2.0
                dash: tuple[int, ...] | None = None
            elif is_dim:
                col = "#222a3a"
                lw = 1.0
                dash = (3, 3)
            else:
                col = GRAPH_PALETTE["edge_next"]
                lw = 1.3
                dash = None

            if _edge_attr(edge, "kind") == "branch":
                sx_mid = (sx1 + sx2) / 2.0
                bus_y = sy2 + 11.0
                branch_x = dx1 - 10.0
                kw: dict[str, Any] = {
                    "fill": col,
                    "width": lw,
                    "arrow": tk.LAST,
                    "arrowshape": (6, 7, 3),
                }
                if dash:
                    kw["dash"] = dash
                c.create_line(
                    [sx_mid, sy2 + 1, sx_mid, bus_y, branch_x, bus_y, branch_x, d_cy, dx1 - 2, d_cy],
                    **kw,
                )
            elif t_key == "finish":
                offset = max(-10.0, min(10.0, (s_cy - d_cy) * 0.08))
                bus_x = dx1 - 16.0
                kw_fin: dict[str, Any] = {
                    "fill": col,
                    "width": lw,
                    "arrow": tk.LAST,
                    "arrowshape": (6, 7, 3),
                }
                if dash:
                    kw_fin["dash"] = dash
                c.create_line(
                    [sx2 + 1, s_cy, bus_x, s_cy, bus_x, d_cy + offset, dx1 - 2, d_cy + offset],
                    **kw_fin,
                )
            elif abs(sy1 - dy1) < 5:
                kw_h: dict[str, Any] = {
                    "fill": col,
                    "width": lw,
                    "arrow": tk.LAST,
                    "arrowshape": (6, 7, 3),
                }
                if dash:
                    kw_h["dash"] = dash
                c.create_line([sx2 + 1, s_cy, dx1 - 2, d_cy], **kw_h)
            else:
                mid_y = (sy2 + dy1) / 2.0
                dx_mid = dx1 + (positions[t_key][2] - dx1) / 2.0
                c.create_line(
                    [sx2 + 1, s_cy, sx2 + 10, s_cy, sx2 + 10, mid_y, dx_mid, mid_y, dx_mid, dy1 - 2],
                    fill=col,
                    width=lw,
                    arrow=tk.LAST,
                    arrowshape=(6, 7, 3),
                )

    def _draw_cycle_edges(
        self,
        flow: ProblemFlowState,
        positions: dict[str, tuple[float, float, float, float]],
        used_cycles: set[tuple[str, str]],
        *,
        branched: bool,
    ) -> None:
        c = self.canvas
        active_edge = flow.active_edge
        cycle_edges = [e for e in flow.edges if _edge_attr(e, "kind") == "cycle"]
        per_target_idx: dict[str, int] = {}
        for edge in cycle_edges:
            s_key = _edge_attr(edge, "source")
            t_key = _edge_attr(edge, "target")
            if s_key not in positions or t_key not in positions:
                continue
            c_idx = per_target_idx.get(t_key, 0)
            per_target_idx[t_key] = c_idx + 1

            sx1, _sy1, sx2, sy2 = positions[s_key]
            tx1, _ty1, tx2, ty2 = positions[t_key]
            sx_mid = (sx1 + sx2) / 2.0
            tx_mid = tx1 + (tx2 - tx1) * (0.35 + 0.14 * c_idx)
            arc_depth = (12 + c_idx * 9) if branched else (18 + c_idx * 12)
            bottom_y = max(sy2, ty2) + arc_depth

            triggered = active_edge == (s_key, t_key) or (s_key, t_key) in used_cycles
            col = (
                GRAPH_PALETTE["edge_cycle_active"]
                if triggered
                else GRAPH_PALETTE["edge_cycle"]
            )
            lw = 2.0 if triggered else 1.2
            c.create_line(
                [
                    sx_mid,
                    sy2 + 1,
                    sx_mid,
                    bottom_y,
                    (sx_mid + tx_mid) / 2.0,
                    bottom_y,
                    tx_mid,
                    bottom_y,
                    tx_mid,
                    ty2 + 2,
                ],
                fill=col,
                width=lw,
                dash=(4, 3),
                smooth=True,
                arrow=tk.LAST,
                arrowshape=(6, 7, 3),
            )
            if c_idx == 0 or triggered:
                lbl = _edge_attr(edge, "label", "repair")
                c.create_text(
                    (sx_mid + tx_mid) / 2.0,
                    bottom_y - 2 if triggered or c_idx == 0 else bottom_y + 6,
                    text=f"↺ {lbl}",
                    fill=col,
                    font=("Segoe UI", 7, "bold"),
                )

    def _draw_node(
        self, step: StepRecord, coords: tuple[float, float, float, float]
    ) -> None:
        c = self.canvas
        x1, y1, x2, y2 = coords
        fill, dot_col, border_col = _STATUS_ACCENTS.get(
            step.status, _STATUS_ACCENTS["pending"]
        )
        is_warn = "warning" in step.detail.lower() and step.status == "done"
        if is_warn:
            dot_col = GRAPH_PALETTE["warn"]
            border_col = "#785315"

        if self._hovered_key == step.key:
            fill = GRAPH_PALETTE["card_hover"]
            border_col = GRAPH_PALETTE["border_hover"]

        pts = _rounded_rect_points(x1, y1, x2, y2, 7.0)
        c.create_polygon(
            pts,
            smooth=True,
            fill=fill,
            outline=border_col,
            width=1.4 if step.status == "running" or self._hovered_key == step.key else 1.0,
        )

        # Status dot + node short title
        c.create_oval(x1 + 8, y1 + 10, x1 + 14, y1 + 16, fill=dot_col, outline="")
        short = _SHORT_LABELS.get(step.key, step.label[:11])
        title_col = GRAPH_PALETTE["muted"] if step.status == "skipped" else GRAPH_PALETTE["text"]
        c.create_text(
            x1 + 19,
            y1 + 13,
            text=short,
            fill=title_col,
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )

        # Bottom micro status line inside node
        if step.status == "running":
            sub = "running..."
        elif is_warn:
            sub = "warning"
        elif step.status == "done" and step.duration_ms is not None:
            sub = f"{step.duration_ms}ms"
        elif step.status == "done":
            sub = "cached"
        elif step.status == "skipped":
            sub = "skipped"
        elif step.status == "failed":
            sub = "failed"
        else:
            sub = "pending"

        c.create_text(
            x1 + 9,
            y2 - 11,
            text=sub,
            fill=dot_col if step.status in {"running", "failed"} or is_warn else GRAPH_PALETTE["muted"],
            font=("Consolas", 7),
            anchor="w",
        )

        # Visit multiplier badge for cyclic repeats (e.g. x2)
        if step.visits > 1:
            badge_x1 = x2 - 22
            badge_y1 = y2 - 17
            c.create_rectangle(
                badge_x1,
                badge_y1,
                x2 - 5,
                y2 - 5,
                fill="#422006",
                outline=GRAPH_PALETTE["warn"],
                width=0.8,
            )
            c.create_text(
                (badge_x1 + x2 - 5) / 2.0,
                (badge_y1 + y2 - 5) / 2.0,
                text=f"×{step.visits}",
                fill=GRAPH_PALETTE["warn"],
                font=("Segoe UI", 7, "bold"),
            )
