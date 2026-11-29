"""Security, packaging, and CSP shell tests for F-8.4 Phase 2 (TC-F84-P2-01..06)."""

import gzip
from importlib import resources
from pathlib import Path
import re
import unittest
import urllib.error
import urllib.request
from typing import Dict, Optional, Tuple

from railmon.http.web.assets import get_spa_html
from railmon.http.web.daemon import WebMapServer
from railmon.http.web.models import ServerConfig
from railmon.http.web.sse import SSEBroadcaster
from railmon.http.web.static_assets import STATIC_ASSET_MIME, StaticAssetCache
from railmon.store.telemetry_store import TelemetryStore

REPO_ROOT = Path(__file__).resolve().parent.parent


def _http_req(
    port: int,
    path: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    url = f"http://127.0.0.1:{port}{path}"
    req = urllib.request.Request(url, method=method, headers=headers or {})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5.0) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


class TestWebStaticShellPhase2(unittest.TestCase):
    """Verify allowlisted /static/ serving, traversal defense, nonce CSP, and XSS hygiene."""

    def setUp(self) -> None:
        self.store = TelemetryStore()
        self.broadcaster = SSEBroadcaster(max_clients=4)
        self.server = WebMapServer(
            server_address=("127.0.0.1", 0),
            store=self.store,
            broadcaster=self.broadcaster,
            config=ServerConfig(host="127.0.0.1", port=8080),
        )
        self.server.start(background=True)
        self.port = self.server.server_port

    def tearDown(self) -> None:
        self.server.stop()

    def test_tc_f84_p2_01_static_assets_etag_304_and_gzip(self) -> None:
        """TC-F84-P2-01: /static/<file> serves allowlisted assets with MIME, ETag, 304, and gzip."""
        for fname, expected_mime in STATIC_ASSET_MIME.items():
            code, hdrs, body = _http_req(self.port, f"/static/{fname}")
            self.assertEqual(code, 200, f"Failed to fetch /static/{fname}")
            self.assertEqual(hdrs.get("Content-Type"), expected_mime)
            self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
            etag = hdrs.get("ETag", "")
            self.assertTrue(etag.startswith('"') and etag.endswith('"'))
            self.assertGreater(len(body), 100)

            code_304, _, body_304 = _http_req(
                self.port, f"/static/{fname}", headers={"If-None-Match": etag}
            )
            self.assertEqual(code_304, 304)
            self.assertEqual(body_304, b"")

        code_gz, hdrs_gz, body_gz = _http_req(
            self.port, "/static/store.js", headers={"Accept-Encoding": "gzip"}
        )
        self.assertEqual(code_gz, 200)
        self.assertEqual(hdrs_gz.get("Content-Encoding"), "gzip")
        self.assertIn(b"RailmonStore", gzip.decompress(body_gz))

    def test_tc_f84_p2_02_static_path_traversal_rejected(self) -> None:
        """TC-F84-P2-02: Path traversal and unknown static filenames are rejected cleanly."""
        for bad_path in (
            "/static/../assets.py",
            "/static/%2e%2e/daemon.py",
            "/static/..%5cdaemon.py",
            "/static/sub/shell.js",
            "/static/nonexistent.js",
        ):
            code, _, _ = _http_req(self.port, bad_path)
            self.assertIn(code, (400, 404), f"Expected 400/404 for {bad_path}, got {code}")

    def test_tc_f84_p2_03_root_csp_nonce_and_script_tags(self) -> None:
        """TC-F84-P2-03: GET / emits strict per-request CSP nonce matching all /static/*.js tags."""
        code, hdrs, body = _http_req(self.port, "/")
        self.assertEqual(code, 200)
        csp = hdrs.get("Content-Security-Policy", "")
        m = re.search(r"script-src\s+[^;]*'nonce-([^']+)'", csp)
        self.assertIsNotNone(m, f"Missing script-src nonce in CSP: {csp}")
        assert m is not None
        nonce = m.group(1)
        self.assertNotIn("'unsafe-inline'", csp.split("script-src")[1].split(";")[0])

        html = body.decode("utf-8")
        for script_name in ("dom_utils.js", "store.js", "router.js", "shell.js"):
            expected_tag = f'<script src="/static/{script_name}" defer nonce="{nonce}"></script>'
            self.assertIn(expected_tag, html)

    def test_tc_f84_p2_04_static_js_xss_hygiene_audit(self) -> None:
        """TC-F84-P2-04: Packaged static JS files contain zero innerHTML, document.write, or eval."""
        static_dir = REPO_ROOT / "railmon" / "http" / "web" / "static"
        js_files = sorted(static_dir.glob("*.js"))
        self.assertEqual(len(js_files), 9)
        for js_file in js_files:
            src = js_file.read_text(encoding="utf-8")
            self.assertNotRegex(src, r"\.innerHTML\s*=", f"innerHTML sink found in {js_file.name}")
            self.assertNotRegex(src, r"document\.write\s*\(", f"document.write found in {js_file.name}")
            self.assertNotRegex(src, r"\beval\s*\(", f"eval() found in {js_file.name}")

    def test_tc_f84_p2_05_spa_shell_has_six_views_and_nav_rail(self) -> None:
        """TC-F84-P2-05: get_spa_html() renders the 6-tab navigation rail and view containers."""
        html = get_spa_html()
        self.assertIn('href="/static/shell.css"', html)
        self.assertIn('id="railmon-nav"', html)
        for route in ("map", "fleet", "stations", "safety", "analytics", "ops"):
            self.assertIn(f'data-route="{route}"', html)
        for view in ("fleet", "stations", "safety", "analytics", "ops"):
            self.assertIn(f'data-view="{view}"', html)

    def test_tc_f84_p2_06_wheel_packaging_and_importlib_resources(self) -> None:
        """TC-F84-P2-06: pyproject.toml packages railmon.http.web.static and importlib.resources loads all."""
        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"railmon.http.web.static"', pyproject)
        self.assertIn('"railmon.http.web.static" = ["*.css", "*.js"]', pyproject)

        pkg_root = resources.files("railmon.http.web.static")
        cache = StaticAssetCache()
        for fname in STATIC_ASSET_MIME:
            data = pkg_root.joinpath(fname).read_bytes()
            self.assertGreater(len(data), 100, f"Empty packaged resource: {fname}")
            self.assertEqual(cache.get_static_response(fname).status, 200)

    def test_tc_f84_p3_01_phase3_view_assets_and_nonce_tags(self) -> None:
        """TC-F84-P3-01..02: Phase 3 views.css and view_*.js are allowlisted, served, and nonce-tagged."""
        code, hdrs, body = _http_req(self.port, "/")
        self.assertEqual(code, 200)
        csp = hdrs.get("Content-Security-Policy", "")
        m = re.search(r"script-src\s+[^;]*'nonce-([^']+)'", csp)
        self.assertIsNotNone(m)
        assert m is not None
        nonce = m.group(1)
        html = body.decode("utf-8")
        self.assertIn('href="/static/views.css"', html)

        view_scripts = (
            ("view_fleet.js", "fleet"),
            ("view_stations.js", "stations"),
            ("view_safety.js", "safety"),
            ("view_analytics.js", "analytics"),
            ("view_ops.js", "ops"),
        )
        for script_name, route_name in view_scripts:
            self.assertIn(
                f'<script src="/static/{script_name}" defer nonce="{nonce}"></script>',
                html,
            )
            sc, _, sbody = _http_req(self.port, f"/static/{script_name}")
            self.assertEqual(sc, 200)
            self.assertIn(
                f"registerView('{route_name}'",
                sbody.decode("utf-8"),
                f"{script_name} missing RailmonRouter.registerView('{route_name}', ...)",
            )


if __name__ == "__main__":
    unittest.main()
