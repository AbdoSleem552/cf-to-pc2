"""Browser extension WebSocket/HTTP bridge server, client, and protocol models."""

from .client import CodeforcesBridgeClient
from .protocol import (
    BridgeError,
    ExtensionNotConnectedError,
    ExtensionRequest,
    ExtensionResponse,
    ExtensionTimeoutError,
)
from .server import (
    CodeforcesBridgeServer,
    get_active_bridge_server,
    set_active_bridge_server,
)

__all__ = [
    "BridgeError",
    "CodeforcesBridgeClient",
    "CodeforcesBridgeServer",
    "ExtensionNotConnectedError",
    "ExtensionRequest",
    "ExtensionResponse",
    "ExtensionTimeoutError",
    "get_active_bridge_server",
    "set_active_bridge_server",
]
