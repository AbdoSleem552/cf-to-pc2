from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import threading
import tkinter as tk
from collections.abc import Callable, Coroutine
from typing import Any

from ..dumper import ContestDumper
from ..models import BridgeError
from ..pipeline.models import SkipStep
from ..server import CodeforcesBridgeServer

logger = logging.getLogger("cf_bridge.gui")


class TaskCancelledError(RuntimeError):
    """Raised when the user clicks Stop to cancel a running background task."""


class BridgeRuntime:
    """Runs `CodeforcesBridgeServer` inside a background asyncio thread for Tkinter."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.server = CodeforcesBridgeServer(host=host, port=port)
        self.dumper = ContestDumper(self.server)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._startup_error: Exception | None = None
        self._active_future: concurrent.futures.Future[Any] | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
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

    def submit(
        self,
        coro: Coroutine[Any, Any, Any],
        tk_root: tk.Tk,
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

                def _deliver_ok() -> None:
                    on_success(res)

                tk_root.after(0, _deliver_ok)
            except (concurrent.futures.CancelledError, asyncio.CancelledError):
                def _deliver_cancel() -> None:
                    on_error(TaskCancelledError("Stopped by user."))

                tk_root.after(0, _deliver_cancel)
            except (
                BridgeError,
                SkipStep,
                ValueError,
                OSError,
                RuntimeError,
                LookupError,
            ) as exc:

                def _deliver_err(captured: Exception = exc) -> None:
                    on_error(captured)

                tk_root.after(0, _deliver_err)

        fut.add_done_callback(_done)

    def cancel_active(self) -> bool:
        """Cancel the currently running background task if one is active."""
        fut = self._active_future
        if fut is None or fut.done():
            return False
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(fut.cancel)
        else:
            fut.cancel()
        return True

    def stop(self) -> None:
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=3.0)
