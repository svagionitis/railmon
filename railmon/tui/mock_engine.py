"""Offline Mock Telemetry Simulator & Railway Network Topology Engine.

Provides topology loaders for Greek railway stations and tracks, geodesic
kinematics models (Haversine distance, forward bearing, polyline interpolation),
and a multi-train simulation engine generating continuous TrainPosition telemetry.
"""

import random
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Generator, List, Optional, Sequence, Tuple

from railmon.domain.models import TrainPosition
from railmon.safety.speed import (
    CorridorSpeedRule,
    SlowOrder,
    load_slow_orders,
    load_speed_limits,
    parse_speed_limits_json,
)
from railmon.topology.geometry import (
    DEFAULT_SNAP_THRESHOLD_M,
    EARTH_RADIUS_M,
    GeoPoint,
    StationNode,
    TrackPolyline,
    build_station_index,
    calculate_bearing,
    haversine_distance,
    normalize_station_key,
    project_point_to_segment,
    snap_to_track_network,
)
from railmon.topology.infrastructure import (
    InfrastructureFeature,
    parse_infrastructure_geojson,
)
from railmon.topology.loader import (
    DATA_DIR,
    DEFAULT_INFRASTRUCTURE_FILE,
    DEFAULT_SPEED_LIMITS_FILE,
    DEFAULT_STATIONS_FILE,
    DEFAULT_TRACKS_FILE,
    load_infrastructure,
    load_stations,
    load_tracks,
    resolve_station_for_cli,
)


def generate_mock_station_board(
    station: StationNode,
    is_arrivals: bool = False,
    limit: int = 15,
) -> List[Dict[str, Any]]:
    """Synthesize realistic scheduled departures or arrivals for offline demonstration.

    Args:
        station: Target StationNode.
        is_arrivals: True for arrival board, False for departure board.
        limit: Maximum records to return.

    Returns:
        List of departure/arrival dictionary records.
    """
    sid = station.id.upper()
    now_hour = 14
    now_min = 25

    # Realistic timetable template definitions per station hub/corridor
    templates: List[Dict[str, Any]] = []

    if sid in ("ATH", "PIR", "SKA", "SKG", "LAR", "LIA", "DOM", "KAI", "PAL", "PLA"):
        # Mainline PATHE stations
        templates.extend([
            {
                "trainNumber": "IC52",
                "serviceType": "Intercity",
                "offset_min": 7,
                "origin": {"id": "ATH", "nameGreek": "Αθήνα", "nameEnglish": "Athens"},
                "destination": {"id": "SKG", "nameGreek": "Θεσσαλονίκη", "nameEnglish": "Thessaloniki"},
                "platform": "1",
                "delayMinutes": 0,
                "status": "ON_TIME",
            },
            {
                "trainNumber": "1597",
                "serviceType": "Suburban",
                "offset_min": 20,
                "origin": {"id": "ATH", "nameGreek": "Αθήνα", "nameEnglish": "Athens"},
                "destination": {"id": "CHA", "nameGreek": "Χαλκίδα", "nameEnglish": "Chalkida"},
                "platform": "3",
                "delayMinutes": 8,
                "status": "DELAYED",
            },
            {
                "trainNumber": "2236",
                "serviceType": "Suburban",
                "offset_min": 40,
                "origin": {"id": "ANO", "nameGreek": "Άνω Λιόσια", "nameEnglish": "Ano Liosia"},
                "destination": {"id": "AIA", "nameGreek": "Αεροδρόμιο", "nameEnglish": "Athens Airport"},
                "platform": "2",
                "delayMinutes": 0,
                "status": "ON_TIME",
            },
            {
                "trainNumber": "IC54",
                "serviceType": "Intercity",
                "offset_min": 57,
                "origin": {"id": "ATH", "nameGreek": "Αθήνα", "nameEnglish": "Athens"},
                "destination": {"id": "KAL", "nameGreek": "Καλαμπάκα", "nameEnglish": "Kalambaka"},
                "platform": "1",
                "delayMinutes": 0,
                "status": "ON_TIME",
            },
            {
                "trainNumber": "1314",
                "serviceType": "Suburban",
                "offset_min": 70,
                "origin": {"id": "PIR", "nameGreek": "Πειραιάς", "nameEnglish": "Piraeus"},
                "destination": {"id": "KIA", "nameGreek": "Κιάτο", "nameEnglish": "Kiato"},
                "platform": "4",
                "delayMinutes": 0,
                "status": "ON_TIME",
            },
            {
                "trainNumber": "IC56",
                "serviceType": "Intercity",
                "offset_min": 95,
                "origin": {"id": "ATH", "nameGreek": "Αθήνα", "nameEnglish": "Athens"},
                "destination": {"id": "SKG", "nameGreek": "Θεσσαλονίκη", "nameEnglish": "Thessaloniki"},
                "platform": "1",
                "delayMinutes": 0,
                "status": "BOARDING",
            },
            {
                "trainNumber": "2240",
                "serviceType": "Suburban",
                "offset_min": 110,
                "origin": {"id": "PIR", "nameGreek": "Πειραιάς", "nameEnglish": "Piraeus"},
                "destination": {"id": "AIA", "nameGreek": "Αεροδρόμιο", "nameEnglish": "Athens Airport"},
                "platform": "2",
                "delayMinutes": 2,
                "status": "ON_TIME",
            },
            {
                "trainNumber": "1599",
                "serviceType": "Suburban",
                "offset_min": 140,
                "origin": {"id": "ATH", "nameGreek": "Αθήνα", "nameEnglish": "Athens"},
                "destination": {"id": "CHA", "nameGreek": "Χαλκίδα", "nameEnglish": "Chalkida"},
                "platform": "3",
                "delayMinutes": 4,
                "status": "DELAYED",
            },
        ])
    else:
        # Generic corridor stations
        templates.extend([
            {
                "trainNumber": "1302",
                "serviceType": "Regional",
                "offset_min": 15,
                "origin": {"id": station.id, "nameGreek": station.name_el, "nameEnglish": station.name_en},
                "destination": {"id": "ATH", "nameGreek": "Αθήνα", "nameEnglish": "Athens"},
                "platform": "1",
                "delayMinutes": 0,
                "status": "ON_TIME",
            },
            {
                "trainNumber": "1305",
                "serviceType": "Regional",
                "offset_min": 45,
                "origin": {"id": "ATH", "nameGreek": "Αθήνα", "nameEnglish": "Athens"},
                "destination": {"id": station.id, "nameGreek": station.name_el, "nameEnglish": station.name_en},
                "platform": "2",
                "delayMinutes": 5,
                "status": "DELAYED",
            },
            {
                "trainNumber": "2308",
                "serviceType": "Suburban",
                "offset_min": 75,
                "origin": {"id": station.id, "nameGreek": station.name_el, "nameEnglish": station.name_en},
                "destination": {"id": "SKG", "nameGreek": "Θεσσαλονίκη", "nameEnglish": "Thessaloniki"},
                "platform": "1",
                "delayMinutes": 0,
                "status": "ON_TIME",
            },
        ])

    results: List[Dict[str, Any]] = []
    for tmpl in templates[:limit]:
        total_min = now_hour * 60 + now_min + tmpl["offset_min"]
        sched_h = (total_min // 60) % 24
        sched_m = total_min % 60
        sched_str = f"{sched_h:02d}:{sched_m:02d}"

        delay = tmpl["delayMinutes"]
        est_min = total_min + delay
        est_h = (est_min // 60) % 24
        est_m = est_min % 60
        est_str = f"{est_h:02d}:{est_m:02d}"

        # If departures and origin == station, or if arrivals and destination == station, adapt appropriately
        orig = tmpl["origin"]
        dest = tmpl["destination"]
        if is_arrivals and orig["id"] == station.id:
            orig, dest = dest, orig
        elif not is_arrivals and dest["id"] == station.id:
            orig, dest = dest, orig

        results.append({
            "trainNumber": tmpl["trainNumber"],
            "serviceType": tmpl["serviceType"],
            "scheduledTime": sched_str,
            "estimatedTime": est_str,
            "origin": orig,
            "destination": dest,
            "platform": tmpl["platform"],
            "delayMinutes": delay,
            "status": tmpl["status"],
        })

    return results


# -----------------------------------------------------------------------------
# Train Timetable & Intermediate Stop Synthesis (F-6.2)
# -----------------------------------------------------------------------------

ACTIVE_MOCK_TRAIN_NUMBERS: Tuple[str, ...] = (
    "IC 50",
    "IC 51",
    "IC 52",
    "IC 53",
    "IC 54",
    "IC 56",
    "1597",
    "1314",
    "2232",
    "2236",
    "1731",
    "884",
    "80512",
)


def get_active_mock_train_numbers() -> List[str]:
    """Return all active commercial train numbers recognized by the mock engine."""
    return list(ACTIVE_MOCK_TRAIN_NUMBERS)


def _resolve_mock_station_sequence(
    clean_num: str,
    stations: Dict[str, StationNode],
) -> Tuple[List[StationNode], str, str, str, str]:
    """Resolve station sequence, train type, service type, origin and destination names."""
    norm = clean_num.replace(" ", "").upper()

    # 1. Proastiakos Chalkida (Athens -> Chalkida)
    if norm.startswith("15") or norm.startswith("13") or "CHAL" in norm:
        stn_ids = ["ATH", "SKA", "AFI", "SFE", "AVL", "INO", "OIN", "CHAL"]
        seq = [stations[sid] for sid in stn_ids if sid in stations]
        return seq, "Proastiakos", "Προαστιακός", "Athens", "Chalkida"

    # 2. Proastiakos Airport - Kiato
    if norm.startswith("22") or norm.startswith("12") or "AIA" in norm:
        stn_ids = ["AIA", "KOR", "KAN", "PAL_SUB", "DPL", "KIF", "NER", "IRA", "SKA", "ALI", "ASP", "MAG", "MEG", "ATH_TH", "COR", "KIA"]
        seq = [stations[sid] for sid in stn_ids if sid in stations]
        return seq, "Proastiakos", "Προαστιακός", "Airport", "Kiato"

    # 3. Thessaly Regional
    if norm in ("1731", "VOL"):
        stn_ids = ["LAR", "VEL", "VOL"]
        seq = [stations[sid] for sid in stn_ids if sid in stations]
        return seq, "Regional", "Περιφερειακό", "Larissa", "Volos"

    # 4. Southbound Intercity (Thessaloniki -> Athens)
    if norm in ("IC51", "IC53", "IC55", "51", "53", "55"):
        stn_ids = ["SKG", "PLA", "KAT", "LAR", "PAL", "DOM", "LIA", "TIT", "LEV", "THI", "SKA", "ATH"]
        seq = [stations[sid] for sid in stn_ids if sid in stations]
        return seq, "IC", "Επιβατικά", "Thessaloniki", "Athens"

    # 5. Default: Northbound Intercity (Athens -> Thessaloniki)
    stn_ids = ["ATH", "SKA", "THI", "LEV", "TIT", "LIA", "DOM", "PAL", "LAR", "KAT", "PLA", "SKG"]
    seq = [stations[sid] for sid in stn_ids if sid in stations]
    t_type = "Freight" if norm.startswith("80") else "IC"
    s_type = "Εμπορικά" if norm.startswith("80") else "Επιβατικά"
    return seq, t_type, s_type, "Athens", "Thessaloniki"


def _build_mock_stop_entry(
    idx: int,
    total_stops: int,
    stn: StationNode,
    clean_num: str,
    base_hour: int,
    base_min: int,
    step_min: int,
    dwell_min: int,
    current_idx: int,
    delay_min: int,
) -> Dict[str, Any]:
    """Construct a single synthesized timetable stop dictionary."""
    sched_arr_total = base_min + idx * step_min
    sched_dep_total = sched_arr_total + dwell_min

    arr_h = (base_hour + (sched_arr_total // 60)) % 24
    arr_m = sched_arr_total % 60
    dep_h = (base_hour + (sched_dep_total // 60)) % 24
    dep_m = sched_dep_total % 60

    sched_arr_str = None if idx == 0 else f"{arr_h:02d}:{arr_m:02d}"
    sched_dep_str = None if idx == total_stops - 1 else f"{dep_h:02d}:{dep_m:02d}"

    is_passed = idx < current_idx
    is_current = idx == current_idx

    if is_passed:
        status = "DEPARTED"
        act_arr_total = sched_arr_total + delay_min
        act_dep_total = sched_dep_total + delay_min
        act_arr_h = (base_hour + (act_arr_total // 60)) % 24
        act_arr_m = act_arr_total % 60
        act_dep_h = (base_hour + (act_dep_total // 60)) % 24
        act_dep_m = act_dep_total % 60
        act_arr_str = None if idx == 0 else f"{act_arr_h:02d}:{act_arr_m:02d}"
        act_dep_str = None if idx == total_stops - 1 else f"{act_dep_h:02d}:{act_dep_m:02d}"
        stop_delay = delay_min
    elif is_current:
        status = "APPROACH"
        act_arr_total = sched_arr_total + delay_min
        act_arr_h = (base_hour + (act_arr_total // 60)) % 24
        act_arr_m = act_arr_total % 60
        act_arr_str = f"{act_arr_h:02d}:{act_arr_m:02d}"
        act_dep_str = None
        stop_delay = delay_min
    else:
        status = "SCHEDULED"
        act_arr_str = None
        act_dep_str = None
        stop_delay = 0

    plat_num = str(((idx + hash(clean_num)) % 4) + 1)
    return {
        "stopSequence": idx + 1,
        "stationId": stn.id,
        "stationNameGreek": stn.name_el,
        "stationNameEnglish": stn.name_en,
        "scheduledArrival": sched_arr_str,
        "actualArrival": act_arr_str,
        "scheduledDeparture": sched_dep_str,
        "actualDeparture": act_dep_str,
        "platform": plat_num,
        "delayMinutes": stop_delay,
        "status": status,
        "is_passed": is_passed,
        "is_current": is_current,
    }


def generate_mock_train_schedule(
    train_number: str,
    stations: Optional[Dict[str, StationNode]] = None,
    trains: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    """Synthesize a complete timetable itinerary and intermediate stops for a train.

    Args:
        train_number: Commercial train number (e.g. '1597', 'IC52', 'IC 52').
        stations: Optional dictionary mapping station ID to StationNode. Loaded if None.
        trains: Optional list of active SimulatedTrain instances.

    Returns:
        Structured timetable dictionary matching /api/public/train-schedules schema.
    """
    if stations is None:
        stations = load_stations()

    clean_num = train_number.strip().upper()
    seq, train_type, service_type, orig_name, dest_name = _resolve_mock_station_sequence(clean_num, stations)

    if not seq:
        # Fallback to default hub stations
        seq = [s for s in stations.values() if s.is_hub][:8]

    # Inspect if matching simulated train exists in active fleet
    active_train: Optional[SimulatedTrain] = None
    if trains is not None:
        for t in trains:
            if t.train_number.replace(" ", "").upper() == clean_num.replace(" ", ""):
                active_train = t
                break

    delay_min = active_train.delay_minutes if active_train else (7 if "52" in clean_num else 0)
    next_stn_name = active_train.next_station_name if active_train else None

    # Base schedule timeline: 14:00 base anchor
    base_hour = 14
    base_min = 28 if "1597" in clean_num else 15
    dwell_min = 2

    # Determine split point for passed vs current vs upcoming stops
    current_idx = 1
    if next_stn_name:
        for idx, stn in enumerate(seq):
            if next_stn_name in stn.name_el or next_stn_name in stn.name_en:
                current_idx = idx
                break
    else:
        # Default ~25-30% progression
        current_idx = max(1, min(len(seq) - 1, len(seq) // 3))

    step_min = 18 if train_type in ("IC", "Freight") else 7
    stops: List[Dict[str, Any]] = [
        _build_mock_stop_entry(
            i,
            len(seq),
            stn,
            clean_num,
            base_hour,
            base_min,
            step_min,
            dwell_min,
            current_idx,
            delay_min,
        )
        for i, stn in enumerate(seq)
    ]

    origin_stn = seq[0]
    dest_stn = seq[-1]

    return {
        "scheduleId": f"sch-mock-{clean_num}",
        "trainNumber": clean_num,
        "trainType": train_type,
        "serviceType": service_type,
        "origin": {
            "id": origin_stn.id,
            "nameGreek": origin_stn.name_el,
            "nameEnglish": origin_stn.name_en,
        },
        "destination": {
            "id": dest_stn.id,
            "nameGreek": dest_stn.name_el,
            "nameEnglish": dest_stn.name_en,
        },
        "corridor": origin_stn.corridor,
        "delayMinutes": delay_min,
        "stops": stops,
    }


class TrainMotionState(Enum):
    """Kinematic state of a simulated train."""

    RUNNING = "RUNNING"
    DECELERATING = "DECELERATING"
    STOPPED = "STOPPED"
    ACCELERATING = "ACCELERATING"
    TERMINAL_DWELL = "TERMINAL_DWELL"


@dataclass
class SimulatedTrain:
    """Configuration and dynamic kinematic state for a simulated train.

    Attributes:
        id: Unique train identifier.
        train_number: Commercial train number (e.g. 'IC 50', '1597').
        locomotive_number: Locomotive identifier (e.g. '120010').
        train_type: Type of train ('IC', 'Proastiakos', 'Regional', 'Freight').
        service_type: Service category.
        origin: Departure station name.
        destination: Arrival station name.
        corridor: Corridor identifier.
        track: TrackPolyline instance representing the traversed route.
        cruise_speed_kmh: Target cruising speed in km/h.
        acceleration_mps2: Acceleration rate in m/s².
        deceleration_mps2: Braking deceleration rate in m/s² (positive number).
        dwell_duration_sec: Normal station stop dwell time in seconds.
        terminal_dwell_sec: Terminal turnaround dwell time in seconds.
    """

    id: str
    train_number: str
    locomotive_number: str
    train_type: str
    service_type: str
    origin: str
    destination: str
    corridor: str
    track: TrackPolyline
    cruise_speed_kmh: float
    acceleration_mps2: float = 0.5
    deceleration_mps2: float = 0.6
    dwell_duration_sec: float = 40.0
    terminal_dwell_sec: float = 120.0

    # Dynamic mutable kinematic state
    current_distance_m: float = 0.0
    current_speed_kmh: float = 0.0
    direction: int = 1  # 1: forward along track points, -1: reverse
    motion_state: TrainMotionState = TrainMotionState.RUNNING
    dwell_timer_sec: float = 0.0
    delay_minutes: int = 0
    next_station_name: str = ""
    is_telemetry_dropped: bool = False
    is_sensor_frozen: bool = False
    _time_since_delay_update: float = field(default=0.0, init=False, repr=False)
    _initial_distance_m: float = field(default=0.0, init=False, repr=False)
    _initial_direction: int = field(default=1, init=False, repr=False)
    _frozen_coords: Optional[Tuple[float, float]] = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._initial_distance_m = self.current_distance_m
        self._initial_direction = self.direction
        if self.motion_state == TrainMotionState.RUNNING and self.current_speed_kmh <= 0.0:
            self.current_speed_kmh = self.cruise_speed_kmh

    def reset(self) -> None:
        """Reset train to initial starting position and state."""
        self.current_distance_m = self._initial_distance_m
        self.direction = self._initial_direction
        self.motion_state = TrainMotionState.RUNNING
        self.current_speed_kmh = self.cruise_speed_kmh
        self.dwell_timer_sec = 0.0
        self._time_since_delay_update = 0.0

    def step(self, dt_sec: float) -> TrainPosition:
        """Advance train kinematics by dt_sec and return a domain TrainPosition."""
        if dt_sec <= 0.0:
            dt_sec = 0.001

        # Periodic delay drift
        self._time_since_delay_update += dt_sec
        if self._time_since_delay_update >= 120.0:
            self._time_since_delay_update = 0.0
            drift = random.choice([-1, 0, 0, 0, 1])
            self.delay_minutes = max(0, min(60, self.delay_minutes + drift))

        # State machine processing
        if self.motion_state in (TrainMotionState.STOPPED, TrainMotionState.TERMINAL_DWELL):
            self.current_speed_kmh = 0.0
            self.dwell_timer_sec -= dt_sec
            if self.dwell_timer_sec <= 0.0:
                self.dwell_timer_sec = 0.0
                if self.motion_state == TrainMotionState.TERMINAL_DWELL:
                    # Reverse direction and swap origin/destination
                    self.direction = -self.direction
                    self.origin, self.destination = self.destination, self.origin
                self.motion_state = TrainMotionState.ACCELERATING

        elif self.motion_state == TrainMotionState.ACCELERATING:
            # Acceleration step
            acc_kmh_per_s = self.acceleration_mps2 * 3.6
            self.current_speed_kmh = min(
                self.cruise_speed_kmh, self.current_speed_kmh + acc_kmh_per_s * dt_sec
            )
            dist_delta = (self.current_speed_kmh / 3.6) * dt_sec * self.direction
            self.current_distance_m += dist_delta
            if self.current_speed_kmh >= self.cruise_speed_kmh:
                self.motion_state = TrainMotionState.RUNNING

        elif self.motion_state == TrainMotionState.RUNNING:
            self.current_speed_kmh = self.cruise_speed_kmh
            dist_delta = (self.current_speed_kmh / 3.6) * dt_sec * self.direction
            self.current_distance_m += dist_delta

            # Check distance to terminus for braking initiation
            brake_dist = ((self.cruise_speed_kmh / 3.6) ** 2) / (2.0 * self.deceleration_mps2)
            if self.direction == 1:
                dist_to_end = self.track.total_length_m - self.current_distance_m
                if dist_to_end <= brake_dist:
                    self.motion_state = TrainMotionState.DECELERATING
            else:
                dist_to_start = self.current_distance_m
                if dist_to_start <= brake_dist:
                    self.motion_state = TrainMotionState.DECELERATING

        elif self.motion_state == TrainMotionState.DECELERATING:
            dec_kmh_per_s = self.deceleration_mps2 * 3.6
            self.current_speed_kmh = max(0.0, self.current_speed_kmh - dec_kmh_per_s * dt_sec)
            dist_delta = (self.current_speed_kmh / 3.6) * dt_sec * self.direction
            self.current_distance_m += dist_delta

            if self.current_speed_kmh <= 0.0:
                self.current_speed_kmh = 0.0
                # Check if reached terminal end
                at_end = (self.direction == 1 and self.current_distance_m >= self.track.total_length_m - 50.0) or (
                    self.direction == -1 and self.current_distance_m <= 50.0
                )
                if at_end:
                    self.motion_state = TrainMotionState.TERMINAL_DWELL
                    self.dwell_timer_sec = self.terminal_dwell_sec
                else:
                    self.motion_state = TrainMotionState.STOPPED
                    self.dwell_timer_sec = self.dwell_duration_sec

        # Clamp distance within polyline bounds
        self.current_distance_m = max(0.0, min(self.track.total_length_m, self.current_distance_m))

        # Position and heading calculation
        point, track_heading = self.track.interpolate_at_distance(self.current_distance_m)

        # When moving in reverse direction along polyline, course heading is flipped 180°
        course = (track_heading + 180.0) % 360.0 if self.direction == -1 else track_heading

        # Chainage and distance to destination
        total_len = self.track.total_length_m
        if self.direction == 1:
            dist_to_dest = max(0.0, total_len - self.current_distance_m)
            progress = self.current_distance_m / total_len if total_len > 0 else 0.0
        else:
            dist_to_dest = max(0.0, self.current_distance_m)
            progress = (total_len - self.current_distance_m) / total_len if total_len > 0 else 0.0

        progress = min(1.0, max(0.0, progress))
        status = "Στάση" if self.current_speed_kmh < 5.0 else "Κανονική"
        iso_timestamp = datetime.now(timezone.utc).isoformat()

        return TrainPosition(
            id=self.id,
            train_number=self.train_number,
            locomotive_number=self.locomotive_number,
            name=f"{self.train_type} {self.train_number}",
            train_type=self.train_type,
            service_type=self.service_type,
            status=status,
            origin=self.origin,
            destination=self.destination,
            next_station=self.next_station_name or self.destination,
            speed=round(self.current_speed_kmh, 1),
            course=round(course, 1),
            track_heading=round(course, 1),
            lat=point.lat,
            lng=point.lng,
            altitude=None,
            delay=self.delay_minutes,
            progress=round(progress, 3),
            chainage_m=int(self.current_distance_m),
            corridor=self.corridor,
            distance_to_destination_m=int(dist_to_dest),
            timestamp=iso_timestamp,
            schedule_id=f"sched-{self.id}",
        )


class MockTelemetryEngine:
    """Offline telemetry engine generating realistic synthetic Greek railway movements.

    Serves as an offline simulator during development, demonstrations, or when
    the upstream live SSE stream is unreachable.
    """

    def __init__(
        self,
        stations_path: Optional[str] = None,
        tracks_path: Optional[str] = None,
        time_scale: float = 1.0,
    ) -> None:
        """Initialize mock engine, load topology datasets, and spawn standard train roster."""
        self.stations: Dict[str, StationNode] = load_stations(stations_path)
        self.tracks: Dict[str, TrackPolyline] = load_tracks(tracks_path)
        self.time_scale = max(0.1, time_scale)
        self.trains: List[SimulatedTrain] = self._init_train_roster()

    def _init_train_roster(self) -> List[SimulatedTrain]:
        """Instantiate preconfigured train fleet across main Greek corridors."""
        pathe = self.tracks.get("pathe-mainline")
        pro_kiato = self.tracks.get("proastiakos-airport-kiato")
        pro_chal = self.tracks.get("proastiakos-chalkida")
        ido = self.tracks.get("thessaloniki-idomeni")
        thess_kal = self.tracks.get("thessaly-kalambaka")
        thess_vol = self.tracks.get("thessaly-volos")

        trains = []

        if pathe:
            # IC 50: Northbound Athens -> Thessaloniki
            t_ic50 = SimulatedTrain(
                id="mock-ic-50",
                train_number="IC 50",
                locomotive_number="120005",
                train_type="IC",
                service_type="Επιβατικά",
                origin="Αθήνα",
                destination="Θεσσαλονίκη",
                corridor="PATHE",
                track=pathe,
                cruise_speed_kmh=150.0,
                acceleration_mps2=0.45,
                deceleration_mps2=0.60,
                dwell_duration_sec=60.0,
                current_distance_m=pathe.total_length_m * 0.15,  # Past SKA
                direction=1,
                delay_minutes=2,
                next_station_name="Θήβα",
            )
            trains.append(t_ic50)

            # IC 51: Southbound Thessaloniki -> Athens
            t_ic51 = SimulatedTrain(
                id="mock-ic-51",
                train_number="IC 51",
                locomotive_number="120012",
                train_type="IC",
                service_type="Επιβατικά",
                origin="Θεσσαλονίκη",
                destination="Αθήνα",
                corridor="PATHE",
                track=pathe,
                cruise_speed_kmh=155.0,
                acceleration_mps2=0.45,
                deceleration_mps2=0.60,
                dwell_duration_sec=60.0,
                current_distance_m=pathe.total_length_m * 0.75,  # South of Larissa
                direction=-1,
                delay_minutes=0,
                next_station_name="Λάρισα",
            )
            trains.append(t_ic51)

            # IC 52: Northbound Athens -> Thessaloniki
            t_ic52 = SimulatedTrain(
                id="mock-ic-52",
                train_number="IC 52",
                locomotive_number="120018",
                train_type="IC",
                service_type="Επιβατικά",
                origin="Αθήνα",
                destination="Θεσσαλονίκη",
                corridor="PATHE",
                track=pathe,
                cruise_speed_kmh=140.0,
                acceleration_mps2=0.45,
                deceleration_mps2=0.60,
                dwell_duration_sec=60.0,
                current_distance_m=pathe.total_length_m * 0.45,  # Near Lianokladi
                direction=1,
                delay_minutes=7,
                next_station_name="Λιανοκλάδι",
            )
            trains.append(t_ic52)

            # IC 53: Southbound Thessaloniki -> Athens
            t_ic53 = SimulatedTrain(
                id="mock-ic-53",
                train_number="IC 53",
                locomotive_number="120023",
                train_type="IC",
                service_type="Επιβατικά",
                origin="Θεσσαλονίκη",
                destination="Αθήνα",
                corridor="PATHE",
                track=pathe,
                cruise_speed_kmh=145.0,
                acceleration_mps2=0.45,
                deceleration_mps2=0.60,
                dwell_duration_sec=60.0,
                current_distance_m=pathe.total_length_m * 0.35,  # Near Domokos
                direction=-1,
                delay_minutes=12,
                next_station_name="Δομοκός",
            )
            trains.append(t_ic53)

            # Freight 80512: Northbound Thiva -> Thessaloniki
            t_frg = SimulatedTrain(
                id="mock-frg-80512",
                train_number="80512",
                locomotive_number="120002",
                train_type="Freight",
                service_type="Εμπορικά",
                origin="Θήβα",
                destination="Θεσσαλονίκη",
                corridor="PATHE",
                track=pathe,
                cruise_speed_kmh=75.0,
                acceleration_mps2=0.20,
                deceleration_mps2=0.35,
                dwell_duration_sec=10.0,
                current_distance_m=pathe.total_length_m * 0.28,
                direction=1,
                delay_minutes=0,
                next_station_name="Λιβαδειά",
            )
            trains.append(t_frg)

        if pro_kiato:
            # Proastiakos 1597: Piraeus -> Kiato
            t_pro1597 = SimulatedTrain(
                id="mock-pro-1597",
                train_number="1597",
                locomotive_number="460105",
                train_type="Proastiakos",
                service_type="Προαστιακός",
                origin="Πειραιάς",
                destination="Κιάτο",
                corridor="PROASTIAKOS",
                track=pro_kiato,
                cruise_speed_kmh=105.0,
                acceleration_mps2=0.65,
                deceleration_mps2=0.75,
                dwell_duration_sec=35.0,
                current_distance_m=pro_kiato.total_length_m * 0.60,  # Near Megara
                direction=1,
                delay_minutes=0,
                next_station_name="Μέγαρα",
            )
            trains.append(t_pro1597)

            # Proastiakos 2232: Airport -> Kiato
            t_pro2232 = SimulatedTrain(
                id="mock-pro-2232",
                train_number="2232",
                locomotive_number="460112",
                train_type="Proastiakos",
                service_type="Προαστιακός",
                origin="Αεροδρόμιο",
                destination="Κιάτο",
                corridor="PROASTIAKOS",
                track=pro_kiato,
                cruise_speed_kmh=110.0,
                acceleration_mps2=0.65,
                deceleration_mps2=0.75,
                dwell_duration_sec=35.0,
                current_distance_m=pro_kiato.total_length_m * 0.30,  # Near SKA
                direction=1,
                delay_minutes=3,
                next_station_name="ΣΚΑ",
            )
            trains.append(t_pro2232)

        if pro_chal:
            # Proastiakos 1314: Athens -> Chalkida
            t_pro1314 = SimulatedTrain(
                id="mock-pro-1314",
                train_number="1314",
                locomotive_number="460120",
                train_type="Proastiakos",
                service_type="Προαστιακός",
                origin="Αθήνα",
                destination="Χαλκίδα",
                corridor="PROASTIAKOS",
                track=pro_chal,
                cruise_speed_kmh=95.0,
                acceleration_mps2=0.60,
                deceleration_mps2=0.70,
                dwell_duration_sec=35.0,
                current_distance_m=pro_chal.total_length_m * 0.40,  # Near Avlona
                direction=1,
                delay_minutes=1,
                next_station_name="Αυλώνας",
            )
            trains.append(t_pro1314)

        if thess_vol:
            # Regional 1731: Larissa -> Volos
            t_reg1731 = SimulatedTrain(
                id="mock-reg-1731",
                train_number="1731",
                locomotive_number="621102",
                train_type="Regional",
                service_type="Επιβατικά",
                origin="Λάρισα",
                destination="Βόλος",
                corridor="THESSALY",
                track=thess_vol,
                cruise_speed_kmh=85.0,
                acceleration_mps2=0.40,
                deceleration_mps2=0.50,
                dwell_duration_sec=45.0,
                current_distance_m=thess_vol.total_length_m * 0.50,
                direction=1,
                delay_minutes=0,
                next_station_name="Βελεστίνο",
            )
            trains.append(t_reg1731)

        if thess_kal:
            # Regional 884: Paleofarsalos -> Kalambaka
            t_reg884 = SimulatedTrain(
                id="mock-reg-884",
                train_number="884",
                locomotive_number="621105",
                train_type="Regional",
                service_type="Επιβατικά",
                origin="Παλαιοφάρσαλος",
                destination="Καλαμπάκα",
                corridor="THESSALY",
                track=thess_kal,
                cruise_speed_kmh=80.0,
                acceleration_mps2=0.40,
                deceleration_mps2=0.50,
                dwell_duration_sec=45.0,
                current_distance_m=thess_kal.total_length_m * 0.35,  # Past Karditsa
                direction=1,
                delay_minutes=4,
                next_station_name="Τρίκαλα",
            )
            trains.append(t_reg884)

        if ido:
            # International 361: Thessaloniki -> Idomeni
            t_int361 = SimulatedTrain(
                id="mock-int-361",
                train_number="361",
                locomotive_number="120025",
                train_type="International",
                service_type="Επιβατικά",
                origin="Θεσσαλονίκη",
                destination="Ειδομένη",
                corridor="NORTHERN",
                track=ido,
                cruise_speed_kmh=90.0,
                acceleration_mps2=0.40,
                deceleration_mps2=0.50,
                dwell_duration_sec=45.0,
                current_distance_m=ido.total_length_m * 0.65,
                direction=1,
                delay_minutes=0,
                next_station_name="Ειδομένη",
            )
            trains.append(t_int361)

        return trains

    def step(self, dt_sec: float) -> List[TrainPosition]:
        """Step simulation by dt_sec wall-clock seconds scaled by time_scale."""
        effective_dt = dt_sec * self.time_scale
        positions = []
        for train in self.trains:
            if getattr(train, "is_telemetry_dropped", False):
                continue
            pos = train.step(effective_dt)
            if getattr(train, "is_sensor_frozen", False):
                if getattr(train, "_frozen_coords", None) is None:
                    train._frozen_coords = (pos.lat, pos.lng)
                pos.lat, pos.lng = train._frozen_coords
            else:
                train._frozen_coords = None
            positions.append(pos)
        return positions

    def simulate_telemetry_drop(self, train_id: str, dropped: bool = True) -> bool:
        """Toggle telemetry drop simulation for designated train."""
        for train in self.trains:
            if train.id == train_id or train.train_number == train_id:
                train.is_telemetry_dropped = dropped
                return True
        return False

    def simulate_sensor_freeze(self, train_id: str, frozen: bool = True) -> bool:
        """Toggle coordinate sensor freeze simulation for designated train."""
        for train in self.trains:
            if train.id == train_id or train.train_number == train_id:
                train.is_sensor_frozen = frozen
                if not frozen:
                    train._frozen_coords = None
                return True
        return False

    def stream_positions(
        self,
        interval_sec: float = 1.0,
        stop_event: Optional[threading.Event] = None,
    ) -> Generator[List[TrainPosition], None, None]:
        """Streaming generator yielding updated TrainPosition batches.

        Drop-in replacement for RailwayGovClient.stream_train_positions().
        """
        while stop_event is None or not stop_event.is_set():
            yield self.step(interval_sec)
            if stop_event is not None:
                if stop_event.wait(timeout=interval_sec):
                    return
            else:
                time.sleep(interval_sec)

    def _build_initial_history_frame(self, now: float, points_per_train: int = 15) -> Any:
        """Build synthetic startup SSEFrame(TRAIN_HISTORY) trailing behind each simulated train."""
        from railmon.domain import SSEEventType, SSEFrame, TrainHistoryPoint

        entries: List[Tuple[str, Tuple[TrainHistoryPoint, ...]]] = []
        for train in self.trains:
            if getattr(train, "is_telemetry_dropped", False):
                continue
            track_len = max(1.0, float(train.track.total_length_m))
            step_m = max(150.0, (train.cruise_speed_kmh / 3.6) * 8.0)
            pts: List[TrainHistoryPoint] = []
            for idx in range(points_per_train, 0, -1):
                back_dist = train.current_distance_m - (train.direction * step_m * idx)
                clamped_dist = max(0.0, min(track_len, back_dist))
                pt, hdg = train.track.interpolate_at_distance(clamped_dist)
                spd_factor = 0.75 + 0.25 * (1.0 - (idx / float(points_per_train + 1)))
                spd_val = round(max(10.0, train.cruise_speed_kmh * spd_factor), 1)
                pts.append(
                    TrainHistoryPoint(
                        lat=pt.lat,
                        lng=pt.lng,
                        timestamp_epoch=now - float(idx),
                        speed=spd_val,
                        course=hdg,
                        track_heading=hdg,
                    )
                )
            if pts:
                entries.append((train.id, tuple(pts)))
        return SSEFrame(
            event_type=SSEEventType.TRAIN_HISTORY,
            history=tuple(entries),
            received_at=now,
        )

    @staticmethod
    def _build_mock_ghost_frame(now: float, tick: int, ghost_delay: int) -> Any:
        """Build synthetic SSEFrame(SCHEDULE_CARDS) representing untracked ghost runs."""
        from railmon.domain import GhostTrain, SSEEventType, SSEFrame

        dep_utc = datetime.fromtimestamp(now - 1800.0, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"
        )
        arr_utc_1 = datetime.fromtimestamp(now + 2100.0, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"
        )
        arr_utc_2 = datetime.fromtimestamp(now + 3300.0, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"
        )
        now_iso = datetime.fromtimestamp(now, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.000Z"
        )
        prog_1 = (0.42 + (tick * 0.004)) % 0.95
        prog_2 = (0.25 + (tick * 0.003)) % 0.95

        ghosts = (
            GhostTrain(
                id="schedule:mock-ghost-1237",
                train_number="1237",
                schedule_id="mock-ghost-1237",
                schedule_number="1237-DEMO-2232",
                name="1237",
                service_type="Suburban",
                category="Προαστιακός",
                origin="Αεροδρόμιο",
                destination="Πειραιάς",
                corridor="PIRAIR",
                scheduled_departure=dep_utc,
                scheduled_arrival=arr_utc_1,
                delay=ghost_delay,
                progress=round(prog_1, 3),
                timestamp=now_iso,
            ),
            GhostTrain(
                id="schedule:mock-ghost-1520",
                train_number="1520",
                schedule_id="mock-ghost-1520",
                schedule_number="1520-DEMO-1915",
                name="1520",
                service_type="Regional",
                category="Επιβατικά",
                origin="Λάρισα",
                destination="Βόλος",
                corridor="THESSALY",
                scheduled_departure=dep_utc,
                scheduled_arrival=arr_utc_2,
                delay=0,
                progress=round(prog_2, 3),
                timestamp=now_iso,
            ),
        )
        return SSEFrame(
            event_type=SSEEventType.SCHEDULE_CARDS,
            ghosts=ghosts,
            received_at=now,
        )

    def stream_events(
        self,
        interval_sec: float = 1.0,
        stop_event: Optional[threading.Event] = None,
    ) -> Generator[Any, None, None]:
        """Multiplexed SSE simulation generator (history, ghosts, positions, delay deltas)."""
        from railmon.domain import DelayUpdate, SSEEventType, SSEFrame

        tick = 0
        ghost_delay = 2
        now = time.time()

        # Upstream emits trainHistory and scheduleCards before/alongside initial positions
        yield self._build_initial_history_frame(now=now)
        yield self._build_mock_ghost_frame(now=now, tick=tick, ghost_delay=ghost_delay)

        while stop_event is None or not stop_event.is_set():
            now = time.time()
            positions = self.step(interval_sec)
            yield SSEFrame(
                event_type=SSEEventType.TRAIN_POSITIONS_UX,
                positions=tuple(positions),
                received_at=now,
            )

            tick += 1
            if tick % 10 == 0:
                yield self._build_mock_ghost_frame(now=now, tick=tick, ghost_delay=ghost_delay)
            if tick % 15 == 0:
                ghost_delay = 4 if ghost_delay <= 2 else 2
                updates: List[DelayUpdate] = [
                    DelayUpdate(
                        train_number="1237",
                        delay=ghost_delay,
                        schedule_id="mock-ghost-1237",
                    )
                ]
                if self.trains:
                    lead = self.trains[0]
                    next_dly = max(0, int(lead.delay_minutes) + (1 if tick % 30 == 15 else -1))
                    lead.delay_minutes = next_dly
                    updates.append(
                        DelayUpdate(
                            train_number=lead.train_number,
                            delay=next_dly,
                            train_id=lead.id,
                        )
                    )
                yield SSEFrame(
                    event_type=SSEEventType.DELAY_UPDATES,
                    delays=tuple(updates),
                    received_at=now,
                )

            if stop_event is not None:
                if stop_event.wait(timeout=interval_sec):
                    return
            else:
                time.sleep(interval_sec)

    def reset(self) -> None:
        """Reset all simulated trains to their initial schedule origins."""
        for train in self.trains:
            train.reset()

    def set_time_scale(self, scale: float) -> None:
        """Adjust simulation time scaling factor."""
        self.time_scale = max(0.1, scale)


def generate_mock_cab_stream(train_number: str) -> Any:
    """Generate synthetic forward cab stream metadata for offline simulation.

    Args:
        train_number: Commercial train number (e.g. '1597', 'IC52').

    Returns:
        CabStreamInfo populated with synthetic stream parameters.
    """
    from railmon.domain import CabStreamInfo

    clean_num = str(train_number).strip().upper()
    compact = clean_num.replace(" ", "").replace("-", "")

    # Modern EMUs and high-speed trainsets equipped with forward cameras
    has_cam = any(
        k in compact for k in ("IC52", "IC54", "1597", "1599", "2232", "2236", "2238", "1314")
    ) or (compact.isdigit() and int(compact) in (1597, 1599, 2232, 2236, 1314))

    if not has_cam:
        return CabStreamInfo.unavailable(
            train_number=train_number,
            message=f"Locomotive operating train {train_number} is not equipped with an active forward video stream.",
        )

    loco_id = "120-024" if ("52" in compact or "54" in compact) else ("460-105" if "15" in compact else "220-031")
    return CabStreamInfo(
        train_number=train_number,
        has_stream=True,
        status="ONLINE",
        stream_type="hls",
        playlist_url=f"https://stream.railway.gov.gr/hls/mock-loco-{loco_id.replace('-', '')}/live.m3u8",
        locomotive_id=loco_id,
        camera_position="FORWARD_CAB",
        resolution="1080p",
        fps=30,
        bitrate_kbps=4500,
        latency_sec=1.8,
    )

