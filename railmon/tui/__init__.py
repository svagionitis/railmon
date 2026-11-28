"""Layer 4 curses TUI package (PEP 562 lazy exports for headless safety)."""

from typing import Any, List

__all__: List[str] = [
    "BrailleCanvas",
    "GeoProjector",
    "MockTelemetryEngine",
    "TUIApp",
    "TUIRenderer",
    "TUIViewState",
    "Viewport",
]


def __getattr__(name: str) -> Any:
    if name in ("BrailleCanvas", "GeoProjector", "Viewport"):
        from railmon.tui import canvas
        return getattr(canvas, name)
    if name == "TUIViewState":
        from railmon.tui.view_state import TUIViewState
        return TUIViewState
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
