"""Layer 4 curses TUI package (PEP 562 lazy exports for headless safety)."""

from typing import Any, List

_VIEW_STATE_EXPORTS = frozenset(
    {
        "BreadcrumbMode",
        "GhostVisibilityMode",
        "InfrastructureLayerMode",
        "InputMode",
        "InspectorMode",
        "RosterSortMode",
        "StateSnapshot",
        "StationLabelMode",
        "TUIViewState",
        "TrackColorMode",
        "TrainStateStore",
    }
)

__all__: List[str] = [
    "BrailleCanvas",
    "BreadcrumbMode",
    "GeoProjector",
    "GhostVisibilityMode",
    "InfrastructureLayerMode",
    "InputMode",
    "InspectorMode",
    "MockTelemetryEngine",
    "RosterSortMode",
    "StateSnapshot",
    "StationLabelMode",
    "TUIApp",
    "TUIRenderer",
    "TUIViewState",
    "TrackColorMode",
    "TrainStateStore",
    "Viewport",
]


def __getattr__(name: str) -> Any:
    if name in ("BrailleCanvas", "GeoProjector", "Viewport"):
        from railmon.tui import canvas
        return getattr(canvas, name)
    if name in _VIEW_STATE_EXPORTS:
        from railmon.tui import view_state
        return getattr(view_state, name)
    if name == "MockTelemetryEngine":
        from railmon.tui.mock_engine import MockTelemetryEngine
        return MockTelemetryEngine
    if name == "TUIRenderer":
        from railmon.tui.renderer import TUIRenderer
        return TUIRenderer
    if name == "TUIApp":
        from railmon.tui.app import TUIApp
        return TUIApp
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
