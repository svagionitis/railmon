"""Unit and integration tests for G8: Light-Background Theme & --compact Layout."""

import curses
import unittest
from unittest.mock import MagicMock, patch

from railmon.cli.parser import build_parser
from railmon.domain import LayoutMode, ThemeProfile, TrainPosition, get_next_layout_mode
from railmon.store import TelemetryStore
from railmon.tui.app import TUIApp
from railmon.tui.canvas import GREECE_PRESET, GeoProjector, Viewport
from railmon.tui.renderer import (
    MIN_COLS,
    MIN_COMPACT_COLS,
    MIN_COMPACT_ROWS,
    MIN_ROWS,
    PaneGeometry,
    TUIRenderer,
)
from railmon.tui.theme import (
    PAIR_DEFAULT,
    PAIR_ROSTER_SELECT,
    PAIR_STATUS_BAR,
    PAIR_TRAIN_ALERT,
    PAIR_TRAIN_WARN,
    get_theme_spec,
)
from railmon.tui.view_state import TUIViewState, TrainStateStore


class _DummyWin:
    """Minimal mock curses window supporting erase/addstr/box/border/subwin/getmaxyx."""

    def __init__(self, h: int, w: int, y: int = 0, x: int = 0) -> None:
        self.h = h
        self.w = w
        self.y = y
        self.x = x
        self.writes: list[tuple[int, int, str]] = []

    def getmaxyx(self) -> tuple[int, int]:
        return (self.h, self.w)

    def erase(self) -> None:
        self.writes.clear()

    def clear(self) -> None:
        self.writes.clear()

    def box(self) -> None:
        pass

    def border(self, *_args: object) -> None:
        pass

    def addstr(self, y: int, x: int, text: str, *_args: object) -> None:
        self.writes.append((y, x, text))

    def noutrefresh(self) -> None:
        pass

    def refresh(self) -> None:
        pass

    def touchwin(self) -> None:
        pass

    def subwin(self, h: int, w: int, y: int, x: int) -> "_DummyWin":
        if h <= 0 or w <= 0:
            raise curses.error("zero-sized subwin")
        return _DummyWin(h, w, y, x)


class TestLightThemeAndLayoutDomain(unittest.TestCase):
    """Test Layer 2 LayoutMode enum and ThemeProfile.LIGHT specification."""

    def test_layout_mode_cycle(self) -> None:
        self.assertEqual(get_next_layout_mode(LayoutMode.FULL), LayoutMode.COMPACT_ROSTER)
        self.assertEqual(
            get_next_layout_mode(LayoutMode.COMPACT_ROSTER), LayoutMode.COMPACT_MAP
        )
        self.assertEqual(get_next_layout_mode(LayoutMode.COMPACT_MAP), LayoutMode.FULL)

    def test_layout_mode_type_validation(self) -> None:
        with self.assertRaises(TypeError):
            get_next_layout_mode("full")  # type: ignore[arg-type]

    def test_light_theme_spec_properties(self) -> None:
        spec = get_theme_spec(ThemeProfile.LIGHT)
        self.assertEqual(spec.profile, ThemeProfile.LIGHT)
        self.assertFalse(spec.has_custom_bg)
        # Default foreground uses dark charcoal on default terminal bg (-1)
        default_pair = spec.pairs[PAIR_DEFAULT]
        self.assertEqual(default_pair.bg_256, -1)
        self.assertEqual(default_pair.bg_16, -1)
        self.assertEqual(default_pair.fg_16, getattr(curses, "COLOR_BLACK", 0))
        # High-contrast inverted selection and status bar
        self.assertEqual(spec.pairs[PAIR_ROSTER_SELECT].fg_256, 255)
        self.assertEqual(spec.pairs[PAIR_STATUS_BAR].fg_256, 255)
        # Warning avoids yellow-on-white in 16-color fallback
        self.assertNotEqual(
            spec.pairs[PAIR_TRAIN_WARN].fg_16, getattr(curses, "COLOR_YELLOW", 3)
        )
        self.assertEqual(
            spec.pairs[PAIR_TRAIN_ALERT].fg_16, getattr(curses, "COLOR_RED", 1)
        )


class TestCompactPaneGeometry(unittest.TestCase):
    """Test PaneGeometry.calculate across FULL, COMPACT_ROSTER, and COMPACT_MAP."""

    def test_full_mode_preserves_80x24_floor(self) -> None:
        g_small = PaneGeometry.calculate(23, 79, layout_mode=LayoutMode.FULL)
        self.assertFalse(g_small.is_valid)
        self.assertEqual(g_small.layout_mode, LayoutMode.FULL)

        g_ok = PaneGeometry.calculate(MIN_ROWS, MIN_COLS, layout_mode=LayoutMode.FULL)
        self.assertTrue(g_ok.is_valid)
        self.assertGreater(g_ok.map_w, 0)
        self.assertGreater(g_ok.roster_w, 0)
        self.assertGreater(g_ok.inspector_w, 0)

    def test_compact_roster_geometry_40x12_floor(self) -> None:
        g_too_small = PaneGeometry.calculate(
            MIN_COMPACT_ROWS - 1, MIN_COMPACT_COLS - 1, layout_mode=LayoutMode.COMPACT_ROSTER
        )
        self.assertFalse(g_too_small.is_valid)

        g = PaneGeometry.calculate(
            MIN_COMPACT_ROWS, MIN_COMPACT_COLS, layout_mode=LayoutMode.COMPACT_ROSTER
        )
        self.assertTrue(g.is_valid)
        self.assertEqual(g.layout_mode, LayoutMode.COMPACT_ROSTER)
        self.assertEqual(g.roster_x, 0)
        self.assertEqual(g.roster_y, 1)
        self.assertEqual(g.roster_w, MIN_COMPACT_COLS)
        self.assertEqual(g.roster_h, MIN_COMPACT_ROWS - 2)
        self.assertEqual(g.map_w, 0)
        self.assertEqual(g.map_h, 0)
        self.assertEqual(g.inspector_w, 0)
        self.assertEqual(g.inspector_h, 0)

    def test_compact_map_geometry_40x12_floor(self) -> None:
        g = PaneGeometry.calculate(18, 60, layout_mode=LayoutMode.COMPACT_MAP)
        self.assertTrue(g.is_valid)
        self.assertEqual(g.layout_mode, LayoutMode.COMPACT_MAP)
        self.assertEqual(g.map_x, 0)
        self.assertEqual(g.map_y, 1)
        self.assertEqual(g.map_w, 60)
        self.assertEqual(g.map_h, 16)
        self.assertEqual(g.roster_w, 0)
        self.assertEqual(g.roster_h, 0)
        self.assertEqual(g.inspector_w, 0)
        self.assertEqual(g.inspector_h, 0)

    def test_invalid_layout_mode_raises(self) -> None:
        with self.assertRaises(TypeError):
            PaneGeometry.calculate(24, 80, layout_mode="compact")  # type: ignore[arg-type]


class TestCompactViewStateAndApp(unittest.TestCase):
    """Test TUIViewState isolation, TUIApp z/Z toggle, subwins, mouse, and 40x12 render."""

    def test_layout_change_preserves_telemetry_version(self) -> None:
        tstore = TelemetryStore()
        vstate = TUIViewState(initial_layout=LayoutMode.FULL)
        store = TrainStateStore(telemetry_store=tstore, view_state=vstate)

        before_tv = store.telemetry_version
        before_snap = store.get_snapshot()
        self.assertEqual(before_snap.layout_mode, LayoutMode.FULL)

        nxt = store.cycle_layout_mode()
        self.assertEqual(nxt, LayoutMode.COMPACT_ROSTER)
        self.assertEqual(store.telemetry_version, before_tv)
        self.assertEqual(store.get_snapshot().layout_mode, LayoutMode.COMPACT_ROSTER)

    def test_app_z_hotkey_cycles_layout_and_subwins(self) -> None:
        stdscr = _DummyWin(14, 44)
        store = TrainStateStore()
        worker = MagicMock()
        app = TUIApp(
            stdscr=stdscr,
            store=store,
            worker=worker,
            stations=[],
            tracks=[],
            infrastructure=[],
            initial_layout=LayoutMode.FULL,
        )
        app.rebuild_windows()
        # 44x14 is undersized in FULL mode -> only root window
        self.assertFalse(app.geometry.is_valid)
        self.assertEqual(set(app.windows.keys()), {"root"})

        # Press 'z' -> COMPACT_ROSTER (valid at 44x14)
        self.assertTrue(app.process_input(ord("z")))
        self.assertEqual(app.view_state.layout_mode, LayoutMode.COMPACT_ROSTER)
        self.assertTrue(app.geometry.is_valid)
        self.assertEqual(set(app.windows.keys()), {"root", "header", "roster", "status"})

        # Press 'Z' -> COMPACT_MAP (valid at 44x14)
        self.assertTrue(app.process_input(ord("Z")))
        self.assertEqual(app.view_state.layout_mode, LayoutMode.COMPACT_MAP)
        self.assertTrue(app.geometry.is_valid)
        self.assertEqual(set(app.windows.keys()), {"root", "header", "map", "status"})

        # Press 'z' -> back to FULL (undersized at 44x14)
        self.assertTrue(app.process_input(ord("z")))
        self.assertEqual(app.view_state.layout_mode, LayoutMode.FULL)
        self.assertFalse(app.geometry.is_valid)

    def test_render_all_compact_40x12_utf8_and_ascii(self) -> None:
        store = TrainStateStore(initial_layout=LayoutMode.COMPACT_ROSTER)
        store.update_positions(
            [
                TrainPosition.from_dict(
                    {
                        "id": "t1",
                        "trainNumber": "IC50",
                        "lat": 38.0,
                        "lng": 23.7,
                        "speed": 120.0,
                        "delay": 2.0,
                        "corridor": "PATHE",
                    }
                )
            ]
        )
        for ascii_mode in (False, True):
            for mode in (LayoutMode.COMPACT_ROSTER, LayoutMode.COMPACT_MAP):
                store.set_layout_mode(mode)
                stdscr = _DummyWin(MIN_COMPACT_ROWS, MIN_COMPACT_COLS)
                geom = PaneGeometry.calculate(
                    MIN_COMPACT_ROWS, MIN_COMPACT_COLS, layout_mode=mode
                )
                windows: dict[str, _DummyWin] = {
                    "root": stdscr,
                    "header": stdscr.subwin(geom.header_h, geom.header_w, geom.header_y, geom.header_x),
                    "status": stdscr.subwin(geom.status_h, geom.status_w, geom.status_y, geom.status_x),
                }
                if geom.roster_h > 0 and geom.roster_w > 0:
                    windows["roster"] = stdscr.subwin(
                        geom.roster_h, geom.roster_w, geom.roster_y, geom.roster_x
                    )
                if geom.map_h > 0 and geom.map_w > 0:
                    windows["map"] = stdscr.subwin(geom.map_h, geom.map_w, geom.map_y, geom.map_x)

                renderer = TUIRenderer(stations=[], tracks=[], ascii_mode=ascii_mode)
                vp = Viewport(
                    center=GREECE_PRESET.center,
                    zoom=1.0,
                    width_cells=max(1, geom.map_w - 2) if geom.map_w > 2 else 38,
                    height_cells=max(1, geom.map_h - 2) if geom.map_h > 2 else 8,
                )
                renderer.render_all(
                    windows=windows,
                    geometry=geom,
                    snapshot=store.get_snapshot(),
                    projector=GeoProjector(vp),
                )
                # Verify header rendered compact tag
                header_text = "".join(t for _, _, t in windows["header"].writes)
                self.assertIn("COMPACT:", header_text)

    def test_mouse_ignores_hidden_panes_in_compact_mode(self) -> None:
        stdscr = _DummyWin(14, 44)
        store = TrainStateStore(initial_layout=LayoutMode.COMPACT_ROSTER)
        app = TUIApp(
            stdscr=stdscr,
            store=store,
            worker=MagicMock(),
            stations=[],
            tracks=[],
            infrastructure=[],
        )
        app.rebuild_windows()
        app._handle_map_mouse = MagicMock()  # type: ignore[method-assign]
        app._handle_inspector_mouse = MagicMock()  # type: ignore[method-assign]
        app._handle_roster_mouse = MagicMock()  # type: ignore[method-assign]

        with patch("curses.getmouse", return_value=(0, 5, 5, 0, getattr(curses, "BUTTON1_CLICKED", 1))):
            app._handle_mouse_input()

        app._handle_roster_mouse.assert_called_once()
        app._handle_map_mouse.assert_not_called()
        app._handle_inspector_mouse.assert_not_called()


class TestCLILightAndCompactFlags(unittest.TestCase):
    """Test CLI parser flags --theme light and --compact."""

    def test_parser_accepts_theme_light_and_compact(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--tui", "--theme", "light", "--compact"])
        self.assertTrue(args.tui)
        self.assertEqual(args.theme, "light")
        self.assertTrue(args.compact)

    def test_parser_compact_default_false(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--tui"])
        self.assertFalse(args.compact)


if __name__ == "__main__":
    unittest.main()
