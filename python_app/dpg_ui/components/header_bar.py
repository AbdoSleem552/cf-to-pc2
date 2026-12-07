"""Top studio header bar with segmented navigation and live status pills."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

import dearpygui.dearpygui as dpg

from ...app_state import StudioController
from ..theme import PALETTE, ThemeHandles

NavKey = Literal["import", "workbench", "export", "models", "settings"]

NAV_ITEMS: tuple[tuple[NavKey, str], ...] = (
    ("import", "1. Import"),
    ("workbench", "2. Workbench"),
    ("export", "3. Contest & Export"),
    ("models", "4. AI Models"),
    ("settings", "5. Settings"),
)


class HeaderBar:
    """Persistent studio header displaying segmented navigation, model, and bridge status."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
        *,
        on_toggle_fullscreen: Callable[[], None] | None = None,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._on_toggle_fullscreen = on_toggle_fullscreen
        self.nav_buttons: dict[NavKey, int | str] = {}

        with dpg.child_window(
            parent=parent,
            height=60,
            border=True,
            no_scrollbar=True,
            no_scroll_with_mouse=True,
        ) as self.root:
            dpg.bind_item_theme(self.root, themes.card_child)
            with dpg.group(horizontal=True):
                title = dpg.add_text("CF -> PC^2 Studio", color=PALETTE["text"])
                if themes.heading_font is not None:
                    dpg.bind_item_font(title, themes.heading_font)
                dpg.add_spacer(width=14)

                for nav_key, label in NAV_ITEMS:
                    btn = dpg.add_button(
                        label=label,
                        user_data=nav_key,
                        callback=self._on_nav_clicked,
                    )
                    self.nav_buttons[nav_key] = btn

                dpg.add_spacer(width=16)
                self.model_pill = dpg.add_button(
                    label=f"AI: {self.ctrl.selected_model_ref()}",
                    callback=self._on_model_pill_clicked,
                )
                dpg.bind_item_theme(self.model_pill, themes.secondary_btn)

                self.conn_pill = dpg.add_button(
                    label=f"Ext: waiting :{self.ctrl.runtime.server.actual_port}",
                    callback=self._on_conn_pill_clicked,
                )
                dpg.bind_item_theme(self.conn_pill, themes.pill_off)

                self.busy_text = dpg.add_text("Ready", color=PALETTE["muted"])
                if on_toggle_fullscreen is not None:
                    fs_btn = dpg.add_button(
                        label="F11",
                        callback=self._on_fullscreen_clicked,
                    )
                    dpg.bind_item_theme(fs_btn, themes.subtle_btn)

        self.refresh()

    def _on_nav_clicked(self, _sender: int | str, _app_data: Any, user_data: Any) -> None:
        if user_data == "models":
            self.ctrl.open_system_tab("models")
        elif user_data == "settings":
            self.ctrl.open_system_tab("settings")
        elif user_data in {"import", "workbench", "export"}:
            self.ctrl.set_stage(user_data)

    def _on_model_pill_clicked(self) -> None:
        self.ctrl.open_system_tab("models")

    def _on_conn_pill_clicked(self) -> None:
        self.ctrl.set_stage("import")

    def _on_fullscreen_clicked(self) -> None:
        if self._on_toggle_fullscreen is not None:
            self._on_toggle_fullscreen()

    def refresh(self) -> None:
        active_nav: NavKey = (
            "models"
            if self.ctrl.active_stage == "system" and self.ctrl.system_subtab == "models"
            else "settings"
            if self.ctrl.active_stage == "system" and self.ctrl.system_subtab == "settings"
            else self.ctrl.active_stage  # type: ignore[assignment]
        )
        for key, btn in self.nav_buttons.items():
            theme = (
                self.themes.nav_active
                if key == active_nav
                else self.themes.nav_idle
            )
            dpg.bind_item_theme(btn, theme)

        prof = self.ctrl.active_profile()
        dpg.configure_item(
            self.model_pill,
            label=f"AI: {prof.model_id} [{prof.backend}]",
        )

        if self.ctrl.extension_connected:
            dpg.configure_item(self.conn_pill, label="Extension ON")
            dpg.bind_item_theme(self.conn_pill, self.themes.pill_on)
        else:
            dpg.configure_item(
                self.conn_pill,
                label=f"Waiting :{self.ctrl.runtime.server.actual_port}",
            )
            dpg.bind_item_theme(self.conn_pill, self.themes.pill_off)

        status_col = PALETTE["accent"] if self.ctrl.busy else PALETTE["muted"]
        dpg.configure_item(
            self.busy_text,
            default_value=self.ctrl.busy_text[:48],
            color=status_col,
        )
