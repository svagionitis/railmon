"""Bounded, thread-safe, deduplicated operational alert history log (Layer 3)."""

from collections import deque
from dataclasses import replace
import math
import threading
import time
from typing import Deque, Dict, List, Optional, Set, Tuple

from railmon.domain.enums import AlertCategory, AlertSeverity, severity_rank
from railmon.domain.models import AlertLogEntry

__all__ = [
    "AlertHistoryLog",
    "DEFAULT_ALERT_HISTORY_MAXLEN",
    "MAX_ALERT_HISTORY_MAXLEN",
    "MIN_ALERT_HISTORY_MAXLEN",
]

DEFAULT_ALERT_HISTORY_MAXLEN: int = 200
MIN_ALERT_HISTORY_MAXLEN: int = 10
MAX_ALERT_HISTORY_MAXLEN: int = 2000


def _clamp_maxlen(maxlen: int) -> int:
    """Validate and clamp ring-buffer capacity to safe bounds."""
    if isinstance(maxlen, bool) or not isinstance(maxlen, int):
        raise TypeError(f"alert_history_maxlen must be int, got {type(maxlen).__name__}")
    return max(MIN_ALERT_HISTORY_MAXLEN, min(MAX_ALERT_HISTORY_MAXLEN, maxlen))


def _coerce_ts(now: Optional[float]) -> float:
    """Return finite epoch timestamp or current wall-clock time."""
    if now is not None and not isinstance(now, bool) and math.isfinite(float(now)):
        return float(now)
    return time.time()


class AlertHistoryLog:
    """Thread-safe bounded ring buffer tracking tiered alert transitions (G5).

    Deduplicates repeated frames by deterministic `source_key`: only state
    transitions (open, escalate, de-escalate, resolve) mutate the ring buffer.
    """

    def __init__(self, maxlen: int = DEFAULT_ALERT_HISTORY_MAXLEN) -> None:
        self._maxlen: int = _clamp_maxlen(maxlen)
        self._lock = threading.RLock()
        self._entries: Deque[AlertLogEntry] = deque(maxlen=self._maxlen)
        self._active: Dict[str, AlertLogEntry] = {}
        self._next_id: int = 1
        self._total_by_severity: Dict[AlertSeverity, int] = {sev: 0 for sev in AlertSeverity}
        self._total_by_sev_cat: Dict[Tuple[AlertSeverity, AlertCategory], int] = {}

    @property
    def maxlen(self) -> int:
        """Configured bounded capacity of the alert ring buffer."""
        return self._maxlen

    def _mark_entry_resolved(self, entry_id: int, resolved_ts: float) -> None:
        """Stamp resolved_at on the matching entry if still present in the ring buffer."""
        for idx in range(len(self._entries) - 1, -1, -1):
            item = self._entries[idx]
            if item.entry_id == entry_id:
                self._entries[idx] = replace(item, resolved_at=resolved_ts)
                break

    def sync_condition(
        self,
        source_key: str,
        severity: AlertSeverity,
        category: AlertCategory,
        headline: str,
        message: str,
        *,
        train_id: Optional[str] = None,
        train_number: Optional[str] = None,
        now: Optional[float] = None,
    ) -> bool:
        """Synchronize a stateful alert condition; returns True only on transition."""
        ts = _coerce_ts(now)
        with self._lock:
            existing = self._active.get(source_key)

            if severity is AlertSeverity.OK:
                if existing is None:
                    return False
                self._active.pop(source_key, None)
                self._mark_entry_resolved(existing.entry_id, ts)
                return True

            if existing is not None and existing.severity is severity:
                return False

            prev_sev: Optional[AlertSeverity] = None
            if existing is not None:
                prev_sev = existing.severity
                self._mark_entry_resolved(existing.entry_id, ts)

            entry = AlertLogEntry(
                entry_id=self._next_id,
                timestamp=ts,
                severity=severity,
                category=category,
                source_key=source_key,
                headline=headline,
                message=message,
                train_id=train_id,
                train_number=train_number,
                previous_severity=prev_sev,
                resolved_at=None,
            )
            self._next_id += 1
            self._entries.append(entry)
            self._active[source_key] = entry
            self._total_by_severity[severity] += 1
            pair_key = (severity, category)
            self._total_by_sev_cat[pair_key] = self._total_by_sev_cat.get(pair_key, 0) + 1
            return True

    def record_event(
        self,
        severity: AlertSeverity,
        category: AlertCategory,
        headline: str,
        message: str,
        *,
        source_key: str = "",
        train_id: Optional[str] = None,
        train_number: Optional[str] = None,
        now: Optional[float] = None,
    ) -> AlertLogEntry:
        """Append a discrete point-in-time alert event (e.g., watchdog trigger)."""
        ts = _coerce_ts(now)
        with self._lock:
            entry = AlertLogEntry(
                entry_id=self._next_id,
                timestamp=ts,
                severity=severity,
                category=category,
                source_key=source_key or f"{category.value}:{self._next_id}",
                headline=headline,
                message=message,
                train_id=train_id,
                train_number=train_number,
                previous_severity=None,
                resolved_at=ts if severity is AlertSeverity.OK else None,
            )
            self._next_id += 1
            self._entries.append(entry)
            self._total_by_severity[severity] += 1
            pair_key = (severity, category)
            self._total_by_sev_cat[pair_key] = self._total_by_sev_cat.get(pair_key, 0) + 1
            return entry

    def resolve_missing_prefix(
        self,
        prefix: str,
        active_keys: Set[str],
        now: Optional[float] = None,
    ) -> int:
        """Resolve all active alerts with `prefix` whose keys are not in `active_keys`."""
        ts = _coerce_ts(now)
        resolved = 0
        with self._lock:
            stale_keys = [
                k for k in self._active if k.startswith(prefix) and k not in active_keys
            ]
            for key in stale_keys:
                entry = self._active.pop(key)
                self._mark_entry_resolved(entry.entry_id, ts)
                resolved += 1
        return resolved

    def resolve_for_train(self, train_id: str, now: Optional[float] = None) -> int:
        """Resolve all active alerts associated with an evicted train_id."""
        ts = _coerce_ts(now)
        resolved = 0
        with self._lock:
            stale_keys = [
                k for k, entry in self._active.items() if entry.train_id == train_id
            ]
            for key in stale_keys:
                entry = self._active.pop(key)
                self._mark_entry_resolved(entry.entry_id, ts)
                resolved += 1
        return resolved

    def snapshot(
        self,
    ) -> Tuple[
        Tuple[AlertLogEntry, ...],
        Dict[str, int],
        Dict[str, int],
        Dict[Tuple[str, str], int],
    ]:
        """Return newest-first entries tuple, active counts, total counts, and sev/cat totals."""
        with self._lock:
            entries = tuple(reversed(self._entries))
            active_counts: Dict[str, int] = {sev.value: 0 for sev in AlertSeverity}
            for entry in self._active.values():
                active_counts[entry.severity.value] += 1
            total_counts: Dict[str, int] = {
                sev.value: self._total_by_severity[sev] for sev in AlertSeverity
            }
            by_sev_cat: Dict[Tuple[str, str], int] = {
                (sev.value, cat.value): count
                for (sev, cat), count in self._total_by_sev_cat.items()
            }
            return entries, active_counts, total_counts, by_sev_cat

    def query(
        self,
        *,
        min_severity: Optional[AlertSeverity] = None,
        category: Optional[AlertCategory] = None,
        active_only: bool = False,
        limit: int = 100,
    ) -> Tuple[AlertLogEntry, ...]:
        """Return newest-first filtered alert entries bounded by `limit`."""
        min_rank = severity_rank(min_severity) if min_severity is not None else 0
        cap = max(1, min(MAX_ALERT_HISTORY_MAXLEN, int(limit)))
        with self._lock:
            results: List[AlertLogEntry] = []
            for entry in reversed(self._entries):
                if active_only and not entry.is_active:
                    continue
                if severity_rank(entry.severity) < min_rank:
                    continue
                if category is not None and entry.category is not category:
                    continue
                results.append(entry)
                if len(results) >= cap:
                    break
            return tuple(results)

    def clear(self) -> None:
        """Clear all alert history entries and active condition tracking."""
        with self._lock:
            self._entries.clear()
            self._active.clear()
