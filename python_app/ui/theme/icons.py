"""Procedural SDF vector icon rasterizer and Dear PyGui texture registry builder."""

from __future__ import annotations

import math
from collections.abc import Callable

import dearpygui.dearpygui as dpg

from .palette import PALETTE, RGBA

_ICON_TEX_PX = 54


def _sd_box(
    px: float, py: float, x0: float, y0: float, x1: float, y1: float, r: float = 0.0
) -> float:
    cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    hx, hy = max(0.0, (x1 - x0) * 0.5 - r), max(0.0, (y1 - y0) * 0.5 - r)
    dx = max(abs(px - cx) - hx, 0.0)
    dy = max(abs(py - cy) - hy, 0.0)
    inner_dx = abs(px - cx) - hx
    inner_dy = abs(py - cy) - hy
    return math.hypot(dx, dy) + min(max(inner_dx, inner_dy), 0.0) - r


def _sd_seg(
    px: float, py: float, ax: float, ay: float, bx: float, by: float, r: float
) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    len2 = vx * vx + vy * vy
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / len2)) if len2 > 1e-8 else 0.0
    dx, dy = wx - t * vx, wy - t * vy
    return math.hypot(dx, dy) - r


def _sd_reset(px: float, py: float) -> float:
    dx, dy = px - 9.0, py - 9.2
    rad = math.hypot(dx, dy)
    ang = math.degrees(math.atan2(dy, dx))
    in_gap = -52.0 <= ang <= 12.0
    d_arc = 9.0 if in_gap else abs(rad - 5.2) - 0.92
    c1 = (
        math.hypot(
            px - (9.0 + 5.2 * math.cos(math.radians(-52.0))),
            py - (9.2 + 5.2 * math.sin(math.radians(-52.0))),
        )
        - 0.92
    )
    c2 = (
        math.hypot(
            px - (9.0 + 5.2 * math.cos(math.radians(12.0))),
            py - (9.2 + 5.2 * math.sin(math.radians(12.0))),
        )
        - 0.92
    )
    tip_x, tip_y = 13.6, 6.2
    a1 = _sd_seg(px, py, 10.6, 5.7, tip_x, tip_y, 0.85)
    a2 = _sd_seg(px, py, 13.3, 3.0, tip_x, tip_y, 0.85)
    return min(d_arc, c1, c2, a1, a2)


def _sd_gear(px: float, py: float) -> float:
    dx, dy = px - 9.0, py - 9.0
    rad = math.hypot(dx, dy)
    d_ring = abs(rad - 4.1) - 0.92
    sector = math.pi / 4.0
    fold_ang = (math.atan2(dy, dx) % sector) - sector * 0.5
    rx = rad * math.cos(fold_ang)
    ry = rad * math.sin(fold_ang)
    d_tooth = _sd_seg(rx, ry, 4.4, 0.0, 6.2, 0.0, 0.90)
    return min(d_ring, d_tooth)


_ICON_SDF_FUNCS: dict[str, Callable[[float, float], float]] = {
    "fullscreen": lambda x, y: min(
        _sd_seg(x, y, 2.8, 6.6, 2.8, 2.8, 0.9),
        _sd_seg(x, y, 2.8, 2.8, 6.6, 2.8, 0.9),
        _sd_seg(x, y, 11.4, 2.8, 15.2, 2.8, 0.9),
        _sd_seg(x, y, 15.2, 2.8, 15.2, 6.6, 0.9),
        _sd_seg(x, y, 2.8, 11.4, 2.8, 15.2, 0.9),
        _sd_seg(x, y, 2.8, 15.2, 6.6, 15.2, 0.9),
        _sd_seg(x, y, 11.4, 15.2, 15.2, 15.2, 0.9),
        _sd_seg(x, y, 15.2, 15.2, 15.2, 11.4, 0.9),
    ),
    "exit_fullscreen": lambda x, y: min(
        _sd_seg(x, y, 2.5, 6.2, 6.2, 6.2, 0.9),
        _sd_seg(x, y, 6.2, 6.2, 6.2, 2.5, 0.9),
        _sd_seg(x, y, 11.8, 2.5, 11.8, 6.2, 0.9),
        _sd_seg(x, y, 11.8, 6.2, 15.5, 6.2, 0.9),
        _sd_seg(x, y, 2.5, 11.8, 6.2, 11.8, 0.9),
        _sd_seg(x, y, 6.2, 11.8, 6.2, 15.5, 0.9),
        _sd_seg(x, y, 11.8, 15.5, 11.8, 11.8, 0.9),
        _sd_seg(x, y, 11.8, 11.8, 15.5, 11.8, 0.9),
    ),
    "dock_left": lambda x, y: min(
        abs(_sd_box(x, y, 2.2, 2.6, 15.8, 15.4, 1.3)) - 0.72,
        _sd_seg(x, y, 6.3, 2.8, 6.3, 15.2, 0.72),
        _sd_seg(x, y, 11.9, 6.2, 9.0, 9.0, 0.78),
        _sd_seg(x, y, 9.0, 9.0, 11.9, 11.8, 0.78),
    ),
    "dock_right": lambda x, y: min(
        abs(_sd_box(x, y, 2.2, 2.6, 15.8, 15.4, 1.3)) - 0.72,
        _sd_seg(x, y, 11.7, 2.8, 11.7, 15.2, 0.72),
        _sd_seg(x, y, 6.1, 6.2, 9.0, 9.0, 0.78),
        _sd_seg(x, y, 9.0, 9.0, 6.1, 11.8, 0.78),
    ),
    "chevron_left": lambda x, y: min(
        _sd_seg(x, y, 11.6, 3.8, 6.2, 9.0, 1.02),
        _sd_seg(x, y, 6.2, 9.0, 11.6, 14.2, 1.02),
    ),
    "chevron_right": lambda x, y: min(
        _sd_seg(x, y, 6.4, 3.8, 11.8, 9.0, 1.02),
        _sd_seg(x, y, 11.8, 9.0, 6.4, 14.2, 1.02),
    ),
    "chevron_down": lambda x, y: min(
        _sd_seg(x, y, 3.8, 6.4, 9.0, 11.8, 1.02),
        _sd_seg(x, y, 9.0, 11.8, 14.2, 6.4, 1.02),
    ),
    "chevron_up": lambda x, y: min(
        _sd_seg(x, y, 3.8, 11.6, 9.0, 6.2, 1.02),
        _sd_seg(x, y, 9.0, 6.2, 14.2, 11.6, 1.02),
    ),
    "reset": _sd_reset,
    "options": _sd_gear,
    "zoom_in": lambda x, y: min(
        _sd_seg(x, y, 3.4, 9.0, 14.6, 9.0, 1.02),
        _sd_seg(x, y, 9.0, 3.4, 9.0, 14.6, 1.02),
    ),
    "zoom_out": lambda x, y: _sd_seg(x, y, 3.4, 9.0, 14.6, 9.0, 1.02),
}


def _rasterize_sdf_icon(
    sdf_fn: Callable[[float, float], float], fg: RGBA, size: int = _ICON_TEX_PX
) -> list[float]:
    """Rasterize an anti-aliased vector SDF icon onto an RGBA float buffer."""
    r, g, b, a = (c / 255.0 for c in fg)
    scale = 18.0 / float(size)
    buf: list[float] = []
    for py in range(size):
        ny = (py + 0.5) * scale
        for px in range(size):
            nx = (px + 0.5) * scale
            dist = sdf_fn(nx, ny)
            cov = max(0.0, min(1.0, 0.5 - dist * (size / 18.0) * 0.72))
            if cov > 0.002:
                buf.extend((r, g, b, a * cov))
            else:
                buf.extend((0.0, 0.0, 0.0, 0.0))
    return buf


def build_studio_icons() -> dict[str, int | str]:
    icons: dict[str, int | str] = {}
    with dpg.texture_registry():
        for name, sdf_fn in _ICON_SDF_FUNCS.items():
            tint = (
                PALETTE["accent"]
                if name == "exit_fullscreen"
                else PALETTE["text"]
            )
            icons[name] = dpg.add_static_texture(
                width=_ICON_TEX_PX,
                height=_ICON_TEX_PX,
                default_value=_rasterize_sdf_icon(sdf_fn, tint, _ICON_TEX_PX),
            )
    return icons


__all__ = ["_ICON_TEX_PX", "build_studio_icons"]
