"""TUI-only interactive view state, enums, and TrainStateStore facade (Layer 4).

Strictly headless-safe (zero curses imports) so legacy shims (`tui/state.py`)
and headless unit tests can import view enums, `TUIViewState`, `StateSnapshot`,
and `TrainStateStore` without requiring a curses runtime.

Layer 3 (`railmon.store.telemetry_store`) owns pure headless telemetry state
(`TelemetryStore` + `TelemetrySnapshot`). This Layer 4 module composes
`TelemetryStore` with `TUIViewState` so UI navigation never mutates or
invalidates headless `telemetry_version` (GTFS-RT / WebMap ETags).
"""

from dataclasses import dataclass, field
from enum import Enum, auto
import threading
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple, Union

from railmon.domain.enums import ConnectionStatus, ThemeProfile, get_next_theme
from railmon.domain.models import DelayUpdate, GhostTrain, TrainHistoryPoint, TrainPosition
from railmon.safety.conflicts import ConflictAlert, ConflictWatchdogConfig
from railmon.safety.sensor_health import SensorHealthAssessment
from railmon.safety.speed import CorridorSpeedRule, SlowOrder, SpeedEnforcementResult
from railmon.store.listeners import TelemetryListener
from railmon.store.telemetry_store import (
    DEFAULT_GHOST_STALE_TIMEOUT_SEC,
    DEFAULT_MAX_TRAIL_LEN,
    GhostTrainRecord,
    TelemetrySnapshot,
    TelemetryStore,
    TrainRecord,
)
from railmon.topology.geometry import (
    NORTHERN_GREECE_PRESET,
    PATHE_PRESET,
    PROASTIAKOS_PRESET,
    GeoPoint,
)
from railmon.topology.infrastructure import InfrastructureFeature


class InputMode(Enum):
    """Input handling modes for application event loop."""

    NORMAL = auto()  # General navigation, camera pan/zoom, presets, selection
    SEARCH = auto()  # Interactive live filter text input in status bar
    HELP = auto()  # Fullscreen keybinding reference dialog overlay
    TIMETABLE = auto()  # Intermediate Stop & Timetable Modal Overlay (F-6.2)


class RosterSortMode(Enum):
    """Ordering criteria for the active train roster table."""

    TRAIN_ID = auto()  # Ascending natural alphanumeric train number (e.g. 50 before 1597)
    SPEED = auto()  # Descending speed in km/h (fastest first), tie-broken by TRAIN_ID
    DELAY = auto()  # Descending delay in minutes (most delayed first), tie-broken by TRAIN_ID


class BreadcrumbMode(Enum):
    """Visibility policy for historical breadcrumb trails on the map canvas."""

    ALL = auto()  # Draw breadcrumb dots for all active filtered trains
    SELECTED = auto()  # Draw breadcrumb dots only for snapshot.selected_train
    OFF = auto()  # Hide all historical breadcrumb trails


class InspectorMode(Enum):
    """Display mode for the bottom-right Inspector pane."""

    TRAIN = auto()  # Default: Selected Train Telemetry Inspector
    STATION = auto()  # Station Departure Board & Proximity Inspector


class StationLabelMode(Enum):
    """Visibility policy for station text labels on the map canvas."""

    HUBS_AND_SECONDARY = auto()  # Default: All stations labeled (with collision avoidance)
    HUBS_ONLY = auto()  # Only major interchange/terminal hub labels (stn.is_hub)
    MARKERS_ONLY = auto()  # Draw station markers without text labels


class TrackColorMode(Enum):
    """Colorization policy for Braille railway track polylines on the map canvas."""

    UNIFORM = auto()  # Default: Uniform dim-white tracks (PAIR_TRACK)
    CORRIDOR = auto()  # Corridor-colored tracks (PATHE=White, PROASTIAKOS=Cyan, Regional=Yellow)


class InfrastructureLayerMode(Enum):
    """Visibility policy for railway infrastructure GIS overlays on the map canvas."""

    ALL = auto()  # Display tunnels, bridges, and interlocking signals
    TUNNELS_BRIDGES = auto()  # Display tunnels and bridges only (signals hidden)
    OFF = auto()  # Hide all infrastructure overlays


class GhostVisibilityMode(Enum):
    """Visibility policy for untracked scheduled ghost runs in TUI roster and boards (F-10.1)."""

    SHOW = auto()  # Default: display active non-superseded ghost runs
    HIDE = auto()  # Hide ghost runs from TUI roster and Station Departure Board


@dataclass(frozen=True)
class StateSnapshot:
    """Immutable point-in-time snapshot combining headless telemetry and TUI view state."""

    trains: Mapping[str, TrainRecord]
    filtered_trains: Tuple[TrainRecord, ...]
    selected_train: Optional[TrainRecord]
    selected_index: int
    connection_status: ConnectionStatus
    status_message: str
    total_messages_received: int
    last_stream_update: float
    follow_mode: bool
    filter_query: str
    corridor_filter: Optional[str]
    version: int
    is_recording: bool = False
    recording_db: Optional[str] = None
    sort_mode: RosterSortMode = RosterSortMode.TRAIN_ID
    breadcrumb_mode: BreadcrumbMode = BreadcrumbMode.ALL
    inspector_mode: InspectorMode = InspectorMode.TRAIN
    selected_station_id: Optional[str] = None
    station_label_mode: StationLabelMode = StationLabelMode.HUBS_AND_SECONDARY
    track_color_mode: TrackColorMode = TrackColorMode.UNIFORM
    infrastructure_mode: InfrastructureLayerMode = InfrastructureLayerMode.ALL
    theme_profile: ThemeProfile = ThemeProfile.AZURE
    is_replay: bool = False
    replay_db: Optional[str] = None
    replay_virtual_time: Optional[float] = None
    replay_start_time: Optional[float] = None
    replay_end_time: Optional[float] = None
    replay_speed: float = 1.0
    watched_train_ids: FrozenSet[str] = field(default_factory=frozenset)
    selected_speed_result: Optional[SpeedEnforcementResult] = None
    overspeed_count: int = 0
    active_tsr_count: int = 0
    overspeed_train_ids: Tuple[str, ...] = ()
    selected_sensor_health: Optional[SensorHealthAssessment] = None
    frozen_count: int = 0
    dropped_count: int = 0
    stale_count: int = 0
    frozen_train_ids: Tuple[str, ...] = ()
    dropped_train_ids: Tuple[str, ...] = ()
    active_conflicts: Tuple[ConflictAlert, ...] = ()
    critical_conflict_count: int = 0
    warning_conflict_count: int = 0
    advisory_conflict_count: int = 0
    selected_conflict: Optional[ConflictAlert] = None
    duplicate_train_numbers: FrozenSet[str] = field(default_factory=frozenset)
    ghost_trains: Mapping[str, GhostTrainRecord] = field(default_factory=dict)
    filtered_ghosts: Tuple[GhostTrainRecord, ...] = ()
    selected_ghost: Optional[GhostTrainRecord] = None
    ghost_visibility_mode: GhostVisibilityMode = GhostVisibilityMode.SHOW
    ghost_count: int = 0
    history_hydrated_trains: int = 0
    delay_updates_applied: int = 0
    stream_event_counts: Tuple[Tuple[str, int], ...] = ()
    telemetry_version: int = 0


# Known Hellenic Railways corridor keywords and aliases
_PROAST_CORRIDORS: Tuple[str, ...] = (
    "PROASTIAKOS",
    "PROASTIAKOS_ATH",
    "PIRAIR",
    "KIATO",
    "AERODROMIO",
    "AIRPORT",
    "CHALKIDA",
)
_PATHE_CORRIDORS: Tuple[str, ...] = ("PATHE", "E85", "MAINLINE")
_NORTHERN_CORRIDORS: Tuple[str, ...] = (
    "NORTHERN",
    "MACEDONIA",
    "THRACE",
    "STRYMONAS",
    "ALEX",
    "IDOMENI",
)
_THESSALY_CORRIDORS: Tuple[str, ...] = ("THESSALY", "VOLOS", "KALAMBAKA")
_PROAST_STATIONS: Tuple[str, ...] = (
    "ΑΕΡΟΔΡΟΜΙΟ",
    "ΚΙΑΤΟ",
    "ΧΑΛΚΙΔΑ",
    "ΛΙΟΣΙΑ",
    "ΝΕΡΑΤΖΙΩΤΙΣΣΑ",
)
_NORTHERN_STATIONS: Tuple[str, ...] = (
    "ΣΕΡΡΕΣ",
    "ΔΡΑΜΑ",
    "ΞΑΝΘΗ",
    "ΚΟΜΟΤΗΝΗ",
    "ΑΛΕΞΑΝΔΡΟΥΠΟΛΗ",
    "ΦΛΩΡΙΝΑ",
    "ΕΔΕΣΣΑ",
)
_THESSALY_STATIONS: Tuple[str, ...] = ("ΒΟΛΟΣ", "ΚΑΛΑΜΠΑΚΑ", "ΚΑΡΔΙΤΣΑ", "ΤΡΙΚΑΛΑ")


def _matches_explicit_corridor_tag(corridor: str, target: str) -> bool:
    """Match when telemetry record includes an explicit corridor string."""
    if target in corridor:
        return True
    if any(c in corridor for c in _PROAST_CORRIDORS):
        return target in ("PROASTIAKOS", "PROASTIAKOS_ATH", "SUBURBAN")
    if any(c in corridor for c in _PATHE_CORRIDORS):
        return target in ("PATHE", "PATHE_MAINLINE", "MAINLINE")
    if any(c in corridor for c in _NORTHERN_CORRIDORS):
        return target in ("NORTHERN", "NORTHERN_GREECE", "NORTH")
    if any(c in corridor for c in _THESSALY_CORRIDORS):
        return target in ("THESSALY",)
    return False


def _has_station_keyword(
    origin: str,
    destination: str,
    next_station: str,
    keywords: Tuple[str, ...],
) -> bool:
    """Return True if any station keyword appears in origin, destination, or next_station."""
    return any(
        st in origin or st in destination or st in next_station
        for st in keywords
    )


def _train_matches_corridor(p: TrainPosition, target: str) -> bool:
    """Check if train position belongs to target corridor filter."""
    target = target.strip().upper()
    corridor = (p.corridor or "").strip().upper()

    if corridor:
        return _matches_explicit_corridor_tag(corridor, target)

    service_type = (p.service_type or "").strip().upper()
    train_type = (p.train_type or "").strip().upper()
    origin = (p.origin or "").strip().upper()
    destination = (p.destination or "").strip().upper()
    next_station = (p.next_station or "").strip().upper()

    has_coords = abs(p.lat) > 1e-9 or abs(p.lng) > 1e-9
    pt = GeoPoint(lat=p.lat, lng=p.lng) if has_coords else None

    combined_type = f"{service_type} {train_type}"
    is_suburban = (
        "SUBURBAN" in combined_type
        or "PROAST" in combined_type
        or _has_station_keyword(origin, destination, next_station, _PROAST_STATIONS)
    )
    is_intercity = "INTERCITY" in combined_type or "IC" in service_type or "IC" in train_type

    if target in ("PROASTIAKOS", "PROASTIAKOS_ATH", "SUBURBAN"):
        return is_suburban or (
            not is_intercity and pt is not None and PROASTIAKOS_PRESET.contains(pt)
        )

    if target in ("PATHE", "PATHE_MAINLINE", "MAINLINE"):
        return is_intercity or (
            not is_suburban and pt is not None and PATHE_PRESET.contains(pt)
        )

    if target in ("NORTHERN", "NORTHERN_GREECE", "NORTH") and not is_suburban:
        return _has_station_keyword(origin, destination, next_station, _NORTHERN_STATIONS) or (
            pt is not None and NORTHERN_GREECE_PRESET.contains(pt)
        )

    if target in ("THESSALY",) and not is_suburban:
        return _has_station_keyword(origin, destination, next_station, _THESSALY_STATIONS)

    return False


def _natural_sort_key(rec: TrainRecord) -> Tuple[int, str, str, str]:
    """Sort trains naturally (e.g. 50 before 1597), breaking ties deterministically."""
    tn = (rec.position.train_number or "").strip()
    loco = (rec.position.locomotive_number or "").strip()
    tid = str(rec.position.id or "").strip()
    digits = "".join(ch for ch in tn if ch.isdigit())
    if digits:
        return (0, f"{int(digits):010d}_{tn}", loco, tid)
    return (1, tn or tid, loco, tid)


def _speed_sort_key(rec: TrainRecord) -> Tuple[float, Tuple[int, str, str, str]]:
    """Sort trains by descending speed, with natural train number as tie-breaker."""
    spd = float(rec.position.speed) if rec.position.speed is not None else 0.0
    return (-spd, _natural_sort_key(rec))


def _delay_sort_key(rec: TrainRecord) -> Tuple[float, Tuple[int, str, str, str]]:
    """Sort trains by descending delay, with natural train number as tie-breaker."""
    dly = float(rec.position.delay) if rec.position.delay is not None else 0.0
    return (-dly, _natural_sort_key(rec))


def _ghost_matches_corridor(ghost: GhostTrain, target: str) -> bool:
    """Check if a coordinate-less ghost run matches a corridor filter."""
    norm_target = target.strip().upper()
    corridor = (ghost.corridor or "").strip().upper()
    if corridor:
        return _matches_explicit_corridor_tag(corridor, norm_target)

    service_type = (ghost.service_type or "").strip().upper()
    category = (ghost.category or "").strip().upper()
    origin = (ghost.origin or "").strip().upper()
    destination = (ghost.destination or "").strip().upper()

    combined_type = f"{service_type} {category}"
    is_suburban = (
        "SUBURBAN" in combined_type
        or "PROAST" in combined_type
        or "ΠΡΟΑΣΤ" in combined_type
        or _has_station_keyword(origin, destination, "", _PROAST_STATIONS)
    )
    is_intercity = "INTERCITY" in combined_type or "IC" in service_type

    if norm_target in ("PROASTIAKOS", "PROASTIAKOS_ATH", "SUBURBAN"):
        return is_suburban
    if norm_target in ("PATHE", "PATHE_MAINLINE", "MAINLINE"):
        return is_intercity
    if norm_target in ("NORTHERN", "NORTHERN_GREECE", "NORTH") and not is_suburban:
        return _has_station_keyword(origin, destination, "", _NORTHERN_STATIONS)
    if norm_target in ("THESSALY",) and not is_suburban:
        return _has_station_keyword(origin, destination, "", _THESSALY_STATIONS)
    return False


def _ghost_natural_sort_key(rec: GhostTrainRecord) -> Tuple[int, str, str]:
    """Natural alphanumeric sort key for ghost trains."""
    tn = (rec.ghost.train_number or "").strip()
    gid = str(rec.ghost.id or "").strip()
    digits = "".join(ch for ch in tn if ch.isdigit())
    if digits:
        return (0, f"{int(digits):010d}_{tn}", gid)
    return (1, tn or gid, gid)


def _ghost_delay_sort_key(rec: GhostTrainRecord) -> Tuple[float, Tuple[int, str, str]]:
    """Sort ghost trains by descending delay with natural train number tie-breaker."""
    return (-float(rec.ghost.delay), _ghost_natural_sort_key(rec))


def _find_live_promotion_id(
    trains: Mapping[str, TrainRecord],
    schedule_id: Optional[str],
    train_number: Optional[str],
) -> Optional[str]:
    """Locate an active live GPS train matching a vanished ghost run's identifiers."""
    g_sid = (schedule_id or "").strip()
    g_num = (train_number or "").strip().upper()
    for tid, rec in trains.items():
        p_sid = (rec.position.schedule_id or "").strip()
        if g_sid and p_sid and g_sid == p_sid:
            return tid
        p_num = (rec.position.train_number or "").strip().upper()
        if g_num and p_num and g_num == p_num:
            return tid
    return None


class TUIViewState:
    """Thread-safe interactive TUI view state decoupled from headless TelemetryStore.

    Owns cursor selection, camera follow lock, search/corridor filtering, roster
    sorting, map layer toggles, inspector station board cycling, ghost visibility,
    and theme profile. Mutations bump `view_version` without ever touching
    `TelemetryStore.telemetry_version`.
    """

    def __init__(self, initial_theme: Optional[ThemeProfile] = None) -> None:
        self._lock = threading.RLock()
        self._selected_id: Optional[str] = None
        self._selected_ghost_sched_id: Optional[str] = None
        self._selected_ghost_train_num: Optional[str] = None
        self._follow_mode: bool = False
        self._filter_query: str = ""
        self._corridor_filter: Optional[str] = None
        self._sort_mode: RosterSortMode = RosterSortMode.TRAIN_ID
        self._breadcrumb_mode: BreadcrumbMode = BreadcrumbMode.ALL
        self._ghost_visibility_mode: GhostVisibilityMode = GhostVisibilityMode.SHOW
        self._inspector_mode: InspectorMode = InspectorMode.TRAIN
        self._selected_station_id: Optional[str] = None
        self._station_cycle_anchor_id: Optional[str] = None
        self._station_label_mode: StationLabelMode = StationLabelMode.HUBS_AND_SECONDARY
        self._track_color_mode: TrackColorMode = TrackColorMode.UNIFORM
        self._infrastructure_mode: InfrastructureLayerMode = InfrastructureLayerMode.ALL
        self._theme_profile: ThemeProfile = (
            initial_theme if initial_theme is not None else ThemeProfile.AZURE
        )
        self._view_version: int = 0
        self._cached_key: Optional[Tuple[int, int, int, int]] = None
        self._cached_snapshot: Optional[StateSnapshot] = None

    @property
    def view_version(self) -> int:
        """Monotonic counter incremented strictly on interactive UI view-state mutations."""
        with self._lock:
            return self._view_version

    @property
    def selected_id(self) -> Optional[str]:
        """Currently selected train or ghost identifier, or None."""
        with self._lock:
            return self._selected_id

    @property
    def follow_mode(self) -> bool:
        """Whether camera follow mode is currently engaged."""
        with self._lock:
            return self._follow_mode

    @property
    def filter_query(self) -> str:
        """Active free-text search query."""
        with self._lock:
            return self._filter_query

    @property
    def corridor_filter(self) -> Optional[str]:
        """Active corridor filter name, or None."""
        with self._lock:
            return self._corridor_filter

    @property
    def theme_profile(self) -> ThemeProfile:
        """Active terminal color theme profile."""
        with self._lock:
            return self._theme_profile

    @property
    def selected_station_id(self) -> Optional[str]:
        """Currently selected station ID in STATION inspector mode, or None."""
        with self._lock:
            return self._selected_station_id

    def _clear_ghost_tracking(self) -> None:
        self._selected_ghost_sched_id = None
        self._selected_ghost_train_num = None

    def _track_selected_ghost(self, grec: GhostTrainRecord) -> None:
        self._selected_ghost_sched_id = (grec.ghost.schedule_id or "").strip() or None
        self._selected_ghost_train_num = (grec.ghost.train_number or "").strip().upper() or None

    def _compute_filtered_list(self, trains: Mapping[str, TrainRecord]) -> List[TrainRecord]:
        """Filter and sort active trains by commercial train number and corridor."""
        results: List[TrainRecord] = []
        q = self._filter_query.lower()

        for rec in trains.values():
            p = rec.position
            if self._corridor_filter and not _train_matches_corridor(p, self._corridor_filter):
                continue
            if q:
                searchable = (
                    f"{p.train_number or ''} {p.locomotive_number or ''} {p.id or ''} "
                    f"{p.name or ''} {p.origin or ''} "
                    f"{p.destination or ''} {p.next_station or ''} "
                    f"{p.service_type or ''} {p.train_type or ''} {p.status or ''} "
                    f"{p.corridor or ''}"
                ).lower()
                if q not in searchable:
                    continue
            results.append(rec)

        if self._sort_mode == RosterSortMode.SPEED:
            results.sort(key=_speed_sort_key)
        elif self._sort_mode == RosterSortMode.DELAY:
            results.sort(key=_delay_sort_key)
        else:
            results.sort(key=_natural_sort_key)
        return results

    def _compute_filtered_ghosts(
        self,
        ghosts: Mapping[str, GhostTrainRecord],
    ) -> List[GhostTrainRecord]:
        """Filter and sort active non-superseded ghost runs for the roster pane."""
        if self._ghost_visibility_mode == GhostVisibilityMode.HIDE:
            return []

        results: List[GhostTrainRecord] = []
        q = self._filter_query.lower()

        for grec in ghosts.values():
            g = grec.ghost
            if self._corridor_filter and not _ghost_matches_corridor(g, self._corridor_filter):
                continue
            if q:
                searchable = (
                    f"{g.train_number or ''} {g.id or ''} {g.name or ''} "
                    f"{g.origin or ''} {g.destination or ''} "
                    f"{g.service_type or ''} {g.category or ''} "
                    f"{g.corridor or ''} ghost"
                ).lower()
                if q not in searchable:
                    continue
            results.append(grec)

        if self._sort_mode == RosterSortMode.DELAY:
            results.sort(key=_ghost_delay_sort_key)
        else:
            results.sort(key=_ghost_natural_sort_key)
        return results

    def _combined_roster_ids(self, telemetry_snap: TelemetrySnapshot) -> List[str]:
        """Return ordered selectable IDs across filtered live trains and visible ghosts."""
        filtered_live = self._compute_filtered_list(telemetry_snap.trains)
        filtered_ghosts = self._compute_filtered_ghosts(telemetry_snap.ghost_trains)
        return [rec.position.id for rec in filtered_live] + [
            grec.ghost.id for grec in filtered_ghosts
        ]

    def reconcile_selection(self, telemetry_snap: TelemetrySnapshot) -> bool:
        """Reconcile selection against fresh telemetry (ghost promotion, stale eviction, scrub)."""
        with self._lock:
            if not self._selected_id:
                return False

            if self._selected_id in telemetry_snap.trains:
                self._clear_ghost_tracking()
                return False

            if (
                self._ghost_visibility_mode == GhostVisibilityMode.SHOW
                and self._selected_id in telemetry_snap.ghost_trains
            ):
                self._track_selected_ghost(telemetry_snap.ghost_trains[self._selected_id])
                self._follow_mode = False
                return False

            # Selected ID is absent: check ghost-to-live promotion before clearing
            if self._selected_ghost_sched_id or self._selected_ghost_train_num:
                promoted_id = _find_live_promotion_id(
                    telemetry_snap.trains,
                    self._selected_ghost_sched_id,
                    self._selected_ghost_train_num,
                )
                if promoted_id is not None:
                    self._selected_id = promoted_id
                    self._clear_ghost_tracking()
                    self._view_version += 1
                    return True

            self._selected_id = None
            self._clear_ghost_tracking()
            self._follow_mode = False
            self._view_version += 1
            return True

    def build_snapshot(self, telemetry_snap: TelemetrySnapshot) -> StateSnapshot:
        """Project a headless TelemetrySnapshot through this TUIViewState into a StateSnapshot."""
        with self._lock:
            self.reconcile_selection(telemetry_snap)

            cache_key = (
                telemetry_snap.telemetry_version,
                self._view_version,
                len(telemetry_snap.trains),
                len(telemetry_snap.ghost_trains),
            )
            if self._cached_snapshot is not None and self._cached_key == cache_key:
                return self._cached_snapshot

            trains_map = telemetry_snap.trains
            ghosts_map = telemetry_snap.ghost_trains
            filtered = self._compute_filtered_list(trains_map)
            filtered_ghosts = self._compute_filtered_ghosts(ghosts_map)

            sel_idx = -1
            selected_record: Optional[TrainRecord] = None
            selected_ghost: Optional[GhostTrainRecord] = None
            if self._selected_id and self._selected_id in trains_map:
                selected_record = trains_map[self._selected_id]
                for idx, rec in enumerate(filtered):
                    if rec.position.id == self._selected_id:
                        sel_idx = idx
                        break
            elif self._selected_id and self._selected_id in ghosts_map:
                selected_ghost = ghosts_map[self._selected_id]
                for g_idx, grec in enumerate(filtered_ghosts):
                    if grec.ghost.id == self._selected_id:
                        sel_idx = len(filtered) + g_idx
                        break

            snap = StateSnapshot(
                trains=trains_map,
                filtered_trains=tuple(filtered),
                selected_train=selected_record,
                selected_index=sel_idx,
                connection_status=telemetry_snap.connection_status,
                status_message=telemetry_snap.status_message,
                total_messages_received=telemetry_snap.total_messages_received,
                last_stream_update=telemetry_snap.last_stream_update,
                follow_mode=self._follow_mode,
                filter_query=self._filter_query,
                corridor_filter=self._corridor_filter,
                version=telemetry_snap.telemetry_version + self._view_version,
                telemetry_version=telemetry_snap.telemetry_version,
                is_recording=telemetry_snap.is_recording,
                recording_db=telemetry_snap.recording_db,
                sort_mode=self._sort_mode,
                breadcrumb_mode=self._breadcrumb_mode,
                inspector_mode=self._inspector_mode,
                selected_station_id=self._selected_station_id,
                station_label_mode=self._station_label_mode,
                track_color_mode=self._track_color_mode,
                infrastructure_mode=self._infrastructure_mode,
                theme_profile=self._theme_profile,
                is_replay=telemetry_snap.is_replay,
                replay_db=telemetry_snap.replay_db,
                replay_virtual_time=telemetry_snap.replay_virtual_time,
                replay_start_time=telemetry_snap.replay_start_time,
                replay_end_time=telemetry_snap.replay_end_time,
                replay_speed=telemetry_snap.replay_speed,
                watched_train_ids=telemetry_snap.watched_train_ids,
                selected_speed_result=(
                    selected_record.speed_result if selected_record else None
                ),
                overspeed_count=telemetry_snap.overspeed_count,
                active_tsr_count=telemetry_snap.active_tsr_count,
                overspeed_train_ids=telemetry_snap.overspeed_train_ids,
                selected_sensor_health=(
                    selected_record.sensor_health if selected_record else None
                ),
                frozen_count=telemetry_snap.frozen_count,
                dropped_count=telemetry_snap.dropped_count,
                stale_count=telemetry_snap.stale_count,
                frozen_train_ids=telemetry_snap.frozen_train_ids,
                dropped_train_ids=telemetry_snap.dropped_train_ids,
                active_conflicts=telemetry_snap.active_conflicts,
                critical_conflict_count=telemetry_snap.critical_conflict_count,
                warning_conflict_count=telemetry_snap.warning_conflict_count,
                advisory_conflict_count=telemetry_snap.advisory_conflict_count,
                selected_conflict=(
                    selected_record.active_conflict if selected_record else None
                ),
                duplicate_train_numbers=telemetry_snap.duplicate_train_numbers,
                ghost_trains=ghosts_map,
                filtered_ghosts=tuple(filtered_ghosts),
                selected_ghost=selected_ghost,
                ghost_visibility_mode=self._ghost_visibility_mode,
                ghost_count=telemetry_snap.ghost_count,
                history_hydrated_trains=telemetry_snap.history_hydrated_trains,
                delay_updates_applied=telemetry_snap.delay_updates_applied,
                stream_event_counts=telemetry_snap.stream_event_counts,
            )
            self._cached_key = cache_key
            self._cached_snapshot = snap
            return snap

    # ------------------------------------------------------------------
    # Interactive Selection & Follow Mutators
    # ------------------------------------------------------------------

    def select_next(self, telemetry_snap: TelemetrySnapshot) -> Optional[str]:
        """Move cursor selection to next train or visible ghost in roster (with wrap-around)."""
        with self._lock:
            self.reconcile_selection(telemetry_snap)
            roster_ids = self._combined_roster_ids(telemetry_snap)
            if not roster_ids:
                self._selected_id = None
                self._clear_ghost_tracking()
                self._follow_mode = False
                return None

            curr_idx = (
                roster_ids.index(self._selected_id)
                if self._selected_id in roster_ids
                else -1
            )
            next_id = roster_ids[(curr_idx + 1) % len(roster_ids)]
            self._selected_id = next_id
            if next_id in telemetry_snap.trains:
                self._clear_ghost_tracking()
            else:
                self._follow_mode = False
                if next_id in telemetry_snap.ghost_trains:
                    self._track_selected_ghost(telemetry_snap.ghost_trains[next_id])
            self._view_version += 1
            return self._selected_id

    def select_prev(self, telemetry_snap: TelemetrySnapshot) -> Optional[str]:
        """Move cursor selection to previous train or visible ghost in roster (with wrap-around)."""
        with self._lock:
            self.reconcile_selection(telemetry_snap)
            roster_ids = self._combined_roster_ids(telemetry_snap)
            if not roster_ids:
                self._selected_id = None
                self._clear_ghost_tracking()
                self._follow_mode = False
                return None

            curr_idx = (
                roster_ids.index(self._selected_id)
                if self._selected_id in roster_ids
                else -1
            )
            prev_idx = (
                len(roster_ids) - 1
                if curr_idx < 0
                else (curr_idx - 1 + len(roster_ids)) % len(roster_ids)
            )
            prev_id = roster_ids[prev_idx]
            self._selected_id = prev_id
            if prev_id in telemetry_snap.trains:
                self._clear_ghost_tracking()
            else:
                self._follow_mode = False
                if prev_id in telemetry_snap.ghost_trains:
                    self._track_selected_ghost(telemetry_snap.ghost_trains[prev_id])
            self._view_version += 1
            return self._selected_id

    def select_by_id(self, train_id: str, telemetry_snap: TelemetrySnapshot) -> bool:
        """Explicitly select a live train or visible ghost run by its identifier."""
        with self._lock:
            if train_id in telemetry_snap.trains:
                self._selected_id = train_id
                self._clear_ghost_tracking()
                self._view_version += 1
                return True
            if (
                self._ghost_visibility_mode == GhostVisibilityMode.SHOW
                and train_id in telemetry_snap.ghost_trains
            ):
                self._selected_id = train_id
                self._track_selected_ghost(telemetry_snap.ghost_trains[train_id])
                self._follow_mode = False
                self._view_version += 1
                return True
            return False

    def clear_selection(self) -> None:
        """Deselect currently active train."""
        with self._lock:
            self._selected_id = None
            self._clear_ghost_tracking()
            self._follow_mode = False
            self._view_version += 1

    def toggle_follow_mode(self, telemetry_snap: TelemetrySnapshot) -> bool:
        """Toggle follow-mode lock for currently selected live train."""
        with self._lock:
            self.reconcile_selection(telemetry_snap)
            if self._selected_id and self._selected_id in telemetry_snap.trains:
                self._follow_mode = not self._follow_mode
            else:
                self._follow_mode = False
            self._view_version += 1
            return self._follow_mode

    def set_follow_mode(
        self,
        enabled: bool,
        telemetry_snap: Optional[TelemetrySnapshot] = None,
    ) -> None:
        """Explicitly enable or disable follow-mode."""
        with self._lock:
            if not enabled:
                self._follow_mode = False
            elif telemetry_snap is not None:
                self.reconcile_selection(telemetry_snap)
                self._follow_mode = bool(
                    self._selected_id and self._selected_id in telemetry_snap.trains
                )
            else:
                self._follow_mode = bool(self._selected_id)
            self._view_version += 1

    # ------------------------------------------------------------------
    # Filter, Sort, Map Layers, Inspector & Theme Mutators
    # ------------------------------------------------------------------

    def set_filter_query(self, query: str) -> None:
        """Update active search filter query."""
        with self._lock:
            self._filter_query = query.strip()
            self._view_version += 1

    def set_corridor_filter(self, corridor: Optional[str]) -> None:
        """Filter trains by railway corridor ('PATHE', 'PROASTIAKOS', etc.)."""
        with self._lock:
            self._corridor_filter = corridor.strip() if corridor else None
            self._view_version += 1

    def set_sort_mode(self, mode: RosterSortMode) -> None:
        """Explicitly set the active roster sort ordering mode."""
        if not isinstance(mode, RosterSortMode):
            raise TypeError(f"Expected RosterSortMode, got {type(mode).__name__}")
        with self._lock:
            if self._sort_mode != mode:
                self._sort_mode = mode
                self._view_version += 1

    def cycle_sort_mode(self) -> RosterSortMode:
        """Cycle active roster sort mode: TRAIN_ID -> SPEED -> DELAY -> TRAIN_ID."""
        cycle_order = (
            RosterSortMode.TRAIN_ID,
            RosterSortMode.SPEED,
            RosterSortMode.DELAY,
        )
        with self._lock:
            curr_idx = cycle_order.index(self._sort_mode)
            self._sort_mode = cycle_order[(curr_idx + 1) % len(cycle_order)]
            self._view_version += 1
            return self._sort_mode

    def set_breadcrumb_mode(self, mode: BreadcrumbMode) -> None:
        """Explicitly set the active historical breadcrumb trail visibility mode."""
        if not isinstance(mode, BreadcrumbMode):
            raise TypeError(f"Expected BreadcrumbMode, got {type(mode).__name__}")
        with self._lock:
            if self._breadcrumb_mode != mode:
                self._breadcrumb_mode = mode
                self._view_version += 1

    def cycle_breadcrumb_mode(self) -> BreadcrumbMode:
        """Cycle historical breadcrumb trail visibility: ALL -> SELECTED -> OFF -> ALL."""
        cycle_order = (
            BreadcrumbMode.ALL,
            BreadcrumbMode.SELECTED,
            BreadcrumbMode.OFF,
        )
        with self._lock:
            curr_idx = cycle_order.index(self._breadcrumb_mode)
            self._breadcrumb_mode = cycle_order[(curr_idx + 1) % len(cycle_order)]
            self._view_version += 1
            return self._breadcrumb_mode

    def set_inspector_mode(self, mode: InspectorMode) -> None:
        """Explicitly set the active Inspector pane display mode."""
        if not isinstance(mode, InspectorMode):
            raise TypeError(f"Expected InspectorMode, got {type(mode).__name__}")
        with self._lock:
            if self._inspector_mode != mode:
                self._inspector_mode = mode
                if mode == InspectorMode.TRAIN:
                    self._selected_station_id = None
                    self._station_cycle_anchor_id = None
                self._view_version += 1

    def set_selected_station(self, station_id: Optional[str]) -> None:
        """Select a station by ID and engage STATION inspector mode (or TRAIN if None)."""
        norm_id = station_id.strip().upper() if (station_id and station_id.strip()) else None
        target_mode = InspectorMode.STATION if norm_id is not None else InspectorMode.TRAIN
        with self._lock:
            if self._selected_station_id != norm_id or self._inspector_mode != target_mode:
                self._selected_station_id = norm_id
                self._inspector_mode = target_mode
                self._station_cycle_anchor_id = norm_id
                self._view_version += 1

    def cycle_station_board(
        self,
        station_ids: Sequence[str],
        initial_station_id: Optional[str] = None,
    ) -> Optional[str]:
        """Cycle through station IDs in STATION inspector mode, wrapping back to TRAIN mode."""
        cleaned_ids: List[str] = []
        for sid in station_ids:
            norm = sid.strip().upper()
            if norm and norm not in cleaned_ids:
                cleaned_ids.append(norm)

        with self._lock:
            if not cleaned_ids:
                if (
                    self._inspector_mode != InspectorMode.TRAIN
                    or self._selected_station_id is not None
                ):
                    self._inspector_mode = InspectorMode.TRAIN
                    self._selected_station_id = None
                    self._station_cycle_anchor_id = None
                    self._view_version += 1
                return None

            init_norm = (
                initial_station_id.strip().upper()
                if (initial_station_id and initial_station_id.strip())
                else None
            )

            if self._inspector_mode == InspectorMode.TRAIN or self._selected_station_id is None:
                start_id = (
                    init_norm
                    if (init_norm and init_norm in cleaned_ids)
                    else (init_norm or cleaned_ids[0])
                )
                self._selected_station_id = start_id
                self._station_cycle_anchor_id = (
                    start_id if start_id in cleaned_ids else cleaned_ids[0]
                )
                self._inspector_mode = InspectorMode.STATION
                self._view_version += 1
                return self._selected_station_id

            if self._selected_station_id not in cleaned_ids:
                next_id = cleaned_ids[0]
                self._selected_station_id = next_id
                self._station_cycle_anchor_id = next_id
                self._view_version += 1
                return self._selected_station_id

            curr_idx = cleaned_ids.index(self._selected_station_id)
            next_id = cleaned_ids[(curr_idx + 1) % len(cleaned_ids)]
            anchor_id = (
                self._station_cycle_anchor_id
                if self._station_cycle_anchor_id in cleaned_ids
                else cleaned_ids[0]
            )

            if next_id == anchor_id:
                self._selected_station_id = None
                self._station_cycle_anchor_id = None
                self._inspector_mode = InspectorMode.TRAIN
                self._view_version += 1
                return None

            self._selected_station_id = next_id
            self._view_version += 1
            return self._selected_station_id

    def set_station_label_mode(self, mode: StationLabelMode) -> None:
        """Explicitly set the active station label visibility mode."""
        if not isinstance(mode, StationLabelMode):
            raise TypeError(f"Expected StationLabelMode, got {type(mode).__name__}")
        with self._lock:
            if self._station_label_mode != mode:
                self._station_label_mode = mode
                self._view_version += 1

    def cycle_station_label_mode(self) -> StationLabelMode:
        """Cycle station label visibility: HUBS_AND_SECONDARY -> HUBS_ONLY -> MARKERS_ONLY."""
        cycle_order = (
            StationLabelMode.HUBS_AND_SECONDARY,
            StationLabelMode.HUBS_ONLY,
            StationLabelMode.MARKERS_ONLY,
        )
        with self._lock:
            curr_idx = cycle_order.index(self._station_label_mode)
            self._station_label_mode = cycle_order[(curr_idx + 1) % len(cycle_order)]
            self._view_version += 1
            return self._station_label_mode

    def set_track_color_mode(self, mode: TrackColorMode) -> None:
        """Explicitly set the active Braille track colorization mode."""
        if not isinstance(mode, TrackColorMode):
            raise TypeError(f"Expected TrackColorMode, got {type(mode).__name__}")
        with self._lock:
            if self._track_color_mode != mode:
                self._track_color_mode = mode
                self._view_version += 1

    def cycle_track_color_mode(self) -> TrackColorMode:
        """Toggle Braille track colorization mode: UNIFORM <-> CORRIDOR."""
        cycle_order = (TrackColorMode.UNIFORM, TrackColorMode.CORRIDOR)
        with self._lock:
            curr_idx = cycle_order.index(self._track_color_mode)
            self._track_color_mode = cycle_order[(curr_idx + 1) % len(cycle_order)]
            self._view_version += 1
            return self._track_color_mode

    def set_infrastructure_mode(self, mode: InfrastructureLayerMode) -> None:
        """Explicitly set infrastructure GIS overlay mode."""
        with self._lock:
            if self._infrastructure_mode != mode:
                self._infrastructure_mode = mode
                self._view_version += 1

    def cycle_infrastructure_mode(self) -> InfrastructureLayerMode:
        """Cycle railway infrastructure GIS overlay mode: ALL -> TUNNELS_BRIDGES -> OFF."""
        cycle_order = (
            InfrastructureLayerMode.ALL,
            InfrastructureLayerMode.TUNNELS_BRIDGES,
            InfrastructureLayerMode.OFF,
        )
        with self._lock:
            curr_idx = cycle_order.index(self._infrastructure_mode)
            self._infrastructure_mode = cycle_order[(curr_idx + 1) % len(cycle_order)]
            self._view_version += 1
            return self._infrastructure_mode

    def set_theme_profile(self, profile: ThemeProfile) -> None:
        """Explicitly set active terminal color theme profile."""
        if not isinstance(profile, ThemeProfile):
            raise TypeError(
                f"Expected ThemeProfile enum, got {type(profile).__name__}: {profile}"
            )
        with self._lock:
            if self._theme_profile != profile:
                self._theme_profile = profile
                self._view_version += 1

    def cycle_theme_profile(self) -> ThemeProfile:
        """Cycle to next terminal color theme profile."""
        with self._lock:
            self._theme_profile = get_next_theme(self._theme_profile)
            self._view_version += 1
            return self._theme_profile

    def set_ghost_visibility_mode(
        self,
        mode: GhostVisibilityMode,
        telemetry_snap: Optional[TelemetrySnapshot] = None,
    ) -> None:
        """Explicitly set ghost scheduled run visibility mode (F-10.1)."""
        if not isinstance(mode, GhostVisibilityMode):
            raise TypeError(f"Expected GhostVisibilityMode, got {type(mode).__name__}")
        with self._lock:
            if self._ghost_visibility_mode != mode:
                self._ghost_visibility_mode = mode
                if mode == GhostVisibilityMode.HIDE and self._is_selected_ghost(telemetry_snap):
                    self._selected_id = None
                    self._clear_ghost_tracking()
                    self._follow_mode = False
                self._view_version += 1

    def toggle_ghost_visibility(
        self,
        telemetry_snap: Optional[TelemetrySnapshot] = None,
    ) -> GhostVisibilityMode:
        """Toggle visibility of untracked scheduled ghost runs: SHOW <-> HIDE (F-10.1)."""
        with self._lock:
            next_mode = (
                GhostVisibilityMode.HIDE
                if self._ghost_visibility_mode == GhostVisibilityMode.SHOW
                else GhostVisibilityMode.SHOW
            )
            self._ghost_visibility_mode = next_mode
            if next_mode == GhostVisibilityMode.HIDE and self._is_selected_ghost(telemetry_snap):
                self._selected_id = None
                self._clear_ghost_tracking()
                self._follow_mode = False
            self._view_version += 1
            return self._ghost_visibility_mode

    def _is_selected_ghost(self, telemetry_snap: Optional[TelemetrySnapshot]) -> bool:
        if self._selected_id is None:
            return False
        if telemetry_snap is not None:
            return self._selected_id in telemetry_snap.ghost_trains
        return bool(self._selected_ghost_sched_id or self._selected_ghost_train_num)

    def reset_selection_and_inspector(self) -> None:
        """Reset transient selection, follow mode, and station inspector state."""
        with self._lock:
            self._selected_id = None
            self._clear_ghost_tracking()
            self._follow_mode = False
            self._inspector_mode = InspectorMode.TRAIN
            self._selected_station_id = None
            self._station_cycle_anchor_id = None
            self._view_version += 1


class TrainStateStore:
    """Layer 4 compatibility facade composing headless TelemetryStore + TUIViewState.

    Preserves the full historical `TrainStateStore` API for `tui/state.py`,
    existing tests, and callers that expect a single object combining live
    telemetry ingestion with interactive TUI view state.
    """

    def __init__(
        self,
        stale_timeout_sec: Optional[float] = None,
        max_trail_len: int = DEFAULT_MAX_TRAIL_LEN,
        initial_theme: Optional[ThemeProfile] = None,
        ghost_stale_timeout_sec: float = DEFAULT_GHOST_STALE_TIMEOUT_SEC,
        telemetry_store: Optional[TelemetryStore] = None,
        view_state: Optional[TUIViewState] = None,
    ) -> None:
        self.telemetry_store: TelemetryStore = (
            telemetry_store
            if telemetry_store is not None
            else TelemetryStore(
                stale_timeout_sec=stale_timeout_sec,
                max_trail_len=max_trail_len,
                ghost_stale_timeout_sec=ghost_stale_timeout_sec,
            )
        )
        self.view_state: TUIViewState = (
            view_state if view_state is not None else TUIViewState(initial_theme=initial_theme)
        )

    # ------------------------------------------------------------------
    # Headless Telemetry & Watchdog Delegation
    # ------------------------------------------------------------------

    @property
    def telemetry_version(self) -> int:
        return self.telemetry_store.telemetry_version

    def record_stream_event(self, event_name: str) -> None:
        self.telemetry_store.record_stream_event(event_name)

    def hydrate_train_history(
        self,
        history: Sequence[Tuple[str, Sequence[TrainHistoryPoint]]],
        now: Optional[float] = None,
    ) -> int:
        return self.telemetry_store.hydrate_train_history(history, now=now)

    def update_ghost_trains(
        self,
        ghosts: Sequence[GhostTrain],
        now: Optional[float] = None,
    ) -> int:
        count = self.telemetry_store.update_ghost_trains(ghosts, now=now)
        self.view_state.reconcile_selection(self.telemetry_store.get_snapshot(now=now))
        return count

    def apply_delay_updates(
        self,
        updates: Sequence[DelayUpdate],
        now: Optional[float] = None,
    ) -> int:
        return self.telemetry_store.apply_delay_updates(updates, now=now)

    def consume_conflict_bell(self) -> bool:
        return self.telemetry_store.consume_conflict_bell()

    def get_conflict_config(self) -> ConflictWatchdogConfig:
        return self.telemetry_store.get_conflict_config()

    def set_conflict_config(self, config: ConflictWatchdogConfig) -> None:
        self.telemetry_store.set_conflict_config(config)

    def set_tracks_data(self, tracks_data: Optional[Dict[str, Any]]) -> None:
        self.telemetry_store.set_tracks_data(tracks_data)

    def update_positions(
        self,
        positions: Sequence[TrainPosition],
        virtual_now: Optional[float] = None,
    ) -> None:
        self.telemetry_store.update_positions(positions, virtual_now=virtual_now)
        self.view_state.reconcile_selection(self.telemetry_store.get_snapshot(now=virtual_now))

    def ingest_replay_observations(
        self,
        observations: Sequence[Tuple[TrainPosition, float]],
        virtual_now: float,
    ) -> None:
        self.telemetry_store.ingest_replay_observations(observations, virtual_now=virtual_now)
        self.view_state.reconcile_selection(self.telemetry_store.get_snapshot(now=virtual_now))

    def replace_replay_state(
        self,
        observations: Sequence[Tuple[TrainPosition, float]],
        virtual_now: float,
    ) -> None:
        self.telemetry_store.replace_replay_state(observations, virtual_now=virtual_now)
        self.view_state.reconcile_selection(self.telemetry_store.get_snapshot(now=virtual_now))

    def add_listener(
        self,
        listener: Union[TelemetryListener, Callable[[Sequence[TrainPosition]], None]],
    ) -> TelemetryListener:
        return self.telemetry_store.add_listener(listener)

    def remove_listener(self, listener: TelemetryListener) -> None:
        self.telemetry_store.remove_listener(listener)

    def get_stale_timeout(self) -> float:
        return self.telemetry_store.get_stale_timeout()

    def set_stale_timeout(self, timeout_sec: float) -> None:
        self.telemetry_store.set_stale_timeout(timeout_sec)

    def prune_stale_trains(
        self,
        max_age_sec: Optional[float] = None,
        now: Optional[float] = None,
    ) -> int:
        pruned = self.telemetry_store.prune_stale_trains(max_age_sec=max_age_sec, now=now)
        self.view_state.reconcile_selection(self.telemetry_store.get_snapshot(now=now))
        return pruned

    def set_connection_status(self, status: ConnectionStatus, message: str = "") -> None:
        self.telemetry_store.set_connection_status(status, message)

    def get_connection_status(self) -> ConnectionStatus:
        return self.telemetry_store.get_connection_status()

    def get_cumulative_conflicts(self) -> Dict[Tuple[str, str, str], int]:
        return self.telemetry_store.get_cumulative_conflicts()

    def get_total_reconnects(self) -> int:
        return self.telemetry_store.get_total_reconnects()

    def set_recording_status(self, is_recording: bool, db_path: Optional[str] = None) -> None:
        self.telemetry_store.set_recording_status(is_recording, db_path)

    def set_replay_status(
        self,
        is_replay: bool,
        db_path: Optional[str] = None,
        virtual_time: Optional[float] = None,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        speed: Optional[float] = None,
    ) -> None:
        self.telemetry_store.set_replay_status(
            is_replay=is_replay,
            db_path=db_path,
            virtual_time=virtual_time,
            start_time=start_time,
            end_time=end_time,
            speed=speed,
        )

    def set_speed_rules(
        self,
        rules: Dict[str, CorridorSpeedRule],
        active_tsrs: Optional[Sequence[SlowOrder]] = None,
    ) -> None:
        self.telemetry_store.set_speed_rules(rules, active_tsrs)

    def set_stations(self, stations: Sequence[Any]) -> None:
        self.telemetry_store.set_stations(stations)

    def set_tunnels(self, tunnels: Sequence[InfrastructureFeature]) -> None:
        self.telemetry_store.set_tunnels(tunnels)

    def get_tunnels(self) -> List[InfrastructureFeature]:
        return self.telemetry_store.get_tunnels()

    def set_telemetry_drop_threshold(self, threshold_sec: float) -> None:
        self.telemetry_store.set_telemetry_drop_threshold(threshold_sec)

    def get_telemetry_drop_threshold(self) -> float:
        return self.telemetry_store.get_telemetry_drop_threshold()

    def set_sensor_freeze_threshold(self, threshold_sec: float) -> None:
        self.telemetry_store.set_sensor_freeze_threshold(threshold_sec)

    def get_sensor_freeze_threshold(self) -> float:
        return self.telemetry_store.get_sensor_freeze_threshold()

    def set_sensor_freeze_min_speed(self, min_speed_kmh: float) -> None:
        self.telemetry_store.set_sensor_freeze_min_speed(min_speed_kmh)

    def get_sensor_freeze_min_speed(self) -> float:
        return self.telemetry_store.get_sensor_freeze_min_speed()

    def set_sensor_freeze_max_packet_age(self, max_age_sec: float) -> None:
        self.telemetry_store.set_sensor_freeze_max_packet_age(max_age_sec)

    def get_sensor_freeze_max_packet_age(self) -> float:
        return self.telemetry_store.get_sensor_freeze_max_packet_age()

    def evaluate_all_sensor_health(self, now: Optional[float] = None) -> None:
        self.telemetry_store.evaluate_all_sensor_health(now=now)

    def run_maintenance_tick(self, now: Optional[float] = None) -> bool:
        changed = self.telemetry_store.run_maintenance_tick(now=now)
        if changed:
            self.view_state.reconcile_selection(self.telemetry_store.get_snapshot(now=now))
        return changed

    def get_snapshot(self, now: Optional[float] = None) -> StateSnapshot:
        """Return an immutable StateSnapshot projecting headless telemetry through view_state."""
        return self.view_state.build_snapshot(self.telemetry_store.get_snapshot(now=now))

    def get_train(self, train_id: str) -> Optional[TrainRecord]:
        return self.telemetry_store.get_train(train_id)

    def get_selected_train(self) -> Optional[TrainRecord]:
        sel_id = self.view_state.selected_id
        return self.telemetry_store.get_train(sel_id) if sel_id else None

    def toggle_watch_train(self, train_id: str) -> bool:
        return self.telemetry_store.toggle_watch_train(train_id)

    def is_train_watched(self, train_id: str) -> bool:
        return self.telemetry_store.is_train_watched(train_id)

    def get_watched_train_ids(self) -> FrozenSet[str]:
        return self.telemetry_store.get_watched_train_ids()

    def clear(self) -> None:
        self.telemetry_store.clear()
        self.view_state.reset_selection_and_inspector()

    # ------------------------------------------------------------------
    # Interactive TUI View-State Delegation
    # ------------------------------------------------------------------

    def select_next(self) -> Optional[str]:
        return self.view_state.select_next(self.telemetry_store.get_snapshot())

    def select_prev(self) -> Optional[str]:
        return self.view_state.select_prev(self.telemetry_store.get_snapshot())

    def select_by_id(self, train_id: str) -> bool:
        return self.view_state.select_by_id(train_id, self.telemetry_store.get_snapshot())

    def clear_selection(self) -> None:
        self.view_state.clear_selection()

    def toggle_follow_mode(self) -> bool:
        return self.view_state.toggle_follow_mode(self.telemetry_store.get_snapshot())

    def set_follow_mode(self, enabled: bool) -> None:
        self.view_state.set_follow_mode(enabled, self.telemetry_store.get_snapshot())

    def set_filter_query(self, query: str) -> None:
        self.view_state.set_filter_query(query)

    def set_corridor_filter(self, corridor: Optional[str]) -> None:
        self.view_state.set_corridor_filter(corridor)

    def set_sort_mode(self, mode: RosterSortMode) -> None:
        self.view_state.set_sort_mode(mode)

    def cycle_sort_mode(self) -> RosterSortMode:
        return self.view_state.cycle_sort_mode()

    def set_breadcrumb_mode(self, mode: BreadcrumbMode) -> None:
        self.view_state.set_breadcrumb_mode(mode)

    def cycle_breadcrumb_mode(self) -> BreadcrumbMode:
        return self.view_state.cycle_breadcrumb_mode()

    def set_inspector_mode(self, mode: InspectorMode) -> None:
        self.view_state.set_inspector_mode(mode)

    def set_selected_station(self, station_id: Optional[str]) -> None:
        self.view_state.set_selected_station(station_id)

    def cycle_station_board(
        self,
        station_ids: Sequence[str],
        initial_station_id: Optional[str] = None,
    ) -> Optional[str]:
        return self.view_state.cycle_station_board(station_ids, initial_station_id)

    def set_station_label_mode(self, mode: StationLabelMode) -> None:
        self.view_state.set_station_label_mode(mode)

    def cycle_station_label_mode(self) -> StationLabelMode:
        return self.view_state.cycle_station_label_mode()

    def set_track_color_mode(self, mode: TrackColorMode) -> None:
        self.view_state.set_track_color_mode(mode)

    def cycle_track_color_mode(self) -> TrackColorMode:
        return self.view_state.cycle_track_color_mode()

    def set_infrastructure_mode(self, mode: InfrastructureLayerMode) -> None:
        self.view_state.set_infrastructure_mode(mode)

    def cycle_infrastructure_mode(self) -> InfrastructureLayerMode:
        return self.view_state.cycle_infrastructure_mode()

    def set_theme_profile(self, profile: ThemeProfile) -> None:
        self.view_state.set_theme_profile(profile)

    def cycle_theme_profile(self) -> ThemeProfile:
        return self.view_state.cycle_theme_profile()

    def set_ghost_visibility_mode(self, mode: GhostVisibilityMode) -> None:
        self.view_state.set_ghost_visibility_mode(mode, self.telemetry_store.get_snapshot())

    def toggle_ghost_visibility(self) -> GhostVisibilityMode:
        return self.view_state.toggle_ghost_visibility(self.telemetry_store.get_snapshot())

    # Preserve private attribute compatibility for white-box tests accessing store._trains etc.
    @property
    def _trains(self) -> Dict[str, TrainRecord]:
        return self.telemetry_store._trains

    @property
    def _ghosts(self) -> Dict[str, GhostTrainRecord]:
        return self.telemetry_store._ghosts

    @property
    def _lock(self) -> threading.RLock:
        return self.telemetry_store._lock

    @property
    def _version(self) -> int:
        return self.telemetry_store._telemetry_version + self.view_state._view_version

    @property
    def _telemetry_version(self) -> int:
        return self.telemetry_store._telemetry_version

    @property
    def _selected_id(self) -> Optional[str]:
        return self.view_state._selected_id

    @_selected_id.setter
    def _selected_id(self, value: Optional[str]) -> None:
        self.view_state._selected_id = value


__all__: List[str] = [
    "BreadcrumbMode",
    "GhostVisibilityMode",
    "InfrastructureLayerMode",
    "InputMode",
    "InspectorMode",
    "RosterSortMode",
    "StateSnapshot",
    "StationLabelMode",
    "TUIViewState",
    "TrackColorMode",
    "TrainStateStore",
    "_delay_sort_key",
    "_ghost_matches_corridor",
    "_natural_sort_key",
    "_speed_sort_key",
    "_train_matches_corridor",
]
