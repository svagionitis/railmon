"""Headless station departure & proximity board engine for railmon web API (Layer 3)."""

from dataclasses import asdict, dataclass
import math
from typing import Any, Dict, List, Mapping, Optional, Tuple

from railmon.store.telemetry_store import GhostTrainRecord, TelemetrySnapshot, TrainRecord
from railmon.topology.geometry import (
    GeoPoint,
    StationNode,
    calculate_bearing,
    haversine_distance_km,
)
from railmon.topology.loader import build_station_index, normalize_station_key

__all__ = [
    "DEFAULT_WEB_BOARD_RADIUS_KM",
    "WebStationBoardEntry",
    "compute_web_station_board",
    "resolve_web_station",
]

DEFAULT_WEB_BOARD_RADIUS_KM: float = 80.0
_COMPASS_16: Tuple[str, ...] = (
    "N",
    "NNE",
    "NE",
    "ENE",
    "E",
    "ESE",
    "SE",
    "SSE",
    "S",
    "SSW",
    "SW",
    "WSW",
    "W",
    "WNW",
    "NW",
    "NNW",
)


@dataclass(frozen=True)
class WebStationBoardEntry:
    """Single approaching or at-station train/ghost row for web station boards."""

    train_id: str
    train_number: str
    train_type: str
    origin: str
    destination: str
    next_station: str
    direction: str
    distance_km: float
    eta_str: str
    delay_min: int
    speed_kmh: float
    is_ghost: bool
    sensor_state: str

    def to_dict(self) -> Dict[str, Any]:
        """Serialize entry to a JSON-safe dictionary."""
        return asdict(self)


def resolve_web_station(
    query: str,
    stations: Mapping[str, StationNode],
) -> Optional[StationNode]:
    """Resolve a station ID or Greek/English name to a canonical StationNode."""
    cleaned = str(query or "").strip()
    if not cleaned:
        return None
    if cleaned in stations:
        return stations[cleaned]
    index = build_station_index(stations.values())
    norm = normalize_station_key(cleaned)
    if norm in index:
        return index[norm]
    for stn in stations.values():
        if stn.id.lower() == cleaned.lower():
            return stn
    return None


def _matches_station(
    endpoints: Tuple[Optional[str], ...],
    station: StationNode,
    stn_norm_el: str,
    stn_norm_en: str,
    index: Mapping[str, StationNode],
) -> bool:
    """Return True if any train route endpoint resolves to or contains station."""
    for ep in endpoints:
        if not ep:
            continue
        norm_ep = normalize_station_key(ep)
        resolved = index.get(norm_ep)
        if resolved is not None and resolved.id == station.id:
            return True
        if norm_ep and (
            (stn_norm_el and stn_norm_el in norm_ep)
            or (stn_norm_en and stn_norm_en in norm_ep)
        ):
            return True
    return False


def _format_eta(d_km: float, speed_kmh: float) -> str:
    """Compute compact kinematic ETA label from distance and speed."""
    if d_km < 0.25 and speed_kmh < 5.0:
        return "AT"
    if speed_kmh < 5.0:
        return "--"
    eta_min = int(round((d_km / speed_kmh) * 60.0))
    if d_km < 0.1 or eta_min <= 0:
        return "<1m"
    if eta_min >= 120:
        hours, mins = divmod(eta_min, 60)
        return f"~{hours}h{mins:02d}" if mins > 0 else f"~{hours}h"
    return f"~{eta_min}m"


def _compute_direction(
    speed_kmh: float,
    heading_deg: Optional[float],
    train_pt: GeoPoint,
    station_pt: GeoPoint,
) -> str:
    """Return 16-point compass heading or 'HLT' when stationary."""
    if speed_kmh < 1.0:
        return "HLT"
    deg = heading_deg
    if deg is None or not math.isfinite(deg):
        deg = calculate_bearing(train_pt, station_pt)
    idx = int((deg + 11.25) % 360.0 // 22.5)
    return _COMPASS_16[idx]


def _build_live_entry(
    record: TrainRecord,
    station: StationNode,
    stn_norm_el: str,
    stn_norm_en: str,
    index: Mapping[str, StationNode],
    radius_km: float,
) -> Optional[WebStationBoardEntry]:
    """Build a WebStationBoardEntry for a live TrainRecord if in range or matched."""
    pos = record.position
    if not (math.isfinite(pos.lat) and math.isfinite(pos.lng)):
        return None
    if abs(pos.lat) < 1e-9 and abs(pos.lng) < 1e-9:
        return None

    train_pt = GeoPoint(lat=pos.lat, lng=pos.lng)
    d_km = haversine_distance_km(train_pt, station.point)
    matched = _matches_station(
        (pos.next_station, pos.origin, pos.destination),
        station,
        stn_norm_el,
        stn_norm_en,
        index,
    )
    if d_km > radius_km and not matched:
        return None

    spd = float(pos.speed) if (pos.speed is not None and math.isfinite(pos.speed)) else 0.0
    dly = float(pos.delay) if (pos.delay is not None and math.isfinite(pos.delay)) else 0.0
    heading = pos.track_heading if pos.track_heading is not None else pos.course
    sensor_state = record.sensor_health.state.name if record.sensor_health is not None else "HEALTHY"

    return WebStationBoardEntry(
        train_id=str(pos.id),
        train_number=str(pos.train_number or pos.id).strip(),
        train_type=str(pos.train_type or "Passenger"),
        origin=str(pos.origin or ""),
        destination=str(pos.destination or ""),
        next_station=str(pos.next_station or ""),
        direction=_compute_direction(spd, heading, train_pt, station.point),
        distance_km=round(d_km, 2),
        eta_str=_format_eta(d_km, spd),
        delay_min=int(round(dly)),
        speed_kmh=round(spd, 1),
        is_ghost=False,
        sensor_state=sensor_state,
    )


def _build_ghost_entry(
    grec: GhostTrainRecord,
    station: StationNode,
    stn_norm_el: str,
    stn_norm_en: str,
    index: Mapping[str, StationNode],
    radius_km: float,
) -> Optional[WebStationBoardEntry]:
    """Build a WebStationBoardEntry for a scheduled GhostTrainRecord if matched."""
    g = grec.ghost
    matched = _matches_station(
        (g.next_station, g.origin, g.destination),
        station,
        stn_norm_el,
        stn_norm_en,
        index,
    )
    has_coords = (
        g.lat is not None
        and g.lng is not None
        and math.isfinite(g.lat)
        and math.isfinite(g.lng)
        and not (abs(g.lat) < 1e-9 and abs(g.lng) < 1e-9)
    )
    d_km = (
        haversine_distance_km(GeoPoint(lat=float(g.lat), lng=float(g.lng)), station.point)
        if has_coords and g.lat is not None and g.lng is not None
        else radius_km
    )
    if not matched and d_km > radius_km:
        return None
    dly = int(round(float(g.delay))) if (g.delay is not None and math.isfinite(g.delay)) else 0
    return WebStationBoardEntry(
        train_id=str(g.id),
        train_number=str(g.train_number or g.id).strip(),
        train_type=str(g.train_type or "Scheduled"),
        origin=str(g.origin or ""),
        destination=str(g.destination or ""),
        next_station=str(g.next_station or ""),
        direction="SCH",
        distance_km=round(d_km, 2),
        eta_str="SCH",
        delay_min=dly,
        speed_kmh=0.0,
        is_ghost=True,
        sensor_state="SCHEDULED",
    )


def compute_web_station_board(
    station: StationNode,
    snapshot: TelemetrySnapshot,
    stations: Mapping[str, StationNode],
    radius_km: float = DEFAULT_WEB_BOARD_RADIUS_KM,
) -> List[WebStationBoardEntry]:
    """Compute sorted approaching/at-station live and ghost trains for a station."""
    index = build_station_index(stations.values())
    stn_norm_el = normalize_station_key(station.name_el)
    stn_norm_en = normalize_station_key(station.name_en)
    entries: List[WebStationBoardEntry] = []

    for record in snapshot.trains.values():
        item = _build_live_entry(record, station, stn_norm_el, stn_norm_en, index, radius_km)
        if item is not None:
            entries.append(item)

    for grec in snapshot.ghost_trains.values():
        g_item = _build_ghost_entry(grec, station, stn_norm_el, stn_norm_en, index, radius_km)
        if g_item is not None:
            entries.append(g_item)

    entries.sort(key=lambda e: (e.is_ghost, e.distance_km, e.train_number))
    return entries
