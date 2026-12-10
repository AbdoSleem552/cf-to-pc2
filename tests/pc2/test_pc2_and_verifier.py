from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, Self

import pytest

from pc2_bridge import (
    SubmissionSpec,
    build_cdp,
    extension_to_pc2_language,
    resolve_pc2_dir,
    run_solutions_in_pc2,
)
from pc2_bridge.runner import save_run_outputs
from python_app.cf import DetectedProblem
from python_app.pipeline import (
    DumpOptions,
    ProblemFlowState,
    SkipStep,
    _is_cached_step_valid,
    load_problem_step_cache,
)
from python_app.verifier import (
    check_solutions_in_pc2_for_problem,
    classify_pc2_verdict,
    find_ac_solutions,
    find_solutions_by_bucket,
    make_check_re_pipeline_step,
    make_check_tle_pipeline_step,
    make_check_wa_pipeline_step,
    parse_epsilon,
    parse_time_limit_seconds,
    run_ac_solutions_in_pc2_for_problem,
    verify_ac_outputs_for_problem,
)


def _make_fake_pc2_dir(root: Path) -> Path:
    (root / "bin").mkdir(parents=True, exist_ok=True)
    (root / "bin" / "pc2server.bat").write_text("@echo off\n", encoding="utf-8")
    (root / "pc2v9.ini").write_text("[pc2]\n", encoding="utf-8")
    return root


def test_pc2_language_mapping_and_resolve_pc2_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert extension_to_pc2_language(Path("sol.cpp")) == "GNU C++"
    assert extension_to_pc2_language(Path("sol.cc")) == "GNU C++"
    assert extension_to_pc2_language(Path("sol.c")) == "GNU C"
    assert extension_to_pc2_language(Path("sol.py")) == "Python"
    assert extension_to_pc2_language(Path("Main.java")) == "Java"
    with pytest.raises(ValueError, match="Unsupported solution extension"):
        extension_to_pc2_language(Path("sol.rs"))

    pc2_a = _make_fake_pc2_dir(tmp_path / "pc2_cli")
    pc2_b = _make_fake_pc2_dir(tmp_path / "pc2_env")
    pc2_c = _make_fake_pc2_dir(tmp_path / "pc2_cfg")
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"pc2_dir": str(pc2_c)}), encoding="utf-8")

    monkeypatch.setenv("PC2_DIR", str(pc2_b))
    assert resolve_pc2_dir(pc2_a, config_path=cfg) == pc2_a.resolve()
    assert resolve_pc2_dir(None, config_path=cfg) == pc2_b.resolve()
    monkeypatch.delenv("PC2_DIR")
    assert resolve_pc2_dir(None, config_path=cfg) == pc2_c.resolve()

    with pytest.raises(FileNotFoundError, match="Invalid PC\\^2 directory"):
        resolve_pc2_dir(tmp_path / "missing_pc2", config_path=cfg)


def test_build_cdp_and_save_run_outputs_numeric_index(tmp_path: Path) -> None:
    tc_dir = tmp_path / "inputs"
    tc_dir.mkdir()
    for i in range(1, 12):
        (tc_dir / f"{i:02d}.in").write_text(f"{i}\n", encoding="utf-8")

    cdp_dir = tmp_path / "cdp"
    with pytest.raises(FileNotFoundError, match="Missing matching .ans"):
        build_cdp(cdp_dir, tc_dir, allow_missing_ans=False)

    in_files = build_cdp(cdp_dir, tc_dir, allow_missing_ans=True)
    assert len(in_files) == 11
    contest_yaml = (cdp_dir / "contest.yaml").read_text(encoding="utf-8")
    assert "'GNU C++'" in contest_yaml
    assert "'Python'" in contest_yaml
    assert (cdp_dir / "custom" / "data" / "secret" / "11.ans").is_file()

    # Simulate PC^2 execute dir with 0..10 outputs so 10 is mapped by integer index.
    work_dir = tmp_path / "work"
    exec_dir = work_dir / "executesite1judge1"
    exec_dir.mkdir(parents=True)
    for idx in range(11):
        (exec_dir / f"teamoutput.{idx}.txt").write_text(
            f"out_{idx + 1}\n", encoding="utf-8"
        )
    (exec_dir / "cstderr.pc2").write_text("bad syntax", encoding="utf-8")

    out_dir = tmp_path / "ac_outputs"
    run_out_dir, mapped, compile_err = save_run_outputs(
        work_dir,
        out_dir,
        run_id=1,
        solution_path=tmp_path / "400523853.cpp",
        verdict_line="Run 1 at 0 by team1 Compilation Error custom GNU C++",
        in_files=in_files,
    )
    assert compile_err == "bad syntax"
    assert len(mapped) == 11
    assert mapped["11"].read_text(encoding="utf-8") == "out_11\n"
    assert (run_out_dir / "11.out").read_text(encoding="utf-8") == "out_11\n"


def test_run_solutions_in_pc2_mocked_sequential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pc2_bridge.runner as runner_mod

    pc2_root = _make_fake_pc2_dir(tmp_path / "pc2")
    tc_dir = tmp_path / "inputs"
    tc_dir.mkdir()
    (tc_dir / "01.in").write_text("2 3\n", encoding="utf-8")
    (tc_dir / "02.in").write_text("5 7\n", encoding="utf-8")

    sol1 = tmp_path / "s1.cpp"
    sol2 = tmp_path / "s2.py"
    sol1.write_text("int main(){}", encoding="utf-8")
    sol2.write_text("print(0)", encoding="utf-8")

    class _FakeProc:
        def poll(self) -> int:
            return 0

    work_dirs: list[Path] = []
    submitted_counter = [0]

    monkeypatch.setattr(runner_mod.subprocess, "Popen", lambda *a, **kw: _FakeProc())
    monkeypatch.setattr(runner_mod, "run_cmd", lambda *a, **kw: None)
    monkeypatch.setattr(runner_mod, "wait_for_server", lambda *a, **kw: None)
    monkeypatch.setattr(runner_mod.time, "sleep", lambda *_a: None)

    def _fake_submit(
        _pc2_bin: Path,
        work_dir: Path,
        solution_path: Path,
        problem_letter: str = "A",
        language: str | None = None,
    ) -> int:
        work_dirs.append(work_dir)
        submitted_counter[0] += 1
        exec_dir = work_dir / "executesite1judge1"
        exec_dir.mkdir(parents=True, exist_ok=True)
        # Ensure previous run artifacts were cleared before submit.
        assert not (exec_dir / "teamoutput.0.txt").exists()
        val_offset = 10 if solution_path.stem == "s2" else 0
        (exec_dir / "teamoutput.0.txt").write_text(
            f"{5 + val_offset}\n", encoding="utf-8"
        )
        (exec_dir / "teamoutput.1.txt").write_text(
            f"{12 + val_offset}\n", encoding="utf-8"
        )
        return submitted_counter[0]

    monkeypatch.setattr(runner_mod, "submit_solution", _fake_submit)
    monkeypatch.setattr(
        runner_mod,
        "wait_for_verdicts",
        lambda _b, _w, rids, max_wait_sec=90: {
            rid: f"Run {rid} at 1 by team1 Yes custom" for rid in rids
        },
    )

    out_dir = tmp_path / "captured"
    logs: list[str] = []
    results = run_solutions_in_pc2(
        tc_dir,
        [SubmissionSpec(path=sol1), SubmissionSpec(path=sol2)],
        output_dir=out_dir,
        pc2_dir=pc2_root,
        on_log=logs.append,
    )

    assert len(results) == 2
    assert results[0].language == "GNU C++"
    assert results[1].language == "Python"
    assert results[0].testcase_outputs["01"].read_text(encoding="utf-8") == "5\n"
    assert results[1].testcase_outputs["02"].read_text(encoding="utf-8") == "22\n"
    assert work_dirs and not work_dirs[0].exists()
    assert any("Run #1 (s1.cpp)" in line for line in logs)


def test_parse_epsilon_and_find_ac_solutions(tmp_path: Path) -> None:
    assert parse_epsilon(1e-6) == pytest.approx(1e-6)
    assert parse_epsilon("10^{-9}") == pytest.approx(1e-9)
    assert parse_epsilon("10^-4") == pytest.approx(1e-4)
    assert parse_epsilon("error does not exceed 0.0001") == pytest.approx(1e-4)
    assert parse_epsilon(None) is None

    ac_dir = tmp_path / "solutions" / "AC"
    ac_dir.mkdir(parents=True)
    for idx in range(1, 6):
        (ac_dir / f"ac{idx}.cpp").write_text("// cpp", encoding="utf-8")
    (ac_dir / "ignored.txt").write_text("not code", encoding="utf-8")

    # Manifest order should win, and cap at 4.
    (tmp_path / "solutions" / "manifest.json").write_text(
        json.dumps(
            {
                "solutions": [
                    {"bucket": "AC", "file": "AC/ac5.cpp"},
                    {"bucket": "WA", "file": "WA/wa1.cpp"},
                    {"bucket": "AC", "file": "AC/ac2.cpp"},
                ]
            }
        ),
        encoding="utf-8",
    )

    picked = find_ac_solutions(tmp_path, max_solutions=4)
    assert [p.name for p in picked] == ["ac5.cpp", "ac2.cpp", "ac1.cpp", "ac3.cpp"]
    assert len(find_ac_solutions(tmp_path, max_solutions=10)) == 4


@pytest.mark.asyncio
async def test_run_ac_for_problem_writes_summary_and_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prob_dir = tmp_path / "prob_A"
    prob_dir.mkdir()
    with pytest.raises(SkipStep, match="No generated inputs"):
        await run_ac_solutions_in_pc2_for_problem(prob_dir)

    inputs_dir = prob_dir / "inputs"
    inputs_dir.mkdir()
    (inputs_dir / "01.in").write_text("1\n", encoding="utf-8")
    with pytest.raises(SkipStep, match="No runnable AC solutions"):
        await run_ac_solutions_in_pc2_for_problem(prob_dir)

    ac_dir = prob_dir / "solutions" / "AC"
    ac_dir.mkdir(parents=True)
    s1 = ac_dir / "sol1.cpp"
    s2 = ac_dir / "sol2.py"
    s1.write_text("int main(){}", encoding="utf-8")
    s2.write_text("print(1)", encoding="utf-8")

    def _fake_pc2_runner(
        testcases_dir: Path,
        submissions: list[SubmissionSpec],
        *,
        output_dir: Path | None = None,
        **_kwargs: Any,
    ) -> list[Any]:
        from pc2_bridge import PC2RunResult

        assert testcases_dir == inputs_dir
        assert output_dir == prob_dir / "ac_outputs"
        res: list[PC2RunResult] = []
        for idx, spec in enumerate(submissions, start=1):
            sol_dir = output_dir / spec.path.stem
            sol_dir.mkdir(parents=True, exist_ok=True)
            out_file = sol_dir / "01.out"
            out_file.write_text("42\n", encoding="utf-8")
            res.append(
                PC2RunResult(
                    run_id=idx,
                    solution_path=spec.path,
                    language=spec.language or "GNU C++",
                    verdict_line=f"Run {idx} Yes",
                    output_dir=sol_dir,
                    testcase_outputs={"01": out_file},
                )
            )
        return res

    import python_app.verifier.pc2_checks as ov_mod

    monkeypatch.setattr(ov_mod, "run_solutions_in_pc2", _fake_pc2_runner)
    res = await run_ac_solutions_in_pc2_for_problem(prob_dir, max_ac=2)
    assert res["ac_count"] == 2
    assert (prob_dir / "ac_outputs" / "summary.json").is_file()

    # Check disk cache inference recognizes run_ac_pc2
    prob = DetectedProblem(index="A", name="Test", url="https://codeforces.com/contest/1/problem/A")
    inferred = load_problem_step_cache(prob_dir, prob=prob)
    assert inferred["steps"]["run_ac_pc2"]["status"] == "done"
    assert _is_cached_step_valid("run_ac_pc2", "done", prob_dir, prob, DumpOptions())


def test_verify_outputs_standard_match_and_mismatch(tmp_path: Path) -> None:
    prob_dir = tmp_path / "std_prob"
    inputs_dir = prob_dir / "inputs"
    inputs_dir.mkdir(parents=True)
    (inputs_dir / "01.in").write_text("1\n", encoding="utf-8")
    (inputs_dir / "02.in").write_text("2\n", encoding="utf-8")
    (prob_dir / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard", "checker_type": "exact"}),
        encoding="utf-8",
    )

    for sol_stem, out1, out2 in (
        ("sol1", "YES\n", "10\n"),
        ("sol2", "YES\n", "10\n"),
        ("sol3", "YES\n", "999\n"),
    ):
        d = prob_dir / "ac_outputs" / sol_stem
        d.mkdir(parents=True)
        (d / "01.out").write_text(out1, encoding="utf-8")
        (d / "02.out").write_text(out2, encoding="utf-8")

    warns: list[str] = []
    report = verify_ac_outputs_for_problem(prob_dir, on_warning=warns.append)
    assert report["matched_tests"] == 1
    assert report["total_tests"] == 2
    assert report["warning_count"] == 1
    assert len(warns) == 1
    assert "sol3" in warns[0]
    assert "999" in warns[0]
    # Majority ("10") should be saved as canonical answer in both outputs/ and inputs/
    assert (prob_dir / "outputs" / "01.ans").read_text(encoding="utf-8") == "YES\n"
    assert (prob_dir / "outputs" / "02.ans").read_text(encoding="utf-8") == "10\n"
    assert (prob_dir / "inputs" / "02.ans").read_text(encoding="utf-8") == "10\n"

    # Cache check on verify_outputs
    prob = DetectedProblem(index="A", name="Std", url="https://codeforces.com/contest/1/problem/A")
    inferred = load_problem_step_cache(prob_dir, prob=prob)
    assert inferred["steps"]["verify_outputs"]["status"] == "done"
    assert "1 warning(s)" in inferred["steps"]["verify_outputs"]["detail"]
    assert _is_cached_step_valid("verify_outputs", "done", prob_dir, prob, DumpOptions())


def test_verify_outputs_float_averaging_and_eps_warning(tmp_path: Path) -> None:
    prob_dir = tmp_path / "float_prob"
    inputs_dir = prob_dir / "inputs"
    inputs_dir.mkdir(parents=True)
    (inputs_dir / "01.in").write_text("a\n", encoding="utf-8")
    (inputs_dir / "02.in").write_text("b\n", encoding="utf-8")
    (prob_dir / "problem_type.json").write_text(
        json.dumps(
            {
                "problem_type": "float_tolerance",
                "checker_type": "float_tolerance",
                "float_epsilon": "10^{-6}",
            }
        ),
        encoding="utf-8",
    )

    # Test 01: tiny diffs well below 1e-6 -> averaged cleanly with no warnings.
    # Test 02: sol3 differs by ~0.005 > 1e-6 -> averaged and warning emitted with sol3 output.
    for sol_stem, out1, out2 in (
        ("sol1", "1.0000001\n", "2.0000000\n"),
        ("sol2", "1.0000003\n", "2.0000000\n"),
        ("sol3", "1.0000002\n", "2.0050000\n"),
    ):
        d = prob_dir / "ac_outputs" / sol_stem
        d.mkdir(parents=True)
        (d / "01.out").write_text(out1, encoding="utf-8")
        (d / "02.out").write_text(out2, encoding="utf-8")

    warns: list[str] = []
    report = verify_ac_outputs_for_problem(prob_dir, on_warning=warns.append)
    assert report["mode"] == "float_tolerance"
    assert report["eps"] == pytest.approx(1e-6)
    assert report["matched_tests"] == 1
    assert report["warning_count"] == 1
    assert len(warns) == 1
    assert "sol3" in warns[0]
    assert "2.0050000" in warns[0]

    ans1 = float((prob_dir / "outputs" / "01.ans").read_text(encoding="utf-8").strip())
    assert ans1 == pytest.approx(1.0000002, rel=1e-12)
    ans2 = float((prob_dir / "outputs" / "02.ans").read_text(encoding="utf-8").strip())
    expected_avg2 = (2.0 + 2.0 + 2.005) / 3.0
    assert ans2 == pytest.approx(expected_avg2, rel=1e-12)
    assert (prob_dir / "verification_report.json").is_file()


@pytest.mark.asyncio
async def test_pipeline_step_wrappers_verify_outputs_with_warning_chat(
    tmp_path: Path,
) -> None:
    from python_app.verifier import make_verify_outputs_pipeline_step

    prob_dir = tmp_path / "pipe_prob"
    inputs_dir = prob_dir / "inputs"
    inputs_dir.mkdir(parents=True)
    (inputs_dir / "01.in").write_text("1\n", encoding="utf-8")
    (prob_dir / "statement.md").write_text(
        "Print answer with absolute or relative error not exceeding 10^{-6}.",
        encoding="utf-8",
    )
    for sol_stem, out_val in (("ac1", "10.0\n"), ("ac2", "10.5\n")):
        d = prob_dir / "ac_outputs" / sol_stem
        d.mkdir(parents=True)
        (d / "01.out").write_text(out_val, encoding="utf-8")

    prob = DetectedProblem(
        index="A", name="Float Fallback", url="https://codeforces.com/contest/1/problem/A"
    )
    flow = ProblemFlowState(index="A", output_dir=prob_dir)
    chat_events: list[tuple[str, str]] = []

    class _DummyCtx:
        def __init__(self) -> None:
            self.problem = prob
            self.problem_dir = prob_dir
            self.flow = flow

        def emit_chat(
            self, role: str, text: str, *, step_label: str = "", force_emit: bool = False
        ) -> None:
            _ = (step_label, force_emit)
            chat_events.append((role, text))

    step = make_verify_outputs_pipeline_step()
    summary = await step.handler(_DummyCtx())  # type: ignore[arg-type]
    assert "warning(s)" in summary
    assert any(role == "retry" and "ac2" in msg for role, msg in chat_events)
    assert "verification_report.json" in flow.saved_files


def test_gui_includes_pc2_and_verify_pipeline_steps_when_enabled(tmp_path: Path) -> None:
    import gc

    from python_app.services import build_pipeline_steps
    from python_app.ui import DearPyGuiStudioApp

    app = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        all_keys = [s.key for s in build_pipeline_steps(app.ctrl.pipeline_run_config())]
        for expected in (
            "run_ac_pc2",
            "verify_outputs",
            "check_wa",
            "check_tle",
            "check_re",
        ):
            assert expected in all_keys

        c = app.ctrl.config
        c.enable_ai_detect_type = False
        c.enable_pdf_extract = False
        c.enable_dump_solutions = False
        c.enable_ai_generate_tests = False
        c.enable_custom_checker_pipeline = False
        c.enable_interactive_pipeline = False
        c.enable_communication_pipeline = False
        c.enable_output_only_pipeline = False
        c.enable_polygon_testlib = False
        keys = [s.key for s in build_pipeline_steps(app.ctrl.pipeline_run_config())]
        assert keys == [
            "run_ac_pc2",
            "verify_outputs",
            "check_wa",
            "check_tle",
            "check_re",
        ]
    finally:
        app.close()
        gc.collect()


def test_classify_pc2_verdict_and_time_limit_parsing(tmp_path: Path) -> None:
    assert classify_pc2_verdict("Run 1 at 0 by team1 Yes custom Python") == "AC"
    assert classify_pc2_verdict("Run 2 at 0 by team1 Wrong Answer custom Python") == "WA"
    assert (
        classify_pc2_verdict("Run 2 at 0 by team1 No - Time Limit Exceeded custom GNU C++")
        == "TLE"
    )
    assert (
        classify_pc2_verdict("Run 3 at 0 by team1 No - Run-time Error custom GNU C++")
        == "RE"
    )
    assert (
        classify_pc2_verdict("Run 4 at 0 by team1 Compilation Error custom GNU C++")
        == "CE"
    )

    (tmp_path / "problem.json").write_text(
        json.dumps({"time_limit": "1 second"}), encoding="utf-8"
    )
    assert parse_time_limit_seconds(tmp_path, add_margin=True) == 2
    assert parse_time_limit_seconds(tmp_path, add_margin=False) == 1

    (tmp_path / "problem.json").write_text(
        json.dumps({"time_limit": "500 milliseconds"}), encoding="utf-8"
    )
    assert parse_time_limit_seconds(tmp_path, add_margin=True) == 2
    assert parse_time_limit_seconds(tmp_path, add_margin=False) == 1


@pytest.mark.asyncio
async def test_check_wa_tle_re_solutions_verdicts_warnings_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import python_app.verifier.pc2_checks as ov_mod
    from pc2_bridge import PC2RunResult

    prob_dir = tmp_path / "check_prob"
    inputs_dir = prob_dir / "inputs"
    inputs_dir.mkdir(parents=True)
    (inputs_dir / "01.in").write_text("2 3\n", encoding="utf-8")
    (prob_dir / "problem.json").write_text(
        json.dumps({"time_limit": "1 second"}), encoding="utf-8"
    )

    for bucket, stems in (
        ("WA", ("wa_good.cpp", "wa_runtime.cpp", "wa_escapes.cpp")),
        ("TLE", ("tle_hits.cpp", "tle_fast.cpp")),
        ("RE", ("re_crashes.cpp", "re_wrong.cpp", "re_ce.cpp")),
    ):
        b_dir = prob_dir / "solutions" / bucket
        b_dir.mkdir(parents=True)
        for name in stems:
            (b_dir / name).write_text("int main(){}", encoding="utf-8")

    assert len(find_solutions_by_bucket(prob_dir, "WA")) == 3

    # WA must skip if .ans is missing, while TLE/RE still run without .ans.
    with pytest.raises(SkipStep, match=r"Missing matching \.ans"):
        await check_solutions_in_pc2_for_problem(prob_dir, "WA")

    (inputs_dir / "01.ans").write_text("5\n", encoding="utf-8")

    verdicts_by_name = {
        "wa_good.cpp": "Run 1 at 0 by team1 Wrong Answer custom GNU C++",
        "wa_runtime.cpp": "Run 2 at 0 by team1 No - Run-time Error custom GNU C++",
        "wa_escapes.cpp": "Run 3 at 0 by team1 Yes custom GNU C++",
        "tle_hits.cpp": "Run 4 at 0 by team1 No - Time Limit Exceeded custom GNU C++",
        "tle_fast.cpp": "Run 5 at 0 by team1 Yes custom GNU C++",
        "re_crashes.cpp": "Run 6 at 0 by team1 No - Run-time Error custom GNU C++",
        "re_wrong.cpp": "Run 7 at 0 by team1 Wrong Answer custom GNU C++",
        "re_ce.cpp": "Run 8 at 0 by team1 Compilation Error custom GNU C++",
    }
    recorded_timeouts: list[tuple[str, int, bool]] = []

    def _fake_pc2_runner(
        testcases_dir: Path,
        submissions: list[SubmissionSpec],
        *,
        output_dir: Path | None = None,
        timeout_sec: int = 5,
        allow_missing_ans: bool = True,
        **_kwargs: Any,
    ) -> list[PC2RunResult]:
        _ = testcases_dir
        assert output_dir is not None
        recorded_timeouts.append((output_dir.name, timeout_sec, allow_missing_ans))
        out: list[PC2RunResult] = []
        for idx, spec in enumerate(submissions, start=1):
            sol_dir = output_dir / spec.path.stem
            sol_dir.mkdir(parents=True, exist_ok=True)
            v_line = verdicts_by_name[spec.path.name]
            (sol_dir / "verdict.txt").write_text(v_line + "\n", encoding="utf-8")
            out_file = sol_dir / "01.out"
            out_file.write_text("0\n", encoding="utf-8")
            out.append(
                PC2RunResult(
                    run_id=idx,
                    solution_path=spec.path,
                    language="GNU C++",
                    verdict_line=v_line,
                    output_dir=sol_dir,
                    testcase_outputs={"01": out_file},
                )
            )
        return out

    monkeypatch.setattr(ov_mod, "run_solutions_in_pc2", _fake_pc2_runner)

    wa_warns: list[str] = []
    wa_res = await check_solutions_in_pc2_for_problem(
        prob_dir, "WA", on_warning=wa_warns.append
    )
    # WA getting Run-time Error counts as rejected (no warning), only Yes warns.
    assert wa_res["matched_count"] == 2
    assert wa_res["unexpected_ac_count"] == 1
    assert wa_res["warning_count"] == 1
    assert "wa_escapes.cpp" in wa_warns[0]
    assert not any("wa_runtime.cpp" in w for w in wa_warns)

    # Run TLE & RE via PipelineStep factories to verify wrapper + exact TLE timeout
    prob = DetectedProblem(
        index="A", name="Checks", url="https://codeforces.com/contest/1/problem/A"
    )
    flow = ProblemFlowState(index="A", output_dir=prob_dir)
    chat_events: list[tuple[str, str, str]] = []

    class _DummyCtx:
        def __init__(self) -> None:
            self.problem = prob
            self.problem_dir = prob_dir
            self.flow = flow

        def emit_chat(
            self, role: str, text: str, *, step_label: str = "", force_emit: bool = False
        ) -> None:
            _ = force_emit
            chat_events.append((role, step_label, text))

    tle_summary = await make_check_tle_pipeline_step().handler(_DummyCtx())  # type: ignore[arg-type]
    assert "1/2 TLE matched, 1 warning(s) (1 got AC!)" == tle_summary
    # RE getting Wrong Answer counts as non-AC (no warning); Compilation Error still warns.
    re_summary = await make_check_re_pipeline_step().handler(_DummyCtx())  # type: ignore[arg-type]
    assert "2/3 RE matched, 1 warning(s)" == re_summary
    assert any(role == "retry" and "tle_fast.cpp" in txt for role, _, txt in chat_events)
    assert not any(role == "retry" and "re_wrong.cpp" in txt for role, _, txt in chat_events)
    assert any(role == "retry" and "re_ce.cpp" in txt for role, _, txt in chat_events)

    # WA uses add_margin=True (2s) and require_ans=True (allow_missing_ans=False);
    # TLE uses exact TL add_margin=False (1s); RE uses add_margin=True (2s).
    assert recorded_timeouts == [
        ("WA", 2, False),
        ("TLE", 1, True),
        ("RE", 2, True),
    ]

    # Cache inference and validation must recognize all three check steps.
    inferred = load_problem_step_cache(prob_dir, prob=prob)
    assert inferred["steps"]["check_wa"]["status"] == "done"
    assert "1 got AC!" in inferred["steps"]["check_wa"]["detail"]
    assert inferred["steps"]["check_tle"]["status"] == "done"
    assert inferred["steps"]["check_re"]["status"] == "done"
    for skey in ("check_wa", "check_tle", "check_re"):
        assert _is_cached_step_valid(skey, "done", prob_dir, prob, DumpOptions())

    assert make_check_wa_pipeline_step().key == "check_wa"


def test_classify_pc2_verdict_clics_and_classic() -> None:
    assert classify_pc2_verdict("Run 1 at 0 by team1 Yes custom Python") == "AC"
    assert classify_pc2_verdict("accepted") == "AC"
    assert classify_pc2_verdict("Run 2 at 0 by team1 wrong-answer custom Python") == "WA"
    assert classify_pc2_verdict("Run 2 at 0 by team1 Wrong Answer custom GNU C++") == "WA"
    assert classify_pc2_verdict("Run 3 at 0 by team1 time-limit-exceeded custom Python") == "TLE"
    assert classify_pc2_verdict("Run 4 at 0 by team1 run-time-error custom Python") == "RE"
    assert classify_pc2_verdict("Run 5 at 0 by team1 compilation-error custom GNU C++") == "CE"
    assert classify_pc2_verdict("Run 6 at 0 by team1 judge-error custom Python") == "OTHER"


def test_cdp_jar_bridge_modes_and_execute_cleanup(tmp_path: Path) -> None:
    from pc2_bridge.cdp import clear_execute_dir, collect_judge_message

    in_dir = tmp_path / "inputs"
    in_dir.mkdir(parents=True)
    in1 = in_dir / "1.in"
    in1.write_text("5\n", encoding="utf-8")
    ans1 = in_dir / "1.ans"
    ans1.write_text("2 3\n", encoding="utf-8")

    # 1. custom_checker CDP keeps normal execCmd and builds JAR bridge
    checker = tmp_path / "checker.py"
    checker.write_text(
        "import sys\nfrom pathlib import Path\n"
        "n = int(Path(sys.argv[1]).read_text().strip())\n"
        "parts = list(map(int, sys.stdin.read().split()))\n"
        "fb = Path(sys.argv[3]) / 'judgemessage.txt'\n"
        "if len(parts) == 2 and sum(parts) == n:\n"
        "    fb.write_text('Pair OK\\n', encoding='utf-8')\n"
        "    sys.exit(42)\n"
        "fb.write_text('Bad pair\\n', encoding='utf-8')\n"
        "sys.exit(43)\n",
        encoding="utf-8",
    )
    cc_cdp = tmp_path / "cc_cdp" / "config"
    build_cdp(
        cc_cdp,
        in_dir,
        interactive_validator=checker,
        validation_mode="custom",
        execution_mode="custom_checker",
        timeout_sec=3,
    )
    cc_contest = (cc_cdp / "contest.yaml").read_text(encoding="utf-8")
    cc_prob = (cc_cdp / "custom" / "problem.yaml").read_text(encoding="utf-8")
    cc_jar = cc_cdp / "custom" / "output_validators" / "validator" / "pc2_judge_bridge.jar"
    assert cc_jar.is_file()
    assert "# bridge-mode: custom_checker (custom)" in cc_prob
    assert "validatorProg: 'validator/pc2_judge_bridge.jar'" in cc_prob
    assert "{:mainfile}" in cc_contest

    # 2. interactive CDP defers execution to Pc2JudgeBridge + avoids 'custom interactive'
    val_py = tmp_path / "validator.py"
    val_py.write_text(
        "import sys\nfrom pathlib import Path\n"
        "sec = int(Path(sys.argv[1]).read_text().strip())\n"
        "print('ask', flush=True)\n"
        "guess = int(sys.stdin.readline().strip())\n"
        "Path(sys.argv[3], 'judgemessage.txt').write_text('matched\\n' if guess == sec else 'miss\\n', encoding='utf-8')\n"
        "sys.exit(42 if guess == sec else 43)\n",
        encoding="utf-8",
    )
    iv_cdp = tmp_path / "iv_cdp" / "config"
    build_cdp(
        iv_cdp,
        in_dir,
        interactive_validator=val_py,
        validation_mode="custom interactive",
        execution_mode="interactive",
        timeout_sec=3,
    )
    iv_contest = (iv_cdp / "contest.yaml").read_text(encoding="utf-8")
    iv_prob = (iv_cdp / "custom" / "problem.yaml").read_text(encoding="utf-8")
    iv_jar = iv_cdp / "custom" / "output_validators" / "validator" / "pc2_judge_bridge.jar"
    assert iv_jar.is_file()
    assert "validation: custom\n" in iv_prob
    assert "# bridge-mode: interactive (custom interactive)" in iv_prob
    assert "-V" in iv_contest

    # 3. Direct JVM execution of Pc2JudgeBridge.jar in custom_checker, interactive, communication
    if shutil.which("java") and shutil.which("javac"):
        fb_ac = tmp_path / "fb_cc_ac"
        p_ac = subprocess.run(
            ["java", "-jar", str(cc_jar), str(in1), str(ans1), str(fb_ac)],
            input="2 3\n",
            text=True,
            capture_output=True,
            check=False,
        )
        assert p_ac.returncode == 42
        assert (fb_ac / "judgement.txt").read_text(encoding="utf-8").strip() == "accepted"

        fb_wa = tmp_path / "fb_cc_wa"
        p_wa = subprocess.run(
            ["java", "-jar", str(cc_jar), str(in1), str(ans1), str(fb_wa)],
            input="1 1\n",
            text=True,
            capture_output=True,
            check=False,
        )
        assert p_wa.returncode == 43
        assert (fb_wa / "judgement.txt").read_text(encoding="utf-8").strip() == "wrong-answer"

        # Interactive JAR execution with submission in cwd
        exec_iv = tmp_path / "exec_iv"
        exec_iv.mkdir()
        (exec_iv / "sol.py").write_text("_ = input(); print('5', flush=True)\n", encoding="utf-8")
        fb_iv = tmp_path / "fb_iv"
        p_iv = subprocess.run(
            ["java", "-jar", str(iv_jar), str(in1), str(ans1), str(fb_iv)],
            cwd=str(exec_iv),
            capture_output=True,
            text=True,
            check=False,
        )
        assert p_iv.returncode == 42
        assert (fb_iv / "judgement.txt").read_text(encoding="utf-8").strip() == "accepted"

        # Communication JAR execution
        harness = tmp_path / "harness.py"
        harness.write_text(
            "import json, os, subprocess, sys\nfrom pathlib import Path\n"
            "cmd = json.loads(os.environ['PC2_SUBMISSION_CMD'])\n"
            "cwd = os.environ['PC2_SUBMISSION_CWD']\n"
            "p = subprocess.run(cmd, cwd=cwd, input=Path(sys.argv[1]).read_text(), text=True, capture_output=True)\n"
            "sys.exit(42 if p.stdout.strip() == '10' else 43)\n",
            encoding="utf-8",
        )
        cm_cdp = tmp_path / "cm_cdp" / "config"
        build_cdp(
            cm_cdp,
            in_dir,
            interactive_validator=harness,
            validation_mode="custom",
            execution_mode="communication",
            timeout_sec=3,
        )
        cm_jar = cm_cdp / "custom" / "output_validators" / "validator" / "pc2_judge_bridge.jar"
        exec_cm = tmp_path / "exec_cm"
        exec_cm.mkdir()
        (exec_cm / "sol.py").write_text("print(int(input()) * 2)\n", encoding="utf-8")
        fb_cm = tmp_path / "fb_cm"
        p_cm = subprocess.run(
            ["java", "-jar", str(cm_jar), str(in1), str(ans1), str(fb_cm)],
            cwd=str(exec_cm),
            capture_output=True,
            text=True,
            check=False,
        )
        assert p_cm.returncode == 42
        assert (fb_cm / "judgement.txt").read_text(encoding="utf-8").strip() == "accepted"

    # 4. Feedback collection and cleanup of XRSAM.* directories
    work_dir = tmp_path / "pc2_work"
    xrsam = work_dir / "executesite1judge1" / "XRSAM.1"
    xrsam.mkdir(parents=True)
    (xrsam / "judgemessage.txt").write_text("Line 1 feedback\n", encoding="utf-8")
    assert collect_judge_message(work_dir) == "[case 1] Line 1 feedback"
    clear_execute_dir(work_dir)
    assert not xrsam.exists()
    assert collect_judge_message(work_dir) == ""


def test_install_custom_pc2_and_settings_button(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gc
    import io
    import time
    import zipfile

    import dearpygui.dearpygui as dpg

    import pc2_bridge.models as models_mod
    from pc2_bridge import (
        CUSTOM_PC2_DOWNLOAD_URL,
        CUSTOM_PC2_RELEASE_PAGE_URL,
        CUSTOM_PC2_RELEASE_TAG,
        DEFAULT_PC2_DIR_NAME,
        install_custom_pc2,
        resolve_pc2_dir,
    )
    from pc2_bridge.runner import main as pc2_cli_main
    from python_app.ui import DearPyGuiStudioApp

    assert CUSTOM_PC2_RELEASE_TAG == "v9.11build-6262"
    assert (
        CUSTOM_PC2_RELEASE_PAGE_URL
        == "https://github.com/AbdoSleem552/pc2v9/releases/tag/v9.11build-6262"
    )
    assert "AbdoSleem552/pc2v9/releases/download/v9.11build-6262/" in CUSTOM_PC2_DOWNLOAD_URL

    # Build an in-memory fake PC^2 v9.11build-6262 zip archive with a top-level folder
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pc2-9.11build-6262~develop/bin/pc2server.bat", "@echo off\n")
        zf.writestr("pc2-9.11build-6262~develop/bin/pc2server", "#!/bin/sh\n")
        zf.writestr("pc2-9.11build-6262~develop/pc2v9.ini", "[pc2]\n")
    archive_bytes = buf.getvalue()

    class _FakeResp:
        def __init__(self, data: bytes) -> None:
            self._bio = io.BytesIO(data)
            self.headers = {"Content-Length": str(len(data))}

        def read(self, n: int = -1) -> bytes:
            return self._bio.read(n)

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

    seen_urls: list[str] = []

    def _fake_urlopen(req: Any, timeout: int = 120) -> _FakeResp:
        _ = timeout
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen_urls.append(url)
        return _FakeResp(archive_bytes)

    monkeypatch.setattr(models_mod.urllib.request, "urlopen", _fake_urlopen)
    monkeypatch.delenv("PC2_DIR", raising=False)

    # 1) Direct install_custom_pc2 + auto-fallback in resolve_pc2_dir
    dest = tmp_path / DEFAULT_PC2_DIR_NAME
    progress_steps: list[float] = []
    installed = install_custom_pc2(
        dest, on_progress=lambda pct, _msg: progress_steps.append(pct)
    )
    assert installed == dest.resolve()
    assert seen_urls == [CUSTOM_PC2_DOWNLOAD_URL]
    assert progress_steps and progress_steps[-1] == 1.0
    assert (installed / "bin" / "pc2server.bat").is_file()
    assert (installed / "pc2v9.ini").is_file()

    empty_cfg = tmp_path / "config.json"
    empty_cfg.write_text(json.dumps({"pc2_dir": ""}), encoding="utf-8")
    assert resolve_pc2_dir(None, config_path=empty_cfg) == dest.resolve()

    # 2) CLI --install-pc2 writes updated pc2_dir into config.json
    cli_dest = tmp_path / "cli_pc2"
    rc = pc2_cli_main(
        ["--install-pc2", "--pc2-dir", str(cli_dest), "--config", str(empty_cfg)]
    )
    assert rc == 0
    assert json.loads(empty_cfg.read_text(encoding="utf-8"))["pc2_dir"] == str(
        cli_dest.resolve()
    )

    # 3) SettingsPage button preserves existing older pc2-9.10.0 folder and installs v9.11build-6262 alongside it
    old_pc2 = _make_fake_pc2_dir(tmp_path / "pc2-9.10.0")
    ui_cfg = tmp_path / "ui_config.json"
    ui_cfg.write_text(json.dumps({"pc2_dir": str(old_pc2)}), encoding="utf-8")

    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path / "dumps",
        config_path=ui_cfg,
        headless=True,
    )
    try:
        sp = app.system_view.settings_page
        sp._on_install_custom_pc2()
        deadline = time.monotonic() + 5.0
        while app.ctrl.busy and time.monotonic() < deadline:
            app.pump()
            time.sleep(0.01)
        app.pump()

        expected_new = (tmp_path / DEFAULT_PC2_DIR_NAME).resolve()
        assert old_pc2.is_dir()
        assert Path(app.ctrl.config.pc2_dir).resolve() == expected_new
        assert Path(str(dpg.get_value(sp.cfg_pc2_dir))).resolve() == expected_new
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()


def test_resolve_pc2_script_handles_pc2_911_orig_bat_and_nested_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pc2_bridge import resolve_pc2_dir, resolve_pc2_script

    # Simulate PC^2 v9.11build-6262 nested inside one extracted parent folder,
    # where Windows bin/ has pc2submit-orig.bat instead of pc2submit.bat.
    wrapper = tmp_path / "pc2-9.11-wrapper"
    inner = wrapper / "pc2-9.11build-6262"
    bin_dir = inner / "bin"
    bin_dir.mkdir(parents=True)
    (inner / "pc2v9.ini").write_text("server=localhost:50002\n", encoding="utf-8")
    (bin_dir / "pc2server.bat").write_text("@echo off\n", encoding="utf-8")
    (bin_dir / "pc2submit-orig.bat").write_text("@echo off\n", encoding="utf-8")
    (bin_dir / "pc2submit-orig").write_text("#!/bin/sh\n", encoding="utf-8")

    # Quoted path to wrapper resolves automatically to inner valid PC^2 root
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"pc2_dir": f'"{wrapper}"'}), encoding="utf-8")
    monkeypatch.delenv("PC2_DIR", raising=False)
    resolved_root = resolve_pc2_dir(None, config_path=cfg)
    assert resolved_root == inner.resolve()

    # Windows resolves pc2submit -> pc2submit-orig.bat
    monkeypatch.setattr("pc2_bridge.models.os.name", "nt")
    assert resolve_pc2_script(bin_dir, "pc2submit") == bin_dir / "pc2submit-orig.bat"
    assert resolve_pc2_script(bin_dir, "pc2server") == bin_dir / "pc2server.bat"

    # If pc2submit.bat also exists (e.g. PC^2 9.10), prefer pc2submit.bat
    (bin_dir / "pc2submit.bat").write_text("@echo off\n", encoding="utf-8")
    assert resolve_pc2_script(bin_dir, "pc2submit") == bin_dir / "pc2submit.bat"

    # Unix resolves pc2submit -> pc2submit-orig when pc2submit is absent
    monkeypatch.setattr("pc2_bridge.models.os.name", "posix")
    assert resolve_pc2_script(bin_dir, "pc2submit") == bin_dir / "pc2submit-orig"

    with pytest.raises(FileNotFoundError, match="pc2missing"):
        resolve_pc2_script(bin_dir, "pc2missing", require_exists=True)

