"""Filesystem and frozen-bundle path constants and Python interpreter resolver."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

IS_FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_ROOT = (
    Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    if IS_FROZEN
    else Path(__file__).resolve().parents[2]
)
REPO_ROOT = (
    Path(sys.executable).resolve().parent
    if IS_FROZEN
    else Path(__file__).resolve().parents[2]
)
CONFIG_PATH = REPO_ROOT / "config.json"


def resolve_python_executable() -> str:
    """Return a runnable Python interpreter even when packaged as a frozen .exe."""
    if not getattr(sys, "frozen", False):
        return sys.executable
    return shutil.which("python") or shutil.which("python3") or sys.executable


__all__ = [
    "BUNDLE_ROOT",
    "CONFIG_PATH",
    "IS_FROZEN",
    "REPO_ROOT",
    "resolve_python_executable",
]
