"""Zero-dependency Europe/Athens (EET/EEST) timezone resolver (Layer 2 pure stdlib)."""

from datetime import datetime, timedelta, tzinfo
from typing import Final, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

__all__ = ["ATHENS_TZ", "AthensFallbackTZ", "get_athens_tz"]


class AthensFallbackTZ(tzinfo):
    """Zero-dependency EU EET (UTC+2) / EEST (UTC+3) tzinfo fallback when tzdata is absent.

    Follows EU Directive 2000/84/EC and PEP 495 (`dt.fold`):
      - DST starts last Sunday of March at 01:00 UTC (03:00 -> 04:00 local).
      - DST ends last Sunday of October at 01:00 UTC (04:00 -> 03:00 local).
    """

    _ZERO: Final[timedelta] = timedelta(0)
    _HOUR: Final[timedelta] = timedelta(hours=1)
    _STD: Final[timedelta] = timedelta(hours=2)

    @staticmethod
    def _last_sunday(year: int, month: int) -> int:
        """Compute the day-of-month of the last Sunday in a 31-day month."""
        last_day = datetime(year, month, 31)
        return 31 - ((last_day.weekday() + 1) % 7)

    @classmethod
    def _transition_bounds_utc(cls, year: int) -> Tuple[datetime, datetime]:
        """Return (dst_start_utc, dst_end_utc) as naive UTC datetimes for year."""
        start_utc = datetime(year, 3, cls._last_sunday(year, 3), 1, 0)
        end_utc = datetime(year, 10, cls._last_sunday(year, 10), 1, 0)
        return start_utc, end_utc

    def _is_dst(self, dt: Optional[datetime]) -> bool:
        """Return True if local wall-clock dt falls in EU Summer Time (EEST) per PEP 495."""
        if dt is None:
            return False
        year = dt.year
        naive = dt.replace(tzinfo=None)
        mar_sun = self._last_sunday(year, 3)
        oct_sun = self._last_sunday(year, 10)

        mar_gap_start = datetime(year, 3, mar_sun, 3, 0)
        if naive < mar_gap_start:
            return False

        mar_gap_end = datetime(year, 3, mar_sun, 4, 0)
        if naive < mar_gap_end:
            # Non-existent spring-forward gap: fold=0 -> pre-transition (EET), fold=1 -> post (EEST)
            return dt.fold == 1

        oct_fold_start = datetime(year, 10, oct_sun, 3, 0)
        if naive < oct_fold_start:
            return True

        oct_fold_end = datetime(year, 10, oct_sun, 4, 0)
        if naive < oct_fold_end:
            # Ambiguous fall-back hour: fold=0 -> first pass (EEST), fold=1 -> second pass (EET)
            return dt.fold == 0

        return False

    def dst(self, dt: Optional[datetime]) -> timedelta:
        """Return DST offset (+1h in EEST, 0 in EET)."""
        return self._HOUR if self._is_dst(dt) else self._ZERO

    def utcoffset(self, dt: Optional[datetime]) -> timedelta:
        """Return total UTC offset (+3h in EEST, +2h in EET)."""
        return self._STD + self.dst(dt)

    def tzname(self, dt: Optional[datetime]) -> str:
        """Return timezone abbreviation ('EEST' or 'EET')."""
        return "EEST" if self._is_dst(dt) else "EET"

    def fromutc(self, dt: datetime) -> datetime:
        """Convert a UTC-valued datetime with tzinfo=self to local Athens time with exact fold."""
        if not isinstance(dt, datetime):
            raise TypeError("fromutc() requires a datetime argument")
        if dt.tzinfo is not self:
            raise ValueError("dt.tzinfo is not self")

        utc_naive = dt.replace(tzinfo=None)
        start_utc, end_utc = self._transition_bounds_utc(utc_naive.year)
        if start_utc <= utc_naive < end_utc:
            return (dt + self._STD + self._HOUR).replace(fold=0)

        fold = 1 if end_utc <= utc_naive < (end_utc + self._HOUR) else 0
        return (dt + self._STD).replace(fold=fold)


def get_athens_tz() -> tzinfo:
    """Resolve Europe/Athens tzinfo with EU EET/EEST DST fallback if tzdata is absent."""
    try:
        return ZoneInfo("Europe/Athens")
    except (ZoneInfoNotFoundError, KeyError, OSError):
        return AthensFallbackTZ()


ATHENS_TZ: tzinfo = get_athens_tz()
