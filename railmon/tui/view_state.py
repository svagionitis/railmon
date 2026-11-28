"""TUI-only interactive view state decoupled from headless telemetry versioning (Layer 4)."""

from dataclasses import dataclass
from typing import Optional

from railmon.domain.enums import ThemeProfile


@dataclass
class TUIViewState:
    """Interactive curses UI view state (cursor, follow mode, filters, modals, theme).

    Kept separate from TelemetryStore.telemetry_version so UI navigation never
    invalidates headless GTFS-RT or WebMap ETags.
    """

    selected_id: Optional[str] = None
    follow_mode: bool = False
    filter_query: str = ""
    corridor_filter: Optional[str] = None
    theme_profile: ThemeProfile = ThemeProfile.AZURE
    selected_station_id: Optional[str] = None
