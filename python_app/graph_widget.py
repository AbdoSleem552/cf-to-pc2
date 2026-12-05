from __future__ import annotations

import itertools
import tkinter as tk
from collections.abc import Callable
from typing import Any

from .dumper import ProblemFlowState, StepRecord

GRAPH_PALETTE = {
    "canvas_bg": "#0d1118",
    "card_bg": "#141923",
    "card_hover": "#1b2230",
    "border": "#262e3f",
    "border_hover": "#475569",
    "text": "#f1f5f9",
    "muted": "#64748b",
    "subtext": "#94a3b8",
    "accent": "#3b82f6",
    "success": "#10b981",
    "warn": "#f59e0b",
    "error": "#ef4444",
    "skipped": "#475569",
    "edge_next": "#334155",
    "edge_active": "#3b82f6",
    "edge_cycle": "#475569",
    "edge_cycle_active": "#f59e0b",
}

_SHORT_LABELS = {
    "fetch_statement": "Fetch",
    "save_files": "Files",
    "save_samples": "Samples",
    "download_images": "Images",
    "detect_type": "Type (AI)",
    "generate_tests": "Gen Tests",
    "dump_solutions": "Dump Sols",
    "run_ac_pc2": "Run AC",
    "verify_outputs": "Verify",
    "check_wa": "Check WA",
    "check_tle": "Check TLE",
    "check_re": "Check RE",
}

_ROW1_KEYS = {
    "fetch_statement",
    "save_files",
    "save_samples",
    "download_images",
    "detect_type",
}

_STATUS_ACCENTS = {
    "pending": (GRAPH_PALETTE["card_bg"], GRAPH_PALETTE["muted"], GRAPH_PALETTE["border"]),
    "queued": (GRAPH_PALETTE["card_bg"], GRAPH_PALETTE["muted"], GRAPH_PALETTE["border"]),
    "running": ("#152238", GRAPH_PALETTE["accent"], GRAPH_PALETTE["accent"]),
    "done": ("#10211d", GRAPH_PALETTE["success"], "#1e493b"),
    "skipped": ("#12161f", GRAPH_PALETTE["skipped"], GRAPH_PALETTE["border"]),
    "failed": ("#271519", GRAPH_PALETTE["error"], "#6b2630"),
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

        w = max(560, c.winfo_width() if c.winfo_width() > 20 else 800)
        row1 = [s for s in flow.steps if s.key in _ROW1_KEYS]
        row2 = [s for s in flow.steps if s.key not in _ROW1_KEYS]
        rows = [r for r in (row1, row2) if r]
        if not rows:
            return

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

        self._node_boxes = positions

        # Forward sequence edges
        active_edge = flow.active_edge
        for src, dst in itertools.pairwise(flow.steps):
            if src.key not in positions or dst.key not in positions:
                continue
            sx1, sy1, sx2, sy2 = positions[src.key]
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
                # Route neatly from end of row 1 down and left to start of row 2.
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

        # Feedback cycle edges (arc below row 2 back to generate_tests)
        used_cycles = {
            (str(item.get("from")), str(item.get("to")))
            for item in flow.cycle_history
        }
        cycle_edges = [e for e in flow.edges if e.get("kind") == "cycle"]
        for c_idx, edge in enumerate(cycle_edges):
            s_key = edge.get("source", "")
            t_key = edge.get("target", "")
            if s_key not in positions or t_key not in positions:
                continue
            sx1, _sy1, sx2, sy2 = positions[s_key]
            tx1, _ty1, tx2, ty2 = positions[t_key]
            sx_mid = (sx1 + sx2) / 2.0
            tx_mid = tx1 + (tx2 - tx1) * (0.35 + 0.14 * c_idx)
            arc_depth = 18 + c_idx * 12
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
                lbl = edge.get("label") or "repair"
                c.create_text(
                    (sx_mid + tx_mid) / 2.0,
                    bottom_y - 2 if triggered or c_idx == 0 else bottom_y + 6,
                    text=f"↺ {lbl}",
                    fill=col,
                    font=("Segoe UI", 7, "bold"),
                )

        # Render nodes cleanly on top of edges
        for step in flow.steps:
            if step.key in positions:
                self._draw_node(step, positions[step.key])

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
        c.create_text(
            x1 + 19,
            y1 + 13,
            text=short,
            fill=GRAPH_PALETTE["text"],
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
