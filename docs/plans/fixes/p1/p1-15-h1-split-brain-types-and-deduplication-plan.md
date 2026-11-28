# Implementation Plan — P1-15 (H-1): Split-Brain Types & Verbatim Duplication Remediation

> **Status:** **COMPLETED** (2026-11-28 — `0 DEDUP-01` findings, `check_architecture.py --strict` passed with `0` violations, `safety_ast_audit.py --strict` passed across `189` files with `0` errors/`0` warnings, `TC-H1-01`–`TC-H1-05` passed)  
> **Reference Review:** [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md#L88-L108) (Section 2.1 — Finding `H-1`)  
> **Baseline Commits:** `1169419` (Phase 3 Architectural Decomposition & CI Gates / `P2-6`), `53fea86` (C4 Architecture Models), and `P2-7` (`.agents/` Governance Sync)  
> **Baseline Audit:** [`refactor_dedup_audit.py`](../../../../.agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py) currently reports **20 `DEDUP-01`** findings (`14` in `railmon/tui/mock_engine.py`, `6` cross-module duplicates / name collisions), plus `2` inline duplications in `railmon/tui/renderer.py` (`PAIR_*` shadows & `ZoneInfo("Europe/Athens")` fallback).  
> **Target State:** **0 `DEDUP-01`** findings, single runtime class identity for `StationNode` and `TrackPolyline`, zero shadowing in `renderer.py`, and full backward compatibility for legacy shims (`tui/mock_engine.py`, `train_tracker.py`, `server/daemon.py`).  
> **Relevant Existing Standards:** [`architecture.md`](../../../../.agents/rules/architecture.md), [`api-stability-and-deprecation.md`](../../../../.agents/rules/api-stability-and-deprecation.md), [`typing-and-static-analysis.md`](../../../../.agents/rules/typing-and-static-analysis.md), [`misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md)

---

## 1. Goal & Architectural Overview

During Phase 3 (`1169419`), GIS primitives, loaders, speed rules, timezone utilities, and timetable formatters were extracted into Layer 2 ([`railmon/domain/`](../../../../railmon/domain/__init__.py), [`railmon/topology/`](../../../../railmon/topology/__init__.py), [`railmon/safety/`](../../../../railmon/safety/__init__.py)), but their original definitions remained in Layer 4 ([`railmon/tui/mock_engine.py`](../../../../railmon/tui/mock_engine.py), [`railmon/tui/renderer.py`](../../../../railmon/tui/renderer.py), [`railmon/cli/formatters/tables.py`](../../../../railmon/cli/formatters/tables.py), [`railmon/tui/theme.py`](../../../../railmon/tui/theme.py), [`railmon/tui/app.py`](../../../../railmon/tui/app.py), [`railmon/cli/commands/core.py`](../../../../railmon/cli/commands/core.py)). As a result, two distinct `StationNode` and `TrackPolyline` classes coexist at runtime, causing cross-layer `isinstance()` checks and type identity to diverge silently.

### Target Dependency Flow (Post P1-15 / H-1)

#### A. ASCII Diagram

```text
+------------------------------------------------------------------------------+
|  Layer 4 (Presentation & CLI)                                                |
|                                                                              |
|  railmon/tui/renderer.py  ---+                                               |
|  railmon/tui/app.py       ---+---> imports canonical types/loaders directly  |
|  railmon/tui/mock_engine.py  |     (mock_engine re-exports for legacy shims) |
|  railmon/cli/commands/*.py --+                                               |
|  railmon/cli/formatters/tables.py --> imports from railmon.topology          |
|  railmon/tui/theme.py             --> re-exports get_next_theme from domain  |
+------------------------------------------------------------------------------+
                                     |
                                     v
+------------------------------------------------------------------------------+
|  Layer 2 (Single Source of Truth — Headless Pure Stdlib)                     |
|                                                                              |
|  railmon/topology/geometry.py     : StationNode, TrackPolyline, snapping     |
|  railmon/topology/loader.py       : load_stations, load_tracks (FIXED),      |
|                                     load_infrastructure, resolve_station_*   |
|  railmon/topology/station_names.py: format_timetable_time,                   |
|                                     resolve_timetable_station_name           |
|  railmon/safety/speed.py          : load_speed_limits,                       |
|                                     load_slow_orders (FIXED active filter)   |
|  railmon/domain/enums.py          : get_next_theme (FIXED TypeError check)   |
|  railmon/domain/timezone.py       : ATHENS_TZ, get_athens_tz                 |
|  railmon/domain/logging.py        : install_signal_handlers,                 |
|                                     is_tty_supported                         |
+------------------------------------------------------------------------------+
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    REN["railmon/tui/renderer.py"]
    APP["railmon/tui/app.py"]
    MOCK["railmon/tui/mock_engine.py (Re-export Compat Layer)"]
    CLI["railmon/cli/commands/ and formatters/tables.py"]
    THEME["railmon/tui/theme.py"]

    GEO["railmon/topology/geometry.py"]
    LOAD["railmon/topology/loader.py"]
    STN["railmon/topology/station_names.py"]
    SPD["railmon/safety/speed.py"]
    DOM["railmon/domain/ (enums, timezone, logging)"]

    REN --> GEO
    REN --> LOAD
    REN --> DOM
    APP --> GEO
    APP --> LOAD
    APP --> DOM
    MOCK -->|"re-exports"| GEO
    MOCK -->|"re-exports"| LOAD
    MOCK -->|"re-exports"| SPD
    CLI --> LOAD
    CLI --> SPD
    CLI --> STN
    CLI --> DOM
    THEME -->|"re-exports"| DOM
```

---

## 2. Critical Pre-Deduplication Parity Fixes (Discovered During Audit)

> [!IMPORTANT]
> Deep inspection of the canonical Layer 2 modules revealed **3 behavioral discrepancies** vs. the Layer 4 duplicates that would cause silent bugs or test failures if duplicates were deleted blindly. **Workstream A must execute first.**

| # | Canonical Module | Bug / Discrepancy Found | Required Fix |
|---|---|---|---|
| **A-1** | [`railmon/topology/loader.py`](../../../../railmon/topology/loader.py#L64-L78) (`load_tracks`) | Reads `data.get("tracks", [])` / `item.get("coordinates", [])` / `item["corridor_id"]`, but [`railmon/topology/data/tracks.json`](../../../../railmon/topology/data/tracks.json#L1-L15) uses `"corridors"` / `"id"` / `"segments": [[[lat, lng], ...]]`. Currently returns `{}` on real data. | Parse `"corridors"` (`id`, `name`, `segments[0]`, `double_track`) as primary schema, retaining `"tracks"`/`"coordinates"`/`"corridor_id"` as fallback for synthetic test fixtures. |
| **A-2** | [`railmon/safety/speed.py`](../../../../railmon/safety/speed.py#L579-L582) (`load_slow_orders`) & [`railmon/safety/__init__.py`](../../../../railmon/safety/__init__.py) | `load_slow_orders()` returns all `orders` without filtering `if t.active`, whereas `mock_engine.py::load_slow_orders()` filters `[t for t in tsrs if t.active]`. Also `load_speed_limits` and `load_slow_orders` are missing from `railmon.safety.__all__`. | Return `[t for t in orders if t.active]` in `load_slow_orders()` and export both `load_speed_limits` and `load_slow_orders` in `railmon/safety/__init__.py`. |
| **A-3** | [`railmon/domain/enums.py`](../../../../railmon/domain/enums.py#L86-L92) (`get_next_theme`) | Returns `ThemeProfile.AZURE` on invalid input instead of raising `TypeError`. [`tests/test_tui_theme.py`](../../../../tests/test_tui_theme.py#L111) (`test_get_next_theme_type_validation`) asserts `TypeError` for non-`ThemeProfile` inputs. | Add `if not isinstance(current, ThemeProfile): raise TypeError(...)` to `railmon/domain/enums.py::get_next_theme()`. |

---

## 3. Proposed Changes by Workstream

### Workstream A — Harden Canonical Layer 2 Implementations
1. **[`railmon/topology/loader.py`](../../../../railmon/topology/loader.py)**
   - Fix `load_tracks()` to parse `"corridors"` (`id`, `name`, `segments[0]`, `double_track`), with fallback to `"tracks"` (`corridor_id`, `name`, `coordinates`, `double_track`) when `"corridors"` is absent.
2. **[`railmon/safety/speed.py`](../../../../railmon/safety/speed.py)** & **[`railmon/safety/__init__.py`](../../../../railmon/safety/__init__.py)**
   - Filter `[t for t in orders if t.active]` in `load_slow_orders()`.
   - Export `load_speed_limits` and `load_slow_orders` in `railmon/safety/__init__.py` (`__all__`).
3. **[`railmon/domain/enums.py`](../../../../railmon/domain/enums.py)**
   - Enforce `isinstance(current, ThemeProfile)` with `TypeError` in `get_next_theme()`.
4. **[`railmon/domain/logging.py`](../../../../railmon/domain/logging.py)** & **[`railmon/domain/__init__.py`](../../../../railmon/domain/__init__.py)**
   - Add canonical headless-safe `is_tty_supported() -> bool` (`bool(hasattr(sys.stdout, "isatty") and sys.stdout.isatty())`) and export it in `railmon/domain/__init__.py`.

---

### Workstream B — Eliminate 14 Duplicate Definitions in `mock_engine.py` & Re-Wire Callers
1. **[`railmon/tui/mock_engine.py`](../../../../railmon/tui/mock_engine.py)**
   - **Delete** the 14 duplicate class/function definitions (`lines 48–487` and `869–955`) plus redundant constants (`EARTH_RADIUS_M`, `DEFAULT_SNAP_THRESHOLD_M`, `DATA_DIR`, `DEFAULT_*_FILE`) and unused stdlib imports (`bisect`, `difflib`, `json`, `math`, `unicodedata`, `Path`).
   - **Import & re-export** all 14 symbols + constants directly from Layer 2 so [`tui/mock_engine.py`](../../../../tui/mock_engine.py) (legacy shim) and existing tests keep working with identical runtime type identity:
     - From [`railmon/topology/geometry.py`](../../../../railmon/topology/geometry.py): `DEFAULT_SNAP_THRESHOLD_M`, `EARTH_RADIUS_M`, `GeoPoint`, `StationNode`, `TrackPolyline`, `build_station_index`, `calculate_bearing`, `haversine_distance`, `normalize_station_key`, `project_point_to_segment`, `snap_to_track_network`
     - From [`railmon/topology/loader.py`](../../../../railmon/topology/loader.py): `DATA_DIR`, `DEFAULT_INFRASTRUCTURE_FILE`, `DEFAULT_SPEED_LIMITS_FILE`, `DEFAULT_STATIONS_FILE`, `DEFAULT_TRACKS_FILE`, `load_infrastructure`, `load_stations`, `load_tracks`, `resolve_station_for_cli`
     - From [`railmon/safety/speed.py`](../../../../railmon/safety/speed.py): `CorridorSpeedRule`, `SlowOrder`, `load_slow_orders`, `load_speed_limits`, `parse_speed_limits_json`
2. **Re-wire Layer 4 callers off `railmon.tui.mock_engine` onto canonical Layer 2:**
   - **[`railmon/tui/renderer.py`](../../../../railmon/tui/renderer.py#L40-L48)**: Move `StationNode`, `TrackPolyline`, `build_station_index`, `calculate_bearing`, `load_infrastructure`, `normalize_station_key`, `snap_to_track_network` to the `from railmon.topology import (...)` block.
   - **[`railmon/tui/app.py`](../../../../railmon/tui/app.py#L50-L58)**: Move `StationNode`, `TrackPolyline`, `load_infrastructure`, `load_stations`, `load_tracks`, `snap_to_track_network` to `from railmon.topology import (...)`, keeping only `generate_mock_train_schedule` from `railmon.tui.mock_engine`.
   - **[`railmon/cli/commands/core.py`](../../../../railmon/cli/commands/core.py#L224)** & **[`railmon/cli/commands/schedules.py`](../../../../railmon/cli/commands/schedules.py#L460)**: Import `load_stations`, `load_tracks` from `railmon.topology` and `load_slow_orders` from `railmon.safety`.

---

### Workstream C — Clean Inline Duplications in `renderer.py` & Cross-Module Duplicates
1. **[`railmon/tui/renderer.py`](../../../../railmon/tui/renderer.py)**
   - **Delete shadowed color constants** at lines `108–124` (`PAIR_DEFAULT = 1` .. `PAIR_CONNECTED = 16`), relying strictly on the canonical imports from `railmon.tui.theme` (lines `63–82`).
   - **Delete `_resolve_renderer_athens_tz()`** (lines `947–955`) and import `ATHENS_TZ as _ATHENS_TZ` from [`railmon/domain/timezone.py`](../../../../railmon/domain/timezone.py) (which also upgrades the fallback from fixed UTC+2 to full EU EET/EEST DST via `AthensFallbackTZ`).
   - Remove now-unused imports (`timedelta`, `tzinfo`, `ZoneInfo`, `ZoneInfoNotFoundError`).
2. **[`railmon/cli/formatters/tables.py`](../../../../railmon/cli/formatters/tables.py)**
   - Delete duplicate `format_timetable_time` (`lines 36–83`) and shadowed `resolve_timetable_station_name` (`lines 86–156`).
   - Import both from [`railmon/topology/station_names.py`](../../../../railmon/topology/station_names.py) (re-exported via [`railmon/cli/formatters/__init__.py`](../../../../railmon/cli/formatters/__init__.py)).
   - Remove unused imports (`timedelta`, `zoneinfo`, `unicodedata`, `ATHENS_TZ`, `_GREEK_TO_LATIN_MAP`, `_STATION_INDEX_CACHE`, `_get_station_index` if unused elsewhere in `tables.py`).
3. **[`railmon/tui/theme.py`](../../../../railmon/tui/theme.py)**
   - Delete duplicate `get_next_theme` (`lines 327–332`) and import `get_next_theme` directly from `railmon.domain.enums` (replacing `get_next_theme as _domain_get_next_theme` on line `55`).
4. **[`railmon/tui/app.py`](../../../../railmon/tui/app.py)** & **[`railmon/cli/commands/core.py`](../../../../railmon/cli/commands/core.py)**
   - Delete both duplicate `is_tty_supported()` definitions (`app.py:1913`, `core.py:27`) and import `is_tty_supported` from `railmon.domain` (preserving `train_tracker.is_tty_supported` patching in [`tests/test_cli_export.py`](../../../../tests/test_cli_export.py#L95)).

---

### Workstream D — Resolve Two Semantic Name Collisions (`DEDUP-01`)

> [!WARNING]
> Unlike the verbatim copies above, `sanitize_train_identifier` and `install_signal_handlers` are **distinct functions with incompatible contracts** that happened to share a name. They must be disambiguated rather than merged.

1. **`sanitize_train_identifier` (`exporters.py` vs. `cab_launcher.py`)**
   - [`railmon/storage/exporters.py`](../../../../railmon/storage/exporters.py#L134) is a non-raising filesystem slugifier (`Optional[str] -> str`, returns `"unknown"` on empty). Keep canonical name `sanitize_train_identifier`.
   - [`railmon/ingestion/cab_launcher.py`](../../../../railmon/ingestion/cab_launcher.py#L42) is a strict command-injection validator (`str -> str`, raises `ValueError`). Rename to `validate_cab_train_identifier`, update internal call at line `212`, export `validate_cab_train_identifier` in [`railmon/ingestion/__init__.py`](../../../../railmon/ingestion/__init__.py), and retain module-level backward-compat alias `sanitize_train_identifier = validate_cab_train_identifier` (assignment aliases do not trigger `DEDUP-01` and preserve [`tests/test_cab_stream.py`](../../../../tests/test_cab_stream.py) & [`train_tracker.py`](../../../../train_tracker.py)).
2. **`install_signal_handlers` (`domain/logging.py` vs. `http/web/daemon.py`)**
   - [`railmon/domain/logging.py`](../../../../railmon/domain/logging.py#L111) is the canonical `stop_event` context manager. Keep canonical name `install_signal_handlers`.
   - [`railmon/http/web/daemon.py`](../../../../railmon/http/web/daemon.py#L194) is a web-server shutdown helper `(server, on_exit_callback) -> None`. Rename to `install_web_signal_handlers`, export in [`railmon/http/web/__init__.py`](../../../../railmon/http/web/__init__.py), and keep compat alias `install_signal_handlers = install_web_signal_handlers` in `railmon/http/web/daemon.py` and [`server/daemon.py`](../../../../server/daemon.py).

---

## 4. Verification Matrix & Acceptance Criteria

| Check ID | Command / Test | Pass Criteria |
|---|---|---|
| `TC-H1-01` | `python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py` | **0 `DEDUP-01`** findings (only `DEDUP-02` `TUIViewState` for `H-2` and `DEDUP-03` `tui/data/*.json` for `H-3` remain). |
| `TC-H1-02` | New unit test verifying runtime type identity (`tests/test_dedup_type_identity.py`) | `railmon.tui.mock_engine.StationNode is railmon.topology.StationNode`, `railmon.tui.mock_engine.TrackPolyline is railmon.topology.TrackPolyline`, `railmon.tui.renderer.StationNode is railmon.topology.StationNode`, `load_tracks()` returns non-empty corridors (`pathe-mainline`, etc.), `load_slow_orders()` filters `active=True`, and `get_next_theme("invalid")` raises `TypeError`. |
| `TC-H1-03` | `python scripts/check_architecture.py --strict` | **0 violations** (strict 4-layer acyclic hierarchy preserved). |
| `TC-H1-04` | `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict` | **0 errors, 0 warnings**. |
| `TC-H1-05` | `pytest tests/test_tui_theme.py tests/test_tui_timetable.py tests/test_cli_schedule.py tests/test_cab_stream.py tests/test_cli_export.py` followed by full `pytest` suite | **100% pass**, 0 regressions. |
| `TC-H1-06` | `mypy --strict railmon/domain scripts/check_architecture.py` and `ruff check --select F401,F811,E402 railmon` | **0 errors** on modified modules. |

---

## 5. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `fix(topology,safety,domain): align canonical load_tracks, load_slow_orders, and get_next_theme contracts` | Workstream A (`loader.py`, `speed.py`, `safety/__init__.py`, `enums.py`, `logging.py`, `domain/__init__.py`) |
| 2 | `refactor(tui,cli): deduplicate mock_engine GIS/safety definitions and re-wire callers to Layer 2` | Workstream B (`mock_engine.py`, `renderer.py`, `app.py`, `core.py`, `schedules.py`) |
| 3 | `refactor(tui,cli,http,ingestion): remove remaining duplicate helpers, PAIR_* shadows, and name collisions` | Workstreams C & D (`renderer.py`, `tables.py`, `theme.py`, `app.py`, `core.py`, `cab_launcher.py`, `daemon.py`) + `TC-H1-02` tests |
