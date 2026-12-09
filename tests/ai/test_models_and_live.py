from __future__ import annotations

import gc
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import pytest
from aiohttp import web

from ai_bridge.backends import (
    ModelBackend,
    ModelRequest,
    get_backend,
    is_live_interaction_done,
    list_google_models,
    register_backend,
)
from ai_bridge.backends import (
    test_model_profile as probe_model_profile,
)
from python_app.ai import run_prompt_with_agent
from python_app.core import (
    AppConfig,
    ModelProfile,
    load_config,
    remove_model_profile,
    resolve_active_model_profile,
    save_config,
    upsert_model_profile,
)
from python_app.ui import DearPyGuiStudioApp


def test_model_profile_config_roundtrip_and_resolution(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = load_config(cfg_path)
    ids = {m.id for m in cfg.models}
    assert "gemini-4-hydrogen" in ids
    assert "gemini-4-live" in ids
    assert "gemini-3.8-live" in ids

    custom = ModelProfile(
        id="local-qwen",
        name="Local Qwen 2.5",
        backend="openai_compatible",
        model_id="qwen2.5-coder:32b",
        base_url="http://127.0.0.1:11434/v1",
        api_key="local-key",
    )
    upsert_model_profile(cfg, custom, set_active=True)
    save_config(cfg, cfg_path)

    reloaded = load_config(cfg_path)
    assert reloaded.active_model_profile == "local-qwen"
    assert reloaded.gemini_model == "qwen2.5-coder:32b"

    resolved = resolve_active_model_profile(config_path=cfg_path)
    assert resolved.backend == "openai_compatible"
    assert resolved.base_url == "http://127.0.0.1:11434/v1"

    # Uncatalogued live model auto-infers genai_live + v1beta (+ MINIMAL only for gemini-4-live)
    inferred_live = resolve_active_model_profile(
        explicit_model="gemini-4-custom-live", config_path=cfg_path
    )
    assert inferred_live.backend == "genai_live"
    assert inferred_live.api_version == "v1beta"
    assert inferred_live.thinking_level == ""

    inferred_g4_live = resolve_active_model_profile(
        explicit_model="gemini-4-live-preview", config_path=cfg_path
    )
    assert inferred_g4_live.backend == "genai_live"
    assert inferred_g4_live.thinking_level == "MINIMAL"

    remove_model_profile(reloaded, "local-qwen")
    save_config(reloaded, cfg_path)
    after_remove = load_config(cfg_path)
    assert "local-qwen" not in {m.id for m in after_remove.models}
    assert after_remove.active_model_profile != "local-qwen"


@pytest.mark.asyncio
async def test_gemini_live_backend_streaming_and_completion(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(gemini_api_key="live-test-key", gemini_model="gemini-4-live")
    save_config(cfg, cfg_path)
    monkeypatch.setattr("python_app.core.config.CONFIG_PATH", cfg_path)
    monkeypatch.setattr("ai_bridge.backends.resolve_gemini_api_key", lambda k=None, config_path=None: "live-test-key")

    captured: dict[str, Any] = {}

    class _FakeInteractionStatus:
        INTERACTION_STATUS_UNSPECIFIED = "UNSPECIFIED"
        IN_PROGRESS = "IN_PROGRESS"
        IDLE = "IDLE"

    class _FakeThinkingLevel:
        def __init__(self, value: str) -> None:
            self.value = value

        def __eq__(self, other: object) -> bool:
            return isinstance(other, _FakeThinkingLevel) and self.value == other.value

    class _FakeSession:
        async def send_client_content(
            self, *, turns: Any = None, turn_complete: bool = True
        ) -> None:
            captured["turns"] = turns
            captured["turn_complete"] = turn_complete

        async def receive(self) -> Any:
            # First chunk: thought part + in-progress background reasoning (must NOT stop yet!)
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=SimpleNamespace(
                        parts=[SimpleNamespace(thought=True, text="Thinking... ")]
                    ),
                    output_transcription=SimpleNamespace(text='{"problem_type": '),
                    interaction_status=_FakeInteractionStatus.IN_PROGRESS,
                    turn_complete=True,
                )
            )
            # Final chunk: remaining transcript + IDLE interaction_status
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=None,
                    output_transcription=SimpleNamespace(text='"standard"}'),
                    interaction_status=_FakeInteractionStatus.IDLE,
                    turn_complete=True,
                )
            )
            yield SimpleNamespace(
                server_content=SimpleNamespace(
                    model_turn=None,
                    output_transcription=SimpleNamespace(text="SHOULD_NOT_READ"),
                    interaction_status=_FakeInteractionStatus.IDLE,
                    turn_complete=True,
                )
            )

    class _FakeLiveCtx:
        async def __aenter__(self) -> _FakeSession:
            return _FakeSession()

        async def __aexit__(self, *args: object) -> None:
            return None

    class _FakeClient:
        def __init__(self, *, api_key: str, http_options: dict[str, Any] | None = None) -> None:
            captured["api_key"] = api_key
            captured["http_options"] = http_options
            self.aio = SimpleNamespace(
                live=SimpleNamespace(connect=self._connect)
            )

        def _connect(self, *, model: str, config: Any = None) -> _FakeLiveCtx:
            captured["model"] = model
            captured["config"] = config
            return _FakeLiveCtx()

    fake_types = SimpleNamespace(
        InteractionStatus=_FakeInteractionStatus,
        ThinkingLevel=_FakeThinkingLevel,
        ThinkingConfig=lambda **kw: ("ThinkingConfig", kw),
        AudioTranscriptionConfig=lambda **kw: ("AudioTranscriptionConfig", kw),
        Part=lambda **kw: ("Part", kw),
        Content=lambda **kw: ("Content", kw),
        LiveConnectConfig=lambda **kw: SimpleNamespace(**kw),
    )
    fake_genai_mod = SimpleNamespace(Client=_FakeClient, types=fake_types)
    fake_google_pkg = SimpleNamespace(genai=fake_genai_mod)
    monkeypatch.setitem(sys.modules, "google", fake_google_pkg)
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai_mod)
    monkeypatch.setitem(sys.modules, "google.genai.types", fake_types)

    events: list[tuple[str, str, bool]] = []
    tokens: list[str] = []
    reply = await run_prompt_with_agent(
        "detect_problem_type",
        "Classify this task",
        model="gemini-4-live",
        on_token=tokens.append,
        on_chat_event=lambda r, t, a: events.append((r, t, a)),
    )

    assert reply == '{"problem_type": "standard"}'
    assert tokens == ['{"problem_type": ', '"standard"}']
    assert captured["api_key"] == "live-test-key"
    assert captured["http_options"] == {"api_version": "v1beta"}
    assert captured["model"] == "gemini-4-live"
    assert captured["config"].response_modalities == ["AUDIO"]
    assert captured["config"].thinking_config == (
        "ThinkingConfig",
        {"thinking_level": _FakeThinkingLevel("MINIMAL")},
    )
    assert any(role == "thought" and "Thinking..." in text for role, text, _ in events)
    assert "SHOULD_NOT_READ" not in reply

    # Verify fallback to turn_complete when interaction_status is UNSPECIFIED
    assert is_live_interaction_done(
        SimpleNamespace(interaction_status="INTERACTION_STATUS_UNSPECIFIED", turn_complete=True)
    )
    assert not is_live_interaction_done(
        SimpleNamespace(interaction_status="IN_PROGRESS", turn_complete=True)
    )


@pytest.mark.asyncio
async def test_gemini_live_strips_preamble_and_continues_truncated_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(gemini_api_key="live-test-key", gemini_model="gemini-4-live")
    upsert_model_profile(
        cfg,
        ModelProfile(
            id="gemini-4-live",
            name="Gemini 4 Live",
            backend="genai_live",
            model_id="gemini-4-live",
            api_version="v1beta",
            thinking_level="MEDIUM",
        ),
        set_active=True,
    )
    save_config(cfg, cfg_path)
    monkeypatch.setattr("python_app.core.config.CONFIG_PATH", cfg_path)
    monkeypatch.setattr(
        "ai_bridge.backends.resolve_gemini_api_key",
        lambda k=None, config_path=None: "live-test-key",
    )

    class _FakeInteractionStatus:
        INTERACTION_STATUS_UNSPECIFIED = "UNSPECIFIED"
        IN_PROGRESS = "IN_PROGRESS"
        IDLE = "IDLE"

    sent_turns: list[Any] = []

    class _FakeSession:
        def __init__(self) -> None:
            self.turn_idx = 0

        async def send_client_content(
            self, *, turns: Any = None, turn_complete: bool = True
        ) -> None:
            sent_turns.append(turns)
            _ = turn_complete

        async def receive(self) -> Any:
            self.turn_idx += 1
            if self.turn_idx == 1:
                yield SimpleNamespace(
                    server_content=SimpleNamespace(
                        model_turn=None,
                        output_transcription=SimpleNamespace(
                            text="Let me analyze the problem details for you."
                        ),
                        interaction_status=_FakeInteractionStatus.IN_PROGRESS,
                        turn_complete=True,
                    )
                )
                yield SimpleNamespace(
                    server_content=SimpleNamespace(
                        model_turn=None,
                        output_transcription=SimpleNamespace(
                            text='{"problem_index": "C", "problem_name": "Two'
                        ),
                        interaction_status=_FakeInteractionStatus.IDLE,
                        turn_complete=True,
                    )
                )
            else:
                yield SimpleNamespace(
                    server_content=SimpleNamespace(
                        model_turn=None,
                        output_transcription=SimpleNamespace(
                            text=' Zeros", "problem_type": "standard"}'
                        ),
                        interaction_status=_FakeInteractionStatus.IDLE,
                        turn_complete=True,
                    )
                )

    class _FakeLiveCtx:
        async def __aenter__(self) -> _FakeSession:
            return _FakeSession()

        async def __aexit__(self, *args: object) -> None:
            return None

    class _FakeClient:
        def __init__(self, *, api_key: str, http_options: dict[str, Any] | None = None) -> None:
            _ = api_key, http_options
            self.aio = SimpleNamespace(
                live=SimpleNamespace(connect=lambda **kw: _FakeLiveCtx())
            )

    fake_types = SimpleNamespace(
        InteractionStatus=_FakeInteractionStatus,
        ThinkingLevel=lambda v: v,
        ThinkingConfig=lambda **kw: ("ThinkingConfig", kw),
        AudioTranscriptionConfig=lambda **kw: kw,
        Part=lambda **kw: ("Part", kw),
        Content=lambda **kw: ("Content", kw),
        LiveConnectConfig=lambda **kw: SimpleNamespace(**kw),
    )
    fake_genai_mod = SimpleNamespace(Client=_FakeClient, types=fake_types)
    monkeypatch.setitem(sys.modules, "google", SimpleNamespace(genai=fake_genai_mod))
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai_mod)
    monkeypatch.setitem(sys.modules, "google.genai.types", fake_types)

    events: list[tuple[str, str, bool]] = []
    reply = await run_prompt_with_agent(
        "detect_problem_type",
        "Classify C",
        model="gemini-4-live",
        on_chat_event=lambda r, t, a: events.append((r, t, a)),
    )

    assert reply.startswith("{")
    assert json.loads(reply) == {
        "problem_index": "C",
        "problem_name": "Two Zeros",
        "problem_type": "standard",
    }
    assert len(sent_turns) == 2
    assert any(
        r == "thought" and "Let me analyze the problem details" in t for r, t, _ in events
    )
    model_text = "".join(t for r, t, _ in events if r == "model")
    assert "Let me analyze" not in model_text


@pytest.mark.asyncio
async def test_gemini_standard_backend_streaming(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg_path = tmp_path / "config.json"
    save_config(AppConfig(gemini_api_key="std-test-key"), cfg_path)
    monkeypatch.setattr("python_app.core.config.CONFIG_PATH", cfg_path)
    monkeypatch.setattr(
        "ai_bridge.backends.resolve_gemini_api_key",
        lambda k=None, config_path=None: "std-test-key",
    )

    class _FakeInteractionsClient:
        def __init__(self, *, api_key: str, http_options: dict[str, Any] | None = None) -> None:
            assert api_key == "std-test-key"

        @property
        def aio(self) -> Any:
            async def _create_interaction(
                *,
                model: str,
                input: str,
                stream: bool = False,
                store: bool = False,
                system_instruction: str = "",
                generation_config: dict[str, Any] | None = None,
            ) -> Any:
                assert model == "gemini-4-carbon"
                assert stream is True
                assert store is False
                assert "code" in system_instruction.lower() or len(system_instruction) > 0
                _ = input, generation_config

                class _FakeAsyncStream:
                    async def __aenter__(self) -> Self:
                        return self

                    async def __aexit__(self, *args: object) -> None:
                        return None

                    async def __aiter__(self) -> Any:
                        yield SimpleNamespace(
                            event_type="step.delta",
                            delta=SimpleNamespace(
                                type="thought_summary",
                                content=SimpleNamespace(text="Reasoning... "),
                            ),
                        )
                        yield SimpleNamespace(
                            event_type="step.delta",
                            delta=SimpleNamespace(type="text", text="Hello "),
                        )
                        # Intermediate hop requires continuation -> must keep reading
                        yield SimpleNamespace(
                            event_type="interaction.completed",
                            interaction=SimpleNamespace(status="requires_continuation"),
                        )
                        yield SimpleNamespace(
                            event_type="step.delta",
                            delta=SimpleNamespace(type="text", text="world!"),
                        )
                        yield SimpleNamespace(
                            event_type="interaction.completed",
                            interaction=SimpleNamespace(status="completed"),
                        )
                        yield SimpleNamespace(
                            event_type="step.delta",
                            delta=SimpleNamespace(type="text", text="TRAILING"),
                        )

                return _FakeAsyncStream()

            return SimpleNamespace(
                interactions=SimpleNamespace(create=_create_interaction)
            )

    fake_genai_mod = SimpleNamespace(Client=_FakeInteractionsClient)
    monkeypatch.setitem(sys.modules, "google", SimpleNamespace(genai=fake_genai_mod))
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai_mod)

    events: list[tuple[str, str, bool]] = []
    out = await run_prompt_with_agent(
        "problem_chat",
        "Say hello",
        model="gemini-4-carbon",
        backend="genai_standard",
        on_chat_event=lambda r, t, a: events.append((r, t, a)),
    )
    assert out == "Hello world!"
    assert "TRAILING" not in out
    assert any(r == "thought" and "Reasoning..." in t for r, t, _ in events)


@pytest.mark.asyncio
async def test_openai_compatible_and_custom_backend_extensibility(tmp_path: Path) -> None:
    received: dict[str, Any] = {}

    async def _handle_chat(request: web.Request) -> web.Response:
        received["auth"] = request.headers.get("Authorization")
        received["body"] = await request.json()
        return web.json_response(
            {
                "choices": [
                    {"message": {"role": "assistant", "content": "Hello from local model!"}}
                ]
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", _handle_chat)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    assert site._server is not None
    port = site._server.sockets[0].getsockname()[1]

    try:
        cfg_path = tmp_path / "config.json"
        cfg = AppConfig()
        profile = ModelProfile(
            id="my-local-llm",
            name="My Local LLM",
            backend="openai_compatible",
            model_id="llama-3.3-70b",
            base_url=f"http://127.0.0.1:{port}/v1",
            api_key="dev-token-123",
        )
        upsert_model_profile(cfg, profile, set_active=True)
        save_config(cfg, cfg_path)

        res = await probe_model_profile(profile, config_path=cfg_path)
        assert res["ok"] is True
        assert res["reply"] == "Hello from local model!"
        assert received["auth"] == "Bearer dev-token-123"
        assert received["body"]["model"] == "llama-3.3-70b"
        assert received["body"]["messages"][-1]["role"] == "user"
    finally:
        await runner.cleanup()

    from ai_bridge.base import list_backends

    live_names = {b.name for b in list_backends(live=True)}
    std_names = {b.name for b in list_backends(live=False)}
    assert "genai_live" in live_names
    assert {"antigravity", "genai_standard", "gemini_web", "openai_compatible"} <= std_names
    assert live_names.isdisjoint(std_names)

    # Future extensibility: register any custom protocol adapter without modifying ai_agent.py
    class _EchoBackend(ModelBackend):
        name = "test_future_echo"
        label = "Future Echo"
        description = "Test custom future backend."
        is_live = True

        async def generate(self, req: ModelRequest) -> str:
            return f"ECHO[{req.profile.model_id}]:{req.prompt_name}"

    register_backend(_EchoBackend())
    assert "test_future_echo" in {b.name for b in list_backends(live=True)}
    echo_prof = ModelProfile(
        id="future-model",
        name="Future Model",
        backend="test_future_echo",
        model_id="future-v9",
    )
    out = await probe_model_profile(echo_prof)
    assert out["reply"] == "ECHO[future-v9]:connectivity_test"
    assert out["is_live"] is True


@pytest.mark.asyncio
async def test_list_google_models_classifies_live_and_standard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    cfg_path = tmp_path / "config.json"
    save_config(AppConfig(gemini_api_key="list-key"), cfg_path)

    class _AsyncModelPager:
        def __init__(self, items: list[Any]) -> None:
            self._items = iter(items)

        def __aiter__(self) -> _AsyncModelPager:
            return self

        async def __anext__(self) -> Any:
            try:
                return next(self._items)
            except StopIteration as exc:
                raise StopAsyncIteration from exc

    fake_models = [
        SimpleNamespace(
            name="models/gemini-4-carbon",
            display_name="Gemini 4 Carbon",
            description="Frontier reasoning",
            supported_actions=["generateContent"],
        ),
        SimpleNamespace(
            name="models/gemini-3.8-live",
            display_name="Gemini 3.8 Live",
            description="Realtime Live",
            supported_actions=["bidiGenerateContent"],
        ),
    ]

    class _FakeListClient:
        def __init__(self, *, api_key: str, http_options: dict[str, Any] | None = None) -> None:
            assert api_key == "list-key"
            assert http_options == {"api_version": "v1beta"}

        @property
        def aio(self) -> Any:
            async def _list() -> _AsyncModelPager:
                return _AsyncModelPager(fake_models)

            return SimpleNamespace(models=SimpleNamespace(list=_list))

    fake_genai_mod = SimpleNamespace(Client=_FakeListClient)
    monkeypatch.setitem(sys.modules, "google", SimpleNamespace(genai=fake_genai_mod))
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai_mod)

    catalog = await list_google_models(config_path=cfg_path)
    by_id = {m["id"]: m for m in catalog}
    assert by_id["gemini-3.8-live"]["recommended_backend"] == "genai_live"
    assert by_id["gemini-4-carbon"]["recommended_backend"] == "genai_standard"


def test_models_page_ui_add_select_remove_and_persistence(tmp_path: Path) -> None:
    import dearpygui.dearpygui as dpg

    cfg_path = tmp_path / "config.json"
    app: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        app.show_stage("system")
        assert app.ctrl.active_stage == "system"

        sv = app.system_view
        dpg.set_value(sv.form_backend, "openai_compatible")
        dpg.set_value(sv.form_model_id, "deepseek-r1")
        dpg.set_value(sv.form_name, "DeepSeek R1 Custom")
        dpg.set_value(sv.form_id, "deepseek-custom")
        dpg.set_value(sv.form_base_url, "http://127.0.0.1:8000/v1")
        saved = sv.save_form_model(activate=True)
        assert saved is not None

        assert app.ctrl.active_profile().model_id == "deepseek-r1"
        assert app.ctrl.active_profile().backend == "openai_compatible"
        assert "DeepSeek R1 Custom" in str(
            dpg.get_item_configuration(app.header.model_pill)["label"]
        )
        assert "deepseek-r1" in str(
            dpg.get_value(app.header.model_pill_tooltip_txt)
        )
        assert "openai_compatible" in str(
            dpg.get_value(app.header.model_pill_tooltip_txt)
        )
        assert any(m.id == "deepseek-custom" for m in app.ctrl.config.models)

        app.ctrl.select_model_profile("gemini-4-live")
        assert app.ctrl.active_profile().model_id == "gemini-4-live"
        assert app.ctrl.active_profile().backend == "genai_live"

        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert raw["active_model_profile"] == "gemini-4-live"
        assert any(m["id"] == "deepseek-custom" for m in raw["models"])

        app.ctrl.delete_model_profile("deepseek-custom")
        assert all(m.id != "deepseek-custom" for m in app.ctrl.config.models)
    finally:
        if app is not None:
            app.close()
            app = None
        gc.collect()

    reopened: DearPyGuiStudioApp | None = DearPyGuiStudioApp(
        host="127.0.0.1",
        port=0,
        default_output_dir=tmp_path,
        config_path=cfg_path,
        headless=True,
    )
    try:
        assert reopened.ctrl.active_profile().model_id == "gemini-4-live"
        assert reopened.ctrl.active_profile().backend == "genai_live"
    finally:
        if reopened is not None:
            reopened.close()
            reopened = None
        gc.collect()


@pytest.mark.asyncio
async def test_gemini_web_backend_generates_via_bridge_without_api_key(
    tmp_path: Path,
) -> None:
    import asyncio

    import aiohttp

    from python_app.bridge import CodeforcesBridgeServer, get_active_bridge_server

    cfg_path = tmp_path / "config.json"
    save_config(AppConfig(gemini_api_key=""), cfg_path)

    async with CodeforcesBridgeServer(host="127.0.0.1", port=0) as server:
        assert get_active_bridge_server() is server
        session = aiohttp.ClientSession()
        ws = await session.ws_connect(server.ws_url)
        await ws.send_str(json.dumps({"type": "hello", "client": "test"}))

        captured: dict[str, Any] = {}

        async def _worker() -> None:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                cmd = json.loads(msg.data)
                if cmd.get("type") == "gemini_chat":
                    captured.update(cmd)
                    await ws.send_str(
                        json.dumps(
                            {
                                "type": "gemini_chunk",
                                "id": cmd["id"],
                                "delta": "Part1 ",
                                "text": "Part1 ",
                            }
                        )
                    )
                    await ws.send_str(
                        json.dumps(
                            {
                                "type": "gemini_done",
                                "id": cmd["id"],
                                "delta": "Part2",
                                "text": "Part1 Part2",
                            }
                        )
                    )

        worker_task = asyncio.create_task(_worker())
        try:
            await server.wait_for_extension(timeout=2.0)
            profile = ModelProfile(
                id="gemini-web",
                name="Gemini Web",
                backend="gemini_web",
                model_id="gemini-web",
            )
            res = await probe_model_profile(profile, config_path=cfg_path)
            assert res["ok"] is True
            assert res["backend"] == "gemini_web"
            assert res["is_live"] is False
            assert res["reply"] == "Part1 Part2"
            assert res["prompt"] == "Reply with exactly OK."
            assert "System instructions:" in captured["prompt"]
            assert "Reply with exactly OK." in captured["prompt"]

            res_custom = await probe_model_profile(
                profile, config_path=cfg_path, prompt="Explain Fenwick tree briefly"
            )
            assert res_custom["ok"] is True
            assert res_custom["prompt"] == "Explain Fenwick tree briefly"
            assert "Explain Fenwick tree briefly" in captured["prompt"]
        finally:
            await ws.close()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            await session.close()


def test_outer_ai_bridge_and_services_decoupling(tmp_path: Path) -> None:
    import ast

    ai_root = Path(__file__).resolve().parents[2] / "ai_bridge"
    for py_file in ai_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("python_app"), f"{py_file} imports {node.module}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("python_app"), f"{py_file} imports {alias.name}"

    from python_app.bridge import CodeforcesBridgeServer
    from python_app.cf import DetectedContest, SolutionDumpConfig, SolutionFetcher
    from python_app.services import (
        PipelineRunConfig,
        build_fallback_pipeline_steps,
        build_pipeline_steps,
        build_single_step_spec,
    )

    server = CodeforcesBridgeServer(host="127.0.0.1", port=0)
    run_cfg = PipelineRunConfig(
        model_ref="gemini-web",
        pc2_dir=None,
        max_ac=2,
        solution_config=SolutionDumpConfig(),
        solution_fetcher=SolutionFetcher(server),
        bridge_server=server,
    )
    steps = build_pipeline_steps(run_cfg)
    assert any(s.key == "detect_type" for s in steps)
    assert any(s.key == "finish" for s in steps)

    fallback = build_fallback_pipeline_steps(run_cfg, tmp_path)
    assert any(s.key == "interactive_setup" for s in fallback)

    contest = DetectedContest(
        contest_id=100,
        kind="contest",
        title="Test",
        url="https://codeforces.com/contest/100",
        base_path="/contest/100",
    )
    spec = build_single_step_spec("detect_type", contest=contest, index="A", cfg=run_cfg)
    assert spec is not None
    assert spec.step_label == "Detect Type (AI)"


@pytest.mark.asyncio
async def test_antigravity_cli_backend_streams_events_and_requires_no_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import sys

    from ai_bridge import extract_text_from_stream_event, find_agy_executable

    assert extract_text_from_stream_event(
        {"event": "step_update", "step_update": {"text_delta": "Hello "}}
    ) == ("Hello ", False)
    assert extract_text_from_stream_event(
        {"event": "result", "result": {"response": "Hello World"}}
    ) == ("Hello World", True)
    assert extract_text_from_stream_event({"event": "other"}) == ("", False)

    # Verify fallback binary discovery under mocked Path.home()/.gemini/bin
    fake_home = tmp_path / "home"
    bin_dir = fake_home / ".gemini" / "bin"
    bin_dir.mkdir(parents=True)
    exe_name = "agy.exe" if sys.platform == "win32" else "agy"
    fake_agy = bin_dir / exe_name
    fake_agy.write_text("", encoding="utf-8")
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    assert Path(find_agy_executable()) == fake_agy

    # Verify streaming subprocess integration with a fake asyncio subprocess
    captured_cmds: list[list[str]] = []

    class _FakeStream:
        def __init__(self, lines: list[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            if not self._lines:
                return b""
            return self._lines.pop(0)

        async def read(self) -> bytes:
            return b"".join(self._lines)

    class _FakeProc:
        def __init__(self, lines: list[bytes], rc: int = 0, err: bytes = b"") -> None:
            self.stdout = _FakeStream(lines)
            self.stderr = _FakeStream([err] if err else [])
            self._rc = rc
            self.returncode: int | None = None

        async def wait(self) -> int:
            self.returncode = self._rc
            return self._rc

        def kill(self) -> None:
            self.returncode = -9

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> _FakeProc:
        captured_cmds.append(list(cmd))
        lines = [
            (json.dumps({"event": "step_update", "step_update": {"thought_delta": "Thinking..."}}) + "\n").encode(),
            (json.dumps({"event": "step_update", "step_update": {"text_delta": "Part A "}}) + "\n").encode(),
            (json.dumps({"event": "step_update", "step_update": {"text_delta": "Part B"}}) + "\n").encode(),
            (json.dumps({"event": "result", "result": {"response": "Part A Part B"}}) + "\n").encode(),
        ]
        return _FakeProc(lines, rc=0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)

    cfg_path = tmp_path / "config.json"
    save_config(AppConfig(gemini_api_key=""), cfg_path)
    profile = ModelProfile(
        id="agy-gemini-4-hydrogen-medium",
        name="Gemini 4 Hydrogen Medium (Agy CLI)",
        backend="antigravity_cli",
        model_id="gemini-4-hydrogen-medium",
        thinking_level="HIGH",
    )
    tokens: list[str] = []
    thoughts: list[str] = []
    res = await probe_model_profile(
        profile, config_path=cfg_path, prompt="What is 2+2?"
    )
    assert res["ok"] is True
    assert res["backend"] == "antigravity_cli"
    assert res["is_live"] is False
    assert res["reply"] == "Part A Part B"
    assert captured_cmds
    cmd0 = captured_cmds[0]
    assert cmd0[0] == str(fake_agy)
    assert "--output-format" in cmd0 and "stream-json" in cmd0
    assert "--model" in cmd0 and "gemini-4-hydrogen-medium" in cmd0
    assert "--effort" in cmd0 and "high" in cmd0
    assert any("What is 2+2?" in arg for arg in cmd0)

    # Also test direct generate() streaming callbacks & failure propagation
    backend = get_backend("antigravity_cli")
    req = ModelRequest(
        prompt_name="cli_stream",
        system_instructions="Be concise.",
        user_message="Ping",
        profile=profile,
        on_token=tokens.append,
        on_chat_event=lambda role, text, _app: thoughts.append(text) if role == "thought" else None,
    )
    out = await backend.generate(req)
    assert out == "Part A Part B"
    assert tokens == ["Part A ", "Part B"]
    assert thoughts == ["Thinking..."]

    async def _fail_exec(*_cmd: str, **_kwargs: Any) -> _FakeProc:
        return _FakeProc([], rc=2, err=b"agy session expired")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fail_exec)
    with pytest.raises(RuntimeError, match="agy session expired"):
        await backend.generate(req)


@pytest.mark.asyncio
async def test_codex_cli_backend_executes_jsonl_without_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import os

    from ai_bridge import extract_text_from_codex_event, find_codex_executable

    assert extract_text_from_codex_event(
        {"type": "item.completed", "item": {"type": "agent_message", "text": "PING"}}
    ) == ("PING", True)
    assert extract_text_from_codex_event(
        {"type": "item.delta", "item": {"type": "agent_message", "delta": "Hel"}}
    ) == ("Hel", False)
    assert extract_text_from_codex_event({"type": "turn.started"}) == ("", False)

    # Prefer .cmd over .ps1 when resolving Windows npm shim
    shim_dir = tmp_path / "npm"
    shim_dir.mkdir()
    ps1_shim = shim_dir / "codex.ps1"
    cmd_shim = shim_dir / "codex.cmd"
    ps1_shim.write_text("", encoding="utf-8")
    cmd_shim.write_text("", encoding="utf-8")
    monkeypatch.setattr("shutil.which", lambda name: str(ps1_shim) if "codex" in name else None)
    resolved = find_codex_executable()
    if os.name == "nt":
        assert Path(resolved) == cmd_shim
    else:
        assert Path(resolved) == ps1_shim

    captured_cmds: list[list[str]] = []
    written_stdin: list[str] = []

    class _FakeStdin:
        def write(self, data: bytes) -> None:
            written_stdin.append(data.decode("utf-8"))

        async def drain(self) -> None:
            return None

        def close(self) -> None:
            return None

    class _FakeStream:
        def __init__(self, lines: list[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            if not self._lines:
                return b""
            return self._lines.pop(0)

        async def read(self) -> bytes:
            return b"".join(self._lines)

    class _FakeProc:
        def __init__(self, lines: list[bytes], rc: int = 0, err: bytes = b"") -> None:
            self.stdin = _FakeStdin()
            self.stdout = _FakeStream(lines)
            self.stderr = _FakeStream([err] if err else [])
            self._rc = rc
            self.returncode: int | None = None

        async def wait(self) -> int:
            self.returncode = self._rc
            return self._rc

        def kill(self) -> None:
            self.returncode = -9

    async def _fake_exec(*cmd: str, **_kwargs: Any) -> _FakeProc:
        captured_cmds.append(list(cmd))
        lines = [
            (json.dumps({"type": "thread.started", "thread_id": "t1"}) + "\n").encode(),
            (json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "Analyzing..."}}) + "\n").encode(),
            (json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Codex OK"}}) + "\n").encode(),
            (json.dumps({"type": "turn.completed"}) + "\n").encode(),
        ]
        return _FakeProc(lines, rc=0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)

    cfg_path = tmp_path / "config.json"
    save_config(AppConfig(gemini_api_key=""), cfg_path)
    profile = ModelProfile(
        id="codex-gpt-5.6-luna",
        name="GPT-5.6-Luna (Codex CLI)",
        backend="codex_cli",
        model_id="gpt-5.6-luna",
        thinking_level="HIGH",
    )
    res = await probe_model_profile(
        profile, config_path=cfg_path, prompt="Solve A+B"
    )
    assert res["ok"] is True
    assert res["backend"] == "codex_cli"
    assert res["reply"] == "Codex OK"
    assert captured_cmds
    cmd0 = captured_cmds[0]
    assert cmd0[0] == resolved
    assert "exec" in cmd0
    assert "--json" in cmd0
    assert "--skip-git-repo-check" in cmd0
    assert "--model" in cmd0 and "gpt-5.6-luna" in cmd0
    assert "model_reasoning_effort=high" in cmd0
    assert cmd0[-1] == "-"
    assert any("Solve A+B" in s for s in written_stdin)

    # Check streaming callbacks & error event propagation
    thoughts: list[str] = []
    tokens: list[str] = []
    backend = get_backend("codex_cli")
    req = ModelRequest(
        prompt_name="codex_test",
        system_instructions="Be concise.",
        user_message="Check",
        profile=profile,
        workspace_dir=tmp_path,
        allow_write=False,
        on_token=tokens.append,
        on_chat_event=lambda role, text, _app: thoughts.append(text) if role == "thought" else None,
    )
    out = await backend.generate(req)
    assert out == "Codex OK"
    assert tokens == ["Codex OK"]
    assert thoughts == ["Analyzing..."]
    assert "read-only" in captured_cmds[-1]
    assert "-C" in captured_cmds[-1]

    async def _fail_exec(*_cmd: str, **_kwargs: Any) -> _FakeProc:
        fail_ev = json.dumps({"type": "turn.failed", "error": {"message": "Codex login expired"}}) + "\n"
        return _FakeProc([fail_ev.encode()], rc=1)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fail_exec)
    with pytest.raises(RuntimeError, match="Codex login expired"):
        await backend.generate(req)


@pytest.mark.asyncio
async def test_qoder_cli_backend_streams_events_and_requires_no_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import sys

    from ai_bridge import extract_text_from_qoder_event, find_qoder_executable

    assert extract_text_from_qoder_event(
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi "}}
    ) == ("Hi ", False)
    assert extract_text_from_qoder_event(
        {
            "type": "stream_event",
            "event": {"type": "delta", "delta": "there"},
        }
    ) == ("there", False)
    assert extract_text_from_qoder_event(
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "Combined"}]},
        }
    ) == ("Combined", False)
    assert extract_text_from_qoder_event({"type": "result", "result": "Hi there"}) == (
        "Hi there",
        True,
    )

    # Verify fallback discovery under ~/.qoder/bin/qodercli
    fake_home = tmp_path / "home"
    q_dir = fake_home / ".qoder" / "bin" / "qodercli"
    q_dir.mkdir(parents=True)
    exe_name = "qodercli.exe" if sys.platform == "win32" else "qodercli"
    fake_qoder = q_dir / exe_name
    fake_qoder.write_text("", encoding="utf-8")
    monkeypatch.setattr("shutil.which", lambda _name: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    assert Path(find_qoder_executable()) == fake_qoder

    captured_cmds: list[list[str]] = []
    captured_stdins: list[Any] = []

    class _FakeStream:
        def __init__(self, lines: list[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            if not self._lines:
                return b""
            return self._lines.pop(0)

        async def read(self) -> bytes:
            return b"".join(self._lines)

    class _FakeProc:
        def __init__(self, lines: list[bytes], rc: int = 0, err: bytes = b"") -> None:
            self.stdin = None
            self.stdout = _FakeStream(lines)
            self.stderr = _FakeStream([err] if err else [])
            self._rc = rc
            self.returncode: int | None = None

        async def wait(self) -> int:
            self.returncode = self._rc
            return self._rc

        def kill(self) -> None:
            self.returncode = -9

    async def _fake_exec(*cmd: str, **kwargs: Any) -> _FakeProc:
        captured_cmds.append(list(cmd))
        captured_stdins.append(kwargs.get("stdin"))
        lines = [
            (json.dumps({"type": "thinking", "thinking": "Checking..."}) + "\n").encode(),
            (json.dumps({"type": "content_block_delta", "delta": {"text": "Qoder "}}) + "\n").encode(),
            (json.dumps({"type": "content_block_delta", "delta": {"text": "Ready"}}) + "\n").encode(),
            (json.dumps({"type": "result", "result": "Qoder Ready"}) + "\n").encode(),
        ]
        return _FakeProc(lines, rc=0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)

    cfg_path = tmp_path / "config.json"
    save_config(AppConfig(gemini_api_key=""), cfg_path)
    profile = ModelProfile(
        id="qoder-qwen4-max",
        name="Qwen4-Max (Qoder CLI)",
        backend="qoder_cli",
        model_id="Qwen4-Max",
        thinking_level="MEDIUM",
    )
    res = await probe_model_profile(
        profile, config_path=cfg_path, prompt="Test Qoder"
    )
    assert res["ok"] is True
    assert res["backend"] == "qoder_cli"
    assert res["reply"] == "Qoder Ready"
    assert captured_stdins[0] == asyncio.subprocess.DEVNULL
    cmd0 = captured_cmds[0]
    assert cmd0[0] == str(fake_qoder)
    assert "-p" in cmd0
    assert "--output-format" in cmd0 and "stream-json" in cmd0
    assert "--model" in cmd0 and "Qwen4-Max" in cmd0
    assert "--reasoning-effort" in cmd0 and "medium" in cmd0
    assert "Test Qoder" in cmd0[-1]

    thoughts: list[str] = []
    tokens: list[str] = []
    backend = get_backend("qoder_cli")
    req = ModelRequest(
        prompt_name="qoder_test",
        system_instructions="Be concise.",
        user_message="Ping",
        profile=profile,
        workspace_dir=tmp_path,
        on_token=tokens.append,
        on_chat_event=lambda role, text, _app: thoughts.append(text) if role == "thought" else None,
    )
    out = await backend.generate(req)
    assert out == "Qoder Ready"
    assert tokens == ["Qoder ", "Ready"]
    assert thoughts == ["Checking..."]
    assert "--cwd" in captured_cmds[-1]

    async def _fail_exec(*_cmd: str, **_kwargs: Any) -> _FakeProc:
        return _FakeProc([], rc=1, err=b"Not logged in")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fail_exec)
    with pytest.raises(RuntimeError, match="Not logged in"):
        await backend.generate(req)


def test_multi_api_key_vault_assignment_and_antigravity_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ai_bridge.models import (
        ApiKeyEntry,
        backend_requires_api_key,
        backend_uses_api_key,
    )
    from python_app.core import (
        remove_api_key,
        resolve_model_api_key,
        set_first_api_key,
        upsert_api_key,
    )

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert backend_requires_api_key("antigravity") is True
    assert backend_uses_api_key("antigravity") is True
    assert backend_requires_api_key("genai_live") is True
    assert backend_requires_api_key("genai_standard") is True
    for free_backend in (
        "gemini_web",
        "antigravity_cli",
        "codex_cli",
        "qoder_cli",
        "opencode_cli",
    ):
        assert backend_uses_api_key(free_backend) is False
        assert backend_requires_api_key(free_backend) is False

    # Legacy gemini_api_key migrates cleanly into api_keys[0]
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps({"gemini_api_key": "legacy-secret-1111"}), encoding="utf-8"
    )
    migrated = load_config(cfg_path)
    assert len(migrated.api_keys) == 1
    assert migrated.api_keys[0].key == "legacy-secret-1111"

    # Multi-key vault supports per-model assignment and #1 fallback
    upsert_api_key(
        migrated,
        ApiKeyEntry(id="key-paid", name="Paid Tier", key="paid-secret-2222", provider="gemini"),
    )
    save_config(migrated, cfg_path)

    agy_auto = ModelProfile(
        id="agy-auto",
        name="Antigravity Auto",
        backend="antigravity",
        model_id="gemini-4-hydrogen",
        api_key_id="",
    )
    agy_paid = ModelProfile(
        id="agy-paid",
        name="Antigravity Paid",
        backend="antigravity",
        model_id="gemini-4-hydrogen",
        api_key_id="key-paid",
    )
    cli_free = ModelProfile(
        id="cli-free",
        name="Antigravity CLI",
        backend="antigravity_cli",
        model_id="gemini-4-hydrogen-medium",
        api_key_id="key-paid",
    )
    assert resolve_model_api_key(agy_auto, config_path=cfg_path) == "legacy-secret-1111"
    assert resolve_model_api_key(agy_paid, config_path=cfg_path) == "paid-secret-2222"
    assert resolve_model_api_key(cli_free, config_path=cfg_path) == ""

    # Promoting key-paid moves it to index 0 so Auto models switch to it automatically
    set_first_api_key(migrated, "key-paid")
    save_config(migrated, cfg_path)
    assert resolve_model_api_key(agy_auto, config_path=cfg_path) == "paid-secret-2222"

    # Removing assigned key resets model.api_key_id back to Auto (#1), and removing all errors on antigravity
    migrated.models.append(agy_paid)
    remove_api_key(migrated, "key-paid")
    assert agy_paid.api_key_id == ""
    remove_api_key(migrated, "key-1")
    save_config(migrated, cfg_path)
    with pytest.raises(RuntimeError, match="Gemini API key"):
        resolve_model_api_key(agy_auto, config_path=cfg_path)


@pytest.mark.asyncio
async def test_opencode_cli_backend_streams_events_and_requires_no_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from ai_bridge import extract_text_from_opencode_event, find_opencode_executable
    from python_app.core import infer_backend_for_model

    assert infer_backend_for_model("opencode/deepseek-v4.1-flash-free") == (
        "opencode_cli",
        "",
        "",
    )
    assert infer_backend_for_model("opencode/big-pickle") == ("opencode_cli", "", "")

    # Event extraction follows opencode run --format json schema
    assert (
        extract_text_from_opencode_event(
            {"type": "text", "part": {"text": "Hello "}}
        )
        == "Hello "
    )
    assert extract_text_from_opencode_event({"type": "text", "text": "World"}) == "World"
    assert extract_text_from_opencode_event({"type": "step_finish"}) == ""

    fake_oc = tmp_path / ("opencode.cmd" if sys.platform == "win32" else "opencode")
    fake_oc.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        shutil_mod := __import__("shutil"),
        "which",
        lambda name: str(fake_oc) if "opencode" in name else None,
    )
    _ = shutil_mod
    assert Path(find_opencode_executable()) == fake_oc

    captured_cmds: list[list[str]] = []
    captured_stdins: list[Any] = []
    captured_cwds: list[Any] = []

    class _FakeStream:
        def __init__(self, lines: list[bytes]) -> None:
            self._lines = list(lines)

        async def readline(self) -> bytes:
            if not self._lines:
                return b""
            return self._lines.pop(0)

        async def read(self) -> bytes:
            return b"".join(self._lines)

    class _FakeProc:
        def __init__(self, lines: list[bytes], rc: int = 0, err: bytes = b"") -> None:
            self.stdin = None
            self.stdout = _FakeStream(lines)
            self.stderr = _FakeStream([err] if err else [])
            self._rc = rc
            self.returncode: int | None = None

        async def wait(self) -> int:
            self.returncode = self._rc
            return self._rc

        def kill(self) -> None:
            self.returncode = -9

    async def _fake_exec(*cmd: str, **kwargs: Any) -> _FakeProc:
        captured_cmds.append(list(cmd))
        captured_stdins.append(kwargs.get("stdin"))
        captured_cwds.append(kwargs.get("cwd"))
        lines = [
            (json.dumps({"type": "step_start", "sessionID": "ses_1"}) + "\n").encode(),
            (json.dumps({"type": "reasoning", "part": {"text": "Planning..."}}) + "\n").encode(),
            (json.dumps({"type": "text", "part": {"text": "OpenCode "}}) + "\n").encode(),
            (json.dumps({"type": "text", "part": {"text": "Ready"}}) + "\n").encode(),
            (json.dumps({"type": "step_finish"}) + "\n").encode(),
        ]
        return _FakeProc(lines, rc=0)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)

    cfg_path = tmp_path / "config.json"
    save_config(AppConfig(gemini_api_key=""), cfg_path)
    profile = ModelProfile(
        id="opencode-deepseek-v4.1-flash-free",
        name="DeepSeek V4.1 Flash Free (OpenCode)",
        backend="opencode_cli",
        model_id="opencode/deepseek-v4.1-flash-free",
        thinking_level="HIGH",
    )
    res = await probe_model_profile(
        profile, config_path=cfg_path, prompt="Test OpenCode"
    )
    assert res["ok"] is True
    assert res["backend"] == "opencode_cli"
    assert res["reply"] == "OpenCode Ready"
    assert captured_stdins[0] == asyncio.subprocess.DEVNULL
    cmd0 = captured_cmds[0]
    assert cmd0[0] == str(fake_oc)
    assert cmd0[1:4] == ["run", "--format", "json"]
    assert "--model" in cmd0 and "opencode/deepseek-v4.1-flash-free" in cmd0
    assert "--thinking" in cmd0
    assert "Test OpenCode" in cmd0[-1]

    thoughts: list[str] = []
    tokens: list[str] = []
    backend = get_backend("opencode_cli")
    req = ModelRequest(
        prompt_name="opencode_test",
        system_instructions="Be concise.",
        user_message="Ping",
        profile=profile,
        workspace_dir=tmp_path,
        on_token=tokens.append,
        on_chat_event=lambda role, text, _app: thoughts.append(text)
        if role == "thought"
        else None,
    )
    out = await backend.generate(req)
    assert out == "OpenCode Ready"
    assert tokens == ["OpenCode ", "Ready"]
    assert thoughts == ["Planning..."]
    assert captured_cwds[-1] == str(tmp_path)

    async def _fail_exec(*_cmd: str, **_kwargs: Any) -> _FakeProc:
        return _FakeProc(
            [(json.dumps({"type": "error", "error": {"message": "Model not found"}}) + "\n").encode()],
            rc=1,
            err=b"",
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fail_exec)
    with pytest.raises(RuntimeError, match="Model not found"):
        await backend.generate(req)
