"""Unit & PEP 495 parity tests for railmon.domain.timezone.AthensFallbackTZ (TC-L1-01..05)."""

from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from railmon.domain.timezone import AthensFallbackTZ


class TestAthensFallbackTZ(unittest.TestCase):
    """Verify PEP 495 fold handling, fromutc() bijectivity, and ZoneInfo parity."""

    def setUp(self) -> None:
        self.tz = AthensFallbackTZ()

    def test_tc_l1_01_october_fallback_fold_disambiguation(self) -> None:
        """TC-L1-01: Ambiguous October 03:00-04:00 distinguishes fold=0 (EEST) vs fold=1 (EET)."""
        for year, day in ((2025, 26), (2026, 25), (2027, 31)):
            for minute in (0, 30, 59):
                dt_f0 = datetime(year, 10, day, 3, minute, tzinfo=self.tz, fold=0)
                dt_f1 = datetime(year, 10, day, 3, minute, tzinfo=self.tz, fold=1)

                self.assertEqual(dt_f0.utcoffset(), timedelta(hours=3))
                self.assertEqual(dt_f0.dst(), timedelta(hours=1))
                self.assertEqual(dt_f0.tzname(), "EEST")

                self.assertEqual(dt_f1.utcoffset(), timedelta(hours=2))
                self.assertEqual(dt_f1.dst(), timedelta(0))
                self.assertEqual(dt_f1.tzname(), "EET")

                utc_f0 = dt_f0.astimezone(timezone.utc)
                utc_f1 = dt_f1.astimezone(timezone.utc)
                self.assertEqual(utc_f0, datetime(year, 10, day, 0, minute, tzinfo=timezone.utc))
                self.assertEqual(utc_f1, datetime(year, 10, day, 1, minute, tzinfo=timezone.utc))

    def test_tc_l1_02_fromutc_october_fallback_monotonic_and_bijective(self) -> None:
        """TC-L1-02: fromutc() maps Oct [01:00Z, 02:00Z) to [03:00, 04:00) EET (fold=1) with lossless round-trip."""
        base_utc = datetime(2026, 10, 25, 0, 0, tzinfo=timezone.utc)
        for step_min in range(0, 181, 15):
            utc_dt = base_utc + timedelta(minutes=step_min)
            local_dt = utc_dt.astimezone(self.tz)

            if step_min < 60:
                self.assertEqual(local_dt.hour, 3)
                self.assertEqual(local_dt.minute, step_min)
                self.assertEqual(local_dt.fold, 0)
                self.assertEqual(local_dt.tzname(), "EEST")
                self.assertEqual(local_dt.utcoffset(), timedelta(hours=3))
            elif step_min < 120:
                self.assertEqual(local_dt.hour, 3)
                self.assertEqual(local_dt.minute, step_min - 60)
                self.assertEqual(local_dt.fold, 1)
                self.assertEqual(local_dt.tzname(), "EET")
                self.assertEqual(local_dt.utcoffset(), timedelta(hours=2))
            else:
                self.assertEqual(local_dt.hour, 4 + (step_min - 120) // 60)
                self.assertEqual(local_dt.minute, (step_min - 120) % 60)
                self.assertEqual(local_dt.fold, 0)
                self.assertEqual(local_dt.tzname(), "EET")
                self.assertEqual(local_dt.utcoffset(), timedelta(hours=2))

            # Lossless round-trip back to UTC
            self.assertEqual(local_dt.astimezone(timezone.utc), utc_dt)

    def test_tc_l1_03_march_spring_forward_gap_and_fromutc(self) -> None:
        """TC-L1-03: March spring-forward jumps 02:59:59 EET -> 04:00:00 EEST and obeys PEP 495 gap fold."""
        before_utc = datetime(2026, 3, 29, 0, 59, 59, tzinfo=timezone.utc)
        at_utc = datetime(2026, 3, 29, 1, 0, 0, tzinfo=timezone.utc)

        before_local = before_utc.astimezone(self.tz)
        at_local = at_utc.astimezone(self.tz)

        self.assertEqual((before_local.hour, before_local.minute, before_local.second), (2, 59, 59))
        self.assertEqual(before_local.tzname(), "EET")
        self.assertEqual(before_local.fold, 0)

        self.assertEqual((at_local.hour, at_local.minute, at_local.second), (4, 0, 0))
        self.assertEqual(at_local.tzname(), "EEST")
        self.assertEqual(at_local.fold, 0)

        # PEP 495 gap semantics for non-existent [03:00, 04:00) local time
        gap_f0 = datetime(2026, 3, 29, 3, 30, tzinfo=self.tz, fold=0)
        gap_f1 = datetime(2026, 3, 29, 3, 30, tzinfo=self.tz, fold=1)
        self.assertEqual(gap_f0.utcoffset(), timedelta(hours=2))
        self.assertEqual(gap_f0.tzname(), "EET")
        self.assertEqual(gap_f1.utcoffset(), timedelta(hours=3))
        self.assertEqual(gap_f1.tzname(), "EEST")

    def test_tc_l1_04_fromutc_contract_validation_and_none_dt(self) -> None:
        """TC-L1-04: None arguments and invalid fromutc() tzinfo inputs follow stdlib contracts."""
        self.assertEqual(self.tz.dst(None), timedelta(0))
        self.assertEqual(self.tz.utcoffset(None), timedelta(hours=2))
        self.assertEqual(self.tz.tzname(None), "EET")

        with self.assertRaises(ValueError):
            self.tz.fromutc(datetime(2026, 10, 25, 1, 0, tzinfo=timezone.utc))

        with self.assertRaises(TypeError):
            self.tz.fromutc("not-a-datetime")  # type: ignore[arg-type]

    def test_tc_l1_05_differential_parity_with_zoneinfo(self) -> None:
        """TC-L1-05: Differential parity with IANA ZoneInfo('Europe/Athens') across 2024-2028."""
        try:
            iana_tz = ZoneInfo("Europe/Athens")
        except (ZoneInfoNotFoundError, KeyError, OSError):
            self.skipTest("IANA tzdata not installed in this environment")

        for year in range(2024, 2029):
            mar_sun = AthensFallbackTZ._last_sunday(year, 3)
            oct_sun = AthensFallbackTZ._last_sunday(year, 10)

            for month, day in ((3, mar_sun), (10, oct_sun)):
                # Check UTC -> local conversion across 4 hours around transition
                start = datetime(year, month, day, 0, 0, tzinfo=timezone.utc)
                for offset_min in range(0, 241, 15):
                    u = start + timedelta(minutes=offset_min)
                    loc_fb = u.astimezone(self.tz)
                    loc_zi = u.astimezone(iana_tz)
                    self.assertEqual(
                        (loc_fb.year, loc_fb.month, loc_fb.day, loc_fb.hour, loc_fb.minute, loc_fb.fold),
                        (loc_zi.year, loc_zi.month, loc_zi.day, loc_zi.hour, loc_zi.minute, loc_zi.fold),
                        f"fromutc mismatch at {u.isoformat()}",
                    )
                    self.assertEqual(loc_fb.utcoffset(), loc_zi.utcoffset())
                    self.assertEqual(loc_fb.dst(), loc_zi.dst())
                    self.assertEqual(loc_fb.tzname(), loc_zi.tzname())

                # Check local wall time with both fold=0 and fold=1 across 02:00..05:00
                for hour in (2, 3, 4):
                    for minute in (0, 30, 59):
                        for fold in (0, 1):
                            dt_fb = datetime(year, month, day, hour, minute, tzinfo=self.tz, fold=fold)
                            dt_zi = datetime(year, month, day, hour, minute, tzinfo=iana_tz, fold=fold)
                            self.assertEqual(
                                dt_fb.utcoffset(),
                                dt_zi.utcoffset(),
                                f"utcoffset mismatch at {dt_fb} fold={fold}",
                            )
                            self.assertEqual(dt_fb.dst(), dt_zi.dst())
                            self.assertEqual(dt_fb.tzname(), dt_zi.tzname())


if __name__ == "__main__":
    unittest.main()
