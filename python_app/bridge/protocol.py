from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
from typing import Any


class BridgeError(Exception):
    """Base error for Codeforces extension bridge failures."""


class ExtensionNotConnectedError(BridgeError):
    """Raised when no browser extension is currently connected."""


class ExtensionTimeoutError(BridgeError):
    """Raised when the extension did not respond within the timeout."""


@dataclass
class ExtensionRequest:
    """Command sent from Python to the browser extension."""

    endpoint: str
    method: str = "GET"
    data: dict[str, Any] | str | None = None
    params: dict[str, Any] | None = None
    headers: dict[str, str] | None = None
    data_type: str = "auto"
    include_csrf: bool = False
    response_type: str = "auto"
    timeout_ms: int = 30000
    context: str = "auto"
    require_tab: bool = False

    def to_ws_payload(self, request_id: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": "request",
            "id": request_id,
            "endpoint": self.endpoint,
            "method": self.method.upper(),
            "data": self.data,
            "params": self.params,
            "headers": self.headers or {},
            "data_type": self.data_type,
            "include_csrf": self.include_csrf,
            "response_type": self.response_type,
            "timeout_ms": self.timeout_ms,
            "context": self.context,
            "require_tab": self.require_tab,
        }
        return payload


@dataclass
class ExtensionResponse:
    """HTTP response returned by the browser extension."""

    ok: bool
    status: int
    status_text: str = ""
    url: str = ""
    redirected: bool = False
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""
    body_encoding: str = "utf-8"
    json: Any = None
    executed_in: str = "unknown"
    error: str | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ExtensionResponse:
        return cls(
            ok=bool(raw.get("ok", False)),
            status=int(raw.get("status", 0) or 0),
            status_text=str(raw.get("status_text", "")),
            url=str(raw.get("url", "")),
            redirected=bool(raw.get("redirected", False)),
            headers=dict(raw.get("headers") or {}),
            body=str(raw.get("body", "")),
            body_encoding=str(raw.get("body_encoding", "utf-8")),
            json=raw.get("json"),
            executed_in=str(raw.get("executed_in", "unknown")),
            error=raw.get("error"),
        )

    def decoded_bytes(self) -> bytes:
        if self.body_encoding == "base64":
            return base64.b64decode(self.body)
        return self.body.encode("utf-8")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
