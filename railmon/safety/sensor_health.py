"""Telemetry drop, tunnel grace, and sensor-freeze watchdog (Layer 2)."""

from dataclasses import dataclass, field
from enum import Enum
import logging
import math
import time
from typing import Any, Dict, Optional, Sequence, Tuple

from railmon.domain.enums import AlertSeverity
from railmon.topology.corridors import (
    TERMINAL_STATION_IDS,
    find_nearest_station_aabb,
)
from railmon.topology.geometry import (
    GeoPoint,
    haversine_distance_km,
)
from railmon.topology.infrastructure import (
    InfrastructureFeature,
    detect_train_tunnel,
)

logger = logging.getLogger("railmon.safety.sensor_health")

class SensorHealthState(Enum):
    """Classification of locomotive telematics and kinematic motion health."""

    NORMAL_MOTION = "NORMAL_MOTION"  # Moving (spd >= 1 km/h), coords advancing, packet <= 30s
    STATION_DWELL = "STATION_DWELL"  # Stopped/idling, within station platform/siding bounds
    SIGNAL_HALT = "SIGNAL_HALT"  # Stopped (spd < 1 km/h), open track (> 250m from station)
    TUNNEL_TRANSIT = "TUNNEL_TRANSIT"  # Safe deadband inside mountain tunnel bore
    STALE = "STALE"  # Telemetry delayed (30s < elapsed <= drop_threshold)
    FROZEN = "FROZEN"  # Spd >= 5 km/h, coords static for >= 60s with fresh packets (<= 15s)
    DROPPED = "DROPPED"  # Complete packet loss exceeding drop/grace threshold


DEFAULT_OPEN_LINE_DROP_THRESHOLD_SEC: float = 180.0
DEFAULT_TUNNEL_DROP_MIN_SEC: float = 300.0
DEFAULT_TUNNEL_MARGIN_FACTOR: float = 1.35
DEFAULT_TUNNEL_MIN_ENTRY_SPEED_KMH: float = 40.0
DEFAULT_TUNNEL_FALLBACK_LENGTH_M: float = 5000.0
DEFAULT_TERMINAL_DWELL_RADIUS_M: float = 600.0
DEFAULT_STATION_DWELL_RADIUS_M: float = 350.0
DEFAULT_SENSOR_FREEZE_THRESHOLD_SEC: float = 60.0
DEFAULT_SENSOR_FREEZE_MIN_SPEED_KMH: float = 5.0
DEFAULT_SENSOR_FREEZE_MAX_PACKET_AGE_SEC: float = 15.0


def compute_tunnel_grace_sec(
    tunnel: Any,
    speed_kmh: Optional[float],
    min_grace_sec: float = DEFAULT_TUNNEL_DROP_MIN_SEC,
    margin_factor: float = DEFAULT_TUNNEL_MARGIN_FACTOR,
) -> float:
    """Compute the tunnel transit deadband grace period in seconds before DROPPED escalation.

    Shared between sensor-health tunnel evaluation and TelemetryStore state-aware eviction
    so slow/freight transits in long bores (e.g. Kallidromo 9,038m) are never prematurely pruned.
    """
    raw_len = getattr(tunnel, "length_m", None)
    if (
        isinstance(raw_len, (int, float))
        and not isinstance(raw_len, bool)
        and math.isfinite(raw_len)
        and raw_len > 0.0
    ):
        tun_len = float(raw_len)
    else:
        tun_len = DEFAULT_TUNNEL_FALLBACK_LENGTH_M

    if (
        isinstance(speed_kmh, (int, float))
        and not isinstance(speed_kmh, bool)
        and math.isfinite(speed_kmh)
        and speed_kmh > 0.0
    ):
        spd = float(speed_kmh)
    else:
        spd = 0.0

    entry_spd = max(spd, DEFAULT_TUNNEL_MIN_ENTRY_SPEED_KMH)
    nominal_transit_sec = tun_len / (entry_spd * (1000.0 / 3600.0))
    return max(float(min_grace_sec), nominal_transit_sec * float(margin_factor))


@dataclass(frozen=True)
class SensorHealthAssessment:
    """Detailed immutable assessment of a train's telemetry sensor health."""

    state: SensorHealthState
    elapsed_sec: float
    static_duration_sec: float
    displacement_m: float
    current_speed_kmh: float
    nearest_station: Optional[str] = None
    station_distance_m: Optional[float] = None
    dwell_duration_sec: float = 0.0
    is_alert: bool = False
    short_code: str = "RUN"
    description: str = "Normal Motion"

    @property
    def is_critical(self) -> bool:
        """True if the sensor state represents a safety anomaly (FROZEN or DROPPED)."""
        return self.state in (SensorHealthState.FROZEN, SensorHealthState.DROPPED)

    @property
    def alert_severity(self) -> AlertSeverity:
        """Map SensorHealthState to unified Layer 2 AlertSeverity (G5)."""
        if self.state in (SensorHealthState.FROZEN, SensorHealthState.DROPPED):
            return AlertSeverity.CRITICAL
        if self.state is SensorHealthState.STALE:
            return AlertSeverity.WARNING
        if self.state in (SensorHealthState.SIGNAL_HALT, SensorHealthState.TUNNEL_TRANSIT):
            return AlertSeverity.CAREFUL
        return AlertSeverity.OK



def _evaluate_tunnel_health(
    point: GeoPoint,
    spd: float,
    elapsed: float,
    last_moved_time: float,
    ref_now: float,
    tunnels: Optional[Sequence[Any]],
    telemetry_stale_threshold_sec: float,
) -> Optional[SensorHealthAssessment]:
    """Evaluate whether a train is in an active mountain tunnel deadband."""
    tunnel_info = detect_train_tunnel(point, tunnels) if tunnels else None
    if tunnel_info is None:
        return None

    tunnel, dist_along_m, _ = tunnel_info
    grace_sec = compute_tunnel_grace_sec(tunnel, spd)
    tun_name = getattr(tunnel, "name", "Tunnel")

    if elapsed >= grace_sec:
        mins = int(elapsed // 60)
        secs = int(elapsed % 60)
        age_label = f"{mins}m {secs}s" if mins > 0 else f"{int(elapsed)}s"
        return SensorHealthAssessment(
            state=SensorHealthState.DROPPED,
            elapsed_sec=elapsed,
            static_duration_sec=max(0.0, ref_now - last_moved_time),
            displacement_m=0.0,
            current_speed_kmh=spd,
            nearest_station=tun_name,
            station_distance_m=dist_along_m,
            dwell_duration_sec=0.0,
            is_alert=True,
            short_code="DRP",
            description=f"DROPPED [OVERDUE IN TUNNEL] ({tun_name}, {age_label})",
        )
    if elapsed > telemetry_stale_threshold_sec:
        mins = int(elapsed // 60)
        secs = int(elapsed % 60)
        age_label = f"{mins}m {secs}s" if mins > 0 else f"{int(elapsed)}s"
        return SensorHealthAssessment(
            state=SensorHealthState.TUNNEL_TRANSIT,
            elapsed_sec=elapsed,
            static_duration_sec=max(0.0, ref_now - last_moved_time),
            displacement_m=0.0,
            current_speed_kmh=spd,
            nearest_station=tun_name,
            station_distance_m=dist_along_m,
            dwell_duration_sec=0.0,
            is_alert=False,
            short_code="TUN",
            description=f"TUNNEL TRANSIT ({tun_name}, {age_label} silent)",
        )
    return None


def _resolve_station_candidate(
    point: GeoPoint,
    stations: Sequence[Any],
    station_dwell_radius_m: float,
    terminal_dwell_radius_m: float,
) -> Tuple[Optional[Any], Optional[float]]:
    """Resolve nearest candidate station node taking terminal radius into account."""
    if not stations:
        return None, None
    stn_candidate, cand_dist = find_nearest_station_aabb(
        point, stations, max_radius_m=terminal_dwell_radius_m
    )
    if stn_candidate is None or cand_dist is None:
        return None, None
    cand_id = str(getattr(stn_candidate, "id", "")).lower()
    effective_radius = (
        terminal_dwell_radius_m
        if cand_id in TERMINAL_STATION_IDS
        else station_dwell_radius_m
    )
    if cand_dist <= effective_radius:
        return stn_candidate, cand_dist
    return None, None


def _build_dwell_assessment(
    nearest_stn: Any,
    stn_dist: Optional[float],
    elapsed: float,
    spd: float,
    ref_now: float,
    last_moved_time: float,
    station_dwell_start: Optional[float],
) -> Tuple[SensorHealthAssessment, float]:
    """Construct a STATION_DWELL SensorHealthAssessment and updated dwell start."""
    stn_name = getattr(
        nearest_stn,
        "name_en",
        getattr(nearest_stn, "name_el", getattr(nearest_stn, "id", "Station")),
    )
    new_dwell_start = station_dwell_start if station_dwell_start is not None else ref_now
    dwell_sec = max(0.0, ref_now - new_dwell_start)
    mins = int(elapsed // 60)
    secs = int(elapsed % 60)
    age_label = f"{mins}m {secs}s" if mins > 0 else f"{int(elapsed)}s"
    assessment = SensorHealthAssessment(
        state=SensorHealthState.STATION_DWELL,
        elapsed_sec=elapsed,
        static_duration_sec=max(0.0, ref_now - last_moved_time),
        displacement_m=0.0,
        current_speed_kmh=spd,
        nearest_station=stn_name,
        station_distance_m=stn_dist,
        dwell_duration_sec=dwell_sec,
        is_alert=False,
        short_code="DWL",
        description=f"STATION DWELL [IDLE] ({stn_name}, {age_label} silent)",
    )
    return assessment, new_dwell_start


def evaluate_sensor_health(
    point: GeoPoint,
    current_speed: Optional[float],
    last_updated: float,
    last_moved_pt: Optional[GeoPoint],
    last_moved_time: float,
    station_dwell_start: Optional[float],
    stations: Sequence[Any],
    tunnels: Optional[Sequence[Any]] = None,
    now: Optional[float] = None,
    telemetry_drop_threshold_sec: float = DEFAULT_OPEN_LINE_DROP_THRESHOLD_SEC,
    telemetry_stale_threshold_sec: float = 30.0,
    sensor_freeze_threshold_sec: float = DEFAULT_SENSOR_FREEZE_THRESHOLD_SEC,
    sensor_freeze_min_speed_kmh: float = DEFAULT_SENSOR_FREEZE_MIN_SPEED_KMH,
    sensor_freeze_max_packet_age_sec: float = DEFAULT_SENSOR_FREEZE_MAX_PACKET_AGE_SEC,
    station_dwell_radius_m: float = DEFAULT_STATION_DWELL_RADIUS_M,
    terminal_dwell_radius_m: float = DEFAULT_TERMINAL_DWELL_RADIUS_M,
    displacement_epsilon_m: float = 10.0,
    previous_state: Optional[SensorHealthState] = None,
    freeze_clear_displacement_m: float = 50.0,
) -> Tuple[SensorHealthAssessment, Optional[GeoPoint], float, Optional[float]]:
    """Evaluate kinematic continuity, telemetry freshness, and station dwell.

    Args:
        point: Current train geographic location.
        current_speed: Instantaneous velocity in km/h.
        last_updated: Epoch timestamp of the last received position message.
        last_moved_pt: Coordinate anchor where displacement last exceeded noise floor.
        last_moved_time: Epoch timestamp when the train was verified to have displaced.
        station_dwell_start: Epoch timestamp when station dwell began (if dwelling).
        stations: Available railway station nodes.
        tunnels: Available railway tunnel infrastructure features.
        now: Reference timestamp (defaults to time.time()).
        telemetry_drop_threshold_sec: Silence threshold for open-line DROPPED classification.
        telemetry_stale_threshold_sec: Silence threshold for STALE warning (30s).
        sensor_freeze_threshold_sec: Static duration threshold for FROZEN classification (60s).
        sensor_freeze_min_speed_kmh: Minimum speed required for FROZEN qualification (5.0 km/h).
        sensor_freeze_max_packet_age_sec: Maximum packet age for FROZEN qualification (15.0s).
        station_dwell_radius_m: Distance threshold for DWELL classification (350m).
        terminal_dwell_radius_m: Expanded threshold for terminal platforms/sidings (600m).
        displacement_epsilon_m: GNSS multipath noise floor threshold (10m).

    Returns:
        Tuple of (Assessment, updated_last_moved_pt, updated_last_moved_time,
        updated_station_dwell_start).
    """
    ref_now = time.time() if now is None else now
    spd = max(0.0, float(current_speed)) if current_speed is not None else 0.0
    elapsed = max(0.0, ref_now - last_updated)

    # 1. Geodesic Mountain Tunnel Transit Check
    tun_assess = _evaluate_tunnel_health(
        point=point,
        spd=spd,
        elapsed=elapsed,
        last_moved_time=last_moved_time,
        ref_now=ref_now,
        tunnels=tunnels,
        telemetry_stale_threshold_sec=telemetry_stale_threshold_sec,
    )
    if tun_assess is not None:
        return tun_assess, last_moved_pt, last_moved_time, station_dwell_start

    # 2. Station Siding & Terminal Platform Dwell Preemption Check
    nearest_stn, stn_dist = _resolve_station_candidate(
        point=point,
        stations=stations,
        station_dwell_radius_m=station_dwell_radius_m,
        terminal_dwell_radius_m=terminal_dwell_radius_m,
    )

    is_dwelling = nearest_stn is not None and (
        spd <= 5.0 or station_dwell_start is not None
    )
    if is_dwelling and elapsed >= telemetry_drop_threshold_sec:
        assessment, new_dwell_start = _build_dwell_assessment(
            nearest_stn=nearest_stn,
            stn_dist=stn_dist,
            elapsed=elapsed,
            spd=spd,
            ref_now=ref_now,
            last_moved_time=last_moved_time,
            station_dwell_start=station_dwell_start,
        )
        return assessment, last_moved_pt, last_moved_time, new_dwell_start

    # 3. Open Line Complete Telemetry Drop Check
    if elapsed >= telemetry_drop_threshold_sec:
        mins = int(elapsed // 60)
        secs = int(elapsed % 60)
        age_label = f"{mins}m {secs}s" if mins > 0 else f"{int(elapsed)}s"
        assessment = SensorHealthAssessment(
            state=SensorHealthState.DROPPED,
            elapsed_sec=elapsed,
            static_duration_sec=max(0.0, ref_now - last_moved_time),
            displacement_m=0.0,
            current_speed_kmh=spd,
            nearest_station=None,
            station_distance_m=None,
            dwell_duration_sec=0.0,
            is_alert=True,
            short_code="DRP",
            description=f"TELEMETRY DROPPED ({age_label} silent)",
        )
        return assessment, last_moved_pt, last_moved_time, station_dwell_start

    # 4. Kinematic Displacement & Anchor Update (with FROZEN hysteresis)
    effective_disp_threshold = (
        max(displacement_epsilon_m, freeze_clear_displacement_m)
        if previous_state == SensorHealthState.FROZEN
        else displacement_epsilon_m
    )
    if last_moved_pt is None:
        new_anchor_pt = point
        new_anchor_time = ref_now
        disp_m = 0.0
    else:
        disp_m = haversine_distance_km(point, last_moved_pt) * 1000.0
        if disp_m > effective_disp_threshold:
            new_anchor_pt = point
            new_anchor_time = ref_now
        else:
            new_anchor_pt = last_moved_pt
            new_anchor_time = last_moved_time

    static_dur = max(0.0, ref_now - new_anchor_time)

    # 5. Dynamic Health Classification (Moving vs Stationary)
    if spd >= 1.0:
        # Moving train: clear any active station dwell
        new_dwell_start = None

        if (
            spd >= sensor_freeze_min_speed_kmh
            and disp_m <= effective_disp_threshold
            and static_dur >= sensor_freeze_threshold_sec
        ):
            # Candidate for sensor freeze: speed >= min_speed, coordinates static
            if elapsed <= sensor_freeze_max_packet_age_sec:
                # Genuine Sensor Freeze: Positive speed reported with fresh packets, but coordinates static
                assessment = SensorHealthAssessment(
                    state=SensorHealthState.FROZEN,
                    elapsed_sec=elapsed,
                    static_duration_sec=static_dur,
                    displacement_m=disp_m,
                    current_speed_kmh=spd,
                    nearest_station=None,
                    station_distance_m=None,
                    dwell_duration_sec=0.0,
                    is_alert=True,
                    short_code="FRZ",
                    description=f"FROZEN ({int(static_dur)}s static, {spd:.0f} km/h)",
                )
            elif elapsed > telemetry_stale_threshold_sec:
                # Delayed packet delivery while in motion (not a hardware sensor failure)
                assessment = SensorHealthAssessment(
                    state=SensorHealthState.STALE,
                    elapsed_sec=elapsed,
                    static_duration_sec=static_dur,
                    displacement_m=disp_m,
                    current_speed_kmh=spd,
                    nearest_station=None,
                    station_distance_m=None,
                    dwell_duration_sec=0.0,
                    is_alert=False,
                    short_code="STL",
                    description=f"STALE ({int(elapsed)}s delay)",
                )
            else:
                # Minor packet delay or inter-packet jitter within stale window
                assessment = SensorHealthAssessment(
                    state=SensorHealthState.NORMAL_MOTION,
                    elapsed_sec=elapsed,
                    static_duration_sec=static_dur,
                    displacement_m=disp_m,
                    current_speed_kmh=spd,
                    nearest_station=None,
                    station_distance_m=None,
                    dwell_duration_sec=0.0,
                    is_alert=False,
                    short_code="RUN",
                    description=f"Normal Motion ({spd:.0f} km/h)",
                )
        elif elapsed > telemetry_stale_threshold_sec:
            # Delayed packet delivery while in motion
            assessment = SensorHealthAssessment(
                state=SensorHealthState.STALE,
                elapsed_sec=elapsed,
                static_duration_sec=static_dur,
                displacement_m=disp_m,
                current_speed_kmh=spd,
                nearest_station=None,
                station_distance_m=None,
                dwell_duration_sec=0.0,
                is_alert=False,
                short_code="STL",
                description=f"STALE ({int(elapsed)}s delay)",
            )
        else:
            # Normal motion
            assessment = SensorHealthAssessment(
                state=SensorHealthState.NORMAL_MOTION,
                elapsed_sec=elapsed,
                static_duration_sec=static_dur,
                displacement_m=disp_m,
                current_speed_kmh=spd,
                nearest_station=None,
                station_distance_m=None,
                dwell_duration_sec=0.0,
                is_alert=False,
                short_code="RUN",
                description=f"Normal Motion ({spd:.0f} km/h)",
            )
    else:
        # Stationary train (speed < 1.0 km/h)
        if nearest_stn is not None and stn_dist is not None:
            # Authorized station dwell
            new_dwell_start = (
                station_dwell_start if station_dwell_start is not None else ref_now
            )
            dwell_sec = max(0.0, ref_now - new_dwell_start)
            stn_name = getattr(
                nearest_stn,
                "name_en",
                getattr(nearest_stn, "name_el", getattr(nearest_stn, "id", "Station")),
            )
            if elapsed > telemetry_stale_threshold_sec:
                assessment = SensorHealthAssessment(
                    state=SensorHealthState.STALE,
                    elapsed_sec=elapsed,
                    static_duration_sec=static_dur,
                    displacement_m=disp_m,
                    current_speed_kmh=spd,
                    nearest_station=stn_name,
                    station_distance_m=stn_dist,
                    dwell_duration_sec=dwell_sec,
                    is_alert=False,
                    short_code="STL",
                    description=f"STATION DWELL [STALE] ({stn_name}, {int(dwell_sec)}s)",
                )
            else:
                assessment = SensorHealthAssessment(
                    state=SensorHealthState.STATION_DWELL,
                    elapsed_sec=elapsed,
                    static_duration_sec=static_dur,
                    displacement_m=disp_m,
                    current_speed_kmh=spd,
                    nearest_station=stn_name,
                    station_distance_m=stn_dist,
                    dwell_duration_sec=dwell_sec,
                    is_alert=False,
                    short_code="DWL",
                    description=f"STATION DWELL ({stn_name}, {int(dwell_sec)}s)",
                )
        else:
            # Signal halt / open-line wait outside station
            new_dwell_start = None
            if elapsed > telemetry_stale_threshold_sec:
                assessment = SensorHealthAssessment(
                    state=SensorHealthState.STALE,
                    elapsed_sec=elapsed,
                    static_duration_sec=static_dur,
                    displacement_m=disp_m,
                    current_speed_kmh=spd,
                    nearest_station=None,
                    station_distance_m=None,
                    dwell_duration_sec=0.0,
                    is_alert=False,
                    short_code="STL",
                    description=f"SIGNAL HALT [STALE] ({int(elapsed)}s delay)",
                )
            else:
                assessment = SensorHealthAssessment(
                    state=SensorHealthState.SIGNAL_HALT,
                    elapsed_sec=elapsed,
                    static_duration_sec=static_dur,
                    displacement_m=disp_m,
                    current_speed_kmh=spd,
                    nearest_station=None,
                    station_distance_m=None,
                    dwell_duration_sec=0.0,
                    is_alert=False,
                    short_code="HLT",
                    description="SIGNAL HALT [Open Track]",
                )

    return assessment, new_anchor_pt, new_anchor_time, new_dwell_start


