from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from python_app import (
    CodeforcesBridgeServer,
    ContestDumper,
    SolutionDumpConfig,
    SolutionFetcher,
    find_solutions_by_bucket,
    is_valid_submission_source,
    language_to_extension,
    make_dump_solutions_pipeline_step,
)
from python_app.cf_parser import (
    DetectedContest,
    DetectedProblem,
    parse_contest_input,
    parse_status_page_html,
    parse_submission_source_html,
)

SAMPLE_STATUS_HTML = """
<html><body>
<table class="status-frame-datatable">
  <tr><th>#</th><th>When</th><th>Who</th><th>Problem</th><th>Lang</th><th>Verdict</th><th>Time</th><th>Memory</th></tr>
  <tr data-submission-id="1001">
    <td><a href="/gym/106733/submission/1001">1001</a></td>
    <td>now</td>
    <td><a href="/profile/alice">alice</a></td>
    <td><a href="/gym/106733/problem/A">A - Coffee</a></td>
    <td>C++20 (GCC 13-64)</td>
    <td><span class="submissionVerdictWrapper" submissionverdict="OK">Accepted</span></td>
    <td>31 ms</td>
    <td>200 KB</td>
  </tr>
  <tr data-submission-id="1002">
    <td><a href="/gym/106733/submission/1002">1002</a></td>
    <td>now</td>
    <td><a href="/profile/bob">bob</a></td>
    <td><a href="/gym/106733/problem/A">A - Coffee</a></td>
    <td>Python 3</td>
    <td><span class="submissionVerdictWrapper" submissionverdict="WRONG_ANSWER">Wrong answer on test 4</span></td>
    <td>46 ms</td>
    <td>1200 KB</td>
  </tr>
  <tr data-submission-id="1003">
    <td><a href="/gym/106733/submission/1003">1003</a></td>
    <td>now</td>
    <td><a href="/profile/carol">carol</a></td>
    <td><a href="/gym/106733/problem/A">A - Coffee</a></td>
    <td>GNU C++17</td>
    <td><span class="submissionVerdictWrapper" submissionverdict="TIME_LIMIT_EXCEEDED">Time limit exceeded on test 8</span></td>
    <td>2000 ms</td>
    <td>5 MB</td>
  </tr>
  <tr data-submission-id="1004">
    <td><a href="/gym/106733/submission/1004">1004</a></td>
    <td>now</td>
    <td><a href="/profile/dave">dave</a></td>
    <td><a href="/gym/106733/problem/A">A - Coffee</a></td>
    <td>GNU C++17</td>
    <td><span class="submissionVerdictWrapper" submissionverdict="RUNTIME_ERROR">Runtime error on test 2</span></td>
    <td>15 ms</td>
    <td>100 KB</td>
  </tr>
  <tr data-submission-id="1005">
    <td><span class="hiddenSource">1005</span></td>
    <td>now</td>
    <td><a href="/profile/hidden">hidden</a></td>
    <td><a href="/gym/106733/problem/A">A - Coffee</a></td>
    <td>C++20</td>
    <td><span class="submissionVerdictWrapper" submissionverdict="OK">Accepted</span></td>
    <td>10 ms</td>
    <td>0 KB</td>
  </tr>
</table>
</body></html>
"""

SAMPLE_SUBMISSION_HTML = """
<html><body>
<pre id="program-source-text" class="prettyprint">#include &lt;iostream&gt;
int main() { std::cout &lt;&lt; 0 &lt;&lt; "\\n"; }
</pre>
</body></html>
"""


def test_language_to_extension_and_parsers() -> None:
    assert language_to_extension("C++20 (GCC 13-64)") == ".cpp"
    assert language_to_extension("Python 3") == ".py"
    assert language_to_extension("PyPy 3-64") == ".py"
    assert language_to_extension("Java 17") == ".java"
    assert language_to_extension("Rust 2021") == ".rs"
    assert language_to_extension("GNU C11") == ".c"

    target = parse_contest_input("https://codeforces.com/gym/106733")
    cands = parse_status_page_html(SAMPLE_STATUS_HTML, target)
    # Row 1005 has hidden source (no /submission/ link), so only 1001..1004 are returned.
    assert [c.submission_id for c in cands] == [1001, 1002, 1003, 1004]
    assert [c.bucket for c in cands] == ["AC", "WA", "TLE", "RE"]
    assert cands[1].passed_test_count == 3
    assert cands[2].passed_test_count == 7
    assert cands[2].memory_bytes == 5 * 1024 * 1024

    source = parse_submission_source_html(SAMPLE_SUBMISSION_HTML)
    assert source is not None
    assert "#include <iostream>" in source
    assert parse_submission_source_html("<html><body>Access denied</body></html>") is None
    assert parse_submission_source_html('<pre id="program-source-text">N/A</pre>') is None
    assert parse_submission_source_html('<pre id="program-source-text">  n/a \n</pre>') is None
    assert is_valid_submission_source("N/A") is False
    assert is_valid_submission_source("int main(){}") is True


@pytest.mark.asyncio
async def test_solution_dumper_pipeline_api_and_html_fallback(tmp_path: Path) -> None:
    api_enabled = True
    submit_source_calls = 0

    async def mock_handler(cmd: dict[str, Any]) -> dict[str, Any]:
        nonlocal submit_source_calls
        ep = cmd["endpoint"]
        if ep == "/api/contest.status":
            if not api_enabled:
                return {"ok": False, "status": 403, "body": "", "executed_in": "background"}
            payload = {
                "status": "OK",
                "result": [
                    {
                        "id": 2001,
                        "problem": {"index": "A"},
                        "verdict": "OK",
                        "programmingLanguage": "C++20 (GCC 13-64)",
                        "author": {"members": [{"handle": "u1"}]},
                        "timeConsumedMillis": 15,
                        "memoryConsumedBytes": 102400,
                        "passedTestCount": 10,
                    },
                    {
                        "id": 2002,
                        "problem": {"index": "A"},
                        "verdict": "WRONG_ANSWER",
                        "programmingLanguage": "Python 3",
                        "author": {"members": [{"handle": "u2"}]},
                        "timeConsumedMillis": 30,
                        "memoryConsumedBytes": 204800,
                        "passedTestCount": 3,
                    },
                    {
                        "id": 2003,
                        "problem": {"index": "A"},
                        "verdict": "TIME_LIMIT_EXCEEDED",
                        "programmingLanguage": "C++20 (GCC 13-64)",
                        "author": {"members": [{"handle": "u3"}]},
                        "timeConsumedMillis": 2000,
                        "memoryConsumedBytes": 409600,
                        "passedTestCount": 5,
                    },
                    {
                        "id": 2004,
                        "problem": {"index": "A"},
                        "verdict": "RUNTIME_ERROR",
                        "programmingLanguage": "C++20 (GCC 13-64)",
                        "author": {"members": [{"handle": "u4"}]},
                        "timeConsumedMillis": 10,
                        "memoryConsumedBytes": 102400,
                        "passedTestCount": 1,
                    },
                ],
            }
            return {
                "ok": True,
                "status": 200,
                "headers": {"content-type": "application/json"},
                "body": json.dumps(payload),
                "json": payload,
                "executed_in": "content_script",
            }
        if ep == "/data/submitSource":
            submit_source_calls += 1
            sub_id = str((cmd.get("data") or {}).get("submissionId"))
            if sub_id in {"2001", "1001"}:
                return {
                    "ok": True,
                    "status": 200,
                    "json": {"source": "int main(){return 0;}"},
                    "body": '{"source":"int main(){return 0;}"}',
                    "executed_in": "content_script",
                }
            # Simulate AJAX not returning source for 2002 -> should fall back to HTML page!
            return {"ok": False, "status": 403, "body": "", "executed_in": "content_script"}
        if ep.endswith("/submission/2002"):
            return {
                "ok": True,
                "status": 200,
                "body": '<pre id="program-source-text">print("wa")</pre>',
                "executed_in": "content_script",
            }
        if ep.endswith(("/submission/2003", "/submission/2004", "/submission/1002", "/submission/1003", "/submission/1004")):
            return {
                "ok": True,
                "status": 200,
                "body": SAMPLE_SUBMISSION_HTML,
                "executed_in": "content_script",
            }
        if ep == "/gym/106733/status":
            return {
                "ok": True,
                "status": 200,
                "body": SAMPLE_STATUS_HTML,
                "executed_in": "content_script",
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

            contest = DetectedContest(
                contest_id=106733,
                kind="gym",
                title="Test Gym",
                url="https://codeforces.com/gym/106733",
                base_path="/gym/106733",
                problems=[
                    DetectedProblem(
                        index="A",
                        name="Coffee",
                        url="https://codeforces.com/gym/106733/problem/A",
                        statement_html="<div>Coffee</div>",
                        statement_text="# A. Coffee\n",
                    )
                ],
            )

            sol_cfg = SolutionDumpConfig(
                ac_count=1,
                wa_count=1,
                tle_count=1,
                re_count=1,
                request_delay_s=0.0,
                max_status_pages=1,
            )
            dumper = ContestDumper(server)
            step = make_dump_solutions_pipeline_step(server, config=sol_cfg)

            dump_dir = await dumper.dump_contest(
                contest,
                tmp_path,
                extra_steps=[step],
                download_attachments=False,
                download_images=False,
            )
            sol_dir = dump_dir / "A" / "solutions"
            assert (sol_dir / "AC" / "2001.cpp").read_text(encoding="utf-8") == "int main(){return 0;}\n"
            assert (sol_dir / "WA" / "2002.py").read_text(encoding="utf-8") == 'print("wa")\n'
            assert (sol_dir / "TLE" / "2003.cpp").is_file()
            assert (sol_dir / "RE" / "2004.cpp").is_file()

            manifest = json.loads((sol_dir / "manifest.json").read_text(encoding="utf-8"))
            assert manifest["counts"] == {"AC": 1, "WA": 1, "TLE": 1, "RE": 1}

            # Verify cached step skips re-fetching submissions on second dump.
            calls_before = submit_source_calls
            await dumper.dump_contest(
                contest,
                tmp_path,
                extra_steps=[step],
                download_attachments=False,
                download_images=False,
            )
            assert submit_source_calls == calls_before

            # Also verify HTML status fallback when /api/contest.status is 403 (private gym).
            api_enabled = False
            fallback_dir = tmp_path / "fallback"
            fallback_dir.mkdir()
            fetcher = SolutionFetcher(server)
            fb_res = await fetcher.dump_solutions_for_problem(
                contest,
                parse_contest_input("https://codeforces.com/gym/106733"),
                "A",
                fallback_dir,
                config=sol_cfg,
            )
            assert fb_res["counts"] == {"AC": 1, "WA": 1, "TLE": 1, "RE": 1}
            assert (fallback_dir / "solutions" / "WA" / "1002.py").is_file()
        finally:
            await ws.close()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            await session.close()


@pytest.mark.asyncio
async def test_solution_dumper_skips_na_sources_and_picks_next_valid(
    tmp_path: Path,
) -> None:
    # Mix of 10 RE candidates returning "N/A" (past old 6-try cap) before valid #3011 & #3012.
    re_rows = [
        {
            "id": 3000 + i,
            "problem": {"index": "A"},
            "verdict": "RUNTIME_ERROR",
            "programmingLanguage": "C++20 (GCC 13-64)",
            "author": {"members": [{"handle": f"u{i}"}]},
            "timeConsumedMillis": 15,
            "memoryConsumedBytes": 102400,
            "passedTestCount": 12 - (i // 3),
        }
        for i in range(1, 13)
    ]

    async def mock_handler(cmd: dict[str, Any]) -> dict[str, Any]:
        ep = cmd["endpoint"]
        if ep == "/api/contest.status":
            payload = {"status": "OK", "result": re_rows}
            return {
                "ok": True,
                "status": 200,
                "headers": {"content-type": "application/json"},
                "body": json.dumps(payload),
                "json": payload,
                "executed_in": "content_script",
            }
        if ep == "/data/submitSource":
            sub_id = int((cmd.get("data") or {}).get("submissionId"))
            src = "int main(){return *(volatile int*)0;}" if sub_id >= 3011 else "N/A"
            return {
                "ok": True,
                "status": 200,
                "json": {"source": src},
                "body": json.dumps({"source": src}),
                "executed_in": "content_script",
            }
        if "/submission/" in ep:
            return {
                "ok": True,
                "status": 200,
                "body": '<pre id="program-source-text">N/A</pre>',
                "executed_in": "content_script",
            }
        return {"ok": False, "status": 404, "body": "", "executed_in": "background"}

    # Pre-seed stale N/A solution & manifest on disk: cache must invalidate and re-dump.
    prob_dir = tmp_path / "106733" / "A"
    re_dir = prob_dir / "solutions" / "RE"
    re_dir.mkdir(parents=True, exist_ok=True)
    stale_na = re_dir / "999.cpp"
    stale_na.write_text("N/A\n", encoding="utf-8")
    (prob_dir / "problem.json").write_text('{"index": "A", "name": "Coffee"}', encoding="utf-8")
    (prob_dir / "solutions" / "manifest.json").write_text(
        json.dumps(
            {
                "contest_id": 106733,
                "counts": {"AC": 0, "WA": 0, "TLE": 0, "RE": 1},
                "solutions": [{"bucket": "RE", "file": "RE/999.cpp"}],
            }
        ),
        encoding="utf-8",
    )
    assert find_solutions_by_bucket(prob_dir, "RE") == []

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

            contest = DetectedContest(
                contest_id=106733,
                kind="gym",
                title="Test Gym",
                url="https://codeforces.com/gym/106733",
                base_path="/gym/106733",
                problems=[
                    DetectedProblem(
                        index="A",
                        name="Coffee",
                        url="https://codeforces.com/gym/106733/problem/A",
                        statement_html="<div>Coffee</div>",
                        statement_text="# A. Coffee\n",
                    )
                ],
            )
            sol_cfg = SolutionDumpConfig(
                ac_count=0,
                wa_count=0,
                tle_count=0,
                re_count=2,
                request_delay_s=0.0,
            )
            dumper = ContestDumper(server)
            step = make_dump_solutions_pipeline_step(server, config=sol_cfg)
            await dumper.dump_contest(
                contest,
                tmp_path,
                extra_steps=[step],
                download_attachments=False,
                download_images=False,
            )

            assert not stale_na.exists()
            assert (re_dir / "3011.cpp").is_file()
            assert (re_dir / "3012.cpp").is_file()
            assert "N/A" not in (re_dir / "3011.cpp").read_text(encoding="utf-8")
            valid_paths = find_solutions_by_bucket(prob_dir, "RE")
            assert [p.name for p in valid_paths] == ["3011.cpp", "3012.cpp"]
        finally:
            await ws.close()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            await session.close()
