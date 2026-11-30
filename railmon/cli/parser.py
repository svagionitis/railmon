"""CLI argument parser and subparser definitions (Layer 4)."""

import argparse
from typing import Any, Dict, Mapping, Sequence, Tuple

from railmon.domain import __version__
from railmon.ingestion import BASE_URL

def _positive_int(val: str) -> int:
    """Argparse validator ensuring a positive integer (> 0)."""
    try:
        parsed = int(val)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid int value: '{val}'") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError(f"value must be a positive integer (> 0), got {parsed}")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    """Construct command-line argument parser for railmon supporting stream, schedules, record, and history."""
    parser = argparse.ArgumentParser(
        prog="railmon",
        description="railmon - Hellenic Railways (railway.gov.gr) Live Train Tracker & Terminal Map.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  railmon --tui                       # Launch live interactive terminal map
  railmon --tui --record              # Launch live terminal map and record to SQLite
  railmon departures Athens           # View live departures for Athens Central
  railmon departures SKA --arrivals   # View live arrivals at SKA Hub
  railmon record                      # Run headless telemetry recording daemon
  railmon record --demo               # Headless recording of synthetic demo feed
  railmon history trips               # Inspect recorded train trips in database
  railmon history train IC50          # Show trajectory breadcrumbs for train IC50
  railmon history punctuality         # Corridor punctuality report
  railmon history stats               # SQLite database diagnostics and volume
  railmon history export IC50 -o out.json  # Export train run to GeoJSON (RFC 7946)
        """,
    )
    # Common flags on top-level
    parser.add_argument(
        "--tui",
        action="store_true",
        help="Launch full-screen interactive curses terminal map dashboard (auto-falls back to plain stream if non-TTY or unsupported).",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Force headless plain-text streaming mode (suppresses interactive curses TUI even if --tui is set).",
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="Run in headless background daemon mode (alias for --headless).",
    )
    parser.add_argument(
        "--ascii",
        action="store_true",
        default=False,
        help="Force pure 7-bit ASCII rendering fallback (disable Unicode Braille and UTF-8 glyphs).",
    )
    parser.add_argument(
        "--theme",
        type=str,
        default=None,
        choices=["azure", "amber", "matrix", "solarized", "monochrome", "light"],
        help="Initial terminal color theme profile for TUI dashboard (default: azure or $RAILMON_THEME).",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        default=False,
        help="Launch TUI in compact single-pane layout (40x12 minimum; press 'z' to cycle Roster/Map/Full).",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run offline using synthetic telemetry simulator (no live network connection required).",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=15.0,
        help="Target frame rate for TUI rendering loop (default: 15.0, range: 1.0-15.0).",
    )
    parser.add_argument(
        "--reconnect-delay",
        type=float,
        default=3.0,
        help="Reconnection backoff interval in seconds for live SSE stream (default: 3.0).",
    )
    parser.add_argument(
        "-C",
        "--config",
        type=str,
        default=None,
        metavar="PATH",
        help="Path to INI configuration file (default: platform config dir railmon.conf).",
    )
    parser.add_argument(
        "--db",
        type=str,
        default="railway_history.db",
        help="Path to SQLite historical database (default: railway_history.db).",
    )
    parser.add_argument(
        "--replay",
        type=str,
        default=None,
        metavar="DB_PATH",
        help="Replay recorded historical telemetry from a SQLite database file in the TUI DVR.",
    )
    parser.add_argument(
        "--replay-speed",
        type=float,
        default=1.0,
        help="Initial playback speed multiplier for --replay mode (1, 5, 15, or 60; default: 1.0).",
    )
    parser.add_argument(
        "--record",
        action="store_true",
        help="Enable background telemetry recording to SQLite in stream and --tui modes.",
    )
    parser.add_argument(
        "--no-filter-deadband",
        action="store_true",
        help="Disable deadband filtering (record every raw position update without compression).",
    )
    parser.add_argument(
        "--retention-days",
        type=_positive_int,
        default=None,
        help="Rolling retention window in days; archives older telemetry rows to an archive SQLite DB.",
    )
    parser.add_argument(
        "--archive-db",
        type=str,
        default=None,
        help="Path to archive SQLite database for aged telemetry (default: <db_stem>_archive.db).",
    )
    parser.add_argument(
        "--log-file",
        type=str,
        default=None,
        help="Custom path for rotating log file (default: platform state dir).",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Logging severity threshold (default: INFO).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging shortcut (equivalent to --log-level DEBUG).",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="mode")
    parser.set_defaults(mode="stream")

    # 1. stream (default)
    subparsers.add_parser(
        "stream",
        help="Stream live train positions to console in formatted tabular text (default).",
    )

    # 2. schedules
    subparsers.add_parser(
        "schedules",
        help="Fetch and display today's upcoming train timetables.",
    )

    # 3. schedule (F-6.2)
    p_sched = subparsers.add_parser(
        "schedule",
        help="Inspect timetable and intermediate calling stops for a train.",
        description="Fetch and display intermediate calling points, platform tracks, scheduled and actual times for any commercial train.",
    )
    p_sched.add_argument(
        "train_number",
        type=str,
        help="Commercial train number (e.g. '1597', 'IC52', 'IC 52', '2232').",
    )
    p_sched.add_argument(
        "--demo",
        action="store_true",
        default=False,
        help="Run in offline mock mode with synthetic train timetables.",
    )
    p_sched.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured JSON to stdout instead of tabular text.",
    )
    p_sched.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    # 4. departures
    p_dep = subparsers.add_parser(
        "departures",
        help="Query live station departure and arrival boards.",
        description="Fetch and display upcoming departures or arrivals for any Greek railway station.",
    )
    p_dep.add_argument(
        "station",
        type=str,
        help="Station name, Latin alias, numerical code, or 3-letter ID (e.g. 'Athens', 'Αθήνα', 'SKA', '1001').",
    )
    p_dep.add_argument(
        "-a",
        "--arrivals",
        action="store_true",
        help="Display upcoming station arrivals instead of departures.",
    )
    p_dep.add_argument(
        "-n",
        "--limit",
        type=int,
        default=15,
        help="Maximum number of train movements to display (default: 15, range: 1-50).",
    )
    p_dep.add_argument(
        "-t",
        "--type",
        type=str,
        default="all",
        choices=["all", "intercity", "suburban", "regional", "freight"],
        help="Filter departures by service type (default: 'all').",
    )
    p_dep.add_argument(
        "--json",
        action="store_true",
        help="Output structured JSON to stdout instead of tabular text.",
    )
    p_dep.add_argument(
        "--demo",
        action="store_true",
        default=False,
        help="Run in offline mock mode with synthetic station timetables.",
    )
    p_dep.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    # 5. cab (F-7.1)
    p_cab = subparsers.add_parser(
        "cab",
        aliases=["stream-cab"],
        help="Launch or inspect live locomotive forward cab video stream.",
        description="Resolve and launch real-time forward cab camera video feeds for active trains.",
    )
    p_cab.add_argument(
        "train_number",
        type=str,
        help="Commercial train number or ID (e.g. '1597', 'IC52', '1599').",
    )
    p_cab.add_argument(
        "--player",
        type=str,
        default=None,
        help="Force player executable (e.g. 'mpv', 'ffplay', 'vlc', 'browser').",
    )
    p_cab.add_argument(
        "--url-only",
        action="store_true",
        default=False,
        help="Print raw HLS playlist URL (.m3u8) to stdout and exit.",
    )
    p_cab.add_argument(
        "--browser",
        action="store_true",
        default=False,
        help="Launch video stream directly in default web browser.",
    )
    p_cab.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured stream metadata JSON to stdout.",
    )
    p_cab.add_argument(
        "--demo",
        action="store_true",
        default=False,
        help="Run in offline mock mode with simulated camera feeds.",
    )
    p_cab.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    # 6. infrastructure / geo (F-7.2)
    p_infra = subparsers.add_parser(
        "infrastructure",
        aliases=["infra", "geo"],
        help="Query and inspect railway GIS infrastructure assets (tunnels, bridges, signals).",
        description="Query and display railway civil and operational infrastructure features.",
    )
    p_infra.add_argument(
        "--type",
        "-t",
        dest="feature_type",
        choices=["all", "tunnel", "bridge", "signal"],
        default="all",
        help="Filter features by asset type (default: all).",
    )
    p_infra.add_argument(
        "--corridor",
        "-c",
        type=str,
        default=None,
        help="Filter features by railway corridor (e.g. 'pathe-mainline', 'proastiakos').",
    )
    p_infra.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured JSON summary to stdout.",
    )
    p_infra.add_argument(
        "--geojson",
        action="store_true",
        default=False,
        help="Output standard GeoJSON FeatureCollection to stdout.",
    )
    p_infra.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    # 6b. speed-limits & slow-orders (F-5.3)
    p_spd = subparsers.add_parser(
        "speed-limits",
        aliases=["speeds", "speed_limits"],
        help="Query and inspect railway corridor speed limits and restrictions (F-5.3).",
        description="Query and display railway corridor line speeds, segment limits, and slow orders.",
    )
    p_spd.add_argument(
        "--corridor",
        "-c",
        type=str,
        default=None,
        help="Filter speed limits by corridor (e.g. 'pathe-mainline', 'proastiakos').",
    )
    p_spd.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured JSON summary to stdout.",
    )
    p_spd.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    p_tsr = subparsers.add_parser(
        "slow-orders",
        aliases=["tsr", "slow_orders"],
        help="Query active Temporary Speed Restrictions (TSR / Slow Orders) (F-5.3).",
        description="Query and display active rail slow orders (civil maintenance speed restrictions).",
    )
    p_tsr.add_argument(
        "--corridor",
        "-c",
        type=str,
        default=None,
        help="Filter slow orders by corridor.",
    )
    p_tsr.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured JSON list of slow orders.",
    )
    p_tsr.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    # 6c. sensor-health & telemetry watchdog (F-5.2)
    p_health = subparsers.add_parser(
        "sensor-health",
        aliases=["health", "sensor_health"],
        help="Audit fleet telemetry freshness and sensor freeze watchdog states (F-5.2).",
        description="Query and display fleet-wide telemetry sensor health, drops, freezes, and station dwells.",
    )
    p_health.add_argument(
        "--alerts-only",
        action="store_true",
        default=False,
        help="Only display trains with telemetry drops, sensor freezes, or stale packets.",
    )
    p_health.add_argument(
        "--corridor",
        "-c",
        type=str,
        default=None,
        help="Filter trains by corridor name or substring.",
    )
    p_health.add_argument(
        "--demo",
        action="store_true",
        default=False,
        help="Use simulated mock fleet telemetry for diagnostic verification.",
    )
    p_health.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured JSON fleet health report to stdout.",
    )
    p_health.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    # 6d. conflicts & headway watchdog (F-5.1)
    p_conflict = subparsers.add_parser(
        "conflicts",
        aliases=["conflict", "watchdog_conflicts"],
        help="Audit active corridor headway compression and opposing train collision risks (F-5.1).",
        description="Evaluate pairwise track conflicts, closing velocities, and passing siding meets across Greek corridors.",
    )
    p_conflict.add_argument(
        "--corridor",
        "-c",
        type=str,
        default=None,
        help="Filter conflicts by corridor name or identifier (e.g. 'pathe-mainline', 'proastiakos-chalkida').",
    )
    p_conflict.add_argument(
        "--critical-only",
        action="store_true",
        default=False,
        help="Only display CRITICAL severity collision and emergency headway alerts.",
    )
    p_conflict.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output structured JSON conflict report to stdout.",
    )
    p_conflict.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    # 7. watch (F-6.3)
    p_watch = subparsers.add_parser(
        "watch",
        help="Monitor a train trip and issue proximity and delay push alerts.",
        description="Background terminal watchdog monitoring train progress, delay spikes, and station proximity.",
    )
    p_watch.add_argument(
        "train_number",
        type=str,
        help="Commercial train identifier to monitor (e.g. 'IC52', '1597').",
    )
    p_watch.add_argument(
        "--dest",
        "-d",
        type=str,
        default=None,
        help="Destination station name, code, or ID.",
    )
    p_watch.add_argument(
        "--notify",
        "-n",
        type=str,
        default="15m",
        help="Proximity notification ETA threshold (e.g. '15m', '10m', '30m', default: 15m).",
    )
    p_watch.add_argument(
        "--distance",
        type=float,
        default=15.0,
        help="Proximity distance threshold in km (default: 15.0 km).",
    )
    p_watch.add_argument(
        "--delay-delta",
        type=float,
        default=3.0,
        help="Delay increase threshold in minutes triggering an alert (default: 3.0m).",
    )
    p_watch.add_argument(
        "--webhook",
        type=str,
        default=None,
        help="Outbound HTTPS webhook URL for alert delivery (or set RAILMON_WEBHOOK_URL).",
    )
    p_watch.add_argument(
        "--webhook-format",
        choices=["auto", "generic", "telegram", "discord", "slack"],
        default="auto",
        help="Webhook payload format (default: auto).",
    )
    p_watch.add_argument(
        "--webhook-chat-id",
        type=str,
        default=None,
        help="Telegram target chat_id (or set RAILMON_WEBHOOK_CHAT_ID).",
    )
    p_watch.add_argument(
        "--webhook-token",
        type=str,
        default=None,
        help="Bearer authorization token for webhook delivery (or set RAILMON_WEBHOOK_TOKEN).",
    )
    p_watch.add_argument(
        "--no-bell",
        action="store_true",
        default=False,
        help="Disable terminal audio bell.",
    )
    p_watch.add_argument(
        "--no-desktop",
        action="store_true",
        default=False,
        help="Disable OS native desktop notifications.",
    )
    p_watch.add_argument(
        "--once",
        action="store_true",
        default=False,
        help="Exit automatically when train reaches destination station.",
    )
    p_watch.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output stream of JSON alert event records to stdout.",
    )
    p_watch.add_argument(
        "--headless",
        "--daemon",
        action="store_true",
        default=False,
        help="Run in quiet background daemon mode without interactive terminal UI.",
    )
    p_watch.add_argument(
        "--demo",
        action="store_true",
        default=False,
        help="Run against simulated synthetic train movements.",
    )
    p_watch.add_argument(
        "--ascii",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Force pure 7-bit ASCII rendering fallback.",
    )

    # Shared parser for subparsers accepting --db
    db_parent = argparse.ArgumentParser(add_help=False)
    db_parent.add_argument("--db", default=argparse.SUPPRESS, help="SQLite database file path.")

    # 3. record
    p_rec = subparsers.add_parser(
        "record",
        parents=[db_parent],
        help="Run headless background telemetry recording daemon.",
    )
    p_rec.add_argument("--demo", action="store_true", default=argparse.SUPPRESS, help="Record synthetic demo telemetry.")
    p_rec.add_argument("--no-filter-deadband", action="store_true", default=argparse.SUPPRESS, help="Disable deadband filtering.")
    p_rec.add_argument("--batch-size", type=int, default=50, help="Maximum buffered rows before commit (default: 50).")
    p_rec.add_argument("--flush-interval", type=float, default=2.0, help="Maximum buffer age in seconds before flush (default: 2.0).")
    p_rec.add_argument("--quiet", action="store_true", help="Suppress periodic terminal status updates.")
    p_rec.add_argument(
        "--retention-days",
        type=_positive_int,
        default=argparse.SUPPRESS,
        help="Rolling retention window in days; archives older telemetry rows to an archive SQLite DB.",
    )
    p_rec.add_argument(
        "--archive-db",
        type=str,
        default=argparse.SUPPRESS,
        help="Path to archive SQLite database for aged telemetry (default: <db_stem>_archive.db).",
    )

    # 4. history
    p_hist = subparsers.add_parser(
        "history",
        parents=[db_parent],
        help="Query, inspect, and export historical telemetry from SQLite database.",
    )
    hist_subs = p_hist.add_subparsers(dest="history_action")

    # history trips
    p_trips = hist_subs.add_parser("trips", parents=[db_parent], help="List recorded train trips.")
    p_trips.add_argument("--date", type=str, help="Filter by date (YYYY-MM-DD).")
    p_trips.add_argument("--corridor", type=str, help="Filter by corridor name.")
    p_trips.add_argument("--limit", type=int, default=50, help="Max trips to return (default: 50).")

    # history train
    p_train = hist_subs.add_parser("train", parents=[db_parent], help="Inspect telemetry breadcrumbs for a train.")
    p_train.add_argument("train_number", type=str, help="Train number (e.g. 1597, IC50).")
    p_train.add_argument("--start", type=str, help="Start ISO timestamp filter.")
    p_train.add_argument("--end", type=str, help="End ISO timestamp filter.")
    p_train.add_argument("--limit", type=int, default=50, help="Max rows to return (default: 50).")
    p_train.add_argument("--desc", action="store_true", help="Order descending (newest first).")

    # history punctuality
    p_punc = hist_subs.add_parser("punctuality", parents=[db_parent], help="Corridor punctuality and delay compliance report.")
    p_punc.add_argument("--corridor", type=str, help="Filter by corridor name.")
    p_punc.add_argument("--start-date", type=str, help="Start date (YYYY-MM-DD).")
    p_punc.add_argument("--end-date", type=str, help="End date (YYYY-MM-DD).")
    p_punc.add_argument("--threshold", type=int, default=5, help="On-time threshold in minutes (default: 5).")

    # history dwell
    p_dwell = hist_subs.add_parser("dwell", parents=[db_parent], help="Station stop and dwell duration analysis.")
    p_dwell.add_argument("train_number", type=str, help="Train number.")
    p_dwell.add_argument("--start", type=str, help="Start timestamp filter.")
    p_dwell.add_argument("--end", type=str, help="End timestamp filter.")
    p_dwell.add_argument("--speed-threshold", type=float, default=2.0, help="Speed threshold in km/h (default: 2.0).")
    p_dwell.add_argument("--min-dwell", type=int, default=30, help="Minimum dwell seconds to detect stop (default: 30).")

    # history bottlenecks (F-9.1)
    p_bottlenecks = hist_subs.add_parser(
        "bottlenecks",
        parents=[db_parent],
        help="Analyze corridor bottlenecks, station dwell delays, and infrastructure heatmaps.",
    )
    p_bottlenecks.add_argument("--corridor", type=str, help="Filter by corridor name (e.g. PATHE, Proastiakos).")
    p_bottlenecks.add_argument("--days", type=int, help="Analyze the last N days of recorded telemetry.")
    p_bottlenecks.add_argument("--start-date", type=str, help="Start date filter (YYYY-MM-DD).")
    p_bottlenecks.add_argument("--end-date", type=str, help="End date filter (YYYY-MM-DD).")
    p_bottlenecks.add_argument(
        "--type",
        choices=["all", "intercity", "suburban", "regional"],
        default="all",
        help="Filter by train service type.",
    )
    p_bottlenecks.add_argument("--min-trips", type=int, default=3, help="Minimum evaluated trips per node (default: 3).")
    p_bottlenecks.add_argument("--limit", type=int, default=15, help="Maximum bottleneck nodes to display (default: 15).")
    p_bottlenecks.add_argument("--ascii", action="store_true", help="Force 7-bit ASCII characters without Unicode blocks.")
    p_bottlenecks.add_argument("--json", action="store_true", help="Output machine-readable JSON format.")

    # history segments (F-9.2)
    p_segments = hist_subs.add_parser(
        "segments",
        parents=[db_parent],
        help="Analyze empirical inter-station segment transit durations and percentiles.",
    )
    p_segments.add_argument("--corridor", type=str, help="Filter by corridor name (e.g. PATHE, Proastiakos).")
    p_segments.add_argument("--from", dest="from_station", type=str, help="Filter by origin station name.")
    p_segments.add_argument("--to", dest="to_station", type=str, help="Filter by destination station name.")
    p_segments.add_argument("--days", type=int, help="Analyze the last N days of recorded telemetry.")
    p_segments.add_argument("--start-date", type=str, help="Start date filter (YYYY-MM-DD).")
    p_segments.add_argument("--end-date", type=str, help="End date filter (YYYY-MM-DD).")
    p_segments.add_argument(
        "--type",
        choices=["all", "intercity", "suburban", "regional"],
        default="all",
        help="Filter by train service type.",
    )
    p_segments.add_argument("--min-trips", type=int, default=3, help="Minimum evaluated trips per segment (default: 3).")
    p_segments.add_argument("--limit", type=int, default=25, help="Maximum segment entries to display (default: 25).")
    p_segments.add_argument("--ascii", action="store_true", help="Force 7-bit ASCII characters.")
    p_segments.add_argument("--json", action="store_true", help="Output machine-readable JSON format.")

    # history stats
    hist_subs.add_parser("stats", parents=[db_parent], help="Database storage diagnostics, total rows, and span.")

    # history sessions
    p_sess = hist_subs.add_parser("sessions", parents=[db_parent], help="Audit log of recording sessions.")
    p_sess.add_argument("--limit", type=int, default=20, help="Max sessions to list (default: 20).")

    # history export
    p_exp = hist_subs.add_parser("export", parents=[db_parent], help="Export train trajectory coordinates to GeoJSON or CSV.")
    p_exp.add_argument("train_number", type=str, help="Train identifier (e.g. 1597).")
    p_exp.add_argument("--format", choices=["geojson", "csv"], default="geojson", help="Export format (default: geojson).")
    p_exp.add_argument("--feature-type", choices=["LineString", "Point"], default="LineString", help="GeoJSON geometry type.")
    p_exp.add_argument("--out", "-o", type=str, help="Destination output file path.")
    p_exp.add_argument("--start", type=str, help="Start timestamp filter.")
    p_exp.add_argument("--end", type=str, help="End timestamp filter.")

    # history archive
    p_arch = hist_subs.add_parser("archive", parents=[db_parent], help="Archive aged telemetry rows to an archive SQLite database.")
    p_arch.add_argument("--before", type=str, help="ISO-8601 UTC cutoff timestamp (e.g. 2026-11-01T00:00:00Z).")
    p_arch.add_argument("--retention-days", type=_positive_int, help="Archive telemetry rows older than N days.")
    p_arch.add_argument("--archive-db", type=str, help="Target archive SQLite database file path (default: <db_stem>_archive.db).")

    # 5. serve (F-8.1: Embedded Zero-Dependency Web Map Daemon)
    p_serve = subparsers.add_parser(
        "serve",
        aliases=["server", "web"],
        help="Launch embedded zero-dependency web map daemon for browser visualization.",
        description=(
            "Start a multi-threaded HTTP server daemon serving an interactive "
            "Leaflet GIS map dashboard of the Greek railway network with real-time "
            "Server-Sent Events (SSE) telemetry, conflict warnings, and station inspectors."
        ),
    )
    p_serve.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Network bind interface IP address (default: 127.0.0.1; use 0.0.0.0 for LAN access).",
    )
    p_serve.add_argument(
        "--port",
        type=int,
        default=8080,
        help="TCP port to bind web map HTTP server (default: 8080).",
    )
    p_serve.add_argument(
        "--demo",
        "--mock",
        action="store_true",
        default=False,
        help="Run in offline demonstration mode with synthetic train telemetry simulation.",
    )
    p_serve.add_argument(
        "--record",
        action="store_true",
        default=False,
        help="Record incoming live telemetry concurrently to SQLite WAL database.",
    )
    p_serve.add_argument(
        "--db",
        type=str,
        default="railway_history.db",
        help="Path to SQLite database for recording or query inspection (default: railway_history.db).",
    )
    p_serve.add_argument(
        "--replay",
        type=str,
        default=None,
        help="Replay historical telemetry from a recorded SQLite WAL database.",
    )
    p_serve.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="Playback speed multiplier for historical replay mode (default: 1.0; e.g. 2.0, 5.0, 10.0).",
    )
    p_serve.add_argument(
        "--open-browser",
        "-b",
        action="store_true",
        default=False,
        help="Automatically launch default web browser pointing to the web map dashboard on startup.",
    )
    p_serve.add_argument(
        "--cors",
        action="store_true",
        default=False,
        help="Enable permissive Cross-Origin Resource Sharing (Access-Control-Allow-Origin: *).",
    )
    p_serve.add_argument(
        "--tile-provider",
        type=str,
        choices=["carto-dark", "carto-light", "osm"],
        default="carto-dark",
        help="Cartographic base map tile layer provider (default: carto-dark).",
    )
    p_serve.add_argument(
        "--reconnect-delay",
        type=float,
        default=3.0,
        help="Base reconnection delay in seconds for live SSE upstream connection (default: 3.0s).",
    )
    p_serve.add_argument(
        "--no-filter-deadband",
        action="store_true",
        default=False,
        help="Disable stationary coordinate noise suppression deadband filter during recording.",
    )
    p_serve.add_argument(
        "--retention-days",
        type=_positive_int,
        default=None,
        help="Automatically prune recorded observations older than N days on startup.",
    )
    p_serve.add_argument(
        "--archive-path",
        type=str,
        default=None,
        help="Export pruned observations to gzipped JSONL archive before deletion.",
    )
    p_serve.add_argument(
        "--max-connections",
        type=int,
        default=64,
        help="Maximum concurrent HTTP connections before returning HTTP 503 (default: 64).",
    )
    p_serve.add_argument(
        "--max-sse-clients",
        type=int,
        default=32,
        help="Maximum concurrent /api/stream SSE browser subscribers (default: 32).",
    )
    p_serve.add_argument(
        "--request-timeout",
        type=float,
        default=10.0,
        help="HTTP socket and header read/write timeout in seconds (default: 10.0s).",
    )
    p_serve.add_argument(
        "--allowed-hosts",
        type=str,
        default=None,
        help="Comma-separated Host header allowlist (e.g. 'railmon.local,192.168.1.50') for DNS-rebinding/reverse-proxy defense.",
    )

    # 6. metrics (F-8.2: Prometheus & OpenMetrics Operational Exporter)
    p_metrics = subparsers.add_parser(
        "metrics",
        aliases=["exporter", "prometheus"],
        help="Launch Prometheus & OpenMetrics operational telemetry exporter daemon.",
        description=(
            "Start a lightweight multi-threaded HTTP server daemon exposing real-time Greek rail "
            "operational metrics conforming to Prometheus 0.0.4 and OpenMetrics 1.0.0 "
            "standards on port 9100 for scraping by Prometheus, VictoriaMetrics, or Grafana."
        ),
    )
    p_metrics.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Network bind interface IP address (default: 127.0.0.1; use 0.0.0.0 for LAN access).",
    )
    p_metrics.add_argument(
        "--port",
        type=int,
        default=9100,
        help="TCP port to bind Prometheus exporter HTTP server (default: 9100).",
    )
    p_metrics.add_argument(
        "--demo",
        "--mock",
        action="store_true",
        default=False,
        help="Run exporter using offline synthetic train telemetry simulation feed.",
    )
    p_metrics.add_argument(
        "--db",
        type=str,
        default="railway_history.db",
        help="Path to SQLite WAL database for historical and storage metric reporting (default: railway_history.db).",
    )
    p_metrics.add_argument(
        "--no-db",
        action="store_true",
        default=False,
        help="Disable SQLite storage metrics collection even if database file exists.",
    )
    p_metrics.add_argument(
        "--reconnect-delay",
        type=float,
        default=3.0,
        help="Base reconnection delay in seconds for live SSE upstream connection (default: 3.0s).",
    )
    p_metrics.add_argument(
        "--no-filter-deadband",
        action="store_true",
        default=False,
        help="Disable deadband filtering for upstream coordinate ingestion.",
    )
    p_metrics.add_argument(
        "--no-gzip",
        action="store_true",
        default=False,
        help="Disable transparent Gzip compression on /metrics scrape responses.",
    )
    p_metrics.add_argument(
        "--scrape-timeout",
        type=float,
        default=10.0,
        help="Scrape timeout deadline in seconds (default: 10.0s).",
    )
    p_metrics.add_argument(
        "--cors",
        action="store_true",
        default=False,
        help="Enable permissive Cross-Origin Resource Sharing (Access-Control-Allow-Origin: *).",
    )
    p_metrics.add_argument(
        "--max-connections",
        type=int,
        default=64,
        help="Maximum concurrent HTTP scraper connections before returning HTTP 503 (default: 64).",
    )
    p_metrics.add_argument(
        "--allowed-hosts",
        type=str,
        default=None,
        help="Comma-separated Host header allowlist (e.g. 'railmon.local,192.168.1.50') for DNS-rebinding/reverse-proxy defense.",
    )

    # 7. export / gtfs-rt (F-8.3: GTFS-Realtime v2.0 Protocol Buffer Feed Exporter)
    _add_export_subparser(subparsers)

    return parser


def _add_export_subparser(subparsers: Any) -> None:
    """Register the `export` / `gtfs-rt` CLI subcommand parser (F-8.3)."""
    p_export = subparsers.add_parser(
        "export",
        aliases=["gtfs-rt", "gtfsrt"],
        help="Export live or historical telemetry to GTFS-Realtime (GTFS-RT v2.0) Protocol Buffers.",
        description=(
            "Translate Hellenic Railways live SSE telemetry, synthetic demo runs, or SQLite "
            "recordings into standard GTFS-Realtime v2.0 Protocol Buffers (.pb) or ProtoJSON "
            "feeds (VehiclePositions, TripUpdates, Service Alerts) with zero third-party deps."
        ),
    )
    p_export.add_argument(
        "--gtfs-rt",
        action="store_true",
        default=False,
        help="Enable GTFS-Realtime v2.0 Protocol Buffer feed export.",
    )
    p_export.add_argument(
        "--feed",
        choices=["combined", "vehicles", "trips", "alerts"],
        default="combined",
        help="GTFS-RT entity scope to emit (default: combined).",
    )
    p_export.add_argument(
        "--format",
        dest="output_format",
        choices=["pb", "json"],
        default="pb",
        help="Output format: binary protobuf ('pb') or ProtoJSON ('json', default: pb).",
    )
    p_export.add_argument(
        "--out",
        "-o",
        type=str,
        default=None,
        help="Destination file path (use '-' to emit raw binary or JSON to stdout).",
    )
    p_export.add_argument(
        "--out-dir",
        type=str,
        default=None,
        help="Directory for writing split feeds (feed, vehicle_positions, trip_updates, alerts).",
    )
    p_export.add_argument(
        "--watch",
        action="store_true",
        default=False,
        help="Continuously refresh --out or --out-dir files every --interval seconds.",
    )
    p_export.add_argument(
        "--interval",
        type=float,
        default=10.0,
        help="Refresh cadence in seconds for --watch mode (default: 10.0s).",
    )
    p_export.add_argument(
        "--serve",
        action="store_true",
        default=False,
        help="Launch embedded multi-threaded HTTP server exposing /gtfs-rt/*.pb endpoints.",
    )
    p_export.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Network bind interface IP for --serve (default: 127.0.0.1).",
    )
    p_export.add_argument(
        "--port",
        type=int,
        default=8085,
        help="TCP port for --serve GTFS-RT HTTP daemon (default: 8085).",
    )
    p_export.add_argument(
        "--from-db",
        type=str,
        default=None,
        help="Reconstruct GTFS-RT snapshot from a recorded SQLite WAL database.",
    )
    p_export.add_argument(
        "--at",
        type=str,
        default=None,
        help="Optional ISO-8601 UTC timestamp for --from-db point-in-time snapshot.",
    )
    p_export.add_argument(
        "--window-sec",
        type=int,
        default=120,
        help="Lookback window in seconds for --from-db snapshots (default: 120s).",
    )
    p_export.add_argument(
        "--inspect",
        type=str,
        default=None,
        help="Decode an existing binary GTFS-RT .pb file and print ProtoJSON summary.",
    )
    p_export.add_argument(
        "--demo",
        "--mock",
        action="store_true",
        default=False,
        help="Run using offline synthetic Greek rail telemetry simulation.",
    )
    p_export.add_argument(
        "--corridor",
        "-c",
        type=str,
        default=None,
        help="Filter exported entities to a corridor (e.g. PATHE, PROASTIAKOS).",
    )
    p_export.add_argument(
        "--enrich-schedules",
        action="store_true",
        default=False,
        help="Query railway.gov.gr timetable REST API (TTL-cached) for full stop predictions.",
    )
    p_export.add_argument(
        "--include-freight",
        action="store_true",
        default=False,
        help="Include freight/maintenance trains in exported GTFS-RT feed.",
    )
    p_export.add_argument(
        "--include-unassigned",
        action="store_true",
        default=False,
        help="Include unassigned depot/shunting locomotives in exported GTFS-RT feed.",
    )
    p_export.add_argument(
        "--no-alerts",
        action="store_true",
        default=False,
        help="Disable GTFS-RT Service Alert entity synthesis.",
    )
    p_export.add_argument(
        "--delay-alert-min",
        type=int,
        default=15,
        help="Delay threshold in minutes triggering SIGNIFICANT_DELAYS alerts (default: 15).",
    )
    p_export.add_argument(
        "--stop-id-field",
        choices=["id", "code"],
        default="id",
        help="Station attribute emitted as GTFS stop_id ('id' or 'code', default: id).",
    )
    p_export.add_argument(
        "--agency-id",
        type=str,
        default="OSE",
        help="GTFS agency_id value for service alert selectors (default: OSE).",
    )
    p_export.add_argument(
        "--feed-version",
        type=str,
        default=None,
        help="Optional FeedHeader.feed_version string aligned with static GTFS.",
    )
    p_export.add_argument(
        "--cors",
        action="store_true",
        default=False,
        help="Enable permissive CORS headers on --serve endpoints.",
    )
    p_export.add_argument(
        "--no-gzip",
        action="store_true",
        default=False,
        help="Disable transparent Gzip compression in --serve mode.",
    )
    p_export.add_argument(
        "--reconnect-delay",
        type=float,
        default=3.0,
        help="Base reconnection delay in seconds for live SSE upstream stream (default: 3.0s).",
    )
    p_export.add_argument(
        "--max-connections",
        type=int,
        default=64,
        help="Maximum concurrent HTTP connections in --serve mode before returning HTTP 503 (default: 64).",
    )
    p_export.add_argument(
        "--request-timeout",
        type=float,
        default=10.0,
        help="HTTP socket and header timeout in seconds for --serve mode (default: 10.0s).",
    )
    p_export.add_argument(
        "--allowed-hosts",
        type=str,
        default=None,
        help="Comma-separated Host header allowlist for --serve mode (DNS-rebinding/reverse-proxy defense).",
    )


_CLI_FLAG_TO_CONFIG: Mapping[str, Tuple[str, str]] = {
    "--db": ("db", "db"),
    "--reconnect-delay": ("reconnect_delay", "reconnect_delay"),
    "--retention-days": ("retention_days", "retention_days"),
    "--log-level": ("log_level", "log_level"),
    "--log-file": ("log_file", "log_file"),
    "--theme": ("theme", "theme"),
    "--fps": ("fps", "fps"),
    "--compact": ("compact", "compact"),
    "--ascii": ("ascii", "ascii"),
    "--host": ("host", "host"),
    "--port": ("port", "port"),
    "--tile-provider": ("tile_provider", "tile_provider"),
    "--cors": ("cors", "cors"),
    "--webhook": ("webhook", "webhook_url"),
    "--webhook-format": ("webhook_format", "webhook_format"),
    "--webhook-chat-id": ("webhook_chat_id", "webhook_chat_id"),
    "--webhook-token": ("webhook_token", "webhook_token"),
}


def extract_cli_overrides(
    args: argparse.Namespace,
    argv: Sequence[str],
) -> Dict[str, Any]:
    """Extract only config-backed options explicitly supplied in argv (G1)."""
    explicit_flags: set[str] = set()
    for token in argv:
        if token == "--":
            break
        if token.startswith("--"):
            flag = token.split("=", 1)[0]
            explicit_flags.add(flag)

    overrides: Dict[str, Any] = {}
    for flag, (attr_name, cfg_key) in _CLI_FLAG_TO_CONFIG.items():
        if flag in explicit_flags and hasattr(args, attr_name):
            overrides[cfg_key] = getattr(args, attr_name)

    if "--debug" in explicit_flags and getattr(args, "debug", False):
        overrides["log_level"] = "DEBUG"

    return overrides


