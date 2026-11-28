# Implementation Plan — P2-6: Phase 3 — Architectural Decomposition & CI Governance

> **Reference Review:** [`../../../architecture/codebase-architecture-review.md`](../../../architecture/codebase-architecture-review.md#L408-L410) (Phase 3 — Architectural Decomposition & CI Governance; Section 2.1–2.3 Target Acyclic Architecture & Section 7 Verification Gates)  
> **Baseline Commit:** `4b210e9` (`master` — Phase 0, Phase 1 & Phase 2 100% resolved; `1,081` passing tests, `0` AST errors/warnings across `109` Python files)  
> **Target Modules:** [`../../../../train_tracker.py`](../../../../train_tracker.py), [`../../../../tui/geo.py`](../../../../tui/geo.py), [`../../../../tui/state.py`](../../../../tui/state.py), [`../../../../tui/stream_worker.py`](../../../../tui/stream_worker.py), [`../../../../tui/data/`](../../../../tui/data), [`../../../../storage/repository.py`](../../../../storage/repository.py), [`../../../../storage/cli_formatters.py`](../../../../storage/cli_formatters.py), [`../../../../railmon_http.py`](../../../../railmon_http.py), [`../../../../railmon_watchdog.py`](../../../../railmon_watchdog.py), [`../../../../server/`](../../../../server), [`../../../../exporter/`](../../../../exporter), [`../../../../gtfs_rt/`](../../../../gtfs_rt), [`../../../../pyproject.toml`](../../../../pyproject.toml), [`../../../../requirements-dev.txt`](../../../../requirements-dev.txt), `.github/workflows/ci.yml` *(new)*  
> **Relevant Rules & Skills:** [`../../../../.agents/rules/architecture.md`](../../../../.agents/rules/architecture.md), [`../../../../.agents/rules/misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md), [`../../../../.agents/rules/testing.md`](../../../../.agents/rules/testing.md), [`../../../../.agents/skills/ci-quality-gate/SKILL.md`](../../../../.agents/skills/ci-quality-gate/SKILL.md), [`../../../../.agents/skills/package-distribution-validator/SKILL.md`](../../../../.agents/skills/package-distribution-validator/SKILL.md), [`../../../../.agents/skills/static-safety-analyzer/SKILL.md`](../../../../.agents/skills/static-safety-analyzer/SKILL.md)

---

## 1. Executive Summary & Phase 3 Scope Ledger

With **Phase 0** (`a55e602`), **Phase 1** (`0c7ea57`), and **Phase 2** (`4b210e9`) 100% resolved (`0` open P0/P1 findings, `1,081` passing tests, `0` AST errors/warnings across `109` repo Python files), **Phase 3** eliminates the remaining structural debt and establishes permanent automated CI governance without breaking the project's **zero external runtime dependency** guarantee:

| Phase 3 Roadmap Pillar | Empirical Baseline (`HEAD 4b210e9`) | Target State After Phase 3 (`P2-6`) |
|---|---|---|
| **Pillar 1 — Acyclic Layered `railmon/` Package & God-Module Decomposition** | 5 god-modules total **15,607 LOC** (`train_tracker.py` 5,613, `tui/geo.py` 3,662, `storage/repository.py` 2,733, `tui/state.py` 2,194, `storage/cli_formatters.py` 1,405); headless daemons import domain/state/GIS from `tui/`; `storage/cli_formatters.py` lazily cycles into `tui/mock_engine.py`; `train_tracker.py#L4567-L4596` monkey-patches 3 `TrainStateStore` methods at runtime; UI cursor moves share `_version` with telemetry snapshots. | Strict 4-layer acyclic `railmon/` package (`domain`, `topology`, `safety` -> `storage`, `store`, `ingestion`, `alerts` -> `http`, `tui`, `cli`); [`railmon_http.py`](../../../../railmon_http.py) relocated to `railmon/http/base.py`; `TelemetryStore` separated from `TUIViewState`; explicit typed `TelemetryListener` bus replacing all runtime monkey-patching; thin backwards-compatible shims at legacy top-level paths keeping all `1,081+` tests green throughout migration. |
| **Pillar 2 — CI Governance, Layer Enforcement & External Spec Golden Gates** | No `.github/workflows/` CI pipeline; `pyproject.toml` sets global `ignore_missing_imports = true`; `requirements-dev.txt` omits `ruff`, `bandit`, and `flake8-bugbear`; GTFS-RT tests only self-round-trip without `protoc` golden vectors; OpenMetrics validation uses an in-repo validator without `promtool`; `README.md` & `.agents/rules/testing.md` lag behind actual test layout. | Automated GitHub Actions CI (`ci.yml`) on Linux + Windows (Python 3.10–3.12): `unittest`/`pytest` + coverage, `mypy --strict` (no global `ignore_missing_imports`), `ruff`, `black`, `flake8`, `bandit`, full-repo `safety_ast_audit.py --strict`, AST import-layer acyclicity checker (`scripts/check_architecture.py`), isolated `--no-deps` wheel install smoke test, `protoc` golden GTFS-RT fixture validation, `promtool check metrics` OpenMetrics gate, and synced docs/manifests. |

---

## 2. Empirical Structural Baseline & Coupling Inventory

Measured directly on `HEAD 4b210e9` across all `37` production Python files + `1` benchmark script (`36,795` LOC total):

| Current Module | LOC | Responsibilities Concentrated | Concrete Architectural Coupling to Eliminate |
|---|---:|---|---|
| [`train_tracker.py`](../../../../train_tracker.py) | 5,613 | 9 domains: enums, logging/signals, URL/retry utils, 6 domain DTOs, cab launcher, `RailwayGovClient` (684 LOC), `build_parser` (891 LOC + 196 LOC export subparser), 16 CLI command runners, `main()`. | Dual-role root monolith: imported at top-level by all 5 packages while holding 40+ lazy imports to break cycles; monkey-patches `store.update_positions`, `store.ingest_replay_observations`, and `store.replace_replay_state` at [`train_tracker.py#L4567-L4596`](../../../../train_tracker.py#L4567-L4596). |
| [`tui/geo.py`](../../../../tui/geo.py) | 3,662 | 5 unrelated domains: projection/Braille canvas (856 LOC), infrastructure GeoJSON parsing & tunnel detection (434 LOC), speed-limit rules & evaluation (650 LOC), sensor-health watchdog (530 LOC), along-track conflict watchdog (1,150 LOC). | Headless daemons (`server`, `exporter`, `gtfs_rt`, `railmon_watchdog`) import GIS/watchdogs from `tui/geo.py`; `evaluate_train_speed()` embeds curses color-pair integers (`1, 8, 9`). |
| [`storage/repository.py`](../../../../storage/repository.py) | 2,733 | 5 domains: path security (`validate_export_path`), in-memory TUI GeoJSON/CSV exports, core SQLite CRUD & DVR replay, F-9.1/F-9.2 analytics, retention archival (`archive_before`). | 2,136-LOC `HistoricalRepository` god-class mixing OLTP reads, OLAP window SQL, file exports, and chunked archival. |
| [`tui/state.py`](../../../../tui/state.py) | 2,194 | Conflates headless fleet telemetry (`TrainRecord`, `GhostTrainRecord`, watchdogs, 1 Hz tick, CoW snapshots, cumulative counters) with curses UI state (cursor, input mode, sort, layer toggles, modals, theme). | Every headless daemon imports `TrainStateStore` from `tui/state.py`; UI-only cursor/modal state lives in the same 52-field `StateSnapshot` as telemetry. |
| [`storage/cli_formatters.py`](../../../../storage/cli_formatters.py) | 1,405 | Mixes storage CLI tables (`trips`, `history`, `punctuality`, `dwell`, `bottlenecks`, `segments`, `stats`) with non-storage tables (`departures`, `schedule`, `infrastructure`, `speed-limits`, `slow-orders`, `sensor-health`, `conflicts`). | Creates the `storage -> tui` lazy import cycle by importing station loaders from `tui/mock_engine.py`, and duplicates `Europe/Athens` timezone logic. |
| [`railmon_http.py`](../../../../railmon_http.py) | 1,067 | Pure-stdlib acyclic bounded HTTP/1.1 base (`BoundedHTTPServer`, `BoundedHTTPRequestHandler`, Slowloris/Host/CORS/RFC 9110 framing, `safe_shutdown()`). | Already acyclic with zero internal deps; relocate cleanly to `railmon/http/base.py` with a root compatibility shim. |
| [`railmon_watchdog.py`](../../../../railmon_watchdog.py) | 1,164 | Proximity/delay/timeout alert evaluator + safe OS desktop notification, terminal bell, and SSRF-hardened webhook dispatchers. | Top-level standalone module; relocate cleanly to `railmon/alerts/` (`evaluator.py`, `dispatchers.py`). |

---

## 3. Target Architecture: Strict 4-Layer Acyclic `railmon/` Package

### A. Target Acyclic Package Hierarchy (ASCII)

```text
+------------------------------------------------------------------------------+
|               Legacy Compatibility Shims (v0.x Transition Only)              |
|  train_tracker.py  railmon_http.py  railmon_watchdog.py                      |
|  tui/  storage/  server/  exporter/  gtfs_rt/   (re-export railmon.* only)   |
+------------------------------------------------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|                   Layer 4: Presentation & Daemon Adapters                    |
|  railmon/cli/                 railmon/tui/             railmon/http/         |
|  - parser.py                  - app.py                 - base.py (ex-http)   |
|  - main.py                    - renderer.py            - web/ (ex-server)    |
|  - commands/*.py              - theme.py               - metrics/ (ex-exp)   |
|  - formatters/*.py            - view_state.py          - gtfs_rt/            |
|                               - canvas.py (Braille)                          |
|                               - mock_engine.py                               |
+------------------------------------------------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|                 Layer 3: Application Services & Persistence                  |
|  railmon/ingestion/     railmon/store/         railmon/storage/              |
|  - client.py            - telemetry_store.py   - db.py / schema.py           |
|  - workers.py           - listeners.py (Bus)   - models.py / filter.py       |
|  - cab_launcher.py      - snapshot.py          - recorder.py / archiver.py   |
|                                                - repository.py / analytics.py|
|  railmon/alerts/                               - exporters.py                |
|  - evaluator.py / dispatchers.py                                             |
+------------------------------------------------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|         Layer 2: Pure Headless Domain & GIS Engine (Zero curses/I/O)         |
|  railmon/topology/            railmon/safety/          railmon/domain/       |
|  - data/*.json                - speed.py               - _version.py         |
|  - geometry.py                - sensor_health.py       - enums.py            |
|  - loader.py                  - conflicts.py           - models.py           |
|  - infrastructure.py                                   - timezone.py         |
|  - corridors.py                                        - logging.py          |
+------------------------------------------------------------------------------+
```

### B. Target Acyclic Layer Dependency Graph (Mermaid)

```mermaid
flowchart TD
    subgraph SHIM ["Legacy Compatibility Shims (v0.x)"]
        LEG["train_tracker.py / tui/ / storage/ / server/ / exporter/ / gtfs_rt/ / railmon_*.py"]
    end

    subgraph L4 ["Layer 4: Presentation & Daemon Adapters"]
        CLI["railmon/cli/ (parser, commands, formatters, main)"]
        TUI["railmon/tui/ (curses app, renderer, theme, canvas, view_state, mock_engine)"]
        HTTP["railmon/http/ (base, web, metrics, gtfs_rt)"]
    end

    subgraph L3 ["Layer 3: Application Services & Persistence"]
        ING["railmon/ingestion/ (RailwayGovClient, StreamWorker, ReplayWorker, cab_launcher)"]
        STR["railmon/store/ (CoW TelemetryStore, TelemetryListener Bus)"]
        STO["railmon/storage/ (db, schema, recorder, repository, analytics, exporters, archiver)"]
        ALT["railmon/alerts/ (WatchdogEvaluator, Safe Dispatchers)"]
    end

    subgraph L2 ["Layer 2: Pure Headless Domain & GIS Engine (Zero curses, Zero network/DB I/O)"]
        TOP["railmon/topology/ (data/*.json, geometry, loader, infrastructure, corridors)"]
        SAF["railmon/safety/ (speed, sensor_health, conflicts)"]
        DOM["railmon/domain/ (_version, enums, models, timezone, logging)"]
    end

    LEG --> CLI
    LEG --> TUI
    LEG --> HTTP
    LEG --> ING
    LEG --> STR
    LEG --> STO
    LEG --> ALT

    CLI --> ING
    CLI --> STR
    CLI --> STO
    CLI --> ALT
    CLI --> HTTP
    CLI --> TUI
    CLI --> TOP
    CLI --> SAF
    CLI --> DOM

    TUI --> ING
    TUI --> STR
    TUI --> STO
    TUI --> ALT
    TUI --> TOP
    TUI --> SAF
    TUI --> DOM

    HTTP --> STR
    HTTP --> STO
    HTTP --> SAF
    HTTP --> TOP
    HTTP --> DOM

    ING --> STR
    ING --> STO
    ING --> DOM

    STR --> TOP
    STR --> SAF
    STR --> DOM

    STO --> DOM
    ALT --> TOP
    ALT --> DOM
    SAF --> TOP
    SAF --> DOM
    TOP --> DOM
```

### C. Enforced Layer Boundary Matrix (CI-Verified via AST)

| Source Package | Allowed Internal Imports | Explicitly Forbidden Imports |
|---|---|---|
| `railmon.domain` | Stdlib only (`0` internal imports) | `curses`, `_curses`, `sqlite3`, `http.server`, any other `railmon.*` |
| `railmon.topology` | `railmon.domain` | `curses`, `_curses`, `sqlite3`, `urllib`, `http.server`, Layer 3/4 |
| `railmon.safety` | `railmon.domain`, `railmon.topology` | `curses`, `_curses`, `sqlite3`, `urllib`, `http.server`, Layer 3/4 |
| `railmon.storage` | `railmon.domain` | `curses`, `_curses`, `railmon.tui`, `railmon.http`, `railmon.cli`, `railmon.store` |
| `railmon.store` | `railmon.domain`, `railmon.topology`, `railmon.safety` | `curses`, `_curses`, `railmon.tui`, `railmon.http`, `railmon.cli`, `railmon.storage` |
| `railmon.ingestion` | `railmon.domain`, `railmon.store`, `railmon.storage` | `curses`, `_curses`, `railmon.tui`, `railmon.http`, `railmon.cli` |
| `railmon.alerts` | `railmon.domain`, `railmon.topology` | `curses`, `_curses`, `railmon.tui`, `railmon.http`, `railmon.cli`, `railmon.storage` |
| `railmon.http.base` | Stdlib only (`0` internal imports — preserves `TC-PKG-19` leaf purity) | All `railmon.*`, `curses`, `_curses`, `sqlite3` |
| `railmon.http.{web,metrics,gtfs_rt}` | `railmon.http.base`, Layer 2, `railmon.store`, `railmon.storage` | `curses`, `_curses`, `railmon.tui`, `railmon.cli` |
| `railmon.tui` | Layer 2, Layer 3 (`store`, `ingestion`, `storage`, `alerts`) | `railmon.http`, `railmon.cli` |
| `railmon.cli` | Layer 2, Layer 3, `railmon.http`, `railmon.tui` (lazy import for `tui` command only) | None (composition root; must never be imported by Layers 2–3 or `http`/`tui`) |

---

## 4. Detailed Implementation Design

### Workstream A — Layer 2 Pure Headless Domain, Topology & Safety Extraction

#### Targets: `railmon/domain/*`, `railmon/topology/*`, `railmon/safety/*`, [`../../../../tui/geo.py`](../../../../tui/geo.py), [`../../../../tui/data/`](../../../../tui/data), [`../../../../train_tracker.py`](../../../../train_tracker.py)

1. **`railmon/domain/` (Zero-Dependency Leaf Package):**
   - `_version.py`: single source of truth `__version__ = "0.1.0"` referenced by `pyproject.toml` (`version = { attr = "railmon.domain._version.__version__" }`) and re-exported from `railmon/__init__.py` and `train_tracker.py`.
   - `enums.py`: `TelemetrySource`, `RecordingMode`, `DeadbandFilterMode`, `OutputVerbosity`, `GlyphMode`, `SSEEventType`, `ConnectionStatus`.
   - `models.py`: frozen/validated domain DTOs (`TrainPosition`, `CabStreamInfo`, `TrainHistoryPoint`, `GhostTrain`, `DelayUpdate`, `SSEFrame`, `RailwayAPIError`).
   - `timezone.py`: consolidate the zero-dependency EU EET/EEST `_AthensFallbackTZ` + `get_athens_tz()` helper (implemented in `P1-14`) into one shared module used by `railmon.http.gtfs_rt`, `railmon.tui.renderer`, and `railmon.cli.formatters` (eliminating 3 duplicated timezone implementations).
   - `logging.py`: `setup_logging()`, `_ensure_secure_log_path()` (using race-free `os.open(..., 0o600)` instead of process-wide `os.umask()`), and async-signal-safe `install_signal_handlers()`.
2. **`railmon/topology/` (GIS Assets, Geometry & Corridor Resolution):**
   - Relocate [`tui/data/*.json`](../../../../tui/data) (`tracks.json`, `stations.json`, `infrastructure.json`, `speed_limits.json`) to `railmon/topology/data/*.json` and load exclusively via `importlib.resources.files("railmon.topology.data")`.
   - `geometry.py`: `GeoPoint`, `BoundingBox`, `haversine_km`, `project_point_to_segment`, `project_point_to_corridor_chainage`, `compute_closing_velocity_kmh`.
   - `loader.py`: thread-safe cached loaders (`load_tracks_data`, `load_stations_data`, `load_infrastructure_data`, `load_speed_limits_data`) extracted out of `tui/mock_engine.py` — breaking the `storage/cli_formatters.py -> tui/mock_engine.py` cycle permanently.
   - `infrastructure.py`: `InfrastructureType`, `SignalAspect`, `PortalNode`, `InfrastructureFeature`, `parse_infrastructure_geojson`, `detect_train_tunnel`.
   - `corridors.py`: `AMBIGUOUS_CORRIDOR_FAMILIES`, `DEFAULT_DOUBLE_TRACK_CORRIDORS`, `_normalize_corridor_key`, `resolve_train_corridor`, `find_nearest_station_aabb`.
3. **`railmon/safety/` (Pure Headless Watchdogs — Zero Curses Coupling):**
   - `speed.py`: `SpeedLimitZoneType`, `OverspeedSeverity`, `SlowOrder`, `CorridorSegmentLimit`, `CorridorSpeedRule`, `SpeedEnforcementResult`, `parse_speed_limits_json`, `evaluate_train_speed`. Remove hardcoded curses color-pair integers (`1, 8, 9`) from `SpeedEnforcementResult` (map `OverspeedSeverity -> curses color pair` inside `railmon/tui/theme.py` / `renderer.py` instead, keeping a read-only compatibility property on the shim if needed).
   - `sensor_health.py`: `SensorHealthState`, `SensorHealthAssessment`, `compute_tunnel_grace_sec`, `evaluate_sensor_health`.
   - `conflicts.py`: `ConflictSeverity`, `ConflictType`, `ConflictWatchdogConfig`, `ConflictAlert`, `find_station_passing_meet`, `evaluate_train_conflicts`.
4. **Slim `railmon/tui/canvas.py` & `tui/geo.py` Shim:**
   - Keep pure terminal cartography (`Viewport`, `GeoProjector`, `BrailleCanvas`, `ScaleBarSpec`, `is_utf8_supported`) in `railmon/tui/canvas.py`.
   - Convert legacy `tui/geo.py` into a thin re-export facade pointing to `railmon.topology.*`, `railmon.safety.*`, and `railmon.tui.canvas`.

---

### Workstream B — Layer 3 CoW `TelemetryStore`, `TUIViewState` Split & Explicit `TelemetryListener` Bus

#### Targets: `railmon/store/*`, `railmon/tui/view_state.py`, [`../../../../tui/state.py`](../../../../tui/state.py), [`../../../../train_tracker.py#L4567-L4596`](../../../../train_tracker.py#L4567-L4596)

1. **Separate Headless `TelemetryStore` from `TUIViewState`:**
   - `railmon/store/snapshot.py`: immutable `TelemetrySnapshot` (`MappingProxyType` trains, conflicts, sensor health, speed assessments, ghost trains, cumulative counters, `connection_status`, `telemetry_version`).
   - `railmon/store/telemetry_store.py`: `TelemetryStore` owns fleet state, CoW snapshot publication, 1 Hz `run_maintenance_tick()`, `get_connection_status()`, and cumulative watchdog/reconnect counters. Zero UI fields (no cursor, modals, themes, or layer flags), so UI navigation never bumps `telemetry_version` or invalidates GTFS-RT / WebMap `ETag`s.
   - `railmon/tui/view_state.py`: `TUIViewState` owns TUI-only view enums (`InputMode`, `RosterSortMode`, `BreadcrumbMode`, `InspectorMode`, `StationLabelMode`, `TrackColorMode`, `InfrastructureLayerMode`, `GhostVisibilityMode`), cursor selection, corridor filter, timetable modal state, and theme selection.
2. **Explicit `TelemetryListener` Interface (Eliminating Runtime Monkey-Patching):**
   - `railmon/store/listeners.py`:
     ```python
     class TelemetryListener(Protocol):
         def on_positions_updated(
             self,
             positions: Sequence[TrainPosition],
             snapshot: TelemetrySnapshot,
         ) -> None: ...
     ```
   - Add `TelemetryStore.add_listener(listener)` and `TelemetryStore.remove_listener(listener)` backed by a copy-on-write tuple under `self._lock`.
   - Dispatch registered listeners **outside** `self._lock` after `update_positions()`, `ingest_replay_observations()`, and `replace_replay_state()`, wrapping each listener callback in narrowed fault isolation (`(OSError, RuntimeError, ValueError, TypeError)`) with structured logging so a slow or failing SSE broadcaster never stalls ingestion or breaks the store.
   - In `railmon/http/web/` (`WebMapServer` / `serve` command), register a clean `SSEBroadcastListener` via `store.add_listener(...)` and **delete** all 3 runtime monkey-patches in [`train_tracker.py#L4567-L4596`](../../../../train_tracker.py#L4567-L4596).
3. **Backwards-Compatible `tui/state.py` Facade:**
   - `TrainStateStore` composes `TelemetryStore` + `TUIViewState` so all existing TUI and test call sites continue working unchanged during migration.

---

### Workstream C — Layer 3 Storage Decomposition (`railmon/storage/`)

#### Targets: `railmon/storage/*`, [`../../../../storage/repository.py`](../../../../storage/repository.py), [`../../../../storage/cli_formatters.py`](../../../../storage/cli_formatters.py)

1. **Split `storage/repository.py` (2,733 LOC) into 4 Focused Modules (`<= 800 LOC` each):**
   - `railmon/storage/repository.py`: core `HistoricalRepository` OLTP queries (`get_active_trips`, `get_train_history`, `iter_train_history`, `get_replay_frame`, `get_database_stats`, `get_trip_schedules`).
   - `railmon/storage/analytics.py`: `HistoricalAnalytics` (or composed mixin/service) housing F-9.1 (`get_corridor_punctuality`, `get_station_dwell_times`, `get_corridor_bottlenecks`) and F-9.2 (`get_segment_transit_times`, `_extract_segment_transition_samples`, `_compute_percentile`).
   - `railmon/storage/exporters.py`: `validate_export_path()` (hardened with canonicalized return path & Windows reserved device-name rejection), `export_csv()`, `export_trip_geojson()`, `export_in_memory_csv()`, `export_in_memory_geojson()`.
   - `railmon/storage/archiver.py`: `TelemetryArchiver` housing `archive_before()`, `_collect_archive_payload()`, `_write_archive_chunk()`, `_delete_archived_ids()`, and bounded `incremental_vacuum` hygiene.
2. **Move `db.py`, `schema.py`, `models.py`, `filter.py`, `recorder.py` to `railmon/storage/`:**
   - Keep `railmon/storage/__init__.py` exporting all public storage DTOs, including F-9.1 and F-9.2 result models (fixing the P3 export omission).
   - Keep `HistoricalRepository` facade methods delegating to `analytics.py`, `exporters.py`, and `archiver.py` so existing callers remain 100% source-compatible.
3. **Remove `cli_formatters.py` from `storage/`:**
   - Relocate all CLI table renderers to Layer 4 (`railmon/cli/formatters/`), resolving station names via Layer 2 `railmon.topology.loader` instead of `tui.mock_engine` (eliminating the `storage <-> tui` cycle).
   - Keep `storage/cli_formatters.py` as a thin re-export shim for legacy imports.

---

### Workstream D — Layer 3 Ingestion & Alerting (`railmon/ingestion/`, `railmon/alerts/`)

#### Targets: `railmon/ingestion/*`, `railmon/alerts/*`, [`../../../../train_tracker.py`](../../../../train_tracker.py), [`../../../../tui/stream_worker.py`](../../../../tui/stream_worker.py), [`../../../../railmon_watchdog.py`](../../../../railmon_watchdog.py)

1. **`railmon/ingestion/`:**
   - `client.py`: `RailwayGovClient`, `_SameOriginRedirectHandler`, `validate_base_url()`, `parse_retry_after()` (extracted from `train_tracker.py`).
   - `workers.py`: `StreamWorker` and `ReplayWorker` (moved out of `tui/stream_worker.py`; depends only on `railmon.domain`, `railmon.store`, `railmon.storage` — zero `tui/` or `curses` coupling).
   - `cab_launcher.py`: `validate_stream_url()`, `build_player_command()`, `launch_detached_player()`, `launch_cab_stream()`.
2. **`railmon/alerts/`:**
   - `evaluator.py`: `WatchdogConfig`, `WatchdogEvent`, `WatchdogEvaluator`, `matches_train_number()`, `format_watch_ticker()` (from `railmon_watchdog.py`).
   - `dispatchers.py`: `_sanitize_notification_text()`, `dispatch_terminal_bell()`, `dispatch_desktop_notification()`, `_validate_webhook_url()`, `dispatch_webhook()`.
   - Keep root `railmon_watchdog.py` as a thin re-export shim.

---

### Workstream E — Layer 4 HTTP Daemons, TUI & CLI Decomposition (`railmon/http/`, `railmon/tui/`, `railmon/cli/`)

#### Targets: `railmon/http/*`, `railmon/tui/*`, `railmon/cli/*`, [`../../../../railmon_http.py`](../../../../railmon_http.py), [`../../../../train_tracker.py`](../../../../train_tracker.py), [`../../../../pyproject.toml`](../../../../pyproject.toml), [`../../../../railmon`](../../../../railmon)

1. **`railmon/http/`:**
   - `railmon/http/base.py`: relocate [`railmon_http.py`](../../../../railmon_http.py) intact (zero internal imports; leaf purity verified by `TC-PKG-19` & `TC-ARCH-02`).
   - `railmon/http/web/`: relocate `server/` (`assets.py`, `daemon.py`, `handler.py`, `models.py`, `sse.py`).
   - `railmon/http/metrics/`: relocate `exporter/` (`collector.py`, `formatter.py`, `models.py`, `server.py`).
   - `railmon/http/gtfs_rt/`: relocate `gtfs_rt/` (`wire.py`, `models.py`, `mapper.py`, `exporter.py`, `server.py`).
   - Retain thin re-export shims in `railmon_http.py`, `server/`, `exporter/`, and `gtfs_rt/`.
2. **`railmon/tui/`:**
   - Relocate curses-only modules (`app.py`, `renderer.py`, `theme.py`, `canvas.py`, `view_state.py`, `mock_engine.py`), preserving PEP 562 lazy `__init__.py` and guarded `_curses` resolution in `theme.py`.
3. **`railmon/cli/` (Decomposing the 5,613-LOC `train_tracker.py`):**
   - `parser.py`: split the 891-LOC `build_parser()` into clean per-command subparser registration helpers (`_register_tui_parser`, `_register_history_parser`, `_register_serve_parser`, `_register_metrics_parser`, `_register_export_parser`, `_register_watch_parser`, `_register_diagnostics_parser`), fixing subparser flag shadowing via `default=argparse.SUPPRESS` on shared global flags.
   - `commands/`: focused command handlers (`tui_cmd.py`, `stream_cmd.py`, `record_cmd.py`, `history_cmd.py`, `schedule_cmd.py`, `watch_cmd.py`, `serve_cmd.py`, `metrics_cmd.py`, `export_cmd.py`, `diagnostics_cmd.py`).
   - `formatters/`: decomposed from `storage/cli_formatters.py` into `history.py`, `schedules.py`, and `watchdogs.py`, consuming `railmon.domain.timezone` and `railmon.topology.loader`.
   - `main.py`: `_dispatch_subcommand_mode()`, `_dispatch_cli_mode()`, `main()`.
   - Update [`pyproject.toml`](../../../../pyproject.toml) (`[project.scripts] railmon = "railmon.cli.main:main"`, `packages = ["railmon", ...]`, `[tool.setuptools.package-data] "railmon.topology.data" = ["*.json"]`), [`railmon`](../../../../railmon) (`from railmon.cli.main import main`), and keep [`train_tracker.py`](../../../../train_tracker.py) as a thin compatibility shim (`<= 150 LOC`) re-exporting public symbols and `main`.

---

### Workstream F — Automated Architectural Governance & Static Analysis Tightening

#### Targets: `scripts/check_architecture.py` *(new)*, [`../../../../.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py`](../../../../.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py), [`../../../../pyproject.toml`](../../../../pyproject.toml), [`../../../../requirements-dev.txt`](../../../../requirements-dev.txt)

1. **Zero-Dependency AST Architecture & Layer Gate (`scripts/check_architecture.py`):**
   - Parses every `.py` file under `railmon/` via `ast.parse()` (zero external dependencies) and verifies:
     1. **Zero circular imports** (Tarjan/DFS strongly connected component check across all `railmon.*` modules, including lazy imports inside functions).
     2. **Strict layer boundary compliance** against the Section 3.C matrix (e.g., Layer 2/3 and `railmon.http.*` never import `curses`, `_curses`, or `railmon.tui`; `railmon.http.base` has `0` internal imports; `railmon.storage` never imports `railmon.tui`).
     3. **Zero runtime store monkey-patching** (flags any attribute assignment to `store.update_positions`, `store.ingest_replay_observations`, or `store.replace_replay_state`).
     4. **Zero undefined globals** (`symtable` scan across all `railmon/` modules).
     5. **Module size advisory** (reports any `railmon/` module exceeding `1,500 LOC`).
   - Wired directly into `tests/test_architecture_layers.py` (`TC-ARCH-01`–`TC-ARCH-05`) and CI.
2. **Expand `safety_ast_audit.py` Targets:**
   - Add `"railmon"` to `DEFAULT_PRODUCTION_TARGETS` in [`safety_ast_audit.py`](../../../../.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py#L26-L36) so every new module under `railmon/` is automatically audited with `--strict` (`0` errors, `0` warnings).
3. **Tighten `pyproject.toml` & Sync `requirements-dev.txt`:**
   - Remove global `ignore_missing_imports = true` from `[tool.mypy]` in [`pyproject.toml#L100`](../../../../pyproject.toml#L100); add a narrow override only for optional platform modules (`_curses`, `curses`) if required on Windows.
   - Update `[tool.ruff].src` and `[tool.coverage.run].source` to include `railmon`.
   - Sync [`requirements-dev.txt`](../../../../requirements-dev.txt) with `pyproject.toml` `[project.optional-dependencies].dev` (adding `ruff>=0.4.0`, `bandit>=1.7.5`, `flake8-bugbear>=23.7.0`, `build>=1.0.0`, and `gtfs-realtime-bindings>=1.0.0` for CI golden-vector tests only — never in runtime `dependencies`).

---

### Workstream G — Full CI/CD Quality Gate Pipeline & External Spec Golden Gates

#### Targets: `.github/workflows/ci.yml` *(new)*, `tests/fixtures/gtfs_rt/*` *(new)*, `tests/test_ci_golden_specs.py` *(new)*, [`../../../../README.md`](../../../../README.md), [`../../../../.agents/rules/testing.md`](../../../../.agents/rules/testing.md), [`../../../../.agents/rules/architecture.md`](../../../../.agents/rules/architecture.md)

1. **GitHub Actions CI Workflow (`.github/workflows/ci.yml`):**
   - Triggered on `push` (`master`, `main`) and `pull_request` with `concurrency` cancel-in-progress.
   - **Job 1 — `test-matrix`** (`strategy.matrix`: `os: [ubuntu-latest, windows-latest]`, `python-version: ["3.10", "3.11", "3.12"]`):
     - Runs `pytest --cov=railmon --cov-report=term-missing` and `python -m unittest discover -s tests`.
     - Asserts `0` failures, `0` errors, and zero Windows temp-file cleanup leaks.
   - **Job 2 — `static-governance`** (`ubuntu-latest`, Python `3.12`):
     - `ruff check .`
     - `black --check .`
     - `flake8 railmon tests scripts`
     - `mypy --strict railmon`
     - `bandit -r railmon -c pyproject.toml`
     - `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict`
     - `python scripts/check_architecture.py --strict`
   - **Job 3 — `packaging-headless-smoke`** (`ubuntu-latest` + `windows-latest`, Python `3.12`):
     - Builds wheel via `python -m build --wheel`.
     - Installs wheel into a fresh `--no-deps` virtualenv outside the repository working tree.
     - Verifies `railmon --version`, `railmon --help`, all 4 GIS JSON datasets load via `importlib.resources`, all headless packages import with `_curses` blocked, and launcher line endings (`railmon` LF, `railmon.bat` CRLF).
   - **Job 4 — `protocol-golden-gates`** (`ubuntu-latest`, Python `3.12`):
     - **GTFS-RT `protoc` Golden Vector Gate (`TC-CI-01`):** Installs `gtfs-realtime-bindings` (dev/CI only), runs `railmon export --gtfs-rt --demo --out-dir <tmp>`, and decodes all 4 `.pb` feeds (`vehicle_positions.pb`, `trip_updates.pb`, `service_alerts.pb`, `combined.pb`) with official `google.transit.gtfs_realtime_pb2.FeedMessage.FromString()`, asserting field-for-field parity (`gtfs_realtime_version == "2.0"`, entity counts, vehicle coordinates, bearings, stop-time updates, alert headers) plus bidirectional round-trip against checked-in `protoc`-compiled golden fixtures in `tests/fixtures/gtfs_rt/`.
     - **Prometheus `promtool` OpenMetrics Gate (`TC-CI-02`):** Downloads pinned official Prometheus `promtool` binary (SHA-256 verified), launches `railmon metrics --demo --port 0` in background, scrapes both OpenMetrics 1.0.0 (`Accept: application/openmetrics-text; version=1.0.0`) and Prometheus 0.0.4 (`Accept: text/plain; version=0.0.4`), and pipes both payloads into `promtool check metrics`, asserting exit code `0`.
   - **Job 5 — `docs-and-storage-benchmark`** (`ubuntu-latest`, Python `3.12`):
     - Verifies zero absolute paths / `file://` URIs in `docs/**/*.md`, `README.md`, and `.agents/**/*.md`.
     - Runs `python scripts/benchmark_storage.py` verifying write throughput `>= 5,000 rows/sec` and deadband suppression integrity.
2. **Documentation & Rules Synchronization:**
   - [`README.md`](../../../../README.md): document `railmon/` layered package architecture, `server/` Web Map daemon, updated test count (`1,081+`), and CI quality gate commands.
   - [`.agents/rules/testing.md`](../../../../.agents/rules/testing.md): replace obsolete `test_client.py` / `test_stream.py` / `test_models.py` names with the real test suite organization and CI gates.
   - [`.agents/rules/architecture.md`](../../../../.agents/rules/architecture.md): update the layer diagram and invariants to reflect the 4-layer acyclic `railmon/` package hierarchy.

---

## 5. Recommended Execution Sequence & Commit Breakdown

Execute Phase 3 via a **strangler-fig migration** in **8 atomic, independently testable commits**. Every commit must pass `python -m unittest discover -s tests` and `safety_ast_audit.py --strict` with zero regressions:

| Step | Commit Scope | Workstream | Primary Files |
|---|---|---|---|
| **1** | `refactor(domain,topology,safety): extract Layer 2 pure headless packages from train_tracker and tui/geo` | **A** | `railmon/domain/*`, `railmon/topology/*`, `railmon/topology/data/*.json`, `railmon/safety/*`, `railmon/tui/canvas.py`, `tui/geo.py` (shim), `train_tracker.py` |
| **2** | `refactor(store): separate CoW TelemetryStore from TUIViewState and add TelemetryListener bus` | **B** | `railmon/store/*`, `railmon/tui/view_state.py`, `tui/state.py` (shim), `train_tracker.py` (remove monkey-patching at L4567–L4596), `tests/test_store_listeners.py` |
| **3** | `refactor(storage): decompose repository.py into repository, analytics, exporters, and archiver` | **C** | `railmon/storage/*`, `storage/*` (shims), `tests/test_storage_*.py` |
| **4** | `refactor(ingestion,alerts): extract RailwayGovClient, StreamWorker, ReplayWorker, and watchdogs` | **D** | `railmon/ingestion/*`, `railmon/alerts/*`, `tui/stream_worker.py` (shim), `railmon_watchdog.py` (shim) |
| **5** | `refactor(http,tui): relocate railmon_http, server, exporter, gtfs_rt, and curses TUI into Layer 4` | **E** | `railmon/http/*`, `railmon/tui/*`, `railmon_http.py` (shim), `server/*`, `exporter/*`, `gtfs_rt/*`, `tui/*` (shims) |
| **6** | `refactor(cli): decompose train_tracker.py into railmon/cli parser, commands, and formatters` | **E** | `railmon/cli/*`, `train_tracker.py` (thin shim), `storage/cli_formatters.py` (shim), `pyproject.toml`, `railmon`, `railmon.bat` |
| **7** | `chore(governance): add AST layer-boundary verifier, tighten mypy/ruff/AST targets, and sync dev deps` | **F** | `scripts/check_architecture.py`, `tests/test_architecture_layers.py`, `.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py`, `pyproject.toml`, `requirements-dev.txt` |
| **8** | `ci(github): add Linux/Windows CI workflow with protoc GTFS-RT, promtool OpenMetrics, and doc sync` | **G** | `.github/workflows/ci.yml`, `tests/fixtures/gtfs_rt/*`, `tests/test_ci_golden_specs.py`, `README.md`, `.agents/rules/testing.md`, `.agents/rules/architecture.md` |

---

## 6. Risks, Invariants & Rollback Controls

1. **Zero Breaking Changes During Transition:** Every legacy import path (`from train_tracker import ...`, `from tui.state import ...`, `from storage.repository import ...`, `import railmon_http`, `import railmon_watchdog`) remains functional via thin re-export shims so all `1,081` existing tests act as a continuous regression net without mass-rewriting test imports in the same commit as code moves.
2. **GIS Data Asset Packaging (`importlib.resources`):** Moving `tui/data/*.json` to `railmon/topology/data/*.json` must be paired in the same commit with `[tool.setuptools.package-data]` updates in `pyproject.toml` and verified immediately by `tests/test_packaging.py` wheel inspection.
3. **Zero Runtime Dependencies Preserved:** `gtfs-realtime-bindings`, `protobuf`, `promtool`, `mypy`, `ruff`, `bandit`, and `pytest` live strictly in CI / `[project.optional-dependencies].dev`; `pyproject.toml` `dependencies` remains strictly empty on Linux/macOS (and `windows-curses` only on `win32`).
4. **Windows `mypy --strict` Compatibility:** `_curses` stubs differ on Windows; isolate any `type: ignore` or per-module mypy override strictly to `railmon.tui.theme` / `curses` rather than re-enabling global `ignore_missing_imports = true`.

---

## 7. Verification & Test Matrix

### A. New Automated Tests & Governance Gates

| Test ID | Target Suite | Verification Scenario |
|---|---|---|
| `TC-ARCH-01` | `tests/test_architecture_layers.py` | Full AST import-graph scan of `railmon/**` confirms **0 circular imports** (including lazy function-scoped imports). |
| `TC-ARCH-02` | `tests/test_architecture_layers.py` | Enforces Section 3.C layer boundary matrix: Layer 2 (`domain`, `topology`, `safety`), Layer 3 (`storage`, `store`, `ingestion`, `alerts`), and `railmon.http.*` have **0** imports of `curses`, `_curses`, or `railmon.tui`; `railmon.http.base` and `railmon.domain` have **0** internal dependencies. |
| `TC-ARCH-03` | `tests/test_architecture_layers.py` | Confirms **0** runtime method monkey-patching assignments on `TelemetryStore` / `TrainStateStore` across the entire repository. |
| `TC-ARCH-04` | `tests/test_architecture_layers.py` | `symtable` undefined-global check passes with **0** undefined globals across every production module in `railmon/` and shims. |
| `TC-ARCH-05` | `tests/test_architecture_layers.py` | Verifies `storage` has **0** imports of `tui` (confirming permanent elimination of the `storage <-> tui` cycle) and `railmon.safety.speed` contains **0** hardcoded curses color-pair integers. |
| `TC-STR-01` | `tests/test_store_listeners.py` | `TelemetryStore.add_listener()` dispatches `on_positions_updated()` on live updates, replay ingestion, and replay state replacement **outside** `self._lock`; failing listeners are isolated without corrupting store state. |
| `TC-STR-02` | `tests/test_store_listeners.py` | Mutating `TUIViewState` (cursor move, sort mode, modal toggle, layer toggle) does **not** increment `TelemetryStore.telemetry_version` and does **not** invalidate GTFS-RT `FeedCache` ETags. |
| `TC-STR-03` | `tests/test_storage_repository.py` | Decomposed `railmon/storage/{repository,analytics,exporters,archiver}.py` preserve exact F-9.1, F-9.2, CSV/GeoJSON export, and `archive_before()` behavior with `validate_export_path()` rejecting Windows reserved device names (`CON`, `NUL`, ADS `:`). |
| `TC-STR-04` | `tests/test_tracker.py` | Global CLI flags (`--demo`, `--db custom.db`) are never shadowed by subparser defaults (`railmon --demo watch IC52` runs demo; `railmon --db custom.db metrics` reads `custom.db`). |
| `TC-PKG-20` | `tests/test_packaging.py` | Built wheel includes all `railmon/**` packages, `railmon/topology/data/*.json`, and `railmon = railmon.cli.main:main` entrypoint; installs cleanly with `--no-deps` outside the repo tree and imports all headless subpackages with `_curses` blocked. |
| `TC-CI-01` | `tests/test_ci_golden_specs.py` | Official `gtfs-realtime-bindings` (`protoc`) decodes `railmon export --gtfs-rt --demo` `.pb` outputs with 100% field parity, and `railmon.http.gtfs_rt.models.FeedMessage.from_proto()` round-trips checked-in `protoc` golden fixtures (skipped locally if optional `gtfs-realtime-bindings` is not installed; mandatory in CI `protocol-golden-gates`). |
| `TC-CI-02` | `.github/workflows/ci.yml` | Official Prometheus `promtool check metrics` validates live `railmon metrics --demo` OpenMetrics 1.0.0 and Prometheus 0.0.4 scrapes with exit code `0`. |

### B. Full Local & CI Quality Gate Commands

```powershell
# 1. Full unit & integration test suite (must pass with 0 failures / 0 errors)
python -m unittest discover -s tests

# 2. Full-repo strict static safety AST gate (must pass with 0 errors / 0 warnings)
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict

# 3. Architectural layer & acyclicity gate (must pass with 0 violations)
python scripts/check_architecture.py --strict

# 4. Strict static typing, linting & security scan
mypy --strict railmon
ruff check .
bandit -r railmon -c pyproject.toml

# 5. Packaging & headless portability gate
python -m unittest tests/test_packaging.py tests/test_architecture_layers.py

# 6. Documentation relative-path check (must return 0 matches)
Select-String -Path docs\architecture\codebase-architecture-review.md, docs\plans\fixes\p2\p2-6-phase-3-architectural-decomposition-and-ci-governance-plan.md, docs\README.md, README.md -Pattern "file://|/home/|/Users/|[A-Za-z]:\\\\"
```
