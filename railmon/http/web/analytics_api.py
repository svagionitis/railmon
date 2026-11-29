"""Modular read-only SQLite historical analytics & export router (Layer 3)."""

from dataclasses import asdict, is_dataclass
from datetime import datetime
from enum import Enum
import io
import logging
import math
import sqlite3
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from railmon.http.web.live_api import ApiResponse, json_api_response
from railmon.storage.exporters import sanitize_train_identifier
from railmon.storage.repository import HistoricalRepository

__all__ = [
    "dispatch_analytics_route",
]

logger = logging.getLogger("railmon.server.analytics_api")

_MAX_LIMIT: int = 1000
_VALID_CSV_QUERY_TYPES = frozenset({"telemetry", "punctuality", "dwell", "trips"})


def _to_json_safe(obj: Any) -> Any:
    """Iteratively convert dataclasses, Enums, datetimes, and non-finite floats (PY-MISRA-10)."""
    root_holder: List[Any] = [None]
    stack: List[Tuple[Any, Any, Any]] = [(root_holder, 0, obj)]
    while stack:
        parent, key, cur = stack.pop()
        if is_dataclass(cur) and not isinstance(cur, type):
            cur = asdict(cur)
        if cur is None or isinstance(cur, (bool, int, str)):
            parent[key] = cur
        elif isinstance(cur, float):
            parent[key] = cur if math.isfinite(cur) else None
        elif isinstance(cur, Enum):
            parent[key] = cur.value
        elif isinstance(cur, datetime):
            parent[key] = cur.isoformat()
        elif isinstance(cur, dict):
            out_dict: Dict[str, Any] = {}
            parent[key] = out_dict
            for k, v in cur.items():
                stack.append((out_dict, str(k), v))
        elif isinstance(cur, (list, tuple)):
            out_list: List[Any] = [None] * len(cur)
            parent[key] = out_list
            for idx, v in enumerate(cur):
                stack.append((out_list, idx, v))
        else:
            parent[key] = str(cur)
    return root_holder[0]


def _param_str(query: Mapping[str, List[str]], name: str) -> Optional[str]:
    """Return stripped non-empty query string parameter or None."""
    vals = query.get(name)
    if not vals:
        return None
    cleaned = str(vals[0] or "").strip()
    return cleaned if cleaned else None


def _param_int(
    query: Mapping[str, List[str]],
    name: str,
    default: int,
    minimum: int = 1,
    maximum: int = _MAX_LIMIT,
) -> int:
    """Parse bounded integer query parameter, raising ValueError on invalid input."""
    raw = _param_str(query, name)
    if raw is None:
        return default
    val = int(raw)
    if val < minimum or val > maximum:
        raise ValueError(f"Parameter '{name}' must be between {minimum} and {maximum}")
    return val


def _param_float(
    query: Mapping[str, List[str]],
    name: str,
    default: float,
    minimum: float = 0.0,
    maximum: float = 10000.0,
) -> float:
    """Parse bounded finite float query parameter, raising ValueError on invalid input."""
    raw = _param_str(query, name)
    if raw is None:
        return default
    val = float(raw)
    if not math.isfinite(val) or val < minimum or val > maximum:
        raise ValueError(f"Parameter '{name}' must be a finite number in [{minimum}, {maximum}]")
    return val


def _no_db_response() -> ApiResponse:
    """Return canonical 503 response when no SQLite database is attached."""
    return json_api_response(
        503,
        {
            "error": 503,
            "db_available": False,
            "message": (
                "Historical SQLite database is not attached. "
                "Start railmon serve with --db, --record, or --replay."
            ),
        },
    )


def _handle_punctuality(repo: HistoricalRepository, query: Mapping[str, List[str]]) -> ApiResponse:
    """Build GET /api/analytics/punctuality response."""
    threshold = _param_int(query, "threshold", default=5, minimum=0, maximum=120)
    rows = repo.get_corridor_punctuality(
        corridor=_param_str(query, "corridor"),
        start_date=_param_str(query, "start_date"),
        end_date=_param_str(query, "end_date"),
        on_time_threshold_min=threshold,
    )
    items = [_to_json_safe(r) for r in rows]
    return json_api_response(
        200,
        {"generated_at": time.time(), "threshold_min": threshold, "count": len(items), "items": items},
    )


def _handle_dwell(repo: HistoricalRepository, query: Mapping[str, List[str]]) -> ApiResponse:
    """Build GET /api/analytics/dwell response."""
    train_num = _param_str(query, "train_number")
    if not train_num:
        return json_api_response(
            400, {"error": 400, "message": "Missing required query parameter 'train_number'"}
        )
    min_dwell = _param_int(query, "min_dwell", default=20, minimum=1, maximum=86400)
    speed_thresh = _param_float(query, "speed_threshold", default=2.0, minimum=0.0, maximum=50.0)
    limit = _param_int(query, "limit", default=200, minimum=1, maximum=_MAX_LIMIT)
    rows = repo.get_station_dwell_times(
        train_number=train_num,
        start_time=_param_str(query, "start"),
        end_time=_param_str(query, "end"),
        speed_threshold_kmh=speed_thresh,
        min_dwell_sec=min_dwell,
    )
    items = [_to_json_safe(r) for r in rows[:limit]]
    return json_api_response(
        200, {"generated_at": time.time(), "train_number": train_num, "count": len(items), "items": items}
    )


def _handle_bottlenecks(repo: HistoricalRepository, query: Mapping[str, List[str]]) -> ApiResponse:
    """Build GET /api/analytics/bottlenecks response."""
    min_trips = _param_int(query, "min_trips", default=1, minimum=1, maximum=1000)
    limit = _param_int(query, "limit", default=20, minimum=1, maximum=_MAX_LIMIT)
    report = repo.get_corridor_bottlenecks(
        corridor=_param_str(query, "corridor"),
        start_date=_param_str(query, "start_date"),
        end_date=_param_str(query, "end_date"),
        train_type=_param_str(query, "train_type"),
        min_trips=min_trips,
        limit=limit,
    )
    return json_api_response(200, {"generated_at": time.time(), "report": _to_json_safe(report)})


def _handle_segments(repo: HistoricalRepository, query: Mapping[str, List[str]]) -> ApiResponse:
    """Build GET /api/analytics/segments response."""
    min_trips = _param_int(query, "min_trips", default=1, minimum=1, maximum=1000)
    limit = _param_int(query, "limit", default=50, minimum=1, maximum=_MAX_LIMIT)
    report = repo.get_segment_transit_times(
        corridor=_param_str(query, "corridor"),
        from_station=_param_str(query, "from_station"),
        to_station=_param_str(query, "to_station"),
        train_type=_param_str(query, "train_type"),
        start_date=_param_str(query, "start_date"),
        end_date=_param_str(query, "end_date"),
        min_trips=min_trips,
        limit=limit,
    )
    return json_api_response(200, {"generated_at": time.time(), "report": _to_json_safe(report)})


def _handle_trips(repo: HistoricalRepository, query: Mapping[str, List[str]]) -> ApiResponse:
    """Build GET /api/history/trips response."""
    limit = _param_int(query, "limit", default=100, minimum=1, maximum=_MAX_LIMIT)
    rows = repo.get_active_trips(
        service_date=_param_str(query, "date"),
        corridor=_param_str(query, "corridor"),
        limit=limit,
    )
    items = [_to_json_safe(r) for r in rows]
    return json_api_response(200, {"generated_at": time.time(), "count": len(items), "items": items})


def _handle_sessions(repo: HistoricalRepository, query: Mapping[str, List[str]]) -> ApiResponse:
    """Build GET /api/history/sessions response."""
    limit = _param_int(query, "limit", default=50, minimum=1, maximum=_MAX_LIMIT)
    rows = repo.get_recording_sessions(limit=limit)
    items = [_to_json_safe(r) for r in rows]
    return json_api_response(200, {"generated_at": time.time(), "count": len(items), "items": items})


def _handle_db_stats(repo: HistoricalRepository) -> ApiResponse:
    """Build GET /api/history/stats response."""
    stats = repo.get_database_stats()
    return json_api_response(200, {"generated_at": time.time(), "stats": _to_json_safe(stats)})


def _handle_export(repo: HistoricalRepository, query: Mapping[str, List[str]]) -> ApiResponse:
    """Build GET /api/export downloadable GeoJSON or CSV response."""
    fmt = (_param_str(query, "format") or "geojson").lower()
    train_num = _param_str(query, "train_number") or ""
    safe_label = sanitize_train_identifier(train_num) if train_num else "fleet"

    if fmt == "geojson":
        if not train_num:
            return json_api_response(
                400, {"error": 400, "message": "GeoJSON export requires 'train_number' parameter"}
            )
        feature_type = _param_str(query, "feature_type") or "LineString"
        geojson_obj = repo.export_trip_geojson(
            train_number=train_num,
            start_time=_param_str(query, "start"),
            end_time=_param_str(query, "end"),
            feature_type=feature_type,
        )
        headers = (("Content-Disposition", f'attachment; filename="railmon_{safe_label}.geojson"'),)
        return json_api_response(200, _to_json_safe(geojson_obj), extra_headers=headers)

    if fmt == "csv":
        query_type = (_param_str(query, "query_type") or "telemetry").lower()
        if query_type not in _VALID_CSV_QUERY_TYPES:
            return json_api_response(
                400,
                {
                    "error": 400,
                    "message": f"Invalid query_type '{query_type}'. Valid: {sorted(_VALID_CSV_QUERY_TYPES)}",
                },
            )
        params: Dict[str, Any] = {
            "train_number": train_num or None,
            "start_time": _param_str(query, "start"),
            "end_time": _param_str(query, "end"),
            "corridor": _param_str(query, "corridor"),
            "service_date": _param_str(query, "date"),
        }
        buf = io.StringIO()
        repo.export_csv(query_type=query_type, target=buf, params=params)
        filename = f"railmon_{query_type}_{safe_label}.csv"
        return ApiResponse(
            status=200,
            body=buf.getvalue().encode("utf-8"),
            content_type="text/csv; charset=utf-8",
            extra_headers=(("Content-Disposition", f'attachment; filename="{filename}"'),),
        )

    return json_api_response(
        400, {"error": 400, "message": f"Unsupported export format '{fmt}'. Use 'geojson' or 'csv'."}
    )


def dispatch_analytics_route(
    repo: Optional[HistoricalRepository],
    raw_path: str,
    query: Mapping[str, List[str]],
) -> Optional[ApiResponse]:
    """Dispatch /api/analytics/*, /api/history/{trips,sessions,stats}, and /api/export."""
    routes = {
        "/api/analytics/punctuality": _handle_punctuality,
        "/api/analytics/dwell": _handle_dwell,
        "/api/analytics/bottlenecks": _handle_bottlenecks,
        "/api/analytics/segments": _handle_segments,
        "/api/history/trips": _handle_trips,
        "/api/history/sessions": _handle_sessions,
        "/api/export": _handle_export,
    }
    if raw_path != "/api/history/stats" and raw_path not in routes:
        return None
    if repo is None:
        return _no_db_response()
    try:
        if raw_path == "/api/history/stats":
            return _handle_db_stats(repo)
        return routes[raw_path](repo, query)
    except ValueError as exc:
        return json_api_response(400, {"error": 400, "message": str(exc)})
    except sqlite3.Error as exc:
        logger.warning("SQLite read error on %s: %s", raw_path, exc)
        return json_api_response(503, {"error": 503, "message": "Historical database query failed"})
