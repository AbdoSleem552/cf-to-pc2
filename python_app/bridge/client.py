from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .protocol import (
    BridgeError,
    ExtensionNotConnectedError,
    ExtensionResponse,
    ExtensionTimeoutError,
)


class CodeforcesBridgeClient:
    """Synchronous Python client for sending requests via a running CodeforcesBridgeServer."""

    def __init__(self, base_url: str = "http://127.0.0.1:8765") -> None:
        self.base_url = base_url.rstrip("/")

    def _http_json(
        self,
        path: str,
        method: str = "GET",
        payload: dict[str, Any] | None = None,
        timeout: float = 35.0,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        body = None
        headers: dict[str, str] = {}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw_err = exc.read().decode("utf-8", errors="replace")
            try:
                err_json = json.loads(raw_err)
                msg = err_json.get("error") or raw_err
            except (json.JSONDecodeError, TypeError, ValueError):
                msg = raw_err
            if exc.code == 503:
                raise ExtensionNotConnectedError(msg) from exc
            if exc.code == 504:
                raise ExtensionTimeoutError(msg) from exc
            raise BridgeError(f"Bridge HTTP {exc.code}: {msg}") from exc
        except urllib.error.URLError as exc:
            raise BridgeError(
                f"Cannot reach Codeforces bridge server at {self.base_url}: {exc.reason}"
            ) from exc

    def status(self, timeout: float = 5.0) -> dict[str, Any]:
        return self._http_json("/status", method="GET", timeout=timeout)

    def is_connected(self) -> bool:
        return bool(self.status().get("connected", False))

    def get_page_info(
        self, origin: str = "https://codeforces.com", timeout: float = 15.0
    ) -> dict[str, Any]:
        query = urllib.parse.urlencode({"origin": origin})
        return self._http_json(f"/csrf?{query}", method="GET", timeout=timeout)

    def request(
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
        payload: dict[str, Any] = {
            "endpoint": endpoint,
            "method": method.upper(),
            "data": data,
            "params": params,
            "headers": headers or {},
            "data_type": data_type,
            "include_csrf": include_csrf,
            "response_type": response_type,
            "timeout_ms": timeout_ms,
            "context": context,
            "require_tab": require_tab,
        }
        http_timeout = max(5.0, (timeout_ms / 1000.0) + 10.0)
        raw = self._http_json(
            "/request", method="POST", payload=payload, timeout=http_timeout
        )
        return ExtensionResponse.from_dict(raw)

    def get(
        self,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ExtensionResponse:
        return self.request(
            endpoint, method="GET", params=params, headers=headers, **kwargs
        )

    def post(
        self,
        endpoint: str,
        *,
        data: dict[str, Any] | str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ExtensionResponse:
        return self.request(
            endpoint,
            method="POST",
            data=data,
            params=params,
            headers=headers,
            **kwargs,
        )

    def put(
        self,
        endpoint: str,
        *,
        data: dict[str, Any] | str | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ExtensionResponse:
        return self.request(
            endpoint, method="PUT", data=data, headers=headers, **kwargs
        )

    def delete(
        self,
        endpoint: str,
        *,
        data: dict[str, Any] | str | None = None,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> ExtensionResponse:
        return self.request(
            endpoint, method="DELETE", data=data, headers=headers, **kwargs
        )
