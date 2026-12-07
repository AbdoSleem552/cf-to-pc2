from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from ai_bridge.backends import list_backends, list_google_models, test_model_profile

from ..config import (
    BACKEND_LABELS,
    CONFIG_PATH,
    THINKING_LEVELS,
    ModelProfile,
    default_model_profiles,
    infer_backend_for_model,
    load_config,
    remove_model_profile,
    save_config,
    upsert_model_profile,
)
from .theme import PALETTE, make_button

_BACKEND_BADGE_COLORS: dict[str, tuple[str, str]] = {
    "antigravity": ("#1b2e4b", "#7ab3ff"),
    "genai_live": ("#3a251c", "#f3a683"),
    "genai_standard": ("#153226", "#34d399"),
    "gemini_web": ("#1b3536", "#5eead4"),
    "openai_compatible": ("#2b223a", "#c4a7f5"),
}


class ModelsPage(tk.Frame):
    """Single-window page to manage Google Live/GenAI, Antigravity, and external HTTP models."""

    def __init__(self, parent: tk.Misc, app: Any) -> None:
        super().__init__(parent, bg=PALETTE["bg"])
        self.app = app
        self._loading = False
        self._busy_task = False
        self._status_reset_job: str | None = None
        self._api_key_hidden = True
        self.model_rows: dict[str, dict[str, Any]] = {}
        self._discovered_google_models: dict[str, dict[str, Any]] = {
            p.model_id: {
                "id": p.model_id,
                "name": p.name,
                "recommended_backend": p.backend,
                "api_version": p.api_version,
                "thinking_level": p.thinking_level,
            }
            for p in default_model_profiles()
        }

        self._build_ui()
        self.sync_from_app()

    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=PALETTE["bg"], padx=28, pady=18)
        header.pack(fill="x")

        title_col = tk.Frame(header, bg=PALETTE["bg"])
        title_col.pack(side="left", fill="x", expand=True)

        tk.Label(
            title_col,
            text="Models & Connections",
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            font=("Segoe UI", 17, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text=(
                "Manage Google Live WebSocket, Antigravity Agent, Google Interactions API, "
                "or custom OpenAI-compatible models. Each protocol uses its own client."
            ),
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        actions = tk.Frame(header, bg=PALETTE["bg"])
        actions.pack(side="right")

        self.status_pill = tk.Label(
            actions,
            text="● Auto-save on",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        )
        self.status_pill.pack(side="left", padx=(0, 8))

        self.fetch_google_btn = make_button(
            actions,
            "Fetch Google Models",
            self._fetch_google_models,
            bg=PALETTE["accent"],
            hover_bg=PALETTE["accent_hover"],
            fg="#ffffff",
            padx=12,
            pady=5,
            font=("Segoe UI", 8, "bold"),
        )
        self.fetch_google_btn.pack(side="left")

        tk.Frame(self, bg=PALETTE["border"], height=1).pack(fill="x")

        body_wrap = tk.Frame(self, bg=PALETTE["bg"])
        body_wrap.pack(fill="both", expand=True)

        self._canvas = tk.Canvas(
            body_wrap,
            bg=PALETTE["bg"],
            highlightthickness=0,
            bd=0,
        )
        vbar = ttk.Scrollbar(body_wrap, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=vbar.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        vbar.pack(side="right", fill="y")

        self._inner = tk.Frame(self._canvas, bg=PALETTE["bg"], padx=28, pady=18)
        self._window_id = self._canvas.create_window(
            (0, 0), window=self._inner, anchor="nw"
        )

        self._inner.bind("<Configure>", self._on_inner_configure)
        self._canvas.bind("<Configure>", self._on_canvas_configure)
        self._canvas.bind("<Enter>", self._bind_wheel)
        self._canvas.bind("<Leave>", self._unbind_wheel)
        self.bind("<Destroy>", self._on_destroy)

        self._build_configured_section()
        self._build_add_section()

    def _on_destroy(self, _e: tk.Event[tk.Misc]) -> None:
        self._unbind_wheel(None)

    def _on_inner_configure(self, _e: tk.Event[tk.Misc]) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_configure(self, event: tk.Event[tk.Misc]) -> None:
        target_w = max(480, int(event.width))
        self._canvas.itemconfigure(self._window_id, width=target_w)
        self._canvas.xview_moveto(0.0)
        if hasattr(self, "feedback_banner"):
            self.feedback_banner.configure(wraplength=max(420, target_w - 84))

    def _bind_wheel(self, _e: tk.Event[tk.Misc] | None) -> None:
        self._canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _unbind_wheel(self, _e: tk.Event[tk.Misc] | None) -> None:
        try:
            self._canvas.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass

    def _on_mousewheel(self, event: tk.Event[tk.Misc]) -> None:
        if not self.winfo_ismapped():
            return
        self._canvas.yview_scroll(int(-event.delta / 120), "units")

    def _make_section(self, heading: str, subtitle: str) -> tk.Frame:
        wrap = tk.Frame(self._inner, bg=PALETTE["bg"])
        wrap.pack(fill="x", pady=(0, 18))

        tk.Label(
            wrap,
            text=heading.upper(),
            bg=PALETTE["bg"],
            fg=PALETTE["accent"],
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            wrap,
            text=subtitle,
            bg=PALETTE["bg"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        ).pack(anchor="w", pady=(1, 8))

        card = tk.Frame(
            wrap,
            bg=PALETTE["card"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
        )
        card.pack(fill="x")
        return card

    def _build_configured_section(self) -> None:
        self._configured_card = self._make_section(
            "Configured Models",
            "Pick the active model used by Agent Chat & pipeline steps, or test each connection individually.",
        )

        self.feedback_banner = tk.Label(
            self._configured_card,
            text="Select a model below or add a new Google / external model.",
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            font=("Consolas", 8),
            anchor="w",
            padx=14,
            pady=7,
            justify="left",
            wraplength=760,
        )
        self.feedback_banner.pack(fill="x")

        tk.Frame(self._configured_card, bg=PALETTE["border"], height=1).pack(fill="x")

        self._models_container = tk.Frame(self._configured_card, bg=PALETTE["card"])
        self._models_container.pack(fill="x")

    def _build_add_section(self) -> None:
        card = self._make_section(
            "Add Google or Future External Model",
            "Choose a fetched/preset Google model or configure any separated backend endpoint.",
        )

        # Quick Google Catalog picker row
        picker_row = tk.Frame(card, bg=PALETTE["card"], padx=16, pady=12)
        picker_row.pack(fill="x")

        tk.Label(
            picker_row,
            text="Google Catalog / Preset",
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Segoe UI", 9, "bold"),
            width=22,
            anchor="w",
        ).pack(side="left")

        self.google_catalog_var = tk.StringVar(value="gemini-4-live")
        self.google_catalog_combo = ttk.Combobox(
            picker_row,
            textvariable=self.google_catalog_var,
            values=tuple(self._discovered_google_models.keys()),
            width=30,
            style="Dark.TCombobox",
            font=("Consolas", 9),
        )
        self.google_catalog_combo.pack(side="left", padx=(0, 8))
        self.google_catalog_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._load_catalog_selection()
        )

        make_button(
            picker_row,
            "Load into Form",
            self._load_catalog_selection,
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 6))

        make_button(
            picker_row,
            "Quick Add Google Model",
            self._quick_add_catalog_model,
            bg=PALETTE["blue"],
            hover_bg=PALETTE["blue_hover"],
            fg="#ffffff",
            padx=10,
            pady=4,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")

        tk.Frame(card, bg=PALETTE["border"], height=1).pack(fill="x", padx=14)

        form = tk.Frame(card, bg=PALETTE["card"], padx=16, pady=12)
        form.pack(fill="x")

        self.form_id_var = tk.StringVar()
        self.form_name_var = tk.StringVar()
        self.form_backend_var = tk.StringVar(value="genai_live")
        self.form_model_id_var = tk.StringVar(value="gemini-4-live")
        self.form_thinking_var = tk.StringVar(value="MEDIUM")
        self.form_api_version_var = tk.StringVar(value="v1beta")
        self.form_base_url_var = tk.StringVar()
        self.form_api_key_var = tk.StringVar()

        # Backend protocol selector
        b_row = tk.Frame(form, bg=PALETTE["card"])
        b_row.pack(fill="x", pady=(0, 8))
        tk.Label(
            b_row,
            text="Connection Backend",
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Segoe UI", 9, "bold"),
            width=22,
            anchor="w",
        ).pack(side="left")

        backend_names = tuple(b.name for b in list_backends())
        self.backend_combo = ttk.Combobox(
            b_row,
            textvariable=self.form_backend_var,
            values=backend_names,
            state="readonly",
            width=24,
            style="Dark.TCombobox",
            font=("Consolas", 9),
        )
        self.backend_combo.pack(side="left", padx=(0, 10))
        self.backend_combo.bind(
            "<<ComboboxSelected>>", lambda _e: self._on_backend_changed()
        )

        self.backend_desc_lbl = tk.Label(
            b_row,
            text="",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
            anchor="w",
        )
        self.backend_desc_lbl.pack(side="left", fill="x", expand=True)

        self.model_id_entry = self._add_form_entry(
            form,
            "Model ID",
            self.form_model_id_var,
            hint="Exact API identifier (e.g. gemini-4-live, gemini-3.8-live, gemini-4-hydrogen, llama3.2).",
        )
        self.name_entry = self._add_form_entry(
            form,
            "Display Name",
            self.form_name_var,
            hint="Friendly name displayed in Models & Agent Chat.",
        )
        self.id_entry = self._add_form_entry(
            form,
            "Profile ID (slug)",
            self.form_id_var,
            hint="Optional unique key (defaults to Model ID; set distinct ID to keep two variants).",
        )

        # Thinking + API version row
        t_row = tk.Frame(form, bg=PALETTE["card"])
        t_row.pack(fill="x", pady=(0, 8))
        tk.Label(
            t_row,
            text="Thinking & API Version",
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Segoe UI", 9, "bold"),
            width=22,
            anchor="w",
        ).pack(side="left")

        tk.Label(
            t_row,
            text="Thinking:",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 4))
        self.thinking_combo = ttk.Combobox(
            t_row,
            textvariable=self.form_thinking_var,
            values=THINKING_LEVELS,
            width=11,
            style="Dark.TCombobox",
            font=("Consolas", 9),
        )
        self.thinking_combo.pack(side="left", padx=(0, 12))

        tk.Label(
            t_row,
            text="API Version:",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(0, 4))
        self.api_ver_combo = ttk.Combobox(
            t_row,
            textvariable=self.form_api_version_var,
            values=("", "v1beta", "v1", "v1alpha"),
            width=10,
            style="Dark.TCombobox",
            font=("Consolas", 9),
        )
        self.api_ver_combo.pack(side="left")

        self.base_url_entry = self._add_form_entry(
            form,
            "Endpoint Base URL",
            self.form_base_url_var,
            hint="For openai_compatible / future models (e.g. http://localhost:11434/v1).",
        )

        # API Key Override with show/hide
        k_row = tk.Frame(form, bg=PALETTE["card"])
        k_row.pack(fill="x", pady=(0, 12))
        tk.Label(
            k_row,
            text="API Key Override",
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Segoe UI", 9, "bold"),
            width=22,
            anchor="w",
        ).pack(side="left")
        self.form_api_key_entry = self._make_entry_box(
            k_row, self.form_api_key_var, width=28, show="•"
        )
        self.reveal_key_btn = make_button(
            k_row,
            "Show",
            self._toggle_key_visibility,
            padx=8,
            pady=3,
            font=("Segoe UI", 8),
        )
        self.reveal_key_btn.pack(side="left", padx=(6, 8))
        tk.Label(
            k_row,
            text="Leave blank to use global Gemini API key / env var.",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
        ).pack(side="left")

        btn_row = tk.Frame(form, bg=PALETTE["card"])
        btn_row.pack(fill="x")

        make_button(
            btn_row,
            "Save & Activate Model",
            self._save_and_activate_form,
            bg=PALETTE["accent"],
            hover_bg=PALETTE["accent_hover"],
            fg="#ffffff",
            padx=12,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left", padx=(0, 8))

        make_button(
            btn_row,
            "Save Model",
            self._save_form_only,
            padx=11,
            pady=5,
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 8))

        make_button(
            btn_row,
            "Test Form Connection",
            self._test_form_model,
            padx=10,
            pady=5,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 8))

        make_button(
            btn_row,
            "Reset Form",
            self._reset_form,
            padx=10,
            pady=5,
            font=("Segoe UI", 8),
        ).pack(side="left")

        self._on_backend_changed(preserve_values=True)

    def _make_entry_box(
        self,
        parent: tk.Misc,
        var: tk.StringVar,
        *,
        width: int = 30,
        show: str = "",
    ) -> tk.Entry:
        box = tk.Frame(
            parent,
            bg=PALETTE["surface"],
            highlightbackground=PALETTE["border"],
            highlightthickness=1,
            padx=8,
            pady=4,
        )
        box.pack(side="left")
        entry = tk.Entry(
            box,
            textvariable=var,
            width=width,
            show=show,
            bg=PALETTE["surface"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            relief="flat",
            bd=0,
            font=("Consolas", 9),
        )
        entry.pack()
        entry.bind("<FocusIn>", lambda _e: box.configure(highlightbackground=PALETTE["accent"]))
        entry.bind("<FocusOut>", lambda _e: box.configure(highlightbackground=PALETTE["border"]))
        return entry

    def _add_form_entry(
        self,
        parent: tk.Misc,
        label: str,
        var: tk.StringVar,
        *,
        hint: str = "",
    ) -> tk.Entry:
        row = tk.Frame(parent, bg=PALETTE["card"])
        row.pack(fill="x", pady=(0, 8))
        tk.Label(
            row,
            text=label,
            bg=PALETTE["card"],
            fg=PALETTE["text"],
            font=("Segoe UI", 9, "bold"),
            width=22,
            anchor="w",
        ).pack(side="left")
        entry = self._make_entry_box(row, var, width=30)
        if hint:
            tk.Label(
                row,
                text=hint,
                bg=PALETTE["card"],
                fg=PALETTE["muted"],
                font=("Segoe UI", 8),
                anchor="w",
            ).pack(side="left", padx=(10, 0))
        return entry

    def _toggle_key_visibility(self) -> None:
        self._api_key_hidden = not self._api_key_hidden
        self.form_api_key_entry.configure(show="•" if self._api_key_hidden else "")
        self.reveal_key_btn.configure(text="Show" if self._api_key_hidden else "Hide")

    def _on_backend_changed(self, *, preserve_values: bool = False) -> None:
        backend = self.form_backend_var.get().strip() or "antigravity"
        label = BACKEND_LABELS.get(backend, backend)
        for adapter in list_backends():
            if adapter.name == backend:
                label = adapter.description
                break
        self.backend_desc_lbl.configure(text=label)
        if preserve_values:
            return
        if backend == "genai_live":
            if not self.form_api_version_var.get().strip():
                self.form_api_version_var.set("v1beta")
            if not self.form_thinking_var.get().strip():
                self.form_thinking_var.set("MEDIUM")
        elif backend == "openai_compatible" and not self.form_base_url_var.get().strip():
            self.form_base_url_var.set("https://api.openai.com/v1")
        elif backend == "gemini_web" and not self.form_model_id_var.get().strip():
            self.form_model_id_var.set("gemini-web")

    def _set_feedback(self, msg: str, *, color: str | None = None) -> None:
        self.feedback_banner.configure(text=msg, fg=color or PALETTE["text"])

    def _flash_status(self, msg: str = "✓ Saved to config.json", *, color: str | None = None) -> None:
        self.status_pill.configure(text=msg, fg=color or PALETTE["success"])
        if self._status_reset_job is not None:
            try:
                self.after_cancel(self._status_reset_job)
            except tk.TclError:
                pass
        self._status_reset_job = self.after(
            2600, lambda: self.status_pill.configure(text="● Auto-save on", fg=PALETTE["muted"])
        )

    def _reset_form(self) -> None:
        self.form_id_var.set("")
        self.form_name_var.set("")
        self.form_backend_var.set("genai_live")
        self.form_model_id_var.set("")
        self.form_thinking_var.set("MEDIUM")
        self.form_api_version_var.set("v1beta")
        self.form_base_url_var.set("")
        self.form_api_key_var.set("")
        self._on_backend_changed(preserve_values=True)

    def _load_catalog_selection(self) -> None:
        model_id = self.google_catalog_var.get().strip()
        if not model_id:
            return
        info = self._discovered_google_models.get(model_id)
        if info is not None:
            backend = str(info.get("recommended_backend") or "genai_standard")
            api_ver = str(info.get("api_version") or "")
            thinking = str(info.get("thinking_level") or "")
            name = str(info.get("name") or model_id)
        else:
            backend, api_ver, thinking = infer_backend_for_model(model_id)
            name = model_id

        self.form_id_var.set(model_id)
        self.form_model_id_var.set(model_id)
        self.form_name_var.set(name)
        self.form_backend_var.set(backend)
        self.form_api_version_var.set(api_ver)
        self.form_thinking_var.set(thinking)
        self.form_base_url_var.set("")
        self._on_backend_changed(preserve_values=True)
        self._set_feedback(f"Loaded '{model_id}' ({backend}) into form.")

    def _quick_add_catalog_model(self) -> None:
        self._load_catalog_selection()
        if self.form_model_id_var.get().strip():
            self.save_form_model(activate=True)

    def _profile_from_form(self) -> ModelProfile:
        model_id = self.form_model_id_var.get().strip()
        if not model_id:
            raise ValueError("Model ID cannot be empty.")
        pid = self.form_id_var.get().strip() or model_id
        name = self.form_name_var.get().strip() or model_id
        backend = self.form_backend_var.get().strip() or "antigravity"
        return ModelProfile(
            id=pid,
            name=name,
            backend=backend,
            model_id=model_id,
            api_version=self.form_api_version_var.get().strip(),
            thinking_level=self.form_thinking_var.get().strip().upper(),
            base_url=self.form_base_url_var.get().strip(),
            api_key=self.form_api_key_var.get().strip(),
            enabled=True,
        )

    def _save_and_activate_form(self) -> None:
        self.save_form_model(activate=True)

    def _save_form_only(self) -> None:
        self.save_form_model(activate=False)

    def save_form_model(self, *, activate: bool = False) -> ModelProfile | None:
        """Persist the form's `ModelProfile` to `config.json` and optionally activate it."""
        try:
            profile = self._profile_from_form()
        except ValueError as exc:
            self._set_feedback(str(exc), color=PALETTE["error"])
            return None

        cfg_path = getattr(self.app, "config_path", CONFIG_PATH)
        cfg = load_config(cfg_path)
        upsert_model_profile(cfg, profile, set_active=activate)
        save_config(cfg, cfg_path)
        if activate and hasattr(self.app, "set_active_model_profile"):
            self.app.set_active_model_profile(profile.id, save=False)
        else:
            self.sync_from_app()
        verb = "Saved & activated" if activate else "Saved"
        self._set_feedback(
            f"✓ {verb} '{profile.name}' ({profile.backend} · {profile.model_id})",
            color=PALETTE["success"],
        )
        self._flash_status(f"✓ {verb}")
        return profile

    def select_model(self, profile_id: str) -> None:
        """Activate a configured model profile across the whole app."""
        if hasattr(self.app, "set_active_model_profile"):
            self.app.set_active_model_profile(profile_id, save=True)
        self._set_feedback(f"✓ Switched active model to '{profile_id}'", color=PALETTE["success"])
        self._flash_status("✓ Active model saved")

    def edit_model(self, profile_id: str) -> None:
        """Load an existing profile into the bottom form for editing."""
        cfg_path = getattr(self.app, "config_path", CONFIG_PATH)
        cfg = load_config(cfg_path)
        profile = next((m for m in cfg.models if m.id == profile_id), None)
        if profile is None:
            return
        self.form_id_var.set(profile.id)
        self.form_name_var.set(profile.name)
        self.form_backend_var.set(profile.backend)
        self.form_model_id_var.set(profile.model_id)
        self.form_thinking_var.set(profile.thinking_level)
        self.form_api_version_var.set(profile.api_version)
        self.form_base_url_var.set(profile.base_url)
        self.form_api_key_var.set(profile.api_key)
        self._on_backend_changed(preserve_values=True)
        self._set_feedback(f"Editing '{profile.name}' ({profile.id}). Update fields and click Save.")

    def delete_model(self, profile_id: str) -> None:
        """Remove a configured model profile and persist `config.json`."""
        cfg_path = getattr(self.app, "config_path", CONFIG_PATH)
        cfg = load_config(cfg_path)
        if len(cfg.models) <= 1:
            self._set_feedback("At least one model must remain configured.", color=PALETTE["warn"])
            return
        remove_model_profile(cfg, profile_id)
        save_config(cfg, cfg_path)
        if hasattr(self.app, "set_active_model_profile"):
            self.app.set_active_model_profile(
                cfg.active_model_profile or cfg.gemini_model, save=False
            )
        else:
            self.sync_from_app()
        self._set_feedback(f"Removed model '{profile_id}'.", color=PALETTE["muted"])
        self._flash_status("✓ Model removed")

    def _run_model_test(self, profile: ModelProfile) -> None:
        if self._busy_task:
            return
        self._busy_task = True
        self._set_feedback(
            f"Testing '{profile.model_id}' over {profile.backend}...",
            color=PALETTE["blue"],
        )
        cfg_path = getattr(self.app, "config_path", CONFIG_PATH)

        def _ok(res: dict[str, Any]) -> None:
            self._busy_task = False
            reply = str(res.get("reply") or "").replace("\n", " ")[:120]
            ms = res.get("elapsed_ms", 0)
            self._set_feedback(
                f"✓ {profile.model_id} [{profile.backend}] responded in {ms} ms: {reply or 'OK'}",
                color=PALETTE["success"],
            )
            self._flash_status(f"✓ {ms} ms")

        def _err(exc: Exception) -> None:
            self._busy_task = False
            self._set_feedback(
                f"✕ Test failed for {profile.model_id} [{profile.backend}]: {exc}",
                color=PALETTE["error"],
            )
            self._flash_status("✕ Test failed", color=PALETTE["error"])

        coro = test_model_profile(profile, config_path=cfg_path)
        self.app.runtime.submit(coro, self, _ok, _err)

    def _test_form_model(self) -> None:
        try:
            profile = self._profile_from_form()
        except ValueError as exc:
            self._set_feedback(str(exc), color=PALETTE["error"])
            return
        self._run_model_test(profile)

    def _fetch_google_models(self) -> None:
        if self._busy_task:
            return
        self._busy_task = True
        self.fetch_google_btn.configure(state="disabled")
        self._set_feedback("Fetching model catalog from Google Gemini API...", color=PALETTE["blue"])
        cfg_path = getattr(self.app, "config_path", CONFIG_PATH)

        def _ok(items: list[dict[str, Any]]) -> None:
            self._busy_task = False
            self.fetch_google_btn.configure(state="normal")
            if items:
                self._discovered_google_models = {
                    str(item["id"]): item for item in items
                }
                self.google_catalog_combo.configure(
                    values=tuple(self._discovered_google_models.keys())
                )
                first_id = next(iter(self._discovered_google_models))
                self.google_catalog_var.set(first_id)
            live_count = sum(
                1 for x in items if x.get("recommended_backend") == "genai_live"
            )
            self._set_feedback(
                f"✓ Loaded {len(items)} Google model(s) ({live_count} Live WebSocket capable). "
                "Pick one in 'Google Catalog / Preset' below.",
                color=PALETTE["success"],
            )
            self._flash_status(f"✓ {len(items)} models")

        def _err(exc: Exception) -> None:
            self._busy_task = False
            self.fetch_google_btn.configure(state="normal")
            self._set_feedback(f"✕ Failed to fetch Google models: {exc}", color=PALETTE["error"])
            self._flash_status("✕ Fetch failed", color=PALETTE["error"])

        coro = list_google_models(config_path=cfg_path)
        self.app.runtime.submit(coro, self, _ok, _err)

    def sync_from_app(self) -> None:
        """Rebuild model cards from `config.json` and highlight the active profile."""
        if self._loading:
            return
        self._loading = True
        try:
            cfg_path = getattr(self.app, "config_path", CONFIG_PATH)
            cfg = load_config(cfg_path)
            active_id = (
                getattr(self.app, "active_model_profile", "")
                or cfg.active_model_profile
                or getattr(self.app, "active_model", "")
                or cfg.gemini_model
            )

            for child in self._models_container.winfo_children():
                child.destroy()
            self.model_rows.clear()

            has_exact_id = any(m.id == active_id for m in cfg.models)
            for idx, profile in enumerate(cfg.models):
                if idx > 0:
                    tk.Frame(self._models_container, bg=PALETTE["border"], height=1).pack(
                        fill="x", padx=14
                    )
                is_active = (
                    profile.id == active_id
                    if has_exact_id
                    else profile.model_id == active_id
                )
                self._render_model_row(profile, is_active=is_active)

            # Refresh backend selector in case new custom backends were registered
            self.backend_combo.configure(
                values=tuple(b.name for b in list_backends())
            )
        finally:
            self._loading = False

    def _render_model_row(self, profile: ModelProfile, *, is_active: bool) -> None:
        row_bg = "#282422" if is_active else PALETTE["card"]
        row = tk.Frame(
            self._models_container,
            bg=row_bg,
            padx=16,
            pady=11,
            highlightbackground=PALETTE["accent"] if is_active else row_bg,
            highlightthickness=1 if is_active else 0,
        )
        row.pack(fill="x")

        left = tk.Frame(row, bg=row_bg)
        left.pack(side="left", fill="x", expand=True, padx=(0, 12))

        top_line = tk.Frame(left, bg=row_bg)
        top_line.pack(fill="x")

        tk.Label(
            top_line,
            text=profile.name,
            bg=row_bg,
            fg=PALETTE["text"],
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        ).pack(side="left")

        badge_bg, badge_fg = _BACKEND_BADGE_COLORS.get(
            profile.backend, (PALETTE["surface"], PALETTE["muted"])
        )
        tk.Label(
            top_line,
            text=profile.backend,
            bg=badge_bg,
            fg=badge_fg,
            padx=7,
            pady=1,
            font=("Consolas", 8, "bold"),
        ).pack(side="left", padx=(8, 0))

        if is_active:
            tk.Label(
                top_line,
                text="ACTIVE",
                bg=PALETTE["success_bg"],
                fg=PALETTE["success"],
                padx=7,
                pady=1,
                font=("Segoe UI", 7, "bold"),
            ).pack(side="left", padx=(6, 0))

        meta_parts = [f"model={profile.model_id}"]
        if profile.thinking_level:
            meta_parts.append(f"thinking={profile.thinking_level}")
        if profile.api_version:
            meta_parts.append(f"api={profile.api_version}")
        if profile.base_url:
            meta_parts.append(f"url={profile.base_url}")
        if profile.api_key:
            meta_parts.append("custom_key=set")

        tk.Label(
            left,
            text="   •   ".join(meta_parts),
            bg=row_bg,
            fg=PALETTE["muted"],
            font=("Consolas", 8),
            anchor="w",
        ).pack(anchor="w", pady=(3, 0))

        ctrl = tk.Frame(row, bg=row_bg)
        ctrl.pack(side="right")

        def _make_use(pid: str) -> Callable[[], None]:
            return lambda: self.select_model(pid)

        def _make_test(p: ModelProfile) -> Callable[[], None]:
            return lambda: self._run_model_test(p)

        def _make_edit(pid: str) -> Callable[[], None]:
            return lambda: self.edit_model(pid)

        def _make_del(pid: str) -> Callable[[], None]:
            return lambda: self.delete_model(pid)

        use_btn = make_button(
            ctrl,
            "Active ✓" if is_active else "Use Model",
            _make_use(profile.id),
            bg=PALETTE["success_bg"] if is_active else PALETTE["accent"],
            hover_bg=PALETTE["success_bg"] if is_active else PALETTE["accent_hover"],
            fg=PALETTE["success"] if is_active else "#ffffff",
            padx=10,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        )
        use_btn.pack(side="left", padx=(0, 5))

        test_btn = make_button(
            ctrl,
            "Test",
            _make_test(profile),
            padx=9,
            pady=3,
            font=("Segoe UI", 8),
        )
        test_btn.pack(side="left", padx=(0, 5))

        edit_btn = make_button(
            ctrl,
            "Edit",
            _make_edit(profile.id),
            padx=9,
            pady=3,
            font=("Segoe UI", 8),
        )
        edit_btn.pack(side="left", padx=(0, 5))

        del_btn = make_button(
            ctrl,
            "Remove",
            _make_del(profile.id),
            padx=9,
            pady=3,
            font=("Segoe UI", 8),
        )
        del_btn.pack(side="left")

        self.model_rows[profile.id] = {
            "row": row,
            "use_btn": use_btn,
            "test_btn": test_btn,
            "edit_btn": edit_btn,
            "del_btn": del_btn,
        }
