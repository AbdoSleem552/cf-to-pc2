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
    "bg": "#0b0e14",
    "card": "#12161f",
    "surface": "#181d29",
    "surface_alt": "#222938",
    "border": "#262e3f",
    "accent": "#2563eb",
    "accent_hover": "#1d4ed8",
    "success": "#059669",
    "success_hover": "#047857",
    "warn": "#f59e0b",
    "error": "#ef4444",
    "text": "#f1f5f9",
    "muted": "#8896ab",
}

STATUS_COLORS = {
    "pending": PALETTE["muted"],
    "queued": PALETTE["muted"],
    "running": "#60a5fa",
    "done": "#10b981",
    "skipped": "#64748b",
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
    """Create a flat, hover-highlighted dark button."""
    is_accent = bg != PALETTE["surface"]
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


def make_readonly_text(parent: tk.Misc) -> tuple[tk.Frame, tk.Text]:
    """Create a scrollable read-only monospace text frame."""
    frame = tk.Frame(parent, bg=PALETTE["card"])
    txt = tk.Text(
        frame,
        bg=PALETTE["bg"],
        fg=PALETTE["text"],
        insertbackground=PALETTE["text"],
        relief="flat",
        wrap="word",
        padx=12,
        pady=12,
        font=("Consolas", 10),
        state="disabled",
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
    """Configure shared dark Slate-Zinc ttk styles for Treeview, Notebook, Combobox, and Progressbar."""
    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure(
        "Dark.Treeview",
        background=PALETTE["card"],
        foreground=PALETTE["text"],
        fieldbackground=PALETTE["card"],
        borderwidth=0,
        rowheight=34,
        font=("Segoe UI", 9),
    )
    style.map(
        "Dark.Treeview",
        background=[("selected", PALETTE["surface_alt"])],
        foreground=[("selected", PALETTE["text"])],
    )
    style.configure(
        "Dark.Treeview.Heading",
        background=PALETTE["surface"],
        foreground=PALETTE["muted"],
        relief="flat",
        borderwidth=0,
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "Dark.Treeview.Heading",
        background=[("active", PALETTE["surface_alt"])],
    )

    style.configure("Dark.TNotebook", background=PALETTE["bg"], borderwidth=0)
    style.configure(
        "Dark.TNotebook.Tab",
        background=PALETTE["surface"],
        foreground=PALETTE["muted"],
        padding=[14, 7],
        borderwidth=0,
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "Dark.TNotebook.Tab",
        background=[("selected", PALETTE["card"]), ("active", PALETTE["surface_alt"])],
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
        thickness=7,
    )
