"""Background asyncio bridge thread and UI event queue (`AsyncBridgeRuntime`)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import logging
import queue
import threading
from collections.abc import Callable, Coroutine
from typing import Any

from ..bridge import CodeforcesBridgeServer
from ..core.errors import BridgeError, SkipStep, TaskCancelledError
from ..pipeline import ContestDumper

logger = logging.getLogger("cf_bridge.studio")


class AsyncBridgeRuntime:
    """Runs `CodeforcesBridgeServer` & background coroutines and queues UI callbacks."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self.server = CodeforcesBridgeServer(host=host, port=port)
        self.dumper = ContestDumper(self.server)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._startup_error: Exception | None = None
        self._active_future: concurrent.futures.Future[Any] | None = None
        self._ui_queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        if self._thread.is_alive():
            return
        self._thread.start()
        self._ready.wait(timeout=5.0)
        if self._startup_error is not None:
            raise self._startup_error

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self.server.start())
        except OSError as exc:
            self._startup_error = exc
            self._ready.set()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(self.server.stop())
            except RuntimeError as exc:
                logger.debug("Loop stop error: %s", exc)
            loop.close()

    def enqueue_ui(self, fn: Callable[[], None]) -> None:
        self._ui_queue.put(fn)

    def drain_ui_events(self, max_events: int = 200) -> int:
        processed = 0
        while processed < max_events:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                logger.exception("UI callback failed")
            processed += 1
        return processed

    def submit(
        self,
        coro: Coroutine[Any, Any, Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        if self._loop is None:
            on_error(RuntimeError("Background asyncio loop is not running."))
            return
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        self._active_future = fut

        def _done(done_fut: Any) -> None:
            if self._active_future is done_fut:
                self._active_future = None
            try:
                res = done_fut.result()
                self.enqueue_ui(functools.partial(on_success, res))
            except (concurrent.futures.CancelledError, asyncio.CancelledError):
                self.enqueue_ui(
                    functools.partial(
                        on_error, TaskCancelledError("Stopped by user.")
                    )
                )
            except (
                BridgeError,
                SkipStep,
                ValueError,
                OSError,
                RuntimeError,
                LookupError,
            ) as exc:
                self.enqueue_ui(functools.partial(on_error, exc))
            except Exception as exc:
                logger.exception("Unhandled background task error")
                self.enqueue_ui(functools.partial(on_error, exc))

        fut.add_done_callback(_done)

    def cancel_active(self) -> bool:
        fut = self._active_future
        if fut is None or fut.done():
            return False
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(fut.cancel)
        else:
            fut.cancel()
        return True

    def stop(self) -> None:
        self.cancel_active()
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)


__all__ = ["AsyncBridgeRuntime", "TaskCancelledError"]
