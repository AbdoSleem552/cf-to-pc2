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


@pytest.mark.asyncio
async def test_group_contest_status_api_headers_html_pagination_and_cache_retry(
    tmp_path: Path,
) -> None:
    api_calls: list[dict[str, Any]] = []
    manager_enabled = False

    async def mock_handler(cmd: dict[str, Any]) -> dict[str, Any]:
        ep = cmd["endpoint"]
        if ep == "/api/contest.status":
            api_calls.append(cmd)
            if not manager_enabled:
                fail_payload = {
                    "status": "FAILED",
                    "comment": "contestId: Contest with id 658045 not found",
                }
                return {
                    "ok": False,
                    "status": 400,
                    "headers": {"content-type": "application/json"},
                    "body": json.dumps(fail_payload),
                    "json": fail_payload,
                    "executed_in": "background",
                }
            ok_payload = {
                "status": "OK",
                "result": [
                    {
                        "id": 9001,
                        "problem": {"index": "L"},
                        "verdict": "OK",
                        "programmingLanguage": "C++20 (GCC 13-64)",
                        "author": {"members": [{"handle": "mgr"}]},
                        "timeConsumedMillis": 31,
                        "memoryConsumedBytes": 102400,
                        "passedTestCount": 12,
                    }
                ],
            }
            # Simulate text body JSON without pre-parsed `.json`
            return {
                "ok": True,
                "status": 200,
                "headers": {"content-type": "text/plain"},
                "body": json.dumps(ok_payload),
                "json": None,
                "executed_in": "content_script",
            }
        if ep == "/group/uBT8fo9vzz/contest/658045/status":
            # Page 1 contains ONLY a CE row (not in VERDICT_TO_BUCKET); pagination must continue!
            html_p1 = """
            <table class="status-frame-datatable">
              <tr data-submission-id="7001">
                <td><a href="/group/uBT8fo9vzz/contest/658045/submission/7001">7001</a></td>
                <td>now</td><td><a href="/profile/u1">u1</a></td>
                <td><a href="/group/uBT8fo9vzz/contest/658045/problem/A">A</a></td>
                <td>GNU C++17</td>
                <td><span class="submissionVerdictWrapper" submissionverdict="COMPILATION_ERROR">Compilation error</span></td>
                <td>0 ms</td><td>0 KB</td>
              </tr>
            </table>
            """
            return {"ok": True, "status": 200, "body": html_p1, "executed_in": "content_script"}
        if ep == "/group/uBT8fo9vzz/contest/658045/status/page/2":
            html_p2 = """
            <table class="status-frame-datatable">
              <tr data-submission-id="7002">
                <td><a href="/group/uBT8fo9vzz/contest/658045/submission/7002">7002</a></td>
                <td>now</td><td><a href="/profile/u2">u2</a></td>
                <td><a href="/group/uBT8fo9vzz/contest/658045/problem/A">A</a></td>
                <td>GNU C++17</td>
                <td><span class="submissionVerdictWrapper" submissionverdict="OK">Accepted</span></td>
                <td>15 ms</td><td>100 KB</td>
              </tr>
            </table>
            """
            return {"ok": True, "status": 200, "body": html_p2, "executed_in": "content_script"}
        if ep == "/group/uBT8fo9vzz/data/submitSource":
            return {
                "ok": True,
                "status": 200,
                "json": {"source": "int main() { return 0; }\n"},
                "body": '{"source":"int main() { return 0; }\\n"}',
                "executed_in": "content_script",
            }
        return {"ok": False, "status": 404, "body": "", "executed_in": "content_script"}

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
                contest_id=658045,
                kind="group",
                group_id="uBT8fo9vzz",
                title="Maze Debugger Contest",
                url="https://codeforces.com/group/uBT8fo9vzz/contest/658045",
                base_path="/group/uBT8fo9vzz/contest/658045",
                problems=[
                    DetectedProblem(index="A", name="A", url="https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/A"),
                    DetectedProblem(index="L", name="L", url="https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/L"),
                ],
            )
            target = parse_contest_input("https://codeforces.com/group/uBT8fo9vzz/contest/658045")
            fetcher = SolutionFetcher(server)
            cfg = SolutionDumpConfig(ac_count=1, wa_count=0, tle_count=0, re_count=0, max_status_pages=2, request_delay_s=0.0)

            logs_a: list[str] = []
            res_a = await fetcher.dump_solutions_for_problem(
                contest, target, "A", tmp_path / "A", config=cfg, on_log=logs_a.append
            )
            assert res_a["counts"]["AC"] == 1
            assert (tmp_path / "A" / "solutions" / "AC" / "7002.cpp").is_file()
            assert any("manager access" in m for m in logs_a)
            assert any("expected v1.1.0" in m for m in logs_a)
            assert api_calls[0]["params"] == {"contestId": "658045", "from": "1", "count": "5000"}
            assert api_calls[0]["headers"]["Accept"] == "*/*"
            assert (
                api_calls[0]["headers"]["Referer"]
                == "https://codeforces.com/group/uBT8fo9vzz/contest/658045/standings/groupmates/true"
            )

            # Now user has manager session; dumping L must NOT be stuck on incomplete HTML cache for A!
            manager_enabled = True
            res_l = await fetcher.dump_solutions_for_problem(
                contest, target, "L", tmp_path / "L", config=cfg
            )
            assert len(api_calls) == 2
            assert res_l["counts"]["AC"] == 1
            assert (tmp_path / "L" / "solutions" / "AC" / "9001.cpp").is_file()

            # Cached full API pool satisfies subsequent problem checks without extra API calls,
            # while force_refresh=True hits /api/contest.status again.
            await fetcher.get_contest_candidates(contest, target, problem_index="L")
            assert len(api_calls) == 2
            await fetcher.get_contest_candidates(contest, target, problem_index="L", force_refresh=True)
            assert len(api_calls) == 3
        finally:
            await ws.close()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            await session.close()


@pytest.mark.asyncio
async def test_per_problem_status_html_fallback_and_runtime_skip_step(
    tmp_path: Path,
) -> None:
    requested_paths: list[str] = []
    submit_cmds: list[dict[str, Any]] = []

    async def mock_handler(cmd: dict[str, Any]) -> dict[str, Any]:
        ep = cmd["endpoint"]
        requested_paths.append(ep)
        if ep == "/api/contest.status":
            return {
                "ok": False,
                "status": 400,
                "json": {"status": "FAILED", "comment": "contestId: not found"},
                "body": '{"status":"FAILED"}',
                "executed_in": "content_script",
            }
        if ep == "/group/uBT8fo9vzz/contest/658045/status/L":
            html_l = """
            <table class="status-frame-datatable">
              <tr data-submission-id="8801">
                <td><a class="view-source" href="#">8801</a></td>
                <td>now</td><td><a href="/profile/mgr">mgr</a></td>
                <td><a href="/group/uBT8fo9vzz/contest/658045/problem/L">L</a></td>
                <td>C++23 (GCC 14-64)</td>
                <td><span class="submissionVerdictWrapper" submissionverdict="OK">Accepted</span></td>
                <td>15 ms</td><td>100 KB</td>
              </tr>
            </table>
            """
            return {"ok": True, "status": 200, "body": html_l, "executed_in": "content_script"}
        if ep == "/group/uBT8fo9vzz/data/submitSource":
            submit_cmds.append(cmd)
            return {
                "ok": True,
                "status": 200,
                "json": {"source": "int main() { return 0; }\n"},
                "body": '{"source":"int main() { return 0; }\\n"}',
                "executed_in": "content_script",
            }
        return {"ok": False, "status": 404, "body": "", "executed_in": "content_script"}

    async with CodeforcesBridgeServer(host="127.0.0.1", port=0) as server:
        session = aiohttp.ClientSession()
        ws = await session.ws_connect(server.ws_url)
        await ws.send_json({"type": "hello", "client": "mock-ext", "version": "1.1.0"})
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
                contest_id=658045,
                kind="group",
                group_id="uBT8fo9vzz",
                title="Maze Debugger Contest",
                url="https://codeforces.com/group/uBT8fo9vzz/contest/658045",
                base_path="/group/uBT8fo9vzz/contest/658045",
                problems=[
                    DetectedProblem(index="L", name="L", url="https://codeforces.com/group/uBT8fo9vzz/contest/658045/problem/L")
                ],
            )
            target = parse_contest_input("https://codeforces.com/group/uBT8fo9vzz/contest/658045")
            fetcher = SolutionFetcher(server)
            res = await fetcher.dump_solutions_for_problem(
                contest,
                target,
                "L",
                tmp_path / "L",
                config=SolutionDumpConfig(ac_count=1, wa_count=0, tle_count=0, re_count=0, request_delay_s=0.0),
            )
            assert res["counts"]["AC"] == 1
            assert (tmp_path / "L" / "solutions" / "AC" / "8801.cpp").is_file()
            assert "/group/uBT8fo9vzz/contest/658045/status/L" in requested_paths
            assert len(submit_cmds) == 1
            assert submit_cmds[0]["endpoint"] == "/group/uBT8fo9vzz/data/submitSource"
            assert submit_cmds[0]["include_csrf"] is True
            assert (
                submit_cmds[0]["headers"]["Referer"]
                == "https://codeforces.com/group/uBT8fo9vzz/contest/658045/status/L"
            )
            assert submit_cmds[0]["headers"]["X-Requested-With"] == "XMLHttpRequest"
        finally:
            await ws.close()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            await session.close()

    # AsyncBridgeRuntime.submit must route SkipStep to on_error cleanly instead of crashing futures.
    import time

    from python_app.app_state import AsyncBridgeRuntime
    from python_app.pipeline.models import SkipStep

    rt = AsyncBridgeRuntime("127.0.0.1", 0)
    rt.start()
    done_flag = [False]
    captured: list[Exception] = []

    async def _raise_skip() -> None:
        raise SkipStep("nothing to dump")

    try:
        rt.submit(
            _raise_skip(),
            lambda _r: done_flag.__setitem__(0, True),
            lambda exc: (captured.append(exc), done_flag.__setitem__(0, True)),
        )
        deadline = time.monotonic() + 3.0
        while not done_flag[0] and time.monotonic() < deadline:
            rt.drain_ui_events()
            await asyncio.sleep(0.02)
        assert done_flag[0] is True
        assert len(captured) == 1
        assert isinstance(captured[0], SkipStep)
    finally:
        rt.stop()


@pytest.mark.asyncio
async def test_setup_submission_filter_switches_verdicts_and_resets(tmp_path: Path) -> None:
    posted_filters: list[dict[str, Any]] = []

    def _status_html(rows: list[tuple[int, str, str, str]]) -> str:
        trs = []
        for sid, cf_verdict, verdict_text, lang in rows:
            trs.append(
                f'<tr data-submission-id="{sid}">'
                f'<td><a href="/group/Rilx5irOux/contest/720395/submission/{sid}">{sid}</a></td>'
                f"<td>now</td>"
                f'<td><a href="/profile/u">u</a></td>'
                f'<td><a href="/group/Rilx5irOux/contest/720395/problem/A">A - Prob</a></td>'
                f"<td>{lang}</td>"
                f'<td><span class="submissionVerdictWrapper" submissionverdict="{cf_verdict}">{verdict_text}</span></td>'
                f"<td>15 ms</td><td>100 KB</td></tr>"
            )
        return (
            '<form class="status-filter">'
            '<input type="hidden" name="csrf_token" value="tok123"/>'
            '<input type="hidden" name="_tta" value="270"/>'
            "</form>"
            '<table class="status-frame-datatable">'
            "<tr><th>#</th><th>When</th><th>Who</th><th>Problem</th><th>Lang</th><th>Verdict</th><th>Time</th><th>Memory</th></tr>"
            + "".join(trs)
            + "</table>"
        )

    async def mock_handler(cmd: dict[str, Any]) -> dict[str, Any]:
        ep = str(cmd.get("endpoint") or "")
        method = str(cmd.get("method") or "GET").upper()
        if ep == "/api/contest.status":
            return {"ok": False, "status": 403, "body": "", "executed_in": "background"}
        if ep == "/group/Rilx5irOux/contest/720395/status/A":
            if method == "GET":
                return {
                    "ok": True,
                    "status": 200,
                    "body": _status_html([]),
                    "executed_in": "content_script",
                }
            if method == "POST":
                data = dict(cmd.get("data") or {})
                posted_filters.append(data)
                verdict = str(data.get("verdictName") or "")
                if verdict == "OK":
                    body = _status_html([(7001, "OK", "Accepted", "GNU C++20")])
                elif verdict == "WRONG_ANSWER":
                    body = _status_html([(7002, "WRONG_ANSWER", "Wrong answer on test 2", "GNU C++20")])
                elif verdict == "TIME_LIMIT_EXCEEDED":
                    body = _status_html([(7003, "TIME_LIMIT_EXCEEDED", "Time limit exceeded on test 3", "Python 3")])
                else:
                    body = _status_html([])
                return {"ok": True, "status": 200, "body": body, "executed_in": "content_script"}
        if ep == "/group/Rilx5irOux/data/submitSource":
            sid = str((cmd.get("data") or {}).get("submissionId"))
            return {
                "ok": True,
                "status": 200,
                "json": {"source": f"// sol {sid}\nint main(){{return 0;}}\n"},
                "body": "{}",
                "executed_in": "content_script",
            }
        return {"ok": False, "status": 404, "body": "", "executed_in": "background"}

    async with CodeforcesBridgeServer(host="127.0.0.1", port=0) as server:
        session = aiohttp.ClientSession()
        ws = await session.ws_connect(server.ws_url)
        await ws.send_json({"type": "hello", "client": "mock-ext", "version": "1.1.0"})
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
            target = parse_contest_input("https://codeforces.com/group/Rilx5irOux/contest/720395/problem/A")
            contest = DetectedContest(
                contest_id=720395,
                kind="group",
                group_id="Rilx5irOux",
                title="Group 720395",
                url="https://codeforces.com/group/Rilx5irOux/contest/720395",
                base_path="/group/Rilx5irOux/contest/720395",
            )
            dumper = SolutionFetcher(server)
            prob_dir = tmp_path / "720395" / "A"
            res = await dumper.dump_solutions_for_problem(
                contest,
                target,
                "A",
                prob_dir,
                config=SolutionDumpConfig(
                    ac_count=1,
                    wa_count=1,
                    tle_count=1,
                    re_count=0,
                    max_status_pages=1,
                    request_delay_s=0.0,
                ),
            )
            assert res["counts"] == {"AC": 1, "WA": 1, "TLE": 1, "RE": 0}
            assert [p["verdictName"] for p in posted_filters] == [
                "OK",
                "WRONG_ANSWER",
                "TIME_LIMIT_EXCEEDED",
                "anyVerdict",
            ]
            assert all(p["action"] == "setupSubmissionFilter" for p in posted_filters)
            assert all(p["_tta"] == "270" for p in posted_filters)
            assert (prob_dir / "solutions" / "AC" / "7001.cpp").is_file()
            assert (prob_dir / "solutions" / "WA" / "7002.cpp").is_file()
            assert (prob_dir / "solutions" / "TLE" / "7003.py").is_file()
        finally:
            await ws.close()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            await session.close()


@pytest.mark.asyncio
async def test_solution_fetcher_paces_requests_and_retries_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from python_app.models import ExtensionResponse

    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr("python_app.solutions_dumper.asyncio.sleep", fake_sleep)

    class _FakeServer:
        def __init__(self) -> None:
            self.calls = 0

        async def request(self, endpoint: str, **_kwargs: Any) -> ExtensionResponse:
            self.calls += 1
            if self.calls == 2:
                return ExtensionResponse(
                    ok=False, status=429, status_text="Too Many Requests",
                    url=endpoint, redirected=False, headers={}, body="",
                    body_encoding="utf-8", json=None, executed_in="test", error=None,
                )
            return ExtensionResponse(
                ok=True, status=200, status_text="OK",
                url=endpoint, redirected=False, headers={}, body="ok",
                body_encoding="utf-8", json=None, executed_in="test", error=None,
            )

    fetcher = SolutionFetcher(_FakeServer())  # type: ignore[arg-type]
    fetcher._request_delay_s = 1.2

    r1 = await fetcher._request_with_backoff("GET", "/api/test1")
    r2 = await fetcher._request_with_backoff("GET", "/api/test2")
    assert r1.status == 200
    assert r2.status == 200
    # First request: no pre-delay; second request: ~1.2s pacing + 2.5s 429 backoff + ~1.2s pacing
    assert any(0.5 < d <= 1.25 for d in sleeps)
    assert 2.5 in sleeps

