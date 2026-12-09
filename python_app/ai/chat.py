"""Interactive problem-grounded Agent Chat runner."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ai_bridge import ChatEventCallback, build_problem_chat_message

from . import generation


async def chat_with_ai_about_problem(
    problem_dir: Path,
    question: str,
    *,
    context_keys: set[str] | None = None,
    history: list[tuple[str, str]] | None = None,
    api_key: str | None = None,
    model: str | None = None,
    config_path: Path | None = None,
    bridge_server: Any = None,
    prompts_dir: Path | None = None,
    on_token: Callable[[str], None] | None = None,
    on_chat_event: ChatEventCallback | None = None,
) -> dict[str, Any]:
    """Run an interactive Agent Chat turn grounded in the active problem workspace."""
    msg = build_problem_chat_message(
        problem_dir,
        question,
        context_keys=context_keys,
        history=history,
    )
    extra_kw: dict[str, Any] = {}
    if config_path is not None:
        extra_kw["config_path"] = config_path
    if bridge_server is not None:
        extra_kw["bridge_server"] = bridge_server
    reply = await generation.run_prompt_with_agent(
        "problem_chat",
        msg,
        workspace_dir=problem_dir,
        api_key=api_key,
        model=model,
        allow_write=False,
        prompts_dir=prompts_dir,
        on_token=on_token,
        on_chat_event=on_chat_event,
        **extra_kw,
    )
    return {"reply": reply, "char_count": len(reply)}


__all__ = ["chat_with_ai_about_problem"]
