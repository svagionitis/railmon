"""Main CLI dispatch and entrypoint for railmon (Layer 4 composition root)."""

import argparse
import logging
import os
import sys
from typing import Any, Dict, List, Optional

from railmon.cli.commands.core import (
    _normalize_mode_enums,
    is_tty_supported,
    run_history_mode,
    run_plain_stream_mode,
    run_record_mode,
    run_tui_mode,
)
from railmon.cli.commands.daemons import (
    _attach_optional_retention_kwargs,
    _configure_win32_utf8_console,
    _dispatch_replay_mode,
    run_export_mode,
    run_metrics_mode,
    run_serve_mode,
)
from railmon.cli.commands.schedules import (
    run_cab_stream_mode,
    run_conflicts_mode,
    run_departures_mode,
    run_infrastructure_mode,
    run_schedule_mode,
    run_schedules_mode,
    run_sensor_health_mode,
    run_slow_orders_mode,
    run_speed_limits_mode,
    run_watch_mode,
)
from railmon.cli.parser import build_parser, extract_cli_overrides
from railmon.domain import (
    ConfigError,
    DeadbandFilterMode,
    GlyphMode,
    LayoutMode,
    OutputVerbosity,
    RailmonConfig,
    RecordingMode,
    TelemetrySource,
    ThresholdConfig,
    load_config,
    setup_logging,
)

logger = logging.getLogger("railmon.train_tracker")

def _dispatch_subcommand_mode(args: argparse.Namespace) -> Optional[int]:
    """Dispatch dedicated CLI subcommands if matched, or return None."""
    mode = getattr(args, "mode", None)
    if mode in ("serve", "server", "web"):
        return run_serve_mode(args)

    if mode in ("metrics", "exporter", "prometheus"):
        return run_metrics_mode(args)

    if mode in ("export", "gtfs-rt", "gtfsrt"):
        return run_export_mode(args)

    if mode in ("conflicts", "conflict", "watchdog_conflicts"):
        return run_conflicts_mode(args)

    if mode in ("sensor-health", "health", "sensor_health"):
        return run_sensor_health_mode(args)

    if mode in ("speed-limits", "speeds", "speed_limits"):
        return run_speed_limits_mode(args)

    if mode in ("slow-orders", "tsr", "slow_orders"):
        return run_slow_orders_mode(args)

    if mode in ("infrastructure", "infra", "geo"):
        return run_infrastructure_mode(args)

    if mode in ("cab", "stream-cab"):
        return run_cab_stream_mode(args)

    if mode == "departures":
        return run_departures_mode(args)

    if mode == "watch":
        return run_watch_mode(args)

    if mode == "schedule":
        return run_schedule_mode(args)

    if mode == "schedules":
        ret = run_schedules_mode()
        return ret if isinstance(ret, int) else 0

    if mode == "history":
        return run_history_mode(args)

    return None


def _dispatch_cli_mode(args: argparse.Namespace, is_tui: bool) -> int:
    """Route parsed CLI arguments to the appropriate execution mode."""
    sub_res = _dispatch_subcommand_mode(args)
    if sub_res is not None:
        return sub_res

    replay_db = getattr(args, "replay", None)
    if replay_db is not None and str(replay_db).strip():
        return _dispatch_replay_mode(args, is_tui, str(replay_db).strip())

    enable_deadband = not getattr(args, "no_filter_deadband", False)
    deadband = DeadbandFilterMode.ENABLED if enable_deadband else DeadbandFilterMode.DISABLED
    source = TelemetrySource.DEMO if getattr(args, "demo", False) else TelemetrySource.LIVE
    db_path = getattr(args, "db", "railway_history.db")

    if args.mode == "record":
        verbosity = OutputVerbosity.QUIET if getattr(args, "quiet", False) else OutputVerbosity.NORMAL
        rec_kwargs: Dict[str, Any] = {
            "db_path": db_path,
            "source": source,
            "deadband": deadband,
            "batch_size": getattr(args, "batch_size", 50),
            "flush_interval_sec": getattr(args, "flush_interval", 2.0),
            "verbosity": verbosity,
            "reconnect_delay": getattr(args, "reconnect_delay", 3.0),
        }
        _attach_optional_retention_kwargs(args, rec_kwargs)
        return run_record_mode(**rec_kwargs)

    is_rec = bool(getattr(args, "record", False))
    if is_tui:
        glyph_mode = GlyphMode.ASCII if getattr(args, "ascii", False) else GlyphMode.AUTO
        theme = getattr(args, "theme", None)
        is_compact = bool(getattr(args, "compact", False))
        thresholds = getattr(args, "thresholds", None)
        if is_rec:
            tui_kwargs: Dict[str, Any] = {
                "source": source,
                "fps": args.fps,
                "reconnect_delay": args.reconnect_delay,
                "recording": RecordingMode.ENABLED,
                "db_path": db_path,
                "deadband": deadband,
                "glyph_mode": glyph_mode,
            }
            if theme is not None:
                tui_kwargs["theme"] = theme
            if is_compact:
                tui_kwargs["layout_mode"] = LayoutMode.COMPACT_ROSTER
            if isinstance(thresholds, ThresholdConfig) and thresholds != ThresholdConfig():
                tui_kwargs["thresholds"] = thresholds
            _attach_optional_retention_kwargs(args, tui_kwargs)
            run_tui_mode(**tui_kwargs)
        else:
            tui_call_kwargs: Dict[str, Any] = {
                "source": source,
                "fps": args.fps,
                "reconnect_delay": args.reconnect_delay,
                "glyph_mode": glyph_mode,
            }
            if theme is not None:
                tui_call_kwargs["theme"] = theme
            if is_compact:
                tui_call_kwargs["layout_mode"] = LayoutMode.COMPACT_ROSTER
            if isinstance(thresholds, ThresholdConfig) and thresholds != ThresholdConfig():
                tui_call_kwargs["thresholds"] = thresholds
            run_tui_mode(**tui_call_kwargs)
        return 0

    if is_rec:
        stream_kwargs: Dict[str, Any] = {
            "source": source,
            "reconnect_delay": args.reconnect_delay,
            "recording": RecordingMode.ENABLED,
            "db_path": db_path,
            "deadband": deadband,
        }
        _attach_optional_retention_kwargs(args, stream_kwargs)
        run_plain_stream_mode(**stream_kwargs)
    else:
        run_plain_stream_mode(
            source=source,
            reconnect_delay=args.reconnect_delay,
        )
    return 0


def _apply_config_to_args(args: argparse.Namespace, cfg: RailmonConfig) -> None:
    """Merge resolved RailmonConfig values onto parsed argparse Namespace."""
    args.db = cfg.db
    args.reconnect_delay = cfg.reconnect_delay
    args.retention_days = cfg.retention_days
    args.log_level = cfg.log_level
    args.log_file = cfg.log_file
    if cfg.theme != "azure" or getattr(args, "theme", None) is not None:
        args.theme = cfg.theme
    args.fps = cfg.fps
    args.compact = cfg.compact
    args.ascii = cfg.ascii
    args.thresholds = cfg.thresholds

    if hasattr(args, "host"):
        args.host = cfg.host
    if hasattr(args, "port"):
        args.port = cfg.port
    if hasattr(args, "tile_provider"):
        args.tile_provider = cfg.tile_provider
    if hasattr(args, "cors"):
        args.cors = cfg.cors
    if hasattr(args, "webhook"):
        args.webhook = cfg.webhook_url
    if hasattr(args, "webhook_format"):
        args.webhook_format = cfg.webhook_format
    if hasattr(args, "webhook_chat_id"):
        args.webhook_chat_id = cfg.webhook_chat_id
    if hasattr(args, "webhook_token"):
        args.webhook_token = cfg.webhook_token


def main(argv: Optional[List[str]] = None) -> int:
    """Main CLI entry point.

    Args:
        argv: Optional list of command-line arguments (defaults to sys.argv[1:]).

    Returns:
        Exit code (0 for clean execution).
    """
    _configure_win32_utf8_console()

    raw_argv = list(sys.argv[1:]) if argv is None else list(argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)

    try:
        cli_overrides = extract_cli_overrides(args, raw_argv)
        cfg = load_config(
            config_path=getattr(args, "config", None),
            env=os.environ,
            cli_overrides=cli_overrides,
        )
    except ConfigError as exc:
        print(f"[Error] {exc}", file=sys.stderr)
        return 2

    _apply_config_to_args(args, cfg)

    log_level = "DEBUG" if getattr(args, "debug", False) else getattr(args, "log_level", "INFO")
    has_replay = bool(getattr(args, "replay", None) and str(getattr(args, "replay", "")).strip())
    is_serve = getattr(args, "mode", None) in ("serve", "server", "web")
    is_tui = bool(
        not is_serve
        and (getattr(args, "tui", False) or has_replay)
        and not (getattr(args, "headless", False) or getattr(args, "daemon", False))
    )
    setup_logging(
        log_file=getattr(args, "log_file", None),
        log_level=log_level,
        is_tui=is_tui,
        enable_console=False,
    )
    logger.debug("Effective configuration: %s", cfg.redacted_dict())

    try:
        return _dispatch_cli_mode(args, is_tui)
    except KeyboardInterrupt:
        print("\nProcess interrupted by user.")
        return 0
    except BrokenPipeError:
        return 0


def demo_cli() -> None:
    """Legacy entry point preserving backwards compatibility."""
    main()


