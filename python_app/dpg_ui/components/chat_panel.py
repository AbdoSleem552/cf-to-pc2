"""Claude-style streaming agent trace & problem Q&A panel in Dear PyGui."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import dearpygui.dearpygui as dpg

from ...dumper import ChatEntry, ProblemFlowState
from ..theme import PALETTE, ThemeHandles

_ROLE_LABELS: dict[str, tuple[str, tuple[int, int, int, int]]] = {
    "user": ("You", PALETTE["blue"]),
    "model": ("AI Reply", PALETTE["accent"]),
    "thought": ("Thinking", PALETTE["purple"]),
    "prompt": ("Sent to AI", PALETTE["warn"]),
    "tool": ("Tool / PC^2", PALETTE["teal"]),
    "retry": ("Notice", PALETTE["warn"]),
    "step": ("Step", PALETTE["success"]),
    "error": ("Error", PALETTE["error"]),
}


class AgentChatPanel:
    """Right-side live AI trace and conversational problem inspector."""

    def __init__(
        self,
        parent: int | str,
        themes: ThemeHandles,
        *,
        on_send: Callable[[str, set[str]], Any] | None = None,
        on_clear: Callable[[], None] | None = None,
        on_dock_toggle: Callable[[], None] | None = None,
        on_collapse: Callable[[], None] | None = None,
    ) -> None:
        self.themes = themes
        self._on_send = on_send
        self._on_clear = on_clear
        self._on_dock_toggle = on_dock_toggle
        self._on_collapse = on_collapse
        self._rendered_sig: tuple[object, ...] = ()
        self._last_flow_id: int = 0
        self._last_msg_count: int = 0
        self._last_tail_len: int = 0
        self._expanded_indices: set[int] = set()
        self._scroll_frames: int = 0
        self._zoom_scale: float = 1.0

        with dpg.child_window(
            parent=parent, border=True, no_scrollbar=True, no_scroll_with_mouse=True
        ) as self.root:
            dpg.bind_item_theme(self.root, themes.card_child)
            with dpg.table(
                header_row=False,
                policy=dpg.mvTable_SizingStretchProp,
                borders_innerH=False,
                borders_outerH=False,
                borders_innerV=False,
                borders_outerV=False,
            ):
                dpg.add_table_column(init_width_or_weight=1.0)
                dpg.add_table_column(width_fixed=True)
                with dpg.table_row():
                    title = dpg.add_text("Agent Trace & Chat", color=PALETTE["text"])
                    if themes.heading_font is not None:
                        dpg.bind_item_font(title, themes.heading_font)
                    with dpg.group(horizontal=True):
                        self.dock_btn: int | str | None = None
                        self.collapse_btn: int | str | None = None
                        if on_dock_toggle is not None:
                            self.dock_btn = dpg.add_image_button(
                                themes.icons["dock_left"],
                                width=18,
                                height=18,
                                callback=self._handle_dock_toggle,
                            )
                            dpg.bind_item_theme(self.dock_btn, themes.icon_btn)
                            with dpg.tooltip(self.dock_btn):
                                dpg.add_text("Move Agent Chat Left / Right")
                        if on_collapse is not None:
                            self.collapse_btn = dpg.add_image_button(
                                themes.icons["chevron_right"],
                                width=18,
                                height=18,
                                callback=self._handle_collapse,
                            )
                            dpg.bind_item_theme(self.collapse_btn, themes.icon_btn)
                            with dpg.tooltip(self.collapse_btn):
                                dpg.add_text("Hide Agent Chat")
                        clr_btn = dpg.add_button(
                            label="Clear",
                            callback=self._handle_clear,
                        )
                        dpg.bind_item_theme(clr_btn, themes.secondary_btn)

            with dpg.group(horizontal=True):
                dpg.add_text("Show:", color=PALETTE["muted"])
                self.show_user_chk = dpg.add_checkbox(
                    label="My msgs",
                    default_value=True,
                    callback=self.force_refresh,
                )
                self.show_sent_chk = dpg.add_checkbox(
                    label="Sent to AI",
                    default_value=True,
                    callback=self.force_refresh,
                )
                self.show_prompts_chk = dpg.add_checkbox(
                    label="Details",
                    default_value=False,
                    callback=self.force_refresh,
                )

            with dpg.group(horizontal=True):
                dpg.add_text("Context:", color=PALETTE["muted"])
                self.ctx_stmt = dpg.add_checkbox(label="Stmt", default_value=True)
                self.ctx_samples = dpg.add_checkbox(label="Samples", default_value=True)
                self.ctx_sols = dpg.add_checkbox(label="Sols", default_value=True)
                self.ctx_scripts = dpg.add_checkbox(label="Scripts", default_value=True)

            dpg.add_separator()
            self.feed = dpg.add_child_window(height=-108, border=False)

            dpg.add_separator()
            self.input_box = dpg.add_input_text(
                multiline=True,
                height=54,
                width=-1,
                hint="Ask AI about this problem, tests, or failing solutions...",
            )
            with dpg.group(horizontal=True):
                self.send_btn = dpg.add_button(
                    label="Send to AI",
                    callback=self._handle_send,
                )
                dpg.bind_item_theme(self.send_btn, themes.primary_btn)
                self.msg_count_text = dpg.add_text("0 messages", color=PALETTE["muted"])

        self._last_flow: ProblemFlowState | None = None

    def apply_zoom(self, scale: float) -> None:
        self._zoom_scale = scale
        icon_px = max(16, round(18 * scale))
        for btn in (self.dock_btn, self.collapse_btn):
            if btn is not None and dpg.does_item_exist(btn):
                dpg.configure_item(btn, width=icon_px, height=icon_px)
        dpg.configure_item(self.feed, height=-max(90, round(108 * scale)))
        dpg.configure_item(self.input_box, height=max(44, round(54 * scale)))
        if self._last_flow is not None:
            self.render_flow(self._last_flow, force=True)

    def _handle_clear(self) -> None:
        self._expanded_indices.clear()
        if self._on_clear is not None:
            self._on_clear()

    def _handle_dock_toggle(self) -> None:
        if self._on_dock_toggle is not None:
            self._on_dock_toggle()

    def _handle_collapse(self) -> None:
        if self._on_collapse is not None:
            self._on_collapse()

    def set_dock_side(self, side: str) -> None:
        if self.dock_btn is not None and dpg.does_item_exist(self.dock_btn):
            dpg.configure_item(
                self.dock_btn,
                texture_tag=self.themes.icons[
                    "dock_right" if side == "left" else "dock_left"
                ],
            )
        if self.collapse_btn is not None and dpg.does_item_exist(self.collapse_btn):
            dpg.configure_item(
                self.collapse_btn,
                texture_tag=self.themes.icons[
                    "chevron_left" if side == "left" else "chevron_right"
                ],
            )

    def _on_toggle_card_details(
        self, _sender: int | str, _app_data: Any, user_data: Any
    ) -> None:
        if isinstance(user_data, int):
            if user_data in self._expanded_indices:
                self._expanded_indices.remove(user_data)
            else:
                self._expanded_indices.add(user_data)
            self.force_refresh()

    def _selected_context(self) -> set[str]:
        ctx: set[str] = set()
        if dpg.get_value(self.ctx_stmt):
            ctx.add("statement")
        if dpg.get_value(self.ctx_samples):
            ctx.add("samples")
        if dpg.get_value(self.ctx_sols):
            ctx.add("solutions")
        if dpg.get_value(self.ctx_scripts):
            ctx.add("scripts")
        return ctx

    def _handle_send(self) -> None:
        text = str(dpg.get_value(self.input_box) or "").strip()
        if not text:
            return
        sent_ok = True
        if self._on_send is not None:
            res = self._on_send(text, self._selected_context())
            if res is False:
                sent_ok = False
        if sent_ok:
            dpg.set_value(self.input_box, "")

    def force_refresh(self) -> None:
        if self._last_flow is not None:
            self.render_flow(self._last_flow, force=True)

    def tick(self) -> None:
        """Finish any pending scroll-to-bottom after Dear PyGui computes new feed geometry."""
        if self._scroll_frames <= 0:
            return
        self._scroll_frames -= 1
        if dpg.does_item_exist(self.feed):
            max_y = dpg.get_y_scroll_max(self.feed)
            if max_y > 0:
                dpg.set_y_scroll(self.feed, max_y)

    def render_flow(self, flow: ProblemFlowState | None, *, force: bool = False) -> None:
        self._last_flow = flow
        if flow is None:
            self._last_flow_id = 0
            self._last_msg_count = 0
            self._last_tail_len = 0
            self._rendered_sig = ("none",)
            dpg.delete_item(self.feed, children_only=True)
            dpg.add_text(
                "Select a problem to view AI trace & chat.",
                parent=self.feed,
                color=PALETTE["muted"],
            )
            dpg.configure_item(self.msg_count_text, default_value="0 messages")
            return

        if id(flow) != self._last_flow_id:
            self._expanded_indices.clear()
            self._last_flow_id = id(flow)

        msgs: list[ChatEntry] = flow.chat_log
        show_user = bool(dpg.get_value(self.show_user_chk))
        show_sent = bool(dpg.get_value(self.show_sent_chk))
        show_details = bool(dpg.get_value(self.show_prompts_chk))
        tail_len = len(msgs[-1].text) if msgs else 0
        tail_det_len = len(msgs[-1].details) if msgs else 0
        sig = (
            id(flow),
            len(msgs),
            tail_len,
            tail_det_len,
            show_user,
            show_sent,
            show_details,
            tuple(sorted(self._expanded_indices)),
        )
        if not force and sig == self._rendered_sig:
            return
        self._rendered_sig = sig

        has_new_activity = (
            len(msgs) != self._last_msg_count or tail_len != self._last_tail_len
        )
        self._last_msg_count = len(msgs)
        self._last_tail_len = tail_len

        dpg.delete_item(self.feed, children_only=True)

        visible_count = 0
        for idx, msg in enumerate(msgs):
            role = msg.role or "model"
            text = msg.text or ""
            details = msg.details or ""
            step_lbl = msg.step_label or ""

            if role == "user" and not show_user:
                continue
            if role == "prompt" and not show_sent and not show_details:
                continue
            if role == "thought" and not show_details:
                continue

            visible_count += 1
            role_title, role_col = _ROLE_LABELS.get(role, ("AI", PALETTE["text"]))
            header = (
                f"{role_title}"
                + (f" · {step_lbl}" if step_lbl else "")
                + (f" [{msg.timestamp}]" if msg.timestamp else "")
            )
            is_expanded = show_details or (idx in self._expanded_indices)
            if is_expanded and details:
                body_text = (
                    details
                    if role == "prompt"
                    else f"{text}\n\n--- Details ---\n{details}"
                )
            else:
                body_text = text

            # Use a natural-height group inside self.feed so every message bubble sizes
            # cleanly to its content instead of expanding to 100% of feed height.
            wrap_w = max(240, round(335 * self._zoom_scale))
            with dpg.group(parent=self.feed):
                dpg.add_text(header, color=role_col)
                dpg.add_text(body_text, wrap=wrap_w, color=PALETTE["text"])
                if details and not show_details:
                    dt_btn = dpg.add_button(
                        label="Hide Details" if idx in self._expanded_indices else "Show Details",
                        user_data=idx,
                        callback=self._on_toggle_card_details,
                    )
                    dpg.bind_item_theme(dt_btn, self.themes.subtle_btn)
                dpg.add_separator()

        if visible_count == 0:
            dpg.add_text(
                "No messages matching current filter.\nRun an AI step, ask a question below, or toggle Show filters above.",
                parent=self.feed,
                color=PALETTE["muted"],
                wrap=335,
            )

        dpg.configure_item(
            self.msg_count_text,
            default_value=f"{visible_count}/{len(msgs)} visible",
        )
        if msgs and has_new_activity:
            self._scroll_frames = 3
            self.tick()
