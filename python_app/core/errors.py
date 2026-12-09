"""Shared domain and runtime exception types across python_app layers."""

from __future__ import annotations


class BridgeError(Exception):
    """Base error for Codeforces extension bridge failures."""


class ExtensionNotConnectedError(BridgeError):
    """Raised when no browser extension is currently connected."""


class ExtensionTimeoutError(BridgeError):
    """Raised when the extension did not respond within the timeout."""


class SkipStep(Exception):
    """Raised inside a pipeline step when it is skipped rather than failed."""


class TaskCancelledError(RuntimeError):
    """Raised when the user stops a running background task."""


__all__ = [
    "BridgeError",
    "ExtensionNotConnectedError",
    "ExtensionTimeoutError",
    "SkipStep",
    "TaskCancelledError",
]
