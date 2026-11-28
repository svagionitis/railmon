"""Tests for Layer 3 TelemetryStore listener bus and telemetry_version isolation (TC-STR-01, TC-STR-02)."""

import unittest
from typing import List, Sequence

from railmon.domain.models import TrainPosition
from railmon.store import TelemetryStore
from railmon.tui.view_state import TUIViewState, TrainStateStore


def _make_pos(train_id: str, train_num: str, lat: float = 38.0, lng: float = 23.7) -> TrainPosition:
    return TrainPosition.from_dict(
        {
            "id": train_id,
            "trainNumber": train_num,
            "lat": lat,
            "lng": lng,
            "speed": 90.0,
            "delay": 0,
            "corridor": "pathe-mainline",
        }
    )


class TestTelemetryStoreListeners(unittest.TestCase):
    """Verify explicit TelemetryListener dispatch and UI/telemetry version separation."""

    def test_tc_str_01_listener_dispatch_and_fault_isolation(self) -> None:
        """TC-STR-01: Listeners fire outside lock on live/replay updates with fault isolation."""
        store = TelemetryStore()
        received: List[List[str]] = []

        def _failing_listener(_positions: Sequence[TrainPosition]) -> None:
            raise RuntimeError("simulated downstream SSE failure")

        def _good_listener(positions: Sequence[TrainPosition]) -> None:
            # Verify store lock is NOT held re-entrantly by calling get_snapshot() cleanly
            _ = store.get_snapshot()
            received.append([p.id for p in positions])

        fail_handle = store.add_listener(_failing_listener)
        good_handle = store.add_listener(_good_listener)

        p1 = _make_pos("t1", "IC52")
        p2 = _make_pos("t2", "IC54", lat=39.0, lng=22.4)

        store.update_positions([p1], virtual_now=1000.0)
        store.ingest_replay_observations([(p2, 1005.0)], virtual_now=1005.0)
        store.replace_replay_state([(p1, 1010.0), (p2, 1010.0)], virtual_now=1010.0)

        self.assertEqual(received, [["t1"], ["t2"], ["t1", "t2"]])

        store.remove_listener(fail_handle)
        store.remove_listener(good_handle)
        store.update_positions([p1], virtual_now=1020.0)
        self.assertEqual(len(received), 3)

    def test_tc_str_02_ui_navigation_does_not_bump_telemetry_version(self) -> None:
        """TC-STR-02: TUI cursor/sort/theme mutations do not increment telemetry_version."""
        telemetry = TelemetryStore()
        view_state = TUIViewState()
        facade = TrainStateStore(telemetry_store=telemetry, view_state=view_state)
        telemetry.update_positions(
            [_make_pos("t1", "IC52"), _make_pos("t2", "IC54")],
            virtual_now=1000.0,
        )
        snap_before = facade.get_snapshot(now=1000.0)
        tv_before = snap_before.telemetry_version
        self.assertGreater(tv_before, 0)

        facade.select_next()
        facade.cycle_sort_mode()
        facade.cycle_theme_profile()
        facade.cycle_breadcrumb_mode()

        snap_after = facade.get_snapshot(now=1000.0)
        self.assertEqual(snap_after.telemetry_version, tv_before)
        self.assertEqual(telemetry.telemetry_version, tv_before)
        self.assertGreater(view_state.view_version, 0)
        self.assertGreater(snap_after.version, snap_before.version)

        # Real telemetry update MUST bump telemetry_version
        telemetry.update_positions([_make_pos("t1", "IC52", lat=38.05)], virtual_now=1005.0)
        self.assertGreater(telemetry.telemetry_version, tv_before)


if __name__ == "__main__":
    unittest.main()
