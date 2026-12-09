"""Cross-platform monitor work-area and HiDPI display scale detection."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def _default_run_probe_cmd(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=1.2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def _invoke_probe_cmd(args: list[str]) -> str:
    theme_pkg = sys.modules.get("python_app.ui.theme")
    fn = getattr(theme_pkg, "_run_probe_cmd", None) if theme_pkg is not None else None
    if callable(fn):
        return str(fn(args))
    return _default_run_probe_cmd(args)


def detect_linux_work_area() -> tuple[int, int, int, int] | None:
    """Return `(px_w, px_h, mm_w, mm_h)` of the primary Linux monitor if queryable."""
    if not sys.platform.startswith("linux") or not shutil.which("xrandr"):
        return None
    out = _invoke_probe_cmd(["xrandr", "--current"])
    if not out:
        return None
    pattern = re.compile(
        r"\bconnected(?:\s+primary)?\s+(\d+)x(\d+)\+\d+\+\d+[^\n]*?\s(\d+)mm\s+x\s+(\d+)mm"
    )
    fallback: tuple[int, int, int, int] | None = None
    for line in out.splitlines():
        m = pattern.search(line)
        if not m:
            continue
        parsed = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))
        if " primary " in line:
            return parsed
        if fallback is None:
            fallback = parsed
    return fallback


def detect_display_scale() -> float:
    """Detect effective UI scale factor so Linux HiDPI matches Windows sizing cleanly."""
    override = os.environ.get("CF_STUDIO_UI_SCALE", "").strip()
    if override:
        with contextlib.suppress(ValueError):
            val = float(override)
            if 0.75 <= val <= 3.0:
                return round(val, 2)

    if not sys.platform.startswith("linux"):
        return 1.0

    # 1) Explicit GTK / Qt environment scale overrides
    gdk_raw = os.environ.get("GDK_SCALE", "").strip()
    if gdk_raw:
        with contextlib.suppress(ValueError):
            gdk = float(gdk_raw)
            dpi_raw = os.environ.get("GDK_DPI_SCALE", "").strip()
            gdk_dpi = float(dpi_raw) if dpi_raw else 1.0
            comb = gdk * gdk_dpi
            if abs(comb - 1.0) >= 0.08:
                return round(min(2.5, max(0.75, comb)), 2)

    for qt_var in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS"):
        qt_raw = os.environ.get(qt_var, "").strip()
        if qt_raw:
            m = re.search(r"(\d+(?:\.\d+)?)", qt_raw)
            if m:
                val = float(m.group(1))
                if val >= 1.1:
                    return round(min(2.5, val), 2)

    # 2) X11 Xft.dpi resource (set by GNOME, KDE, XFCE, and XWayland)
    if shutil.which("xrdb"):
        xrdb_out = _invoke_probe_cmd(["xrdb", "-query"])
        m_dpi = re.search(r"Xft\.dpi:\s*(\d+(?:\.\d+)?)", xrdb_out)
        if m_dpi:
            dpi_val = float(m_dpi.group(1))
            if dpi_val >= 106.0:
                return round(
                    min(2.5, max(1.0, round((dpi_val / 96.0) * 20.0) / 20.0)), 2
                )

    # 3) GNOME text-scaling-factor (pure Wayland or when Xft.dpi is absent/96)
    if shutil.which("gsettings"):
        gs = _invoke_probe_cmd(
            ["gsettings", "get", "org.gnome.desktop.interface", "text-scaling-factor"]
        ).strip()
        with contextlib.suppress(ValueError):
            factor = float(gs)
            if factor >= 1.08:
                return round(min(2.25, factor), 2)

    # 4) KDE Plasma KScreen ScaleFactor
    kde_cfg = Path.home() / ".config" / "kdeglobals"
    if kde_cfg.is_file():
        with contextlib.suppress(OSError):
            for line in kde_cfg.read_text(
                encoding="utf-8", errors="ignore"
            ).splitlines():
                if line.strip().startswith("ScaleFactor="):
                    with contextlib.suppress(ValueError):
                        val = float(line.split("=", 1)[1].strip())
                        if val >= 1.08:
                            return round(min(2.5, val), 2)

    # 5) Physical monitor DPI / high-resolution heuristic via xrandr
    mon = detect_linux_work_area()
    if mon is not None:
        px_w, px_h, mm_w, _mm_h = mon
        if mm_w >= 150 and px_w >= 1280:
            phys_dpi = px_w / (mm_w / 25.4)
            if phys_dpi >= 120.0:
                return round(
                    min(2.25, max(1.0, round((phys_dpi / 96.0) * 4.0) / 4.0)), 2
                )
        elif px_w >= 2400 and px_h >= 1350:
            return 1.5

    return 1.0


__all__ = [
    "_default_run_probe_cmd",
    "_invoke_probe_cmd",
    "detect_display_scale",
    "detect_linux_work_area",
]
