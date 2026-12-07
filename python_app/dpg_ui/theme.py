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
    mono_font: int | str | None = None
    heading_font: int | str | None = None
    title_font: int | str | None = None
    small_font: int | str | None = None
    default_font: int | str | None = None
    graph_fonts: dict[int, int | str] | None = None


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


def _rasterize_icon(rows: tuple[str, ...], fg: RGBA) -> list[float]:
    """Convert an 18x18 ASCII mask (`#` = foreground, `.` = subtle, space = empty) into RGBA floats."""
    h = len(rows)
    w = len(rows[0]) if rows else 18
    r, g, b, a = (c / 255.0 for c in fg)
    buf: list[float] = []
    for y in range(h):
        line = rows[y]
        for x in range(w):
            ch = line[x] if x < len(line) else " "
            if ch == "#":
                buf.extend((r, g, b, a))
            elif ch == "+":
                buf.extend((r, g, b, a * 0.55))
            else:
                buf.extend((0.0, 0.0, 0.0, 0.0))
    return buf


_ICON_MASKS: dict[str, tuple[str, ...]] = {
    "fullscreen": (
        "                  ",
        "  ######  ######  ",
        "  ######  ######  ",
        "  ##          ##  ",
        "  ##          ##  ",
        "  ##          ##  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "  ##          ##  ",
        "  ##          ##  ",
        "  ##          ##  ",
        "  ######  ######  ",
        "  ######  ######  ",
        "                  ",
    ),
    "exit_fullscreen": (
        "                  ",
        "                  ",
        "      ##  ##      ",
        "      ##  ##      ",
        "  ######  ######  ",
        "  ######  ######  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "  ######  ######  ",
        "  ######  ######  ",
        "      ##  ##      ",
        "      ##  ##      ",
        "                  ",
        "                  ",
    ),
    "dock_left": (
        "                  ",
        "  ##############  ",
        "  ##  ##      ##  ",
        "  ##  ##  ##  ##  ",
        "  ##  ## ###  ##  ",
        "  ##  #####   ##  ",
        "  ##  ## ###  ##  ",
        "  ##  ##  ##  ##  ",
        "  ##  ##      ##  ",
        "  ##  ##      ##  ",
        "  ##  ##  ##  ##  ",
        "  ##  ## ###  ##  ",
        "  ##  #####   ##  ",
        "  ##  ## ###  ##  ",
        "  ##  ##      ##  ",
        "  ##############  ",
        "                  ",
        "                  ",
    ),
    "dock_right": (
        "                  ",
        "  ##############  ",
        "  ##      ##  ##  ",
        "  ##  ##  ##  ##  ",
        "  ##  ### ##  ##  ",
        "  ##   #####  ##  ",
        "  ##  ### ##  ##  ",
        "  ##  ##  ##  ##  ",
        "  ##      ##  ##  ",
        "  ##      ##  ##  ",
        "  ##  ##  ##  ##  ",
        "  ##  ### ##  ##  ",
        "  ##   #####  ##  ",
        "  ##  ### ##  ##  ",
        "  ##      ##  ##  ",
        "  ##############  ",
        "                  ",
        "                  ",
    ),
    "chevron_left": (
        "                  ",
        "          ##      ",
        "         ###      ",
        "        ###       ",
        "       ###        ",
        "      ###         ",
        "     ###          ",
        "    ###           ",
        "    ###           ",
        "     ###          ",
        "      ###         ",
        "       ###        ",
        "        ###       ",
        "         ###      ",
        "          ##      ",
        "                  ",
        "                  ",
        "                  ",
    ),
    "chevron_right": (
        "                  ",
        "      ##          ",
        "      ###         ",
        "       ###        ",
        "        ###       ",
        "         ###      ",
        "          ###     ",
        "           ###    ",
        "           ###    ",
        "          ###     ",
        "         ###      ",
        "        ###       ",
        "       ###        ",
        "      ###         ",
        "      ##          ",
        "                  ",
        "                  ",
        "                  ",
    ),
    "chevron_down": (
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "  ##          ##  ",
        "  ###        ###  ",
        "   ###      ###   ",
        "    ###    ###    ",
        "     ###  ###     ",
        "      ######      ",
        "       ####       ",
        "        ##        ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
    ),
    "chevron_up": (
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "        ##        ",
        "       ####       ",
        "      ######      ",
        "     ###  ###     ",
        "    ###    ###    ",
        "   ###      ###   ",
        "  ###        ###  ",
        "  ##          ##  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
    ),
    "reset": (
        "                  ",
        "        ##        ",
        "        ##        ",
        "     ########     ",
        "    ##  ##  ##    ",
        "   ##        ##   ",
        "   ##        ##   ",
        "   ##        ##   ",
        "  ####  ##  ####  ",
        "   ##        ##   ",
        "   ##        ##   ",
        "   ##        ##   ",
        "    ##  ##  ##    ",
        "     ########     ",
        "        ##        ",
        "        ##        ",
        "                  ",
        "                  ",
    ),
    "zoom_in": (
        "                  ",
        "                  ",
        "        ##        ",
        "        ##        ",
        "        ##        ",
        "        ##        ",
        "        ##        ",
        "        ##        ",
        "  ##############  ",
        "  ##############  ",
        "        ##        ",
        "        ##        ",
        "        ##        ",
        "        ##        ",
        "        ##        ",
        "        ##        ",
        "                  ",
        "                  ",
    ),
    "zoom_out": (
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "  ##############  ",
        "  ##############  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
        "                  ",
    ),
}


def _build_studio_icons() -> dict[str, int | str]:
    icons: dict[str, int | str] = {}
    with dpg.texture_registry():
        for name, mask in _ICON_MASKS.items():
            tint = (
                PALETTE["accent"]
                if name == "exit_fullscreen"
                else PALETTE["text"]
            )
            icons[name] = dpg.add_static_texture(
                width=18,
                height=18,
                default_value=_rasterize_icon(mask, tint),
            )
    return icons


def _load_fonts() -> tuple[
    int | str | None,
    int | str | None,
    int | str | None,
    int | str | None,
    int | str | None,
    dict[int, int | str],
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
        return None, None, None, None, None, {}

    default_font: int | str | None = None
    heading_font: int | str | None = None
    title_font: int | str | None = None
    small_font: int | str | None = None
    mono_font: int | str | None = None
    graph_fonts: dict[int, int | str] = {}
    try:
        with dpg.font_registry():
            if sans_path is not None:
                default_font = dpg.add_font(str(sans_path), 16)
                dpg.bind_font(default_font)
                heading_font = dpg.add_font(str(sans_path), 19)
                title_font = dpg.add_font(str(sans_path), 22)
                small_font = dpg.add_font(str(sans_path), 14)
                graph_fonts = {
                    10: dpg.add_font(str(sans_path), 10),
                    12: dpg.add_font(str(sans_path), 12),
                    14: small_font,
                    16: default_font,
                    19: heading_font,
                    22: title_font,
                }
            if mono_path is not None:
                mono_font = dpg.add_font(str(mono_path), 15)
    except Exception:  # noqa: BLE001
        return None, None, None, None, None, {}
    return heading_font, mono_font, title_font, small_font, default_font, graph_fonts


def build_studio_themes(*, load_fonts: bool = True) -> ThemeHandles:
    """Create and bind the global Claude dark theme and semantic sub-themes."""
    (
        heading_font,
        mono_font,
        title_font,
        small_font,
        default_font,
        graph_fonts,
    ) = _load_fonts() if load_fonts else (None, None, None, None, None, {})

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

    with dpg.theme() as popup_window, dpg.theme_component(dpg.mvWindowAppItem):
        dpg.add_theme_color(dpg.mvThemeCol_WindowBg, PALETTE["subcard"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_color(dpg.mvThemeCol_Border, PALETTE["accent_border"], category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowRounding, 8, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowBorderSize, 1, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 12, 10, category=dpg.mvThemeCat_Core)
        dpg.add_theme_style(dpg.mvStyleVar_ItemSpacing, 8, 7, category=dpg.mvThemeCat_Core)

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
        popup_window=popup_window,
        pill_on=_make_button_theme((20, 68, 50, 255), (25, 86, 62, 255), (20, 68, 50, 255), PALETTE["success"], border_col=(36, 118, 86, 255), pad_x=10, pad_y=5, rounding=12),
        pill_off=_make_button_theme((34, 34, 30, 255), (46, 46, 41, 255), (34, 34, 30, 255), PALETTE["muted"], border_col=PALETTE["border_soft"], pad_x=10, pad_y=5, rounding=12),
        node_themes=node_themes,
        node_selected_themes=node_selected_themes,
        node_editor_theme=node_editor_theme,
        link_next_theme=_make_link_theme((126, 122, 112, 220)),
        link_branch_theme=_make_link_theme((45, 212, 191, 235)),
        link_cycle_theme=_make_link_theme((232, 134, 102, 245)),
        icon_btn=_make_button_theme(PALETTE["surface"], PALETTE["surface_hover"], (68, 68, 60, 255), border_col=PALETTE["border"], pad_x=6, pad_y=6, rounding=6),
        icon_btn_active=_make_button_theme(PALETTE["accent_tint"], (74, 48, 38, 255), PALETTE["accent_active"], PALETTE["accent"], border_col=PALETTE["accent_border"], pad_x=6, pad_y=6, rounding=6),
        compact_icon_btn=_make_button_theme(PALETTE["surface"], PALETTE["surface_hover"], (68, 68, 60, 255), border_col=PALETTE["border"], pad_x=4, pad_y=4, rounding=5),
        compact_icon_btn_active=_make_button_theme(PALETTE["accent_tint"], (74, 48, 38, 255), PALETTE["accent_active"], PALETTE["accent"], border_col=PALETTE["accent_border"], pad_x=4, pad_y=4, rounding=5),
        node_grid_style=node_grid_style,
        node_link_style=node_link_style,
        node_padding_styles=tuple(node_padding_styles),
        icons=_build_studio_icons(),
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
