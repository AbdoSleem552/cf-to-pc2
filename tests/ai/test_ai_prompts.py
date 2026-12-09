from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Self
from unittest.mock import AsyncMock, patch

import pytest

from python_app.ai import (
    PROMPTS_DIR,
    build_problem_analysis_message,
    build_test_generator_message,
    detect_problem_type_with_ai,
    extract_json_object,
    extract_python_code,
    generate_standard_tests_with_ai,
    is_transient_busy_error,
    list_prompts,
    load_prompt,
    make_detect_type_pipeline_step,
    make_generate_tests_pipeline_step,
    run_prompt_with_agent,
)
from python_app.bridge import CodeforcesBridgeServer
from python_app.cf import DetectedContest, DetectedProblem, ParsedTarget
from python_app.core import (
    AppConfig,
    load_config,
    resolve_gemini_api_key,
    resolve_gemini_model,
    save_config,
)
from python_app.pipeline import DumpOptions, ProblemContext, ProblemFlowState, SkipStep


def test_prompts_directory_contains_detect_problem_type() -> None:
    prompts = list_prompts()
    assert "detect_problem_type" in prompts

    text = load_prompt("detect_problem_type")
    assert "is_interactive" in text
    assert "interactive" in text.lower()
    assert (PROMPTS_DIR / "detect_problem_type.md").is_file()


def test_extract_json_object_parses_raw_and_fenced_json() -> None:
    fenced = 'Result:\n```json\n{"problem_type": "interactive", "is_interactive": true}\n```'
    assert extract_json_object(fenced) == {
        "problem_type": "interactive",
        "is_interactive": True,
    }

    raw = '{"problem_type": "standard", "is_interactive": false}'
    assert extract_json_object(raw)["is_interactive"] is False


def test_build_problem_analysis_message_reads_dumped_files(tmp_path: Path) -> None:
    prob_dir = tmp_path / "A"
    prob_dir.mkdir()
    (prob_dir / "problem.json").write_text(
        json.dumps(
            {
                "index": "A",
                "name": "Guess the Number",
                "time_limit": "1 second",
                "memory_limit": "256 megabytes",
                "samples": [],
            }
        ),
        encoding="utf-8",
    )
    (prob_dir / "statement.md").write_text(
        "# A. Guess the Number\n\nThis is an interactive problem. Flush stdout after each query.",
        encoding="utf-8",
    )

    msg = build_problem_analysis_message(prob_dir)
    assert "Guess the Number" in msg
    assert "interactive problem" in msg


@pytest.mark.asyncio
async def test_detect_problem_type_with_ai_and_pipeline_step(tmp_path: Path) -> None:
    prob_dir = tmp_path / "A"
    prob_dir.mkdir()
    (prob_dir / "problem.json").write_text(
        json.dumps({"index": "A", "name": "Interactive Demo", "samples": []}),
        encoding="utf-8",
    )
    (prob_dir / "statement.md").write_text(
        "# A. Interactive Demo\n\nThis is an interactive problem.",
        encoding="utf-8",
    )

    fake_ai_reply = json.dumps(
        {
            "problem_index": "A",
            "problem_name": "Interactive Demo",
            "problem_type": "interactive",
            "is_interactive": True,
            "has_multiple_test_cases": False,
            "checker_type": "custom_interactor",
            "float_epsilon": None,
            "io_mode": {"input": "stdin", "output": "stdout"},
            "query_limit": 30,
            "pc2_notes": ["Requires interactor"],
            "evidence": ["This is an interactive problem."],
            "confidence": "high",
        }
    )

    with patch(
        "python_app.ai.generation.run_prompt_with_agent",
        new=AsyncMock(return_value=fake_ai_reply),
    ) as mock_run:
        res: dict[str, Any] = await detect_problem_type_with_ai(prob_dir)
        assert res["is_interactive"] is True
        assert res["problem_type"] == "interactive"
        assert (prob_dir / "problem_type.json").is_file()
        assert mock_run.await_count == 1

        step = make_detect_type_pipeline_step()
        ctx = ProblemContext(
            contest=DetectedContest(
                contest_id=106733,
                kind="gym",
                title="Test Gym",
                url="https://codeforces.com/gym/106733",
                base_path="/gym/106733",
            ),
            problem=DetectedProblem(
                index="A",
                name="Interactive Demo",
                url="https://codeforces.com/gym/106733/problem/A",
            ),
            target=ParsedTarget(kind="gym", contest_id=106733),
            contest_dir=tmp_path,
            problem_dir=prob_dir,
            server=CodeforcesBridgeServer(),
            options=DumpOptions(),
            flow=ProblemFlowState(index="A"),
        )
        summary = await step.handler(ctx)
        assert summary == "interactive [INTERACTIVE]"
        assert "problem_type.json" in ctx.flow.saved_files


def test_config_file_load_save_and_api_key_resolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(
        gemini_api_key="test-key-from-config",
        gemini_model="gemini-4-hydrogen",
        bridge_port=9001,
    )
    save_config(cfg, cfg_path)

    loaded = load_config(cfg_path)
    assert loaded.gemini_api_key == "test-key-from-config"
    assert loaded.bridge_port == 9001
    assert resolve_gemini_api_key(config_path=cfg_path) == "test-key-from-config"
    assert resolve_gemini_model(config_path=cfg_path) == "gemini-4-hydrogen"
    assert resolve_gemini_api_key(explicit_key="override-key", config_path=cfg_path) == "override-key"

    # Empty key in config falls back to GEMINI_API_KEY env var, or raises if neither is set.
    save_config(AppConfig(gemini_api_key=""), cfg_path)
    with pytest.raises(RuntimeError, match="config.json"):
        resolve_gemini_api_key(config_path=cfg_path)

    monkeypatch.setenv("GEMINI_API_KEY", "env-fallback-key")
    assert resolve_gemini_api_key(config_path=cfg_path) == "env-fallback-key"


def test_is_transient_busy_error() -> None:
    assert is_transient_busy_error(RuntimeError("HTTP 429 Resource Exhausted"))
    assert is_transient_busy_error(RuntimeError("503 Model is busy, please try again"))
    assert not is_transient_busy_error(ValueError("Invalid JSON schema"))


@pytest.mark.asyncio
async def test_run_prompt_retries_on_busy_model_and_emits_live_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    try:
        from google.antigravity.types import Text, Thought
    except ImportError:
        import sys
        import types
        from dataclasses import dataclass

        @dataclass
        class _StubText:
            step_index: int = 0
            text: str = ""

        @dataclass
        class _StubThought:
            step_index: int = 0
            text: str = ""

        class _CfgObj:
            def __init__(self, **_kw: Any) -> None:
                pass

        google_pkg = sys.modules.get("google") or types.ModuleType("google")
        ag_types = types.ModuleType("google.antigravity.types")
        ag_types.Text = _StubText  # type: ignore[attr-defined]
        ag_types.Thought = _StubThought  # type: ignore[attr-defined]
        ag_types.ToolCall = _CfgObj  # type: ignore[attr-defined]
        ag_types.ToolResult = _CfgObj  # type: ignore[attr-defined]
        ag_types.ModelAPIRetryConfig = _CfgObj  # type: ignore[attr-defined]
        ag_types.ModelOutputRetryConfig = _CfgObj  # type: ignore[attr-defined]
        ag_types.RetryConfig = _CfgObj  # type: ignore[attr-defined]

        ag_pkg = types.ModuleType("google.antigravity")
        ag_pkg.Agent = _CfgObj  # type: ignore[attr-defined]
        ag_pkg.CapabilitiesConfig = _CfgObj  # type: ignore[attr-defined]
        ag_pkg.LocalAgentConfig = _CfgObj  # type: ignore[attr-defined]
        ag_pkg.types = ag_types  # type: ignore[attr-defined]

        monkeypatch.setitem(sys.modules, "google", google_pkg)
        monkeypatch.setattr(google_pkg, "antigravity", ag_pkg, raising=False)
        monkeypatch.setitem(sys.modules, "google.antigravity", ag_pkg)
        monkeypatch.setitem(sys.modules, "google.antigravity.types", ag_types)
        Text, Thought = _StubText, _StubThought

    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-hydrogen")
    monkeypatch.setattr("python_app.core.config.CONFIG_PATH", tmp_path / "missing_cfg.json")
    attempts = 0

    class _FakeResponse:
        @property
        def chunks(self) -> Any:
            async def _gen() -> Any:
                yield Thought(step_index=0, text="Checking interactive cues...")
                yield Text(step_index=0, text='{"problem_type": ')
                yield Text(step_index=0, text='"interactive", "is_interactive": true}')

            return _gen()

    class _FakeAgent:
        def __init__(self, _cfg: Any) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def chat(self, _prompt: str) -> _FakeResponse:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("503 Service Unavailable: model is busy")
            return _FakeResponse()

    events: list[tuple[str, str, bool]] = []

    with patch("google.antigravity.Agent", _FakeAgent):
        result = await run_prompt_with_agent(
            "detect_problem_type",
            "Analyze problem A",
            busy_retry_attempts=3,
            busy_retry_initial_delay_s=0.5,
            on_chat_event=lambda r, t, a: events.append((r, t, a)),
        )

    assert attempts == 2
    assert extract_json_object(result)["is_interactive"] is True
    roles = [r for r, _, _ in events]
    assert "prompt" in roles
    assert "retry" in roles
    assert "thought" in roles
    assert "model" in roles


def test_standard_test_prompt_and_extract_python_code() -> None:
    prompts = list_prompts()
    assert "generate_tests_standard" in prompts
    prompt_text = load_prompt("generate_tests_standard")
    assert "sys.argv[1]" in prompt_text
    assert "inputs" in prompt_text.lower()

    raw = (
        "Explanation\n```python\n"
        "import sys\nfrom pathlib import Path\n"
        "Path(sys.argv[1]).mkdir(parents=True, exist_ok=True)\n"
        "```\n"
    )
    extracted = extract_python_code(raw)
    assert "Path(sys.argv[1])" in extracted

    with pytest.raises(ValueError, match="valid Python"):
        extract_python_code("```python\ndef broken(:\n```")

    # Unclosed trailing fence after prose should still extract cleanly.
    unclosed = (
        "Here's the overview:\n### Overview\n"
        "```python\nimport sys\nprint(sys.argv[1])\n"
    )
    assert "print(sys.argv[1])" in extract_python_code(unclosed)

    # Prose-only output should raise a clear prose-only error instead of line 1 string error.
    with pytest.raises(ValueError, match="prose only"):
        extract_python_code(
            "Here's the failure modes:\n### Overview of Failure Modes Handled:\n1. Minimum..."
        )


@pytest.mark.asyncio
async def test_generate_standard_tests_executes_generator_into_inputs_dir(
    tmp_path: Path,
) -> None:
    prob_dir = tmp_path / "106733" / "A"
    (prob_dir / "samples").mkdir(parents=True)
    (prob_dir / "problem.json").write_text(
        json.dumps({"index": "A", "name": "Sum", "samples": [{"index": 1}]}),
        encoding="utf-8",
    )
    (prob_dir / "statement.md").write_text(
        "# A. Sum\n\nGiven n, output sum.", encoding="utf-8"
    )
    (prob_dir / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard", "is_interactive": False}),
        encoding="utf-8",
    )
    (prob_dir / "samples" / "1.in").write_text("1\n5\n", encoding="utf-8")

    msg = build_test_generator_message(prob_dir)
    assert "samples/1.in" in msg
    assert "Sum" in msg

    fake_generator_reply = """```python
import sys
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
(out / "01_min.in").write_text("1\\n1\\n", encoding="utf-8")
(out / "02_large.in").write_text("1\\n100000\\n", encoding="utf-8")
print("Generated 2 tests")
```"""

    with patch(
        "python_app.ai.generation.run_prompt_with_agent",
        new=AsyncMock(return_value=fake_generator_reply),
    ):
        res = await generate_standard_tests_with_ai(prob_dir)
        assert res["count"] == 2
        assert res["files"] == ["01_min.in", "02_large.in"]
        assert (prob_dir / "generator.py").is_file()
        assert (prob_dir / "inputs" / "01_min.in").read_text(encoding="utf-8") == "1\n1\n"
        assert (prob_dir / "inputs" / "02_large.in").read_text(encoding="utf-8") == "1\n100000\n"

        # Interactive problems should be skipped cleanly by the standard test generator.
        (prob_dir / "problem_type.json").write_text(
            json.dumps({"problem_type": "interactive", "is_interactive": True}),
            encoding="utf-8",
        )
        step = make_generate_tests_pipeline_step()
        ctx = ProblemContext(
            contest=DetectedContest(
                contest_id=106733,
                kind="gym",
                title="Test Gym",
                url="https://codeforces.com/gym/106733",
                base_path="/gym/106733",
            ),
            problem=DetectedProblem(
                index="A",
                name="Sum",
                url="https://codeforces.com/gym/106733/problem/A",
            ),
            target=ParsedTarget(kind="gym", contest_id=106733),
            contest_dir=tmp_path / "106733",
            problem_dir=prob_dir,
            server=CodeforcesBridgeServer(),
            options=DumpOptions(),
            flow=ProblemFlowState(index="A"),
        )
        with pytest.raises(SkipStep, match="interactive"):
            await step.handler(ctx)


@pytest.mark.asyncio
async def test_generate_standard_tests_retries_when_ai_returns_prose_only(
    tmp_path: Path,
) -> None:
    prob_dir = tmp_path / "106733" / "C"
    prob_dir.mkdir(parents=True)
    (prob_dir / "problem.json").write_text(
        json.dumps({"index": "C", "name": "Shortest Path", "samples": []}),
        encoding="utf-8",
    )
    (prob_dir / "statement.md").write_text(
        "# C. Shortest Path\n\nFind shortest path.", encoding="utf-8"
    )
    (prob_dir / "problem_type.json").write_text(
        json.dumps({"problem_type": "standard", "is_interactive": False}),
        encoding="utf-8",
    )

    prose_only = (
        "### Overview of Failure Modes Handled:\n"
        "1. **Minimum Constraints (`01_min_edge.in`)**: N=2, S=1.\n"
        "2. **Large Stress Tests (`11_large_sparse.in`)**: Dijkstra's algorithm."
    )
    valid_reply = """```python
import sys
from pathlib import Path

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
(out / "01_min_edge.in").write_text("2 1\\n1 2 5\\n", encoding="utf-8")
```"""

    events: list[tuple[str, str, bool]] = []
    mock_run = AsyncMock(side_effect=[prose_only, valid_reply])
    with patch("python_app.ai.generation.run_prompt_with_agent", new=mock_run):
        res = await generate_standard_tests_with_ai(
            prob_dir,
            on_chat_event=lambda r, t, a: events.append((r, t, a)),
        )

    assert mock_run.await_count == 2
    assert res["files"] == ["01_min_edge.in"]
    assert any(r == "retry" for r, _, _ in events)
