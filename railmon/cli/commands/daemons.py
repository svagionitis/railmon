"""Daemon & export CLI commands: serve, metrics, and export --gtfs-rt (Layer 4)."""

import argparse
import json
import logging
import math
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from railmon.cli.commands.core import (
    _normalize_mode_enums,
    _start_optional_recorder,
    is_tty_supported,
    run_plain_stream_mode,
    run_tui_mode,
)
from railmon.domain import (
    DeadbandFilterMode,
    GlyphMode,
    OutputVerbosity,
    RailwayAPIError,
    RecordingMode,
    TelemetrySource,
    TrainPosition,
    __version__,
    install_signal_handlers,
)
from railmon.ingestion import BASE_URL, RailwayGovClient

logger = logging.getLogger("railmon.train_tracker")

def _configure_win32_utf8_console() -> None:
    """Configure Windows console codepage and standard streams for UTF-8 output."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleCP(65001)
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    except (ImportError, AttributeError, OSError):
        pass
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass


def _attach_optional_retention_kwargs(args: argparse.Namespace, target_kwargs: Dict[str, Any]) -> None:
    """Attach optional --retention-days and --archive-db arguments if present."""
    if getattr(args, "retention_days", None) is not None:
        target_kwargs["retention_days"] = args.retention_days
    if getattr(args, "archive_db", None) is not None:
        target_kwargs["archive_path"] = args.archive_db


def _dispatch_replay_mode(args: argparse.Namespace, is_tui: bool, replay_db: str) -> int:
    """Validate SQLite replay database path and launch TUI DVR or headless plain stream."""
    if not os.path.exists(replay_db):
        print(
            f"[Error] SQLite replay database file '{replay_db}' not found.\n"
            f"Record telemetry first with:\n"
            f"    railmon record --db {replay_db}\n"
            f"    railmon --tui --record --db {replay_db}",
            file=sys.stderr,
        )
        return 1

    glyph_mode = GlyphMode.ASCII if getattr(args, "ascii", False) else GlyphMode.AUTO
    replay_speed = float(getattr(args, "replay_speed", 1.0) or 1.0)
    theme = getattr(args, "theme", None)
    is_compact = bool(getattr(args, "compact", False))
    if is_tui:
        from railmon.domain import LayoutMode

        replay_kwargs: Dict[str, Any] = {
            "source": TelemetrySource.REPLAY,
            "fps": args.fps,
            "reconnect_delay": args.reconnect_delay,
            "recording": RecordingMode.DISABLED,
            "db_path": replay_db,
            "glyph_mode": glyph_mode,
            "replay_speed": replay_speed,
        }
        if theme is not None:
            replay_kwargs["theme"] = theme
        if is_compact:
            replay_kwargs["layout_mode"] = LayoutMode.COMPACT_ROSTER
        run_tui_mode(**replay_kwargs)
        return 0

    run_plain_stream_mode(
        source=TelemetrySource.REPLAY,
        reconnect_delay=args.reconnect_delay,
        recording=RecordingMode.DISABLED,
        db_path=replay_db,
    )
    return 0


def _build_serve_worker(
    source: TelemetrySource,
    store: Any,
    broadcaster: Any,
    db_path: str,
    reconnect_delay: float,
    recorder: Optional[Any],
    replay_speed: float = 1.0,
) -> Any:
    """Build telemetry worker configured with SSE broadcast callback hooks."""
    from railmon.tui.mock_engine import MockTelemetryEngine
    from railmon.ingestion.workers import ReplayWorker, StreamWorker

    def _broadcast_positions(positions: Sequence[TrainPosition]) -> None:
        if not positions or broadcaster.client_count == 0:
            return
        items = []
        for p in positions:
            heading_raw = getattr(
                p, "heading", getattr(p, "track_heading", getattr(p, "course", 0.0))
            )
            heading_val = float(heading_raw) if heading_raw is not None else 0.0
            items.append(
                {
                    "id": str(getattr(p, "train_id", getattr(p, "id", ""))),
                    "lat": float(p.lat),
                    "lng": float(p.lng),
                    "speed": float(p.speed or 0.0),
                    "delay": float(p.delay or 0.0),
                    "heading": heading_val,
                    "timestamp": getattr(p, "timestamp", ""),
                }
            )
        payload = json.dumps(items, ensure_ascii=False)
        broadcaster.broadcast("trainPositionsUx", payload)

    store.add_listener(_broadcast_positions)

    if source == TelemetrySource.REPLAY:
        return ReplayWorker(
            store=store,
            db_path=db_path,
            speed_multiplier=replay_speed,
        )
    if source == TelemetrySource.DEMO:
        return StreamWorker(
            store=store,
            mock_engine=MockTelemetryEngine(),
            recorder=recorder,
        )
    return StreamWorker(
        store=store,
        client=RailwayGovClient(),
        base_backoff_sec=reconnect_delay,
        recorder=recorder,
    )


def _print_serve_banner(
    server: Any,
    source: TelemetrySource,
    recording: bool,
    db_path: str,
) -> None:
    """Print informative, formatted startup banner to stdout."""
    url = getattr(
        server,
        "server_url",
        f"http://{server.server_address[0]}:{server.server_port}/",
    )
    print("\n" + "=" * 78)
    print(f"  RAILMON EMBEDDED WEB MAP SERVER v{__version__} (Hellenic Railways)")
    print("=" * 78)
    print(f"  [INFO] Telemetry Mode     : {source.value.upper()}")
    print(f"  [INFO] Bound Interface    : {url}")
    tile_prov = getattr(
        server.config.tile_provider, "value", str(server.config.tile_provider)
    )
    print(f"  [INFO] Tile Provider      : {tile_prov}")
    print(f"  [INFO] CORS Enabled       : {server.config.cors_enabled}")
    if recording:
        print(f"  [INFO] SQLite Recording   : ENABLED (database: '{db_path}')")
    else:
        print("  [INFO] SQLite Recording   : DISABLED")
    print(
        f"  [INFO] Browser Auto-Launch: {'ENABLED' if server.config.open_browser else 'DISABLED'}"
    )
    print("\n  Endpoints Available:")
    print(f"    -> Dashboard UI : {url}")
    print(f"    -> Train States : {url}api/trains")
    print(f"    -> Live Stream  : {url}api/stream")
    print(f"    -> Metrics      : {url}metrics")
    print(f"    -> GTFS-RT Feed : {url}gtfs-rt/feed.pb")
    print(f"    -> System Health: {url}api/health")
    print("\n  Press Ctrl+C to stop.")
    print("=" * 78 + "\n", flush=True)


def _parse_validated_http_limits(
    args: argparse.Namespace,
    *,
    timeout_attr: str,
    include_sse: bool = False,
) -> Optional[Tuple[int, int, float]]:
    """Validate bounded HTTP daemon CLI limits; print error and return None on failure."""
    from railmon.http.base import (
        DEFAULT_MAX_CONNECTIONS,
        DEFAULT_REQUEST_TIMEOUT_SEC,
        validate_positive_finite_float,
        validate_positive_int,
    )

    try:
        raw_conn = getattr(args, "max_connections", DEFAULT_MAX_CONNECTIONS)
        max_conn = validate_positive_int("--max-connections", int(raw_conn), minimum=1)
        raw_timeout = getattr(args, timeout_attr, DEFAULT_REQUEST_TIMEOUT_SEC)
        timeout_sec = validate_positive_finite_float(
            f"--{timeout_attr.replace('_', '-')}", float(raw_timeout)
        )
        max_sse = 32
        if include_sse:
            raw_sse = getattr(args, "max_sse_clients", 32)
            max_sse = validate_positive_int("--max-sse-clients", int(raw_sse), minimum=1)
    except (ValueError, TypeError) as exc:
        print(f"[ERROR] Invalid HTTP daemon limit: {exc}", file=sys.stderr)
        return None
    return max_conn, max_sse, timeout_sec


def _parse_allowed_hosts_arg(raw_value: Optional[str]) -> Optional[Tuple[str, ...]]:
    """Parse and validate comma-separated --allowed-hosts CLI argument."""
    if raw_value is None:
        return ()
    text = str(raw_value).strip()
    if not text:
        return ()
    from railmon.http.base import validate_allowed_hosts

    tokens = [part.strip() for part in text.split(",")]
    if any(not tok for tok in tokens):
        print(
            f"[ERROR] Invalid --allowed-hosts value {raw_value!r}: empty entry detected.",
            file=sys.stderr,
        )
        return None
    try:
        return validate_allowed_hosts(tokens)
    except ValueError as exc:
        print(f"[ERROR] Invalid --allowed-hosts: {exc}", file=sys.stderr)
        return None


def _parse_serve_replay_args(args: argparse.Namespace) -> Optional[Tuple[str, float]]:
    """Validate optional --replay database path and --speed for run_serve_mode."""
    replay_db = getattr(args, "replay", None)
    if replay_db is not None:
        replay_db_str = str(replay_db).strip()
        if replay_db_str and not os.path.exists(replay_db_str):
            print(
                f"[ERROR] Historical replay database not found: '{replay_db_str}'",
                file=sys.stderr,
            )
            return None
    else:
        replay_db_str = ""

    raw_speed = getattr(args, "speed", None)
    replay_speed = float(raw_speed) if raw_speed is not None else 1.0
    if not math.isfinite(replay_speed) or replay_speed <= 0.0:
        print(
            f"[ERROR] Invalid replay speed: {replay_speed}. Replay speed must be > 0.0.",
            file=sys.stderr,
        )
        return None
    return replay_db_str, replay_speed


def _resolve_serve_source(
    args: argparse.Namespace, replay_db_str: str
) -> Tuple[TelemetrySource, bool]:
    """Resolve TelemetrySource and recording flag for run_serve_mode."""
    if replay_db_str:
        return TelemetrySource.REPLAY, False
    if getattr(args, "demo", False):
        return TelemetrySource.DEMO, bool(getattr(args, "record", False))
    return TelemetrySource.LIVE, bool(getattr(args, "record", False))


def run_serve_mode(args: argparse.Namespace) -> int:
    """Execute embedded zero-dependency web map server daemon.

    Args:
        args: Parsed command-line arguments namespace.

    Returns:
        int: Exit status code (0 for clean shutdown, 1 for fatal server error, 2 for invalid args).
    """
    import errno
    from railmon.http.web.daemon import WebMapServer
    from railmon.http.web.models import ServerConfig, TileProvider
    from railmon.http.web.sse import SSEBroadcaster
    from railmon.store import TelemetryStore

    # 1. Parameter Validation
    host = str(args.host or "127.0.0.1").strip()
    port = int(args.port)
    if not (1 <= port <= 65535):
        print(
            f"[ERROR] Invalid port number: {port}. Port must be between 1 and 65535.",
            file=sys.stderr,
        )
        return 2

    http_limit_vals = _parse_validated_http_limits(
        args, timeout_attr="request_timeout", include_sse=True
    )
    if http_limit_vals is None:
        return 2
    max_connections, max_sse_clients, request_timeout = http_limit_vals

    allowed_hosts = _parse_allowed_hosts_arg(getattr(args, "allowed_hosts", None))
    if allowed_hosts is None:
        return 2

    replay_parsed = _parse_serve_replay_args(args)
    if replay_parsed is None:
        return 2
    replay_db_str, replay_speed = replay_parsed

    tile_provider_enum = TileProvider.from_string(
        getattr(args, "tile_provider", "carto-dark")
    )

    # 2. Security Audit Notice for Public Network Binding
    if host in ("0.0.0.0", "::"):
        print(
            "\n[SECURITY NOTICE] Server is binding to all network interfaces (0.0.0.0).\n"
            "The railmon web map dashboard and REST API will be accessible across your local network.\n",
            file=sys.stderr,
        )

    # 3. Resolve Telemetry Source & Persistence Flags
    source, is_rec = _resolve_serve_source(args, replay_db_str)

    db_path = getattr(args, "db", "railway_history.db")
    enable_deadband = not getattr(args, "no_filter_deadband", False)
    deadband = (
        DeadbandFilterMode.ENABLED if enable_deadband else DeadbandFilterMode.DISABLED
    )
    recording_mode = RecordingMode.ENABLED if is_rec else RecordingMode.DISABLED

    # 4. Initialize Domain State Store & Event Broadcaster
    store = TelemetryStore()
    thresholds = getattr(args, "thresholds", None)
    if thresholds is not None:
        store.set_threshold_config(thresholds)
    effective_max_sse = min(max_sse_clients, max_connections)
    broadcaster = SSEBroadcaster(max_clients=effective_max_sse)

    # 5. Start Optional Telemetry Recorder Thread
    db, recorder = _start_optional_recorder(
        recording=recording_mode,
        db_path=db_path,
        source=source,
        deadband=deadband,
        retention_days=getattr(args, "retention_days", None),
        archive_path=getattr(args, "archive_path", None),
    )
    if is_rec:
        store.set_recording_status(True, db_path)

    # 6. Configure & Attach Telemetry Ingestion Worker
    worker = _build_serve_worker(
        source=source,
        store=store,
        broadcaster=broadcaster,
        db_path=replay_db_str or db_path,
        reconnect_delay=getattr(args, "reconnect_delay", 3.0),
        recorder=recorder,
        replay_speed=replay_speed,
    )
    worker.start()

    # 7. Construct Server Configuration & Instantiate Daemon
    effective_db_path = db_path if (is_rec or (db_path and os.path.isfile(db_path))) else None
    config = ServerConfig(
        host=host,
        port=port,
        cors_enabled=bool(getattr(args, "cors", False)),
        tile_provider=tile_provider_enum,
        demo_mode=(source == TelemetrySource.DEMO),
        record_enabled=is_rec,
        db_path=effective_db_path,
        replay_db=replay_db_str if source == TelemetrySource.REPLAY else None,
        replay_speed=replay_speed,
        open_browser=bool(getattr(args, "open_browser", False)),
        max_connections=max_connections,
        max_sse_clients=effective_max_sse,
        request_timeout_sec=request_timeout,
        sse_write_timeout_sec=request_timeout,
        allowed_hosts=allowed_hosts,
    )

    sched_fetcher = _make_sched_fetcher(enrich=True, demo=(source == TelemetrySource.DEMO))
    try:
        server = WebMapServer(
            server_address=(host, port),
            store=store,
            broadcaster=broadcaster,
            config=config,
            schedule_fetcher=sched_fetcher,
        )
    except OSError as exc:
        worker.stop()
        if recorder:
            recorder.stop()
        if db:
            db.close()
        if exc.errno == errno.EADDRINUSE:
            print(
                f"\n[ERROR] Port {port} is already in use on interface '{host}'.\n"
                f"Please specify a different port using '--port <number>'.\n",
                file=sys.stderr,
            )
            return 1
        print(f"\n[ERROR] Failed to start web map server: {exc}\n", file=sys.stderr)
        return 1

    # 8. Print Operator Banner
    _print_serve_banner(server, source, is_rec, db_path)

    # 9. Main Server Execution Loop with Signal Handling
    with install_signal_handlers() as stop_event:
        server.start(background=True)
        try:
            while not stop_event.is_set():
                stop_event.wait(timeout=0.5)
        except KeyboardInterrupt:
            stop_event.set()
        finally:
            server.stop()
            worker.stop()
            if recorder:
                recorder.stop()
            if db:
                db.close()

    print("\n[INFO] Web map daemon shut down cleanly.")
    return 0


def _print_metrics_banner(
    server: Any,
    source: TelemetrySource,
    db_path: Optional[str],
) -> None:
    """Print informative, formatted startup banner for Prometheus exporter to stdout."""
    host = server.server_address[0]
    if host in ("0.0.0.0", ""):
        display_host = "127.0.0.1"
    else:
        display_host = host
    port = server.server_port
    base_url = f"http://{display_host}:{port}/"

    print("\n" + "=" * 78)
    print(f"  RAILMON PROMETHEUS & OPENMETRICS OPERATIONAL EXPORTER v{__version__}")
    print("=" * 78)
    print(f"  [INFO] Bound Interface    : {base_url}")
    print(f"  [INFO] Scrape Endpoint    : {base_url}metrics")
    print(f"  [INFO] Health Probe       : {base_url}health")
    print(f"  [INFO] Telemetry Mode     : {source.value.upper()}")
    print("  [INFO] Standards          : Prometheus 0.0.4 / OpenMetrics 1.0.0 (Negotiated)")
    gzip_str = "ENABLED" if getattr(server.config, "gzip_compression", True) else "DISABLED"
    print(f"  [INFO] Gzip Compression   : {gzip_str}")
    print(f"  [INFO] CORS Enabled       : {getattr(server.config, 'cors_enabled', False)}")
    if db_path:
        print(f"  [INFO] Storage Telemetry  : ENABLED (database: '{db_path}')")
    else:
        print("  [INFO] Storage Telemetry  : DISABLED")
    print("-" * 78)
    print("  Sample Prometheus Scrape Configuration (prometheus.yml):")
    print("    scrape_configs:")
    print("      - job_name: \"railmon\"")
    print("        scrape_interval: 15s")
    print("        static_configs:")
    print(f"          - targets: [\"{display_host}:{port}\"]")
    print("=" * 78)
    print("[INFO] Exporter daemon running. Press Ctrl+C to terminate cleanly.\n", flush=True)


def run_metrics_mode(args: argparse.Namespace) -> int:
    """Execute standalone Prometheus and OpenMetrics operational exporter daemon.

    Args:
        args: Parsed command-line arguments namespace.

    Returns:
        int: Exit status code (0 for clean shutdown, 1 for fatal server error, 2 for invalid args).
    """
    import errno
    from railmon.http.metrics.collector import (
        MetricRegistry,
        ProcessMetricsCollector,
        StorageMetricsCollector,
        StreamMetricsCollector,
        TrainTelemetryCollector,
        WatchdogMetricsCollector,
    )
    from railmon.http.metrics.models import ExporterConfig
    from railmon.http.metrics.server import MetricsServer
    from railmon.tui.mock_engine import MockTelemetryEngine
    from railmon.store import TelemetryStore
    from railmon.ingestion.workers import StreamWorker

    host = getattr(args, "host", "127.0.0.1")
    port = getattr(args, "port", 9100)

    # 1. Parameter Validation
    if not (1 <= port <= 65535):
        print(
            f"[ERROR] Invalid port: {port}. Port must be between 1 and 65535.",
            file=sys.stderr,
        )
        return 2

    http_limit_vals = _parse_validated_http_limits(args, timeout_attr="scrape_timeout")
    if http_limit_vals is None:
        return 2
    max_connections, _, scrape_timeout = http_limit_vals

    allowed_hosts = _parse_allowed_hosts_arg(getattr(args, "allowed_hosts", None))
    if allowed_hosts is None:
        return 2

    # 2. Security Audit Notice for Public Network Binding
    if host in ("0.0.0.0", "::"):
        print(
            "\n[SECURITY NOTICE] Server is binding to all network interfaces (0.0.0.0).\n"
            "The Prometheus exporter endpoint /metrics and health API will be accessible across your local network.\n",
            file=sys.stderr,
        )

    # 3. Resolve Telemetry Source & Persistence Flags
    demo = bool(getattr(args, "demo", False) or getattr(args, "mock", False))
    source = TelemetrySource.DEMO if demo else TelemetrySource.LIVE
    no_db = bool(getattr(args, "no_db", False))
    db_path = getattr(args, "db", "railway_history.db") if not no_db else None

    # 4. Initialize Domain State Store
    store = TelemetryStore()

    # 5. Configure & Attach Telemetry Ingestion Worker
    if demo:
        mock_engine = MockTelemetryEngine()
        worker = StreamWorker(store=store, mock_engine=mock_engine)
    else:
        client = RailwayGovClient()
        worker = StreamWorker(
            store=store,
            client=client,
            base_backoff_sec=getattr(args, "reconnect_delay", 3.0),
        )
    worker.start()

    # 6. Assemble Metric Registry & Domain Collectors
    registry = MetricRegistry()
    registry.register(TrainTelemetryCollector(store=store))
    registry.register(WatchdogMetricsCollector(store=store))
    registry.register(StreamMetricsCollector(store=store))
    if db_path:
        registry.register(StorageMetricsCollector(db_path=db_path))
    process_collector = ProcessMetricsCollector(version=__version__)
    registry.register(process_collector)

    # 7. Construct Server Configuration & Instantiate Daemon
    config = ExporterConfig(
        host=host,
        port=port,
        db_path=db_path,
        demo_mode=demo,
        gzip_compression=not bool(getattr(args, "no_gzip", False)),
        cors_enabled=bool(getattr(args, "cors", False)),
        scrape_timeout_seconds=scrape_timeout,
        max_connections=max_connections,
        allowed_hosts=allowed_hosts,
    )

    try:
        server = MetricsServer(
            server_address=(host, port),
            registry=registry,
            config=config,
        )
    except OSError as exc:
        worker.stop()
        if exc.errno == errno.EADDRINUSE:
            print(
                f"\n[ERROR] Port {port} is already in use on interface '{host}'.\n"
                f"Please specify a different port using '--port <number>'.\n",
                file=sys.stderr,
            )
            return 1
        print(f"\n[ERROR] Failed to start Prometheus exporter: {exc}\n", file=sys.stderr)
        return 1

    # 8. Print Operator Banner
    _print_metrics_banner(server, source, db_path)

    # 9. Main Server Execution Loop with Signal Handling
    with install_signal_handlers() as stop_event:
        server.start(background=True)
        try:
            while not stop_event.is_set():
                stop_event.wait(timeout=0.5)
        except KeyboardInterrupt:
            stop_event.set()
        finally:
            server.stop()
            worker.stop()

    print("\n[INFO] Prometheus exporter daemon shut down cleanly.")
    return 0


def _build_gtfs_config(args: argparse.Namespace) -> Any:
    """Construct validated GtfsRtConfig from parsed CLI arguments."""
    from railmon.http.gtfs_rt.models import GtfsRtConfig, StopIdField
    from railmon.http.base import validate_allowed_hosts

    raw_allowed = getattr(args, "allowed_hosts", None)
    allowed_hosts: Tuple[str, ...] = ()
    if raw_allowed is not None and str(raw_allowed).strip():
        tokens = [part.strip() for part in str(raw_allowed).strip().split(",")]
        if any(not tok for tok in tokens):
            raise ValueError(f"Invalid --allowed-hosts value {raw_allowed!r}: empty entry detected.")
        allowed_hosts = validate_allowed_hosts(tokens)

    stop_field = StopIdField(str(getattr(args, "stop_id_field", "id")).lower())
    return GtfsRtConfig(
        agency_id=str(getattr(args, "agency_id", "OSE") or "OSE").strip(),
        feed_version=getattr(args, "feed_version", None),
        include_unassigned=bool(getattr(args, "include_unassigned", False)),
        include_freight=bool(getattr(args, "include_freight", False)),
        include_alerts=not bool(getattr(args, "no_alerts", False)),
        delay_alert_min=int(getattr(args, "delay_alert_min", 15)),
        stop_id_field=stop_field,
        enrich_schedules=bool(getattr(args, "enrich_schedules", False)),
        corridor_filter=getattr(args, "corridor", None),
        host=str(getattr(args, "host", "127.0.0.1") or "127.0.0.1").strip(),
        port=int(getattr(args, "port", 8085)),
        refresh_interval_sec=float(getattr(args, "interval", 10.0)),
        gzip_compression=not bool(getattr(args, "no_gzip", False)),
        cors_enabled=bool(getattr(args, "cors", False)),
        demo_mode=bool(getattr(args, "demo", False) or getattr(args, "mock", False)),
        max_connections=int(getattr(args, "max_connections", 64)),
        request_timeout_sec=float(getattr(args, "request_timeout", 10.0)),
        allowed_hosts=allowed_hosts,
    )


def _make_sched_fetcher(enrich: bool, demo: bool) -> Any:
    """Create optional schedule fetcher callback for GTFS-RT TripUpdate enrichment."""
    if not enrich:
        return None
    if demo:
        from railmon.tui.mock_engine import generate_mock_train_schedule

        def _fetch_mock(_sid: Optional[str], train_num: str) -> Optional[Dict[str, Any]]:
            return generate_mock_train_schedule(train_num)

        return _fetch_mock

    client = RailwayGovClient()

    def _fetch_live(sid: Optional[str], train_num: str) -> Optional[Dict[str, Any]]:
        if sid:
            res = client.get_schedule_by_id(sid)
            if res:
                return res
        res_num = client.get_schedule_by_train_number(train_num)
        return res_num if res_num else None

    return _fetch_live


def _emit_feed_output(
    msg: Any,
    mapper: Any,
    args: argparse.Namespace,
    snapshot: Optional[Any] = None,
    positions: Optional[Sequence[TrainPosition]] = None,
    schedules: Optional[Dict[str, Dict[str, Any]]] = None,
) -> int:
    """Write GTFS-RT feed to --out-dir, --out, or stdout with TTY binary protection."""
    from railmon.http.gtfs_rt.exporter import export_feed_dir, export_feed_file, serialize_feed
    from railmon.http.gtfs_rt.models import OutputFormat

    fmt_raw = str(getattr(args, "output_format", "pb")).lower()
    out_path = getattr(args, "out", None)
    out_dir = getattr(args, "out_dir", None)
    if fmt_raw == "pb" and out_path and out_path.lower().endswith(".json"):
        fmt = OutputFormat.JSON
    else:
        fmt = OutputFormat(fmt_raw)

    if out_dir:
        written = export_feed_dir(
            mapper=mapper,
            out_dir=out_dir,
            fmt=fmt,
            snapshot=snapshot,
            positions=positions,
            schedules=schedules,
            now=float(msg.header.timestamp) if msg.header.timestamp else None,
        )
        for path in written:
            print(f"[OK] Exported GTFS-RT feed: {path}", file=sys.stderr)
        return 0

    if out_path and out_path != "-":
        saved = export_feed_file(msg, out_path, fmt=fmt)
        print(
            f"[OK] Exported {len(msg.entity)} GTFS-RT entities ({fmt.value}) -> {saved}",
            file=sys.stderr,
        )
        return 0

    payload = serialize_feed(msg, fmt)
    if fmt == OutputFormat.PROTOBUF and out_path != "-" and is_tty_supported():
        print(
            "[ERROR] Refusing to write raw binary protobuf to an interactive terminal.\n"
            "Specify '--out feed.pb', '--out -' (to force binary stdout), or '--format json'.",
            file=sys.stderr,
        )
        return 2

    if fmt == OutputFormat.JSON:
        sys.stdout.write(payload.decode("utf-8") + "\n")
        sys.stdout.flush()
    else:
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()
    return 0


def _print_gtfs_banner(server: Any, source: TelemetrySource) -> None:
    """Print startup banner for standalone GTFS-Realtime HTTP server daemon."""
    url = server.server_url
    print("\n" + "=" * 78)
    print(f"  RAILMON GTFS-REALTIME v2.0 FEED SERVER v{__version__} (Hellenic Railways)")
    print("=" * 78)
    print(f"  [INFO] Telemetry Mode  : {source.value.upper()}")
    print(f"  [INFO] Bound Interface : {url}")
    print(f"  [INFO] Agency ID       : {server.config.agency_id}")
    print("  [INFO] Endpoints       :")
    print(f"    -> Combined Feed     : {url}gtfs-rt/feed.pb")
    print(f"    -> VehiclePositions  : {url}gtfs-rt/vehicle-positions.pb")
    print(f"    -> TripUpdates       : {url}gtfs-rt/trip-updates.pb")
    print(f"    -> Service Alerts    : {url}gtfs-rt/alerts.pb")
    print(f"    -> ProtoJSON Debug   : {url}gtfs-rt/feed.json")
    print(f"    -> Health Probe      : {url}health")
    print("\n  Press Ctrl+C to stop.")
    print("=" * 78 + "\n", flush=True)


def _export_inspect_mode(inspect_path: str) -> int:
    """Decode an existing .pb file and write ProtoJSON summary to stdout."""
    from railmon.http.gtfs_rt.exporter import inspect_pb_file
    from railmon.http.gtfs_rt.wire import WireDecodeError

    try:
        report = inspect_pb_file(inspect_path)
    except (FileNotFoundError, ValueError, WireDecodeError, OSError) as exc:
        print(f"[ERROR] Failed to inspect GTFS-RT file '{inspect_path}': {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()
    return 0


def _export_db_mode(args: argparse.Namespace, mapper: Any, feed_kind: Any) -> int:
    """Export a historical GTFS-RT feed snapshot from SQLite WAL storage."""
    from railmon.http.gtfs_rt.exporter import load_db_snapshot

    db_path = str(getattr(args, "from_db", "") or "").strip()
    at_time = getattr(args, "at", None)
    window_sec = int(getattr(args, "window_sec", 120))
    try:
        positions, schedules, ref_ts = load_db_snapshot(
            db_path=db_path,
            at_time=at_time,
            window_sec=window_sec,
        )
        msg = mapper.build_from_positions(
            positions=positions,
            feed_kind=feed_kind,
            now=ref_ts,
            schedules=schedules,
        )
        return _emit_feed_output(
            msg,
            mapper,
            args,
            positions=positions,
            schedules=schedules,
        )
    except (FileNotFoundError, ValueError, PermissionError, OSError) as exc:
        print(f"[ERROR] Historical GTFS-RT export failed: {exc}", file=sys.stderr)
        return 1


def _export_serve_mode(args: argparse.Namespace, config: Any, mapper: Any) -> int:
    """Run standalone multi-threaded GTFS-RT HTTP feed server daemon."""
    import errno
    from railmon.http.gtfs_rt.server import GtfsRtServer
    from railmon.tui.mock_engine import MockTelemetryEngine
    from railmon.store import TelemetryStore
    from railmon.ingestion.workers import StreamWorker

    if config.host in ("0.0.0.0", "::"):
        print(
            "\n[SECURITY NOTICE] GTFS-RT HTTP server is binding to all interfaces (0.0.0.0).\n",
            file=sys.stderr,
        )

    source = TelemetrySource.DEMO if config.demo_mode else TelemetrySource.LIVE
    store = TelemetryStore()
    if config.demo_mode:
        worker = StreamWorker(store=store, mock_engine=MockTelemetryEngine())
    else:
        worker = StreamWorker(
            store=store,
            client=RailwayGovClient(),
            base_backoff_sec=float(getattr(args, "reconnect_delay", 3.0)),
        )
    worker.start()

    try:
        server = GtfsRtServer(
            server_address=(config.host, config.port),
            store=store,
            mapper=mapper,
            config=config,
        )
    except OSError as exc:
        worker.stop()
        if exc.errno == errno.EADDRINUSE:
            print(
                f"\n[ERROR] Port {config.port} is already in use on '{config.host}'. "
                f"Specify another port via '--port <number>'.\n",
                file=sys.stderr,
            )
            return 1
        print(f"\n[ERROR] Failed to start GTFS-RT server: {exc}\n", file=sys.stderr)
        return 1

    _print_gtfs_banner(server, source)
    with install_signal_handlers() as stop_event:
        server.start(background=True)
        try:
            while not stop_event.is_set():
                stop_event.wait(timeout=0.5)
        except KeyboardInterrupt:
            stop_event.set()
        finally:
            server.stop()
            worker.stop()

    print("\n[INFO] GTFS-RT HTTP server shut down cleanly.")
    return 0


def _export_watch_mode(
    args: argparse.Namespace,
    config: Any,
    mapper: Any,
    feed_kind: Any,
) -> int:
    """Continuously write atomic GTFS-RT files on a fixed interval."""
    from railmon.tui.mock_engine import MockTelemetryEngine
    from railmon.store import TelemetryStore
    from railmon.ingestion.workers import StreamWorker

    if not getattr(args, "out", None) and not getattr(args, "out_dir", None):
        print("[ERROR] --watch mode requires either --out <file> or --out-dir <dir>.", file=sys.stderr)
        return 2

    store = TelemetryStore()
    if config.demo_mode:
        worker = StreamWorker(store=store, mock_engine=MockTelemetryEngine())
    else:
        worker = StreamWorker(
            store=store,
            client=RailwayGovClient(),
            base_backoff_sec=float(getattr(args, "reconnect_delay", 3.0)),
        )
    worker.start()

    with install_signal_handlers() as stop_event:
        try:
            stop_event.wait(timeout=min(1.0, config.refresh_interval_sec))
            while not stop_event.is_set():
                snapshot = store.get_snapshot()
                msg = mapper.build_feed(snapshot, feed_kind=feed_kind)
                rc = _emit_feed_output(msg, mapper, args, snapshot=snapshot)
                if rc != 0:
                    return rc
                stop_event.wait(timeout=config.refresh_interval_sec)
        except KeyboardInterrupt:
            stop_event.set()
        except (ValueError, PermissionError, OSError) as exc:
            print(f"[ERROR] GTFS-RT watch export failed: {exc}", file=sys.stderr)
            return 1
        finally:
            worker.stop()
    return 0


def _export_snapshot_mode(
    args: argparse.Namespace,
    config: Any,
    mapper: Any,
    feed_kind: Any,
) -> int:
    """Capture a single live or demo telemetry batch and export GTFS-RT feed."""
    if config.demo_mode:
        from railmon.tui.mock_engine import MockTelemetryEngine

        positions = MockTelemetryEngine().step(1.0)
        msg = mapper.build_from_positions(positions, feed_kind=feed_kind)
        try:
            return _emit_feed_output(msg, mapper, args, positions=positions)
        except (ValueError, PermissionError, OSError) as exc:
            print(f"[ERROR] GTFS-RT snapshot export failed: {exc}", file=sys.stderr)
            return 1

    stop_event = threading.Event()
    client = RailwayGovClient()
    positions_live: List[TrainPosition] = []
    try:
        for batch in client.stream_train_positions(
            reconnect_delay=0.0,
            stop_event=stop_event,
            timeout=15.0,
        ):
            positions_live = batch
            break
    except (RailwayAPIError, urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"[ERROR] Failed to capture live SSE telemetry batch: {exc}", file=sys.stderr)
        return 1

    msg = mapper.build_from_positions(positions_live, feed_kind=feed_kind)
    try:
        return _emit_feed_output(msg, mapper, args, positions=positions_live)
    except (ValueError, PermissionError, OSError) as exc:
        print(f"[ERROR] GTFS-RT snapshot export failed: {exc}", file=sys.stderr)
        return 1


def run_export_mode(args: argparse.Namespace) -> int:
    """Execute GTFS-Realtime v2.0 Protocol Buffer feed exporter (F-8.3)."""
    from railmon.http.gtfs_rt.mapper import GtfsRtMapper, ScheduleCache
    from railmon.http.gtfs_rt.models import FeedKind

    mode_name = str(getattr(args, "mode", "export") or "export").lower()
    gtfs_flag = bool(getattr(args, "gtfs_rt", False)) or mode_name in ("gtfs-rt", "gtfsrt")
    if not gtfs_flag:
        print(
            "[ERROR] Please specify an export format flag, e.g.:\n"
            "  railmon export --gtfs-rt --demo --out feed.pb\n"
            "  railmon export --gtfs-rt --serve --port 8085",
            file=sys.stderr,
        )
        return 2

    inspect_path = getattr(args, "inspect", None)
    if inspect_path:
        return _export_inspect_mode(str(inspect_path))

    try:
        config = _build_gtfs_config(args)
    except ValueError as exc:
        print(f"[ERROR] Invalid GTFS-RT configuration: {exc}", file=sys.stderr)
        return 2

    feed_kind = FeedKind(str(getattr(args, "feed", "combined")).lower())
    fetcher = _make_sched_fetcher(config.enrich_schedules, config.demo_mode)
    mapper = GtfsRtMapper(
        config=config,
        schedule_cache=ScheduleCache(fetcher=fetcher),
    )

    if getattr(args, "from_db", None):
        return _export_db_mode(args, mapper, feed_kind)
    if getattr(args, "serve", False):
        return _export_serve_mode(args, config, mapper)
    if getattr(args, "watch", False):
        return _export_watch_mode(args, config, mapper, feed_kind)
    return _export_snapshot_mode(args, config, mapper, feed_kind)


