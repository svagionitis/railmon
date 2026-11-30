---
trigger: glob
globs: "**/railmon/**/__init__.py, **/train_tracker.py, **/railmon_http.py, **/railmon_watchdog.py"
---

# Public API Surface, `__all__` & Deprecation Policy

This rule governs package export hygiene, internal vs. public boundaries, and the lifecycle of legacy compatibility shims.

## 1. Explicit Public Exports (`__all__`)
- Every package `__init__.py` under `railmon/` must define an explicit `__all__: Tuple[str, ...]` (or `List[str]`) listing its supported public API.
- Symbols prefixed with a single underscore (`_internal_helper`) are private to their defining module and must not be imported across architectural layers.
- Curses-dependent packages (`railmon/tui/__init__.py`) must use PEP 562 module-level `__getattr__` lazy exports so headless daemons can inspect or import non-curses symbols without requiring `_curses`.

## 2. Single Canonical Definition Per Symbol
- Every domain DTO, topology dataclass (`StationNode`, `TrackPolyline`), geometry helper, and safety evaluator must have **exactly one canonical definition** in its owning layer (`railmon/domain/`, `railmon/topology/`, `railmon/safety/`).
- Higher layers (`railmon/tui/`, `railmon/cli/`, `railmon/http/`) must import and re-export canonical symbols rather than copying definitions, preventing runtime `isinstance()` split-brain bugs.

## 3. Legacy Compatibility Shims & Deprecation Schedule
- Top-level legacy shims (`train_tracker.py`, `railmon_http.py`, `railmon_watchdog.py`, `tui/`, `storage/`, `server/`, `exporter/`, `gtfs_rt/`) exist strictly for `v0.x` backwards compatibility:
  - Shims must **only** re-export from canonical `railmon.*` modules — never contain duplicated business logic or duplicate data assets (e.g., duplicate `*.json` datasets).
  - Internal `railmon/` modules must never import from legacy top-level shims (enforced by [`scripts/check_architecture.py`](../../scripts/check_architecture.py)).
  - When deprecating a public symbol or shim prior to `v1.0.0`, emit a `DeprecationWarning` with `stacklevel=2` naming the replacement import path and target removal version.
