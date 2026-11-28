"""Pure-stdlib geospatial primitives, track polylines, and station indexing (Layer 2)."""

import bisect
from dataclasses import dataclass
import difflib
import math
from typing import Dict, List, Optional, Sequence, Tuple
import unicodedata

EARTH_RADIUS_KM = 6371.0
EARTH_RADIUS_M = 6371000.0
KM_PER_DEGREE_LAT: float = 111.32
DEFAULT_SNAP_THRESHOLD_M = 1500.0

@dataclass(frozen=True)
class GeoPoint:
    """Geographic coordinate in decimal degrees (WGS84).

    Attributes:
        lat: Latitude in decimal degrees (e.g. 37.9838 for Athens).
        lng: Longitude in decimal degrees (e.g. 23.7275 for Athens).
    """
    lat: float
    lng: float



def haversine_distance_km(a: GeoPoint, b: GeoPoint) -> float:
    """Calculate the great-circle distance between two WGS84 GeoPoints in kilometers.

    Uses the Haversine formula with mean spherical Earth radius R = 6371.0 km.

    Args:
        a: Origin geographic coordinate (lat, lng).
        b: Destination geographic coordinate (lat, lng).

    Returns:
        Great-circle distance in kilometers (non-negative float).
    """
    phi1 = math.radians(a.lat)
    phi2 = math.radians(b.lat)
    delta_phi = math.radians(b.lat - a.lat)
    delta_lambda = math.radians(b.lng - a.lng)

    sin_dphi = math.sin(delta_phi / 2.0)
    sin_dlng = math.sin(delta_lambda / 2.0)
    h = sin_dphi * sin_dphi + math.cos(phi1) * math.cos(phi2) * sin_dlng * sin_dlng
    h = min(1.0, max(0.0, h))
    return 2.0 * EARTH_RADIUS_KM * math.atan2(math.sqrt(h), math.sqrt(1.0 - h))



@dataclass(frozen=True)
class BoundingBox:
    """Geographic rectangular bounding box.

    Attributes:
        min_lat: Southernmost latitude in degrees.
        max_lat: Northernmost latitude in degrees.
        min_lng: Westernmost longitude in degrees.
        max_lng: Easternmost longitude in degrees.
    """
    min_lat: float
    max_lat: float
    min_lng: float
    max_lng: float

    @property
    def center(self) -> GeoPoint:
        """Calculate the geographic center point of the bounding box."""
        return GeoPoint(
            lat=(self.min_lat + self.max_lat) / 2.0,
            lng=(self.min_lng + self.max_lng) / 2.0,
        )

    @property
    def span_lat(self) -> float:
        """Total latitude span in degrees."""
        return self.max_lat - self.min_lat

    @property
    def span_lng(self) -> float:
        """Total longitude span in degrees."""
        return self.max_lng - self.min_lng

    def contains(self, point: GeoPoint) -> bool:
        """Check if a geographic point lies inside the bounding box."""
        return (
            self.min_lat <= point.lat <= self.max_lat
            and self.min_lng <= point.lng <= self.max_lng
        )



def haversine_distance(p1: GeoPoint, p2: GeoPoint) -> float:
    """Calculate the great-circle distance between two GeoPoints in meters.

    Uses the standard Haversine formula on a spherical Earth model.
    """
    phi1 = math.radians(p1.lat)
    phi2 = math.radians(p2.lat)
    delta_phi = math.radians(p2.lat - p1.lat)
    delta_lambda = math.radians(p2.lng - p1.lng)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    # Clamp to avoid precision issues outside [0, 1]
    a = min(1.0, max(0.0, a))
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return EARTH_RADIUS_M * c


def calculate_bearing(p1: GeoPoint, p2: GeoPoint) -> float:
    """Calculate the forward azimuth / heading from p1 to p2 in degrees [0, 360).

    0° indicates North, 90° East, 180° South, 270° West.
    """
    phi1 = math.radians(p1.lat)
    phi2 = math.radians(p2.lat)
    delta_lambda = math.radians(p2.lng - p1.lng)

    y = math.sin(delta_lambda) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - (
        math.sin(phi1) * math.cos(phi2) * math.cos(delta_lambda)
    )

    bearing = math.degrees(math.atan2(y, x))
    return (bearing + 360.0) % 360.0


def project_point_to_segment(
    point: GeoPoint, p0: GeoPoint, p1: GeoPoint
) -> Tuple[GeoPoint, float]:
    """Orthogonally project a geographic point onto a line segment [p0, p1].

    Uses a local Equirectangular tangent-plane approximation scaled at the
    segment's mean latitude to compute the clamped projection parameter
    t in [0.0, 1.0], the interpolated GeoPoint on [p0, p1], and the
    perpendicular distance in meters.

    Args:
        point: Query geographic coordinate (lat, lng).
        p0: Segment start coordinate (lat, lng).
        p1: Segment end coordinate (lat, lng).

    Returns:
        Tuple of (snapped_geopoint, perpendicular_distance_m).
    """
    mean_lat_rad = math.radians((p0.lat + p1.lat) * 0.5)
    m_per_deg_lat = (math.pi / 180.0) * EARTH_RADIUS_M
    m_per_deg_lng = m_per_deg_lat * math.cos(mean_lat_rad)

    ux = (p1.lng - p0.lng) * m_per_deg_lng
    uy = (p1.lat - p0.lat) * m_per_deg_lat

    vx = (point.lng - p0.lng) * m_per_deg_lng
    vy = (point.lat - p0.lat) * m_per_deg_lat

    seg_len_sq = ux * ux + uy * uy
    if seg_len_sq <= 1e-12:
        return p0, math.hypot(vx, vy)

    t = (vx * ux + vy * uy) / seg_len_sq
    t = max(0.0, min(1.0, t))

    snapped_lat = p0.lat + t * (p1.lat - p0.lat)
    snapped_lng = p0.lng + t * (p1.lng - p0.lng)

    dx = vx - t * ux
    dy = vy - t * uy
    perp_dist_m = math.hypot(dx, dy)

    return GeoPoint(lat=snapped_lat, lng=snapped_lng), perp_dist_m



@dataclass(frozen=True)
class StationNode:
    """Represents a physical railway station node.

    Attributes:
        id: Unique uppercase station identifier (e.g. 'ATH', 'SKG').
        code: Official numerical station code.
        name_el: Station name in Greek.
        name_en: Station name in Latin/English transliteration.
        point: WGS84 geographic coordinate.
        corridor: Primary railway corridor identifier.
        is_hub: Flag indicating major interchange or terminal station.
        altitude_m: Altitude in meters above sea level (optional).
    """

    id: str
    code: str
    name_el: str
    name_en: str
    point: GeoPoint
    corridor: str
    is_hub: bool
    altitude_m: Optional[float] = None


@dataclass
class TrackPolyline:
    """Represents a continuous track polyline with precomputed cumulative distances.

    Attributes:
        corridor_id: Unique corridor key (e.g. 'pathe-mainline').
        name: Human-readable corridor name.
        points: Ordered sequence of GeoPoint coordinates.
        cumulative_distances_m: Precomputed cumulative distance array in meters.
        total_length_m: Total length of the track polyline in meters.
    """

    corridor_id: str
    name: str
    points: List[GeoPoint]
    cumulative_distances_m: List[float]
    total_length_m: float
    double_track: bool = False

    @classmethod
    def from_coordinates(
        cls,
        corridor_id: str,
        name: str,
        coords: List[Tuple[float, float]],
        double_track: bool = False,
    ) -> "TrackPolyline":
        """Construct a TrackPolyline from a list of (lat, lng) tuples."""
        if len(coords) < 2:
            raise ValueError("A track polyline requires at least 2 coordinate points.")

        points = [GeoPoint(lat=c[0], lng=c[1]) for c in coords]
        cum_dist = [0.0]
        running_dist = 0.0

        for i in range(1, len(points)):
            d = haversine_distance(points[i - 1], points[i])
            running_dist += d
            cum_dist.append(running_dist)

        return cls(
            corridor_id=corridor_id,
            name=name,
            points=points,
            cumulative_distances_m=cum_dist,
            total_length_m=running_dist,
            double_track=double_track,
        )

    def interpolate_at_distance(self, distance_m: float) -> Tuple[GeoPoint, float]:
        """Interpolate geographic coordinate and tangent heading at a given distance.

        Args:
            distance_m: Distance along polyline from start in meters.

        Returns:
            Tuple of (GeoPoint, heading_degrees).
        """
        # Clamp distance within [0, total_length_m]
        d = max(0.0, min(self.total_length_m, distance_m))

        if d <= 0.0:
            heading = calculate_bearing(self.points[0], self.points[1])
            return self.points[0], heading

        if d >= self.total_length_m:
            heading = calculate_bearing(self.points[-2], self.points[-1])
            return self.points[-1], heading

        # Find segment index using binary search
        idx = bisect.bisect_right(self.cumulative_distances_m, d)
        seg_idx = max(0, idx - 1)
        next_idx = min(len(self.points) - 1, seg_idx + 1)

        d0 = self.cumulative_distances_m[seg_idx]
        d1 = self.cumulative_distances_m[next_idx]
        seg_len = d1 - d0

        if seg_len <= 1e-6:
            heading = calculate_bearing(self.points[seg_idx], self.points[next_idx])
            return self.points[seg_idx], heading

        alpha = (d - d0) / seg_len
        p0 = self.points[seg_idx]
        p1 = self.points[next_idx]

        lat = p0.lat + alpha * (p1.lat - p0.lat)
        lng = p0.lng + alpha * (p1.lng - p0.lng)
        heading = calculate_bearing(p0, p1)

        return GeoPoint(lat=lat, lng=lng), heading

    def project_point(self, point: GeoPoint) -> Tuple[GeoPoint, float, float]:
        """Project a geographic coordinate onto the closest segment of this polyline.

        Args:
            point: Query GeoPoint (lat, lng) to project onto the track.

        Returns:
            Tuple of (snapped_point, perpendicular_distance_m, segment_heading_deg).
        """
        best_point = self.points[0]
        best_dist_m = float("inf")
        best_heading = (
            calculate_bearing(self.points[0], self.points[1])
            if len(self.points) > 1
            else 0.0
        )

        for i in range(1, len(self.points)):
            p0 = self.points[i - 1]
            p1 = self.points[i]
            snapped_pt, dist_m = project_point_to_segment(point, p0, p1)
            if dist_m < best_dist_m:
                best_dist_m = dist_m
                best_point = snapped_pt
                best_heading = calculate_bearing(p0, p1)

        return best_point, best_dist_m, best_heading


def snap_to_track_network(
    point: GeoPoint,
    tracks: Sequence[TrackPolyline],
    corridor_hint: Optional[str] = None,
    max_snap_distance_m: float = DEFAULT_SNAP_THRESHOLD_M,
) -> GeoPoint:
    """Snap a geographic coordinate to the nearest track polyline if within threshold.

    Evaluates orthogonal projection across the provided track polylines and returns
    the snapped centerline coordinate if the minimum perpendicular distance is within
    max_snap_distance_m. If no track segment lies within the threshold (or tracks is
    empty), returns the original GeoPoint unmodified.

    Args:
        point: Raw geographic coordinate (lat, lng).
        tracks: Sequence of available TrackPolyline corridors.
        corridor_hint: Optional corridor ID or name hint. Even when provided, all
            tracks are checked if the hinted corridor is not an exact ID match or if
            a closer shared-trunk segment exists within threshold.
        max_snap_distance_m: Maximum perpendicular distance in meters allowed for
            snapping (defaults to 1500.0m).

    Returns:
        Snapped GeoPoint on the nearest track segment, or unmodified point.
    """
    if not tracks or max_snap_distance_m < 0.0:
        return point

    best_point = point
    best_dist_m = float("inf")

    if corridor_hint:
        hint_lower = corridor_hint.strip().lower()
        hinted_tracks = [
            t
            for t in tracks
            if t.corridor_id.lower() == hint_lower
            or hint_lower in t.corridor_id.lower()
        ]
        for track in hinted_tracks:
            snapped_pt, dist_m, _ = track.project_point(point)
            if dist_m < best_dist_m:
                best_dist_m = dist_m
                best_point = snapped_pt
        if best_dist_m <= max_snap_distance_m:
            return best_point

    for track in tracks:
        snapped_pt, dist_m, _ = track.project_point(point)
        if dist_m < best_dist_m:
            best_dist_m = dist_m
            best_point = snapped_pt

    if best_dist_m <= max_snap_distance_m:
        return best_point
    return point



def normalize_station_key(name: str) -> str:
    """Normalize a station identifier or Greek/Latin name for diacritic-insensitive lookup.

    Strips Unicode combining accents/tonos (NFD category 'Mn'), converts to lowercase,
    and collapses surrounding whitespace.

    Args:
        name: Raw station name, code, or identifier.

    Returns:
        Normalized lookup key string.
    """
    if not name:
        return ""
    decomposed = unicodedata.normalize("NFD", name.strip())
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped).casefold().strip()


def build_station_index(stations: Sequence[StationNode]) -> Dict[str, StationNode]:
    """Build a multi-key lookup dictionary mapping Greek, English, ID, and alias keys to StationNode.

    Args:
        stations: Sequence of StationNode objects.

    Returns:
        Dictionary mapping normalized keys to their corresponding StationNode.
    """
    index: Dict[str, StationNode] = {}
    for stn in stations:
        candidates: List[str] = [stn.id, stn.code, stn.name_el, stn.name_en]
        for raw_name in (stn.name_el, stn.name_en):
            if "(" in raw_name:
                base = raw_name.split("(", 1)[0].strip()
                if base:
                    candidates.append(base)
            if "-" in raw_name:
                for part in raw_name.split("-"):
                    part_clean = part.strip()
                    if len(part_clean) >= 3:
                        candidates.append(part_clean)

        for candidate in candidates:
            key = normalize_station_key(candidate)
            if key and key not in index:
                index[key] = stn

        if stn.id.upper() == "AIA":
            for alias in ("αεροδρομιο", "airport", "athens airport"):
                if alias not in index:
                    index[alias] = stn

    return index



def compute_forward_bearing(p1: GeoPoint, p2: GeoPoint) -> float:
    """Compute spherical forward azimuth bearing in degrees [0.0, 360.0) from p1 to p2.

    Args:
        p1: Origin geographic point.
        p2: Destination geographic point.

    Returns:
        Forward bearing angle in degrees [0.0, 360.0), where 0 is North, 90 is East.
    """
    phi1 = math.radians(p1.lat)
    phi2 = math.radians(p2.lat)
    delta_lambda = math.radians(p2.lng - p1.lng)

    x = math.sin(delta_lambda) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(delta_lambda)
    bearing = (math.degrees(math.atan2(x, y)) + 360.0) % 360.0
    return bearing


def compute_relative_heading_delta(course1: float, course2: float) -> float:
    """Compute normalized angular divergence between two heading vectors in degrees [0.0, 180.0].

    Args:
        course1: Heading angle in degrees for first train.
        course2: Heading angle in degrees for second train.

    Returns:
        Absolute normalized divergence angle in [0.0, 180.0].
    """
    diff = abs(course1 - course2) % 360.0
    return min(diff, 360.0 - diff)


def compute_closing_velocity_kmh(
    p1: GeoPoint,
    speed1_kmh: float,
    course1_deg: float,
    p2: GeoPoint,
    speed2_kmh: float,
    course2_deg: float,
) -> float:
    """Compute mutual closing velocity in km/h between two trains using line-of-sight vector projection.

    A positive value indicates the trains are moving toward each other (distance decreasing).
    A non-positive value indicates the distance between them is constant or expanding.

    Args:
        p1: Location of first train.
        speed1_kmh: Ground velocity of first train in km/h.
        course1_deg: Heading angle of first train in degrees.
        p2: Location of second train.
        speed2_kmh: Ground velocity of second train in km/h.
        course2_deg: Heading angle of second train in degrees.

    Returns:
        Closing velocity in km/h.
    """
    b12 = compute_forward_bearing(p1, p2)
    b21 = compute_forward_bearing(p2, p1)

    alpha1 = compute_relative_heading_delta(course1_deg, b12)
    alpha2 = compute_relative_heading_delta(course2_deg, b21)

    v1_proj = speed1_kmh * math.cos(math.radians(alpha1))
    v2_proj = speed2_kmh * math.cos(math.radians(alpha2))

    return v1_proj + v2_proj




GREECE_PRESET = BoundingBox(
    min_lat=37.50,
    max_lat=41.55,
    min_lng=20.90,
    max_lng=26.65,
)

PROASTIAKOS_PRESET = BoundingBox(
    min_lat=37.82,
    max_lat=38.22,
    min_lng=22.65,
    max_lng=24.08,
)

PATHE_PRESET = BoundingBox(
    min_lat=37.88,
    max_lat=40.72,
    min_lng=22.10,
    max_lng=24.10,
)

NORTHERN_GREECE_PRESET = BoundingBox(
    min_lat=40.40,
    max_lat=41.55,
    min_lng=21.20,
    max_lng=26.65,
)
