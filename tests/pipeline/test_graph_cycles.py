from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pc2_bridge import PC2RunResult, SubmissionSpec
from python_app.ai import (
    PROMPTS_DIR,
    build_generator_update_message,
    list_prompts,
    load_prompt,
    make_generate_tests_pipeline_step,
    update_generator_with_ai,
)
from python_app.bridge import CodeforcesBridgeServer
from python_app.cf import DetectedContest, DetectedProblem
from python_app.core import AppConfig, load_config
from python_app.pipeline import (
    ContestDumper,
    DumpOptions,
    PipelineStep,
    SkipStep,
)
from python_app.verifier import (
    make_check_tle_pipeline_step,
    make_check_wa_pipeline_step,
    make_run_ac_pc2_pipeline_step,
    make_verify_outputs_pipeline_step,
)


def test_update_generator_prompt_and_config_cycles(tmp_path: Path) -> None:
    assert "update_generator" in list_prompts()
    assert (PROMPTS_DIR / "update_generator.md").is_file()
    prompt_txt = load_prompt("update_generator")
    assert "generator.py" in prompt_txt

    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps({"max_repair_cycles": 4}), encoding="utf-8")
    assert load_config(cfg_path).max_repair_cycles == 4
    assert AppConfig().max_repair_cycles == 2


def test_build_generator_update_message_contains_old_generator_and_passing_solution(
    tmp_path: Path,
) -> None:
    prob_dir = tmp_path / "prob"
    (prob_dir / "inputs").mkdir(parents=True)
    (prob_dir / "solutions" / "WA").mkdir(parents=True)

    (prob_dir / "statement.md").write_text("Output a + b.", encoding="utf-8")
    (prob_dir / "problem.json").write_text(
        json.dumps({"index": "A", "name": "Sum", "time_limit": "1 second"}),
        encoding="utf-8",
    )
    (prob_dir / "generator.py").write_text("# old gen v1\nprint('old')\n", encoding="utf-8")
    (prob_dir / "inputs" / "01_min.in").write_text("1 2\n", encoding="utf-8")
    (prob_dir / "solutions" / "WA" / "buggy.cpp").write_text(
        "int main(){ return 0; } // misses overflow",
        encoding="utf-8",
    )

    msg = build_generator_update_message(
        prob_dir,
        [
            {
                "bucket": "WA",
                "solution": "buggy.cpp",
                "rel_path": "solutions/WA/buggy.cpp",
                "verdict_line": "Run 1 at 0 by team1 Yes custom GNU C++",
            }
        ],
    )
    assert "# old gen v1" in msg
    assert "buggy.cpp" in msg
    assert "// misses overflow" in msg
    assert "01_min.in" in msg


@pytest.mark.asyncio
async def test_update_generator_with_ai_regenerates_inputs_and_clears_stale_ans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import python_app.ai.generation as ai_mod

    prob_dir = tmp_path / "prob"
    inputs_dir = prob_dir / "inputs"
    inputs_dir.mkdir(parents=True)
    (prob_dir / "outputs").mkdir(parents=True)
    (prob_dir / "solutions" / "WA").mkdir(parents=True)

    with pytest.raises(SkipStep, match="No escaping"):
        await update_generator_with_ai(prob_dir)

    (prob_dir / "statement.md").write_text("Test statement", encoding="utf-8")
    (prob_dir / "generator.py").write_text("# v1\n", encoding="utf-8")
    (inputs_dir / "01_old.in").write_text("1\n", encoding="utf-8")
    (inputs_dir / "01_old.ans").write_text("1\n", encoding="utf-8")
    (prob_dir / "outputs" / "01_old.ans").write_text("1\n", encoding="utf-8")
    (prob_dir / "solutions" / "WA" / "bad.py").write_text("print(1)\n", encoding="utf-8")

    seen_prompt_names: list[str] = []

    async def _fake_run_prompt(prompt_name: str, _msg: str, **_kwargs: Any) -> str:
        seen_prompt_names.append(prompt_name)
        return (
            "```python\n"
            "import sys\n"
            "from pathlib import Path\n"
            "d = Path(sys.argv[1])\n"
            "d.mkdir(parents=True, exist_ok=True)\n"
            "(d / '01_old.in').write_text('1\\n', encoding='utf-8')\n"
            "(d / '90_hack_wa.in').write_text('999\\n', encoding='utf-8')\n"
            "```\n"
        )

    monkeypatch.setattr(ai_mod, "run_prompt_with_agent", _fake_run_prompt)

    res = await update_generator_with_ai(
        prob_dir,
        [{"bucket": "WA", "solution": "bad.py", "rel_path": "solutions/WA/bad.py"}],
    )
    assert seen_prompt_names == ["update_generator"]
    assert res["files"] == ["01_old.in", "90_hack_wa.in"]
    # Old stale .ans must be cleared so Verify Outputs regenerates fresh answers
    assert not (inputs_dir / "01_old.ans").exists()
    assert not (prob_dir / "outputs" / "01_old.ans").exists()


@pytest.mark.asyncio
async def test_graph_cycles_when_wa_solution_passes_updates_generator_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import python_app.ai.generation as ai_mod
    import python_app.verifier.pc2_checks as ov_mod

    prob = DetectedProblem(
        index="A",
        name="Overflow",
        url="https://codeforces.com/contest/100/problem/A",
        statement_text="Print sum of a and b.",
    )
    contest = DetectedContest(
        contest_id=100,
        kind="contest",
        title="Round 100",
        url="https://codeforces.com/contest/100",
        base_path="/contest/100",
        problems=[prob],
    )

    server = CodeforcesBridgeServer("127.0.0.1", 0)
    dumper = ContestDumper(server)
    contest_dir = dumper.contest_output_dir(contest, tmp_path)
    prob_dir = contest_dir / "A"
    (prob_dir / "solutions" / "AC").mkdir(parents=True)
    (prob_dir / "solutions" / "WA").mkdir(parents=True)
    (prob_dir / "problem.json").write_text(
        json.dumps({"index": "A", "name": "Overflow", "time_limit": "1 second"}),
        encoding="utf-8",
    )
    (prob_dir / "statement.md").write_text("Print a + b", encoding="utf-8")

    ac_sol = prob_dir / "solutions" / "AC" / "ac1.cpp"
    wa_sol = prob_dir / "solutions" / "WA" / "wa_overflow.cpp"
    ac_sol.write_text("// long long sum", encoding="utf-8")
    wa_sol.write_text("// int sum - fails when a+b > 2^31", encoding="utf-8")

    prompt_calls: list[tuple[str, str]] = []
    dump_sol_visits = [0]

    async def _fake_run_prompt(prompt_name: str, user_msg: str, **_kwargs: Any) -> str:
        prompt_calls.append((prompt_name, user_msg))
        if prompt_name == "generate_tests_standard":
            return (
                "```python\n"
                "import sys\n"
                "from pathlib import Path\n"
                "d = Path(sys.argv[1])\n"
                "d.mkdir(parents=True, exist_ok=True)\n"
                "(d / '01_small.in').write_text('2 3\\n', encoding='utf-8')\n"
                "```\n"
            )
        assert prompt_name == "update_generator"
        assert "// int sum - fails when a+b > 2^31" in user_msg
        assert "01_small.in" in user_msg
        return (
            "```python\n"
            "import sys\n"
            "from pathlib import Path\n"
            "d = Path(sys.argv[1])\n"
            "d.mkdir(parents=True, exist_ok=True)\n"
            "(d / '01_small.in').write_text('2 3\\n', encoding='utf-8')\n"
            "(d / '02_hack_wa.in').write_text('2000000000 2000000000\\n', encoding='utf-8')\n"
            "```\n"
        )

    def _fake_pc2_runner(
        testcases_dir: Path,
        submissions: list[SubmissionSpec],
        *,
        output_dir: Path | None = None,
        **_kwargs: Any,
    ) -> list[PC2RunResult]:
        assert output_dir is not None
        in_files = sorted(testcases_dir.glob("*.in"))
        has_hack = any(p.name == "02_hack_wa.in" for p in in_files)
        results: list[PC2RunResult] = []
        for idx, spec in enumerate(submissions, start=1):
            sol_dir = output_dir / spec.path.stem
            sol_dir.mkdir(parents=True, exist_ok=True)
            tc_out: dict[str, Path] = {}
            for inf in in_files:
                val = "4000000000\n" if inf.stem == "02_hack_wa" else "5\n"
                if spec.path.name == "wa_overflow.cpp" and inf.stem == "02_hack_wa":
                    val = "-294967296\n"
                outp = sol_dir / f"{inf.stem}.out"
                outp.write_text(val, encoding="utf-8")
                tc_out[inf.stem] = outp

            if spec.path.name == "wa_overflow.cpp":
                verdict = (
                    "Run 1 at 0 by team1 Wrong Answer custom GNU C++"
                    if has_hack
                    else "Run 1 at 0 by team1 Yes custom GNU C++"
                )
            else:
                verdict = f"Run {idx} at 0 by team1 Yes custom GNU C++"
            (sol_dir / "verdict.txt").write_text(verdict + "\n", encoding="utf-8")
            results.append(
                PC2RunResult(
                    run_id=idx,
                    solution_path=spec.path,
                    language="GNU C++",
                    verdict_line=verdict,
                    output_dir=sol_dir,
                    testcase_outputs=tc_out,
                )
            )
        return results

    monkeypatch.setattr(ai_mod, "run_prompt_with_agent", _fake_run_prompt)
    monkeypatch.setattr(ov_mod, "run_solutions_in_pc2", _fake_pc2_runner)

    async def _fake_dump_sols(ctx: Any) -> str:
        dump_sol_visits[0] += 1
        (ctx.problem_dir / "solutions" / "manifest.json").write_text(
            json.dumps({"counts": {"AC": 1, "WA": 1, "TLE": 0, "RE": 0}}),
            encoding="utf-8",
        )
        return "AC:1 WA:1"

    steps = [
        make_generate_tests_pipeline_step(),
        PipelineStep("dump_solutions", "Dump Solutions", _fake_dump_sols),
        make_run_ac_pc2_pipeline_step(max_ac=2),
        make_verify_outputs_pipeline_step(),
        make_check_wa_pipeline_step(),
        make_check_tle_pipeline_step(),
    ]

    flows = dumper.build_initial_flows(contest, tmp_path, extra_steps=steps)
    flow = flows["A"]
    assert any(
        e["kind"] == "cycle" and e["source"] == "check_wa" and e["target"] == "generate_tests"
        for e in flow.edges
    )

    done_flow = await dumper.run_problem_steps(
        contest,
        prob,
        flow,
        steps,
        contest_dir=contest_dir,
        options=DumpOptions(max_repair_cycles=2),
    )

    assert done_flow.overall_status == "done"
    assert done_flow.cycle_count == 1
    assert len(done_flow.cycle_history) == 1
    assert done_flow.cycle_history[0]["from"] == "check_wa"
    assert done_flow.cycle_history[0]["to"] == "generate_tests"

    # Initial generate + 1 update_generator cycle = 2 prompts; dump_solutions stayed cached (1 run!)
    assert [p[0] for p in prompt_calls] == ["generate_tests_standard", "update_generator"]
    assert dump_sol_visits[0] == 1

    by_key = {s.key: s for s in done_flow.steps}
    assert by_key["generate_tests"].visits == 2
    assert by_key["run_ac_pc2"].visits == 2
    assert by_key["verify_outputs"].visits == 2
    assert by_key["check_wa"].visits == 2
    assert "1/1 WA matched" == by_key["check_wa"].detail
    # Cycle continued smoothly forward to check_tle (skipped cleanly since no solutions/TLE)
    assert by_key["check_tle"].status == "skipped"


@pytest.mark.asyncio
async def test_graph_cycle_respects_max_repair_cycles_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import python_app.ai.generation as ai_mod
    import python_app.verifier.pc2_checks as ov_mod

    prob = DetectedProblem(
        index="B",
        name="Stubborn",
        url="https://codeforces.com/contest/101/problem/B",
    )
    contest = DetectedContest(
        contest_id=101,
        kind="contest",
        title="Round 101",
        url="https://codeforces.com/contest/101",
        base_path="/contest/101",
        problems=[prob],
    )
    server = CodeforcesBridgeServer("127.0.0.1", 0)
    dumper = ContestDumper(server)
    contest_dir = dumper.contest_output_dir(contest, tmp_path)
    prob_dir = contest_dir / "B"
    (prob_dir / "solutions" / "AC").mkdir(parents=True)
    (prob_dir / "solutions" / "WA").mkdir(parents=True)
    (prob_dir / "statement.md").write_text("Stmt", encoding="utf-8")
    (prob_dir / "solutions" / "AC" / "ac.cpp").write_text("int main(){}", encoding="utf-8")
    (prob_dir / "solutions" / "WA" / "wa.cpp").write_text("int main(){}", encoding="utf-8")

    async def _gen_prompt(_prompt_name: str, _msg: str, **_kwargs: Any) -> str:
        return (
            "```python\n"
            "import sys\n"
            "from pathlib import Path\n"
            "d = Path(sys.argv[1]); d.mkdir(parents=True, exist_ok=True)\n"
            "(d / '01.in').write_text('1\\n', encoding='utf-8')\n"
            "```\n"
        )

    def _always_ac_pc2(
        _tc_dir: Path,
        submissions: list[SubmissionSpec],
        *,
        output_dir: Path | None = None,
        **_kwargs: Any,
    ) -> list[PC2RunResult]:
        assert output_dir is not None
        out: list[PC2RunResult] = []
        for idx, spec in enumerate(submissions, start=1):
            sd = output_dir / spec.path.stem
            sd.mkdir(parents=True, exist_ok=True)
            of = sd / "01.out"
            of.write_text("1\n", encoding="utf-8")
            verdict = f"Run {idx} at 0 by team1 Yes custom GNU C++"
            (sd / "verdict.txt").write_text(verdict + "\n", encoding="utf-8")
            out.append(
                PC2RunResult(idx, spec.path, "GNU C++", verdict, sd, {"01": of})
            )
        return out

    monkeypatch.setattr(ai_mod, "run_prompt_with_agent", _gen_prompt)
    monkeypatch.setattr(ov_mod, "run_solutions_in_pc2", _always_ac_pc2)

    steps = [
        make_generate_tests_pipeline_step(),
        make_run_ac_pc2_pipeline_step(),
        make_verify_outputs_pipeline_step(),
        make_check_wa_pipeline_step(),
    ]
    flow = dumper.build_initial_flows(contest, tmp_path, extra_steps=steps)["B"]

    done_flow = await dumper.run_problem_steps(
        contest,
        prob,
        flow,
        steps,
        contest_dir=contest_dir,
        options=DumpOptions(max_repair_cycles=1),
    )

    assert done_flow.overall_status == "done"
    assert done_flow.cycle_count == 1
    by_key = {s.key: s for s in done_flow.steps}
    assert by_key["generate_tests"].visits == 2
    assert by_key["check_wa"].visits == 2
    assert "warning(s)" in by_key["check_wa"].detail


def test_modern_gui_renders_graph_canvas_and_cycle_badges(tmp_path: Path) -> None:
    import gc

    import dearpygui.dearpygui as dpg

    from python_app.ui import DearPyGuiStudioApp

    app = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=tmp_path / "config.json",
        headless=True,
    )
    try:
        prob = DetectedProblem(
            index="A",
            name="Graph View",
            url="https://codeforces.com/contest/200/problem/A",
        )
        contest = DetectedContest(
            contest_id=200,
            kind="contest",
            title="Round 200",
            url="https://codeforces.com/contest/200",
            base_path="/contest/200",
            problems=[prob],
        )
        app.ctrl.config.enable_ai_detect_type = True
        app.ctrl.config.enable_ai_generate_tests = True
        app.ctrl.config.enable_check_wa = True
        app.ctrl.apply_detected_contest(contest)
        app.ctrl.open_problem_in_workbench("A")

        flow = app.ctrl.problem_flows["A"].copy()
        flow.cycle_count = 1
        flow.active_edge = ("check_wa", "generate_tests")
        flow.cycle_history.append(
            {
                "cycle": 1,
                "from": "check_wa",
                "to": "generate_tests",
                "reason": "WA passed tests: wa1.cpp",
            }
        )
        for s in flow.steps:
            if s.key in {"generate_tests", "check_wa"}:
                s.status = "done"
                s.visits = 2
                s.duration_ms = 123

        app.ctrl._apply_flow_snapshot("A", flow)
        assert "Cycles: 1" in str(dpg.get_value(app.workbench_view.branch_badge_txt))
        assert "Repair cycles: 1" in str(dpg.get_value(app.workbench_view.graph.summary_text))
        assert "generate_tests" in app.workbench_view.graph.node_map()
        assert "check_wa" in app.workbench_view.graph.node_map()
        assert "↺ 1 cycle" in flow.step_path_summary()
    finally:
        app.close()
        gc.collect()


@pytest.mark.asyncio
async def test_run_graph_skips_completed_disk_cached_steps_and_resumes_next(
    tmp_path: Path,
) -> None:
    from python_app.pipeline import ProblemFlowState, StepRecord

    prob = DetectedProblem(
        index="A",
        name="Resume",
        url="https://codeforces.com/contest/300/problem/A",
        statement_text="Stmt",
    )
    contest = DetectedContest(
        contest_id=300,
        kind="contest",
        title="Round 300",
        url="https://codeforces.com/contest/300",
        base_path="/contest/300",
        problems=[prob],
    )
    server = CodeforcesBridgeServer("127.0.0.1", 0)
    dumper = ContestDumper(server)
    contest_dir = dumper.contest_output_dir(contest, tmp_path)
    prob_dir = contest_dir / "A"
    (prob_dir / "inputs").mkdir(parents=True)
    (prob_dir / "solutions" / "AC").mkdir(parents=True)
    (prob_dir / "problem.json").write_text(json.dumps({"index": "A"}), encoding="utf-8")
    (prob_dir / "statement.md").write_text("Stmt", encoding="utf-8")
    (prob_dir / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard"}), encoding="utf-8"
    )
    (prob_dir / "generator.py").write_text("# gen\n", encoding="utf-8")
    (prob_dir / "inputs" / "01.in").write_text("1\n", encoding="utf-8")
    (prob_dir / "solutions" / "manifest.json").write_text(
        json.dumps({"counts": {"AC": 1}}), encoding="utf-8"
    )
    # Earlier step_cache only recorded fetch/save_files; detect_type/generate_tests/dump_solutions are on disk!
    (prob_dir / "step_cache.json").write_text(
        json.dumps({"steps": {"fetch_statement": {"status": "done", "detail": "ok"}}}),
        encoding="utf-8",
    )

    executed: list[str] = []

    def _rec(k: str) -> Any:
        async def _fn(_ctx: Any) -> str:
            executed.append(k)
            return f"ran {k}"

        return _fn

    steps = [
        PipelineStep("fetch_statement", "Fetch", _rec("fetch_statement")),
        PipelineStep("detect_type", "Detect Type", _rec("detect_type")),
        PipelineStep("generate_tests", "Gen Tests", _rec("generate_tests")),
        PipelineStep("dump_solutions", "Dump Sols", _rec("dump_solutions")),
        PipelineStep("run_ac_pc2", "Run AC", _rec("run_ac_pc2")),
        PipelineStep("check_wa", "Check WA", _rec("check_wa")),
    ]
    # Simulate opening detail window when only fetch_statement was initially in flow.steps
    flow = ProblemFlowState(
        index="A",
        output_dir=prob_dir,
        steps=[StepRecord("fetch_statement", "Fetch", status="done", detail="ok")],
    )

    done_flow = await dumper.run_problem_steps(
        contest,
        prob,
        flow,
        steps,
        contest_dir=contest_dir,
        options=DumpOptions(use_cache=True),
        force_from_key=None,
    )
    assert done_flow.overall_status == "done"
    # Completed steps on disk MUST be skipped, resuming straight at run_ac_pc2!
    assert executed == ["run_ac_pc2", "check_wa"]


@pytest.mark.asyncio
async def test_run_graph_triggers_cycle_from_cached_check_wa_warning(
    tmp_path: Path,
) -> None:
    from python_app.pipeline import ProblemFlowState

    prob = DetectedProblem(
        index="A",
        name="Cached Cycle",
        url="https://codeforces.com/contest/301/problem/A",
        statement_text="Stmt",
    )
    contest = DetectedContest(
        contest_id=301,
        kind="contest",
        title="Round 301",
        url="https://codeforces.com/contest/301",
        base_path="/contest/301",
        problems=[prob],
    )
    server = CodeforcesBridgeServer("127.0.0.1", 0)
    dumper = ContestDumper(server)
    contest_dir = dumper.contest_output_dir(contest, tmp_path)
    prob_dir = contest_dir / "A"
    (prob_dir / "inputs").mkdir(parents=True)
    (prob_dir / "check_outputs" / "WA").mkdir(parents=True)
    (prob_dir / "problem.json").write_text(json.dumps({"index": "A"}), encoding="utf-8")
    (prob_dir / "statement.md").write_text("Stmt", encoding="utf-8")
    (prob_dir / "generator.py").write_text("# v1\n", encoding="utf-8")
    (prob_dir / "inputs" / "01.in").write_text("1\n", encoding="utf-8")
    (prob_dir / "check_outputs" / "WA" / "summary.json").write_text(
        json.dumps(
            {
                "bucket": "WA",
                "checked_count": 1,
                "matched_count": 0,
                "unexpected_ac_count": 1,
                "warning_count": 1,
                "solutions": [
                    {
                        "solution": "wa1.cpp",
                        "status": "unexpected_ac",
                        "actual_verdict": "AC",
                        "verdict_line": "Run 1 Yes",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    executed: list[str] = []

    async def _gen_fn(ctx: Any) -> str:
        executed.append("generate_tests")
        assert ctx.pending_cycle_feedback is not None
        assert ctx.pending_cycle_feedback["escaping"][0]["solution"] == "wa1.cpp"
        ctx.pending_cycle_feedback = None
        return "Refined generator"

    async def _wa_fn(_ctx: Any) -> str:
        executed.append("check_wa")
        return "1/1 WA matched"

    steps = [
        PipelineStep("generate_tests", "Gen Tests", _gen_fn),
        PipelineStep("check_wa", "Check WA", _wa_fn, cycle_targets=("generate_tests",)),
    ]
    flow = ProblemFlowState(index="A", output_dir=prob_dir)
    done_flow = await dumper.run_problem_steps(
        contest,
        prob,
        flow,
        steps,
        contest_dir=contest_dir,
        options=DumpOptions(use_cache=True, max_repair_cycles=1),
        force_from_key=None,
    )
    assert done_flow.cycle_count == 1
    assert executed == ["generate_tests", "check_wa"]


@pytest.mark.asyncio
async def test_update_generator_accepts_user_hints_and_wrong_feedback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import python_app.ai.generation as ai_mod

    prob_dir = tmp_path / "prob"
    prob_dir.mkdir(parents=True)
    (prob_dir / "statement.md").write_text("# A. Test\nPrint n.\n", encoding="utf-8")
    (prob_dir / "problem.json").write_text(
        json.dumps({"index": "A", "name": "Test"}), encoding="utf-8"
    )
    (prob_dir / "verification_report.json").write_text(
        json.dumps({"warnings": ["01_min_edge.in: AC mismatch on edge n=1"]}),
        encoding="utf-8",
    )

    captured_msgs: list[str] = []

    async def _fake_run_prompt(
        prompt_name: str,
        user_message: str,
        **_kwargs: Any,
    ) -> str:
        assert prompt_name == "update_generator"
        captured_msgs.append(user_message)
        return (
            "```python\n"
            "import sys\n"
            "from pathlib import Path\n"
            "out = Path(sys.argv[1])\n"
            "out.mkdir(parents=True, exist_ok=True)\n"
            "(out / '1.in').write_text('1\\n', encoding='utf-8')\n"
            "```"
        )

    monkeypatch.setattr(ai_mod, "run_prompt_with_agent", _fake_run_prompt)

    res = await update_generator_with_ai(
        prob_dir,
        escaping_solutions=[],
        user_hints="Test n=10^18 and duplicate edges; previous code failed on n=1.",
    )
    assert res["count"] == 1
    assert len(captured_msgs) == 1
    assert "AC mismatch on edge n=1" in captured_msgs[0]
    assert "Test n=10^18 and duplicate edges" in captured_msgs[0]


@pytest.mark.asyncio
async def test_start_from_step_branch_validation_and_stop_cancellation(
    tmp_path: Path,
) -> None:
    import asyncio
    import time

    from python_app.pipeline import is_step_valid_for_branch
    from python_app.studio import AsyncBridgeRuntime, TaskCancelledError

    prob_dir = tmp_path / "100" / "A"
    prob_dir.mkdir(parents=True)
    (prob_dir / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard"}), encoding="utf-8"
    )
    (prob_dir / "statement.md").write_text("# A\nSum.\n", encoding="utf-8")

    ok_std, _ = is_step_valid_for_branch("generate_tests", "standard")
    ok_int, reason_int = is_step_valid_for_branch("interactive_setup", "standard")
    assert ok_std is True
    assert ok_int is False
    assert "interactive" in reason_int

    dumper = ContestDumper(CodeforcesBridgeServer())
    contest = DetectedContest(
        contest_id=100,
        kind="contest",
        title="Round 100",
        url="https://codeforces.com/contest/100",
        base_path="/contest/100",
    )
    prob = DetectedProblem(
        index="A",
        name="Sum",
        url="https://codeforces.com/contest/100/problem/A",
        statement_text="# A\nSum.\n",
    )
    ran: list[str] = []

    async def _mk(key: str):
        ran.append(key)
        return f"ran {key}"

    steps = [
        PipelineStep("detect_type", "Detect Type", lambda _c: _mk("detect_type")),
        PipelineStep("generate_tests", "Gen Tests", lambda _c: _mk("generate_tests"), branch="standard"),
        PipelineStep("interactive_setup", "Interactive", lambda _c: _mk("interactive_setup"), branch="interactive"),
        PipelineStep("finish", "End", lambda _c: _mk("finish")),
    ]
    from python_app.pipeline import ProblemFlowState

    # Refuses starting at interactive_setup on a standard problem
    with pytest.raises(ValueError, match="interactive"):
        await dumper.run_problem_steps(
            contest,
            prob,
            ProblemFlowState(index="A", output_dir=prob_dir),
            steps,
            contest_dir=tmp_path / "100",
            force_from_key="interactive_setup",
        )

    # Starts from generate_tests and skips detect_type, continuing to finish
    ran.clear()
    await dumper.run_problem_steps(
        contest,
        prob,
        ProblemFlowState(index="A", output_dir=prob_dir),
        steps,
        contest_dir=tmp_path / "100",
        force_from_key="generate_tests",
    )
    assert ran == ["generate_tests", "finish"]

    # AsyncBridgeRuntime.cancel_active() cancels running task cleanly
    rt = AsyncBridgeRuntime("127.0.0.1", 0)
    rt.start()
    done_flag = [False]
    errs: list[Exception] = []

    async def _slow() -> str:
        await asyncio.sleep(30.0)
        return "done"

    try:
        rt.submit(
            _slow(),
            lambda _r: done_flag.__setitem__(0, True),
            lambda e: (errs.append(e), done_flag.__setitem__(0, True)),
        )
        assert rt.cancel_active() is True
        deadline = time.monotonic() + 3.0
        while not done_flag[0] and time.monotonic() < deadline:
            rt.drain_ui_events()
            await asyncio.sleep(0.02)
        assert done_flag[0] is True
        assert len(errs) == 1
        assert isinstance(errs[0], TaskCancelledError)
    finally:
        rt.stop()


