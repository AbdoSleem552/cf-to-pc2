from __future__ import annotations

from typing import Any


def open_settings_dialog(app: Any) -> None:
    """Switch the main window to the embedded modern Settings page (no separate popup)."""
    if hasattr(app, "show_page"):
        app.show_page("settings")
