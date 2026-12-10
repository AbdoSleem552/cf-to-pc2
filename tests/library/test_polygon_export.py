from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from python_app.cli import build_parser
from python_app.cli import main as cli_main
from python_app.library import (
    PolygonError,
    api_signature,
    canonical_string,
    export_problem_to_polygon_folder,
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
        "Given **two** integers `a` and `b`, compute $a + b$.\n\n"
        "## Input\nTwo integers $a, b$.\n\n"
        "## Output\nSingle integer.\n\n"
        "## Examples\n1 2 -> 3\n\n"
        "## Note\nUse 64-bit integers.\n"
    )
    parts = split_statement_markdown_for_polygon(md)
    assert r"\textbf{two}" in parts["legend"]
    assert r"\t{a}" in parts["legend"]
    assert "Two integers" in parts["input"]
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
    assert [s["tag"] for s in cfg["solutions"]] == ["MA", "OK", "WA", "TL"]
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
    finally:
        httpd.shutdown()
        httpd.server_close()
