"""Schedule, departure, cab, infrastructure, speed, sensor-health, conflict & watch CLI commands (Layer 4)."""

import argparse
from datetime import datetime, timezone
import http.client
import json
import logging
import os
import queue
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
import urllib.error
import urllib.parse
import urllib.request

from railmon.cli.commands.core import _resolve_plain_stream_source
from railmon.domain import (
    GlyphMode,
    OutputVerbosity,
    RailwayAPIError,
    TelemetrySource,
    TrainPosition,
    install_signal_handlers,
)
from railmon.ingestion import (
    BASE_URL,
    RailwayGovClient,
    launch_cab_stream,
    validate_stream_url,
)

logger = logging.getLogger("railmon.train_tracker")

def run_schedules_mode() -> int:
    """Fetch and display today's upcoming train timetables.

    Returns:
        Exit code (0 on success, 1 on failure).
    """
    client = RailwayGovClient()
    print("Fetching today's upcoming train schedules from railway.gov.gr...\n")
    try:
        schedules = client.get_upcoming_schedules()
    except (RailwayAPIError, urllib.error.URLError, TimeoutError, OSError) as err:
        print(f"[Error] Failed to fetch train timetables: {err}", file=sys.stderr)
        return 1

    if not schedules:
        print("No upcoming train timetables returned for today.")
        return 0

    print(f"Total upcoming schedules: {len(schedules)}")
    for s in schedules[:15]:
        orig = s.get("origin")
        dest = s.get("destination")
        orig_name = orig.get("nameGreek") if isinstance(orig, dict) else orig or "N/A"
        dest_name = dest.get("nameGreek") if isinstance(dest, dict) else dest or "N/A"
        print(
            f"• Train {str(s.get('trainNumber')):>5} | {orig_name} -> {dest_name} | Dep: {s.get('scheduledDeparture', 'N/A')}"
        )
    return 0


def run_departures_mode(args: argparse.Namespace) -> int:
    """Fetch and display station departure or arrival board.

    Args:
        args: Parsed command-line arguments.

    Returns:
        Exit code (0 on success, 1 on failure).
    """
    from railmon.cli.formatters.tables import format_station_board_table
    from railmon.tui.mock_engine import (
        generate_mock_station_board,
        load_stations,
        resolve_station_for_cli,
    )

    query = getattr(args, "station", "")
    stations = load_stations()
    station_node, suggestions = resolve_station_for_cli(query, stations)

    if station_node is None:
        print(f"[Error] Station not found: '{query}'", file=sys.stderr)
        if suggestions:
            print("Did you mean:", file=sys.stderr)
            for sugg in suggestions:
                print(f"  • {sugg}", file=sys.stderr)
        return 1

    is_arrivals = bool(getattr(args, "arrivals", False))
    limit = max(1, min(50, int(getattr(args, "limit", 15))))
    service_type = str(getattr(args, "type", "all")).strip().lower()
    is_demo = bool(getattr(args, "demo", False))
    is_json = bool(getattr(args, "json", False))
    is_ascii = bool(getattr(args, "ascii", False))

    if is_demo:
        records = generate_mock_station_board(station_node, is_arrivals=is_arrivals, limit=limit)
        data_source = "synthetic simulation (--demo)"
    else:
        client = RailwayGovClient()
        try:
            if is_arrivals:
                records = client.get_station_arrivals(station_node.id, limit=limit)
            else:
                records = client.get_station_departures(station_node.id, limit=limit)
        except (RailwayAPIError, urllib.error.URLError, TimeoutError, OSError) as err:
            print(f"[Error] Failed to fetch station timetable: {err}", file=sys.stderr)
            return 1
        data_source = "railway.gov.gr"

    if service_type != "all":
        records = [
            r
            for r in records
            if service_type in str(r.get("serviceType") or r.get("service_type") or "").strip().lower()
        ]

    if is_json:
        payload = {
            "station": {
                "id": station_node.id,
                "code": station_node.code,
                "name_el": station_node.name_el,
                "name_en": station_node.name_en,
                "corridor": station_node.corridor,
                "lat": station_node.point.lat,
                "lng": station_node.point.lng,
            },
            "mode": "arrivals" if is_arrivals else "departures",
            "query": query,
            "count": len(records),
            "records": records,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=is_ascii))
        return 0

    now_str = datetime.now().strftime("%H:%M:%S")
    table_str = format_station_board_table(
        station=station_node,
        records=records,
        is_arrivals=is_arrivals,
        is_ascii=is_ascii,
        data_source=data_source,
        timestamp_str=now_str,
    )
    print(table_str)
    return 0


def run_schedule_mode(args: argparse.Namespace) -> int:
    """Fetch and display train timetable and intermediate calling stops.

    Args:
        args: Parsed command-line arguments.

    Returns:
        Exit code (0 on success, 1 on failure).
    """
    import difflib
    from railmon.cli.formatters.tables import format_train_schedule_table
    from railmon.tui.mock_engine import (
        generate_mock_train_schedule,
        get_active_mock_train_numbers,
    )

    query = getattr(args, "train_number", "").strip()
    if not query:
        print("[Error] Missing required argument: train_number", file=sys.stderr)
        return 1

    is_demo = bool(getattr(args, "demo", False))
    is_json = bool(getattr(args, "json", False))
    is_ascii = bool(getattr(args, "ascii", False))

    timetable: Optional[Dict[str, Any]] = None
    data_source = "railway.gov.gr"

    if is_demo:
        timetable = generate_mock_train_schedule(query)
        data_source = "synthetic simulation (--demo)"
    else:
        client = RailwayGovClient()
        try:
            timetable = client.get_schedule_by_train_number(query)
        except (RailwayAPIError, urllib.error.URLError, TimeoutError, OSError) as err:
            candidates = get_active_mock_train_numbers()
            matches = difflib.get_close_matches(query.upper(), [c.upper() for c in candidates], n=4, cutoff=0.3)
            print(f"[Error] Failed to fetch schedule for train '{query}': {err}", file=sys.stderr)
            if matches:
                print("Did you mean:", file=sys.stderr)
                for m in matches:
                    print(f"  • {m}", file=sys.stderr)
            return 1

    if not timetable or not timetable.get("stops"):
        candidates = get_active_mock_train_numbers()
        matches = difflib.get_close_matches(query.upper(), [c.upper() for c in candidates], n=4, cutoff=0.3)
        print(f"[Error] Timetable not found for train '{query}'.", file=sys.stderr)
        if matches:
            print("Did you mean:", file=sys.stderr)
            for m in matches:
                print(f"  • {m}", file=sys.stderr)
        return 1

    if is_json:
        print(json.dumps(timetable, indent=2, ensure_ascii=is_ascii))
        return 0

    table_str = format_train_schedule_table(
        timetable,
        is_ascii=is_ascii,
        data_source=data_source,
    )
    print(table_str)
    return 0


def run_cab_stream_mode(args: argparse.Namespace) -> int:
    """Handle the 'cab' CLI subcommand execution.

    Args:
        args: Parsed command-line arguments.

    Returns:
        Exit code: 0 on success, 1 on error or stream unavailable.
    """
    train_num = getattr(args, "train_number", "").strip()
    if not train_num:
        sys.stderr.write("Error: Missing required argument: train_number\n")
        return 1

    demo = bool(getattr(args, "demo", False))
    preferred_player = getattr(args, "player", None)
    url_only = bool(getattr(args, "url_only", False))
    use_browser = bool(getattr(args, "browser", False))
    output_json = bool(getattr(args, "json", False))
    is_ascii = bool(getattr(args, "ascii", False))

    if use_browser:
        preferred_player = "browser"

    if demo:
        from railmon.tui.mock_engine import generate_mock_cab_stream
        stream_info = generate_mock_cab_stream(train_num)
    else:
        client = RailwayGovClient()
        stream_info = client.get_cab_stream_url(train_num)

    if output_json:
        sys.stdout.write(json.dumps(stream_info.to_dict(), indent=2, ensure_ascii=is_ascii) + "\n")
        return 0 if stream_info.has_stream else 1

    if url_only:
        if stream_info.has_stream and stream_info.playlist_url:
            try:
                safe_url = validate_stream_url(stream_info.playlist_url)
            except ValueError as exc:
                sys.stderr.write(f"Error: Invalid stream URL for train {train_num}: {exc}\n")
                return 1
            sys.stdout.write(f"{safe_url}\n")
            return 0
        else:
            sys.stderr.write(f"No active stream for train {train_num}: {stream_info.error_message or 'Unavailable'}\n")
            return 1

    # Standard console launch
    sys.stdout.write(f"Resolving forward cab video stream for Train {train_num}...\n")
    if not stream_info.has_stream or not stream_info.playlist_url:
        sys.stderr.write(f"Error: {stream_info.error_message or 'No stream available.'}\n")
        return 1

    ok_glyph = "[OK]" if is_ascii else "✓"
    sys.stdout.write(
        f"{ok_glyph} Stream Online: {stream_info.stream_type.upper()} "
        f"({stream_info.resolution or 'HD'} @ {stream_info.fps or 30}fps"
        f"{f', {stream_info.bitrate_kbps} kbps' if stream_info.bitrate_kbps else ''})\n"
    )

    success, player_name, msg = launch_cab_stream(stream_info, preferred_player=preferred_player)
    if success:
        sys.stdout.write(f"{ok_glyph} {msg}\n")
        return 0
    else:
        sys.stderr.write(f"Error: {msg}\n")
        return 1


def run_infrastructure_mode(args: argparse.Namespace) -> int:
    """Execute the headless infrastructure GIS inspection CLI command.

    Args:
        args: Parsed CLI namespace arguments.

    Returns:
        Exit code: 0 on clean output, 1 on error.
    """
    from railmon.tui.mock_engine import load_infrastructure
    from railmon.cli.formatters.tables import format_infrastructure_table

    is_ascii = bool(getattr(args, "ascii", False))
    feature_type = str(getattr(args, "feature_type", "all")).lower().strip()
    corridor_filter = getattr(args, "corridor", None)
    output_json = bool(getattr(args, "json", False))
    output_geojson = bool(getattr(args, "geojson", False))

    features_dict = load_infrastructure()
    features = list(features_dict.values())

    if feature_type != "all":
        features = [f for f in features if f.feature_type.value == feature_type]

    if corridor_filter:
        c_target = corridor_filter.lower().strip()
        features = [f for f in features if c_target in f.corridor_id.lower()]

    if output_geojson:
        geojson_features = []
        for f in features:
            if f.feature_type.value == "signal":
                geom = {"type": "Point", "coordinates": [f.point.lng, f.point.lat]}
            else:
                geom = {"type": "LineString", "coordinates": [[p.lng, p.lat] for p in f.points]}
            props: Dict[str, Any] = {
                "id": f.id,
                "name": f.name,
                "type": f.feature_type.value,
                "corridor": f.corridor_id,
                "description": f.description,
            }
            if f.length_m is not None:
                props["length_m"] = f.length_m
            if f.signal_aspect is not None:
                props["aspect"] = f.signal_aspect.value
            if f.portals:
                props["portals"] = [
                    {"name": p.name, "coordinates": [p.point.lng, p.point.lat]} for p in f.portals
                ]
            geojson_features.append({
                "type": "Feature",
                "id": f.id,
                "geometry": geom,
                "properties": props,
            })
        collection = {
            "type": "FeatureCollection",
            "features": geojson_features,
        }
        sys.stdout.write(json.dumps(collection, indent=2, ensure_ascii=is_ascii) + "\n")
        return 0

    if output_json:
        summary_list = []
        for f in features:
            item: Dict[str, Any] = {
                "id": f.id,
                "name": f.name,
                "type": f.feature_type.value,
                "corridor": f.corridor_id,
                "description": f.description,
                "point": {"lat": f.point.lat, "lng": f.point.lng},
            }
            if f.length_m is not None:
                item["length_m"] = f.length_m
            if f.signal_aspect is not None:
                item["aspect"] = f.signal_aspect.value
            summary_list.append(item)
        sys.stdout.write(json.dumps(summary_list, indent=2, ensure_ascii=is_ascii) + "\n")
        return 0

    table_str = format_infrastructure_table(features, ascii_mode=is_ascii)
    sys.stdout.write(table_str + "\n")
    return 0


def run_speed_limits_mode(args: argparse.Namespace) -> int:
    """Execute the headless corridor speed limits inspection CLI command (F-5.3).

    Args:
        args: Parsed CLI namespace arguments.

    Returns:
        Exit code: 0 on clean execution.
    """
    from railmon.tui.mock_engine import load_speed_limits
    from railmon.cli.formatters.tables import format_speed_limits_table

    is_ascii = bool(getattr(args, "ascii", False))
    corridor_filter = getattr(args, "corridor", None)
    output_json = bool(getattr(args, "json", False))

    rules, tsrs = load_speed_limits()

    if output_json:
        data = {
            "corridors": [
                {
                    "id": cid,
                    "name": rule.name,
                    "default_speed_kmh": rule.default_speed_kmh,
                    "description": rule.description,
                    "segments": [
                        {
                            "id": seg.id,
                            "name": seg.name,
                            "max_speed_kmh": seg.max_speed_kmh,
                            "buffer_m": seg.buffer_m,
                        }
                        for seg in rule.segments
                    ],
                }
                for cid, rule in sorted(rules.items(), key=lambda x: x[0])
                if not corridor_filter or (
                    corridor_filter.lower() in cid.lower()
                    or corridor_filter.lower() in rule.name.lower()
                )
            ],
            "slow_orders": [
                {
                    "id": tsr.id,
                    "corridor_id": tsr.corridor_id,
                    "name": tsr.name,
                    "max_speed_kmh": tsr.max_speed_kmh,
                    "reason": tsr.reason,
                    "active": tsr.active,
                }
                for tsr in tsrs
                if not corridor_filter or (
                    corridor_filter.lower() in tsr.corridor_id.lower()
                    or corridor_filter.lower() in tsr.name.lower()
                )
            ],
        }
        sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=is_ascii) + "\n")
        return 0

    table = format_speed_limits_table(
        rules=rules,
        tsrs=tsrs,
        corridor_filter=corridor_filter,
        ascii_mode=is_ascii,
    )
    sys.stdout.write(table + "\n")
    return 0


def run_slow_orders_mode(args: argparse.Namespace) -> int:
    """Execute the headless slow orders (TSR) inspection CLI command (F-5.3).

    Args:
        args: Parsed CLI namespace arguments.

    Returns:
        Exit code: 0 on clean execution.
    """
    from railmon.safety import load_slow_orders
    from railmon.cli.formatters.tables import format_slow_orders_table

    is_ascii = bool(getattr(args, "ascii", False))
    corridor_filter = getattr(args, "corridor", None)
    output_json = bool(getattr(args, "json", False))

    tsrs = load_slow_orders()

    if output_json:
        norm_filter = corridor_filter.strip().lower() if corridor_filter else None
        filtered = [
            {
                "id": tsr.id,
                "corridor_id": tsr.corridor_id,
                "name": tsr.name,
                "max_speed_kmh": tsr.max_speed_kmh,
                "reason": tsr.reason,
                "active": tsr.active,
                "points": [[p.lat, p.lng] for p in tsr.points],
            }
            for tsr in tsrs
            if not norm_filter or (
                norm_filter in tsr.corridor_id.lower()
                or norm_filter in tsr.name.lower()
            )
        ]
        sys.stdout.write(json.dumps(filtered, indent=2, ensure_ascii=is_ascii) + "\n")
        return 0

    table = format_slow_orders_table(
        tsrs=tsrs,
        corridor_filter=corridor_filter,
        ascii_mode=is_ascii,
    )
    sys.stdout.write(table + "\n")
    return 0


def _collect_audit_positions(args: argparse.Namespace) -> List[TrainPosition]:
    """Fetch a single fleet telemetry snapshot from live SSE or MockTelemetryEngine (--demo)."""
    if bool(getattr(args, "demo", False)):
        from railmon.tui.mock_engine import MockTelemetryEngine

        engine = MockTelemetryEngine()
        return engine.step(1.0)

    verify_ssl = not bool(getattr(args, "insecure", False))
    client = RailwayGovClient(verify_ssl=verify_ssl)
    stop_evt = threading.Event()
    try:
        for batch in client.stream_train_positions(
            reconnect_delay=0.0,
            stop_event=stop_evt,
            timeout=10.0,
        ):
            stop_evt.set()
            return list(batch)
    except (RailwayAPIError, urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        logger.warning("Failed to fetch live fleet snapshot for CLI audit: %s", exc)
    return []


def run_sensor_health_mode(args: argparse.Namespace) -> int:
    """Execute the headless fleet sensor health inspection CLI command (F-5.2).

    Args:
        args: Parsed CLI namespace arguments.

    Returns:
        Exit code: 0 on clean execution.
    """
    from railmon.safety import GeoPoint, evaluate_sensor_health
    from railmon.tui.mock_engine import load_stations
    from railmon.cli.formatters.tables import format_sensor_health_table

    is_ascii = bool(getattr(args, "ascii", False))
    corridor_filter = getattr(args, "corridor", None)
    alerts_only = bool(getattr(args, "alerts_only", False))
    output_json = bool(getattr(args, "json", False))

    stations = list(load_stations().values())
    now_ts = time.time()

    train_positions = _collect_audit_positions(args)

    evaluations: List[Tuple[Any, Any]] = []
    for pos in train_positions:
        pt = GeoPoint(lat=pos.lat, lng=pos.lng)
        health, _, _, _ = evaluate_sensor_health(
            point=pt,
            current_speed=pos.speed,
            last_updated=now_ts,
            last_moved_pt=pt,
            last_moved_time=now_ts,
            station_dwell_start=None,
            stations=stations,
            now=now_ts,
        )
        evaluations.append((pos, health))

    if output_json:
        data = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_ts)),
            "trains": [
                {
                    "train_number": getattr(p, "train_number", None) or getattr(p, "id", ""),
                    "train_type": getattr(p, "train_type", "IC"),
                    "corridor": getattr(p, "corridor", ""),
                    "speed_kmh": getattr(p, "speed", 0.0),
                    "status_code": h.short_code,
                    "health_state": h.state.value,
                    "elapsed_sec": h.elapsed_sec,
                    "static_duration_sec": h.static_duration_sec,
                    "is_alert": h.is_alert,
                    "description": h.description,
                    "nearest_station": h.nearest_station,
                    "dwell_duration_sec": h.dwell_duration_sec,
                }
                for p, h in evaluations
                if (not corridor_filter or (
                    corridor_filter.lower() in getattr(p, "corridor", "").lower()
                    or corridor_filter.lower() in str(getattr(p, "train_number", "")).lower()
                ))
                and (not alerts_only or h.is_alert or h.state.value in ("FROZEN", "DROPPED", "STALE"))
            ],
        }
        sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=is_ascii) + "\n")
        return 0

    table = format_sensor_health_table(
        assessments=evaluations,
        alerts_only=alerts_only,
        corridor_filter=corridor_filter,
        ascii_mode=is_ascii,
    )
    sys.stdout.write(table + "\n")
    return 0


def run_conflicts_mode(args: argparse.Namespace) -> int:
    """Execute the headless network conflict audit CLI command (F-5.1).

    Args:
        args: Parsed CLI namespace arguments.

    Returns:
        Exit code: 0 on clean execution.
    """
    from railmon.safety import evaluate_train_conflicts, ConflictSeverity
    from railmon.topology import load_stations, load_tracks
    from railmon.cli.formatters.tables import format_conflict_table, format_conflict_json

    is_ascii = bool(getattr(args, "ascii", False))
    corridor_filter = getattr(args, "corridor", None)
    crit_only = bool(getattr(args, "critical_only", False))
    output_json = bool(getattr(args, "json", False))

    stations = list(load_stations().values())
    tracks = load_tracks()
    train_positions = _collect_audit_positions(args)

    alerts = evaluate_train_conflicts(
        active_trains=train_positions,
        tracks_data=tracks,
        stations=stations,
        now=time.time(),
    )

    if corridor_filter:
        c_filt = corridor_filter.strip().lower()
        alerts = [
            a
            for a in alerts
            if c_filt in a.corridor_id.lower() or c_filt in a.corridor_name.lower()
        ]

    if crit_only:
        alerts = [a for a in alerts if a.severity == ConflictSeverity.CRITICAL]

    if output_json:
        sys.stdout.write(format_conflict_json(alerts) + "\n")
        return 0

    table = format_conflict_table(
        conflicts=alerts,
        ascii_mode=is_ascii,
    )
    sys.stdout.write(table + "\n")
    return 0


def _emit_watch_events(
    evaluator: Any,
    events: Sequence[Any],
    output_json: bool,
    is_ascii: bool,
) -> bool:
    """Output and deliver a collection of WatchAlertEvents.

    Returns:
        True if an arrival event fired and exit_on_arrival is requested, False otherwise.
    """
    from railmon.alerts import (
        WatchTriggerType,
        dispatch_all_channels,
        format_watch_event_line,
    )

    for event in events:
        if output_json:
            sys.stdout.write(json.dumps(event.to_dict()) + "\n")
            sys.stdout.flush()
        else:
            sys.stdout.write(format_watch_event_line(event, ascii_mode=is_ascii) + "\n")
            sys.stdout.flush()

        dispatch_all_channels(evaluator.config, event)

        if event.trigger_type == WatchTriggerType.ARRIVAL and evaluator.config.exit_on_arrival:
            return True
    return False


def _build_watch_config(args: argparse.Namespace, train_num: str) -> Any:
    """Build a WatchConfig from parsed CLI arguments and environment fallbacks."""
    from railmon.alerts import WatchConfig, WebhookFormat, parse_notify_minutes

    dest_arg = getattr(args, "dest", None)
    notify_eta = parse_notify_minutes(getattr(args, "notify", "15m"))
    notify_dist = float(getattr(args, "distance", 15.0) or 15.0)
    delay_delta = float(getattr(args, "delay_delta", 3.0) or 3.0)
    webhook_url = getattr(args, "webhook", None) or os.environ.get("RAILMON_WEBHOOK_URL")
    webhook_format_str = str(getattr(args, "webhook_format", "auto")).lower()
    try:
        wb_fmt = WebhookFormat(webhook_format_str)
    except ValueError:
        wb_fmt = WebhookFormat.AUTO
    webhook_chat_id = (
        getattr(args, "webhook_chat_id", None) or os.environ.get("RAILMON_WEBHOOK_CHAT_ID")
    )
    webhook_token = (
        getattr(args, "webhook_token", None) or os.environ.get("RAILMON_WEBHOOK_TOKEN")
    )
    return WatchConfig(
        train_number=train_num,
        destination_station=dest_arg,
        notify_eta_minutes=notify_eta,
        notify_distance_km=notify_dist,
        delay_delta_threshold_min=delay_delta,
        enable_bell=not bool(getattr(args, "no_bell", False)),
        enable_desktop=not bool(getattr(args, "no_desktop", False)),
        webhook_url=webhook_url,
        webhook_format=wb_fmt,
        webhook_chat_id=webhook_chat_id,
        webhook_token=webhook_token,
        exit_on_arrival=bool(getattr(args, "once", False)),
    )


def _start_watch_reader_thread(
    stream: Any,
    batch_queue: "queue.Queue[Optional[List[TrainPosition]]]",
    stop_event: threading.Event,
) -> threading.Thread:
    """Spawn background daemon thread reading telemetry batches for run_watch_mode."""

    def _watch_stream_reader() -> None:
        try:
            for incoming_batch in stream:
                if stop_event.is_set():
                    break
                try:
                    batch_queue.put(list(incoming_batch), timeout=0.5)
                except queue.Full:
                    pass
        except (
            RailwayAPIError,
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            OSError,
        ) as exc:
            logger.warning("Watch stream reader terminated: %s", exc)
        finally:
            try:
                batch_queue.put(None, timeout=0.5)
            except queue.Full:
                pass

    reader_thread = threading.Thread(
        target=_watch_stream_reader,
        name="railmon-watch-reader",
        daemon=True,
    )
    reader_thread.start()
    return reader_thread


def run_watch_mode(args: argparse.Namespace) -> int:
    """Execute the headless or interactive train watchdog alerting daemon (railmon watch).

    Args:
        args: Parsed CLI namespace arguments.

    Returns:
        Exit code: 0 on clean exit, 1 on error.
    """
    from railmon.alerts import WatchTriggerType, WatchdogEvaluator, format_watch_ticker

    train_num = getattr(args, "train_number", "").strip()
    if not train_num:
        sys.stderr.write("Error: Missing required argument: train_number\n")
        return 1

    output_json = bool(getattr(args, "json", False))
    headless = bool(getattr(args, "headless", False) or getattr(args, "daemon", False))
    demo = bool(getattr(args, "demo", False))
    is_ascii = bool(getattr(args, "ascii", False))

    config = _build_watch_config(args, train_num)
    notify_eta = config.notify_eta_minutes

    evaluator = WatchdogEvaluator(config)

    source = TelemetrySource.DEMO if demo else TelemetrySource.LIVE
    db_path = getattr(args, "db", "railway_history.db")
    reconnect_delay = float(getattr(args, "reconnect_delay", 3.0))

    stop_event = threading.Event()
    with install_signal_handlers(stop_event) as stop_event:
        stream, source_label = _resolve_plain_stream_source(
            source, db_path, reconnect_delay, stop_event
        )

        if not output_json and not headless:
            sys.stdout.write(f"Starting railmon watch daemon for Train {train_num}...\n")
            dest_desc = evaluator.config.destination_name or evaluator.config.destination_station or "None"
            sys.stdout.write(
                f"Source: {source_label} | Destination: {dest_desc} | Notify ETA: {int(notify_eta)}m\n"
            )
            sys.stdout.write("Press Ctrl+C to stop.\n\n")
            sys.stdout.flush()

        last_ticker_time = 0.0
        matching_pos: Optional[TrainPosition] = None
        batch_queue: queue.Queue[Optional[List[TrainPosition]]] = queue.Queue(maxsize=32)

        reader_thread = _start_watch_reader_thread(stream, batch_queue, stop_event)

        try:
            from railmon.alerts import matches_train_number

            while not stop_event.is_set():
                try:
                    batch = batch_queue.get(timeout=1.0)
                except queue.Empty:
                    batch = []

                if batch is None:
                    break

                now_mono = time.time()
                for pos in batch:
                    if matches_train_number(pos.train_number, pos.id, train_num):
                        matching_pos = pos
                    events = evaluator.evaluate_position(pos, now=now_mono)
                    if not events:
                        continue
                    should_exit = _emit_watch_events(evaluator, events, output_json, is_ascii)
                    if should_exit:
                        if not output_json and not headless:
                            sys.stdout.write(
                                f"\nDestination arrived: Train {train_num}. Watchdog exiting (--once).\n"
                            )
                        stop_event.set()
                        return 0

                # Check for train telemetry timeout even during stalled streams
                timeout_event = evaluator.evaluate_timeout(now=now_mono)
                if timeout_event:
                    _emit_watch_events(evaluator, [timeout_event], output_json, is_ascii)

                # Periodic ticker display in interactive console
                if not output_json and not headless:
                    if (now_mono - last_ticker_time) >= 5.0 and matching_pos is not None:
                        last_ticker_time = now_mono
                        ticker_box = format_watch_ticker(
                            evaluator.config,
                            evaluator.state,
                            matching_pos,
                            ascii_mode=is_ascii,
                        )
                        sys.stdout.write(f"\n{ticker_box}\n")
                        sys.stdout.flush()

        except KeyboardInterrupt:
            stop_event.set()
            if not output_json and not headless:
                sys.stdout.write("\nWatchdog stopped by user.\n")
            return 0
        except BrokenPipeError:
            stop_event.set()
            return 0
        finally:
            stop_event.set()
            reader_thread.join(timeout=1.5)

    return 0


