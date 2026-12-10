from __future__ import annotations

import gc
import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import dearpygui.dearpygui as dpg
import pytest

from ai_bridge import (
    build_problem_chat_message,
    load_prompt,
)
from python_app.ai import chat_with_ai_about_problem
from python_app.cf import DetectedAttachment, DetectedContest, DetectedProblem
from python_app.core import (
    PIPELINE_NODE_CONFIG_FIELDS,
    AppConfig,
    load_config,
    save_config,
)
from python_app.pipeline import ProblemFlowState, StepRecord
from python_app.ui import AgentChatPanel, build_studio_themes


def test_problem_chat_prompt_and_selective_context(tmp_path: Path) -> None:
    prompt = load_prompt("problem_chat")
    assert "42" in prompt
    assert "43" in prompt

    prob_dir = tmp_path / "100" / "A"
    (prob_dir / "interactive").mkdir(parents=True, exist_ok=True)
    (prob_dir / "problem.json").write_text(
        json.dumps({"index": "A", "name": "Demo", "url": "https://codeforces.com/contest/100/problem/A"}),
        encoding="utf-8",
    )
    (prob_dir / "statement.md").write_text("# A. Demo\nSolve cleanly.\n", encoding="utf-8")
    (prob_dir / "generator.py").write_text("print('gen')\n", encoding="utf-8")
    (prob_dir / "interactive" / "validator.py").write_text("import sys\nsys.exit(42)\n", encoding="utf-8")

    msg_min = build_problem_chat_message(
        prob_dir,
        "Why did case 2 fail?",
        context_keys={"statement"},
        history=[("user", "Hi"), ("model", "Ready to help.")],
    )
    assert "## statement.md" in msg_min
    assert "interactive/validator.py" not in msg_min
    assert "Recent Conversation" in msg_min
    assert "Why did case 2 fail?" in msg_min

    msg_all = build_problem_chat_message(
        prob_dir,
        "Check validator",
        context_keys={"statement", "generator", "validator"},
    )
    assert "sys.exit(42)" in msg_all
    assert "print('gen')" in msg_all


@pytest.mark.asyncio
async def test_chat_with_ai_about_problem_streams_reply(tmp_path: Path) -> None:
    prob_dir = tmp_path / "100" / "A"
    prob_dir.mkdir(parents=True, exist_ok=True)
    (prob_dir / "statement.md").write_text("# A\n", encoding="utf-8")

    with patch(
        "python_app.ai.generation.run_prompt_with_agent",
        new=AsyncMock(return_value="Consider $N = 1$ edge case.\n```python\nprint(1)\n```"),
    ) as mock_run:
        res = await chat_with_ai_about_problem(
            prob_dir,
            "What edge cases exist?",
            context_keys={"statement"},
        )

    assert "edge case" in res["reply"]
    assert mock_run.await_count == 1
    assert mock_run.await_args is not None
    assert mock_run.await_args.args[0] == "problem_chat"


def test_agent_chat_panel_collapsible_traces_and_markdown(tmp_path: Path) -> None:
    dpg.create_context()
    sent: list[tuple[str, set[str]]] = []
    try:
        themes = build_studio_themes(load_fonts=False)
        with dpg.window() as win:
            panel = AgentChatPanel(
                win,
                themes,
                on_send=lambda txt, ctx: sent.append((txt, ctx)),
            )

        flow = ProblemFlowState(index="A", steps=[StepRecord("detect_type", "Type", "done")])
        flow.append_chat("user", "Agent Chat", "Explain test 02")
        flow.append_chat("thought", "Agent Chat", "Checking overflow constraints quietly")
        flow.append_chat("tool", "Agent Chat", "Running validator script")
        flow.append_chat("model", "Agent Chat", "## Result\nUse `long long`.\n```cpp\nlong long x = 1;\n```")

        panel.render_flow(flow, force=True)
        feed_children = dpg.get_item_children(panel.feed, 1) or []
        compact_texts = [
            str(dpg.get_value(ch))
            for card in feed_children
            for ch in (dpg.get_item_children(card, 1) or [])
        ]
        compact_joined = "\n".join(compact_texts)
        assert "Explain test 02" in compact_joined
        assert "long long x = 1;" in compact_joined
        # Collapsible traces (thought/prompt) stay hidden until "Show traces" is toggled.
        assert "Checking overflow constraints quietly" not in compact_joined

        dpg.set_value(panel.show_prompts_chk, True)
        panel.force_refresh()
        expanded_children = dpg.get_item_children(panel.feed, 1) or []
        expanded_texts = [
            str(dpg.get_value(ch))
            for card in expanded_children
            for ch in (dpg.get_item_children(card, 1) or [])
        ]
        assert "Checking overflow constraints quietly" in "\n".join(expanded_texts)

        dpg.set_value(panel.input_box, "Check bounds")
        panel._handle_send()
        assert sent == [("Check bounds", {"statement", "samples", "solutions", "scripts"})]
    finally:
        dpg.destroy_context()
        gc.collect()
    _ = tmp_path


def test_fullscreen_docked_workspace_and_sidebar_toggles(tmp_path: Path) -> None:
    from python_app.ui import DearPyGuiStudioApp

    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        prob = DetectedProblem(
            index="A",
            name="Studio Demo",
            url="https://codeforces.com/contest/300/problem/A",
            statement_text="# A. Studio Demo\nHello!",
        )
        contest = DetectedContest(
            contest_id=300,
            kind="contest",
            title="Round 300",
            url="https://codeforces.com/contest/300",
            base_path="/contest/300",
            problems=[prob],
        )
        app.ctrl.apply_detected_contest(contest)
        app.ctrl.open_problem_in_workbench("A")

        assert app.ctrl.active_stage == "workbench"
        assert app.ctrl.active_problem_index == "A"
        assert "Studio Demo" in str(dpg.get_value(app.workbench_view.stmt_input))

        # Toggle collapsible right AI Chat rail cleanly.
        assert app.workbench_view._chat_visible is True
        app.workbench_view._toggle_chat()
        assert app.workbench_view._chat_visible is False
        assert bool(dpg.get_item_configuration(app.workbench_view.chat_container)["show"]) is False
        app.workbench_view._toggle_chat()
        assert app.workbench_view._chat_visible is True
        assert bool(dpg.get_item_configuration(app.workbench_view.chat_container)["show"]) is True
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()

def test_all_nodes_default_on_and_persist_when_changed(tmp_path: Path) -> None:
    from python_app.ui import DearPyGuiStudioApp

    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"gemini_api_key": "keep-secret", "custom_tag": 42}),
        encoding="utf-8",
    )

    loaded = load_config(cfg_path)
    for field_name in PIPELINE_NODE_CONFIG_FIELDS:
        assert getattr(loaded, field_name) is True

    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        for field_name in PIPELINE_NODE_CONFIG_FIELDS:
            assert bool(dpg.get_value(app.system_view._node_chks[field_name])) is True

        prob = DetectedProblem(
            index="A",
            name="Persistence Demo",
            url="https://codeforces.com/contest/301/problem/A",
            statement_text="# A\nTest",
        )
        contest = DetectedContest(
            contest_id=301,
            kind="contest",
            title="Round 301",
            url="https://codeforces.com/contest/301",
            base_path="/contest/301",
            problems=[prob],
        )
        app.ctrl.apply_detected_contest(contest)
        app.ctrl.open_problem_in_workbench("A")
        assert "check_tle" in app.workbench_view.graph.node_map()

        app.ctrl.set_node_toggle("enable_check_tle", False)
        app.refresh_all(force=True)
        assert app.ctrl.config.enable_check_tle is False
        assert bool(dpg.get_value(app.system_view._node_chks["enable_check_tle"])) is False
        assert "check_tle" not in app.workbench_view.graph.node_map()

        raw_saved = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert raw_saved["gemini_api_key"] == "keep-secret"
        assert raw_saved["custom_tag"] == 42
        assert raw_saved["enable_check_tle"] is False
        assert raw_saved["enable_check_wa"] is True
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()
    reopened: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        assert reopened.ctrl.config.enable_check_tle is False
        assert reopened.ctrl.config.enable_check_wa is True
        assert reopened.ctrl.config.enable_interactive_pipeline is True
        assert bool(dpg.get_value(reopened.system_view._node_chks["enable_check_tle"])) is False
    finally:
        if reopened is not None:
            reopened.close()
            reopened = None
        gc.collect()


def test_single_window_pages_and_modern_settings_switches(tmp_path: Path) -> None:
    from python_app.ui import DearPyGuiStudioApp

    cfg_path = tmp_path / "config.json"
    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        p1 = DetectedProblem(
            index="A",
            name="First",
            url="https://codeforces.com/contest/400/problem/A",
            statement_text="# A\nOne",
        )
        p2 = DetectedProblem(
            index="B",
            name="Second",
            url="https://codeforces.com/contest/400/problem/B",
            statement_text="# B\nTwo",
        )
        contest = DetectedContest(
            contest_id=400,
            kind="contest",
            title="Round 400",
            url="https://codeforces.com/contest/400",
            base_path="/contest/400",
            problems=[p1, p2],
            attachments=[
                DetectedAttachment(title="Editorial.pdf", url="https://codeforces.com/ed.pdf")
            ],
        )
        app.ctrl.apply_detected_contest(contest)

        # Single-window 4-stage flow starts on Import stage
        assert app.ctrl.active_stage == "import"
        assert "Attachments: 1" in str(dpg.get_value(app.import_view.contest_meta_text))

        # Jump cleanly through Workbench -> Problem B -> Export -> System
        app.ctrl.open_problem_in_workbench("B")
        assert app.ctrl.active_stage == "workbench"
        assert app.ctrl.active_problem_index == "B"
        assert "Two" in str(dpg.get_value(app.workbench_view.stmt_input))

        app.show_stage("export")
        assert app.ctrl.active_stage == "export"
        assert bool(dpg.get_item_configuration(app.stage_containers["export"])["show"]) is True

        app.show_stage("system")
        assert app.ctrl.active_stage == "system"
        app.ctrl.set_node_toggle("enable_check_re", False)
        assert bool(dpg.get_value(app.system_view._node_chks["enable_check_re"])) is False

        saved = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved["enable_check_re"] is False
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()

def test_dpg_callbacks_route_tabs_models_and_nodes_via_run_callbacks(
    tmp_path: Path,
) -> None:
    import dearpygui.dearpygui as dpg

    from python_app.ui import DearPyGuiStudioApp

    def _fire(item_id: int | str, app_data: object = None) -> None:
        cb = dpg.get_item_callback(item_id)
        ud = dpg.get_item_user_data(item_id)
        dpg.run_callbacks([[cb, item_id, app_data, ud]])

    cfg_path = tmp_path / "config.json"
    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        contest = DetectedContest(
            contest_id=401,
            kind="contest",
            title="Callback Round",
            url="https://codeforces.com/contest/401",
            base_path="/contest/401",
            problems=[
                DetectedProblem(
                    index="A",
                    name="Alpha",
                    url="https://codeforces.com/contest/401/problem/A",
                    statement_text="Statement A",
                ),
                DetectedProblem(
                    index="B",
                    name="Beta",
                    url="https://codeforces.com/contest/401/problem/B",
                    statement_text="Statement B",
                ),
            ],
        )
        app.ctrl.apply_detected_contest(contest)

        # Top header tabs dispatch via DPG's run_callbacks (3-arg with user_data)
        _fire(app.header.nav_buttons["workbench"])
        assert app.ctrl.active_stage == "workbench"
        _fire(app.workbench_view._rail_btns["B"])
        assert app.ctrl.active_problem_index == "B"
        _fire(app.workbench_view._subtab_btns["statement"])
        assert app.workbench_view.active_subtab == "statement"
        assert bool(dpg.get_item_configuration(app.workbench_view._subtab_panels["statement"])["show"]) is True

        _fire(app.header.nav_buttons["export"])
        assert app.ctrl.active_stage == "export"

        _fire(app.header.nav_buttons["models"])
        assert app.ctrl.active_stage == "system"
        assert app.ctrl.system_subtab == "models"
        assert app.system_view.active_subtab == "models"

        _fire(app.header.nav_buttons["settings"])
        assert app.ctrl.active_stage == "system"
        assert app.ctrl.system_subtab == "settings"
        assert app.system_view.active_subtab == "settings"

        # Pipeline node checkbox dispatches via run_callbacks(sender, app_data, user_data)
        _fire(app.system_view._node_chks["enable_check_tle"], False)
        assert app.ctrl.config.enable_check_tle is False

        # System subtab switcher & filter pill work via run_callbacks
        _fire(app.system_view._subtab_btns["models"])
        assert app.system_view.active_subtab == "models"
        _fire(app.system_view._filter_btns["antigravity"])
        assert app.system_view._protocol_filter == "antigravity"
        assert app.system_view._model_rows

        # Clicking Use on a filtered antigravity model row activates it cleanly
        first_row = app.system_view._model_rows[0]
        row_children = dpg.get_item_children(first_row, 1) or []
        use_btn = row_children[0]
        _fire(use_btn)
        assert app.ctrl.active_profile().backend == "antigravity"
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()

def test_agent_chat_send_shows_user_sent_and_details_toggles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    import dearpygui.dearpygui as dpg

    from python_app.ui import DearPyGuiStudioApp

    def _feed_text(panel: AgentChatPanel) -> str:
        return "\n".join(
            str(dpg.get_value(ch))
            for card in (dpg.get_item_children(panel.feed, 1) or [])
            for ch in (dpg.get_item_children(card, 1) or [])
            if dpg.get_value(ch) is not None
        )

    async def _fake_chat(
        _prob_dir: Path,
        question: str,
        *,
        on_chat_event: object = None,
        **_kwargs: object,
    ) -> dict[str, object]:
        assert callable(on_chat_event)
        on_chat_event(
            "prompt",
            "[prompts/problem_chat.md]\nSummary question"
            "\n<!--DETAILS-->\n"
            f"=== System Instructions ===\nBe thorough.\n\n=== Full Message Sent to AI ===\nFULL::{question}",
            False,
        )
        on_chat_event("model", "Here is the explanation.", True)
        return {"reply": "Here is the explanation.", "char_count": 24}

    monkeypatch.setattr("python_app.studio.controller.chat_with_ai_about_problem", _fake_chat)

    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        app.ctrl.apply_detected_contest(
            DetectedContest(
                contest_id=402,
                kind="contest",
                title="Chat Visibility Round",
                url="https://codeforces.com/contest/402",
                base_path="/contest/402",
                problems=[
                    DetectedProblem(
                        index="A",
                        name="Gamma",
                        url="https://codeforces.com/contest/402/problem/A",
                        statement_text="Solve Gamma",
                    )
                ],
            )
        )
        app.ctrl.open_problem_in_workbench("A")
        panel = app.workbench_view.chat_panel

        # Card flips between Chat face and Settings face inside the same sidebar panel
        assert panel.options_open is False
        assert bool(dpg.get_item_configuration(panel.chat_face)["show"]) is True
        assert bool(dpg.get_item_configuration(panel.settings_face)["show"]) is False
        assert str(dpg.get_value(panel.header_title)) == "Agent Trace & Chat"
        assert not hasattr(panel, "options_win")
        dpg.run_callbacks([[dpg.get_item_callback(panel.options_btn), panel.options_btn, None, None]])
        assert panel.options_open is True
        assert bool(dpg.get_item_configuration(panel.chat_face)["show"]) is False
        assert bool(dpg.get_item_configuration(panel.settings_face)["show"]) is True
        assert str(dpg.get_value(panel.header_title)) == "Chat Settings"
        dpg.run_callbacks([[dpg.get_item_callback(panel.options_btn), panel.options_btn, None, None]])
        assert panel.options_open is False
        assert bool(dpg.get_item_configuration(panel.chat_face)["show"]) is True
        assert bool(dpg.get_item_configuration(panel.settings_face)["show"]) is False
        assert str(dpg.get_value(panel.header_title)) == "Agent Trace & Chat"

        dpg.set_value(panel.input_box, "Why did WA2 pass?")
        panel._handle_send()
        assert str(dpg.get_value(panel.input_box)) == ""

        deadline = time.monotonic() + 5.0
        while app.ctrl.busy and time.monotonic() < deadline:
            app.pump()
            time.sleep(0.01)
        app.pump()

        # Both user message ("My msgs") and "Sent to AI" prompt summary + AI reply are visible
        rendered = _feed_text(panel)
        assert "Why did WA2 pass?" in rendered
        assert "Summary question" in rendered
        assert "Here is the explanation." in rendered
        # Full details remain collapsed until "Details" or per-card Show Details is enabled
        assert "=== System Instructions ===" not in rendered

        # Toggling Details reveals full untruncated system instructions & full message
        dpg.set_value(panel.show_prompts_chk, True)
        panel.force_refresh()
        expanded = _feed_text(panel)
        assert "=== System Instructions ===" in expanded
        assert "FULL::Why did WA2 pass?" in expanded

        # Unchecking "My msgs" and "Sent to AI" (with Details off) filters those bubbles cleanly
        dpg.set_value(panel.show_prompts_chk, False)
        dpg.set_value(panel.show_user_chk, False)
        dpg.set_value(panel.show_sent_chk, False)
        panel.force_refresh()
        only_ai = _feed_text(panel)
        assert "Why did WA2 pass?" not in only_ai
        assert "Summary question" not in only_ai
        assert "Here is the explanation." in only_ai
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()

def test_pipeline_graph_fullscreen_focus_links_and_viewport_bounds(
    tmp_path: Path,
) -> None:
    import dearpygui.dearpygui as dpg

    from python_app.ui import DearPyGuiStudioApp

    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        vx, vy, vw, vh = app._compute_viewport_bounds()
        assert vx >= 0 and vy >= 0
        assert vw >= 800 and vh >= 560

        app.ctrl.apply_detected_contest(
            DetectedContest(
                contest_id=403,
                kind="contest",
                title="Graph Mode Round",
                url="https://codeforces.com/contest/403",
                base_path="/contest/403",
                problems=[
                    DetectedProblem(
                        index="A",
                        name="Delta",
                        url="https://codeforces.com/contest/403/problem/A",
                        statement_text="Solve Delta",
                    )
                ],
            )
        )
        app.ctrl.open_problem_in_workbench("A")
        wb = app.workbench_view
        graph = wb.graph

        # Real flow edges render Bezier links (uses source/target keys)
        assert len(graph._link_ids) > 0
        # Default "Active Branch Only" shows standard nodes while hiding unused lanes
        assert dpg.is_item_shown(graph.node_map()["generate_tests"]) is True
        assert dpg.is_item_shown(graph.node_map()["interactive_setup"]) is False

        # Toggling to All 5 Branches reveals all lanes cleanly
        graph._toggle_active_only()
        assert graph._active_only is False
        assert dpg.is_item_shown(graph.node_map()["interactive_setup"]) is True

        # Selected Step card is removed cleanly; graph toolbar lives right-aligned on subtab row
        assert not hasattr(wb, "step_card")
        subtab_children = dpg.get_item_children(wb.subtab_controls_slot, 1) or []
        assert graph.controls_group in subtab_children

        # Switching to Statement hides graph controls slot; switching back restores it
        wb.select_subtab("statement")
        assert bool(dpg.get_item_configuration(wb.subtab_controls_slot)["show"]) is False
        wb.select_subtab("pipeline")
        assert bool(dpg.get_item_configuration(wb.subtab_controls_slot)["show"]) is True

        # Full-screen graph hides rails/ledger/chat and moves graph controls to fullscreen bar
        wb.toggle_graph_fullscreen()
        assert wb.is_graph_fullscreen is True
        assert bool(dpg.get_item_configuration(wb.left_rail)["show"]) is False
        assert bool(dpg.get_item_configuration(wb.chat_container)["show"]) is False
        assert bool(dpg.get_item_configuration(wb.fs_bar)["show"]) is True
        assert dpg.get_item_configuration(graph.canvas_viewport)["height"] == -1
        fs_children = dpg.get_item_children(wb.fs_controls_slot, 1) or []
        assert graph.controls_group in fs_children

        # Escape restores 3-pane workbench and returns graph controls onto subtab row
        app._on_escape_key()
        assert wb.is_graph_fullscreen is False
        assert bool(dpg.get_item_configuration(wb.left_rail)["show"]) is True
        assert bool(dpg.get_item_configuration(wb.fs_bar)["show"]) is False
        assert dpg.get_item_configuration(graph.canvas_viewport)["height"] == 415
        assert graph.controls_group in (
            dpg.get_item_children(wb.subtab_controls_slot, 1) or []
        )

        # Dock Agent Chat left <-> right and collapse/expand bottom Steps drawer
        assert wb._chat_side == "right"
        wb.toggle_chat_side()
        assert wb._chat_side == "left"
        children_order = dpg.get_item_children(wb.workspace_row, 1) or []
        assert children_order.index(wb.chat_container) < children_order.index(wb.center_pane)
        wb.toggle_chat_side()
        assert wb._chat_side == "right"

        assert wb._steps_expanded is True
        wb.toggle_steps_drawer()
        assert wb._steps_expanded is False
        assert bool(dpg.get_item_configuration(wb.steps_table)["show"]) is False
        wb.toggle_steps_drawer()
        assert wb._steps_expanded is True
        assert bool(dpg.get_item_configuration(wb.steps_table)["show"]) is True

        # Panning moves canvas grid + nodes together while preserving individual entity coords,
        # hit-testing separates entity drags from empty-grid grab pans with zero box selection
        assert graph._any_node_hovered_or_active() is False
        graph._poll_mouse_pan()
        assert graph._panning_active is False
        assert graph._lmb_mode == "none"

        orig_pos = graph.get_node_pos("detect_type")
        orig_scroll = graph.scroll_offset
        graph.set_node_pos("detect_type", orig_pos[0] + 55.0, orig_pos[1] + 20.0)
        assert graph.get_node_pos("detect_type") == pytest.approx(
            (orig_pos[0] + 55.0, orig_pos[1] + 20.0)
        )
        graph._pan_by(40.0, 25.0)
        assert graph.scroll_offset == pytest.approx((orig_scroll[0] + 40.0, orig_scroll[1] + 25.0))
        # Canvas screen position shifts by pan delta when both grid and nodes pan together
        assert graph.get_node_pos("detect_type") == pytest.approx(
            (orig_pos[0] + 95.0, orig_pos[1] + 45.0)
        )

        def _fire_btn(btn_id: int | str) -> None:
            dpg.run_callbacks(
                [[dpg.get_item_callback(btn_id), btn_id, None, dpg.get_item_user_data(btn_id)]]
            )

        _fire_btn(graph.reset_btn)
        assert graph.scroll_offset == pytest.approx(orig_scroll)
        assert graph.get_node_pos("detect_type") == pytest.approx(orig_pos)

        # Clicking graph fullscreen icon button switches in and out of full-screen cleanly
        _fire_btn(graph.fullscreen_btn)
        assert wb.is_graph_fullscreen is True
        _fire_btn(graph.fullscreen_btn)
        assert wb.is_graph_fullscreen is False

        # Vector graph zoom in / out / reset scales nodes & positions cleanly without integer drift
        assert graph.graph_zoom == pytest.approx(1.0)
        moved_before_zoom = (orig_pos[0] + 60.0, orig_pos[1] + 30.0)
        graph.set_node_pos("detect_type", moved_before_zoom[0], moved_before_zoom[1])
        _fire_btn(graph.zoom_out_btn)
        assert graph.graph_zoom == pytest.approx(0.85)
        assert dpg.get_item_configuration(graph.zoom_pct_btn)["label"] == "85%"
        scaled_pos = graph.get_node_pos("detect_type")
        assert scaled_pos != moved_before_zoom
        _fire_btn(graph.zoom_in_btn)
        assert graph.graph_zoom == pytest.approx(1.0)
        assert graph.get_node_pos("detect_type") == pytest.approx(moved_before_zoom)
        graph.set_graph_zoom(0.2)
        assert graph.graph_zoom == pytest.approx(0.50)
        graph.set_graph_zoom(3.0)
        assert graph.graph_zoom == pytest.approx(1.50)
        _fire_btn(graph.zoom_pct_btn)
        assert graph.graph_zoom == pytest.approx(1.0)
        # Hit testing locates individual node under pointer cleanly and misses empty grid
        fs_sx, fs_sy = graph.get_node_pos("fetch_statement")
        rx, ry, _rw, _rh = graph._canvas_bounds()
        assert graph._node_at_mouse(rx + fs_sx + 10.0, ry + fs_sy + 10.0) == "fetch_statement"
        assert graph._node_at_mouse(rx + 2.0, ry + 2.0) is None

        # Right-click / step context menu dispatches Run Step & Start Pipeline From Here cleanly
        single_calls: list[tuple[str, str]] = []
        graph_calls: list[tuple[str, str | None]] = []
        app.ctrl.run_single_step = lambda idx, key: single_calls.append((idx, key)) or True  # type: ignore[method-assign]
        app.ctrl.run_problem_graph = lambda idx, force_from_key=None: graph_calls.append((idx, force_from_key)) or True  # type: ignore[method-assign]
        graph.open_step_context_menu("detect_type", pos=(120.0, 140.0))
        assert bool(dpg.get_item_configuration(graph.step_menu)["show"]) is True
        assert "detect_type" in str(dpg.get_value(graph.menu_title_txt))
        _fire_btn(graph.menu_run_btn)
        assert single_calls == [("A", "detect_type")]
        assert bool(dpg.get_item_configuration(graph.step_menu)["show"]) is False
        graph.open_step_context_menu("generate_tests", pos=(160.0, 180.0))
        _fire_btn(graph.menu_start_from_btn)
        assert graph_calls == [("A", "generate_tests")]
        assert bool(dpg.get_item_configuration(graph.step_menu)["show"]) is False
        _fire_btn(graph.reset_btn)

        # Overall app zoom in / out / reset controls scale layout & persist to config.json
        assert app.zoom_scale == pytest.approx(1.0)
        assert app.header.zoom_in_btn is not None
        assert app.header.zoom_out_btn is not None
        assert app.header.zoom_pct_btn is not None
        _fire_btn(app.header.zoom_in_btn)
        assert app.zoom_scale == pytest.approx(1.1)
        assert dpg.get_item_configuration(app.header.zoom_pct_btn)["label"] == "110%"
        _fire_btn(app.header.zoom_out_btn)
        _fire_btn(app.header.zoom_out_btn)
        assert app.zoom_scale == pytest.approx(0.9)
        assert dpg.get_item_configuration(app.header.zoom_pct_btn)["label"] == "90%"
        _fire_btn(app.header.zoom_pct_btn)
        assert app.zoom_scale == pytest.approx(1.0)
        app.set_zoom(2.0)
        assert app.zoom_scale == pytest.approx(1.5)
        app.set_zoom(0.2)
        assert app.zoom_scale == pytest.approx(0.75)
        app.set_zoom(1.2)
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()
    reopened_zoom = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        assert reopened_zoom.zoom_scale == pytest.approx(1.2)
    finally:
        reopened_zoom.close()
        gc.collect()


def test_problem_graph_2d_logical_layout_stages_and_branches(
    tmp_path: Path, sample_contest: DetectedContest
) -> None:
    import json

    from python_app.core import save_config
    from python_app.pipeline import ProblemFlowState, StepRecord, build_pipeline_edges
    from python_app.pipeline.models import PipelineStep
    from python_app.ui import DearPyGuiStudioApp

    def _assert_no_card_overlaps(graph) -> None:
        z = graph._effective_zoom
        cw = graph._CARD_W * z
        ch = graph._CARD_H * z
        rects = [
            (k, *graph.get_node_pos(k))
            for k in graph._rendered_keys
            if k in graph._visible_keys
        ]
        for i, (ka, xa, ya) in enumerate(rects):
            for kb, xb, yb in rects[i + 1 :]:
                overlap_x = (xa < xb + cw - 2.0) and (xa + cw - 2.0 > xb)
                overlap_y = (ya < yb + ch - 2.0) and (ya + ch - 2.0 > yb)
                assert not (overlap_x and overlap_y), (
                    f"Cards {ka!r} ({xa:.1f},{ya:.1f}) and {kb!r} ({xb:.1f},{yb:.1f}) overlap!"
                )

    cfg_path = tmp_path / "config.json"
    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        app.ctrl.apply_detected_contest(sample_contest)

        # 1) Standard problem ("A") uses 2-stage 2D layout (never one flat row)
        app.ctrl.open_problem_in_workbench("A")
        app.pump()
        g = app.workbench_view.graph
        _assert_no_card_overlaps(g)

        p_fetch = g.get_node_pos("fetch_statement")
        p_files = g.get_node_pos("save_files")
        p_samp = g.get_node_pos("save_samples")
        p_img = g.get_node_pos("download_images")
        p_pdf = g.get_node_pos("pdf_extract")
        p_det = g.get_node_pos("detect_type")
        p_sols = g.get_node_pos("dump_solutions")
        p_gen = g.get_node_pos("generate_tests")
        p_ac = g.get_node_pos("run_ac_pc2")
        p_ver = g.get_node_pos("verify_outputs")
        p_wa = g.get_node_pos("check_wa")
        p_tle = g.get_node_pos("check_tle")
        p_re = g.get_node_pos("check_re")
        p_fin = g.get_node_pos("finish")

        assert p_fetch[0] < p_files[0] < p_pdf[0] < p_det[0] < p_gen[0]
        assert p_files[0] == pytest.approx(p_samp[0])
        assert p_samp[0] == pytest.approx(p_img[0])
        assert p_files[1] < p_samp[1] < p_img[1]
        assert p_pdf[1] == pytest.approx(p_files[1])
        assert p_sols[0] == pytest.approx(p_gen[0])
        assert p_sols[1] < p_gen[1]

        # Stage 2 verification sits below Stage 1 with parallel WA/TLE/RE checks
        assert p_ac[1] > p_gen[1]
        assert p_ac[0] < p_ver[0] < p_wa[0] < p_fin[0]
        assert p_wa[0] == pytest.approx(p_tle[0])
        assert p_tle[0] == pytest.approx(p_re[0])
        assert p_wa[1] < p_tle[1] < p_re[1]

        # Logical edges fan from fetch_statement -> prep & verify -> checks (no linear prep/check chain)
        assert ("fetch_statement", "save_files", "next") in g._visible_edges
        assert ("fetch_statement", "save_samples", "next") in g._visible_edges
        assert ("fetch_statement", "download_images", "next") in g._visible_edges
        assert ("save_files", "save_samples", "next") not in g._visible_edges
        assert ("check_wa", "check_tle", "next") not in g._visible_edges
        assert ("check_wa", "generate_tests", "cycle") in g._visible_edges

        # 2) Interactive problem ("B") lays out scripted Stage 2 test_ac / test_wrong cleanly below Stage 1
        prob_b_dir = tmp_path / str(sample_contest.contest_id) / "B"
        prob_b_dir.mkdir(parents=True, exist_ok=True)
        (prob_b_dir / "problem_type.json").write_text(
            json.dumps({"problem_type": "interactive"}), encoding="utf-8"
        )
        app.ctrl.open_problem_in_workbench("B")
        app.pump()
        _assert_no_card_overlaps(g)
        p_iset = g.get_node_pos("interactive_setup")
        p_iac = g.get_node_pos("interactive_test_ac")
        p_iwr = g.get_node_pos("interactive_test_wrong")
        p_ifin = g.get_node_pos("finish")
        assert p_iac[1] > p_iset[1]
        assert p_iac[0] == pytest.approx(p_iwr[0])
        assert p_iac[1] < p_iwr[1]
        assert p_ifin[0] > p_iac[0]
        assert ("interactive_test_ac", "interactive_setup", "cycle") in g._visible_edges

        # 3) Disabling pdf_extract compacts Stage 1 cleanly with zero gap column
        app.ctrl.config.enable_pdf_extract = False
        save_config(app.ctrl.config, cfg_path)
        app.ctrl.apply_detected_contest(sample_contest)
        app.ctrl.open_problem_in_workbench("A")
        app.pump()
        _assert_no_card_overlaps(g)
        assert "pdf_extract" not in g.node_map()
        assert g.get_node_pos("detect_type")[0] - g.get_node_pos("save_files")[0] == pytest.approx(
            g._PITCH_X * g._effective_zoom
        )

        # Stage 1 <-> Stage 2 swimlane containers maintain a clear minimum >= 24px logical gap
        def _lane_world_box(keys: list[str] | set[str]) -> tuple[float, float, float, float]:
            pts = [g._logical_pos[k] for k in keys if k in g._visible_keys]
            assert pts
            return (
                min(p[0] for p in pts) - g._LANE_PAD_X,
                min(p[1] for p in pts) - g._LANE_PAD_TOP,
                max(p[0] for p in pts) + g._CARD_W + g._LANE_PAD_X,
                max(p[1] for p in pts) + g._CARD_H + g._LANE_PAD_BOT,
            )

        s1_box = _lane_world_box(g._stage1_keys)
        s2_box = _lane_world_box(g._stage2_keys)
        assert s2_box[1] - s1_box[3] >= 24.0
        assert s2_box[1] - s1_box[3] == pytest.approx(g._CONTAINER_MIN_GAP)

        # In All 5 Branches (even zoomed out via Fit), containers maintain clear non-overlapping spacing
        g._toggle_active_only()
        g.fit_to_view()
        app.pump()
        _assert_no_card_overlaps(g)
        trunk_box = _lane_world_box(
            [
                "fetch_statement",
                "save_files",
                "save_samples",
                "download_images",
                "pdf_extract",
                "detect_type",
                "dump_solutions",
            ]
        )
        std_box = _lane_world_box(
            ["generate_tests", "run_ac_pc2", "verify_outputs", "check_wa", "check_tle", "check_re"]
        )
        chk_box = _lane_world_box(["checker_setup", "checker_test_ac", "checker_test_wrong"])
        int_box = _lane_world_box(["interactive_setup", "interactive_test_ac", "interactive_test_wrong"])
        assert chk_box[0] - trunk_box[2] == pytest.approx(g._CONTAINER_MIN_GAP_X)
        assert chk_box[1] - std_box[3] == pytest.approx(g._CONTAINER_MIN_GAP)
        assert int_box[1] - chk_box[3] == pytest.approx(g._CONTAINER_MIN_GAP)
        assert (chk_box[1] - std_box[3]) * g._effective_zoom >= 10.0
        assert (chk_box[0] - trunk_box[2]) * g._effective_zoom >= 12.0
        g._toggle_active_only()
        app.pump()

        # Overview containers (Standings, Problems, Export) maintain clear non-overlapping spacing
        app.ctrl.open_gym_overview()
        app.pump()
        _assert_no_card_overlaps(g)
        st_box = _lane_world_box(["dump_standings", "virtual_json"])
        pr_box = _lane_world_box(["completed_problems"])
        ex_box = _lane_world_box(["build_contest"])
        assert pr_box[1] - st_box[3] == pytest.approx(g._CONTAINER_MIN_GAP)
        assert ex_box[0] - st_box[2] == pytest.approx(g._CONTAINER_MIN_GAP_X)

        # 4) Minimal <= 5 node subset stays a single crisp row
        mini_steps = [
            PipelineStep("fetch_statement", "Fetch", lambda _c: _c),  # type: ignore[arg-type,return-value]
            PipelineStep("save_files", "Save Files", lambda _c: _c),  # type: ignore[arg-type,return-value]
            PipelineStep("detect_type", "Detect Type", lambda _c: _c),  # type: ignore[arg-type,return-value]
            PipelineStep("finish", "Finish", lambda _c: _c),  # type: ignore[arg-type,return-value]
        ]
        mini_flow = ProblemFlowState(
            index="C",
            steps=[StepRecord(key=s.key, label=s.label) for s in mini_steps],
            edges=[e.to_dict() for e in build_pipeline_edges(mini_steps)],
        )
        g.render_flow(mini_flow)
        app.pump()
        _assert_no_card_overlaps(g)
        assert g._stage_gutter_y is None
        assert g.get_node_pos("fetch_statement")[1] == pytest.approx(
            g.get_node_pos("finish")[1]
        )
    finally:
        if app is not None:
            app.close()
        gc.collect()


def test_import_clean_flow_settings_workspace_and_active_model_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dearpygui.dearpygui as dpg

    from python_app.ui import DearPyGuiStudioApp

    def _fire(item_id: int | str, app_data: object = None) -> None:
        dpg.run_callbacks(
            [[dpg.get_item_callback(item_id), item_id, app_data, dpg.get_item_user_data(item_id)]]
        )

    cfg_path = tmp_path / "config.json"
    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        iv = app.import_view
        sv = app.system_view

        # Import page should stay minimal: no Active Tab, kind dropdown, workdir, or dump checkboxes
        for removed_attr in (
            "tab_btn",
            "kind_combo",
            "output_dir_field",
            "opt_html",
            "opt_md",
            "opt_cache",
            "summary_card",
        ):
            assert not hasattr(iv, removed_attr)

        # Before contest load: empty state shown, no cluttered action bar or table
        assert bool(dpg.get_item_configuration(iv.empty_state_group)["show"]) is True
        assert bool(dpg.get_item_configuration(iv.actions_bar)["show"]) is False
        assert bool(dpg.get_item_configuration(iv.contest_hdr_group)["show"]) is False
        assert bool(dpg.get_item_configuration(iv.problems_table)["show"]) is False

        # Auto-detection trigger from Import search input sends kind="Auto"
        detected_calls: list[tuple[str, str]] = []
        monkeypatch.setattr(
            app.ctrl,
            "detect_contest",
            lambda raw, kind="Auto": detected_calls.append((raw, kind)),
        )
        dpg.set_value(iv.input_field, "https://codeforces.com/group/abc123/contest/720395")
        _fire(iv.detect_btn)
        assert detected_calls == [
            ("https://codeforces.com/group/abc123/contest/720395", "Auto")
        ]

        # After loading contest problems: header & contextual actions appear
        contest = DetectedContest(
            contest_id=720395,
            kind="group",
            title="Group Practice",
            url="https://codeforces.com/group/abc123/contest/720395",
            base_path="/group/abc123/contest/720395",
            problems=[
                DetectedProblem(
                    index="A",
                    name="Alpha",
                    url="https://codeforces.com/group/abc123/contest/720395/problem/A",
                    statement_text="Alpha statement",
                ),
                DetectedProblem(
                    index="B",
                    name="Beta",
                    url="https://codeforces.com/group/abc123/contest/720395/problem/B",
                    statement_text="Beta statement",
                ),
            ],
        )
        app.ctrl.apply_detected_contest(contest)
        assert bool(dpg.get_item_configuration(iv.empty_state_group)["show"]) is False
        assert bool(dpg.get_item_configuration(iv.contest_hdr_group)["show"]) is True
        assert bool(dpg.get_item_configuration(iv.actions_bar)["show"]) is True
        assert dpg.get_item_configuration(iv.dump_btn)["label"] == "Dump & Run (2)"

        # Clearing selection hides the contextual action strip cleanly
        _fire(iv.sel_none_btn)
        assert len(app.ctrl.selected_indices) == 0
        assert bool(dpg.get_item_configuration(iv.actions_bar)["show"]) is False
        assert bool(dpg.get_value(iv.select_all_chk)) is False

        # Selecting one problem reveals options scoped to that selection
        app.ctrl.toggle_problem_selected("B", True)
        assert bool(dpg.get_item_configuration(iv.actions_bar)["show"]) is True
        assert dpg.get_item_configuration(iv.dump_btn)["label"] == "Dump & Run (1)"

        # Toggling Select All checkbox selects all then deselects all cleanly
        _fire(iv.select_all_chk, True)
        assert app.ctrl.selected_indices == {"A", "B"}
        assert bool(dpg.get_value(iv.select_all_chk)) is True

        # Workspace dir lives in Settings while Bridge card & dump checkboxes are removed
        _fire(app.header.nav_buttons["settings"])
        assert app.ctrl.active_stage == "system"
        assert app.system_view.active_subtab == "settings"
        for removed_sv_attr in (
            "opt_html",
            "opt_md",
            "opt_samples",
            "opt_attach",
            "opt_img",
            "opt_cache",
            "cfg_host",
            "cfg_port",
            "bridge_endpoint_txt",
            "c_br",
            "c_ai",
        ):
            assert not hasattr(sv, removed_sv_attr)

        custom_ws = tmp_path / "custom_dumps"
        dpg.set_value(sv.cfg_output_dir, str(custom_ws))
        sv.save_settings_from_inputs()
        assert app.ctrl.output_dir.resolve() == custom_ws.resolve()

        saved_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert Path(saved_cfg["output_dir"]).resolve() == custom_ws.resolve()
        assert saved_cfg["bridge_host"] == "127.0.0.1"
        assert saved_cfg["bridge_port"] == 8765
        assert saved_cfg["save_html"] is True
        assert saved_cfg["download_images"] is True

        # Active Model card in both AI Models and Settings shows structured fields
        app.ctrl.select_model_profile("gemini-4-live")
        sv.refresh(force=True)
        hero_name = str(dpg.get_value(sv.hero_name_txt))
        assert "(" not in hero_name or hero_name.count("(") == 0 or "gemini-4-live" not in hero_name
        assert str(dpg.get_value(sv.hero_model_id_txt)) == "gemini-4-live"
        assert "genai_live" in str(dpg.get_value(sv.hero_proto_txt))
        assert "KEY" in str(dpg.get_value(sv.hero_status_txt))
        assert str(dpg.get_value(sv.settings_active_name_txt)) == hero_name
        assert "KEY" in str(dpg.get_value(sv.settings_active_status_txt))
        assert "gemini-4-live" in str(dpg.get_value(sv.settings_active_model_txt))
        assert "Live" in str(dpg.get_value(sv.settings_active_proto_txt))

        # Antigravity CLI profiles require no API key and render READY + CLI route
        app.ctrl.select_model_profile("agy-gemini-4-hydrogen-medium")
        sv.refresh(force=True)
        assert str(dpg.get_value(sv.hero_status_txt)) == "READY"
        assert "agy" in str(dpg.get_value(sv.hero_hint_txt)).lower()
        assert str(dpg.get_value(sv.settings_active_status_txt)) == "READY"

        # Codex CLI profiles require no API key and render READY + Codex CLI route
        app.ctrl.select_model_profile("codex-gpt-5.6-luna")
        sv.refresh(force=True)
        assert str(dpg.get_value(sv.hero_status_txt)) == "READY"
        assert "codex" in str(dpg.get_value(sv.hero_hint_txt)).lower()
        assert "codex_cli" in str(dpg.get_value(sv.hero_proto_txt))
        assert str(dpg.get_value(sv.settings_active_status_txt)) == "READY"

        # Qoder CLI profiles require no API key and render READY + qodercli route
        app.ctrl.select_model_profile("qoder-qwen4-max")
        sv.refresh(force=True)
        assert str(dpg.get_value(sv.hero_status_txt)) == "READY"
        assert "qodercli" in str(dpg.get_value(sv.hero_hint_txt)).lower()
        assert "qoder_cli" in str(dpg.get_value(sv.hero_proto_txt))
        assert str(dpg.get_value(sv.settings_active_status_txt)) == "READY"

        # OpenCode CLI profiles require no API key and render READY + opencode route
        app.ctrl.select_model_profile("opencode-deepseek-v4.1-flash-free")
        sv.refresh(force=True)
        assert str(dpg.get_value(sv.hero_status_txt)) == "READY"
        assert "opencode" in str(dpg.get_value(sv.hero_hint_txt)).lower()
        assert "opencode_cli" in str(dpg.get_value(sv.hero_proto_txt))
        assert str(dpg.get_value(sv.settings_active_status_txt)) == "READY"
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()

def test_model_test_chat_sends_custom_message_and_renders_reply(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from python_app.ui import DearPyGuiStudioApp

    cfg_path = tmp_path / "config.json"
    save_config(AppConfig(gemini_api_key=""), cfg_path)
    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    sent_prompts: list[str | None] = []

    async def _fake_test_profile(
        profile: Any,
        *,
        api_key: str | None = None,
        config_path: Path | None = None,
        timeout_s: float = 35.0,
        prompt: str | None = None,
    ) -> dict[str, Any]:
        del api_key, config_path, timeout_s
        sent_prompts.append(prompt)
        if prompt and "fail" in prompt.lower():
            raise RuntimeError("Simulated backend timeout")
        return {
            "ok": True,
            "backend": profile.backend,
            "is_live": False,
            "model_id": profile.model_id,
            "prompt": prompt or "",
            "reply": (
                f"Reply from {profile.model_id}: "
                + ("Line1\nLine2 with full non-truncated detail.")
            ),
            "elapsed_ms": 42,
        }

    monkeypatch.setattr("python_app.studio.controller.test_model_profile", _fake_test_profile)
    try:
        app.show_stage("system")
        sv = app.system_view
        active = app.ctrl.active_profile()

        # Clicking Test opens the Model Test Chat window
        sv._on_test_model(0, None, active.id)
        assert bool(dpg.get_item_configuration(sv.test_chat_win)["show"]) is True
        assert str(dpg.get_value(sv.test_chat_id_txt)) == active.model_id

        # Typing a message and clicking Send appends user + full model reply bubbles
        dpg.set_value(sv.test_chat_input, "Explain DP in one line")
        sv.send_test_chat_message()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            app.pump()
            if len(sv._test_chat_messages) >= 2:
                break
            time.sleep(0.02)

        assert sent_prompts == ["Explain DP in one line"]
        assert len(sv._test_chat_messages) == 2
        assert sv._test_chat_messages[0]["role"] == "user"
        assert sv._test_chat_messages[0]["text"] == "Explain DP in one line"
        assert sv._test_chat_messages[1]["role"] == "model"
        assert "Line2 with full non-truncated detail." in sv._test_chat_messages[1]["text"]
        assert "42 ms" in sv._test_chat_messages[1]["meta"]
        assert "OK" in str(dpg.get_value(sv.test_chat_status_txt))
        assert len(dpg.get_item_children(sv.test_chat_feed, 1) or []) == 2

        # Sending a failing prompt renders an error bubble without closing the chat
        sv.send_test_chat_message("Please fail now")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            app.pump()
            if len(sv._test_chat_messages) >= 4:
                break
            time.sleep(0.02)

        assert sv._test_chat_messages[2]["role"] == "user"
        assert sv._test_chat_messages[3]["role"] == "error"
        assert "Simulated backend timeout" in sv._test_chat_messages[3]["text"]
        assert "Failed" in str(dpg.get_value(sv.test_chat_status_txt))
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()


def test_linux_dpi_detection_font_fallback_and_icon_scaling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    from python_app.ui import DearPyGuiStudioApp
    from python_app.ui import theme as ui_theme

    # Verify explicit UI scale override and Linux Xft.dpi / GDK_SCALE / xrandr probes
    monkeypatch.setenv("CF_STUDIO_UI_SCALE", "1.5")
    assert ui_theme.detect_display_scale() == 1.5
    monkeypatch.delenv("CF_STUDIO_UI_SCALE", raising=False)

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("GDK_SCALE", raising=False)
    monkeypatch.delenv("GDK_DPI_SCALE", raising=False)
    monkeypatch.delenv("QT_SCALE_FACTOR", raising=False)
    monkeypatch.delenv("QT_SCREEN_SCALE_FACTORS", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        ui_theme,
        "_run_probe_cmd",
        lambda args: "Xft.dpi:\t144\n" if args[0] == "xrdb" else "",
    )
    assert ui_theme.detect_display_scale() == 1.5

    # Physical DPI fallback via xrandr (e.g. 2560x1600 14" panel at 96 Xft.dpi)
    monkeypatch.setattr(
        ui_theme,
        "_run_probe_cmd",
        lambda args: (
            "eDP-1 connected primary 2560x1600+0+0 normal 302mm x 189mm\n"
            if args[0] == "xrandr"
            else ""
        ),
    )
    assert ui_theme.detect_display_scale() >= 2.0

    # Verify fc-match fallback when hardcoded TTF paths are absent
    fake_ttf = tmp_path / "CustomSans.ttf"
    fake_ttf.write_text("", encoding="utf-8")
    monkeypatch.setattr(ui_theme, "_run_probe_cmd", lambda _args: str(fake_ttf))
    assert ui_theme._resolve_font_path([tmp_path / "missing.ttf"], "sans") == fake_ttf

    # Verify icon textures are high-res SDF (54x54) and all icon buttons scale cleanly on zoom
    app = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "cfg.json",
        headless=True,
    )
    try:
        for icon_tag in app.themes.icons.values():
            cfg = dpg.get_item_configuration(icon_tag)
            assert int(cfg["width"]) == ui_theme._ICON_TEX_PX
            assert int(cfg["height"]) == ui_theme._ICON_TEX_PX

        assert app.header.fs_btn is not None
        w_before = int(dpg.get_item_configuration(app.header.fs_btn)["width"])
        gw_before = int(dpg.get_item_configuration(app.workbench_view.graph.zoom_in_btn)["width"])
        app.set_zoom(1.4, persist=False)
        w_after = int(dpg.get_item_configuration(app.header.fs_btn)["width"])
        gw_after = int(dpg.get_item_configuration(app.workbench_view.graph.zoom_in_btn)["width"])
        cw_after = int(dpg.get_item_configuration(app.workbench_view.dock_chat_btn)["width"])
        opt_after = int(dpg.get_item_configuration(app.workbench_view.chat_panel.options_btn)["width"])

        assert w_after > w_before
        assert gw_after > gw_before
        assert cw_after > w_before - 2
        assert opt_after > w_before - 2
        assert abs(app.workbench_view.graph._ui_scale - 1.4) < 0.01
    finally:
        app.close()
        gc.collect()


def test_separated_credentials_tab_multi_keys_and_model_form_visibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dearpygui.dearpygui as dpg

    from python_app.core import load_config
    from python_app.ui import DearPyGuiStudioApp

    def _fire(item_id: int | str, app_data: object = None) -> None:
        cb = dpg.get_item_callback(item_id)
        ud = dpg.get_item_user_data(item_id)
        dpg.run_callbacks([[cb, item_id, app_data, ud]])

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    cfg_path = tmp_path / "config.json"
    app = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        sv = app.system_view

        # Separated Credentials & Retries subtab switches cleanly
        _fire(sv._subtab_btns["credentials"])
        assert app.ctrl.system_subtab == "credentials"
        assert sv.active_subtab == "credentials"
        assert bool(dpg.get_item_configuration(sv._subtab_panels["credentials"])["show"]) is True
        assert bool(dpg.get_item_configuration(sv._subtab_panels["settings"])["show"]) is False

        # Antigravity SDK protocol requires an API key (KEY NEEDED when vault is empty)
        app.ctrl.select_model_profile("gemini-4-hydrogen")
        sv.refresh(force=True)
        assert str(dpg.get_value(sv.hero_status_txt)) == "KEY NEEDED"
        assert str(dpg.get_value(sv.settings_active_status_txt)) == "KEY NEEDED"

        # Add 2 API keys via the Credentials vault form -> Antigravity becomes READY using #1
        dpg.set_value(sv.key_form_id, "key-primary")
        dpg.set_value(sv.key_form_name, "Primary")
        dpg.set_value(sv.key_form_provider, "gemini")
        dpg.set_value(sv.key_form_secret, "AIza-first-key-1111")
        sv._on_save_api_key()

        dpg.set_value(sv.key_form_id, "key-backup")
        dpg.set_value(sv.key_form_name, "Backup")
        dpg.set_value(sv.key_form_provider, "gemini")
        dpg.set_value(sv.key_form_secret, "AIza-second-key-2222")
        sv._on_save_api_key()

        assert [k.id for k in app.ctrl.config.api_keys] == ["key-primary", "key-backup"]
        assert len(sv._key_rows) == 2
        assert str(dpg.get_value(sv.hero_status_txt)) == "READY"
        assert "Primary" in str(dpg.get_value(sv.hero_hint_txt))

        # Promote backup key to #1 First Key and verify active route switches automatically
        sv._on_promote_api_key(0, None, "key-backup")
        assert [k.id for k in app.ctrl.config.api_keys] == ["key-backup", "key-primary"]
        assert "Backup" in str(dpg.get_value(sv.hero_hint_txt))

        # Retry policy saves cleanly from Credentials tab
        dpg.set_value(sv.cfg_api_retries, 7)
        dpg.set_value(sv.cfg_busy_attempts, 5)
        dpg.set_value(sv.cfg_busy_delay, 2.5)
        sv._save_retry_policy_from_inputs()
        reloaded = load_config(cfg_path)
        assert reloaded.ai_max_api_retries == 7
        assert reloaded.ai_busy_retry_attempts == 5
        assert reloaded.ai_busy_retry_initial_delay_s == 2.5

        # Switch back to AI Models studio: zero-key models hide API key controls cleanly
        _fire(sv._subtab_btns["models"])
        for free_id in (
            "gemini-web",
            "agy-gemini-4-hydrogen-medium",
            "codex-gpt-5.6-luna",
            "qoder-qwen4-max",
            "opencode-deepseek-v4.1-flash-free",
        ):
            sv.edit_model(free_id)
            assert bool(dpg.get_item_configuration(sv.form_api_section)["show"]) is False
            assert bool(dpg.get_item_configuration(sv.form_endpoint_section)["show"]) is False

        # Key-required model shows Vault combo; assigning key-primary persists to disk
        sv.edit_model("gemini-4-hydrogen")
        assert bool(dpg.get_item_configuration(sv.form_api_section)["show"]) is True
        primary_label = next(
            lbl for lbl, kid in sv._key_combo_map.items() if kid == "key-primary"
        )
        dpg.set_value(sv.form_api_key_combo, primary_label)
        saved = sv.save_form_model(activate=True)
        assert saved is not None
        assert saved.api_key_id == "key-primary"
        reloaded_after = load_config(cfg_path)
        reloaded_h = next(
            m for m in reloaded_after.models if m.id == "gemini-4-hydrogen"
        )
        assert reloaded_h.api_key_id == "key-primary"
    finally:
        app.close()
        gc.collect()


def test_workbench_global_gym_overview_dump_standings_and_drill_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dearpygui.dearpygui as dpg

    from python_app.ui import DearPyGuiStudioApp

    def _fire(item_id: int | str, app_data: object = None) -> None:
        cb = dpg.get_item_callback(item_id)
        ud = dpg.get_item_user_data(item_id)
        dpg.run_callbacks([[cb, item_id, app_data, ud]])

    app = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        wb = app.workbench_view
        contest = DetectedContest(
            contest_id=104857,
            kind="gym",
            title="ACPC Regional Gym",
            url="https://codeforces.com/gym/104857",
            base_path="/gym/104857",
            problems=[
                DetectedProblem(
                    index="A",
                    name="Alpha",
                    url="https://codeforces.com/gym/104857/problem/A",
                    statement_text="Alpha body",
                ),
                DetectedProblem(
                    index="B",
                    name="Beta",
                    url="https://codeforces.com/gym/104857/problem/B",
                    statement_text="Beta body",
                ),
            ],
        )
        app.ctrl.apply_detected_contest(contest)
        app.ctrl.open_gym_overview()

        assert app.ctrl.active_stage == "workbench"
        assert app.ctrl.workbench_scope == "overview"
        assert wb.overview_btn is not None
        assert "Gym Overview" in str(dpg.get_item_configuration(wb.overview_btn)["label"])

        # Contest-only Overview Graph shows only contest nodes:
        # gym_source -> dump_standings -> virtual_json + completed_problems -> build_contest -> gym_ready
        nodes = wb.graph.node_map()
        assert set(nodes) == {
            "gym_source",
            "dump_standings",
            "virtual_json",
            "completed_problems",
            "build_contest",
            "gym_ready",
        }

        # Verify logical left-to-right columns & non-overlapping vertical separation
        assert wb.graph.get_node_pos("gym_source")[0] < wb.graph.get_node_pos("dump_standings")[0]
        assert wb.graph.get_node_pos("dump_standings")[0] < wb.graph.get_node_pos("virtual_json")[0]
        assert wb.graph.get_node_pos("virtual_json")[0] < wb.graph.get_node_pos("build_contest")[0]
        assert wb.graph.get_node_pos("build_contest")[0] < wb.graph.get_node_pos("gym_ready")[0]
        assert (
            abs(
                wb.graph.get_node_pos("dump_standings")[0]
                - wb.graph.get_node_pos("completed_problems")[0]
            )
            < 1.0
        )
        assert (
            wb.graph.get_node_pos("dump_standings")[1]
            < wb.graph.get_node_pos("completed_problems")[1]
        )

        ov_initial = wb.graph._flow
        assert ov_initial is not None
        step_by_k = {s.key: s for s in ov_initial.steps}
        assert step_by_k["completed_problems"].label == "Completed Problems (0/2)"
        assert step_by_k["completed_problems"].detail == "0/2 completed"
        assert step_by_k["build_contest"].label == "Build Contest"
        assert step_by_k["gym_ready"].label == "Completed"
        assert dpg.get_value(wb.progress_bar) == pytest.approx(0.0)

        # Step 1: Dump Standings -> Step 2: Virtual JSON (with wrong+AC submission timestamps & progress bar)
        async def _fake_dump_standings(*_args: object, **kwargs: object) -> dict[str, Any]:
            on_prog = kwargs.get("on_progress")
            if callable(on_prog):
                on_prog(0.5, "Fetching standings snapshot...")
            return {
                "contest_id": 104857,
                "kind": "gym",
                "source": "api",
                "team_count": 3,
                "problem_indices": ["A", "B"],
                "teams": [
                    {
                        "team": "Cairo Hawks",
                        "solves": {"A": {"accepted": True, "time": 10, "wrong": 1}},
                    }
                ],
            }

        async def _fake_dump_standings_details(*_args: object, **kwargs: object) -> dict[str, Any]:
            on_prog = kwargs.get("on_progress")
            on_tp = kwargs.get("on_team_progress")
            if callable(on_tp):
                on_tp(1, 3, "Cairo Hawks")
                on_tp(3, 3, "Gamma")
            if callable(on_prog):
                on_prog(0.45, "Virtual JSON: 1/3 teams (Cairo Hawks)")
                on_prog(1.0, "Virtual JSON: 3/3 teams")
            return {
                "contest_id": 104857,
                "kind": "gym",
                "source": "data/standings",
                "team_count": 3,
                "total_participants": 3,
                "subs_team_count": 1,
                "subs_count": 2,
                "wrong_subs_count": 1,
                "problem_indices": ["A", "B"],
                "teams": [
                    {
                        "team": "Cairo Hawks",
                        "subs": [
                            {"problem": "A", "time": 4, "verdict": "WA"},
                            {"problem": "A", "time": 10, "verdict": "AC"},
                        ],
                    }
                ],
            }

        app.ctrl.extension_connected = True
        monkeypatch.setattr(
            type(app.ctrl.runtime.server),
            "is_connected",
            property(lambda _self: True),
        )
        monkeypatch.setattr(app.ctrl.runtime.dumper, "dump_standings", _fake_dump_standings)
        monkeypatch.setattr(
            app.ctrl.runtime.dumper,
            "dump_standings_details",
            _fake_dump_standings_details,
        )

        wb._run_step("dump_standings")
        deadline = time.monotonic() + 5.0
        while app.ctrl.busy and time.monotonic() < deadline:
            app.pump()
            time.sleep(0.01)
        app.pump()

        assert app.ctrl.standings_step.status == "done"
        assert app.ctrl.virtual_json_step.status == "pending"
        assert dpg.get_value(wb.progress_bar) == pytest.approx(0.20)

        wb._run_step("virtual_json")
        deadline = time.monotonic() + 5.0
        while app.ctrl.busy and time.monotonic() < deadline:
            app.pump()
            time.sleep(0.01)
        app.pump()

        assert app.ctrl.virtual_json_step.status == "done"
        assert "1/3 teams" in app.ctrl.virtual_json_step.detail
        assert "1 wrong" in app.ctrl.virtual_json_step.detail
        assert "Cairo Hawks" in str(dpg.get_value(wb.samples_input))
        assert "A:WA@4m" in str(dpg.get_value(wb.samples_input))
        assert dpg.get_value(wb.progress_bar) == pytest.approx(0.40)

        # Completed Problems tracks x/total and Workbench progress bar advances cleanly
        cdir = app.ctrl.runtime.dumper.contest_output_dir(contest, app.ctrl.output_dir)
        for idx in ("A", "B"):
            pdir = cdir / idx
            (pdir / "inputs").mkdir(parents=True, exist_ok=True)
            (pdir / "inputs" / "1.in").write_text("1\n", encoding="utf-8")
            (pdir / "inputs" / "1.ans").write_text("1\n", encoding="utf-8")
            (pdir / "problem_type.json").write_text(
                json.dumps({"problem_type": "standard"}), encoding="utf-8"
            )
            app.ctrl.problem_flows[idx].output_dir = pdir

        app.ctrl.problem_flows["A"].overall_status = "done"
        wb.refresh(force=True)
        assert wb.graph._flow is not None
        mid_steps = {s.key: s for s in wb.graph._flow.steps}
        assert mid_steps["completed_problems"].label == "Completed Problems (1/2)"
        assert mid_steps["completed_problems"].status == "pending"
        assert mid_steps["gym_ready"].status == "pending"
        assert dpg.get_value(wb.progress_bar) == pytest.approx(0.60)

        # Building while only A is Done (even though B has files on disk) exports ONLY A and data/xsl/Virtual.json
        wb._run_step("build_contest")
        deadline = time.monotonic() + 8.0
        while app.ctrl.busy and time.monotonic() < deadline:
            app.pump()
            time.sleep(0.01)
        app.pump()
        assert app.ctrl.build_contest_step.status == "done"
        assert app.ctrl.db_selected_order == ["cf_gym_104857_A"]
        assert app.ctrl.last_export_root is not None
        assert (app.ctrl.last_export_root / "data" / "xsl" / "Virtual.json").is_file()
        assert not (app.ctrl.last_export_root / "data" / "xsl" / "virtual_teams.json").exists()

        flow_b = app.ctrl.problem_flows["B"].copy()
        flow_b.overall_status = "done"
        app.ctrl._apply_flow_snapshot("B", flow_b)
        wb.refresh(force=True)
        assert wb.graph._flow is not None
        done_steps = {s.key: s for s in wb.graph._flow.steps}
        assert done_steps["completed_problems"].label == "Completed Problems (2/2)"
        assert done_steps["completed_problems"].status == "done"
        assert done_steps["gym_ready"].status == "pending"
        assert dpg.get_value(wb.progress_bar) == pytest.approx(0.80)

        # Building after both A and B are Done exports both problems -> 100% Completed
        wb._run_step("build_contest")
        deadline = time.monotonic() + 8.0
        while app.ctrl.busy and time.monotonic() < deadline:
            app.pump()
            time.sleep(0.01)
        app.pump()

        assert app.ctrl.build_contest_step.status == "done"
        assert app.ctrl.db_selected_order == ["cf_gym_104857_A", "cf_gym_104857_B"]
        assert app.ctrl.last_export_root is not None
        assert (app.ctrl.last_export_root / "data" / "xsl" / "Virtual.json").is_file()
        assert dpg.get_value(wb.progress_bar) == pytest.approx(1.0)
        assert wb.graph._flow is not None
        final_steps = {s.key: s for s in wb.graph._flow.steps}
        assert final_steps["build_contest"].status == "done"
        assert final_steps["gym_ready"].status == "done"

        # Clicking a problem in the left rail opens its full per-problem workflow graph
        _fire(wb._rail_btns["B"])
        assert app.ctrl.workbench_scope == "problem"
        assert app.ctrl.active_problem_index == "B"
        assert "check_tle" in wb.graph.node_map()
        assert "Beta body" in str(dpg.get_value(wb.stmt_input))

        # Switching to All 5 Branches keeps branch lanes strictly to the right of dump_solutions
        wb.graph._toggle_active_only()
        assert (
            wb.graph.get_node_pos("checker_setup")[0]
            > wb.graph.get_node_pos("dump_solutions")[0]
        )
        assert (
            wb.graph.get_node_pos("finish")[0]
            > wb.graph.get_node_pos("check_re")[0]
        )

        # Clicking Gym Overview button in left rail returns cleanly to contest-only graph
        _fire(wb.overview_btn)
        assert app.ctrl.workbench_scope == "overview"
        assert set(wb.graph.node_map()) == {
            "gym_source",
            "dump_standings",
            "virtual_json",
            "completed_problems",
            "build_contest",
            "gym_ready",
        }
    finally:
        app.close()
        gc.collect()


def test_import_view_pdf_subtab_multi_pdf_ai_cli_and_workbench_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    import dearpygui.dearpygui as dpg

    from python_app.ui import DearPyGuiStudioApp

    def _fire(item_id: int | str, app_data: object = None) -> None:
        dpg.run_callbacks(
            [[dpg.get_item_callback(item_id), item_id, app_data, dpg.get_item_user_data(item_id)]]
        )

    import fitz  # type: ignore[import-untyped]

    pdf_1 = tmp_path / "Problem_A.pdf"
    pdf_2 = tmp_path / "Problem_B.pdf"
    for pdf_file, text in ((pdf_1, "Problem A. Alpha From PDF"), (pdf_2, "Problem B. Beta From PDF")):
        doc = fitz.open()
        try:
            doc.new_page().insert_text((72, 72), text)
            doc.save(str(pdf_file))
        finally:
            doc.close()

    captured: dict[str, object] = {}

    async def _fake_import_pdf(
        pdf_paths: list[Path],
        *,
        workspace_dir: Path | None = None,
        contest_title_hint: str = "",
        model: str | None = None,
        **_kwargs: object,
    ) -> dict[str, object]:
        captured["count"] = len(pdf_paths)
        captured["workspace_dir"] = workspace_dir
        captured["title_hint"] = contest_title_hint
        captured["model"] = model
        return {
            "contest_title": contest_title_hint or "Uploaded PDF Contest",
            "problems": [
                {
                    "index": "A",
                    "name": "Alpha From PDF",
                    "source_pdf": "Problem_A.pdf",
                    "start_page": 1,
                    "end_page": 1,
                },
                {
                    "index": "B",
                    "name": "Beta From PDF",
                    "source_pdf": "Problem_B.pdf",
                    "start_page": 1,
                    "end_page": 1,
                },
            ],
        }

    monkeypatch.setattr(
        "python_app.ui.views.import_view._open_os_pdf_picker",
        lambda: [str(pdf_1), str(pdf_2)],
    )
    monkeypatch.setattr(
        "python_app.studio.controller.import_pdf_contest_with_ai",
        _fake_import_pdf,
    )

    app = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path / "dumps",
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        iv = app.import_view
        assert iv.active_subtab == "link"
        assert bool(dpg.get_item_configuration(iv.intake_card)["auto_resize_y"]) is True
        assert int(dpg.get_item_configuration(iv.input_field)["width"]) == -1
        assert bool(dpg.get_item_configuration(iv.link_panel)["show"]) is True
        assert bool(dpg.get_item_configuration(iv.pdf_panel)["show"]) is False

        # Switch to Upload PDFs sub-tab
        _fire(iv._subtab_btns["pdf"])
        assert iv.active_subtab == "pdf"
        assert bool(dpg.get_item_configuration(iv.link_panel)["show"]) is False
        assert bool(dpg.get_item_configuration(iv.pdf_panel)["show"]) is True

        # Add multiple PDFs via picker button & set optional contest title
        _fire(iv.pdf_add_btn)
        assert "Problem_A.pdf" in str(dpg.get_value(iv.pdf_paths_input))
        assert "Problem_B.pdf" in str(dpg.get_value(iv.pdf_paths_input))
        assert "2 PDF(s) queued" in str(dpg.get_value(iv.pdf_summary_txt))
        dpg.set_value(iv.pdf_title_input, "ACPC Local Packet")

        # Extract with AI (Chrome extension intentionally offline)
        assert app.ctrl.extension_connected is False
        _fire(iv.pdf_extract_btn)
        deadline = time.monotonic() + 8.0
        while app.ctrl.busy and time.monotonic() < deadline:
            app.pump()
            time.sleep(0.01)
        app.pump()

        assert captured["count"] == 2
        assert captured["title_hint"] == "ACPC Local Packet"
        contest = app.ctrl.current_contest
        assert contest is not None
        assert contest.kind == "local_pdf"
        assert contest.title == "ACPC Local Packet"
        assert [(p.index, p.name) for p in contest.problems] == [
            ("A", "Alpha From PDF"),
            ("B", "Beta From PDF"),
        ]
        assert all(p.time_limit == "" and p.memory_limit == "" for p in contest.problems)
        contest_dir = Path(str(captured["workspace_dir"]))
        assert (contest_dir / "A" / "attachments" / "A.pdf").is_file()
        assert (contest_dir / "B" / "attachments" / "B.pdf").is_file()
        assert bool(dpg.get_item_configuration(iv.problems_table)["show"]) is True
        assert app.ctrl.standings_step.status == "skipped"
        assert app.ctrl.virtual_json_step.status == "skipped"

        # Open extracted problem directly in Workbench and verify PDF-native 2D graph is ready
        app.ctrl.open_problem_in_workbench("A")
        app.pump()
        wb = app.workbench_view
        assert app.ctrl.active_stage == "workbench"
        assert "Alpha From PDF" in str(dpg.get_value(wb.stmt_input))
        node_keys = set(wb.graph.node_map().keys())
        assert {"pdf_extract", "detect_type", "generate_solution", "generate_tests", "run_ac_pc2", "verify_outputs", "finish"} <= node_keys
        assert "fetch_statement" not in node_keys
        assert "dump_solutions" not in node_keys
    finally:
        app.close()
        gc.collect()
