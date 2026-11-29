"""Backwards-compatible shim re-exporting railmon.http.web."""

from railmon.domain._deprecation import warn_legacy_shim
from railmon.http.web import (
    List,
    GeoAssetCache,
    get_geojson_asset,
    get_spa_html,
    WebMapServer,
    install_signal_handlers,
    WebMapRequestHandler,
    ClientConnection,
    ServerConfig,
    ServerHealthMetrics,
    SSEMessage,
    TileProvider,
    MAX_CLIENT_QUEUE_DEPTH,
    MAX_SSE_CLIENTS,
    SSEBroadcaster,
    SSECapacityError,
    __version__,
    __author__,
)

__all__ = [
    "List",
    "GeoAssetCache",
    "get_geojson_asset",
    "get_spa_html",
    "WebMapServer",
    "install_signal_handlers",
    "WebMapRequestHandler",
    "ClientConnection",
    "ServerConfig",
    "ServerHealthMetrics",
    "SSEMessage",
    "TileProvider",
    "MAX_CLIENT_QUEUE_DEPTH",
    "MAX_SSE_CLIENTS",
    "SSEBroadcaster",
    "SSECapacityError",
    "__version__",
    "__author__",
]

warn_legacy_shim("server", "railmon.http.web")
