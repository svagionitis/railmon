"""Backwards-compatible shim re-exporting railmon.http.web.daemon."""

from railmon.http.web.daemon import (
    FrameType,
    Callable,
    Optional,
    Tuple,
    BoundedHTTPServer,
    HttpLimitsConfig,
    WebMapRequestHandler,
    ServerConfig,
    SSEBroadcaster,
    TrainStateStore,
    logger,
    WebMapServer,
    install_signal_handlers,
)

__all__ = [
    "FrameType",
    "Callable",
    "Optional",
    "Tuple",
    "BoundedHTTPServer",
    "HttpLimitsConfig",
    "WebMapRequestHandler",
    "ServerConfig",
    "SSEBroadcaster",
    "TrainStateStore",
    "logger",
    "WebMapServer",
    "install_signal_handlers",
]
