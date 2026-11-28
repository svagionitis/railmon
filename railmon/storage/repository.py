"""Core HistoricalRepository OLTP queries, DVR replay, and DB stats (Layer 3)."""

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



from railmon.storage.analytics import RepositoryAnalyticsMixin, _compute_percentile
from railmon.storage.archiver import (
    RepositoryArchiverMixin,
    _compute_archive_row_digest,
    _iter_chunks,
)
from railmon.storage.exporters import (
    RepositoryExportersMixin,
    _extract_in_memory_trajectory_points,
    _sanitize_csv_cell,
    _sanitize_csv_row,
    _write_in_memory_csv_stream,
    export_in_memory_csv,
    export_in_memory_geojson,
    sanitize_train_identifier,
    validate_export_path,
)
from railmon.storage.repository_helpers import (
    _append_recorded_at_filters,
    _build_replay_observation,
    _canon_ts_sql,
    _epoch_to_iso_utc,
    parse_iso_to_epoch,
)

class HistoricalRepository(
    RepositoryAnalyticsMixin,
    RepositoryExportersMixin,
    RepositoryArchiverMixin,
):
    """High-level read/analytics/export/archive repository over SQLite WAL storage."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._segment_stats_cache: Dict[str, Tuple[float, Dict[Tuple[str, str], SegmentTransitStats]]] = {}

    # -------------------------------------------------------------------------
    # 1. Telemetry Retrieval & Trajectory Replay
    # -------------------------------------------------------------------------

    def get_train_history(
        self,
        train_number: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        limit: Optional[int] = None,
        order: str = "ASC",
    ) -> List[TelemetryHistoryRow]:
        """
        Retrieve chronologically ordered telemetry breadcrumbs for a specific train.

        Args:
            train_number: Hellenic Railways train identifier (e.g. '1597', 'IC50').
            start_time: Optional ISO timestamp lower bound (inclusive).
            end_time: Optional ISO timestamp upper bound (inclusive).
            limit: Maximum number of rows to return (None for all).
            order: 'ASC' for chronological replay, 'DESC' for most recent first.

        Returns:
            List of TelemetryHistoryRow instances.
        """
        order_upper = order.strip().upper()
        if order_upper not in ("ASC", "DESC"):
            raise ValueError(f"Invalid order '{order}': must be 'ASC' or 'DESC'")

        canon_expr = _canon_ts_sql("recorded_at")
        where_clauses: List[str] = ["train_number = ?"]
        params: List[Any] = [train_number]
        _append_recorded_at_filters(
            where_clauses,
            params,
            col="recorded_at",
            start_bound=start_time,
            end_bound=end_time,
            include_start=True,
            include_end=True,
        )

        query_parts = [
            "SELECT id, train_number, schedule_id, recorded_at, lat, lng, speed, course,",
            "       track_heading, altitude, delay_min, status, progress, chainage_m,",
            "       dist_to_dest_m, next_station, corridor",
            "FROM telemetry_history",
            "WHERE " + " AND ".join(where_clauses),
            f"ORDER BY ({canon_expr}) {order_upper}, id {order_upper}",
        ]

        if limit is not None:
            if limit < 0:
                raise ValueError("Limit must be non-negative")
            query_parts.append("LIMIT ?")
            params.append(limit)

        sql = " ".join(query_parts) + ";"

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(sql, params)
                return [TelemetryHistoryRow.from_db_row(row) for row in cur.fetchall()]
            finally:
                cur.close()

    def iter_train_history(
        self,
        train_number: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        chunk_size: int = 2000,
        order: str = "ASC",
        limit: Optional[int] = None,
    ) -> Generator[TelemetryHistoryRow, None, None]:
        """
        Stream large telemetry sequences using a memory-efficient cursor generator.
        """
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        order_upper = order.upper()
        if order_upper not in ("ASC", "DESC"):
            raise ValueError("Order must be 'ASC' or 'DESC'")
        if limit is not None and limit < 0:
            raise ValueError("Limit must be non-negative")

        canon_expr = _canon_ts_sql("recorded_at")
        where_clauses: List[str] = ["train_number = ?"]
        params: List[Any] = [train_number]
        _append_recorded_at_filters(
            where_clauses,
            params,
            col="recorded_at",
            start_bound=start_time,
            end_bound=end_time,
            include_start=True,
            include_end=True,
        )

        limit_sql = ""
        if limit is not None:
            limit_sql = " LIMIT ?"
            params.append(limit)

        sql = (
            "SELECT id, train_number, schedule_id, recorded_at, lat, lng, speed, course, "
            "       track_heading, altitude, delay_min, status, progress, chainage_m, "
            "       dist_to_dest_m, next_station, corridor "
            "FROM telemetry_history "
            f"WHERE {' AND '.join(where_clauses)} "
            f"ORDER BY ({canon_expr}) {order_upper}, id {order_upper}{limit_sql};"
        )

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(sql, params)
                while True:
                    rows = cur.fetchmany(chunk_size)
                    if not rows:
                        break
                    for row in rows:
                        yield TelemetryHistoryRow.from_db_row(row)
            finally:
                cur.close()

    def get_replay_bounds(
        self,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> Optional[ReplayBounds]:
        """
        Resolve earliest and latest telemetry timestamps and observation counts for DVR replay.

        Args:
            start_time: Optional ISO-8601 lower bound filter.
            end_time: Optional ISO-8601 upper bound filter.

        Returns:
            ReplayBounds if the database contains matching telemetry rows, else None.
        """
        canon_expr = _canon_ts_sql("recorded_at")
        where_clauses: List[str] = []
        params: List[Any] = []
        _append_recorded_at_filters(
            where_clauses,
            params,
            col="recorded_at",
            start_bound=start_time,
            end_bound=end_time,
            include_start=True,
            include_end=True,
        )
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        sql = (
            "SELECT "
            f"MIN({canon_expr}) AS min_ts, "
            f"MAX({canon_expr}) AS max_ts, "
            "COUNT(*) AS total_rows, "
            "COUNT(DISTINCT train_number) AS total_trains "
            "FROM telemetry_history "
            f"{where_sql};"
        )
        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(sql, params)
                row = cur.fetchone()
            finally:
                cur.close()

        if row is None or not row["total_rows"] or row["min_ts"] is None or row["max_ts"] is None:
            return None

        min_iso = self._iso_or_str(row["min_ts"])
        max_iso = self._iso_or_str(row["max_ts"])
        min_ep = parse_iso_to_epoch(min_iso)
        max_ep = max(min_ep, parse_iso_to_epoch(max_iso))

        return ReplayBounds(
            min_recorded_at=min_iso,
            max_recorded_at=max_iso,
            min_epoch=min_ep,
            max_epoch=max_ep,
            total_rows=int(row["total_rows"]),
            total_trains=int(row["total_trains"] or 0),
        )

    def get_replay_observations(
        self,
        start_time: str,
        end_time: str,
        include_start: bool = False,
    ) -> List[ReplayObservation]:
        """
        Retrieve chronologically ordered telemetry observations within a replay time window,
        enriched with vehicle metadata from `trains` and route endpoints from `scheduled_trips`.

        Args:
            start_time: Window start ISO-8601 UTC timestamp.
            end_time: Window end ISO-8601 UTC timestamp (inclusive).
            include_start: If True, uses `recorded_at >= start_time`; else `recorded_at > start_time`.

        Returns:
            List of ReplayObservation objects ordered by (canonical recorded_at ASC, id ASC).
        """
        canon_expr = _canon_ts_sql("th.recorded_at")
        where_clauses: List[str] = []
        params: List[Any] = []
        _append_recorded_at_filters(
            where_clauses,
            params,
            col="th.recorded_at",
            start_bound=start_time,
            end_bound=end_time,
            include_start=include_start,
            include_end=True,
        )
        where_sql = " AND ".join(where_clauses)
        sql = (
            "SELECT "
            "th.id, th.train_number, th.schedule_id, th.recorded_at, th.lat, th.lng, "
            "th.speed, th.course, th.track_heading, th.altitude, th.delay_min, th.status, "
            "th.progress, th.chainage_m, th.dist_to_dest_m, th.next_station, "
            "COALESCE(th.corridor, st.corridor) AS corridor, "
            "t.locomotive_number, t.default_name, t.train_type, t.service_type, "
            "st.origin, st.destination "
            "FROM telemetry_history th "
            "LEFT JOIN trains t ON th.train_number = t.train_number "
            "LEFT JOIN scheduled_trips st ON th.schedule_id = st.schedule_id "
            f"WHERE {where_sql} "
            f"ORDER BY ({canon_expr}) ASC, th.id ASC;"
        )
        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(sql, params)
                return [_build_replay_observation(r) for r in cur.fetchall()]
            finally:
                cur.close()

    def get_replay_snapshot_at(
        self,
        target_epoch: float,
        lookback_sec: float = 900.0,
    ) -> List[ReplayObservation]:
        """
        Retrieve all telemetry observations within [target_epoch - lookback_sec, target_epoch]
        to reconstruct point-in-time train positions and breadcrumb trails after a timeline seek.

        Args:
            target_epoch: Target virtual clock UTC epoch timestamp in seconds.
            lookback_sec: Lookback window in seconds (default: 900.0s / 15m to cover deadband heartbeats).

        Returns:
            Chronological list of ReplayObservation instances up to target_epoch.
        """
        safe_lookback = max(1.0, float(lookback_sec))
        start_iso = _epoch_to_iso_utc(float(target_epoch) - safe_lookback)
        end_iso = _epoch_to_iso_utc(float(target_epoch))
        return self.get_replay_observations(start_iso, end_iso, include_start=True)

    def _fetch_gtfs_schedules(
        self,
        schedule_ids: List[str],
    ) -> Dict[str, Dict[str, Any]]:
        """Load scheduled_trips and schedule_stops metadata for GTFS-RT TripUpdates."""
        if not schedule_ids:
            return {}
        schedules: Dict[str, Dict[str, Any]] = {}

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                for id_chunk in _iter_chunks(schedule_ids, SQLITE_IN_CLAUSE_CHUNK_SIZE):
                    placeholders = ",".join("?" for _ in id_chunk)
                    cur.execute(
                        f"SELECT schedule_id, train_number, origin, destination, corridor, "
                        f"scheduled_departure, scheduled_arrival "
                        f"FROM scheduled_trips WHERE schedule_id IN ({placeholders});",
                        tuple(id_chunk),
                    )
                    for r in cur.fetchall():
                        sid = str(r["schedule_id"])
                        schedules[sid] = {
                            "scheduleId": sid,
                            "trainNumber": str(r["train_number"]),
                            "origin": r["origin"],
                            "destination": r["destination"],
                            "corridor": r["corridor"],
                            "scheduledDeparture": self._iso_or_raw(r["scheduled_departure"]),
                            "scheduledArrival": self._iso_or_raw(r["scheduled_arrival"]),
                            "stops": [],
                        }

                    cur.execute(
                        f"SELECT schedule_id, stop_sequence, station_id, station_name, "
                        f"scheduled_arrival, scheduled_departure, actual_arrival, "
                        f"actual_departure, platform, delay_sec "
                        f"FROM schedule_stops WHERE schedule_id IN ({placeholders}) "
                        f"ORDER BY schedule_id ASC, stop_sequence ASC;",
                        tuple(id_chunk),
                    )
                    for s in cur.fetchall():
                        sid = str(s["schedule_id"])
                        if sid not in schedules:
                            schedules[sid] = {"scheduleId": sid, "stops": []}
                        schedules[sid]["stops"].append(
                            {
                                "stop_sequence": int(s["stop_sequence"]),
                                "station_id": s["station_id"],
                                "station_name": str(s["station_name"]),
                                "scheduled_arrival": self._iso_or_raw(s["scheduled_arrival"]),
                                "scheduled_departure": self._iso_or_raw(s["scheduled_departure"]),
                                "actual_arrival": self._iso_or_raw(s["actual_arrival"]),
                                "actual_departure": self._iso_or_raw(s["actual_departure"]),
                                "platform": s["platform"],
                                "delay_sec": int(s["delay_sec"] or 0),
                            }
                        )
            finally:
                cur.close()
        return schedules

    def get_gtfs_snapshot(
        self,
        at_time: Optional[str] = None,
        window_sec: int = 120,
    ) -> Tuple[List[TrainPosition], Dict[str, Dict[str, Any]], float]:
        """Reconstruct a point-in-time fleet snapshot and timetables for GTFS-RT export.

        Args:
            at_time: Optional ISO-8601 UTC target timestamp (defaults to latest recorded row).
            window_sec: Lookback window in seconds to capture active trains (default: 120).

        Returns:
            Tuple of (latest_positions, schedules_by_id, snapshot_epoch).
        """
        if window_sec <= 0:
            raise ValueError(f"window_sec must be > 0, got {window_sec}")

        if at_time is not None and at_time.strip():
            target_epoch = parse_iso_to_epoch(at_time.strip())
            if target_epoch <= 0.0:
                raise ValueError(f"Invalid ISO-8601 timestamp for --at: '{at_time}'")
        else:
            bounds = self.get_replay_bounds()
            if bounds is None:
                return [], {}, 0.0
            target_epoch = bounds.max_epoch

        observations = self.get_replay_snapshot_at(
            target_epoch=target_epoch,
            lookback_sec=float(window_sec),
        )
        if not observations:
            return [], {}, target_epoch

        latest_by_train: Dict[str, TrainPosition] = {}
        for obs in observations:
            latest_by_train[obs.position.train_number] = obs.position

        positions = list(latest_by_train.values())
        sched_ids = sorted({p.schedule_id for p in positions if p.schedule_id})
        schedules = self._fetch_gtfs_schedules(sched_ids)
        return positions, schedules, target_epoch

    # -------------------------------------------------------------------------
    # 2. Trip & Service Discovery
    # -------------------------------------------------------------------------

    def get_active_trips(
        self,
        service_date: Optional[str] = None,
        corridor: Optional[str] = None,
        limit: int = 100,
    ) -> List[TripSummary]:
        """
        Discover recorded train trips grouped by train number and calendar date.
        Derives operational statistics (speed, delay, start/end) directly from history.

        Args:
            service_date: ISO date string 'YYYY-MM-DD' (None returns all dates).
            corridor: Filter by specific railway corridor.
            limit: Max trips to return.
        """
        if limit < 0:
            raise ValueError("Limit must be non-negative")

        where_clauses: List[str] = []
        params: List[Any] = []
        if service_date is not None and service_date.strip():
            day_str = service_date.strip()
            _append_recorded_at_filters(
                where_clauses,
                params,
                col="th.recorded_at",
                start_bound=normalize_start_bound(day_str),
                end_bound=normalize_end_bound(day_str),
                include_start=True,
                include_end=True,
            )
        if corridor is not None and corridor.strip():
            where_clauses.append("th.corridor = ?")
            params.append(corridor.strip())

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        query = f"""
        SELECT 
            th.train_number,
            th.schedule_id,
            SUBSTR(th.recorded_at, 1, 10) AS service_date,
            th.corridor,
            MIN(th.recorded_at) AS first_seen,
            MAX(th.recorded_at) AS last_seen,
            COUNT(*) AS total_points,
            MAX(th.delay_min) AS max_delay_min,
            ROUND(AVG(th.delay_min), 1) AS avg_delay_min,
            ROUND(MAX(th.speed), 1) AS max_speed_kmh,
            ROUND(AVG(th.speed), 1) AS avg_speed_kmh,
            st.origin,
            st.destination
        FROM telemetry_history th
        LEFT JOIN scheduled_trips st ON th.schedule_id = st.schedule_id
        {where_sql}
        GROUP BY th.train_number, SUBSTR(th.recorded_at, 1, 10), th.corridor
        ORDER BY first_seen DESC
        LIMIT ?;
        """
        params.append(limit)
        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(query, params)
                return [TripSummary.from_db_row(row) for row in cur.fetchall()]
            finally:
                cur.close()


    def get_recording_sessions(self, limit: int = 50) -> List[RecordingSessionDB]:
        """Retrieve recent recorder session audit logs."""
        query = """
        SELECT session_id, started_at, ended_at, mode, total_records_written, client_version
        FROM recording_sessions
        ORDER BY session_id DESC
        LIMIT ?;
        """
        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(query, (limit,))
                return [RecordingSessionDB.from_db_row(row) for row in cur.fetchall()]
            finally:
                cur.close()

    def get_database_stats(self) -> DatabaseStats:
        """Calculate total rows, file size, date bounds, and storage metrics."""
        canon_expr = _canon_ts_sql("recorded_at")
        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                # 1. Total telemetry rows, date bounds
                cur.execute(
                    f"SELECT COUNT(*), MIN({canon_expr}), MAX({canon_expr}) FROM telemetry_history;"
                )
                row = cur.fetchone()
                total_telemetry = row[0] or 0
                earliest = self._iso_or_raw(row[1])
                latest = self._iso_or_raw(row[2])

                # 2. Total trains
                cur.execute("SELECT COUNT(*) FROM trains;")
                total_trains = cur.fetchone()[0] or 0

                # 3. Total trips
                cur.execute("SELECT COUNT(*) FROM scheduled_trips;")
                total_trips = cur.fetchone()[0] or 0

                # 4. Total sessions
                cur.execute("SELECT COUNT(*) FROM recording_sessions;")
                total_sessions = cur.fetchone()[0] or 0

                # 5. Check WAL mode
                cur.execute("PRAGMA journal_mode;")
                journal_mode = str(cur.fetchone()[0]).lower()
                wal_enabled = journal_mode == "wal"
            finally:
                cur.close()

        file_size_bytes = self.db.get_size_bytes()

        return DatabaseStats(
            total_telemetry_rows=total_telemetry,
            total_trains=total_trains,
            total_trips=total_trips,
            total_sessions=total_sessions,
            file_size_bytes=file_size_bytes,
            earliest_record=str(earliest) if earliest is not None else None,
            latest_record=str(latest) if latest is not None else None,
            wal_mode_enabled=wal_enabled,
        )


