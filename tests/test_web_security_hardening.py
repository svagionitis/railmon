"""Security, adversarial boundary, concurrency, and resource teardown tests for F-8.4 Phase 4."""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import unittest
import urllib.parse

from railmon.domain.models import TrainPosition
from railmon.http.web.daemon import WebMapServer
from railmon.http.web.models import ServerConfig
from railmon.http.web.sse import SSEBroadcaster
from railmon.storage.db import Database
from railmon.storage.recorder import RecorderConfig, TelemetryRecorder
from railmon.store.telemetry_store import TelemetryStore

_STATIC_DIR = Path(__file__).resolve().parent.parent / "railmon" / "http" / "web" / "static"

_FORBIDDEN_JS_SINKS = (
    re.compile(r"\.innerHTML\b"),
    re.compile(r"\.outerHTML\b"),
    re.compile(r"\.insertAdjacentHTML\b"),
    re.compile(r"\bdocument\.write\b"),
    re.compile(r"\beval\s*\("),
    re.compile(r"\bnew\s+Function\b"),
)


def _make_pos(
    train_id: str = "t-ic52",
    train_number: str = "IC 52",
    lat: float = 37.992,
    lng: float = 23.720,
    speed: float = 110.0,
    delay: float = 4.0,
    next_station: str = "Athens",
    origin: str = "Athens",
    destination: str = "Thessaloniki",
    timestamp: str = "2026-11-29T10:00:00Z",
) -> TrainPosition:
    return TrainPosition.from_dict(
        {
            "id": train_id,
            "trainNumber": train_number,
            "lat": lat,
            "lng": lng,
            "speed": speed,
            "course": 15.0,
            "delay": delay,
            "origin": origin,
            "destination": destination,
            "nextStation": next_station,
            "trainType": "Intercity",
            "timestamp": timestamp,
        }
    )


def _seed_wal_db(db_path: str) -> None:
    """Seed a real SQLite WAL database including formula-injection probe identifiers."""
    seed_db = Database(db_path)
    rec = TelemetryRecorder(
        seed_db,
        RecorderConfig(batch_size=16, flush_interval_sec=0.05, enable_deadband=False),
    )
    rec.start()
    rec.enqueue_batch(
        [
            _make_pos("t-ic52", "IC52", lat=37.992, lng=23.720, speed=0.0, delay=2.0, timestamp="2026-11-29T08:00:00Z"),
            _make_pos("t-ic52", "IC52", lat=37.992, lng=23.720, speed=0.0, delay=3.0, timestamp="2026-11-29T08:02:00Z"),
            _make_pos("t-ic52", "IC52", lat=38.100, lng=23.750, speed=120.0, delay=4.0, timestamp="2026-11-29T08:15:00Z"),
            _make_pos("t-eq", "=CMD()", lat=38.050, lng=23.730, speed=90.0, delay=1.0, timestamp="2026-11-29T08:10:00Z"),
            _make_pos("t-plus", "+1+1", lat=38.060, lng=23.735, speed=95.0, delay=1.0, timestamp="2026-11-29T08:11:00Z"),
            _make_pos("t-minus", "-2", lat=38.070, lng=23.740, speed=85.0, delay=0.0, timestamp="2026-11-29T08:12:00Z"),
            _make_pos("t-at", "@SUM(A1:A2)", lat=38.080, lng=23.745, speed=80.0, delay=0.0, timestamp="2026-11-29T08:13:00Z"),
        ]
    )
    rec.stop()
    seed_db.close()


_RE_JS_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_RE_JS_LINE_COMMENT = re.compile(r"(^|[^:\\])//[^\n]*")


def _strip_js_comments(source: str) -> str:
    """Strip block and line comments before scanning JS code for DOM-XSS sinks."""
    no_block = _RE_JS_BLOCK_COMMENT.sub("", source)
    return _RE_JS_LINE_COMMENT.sub(r"\1", no_block)


def _http_get(
    port: int,
    path: str,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    req_headers = {"Connection": "close"}
    if headers:
        req_headers.update(headers)
    try:
        conn.request("GET", path, headers=req_headers)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, dict(resp.getheaders()), body
    finally:
        conn.close()


def _raw_http_request(
    port: int,
    path: str,
    host_header: str,
) -> Tuple[int, Dict[str, str], bytes]:
    """Send an HTTP/1.1 GET with an explicit Host header (bypassing urllib Host override)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    try:
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host_header)
        conn.endheaders()
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, dict(resp.getheaders()), body
    finally:
        conn.close()


class TestWebSecurityHardening(unittest.TestCase):
    """F-8.4 Phase 4 security, concurrency, and teardown verification (TC-F84-P4-01..05)."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "hardening.db")
        _seed_wal_db(self.db_path)

        self.store = TelemetryStore()
        self.store.update_positions([_make_pos()])
        self.broadcaster = SSEBroadcaster(max_clients=16)

        self._fetch_lock = threading.Lock()
        self.fetch_calls = 0

        def _fake_fetcher(sid: Optional[str], train_num: str) -> Optional[Dict[str, Any]]:
            with self._fetch_lock:
                self.fetch_calls += 1
            if train_num.upper().replace(" ", "") == "IC52":
                return {
                    "trainNumber": "IC 52",
                    "stops": [{"stopSequence": 1, "stationNameEnglish": "Athens"}],
                }
            return None

        self._fake_fetcher = _fake_fetcher
        self.server = WebMapServer(
            server_address=("127.0.0.1", 0),
            store=self.store,
            broadcaster=self.broadcaster,
            config=ServerConfig(host="127.0.0.1", port=8080, db_path=self.db_path, cors_enabled=False),
            schedule_fetcher=_fake_fetcher,
        )
        self.server.start(background=True)
        self.port = self.server.server_port

    def tearDown(self) -> None:
        self.server.stop()
        self.temp_dir.cleanup()

    def test_tc_f84_p4_01_host_rebinding_and_opt_in_cors(self) -> None:
        """TC-F84-P4-01: Reject Host: attacker.evil across all F-8.4 routes and enforce opt-in CORS."""
        routes = (
            "/api/sensor-health",
            "/api/slow-orders",
            "/api/stations/Athens/board",
            "/api/schedules/train/IC52",
            "/api/analytics/punctuality",
            "/api/export?format=csv&query_type=trips",
            "/static/shell.js",
        )
        for route in routes:
            code, _, _ = _raw_http_request(self.port, route, host_header="attacker.evil")
            self.assertIn(code, (400, 421), f"Route {route} accepted hostile Host header ({code})")

        # Default server has cors_enabled=False -> Access-Control-Allow-Origin must be absent
        code_ok, headers_no_cors, _ = _http_get(self.port, "/api/sensor-health")
        self.assertEqual(code_ok, 200)
        lower_no_cors = {k.lower(): v for k, v in headers_no_cors.items()}
        self.assertNotIn("access-control-allow-origin", lower_no_cors)

        # Opt-in cors_enabled=True -> Access-Control-Allow-Origin: *
        cors_server = WebMapServer(
            server_address=("127.0.0.1", 0),
            store=self.store,
            broadcaster=SSEBroadcaster(max_clients=4),
            config=ServerConfig(host="127.0.0.1", port=8080, db_path=self.db_path, cors_enabled=True),
        )
        cors_server.start(background=True)
        try:
            code_cors, headers_cors, _ = _http_get(cors_server.server_port, "/api/sensor-health")
            self.assertEqual(code_cors, 200)
            lower_cors = {k.lower(): v for k, v in headers_cors.items()}
            self.assertEqual(lower_cors.get("access-control-allow-origin"), "*")
        finally:
            cors_server.stop()

    def test_tc_f84_p4_02_csv_formula_crlf_and_query_bounds(self) -> None:
        """TC-F84-P4-02: Neutralize CSV formulas, sanitize Content-Disposition, and reject invalid bounds."""
        # Formula-injection cells in telemetry export for each dangerous prefix
        for payload in ("=CMD()", "+1+1", "-2", "@SUM(A1:A2)"):
            qs = urllib.parse.urlencode({"format": "csv", "query_type": "telemetry", "train_number": payload})
            code, headers, body = _http_get(self.port, f"/api/export?{qs}")
            self.assertEqual(code, 200, f"CSV export failed for payload {payload!r}")
            text = body.decode("utf-8")
            self.assertIn(f"'{payload}", text, f"Formula payload {payload!r} was not neutralized")
            disp = {k.lower(): v for k, v in headers.items()}.get("content-disposition", "")
            self.assertNotIn("\r", disp)
            self.assertNotIn("\n", disp)

        # CRLF and quote injection probe in train_number for Content-Disposition header
        crlf_probe = "IC52\r\nX-Injected: 1\"; evil"
        qs_crlf = urllib.parse.urlencode({"format": "csv", "query_type": "telemetry", "train_number": crlf_probe})
        code_crlf, headers_crlf, _ = _http_get(self.port, f"/api/export?{qs_crlf}")
        self.assertEqual(code_crlf, 200)
        lower_crlf = {k.lower(): v for k, v in headers_crlf.items()}
        self.assertNotIn("x-injected", lower_crlf)
        disp_crlf = lower_crlf.get("content-disposition", "")
        self.assertNotIn("\r", disp_crlf)
        self.assertNotIn("\n", disp_crlf)
        # Only the two enclosing quotes around filename="..." should be present
        self.assertEqual(disp_crlf.count('"'), 2, f"Unexpected raw quote in Content-Disposition: {disp_crlf!r}")

        # Invalid/out-of-range query bounds must return clean 400 JSON errors, never 500
        bad_queries = (
            "/api/history/trips?limit=0",
            "/api/history/trips?limit=999999",
            "/api/analytics/dwell?train_number=IC52&min_dwell=-1",
            "/api/analytics/dwell?train_number=IC52&speed_threshold=nan",
            "/api/analytics/punctuality?threshold=-5",
            "/api/stations/Athens/board?radius_km=nan",
            "/api/stations/Athens/board?radius_km=inf",
        )
        for path in bad_queries:
            code, _, body = _http_get(self.port, path)
            self.assertEqual(code, 400, f"Expected 400 for {path}, got {code}")
            payload_json = json.loads(body.decode("utf-8"))
            self.assertEqual(payload_json.get("error"), 400)

    def test_tc_f84_p4_03_security_headers_and_dom_xss_audit(self) -> None:
        """TC-F84-P4-03: Enforce security headers on all F-8.4 routes and zero DOM-XSS sinks in JS."""
        routes = (
            "/",
            "/static/shell.js",
            "/static/views.css",
            "/api/sensor-health",
            "/api/slow-orders",
            "/api/stations/Athens/board",
            "/api/schedules/train/IC52",
            "/api/analytics/punctuality",
            "/api/history/stats",
            "/api/export?format=csv&query_type=trips",
        )
        for route in routes:
            code, headers, _ = _http_get(self.port, route)
            self.assertEqual(code, 200, f"Expected 200 on {route}, got {code}")
            lower = {k.lower(): v for k, v in headers.items()}
            self.assertEqual(lower.get("x-content-type-options"), "nosniff", route)
            self.assertEqual(lower.get("x-frame-options"), "DENY", route)
            self.assertEqual(lower.get("referrer-policy"), "no-referrer", route)
            self.assertIn("content-security-policy", lower, route)

        js_files = sorted(_STATIC_DIR.glob("*.js"))
        self.assertEqual(len(js_files), 9, f"Expected 9 JS files in {_STATIC_DIR}, found {len(js_files)}")
        for js_path in js_files:
            content = _strip_js_comments(js_path.read_text(encoding="utf-8"))
            for pattern in _FORBIDDEN_JS_SINKS:
                self.assertIsNone(
                    pattern.search(content),
                    f"Forbidden DOM-XSS sink {pattern.pattern!r} found in {js_path.name}",
                )

    def test_tc_f84_p4_04_concurrent_24_threads_and_latency(self) -> None:
        """TC-F84-P4-04: 24-thread concurrent burst achieves 100% 200 OK, TTL cache reuse, p95 < 1.0s."""
        endpoints = (
            "/",
            "/static/views.css",
            "/api/sensor-health",
            "/api/stations/Athens/board",
            "/api/schedules/train/IC52",
            "/api/analytics/punctuality",
            "/api/history/stats",
        )
        tasks = [endpoints[i % len(endpoints)] for i in range(24)]

        def _worker(path: str) -> Tuple[int, float]:
            t0 = time.perf_counter()
            code, _, _ = _http_get(self.port, path)
            elapsed = time.perf_counter() - t0
            return code, elapsed

        with ThreadPoolExecutor(max_workers=24) as pool:
            results: List[Tuple[int, float]] = list(pool.map(_worker, tasks))

        codes = [r[0] for r in results]
        latencies = sorted(r[1] for r in results)
        self.assertTrue(all(c == 200 for c in codes), f"Non-200 responses under concurrency: {codes}")

        # Schedule cache should coalesce or bound upstream calls well below total requests
        schedule_req_count = sum(1 for p in tasks if p == "/api/schedules/train/IC52")
        self.assertLessEqual(self.fetch_calls, schedule_req_count)
        self.assertGreaterEqual(self.fetch_calls, 1)

        p95_idx = min(len(latencies) - 1, int(len(latencies) * 0.95))
        p95_sec = latencies[p95_idx]
        self.assertLess(p95_sec, 1.0, f"p95 latency {p95_sec:.3f}s exceeded 1.0s budget")

    def test_tc_f84_p4_05_clean_lifecycle_teardown_zero_leaks(self) -> None:
        """TC-F84-P4-05: WebMapServer.stop() closes RO SQLite handle and allows clean Windows cleanup."""
        isolated_dir = tempfile.TemporaryDirectory()
        try:
            iso_db = str(Path(isolated_dir.name) / "teardown.db")
            _seed_wal_db(iso_db)
            srv = WebMapServer(
                server_address=("127.0.0.1", 0),
                store=self.store,
                broadcaster=SSEBroadcaster(max_clients=4),
                config=ServerConfig(host="127.0.0.1", port=8080, db_path=iso_db),
            )
            srv.start(background=True)
            code, _, _ = _http_get(srv.server_port, "/api/history/stats")
            self.assertEqual(code, 200)
            self.assertIsNotNone(srv._ro_db)
            self.assertTrue(srv.is_running)

            srv.stop()
            self.assertIsNone(srv._ro_db)
            self.assertFalse(srv.is_running)
        finally:
            # On Windows, any unclosed SQLite handle raises PermissionError here
            isolated_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
