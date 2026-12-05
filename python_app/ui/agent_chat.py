from __future__ import annotations

import re
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from ..dumper import ProblemFlowState
from .theme import PALETTE, make_button


class AgentChatPanel(tk.Frame):
    """Flexible Agent conversational workspace with collapsible traces and context chips."""

    CONTEXT_OPTIONS: tuple[tuple[str, str], ...] = (
        ("statement", "Statement"),
        ("generator", "Generator"),
        ("validator", "Validator"),
        ("solutions", "Solutions"),
        ("reports", "Reports"),
    )

    def __init__(
        self,
        parent: tk.Misc,
        *,
        model_name: str = "gemini",
        backend_name: str = "",
        on_send: Callable[[str, set[str]], None] | None = None,
        on_clear: Callable[[], None] | None = None,
        on_toggle_focus: Callable[[], None] | None = None,
        on_open_models: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, bg=PALETTE["bg"])
        self._on_send = on_send
        self._on_clear = on_clear
        self._on_toggle_focus = on_toggle_focus
        self._on_open_models = on_open_models
        self._model_name = model_name
        self._backend_name = backend_name
        self._flow: ProblemFlowState | None = None
        self._last_sig: tuple[int, int, bool, int] = (-1, -1, False, -1)
        self._expand_all_traces = False
        self._expanded_indices: set[int] = set()
        self._context_keys: set[str] = {"statement", "generator", "validator", "reports"}
        self._chip_buttons: dict[str, tk.Button] = {}
        self._placeholder_active = True
        self._placeholder_text = (
            "Ask Agent anything about this problem, tests, or PC^2 runs..."
        )
        self._focused_mode = False

        self._build_ui()

    def _build_ui(self) -> None:
        # Top compact conversation header
        hdr = tk.Frame(self, bg=PALETTE["bg"], padx=14, pady=8)
        hdr.pack(fill="x")

        left = tk.Frame(hdr, bg=PALETTE["bg"])
        left.pack(side="left", fill="x", expand=True)

        tk.Label(
            left,
            text="✦",
            bg=PALETTE["bg"],
            fg=PALETTE["accent"],
            font=("Segoe UI", 12, "bold"),
        ).pack(side="left", padx=(0, 6))

        tk.Label(
            left,
            text="Agent Chat",
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            font=("Segoe UI", 11, "bold"),
        ).pack(side="left", padx=(0, 8))

        self.model_pill = tk.Label(
            left,
            text=self._format_model_pill(),
            bg=PALETTE["surface"],
            fg=PALETTE["muted"],
            padx=8,
            pady=2,
            font=("Consolas", 8),
        )
        self.model_pill.pack(side="left", padx=(0, 6))

        if self._on_open_models is not None:
            make_button(
                left,
                "Switch Model",
                self._on_open_models,
                padx=8,
                pady=2,
                font=("Segoe UI", 8),
            ).pack(side="left")

        right = tk.Frame(hdr, bg=PALETTE["bg"])
        right.pack(side="right")

        self.traces_btn = make_button(
            right,
            "Traces: Compact",
            self._toggle_all_traces,
            padx=8,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        )
        self.traces_btn.pack(side="left", padx=(0, 6))

        if self._on_toggle_focus is not None:
            self.focus_btn = make_button(
                right,
                "Focus Chat",
                self._handle_focus_toggle,
                padx=8,
                pady=3,
                font=("Segoe UI", 8, "bold"),
            )
            self.focus_btn.pack(side="left", padx=(0, 6))

        make_button(
            right,
            "Clear",
            self._handle_clear,
            padx=8,
            pady=3,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")

        tk.Frame(self, bg=PALETTE["border"], height=1).pack(fill="x")

        # Scrollable conversational message feed
        feed_frame = tk.Frame(self, bg=PALETTE["bg"])
        feed_frame.pack(fill="both", expand=True)

        self.chat_text = tk.Text(
            feed_frame,
            bg=PALETTE["bg"],
            fg=PALETTE["text"],
            insertbackground=PALETTE["text"],
            selectbackground=PALETTE["surface_alt"],
            selectforeground=PALETTE["text"],
            relief="flat",
            wrap="word",
            padx=20,
            pady=14,
            font=("Segoe UI", 10),
            state="disabled",
            bd=0,
            highlightthickness=0,
            spacing1=2,
            spacing2=2,
            spacing3=3,
        )
        scroll = ttk.Scrollbar(
            feed_frame, orient="vertical", command=self.chat_text.yview
        )
        self.chat_text.configure(yscrollcommand=scroll.set)
        self.chat_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._configure_tags()

        # Flexible bottom Agent composer card
        composer_outer = tk.Frame(self, bg=PALETTE["bg"])
        composer_outer.pack(fill="x", padx=16, pady=(6, 14))

        self.composer_box = tk.Frame(
            composer_outer,
            bg=PALETTE["card"],
            highlightbackground="#3f3f39",
            highlightthickness=1,
            padx=12,
            pady=8,
        )
        self.composer_box.pack(fill="x")

        # Context attachment chips inside top of composer
        chips_row = tk.Frame(self.composer_box, bg=PALETTE["card"])
        chips_row.pack(fill="x", pady=(0, 6))
        tk.Label(
            chips_row,
            text="Context:",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left", padx=(0, 6))

        def _make_chip_cmd(chip_key: str) -> Callable[[], None]:
            return lambda: self._toggle_context(chip_key)

        for key, label in self.CONTEXT_OPTIONS:
            btn = tk.Button(
                chips_row,
                text=label,
                command=_make_chip_cmd(key),
                relief="flat",
                bd=0,
                padx=8,
                pady=2,
                cursor="hand2",
                font=("Segoe UI", 8),
            )
            btn.pack(side="left", padx=(0, 5))
            self._chip_buttons[key] = btn
        self._refresh_chips()

        # Multi-line composer input
        self.input_text = tk.Text(
            self.composer_box,
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            insertbackground=PALETTE["text"],
            selectbackground=PALETTE["surface_alt"],
            relief="flat",
            wrap="word",
            height=3,
            font=("Segoe UI", 10),
            bd=0,
            highlightthickness=0,
        )
        self.input_text.pack(fill="x")
        self.input_text.insert("1.0", self._placeholder_text)
        self.input_text.bind("<FocusIn>", self._on_input_focus_in)
        self.input_text.bind("<FocusOut>", self._on_input_focus_out)
        self.input_text.bind("<Return>", self._on_enter_pressed)
        self.input_text.bind("<KeyRelease>", self._auto_resize_input)

        # Composer footer row
        comp_foot = tk.Frame(self.composer_box, bg=PALETTE["card"])
        comp_foot.pack(fill="x", pady=(6, 0))

        tk.Label(
            comp_foot,
            text="Enter to send • Shift+Enter newline",
            bg=PALETTE["card"],
            fg=PALETTE["muted"],
            font=("Segoe UI", 8),
        ).pack(side="left")

        self.send_btn = make_button(
            comp_foot,
            "↑ Send",
            self._send_current_input,
            bg=PALETTE["accent"],
            hover_bg=PALETTE["accent_hover"],
            fg="#ffffff",
            padx=12,
            pady=4,
            font=("Segoe UI", 9, "bold"),
        )
        self.send_btn.pack(side="right")

        def _make_quick_cmd(prompt_body: str) -> Callable[[], None]:
            return lambda: self._submit_prompt_text(prompt_body)

        for q_label, q_prompt in (
            ("Edge cases", "List subtle corner/edge cases in the statement and check if inputs/ covers them."),
            ("Debug PC^2", "Summarize the latest PC^2 results/warnings and suggest next fixes."),
        ):
            make_button(
                comp_foot,
                q_label,
                _make_quick_cmd(q_prompt),
                padx=8,
                pady=3,
                font=("Segoe UI", 8),
            ).pack(side="right", padx=(0, 6))

    def _configure_tags(self) -> None:
        c = self.chat_text
        c.tag_configure("meta", foreground=PALETTE["muted"], font=("Segoe UI", 8))
        c.tag_configure("sparkle", foreground=PALETTE["accent"], font=("Segoe UI", 10, "bold"))
        c.tag_configure("assistant_name", foreground=PALETTE["text"], font=("Segoe UI", 10, "bold"))
        c.tag_configure(
            "user_badge",
            foreground=PALETTE["text"],
            background=PALETTE["user_bubble"],
            font=("Segoe UI", 9, "bold"),
            lmargin1=16,
            lmargin2=16,
            rmargin=16,
        )
        c.tag_configure(
            "user_body",
            foreground=PALETTE["text"],
            background=PALETTE["user_bubble"],
            font=("Segoe UI", 10),
            lmargin1=16,
            lmargin2=16,
            rmargin=16,
        )
        c.tag_configure("role_step", foreground="#60a5fa", font=("Segoe UI", 9, "bold"))
        c.tag_configure("role_prompt", foreground="#eab308", font=("Segoe UI", 9, "bold"))
        c.tag_configure("role_retry", foreground="#fb923c", font=("Segoe UI", 9, "bold"))
        c.tag_configure("role_error", foreground=PALETTE["error"], font=("Segoe UI", 9, "bold"))
        c.tag_configure("body", foreground=PALETTE["text"], font=("Segoe UI", 10))
        c.tag_configure(
            "heading", foreground=PALETTE["text"], font=("Segoe UI", 11, "bold")
        )
        c.tag_configure(
            "bold_prose", foreground=PALETTE["text"], font=("Segoe UI", 10, "bold")
        )
        c.tag_configure(
            "inline_code",
            foreground="#e6c8a8",
            background=PALETTE["surface"],
            font=("Consolas", 9),
        )
        c.tag_configure(
            "code_hdr",
            foreground=PALETTE["muted"],
            background="#1b1b19",
            font=("Consolas", 8),
            lmargin1=14,
            lmargin2=14,
            rmargin=14,
        )
        c.tag_configure(
            "copy_btn",
            foreground=PALETTE["accent"],
            background="#1b1b19",
            font=("Segoe UI", 8, "bold"),
        )
        c.tag_configure(
            "code_block",
            foreground="#e8e6de",
            background=PALETTE["code_bg"],
            font=("Consolas", 9),
            lmargin1=14,
            lmargin2=14,
            rmargin=14,
        )
        c.tag_configure(
            "trace_toggle",
            foreground=PALETTE["muted"],
            background="#1d1d1b",
            font=("Consolas", 8),
            lmargin1=10,
            lmargin2=10,
            rmargin=10,
        )
        c.tag_configure(
            "thought_body",
            foreground="#9d9b91",
            background="#1d1d1b",
            font=("Consolas", 9, "italic"),
            lmargin1=14,
            lmargin2=14,
            rmargin=14,
        )

    def _toggle_context(self, key: str) -> None:
        if key in self._context_keys:
            self._context_keys.remove(key)
        else:
            self._context_keys.add(key)
        self._refresh_chips()

    def _refresh_chips(self) -> None:
        for key, btn in self._chip_buttons.items():
            active = key in self._context_keys
            btn.configure(
                bg="#332722" if active else PALETTE["surface"],
                fg=PALETTE["text"] if active else PALETTE["muted"],
                highlightthickness=1,
                highlightbackground=PALETTE["accent"] if active else PALETTE["border"],
            )

    def _on_input_focus_in(self, _event: tk.Event[tk.Misc]) -> None:
        if self._placeholder_active:
            self._placeholder_active = False
            self.input_text.delete("1.0", "end")
            self.input_text.configure(fg=PALETTE["text"])

    def _on_input_focus_out(self, _event: tk.Event[tk.Misc]) -> None:
        if not self.input_text.get("1.0", "end").strip():
            self._placeholder_active = True
            self.input_text.insert("1.0", self._placeholder_text)
            self.input_text.configure(fg=PALETTE["muted"])
            self.input_text.configure(height=3)

    def _auto_resize_input(self, _event: tk.Event[tk.Misc]) -> None:
        if self._placeholder_active:
            return
        lines = self.input_text.get("1.0", "end-1c").splitlines() or [""]
        h = min(7, max(3, len(lines)))
        if int(str(self.input_text.cget("height"))) != h:
            self.input_text.configure(height=h)

    def _on_enter_pressed(self, event: tk.Event[tk.Misc]) -> str | None:
        shift_held = bool(int(getattr(event, "state", 0)) & 0x0001)
        if shift_held:
            return None
        self._send_current_input()
        return "break"

    def _send_current_input(self) -> None:
        if self._placeholder_active:
            return
        raw = self.input_text.get("1.0", "end-1c").strip()
        if not raw:
            return
        self.input_text.delete("1.0", "end")
        self.input_text.configure(height=3)
        self._submit_prompt_text(raw)

    def _submit_prompt_text(self, text: str) -> None:
        if self._on_send is not None and text.strip():
            self._on_send(text.strip(), set(self._context_keys))

    def _toggle_all_traces(self) -> None:
        self._expand_all_traces = not self._expand_all_traces
        self.traces_btn.configure(
            text="Traces: Expanded" if self._expand_all_traces else "Traces: Compact"
        )
        if self._flow is not None:
            self.render_flow(self._flow, force=True)

    def _handle_focus_toggle(self) -> None:
        self._focused_mode = not self._focused_mode
        if hasattr(self, "focus_btn"):
            self.focus_btn.configure(
                text="Show Docs" if self._focused_mode else "Focus Chat"
            )
        if self._on_toggle_focus is not None:
            self._on_toggle_focus()

    def _handle_clear(self) -> None:
        self._expanded_indices.clear()
        if self._on_clear is not None:
            self._on_clear()

    def _format_model_pill(self) -> str:
        if self._backend_name:
            return f"{self._model_name} · {self._backend_name}"
        return self._model_name

    def set_model_name(self, model_name: str, *, backend_name: str = "") -> None:
        self._model_name = model_name
        self._backend_name = backend_name
        self.model_pill.configure(text=self._format_model_pill())

    def render_flow(self, flow: ProblemFlowState, *, force: bool = False) -> None:
        """Render or incrementally refresh the chat transcript with collapsible traces."""
        self._flow = flow
        sig = (
            len(flow.chat_log),
            len(flow.chat_log[-1].text) if flow.chat_log else 0,
            self._expand_all_traces,
            len(self._expanded_indices),
        )
        if not force and sig == self._last_sig:
            return
        self._last_sig = sig

        at_bottom = self.chat_text.yview()[1] >= 0.93 or len(flow.chat_log) <= 1
        c = self.chat_text
        c.configure(state="normal")
        c.delete("1.0", "end")

        if not flow.chat_log:
            c.insert("end", "✦ ", "sparkle")
            c.insert("end", "Agent Chat Ready\n", "assistant_name")
            c.insert(
                "end",
                "Ask questions below, pick context chips (Statement, Generator, Validator, Solutions, Reports), "
                "or click Run Graph / any workflow node to watch the agent & tools stream live.\n",
                "meta",
            )
        else:
            for idx, entry in enumerate(flow.chat_log):
                self._insert_entry(idx, entry.role, entry.step_label, entry.timestamp, entry.text)

        if at_bottom:
            c.see("end")
        c.configure(state="disabled")

    def _insert_entry(
        self, idx: int, role: str, step_label: str, stamp: str, text: str
    ) -> None:
        c = self.chat_text
        if role in {"thought", "tool"}:
            expanded = self._expand_all_traces or idx in self._expanded_indices
            tag_name = f"toggle_{idx}"
            label = "AGENT THINKING" if role == "thought" else "TOOL"
            stripped = text.strip()
            line_count = max(1, len(stripped.splitlines()))
            unit = "line" if line_count == 1 else "lines"
            arrow = "▾" if expanded else "▸"
            suffix = "" if expanded else f"  ·  {line_count} {unit} (click to expand)"
            c.insert("end", f"{arrow} [{label}] ({step_label} · {stamp}){suffix}\n", ("trace_toggle", tag_name))

            def _flip(_e: tk.Event[tk.Misc], target_idx: int = idx) -> None:
                if target_idx in self._expanded_indices:
                    self._expanded_indices.remove(target_idx)
                else:
                    self._expanded_indices.add(target_idx)
                if self._flow is not None:
                    self.render_flow(self._flow, force=True)

            c.tag_bind(tag_name, "<Button-1>", _flip)
            c.tag_bind(tag_name, "<Enter>", lambda _e: c.configure(cursor="hand2"))
            c.tag_bind(tag_name, "<Leave>", lambda _e: c.configure(cursor=""))
            if expanded:
                body = text.rstrip() + "\n"
                c.insert("end", body + "\n", "thought_body")
            return

        if role == "user":
            c.insert("end", f"You  ·  {stamp}\n", "user_badge")
            c.insert("end", f"{text.strip()}\n\n", "user_body")
            return

        if role == "prompt":
            c.insert("end", f"[{stamp}] ", "meta")
            c.insert("end", "[STEP -> MODEL] ", "role_prompt")
            c.insert("end", f"({step_label})\n", "meta")
            body = text.rstrip()
            if len(body) > 360 and idx not in self._expanded_indices and not self._expand_all_traces:
                tag_name = f"prompt_toggle_{idx}"
                c.insert("end", body[:260] + " ... ", "user_body")
                c.insert("end", "[expand prompt]\n\n", ("trace_toggle", tag_name))

                def _expand_prompt(_e: tk.Event[tk.Misc], target_idx: int = idx) -> None:
                    self._expanded_indices.add(target_idx)
                    if self._flow is not None:
                        self.render_flow(self._flow, force=True)

                c.tag_bind(tag_name, "<Button-1>", _expand_prompt)
            else:
                c.insert("end", body + "\n\n", "user_body")
            return

        if role == "model":
            c.insert("end", "✦ ", "sparkle")
            c.insert("end", f"Agent  ·  {step_label}", "assistant_name")
            c.insert("end", f"  {stamp}\n", "meta")
            self._insert_rich_markdown(text, idx)
            c.insert("end", "\n")
            return

        tag_map = {
            "step": ("STEP", "role_step"),
            "retry": ("RETRY", "role_retry"),
            "error": ("ERROR", "role_error"),
        }
        badge_lbl, role_tag = tag_map.get(role, (role.upper(), "role_step"))
        c.insert("end", f"[{stamp}] ", "meta")
        c.insert("end", f"[{badge_lbl}] ", role_tag)
        c.insert("end", f"({step_label})  ", "meta")
        c.insert("end", text.strip() + "\n\n", "body")

    def _insert_rich_markdown(self, raw_text: str, msg_idx: int) -> None:
        c = self.chat_text
        pattern = re.compile(r"```([A-Za-z0-9_+-]*)\r?\n(.*?)(?:\r?\n```|$)", re.DOTALL)
        pos = 0
        for block_idx, match in enumerate(pattern.finditer(raw_text)):
            if match.start() > pos:
                self._insert_prose_segment(raw_text[pos : match.start()])
            lang = match.group(1) or "code"
            code_body = match.group(2).rstrip("\n")
            copy_tag = f"copy_{msg_idx}_{block_idx}"

            c.insert("end", f" {lang}   ", "code_hdr")
            c.insert("end", "[Copy code]\n", ("copy_btn", copy_tag))

            def _copy_snippet(
                _e: tk.Event[tk.Misc], snippet: str = code_body, tag: str = copy_tag
            ) -> None:
                c.clipboard_clear()
                c.clipboard_append(snippet)
                c.configure(state="normal")
                ranges = c.tag_ranges(tag)
                if ranges:
                    c.delete(ranges[0], ranges[1])
                    c.insert(ranges[0], "[Copied ✓]\n", ("copy_btn", tag))
                c.configure(state="disabled")

            c.tag_bind(copy_tag, "<Button-1>", _copy_snippet)
            c.tag_bind(copy_tag, "<Enter>", lambda _e: c.configure(cursor="hand2"))
            c.tag_bind(copy_tag, "<Leave>", lambda _e: c.configure(cursor=""))
            c.insert("end", code_body + "\n\n", "code_block")
            pos = match.end()

        if pos < len(raw_text):
            self._insert_prose_segment(raw_text[pos:])

    def _insert_prose_segment(self, text: str) -> None:
        c = self.chat_text
        for line in text.splitlines(keepends=True):
            stripped = line.lstrip()
            if stripped.startswith("#"):
                c.insert("end", stripped.lstrip("#").strip() + "\n", "heading")
                continue
            token_re = re.compile(r"(`[^`\n]+`|\*\*[^*\n]+\*\*)")
            idx = 0
            for m in token_re.finditer(line):
                if m.start() > idx:
                    c.insert("end", line[idx : m.start()], "body")
                tok = m.group(0)
                if tok.startswith("`"):
                    c.insert("end", tok[1:-1], "inline_code")
                else:
                    c.insert("end", tok[2:-2], "bold_prose")
                idx = m.end()
            if idx < len(line):
                c.insert("end", line[idx:], "body")
