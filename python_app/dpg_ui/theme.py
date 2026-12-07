"""Claude-inspired dark palette, fonts, and reusable Dear PyGui themes."""

from __future__ import annotations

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
    pill_on: int | str
    pill_off: int | str
    node_themes: dict[str, int | str]
    mono_font: int | str | None = None
    heading_font: int | str | None = None
    title_font: int | str | None = None
    small_font: int | str | None = None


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
    with dpg.theme() as theme_id, dpg.theme_component(dpg.mvButton):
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


def _load_fonts() -> tuple[
    int | str | None,
    int | str | None,
    int | str | None,
    int | str | None,
]:
    sans_candidates = [
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
    ]
    mono_candidates = [
        Path(r"C:\Windows\Fonts\CascadiaMono.ttf"),
        Path(r"C:\Windows\Fonts\consola.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"),
    ]
    sans_path = next((p for p in sans_candidates if p.is_file()), None)
    mono_path = next((p for p in mono_candidates if p.is_file()), None)
    if sans_path is None and mono_path is None:
        return None, None, None, None

    heading_font: int | str | None = None
    title_font: int | str | None = None
    small_font: int | str | None = None
    mono_font: int | str | None = None
    try:
        with dpg.font_registry():
            if sans_path is not None:
                default_font = dpg.add_font(str(sans_path), 16)
                dpg.bind_font(default_font)
                heading_font = dpg.add_font(str(sans_path), 19)
                title_font = dpg.add_font(str(sans_path), 22)
                small_font = dpg.add_font(str(sans_path), 14)
            if mono_path is not None:
                mono_font = dpg.add_font(str(mono_path), 15)
    except Exception:  # noqa: BLE001
        return None, None, None, None
    return heading_font, mono_font, title_font, small_font


def build_studio_themes(*, load_fonts: bool = True) -> ThemeHandles:
    """Create and bind the global Claude dark theme and semantic sub-themes."""
    heading_font, mono_font, title_font, small_font = (
        _load_fonts() if load_fonts else (None, None, None, None)
    )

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
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 10, 8, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_FramePadding, 10, 6, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ItemSpacing, 8, 8, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_CellPadding, 10, 7, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, 10, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_FrameRounding, 6, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_FrameBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_PopupRounding, 8, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_TabRounding, 6, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ScrollbarSize, 9, category=dpg.mvThemeCat_Core)

    dpg.bind_theme(global_theme)

    with dpg.theme() as card_child, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, PALETTE["card"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["border"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, 10, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 16, 13, category=dpg.mvThemeCat_Core)

    with dpg.theme() as subcard_child, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, PALETTE["subcard"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["border_soft"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, 8, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 14, 11, category=dpg.mvThemeCat_Core)

    with dpg.theme() as hero_card, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, (36, 30, 27, 255), category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["accent_border"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, 10, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 16, 12, category=dpg.mvThemeCat_Core)

    with dpg.theme() as transparent_child, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, (0, 0, 0, 0), category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 0, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 0, 0, category=dpg.mvThemeCat_Core)

    with dpg.theme() as stage_host_theme, dpg.theme_component(dpg.mvChildWindow):
        dpg.add_theme_color(dpg.mvThemeCol_ChildBg, PALETTE["bg"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ChildBorderSize, 0, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 2, 2, category=dpg.mvThemeCat_Core)

    node_themes: dict[str, int | str] = {}
    for status_key, (title_col, title_hover) in _NODE_TITLE_COLORS.items():
        with dpg.theme() as n_theme:
            with dpg.theme_component(dpg.mvNode):
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackground, PALETTE["card"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackgroundHovered, PALETTE["surface"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeBackgroundSelected, (54, 48, 42, 255), category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_NodeOutline, PALETTE["border"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBar, title_col, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBarHovered, title_hover, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_TitleBarSelected, title_hover, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_Pin, PALETTE["accent"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_Link, (98, 96, 88, 255), category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_color(dpg.mvNodeCol_LinkHovered, PALETTE["accent"], category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_style(dpg.mvNodeStyleVar_NodeCornerRounding, 7.0, category=dpg.mvThemeCat_Nodes)
                dpg.add_theme_style(dpg.mvNodeStyleVar_NodePadding, 8.0, 6.0, category=dpg.mvThemeCat_Nodes)
            node_themes[status_key] = n_theme

    return ThemeHandles(
        global_theme=global_theme,
        primary_btn=_make_button_theme(PALETTE["accent"], PALETTE["accent_hover"], PALETTE["accent_active"], (255, 255, 255, 255)),
        secondary_btn=_make_button_theme(PALETTE["surface"], PALETTE["surface_hover"], (68, 68, 60, 255), border_col=PALETTE["border"]),
        subtle_btn=_make_button_theme(PALETTE["subcard"], PALETTE["surface"], PALETTE["surface_hover"], PALETTE["muted"], pad_x=10, pad_y=5),
        success_btn=_make_button_theme((22, 110, 78, 255), (24, 138, 96, 255), (16, 92, 65, 255), (255, 255, 255, 255)),
        danger_btn=_make_button_theme((136, 42, 46, 255), (172, 54, 60, 255), (112, 34, 38, 255), (255, 255, 255, 255)),
        nav_active=_make_button_theme(PALETTE["accent_tint"], (74, 48, 38, 255), PALETTE["accent_active"], PALETTE["accent"], border_col=PALETTE["accent_border"], pad_x=14, pad_y=7, rounding=8),
        nav_idle=_make_button_theme((26, 26, 23, 255), PALETTE["surface"], PALETTE["surface_hover"], PALETTE["muted"], pad_x=14, pad_y=7, rounding=8),
        subtab_active=_make_button_theme(PALETTE["accent_tint"], (74, 48, 38, 255), PALETTE["accent_active"], PALETTE["text"], border_col=PALETTE["accent_border"], pad_x=16, pad_y=7, rounding=8),
        subtab_idle=_make_button_theme(PALETTE["subcard"], PALETTE["surface"], PALETTE["surface_hover"], PALETTE["muted"], border_col=PALETTE["border_soft"], pad_x=16, pad_y=7, rounding=8),
        card_child=card_child,
        subcard_child=subcard_child,
        hero_card=hero_card,
        transparent_child=transparent_child,
        stage_host_theme=stage_host_theme,
        pill_on=_make_button_theme((20, 68, 50, 255), (25, 86, 62, 255), (20, 68, 50, 255), PALETTE["success"], border_col=(36, 118, 86, 255), pad_x=10, pad_y=5, rounding=12),
        pill_off=_make_button_theme((34, 34, 30, 255), (46, 46, 41, 255), (34, 34, 30, 255), PALETTE["muted"], border_col=PALETTE["border_soft"], pad_x=10, pad_y=5, rounding=12),
        node_themes=node_themes,
        mono_font=mono_font,
        heading_font=heading_font,
        title_font=title_font,
        small_font=small_font,
    )
