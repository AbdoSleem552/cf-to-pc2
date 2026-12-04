"""Example: Use prompts/detect_problem_type.md and config.json with the Antigravity SDK."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from google.antigravity import Agent, CapabilitiesConfig, LocalAgentConfig
from google.antigravity.types import (
    ModelAPIRetryConfig,
    ModelOutputRetryConfig,
    RetryConfig,
)

from python_app.ai_agent import build_problem_analysis_message, load_prompt
from python_app.config import load_config, resolve_gemini_api_key, resolve_gemini_model


async def main() -> None:
    try:
        api_key = resolve_gemini_api_key()
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    cfg = load_config()
    target_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dumps" / "106733" / "A"
    system_instructions = load_prompt("detect_problem_type")
    user_prompt = build_problem_analysis_message(target_dir)

    config = LocalAgentConfig(
        api_key=api_key,
        model=resolve_gemini_model(),
        retry_config=RetryConfig(
            api_retry=ModelAPIRetryConfig(
                max_retries=cfg.ai_max_api_retries,
                initial_sleep_duration_ms=2000,
                exponential_multiplier=2.0,
                jitter_range=0.25,
            ),
            model_output_retry=ModelOutputRetryConfig(max_retries=5),
        ),
        system_instructions=system_instructions,
        capabilities=CapabilitiesConfig(),
        workspaces=[str(target_dir)],
    )

    async with Agent(config) as agent:
        response = await agent.chat(user_prompt)

        async for token in response:
            sys.stdout.write(token)
            sys.stdout.flush()
        print()

        async for call in response.tool_calls:
            print(f"[Tool] {call.name}: {call.args}")


if __name__ == "__main__":
    asyncio.run(main())
