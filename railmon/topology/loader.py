"""Thread-safe GIS dataset loaders backed by importlib.resources (Layer 2)."""

import difflib
from importlib import resources
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from railmon.topology.geometry import (
    GeoPoint,
    StationNode,
    TrackPolyline,
    build_station_index,
    normalize_station_key,
)
from railmon.topology.infrastructure import (
    InfrastructureFeature,
    parse_infrastructure_geojson,
)

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_STATIONS_FILE = DATA_DIR / "stations.json"
DEFAULT_TRACKS_FILE = DATA_DIR / "tracks.json"
DEFAULT_INFRASTRUCTURE_FILE = DATA_DIR / "infrastructure.json"
DEFAULT_SPEED_LIMITS_FILE = DATA_DIR / "speed_limits.json"


def _read_topology_json(filename: str, path: Optional[str] = None) -> Dict[str, Any]:
    """Load a GIS JSON asset from an explicit path or packaged railmon.topology.data."""
    if path:
        with open(Path(path), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    try:
        res = resources.files("railmon.topology.data").joinpath(filename)
        raw = res.read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ModuleNotFoundError, OSError):
        with open(DATA_DIR / filename, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}


def load_stations(path: Optional[str] = None) -> Dict[str, StationNode]:
    """Load and parse railway stations from JSON file."""
    data = _read_topology_json("stations.json", path=path)
    stations: Dict[str, StationNode] = {}
    for item in data.get("stations", []):
        st = StationNode(
            id=item["id"],
            code=str(item.get("code", "")),
            name_el=item.get("name_el", ""),
            name_en=item.get("name_en", ""),
            point=GeoPoint(lat=float(item["lat"]), lng=float(item["lng"])),
            corridor=item.get("corridor", ""),
            is_hub=bool(item.get("is_hub", False)),
            altitude_m=float(item["altitude_m"]) if item.get("altitude_m") is not None else None,
        )
        stations[st.id] = st
    return stations


def load_tracks(path: Optional[str] = None) -> Dict[str, TrackPolyline]:
    """Load and parse railway track polylines from JSON file.

    Supports the canonical tracks.json schema ('corridors' with 'id' and
    'segments') as well as legacy/fixture 'tracks' ('corridor_id', 'coordinates').
    """
    data = _read_topology_json("tracks.json", path=path)
    tracks: Dict[str, TrackPolyline] = {}

    corridors_list = data.get("corridors", [])
    if corridors_list:
        for item in corridors_list:
            cid = str(item["id"])
            cname = str(item.get("name", cid))
            segments = item.get("segments", [])
            if not segments or not segments[0]:
                continue
            primary_coords = [(float(pt[0]), float(pt[1])) for pt in segments[0]]
            if len(primary_coords) >= 2:
                tracks[cid] = TrackPolyline.from_coordinates(
                    corridor_id=cid,
                    name=cname,
                    coords=primary_coords,
                    double_track=bool(item.get("double_track", False)),
                )
        return tracks

    for item in data.get("tracks", []):
        coords = [(float(pt[0]), float(pt[1])) for pt in item.get("coordinates", [])]
        if len(coords) >= 2:
            corridor_id = str(item["corridor_id"])
            tracks[corridor_id] = TrackPolyline.from_coordinates(
                corridor_id=corridor_id,
                name=str(item.get("name", corridor_id)),
                coords=coords,
                double_track=bool(item.get("double_track", False)),
            )
    return tracks


def load_infrastructure(path: Optional[str] = None) -> Dict[str, InfrastructureFeature]:
    """Load and parse railway infrastructure features (tunnels, bridges, signals)."""
    data = _read_topology_json("infrastructure.json", path=path)
    features = parse_infrastructure_geojson(data)
    return {feat.id: feat for feat in features}


def resolve_station_for_cli(
    query: str,
    stations: Optional[Dict[str, StationNode]] = None,
) -> Tuple[Optional[StationNode], List[str]]:
    """Resolve a user-provided station query to a canonical StationNode with suggestions on miss.

    Resolution order:
    1. Exact match in index (handles ID, code, normalized full Greek/English names, base names).
    2. Prefix match across index keys (minimum 3 characters).
    3. Substring match across Greek and Latin names.
    4. Close matches via difflib as helpful suggestions.

    Args:
        query: User input query (Greek, Latin, ID, or code).
        stations: Optional dictionary of station ID to StationNode. Loaded if None.

    Returns:
        Tuple of (matched_node, suggestions_list).
    """
    if not query or not query.strip():
        return None, []

    if stations is None:
        stations = load_stations()

    stn_list = list(stations.values())
    index = build_station_index(stn_list)
    norm_query = normalize_station_key(query)

    # 1. Exact match in index
    if norm_query in index:
        return index[norm_query], []

    # 2. Prefix match in index (minimum 3 characters)
    if len(norm_query) >= 3:
        for key, stn in index.items():
            if key.startswith(norm_query):
                return stn, []

    # 3. Substring match across station English and Greek names
    if len(norm_query) >= 3:
        for stn in stn_list:
            norm_en = normalize_station_key(stn.name_en)
            norm_el = normalize_station_key(stn.name_el)
            if norm_query in norm_en or norm_query in norm_el:
                return stn, []

    # 4. Generate suggestions if not matched
    norm_to_display: Dict[str, str] = {}
    for stn in stn_list:
        display = f"{stn.name_en} [{stn.id}]"
        norm_to_display[normalize_station_key(stn.name_en)] = display
        norm_to_display[normalize_station_key(stn.name_el)] = f"{stn.name_el} / {stn.name_en} [{stn.id}]"
        norm_to_display[stn.id.lower()] = display

    close_keys = difflib.get_close_matches(norm_query, list(norm_to_display.keys()), n=5, cutoff=0.4)
    suggestions: List[str] = []
    for k in close_keys:
        disp = norm_to_display[k]
        if disp not in suggestions:
            suggestions.append(disp)

    # Fallback to hub stations if no close suggestions
    if not suggestions:
        suggestions = [f"{stn.name_en} [{stn.id}]" for stn in stn_list if stn.is_hub][:5]

    return None, suggestions


