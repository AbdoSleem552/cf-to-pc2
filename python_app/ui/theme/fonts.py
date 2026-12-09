"""System font discovery and Dear PyGui font registry loader."""

from __future__ import annotations

import shutil
from pathlib import Path

import dearpygui.dearpygui as dpg

from .display import _invoke_probe_cmd


def _resolve_font_path(candidates: list[Path], fc_pattern: str) -> Path | None:
    found = next((p for p in candidates if p.is_file()), None)
    if found is not None:
        return found
    if shutil.which("fc-match"):
        out = _invoke_probe_cmd(["fc-match", "-f", "%{file}\n", fc_pattern]).strip()
        if out:
            cand = Path(out.splitlines()[0].strip())
            if cand.is_file():
                return cand
    return None


def load_studio_fonts(
    base_scale: float = 1.0,
) -> tuple[
    int | str | None,
    int | str | None,
    int | str | None,
    int | str | None,
    int | str | None,
    dict[int, int | str],
    float,
]:
    sans_candidates = [
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"),
        Path("/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"),
        Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
        Path("/System/Library/Fonts/SFNS.ttf"),
    ]
    mono_candidates = [
        Path(r"C:\Windows\Fonts\CascadiaMono.ttf"),
        Path(r"C:\Windows\Fonts\consola.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"),
        Path("/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf"),
        Path("/usr/share/fonts/TTF/DejaVuSansMono.ttf"),
    ]
    sans_path = _resolve_font_path(sans_candidates, "sans")
    mono_path = _resolve_font_path(mono_candidates, "monospace")
    if sans_path is None and mono_path is None:
        return None, None, None, None, None, {}, 1.0

    sc = max(0.75, min(2.5, float(base_scale)))
    default_font: int | str | None = None
    heading_font: int | str | None = None
    title_font: int | str | None = None
    small_font: int | str | None = None
    mono_font: int | str | None = None
    graph_fonts: dict[int, int | str] = {}
    try:
        with dpg.font_registry():
            if sans_path is not None:
                default_font = dpg.add_font(str(sans_path), max(10, round(16 * sc)))
                dpg.bind_font(default_font)
                heading_font = dpg.add_font(str(sans_path), max(12, round(19 * sc)))
                title_font = dpg.add_font(str(sans_path), max(14, round(22 * sc)))
                small_font = dpg.add_font(str(sans_path), max(9, round(14 * sc)))
                for px in (10, 12, 14, 16, 18, 20, 22, 24, 28, 32, 36):
                    graph_fonts[px] = dpg.add_font(str(sans_path), px)
            if mono_path is not None:
                mono_font = dpg.add_font(str(mono_path), max(10, round(15 * sc)))
    except Exception:  # noqa: BLE001
        return None, None, None, None, None, {}, 1.0
    return (
        heading_font,
        mono_font,
        title_font,
        small_font,
        default_font,
        graph_fonts,
        sc,
    )


__all__ = ["_resolve_font_path", "load_studio_fonts"]
