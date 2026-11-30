"""Modular read-only live operational API router for railmon web service (Layer 3)."""

from collections import OrderedDict
from dataclasses import dataclass
import json
import logging
import math
import re
import threading
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from railmon.domain.enums import AlertCategory, AlertSeverity, severity_rank
from railmon.http.web.boards import (
    DEFAULT_WEB_BOARD_RADIUS_KM,
    WebStationBoardEntry,
    compute_web_station_board,
    resolve_web_station,
)
from railmon.safety.sensor_health import SensorHealthState
from railmon.safety.speed import (
    OverspeedSeverity,
    SlowOrder,
    load_slow_orders,
    load_speed_limits,
)
from railmon.store.telemetry_store import TelemetryStore
from railmon.topology.geometry import StationNode

__all__ = [
    "ApiResponse",
    "ScheduleFetcher",
    "WebScheduleCache",
    "build_alerts_resp",
    "build_metrics_summary_resp",
    "build_sensor_health_resp",
    "build_slow_orders_resp",
    "build_station_board_resp",
    "build_train_schedule_resp",
    "json_api_response",
]

logger = logging.getLogger("railmon.server.live_api")

ScheduleFetcher = Callable[[Optional[str], str], Optional[Dict[str, Any]]]
_RE_SAFE_TRAIN_NUM = re.compile(r"^[A-Za-z0-9 _\-/]{1,32}$")
_CAB_PREFIXES: Tuple[str, ...] = ("IC", "159", "223", "131")
_CAB_TYPES: Tuple[str, ...] = ("Intercity", "Proastiakos", "Suburban")


@dataclass(frozen=True)
class ApiResponse:
    """Immutable HTTP response envelope returned by modular web API routers."""

    status: int
    body: bytes
    content_type: str = "application/json; charset=utf-8"
    extra_headers: Tuple[Tuple[str, str], ...] = ()


def json_api_response(
    status: int,
    payload: Mapping[str, Any],
    extra_headers: Tuple[Tuple[str, str], ...] = (),
) -> ApiResponse:
    """Serialize a mapping to strict RFC 8259 JSON (allow_nan=False)."""
    encoded = json.dumps(payload, allow_nan=False, ensure_ascii=False).encode("utf-8")
    return ApiResponse(status=status, body=encoded, extra_headers=extra_headers)


class WebScheduleCache:
    """Thread-safe bounded monotonic TTL cache wrapping an injected ScheduleFetcher."""

    def __init__(
        self,
        fetcher: ScheduleFetcher,
        ttl_sec: float = 60.0,
        max_entries: int = 128,
    ) -> None:
        self._fetcher = fetcher
        self._ttl_sec = max(1.0, float(ttl_sec))
        self._max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._entries: "OrderedDict[str, Tuple[float, Optional[Dict[str, Any]]]]" = OrderedDict()

    def get(
        self,
        schedule_id: Optional[str],
        train_number: str,
    ) -> Optional[Dict[str, Any]]:
        """Return cached schedule payload or fetch via injected callback."""
        cache_key = f"{schedule_id or ''}:{train_number.strip().upper()}"
        now = time.monotonic()
        with self._lock:
            cached = self._entries.get(cache_key)
            if cached is not None and (now - cached[0]) < self._ttl_sec:
                self._entries.move_to_end(cache_key)
                return cached[1]

        fetched = self._fetcher(schedule_id, train_number)
        with self._lock:
            self._entries[cache_key] = (time.monotonic(), fetched)
            self._entries.move_to_end(cache_key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return fetched


def _safe_num(val: Optional[float], default: float = 0.0) -> float:
    """Return finite float or default."""
    if val is None or not math.isfinite(val):
        return default
    return float(val)


def build_sensor_health_resp(
    store: TelemetryStore,
    query: Mapping[str, List[str]],
) -> ApiResponse:
    """Build GET /api/sensor-health JSON response with optional ?state= filter."""
    state_filter_raw = (query.get("state", [""])[0] or "").strip().upper()
    valid_states = {s.name for s in SensorHealthState}
    if state_filter_raw and state_filter_raw not in valid_states:
        return json_api_response(
            400,
            {
                "error": 400,
                "message": f"Invalid state '{state_filter_raw}'. Valid: {sorted(valid_states)}",
            },
        )

    snapshot = store.get_snapshot()
    counts: Dict[str, int] = {s.name: 0 for s in SensorHealthState}
    assessments: List[Dict[str, Any]] = []

    for record in snapshot.trains.values():
        sh = record.sensor_health
        state_name = sh.state.name if sh is not None else SensorHealthState.HEALTHY.name
        counts[state_name] = counts.get(state_name, 0) + 1
        if state_filter_raw and state_name != state_filter_raw:
            continue
        pos = record.position
        assessments.append(
            {
                "train_id": str(pos.id),
                "train_number": str(pos.train_number or pos.id),
                "state": state_name,
                "is_alert": bool(sh.is_alert) if sh is not None else False,
                "short_code": sh.short_code if sh is not None else "OK",
                "elapsed_sec": round(_safe_num(sh.elapsed_sec if sh else 0.0), 1),
                "static_duration_sec": round(_safe_num(sh.static_duration_sec if sh else 0.0), 1),
                "displacement_m": round(_safe_num(sh.displacement_m if sh else 0.0), 1),
                "current_speed_kmh": round(_safe_num(pos.speed), 1),
                "nearest_station": sh.nearest_station if sh is not None else None,
                "description": sh.description if sh is not None else "Nominal telemetry",
            }
        )

    assessments.sort(key=lambda a: (not a["is_alert"], a["train_number"]))
    return json_api_response(
        200,
        {
            "generated_at": time.time(),
            "counts": counts,
            "total": len(assessments),
            "assessments": assessments,
        },
    )


def _serialize_slow_order(order: SlowOrder) -> Dict[str, Any]:
    """Serialize a SlowOrder dataclass to a JSON-safe dictionary."""
    return {
        "id": order.id,
        "corridor_id": order.corridor_id,
        "name": order.name,
        "max_speed_kmh": round(_safe_num(order.max_speed_kmh), 1),
        "start_chainage_km": order.start_chainage_km,
        "end_chainage_km": order.end_chainage_km,
        "reason": order.reason,
        "active": bool(order.active),
        "start_time_iso": order.start_time_iso,
        "end_time_iso": order.end_time_iso,
    }


def build_slow_orders_resp(
    store: TelemetryStore,
    query: Mapping[str, List[str]],
) -> ApiResponse:
    """Build GET /api/slow-orders JSON response with TSRs, limits, and overspeeding trains."""
    active_only_raw = (query.get("active_only", ["1"])[0] or "1").strip().lower()
    active_only = active_only_raw not in ("0", "false", "no")
    corridor_filter = (query.get("corridor", [""])[0] or "").strip().lower()

    slow_orders = load_slow_orders()
    if active_only:
        slow_orders = [o for o in slow_orders if o.active]
    if corridor_filter:
        slow_orders = [o for o in slow_orders if o.corridor_id.lower() == corridor_filter]

    limits_data = load_speed_limits()
    snapshot = store.get_snapshot()
    overspeed_trains: List[Dict[str, Any]] = []
    for record in snapshot.trains.values():
        sr = record.speed_result
        if sr is None or sr.severity == OverspeedSeverity.NORMAL:
            continue
        pos = record.position
        overspeed_trains.append(
            {
                "train_id": str(pos.id),
                "train_number": str(pos.train_number or pos.id),
                "current_speed_kmh": round(_safe_num(sr.current_speed), 1),
                "governing_limit_kmh": round(_safe_num(sr.governing_limit), 1),
                "margin_kmh": round(_safe_num(sr.margin_kmh), 1),
                "severity": sr.severity.name,
                "governing_name": sr.governing_name,
                "is_tsr": bool(sr.is_tsr),
                "status_label": sr.status_label,
            }
        )

    return json_api_response(
        200,
        {
            "generated_at": time.time(),
            "active_only": active_only,
            "slow_orders": [_serialize_slow_order(o) for o in slow_orders],
            "slow_order_count": len(slow_orders),
            "corridor_rules_count": len(limits_data),
            "overspeed_trains": overspeed_trains,
            "overspeed_count": len(overspeed_trains),
        },
    )


def build_station_board_resp(
    store: TelemetryStore,
    station_id: str,
    query: Mapping[str, List[str]],
    stations: Mapping[str, StationNode],
) -> ApiResponse:
    """Build GET /api/stations/<station_id>/board JSON response."""
    raw_radius = (query.get("radius_km", [str(DEFAULT_WEB_BOARD_RADIUS_KM)])[0] or "").strip()
    try:
        radius_km = float(raw_radius) if raw_radius else DEFAULT_WEB_BOARD_RADIUS_KM
    except ValueError:
        return json_api_response(400, {"error": 400, "message": f"Invalid radius_km '{raw_radius}'"})
    if not math.isfinite(radius_km) or radius_km < 1.0 or radius_km > 500.0:
        return json_api_response(
            400,
            {"error": 400, "message": "radius_km must be a finite number between 1 and 500"},
        )

    station = resolve_web_station(station_id, stations)
    if station is None:
        return json_api_response(404, {"error": 404, "message": f"Station '{station_id}' not found"})

    snapshot = store.get_snapshot()
    entries: List[WebStationBoardEntry] = compute_web_station_board(
        station, snapshot, stations, radius_km=radius_km
    )
    return json_api_response(
        200,
        {
            "generated_at": time.time(),
            "radius_km": radius_km,
            "station": {
                "id": station.id,
                "name_en": station.name_en,
                "name_el": station.name_el,
                "corridor": station.corridor,
                "lat": round(station.point.lat, 6),
                "lng": round(station.point.lng, 6),
                "is_hub": bool(station.is_hub),
            },
            "count": len(entries),
            "entries": [e.to_dict() for e in entries],
        },
    )


def build_train_schedule_resp(
    store: TelemetryStore,
    schedule_cache: Optional[WebScheduleCache],
    train_number: str,
) -> ApiResponse:
    """Build GET /api/schedules/train/<train_number> JSON response via DI cache."""
    cleaned = str(train_number or "").strip()
    if not _RE_SAFE_TRAIN_NUM.match(cleaned):
        return json_api_response(400, {"error": 400, "message": "Invalid train_number parameter"})
    if schedule_cache is None:
        return json_api_response(
            503,
            {
                "error": 503,
                "available": False,
                "message": "Schedule fetcher is not configured on this server instance.",
            },
        )

    snapshot = store.get_snapshot()
    schedule_id: Optional[str] = None
    train_type = ""
    norm_target = cleaned.replace(" ", "").upper()
    for record in snapshot.trains.values():
        pos = record.position
        pos_num = str(pos.train_number or pos.id).replace(" ", "").upper()
        if pos_num == norm_target or str(pos.id).upper() == norm_target:
            schedule_id = getattr(pos, "schedule_id", None)
            train_type = str(pos.train_type or "")
            break

    try:
        sched = schedule_cache.get(schedule_id, cleaned)
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        logger.warning("Schedule lookup failed for '%s': %s", cleaned, exc)
        return json_api_response(
            503,
            {"error": 503, "available": False, "message": "Upstream timetable service unavailable"},
        )

    if sched is None:
        return json_api_response(
            404,
            {"error": 404, "message": f"No timetable found for train '{cleaned}'"},
        )

    has_cam = any(k in norm_target for k in _CAB_PREFIXES) or (train_type in _CAB_TYPES)
    return json_api_response(
        200,
        {
            "train_number": cleaned,
            "cab_stream_available": has_cam,
            "schedule": sched,
        },
    )


def build_metrics_summary_resp(metric_registry: Any) -> ApiResponse:
    """Build GET /api/metrics/summary JSON projection from MetricRegistry."""
    families = metric_registry.collect_all() if metric_registry is not None else []
    summary: Dict[str, Any] = {}
    for family in families:
        if len(family.samples) == 1 and not family.samples[0].labels:
            val = family.samples[0].value
            summary[family.name] = _safe_num(val)
        else:
            summary[family.name] = [
                {"labels": dict(s.labels), "value": _safe_num(s.value)}
                for s in family.samples
            ]
    return json_api_response(
        200,
        {
            "generated_at": time.time(),
            "family_count": len(families),
            "metrics": summary,
        },
    )


def _parse_alert_query_params(
    query: Mapping[str, List[str]],
) -> Tuple[Optional[AlertSeverity], Optional[AlertCategory], bool, int, Optional[ApiResponse]]:
    """Validate and parse GET /api/alerts query parameters."""
    sev_raw = (query.get("severity", [""])[0] or "").strip().upper()
    min_severity: Optional[AlertSeverity] = None
    if sev_raw:
        try:
            min_severity = AlertSeverity[sev_raw]
        except KeyError:
            valid = [s.value for s in AlertSeverity]
            return (
                None,
                None,
                False,
                100,
                json_api_response(
                    400,
                    {
                        "error": f"Invalid severity '{sev_raw}'. Valid: {valid}",
                        "code": "INVALID_SEVERITY",
                    },
                ),
            )

    cat_raw = (query.get("category", [""])[0] or "").strip().lower()
    category: Optional[AlertCategory] = None
    if cat_raw:
        matched = [c for c in AlertCategory if c.value == cat_raw]
        if not matched:
            valid_cats = [c.value for c in AlertCategory]
            return (
                None,
                None,
                False,
                100,
                json_api_response(
                    400,
                    {
                        "error": f"Invalid category '{cat_raw}'. Valid: {valid_cats}",
                        "code": "INVALID_CATEGORY",
                    },
                ),
            )
        category = matched[0]

    active_raw = (query.get("active_only", ["0"])[0] or "0").strip().lower()
    active_only = active_raw in ("1", "true", "yes")

    limit_raw = (query.get("limit", ["100"])[0] or "100").strip()
    try:
        limit = int(limit_raw)
    except ValueError:
        return (
            None,
            None,
            False,
            100,
            json_api_response(
                400,
                {
                    "error": f"Invalid limit '{limit_raw}'. Must be integer in [1, 500].",
                    "code": "INVALID_LIMIT",
                },
            ),
        )
    if limit < 1 or limit > 500:
        return (
            None,
            None,
            False,
            100,
            json_api_response(
                400,
                {
                    "error": f"Limit {limit} out of range [1, 500].",
                    "code": "INVALID_LIMIT",
                },
            ),
        )
    return min_severity, category, active_only, limit, None


def build_alerts_resp(
    store: TelemetryStore,
    query: Mapping[str, List[str]],
) -> ApiResponse:
    """Build GET/HEAD /api/alerts JSON response from TelemetryStore alert history (G5)."""
    min_severity, category, active_only, limit, err_resp = _parse_alert_query_params(query)
    if err_resp is not None:
        return err_resp

    snapshot = store.get_snapshot()
    min_rank = severity_rank(min_severity) if min_severity is not None else 0
    filtered: List[Dict[str, Any]] = []
    for entry in snapshot.alert_history:
        if active_only and not entry.is_active:
            continue
        if severity_rank(entry.severity) < min_rank:
            continue
        if category is not None and entry.category is not category:
            continue
        filtered.append(entry.to_dict())
        if len(filtered) >= limit:
            break

    active_counts = {
        sev.value: int(snapshot.active_alert_counts.get(sev.value, 0)) for sev in AlertSeverity
    }
    total_counts = {
        sev.value: int(snapshot.total_alert_counts.get(sev.value, 0)) for sev in AlertSeverity
    }
    return json_api_response(
        200,
        {
            "generated_at": round(_safe_num(snapshot.last_stream_update), 3),
            "active_counts": active_counts,
            "total_counts": total_counts,
            "total": len(filtered),
            "alerts": filtered,
        },
    )
