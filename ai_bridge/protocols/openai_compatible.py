from __future__ import annotations

import json
from typing import Any

import aiohttp

from ..base import ModelBackend, ModelRequest, emit_text_chunk


def _extract_openai_message_text(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("OpenAI-compatible endpoint returned no choices.")
    first = choices[0]
    message = first.get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        return "".join(parts)
    if first.get("text"):
        return str(first["text"])
    return ""


class OpenAICompatibleBackend(ModelBackend):
    """Generic HTTP JSON `/chat/completions` adapter for OpenAI, Ollama, vLLM, OpenRouter, etc."""

    name = "openai_compatible"
    label = "OpenAI-Compatible HTTP (External / Local)"
    description = "Connects to any OpenAI-compatible /v1/chat/completions endpoint via aiohttp."
    is_live = False
    supports_tools = False
    supports_streaming = False

    async def generate(self, req: ModelRequest) -> str:
        raw_base = (req.profile.base_url or "https://api.openai.com/v1").strip().rstrip("/")
        url = raw_base if raw_base.endswith("/chat/completions") else f"{raw_base}/chat/completions"

        messages: list[dict[str, str]] = []
        if req.system_instructions.strip():
            messages.append({"role": "system", "content": req.system_instructions})
        messages.append({"role": "user", "content": req.user_message})

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if req.api_key:
            headers["Authorization"] = f"Bearer {req.api_key}"

        body: dict[str, Any] = {
            "model": req.profile.model_id,
            "messages": messages,
            "stream": False,
        }

        timeout = aiohttp.ClientTimeout(total=180)
        async with (
            aiohttp.ClientSession(timeout=timeout) as session,
            session.post(url, headers=headers, json=body) as resp,
        ):
            raw_text = await resp.text()
            if resp.status >= 400:
                raise RuntimeError(
                    f"HTTP {resp.status} from {url}: {raw_text[:400]}"
                )
            payload = json.loads(raw_text)

        reply_text = _extract_openai_message_text(payload)
        chunks: list[str] = []
        emit_text_chunk(req, reply_text, chunks)
        return "".join(chunks)
