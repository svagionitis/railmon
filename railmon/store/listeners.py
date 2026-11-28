"""Explicit TelemetryListener protocol and fault-isolated event bus (Layer 3).

Replaces runtime method monkey-patching on TrainStateStore / TelemetryStore.
Listeners are stored as a copy-on-write tuple under a lock and dispatched
outside the store lock with narrowed exception isolation.
"""

import logging
import threading
from typing import Callable, Protocol, Sequence, Tuple, runtime_checkable

from railmon.domain.models import TrainPosition

logger = logging.getLogger("railmon.store.listeners")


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
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:
                logger.warning("TelemetryListener %r raised %s: %s", listener, type(exc).__name__, exc)
