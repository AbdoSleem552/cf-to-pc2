"""Cross-platform OS desktop helpers (opening folders, files, and URLs)."""

from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path


def open_path_in_os(target: Path) -> None:
    """Open a local folder or file using the OS default handler (Win/macOS/Linux)."""
    resolved = target.resolve()
    if os.name == "nt":
        os.startfile(str(resolved))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(resolved)])
    else:
        subprocess.Popen(["xdg-open", str(resolved)])


def open_url_in_browser(url: str) -> None:
    """Open an HTTP(S) URL in the user's default web browser."""
    clean = url.strip()
    if clean:
        webbrowser.open(clean)


__all__ = ["open_path_in_os", "open_url_in_browser"]
