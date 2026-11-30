"""Tests for Layer 4 TUI 4-tier palette, delay coloring, and Alert Log modal (TC-G5-03)."""

import unittest

from railmon.domain import AlertCategory, AlertSeverity, ThemeProfile, TrainPosition
from railmon.tui.app import TUIApp
from railmon.tui.renderer import TUIRenderer, get_delay_color_pair
from railmon.tui.theme import (
    PAIR_TRAIN_ALERT,
    PAIR_TRAIN_CAREFUL,
    PAIR_TRAIN_ON_TIME,
    PAIR_TRAIN_WARN,
    get_severity_color_pair,
    get_theme_spec,
)
from railmon.tui.view_state import InputMode, TrainStateStore


class _DummyWindow:
    """Minimal headless curses window stub for modal rendering tests."""

    def __init__(self, height: int = 24, width: int = 80) -> None:
        self.height = height
        self.width = width
        self.writes = []

    def getmaxyx(self):
        return (self.height, self.width)

    def addnstr(self, y: int, x: int, text: str, n: int, attr: int = 0) -> None:
        self.writes.append((y, x, text[:n], attr))

    def addstr(self, y: int, x: int, text: str, attr: int = 0) -> None:
        self.writes.append((y, x, text, attr))

    def erase(self) -> None:
        self.writes.clear()


class TestTUIAlertPaletteAndModal(unittest.TestCase):
    """Validate PAIR_TRAIN_CAREFUL across all themes and Alert Log modal interaction."""

    def test_all_themes_define_careful_pair(self) -> None:
        for profile in ThemeProfile:
            spec = get_theme_spec(profile)
            self.assertIn(PAIR_TRAIN_CAREFUL, spec.pairs)

    def test_four_tier_delay_color_mapping(self) -> None:
        self.assertEqual(get_severity_color_pair(AlertSeverity.OK), PAIR_TRAIN_ON_TIME)
        self.assertEqual(get_severity_color_pair(AlertSeverity.CAREFUL), PAIR_TRAIN_CAREFUL)
        self.assertEqual(get_severity_color_pair(AlertSeverity.WARNING), PAIR_TRAIN_WARN)
        self.assertEqual(get_severity_color_pair(AlertSeverity.CRITICAL), PAIR_TRAIN_ALERT)

        self.assertEqual(get_delay_color_pair(1.0), PAIR_TRAIN_ON_TIME)
        self.assertEqual(get_delay_color_pair(5.0), PAIR_TRAIN_CAREFUL)
        self.assertEqual(get_delay_color_pair(12.0), PAIR_TRAIN_WARN)
        self.assertEqual(get_delay_color_pair(25.0), PAIR_TRAIN_ALERT)

    def test_alert_log_hotkey_filtering_and_clearing(self) -> None:
        store = TrainStateStore()
        store.record_external_alert(
            AlertSeverity.CRITICAL,
            AlertCategory.WATCHDOG,
            "CRIT TEST",
            "Critical body",
            now=1700000000.0,
        )
        app = TUIApp(stdscr=_DummyWindow(24, 80), store=store, worker=None)
        self.assertEqual(app.input_mode, InputMode.NORMAL)

        # Shift+L opens ALERT_LOG modal
        self.assertTrue(app.process_input(ord("L")))
        self.assertEqual(app.input_mode, InputMode.ALERT_LOG)
        self.assertTrue(app.show_alert_log)

        # Filter keys 1/2/3/0
        self.assertTrue(app.process_input(ord("3")))
        self.assertEqual(app.alert_log_min_severity, AlertSeverity.CRITICAL)
        self.assertTrue(app.process_input(ord("0")))
        self.assertIsNone(app.alert_log_min_severity)

        # Clear key 'x'
        self.assertTrue(app.process_input(ord("x")))
        self.assertEqual(len(store.get_snapshot().alert_history), 0)

        # Close with ESC
        self.assertTrue(app.process_input(27))
        self.assertEqual(app.input_mode, InputMode.NORMAL)
        self.assertFalse(app.show_alert_log)

    def test_render_alert_log_modal_headless_sizes(self) -> None:
        store = TrainStateStore()
        store.update_positions(
            [
                TrainPosition.from_dict(
                    {
                        "id": "t52",
                        "trainNumber": "IC 52",
                        "lat": 38.0,
                        "lng": 23.7,
                        "speed": 90.0,
                        "delay": 22,
                    }
                )
            ]
        )
        snap = store.get_snapshot()
        renderer = TUIRenderer(tracks=[], stations={}, ascii_mode=True)

        # Standard 80x24 renders modal header and entry
        win80 = _DummyWindow(24, 80)
        renderer.render_alert_log_modal(win80, 24, 80, snap)
        rendered_text = "\n".join(text for _, _, text, _ in win80.writes)
        self.assertIn("ALERT HISTORY LOG", rendered_text)
        self.assertIn("IC 52", rendered_text)

        # Sub-minimum 40x10 renders safely without crashing
        win40 = _DummyWindow(10, 40)
        renderer.render_alert_log_modal(win40, 10, 40, snap)
        self.assertGreater(len(win40.writes), 0)


if __name__ == "__main__":
    unittest.main()
