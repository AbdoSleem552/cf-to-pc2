"""System subpage B: Multi-key API Vault and AI Retry / Busy Backoff policy."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import dearpygui.dearpygui as dpg

from ai_bridge.models import ApiKeyEntry, ModelProfile

from ....studio import StudioController
from ...theme import PALETTE, ThemeHandles
from ...widgets import ConfirmDialog, card, empty_state, heading_text, toolbar_row
from .helpers import mask_api_key, profile_summary


class CredentialsPage:
    """API Key Vault (#1 = Auto Default Key) and AI Retry Policy editor."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
        *,
        on_open_models: Callable[[], None],
        on_open_test_chat: Callable[[ModelProfile], None],
        on_request_refresh: Callable[[], None],
        confirm_dialog: ConfirmDialog | None = None,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._on_open_models = on_open_models
        self._on_open_test_chat = on_open_test_chat
        self._on_request_refresh = on_request_refresh
        self._confirm = confirm_dialog

        self._key_rows: list[int | str] = []
        self._synced_retry_sig: tuple[int, int, float] = (
            self.ctrl.config.ai_max_api_retries,
            self.ctrl.config.ai_busy_retry_attempts,
            float(self.ctrl.config.ai_busy_retry_initial_delay_s),
        )

        with dpg.group(parent=parent, show=False) as self.root:
            # Header Action Strip
            with card(themes, kind="card", height=52) as self.cred_hdr, toolbar_row():
                with dpg.group(horizontal=True):
                    heading_text("API Keys Vault & Retry Policy", themes)
                    dpg.add_spacer(width=12)
                    self.cred_status = dpg.add_text(
                        "Manage multiple API keys and retry pacing",
                        color=PALETTE["muted"],
                    )
                with dpg.group(horizontal=True):
                    cm_btn = dpg.add_button(
                        label="Manage Models ->",
                        callback=self._on_open_models,
                    )
                    dpg.bind_item_theme(cm_btn, themes.subtle_btn)
                    sr_hdr_btn = dpg.add_button(
                        label="Save Retry Policy",
                        callback=self._save_retry_policy_from_inputs,
                    )
                    dpg.bind_item_theme(sr_hdr_btn, themes.primary_btn)

            # Active Model Showcase Box
            with (
                card(themes, kind="hero", height=84) as self.settings_active_box,
                toolbar_row(),
            ):
                with dpg.group():
                    with dpg.group(horizontal=True):
                        s_badge = dpg.add_text(
                            "ACTIVE MODEL",
                            color=PALETTE["accent"],
                        )
                        if themes.small_font is not None:
                            dpg.bind_item_font(s_badge, themes.small_font)
                        dpg.add_text("|", color=PALETTE["border"])
                        self.settings_active_name_txt = heading_text(
                            "Gemini Web (Browser Tab)", themes
                        )
                        dpg.add_spacer(width=6)
                        self.settings_active_status_txt = dpg.add_text(
                            "READY",
                            color=PALETTE["success"],
                        )
                        if themes.small_font is not None:
                            dpg.bind_item_font(
                                self.settings_active_status_txt,
                                themes.small_font,
                            )

                    with dpg.group(horizontal=True):
                        dpg.add_text("ID:", color=PALETTE["subtle"])
                        self.settings_active_model_txt = dpg.add_text(
                            "gemini-web",
                            color=PALETTE["text"],
                        )
                        if themes.mono_font is not None:
                            dpg.bind_item_font(
                                self.settings_active_model_txt,
                                themes.mono_font,
                            )
                        dpg.add_text("|", color=PALETTE["border"])
                        dpg.add_text("Protocol:", color=PALETTE["subtle"])
                        self.settings_active_proto_txt = dpg.add_text(
                            "Gemini Web",
                            color=PALETTE["teal"],
                        )
                        dpg.add_text("|", color=PALETTE["border"])
                        self.settings_active_route_txt = dpg.add_text(
                            "Zero-key Chrome session",
                            color=PALETTE["muted"],
                        )

                test_set_btn = dpg.add_button(
                    label="Test Chat",
                    callback=lambda: self._on_open_test_chat(
                        self.ctrl.active_profile()
                    ),
                )
                dpg.bind_item_theme(test_set_btn, themes.success_btn)

            # Two-Pane Vault (Left) + Key Editor & Retry Policy (Right)
            with dpg.group(horizontal=True):
                with card(
                    themes, kind="card", width=-475, scrollable=True
                ) as self.cred_vault_card:
                    heading_text(
                        "API Key Vault (#1 = Auto Default Key)",
                        themes,
                        color=PALETTE["accent"],
                    )
                    dpg.add_text(
                        "Add multiple API keys. Models set to 'Auto (First Key)' use #1 (matching provider), "
                        "or choose a specific key per model in Models.",
                        color=PALETTE["muted"],
                        wrap=620,
                    )
                    dpg.add_spacer(height=4)

                    self.empty_keys_group = empty_state(
                        "No API keys saved yet.",
                        "Zero-key models (Gemini Web, Agy CLI, Codex, Qoder, OpenCode) work immediately without a key.\n"
                        "Add a Gemini or OpenAI key on the right when using Live WS, Interactions, Agent SDK, or OpenAI endpoints.",
                        themes,
                    )

                    self.api_keys_table = dpg.add_table(
                        header_row=True,
                        resizable=True,
                        scrollY=True,
                        show=False,
                        policy=dpg.mvTable_SizingStretchProp,
                        borders_innerH=True,
                        borders_outerH=True,
                    )
                    dpg.add_table_column(
                        parent=self.api_keys_table,
                        label="Priority",
                        init_width_or_weight=0.14,
                    )
                    dpg.add_table_column(
                        parent=self.api_keys_table,
                        label="Key Name",
                        init_width_or_weight=0.27,
                    )
                    dpg.add_table_column(
                        parent=self.api_keys_table,
                        label="Provider",
                        init_width_or_weight=0.13,
                    )
                    dpg.add_table_column(
                        parent=self.api_keys_table,
                        label="API Key",
                        init_width_or_weight=0.22,
                    )
                    dpg.add_table_column(
                        parent=self.api_keys_table,
                        label="Actions",
                        init_width_or_weight=0.24,
                    )

                with dpg.group():
                    with card(
                        themes,
                        kind="card",
                        width=465,
                        height=280,
                        scrollable=True,
                    ) as self.cred_form_card:
                        with dpg.group(horizontal=True):
                            heading_text("Add / Edit API Key", themes)
                            dpg.add_spacer(width=12)
                            krst_btn = dpg.add_button(
                                label="New / Reset",
                                callback=self._reset_key_form,
                            )
                            dpg.bind_item_theme(krst_btn, themes.subtle_btn)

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
                                    dpg.add_text("Key Label", color=PALETTE["muted"])
                                    self.key_form_name = dpg.add_input_text(
                                        default_value="",
                                        hint="e.g. Primary Gemini",
                                        width=-1,
                                    )
                                with dpg.group():
                                    dpg.add_text("Provider", color=PALETTE["muted"])
                                    self.key_form_provider = dpg.add_combo(
                                        items=["gemini", "openai", "all"],
                                        default_value="gemini",
                                        width=-1,
                                    )
                            with dpg.table_row():
                                with dpg.group():
                                    dpg.add_text("Key ID (Opt)", color=PALETTE["muted"])
                                    self.key_form_id = dpg.add_input_text(
                                        default_value="",
                                        hint="(auto slug)",
                                        width=-1,
                                    )
                                with dpg.group():
                                    dpg.add_text(
                                        "API Key Secret", color=PALETTE["muted"]
                                    )
                                    with dpg.group(horizontal=True):
                                        self.key_form_secret = dpg.add_input_text(
                                            default_value="",
                                            hint="AIza... / sk-...",
                                            password=True,
                                            width=-74,
                                        )
                                        dpg.add_checkbox(
                                            label="Show",
                                            default_value=False,
                                            callback=self._on_toggle_key_form_vis,
                                        )

                        with dpg.group(horizontal=True):
                            sk_btn = dpg.add_button(
                                label="Save Key",
                                callback=self._on_save_api_key,
                            )
                            dpg.bind_item_theme(sk_btn, themes.primary_btn)
                            sk1_btn = dpg.add_button(
                                label="Save as #1 First",
                                callback=self._on_save_api_key_first,
                            )
                            dpg.bind_item_theme(sk1_btn, themes.success_btn)
                            self.key_form_make_first = dpg.add_checkbox(
                                label="Make #1 First",
                                default_value=False,
                            )

                        self.key_form_feedback = dpg.add_text(
                            "Antigravity SDK, Gemini Live & Interactions require a key.",
                            color=PALETTE["muted"],
                            wrap=430,
                        )

                    with card(
                        themes, kind="card", width=465, scrollable=True
                    ) as self.cred_retry_card:
                        with dpg.group(horizontal=True):
                            heading_text(
                                "AI Retry & Busy Backoff",
                                themes,
                                color=PALETTE["blue"],
                            )
                            dpg.add_spacer(width=8)
                            sr_btn = dpg.add_button(
                                label="Save Retry Policy",
                                callback=self._save_retry_policy_from_inputs,
                            )
                            dpg.bind_item_theme(sr_btn, themes.primary_btn)
                        dpg.add_text(
                            "Attempts & initial backoff when backends return 429 or busy.",
                            color=PALETTE["muted"],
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
                            dpg.add_table_column()
                            with dpg.table_row():
                                with dpg.group():
                                    dpg.add_text(
                                        "Max API Retries", color=PALETTE["muted"]
                                    )
                                    self.cfg_api_retries = dpg.add_input_int(
                                        default_value=self.ctrl.config.ai_max_api_retries,
                                        min_value=0,
                                        step=0,
                                        width=-1,
                                    )
                                with dpg.group():
                                    dpg.add_text(
                                        "Busy Attempts", color=PALETTE["muted"]
                                    )
                                    self.cfg_busy_attempts = dpg.add_input_int(
                                        default_value=self.ctrl.config.ai_busy_retry_attempts,
                                        min_value=1,
                                        step=0,
                                        width=-1,
                                    )
                                with dpg.group():
                                    dpg.add_text(
                                        "Busy Delay (s)", color=PALETTE["muted"]
                                    )
                                    self.cfg_busy_delay = dpg.add_input_float(
                                        default_value=self.ctrl.config.ai_busy_retry_initial_delay_s,
                                        min_value=0.5,
                                        step=0.0,
                                        format="%.1f",
                                        width=-1,
                                    )

                        dpg.add_spacer(height=2)

    def apply_zoom(self, scale: float, form_w: int) -> None:
        dpg.configure_item(self.cred_hdr, height=max(44, round(52 * scale)))
        dpg.configure_item(self.settings_active_box, height=max(72, round(84 * scale)))
        dpg.configure_item(self.cred_vault_card, width=-(form_w + 10))
        dpg.configure_item(
            self.cred_form_card, width=form_w, height=max(240, round(280 * scale))
        )
        dpg.configure_item(self.cred_retry_card, width=form_w)

    def sync_config(self) -> None:
        cur_retry = (
            self.ctrl.config.ai_max_api_retries,
            self.ctrl.config.ai_busy_retry_attempts,
            float(self.ctrl.config.ai_busy_retry_initial_delay_s),
        )
        if cur_retry != self._synced_retry_sig:
            dpg.set_value(self.cfg_api_retries, cur_retry[0])
            dpg.set_value(self.cfg_busy_attempts, cur_retry[1])
            dpg.set_value(self.cfg_busy_delay, cur_retry[2])
            self._synced_retry_sig = cur_retry

    def _on_toggle_key_form_vis(self, _sender: int | str, app_data: Any) -> None:
        dpg.configure_item(self.key_form_secret, password=not bool(app_data))

    def _reset_key_form(self) -> None:
        dpg.set_value(self.key_form_id, "")
        dpg.set_value(self.key_form_name, "")
        dpg.set_value(self.key_form_provider, "gemini")
        dpg.set_value(self.key_form_secret, "")
        dpg.set_value(self.key_form_make_first, False)
        dpg.configure_item(
            self.key_form_feedback,
            default_value="Enter a label and API key secret, then click Save Key.",
            color=PALETTE["muted"],
        )

    def _next_api_key_id(self, name: str) -> str:
        existing = {entry.id for entry in self.ctrl.config.api_keys}
        slug = "".join(
            ch if (ch.isalnum() or ch in "-_") else "-"
            for ch in name.strip().lower()
        ).strip("-_")
        if slug and slug not in existing:
            return slug
        idx = len(self.ctrl.config.api_keys) + 1
        while f"key-{idx}" in existing:
            idx += 1
        return f"key-{idx}"

    def _save_api_key_from_form(
        self, *, force_first: bool = False
    ) -> ApiKeyEntry | None:
        name = str(dpg.get_value(self.key_form_name) or "").strip()
        secret = str(dpg.get_value(self.key_form_secret) or "").strip()
        if not secret:
            dpg.configure_item(
                self.key_form_feedback,
                default_value="API key secret is required.",
                color=PALETTE["error"],
            )
            return None
        raw_id = str(dpg.get_value(self.key_form_id) or "").strip()
        key_id = raw_id or self._next_api_key_id(name or "key")
        provider = (
            str(dpg.get_value(self.key_form_provider) or "gemini").strip().lower()
        )
        make_first = force_first or bool(dpg.get_value(self.key_form_make_first))
        entry = ApiKeyEntry(
            id=key_id,
            name=name or key_id,
            key=secret,
            provider=provider
            if provider in {"gemini", "openai", "all"}
            else "gemini",
        )
        saved = self.ctrl.save_api_key_entry(entry, make_first=make_first)
        dpg.set_value(self.key_form_id, saved.id)
        dpg.configure_item(
            self.key_form_feedback,
            default_value=f"Saved key '{saved.name}' [{saved.id}].",
            color=PALETTE["success"],
        )
        dpg.configure_item(
            self.cred_status,
            default_value=f"Saved '{saved.name}' to API Vault",
            color=PALETTE["success"],
        )
        self._on_request_refresh()
        return saved

    def _on_save_api_key(self) -> None:
        self._save_api_key_from_form(force_first=False)

    def _on_save_api_key_first(self) -> None:
        self._save_api_key_from_form(force_first=True)

    def _on_promote_api_key(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.promote_api_key_first(user_data)
            dpg.configure_item(
                self.cred_status,
                default_value=f"Promoted '{user_data}' as #1 First Key",
                color=PALETTE["success"],
            )
            self._on_request_refresh()

    def _on_edit_api_key(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if not isinstance(user_data, str) or not user_data:
            return
        entry = next((k for k in self.ctrl.config.api_keys if k.id == user_data), None)
        if entry is None:
            return
        dpg.set_value(self.key_form_id, entry.id)
        dpg.set_value(self.key_form_name, entry.name)
        dpg.set_value(self.key_form_provider, entry.provider)
        dpg.set_value(self.key_form_secret, entry.key)
        dpg.set_value(
            self.key_form_make_first,
            bool(
                self.ctrl.config.api_keys
                and self.ctrl.config.api_keys[0].id == entry.id
            ),
        )
        dpg.configure_item(
            self.key_form_feedback,
            default_value=f"Editing '{entry.name}' [{entry.id}].",
            color=PALETTE["blue"],
        )

    def _delete_key_now(self, key_id: str) -> None:
        self.ctrl.delete_api_key_entry(key_id)
        dpg.configure_item(
            self.cred_status,
            default_value=f"Removed key '{key_id}' from vault",
            color=PALETTE["warn"],
        )
        self._on_request_refresh()

    def _on_delete_api_key(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if not isinstance(user_data, str) or not user_data:
            return
        entry = next((k for k in self.ctrl.config.api_keys if k.id == user_data), None)
        label = f"'{entry.name}' ({entry.id})" if entry is not None else f"'{user_data}'"
        kid = user_data
        if self._confirm is not None:
            self._confirm.ask(
                title="Delete API Key?",
                message=f"Remove API key {label} from your saved vault?",
                confirm_label="Delete Key",
                on_confirm=lambda: self._delete_key_now(kid),
            )
        else:
            self._delete_key_now(kid)

    def _save_retry_policy_from_inputs(self) -> None:
        retries = max(0, int(dpg.get_value(self.cfg_api_retries) or 0))
        attempts = max(1, int(dpg.get_value(self.cfg_busy_attempts) or 1))
        delay = max(0.5, float(dpg.get_value(self.cfg_busy_delay) or 4.0))
        self.ctrl.save_ai_retry_policy(
            api_retries=retries, busy_attempts=attempts, busy_delay_sec=delay
        )
        self._synced_retry_sig = (
            self.ctrl.config.ai_max_api_retries,
            self.ctrl.config.ai_busy_retry_attempts,
            float(self.ctrl.config.ai_busy_retry_initial_delay_s),
        )
        dpg.configure_item(
            self.cred_status,
            default_value=f"Saved retry policy to {self.ctrl.config_path.name}",
            color=PALETTE["success"],
        )
        self._on_request_refresh()

    def refresh_hero(self, active: ModelProfile) -> None:
        proto_lbl, proto_col, status_lbl, status_col, route_txt = profile_summary(
            self.ctrl, active
        )
        short_route = route_txt if len(route_txt) <= 34 else f"{route_txt[:31]}..."
        dpg.configure_item(self.settings_active_name_txt, default_value=active.name)
        dpg.configure_item(
            self.settings_active_status_txt,
            default_value=status_lbl,
            color=status_col,
        )
        dpg.configure_item(
            self.settings_active_model_txt, default_value=active.model_id
        )
        dpg.configure_item(
            self.settings_active_proto_txt, default_value=proto_lbl, color=proto_col
        )
        dpg.configure_item(self.settings_active_route_txt, default_value=short_route)

    def refresh_rows(self) -> None:
        for r in self._key_rows:
            if dpg.does_item_exist(r):
                dpg.delete_item(r)
        self._key_rows.clear()

        has_keys = bool(self.ctrl.config.api_keys)
        dpg.configure_item(self.empty_keys_group, show=not has_keys)
        dpg.configure_item(self.api_keys_table, show=has_keys)

        for idx, entry in enumerate(self.ctrl.config.api_keys, start=1):
            is_first = idx == 1
            with dpg.table_row(parent=self.api_keys_table) as row_id:
                self._key_rows.append(row_id)
                dpg.add_text(
                    "#1 (First)" if is_first else f"#{idx}",
                    color=PALETTE["success"] if is_first else PALETTE["muted"],
                )
                dpg.add_text(
                    f"{entry.name} [{entry.id}]",
                    color=PALETTE["text"] if is_first else (218, 216, 210, 255),
                )
                dpg.add_text(entry.provider, color=PALETTE["teal"])
                dpg.add_text(mask_api_key(entry.key), color=PALETTE["muted"])
                with dpg.group(horizontal=True):
                    if not is_first:
                        p_btn = dpg.add_button(
                            label="Set #1",
                            user_data=entry.id,
                            callback=self._on_promote_api_key,
                        )
                        dpg.bind_item_theme(p_btn, self.themes.success_btn)
                    ke_btn = dpg.add_button(
                        label="Edit",
                        user_data=entry.id,
                        callback=self._on_edit_api_key,
                    )
                    kd_btn = dpg.add_button(
                        label="Del",
                        user_data=entry.id,
                        callback=self._on_delete_api_key,
                    )
                    dpg.bind_item_theme(ke_btn, self.themes.secondary_btn)
                    dpg.bind_item_theme(kd_btn, self.themes.danger_btn)
