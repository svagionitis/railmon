"""Self-documenting OpenAPI 3.1.0 schema builder for railmon serve (G7).

Generates a deterministic, zero-dependency OpenAPI 3.1.0 specification covering
all REST, SSE, GeoJSON, Prometheus/OpenMetrics, SQLite analytics, and GTFS-RT
endpoints exposed by ``railmon.http.web.handler.WebMapRequestHandler``.
"""

from functools import lru_cache
import json
from typing import Any, Dict, List, Optional, Sequence

from railmon.domain._version import __version__
from railmon.http.web.live_api import ApiResponse

OPENAPI_VERSION: str = "3.1.0"
JSON_MIME: str = "application/json; charset=utf-8"
GEOJSON_MIME: str = "application/geo+json; charset=utf-8"
SSE_MIME: str = "text/event-stream"
PROM_MIME: str = "text/plain; version=0.0.4; charset=utf-8"
OPENMETRICS_MIME: str = "application/openmetrics-text; version=1.0.0; charset=utf-8"
PROTOBUF_MIME: str = "application/x-protobuf"
CSV_MIME: str = "text/csv; charset=utf-8"


def _ref(schema_name: str) -> Dict[str, str]:
    """Build a JSON Pointer $ref into components.schemas."""
    return {"$ref": f"#/components/schemas/{schema_name}"}


def _param(
    name: str,
    location: str,
    schema_type: str,
    description: str,
    *,
    required: bool = False,
    enum: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Build a reusable OpenAPI parameter descriptor."""
    schema: Dict[str, Any] = {"type": schema_type}
    if enum is not None:
        schema["enum"] = list(enum)
    return {
        "name": name,
        "in": location,
        "required": required,
        "description": description,
        "schema": schema,
    }


def _json_resp(description: str, schema: Dict[str, Any]) -> Dict[str, Any]:
    """Build a JSON response descriptor."""
    return {
        "description": description,
        "content": {"application/json": {"schema": schema}},
    }


def _error_resp(description: str) -> Dict[str, Any]:
    """Build a standard JSON error response descriptor."""
    return _json_resp(description, _ref("ErrorEnvelope"))


def _get_op(
    op_id: str,
    tag: str,
    summary: str,
    responses: Dict[str, Any],
    *,
    parameters: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build a read-only GET path item with HEAD parity noted."""
    op: Dict[str, Any] = {
        "operationId": op_id,
        "tags": [tag],
        "summary": summary,
        "responses": responses,
    }
    if parameters:
        op["parameters"] = parameters
    return {"get": op}


def _build_schemas() -> Dict[str, Any]:
    """Construct reusable OpenAPI component schemas."""
    return {
        "ErrorEnvelope": {
            "type": "object",
            "required": ["error", "message"],
            "properties": {
                "error": {"type": ["integer", "string"]},
                "message": {"type": "string"},
                "path": {"type": "string"},
            },
        },
        "TrainSummary": {
            "type": "object",
            "required": ["id", "train_number", "lat", "lng", "speed", "delay"],
            "properties": {
                "id": {"type": "string"},
                "train_number": {"type": "string"},
                "lat": {"type": "number"},
                "lng": {"type": "number"},
                "speed": {"type": "number"},
                "delay": {"type": "number"},
                "heading": {"type": "number"},
                "corridor": {"type": "string"},
                "service_type": {"type": "string"},
                "train_type": {"type": "string"},
                "origin": {"type": "string"},
                "destination": {"type": "string"},
                "next_station": {"type": "string"},
                "last_update": {"type": "number"},
                "trail_count": {"type": "integer"},
            },
        },
        "ConflictAlert": {
            "type": "object",
            "required": ["conflict_id", "severity", "type", "train_a", "train_b"],
            "properties": {
                "conflict_id": {"type": "string"},
                "severity": {"type": "string"},
                "type": {"type": "string"},
                "train_a": {"type": "string"},
                "train_b": {"type": "string"},
                "distance_km": {"type": "number"},
                "closing_speed_kmh": {"type": "number"},
                "corridor": {"type": "string"},
                "message": {"type": "string"},
                "timestamp": {"type": "number"},
            },
        },
        "SensorHealthReport": {
            "type": "object",
            "properties": {
                "generated_at": {"type": "string"},
                "summary": {"type": "object"},
                "trains": {"type": "array", "items": {"type": "object"}},
            },
        },
        "SlowOrdersReport": {
            "type": "object",
            "properties": {
                "generated_at": {"type": "string"},
                "slow_orders": {"type": "array", "items": {"type": "object"}},
                "speed_limits": {"type": "array", "items": {"type": "object"}},
                "overspeed_trains": {"type": "array", "items": {"type": "object"}},
            },
        },
        "AlertLogEntry": {
            "type": "object",
            "required": ["id", "severity", "category", "headline", "is_active"],
            "properties": {
                "id": {"type": "integer"},
                "timestamp": {"type": "number"},
                "severity": {"type": "string", "enum": ["OK", "CAREFUL", "WARNING", "CRITICAL"]},
                "category": {"type": "string"},
                "headline": {"type": "string"},
                "message": {"type": "string"},
                "is_active": {"type": "boolean"},
                "train_id": {"type": ["string", "null"]},
                "train_number": {"type": ["string", "null"]},
            },
        },
        "AlertsResponse": {
            "type": "object",
            "required": ["active_counts", "total_counts", "count", "alerts"],
            "properties": {
                "active_counts": {"type": "object"},
                "total_counts": {"type": "object"},
                "count": {"type": "integer"},
                "alerts": {"type": "array", "items": _ref("AlertLogEntry")},
            },
        },
        "HealthResponse": {
            "type": "object",
            "required": ["status", "active_trains_count", "connection_status"],
            "properties": {
                "status": {"type": "string"},
                "active_trains_count": {"type": "integer"},
                "connection_status": {"type": "string"},
                "total_messages_received": {"type": "integer"},
                "tile_provider": {"type": "string"},
                "active_http_connections": {"type": "integer"},
                "max_http_connections": {"type": "integer"},
                "rejected_http_connections": {"type": "integer"},
                "db_available": {"type": "boolean"},
                "schedule_fetcher_available": {"type": "boolean"},
            },
        },
        "StationBoardResponse": {
            "type": "object",
            "properties": {
                "station": {"type": "object"},
                "mode": {"type": "string"},
                "entries": {"type": "array", "items": {"type": "object"}},
            },
        },
        "TrainScheduleResponse": {
            "type": "object",
            "properties": {
                "train_number": {"type": "string"},
                "stops": {"type": "array", "items": {"type": "object"}},
            },
        },
        "GeoJSONFeature": {
            "type": "object",
            "required": ["type", "geometry", "properties"],
            "properties": {
                "type": {"type": "string", "const": "Feature"},
                "id": {"type": ["string", "integer"]},
                "geometry": {"type": "object"},
                "properties": {"type": "object"},
            },
        },
        "GeoJSONFeatureCollection": {
            "type": "object",
            "required": ["type", "features"],
            "properties": {
                "type": {"type": "string", "const": "FeatureCollection"},
                "features": {"type": "array", "items": _ref("GeoJSONFeature")},
            },
        },
        "MetricsSummaryResponse": {
            "type": "object",
            "properties": {
                "families": {"type": "array", "items": {"type": "object"}},
            },
        },
        "AnalyticsPayload": {
            "type": "object",
            "additionalProperties": True,
        },
    }


def _build_live_and_safety_paths() -> Dict[str, Any]:
    """Build OpenAPI path items for live telemetry, SSE, and safety endpoints."""
    return {
        "/api/trains": _get_op(
            "listActiveTrains",
            "Live Telemetry",
            "List active train GPS positions and operational telemetry.",
            {"200": _json_resp("Active trains", {"type": "array", "items": _ref("TrainSummary")})},
        ),
        "/api/stream": _get_op(
            "streamTelemetrySSE",
            "Live Telemetry",
            "Subscribe to real-time Server-Sent Events (SSE) train telemetry stream.",
            {
                "200": {
                    "description": "SSE event stream (init, position, ping frames).",
                    "content": {SSE_MIME: {"schema": {"type": "string"}}},
                },
                "503": _error_resp("Maximum SSE subscriber capacity reached."),
            },
        ),
        "/api/history/train/{train_id}": _get_op(
            "getActiveTrainHistory",
            "Live Telemetry",
            "Return recent in-memory breadcrumb trajectory as a GeoJSON LineString.",
            {
                "200": {
                    "description": "GeoJSON LineString feature.",
                    "content": {"application/geo+json": {"schema": _ref("GeoJSONFeature")}},
                },
                "404": _error_resp("Train not found in active telemetry state."),
            },
            parameters=[_param("train_id", "path", "string", "Active train identifier.", required=True)],
        ),
        "/api/conflicts": _get_op(
            "listTrackConflicts",
            "Safety & Alerts",
            "List active corridor headway and opposing-train conflict alerts.",
            {"200": _json_resp("Active conflicts", {"type": "array", "items": _ref("ConflictAlert")})},
        ),
        "/api/sensor-health": _get_op(
            "getSensorHealth",
            "Safety & Alerts",
            "Inspect fleet GPS freshness, sensor freezes, and telemetry drops.",
            {
                "200": _json_resp("Sensor health report", _ref("SensorHealthReport")),
                "304": {"description": "Not Modified (ETag match)."},
                "400": _error_resp("Invalid state filter parameter."),
            },
            parameters=[
                _param("state", "query", "string", "Optional sensor health state filter."),
                _param("corridor", "query", "string", "Optional corridor substring filter."),
            ],
        ),
        "/api/slow-orders": _get_op(
            "getSlowOrders",
            "Safety & Alerts",
            "Inspect active Temporary Speed Restrictions (TSRs) and overspeeding trains.",
            {
                "200": _json_resp("Slow orders report", _ref("SlowOrdersReport")),
                "304": {"description": "Not Modified (ETag match)."},
            },
            parameters=[_param("corridor", "query", "string", "Optional corridor filter.")],
        ),
        "/api/alerts": _get_op(
            "getAlertHistory",
            "Safety & Alerts",
            "Query unified four-tier alert history log (OK/CAREFUL/WARNING/CRITICAL).",
            {
                "200": _json_resp("Tiered alert history", _ref("AlertsResponse")),
                "304": {"description": "Not Modified (ETag match)."},
                "400": _error_resp("Invalid severity, category, active_only, or limit parameter."),
            },
            parameters=[
                _param(
                    "severity",
                    "query",
                    "string",
                    "Minimum severity tier.",
                    enum=["OK", "CAREFUL", "WARNING", "CRITICAL"],
                ),
                _param("category", "query", "string", "Operational alert category filter."),
                _param("active_only", "query", "boolean", "When true, return only active alerts."),
                _param("limit", "query", "integer", "Maximum alerts to return (1-200)."),
            ],
        ),
    }


def _build_gis_and_schedule_paths() -> Dict[str, Any]:
    """Build OpenAPI path items for static GIS layers, station boards, and schedules."""
    geojson_ok = {
        "200": {
            "description": "GeoJSON FeatureCollection.",
            "content": {"application/geo+json": {"schema": _ref("GeoJSONFeatureCollection")}},
        }
    }
    return {
        "/api/tracks": _get_op("getTrackNetwork", "GIS & Network", "Static Greek railway track polylines.", geojson_ok),
        "/api/stations": _get_op("getStations", "GIS & Network", "Static railway station nodes.", geojson_ok),
        "/api/infrastructure": _get_op(
            "getInfrastructure",
            "GIS & Network",
            "Static civil and operational infrastructure assets (tunnels, bridges, signals).",
            geojson_ok,
        ),
        "/api/speed-limits": _get_op(
            "getSpeedLimits",
            "GIS & Network",
            "Static corridor speed limits and segment rules.",
            {"200": _json_resp("Corridor speed rules", {"type": "object"})},
        ),
        "/api/stations/{station_id}/board": _get_op(
            "getStationBoard",
            "Schedules & Boards",
            "Live station departures or arrivals board.",
            {
                "200": _json_resp("Station board", _ref("StationBoardResponse")),
                "304": {"description": "Not Modified (ETag match)."},
                "400": _error_resp("Invalid query parameters."),
                "404": _error_resp("Station not found."),
            },
            parameters=[
                _param("station_id", "path", "string", "Station ID, code, or name.", required=True),
                _param("mode", "query", "string", "Board direction.", enum=["departures", "arrivals"]),
                _param("limit", "query", "integer", "Maximum rows to return."),
                _param("type", "query", "string", "Service type filter."),
            ],
        ),
        "/api/schedules/train/{train_number}": _get_op(
            "getTrainSchedule",
            "Schedules & Boards",
            "Fetch intermediate calling stops and timetable for a commercial train.",
            {
                "200": _json_resp("Train timetable", _ref("TrainScheduleResponse")),
                "304": {"description": "Not Modified (ETag match)."},
                "404": _error_resp("Timetable not found."),
                "503": _error_resp("Schedule fetcher unavailable."),
            },
            parameters=[
                _param("train_number", "path", "string", "Commercial train number.", required=True),
            ],
        ),
    }


def _build_analytics_paths() -> Dict[str, Any]:
    """Build OpenAPI path items for SQLite historical analytics and exports."""
    base_resps = {
        "200": _json_resp("Analytics result", _ref("AnalyticsPayload")),
        "304": {"description": "Not Modified (ETag match)."},
        "400": _error_resp("Invalid query parameters."),
        "503": _error_resp("Historical SQLite repository unavailable."),
    }
    return {
        "/api/analytics/punctuality": _get_op(
            "getPunctualityReport",
            "Historical Analytics",
            "Corridor punctuality and delay compliance analytics.",
            base_resps,
            parameters=[
                _param("corridor", "query", "string", "Optional corridor filter."),
                _param("start_date", "query", "string", "Start date (YYYY-MM-DD)."),
                _param("end_date", "query", "string", "End date (YYYY-MM-DD)."),
                _param("threshold", "query", "integer", "On-time threshold in minutes."),
            ],
        ),
        "/api/analytics/dwell": _get_op(
            "getDwellAnalysis",
            "Historical Analytics",
            "Station stop and dwell duration analysis for a recorded train.",
            base_resps,
            parameters=[
                _param("train", "query", "string", "Train number.", required=True),
                _param("start", "query", "string", "Start ISO-8601 timestamp."),
                _param("end", "query", "string", "End ISO-8601 timestamp."),
                _param("speed_threshold", "query", "number", "Stationary speed threshold (km/h)."),
                _param("min_dwell", "query", "integer", "Minimum dwell duration (seconds)."),
            ],
        ),
        "/api/analytics/bottlenecks": _get_op(
            "getBottlenecks",
            "Historical Analytics",
            "Corridor bottleneck and station dwell delay heatmap metrics.",
            base_resps,
            parameters=[
                _param("corridor", "query", "string", "Optional corridor filter."),
                _param("days", "query", "integer", "Rolling lookback window in days."),
                _param("start_date", "query", "string", "Start date (YYYY-MM-DD)."),
                _param("end_date", "query", "string", "End date (YYYY-MM-DD)."),
                _param("type", "query", "string", "Train service type filter."),
                _param("min_trips", "query", "integer", "Minimum evaluated trips per node."),
                _param("limit", "query", "integer", "Maximum bottleneck nodes to return."),
            ],
        ),
        "/api/analytics/segments": _get_op(
            "getSegmentTransits",
            "Historical Analytics",
            "Empirical inter-station segment transit durations and percentiles.",
            base_resps,
            parameters=[
                _param("corridor", "query", "string", "Optional corridor filter."),
                _param("from", "query", "string", "Origin station filter."),
                _param("to", "query", "string", "Destination station filter."),
                _param("days", "query", "integer", "Rolling lookback window in days."),
                _param("start_date", "query", "string", "Start date (YYYY-MM-DD)."),
                _param("end_date", "query", "string", "End date (YYYY-MM-DD)."),
                _param("type", "query", "string", "Train service type filter."),
                _param("min_trips", "query", "integer", "Minimum trips per segment."),
                _param("limit", "query", "integer", "Maximum segments to return."),
            ],
        ),
        "/api/history/trips": _get_op(
            "listRecordedTrips",
            "Historical Analytics",
            "List recorded historical train trips from SQLite.",
            base_resps,
            parameters=[
                _param("date", "query", "string", "Filter date (YYYY-MM-DD)."),
                _param("corridor", "query", "string", "Optional corridor filter."),
                _param("limit", "query", "integer", "Maximum trips to return."),
            ],
        ),
        "/api/history/sessions": _get_op(
            "listRecordingSessions",
            "Historical Analytics",
            "List telemetry recording session audit entries.",
            base_resps,
            parameters=[_param("limit", "query", "integer", "Maximum sessions to return.")],
        ),
        "/api/history/stats": _get_op(
            "getDatabaseStats",
            "Historical Analytics",
            "Return SQLite telemetry database storage statistics and span.",
            base_resps,
        ),
        "/api/export": _get_op(
            "exportTrainTrajectory",
            "Historical Analytics",
            "Export recorded train trajectory as downloadable GeoJSON or CSV.",
            {
                "200": {
                    "description": "Downloadable trajectory export.",
                    "content": {
                        "application/geo+json": {"schema": _ref("GeoJSONFeatureCollection")},
                        CSV_MIME: {"schema": {"type": "string"}},
                    },
                },
                "304": {"description": "Not Modified (ETag match)."},
                "400": _error_resp("Missing or invalid export parameters."),
                "503": _error_resp("Historical SQLite repository unavailable."),
            },
            parameters=[
                _param("train", "query", "string", "Train number to export.", required=True),
                _param("format", "query", "string", "Export format.", enum=["geojson", "csv"]),
                _param("feature_type", "query", "string", "GeoJSON geometry type.", enum=["LineString", "Point"]),
                _param("start", "query", "string", "Start ISO-8601 timestamp."),
                _param("end", "query", "string", "End ISO-8601 timestamp."),
            ],
        ),
    }


def _build_system_and_gtfs_paths() -> Dict[str, Any]:
    """Build OpenAPI path items for health, metrics, OpenAPI itself, and GTFS-RT v2.0."""
    metrics_resp = {
        "200": {
            "description": "Prometheus 0.0.4 or OpenMetrics 1.0.0 exposition.",
            "content": {
                PROM_MIME: {"schema": {"type": "string"}},
                OPENMETRICS_MIME: {"schema": {"type": "string"}},
            },
        },
        "503": _error_resp("MetricRegistry not initialized."),
    }
    paths: Dict[str, Any] = {
        "/openapi.json": _get_op(
            "getOpenAPISchema",
            "System & Metrics",
            "Retrieve this self-documenting OpenAPI 3.1.0 JSON schema.",
            {
                "200": _json_resp("OpenAPI 3.1.0 document", {"type": "object"}),
                "304": {"description": "Not Modified (ETag match)."},
            },
        ),
        "/api/health": _get_op(
            "getServerHealth",
            "System & Metrics",
            "Return daemon health, SSE subscriber count, connection caps, and DB status.",
            {"200": _json_resp("Server health metrics", _ref("HealthResponse"))},
        ),
        "/metrics": _get_op(
            "getPrometheusMetrics",
            "System & Metrics",
            "Prometheus / OpenMetrics operational telemetry exposition.",
            metrics_resp,
        ),
        "/api/metrics": _get_op(
            "getPrometheusMetricsAlias",
            "System & Metrics",
            "Alias for /metrics Prometheus / OpenMetrics exposition.",
            metrics_resp,
        ),
        "/api/metrics/summary": _get_op(
            "getMetricsSummary",
            "System & Metrics",
            "JSON projection of active MetricRegistry metric families.",
            {
                "200": _json_resp("Metrics summary", _ref("MetricsSummaryResponse")),
                "304": {"description": "Not Modified (ETag match)."},
                "503": _error_resp("MetricRegistry not initialized."),
            },
        ),
    }

    gtfs_feeds = (
        ("feed", "Combined", "Combined GTFS-RT v2.0 feed (vehicles, trip updates, alerts)."),
        ("vehicle-positions", "VehiclePositions", "GTFS-RT v2.0 VehiclePositions feed."),
        ("trip-updates", "TripUpdates", "GTFS-RT v2.0 TripUpdates feed."),
        ("alerts", "ServiceAlerts", "GTFS-RT v2.0 Service Alerts feed."),
    )
    for slug, op_suffix, desc in gtfs_feeds:
        paths[f"/gtfs-rt/{slug}.pb"] = _get_op(
            f"getGtfsRt{op_suffix}Protobuf",
            "GTFS-Realtime",
            desc,
            {
                "200": {
                    "description": "GTFS-RT v2.0 Protocol Buffer or ProtoJSON feed.",
                    "content": {
                        PROTOBUF_MIME: {"schema": {"type": "string", "format": "binary"}},
                        "application/json": {"schema": {"type": "object"}},
                    },
                },
                "304": {"description": "Not Modified (ETag match)."},
                "503": _error_resp("GTFS-RT exporter not initialized."),
            },
            parameters=[_param("format", "query", "string", "Optional format override.", enum=["pb", "json"])],
        )
        paths[f"/gtfs-rt/{slug}.json"] = _get_op(
            f"getGtfsRt{op_suffix}Json",
            "GTFS-Realtime",
            f"{desc} (ProtoJSON representation).",
            {
                "200": _json_resp("GTFS-RT v2.0 ProtoJSON feed", {"type": "object"}),
                "304": {"description": "Not Modified (ETag match)."},
                "503": _error_resp("GTFS-RT exporter not initialized."),
            },
        )
    return paths


def build_openapi_spec(version: str = __version__) -> Dict[str, Any]:
    """Construct the complete OpenAPI 3.1.0 specification dictionary for railmon serve."""
    paths: Dict[str, Any] = {}
    paths.update(_build_live_and_safety_paths())
    paths.update(_build_gis_and_schedule_paths())
    paths.update(_build_analytics_paths())
    paths.update(_build_system_and_gtfs_paths())

    return {
        "openapi": OPENAPI_VERSION,
        "info": {
            "title": "railmon HTTP & Telemetry API",
            "version": version,
            "description": (
                "Read-only embedded HTTP, SSE, GIS, Prometheus/OpenMetrics, SQLite "
                "analytics, and GTFS-Realtime v2.0 API for Hellenic Railways telemetry. "
                "All GET routes support HEAD parity."
            ),
        },
        "tags": [
            {"name": "Live Telemetry", "description": "Active fleet positions, SSE stream, and trails."},
            {"name": "Safety & Alerts", "description": "Conflicts, sensor health, slow orders, and G5 alert log."},
            {"name": "GIS & Network", "description": "Static GeoJSON tracks, stations, infrastructure, and limits."},
            {"name": "Schedules & Boards", "description": "Station departure/arrival boards and train timetables."},
            {"name": "Historical Analytics", "description": "SQLite WAL punctuality, dwell, bottlenecks, and exports."},
            {"name": "System & Metrics", "description": "Health, OpenAPI schema, and Prometheus/OpenMetrics."},
            {"name": "GTFS-Realtime", "description": "GTFS-RT v2.0 Protocol Buffer and ProtoJSON feeds."},
        ],
        "paths": paths,
        "components": {
            "schemas": _build_schemas(),
        },
    }


@lru_cache(maxsize=1)
def _cached_openapi_bytes(version: str) -> bytes:
    """Serialize and cache the OpenAPI 3.1.0 document bytes for a given version."""
    spec = build_openapi_spec(version=version)
    return json.dumps(spec, ensure_ascii=False, allow_nan=False).encode("utf-8")


def build_openapi_resp() -> ApiResponse:
    """Build GET/HEAD /openapi.json ApiResponse with cached UTF-8 JSON payload."""
    return ApiResponse(
        status=200,
        body=_cached_openapi_bytes(__version__),
        content_type=JSON_MIME,
    )
