"""System subpage C: Workspace, Codeforces anti-block pacing, PC^2 engine, and pipeline node toggles."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import dearpygui.dearpygui as dpg

from pc2_bridge.models import (
    CUSTOM_PC2_RELEASE_PAGE_URL,
    CUSTOM_PC2_RELEASE_TAG,
    DEFAULT_PC2_DIR_NAME,
)

from ....core.paths import REPO_ROOT
from ....studio import StudioController, open_path_in_os, open_url_in_browser
from ...theme import PALETTE, ThemeHandles
from ...widgets import ConfirmDialog, card, heading_text, set_item_enabled, toolbar_row
from .helpers import NODE_COLUMNS


class SettingsPage:
    """Workspace directory, Codeforces solution pacing, PC^2 paths, and global node toggles."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
        *,
        on_open_credentials: Callable[[], None],
        on_request_refresh: Callable[[], None],
        confirm_dialog: ConfirmDialog | None = None,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._on_open_credentials = on_open_credentials
        self._on_request_refresh = on_request_refresh
        self._confirm = confirm_dialog

        self._node_chks: dict[str, int | str] = {}
        self._synced_output_dir: str = self.ctrl.serialize_output_dir()
        self._synced_pc2_dir: str = self.ctrl.config.pc2_dir

        with dpg.group(parent=parent, show=False) as self.root:
            with card(themes, kind="card", height=58) as self.set_hdr, toolbar_row():
                with dpg.group(horizontal=True):
                    heading_text("Preferences, Pacing & PC^2 Settings", themes)
                    dpg.add_spacer(width=12)
                    self.settings_status = dpg.add_text(
                        "Synced with config.json", color=PALETTE["muted"]
                    )
                with dpg.group(horizontal=True):
                    cred_link_btn = dpg.add_button(
                        label="API Keys ->",
                        callback=self._on_open_credentials,
                    )
                    dpg.bind_item_theme(cred_link_btn, themes.subtle_btn)
                    save_all_btn = dpg.add_button(
                        label="Save All Settings to config.json",
                        callback=self.save_settings_from_inputs,
                    )
                    dpg.bind_item_theme(save_all_btn, themes.primary_btn)

            with card(themes, kind="transparent", scrollable=True):
                # Workspace Directory Card
                with card(themes, kind="card", height=102) as self.c_ws:
                    with dpg.group(horizontal=True):
                        heading_text(
                            "Workspace Directory", themes, color=PALETTE["teal"]
                        )
                        dpg.add_spacer(width=14)
                        dpg.add_text(
                            "Folder for downloaded contests and generated problem files.",
                            color=PALETTE["muted"],
                        )

                    with dpg.table(
                        header_row=False,
                        policy=dpg.mvTable_SizingStretchProp,
                        borders_innerH=False,
                        borders_outerH=False,
                        borders_innerV=False,
                        borders_outerV=False,
                    ):
                        dpg.add_table_column(width_fixed=True)
                        dpg.add_table_column(init_width_or_weight=1.0)
                        dpg.add_table_column(width_fixed=True)
                        with dpg.table_row():
                            dpg.add_text("Workspace Dir:", color=PALETTE["muted"])
                            self.cfg_output_dir = dpg.add_input_text(
                                default_value=self.ctrl.serialize_output_dir(),
                                on_enter=True,
                                callback=self._apply_output_dir,
                                width=-1,
                            )
                            with dpg.group(horizontal=True):
                                apply_out_btn = dpg.add_button(
                                    label="Set Dir",
                                    callback=self._apply_output_dir,
                                )
                                dpg.bind_item_theme(apply_out_btn, themes.secondary_btn)
                                open_out_btn = dpg.add_button(
                                    label="Open Folder",
                                    callback=self._open_configured_output_dir,
                                )
                                dpg.bind_item_theme(open_out_btn, themes.secondary_btn)

                with dpg.table(
                    header_row=False,
                    policy=dpg.mvTable_SizingStretchSame,
                    borders_innerH=False,
                    borders_outerH=False,
                    borders_innerV=False,
                    borders_outerV=False,
                ):
                    dpg.add_table_column()
                    dpg.add_table_column()
                    with dpg.table_row():
                        # LEFT CARD: Codeforces Solutions & Anti-Block Pacing
                        with card(
                            themes, kind="card", height=304, scrollable=True
                        ) as self.c_cf:
                            heading_text(
                                "Codeforces Solutions & Anti-Block Pacing",
                                themes,
                                color=PALETTE["teal"],
                            )
                            dpg.add_text(
                                "Quota per verdict and request delay between CF fetches to prevent IP throttling.",
                                color=PALETTE["muted"],
                                wrap=520,
                            )

                            with dpg.table(
                                header_row=False,
                                policy=dpg.mvTable_SizingStretchSame,
                                borders_innerH=False,
                                borders_outerH=False,
                                borders_innerV=False,
                                borders_outerV=False,
                            ):
                                for _ in range(5):
                                    dpg.add_table_column()
                                with dpg.table_row():
                                    with dpg.group():
                                        dpg.add_text("AC Count", color=PALETTE["muted"])
                                        self.cfg_ac = dpg.add_input_int(
                                            default_value=self.ctrl.config.solutions_ac_count,
                                            min_value=0,
                                            step=0,
                                            width=-1,
                                        )
                                    with dpg.group():
                                        dpg.add_text("WA Count", color=PALETTE["muted"])
                                        self.cfg_wa = dpg.add_input_int(
                                            default_value=self.ctrl.config.solutions_wa_count,
                                            min_value=0,
                                            step=0,
                                            width=-1,
                                        )
                                    with dpg.group():
                                        dpg.add_text(
                                            "TLE Count", color=PALETTE["muted"]
                                        )
                                        self.cfg_tle = dpg.add_input_int(
                                            default_value=self.ctrl.config.solutions_tle_count,
                                            min_value=0,
                                            step=0,
                                            width=-1,
                                        )
                                    with dpg.group():
                                        dpg.add_text("RE Count", color=PALETTE["muted"])
                                        self.cfg_re = dpg.add_input_int(
                                            default_value=self.ctrl.config.solutions_re_count,
                                            min_value=0,
                                            step=0,
                                            width=-1,
                                        )
                                    with dpg.group():
                                        dpg.add_text("Delay (s)", color=PALETTE["teal"])
                                        self.cfg_req_delay = dpg.add_input_float(
                                            default_value=self.ctrl.config.solutions_request_delay_s,
                                            min_value=0.0,
                                            step=0.0,
                                            format="%.2f",
                                            width=-1,
                                        )

                            dpg.add_text(
                                "Language Filter (comma-separated, e.g. cpp,py — blank = all)",
                                color=PALETTE["muted"],
                            )
                            self.cfg_langs = dpg.add_input_text(
                                default_value=self.ctrl.config.solution_languages,
                                width=-1,
                            )

                        # RIGHT CARD: PC^2 Judge Engine & Auto-Repair
                        with card(
                            themes, kind="card", height=304, scrollable=True
                        ) as self.c_pc2:
                            heading_text(
                                "PC^2 Judge Engine & Auto-Repair",
                                themes,
                                color=PALETTE["accent"],
                            )
                            dpg.add_text(
                                "Custom PC^2 path (AbdoSleem552/pc2v9 live standings XML build) and repair bounds.",
                                color=PALETTE["muted"],
                                wrap=520,
                            )
                            dpg.add_text("PC^2 Directory", color=PALETTE["muted"])
                            with toolbar_row():
                                self.cfg_pc2_dir = dpg.add_input_text(
                                    default_value=self.ctrl.config.pc2_dir,
                                    hint=DEFAULT_PC2_DIR_NAME,
                                    width=-1,
                                )
                                open_pc2_btn = dpg.add_button(
                                    label="Open Dir",
                                    callback=self._open_pc2_dir,
                                )
                                dpg.bind_item_theme(open_pc2_btn, themes.secondary_btn)

                            with dpg.group(horizontal=True):
                                self.install_pc2_btn = dpg.add_button(
                                    label=f"Install Custom PC^2 ({CUSTOM_PC2_RELEASE_TAG})",
                                    callback=self._on_install_custom_pc2,
                                )
                                dpg.bind_item_theme(
                                    self.install_pc2_btn, themes.primary_btn
                                )
                                self.pc2_release_btn = dpg.add_button(
                                    label="Release Page",
                                    callback=self._on_open_pc2_release,
                                )
                                dpg.bind_item_theme(
                                    self.pc2_release_btn, themes.secondary_btn
                                )
                            self.pc2_install_status = dpg.add_text(
                                f"Custom release: AbdoSleem552/pc2v9 ({CUSTOM_PC2_RELEASE_TAG})",
                                color=PALETTE["muted"],
                                wrap=500,
                            )

                            with dpg.table(
                                header_row=False,
                                policy=dpg.mvTable_SizingStretchSame,
                                borders_innerH=False,
                                borders_outerH=False,
                                borders_innerV=False,
                                borders_outerV=False,
                            ):
                                dpg.add_table_column()
                                dpg.add_table_column()
                                with dpg.table_row():
                                    with dpg.group():
                                        dpg.add_text(
                                            "Max AC Verify (1-4)",
                                            color=PALETTE["muted"],
                                        )
                                        self.cfg_max_ac = dpg.add_input_int(
                                            default_value=self.ctrl.config.max_ac_for_verify,
                                            min_value=1,
                                            max_value=4,
                                            step=0,
                                            width=-1,
                                        )
                                    with dpg.group():
                                        dpg.add_text(
                                            "Max Repair Cycles (0-5)",
                                            color=PALETTE["muted"],
                                        )
                                        self.cfg_repairs = dpg.add_input_int(
                                            default_value=self.ctrl.config.max_repair_cycles,
                                            min_value=0,
                                            max_value=5,
                                            step=0,
                                            width=-1,
                                        )

                # Workflow Pipeline Steps & Cache
                with card(
                    themes, kind="card", height=-1, scrollable=True
                ) as self.c_nodes:
                    with dpg.group(horizontal=True):
                        heading_text(
                            "Workflow Pipeline Steps & Cache",
                            themes,
                            color=PALETTE["teal"],
                        )
                        dpg.add_spacer(width=14)
                        dpg.add_text(
                            "Enable or disable individual pipeline stages globally.",
                            color=PALETTE["muted"],
                        )
                        dpg.add_spacer(width=24)
                        enable_all_btn = dpg.add_button(
                            label="Enable All Nodes",
                            callback=self._enable_all_nodes,
                        )
                        dpg.bind_item_theme(enable_all_btn, themes.secondary_btn)
                        self.clear_cache_btn = dpg.add_button(
                            label="Clear Step Cache",
                            callback=self._on_clear_cache_clicked,
                        )
                        dpg.bind_item_theme(self.clear_cache_btn, themes.secondary_btn)

                    with dpg.table(
                        header_row=True,
                        height=-1,
                        policy=dpg.mvTable_SizingStretchSame,
                        borders_innerH=False,
                        borders_outerH=True,
                        borders_innerV=True,
                        borders_outerV=True,
                    ):
                        for col_title, _items in NODE_COLUMNS:
                            dpg.add_table_column(label=col_title)
                        with dpg.table_row():
                            for _col_title, items in NODE_COLUMNS:
                                with dpg.group():
                                    for attr, lbl in items:
                                        chk = dpg.add_checkbox(
                                            label=lbl,
                                            default_value=bool(
                                                getattr(self.ctrl.config, attr, True)
                                            ),
                                            user_data=attr,
                                            callback=self._on_node_toggle_changed,
                                        )
                                        self._node_chks[attr] = chk

        self.ctrl.subscribe("pc2_install_progress", self._on_pc2_install_progress)
        self.ctrl.subscribe("busy", self._on_busy_changed)

    def apply_zoom(self, scale: float) -> None:
        dpg.configure_item(self.set_hdr, height=max(48, round(58 * scale)))
        dpg.configure_item(self.c_ws, height=max(88, round(102 * scale)))
        for card_id in (self.c_cf, self.c_pc2):
            dpg.configure_item(card_id, height=max(260, round(304 * scale)))
        dpg.configure_item(self.c_nodes, height=-1)

    def _on_busy_changed(self, payload: Any) -> None:
        busy = bool(payload[0]) if isinstance(payload, tuple) and payload else bool(self.ctrl.busy)
        set_item_enabled(self.install_pc2_btn, not busy)

    def _on_pc2_install_progress(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        busy = bool(payload.get("busy"))
        level = str(payload.get("level") or "")
        text = str(payload.get("text") or "")
        dpg.configure_item(
            self.install_pc2_btn,
            label="Installing PC^2..."
            if busy
            else f"Install Custom PC^2 ({CUSTOM_PC2_RELEASE_TAG})",
            enabled=not bool(self.ctrl.busy),
        )
        col = (
            PALETTE["blue"]
            if level == "active"
            else PALETTE["success"]
            if level == "success"
            else PALETTE["error"]
            if level == "error"
            else PALETTE["muted"]
        )
        if text:
            dpg.configure_item(self.pc2_install_status, default_value=text, color=col)
        self.sync_config()

    def _on_install_custom_pc2(self) -> None:
        raw = str(dpg.get_value(self.cfg_pc2_dir) or "").strip()
        dest: Path | None = None
        if raw:
            p = Path(raw)
            resolved = p if p.is_absolute() else (REPO_ROOT / p)
            # Never overwrite an existing older PC^2 folder (e.g. pc2-9.10.0);
            # install v9.11build-6262 alongside or at the requested new path.
            if resolved.exists() and resolved.name != DEFAULT_PC2_DIR_NAME:
                dest = (
                    resolved.parent / DEFAULT_PC2_DIR_NAME
                    if p.is_absolute()
                    else (REPO_ROOT / DEFAULT_PC2_DIR_NAME)
                )
            else:
                dest = resolved
        self.ctrl.install_custom_pc2_async(dest)

    def _on_open_pc2_release(self) -> None:
        open_url_in_browser(CUSTOM_PC2_RELEASE_PAGE_URL)

    def sync_config(self) -> None:
        cur_out = self.ctrl.serialize_output_dir()
        if cur_out != self._synced_output_dir:
            dpg.set_value(self.cfg_output_dir, cur_out)
            self._synced_output_dir = cur_out
        if self.ctrl.config.pc2_dir != self._synced_pc2_dir:
            dpg.set_value(self.cfg_pc2_dir, self.ctrl.config.pc2_dir)
            self._synced_pc2_dir = self.ctrl.config.pc2_dir

    def _on_clear_cache_clicked(self) -> None:
        if self._confirm is not None:
            self._confirm.ask(
                title="Clear Step Cache?",
                message="Clear saved step_cache.json files for the active contest so pipeline steps re-run from scratch?",
                confirm_label="Clear Cache",
                on_confirm=self.ctrl.clear_problem_cache,
            )
        else:
            self.ctrl.clear_problem_cache()

    def _on_node_toggle_changed(
        self, _sender: int | str, app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.set_node_toggle(user_data, bool(app_data))

    def _enable_all_nodes(self) -> None:
        self.ctrl.enable_all_nodes()
        for attr, chk in self._node_chks.items():
            dpg.set_value(chk, bool(getattr(self.ctrl.config, attr, True)))

    def _apply_output_dir(self) -> None:
        raw = str(dpg.get_value(self.cfg_output_dir) or "").strip() or "dumps"
        p = Path(raw)
        self.ctrl.output_dir = p if p.is_absolute() else (REPO_ROOT / p)
        self._synced_output_dir = self.ctrl.serialize_output_dir()
        self.ctrl.persist_config()
        self.ctrl.rebuild_flows()
        dpg.set_value(self.cfg_output_dir, self._synced_output_dir)
        dpg.configure_item(
            self.settings_status,
            default_value=f"Workspace dir updated ({self._synced_output_dir})",
            color=PALETTE["success"],
        )

    def _open_configured_output_dir(self) -> None:
        raw = str(dpg.get_value(self.cfg_output_dir) or "dumps").strip() or "dumps"
        p = Path(raw)
        resolved = p if p.is_absolute() else (REPO_ROOT / p)
        resolved.mkdir(parents=True, exist_ok=True)
        open_path_in_os(resolved)

    def _open_pc2_dir(self) -> None:
        raw = str(dpg.get_value(self.cfg_pc2_dir) or "").strip()
        if not raw:
            self.ctrl.notify(
                "No PC^2 Directory", "Enter a PC^2 folder path first.", level="warn"
            )
            return
        p = Path(raw)
        resolved = p if p.is_absolute() else (REPO_ROOT / p)
        if resolved.is_dir():
            open_path_in_os(resolved)
        else:
            self.ctrl.notify("Folder Not Found", str(resolved), level="warn")

    def save_settings_from_inputs(self) -> None:
        c = self.ctrl.config
        raw_out = str(dpg.get_value(self.cfg_output_dir) or "dumps").strip() or "dumps"
        p_out = Path(raw_out)
        resolved_out = p_out if p_out.is_absolute() else (REPO_ROOT / p_out)
        dir_changed = resolved_out.resolve() != self.ctrl.output_dir.resolve()
        self.ctrl.output_dir = resolved_out
        c.solutions_ac_count = max(0, int(dpg.get_value(self.cfg_ac) or 0))
        c.solutions_wa_count = max(0, int(dpg.get_value(self.cfg_wa) or 0))
        c.solutions_tle_count = max(0, int(dpg.get_value(self.cfg_tle) or 0))
        c.solutions_re_count = max(0, int(dpg.get_value(self.cfg_re) or 0))
        c.solutions_request_delay_s = max(
            0.0, float(dpg.get_value(self.cfg_req_delay) or 0.0)
        )
        c.solution_languages = str(dpg.get_value(self.cfg_langs) or "").strip()
        c.pc2_dir = str(dpg.get_value(self.cfg_pc2_dir) or "").strip()
        self._synced_output_dir = self.ctrl.serialize_output_dir()
        self._synced_pc2_dir = c.pc2_dir
        c.max_ac_for_verify = min(4, max(1, int(dpg.get_value(self.cfg_max_ac) or 4)))
        c.max_repair_cycles = min(
            5, max(0, int(dpg.get_value(self.cfg_repairs) or 2))
        )
        self.ctrl.persist_config()
        if dir_changed:
            self.ctrl.rebuild_flows()
        dpg.configure_item(
            self.settings_status,
            default_value=f"Saved to {self.ctrl.config_path.name}",
            color=PALETTE["success"],
        )
        self._on_request_refresh()

    def refresh_toggles(self) -> None:
        for attr, chk in self._node_chks.items():
            dpg.set_value(chk, bool(getattr(self.ctrl.config, attr, True)))
