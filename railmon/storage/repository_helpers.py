"""Shared SQL timestamp canonicalization, chunking, and replay row helpers (Layer 3)."""

from datetime import datetime, timezone
import math
from typing import Any, Final, Generator, List, Optional, Sequence, TypeVar

from railmon.domain import TrainPosition
from railmon.storage.models import (
    ReplayObservation,
    canonicalize_iso_utc,
    format_utc_iso,
    iso_utc_now,
    normalize_end_bound,
    normalize_start_bound,
    parse_iso_utc_datetime,
)

MIN_SEGMENT_TRANSIT_SEC: Final[float] = 60.0       # Discard ~2s flip ticks, trailing flips, and GPS bounces
MAX_SEGMENT_TRANSIT_SEC: Final[float] = 21600.0    # 6h upper sanity ceiling for inter-station transit
NULL_SCHEDULE_TRIP_GAP_SEC: Final[float] = 3600.0  # 1h silence splits separate trips when schedule_id IS NULL
SEGMENT_CRUISE_MIN_SPEED_KMH: Final[float] = 2.0   # Exclude stationary dwell rows from segment cruise speed
DEFAULT_ARCHIVE_CHUNK_SIZE: Final[int] = 5000      # Bounded rows per archival transaction chunk
SQLITE_IN_CLAUSE_CHUNK_SIZE: Final[int] = 500      # Strictly below SQLITE_MAX_VARIABLE_NUMBER (999)

_T = TypeVar("_T")


def _iter_chunks(
    items: Sequence[_T],
    chunk_size: int = SQLITE_IN_CLAUSE_CHUNK_SIZE,
) -> Generator[Sequence[_T], None, None]:
    """Yield bounded contiguous slices of items to stay under SQLITE_MAX_VARIABLE_NUMBER."""
    step = max(1, int(chunk_size))
    for idx in range(0, len(items), step):
        yield items[idx : idx + step]


def _iso_or_str(val: Any) -> str:
    """Normalize datetime or raw value to canonical 27-char UTC ISO-8601 string."""
    return canonicalize_iso_utc(val)


def _iso_or_raw(val: Any) -> Optional[str]:
    """Normalize non-None timestamp value to canonical 27-char UTC ISO-8601 string."""
    if val is None:
        return None
    return canonicalize_iso_utc(val)


def _epoch_to_iso_utc(epoch_sec: float) -> str:
    """Convert a POSIX epoch timestamp in seconds to canonical 27-char UTC ISO-8601 (.ffffffZ)."""
    try:
        fval = float(epoch_sec)
        if not math.isfinite(fval):
            return iso_utc_now()
        return format_utc_iso(datetime.fromtimestamp(fval, tz=timezone.utc))
    except (ValueError, TypeError, OSError, OverflowError):
        return iso_utc_now()


def parse_iso_to_epoch(val: Any) -> float:
    """Convert an ISO-8601 timestamp string, datetime, or epoch number to UTC POSIX epoch float."""
    if val is None or isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        fval = float(val)
        return fval if math.isfinite(fval) else 0.0
    parsed = parse_iso_utc_datetime(val)
    if parsed is None:
        return 0.0
    return parsed.timestamp()


def _canon_ts_sql(col: str) -> str:
    """Return a SQLite expression normalizing legacy/canonical UTC ISO-8601 TEXT to 27-char .ffffffZ."""
    return (
        f"CASE "
        f"WHEN LENGTH({col}) = 27 AND SUBSTR({col}, 20, 1) = '.' AND SUBSTR({col}, 27, 1) = 'Z' "
        f"  THEN {col} "
        f"WHEN LENGTH({col}) = 20 AND SUBSTR({col}, 20, 1) = 'Z' "
        f"  THEN SUBSTR({col}, 1, 19) || '.000000Z' "
        f"WHEN SUBSTR({col}, 20, 1) = '.' AND SUBSTR({col}, -1, 1) = 'Z' AND LENGTH({col}) BETWEEN 22 AND 26 "
        f"  THEN SUBSTR(SUBSTR({col}, 1, LENGTH({col}) - 1) || '000000', 1, 26) || 'Z' "
        f"ELSE COALESCE(STRFTIME('%Y-%m-%dT%H:%M:%f', {col}) || '000Z', {col}) "
        f"END"
    )


def _append_recorded_at_filters(
    clauses: List[str],
    params: List[Any],
    col: str,
    start_bound: Optional[str],
    end_bound: Optional[str],
    include_start: bool = True,
    include_end: bool = True,
) -> None:
    """Append sargable coarse B-tree envelope + exact canonical timestamp predicates."""
    canon_expr = _canon_ts_sql(col)
    if start_bound is not None:
        start_canon = normalize_start_bound(start_bound)
        if start_canon:
            clauses.append(f"{col} >= ?")
            params.append(start_canon[:19])
            op = ">=" if include_start else ">"
            clauses.append(f"({canon_expr}) {op} ?")
            params.append(start_canon)
    if end_bound is not None:
        end_canon = normalize_end_bound(end_bound)
        if end_canon:
            clauses.append(f"{col} <= ?")
            params.append(f"{end_canon[:19]}Z")
            op = "<=" if include_end else "<"
            clauses.append(f"({canon_expr}) {op} ?")
            params.append(end_canon)


def _build_replay_observation(row: Any) -> ReplayObservation:
    """Construct a ReplayObservation and enriched TrainPosition from a joined SQLite row."""
    rec_raw = row["recorded_at"]
    rec_iso = canonicalize_iso_utc(rec_raw)
    rec_epoch = parse_iso_to_epoch(rec_raw)

    train_no = str(row["train_number"]).strip() or "Unknown"
    spd = max(0.0, float(row["speed"] if row["speed"] is not None else 0.0))
    crs = float(row["course"] if row["course"] is not None else 0.0)
    trk_hdg = float(row["track_heading"]) if row["track_heading"] is not None else crs
    alt = float(row["altitude"]) if row["altitude"] is not None else None
    dly = int(row["delay_min"]) if row["delay_min"] is not None else 0
    st = str(row["status"]) if row["status"] is not None else ("Κανονική" if spd > 5.0 else "Στάση")
    prog = float(row["progress"]) if row["progress"] is not None else None
    ch_m = int(row["chainage_m"]) if row["chainage_m"] is not None else None
    dist_m = int(row["dist_to_dest_m"]) if row["dist_to_dest_m"] is not None else None

    pos = TrainPosition(
        id=train_no,
        train_number=train_no,
        locomotive_number=str(row["locomotive_number"]) if row["locomotive_number"] is not None else None,
        name=str(row["default_name"]) if row["default_name"] is not None else train_no,
        train_type=str(row["train_type"]) if row["train_type"] is not None else None,
        service_type=str(row["service_type"]) if row["service_type"] is not None else None,
        status=st,
        origin=str(row["origin"]) if row["origin"] is not None else None,
        destination=str(row["destination"]) if row["destination"] is not None else None,
        next_station=str(row["next_station"]) if row["next_station"] is not None else None,
        speed=spd,
        course=crs,
        track_heading=trk_hdg,
        lat=float(row["lat"]),
        lng=float(row["lng"]),
        altitude=alt,
        delay=dly,
        progress=prog,
        chainage_m=ch_m,
        corridor=str(row["corridor"]) if row["corridor"] is not None else None,
        distance_to_destination_m=dist_m,
        timestamp=rec_iso,
        schedule_id=str(row["schedule_id"]) if row["schedule_id"] is not None else None,
    )
    return ReplayObservation(
        position=pos,
        recorded_at=rec_iso,
        recorded_epoch=rec_epoch,
    )


__all__ = [
    "MIN_SEGMENT_TRANSIT_SEC",
    "MAX_SEGMENT_TRANSIT_SEC",
    "NULL_SCHEDULE_TRIP_GAP_SEC",
    "SEGMENT_CRUISE_MIN_SPEED_KMH",
    "DEFAULT_ARCHIVE_CHUNK_SIZE",
    "SQLITE_IN_CLAUSE_CHUNK_SIZE",
    "_iter_chunks",
    "_iso_or_str",
    "_iso_or_raw",
    "_epoch_to_iso_utc",
    "parse_iso_to_epoch",
    "_canon_ts_sql",
    "_append_recorded_at_filters",
    "_build_replay_observation",
]
