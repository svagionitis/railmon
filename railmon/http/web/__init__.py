"""Embedded zero-dependency web map server package for railmon."""

from typing import List

from railmon.domain import _version as _railmon_version

from railmon.http.web.assets import (
    GeoAssetCache,
    get_geojson_asset,
    get_spa_html,
)
from railmon.http.web.daemon import (
    WebMapServer,
    install_signal_handlers,
    install_web_signal_handlers,
)
from railmon.http.web.handler import (
    WebMapRequestHandler,
)
from railmon.http.web.models import (
    ClientConnection,
    ServerConfig,
    ServerHealthMetrics,
    SSEMessage,
    TileProvider,
)
from railmon.http.web.sse import (
    MAX_CLIENT_QUEUE_DEPTH,
    MAX_SSE_CLIENTS,
    SSEBroadcaster,
    SSECapacityError,
)

__version__: str = _railmon_version.__version__
__author__: str = _railmon_version.__author__

__all__: List[str] = [
    "__version__",
    "__author__",
    "MAX_CLIENT_QUEUE_DEPTH",
    "MAX_SSE_CLIENTS",
    "ClientConnection",
    "GeoAssetCache",
    "ServerConfig",
    "ServerHealthMetrics",
    "SSEBroadcaster",
    "SSECapacityError",
    "SSEMessage",
    "TileProvider",
    "WebMapRequestHandler",
    "WebMapServer",
    "get_geojson_asset",
    "get_spa_html",
    "install_signal_handlers",
    "install_web_signal_handlers",
]
