"""Tests for GET/HEAD /api/alerts contract and OpenMetrics alert series (TC-G5-04 & TC-G5-05)."""

import http.client
import json
import threading
import unittest

from railmon.domain import AlertCategory, AlertSeverity, TrainPosition
from railmon.http.metrics.collector import WatchdogMetricsCollector
from railmon.http.web.daemon import WebMapServer
from railmon.http.web.live_api import build_alerts_resp
from railmon.http.web.sse import SSEBroadcaster
from railmon.store import TelemetryStore


class TestAlertsApiUnit(unittest.TestCase):
    """Validate build_alerts_resp filtering, validation errors, and JSON schema."""

    def setUp(self) -> None:
        self.store = TelemetryStore()
        self.store.update_positions(
            [
                TrainPosition.from_dict(
                    {
                        "id": "t50",
                        "trainNumber": "IC 50",
                        "lat": 38.0,
                        "lng": 23.7,
                        "speed": 110.0,
                        "delay": 5,
                    }
                ),
                TrainPosition.from_dict(
                    {
                        "id": "t52",
                        "trainNumber": "IC 52",
                        "lat": 38.5,
                        "lng": 23.5,
                        "speed": 95.0,
                        "delay": 24,
                    }
                ),
            ]
        )
        self.store.record_external_alert(
            AlertSeverity.WARNING,
            AlertCategory.WATCHDOG,
            "WATCHDOG TEST",
            "Delay increased",
            train_id="t50",
            train_number="IC 50",
            now=1700000105.0,
        )

    def test_alerts_response_and_filters(self) -> None:
        resp = build_alerts_resp(self.store, {})
        self.assertEqual(resp.status, 200)
        payload = json.loads(resp.body.decode("utf-8"))
        self.assertGreaterEqual(payload["total"], 3)
        self.assertEqual(payload["active_counts"]["CRITICAL"], 1)
        self.assertEqual(payload["active_counts"]["CAREFUL"], 1)

        crit_resp = build_alerts_resp(self.store, {"severity": ["CRITICAL"]})
        self.assertEqual(crit_resp.status, 200)
        crit_data = json.loads(crit_resp.body.decode("utf-8"))
        self.assertTrue(all(a["severity"] == "CRITICAL" for a in crit_data["alerts"]))

        cat_resp = build_alerts_resp(self.store, {"category": ["watchdog"]})
        self.assertEqual(cat_resp.status, 200)
        cat_data = json.loads(cat_resp.body.decode("utf-8"))
        self.assertEqual(cat_data["total"], 1)
        self.assertEqual(cat_data["alerts"][0]["category"], "watchdog")

    def test_invalid_query_params_return_400(self) -> None:
        for query, code in (
            ({"severity": ["BOGUS"]}, "INVALID_SEVERITY"),
            ({"category": ["unknown_cat"]}, "INVALID_CATEGORY"),
            ({"limit": ["0"]}, "INVALID_LIMIT"),
            ({"limit": ["9999"]}, "INVALID_LIMIT"),
            ({"limit": ["abc"]}, "INVALID_LIMIT"),
        ):
            resp = build_alerts_resp(self.store, query)
            self.assertEqual(resp.status, 400)
            body = json.loads(resp.body.decode("utf-8"))
            self.assertEqual(body["code"], code)

    def test_openmetrics_alert_families(self) -> None:
        collector = WatchdogMetricsCollector(self.store)
        families = {f.name: f for f in collector.collect()}
        self.assertIn("railmon_alerts_active", families)
        self.assertIn("railmon_alerts", families)
        active_samples = {
            dict(s.labels)["severity"]: s.value
            for s in families["railmon_alerts_active"].samples
        }
        self.assertEqual(active_samples["critical"], 1)
        self.assertEqual(active_samples["careful"], 1)


class TestAlertsHttpIntegration(unittest.TestCase):
    """Validate live HTTP GET/HEAD /api/alerts, ETag/304, and security headers."""

    def setUp(self) -> None:
        self.store = TelemetryStore()
        self.store.update_positions(
            [
                TrainPosition.from_dict(
                    {
                        "id": "t52",
                        "trainNumber": "IC 52",
                        "lat": 38.0,
                        "lng": 23.7,
                        "speed": 100.0,
                        "delay": 14,
                    }
                )
            ]
        )
        self.broadcaster = SSEBroadcaster(max_clients=4)
        self.server = WebMapServer(
            server_address=("127.0.0.1", 0),
            store=self.store,
            broadcaster=self.broadcaster,
        )
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        self.port: int = int(self.server.server_address[1])

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2.0)

    def test_get_head_and_etag_304(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        try:
            conn.request("GET", "/api/alerts")
            resp = conn.getresponse()
            body = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
            etag = resp.getheader("ETag")
            self.assertIsNotNone(etag)
            data = json.loads(body.decode("utf-8"))
            self.assertEqual(data["active_counts"]["WARNING"], 1)

            conn.request("HEAD", "/api/alerts")
            head_resp = conn.getresponse()
            head_body = head_resp.read()
            self.assertEqual(head_resp.status, 200)
            self.assertEqual(head_body, b"")
            self.assertEqual(head_resp.getheader("ETag"), etag)

            conn.request("GET", "/api/alerts", headers={"If-None-Match": str(etag)})
            cond_resp = conn.getresponse()
            cond_resp.read()
            self.assertEqual(cond_resp.status, 304)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
