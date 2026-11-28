"""Hellenic Railways (railway.gov.gr) HTTPS REST & WHATWG SSE client (Layer 3)."""

from datetime import datetime, timezone
import email.utils
import http.client
import io
import json
import logging
import math
import random
import ssl
import threading
import time
from typing import Any, Dict, FrozenSet, Generator, List, Optional, Sequence, Tuple
import urllib.error
import urllib.parse
import urllib.request

from railmon.domain.enums import SSEEventType
from railmon.domain.models import (
    MAX_DELAY_UPDATES_PER_FRAME,
    MAX_GHOSTS_PER_FRAME,
    MAX_HISTORY_POINTS_PER_TRAIN,
    MAX_HISTORY_TRAINS_PER_FRAME,
    MAX_SSE_FRAME_BYTES,
    CabStreamInfo,
    DelayUpdate,
    GhostTrain,
    RailwayAPIError,
    SSEFrame,
    TrainHistoryPoint,
    TrainPosition,
)

logger = logging.getLogger("railmon.train_tracker")

BASE_URL = "https://railway.gov.gr"
ALLOWED_BASE_SCHEMES: FrozenSet[str] = frozenset({"https"})
ALLOWED_BASE_HOSTS: FrozenSet[str] = frozenset({"railway.gov.gr"})
MAX_REST_RESPONSE_BYTES: int = 10 * 1024 * 1024  # 10 MiB hard cap for REST API responses
_STDLIB_URLOPEN = urllib.request.urlopen
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://railway.gov.gr/train-tracker",
}


def validate_base_url(url: str) -> str:
    """Validate and sanitize base URL against SSRF and insecure transport rules.

    Enforces:
    - Non-empty string
    - Scheme must be HTTPS (no unencrypted plaintext HTTP or local protocols)
    - Hostname must be in ALLOWED_BASE_HOSTS (strictly 'railway.gov.gr')
    - Port must be omitted or 443

    Raises:
        ValueError: If base_url violates security policies.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("base_url must be a non-empty string")

    parsed = urllib.parse.urlsplit(url.strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()

    if scheme not in ALLOWED_BASE_SCHEMES:
        raise ValueError(
            f"Untrusted URL scheme '{scheme}'. Only secure HTTPS is permitted ({sorted(ALLOWED_BASE_SCHEMES)})."
        )
    if host not in ALLOWED_BASE_HOSTS:
        raise ValueError(
            f"Untrusted host '{host}'. Only verified domain endpoints are permitted ({sorted(ALLOWED_BASE_HOSTS)})."
        )
    if parsed.port not in (None, 443):
        raise ValueError(f"Untrusted port '{parsed.port}'. Only standard HTTPS (443) is permitted.")

    return url.strip().rstrip("/")


def parse_retry_after(
    header_val: Optional[str],
    default_delay: float = 30.0,
    min_delay: float = 30.0,
    max_delay: float = 300.0,
) -> float:
    """Parse HTTP Retry-After header adhering to RFC 7231 / RFC 9110.

    Supports both delta-seconds and IMF-fixdate / RFC 2822 HTTP-date formats.
    Enforces repository minimum backoff rules and caps maximum delay.

    Args:
        header_val: Raw Retry-After header string, or None.
        default_delay: Fallback delay in seconds if header is missing or unparseable.
        min_delay: Minimum allowable backoff (mandated >= 30.0s for rate limiting).
        max_delay: Maximum allowable backoff cap (default: 300.0s / 5 minutes).

    Returns:
        Backoff duration in seconds, clamped between min_delay and max_delay.
    """
    if not header_val or not str(header_val).strip():
        return max(default_delay, min_delay)

    clean_val = str(header_val).strip()

    # 1. Attempt delta-seconds integer or float
    try:
        seconds = float(clean_val)
        if math.isnan(seconds) or math.isinf(seconds) or seconds < 0:
            return max(default_delay, min_delay)
        return min(max(seconds, min_delay), max_delay)
    except (ValueError, TypeError):
        pass

    # 2. Attempt HTTP-date timestamp (IMF-fixdate / RFC 2822 / RFC 850)
    try:
        target_dt = email.utils.parsedate_to_datetime(clean_val)
        if target_dt is not None:
            now_dt = datetime.now(timezone.utc)
            delta_sec = (target_dt - now_dt).total_seconds()
            if delta_sec <= 0:
                return max(default_delay, min_delay)
            return min(max(delta_sec, min_delay), max_delay)
    except Exception as exc:
        logger.debug("Failed to parse HTTP-date in Retry-After header %r: %s", clean_val, exc)

    return max(default_delay, min_delay)



def _quote_path_segment(value: str) -> str:
    """Percent-encode a single dynamic URL path segment (safe='') rejecting empty values."""
    clean = str(value).strip()
    if not clean:
        raise ValueError("URL path segment must be a non-empty string")
    return urllib.parse.quote(clean, safe="")


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Restrict HTTP 3xx redirects to the exact validated origin of RailwayGovClient."""

    def __init__(self, base_url: str) -> None:
        super().__init__()
        parsed = urllib.parse.urlsplit(base_url)
        self._allowed_origin = (
            (parsed.scheme or "").lower(),
            (parsed.hostname or "").lower(),
            parsed.port or 443,
        )

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        try:
            validate_base_url(resolved)
        except ValueError as exc:
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                f"Disallowed redirect target: {exc}",
                headers,
                fp,
            ) from exc
        parsed_target = urllib.parse.urlsplit(resolved)
        target_origin = (
            (parsed_target.scheme or "").lower(),
            (parsed_target.hostname or "").lower(),
            parsed_target.port or 443,
        )
        if target_origin != self._allowed_origin:
            raise urllib.error.HTTPError(
                req.full_url,
                code,
                "Disallowed cross-origin redirect",
                headers,
                fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, resolved)


class RailwayGovClient:
    """Client for the Hellenic Railways train-tracker APIs."""

    def __init__(self, base_url: str = BASE_URL) -> None:
        self.base_url = validate_base_url(base_url)
        self.ssl_ctx = ssl.create_default_context()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=self.ssl_ctx),
            _SameOriginRedirectHandler(self.base_url),
        )

    def _open_url(self, req: urllib.request.Request, timeout: float = 15.0) -> Any:
        """Open a request via the redirect-validated opener (preserving test urlopen patches)."""
        if urllib.request.urlopen is _STDLIB_URLOPEN:
            return self._opener.open(req, timeout=timeout)
        return urllib.request.urlopen(req, context=self.ssl_ctx, timeout=timeout)

    def _get(
        self,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        max_retries: int = 3,
        base_backoff_sec: float = 1.0,
        max_backoff_sec: float = 30.0,
    ) -> Any:
        url = f"{self.base_url}{path}"
        if params:
            query = urllib.parse.urlencode(params)
            url = f"{url}?{query}"

        for attempt in range(max_retries + 1):
            req = urllib.request.Request(url, headers=DEFAULT_HEADERS)
            try:
                with self._open_url(req, timeout=15.0) as resp:
                    raw = resp.read(MAX_REST_RESPONSE_BYTES + 1)
                    if len(raw) > MAX_REST_RESPONSE_BYTES:
                        raise RailwayAPIError(
                            f"Response from {path} exceeded {MAX_REST_RESPONSE_BYTES} bytes limit"
                        )
                    content = raw.decode("utf-8")
                    return json.loads(content)
            except urllib.error.HTTPError as err:
                if err.code == 429:
                    retry_header = err.headers.get("Retry-After") if err.headers else None
                    retry_after = parse_retry_after(retry_header, default_delay=30.0, min_delay=30.0)
                    if attempt < max_retries:
                        logger.warning(
                            "HTTP 429 Rate Limited on %s. Retrying after %.1fs (attempt %d/%d)...",
                            url,
                            retry_after,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(retry_after)
                        continue
                    raise RailwayAPIError(
                        f"HTTP 429 Rate Limited on {path}: upstream limit exceeded (Retry-After: {retry_after:.1f}s)",
                        status_code=429,
                        retry_after=retry_after,
                    ) from err
                elif 500 <= err.code < 600:
                    if attempt < max_retries:
                        jitter = random.uniform(0.8, 1.2)
                        sleep_time = min(base_backoff_sec * (2 ** attempt) * jitter, max_backoff_sec)
                        logger.warning(
                            "HTTP %d Server Error on %s. Retrying in %.1fs (attempt %d/%d)...",
                            err.code,
                            url,
                            sleep_time,
                            attempt + 1,
                            max_retries,
                        )
                        time.sleep(sleep_time)
                        continue
                    raise RailwayAPIError(
                        f"HTTP {err.code} Server Error on {path}: {err.reason}",
                        status_code=err.code,
                    ) from err
                else:
                    raise RailwayAPIError(
                        f"HTTP {err.code} Client Error on {path}: {err.reason}",
                        status_code=err.code,
                    ) from err
            except (urllib.error.URLError, TimeoutError, OSError) as err:
                if attempt < max_retries:
                    jitter = random.uniform(0.8, 1.2)
                    sleep_time = min(base_backoff_sec * (2 ** attempt) * jitter, max_backoff_sec)
                    logger.warning(
                        "Network error connecting to %s (%s). Retrying in %.1fs (attempt %d/%d)...",
                        url,
                        err,
                        sleep_time,
                        attempt + 1,
                        max_retries,
                    )
                    time.sleep(sleep_time)
                    continue
                raise RailwayAPIError(
                    f"Network error connecting to {path}: {err}",
                ) from err

    def get_upcoming_schedules(self) -> List[Dict[str, Any]]:
        """Fetch today's upcoming scheduled train trips."""
        res = self._get("/api/public/schedules/upcoming")
        if isinstance(res, dict):
            schedules = res.get("schedules", [])
            return schedules if isinstance(schedules, list) else []
        return []

    def get_schedule_by_id(self, schedule_id: str) -> Dict[str, Any]:
        """Fetch full itinerary for a schedule."""
        safe_id = _quote_path_segment(schedule_id)
        res = self._get(f"/api/public/schedules/{safe_id}")
        return res if isinstance(res, dict) else {}

    def get_schedule_by_train_number(self, train_number: str) -> Dict[str, Any]:
        """Fetch schedule by commercial train number (e.g. '1597', 'IC 52')."""
        safe_num = _quote_path_segment(train_number)
        res = self._get(f"/api/public/train-schedules/by-train-number/{safe_num}")
        return res if isinstance(res, dict) else {}

    def get_station(self, station_id: str) -> Dict[str, Any]:
        """Fetch station metadata."""
        safe_id = _quote_path_segment(station_id)
        res = self._get(f"/api/public/stations/{safe_id}")
        return res if isinstance(res, dict) else {}

    def get_station_departures(self, station_id: str, limit: int = 15) -> List[Dict[str, Any]]:
        """Fetch departure board for a station."""
        safe_id = _quote_path_segment(station_id)
        res = self._get(f"/api/public/stations/{safe_id}/departures", {"limit": limit})
        if isinstance(res, dict):
            deps = res.get("departures", [])
            return deps if isinstance(deps, list) else []
        return []

    def get_station_arrivals(self, station_id: str, limit: int = 15) -> List[Dict[str, Any]]:
        """Fetch arrival board for a station."""
        safe_id = _quote_path_segment(station_id)
        res = self._get(f"/api/public/stations/{safe_id}/arrivals", {"limit": limit})
        if isinstance(res, dict):
            arrs = res.get("arrivals", [])
            return arrs if isinstance(arrs, list) else []
        return []

    def get_rail_infrastructure(self, types: str = "station,track", limit: int = 1000) -> Dict[str, Any]:
        """Fetch GeoJSON rail network features (stations, tracks, signals)."""
        res = self._get("/api/msd/geo", {"mode": "public", "types": types, "limit": limit})
        return res if isinstance(res, dict) else {}

    def get_cab_stream_url(self, train_id_or_number: str) -> CabStreamInfo:
        """Fetch live locomotive forward cab stream metadata for a train.

        Args:
            train_id_or_number: Train ID or commercial train number (e.g. '1597', 'IC52').

        Returns:
            CabStreamInfo populated with playlist URL and status.
        """
        try:
            clean_id = _quote_path_segment(train_id_or_number)
        except ValueError as exc:
            return CabStreamInfo(
                train_number=str(train_id_or_number),
                has_stream=False,
                status="ERROR",
                error_message=str(exc),
            )
        try:
            payload = self._get(f"/api/public/trains/{clean_id}/stream")
            if isinstance(payload, dict):
                return CabStreamInfo.from_dict(payload, default_train_number=train_id_or_number)
            return CabStreamInfo.unavailable(train_id_or_number, "Invalid stream response format.")
        except RailwayAPIError as exc:
            if exc.status_code == 404:
                return CabStreamInfo.unavailable(
                    train_id_or_number,
                    f"No forward cab camera installed or stream active for train {train_id_or_number}.",
                )
            return CabStreamInfo(
                train_number=str(train_id_or_number),
                has_stream=False,
                status="ERROR",
                error_message=str(exc),
            )
        except (ValueError, OSError, TimeoutError) as exc:
            return CabStreamInfo(
                train_number=str(train_id_or_number),
                has_stream=False,
                status="ERROR",
                error_message=f"Network error: {str(exc)}",
            )

    @staticmethod
    def _decode_sse_positions(payload_str: str) -> Optional[List[TrainPosition]]:
        """Parse and validate a JSON SSE event payload into a list of TrainPosition items."""
        try:
            payload = json.loads(payload_str)
        except json.JSONDecodeError as exc:
            logger.debug("Skipping malformed SSE JSON payload: %s", exc)
            return None

        if not isinstance(payload, dict):
            logger.debug("Skipping non-dict SSE JSON payload: %r", payload)
            return None

        raw_positions = payload.get("positions", [])
        if not isinstance(raw_positions, list):
            logger.debug(
                "Expected 'positions' list in payload, got %s",
                type(raw_positions).__name__,
            )
            return None

        trains: List[TrainPosition] = []
        for p in raw_positions:
            if not isinstance(p, dict):
                logger.debug("Skipping non-dict position item: %r", p)
                continue
            try:
                trains.append(TrainPosition.from_dict(p))
            except (ValueError, TypeError) as exc:
                logger.debug("Skipping invalid train position record: %s", exc)
        return trains

    @staticmethod
    def _decode_sse_history(
        payload_str: str,
        now: float,
    ) -> Optional[Tuple[Tuple[str, Tuple[TrainHistoryPoint, ...]], ...]]:
        """Parse SSE event: trainHistory JSON into immutable per-train point tuples."""
        try:
            payload = json.loads(payload_str)
        except json.JSONDecodeError as exc:
            logger.debug("Skipping malformed trainHistory JSON payload: %s", exc)
            return None

        if not isinstance(payload, dict):
            return None

        raw_history = payload.get("history")
        if not isinstance(raw_history, dict):
            return None

        parsed_entries: List[Tuple[str, Tuple[TrainHistoryPoint, ...]]] = []
        for idx, (raw_tid, raw_points) in enumerate(raw_history.items()):
            if idx >= MAX_HISTORY_TRAINS_PER_FRAME:
                break
            tid = str(raw_tid).strip()
            if not tid or not isinstance(raw_points, list):
                continue
            trimmed = raw_points[-MAX_HISTORY_POINTS_PER_TRAIN:]
            pts: List[TrainHistoryPoint] = []
            total_pts = len(trimmed)
            for p_idx, item in enumerate(trimmed):
                if not isinstance(item, dict):
                    continue
                fallback_ts = now - float(total_pts - p_idx)
                try:
                    pts.append(TrainHistoryPoint.from_dict(item, fallback_epoch=fallback_ts))
                except (ValueError, TypeError) as exc:
                    logger.debug("Skipping invalid trainHistory point for %s: %s", tid, exc)
            if pts:
                pts.sort(key=lambda pt: pt.timestamp_epoch)
                parsed_entries.append((tid, tuple(pts)))
        return tuple(parsed_entries)

    @staticmethod
    def _decode_sse_schedule_cards(payload_str: str) -> Optional[Tuple[GhostTrain, ...]]:
        """Parse SSE event: scheduleCards JSON into a tuple of GhostTrain records."""
        try:
            payload = json.loads(payload_str)
        except json.JSONDecodeError as exc:
            logger.debug("Skipping malformed scheduleCards JSON payload: %s", exc)
            return None

        if not isinstance(payload, dict):
            return None

        raw_ghosts = payload.get("ghosts")
        if not isinstance(raw_ghosts, list):
            return None

        ghosts: List[GhostTrain] = []
        for item in raw_ghosts[:MAX_GHOSTS_PER_FRAME]:
            if not isinstance(item, dict):
                continue
            try:
                ghosts.append(GhostTrain.from_dict(item))
            except (ValueError, TypeError) as exc:
                logger.debug("Skipping invalid scheduleCards ghost item: %s", exc)
        return tuple(ghosts)

    @staticmethod
    def _decode_sse_delay_updates(payload_str: str) -> Optional[Tuple[DelayUpdate, ...]]:
        """Parse SSE event: delayUpdates JSON into a tuple of DelayUpdate items."""
        try:
            payload = json.loads(payload_str)
        except json.JSONDecodeError as exc:
            logger.debug("Skipping malformed delayUpdates JSON payload: %s", exc)
            return None

        if not isinstance(payload, dict):
            return None

        raw_delays = payload.get("delays")
        if not isinstance(raw_delays, list):
            return None

        updates: List[DelayUpdate] = []
        for item in raw_delays[:MAX_DELAY_UPDATES_PER_FRAME]:
            if not isinstance(item, dict):
                continue
            try:
                updates.append(DelayUpdate.from_dict(item))
            except (ValueError, TypeError) as exc:
                logger.debug("Skipping invalid delayUpdates item: %s", exc)
        return tuple(updates)

    @staticmethod
    def _decode_sse_error(payload_str: str) -> str:
        """Extract a concise diagnostic string from an SSE event: error payload."""
        try:
            payload = json.loads(payload_str)
            if isinstance(payload, dict):
                msg = payload.get("error") or payload.get("message") or payload_str
                return str(msg)[:256]
            return str(payload)[:256]
        except json.JSONDecodeError:
            return payload_str[:256]

    @classmethod
    def _decode_sse_frame(
        cls,
        event_name: str,
        payload_str: str,
        include_raw_positions: bool,
        now: float,
    ) -> Optional[SSEFrame]:
        """Decode a single completed SSE event into a typed SSEFrame, or None if ignored."""
        if event_name == SSEEventType.TRAIN_POSITIONS_UX.value:
            trains = cls._decode_sse_positions(payload_str)
            if trains is None:
                return None
            return SSEFrame(
                event_type=SSEEventType.TRAIN_POSITIONS_UX,
                positions=tuple(trains),
                received_at=now,
            )

        if event_name == SSEEventType.TRAIN_POSITIONS.value:
            if not include_raw_positions:
                return None
            trains = cls._decode_sse_positions(payload_str)
            if trains is None:
                return None
            return SSEFrame(
                event_type=SSEEventType.TRAIN_POSITIONS,
                positions=tuple(trains),
                received_at=now,
            )

        if event_name == SSEEventType.TRAIN_HISTORY.value:
            history = cls._decode_sse_history(payload_str, now=now)
            if history is None:
                return None
            return SSEFrame(
                event_type=SSEEventType.TRAIN_HISTORY,
                history=history,
                received_at=now,
            )

        if event_name == SSEEventType.SCHEDULE_CARDS.value:
            ghosts = cls._decode_sse_schedule_cards(payload_str)
            if ghosts is None:
                return None
            return SSEFrame(
                event_type=SSEEventType.SCHEDULE_CARDS,
                ghosts=ghosts,
                received_at=now,
            )

        if event_name == SSEEventType.DELAY_UPDATES.value:
            delays = cls._decode_sse_delay_updates(payload_str)
            if delays is None:
                return None
            return SSEFrame(
                event_type=SSEEventType.DELAY_UPDATES,
                delays=delays,
                received_at=now,
            )

        if event_name == SSEEventType.ERROR.value:
            return SSEFrame(
                event_type=SSEEventType.ERROR,
                error_message=cls._decode_sse_error(payload_str),
                received_at=now,
            )

        logger.debug("Ignoring unrecognized SSE event channel: %r", event_name)
        return None

    @staticmethod
    def _compute_sse_reconnect_wait(
        err: Exception,
        reconnect_delay: float,
        attempt: int,
        consecutive_failures: int,
    ) -> Tuple[float, int]:
        """Compute reconnect wait time and updated attempt counter for an SSE stream interruption."""
        log_fn = logger.warning if consecutive_failures == 0 else logger.debug
        prefix = (
            "SSE connection"
            if consecutive_failures == 0
            else f"SSE reconnect attempt {consecutive_failures + 1}"
        )

        if isinstance(err, urllib.error.HTTPError) and err.code == 429:
            retry_header = err.headers.get("Retry-After") if err.headers else None
            wait_time = parse_retry_after(retry_header, default_delay=30.0, min_delay=30.0)
            log_fn(
                "%s rate limited (HTTP 429): %s. Backing off for %.1fs (Retry-After)...",
                prefix,
                err,
                wait_time,
            )
            return wait_time, 0

        jitter = random.uniform(0.8, 1.2)
        wait_time = min(reconnect_delay * (2 ** min(attempt, 20)) * jitter, 60.0)
        if isinstance(err, urllib.error.HTTPError) and 500 <= err.code < 600:
            log_fn(
                "%s server error (HTTP %d %s): %s. Reconnecting in %.1fs...",
                prefix,
                err.code,
                err.reason,
                err,
                wait_time,
            )
        else:
            log_fn(
                "%s interrupted: %s. Reconnecting in %.1fs...",
                prefix,
                err,
                wait_time,
            )
        return wait_time, attempt + 1

    @staticmethod
    def _iter_bounded_sse_lines(
        resp: Any,
        stop_event: Optional[threading.Event],
    ) -> Generator[Optional[bytes], None, None]:
        """Yield raw SSE lines bounded to MAX_SSE_FRAME_BYTES; yields None to mark an oversized line."""
        readline_fn = getattr(resp, "readline", None)
        # Avoid MagicMock auto-created attributes by verifying readline returns real bytes
        use_readline = callable(readline_fn) and isinstance(
            resp, (io.IOBase, http.client.HTTPResponse)
        )
        if not use_readline:
            for raw_line in resp:
                if stop_event is not None and stop_event.is_set():
                    return
                if isinstance(raw_line, (bytes, bytearray)):
                    yield bytes(raw_line)
            return

        while True:
            if stop_event is not None and stop_event.is_set():
                return
            raw_line = readline_fn(MAX_SSE_FRAME_BYTES + 1)
            if not raw_line or not isinstance(raw_line, (bytes, bytearray)):
                return
            if len(raw_line) > MAX_SSE_FRAME_BYTES and not raw_line.endswith((b"\n", b"\r")):
                yield None
                while raw_line and not raw_line.endswith((b"\n", b"\r")):
                    if stop_event is not None and stop_event.is_set():
                        return
                    raw_line = readline_fn(MAX_SSE_FRAME_BYTES + 1)
                continue
            yield bytes(raw_line)

    def _iter_sse_frames(
        self,
        resp: Any,
        stop_event: Optional[threading.Event],
        include_raw_positions: bool = False,
        last_event_id_box: Optional[List[Optional[str]]] = None,
    ) -> Generator[SSEFrame, None, None]:
        """Iterate over raw SSE HTTP response lines with bounded reads and WHATWG framing."""
        current_event = "message"
        data_buffer: List[str] = []
        buffered_bytes: int = 0
        oversized_frame: bool = False
        first_line: bool = True

        for raw_line in self._iter_bounded_sse_lines(resp, stop_event):
            if raw_line is None:
                if not oversized_frame:
                    logger.warning(
                        "Dropping oversized SSE '%s' line exceeding %d bytes.",
                        current_event,
                        MAX_SSE_FRAME_BYTES,
                    )
                oversized_frame = True
                data_buffer = []
                continue

            decoded = raw_line.decode("utf-8", errors="ignore")
            if first_line:
                first_line = False
                if decoded.startswith("\ufeff"):
                    decoded = decoded[1:]
            line = decoded.rstrip("\r\n")

            if not line:
                if data_buffer and not oversized_frame:
                    frame = self._decode_sse_frame(
                        event_name=current_event,
                        payload_str="\n".join(data_buffer),
                        include_raw_positions=include_raw_positions,
                        now=time.time(),
                    )
                    if frame is not None:
                        yield frame
                data_buffer = []
                buffered_bytes = 0
                oversized_frame = False
                current_event = "message"
            elif line.startswith(":") or ":" not in line:
                continue
            else:
                field_name, field_value = line.split(":", 1)
                if field_value.startswith(" "):
                    field_value = field_value[1:]
                if field_name == "event":
                    current_event = field_value.strip() or "message"
                elif field_name == "id" and "\x00" not in field_value and last_event_id_box is not None:
                    last_event_id_box[0] = field_value
                elif field_name == "data":
                    buffered_bytes += len(field_value.encode("utf-8", errors="ignore")) + 1
                    if buffered_bytes > MAX_SSE_FRAME_BYTES:
                        if not oversized_frame:
                            logger.warning(
                                "Dropping oversized SSE '%s' frame exceeding %d bytes.",
                                current_event,
                                MAX_SSE_FRAME_BYTES,
                            )
                        oversized_frame = True
                        data_buffer = []
                    elif not oversized_frame:
                        data_buffer.append(field_value)

    def _iter_sse_payloads(
        self,
        resp: Any,
        event_filter: str,
        stop_event: Optional[threading.Event],
    ) -> Generator[List[TrainPosition], None, None]:
        """Iterate over raw SSE HTTP response lines and yield decoded TrainPosition batches."""
        include_raw = event_filter == SSEEventType.TRAIN_POSITIONS.value
        for frame in self._iter_sse_frames(
            resp=resp,
            stop_event=stop_event,
            include_raw_positions=include_raw,
        ):
            if frame.event_type.value == event_filter:
                yield list(frame.positions)

    def stream_events(
        self,
        include_raw_positions: bool = False,
        reconnect_delay: float = 3.0,
        stop_event: Optional[threading.Event] = None,
        timeout: float = 10.0,
    ) -> Generator[SSEFrame, None, None]:
        """Stream multiplexed SSE frames (positions, history, ghost cards, delays, errors).

        Args:
            include_raw_positions: Whether to also emit raw 'trainPositions' frames alongside
                smoothed 'trainPositionsUx' frames (default: False).
            reconnect_delay: Base seconds to wait before reconnecting on error. If <= 0,
                connection exceptions are raised directly to the caller (e.g. StreamWorker).
            stop_event: Optional threading.Event to signal immediate stream termination.
            timeout: Socket read timeout in seconds (default: 10.0).
        """
        stream_url = f"{self.base_url}/api/train-stream"
        base_headers = {**DEFAULT_HEADERS, "Accept": "text/event-stream"}
        attempt = 0
        disconnect_time: Optional[float] = None
        consecutive_failures: int = 0
        last_event_id_box: List[Optional[str]] = [None]

        while stop_event is None or not stop_event.is_set():
            try:
                req_headers = dict(base_headers)
                if last_event_id_box[0]:
                    req_headers["Last-Event-ID"] = last_event_id_box[0]
                req = urllib.request.Request(stream_url, headers=req_headers)
                with urllib.request.urlopen(req, context=self.ssl_ctx, timeout=timeout) as resp:
                    for frame in self._iter_sse_frames(
                        resp=resp,
                        stop_event=stop_event,
                        include_raw_positions=include_raw_positions,
                        last_event_id_box=last_event_id_box,
                    ):
                        if consecutive_failures > 0 and disconnect_time is not None:
                            logger.info(
                                "Upstream SSE connection re-established after %.1fs outage.",
                                time.monotonic() - disconnect_time,
                            )
                            consecutive_failures = 0
                            disconnect_time = None
                        yield frame
                        attempt = 0

                    if stop_event is not None and stop_event.is_set():
                        return
                    if reconnect_delay <= 0.0:
                        return

                    # Clean EOF: apply exponential backoff to prevent 100% CPU reconnect storm
                    if consecutive_failures == 0:
                        disconnect_time = time.monotonic()
                    wait_time, attempt = self._compute_sse_reconnect_wait(
                        EOFError("Upstream SSE stream closed cleanly (EOF)"),
                        reconnect_delay,
                        attempt,
                        consecutive_failures,
                    )
                    consecutive_failures += 1
                    if stop_event is not None:
                        if stop_event.wait(timeout=wait_time):
                            return
                    else:
                        time.sleep(wait_time)

            except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as e:
                if stop_event is not None and stop_event.is_set():
                    return
                if reconnect_delay <= 0.0:
                    raise

                if consecutive_failures == 0:
                    disconnect_time = time.monotonic()

                wait_time, attempt = self._compute_sse_reconnect_wait(
                    e, reconnect_delay, attempt, consecutive_failures
                )
                consecutive_failures += 1

                if stop_event is not None:
                    if stop_event.wait(timeout=wait_time):
                        return
                else:
                    time.sleep(wait_time)

    def stream_train_positions(
        self,
        event_filter: str = "trainPositionsUx",
        reconnect_delay: float = 3.0,
        stop_event: Optional[threading.Event] = None,
        timeout: float = 10.0,
    ) -> Generator[List[TrainPosition], None, None]:
        """
        Stream live train positions via Server-Sent Events (SSE).
        Yields a list of TrainPosition objects whenever an update arrives.

        Args:
            event_filter: SSE event name to parse (default: 'trainPositionsUx').
            reconnect_delay: Seconds to wait before reconnecting on error. If <= 0,
                connection exceptions are raised directly to the caller (e.g. StreamWorker).
            stop_event: Optional threading.Event to signal immediate stream termination.
            timeout: Socket read timeout in seconds (default: 10.0).
        """
        include_raw = event_filter == SSEEventType.TRAIN_POSITIONS.value
        for frame in self.stream_events(
            include_raw_positions=include_raw,
            reconnect_delay=reconnect_delay,
            stop_event=stop_event,
            timeout=timeout,
        ):
            if frame.event_type.value == event_filter:
                yield list(frame.positions)


