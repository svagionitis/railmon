"""Layer 3 telemetry ingestion: HTTPS/SSE client, background workers, and cab launcher."""

from railmon.ingestion.cab_launcher import (
    build_player_command,
    detect_video_player,
    launch_cab_stream,
    launch_detached_player,
    sanitize_train_identifier,
    validate_cab_train_identifier,
    validate_stream_url,
)
from railmon.ingestion.client import (
    ALLOWED_BASE_HOSTS,
    ALLOWED_BASE_SCHEMES,
    BASE_URL,
    DEFAULT_HEADERS,
    MAX_REST_RESPONSE_BYTES,
    RailwayGovClient,
    _quote_path_segment,
    _SameOriginRedirectHandler,
    parse_retry_after,
    validate_base_url,
)
from railmon.ingestion.workers import ReplayWorker, StreamWorker

__all__ = [
    "ALLOWED_BASE_HOSTS",
    "ALLOWED_BASE_SCHEMES",
    "BASE_URL",
    "DEFAULT_HEADERS",
    "MAX_REST_RESPONSE_BYTES",
    "RailwayGovClient",
    "ReplayWorker",
    "StreamWorker",
    "_SameOriginRedirectHandler",
    "_quote_path_segment",
    "build_player_command",
    "detect_video_player",
    "launch_cab_stream",
    "launch_detached_player",
    "parse_retry_after",
    "sanitize_train_identifier",
    "validate_base_url",
    "validate_cab_train_identifier",
    "validate_stream_url",
]
