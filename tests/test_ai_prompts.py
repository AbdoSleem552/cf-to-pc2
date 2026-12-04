from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Self
from unittest.mock import AsyncMock, patch

import pytest

from python_app.ai_agent import (
    PROMPTS_DIR,
    build_problem_analysis_message,
    detect_problem_type_with_ai,
    extract_json_object,
    is_transient_busy_error,
    list_prompts,
    load_prompt,
    make_detect_type_pipeline_step,
    run_prompt_with_agent,
)
from python_app.cf_parser import DetectedContest, DetectedProblem, ParsedTarget
from python_app.config import (
    AppConfig,
    load_config,
    resolve_gemini_api_key,
    resolve_gemini_model,
    save_config,
)
from python_app.dumper import DumpOptions, ProblemContext, ProblemFlowState
from python_app.server import CodeforcesBridgeServer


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
        "python_app.ai_agent.run_prompt_with_agent",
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
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from google.antigravity.types import Text, Thought

    monkeypatch.setenv("GEMINI_API_KEY", "dummy-key")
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
