from __future__ import annotations

import asyncio
import gc
import json
import tkinter as tk
from pathlib import Path
from typing import Any, Self
from unittest.mock import AsyncMock, patch

import pytest

from pc2_bridge import (
    PC2RunResult,
    SubmissionSpec,
    build_cdp,
    extension_to_pc2_language,
    run_custom_validator,
    run_interactive_in_pc2,
)
from pc2_bridge.validator import (
    _compile_submission_for_local_exec,
    _run_interactive_testcase,
)
from python_app.ai_agent import (
    extract_interactive_scripts,
    generate_interactive_suite_with_ai,
    is_daily_quota_exhausted_error,
    is_transient_busy_error,
    load_prompt,
    make_interactive_setup_pipeline_step,
    run_prompt_with_agent,
)
from python_app.cf_parser import DetectedContest, DetectedProblem, ParsedTarget
from python_app.dumper import (
    ContestDumper,
    DumpOptions,
    PipelineStep,
    ProblemFlowState,
    StepRecord,
)
from python_app.graph_widget import PipelineGraphCanvas
from python_app.output_verifier import (
    make_check_bucket_pipeline_step,
    make_finish_pipeline_step,
    make_interactive_test_ac_pipeline_step,
    make_interactive_test_wrong_pipeline_step,
    make_run_ac_pc2_pipeline_step,
    make_verify_outputs_pipeline_step,
)
from python_app.output_verifier import (
    test_interactive_ac_for_problem as verify_interactive_ac_for_problem,
)
from python_app.output_verifier import (
    test_interactive_wrong_for_problem as verify_interactive_wrong_for_problem,
)
from python_app.server import CodeforcesBridgeServer


def _sample_interactive_problem_dir(tmp_path: Path) -> Path:
    prob_dir = tmp_path / "106733" / "B"
    prob_dir.mkdir(parents=True, exist_ok=True)
    (prob_dir / "problem.json").write_text(
        json.dumps(
            {
                "index": "B",
                "name": "Guess the Number",
                "url": "https://codeforces.com/gym/106733/problem/B",
                "time_limit": "1.0 seconds",
                "memory_limit": "256 megabytes",
                "input_output": "standard input / standard output",
            }
        ),
        encoding="utf-8",
    )
    (prob_dir / "statement.md").write_text(
        "# Guess the Number (Interactive)\n"
        "Ask `? x` to learn whether `x <= secret` or `x > secret`.\n"
        "Print `! secret` once known.\n",
        encoding="utf-8",
    )
    (prob_dir / "problem_type.json").write_text(
        json.dumps({"problem_type": "interactive", "is_interactive": True}),
        encoding="utf-8",
    )
    return prob_dir


def _write_guess_interactive_files(
    prob_dir: Path, *, min_secret: int = 1, accept_wrong: bool = False
) -> tuple[Path, Path]:
    """Write self-contained interactive generator, CLICS validator (42=AC, 43=WA), and solutions."""
    int_dir = prob_dir / "interactive"
    inputs_dir = prob_dir / "inputs"
    sol_ac_dir = prob_dir / "solutions" / "AC"
    sol_wa_dir = prob_dir / "solutions" / "WA"
    sol_tle_dir = prob_dir / "solutions" / "TLE"
    sol_re_dir = prob_dir / "solutions" / "RE"
    for d in (int_dir, inputs_dir, sol_ac_dir, sol_wa_dir, sol_tle_dir, sol_re_dir):
        d.mkdir(parents=True, exist_ok=True)

    (inputs_dir / "01_small.in").write_text(f"{min_secret} 32\n7\n", encoding="utf-8")
    (inputs_dir / "02_upper.in").write_text("1 64\n53\n", encoding="utf-8")

    gen_py = int_dir / "generator.py"
    gen_py.write_text(
        "from pathlib import Path\n"
        "out = Path('inputs')\n"
        "out.mkdir(exist_ok=True)\n"
        "(out / '01_small.in').write_text('1 32\\n7\\n', encoding='utf-8')\n"
        "(out / '02_upper.in').write_text('1 64\\n53\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )

    val_py = int_dir / "validator.py"
    accept_check = "if True:" if accept_wrong else "if val == secret:"
    val_py.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "judge_in = Path(sys.argv[1]).read_text(encoding='utf-8').split()\n"
        "feedback_dir = Path(sys.argv[3])\n"
        "feedback_dir.mkdir(parents=True, exist_ok=True)\n"
        "lo, hi, secret = int(judge_in[0]), int(judge_in[1]), int(judge_in[2])\n"
        "\n"
        "def finish(code: int, msg: str) -> None:\n"
        "    (feedback_dir / 'judgemessage.txt').write_text(msg + '\\n', encoding='utf-8')\n"
        "    sys.exit(code)\n"
        "\n"
        "print(f'{lo} {hi}', flush=True)\n"
        "queries = 0\n"
        "while True:\n"
        "    line = sys.stdin.readline()\n"
        "    if not line:\n"
        "        finish(43, 'Unexpected EOF before answer')\n"
        "    parts = line.strip().split()\n"
        "    if len(parts) != 2:\n"
        "        finish(43, f'Malformed line: {line!r}')\n"
        "    op, raw = parts\n"
        "    try:\n"
        "        val = int(raw)\n"
        "    except ValueError:\n"
        "        finish(43, f'Non-integer operand: {raw!r}')\n"
        "    if op == '?':\n"
        "        queries += 1\n"
        "        if queries > 20:\n"
        "            finish(43, 'Too many queries')\n"
        "        print('<=' if val <= secret else '>', flush=True)\n"
        "    elif op == '!':\n"
        f"        {accept_check}\n"
        "            finish(42, f'Correct in {queries} queries')\n"
        "        finish(43, f'Wrong guess {val}, expected {secret}')\n"
        "    else:\n"
        "        finish(43, f'Unknown command {op!r}')\n",
        encoding="utf-8",
    )

    (sol_ac_dir / "ac.py").write_text(
        "lo, hi = map(int, input().split())\n"
        "while lo < hi:\n"
        "    mid = (lo + hi + 1) // 2\n"
        "    print(f'? {mid}', flush=True)\n"
        "    if input().strip() == '<=':\n"
        "        lo = mid\n"
        "    else:\n"
        "        hi = mid - 1\n"
        "print(f'! {lo}', flush=True)\n",
        encoding="utf-8",
    )

    (sol_wa_dir / "wa.py").write_text(
        "lo, _hi = map(int, input().split())\n"
        "print(f'! {lo + 999}', flush=True)\n",
        encoding="utf-8",
    )

    (sol_tle_dir / "tle.py").write_text(
        "import time\n"
        "input()\n"
        "time.sleep(5)\n",
        encoding="utf-8",
    )

    (sol_re_dir / "re.py").write_text(
        "import sys\n"
        "input()\n"
        "sys.exit(7)\n",
        encoding="utf-8",
    )

    return val_py, gen_py


def test_daily_quota_detection_vs_transient_busy() -> None:
    user_free_tier_msg = (
        "Error 429, Message: You exceeded your current quota, please check your plan "
        "and billing details. quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier, "
        "limit: 20, retryDelay:77172s. Please retry in 21h26m12.697515755s., "
        "Status: RESOURCE_EXHAUSTED"
    )
    exc_daily = RuntimeError(user_free_tier_msg)
    assert is_daily_quota_exhausted_error(exc_daily) is True
    assert is_transient_busy_error(exc_daily) is False

    # Short RPM 429 / 503 busy errors must still remain retryable.
    exc_rpm = RuntimeError("HTTP 429 Resource Exhausted (rate limit per minute)")
    exc_busy = RuntimeError("503 UNAVAILABLE: model overloaded")
    assert is_daily_quota_exhausted_error(exc_rpm) is False
    assert is_transient_busy_error(exc_rpm) is True
    assert is_daily_quota_exhausted_error(exc_busy) is False
    assert is_transient_busy_error(exc_busy) is True


@pytest.mark.asyncio
async def test_run_prompt_fails_fast_on_daily_quota_without_sleeping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-hydrogen")
    monkeypatch.setattr("python_app.config.CONFIG_PATH", tmp_path / "missing_cfg.json")
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    (prompts_dir / "detect_problem_type.md").write_text("Detect type.", encoding="utf-8")

    call_count = 0
    sleep_calls: list[float] = []

    class _FakeAgent:
        def __init__(self, _cfg: Any) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def chat(self, _msg: str) -> Any:
            nonlocal call_count
            call_count += 1
            raise RuntimeError(
                "Error 429 RESOURCE_EXHAUSTED: GenerateRequestsPerDayPerProjectPerModel-FreeTier, "
                "limit: 20, retryDelay:77172s. Please retry in 21h26m12s."
            )

    try:
        import google.antigravity  # noqa: F401
    except ImportError:
        import sys
        import types

        class _CfgObj:
            def __init__(self, **_kw: Any) -> None:
                pass

        google_pkg = sys.modules.get("google") or types.ModuleType("google")
        ag_types = types.ModuleType("google.antigravity.types")
        for attr in (
            "Text",
            "Thought",
            "ToolCall",
            "ToolResult",
            "ModelAPIRetryConfig",
            "ModelOutputRetryConfig",
            "RetryConfig",
        ):
            setattr(ag_types, attr, _CfgObj)
        ag_pkg = types.ModuleType("google.antigravity")
        ag_pkg.Agent = _FakeAgent  # type: ignore[attr-defined]
        ag_pkg.CapabilitiesConfig = _CfgObj  # type: ignore[attr-defined]
        ag_pkg.LocalAgentConfig = _CfgObj  # type: ignore[attr-defined]
        ag_pkg.types = ag_types  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "google", google_pkg)
        monkeypatch.setattr(google_pkg, "antigravity", ag_pkg, raising=False)
        monkeypatch.setitem(sys.modules, "google.antigravity", ag_pkg)
        monkeypatch.setitem(sys.modules, "google.antigravity.types", ag_types)

    async def _fake_sleep(secs: float) -> None:
        sleep_calls.append(secs)

    chat_events: list[tuple[str, str, bool]] = []
    with (
        patch("google.antigravity.Agent", _FakeAgent),
        patch("python_app.ai_agent.asyncio.sleep", side_effect=_fake_sleep),
        pytest.raises(RuntimeError, match="Daily API quota exhausted"),
    ):
        await run_prompt_with_agent(
            "detect_problem_type",
            "hi",
            prompts_dir=prompts_dir,
            busy_retry_attempts=8,
            on_chat_event=lambda r, t, a: chat_events.append((r, t, a)),
        )

    assert call_count == 1
    assert sleep_calls == []
    assert any(
        role == "error" and "Daily API quota exhausted" in txt
        for role, txt, _ in chat_events
    )


def test_interactive_prompt_and_extraction() -> None:
    prompt_txt = load_prompt("interactive_validator")
    assert "42" in prompt_txt
    assert "43" in prompt_txt
    assert "judgemessage.txt" in prompt_txt
    assert "flush" in prompt_txt
    assert "<judge_in>" in prompt_txt

    ai_reply = (
        "### interactive/generator.py\n"
        "```python\n"
        "from pathlib import Path\n"
        "out = Path('inputs')\n"
        "out.mkdir(exist_ok=True)\n"
        "(out / '01.in').write_text('1 10\\n5\\n', encoding='utf-8')\n"
        "```\n\n"
        "### interactive/validator.py\n"
        "```python\n"
        "import sys\n"
        "sys.exit(42)\n"
        "```\n"
    )
    gen_code, val_code = extract_interactive_scripts(ai_reply)
    assert "out / '01.in'" in gen_code
    assert "sys.exit(42)" in val_code


@pytest.mark.asyncio
async def test_generate_interactive_suite_with_ai_writes_scripts_and_inputs(
    tmp_path: Path,
) -> None:
    prob_dir = _sample_interactive_problem_dir(tmp_path)
    fake_reply = (
        "```python\n"
        "# generator.py\n"
        "from pathlib import Path\n"
        "Path('inputs').mkdir(exist_ok=True)\n"
        "(Path('inputs') / '01_demo.in').write_text('1 100\\n42\\n', encoding='utf-8')\n"
        "```\n"
        "```python\n"
        "# validator.py\n"
        "import sys\n"
        "sys.exit(42)\n"
        "```\n"
    )
    with patch(
        "python_app.ai_agent.run_prompt_with_agent",
        new=AsyncMock(return_value=fake_reply),
    ):
        res = await generate_interactive_suite_with_ai(prob_dir)

    assert (prob_dir / "interactive" / "generator.py").is_file()
    assert (prob_dir / "interactive" / "validator.py").is_file()
    assert res["files"] == ["01_demo.in"]
    assert res["count"] == 1


def _install_local_pc2_interactive_double(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test double for `run_solutions_in_pc2`: builds real CDP+JAR and evaluates locally."""

    def _fake_run(
        testcases_dir: Path,
        submissions: list[SubmissionSpec],
        *,
        output_dir: Path | None = None,
        timeout_sec: int = 5,
        validator_path: Path | None = None,
        validation_mode: str = "custom interactive",
        execution_mode: str = "interactive",
        cdp_output_dir: Path | None = None,
        log_ext: str = ".interaction.log",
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
        results: list[PC2RunResult] = []
        clics_map = {
            "AC": "Yes",
            "WA": "wrong-answer",
            "TLE": "time-limit-exceeded",
            "RE": "run-time-error",
            "CE": "compilation-error",
            "JE": "judge-error",
        }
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
                    st, msg, log_txt = _run_interactive_testcase(
                        cmd,
                        validator_path,
                        in_f,
                        ans_f if ans_f.is_file() else in_f,
                        fb_dir,
                        cwd=sol_dir,
                        timeout_sec=timeout_sec,
                    )
                    log_path = sol_dir / f"{in_f.stem}{log_ext}"
                    log_path.write_text(log_txt + ("\n" if log_txt else ""), encoding="utf-8")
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


def test_pc2_interactive_runner_and_validator_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_local_pc2_interactive_double(monkeypatch)
    prob_dir = _sample_interactive_problem_dir(tmp_path)
    val_py, _ = _write_guess_interactive_files(prob_dir)
    inputs_dir = prob_dir / "inputs"
    cdp_dir = prob_dir / "interactive" / "cdp" / "config"
    out_dir = prob_dir / "interactive" / "test_out"

    results = run_interactive_in_pc2(
        inputs_dir,
        [
            SubmissionSpec(path=prob_dir / "solutions" / "AC" / "ac.py"),
            SubmissionSpec(path=prob_dir / "solutions" / "WA" / "wa.py"),
            SubmissionSpec(path=prob_dir / "solutions" / "TLE" / "tle.py"),
            SubmissionSpec(path=prob_dir / "solutions" / "RE" / "re.py"),
        ],
        val_py,
        output_dir=out_dir,
        cdp_dir=cdp_dir,
        timeout_sec=1,
    )

    assert len(results) == 4
    verdicts = {r.solution_path.name: r.verdict_line for r in results}
    assert "Yes" in verdicts["ac.py"]
    assert "Correct in" in results[0].judge_message
    assert "wrong-answer" in verdicts["wa.py"]
    assert "Wrong guess" in results[1].judge_message
    assert "time-limit-exceeded" in verdicts["tle.py"]
    assert "run-time-error" in verdicts["re.py"]

    # Check authentic PC^2 CDP package files + embedded CLICS Java bridge generated alongside run.
    problem_yaml = (cdp_dir / "custom" / "problem.yaml").read_text(encoding="utf-8")
    assert "validation: custom" in problem_yaml
    assert "# bridge-mode: interactive (custom interactive)" in problem_yaml
    assert "validatorProg: 'validator/pc2_judge_bridge.jar'" in problem_yaml
    assert "use-clics-custom-validator-interface: true" in problem_yaml
    assert (cdp_dir / "custom" / "output_validators" / "validator" / "validator.py").is_file()
    assert (cdp_dir / "custom" / "output_validators" / "validator" / "pc2_judge_bridge.jar").is_file()

    # Check standalone run_custom_validator helper directly against exit 42/43 validator.
    dummy_val = tmp_path / "std_val.py"
    dummy_val.write_text(
        "import sys\nfrom pathlib import Path\n"
        "Path(sys.argv[3]).mkdir(parents=True, exist_ok=True)\n"
        "(Path(sys.argv[3]) / 'judgemessage.txt').write_text('ok\\n', encoding='utf-8')\n"
        "sys.exit(42)\n",
        encoding="utf-8",
    )
    work_dir = tmp_path / "work"
    (work_dir / "executesite1judge1").mkdir(parents=True)
    for idx, in_f in enumerate(sorted(inputs_dir.glob("*.in"))):
        in_f.with_suffix(".ans").write_text("42\n", encoding="utf-8")
        (work_dir / "executesite1judge1" / f"teamoutput.{idx}.txt").write_text(
            "42\n", encoding="utf-8"
        )
    v_verdict, v_details = run_custom_validator(dummy_val, work_dir, inputs_dir)
    assert v_verdict == "Yes"
    assert len(v_details) == 2


@pytest.mark.asyncio
async def test_interactive_ac_and_wrong_checks_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_local_pc2_interactive_double(monkeypatch)
    prob_dir = _sample_interactive_problem_dir(tmp_path)
    _write_guess_interactive_files(prob_dir)

    ac_res = await verify_interactive_ac_for_problem(prob_dir)
    assert ac_res["matched_count"] == 1
    assert ac_res["warning_count"] == 0
    assert (prob_dir / "interactive" / "ac_summary.json").is_file()

    wrong_res = await verify_interactive_wrong_for_problem(prob_dir)
    assert wrong_res["checked_count"] == 3
    assert wrong_res["unexpected_ac_count"] == 0
    assert (prob_dir / "interactive" / "wrong_summary.json").is_file()


def _make_contest_prob(index: str) -> tuple[DetectedContest, DetectedProblem, ParsedTarget]:
    contest = DetectedContest(
        contest_id=106733,
        kind="gym",
        title="Gym Demo",
        url="https://codeforces.com/gym/106733",
        base_path="/gym/106733",
    )
    prob = DetectedProblem(
        index=index,
        name=f"Problem {index}",
        url=f"https://codeforces.com/gym/106733/problem/{index}",
    )
    target = ParsedTarget(kind="gym", contest_id=106733)
    return contest, prob, target


@pytest.mark.asyncio
async def test_branched_graph_routes_standard_and_interactive_to_end_with_cycles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_local_pc2_interactive_double(monkeypatch)
    dumper = ContestDumper(CodeforcesBridgeServer())

    # 1) Interactive path + repair cycles (AC fails -> interactive_setup, then WA passes -> interactive_setup)
    prob_dir = _sample_interactive_problem_dir(tmp_path)
    _write_guess_interactive_files(prob_dir)
    contest, prob, _ = _make_contest_prob("B")

    setup_calls: list[dict[str, Any] | None] = []

    async def _fake_gen_int(
        p_dir: Path, feedback: dict[str, Any] | None = None, **_kw: Any
    ) -> dict[str, Any]:
        setup_calls.append(feedback)
        val_py = p_dir / "interactive" / "validator.py"
        if feedback is None:
            # First run: broken validator rejects AC immediately with exit 43.
            val_py.write_text("import sys\nsys.exit(43)\n", encoding="utf-8")
        elif feedback.get("mode") == "ac_failed":
            # Second run: speaks Guess protocol properly so AC exits 0,
            # BUT overly permissive check accepts wrong guesses too (exit 42)!
            _write_guess_interactive_files(p_dir, accept_wrong=True)
            (p_dir / "solutions" / "TLE" / "tle.py").write_text(
                "import sys\ninput()\nsys.exit(1)\n", encoding="utf-8"
            )
        else:
            # Third run (after wrong_passed): install strict working CLICS validator!
            _write_guess_interactive_files(p_dir, accept_wrong=False)
            (p_dir / "solutions" / "TLE" / "tle.py").write_text(
                "import sys\ninput()\nsys.exit(1)\n", encoding="utf-8"
            )
        return {
            "generator_path": str(p_dir / "interactive" / "generator.py"),
            "validator_path": str(val_py),
            "files": ["01_small.in", "02_upper.in"],
            "count": 2,
        }

    steps = [
        PipelineStep(
            "detect_type",
            "Detect Type (AI)",
            lambda _c: asyncio.sleep(0, result="interactive [INTERACTIVE]"),
        ),
        PipelineStep(
            "dump_solutions",
            "Dump Solutions",
            lambda _c: asyncio.sleep(0, result="AC:1 WA:1 TLE:1 RE:1"),
        ),
        PipelineStep(
            "generate_tests",
            "Gen Tests",
            lambda _c: asyncio.sleep(0, result="std"),
            branch="standard",
        ),
        make_run_ac_pc2_pipeline_step(),
        make_verify_outputs_pipeline_step(),
        make_check_bucket_pipeline_step("WA"),
        make_check_bucket_pipeline_step("TLE"),
        make_check_bucket_pipeline_step("RE"),
        make_interactive_setup_pipeline_step(),
        make_interactive_test_ac_pipeline_step(),
        make_interactive_test_wrong_pipeline_step(),
        make_finish_pipeline_step(),
    ]
    # Keep TLE fast inside interactive_test_wrong (genuine 1s timeout is tested above).
    (prob_dir / "solutions" / "TLE" / "tle.py").write_text(
        "import sys\ninput()\nsys.exit(1)\n", encoding="utf-8"
    )

    flow = dumper.build_initial_flows(
        DetectedContest(106733, "gym", None, "Gym Demo", "", "", [prob]),
        tmp_path,
        extra_steps=steps,
        use_cache=False,
    )["B"]

    assert any(
        e.get("kind") == "branch" and e.get("target") == "generate_tests"
        for e in flow.edges
    )
    assert any(
        e.get("kind") == "branch" and e.get("target") == "interactive_setup"
        for e in flow.edges
    )
    assert any(
        e.get("kind") == "next" and e.get("target") == "finish" for e in flow.edges
    )
    assert any(
        e.get("kind") == "cycle" and e.get("target") == "interactive_setup"
        for e in flow.edges
    )

    with patch(
        "python_app.ai_agent.generate_interactive_suite_with_ai",
        side_effect=_fake_gen_int,
    ):
        done_flow = await dumper.run_problem_steps(
            contest,
            prob,
            flow,
            steps,
            contest_dir=prob_dir.parent,
            options=DumpOptions(use_cache=False, max_repair_cycles=3),
        )

    assert done_flow.overall_status == "done"
    assert len(setup_calls) == 3
    assert setup_calls[0] is None
    assert setup_calls[1] and setup_calls[1]["mode"] == "ac_failed"
    assert setup_calls[2] and setup_calls[2]["mode"] == "wrong_passed"
    assert done_flow.cycle_count == 2
    by_key = {s.key: s for s in done_flow.steps}
    assert by_key["generate_tests"].status == "skipped"
    assert by_key["check_wa"].status == "skipped"
    assert by_key["interactive_setup"].status == "done"
    assert by_key["interactive_test_ac"].status == "done"
    assert by_key["interactive_test_wrong"].status == "done"
    assert by_key["finish"].status == "done"
    assert "interactive path" in by_key["finish"].detail

    # 2) Standard problem path skips all interactive nodes and converges at End.
    std_dir = tmp_path / "106733" / "A"
    std_dir.mkdir(parents=True, exist_ok=True)
    (std_dir / "problem.json").write_text('{"index": "A"}', encoding="utf-8")
    (std_dir / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard", "is_interactive": False}),
        encoding="utf-8",
    )
    prob_a = DetectedProblem(
        index="A",
        name="Standard Problem",
        url="https://codeforces.com/gym/106733/problem/A",
    )
    ran_std: list[str] = []

    async def _run_std_step(name: str) -> str:
        ran_std.append(name)
        return "ok"

    std_steps = [
        PipelineStep(
            "detect_type",
            "Detect Type (AI)",
            lambda _c: asyncio.sleep(0, result="standard"),
        ),
        PipelineStep(
            "dump_solutions",
            "Dump Solutions",
            lambda _c: asyncio.sleep(0, result="AC:1"),
        ),
        PipelineStep(
            "generate_tests",
            "Gen Tests",
            lambda _c: _run_std_step("generate_tests"),
            branch="standard",
        ),
        PipelineStep(
            "run_ac_pc2",
            "Run AC",
            lambda _c: _run_std_step("run_ac_pc2"),
            branch="standard",
        ),
        PipelineStep(
            "interactive_setup",
            "Interactive",
            lambda _c: _run_std_step("interactive_setup"),
            branch="interactive",
        ),
        make_finish_pipeline_step(),
    ]
    std_flow = dumper.build_initial_flows(
        DetectedContest(106733, "gym", None, "Gym Demo", "", "", [prob_a]),
        tmp_path,
        extra_steps=std_steps,
        use_cache=False,
    )["A"]
    done_std = await dumper.run_problem_steps(
        contest,
        prob_a,
        std_flow,
        std_steps,
        contest_dir=std_dir.parent,
        options=DumpOptions(use_cache=False),
    )
    assert ran_std == ["generate_tests", "run_ac_pc2"]
    std_by_key = {s.key: s for s in done_std.steps}
    assert std_by_key["interactive_setup"].status == "skipped"
    assert std_by_key["finish"].status == "done"
    assert "standard path" in std_by_key["finish"].detail


def test_gui_branched_canvas_and_interactive_toggle(tmp_path: Path) -> None:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")

    root.withdraw()
    root_ref: tk.Tk | None = root
    canvas_ref: PipelineGraphCanvas | None = None
    try:
        dumper = ContestDumper(CodeforcesBridgeServer())
        steps = [
            PipelineStep("detect_type", "Detect Type (AI)", lambda _c: asyncio.sleep(0, result="")),
            PipelineStep("dump_solutions", "Dump Solutions", lambda _c: asyncio.sleep(0, result="")),
            PipelineStep("generate_tests", "Gen Tests", lambda _c: asyncio.sleep(0, result=""), branch="standard"),
            PipelineStep(
                "check_wa",
                "Check WA",
                lambda _c: asyncio.sleep(0, result=""),
                cycle_targets=("generate_tests",),
                branch="standard",
            ),
            PipelineStep("interactive_setup", "Int Gen+Val", lambda _c: asyncio.sleep(0, result=""), branch="interactive"),
            PipelineStep(
                "interactive_test_ac",
                "Int AC",
                lambda _c: asyncio.sleep(0, result=""),
                cycle_targets=("interactive_setup",),
                branch="interactive",
            ),
            PipelineStep(
                "interactive_test_wrong",
                "Int Wrong",
                lambda _c: asyncio.sleep(0, result=""),
                cycle_targets=("interactive_setup",),
                branch="interactive",
            ),
            make_finish_pipeline_step(),
        ]
        flow = ProblemFlowState(
            index="B",
            overall_status="done",
            steps=[
                StepRecord(s.key, s.label, "skipped" if s.branch == "standard" else "done")
                for s in steps
            ],
            edges=dumper.get_pipeline_edges(steps),
        )
        canvas_ref = PipelineGraphCanvas(root)
        canvas_ref.pack()
        canvas_ref.update_flow(flow)
        root.update_idletasks()
        assert "finish" in canvas_ref._node_boxes
        assert "interactive_setup" in canvas_ref._node_boxes
        assert "generate_tests" in canvas_ref._node_boxes
    finally:
        canvas_ref = None
        if root_ref is not None:
            root_ref.destroy()
            root_ref = None
        del root
        gc.collect()

    from python_app.gui import CodeforcesDumperApp

    cfg_path = tmp_path / "config.json"
    app: CodeforcesDumperApp | None = CodeforcesDumperApp(
        port=0, default_output_dir=tmp_path, config_path=cfg_path
    )
    try:
        app.root.withdraw()
        # All workflow nodes are ON by default
        assert all(app.get_node_states().values()) is True
        assert app.enable_interactive_pipeline is True
        default_keys = [s.key for s in app._extra_steps()]
        assert default_keys == [
            "detect_type",
            "pdf_extract",
            "dump_solutions",
            "generate_tests",
            "run_ac_pc2",
            "verify_outputs",
            "check_wa",
            "check_tle",
            "check_re",
            "checker_setup",
            "checker_test_ac",
            "checker_test_wrong",
            "interactive_setup",
            "interactive_test_ac",
            "interactive_test_wrong",
            "comm_setup",
            "comm_test_ac",
            "comm_test_wrong",
            "output_only_setup",
            "output_only_test_ac",
            "output_only_test_wrong",
            "finish",
        ]

        # Turn off optional nodes & special branches and verify changes persist on disk
        for key in (
            "enable_pdf_extract",
            "enable_run_ac_pc2",
            "enable_verify_outputs",
            "enable_check_wa",
            "enable_check_tle",
            "enable_check_re",
            "enable_custom_checker_pipeline",
            "enable_interactive_pipeline",
            "enable_communication_pipeline",
            "enable_output_only_pipeline",
        ):
            app._on_node_toggled(key, False)
        assert [s.key for s in app._extra_steps()] == [
            "detect_type",
            "generate_tests",
            "dump_solutions",
        ]

        app._on_node_toggled("enable_interactive_pipeline", True)
        assert [s.key for s in app._extra_steps()] == [
            "detect_type",
            "dump_solutions",
            "generate_tests",
            "interactive_setup",
            "interactive_test_ac",
            "interactive_test_wrong",
            "finish",
        ]
    finally:
        if app is not None:
            app.runtime.stop()
            app.root.destroy()
            app = None
        gc.collect()
