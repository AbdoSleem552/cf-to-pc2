from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from ..config import ModelProfile, resolve_gemini_api_key, resolve_model_api_key
from .base import (
    ModelBackend,
    ModelRequest,
    get_backend,
    list_backends,
    register_backend,
)
from .protocols import (
    AntigravityBackend,
    GeminiLiveBackend,
    GeminiStandardBackend,
    GeminiWebBackend,
    OpenAICompatibleBackend,
    is_live_interaction_done,
    register_builtin_protocols,
)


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
) -> dict[str, Any]:
    """Run a lightweight connectivity check against a `ModelProfile` using its adapter."""
    resolved_key = resolve_model_api_key(
        profile, explicit_key=api_key, config_path=config_path
    )
    backend = get_backend(profile.backend)
    req = ModelRequest(
        prompt_name="connectivity_test",
        system_instructions="You are a concise assistant. Reply with OK.",
        user_message="Reply with exactly OK.",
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
        "reply": reply.strip(),
        "elapsed_ms": elapsed_ms,
    }


__all__ = [
    "AntigravityBackend",
    "GeminiLiveBackend",
    "GeminiStandardBackend",
    "GeminiWebBackend",
    "ModelBackend",
    "ModelRequest",
    "OpenAICompatibleBackend",
    "get_backend",
    "is_live_interaction_done",
    "list_backends",
    "list_google_models",
    "register_backend",
    "register_builtin_protocols",
    "test_model_profile",
]
