from __future__ import annotations

import contextlib
import ctypes
import os
import sys
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk

PALETTE = {
    "bg": "#171716",
    "sidebar": "#1f1f1d",
    "card": "#222220",
    "surface": "#2a2a27",
    "surface_alt": "#343430",
    "border": "#33332f",
    "accent": "#d97757",
    "accent_hover": "#c46243",
    "blue": "#4b8df8",
    "blue_hover": "#3b7ae0",
    "success": "#10b981",
    "success_bg": "#153226",
    "success_hover": "#059669",
    "warn": "#f59e0b",
    "error": "#f87171",
    "text": "#ecebe4",
    "muted": "#9b998f",
    "code_bg": "#141413",
    "user_bubble": "#2b2b27",
}

STATUS_COLORS = {
    "pending": PALETTE["muted"],
    "queued": PALETTE["muted"],
    "running": "#60a5fa",
    "done": "#34d399",
    "skipped": "#737169",
    "failed": PALETTE["error"],
}


def enable_windows_polish(root: tk.Misc) -> None:
    """Enable Windows DPI awareness and dark title bar styling when supported."""
    if sys.platform != "win32":
        return
    with contextlib.suppress(OSError, AttributeError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    with contextlib.suppress(OSError, AttributeError):
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4
        )


def open_local_path(path: Path, parent: tk.Misc) -> None:
    """Open a local folder in OS file explorer or show a helpful message."""
    if not path.exists():
        messagebox.showinfo("Folder Not Created Yet", str(path), parent=parent)
        return
    try:
        if sys.platform == "win32":
            os.startfile(str(path))
        else:
            messagebox.showinfo("Path", str(path), parent=parent)
    except OSError as exc:
        messagebox.showerror("Open Folder Error", str(exc), parent=parent)


def make_button(
    parent: tk.Misc,
    text: str,
    command: Callable[[], None],
    *,
    bg: str = PALETTE["surface"],
    hover_bg: str = PALETTE["surface_alt"],
    fg: str = PALETTE["text"],
    padx: int = 12,
    pady: int = 6,
    font: tuple[str, int, str] | tuple[str, int] = ("Segoe UI", 9, "bold"),
    outline: bool = True,
) -> tk.Button:
    """Create a flat, hover-highlighted button with calm spacing."""
    is_accent = bg not in {PALETTE["surface"], PALETTE["card"], PALETTE["sidebar"], PALETTE["bg"]}
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        relief="flat",
        bd=0,
        highlightthickness=1 if (outline and not is_accent) else 0,
        highlightbackground=PALETTE["border"],
        padx=padx,
        pady=pady,
        cursor="hand2",
        font=font,
    )
    btn.bind(
        "<Enter>",
        lambda _e: btn.configure(bg=hover_bg) if btn["state"] != "disabled" else None,
    )
    btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
    return btn


def make_readonly_text(
    parent: tk.Misc,
    *,
    font: tuple[str, int] = ("Consolas", 10),
    padx: int = 16,
    pady: int = 14,
) -> tuple[tk.Frame, tk.Text]:
    """Create a clean dark scrollable read-only text widget."""
    frame = tk.Frame(parent, bg=PALETTE["bg"])
    txt = tk.Text(
        frame,
        bg=PALETTE["bg"],
        fg=PALETTE["text"],
        insertbackground=PALETTE["text"],
        selectbackground=PALETTE["surface_alt"],
        selectforeground=PALETTE["text"],
        relief="flat",
        wrap="word",
        padx=padx,
        pady=pady,
        font=font,
        state="disabled",
        bd=0,
        highlightthickness=0,
    )
    scroll = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
    txt.configure(yscrollcommand=scroll.set)
    txt.pack(side="left", fill="both", expand=True)
    scroll.pack(side="right", fill="y")
    return frame, txt


def set_text(widget: tk.Text, content: str) -> None:
    """Replace the contents of a disabled `tk.Text` widget safely."""
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", content)
    widget.configure(state="disabled")


def setup_ttk_styles(root: tk.Tk) -> None:
    """Configure clean dark ttk styling for Treeview, Notebook, Combobox, Scrollbar."""
    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure(
        "Vertical.TScrollbar",
        background=PALETTE["surface"],
        troughcolor=PALETTE["bg"],
        borderwidth=0,
        arrowcolor=PALETTE["muted"],
    )
    style.map("Vertical.TScrollbar", background=[("active", PALETTE["surface_alt"])])

    style.configure(
        "Dark.Treeview",
        background=PALETTE["sidebar"],
        foreground=PALETTE["text"],
        fieldbackground=PALETTE["sidebar"],
        borderwidth=0,
        rowheight=32,
        font=("Segoe UI", 9),
    )
    style.map(
        "Dark.Treeview",
        background=[("selected", PALETTE["surface"])],
        foreground=[("selected", PALETTE["text"])],
    )
    style.configure(
        "Dark.Treeview.Heading",
        background=PALETTE["card"],
        foreground=PALETTE["muted"],
        relief="flat",
        borderwidth=0,
        font=("Segoe UI", 8, "bold"),
    )
    style.map(
        "Dark.Treeview.Heading",
        background=[("active", PALETTE["surface"])],
    )

    style.configure("Dark.TNotebook", background=PALETTE["bg"], borderwidth=0, tabmargins=0)
    style.configure(
        "Dark.TNotebook.Tab",
        background=PALETTE["sidebar"],
        foreground=PALETTE["muted"],
        padding=[14, 7],
        borderwidth=0,
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "Dark.TNotebook.Tab",
        background=[("selected", PALETTE["surface"]), ("active", PALETTE["card"])],
        foreground=[("selected", PALETTE["text"]), ("active", PALETTE["text"])],
    )

    style.configure(
        "Dark.TCombobox",
        fieldbackground=PALETTE["surface"],
        background=PALETTE["surface"],
        foreground=PALETTE["text"],
        arrowcolor=PALETTE["text"],
        borderwidth=1,
        padding=4,
    )
    style.map(
        "Dark.TCombobox",
        fieldbackground=[("readonly", PALETTE["surface"])],
        foreground=[("readonly", PALETTE["text"])],
    )

    style.configure(
        "Accent.Horizontal.TProgressbar",
        troughcolor=PALETTE["surface"],
        background=PALETTE["accent"],
        borderwidth=0,
        thickness=5,
    )
