"""Core domain DTOs, error types, and defensive coercion helpers (Layer 2 pure stdlib)."""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Any, Dict, Optional, Tuple

from railmon.domain.enums import AlertCategory, AlertSeverity, SSEEventType

MAX_SSE_FRAME_BYTES: int = 4 * 1024 * 1024  # 4 MiB hard cap per SSE frame (PY-MISRA-02)
MAX_HISTORY_TRAINS_PER_FRAME: int = 500
MAX_HISTORY_POINTS_PER_TRAIN: int = 50
MAX_GHOSTS_PER_FRAME: int = 500
MAX_DELAY_UPDATES_PER_FRAME: int = 500
MIN_VALID_DELAY_MIN: int = -120
MAX_VALID_DELAY_MIN: int = 1440


class RailwayAPIError(IOError):
    """Base exception raised when a RailwayGovClient API operation fails."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


def _safe_float(val: Any, default: float = 0.0) -> float:
    """Safely coerce any value to a finite float, returning default on failure."""
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
        if math.isnan(num) or math.isinf(num):
            return default
        return num
    except (ValueError, TypeError):
        return default


def _safe_optional_float(val: Any) -> Optional[float]:
    """Safely coerce a value to an optional finite float, returning None on failure."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        if math.isnan(num) or math.isinf(num):
            return None
        return num
    except (ValueError, TypeError):
        return None


def _safe_int(val: Any, default: int = 0) -> int:
    """Safely coerce a value to an int (including float strings like '5.0'), returning default on failure."""
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        try:
            num = float(val)
            if math.isnan(num) or math.isinf(num):
                return default
            return int(num)
        except (ValueError, TypeError):
            return default


def _safe_optional_int(val: Any) -> Optional[int]:
    """Safely coerce a value to an optional int, returning None on failure."""
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        try:
            num = float(val)
            if math.isnan(num) or math.isinf(num):
                return None
            return int(num)
        except (ValueError, TypeError):
            return None


def _safe_optional_str(val: Any) -> Optional[str]:
    """Safely coerce a value to an optional trimmed string, returning None if empty."""
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def _parse_iso_utc_epoch(raw_ts: Any) -> Optional[float]:
    """Parse an ISO-8601 timestamp string into finite UTC POSIX epoch seconds."""
    if not raw_ts or not isinstance(raw_ts, str):
        return None
    cleaned = raw_ts.strip()
    if not cleaned:
        return None
    try:
        if cleaned.endswith(("Z", "z")):
            cleaned = cleaned[:-1] + "+00:00"
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        epoch = dt.timestamp()
        return epoch if math.isfinite(epoch) and epoch > 0.0 else None
    except (ValueError, TypeError, OverflowError):
        return None


@dataclass
class TrainPosition:
    """Validated real-time train position observation."""

    id: str
    train_number: str
    locomotive_number: Optional[str]
    name: Optional[str]
    train_type: Optional[str]
    service_type: Optional[str]
    status: str
    origin: Optional[str]
    destination: Optional[str]
    next_station: Optional[str]
    speed: float  # km/h
    course: float  # degrees
    track_heading: float
    lat: float
    lng: float
    altitude: Optional[float]
    delay: int  # minutes
    progress: Optional[float]  # 0.0 to 1.0
    chainage_m: Optional[int]
    corridor: Optional[str]
    distance_to_destination_m: Optional[int]
    timestamp: Optional[str]
    schedule_id: Optional[str]

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TrainPosition":
        """Construct a validated TrainPosition from a raw API/SSE dictionary."""
        if not isinstance(data, dict):
            raise TypeError(f"TrainPosition payload must be a dict, got {type(data).__name__}")

        lat_raw = data.get("lat")
        lng_raw = data.get("lng")
        if lat_raw is None or lng_raw is None or isinstance(lat_raw, bool) or isinstance(lng_raw, bool):
            raise ValueError(
                "TrainPosition payload missing required coordinates ('lat' and 'lng' must not be None)"
            )

        try:
            lat = float(lat_raw)
            lng = float(lng_raw)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Non-numeric coordinates: lat={lat_raw!r}, lng={lng_raw!r}") from exc

        if math.isnan(lat) or math.isinf(lat) or not (-90.0 <= lat <= 90.0):
            raise ValueError(f"Latitude out of bounds [-90.0, 90.0]: {lat}")
        if math.isnan(lng) or math.isinf(lng) or not (-180.0 <= lng <= 180.0):
            raise ValueError(f"Longitude out of bounds [-180.0, 180.0]: {lng}")

        speed = max(0.0, _safe_float(data.get("speed"), default=0.0))
        status = "Κανονική" if speed > 5.0 else "Στάση"
        raw_course = data.get("course") if data.get("course") is not None else data.get("bearing")
        course = _safe_float(raw_course, default=0.0) % 360.0
        track_heading = _safe_float(data.get("trackHeading"), default=0.0) % 360.0
        delay = _safe_int(data.get("delay"), default=0)

        train_id = str(data.get("id") or data.get("_id") or "").strip()
        train_num = str(data.get("trainNumber") or data.get("name") or "Unknown").strip() or "Unknown"

        return cls(
            id=train_id,
            train_number=train_num,
            locomotive_number=_safe_optional_str(data.get("locomotiveNumber")),
            name=_safe_optional_str(data.get("name")),
            train_type=_safe_optional_str(data.get("trainType")),
            service_type=_safe_optional_str(data.get("serviceType")),
            status=status,
            origin=_safe_optional_str(data.get("origin")),
            destination=_safe_optional_str(data.get("destination")),
            next_station=_safe_optional_str(data.get("nextStation")),
            speed=speed,
            course=course,
            track_heading=track_heading,
            lat=lat,
            lng=lng,
            altitude=_safe_optional_float(data.get("altitude")),
            delay=delay,
            progress=_safe_optional_float(data.get("progress")),
            chainage_m=_safe_optional_int(data.get("chainage_m")),
            corridor=_safe_optional_str(data.get("corridor")),
            distance_to_destination_m=_safe_optional_int(data.get("distanceToDestination_m")),
            timestamp=_safe_optional_str(data.get("timestamp")),
            schedule_id=_safe_optional_str(data.get("scheduleId")),
        )


@dataclass(frozen=True)
class CabStreamInfo:
    """Metadata describing a live locomotive forward cab video stream."""

    train_number: str
    has_stream: bool
    status: str  # "ONLINE", "OFFLINE", "UNAVAILABLE", "ERROR"
    stream_type: str = "hls"
    playlist_url: Optional[str] = None
    locomotive_id: Optional[str] = None
    camera_position: str = "FORWARD_CAB"
    resolution: Optional[str] = None
    fps: Optional[int] = None
    bitrate_kbps: Optional[int] = None
    latency_sec: Optional[float] = None
    error_message: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert CabStreamInfo to a serializable dictionary."""
        return {
            "trainNumber": self.train_number,
            "locomotiveId": self.locomotive_id,
            "hasStream": self.has_stream,
            "status": self.status,
            "cameraPosition": self.camera_position,
            "streamType": self.stream_type,
            "playlistUrl": self.playlist_url,
            "resolution": self.resolution,
            "fps": self.fps,
            "bitrateKbps": self.bitrate_kbps,
            "latencySec": self.latency_sec,
            "errorMessage": self.error_message,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], default_train_number: str = "") -> "CabStreamInfo":
        """Construct CabStreamInfo defensively from an API payload dictionary."""
        raw_has_stream = data.get("hasStream", False)
        raw_url = data.get("playlistUrl") or data.get("url")
        has_stream = bool(raw_has_stream and raw_url)
        status = str(data.get("status", "ONLINE" if has_stream else "UNAVAILABLE")).upper()
        return cls(
            train_number=str(data.get("trainNumber") or default_train_number),
            has_stream=has_stream,
            status=status,
            stream_type=str(data.get("streamType", "hls")).lower(),
            playlist_url=str(raw_url) if raw_url else None,
            locomotive_id=str(data["locomotiveId"]) if data.get("locomotiveId") else None,
            camera_position=str(data.get("cameraPosition", "FORWARD_CAB")),
            resolution=str(data["resolution"]) if data.get("resolution") else None,
            fps=_safe_optional_int(data.get("fps")),
            bitrate_kbps=_safe_optional_int(data.get("bitrateKbps")),
            latency_sec=_safe_optional_float(data.get("latencySec")),
            error_message=str(data["message"]) if data.get("message") else None,
        )

    @classmethod
    def unavailable(
        cls, train_number: str, message: str = "No video stream available."
    ) -> "CabStreamInfo":
        """Factory for unavailable stream response."""
        return cls(
            train_number=train_number,
            has_stream=False,
            status="UNAVAILABLE",
            error_message=message,
        )


@dataclass(frozen=True)
class TrainHistoryPoint:
    """Single trailing breadcrumb point delivered by SSE event: trainHistory."""

    lat: float
    lng: float
    timestamp_epoch: float
    speed: float = 0.0
    course: Optional[float] = None
    track_heading: Optional[float] = None
    iso_timestamp: Optional[str] = None

    @classmethod
    def from_dict(
        cls,
        data: Dict[str, Any],
        fallback_epoch: float,
    ) -> "TrainHistoryPoint":
        """Defensively parse and validate a trainHistory point dictionary."""
        if not isinstance(data, dict):
            raise TypeError(
                f"TrainHistoryPoint payload must be a dict, got {type(data).__name__}"
            )

        lat = _safe_optional_float(data.get("lat"))
        lng = _safe_optional_float(data.get("lng"))
        if lat is None or lng is None:
            raise ValueError("TrainHistoryPoint missing finite lat/lng")
        if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
            raise ValueError(f"TrainHistoryPoint out of WGS84 bounds: ({lat}, {lng})")
        if abs(lat) < 1e-9 and abs(lng) < 1e-9:
            raise ValueError("TrainHistoryPoint at Null Island (0.0, 0.0) rejected")

        iso_ts = _safe_optional_str(
            data.get("ts") or data.get("timestamp") or data.get("receivedAt")
        )
        parsed_epoch = _parse_iso_utc_epoch(iso_ts)
        if parsed_epoch is None:
            parsed_epoch = _parse_iso_utc_epoch(data.get("receivedAt"))
        epoch = parsed_epoch if parsed_epoch is not None else float(fallback_epoch)
        if not math.isfinite(epoch):
            epoch = float(fallback_epoch)

        speed = max(0.0, _safe_float(data.get("speed"), default=0.0))
        raw_course = _safe_optional_float(data.get("course"))
        course = (raw_course % 360.0) if raw_course is not None else None
        raw_heading = _safe_optional_float(data.get("trackHeading"))
        track_heading = (raw_heading % 360.0) if raw_heading is not None else None

        return cls(
            lat=lat,
            lng=lng,
            timestamp_epoch=epoch,
            speed=speed,
            course=course,
            track_heading=track_heading,
            iso_timestamp=iso_ts,
        )


@dataclass(frozen=True)
class GhostTrain:
    """In-progress scheduled run lacking live GPS telemetry (SSE event: scheduleCards)."""

    id: str
    train_number: str
    schedule_id: Optional[str]
    schedule_number: Optional[str]
    name: Optional[str]
    service_type: Optional[str]
    category: Optional[str]
    origin: Optional[str]
    destination: Optional[str]
    corridor: Optional[str]
    scheduled_departure: Optional[str]
    scheduled_arrival: Optional[str]
    delay: int
    progress: Optional[float]
    schedule_status: str = "in_progress"
    gps_status: str = "none"
    signal_status: str = "none"
    timestamp: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GhostTrain":
        """Defensively parse a scheduleCards ghost object."""
        if not isinstance(data, dict):
            raise TypeError(f"GhostTrain payload must be a dict, got {type(data).__name__}")

        schedule_id = _safe_optional_str(data.get("scheduleId") or data.get("_id"))
        train_num = _safe_optional_str(data.get("trainNumber") or data.get("name"))
        raw_id = _safe_optional_str(data.get("id"))
        if raw_id is None:
            if schedule_id is not None:
                raw_id = f"schedule:{schedule_id}"
            elif train_num is not None:
                raw_id = f"ghost:{train_num}"
        if not raw_id:
            raise ValueError("GhostTrain missing id, scheduleId, and trainNumber")

        resolved_num = train_num or raw_id
        raw_delay = _safe_int(data.get("delay"), default=0)
        delay = max(MIN_VALID_DELAY_MIN, min(MAX_VALID_DELAY_MIN, raw_delay))

        raw_prog = _safe_optional_float(data.get("progress"))
        progress = max(0.0, min(1.0, raw_prog)) if raw_prog is not None else None

        return cls(
            id=raw_id,
            train_number=resolved_num,
            schedule_id=schedule_id,
            schedule_number=_safe_optional_str(data.get("scheduleNumber")),
            name=_safe_optional_str(data.get("name")),
            service_type=_safe_optional_str(data.get("serviceType")),
            category=_safe_optional_str(data.get("category")),
            origin=_safe_optional_str(data.get("origin")),
            destination=_safe_optional_str(data.get("destination")),
            corridor=_safe_optional_str(data.get("corridor")),
            scheduled_departure=_safe_optional_str(data.get("scheduledDeparture")),
            scheduled_arrival=_safe_optional_str(data.get("scheduledArrival")),
            delay=delay,
            progress=progress,
            schedule_status=_safe_optional_str(data.get("scheduleStatus")) or "in_progress",
            gps_status=_safe_optional_str(data.get("gpsStatus")) or "none",
            signal_status=_safe_optional_str(data.get("signalStatus")) or "none",
            timestamp=_safe_optional_str(data.get("timestamp")),
        )


@dataclass(frozen=True)
class DelayUpdate:
    """Incremental train delay delta delivered by SSE event: delayUpdates."""

    train_number: str
    delay: int
    train_id: Optional[str] = None
    schedule_id: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DelayUpdate":
        """Defensively parse a delayUpdates item with finite delay bounds."""
        if not isinstance(data, dict):
            raise TypeError(f"DelayUpdate payload must be a dict, got {type(data).__name__}")

        train_num = _safe_optional_str(data.get("trainNumber"))
        train_id = _safe_optional_str(data.get("trainId") or data.get("id"))
        schedule_id = _safe_optional_str(data.get("scheduleId"))
        if not (train_num or train_id or schedule_id):
            raise ValueError("DelayUpdate missing trainNumber, trainId, and scheduleId")

        raw_delay = _safe_optional_int(data.get("delay"))
        if raw_delay is None:
            raise ValueError("DelayUpdate missing finite integer delay")
        clamped_delay = max(MIN_VALID_DELAY_MIN, min(MAX_VALID_DELAY_MIN, raw_delay))

        return cls(
            train_number=train_num or "",
            delay=clamped_delay,
            train_id=train_id,
            schedule_id=schedule_id,
        )


@dataclass(frozen=True)
class SSEFrame:
    """Immutable multiplexed frame decoded from /api/train-stream (F-10.1)."""

    event_type: SSEEventType
    positions: Tuple[TrainPosition, ...] = ()
    history: Tuple[Tuple[str, Tuple[TrainHistoryPoint, ...]], ...] = ()
    ghosts: Tuple[GhostTrain, ...] = ()
    delays: Tuple[DelayUpdate, ...] = ()
    error_message: Optional[str] = None
    received_at: float = 0.0


def _validate_threshold_triple(
    name: str,
    careful: float,
    warning: float,
    critical: float,
) -> None:
    """Validate that a threshold triple is finite and monotonically non-decreasing."""
    vals = (careful, warning, critical)
    for val in vals:
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError(f"Threshold '{name}' values must be finite numbers, got {vals!r}")
    if not (careful <= warning <= critical):
        raise ValueError(
            f"Threshold '{name}' must satisfy careful <= warning <= critical, got {vals!r}"
        )


def evaluate_threshold(
    value: float,
    careful: float,
    warning: float,
    critical: float,
) -> AlertSeverity:
    """Classify a numeric metric into OK, CAREFUL, WARNING, or CRITICAL."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return AlertSeverity.OK
    val = float(value)
    if val >= critical:
        return AlertSeverity.CRITICAL
    if val >= warning:
        return AlertSeverity.WARNING
    if val >= careful:
        return AlertSeverity.CAREFUL
    return AlertSeverity.OK


@dataclass(frozen=True)
class ThresholdConfig:
    """Immutable tiered threshold configuration for operational alerts (G5)."""

    delay_careful_min: float = 3.0
    delay_warning_min: float = 10.0
    delay_critical_min: float = 20.0
    stale_careful_sec: float = 30.0
    stale_warning_sec: float = 90.0
    stale_critical_sec: float = 180.0
    overspeed_careful_kmh: float = 0.0
    overspeed_warning_kmh: float = 10.0
    overspeed_critical_kmh: float = 20.0

    def __post_init__(self) -> None:
        _validate_threshold_triple(
            "delay_min",
            self.delay_careful_min,
            self.delay_warning_min,
            self.delay_critical_min,
        )
        _validate_threshold_triple(
            "stale_sec",
            self.stale_careful_sec,
            self.stale_warning_sec,
            self.stale_critical_sec,
        )
        _validate_threshold_triple(
            "overspeed_kmh",
            self.overspeed_careful_kmh,
            self.overspeed_warning_kmh,
            self.overspeed_critical_kmh,
        )

    def evaluate_delay(self, delay_min: float) -> AlertSeverity:
        """Evaluate delay in minutes against tiered delay thresholds."""
        return evaluate_threshold(
            delay_min,
            self.delay_careful_min,
            self.delay_warning_min,
            self.delay_critical_min,
        )

    def evaluate_stale(self, elapsed_sec: float) -> AlertSeverity:
        """Evaluate telemetry silence age in seconds against tiered stale thresholds."""
        return evaluate_threshold(
            elapsed_sec,
            self.stale_careful_sec,
            self.stale_warning_sec,
            self.stale_critical_sec,
        )

    def evaluate_overspeed(self, delta_kmh: float) -> AlertSeverity:
        """Evaluate speed exceedance in km/h above limit against tiered thresholds."""
        return evaluate_threshold(
            delta_kmh,
            self.overspeed_careful_kmh,
            self.overspeed_warning_kmh,
            self.overspeed_critical_kmh,
        )


@dataclass(frozen=True)
class AlertLogEntry:
    """Immutable alert transition record stored in AlertHistoryLog (G5)."""

    entry_id: int
    timestamp: float
    severity: AlertSeverity
    category: AlertCategory
    source_key: str
    headline: str
    message: str
    train_id: Optional[str] = None
    train_number: Optional[str] = None
    previous_severity: Optional[AlertSeverity] = None
    resolved_at: Optional[float] = None

    @property
    def is_active(self) -> bool:
        """True while the alert condition has not yet resolved."""
        return self.resolved_at is None

    def to_dict(self) -> Dict[str, Any]:
        """Serialize alert entry to a strict RFC 8259 JSON-compatible dictionary."""
        ts = float(self.timestamp) if math.isfinite(self.timestamp) else 0.0
        res = (
            round(float(self.resolved_at), 3)
            if self.resolved_at is not None and math.isfinite(self.resolved_at)
            else None
        )
        return {
            "entry_id": int(self.entry_id),
            "timestamp": round(ts, 3),
            "severity": self.severity.value,
            "category": self.category.value,
            "source_key": self.source_key,
            "train_id": self.train_id,
            "train_number": self.train_number,
            "headline": self.headline,
            "message": self.message,
            "previous_severity": (
                self.previous_severity.value if self.previous_severity is not None else None
            ),
            "resolved_at": res,
            "is_active": self.is_active,
        }
