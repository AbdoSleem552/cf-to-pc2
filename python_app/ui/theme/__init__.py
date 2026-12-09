"""Theme package: palette, fonts, SDF icons, display scaling, and DPG themes."""

from .display import (
    _default_run_probe_cmd as _run_probe_cmd,
)
from .display import (
    detect_display_scale,
    detect_linux_work_area,
)
from .fonts import _resolve_font_path, load_studio_fonts
from .icons import _ICON_TEX_PX, build_studio_icons
from .palette import (
    BACKEND_COLORS,
    BACKEND_LABELS,
    PALETTE,
    RGBA,
    STATUS_RGBA,
)
from .themes import ThemeHandles, build_studio_themes, set_graph_zoom_theme

__all__ = [
    "BACKEND_COLORS",
    "BACKEND_LABELS",
    "PALETTE",
    "RGBA",
    "STATUS_RGBA",
    "_ICON_TEX_PX",
    "ThemeHandles",
    "_resolve_font_path",
    "_run_probe_cmd",
    "build_studio_icons",
    "build_studio_themes",
    "detect_display_scale",
    "detect_linux_work_area",
    "load_studio_fonts",
    "set_graph_zoom_theme",
]
