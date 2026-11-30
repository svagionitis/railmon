"""Embedded zero-dependency web map server package for railmon."""

from typing import List

from railmon.domain import _version as _railmon_version

from railmon.http.web.assets import (
    GeoAssetCache,
    get_geojson_asset,
    get_spa_html,
)
from railmon.http.web.boards import (
    WebStationBoardEntry,
    compute_web_station_board,
    resolve_web_station,
)
from railmon.http.web.daemon import (
    WebMapServer,
    install_signal_handlers,
    install_web_signal_handlers,
)
from railmon.http.web.handler import (
    WebMapRequestHandler,
)
from railmon.http.web.live_api import (
    ApiResponse,
    ScheduleFetcher,
    WebScheduleCache,
)
from railmon.http.web.models import (
    ClientConnection,
    ServerConfig,
    ServerHealthMetrics,
    SSEMessage,
    TileProvider,
)
from railmon.http.web.openapi import (
    OPENAPI_VERSION,
    build_openapi_resp,
    build_openapi_spec,
)
from railmon.http.web.sse import (
    MAX_CLIENT_QUEUE_DEPTH,
    MAX_SSE_CLIENTS,
    SSEBroadcaster,
    SSECapacityError,
)
from railmon.http.web.static_assets import (
    STATIC_ASSET_MIME,
    StaticAssetCache,
    get_static_asset_response,
)

__version__: str = _railmon_version.__version__
__author__: str = _railmon_version.__author__

__all__: List[str] = [
    "__version__",
    "__author__",
    "MAX_CLIENT_QUEUE_DEPTH",
    "MAX_SSE_CLIENTS",
    "OPENAPI_VERSION",
    "ApiResponse",
    "ClientConnection",
    "GeoAssetCache",
    "ScheduleFetcher",
    "ServerConfig",
    "ServerHealthMetrics",
    "SSEBroadcaster",
    "SSECapacityError",
    "SSEMessage",
    "STATIC_ASSET_MIME",
    "StaticAssetCache",
    "TileProvider",
    "WebMapRequestHandler",
    "WebMapServer",
    "WebScheduleCache",
    "WebStationBoardEntry",
    "build_openapi_resp",
    "build_openapi_spec",
    "compute_web_station_board",
    "get_geojson_asset",
    "get_spa_html",
    "get_static_asset_response",
    "install_signal_handlers",
    "install_web_signal_handlers",
    "resolve_web_station",
]
