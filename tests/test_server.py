from __future__ import annotations

import asyncio
import json
from typing import Any

import aiohttp
import pytest

from python_app import (
    BridgeError,
    CodeforcesBridgeClient,
    CodeforcesBridgeServer,
    ExtensionNotConnectedError,
    ExtensionTimeoutError,
)


async def _mock_extension_worker(
    ws_url: str,
    handler: Any,
) -> tuple[aiohttp.ClientSession, aiohttp.ClientWebSocketResponse, asyncio.Task[None]]:
    session = aiohttp.ClientSession()
    ws = await session.ws_connect(ws_url)
    await ws.send_json(
        {"type": "hello", "client": "mock-extension", "version": "1.0.0"}
    )
    ack = await ws.receive_json()
    assert ack["type"] == "hello_ack"

    async def loop() -> None:
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            if data.get("type") == "ping":
                await ws.send_json({"type": "pong", "ts": data.get("ts")})
            elif data.get("type") in {"request", "get_page_info", "get_csrf"}:
                reply = await handler(data)
                await ws.send_json({"type": "response", "id": data["id"], **reply})

    task = asyncio.create_task(loop())
    return session, ws, task


@pytest.mark.asyncio
async def test_request_fails_when_extension_not_connected() -> None:
    async with CodeforcesBridgeServer(host="127.0.0.1", port=0) as server:
        assert not server.is_connected
        with pytest.raises(ExtensionNotConnectedError):
            await server.request("/api/user.info?handles=tourist")

        async with (
            aiohttp.ClientSession() as session,
            session.post(
                f"{server.http_url}/request",
                json={"endpoint": "/api/user.info", "method": "GET"},
            ) as resp,
        ):
            assert resp.status == 503


@pytest.mark.asyncio
async def test_bridge_routes_get_and_post_requests_and_sync_client() -> None:
    seen_commands: list[dict[str, Any]] = []

    async def mock_handler(cmd: dict[str, Any]) -> dict[str, Any]:
        seen_commands.append(cmd)
        if cmd["type"] == "get_page_info":
            return {
                "ok": True,
                "source": "content_script",
                "origin": "https://codeforces.com",
                "url": "https://codeforces.com/",
                "csrf_token": "cf_csrf_xyz",
                "handle": "tourist",
                "error": None,
            }
        return {
            "ok": True,
            "status": 200,
            "status_text": "OK",
            "url": f"https://codeforces.com{cmd['endpoint']}",
            "redirected": False,
            "headers": {"content-type": "application/json"},
            "body": json.dumps({"echo_method": cmd["method"], "echo_data": cmd["data"]}),
            "body_encoding": "utf-8",
            "json": {"echo_method": cmd["method"], "echo_data": cmd["data"]},
            "executed_in": "content_script",
            "error": None,
        }

    async with CodeforcesBridgeServer(host="127.0.0.1", port=0) as server:
        session, ws, task = await _mock_extension_worker(server.ws_url, mock_handler)
        try:
            await server.wait_for_extension(timeout=2.0)
            assert server.is_connected

            # Async GET with query dict
            get_resp = await server.get(
                "/api/user.info",
                params={"handles": "tourist"},
            )
            assert get_resp.ok
            assert get_resp.status == 200
            assert get_resp.executed_in == "content_script"
            assert seen_commands[-1]["method"] == "GET"
            assert seen_commands[-1]["params"] == {"handles": "tourist"}

            # Async POST with data + include_csrf
            post_resp = await server.post(
                "/data/customtest",
                data={"action": "check", "sourceCode": "int main(){}"},
                data_type="form",
                include_csrf=True,
            )
            assert post_resp.ok
            assert post_resp.json["echo_method"] == "POST"
            assert seen_commands[-1]["include_csrf"] is True
            assert seen_commands[-1]["data_type"] == "form"
            assert seen_commands[-1]["data"]["action"] == "check"

            # Sync client via HTTP API in worker thread
            client = CodeforcesBridgeClient(server.http_url)
            status = await asyncio.to_thread(client.status)
            assert status["connected"] is True

            csrf_info = await asyncio.to_thread(client.get_page_info)
            assert csrf_info["csrf_token"] == "cf_csrf_xyz"
            assert csrf_info["handle"] == "tourist"

            sync_resp = await asyncio.to_thread(
                client.request,
                "/contest/1/submit",
                "POST",
                data={"submittedProblemIndex": "A", "source": "print(1)"},
                include_csrf=True,
            )
            assert sync_resp.ok
            assert sync_resp.json["echo_method"] == "POST"
            assert sync_resp.json["echo_data"]["submittedProblemIndex"] == "A"
        finally:
            await ws.close()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await session.close()


@pytest.mark.asyncio
async def test_bridge_disconnect_mid_request_and_timeout() -> None:
    async def silent_handler(_cmd: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(5)
        return {"ok": True, "status": 200}

    async with CodeforcesBridgeServer(host="127.0.0.1", port=0) as server:
        session, ws, task = await _mock_extension_worker(server.ws_url, silent_handler)
        try:
            await server.wait_for_extension(timeout=2.0)

            # Timeout test (timeout_ms=50 -> wait_seconds max(1.0, ...) = 1.0? Wait:
            # _send_command uses wait_seconds = max(1.0, timeout_ms/1000 + 5.0), so let's
            # test _send_command directly for fast timeout, and test disconnect mid-flight!)
            with pytest.raises(ExtensionTimeoutError):
                await server._send_command(
                    {"type": "request", "endpoint": "/api/test", "method": "GET"},
                    timeout_s=0.1,
                )

            # Disconnect mid-request raises ExtensionNotConnectedError
            pending_req = asyncio.create_task(
                server.request("/api/user.info?handles=tourist")
            )
            await asyncio.sleep(0.05)
            await ws.close()
            with pytest.raises(ExtensionNotConnectedError):
                await pending_req
        finally:
            if not ws.closed:
                await ws.close()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await session.close()


@pytest.mark.asyncio
async def test_bridge_gemini_chat_streaming_and_authoritative_done() -> None:
    async with CodeforcesBridgeServer(host="127.0.0.1", port=0) as server:
        session = aiohttp.ClientSession()
        ws = await session.ws_connect(server.ws_url)
        await ws.send_str(
            json.dumps({"type": "hello", "client": "test", "version": "1.2.0"})
        )

        async def _worker() -> None:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                cmd = json.loads(msg.data)
                if cmd.get("type") != "gemini_chat":
                    continue
                stream_id = cmd["id"]
                assert cmd["open_if_missing"] is True
                assert cmd["new_chat"] is True
                if "FAIL" in cmd["prompt"]:
                    await ws.send_str(
                        json.dumps(
                            {
                                "type": "gemini_error",
                                "id": stream_id,
                                "error": "Gemini tab error",
                            }
                        )
                    )
                else:
                    await ws.send_str(
                        json.dumps(
                            {
                                "type": "gemini_chunk",
                                "id": stream_id,
                                "delta": "Hello ",
                                "text": "Hello ",
                            }
                        )
                    )
                    await asyncio.sleep(0.01)
                    await ws.send_str(
                        json.dumps(
                            {
                                "type": "gemini_done",
                                "id": stream_id,
                                "delta": "world!",
                                "text": "Hello world!",
                            }
                        )
                    )

        worker_task = asyncio.create_task(_worker())
        try:
            await server.wait_for_extension(timeout=2.0)
            seen_chunks: list[str] = []
            reply = await server.gemini_chat(
                "Say hello",
                on_chunk=seen_chunks.append,
            )
            assert reply == "Hello world!"
            assert seen_chunks == ["Hello ", "world!"]

            with pytest.raises(BridgeError, match="Gemini tab error"):
                await server.gemini_chat("FAIL please")
        finally:
            await ws.close()
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            await session.close()
