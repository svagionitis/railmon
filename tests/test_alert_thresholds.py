"""Tests for Layer 2 tiered AlertSeverity, ThresholdConfig, and watchdog bridges (TC-G5-01)."""

import math
import unittest

from railmon.alerts.evaluator import WatchAlertEvent, WatchTriggerType
from railmon.domain import (
    SEVERITY_RANK,
    AlertCategory,
    AlertLogEntry,
    AlertSeverity,
    ThresholdConfig,
    evaluate_threshold,
    severity_rank,
)
from railmon.safety.conflicts import ConflictSeverity
from railmon.safety.sensor_health import SensorHealthAssessment, SensorHealthState
from railmon.safety.speed import OverspeedSeverity


class TestAlertSeverityAndThresholds(unittest.TestCase):
    """Validate 4-tier severity ordering, threshold monotonicity, and edge cases."""

    def test_severity_rank_ordering(self) -> None:
        self.assertEqual(severity_rank(AlertSeverity.OK), 0)
        self.assertEqual(severity_rank(AlertSeverity.CAREFUL), 1)
        self.assertEqual(severity_rank(AlertSeverity.WARNING), 2)
        self.assertEqual(severity_rank(AlertSeverity.CRITICAL), 3)
        self.assertEqual(len(SEVERITY_RANK), 4)

    def test_evaluate_threshold_boundaries_and_non_finite(self) -> None:
        self.assertEqual(evaluate_threshold(-2.0, 3.0, 10.0, 20.0), AlertSeverity.OK)
        self.assertEqual(evaluate_threshold(2.99, 3.0, 10.0, 20.0), AlertSeverity.OK)
        self.assertEqual(evaluate_threshold(3.0, 3.0, 10.0, 20.0), AlertSeverity.CAREFUL)
        self.assertEqual(evaluate_threshold(9.9, 3.0, 10.0, 20.0), AlertSeverity.CAREFUL)
        self.assertEqual(evaluate_threshold(10.0, 3.0, 10.0, 20.0), AlertSeverity.WARNING)
        self.assertEqual(evaluate_threshold(19.9, 3.0, 10.0, 20.0), AlertSeverity.WARNING)
        self.assertEqual(evaluate_threshold(20.0, 3.0, 10.0, 20.0), AlertSeverity.CRITICAL)
        self.assertEqual(evaluate_threshold(math.nan, 3.0, 10.0, 20.0), AlertSeverity.OK)
        self.assertEqual(evaluate_threshold(math.inf, 3.0, 10.0, 20.0), AlertSeverity.OK)

    def test_threshold_config_monotonicity_validation(self) -> None:
        cfg = ThresholdConfig()
        self.assertEqual(cfg.evaluate_delay(0.0), AlertSeverity.OK)
        self.assertEqual(cfg.evaluate_delay(5.0), AlertSeverity.CAREFUL)
        self.assertEqual(cfg.evaluate_delay(12.0), AlertSeverity.WARNING)
        self.assertEqual(cfg.evaluate_delay(25.0), AlertSeverity.CRITICAL)

        with self.assertRaises(ValueError):
            ThresholdConfig(delay_careful_min=15.0, delay_warning_min=10.0, delay_critical_min=20.0)
        with self.assertRaises(ValueError):
            ThresholdConfig(stale_careful_sec=math.nan)

    def test_alert_log_entry_to_dict(self) -> None:
        entry = AlertLogEntry(
            entry_id=7,
            timestamp=1700000000.1234,
            severity=AlertSeverity.WARNING,
            category=AlertCategory.DELAY,
            source_key="delay:t52",
            headline="DELAY WARNING: Train IC 52 (+12m)",
            message="Delay reached +12m",
            train_id="t52",
            train_number="IC 52",
            previous_severity=AlertSeverity.CAREFUL,
        )
        self.assertTrue(entry.is_active)
        data = entry.to_dict()
        self.assertEqual(data["severity"], "WARNING")
        self.assertEqual(data["category"], "delay")
        self.assertEqual(data["previous_severity"], "CAREFUL")
        self.assertTrue(data["is_active"])
        self.assertIsNone(data["resolved_at"])


class TestWatchdogSeverityBridges(unittest.TestCase):
    """Validate mapping from existing safety/alert enums to AlertSeverity."""

    def test_conflict_severity_bridge(self) -> None:
        self.assertEqual(ConflictSeverity.CRITICAL.to_alert_severity(), AlertSeverity.CRITICAL)
        self.assertEqual(ConflictSeverity.WARNING.to_alert_severity(), AlertSeverity.WARNING)
        self.assertEqual(ConflictSeverity.ADVISORY.to_alert_severity(), AlertSeverity.CAREFUL)

    def test_overspeed_severity_bridge(self) -> None:
        self.assertEqual(OverspeedSeverity.NORMAL.to_alert_severity(), AlertSeverity.OK)
        self.assertEqual(OverspeedSeverity.ADVISORY.to_alert_severity(), AlertSeverity.CAREFUL)
        self.assertEqual(OverspeedSeverity.OVERSPEED.to_alert_severity(), AlertSeverity.WARNING)
        self.assertEqual(OverspeedSeverity.TSR_VIOLATION.to_alert_severity(), AlertSeverity.CRITICAL)

    def test_sensor_health_severity_bridge(self) -> None:
        def _assess(st: SensorHealthState) -> SensorHealthAssessment:
            return SensorHealthAssessment(
                state=st,
                elapsed_sec=0.0,
                static_duration_sec=0.0,
                displacement_m=0.0,
                current_speed_kmh=0.0,
            )

        self.assertEqual(_assess(SensorHealthState.NORMAL_MOTION).alert_severity, AlertSeverity.OK)
        self.assertEqual(_assess(SensorHealthState.STATION_DWELL).alert_severity, AlertSeverity.OK)
        self.assertEqual(_assess(SensorHealthState.SIGNAL_HALT).alert_severity, AlertSeverity.CAREFUL)
        self.assertEqual(_assess(SensorHealthState.TUNNEL_TRANSIT).alert_severity, AlertSeverity.CAREFUL)
        self.assertEqual(_assess(SensorHealthState.STALE).alert_severity, AlertSeverity.WARNING)
        self.assertEqual(_assess(SensorHealthState.FROZEN).alert_severity, AlertSeverity.CRITICAL)
        self.assertEqual(_assess(SensorHealthState.DROPPED).alert_severity, AlertSeverity.CRITICAL)

    def test_watch_alert_event_severity(self) -> None:
        ev = WatchAlertEvent(
            timestamp="2026-11-30 11:00:00",
            train_number="IC 52",
            trigger_type=WatchTriggerType.TELEMETRY_LOST,
            headline="SIGNAL LOST",
            message="No telemetry",
            current_speed_kmh=0.0,
            current_delay_min=5.0,
            delay_delta_min=0.0,
        )
        self.assertEqual(ev.resolved_severity, AlertSeverity.CRITICAL)
        self.assertEqual(ev.to_dict()["severity"], "CRITICAL")


if __name__ == "__main__":
    unittest.main()
