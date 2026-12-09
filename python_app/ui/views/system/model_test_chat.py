"""Floating interactive Model Test Chat window for verifying model profiles."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import dearpygui.dearpygui as dpg

from ai_bridge.models import ModelProfile

from ....studio import StudioController
from ...theme import PALETTE, RGBA, ThemeHandles
from ...widgets import card, heading_text, toolbar_row
from .helpers import profile_summary


class ModelTestChatDialog:
    """Floating window to send quick test pings or custom messages to a `ModelProfile`."""

    def __init__(
        self,
        controller: StudioController,
        themes: ThemeHandles,
        *,
        on_feedback: Callable[[str, RGBA], None] | None = None,
    ) -> None:
        self.ctrl = controller
        self.themes = themes
        self._on_feedback = on_feedback
        self._zoom_scale: float = 1.0
        self._test_chat_prof: ModelProfile | None = None
        self._test_chat_messages: list[dict[str, str]] = []
        self._test_chat_pending: bool = False

        with dpg.window(
            label="Model Test Chat",
            show=False,
            modal=False,
            no_collapse=True,
            width=640,
            height=520,
        ) as self.test_chat_win:
            dpg.bind_item_theme(self.test_chat_win, themes.popup_window)
            with (
                card(themes, kind="hero", height=82) as self.test_chat_hdr,
                toolbar_row(),
            ):
                with dpg.group():
                    with dpg.group(horizontal=True):
                        tc_tag = dpg.add_text("TEST MODEL", color=PALETTE["accent"])
                        if themes.small_font is not None:
                            dpg.bind_item_font(tc_tag, themes.small_font)
                        dpg.add_text("|", color=PALETTE["border"])
                        self.test_chat_model_txt = heading_text(
                            "Gemini Web", themes
                        )
                    with dpg.group(horizontal=True):
                        dpg.add_text("ID:", color=PALETTE["subtle"])
                        self.test_chat_id_txt = dpg.add_text(
                            "gemini-web", color=PALETTE["text"]
                        )
                        if themes.mono_font is not None:
                            dpg.bind_item_font(
                                self.test_chat_id_txt, themes.mono_font
                            )
                        dpg.add_text("|", color=PALETTE["border"])
                        dpg.add_text("Protocol:", color=PALETTE["subtle"])
                        self.test_chat_proto_txt = dpg.add_text(
                            "gemini_web", color=PALETTE["teal"]
                        )
                self.test_chat_status_txt = dpg.add_text(
                    "Ready", color=PALETTE["success"]
                )

            with card(
                themes, kind="card", height=-118, scrollable=True
            ) as self.test_chat_feed:
                pass

            self.test_chat_input = dpg.add_input_text(
                multiline=True,
                height=58,
                width=-1,
                hint="Type a test message to send to this model...",
            )
            with toolbar_row():
                with dpg.group(horizontal=True):
                    self.test_chat_send_btn = dpg.add_button(
                        label="Send Message",
                        callback=self._on_send_test_chat,
                    )
                    dpg.bind_item_theme(
                        self.test_chat_send_btn, themes.primary_btn
                    )
                    self.test_chat_quick_btn = dpg.add_button(
                        label="Quick Ping",
                        callback=self._on_quick_ping_test_chat,
                    )
                    dpg.bind_item_theme(
                        self.test_chat_quick_btn, themes.success_btn
                    )
                    clr_tc_btn = dpg.add_button(
                        label="Clear",
                        callback=self._on_clear_test_chat,
                    )
                    dpg.bind_item_theme(clr_tc_btn, themes.secondary_btn)
                close_tc_btn = dpg.add_button(
                    label="Close",
                    callback=self._close_test_chat,
                )
                dpg.bind_item_theme(close_tc_btn, themes.subtle_btn)

    def apply_zoom(self, scale: float) -> None:
        self._zoom_scale = scale
        dpg.configure_item(self.test_chat_hdr, height=max(70, round(82 * scale)))
        dpg.configure_item(self.test_chat_input, height=max(48, round(58 * scale)))
        dpg.configure_item(self.test_chat_feed, height=-max(98, round(118 * scale)))
        if dpg.get_item_configuration(self.test_chat_win).get("show"):
            self._render_test_chat_feed()

    def _emit_feedback(self, text: str, col: RGBA) -> None:
        if self._on_feedback is not None:
            self._on_feedback(text, col)

    def _sync_test_chat_header(self, prof: ModelProfile) -> None:
        proto_lbl, proto_col, status_lbl, status_col, _route = profile_summary(
            self.ctrl, prof
        )
        dpg.configure_item(self.test_chat_model_txt, default_value=prof.name)
        dpg.configure_item(self.test_chat_id_txt, default_value=prof.model_id)
        dpg.configure_item(
            self.test_chat_proto_txt,
            default_value=f"{proto_lbl} ({prof.backend})",
            color=proto_col,
        )
        dpg.configure_item(
            self.test_chat_status_txt,
            default_value="Ready" if status_lbl == "READY" else "Key needed",
            color=status_col,
        )

    def open_model_test_chat(self, prof: ModelProfile) -> None:
        """Open the interactive Model Test Chat window for `prof`."""
        prev = self._test_chat_prof
        if (
            prev is None
            or prev.id != prof.id
            or prev.backend != prof.backend
            or prev.model_id != prof.model_id
        ):
            self._test_chat_messages.clear()
        self._test_chat_prof = prof
        self._sync_test_chat_header(prof)
        self._render_test_chat_feed()

        if dpg.is_viewport_ok():
            vw = max(720, int(dpg.get_viewport_client_width() or 1280))
            vh = max(560, int(dpg.get_viewport_client_height() or 820))
        else:
            vw, vh = 1280, 820
        w = min(vw - 40, max(480, round(640 * self._zoom_scale)))
        h = min(vh - 40, max(400, round(520 * self._zoom_scale)))
        pos = [max(16, (vw - w) // 2), max(16, (vh - h) // 2)]
        dpg.configure_item(
            self.test_chat_win,
            show=True,
            width=w,
            height=h,
            pos=pos,
        )
        dpg.focus_item(self.test_chat_input)

    def _close_test_chat(self) -> None:
        dpg.configure_item(self.test_chat_win, show=False)

    def _on_clear_test_chat(self) -> None:
        self._test_chat_messages.clear()
        if self._test_chat_prof is not None and not self._test_chat_pending:
            self._sync_test_chat_header(self._test_chat_prof)
        self._render_test_chat_feed()

    def _on_send_test_chat(self) -> None:
        self.send_test_chat_message()

    def _on_quick_ping_test_chat(self) -> None:
        self.send_test_chat_message(
            "Hello! Reply concisely to confirm you are working."
        )

    def _render_test_chat_feed(self) -> None:
        dpg.delete_item(self.test_chat_feed, children_only=True)
        wrap_w = max(320, round((640 - 92) * self._zoom_scale))
        if not self._test_chat_messages:
            with dpg.group(parent=self.test_chat_feed):
                dpg.add_spacer(height=16)
                hint = dpg.add_text(
                    "Type a test message below and click 'Send Message', or click 'Quick Ping' "
                    "to test this model and view the response here.",
                    color=PALETTE["muted"],
                    wrap=wrap_w,
                )
                if self.themes.small_font is not None:
                    dpg.bind_item_font(hint, self.themes.small_font)
            return

        for msg in self._test_chat_messages:
            role = msg.get("role", "model")
            sender = msg.get("sender", "AI")
            meta = msg.get("meta", "")
            text = msg.get("text", "")
            if role == "user":
                sender_col = PALETTE["blue"]
                card_kind = "subcard"
                body_col = PALETTE["text"]
            elif role == "error":
                sender_col = PALETTE["error"]
                card_kind = "subcard"
                body_col = PALETTE["error"]
            else:
                sender_col = PALETTE["accent"]
                card_kind = "hero"
                body_col = PALETTE["text"]

            with card(
                self.themes,
                kind=card_kind,  # type: ignore[arg-type]
                parent=self.test_chat_feed,
                auto_resize_y=True,
            ):
                with toolbar_row():
                    lbl = dpg.add_text(sender, color=sender_col)
                    if self.themes.small_font is not None:
                        dpg.bind_item_font(lbl, self.themes.small_font)
                    if meta:
                        meta_txt = dpg.add_text(meta, color=PALETTE["muted"])
                        if self.themes.small_font is not None:
                            dpg.bind_item_font(meta_txt, self.themes.small_font)
                dpg.add_text(text, color=body_col, wrap=wrap_w)

        if self._test_chat_pending:
            with dpg.group(parent=self.test_chat_feed, horizontal=True):
                dpg.add_text("Waiting for model reply...", color=PALETTE["blue"])
        dpg.set_y_scroll(self.test_chat_feed, 10_000_000)

    def send_test_chat_message(self, prompt_text: str | None = None) -> None:
        """Send a test prompt through the selected model and stream the result into the chat box."""
        prof = self._test_chat_prof or self.ctrl.active_profile()
        if not dpg.get_item_configuration(self.test_chat_win).get("show"):
            self.open_model_test_chat(prof)

        if self._test_chat_pending or self.ctrl.busy:
            dpg.configure_item(
                self.test_chat_status_txt,
                default_value="Busy - wait for active task",
                color=PALETTE["warn"],
            )
            return

        if prompt_text is None:
            raw = str(dpg.get_value(self.test_chat_input) or "")
            msg = raw.strip() or "Hello! Reply concisely to confirm you are online."
            dpg.set_value(self.test_chat_input, "")
        else:
            msg = prompt_text.strip() or "Reply with exactly OK."

        self._run_model_test(prof, prompt=msg)

    def _run_model_test(
        self, prof: ModelProfile, *, prompt: str | None = None
    ) -> None:
        msg = (prompt or "").strip() or "Reply with exactly OK."
        if not dpg.get_item_configuration(self.test_chat_win).get("show"):
            self.open_model_test_chat(prof)
        self._test_chat_prof = prof
        self._sync_test_chat_header(prof)
        self._test_chat_messages.append(
            {"role": "user", "sender": "You", "meta": prof.model_id, "text": msg}
        )
        self._test_chat_pending = True
        dpg.configure_item(
            self.test_chat_status_txt, default_value="Sending...", color=PALETTE["blue"]
        )
        self._emit_feedback(
            f"Testing {prof.model_id} [{prof.backend}]...",
            PALETTE["blue"],
        )
        self._render_test_chat_feed()

        def _ok(res: dict[str, Any]) -> None:
            self._test_chat_pending = False
            full_reply = str(res.get("reply") or "").strip() or "(empty response)"
            short_reply = full_reply.replace("\n", " ")[:120]
            ms = res.get("elapsed_ms", 0)
            self._test_chat_messages.append(
                {
                    "role": "model",
                    "sender": prof.name,
                    "meta": f"{prof.backend} · {ms} ms",
                    "text": full_reply,
                }
            )
            dpg.configure_item(
                self.test_chat_status_txt,
                default_value=f"OK ({ms} ms)",
                color=PALETTE["success"],
            )
            self._emit_feedback(
                f"OK: {prof.model_id} [{prof.backend}] ({ms} ms): {short_reply}",
                PALETTE["success"],
            )
            self._render_test_chat_feed()

        def _err(exc: Exception) -> None:
            self._test_chat_pending = False
            self._test_chat_messages.append(
                {
                    "role": "error",
                    "sender": "Error",
                    "meta": f"{prof.model_id} [{prof.backend}]",
                    "text": str(exc),
                }
            )
            dpg.configure_item(
                self.test_chat_status_txt,
                default_value="Failed",
                color=PALETTE["error"],
            )
            self._emit_feedback(
                f"Test failed for {prof.model_id}: {exc}",
                PALETTE["error"],
            )
            self._render_test_chat_feed()

        self.ctrl.test_model_profile_async(
            prof, prompt=msg, on_done=_ok, on_fail=_err
        )
