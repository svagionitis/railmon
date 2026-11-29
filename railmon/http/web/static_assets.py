"""Allowlisted importlib.resources static asset loader for railmon web shell (Layer 3)."""

from importlib import resources
from pathlib import Path
import threading
from typing import Dict, Final, Optional

from railmon.http.web.live_api import ApiResponse, json_api_response

__all__ = [
    "STATIC_ASSET_MIME",
    "StaticAssetCache",
    "get_static_asset_response",
    "validate_static_filename",
]

STATIC_ASSET_MIME: Final[Dict[str, str]] = {
    "shell.css": "text/css; charset=utf-8",
    "views.css": "text/css; charset=utf-8",
    "dom_utils.js": "application/javascript; charset=utf-8",
    "store.js": "application/javascript; charset=utf-8",
    "router.js": "application/javascript; charset=utf-8",
    "view_fleet.js": "application/javascript; charset=utf-8",
    "view_stations.js": "application/javascript; charset=utf-8",
    "view_safety.js": "application/javascript; charset=utf-8",
    "view_analytics.js": "application/javascript; charset=utf-8",
    "view_ops.js": "application/javascript; charset=utf-8",
    "shell.js": "application/javascript; charset=utf-8",
}

_STATIC_DIR: Final[Path] = Path(__file__).resolve().parent / "static"
_TRAVERSAL_MARKERS: Final[tuple[str, ...]] = ("..", "/", "\\", "\x00", "%")


def _has_traversal_syntax(raw_name: str) -> bool:
    """Return True if raw_name contains directory traversal or separator syntax."""
    return any(marker in raw_name for marker in _TRAVERSAL_MARKERS)


def validate_static_filename(raw_name: str) -> Optional[str]:
    """Validate raw static filename against the strict basename allowlist."""
    if not raw_name or _has_traversal_syntax(raw_name):
        return None
    if raw_name in STATIC_ASSET_MIME:
        return raw_name
    return None


class StaticAssetCache:
    """Thread-safe in-memory cache for packaged railmon.http.web.static assets."""

    def __init__(self, static_dir: Path = _STATIC_DIR) -> None:
        self._static_dir = static_dir
        self._lock = threading.Lock()
        self._cache: Dict[str, bytes] = {}

    def _read_asset_bytes(self, filename: str) -> Optional[bytes]:
        """Load asset bytes via importlib.resources with filesystem fallback."""
        if self._static_dir == _STATIC_DIR:
            try:
                res = resources.files("railmon.http.web.static").joinpath(filename)
                return res.read_bytes()
            except (FileNotFoundError, ModuleNotFoundError, OSError):
                pass
        target = self._static_dir / filename
        if not target.is_file():
            return None
        try:
            return target.read_bytes()
        except OSError:
            return None

    def get_static_response(self, raw_name: str) -> ApiResponse:
        """Return an ApiResponse for an allowlisted static asset or 400/404 error."""
        if not raw_name or _has_traversal_syntax(raw_name):
            return json_api_response(400, {"error": 400, "message": "Invalid static asset path"})
        safe_name = validate_static_filename(raw_name)
        if safe_name is None:
            return json_api_response(
                404, {"error": 404, "message": f"Static asset '{raw_name}' not found"}
            )

        with self._lock:
            cached = self._cache.get(safe_name)
        if cached is None:
            loaded = self._read_asset_bytes(safe_name)
            if loaded is None:
                return json_api_response(
                    404, {"error": 404, "message": f"Static asset '{safe_name}' missing"}
                )
            with self._lock:
                self._cache[safe_name] = loaded
            cached = loaded

        return ApiResponse(
            status=200,
            body=cached,
            content_type=STATIC_ASSET_MIME[safe_name],
            extra_headers=(("Cache-Control", "public, max-age=300"),),
        )


_DEFAULT_STATIC_CACHE: StaticAssetCache = StaticAssetCache()


def get_static_asset_response(raw_name: str) -> ApiResponse:
    """Resolve an allowlisted static asset using the module-level StaticAssetCache."""
    return _DEFAULT_STATIC_CACHE.get_static_response(raw_name)
