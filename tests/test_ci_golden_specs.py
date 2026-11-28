"""External specification golden-vector tests for CI (TC-CI-01: GTFS-RT protoc bindings)."""

import os
import tempfile
import unittest
from pathlib import Path

from railmon.http.gtfs_rt import FeedKind, FeedMessage, GtfsRtConfig, GtfsRtMapper, export_feed_dir
from railmon.store import TrainStateStore
from railmon.tui.mock_engine import MockTelemetryEngine

try:
    from google.transit import gtfs_realtime_pb2 as _gtfs_pb2  # type: ignore[import-not-found]
except ImportError:
    _gtfs_pb2 = None

_REQUIRE_GOLDEN = os.environ.get("RAILMON_REQUIRE_PROTOC_GOLDEN", "0") == "1"


class TestGtfsRtProtocGolden(unittest.TestCase):
    """TC-CI-01: Cross-validate railmon native Proto2 wire codec against official gtfs-realtime-bindings."""

    @unittest.skipIf(
        _gtfs_pb2 is None and not _REQUIRE_GOLDEN,
        "Optional CI dependency 'gtfs-realtime-bindings' not installed locally",
    )
    def test_tc_ci_01_official_protoc_roundtrip_parity(self) -> None:
        """Official google.transit.gtfs_realtime_pb2 decodes all 4 railmon .pb feeds with field parity."""
        self.assertIsNotNone(
            _gtfs_pb2,
            "RAILMON_REQUIRE_PROTOC_GOLDEN=1 requires gtfs-realtime-bindings to be installed",
        )
        store = TrainStateStore()
        engine = MockTelemetryEngine()
        store.update_positions(engine.step(5.0))
        snap = store.get_snapshot()

        mapper = GtfsRtMapper(GtfsRtConfig())
        with tempfile.TemporaryDirectory() as tmp_dir:
            written = export_feed_dir(
                out_dir=Path(tmp_dir),
                mapper=mapper,
                snapshot=snap,
            )
            self.assertEqual(len(written), 4)
            for pb_path in written:
                raw_bytes = pb_path.read_bytes()
                official_msg = _gtfs_pb2.FeedMessage()
                official_msg.ParseFromString(raw_bytes)

                self.assertEqual(official_msg.header.gtfs_realtime_version, "2.0")
                self.assertGreater(official_msg.header.timestamp, 0)

                # Round-trip official protoc serialization back through railmon's native decoder
                reencoded = official_msg.SerializeToString()
                decoded = FeedMessage.from_proto(reencoded)
                self.assertEqual(decoded.header.gtfs_realtime_version, "2.0")
                self.assertEqual(len(decoded.entity), len(official_msg.entity))

        # Explicit combined feed parity check
        combined = mapper.build_feed(kind=FeedKind.COMBINED, snapshot=snap)
        official_combined = _gtfs_pb2.FeedMessage()
        official_combined.ParseFromString(combined.to_proto())
        self.assertEqual(len(official_combined.entity), len(combined.entity))


if __name__ == "__main__":
    unittest.main()
