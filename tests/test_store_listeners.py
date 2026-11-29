"""Tests for Layer 3 TelemetryStore listener bus and telemetry_version isolation (TC-STR-01, TC-STR-02, TC-M1-01..03)."""

import queue
import sqlite3
import unittest
from typing import List, Sequence

from railmon.domain.models import TrainPosition
from railmon.store import ISOLATED_LISTENER_EXCEPTIONS, ListenerRegistry, TelemetryStore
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

    def test_tc_m1_01_sqlite_error_fault_isolation(self) -> None:
        """TC-M1-01: sqlite3.Error subclasses are isolated, logged, and never starve siblings."""
        store = TelemetryStore()
        received: List[List[str]] = []

        def _op_err(_positions: Sequence[TrainPosition]) -> None:
            raise sqlite3.OperationalError("database is locked")

        def _db_err(_positions: Sequence[TrainPosition]) -> None:
            raise sqlite3.DatabaseError("database disk image is malformed")

        def _int_err(_positions: Sequence[TrainPosition]) -> None:
            raise sqlite3.IntegrityError("UNIQUE constraint failed")

        def _healthy(positions: Sequence[TrainPosition]) -> None:
            received.append([p.id for p in positions])

        store.add_listener(_op_err)
        store.add_listener(_db_err)
        store.add_listener(_int_err)
        store.add_listener(_healthy)

        p1 = _make_pos("t1", "IC52")
        p2 = _make_pos("t2", "IC54", lat=39.0, lng=22.4)

        with self.assertLogs("railmon.store.listeners", level="WARNING") as cm:
            store.update_positions([p1], virtual_now=2000.0)
            store.ingest_replay_observations([(p2, 2005.0)], virtual_now=2005.0)
            store.replace_replay_state([(p1, 2010.0), (p2, 2010.0)], virtual_now=2010.0)

        self.assertEqual(received, [["t1"], ["t2"], ["t1", "t2"]])
        joined_logs = "\n".join(cm.output)
        self.assertIn("OperationalError", joined_logs)
        self.assertIn("DatabaseError", joined_logs)
        self.assertIn("IntegrityError", joined_logs)
        self.assertEqual(len(cm.output), 9)

    def test_tc_m1_02_non_oserror_stdlib_fault_isolation(self) -> None:
        """TC-M1-02: queue.Full, LookupError (IndexError), and ArithmeticError are isolated."""
        self.assertIn(sqlite3.Error, ISOLATED_LISTENER_EXCEPTIONS)
        self.assertIn(queue.Full, ISOLATED_LISTENER_EXCEPTIONS)

        store = TelemetryStore()
        received: List[List[str]] = []

        def _queue_full(_positions: Sequence[TrainPosition]) -> None:
            raise queue.Full("bounded telemetry queue saturated")

        def _index_err(_positions: Sequence[TrainPosition]) -> None:
            raise IndexError("list index out of range")

        def _arith_err(_positions: Sequence[TrainPosition]) -> None:
            raise ZeroDivisionError("division by zero")

        def _healthy(positions: Sequence[TrainPosition]) -> None:
            received.append([p.id for p in positions])

        store.add_listener(_queue_full)
        store.add_listener(_index_err)
        store.add_listener(_arith_err)
        store.add_listener(_healthy)

        p1 = _make_pos("t1", "IC52")
        with self.assertLogs("railmon.store.listeners", level="WARNING") as cm:
            store.update_positions([p1], virtual_now=3000.0)

        self.assertEqual(received, [["t1"]])
        joined_logs = "\n".join(cm.output)
        self.assertIn("Full", joined_logs)
        self.assertIn("IndexError", joined_logs)
        self.assertIn("ZeroDivisionError", joined_logs)

    def test_tc_m1_03_base_exception_propagates(self) -> None:
        """TC-M1-03: Fatal BaseException shutdown signals are never swallowed by ListenerRegistry."""
        p1 = _make_pos("t1", "IC52")

        for fatal_exc in (KeyboardInterrupt("SIGINT"), SystemExit(0)):
            registry = ListenerRegistry()

            class _FatalListener:
                def __init__(self, exc: BaseException) -> None:
                    self._exc = exc

                def on_positions_updated(self, _positions: Sequence[TrainPosition]) -> None:
                    raise self._exc

            registry.add(_FatalListener(fatal_exc))
            with self.assertRaises(type(fatal_exc)):
                registry.notify([p1])


if __name__ == "__main__":
    unittest.main()
