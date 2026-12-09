"""Cross-platform OS desktop helpers (opening folders and files)."""

from __future__ import annotations

import os
import subprocess
import sys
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


__all__ = ["open_path_in_os"]
