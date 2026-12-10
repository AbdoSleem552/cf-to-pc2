"""Top-level Dear PyGui application orchestrator and viewport runner."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any

import dearpygui.dearpygui as dpg

from ..core.paths import BUNDLE_ROOT
from ..studio import StageName, StudioController
from .components import HeaderBar, NotificationBar
from .theme import (
    build_studio_themes,
    detect_display_scale,
    detect_linux_work_area,
)
from .views import ExportView, ImportView, SystemView, WorkbenchView
from .widgets import ConfirmDialog

_ACTIVE_DPG_APP: DearPyGuiStudioApp | None = None


class DearPyGuiStudioApp:
    """Studio desktop application driven by a reactive `StudioController`."""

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
        self._zoom: float = 1.0
        self.ctrl = StudioController(
            host=host,
            port=port,
            default_output_dir=default_output_dir,
            config_path=config_path,
            start_server=start_server,
        )

        dpg.create_context()
        _ACTIVE_DPG_APP = self

        self._display_scale: float = 1.0 if headless else detect_display_scale()
        self.themes = build_studio_themes(
            load_fonts=not headless,
            ui_scale=self._display_scale,
        )
        self.confirm_dialog = ConfirmDialog(self.themes)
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
                on_toggle_fullscreen=self.toggle_fullscreen,
                on_zoom_in=self.zoom_in,
                on_zoom_out=self.zoom_out,
                on_zoom_reset=self.reset_zoom,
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
                    self.workbench_view = WorkbenchView(
                        g_wb,
                        self.ctrl,
                        self.themes,
                        confirm_dialog=self.confirm_dialog,
                    )
                    self.stage_containers["workbench"] = g_wb

                with dpg.group(parent=self.stage_host) as g_exp:
                    self.export_view = ExportView(
                        g_exp,
                        self.ctrl,
                        self.themes,
                        confirm_dialog=self.confirm_dialog,
                    )
                    self.stage_containers["export"] = g_exp

                with dpg.group(parent=self.stage_host) as g_sys:
                    self.system_view = SystemView(
                        g_sys,
                        self.ctrl,
                        self.themes,
                        confirm_dialog=self.confirm_dialog,
                    )
                    self.stage_containers["system"] = g_sys

            # Persistent Footer Notification / Progress Strip + History & Shortcuts Modals
            self.notifications = NotificationBar(
                self.primary_window, self.ctrl, self.themes
            )
            self.footer = self.notifications.root
            self.progress_bar = self.notifications.progress_bar
            self.toast_text = self.notifications.toast_text

        self._bind_controller_events()
        self.set_zoom(getattr(self.ctrl.config, "app_zoom", 1.0), persist=False)
        self.show_stage(self.ctrl.active_stage)
        self.refresh_all(force=True)

    def _bind_controller_events(self) -> None:
        self.ctrl.subscribe("stage", lambda stage: self.show_stage(stage))
        self.ctrl.subscribe(
            "system_subtab", lambda subtab: self._on_system_subtab(str(subtab))
        )
        self.ctrl.subscribe("status", lambda _p: self._on_status_changed())
        self.ctrl.subscribe("connection", lambda _c: self._on_connection_changed())
        self.ctrl.subscribe(
            "grabbed_url", lambda u: self.import_view.set_grabbed_url(str(u))
        )
        self.ctrl.subscribe("contest", lambda _c: self._refresh_contest_views())
        self.ctrl.subscribe("flows_rebuilt", lambda _f: self._refresh_contest_views())
        self.ctrl.subscribe(
            "active_problem", lambda _i: self.workbench_view.refresh(force=True)
        )
        self.ctrl.subscribe(
            "workbench_scope", lambda _s: self.workbench_view.refresh(force=True)
        )
        self.ctrl.subscribe(
            "standings_updated", lambda _st: self.workbench_view.refresh(force=True)
        )
        self.ctrl.subscribe("flow_updated", lambda _i: self._refresh_contest_views())
        self.ctrl.subscribe("chat_updated", lambda _i: self.workbench_view.refresh())
        self.ctrl.subscribe("db", lambda _d: self.export_view.refresh(force=True))
        self.ctrl.subscribe(
            "export_progress", lambda _p: self.export_view.refresh_progress()
        )
        self.ctrl.subscribe("models", lambda _m: self._refresh_model_views())
        self.ctrl.subscribe(
            "models_catalog", lambda items: self.system_view.update_catalog(items)
        )
        self.ctrl.subscribe("config", lambda _c: self._on_config_changed())
        self.ctrl.subscribe("toast", lambda p: self._on_toast(p))
        self.ctrl.subscribe(
            "notifications", lambda _items: self.notifications.refresh_history()
        )

    def _on_status_changed(self) -> None:
        self.header.refresh()
        self.import_view.refresh_busy_state()
        self.workbench_view.refresh_busy_state()
        self.export_view.refresh_progress()
        self.notifications.update_progress(self.ctrl.progress, self.ctrl.busy_text)

    def _on_connection_changed(self) -> None:
        self.header.refresh()
        self.import_view.refresh_onboarding()
        self.system_view.refresh()
        self.notifications.refresh_default_hint_if_idle()

    def _refresh_contest_views(self) -> None:
        self.import_view.refresh()
        self.workbench_view.refresh()

    def _refresh_model_views(self) -> None:
        self.header.refresh()
        self.import_view.refresh_onboarding()
        self.system_view.refresh()

    def _on_config_changed(self) -> None:
        self.header.refresh()
        self.import_view.refresh_onboarding()
        self.system_view.sync_config()
        self.system_view.refresh()

    def _on_toast(self, payload: dict[str, Any]) -> None:
        self.notifications.show_toast(payload)

    def _on_system_subtab(self, subtab: str) -> None:
        if subtab in {"models", "credentials", "settings"}:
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
        self.notifications.refresh_default_hint_if_idle()

    @property
    def display_scale(self) -> float:
        return self._display_scale

    @property
    def effective_scale(self) -> float:
        return round(self._zoom * self._display_scale, 3)

    @property
    def zoom_scale(self) -> float:
        return self._zoom

    def set_zoom(self, scale: float, *, persist: bool = True) -> float:
        clamped = round(min(1.5, max(0.75, float(scale))), 2)
        self._zoom = clamped
        eff_scale = round(clamped * self._display_scale, 3)
        font_global_scale = round(
            eff_scale / max(0.75, float(self.themes.font_scale or 1.0)), 3
        )
        with contextlib.suppress(Exception):
            dpg.set_global_font_scale(font_global_scale)
        dpg.configure_item(self.stage_host, height=-max(46, round(52 * eff_scale)))
        self.notifications.apply_zoom(eff_scale)
        self.confirm_dialog.apply_zoom(eff_scale)
        self.header.set_zoom_scale(eff_scale, display_pct=round(clamped * 100))
        self.import_view.apply_zoom(eff_scale)
        self.workbench_view.apply_zoom(
            eff_scale, font_global_scale=font_global_scale
        )
        self.export_view.apply_zoom(eff_scale)
        self.system_view.apply_zoom(eff_scale)
        if persist and abs(self.ctrl.config.app_zoom - clamped) >= 0.005:
            self.ctrl.config.app_zoom = clamped
            self.ctrl.persist_config()
        return clamped

    def zoom_in(self) -> float:
        return self.set_zoom(self._zoom + 0.10)

    def zoom_out(self) -> float:
        return self.set_zoom(self._zoom - 0.10)

    def reset_zoom(self) -> float:
        return self.set_zoom(1.0)

    def toggle_fullscreen(self) -> None:
        if self.headless:
            return
        self._fullscreen = not self._fullscreen
        with contextlib.suppress(Exception):
            dpg.toggle_viewport_fullscreen()
        self.header.set_fullscreen_state(self._fullscreen)

    def trigger_shortcut(self, shortcut: str) -> bool:
        """Execute a named keyboard shortcut (`ctrl+1`, `ctrl+m`, `ctrl+,`, `f1`, `esc`, ...)."""
        norm = shortcut.strip().lower()
        if norm == "ctrl+1":
            self.ctrl.set_stage("import")
            return True
        if norm == "ctrl+2":
            self.ctrl.set_stage("workbench")
            return True
        if norm == "ctrl+3":
            self.ctrl.set_stage("export")
            return True
        if norm == "ctrl+m":
            self.ctrl.open_system_tab("models")
            return True
        if norm == "ctrl+,":
            self.ctrl.open_system_tab("settings")
            return True
        if norm == "f1":
            self.notifications.toggle_shortcuts()
            return True
        if norm == "esc":
            self._on_escape_key()
            return True
        return False

    def pump(self) -> None:
        """Process queued background tasks and refresh live status (handy in headless tests)."""
        self.ctrl.poll_tick()
        self.workbench_view.graph.poll_node_selection()
        self.workbench_view.tick()
        self.workbench_view.chat_panel.tick()
        self.export_view.tick()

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

    @staticmethod
    def _is_ctrl_down() -> bool:
        return bool(
            dpg.is_key_down(dpg.mvKey_LControl) or dpg.is_key_down(dpg.mvKey_RControl)
        )

    def _on_ctrl_shortcut(self, shortcut: str) -> None:
        if self._is_ctrl_down():
            self.trigger_shortcut(shortcut)

    def _on_zoom_shortcut(self, direction: int) -> None:
        if not self._is_ctrl_down():
            return
        if direction > 0:
            self.zoom_in()
        elif direction < 0:
            self.zoom_out()
        else:
            self.reset_zoom()

    def _on_ctrl_wheel(self, _sender: int | str, app_data: Any) -> None:
        if not self._is_ctrl_down():
            return
        delta = float(app_data or 0.0)
        if delta > 0:
            self.zoom_in()
        elif delta < 0:
            self.zoom_out()

    def _on_escape_key(self) -> None:
        if self.confirm_dialog.is_open:
            self.confirm_dialog.cancel()
        elif self.notifications.is_shortcuts_open:
            self.notifications.close_shortcuts()
        elif self.notifications.is_history_open:
            self.notifications.close_history()
        elif self.workbench_view.is_graph_fullscreen:
            self.workbench_view.set_graph_fullscreen(False)

    @staticmethod
    def _compute_viewport_bounds() -> tuple[int, int, int, int]:
        """Return `(x, y, width, height)` fitting safely inside the primary work area."""
        if os.name == "nt":
            with contextlib.suppress(Exception):
                import ctypes
                import ctypes.wintypes

                class _Rect(ctypes.Structure):
                    _fields_ = [
                        ("left", ctypes.wintypes.LONG),
                        ("top", ctypes.wintypes.LONG),
                        ("right", ctypes.wintypes.LONG),
                        ("bottom", ctypes.wintypes.LONG),
                    ]

                rect = _Rect()
                user32 = getattr(getattr(ctypes, "windll", None), "user32", None)
                if user32 is not None and user32.SystemParametersInfoW(
                    0x0030, 0, ctypes.byref(rect), 0
                ):
                    work_w = max(800, int(rect.right - rect.left))
                    work_h = max(560, int(rect.bottom - rect.top))
                    vp_w = min(1440, max(800, work_w - 40))
                    vp_h = min(900, max(560, work_h - 48))
                    vp_x = int(rect.left) + max(0, (work_w - vp_w) // 2)
                    vp_y = int(rect.top) + max(0, (work_h - vp_h) // 2)
                    return vp_x, vp_y, vp_w, vp_h
        mon = detect_linux_work_area()
        if mon is not None:
            work_w = max(800, mon[0])
            work_h = max(560, mon[1])
            sc = detect_display_scale()
            vp_w = min(round(1440 * sc), max(800, work_w - 40))
            vp_h = min(round(900 * sc), max(560, work_h - 48))
            vp_x = max(0, (work_w - vp_w) // 2)
            vp_y = max(0, (work_h - vp_h) // 2)
            return vp_x, vp_y, vp_w, vp_h
        return 40, 40, 1360, 840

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

        vp_x, vp_y, vp_w, vp_h = self._compute_viewport_bounds()
        dpg.create_viewport(
            title="CF -> PC^2 Studio",
            x_pos=vp_x,
            y_pos=vp_y,
            width=vp_w,
            height=vp_h,
            min_width=min(960, vp_w),
            min_height=min(620, vp_h),
        )
        ico_path = BUNDLE_ROOT / "assets" / "app_icon.ico"
        if os.name == "nt" and ico_path.is_file():
            with contextlib.suppress(Exception):
                dpg.set_viewport_small_icon(str(ico_path))
                dpg.set_viewport_large_icon(str(ico_path))

        with dpg.handler_registry():
            dpg.add_key_press_handler(
                dpg.mvKey_F1, callback=lambda: self.trigger_shortcut("f1")
            )
            dpg.add_key_press_handler(
                dpg.mvKey_F11, callback=lambda: self.toggle_fullscreen()
            )
            dpg.add_key_press_handler(
                dpg.mvKey_Escape, callback=lambda: self._on_escape_key()
            )
            dpg.add_key_press_handler(
                dpg.mvKey_1, callback=lambda: self._on_ctrl_shortcut("ctrl+1")
            )
            dpg.add_key_press_handler(
                dpg.mvKey_2, callback=lambda: self._on_ctrl_shortcut("ctrl+2")
            )
            dpg.add_key_press_handler(
                dpg.mvKey_3, callback=lambda: self._on_ctrl_shortcut("ctrl+3")
            )
            dpg.add_key_press_handler(
                dpg.mvKey_M, callback=lambda: self._on_ctrl_shortcut("ctrl+m")
            )
            dpg.add_key_press_handler(
                dpg.mvKey_Comma, callback=lambda: self._on_ctrl_shortcut("ctrl+,")
            )
            for plus_key in (dpg.mvKey_Plus, dpg.mvKey_Add):
                dpg.add_key_press_handler(
                    plus_key, callback=lambda: self._on_zoom_shortcut(1)
                )
            for minus_key in (dpg.mvKey_Minus, dpg.mvKey_Subtract):
                dpg.add_key_press_handler(
                    minus_key, callback=lambda: self._on_zoom_shortcut(-1)
                )
            for zero_key in (dpg.mvKey_0, dpg.mvKey_NumPad0):
                dpg.add_key_press_handler(
                    zero_key, callback=lambda: self._on_zoom_shortcut(0)
                )
            dpg.add_mouse_wheel_handler(callback=self._on_ctrl_wheel)

        dpg.setup_dearpygui()
        dpg.show_viewport()
        with contextlib.suppress(Exception):
            dpg.maximize_viewport()
        dpg.set_primary_window(self.primary_window, True)
        self.set_zoom(self._zoom, persist=False)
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
