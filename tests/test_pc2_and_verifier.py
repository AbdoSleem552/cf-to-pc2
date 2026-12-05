from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pc2_bridge import (
    SubmissionSpec,
    build_cdp,
    extension_to_pc2_language,
    resolve_pc2_dir,
    run_solutions_in_pc2,
)
from pc2_bridge.runner import save_run_outputs
from python_app.cf_parser import DetectedProblem
from python_app.dumper import (
    DumpOptions,
    ProblemFlowState,
    SkipStep,
    _is_cached_step_valid,
    load_problem_step_cache,
)
from python_app.output_verifier import (
    find_ac_solutions,
    parse_epsilon,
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

    import python_app.output_verifier as ov_mod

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
    from python_app.output_verifier import make_verify_outputs_pipeline_step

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
    from python_app.gui import CodeforcesDumperApp

    app = CodeforcesDumperApp(host="127.0.0.1", port=0, default_output_dir=tmp_path)
    try:
        app.enable_run_ac_pc2 = True
        app.enable_verify_outputs = True
        keys = [s.key for s in app._extra_steps()]
        assert keys == ["run_ac_pc2", "verify_outputs"]
    finally:
        app._on_close()
