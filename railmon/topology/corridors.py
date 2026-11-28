"""Railway corridor normalization, track snapping, and station AABB lookups (Layer 2)."""

import json
import logging
import math
from pathlib import Path
import threading
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Set, Tuple
import unicodedata

from railmon.domain.models import GhostTrain, TrainPosition
from railmon.topology.geometry import (
    GeoPoint,
    NORTHERN_GREECE_PRESET,
    PATHE_PRESET,
    PROASTIAKOS_PRESET,
    haversine_distance_km,
    project_point_to_segment,
)

logger = logging.getLogger("railmon.topology.corridors")

CANONICAL_CORRIDOR_IDS: FrozenSet[str] = frozenset(
    {
        "pathe-mainline",
        "proastiakos-airport-kiato",
        "proastiakos-chalkida",
        "thessaloniki-idomeni",
        "northern-corridor",
        "thessaly-kalambaka",
        "thessaly-volos",
        "western-macedonia",
    }
)

DEFAULT_DOUBLE_TRACK_CORRIDORS: FrozenSet[str] = frozenset({
    "pathe-mainline",
    "proastiakos-airport-kiato",
})

# Macro family labels that span multiple physical corridors (often mixing double-track
# and single-track lines, or distinct regional branches) and require geometric or
# route-metadata disambiguation rather than eager collapse to double-track defaults.
AMBIGUOUS_CORRIDOR_FAMILIES: Dict[str, FrozenSet[str]] = {
    "proastiakos": frozenset({"proastiakos-airport-kiato", "proastiakos-chalkida"}),
    "thessaly": frozenset({"thessaly-kalambaka", "thessaly-volos"}),
    "northern": frozenset({"northern-corridor", "thessaloniki-idomeni"}),
}

# Ordered SPECIFIC-FIRST keyword table (single-track branches checked BEFORE mainline rules).
# Broad ambiguous substrings like "thess" or "athina" are intentionally excluded from
# mainline rules so regional corridors are never hijacked to double-track pathe-mainline.
_SPECIFIC_CORRIDOR_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("proastiakos-chalkida", ("chalk", "χαλκ", "athhal", "inoichalk", "oinoichalk", "αυλιδ", "avlis", "οινωφυτ", "οινοφυτ", "oinofyt")),
    ("thessaloniki-idomeni", ("idomeni", "ειδομεν", "polykastro", "πολυκαστρ")),
    (
        "thessaly-kalambaka",
        ("kalambaka", "kalampaka", "καλαμπακ", "farsala", "paleofarsal", "palaiofarsal", "παλαιοφαρσαλ", "karditsa", "καρδιτσ", "trikala", "τρικαλ"),
    ),
    ("thessaly-volos", ("volos", "βολος", "βολο", "βολου", "velestin", "βελεστιν")),
    (
        "western-macedonia",
        ("thesflor", "edessa", "εδεσσ", "florina", "φλωριν", "veria", "veroia", "βεροι", "amyntaio", "αμυνται", "westmacedonia", "westernmacedonia"),
    ),
    (
        "northern-corridor",
        (
            "alexandroupol", "αλεξανδρουπολ", "alexor", "ormenio", "ορμεν",
            "dikea", "δικαι", "pythio", "πυθι", "komotini", "κομοτην",
            "xanthi", "ξανθ", "drama", "δραμ", "serres", "σερρ",
            "thrace", "θρακ", "strymon", "στρυμον", "easternmacedonia", "northerncorridor",
        ),
    ),
    (
        "proastiakos-airport-kiato",
        ("airport", "aerodromio", "αεροδρομ", "kiato", "κιατ", "pirair", "korinth", "corinth", "κορινθ", "megara", "μεγαρ"),
    ),
    ("pathe-mainline", ("pathe", "e85", "mainline", "athlia", "theslar")),
)

_AMBIGUOUS_FAMILY_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("thessaly", ("thessaly", "θεσσαλ")),
    ("proastiakos", ("proast", "προαστ", "suburban")),
    ("northern", ("northern", "northgreece")),
)

_PATHE_ROUTE_KEYWORDS: Tuple[str, ...] = (
    "thessaloniki", "θεσσαλονικ", "larissa", "λαρισ",
    "lianoklad", "λιανοκλαδ", "domok", "δομοκ",
    "katerin", "κατεριν", "thiva", "θηβ", "levadia", "λιβαδει",
)

_DEFAULT_TRACKS_CACHE_LOCK = threading.Lock()
_DEFAULT_TRACKS_CACHE: Optional[Dict[str, Any]] = None


def _fold_corridor_token(text: str) -> str:
    """Fold text to diacritic-stripped, lowercase, separator-free token for matching."""
    nfd = unicodedata.normalize("NFD", text.strip().lower())
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return stripped.replace("-", "").replace("_", "").replace(" ", "")


def _get_default_tracks_data() -> Optional[Dict[str, Any]]:
    """Lazily load and cache package track polylines without repeated disk I/O."""
    global _DEFAULT_TRACKS_CACHE
    with _DEFAULT_TRACKS_CACHE_LOCK:
        if _DEFAULT_TRACKS_CACHE is not None:
            return _DEFAULT_TRACKS_CACHE
        try:
            from railmon.topology.loader import load_tracks

            _DEFAULT_TRACKS_CACHE = load_tracks()
            return _DEFAULT_TRACKS_CACHE
        except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
            logger.debug("Failed to load default track polylines: %s", exc)
            return None


def _normalize_corridor_key(corridor_id: Optional[str]) -> Optional[str]:
    """Normalize Hellenic Railways corridor strings and aliases to canonical corridor IDs.

    Specific single-track branches are matched before double-track mainlines so broad
    prefixes ('thess', 'athina') never hijack regional corridors onto pathe-mainline.
    Macro family labels ('PROASTIAKOS', 'THESSALY', 'NORTHERN') normalize to their
    family key so callers with coordinates can disambiguate geometrically via tracks.json.
    """
    if not corridor_id:
        return None
    raw = corridor_id.strip().lower()
    if not raw:
        return None
    if raw in CANONICAL_CORRIDOR_IDS:
        return raw

    clean = _fold_corridor_token(raw)
    for canonical_id, keywords in _SPECIFIC_CORRIDOR_KEYWORDS:
        if any(k in clean for k in keywords):
            return canonical_id

    if clean == "macedonia":
        return "western-macedonia"

    has_south_hub = any(k in clean for k in ("athina", "athens", "piraeus", "πειραι", "αθην"))
    has_pathe_north = any(k in clean for k in ("thessaloniki", "θεσσαλονικ", "larissa", "λαρισ", "lianoklad", "δομοκ", "domok"))
    if (has_south_hub and has_pathe_north) or clean in ("athina", "athens", "thessaloniki"):
        return "pathe-mainline"

    for family_key, keywords in _AMBIGUOUS_FAMILY_KEYWORDS:
        if any(k in clean for k in keywords):
            return family_key

    return raw



TERMINAL_STATION_IDS: Set[str] = {
    "ath",
    "skg",
    "ska",
    "lia",
    "lar",
    "dom",
    "cor",
    "kia",
    "pir",
}



def find_nearest_station_aabb(
    point: GeoPoint,
    stations: Sequence[Any],
    max_radius_m: float = 250.0,
) -> Tuple[Optional[Any], Optional[float]]:
    """Find the nearest station within max_radius_m using AABB bounding-box pre-filtering.

    Args:
        point: Query geographic coordinate.
        stations: Candidate station nodes.
        max_radius_m: Maximum search radius in meters (default: 250.0m).

    Returns:
        Tuple of (nearest_station_node, distance_in_meters), or (None, None) if none within max_radius_m.
    """
    if not stations:
        return None, None

    # Precompute lat/lng bounding box degree thresholds
    # 1 deg latitude ≈ 111,320 meters
    delta_lat = max_radius_m / 111320.0
    lat_rad = math.radians(point.lat)
    cos_lat = max(0.01, math.cos(lat_rad))
    delta_lng = max_radius_m / (111320.0 * cos_lat)

    best_stn: Optional[Any] = None
    best_dist_m: Optional[float] = None

    for stn in stations:
        stn_pt: Optional[GeoPoint] = getattr(stn, "point", None)
        if stn_pt is None and isinstance(stn, GeoPoint):
            stn_pt = stn
        if stn_pt is None:
            continue

        # Fast AABB scalar pre-filter
        if abs(point.lat - stn_pt.lat) > delta_lat or abs(point.lng - stn_pt.lng) > delta_lng:
            continue

        dist_m = haversine_distance_km(point, stn_pt) * 1000.0
        if dist_m <= max_radius_m:
            if best_dist_m is None or dist_m < best_dist_m:
                best_dist_m = dist_m
                best_stn = stn

    return best_stn, best_dist_m



DEFAULT_SINGLE_TRACK_CORRIDORS: FrozenSet[str] = frozenset({
    "proastiakos-chalkida",
    "thessaloniki-idomeni",
    "thessaly-kalambaka",
    "thessaly-volos",
    "western-macedonia",
    "northern-corridor",
    "thessaly",
    "northern",
})

CORRIDOR_DISPLAY_NAMES: Dict[str, str] = {
    "pathe-mainline": "PATHE Mainline",
    "proastiakos-airport-kiato": "Airport - SKA - Kiato",
    "proastiakos-chalkida": "Chalkida Branch",
    "thessaloniki-idomeni": "Idomeni International",
    "northern-corridor": "Eastern Macedonia & Thrace",
    "thessaly-kalambaka": "Thessaly West Branch",
    "thessaly-volos": "Thessaly East Branch",
    "western-macedonia": "Western Macedonia Branch",
}



def _record_min_corridor_distance(
    distances: Dict[str, float],
    raw_cid: str,
    dist_m: float,
) -> None:
    """Update minimum finite perpendicular distance for a normalized corridor key."""
    if not math.isfinite(dist_m):
        return
    norm_key = _normalize_corridor_key(raw_cid) or raw_cid
    prev = distances.get(norm_key)
    if prev is None or dist_m < prev:
        distances[norm_key] = dist_m


def _collect_polyline_object_distances(
    pt: GeoPoint,
    tracks_data: Dict[str, Any],
) -> Dict[str, float]:
    """Compute distances for TrackPolyline mappings exposing project_point()."""
    distances: Dict[str, float] = {}
    for cid, track_obj in tracks_data.items():
        if not hasattr(track_obj, "project_point"):
            continue
        try:
            _, dist_m, _ = track_obj.project_point(pt)
        except (ValueError, TypeError, AttributeError) as exc:
            logger.debug("Track projection failed for corridor %s: %s", cid, exc)
            continue
        key = str(getattr(track_obj, "corridor_id", cid) or cid)
        _record_min_corridor_distance(distances, key, dist_m)
    return distances


def _collect_track_distances(
    pt: GeoPoint,
    tracks_data: Dict[str, Any],
) -> Dict[str, float]:
    """Compute minimum perpendicular distance in meters from pt to each corridor in tracks_data."""
    # Case 1: Dict[str, TrackPolyline] (from load_tracks)
    if any(hasattr(v, "project_point") for v in tracks_data.values()):
        return _collect_polyline_object_distances(pt, tracks_data)

    distances: Dict[str, float] = {}

    # Case 2: Dict containing "corridors" key (from raw tracks.json)
    raw_corridors = tracks_data.get("corridors")
    if isinstance(raw_corridors, list):
        for c in raw_corridors:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or "")
            if cid:
                _record_min_corridor_distance(
                    distances, cid, _min_distance_to_raw_segments(pt, c.get("segments", []))
                )
        return distances

    # Case 3: Generic mapping of objects with points list
    for cid, obj in tracks_data.items():
        pts = getattr(obj, "points", None)
        if not (pts and isinstance(pts, list) and len(pts) >= 2):
            continue
        best_for_c = min(
            project_point_to_segment(pt, pts[k - 1], pts[k])[1]
            for k in range(1, len(pts))
        )
        key = str(getattr(obj, "corridor_id", cid) or cid)
        _record_min_corridor_distance(distances, key, best_for_c)

    return distances


def _min_distance_to_raw_segments(pt: GeoPoint, segments: Any) -> float:
    """Compute minimum perpendicular distance from pt to raw tracks.json segment lists."""
    best = float("inf")
    if not isinstance(segments, list):
        return best
    for seg in segments:
        if not isinstance(seg, list) or len(seg) < 2:
            continue
        for k in range(1, len(seg)):
            p0 = GeoPoint(lat=float(seg[k - 1][0]), lng=float(seg[k - 1][1]))
            p1 = GeoPoint(lat=float(seg[k][0]), lng=float(seg[k][1]))
            _, dist_m = project_point_to_segment(pt, p0, p1)
            if dist_m < best:
                best = dist_m
    return best


def _find_nearest_track_corridor_candidates(
    pt: GeoPoint,
    tracks_data: Dict[str, Any],
    allowed_corridors: Optional[FrozenSet[str]] = None,
    max_snap_distance_m: float = 1500.0,
    tie_epsilon_m: float = 50.0,
) -> Tuple[Optional[str], float, Tuple[str, ...]]:
    """Find nearest corridor(s) within max_snap_distance_m, returning tied candidates within tie_epsilon_m."""
    distances = _collect_track_distances(pt, tracks_data)
    filtered = [
        (cid, d)
        for cid, d in distances.items()
        if (allowed_corridors is None or cid in allowed_corridors)
    ]
    if not filtered:
        return None, float("inf"), ()

    filtered.sort(key=lambda item: (item[1], item[0]))
    best_cid, best_dist_m = filtered[0]
    if best_dist_m > max_snap_distance_m:
        return best_cid, best_dist_m, ()

    tied = tuple(cid for cid, d in filtered if d <= (best_dist_m + tie_epsilon_m))
    return best_cid, best_dist_m, tied


def _find_nearest_track_corridor(
    pt: GeoPoint,
    tracks_data: Dict[str, Any],
) -> Tuple[Optional[str], float]:
    """Find the nearest track corridor and distance in meters to a geographic point."""
    best_cid, best_dist_m, _ = _find_nearest_track_corridor_candidates(
        pt, tracks_data, allowed_corridors=None, max_snap_distance_m=float("inf")
    )
    return best_cid, best_dist_m


def _disambiguate_corridor_by_route_metadata(
    train: Any,
    candidates: Sequence[str],
) -> Optional[str]:
    """Break shared-trunk or macro-family corridor ties using origin/destination/next_station."""
    if not candidates or train is None:
        return None
    parts = [
        str(getattr(train, attr, "") or "").strip()
        for attr in ("destination", "origin", "next_station")
    ]
    combined = " ".join(p for p in parts if p)
    if not combined:
        return None

    clean_meta = _fold_corridor_token(combined)
    candidate_set = set(candidates)

    # Check specific branch keywords in priority order (single-track branches before mainline)
    for canonical_id, keywords in _SPECIFIC_CORRIDOR_KEYWORDS:
        if canonical_id in candidate_set and any(k in clean_meta for k in keywords):
            return canonical_id

    if "pathe-mainline" in candidate_set and any(k in clean_meta for k in _PATHE_ROUTE_KEYWORDS):
        return "pathe-mainline"

    return None


def _snap_point_to_corridor(
    pt: Optional[GeoPoint],
    train: Any,
    td: Optional[Dict[str, Any]],
    allowed_corridors: Optional[FrozenSet[str]],
    max_snap_distance_m: float,
) -> Optional[str]:
    """Snap a geographic point to the nearest allowed corridor, breaking ties via route metadata."""
    if pt is None or not td or not isinstance(td, dict):
        return None
    best_cid, best_dist_m, tied = _find_nearest_track_corridor_candidates(
        pt,
        td,
        allowed_corridors=allowed_corridors,
        max_snap_distance_m=max_snap_distance_m,
    )
    if best_cid is None or best_dist_m > max_snap_distance_m:
        return None
    if len(tied) > 1:
        tie_winner = _disambiguate_corridor_by_route_metadata(train, tied)
        if tie_winner is not None:
            return tie_winner
    return _normalize_corridor_key(best_cid) or best_cid


def resolve_train_corridor(
    train: Any,
    tracks_data: Optional[Dict[str, Any]] = None,
    max_snap_distance_m: float = 1500.0,
) -> str:
    """Resolve the operational railway corridor for a train using metadata and track projection.

    Resolution order:
    1. Unambiguous canonical corridor tags (single-track branches checked before mainlines).
    2. Ambiguous macro family tags ('PROASTIAKOS', 'THESSALY', 'NORTHERN') -> family-scoped
       geometric track snapping with route-metadata tie-breaking, then route-metadata fallback,
       then full-network snapping, finally falling back to the family key (never pathe-mainline).
    3. Absent/empty tags -> full-network geometric track snapping with route-metadata tie-breaking
       or 'unassigned' if outside max_snap_distance_m.
    4. Unrecognized tags -> full-network geometric snapping, falling back to normalized tag.

    Args:
        train: Train position object (must have lat, lng, and optional corridor).
        tracks_data: Track network data (either dict of TrackPolyline or dict from tracks.json).
        max_snap_distance_m: Maximum perpendicular distance in meters to snap to track.

    Returns:
        Canonical corridor identifier, macro family fallback, or 'unassigned'.
    """
    raw_cid = getattr(train, "corridor", None)
    norm_cid = _normalize_corridor_key(str(raw_cid)) if raw_cid else None

    if norm_cid and norm_cid in CANONICAL_CORRIDOR_IDS:
        return norm_cid

    pt: Optional[GeoPoint] = None
    if hasattr(train, "lat") and hasattr(train, "lng"):
        try:
            lat_f = float(train.lat)
            lng_f = float(train.lng)
            if math.isfinite(lat_f) and math.isfinite(lng_f):
                pt = GeoPoint(lat=lat_f, lng=lng_f)
        except (ValueError, TypeError):
            pt = None

    td = tracks_data if tracks_data is not None else _get_default_tracks_data()
    family_candidates = AMBIGUOUS_CORRIDOR_FAMILIES.get(norm_cid) if norm_cid else None

    if family_candidates is not None:
        snapped_fam = _snap_point_to_corridor(
            pt, train, td, allowed_corridors=family_candidates, max_snap_distance_m=max_snap_distance_m
        )
        if snapped_fam is not None:
            return snapped_fam
        meta_match = _disambiguate_corridor_by_route_metadata(train, tuple(sorted(family_candidates)))
        if meta_match is not None:
            return meta_match
        snapped_any = _snap_point_to_corridor(
            pt, train, td, allowed_corridors=None, max_snap_distance_m=max_snap_distance_m
        )
        if snapped_any is not None:
            return snapped_any
        return norm_cid if norm_cid else "unassigned"

    snapped = _snap_point_to_corridor(
        pt, train, td, allowed_corridors=None, max_snap_distance_m=max_snap_distance_m
    )
    if snapped is not None:
        return snapped

    if norm_cid:
        return norm_cid
    return "unassigned"


# Known Hellenic Railways corridor keywords and aliases for corridor filtering
_PROAST_CORRIDORS: Tuple[str, ...] = (
    "PROASTIAKOS",
    "PROASTIAKOS_ATH",
    "PIRAIR",
    "KIATO",
    "AERODROMIO",
    "AIRPORT",
    "CHALKIDA",
)
_PATHE_CORRIDORS: Tuple[str, ...] = ("PATHE", "E85", "MAINLINE")
_NORTHERN_CORRIDORS: Tuple[str, ...] = (
    "NORTHERN",
    "MACEDONIA",
    "THRACE",
    "STRYMONAS",
    "ALEX",
    "IDOMENI",
)
_THESSALY_CORRIDORS: Tuple[str, ...] = ("THESSALY", "VOLOS", "KALAMBAKA")
_PROAST_STATIONS: Tuple[str, ...] = (
    "ΑΕΡΟΔΡΟΜΙΟ",
    "ΚΙΑΤΟ",
    "ΧΑΛΚΙΔΑ",
    "ΛΙΟΣΙΑ",
    "ΝΕΡΑΤΖΙΩΤΙΣΣΑ",
)
_NORTHERN_STATIONS: Tuple[str, ...] = (
    "ΣΕΡΡΕΣ",
    "ΔΡΑΜΑ",
    "ΞΑΝΘΗ",
    "ΚΟΜΟΤΗΝΗ",
    "ΑΛΕΞΑΝΔΡΟΥΠΟΛΗ",
    "ΦΛΩΡΙΝΑ",
    "ΕΔΕΣΣΑ",
)
_THESSALY_STATIONS: Tuple[str, ...] = ("ΒΟΛΟΣ", "ΚΑΛΑΜΠΑΚΑ", "ΚΑΡΔΙΤΣΑ", "ΤΡΙΚΑΛΑ")


def _matches_explicit_corridor_tag(corridor: str, target: str) -> bool:
    """Match when telemetry record includes an explicit corridor string."""
    if target in corridor:
        return True
    if any(c in corridor for c in _PROAST_CORRIDORS):
        return target in ("PROASTIAKOS", "PROASTIAKOS_ATH", "SUBURBAN")
    if any(c in corridor for c in _PATHE_CORRIDORS):
        return target in ("PATHE", "PATHE_MAINLINE", "MAINLINE")
    if any(c in corridor for c in _NORTHERN_CORRIDORS):
        return target in ("NORTHERN", "NORTHERN_GREECE", "NORTH")
    if any(c in corridor for c in _THESSALY_CORRIDORS):
        return target in ("THESSALY",)
    return False


def _has_station_keyword(
    origin: str,
    destination: str,
    next_station: str,
    keywords: Tuple[str, ...],
) -> bool:
    """Return True if any station keyword appears in origin, destination, or next_station."""
    return any(
        st in origin or st in destination or st in next_station
        for st in keywords
    )


def _train_matches_corridor(p: TrainPosition, target: str) -> bool:
    """Check if train position belongs to target corridor filter."""
    target = target.strip().upper()
    corridor = (p.corridor or "").strip().upper()

    if corridor:
        return _matches_explicit_corridor_tag(corridor, target)

    service_type = (p.service_type or "").strip().upper()
    train_type = (p.train_type or "").strip().upper()
    origin = (p.origin or "").strip().upper()
    destination = (p.destination or "").strip().upper()
    next_station = (p.next_station or "").strip().upper()

    has_coords = abs(p.lat) > 1e-9 or abs(p.lng) > 1e-9
    pt = GeoPoint(lat=p.lat, lng=p.lng) if has_coords else None

    combined_type = f"{service_type} {train_type}"
    is_suburban = (
        "SUBURBAN" in combined_type
        or "PROAST" in combined_type
        or _has_station_keyword(origin, destination, next_station, _PROAST_STATIONS)
    )
    is_intercity = "INTERCITY" in combined_type or "IC" in service_type or "IC" in train_type

    if target in ("PROASTIAKOS", "PROASTIAKOS_ATH", "SUBURBAN"):
        return is_suburban or (
            not is_intercity and pt is not None and PROASTIAKOS_PRESET.contains(pt)
        )

    if target in ("PATHE", "PATHE_MAINLINE", "MAINLINE"):
        return is_intercity or (
            not is_suburban and pt is not None and PATHE_PRESET.contains(pt)
        )

    if target in ("NORTHERN", "NORTHERN_GREECE", "NORTH") and not is_suburban:
        return _has_station_keyword(origin, destination, next_station, _NORTHERN_STATIONS) or (
            pt is not None and NORTHERN_GREECE_PRESET.contains(pt)
        )

    if target in ("THESSALY",) and not is_suburban:
        return _has_station_keyword(origin, destination, next_station, _THESSALY_STATIONS)

    return False


def _ghost_matches_corridor(ghost: GhostTrain, target: str) -> bool:
    """Check if a coordinate-less ghost run matches a corridor filter."""
    norm_target = target.strip().upper()
    corridor = (ghost.corridor or "").strip().upper()
    if corridor:
        return _matches_explicit_corridor_tag(corridor, norm_target)

    service_type = (ghost.service_type or "").strip().upper()
    category = (ghost.category or "").strip().upper()
    origin = (ghost.origin or "").strip().upper()
    destination = (ghost.destination or "").strip().upper()

    combined_type = f"{service_type} {category}"
    is_suburban = (
        "SUBURBAN" in combined_type
        or "PROAST" in combined_type
        or "ΠΡΟΑΣΤ" in combined_type
        or _has_station_keyword(origin, destination, "", _PROAST_STATIONS)
    )
    is_intercity = "INTERCITY" in combined_type or "IC" in service_type

    if norm_target in ("PROASTIAKOS", "PROASTIAKOS_ATH", "SUBURBAN"):
        return is_suburban
    if norm_target in ("PATHE", "PATHE_MAINLINE", "MAINLINE"):
        return is_intercity
    if norm_target in ("NORTHERN", "NORTHERN_GREECE", "NORTH") and not is_suburban:
        return _has_station_keyword(origin, destination, "", _NORTHERN_STATIONS)
    if norm_target in ("THESSALY",) and not is_suburban:
        return _has_station_keyword(origin, destination, "", _THESSALY_STATIONS)
    return False



