"""End-to-end headless Dear PyGui tests for the UX overhaul features."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import dearpygui.dearpygui as dpg

from python_app.cf import DetectedContest
from python_app.core import ApiKeyEntry
from python_app.ui import DearPyGuiStudioApp
from python_app.ui.theme import PALETTE
from python_app.ui.widgets import format_status_badge


def test_status_badge_formatting_and_workbench_rail_tooltips(
    studio_app: DearPyGuiStudioApp,
    sample_contest: DetectedContest,
) -> None:
    txt_run, col_run = format_status_badge("running", "Generate Tests (AI)")
    assert txt_run.startswith("► Running · Generate Tests")
    assert col_run == PALETTE["accent"]

    txt_done, col_done = format_status_badge("done", "Completed")
    assert txt_done == "● Done · Completed"
    assert col_done == PALETTE["success"]

    txt_fail, col_fail = format_status_badge("failed", "SyntaxError")
    assert txt_fail == "× Failed · SyntaxError"
    assert col_fail == PALETTE["error"]

    txt_idle, col_idle = format_status_badge("pending", "Idle")
    assert txt_idle == "○ Pending"
    assert col_idle == PALETTE["muted"]

    studio_app.ctrl.apply_detected_contest(sample_contest)
    studio_app.ctrl.open_problem_in_workbench("B")

    rail_btn = studio_app.workbench_view._rail_btns["B"]
    label = str(dpg.get_item_configuration(rail_btn)["label"])
    # No noisy [QUE] suffix; clean glyph + index + readable title prefix
    assert "[QUE]" not in label
    assert "B · Interactive Tree" in label
    assert "Selected: Detect Type (AI)" in str(
        dpg.get_value(studio_app.workbench_view.steps_header_txt)
    )


def test_import_onboarding_checklist_and_clickable_examples(
    studio_app: DearPyGuiStudioApp,
    dpg_fire: Callable[[int | str, object], None],
) -> None:
    iv = studio_app.import_view
    actual_port = studio_app.ctrl.runtime.server.actual_port

    # Onboarding checklist displays real bound port (not hardcoded 8765 when port=0)
    ext_line = str(dpg.get_value(iv.onboard_ext_txt))
    assert f":{actual_port}/ws" in ext_line
    assert "Offline" in ext_line

    # Active default model (Gemini Web) displays Ready
    model_line = str(dpg.get_value(iv.onboard_model_txt))
    assert "Gemini Web" in model_line
    assert "Ready" in model_line

    # Clicking an example source button fills the intake input field immediately
    ex_btn = iv._example_btns["Single Problem (1950A)"]
    dpg_fire(ex_btn, None)
    assert (
        str(dpg.get_value(iv.input_field))
        == "https://codeforces.com/contest/1950/problem/A"
    )

    # Change Model button jumps straight to Models
    dpg_fire(iv.change_model_btn, None)
    assert studio_app.ctrl.active_stage == "system"
    assert studio_app.ctrl.system_subtab == "models"


def test_busy_aware_button_gating_across_views(
    studio_app: DearPyGuiStudioApp,
    sample_contest: DetectedContest,
) -> None:
    iv = studio_app.import_view
    wb = studio_app.workbench_view
    ev = studio_app.export_view

    studio_app.ctrl.apply_detected_contest(sample_contest)
    studio_app.ctrl.open_problem_in_workbench("A")

    # While idle: Stop is disabled, Run / Detect / Dump / Build are enabled
    assert bool(dpg.get_item_configuration(wb.stop_btn)["enabled"]) is False
    assert bool(dpg.get_item_configuration(wb.run_btn)["enabled"]) is True
    assert bool(dpg.get_item_configuration(iv.detect_btn)["enabled"]) is True
    assert bool(dpg.get_item_configuration(iv.dump_btn)["enabled"]) is True
    assert bool(dpg.get_item_configuration(ev.build_btn)["enabled"]) is True

    # While busy: Stop becomes enabled, mutating / run actions become disabled
    studio_app.ctrl.set_busy(True, "Generating tests...", 0.45)
    assert bool(dpg.get_item_configuration(wb.stop_btn)["enabled"]) is True
    assert bool(dpg.get_item_configuration(wb.fs_stop)["enabled"]) is True
    assert bool(dpg.get_item_configuration(wb.run_btn)["enabled"]) is False
    assert bool(dpg.get_item_configuration(wb.clr_cache_btn)["enabled"]) is False
    assert bool(dpg.get_item_configuration(iv.detect_btn)["enabled"]) is False
    assert bool(dpg.get_item_configuration(iv.dump_btn)["enabled"]) is False
    assert bool(dpg.get_item_configuration(ev.build_btn)["enabled"]) is False
    assert bool(dpg.get_item_configuration(ev.add_full_btn)["enabled"]) is False

    # Returning to idle disables Stop and re-enables actions
    studio_app.ctrl.set_busy(False, "Ready", 0.0)
    assert bool(dpg.get_item_configuration(wb.stop_btn)["enabled"]) is False
    assert bool(dpg.get_item_configuration(wb.run_btn)["enabled"]) is True
    assert bool(dpg.get_item_configuration(iv.detect_btn)["enabled"]) is True


def test_confirmation_dialogs_guard_destructive_actions(
    studio_app: DearPyGuiStudioApp,
    sample_contest: DetectedContest,
    tmp_path: Path,
) -> None:
    sv = studio_app.system_view
    ev = studio_app.export_view
    wb = studio_app.workbench_view
    dlg = studio_app.confirm_dialog

    # 1) Model deletion requires confirmation
    target_model_id = "gemini-4-neon"
    assert any(m.id == target_model_id for m in studio_app.ctrl.config.models)
    sv.models_page._on_delete_model(0, None, target_model_id)
    assert dlg.is_open is True
    dlg.cancel()
    assert dlg.is_open is False
    assert any(m.id == target_model_id for m in studio_app.ctrl.config.models)

    sv.models_page._on_delete_model(0, None, target_model_id)
    assert dlg.is_open is True
    dlg.confirm()
    assert dlg.is_open is False
    assert all(m.id != target_model_id for m in studio_app.ctrl.config.models)

    # 2) API key deletion requires confirmation
    studio_app.ctrl.save_api_key_entry(
        ApiKeyEntry(id="temp-key", name="Temp", key="AIza-test-1234", provider="gemini")
    )
    sv.credentials_page._on_delete_api_key(0, None, "temp-key")
    assert dlg.is_open is True
    studio_app.trigger_shortcut("esc")  # Esc cancels open confirmation modal
    assert dlg.is_open is False
    assert any(k.id == "temp-key" for k in studio_app.ctrl.config.api_keys)

    sv.credentials_page._on_delete_api_key(0, None, "temp-key")
    dlg.confirm()
    assert all(k.id != "temp-key" for k in studio_app.ctrl.config.api_keys)

    # 3) Library problem removal requires confirmation (+ verifies Export empty states)
    studio_app.show_stage("export")
    assert bool(dpg.get_item_configuration(ev.db_empty_group)["show"]) is True
    assert bool(dpg.get_item_configuration(ev.sel_empty_group)["show"]) is True

    prob_dir = tmp_path / "seed_prob"
    (prob_dir / "inputs").mkdir(parents=True)
    (prob_dir / "inputs" / "01.in").write_text("1\n", encoding="utf-8")
    (prob_dir / "inputs" / "01.ans").write_text("1\n", encoding="utf-8")
    (prob_dir / "statement.md").write_text("# Seed\n", encoding="utf-8")
    entry = studio_app.ctrl.add_local_problem_dir_to_db(prob_dir)
    assert entry is not None
    assert bool(dpg.get_item_configuration(ev.db_empty_group)["show"]) is False
    assert bool(dpg.get_item_configuration(ev.sel_empty_group)["show"]) is False

    ev._on_remove_db_entry(0, None, entry.id)
    assert dlg.is_open is True
    dlg.cancel()
    assert len(studio_app.ctrl.problem_db.list_entries()) == 1

    ev._on_remove_db_entry(0, None, entry.id)
    dlg.confirm()
    assert len(studio_app.ctrl.problem_db.list_entries()) == 0
    assert bool(dpg.get_item_configuration(ev.db_empty_group)["show"]) is True

    # 4) Workbench Clear Step Cache prompts confirmation
    studio_app.ctrl.apply_detected_contest(sample_contest)
    studio_app.ctrl.open_problem_in_workbench("A")
    wb._on_clear_cache_clicked()
    assert dlg.is_open is True
    dlg.cancel()


def test_notifications_port_hint_colors_and_50_item_history(
    studio_app: DearPyGuiStudioApp,
) -> None:
    nb = studio_app.notifications
    port = studio_app.ctrl.runtime.server.actual_port

    # Default footer hint shows the actual server WebSocket port
    initial_hint = str(dpg.get_value(studio_app.toast_text))
    assert f":{port}/ws" in initial_hint

    def _rgb255(item_id: int | str) -> tuple[int, int, int]:
        raw = dpg.get_item_configuration(item_id)["color"]
        vals = [round(c * 255) if isinstance(c, float) and c <= 1.0 else int(c) for c in raw[:3]]
        return (vals[0], vals[1], vals[2])

    # Info notification uses blue (distinct from green success)
    studio_app.ctrl.notify("Fetching", "Loading contest list", level="info")
    assert "► [Fetching]" in str(dpg.get_value(studio_app.toast_text))
    assert _rgb255(studio_app.toast_text) == PALETTE["blue"][:3]

    studio_app.ctrl.notify("Saved", "Contest saved to library", level="success")
    assert "● [Saved]" in str(dpg.get_value(studio_app.toast_text))
    assert _rgb255(studio_app.toast_text) == PALETTE["success"][:3]

    # Push 60 notifications -> capped at 50 most recent
    for i in range(60):
        studio_app.ctrl.notify(f"Event {i}", f"Detail {i}", level="warn")
    assert len(studio_app.ctrl.notification_history) == 50
    assert studio_app.ctrl.notification_history[0].title == "Event 10"
    assert studio_app.ctrl.notification_history[-1].title == "Event 59"
    assert dpg.get_item_configuration(nb.history_btn)["label"] == "History (50)"

    nb.open_history()
    assert nb.is_history_open is True
    assert len(dpg.get_item_children(nb.history_feed, 1) or []) == 50

    nb._on_clear_history()
    assert len(studio_app.ctrl.notification_history) == 0
    assert dpg.get_item_configuration(nb.history_btn)["label"] == "History (0)"


def test_keyboard_shortcuts_navigate_stages_and_toggle_overlays(
    studio_app: DearPyGuiStudioApp,
) -> None:
    assert studio_app.ctrl.active_stage == "import"

    assert studio_app.trigger_shortcut("ctrl+2") is True
    assert studio_app.ctrl.active_stage == "workbench"

    assert studio_app.trigger_shortcut("ctrl+3") is True
    assert studio_app.ctrl.active_stage == "export"

    assert studio_app.trigger_shortcut("ctrl+m") is True
    assert studio_app.ctrl.active_stage == "system"
    assert studio_app.ctrl.system_subtab == "models"

    assert studio_app.trigger_shortcut("ctrl+,") is True
    assert studio_app.ctrl.active_stage == "system"
    assert studio_app.ctrl.system_subtab == "settings"

    assert studio_app.trigger_shortcut("ctrl+1") is True
    assert studio_app.ctrl.active_stage == "import"

    # F1 opens shortcuts overlay and Esc dismisses it
    assert studio_app.notifications.is_shortcuts_open is False
    assert studio_app.trigger_shortcut("f1") is True
    assert studio_app.notifications.is_shortcuts_open is True
    assert studio_app.trigger_shortcut("esc") is True
    assert studio_app.notifications.is_shortcuts_open is False
