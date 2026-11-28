"""Verification tests for P1-16 (H-2): TUIViewState extraction and decoupling (TC-H2-02)."""

import ast
from pathlib import Path
import unittest
from unittest.mock import MagicMock

import railmon.store as store_pkg
from railmon.domain.enums import ThemeProfile
from railmon.domain.models import GhostTrain, TrainPosition
from railmon.store import TelemetrySnapshot, TelemetryStore
from railmon.tui.view_state import (
    BreadcrumbMode,
    GhostVisibilityMode,
    InfrastructureLayerMode,
    InputMode,
    InspectorMode,
    RosterSortMode,
    StateSnapshot,
    StationLabelMode,
    TUIViewState,
    TrackColorMode,
    TrainStateStore,
)
import tui.state as legacy_tui_state

REPO_ROOT = Path(__file__).resolve().parent.parent

_TUI_ENUM_NAMES = (
    "InputMode",
    "RosterSortMode",
    "BreadcrumbMode",
    "InspectorMode",
    "StationLabelMode",
    "TrackColorMode",
    "InfrastructureLayerMode",
    "GhostVisibilityMode",
)


def _make_pos(
    train_id: str,
    train_num: str,
    lat: float = 38.0,
    lng: float = 23.7,
    speed: float = 90.0,
    delay: int = 0,
    schedule_id: str = "",
) -> TrainPosition:
    return TrainPosition.from_dict(
        {
            "id": train_id,
            "trainNumber": train_num,
            "lat": lat,
            "lng": lng,
            "speed": speed,
            "delay": delay,
            "corridor": "pathe-mainline",
            "scheduleId": schedule_id or None,
        }
    )


def _make_ghost(
    ghost_id: str,
    train_num: str,
    schedule_id: str = "sched-50",
) -> GhostTrain:
    return GhostTrain(
        id=ghost_id,
        train_number=train_num,
        schedule_id=schedule_id,
        name=f"IC {train_num}",
        origin="Athens",
        destination="Thessaloniki",
        corridor="PATHE",
    )


class TestTUIViewStateDecoupling(unittest.TestCase):
    """Verify Layer 3 TelemetryStore vs. Layer 4 TUIViewState structural decoupling."""

    def test_layer3_store_has_zero_tui_enums_or_ui_methods(self) -> None:
        """TC-H2-02a: railmon.store exports 0 TUI enums and TelemetryStore has no UI mutators."""
        for enum_name in _TUI_ENUM_NAMES:
            self.assertFalse(
                hasattr(store_pkg, enum_name),
                f"Layer 3 railmon.store must not export TUI enum {enum_name}",
            )

        store = TelemetryStore()
        for forbidden_method in (
            "select_next",
            "select_prev",
            "select_by_id",
            "cycle_sort_mode",
            "cycle_theme_profile",
            "cycle_breadcrumb_mode",
            "cycle_station_board",
            "set_filter_query",
            "set_corridor_filter",
        ):
            self.assertFalse(
                hasattr(store, forbidden_method),
                f"Headless TelemetryStore must not expose TUI method {forbidden_method}",
            )

        snap = store.get_snapshot(now=1000.0)
        self.assertIsInstance(snap, TelemetrySnapshot)

    def test_view_state_module_is_strictly_headless_safe(self) -> None:
        """TC-H2-02b: railmon/tui/view_state.py must have zero curses imports."""
        vs_path = REPO_ROOT / "railmon" / "tui" / "view_state.py"
        tree = ast.parse(vs_path.read_text(encoding="utf-8"), filename=str(vs_path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name, ("curses", "_curses"))
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], ("curses", "_curses"))

    def test_legacy_shim_identity_preserved(self) -> None:
        """TC-H2-02c: tui.state re-exports identical runtime classes from Layers 3 & 4."""
        self.assertIs(legacy_tui_state.TelemetryStore, TelemetryStore)
        self.assertIs(legacy_tui_state.TelemetrySnapshot, TelemetrySnapshot)
        self.assertIs(legacy_tui_state.TUIViewState, TUIViewState)
        self.assertIs(legacy_tui_state.TrainStateStore, TrainStateStore)
        self.assertIs(legacy_tui_state.StateSnapshot, StateSnapshot)
        self.assertIs(legacy_tui_state.InputMode, InputMode)
        self.assertIs(legacy_tui_state.RosterSortMode, RosterSortMode)
        self.assertIs(legacy_tui_state.BreadcrumbMode, BreadcrumbMode)
        self.assertIs(legacy_tui_state.InspectorMode, InspectorMode)
        self.assertIs(legacy_tui_state.StationLabelMode, StationLabelMode)
        self.assertIs(legacy_tui_state.TrackColorMode, TrackColorMode)
        self.assertIs(legacy_tui_state.InfrastructureLayerMode, InfrastructureLayerMode)
        self.assertIs(legacy_tui_state.GhostVisibilityMode, GhostVisibilityMode)

    def test_direct_telemetry_and_view_state_composition_preserves_etag(self) -> None:
        """TC-H2-02d: UI mutations bump view_version without touching telemetry_version."""
        telemetry = TelemetryStore()
        view_state = TUIViewState(initial_theme=ThemeProfile.AMBER)
        telemetry.update_positions(
            [_make_pos("t1", "50", speed=120.0), _make_pos("t2", "52", speed=80.0)],
            virtual_now=1000.0,
        )
        t_snap = telemetry.get_snapshot(now=1000.0)
        tv_before = t_snap.telemetry_version

        snap0 = view_state.build_snapshot(t_snap)
        self.assertIsInstance(snap0, StateSnapshot)
        self.assertEqual(snap0.theme_profile, ThemeProfile.AMBER)
        self.assertEqual(snap0.telemetry_version, tv_before)

        view_state.select_next(t_snap)
        view_state.cycle_sort_mode()
        view_state.set_filter_query("50")
        view_state.cycle_theme_profile()
        view_state.cycle_station_board(["ATH", "SKG"])

        snap1 = view_state.build_snapshot(telemetry.get_snapshot(now=1000.0))
        self.assertEqual(telemetry.telemetry_version, tv_before)
        self.assertEqual(snap1.telemetry_version, tv_before)
        self.assertGreater(view_state.view_version, 0)
        self.assertGreater(snap1.version, snap0.version)
        self.assertEqual(len(snap1.filtered_trains), 1)
        self.assertEqual(snap1.selected_station_id, "ATH")
        self.assertEqual(snap1.inspector_mode, InspectorMode.STATION)

    def test_invariants_i1_to_i4_selection_reconciliation(self) -> None:
        """TC-H2-02e: Ghost promotion (I-1), stale eviction (I-2), replay scrub (I-3), clear (I-4)."""
        facade = TrainStateStore(stale_timeout_sec=10.0)

        # I-1: Select a ghost, then ingest matching live GPS train -> selection promotes
        facade.update_ghost_trains([_make_ghost("ghost:50", "50", "sched-50")], now=1000.0)
        self.assertTrue(facade.select_by_id("ghost:50"))
        snap_ghost = facade.get_snapshot(now=1000.0)
        self.assertIsNotNone(snap_ghost.selected_ghost)
        self.assertIsNone(snap_ghost.selected_train)

        facade.update_positions(
            [_make_pos("live:50", "50", schedule_id="sched-50")],
            virtual_now=1002.0,
        )
        snap_promoted = facade.get_snapshot(now=1002.0)
        self.assertIsNotNone(snap_promoted.selected_train)
        assert snap_promoted.selected_train is not None
        self.assertEqual(snap_promoted.selected_train.position.id, "live:50")
        self.assertTrue(facade.toggle_follow_mode())

        # I-2: Prune stale live train -> selection & follow_mode clear
        pruned = facade.prune_stale_trains(max_age_sec=5.0, now=1020.0)
        self.assertEqual(pruned, 1)
        snap_pruned = facade.get_snapshot(now=1020.0)
        self.assertIsNone(snap_pruned.selected_train)
        self.assertFalse(snap_pruned.follow_mode)

        # I-3: Replay scrub removes selected train -> selection & follow_mode clear
        facade.replace_replay_state(
            [(_make_pos("r1", "54"), 2000.0)],
            virtual_now=2000.0,
        )
        self.assertTrue(facade.select_by_id("r1"))
        facade.set_follow_mode(True)
        facade.replace_replay_state(
            [(_make_pos("r2", "56"), 2010.0)],
            virtual_now=2010.0,
        )
        snap_scrub = facade.get_snapshot(now=2010.0)
        self.assertIsNone(snap_scrub.selected_train)
        self.assertFalse(snap_scrub.follow_mode)

        # I-4: clear() resets selection & inspector mode
        facade.set_selected_station("ATH")
        facade.clear()
        snap_cleared = facade.get_snapshot(now=2010.0)
        self.assertEqual(snap_cleared.inspector_mode, InspectorMode.TRAIN)
        self.assertIsNone(snap_cleared.selected_station_id)
        self.assertEqual(len(snap_cleared.trains), 0)

    def test_tui_app_accepts_pure_telemetry_store_and_view_state(self) -> None:
        """TC-H2-02f: TUIApp composes pure TelemetryStore + TUIViewState seamlessly."""
        try:
            from railmon.tui.app import TUIApp
        except ImportError:
            self.skipTest("curses runtime unavailable in this environment")

        telemetry = TelemetryStore()
        view_state = TUIViewState()
        telemetry.update_positions([_make_pos("t1", "50")], virtual_now=1000.0)
        tv_before = telemetry.telemetry_version

        mock_stdscr = MagicMock()
        mock_stdscr.getmaxyx.return_value = (40, 120)
        mock_worker = MagicMock()

        app = TUIApp(
            stdscr=mock_stdscr,
            store=telemetry,
            worker=mock_worker,
            stations=[],
            tracks=[],
            infrastructure=[],
            view_state=view_state,
        )
        self.assertIs(app.telemetry_store, telemetry)
        self.assertIs(app.view_state, view_state)

        app._cycle_sort_mode()
        app._cycle_theme()
        self.assertEqual(telemetry.telemetry_version, tv_before)
        self.assertGreater(view_state.view_version, 0)


if __name__ == "__main__":
    unittest.main()
