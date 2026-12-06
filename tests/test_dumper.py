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
from python_app.cf_parser import (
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
    import tkinter as tk

    try:
        probe = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    probe.destroy()
    del probe
    gc.collect()

    from python_app.gui import CodeforcesDumperApp

    app = CodeforcesDumperApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
    )
    try:
        target = parse_contest_input("104857")
        title, problems, attachments = parse_contest_list_page(
            SAMPLE_CONTEST_HTML, target
        )
        stmts = parse_problems_statements_html(SAMPLE_PROBLEMS_HTML, target)
        problems[0].samples = stmts["A"].samples
        problems[0].statement_text = stmts["A"].statement_text
        from python_app.cf_parser import DetectedContest

        contest = DetectedContest(
            contest_id=104857,
            kind="gym",
            title=title,
            url=target.url,
            base_path=target.base_path,
            problems=problems,
            attachments=attachments,
        )
        app._apply_detected_contest(contest)
        app.root.update_idletasks()
        assert len(app.problems_tree.get_children()) == 2
        assert "Attachments (1)" in app.attachments_btn.cget("text")
        assert "Dump (2)" in app.dump_btn.cget("text")

        # Opening detail window for problem A and pushing a live flow update
        app._open_problem_detail("A")
        assert "A" in app.detail_windows
        flow_a = app.problem_flows["A"].copy()
        flow_a.overall_status = "running"
        flow_a.current_step_label = "Save Files"
        flow_a.steps[0].status = "done"
        flow_a.steps[1].status = "running"
        flow_a.append_chat("prompt", "Detect Type (AI)", "Analyze A")
        flow_a.append_chat("model", "Detect Type (AI)", "Part 1 ")
        flow_a.append_chat("model", "Detect Type (AI)", "Part 2", append_to_last=True)
        app._update_single_problem_row("A", flow_a)
        app.root.update_idletasks()
        assert "RUNNING" in app.detail_windows["A"].status_pill.cget("text")
        assert "Save Files" in app.problems_tree.item("A", "values")[5]
        chat_dump = app.detail_windows["A"].chat_text.get("1.0", "end")
        assert "STEP -> MODEL" in chat_dump
        assert "Part 1 Part 2" in chat_dump
    finally:
        app._on_close()


@pytest.mark.asyncio
async def test_detect_single_problem_url_and_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from python_app.config import BUNDLE_ROOT, AppConfig, resolve_python_executable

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

