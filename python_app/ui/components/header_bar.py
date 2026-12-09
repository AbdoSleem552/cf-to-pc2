"""Top studio header bar with segmented navigation, status pills, and right-aligned fullscreen icon."""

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
    """Persistent studio header displaying segmented navigation, model, bridge status, and fullscreen icon."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
        *,
        on_toggle_fullscreen: Callable[[], Any] | None = None,
        on_zoom_in: Callable[[], Any] | None = None,
        on_zoom_out: Callable[[], Any] | None = None,
        on_zoom_reset: Callable[[], Any] | None = None,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._on_toggle_fullscreen = on_toggle_fullscreen
        self._on_zoom_in = on_zoom_in
        self._on_zoom_out = on_zoom_out
        self._on_zoom_reset = on_zoom_reset
        self.nav_buttons: dict[NavKey, int | str] = {}
        self.fs_btn: int | str | None = None
        self.zoom_in_btn: int | str | None = None
        self.zoom_out_btn: int | str | None = None
        self.zoom_pct_btn: int | str | None = None

        with dpg.child_window(
            parent=parent,
            height=60,
            border=True,
            no_scrollbar=True,
            no_scroll_with_mouse=True,
        ) as self.root:
            dpg.bind_item_theme(self.root, themes.card_child)
            with dpg.table(
                header_row=False,
                policy=dpg.mvTable_SizingStretchProp,
                borders_innerH=False,
                borders_outerH=False,
                borders_innerV=False,
                borders_outerV=False,
            ):
                dpg.add_table_column(init_width_or_weight=1.0)
                dpg.add_table_column(width_fixed=True)
                with dpg.table_row():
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

                    with dpg.group(horizontal=True):
                        if on_zoom_out is not None:
                            self.zoom_out_btn = dpg.add_image_button(
                                themes.icons["zoom_out"],
                                width=18,
                                height=18,
                                callback=self._on_zoom_out_clicked,
                            )
                            dpg.bind_item_theme(self.zoom_out_btn, themes.icon_btn)
                            with dpg.tooltip(self.zoom_out_btn):
                                dpg.add_text("Zoom Out (Ctrl+-)")
                        if on_zoom_reset is not None:
                            self.zoom_pct_btn = dpg.add_button(
                                label="100%",
                                callback=self._on_zoom_reset_clicked,
                            )
                            dpg.bind_item_theme(self.zoom_pct_btn, themes.subtle_btn)
                            with dpg.tooltip(self.zoom_pct_btn):
                                dpg.add_text("Reset Zoom to 100% (Ctrl+0)")
                        if on_zoom_in is not None:
                            self.zoom_in_btn = dpg.add_image_button(
                                themes.icons["zoom_in"],
                                width=18,
                                height=18,
                                callback=self._on_zoom_in_clicked,
                            )
                            dpg.bind_item_theme(self.zoom_in_btn, themes.icon_btn)
                            with dpg.tooltip(self.zoom_in_btn):
                                dpg.add_text("Zoom In (Ctrl+=)")
                        if on_toggle_fullscreen is not None:
                            self.fs_btn = dpg.add_image_button(
                                themes.icons["fullscreen"],
                                width=18,
                                height=18,
                                callback=self._on_fullscreen_clicked,
                            )
                            dpg.bind_item_theme(self.fs_btn, themes.icon_btn)
                            with dpg.tooltip(self.fs_btn):
                                dpg.add_text("Toggle App Full Screen (F11)")

        self.refresh()

    def set_zoom_scale(self, scale: float, *, display_pct: int | None = None) -> None:
        dpg.configure_item(self.root, height=max(50, round(60 * scale)))
        icon_px = max(16, round(18 * scale))
        for btn in (self.zoom_out_btn, self.zoom_in_btn, self.fs_btn):
            if btn is not None and dpg.does_item_exist(btn):
                dpg.configure_item(btn, width=icon_px, height=icon_px)
        if self.zoom_pct_btn is not None and dpg.does_item_exist(self.zoom_pct_btn):
            pct = display_pct if display_pct is not None else round(scale * 100)
            dpg.configure_item(self.zoom_pct_btn, label=f"{pct}%")

    def _on_zoom_in_clicked(self) -> None:
        if self._on_zoom_in is not None:
            self._on_zoom_in()

    def _on_zoom_out_clicked(self) -> None:
        if self._on_zoom_out is not None:
            self._on_zoom_out()

    def _on_zoom_reset_clicked(self) -> None:
        if self._on_zoom_reset is not None:
            self._on_zoom_reset()

    def set_fullscreen_state(self, is_fullscreen: bool) -> None:
        if self.fs_btn is not None and dpg.does_item_exist(self.fs_btn):
            icon_key = "exit_fullscreen" if is_fullscreen else "fullscreen"
            dpg.configure_item(self.fs_btn, texture_tag=self.themes.icons[icon_key])
            dpg.bind_item_theme(
                self.fs_btn,
                self.themes.icon_btn_active if is_fullscreen else self.themes.icon_btn,
            )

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
            if self.ctrl.active_stage == "system"
            and self.ctrl.system_subtab in {"settings", "credentials"}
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
