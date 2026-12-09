from __future__ import annotations

import gc
import json
import zlib
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from pc2_bridge import (
    PC2RunResult,
    SubmissionSpec,
    build_cdp,
    extension_to_pc2_language,
    run_communication_in_pc2,
    run_custom_checker_in_pc2,
)
from pc2_bridge.validator import (
    _compile_submission_for_local_exec,
    _run_communication_testcase,
    _run_custom_checker_testcase,
)
from python_app.ai_agent import (
    extract_local_pdf_text,
    extract_pdf_statement_with_ai,
    generate_communication_suite_with_ai,
    generate_custom_checker_suite_with_ai,
    generate_output_only_suite_with_ai,
    load_prompt,
    make_checker_setup_pipeline_step,
    make_comm_setup_pipeline_step,
    make_output_only_setup_pipeline_step,
    make_pdf_extract_pipeline_step,
)
from python_app.cf_parser import DetectedContest, DetectedProblem
from python_app.dpg_ui import DearPyGuiStudioApp, WorkflowNodeGraph
from python_app.dumper import (
    ContestDumper,
    DumpOptions,
    ProblemFlowState,
    StepRecord,
    load_problem_step_cache,
    resolve_active_branch,
)
from python_app.output_verifier import (
    make_checker_test_ac_pipeline_step,
    make_checker_test_wrong_pipeline_step,
    make_comm_test_ac_pipeline_step,
    make_comm_test_wrong_pipeline_step,
    make_finish_pipeline_step,
    make_output_only_test_ac_pipeline_step,
    make_output_only_test_wrong_pipeline_step,
)
from python_app.server import CodeforcesBridgeServer


def _write_fake_pdf(path: Path, body_text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = zlib.compress(f"BT ({body_text}) Tj ET".encode("latin-1"))
    raw = (
        b"%PDF-1.4\n1 0 obj\n<< /Length "
        + str(len(stream)).encode("ascii")
        + b" >>\nstream\n"
        + stream
        + b"\nendstream\nendobj\n%%EOF\n"
    )
    path.write_bytes(raw)


def test_prompts_exist_and_pdf_zlib_extraction(tmp_path: Path) -> None:
    for name in (
        "custom_checker",
        "communication_runner",
        "output_only",
        "extract_pdf_statement",
    ):
        txt = load_prompt(name)
        assert len(txt) > 80

    pdf_file = tmp_path / "attachments" / "statements.pdf"
    _write_fake_pdf(pdf_file, "Problem A Find any two numbers x y summing to n")
    extracted = extract_local_pdf_text(pdf_file)
    assert "Problem A" in extracted
    assert "summing to n" in extracted


def _install_local_scripted_pc2_double(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test double for `run_solutions_in_pc2`: builds real CDP+JAR and judges locally."""

    def _fake_run(
        testcases_dir: Path,
        submissions: list[SubmissionSpec],
        *,
        output_dir: Path | None = None,
        timeout_sec: int = 5,
        validator_path: Path | None = None,
        validation_mode: str = "custom",
        execution_mode: str = "custom_checker",
        cdp_output_dir: Path | None = None,
        log_ext: str = ".out",
        **_kwargs: Any,
    ) -> list[PC2RunResult]:
        assert validator_path is not None
        out_root = output_dir or (testcases_dir.parent / "pc2_out")
        out_root.mkdir(parents=True, exist_ok=True)
        if cdp_output_dir is not None:
            build_cdp(
                cdp_output_dir,
                testcases_dir,
                timeout_sec=timeout_sec,
                read_from_stdin=True,
                allow_missing_ans=True,
                interactive_validator=validator_path,
                validation_mode=validation_mode,
                execution_mode=execution_mode,
            )
        in_files = sorted(testcases_dir.glob("*.in"))
        clics_map = {
            "AC": "Yes",
            "WA": "wrong-answer",
            "TLE": "time-limit-exceeded",
            "RE": "run-time-error",
            "CE": "compilation-error",
            "JE": "judge-error",
        }
        runner_fn = (
            _run_communication_testcase
            if execution_mode == "communication"
            else _run_custom_checker_testcase
        )
        results: list[PC2RunResult] = []
        for idx, spec in enumerate(submissions, start=1):
            sol_dir = out_root / spec.path.stem
            sol_dir.mkdir(parents=True, exist_ok=True)
            lang = spec.language or extension_to_pc2_language(spec.path)
            build_dir = sol_dir / "_build"
            build_dir.mkdir(parents=True, exist_ok=True)
            cmd, compile_err = _compile_submission_for_local_exec(spec.path, lang, build_dir)
            outputs: dict[str, Path] = {}
            msgs: list[str] = []
            overall = "AC"
            if cmd is None:
                overall = "CE"
                msgs.append(compile_err)
            else:
                for in_f in in_files:
                    ans_f = in_f.with_suffix(".ans")
                    fb_dir = sol_dir / f"_fb_{in_f.stem}"
                    fb_dir.mkdir(parents=True, exist_ok=True)
                    st, msg, out_txt = runner_fn(
                        cmd,
                        validator_path,
                        in_f,
                        ans_f if ans_f.is_file() else in_f,
                        fb_dir,
                        cwd=sol_dir,
                        timeout_sec=timeout_sec,
                    )
                    log_path = sol_dir / f"{in_f.stem}{log_ext}"
                    log_path.write_text(out_txt, encoding="utf-8")
                    outputs[in_f.stem] = log_path
                    if msg:
                        msgs.append(f"[case {in_f.stem}] {msg}")
                    if st != "AC":
                        overall = st
                        break
            v_str = clics_map[overall]
            verdict_line = f"Run {idx} at 0 by team1 {v_str} custom {lang}"
            judge_msg = "\n".join(msgs)
            (sol_dir / "verdict.txt").write_text(verdict_line + "\n", encoding="utf-8")
            if judge_msg:
                (sol_dir / "judgemessage.txt").write_text(judge_msg + "\n", encoding="utf-8")
            results.append(
                PC2RunResult(
                    run_id=idx,
                    solution_path=spec.path,
                    language=lang,
                    verdict_line=verdict_line,
                    output_dir=sol_dir,
                    testcase_outputs=outputs,
                    judge_message=judge_msg,
                )
            )
        return results

    monkeypatch.setattr("pc2_bridge.runner.run_solutions_in_pc2", _fake_run)


def test_custom_checker_accepts_multiple_valid_ac_outputs_and_rejects_wrong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_local_scripted_pc2_double(monkeypatch)
    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir(parents=True)
    (inputs_dir / "01.in").write_text("10\n", encoding="utf-8")
    (inputs_dir / "02.in").write_text("25\n", encoding="utf-8")

    # Checker accepts ANY two integers (a, b) with a + b == n and 1 <= a, b
    checker = tmp_path / "checker.py"
    checker.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "n = int(Path(sys.argv[1]).read_text().strip())\n"
        "fb = Path(sys.argv[3]) / 'judgemessage.txt'\n"
        "tokens = sys.stdin.read().split()\n"
        "if len(tokens) != 2:\n"
        "    fb.write_text('expected 2 ints')\n"
        "    sys.exit(43)\n"
        "a, b = int(tokens[0]), int(tokens[1])\n"
        "if a < 1 or b < 1 or a + b != n:\n"
        "    fb.write_text(f'bad sum {a}+{b}!={n}')\n"
        "    sys.exit(43)\n"
        "fb.write_text('ok')\n"
        "sys.exit(42)\n",
        encoding="utf-8",
    )

    ac1 = tmp_path / "ac1.py"
    ac1.write_text("n = int(input()); print(1, n - 1)\n", encoding="utf-8")
    ac2 = tmp_path / "ac2.py"
    ac2.write_text("n = int(input()); print(2, n - 2)\n", encoding="utf-8")
    wa = tmp_path / "wa.py"
    wa.write_text("n = int(input()); print(1, n)\n", encoding="utf-8")

    cdp_dir = tmp_path / "cdp" / "config"
    results = run_custom_checker_in_pc2(
        inputs_dir,
        [SubmissionSpec(ac1), SubmissionSpec(ac2), SubmissionSpec(wa)],
        checker,
        output_dir=tmp_path / "out",
        cdp_dir=cdp_dir,
        timeout_sec=3,
    )
    assert "Yes" in results[0].verdict_line
    assert "Yes" in results[1].verdict_line
    assert "wrong-answer" in results[2].verdict_line
    problem_yaml = (cdp_dir / "custom" / "problem.yaml").read_text(encoding="utf-8")
    assert "validation: custom" in problem_yaml
    assert "custom interactive" not in problem_yaml
    assert (cdp_dir / "custom" / "output_validators" / "validator" / "pc2_judge_bridge.jar").is_file()


def test_communication_two_pass_harness_pc2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_local_scripted_pc2_double(monkeypatch)
    inputs_dir = tmp_path / "inputs"
    inputs_dir.mkdir(parents=True)
    (inputs_dir / "01.in").write_text("7\n", encoding="utf-8")

    harness = tmp_path / "harness.py"
    harness.write_text(
        "import json, os, subprocess, sys\n"
        "from pathlib import Path\n"
        "n = Path(sys.argv[1]).read_text().strip()\n"
        "fb = Path(sys.argv[3]) / 'judgemessage.txt'\n"
        "cmd = json.loads(os.environ['PC2_SUBMISSION_CMD'])\n"
        "cwd = os.environ['PC2_SUBMISSION_CWD']\n"
        "p1 = subprocess.run(cmd, cwd=cwd, input=f'encode {n}\\n', capture_output=True, text=True)\n"
        "msg = p1.stdout.strip()\n"
        "p2 = subprocess.run(cmd, cwd=cwd, input=f'decode {msg}\\n', capture_output=True, text=True)\n"
        "ans = p2.stdout.strip()\n"
        "print(f'pass1={msg} pass2={ans}')\n"
        "if ans == n:\n"
        "    fb.write_text('decoded ok'); sys.exit(42)\n"
        "fb.write_text(f'got {ans} expected {n}'); sys.exit(43)\n",
        encoding="utf-8",
    )

    ac = tmp_path / "ac_comm.py"
    ac.write_text(
        "phase, val = input().split()\n"
        "print(str(int(val) + 1) if phase == 'encode' else str(int(val) - 1))\n",
        encoding="utf-8",
    )
    wa = tmp_path / "wa_comm.py"
    wa.write_text("input(); print('999')\n", encoding="utf-8")

    cdp_dir = tmp_path / "comm_cdp" / "config"
    res = run_communication_in_pc2(
        inputs_dir,
        [SubmissionSpec(ac), SubmissionSpec(wa)],
        harness,
        output_dir=tmp_path / "comm_out",
        cdp_dir=cdp_dir,
        timeout_sec=3,
    )
    assert "Yes" in res[0].verdict_line
    assert "wrong-answer" in res[1].verdict_line
    assert (cdp_dir / "custom" / "output_validators" / "validator" / "pc2_judge_bridge.jar").is_file()


@pytest.mark.asyncio
async def test_pdf_extract_routes_to_custom_checker_with_cycle_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_local_scripted_pc2_double(monkeypatch)
    prob = DetectedProblem(
        index="A",
        name="PDF Multi Answer",
        url="https://codeforces.com/gym/500/problem/A",
    )
    contest = DetectedContest(500, "gym", None, "Gym 500", "", "", [prob])
    dumper = ContestDumper(CodeforcesBridgeServer())
    contest_dir = dumper.contest_output_dir(contest, tmp_path)
    prob_dir = contest_dir / "A"
    prob_dir.mkdir(parents=True)
    (prob_dir / "problem.json").write_text(json.dumps(prob.to_dict()), encoding="utf-8")
    (prob_dir / "problem_type.json").write_text(
        json.dumps({"problem_type": "pdf_only"}), encoding="utf-8"
    )
    _write_fake_pdf(contest_dir / "attachments" / "problems.pdf", "Print any pair a b summing to n")

    sol_ac = prob_dir / "solutions" / "AC"
    sol_wa = prob_dir / "solutions" / "WA"
    sol_ac.mkdir(parents=True)
    sol_wa.mkdir(parents=True)
    (sol_ac / "ac1.py").write_text("n = int(input()); print(1, n - 1)\n", encoding="utf-8")
    (sol_ac / "ac2.py").write_text("n = int(input()); print(2, n - 2)\n", encoding="utf-8")
    (sol_wa / "wa1.py").write_text("n = int(input()); print(0, n)\n", encoding="utf-8")

    pdf_ai_reply = json.dumps(
        {
            "problem_index": "A",
            "problem_name": "Split Sum",
            "time_limit": "1 second",
            "memory_limit": "256 megabytes",
            "statement_markdown": "# A. Split Sum\nPrint any two positive integers summing to n.",
            "samples": [{"input": "5\n", "output": "2 3\n"}],
            "problem_type": "custom_checker",
            "is_interactive": False,
            "checker_type": "any_valid_answer",
            "evidence": ["Print any two positive integers"],
        }
    )

    gen_py = (
        "import sys\nfrom pathlib import Path\n"
        "d = Path(sys.argv[1]); d.mkdir(parents=True, exist_ok=True)\n"
        "(d / '01.in').write_text('6\\n')\n"
    )
    loose_checker = (
        "import sys\nfrom pathlib import Path\n"
        "n = int(Path(sys.argv[1]).read_text().strip())\n"
        "a, b = map(int, sys.stdin.read().split())\n"
        "sys.exit(42 if a + b == n else 43)\n"
    )
    tight_checker = (
        "import sys\nfrom pathlib import Path\n"
        "n = int(Path(sys.argv[1]).read_text().strip())\n"
        "a, b = map(int, sys.stdin.read().split())\n"
        "sys.exit(42 if a >= 1 and b >= 1 and a + b == n else 43)\n"
    )

    with patch(
        "python_app.ai_agent.run_prompt_with_agent",
        new=AsyncMock(
            side_effect=[
                pdf_ai_reply,
                f"```python\n# file: generator.py\n{gen_py}```\n```python\n# file: checker.py\n{loose_checker}```",
                f"```python\n# file: generator.py\n{gen_py}```\n```python\n# file: checker.py\n{tight_checker}```",
            ]
        ),
    ):
        steps = [
            make_pdf_extract_pipeline_step(),
            make_checker_setup_pipeline_step(),
            make_checker_test_ac_pipeline_step(),
            make_checker_test_wrong_pipeline_step(),
            make_comm_setup_pipeline_step(),
            make_output_only_setup_pipeline_step(),
            make_finish_pipeline_step(),
        ]
        flow = dumper.build_initial_flows(
            contest, tmp_path, extra_steps=steps, options=DumpOptions(max_repair_cycles=1)
        )["A"]
        done = await dumper.run_problem_steps(
            contest,
            prob,
            flow,
            steps,
            contest_dir=contest_dir,
            options=DumpOptions(max_repair_cycles=1),
        )

    assert resolve_active_branch(prob_dir) == "custom_checker"
    assert (prob_dir / "statement.md").is_file()
    assert (prob_dir / "samples" / "sample_1.in").is_file()
    by_k = {s.key: s for s in done.steps}
    assert by_k["pdf_extract"].status == "done"
    assert by_k["comm_setup"].status == "skipped"
    assert by_k["output_only_setup"].status == "skipped"
    assert by_k["checker_setup"].visits == 2
    assert by_k["checker_test_ac"].status == "done"
    assert "0/1 Wrong" not in by_k["checker_test_wrong"].detail
    assert "1/1 Wrong rejected" in by_k["checker_test_wrong"].detail
    assert "custom_checker path" in by_k["finish"].detail

    cache = load_problem_step_cache(prob_dir, prob)
    assert cache["steps"]["checker_setup"]["status"] == "done"
    assert cache["steps"]["pdf_extract"]["status"] == "done"


@pytest.mark.asyncio
async def test_comm_and_output_only_ai_suite_generators(tmp_path: Path) -> None:
    p1 = tmp_path / "p_comm"
    p1.mkdir()
    (p1 / "problem.json").write_text(json.dumps({"index": "C"}), encoding="utf-8")
    (p1 / "statement.md").write_text("Two-pass comm task", encoding="utf-8")
    (p1 / "problem_type.json").write_text(
        json.dumps({"problem_type": "communication"}), encoding="utf-8"
    )

    p2 = tmp_path / "p_out"
    p2.mkdir()
    (p2 / "problem.json").write_text(json.dumps({"index": "D"}), encoding="utf-8")
    (p2 / "statement.md").write_text("Output only task", encoding="utf-8")
    (p2 / "problem_type.json").write_text(
        json.dumps({"problem_type": "output_only"}), encoding="utf-8"
    )

    p3 = tmp_path / "p_chk"
    p3.mkdir()
    (p3 / "problem.json").write_text(json.dumps({"index": "E"}), encoding="utf-8")
    (p3 / "statement.md").write_text("Any valid output", encoding="utf-8")
    (p3 / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard", "checker_type": "any_valid_answer"}),
        encoding="utf-8",
    )

    g_code = "import sys\nfrom pathlib import Path\nPath(sys.argv[1]).mkdir(exist_ok=True)\n(Path(sys.argv[1])/'01.in').write_text('1\\n')\n"
    h_code = "import sys\nsys.exit(42)\n"

    with patch(
        "python_app.ai_agent.run_prompt_with_agent",
        new=AsyncMock(
            return_value=f"```python\n# file: generator.py\n{g_code}```\n```python\n# file: harness.py\n{h_code}```"
        ),
    ):
        r1 = await generate_communication_suite_with_ai(p1)
        r2 = await generate_output_only_suite_with_ai(p2)
        r3 = await generate_custom_checker_suite_with_ai(p3)
        assert r1["count"] == 1
        assert (p1 / "communication" / "harness.py").is_file()
        assert r2["count"] == 1
        assert (p2 / "output_only" / "extractor.py").is_file()
        assert r3["count"] == 1
        assert (p3 / "custom_checker" / "checker.py").is_file()

    # Verify PDF extract helper directly when called
    pdf_prob = tmp_path / "p_pdf"
    pdf_prob.mkdir()
    (pdf_prob / "problem.json").write_text(json.dumps({"index": "P"}), encoding="utf-8")
    (pdf_prob / "problem_type.json").write_text(json.dumps({"problem_type": "pdf_only"}), encoding="utf-8")
    _write_fake_pdf(tmp_path / "attachments" / "main.pdf", "Sample PDF content")
    with patch(
        "python_app.ai_agent.run_prompt_with_agent",
        new=AsyncMock(
            return_value=json.dumps(
                {
                    "problem_index": "P",
                    "problem_name": "PDF Task",
                    "statement_markdown": "# P\nBody",
                    "samples": [{"input": "1\n", "output": "2\n"}],
                    "problem_type": "standard",
                }
            )
        ),
    ):
        out = await extract_pdf_statement_with_ai(pdf_prob)
        assert out["problem_type"] == "standard"
        assert resolve_active_branch(pdf_prob) == "standard"


def test_graph_canvas_renders_all_five_problem_type_lanes(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        prob = DetectedProblem(
            index="A",
            name="All Lanes",
            url="https://codeforces.com/contest/600/problem/A",
            statement_text="# A\nTest",
        )
        contest = DetectedContest(
            contest_id=600,
            kind="contest",
            title="Round 600",
            url="https://codeforces.com/contest/600",
            base_path="/contest/600",
            problems=[prob],
        )
        app.ctrl.apply_detected_contest(contest)
        app.ctrl.open_problem_in_workbench("A")

        nodes = app.workbench_view.graph.node_map()
        for expected_key in (
            "pdf_extract",
            "generate_tests",
            "checker_setup",
            "interactive_setup",
            "comm_setup",
            "output_only_setup",
            "finish",
        ):
            assert expected_key in nodes
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()


def test_multi_branch_steps_skip_and_cycle_cleanly() -> None:
    steps = [
        make_comm_setup_pipeline_step(),
        make_comm_test_ac_pipeline_step(),
        make_comm_test_wrong_pipeline_step(),
        make_output_only_test_ac_pipeline_step(),
        make_output_only_test_wrong_pipeline_step(),
        make_finish_pipeline_step(),
    ]
    assert {s.key for s in steps} == {
        "comm_setup",
        "comm_test_ac",
        "comm_test_wrong",
        "output_only_test_ac",
        "output_only_test_wrong",
        "finish",
    }
    _ = WorkflowNodeGraph, ProblemFlowState, StepRecord


def test_custom_checker_prompt_and_dual_script_extraction_variants(tmp_path: Path) -> None:
    from ai_bridge import (
        build_custom_checker_message,
        extract_two_python_scripts,
        load_prompt,
    )

    checker_prompt = load_prompt("custom_checker")
    assert "Do NOT write, create, or modify any files" in checker_prompt
    assert "# === FILE: generator.py ===" in checker_prompt
    assert "# === FILE: checker.py ===" in checker_prompt
    # Only the two template Python blocks should appear inside the prompt itself
    assert checker_prompt.count("```python") == 2

    prob_dir = tmp_path / "719" / "G"
    (prob_dir / "solutions" / "AC").mkdir(parents=True)
    (prob_dir / "statement.md").write_text("# G\nPrint any valid pair.\n", encoding="utf-8")
    (prob_dir / "solutions" / "AC" / "ac.cpp").write_text(
        "int main() { return 0; }\n", encoding="utf-8"
    )
    msg = build_custom_checker_message(prob_dir)
    assert "Strict Response Contract" in msg
    assert "Reference Accepted Submission (ac.cpp)" in msg

    gen_src = "import sys\nfrom pathlib import Path\nPath(sys.argv[1]).mkdir(exist_ok=True)\n"
    chk_src = "import sys\nsys.exit(42)\n"

    # Variant 1: labeled info strings + comment-only dummy snippet + text fence
    v1 = (
        "Usage:\n```text\npython checker.py in ans fb\n```\n"
        "```python\n# python checker.py <in> <ans> <fb>\n```\n"
        f"```python generator.py\n{gen_src}```\n"
        f"```python3 # file: checker.py\n{chk_src}```\n"
    )
    g1, c1 = extract_two_python_scripts(v1, primary_name="generator.py", judge_name="checker.py")
    assert "sys.argv[1]" in g1
    assert "sys.exit(42)" in c1

    # Variant 2: markdown headings above unnamed blocks without internal filename comments
    v2 = (
        "### checker.py\n```\nimport sys\nsys.exit(43 if False else 42)\n```\n\n"
        "### generator.py\n```python\nimport pathlib, sys\npathlib.Path(sys.argv[1]).mkdir(exist_ok=True)\n```\n"
    )
    g2, c2 = extract_two_python_scripts(v2, primary_name="generator.py", judge_name="checker.py")
    assert "pathlib.Path" in g2
    assert "43 if False else 42" in c2

    # Variant 3: single merged fenced block split by file marker
    v3 = f"```python\n# === FILE: generator.py ===\n{gen_src}\n# === FILE: checker.py ===\n{chk_src}\n```"
    g3, c3 = extract_two_python_scripts(v3, primary_name="generator.py", judge_name="checker.py")
    assert "sys.argv[1]" in g3
    assert "sys.exit(42)" in c3

    # Variant 4: JSON mapping filenames to valid Python code
    v4 = json.dumps({"generator.py": gen_src, "checker.py": chk_src})
    g4, c4 = extract_two_python_scripts(v4, primary_name="generator.py", judge_name="checker.py")
    assert "sys.argv[1]" in g4
    assert "sys.exit(42)" in c4
