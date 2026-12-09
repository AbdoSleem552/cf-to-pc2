"""Shared pytest fixtures and Dear PyGui callback helpers."""

from __future__ import annotations

import gc
from collections.abc import Callable, Iterator
from pathlib import Path

import dearpygui.dearpygui as dpg
import pytest

from python_app.cf import DetectedAttachment, DetectedContest, DetectedProblem
from python_app.ui import DearPyGuiStudioApp


def fire_dpg_item(item_id: int | str, app_data: object = None) -> None:
    """Invoke a Dear PyGui widget callback using `dpg.run_callbacks`."""
    cb = dpg.get_item_callback(item_id)
    ud = dpg.get_item_user_data(item_id)
    dpg.run_callbacks([[cb, item_id, app_data, ud]])


@pytest.fixture
def dpg_fire() -> Callable[[int | str, object], None]:
    return fire_dpg_item


@pytest.fixture
def studio_app(tmp_path: Path) -> Iterator[DearPyGuiStudioApp]:
    """Yield a clean headless `DearPyGuiStudioApp` bound to an isolated temp workspace."""
    cfg_path = tmp_path / "config.json"
    app = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        yield app
    finally:
        app.close()
        gc.collect()


@pytest.fixture
def sample_contest() -> DetectedContest:
    """Return a sample 2-problem `DetectedContest` for UI and pipeline tests."""
    return DetectedContest(
        contest_id=450,
        kind="contest",
        title="Codeforces Studio Round",
        url="https://codeforces.com/contest/450",
        base_path="/contest/450",
        problems=[
            DetectedProblem(
                index="A",
                name="Array Partitioning",
                url="https://codeforces.com/contest/450/problem/A",
                statement_text="# A. Array Partitioning\nPartition n elements.",
            ),
            DetectedProblem(
                index="B",
                name="Interactive Tree Discovery With Long Title",
                url="https://codeforces.com/contest/450/problem/B",
                statement_text="# B. Interactive Tree\nGuess hidden edges.",
            ),
        ],
        attachments=[
            DetectedAttachment(
                title="Statements.pdf",
                url="https://codeforces.com/contest/450/attachments/statements.pdf",
            )
        ],
    )
