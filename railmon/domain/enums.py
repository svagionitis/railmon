"""Domain enumerations for railmon (Layer 2 pure stdlib)."""

from enum import Enum, auto, unique
from types import MappingProxyType
from typing import Mapping, Tuple


class TelemetrySource(Enum):
    """Source stream for train positions."""

    LIVE = "live"
    DEMO = "demo"
    REPLAY = "replay"


class RecordingMode(Enum):
    """SQLite telemetry persistence mode."""

    DISABLED = "disabled"
    ENABLED = "enabled"


class DeadbandFilterMode(Enum):
    """Deadband filtering mode for stationary coordinate noise suppression."""

    ENABLED = "enabled"
    DISABLED = "disabled"


class OutputVerbosity(Enum):
    """Console output verbosity level."""

    NORMAL = "normal"
    QUIET = "quiet"


class GlyphMode(Enum):
    """Terminal character set rendering mode."""

    AUTO = "auto"
    UTF8 = "utf8"
    ASCII = "ascii"


class SSEEventType(Enum):
    """Supported multiplexed SSE event channels from /api/train-stream (F-10.1)."""

    TRAIN_POSITIONS_UX = "trainPositionsUx"
    TRAIN_POSITIONS = "trainPositions"
    TRAIN_HISTORY = "trainHistory"
    SCHEDULE_CARDS = "scheduleCards"
    DELAY_UPDATES = "delayUpdates"
    ERROR = "error"


class ConnectionStatus(Enum):
    """Network connection state of the telemetry stream."""

    DISCONNECTED = auto()
    CONNECTING = auto()
    CONNECTED = auto()
    RECONNECTING = auto()
    PAUSED = auto()
    ERROR = auto()


@unique
class ThemeProfile(Enum):
    """Available visual color theme profiles."""

    AZURE = "azure"
    AMBER = "amber"
    MATRIX = "matrix"
    SOLARIZED = "solarized"
    MONOCHROME = "monochrome"
    LIGHT = "light"


_THEME_CYCLE_ORDER: Tuple[ThemeProfile, ...] = (
    ThemeProfile.AZURE,
    ThemeProfile.AMBER,
    ThemeProfile.MATRIX,
    ThemeProfile.SOLARIZED,
    ThemeProfile.MONOCHROME,
    ThemeProfile.LIGHT,
)


def get_next_theme(current: ThemeProfile) -> ThemeProfile:
    """Return the next theme profile in the deterministic cycle order."""
    if not isinstance(current, ThemeProfile):
        raise TypeError(f"Expected ThemeProfile enum, got {type(current).__name__}: {current}")
    idx = _THEME_CYCLE_ORDER.index(current)
    return _THEME_CYCLE_ORDER[(idx + 1) % len(_THEME_CYCLE_ORDER)]


@unique
class LayoutMode(Enum):
    """TUI pane layout density mode (G8)."""

    FULL = "full"
    COMPACT_ROSTER = "compact_roster"
    COMPACT_MAP = "compact_map"


_LAYOUT_CYCLE_ORDER: Tuple[LayoutMode, ...] = (
    LayoutMode.FULL,
    LayoutMode.COMPACT_ROSTER,
    LayoutMode.COMPACT_MAP,
)


def get_next_layout_mode(current: LayoutMode) -> LayoutMode:
    """Return the next TUI layout mode in the deterministic cycle order."""
    if not isinstance(current, LayoutMode):
        raise TypeError(f"Expected LayoutMode enum, got {type(current).__name__}: {current}")
    idx = _LAYOUT_CYCLE_ORDER.index(current)
    return _LAYOUT_CYCLE_ORDER[(idx + 1) % len(_LAYOUT_CYCLE_ORDER)]


@unique
class AlertSeverity(str, Enum):
    """Unified Glances-inspired four-tier operational alert severity (G5)."""

    OK = "OK"
    CAREFUL = "CAREFUL"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


SEVERITY_RANK: Mapping[AlertSeverity, int] = MappingProxyType(
    {
        AlertSeverity.OK: 0,
        AlertSeverity.CAREFUL: 1,
        AlertSeverity.WARNING: 2,
        AlertSeverity.CRITICAL: 3,
    }
)


def severity_rank(severity: AlertSeverity) -> int:
    """Return deterministic integer rank for an AlertSeverity (OK=0 .. CRITICAL=3)."""
    if not isinstance(severity, AlertSeverity):
        raise TypeError(f"Expected AlertSeverity enum, got {type(severity).__name__}")
    return SEVERITY_RANK[severity]


@unique
class AlertCategory(str, Enum):
    """Operational domain category for unified alert history log entries (G5)."""

    DELAY = "delay"
    CONFLICT = "conflict"
    SENSOR_HEALTH = "sensor_health"
    SPEED = "speed"
    WATCHDOG = "watchdog"
    SYSTEM = "system"
