"""Top-level Dear PyGui application orchestrator and viewport runner."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any

import dearpygui.dearpygui as dpg

from ..app_state import StageName, StudioController
from ..config import BUNDLE_ROOT
from .components import HeaderBar
from .theme import PALETTE, build_studio_themes
from .views import ExportView, ImportView, SystemView, WorkbenchView

_ACTIVE_DPG_APP: DearPyGuiStudioApp | None = None


class DearPyGuiStudioApp:
    """4-stage Dear PyGui Studio driven by a reactive `StudioController`."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        default_output_dir: Path | None = None,
        config_path: Path | None = None,
        start_server: bool = True,
        headless: bool = False,
    ) -> None:
        global _ACTIVE_DPG_APP
        if _ACTIVE_DPG_APP is not None:
            _ACTIVE_DPG_APP.close()

        self.headless = headless
        self._closed = False
        self._fullscreen = False
        self.ctrl = StudioController(
            host=host,
            port=port,
            default_output_dir=default_output_dir,
            config_path=config_path,
            start_server=start_server,
        )

        dpg.create_context()
        _ACTIVE_DPG_APP = self

        self.themes = build_studio_themes(load_fonts=not headless)
        self.stage_containers: dict[StageName, int | str] = {}

        with dpg.window(
            tag="__cf_studio_primary_win",
            label="CF -> PC^2 Studio",
            no_title_bar=True,
            no_move=True,
            no_resize=True,
            no_collapse=True,
        ) as self.primary_window:
            self.header = HeaderBar(
                self.primary_window,
                self.ctrl,
                self.themes,
                on_toggle_fullscreen=self.toggle_fullscreen if not headless else None,
            )

            self.body_group = dpg.add_group(parent=self.primary_window)
            with dpg.child_window(
                parent=self.body_group,
                height=-52,
                border=False,
                no_scrollbar=True,
                no_scroll_with_mouse=True,
            ) as self.stage_host:
                dpg.bind_item_theme(self.stage_host, self.themes.stage_host_theme)
                with dpg.group(parent=self.stage_host) as g_imp:
                    self.import_view = ImportView(g_imp, self.ctrl, self.themes)
                    self.stage_containers["import"] = g_imp

                with dpg.group(parent=self.stage_host) as g_wb:
                    self.workbench_view = WorkbenchView(g_wb, self.ctrl, self.themes)
                    self.stage_containers["workbench"] = g_wb

                with dpg.group(parent=self.stage_host) as g_exp:
                    self.export_view = ExportView(g_exp, self.ctrl, self.themes)
                    self.stage_containers["export"] = g_exp

                with dpg.group(parent=self.stage_host) as g_sys:
                    self.system_view = SystemView(g_sys, self.ctrl, self.themes)
                    self.stage_containers["system"] = g_sys

            # Persistent Footer Notification / Progress Strip
            with dpg.child_window(
                parent=self.primary_window,
                height=46,
                border=True,
                no_scrollbar=True,
                no_scroll_with_mouse=True,
            ) as footer:
                dpg.bind_item_theme(footer, self.themes.card_child)
                with dpg.group(horizontal=True):
                    self.progress_bar = dpg.add_progress_bar(
                        default_value=0.0, width=210, height=20, overlay="Ready"
                    )
                    self.toast_text = dpg.add_text(
                        "Load the Chrome extension (ws://127.0.0.1:8765/ws) and select a Codeforces source in 1. Import.",
                        color=PALETTE["muted"],
                    )

        self._bind_controller_events()
        self.show_stage(self.ctrl.active_stage)
        self.refresh_all(force=True)

    def _bind_controller_events(self) -> None:
        self.ctrl.subscribe("stage", lambda stage: self.show_stage(stage))
        self.ctrl.subscribe("system_subtab", lambda subtab: self._on_system_subtab(str(subtab)))
        self.ctrl.subscribe("status", lambda _p: self._on_status_changed())
        self.ctrl.subscribe("connection", lambda _c: self.header.refresh())
        self.ctrl.subscribe("grabbed_url", lambda u: self.import_view.set_grabbed_url(str(u)))
        self.ctrl.subscribe("contest", lambda _c: self._refresh_contest_views())
        self.ctrl.subscribe("flows_rebuilt", lambda _f: self._refresh_contest_views())
        self.ctrl.subscribe("active_problem", lambda _i: self.workbench_view.refresh(force=True))
        self.ctrl.subscribe("flow_updated", lambda _i: self._refresh_contest_views())
        self.ctrl.subscribe("chat_updated", lambda _i: self.workbench_view.refresh())
        self.ctrl.subscribe("db", lambda _d: self.export_view.refresh(force=True))
        self.ctrl.subscribe("models", lambda _m: self._refresh_model_views())
        self.ctrl.subscribe("models_catalog", lambda items: self.system_view.update_catalog(items))
        self.ctrl.subscribe("config", lambda _c: self._on_config_changed())
        self.ctrl.subscribe("toast", lambda p: self._on_toast(p))

    def _on_status_changed(self) -> None:
        self.header.refresh()
        dpg.configure_item(
            self.progress_bar,
            default_value=max(0.0, min(1.0, self.ctrl.progress)),
            overlay=self.ctrl.busy_text[:28],
        )

    def _refresh_contest_views(self) -> None:
        self.import_view.refresh()
        self.workbench_view.refresh()

    def _refresh_model_views(self) -> None:
        self.header.refresh()
        self.system_view.refresh()

    def _on_config_changed(self) -> None:
        self.header.refresh()
        self.import_view.sync_config()
        self.system_view.refresh()

    def _on_toast(self, payload: dict[str, Any]) -> None:
        level = str(payload.get("level") or "info")
        title = str(payload.get("title") or "")
        msg = str(payload.get("message") or "").replace("\n", " ")
        col = (
            PALETTE["error"]
            if level == "error"
            else PALETTE["warn"]
            if level == "warn"
            else PALETTE["success"]
        )
        dpg.configure_item(
            self.toast_text,
            default_value=f"[{title}] {msg}"[:160],
            color=col,
        )

    def _on_system_subtab(self, subtab: str) -> None:
        if subtab in {"models", "settings"}:
            self.system_view.set_subtab(subtab)
            self.header.refresh()

    def show_stage(self, stage: StageName) -> None:
        if stage not in self.stage_containers:
            return
        self.ctrl.active_stage = stage
        for name, container in self.stage_containers.items():
            dpg.configure_item(container, show=(name == stage))
        self.header.refresh()
        if stage == "import":
            self.import_view.refresh()
        elif stage == "workbench":
            self.workbench_view.refresh(force=True)
        elif stage == "export":
            self.export_view.refresh(force=True)
        elif stage == "system":
            self.system_view.set_subtab(self.ctrl.system_subtab)
            self.system_view.refresh(force=True)

    def refresh_all(self, *, force: bool = False) -> None:
        self.header.refresh()
        self.import_view.refresh(force=force)
        self.workbench_view.refresh(force=force)
        self.export_view.refresh(force=force)
        self.system_view.refresh(force=force)

    def toggle_fullscreen(self) -> None:
        if self.headless:
            return
        self._fullscreen = not self._fullscreen
        with contextlib.suppress(Exception):
            dpg.toggle_viewport_fullscreen()

    def pump(self) -> None:
        """Process queued background tasks and refresh live status (handy in headless tests)."""
        self.ctrl.poll_tick()
        self.workbench_view.graph.poll_node_selection()
        self.workbench_view.chat_panel.tick()

    def close(self) -> None:
        global _ACTIVE_DPG_APP
        if self._closed:
            return
        self._closed = True
        self.ctrl.stop()
        if not self.headless:
            with contextlib.suppress(Exception):
                if dpg.is_dearpygui_running():
                    dpg.stop_dearpygui()
        with contextlib.suppress(Exception):
            dpg.destroy_context()
        if _ACTIVE_DPG_APP is self:
            _ACTIVE_DPG_APP = None

    def run(self) -> int:
        if self.headless:
            return 0
        if os.name == "nt":
            with contextlib.suppress(Exception):
                import ctypes

                windll = getattr(ctypes, "windll", None)
                if windll is not None:
                    windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                        "cf_to_pc2.studio.app"
                    )

        dpg.create_viewport(
            title="CF -> PC^2 Studio",
            width=1440,
            height=900,
            min_width=960,
            min_height=620,
        )
        ico_path = BUNDLE_ROOT / "assets" / "app_icon.ico"
        if os.name == "nt" and ico_path.is_file():
            with contextlib.suppress(Exception):
                dpg.set_viewport_small_icon(str(ico_path))
                dpg.set_viewport_large_icon(str(ico_path))

        with dpg.handler_registry():
            dpg.add_key_press_handler(
                dpg.mvKey_F11, callback=lambda: self.toggle_fullscreen()
            )

        dpg.setup_dearpygui()
        dpg.show_viewport(maximized=True)
        dpg.set_primary_window(self.primary_window, True)
        try:
            while dpg.is_dearpygui_running() and not self._closed:
                self.pump()
                dpg.render_dearpygui_frame()
        finally:
            self.close()
        return 0


def launch_gui(host: str = "127.0.0.1", port: int = 8765) -> int:
    """Launch the Dear PyGui CF -> PC^2 Studio desktop window."""
    app = DearPyGuiStudioApp(host=host, port=port)
    return app.run()
