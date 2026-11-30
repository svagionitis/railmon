"""Train trip watchdog evaluator, proximity ETA, and train matching (Layer 3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import logging
import math
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from railmon.domain.enums import AlertSeverity
from railmon.topology.geometry import GeoPoint, StationNode, haversine_distance, haversine_distance_km
from railmon.topology.loader import load_stations, resolve_station_for_cli

logger = logging.getLogger("railmon.alerts.evaluator")

class WatchTriggerType(str, Enum):
    """Event triggers evaluated by the train watchdog engine."""

    DEPARTURE = "departure"
    DELAY_INCREASE = "delay_increase"
    DELAY_REDUCED = "delay_reduced"
    PROXIMITY_DISTANCE = "proximity_distance"
    PROXIMITY_ETA = "proximity_eta"
    ARRIVAL = "arrival"
    TELEMETRY_LOST = "telemetry_lost"
    SENSOR_FROZEN = "sensor_frozen"
    CONFLICT_CRITICAL = "conflict_critical"
    CONFLICT_WARNING = "conflict_warning"

    def to_alert_severity(self) -> AlertSeverity:
        """Map WatchTriggerType to unified Layer 2 AlertSeverity (G5)."""
        if self in (
            WatchTriggerType.CONFLICT_CRITICAL,
            WatchTriggerType.TELEMETRY_LOST,
            WatchTriggerType.SENSOR_FROZEN,
        ):
            return AlertSeverity.CRITICAL
        if self in (WatchTriggerType.CONFLICT_WARNING, WatchTriggerType.DELAY_INCREASE):
            return AlertSeverity.WARNING
        if self in (WatchTriggerType.PROXIMITY_DISTANCE, WatchTriggerType.PROXIMITY_ETA):
            return AlertSeverity.CAREFUL
        return AlertSeverity.OK


class NotificationChannel(str, Enum):
    """Delivery mechanisms for push alert dispatches."""

    BELL = "bell"
    DESKTOP = "desktop"
    WEBHOOK = "webhook"
    TUI_TOAST = "tui_toast"


class WebhookFormat(str, Enum):
    """Payload serialization dialect for outbound HTTP alerts."""

    AUTO = "auto"
    GENERIC = "generic"
    TELEGRAM = "telegram"
    DISCORD = "discord"
    SLACK = "slack"


@dataclass(frozen=True)
class WatchConfig:
    """Immutable operational configuration for a train watch session.

    Attributes:
        train_number: Commercial train identifier (e.g. 'IC 52', '1597').
        destination_station: User-specified destination station query.
        destination_point: Resolved geographic coordinate of destination station.
        destination_name: Resolved canonical destination station display name.
        notify_eta_minutes: ETA threshold in minutes to trigger proximity alert.
        notify_distance_km: Distance threshold in km to trigger proximity alert.
        delay_delta_threshold_min: Delay change threshold in minutes triggering alert.
        poll_interval_sec: Seconds between telemetry evaluation loops.
        telemetry_timeout_sec: Seconds of missing telemetry before alerting drop.
        enable_bell: Enable terminal audio bell alerts.
        enable_desktop: Enable OS native desktop notifications.
        webhook_url: Target URL for push webhooks.
        webhook_format: Serialization dialect for webhook payload.
        webhook_token: Optional authentication token or secret.
        webhook_chat_id: Optional Telegram chat identifier.
        exit_on_arrival: If True, watchdog terminates when destination is reached.
        cooldown_delay_alert_sec: Seconds between successive delay alerts.
    """

    train_number: str
    destination_station: Optional[str] = None
    destination_point: Optional[GeoPoint] = None
    destination_name: Optional[str] = None
    notify_eta_minutes: float = 15.0
    notify_distance_km: float = 15.0
    delay_delta_threshold_min: float = 3.0
    poll_interval_sec: float = 2.0
    telemetry_timeout_sec: float = 180.0
    enable_bell: bool = True
    enable_desktop: bool = True
    webhook_url: Optional[str] = None
    webhook_format: WebhookFormat = WebhookFormat.AUTO
    webhook_token: Optional[str] = None
    webhook_chat_id: Optional[str] = None
    exit_on_arrival: bool = True
    cooldown_delay_alert_sec: float = 300.0


@dataclass(frozen=True)
class WatchAlertEvent:
    """Dispatched alert event payload emitted by the watchdog."""

    timestamp: str
    train_number: str
    trigger_type: WatchTriggerType
    headline: str
    message: str
    current_speed_kmh: float
    current_delay_min: float
    delay_delta_min: float
    distance_to_dest_km: Optional[float] = None
    eta_dest_minutes: Optional[float] = None
    destination_name: Optional[str] = None
    current_lat: Optional[float] = None
    current_lng: Optional[float] = None
    severity: Optional[AlertSeverity] = None

    @property
    def resolved_severity(self) -> AlertSeverity:
        """Return explicit severity or derive deterministically from trigger_type."""
        if self.severity is not None:
            return self.severity
        return self.trigger_type.to_alert_severity()

    def to_dict(self) -> Dict[str, Any]:
        """Serialize event to a JSON-compatible dictionary."""
        return {
            "timestamp": self.timestamp,
            "train_number": self.train_number,
            "trigger_type": self.trigger_type.value,
            "severity": self.resolved_severity.value,
            "headline": self.headline,
            "message": self.message,
            "current_speed_kmh": round(self.current_speed_kmh, 1),
            "current_delay_min": round(self.current_delay_min, 1),
            "delay_delta_min": round(self.delay_delta_min, 1),
            "distance_to_dest_km": (
                round(self.distance_to_dest_km, 2)
                if self.distance_to_dest_km is not None
                else None
            ),
            "eta_dest_minutes": (
                round(self.eta_dest_minutes, 1)
                if self.eta_dest_minutes is not None
                else None
            ),
            "destination_name": self.destination_name,
            "current_lat": (
                round(self.current_lat, 5) if self.current_lat is not None else None
            ),
            "current_lng": (
                round(self.current_lng, 5) if self.current_lng is not None else None
            ),
        }


@dataclass
class WatchState:
    """Mutable tracking state for a monitored train."""

    train_number: str
    is_active: bool = False
    has_departed: bool = False
    initial_delay: Optional[float] = None
    last_known_delay: float = 0.0
    last_delay_alert_time: float = 0.0
    last_delay_alert_val: float = 0.0
    distance_alert_fired: bool = False
    eta_alert_fired: bool = False
    arrival_alert_fired: bool = False
    telemetry_lost_fired: bool = False
    sensor_frozen_fired: bool = False
    last_moved_point: Optional[GeoPoint] = None
    last_moved_time: float = 0.0
    last_telemetry_time: float = 0.0
    last_known_speed: float = 0.0
    smoothed_speed: float = 0.0
    last_point: Optional[GeoPoint] = None
    initial_point: Optional[GeoPoint] = None
    consecutive_missing_frames: int = 0
    total_alerts_dispatched: int = 0
    route_name: Optional[str] = None
    next_station: Optional[str] = None


def normalize_train_query(query: str) -> str:
    """Normalize train identifier for robust matching (e.g. 'IC 52' -> 'IC52')."""
    return re.sub(r"[\s\-_]", "", str(query)).upper()


def matches_train_number(
    candidate_train_no: Optional[str],
    candidate_id: Optional[str],
    target_query: str,
) -> bool:
    """Check if candidate train matches target query with strict/anchored Greek rail matching."""
    target_norm = normalize_train_query(target_query)
    if not target_norm:
        return False

    c_num_norm = normalize_train_query(candidate_train_no or "")
    if c_num_norm and c_num_norm == target_norm:
        return True

    c_id_norm = normalize_train_query(candidate_id or "")
    if c_id_norm and c_id_norm == target_norm:
        return True

    # Bare-digit query (e.g. '52') matches anchored prefix+digits (e.g. 'IC52', '052'),
    # and prefixed query (e.g. 'IC52') matches bare-digit candidate ('52'), never 'IC520', 'R52', '5', or '2'.
    target_match = re.match(r"^([A-Z]*)0*(\d+)$", target_norm)
    if target_match:
        t_prefix, t_digits = target_match.group(1), target_match.group(2)
        for cand in (c_num_norm, c_id_norm):
            if not cand:
                continue
            c_match = re.match(r"^([A-Z]*)0*(\d+)$", cand)
            if c_match and c_match.group(2) == t_digits:
                c_prefix = c_match.group(1)
                if not t_prefix or not c_prefix or t_prefix == c_prefix:
                    return True

    return False


def parse_notify_minutes(val: Union[str, float, int]) -> float:
    """Parse ETA notify threshold string such as '15m', '15 min', or float/int."""
    if isinstance(val, (int, float)):
        return max(0.5, float(val))
    s = str(val).strip().lower()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(?:m|min|mins)?$", s)
    if m:
        return max(0.5, float(m.group(1)))
    try:
        return max(0.5, float(s))
    except ValueError:
        return 15.0


def resolve_destination_station(
    query: Optional[str],
    stations: Optional[Dict[str, StationNode]] = None,
) -> Tuple[Optional[StationNode], Optional[str]]:
    """Resolve destination station query to canonical StationNode and clean name."""
    if not query or not str(query).strip():
        return None, None
    clean = str(query).strip()
    stn_map = stations if stations is not None else load_stations()
    resolved, _ = resolve_station_for_cli(clean, stn_map)
    if resolved:
        name = resolved.name_el or resolved.name_en or resolved.id
        return resolved, name
    return None, clean


class WatchdogEvaluator:
    """Stateful evaluator processing telemetry and firing watchdog alert triggers."""

    def __init__(
        self,
        config: WatchConfig,
        stations: Optional[Dict[str, StationNode]] = None,
    ) -> None:
        self.stations = stations if stations is not None else load_stations()

        # Resolve destination station if not explicitly supplied with coordinate
        dest_pt = config.destination_point
        dest_nm = config.destination_name
        if config.destination_station and dest_pt is None:
            resolved_stn, canonical_name = resolve_destination_station(
                config.destination_station, self.stations
            )
            if resolved_stn:
                dest_pt = resolved_stn.point
                dest_nm = canonical_name or resolved_stn.name_en

        self.config = WatchConfig(
            train_number=config.train_number,
            destination_station=config.destination_station,
            destination_point=dest_pt,
            destination_name=dest_nm,
            notify_eta_minutes=config.notify_eta_minutes,
            notify_distance_km=config.notify_distance_km,
            delay_delta_threshold_min=config.delay_delta_threshold_min,
            poll_interval_sec=config.poll_interval_sec,
            telemetry_timeout_sec=config.telemetry_timeout_sec,
            enable_bell=config.enable_bell,
            enable_desktop=config.enable_desktop,
            webhook_url=config.webhook_url,
            webhook_format=config.webhook_format,
            webhook_token=config.webhook_token,
            webhook_chat_id=config.webhook_chat_id,
            exit_on_arrival=config.exit_on_arrival,
            cooldown_delay_alert_sec=config.cooldown_delay_alert_sec,
        )

        self.state = WatchState(train_number=self.config.train_number)
        self._lock = threading.Lock()

    def _eval_departure_trigger(
        self,
        now_iso: str,
        spd: float,
        dly: float,
        cur_pt: Optional[GeoPoint],
        lat: Optional[float],
        lng: Optional[float],
    ) -> Optional[WatchAlertEvent]:
        """Evaluate departure confirmation trigger (caller holds _lock)."""
        st = self.state
        if st.has_departed:
            return None
        has_moved = False
        if st.initial_point is not None and cur_pt is not None:
            if haversine_distance_km(st.initial_point, cur_pt) >= 0.25:
                has_moved = True
        if spd < 5.0 and not has_moved:
            return None
        st.has_departed = True
        dep_headline = f"DEPARTURE: Train {self.config.train_number} Departed"
        dep_msg = (
            f"Train {self.config.train_number} has confirmed departure "
            f"(Speed: {spd:.1f} km/h, Delay: {int(dly):+d}m)."
        )
        return WatchAlertEvent(
            timestamp=now_iso,
            train_number=self.config.train_number,
            trigger_type=WatchTriggerType.DEPARTURE,
            headline=dep_headline,
            message=dep_msg,
            current_speed_kmh=spd,
            current_delay_min=dly,
            delay_delta_min=0.0,
            distance_to_dest_km=None,
            eta_dest_minutes=None,
            destination_name=self.config.destination_name,
            current_lat=lat,
            current_lng=lng,
        )

    def _eval_delay_trigger(
        self,
        now_ts: float,
        now_iso: str,
        spd: float,
        dly: float,
        lat: Optional[float],
        lng: Optional[float],
    ) -> Optional[WatchAlertEvent]:
        """Evaluate delay spike or recovery trigger (caller holds _lock)."""
        st = self.state
        delay_delta = dly - st.last_delay_alert_val
        cooldown_elapsed = (
            now_ts - st.last_delay_alert_time
        ) >= self.config.cooldown_delay_alert_sec
        if not cooldown_elapsed:
            return None

        if delay_delta >= self.config.delay_delta_threshold_min:
            st.last_delay_alert_val = dly
            st.last_delay_alert_time = now_ts
            return WatchAlertEvent(
                timestamp=now_iso,
                train_number=self.config.train_number,
                trigger_type=WatchTriggerType.DELAY_INCREASE,
                headline=f"DELAY INCREASE: Train {self.config.train_number} (+{int(delay_delta)}m)",
                message=(
                    f"Train {self.config.train_number} delay increased by {int(delay_delta)}m "
                    f"to +{int(dly)}m (Speed: {spd:.1f} km/h)."
                ),
                current_speed_kmh=spd,
                current_delay_min=dly,
                delay_delta_min=delay_delta,
                distance_to_dest_km=None,
                eta_dest_minutes=None,
                destination_name=self.config.destination_name,
                current_lat=lat,
                current_lng=lng,
            )

        if delay_delta <= -self.config.delay_delta_threshold_min:
            st.last_delay_alert_val = dly
            st.last_delay_alert_time = now_ts
            return WatchAlertEvent(
                timestamp=now_iso,
                train_number=self.config.train_number,
                trigger_type=WatchTriggerType.DELAY_REDUCED,
                headline=f"DELAY REDUCED: Train {self.config.train_number} ({int(delay_delta)}m)",
                message=(
                    f"Train {self.config.train_number} recovered {abs(int(delay_delta))}m of delay "
                    f"(Current delay: {int(dly):+d}m, Speed: {spd:.1f} km/h)."
                ),
                current_speed_kmh=spd,
                current_delay_min=dly,
                delay_delta_min=delay_delta,
                distance_to_dest_km=None,
                eta_dest_minutes=None,
                destination_name=self.config.destination_name,
                current_lat=lat,
                current_lng=lng,
            )
        return None

    def evaluate_position(
        self,
        pos: Any,
        now: Optional[float] = None,
    ) -> List[WatchAlertEvent]:
        """Evaluate a candidate TrainPosition and generate alert events if triggers trip.

        Args:
            pos: TrainPosition instance or compatible object.
            now: Current monotonic/wall time timestamp for deterministic testing.

        Returns:
            List of WatchAlertEvent objects triggered by this update.
        """
        now_ts = time.time() if now is None else now
        now_iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts))

        # Check train number matching
        t_num = getattr(pos, "train_number", None) or getattr(pos, "id", "")
        t_id = getattr(pos, "id", "")
        if not matches_train_number(t_num, t_id, self.config.train_number):
            return []

        events: List[WatchAlertEvent] = []

        with self._lock:
            st = self.state
            st.is_active = True
            st.consecutive_missing_frames = 0
            st.telemetry_lost_fired = False

            spd = float(getattr(pos, "speed", 0.0) or 0.0)
            dly = float(getattr(pos, "delay", 0.0) or 0.0)
            lat = getattr(pos, "lat", None)
            lng = getattr(pos, "lng", None)
            cur_pt = GeoPoint(lat, lng) if lat is not None and lng is not None else None

            # Track route metadata
            orig = getattr(pos, "origin", None)
            dest = getattr(pos, "destination", None)
            if orig and dest:
                st.route_name = f"{orig} -> {dest}"
            st.next_station = getattr(pos, "next_station", None)

            # Initialize initial delay & position on first seen
            if st.initial_delay is None:
                st.initial_delay = dly
                st.last_known_delay = dly
                st.last_delay_alert_val = dly
            if st.initial_point is None and cur_pt is not None:
                st.initial_point = cur_pt

            # Speed smoothing (exponential moving average)
            if spd > 0.0:
                if st.smoothed_speed > 0.0:
                    st.smoothed_speed = 0.7 * st.smoothed_speed + 0.3 * spd
                else:
                    st.smoothed_speed = spd
            st.last_known_speed = spd

            # ------------------------------------------------------------------
            # Trigger 1: Departure Confirmation
            # ------------------------------------------------------------------
            dep_event = self._eval_departure_trigger(now_iso, spd, dly, cur_pt, lat, lng)
            if dep_event is not None:
                events.append(dep_event)

            # ------------------------------------------------------------------
            # Trigger 2: Dynamic Delay Changes (Spike or Recovery)
            # ------------------------------------------------------------------
            delay_event = self._eval_delay_trigger(now_ts, now_iso, spd, dly, lat, lng)
            if delay_event is not None:
                events.append(delay_event)

            st.last_known_delay = dly

            # ------------------------------------------------------------------
            # Trigger 3 & 4: Destination Proximity (Distance, ETA & Arrival)
            # ------------------------------------------------------------------
            dist_dest_km: Optional[float] = None
            eta_dest_min: Optional[float] = None

            if self.config.destination_point is not None and cur_pt is not None:
                dist_dest_km = haversine_distance_km(cur_pt, self.config.destination_point)

                # Effective speed estimation clamped between 25 and 160 km/h
                v_eff = max(25.0, min(160.0, st.smoothed_speed if st.smoothed_speed >= 10.0 else 45.0))
                eta_dest_min = (dist_dest_km / v_eff) * 60.0

                dest_label = self.config.destination_name or "Destination"

                # Arrival check: within 800m and speed < 25 km/h
                if dist_dest_km <= 0.8 and spd <= 25.0 and not st.arrival_alert_fired:
                    st.arrival_alert_fired = True
                    arr_headline = f"ARRIVAL: Train {self.config.train_number} Arrived at {dest_label}"
                    arr_msg = (
                        f"Train {self.config.train_number} has arrived at {dest_label} "
                        f"(Distance: {dist_dest_km:.2f} km, Speed: {spd:.1f} km/h, Delay: {int(dly):+d}m)."
                    )
                    events.append(
                        WatchAlertEvent(
                            timestamp=now_iso,
                            train_number=self.config.train_number,
                            trigger_type=WatchTriggerType.ARRIVAL,
                            headline=arr_headline,
                            message=arr_msg,
                            current_speed_kmh=spd,
                            current_delay_min=dly,
                            delay_delta_min=0.0,
                            distance_to_dest_km=dist_dest_km,
                            eta_dest_minutes=0.0,
                            destination_name=dest_label,
                            current_lat=lat,
                            current_lng=lng,
                        )
                    )

                # Distance threshold check
                if (
                    dist_dest_km <= self.config.notify_distance_km
                    and not st.distance_alert_fired
                    and not st.arrival_alert_fired
                ):
                    st.distance_alert_fired = True
                    dist_headline = f"PROXIMITY: Train {self.config.train_number} Within {int(self.config.notify_distance_km)} km"
                    dist_msg = (
                        f"Train {self.config.train_number} is now {dist_dest_km:.1f} km away from {dest_label} "
                        f"(ETA ~{int(round(eta_dest_min))}m, Speed: {spd:.1f} km/h, Delay: {int(dly):+d}m)."
                    )
                    events.append(
                        WatchAlertEvent(
                            timestamp=now_iso,
                            train_number=self.config.train_number,
                            trigger_type=WatchTriggerType.PROXIMITY_DISTANCE,
                            headline=dist_headline,
                            message=dist_msg,
                            current_speed_kmh=spd,
                            current_delay_min=dly,
                            delay_delta_min=0.0,
                            distance_to_dest_km=dist_dest_km,
                            eta_dest_minutes=eta_dest_min,
                            destination_name=dest_label,
                            current_lat=lat,
                            current_lng=lng,
                        )
                    )

                # ETA threshold check
                if (
                    eta_dest_min <= self.config.notify_eta_minutes
                    and not st.eta_alert_fired
                    and not st.arrival_alert_fired
                ):
                    st.eta_alert_fired = True
                    eta_headline = f"ETA ALERT: Train {self.config.train_number} Arriving in ~{int(round(eta_dest_min))} min"
                    eta_msg = (
                        f"Train {self.config.train_number} is approximately {int(round(eta_dest_min))} minutes "
                        f"away from {dest_label} ({dist_dest_km:.1f} km, Delay: {int(dly):+d}m)."
                    )
                    events.append(
                        WatchAlertEvent(
                            timestamp=now_iso,
                            train_number=self.config.train_number,
                            trigger_type=WatchTriggerType.PROXIMITY_ETA,
                            headline=eta_headline,
                            message=eta_msg,
                            current_speed_kmh=spd,
                            current_delay_min=dly,
                            delay_delta_min=0.0,
                            distance_to_dest_km=dist_dest_km,
                            eta_dest_minutes=eta_dest_min,
                            destination_name=dest_label,
                            current_lat=lat,
                            current_lng=lng,
                        )
                    )

            # ------------------------------------------------------------------
            # Trigger 5: Sensor Freeze Detection (F-5.2)
            # ------------------------------------------------------------------
            if spd >= 1.0 and cur_pt is not None:
                if st.last_moved_point is None:
                    st.last_moved_point = cur_pt
                    st.last_moved_time = now_ts
                else:
                    disp_m = haversine_distance_km(cur_pt, st.last_moved_point) * 1000.0
                    if disp_m > 10.0:
                        st.last_moved_point = cur_pt
                        st.last_moved_time = now_ts
                        st.sensor_frozen_fired = False
                    elif not st.sensor_frozen_fired and (now_ts - st.last_moved_time) >= 45.0:
                        st.sensor_frozen_fired = True
                        freeze_headline = f"SENSOR FREEZE: Train {self.config.train_number} Coordinates Static"
                        freeze_msg = (
                            f"Train {self.config.train_number} speed is {spd:.0f} km/h but coordinates "
                            f"have remained unchanged for {int(now_ts - st.last_moved_time)}s."
                        )
                        events.append(
                            WatchAlertEvent(
                                timestamp=now_iso,
                                train_number=self.config.train_number,
                                trigger_type=WatchTriggerType.SENSOR_FROZEN,
                                headline=freeze_headline,
                                message=freeze_msg,
                                current_speed_kmh=spd,
                                current_delay_min=dly,
                                delay_delta_min=0.0,
                                distance_to_dest_km=None,
                                eta_dest_minutes=None,
                                destination_name=self.config.destination_name,
                                current_lat=lat,
                                current_lng=lng,
                            )
                        )
            else:
                st.last_moved_point = cur_pt
                st.last_moved_time = now_ts
                st.sensor_frozen_fired = False

            st.last_point = cur_pt
            st.last_telemetry_time = now_ts
            st.total_alerts_dispatched += len(events)

        return events

    def evaluate_timeout(self, now: Optional[float] = None) -> Optional[WatchAlertEvent]:
        """Check if telemetry stream has stalled or train vanished for longer than timeout."""
        now_ts = time.time() if now is None else now
        with self._lock:
            st = self.state
            if not st.is_active or st.telemetry_lost_fired:
                return None
            elapsed = now_ts - st.last_telemetry_time
            if elapsed >= self.config.telemetry_timeout_sec:
                st.telemetry_lost_fired = True
                now_iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts))
                headline = f"SIGNAL LOST: Train {self.config.train_number} Telemetry Dropped"
                msg = (
                    f"No telemetry updates received for Train {self.config.train_number} "
                    f"for {int(elapsed)} seconds."
                )
                return WatchAlertEvent(
                    timestamp=now_iso,
                    train_number=self.config.train_number,
                    trigger_type=WatchTriggerType.TELEMETRY_LOST,
                    headline=headline,
                    message=msg,
                    current_speed_kmh=st.last_known_speed,
                    current_delay_min=st.last_known_delay,
                    delay_delta_min=0.0,
                    distance_to_dest_km=None,
                    eta_dest_minutes=None,
                    destination_name=self.config.destination_name,
                    current_lat=st.last_point.lat if st.last_point else None,
                    current_lng=st.last_point.lng if st.last_point else None,
                )
        return None


