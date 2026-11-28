"""Chunked TOCTOU-safe and PK-collision-safe telemetry retention archiver (Layer 3)."""

"""
Historical data repository and analytical query engine for Hellenic Railways telemetry.
"""

import csv
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import os
from pathlib import PurePath
import sqlite3
import statistics
import threading
from typing import Any, Dict, Generator, List, Optional, Sequence, TextIO, Tuple, Union

from railmon.storage.db import Database
from railmon.storage.models import (
    BottleneckNode,
    BottleneckReport,
    BottleneckSeverity,
    CorridorPunctualitySummary,
    DatabaseStats,
    RecordingSessionDB,
    ReplayBounds,
    ReplayObservation,
    SegmentTransitReport,
    SegmentTransitStats,
    SpeedProfilePoint,
    StationDwellRecord,
    TelemetryHistoryRow,
    TripSummary,
    canonicalize_iso_utc,
    format_utc_iso,
    iso_utc_now,
    normalize_end_bound,
    normalize_start_bound,
    parse_iso_utc_datetime,
)
from railmon.domain import TrainPosition

logger = logging.getLogger(__name__)

MIN_SEGMENT_TRANSIT_SEC: float = 60.0       # Discard ~2s flip ticks, trailing flips, and GPS bounces
MAX_SEGMENT_TRANSIT_SEC: float = 21600.0    # 6h upper sanity ceiling for inter-station transit
NULL_SCHEDULE_TRIP_GAP_SEC: float = 3600.0  # 1h silence splits separate trips when schedule_id IS NULL
SEGMENT_CRUISE_MIN_SPEED_KMH: float = 2.0   # Exclude stationary dwell rows from segment cruise speed
DEFAULT_ARCHIVE_CHUNK_SIZE: int = 5000      # Bounded rows per archival transaction chunk
SQLITE_IN_CLAUSE_CHUNK_SIZE: int = 500      # Strictly below SQLITE_MAX_VARIABLE_NUMBER (999)



from railmon.storage.exporters import validate_export_path
from railmon.storage.repository_helpers import (
    _append_recorded_at_filters,
    _canon_ts_sql,
    _epoch_to_iso_utc,
    parse_iso_to_epoch,
)

def _iter_chunks(
    items: Sequence[Any],
    chunk_size: int = SQLITE_IN_CLAUSE_CHUNK_SIZE,
) -> Generator[Sequence[Any], None, None]:
    """Yield bounded contiguous slices of items to stay under SQLITE_MAX_VARIABLE_NUMBER."""
    step = max(1, int(chunk_size))
    for idx in range(0, len(items), step):
        yield items[idx : idx + step]



def _compute_archive_row_digest(payload_16: Tuple[Any, ...]) -> str:
    """Compute deterministic SHA-256 content digest for a 16-column archived telemetry payload."""
    serialized = json.dumps(payload_16, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()



class RepositoryArchiverMixin:
    """Chunked retention archival methods for HistoricalRepository."""

    db: Database

    def resolve_archive_path(self, archive_path: Optional[str] = None) -> str:
        """Resolve and validate target SQLite archive database path."""
        if archive_path is not None and archive_path.strip():
            candidate = archive_path.strip()
            if candidate != ":memory:" and not candidate.startswith("file::memory:"):
                resolved = validate_export_path(candidate)
            else:
                resolved = candidate
        elif self.db._is_memory:
            raise ValueError("archive_path must be explicitly provided for in-memory databases")
        else:
            base, ext = os.path.splitext(self.db.db_path)
            resolved = f"{base}_archive{ext or '.db'}"

        if not self.db._is_memory and not resolved.startswith("file::memory:") and resolved != ":memory:":
            if os.path.abspath(resolved) == os.path.abspath(self.db.db_path):
                raise ValueError("archive_path cannot be identical to the active database path")
        return resolved

    @staticmethod
    def _iso_or_str(val: Any) -> str:
        """Normalize datetime or raw value to canonical 27-char UTC ISO-8601 string."""
        return canonicalize_iso_utc(val)

    @staticmethod
    def _iso_or_raw(val: Any) -> Any:
        """Normalize non-None timestamp value to canonical 27-char UTC ISO-8601 string."""
        if val is None:
            return None
        return canonicalize_iso_utc(val)

    def _collect_archive_payload(
        self,
        cutoff_clean: str,
        cutoff_date: str,
        chunk_size: int = DEFAULT_ARCHIVE_CHUNK_SIZE,
    ) -> Tuple[List[Tuple[Any, ...]], List[Tuple[Any, ...]], List[Tuple[Any, ...]], List[Tuple[Any, ...]]]:
        """Read one bounded chunk of aged telemetry rows and referenced parents from hot database."""
        canon_expr = _canon_ts_sql("recorded_at")
        where_clauses: List[str] = []
        where_params: List[Any] = []
        _append_recorded_at_filters(
            where_clauses,
            where_params,
            col="recorded_at",
            start_bound=None,
            end_bound=cutoff_clean,
            include_start=True,
            include_end=False,
        )
        where_sql = " AND ".join(where_clauses)

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(
                    f"""
                    SELECT
                        id, train_number, schedule_id, recorded_at, lat, lng, speed, course,
                        track_heading, altitude, delay_min, status, progress, chainage_m,
                        dist_to_dest_m, next_station, corridor, vehicle_id, recorded_epoch
                    FROM telemetry_history
                    WHERE {where_sql}
                    ORDER BY ({canon_expr}) ASC, id ASC
                    LIMIT ?;
                    """,
                    [*where_params, int(chunk_size)],
                )
                telemetry_rows = [tuple(r) for r in cur.fetchall()]
                if not telemetry_rows:
                    return [], [], [], []

                train_numbers = sorted({str(r[1]) for r in telemetry_rows if r[1] is not None})
                schedule_ids = sorted({str(r[2]) for r in telemetry_rows if r[2] is not None})
                train_rows = self._fetch_trains_for_archive(cur, train_numbers)
                trip_rows, stop_rows = self._fetch_schedules_for_archive(cur, schedule_ids)
            finally:
                cur.close()

        normalized_telemetry: List[Tuple[Any, ...]] = [
            (
                int(r[0]), r[1], r[2], self._iso_or_str(r[3]), r[4], r[5], r[6], r[7],
                r[8], r[9], r[10], r[11], r[12], r[13], r[14], r[15], r[16], r[17], r[18],
            )
            for r in telemetry_rows
        ]
        return normalized_telemetry, train_rows, trip_rows, stop_rows

    def _fetch_trains_for_archive(
        self,
        cur: Any,
        train_numbers: List[str],
    ) -> List[Tuple[Any, ...]]:
        """Fetch referenced train records for archival in bounded IN-clause chunks."""
        if not train_numbers:
            return []
        results: List[Tuple[Any, ...]] = []
        for id_chunk in _iter_chunks(train_numbers, SQLITE_IN_CLAUSE_CHUNK_SIZE):
            placeholders = ",".join("?" for _ in id_chunk)
            cur.execute(
                f"""
                SELECT
                    train_number, locomotive_number, default_name, train_type,
                    service_type, first_observed_at, last_observed_at
                FROM trains
                WHERE train_number IN ({placeholders});
                """,
                tuple(id_chunk),
            )
            for r in cur.fetchall():
                results.append(
                    (r[0], r[1], r[2], r[3], r[4], self._iso_or_str(r[5]), self._iso_or_str(r[6]))
                )
        return results

    def _fetch_schedules_for_archive(
        self,
        cur: Any,
        sorted_schedule_ids: List[str],
    ) -> Tuple[List[Tuple[Any, ...]], List[Tuple[Any, ...]]]:
        """Fetch referenced scheduled_trips and schedule_stops in bounded IN-clause chunks."""
        if not sorted_schedule_ids:
            return [], []
        trip_rows: List[Tuple[Any, ...]] = []
        stop_rows: List[Tuple[Any, ...]] = []
        for id_chunk in _iter_chunks(sorted_schedule_ids, SQLITE_IN_CLAUSE_CHUNK_SIZE):
            sched_placeholders = ",".join("?" for _ in id_chunk)
            cur.execute(
                f"""
                SELECT
                    schedule_id, train_number, origin, destination, corridor,
                    service_date, scheduled_departure, scheduled_arrival, raw_json, created_at
                FROM scheduled_trips
                WHERE schedule_id IN ({sched_placeholders});
                """,
                tuple(id_chunk),
            )
            for r in cur.fetchall():
                trip_rows.append(
                    (
                        r[0], r[1], r[2], r[3], r[4], r[5],
                        self._iso_or_raw(r[6]), self._iso_or_raw(r[7]), r[8], self._iso_or_raw(r[9]),
                    )
                )

            cur.execute(
                f"""
                SELECT
                    schedule_id, stop_sequence, station_id, station_name,
                    scheduled_arrival, scheduled_departure, actual_arrival,
                    actual_departure, platform, delay_sec
                FROM schedule_stops
                WHERE schedule_id IN ({sched_placeholders})
                ORDER BY schedule_id ASC, stop_sequence ASC;
                """,
                tuple(id_chunk),
            )
            for r in cur.fetchall():
                stop_rows.append(
                    (
                        r[0], r[1], r[2], r[3],
                        self._iso_or_raw(r[4]), self._iso_or_raw(r[5]),
                        self._iso_or_raw(r[6]), self._iso_or_raw(r[7]), r[8], r[9],
                    )
                )
        return trip_rows, stop_rows

    @staticmethod
    def _upsert_archive_parents(
        arch_cur: Any,
        train_rows: Sequence[Tuple[Any, ...]],
        trip_rows: Sequence[Tuple[Any, ...]],
        stop_rows: Sequence[Tuple[Any, ...]],
    ) -> None:
        """Upsert referenced trains, scheduled_trips, and schedule_stops into archive DB."""
        if train_rows:
            arch_cur.executemany(
                """
                INSERT INTO trains (
                    train_number, locomotive_number, default_name, train_type, service_type,
                    first_observed_at, last_observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(train_number) DO UPDATE SET
                    locomotive_number = COALESCE(excluded.locomotive_number, trains.locomotive_number),
                    default_name = COALESCE(excluded.default_name, trains.default_name),
                    train_type = COALESCE(excluded.train_type, trains.train_type),
                    service_type = COALESCE(excluded.service_type, trains.service_type),
                    first_observed_at = MIN(trains.first_observed_at, excluded.first_observed_at),
                    last_observed_at = MAX(trains.last_observed_at, excluded.last_observed_at);
                """,
                train_rows,
            )

        if trip_rows:
            arch_cur.executemany(
                """
                INSERT INTO scheduled_trips (
                    schedule_id, train_number, origin, destination, corridor,
                    service_date, scheduled_departure, scheduled_arrival, raw_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(schedule_id) DO UPDATE SET
                    origin = COALESCE(scheduled_trips.origin, excluded.origin),
                    destination = COALESCE(scheduled_trips.destination, excluded.destination),
                    corridor = COALESCE(scheduled_trips.corridor, excluded.corridor);
                """,
                trip_rows,
            )

        if stop_rows:
            arch_cur.executemany(
                """
                INSERT OR IGNORE INTO schedule_stops (
                    schedule_id, stop_sequence, station_id, station_name,
                    scheduled_arrival, scheduled_departure, actual_arrival,
                    actual_departure, platform, delay_sec
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                stop_rows,
            )

    def _write_archive_chunk(
        self,
        archive_db: Database,
        normalized_telemetry: Sequence[Tuple[Any, ...]],
        train_rows: Sequence[Tuple[Any, ...]],
        trip_rows: Sequence[Tuple[Any, ...]],
        stop_rows: Sequence[Tuple[Any, ...]],
    ) -> None:
        """Persist one chunk into archive DB using provenance deduplication and fresh archive PKs."""
        with archive_db.transaction() as arch_cur:
            self._upsert_archive_parents(arch_cur, train_rows, trip_rows, stop_rows)
            arch_cur.execute(
                """
                CREATE TABLE IF NOT EXISTS archive_provenance (
                    source_row_id INTEGER NOT NULL,
                    row_digest TEXT NOT NULL,
                    PRIMARY KEY (source_row_id, row_digest)
                );
                """
            )
            new_rows: List[Tuple[Any, ...]] = []
            for full_row in normalized_telemetry:
                src_id = int(full_row[0])
                payload_16 = full_row[1:]
                digest = _compute_archive_row_digest(payload_16)
                arch_cur.execute(
                    """
                    INSERT OR IGNORE INTO archive_provenance (source_row_id, row_digest)
                    VALUES (?, ?);
                    """,
                    (src_id, digest),
                )
                if arch_cur.rowcount == 1:
                    new_rows.append(payload_16)

            if new_rows:
                arch_cur.executemany(
                    """
                    INSERT INTO telemetry_history (
                        train_number, schedule_id, recorded_at, lat, lng, speed, course,
                        track_heading, altitude, delay_min, status, progress, chainage_m,
                        dist_to_dest_m, next_station, corridor, vehicle_id, recorded_epoch
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    new_rows,
                )

    def _delete_archived_ids(self, archived_ids: Sequence[int]) -> int:
        """Evict strictly the exact archived telemetry row IDs from the hot database."""
        if not archived_ids:
            return 0
        deleted = 0
        with self.db.transaction() as hot_cur:
            for id_slice in _iter_chunks(archived_ids, SQLITE_IN_CLAUSE_CHUNK_SIZE):
                placeholders = ",".join("?" for _ in id_slice)
                hot_cur.execute(
                    f"DELETE FROM telemetry_history WHERE id IN ({placeholders});",
                    tuple(id_slice),
                )
                if hot_cur.rowcount is not None and hot_cur.rowcount > 0:
                    deleted += hot_cur.rowcount
        return deleted

    def _archive_and_prune_old_trips(self, archive_db: Database, cutoff_date: str) -> None:
        """Archive unreferenced old scheduled_trips and evict them safely from hot DB."""
        if len(cutoff_date) != 10:
            return
        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    SELECT schedule_id, train_number
                    FROM scheduled_trips
                    WHERE service_date < ?
                      AND NOT EXISTS (
                          SELECT 1 FROM telemetry_history
                          WHERE telemetry_history.schedule_id = scheduled_trips.schedule_id
                      );
                    """,
                    (cutoff_date,),
                )
                old_trips = cur.fetchall()
                if not old_trips:
                    return
                sched_ids = sorted({str(r[0]) for r in old_trips if r[0] is not None})
                train_nums = sorted({str(r[1]) for r in old_trips if r[1] is not None})
                train_rows = self._fetch_trains_for_archive(cur, train_nums)
                trip_rows, stop_rows = self._fetch_schedules_for_archive(cur, sched_ids)
            finally:
                cur.close()

        with archive_db.transaction() as arch_cur:
            self._upsert_archive_parents(arch_cur, train_rows, trip_rows, stop_rows)

        with self.db.transaction() as hot_cur:
            hot_cur.execute(
                """
                DELETE FROM scheduled_trips
                WHERE service_date < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM telemetry_history
                      WHERE telemetry_history.schedule_id = scheduled_trips.schedule_id
                  );
                """,
                (cutoff_date,),
            )

    def archive_before(
        self,
        cutoff_iso: str,
        archive_path: Optional[str] = None,
        chunk_size: int = DEFAULT_ARCHIVE_CHUNK_SIZE,
        stop_event: Optional[threading.Event] = None,
    ) -> int:
        """
        Archive historical telemetry records older than cutoff_iso (exclusive)
        along with referenced trains, scheduled_trips, and schedule_stops into
        an archive SQLite database in bounded chunks before evicting strictly
        the archived row IDs from the hot database.

        Args:
            cutoff_iso: ISO-8601 UTC timestamp cutoff (e.g., '2026-11-01T00:00:00Z').
            archive_path: Target archive SQLite database path (defaults to <db_stem>_archive.db).
            chunk_size: Maximum telemetry rows archived per transaction chunk.
            stop_event: Optional cooperative cancellation event checked between chunks.

        Returns:
            Number of telemetry_history rows archived and removed from the hot database.
        """
        if not cutoff_iso or not cutoff_iso.strip():
            raise ValueError("cutoff_iso must be a non-empty ISO-8601 timestamp string")
        if chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer")

        cutoff_dt = parse_iso_utc_datetime(cutoff_iso.strip())
        if cutoff_dt is None:
            raise ValueError(f"Invalid ISO-8601 timestamp for cutoff_iso: '{cutoff_iso}'")

        cutoff_canon = format_utc_iso(cutoff_dt)
        cutoff_date = cutoff_canon[:10]
        target_archive_path = self.resolve_archive_path(archive_path)

        archive_db: Optional[Database] = None
        total_deleted = 0
        interrupted = False

        try:
            while stop_event is None or not stop_event.is_set():
                normalized_telemetry, train_rows, trip_rows, stop_rows = self._collect_archive_payload(
                    cutoff_canon,
                    cutoff_date,
                    chunk_size=chunk_size,
                )
                if not normalized_telemetry:
                    break

                if archive_db is None:
                    archive_db = Database(target_archive_path)

                self._write_archive_chunk(
                    archive_db=archive_db,
                    normalized_telemetry=normalized_telemetry,
                    train_rows=train_rows,
                    trip_rows=trip_rows,
                    stop_rows=stop_rows,
                )

                archived_ids = [int(r[0]) for r in normalized_telemetry]
                chunk_deleted = self._delete_archived_ids(archived_ids)
                total_deleted += chunk_deleted

                if chunk_deleted == 0 or len(normalized_telemetry) < chunk_size:
                    break
            else:
                interrupted = True

            if archive_db is not None:
                if not interrupted:
                    self._archive_and_prune_old_trips(archive_db, cutoff_date)
                archive_db.checkpoint_wal("TRUNCATE")
        finally:
            if archive_db is not None:
                archive_db.close()

        if total_deleted > 0:
            try:
                self.db.checkpoint_wal("PASSIVE")
            except (sqlite3.Error, OSError) as exc:
                logger.warning("Hot DB passive WAL checkpoint after archival failed: %s", exc)

        return total_deleted

