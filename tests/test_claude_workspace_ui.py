from __future__ import annotations

import gc
import json
import tkinter as tk
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from python_app.ai_agent import (
    build_problem_chat_message,
    chat_with_ai_about_problem,
    load_prompt,
)
from python_app.cf_parser import DetectedContest, DetectedProblem
from python_app.config import PIPELINE_NODE_CONFIG_FIELDS, load_config
from python_app.dumper import ProblemFlowState, StepRecord
from python_app.ui import AgentChatPanel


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
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")

    root.withdraw()
    sent: list[tuple[str, set[str]]] = []
    panel: AgentChatPanel | None = None
    try:
        panel = AgentChatPanel(
            root,
            model_name="gemini-4-hydrogen",
            on_send=lambda txt, ctx: sent.append((txt, ctx)),
        )
        panel.pack(fill="both", expand=True)

        flow = ProblemFlowState(index="A", steps=[StepRecord("detect_type", "Type", "done")])
        flow.append_chat("user", "Agent Chat", "Explain test 02")
        flow.append_chat("thought", "Agent Chat", "Checking overflow constraints quietly")
        flow.append_chat("tool", "Agent Chat", "Running validator script")
        flow.append_chat("model", "Agent Chat", "## Result\nUse `long long`.\n```cpp\nlong long x = 1;\n```")

        panel.render_flow(flow, force=True)
        root.update_idletasks()

        compact_dump = panel.chat_text.get("1.0", "end")
        assert "Explain test 02" in compact_dump
        assert "Agent" in compact_dump
        assert "Claude" not in compact_dump
        assert "long long x = 1;" in compact_dump
        assert "[Copy code]" in compact_dump
        # Collapsible traces stay compact until expanded.
        assert "Checking overflow constraints quietly" not in compact_dump

        panel._toggle_all_traces()
        expanded_dump = panel.chat_text.get("1.0", "end")
        assert "Checking overflow constraints quietly" in expanded_dump

        # Context chip toggle + programmatic send
        panel._toggle_context("solutions")
        panel._submit_prompt_text("Check bounds")
        assert sent == [("Check bounds", {"statement", "generator", "validator", "reports", "solutions"})]
    finally:
        panel = None
        root.destroy()
        del root
        gc.collect()
    _ = tmp_path


def test_fullscreen_docked_workspace_and_sidebar_toggles(tmp_path: Path) -> None:
    from python_app.gui import CodeforcesDumperApp

    app: CodeforcesDumperApp | None = CodeforcesDumperApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
    )
    try:
        app.root.withdraw()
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
        app._apply_detected_contest(contest)
        app.root.update_idletasks()

        # First detected problem automatically loads into docked workspace.
        assert app.active_problem_index == "A"
        assert "A" in app.detail_windows
        assert app.workspace_panel.problem is not None
        assert app.workspace_panel.problem.index == "A"
        assert "Studio Demo" in app.workspace_panel.statement_text.get("1.0", "end")

        # Toggle collapsible graph, focus chat, sidebar, and fullscreen smoothly.
        assert app.workspace_panel._graph_visible is True
        app.workspace_panel._toggle_graph()
        assert app.workspace_panel._graph_visible is False
        app.workspace_panel._toggle_graph()
        assert app.workspace_panel._graph_visible is True

        assert app.workspace_panel._docs_visible is True
        app.workspace_panel._toggle_docs_pane()
        assert app.workspace_panel._docs_visible is False
        app.workspace_panel._toggle_docs_pane()
        assert app.workspace_panel._docs_visible is True

        app._toggle_sidebar()
        assert app._sidebar_visible is False
        app._toggle_sidebar()
        assert app._sidebar_visible is True

        app._toggle_fullscreen()
        assert app._is_fullscreen is True
        app._exit_fullscreen()
        assert app._is_fullscreen is False
    finally:
        if app is not None:
            app._on_close()
            app = None
        gc.collect()


def test_all_nodes_default_on_and_persist_when_changed(tmp_path: Path) -> None:
    from python_app.gui import CodeforcesDumperApp

    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"gemini_api_key": "keep-secret", "custom_tag": 42}),
        encoding="utf-8",
    )

    loaded = load_config(cfg_path)
    for field_name in PIPELINE_NODE_CONFIG_FIELDS:
        assert getattr(loaded, field_name) is True

    app: CodeforcesDumperApp | None = CodeforcesDumperApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
    )
    try:
        app.root.withdraw()
        assert all(app.get_node_states().values()) is True
        for field_name in PIPELINE_NODE_CONFIG_FIELDS:
            assert "●" in app.workspace_panel.node_buttons[field_name].cget("text")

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
        app._apply_detected_contest(contest)
        app.root.update_idletasks()
        assert "check_tle" in app.workspace_panel.graph_canvas._node_boxes

        # Click inline node pill -> updates live graph & saves immediately to config.json
        app.workspace_panel.node_buttons["enable_check_tle"].invoke()
        app.root.update_idletasks()
        assert app.enable_check_tle is False
        assert "○" in app.workspace_panel.node_buttons["enable_check_tle"].cget("text")
        assert "check_tle" not in app.workspace_panel.graph_canvas._node_boxes

        raw_saved = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert raw_saved["gemini_api_key"] == "keep-secret"
        assert raw_saved["custom_tag"] == 42
        assert raw_saved["enable_check_tle"] is False
        assert raw_saved["enable_check_wa"] is True
    finally:
        if app is not None:
            app._on_close()
            app = None
        gc.collect()

    reopened: CodeforcesDumperApp | None = CodeforcesDumperApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
    )
    try:
        reopened.root.withdraw()
        assert reopened.enable_check_tle is False
        assert reopened.enable_check_wa is True
        assert reopened.enable_interactive_pipeline is True
        assert "○" in reopened.workspace_panel.node_buttons["enable_check_tle"].cget("text")
    finally:
        if reopened is not None:
            reopened._on_close()
            reopened = None
        gc.collect()


def test_single_window_pages_and_modern_settings_switches(tmp_path: Path) -> None:
    from python_app.cf_parser import DetectedAttachment
    from python_app.gui import CodeforcesDumperApp
    from python_app.ui import open_settings_dialog

    cfg_path = tmp_path / "config.json"
    app: CodeforcesDumperApp | None = CodeforcesDumperApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
    )
    try:
        app.root.withdraw()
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
        app._apply_detected_contest(contest)
        app.root.update_idletasks()

        # Zero separate Toplevel windows open when using pages, attachments, or settings
        assert not [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert app.current_page == "contest"

        # Attachments opens inline on Contest page (no messagebox popup)
        app._show_attachments_dialog()
        assert app._attachments_visible is True
        assert "Editorial.pdf" in app.attachments_list_label.cget("text")

        # Switch through clean simple pages in the same single window
        app.show_page("workflow")
        assert app.current_page == "workflow"
        assert app.workspace_panel._view_mode == "workflow"

        app.show_page("docs")
        assert app.current_page == "docs"
        assert app.workspace_panel._view_mode == "docs"

        # Sidebar problem switcher jumps cleanly between problems on the same page
        app._select_sidebar_problem("B")
        assert app.active_problem_index == "B"
        assert app.current_page == "docs"
        assert "Two" in app.workspace_panel.statement_text.get("1.0", "end")

        app.show_page("chat")
        assert app.current_page == "chat"
        assert app.workspace_panel._view_mode == "chat"
        assert app.nav_buttons["chat"].cget("text") == "Agent Chat"
        assert app.page_crumb_lbl.cget("text") == "Agent Chat"

        # open_settings_dialog routes to embedded SettingsPage (no popup window)
        open_settings_dialog(app)
        app.root.update()
        assert app.current_page == "settings"
        assert not [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert app.settings_page._canvas.coords(app.settings_page._window_id) == [0.0, 0.0]
        assert app.settings_page._inner.winfo_x() == 0

        # Toggle switch in SettingsPage immediately saves to config & syncs graph pills
        sw = app.settings_page.node_switches["enable_check_re"]
        assert sw.get() is True
        sw.toggle()
        assert app.enable_check_re is False
        assert "○" in app.workspace_panel.node_buttons["enable_check_re"].cget("text")
        saved = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved["enable_check_re"] is False
    finally:
        if app is not None:
            app._on_close()
            app = None
        gc.collect()
