"""Minimal interactive Gemini Live chat (text in, transcribed audio out).

Usage:  set GEMINI_API_KEY=... ; python examples/gemini_live_chat.py
"""

import asyncio
import os

from google import genai
from google.genai import types

# SDK 3.0+ defaults to v1; Live API requires v1beta
client = genai.Client(
    api_key=os.environ.get("GEMINI_API_KEY", ""),
    http_options={"api_version": "v1beta"},
)

MODEL = "gemini-4-live"

CONFIG = types.LiveConnectConfig(
    # AUDIO is required; output_audio_transcription streams the text reply
    response_modalities=["AUDIO"],
    output_audio_transcription=types.AudioTranscriptionConfig(),
    # Set thinking depth to MEDIUM (options: "MINIMAL", "LOW", "MEDIUM", "HIGH")
    thinking_config=types.ThinkingConfig(thinking_level="MEDIUM"),
    system_instruction=types.Content(
        parts=[types.Part(text="You are a concise, helpful assistant.")]
    ),
)


def is_interaction_done(server_content: types.LiveServerContent) -> bool:
    # With background reasoning active, wait until interaction_status is IDLE
    status = server_content.interaction_status
    if (
        status is not None
        and status != types.InteractionStatus.INTERACTION_STATUS_UNSPECIFIED
    ):
        return status == types.InteractionStatus.IDLE
    return bool(server_content.turn_complete)


async def chat():
    async with client.aio.live.connect(model=MODEL, config=CONFIG) as session:
        print("Connected to Gemini Live (Thinking: MEDIUM)! Type 'exit' to quit.\n")

        while True:
            # Run input() in a thread so it doesn't block the WebSocket loop
            user_input = await asyncio.to_thread(input, "You: ")
            if user_input.strip().lower() in {"exit", "quit"}:
                break
            if not user_input.strip():
                continue

            # Send text message and signal end of turn
            await session.send_client_content(
                turns=types.Content(
                    role="user", parts=[types.Part(text=user_input)]
                ),
                turn_complete=True,
            )

            print("Gemini: ", end="", flush=True)
            async for response in session.receive():
                server_content = response.server_content
                if server_content is None:
                    continue

                # Stream the text transcript as chunks arrive
                if (
                    server_content.output_transcription
                    and server_content.output_transcription.text
                ):
                    print(
                        server_content.output_transcription.text,
                        end="",
                        flush=True,
                    )

                # Stop reading only after background reasoning and final output finish
                if is_interaction_done(server_content):
                    print("\n")
                    break


if __name__ == "__main__":
    asyncio.run(chat())