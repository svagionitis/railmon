"""Zero-dependency Europe/Athens (EET/EEST) timezone resolver (Layer 2 pure stdlib)."""

from datetime import datetime, timedelta, tzinfo
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class AthensFallbackTZ(tzinfo):
    """Zero-dependency EU EET (UTC+2) / EEST (UTC+3) tzinfo fallback when tzdata is absent.

    Follows EU Directive 2000/84/EC: DST starts last Sunday of March at 01:00 UTC
    and ends last Sunday of October at 01:00 UTC.
    """

    _ZERO = timedelta(0)
    _HOUR = timedelta(hours=1)
    _STD = timedelta(hours=2)

    @staticmethod
    def _last_sunday(year: int, month: int) -> int:
        """Compute the day-of-month of the last Sunday in a 31-day month."""
        last_day = datetime(year, month, 31)
        return 31 - ((last_day.weekday() + 1) % 7)

    def _is_dst(self, dt: Optional[datetime]) -> bool:
        """Return True if dt falls within EU Summer Time (EEST)."""
        if dt is None:
            return False
        year = dt.year
        dst_start = datetime(year, 3, self._last_sunday(year, 3), 3, 0)
        dst_end = datetime(year, 10, self._last_sunday(year, 10), 4, 0)
        naive = dt.replace(tzinfo=None)
        return dst_start <= naive < dst_end

    def dst(self, dt: Optional[datetime]) -> timedelta:
        """Return DST offset (+1h in EEST, 0 in EET)."""
        return self._HOUR if self._is_dst(dt) else self._ZERO

    def utcoffset(self, dt: Optional[datetime]) -> timedelta:
        """Return total UTC offset (+3h in EEST, +2h in EET)."""
        return self._STD + self.dst(dt)

    def tzname(self, dt: Optional[datetime]) -> str:
        """Return timezone abbreviation ('EEST' or 'EET')."""
        return "EEST" if self._is_dst(dt) else "EET"


def get_athens_tz() -> tzinfo:
    """Resolve Europe/Athens tzinfo with EU EET/EEST DST fallback if tzdata is absent."""
    try:
        return ZoneInfo("Europe/Athens")
    except (ZoneInfoNotFoundError, KeyError, OSError):
        return AthensFallbackTZ()


ATHENS_TZ: tzinfo = get_athens_tz()
