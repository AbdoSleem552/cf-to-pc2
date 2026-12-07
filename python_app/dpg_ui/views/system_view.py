"""Stage 4: Modern AI Models & Protocols Manager + App, Rate-Limit & PC^2 Settings."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import dearpygui.dearpygui as dpg

from ai_bridge.backends import list_backends
from ai_bridge.models import (
    THINKING_LEVELS,
    ModelProfile,
    infer_backend_for_model,
)

from ...app_state import StudioController, SystemSubtab, open_path_in_os
from ...config import REPO_ROOT
from ..theme import PALETTE, ThemeHandles

_NODE_COLUMNS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "AI Preparation & Tests",
        (
            ("enable_ai_detect_type", "Detect Problem Type (AI)"),
            ("enable_pdf_extract", "Extract PDF Statement (AI)"),
            ("enable_ai_generate_tests", "Generate Standard Tests (AI)"),
            ("enable_dump_solutions", "Dump CF Solutions (AC/WA/TLE/RE)"),
        ),
    ),
    (
        "PC^2 Execution & Verification",
        (
            ("enable_run_ac_pc2", "Run AC Solutions in PC^2"),
            ("enable_verify_outputs", "Verify & Average Outputs"),
            ("enable_check_wa", "Check WA Solutions in PC^2"),
            ("enable_check_tle", "Check TLE Solutions in PC^2"),
            ("enable_check_re", "Check RE Solutions in PC^2"),
        ),
    ),
    (
        "Specialized Problem Branches",
        (
            ("enable_custom_checker_pipeline", "Custom Checker Pipeline"),
            ("enable_interactive_pipeline", "Interactive Pipeline"),
            ("enable_communication_pipeline", "Communication Pipeline"),
            ("enable_output_only_pipeline", "Output-Only Pipeline"),
        ),
    ),
)

_BACKEND_COLORS: dict[str, tuple[int, int, int, int]] = {
    "gemini_web": PALETTE["teal"],
    "antigravity": PALETTE["blue"],
    "genai_live": PALETTE["purple"],
    "genai_standard": PALETTE["accent"],
    "openai_compatible": PALETTE["warn"],
}

_PROTOCOL_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "All"),
    ("gemini_web", "Gemini Web"),
    ("antigravity", "Antigravity"),
    ("genai_live", "Live WS"),
    ("genai_standard", "Interactions"),
    ("openai_compatible", "OpenAI HTTP"),
)

_SUBTABS: tuple[tuple[SystemSubtab, str], ...] = (
    ("models", "AI Models & Protocols"),
    ("settings", "App, Rate-Limit & PC^2 Settings"),
)


class SystemView:
    """Fourth workflow stage: configure AI models/protocols and app/PC^2 settings."""

    def __init__(
        self,
        parent: int | str,
        controller: StudioController,
        themes: ThemeHandles,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._model_rows: list[int | str] = []
        self._node_chks: dict[str, int | str] = {}
        self._subtab_btns: dict[SystemSubtab, int | str] = {}
        self._subtab_panels: dict[SystemSubtab, int | str] = {}
        self._filter_btns: dict[str, int | str] = {}
        self._protocol_filter: str = "all"
        self.active_subtab: SystemSubtab = "models"
        self._models_sig: tuple[object, ...] = ()

        with dpg.group(parent=parent) as self.root:
            # Top Modern Sub-Navigation Pill Strip
            with dpg.child_window(
                height=52, border=True, no_scrollbar=True, no_scroll_with_mouse=True
            ) as subnav:
                dpg.bind_item_theme(subnav, themes.subcard_child)
                with dpg.group(horizontal=True):
                    for tab_key, label in _SUBTABS:
                        btn = dpg.add_button(
                            label=label,
                            user_data=tab_key,
                            callback=self._on_subtab_clicked,
                        )
                        self._subtab_btns[tab_key] = btn
                    dpg.add_spacer(width=20)
                    dpg.add_text(
                        "Gemini Web runs zero-key via your Chrome tab; switch protocols anytime.",
                        color=PALETTE["muted"],
                    )

            # ════════════════════════════════════════════════════════════════
            # Subpage A: AI Models & Protocols
            # ════════════════════════════════════════════════════════════════
            with dpg.group() as models_panel:
                self._subtab_panels["models"] = models_panel

                # Active Model Hero Showcase Card
                with dpg.child_window(
                    height=84,
                    border=True,
                    no_scrollbar=True,
                    no_scroll_with_mouse=True,
                ) as hero:
                    dpg.bind_item_theme(hero, themes.hero_card)
                    with dpg.table(
                        header_row=False,
                        policy=dpg.mvTable_SizingStretchProp,
                        borders_innerH=False,
                        borders_outerH=False,
                        borders_innerV=False,
                        borders_outerV=False,
                    ):
                        dpg.add_table_column(init_width_or_weight=0.72)
                        dpg.add_table_column(init_width_or_weight=0.28)
                        with dpg.table_row():
                            with dpg.group():
                                dpg.add_text("ACTIVE DEFAULT MODEL", color=PALETTE["accent"])
                                with dpg.group(horizontal=True):
                                    self.hero_name_txt = dpg.add_text(
                                        "Gemini Web (Browser Tab)", color=PALETTE["text"]
                                    )
                                    if themes.heading_font is not None:
                                        dpg.bind_item_font(self.hero_name_txt, themes.heading_font)
                                    dpg.add_spacer(width=10)
                                    self.hero_proto_txt = dpg.add_text(
                                        "[gemini_web]", color=PALETTE["teal"]
                                    )
                                    dpg.add_spacer(width=10)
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
                    # Configured Models Card
                    with dpg.child_window(width=-475, border=True) as list_card:
                        dpg.bind_item_theme(list_card, themes.card_child)
                        with dpg.group(horizontal=True):
                            lh = dpg.add_text("Configured Model Profiles", color=PALETTE["text"])
                            if themes.heading_font is not None:
                                dpg.bind_item_font(lh, themes.heading_font)
                            dpg.add_spacer(width=14)
                            for fkey, flbl in _PROTOCOL_FILTERS:
                                fbtn = dpg.add_button(
                                    label=flbl,
                                    user_data=fkey,
                                    callback=self._on_filter_clicked,
                                )
                                self._filter_btns[fkey] = fbtn

                        with dpg.child_window(
                            height=44,
                            border=True,
                            no_scrollbar=True,
                            no_scroll_with_mouse=True,
                        ) as fb_box:
                            dpg.bind_item_theme(fb_box, themes.subcard_child)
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
                        dpg.add_table_column(parent=self.models_table, label="Status", init_width_or_weight=0.10)
                        dpg.add_table_column(parent=self.models_table, label="Profile Name", init_width_or_weight=0.31)
                        dpg.add_table_column(parent=self.models_table, label="Protocol", init_width_or_weight=0.14)
                        dpg.add_table_column(parent=self.models_table, label="Model ID", init_width_or_weight=0.25)
                        dpg.add_table_column(parent=self.models_table, label="Actions", init_width_or_weight=0.20)

                    # Add / Edit Model Studio Card
                    with dpg.child_window(width=465, border=True) as form_card:
                        dpg.bind_item_theme(form_card, themes.card_child)
                        with dpg.group(horizontal=True):
                            fh = dpg.add_text("Model Profile Studio", color=PALETTE["text"])
                            if themes.heading_font is not None:
                                dpg.bind_item_font(fh, themes.heading_font)
                            dpg.add_spacer(width=12)
                            rst_btn = dpg.add_button(
                                label="New / Reset",
                                callback=self._reset_model_form,
                            )
                            dpg.bind_item_theme(rst_btn, themes.subtle_btn)

                        # Section 1: Google Catalog Discovery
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

                        dpg.add_separator()
                        dpg.add_text("Profile Identity & Protocol", color=PALETTE["accent"])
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
                                        default_value="", hint="e.g. Gemini 4 Carbon", width=-1
                                    )
                                with dpg.group():
                                    dpg.add_text("Profile ID (Slug)", color=PALETTE["muted"])
                                    self.form_id = dpg.add_input_text(
                                        default_value="", hint="(auto from Model ID)", width=-1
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

                        dpg.add_separator()
                        dpg.add_text("Endpoint & Credentials (Optional)", color=PALETTE["muted"])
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
                                    dpg.add_text("Base URL (OpenAI)", color=PALETTE["muted"])
                                    self.form_base_url = dpg.add_input_text(
                                        default_value="", hint="https://api.openai.com/v1", width=-1
                                    )
                                with dpg.group():
                                    dpg.add_text("Profile API Key", color=PALETTE["muted"])
                                    with dpg.group(horizontal=True):
                                        self.form_api_key = dpg.add_input_text(
                                            default_value="", password=True, width=-72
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

            # ════════════════════════════════════════════════════════════════
            # Subpage B: Application, Anti-Block Rate-Limit & PC^2 Settings
            # ════════════════════════════════════════════════════════════════
            with dpg.group(show=False) as settings_panel:
                self._subtab_panels["settings"] = settings_panel

                # Sticky Top Action Header Card
                with dpg.child_window(
                    height=58, border=True, no_scrollbar=True, no_scroll_with_mouse=True
                ) as set_hdr:
                    dpg.bind_item_theme(set_hdr, themes.card_child)
                    with dpg.table(
                        header_row=False,
                        policy=dpg.mvTable_SizingStretchProp,
                        borders_innerH=False,
                        borders_outerH=False,
                        borders_innerV=False,
                        borders_outerV=False,
                    ):
                        dpg.add_table_column(init_width_or_weight=0.70)
                        dpg.add_table_column(init_width_or_weight=0.30)
                        with dpg.table_row():
                            with dpg.group(horizontal=True):
                                sh = dpg.add_text(
                                    "Application, Anti-Block & PC^2 Settings",
                                    color=PALETTE["text"],
                                )
                                if themes.heading_font is not None:
                                    dpg.bind_item_font(sh, themes.heading_font)
                                dpg.add_spacer(width=12)
                                self.settings_status = dpg.add_text(
                                    "Synced with config.json", color=PALETTE["muted"]
                                )
                            with dpg.group(horizontal=True):
                                save_all_btn = dpg.add_button(
                                    label="Save All Settings to config.json",
                                    callback=self.save_settings_from_inputs,
                                )
                                dpg.bind_item_theme(save_all_btn, themes.primary_btn)

                # Scrollable 2-Column Dashboard Grid
                with dpg.child_window(border=False) as set_scroll:
                    dpg.bind_item_theme(set_scroll, themes.transparent_child)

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
                            # LEFT COLUMN CARDS
                            with dpg.group():
                                # Card 1: AI Credentials & Retry Policy
                                with dpg.child_window(
                                    height=258, border=True
                                ) as c_ai:
                                    dpg.bind_item_theme(c_ai, themes.card_child)
                                    h1 = dpg.add_text(
                                        "AI Credentials & Retry Policy", color=PALETTE["accent"]
                                    )
                                    if themes.heading_font is not None:
                                        dpg.bind_item_font(h1, themes.heading_font)
                                    dpg.add_text(
                                        "Global Gemini API key (unused for Gemini Web / Antigravity) and retry backoff.",
                                        color=PALETTE["muted"],
                                    )
                                    dpg.add_text("Global Gemini API Key", color=PALETTE["muted"])
                                    with dpg.group(horizontal=True):
                                        self.cfg_api_key = dpg.add_input_text(
                                            default_value=self.ctrl.config.gemini_api_key,
                                            password=True,
                                            width=-72,
                                        )
                                        dpg.add_checkbox(
                                            label="Show",
                                            default_value=False,
                                            callback=self._on_toggle_global_key_vis,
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
                                                dpg.add_text("Max API Retries", color=PALETTE["muted"])
                                                self.cfg_api_retries = dpg.add_input_int(
                                                    default_value=self.ctrl.config.ai_max_api_retries,
                                                    min_value=0,
                                                    step=0,
                                                    width=-1,
                                                )
                                            with dpg.group():
                                                dpg.add_text("Busy Attempts", color=PALETTE["muted"])
                                                self.cfg_busy_attempts = dpg.add_input_int(
                                                    default_value=self.ctrl.config.ai_busy_retry_attempts,
                                                    min_value=1,
                                                    step=0,
                                                    width=-1,
                                                )
                                            with dpg.group():
                                                dpg.add_text("Busy Delay (s)", color=PALETTE["muted"])
                                                self.cfg_busy_delay = dpg.add_input_float(
                                                    default_value=self.ctrl.config.ai_busy_retry_initial_delay_s,
                                                    min_value=0.5,
                                                    step=0.0,
                                                    format="%.1f",
                                                    width=-1,
                                                )

                                # Card 2: Codeforces Solutions Dumper & Anti-Block Rate Limit
                                with dpg.child_window(
                                    height=258, border=True
                                ) as c_cf:
                                    dpg.bind_item_theme(c_cf, themes.card_child)
                                    h2 = dpg.add_text(
                                        "Codeforces Solutions & Anti-Block Pacing",
                                        color=PALETTE["teal"],
                                    )
                                    if themes.heading_font is not None:
                                        dpg.bind_item_font(h2, themes.heading_font)
                                    dpg.add_text(
                                        "Quota per verdict and request delay between CF fetches to prevent IP throttling.",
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
                                                dpg.add_text("TLE Count", color=PALETTE["muted"])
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

                            # RIGHT COLUMN CARDS
                            with dpg.group():
                                # Card 3: Extension Bridge & Workspace
                                with dpg.child_window(
                                    height=258, border=True
                                ) as c_br:
                                    dpg.bind_item_theme(c_br, themes.card_child)
                                    h3 = dpg.add_text(
                                        "Chrome Extension Bridge & Workspace",
                                        color=PALETTE["blue"],
                                    )
                                    if themes.heading_font is not None:
                                        dpg.bind_item_font(h3, themes.heading_font)
                                    dpg.add_text(
                                        "Local WebSocket endpoint and workspace folder where contest dumps are stored.",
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
                                        with dpg.table_row():
                                            with dpg.group():
                                                dpg.add_text("Bridge Host", color=PALETTE["muted"])
                                                self.cfg_host = dpg.add_input_text(
                                                    default_value=self.ctrl.config.bridge_host,
                                                    width=-1,
                                                )
                                            with dpg.group():
                                                dpg.add_text("Bridge Port", color=PALETTE["muted"])
                                                self.cfg_port = dpg.add_input_int(
                                                    default_value=self.ctrl.config.bridge_port,
                                                    min_value=1,
                                                    step=0,
                                                    width=-1,
                                                )

                                    dpg.add_text("Default Output Directory", color=PALETTE["muted"])
                                    with dpg.group(horizontal=True):
                                        self.cfg_output_dir = dpg.add_input_text(
                                            default_value=self.ctrl.config.output_dir,
                                            width=-116,
                                        )
                                        open_out_btn = dpg.add_button(
                                            label="Open Folder",
                                            callback=self._open_configured_output_dir,
                                        )
                                        dpg.bind_item_theme(open_out_btn, themes.secondary_btn)

                                # Card 4: PC^2 Judge Engine & Repair Bounds
                                with dpg.child_window(
                                    height=258, border=True
                                ) as c_pc2:
                                    dpg.bind_item_theme(c_pc2, themes.card_child)
                                    h4 = dpg.add_text(
                                        "PC^2 Judge Engine & Auto-Repair",
                                        color=PALETTE["accent"],
                                    )
                                    if themes.heading_font is not None:
                                        dpg.bind_item_font(h4, themes.heading_font)
                                    dpg.add_text(
                                        "Installation path for PC^2 CLI and verification bounds during AI generator repair.",
                                        color=PALETTE["muted"],
                                    )
                                    dpg.add_text("PC^2 Directory", color=PALETTE["muted"])
                                    with dpg.group(horizontal=True):
                                        self.cfg_pc2_dir = dpg.add_input_text(
                                            default_value=self.ctrl.config.pc2_dir,
                                            width=-92,
                                        )
                                        open_pc2_btn = dpg.add_button(
                                            label="Open Dir",
                                            callback=self._open_pc2_dir,
                                        )
                                        dpg.bind_item_theme(open_pc2_btn, themes.secondary_btn)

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
                                                dpg.add_text("Max AC Verify (1-4)", color=PALETTE["muted"])
                                                self.cfg_max_ac = dpg.add_input_int(
                                                    default_value=self.ctrl.config.max_ac_for_verify,
                                                    min_value=1,
                                                    max_value=4,
                                                    step=0,
                                                    width=-1,
                                                )
                                            with dpg.group():
                                                dpg.add_text("Max Repair Cycles (0-5)", color=PALETTE["muted"])
                                                self.cfg_repairs = dpg.add_input_int(
                                                    default_value=self.ctrl.config.max_repair_cycles,
                                                    min_value=0,
                                                    max_value=5,
                                                    step=0,
                                                    width=-1,
                                                )

                    # Full-Width Bottom Card: Categorized Workflow Pipeline Nodes
                    with dpg.child_window(
                        height=282, border=True
                    ) as c_nodes:
                        dpg.bind_item_theme(c_nodes, themes.card_child)
                        with dpg.group(horizontal=True):
                            nh = dpg.add_text(
                                "Workflow Pipeline Steps & Cache", color=PALETTE["teal"]
                            )
                            if themes.heading_font is not None:
                                dpg.bind_item_font(nh, themes.heading_font)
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
                            clear_cache_btn = dpg.add_button(
                                label="Clear Step Cache",
                                callback=self.ctrl.clear_problem_cache,
                            )
                            dpg.bind_item_theme(clear_cache_btn, themes.secondary_btn)

                        with dpg.table(
                            header_row=True,
                            policy=dpg.mvTable_SizingStretchSame,
                            borders_innerH=False,
                            borders_outerH=True,
                            borders_innerV=True,
                            borders_outerV=True,
                        ):
                            for col_title, _items in _NODE_COLUMNS:
                                dpg.add_table_column(label=col_title)
                            with dpg.table_row():
                                for _col_title, items in _NODE_COLUMNS:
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

        self.set_subtab(self.ctrl.system_subtab)
        self._update_filter_themes()

    # ── Tab & Filter Handlers ─────────────────────────────────────────────────

    def set_subtab(self, subtab: Literal["models", "settings"] | str) -> None:
        key: SystemSubtab = "settings" if subtab == "settings" else "models"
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
        if user_data in {"models", "settings"}:
            self.ctrl.open_system_tab(user_data)
            self.set_subtab(user_data)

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
            self.refresh(force=True)

    # ── Model Actions (all user_data safe) ────────────────────────────────────

    def _on_select_model(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.select_model_profile(user_data)

    def _on_test_model(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            prof = next((m for m in self.ctrl.config.models if m.id == user_data), None)
            if prof is not None:
                self._run_model_test(prof)

    def _on_edit_model(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.edit_model(user_data)

    def _on_delete_model(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.delete_model_profile(user_data)

    def _on_node_toggle_changed(
        self, _sender: int | str, app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, str) and user_data:
            self.ctrl.set_node_toggle(user_data, bool(app_data))

    def _on_save_and_activate_model(self) -> None:
        self.save_form_model(activate=True)

    def _on_save_model_only(self) -> None:
        self.save_form_model(activate=False)

    def _on_toggle_profile_key_vis(self, _sender: int | str, app_data: Any) -> None:
        dpg.configure_item(self.form_api_key, password=not bool(app_data))

    def _on_toggle_global_key_vis(self, _sender: int | str, app_data: Any) -> None:
        dpg.configure_item(self.cfg_api_key, password=not bool(app_data))

    def _reset_model_form(self) -> None:
        dpg.set_value(self.form_id, "")
        dpg.set_value(self.form_name, "")
        dpg.set_value(self.form_model_id, "")
        dpg.set_value(self.form_api_ver, "")
        dpg.set_value(self.form_thinking, "")
        dpg.set_value(self.form_base_url, "")
        dpg.set_value(self.form_api_key, "")

    def _test_active_model(self) -> None:
        self._run_model_test(self.ctrl.active_profile())

    def _edit_active_model(self) -> None:
        self.edit_model(self.ctrl.active_profile().id)

    def _open_configured_output_dir(self) -> None:
        raw = str(dpg.get_value(self.cfg_output_dir) or "dumps").strip() or "dumps"
        p = Path(raw)
        resolved = p if p.is_absolute() else (REPO_ROOT / p)
        resolved.mkdir(parents=True, exist_ok=True)
        open_path_in_os(resolved)

    def _open_pc2_dir(self) -> None:
        raw = str(dpg.get_value(self.cfg_pc2_dir) or "").strip()
        if not raw:
            self.ctrl.notify("No PC^2 Directory", "Enter a PC^2 folder path first.", level="warn")
            return
        p = Path(raw)
        resolved = p if p.is_absolute() else (REPO_ROOT / p)
        if resolved.is_dir():
            open_path_in_os(resolved)
        else:
            self.ctrl.notify("Folder Not Found", str(resolved), level="warn")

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
        elif backend == "gemini_web" and not str(dpg.get_value(self.form_model_id) or "").strip():
            dpg.set_value(self.form_model_id, "gemini-web")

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

    def _profile_from_form(self) -> ModelProfile:
        model_id = str(dpg.get_value(self.form_model_id) or "").strip()
        if not model_id:
            raise ValueError("Model ID is required.")
        pid = str(dpg.get_value(self.form_id) or "").strip() or model_id
        name = str(dpg.get_value(self.form_name) or "").strip() or model_id
        backend = str(dpg.get_value(self.form_backend) or "gemini_web").strip()
        return ModelProfile(
            id=pid,
            name=name,
            backend=backend,
            model_id=model_id,
            api_version=str(dpg.get_value(self.form_api_ver) or "").strip(),
            thinking_level=str(dpg.get_value(self.form_thinking) or "").strip().upper(),
            base_url=str(dpg.get_value(self.form_base_url) or "").strip(),
            api_key=str(dpg.get_value(self.form_api_key) or "").strip(),
            enabled=True,
        )

    def save_form_model(self, *, activate: bool = True) -> ModelProfile | None:
        try:
            prof = self._profile_from_form()
        except ValueError as exc:
            dpg.configure_item(self.model_feedback, default_value=str(exc), color=PALETTE["error"])
            return None
        saved = self.ctrl.save_model_profile(prof, activate=activate)
        dpg.configure_item(
            self.model_feedback,
            default_value=f"Saved model '{saved.name}' [{saved.backend}].",
            color=PALETTE["success"],
        )
        self.refresh(force=True)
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

    def _run_model_test(self, prof: ModelProfile) -> None:
        dpg.configure_item(
            self.model_feedback,
            default_value=f"Testing {prof.model_id} [{prof.backend}]...",
            color=PALETTE["blue"],
        )

        def _ok(res: dict[str, Any]) -> None:
            reply = str(res.get("reply") or "").replace("\n", " ")[:120]
            ms = res.get("elapsed_ms", 0)
            dpg.configure_item(
                self.model_feedback,
                default_value=f"OK: {prof.model_id} [{prof.backend}] ({ms} ms): {reply}",
                color=PALETTE["success"],
            )

        def _err(exc: Exception) -> None:
            dpg.configure_item(
                self.model_feedback,
                default_value=f"Test failed for {prof.model_id}: {exc}",
                color=PALETTE["error"],
            )

        self.ctrl.test_model_profile_async(prof, on_done=_ok, on_fail=_err)

    def _test_form_model(self) -> None:
        try:
            prof = self._profile_from_form()
        except ValueError as exc:
            dpg.configure_item(self.model_feedback, default_value=str(exc), color=PALETTE["error"])
            return
        self._run_model_test(prof)

    def _enable_all_nodes(self) -> None:
        self.ctrl.enable_all_nodes()
        for attr, chk in self._node_chks.items():
            dpg.set_value(chk, bool(getattr(self.ctrl.config, attr, True)))

    def save_settings_from_inputs(self) -> None:
        c = self.ctrl.config
        c.gemini_api_key = str(dpg.get_value(self.cfg_api_key) or "").strip()
        c.bridge_host = str(dpg.get_value(self.cfg_host) or "127.0.0.1").strip()
        c.bridge_port = int(dpg.get_value(self.cfg_port) or 8765)
        raw_out = str(dpg.get_value(self.cfg_output_dir) or "dumps").strip() or "dumps"
        c.output_dir = raw_out
        c.ai_max_api_retries = max(0, int(dpg.get_value(self.cfg_api_retries) or 20))
        c.ai_busy_retry_attempts = max(1, int(dpg.get_value(self.cfg_busy_attempts) or 8))
        c.ai_busy_retry_initial_delay_s = max(
            0.5, float(dpg.get_value(self.cfg_busy_delay) or 4.0)
        )
        c.solutions_ac_count = max(0, int(dpg.get_value(self.cfg_ac) or 0))
        c.solutions_wa_count = max(0, int(dpg.get_value(self.cfg_wa) or 0))
        c.solutions_tle_count = max(0, int(dpg.get_value(self.cfg_tle) or 0))
        c.solutions_re_count = max(0, int(dpg.get_value(self.cfg_re) or 0))
        c.solutions_request_delay_s = max(
            0.0, float(dpg.get_value(self.cfg_req_delay) or 0.0)
        )
        c.solution_languages = str(dpg.get_value(self.cfg_langs) or "").strip()
        c.pc2_dir = str(dpg.get_value(self.cfg_pc2_dir) or "").strip()
        c.max_ac_for_verify = min(4, max(1, int(dpg.get_value(self.cfg_max_ac) or 4)))
        c.max_repair_cycles = min(5, max(0, int(dpg.get_value(self.cfg_repairs) or 2)))
        self.ctrl.persist_config()
        dpg.configure_item(
            self.settings_status,
            default_value=f"Saved to {self.ctrl.config_path.name}",
            color=PALETTE["success"],
        )

    def update_catalog(self, items: list[dict[str, Any]]) -> None:
        ids = [str(item["id"]) for item in items if item.get("id")]
        if ids:
            dpg.configure_item(self.catalog_combo, items=ids)
            dpg.set_value(self.catalog_combo, ids[0])
            dpg.configure_item(
                self.model_feedback,
                default_value=f"Fetched {len(ids)} Google models. Select one and click Load.",
                color=PALETTE["success"],
            )

    def refresh(self, *, force: bool = False) -> None:
        active = self.ctrl.active_profile()

        # Sync hero card cleanly
        dpg.configure_item(
            self.hero_name_txt,
            default_value=f"{active.name}  ({active.model_id})",
        )
        proto_col = _BACKEND_COLORS.get(active.backend, PALETTE["muted"])
        dpg.configure_item(
            self.hero_proto_txt,
            default_value=f"[{active.backend}]",
            color=proto_col,
        )
        hint_note = (
            "Zero-key Chrome session"
            if active.backend == "gemini_web"
            else "Local Antigravity agent"
            if active.backend == "antigravity"
            else "Gemini API key / Vertex"
            if active.backend in {"genai_live", "genai_standard"}
            else (active.base_url or "OpenAI-compatible endpoint")
        )
        dpg.configure_item(self.hero_hint_txt, default_value=hint_note)

        sig = (
            active.id,
            self._protocol_filter,
            tuple((m.id, m.name, m.backend, m.model_id) for m in self.ctrl.config.models),
            tuple(bool(getattr(self.ctrl.config, k, True)) for _cols in _NODE_COLUMNS for k, _lbl in _cols[1]),
        )
        if not force and sig == self._models_sig:
            return
        self._models_sig = sig

        for attr, chk in self._node_chks.items():
            dpg.set_value(chk, bool(getattr(self.ctrl.config, attr, True)))

        for r in self._model_rows:
            if dpg.does_item_exist(r):
                dpg.delete_item(r)
        self._model_rows.clear()

        for prof in self.ctrl.config.models:
            if self._protocol_filter != "all" and prof.backend != self._protocol_filter:
                continue
            is_act = prof.id == active.id
            b_col = _BACKEND_COLORS.get(prof.backend, PALETTE["muted"])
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
                    d_btn_theme = self.themes.danger_btn
                    dpg.bind_item_theme(d_btn, d_btn_theme)
