"""Explicit TelemetryListener protocol and fault-isolated event bus (Layer 3).

Replaces runtime method monkey-patching on TrainStateStore / TelemetryStore.
Listeners are stored as a copy-on-write tuple under a lock and dispatched
outside the store lock with narrowed exception isolation.
"""

import logging
import queue
import sqlite3
import threading
from typing import Callable, Final, Protocol, Sequence, Tuple, Type, runtime_checkable

from railmon.domain.models import TrainPosition

logger = logging.getLogger("railmon.store.listeners")

# Explicit fault-isolation boundary for observer fan-out.
# Covers stdlib non-OSError subscriber failures (notably sqlite3.Error and queue.Full)
# while allowing fatal BaseException shutdown signals (KeyboardInterrupt, SystemExit)
# to propagate cleanly.
ISOLATED_LISTENER_EXCEPTIONS: Final[Tuple[Type[Exception], ...]] = (
    OSError,
    sqlite3.Error,
    queue.Full,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
    ArithmeticError,
)

__all__ = [
    "ISOLATED_LISTENER_EXCEPTIONS",
    "TelemetryListener",
    "CallableTelemetryListener",
    "ListenerRegistry",
]


@runtime_checkable
class TelemetryListener(Protocol):
    """Observer interface notified when telemetry positions are ingested."""

    def on_positions_updated(self, positions: Sequence[TrainPosition]) -> None:
        """Handle a newly ingested batch of train positions."""
        ...


class CallableTelemetryListener:
    """Adapter wrapping a plain callback function as a TelemetryListener."""

    def __init__(self, callback: Callable[[Sequence[TrainPosition]], None]) -> None:
        self._callback = callback

    def on_positions_updated(self, positions: Sequence[TrainPosition]) -> None:
        """Invoke the wrapped callback with the updated positions."""
        self._callback(positions)


class ListenerRegistry:
    """Thread-safe copy-on-write registry for TelemetryListener subscribers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: Tuple[TelemetryListener, ...] = ()

    def add(self, listener: TelemetryListener) -> None:
        """Register a listener if not already present."""
        with self._lock:
            if listener not in self._listeners:
                self._listeners = self._listeners + (listener,)

    def remove(self, listener: TelemetryListener) -> None:
        """Unregister a previously registered listener (no-op if absent)."""
        with self._lock:
            self._listeners = tuple(item for item in self._listeners if item is not listener)

    def clear(self) -> None:
        """Remove all registered listeners."""
        with self._lock:
            self._listeners = ()

    def count(self) -> int:
        """Return the number of currently registered listeners."""
        with self._lock:
            return len(self._listeners)

    def notify(self, positions: Sequence[TrainPosition]) -> None:
        """Dispatch positions to all listeners outside any store lock with fault isolation."""
        with self._lock:
            snapshot = self._listeners
        if not snapshot:
            return
        for listener in snapshot:
            try:
                listener.on_positions_updated(positions)
            except ISOLATED_LISTENER_EXCEPTIONS as exc:
                logger.warning("TelemetryListener %r raised %s: %s", listener, type(exc).__name__, exc)
