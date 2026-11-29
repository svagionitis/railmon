"""Layer 3 headless CoW TelemetryStore and explicit TelemetryListener bus."""

from railmon.domain.enums import ConnectionStatus
from railmon.domain.models import TrainPosition
from railmon.safety.conflicts import ConflictAlert, ConflictSeverity, ConflictWatchdogConfig
from railmon.safety.sensor_health import SensorHealthAssessment, SensorHealthState
from railmon.safety.speed import OverspeedSeverity, SlowOrder, SpeedEnforcementResult
from railmon.store.listeners import (
    ISOLATED_LISTENER_EXCEPTIONS,
    CallableTelemetryListener,
    ListenerRegistry,
    TelemetryListener,
)
from railmon.store.telemetry_store import (
    DEFAULT_GHOST_STALE_TIMEOUT_SEC,
    DEFAULT_LIVE_STALE_TIMEOUT_SEC,
    DEFAULT_MAX_TRAIL_LEN,
    DEFAULT_MAX_TUNNEL_EVICTION_TTL_SEC,
    DEFAULT_POST_DROP_RETENTION_SEC,
    DEFAULT_REPLAY_STALE_TIMEOUT_SEC,
    DEFAULT_STATION_DWELL_STALE_TIMEOUT_SEC,
    MAX_PENDING_HISTORY_TRAINS,
    PENDING_HISTORY_TTL_SEC,
    REPLAY_SPEED_MULTIPLIERS,
    GhostTrainRecord,
    HistoricalBreadcrumb,
    TelemetrySnapshot,
    TelemetryStore,
    TimetableStopDTO,
    TrainRecord,
    TrainTimetableDTO,
)

from railmon.topology.corridors import (
    _ghost_matches_corridor,
    _train_matches_corridor,
)

__all__ = [
    "_ghost_matches_corridor",
    "_train_matches_corridor",
    "CallableTelemetryListener",
    "ConflictAlert",
    "ConflictSeverity",
    "ConflictWatchdogConfig",
    "ConnectionStatus",
    "DEFAULT_GHOST_STALE_TIMEOUT_SEC",
    "DEFAULT_LIVE_STALE_TIMEOUT_SEC",
    "DEFAULT_MAX_TRAIL_LEN",
    "DEFAULT_MAX_TUNNEL_EVICTION_TTL_SEC",
    "DEFAULT_POST_DROP_RETENTION_SEC",
    "DEFAULT_REPLAY_STALE_TIMEOUT_SEC",
    "DEFAULT_STATION_DWELL_STALE_TIMEOUT_SEC",
    "GhostTrainRecord",
    "HistoricalBreadcrumb",
    "ISOLATED_LISTENER_EXCEPTIONS",
    "ListenerRegistry",
    "MAX_PENDING_HISTORY_TRAINS",
    "OverspeedSeverity",
    "PENDING_HISTORY_TTL_SEC",
    "REPLAY_SPEED_MULTIPLIERS",
    "SensorHealthAssessment",
    "SensorHealthState",
    "SlowOrder",
    "SpeedEnforcementResult",
    "TelemetryListener",
    "TelemetrySnapshot",
    "TelemetryStore",
    "TimetableStopDTO",
    "TrainPosition",
    "TrainRecord",
    "TrainTimetableDTO",
]
