"""Integration & unit tests for F-8.4 Phase 1 unified web dashboard APIs (TC-F84-P1-01..08)."""

import json
from pathlib import Path
import tempfile
import unittest
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

from railmon.domain.models import TrainPosition
from railmon.http.web.daemon import WebMapServer
from railmon.http.web.models import ServerConfig
from railmon.http.web.sse import SSEBroadcaster
from railmon.storage.db import Database
from railmon.storage.recorder import RecorderConfig, TelemetryRecorder
from railmon.store.telemetry_store import TelemetryStore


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


def _http_get(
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


class TestWebDashboardPhase1API(unittest.TestCase):
    """Verify F-8.4 Phase 1 live, station board, schedule, analytics, and export APIs."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "dash_test.db")

        # Seed a real SQLite WAL database with sample telemetry rows
        seed_db = Database(self.db_path)
        rec = TelemetryRecorder(
            seed_db,
            RecorderConfig(batch_size=10, flush_interval_sec=0.05, enable_deadband=False),
        )
        rec.start()
        rec.enqueue_batch(
            [
                _make_pos("t-ic52", "IC52", lat=37.992, lng=23.720, speed=0.0, delay=2.0, timestamp="2026-11-29T08:00:00Z"),
                _make_pos("t-ic52", "IC52", lat=37.992, lng=23.720, speed=0.0, delay=3.0, timestamp="2026-11-29T08:02:00Z"),
                _make_pos("t-ic52", "IC52", lat=38.100, lng=23.750, speed=120.0, delay=4.0, timestamp="2026-11-29T08:15:00Z"),
                _make_pos("t-ic52", "IC52", lat=38.300, lng=23.600, speed=140.0, delay=5.0, timestamp="2026-11-29T08:30:00Z"),
                _make_pos("t-eq", "=SUM(A1)", lat=38.050, lng=23.730, speed=90.0, delay=1.0, timestamp="2026-11-29T08:10:00Z"),
            ]
        )
        rec.stop()
        seed_db.close()

        self.store = TelemetryStore()
        self.store.update_positions([_make_pos()])
        self.broadcaster = SSEBroadcaster(max_clients=8)

        self.fetch_calls = 0

        def _fake_fetcher(sid: Optional[str], train_num: str) -> Optional[Dict[str, Any]]:
            self.fetch_calls += 1
            if train_num.upper().replace(" ", "") == "IC52":
                return {
                    "trainNumber": "IC 52",
                    "stops": [{"stopSequence": 1, "stationNameEnglish": "Athens"}],
                }
            return None

        self.server = WebMapServer(
            server_address=("127.0.0.1", 0),
            store=self.store,
            broadcaster=self.broadcaster,
            config=ServerConfig(host="127.0.0.1", port=8080, db_path=self.db_path),
            schedule_fetcher=_fake_fetcher,
        )
        self.server.start(background=True)
        self.port = self.server.server_port

    def tearDown(self) -> None:
        self.server.stop()
        self.temp_dir.cleanup()

    def test_tc_f84_p1_01_sensor_health_endpoint(self) -> None:
        """TC-F84-P1-01: /api/sensor-health returns counts + assessments and validates ?state=."""
        code, _, body = _http_get(self.port, "/api/sensor-health")
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["total"], 1)
        self.assertIn("counts", data)
        self.assertEqual(data["assessments"][0]["train_number"], "IC 52")

        code_bad, _, _ = _http_get(self.port, "/api/sensor-health?state=BOGUS_STATE")
        self.assertEqual(code_bad, 400)

    def test_tc_f84_p1_02_slow_orders_endpoint(self) -> None:
        """TC-F84-P1-02: /api/slow-orders returns TSRs, corridor rules count, and overspeed list."""
        code, _, body = _http_get(self.port, "/api/slow-orders?active_only=1")
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertIn("slow_orders", data)
        self.assertIn("overspeed_trains", data)
        self.assertGreater(data["corridor_rules_count"], 0)

    def test_tc_f84_p1_03_station_board_endpoint(self) -> None:
        """TC-F84-P1-03: /api/stations/<id>/board resolves station, sorts entries, validates radius."""
        code, _, body = _http_get(self.port, "/api/stations/Athens/board?radius_km=80")
        self.assertEqual(code, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["entries"][0]["train_number"], "IC 52")

        code_404, _, _ = _http_get(self.port, "/api/stations/NonExistentStationXYZ/board")
        self.assertEqual(code_404, 404)

        code_400, _, _ = _http_get(self.port, "/api/stations/Athens/board?radius_km=9999")
        self.assertEqual(code_400, 400)

    def test_tc_f84_p1_04_train_schedule_di_cache(self) -> None:
        """TC-F84-P1-04: /api/schedules/train/<num> uses TTL cache and handles 404/400/503."""
        code1, _, body1 = _http_get(self.port, "/api/schedules/train/IC52")
        self.assertEqual(code1, 200)
        data1 = json.loads(body1.decode("utf-8"))
        self.assertTrue(data1["cab_stream_available"])
        self.assertEqual(self.fetch_calls, 1)

        # Second call hits WebScheduleCache without invoking fetcher again
        code2, _, _ = _http_get(self.port, "/api/schedules/train/IC52")
        self.assertEqual(code2, 200)
        self.assertEqual(self.fetch_calls, 1)

        code_404, _, _ = _http_get(self.port, "/api/schedules/train/UNKNOWN999")
        self.assertEqual(code_404, 404)

    def test_tc_f84_p1_05_metrics_summary_and_health_flags(self) -> None:
        """TC-F84-P1-05: /api/metrics/summary and /api/health expose DB & schedule flags."""
        code_m, _, body_m = _http_get(self.port, "/api/metrics/summary")
        self.assertEqual(code_m, 200)
        mdata = json.loads(body_m.decode("utf-8"))
        self.assertGreater(mdata["family_count"], 0)
        self.assertIn("metrics", mdata)

        code_h, _, body_h = _http_get(self.port, "/api/health")
        self.assertEqual(code_h, 200)
        hdata = json.loads(body_h.decode("utf-8"))
        self.assertTrue(hdata["db_available"])
        self.assertTrue(hdata["schedule_fetcher_available"])

    def test_tc_f84_p1_06_sqlite_analytics_and_no_db_503(self) -> None:
        """TC-F84-P1-06: Analytics/history endpoints return 200 with DB and 503 without DB."""
        for path in (
            "/api/analytics/punctuality",
            "/api/analytics/dwell?train_number=IC52",
            "/api/analytics/bottlenecks",
            "/api/analytics/segments",
            "/api/history/trips",
            "/api/history/sessions",
            "/api/history/stats",
        ):
            code, _, body = _http_get(self.port, path)
            self.assertEqual(code, 200, f"Expected 200 for {path}, got {code}: {body!r}")
            json.loads(body.decode("utf-8"))

        # Verify clean 503 when no DB or schedule fetcher is attached
        bare_srv = WebMapServer(
            server_address=("127.0.0.1", 0),
            store=self.store,
            broadcaster=SSEBroadcaster(max_clients=4),
            config=ServerConfig(host="127.0.0.1", port=8080, db_path=None),
        )
        bare_srv.start(background=True)
        try:
            c503, _, b503 = _http_get(bare_srv.server_port, "/api/analytics/punctuality")
            self.assertEqual(c503, 503)
            self.assertFalse(json.loads(b503.decode("utf-8"))["db_available"])

            s503, _, _ = _http_get(bare_srv.server_port, "/api/schedules/train/IC52")
            self.assertEqual(s503, 503)
        finally:
            bare_srv.stop()

    def test_tc_f84_p1_07_export_geojson_and_csv_sanitization(self) -> None:
        """TC-F84-P1-07: /api/export returns RFC 7946 GeoJSON and formula-safe CSV downloads."""
        code_g, hdrs_g, body_g = _http_get(self.port, "/api/export?format=geojson&train_number=IC52")
        self.assertEqual(code_g, 200)
        self.assertIn("attachment", hdrs_g.get("Content-Disposition", ""))
        geo = json.loads(body_g.decode("utf-8"))
        self.assertEqual(geo["type"], "FeatureCollection")

        code_c, hdrs_c, body_c = _http_get(
            self.port, "/api/export?format=csv&query_type=telemetry&train_number=%3DSUM(A1)"
        )
        self.assertEqual(code_c, 200)
        self.assertIn("text/csv", hdrs_c.get("Content-Type", ""))
        csv_text = body_c.decode("utf-8")
        self.assertNotIn(",=SUM(A1),", csv_text)

        code_bad, _, _ = _http_get(self.port, "/api/export?format=xml")
        self.assertEqual(code_bad, 400)

    def test_tc_f84_p1_08_head_method_and_readonly_405(self) -> None:
        """TC-F84-P1-08: HEAD returns empty body with Content-Length; POST returns 405."""
        code_h, hdrs_h, body_h = _http_get(self.port, "/api/sensor-health", method="HEAD")
        self.assertEqual(code_h, 200)
        self.assertEqual(body_h, b"")
        self.assertGreater(int(hdrs_h.get("Content-Length", "0")), 0)

        code_p, _, _ = _http_get(self.port, "/api/sensor-health", method="POST")
        self.assertEqual(code_p, 405)


if __name__ == "__main__":
    unittest.main()
