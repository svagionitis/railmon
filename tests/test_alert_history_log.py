"""Tests for Layer 3 AlertHistoryLog and TelemetryStore integration (TC-G5-02)."""

import threading
import unittest

from railmon.domain import AlertCategory, AlertSeverity, TrainPosition
from railmon.store import AlertHistoryLog, TelemetryStore


class TestAlertHistoryLog(unittest.TestCase):
    """Validate bounded ring eviction, deduplication, resolution, and concurrency."""

    def test_dedup_escalation_and_resolution(self) -> None:
        log = AlertHistoryLog(maxlen=50)
        self.assertFalse(
            log.sync_condition(
                "delay:t1", AlertSeverity.OK, AlertCategory.DELAY, "OK", "ok", now=100.0
            )
        )
        self.assertTrue(
            log.sync_condition(
                "delay:t1", AlertSeverity.CAREFUL, AlertCategory.DELAY, "CAREFUL", "d=4m", now=101.0
            )
        )
        # Steady-state duplicate frame is a no-op
        self.assertFalse(
            log.sync_condition(
                "delay:t1", AlertSeverity.CAREFUL, AlertCategory.DELAY, "CAREFUL", "d=5m", now=102.0
            )
        )
        # Escalation appends a new entry and resolves the prior CAREFUL entry
        self.assertTrue(
            log.sync_condition(
                "delay:t1", AlertSeverity.WARNING, AlertCategory.DELAY, "WARNING", "d=12m", now=103.0
            )
        )
        # Resolution stamps resolved_at on active WARNING entry
        self.assertTrue(
            log.sync_condition(
                "delay:t1", AlertSeverity.OK, AlertCategory.DELAY, "OK", "d=0m", now=104.0
            )
        )

        entries, active_counts, total_counts, _ = log.snapshot()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].severity, AlertSeverity.WARNING)
        self.assertEqual(entries[0].previous_severity, AlertSeverity.CAREFUL)
        self.assertEqual(entries[0].resolved_at, 104.0)
        self.assertFalse(entries[0].is_active)
        self.assertEqual(active_counts["WARNING"], 0)
        self.assertEqual(total_counts["CAREFUL"], 1)
        self.assertEqual(total_counts["WARNING"], 1)

    def test_bounded_maxlen_eviction(self) -> None:
        log = AlertHistoryLog(maxlen=10)
        for i in range(25):
            log.record_event(
                AlertSeverity.WARNING,
                AlertCategory.WATCHDOG,
                f"Event {i}",
                f"Body {i}",
                now=float(1000 + i),
            )
        entries, _, total_counts, _ = log.snapshot()
        self.assertEqual(len(entries), 10)
        self.assertEqual(entries[0].headline, "Event 24")
        self.assertEqual(entries[-1].headline, "Event 15")
        self.assertEqual(total_counts["WARNING"], 25)

    def test_concurrent_writers_and_readers(self) -> None:
        log = AlertHistoryLog(maxlen=100)
        errors = []

        def writer(worker_id: int) -> None:
            try:
                for idx in range(40):
                    sev = AlertSeverity.WARNING if idx % 2 == 0 else AlertSeverity.OK
                    log.sync_condition(
                        f"delay:w{worker_id}",
                        sev,
                        AlertCategory.DELAY,
                        f"W{worker_id}-{idx}",
                        "msg",
                        now=float(2000 + idx),
                    )
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        def reader() -> None:
            try:
                for _ in range(40):
                    log.snapshot()
                    log.query(min_severity=AlertSeverity.CAREFUL, limit=20)
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
        threads.append(threading.Thread(target=reader))
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        self.assertEqual(errors, [])


class TestTelemetryStoreAlertIntegration(unittest.TestCase):
    """Validate TelemetryStore populates alert_history and resolves on prune."""

    def test_delay_transition_and_prune_resolution(self) -> None:
        store = TelemetryStore(stale_timeout_sec=300.0)
        pos1 = TrainPosition.from_dict(
            {
                "id": "t52",
                "trainNumber": "IC 52",
                "lat": 38.0,
                "lng": 23.7,
                "speed": 100.0,
                "delay": 12,
            }
        )
        store.update_positions([pos1])
        snap = store.get_snapshot()
        self.assertEqual(snap.active_alert_counts.get("WARNING", 0), 1)
        self.assertTrue(any(e.source_key == "delay:t52" and e.is_active for e in snap.alert_history))

        # Prune stale train resolves its active alerts
        future_ts = snap.last_stream_update + 50.0
        pruned = store.prune_stale_trains(max_age_sec=10.0, now=future_ts)
        self.assertEqual(pruned, 1)
        snap2 = store.get_snapshot(now=future_ts)
        self.assertEqual(snap2.active_alert_counts.get("WARNING", 0), 0)
        delay_entries = [e for e in snap2.alert_history if e.source_key == "delay:t52"]
        self.assertTrue(all(not e.is_active for e in delay_entries))


if __name__ == "__main__":
    unittest.main()
