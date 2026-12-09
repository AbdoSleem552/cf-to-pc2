"""Reusable Dear PyGui UI layout builders, status badges, empty states, and confirmation dialogs."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from typing import Literal

import dearpygui.dearpygui as dpg

from .theme import PALETTE, RGBA, STATUS_RGBA, ThemeHandles

CardKind = Literal["card", "subcard", "hero", "transparent"]

STATUS_GLYPHS: dict[str, str] = {
    "running": "►",
    "done": "●",
    "failed": "×",
    "warning": "!",
    "skipped": "–",
    "queued": "◌",
    "pending": "○",
}

STATUS_LABELS: dict[str, str] = {
    "running": "Running",
    "done": "Done",
    "failed": "Failed",
    "warning": "Warning",
    "skipped": "Skipped",
    "queued": "Queued",
    "pending": "Pending",
}


def format_status_badge(
    status: str,
    detail: str = "",
    *,
    max_len: int = 42,
) -> tuple[str, RGBA]:
    """Return `(formatted_badge_text, rgba_color)` for any pipeline/step status."""
    norm = (status or "pending").strip().lower()
    glyph = STATUS_GLYPHS.get(norm, "○")
    word = STATUS_LABELS.get(norm, norm.capitalize() or "Pending")
    col = STATUS_RGBA.get(norm, PALETTE["muted"])
    clean_detail = (detail or "").strip()
    if clean_detail and clean_detail.lower() not in {norm, word.lower(), "idle"}:
        full = f"{glyph} {word} · {clean_detail}"
    else:
        full = f"{glyph} {word}"
    if max_len > 6 and len(full) > max_len:
        full = full[: max_len - 1].rstrip() + "…"
    return full, col


def status_badge(
    status: str,
    detail: str = "",
    *,
    parent: int | str | None = None,
    max_len: int = 42,
) -> int | str:
    """Create a colored status badge text item."""
    text, col = format_status_badge(status, detail, max_len=max_len)
    kwargs: dict[str, object] = {"color": col}
    if parent is not None:
        kwargs["parent"] = parent
    return dpg.add_text(text, **kwargs)  # type: ignore[arg-type]


def heading_text(
    text: str,
    themes: ThemeHandles,
    *,
    color: RGBA | None = None,
    parent: int | str | None = None,
) -> int | str:
    """Create a heading-styled text widget bound to `themes.heading_font`."""
    kwargs: dict[str, object] = {"color": color or PALETTE["text"]}
    if parent is not None:
        kwargs["parent"] = parent
    item = dpg.add_text(text, **kwargs)  # type: ignore[arg-type]
    if themes.heading_font is not None:
        dpg.bind_item_font(item, themes.heading_font)
    return item


@contextlib.contextmanager
def card(
    themes: ThemeHandles,
    *,
    kind: CardKind = "card",
    parent: int | str | None = None,
    width: int = 0,
    height: int = 0,
    scrollable: bool = False,
    auto_resize_y: bool = False,
    show: bool = True,
) -> Iterator[int | str]:
    """Create a themed card `child_window` and yield its item ID."""
    theme_map: dict[CardKind, int | str] = {
        "card": themes.card_child,
        "subcard": themes.subcard_child,
        "hero": themes.hero_card,
        "transparent": themes.transparent_child,
    }
    border = kind != "transparent"
    kwargs: dict[str, object] = {
        "width": width,
        "height": height,
        "border": border,
        "show": show,
        "auto_resize_y": auto_resize_y,
    }
    if not scrollable:
        kwargs["no_scrollbar"] = True
        kwargs["no_scroll_with_mouse"] = True
    if parent is not None:
        kwargs["parent"] = parent

    with dpg.child_window(**kwargs) as win_id:  # type: ignore[arg-type]
        dpg.bind_item_theme(win_id, theme_map[kind])
        yield win_id


@contextlib.contextmanager
def toolbar_row(*, parent: int | str | None = None) -> Iterator[int | str]:
    """Two-column stretch-left / fixed-right borderless row for headers and action bars."""
    kwargs: dict[str, object] = {
        "header_row": False,
        "policy": dpg.mvTable_SizingStretchProp,
        "borders_innerH": False,
        "borders_outerH": False,
        "borders_innerV": False,
        "borders_outerV": False,
    }
    if parent is not None:
        kwargs["parent"] = parent
    with dpg.table(**kwargs):  # type: ignore[arg-type]
        dpg.add_table_column(init_width_or_weight=1.0)
        dpg.add_table_column(width_fixed=True)
        with dpg.table_row() as row_id:
            yield row_id


def empty_state(
    title: str,
    subtitle: str,
    themes: ThemeHandles,
    *,
    parent: int | str | None = None,
    show: bool = True,
    wrap: int = 560,
) -> int | str:
    """Create a calm empty-state guidance block inside tables/cards when empty."""
    kwargs: dict[str, object] = {"show": show}
    if parent is not None:
        kwargs["parent"] = parent
    with dpg.group(**kwargs) as grp:  # type: ignore[arg-type]
        dpg.add_spacer(height=10)
        heading_text(title, themes, color=PALETTE["text"])
        dpg.add_text(subtitle, color=PALETTE["muted"], wrap=wrap)
        dpg.add_spacer(height=6)
    return grp


def set_item_enabled(item_id: int | str | None, enabled: bool) -> None:
    """Enable or disable a Dear PyGui widget safely when present."""
    if item_id is not None and dpg.does_item_exist(item_id):
        dpg.configure_item(item_id, enabled=bool(enabled))


class ConfirmDialog:
    """Reusable confirmation modal dialog for destructive actions."""

    def __init__(self, themes: ThemeHandles) -> None:
        self.themes = themes
        self._on_confirm: Callable[[], None] | None = None
        self._zoom: float = 1.0

        with dpg.window(
            label="Confirm Action",
            show=False,
            modal=False,
            no_collapse=True,
            no_resize=True,
            width=440,
            height=188,
        ) as self.window:
            dpg.bind_item_theme(self.window, themes.popup_window)
            self.title_text = heading_text(
                "Confirm Action", themes, color=PALETTE["text"]
            )
            self.message_text = dpg.add_text(
                "", color=PALETTE["muted"], wrap=400
            )
            dpg.add_spacer(height=10)
            with toolbar_row():
                dpg.add_text("Press Esc or Cancel to abort.", color=PALETTE["subtle"])
                with dpg.group(horizontal=True):
                    self.cancel_btn = dpg.add_button(
                        label="Cancel",
                        callback=self.cancel,
                    )
                    dpg.bind_item_theme(self.cancel_btn, themes.secondary_btn)
                    self.confirm_btn = dpg.add_button(
                        label="Confirm",
                        callback=self.confirm,
                    )
                    dpg.bind_item_theme(self.confirm_btn, themes.danger_btn)

    @property
    def is_open(self) -> bool:
        return bool(
            dpg.does_item_exist(self.window)
            and dpg.get_item_configuration(self.window).get("show")
        )

    def apply_zoom(self, scale: float) -> None:
        self._zoom = scale
        w = max(360, round(440 * scale))
        dpg.configure_item(self.message_text, wrap=w - 36)

    def ask(
        self,
        *,
        title: str,
        message: str,
        on_confirm: Callable[[], None],
        confirm_label: str = "Delete",
        danger: bool = True,
    ) -> None:
        """Open the confirmation modal and invoke `on_confirm` only when confirmed."""
        self._on_confirm = on_confirm
        dpg.configure_item(self.window, label=title)
        dpg.configure_item(self.title_text, default_value=title)
        dpg.configure_item(self.message_text, default_value=message)
        dpg.configure_item(self.confirm_btn, label=confirm_label)
        dpg.bind_item_theme(
            self.confirm_btn,
            self.themes.danger_btn if danger else self.themes.primary_btn,
        )

        if dpg.is_viewport_ok():
            vw = max(640, int(dpg.get_viewport_client_width() or 1280))
            vh = max(480, int(dpg.get_viewport_client_height() or 820))
        else:
            vw, vh = 1280, 820
        w = min(vw - 40, max(380, round(440 * self._zoom)))
        h = min(vh - 40, max(172, round(192 * self._zoom)))
        dpg.configure_item(
            self.window,
            show=True,
            width=w,
            height=h,
            pos=[max(16, (vw - w) // 2), max(16, (vh - h) // 2)],
        )

    def confirm(self) -> None:
        cb = self._on_confirm
        self._on_confirm = None
        if dpg.does_item_exist(self.window):
            dpg.configure_item(self.window, show=False)
        if cb is not None:
            cb()

    def cancel(self) -> None:
        self._on_confirm = None
        if dpg.does_item_exist(self.window):
            dpg.configure_item(self.window, show=False)


def confirm_dialog(themes: ThemeHandles) -> ConfirmDialog:
    """Factory helper returning a `ConfirmDialog` bound to `themes`."""
    return ConfirmDialog(themes)


__all__ = [
    "STATUS_GLYPHS",
    "STATUS_LABELS",
    "CardKind",
    "ConfirmDialog",
    "card",
    "confirm_dialog",
    "empty_state",
    "format_status_badge",
    "heading_text",
    "set_item_enabled",
    "status_badge",
    "toolbar_row",
]
