# Implementation Plan — P1-16 (H-2): `TUIViewState` Extraction & Decoupling from Headless `TelemetryStore`

> **Status:** **PLANNED** (2026-11-28)  
> **Reference Review:** [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md#L111-L117) (Section 2.1 — Finding `H-2`)  
> **Architectural Target:** [`c4-architecture-models.md`](../../../architecture/c4-architecture-models.md#L455-L560) (Section 3.5 & 4.1)  
> **Baseline Commits:** `1169419` (Phase 3 / `P2-6`), `53fea86` (C4 Architecture Models), `8d680ac` (`P2-7` `.agents/` Governance Sync), and `2f5d33a` (`P1-15` / `H-1` Deduplication)  
> **Baseline Audit:** [`refactor_dedup_audit.py`](../../../../.agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py) currently reports **1 `DEDUP-02`** finding (`TUIViewState` in `railmon/tui/view_state.py` has zero non-`__init__` references), while [`railmon/store/telemetry_store.py`](../../../../railmon/store/telemetry_store.py) (`2,235` LOC) still owns all **8 TUI-only view enums**, **14 interactive UI state fields**, and **25 UI-only mutation/filtering methods**.  
> **Target State:** **0 `DEDUP-02`** findings; strictly headless Layer 3 [`railmon/store/telemetry_store.py`](../../../../railmon/store/telemetry_store.py) (`TelemetryStore` + `TelemetrySnapshot`) with zero TUI enums or cursor/filter/theme state; Layer 4 headless-safe [`railmon/tui/view_state.py`](../../../../railmon/tui/view_state.py) owning all 8 TUI enums, `TUIViewState`, `StateSnapshot`, and the thin `TrainStateStore` facade; `TUIApp` wired directly to `TUIViewState`; and 100% backwards compatibility for [`tui/state.py`](../../../../tui/state.py) and all existing tests.  
> **Relevant Existing Standards:** [`architecture.md`](../../../../.agents/rules/architecture.md), [`api-stability-and-deprecation.md`](../../../../.agents/rules/api-stability-and-deprecation.md), [`typing-and-static-analysis.md`](../../../../.agents/rules/typing-and-static-analysis.md), [`misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md)

---

## 1. Goal & Architectural Overview

During Phase 3 (`1169419`), [`railmon/tui/view_state.py`](../../../../railmon/tui/view_state.py) (`22` LOC) was created as a placeholder for interactive curses UI state, and `_telemetry_version` was separated inside `TrainStateStore` to keep GTFS-RT and WebMap ETags stable (`TC-STR-02`). However, `TUIViewState` was never wired into `TUIApp` or `TUIRenderer`, and `TelemetryStore` remained a direct alias (`TelemetryStore = TrainStateStore`) inside [`railmon/store/telemetry_store.py`](../../../../railmon/store/telemetry_store.py).

An audit of every consumer across `railmon/` confirms:
- **Headless Layer 3 & Layer 4 HTTP consumers** ([`railmon/http/gtfs_rt/`](../../../../railmon/http/gtfs_rt/server.py), [`railmon/http/metrics/collector.py`](../../../../railmon/http/metrics/collector.py), [`railmon/http/web/handler.py`](../../../../railmon/http/web/handler.py), [`railmon/ingestion/workers.py`](../../../../railmon/ingestion/workers.py), [`railmon/cli/commands/daemons.py`](../../../../railmon/cli/commands/daemons.py)) consume **zero** of the 8 TUI enums and **zero** interactive UI view fields.
- **Layer 4 TUI consumers** ([`railmon/tui/app.py`](../../../../railmon/tui/app.py), [`railmon/tui/renderer.py`](../../../../railmon/tui/renderer.py)) and TUI tests are the sole users of the 8 TUI enums and all 25 interactive UI view mutators.
- **Strict Layer Boundary Constraint:** [`scripts/check_architecture.py`](../../../../scripts/check_architecture.py) forbids Layer 3 (`railmon.store`) from importing Layer 4 (`railmon.tui`). Therefore, `railmon/tui/view_state.py` (Layer 4, **zero `curses` imports** so it remains headless-safe) must sit **above** `railmon/store/telemetry_store.py` (Layer 3), composing `TelemetryStore` rather than being imported by it.

### Target Layer Separation (Post P1-16 / H-2)

#### A. ASCII Diagram

```text
+------------------------------------------------------------------------------+
|  Layer 4 (Presentation — railmon/tui/ & railmon/http/)                       |
|                                                                              |
|  railmon/tui/app.py (TUIApp)                                                 |
|    |-- owns/composes self.view_state: TUIViewState                           |
|    |-- reads self.telemetry_store: TelemetryStore                            |
|    |-- builds StateSnapshot = view_state.build_snapshot(telemetry_snap)      |
|                                                                              |
|  railmon/tui/renderer.py (TUIRenderer)                                       |
|    |-- consumes StateSnapshot + 8 TUI enums from railmon.tui.view_state      |
|                                                                              |
|  railmon/tui/view_state.py (HEADLESS-SAFE — zero curses imports)             |
|    |-- 8 TUI enums: InputMode, RosterSortMode, BreadcrumbMode,               |
|    |     InspectorMode, StationLabelMode, TrackColorMode,                    |
|    |     InfrastructureLayerMode, GhostVisibilityMode                        |
|    |-- TUIViewState (RLock, view_version, selection/filter/sort/layer/theme, |
|    |     reconcile_selection(), build_snapshot(TelemetrySnapshot))           |
|    |-- StateSnapshot (frozen UI snapshot = TelemetrySnapshot + view fields)  |
|    |-- TrainStateStore (thin compat facade: TelemetryStore + TUIViewState)   |
|                                                                              |
|  railmon/http/{gtfs_rt,metrics,web}  (Strictly Headless Daemons)             |
|    |-- consume TelemetryStore & TelemetrySnapshot directly (zero TUI state)  |
+------------------------------------------------------------------------------+
                                     |
                                     v
+------------------------------------------------------------------------------+
|  Layer 3 (Headless Application Core — railmon/store/)                        |
|                                                                              |
|  railmon/store/telemetry_store.py                                            |
|    |-- TelemetryStore (RLock, CoW TelemetrySnapshot, telemetry_version)      |
|    |-- TrainRecord, GhostTrainRecord, HistoricalBreadcrumb, Timetable DTOs   |
|    |-- Safety watchdogs (speed, sensor health, conflicts), ghost matching,   |
|    |     stale pruning, 1 Hz maintenance tick, watched_train_ids             |
|    |-- ZERO TUI enums, ZERO cursor/filter/sort/layer/theme state             |
|                                                                              |
|  railmon/store/listeners.py                                                  |
|    |-- TelemetryListener, CallableTelemetryListener, ListenerRegistry        |
+------------------------------------------------------------------------------+
                                     |
                                     v
+------------------------------------------------------------------------------+
|  Legacy Shim (tui/state.py — outside railmon/, zero curses imports)          |
|    |-- Re-exports TelemetryStore, TelemetrySnapshot, records from            |
|    |     railmon.store                                                       |
|    |-- Re-exports TrainStateStore, StateSnapshot, TUIViewState, 8 TUI enums  |
|    |     from railmon.tui.view_state                                         |
+------------------------------------------------------------------------------+
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    APP["railmon/tui/app.py (TUIApp)"]
    REN["railmon/tui/renderer.py (TUIRenderer)"]
    VS["railmon/tui/view_state.py (8 TUI Enums, TUIViewState, StateSnapshot, TrainStateStore facade)"]
    HTTP["railmon/http/{gtfs_rt,metrics,web} (Headless Daemons)"]
    CLI_D["railmon/cli/commands/daemons.py"]
    CLI_C["railmon/cli/commands/core.py"]

    STORE["railmon/store/telemetry_store.py (Headless TelemetryStore + TelemetrySnapshot)"]
    LIST["railmon/store/listeners.py (ListenerRegistry)"]
    SHIM["tui/state.py (Legacy Headless-Safe Shim)"]

    APP -->|"mutates UI state"| VS
    APP -->|"reads telemetry"| STORE
    REN -->|"imports 8 enums & StateSnapshot"| VS
    VS -->|"composes & projects TelemetrySnapshot"| STORE
    HTTP -->|"consumes TelemetrySnapshot"| STORE
    CLI_D -->|"wires headless daemons"| STORE
    CLI_C -->|"wires TUIApp(store, view_state)"| APP
    CLI_C --> STORE
    STORE --> LIST
    SHIM -.->|"re-exports headless"| STORE
    SHIM -.->|"re-exports TUI facade & enums"| VS
```

---

## 2. Critical Behavioral Invariants Discovered During Audit

> [!IMPORTANT]
> Auditing every reference to UI fields inside [`railmon/store/telemetry_store.py`](../../../../railmon/store/telemetry_store.py) (`lines 1–1618`) revealed **4 stateful interactions** between headless telemetry lifecycle events and interactive TUI selection state. These **must be preserved** via deterministic reconciliation in `TUIViewState` so zero F-10.1, P0-9, or F-4.2 regressions occur.

| # | Current Hook in `telemetry_store.py` | Behavior to Preserve | Decoupled Design in `TUIViewState` |
|---|---|---|---|
| **I-1** | `_maybe_promote_selected_ghost` (`L843–L857`) & `update_ghost_trains` (`L939–L971`) | When a user selects a scheduled ghost run (`ghost.id`) and live GPS telemetry arrives for the same train number (superseding the ghost), selection seamlessly promotes to the live `pos.id`. | `TUIViewState` records `_selected_ghost_train_number: Optional[str]` whenever `_selected_id` points to a ghost. Inside `reconcile_selection(telemetry_snap)`, if `_selected_id` disappears from `ghost_trains` and a live train in `telemetry_snap.trains` matches `_selected_ghost_train_number`, `_selected_id` promotes to that live train ID and `_view_version` increments. |
| **I-2** | `prune_stale_trains` (`L1336–L1351`) | When a stale live train or stale ghost is evicted, if it was currently selected, `_selected_id` resets to `None` and `_follow_mode` resets to `False`. | `reconcile_selection(telemetry_snap)` detects that `_selected_id` is absent from both `telemetry_snap.trains` and `telemetry_snap.ghost_trains` (with no live promotion match), resets `_selected_id = None` and `_follow_mode = False`, and increments `_view_version`. |
| **I-3** | `replace_replay_state` (`L1196–L1198`) | When DVR replay scrubs to a new timestamp and the selected train no longer exists in the new frame, selection and follow mode clear. | Handled identically by `reconcile_selection(telemetry_snap)` on the next `build_snapshot()` call (and eagerly in `TrainStateStore.replace_replay_state()`). |
| **I-4** | `clear()` (`L2111–L2127`) | Full store reset clears trains/ghosts/counters **and** resets `selected_id`, `follow_mode`, `inspector_mode = InspectorMode.TRAIN`, `selected_station_id = None`, `station_cycle_anchor_id = None`. | `TelemetryStore.clear()` clears telemetry data and increments `_telemetry_version`; `TrainStateStore.clear()` delegates to `self._telemetry.clear()` + `self.view_state.reset_selection_and_inspector()`. |

---

## 3. Proposed Changes by Workstream

### Workstream A — Build Full Headless-Safe `railmon/tui/view_state.py` (Layer 4)
1. **[`railmon/tui/view_state.py`](../../../../railmon/tui/view_state.py)** (strictly **zero `curses` imports** so headless daemons and tests can import it safely):
   - Move all **8 TUI-only view enums** from `railmon/store/telemetry_store.py` into `railmon/tui/view_state.py`:
     - `InputMode`, `RosterSortMode`, `BreadcrumbMode`, `InspectorMode`, `StationLabelMode`, `TrackColorMode`, `InfrastructureLayerMode`, `GhostVisibilityMode`.
   - Move UI roster filtering and sorting helpers (`_train_matches_corridor`, `_ghost_matches_corridor`, `_natural_sort_key`, `_speed_sort_key`, `_delay_sort_key`, `_ghost_natural_sort_key`, `_ghost_delay_sort_key`, plus corridor keyword constants) into `railmon/tui/view_state.py` (importing `GeoPoint`, `PATHE_PRESET`, `PROASTIAKOS_PRESET`, `NORTHERN_GREECE_PRESET` from `railmon.topology.geometry` and `TrainRecord`, `GhostTrainRecord` from `railmon.store`).
   - Expand **`TUIViewState`** into a thread-safe (`threading.RLock`) interactive view-state controller owning:
     - Fields: `selected_id`, `follow_mode`, `filter_query`, `corridor_filter`, `sort_mode`, `breadcrumb_mode`, `ghost_visibility_mode`, `inspector_mode`, `selected_station_id`, `station_cycle_anchor_id`, `station_label_mode`, `track_color_mode`, `infrastructure_mode`, `theme_profile`, `_selected_ghost_train_number`, `_view_version`.
     - Properties: `view_version -> int` (monotonically incremented on every UI state mutation, completely independent of `TelemetryStore.telemetry_version`).
     - All **25 interactive view mutators**:
       - Selection & follow: `select_next(telemetry_snap)`, `select_prev(telemetry_snap)`, `select_by_id(train_id, telemetry_snap)`, `clear_selection()`, `toggle_follow_mode(telemetry_snap)`, `set_follow_mode(enabled, telemetry_snap)`.
       - Filter & sort: `set_filter_query(query)`, `set_corridor_filter(corridor)`, `set_sort_mode(mode)`, `cycle_sort_mode()`.
       - Map layers & inspector: `set_breadcrumb_mode(mode)`, `cycle_breadcrumb_mode()`, `set_inspector_mode(mode)`, `set_selected_station(station_id)`, `cycle_station_board(station_ids, initial_station_id=None)`, `set_station_label_mode(mode)`, `cycle_station_label_mode()`, `set_track_color_mode(mode)`, `cycle_track_color_mode()`, `set_infrastructure_mode(mode)`, `cycle_infrastructure_mode()`.
       - Theme & ghosts: `set_theme_profile(profile)`, `cycle_theme_profile()`, `set_ghost_visibility_mode(mode, telemetry_snap=None)`, `toggle_ghost_visibility(telemetry_snap=None)`.
       - Lifecycle: `reconcile_selection(telemetry_snap)`, `reset_selection_and_inspector()`.
     - Projection & CoW caching: `build_snapshot(telemetry_snap: TelemetrySnapshot) -> StateSnapshot` with O(1) snapshot cache keyed on `(telemetry_snap.telemetry_version, self._view_version, len(telemetry_snap.trains), len(telemetry_snap.ghost_trains))`.
   - Define frozen **`StateSnapshot`** dataclass in `railmon/tui/view_state.py` preserving every existing field name and default value consumed by `TUIApp`, `TUIRenderer`, and all TUI tests (`version = telemetry_snap.telemetry_version + view_version`, `telemetry_version = telemetry_snap.telemetry_version`).
   - Define thin **`TrainStateStore`** compatibility facade in `railmon/tui/view_state.py`:
     - Composes `self.telemetry_store: TelemetryStore` and `self.view_state: TUIViewState` (accepting optional `telemetry_store` and `view_state` for dependency injection, or creating defaults with identical `__init__` signature: `stale_timeout_sec`, `max_trail_len`, `initial_theme`, `ghost_stale_timeout_sec`).
     - Forwards all headless telemetry/watchdog/listener methods to `self.telemetry_store` and all interactive view methods to `self.view_state` (passing `self.telemetry_store.get_snapshot()` where roster context is needed).
     - Exposes `get_snapshot(now=None) -> StateSnapshot` via `self.view_state.build_snapshot(self.telemetry_store.get_snapshot(now=now))`.
2. **[`railmon/tui/__init__.py`](../../../../railmon/tui/__init__.py)**:
   - Lazily export `TUIViewState`, `StateSnapshot`, `TrainStateStore`, and the 8 TUI enums alongside existing PEP 562 lazy exports (keeping `curses`-free symbols headless-safe).

---

### Workstream B — Strip All TUI State & Enums from Layer 3 `railmon/store/`
1. **[`railmon/store/telemetry_store.py`](../../../../railmon/store/telemetry_store.py)**:
   - **Delete** all 8 TUI enum definitions (`L61–L120`).
   - **Delete** corridor-filter & roster-sort helpers (`L350–L515`) moved to `railmon/tui/view_state.py`.
   - **Rename/slim `StateSnapshot` -> `TelemetrySnapshot`** containing strictly headless telemetry fields (`trains`, `ghost_trains`, `connection_status`, `status_message`, `total_messages_received`, `last_stream_update`, `version`, `telemetry_version`, `is_recording`, `recording_db`, `is_replay`, `replay_db`, `replay_virtual_time`, `replay_start_time`, `replay_end_time`, `replay_speed`, `watched_train_ids`, `overspeed_count`, `active_tsr_count`, `overspeed_train_ids`, `frozen_count`, `dropped_count`, `stale_count`, `frozen_train_ids`, `dropped_train_ids`, `active_conflicts`, `critical_conflict_count`, `warning_conflict_count`, `advisory_conflict_count`, `duplicate_train_numbers`, `ghost_count`, `history_hydrated_trains`, `delay_updates_applied`, `stream_event_counts`).
     - Keep `version == telemetry_version` on `TelemetrySnapshot` so headless consumers reading `snap.version` (e.g. `gtfs_rt/mapper.py` & `gtfs_rt/server.py`) continue working seamlessly with zero ETag drift.
   - **Refactor `TrainStateStore` -> `TelemetryStore`** as the canonical Layer 3 headless class:
     - Remove `initial_theme` parameter? Retain `initial_theme: Optional[Any] = None` as an ignored/deprecated no-op ONLY if external callers pass it — audit confirms only `TUIApp`/`core.py`/`test_tui_theme.py` pass `initial_theme`, all of which use `TrainStateStore` or `TUIViewState`, so `TelemetryStore.__init__` stays cleanly headless (`stale_timeout_sec`, `max_trail_len`, `ghost_stale_timeout_sec`).
     - Remove all 14 UI state attributes (`L635–L649`), all 4 inline selection hooks (`_maybe_promote_selected_ghost`, `update_ghost_trains` selection block, `replace_replay_state` selection block, `prune_stale_trains` selection block), and all 25 UI mutation/filtering methods (`L1751–L2206`).
     - Retain `get_train(train_id)`, `toggle_watch_train()`, `is_train_watched()`, `get_watched_train_ids()`, `clear()`, `add_listener()`, `remove_listener()`, `telemetry_version`, `run_maintenance_tick()`, `get_snapshot(now=None) -> TelemetrySnapshot`, and all ingestion/watchdog/replay/recording methods.
     - Remove unused imports (`ThemeProfile`, `get_next_theme`, `PATHE_PRESET`, `PROASTIAKOS_PRESET`, `NORTHERN_GREECE_PRESET`, `Enum`, `auto`).
2. **[`railmon/store/__init__.py`](../../../../railmon/store/__init__.py)**:
   - Export strictly headless Layer 3 symbols: `TelemetryStore`, `TelemetrySnapshot`, `TrainRecord`, `GhostTrainRecord`, `HistoricalBreadcrumb`, `TimetableStopDTO`, `TrainTimetableDTO`, `ConnectionStatus`, `ListenerRegistry`, `TelemetryListener`, `CallableTelemetryListener`, and store constants.
   - Remove all 8 TUI enums, `ThemeProfile`, `get_next_theme`, and UI-coupled `TrainStateStore`/`StateSnapshot` from `railmon/store/__init__.py` (preventing any future Layer 3 -> TUI drift).

---

### Workstream C — Wire `TUIViewState` into `TUIApp`, `TUIRenderer` & `railmon/cli/`
1. **[`railmon/tui/app.py`](../../../../railmon/tui/app.py)**:
   - Import the 8 TUI enums, `StateSnapshot`, `TUIViewState`, and `TrainStateStore` from `railmon.tui.view_state` (and `ConnectionStatus`, `TelemetryStore` from `railmon.store`).
   - Update `TUIApp.__init__` to accept:
     - `store: Union[TelemetryStore, TrainStateStore]`
     - `view_state: Optional[TUIViewState] = None`
   - Normalize cleanly in `__init__`:
     - If `isinstance(store, TrainStateStore)`: bind `self.telemetry_store = store.telemetry_store`, `self.view_state = view_state or store.view_state`, and `self.store = store`.
     - Else (`TelemetryStore`): bind `self.telemetry_store = store`, `self.view_state = view_state or TUIViewState(initial_theme=initial_theme)`, and `self.store = TrainStateStore(telemetry_store=self.telemetry_store, view_state=self.view_state)` (or call `self.view_state` directly for all UI mutations and `self.view_state.build_snapshot(self.telemetry_store.get_snapshot())` in the render loop).
   - Route all interactive UI commands in `TUIApp` (`select_next`, `select_prev`, `select_by_id`, `clear_selection`, `toggle_follow_mode`, `set_follow_mode`, `set_filter_query`, `set_corridor_filter`, `cycle_sort_mode`, `cycle_breadcrumb_mode`, `set_inspector_mode`, `set_selected_station`, `cycle_station_board`, `cycle_station_label_mode`, `cycle_track_color_mode`, `cycle_infrastructure_mode`, `set_theme_profile`, `cycle_theme_profile`, `toggle_ghost_visibility`) directly through `self.view_state`, and all telemetry operations (`set_connection_status`, `set_stations`, `prune_stale_trains`, `consume_conflict_bell`, `toggle_watch_train`) through `self.telemetry_store`.
2. **[`railmon/tui/renderer.py`](../../../../railmon/tui/renderer.py)**:
   - Move the 8 TUI enums + `StateSnapshot` imports from `railmon.store` to `railmon.tui.view_state`, keeping only `ConnectionStatus`, `GhostTrainRecord`, and `TrainRecord` from `railmon.store`.
3. **[`railmon/cli/commands/core.py`](../../../../railmon/cli/commands/core.py)**:
   - Instantiate headless `TelemetryStore` + Layer 4 `TUIViewState(initial_theme=...)` when launching `TUIApp`, demonstrating true end-to-end separation at the composition root.

---

### Workstream D — Migrate Headless Layer 3/4 Callers & Update Legacy Shims
1. **Migrate headless `railmon/` modules from `TrainStateStore`/`StateSnapshot` to `TelemetryStore`/`TelemetrySnapshot`:**
   - [`railmon/http/gtfs_rt/exporter.py`](../../../../railmon/http/gtfs_rt/exporter.py): `TelemetrySnapshot`
   - [`railmon/http/gtfs_rt/mapper.py`](../../../../railmon/http/gtfs_rt/mapper.py): `TelemetryStore`, `TelemetrySnapshot`
   - [`railmon/http/gtfs_rt/server.py`](../../../../railmon/http/gtfs_rt/server.py): `TelemetryStore`
   - [`railmon/http/metrics/collector.py`](../../../../railmon/http/metrics/collector.py): `TelemetryStore`
   - [`railmon/http/web/daemon.py`](../../../../railmon/http/web/daemon.py): `TelemetryStore`
   - [`railmon/ingestion/workers.py`](../../../../railmon/ingestion/workers.py): `TelemetryStore` (also accept `Union[TelemetryStore, Any]` / protocol or `TrainStateStore` via `.telemetry_store` duck-typing so legacy tests passing `tui.state.TrainStateStore` to `StreamWorker`/`ReplayWorker` work with zero friction!)
   - [`railmon/cli/commands/daemons.py`](../../../../railmon/cli/commands/daemons.py): `TelemetryStore`
   - [`railmon/safety/sensor_health.py`](../../../../railmon/safety/sensor_health.py): update docstring/type-check reference to `TelemetryStore`.
2. **Update legacy top-level shims for 100% backwards compatibility (zero `curses` imports):**
   - [`tui/state.py`](../../../../tui/state.py): Re-export headless symbols from `railmon.store` (`TelemetryStore`, `TelemetrySnapshot`, `TrainRecord`, `GhostTrainRecord`, `HistoricalBreadcrumb`, `TimetableStopDTO`, `TrainTimetableDTO`, `ConnectionStatus`, `ListenerRegistry`, `TelemetryListener`, `CallableTelemetryListener`, constants) AND TUI view-state symbols from `railmon.tui.view_state` (`TUIViewState`, `StateSnapshot`, `TrainStateStore`, all 8 TUI enums, corridor/sort helpers) + `ThemeProfile`/`get_next_theme` from `railmon.domain.enums`.
   - [`tui/__init__.py`](../../../../tui/__init__.py): Add `"TUIViewState": ("tui.state", "TUIViewState")` and `"TelemetrySnapshot": ("tui.state", "TelemetrySnapshot")` to `_LAZY_EXPORTS`.
   - [`tests/test_ci_golden_specs.py`](../../../../tests/test_ci_golden_specs.py): Update `from railmon.store import TrainStateStore` -> `from railmon.store import TelemetryStore`.
   - [`tests/test_store_listeners.py`](../../../../tests/test_store_listeners.py): Update `TC-STR-02` to verify both direct `TelemetryStore` + `TUIViewState` composition and `TrainStateStore` facade keep `telemetry_version` invariant under UI mutations while bumping `view_version` and `StateSnapshot.version`.

---

### Workstream E — Documentation & Architecture Sync
1. Update [`docs/architecture/post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md) to mark `H-2` as **RESOLVED via `P1-16`** upon completion.
2. Update [`docs/architecture/c4-architecture-models.md`](../../../architecture/c4-architecture-models.md) Section 4.1 (`classDiagram`) to distinguish Layer 3 `TelemetrySnapshot` from Layer 4 `StateSnapshot` / `TUIViewState`.
3. Update [`docs/README.md`](../../../README.md) status badge for `P1-16` to `[COMPLETED]` upon completion.

---

## 4. Verification Matrix & Acceptance Criteria

| Check ID | Command / Test | Pass Criteria |
|---|---|---|
| `TC-H2-01` | `python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py` | **0 `DEDUP-01`** and **0 `DEDUP-02`** findings (only the 4 `DEDUP-03` `tui/data/*.json` items for `H-3` remain). |
| `TC-H2-02` | New unit test suite (`tests/test_tui_view_state.py`) | Verifies: (a) `TelemetryStore` has **no** TUI view methods/enums and `railmon.store` exports **0** of the 8 TUI enums; (b) `TUIViewState` is headless-safe (importable without `curses`); (c) `TUIApp` constructed with pure `TelemetryStore` + `TUIViewState` handles navigation, sort, filter, theme, and station board cycling without bumping `TelemetryStore.telemetry_version`; (d) ghost-to-live promotion (`I-1`), stale eviction selection clearance (`I-2`), DVR replay scrub clearance (`I-3`), and `clear()` (`I-4`) all behave identically to pre-refactor. |
| `TC-H2-03` | `python scripts/check_architecture.py --strict` | **0 violations** (confirms Layer 3 `railmon.store` has zero `railmon.tui` imports and zero circular imports). |
| `TC-H2-04` | `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict` | **0 errors, 0 warnings**. |
| `TC-H2-05` | `pytest tests/test_tui_view_state.py tests/test_store_listeners.py tests/test_tui_state.py tests/test_tui_controls.py tests/test_tui_renderer.py tests/test_multiplexed_sse.py tests/test_enums.py tests/test_architecture_layers.py tests/test_ci_golden_specs.py` followed by full `pytest` suite | **100% pass**, 0 regressions. |
| `TC-H2-06` | `mypy --strict railmon/domain railmon/tui/view_state.py scripts/check_architecture.py` and `ruff check --select F401,F811,E402 railmon` | **0 errors** on modified modules. |

---

## 5. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `refactor(tui): implement full TUIViewState, 8 TUI enums, StateSnapshot, and TrainStateStore facade in railmon/tui/view_state.py` | Workstream A (`railmon/tui/view_state.py`, `railmon/tui/__init__.py`) |
| 2 | `refactor(store,http,ingestion,cli): strip TUI enums and view state from headless TelemetryStore and migrate Layer 3/HTTP callers` | Workstreams B & D (`railmon/store/*`, `railmon/http/*`, `railmon/ingestion/workers.py`, `railmon/cli/commands/daemons.py`, `railmon/safety/sensor_health.py`, `tui/state.py`, `tui/__init__.py`) |
| 3 | `refactor(tui,cli): wire TUIViewState into TUIApp, TUIRenderer, and CLI composition root with TC-H2 verification tests` | Workstreams C & E (`railmon/tui/app.py`, `railmon/tui/renderer.py`, `railmon/cli/commands/core.py`, `tests/test_tui_view_state.py`, `tests/test_store_listeners.py`, `tests/test_ci_golden_specs.py`, `docs/`) |
