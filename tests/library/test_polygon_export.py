from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from python_app.ai import generate_polygon_testlib_files_with_ai
from python_app.cli import build_parser
from python_app.cli import main as cli_main
from python_app.library import (
    PolygonError,
    api_signature,
    build_polygon_steps,
    canonical_string,
    export_problem_to_polygon_folder,
    load_polygon_folder,
    push_polygon_folder,
    signed_pairs,
    split_statement_markdown_for_polygon,
)


def test_polygon_api_signature_matches_official_vector() -> None:
    params = {
        "apiKey": "key",
        "time": "1700000000",
        "problemId": "42",
        "lang": "english",
    }
    canon = canonical_string("problem.saveStatement", params, "abcdef", "secret")
    assert (
        canon
        == "abcdef/problem.saveStatement?apiKey=key&lang=english&problemId=42&time=1700000000#secret"
    )
    sig, _ = api_signature("problem.saveStatement", params, "secret", rand="abcdef")
    assert sig == (
        "abcdef9cc228ec31db044da40066155e254b9d4904cdf2378bb8a3fc30397d561f9d5a"
        "ce9168b1aa28783ec78377f30fa97a494f94986a04e35d580794998d865fa119"
    )
    assert signed_pairs({"flag": True, "other": False}) == [
        ("flag", "true"),
        ("other", "false"),
    ]
    assert signed_pairs({"tag": ["OK", "MA"]}) == [("tag", "MA"), ("tag", "OK")]


def test_split_statement_markdown_for_polygon() -> None:
    md = (
        "# A. Sum Two\n\n"
        'Given **two** integers `a_1` and `b`, print "YES" - if $a_1 + b \\le 10^9$ (100% valid).\n\n'
        "## Input\n- First line - integer $a_1 \\le 10$ with \"quotes\" & 50% rate.\n"
        "- Second line: `b_2` value.\n\n"
        "## Output\nSingle integer.\n\n"
        "## Examples\n1 2 -> 3\n\n"
        "## Note\nUse 64-bit integers.\n"
    )
    parts = split_statement_markdown_for_polygon(md)
    assert r"\textbf{two}" in parts["legend"]
    assert r"\t{a\_1}" in parts["legend"]
    assert "``YES''" in parts["legend"]
    assert '"' not in parts["legend"]
    assert " --- " in parts["legend"]
    assert r"100\%" in parts["legend"]
    assert r"$a_1 + b \le 10^9$" in parts["legend"]
    # Input section has Polygon-compliant quotes, --- dash, escaped &, %, and itemize
    assert r"\begin{itemize}" in parts["input"]
    assert "``quotes''" in parts["input"]
    assert '"' not in parts["input"]
    assert " --- " in parts["input"]
    assert r"\&" in parts["input"]
    assert r"50\%" in parts["input"]
    assert "Single integer." in parts["output"]
    assert "64-bit" in parts["notes"]
    assert "1 2 -> 3" not in parts["output"]


def _seed_studio_problem(prob_dir: Path, *, ptype: str = "standard", eps: float | None = None) -> None:
    prob_dir.mkdir(parents=True, exist_ok=True)
    (prob_dir / "problem.json").write_text(
        json.dumps(
            {
                "index": "A",
                "name": "A Plus B",
                "time_limit": "1.5 seconds",
                "memory_limit": "512 megabytes",
                "input_output": "standard input / standard output",
                "tags": ["math", "implementation"],
            }
        ),
        encoding="utf-8",
    )
    (prob_dir / "problem_type.json").write_text(
        json.dumps(
            {
                "problem_type": ptype,
                "is_interactive": ptype == "interactive",
                "checker_type": "float_tolerance" if eps is not None else "exact_token",
                "float_epsilon": eps,
            }
        ),
        encoding="utf-8",
    )
    (prob_dir / "statement.md").write_text(
        "# A. A Plus B\nCompute a + b.\n\n## Input\nTwo ints.\n\n## Output\nSum.\n",
        encoding="utf-8",
    )
    (prob_dir / "samples").mkdir()
    (prob_dir / "samples" / "1.in").write_text("2 3\n", encoding="utf-8")
    (prob_dir / "samples" / "1.ans").write_text("5\n", encoding="utf-8")
    (prob_dir / "inputs").mkdir()
    # Duplicate of sample 1 should be deduplicated automatically
    (prob_dir / "inputs" / "01.in").write_text("2 3\n", encoding="utf-8")
    (prob_dir / "inputs" / "02.in").write_text("10 20\n", encoding="utf-8")
    (prob_dir / "solutions" / "AC").mkdir(parents=True)
    (prob_dir / "solutions" / "WA").mkdir(parents=True)
    (prob_dir / "solutions" / "TLE").mkdir(parents=True)
    (prob_dir / "solutions" / "AC" / "main.cpp").write_text(
        "#include <iostream>\nint main(){long long a,b;std::cin>>a>>b;std::cout<<a+b<<'\\n';}\n",
        encoding="utf-8",
    )
    (prob_dir / "solutions" / "AC" / "alt.py").write_text(
        "a, b = map(int, input().split()); print(a + b)\n", encoding="utf-8"
    )
    (prob_dir / "solutions" / "WA" / "bad.cpp").write_text(
        "#include <iostream>\nint main(){std::cout<<0<<'\\n';}\n", encoding="utf-8"
    )
    (prob_dir / "solutions" / "TLE" / "slow.cpp").write_text(
        "int main(){while(true){}}\n", encoding="utf-8"
    )


def test_export_problem_to_polygon_folder_and_cli_dry_run(tmp_path: Path) -> None:
    src = tmp_path / "A"
    _seed_studio_problem(src, ptype="float_tolerance", eps=1e-6)
    dest = tmp_path / "poly_A"

    res = export_problem_to_polygon_folder(src, dest)
    assert res["name"] == "a-plus-b"
    assert res["time_limit_ms"] == 1500
    assert res["memory_limit_mb"] == 512
    assert res["sample_count"] == 1
    assert res["test_count"] == 2  # 1 sample + 1 unique input (duplicate 01.in deduplicated)
    assert res["solution_count"] == 4
    assert res["checker"] == "std::rcmp6.cpp"

    cfg = json.loads((dest / "problem.json").read_text(encoding="utf-8"))
    assert cfg["inputFile"] == "stdin"
    assert cfg["outputFile"] == "stdout"
    assert cfg["tags"] == "math, implementation"
    assert [s["tag"] for s in cfg["solutions"]] == ["MA", "OK", "RJ", "RJ"]
    assert (dest / "statement" / "english" / "legend.tex").is_file()
    assert (dest / "statement" / "english" / "input.tex").is_file()
    assert (dest / "statement" / "english" / "output.tex").is_file()
    assert (dest / "tests" / "01.txt").read_text(encoding="utf-8") == "2 3\n"
    assert (dest / "tests" / "02.txt").read_text(encoding="utf-8") == "10 20\n"

    # CLI export-polygon --dry-run works cleanly with zero network/keys
    args = build_parser().parse_args(
        ["export-polygon", str(src), "--out", str(tmp_path / "cli_poly"), "--dry-run"]
    )
    assert args.command == "export-polygon"
    rc = cli_main(
        ["export-polygon", str(src), "--out", str(tmp_path / "cli_poly"), "--dry-run"]
    )
    assert rc == 0
    assert (tmp_path / "cli_poly" / "problem.json").is_file()


def test_push_polygon_folder_verifies_signatures_against_mock_http_server(
    tmp_path: Path,
) -> None:
    src = tmp_path / "A"
    _seed_studio_problem(src)
    dest = tmp_path / "poly_push"
    export_problem_to_polygon_folder(src, dest)

    api_key = "testkey"
    api_secret = "testsecret"
    received: list[tuple[str, dict[str, str]]] = []
    pkg_polls = [0]

    class _MockPolygonHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            method = self.path.lstrip("/").removeprefix("api/")
            length = int(self.headers.get("Content-Length") or 0)
            raw_body = self.rfile.read(length).decode("utf-8")
            pairs = urllib.parse.parse_qsl(raw_body, keep_blank_values=True)
            params = dict(pairs)
            got_sig = params.pop("apiSig", "")
            rand_prefix = got_sig[:6]
            expected_sig, _ = api_signature(method, params, api_secret, rand=rand_prefix)

            if params.get("apiKey") != api_key or got_sig != expected_sig:
                resp: dict[str, Any] = {"status": "FAILED", "comment": "wrong apiSig"}
            elif method == "problem.saveTest" and not str(params.get("testIndex") or "").strip():
                resp = {"status": "FAILED", "comment": "testIndex: Field should not be empty"}
            else:
                received.append((method, params))
                if method == "problem.create":
                    resp = {"status": "OK", "result": {"id": 98765, "name": params.get("name")}}
                elif method == "problem.buildPackage":
                    resp = {"status": "OK", "result": {"id": 55, "state": "PENDING"}}
                elif method == "problem.packages":
                    pkg_polls[0] += 1
                    state = "READY" if pkg_polls[0] >= 2 else "PENDING"
                    resp = {"status": "OK", "result": [{"id": 55, "state": state, "revision": 1}]}
                else:
                    resp = {"status": "OK", "result": None}

            body_bytes = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body_bytes)))
            self.end_headers()
            self.wfile.write(body_bytes)

    httpd = HTTPServer(("127.0.0.1", 0), _MockPolygonHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}/api/"
        progress_log: list[str] = []
        res = push_polygon_folder(
            dest,
            api_key=api_key,
            api_secret=api_secret,
            base_url=base_url,
            wait_for_build=True,
            pause=0.0,
            poll_interval=0.05,
            on_progress=lambda _p, msg: progress_log.append(msg),
        )
        assert res["problem_id"] == "98765"
        assert res["package"]["state"] == "READY"
        methods = [m for m, _p in received]
        assert methods[0] == "problem.create"
        assert "problem.updateInfo" in methods
        assert "problem.saveTags" in methods
        assert "problem.setChecker" in methods
        assert "problem.saveStatement" in methods
        assert methods.count("problem.saveTest") == 2
        assert methods.count("problem.saveSolution") == 4
        assert "problem.commitChanges" in methods
        assert "problem.buildPackage" in methods
        assert progress_log

        # Wrong secret must be rejected cleanly by PolygonError
        with pytest.raises(PolygonError, match="wrong apiSig"):
            push_polygon_folder(
                dest,
                api_key=api_key,
                api_secret="badsecret",
                base_url=base_url,
                pause=0.0,
            )

        # Interactive problem without C++ interactor.cpp commits cleanly & skips buildPackage
        int_src = tmp_path / "I"
        _seed_studio_problem(int_src, ptype="interactive")
        int_dest = tmp_path / "poly_int"
        export_problem_to_polygon_folder(int_src, int_dest)
        received.clear()
        int_res = push_polygon_folder(
            int_dest,
            api_key=api_key,
            api_secret=api_secret,
            base_url=base_url,
            pause=0.0,
        )
        int_methods = [m for m, _p in received]
        assert "problem.commitChanges" in int_methods
        assert "problem.buildPackage" not in int_methods
        assert "interactor.cpp" in int_res["package_skipped_reason"]

        # Interactive problem WITH polygon/validator.cpp + polygon/interactor.cpp uploads both & builds package!
        (int_src / "polygon").mkdir()
        (int_src / "polygon" / "validator.cpp").write_text(
            '#include "testlib.h"\nint main(int argc,char*argv[]){registerValidation(argc,argv);inf.readEof();}\n',
            encoding="utf-8",
        )
        (int_src / "polygon" / "interactor.cpp").write_text(
            '#include "testlib.h"\nint main(int argc,char*argv[]){registerInteraction(argc,argv);quitf(_ok,"ok");}\n',
            encoding="utf-8",
        )
        int_dest_full = tmp_path / "poly_int_full"
        export_problem_to_polygon_folder(int_src, int_dest_full)
        received.clear()
        int_full_res = push_polygon_folder(
            int_dest_full,
            api_key=api_key,
            api_secret=api_secret,
            base_url=base_url,
            pause=0.0,
        )
        full_methods = [m for m, _p in received]
        assert "problem.setValidator" in full_methods
        assert "problem.setInteractor" in full_methods
        assert "problem.buildPackage" in full_methods
        assert int_full_res["package_skipped_reason"] == ""
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.asyncio
async def test_generate_polygon_testlib_files_with_ai_saves_validator_and_interactor(
    tmp_path: Path,
) -> None:
    prob_dir = tmp_path / "IntProb"
    _seed_studio_problem(prob_dir, ptype="interactive")
    (prob_dir / "interactive").mkdir()
    (prob_dir / "interactive" / "validator.py").write_text("import sys; sys.exit(42)\n", encoding="utf-8")

    fake_reply = (
        "### `validator.cpp`\n```cpp\n"
        '#include "testlib.h"\n'
        "int main(int argc, char* argv[]) { registerValidation(argc, argv); inf.readEof(); }\n"
        "```\n\n"
        "### `interactor.cpp`\n```cpp\n"
        '#include "testlib.h"\n'
        'int main(int argc, char* argv[]) { registerInteraction(argc, argv); quitf(_ok, "ok"); }\n'
        "```\n"
    )
    with patch("python_app.ai.generation.run_prompt_with_agent", return_value=fake_reply) as mock_run:
        res = await generate_polygon_testlib_files_with_ai(prob_dir, model="mock-model")

    assert mock_run.await_count == 1
    assert mock_run.call_args.args[0] == "polygon_testlib"
    assert sorted(res["generated"]) == ["polygon/interactor.cpp", "polygon/validator.cpp"]
    assert (prob_dir / "polygon" / "validator.cpp").is_file()
    assert (prob_dir / "polygon" / "interactor.cpp").is_file()

    # Second call with force=False skips cleanly since files already exist
    with patch("python_app.ai.generation.run_prompt_with_agent") as mock_skip:
        res2 = await generate_polygon_testlib_files_with_ai(prob_dir)
    assert mock_skip.await_count == 0
    assert res2["skipped"] is True

    # ProblemDatabase preserves polygon/ C++ files when saving to library
    from python_app.bridge import CodeforcesBridgeServer
    from python_app.cf import SolutionDumpConfig, SolutionFetcher
    from python_app.library import ProblemDatabase
    from python_app.pipeline.cache import is_cached_step_valid, load_problem_step_cache
    from python_app.pipeline.models import DumpOptions
    from python_app.services import (
        PipelineRunConfig,
        build_pipeline_steps,
        build_single_step_spec,
    )

    db = ProblemDatabase(tmp_path / "problems_db")
    entry = db.add_from_problem_dir(prob_dir)
    db_dir = entry.entry_dir(db.db_dir)
    assert (db_dir / "polygon" / "validator.cpp").is_file()
    assert (db_dir / "polygon" / "interactor.cpp").is_file()

    # Step cache recognizes polygon_testlib as done & valid
    inferred = load_problem_step_cache(db_dir, None)
    assert inferred == {}  # no step_cache.json yet without prob
    assert is_cached_step_valid("polygon_testlib", "done", db_dir, None, DumpOptions()) is True  # type: ignore[arg-type]

    # build_pipeline_steps includes polygon_testlib right before finish
    server = CodeforcesBridgeServer(host="127.0.0.1", port=0)
    cfg = PipelineRunConfig(
        model_ref="mock-model",
        pc2_dir=None,
        max_ac=2,
        solution_config=SolutionDumpConfig(),
        solution_fetcher=SolutionFetcher(server),
        bridge_server=server,
    )
    cf_keys = [s.key for s in build_pipeline_steps(cfg, contest_kind="contest")]
    pdf_keys = [s.key for s in build_pipeline_steps(cfg, contest_kind="local_pdf")]
    assert cf_keys[-2:] == ["polygon_testlib", "finish"]
    assert pdf_keys[-2:] == ["polygon_testlib", "finish"]

    from python_app.cf import DetectedContest, DetectedProblem

    dummy_contest = DetectedContest(
        contest_id=1950,
        kind="contest",
        title="Demo",
        url="https://codeforces.com/contest/1950",
        base_path="/contest/1950",
        problems=[DetectedProblem(index="A", name="Demo", url="https://codeforces.com/contest/1950/problem/A")],
    )
    spec = build_single_step_spec(
        "polygon_testlib", contest=dummy_contest, index="A", cfg=cfg
    )
    assert spec is not None and spec.step_key == "polygon_testlib"


def test_controller_syncs_fresh_dumps_polygon_cpp_into_saved_db_entry(tmp_path: Path) -> None:
    from python_app.studio import StudioController

    dumps_dir = tmp_path / "dumps"
    dump_prob = dumps_dir / "628229" / "B"
    _seed_studio_problem(dump_prob, ptype="interactive")
    # Override problem.json with matching contest URL
    pj = json.loads((dump_prob / "problem.json").read_text(encoding="utf-8"))
    pj["index"] = "B"
    pj["name"] = "Permutation Secrets"
    pj["url"] = "https://codeforces.com/group/test/contest/628229/problem/B"
    (dump_prob / "problem.json").write_text(json.dumps(pj), encoding="utf-8")

    ctrl = StudioController(
        default_output_dir=dumps_dir,
        config_path=tmp_path / "config.json",
        start_server=False,
    )
    try:
        # 1) Problem saved to DB BEFORE Polygon Testlib step ran (no polygon/ yet!)
        entry = ctrl.problem_db.add_from_problem_dir(dump_prob)
        db_dir = entry.entry_dir(ctrl.problem_db.db_dir)
        assert not (db_dir / "polygon").exists()
        ctrl.db_selected_order = [entry.id]

        # 2) Later, Workbench generates dumps/628229/B/polygon/{validator,interactor}.cpp
        (dump_prob / "polygon").mkdir()
        (dump_prob / "polygon" / "validator.cpp").write_text(
            '#include "testlib.h"\nint main(int argc,char*argv[]){registerValidation(argc,argv);inf.readEof();}\n',
            encoding="utf-8",
        )
        (dump_prob / "polygon" / "interactor.cpp").write_text(
            '#include "testlib.h"\nint main(int argc,char*argv[]){registerInteraction(argc,argv);quitf(_ok,"ok");}\n',
            encoding="utf-8",
        )

        # 3) Resolving Polygon export targets auto-syncs polygon/*.cpp into the DB copy!
        targets = ctrl.resolve_polygon_target_dirs()
        assert len(targets) == 1
        assert (db_dir / "polygon" / "validator.cpp").is_file()
        assert (db_dir / "polygon" / "interactor.cpp").is_file()

        out_dir = tmp_path / "poly_out"
        export_problem_to_polygon_folder(targets[0][1], out_dir)
        cfg = json.loads((out_dir / "problem.json").read_text(encoding="utf-8"))
        roles = {s["role"]: s["name"] for s in cfg["sources"]}
        assert roles == {"validator": "validator.cpp", "interactor": "interactor.cpp"}
    finally:
        ctrl.stop()


def test_validator_tests_auto_generated_and_uploaded(tmp_path: Path) -> None:
    prob_dir = tmp_path / "prob"
    _seed_studio_problem(prob_dir, ptype="standard")
    (prob_dir / "polygon").mkdir()
    (prob_dir / "polygon" / "validator.cpp").write_text(
        '#include "testlib.h"\nint main(int argc,char*argv[]){registerValidation(argc,argv);inf.readEof();}\n',
        encoding="utf-8",
    )

    out_dir = tmp_path / "poly_out"
    res = export_problem_to_polygon_folder(prob_dir, out_dir)
    assert res["validator_test_count"] == 2

    cfg = load_polygon_folder(out_dir)
    assert len(cfg["validatorTests"]) == 2
    assert cfg["validatorTests"][0]["verdict"] == "VALID"
    assert cfg["validatorTests"][1]["verdict"] == "INVALID"

    steps = build_polygon_steps(cfg, out_dir, build_package=False)
    vt_steps = [s for s in steps if s.method == "problem.saveValidatorTest"]
    assert len(vt_steps) == 2
    assert vt_steps[0].params["testIndex"] == 1
    assert vt_steps[0].params["testVerdict"] == "VALID"
    assert vt_steps[0].params["checkExisting"] is False
    assert vt_steps[1].params["testIndex"] == 2
    assert vt_steps[1].params["testVerdict"] == "INVALID"
    assert "__INVALID_EXTRA_LINE__" in vt_steps[1].params["testInput"]
    assert vt_steps[1].params["checkExisting"] is False


def test_interactive_export_uses_secret_inputs_and_statement_transcripts(tmp_path: Path) -> None:
    prob_dir = tmp_path / "prob_inter"
    _seed_studio_problem(prob_dir, ptype="interactive")
    # Overwrite sample 1 with an interactive transcript that is NOT a valid secret input
    (prob_dir / "samples" / "1.in").write_text("1\n2\n0\n1\n", encoding="utf-8")
    (prob_dir / "samples" / "1.ans").write_text("? 1\n! 1\n", encoding="utf-8")
    # Overwrite inputs/ with real secret interactor inputs
    for f in (prob_dir / "inputs").glob("*.in"):
        f.unlink()
    (prob_dir / "inputs" / "01_min.in").write_text("1\n1\n1\n", encoding="utf-8")
    (prob_dir / "inputs" / "02_two.in").write_text("1\n2\n2 1\n", encoding="utf-8")

    (prob_dir / "polygon").mkdir()
    (prob_dir / "polygon" / "validator.cpp").write_text(
        '#include "testlib.h"\nint main(int argc,char*argv[]){registerValidation(argc,argv);inf.readEof();}\n',
        encoding="utf-8",
    )
    (prob_dir / "polygon" / "interactor.cpp").write_text(
        '#include "testlib.h"\nint main(int argc,char*argv[]){registerInteraction(argc,argv);quitf(_ok,"ok");}\n',
        encoding="utf-8",
    )

    out_dir = tmp_path / "poly_inter_out"
    res = export_problem_to_polygon_folder(prob_dir, out_dir)
    assert res["test_count"] == 2
    assert res["sample_count"] == 1

    cfg = load_polygon_folder(out_dir)
    steps = build_polygon_steps(cfg, out_dir, build_package=True)
    save_tests = [s for s in steps if s.method == "problem.saveTest"]
    assert len(save_tests) == 2
    # Test 1 has secret input from inputs/01_min.in, NOT the transcript
    assert save_tests[0].params["testInput"] == "1\n1\n1\n"
    assert save_tests[0].params["testUseInStatements"] is True
    assert save_tests[0].params["testInputForStatements"] == "1\n2\n0\n1\n"
    assert save_tests[0].params["testOutputForStatements"] == "? 1\n! 1\n"
    # Test 2 has secret input from inputs/02_two.in and no statement transcript
    assert save_tests[1].params["testInput"] == "1\n2\n2 1\n"
    assert "testInputForStatements" not in save_tests[1].params

    # Validator test 1 (VALID) must use the real secret input, NOT the transcript
    vt_steps = [s for s in steps if s.method == "problem.saveValidatorTest"]
    assert vt_steps[0].params["testInput"] == "1\n1\n1\n"


def test_polygon_testlib_prompt_requires_set_test_case() -> None:
    prompt_text = Path("prompts/polygon_testlib.md").read_text(encoding="utf-8")
    assert "setTestCase(tc)" in prompt_text
    assert "interactor doesn't call setTestCase()" in prompt_text


def test_split_statement_normalizes_cf_triple_dollar_math_and_lt_gt() -> None:
    md = (
        "# B. Permutation Secrets\n\n"
        "**Time Limit:** 4 seconds | **Memory Limit:** 256 megabytes | **I/O:** standard input / standard output\n\n"
        "Find $$$p$$$ of length $$$n$$$ with $$$i \\lt j$$$ and $$$a \\gt b$$$.\n"
        "Cost is $5 per query.\n\n"
        "$$$$$$\\sum_{i=1}^n p_i = \\frac{n(n+1)}{2}$$$$$$\n\n"
        "## Input\n"
        "Read $$$t$$$ $$$(1 \\le t \\le 1000)$$$.\n"
    )
    sections = split_statement_markdown_for_polygon(md)
    legend = sections["legend"]
    inp = sections["input"]

    assert "Time Limit:" not in legend
    assert "$$$" not in legend
    assert "$$$" not in inp
    assert r"\lt" not in legend
    assert r"\gt" not in legend
    assert "$p$" in legend
    assert "$i < j$" in legend
    assert "$a > b$" in legend
    assert r"\$5" in legend
    assert r"$$\sum_{i=1}^n p_i = \frac{n(n+1)}{2}$$" in legend
    assert "$t$ $(1 \\le t \\le 1000)$" in inp


@pytest.mark.parametrize("allow_delete", [True, False])
def test_push_existing_problem_clears_or_resolves_duplicate_test_collisions(
    tmp_path: Path, allow_delete: bool
) -> None:
    src = tmp_path / "prob_dup"
    _seed_studio_problem(src, ptype="standard")
    dest = tmp_path / "poly_dup"
    export_problem_to_polygon_folder(src, dest)

    api_key = "testkey"
    api_secret = "testsecret"

    stored_tests: dict[int, str] = {
        1: "old_transcript_1\n",
        2: "old_transcript_2\n",
        3: "2 3\n",  # coincides with new Test 1!
        4: "10 20\n",  # coincides with new Test 2!
    }
    calls: list[tuple[str, dict[str, str]]] = []

    class _CollisionHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            method = self.path.lstrip("/").removeprefix("api/")
            length = int(self.headers.get("Content-Length") or 0)
            raw_body = self.rfile.read(length).decode("utf-8")
            params = dict(urllib.parse.parse_qsl(raw_body, keep_blank_values=True))
            calls.append((method, params))
            resp: dict[str, Any]
            if method == "problem.tests":
                resp = {
                    "status": "OK",
                    "result": [{"index": i} for i in sorted(stored_tests)],
                }
            elif method == "problem.deleteTest":
                if allow_delete:
                    raw_idx = params.get("testIndices") or params.get("testIndex") or ""
                    for tok in str(raw_idx).split(","):
                        tok = tok.strip()
                        if tok.isdigit():
                            stored_tests.pop(int(tok), None)
                    resp = {"status": "OK", "result": None}
                else:
                    resp = {"status": "FAILED", "comment": "Some tests can not be deleted."}
            elif method == "problem.saveTest":
                idx = int(params["testIndex"])
                content = params["testInput"]
                dup = next(
                    (k for k, v in stored_tests.items() if k != idx and v == content),
                    None,
                )
                if dup is not None:
                    resp = {
                        "status": "FAILED",
                        "comment": f"testInput: Test coincides with test #{dup}.",
                    }
                else:
                    stored_tests[idx] = content
                    resp = {"status": "OK", "result": None}
            else:
                resp = {"status": "OK", "result": None}
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = HTTPServer(("127.0.0.1", 0), _CollisionHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        res = push_polygon_folder(
            dest,
            api_key=api_key,
            api_secret=api_secret,
            problem_id=424242,
            base_url=f"http://127.0.0.1:{port}/api/",
            build_package=False,
            pause=0.0,
        )
        assert res["problem_id"] == "424242"
        assert stored_tests[1] == "2 3\n"
        assert stored_tests[2] == "10 20\n"
        if allow_delete:
            assert set(stored_tests.keys()) == {1, 2}
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.parametrize("found_in_list", [True, False])
def test_push_refuses_to_overwrite_existing_problem_without_problem_id(
    tmp_path: Path, found_in_list: bool
) -> None:
    assert issubclass(PolygonError, RuntimeError)

    src = tmp_path / "prob_exists"
    _seed_studio_problem(src, ptype="standard")
    dest = tmp_path / "poly_exists"
    export_problem_to_polygon_folder(src, dest)

    seen_methods: list[str] = []

    class _ExistsHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            method = self.path.lstrip("/").removeprefix("api/")
            length = int(self.headers.get("Content-Length") or 0)
            _ = self.rfile.read(length)
            seen_methods.append(method)
            resp: dict[str, Any]
            if method == "problem.create":
                resp = {"status": "FAILED", "comment": "name: You already have such problem"}
            elif method == "problems.list":
                if found_in_list:
                    resp = {
                        "status": "OK",
                        "result": [{"id": 77701, "name": "a-plus-b", "deleted": False}],
                    }
                else:
                    resp = {"status": "OK", "result": []}
            else:
                resp = {"status": "OK", "result": None}
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = HTTPServer(("127.0.0.1", 0), _ExistsHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(PolygonError) as exc_info:
            push_polygon_folder(
                dest,
                api_key="testkey",
                api_secret="testsecret",
                base_url=f"http://127.0.0.1:{port}/api/",
                build_package=False,
                pause=0.0,
            )
        msg = str(exc_info.value)
        assert "already exists" in msg
        if found_in_list:
            assert "77701" in msg
        # Must NEVER modify or upload anything to the existing problem
        assert seen_methods == ["problem.create", "problems.list"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_export_view_polygon_custom_problem_name_input(
    studio_app: Any, tmp_path: Path
) -> None:
    import dearpygui.dearpygui as dpg

    prob_dir = tmp_path / "prob_custom"
    _seed_studio_problem(prob_dir, ptype="standard")
    entry = studio_app.ctrl.problem_db.add_from_problem_dir(prob_dir)
    studio_app.ctrl.db_selected_order = [entry.id]

    ev = studio_app.export_view
    ev.select_subtab("polygon")
    assert dpg.does_item_exist(ev.polygon_problem_name_input)

    out_dir = tmp_path / "custom_poly_out"
    dpg.set_value(ev.polygon_problem_name_input, "Permutation Secrets V2")
    dpg.set_value(ev.polygon_out_dir_input, str(out_dir))

    done_payload: list[Any] = []
    studio_app.ctrl.push_selected_to_polygon(
        dest_root=str(dpg.get_value(ev.polygon_out_dir_input) or ""),
        problem_name=str(dpg.get_value(ev.polygon_problem_name_input) or ""),
        dry_run=True,
        on_done=done_payload.append,
    )
    import time

    deadline = time.time() + 5.0
    while not done_payload and time.time() < deadline:
        studio_app.ctrl.poll_tick()
        time.sleep(0.02)

    assert done_payload
    cfg = json.loads((out_dir / "problem.json").read_text(encoding="utf-8"))
    assert cfg["name"] == "permutation-secrets-v2"
    assert cfg["displayName"] == "Permutation Secrets V2"
    assert dpg.does_item_exist(ev.polygon_grant_cf_chk)
    assert dpg.get_value(ev.polygon_grant_cf_chk) is True
    assert dpg.get_value(ev.polygon_grant_cf_level) == "READ"


@pytest.mark.parametrize("level", ["READ", "WRITE"])
def test_push_grants_codeforces_manager_access(tmp_path: Path, level: str) -> None:
    src = tmp_path / "prob_cf_mgr"
    _seed_studio_problem(src, ptype="standard")
    dest = tmp_path / "poly_cf_mgr"
    export_problem_to_polygon_folder(src, dest)

    access_calls: list[dict[str, str]] = []

    class _AccessHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            method = self.path.lstrip("/").removeprefix("api/")
            length = int(self.headers.get("Content-Length") or 0)
            raw_body = self.rfile.read(length).decode("utf-8")
            params = dict(urllib.parse.parse_qsl(raw_body, keep_blank_values=True))
            resp: dict[str, Any]
            if method == "problem.create":
                resp = {"status": "OK", "result": {"id": 91919, "name": params.get("name")}}
            elif method == "problem.setAccess":
                access_calls.append(params)
                resp = {"status": "OK", "result": None}
            else:
                resp = {"status": "OK", "result": None}
            body = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = HTTPServer(("127.0.0.1", 0), _AccessHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        res = push_polygon_folder(
            dest,
            api_key="testkey",
            api_secret="testsecret",
            base_url=f"http://127.0.0.1:{port}/api/",
            build_package=False,
            grant_codeforces=level,
            pause=0.0,
        )
        assert res["problem_id"] == "91919"
        assert len(access_calls) == 1
        assert access_calls[0]["login"] == "codeforces"
        assert access_calls[0]["accessType"] == level
        assert access_calls[0]["problemId"] == "91919"
    finally:
        httpd.shutdown()
        httpd.server_close()
