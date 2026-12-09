"""System subpage A: AI Models & Protocols catalog and Model Profile Studio editor."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import dearpygui.dearpygui as dpg

from ai_bridge.backends import list_backends
from ai_bridge.models import (
    THINKING_LEVELS,
    ModelProfile,
    backend_uses_api_key,
    infer_backend_for_model,
)

from ....studio import StudioController
from ...theme import BACKEND_COLORS, PALETTE, RGBA, ThemeHandles
from ...widgets import ConfirmDialog, card, heading_text, toolbar_row
from .helpers import (
    PROTOCOL_FILTERS,
    profile_summary,
    resolve_key_source_label,
)


class ModelsPage:
    """AI Models & Protocols table, active-model hero showcase, and profile editor."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
        *,
        on_open_test_chat: Callable[[ModelProfile], None],
        on_open_credentials: Callable[[], None],
        on_request_refresh: Callable[[], None],
        confirm_dialog: ConfirmDialog | None = None,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._on_open_test_chat = on_open_test_chat
        self._on_open_credentials = on_open_credentials
        self._on_request_refresh = on_request_refresh
        self._confirm = confirm_dialog

        self._model_rows: list[int | str] = []
        self._key_combo_map: dict[str, str] = {"Auto (First Key)": ""}
        self._filter_btns: dict[str, int | str] = {}
        self._protocol_filter: str = "all"

        with dpg.group(parent=parent) as self.root:
            # Active Model Hero Showcase Card
            with card(themes, kind="hero", height=86) as self.hero, toolbar_row():
                with dpg.group():
                    with dpg.group(horizontal=True):
                        hdr_badge = dpg.add_text(
                            "ACTIVE MODEL", color=PALETTE["accent"]
                        )
                        if themes.small_font is not None:
                            dpg.bind_item_font(hdr_badge, themes.small_font)
                        dpg.add_text("|", color=PALETTE["border"])
                        self.hero_name_txt = heading_text(
                            "Gemini Web (Browser Tab)", themes
                        )
                        dpg.add_spacer(width=8)
                        self.hero_status_txt = dpg.add_text(
                            "READY", color=PALETTE["success"]
                        )
                        if themes.small_font is not None:
                            dpg.bind_item_font(
                                self.hero_status_txt, themes.small_font
                            )

                    with dpg.group(horizontal=True):
                        dpg.add_text("ID:", color=PALETTE["subtle"])
                        self.hero_model_id_txt = dpg.add_text(
                            "gemini-web", color=PALETTE["text"]
                        )
                        if themes.mono_font is not None:
                            dpg.bind_item_font(
                                self.hero_model_id_txt, themes.mono_font
                            )
                        dpg.add_text("|", color=PALETTE["border"])
                        dpg.add_text("Protocol:", color=PALETTE["subtle"])
                        self.hero_proto_txt = dpg.add_text(
                            "Gemini Web (gemini_web)", color=PALETTE["teal"]
                        )
                        dpg.add_text("|", color=PALETTE["border"])
                        dpg.add_text("Route:", color=PALETTE["subtle"])
                        self.hero_hint_txt = dpg.add_text(
                            "Zero-key Chrome session", color=PALETTE["muted"]
                        )

                with dpg.group(horizontal=True):
                    test_act_btn = dpg.add_button(
                        label="Test Active Model",
                        callback=self._test_active_model,
                    )
                    dpg.bind_item_theme(test_act_btn, themes.success_btn)
                    edit_act_btn = dpg.add_button(
                        label="Edit Profile",
                        callback=self._edit_active_model,
                    )
                    dpg.bind_item_theme(edit_act_btn, themes.secondary_btn)

            # Main Split: Models Catalog (Left) + Studio Editor (Right)
            with dpg.group(horizontal=True):
                with card(
                    themes, kind="card", width=-475, scrollable=True
                ) as self.list_card:
                    heading_text("Configured Model Profiles", themes)
                    with dpg.group(horizontal=True):
                        for fkey, flbl in PROTOCOL_FILTERS:
                            fbtn = dpg.add_button(
                                label=flbl,
                                user_data=fkey,
                                callback=self._on_filter_clicked,
                            )
                            self._filter_btns[fkey] = fbtn

                    with card(themes, kind="subcard", height=44):
                        self.model_feedback = dpg.add_text(
                            "Click 'Use' to activate a model, or 'Test' to check live response latency.",
                            color=PALETTE["muted"],
                        )

                    self.models_table = dpg.add_table(
                        header_row=True,
                        resizable=True,
                        scrollY=True,
                        policy=dpg.mvTable_SizingStretchProp,
                        borders_innerH=True,
                        borders_outerH=True,
                    )
                    dpg.add_table_column(
                        parent=self.models_table,
                        label="Status",
                        init_width_or_weight=0.08,
                    )
                    dpg.add_table_column(
                        parent=self.models_table,
                        label="Profile Name",
                        init_width_or_weight=0.22,
                    )
                    dpg.add_table_column(
                        parent=self.models_table,
                        label="Protocol",
                        init_width_or_weight=0.12,
                    )
                    dpg.add_table_column(
                        parent=self.models_table,
                        label="Model ID",
                        init_width_or_weight=0.19,
                    )
                    dpg.add_table_column(
                        parent=self.models_table,
                        label="API Key",
                        init_width_or_weight=0.14,
                    )
                    dpg.add_table_column(
                        parent=self.models_table,
                        label="Actions",
                        init_width_or_weight=0.25,
                    )

                # Add / Edit Model Studio Card
                with card(
                    themes, kind="card", width=465, scrollable=True
                ) as self.form_card:
                    with dpg.group(horizontal=True):
                        heading_text("Model Profile Studio", themes)
                        dpg.add_spacer(width=12)
                        rst_btn = dpg.add_button(
                            label="New / Reset",
                            callback=self._reset_model_form,
                        )
                        dpg.bind_item_theme(rst_btn, themes.subtle_btn)

                    dpg.add_text("Google Live Catalog Import", color=PALETTE["teal"])
                    with dpg.group(horizontal=True):
                        self.catalog_combo = dpg.add_combo(
                            items=[p.model_id for p in self.ctrl.config.models],
                            width=-138,
                        )
                        fetch_btn = dpg.add_button(
                            label="Fetch",
                            callback=self.ctrl.fetch_google_catalog_async,
                        )
                        dpg.bind_item_theme(fetch_btn, themes.secondary_btn)
                        load_btn = dpg.add_button(
                            label="Load",
                            callback=self._load_catalog_selection,
                        )
                        dpg.bind_item_theme(load_btn, themes.secondary_btn)

                    dpg.add_text(
                        "Profile Identity & Protocol", color=PALETTE["accent"]
                    )
                    backend_names = [b.name for b in list_backends()]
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
                                dpg.add_text("Protocol Backend", color=PALETTE["muted"])
                                self.form_backend = dpg.add_combo(
                                    items=backend_names,
                                    default_value="gemini_web"
                                    if "gemini_web" in backend_names
                                    else backend_names[0],
                                    width=-1,
                                    callback=self._on_backend_changed,
                                )
                            with dpg.group():
                                dpg.add_text("Thinking Level", color=PALETTE["muted"])
                                self.form_thinking = dpg.add_combo(
                                    items=list(THINKING_LEVELS),
                                    default_value="",
                                    width=-1,
                                )
                        with dpg.table_row():
                            with dpg.group():
                                dpg.add_text("Display Name", color=PALETTE["muted"])
                                self.form_name = dpg.add_input_text(
                                    default_value="",
                                    hint="e.g. Gemini 4 Carbon",
                                    width=-1,
                                )
                            with dpg.group():
                                dpg.add_text(
                                    "Profile ID (Slug)", color=PALETTE["muted"]
                                )
                                self.form_id = dpg.add_input_text(
                                    default_value="",
                                    hint="(auto from Model ID)",
                                    width=-1,
                                )
                        with dpg.table_row():
                            with dpg.group():
                                dpg.add_text("Model ID", color=PALETTE["muted"])
                                self.form_model_id = dpg.add_input_text(
                                    default_value="gemini-web", width=-1
                                )
                            with dpg.group():
                                dpg.add_text("API Version", color=PALETTE["muted"])
                                self.form_api_ver = dpg.add_input_text(
                                    default_value="", hint="e.g. v1beta", width=-1
                                )

                    with dpg.group(show=False) as self.form_endpoint_section:
                        dpg.add_separator()
                        dpg.add_text("Custom Endpoint", color=PALETTE["muted"])
                        dpg.add_text("Base URL (OpenAI)", color=PALETTE["muted"])
                        self.form_base_url = dpg.add_input_text(
                            default_value="",
                            hint="https://api.openai.com/v1",
                            width=-1,
                        )

                    with dpg.group(show=False) as self.form_api_section:
                        dpg.add_separator()
                        with toolbar_row():
                            dpg.add_text(
                                "API Credentials (Auto = #1 First Key)",
                                color=PALETTE["accent"],
                            )
                            mk_btn = dpg.add_button(
                                label="Manage Keys ->",
                                callback=self._on_open_credentials,
                            )
                            dpg.bind_item_theme(mk_btn, themes.subtle_btn)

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
                                        "Assigned Key", color=PALETTE["muted"]
                                    )
                                    self.form_api_key_combo = dpg.add_combo(
                                        items=["Auto (First Key)"],
                                        default_value="Auto (First Key)",
                                        width=-1,
                                    )
                                with dpg.group():
                                    dpg.add_text(
                                        "Inline Override (Opt)",
                                        color=PALETTE["muted"],
                                    )
                                    with dpg.group(horizontal=True):
                                        self.form_api_key = dpg.add_input_text(
                                            default_value="",
                                            hint="Optional key",
                                            password=True,
                                            width=-74,
                                        )
                                        dpg.add_checkbox(
                                            label="Show",
                                            default_value=False,
                                            callback=self._on_toggle_profile_key_vis,
                                        )

                    with dpg.group(horizontal=True):
                        sa_btn = dpg.add_button(
                            label="Save & Activate",
                            callback=self._on_save_and_activate_model,
                        )
                        dpg.bind_item_theme(sa_btn, themes.primary_btn)
                        so_btn = dpg.add_button(
                            label="Save Profile",
                            callback=self._on_save_model_only,
                        )
                        dpg.bind_item_theme(so_btn, themes.secondary_btn)
                        tst_btn = dpg.add_button(
                            label="Test Connection",
                            callback=self._test_form_model,
                        )
                        dpg.bind_item_theme(tst_btn, themes.success_btn)

                    self._sync_api_key_combo_items()
                    self._sync_form_visibility()

        self._update_filter_themes()

    def apply_zoom(self, scale: float, form_w: int) -> None:
        dpg.configure_item(self.hero, height=max(74, round(86 * scale)))
        dpg.configure_item(self.form_card, width=form_w)
        dpg.configure_item(self.list_card, width=-(form_w + 10))

    def set_feedback(self, text: str, col: RGBA) -> None:
        dpg.configure_item(self.model_feedback, default_value=text, color=col)

    def _update_filter_themes(self) -> None:
        for fkey, btn in self._filter_btns.items():
            dpg.bind_item_theme(
                btn,
                self.themes.subtab_active
                if fkey == self._protocol_filter
                else self.themes.subtle_btn,
            )

    def _on_filter_clicked(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self._protocol_filter = user_data
            self._update_filter_themes()
            self._on_request_refresh()

    def _on_select_model(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.select_model_profile(user_data)

    def _on_test_model(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            prof = next(
                (m for m in self.ctrl.config.models if m.id == user_data), None
            )
            if prof is not None:
                self._on_open_test_chat(prof)

    def _on_edit_model(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.edit_model(user_data)

    def _on_delete_model(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if not isinstance(user_data, str) or not user_data:
            return
        prof = next((m for m in self.ctrl.config.models if m.id == user_data), None)
        label = f"'{prof.name}' ({prof.id})" if prof is not None else f"'{user_data}'"
        pid = user_data
        if self._confirm is not None:
            self._confirm.ask(
                title="Delete Model Profile?",
                message=f"Remove model profile {label} from config.json?",
                confirm_label="Delete Profile",
                on_confirm=lambda: self.ctrl.delete_model_profile(pid),
            )
        else:
            self.ctrl.delete_model_profile(pid)

    def _on_save_and_activate_model(self) -> None:
        self.save_form_model(activate=True)

    def _on_save_model_only(self) -> None:
        self.save_form_model(activate=False)

    def _on_toggle_profile_key_vis(self, _sender: int | str, app_data: Any) -> None:
        dpg.configure_item(self.form_api_key, password=not bool(app_data))

    def _sync_form_visibility(self) -> None:
        backend = str(dpg.get_value(self.form_backend) or "").strip()
        dpg.configure_item(
            self.form_endpoint_section, show=(backend == "openai_compatible")
        )
        dpg.configure_item(self.form_api_section, show=backend_uses_api_key(backend))

    def _sync_api_key_combo_items(self, selected_key_id: str | None = None) -> None:
        current_label = str(
            dpg.get_value(self.form_api_key_combo) or "Auto (First Key)"
        )
        target_id = (
            selected_key_id.strip()
            if selected_key_id is not None
            else self._key_combo_map.get(current_label, "")
        )
        mapping: dict[str, str] = {"Auto (First Key)": ""}
        items: list[str] = ["Auto (First Key)"]
        selected_label = "Auto (First Key)"
        for entry in self.ctrl.config.api_keys:
            base = f"{entry.name} [{entry.id}]"
            label = base
            suffix = 2
            while label in mapping:
                label = f"{base} ({suffix})"
                suffix += 1
            mapping[label] = entry.id
            items.append(label)
            if target_id and entry.id == target_id:
                selected_label = label
        self._key_combo_map = mapping
        dpg.configure_item(self.form_api_key_combo, items=items)
        dpg.set_value(self.form_api_key_combo, selected_label)

    def _reset_model_form(self) -> None:
        dpg.set_value(self.form_id, "")
        dpg.set_value(self.form_name, "")
        dpg.set_value(self.form_model_id, "")
        dpg.set_value(self.form_api_ver, "")
        dpg.set_value(self.form_thinking, "")
        dpg.set_value(self.form_base_url, "")
        dpg.set_value(self.form_api_key, "")
        self._sync_api_key_combo_items("")
        self._sync_form_visibility()

    def _test_active_model(self) -> None:
        self._on_open_test_chat(self.ctrl.active_profile())

    def _edit_active_model(self) -> None:
        self.edit_model(self.ctrl.active_profile().id)

    def _on_backend_changed(self) -> None:
        backend = str(dpg.get_value(self.form_backend) or "")
        if backend == "genai_live":
            if not str(dpg.get_value(self.form_api_ver) or "").strip():
                dpg.set_value(self.form_api_ver, "v1beta")
            if not str(dpg.get_value(self.form_thinking) or "").strip():
                dpg.set_value(self.form_thinking, "MEDIUM")
        elif backend == "openai_compatible":
            if not str(dpg.get_value(self.form_base_url) or "").strip():
                dpg.set_value(self.form_base_url, "https://api.openai.com/v1")
        elif (
            backend == "gemini_web"
            and not str(dpg.get_value(self.form_model_id) or "").strip()
        ):
            dpg.set_value(self.form_model_id, "gemini-web")
        elif backend == "antigravity_cli":
            cur_id = str(dpg.get_value(self.form_model_id) or "").strip()
            if not cur_id or cur_id in {
                "gemini-web",
                "default",
                "Auto",
                "opencode/deepseek-v4.1-flash-free",
            }:
                dpg.set_value(self.form_model_id, "gemini-4-hydrogen-medium")
        elif backend == "codex_cli":
            cur_id = str(dpg.get_value(self.form_model_id) or "").strip()
            if not cur_id or cur_id in {
                "gemini-web",
                "gemini-4-hydrogen-medium",
                "Auto",
                "opencode/deepseek-v4.1-flash-free",
            }:
                dpg.set_value(self.form_model_id, "default")
        elif backend == "qoder_cli":
            cur_id = str(dpg.get_value(self.form_model_id) or "").strip()
            if not cur_id or cur_id in {
                "gemini-web",
                "gemini-4-hydrogen-medium",
                "default",
                "opencode/deepseek-v4.1-flash-free",
            }:
                dpg.set_value(self.form_model_id, "Auto")
        elif backend == "opencode_cli":
            cur_id = str(dpg.get_value(self.form_model_id) or "").strip()
            if not cur_id or cur_id in {
                "gemini-web",
                "gemini-4-hydrogen-medium",
                "default",
                "Auto",
            }:
                dpg.set_value(self.form_model_id, "opencode/deepseek-v4.1-flash-free")
        self._sync_form_visibility()

    def _load_catalog_selection(self) -> None:
        model_id = str(dpg.get_value(self.catalog_combo) or "").strip()
        if not model_id:
            return
        info = self.ctrl.discovered_google_models.get(model_id)
        if info is not None:
            backend = str(info.get("recommended_backend") or "genai_standard")
            api_ver = str(info.get("api_version") or "")
            thinking = str(info.get("thinking_level") or "")
            name = str(info.get("name") or model_id)
        else:
            backend, api_ver, thinking = infer_backend_for_model(model_id)
            name = model_id
        dpg.set_value(self.form_id, model_id)
        dpg.set_value(self.form_model_id, model_id)
        dpg.set_value(self.form_name, name)
        dpg.set_value(self.form_backend, backend)
        dpg.set_value(self.form_api_ver, api_ver)
        dpg.set_value(self.form_thinking, thinking)
        self._sync_form_visibility()

    def _profile_from_form(self) -> ModelProfile:
        model_id = str(dpg.get_value(self.form_model_id) or "").strip()
        if not model_id:
            raise ValueError("Model ID is required.")
        pid = str(dpg.get_value(self.form_id) or "").strip() or model_id
        name = str(dpg.get_value(self.form_name) or "").strip() or model_id
        backend = str(dpg.get_value(self.form_backend) or "gemini_web").strip()
        uses_key = backend_uses_api_key(backend)
        combo_label = str(
            dpg.get_value(self.form_api_key_combo) or "Auto (First Key)"
        )
        api_key_id = self._key_combo_map.get(combo_label, "") if uses_key else ""
        api_key = str(dpg.get_value(self.form_api_key) or "").strip() if uses_key else ""
        base_url = (
            str(dpg.get_value(self.form_base_url) or "").strip()
            if backend == "openai_compatible"
            else ""
        )
        return ModelProfile(
            id=pid,
            name=name,
            backend=backend,
            model_id=model_id,
            api_version=str(dpg.get_value(self.form_api_ver) or "").strip(),
            thinking_level=str(dpg.get_value(self.form_thinking) or "").strip().upper(),
            base_url=base_url,
            api_key=api_key,
            api_key_id=api_key_id,
            enabled=True,
        )

    def save_form_model(self, *, activate: bool = True) -> ModelProfile | None:
        try:
            prof = self._profile_from_form()
        except ValueError as exc:
            self.set_feedback(str(exc), PALETTE["error"])
            return None
        saved = self.ctrl.save_model_profile(prof, activate=activate)
        self.set_feedback(
            f"Saved model '{saved.name}' [{saved.backend}].",
            PALETTE["success"],
        )
        self._on_request_refresh()
        return saved

    def edit_model(self, profile_id: str) -> None:
        prof = next((m for m in self.ctrl.config.models if m.id == profile_id), None)
        if prof is None:
            return
        dpg.set_value(self.form_id, prof.id)
        dpg.set_value(self.form_name, prof.name)
        dpg.set_value(self.form_backend, prof.backend)
        dpg.set_value(self.form_model_id, prof.model_id)
        dpg.set_value(self.form_api_ver, prof.api_version)
        dpg.set_value(self.form_thinking, prof.thinking_level)
        dpg.set_value(self.form_base_url, prof.base_url)
        dpg.set_value(self.form_api_key, prof.api_key)
        self._sync_api_key_combo_items(prof.api_key_id)
        self._sync_form_visibility()

    def _test_form_model(self) -> None:
        try:
            prof = self._profile_from_form()
        except ValueError as exc:
            self.set_feedback(str(exc), PALETTE["error"])
            return
        self._on_open_test_chat(prof)

    def update_catalog(self, items: list[dict[str, Any]]) -> None:
        ids = [str(item["id"]) for item in items if item.get("id")]
        if ids:
            dpg.configure_item(self.catalog_combo, items=ids)
            dpg.set_value(self.catalog_combo, ids[0])
            self.set_feedback(
                f"Fetched {len(ids)} Google models. Select one and click Load.",
                PALETTE["success"],
            )

    def refresh_hero(self, active: ModelProfile) -> None:
        proto_lbl, proto_col, status_lbl, status_col, route_txt = profile_summary(
            self.ctrl, active
        )
        dpg.configure_item(self.hero_name_txt, default_value=active.name)
        dpg.configure_item(self.hero_model_id_txt, default_value=active.model_id)
        dpg.configure_item(
            self.hero_proto_txt,
            default_value=f"{proto_lbl} ({active.backend})",
            color=proto_col,
        )
        dpg.configure_item(
            self.hero_status_txt, default_value=status_lbl, color=status_col
        )
        dpg.configure_item(self.hero_hint_txt, default_value=route_txt)

    def refresh_rows(self, active: ModelProfile) -> None:
        self._sync_api_key_combo_items()
        for r in self._model_rows:
            if dpg.does_item_exist(r):
                dpg.delete_item(r)
        self._model_rows.clear()

        for prof in self.ctrl.config.models:
            if (
                self._protocol_filter != "all"
                and prof.backend != self._protocol_filter
            ):
                continue
            is_act = prof.id == active.id
            b_col = BACKEND_COLORS.get(prof.backend, PALETTE["muted"])
            key_lbl = resolve_key_source_label(self.ctrl, prof)
            key_col = (
                PALETTE["warn"]
                if key_lbl == "KEY NEEDED"
                else PALETTE["muted"]
                if not backend_uses_api_key(prof.backend)
                else PALETTE["teal"]
            )
            with dpg.table_row(parent=self.models_table) as row_id:
                self._model_rows.append(row_id)
                use_btn = dpg.add_button(
                    label="Active" if is_act else "Use",
                    user_data=prof.id,
                    callback=self._on_select_model,
                )
                dpg.bind_item_theme(
                    use_btn,
                    self.themes.success_btn if is_act else self.themes.secondary_btn,
                )
                dpg.add_text(
                    prof.name,
                    color=PALETTE["text"] if is_act else (218, 216, 210, 255),
                )
                dpg.add_text(prof.backend, color=b_col)
                dpg.add_text(prof.model_id, color=PALETTE["muted"])
                short_key_lbl = (
                    key_lbl if len(key_lbl) <= 15 else f"{key_lbl[:13]}.."
                )
                dpg.add_text(short_key_lbl, color=key_col)
                with dpg.group(horizontal=True):
                    t_btn = dpg.add_button(
                        label="Test",
                        user_data=prof.id,
                        callback=self._on_test_model,
                    )
                    e_btn = dpg.add_button(
                        label="Edit",
                        user_data=prof.id,
                        callback=self._on_edit_model,
                    )
                    d_btn = dpg.add_button(
                        label="Del",
                        user_data=prof.id,
                        callback=self._on_delete_model,
                    )
                    dpg.bind_item_theme(t_btn, self.themes.secondary_btn)
                    dpg.bind_item_theme(e_btn, self.themes.secondary_btn)
                    dpg.bind_item_theme(d_btn, self.themes.danger_btn)
