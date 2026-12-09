"""Top studio header bar with workflow stepper (① Import › ② Workbench › ③ Export) and utility pills."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

import dearpygui.dearpygui as dpg

from ...studio import StudioController
from ..theme import PALETTE, ThemeHandles
from ..widgets import card, heading_text, toolbar_row

NavKey = Literal["import", "workbench", "export", "models", "settings"]

WORKFLOW_STEPS: tuple[tuple[NavKey, str, str], ...] = (
    ("import", "1 · Import", "Detect a Codeforces source and select problems (Ctrl+1)"),
    ("workbench", "2 · Workbench", "Inspect pipeline DAG, statements, scripts & AI chat (Ctrl+2)"),
    ("export", "3 · Export", "Curate Problem Library and build PC^2 CDP packages (Ctrl+3)"),
)

UTILITY_ITEMS: tuple[tuple[NavKey, str, str], ...] = (
    ("models", "Models", "Configure AI models & protocols (Ctrl+M)"),
    ("settings", "Settings", "Preferences, API keys & PC^2 engine paths (Ctrl+,)"),
)


class HeaderBar:
    """Persistent studio header separating the 3-step workflow from global status & utility pages."""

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

        with (
            card(themes, kind="card", parent=parent, height=60) as self.root,
            toolbar_row(),
        ):
            # Left: Studio title + Workflow Stepper (① › ② › ③) + live busy summary
            with dpg.group(horizontal=True):
                heading_text("CF -> PC^2 Studio", themes)
                dpg.add_spacer(width=12)

                for idx, (nav_key, label, tip) in enumerate(WORKFLOW_STEPS):
                    if idx > 0:
                        dpg.add_text("›", color=PALETTE["subtle"])
                    btn = dpg.add_button(
                        label=label,
                        user_data=nav_key,
                        callback=self._on_nav_clicked,
                    )
                    self.nav_buttons[nav_key] = btn
                    with dpg.tooltip(btn):
                        dpg.add_text(tip)

                dpg.add_spacer(width=10)
                self.busy_text = dpg.add_text("Ready", color=PALETTE["muted"])

            # Right: Status pills + Models / Settings utility buttons + Zoom / Fullscreen
            with dpg.group(horizontal=True):
                self.conn_pill = dpg.add_button(
                    label="○ Extension offline",
                    callback=self._on_conn_pill_clicked,
                )
                dpg.bind_item_theme(self.conn_pill, themes.pill_off)
                with dpg.tooltip(self.conn_pill):
                    self.conn_pill_tooltip_txt = dpg.add_text("")

                self.model_pill = dpg.add_button(
                    label="AI: Gemini Web",
                    callback=self._on_model_pill_clicked,
                )
                dpg.bind_item_theme(self.model_pill, themes.secondary_btn)
                with dpg.tooltip(self.model_pill):
                    self.model_pill_tooltip_txt = dpg.add_text("")

                for nav_key, label, tip in UTILITY_ITEMS:
                    btn = dpg.add_button(
                        label=label,
                        user_data=nav_key,
                        callback=self._on_nav_clicked,
                    )
                    self.nav_buttons[nav_key] = btn
                    with dpg.tooltip(btn):
                        dpg.add_text(tip)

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

    def _on_nav_clicked(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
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
            if self.ctrl.active_stage == "system"
            and self.ctrl.system_subtab == "models"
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
        disp_name = prof.name.strip() or prof.model_id
        short_name = disp_name if len(disp_name) <= 24 else f"{disp_name[:22]}…"
        dpg.configure_item(
            self.model_pill,
            label=f"AI: {short_name}",
        )
        dpg.set_value(
            self.model_pill_tooltip_txt,
            f"Active Model: {disp_name}\nModel ID: {prof.model_id}\nProtocol: {prof.backend}\nClick to manage models (Ctrl+M)",
        )

        ws_url = self.ctrl.runtime.server.ws_url
        if self.ctrl.extension_connected:
            dpg.configure_item(self.conn_pill, label="● Extension connected")
            dpg.bind_item_theme(self.conn_pill, self.themes.pill_on)
            dpg.set_value(
                self.conn_pill_tooltip_txt,
                f"Browser extension connected via {ws_url}",
            )
        else:
            dpg.configure_item(self.conn_pill, label="○ Extension offline")
            dpg.bind_item_theme(self.conn_pill, self.themes.pill_off)
            dpg.set_value(
                self.conn_pill_tooltip_txt,
                f"Waiting for browser extension on {ws_url}\n"
                "1. Open chrome://extensions and enable Developer mode\n"
                "2. Click Load unpacked -> select the extension/ folder\n"
                "3. Open codeforces.com (and gemini.google.com for Web AI)",
            )

        status_col = PALETTE["accent"] if self.ctrl.busy else PALETTE["muted"]
        dpg.configure_item(
            self.busy_text,
            default_value=self.ctrl.busy_text[:34],
            color=status_col,
        )
