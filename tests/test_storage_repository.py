"""
Unit and integration tests for HistoricalRepository and query engine.
"""

import csv
import io
import os
import shutil
import tempfile
import threading
import time
import unittest

from storage.db import Database
from storage.models import (
    CorridorPunctualitySummary,
    DatabaseStats,
    RecordingSessionDB,
    ReplayBounds,
    ReplayObservation,
    SpeedProfilePoint,
    StationDwellRecord,
    TelemetryHistoryRow,
    TripSummary,
)
from storage.recorder import RecorderConfig, TelemetryRecorder
from storage.repository import (
    HistoricalRepository,
    export_in_memory_csv,
    export_in_memory_geojson,
    parse_iso_to_epoch,
    sanitize_train_identifier,
    validate_export_path,
)
from train_tracker import TrainPosition
from tui.state import HistoricalBreadcrumb, TrainRecord


class TestHistoricalRepository(unittest.TestCase):
    """Test suite for HistoricalRepository query methods and exporters."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.temp_dir, "test_repo.db")
        self.db = Database(self.db_path)
        self.repo = HistoricalRepository(self.db)
        self._populate_seed_data()

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _populate_seed_data(self):
        """Seed database with realistic multi-train, multi-corridor telemetry data."""
        with self.db.transaction() as cur:
            # 1. Register trains
            cur.execute(
                """
                INSERT INTO trains (train_number, default_name, first_observed_at, last_observed_at)
                VALUES ('1597', 'Intercity 50', '2026-11-18T08:00:00Z', '2026-11-18T12:00:00Z'),
                       ('2232', 'Regional 2232', '2026-11-18T09:00:00Z', '2026-11-18T11:00:00Z');
                """
            )

            # 2. Register scheduled trip
            cur.execute(
                """
                INSERT INTO scheduled_trips (schedule_id, train_number, origin, destination, corridor, service_date)
                VALUES ('SCH-1597', '1597', 'ATH', 'SKG', 'ATH-SKG', '2026-11-18');
                """
            )

            # 3. Insert telemetry for train 1597 (moving, varying speed and delays)
            # Time window: 10:00 to 10:04 (4 points)
            telemetry_1597 = [
                ('1597', 'SCH-1597', '2026-11-18T10:00:00Z', 38.001, 23.701, 0.0, 180.0, 180.0, 50.0, 0, 'Normal', 0.0, 0, 500000, 'ATHENS', 'ATH-SKG'),
                ('1597', 'SCH-1597', '2026-11-18T10:01:00Z', 38.020, 23.715, 60.0, 180.0, 180.0, 55.0, 2, 'Normal', 0.1, 5000, 495000, 'SKA', 'ATH-SKG'),
                ('1597', 'SCH-1597', '2026-11-18T10:02:00Z', 38.050, 23.730, 120.0, 185.0, 185.0, 70.0, 4, 'Normal', 0.2, 15000, 485000, 'OINOI', 'ATH-SKG'),
                ('1597', 'SCH-1597', '2026-11-18T10:03:00Z', 38.100, 23.750, 140.0, 185.0, 185.0, 90.0, 6, 'Normal', 0.3, 25000, 475000, 'THIVA', 'ATH-SKG'),
            ]
            cur.executemany(
                """
                INSERT INTO telemetry_history (
                    train_number, schedule_id, recorded_at, lat, lng, speed, course,
                    track_heading, altitude, delay_min, status, progress, chainage_m,
                    dist_to_dest_m, next_station, corridor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                telemetry_1597,
            )

            # 4. Insert telemetry for train 2232 (dwelling at a station)
            # Station dwell at 'CHALKIS' from 10:10:00 to 10:11:30 (90 seconds dwell, speed <= 1.0)
            telemetry_2232 = [
                ('2232', None, '2026-11-18T10:09:00Z', 38.460, 23.590, 45.0, 90.0, 90.0, 20.0, 1, 'Normal', 0.8, 8000, 2000, 'CHALKIS', 'ATH-HAL'),
                ('2232', None, '2026-11-18T10:10:00Z', 38.463, 23.595, 0.5, 90.0, 90.0, 20.0, 1, 'Stationary', 0.9, 9000, 1000, 'CHALKIS', 'ATH-HAL'),
                ('2232', None, '2026-11-18T10:11:30Z', 38.463, 23.595, 0.0, 90.0, 90.0, 20.0, 3, 'Stationary', 0.9, 9000, 1000, 'CHALKIS', 'ATH-HAL'),
                ('2232', None, '2026-11-18T10:12:00Z', 38.468, 23.600, 35.0, 95.0, 95.0, 22.0, 4, 'Normal', 1.0, 10000, 0, 'TERMINAL', 'ATH-HAL'),
            ]
            cur.executemany(
                """
                INSERT INTO telemetry_history (
                    train_number, schedule_id, recorded_at, lat, lng, speed, course,
                    track_heading, altitude, delay_min, status, progress, chainage_m,
                    dist_to_dest_m, next_station, corridor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                telemetry_2232,
            )

            # 5. Insert recording session
            cur.execute(
                """
                INSERT INTO recording_sessions (started_at, ended_at, mode, total_records_written, client_version)
                VALUES ('2026-11-18T08:00:00Z', '2026-11-18T12:00:00Z', 'live', 8, '1.0.0');
                """
            )

    def test_get_train_history_basic(self):
        """Verify fetching chronologically ordered history for a specific train."""
        history = self.repo.get_train_history("1597")
        self.assertEqual(len(history), 4)
        self.assertEqual(history[0].train_number, "1597")
        self.assertEqual(history[0].recorded_at, "2026-11-18T10:00:00.000000Z")
        self.assertEqual(history[-1].recorded_at, "2026-11-18T10:03:00.000000Z")
        self.assertEqual(history[1].speed, 60.0)
        self.assertEqual(history[1].corridor, "ATH-SKG")

    def test_get_train_history_time_window(self):
        """Verify time window filtering on telemetry history."""
        # Query interval covering only the 2 middle points
        history = self.repo.get_train_history(
            "1597",
            start_time="2026-11-18T10:01:00Z",
            end_time="2026-11-18T10:02:00Z",
        )
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0].recorded_at, "2026-11-18T10:01:00.000000Z")
        self.assertEqual(history[1].recorded_at, "2026-11-18T10:02:00.000000Z")

    def test_get_train_history_limit_and_order(self):
        """Verify limit and ordering parameters."""
        history_desc = self.repo.get_train_history("1597", limit=2, order="DESC")
        self.assertEqual(len(history_desc), 2)
        self.assertEqual(history_desc[0].recorded_at, "2026-11-18T10:03:00.000000Z")
        self.assertEqual(history_desc[1].recorded_at, "2026-11-18T10:02:00.000000Z")

        with self.assertRaises(ValueError):
            self.repo.get_train_history("1597", order="INVALID")

        with self.assertRaises(ValueError):
            self.repo.get_train_history("1597", limit=-1)

    def test_iter_train_history_streaming(self):
        """Verify generator-based streaming of telemetry history."""
        rows = list(self.repo.iter_train_history("1597", chunk_size=2))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0].train_number, "1597")
        self.assertEqual(rows[3].train_number, "1597")

        with self.assertRaises(ValueError):
            list(self.repo.iter_train_history("1597", chunk_size=0))

    def test_get_active_trips_aggregation(self):
        """Verify aggregation of recorded trips grouped by train and service date."""
        trips = self.repo.get_active_trips(service_date="2026-11-18")
        self.assertEqual(len(trips), 2)

        trip_1597 = next(t for t in trips if t.train_number == "1597")
        self.assertEqual(trip_1597.total_points, 4)
        self.assertEqual(trip_1597.corridor, "ATH-SKG")
        self.assertEqual(trip_1597.origin, "ATH")
        self.assertEqual(trip_1597.destination, "SKG")
        self.assertEqual(trip_1597.max_delay_min, 6)
        self.assertEqual(trip_1597.max_speed_kmh, 140.0)
        self.assertAlmostEqual(trip_1597.avg_speed_kmh, 80.0, places=1)

        # Filter by corridor
        trips_hal = self.repo.get_active_trips(corridor="ATH-HAL")
        self.assertEqual(len(trips_hal), 1)
        self.assertEqual(trips_hal[0].train_number, "2232")

    def test_get_corridor_punctuality_metrics(self):
        """Verify punctuality and delay compliance metrics by corridor."""
        punctuality = self.repo.get_corridor_punctuality(on_time_threshold_min=5)
        self.assertEqual(len(punctuality), 2)

        # Corridor ATH-HAL: 4 observations with delays (1, 1, 3, 4) -> all <= 5 min -> 100%
        hal = next(p for p in punctuality if p.corridor == "ATH-HAL")
        self.assertEqual(hal.total_observations, 4)
        self.assertEqual(hal.on_time_count, 4)
        self.assertEqual(hal.delayed_count, 0)
        self.assertEqual(hal.punctuality_rate_pct, 100.0)

        # Corridor ATH-SKG: 4 observations with delays (0, 2, 4, 6) -> 3 <= 5, 1 > 5 -> 75%
        skg = next(p for p in punctuality if p.corridor == "ATH-SKG")
        self.assertEqual(skg.total_observations, 4)
        self.assertEqual(skg.on_time_count, 3)
        self.assertEqual(skg.delayed_count, 1)
        self.assertEqual(skg.punctuality_rate_pct, 75.0)

    def test_get_speed_profile(self):
        """Verify speed vs. chainage and elevation profile generation."""
        profile = self.repo.get_speed_profile("1597")
        self.assertEqual(len(profile), 4)
        self.assertEqual(profile[0].chainage_m, 0)
        self.assertEqual(profile[0].speed_kmh, 0.0)
        self.assertEqual(profile[0].altitude, 50.0)
        self.assertEqual(profile[3].chainage_m, 25000)
        self.assertEqual(profile[3].speed_kmh, 140.0)

    def test_station_dwell_times_calculation(self):
        """Verify detection of station dwell events based on stationary speed windows."""
        # Train 2232 stopped at CHALKIS from 10:10:00 to 10:11:30 (90 seconds dwell)
        dwells = self.repo.get_station_dwell_times(
            "2232",
            speed_threshold_kmh=2.0,
            min_dwell_sec=20,
        )
        self.assertEqual(len(dwells), 1)
        dwell = dwells[0]
        self.assertEqual(dwell.train_number, "2232")
        self.assertEqual(dwell.station_name, "CHALKIS")
        self.assertEqual(dwell.dwell_seconds, 90)
        self.assertEqual(dwell.arrival_delay_min, 1)
        self.assertEqual(dwell.departure_delay_min, 3)

    def test_station_dwell_times_multiple_visits_same_station(self):
        """Verify multiple visits to the same station across trips/days do not collapse."""
        with self.db.transaction() as cur:
            cur.executemany(
                """
                INSERT INTO telemetry_history (
                    train_number, schedule_id, recorded_at, lat, lng, speed, course,
                    track_heading, altitude, delay_min, status, progress, chainage_m,
                    dist_to_dest_m, next_station, corridor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    ('2232', None, '2026-11-19T10:09:00Z', 38.460, 23.590, 50.0, 90.0, 90.0, 20.0, 4, 'Normal', 0.8, 8000, 2000, 'CHALKIS', 'ATH-HAL'),
                    ('2232', None, '2026-11-19T10:10:00Z', 38.463, 23.595, 0.0, 90.0, 90.0, 20.0, 5, 'Stationary', 0.9, 9000, 1000, 'CHALKIS', 'ATH-HAL'),
                    ('2232', None, '2026-11-19T10:12:00Z', 38.463, 23.595, 0.2, 90.0, 90.0, 20.0, 6, 'Stationary', 0.9, 9000, 1000, 'CHALKIS', 'ATH-HAL'),
                    ('2232', None, '2026-11-19T10:13:00Z', 38.468, 23.600, 40.0, 95.0, 95.0, 22.0, 6, 'Normal', 1.0, 10000, 0, 'TERMINAL', 'ATH-HAL'),
                ],
            )

        dwells = self.repo.get_station_dwell_times(
            "2232",
            speed_threshold_kmh=2.0,
            min_dwell_sec=20,
        )
        self.assertEqual(len(dwells), 2)
        self.assertEqual(dwells[0].station_name, "CHALKIS")
        self.assertEqual(dwells[0].arrival_time, "2026-11-18T10:10:00.000000Z")
        self.assertEqual(dwells[0].departure_time, "2026-11-18T10:11:30.000000Z")
        self.assertEqual(dwells[0].dwell_seconds, 90)
        self.assertEqual(dwells[0].arrival_delay_min, 1)
        self.assertEqual(dwells[0].departure_delay_min, 3)

        self.assertEqual(dwells[1].station_name, "CHALKIS")
        self.assertEqual(dwells[1].arrival_time, "2026-11-19T10:10:00.000000Z")
        self.assertEqual(dwells[1].departure_time, "2026-11-19T10:12:00.000000Z")
        self.assertEqual(dwells[1].dwell_seconds, 120)
        self.assertEqual(dwells[1].arrival_delay_min, 5)
        self.assertEqual(dwells[1].departure_delay_min, 6)

    def test_station_dwell_times_temporal_gap_separation(self):
        """Verify stationary records separated by >30 minutes without moving frames split into distinct dwells."""
        with self.db.transaction() as cur:
            cur.executemany(
                """
                INSERT INTO telemetry_history (
                    train_number, schedule_id, recorded_at, lat, lng, speed, course,
                    track_heading, altitude, delay_min, status, progress, chainage_m,
                    dist_to_dest_m, next_station, corridor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    ('2232', None, '2026-11-18T14:00:00Z', 38.463, 23.595, 0.0, 90.0, 90.0, 20.0, 2, 'Stationary', 0.9, 9000, 1000, 'CHALKIS', 'ATH-HAL'),
                    ('2232', None, '2026-11-18T14:01:00Z', 38.463, 23.595, 0.0, 90.0, 90.0, 20.0, 2, 'Stationary', 0.9, 9000, 1000, 'CHALKIS', 'ATH-HAL'),
                ],
            )

        dwells = self.repo.get_station_dwell_times(
            "2232",
            speed_threshold_kmh=2.0,
            min_dwell_sec=20,
        )
        self.assertEqual(len(dwells), 2)
        self.assertEqual(dwells[0].dwell_seconds, 90)
        self.assertEqual(dwells[1].dwell_seconds, 60)

    def test_export_trip_geojson_linestring(self):
        """Verify RFC 7946 GeoJSON LineString trajectory export."""
        geojson = self.repo.export_trip_geojson("1597", feature_type="LineString")
        self.assertEqual(geojson["type"], "FeatureCollection")
        self.assertEqual(len(geojson["features"]), 1)

        feature = geojson["features"][0]
        self.assertEqual(feature["type"], "Feature")
        self.assertEqual(feature["id"], "1597")
        self.assertEqual(feature["geometry"]["type"], "LineString")

        coords = feature["geometry"]["coordinates"]
        self.assertEqual(len(coords), 4)
        # Verify [lng, lat, alt]
        self.assertEqual(coords[0], [23.701, 38.001, 50.0])
        self.assertEqual(coords[3], [23.750, 38.100, 90.0])

        props = feature["properties"]
        self.assertEqual(props["train_number"], "1597")
        self.assertEqual(props["total_points"], 4)
        self.assertEqual(props["max_speed_kmh"], 140.0)
        self.assertEqual(len(props["timestamps"]), 4)

    def test_export_trip_geojson_points(self):
        """Verify RFC 7946 GeoJSON Point collection export."""
        geojson = self.repo.export_trip_geojson("1597", feature_type="Point")
        self.assertEqual(geojson["type"], "FeatureCollection")
        self.assertEqual(len(geojson["features"]), 4)

        feature = geojson["features"][0]
        self.assertEqual(feature["geometry"]["type"], "Point")
        self.assertEqual(feature["geometry"]["coordinates"], [23.701, 38.001, 50.0])
        self.assertEqual(feature["properties"]["train_number"], "1597")
        self.assertEqual(feature["properties"]["speed_kmh"], 0.0)

    def test_export_trip_geojson_empty_and_invalid(self):
        """Verify GeoJSON export handles empty results and rejects invalid feature types."""
        empty = self.repo.export_trip_geojson("NON_EXISTENT")
        self.assertEqual(empty, {"type": "FeatureCollection", "features": []})

        with self.assertRaises(ValueError):
            self.repo.export_trip_geojson("1597", feature_type="Polygon")

    def test_export_csv_telemetry(self):
        """Verify telemetry CSV export to StringIO."""
        buf = io.StringIO()
        count = self.repo.export_csv(
            query_type="telemetry",
            target=buf,
            params={"train_number": "1597"},
        )
        self.assertEqual(count, 4)

        buf.seek(0)
        reader = csv.reader(buf)
        header = next(reader)
        self.assertIn("train_number", header)
        self.assertIn("recorded_at", header)
        self.assertIn("lat", header)
        self.assertIn("lng", header)

        rows = list(reader)
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0][1], "1597")

    def test_export_csv_trips(self):
        """Verify trips CSV export."""
        buf = io.StringIO()
        count = self.repo.export_csv(
            query_type="trips",
            target=buf,
            params={"service_date": "2026-11-18"},
        )
        self.assertEqual(count, 2)

        buf.seek(0)
        reader = csv.reader(buf)
        header = next(reader)
        self.assertIn("service_date", header)
        self.assertIn("max_speed_kmh", header)

    def test_export_csv_punctuality_and_dwell(self):
        """Verify punctuality and dwell CSV export."""
        buf_p = io.StringIO()
        count_p = self.repo.export_csv(query_type="punctuality", target=buf_p)
        self.assertEqual(count_p, 2)

        buf_d = io.StringIO()
        count_d = self.repo.export_csv(
            query_type="dwell",
            target=buf_d,
            params={"train_number": "2232"},
        )
        self.assertEqual(count_d, 1)

    def test_export_csv_to_file(self):
        """Verify exporting CSV directly to a filesystem path."""
        target_path = os.path.join(self.temp_dir, "export_test.csv")
        count = self.repo.export_csv(
            query_type="telemetry",
            target=target_path,
            params={"train_number": "1597"},
        )
        self.assertEqual(count, 4)
        self.assertTrue(os.path.exists(target_path))
        with open(target_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        self.assertEqual(len(lines), 5)  # 1 header + 4 rows

    def test_export_csv_invalid_args(self):
        """Verify error handling on invalid CSV export parameters."""
        buf = io.StringIO()
        with self.assertRaises(ValueError):
            self.repo.export_csv(query_type="unsupported", target=buf)

        with self.assertRaises(ValueError):
            # Telemetry requires 'train_number'
            self.repo.export_csv(query_type="telemetry", target=buf, params={})

    def test_get_recording_sessions(self):
        """Verify retrieval of recording session audit logs."""
        sessions = self.repo.get_recording_sessions()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].mode, "live")
        self.assertEqual(sessions[0].total_records_written, 8)

    def test_get_database_stats(self):
        """Verify database health and sizing statistics."""
        stats = self.repo.get_database_stats()
        self.assertEqual(stats.total_telemetry_rows, 8)
        self.assertEqual(stats.total_trains, 2)
        self.assertEqual(stats.total_trips, 1)
        self.assertEqual(stats.total_sessions, 1)
        self.assertTrue(stats.wal_mode_enabled)
        self.assertGreater(stats.file_size_bytes, 0)
        self.assertIsNotNone(stats.earliest_record)
        self.assertIsNotNone(stats.latest_record)

    def test_concurrent_query_during_writes(self):
        """Verify concurrent queries succeed with zero locking errors while writes are ongoing."""
        # Ensure CONCURRENT_TRAIN exists in trains table for foreign key integrity
        with self.db.transaction() as cur:
            cur.execute(
                """
                INSERT OR IGNORE INTO trains (train_number, default_name, first_observed_at, last_observed_at)
                VALUES ('CONCURRENT_TRAIN', 'Concurrent Test', '2026-11-18T12:00:00Z', '2026-11-18T12:00:00Z');
                """
            )

        stop_event = threading.Event()
        write_errors = []
        read_errors = []

        def writer_worker():
            idx = 0
            while not stop_event.is_set():
                idx += 1
                try:
                    with self.db.transaction() as cur:
                        cur.execute(
                            """
                            INSERT INTO telemetry_history (
                                train_number, recorded_at, lat, lng, speed, course
                            ) VALUES (?, ?, ?, ?, ?, ?);
                            """,
                            (
                                "CONCURRENT_TRAIN",
                                f"2026-11-18T12:00:{idx % 60:02d}Z",
                                38.0 + (idx * 0.001),
                                23.7 + (idx * 0.001),
                                50.0,
                                90.0,
                            ),
                        )
                    time.sleep(0.01)
                except Exception as e:
                    write_errors.append(e)

        def reader_worker():
            for _ in range(20):
                try:
                    self.repo.get_train_history("1597")
                    self.repo.get_corridor_punctuality()
                    self.repo.get_database_stats()
                    time.sleep(0.01)
                except Exception as e:
                    read_errors.append(e)

        writer_thread = threading.Thread(target=writer_worker, daemon=True)
        reader_thread = threading.Thread(target=reader_worker, daemon=True)

        writer_thread.start()
        reader_thread.start()

        reader_thread.join(timeout=5.0)
        stop_event.set()
        writer_thread.join(timeout=5.0)

        self.assertEqual(len(write_errors), 0, f"Write errors occurred: {write_errors}")
        self.assertEqual(len(read_errors), 0, f"Read errors occurred: {read_errors}")

    def test_archive_before_moves_expired_rows_and_metadata_to_archive_db(self):
        """archive_before must copy aged telemetry and parent metadata to archive DB before deleting from hot DB."""
        archive_db_path = os.path.join(self.temp_dir, "test_repo_archive.db")

        with self.db.transaction() as cur:
            cur.execute(
                """
                INSERT INTO scheduled_trips (schedule_id, train_number, origin, destination, corridor, service_date)
                VALUES ('SCH-OLD', '1597', 'ATH', 'SKG', 'ATH-SKG', '2026-10-01');
                """
            )
            cur.execute(
                """
                INSERT INTO schedule_stops (schedule_id, stop_sequence, station_id, station_name, delay_sec)
                VALUES ('SCH-OLD', 1, 'ST-ATH', 'ATHENS', 0);
                """
            )
            cur.executemany(
                """
                INSERT INTO telemetry_history (
                    train_number, schedule_id, recorded_at, lat, lng, speed, course,
                    track_heading, altitude, delay_min, status, progress, chainage_m,
                    dist_to_dest_m, next_station, corridor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    ('1597', 'SCH-OLD', '2026-10-01T08:00:00Z', 38.001, 23.701, 50.0, 180.0, 180.0, 50.0, 0, 'Normal', 0.1, 1000, 499000, 'SKA', 'ATH-SKG'),
                    ('1597', 'SCH-OLD', '2026-10-01T08:05:00Z', 38.020, 23.715, 90.0, 180.0, 180.0, 55.0, 1, 'Normal', 0.2, 5000, 495000, 'OINOI', 'ATH-SKG'),
                ],
            )

        archived_count = self.repo.archive_before(
            "2026-11-01T00:00:00Z",
            archive_path=archive_db_path,
        )
        self.assertEqual(archived_count, 2)
        self.assertTrue(os.path.exists(archive_db_path))

        # Verify hot database evicted the 2 aged rows and old unreferenced trip, keeping the 8 active rows
        hot_stats = self.repo.get_database_stats()
        self.assertEqual(hot_stats.total_telemetry_rows, 8)
        self.assertEqual(hot_stats.total_trips, 1)
        hot_1597 = self.repo.get_train_history("1597")
        self.assertEqual(len(hot_1597), 4)
        self.assertTrue(all(r.recorded_at >= "2026-11-18" for r in hot_1597))

        # Verify archive database contains the 2 archived rows + parent train, trip, and stop
        archive_db = Database(archive_db_path)
        try:
            archive_repo = HistoricalRepository(archive_db)
            arch_rows = archive_repo.get_train_history("1597")
            self.assertEqual(len(arch_rows), 2)
            self.assertEqual(arch_rows[0].recorded_at, "2026-10-01T08:00:00.000000Z")
            self.assertEqual(arch_rows[1].recorded_at, "2026-10-01T08:05:00.000000Z")

            arch_trips = archive_repo.get_active_trips(service_date="2026-10-01")
            self.assertEqual(len(arch_trips), 1)
            self.assertEqual(arch_trips[0].schedule_id, "SCH-OLD")
            self.assertEqual(arch_trips[0].origin, "ATH")

            with archive_db.connection() as arch_conn:
                cur = arch_conn.cursor()
                cur.execute("SELECT COUNT(*) FROM schedule_stops WHERE schedule_id = 'SCH-OLD'")
                self.assertEqual(cur.fetchone()[0], 1)
        finally:
            archive_db.close()

    def test_archive_before_is_idempotent_and_accumulates_windows(self):
        """archive_before must accumulate sequential cutoff windows into the same archive DB without loss."""
        with self.db.transaction() as cur:
            cur.executemany(
                """
                INSERT INTO telemetry_history (
                    train_number, schedule_id, recorded_at, lat, lng, speed, course,
                    track_heading, altitude, delay_min, status, progress, chainage_m,
                    dist_to_dest_m, next_station, corridor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                [
                    ('1597', None, '2026-10-01T08:00:00Z', 38.001, 23.701, 50.0, 180.0, 180.0, 50.0, 0, 'Normal', 0.1, 1000, 499000, 'SKA', 'ATH-SKG'),
                    ('1597', None, '2026-10-20T08:00:00Z', 38.020, 23.715, 90.0, 180.0, 180.0, 55.0, 1, 'Normal', 0.2, 5000, 495000, 'OINOI', 'ATH-SKG'),
                ],
            )

        # First window (< 2026-10-15) using default archive path (<stem>_archive.db)
        count1 = self.repo.archive_before("2026-10-15T00:00:00Z")
        self.assertEqual(count1, 1)

        # Re-running with same cutoff archives 0 rows
        count_repeat = self.repo.archive_before("2026-10-15T00:00:00Z")
        self.assertEqual(count_repeat, 0)

        # Second window (< 2026-11-01) appends to existing archive DB
        count2 = self.repo.archive_before("2026-11-01T00:00:00Z")
        self.assertEqual(count2, 1)

        default_archive_path = self.repo.resolve_archive_path()
        archive_db = Database(default_archive_path)
        try:
            archive_repo = HistoricalRepository(archive_db)
            arch_rows = archive_repo.get_train_history("1597")
            self.assertEqual(len(arch_rows), 2)
        finally:
            archive_db.close()

    def test_archive_before_validates_cutoff_and_same_db_path(self):
        """archive_before must reject empty cutoff timestamps or archiving into the active DB path."""
        with self.assertRaises(ValueError):
            self.repo.archive_before("")
        with self.assertRaises(ValueError):
            self.repo.archive_before("   ")
        with self.assertRaises(ValueError):
            self.repo.archive_before("2026-11-01T00:00:00Z", archive_path=self.db_path)

    def test_validate_export_path_success(self):
        """validate_export_path must return canonical absolute path for safe destinations."""
        safe_path = os.path.join(self.temp_dir, "export.csv")
        result = validate_export_path(safe_path)
        self.assertEqual(result, os.path.abspath(safe_path))

        rel_path = "valid_relative.geojson"
        result_rel = validate_export_path(rel_path)
        self.assertEqual(result_rel, os.path.abspath(rel_path))

    def test_validate_export_path_rejects_traversal(self):
        """validate_export_path must reject '..' directory traversal attempts."""
        traversal_attempts = [
            "../bad.csv",
            "../../etc/passwd",
            os.path.join("sub", "..", "..", "bad.json"),
            r"..\escaped.csv",
            r"sub\..\..\escaped.json",
            "..",
        ]
        for bad in traversal_attempts:
            with self.subTest(path=bad):
                with self.assertRaises(ValueError) as ctx:
                    validate_export_path(bad)
                self.assertIn("traversal", str(ctx.exception).lower())

    def test_validate_export_path_rejects_missing_directory(self):
        """validate_export_path must reject paths whose parent directory does not exist."""
        nonexistent = os.path.join(self.temp_dir, "no_such_dir_12345", "out.csv")
        with self.assertRaises(ValueError) as ctx:
            validate_export_path(nonexistent)
        self.assertIn("does not exist", str(ctx.exception))

    def test_validate_export_path_rejects_existing_directory(self):
        """validate_export_path must reject paths that point to an existing directory."""
        with self.assertRaises(ValueError) as ctx:
            validate_export_path(self.temp_dir)
        self.assertIn("existing directory", str(ctx.exception))

    def test_validate_export_path_rejects_empty_and_null_bytes(self):
        """validate_export_path must reject empty inputs and null bytes."""
        with self.assertRaises(ValueError):
            validate_export_path("")
        with self.assertRaises(ValueError):
            validate_export_path("   ")
        with self.assertRaises(ValueError):
            validate_export_path(None)
        with self.assertRaises(ValueError) as ctx:
            validate_export_path("test\0out.csv")
        self.assertIn("null bytes", str(ctx.exception).lower())

    def test_validate_export_path_base_dir_boundary(self):
        """validate_export_path with base_dir must prevent escaping the root boundary."""
        allowed_dir = os.path.join(self.temp_dir, "allowed")
        os.makedirs(allowed_dir, exist_ok=True)

        valid = os.path.join(allowed_dir, "file.csv")
        self.assertEqual(validate_export_path(valid, base_dir=allowed_dir), os.path.abspath(valid))

        outside = os.path.join(self.temp_dir, "outside.csv")
        with self.assertRaises(ValueError) as ctx:
            validate_export_path(outside, base_dir=allowed_dir)
        self.assertIn("escapes allowed base directory", str(ctx.exception))

    def test_export_csv_with_path_traversal_fails(self):
        """HistoricalRepository.export_csv must fail when target contains directory traversal."""
        with self.assertRaises(ValueError) as ctx:
            self.repo.export_csv(
                query_type="telemetry",
                target="../evil_export.csv",
                params={"train_number": "1597"},
            )
        self.assertIn("traversal", str(ctx.exception).lower())

    def test_resolve_archive_path_rejects_traversal(self):
        """resolve_archive_path must reject custom archive paths with traversal tokens."""
        with self.assertRaises(ValueError) as ctx:
            self.repo.resolve_archive_path("../bad_archive.db")
        self.assertIn("traversal", str(ctx.exception).lower())

    def test_sanitize_train_identifier(self):
        """TC-F41-01: sanitize_train_identifier scrubs arbitrary train identifiers into safe filename tokens."""
        self.assertEqual(sanitize_train_identifier("1597"), "1597")
        self.assertEqual(sanitize_train_identifier("IC 50"), "IC_50")
        self.assertEqual(sanitize_train_identifier("  PR-2232/A  "), "PR-2232_A")
        self.assertEqual(sanitize_train_identifier("../../etc/passwd"), "etc_passwd")
        self.assertEqual(sanitize_train_identifier(""), "unknown")
        self.assertEqual(sanitize_train_identifier("   "), "unknown")
        self.assertEqual(sanitize_train_identifier(None), "unknown")
        self.assertEqual(sanitize_train_identifier("///...///"), "unknown")
        self.assertEqual(len(sanitize_train_identifier("A" * 60)), 32)

    def test_export_in_memory_geojson_and_csv(self):
        """TC-F41-02 & TC-F41-03: Verify RFC 7946 GeoJSON and 17-column CSV synthesis from in-memory TrainRecord."""
        pos1 = TrainPosition(
            id="t-1597",
            train_number="1597",
            locomotive_number="120-024",
            name="1597",
            train_type="IC",
            service_type="InterCity",
            status="Κανονική",
            origin="ΑΘΗΝΑ",
            destination="ΘΕΣΣΑΛΟΝΙΚΗ",
            next_station="Λάρισα",
            speed=110.0,
            course=340.0,
            track_heading=340.0,
            lat=38.001,
            lng=23.701,
            altitude=50.0,
            delay=4,
            progress=0.35,
            chainage_m=15000,
            corridor="PATHE",
            distance_to_destination_m=300000,
            timestamp="2026-11-20T14:00:00Z",
            schedule_id="SCH-1597",
        )
        record = TrainRecord(position=pos1)
        record.trail.clear()
        record.trail.append(
            HistoricalBreadcrumb(lat=38.001, lng=23.701, timestamp=1795183200.0, speed=95.0)
        )
        record.trail.append(
            HistoricalBreadcrumb(lat=38.050, lng=23.730, timestamp=1795183260.0, speed=120.0)
        )
        # Advance current position beyond last trail breadcrumb
        pos_latest = TrainPosition(
            id="t-1597",
            train_number="1597",
            locomotive_number="120-024",
            name="1597",
            train_type="IC",
            service_type="InterCity",
            status="Κανονική",
            origin="ΑΘΗΝΑ",
            destination="ΘΕΣΣΑΛΟΝΙΚΗ",
            next_station="Λάρισα",
            speed=142.0,
            course=342.0,
            track_heading=342.0,
            lat=38.100,
            lng=23.750,
            altitude=70.0,
            delay=6,
            progress=0.40,
            chainage_m=25000,
            corridor="PATHE",
            distance_to_destination_m=290000,
            timestamp="2026-11-20T14:02:00Z",
            schedule_id="SCH-1597",
        )
        record.position = pos_latest
        record.last_updated = 1795183320.0

        # 1. LineString GeoJSON export (2 trail breadcrumbs + 1 shifted current position = 3 points)
        geojson_ls = export_in_memory_geojson(record, feature_type="LineString")
        self.assertEqual(geojson_ls["type"], "FeatureCollection")
        self.assertEqual(len(geojson_ls["features"]), 1)
        feat = geojson_ls["features"][0]
        self.assertEqual(feat["id"], "1597")
        self.assertEqual(feat["geometry"]["type"], "LineString")
        self.assertEqual(len(feat["geometry"]["coordinates"]), 3)
        self.assertEqual(feat["geometry"]["coordinates"][0], [23.701, 38.001, 70.0])
        self.assertEqual(feat["geometry"]["coordinates"][2], [23.750, 38.100, 70.0])
        self.assertEqual(feat["properties"]["total_points"], 3)
        self.assertEqual(feat["properties"]["max_speed_kmh"], 142.0)
        self.assertEqual(feat["properties"]["source"], "in_memory_tui_snapshot")

        # 2. Point GeoJSON export
        geojson_pt = export_in_memory_geojson(record, feature_type="Point")
        self.assertEqual(len(geojson_pt["features"]), 3)
        self.assertEqual(geojson_pt["features"][0]["geometry"]["type"], "Point")

        # 3. Single-point record LineString export duplicates vertex for RFC 7946 Section 3.1.4 compliance
        single_rec = TrainRecord(position=pos1)
        single_rec.trail.clear()
        single_ls = export_in_memory_geojson(single_rec, feature_type="LineString")
        self.assertEqual(len(single_ls["features"][0]["geometry"]["coordinates"]), 2)
        self.assertEqual(single_ls["features"][0]["properties"]["total_points"], 1)

        # 4. Invalid feature_type raises ValueError; None record returns empty FeatureCollection
        with self.assertRaises(ValueError):
            export_in_memory_geojson(record, feature_type="Polygon")
        self.assertEqual(export_in_memory_geojson(None), {"type": "FeatureCollection", "features": []})

        # 5. CSV export to StringIO and file
        csv_buf = io.StringIO()
        row_count = export_in_memory_csv(record, csv_buf)
        self.assertEqual(row_count, 3)
        csv_buf.seek(0)
        reader = list(csv.reader(csv_buf))
        self.assertEqual(len(reader), 4)  # 1 header + 3 rows
        self.assertEqual(reader[0][1], "train_number")
        self.assertEqual(reader[1][1], "1597")

        csv_file = os.path.join(self.temp_dir, "in_mem_1597.csv")
        self.assertEqual(export_in_memory_csv(record, csv_file), 3)
        self.assertTrue(os.path.exists(csv_file))
        self.assertEqual(export_in_memory_csv(None, io.StringIO()), 0)

    def test_get_replay_bounds_and_observations_and_snapshot_at(self):
        """TC-F42-01 & TC-F42-02: Verify get_replay_bounds, get_replay_observations, and get_replay_snapshot_at."""
        from datetime import datetime, timezone

        # 1. parse_iso_to_epoch handles ISO strings, space-separated strings, datetime objects, floats, and invalid values
        ep_z = parse_iso_to_epoch("2026-11-18T10:00:00Z")
        ep_space = parse_iso_to_epoch("2026-11-18 10:00:00")
        ep_dt = parse_iso_to_epoch(datetime(2026, 11, 18, 10, 0, 0, tzinfo=timezone.utc))
        self.assertAlmostEqual(ep_z, ep_space, places=3)
        self.assertAlmostEqual(ep_z, ep_dt, places=3)
        self.assertEqual(parse_iso_to_epoch(12345.5), 12345.5)
        self.assertEqual(parse_iso_to_epoch(""), 0.0)
        self.assertEqual(parse_iso_to_epoch(None), 0.0)
        self.assertEqual(parse_iso_to_epoch("not-a-timestamp"), 0.0)

        # 2. get_replay_bounds on seeded DB (earliest: 10:00:00Z, latest: 10:12:00Z, 8 rows, 2 trains)
        bounds = self.repo.get_replay_bounds()
        self.assertIsNotNone(bounds)
        self.assertIsInstance(bounds, ReplayBounds)
        self.assertEqual(bounds.min_recorded_at, "2026-11-18T10:00:00.000000Z")
        self.assertEqual(bounds.max_recorded_at, "2026-11-18T10:12:00.000000Z")
        self.assertEqual(bounds.total_rows, 8)
        self.assertEqual(bounds.total_trains, 2)
        self.assertAlmostEqual(bounds.duration_sec, 720.0, places=2)

        # 3. get_replay_observations with include_start=False vs include_start=True
        obs_excl = self.repo.get_replay_observations(
            "2026-11-18T10:00:00Z",
            "2026-11-18T10:02:00Z",
            include_start=False,
        )
        self.assertEqual(len(obs_excl), 2)
        self.assertEqual(obs_excl[0].recorded_at, "2026-11-18T10:01:00.000000Z")
        self.assertEqual(obs_excl[1].recorded_at, "2026-11-18T10:02:00.000000Z")
        # Enriched from trains and scheduled_trips tables
        self.assertEqual(obs_excl[0].position.name, "Intercity 50")
        self.assertEqual(obs_excl[0].position.origin, "ATH")
        self.assertEqual(obs_excl[0].position.destination, "SKG")
        self.assertEqual(obs_excl[0].position.corridor, "ATH-SKG")

        obs_incl = self.repo.get_replay_observations(
            "2026-11-18T10:00:00Z",
            "2026-11-18T10:02:00Z",
            include_start=True,
        )
        self.assertEqual(len(obs_incl), 3)
        self.assertEqual(obs_incl[0].recorded_at, "2026-11-18T10:00:00.000000Z")

        # 4. get_replay_snapshot_at reconstructs lookback window up to target_epoch
        target_ep = parse_iso_to_epoch("2026-11-18T10:10:00Z")
        snap_obs = self.repo.get_replay_snapshot_at(target_ep, lookback_sec=900.0)
        # Should include all 4 rows of 1597 (10:00..10:03) and first 2 rows of 2232 (10:09..10:10) = 6 rows
        self.assertEqual(len(snap_obs), 6)
        self.assertIsInstance(snap_obs[0], ReplayObservation)
        self.assertEqual(snap_obs[-1].position.train_number, "2232")
        self.assertEqual(snap_obs[-1].recorded_at, "2026-11-18T10:10:00.000000Z")

        # 5. Empty DB returns None for get_replay_bounds
        empty_db_path = os.path.join(self.temp_dir, "empty_replay.db")
        empty_db = Database(empty_db_path)
        try:
            empty_repo = HistoricalRepository(empty_db)
            self.assertIsNone(empty_repo.get_replay_bounds())
        finally:
            empty_db.close()

    def test_archive_before_preserves_concurrent_late_arriving_rows(self):
        """TC-STO-05: archive_before deletes strictly archived IDs, never evicting late-arriving rows."""
        from unittest.mock import patch

        archive_db_path = os.path.join(self.temp_dir, "toctou_archive.db")
        with self.db.transaction() as cur:
            cur.executemany(
                """
                INSERT INTO telemetry_history (
                    train_number, schedule_id, recorded_at, lat, lng, speed, course, corridor
                ) VALUES (?, NULL, ?, ?, ?, 100.0, 0.0, 'ATH-SKG');
                """,
                [
                    ("1597", "2026-10-01T08:00:00.000000Z", 38.01, 23.71),
                    ("1597", "2026-10-01T08:05:00.000000Z", 38.02, 23.72),
                ],
            )

        orig_write = self.repo.archiver._write_archive_chunk
        injected = False

        def _write_and_inject_late_row(*args, **kwargs):
            nonlocal injected
            orig_write(*args, **kwargs)
            if not injected:
                injected = True
                # Late-arriving row with recorded_at < cutoff inserted AFTER read, BEFORE hot delete
                with self.db.transaction() as hot_cur:
                    hot_cur.execute(
                        """
                        INSERT INTO telemetry_history (
                            train_number, schedule_id, recorded_at, lat, lng, speed, course, corridor
                        ) VALUES ('1597', NULL, '2026-10-01T07:30:00.000000Z', 37.99, 23.70, 80.0, 0.0, 'ATH-SKG');
                        """
                    )

        with patch.object(
            self.repo.archiver, "_write_archive_chunk", side_effect=_write_and_inject_late_row
        ):
            archived = self.repo.archive_before(
                "2026-11-01T00:00:00Z",
                archive_path=archive_db_path,
            )

        # Only the 2 archived rows were deleted; late-arriving 07:30 row remains safely in hot DB!
        self.assertEqual(archived, 2)
        hot_old = self.repo.get_train_history("1597", end_time="2026-11-01T00:00:00Z")
        self.assertEqual(len(hot_old), 1)
        self.assertEqual(hot_old[0].recorded_at, "2026-10-01T07:30:00.000000Z")

        arch_db = Database(archive_db_path)
        try:
            arch_rows = HistoricalRepository(arch_db).get_train_history("1597")
            self.assertEqual(len(arch_rows), 2)
        finally:
            arch_db.close()

    def test_archive_before_hot_db_rotation_pk_collision_zero_loss(self):
        """TC-STO-06: Recreating/rotating hot DB (restarting id=1) preserves 100% of rows in archive DB."""
        hot_path = os.path.join(self.temp_dir, "rot_hot.db")
        arch_path = os.path.join(self.temp_dir, "rot_arch.db")

        # Generation 1 hot DB: 5 rows for IC50 (id=1..5)
        db1 = Database(hot_path)
        try:
            with db1.transaction() as cur:
                cur.execute(
                    """
                    INSERT INTO trains (train_number, first_observed_at, last_observed_at)
                    VALUES ('IC50', '2026-10-01T08:00:00.000000Z', '2026-10-01T08:04:00.000000Z');
                    """
                )
                cur.executemany(
                    """
                    INSERT INTO telemetry_history (train_number, recorded_at, lat, lng, speed, course)
                    VALUES ('IC50', ?, ?, 23.7, 100.0, 0.0);
                    """,
                    [(f"2026-10-01T08:0{i}:00.000000Z", 38.0 + i * 0.01) for i in range(5)],
                )
            c1 = HistoricalRepository(db1).archive_before("2026-10-15T00:00:00Z", archive_path=arch_path)
            self.assertEqual(c1, 5)
        finally:
            db1.close()

        # Simulate hot DB deletion/rotation (AUTOINCREMENT resets to id=1..5)
        for suffix in ("", "-wal", "-shm"):
            p = f"{hot_path}{suffix}"
            if os.path.exists(p):
                os.remove(p)

        db2 = Database(hot_path)
        try:
            with db2.transaction() as cur:
                cur.execute(
                    """
                    INSERT INTO trains (train_number, first_observed_at, last_observed_at)
                    VALUES ('IC52', '2026-10-20T09:00:00.000000Z', '2026-10-20T09:04:00.000000Z');
                    """
                )
                cur.executemany(
                    """
                    INSERT INTO telemetry_history (train_number, recorded_at, lat, lng, speed, course)
                    VALUES ('IC52', ?, ?, 22.4, 120.0, 0.0);
                    """,
                    [(f"2026-10-20T09:0{i}:00.000000Z", 39.0 + i * 0.01) for i in range(5)],
                )
            c2 = HistoricalRepository(db2).archive_before("2026-11-01T00:00:00Z", archive_path=arch_path)
            self.assertEqual(c2, 5)
            self.assertEqual(len(HistoricalRepository(db2).get_train_history("IC52")), 0)
        finally:
            db2.close()

        arch_db = Database(arch_path)
        try:
            arch_repo = HistoricalRepository(arch_db)
            ic50_rows = arch_repo.get_train_history("IC50")
            ic52_rows = arch_repo.get_train_history("IC52")
            self.assertEqual(len(ic50_rows), 5)
            self.assertEqual(len(ic52_rows), 5)
            all_ids = {r.id for r in ic50_rows} | {r.id for r in ic52_rows}
            self.assertEqual(len(all_ids), 10)
        finally:
            arch_db.close()

    def test_archive_before_crash_recovery_idempotency(self):
        """TC-STO-07: Retrying archive_before after crash between archive commit and hot delete creates zero duplicates."""
        from unittest.mock import patch

        arch_path = os.path.join(self.temp_dir, "crash_arch.db")
        with self.db.transaction() as cur:
            cur.executemany(
                """
                INSERT INTO telemetry_history (train_number, recorded_at, lat, lng, speed, course)
                VALUES ('1597', ?, ?, 23.7, 100.0, 0.0);
                """,
                [
                    ("2026-10-01T08:00:00.000000Z", 38.01),
                    ("2026-10-01T08:01:00.000000Z", 38.02),
                    ("2026-10-01T08:02:00.000000Z", 38.03),
                ],
            )

        # Simulate crash right after archive_db commits, before hot DB deletion executes
        with patch.object(
            self.repo.archiver, "_delete_archived_ids", side_effect=RuntimeError("simulated power loss")
        ):
            with self.assertRaises(RuntimeError):
                self.repo.archive_before("2026-11-01T00:00:00Z", archive_path=arch_path)

        # Retry archival after restart -> must deduplicate via archive_provenance and evict hot rows
        deleted = self.repo.archive_before("2026-11-01T00:00:00Z", archive_path=arch_path)
        self.assertEqual(deleted, 3)

        arch_db = Database(arch_path)
        try:
            arch_rows = HistoricalRepository(arch_db).get_train_history("1597")
            self.assertEqual(len(arch_rows), 3)
        finally:
            arch_db.close()

    def test_archive_before_large_chunked_batch_and_stop_event(self):
        """TC-STO-08: Archival > 1,200 rows across 600 trips chunks SQL IN clauses and honors stop_event."""
        arch_path = os.path.join(self.temp_dir, "chunked_arch.db")
        with self.db.transaction() as cur:
            trips = [(f"OLD-TRIP-{i:04d}", "1597", "ATH", "SKG", "ATH-SKG", "2026-10-01") for i in range(600)]
            cur.executemany(
                """
                INSERT INTO scheduled_trips (schedule_id, train_number, origin, destination, corridor, service_date)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                trips,
            )
            rows = [
                (
                    "1597",
                    f"OLD-TRIP-{i % 600:04d}",
                    f"2026-10-01T{8 + (i // 3600):02d}:{(i // 60) % 60:02d}:{i % 60:02d}.000000Z",
                    38.0 + (i % 100) * 0.001,
                    23.7,
                    110.0,
                    0.0,
                    "ATH-SKG",
                )
                for i in range(1250)
            ]
            cur.executemany(
                """
                INSERT INTO telemetry_history (
                    train_number, schedule_id, recorded_at, lat, lng, speed, course, corridor
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                rows,
            )

        # Pre-set stop_event -> archives 0 rows cleanly
        pre_stopped = threading.Event()
        pre_stopped.set()
        self.assertEqual(
            self.repo.archive_before("2026-11-01T00:00:00Z", archive_path=arch_path, chunk_size=300, stop_event=pre_stopped),
            0,
        )

        # Cooperative mid-run stop after 1 chunk (300 rows)
        mid_stop = threading.Event()
        orig_del = self.repo.archiver._delete_archived_ids

        def _stop_after_first_chunk(archived_ids):
            res = orig_del(archived_ids)
            mid_stop.set()
            return res

        from unittest.mock import patch

        with patch.object(
            self.repo.archiver, "_delete_archived_ids", side_effect=_stop_after_first_chunk
        ):
            partial = self.repo.archive_before(
                "2026-11-01T00:00:00Z",
                archive_path=arch_path,
                chunk_size=300,
                stop_event=mid_stop,
            )
        self.assertEqual(partial, 300)

        # Finish remaining 950 rows without error (> 500 IN-clause chunks cleanly batched)
        rest = self.repo.archive_before("2026-11-01T00:00:00Z", archive_path=arch_path, chunk_size=300)
        self.assertEqual(rest, 950)

        arch_db = Database(arch_path)
        try:
            arch_stats = HistoricalRepository(arch_db).get_database_stats()
            self.assertEqual(arch_stats.total_telemetry_rows, 1250)
            self.assertEqual(arch_stats.total_trips, 600)
        finally:
            arch_db.close()

    def test_replay_observations_subsecond_and_legacy_mixed_format_range(self):
        """TC-STO-10: get_replay_observations returns exact subsecond rows across mixed legacy Z and .ffffffZ formats."""
        with self.db.transaction() as cur:
            cur.executemany(
                """
                INSERT INTO telemetry_history (train_number, recorded_at, lat, lng, speed, course, corridor)
                VALUES ('1597', ?, 38.0, 23.7, 100.0, 0.0, 'ATH-SKG');
                """,
                [
                    ("2026-11-20T10:00:00Z",),
                    ("2026-11-20T10:00:00.000001Z",),
                    ("2026-11-20T10:00:00.500Z",),
                    ("2026-11-20T10:00:00.500000Z",),
                    ("2026-11-20T10:00:01Z",),
                ],
            )

        # Exclusive lower bound: excludes 10:00:00Z, includes all 3 subseconds + 10:00:01Z
        obs_excl = self.repo.get_replay_observations(
            "2026-11-20T10:00:00Z",
            "2026-11-20T10:00:01Z",
            include_start=False,
        )
        self.assertEqual(
            [o.recorded_at for o in obs_excl],
            [
                "2026-11-20T10:00:00.000001Z",
                "2026-11-20T10:00:00.500000Z",
                "2026-11-20T10:00:00.500000Z",
                "2026-11-20T10:00:01.000000Z",
            ],
        )

        # Point range [10:00:00Z, 10:00:00Z] includes ONLY exact 10:00:00Z, never .500000Z
        obs_exact = self.repo.get_replay_observations(
            "2026-11-20T10:00:00Z",
            "2026-11-20T10:00:00Z",
            include_start=True,
        )
        self.assertEqual([o.recorded_at for o in obs_exact], ["2026-11-20T10:00:00.000000Z"])

    def test_punctuality_same_day_end_date_and_subsecond_archive_cutoff(self):
        """TC-STO-12: get_corridor_punctuality includes entire end_date day and archive_before respects subsecond cutoff."""
        arch_path = os.path.join(self.temp_dir, "subsec_cutoff_arch.db")
        with self.db.transaction() as cur:
            cur.executemany(
                """
                INSERT INTO telemetry_history (train_number, recorded_at, lat, lng, speed, course, delay_min, corridor)
                VALUES ('1597', ?, 38.0, 23.7, 100.0, 0.0, 2, 'DAY-CORR');
                """,
                [
                    ("2026-11-20T00:00:00.000000Z",),
                    ("2026-11-20T10:00:00Z",),
                    ("2026-11-20T10:00:00.500000Z",),
                    ("2026-11-20T23:59:59.999999Z",),
                    ("2026-11-21T00:00:00.000000Z",),
                ],
            )

        punc = self.repo.get_corridor_punctuality(
            corridor="DAY-CORR",
            start_date="2026-11-20",
            end_date="2026-11-20",
        )
        self.assertEqual(len(punc), 1)
        self.assertEqual(punc[0].total_observations, 4)

        # Archiving strictly before 2026-11-20T10:00:00Z must NOT evict 10:00:00Z or 10:00:00.500000Z!
        archived = self.repo.archive_before("2026-11-20T10:00:00Z", archive_path=arch_path)
        # Seeded 8 rows from 2026-11-18 + 1 row from 2026-11-20T00:00:00Z = 9 rows
        self.assertEqual(archived, 9)
        remaining = self.repo.get_train_history("1597", start_time="2026-11-20T00:00:00Z")
        self.assertEqual(
            [r.recorded_at for r in remaining],
            [
                "2026-11-20T10:00:00.000000Z",
                "2026-11-20T10:00:00.500000Z",
                "2026-11-20T23:59:59.999999Z",
                "2026-11-21T00:00:00.000000Z",
            ],
        )

    def test_explain_query_plan_uses_indexes_for_canonical_range_queries(self):
        """TC-STO-13: Core time-bounded queries use B-tree index SEARCH (zero full telemetry_history SCAN)."""
        from storage.repository import _append_recorded_at_filters

        with self.db.connection() as conn:
            # 1. Replay observations query plan
            replay_clauses = []
            replay_params = []
            _append_recorded_at_filters(
                replay_clauses, replay_params, "th.recorded_at", "2026-11-18T10:00:00Z", "2026-11-18T10:12:00Z"
            )
            plan_replay = " ".join(
                str(r[3])
                for r in conn.execute(
                    f"EXPLAIN QUERY PLAN SELECT th.id FROM telemetry_history th WHERE {' AND '.join(replay_clauses)};",
                    replay_params,
                ).fetchall()
            )
            self.assertIn("SEARCH", plan_replay)
            self.assertIn("idx_telemetry_time", plan_replay)
            self.assertNotIn("SCAN telemetry_history", plan_replay)

            # 2. Train history query plan
            hist_clauses = ["train_number = ?"]
            hist_params = ["1597"]
            _append_recorded_at_filters(
                hist_clauses, hist_params, "recorded_at", "2026-11-18T10:00:00Z", "2026-11-18T10:12:00Z"
            )
            plan_hist = " ".join(
                str(r[3])
                for r in conn.execute(
                    f"EXPLAIN QUERY PLAN SELECT id FROM telemetry_history WHERE {' AND '.join(hist_clauses)};",
                    hist_params,
                ).fetchall()
            )
            self.assertIn("SEARCH", plan_hist)
            self.assertIn("idx_telemetry_train_time", plan_hist)

            # 3. Corridor punctuality query plan
            punc_clauses = ["corridor IS NOT NULL", "corridor = ?"]
            punc_params = ["ATH-SKG"]
            _append_recorded_at_filters(
                punc_clauses, punc_params, "recorded_at", "2026-11-18", "2026-11-18"
            )
            plan_punc = " ".join(
                str(r[3])
                for r in conn.execute(
                    f"EXPLAIN QUERY PLAN SELECT corridor, COUNT(*) FROM telemetry_history WHERE {' AND '.join(punc_clauses)} GROUP BY corridor;",
                    punc_params,
                ).fetchall()
            )
            self.assertIn("SEARCH", plan_punc)
            self.assertIn("idx_telemetry_corridor_time", plan_punc)

            # 4. Archive selection query plan
            arch_clauses = []
            arch_params = []
            _append_recorded_at_filters(
                arch_clauses, arch_params, "recorded_at", None, "2026-11-01T00:00:00Z", include_end=False
            )
            plan_arch = " ".join(
                str(r[3])
                for r in conn.execute(
                    f"EXPLAIN QUERY PLAN SELECT id FROM telemetry_history WHERE {' AND '.join(arch_clauses)};",
                    arch_params,
                ).fetchall()
            )
            self.assertIn("SEARCH", plan_arch)
            self.assertIn("idx_telemetry_time", plan_arch)

    def test_csv_formula_injection_neutralized_and_pathlike_supported(self):
        """TC-SEC-07: CSV exports escape =/+/-/@/tab/CR string formulas, preserve negative ints, and accept Path."""
        from pathlib import Path

        with self.db.transaction() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO trains (train_number, first_observed_at, last_observed_at) "
                "VALUES ('=CMD()', '2026-11-26T09:00:00.000000Z', '2026-11-26T09:00:00.000000Z');"
            )
            cur.execute(
                """
                INSERT INTO telemetry_history (
                    train_number, recorded_at, lat, lng, speed, course, delay_min, status, next_station, corridor
                ) VALUES ('=CMD()', '2026-11-26T09:00:00.000000Z', 38.0, 23.7, 90.0, 0.0, -2, '+EVIL', '  @SUM(1,2)', 'ATH-SKG');
                """
            )

        out_path = Path(self.temp_dir) / "sanitized.csv"
        cnt = self.repo.export_csv("telemetry", out_path, {"train_number": "=CMD()"})
        self.assertEqual(cnt, 1)
        with open(out_path, "r", encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[1][1], "'=CMD()")
        self.assertEqual(rows[1][10], "-2")  # Numeric negative int stays unquoted
        self.assertEqual(rows[1][11], "'+EVIL")
        self.assertEqual(rows[1][15], "'  @SUM(1,2)")

    def test_csv_telemetry_export_streams_via_iter_train_history(self):
        """TC-SEC-08: export_csv('telemetry') streams via iter_train_history() without calling get_train_history()."""
        from unittest.mock import patch

        buf = io.StringIO()
        with patch.object(
            self.repo,
            "get_train_history",
            side_effect=AssertionError("export_csv('telemetry') must stream via iter_train_history"),
        ):
            cnt = self.repo.export_csv("telemetry", buf, {"train_number": "1597", "limit": 2})
        self.assertEqual(cnt, 2)

    def test_get_active_trips_sargable_index_and_archive_v2_columns(self):
        """TC-STO-23: get_active_trips uses sargable index SEARCH; archive_before preserves V2 columns."""
        with self.db.transaction() as cur:
            cur.execute(
                """
                INSERT INTO telemetry_history (
                    train_number, recorded_at, lat, lng, speed, course, corridor, vehicle_id, recorded_epoch
                ) VALUES ('1597', '2026-09-01T10:00:00.000000Z', 38.0, 23.7, 100.0, 0.0, 'ATH-SKG', 'loco-460103', 1788256800.0);
                """
            )

        trips = self.repo.get_active_trips(service_date="2026-09-01", corridor="ATH-SKG")
        self.assertEqual(len(trips), 1)
        self.assertEqual(trips[0].train_number, "1597")

        # Verify archive_before preserves V2 vehicle_id and recorded_epoch
        arch_path = os.path.join(self.temp_dir, "v2_arch.db")
        moved = self.repo.archive_before("2026-09-02T00:00:00Z", archive_path=arch_path)
        self.assertEqual(moved, 1)
        arch_db = Database(arch_path)
        try:
            with arch_db.connection() as conn:
                r = conn.execute(
                    "SELECT vehicle_id, recorded_epoch FROM telemetry_history WHERE train_number = '1597';"
                ).fetchone()
            self.assertEqual(r[0], "loco-460103")
            self.assertAlmostEqual(float(r[1]), 1788256800.0, places=1)
        finally:
            arch_db.close()

    def test_export_trip_geojson_rfc7946_single_point_and_uniform_coords(self):
        """TC-STO-24: export_trip_geojson falls back to Point on 1 row, enforces uniform 2D/3D, and disallows NaN."""
        import json

        with self.db.transaction() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO trains (train_number, first_observed_at, last_observed_at) "
                "VALUES ('SINGLE-1', '2026-11-26T09:00:00.000000Z', '2026-11-26T09:00:00.000000Z');"
            )
            cur.execute(
                "INSERT INTO telemetry_history (train_number, recorded_at, lat, lng, speed, course, altitude) "
                "VALUES ('SINGLE-1', '2026-11-26T09:00:00.000000Z', 38.0, 23.7, 50.0, 0.0, 120.0);"
            )
            cur.execute(
                "INSERT OR IGNORE INTO trains (train_number, first_observed_at, last_observed_at) "
                "VALUES ('MIXED-ALT', '2026-11-26T09:00:00.000000Z', '2026-11-26T09:01:00.000000Z');"
            )
            cur.executemany(
                "INSERT INTO telemetry_history (train_number, recorded_at, lat, lng, speed, course, altitude) "
                "VALUES ('MIXED-ALT', ?, ?, ?, 80.0, 0.0, ?);",
                [
                    ("2026-11-26T09:00:00.000000Z", 38.0, 23.7, 100.0),
                    ("2026-11-26T09:01:00.000000Z", 38.1, 23.8, None),
                ],
            )

        single_gj = self.repo.export_trip_geojson("SINGLE-1", feature_type="LineString")
        self.assertEqual(single_gj["features"][0]["geometry"]["type"], "Point")
        self.assertEqual(single_gj["features"][0]["properties"]["geometry_note"], "single_point_fallback")
        json.dumps(single_gj, allow_nan=False)

        mixed_gj = self.repo.export_trip_geojson("MIXED-ALT", feature_type="LineString")
        coords = mixed_gj["features"][0]["geometry"]["coordinates"]
        self.assertEqual(mixed_gj["features"][0]["geometry"]["type"], "LineString")
        self.assertTrue(all(len(c) == 2 for c in coords))
        json.dumps(mixed_gj, allow_nan=False)

    def test_tc_m2_01_composition_delegates_and_protocol(self):
        """TC-M2-01: HistoricalRepository composes typed delegates without multiple-inheritance mixins."""
        from railmon.storage.analytics import RepositoryAnalytics
        from railmon.storage.archiver import RepositoryArchiver
        from railmon.storage.exporters import RepositoryExporters

        self.assertEqual(HistoricalRepository.__bases__, (object,))
        self.assertIsInstance(self.repo.analytics, RepositoryAnalytics)
        self.assertIsInstance(self.repo.exporters, RepositoryExporters)
        self.assertIsInstance(self.repo.archiver, RepositoryArchiver)

        class _MinimalSource:
            def get_train_history(
                self, train_number, start_time=None, end_time=None, limit=None, order="ASC"
            ):
                return [
                    TelemetryHistoryRow(
                        id=1,
                        train_number=train_number,
                        schedule_id=None,
                        recorded_at="2026-11-29T10:00:00.000000Z",
                        lat=38.0,
                        lng=23.7,
                        speed=90.0,
                        course=45.0,
                        track_heading=45.0,
                        altitude=None,
                        delay_min=0,
                        status="Κανονική",
                        progress=None,
                        chainage_m=None,
                        dist_to_dest_m=None,
                        next_station=None,
                        corridor="ATH-THS",
                    )
                ]

            def iter_train_history(
                self,
                train_number,
                start_time=None,
                end_time=None,
                chunk_size=2000,
                order="ASC",
                limit=None,
            ):
                yield from self.get_train_history(train_number)

            def get_active_trips(self, service_date=None, corridor=None, limit=100):
                return []

            def get_corridor_punctuality(
                self, corridor=None, start_date=None, end_date=None, on_time_threshold_min=5
            ):
                return []

            def get_station_dwell_times(
                self,
                train_number,
                start_time=None,
                end_time=None,
                speed_threshold_kmh=2.0,
                min_dwell_sec=20,
            ):
                return []

        exporters = RepositoryExporters(_MinimalSource())
        gj = exporters.export_trip_geojson("STUB-1", feature_type="Point")
        self.assertEqual(len(gj["features"]), 1)
        self.assertEqual(gj["features"][0]["properties"]["train_number"], "STUB-1")

    def test_tc_m2_02_safe_finite_sanitizes_nan_and_inf(self):
        """TC-M2-02: RepositoryExporters._safe_finite is a staticmethod sanitizing NaN/Inf in GeoJSON."""
        import json
        from railmon.storage.exporters import RepositoryExporters

        self.assertEqual(RepositoryExporters._safe_finite(float("nan")), 0.0)
        self.assertEqual(RepositoryExporters._safe_finite(float("inf")), 0.0)
        self.assertEqual(RepositoryExporters._safe_finite(float("-inf"), default=1.5), 1.5)
        self.assertEqual(RepositoryExporters._safe_finite(42.5), 42.5)
        self.assertEqual(self.repo.exporters._safe_finite(float("nan")), 0.0)

        class _NanSpeedSource:
            def get_train_history(
                self, train_number, start_time=None, end_time=None, limit=None, order="ASC"
            ):
                return [
                    TelemetryHistoryRow(
                        id=1,
                        train_number=train_number,
                        schedule_id=None,
                        recorded_at="2026-11-29T10:00:00.000000Z",
                        lat=38.0,
                        lng=23.7,
                        speed=float("nan"),
                        course=float("inf"),
                        track_heading=0.0,
                        altitude=None,
                        delay_min=0,
                        status="Κανονική",
                        progress=None,
                        chainage_m=None,
                        dist_to_dest_m=None,
                        next_station=None,
                        corridor="ATH-THS",
                    ),
                    TelemetryHistoryRow(
                        id=2,
                        train_number=train_number,
                        schedule_id=None,
                        recorded_at="2026-11-29T10:01:00.000000Z",
                        lat=38.1,
                        lng=23.8,
                        speed=80.0,
                        course=90.0,
                        track_heading=90.0,
                        altitude=None,
                        delay_min=0,
                        status="Κανονική",
                        progress=None,
                        chainage_m=None,
                        dist_to_dest_m=None,
                        next_station=None,
                        corridor="ATH-THS",
                    ),
                ]

            def iter_train_history(
                self,
                train_number,
                start_time=None,
                end_time=None,
                chunk_size=2000,
                order="ASC",
                limit=None,
            ):
                yield from self.get_train_history(train_number)

            def get_active_trips(self, service_date=None, corridor=None, limit=100):
                return []

            def get_corridor_punctuality(
                self, corridor=None, start_date=None, end_date=None, on_time_threshold_min=5
            ):
                return []

            def get_station_dwell_times(
                self,
                train_number,
                start_time=None,
                end_time=None,
                speed_threshold_kmh=2.0,
                min_dwell_sec=20,
            ):
                return []

        exporters = RepositoryExporters(_NanSpeedSource())
        ls_gj = exporters.export_trip_geojson("NAN-1", feature_type="LineString")
        pt_gj = exporters.export_trip_geojson("NAN-1", feature_type="Point")
        json.dumps(ls_gj, allow_nan=False)
        json.dumps(pt_gj, allow_nan=False)
        self.assertEqual(ls_gj["features"][0]["properties"]["speeds_kmh"], [0.0, 80.0])
        self.assertEqual(pt_gj["features"][0]["properties"]["speed_kmh"], 0.0)
        self.assertEqual(pt_gj["features"][0]["properties"]["course"], 0.0)

    def test_tc_m2_03_single_source_constants_and_clean_ast(self):
        """TC-M2-03: All 5 railmon/storage repository modules have single docstrings, zero E402, and __all__."""
        import ast
        from pathlib import Path
        from railmon.storage import analytics, archiver, repository, repository_helpers

        storage_dir = Path(repository.__file__).resolve().parent
        for fname in (
            "repository.py",
            "analytics.py",
            "exporters.py",
            "archiver.py",
            "repository_helpers.py",
        ):
            tree = ast.parse((storage_dir / fname).read_text(encoding="utf-8"))
            bare_strs = [
                n.lineno
                for n in tree.body
                if isinstance(n, ast.Expr)
                and isinstance(n.value, ast.Constant)
                and isinstance(n.value.value, str)
            ]
            self.assertEqual(bare_strs, [1], f"{fname} should have exactly one module docstring")

            seen_non_import = False
            e402 = []
            for n in tree.body:
                if (
                    isinstance(n, ast.Expr)
                    and isinstance(n.value, ast.Constant)
                    and isinstance(n.value.value, str)
                ):
                    continue
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    if seen_non_import:
                        e402.append(n.lineno)
                else:
                    seen_non_import = True
            self.assertEqual(e402, [], f"{fname} has mid-file E402 imports: {e402}")

        self.assertIs(repository.MIN_SEGMENT_TRANSIT_SEC, repository_helpers.MIN_SEGMENT_TRANSIT_SEC)
        self.assertIs(analytics.MIN_SEGMENT_TRANSIT_SEC, repository_helpers.MIN_SEGMENT_TRANSIT_SEC)
        self.assertIs(archiver.DEFAULT_ARCHIVE_CHUNK_SIZE, repository_helpers.DEFAULT_ARCHIVE_CHUNK_SIZE)

    def test_tc_m2_04_segment_stats_cache_monotonic_ttl(self):
        """TC-M2-04: get_segment_stats_map caches in RepositoryAnalytics using monotonic timestamps."""
        from unittest.mock import patch

        self.repo.analytics._segment_stats_cache.clear()
        with patch("railmon.storage.analytics.time.monotonic", side_effect=[100.0, 150.0]):
            first = self.repo.get_segment_stats_map(corridor="ATH-THS", ttl_seconds=300.0)
            self.assertIn("ATH-THS", self.repo._segment_stats_cache)
            self.assertEqual(self.repo._segment_stats_cache["ATH-THS"][0], 100.0)
            second = self.repo.get_segment_stats_map(corridor="ATH-THS", ttl_seconds=300.0)
            self.assertIs(first, second)


if __name__ == "__main__":
    unittest.main()
