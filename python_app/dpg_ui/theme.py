"""Claude-inspired dark palette, fonts, and reusable Dear PyGui themes."""

from __future__ import annotations

import contextlib
import math
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import dearpygui.dearpygui as dpg

RGBA = tuple[int, int, int, int]

PALETTE: dict[str, RGBA] = {
    "bg": (16, 16, 15, 255),
    "sidebar": (23, 23, 21, 255),
    "header": (22, 22, 20, 255),
    "card": (26, 26, 23, 255),
    "subcard": (33, 33, 29, 255),
    "surface": (41, 41, 36, 255),
    "surface_hover": (54, 54, 48, 255),
    "border": (56, 56, 50, 255),
    "border_soft": (43, 43, 38, 255),
    "text": (242, 240, 234, 255),
    "muted": (154, 150, 140, 255),
    "subtle": (106, 104, 96, 255),
    "accent": (217, 119, 87, 255),
    "accent_hover": (232, 134, 102, 255),
    "accent_active": (196, 98, 66, 255),
    "accent_tint": (58, 39, 31, 255),
    "accent_border": (168, 92, 66, 255),
    "blue": (96, 165, 250, 255),
    "success": (16, 185, 129, 255),
    "warn": (245, 158, 11, 255),
    "error": (248, 113, 113, 255),
    "purple": (167, 139, 250, 255),
    "teal": (45, 212, 191, 255),
}

STATUS_RGBA: dict[str, RGBA] = {
    "pending": PALETTE["muted"],
    "queued": PALETTE["muted"],
    "running": PALETTE["accent"],
    "done": PALETTE["success"],
    "skipped": (108, 106, 96, 255),
    "failed": PALETTE["error"],
    "warning": PALETTE["warn"],
}

_NODE_TITLE_COLORS: dict[str, tuple[RGBA, RGBA]] = {
    "pending": ((46, 46, 41, 255), (62, 62, 55, 255)),
    "queued": ((46, 46, 41, 255), (62, 62, 55, 255)),
    "running": ((176, 86, 56, 255), (217, 119, 87, 255)),
    "done": ((24, 96, 68, 255), (16, 150, 104, 255)),
    "skipped": ((40, 40, 37, 255), (56, 56, 52, 255)),
    "failed": ((138, 42, 46, 255), (185, 62, 66, 255)),
}


@dataclass(slots=True)
class ThemeHandles:
    """Registry of shared Dear PyGui theme IDs created once per context."""

    global_theme: int | str
    primary_btn: int | str
    secondary_btn: int | str
    subtle_btn: int | str
    success_btn: int | str
    danger_btn: int | str
    nav_active: int | str
    nav_idle: int | str
    subtab_active: int | str
    subtab_idle: int | str
    card_child: int | str
    subcard_child: int | str
    hero_card: int | str
    transparent_child: int | str
    stage_host_theme: int | str
    popup_window: int | str
    pill_on: int | str
    pill_off: int | str
    node_themes: dict[str, int | str]
    node_selected_themes: dict[str, int | str]
    node_editor_theme: int | str
    link_next_theme: int | str
    link_branch_theme: int | str
    link_cycle_theme: int | str
    icon_btn: int | str
    icon_btn_active: int | str
    compact_icon_btn: int | str
    compact_icon_btn_active: int | str
    node_grid_style: int | str
    node_link_style: int | str
    node_padding_styles: tuple[int | str, ...]
    icons: dict[str, int | str]
    ui_scale: float = 1.0
    font_scale: float = 1.0
    mono_font: int | str | None = None
    heading_font: int | str | None = None
    title_font: int | str | None = None
    small_font: int | str | None = None
    default_font: int | str | None = None
    graph_fonts: dict[int, int | str] | None = None


def _run_probe_cmd(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=1.2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def detect_linux_work_area() -> tuple[int, int, int, int] | None:
    """Return `(px_w, px_h, mm_w, mm_h)` of the primary Linux monitor if queryable."""
    if not sys.platform.startswith("linux") or not shutil.which("xrandr"):
        return None
    out = _run_probe_cmd(["xrandr", "--current"])
    if not out:
        return None
    pattern = re.compile(
        r"\bconnected(?:\s+primary)?\s+(\d+)x(\d+)\+\d+\+\d+[^\n]*?\s(\d+)mm\s+x\s+(\d+)mm"
    )
    fallback: tuple[int, int, int, int] | None = None
    for line in out.splitlines():
        m = pattern.search(line)
        if not m:
            continue
        parsed = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
        if " primary " in line:
            return parsed
        if fallback is None:
            fallback = parsed
    return fallback


def detect_display_scale() -> float:
    """Detect effective UI scale factor so Linux HiDPI matches Windows sizing cleanly."""
    override = os.environ.get("CF_STUDIO_UI_SCALE", "").strip()
    if override:
        with contextlib.suppress(ValueError):
            val = float(override)
            if 0.75 <= val <= 3.0:
                return round(val, 2)

    if not sys.platform.startswith("linux"):
        return 1.0

    # 1) Explicit GTK / Qt environment scale overrides
    gdk_raw = os.environ.get("GDK_SCALE", "").strip()
    if gdk_raw:
        with contextlib.suppress(ValueError):
            gdk = float(gdk_raw)
            dpi_raw = os.environ.get("GDK_DPI_SCALE", "").strip()
            gdk_dpi = float(dpi_raw) if dpi_raw else 1.0
            comb = gdk * gdk_dpi
            if abs(comb - 1.0) >= 0.08:
                return round(min(2.5, max(0.75, comb)), 2)

    for qt_var in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS"):
        qt_raw = os.environ.get(qt_var, "").strip()
        if qt_raw:
            m = re.search(r"(\d+(?:\.\d+)?)", qt_raw)
            if m:
                val = float(m.group(1))
                if val >= 1.1:
                    return round(min(2.5, val), 2)

    # 2) X11 Xft.dpi resource (set by GNOME, KDE, XFCE, and XWayland)
    if shutil.which("xrdb"):
        xrdb_out = _run_probe_cmd(["xrdb", "-query"])
        m_dpi = re.search(r"Xft\.dpi:\s*(\d+(?:\.\d+)?)", xrdb_out)
        if m_dpi:
            dpi_val = float(m_dpi.group(1))
            if dpi_val >= 106.0:
                return round(min(2.5, max(1.0, round((dpi_val / 96.0) * 20.0) / 20.0)), 2)

    # 3) GNOME text-scaling-factor (pure Wayland or when Xft.dpi is absent/96)
    if shutil.which("gsettings"):
        gs = _run_probe_cmd(
            ["gsettings", "get", "org.gnome.desktop.interface", "text-scaling-factor"]
        ).strip()
        with contextlib.suppress(ValueError):
            factor = float(gs)
            if factor >= 1.08:
                return round(min(2.25, factor), 2)

    # 4) KDE Plasma KScreen ScaleFactor
    kde_cfg = Path.home() / ".config" / "kdeglobals"
    if kde_cfg.is_file():
        with contextlib.suppress(OSError):
            for line in kde_cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith("ScaleFactor="):
                    with contextlib.suppress(ValueError):
                        val = float(line.split("=", 1)[1].strip())
                        if val >= 1.08:
                            return round(min(2.5, val), 2)

    # 5) Physical monitor DPI / high-resolution heuristic via xrandr
    mon = detect_linux_work_area()
    if mon is not None:
        px_w, px_h, mm_w, _mm_h = mon
        if mm_w >= 150 and px_w >= 1280:
            phys_dpi = px_w / (mm_w / 25.4)
            if phys_dpi >= 120.0:
                return round(min(2.25, max(1.0, round((phys_dpi / 96.0) * 4.0) / 4.0)), 2)
        elif px_w >= 2400 and px_h >= 1350:
            return 1.5

    return 1.0


def _make_button_theme(
    bg: RGBA,
    hover: RGBA,
    active: RGBA,
    text_col: RGBA | None = None,
    *,
    border_col: RGBA | None = None,
    pad_x: int = 12,
    pad_y: int = 6,
    rounding: int = 6,
) -> int | str:
    with dpg.theme() as theme_id:
        for comp in (dpg.mvButton, dpg.mvImageButton):
            with dpg.theme_component(comp):
                dpg.add_theme_color(dpg.mvThemeCol_Button, bg, category=dpg.mvThemeCat_Core)
                dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, hover, category=dpg.mvThemeCat_Core)
                dpg.add_theme_color(dpg.mvThemeCol_ButtonActive, active, category=dpg.mvThemeCat_Core)
                dpg.add_theme_style(dpg.mvStyleVar_FrameRounding, rounding, category=dpg.mvThemeCat_Core)
                dpg.add_theme_style(dpg.mvStyleVar_FramePadding, pad_x, pad_y, category=dpg.mvThemeCat_Core)
                if border_col is not None:
                    dpg.add_theme_color(dpg.mvThemeCol_Border, border_col, category=dpg.mvThemeCat_Core)
                    dpg.add_theme_style(dpg.mvStyleVar_FrameBorderSize, 1, category=dpg.mvThemeCat_Core)
                else:
                    dpg.add_theme_style(dpg.mvStyleVar_FrameBorderSize, 0, category=dpg.mvThemeCat_Core)
                if text_col is not None:
                    dpg.add_theme_color(dpg.mvThemeCol_Text, text_col, category=dpg.mvThemeCat_Core)
    return theme_id


_ICON_TEX_PX = 54


def _sd_box(px: float, py: float, x0: float, y0: float, x1: float, y1: float, r: float = 0.0) -> float:
    cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    hx, hy = max(0.0, (x1 - x0) * 0.5 - r), max(0.0, (y1 - y0) * 0.5 - r)
    dx = max(abs(px - cx) - hx, 0.0)
    dy = max(abs(py - cy) - hy, 0.0)
    inner_dx = abs(px - cx) - hx
    inner_dy = abs(py - cy) - hy
    return math.hypot(dx, dy) + min(max(inner_dx, inner_dy), 0.0) - r


def _sd_seg(px: float, py: float, ax: float, ay: float, bx: float, by: float, r: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    len2 = vx * vx + vy * vy
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / len2)) if len2 > 1e-8 else 0.0
    dx, dy = wx - t * vx, wy - t * vy
    return math.hypot(dx, dy) - r


def _sd_reset(px: float, py: float) -> float:
    dx, dy = px - 9.0, py - 9.2
    rad = math.hypot(dx, dy)
    ang = math.degrees(math.atan2(dy, dx))  # -180..180, -45 is top-right
    in_gap = -52.0 <= ang <= 12.0
    d_arc = 9.0 if in_gap else abs(rad - 5.2) - 0.92
    # Crisp round end caps on the open arc + directional arrowhead at top-right
    c1 = math.hypot(px - (9.0 + 5.2 * math.cos(math.radians(-52.0))), py - (9.2 + 5.2 * math.sin(math.radians(-52.0)))) - 0.92
    c2 = math.hypot(px - (9.0 + 5.2 * math.cos(math.radians(12.0))), py - (9.2 + 5.2 * math.sin(math.radians(12.0)))) - 0.92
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


def _rasterize_sdf_icon(sdf_fn: Callable[[float, float], float], fg: RGBA, size: int = _ICON_TEX_PX) -> list[float]:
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


def _build_studio_icons() -> dict[str, int | str]:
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


def _resolve_font_path(candidates: list[Path], fc_pattern: str) -> Path | None:
    found = next((p for p in candidates if p.is_file()), None)
    if found is not None:
        return found
    if shutil.which("fc-match"):
        out = _run_probe_cmd(["fc-match", "-f", "%{file}\n", fc_pattern]).strip()
        if out:
            cand = Path(out.splitlines()[0].strip())
            if cand.is_file():
                return cand
    return None


def _load_fonts(base_scale: float = 1.0) -> tuple[
    int | str | None,
    int | str | None,
    int | str | None,
    int | str | None,
    int | str | None,
    dict[int, int | str],
    float,
]:
    sans_candidates = [
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"),
        Path("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"),
        Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
        Path("/System/Library/Fonts/SFNS.ttf"),
    ]
    mono_candidates = [
        Path(r"C:\Windows\Fonts\CascadiaMono.ttf"),
        Path(r"C:\Windows\Fonts\consola.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"),
        Path("/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf"),
        Path("/usr/share/fonts/TTF/DejaVuSansMono.ttf"),
    ]
    sans_path = _resolve_font_path(sans_candidates, "sans")
    mono_path = _resolve_font_path(mono_candidates, "monospace")
    if sans_path is None and mono_path is None:
        return None, None, None, None, None, {}, 1.0

    sc = max(0.75, min(2.5, float(base_scale)))
    default_font: int | str | None = None
    heading_font: int | str | None = None
    title_font: int | str | None = None
    small_font: int | str | None = None
    mono_font: int | str | None = None
    graph_fonts: dict[int, int | str] = {}
    try:
        with dpg.font_registry():
            if sans_path is not None:
                default_font = dpg.add_font(str(sans_path), max(10, round(16 * sc)))
                dpg.bind_font(default_font)
                heading_font = dpg.add_font(str(sans_path), max(12, round(19 * sc)))
                title_font = dpg.add_font(str(sans_path), max(14, round(22 * sc)))
                small_font = dpg.add_font(str(sans_path), max(9, round(14 * sc)))
                for px in (10, 12, 14, 16, 18, 20, 22, 24, 28, 32, 36):
                    graph_fonts[px] = dpg.add_font(str(sans_path), px)
            if mono_path is not None:
                mono_font = dpg.add_font(str(mono_path), max(10, round(15 * sc)))
    except Exception:  # noqa: BLE001
        return None, None, None, None, None, {}, 1.0
    return heading_font, mono_font, title_font, small_font, default_font, graph_fonts, sc


def build_studio_themes(
    *, load_fonts: bool = True, ui_scale: float = 1.0
) -> ThemeHandles:
    """Create and bind the global Claude dark theme and semantic sub-themes."""
    sc = max(0.75, min(2.5, float(ui_scale)))

    def _s(px: float, *, minimum: int = 1) -> int:
        return max(minimum, round(px * sc))

    (
        heading_font,
        mono_font,
        title_font,
        small_font,
        default_font,
        graph_fonts,
        font_scale,
    ) = _load_fonts(sc) if load_fonts else (None, None, None, None, None, {}, 1.0)

    with dpg.theme() as global_theme, dpg.theme_component(dpg.mvAll):
        dpg.add_theme_color(dpg.mvThemeCol_WindowBg, PALETTE["bg"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, PALETTE["bg"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_PopupBg, PALETTE["subcard"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["border"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Separator, PALETTE["border_soft"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Text, PALETTE["text"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TextDisabled, PALETTE["muted"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_FrameBg, PALETTE["surface"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_FrameBgHovered, PALETTE["surface_hover"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_FrameBgActive, (64, 64, 56, 255), category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TitleBg, PALETTE["header"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TitleBgActive, PALETTE["header"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Tab, PALETTE["card"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TabHovered, PALETTE["surface_hover"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TabActive, PALETTE["accent_tint"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Button, PALETTE["surface"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, PALETTE["surface_hover"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_ButtonActive, (68, 68, 60, 255), category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_CheckMark, PALETTE["accent"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Header, PALETTE["accent_tint"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_HeaderHovered, (74, 52, 42, 255), category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_HeaderActive, PALETTE["accent"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TableHeaderBg, PALETTE["subcard"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TableRowBg, (23, 23, 21, 255), category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TableRowBgAlt, (29, 29, 26, 255), category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_TableBorderLight, PALETTE["border_soft"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_PlotHistogram, PALETTE["accent"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_ScrollbarBg, PALETTE["bg"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_ScrollbarGrab, PALETTE["border"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, _s(10), _s(8), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_FramePadding, _s(10), _s(6), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ItemSpacing, _s(8), _s(8), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_CellPadding, _s(10), _s(7), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, _s(10), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_FrameRounding, _s(6), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_FrameBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_PopupRounding, _s(8), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_TabRounding, _s(6), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ScrollbarSize, _s(9, minimum=6), category=dpg.mvThemeCat_Core)

    dpg.bind_theme(global_theme)

    with dpg.theme() as card_child, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, PALETTE["card"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["border"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, _s(10), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, _s(16), _s(13), category=dpg.mvThemeCat_Core)

    with dpg.theme() as subcard_child, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, PALETTE["subcard"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["border_soft"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, _s(8), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, _s(14), _s(11), category=dpg.mvThemeCat_Core)

    with dpg.theme() as hero_card, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, (36, 30, 27, 255), category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["accent_border"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, _s(10), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, _s(16), _s(12), category=dpg.mvThemeCat_Core)

    with dpg.theme() as transparent_child, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, (0, 0, 0, 0), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 0, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 0, 0, category=dpg.mvThemeCat_Core)

    with dpg.theme() as stage_host_theme, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, PALETTE["bg"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 0, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, _s(2), _s(2), category=dpg.mvThemeCat_Core)

    with dpg.theme() as popup_window, dpg.theme_component(dpg.mvWindowAppItem):
        dpg.add_theme_color(dpg.mvThemeCol_WindowBg, PALETTE["subcard"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["accent_border"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowRounding, _s(8), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, _s(12), _s(10), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ItemSpacing, _s(8), _s(7), category=dpg.mvThemeCat_Core)

    node_themes: dict[str, int | str] = {}
    node_selected_themes: dict[str, int | str] = {}
    node_padding_styles: list[int | str] = []
    for status_key, (title_col, title_hover) in _NODE_TITLE_COLORS.items():
        with dpg.theme() as n_theme:
            with dpg.theme_component(dpg.mvNode):
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackground, PALETTE["card"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackgroundHovered, PALETTE["surface"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackgroundSelected, (48, 42, 36, 255), category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeOutline, PALETTE["border"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBar, title_col, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBarHovered, title_hover, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBarSelected, title_hover, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_Pin, PALETTE["accent"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_PinHovered, PALETTE["teal"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_style(dpg.mvNodeStyleVar_NodeCornerRounding, 7.0, category=dpg.mvThemeCat_Nodes)
                node_padding_styles.append(
                    dpg.add_theme_style(dpg.mvNodeStyleVar_NodePadding, 7.0, 5.0, category=dpg.mvThemeCat_Nodes)
                )
                dpg.add_theme_style(dpg.mvNodeStyleVar_NodeBorderThickness, 1.3, category=dpg.mvThemeCat_Nodes)
            node_themes[status_key] = n_theme

        with dpg.theme() as n_sel_theme:
            with dpg.theme_component(dpg.mvNode):
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackground, (44, 37, 33, 255), category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackgroundHovered, (54, 44, 38, 255), category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackgroundSelected, (54, 44, 38, 255), category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeOutline, PALETTE["accent_hover"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBar, title_hover, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBarHovered, title_hover, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBarSelected, title_hover, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_Pin, PALETTE["accent_hover"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_PinHovered, PALETTE["teal"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_style(dpg.mvNodeStyleVar_NodeCornerRounding, 7.0, category=dpg.mvThemeCat_Nodes)
                node_padding_styles.append(
                    dpg.add_theme_style(dpg.mvNodeStyleVar_NodePadding, 7.0, 5.0, category=dpg.mvThemeCat_Nodes)
                )
                dpg.add_theme_style(dpg.mvNodeStyleVar_NodeBorderThickness, 2.4, category=dpg.mvThemeCat_Nodes)
            node_selected_themes[status_key] = n_sel_theme

    with dpg.theme() as node_editor_theme, dpg.theme_component(dpg.mvNodeEditor):
        dpg.add_theme_color(dpg.mvNodeCol_GridBackground, (19, 19, 17, 255), category=dpg.mvThemeCat_Nodes)
        dpg.add_theme_color(dpg.mvNodeCol_GridLine, (30, 30, 27, 255), category=dpg.mvThemeCat_Nodes)
        dpg.add_theme_color(dpg.mvNodesCol_GridLinePrimary, (44, 44, 39, 255), category=dpg.mvThemeCat_Nodes)
        # Keep empty-canvas LMB drag free of visible marquee boxes during canvas grab pan
        dpg.add_theme_color(dpg.mvNodeCol_BoxSelector, (0, 0, 0, 0), category=dpg.mvThemeCat_Nodes)
        dpg.add_theme_color(dpg.mvNodeCol_BoxSelectorOutline, (0, 0, 0, 0), category=dpg.mvThemeCat_Nodes)
        dpg.add_theme_color(dpg.mvNodesCol_MiniMapBackground, (24, 24, 21, 225), category=dpg.mvThemeCat_Nodes)
        dpg.add_theme_color(dpg.mvNodesCol_MiniMapOutline, PALETTE["border"], category=dpg.mvThemeCat_Nodes)
        dpg.add_theme_color(dpg.mvNodesCol_MiniMapNodeBackground, (62, 62, 55, 255), category=dpg.mvThemeCat_Nodes)
        dpg.add_theme_color(dpg.mvNodesCol_MiniMapNodeBackgroundSelected, PALETTE["accent"], category=dpg.mvThemeCat_Nodes)
        dpg.add_theme_color(dpg.mvNodesCol_MiniMapLink, (120, 118, 108, 200), category=dpg.mvThemeCat_Nodes)
        node_grid_style = dpg.add_theme_style(dpg.mvNodeStyleVar_GridSpacing, 24.0, category=dpg.mvThemeCat_Nodes)
        node_link_style = dpg.add_theme_style(dpg.mvNodeStyleVar_LinkThickness, 2.4, category=dpg.mvThemeCat_Nodes)

    def _make_link_theme(col: RGBA) -> int | str:
        with dpg.theme() as l_th, dpg.theme_component(dpg.mvNodeLink):
            dpg.add_theme_color(dpg.mvNodeCol_Link, col, category=dpg.mvThemeCat_Nodes)
            dpg.add_theme_color(dpg.mvNodeCol_LinkHovered, PALETTE["accent_hover"], category=dpg.mvThemeCat_Nodes)
            dpg.add_theme_color(dpg.mvNodeCol_LinkSelected, PALETTE["text"], category=dpg.mvThemeCat_Nodes)
        return l_th

    return ThemeHandles(
        global_theme=global_theme,
        primary_btn=_make_button_theme(PALETTE["accent"], PALETTE["accent_hover"], PALETTE["accent_active"], (255, 255, 255, 255), pad_x=_s(12), pad_y=_s(6), rounding=_s(6)),
        secondary_btn=_make_button_theme(PALETTE["surface"], PALETTE["surface_hover"], (68, 68, 60, 255), border_col=PALETTE["border"], pad_x=_s(12), pad_y=_s(6), rounding=_s(6)),
        subtle_btn=_make_button_theme(PALETTE["subcard"], PALETTE["surface"], PALETTE["surface_hover"], PALETTE["muted"], pad_x=_s(10), pad_y=_s(5), rounding=_s(6)),
        success_btn=_make_button_theme((22, 110, 78, 255), (24, 138, 96, 255), (16, 92, 65, 255), (255, 255, 255, 255), pad_x=_s(12), pad_y=_s(6), rounding=_s(6)),
        danger_btn=_make_button_theme((136, 42, 46, 255), (172, 54, 60, 255), (112, 34, 38, 255), (255, 255, 255, 255), pad_x=_s(12), pad_y=_s(6), rounding=_s(6)),
        nav_active=_make_button_theme(PALETTE["accent_tint"], (74, 48, 38, 255), PALETTE["accent_active"], PALETTE["accent"], border_col=PALETTE["accent_border"], pad_x=_s(14), pad_y=_s(7), rounding=_s(8)),
        nav_idle=_make_button_theme((26, 26, 23, 255), PALETTE["surface"], PALETTE["surface_hover"], PALETTE["muted"], pad_x=_s(14), pad_y=_s(7), rounding=_s(8)),
        subtab_active=_make_button_theme(PALETTE["accent_tint"], (74, 48, 38, 255), PALETTE["accent_active"], PALETTE["text"], border_col=PALETTE["accent_border"], pad_x=_s(13), pad_y=_s(7), rounding=_s(8)),
        subtab_idle=_make_button_theme(PALETTE["subcard"], PALETTE["surface"], PALETTE["surface_hover"], PALETTE["muted"], border_col=PALETTE["border_soft"], pad_x=_s(13), pad_y=_s(7), rounding=_s(8)),
        card_child=card_child,
        subcard_child=subcard_child,
        hero_card=hero_card,
        transparent_child=transparent_child,
        stage_host_theme=stage_host_theme,
        popup_window=popup_window,
        pill_on=_make_button_theme((20, 68, 50, 255), (25, 86, 62, 255), (20, 68, 50, 255), PALETTE["success"], border_col=(36, 118, 86, 255), pad_x=_s(10), pad_y=_s(5), rounding=_s(12)),
        pill_off=_make_button_theme((34, 34, 30, 255), (46, 46, 41, 255), (34, 34, 30, 255), PALETTE["muted"], border_col=PALETTE["border_soft"], pad_x=_s(10), pad_y=_s(5), rounding=_s(12)),
        node_themes=node_themes,
        node_selected_themes=node_selected_themes,
        node_editor_theme=node_editor_theme,
        link_next_theme=_make_link_theme((126, 122, 112, 220)),
        link_branch_theme=_make_link_theme((45, 212, 191, 235)),
        link_cycle_theme=_make_link_theme((232, 134, 102, 245)),
        icon_btn=_make_button_theme(PALETTE["surface"], PALETTE["surface_hover"], (68, 68, 60, 255), border_col=PALETTE["border"], pad_x=_s(6), pad_y=_s(6), rounding=_s(6)),
        icon_btn_active=_make_button_theme(PALETTE["accent_tint"], (74, 48, 38, 255), PALETTE["accent_active"], PALETTE["accent"], border_col=PALETTE["accent_border"], pad_x=_s(6), pad_y=_s(6), rounding=_s(6)),
        compact_icon_btn=_make_button_theme(PALETTE["surface"], PALETTE["surface_hover"], (68, 68, 60, 255), border_col=PALETTE["border"], pad_x=_s(5), pad_y=_s(5), rounding=_s(5)),
        compact_icon_btn_active=_make_button_theme(PALETTE["accent_tint"], (74, 48, 38, 255), PALETTE["accent_active"], PALETTE["accent"], border_col=PALETTE["accent_border"], pad_x=_s(5), pad_y=_s(5), rounding=_s(5)),
        node_grid_style=node_grid_style,
        node_link_style=node_link_style,
        node_padding_styles=tuple(node_padding_styles),
        icons=_build_studio_icons(),
        ui_scale=sc,
        font_scale=font_scale,
        mono_font=mono_font,
        heading_font=heading_font,
        title_font=title_font,
        small_font=small_font,
        default_font=default_font,
        graph_fonts=graph_fonts,
    )


def set_graph_zoom_theme(themes: ThemeHandles, scale: float) -> None:
    """Scale node editor grid spacing, link thickness, and node padding dynamically."""
    z = max(0.5, min(1.6, float(scale)))
    dpg.set_value(themes.node_grid_style, [max(12.0, round(24.0 * z, 1)), -1.0])
    dpg.set_value(themes.node_link_style, [max(1.2, round(2.4 * z, 1)), -1.0])
    pad_x = max(3.0, round(7.0 * z, 1))
    pad_y = max(2.0, round(5.0 * z, 1))
    for pad_style in themes.node_padding_styles:
        dpg.set_value(pad_style, [pad_x, pad_y])
