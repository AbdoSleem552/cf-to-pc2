"""Footer notification strip, 50-item notification history drawer, and keyboard shortcuts overlay."""

from __future__ import annotations

from typing import Any

import dearpygui.dearpygui as dpg

from ...studio import StudioController
from ..theme import PALETTE, RGBA, ThemeHandles
from ..widgets import card, heading_text, toolbar_row

LEVEL_STYLE: dict[str, tuple[str, str]] = {
    "error": ("×", "error"),
    "warn": ("!", "warn"),
    "success": ("●", "success"),
    "info": ("►", "blue"),
}

SHORTCUT_ROWS: tuple[tuple[str, str], ...] = (
    ("Ctrl + 1", "Go to 1 · Import stage"),
    ("Ctrl + 2", "Go to 2 · Workbench stage"),
    ("Ctrl + 3", "Go to 3 · Export stage"),
    ("Ctrl + M", "Open AI Models & Protocols"),
    ("Ctrl + ,", "Open Preferences & Settings"),
    ("Ctrl + = / -", "Zoom UI in or out"),
    ("Ctrl + 0", "Reset UI zoom to 100%"),
    ("Ctrl + Wheel", "Zoom UI or Pipeline Node Graph"),
    ("F1", "Toggle Keyboard Shortcuts reference"),
    ("F11", "Toggle application fullscreen"),
    ("Esc", "Close open modal / exit graph fullscreen"),
)


class NotificationBar:
    """Persistent footer progress + toast bar with clickable History and Shortcuts popups."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._zoom: float = 1.0

        with (
            card(themes, kind="card", parent=parent, height=46) as self.root,
            toolbar_row(),
        ):
            with dpg.group(horizontal=True):
                self.progress_bar = dpg.add_progress_bar(
                    default_value=0.0, width=210, height=20, overlay="Ready"
                )
                self.toast_text = dpg.add_text(
                    self.default_hint_text(),
                    color=PALETTE["muted"],
                )
            with dpg.group(horizontal=True):
                self.history_btn = dpg.add_button(
                    label="History (0)",
                    callback=self.toggle_history,
                )
                dpg.bind_item_theme(self.history_btn, themes.subtle_btn)
                with dpg.tooltip(self.history_btn):
                    dpg.add_text("View last 50 studio notifications")

                self.shortcuts_btn = dpg.add_button(
                    label="F1 Shortcuts",
                    callback=self.toggle_shortcuts,
                )
                dpg.bind_item_theme(self.shortcuts_btn, themes.subtle_btn)
                with dpg.tooltip(self.shortcuts_btn):
                    dpg.add_text("Show keyboard shortcuts (F1)")

        # Floating Notification History Window
        with dpg.window(
            label="Notification History",
            show=False,
            modal=False,
            no_collapse=True,
            width=580,
            height=430,
        ) as self.history_win:
            dpg.bind_item_theme(self.history_win, themes.popup_window)
            with toolbar_row():
                heading_text("Notification History (Last 50)", themes)
                with dpg.group(horizontal=True):
                    self.clear_history_btn = dpg.add_button(
                        label="Clear",
                        callback=self._on_clear_history,
                    )
                    dpg.bind_item_theme(self.clear_history_btn, themes.secondary_btn)
                    close_h_btn = dpg.add_button(
                        label="Close",
                        callback=self.close_history,
                    )
                    dpg.bind_item_theme(close_h_btn, themes.subtle_btn)

            with card(
                themes, kind="card", height=-1, scrollable=True
            ) as self.history_feed:
                pass

        # Floating Keyboard Shortcuts Overlay Window
        with dpg.window(
            label="Keyboard Shortcuts",
            show=False,
            modal=False,
            no_collapse=True,
            no_resize=True,
            width=490,
            height=475,
        ) as self.shortcuts_win:
            dpg.bind_item_theme(self.shortcuts_win, themes.popup_window)
            with toolbar_row():
                dpg.add_text(
                    "Global navigation, zoom & modal shortcuts",
                    color=PALETTE["muted"],
                )
                close_s_btn = dpg.add_button(
                    label="Close (Esc)",
                    callback=self.close_shortcuts,
                )
                dpg.bind_item_theme(close_s_btn, themes.subtle_btn)

            with (
                card(themes, kind="card", height=-1, scrollable=True),
                dpg.table(
                    header_row=True,
                    policy=dpg.mvTable_SizingStretchProp,
                    borders_innerH=True,
                    borders_outerH=True,
                ),
            ):
                dpg.add_table_column(label="Shortcut", init_width_or_weight=0.34)
                dpg.add_table_column(label="Action", init_width_or_weight=0.66)
                for combo, desc in SHORTCUT_ROWS:
                    with dpg.table_row():
                        k_txt = dpg.add_text(combo, color=PALETTE["accent"])
                        if themes.mono_font is not None:
                            dpg.bind_item_font(k_txt, themes.mono_font)
                        dpg.add_text(desc, color=PALETTE["text"])

        self.refresh_history()

    def default_hint_text(self) -> str:
        ws_url = self.ctrl.runtime.server.ws_url
        return (
            f"Connect the Chrome extension ({ws_url}) and paste a Codeforces source in 1 · Import."
        )

    def refresh_default_hint_if_idle(self) -> None:
        if not self.ctrl.notification_history:
            dpg.configure_item(
                self.toast_text,
                default_value=self.default_hint_text(),
                color=PALETTE["muted"],
            )

    def apply_zoom(self, scale: float) -> None:
        self._zoom = scale
        dpg.configure_item(self.root, height=max(40, round(46 * scale)))
        dpg.configure_item(
            self.progress_bar,
            width=max(160, round(210 * scale)),
            height=max(16, round(20 * scale)),
        )
        if self.is_history_open:
            self.refresh_history()

    def update_progress(self, progress: float, busy_text: str) -> None:
        dpg.configure_item(
            self.progress_bar,
            default_value=max(0.0, min(1.0, progress)),
            overlay=busy_text[:28],
        )

    def show_toast(self, payload: dict[str, Any]) -> None:
        level = str(payload.get("level") or "info").lower()
        title = str(payload.get("title") or "")
        msg = str(payload.get("message") or "").replace("\n", " ")
        glyph, color_key = LEVEL_STYLE.get(level, ("●", "blue"))
        col: RGBA = PALETTE[color_key]
        dpg.configure_item(
            self.toast_text,
            default_value=f"{glyph} [{title}] {msg}"[:155],
            color=col,
        )
        self.refresh_history()

    @property
    def is_history_open(self) -> bool:
        return bool(
            dpg.does_item_exist(self.history_win)
            and dpg.get_item_configuration(self.history_win).get("show")
        )

    @property
    def is_shortcuts_open(self) -> bool:
        return bool(
            dpg.does_item_exist(self.shortcuts_win)
            and dpg.get_item_configuration(self.shortcuts_win).get("show")
        )

    def _center_window(self, win_id: int | str, base_w: int, base_h: int) -> None:
        if dpg.is_viewport_ok():
            vw = max(640, int(dpg.get_viewport_client_width() or 1280))
            vh = max(480, int(dpg.get_viewport_client_height() or 820))
        else:
            vw, vh = 1280, 820
        w = min(vw - 40, max(380, round(base_w * self._zoom)))
        h = min(vh - 40, max(260, round(base_h * self._zoom)))
        dpg.configure_item(
            win_id,
            show=True,
            width=w,
            height=h,
            pos=[max(16, (vw - w) // 2), max(16, (vh - h) // 2)],
        )

    def open_history(self) -> None:
        self.refresh_history(force_render=True)
        self._center_window(self.history_win, 580, 430)

    def close_history(self) -> None:
        dpg.configure_item(self.history_win, show=False)

    def toggle_history(self) -> None:
        if self.is_history_open:
            self.close_history()
        else:
            self.open_history()

    def open_shortcuts(self) -> None:
        self._center_window(self.shortcuts_win, 490, 475)

    def close_shortcuts(self) -> None:
        dpg.configure_item(self.shortcuts_win, show=False)

    def toggle_shortcuts(self) -> None:
        if self.is_shortcuts_open:
            self.close_shortcuts()
        else:
            self.open_shortcuts()

    def _on_clear_history(self) -> None:
        self.ctrl.clear_notifications()
        self.refresh_default_hint_if_idle()
        self.refresh_history(force_render=True)

    def refresh_history(self, *, force_render: bool = False) -> None:
        items = self.ctrl.notification_history
        dpg.configure_item(self.history_btn, label=f"History ({len(items)})")
        if not force_render and not self.is_history_open:
            return

        dpg.delete_item(self.history_feed, children_only=True)
        wrap_w = max(320, round(500 * self._zoom))
        if not items:
            dpg.add_text(
                "No notifications yet in this session.",
                parent=self.history_feed,
                color=PALETTE["muted"],
            )
            return

        for entry in reversed(items):
            glyph, col_key = LEVEL_STYLE.get(entry.level.lower(), ("●", "blue"))
            col = PALETTE[col_key]
            with card(
                self.themes,
                kind="subcard",
                parent=self.history_feed,
                auto_resize_y=True,
            ):
                with toolbar_row():
                    dpg.add_text(f"{glyph} {entry.title}", color=col)
                    dpg.add_text(entry.timestamp, color=PALETTE["subtle"])
                dpg.add_text(
                    entry.message,
                    color=PALETTE["text"],
                    wrap=wrap_w,
                )


__all__ = ["LEVEL_STYLE", "SHORTCUT_ROWS", "NotificationBar"]
