"""System stage container coordinating Models, API Keys, Preferences, and Model Test Chat."""

from __future__ import annotations

from typing import Any, Literal

import dearpygui.dearpygui as dpg

from ai_bridge.models import ModelProfile

from ....studio import StudioController, SystemSubtab
from ...theme import PALETTE, ThemeHandles
from ...widgets import ConfirmDialog, card
from .credentials_page import CredentialsPage
from .helpers import NODE_COLUMNS, SYSTEM_SUBTABS
from .model_test_chat import ModelTestChatDialog
from .models_page import ModelsPage
from .settings_page import SettingsPage


class SystemView:
    """Fourth workflow stage: Models, API Keys, and Preferences."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
        *,
        confirm_dialog: ConfirmDialog | None = None,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._subtab_btns: dict[SystemSubtab, int | str] = {}
        self._subtab_panels: dict[SystemSubtab, int | str] = {}
        self.active_subtab: SystemSubtab = "models"
        self._zoom_scale: float = 1.0
        self._models_sig: tuple[object, ...] = ()

        with dpg.group(parent=parent) as self.root:
            with (
                card(themes, kind="subcard", height=52) as self.subnav,
                dpg.group(horizontal=True),
            ):
                for tab_key, label in SYSTEM_SUBTABS:
                    btn = dpg.add_button(
                        label=label,
                        user_data=tab_key,
                        callback=self._on_subtab_clicked,
                    )
                    self._subtab_btns[tab_key] = btn
                dpg.add_spacer(width=20)
                dpg.add_text(
                    "Manage AI protocols, multi-key API vault + retry policies, and workspace / PC^2 preferences.",
                    color=PALETTE["muted"],
                )

            self.models_page = ModelsPage(
                self.root,
                controller,
                themes,
                on_open_test_chat=self.open_model_test_chat,
                on_open_credentials=self._open_credentials_subtab,
                on_request_refresh=lambda: self.refresh(force=True),
                confirm_dialog=confirm_dialog,
            )
            self._subtab_panels["models"] = self.models_page.root

            self.credentials_page = CredentialsPage(
                self.root,
                controller,
                themes,
                on_open_models=self._open_models_subtab,
                on_open_test_chat=self.open_model_test_chat,
                on_request_refresh=lambda: self.refresh(force=True),
                confirm_dialog=confirm_dialog,
            )
            self._subtab_panels["credentials"] = self.credentials_page.root

            self.settings_page = SettingsPage(
                self.root,
                controller,
                themes,
                on_open_credentials=self._open_credentials_subtab,
                on_request_refresh=lambda: self.refresh(force=True),
                confirm_dialog=confirm_dialog,
            )
            self._subtab_panels["settings"] = self.settings_page.root

        self.test_chat = ModelTestChatDialog(
            controller,
            themes,
            on_feedback=self.models_page.set_feedback,
        )

        self.set_subtab(self.ctrl.system_subtab)

    def __getattr__(self, name: str) -> Any:
        for sub in (
            self.models_page,
            self.credentials_page,
            self.settings_page,
            self.test_chat,
        ):
            if hasattr(sub, name):
                return getattr(sub, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def apply_zoom(self, scale: float) -> None:
        self._zoom_scale = scale
        form_w = max(380, round(465 * scale))
        dpg.configure_item(self.subnav, height=max(44, round(52 * scale)))
        self.models_page.apply_zoom(scale, form_w)
        self.credentials_page.apply_zoom(scale, form_w)
        self.settings_page.apply_zoom(scale)
        self.test_chat.apply_zoom(scale)

    def set_subtab(
        self, subtab: Literal["models", "credentials", "settings"] | str
    ) -> None:
        key: SystemSubtab = (
            "credentials"
            if subtab == "credentials"
            else "settings"
            if subtab == "settings"
            else "models"
        )
        self.active_subtab = key
        for k, panel in self._subtab_panels.items():
            dpg.configure_item(panel, show=(k == key))
        for k, btn in self._subtab_btns.items():
            dpg.bind_item_theme(
                btn,
                self.themes.subtab_active if k == key else self.themes.subtab_idle,
            )

    def _on_subtab_clicked(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if user_data in {"models", "credentials", "settings"}:
            self.ctrl.open_system_tab(user_data)
            self.set_subtab(user_data)

    def _open_models_subtab(self) -> None:
        self.ctrl.open_system_tab("models")
        self.set_subtab("models")

    def _open_credentials_subtab(self) -> None:
        self.ctrl.open_system_tab("credentials")
        self.set_subtab("credentials")

    def open_model_test_chat(self, prof: ModelProfile) -> None:
        self.test_chat.open_model_test_chat(prof)

    def send_test_chat_message(self, prompt_text: str | None = None) -> None:
        self.test_chat.send_test_chat_message(prompt_text)

    def edit_model(self, profile_id: str) -> None:
        self.models_page.edit_model(profile_id)

    def save_form_model(self, *, activate: bool = True) -> ModelProfile | None:
        return self.models_page.save_form_model(activate=activate)

    def save_settings_from_inputs(self) -> None:
        self.settings_page.save_settings_from_inputs()

    def update_catalog(self, items: list[dict[str, Any]]) -> None:
        self.models_page.update_catalog(items)

    def sync_config(self) -> None:
        self.settings_page.sync_config()
        self.credentials_page.sync_config()

    def refresh(self, *, force: bool = False) -> None:
        active = self.ctrl.active_profile()
        self.models_page.refresh_hero(active)
        self.credentials_page.refresh_hero(active)

        sig = (
            active.id,
            self.models_page._protocol_filter,
            self.ctrl.config.gemini_api_key,
            tuple(
                (
                    m.id,
                    m.name,
                    m.backend,
                    m.model_id,
                    m.api_key_id,
                    bool(m.api_key.strip()),
                )
                for m in self.ctrl.config.models
            ),
            tuple(
                (k.id, k.name, k.provider, k.key) for k in self.ctrl.config.api_keys
            ),
            tuple(
                bool(getattr(self.ctrl.config, k, True))
                for _cols in NODE_COLUMNS
                for k, _lbl in _cols[1]
            ),
        )
        if not force and sig == self._models_sig:
            return
        self._models_sig = sig

        self.settings_page.refresh_toggles()
        self.models_page.refresh_rows(active)
        self.credentials_page.refresh_rows()


__all__ = [
    "CredentialsPage",
    "ModelTestChatDialog",
    "ModelsPage",
    "SettingsPage",
    "SystemView",
]
