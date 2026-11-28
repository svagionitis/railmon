"""railmon - Hellenic Railways (railway.gov.gr) Live Train Tracker & Terminal Map.

Strict 4-layer acyclic package architecture:
  Layer 2: railmon.domain, railmon.topology, railmon.safety (pure headless, zero curses/I/O)
  Layer 3: railmon.storage, railmon.store, railmon.ingestion, railmon.alerts
  Layer 4: railmon.http, railmon.tui, railmon.cli
"""

from railmon.domain._version import __author__, __version__

__all__ = ["__author__", "__version__"]
