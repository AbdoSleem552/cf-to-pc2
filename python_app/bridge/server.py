from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Callable
from typing import Any, Self

from aiohttp import ContentTypeError, WSMsgType, web

from ai_bridge.protocols.gemini_web import set_bridge_server

from .protocol import (
    BridgeError,
    ExtensionNotConnectedError,
    ExtensionRequest,
    ExtensionResponse,
    ExtensionTimeoutError,
)

logger = logging.getLogger("cf_bridge")

_ACTIVE_BRIDGE_SERVER: CodeforcesBridgeServer | None = None


def set_active_bridge_server(server: CodeforcesBridgeServer | None) -> None:
    """Register or clear the process-wide active `CodeforcesBridgeServer`."""
    global _ACTIVE_BRIDGE_SERVER
    _ACTIVE_BRIDGE_SERVER = server
    set_bridge_server(server)


def get_active_bridge_server() -> CodeforcesBridgeServer | None:
    """Return the currently active `CodeforcesBridgeServer`, if any."""
    return _ACTIVE_BRIDGE_SERVER


class CodeforcesBridgeServer:
    """WebSocket + local HTTP server bridging Python apps with the Codeforces extension."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self._app = web.Application(client_max_size=64 * 1024 * 1024)
        self._app.router.add_get("/ws", self._handle_ws)
        self._app.router.add_get("/status", self._handle_status)
        self._app.router.add_post("/request", self._handle_http_request)
        self._app.router.add_get("/csrf", self._handle_http_csrf)

        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._actual_port: int | None = None

        self._active_ws: web.WebSocketResponse | None = None
        self._client_info: dict[str, Any] = {}
        self._connected_at: float | None = None
        self._connected_event = asyncio.Event()
        self._pending: dict[
            str, tuple[web.WebSocketResponse, asyncio.Future[dict[str, Any]]]
        ] = {}
        self._gemini_streams: dict[
            str, tuple[web.WebSocketResponse, asyncio.Queue[dict[str, Any]]]
        ] = {}

    @property
    def actual_port(self) -> int:
        return self._actual_port if self._actual_port is not None else self.port

    @property
    def ws_url(self) -> str:
        return f"ws://{self.host}:{self.actual_port}/ws"

    @property
    def http_url(self) -> str:
        return f"http://{self.host}:{self.actual_port}"

    @property
    def is_connected(self) -> bool:
        return self._active_ws is not None and not self._active_ws.closed

    async def start(self) -> None:
        if self._runner is not None:
            return
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port)
        await self._site.start()
        addresses = self._runner.addresses
        if addresses:
            self._actual_port = int(addresses[0][1])
        else:
            self._actual_port = self.port
        set_active_bridge_server(self)
        logger.info(
            "Codeforces bridge listening on %s (WebSocket: %s)",
            self.http_url,
            self.ws_url,
        )

    async def stop(self) -> None:
        if get_active_bridge_server() is self:
            set_active_bridge_server(None)
        self._fail_pending_for_socket(
            None, ExtensionNotConnectedError("Bridge server is shutting down.")
        )
        if self._active_ws is not None and not self._active_ws.closed:
            await self._active_ws.close(code=1001, message=b"Server shutdown")
        self._active_ws = None
        self._connected_event.clear()

        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
            self._site = None

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.stop()

    async def wait_for_extension(self, timeout: float | None = None) -> None:
        """Wait until the browser extension connects over WebSocket."""
        if self.is_connected:
            return
        if timeout is None:
            await self._connected_event.wait()
            return
        try:
            await asyncio.wait_for(self._connected_event.wait(), timeout=timeout)
        except TimeoutError as exc:
            raise ExtensionTimeoutError(
                f"Timed out waiting {timeout}s for browser extension to connect."
            ) from exc

    def status_dict(self) -> dict[str, Any]:
        return {
            "connected": self.is_connected,
            "ws_url": self.ws_url,
            "http_url": self.http_url,
            "connected_at": self._connected_at,
            "pending_requests": len(self._pending),
            "client_info": self._client_info if self.is_connected else None,
        }

    def _fail_pending_for_socket(
        self, target_ws: web.WebSocketResponse | None, exc: Exception
    ) -> None:
        for req_id in list(self._pending.keys()):
            owner_ws, fut = self._pending[req_id]
            if target_ws is None or owner_ws is target_ws:
                self._pending.pop(req_id, None)
                if not fut.done():
                    fut.set_exception(exc)
        for stream_id in list(self._gemini_streams.keys()):
            owner_ws, queue = self._gemini_streams[stream_id]
            if target_ws is None or owner_ws is target_ws:
                self._gemini_streams.pop(stream_id, None)
                queue.put_nowait({"type": "gemini_error", "error": str(exc)})

    async def _send_command(
        self, payload: dict[str, Any], timeout_s: float
    ) -> dict[str, Any]:
        ws = self._active_ws
        if ws is None or ws.closed:
            raise ExtensionNotConnectedError(
                "No Codeforces browser extension is currently connected."
            )

        req_id = str(payload.get("id") or uuid.uuid4())
        payload["id"] = req_id

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[req_id] = (ws, fut)

        try:
            await ws.send_str(json.dumps(payload))
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except TimeoutError as exc:
            raise ExtensionTimeoutError(
                f"Extension did not answer request {req_id} within {timeout_s:.1f}s."
            ) from exc
        finally:
            self._pending.pop(req_id, None)

    async def request(
        self,
        endpoint: str,
        method: str = "GET",
        *,
        data: dict[str, Any] | str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        data_type: str = "auto",
        include_csrf: bool = False,
        response_type: str = "auto",
        timeout_ms: int = 30000,
        context: str = "auto",
        require_tab: bool = False,
    ) -> ExtensionResponse:
        """Instruct the connected extension to perform an HTTP request on Codeforces."""
        req = ExtensionRequest(
            endpoint=endpoint,
            method=method,
            data=data,
            params=params,
            headers=headers,
            data_type=data_type,
            include_csrf=include_csrf,
            response_type=response_type,
            timeout_ms=timeout_ms,
            context=context,
            require_tab=require_tab,
        )
        return await self.execute_request(req)

    async def execute_request(self, req: ExtensionRequest) -> ExtensionResponse:
        if not isinstance(req.endpoint, str) or not req.endpoint.strip():
            raise ValueError("'endpoint' must be a non-empty string.")
        req_id = str(uuid.uuid4())
        payload = req.to_ws_payload(req_id)
        # Allow small overhead on top of extension's internal fetch timeout.
        wait_seconds = max(1.0, (req.timeout_ms / 1000.0) + 5.0)
        raw = await self._send_command(payload, timeout_s=wait_seconds)
        return ExtensionResponse.from_dict(raw)

    async def get(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ExtensionResponse:
        return await self.request(
            endpoint, method="GET", params=params, headers=headers, **kwargs
        )

    async def post(
        self,
        endpoint: str,
        *,
        data: dict[str, Any] | str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ExtensionResponse:
        return await self.request(
            endpoint,
            method="POST",
            data=data,
            params=params,
            headers=headers,
            **kwargs,
        )

    async def put(
        self,
        endpoint: str,
        *,
        data: dict[str, Any] | str | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ExtensionResponse:
        return await self.request(
            endpoint, method="PUT", data=data, headers=headers, **kwargs
        )

    async def delete(
        self,
        endpoint: str,
        *,
        data: dict[str, Any] | str | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ExtensionResponse:
        return await self.request(
            endpoint, method="DELETE", data=data, headers=headers, **kwargs
        )

    async def get_page_info(
        self, origin: str = "https://codeforces.com", timeout_s: float = 15.0
    ) -> dict[str, Any]:
        payload = {
            "type": "get_page_info",
            "id": str(uuid.uuid4()),
            "origin": origin,
        }
        return await self._send_command(payload, timeout_s=timeout_s)

    async def gemini_chat(
        self,
        prompt: str,
        *,
        new_chat: bool = True,
        open_if_missing: bool = True,
        timeout_ms: int = 180000,
        on_chunk: Callable[[str], None] | None = None,
    ) -> str:
        """Send a prompt to Gemini Web via the extension and stream back the full reply."""
        ws = self._active_ws
        if ws is None or ws.closed:
            raise ExtensionNotConnectedError(
                "No browser extension is currently connected."
            )

        stream_id = str(uuid.uuid4())
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._gemini_streams[stream_id] = (ws, queue)
        payload = {
            "type": "gemini_chat",
            "id": stream_id,
            "prompt": prompt,
            "new_chat": new_chat,
            "open_if_missing": open_if_missing,
            "timeout_ms": timeout_ms,
        }

        deadline = time.monotonic() + max(10.0, (timeout_ms / 1000.0) + 15.0)
        chunks: list[str] = []
        try:
            await ws.send_str(json.dumps(payload))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ExtensionTimeoutError(
                        f"Extension Gemini Web request {stream_id} timed out."
                    )
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=remaining)
                except TimeoutError as exc:
                    raise ExtensionTimeoutError(
                        f"Extension Gemini Web request {stream_id} timed out."
                    ) from exc

                ev_type = event.get("type")
                if ev_type == "gemini_chunk":
                    delta = str(event.get("delta") or "")
                    if delta:
                        chunks.append(delta)
                        if on_chunk is not None:
                            on_chunk(delta)
                elif ev_type == "gemini_done":
                    delta = str(event.get("delta") or "")
                    if delta:
                        chunks.append(delta)
                        if on_chunk is not None:
                            on_chunk(delta)
                    final_text = str(event.get("text") or "")
                    return final_text if final_text else "".join(chunks)
                elif ev_type == "gemini_error":
                    raise BridgeError(
                        str(event.get("error") or "Gemini Web extension error.")
                    )
        finally:
            self._gemini_streams.pop(stream_id, None)

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(
            heartbeat=30.0,
            max_msg_size=64 * 1024 * 1024,
        )
        await ws.prepare(request)

        previous_ws = self._active_ws
        self._active_ws = ws
        self._connected_at = time.time()
        self._client_info = {"remote": request.remote}
        self._connected_event.set()
        set_active_bridge_server(self)
        logger.info("Extension connected from %s", request.remote)

        if previous_ws is not None and previous_ws is not ws and not previous_ws.closed:
            self._fail_pending_for_socket(
                previous_ws,
                ExtensionNotConnectedError("Extension reconnected with a new socket."),
            )
            await previous_ws.close(code=1000, message=b"Replaced by new connection")

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(data, dict):
                        continue

                    msg_type = data.get("type")
                    if msg_type == "hello":
                        self._client_info = {
                            "remote": request.remote,
                            "client": data.get("client"),
                            "version": data.get("version"),
                        }
                        await ws.send_str(json.dumps({"type": "hello_ack"}))
                    elif msg_type == "ping":
                        await ws.send_str(
                            json.dumps({"type": "pong", "ts": data.get("ts")})
                        )
                    elif msg_type == "response":
                        req_id = str(data.get("id") or "")
                        entry = self._pending.pop(req_id, None)
                        if entry is not None:
                            _, fut = entry
                            if not fut.done():
                                fut.set_result(data)
                    elif msg_type in {"gemini_chunk", "gemini_done", "gemini_error"}:
                        stream_id = str(data.get("id") or "")
                        stream_entry = self._gemini_streams.get(stream_id)
                        if stream_entry is not None:
                            _, queue = stream_entry
                            queue.put_nowait(data)
                elif msg.type == WSMsgType.ERROR:
                    logger.warning("WebSocket error: %s", ws.exception())
        finally:
            self._fail_pending_for_socket(
                ws, ExtensionNotConnectedError("Extension disconnected.")
            )
            if self._active_ws is ws:
                self._active_ws = None
                self._connected_at = None
                self._connected_event.clear()
                set_active_bridge_server(self)
        logger.info("Extension disconnected")

        return ws

    async def _handle_status(self, _request: web.Request) -> web.Response:
        return web.json_response(self.status_dict())

    async def _handle_http_csrf(self, request: web.Request) -> web.Response:
        origin = request.query.get("origin", "https://codeforces.com")
        try:
            info = await self.get_page_info(origin=origin)
            return web.json_response(info)
        except ExtensionNotConnectedError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=503)
        except ExtensionTimeoutError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=504)

    async def _handle_http_request(self, request: web.Request) -> web.Response:
        try:
            payload = await request.json()
        except (json.JSONDecodeError, ContentTypeError, UnicodeDecodeError, ValueError):
            return web.json_response(
                {"ok": False, "error": "Request body must be valid JSON."}, status=400
            )

        if not isinstance(payload, dict):
            return web.json_response(
                {"ok": False, "error": "JSON body must be an object."}, status=400
            )

        endpoint = payload.get("endpoint")
        if not isinstance(endpoint, str) or not endpoint.strip():
            return web.json_response(
                {"ok": False, "error": "'endpoint' must be a non-empty string."},
                status=400,
            )

        timeout_ms = payload.get("timeout_ms", 30000)
        if not isinstance(timeout_ms, int) or timeout_ms <= 0:
            return web.json_response(
                {"ok": False, "error": "'timeout_ms' must be a positive integer."},
                status=400,
            )

        try:
            response = await self.request(
                endpoint=endpoint,
                method=str(payload.get("method", "GET")),
                data=payload.get("data"),
                params=payload.get("params"),
                headers=payload.get("headers"),
                data_type=str(payload.get("data_type", "auto")),
                include_csrf=bool(payload.get("include_csrf", False)),
                response_type=str(payload.get("response_type", "auto")),
                timeout_ms=timeout_ms,
                context=str(payload.get("context", "auto")),
                require_tab=bool(payload.get("require_tab", False)),
            )
            return web.json_response(response.to_dict())
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except ExtensionNotConnectedError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=503)
        except ExtensionTimeoutError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=504)
        except BridgeError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)
