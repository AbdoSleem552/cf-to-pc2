from __future__ import annotations

import gc
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import dearpygui.dearpygui as dpg
import pytest

from ai_bridge import (
    build_problem_chat_message,
    load_prompt,
)
from python_app.ai_agent import chat_with_ai_about_problem
from python_app.cf_parser import DetectedAttachment, DetectedContest, DetectedProblem
from python_app.config import PIPELINE_NODE_CONFIG_FIELDS, load_config
from python_app.dpg_ui import AgentChatPanel, build_studio_themes
from python_app.dumper import ProblemFlowState, StepRecord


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
        "python_app.ai_agent.run_prompt_with_agent",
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
    from python_app.dpg_ui import DearPyGuiStudioApp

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
    from python_app.dpg_ui import DearPyGuiStudioApp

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
    from python_app.dpg_ui import DearPyGuiStudioApp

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

    from python_app.dpg_ui import DearPyGuiStudioApp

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

    from python_app.dpg_ui import DearPyGuiStudioApp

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

    monkeypatch.setattr("python_app.app_state.chat_with_ai_about_problem", _fake_chat)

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
