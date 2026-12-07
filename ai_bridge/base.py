from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .client import ChatEventCallback
from .models import ModelProfile


@dataclass(slots=True)
class ModelRequest:
    """Normalized prompt execution request passed to any `ModelBackend` protocol adapter."""

    prompt_name: str
    system_instructions: str
    user_message: str
    profile: ModelProfile
    api_key: str = ""
    workspace_dir: Path | None = None
    allow_write: bool = False
    max_api_retries: int = 20
    on_token: Callable[[str], None] | None = None
    on_tool_call: Callable[[str, Any], None] | None = None
    on_chat_event: ChatEventCallback | None = None
    bridge_server: Any = None


def emit_text_chunk(req: ModelRequest, text: str, chunks: list[str]) -> None:
    """Append and stream a model text chunk to all request callbacks."""
    if not text:
        return
    chunks.append(text)
    if req.on_token is not None:
        req.on_token(text)
    if req.on_chat_event is not None:
        req.on_chat_event("model", text, True)


def emit_thought_chunk(req: ModelRequest, text: str) -> None:
    """Stream a model reasoning/thought chunk if the caller subscribed to chat events."""
    if text and req.on_chat_event is not None:
        req.on_chat_event("thought", text, True)


def combine_system_and_user_prompt(system_instructions: str, user_message: str) -> str:
    """Format system instructions and a user message into a single standalone prompt."""
    sys_text = system_instructions.strip()
    usr_text = user_message.strip()
    if sys_text and usr_text:
        return f"System instructions:\n{sys_text}\n\n---\n\nUser request:\n{usr_text}"
    return sys_text or usr_text


class ModelBackend(ABC):
    """Unified global interface implemented by every live and non-live AI protocol."""

    name: str
    label: str
    description: str
    is_live: bool = False
    supports_tools: bool = False
    supports_streaming: bool = True

    @abstractmethod
    async def generate(self, req: ModelRequest) -> str:
        """Execute a single prompt turn against this protocol and return final text."""


_BACKENDS: dict[str, ModelBackend] = {}


def register_backend(backend: ModelBackend) -> None:
    """Register or override a named `ModelBackend` protocol adapter."""
    _BACKENDS[backend.name] = backend


def get_backend(name: str) -> ModelBackend:
    """Return a registered `ModelBackend` adapter by protocol name."""
    key = name.strip()
    if key not in _BACKENDS:
        available = ", ".join(sorted(_BACKENDS))
        raise ValueError(
            f"Unknown model backend {name!r}. Registered backends: {available}"
        )
    return _BACKENDS[key]


def list_backends(*, live: bool | None = None) -> list[ModelBackend]:
    """Return registered `ModelBackend` adapters, optionally filtered by `is_live`."""
    items = list(_BACKENDS.values())
    if live is None:
        return items
    return [b for b in items if b.is_live is live]
