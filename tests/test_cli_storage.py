"""
Unit tests for CLI storage integration: argument parsing, subcommands, and terminal formatters.
"""

import io
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from storage.cli_formatters import (
    format_dwell_table,
    format_file_size,
    format_punctuality_table,
    format_sessions_table,
    format_stats_table,
    format_train_history_table,
    format_trips_table,
)
from storage.models import (
    CorridorPunctualitySummary,
    DatabaseStats,
    RecordingSessionDB,
    StationDwellRecord,
    TelemetryHistoryRow,
    TripSummary,
)
from train_tracker import (
    DeadbandFilterMode,
    GlyphMode,
    OutputVerbosity,
    RecordingMode,
    TelemetrySource,
    build_parser,
    main,
)


class TestCLIStorageParsing(unittest.TestCase):
    """Test suite for Phase 4 storage flags and subcommands."""

    def setUp(self):
        self.parser = build_parser()

    def test_global_storage_flags(self):
        """TC-CLI-P4-01: Global --record and --db flags parse correctly."""
        args = self.parser.parse_args(["--record", "--db", "custom.db", "--no-filter-deadband"])
        self.assertTrue(args.record)
        self.assertEqual(args.db, "custom.db")
        self.assertTrue(args.no_filter_deadband)
        self.assertEqual(args.mode, "stream")

    def test_record_subcommand_defaults(self):
        """TC-CLI-P4-02: 'record' subcommand parses with default arguments."""
        args = self.parser.parse_args(["record"])
        self.assertEqual(args.mode, "record")
        self.assertEqual(args.db, "railway_history.db")
        self.assertFalse(args.demo)
        self.assertEqual(args.batch_size, 50)
        self.assertEqual(args.flush_interval, 2.0)
        self.assertFalse(args.quiet)

    def test_record_subcommand_custom_options(self):
        """TC-CLI-P4-03: 'record' subcommand parses with customized options."""
        args = self.parser.parse_args([
            "record",
            "--demo",
            "--db", "custom_rec.db",
            "--batch-size", "25",
            "--flush-interval", "1.5",
            "--quiet",
            "--no-filter-deadband",
        ])
        self.assertEqual(args.mode, "record")
        self.assertEqual(args.db, "custom_rec.db")
        self.assertTrue(args.demo)
        self.assertEqual(args.batch_size, 25)
        self.assertEqual(args.flush_interval, 1.5)
        self.assertTrue(args.quiet)
        self.assertTrue(args.no_filter_deadband)

    def test_history_trips_subcommand(self):
        """TC-CLI-P4-04: 'history trips' parses date, corridor, and limit."""
        args = self.parser.parse_args([
            "history", "trips",
            "--date", "2026-11-18",
            "--corridor", "Ath-Thess-Ath",
            "--limit", "15",
        ])
        self.assertEqual(args.mode, "history")
        self.assertEqual(args.history_action, "trips")
        self.assertEqual(args.date, "2026-11-18")
        self.assertEqual(args.corridor, "Ath-Thess-Ath")
        self.assertEqual(args.limit, 15)

    def test_history_train_subcommand(self):
        """TC-CLI-P4-05: 'history train' parses train_number and timestamps."""
        args = self.parser.parse_args([
            "history", "train", "IC50",
            "--start", "2026-11-18T06:00:00Z",
            "--end", "2026-11-18T12:00:00Z",
            "--limit", "100",
            "--desc",
        ])
        self.assertEqual(args.mode, "history")
        self.assertEqual(args.history_action, "train")
        self.assertEqual(args.train_number, "IC50")
        self.assertEqual(args.start, "2026-11-18T06:00:00Z")
        self.assertEqual(args.end, "2026-11-18T12:00:00Z")
        self.assertEqual(args.limit, 100)
        self.assertTrue(args.desc)

    def test_history_punctuality_subcommand(self):
        """TC-CLI-P4-06: 'history punctuality' parses corridor and thresholds."""
        args = self.parser.parse_args([
            "history", "punctuality",
            "--corridor", "PATHE",
            "--start-date", "2026-11-01",
            "--end-date", "2026-11-18",
            "--threshold", "10",
        ])
        self.assertEqual(args.mode, "history")
        self.assertEqual(args.history_action, "punctuality")
        self.assertEqual(args.corridor, "PATHE")
        self.assertEqual(args.start_date, "2026-11-01")
        self.assertEqual(args.end_date, "2026-11-18")
        self.assertEqual(args.threshold, 10)

    def test_history_dwell_subcommand(self):
        """TC-CLI-P4-07: 'history dwell' parses train_number, speed, and min_dwell."""
        args = self.parser.parse_args([
            "history", "dwell", "1597",
            "--speed-threshold", "1.5",
            "--min-dwell", "45",
        ])
        self.assertEqual(args.mode, "history")
        self.assertEqual(args.history_action, "dwell")
        self.assertEqual(args.train_number, "1597")
        self.assertEqual(args.speed_threshold, 1.5)
        self.assertEqual(args.min_dwell, 45)

    def test_history_stats_and_sessions(self):
        """TC-CLI-P4-08: 'history stats' and 'history sessions' parse correctly."""
        args_stats = self.parser.parse_args(["history", "stats"])
        self.assertEqual(args_stats.mode, "history")
        self.assertEqual(args_stats.history_action, "stats")

        args_sess = self.parser.parse_args(["history", "sessions", "--limit", "30"])
        self.assertEqual(args_sess.mode, "history")
        self.assertEqual(args_sess.history_action, "sessions")
        self.assertEqual(args_sess.limit, 30)

    def test_history_export_subcommand(self):
        """TC-CLI-P4-09: 'history export' parses format, geometry, and output file."""
        args = self.parser.parse_args([
            "history", "export", "2232",
            "--format", "geojson",
            "--feature-type", "LineString",
            "--out", "run.geojson",
        ])
        self.assertEqual(args.mode, "history")
        self.assertEqual(args.history_action, "export")
        self.assertEqual(args.train_number, "2232")
        self.assertEqual(args.format, "geojson")
        self.assertEqual(args.feature_type, "LineString")
        self.assertEqual(args.out, "run.geojson")

    def test_record_subcommand_retention_days_and_archive_db_options(self):
        """TC-CLI-P4-14: 'record' and top-level parser accept --retention-days and --archive-db."""
        args_rec = self.parser.parse_args([
            "record",
            "--retention-days", "30",
            "--archive-db", "custom_archive.db",
        ])
        self.assertEqual(args_rec.mode, "record")
        self.assertEqual(args_rec.retention_days, 30)
        self.assertEqual(args_rec.archive_db, "custom_archive.db")

        args_top = self.parser.parse_args([
            "--record",
            "--retention-days", "14",
            "--archive-db", "top_archive.db",
        ])
        self.assertTrue(args_top.record)
        self.assertEqual(args_top.retention_days, 14)
        self.assertEqual(args_top.archive_db, "top_archive.db")

        with patch("sys.stderr", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as cm:
                self.parser.parse_args(["record", "--retention-days", "0"])
            self.assertEqual(cm.exception.code, 2)

            with self.assertRaises(SystemExit) as cm2:
                self.parser.parse_args(["record", "--retention-days", "-5"])
            self.assertEqual(cm2.exception.code, 2)

    def test_history_archive_subcommand(self):
        """TC-CLI-P4-16: 'history archive' parses --before, --retention-days, and --archive-db."""
        args = self.parser.parse_args([
            "history", "archive",
            "--before", "2026-11-01T00:00:00Z",
            "--archive-db", "archived_telemetry.db",
        ])
        self.assertEqual(args.mode, "history")
        self.assertEqual(args.history_action, "archive")
        self.assertEqual(args.before, "2026-11-01T00:00:00Z")
        self.assertEqual(args.archive_db, "archived_telemetry.db")


class TestCLIRouting(unittest.TestCase):
    """Test suite for main() routing to Phase 4 handlers."""

    @patch("railmon.cli.main.run_record_mode", return_value=0)
    def test_main_routes_to_record_mode(self, mock_rec):
        """TC-CLI-P4-10: main(['record']) invokes run_record_mode."""
        ret = main(["record", "--demo", "--db", "test_rec.db"])
        self.assertEqual(ret, 0)
        mock_rec.assert_called_once_with(
            db_path="test_rec.db",
            source=TelemetrySource.DEMO,
            deadband=DeadbandFilterMode.ENABLED,
            batch_size=50,
            flush_interval_sec=2.0,
            verbosity=OutputVerbosity.NORMAL,
            reconnect_delay=3.0,
        )

    @patch("railmon.cli.main.run_history_mode", return_value=0)
    def test_main_routes_to_history_mode(self, mock_hist):
        """TC-CLI-P4-11: main(['history', 'stats']) invokes run_history_mode."""
        ret = main(["history", "stats", "--db", "seeded.db"])
        self.assertEqual(ret, 0)
        mock_hist.assert_called_once()

    @patch("railmon.cli.main.run_tui_mode")
    def test_main_routes_to_tui_with_record(self, mock_tui):
        """TC-CLI-P4-12: main(['--tui', '--record']) passes record=True."""
        ret = main(["--tui", "--record", "--db", "tui_hist.db"])
        self.assertEqual(ret, 0)
        mock_tui.assert_called_once_with(
            source=TelemetrySource.LIVE,
            fps=15.0,
            reconnect_delay=3.0,
            recording=RecordingMode.ENABLED,
            db_path="tui_hist.db",
            deadband=DeadbandFilterMode.ENABLED,
            glyph_mode=GlyphMode.AUTO,
        )

    @patch("railmon.cli.main.run_plain_stream_mode")
    def test_main_routes_to_stream_with_record(self, mock_stream):
        """TC-CLI-P4-13: main(['--record']) passes record=True to stream."""
        ret = main(["--record", "--db", "stream_rec.db"])
        self.assertEqual(ret, 0)
        mock_stream.assert_called_once_with(
            source=TelemetrySource.LIVE,
            reconnect_delay=3.0,
            recording=RecordingMode.ENABLED,
            db_path="stream_rec.db",
            deadband=DeadbandFilterMode.ENABLED,
        )

    @patch("railmon.cli.main.run_record_mode", return_value=0)
    def test_main_passes_retention_days_and_archive_path_to_run_record_mode(self, mock_rec):
        """TC-CLI-P4-15: main(['record', '--retention-days', '30', '--archive-db', 'arch.db']) forwards archival options."""
        ret = main([
            "record",
            "--demo",
            "--db", "hot.db",
            "--retention-days", "30",
            "--archive-db", "arch.db",
        ])
        self.assertEqual(ret, 0)
        mock_rec.assert_called_once_with(
            db_path="hot.db",
            source=TelemetrySource.DEMO,
            deadband=DeadbandFilterMode.ENABLED,
            batch_size=50,
            flush_interval_sec=2.0,
            verbosity=OutputVerbosity.NORMAL,
            reconnect_delay=3.0,
            retention_days=30,
            archive_path="arch.db",
        )


class TestSignalHandlingAndDaemonShutdown(unittest.TestCase):
    """Test suite for P0-3 signal handling (SIGINT, SIGTERM, SIGHUP) and WAL teardown."""

    def test_install_signal_handlers_traps_sigterm_and_restores(self):
        """install_signal_handlers must trap SIGINT and SIGTERM, set stop_event, and restore handlers."""
        import signal
        import train_tracker

        self.assertTrue(hasattr(train_tracker, "install_signal_handlers"))
        orig_sigint = signal.getsignal(signal.SIGINT)
        orig_sigterm = signal.getsignal(signal.SIGTERM)

        with train_tracker.install_signal_handlers() as stop_event:
            self.assertFalse(stop_event.is_set())
            active_handler = signal.getsignal(signal.SIGTERM)
            self.assertNotEqual(active_handler, orig_sigterm)
            # Trigger the registered SIGTERM handler directly
            active_handler(signal.SIGTERM, None)
            self.assertTrue(stop_event.is_set())

        self.assertEqual(signal.getsignal(signal.SIGINT), orig_sigint)
        self.assertEqual(signal.getsignal(signal.SIGTERM), orig_sigterm)

    def test_run_record_mode_graceful_shutdown_on_sigterm(self):
        """run_record_mode must exit cleanly on SIGTERM, drain pending queue, finalize session, and truncate WAL."""
        import shutil
        import signal
        import threading
        from storage.db import Database
        from storage.recorder import TelemetryRecorder
        from train_tracker import run_record_mode

        shm_dir = "/dev/shm" if os.path.exists("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
        temp_dir = tempfile.mkdtemp(dir=shm_dir)
        db_path = os.path.join(temp_dir, "sigterm_rec.db")
        try:
            orig_enqueue = TelemetryRecorder.enqueue_batch
            stop_event = threading.Event()

            def signal_after_enqueue(rec_self, batch):
                count = orig_enqueue(rec_self, batch)
                handler = signal.getsignal(signal.SIGTERM)
                if callable(handler):
                    try:
                        handler(signal.SIGTERM, None)
                    except Exception:
                        pass
                stop_event.set()
                return count

            with patch.object(TelemetryRecorder, "enqueue_batch", side_effect=signal_after_enqueue, autospec=True):
                with patch("sys.stdout", new_callable=io.StringIO):
                    rc = run_record_mode(
                        db_path=db_path,
                        demo=True,
                        enable_deadband=False,
                        batch_size=500,  # Large batch size so only shutdown drain flushes
                        flush_interval_sec=30.0,
                        quiet=True,
                        stop_event=stop_event,
                    )

            self.assertEqual(rc, 0)

            db = Database(db_path, auto_migrate=False)
            try:
                with db.connection() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT COUNT(*) AS cnt FROM telemetry_history")
                    total_rows = cur.fetchone()["cnt"]
                    self.assertGreater(total_rows, 0)

                    cur.execute("SELECT ended_at, total_records_written FROM recording_sessions ORDER BY session_id DESC LIMIT 1")
                    sess = cur.fetchone()
                    self.assertIsNotNone(sess)
                    self.assertIsNotNone(sess["ended_at"])
                    self.assertEqual(sess["total_records_written"], total_rows)
            finally:
                db.close()

            wal_path = f"{db_path}-wal"
            if os.path.exists(wal_path):
                self.assertEqual(os.path.getsize(wal_path), 0)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_run_record_mode_shutdown_summary_reports_total_suppressed_count(self):
        """TC-REC-01: run_record_mode prints integer deadband total_suppressed from float stats."""
        import shutil
        import threading
        from storage.recorder import TelemetryRecorder
        from train_tracker import run_record_mode

        temp_dir = tempfile.mkdtemp()
        db_path = os.path.join(temp_dir, "deadband_summary.db")
        try:
            stop_event = threading.Event()
            stop_event.set()
            fake_stats = {
                "total_records_written": 120,
                "filter": {
                    "total_inspected": 162.0,
                    "total_admitted": 120.0,
                    "total_suppressed": 42.0,
                    "total_evicted": 0.0,
                    "suppression_ratio_pct": 25.93,
                    "tracked_trains": 5.0,
                },
            }
            stdout_buf = io.StringIO()
            with patch.object(TelemetryRecorder, "get_stats", return_value=fake_stats):
                with patch("sys.stdout", stdout_buf):
                    rc = run_record_mode(
                        db_path=db_path,
                        demo=True,
                        enable_deadband=True,
                        quiet=True,
                        stop_event=stop_event,
                    )

            self.assertEqual(rc, 0)
            output = stdout_buf.getvalue()
            self.assertIn("Positions Filtered (Deadband): 42 (25.9% compression ratio)", output)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_run_plain_stream_mode_graceful_shutdown_on_sigterm(self):
        """run_plain_stream_mode must exit cleanly on SIGTERM and finalize background recorder."""
        import shutil
        import signal
        import threading
        from storage.db import Database
        from storage.recorder import TelemetryRecorder
        from train_tracker import run_plain_stream_mode

        shm_dir = "/dev/shm" if os.path.exists("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
        temp_dir = tempfile.mkdtemp(dir=shm_dir)
        db_path = os.path.join(temp_dir, "sigterm_stream.db")
        try:
            orig_enqueue = TelemetryRecorder.enqueue_batch
            stop_event = threading.Event()

            def signal_after_enqueue(rec_self, batch):
                count = orig_enqueue(rec_self, batch)
                handler = signal.getsignal(signal.SIGTERM)
                if callable(handler):
                    try:
                        handler(signal.SIGTERM, None)
                    except Exception:
                        pass
                stop_event.set()
                return count

            with patch.object(TelemetryRecorder, "enqueue_batch", side_effect=signal_after_enqueue, autospec=True):
                with patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:
                    run_plain_stream_mode(
                        demo=True,
                        record=True,
                        db_path=db_path,
                        enable_deadband=False,
                        stop_event=stop_event,
                    )
                    output = mock_stdout.getvalue()

            self.assertIn("Monitoring stopped.", output)

            db = Database(db_path, auto_migrate=False)
            try:
                with db.connection() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT ended_at, total_records_written FROM recording_sessions ORDER BY session_id DESC LIMIT 1")
                    sess = cur.fetchone()
                    self.assertIsNotNone(sess)
                    self.assertIsNotNone(sess["ended_at"])
                    self.assertGreater(sess["total_records_written"], 0)
            finally:
                db.close()
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


class TestCLIFormatters(unittest.TestCase):
    """Test suite for CLI terminal output formatting."""

    def test_format_file_size(self):
        """TC-FMT-01: format_file_size handles B, KB, MB, GB."""
        self.assertEqual(format_file_size(500), "500 B")
        self.assertEqual(format_file_size(2048), "2.00 KB")
        self.assertEqual(format_file_size(1048576 * 5), "5.00 MB")
        self.assertEqual(format_file_size(1073741824 * 3), "3.00 GB")

    def test_format_trips_table(self):
        """TC-FMT-02: format_trips_table renders header and rows."""
        trips = [
            TripSummary(
                train_number="IC50",
                service_date="2026-11-18",
                first_seen="2026-11-18T06:22:10Z",
                last_seen="2026-11-18T10:35:40Z",
                total_points=1420,
                max_delay_min=12,
                avg_delay_min=4.2,
                max_speed_kmh=158.4,
                avg_speed_kmh=112.0,
                corridor="Ath-Thess-Ath",
            )
        ]
        out = format_trips_table(trips, date="2026-11-18", corridor="All")
        self.assertIn("Recorded Trips for 2026-11-18", out)
        self.assertIn("IC50", out)
        self.assertIn("Ath-Thess-Ath", out)
        self.assertIn("1,420", out.replace("1420", "1,420"))

        empty_out = format_trips_table([], date="2026-11-18")
        self.assertIn("No matching trips found", empty_out)

    def test_format_train_history_table(self):
        """TC-FMT-03: format_train_history_table renders trajectory breadcrumbs."""
        rows = [
            TelemetryHistoryRow(
                train_number="1597",
                recorded_at="2026-11-18T08:15:00Z",
                lat=38.0450,
                lng=23.7210,
                speed=112.5,
                course=352.0,
                delay_min=2,
                status="Κανονική",
                chainage_m=18400,
                next_station="SKG Main",
            )
        ]
        out = format_train_history_table(rows, train_number="1597")
        self.assertIn("Telemetry History for Train 1597", out)
        self.assertIn("38.0450", out)
        self.assertIn("112.5 km/h", out)
        self.assertIn("Κανονική", out)
        self.assertIn("18,400 m", out)

        empty_out = format_train_history_table([], train_number="1597")
        self.assertIn("No historical telemetry points found", empty_out)

    def test_format_punctuality_table(self):
        """TC-FMT-04: format_punctuality_table renders compliance and delay stats."""
        punc = [
            CorridorPunctualitySummary(
                corridor="Ath-Thess-Ath",
                total_trips=18,
                total_observations=22450,
                avg_delay_min=5.4,
                max_delay_min=42,
                on_time_count=15,
                delayed_count=3,
                severe_delay_count=1,
                punctuality_rate_pct=83.3,
            )
        ]
        out = format_punctuality_table(punc, threshold_min=5)
        self.assertIn("Corridor Punctuality Report", out)
        self.assertIn("Ath-Thess-Ath", out)
        self.assertIn("83.3%", out)
        self.assertIn("Network Average Punctuality: 83.30%", out)

        empty_out = format_punctuality_table([])
        self.assertIn("No corridor punctuality data available", empty_out)

    def test_format_dwell_table(self):
        """TC-FMT-05: format_dwell_table renders stops and dwell intervals."""
        dwells = [
            StationDwellRecord(
                train_number="IC50",
                station_name="Larissa",
                arrival_time="2026-11-18T08:02:40Z",
                departure_time="2026-11-18T08:08:15Z",
                dwell_seconds=335,
                arrival_delay_min=3,
                departure_delay_min=5,
            )
        ]
        out = format_dwell_table(dwells, train_number="IC50")
        self.assertIn("Station Dwell Profile for Train IC50", out)
        self.assertIn("Larissa", out)
        self.assertIn("5m 35s", out)
        self.assertIn("+3m", out)
        self.assertIn("+5m", out)

        empty_out = format_dwell_table([], train_number="IC50")
        self.assertIn("No station stops or dwell events detected", empty_out)

    def test_format_stats_table(self):
        """TC-FMT-06: format_stats_table renders database diagnostics."""
        stats = DatabaseStats(
            total_telemetry_rows=124590,
            total_trains=48,
            total_trips=162,
            total_sessions=12,
            file_size_bytes=14979661,
            earliest_record="2026-11-15T08:00:12Z",
            latest_record="2026-11-18T21:30:45Z",
            wal_mode_enabled=True,
        )
        out = format_stats_table(stats, db_path="railway_history.db")
        self.assertIn("SQLite Telemetry Storage Summary", out)
        self.assertIn("WAL (Write-Ahead Logging)", out)
        self.assertIn("124,590", out)
        self.assertIn("14.29 MB", out)

    def test_format_sessions_table(self):
        """TC-FMT-07: format_sessions_table renders audit records."""
        sessions = [
            RecordingSessionDB(
                session_id=1,
                started_at="2026-11-18T20:00:00Z",
                ended_at="2026-11-18T21:00:00Z",
                mode="live",
                total_records_written=5420,
                client_version="1.0.0",
            )
        ]
        out = format_sessions_table(sessions)
        self.assertIn("Audit Recording Sessions", out)
        self.assertIn("5,420", out)
        self.assertIn("live", out)

        empty_out = format_sessions_table([])
        self.assertIn("No audit recording sessions found", empty_out)


class TestHistoryTripsExecution(unittest.TestCase):
    """End-to-end CLI execution tests for 'railmon history trips' against SQLite."""

    def setUp(self):
        from storage.db import Database

        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "history_trips.db")
        db = Database(self.db_path)
        try:
            with db.connection() as conn:
                conn.executemany(
                    """
                    INSERT INTO trains (
                        train_number, train_type, service_type, first_observed_at, last_observed_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        ("IC50", "Intercity", "intercity", "2026-11-20T07:00:00Z", "2026-11-20T11:30:00Z"),
                        ("1597", "Regional", "regional", "2026-11-21T08:00:00Z", "2026-11-21T09:15:00Z"),
                    ],
                )
                conn.executemany(
                    """
                    INSERT INTO scheduled_trips (
                        schedule_id, train_number, origin, destination, corridor, service_date
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        ("SCHED_50", "IC50", "Athens", "Thessaloniki", "PATHE", "2026-11-20"),
                        ("SCHED_1597", "1597", "Athens", "Chalkida", "ATH-HAL", "2026-11-21"),
                    ],
                )
                conn.executemany(
                    """
                    INSERT INTO telemetry_history (
                        train_number, schedule_id, recorded_at, lat, lng, speed, course, delay_min, corridor
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        ("IC50", "SCHED_50", "2026-11-20T08:00:00Z", 39.638, 22.422, 140.0, 0.0, 4, "PATHE"),
                        ("IC50", "SCHED_50", "2026-11-20T08:15:00Z", 39.850, 22.500, 152.0, 0.0, 6, "PATHE"),
                        ("1597", "SCHED_1597", "2026-11-21T08:10:00Z", 38.300, 23.600, 95.0, 0.0, 1, "ATH-HAL"),
                    ],
                )
                conn.commit()
        finally:
            db.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_history_trips_unfiltered_and_filtered(self):
        """TC-CLI-HIST-TRIPS-01: run_history_mode executes 'history trips' with date/corridor/limit filters."""
        from contextlib import redirect_stdout
        from train_tracker import run_history_mode

        parser = build_parser()

        # 1. Unfiltered
        args_all = parser.parse_args(["history", "--db", self.db_path, "trips"])
        buf_all = io.StringIO()
        with redirect_stdout(buf_all):
            rc_all = run_history_mode(args_all)
        self.assertEqual(rc_all, 0)
        out_all = buf_all.getvalue()
        self.assertIn("IC50", out_all)
        self.assertIn("1597", out_all)

        # 2. Filtered by --date, --corridor, --limit
        args_filt = parser.parse_args(
            [
                "history",
                "--db",
                self.db_path,
                "trips",
                "--date",
                "2026-11-20",
                "--corridor",
                "PATHE",
                "--limit",
                "5",
            ]
        )
        buf_filt = io.StringIO()
        with redirect_stdout(buf_filt):
            rc_filt = run_history_mode(args_filt)
        self.assertEqual(rc_filt, 0)
        out_filt = buf_filt.getvalue()
        self.assertIn("IC50", out_filt)
        self.assertIn("2026-11-20", out_filt)
        self.assertNotIn("1597", out_filt)


if __name__ == "__main__":
    unittest.main()
