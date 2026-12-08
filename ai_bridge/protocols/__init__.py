from __future__ import annotations

from ..base import register_backend
from .antigravity import AntigravityBackend
from .antigravity_cli import AntigravityCLIBackend
from .codex_cli import CodexCLIBackend
from .gemini_interactions import GeminiStandardBackend
from .gemini_live import GeminiLiveBackend, is_live_interaction_done
from .gemini_web import GeminiWebBackend
from .openai_compatible import OpenAICompatibleBackend
from .opencode_cli import OpenCodeCLIBackend
from .qoder_cli import QoderCLIBackend


def register_builtin_protocols() -> None:
    """Register all built-in live and non-live AI protocol adapters."""
    for backend in (
        AntigravityBackend(),
        AntigravityCLIBackend(),
        CodexCLIBackend(),
        GeminiLiveBackend(),
        GeminiStandardBackend(),
        GeminiWebBackend(),
        OpenAICompatibleBackend(),
        OpenCodeCLIBackend(),
        QoderCLIBackend(),
    ):
        register_backend(backend)


register_builtin_protocols()

__all__ = [
    "AntigravityBackend",
    "AntigravityCLIBackend",
    "CodexCLIBackend",
    "GeminiLiveBackend",
    "GeminiStandardBackend",
    "GeminiWebBackend",
    "OpenAICompatibleBackend",
    "OpenCodeCLIBackend",
    "QoderCLIBackend",
    "is_live_interaction_done",
    "register_builtin_protocols",
]
