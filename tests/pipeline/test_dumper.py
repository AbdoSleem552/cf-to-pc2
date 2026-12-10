from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from python_app import (
    CodeforcesBridgeServer,
    ContestDumper,
    PipelineStep,
    ProblemContext,
    ProblemFlowState,
    clear_contest_step_cache,
)
from python_app.cf import (
    parse_contest_input,
    parse_contest_list_page,
    parse_problems_statements_html,
)

SAMPLE_CONTEST_HTML = """
<html>
<head><title>Dashboard - Codeforces Round 937 (Div. 4) - Codeforces</title></head>
<body>
<div id="sidebar">
  <table class="rtable">
    <tr><th><a href="/contest/1950">Codeforces Round 937 (Div. 4)</a></th></tr>
  </table>
  <a href="/gym/104857/attachments/download/999/statement.pdf">Statements (en)</a>
</div>
<table class="problems">
  <tr><th>#</th><th>Name</th></tr>
  <tr>
    <td class="id"><a href="/contest/1950/problem/A">A</a></td>
    <td>
      <div style="float: left;"><a href="/contest/1950/problem/A">Stair, Peak, or Neither?</a></div>
      <div class="notice"><div>standard input/output</div>1 second, 256 megabytes</div>
    </td>
  </tr>
  <tr>
    <td class="id"><a href="/contest/1950/problem/B">B</a></td>
    <td>
      <div style="float: left;"><a href="/contest/1950/problem/B">Upscaling</a></div>
      <div class="notice"><div>standard input/output</div>1 second, 256 megabytes</div>
    </td>
  </tr>
</table>
</body>
</html>
"""

SAMPLE_PROBLEMS_HTML = """
<html>
<body>
<div class="problemindexholder" problemindex="A">
  <div class="problem-statement">
    <div class="header">
      <div class="title">A. Stair, Peak, or Neither?</div>
      <div class="time-limit"><div class="property-title">time limit per test</div>1 second</div>
      <div class="memory-limit"><div class="property-title">memory limit per test</div>256 megabytes</div>
      <div class="input-file"><div class="property-title">input</div>standard input</div>
      <div class="output-file"><div class="property-title">output</div>standard output</div>
    </div>
    <div><p>Given three digits a, b, c, determine if stair, peak, or neither.</p>
    <img src="/predownloaded/demo/pic.png" /></div>
    <div class="input-specification"><div class="section-title">Input</div><p>First line contains t.</p></div>
    <div class="output-specification"><div class="section-title">Output</div><p>Output STAIR, PEAK, or NONE.</p></div>
    <div class="sample-tests">
      <div class="sample-test">
        <div class="input"><div class="title">Input</div>
          <pre><div class="test-example-line">3</div><div class="test-example-line">1 2 3</div><div class="test-example-line">1 3 2</div><div class="test-example-line">3 2 1</div></pre>
        </div>
        <div class="output"><div class="title">Output</div>
          <pre>STAIR<br/>PEAK<br/>NONE</pre>
        </div>
      </div>
    </div>
  </div>
</div>
</body>
</html>
"""


def test_parse_contest_input_handles_ids_and_urls() -> None:
    t1 = parse_contest_input("1950")
    assert t1.kind == "contest"
    assert t1.contest_id == 1950
    assert not t1.explicit_kind

    t2 = parse_contest_input("104857")
    assert t2.kind == "gym"
    assert t2.contest_id == 104857

    t3 = parse_contest_input("1950", kind_hint="gym")
    assert t3.kind == "gym"
    assert t3.explicit_kind

    t4 = parse_contest_input("https://codeforces.com/gym/104857/problem/C")
    assert t4.kind == "gym"
    assert t4.contest_id == 104857
    assert t4.problem_index == "C"

    t5 = parse_contest_input("https://codeforces.com/group/AbCd123/contest/512345/problems")
    assert t5.kind == "group"
    assert t5.group_id == "AbCd123"
    assert t5.contest_id == 512345
    assert t5.base_path == "/group/AbCd123/contest/512345"


def test_parse_contest_list_and_statements() -> None:
    target = parse_contest_input("1950")
    title, problems, attachments = parse_contest_list_page(SAMPLE_CONTEST_HTML, target)
    assert title == "Codeforces Round 937 (Div. 4)"
    assert [p.index for p in problems] == ["A", "B"]
    assert problems[0].name == "Stair, Peak, or Neither?"
    assert problems[0].time_limit == "1 second"
    assert problems[0].memory_limit == "256 megabytes"
    assert len(attachments) == 1
    assert attachments[0].url == "https://codeforces.com/gym/104857/attachments/download/999/statement.pdf"

    stmts = parse_problems_statements_html(SAMPLE_PROBLEMS_HTML, target)
    assert "A" in stmts
    prob_a = stmts["A"]
    assert len(prob_a.samples) == 1
    assert prob_a.samples[0].input_text == "3\n1 2 3\n1 3 2\n3 2 1\n"
    assert prob_a.samples[0].output_text == "STAIR\nPEAK\nNONE\n"
    assert prob_a.image_urls == ["https://codeforces.com/predownloaded/demo/pic.png"]
    assert "# A. Stair, Peak, or Neither?" in prob_a.statement_text


@pytest.mark.asyncio
async def test_contest_dumper_detects_and_dumps_to_disk(tmp_path: Path) -> None:
    fake_pdf = b"%PDF-1.4\n%mock\n"
    fake_png = b"\x89PNG\r\n\x1a\n"

    async def mock_handler(cmd: dict[str, Any]) -> dict[str, Any]:
        ep = cmd["endpoint"]
        if ep == "/contest/1950":
            return {
                "ok": True,
                "status": 200,
                "url": "https://codeforces.com/contest/1950",
                "headers": {"content-type": "text/html"},
                "body": SAMPLE_CONTEST_HTML,
                "body_encoding": "utf-8",
                "executed_in": "content_script",
            }
        if ep == "/api/contest.standings":
            api_json = {
                "status": "OK",
                "result": {
                    "contest": {"id": 1950, "name": "Codeforces Round 937 (Div. 4)"},
                    "problems": [
                        {"index": "A", "name": "Stair, Peak, or Neither?", "tags": ["implementation"], "rating": 800},
                        {"index": "B", "name": "Upscaling", "tags": ["implementation"], "rating": 800},
                    ],
                },
            }
            return {
                "ok": True,
                "status": 200,
                "url": "https://codeforces.com/api/contest.standings",
                "headers": {"content-type": "application/json"},
                "body": json.dumps(api_json),
                "json": api_json,
                "body_encoding": "utf-8",
                "executed_in": "content_script",
            }
        if ep == "/contest/1950/problems":
            return {
                "ok": True,
                "status": 200,
                "url": "https://codeforces.com/contest/1950/problems",
                "headers": {"content-type": "text/html"},
                "body": SAMPLE_PROBLEMS_HTML,
                "body_encoding": "utf-8",
                "executed_in": "content_script",
            }
        if ep == "/contest/1950/problem/B":
            return {
                "ok": True,
                "status": 200,
                "url": "https://codeforces.com/contest/1950/problem/B",
                "headers": {"content-type": "text/html"},
                "body": "<html><body></body></html>",
                "body_encoding": "utf-8",
                "executed_in": "content_script",
            }
        if ep.endswith(".png"):
            return {
                "ok": True,
                "status": 200,
                "url": ep,
                "headers": {"content-type": "image/png"},
                "body": base64.b64encode(fake_png).decode("ascii"),
                "body_encoding": "base64",
                "executed_in": "background",
            }
        if ep.endswith(".pdf"):
            return {
                "ok": True,
                "status": 200,
                "url": ep,
                "headers": {"content-type": "application/pdf"},
                "body": base64.b64encode(fake_pdf).decode("ascii"),
                "body_encoding": "base64",
                "executed_in": "background",
            }
        return {"ok": False, "status": 404, "body": "", "executed_in": "background"}

    async with CodeforcesBridgeServer(host="127.0.0.1", port=0) as server:
        session = aiohttp.ClientSession()
        ws = await session.ws_connect(server.ws_url)
        await ws.send_json({"type": "hello", "client": "mock-ext", "version": "1.0.0"})
        await ws.receive_json()

        async def worker() -> None:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    if data.get("type") == "request":
                        reply = await mock_handler(data)
                        await ws.send_json({"type": "response", "id": data["id"], **reply})

        worker_task = asyncio.create_task(worker())
        try:
            await server.wait_for_extension(timeout=2.0)
            dumper = ContestDumper(server)
            contest = await dumper.detect_contest("1950")
            assert contest.kind == "contest"
            assert len(contest.problems) == 2
            assert contest.problems[0].tags == ["implementation"]
            assert contest.problems[0].rating == 800
            assert len(contest.problems[0].samples) == 1

            execution_trace: list[str] = []
            updates: list[tuple[str, str]] = []

            async def custom_post_step(ctx: ProblemContext) -> str:
                execution_trace.append(f"custom:{ctx.problem.index}")
                marker = ctx.problem_dir / "pc2_ready.txt"
                marker.write_text(f"processed {ctx.problem.index}", encoding="utf-8")
                ctx.flow.saved_files.append("pc2_ready.txt")
                return "PC2 marker created"

            def on_update(idx: str, flow: ProblemFlowState) -> None:
                updates.append((idx, f"{flow.overall_status}:{flow.current_step_label}"))
                if flow.overall_status == "running" and f"start:{idx}" not in execution_trace:
                    execution_trace.append(f"start:{idx}")

            extra = [PipelineStep("pc2_hook", "Prepare PC2", custom_post_step)]
            dump_dir = await dumper.dump_contest(
                contest,
                tmp_path,
                selected_indices={"A", "B"},
                extra_steps=extra,
                on_problem_update=on_update,
            )
            assert dump_dir == tmp_path / "1950"
            assert (dump_dir / "contest.json").exists()
            prob_a_dir = dump_dir / "A"
            prob_b_dir = dump_dir / "B"
            assert (prob_a_dir / "problem.json").exists()
            assert (prob_a_dir / "statement.html").exists()
            assert (prob_a_dir / "statement.md").exists()
            assert (prob_a_dir / "pc2_ready.txt").read_text(encoding="utf-8") == "processed A"
            assert (prob_b_dir / "pc2_ready.txt").read_text(encoding="utf-8") == "processed B"
            assert (prob_a_dir / "samples" / "1.in").read_text(encoding="utf-8") == "3\n1 2 3\n1 3 2\n3 2 1\n"
            assert (prob_a_dir / "samples" / "1.ans").read_text(encoding="utf-8") == "STAIR\nPEAK\nNONE\n"
            assert (prob_a_dir / "images" / "pic.png").read_bytes() == fake_png
            assert (dump_dir / "attachments" / "statement.pdf").read_bytes() == fake_pdf
            # Problem A completed all its steps (including custom hook) before Problem B started.
            assert execution_trace == ["start:A", "custom:A", "start:B", "custom:B"]
            assert any(idx == "A" and status.startswith("done:") for idx, status in updates)
            assert (prob_a_dir / "step_cache.json").is_file()

            # Second run with cache enabled skips custom_post_step on A & B.
            execution_trace.clear()
            await dumper.dump_contest(
                contest,
                tmp_path,
                selected_indices={"A", "B"},
                extra_steps=extra,
                use_cache=True,
            )
            assert execution_trace == []

            # Clearing cache causes steps to execute again.
            removed = clear_contest_step_cache(1950, tmp_path)
            assert removed == 2
            await dumper.dump_contest(
                contest,
                tmp_path,
                selected_indices={"A"},
                extra_steps=extra,
                use_cache=True,
            )
            assert execution_trace == ["custom:A"]
        finally:
            await ws.close()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            await session.close()


def test_gui_initializes_and_renders_detected_contest(tmp_path: Path) -> None:
    import gc

    import dearpygui.dearpygui as dpg

    from python_app.cf import DetectedContest
    from python_app.ui import DearPyGuiStudioApp

    app = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        target = parse_contest_input("104857")
        title, problems, attachments = parse_contest_list_page(
            SAMPLE_CONTEST_HTML, target
        )
        stmts = parse_problems_statements_html(SAMPLE_PROBLEMS_HTML, target)
        problems[0].samples = stmts["A"].samples
        problems[0].statement_text = stmts["A"].statement_text

        contest = DetectedContest(
            contest_id=104857,
            kind="gym",
            title=title,
            url=target.url,
            base_path=target.base_path,
            problems=problems,
            attachments=attachments,
        )
        app.ctrl.apply_detected_contest(contest)
        assert len(app.import_view._table_rows) == 2
        assert "Attachments: 1" in str(dpg.get_value(app.import_view.contest_meta_text))

        # Opening Workbench on problem A and pushing a live flow update
        app.ctrl.open_problem_in_workbench("A")
        flow_a = app.ctrl.problem_flows["A"].copy()
        flow_a.overall_status = "running"
        flow_a.current_step_label = "Save Files"
        flow_a.steps[0].status = "done"
        flow_a.steps[1].status = "running"
        flow_a.append_chat("prompt", "Detect Type (AI)", "Analyze A")
        flow_a.append_chat("model", "Detect Type (AI)", "Part 1 ")
        flow_a.append_chat("model", "Detect Type (AI)", "Part 2", append_to_last=True)
        app.ctrl._apply_flow_snapshot("A", flow_a)

        feed_texts = [
            str(dpg.get_value(ch))
            for card in (dpg.get_item_children(app.workbench_view.chat_panel.feed, 1) or [])
            for ch in (dpg.get_item_children(card, 1) or [])
        ]
        joined = "\n".join(feed_texts)
        assert "Detect Type (AI)" in joined
        assert "Part 1 Part 2" in joined
    finally:
        app.close()
        gc.collect()


@pytest.mark.asyncio
async def test_detect_single_problem_url_and_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from python_app.core import BUNDLE_ROOT, AppConfig, resolve_python_executable

    async def _fake_get(path: str, params: dict[str, str] | None = None) -> SimpleNamespace:
        if path == "/contest/1950":
            return SimpleNamespace(
                ok=True, status=200, url="https://codeforces.com/contest/1950", body=SAMPLE_CONTEST_HTML, error="", status_text=""
            )
        if path == "/contest/1950/problem/A":
            return SimpleNamespace(
                ok=True,
                status=200,
                url="https://codeforces.com/contest/1950/problem/A",
                body=SAMPLE_PROBLEMS_HTML,
                error="",
                status_text="",
            )
        return SimpleNamespace(ok=False, status=404, url="", body="{}", error="not found", status_text="Not Found")

    server = CodeforcesBridgeServer()
    server.get = AsyncMock(side_effect=_fake_get)  # type: ignore[method-assign]
    dumper = ContestDumper(server)

    detected = await dumper.detect_contest(
        "https://codeforces.com/contest/1950/problem/A",
        use_api=False,
    )
    assert [p.index for p in detected.problems] == ["A"]
    assert detected.problems[0].has_statement is True

    # Default model matches config.example.json's gemini-web and icon assets exist
    assert AppConfig().gemini_model == "gemini-web"
    assert (BUNDLE_ROOT / "assets" / "app_icon.ico").is_file()
    assert (BUNDLE_ROOT / "assets" / "app_icon.png").is_file()

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr("shutil.which", lambda name: r"C:\Python313\python.exe" if name == "python" else None)
    assert resolve_python_executable() == r"C:\Python313\python.exe"


@pytest.mark.asyncio
async def test_dump_standings_and_auto_remap_to_pc2_export(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from python_app.cf import (
        DetectedContest,
        DetectedProblem,
        parse_api_standings_to_virtual_teams,
        parse_api_status_to_team_subs,
        parse_standings_html_to_virtual_teams,
        remap_virtual_teams_for_slots,
    )
    from python_app.library import ProblemDatabase
    from python_app.services import save_contest_problems_to_db

    # 1. API status & standings exclude pure PRACTICE upsolvers and post-contest upsolves,
    # while keeping detailed WA / TLE / RE / AC submission timestamps for Official/Virtual teams.
    api_result = {
        "contest": {"id": 104857, "durationSeconds": 18000},
        "problems": [{"index": "A"}, {"index": "B"}],
        "rows": [
            {
                "party": {
                    "participantType": "CONTESTANT",
                    "teamName": "Cairo Hawks",
                    "members": [{"handle": "alice"}, {"handle": "bob"}],
                },
                "problemResults": [
                    {"points": 1.0, "rejectedAttemptCount": 0, "bestSubmissionTimeSeconds": 300},
                    {"points": 1.0, "rejectedAttemptCount": 2, "bestSubmissionTimeSeconds": 1500},
                ],
            },
            {
                "party": {
                    "participantType": "VIRTUAL",
                    "members": [{"handle": "ghost_v"}],
                },
                "problemResults": [
                    {"points": 0.0, "rejectedAttemptCount": 1},
                    {"points": 1.0, "rejectedAttemptCount": 0, "bestSubmissionTimeSeconds": 900},
                ],
            },
            {
                "party": {
                    "participantType": "PRACTICE",
                    "members": [{"handle": "upsolver_only"}],
                },
                "problemResults": [
                    {"points": 1.0, "rejectedAttemptCount": 0},
                    {"points": 1.0, "rejectedAttemptCount": 1},
                ],
            },
        ],
    }
    status_rows = [
        {
            "id": 1001,
            "relativeTimeSeconds": 300,
            "problem": {"index": "A"},
            "verdict": "OK",
            "author": {
                "participantType": "CONTESTANT",
                "teamName": "Cairo Hawks",
                "members": [{"handle": "alice"}, {"handle": "bob"}],
            },
        },
        {
            "id": 1002,
            "relativeTimeSeconds": 600,
            "problem": {"index": "B"},
            "verdict": "WRONG_ANSWER",
            "author": {
                "participantType": "CONTESTANT",
                "teamName": "Cairo Hawks",
                "members": [{"handle": "alice"}, {"handle": "bob"}],
            },
        },
        {
            "id": 1003,
            "relativeTimeSeconds": 1080,
            "problem": {"index": "B"},
            "verdict": "TIME_LIMIT_EXCEEDED",
            "author": {
                "participantType": "CONTESTANT",
                "teamName": "Cairo Hawks",
                "members": [{"handle": "alice"}, {"handle": "bob"}],
            },
        },
        {
            "id": 1004,
            "relativeTimeSeconds": 1500,
            "problem": {"index": "B"},
            "verdict": "OK",
            "author": {
                "participantType": "CONTESTANT",
                "teamName": "Cairo Hawks",
                "members": [{"handle": "alice"}, {"handle": "bob"}],
            },
        },
        {
            "id": 1005,
            "relativeTimeSeconds": 900,
            "problem": {"index": "A"},
            "verdict": "RUNTIME_ERROR",
            "author": {
                "participantType": "VIRTUAL",
                "members": [{"handle": "ghost_v"}],
            },
        },
        {
            "id": 1006,
            "relativeTimeSeconds": 900,
            "problem": {"index": "B"},
            "verdict": "OK",
            "author": {
                "participantType": "VIRTUAL",
                "members": [{"handle": "ghost_v"}],
            },
        },
        {
            "id": 2001,
            "relativeTimeSeconds": 2147483647,
            "problem": {"index": "A"},
            "verdict": "OK",
            "author": {
                "participantType": "PRACTICE",
                "members": [{"handle": "upsolver_only"}],
            },
        },
    ]

    team_subs = parse_api_status_to_team_subs(status_rows, duration_seconds=18000)
    p_indices, vt_list = parse_api_standings_to_virtual_teams(
        api_result, team_subs_map=team_subs
    )
    assert p_indices == ["A", "B"]
    assert [t["team"] for t in vt_list] == [
        "Cairo Hawks (alice, bob)",
        "ghost_v (Virtual)",
    ]
    assert set(vt_list[0]) == {"team", "subs"}
    assert vt_list[0]["subs"] == [
        {"problem": "A", "time": 5, "verdict": "AC"},
        {"problem": "B", "time": 10, "verdict": "WA"},
        {"problem": "B", "time": 18, "verdict": "TLE"},
        {"problem": "B", "time": 25, "verdict": "AC"},
    ]
    assert vt_list[1]["subs"] == [
        {"problem": "A", "time": 15, "verdict": "RE"},
        {"problem": "B", "time": 15, "verdict": "AC"},
    ]

    # 2. HTML fallback parser excludes pure upsolvers (empty rank or '+' without time)
    sample_standings_html = """
    <table class="standings">
      <tr><th>#</th><th>Who</th><th>=</th><th>Penalty</th><th><a href="#">A</a></th><th><a href="#">B</a></th></tr>
      <tr participantid="1">
        <td>1</td><td>*tourist</td><td>2</td><td>45</td>
        <td>+ 0:04</td><td>+1 0:20</td>
      </tr>
      <tr participantid="2">
        <td></td><td>#petr</td><td>0</td><td>0</td>
        <td>-3</td><td>+</td>
      </tr>
      <tr participantid="3">
        <td></td><td>pure_upsolver</td><td>1</td><td>0</td>
        <td>+</td><td>.</td>
      </tr>
    </table>
    """
    h_idx, h_vt = parse_standings_html_to_virtual_teams(sample_standings_html)
    assert h_idx == ["A", "B"]
    assert [t["team"] for t in h_vt] == ["tourist (Unofficial)", "petr (Virtual)"]
    assert h_vt[0]["solves"]["B"] == {"accepted": True, "time": 20, "wrong": 1}
    assert h_vt[1]["solves"] == {"A": {"accepted": False, "time": 0, "wrong": 3}}

    # 3. ContestDumper.dump_standings -> ProblemDatabase -> Export auto-remap (B -> A, A -> B)
    remapped = remap_virtual_teams_for_slots(vt_list, {"B": "A", "A": "B"})
    assert remapped[0]["subs"] == [
        {"problem": "B", "time": 5, "verdict": "AC"},
        {"problem": "A", "time": 10, "verdict": "WA"},
        {"problem": "A", "time": 18, "verdict": "TLE"},
        {"problem": "A", "time": 25, "verdict": "AC"},
    ]

    contest = DetectedContest(
        contest_id=104857,
        kind="gym",
        title="Gym Mock",
        url="https://codeforces.com/gym/104857",
        base_path="/gym/104857",
        problems=[
            DetectedProblem(index="A", name="Alpha", url="https://codeforces.com/gym/104857/problem/A"),
            DetectedProblem(index="B", name="Beta", url="https://codeforces.com/gym/104857/problem/B"),
        ],
    )

    async def _fake_cf_get(endpoint: str, **_kwargs: Any) -> SimpleNamespace:
        if "contest.standings" in endpoint:
            return SimpleNamespace(
                ok=True,
                status=200,
                url="https://codeforces.com/api/contest.standings",
                body="",
                json={"status": "OK", "result": api_result},
                error="",
                status_text="",
            )
        return SimpleNamespace(
            ok=True,
            status=200,
            url="https://codeforces.com/api/contest.status",
            body="",
            json={"status": "OK", "result": status_rows},
            error="",
            status_text="",
        )

    server = CodeforcesBridgeServer()
    server.get = AsyncMock(side_effect=_fake_cf_get)  # type: ignore[method-assign]
    dumper = ContestDumper(server)
    dumps_root = tmp_path / "dumps"
    cdir = dumper.contest_output_dir(contest, dumps_root)

    # Step 1: fast snapshot (include_subs=False) -> Step 2: paginated wrong+AC timestamps with progress bar
    snap_st = await dumper.dump_standings(
        contest, dumps_root, include_subs=False, use_cache=False
    )
    assert snap_st["source"] == "api"
    assert snap_st["team_count"] == 2
    assert (cdir / "virtual.json").is_file()
    assert not (cdir / "virtual_teams.json").exists()

    prog_events: list[tuple[float, str]] = []
    saved_st = await dumper.dump_standings_details(
        contest,
        dumps_root,
        use_cache=False,
        on_progress=lambda p, m: prog_events.append((p, m)),
    )
    assert saved_st["team_count"] == 2
    assert saved_st["source"] == "api+status"
    assert saved_st["wrong_subs_count"] == 3
    assert any(0.1 <= p < 1.0 for p, _m in prog_events)
    assert prog_events[-1][0] == pytest.approx(1.0)
    # Single virtual JSON file only (no duplicate copies), matching {"teams": [{"team", "subs"}]}
    assert not (cdir / "virtual_teams.json").exists()
    v_disk = json.loads((cdir / "virtual.json").read_text(encoding="utf-8"))
    assert list(v_disk.keys()) == ["teams"]
    assert v_disk["teams"][0] == {
        "team": "Cairo Hawks (alice, bob)",
        "subs": [
            {"problem": "A", "time": 5, "verdict": "AC"},
            {"problem": "B", "time": 10, "verdict": "WA"},
            {"problem": "B", "time": 18, "verdict": "TLE"},
            {"problem": "B", "time": 25, "verdict": "AC"},
        ],
    }

    # Verify HTML status fallback works when /api/contest.status returns FAILED (e.g. Group/Private Gym)
    html_status_page = """
    <table class="status-frame-datatable">
      <tr data-submission-id="901">
        <td>901</td><td>Dec/09/2026 20:05</td>
        <td><a href="/profile/alice">alice</a></td>
        <td><a href="/gym/104857/problem/A">A</a></td>
        <td>C++20</td>
        <td><span class="submissionVerdictWrapper" submissionverdict="WRONG_ANSWER">Wrong answer</span></td>
      </tr>
      <tr data-submission-id="902">
        <td>902</td><td>Dec/09/2026 20:10</td>
        <td><a href="/profile/alice">alice</a></td>
        <td><a href="/gym/104857/problem/A">A</a></td>
        <td>C++20</td>
        <td><span class="submissionVerdictWrapper" submissionverdict="OK">Accepted</span></td>
      </tr>
    </table>
    """

    async def _fake_cf_blocked_status_api(endpoint: str, **_kwargs: Any) -> SimpleNamespace:
        if "contest.standings" in endpoint:
            return SimpleNamespace(
                ok=True, status=200, url="", body="",
                json={"status": "OK", "result": api_result}, error="", status_text="",
            )
        if "contest.status" in endpoint:
            return SimpleNamespace(
                ok=False, status=400, url="", body="",
                json={"status": "FAILED", "comment": "contestId: Only contest managers"},
                error="HTTP 400", status_text="",
            )
        return SimpleNamespace(
            ok=True, status=200, url="", body=html_status_page,
            json=None, error="", status_text="",
        )

    fallback_root = tmp_path / "fallback_dumps"
    srv_fb = CodeforcesBridgeServer()
    srv_fb.get = AsyncMock(side_effect=_fake_cf_blocked_status_api)  # type: ignore[method-assign]
    fb_res = await ContestDumper(srv_fb).dump_standings_details(contest, fallback_root, use_cache=False)
    assert fb_res["source"] == "api+html_status"
    fb_disk = json.loads(
        (ContestDumper(srv_fb).contest_output_dir(contest, fallback_root) / "virtual.json").read_text(encoding="utf-8")
    )
    assert fb_disk["teams"][0]["subs"] == [
        {"problem": "A", "time": 0, "verdict": "WA"},
        {"problem": "A", "time": 5, "verdict": "AC"},
    ]

    # 4. Group contest: HTML standings participantId + POST /group/<gid>/data/standings
    from python_app.cf import parse_data_standings_events

    raw_data_events = [
        {
            "type": "SUBMIT",
            "problem": '<a title="The Forgotten Village" href="/group/Rilx5irOux/contest/720395/problem/A">A</a>',
            "contestTime": "00:20:20",
            "verdict": "<span class='verdict-accepted'>Accepted</span>",
            "submissionId": 396384532,
        },
        {
            "type": "SUBMIT",
            "problem": '<a title="Negev" href="/group/Rilx5irOux/contest/720395/problem/E">E</a>',
            "contestTime": "01:26:44",
            "verdict": "<span class='verdict-rejected'>Time limit exceeded on test <span class=\"verdict-format-judged\">10</span></span>",
            "submissionId": 396392010,
        },
        {
            "type": "SUBMIT",
            "problem": '<a title="Negev" href="/group/Rilx5irOux/contest/720395/problem/E">E</a>',
            "contestTime": "01:58:29",
            "verdict": "<span class='verdict-accepted'>Accepted</span>",
            "submissionId": 396395406,
        },
        {
            "type": "SUBMIT",
            "problem": '<a title="Negev" href="/group/Rilx5irOux/contest/720395/problem/E">E</a>',
            "contestTime": "04:00:04",
            "verdict": "<span class='verdict-rejected'>Time limit exceeded on test 10</span>",
            "submissionId": 396407459,
        },
    ]
    parsed_ev = parse_data_standings_events(raw_data_events)
    assert parsed_ev == [
        {"problem": "A", "time": 20, "verdict": "AC"},
        {"problem": "E", "time": 86, "verdict": "TLE"},
        {"problem": "E", "time": 118, "verdict": "AC"},
    ]

    group_contest = DetectedContest(
        contest_id=720395,
        kind="group",
        group_id="Rilx5irOux",
        title="Group Round",
        url="https://codeforces.com/group/Rilx5irOux/contest/720395",
        base_path="/group/Rilx5irOux/contest/720395",
        problems=[
            DetectedProblem(index="A", name="Village", url="https://codeforces.com/group/Rilx5irOux/contest/720395/problem/A"),
            DetectedProblem(index="E", name="Negev", url="https://codeforces.com/group/Rilx5irOux/contest/720395/problem/E"),
        ],
    )
    group_standings_html = """
    <table class="standings">
      <tr><th>#</th><th>Who</th><th>=</th><th>Penalty</th><th><a href="#">A</a></th><th><a href="#">E</a></th></tr>
      <tr participantid="249484234">
        <td>1</td>
        <td><a href="/team/213140" title="Full Team Name">Full Team...Name</a>: <a href="/profile/alice">alice</a><sup title="Virtual participant"><a href="#">#</a></sup></td>
        <td>2</td><td>224</td>
        <td>+ 0:20</td><td>+1 1:58</td>
      </tr>
      <tr participantid="999999999">
        <td></td>
        <td>pure_upsolver</td>
        <td>1</td><td>0</td>
        <td>+</td><td>.</td>
      </tr>
    </table>
    """

    async def _fake_group_get(endpoint: str, **_kwargs: Any) -> SimpleNamespace:
        return SimpleNamespace(
            ok=True, status=200, url="", body=group_standings_html,
            json=None, error="", status_text="",
        )

    async def _fake_group_post(endpoint: str, **_kwargs: Any) -> SimpleNamespace:
        assert endpoint == "/group/Rilx5irOux/data/standings"
        return SimpleNamespace(
            ok=True, status=200, url="", body="",
            json=raw_data_events, error="", status_text="",
        )

    grp_srv = CodeforcesBridgeServer()
    grp_srv.get = AsyncMock(side_effect=_fake_group_get)  # type: ignore[method-assign]
    grp_srv.post = AsyncMock(side_effect=_fake_group_post)  # type: ignore[method-assign]
    team_prog: list[tuple[int, int, str]] = []
    grp_root = tmp_path / "grp_dumps"
    grp_res = await ContestDumper(grp_srv).dump_standings_details(
        group_contest,
        grp_root,
        use_cache=False,
        on_team_progress=lambda d, tot, n: team_prog.append((d, tot, n)),
    )
    assert grp_res["source"] == "data/standings"
    assert team_prog == [(1, 1, "Full Team Name (alice) (Virtual)")]
    grp_vjson = json.loads(
        (ContestDumper(grp_srv).contest_output_dir(group_contest, grp_root) / "virtual.json").read_text(encoding="utf-8")
    )
    assert grp_vjson == {
        "teams": [
            {
                "team": "Full Team Name (alice) (Virtual)",
                "subs": [
                    {"problem": "A", "time": 20, "verdict": "AC"},
                    {"problem": "E", "time": 86, "verdict": "TLE"},
                    {"problem": "E", "time": 118, "verdict": "AC"},
                ],
            }
        ]
    }
    for idx, pname in (("A", "Alpha"), ("B", "Beta")):
        pdir = cdir / idx
        (pdir / "inputs").mkdir(parents=True, exist_ok=True)
        (pdir / "inputs" / "1.in").write_text("1\n", encoding="utf-8")
        (pdir / "inputs" / "1.ans").write_text("1\n", encoding="utf-8")
        (pdir / "problem.json").write_text(
            json.dumps({"index": idx, "name": pname, "url": f"https://codeforces.com/gym/104857/problem/{idx}"}),
            encoding="utf-8",
        )
        (pdir / "problem_type.json").write_text(json.dumps({"problem_type": "standard"}), encoding="utf-8")

    db = ProblemDatabase(tmp_path / "db")
    flows = dumper.build_initial_flows(contest, dumps_root, use_cache=False)
    saved_entries = save_contest_problems_to_db(
        contest,
        flows,
        dumper,
        dumps_root,
        db,
        selected_indices={"A", "B"},
        use_selected_only=True,
    )
    assert len(saved_entries) == 2

    # Export in reverse order [B, A] -> exported virtual_teams.json remaps subs (CF B->slot A, CF A->slot B)
    export_dir = tmp_path / "pc2_export"
    res = db.build_pc2_contest(
        ["cf_gym_104857_B", "cf_gym_104857_A"],
        export_dir,
        contest_name="Gym Replay",
    )
    exported_vt = json.loads(Path(res["virtual_teams_path"]).read_text(encoding="utf-8"))
    assert exported_vt == {
        "teams": [
            {
                "team": "Cairo Hawks (alice, bob)",
                "subs": [
                    {"problem": "B", "time": 5, "verdict": "AC"},
                    {"problem": "A", "time": 10, "verdict": "WA"},
                    {"problem": "A", "time": 18, "verdict": "TLE"},
                    {"problem": "A", "time": 25, "verdict": "AC"},
                ],
            },
            {
                "team": "ghost_v (Virtual)",
                "subs": [
                    {"problem": "B", "time": 15, "verdict": "RE"},
                    {"problem": "A", "time": 15, "verdict": "AC"},
                ],
            },
        ]
    }


