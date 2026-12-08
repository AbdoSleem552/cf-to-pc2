from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .base import (
    ModelBackend,
    ModelRequest,
    get_backend,
    list_backends,
    register_backend,
)
from .models import (
    ModelProfile,
    backend_requires_api_key,
    backend_uses_api_key,
)
from .protocols import (
    AntigravityBackend,
    AntigravityCLIBackend,
    CodexCLIBackend,
    GeminiLiveBackend,
    GeminiStandardBackend,
    GeminiWebBackend,
    OpenAICompatibleBackend,
    OpenCodeCLIBackend,
    QoderCLIBackend,
    is_live_interaction_done,
    register_builtin_protocols,
)

_GeminiKeyResolver = Callable[..., str]
_ModelKeyResolver = Callable[..., str]
    
_CUSTOM_GEMINI_KEY_RESOLVER: _GeminiKeyResolver | None = None
_CUSTOM_MODEL_KEY_RESOLVER: _ModelKeyResolver | None = None


def register_key_resolvers(
    *,
    gemini_resolver: _GeminiKeyResolver | None = None,
    model_resolver: _ModelKeyResolver | None = None,
) -> None:
    """Allow host applications (e.g. config.json loader) to plug in API key resolution."""
    global _CUSTOM_GEMINI_KEY_RESOLVER, _CUSTOM_MODEL_KEY_RESOLVER
    if gemini_resolver is not None:
        _CUSTOM_GEMINI_KEY_RESOLVER = gemini_resolver
    if model_resolver is not None:
        _CUSTOM_MODEL_KEY_RESOLVER = model_resolver


def resolve_gemini_api_key(
    explicit_key: str | None = None,
    config_path: Path | None = None,
) -> str:
    """Resolve Gemini API key via registered host resolver or `$GEMINI_API_KEY`."""
    if _CUSTOM_GEMINI_KEY_RESOLVER is not None:
        return _CUSTOM_GEMINI_KEY_RESOLVER(explicit_key, config_path=config_path)
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        return env_key
    raise RuntimeError("Missing Gemini API key.")


def resolve_model_api_key(
    profile: ModelProfile,
    explicit_key: str | None = None,
    config_path: Path | None = None,
) -> str:
    """Resolve API key for a `ModelProfile` via host resolver or environment fallback."""
    if _CUSTOM_MODEL_KEY_RESOLVER is not None:
        return _CUSTOM_MODEL_KEY_RESOLVER(
            profile, explicit_key=explicit_key, config_path=config_path
        )
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    if not backend_uses_api_key(profile.backend):
        return ""
    if profile.api_key:
        return profile.api_key
    if backend_requires_api_key(profile.backend):
        return resolve_gemini_api_key(config_path=config_path)
    return os.environ.get("OPENAI_API_KEY", "").strip()


async def list_google_models(
    api_key: str | None = None,
    *,
    api_version: str = "v1beta",
    config_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Fetch available models from the Google Gemini API and classify Live vs Standard."""
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError(
            "google-genai SDK is not installed in this Python environment. "
            "Install it with: pip install google-genai"
        ) from exc

    resolved_key = resolve_gemini_api_key(api_key, config_path=config_path)
    client = genai.Client(
        api_key=resolved_key,
        http_options={"api_version": api_version},
    )
    pager = await client.aio.models.list()
    results: list[dict[str, Any]] = []
    async for model in pager:
        raw_name = str(getattr(model, "name", "") or "").strip()
        if not raw_name:
            continue
        model_id = raw_name.removeprefix("models/")
        display_name = str(getattr(model, "display_name", "") or model_id).strip()
        description = str(getattr(model, "description", "") or "").strip()
        actions = [str(a) for a in (getattr(model, "supported_actions", None) or [])]
        is_live = (
            "bidiGenerateContent" in actions
            or "live" in model_id.lower()
        )
        results.append(
            {
                "id": model_id,
                "name": display_name,
                "description": description,
                "supported_actions": actions,
                "recommended_backend": "genai_live" if is_live else "genai_standard",
                "api_version": api_version if is_live else "",
                "thinking_level": "MEDIUM" if is_live else "",
            }
        )
    results.sort(key=lambda item: (0 if "live" in item["id"].lower() else 1, item["id"]))
    return results


async def test_model_profile(
    profile: ModelProfile,
    *,
    api_key: str | None = None,
    config_path: Path | None = None,
    timeout_s: float = 35.0,
    prompt: str | None = None,
) -> dict[str, Any]:
    """Run a lightweight connectivity or custom-message probe against a `ModelProfile`."""
    resolved_key = resolve_model_api_key(
        profile, explicit_key=api_key, config_path=config_path
    )
    backend = get_backend(profile.backend)
    custom_msg = (prompt or "").strip()
    sys_msg = (
        "You are a helpful assistant. Reply clearly and concisely."
        if custom_msg
        else "You are a concise assistant. Reply with OK."
    )
    user_msg = custom_msg or "Reply with exactly OK."
    req = ModelRequest(
        prompt_name="model_test_chat" if custom_msg else "connectivity_test",
        system_instructions=sys_msg,
        user_message=user_msg,
        profile=profile,
        api_key=resolved_key,
        max_api_retries=1,
    )
    t0 = time.monotonic()
    reply = await asyncio.wait_for(backend.generate(req), timeout=timeout_s)
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "backend": backend.name,
        "is_live": backend.is_live,
        "model_id": profile.model_id,
        "prompt": user_msg,
        "reply": reply.strip(),
        "elapsed_ms": elapsed_ms,
    }


__all__ = [
    "AntigravityBackend",
    "AntigravityCLIBackend",
    "CodexCLIBackend",
    "GeminiLiveBackend",
    "GeminiStandardBackend",
    "GeminiWebBackend",
    "ModelBackend",
    "ModelRequest",
    "OpenAICompatibleBackend",
    "OpenCodeCLIBackend",
    "QoderCLIBackend",
    "get_backend",
    "is_live_interaction_done",
    "list_backends",
    "list_google_models",
    "register_backend",
    "register_builtin_protocols",
    "register_key_resolvers",
    "resolve_gemini_api_key",
    "resolve_model_api_key",
    "test_model_profile",
]
