"""Core CLI commands: TUI, plain stream, record, and history (Layer 4)."""

import argparse
from datetime import datetime, timezone
import json
import logging
import os
import sys
import threading
import time
from typing import Any, Dict, Generator, List, Optional, Tuple

from railmon.domain import (
    DeadbandFilterMode,
    GlyphMode,
    OutputVerbosity,
    RailwayAPIError,
    RecordingMode,
    TelemetrySource,
    TrainPosition,
    install_signal_handlers,
)
from railmon.ingestion import BASE_URL, RailwayGovClient

logger = logging.getLogger("railmon.train_tracker")

def is_tty_supported() -> bool:
    """Validate whether stdout supports interactive full-screen curses rendering.

    Returns:
        bool: True if sys.stdout is an interactive terminal with an active TTY;
              False if redirected to a pipe, regular file, or null device.
    """
    return bool(hasattr(sys.stdout, "isatty") and sys.stdout.isatty())


def _normalize_mode_enums(
    source: Any,
    recording: Any = RecordingMode.DISABLED,
    deadband: Any = DeadbandFilterMode.ENABLED,
    glyph_mode: Any = GlyphMode.AUTO,
    verbosity: Any = OutputVerbosity.NORMAL,
    *,
    demo: Optional[bool] = None,
    record: Optional[bool] = None,
    enable_deadband: Optional[bool] = None,
    ascii_mode: Optional[bool] = None,
    quiet: Optional[bool] = None,
) -> Tuple[TelemetrySource, RecordingMode, DeadbandFilterMode, GlyphMode, OutputVerbosity]:
    """Normalize enum arguments and legacy boolean compatibility flags."""
    if demo is not None or isinstance(source, bool):
        flag = demo if demo is not None else bool(source)
        norm_source = TelemetrySource.DEMO if flag else TelemetrySource.LIVE
    else:
        norm_source = source

    if record is not None or isinstance(recording, bool):
        flag = record if record is not None else bool(recording)
        norm_rec = RecordingMode.ENABLED if flag else RecordingMode.DISABLED
    else:
        norm_rec = recording

    if enable_deadband is not None or isinstance(deadband, bool):
        flag = enable_deadband if enable_deadband is not None else bool(deadband)
        norm_db = DeadbandFilterMode.ENABLED if flag else DeadbandFilterMode.DISABLED
    else:
        norm_db = deadband

    if ascii_mode is not None or isinstance(glyph_mode, bool):
        flag = ascii_mode if ascii_mode is not None else bool(glyph_mode)
        norm_glyph = GlyphMode.ASCII if flag else GlyphMode.UTF8
    else:
        norm_glyph = glyph_mode

    if quiet is not None or isinstance(verbosity, bool):
        flag = quiet if quiet is not None else bool(verbosity)
        norm_verb = OutputVerbosity.QUIET if flag else OutputVerbosity.NORMAL
    else:
        norm_verb = verbosity

    return norm_source, norm_rec, norm_db, norm_glyph, norm_verb


def _start_optional_recorder(
    recording: RecordingMode,
    db_path: str,
    source: TelemetrySource,
    deadband: DeadbandFilterMode,
    retention_days: Optional[int],
    archive_path: Optional[str],
) -> Tuple[Optional[Any], Optional[Any]]:
    """Initialize and start SQLite Database and TelemetryRecorder when recording is enabled."""
    if recording != RecordingMode.ENABLED:
        return None, None

    from railmon.storage.db import Database
    from railmon.storage.recorder import RecorderConfig, TelemetryRecorder

    db = Database(db_path)
    db.init_schema()
    recorder = TelemetryRecorder(
        db,
        RecorderConfig(
            mode="demo" if source == TelemetrySource.DEMO else "live",
            enable_deadband=(deadband == DeadbandFilterMode.ENABLED),
            retention_days=retention_days,
            archive_path=archive_path,
        ),
    )
    recorder.start()
    return db, recorder


def _format_plain_train_line(t: TrainPosition) -> str:
    """Format a single TrainPosition row for plain-text CLI stream output."""
    route = (
        f"{t.origin or '—'} -> {t.destination or '—'}"
        if (t.origin or t.destination)
        else (t.corridor or "Shunting/Yard")
    )
    delay_str = (
        f"+{t.delay}m"
        if t.delay > 0
        else (f"{t.delay}m" if t.delay < 0 else "On-time")
    )
    return (
        f"{t.train_number:<8} "
        f"{(t.service_type or t.train_type or 'N/A')[:11]:<12} "
        f"{route[:30]:<32} "
        f"{t.speed:>5.1f} km/h "
        f"{delay_str:<8} "
        f"({t.lat:.4f}, {t.lng:.4f})"
    )


def _build_tui_worker(
    source: TelemetrySource,
    store: Any,
    db_path: str,
    reconnect_delay: float,
    recorder: Optional[Any],
    replay_speed: float = 1.0,
) -> Any:
    """Instantiate the appropriate background ingestion or DVR replay worker for run_tui_mode."""
    from railmon.tui.mock_engine import MockTelemetryEngine
    from railmon.ingestion.workers import ReplayWorker, StreamWorker

    if source == TelemetrySource.REPLAY:
        return ReplayWorker(
            store=store,
            db_path=db_path,
            speed_multiplier=replay_speed,
        )
    if source == TelemetrySource.DEMO:
        return StreamWorker(store=store, mock_engine=MockTelemetryEngine(), recorder=recorder)
    return StreamWorker(
        store=store,
        client=RailwayGovClient(),
        base_backoff_sec=reconnect_delay,
        recorder=recorder,
    )


def run_tui_mode(
    source: TelemetrySource = TelemetrySource.LIVE,
    fps: float = 15.0,
    reconnect_delay: float = 3.0,
    recording: RecordingMode = RecordingMode.DISABLED,
    db_path: str = "railway_history.db",
    deadband: DeadbandFilterMode = DeadbandFilterMode.ENABLED,
    retention_days: Optional[int] = None,
    archive_path: Optional[str] = None,
    glyph_mode: GlyphMode = GlyphMode.AUTO,
    replay_speed: float = 1.0,
    theme: Optional[str] = None,
    # Backward compatibility shims:
    demo: Optional[bool] = None,
    record: Optional[bool] = None,
    enable_deadband: Optional[bool] = None,
    ascii_mode: Optional[bool] = None,
) -> None:
    """Launch the interactive curses terminal map application.

    If standard output is not a TTY or curses initialization fails (e.g. missing
    terminfo database, container environment, or missing windows-curses), automatically
    falls back to plain-text streaming mode.
    """
    source, recording, deadband, glyph_mode, _ = _normalize_mode_enums(
        source,
        recording,
        deadband,
        glyph_mode,
        demo=demo,
        record=record,
        enable_deadband=enable_deadband,
        ascii_mode=ascii_mode,
    )
    if source == TelemetrySource.REPLAY:
        recording = RecordingMode.DISABLED

    if not is_tty_supported():
        logger.warning(
            "Terminal environment does not support curses (sys.stdout is not a TTY). Falling back to headless mode."
        )
        print(
            "[WARN] Standard output is not a TTY. Falling back to plain-text stream mode.",
            file=sys.stderr,
        )
        run_plain_stream_mode(
            source=source,
            reconnect_delay=reconnect_delay,
            recording=recording,
            db_path=db_path,
            deadband=deadband,
            retention_days=retention_days,
            archive_path=archive_path,
        )
        return

    try:
        import curses
        from railmon.tui.app import run_tui
        from railmon.tui.canvas import is_utf8_supported
        from railmon.tui.mock_engine import load_stations, load_tracks
        from railmon.store import TrainStateStore
    except (ImportError, ModuleNotFoundError) as err:
        err_name = getattr(err, "name", None)
        is_curses_missing = err_name in ("curses", "_curses") or "curses" in str(err).lower()
        if is_curses_missing:
            if sys.platform == "win32":
                dep_label = "'windows-curses' on Windows"
                install_hint = "run: pip install windows-curses"
            else:
                dep_label = "Python 'curses' (_curses)"
                install_hint = "install your system python3-curses / ncurses package"
            logger.warning(
                "Curses runtime is unavailable (%s). Falling back to headless mode.",
                err,
            )
            print(
                f"\n[WARN] The interactive terminal dashboard (--tui) requires {dep_label}.\n"
                f"Falling back to plain-text stream mode. To enable TUI, {install_hint}\n",
                file=sys.stderr,
            )
            run_plain_stream_mode(
                source=source,
                reconnect_delay=reconnect_delay,
                recording=recording,
                db_path=db_path,
                deadband=deadband,
                retention_days=retention_days,
                archive_path=archive_path,
            )
            return
        raise

    db, recorder = _start_optional_recorder(
        recording, db_path, source, deadband, retention_days, archive_path
    )

    # 1. Initialize thread-safe state store
    store = TrainStateStore()
    if recording == RecordingMode.ENABLED:
        store.set_recording_status(True, db_path)

    # 2. Load static rail infrastructure
    stations = list(load_stations().values())
    tracks = list(load_tracks().values())

    # 3. Configure ingestion or DVR replay worker
    worker = _build_tui_worker(
        source=source,
        store=store,
        db_path=db_path,
        reconnect_delay=reconnect_delay,
        recorder=recorder,
        replay_speed=replay_speed,
    )

    # 4. Start background ingestion thread
    worker.start()

    # 5. Resolve ASCII fallback mode and initial color theme
    initial_theme = None
    theme_name = theme if theme is not None else os.environ.get("RAILMON_THEME")
    if theme_name:
        from railmon.tui.theme import parse_theme_name
        initial_theme = parse_theme_name(theme_name)

    use_ascii = (
        True
        if glyph_mode == GlyphMode.ASCII
        else (False if glyph_mode == GlyphMode.UTF8 else not is_utf8_supported(sys.stdout))
    )
    if use_ascii:
        logger.info("Non-UTF-8 environment or --ascii specified; enabling 7-bit ASCII fallback matrix.")

    # 6. Execute curses event loop with terminal protection and fallback
    fallback_needed = False
    curses_error_cls = getattr(curses, "error", Exception)
    with install_signal_handlers() as stop_event:
        try:
            run_tui(
                store=store,
                worker=worker,
                stations=stations,
                tracks=tracks,
                target_fps=fps,
                stop_event=stop_event,
                ascii_mode=use_ascii,
                initial_theme=initial_theme,
            )
        except curses_error_cls as exc:
            logger.warning(
                "Terminal environment does not support curses (%s). Falling back to headless mode.",
                exc,
            )
            print(
                f"\n[WARN] Terminal environment does not support curses ({exc}). Falling back to plain-text stream mode.\n",
                file=sys.stderr,
            )
            fallback_needed = True
        finally:
            stop_event.set()
            worker.stop()
            if recorder:
                recorder.stop()
            if db:
                db.close()

    if fallback_needed:
        run_plain_stream_mode(
            source=source,
            reconnect_delay=reconnect_delay,
            recording=recording,
            db_path=db_path,
            deadband=deadband,
            retention_days=retention_days,
            archive_path=archive_path,
        )


def _iter_replay_plain_batches(db_path: str) -> Generator[List[TrainPosition], None, None]:
    """Yield chronological batches of recorded TrainPositions from SQLite for headless replay."""
    from railmon.storage.db import Database
    from railmon.storage.repository import HistoricalRepository

    if not os.path.exists(db_path):
        return
    db = Database(db_path, auto_migrate=False)
    try:
        repo = HistoricalRepository(db)
        bounds = repo.get_replay_bounds()
        if bounds is None:
            return
        observations = repo.get_replay_observations(
            bounds.min_recorded_at,
            bounds.max_recorded_at,
            include_start=True,
        )
        by_ts: Dict[str, List[TrainPosition]] = {}
        for obs in observations:
            by_ts.setdefault(obs.recorded_at, []).append(obs.position)
        for batch in by_ts.values():
            yield batch
    finally:
        db.close()


def _resolve_plain_stream_source(
    source: TelemetrySource,
    db_path: str,
    reconnect_delay: float,
    stop_event: threading.Event,
) -> Tuple[Generator[List[TrainPosition], None, None], str]:
    """Resolve the generator and display label for run_plain_stream_mode."""
    if source == TelemetrySource.REPLAY:
        return _iter_replay_plain_batches(db_path), f"SQLite Historical Replay ({db_path})"
    if source == TelemetrySource.DEMO:
        from railmon.tui.mock_engine import MockTelemetryEngine

        stream = MockTelemetryEngine().stream_positions(interval_sec=1.0, stop_event=stop_event)
        return stream, "Offline Mock Simulation"
    stream = RailwayGovClient().stream_train_positions(
        reconnect_delay=reconnect_delay,
        stop_event=stop_event,
    )
    return stream, "Live SSE Stream (/api/train-stream)"


def run_plain_stream_mode(
    source: TelemetrySource = TelemetrySource.LIVE,
    reconnect_delay: float = 3.0,
    recording: RecordingMode = RecordingMode.DISABLED,
    db_path: str = "railway_history.db",
    deadband: DeadbandFilterMode = DeadbandFilterMode.ENABLED,
    retention_days: Optional[int] = None,
    archive_path: Optional[str] = None,
    stop_event: Optional[threading.Event] = None,
    # Backward compatibility shims:
    demo: Optional[bool] = None,
    record: Optional[bool] = None,
    enable_deadband: Optional[bool] = None,
) -> None:
    """Stream train positions to stdout in formatted tabular text."""
    source, recording, deadband, _, _ = _normalize_mode_enums(
        source,
        recording,
        deadband,
        demo=demo,
        record=record,
        enable_deadband=enable_deadband,
    )
    if source == TelemetrySource.REPLAY:
        recording = RecordingMode.DISABLED

    with install_signal_handlers(stop_event) as stop_event:
        db, recorder = _start_optional_recorder(
            recording, db_path, source, deadband, retention_days, archive_path
        )
        stream, source_label = _resolve_plain_stream_source(
            source, db_path, reconnect_delay, stop_event
        )

        rec_label = f" | SQLite Recording: {db_path}" if recording == RecordingMode.ENABLED else ""
        print("=" * 70)
        print("  railway.gov.gr Live Train Tracker - CLI Monitor")
        print(f"  Source: {source_label}{rec_label}")
        print("=" * 70)
        print("Press Ctrl+C to stop.\n", flush=True)

        try:
            for batch in stream:
                if stop_event.is_set():
                    break
                if recorder:
                    recorder.enqueue_batch(batch)
                if stop_event.is_set():
                    break

                print(f"\n[{time.strftime('%H:%M:%S')}] Live Trains on Network: {len(batch)}")
                print(
                    f"{'Train':<8} {'Type':<12} {'Route':<32} {'Speed':<10} {'Delay':<8} {'Position (Lat, Lng)':<22}"
                )
                print("-" * 95)

                for t in batch:
                    print(_format_plain_train_line(t))
                sys.stdout.flush()
                if stop_event.wait(timeout=1.0):
                    break
            print("\nMonitoring stopped.")
        except KeyboardInterrupt:
            print("\nMonitoring stopped.")
        except BrokenPipeError:
            pass
        finally:
            if recorder:
                recorder.stop()
            if db:
                db.close()


def _safe_file_size(path: str) -> int:
    """Return file size in bytes or 0 on OSError."""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def run_record_mode(
    db_path: str = "railway_history.db",
    source: TelemetrySource = TelemetrySource.LIVE,
    deadband: DeadbandFilterMode = DeadbandFilterMode.ENABLED,
    batch_size: int = 50,
    flush_interval_sec: float = 2.0,
    verbosity: OutputVerbosity = OutputVerbosity.NORMAL,
    reconnect_delay: float = 3.0,
    retention_days: Optional[int] = None,
    archive_path: Optional[str] = None,
    stop_event: Optional[threading.Event] = None,
    # Backward compatibility shims:
    demo: Optional[bool] = None,
    enable_deadband: Optional[bool] = None,
    quiet: Optional[bool] = None,
) -> int:
    """Execute dedicated headless recording daemon with terminal metrics display."""
    source, _, deadband, _, verbosity = _normalize_mode_enums(
        source,
        deadband=deadband,
        verbosity=verbosity,
        demo=demo,
        enable_deadband=enable_deadband,
        quiet=quiet,
    )

    from railmon.cli.formatters.tables import format_file_size
    from railmon.storage.db import Database
    from railmon.storage.recorder import RecorderConfig, TelemetryRecorder

    with install_signal_handlers(stop_event) as stop_event:
        db = Database(db_path)
        db.init_schema()

        config = RecorderConfig(
            batch_size=batch_size,
            flush_interval_sec=flush_interval_sec,
            enable_deadband=(deadband == DeadbandFilterMode.ENABLED),
            mode="demo" if source == TelemetrySource.DEMO else "live",
            retention_days=retention_days,
            archive_path=archive_path,
        )
        recorder = TelemetryRecorder(db, config)
        recorder.start()

        source_label = "Offline Mock Simulation" if source == TelemetrySource.DEMO else "Live SSE Stream (/api/train-stream)"
        deadband_label = "ENABLED (distance >= 15m, delay delta >= 1m)" if deadband == DeadbandFilterMode.ENABLED else "DISABLED (recording all raw coordinates)"

        print("=" * 70)
        print("  railmon - Hellenic Railways Telemetry Ingestion Daemon")
        print(f"  Source: {source_label}")
        print(f"  Database: {db_path} (WAL mode)")
        print(f"  Deadband Compression: {deadband_label}")
        print("=" * 70)
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{now_str}] Session #{recorder.session_id} initialized. Recording started. Press Ctrl+C to stop.\n")

        if verbosity == OutputVerbosity.NORMAL:
            print(f"  {'Timestamp':<11} | {'Trains':>6} | {'Batch Rows':>10} | {'Total Stored':>12} | {'Compressed':>10} | {'DB Size':>9}")
            print("-" * 75)

        start_time = time.time()
        last_stat_time = time.time()

        try:
            if source == TelemetrySource.DEMO:
                from railmon.tui.mock_engine import MockTelemetryEngine

                stream = MockTelemetryEngine().stream_positions(interval_sec=1.0, stop_event=stop_event)
            else:
                stream = RailwayGovClient().stream_train_positions(
                    reconnect_delay=reconnect_delay,
                    stop_event=stop_event,
                )

            for batch in stream:
                if stop_event.is_set() or recorder.disk_full_tripped:
                    stop_event.set()
                    break
                recorder.enqueue_batch(batch)
                if stop_event.is_set() or recorder.disk_full_tripped:
                    stop_event.set()
                    break

                now = time.time()
                if verbosity == OutputVerbosity.NORMAL and (now - last_stat_time) >= 5.0:
                    stats = recorder.get_stats()
                    filter_stats = stats.get("filter") or {}
                    ratio = filter_stats.get("suppression_ratio_pct", 0.0)
                    db_size = _safe_file_size(db_path)
                    ts_str = time.strftime("%H:%M:%S")
                    print(
                        f" {ts_str:<11} | {len(batch):>6} | {len(batch):>10} | "
                        f"{stats.get('total_records_written', 0):>12} | {ratio:>9.1f}% | {format_file_size(db_size):>9}"
                    )
                    sys.stdout.flush()
                    last_stat_time = now

        except KeyboardInterrupt:
            pass
        finally:
            print(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] Shutting down recorder... draining queue and flushing buffer...")
            recorder.stop(timeout_sec=5.0)
            db.close()
            duration = time.time() - start_time
            stats = recorder.get_stats()
            filter_stats = stats.get("filter") or {}
            raw_suppressed = filter_stats.get("total_suppressed", 0)
            suppressed = int(raw_suppressed) if isinstance(raw_suppressed, (int, float)) and not isinstance(raw_suppressed, bool) else 0
            ratio = filter_stats.get("suppression_ratio_pct", 0.0)
            db_size = _safe_file_size(db_path)

            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Session #{recorder.session_id} finalized.")
            print(f"  - Duration: {duration:.1f}s")
            print(f"  - Total Telemetry Rows Stored: {stats.get('total_records_written', 0):,d}")
            if deadband == DeadbandFilterMode.ENABLED:
                print(f"  - Positions Filtered (Deadband): {suppressed:,d} ({ratio:.1f}% compression ratio)")
            print(f"  - Final Database File Size: {format_file_size(db_size)}")

    return 0


def _handle_history_segments_action(repo: Any, args: argparse.Namespace) -> None:
    """Helper to dispatch 'railmon history segments' command."""
    from datetime import datetime, timedelta, timezone
    from railmon.cli.formatters.tables import format_segment_transit_table

    start_date = getattr(args, "start_date", None)
    days = getattr(args, "days", None)
    if days and not start_date:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        start_date = cutoff.strftime("%Y-%m-%d")

    train_type_arg = getattr(args, "type", "all")
    type_filter = train_type_arg if train_type_arg != "all" else None

    report = repo.get_segment_transit_times(
        corridor=getattr(args, "corridor", None),
        from_station=getattr(args, "from_station", None),
        to_station=getattr(args, "to_station", None),
        train_type=type_filter,
        start_date=start_date,
        end_date=getattr(args, "end_date", None),
        min_trips=getattr(args, "min_trips", 3),
        limit=getattr(args, "limit", 25),
    )

    if getattr(args, "json", False):
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        use_ascii = getattr(args, "ascii", False)
        print(format_segment_transit_table(report, use_ascii=use_ascii))


def _handle_history_bottlenecks_action(repo: Any, args: argparse.Namespace) -> None:
    """Helper to dispatch 'railmon history bottlenecks' command."""
    from datetime import datetime, timedelta, timezone
    from railmon.cli.formatters.tables import format_bottlenecks_table

    start_date = getattr(args, "start_date", None)
    days = getattr(args, "days", None)
    if days and not start_date:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        start_date = cutoff.strftime("%Y-%m-%d")

    train_type_arg = getattr(args, "type", "all")
    type_filter = train_type_arg if train_type_arg != "all" else None

    report = repo.get_corridor_bottlenecks(
        corridor=getattr(args, "corridor", None),
        start_date=start_date,
        end_date=getattr(args, "end_date", None),
        train_type=type_filter,
        min_trips=getattr(args, "min_trips", 3),
        limit=getattr(args, "limit", 15),
    )

    if getattr(args, "json", False):
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        use_ascii = getattr(args, "ascii", False)
        print(format_bottlenecks_table(report, use_ascii=use_ascii))


def run_history_mode(args: argparse.Namespace) -> int:
    """Query, inspect, and export historical telemetry from SQLite.

    Args:
        args: Parsed command-line arguments for 'history' subcommand.

    Returns:
        Exit code (0 on success).
    """
    from railmon.cli.formatters.tables import (
        format_dwell_table,
        format_punctuality_table,
        format_sessions_table,
        format_stats_table,
        format_train_history_table,
        format_trips_table,
    )
    from railmon.storage.db import Database
    from railmon.storage.repository import HistoricalRepository, validate_export_path

    db_path = getattr(args, "db", "railway_history.db")
    if not os.path.exists(db_path):
        print(
            f"[Error] SQLite database file '{db_path}' not found.\n"
            f"Record telemetry first with:\n"
            f"    railmon record\n"
            f"    railmon --record\n"
            f"    railmon --tui --record",
            file=sys.stderr,
        )
        return 1

    action = getattr(args, "history_action", None)
    if not action:
        print(
            "Please specify a history action: trips, train, punctuality, dwell, "
            "bottlenecks, segments, stats, sessions, export, archive.\n"
            "Use 'railmon history --help' for details."
        )
        return 0

    db = Database(db_path)
    repo = HistoricalRepository(db)

    try:
        if action == "trips":
            trips = repo.get_active_trips(
                service_date=args.date, corridor=args.corridor, limit=args.limit
            )
            print(format_trips_table(trips, date=args.date, corridor=args.corridor, db_path=db_path))

        elif action == "train":
            order = "DESC" if getattr(args, "desc", False) else "ASC"
            rows = repo.get_train_history(
                train_number=args.train_number,
                start_time=args.start,
                end_time=args.end,
                limit=args.limit,
                order=order,
            )
            print(format_train_history_table(rows, train_number=args.train_number))

        elif action == "punctuality":
            summaries = repo.get_corridor_punctuality(
                corridor=args.corridor,
                start_date=args.start_date,
                end_date=args.end_date,
                on_time_threshold_min=args.threshold,
            )
            print(format_punctuality_table(summaries, threshold_min=args.threshold))

        elif action == "dwell":
            dwells = repo.get_station_dwell_times(
                train_number=args.train_number,
                start_time=args.start,
                end_time=args.end,
                speed_threshold_kmh=args.speed_threshold,
                min_dwell_sec=args.min_dwell,
            )
            print(format_dwell_table(dwells, train_number=args.train_number))

        elif action == "bottlenecks":
            _handle_history_bottlenecks_action(repo, args)

        elif action == "segments":
            _handle_history_segments_action(repo, args)

        elif action == "stats":
            stats = repo.get_database_stats()
            print(format_stats_table(stats, db_path=db_path))

        elif action == "sessions":
            sessions = repo.get_recording_sessions(limit=args.limit)
            print(format_sessions_table(sessions))

        elif action == "export":
            fmt = getattr(args, "format", "geojson").lower()
            if fmt == "geojson":
                data = repo.export_trip_geojson(
                    train_number=args.train_number,
                    start_time=args.start,
                    end_time=args.end,
                    feature_type=args.feature_type,
                )
                out_str = json.dumps(data, indent=2, ensure_ascii=False)
                if args.out:
                    try:
                        clean_out = validate_export_path(args.out)
                    except (ValueError, PermissionError) as err:
                        print(f"[Error] Invalid export path: {err}", file=sys.stderr)
                        return 1
                    with open(clean_out, "w", encoding="utf-8") as f:
                        f.write(out_str)
                    count = len(data.get("features", []))
                    print(f"Exported GeoJSON ({count} features) to {clean_out}")
                else:
                    print(out_str)
            elif fmt == "csv":
                if args.out:
                    try:
                        clean_out = validate_export_path(args.out)
                    except (ValueError, PermissionError) as err:
                        print(f"[Error] Invalid export path: {err}", file=sys.stderr)
                        return 1
                    count = repo.export_csv(
                        query_type="telemetry",
                        target=clean_out,
                        params={
                            "train_number": args.train_number,
                            "start_time": args.start,
                            "end_time": args.end,
                        },
                    )
                    print(f"Exported {count} CSV records to {clean_out}")
                else:
                    repo.export_csv(
                        query_type="telemetry",
                        target=sys.stdout,
                        params={
                            "train_number": args.train_number,
                            "start_time": args.start,
                            "end_time": args.end,
                        },
                    )

        elif action == "archive":
            from datetime import datetime, timedelta, timezone

            before_iso = getattr(args, "before", None)
            ret_days = getattr(args, "retention_days", None)
            if not before_iso and ret_days is None:
                print(
                    "[Error] Specify either '--before <ISO-TIMESTAMP>' or '--retention-days <DAYS>' for 'railmon history archive'.",
                    file=sys.stderr,
                )
                return 1
            if not before_iso and ret_days is not None:
                from railmon.storage.models import format_utc_iso

                cutoff_dt = datetime.now(timezone.utc) - timedelta(days=ret_days)
                before_iso = format_utc_iso(cutoff_dt)

            try:
                arch_path = repo.resolve_archive_path(getattr(args, "archive_db", None))
            except (ValueError, PermissionError) as err:
                print(f"[Error] Invalid archive database path: {err}", file=sys.stderr)
                return 1
            archived_count = repo.archive_before(str(before_iso), archive_path=arch_path)
            print(f"Archived {archived_count:,d} telemetry records older than {before_iso} to {arch_path}")
    finally:
        db.close()
    return 0


