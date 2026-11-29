#!/usr/bin/env python3
"""Backwards-compatible root facade re-exporting the layered `railmon` package.

New code should import directly from `railmon.domain`, `railmon.ingestion`,
`railmon.cli.parser`, `railmon.cli.commands`, and `railmon.cli.main`.
"""

import logging
import sys
import urllib.request  # noqa: F401 - preserved for legacy mock.patch targets

from railmon.domain._deprecation import warn_legacy_shim
from railmon.cli.commands.core import (
    _build_tui_worker,
    _format_plain_train_line,
    _handle_history_bottlenecks_action,
    _handle_history_segments_action,
    _iter_replay_plain_batches,
    _normalize_mode_enums,
    _resolve_plain_stream_source,
    _safe_file_size,
    _start_optional_recorder,
    is_tty_supported,
    run_history_mode,
    run_plain_stream_mode,
    run_record_mode,
    run_tui_mode,
)
from railmon.cli.commands.daemons import (
    _attach_optional_retention_kwargs,
    _build_gtfs_config,
    _build_serve_worker,
    _configure_win32_utf8_console,
    _dispatch_replay_mode,
    _emit_feed_output,
    _export_db_mode,
    _export_inspect_mode,
    _export_serve_mode,
    _export_snapshot_mode,
    _export_watch_mode,
    _make_sched_fetcher,
    _parse_allowed_hosts_arg,
    _parse_validated_http_limits,
    _print_gtfs_banner,
    _print_metrics_banner,
    _print_serve_banner,
    run_export_mode,
    run_metrics_mode,
    run_serve_mode,
)
from railmon.cli.commands.schedules import (
    _collect_audit_positions,
    _emit_watch_events,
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
from railmon.cli.main import (
    _dispatch_cli_mode,
    _dispatch_subcommand_mode,
    demo_cli,
    main,
)
from railmon.cli.parser import _add_export_subparser, _positive_int, build_parser
from railmon.domain import (
    BACKUP_COUNT,
    LOG_FORMAT,
    MAX_DELAY_UPDATES_PER_FRAME,
    MAX_GHOSTS_PER_FRAME,
    MAX_HISTORY_POINTS_PER_TRAIN,
    MAX_HISTORY_TRAINS_PER_FRAME,
    MAX_LOG_BYTES,
    MAX_SSE_FRAME_BYTES,
    MAX_VALID_DELAY_MIN,
    MIN_VALID_DELAY_MIN,
    CabStreamInfo,
    DeadbandFilterMode,
    DelayUpdate,
    GhostTrain,
    GlyphMode,
    OutputVerbosity,
    RailwayAPIError,
    RecordingMode,
    SSEEventType,
    SSEFrame,
    TelemetrySource,
    TrainHistoryPoint,
    TrainPosition,
    __author__,
    __version__,
    _ensure_secure_log_path,
    _parse_iso_utc_epoch,
    _safe_float,
    _safe_int,
    _safe_optional_float,
    _safe_optional_int,
    _safe_optional_str,
    install_signal_handlers,
    resolve_default_log_path,
    setup_logging,
)
from railmon.ingestion import (
    ALLOWED_BASE_HOSTS,
    ALLOWED_BASE_SCHEMES,
    BASE_URL,
    DEFAULT_HEADERS,
    MAX_REST_RESPONSE_BYTES,
    RailwayGovClient,
    _SameOriginRedirectHandler,
    _quote_path_segment,
    build_player_command,
    detect_video_player,
    launch_cab_stream,
    launch_detached_player,
    parse_retry_after,
    sanitize_train_identifier,
    validate_base_url,
    validate_stream_url,
)

logging.getLogger("railmon").addHandler(logging.NullHandler())
logger = logging.getLogger("railmon.train_tracker")

if __name__ == "__main__":
    sys.exit(main())
else:
    warn_legacy_shim("train_tracker", "railmon.cli")
