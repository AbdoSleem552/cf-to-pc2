from __future__ import annotations

from typing import Any

from ..base import ModelBackend, ModelRequest, emit_text_chunk

_BRIDGE_SERVER: Any = None


def set_bridge_server(server: Any) -> None:
    """Register or clear the active browser bridge server used by `GeminiWebBackend`."""
    global _BRIDGE_SERVER
    _BRIDGE_SERVER = server


def get_bridge_server() -> Any:
    """Return the currently registered browser bridge server, if any."""
    return _BRIDGE_SERVER


def build_gemini_web_prompt(system_instructions: str, user_message: str) -> str:
    """Combine system instructions and user message into a single Gemini Web prompt."""
    sys_text = system_instructions.strip()
    usr_text = user_message.strip()
    if sys_text and usr_text:
        return f"System instructions:\n{sys_text}\n\n---\n\nUser request:\n{usr_text}"
    return sys_text or usr_text


class GeminiWebBackend(ModelBackend):
    """Browser-tab protocol that drives gemini.google.com through the Chrome extension."""

    name = "gemini_web"
    label = "Gemini Web (Extension Tab)"
    description = (
        "Opens gemini.google.com via the Chrome extension, sends prompts, "
        "and streams the full response back."
    )
    is_live = False
    supports_tools = False
    supports_streaming = True

    async def generate(self, req: ModelRequest) -> str:
        server = req.bridge_server or get_bridge_server()
        if server is None or not getattr(server, "is_connected", False):
            raise RuntimeError(
                "Gemini Web backend requires the Chrome extension to be connected "
                "to the local bridge server."
            )

        prompt = build_gemini_web_prompt(req.system_instructions, req.user_message)
        chunks: list[str] = []

        def _on_chunk(delta: str) -> None:
            emit_text_chunk(req, delta, chunks)

        final_text = await server.gemini_chat(
            prompt,
            new_chat=True,
            open_if_missing=True,
            timeout_ms=180000,
            on_chunk=_on_chunk,
        )
        streamed = "".join(chunks)
        if final_text and final_text != streamed:
            if final_text.startswith(streamed):
                emit_text_chunk(req, final_text[len(streamed) :], chunks)
            elif not streamed:
                emit_text_chunk(req, final_text, chunks)
        return final_text or streamed
