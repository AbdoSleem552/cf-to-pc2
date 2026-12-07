from __future__ import annotations

from typing import Any

from ..base import ModelBackend, ModelRequest, emit_text_chunk, emit_thought_chunk


async def _consume_interactions_stream(req: ModelRequest, stream: Any, chunks: list[str]) -> None:
    async for event in stream:
        ev_type = str(getattr(event, "event_type", "") or "")
        if ev_type == "step.delta":
            delta = getattr(event, "delta", None)
            delta_type = str(getattr(delta, "type", "") or "")
            if delta_type == "text":
                text_val = getattr(delta, "text", None)
                if text_val:
                    emit_text_chunk(req, str(text_val), chunks)
            elif delta_type == "thought_summary":
                thought_content = getattr(delta, "content", None)
                thought_text = (
                    getattr(thought_content, "text", None)
                    if thought_content is not None
                    else None
                )
                if thought_text:
                    emit_thought_chunk(req, str(thought_text))
        elif ev_type == "interaction.completed":
            interaction = getattr(event, "interaction", None)
            status = str(getattr(interaction, "status", "") or "").lower()
            if status != "requires_continuation":
                break
        elif ev_type in {"error", "interaction.failed"}:
            err_obj = getattr(event, "error", None) or getattr(
                getattr(event, "interaction", None), "error", None
            )
            raise RuntimeError(f"Interactions API error: {err_obj or event}")


class GeminiStandardBackend(ModelBackend):
    """Google GenAI Interactions API (`client.aio.interactions.create`) streaming adapter."""

    name = "genai_standard"
    label = "Google Gemini Interactions API (Streaming)"
    description = "Direct text & reasoning streaming via google.genai Interactions API."
    is_live = False
    supports_tools = False

    async def generate(self, req: ModelRequest) -> str:
        try:
            from google import genai
        except ImportError as exc:
            raise RuntimeError(
                "google-genai SDK is not installed in this Python environment. "
                "Install it with: pip install google-genai"
            ) from exc

        client_kwargs: dict[str, Any] = {"api_key": req.api_key}
        api_version = req.profile.api_version.strip()
        if api_version:
            client_kwargs["http_options"] = {"api_version": api_version}
        client = genai.Client(**client_kwargs)

        create_kwargs: dict[str, Any] = {
            "model": req.profile.model_id,
            "input": req.user_message,
            "stream": True,
            "store": False,
        }
        if req.system_instructions.strip():
            create_kwargs["system_instruction"] = req.system_instructions
        thinking_level = req.profile.thinking_level.strip().lower()
        if thinking_level:
            create_kwargs["generation_config"] = {"thinking_level": thinking_level}

        chunks: list[str] = []
        stream = await client.aio.interactions.create(**create_kwargs)
        if hasattr(stream, "__aenter__"):
            async with stream:
                await _consume_interactions_stream(req, stream, chunks)
        else:
            await _consume_interactions_stream(req, stream, chunks)
        return "".join(chunks)
