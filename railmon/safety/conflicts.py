"""Opposing-train and headway track conflict detection watchdog (Layer 2)."""

from dataclasses import dataclass, field
from enum import Enum
import logging
import math
import time
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from railmon.domain.enums import AlertSeverity
from railmon.topology.corridors import (
    CORRIDOR_DISPLAY_NAMES,
    DEFAULT_DOUBLE_TRACK_CORRIDORS,
    DEFAULT_SINGLE_TRACK_CORRIDORS,
    TERMINAL_STATION_IDS,
    _get_default_tracks_data,
    find_nearest_station_aabb,
    resolve_train_corridor,
)
from railmon.topology.geometry import (
    GeoPoint,
    compute_closing_velocity_kmh,
    compute_forward_bearing,
    compute_relative_heading_delta,
    haversine_distance_km,
    project_point_to_segment,
)

logger = logging.getLogger("railmon.safety.conflicts")

class ConflictSeverity(str, Enum):
    """Urgency level of a detected rail conflict."""

    CRITICAL = "CRITICAL"   # Imminent collision / emergency braking limit breached
    WARNING = "WARNING"     # Headway compression or opposing approach within warning horizon
    ADVISORY = "ADVISORY"   # Crossing meet or low-speed junction convergence

    def to_alert_severity(self) -> AlertSeverity:
        """Map ConflictSeverity to unified Layer 2 AlertSeverity (G5)."""
        if self is ConflictSeverity.CRITICAL:
            return AlertSeverity.CRITICAL
        if self is ConflictSeverity.WARNING:
            return AlertSeverity.WARNING
        return AlertSeverity.CAREFUL


class ConflictType(str, Enum):
    """Tactical category of train conflict."""

    OPPOSING_COLLISION = "OPPOSING_COLLISION"   # Reciprocal headings on shared single-line infrastructure
    HEADWAY_VIOLATION = "HEADWAY_VIOLATION"     # Excessive proximity to preceding train in same direction
    CONVERGING_JUNCTION = "CONVERGING_JUNCTION" # Simultaneous approach to converging switch throat
    STATION_MEET = "STATION_MEET"               # Authorized train crossing at station with passing siding


@dataclass(frozen=True)
class ConflictWatchdogConfig:
    """Operational parameters and spatial thresholds for conflict evaluation.

    Attributes:
        opposing_critical_distance_km: Distance threshold in km for critical opposing collision alert.
        opposing_warning_distance_km: Distance threshold in km for warning opposing approach alert.
        headway_critical_distance_km: Distance threshold in km for critical headway violation.
        headway_warning_distance_km: Distance threshold in km for warning headway compression.
        station_siding_radius_m: Radius around station centroid in meters considered passing loop.
        terminal_siding_radius_m: Radius around terminal hub centroid in meters for multi-track sidings.
        heading_opposing_tolerance_deg: Angular tolerance in degrees around 180° for opposing heading.
        heading_codirectional_tolerance_deg: Angular tolerance in degrees around 0° for co-directional heading.
        min_evaluation_speed_kmh: Minimum train speed in km/h to evaluate kinematic vectors.
        junction_convergence_distance_km: Distance to junction in km for converging approach evaluation.
        junction_eta_window_sec: Difference in ETA in seconds to junction switch throat triggering advisory.
        single_line_working_corridors: Set of corridor IDs currently operating under single-line working.
        max_corridor_snap_distance_m: Maximum perpendicular distance in meters to snap untagged train to track.
        headway_closing_speed_threshold_kmh: Mutual closing velocity in km/h required to trigger critical headway.
        double_track_headway_critical_km: Distance threshold in km for critical headway on double-track corridors.
        stale_conflict_threshold_sec: Telemetry silence age in seconds beyond which conflicts are demoted to advisory.
    """

    opposing_critical_distance_km: float = 10.0
    opposing_warning_distance_km: float = 20.0
    headway_critical_distance_km: float = 1.0
    headway_warning_distance_km: float = 2.5
    station_siding_radius_m: float = 350.0
    terminal_siding_radius_m: float = 650.0
    heading_opposing_tolerance_deg: float = 35.0
    heading_codirectional_tolerance_deg: float = 40.0
    min_evaluation_speed_kmh: float = 5.0
    junction_convergence_distance_km: float = 5.0
    junction_eta_window_sec: float = 60.0
    single_line_working_corridors: Set[str] = field(default_factory=set)
    max_corridor_snap_distance_m: float = 1500.0
    headway_closing_speed_threshold_kmh: float = 3.0
    double_track_headway_critical_km: float = 0.5
    stale_conflict_threshold_sec: float = 60.0
    coupled_consist_max_distance_km: float = 0.45


@dataclass(frozen=True)
class ConflictAlert:
    """Immutable data transfer object representing an active track conflict.

    Attributes:
        alert_id: Deterministic composite identifier (e.g. '1597_1598_OPPOSING').
        train_id_1: Primary train identifier.
        train_number_1: Primary commercial train number.
        train_id_2: Secondary train identifier.
        train_number_2: Secondary commercial train number.
        corridor_id: Corridor identifier (e.g. 'proastiakos-chalkida').
        corridor_name: Human-readable corridor display name.
        conflict_type: Category of conflict (opposing, headway, junction, meet).
        severity: Urgency tier (CRITICAL, WARNING, ADVISORY).
        distance_km: Spatial geodesic separation in kilometers.
        closing_speed_kmh: Mutual closing velocity in km/h.
        time_to_collision_sec: Estimated time to collision in seconds (None if diverging or stationary).
        is_single_track: True if corridor is physically single-track or in single-line working.
        station_proximity_name: Name of nearby station if within passing siding radius.
        description: Operator alert text.
        timestamp: UNIX epoch timestamp when conflict was generated.
    """

    alert_id: str
    train_id_1: str
    train_number_1: str
    train_id_2: str
    train_number_2: str
    corridor_id: str
    corridor_name: str
    conflict_type: ConflictType
    severity: ConflictSeverity
    distance_km: float
    closing_speed_kmh: float
    time_to_collision_sec: Optional[float]
    is_single_track: bool
    station_proximity_name: Optional[str]
    description: str
    timestamp: float



def find_station_passing_meet(
    pos1: Any,
    pos2: Any,
    stations: Optional[Sequence[Any]],
    radius_m: float = 350.0,
    terminal_radius_m: float = 650.0,
) -> Optional[str]:
    """Check if either or both trains are safely dwelling within a station passing siding.

    Supports tiered siding radius: terminal_radius_m for hub/terminal stations with long
    platforms and switch throats (Athens Central, SKA, Thessaloniki, Larissa), and radius_m
    for intermediate rural sidings. Also accommodates station approach crawl speeds (<= 15 km/h).

    Args:
        pos1: Position of first train.
        pos2: Position of second train.
        stations: Optional list of station nodes.
        radius_m: Siding / platform tolerance radius in meters (default: 350.0m).
        terminal_radius_m: Siding / platform tolerance radius for major hubs in meters (default: 650.0m).

    Returns:
        Canonical station name if an authorized passing meet is detected; None otherwise.
    """
    if not stations:
        return None

    spd1 = float(getattr(pos1, "speed", 0.0) or 0.0)
    spd2 = float(getattr(pos2, "speed", 0.0) or 0.0)

    # If both trains are in rapid line-speed motion (> 25 km/h), this is not an active siding meet
    if spd1 > 25.0 and spd2 > 25.0:
        return None

    pt1 = GeoPoint(lat=float(pos1.lat), lng=float(pos1.lng))
    pt2 = GeoPoint(lat=float(pos2.lat), lng=float(pos2.lng))

    max_search_r = max(radius_m, terminal_radius_m)

    # Check if either train is stopped/dwelling/crawling (<= 15 km/h) near a station
    for spd, pt in ((spd1, pt1), (spd2, pt2)):
        if spd <= 15.0:
            stn, d = find_nearest_station_aabb(pt, stations, max_radius_m=max_search_r)
            if stn is not None and d is not None:
                is_hub = bool(getattr(stn, "is_hub", False)) or str(getattr(stn, "id", "") or "").lower() in TERMINAL_STATION_IDS
                eff_r = terminal_radius_m if is_hub else radius_m
                if d <= eff_r:
                    return getattr(stn, "name_en", getattr(stn, "name_el", getattr(stn, "id", "Station")))

    # Check if both trains are inside the same station zone
    zone_search_r = max_search_r * 1.5
    stn_both1, d1 = find_nearest_station_aabb(pt1, stations, max_radius_m=zone_search_r)
    stn_both2, d2 = find_nearest_station_aabb(pt2, stations, max_radius_m=zone_search_r)
    if (
        stn_both1 is not None
        and stn_both2 is not None
        and getattr(stn_both1, "id", None) == getattr(stn_both2, "id", None)
    ):
        is_hub = bool(getattr(stn_both1, "is_hub", False)) or str(getattr(stn_both1, "id", "") or "").lower() in TERMINAL_STATION_IDS
        eff_zone_r = (terminal_radius_m if is_hub else radius_m) * 1.5
        if (d1 is not None and d1 <= eff_zone_r) and (d2 is not None and d2 <= eff_zone_r):
            return getattr(stn_both1, "name_en", getattr(stn_both1, "name_el", "Station"))

    return None


def _coerce_finite_epoch(raw_ts: Any) -> Optional[float]:
    """Convert raw numeric timestamp to finite float epoch, rejecting bool/NaN/Inf."""
    if isinstance(raw_ts, bool) or raw_ts is None:
        return None
    if isinstance(raw_ts, (int, float)):
        val = float(raw_ts)
        return val if math.isfinite(val) else None
    return None


def _unwrap_train_entry(entry: Any) -> Tuple[Any, Optional[float]]:
    """Extract (position_obj, last_updated_epoch) from TrainRecord, (pos, ts) tuple, or TrainPosition."""
    if isinstance(entry, tuple) and len(entry) == 2:
        pos_obj, raw_ts = entry
        return pos_obj, _coerce_finite_epoch(raw_ts)

    nested_pos = getattr(entry, "position", None)
    if nested_pos is not None:
        raw_ts = getattr(entry, "last_updated", getattr(entry, "last_updated_time", None))
        return nested_pos, _coerce_finite_epoch(raw_ts)

    raw_ts = getattr(entry, "last_updated", getattr(entry, "last_updated_time", None))
    return entry, _coerce_finite_epoch(raw_ts)


@dataclass(frozen=True)
class _PairKinematics:
    """Immutable kinematic bundle for evaluating a single same-corridor train pair."""

    t1_id: str
    t1_no: str
    t2_id: str
    t2_no: str
    spd1: float
    spd2: float
    cid: str
    c_display_name: str
    is_single: bool
    dist_km: float
    heading_delta: float
    closing_spd: float
    ttc_sec: Optional[float]
    meet_stn: Optional[str]
    is_stale_ghost: bool
    eval_time: float


def _evaluate_opposing_conflict(
    kin: _PairKinematics,
    cfg: ConflictWatchdogConfig,
) -> Optional[ConflictAlert]:
    """Evaluate single-track opposing collision hazard with station meet and stale-ghost demotion."""
    pair_key = f"{min(kin.t1_id, kin.t2_id)}_{max(kin.t1_id, kin.t2_id)}"
    if kin.meet_stn is not None:
        return ConflictAlert(
            alert_id=f"{pair_key}_STATION_MEET",
            train_id_1=kin.t1_id,
            train_number_1=kin.t1_no,
            train_id_2=kin.t2_id,
            train_number_2=kin.t2_no,
            corridor_id=kin.cid,
            corridor_name=kin.c_display_name,
            conflict_type=ConflictType.STATION_MEET,
            severity=ConflictSeverity.ADVISORY,
            distance_km=kin.dist_km,
            closing_speed_kmh=kin.closing_spd,
            time_to_collision_sec=kin.ttc_sec,
            is_single_track=kin.is_single,
            station_proximity_name=kin.meet_stn,
            description=f"Passing meet at {kin.meet_stn} ({kin.t1_no} <-> {kin.t2_no}, {kin.dist_km:.1f}km)",
            timestamp=kin.eval_time,
        )

    if kin.closing_spd <= 5.0 or kin.dist_km > cfg.opposing_warning_distance_km:
        return None

    if kin.is_stale_ghost:
        return ConflictAlert(
            alert_id=f"{pair_key}_STALE_OBSTRUCTION",
            train_id_1=kin.t1_id,
            train_number_1=kin.t1_no,
            train_id_2=kin.t2_id,
            train_number_2=kin.t2_no,
            corridor_id=kin.cid,
            corridor_name=kin.c_display_name,
            conflict_type=ConflictType.OPPOSING_COLLISION,
            severity=ConflictSeverity.ADVISORY,
            distance_km=kin.dist_km,
            closing_speed_kmh=kin.closing_spd,
            time_to_collision_sec=None,
            is_single_track=kin.is_single,
            station_proximity_name=None,
            description=(
                f"Stale telemetry track occupancy caution: {kin.t1_no} <-> {kin.t2_no} "
                f"on {kin.c_display_name} ({kin.dist_km:.1f}km)"
            ),
            timestamp=kin.eval_time,
        )

    if kin.dist_km <= cfg.opposing_critical_distance_km:
        return ConflictAlert(
            alert_id=f"{pair_key}_OPPOSING",
            train_id_1=kin.t1_id,
            train_number_1=kin.t1_no,
            train_id_2=kin.t2_id,
            train_number_2=kin.t2_no,
            corridor_id=kin.cid,
            corridor_name=kin.c_display_name,
            conflict_type=ConflictType.OPPOSING_COLLISION,
            severity=ConflictSeverity.CRITICAL,
            distance_km=kin.dist_km,
            closing_speed_kmh=kin.closing_spd,
            time_to_collision_sec=kin.ttc_sec,
            is_single_track=kin.is_single,
            station_proximity_name=None,
            description=(
                f"CRITICAL OPPOSING CONFLICT: {kin.t1_no} <-> {kin.t2_no} on {kin.c_display_name} "
                f"({kin.dist_km:.1f}km, TTC {int(kin.ttc_sec or 0)}s)"
            ),
            timestamp=kin.eval_time,
        )

    return ConflictAlert(
        alert_id=f"{pair_key}_OPPOSING",
        train_id_1=kin.t1_id,
        train_number_1=kin.t1_no,
        train_id_2=kin.t2_id,
        train_number_2=kin.t2_no,
        corridor_id=kin.cid,
        corridor_name=kin.c_display_name,
        conflict_type=ConflictType.OPPOSING_COLLISION,
        severity=ConflictSeverity.WARNING,
        distance_km=kin.dist_km,
        closing_speed_kmh=kin.closing_spd,
        time_to_collision_sec=kin.ttc_sec,
        is_single_track=kin.is_single,
        station_proximity_name=None,
        description=(
            f"Opposing approach: {kin.t1_no} <-> {kin.t2_no} on {kin.c_display_name} "
            f"({kin.dist_km:.1f}km)"
        ),
        timestamp=kin.eval_time,
    )


def _evaluate_headway_conflict(
    kin: _PairKinematics,
    cfg: ConflictWatchdogConfig,
) -> Optional[ConflictAlert]:
    """Evaluate co-directional headway hazard with consist, station, and stale-ghost demotion."""
    pair_key = f"{min(kin.t1_id, kin.t2_id)}_{max(kin.t1_id, kin.t2_id)}"

    # Coupled multiple-unit consist detection (Διπλή Έλξη)
    is_coupled_consist = (
        kin.t1_no == kin.t2_no
        and kin.t1_no not in ("", "0", "Unknown")
        and kin.t1_id != kin.t2_id
        and kin.dist_km <= cfg.coupled_consist_max_distance_km
    )
    if is_coupled_consist:
        return ConflictAlert(
            alert_id=f"{pair_key}_COUPLED_CONSIST",
            train_id_1=kin.t1_id,
            train_number_1=kin.t1_no,
            train_id_2=kin.t2_id,
            train_number_2=kin.t2_no,
            corridor_id=kin.cid,
            corridor_name=kin.c_display_name,
            conflict_type=ConflictType.HEADWAY_VIOLATION,
            severity=ConflictSeverity.ADVISORY,
            distance_km=kin.dist_km,
            closing_speed_kmh=kin.closing_spd,
            time_to_collision_sec=None,
            is_single_track=kin.is_single,
            station_proximity_name=kin.meet_stn,
            description=(
                f"Coupled multiple-unit consist: {kin.t1_no} on {kin.c_display_name} "
                f"({kin.dist_km * 1000.0:.0f}m separation)"
            ),
            timestamp=kin.eval_time,
        )

    if kin.meet_stn is not None:
        return ConflictAlert(
            alert_id=f"{pair_key}_STATION_HEADWAY",
            train_id_1=kin.t1_id,
            train_number_1=kin.t1_no,
            train_id_2=kin.t2_id,
            train_number_2=kin.t2_no,
            corridor_id=kin.cid,
            corridor_name=kin.c_display_name,
            conflict_type=ConflictType.STATION_MEET,
            severity=ConflictSeverity.ADVISORY,
            distance_km=kin.dist_km,
            closing_speed_kmh=kin.closing_spd,
            time_to_collision_sec=kin.ttc_sec,
            is_single_track=kin.is_single,
            station_proximity_name=kin.meet_stn,
            description=(
                f"Station headway alignment at {kin.meet_stn} "
                f"({kin.t1_no} / {kin.t2_no}, {kin.dist_km:.2f}km)"
            ),
            timestamp=kin.eval_time,
        )

    is_active_motion = kin.closing_spd > 0.0 or kin.spd1 > 1.0 or kin.spd2 > 1.0
    if kin.dist_km > cfg.headway_warning_distance_km or not is_active_motion:
        return None

    if kin.is_stale_ghost:
        return ConflictAlert(
            alert_id=f"{pair_key}_STALE_HEADWAY",
            train_id_1=kin.t1_id,
            train_number_1=kin.t1_no,
            train_id_2=kin.t2_id,
            train_number_2=kin.t2_no,
            corridor_id=kin.cid,
            corridor_name=kin.c_display_name,
            conflict_type=ConflictType.HEADWAY_VIOLATION,
            severity=ConflictSeverity.ADVISORY,
            distance_km=kin.dist_km,
            closing_speed_kmh=kin.closing_spd,
            time_to_collision_sec=None,
            is_single_track=kin.is_single,
            station_proximity_name=None,
            description=(
                f"Stale telemetry preceding train caution: {kin.t1_no} / {kin.t2_no} "
                f"on {kin.c_display_name} ({kin.dist_km:.2f}km)"
            ),
            timestamp=kin.eval_time,
        )

    crit_dist = (
        cfg.headway_critical_distance_km
        if kin.is_single
        else cfg.double_track_headway_critical_km
    )
    if kin.dist_km <= crit_dist:
        severity = (
            ConflictSeverity.CRITICAL
            if kin.closing_spd > cfg.headway_closing_speed_threshold_kmh
            else ConflictSeverity.WARNING
        )
        desc_prefix = (
            "CRITICAL HEADWAY BREACH"
            if severity == ConflictSeverity.CRITICAL
            else "Headway compression"
        )
        return ConflictAlert(
            alert_id=f"{pair_key}_HEADWAY",
            train_id_1=kin.t1_id,
            train_number_1=kin.t1_no,
            train_id_2=kin.t2_id,
            train_number_2=kin.t2_no,
            corridor_id=kin.cid,
            corridor_name=kin.c_display_name,
            conflict_type=ConflictType.HEADWAY_VIOLATION,
            severity=severity,
            distance_km=kin.dist_km,
            closing_speed_kmh=kin.closing_spd,
            time_to_collision_sec=kin.ttc_sec,
            is_single_track=kin.is_single,
            station_proximity_name=None,
            description=f"{desc_prefix}: {kin.t1_no} / {kin.t2_no} on {kin.c_display_name} ({kin.dist_km:.2f}km)",
            timestamp=kin.eval_time,
        )

    return ConflictAlert(
        alert_id=f"{pair_key}_HEADWAY",
        train_id_1=kin.t1_id,
        train_number_1=kin.t1_no,
        train_id_2=kin.t2_id,
        train_number_2=kin.t2_no,
        corridor_id=kin.cid,
        corridor_name=kin.c_display_name,
        conflict_type=ConflictType.HEADWAY_VIOLATION,
        severity=ConflictSeverity.WARNING,
        distance_km=kin.dist_km,
        closing_speed_kmh=kin.closing_spd,
        time_to_collision_sec=kin.ttc_sec,
        is_single_track=kin.is_single,
        station_proximity_name=None,
        description=f"Headway compression: {kin.t1_no} / {kin.t2_no} on {kin.c_display_name} ({kin.dist_km:.1f}km)",
        timestamp=kin.eval_time,
    )


# Shared double-track trunk overrides: branch_cid -> (trunk_cid, min_lat, max_lat)
SHARED_DOUBLE_TRACK_TRUNKS: Dict[str, Tuple[str, float, float]] = {
    "proastiakos-chalkida": ("pathe-mainline", 38.07, 38.32),
}

# Shared single-track trunk pairs evaluated across corridor boundaries
SHARED_SINGLE_TRACK_TRUNKS: Tuple[Tuple[str, str, float, float], ...] = (
    ("northern-corridor", "thessaloniki-idomeni", 40.63, 40.98),
    ("northern-corridor", "western-macedonia", 40.55, 40.70),
)


def _extract_corridor_polylines(
    tracks_data: Optional[Dict[str, Any]],
) -> Dict[str, List[List[Tuple[float, float]]]]:
    """Extract corridor_id -> list of polylines [(lat, lng), ...] from tracks_data."""
    polylines: Dict[str, List[List[Tuple[float, float]]]] = {}
    if not tracks_data:
        return polylines
    raw_corridors = tracks_data.get("corridors")
    if isinstance(raw_corridors, list):
        for c in raw_corridors:
            if not isinstance(c, dict) or "id" not in c:
                continue
            cid = str(c["id"])
            segs: List[List[Tuple[float, float]]] = []
            for seg in c.get("segments", []):
                if isinstance(seg, list) and len(seg) >= 2:
                    pts = [(float(p[0]), float(p[1])) for p in seg if len(p) >= 2]
                    if len(pts) >= 2:
                        segs.append(pts)
            if segs:
                polylines[cid] = segs
    return polylines


def project_point_to_corridor_chainage(
    point: GeoPoint,
    cid: str,
    tracks_data: Optional[Dict[str, Any]],
) -> Optional[Tuple[float, float, float]]:
    """Project a GeoPoint onto a corridor polyline.

    Returns:
        (chainage_km, lateral_dist_m, tangent_deg) or None if corridor geometry unavailable.
    """
    polylines = _extract_corridor_polylines(tracks_data)
    segs = polylines.get(cid)
    if not segs:
        return None

    lat0 = math.radians(point.lat)
    kx = 111320.0 * math.cos(lat0)
    ky = 110540.0
    px, py = point.lng * kx, point.lat * ky

    best_dist_m = float("inf")
    best_chainage_km = 0.0
    best_tangent = 0.0

    for pts in segs:
        cum_km = 0.0
        for i in range(len(pts) - 1):
            lat1, lon1 = pts[i]
            lat2, lon2 = pts[i + 1]
            seg_len_km = haversine_distance_km(
                GeoPoint(lat=lat1, lng=lon1), GeoPoint(lat=lat2, lng=lon2)
            )
            x1, y1 = lon1 * kx, lat1 * ky
            x2, y2 = lon2 * kx, lat2 * ky
            dx, dy = x2 - x1, y2 - y1
            denom = dx * dx + dy * dy
            t = 0.0 if denom <= 0.0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / denom))
            proj_lat = lat1 + t * (lat2 - lat1)
            proj_lon = lon1 + t * (lon2 - lon1)
            dist_m = haversine_distance_km(point, GeoPoint(lat=proj_lat, lng=proj_lon)) * 1000.0
            if dist_m < best_dist_m:
                best_dist_m = dist_m
                best_chainage_km = cum_km + t * seg_len_km
                best_tangent = (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0
            cum_km += seg_len_km

    if not math.isfinite(best_dist_m):
        return None
    return best_chainage_km, best_dist_m, best_tangent


def _evaluate_corridor_pair_conflict(
    t1: Any,
    t2: Any,
    cid: str,
    c_display_name: str,
    is_single: bool,
    cfg: ConflictWatchdogConfig,
    stations: Optional[Sequence[Any]],
    eval_time: float,
    t1_ts: Optional[float] = None,
    t2_ts: Optional[float] = None,
    tracks_data: Optional[Dict[str, Any]] = None,
) -> Optional[ConflictAlert]:
    """Evaluate kinematic conflict between a single pair of trains on the same corridor."""
    p1 = GeoPoint(lat=float(t1.lat), lng=float(t1.lng))
    p2 = GeoPoint(lat=float(t2.lat), lng=float(t2.lng))
    dist_km = haversine_distance_km(p1, p2)
    max_check_dist = max(cfg.opposing_warning_distance_km, cfg.headway_warning_distance_km)
    if dist_km > max_check_dist:
        return None

    # Along-track chainage & tangent refinement when corridor polyline is available
    proj1 = project_point_to_corridor_chainage(p1, cid, tracks_data)
    proj2 = project_point_to_corridor_chainage(p2, cid, tracks_data)
    use_chainage = (
        proj1 is not None
        and proj2 is not None
        and proj1[1] <= cfg.max_corridor_snap_distance_m
        and proj2[1] <= cfg.max_corridor_snap_distance_m
    )
    if use_chainage and proj1 is not None and proj2 is not None:
        chainage_dist_km = abs(proj1[0] - proj2[0])
        if chainage_dist_km > max_check_dist:
            return None
        dist_km = max(dist_km, chainage_dist_km)

    spd1 = float(getattr(t1, "speed", 0.0) or 0.0)
    spd2 = float(getattr(t2, "speed", 0.0) or 0.0)
    c1_raw = getattr(t1, "course", None)
    c1 = float(c1_raw if c1_raw is not None else getattr(t1, "track_heading", 0.0) or 0.0)
    c2_raw = getattr(t2, "course", None)
    c2 = float(c2_raw if c2_raw is not None else getattr(t2, "track_heading", 0.0) or 0.0)
    t1_id = str(getattr(t1, "id", "t1"))
    t2_id = str(getattr(t2, "id", "t2"))

    heading_delta = compute_relative_heading_delta(c1, c2)
    closing_spd = compute_closing_velocity_kmh(p1, spd1, c1, p2, spd2, c2)
    if use_chainage and proj1 is not None and proj2 is not None:
        # Refine closing speed along track tangent for S-curve approaches
        d1_fwd = compute_relative_heading_delta(c1, proj1[2]) <= 90.0
        d2_fwd = compute_relative_heading_delta(c2, proj2[2]) <= 90.0
        v1_signed = spd1 if d1_fwd else -spd1
        v2_signed = spd2 if d2_fwd else -spd2
        if proj1[0] < proj2[0]:
            chainage_closing = v1_signed - v2_signed
        else:
            chainage_closing = v2_signed - v1_signed
        if d1_fwd != d2_fwd:
            heading_delta = max(heading_delta, 180.0)
            closing_spd = max(closing_spd, max(0.0, chainage_closing))
        else:
            closing_spd = max(closing_spd, max(0.0, chainage_closing))
    ttc_sec: Optional[float] = (dist_km / closing_spd) * 3600.0 if closing_spd > 1.0 else None

    meet_stn = find_station_passing_meet(
        t1,
        t2,
        stations,
        radius_m=cfg.station_siding_radius_m,
        terminal_radius_m=cfg.terminal_siding_radius_m,
    )

    eff_t1_ts = (
        t1_ts
        if t1_ts is not None
        else _coerce_finite_epoch(getattr(t1, "last_updated", getattr(t1, "last_updated_time", None)))
    )
    eff_t2_ts = (
        t2_ts
        if t2_ts is not None
        else _coerce_finite_epoch(getattr(t2, "last_updated", getattr(t2, "last_updated_time", None)))
    )
    is_t1_stale = (eval_time - eff_t1_ts) > cfg.stale_conflict_threshold_sec if eff_t1_ts is not None else False
    is_t2_stale = (eval_time - eff_t2_ts) > cfg.stale_conflict_threshold_sec if eff_t2_ts is not None else False

    kin = _PairKinematics(
        t1_id=t1_id,
        t1_no=str(getattr(t1, "train_number", t1_id)),
        t2_id=t2_id,
        t2_no=str(getattr(t2, "train_number", t2_id)),
        spd1=spd1,
        spd2=spd2,
        cid=cid,
        c_display_name=c_display_name,
        is_single=is_single,
        dist_km=dist_km,
        heading_delta=heading_delta,
        closing_spd=closing_spd,
        ttc_sec=ttc_sec,
        meet_stn=meet_stn,
        is_stale_ghost=is_t1_stale or is_t2_stale,
        eval_time=eval_time,
    )

    # 1. Opposing Collision Condition
    if heading_delta >= (180.0 - cfg.heading_opposing_tolerance_deg) and (
        is_single or cid in cfg.single_line_working_corridors
    ):
        return _evaluate_opposing_conflict(kin, cfg)

    # 2. Co-directional Headway Violation Condition
    if heading_delta <= cfg.heading_codirectional_tolerance_deg:
        return _evaluate_headway_conflict(kin, cfg)

    return None


def _extract_double_track_map(tracks_data: Optional[Dict[str, Any]]) -> Dict[str, bool]:
    """Build canonical corridor_id -> double_track flag map from tracks_data."""
    double_track_map: Dict[str, bool] = {}
    if not tracks_data:
        return double_track_map
    raw_corridors = tracks_data.get("corridors")
    if isinstance(raw_corridors, list):
        for c in raw_corridors:
            if isinstance(c, dict) and "id" in c:
                cid = str(c["id"])
                double_track_map[cid] = bool(c.get("double_track", False))
        return double_track_map
    for cid, obj in tracks_data.items():
        if hasattr(obj, "double_track"):
            double_track_map[str(cid)] = bool(obj.double_track)
    return double_track_map


def _is_corridor_single_track(
    cid: str,
    cfg: ConflictWatchdogConfig,
    double_track_map: Dict[str, bool],
) -> bool:
    """Determine single-track status fail-safely (unknown corridors default to single-track)."""
    if cid in cfg.single_line_working_corridors:
        return True
    if cid in double_track_map:
        return not double_track_map[cid]
    if cid in DEFAULT_SINGLE_TRACK_CORRIDORS:
        return True
    if cid in DEFAULT_DOUBLE_TRACK_CORRIDORS:
        return False
    return True


def _bucket_trains_by_corridor(
    active_trains: Sequence[Any],
    tracks_data: Optional[Dict[str, Any]],
    cfg: ConflictWatchdogConfig,
    last_updated_by_id: Optional[Mapping[str, float]],
) -> Dict[str, List[Tuple[Any, Optional[float]]]]:
    """Group active trains by canonical corridor, re-bucketing shared double-track trunks."""
    corridor_buckets: Dict[str, List[Tuple[Any, Optional[float]]]] = {}
    for entry in active_trains:
        pos, obs_ts = _unwrap_train_entry(entry)
        if obs_ts is None and last_updated_by_id is not None:
            pos_id = str(getattr(pos, "id", ""))
            obs_ts = _coerce_finite_epoch(last_updated_by_id.get(pos_id))
        cid = resolve_train_corridor(
            pos,
            tracks_data=tracks_data,
            max_snap_distance_m=cfg.max_corridor_snap_distance_m,
        )
        if not cid or cid == "unassigned":
            continue
        trunk_spec = SHARED_DOUBLE_TRACK_TRUNKS.get(cid)
        if trunk_spec is not None:
            trunk_cid, min_lat, max_lat = trunk_spec
            pos_lat = float(getattr(pos, "lat", 0.0))
            if min_lat <= pos_lat <= max_lat:
                cid = trunk_cid
        corridor_buckets.setdefault(cid, []).append((pos, obs_ts))
    return corridor_buckets


def evaluate_train_conflicts(
    active_trains: Sequence[Any],
    tracks_data: Optional[Dict[str, Any]] = None,
    stations: Optional[Sequence[Any]] = None,
    config: Optional[ConflictWatchdogConfig] = None,
    now: Optional[float] = None,
    last_updated_by_id: Optional[Mapping[str, float]] = None,
) -> List[ConflictAlert]:
    """Evaluate pairwise spatial and kinematic conflicts across active trains.

    Identifies:
    1. Opposing collision risks on single-track lines and single-line working zones.
    2. Headway compression and braking curve violations for co-directional trains.
    3. Authorized station passing meets and stale-ghost cautions (demoted to ADVISORY).

    Args:
        active_trains: Sequence of TrainRecord, (TrainPosition, last_updated) tuples,
            or TrainPosition objects.
        tracks_data: Optional track corridors dictionary or parsed JSON.
        stations: Optional collection of station nodes.
        config: Optional configuration thresholds.
        now: Reference timestamp in seconds.
        last_updated_by_id: Optional mapping of train ID -> last_updated epoch timestamp.

    Returns:
        List of generated ConflictAlert objects ordered by severity (CRITICAL first).
    """
    if len(active_trains) < 2:
        return []

    cfg = config if config is not None else ConflictWatchdogConfig()
    eval_time = float(now) if now is not None else time.time()
    double_track_map = _extract_double_track_map(tracks_data)

    # 1. Group active trains by canonical corridor (preserving observation timestamps)
    corridor_buckets = _bucket_trains_by_corridor(
        active_trains, tracks_data, cfg, last_updated_by_id
    )

    alerts: List[ConflictAlert] = []
    seen_pairs: Set[Tuple[str, str]] = set()

    # 2. Iterate pairwise within each corridor
    for cid, train_entries in corridor_buckets.items():
        if len(train_entries) < 2:
            continue

        is_single = _is_corridor_single_track(cid, cfg, double_track_map)
        c_display_name = CORRIDOR_DISPLAY_NAMES.get(cid, cid.replace("-", " ").title())

        n = len(train_entries)
        for i in range(n):
            t1, t1_ts = train_entries[i]
            for j in range(i + 1, n):
                t2, t2_ts = train_entries[j]
                id1 = str(getattr(t1, "id", "t1"))
                id2 = str(getattr(t2, "id", "t2"))
                pair_id = (min(id1, id2), max(id1, id2))
                seen_pairs.add(pair_id)
                conflict = _evaluate_corridor_pair_conflict(
                    t1,
                    t2,
                    cid,
                    c_display_name,
                    is_single,
                    cfg,
                    stations,
                    eval_time,
                    t1_ts=t1_ts,
                    t2_ts=t2_ts,
                    tracks_data=tracks_data,
                )
                if conflict is not None:
                    alerts.append(conflict)

    # 3. Evaluate cross-corridor pairs on shared single-track trunk sections
    for cid_a, cid_b, min_lat, max_lat in SHARED_SINGLE_TRACK_TRUNKS:
        entries_a = corridor_buckets.get(cid_a, [])
        entries_b = corridor_buckets.get(cid_b, [])
        if not entries_a or not entries_b:
            continue
        c_display = CORRIDOR_DISPLAY_NAMES.get(cid_a, cid_a.replace("-", " ").title())
        for t1, t1_ts in entries_a:
            lat1 = float(getattr(t1, "lat", 0.0))
            if not (min_lat <= lat1 <= max_lat):
                continue
            for t2, t2_ts in entries_b:
                lat2 = float(getattr(t2, "lat", 0.0))
                if not (min_lat <= lat2 <= max_lat):
                    continue
                id1 = str(getattr(t1, "id", "t1"))
                id2 = str(getattr(t2, "id", "t2"))
                pair_id = (min(id1, id2), max(id1, id2))
                if pair_id in seen_pairs:
                    continue
                seen_pairs.add(pair_id)
                conflict = _evaluate_corridor_pair_conflict(
                    t1,
                    t2,
                    cid_a,
                    c_display,
                    True,
                    cfg,
                    stations,
                    eval_time,
                    t1_ts=t1_ts,
                    t2_ts=t2_ts,
                    tracks_data=tracks_data,
                )
                if conflict is not None:
                    alerts.append(conflict)

    # Sort alerts: CRITICAL first, then WARNING, then ADVISORY; tie-broken by distance
    severity_order = {
        ConflictSeverity.CRITICAL: 0,
        ConflictSeverity.WARNING: 1,
        ConflictSeverity.ADVISORY: 2,
    }
    alerts.sort(key=lambda a: (severity_order.get(a.severity, 99), a.distance_km))

    return alerts


