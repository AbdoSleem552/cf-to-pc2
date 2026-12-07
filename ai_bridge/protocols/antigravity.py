from __future__ import annotations

import json

from ..base import ModelBackend, ModelRequest, emit_text_chunk, emit_thought_chunk


class AntigravityBackend(ModelBackend):
    """Local Google Antigravity harness adapter with workspace & tool support."""

    name = "antigravity"
    label = "Antigravity Agent (Workspace Tools)"
    description = "Runs Gemini models through the Antigravity harness with local file reading/editing tools."
    is_live = False
    supports_tools = True

    async def generate(self, req: ModelRequest) -> str:
        try:
            from google.antigravity import Agent, CapabilitiesConfig, LocalAgentConfig
            from google.antigravity.types import (
                ModelAPIRetryConfig,
                ModelOutputRetryConfig,
                RetryConfig,
                Text,
                Thought,
                ToolCall,
                ToolResult,
            )
        except ImportError as exc:
            raise RuntimeError(
                "google-antigravity SDK is not installed in this Python environment. "
                "Install it with: pip install google-antigravity"
            ) from exc

        cfg = LocalAgentConfig(
            api_key=req.api_key,
            model=req.profile.model_id,
            retry_config=RetryConfig(
                api_retry=ModelAPIRetryConfig(
                    max_retries=req.max_api_retries,
                    initial_sleep_duration_ms=2000,
                    exponential_multiplier=2.0,
                    jitter_range=0.25,
                ),
                model_output_retry=ModelOutputRetryConfig(max_retries=5),
            ),
            system_instructions=req.system_instructions,
            capabilities=CapabilitiesConfig() if req.allow_write else None,
            workspaces=[str(req.workspace_dir)] if req.workspace_dir is not None else None,
        )

        chunks: list[str] = []
        async with Agent(cfg) as agent:
            response = await agent.chat(req.user_message)
            async for chunk in response.chunks:
                if isinstance(chunk, Text):
                    emit_text_chunk(req, chunk.text, chunks)
                elif isinstance(chunk, Thought):
                    emit_thought_chunk(req, chunk.text)
                elif isinstance(chunk, ToolCall):
                    if req.on_tool_call is not None:
                        req.on_tool_call(str(chunk.name), chunk.args)
                    if req.on_chat_event is not None:
                        args_str = json.dumps(chunk.args, ensure_ascii=False)
                        req.on_chat_event("tool", f"Call {chunk.name}({args_str})", False)
                elif isinstance(chunk, ToolResult) and req.on_chat_event is not None:
                    detail = f"Error: {chunk.error}" if chunk.error else str(chunk.result)
                    if len(detail) > 400:
                        detail = detail[:400] + "..."
                    req.on_chat_event("tool", f"Result {chunk.name}: {detail}", False)
        return "".join(chunks)
