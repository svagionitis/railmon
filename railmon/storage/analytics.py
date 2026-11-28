"""F-9.1 punctuality/bottleneck and F-9.2 segment transit analytics (Layer 3)."""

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



from railmon.storage.repository_helpers import (
    _append_recorded_at_filters,
    _canon_ts_sql,
    _epoch_to_iso_utc,
    parse_iso_to_epoch,
)

def _compute_percentile(sorted_values: Sequence[float], fraction: float) -> float:
    """Compute linear-interpolated percentile on a non-empty sorted numeric sequence."""
    n = len(sorted_values)
    if n == 0:
        return 0.0
    if n == 1:
        return float(sorted_values[0])
    pos = max(0.0, min(float(n - 1), float(fraction) * float(n - 1)))
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_values[lo])
    weight = pos - float(lo)
    return float(sorted_values[lo]) + weight * (float(sorted_values[hi]) - float(sorted_values[lo]))



class RepositoryAnalyticsMixin:
    """Analytical SQL query methods for HistoricalRepository."""

    db: Database

    def get_corridor_punctuality(
        self,
        corridor: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        on_time_threshold_min: int = 5,
    ) -> List[CorridorPunctualitySummary]:
        """
        Calculate punctuality rates and delay distributions aggregated by corridor.

        Args:
            corridor: Filter by corridor (None returns all corridors).
            start_date: ISO date 'YYYY-MM-DD' or timestamp lower bound (inclusive).
            end_date: ISO date 'YYYY-MM-DD' or timestamp upper bound (inclusive through 23:59:59.999999Z).
            on_time_threshold_min: Max minutes of delay considered 'on-time' (default: 5).

        Returns:
            List of CorridorPunctualitySummary records sorted by punctuality percentage.
        """
        where_clauses: List[str] = ["corridor IS NOT NULL"]
        where_params: List[Any] = []
        if corridor is not None:
            where_clauses.append("corridor = ?")
            where_params.append(corridor)
        _append_recorded_at_filters(
            where_clauses,
            where_params,
            col="recorded_at",
            start_bound=start_date,
            end_bound=end_date,
            include_start=True,
            include_end=True,
        )

        query = (
            "SELECT "
            "corridor, "
            "COUNT(DISTINCT train_number) AS total_trips, "
            "COUNT(*) AS total_observations, "
            "ROUND(AVG(delay_min), 1) AS avg_delay_min, "
            "MAX(delay_min) AS max_delay_min, "
            "SUM(CASE WHEN delay_min <= ? THEN 1 ELSE 0 END) AS on_time_count, "
            "SUM(CASE WHEN delay_min > ? THEN 1 ELSE 0 END) AS delayed_count, "
            "SUM(CASE WHEN delay_min >= 30 THEN 1 ELSE 0 END) AS severe_delay_count, "
            "ROUND(100.0 * SUM(CASE WHEN delay_min <= ? THEN 1 ELSE 0 END) / COUNT(*), 1) AS punctuality_rate_pct "
            "FROM telemetry_history "
            f"WHERE {' AND '.join(where_clauses)} "
            "GROUP BY corridor "
            "ORDER BY punctuality_rate_pct DESC, avg_delay_min ASC;"
        )
        params: List[Any] = [
            on_time_threshold_min,
            on_time_threshold_min,
            on_time_threshold_min,
            *where_params,
        ]

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(query, params)
                return [
                    CorridorPunctualitySummary.from_db_row(
                        row, start_date=start_date, end_date=end_date
                    )
                    for row in cur.fetchall()
                ]
            finally:
                cur.close()

    # -------------------------------------------------------------------------
    # 4. Kinematic & Station Stop Profiling
    # -------------------------------------------------------------------------

    def get_speed_profile(
        self,
        train_number: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
    ) -> List[SpeedProfilePoint]:
        """
        Extract speed, elevation, and chainage profile along track distance.
        """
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

        sql = (
            "SELECT recorded_at, speed, lat, lng, chainage_m, dist_to_dest_m, altitude "
            "FROM telemetry_history "
            f"WHERE {' AND '.join(where_clauses)} "
            f"ORDER BY ({canon_expr}) ASC, id ASC;"
        )

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(sql, params)
                return [SpeedProfilePoint.from_db_row(row) for row in cur.fetchall()]
            finally:
                cur.close()

    def get_station_dwell_times(
        self,
        train_number: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        speed_threshold_kmh: float = 2.0,
        min_dwell_sec: int = 20,
    ) -> List[StationDwellRecord]:
        """
        Detect station dwell events by identifying contiguous stationary intervals
        grouped by reported next_station name.
        """
        canon_expr = _canon_ts_sql("recorded_at")
        where_clauses: List[str] = ["train_number = ?"]
        where_params: List[Any] = [train_number]
        _append_recorded_at_filters(
            where_clauses,
            where_params,
            col="recorded_at",
            start_bound=start_time,
            end_bound=end_time,
            include_start=True,
            include_end=True,
        )
        where_sql = " AND ".join(where_clauses)
        query = f"""
        WITH base AS (
            SELECT
                id,
                train_number,
                schedule_id,
                next_station AS station_name,
                ({canon_expr}) AS canon_ts,
                speed,
                COALESCE(delay_min, 0) AS delay_min
            FROM telemetry_history
            WHERE {where_sql}
        ),
        annotated AS (
            SELECT
                id,
                train_number,
                schedule_id,
                station_name,
                canon_ts AS recorded_at,
                delay_min,
                CASE WHEN speed <= ? AND station_name IS NOT NULL THEN 1 ELSE 0 END AS is_stopped,
                LAG(CASE WHEN speed <= ? AND station_name IS NOT NULL THEN 1 ELSE 0 END, 1, 0)
                    OVER (ORDER BY canon_ts ASC, id ASC) AS prev_stopped,
                LAG(station_name) OVER (ORDER BY canon_ts ASC, id ASC) AS prev_station,
                LAG(schedule_id) OVER (ORDER BY canon_ts ASC, id ASC) AS prev_schedule,
                LAG(canon_ts) OVER (ORDER BY canon_ts ASC, id ASC) AS prev_recorded_at
            FROM base
        ),
        islands AS (
            SELECT
                id,
                train_number,
                station_name,
                recorded_at,
                delay_min,
                SUM(
                    CASE
                        WHEN prev_stopped = 0
                          OR prev_station IS NOT station_name
                          OR COALESCE(prev_schedule, '') != COALESCE(schedule_id, '')
                          OR (JULIANDAY(recorded_at) - JULIANDAY(prev_recorded_at)) * 86400.0 > 1800.0
                        THEN 1
                        ELSE 0
                    END
                ) OVER (ORDER BY recorded_at ASC, id ASC) AS island_id
            FROM annotated
            WHERE is_stopped = 1
        ),
        island_delays AS (
            SELECT
                train_number,
                station_name,
                recorded_at,
                island_id,
                FIRST_VALUE(delay_min) OVER (
                    PARTITION BY island_id ORDER BY recorded_at ASC, id ASC
                ) AS arrival_delay_min,
                FIRST_VALUE(delay_min) OVER (
                    PARTITION BY island_id ORDER BY recorded_at DESC, id DESC
                ) AS departure_delay_min
            FROM islands
        )
        SELECT
            train_number,
            station_name,
            MIN(recorded_at) AS arrival_time,
            MAX(recorded_at) AS departure_time,
            CAST(ROUND((JULIANDAY(MAX(recorded_at)) - JULIANDAY(MIN(recorded_at))) * 86400.0) AS INTEGER) AS dwell_seconds,
            MIN(arrival_delay_min) AS arrival_delay_min,
            MIN(departure_delay_min) AS departure_delay_min
        FROM island_delays
        GROUP BY train_number, station_name, island_id
        HAVING dwell_seconds >= ?
        ORDER BY arrival_time ASC;
        """
        params: List[Any] = [
            *where_params,
            speed_threshold_kmh,
            speed_threshold_kmh,
            min_dwell_sec,
        ]

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                cur.execute(query, params)
                return [StationDwellRecord.from_db_row(row) for row in cur.fetchall()]
            finally:
                cur.close()

    @staticmethod
    def _build_analytics_filters(
        corridor: Optional[str],
        start_ts: Optional[str],
        end_ts: Optional[str],
        train_type: Optional[str],
    ) -> Tuple[str, List[Any]]:
        """Build dynamic sargable WHERE clause and bound params for corridor analytics queries."""
        clauses: List[str] = ["1 = 1"]
        params: List[Any] = []
        if corridor:
            corr_like = f"%{corridor}%"
            clauses.append("(st.corridor LIKE ? OR th.corridor LIKE ?)")
            params.extend([corr_like, corr_like])
        _append_recorded_at_filters(
            clauses,
            params,
            col="th.recorded_at",
            start_bound=start_ts,
            end_bound=end_ts,
            include_start=True,
            include_end=True,
        )
        if train_type:
            type_like = f"%{train_type}%"
            clauses.append("(t.train_type LIKE ? OR t.service_type LIKE ?)")
            params.extend([type_like, type_like])
        return " AND ".join(clauses), params

    def get_corridor_bottlenecks(
        self,
        corridor: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        train_type: Optional[str] = None,
        min_trips: int = 3,
        limit: int = 20,
    ) -> BottleneckReport:
        """
        Aggregate and rank corridor bottlenecks across stations and track segments.

        Evaluates station dwell times, delay deltas (delay accumulated while stopped or in transit),
        and maximum delays, normalizing them into a 0.0-100.0 Bottleneck Index.

        Args:
            corridor: Optional corridor filter (e.g. 'PATHE', 'Proastiakos').
            start_date: Optional start date/timestamp ISO string filter.
            end_date: Optional end date/timestamp ISO string filter.
            train_type: Optional train type filter ('intercity', 'suburban', etc.).
            min_trips: Minimum evaluated trips per node to exclude statistical outliers.
            limit: Maximum bottleneck entries to return.

        Returns:
            BottleneckReport containing metadata and ranked BottleneckNode entries.
        """
        start_ts = normalize_start_bound(start_date)
        end_ts = normalize_end_bound(end_date)
        where_sql, base_params = self._build_analytics_filters(
            corridor=corridor,
            start_ts=start_ts,
            end_ts=end_ts,
            train_type=train_type,
        )
        canon_expr = _canon_ts_sql("th.recorded_at")

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                # 1. Total trips and observations analyzed
                count_query = f"""
                SELECT
                    COUNT(DISTINCT th.train_number || '_' || COALESCE(th.schedule_id, '')) AS total_trips,
                    COUNT(th.id) AS total_obs
                FROM telemetry_history th
                LEFT JOIN scheduled_trips st ON th.schedule_id = st.schedule_id
                LEFT JOIN trains t ON th.train_number = t.train_number
                WHERE {where_sql};
                """
                cur.execute(count_query, base_params)
                cnt_row = cur.fetchone()
                total_trips = cnt_row[0] if cnt_row else 0
                total_obs = cnt_row[1] if cnt_row else 0

                if total_obs == 0:
                    return BottleneckReport(
                        corridor=corridor,
                        time_window_start=start_ts,
                        time_window_end=end_ts,
                        total_trips_analyzed=0,
                        total_observations_analyzed=0,
                        nodes=(),
                    )

                # 2. Extract dwell events and delay deltas per station node
                # Island clustering on stopped intervals (speed <= 2.0 km/h)
                dwell_query = f"""
                WITH base_rows AS (
                    SELECT
                        th.id,
                        th.train_number,
                        th.schedule_id,
                        th.next_station AS station_name,
                        ({canon_expr}) AS canon_ts,
                        th.speed,
                        COALESCE(th.delay_min, 0) AS delay_min
                    FROM telemetry_history th
                    LEFT JOIN scheduled_trips st ON th.schedule_id = st.schedule_id
                    LEFT JOIN trains t ON th.train_number = t.train_number
                    WHERE {where_sql}
                ),
                annotated AS (
                    SELECT
                        id,
                        train_number,
                        schedule_id,
                        station_name,
                        canon_ts AS recorded_at,
                        delay_min,
                        CASE WHEN speed <= 2.0 AND station_name IS NOT NULL AND station_name != '' THEN 1 ELSE 0 END AS is_stopped,
                        LAG(CASE WHEN speed <= 2.0 AND station_name IS NOT NULL AND station_name != '' THEN 1 ELSE 0 END, 1, 0)
                            OVER (PARTITION BY train_number, schedule_id ORDER BY canon_ts ASC, id ASC) AS prev_stopped,
                        LAG(station_name) OVER (PARTITION BY train_number, schedule_id ORDER BY canon_ts ASC, id ASC) AS prev_station,
                        LAG(canon_ts) OVER (PARTITION BY train_number, schedule_id ORDER BY canon_ts ASC, id ASC) AS prev_recorded_at
                    FROM base_rows
                ),
                islands AS (
                    SELECT
                        id,
                        train_number,
                        schedule_id,
                        station_name,
                        recorded_at,
                        delay_min,
                        SUM(
                            CASE
                                WHEN prev_stopped = 0
                                  OR prev_station IS NOT station_name
                                  OR (JULIANDAY(recorded_at) - JULIANDAY(prev_recorded_at)) * 86400.0 > 1800.0
                                THEN 1
                                ELSE 0
                            END
                        ) OVER (PARTITION BY train_number, schedule_id ORDER BY recorded_at ASC, id ASC) AS island_id
                    FROM annotated
                    WHERE is_stopped = 1
                ),
                island_delays AS (
                    SELECT
                        train_number,
                        schedule_id,
                        station_name,
                        recorded_at,
                        island_id,
                        FIRST_VALUE(delay_min) OVER (
                            PARTITION BY train_number, schedule_id, island_id ORDER BY recorded_at ASC, id ASC
                        ) AS arrival_delay_min,
                        FIRST_VALUE(delay_min) OVER (
                            PARTITION BY train_number, schedule_id, island_id ORDER BY recorded_at DESC, id DESC
                        ) AS departure_delay_min
                    FROM islands
                ),
                dwell_events AS (
                    SELECT
                        train_number,
                        schedule_id,
                        station_name,
                        CAST(ROUND((JULIANDAY(MAX(recorded_at)) - JULIANDAY(MIN(recorded_at))) * 86400.0) AS INTEGER) AS dwell_seconds,
                        MIN(arrival_delay_min) AS arr_delay,
                        MIN(departure_delay_min) AS dep_delay,
                        MAX(0, MIN(departure_delay_min) - MIN(arrival_delay_min)) AS delay_added
                    FROM island_delays
                    GROUP BY train_number, schedule_id, station_name, island_id
                    HAVING dwell_seconds >= 20
                )
                SELECT
                    station_name,
                    dwell_seconds,
                    dep_delay,
                    delay_added
                FROM dwell_events;
                """
                cur.execute(dwell_query, base_params)
                dwell_rows = cur.fetchall()

                # Aggregate strictly over the dwell_events population (no raw-telemetry OOM
                # and guaranteed mathematical consistency: min <= median <= p90 <= max).
                station_events: Dict[str, List[Tuple[float, float, float]]] = {}
                for row in dwell_rows:
                    stn_name = str(row[0])
                    dwell_sec = float(row[1])
                    dep_dly = float(row[2])
                    dly_added = float(row[3])
                    station_events.setdefault(stn_name, []).append(
                        (dwell_sec, dep_dly, dly_added)
                    )

                candidate_nodes: List[Dict[str, Any]] = []

                for stn_name, events in station_events.items():
                    tr_cnt = len(events)
                    if tr_cnt < min_trips:
                        continue

                    dwells = [e[0] for e in events]
                    dep_delays = sorted(e[1] for e in events)
                    deltas = [e[2] for e in events]

                    avg_dwell = sum(dwells) / tr_cnt
                    avg_dly_added = sum(deltas) / tr_cnt
                    max_dly = dep_delays[-1]
                    med_dly = float(statistics.median(dep_delays))
                    p90_dly = _compute_percentile(dep_delays, 0.90)

                    # Bottleneck scoring formula:
                    # w1 = 0.50 (delay delta), w2 = 0.30 (dwell), w3 = 0.20 (max delay)
                    # Baseline references: delta=10m, dwell=300s, max=45m
                    c_delta = min(1.0, max(0.0, avg_dly_added / 10.0))
                    c_dwell = min(1.0, max(0.0, avg_dwell / 300.0))
                    c_max = min(1.0, max(0.0, max_dly / 45.0))
                    raw_score = (0.50 * c_delta + 0.30 * c_dwell + 0.20 * c_max) * 100.0
                    bottleneck_score = round(min(100.0, max(0.0, raw_score)), 1)

                    if bottleneck_score >= 85.0:
                        sev = BottleneckSeverity.CRITICAL
                    elif bottleneck_score >= 60.0:
                        sev = BottleneckSeverity.HIGH
                    elif bottleneck_score >= 25.0:
                        sev = BottleneckSeverity.MED
                    else:
                        sev = BottleneckSeverity.LOW

                    candidate_nodes.append({
                        "name": stn_name,
                        "type": "STATION",
                        "trips": tr_cnt,
                        "avg_dwell": avg_dwell,
                        "med_delay": med_dly,
                        "p90_delay": p90_dly,
                        "max_delay": max_dly,
                        "delay_delta": avg_dly_added,
                        "score": bottleneck_score,
                        "severity": sev,
                    })

                # Sort by score descending, tie-broken by max_delay descending
                candidate_nodes.sort(key=lambda x: (x["score"], x["max_delay"]), reverse=True)

                nodes_list: List[BottleneckNode] = []
                for idx, c in enumerate(candidate_nodes[:limit], start=1):
                    nodes_list.append(
                        BottleneckNode(
                            rank=idx,
                            name=c["name"],
                            node_type=c["type"],
                            total_trips=c["trips"],
                            avg_dwell_seconds=c["avg_dwell"],
                            median_delay_minutes=c["med_delay"],
                            p90_delay_minutes=c["p90_delay"],
                            max_delay_minutes=c["max_delay"],
                            delay_delta_minutes=c["delay_delta"],
                            bottleneck_score=c["score"],
                            severity=c["severity"],
                        )
                    )

                return BottleneckReport(
                    corridor=corridor,
                    time_window_start=start_ts,
                    time_window_end=end_ts,
                    total_trips_analyzed=total_trips,
                    total_observations_analyzed=total_obs,
                    nodes=tuple(nodes_list),
                )
            finally:
                cur.close()

    def _extract_segment_transition_samples(
        self,
        cur: Any,
        where_sql: str,
        base_params: Sequence[Any],
    ) -> Dict[Tuple[str, str, str], List[Dict[str, float]]]:
        """Extract contiguous next_station run-island transit samples from telemetry cursor."""
        canon_expr = _canon_ts_sql("th.recorded_at")
        segment_query = f"""
        WITH base_rows AS (
            SELECT
                th.id,
                th.train_number,
                COALESCE(th.schedule_id, '') AS sched_id,
                COALESCE(NULLIF(st.corridor, ''), NULLIF(th.corridor, ''), 'UNKNOWN') AS corr,
                TRIM(th.next_station) AS current_next,
                ({canon_expr}) AS canon_ts,
                th.speed,
                COALESCE(th.delay_min, 0) AS delay
            FROM telemetry_history th
            LEFT JOIN scheduled_trips st ON th.schedule_id = st.schedule_id
            LEFT JOIN trains t ON th.train_number = t.train_number
            WHERE {where_sql}
              AND th.next_station IS NOT NULL
              AND TRIM(th.next_station) != ''
        ),
        lagged_rows AS (
            SELECT
                id,
                train_number,
                sched_id,
                corr,
                current_next,
                canon_ts,
                speed,
                delay,
                LAG(current_next) OVER (
                    PARTITION BY train_number, sched_id
                    ORDER BY canon_ts ASC, id ASC
                ) AS prev_next,
                LAG(canon_ts) OVER (
                    PARTITION BY train_number, sched_id
                    ORDER BY canon_ts ASC, id ASC
                ) AS prev_ts
            FROM base_rows
        ),
        sessionized AS (
            SELECT
                id,
                train_number,
                sched_id,
                corr,
                current_next,
                canon_ts,
                speed,
                delay,
                SUM(
                    CASE
                        WHEN prev_ts IS NULL THEN 1
                        WHEN sched_id = ''
                          AND (JULIANDAY(canon_ts) - JULIANDAY(prev_ts)) * 86400.0 > ?
                            THEN 1
                        WHEN sched_id != ''
                          AND (JULIANDAY(canon_ts) - JULIANDAY(prev_ts)) * 86400.0 > ?
                            THEN 1
                        ELSE 0
                    END
                ) OVER (
                    PARTITION BY train_number, sched_id
                    ORDER BY canon_ts ASC, id ASC
                ) AS trip_session_id,
                SUM(
                    CASE
                        WHEN prev_ts IS NULL
                          OR prev_next IS NOT current_next
                          OR (sched_id = '' AND (JULIANDAY(canon_ts) - JULIANDAY(prev_ts)) * 86400.0 > ?)
                          OR (sched_id != '' AND (JULIANDAY(canon_ts) - JULIANDAY(prev_ts)) * 86400.0 > ?)
                        THEN 1
                        ELSE 0
                    END
                ) OVER (
                    PARTITION BY train_number, sched_id
                    ORDER BY canon_ts ASC, id ASC
                ) AS run_id
            FROM lagged_rows
        ),
        run_annotated AS (
            SELECT
                train_number,
                sched_id,
                trip_session_id,
                run_id,
                corr,
                current_next AS station_name,
                canon_ts,
                speed,
                FIRST_VALUE(delay) OVER (
                    PARTITION BY train_number, sched_id, trip_session_id, run_id
                    ORDER BY canon_ts DESC, id DESC
                ) AS end_delay
            FROM sessionized
        ),
        station_runs AS (
            SELECT
                train_number,
                sched_id,
                trip_session_id,
                run_id,
                MAX(corr) AS corr,
                station_name,
                MIN(canon_ts) AS run_start,
                MAX(canon_ts) AS run_end,
                COALESCE(AVG(CASE WHEN speed > ? THEN speed END), AVG(speed)) AS cruise_speed,
                MIN(end_delay) AS run_end_delay
            FROM run_annotated
            GROUP BY train_number, sched_id, trip_session_id, run_id, station_name
        ),
        transitions AS (
            SELECT
                LAG(station_name) OVER (
                    PARTITION BY train_number, sched_id, trip_session_id
                    ORDER BY run_id ASC
                ) AS from_stn,
                station_name AS to_stn,
                corr,
                LAG(run_end) OVER (
                    PARTITION BY train_number, sched_id, trip_session_id
                    ORDER BY run_id ASC
                ) AS transit_start,
                run_end AS transit_end,
                cruise_speed AS segment_speed,
                LAG(run_end_delay) OVER (
                    PARTITION BY train_number, sched_id, trip_session_id
                    ORDER BY run_id ASC
                ) AS start_delay,
                run_end_delay AS end_delay
            FROM station_runs
        )
        SELECT
            from_stn,
            to_stn,
            corr,
            transit_start,
            transit_end,
            segment_speed,
            start_delay,
            end_delay
        FROM transitions
        WHERE from_stn IS NOT NULL
          AND from_stn != to_stn
        ORDER BY from_stn ASC, to_stn ASC;
        """
        query_params: List[Any] = [
            *base_params,
            NULL_SCHEDULE_TRIP_GAP_SEC,
            MAX_SEGMENT_TRANSIT_SEC,
            NULL_SCHEDULE_TRIP_GAP_SEC,
            MAX_SEGMENT_TRANSIT_SEC,
            SEGMENT_CRUISE_MIN_SPEED_KMH,
        ]
        cur.execute(segment_query, query_params)
        raw_rows = cur.fetchall()

        samples: Dict[Tuple[str, str, str], List[Dict[str, float]]] = {}
        for row in raw_rows:
            f_stn = str(row[0]).strip()
            t_stn = str(row[1]).strip()
            c_name = str(row[2])
            t1 = parse_iso_utc_datetime(row[3])
            t2 = parse_iso_utc_datetime(row[4])
            if t1 is None or t2 is None:
                continue

            duration_sec = (t2 - t1).total_seconds()
            if (
                not math.isfinite(duration_sec)
                or duration_sec < MIN_SEGMENT_TRANSIT_SEC
                or duration_sec > MAX_SEGMENT_TRANSIT_SEC
            ):
                continue

            s_spd = float(row[5]) if row[5] is not None else 0.0
            d_start = float(row[6]) if row[6] is not None else 0.0
            d_end = float(row[7]) if row[7] is not None else 0.0

            key = (f_stn, t_stn, c_name)
            if key not in samples:
                samples[key] = []
            samples[key].append({
                "duration": duration_sec,
                "speed": s_spd,
                "delay_delta": d_end - d_start,
            })
        return samples

    def get_segment_transit_times(
        self,
        corridor: Optional[str] = None,
        from_station: Optional[str] = None,
        to_station: Optional[str] = None,
        train_type: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        min_trips: int = 3,
        limit: int = 50,
    ) -> SegmentTransitReport:
        """
        Aggregate and profile empirical station-to-station track segment transit durations.

        Identifies directed transitions between contiguous reporting-station run islands along
        train journeys, computing statistical runtimes (min, median p50, 90th percentile p90,
        max), cruise average speeds, and signed delay accumulation deltas.

        Args:
            corridor: Optional corridor filter (e.g. 'PATHE', 'Proastiakos').
            from_station: Optional origin station name filter (substring/diacritic-insensitive).
            to_station: Optional destination station name filter.
            train_type: Optional train service type filter ('intercity', 'suburban', etc.).
            start_date: Optional start date/timestamp ISO string filter.
            end_date: Optional end date/timestamp ISO string filter.
            min_trips: Minimum evaluated trips per segment to exclude statistical outliers.
            limit: Maximum segment entries to return.

        Returns:
            SegmentTransitReport containing metadata and statistical SegmentTransitStats entries.
        """
        start_ts = normalize_start_bound(start_date)
        end_ts = normalize_end_bound(end_date)
        where_sql, base_params = self._build_analytics_filters(
            corridor=corridor,
            start_ts=start_ts,
            end_ts=end_ts,
            train_type=train_type,
        )

        with self.db.connection() as conn:
            cur = conn.cursor()
            try:
                # 1. Total trips and observations analyzed
                count_query = f"""
                SELECT
                    COUNT(DISTINCT th.train_number || '_' || COALESCE(NULLIF(th.schedule_id, ''), SUBSTR(th.recorded_at, 1, 10))) AS total_trips,
                    COUNT(th.id) AS total_obs
                FROM telemetry_history th
                LEFT JOIN scheduled_trips st ON th.schedule_id = st.schedule_id
                LEFT JOIN trains t ON th.train_number = t.train_number
                WHERE {where_sql};
                """
                cur.execute(count_query, base_params)
                cnt_row = cur.fetchone()
                total_trips = cnt_row[0] if cnt_row else 0
                total_obs = cnt_row[1] if cnt_row else 0

                if total_obs == 0:
                    return SegmentTransitReport(
                        corridor=corridor,
                        time_window_start=start_ts,
                        time_window_end=end_ts,
                        total_trips_analyzed=0,
                        total_segments_analyzed=0,
                        segments=(),
                    )

                # 2. Extract consecutive station run-island transitions per trip
                segment_samples = self._extract_segment_transition_samples(
                    cur, where_sql, base_params
                )

                # 3. Filter by from_station, to_station, and min_trips
                candidate_segments: List[SegmentTransitStats] = []
                for (f_stn, t_stn, c_name), samples in segment_samples.items():
                    if from_station and from_station.lower() not in f_stn.lower():
                        continue
                    if to_station and to_station.lower() not in t_stn.lower():
                        continue
                    if len(samples) < min_trips:
                        continue

                    durations = sorted(s["duration"] for s in samples)
                    speeds = [s["speed"] for s in samples if s["speed"] > 0.0]
                    delay_deltas = [s["delay_delta"] for s in samples]

                    n_dur = len(durations)
                    min_dur = durations[0]
                    p50_dur = float(statistics.median(durations))
                    p90_dur = _compute_percentile(durations, 0.90)
                    max_dur = durations[-1]

                    avg_speed = sum(speeds) / len(speeds) if speeds else 80.0
                    avg_dd = sum(delay_deltas) / len(delay_deltas) if delay_deltas else 0.0

                    candidate_segments.append(
                        SegmentTransitStats(
                            from_station=f_stn,
                            to_station=t_stn,
                            corridor=c_name,
                            sample_count=n_dur,
                            min_duration_seconds=min_dur,
                            p50_duration_seconds=p50_dur,
                            p90_duration_seconds=p90_dur,
                            max_duration_seconds=max_dur,
                            avg_speed_kmh=avg_speed,
                            avg_delay_delta_minutes=avg_dd,
                        )
                    )

                candidate_segments.sort(
                    key=lambda s: (s.sample_count, s.p50_duration_seconds),
                    reverse=True,
                )

                final_segments = tuple(candidate_segments[:limit])
                return SegmentTransitReport(
                    corridor=corridor,
                    time_window_start=start_ts,
                    time_window_end=end_ts,
                    total_trips_analyzed=total_trips,
                    total_segments_analyzed=len(final_segments),
                    segments=final_segments,
                )
            finally:
                cur.close()

    def get_segment_stats_map(
        self,
        corridor: Optional[str] = None,
        ttl_seconds: float = 300.0,
    ) -> Dict[Tuple[str, str], SegmentTransitStats]:
        """
        Return a cached lookup dictionary mapping (from_station_norm, to_station_norm) to SegmentTransitStats.

        Used for low-latency (< 1ms) real-time ETA predictions inside TUI rendering cycles.

        Args:
            corridor: Optional corridor name filter.
            ttl_seconds: In-memory cache time-to-live in seconds (default: 300.0s).

        Returns:
            Dictionary of (from_station_key, to_station_key) -> SegmentTransitStats.
        """
        import time

        cache_key = corridor or "ALL"
        now = time.time()
        if cache_key in self._segment_stats_cache:
            cached_time, cached_map = self._segment_stats_cache[cache_key]
            if now - cached_time < ttl_seconds:
                return cached_map

        report = self.get_segment_transit_times(corridor=corridor, min_trips=1, limit=500)
        res_map: Dict[Tuple[str, str], SegmentTransitStats] = {}
        for s in report.segments:
            k = (s.from_station.strip().lower(), s.to_station.strip().lower())
            res_map[k] = s

        self._segment_stats_cache[cache_key] = (now, res_map)
        return res_map


