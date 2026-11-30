"""Unit and live HTTP contract tests for G7: Self-Documenting OpenAPI 3.1.0 Schema."""

import gzip
import json
import unittest
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Set, Tuple

from railmon.domain._version import __version__
from railmon.http.web.daemon import WebMapServer
from railmon.http.web.models import ServerConfig
from railmon.http.web.openapi import OPENAPI_VERSION, build_openapi_resp, build_openapi_spec
from railmon.http.web.sse import SSEBroadcaster
from railmon.store.telemetry_store import TelemetryStore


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
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read()


def _collect_refs(root: Any) -> Set[str]:
    """Iteratively collect all JSON Pointer $ref strings in an OpenAPI document."""
    refs: Set[str] = set()
    stack: list[Any] = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            ref_val = node.get("$ref")
            if isinstance(ref_val, str):
                refs.add(ref_val)
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return refs


class TestOpenAPISchemaDocument(unittest.TestCase):
    """Validate OpenAPI 3.1.0 structure, $ref integrity, and route coverage."""

    def test_openapi_metadata_and_version(self) -> None:
        spec = build_openapi_spec()
        self.assertEqual(spec["openapi"], OPENAPI_VERSION)
        self.assertEqual(spec["info"]["version"], __version__)
        self.assertIn("paths", spec)
        self.assertIn("components", spec)
        self.assertIn("schemas", spec["components"])
        self.assertGreaterEqual(len(spec["paths"]), 30)

    def test_all_refs_resolve_in_components_schemas(self) -> None:
        spec = build_openapi_spec()
        schemas = spec["components"]["schemas"]
        refs = _collect_refs(spec)
        self.assertTrue(len(refs) > 0)
        prefix = "#/components/schemas/"
        for ref in refs:
            self.assertTrue(ref.startswith(prefix), f"Unexpected $ref format: {ref}")
            target = ref[len(prefix) :]
            self.assertIn(target, schemas, f"Dangling $ref target: {ref}")

    def test_all_operations_have_required_fields(self) -> None:
        spec = build_openapi_spec()
        seen_op_ids: Set[str] = set()
        for path, item in spec["paths"].items():
            self.assertIn("get", item, f"Missing GET operation on {path}")
            op = item["get"]
            op_id = op.get("operationId")
            self.assertTrue(op_id and isinstance(op_id, str), f"Missing operationId on {path}")
            self.assertNotIn(op_id, seen_op_ids, f"Duplicate operationId: {op_id}")
            seen_op_ids.add(op_id)
            self.assertTrue(op.get("tags"), f"Missing tags on {path}")
            self.assertIn("200", op.get("responses", {}), f"Missing 200 response on {path}")

    def test_route_drift_against_handler_endpoints(self) -> None:
        """Guard against schema drift for all REST, SSE, metrics, analytics, and GTFS-RT routes."""
        spec = build_openapi_spec()
        documented = set(spec["paths"].keys())
        expected = {
            "/openapi.json",
            "/api/health",
            "/metrics",
            "/api/metrics",
            "/api/metrics/summary",
            "/api/trains",
            "/api/stream",
            "/api/history/train/{train_id}",
            "/api/conflicts",
            "/api/sensor-health",
            "/api/slow-orders",
            "/api/alerts",
            "/api/tracks",
            "/api/stations",
            "/api/infrastructure",
            "/api/speed-limits",
            "/api/stations/{station_id}/board",
            "/api/schedules/train/{train_number}",
            "/api/analytics/punctuality",
            "/api/analytics/dwell",
            "/api/analytics/bottlenecks",
            "/api/analytics/segments",
            "/api/history/trips",
            "/api/history/sessions",
            "/api/history/stats",
            "/api/export",
            "/gtfs-rt/feed.pb",
            "/gtfs-rt/vehicle-positions.pb",
            "/gtfs-rt/trip-updates.pb",
            "/gtfs-rt/alerts.pb",
            "/gtfs-rt/feed.json",
            "/gtfs-rt/vehicle-positions.json",
            "/gtfs-rt/trip-updates.json",
            "/gtfs-rt/alerts.json",
        }
        missing = expected - documented
        self.assertEqual(missing, set(), f"Routes missing from /openapi.json: {missing}")

    def test_cached_response_payload_is_valid_utf8_json(self) -> None:
        resp = build_openapi_resp()
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.content_type, "application/json; charset=utf-8")
        parsed = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(parsed["openapi"], "3.1.0")


class TestOpenAPIHTTPContract(unittest.TestCase):
    """Verify GET, HEAD, ETag/304, gzip, 405, and security headers on live WebMapServer."""

    def setUp(self) -> None:
        self.store = TelemetryStore()
        self.broadcaster = SSEBroadcaster(max_clients=8)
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

    def test_get_and_head_parity_with_security_headers(self) -> None:
        status, hdrs, body = _http_req(self.port, "/openapi.json", method="GET")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("content-type"), "application/json; charset=utf-8")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertIn("default-src 'none'", hdrs.get("content-security-policy", ""))
        self.assertIn("etag", hdrs)

        parsed = json.loads(body.decode("utf-8"))
        self.assertEqual(parsed["openapi"], "3.1.0")
        self.assertIn("/openapi.json", parsed["paths"])

        h_status, h_hdrs, h_body = _http_req(self.port, "/openapi.json", method="HEAD")
        self.assertEqual(h_status, 200)
        self.assertEqual(h_body, b"")
        self.assertEqual(h_hdrs.get("etag"), hdrs.get("etag"))
        self.assertEqual(h_hdrs.get("content-length"), hdrs.get("content-length"))
        self.assertEqual(h_hdrs.get("content-type"), hdrs.get("content-type"))

    def test_if_none_match_returns_304(self) -> None:
        status, hdrs, _ = _http_req(self.port, "/openapi.json")
        self.assertEqual(status, 200)
        etag = hdrs["etag"]

        s304, h304, b304 = _http_req(
            self.port, "/openapi.json", headers={"If-None-Match": etag}
        )
        self.assertEqual(s304, 304)
        self.assertEqual(b304, b"")
        self.assertEqual(h304.get("etag"), etag)

    def test_gzip_negotiation_and_vary_header(self) -> None:
        status, hdrs, raw_body = _http_req(
            self.port, "/openapi.json", headers={"Accept-Encoding": "gzip"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("content-encoding"), "gzip")
        self.assertIn("accept-encoding", hdrs.get("vary", "").lower())
        decompressed = gzip.decompress(raw_body)
        parsed = json.loads(decompressed.decode("utf-8"))
        self.assertEqual(parsed["openapi"], "3.1.0")

    def test_post_rejected_with_405(self) -> None:
        status, hdrs, _ = _http_req(self.port, "/openapi.json", method="POST")
        self.assertEqual(status, 405)
        self.assertIn("GET", hdrs.get("allow", ""))
        self.assertIn("HEAD", hdrs.get("allow", ""))


if __name__ == "__main__":
    unittest.main()
