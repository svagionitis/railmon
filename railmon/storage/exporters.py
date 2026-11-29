"""Export path validation, formula-safe CSV streaming, and RFC 7946 GeoJSON exporters (Layer 3)."""

import csv
import math
import os
from pathlib import PurePath
from typing import Any, Dict, Generator, List, Optional, Protocol, Sequence, TextIO, Tuple, Union

from railmon.storage.models import (
    CorridorPunctualitySummary,
    StationDwellRecord,
    TelemetryHistoryRow,
    TripSummary,
)
from railmon.storage.repository_helpers import _epoch_to_iso_utc


class ExportDataSource(Protocol):
    """Read-only query contract required by RepositoryExporters."""

    def get_train_history(
        self,
        train_number: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        limit: Optional[int] = None,
        order: str = "ASC",
    ) -> List[TelemetryHistoryRow]: ...

    def iter_train_history(
        self,
        train_number: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        chunk_size: int = 2000,
        order: str = "ASC",
        limit: Optional[int] = None,
    ) -> Generator[TelemetryHistoryRow, None, None]: ...

    def get_active_trips(
        self,
        service_date: Optional[str] = None,
        corridor: Optional[str] = None,
        limit: int = 100,
    ) -> List[TripSummary]: ...

    def get_corridor_punctuality(
        self,
        corridor: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        on_time_threshold_min: int = 5,
    ) -> List[CorridorPunctualitySummary]: ...

    def get_station_dwell_times(
        self,
        train_number: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        speed_threshold_kmh: float = 2.0,
        min_dwell_sec: int = 20,
    ) -> List[StationDwellRecord]: ...


def validate_export_path(
    path: Union[str, os.PathLike[str]],
    base_dir: Optional[str] = None,
) -> str:
    """
    Validate and sanitize an export file destination path.

    Enforces security baselines against directory traversal (e.g. '../'),
    canonicalizes paths via os.path.abspath, and verifies that the destination
    parent directory exists and is writable.

    Args:
        path: Destination file path string or PathLike object.
        base_dir: Optional base directory to restrict exports within.

    Returns:
        Canonical absolute path string.

    Raises:
        ValueError: If path is empty, contains null bytes, contains directory
                    traversal sequences, or is an existing directory.
        PermissionError: If the parent directory or existing target file is not writable.
    """
    if path is None:
        raise ValueError("Export path cannot be None")

    raw_path = str(path).strip()
    if not raw_path:
        raise ValueError("Export path cannot be empty")

    if "\0" in raw_path:
        raise ValueError("Export path contains invalid null bytes")

    # Guard against directory traversal ('..')
    normalized_parts = PurePath(raw_path.replace("\\", "/")).parts
    if ".." in normalized_parts:
        raise ValueError(f"Directory traversal ('..') prohibited in export path: {raw_path}")

    abs_path = os.path.abspath(raw_path)
    parent_dir = os.path.dirname(abs_path)

    if not os.path.exists(parent_dir):
        raise ValueError(f"Export destination directory does not exist: '{parent_dir}'")

    if not os.path.isdir(parent_dir):
        raise ValueError(f"Export parent path is not a directory: '{parent_dir}'")

    if not os.access(parent_dir, os.W_OK):
        raise PermissionError(f"Export destination directory is not writable: '{parent_dir}'")

    if os.path.exists(abs_path):
        if os.path.isdir(abs_path):
            raise ValueError(f"Export path points to an existing directory: '{abs_path}'")
        if not os.access(abs_path, os.W_OK):
            raise PermissionError(f"Target export file is not writable: '{abs_path}'")

    if base_dir is not None:
        canonical_base = os.path.realpath(os.path.abspath(base_dir))
        canonical_target = os.path.realpath(abs_path)
        if not (canonical_target == canonical_base or canonical_target.startswith(canonical_base + os.sep)):
            raise ValueError(f"Export path escapes allowed base directory: '{raw_path}'")

    # Reject Windows reserved device names (CON, PRN, AUX, NUL, COM1-9, LPT1-9) and NTFS ADS ":"
    leaf_name = os.path.basename(abs_path)
    if ":" in leaf_name:
        raise ValueError(f"Export path contains forbidden alternate data stream colon: {raw_path!r}")
    stem_upper = leaf_name.split(".", 1)[0].upper()
    if stem_upper in {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    }:
        raise ValueError(f"Export path targets reserved OS device name: {raw_path!r}")
    return abs_path


def sanitize_train_identifier(raw_identifier: Optional[str]) -> str:
    """
    Sanitize a train number or ID into a filesystem-safe token ([A-Za-z0-9_-]+).

    Replaces whitespace and punctuation with underscores, collapses consecutive
    underscores, and falls back to 'unknown' if the input contains no valid characters.

    Args:
        raw_identifier: Raw train_number or position.id string.

    Returns:
        Filesystem-safe train identifier token (max 32 chars).
    """
    if not raw_identifier:
        return "unknown"
    cleaned_chars: List[str] = []
    for ch in str(raw_identifier).strip():
        if ch.isalnum() or ch in ("-", "_"):
            cleaned_chars.append(ch)
        else:
            cleaned_chars.append("_")
    token = "".join(cleaned_chars).strip("_")
    while "__" in token:
        token = token.replace("__", "_")
    return token[:32] if token else "unknown"



def _extract_in_memory_trajectory_points(record: Any) -> List[Dict[str, Any]]:
    """
    Extract chronological trajectory points from an in-memory TrainRecord's trail
    and current TrainPosition.
    """
    pos = record.position
    train_number = str(pos.train_number or pos.id or "Unknown").strip() or "Unknown"
    delay_min = int(pos.delay) if pos.delay is not None else 0
    course = float(pos.course) if pos.course is not None else 0.0
    track_heading = float(pos.track_heading) if pos.track_heading is not None else course

    points: List[Dict[str, Any]] = []
    trail = getattr(record, "trail", None) or ()
    for crumb in trail:
        points.append(
            {
                "train_number": train_number,
                "schedule_id": pos.schedule_id,
                "recorded_at": _epoch_to_iso_utc(crumb.timestamp),
                "timestamp_epoch": float(crumb.timestamp),
                "lat": float(crumb.lat),
                "lng": float(crumb.lng),
                "speed": max(0.0, float(crumb.speed if crumb.speed is not None else 0.0)),
                "course": course,
                "track_heading": track_heading,
                "altitude": pos.altitude,
                "delay_min": delay_min,
                "status": pos.status,
                "progress": pos.progress,
                "chainage_m": pos.chainage_m,
                "dist_to_dest_m": pos.distance_to_destination_m,
                "next_station": pos.next_station,
                "corridor": pos.corridor,
            }
        )

    last_updated = float(getattr(record, "last_updated", 0.0) or 0.0)
    curr_iso = pos.timestamp if (pos.timestamp and str(pos.timestamp).strip()) else _epoch_to_iso_utc(last_updated)
    curr_spd = max(0.0, float(pos.speed if pos.speed is not None else 0.0))

    if not points:
        points.append(
            {
                "train_number": train_number,
                "schedule_id": pos.schedule_id,
                "recorded_at": curr_iso,
                "timestamp_epoch": last_updated,
                "lat": float(pos.lat),
                "lng": float(pos.lng),
                "speed": curr_spd,
                "course": course,
                "track_heading": track_heading,
                "altitude": pos.altitude,
                "delay_min": delay_min,
                "status": pos.status,
                "progress": pos.progress,
                "chainage_m": pos.chainage_m,
                "dist_to_dest_m": pos.distance_to_destination_m,
                "next_station": pos.next_station,
                "corridor": pos.corridor,
            }
        )
    else:
        last_pt = points[-1]
        pos_shifted = (
            abs(last_pt["lat"] - float(pos.lat)) > 1e-6
            or abs(last_pt["lng"] - float(pos.lng)) > 1e-6
        )
        if pos_shifted:
            points.append(
                {
                    "train_number": train_number,
                    "schedule_id": pos.schedule_id,
                    "recorded_at": curr_iso,
                    "timestamp_epoch": max(last_updated, last_pt["timestamp_epoch"]),
                    "lat": float(pos.lat),
                    "lng": float(pos.lng),
                    "speed": curr_spd,
                    "course": course,
                    "track_heading": track_heading,
                    "altitude": pos.altitude,
                    "delay_min": delay_min,
                    "status": pos.status,
                    "progress": pos.progress,
                    "chainage_m": pos.chainage_m,
                    "dist_to_dest_m": pos.distance_to_destination_m,
                    "next_station": pos.next_station,
                    "corridor": pos.corridor,
                }
            )

    return points


def export_in_memory_geojson(
    record: Any,
    feature_type: str = "LineString",
) -> Dict[str, Any]:
    """
    Synthesize an RFC 7946 compliant GeoJSON FeatureCollection from an in-memory TrainRecord.

    Used by F-4.1 when exporting a train trajectory in live or --demo TUI mode without
    active SQLite recording (or before the background recorder flushes its first batch).

    Args:
        record: TrainRecord containing .trail (Deque[HistoricalBreadcrumb]) and .position (TrainPosition).
        feature_type: 'LineString' (continuous track geometry) or 'Point' (individual breadcrumbs).

    Returns:
        Dictionary matching GeoJSON FeatureCollection schema.
    """
    ft_lower = feature_type.strip().lower()
    if ft_lower not in ("linestring", "point"):
        raise ValueError(
            f"Unsupported feature_type '{feature_type}': must be 'LineString' or 'Point'"
        )

    if record is None or getattr(record, "position", None) is None:
        return {"type": "FeatureCollection", "features": []}

    pos = record.position
    train_number = str(pos.train_number or pos.id or "Unknown").strip() or "Unknown"
    points = _extract_in_memory_trajectory_points(record)
    if not points:
        return {"type": "FeatureCollection", "features": []}

    if ft_lower == "linestring":
        coordinates = [
            [pt["lng"], pt["lat"]]
            if pt["altitude"] is None
            else [pt["lng"], pt["lat"], pt["altitude"]]
            for pt in points
        ]
        # RFC 7946 Section 3.1.4 requires at least 2 positions in a LineString coordinates array
        if len(coordinates) == 1:
            coordinates = [coordinates[0], list(coordinates[0])]

        speeds = [float(pt["speed"]) for pt in points]
        delays = [int(pt["delay_min"]) for pt in points]
        timestamps = [str(pt["recorded_at"]) for pt in points]

        feature = {
            "type": "Feature",
            "id": train_number,
            "geometry": {
                "type": "LineString",
                "coordinates": coordinates,
            },
            "properties": {
                "train_number": train_number,
                "corridor": pos.corridor,
                "origin": pos.origin,
                "destination": pos.destination,
                "next_station": pos.next_station,
                "status": pos.status,
                "source": "in_memory_tui_snapshot",
                "start_time": timestamps[0],
                "end_time": timestamps[-1],
                "total_points": len(points),
                "max_speed_kmh": max(speeds),
                "avg_speed_kmh": round(sum(speeds) / len(speeds), 1),
                "max_delay_min": max(delays),
                "timestamps": timestamps,
                "speeds_kmh": speeds,
                "delays_min": delays,
            },
        }
        return {"type": "FeatureCollection", "features": [feature]}

    features: List[Dict[str, Any]] = []
    for pt in points:
        coord = (
            [pt["lng"], pt["lat"]]
            if pt["altitude"] is None
            else [pt["lng"], pt["lat"], pt["altitude"]]
        )
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": coord,
                },
                "properties": {
                    "train_number": pt["train_number"],
                    "recorded_at": pt["recorded_at"],
                    "speed_kmh": pt["speed"],
                    "course": pt["course"],
                    "delay_min": pt["delay_min"],
                    "status": pt["status"],
                    "next_station": pt["next_station"],
                    "corridor": pt["corridor"],
                    "chainage_m": pt["chainage_m"],
                    "source": "in_memory_tui_snapshot",
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}


_CSV_FORMULA_PREFIXES: Tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
_CSV_LEADING_TRIGGER_CHARS: Tuple[str, ...] = ("=", "+", "-", "@")


def _sanitize_csv_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula injection (CWE-1236) on string CSV cells.

    Numeric types (int/float) and None are returned unchanged so negative numbers
    remain valid numeric values, while string cells beginning with formula triggers
    (=, +, -, @, tab, CR, or leading whitespace followed by =/+/-/@) are prefixed
    with a single quote.
    """
    if not isinstance(value, str) or not value:
        return value
    stripped = value.lstrip(" \t\r\n")
    if value[0] in _CSV_FORMULA_PREFIXES or (
        stripped and stripped[0] in _CSV_LEADING_TRIGGER_CHARS
    ):
        return f"'{value}"
    return value


def _sanitize_csv_row(row: Sequence[Any]) -> List[Any]:
    """Sanitize every cell in a CSV output row against formula injection."""
    return [_sanitize_csv_cell(cell) for cell in row]


def export_in_memory_csv(
    record: Any,
    target: Union[str, os.PathLike[str], TextIO],
) -> int:
    """
    Export an in-memory TrainRecord trajectory directly to a CSV file or file-like stream.

    Writes the same 17-column telemetry CSV format as HistoricalRepository.export_csv('telemetry').

    Args:
        record: TrainRecord containing .trail and .position.
        target: Destination file path string/PathLike or open TextIO stream.

    Returns:
        Number of data rows exported.
    """
    if isinstance(target, (str, os.PathLike)):
        clean_target = validate_export_path(os.fspath(target))
        with open(clean_target, "w", newline="", encoding="utf-8") as f:
            return _write_in_memory_csv_stream(record, f)
    return _write_in_memory_csv_stream(record, target)


def _write_in_memory_csv_stream(record: Any, output: TextIO) -> int:
    """Write 17-column telemetry CSV rows for an in-memory TrainRecord to an open TextIO stream."""
    headers = [
        "id",
        "train_number",
        "schedule_id",
        "recorded_at",
        "lat",
        "lng",
        "speed",
        "course",
        "track_heading",
        "altitude",
        "delay_min",
        "status",
        "progress",
        "chainage_m",
        "dist_to_dest_m",
        "next_station",
        "corridor",
    ]
    writer = csv.writer(output)
    writer.writerow(headers)
    if record is None or getattr(record, "position", None) is None:
        return 0

    points = _extract_in_memory_trajectory_points(record)
    for idx, pt in enumerate(points, start=1):
        writer.writerow(
            _sanitize_csv_row(
                [
                    idx,
                    pt["train_number"],
                    pt["schedule_id"],
                    pt["recorded_at"],
                    pt["lat"],
                    pt["lng"],
                    pt["speed"],
                    pt["course"],
                    pt["track_heading"],
                    pt["altitude"],
                    pt["delay_min"],
                    pt["status"],
                    pt["progress"],
                    pt["chainage_m"],
                    pt["dist_to_dest_m"],
                    pt["next_station"],
                    pt["corridor"],
                ]
            )
        )
    return len(points)



class RepositoryExporters:
    """CSV and RFC 7946 GeoJSON export delegate for HistoricalRepository."""

    def __init__(self, source: ExportDataSource) -> None:
        self._source: ExportDataSource = source

    @staticmethod
    def _safe_finite(val: Any, default: float = 0.0) -> float:
        """Return float(val) if finite, otherwise default (ensures allow_nan=False JSON)."""
        try:
            f = float(val)
        except (TypeError, ValueError):
            return default
        return f if math.isfinite(f) else default

    def export_trip_geojson(
        self,
        train_number: str,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        feature_type: str = "LineString",
    ) -> Dict[str, Any]:
        """
        Export train trajectory as an RFC 7946 compliant GeoJSON FeatureCollection.

        Args:
            train_number: Train identifier.
            start_time: Optional start timestamp.
            end_time: Optional end timestamp.
            feature_type: 'LineString' (continuous track geometry) or 'Point' (individual breadcrumbs).

        Returns:
            Dictionary matching GeoJSON FeatureCollection schema.
        """
        ft_lower = feature_type.strip().lower()
        if ft_lower not in ("linestring", "point"):
            raise ValueError(
                f"Unsupported feature_type '{feature_type}': must be 'LineString' or 'Point'"
            )

        raw_rows = self._source.get_train_history(
            train_number=train_number,
            start_time=start_time,
            end_time=end_time,
            order="ASC",
        )
        rows = [
            r for r in raw_rows
            if math.isfinite(r.lat) and math.isfinite(r.lng)
        ]

        if not rows:
            return {"type": "FeatureCollection", "features": []}

        # Enforce uniform coordinate dimensionality (all 3D only if every row has finite altitude)
        use_3d = all(
            r.altitude is not None and math.isfinite(r.altitude)
            for r in rows
        )

        if ft_lower == "linestring":
            coordinates = [
                [r.lng, r.lat, r.altitude] if use_3d else [r.lng, r.lat]
                for r in rows
            ]
            speeds = [self._safe_finite(r.speed) for r in rows]
            if len(coordinates) == 1:
                # RFC 7946 §3.1.4 requires >= 2 positions for LineString; emit valid Point fallback
                geometry: Dict[str, Any] = {
                    "type": "Point",
                    "coordinates": coordinates[0],
                }
            else:
                geometry = {
                    "type": "LineString",
                    "coordinates": coordinates,
                }
            props: Dict[str, Any] = {
                "train_number": train_number,
                "corridor": rows[0].corridor,
                "start_time": rows[0].recorded_at,
                "end_time": rows[-1].recorded_at,
                "total_points": len(rows),
                "max_speed_kmh": max(speeds),
                "avg_speed_kmh": round(sum(speeds) / len(speeds), 1),
                "max_delay_min": max(r.delay_min for r in rows),
                "timestamps": [r.recorded_at for r in rows],
                "speeds_kmh": speeds,
                "delays_min": [r.delay_min for r in rows],
            }
            if len(coordinates) == 1:
                props["geometry_note"] = "single_point_fallback"
            feature = {
                "type": "Feature",
                "id": train_number,
                "geometry": geometry,
                "properties": props,
            }
            return {"type": "FeatureCollection", "features": [feature]}

        # Point feature collection
        features = []
        for r in rows:
            coord = [r.lng, r.lat, r.altitude] if use_3d else [r.lng, r.lat]
            features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": coord,
                    },
                    "properties": {
                        "train_number": r.train_number,
                        "recorded_at": r.recorded_at,
                        "speed_kmh": self._safe_finite(r.speed),
                        "course": self._safe_finite(r.course),
                        "delay_min": r.delay_min,
                        "status": r.status,
                        "next_station": r.next_station,
                        "corridor": r.corridor,
                        "chainage_m": r.chainage_m,
                    },
                }
            )

        return {"type": "FeatureCollection", "features": features}

    def export_csv(
        self,
        query_type: str,
        target: Union[str, os.PathLike[str], TextIO],
        params: Optional[Dict[str, Any]] = None,
    ) -> int:
        """
        Export query results directly to a CSV file or file-like stream.

        Args:
            query_type: One of 'telemetry', 'trips', 'punctuality', 'dwell'.
            target: Destination file path string/PathLike or open TextIO stream.
            params: Query filter dictionary (e.g. {'train_number': '1597'}).

        Returns:
            Number of data rows exported.
        """
        params = params or {}
        qtype = query_type.strip().lower()

        if isinstance(target, (str, os.PathLike)):
            clean_target = validate_export_path(os.fspath(target))
            with open(clean_target, "w", newline="", encoding="utf-8") as f:
                return self._write_csv_data(qtype, f, params)
        else:
            return self._write_csv_data(qtype, target, params)

    def _write_csv_data(
        self, qtype: str, output: TextIO, params: Dict[str, Any]
    ) -> int:
        writer = csv.writer(output)
        row_count = 0

        if qtype == "telemetry":
            train_number = params.get("train_number")
            if not train_number:
                raise ValueError("params['train_number'] is required for telemetry CSV export")
            rows = self._source.iter_train_history(
                train_number=str(train_number),
                start_time=params.get("start_time"),
                end_time=params.get("end_time"),
                limit=params.get("limit"),
                order=params.get("order", "ASC"),
            )
            headers = [
                "id",
                "train_number",
                "schedule_id",
                "recorded_at",
                "lat",
                "lng",
                "speed",
                "course",
                "track_heading",
                "altitude",
                "delay_min",
                "status",
                "progress",
                "chainage_m",
                "dist_to_dest_m",
                "next_station",
                "corridor",
            ]
            writer.writerow(headers)
            for r in rows:
                writer.writerow(
                    _sanitize_csv_row(
                        [
                            r.id,
                            r.train_number,
                            r.schedule_id,
                            r.recorded_at,
                            r.lat,
                            r.lng,
                            r.speed,
                            r.course,
                            r.track_heading,
                            r.altitude,
                            r.delay_min,
                            r.status,
                            r.progress,
                            r.chainage_m,
                            r.dist_to_dest_m,
                            r.next_station,
                            r.corridor,
                        ]
                    )
                )
                row_count += 1

        elif qtype == "trips":
            trips = self._source.get_active_trips(
                service_date=params.get("service_date"),
                corridor=params.get("corridor"),
                limit=params.get("limit", 1000),
            )
            headers = [
                "train_number",
                "service_date",
                "schedule_id",
                "corridor",
                "origin",
                "destination",
                "first_seen",
                "last_seen",
                "total_points",
                "max_delay_min",
                "avg_delay_min",
                "max_speed_kmh",
                "avg_speed_kmh",
            ]
            writer.writerow(headers)
            for t in trips:
                writer.writerow(
                    _sanitize_csv_row(
                        [
                            t.train_number,
                            t.service_date,
                            t.schedule_id,
                            t.corridor,
                            t.origin,
                            t.destination,
                            t.first_seen,
                            t.last_seen,
                            t.total_points,
                            t.max_delay_min,
                            t.avg_delay_min,
                            t.max_speed_kmh,
                            t.avg_speed_kmh,
                        ]
                    )
                )
                row_count += 1

        elif qtype in ("punctuality", "corridor_punctuality"):
            summaries = self._source.get_corridor_punctuality(
                corridor=params.get("corridor"),
                start_date=params.get("start_date"),
                end_date=params.get("end_date"),
                on_time_threshold_min=params.get("on_time_threshold_min", 5),
            )
            headers = [
                "corridor",
                "total_trips",
                "total_observations",
                "avg_delay_min",
                "max_delay_min",
                "on_time_count",
                "delayed_count",
                "severe_delay_count",
                "punctuality_rate_pct",
                "start_date",
                "end_date",
            ]
            writer.writerow(headers)
            for p in summaries:
                writer.writerow(
                    _sanitize_csv_row(
                        [
                            p.corridor,
                            p.total_trips,
                            p.total_observations,
                            p.avg_delay_min,
                            p.max_delay_min,
                            p.on_time_count,
                            p.delayed_count,
                            p.severe_delay_count,
                            p.punctuality_rate_pct,
                            p.start_date,
                            p.end_date,
                        ]
                    )
                )
                row_count += 1

        elif qtype in ("dwell", "station_dwell"):
            train_number = params.get("train_number")
            if not train_number:
                raise ValueError("params['train_number'] is required for dwell CSV export")
            dwells = self._source.get_station_dwell_times(
                train_number=str(train_number),
                start_time=params.get("start_time"),
                end_time=params.get("end_time"),
                speed_threshold_kmh=params.get("speed_threshold_kmh", 2.0),
                min_dwell_sec=params.get("min_dwell_sec", 20),
            )
            headers = [
                "train_number",
                "station_name",
                "arrival_time",
                "departure_time",
                "dwell_seconds",
                "arrival_delay_min",
                "departure_delay_min",
            ]
            writer.writerow(headers)
            for d in dwells:
                writer.writerow(
                    _sanitize_csv_row(
                        [
                            d.train_number,
                            d.station_name,
                            d.arrival_time,
                            d.departure_time,
                            d.dwell_seconds,
                            d.arrival_delay_min,
                            d.departure_delay_min,
                        ]
                    )
                )
                row_count += 1

        else:
            raise ValueError(f"Unsupported CSV query_type '{qtype}'")

        return row_count


RepositoryExportersMixin = RepositoryExporters

__all__ = [
    "ExportDataSource",
    "RepositoryExporters",
    "RepositoryExportersMixin",
    "validate_export_path",
    "sanitize_train_identifier",
    "export_in_memory_geojson",
    "export_in_memory_csv",
    "_extract_in_memory_trajectory_points",
    "_sanitize_csv_cell",
    "_sanitize_csv_row",
    "_write_in_memory_csv_stream",
]


