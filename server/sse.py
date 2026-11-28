"""Backwards-compatible shim re-exporting railmon.http.web.sse."""

from railmon.http.web.sse import (
    Dict,
    List,
    Optional,
    validate_positive_int,
    ClientConnection,
    ServerHealthMetrics,
    logger,
    MAX_CLIENT_QUEUE_DEPTH,
    MAX_SSE_CLIENTS,
    SSECapacityError,
    SSEBroadcaster,
)

__all__ = [
    "Dict",
    "List",
    "Optional",
    "validate_positive_int",
    "ClientConnection",
    "ServerHealthMetrics",
    "logger",
    "MAX_CLIENT_QUEUE_DEPTH",
    "MAX_SSE_CLIENTS",
    "SSECapacityError",
    "SSEBroadcaster",
]
