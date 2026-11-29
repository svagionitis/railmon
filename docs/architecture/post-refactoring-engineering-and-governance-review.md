# Post-Refactoring Senior Engineering, Architecture & Governance Review (`railmon`)

> **Date:** 2026-11-28  
> **Baseline Commits Reviewed:** `1169419` (Phase 3 Architectural Decomposition & CI Gates / `P2-6`) and `53fea86` (C4 Architecture Models)  
> **Prior Baseline:** [`codebase-architecture-review.md`](./codebase-architecture-review.md) (pre-Phase 3)  
> **Governance Remediation Status:** **Section 3 (`.agents/` Governance Sync & Expansion) — RESOLVED via [`P2-7`](../plans/fixes/p2/p2-7-agents-governance-sync-and-python-standards-expansion-plan.md)** (`7` rules + `11` skills synced to `railmon/` & `bin/railmon`; `6` new Python rules & `5` new Python skills added; `25` rules / `16` skills active; `refactor_dedup_audit.py` passes `safety_ast_audit.py --strict`). **Finding `H-1` — RESOLVED via [`P1-15`](../plans/fixes/p1/p1-15-h1-split-brain-types-and-deduplication-plan.md)** (`0 DEDUP-01` findings). **Finding `H-2` — RESOLVED via [`P1-16`](../plans/fixes/p1/p1-16-h2-tui-view-state-extraction-and-wiring-plan.md)** (`0 DEDUP-02` findings). **Finding `H-3` — RESOLVED via [`P1-17`](../plans/fixes/p1/p1-17-h3-dual-packaged-gis-json-assets-consolidation-plan.md)** (`0 DEDUP-03` findings; `refactor_dedup_audit.py --strict` passes with `0` total findings). **Finding `M-1` — RESOLVED via [`P2-8`](../plans/fixes/p2/p2-8-m1-telemetry-listener-fault-isolation-plan.md)** (`ISOLATED_LISTENER_EXCEPTIONS` isolates `sqlite3.Error`, `queue.Full`, `LookupError`, `ArithmeticError` while propagating `BaseException`). **Finding `M-2` — RESOLVED via [`P2-9`](../plans/fixes/p2/p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md)** (composed typed delegates `RepositoryAnalytics`/`RepositoryExporters`+`ExportDataSource` `Protocol`/`RepositoryArchiver`, fixed `_safe_finite` `@staticmethod`, zero double docstrings/`E402`/unused imports across all 5 storage modules). **Finding `M-3` — RESOLVED via [`P2-10`](../plans/fixes/p2/p2-10-m3-ci-and-static-governance-blind-spots-plan.md)** (hardened `check_architecture.py` for relative imports/intra-package runtime cycles/exact `ARCH-04` lines, added PEP 561 `railmon/py.typed` & Tier-1 `mypy --strict` ratchet, SHA-pinned CI actions & `promtool` SHA-256 verification, enforced `black --check` & `--cov-fail-under=70`, decomposed all 15 CC > 20 hotspots & ratcheted `max-complexity = 20`, and added `DeprecationWarning` to all 8 legacy shim roots). **Finding `L-1` — RESOLVED via [`P2-11`](../plans/fixes/p2/p2-11-l1-athens-fallback-tz-dst-ambiguity-plan.md)** (PEP 495 `dt.fold` disambiguation across October fall-back & March spring-forward gap + explicit EU Directive 2000/84/EC `fromutc()` override with `TC-L1-01`–`TC-L1-05` `ZoneInfo("Europe/Athens")` parity tests). **Finding `L-2` — RESOLVED via [`P2-12`](../plans/fixes/p2/p2-12-l2-test-suite-runtime-and-stdout-leakage-plan.md)** (fixed stale Phase-3 `@patch()` targets eliminating all 3 `>15s` timeouts & `21 KB+` live mock train table stdout spam in `test_cli.py`/`test_enums.py`/`test_cli_serve.py`, captured stdout banner/bell leaks in `test_static_safety.py`/`test_tui_watch.py`, and optimized `test_architecture_layers.py` & `test_storage_integration.py`). **All post-refactoring review findings (`H-1`–`H-3`, `M-1`–`M-3`, `L-1`–`L-2`, Section 3) are now RESOLVED.**  
> **Scope:** Full refactored `railmon/` 4-layer package hierarchy, legacy compatibility shims, packaging (`pyproject.toml`), CI workflow (`.github/workflows/ci.yml`), AST governance tooling (`scripts/check_architecture.py`, `safety_ast_audit.py`), and `.agents/rules/` + `.agents/skills/` engineering standards.

---

## 1. Executive Summary & Post-Refactoring Assessment

Phase 3 (`1169419`) achieved a major architectural milestone:
- The 5,613-LOC `train_tracker.py` monolith was decomposed into a strict 4-layer acyclic `railmon/` package hierarchy (`126`-LOC compatibility shim at the repo root).
- [`scripts/check_architecture.py`](../../scripts/check_architecture.py) passes `--strict` with **0 violations**.
- [`.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py`](../../.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py) passes `--strict` across **188 files with 0 errors**.
- Runtime monkey-patching of `TrainStateStore` was replaced by an explicit copy-on-write [`TelemetryListener`](../../railmon/store/listeners.py) bus.
- [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) established multi-OS (`ubuntu-latest`, `windows-latest`) test matrices, isolated `--no-deps` headless wheel smoke tests, and external protocol golden gates (`protoc` GTFS-RT & `promtool` OpenMetrics).

However, a deep post-refactoring engineering audit reveals **concrete unfinished extraction seams, split-brain duplicate types, an unwired `TUIViewState` stub, CI/static-gate blind spots, and stale/missing Python engineering rules and skills** that should be resolved in a follow-up cleanup pass.

### Structural Overview of Remaining Refactoring Seams

#### A. ASCII Diagram

```text
+------------------------------------------------------------------------------+
|  Layer 4 (Presentation)                                                      |
|                                                                              |
|  railmon/tui/renderer.py (2,862 LOC)                                         |
|    |-- imports StationNode/TrackPolyline/snapping from mock_engine.py  [DUP] |
|    |-- duplicates ZoneInfo("Europe/Athens") fallback & PAIR_* shadows  [DUP] |
|                                                                              |
|  railmon/tui/mock_engine.py (1,462 LOC)                                      |
|    |-- duplicates 14 topology/safety classes & functions               [DUP] |
|                                                                              |
|  railmon/tui/view_state.py (22 LOC)  <--- UNUSED / UNWIRED STUB       [DEAD] |
+------------------------------------------------------------------------------+
                                     |
                                     v
+------------------------------------------------------------------------------+
|  Layer 3 (Application Services & Persistence)                                |
|                                                                              |
|  railmon/store/telemetry_store.py (1,972 LOC)                                |
|    |-- still owns 8 TUI-only view enums + interactive UI state      [COUPLED]|
|  railmon/store/listeners.py                                                  |
|    |-- fault isolation misses sqlite3.Error                           [BUG]  |
|  railmon/storage/repository.py                                               |
|    |-- untyped mixins, duplicate docstring, unused & E402 imports    [LINT]  |
+------------------------------------------------------------------------------+
                                     |
                                     v
+------------------------------------------------------------------------------+
|  Layer 2 (Pure Headless Domain & GIS Engine)                                 |
|  railmon/topology/data/*.json  <==== DUPLICATED IN ====>  tui/data/*.json    |
+------------------------------------------------------------------------------+
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    REN["railmon/tui/renderer.py (2,862 LOC)"]
    MOCK["railmon/tui/mock_engine.py (1,462 LOC - 14 duplicate defs)"]
    VS["railmon/tui/view_state.py (22 LOC - Unwired Dead Stub)"]
    STORE["railmon/store/telemetry_store.py (1,972 LOC - Still owns 8 TUI enums)"]
    LIST["railmon/store/listeners.py (Misses sqlite3.Error)"]
    REPO["railmon/storage/repository.py (Untyped mixins + unused imports)"]
    TOP["railmon/topology/ (Canonical StationNode, TrackPolyline, loaders)"]
    TOPDATA["railmon/topology/data/*.json"]
    TUIDATA["tui/data/*.json (Duplicate wheel asset)"]

    REN -->|"imports duplicate types"| MOCK
    REN -->|"reads state"| STORE
    VS -.->|"not instantiated anywhere"| STORE
    STORE -->|"notifies"| LIST
    STORE -->|"uses canonical types"| TOP
    TOP --> TOPDATA
    TOPDATA <-.->|"drift risk in wheel"| TUIDATA
```

---

## 2. Senior Python Engineer & Architect Review Findings

### 2.1 High Priority Findings

#### H-1: Split-Brain Types & Verbatim Duplication in `railmon/tui/mock_engine.py` and `railmon/tui/renderer.py`
Although GIS data models, geometry, and loaders were extracted into Layer 2 ([`railmon/topology/geometry.py`](../../railmon/topology/geometry.py), [`railmon/topology/loader.py`](../../railmon/topology/loader.py), [`railmon/safety/speed.py`](../../railmon/safety/speed.py)), [`railmon/tui/mock_engine.py`](../../railmon/tui/mock_engine.py) still defines its own verbatim copies of **14 classes and functions**:
- `StationNode`, `TrackPolyline`
- `haversine_distance`, `calculate_bearing`, `project_point_to_segment`, `snap_to_track_network`
- `normalize_station_key`, `build_station_index`
- `load_stations`, `load_tracks`, `load_infrastructure`, `load_speed_limits`, `load_slow_orders`, `resolve_station_for_cli`

Worse, [`railmon/tui/renderer.py`](../../railmon/tui/renderer.py#L40-L48) imports `StationNode`, `TrackPolyline`, `build_station_index`, `calculate_bearing`, `load_infrastructure`, `normalize_station_key`, and `snap_to_track_network` from `railmon.tui.mock_engine` instead of `railmon.topology`. At runtime, **two distinct `StationNode` and `TrackPolyline` classes coexist**, causing cross-layer `isinstance()` checks and type identity to diverge silently.

**Additional copy-paste duplications across `railmon/`:**
| Duplicated Symbol | Location A | Location B |
|---|---|---|
| `format_timetable_time`, `resolve_timetable_station_name` | [`railmon/topology/station_names.py`](../../railmon/topology/station_names.py#L13-L96) | [`railmon/cli/formatters/tables.py`](../../railmon/cli/formatters/tables.py#L36-L86) |
| `get_next_theme` | [`railmon/domain/enums.py`](../../railmon/domain/enums.py#L86) | [`railmon/tui/theme.py`](../../railmon/tui/theme.py#L327) |
| `sanitize_train_identifier` | [`railmon/storage/exporters.py`](../../railmon/storage/exporters.py#L134) | [`railmon/ingestion/cab_launcher.py`](../../railmon/ingestion/cab_launcher.py#L42) |
| `is_tty_supported` | [`railmon/tui/app.py`](../../railmon/tui/app.py#L1913) | [`railmon/cli/commands/core.py`](../../railmon/cli/commands/core.py#L27) |
| `ZoneInfo("Europe/Athens")` fallback | [`railmon/domain/timezone.py`](../../railmon/domain/timezone.py#L48-L56) | [`railmon/tui/renderer.py`](../../railmon/tui/renderer.py#L950-L951) |
| `PAIR_DEFAULT` .. `PAIR_TRAIN_HALTED` | Imported from `railmon.tui.theme` at [`renderer.py`](../../railmon/tui/renderer.py#L63-L82) | Immediately shadowed at [`renderer.py`](../../railmon/tui/renderer.py#L109-L120) |

**Recommendation:** Delete all duplicated definitions from `mock_engine.py`, `tables.py`, `theme.py`, `cab_launcher.py`, `core.py`, and `renderer.py`; import/re-export strictly from canonical Layer 2 (`railmon.domain`, `railmon.topology`, `railmon.safety`) modules.

---

#### H-2: `TUIViewState` Extraction Is an Unwired Dead Stub — **[RESOLVED in [`P1-16`](../plans/fixes/p1/p1-16-h2-tui-view-state-extraction-and-wiring-plan.md)]**
- [`railmon/tui/view_state.py`](../../railmon/tui/view_state.py) (22 LOC) is exported via [`railmon/tui/__init__.py`](../../railmon/tui/__init__.py) but is **never instantiated or referenced anywhere in `railmon/` or `tests/`** (`1 DEDUP-02` finding).
- Meanwhile, [`railmon/store/telemetry_store.py`](../../railmon/store/telemetry_store.py) (2,235 LOC) still defines all 8 TUI-only view enums (`InputMode`, `RosterSortMode`, `BreadcrumbMode`, `InspectorMode`, `StationLabelMode`, `TrackColorMode`, `InfrastructureLayerMode`, `GhostVisibilityMode`) and still stores interactive TUI view state inside `TrainStateStore`.
- While separating `_telemetry_version` fixed GTFS-RT/WebMap ETag invalidation (`TC-STR-02`), the actual structural decoupling between headless `TelemetryStore` and interactive `TUIViewState` remains incomplete.

**Resolution (`6edebf3` / `P1-16`):** Moved all 8 TUI-only view enums, interactive UI state ownership, `StateSnapshot`, and the thin `TrainStateStore` compatibility facade into headless-safe Layer 4 [`railmon/tui/view_state.py`](../../railmon/tui/view_state.py), wired `TUIViewState` into `TUIApp` and `TUIRenderer`, and slimmed [`railmon/store/telemetry_store.py`](../../railmon/store/telemetry_store.py) to strictly headless `TelemetryStore` + `TelemetrySnapshot` (`0 DEDUP-02`). See [`p1-16-h2-tui-view-state-extraction-and-wiring-plan.md`](../plans/fixes/p1/p1-16-h2-tui-view-state-extraction-and-wiring-plan.md).

---

#### H-3: Dual Packaged GIS JSON Assets (`railmon/topology/data/` and `tui/data/`) — **[RESOLVED in [`P1-17`](../plans/fixes/p1/p1-17-h3-dual-packaged-gis-json-assets-consolidation-plan.md)]**
- [`pyproject.toml`](../../pyproject.toml#L98-L100) previously packaged both `railmon.topology.data/*.json` and `tui.data/*.json` into the distributed wheel (`4 DEDUP-03` findings, `47,511` bytes duplicated).
- Maintaining two physical copies of `stations.json`, `tracks.json`, `infrastructure.json`, and `speed_limits.json` created a silent data-drift hazard whenever track coordinates or speed limits were calibrated.

**Resolution (`P1-17`):** Removed `tui/data/` and `"tui.data"` packaging entries from `pyproject.toml`, unified `GeoAssetCache` in [`railmon/http/web/assets.py`](../../railmon/http/web/assets.py) on canonical `railmon.topology.loader.DATA_DIR` + `importlib.resources.files("railmon.topology.data")`, updated packaging/geometry tests (`TC-PKG-04`, `TC-PKG-06`, `TC-PKG-15b`, `TC-WDG-19`), and promoted `refactor_dedup_audit.py --strict` (`0` findings) to [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml). See [`p1-17-h3-dual-packaged-gis-json-assets-consolidation-plan.md`](../plans/fixes/p1/p1-17-h3-dual-packaged-gis-json-assets-consolidation-plan.md).

---

### 2.2 Medium Priority Findings

#### M-1: `TelemetryListener` Fault Isolation Misses `sqlite3.Error` — **[RESOLVED in [`P2-8`](../plans/fixes/p2/p2-8-m1-telemetry-listener-fault-isolation-plan.md)]**
- [`railmon/store/listeners.py`](../../railmon/store/listeners.py#L99) previously isolated listener exceptions via:
  ```python
  except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:
  ```
- `sqlite3.Error` inherits directly from `Exception` (not `OSError` or `RuntimeError`). A SQLite-backed listener raising `sqlite3.OperationalError` or `sqlite3.DatabaseError` previously bypassed fault isolation, starved subsequent registered listeners, and crashed the ingestion thread.

**Resolution (`P2-8`):** Defined and exported `ISOLATED_LISTENER_EXCEPTIONS` in [`railmon/store/listeners.py`](../../railmon/store/listeners.py#L22-L32) and [`railmon/store/__init__.py`](../../railmon/store/__init__.py) covering `sqlite3.Error`, `queue.Full`, `OSError`, `RuntimeError`, `ValueError`, `TypeError`, `LookupError`, `AttributeError`, and `ArithmeticError`, while allowing `BaseException` (`KeyboardInterrupt`, `SystemExit`) to propagate cleanly; verified with `TC-M1-01`–`TC-M1-03` in [`tests/test_store_listeners.py`](../../tests/test_store_listeners.py). See [`p2-8-m1-telemetry-listener-fault-isolation-plan.md`](../plans/fixes/p2/p2-8-m1-telemetry-listener-fault-isolation-plan.md).

---

#### M-2: `HistoricalRepository` Mixin Decomposition & Residual Lint Debt — **[RESOLVED in [`P2-9`](../plans/fixes/p2/p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md)]**
- [`railmon/storage/repository.py`](../../railmon/storage/repository.py) previously decomposed analytics, exporters, and archival via untyped multiple-inheritance mixins (`RepositoryAnalyticsMixin`, `RepositoryExportersMixin`, `RepositoryArchiverMixin`) accessing `self.db`, `self._segment_stats_cache`, `self._iso_or_str`/`self._iso_or_raw`, and 5 query methods without a `Protocol` contract.
- Planning audit also identified a latent runtime bug in [`railmon/storage/exporters.py`](../../railmon/storage/exporters.py): `_safe_finite` was missing `@staticmethod`, so `self._safe_finite(r.speed)` bound `self` as `val` and returned raw `r.speed` as `default`, bypassing `math.isfinite()` in RFC 7946 GeoJSON exports.
- All 5 split storage modules (`repository.py`, `analytics.py`, `exporters.py`, `archiver.py`, `repository_helpers.py`) previously retained mechanical split artifacts (double module docstrings, `145` unused imports, `6` duplicated constants per file, and `8` mid-file `E402` imports).

**Resolution (`P2-9`):** Replaced multiple-inheritance mixins on `HistoricalRepository` with explicit typed composition (`self.analytics: RepositoryAnalytics`, `self.exporters: RepositoryExporters` via `ExportDataSource(Protocol)`, `self.archiver: RepositoryArchiver`) and thin forwarding methods; fixed `_safe_finite` `@staticmethod`; consolidated single-source `Final` constants and shared helpers into [`railmon/storage/repository_helpers.py`](../../railmon/storage/repository_helpers.py); switched `get_segment_stats_map()` TTL cache to `time.monotonic()`; eliminated all duplicate docstrings, unused imports, and `E402` imports across all 5 modules + [`storage/repository.py`](../../storage/repository.py); and verified with `TC-M2-01`–`TC-M2-04` (`103/103` storage/analytics tests passing, `0` AST/safety/dedup violations). See [`p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md`](../plans/fixes/p2/p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md).

---

#### M-3: CI & Static Governance Blind Spots — **[RESOLVED in [`P2-10`](../plans/fixes/p2/p2-10-m3-ci-and-static-governance-blind-spots-plan.md)]**
1. **Minimal `mypy --strict` coverage in CI:** [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml#L60-L61) only type-checks `railmon/domain` (`850` LOC = `2.2%` of `railmon/`) and `scripts/check_architecture.py`; `railmon/py.typed` (PEP 561) is absent and the other 9 subsystems are not type-checked in CI.
2. **Formatter/Linter parity gap:** `black --check` and `flake8` are listed in [`requirements-dev.txt`](../../requirements-dev.txt) and [`.agents/skills/ci-quality-gate/SKILL.md`](../../.agents/skills/ci-quality-gate/SKILL.md), but are not executed in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml).
3. **Missing coverage floor & unpinned CI supply chain:** `pytest --cov=railmon` has no `--cov-fail-under` threshold; GitHub Actions use mutable tags (`@v4`/`@v5`); CI installs floating versions (`pytest pytest-cov`, `build`, `gtfs-realtime-bindings`); and `promtool` is fetched via `curl` without SHA-256 verification.
4. **[`scripts/check_architecture.py`](../../scripts/check_architecture.py) AST blind spots:**
   - `_extract_imports` checks `isinstance(node, ast.ImportFrom) and node.module`, missing relative imports (`from . import x` or `from ..tui import y` where `node.level > 0`).
   - `_find_import_cycles` detects cycles only at the **subsystem** level, not intra-package module cycles (while runtime cycle checks must exclude PEP 484 `if TYPE_CHECKING:` blocks such as [`railmon/http/web/handler.py#L21-L22`](../../railmon/http/web/handler.py#L21-L22)).
   - `_check_undefined_globals` hardcodes `line=1` for every `ARCH-04` violation.
5. **Residual complexity hotspots:** `safety_ast_audit.py --advisory` flags **41 functions** exceeding McCabe CC > 15 (down from 43 pre-cleanup; `14` functions with CC >= 21), concentrated in [`railmon/tui/renderer.py`](../../railmon/tui/renderer.py), [`railmon/tui/app.py`](../../railmon/tui/app.py), [`railmon/tui/mock_engine.py`](../../railmon/tui/mock_engine.py), [`railmon/cli/commands/`](../../railmon/cli/commands/), [`railmon/alerts/evaluator.py`](../../railmon/alerts/evaluator.py), [`railmon/safety/conflicts.py`](../../railmon/safety/conflicts.py), and [`railmon/store/telemetry_store.py`](../../railmon/store/telemetry_store.py).
6. **Silent legacy shims:** All 36 legacy top-level shim files (`train_tracker.py`, `tui/`, `storage/`, `server/`, `exporter/`, `gtfs_rt/`, `railmon_http.py`, `railmon_watchdog.py`) emit zero `DeprecationWarning`s, leaving no migration signal ahead of `v1.0.0`.

**Resolution (`P2-10`):** Hardened [`scripts/check_architecture.py`](../../scripts/check_architecture.py) for relative imports (`node.level > 0`), intra-package runtime module cycles (excluding `if TYPE_CHECKING:`), and exact `ARCH-04` line numbers (reducing its own CC to `<= 15`); added PEP 561 [`railmon/py.typed`](../../railmon/py.typed) and ratcheted CI `mypy --strict` to Tier-1 targets (`railmon/domain`, `railmon/topology`, `railmon/safety`, `railmon/storage`, `railmon/alerts`, `railmon/http/base.py`, `railmon/store/listeners.py`, `scripts/check_architecture.py`); pinned all CI GitHub Actions to 40-char SHAs, pinned CI packages, added `sha256sum -c` verification for Prometheus `promtool`, enforced `black --check --diff`, `--cov-fail-under=70`, and `pip-audit`, and aligned `ci-quality-gate` on `ruff` + `black`; decomposed all `15` functions with McCabe CC > 20 (`max-complexity = 20`, advisory count down from `41` to `34` with `--max-advisory 35`); added `DeprecationWarning` (`v1.0.0` removal) to all 8 legacy top-level shim roots via [`railmon/domain/_deprecation.py`](../../railmon/domain/_deprecation.py); and verified with `TC-M3-01`–`TC-M3-06` in [`tests/test_architecture_layers.py`](../../tests/test_architecture_layers.py). See [`p2-10-m3-ci-and-static-governance-blind-spots-plan.md`](../plans/fixes/p2/p2-10-m3-ci-and-static-governance-blind-spots-plan.md).

---

### 2.3 Low Priority Findings

#### L-1: `AthensFallbackTZ` DST Ambiguity Edge Case — **[RESOLVED in [`P2-11`](../plans/fixes/p2/p2-11-l1-athens-fallback-tz-dst-ambiguity-plan.md)]**
- [`railmon/domain/timezone.py`](../../railmon/domain/timezone.py#L25-L33) previously compared naive local wall-clock times in `_is_dst()` without checking PEP 495 `dt.fold` during the ambiguous October 03:00–04:00 fall-back hour or March 03:00–04:00 spring-forward gap, and inherited default `tzinfo.fromutc()` — causing `astimezone(AthensFallbackTZ())` on `[01:00 UTC, 02:00 UTC)` on the last Sunday of October to jump +1 hour ahead (`04:00–04:59 EET, fold=0`) instead of returning `03:00–03:59 EET (fold=1)`.
- **Resolution (`P2-11`):** Implemented PEP 495 `dt.fold` handling in `_is_dst()` for both transition windows and added an explicit `fromutc()` override in [`railmon/domain/timezone.py`](../../railmon/domain/timezone.py) computing exact EU Directive 2000/84/EC UTC transition bounds (`01:00 UTC`); verified with `TC-L1-01`–`TC-L1-05` (including 2024–2028 differential parity against `ZoneInfo("Europe/Athens")`) in [`tests/test_timezone.py`](../../tests/test_timezone.py). See [`p2-11-l1-athens-fallback-tz-dst-ambiguity-plan.md`](../plans/fixes/p2/p2-11-l1-athens-fallback-tz-dst-ambiguity-plan.md).

#### L-2: Test Suite Runtime & Stdout Leakage — **[RESOLVED in [`P2-12`](../plans/fixes/p2/p2-12-l2-test-suite-runtime-and-stdout-leakage-plan.md)]**
- Per-module profiling across all 77 test files identified the exact root causes: stale Phase-3 `@patch()` targets in [`tests/test_cli.py`](../../tests/test_cli.py) (`>15s` timeout + `10,688B` live mock train table stdout spam), [`tests/test_enums.py`](../../tests/test_enums.py) (`>15s` timeout + `10,424B` stdout spam), and [`tests/test_cli_serve.py`](../../tests/test_cli_serve.py#L392-L396) (`>15s` timeout); uncaptured stdout in [`tests/test_static_safety.py`](../../tests/test_static_safety.py) (`537B`) and stale bell mock in [`tests/test_tui_watch.py`](../../tests/test_tui_watch.py#L123) (`\x07\x07\x07`); and avoidable wall-clock latency in [`tests/test_architecture_layers.py`](../../tests/test_architecture_layers.py) (`11.37s`) and [`tests/test_storage_integration.py`](../../tests/test_storage_integration.py) (`5.02s`).
- **Resolution (`P2-12`):** Updated stale `@patch()` targets to canonical `railmon.cli.commands.core.*` / `railmon.cli.commands.daemons.*` / `railmon.tui.app.*` / `railmon.alerts.*` bindings, captured `safety_ast_audit.main()` stdout in `tests/test_static_safety.py`, batched `TC-M3-06` legacy-shim probes in `tests/test_architecture_layers.py`, and replaced fixed `time.sleep(0.3..0.4)` waits in `tests/test_storage_integration.py` with bounded `10ms` polling — reducing all 3 previously-hanging modules to `< 2.5s` each with **0 bytes** of stdout leakage. See [`p2-12-l2-test-suite-runtime-and-stdout-leakage-plan.md`](../plans/fixes/p2/p2-12-l2-test-suite-runtime-and-stdout-leakage-plan.md).

---

## 3. Audit of `.agents/rules/` and `.agents/skills/` — **[RESOLVED in `P2-7`]**

> **Resolution Summary:** Completed via [`p2-7-agents-governance-sync-and-python-standards-expansion-plan.md`](../plans/fixes/p2/p2-7-agents-governance-sync-and-python-standards-expansion-plan.md). All `7` stale rules and `11` stale skills were synced to `railmon/` and `bin/railmon`, `6` new Python rules and `5` new Python skills (including [`refactor_dedup_audit.py`](../../.agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py)) were added, and all governance gates (`TC-GOV-01`–`TC-GOV-05`) passed. `.agents/` now contains **25 rules** and **16 skills**.

`railmon`'s existing 19 rules and 11 skills were already far stronger than typical Python repositories on safety-critical static rules (MISRA/JPL), SQLite WAL concurrency, curses compatibility, and documentation hygiene. Two gaps were identified and remediated in `P2-7`: **post-refactoring path staleness** and **missing standard Python engineering rules/skills**.

### 3.1 Post-Refactoring Staleness in Existing Rules & Skills (Needs Sync)

Outside [`architecture.md`](../../.agents/rules/architecture.md) and [`testing.md`](../../.agents/rules/testing.md), most rules and skills still reference pre-Phase 3 monolithic paths:

| File | Stale References Requiring Update |
|---|---|
| [`.agents/rules/release-and-versioning.md`](../../.agents/rules/release-and-versioning.md) | Still states `__version__` resides in `train_tracker.py` (now [`railmon/domain/_version.py`](../../railmon/domain/_version.py)) and references `storage/schema.py` instead of `railmon/storage/schema.py`. |
| [`.agents/rules/misra-autosar-python.md`](../../.agents/rules/misra-autosar-python.md) | Targets legacy `train_tracker.py`, `storage/`, `tui/` paths and line anchors instead of `railmon/`. |
| [`.agents/rules/logging-and-observability.md`](../../.agents/rules/logging-and-observability.md) | References `train_tracker.py`, `storage/`, `tui/` instead of `railmon/`. |
| [`.agents/rules/markdown-relative-paths.md`](../../.agents/rules/markdown-relative-paths.md) & [`diagrams-and-visual-documentation.md`](../../.agents/rules/diagrams-and-visual-documentation.md) | Examples still reference `train_tracker.py` instead of `railmon/...`. |
| [`.agents/skills/ci-quality-gate/SKILL.md`](../../.agents/skills/ci-quality-gate/SKILL.md) | Runs `mypy --config-file .editorconfig`, `flake8`, and `black` against `train_tracker.py storage/ tui/ tests/` instead of `railmon/ scripts/ tests/` using `pyproject.toml`. |
| [`.agents/skills/package-distribution-validator/SKILL.md`](../../.agents/skills/package-distribution-validator/SKILL.md) | Still verifies `./railmon` and `train_tracker.py` instead of `bin/railmon`, `python -m railmon`, and isolated `--no-deps` wheel smoke tests. |
| [`.agents/skills/security-audit/SKILL.md`](../../.agents/skills/security-audit/SKILL.md) | Targets `train_tracker.py storage/ tui/` instead of `railmon/`. |
| [`.agents/skills/static-safety-analyzer/SKILL.md`](../../.agents/skills/static-safety-analyzer/SKILL.md) | Lists legacy top-level directories instead of `railmon/` as primary targets. |
| [`database-backup-and-migration-validator`](../../.agents/skills/database-backup-and-migration-validator/SKILL.md), [`memory-leak-profiler`](../../.agents/skills/memory-leak-profiler/SKILL.md), [`storage-benchmark-gate`](../../.agents/skills/storage-benchmark-gate/SKILL.md), [`stream-resilience-tester`](../../.agents/skills/stream-resilience-tester/SKILL.md), [`tui-compatibility-tester`](../../.agents/skills/tui-compatibility-tester/SKILL.md) | Reference legacy paths (`storage/schema.py`, `storage/recorder.py`, `tui/state.py`, `tui/geo.py`, `train_tracker.py`). |

---

### 3.2 Missing Python Rules (Standard in Well-Known Python Projects)

Compared to mature Python codebases (CPython, Pydantic, FastAPI, Django, SQLAlchemy, Ruff), the following rules are missing from `.agents/rules/`:

| Proposed Rule File | Core Standards to Codify |
|---|---|
| `exceptions-and-error-handling.md` | Project exception hierarchy (`RailmonError` base + domain/storage/network subclasses), mandatory exception chaining (`raise ... from exc` / `from None`), no raw traceback leakage at CLI boundaries, and standardized POSIX exit codes (`0`, `1`, `2`, `130`). |
| `typing-and-static-analysis.md` | `Protocol` over untyped mixins, `Final`/`Literal`/`TypeGuard`/`TypedDict`, ban on unreviewed `Any` and bare `# type: ignore` (require `# type: ignore[code]`), PEP 561 `railmon/py.typed` marker, and incremental `mypy --strict` ratchet across all `railmon/` subsystems. |
| `api-stability-and-deprecation.md` | Explicit `__all__` in public packages, PEP 562 lazy export conventions, `warnings.warn(..., DeprecationWarning, stacklevel=2)` for legacy shims with explicit removal milestones (`v1.0.0`), and clear public vs. private (`_`) module boundaries. |
| `code-style-and-formatting.md` | Unified `black` + `ruff` (`I` isort, `UP` pyupgrade for Python 3.10+ syntax consistency, `D` docstring checks, `PT` pytest conventions) and `.pre-commit-config.yaml` parity between local dev and CI. |
| `cross-platform-and-io-hygiene.md` | `pathlib.Path` over `os.path`, mandatory `encoding="utf-8"` on all text I/O (preventing Windows `cp1252` failures), `newline=""` for `csv`, atomic file replacement (`mkstemp` + `os.replace` retry on Windows), and strict `time.monotonic()` vs. wall-clock `time.time()` separation. |
| `supply-chain-and-ci-hygiene.md` | Pin GitHub Actions to immutable commit SHAs, pin dev/CI package versions, verify SHA-256 checksums for downloaded CI binaries (`promtool`), and audit dev dependencies with `pip-audit`. |

---

### 3.3 Missing Python Skills (Standard in Well-Known Python Projects)

| Proposed Skill | Automated Verification Scope |
|---|---|
| `refactor-and-dedup-auditor` | Post-refactor AST audit detecting duplicate top-level class/function definitions across `railmon/`, unreferenced/dead modules or dataclasses (would automatically catch `mock_engine.py` duplicates and unwired `TUIViewState`), unused imports, and duplicate wheel assets. |
| `typing-ratchet-validator` | Runs `mypy --strict` per subsystem, tracks remaining untyped modules, verifies `railmon/py.typed` wheel inclusion, audits `# type: ignore[...]` codes, and checks `__all__` public API exports. |
| `test-hygiene-and-flakiness-profiler` | Runs `pytest --durations=20` to flag slow tests (>1s), detects stdout/thread/file-handle leaks, enforces `--cov-fail-under`, and runs property/fuzz tests against binary and wire parsers (`gtfs_rt/wire.py`, SSE framing, GeoJSON/JSON parsers). |
| `supply-chain-and-ci-auditor` | Audits `pyproject.toml`, `requirements*.txt`, and `.github/workflows/*.yml` for unpinned actions, floating `pip install` commands, unverified binary downloads, and known CVEs (`pip-audit`). |
| `release-and-changelog-preparer` | Automates SemVer version bumps in [`railmon/domain/_version.py`](../../railmon/domain/_version.py), generates Keep-a-Changelog entries from Conventional Commits, inspects built sdist/wheel archives for unwanted duplicate files, and verifies shim deprecation notices. |

---

## 4. Recommended Remediation Sequence

1. **Sync & Expand `.agents/` Governance (Section 3) — `[COMPLETED in P2-7]`:** Updated all stale `.agents/rules/` (`7`) and `.agents/skills/` (`11`) paths to `railmon/` and `bin/railmon`, added the `6` missing Python rules and `5` missing Python skills, and deployed [`refactor_dedup_audit.py`](../../.agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py) (currently reporting `25` baseline findings).
2. **Deduplicate & Re-Wire (`H-1`, `H-2`, `H-3`) — `[COMPLETED]`:**
   - `H-1` **`[COMPLETED in P1-15]`:** Eliminated duplicate GIS/safety definitions in `mock_engine.py`, `PAIR_*` shadows/`ZoneInfo` fallback in `renderer.py`, and cross-module duplicates (`0 DEDUP-01`).
   - `H-2` **`[COMPLETED in P1-16]`:** Wired `TUIViewState` into `TUIApp` and `TUIRenderer` and stripped the 8 TUI enums and interactive UI state from Layer 3 `railmon/store/telemetry_store.py` (`0 DEDUP-02`). See [`p1-16-h2-tui-view-state-extraction-and-wiring-plan.md`](../plans/fixes/p1/p1-16-h2-tui-view-state-extraction-and-wiring-plan.md).
   - `H-3` **`[COMPLETED in P1-17]`:** Removed duplicate `tui/data/*.json` and `tui.data` wheel packaging, unified `GeoAssetCache` on `railmon.topology.data`, and promoted `refactor_dedup_audit.py --strict` (`0` findings) to CI. See [`p1-17-h3-dual-packaged-gis-json-assets-consolidation-plan.md`](../plans/fixes/p1/p1-17-h3-dual-packaged-gis-json-assets-consolidation-plan.md).
3. **Harden Bus, Repository & AST Gates (`M-1`, `M-2`, `M-3`) — `[COMPLETED]`:**
   - `M-1` **`[COMPLETED in P2-8]`:** Isolated `sqlite3.Error` and non-`OSError` stdlib subscriber failures in `railmon/store/listeners.py` via `ISOLATED_LISTENER_EXCEPTIONS` with `TC-M1-01`–`TC-M1-03` regression tests. See [`p2-8-m1-telemetry-listener-fault-isolation-plan.md`](../plans/fixes/p2/p2-8-m1-telemetry-listener-fault-isolation-plan.md).
   - `M-2` **`[COMPLETED in P2-9]`:** Replaced `HistoricalRepository` multiple-inheritance mixins with typed composition delegates (`RepositoryAnalytics`, `RepositoryExporters` + `ExportDataSource` `Protocol`, `RepositoryArchiver`), fixed latent `_safe_finite` `@staticmethod` bug, consolidated single-source constants/helpers into `repository_helpers.py`, and eliminated double docstrings, `145` unused imports, and `E402` debt across all 5 `railmon/storage/` repository modules (`TC-M2-01`–`TC-M2-04`). See [`p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md`](../plans/fixes/p2/p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md).
   - `M-3` **`[COMPLETED in P2-10]`:** Hardened `check_architecture.py` (relative imports, intra-package runtime cycles, exact `ARCH-04` lines), shipped PEP 561 `railmon/py.typed` & ratcheted `mypy --strict` across Tier-1 subsystems, enforced `black --check` + `--cov-fail-under=70`, pinned CI action SHAs & `promtool` SHA-256, decomposed all 15 CC > 20 hotspots (`max-complexity = 20`, `--max-advisory 35`), and emitted `DeprecationWarning` on all 8 legacy shim roots (`TC-M3-01`–`TC-M3-06`). See [`p2-10-m3-ci-and-static-governance-blind-spots-plan.md`](../plans/fixes/p2/p2-10-m3-ci-and-static-governance-blind-spots-plan.md).
4. **Close Remaining Low-Priority Polish (`L-1`, `L-2`) — `[COMPLETED]`:**
   - `L-1` **`[COMPLETED in P2-11]`:** Enforced PEP 495 `dt.fold` disambiguation and explicit `fromutc()` UTC-boundary transitions in `railmon/domain/timezone.py` (`AthensFallbackTZ`), verified with `TC-L1-01`–`TC-L1-05` differential parity against `ZoneInfo("Europe/Athens")`. See [`p2-11-l1-athens-fallback-tz-dst-ambiguity-plan.md`](../plans/fixes/p2/p2-11-l1-athens-fallback-tz-dst-ambiguity-plan.md).
   - `L-2` **`[COMPLETED in P2-12]`:** Fixed stale Phase-3 `@patch()` targets causing `>15s` hangs & `21 KB+` mock train table stdout spam (`test_cli.py`, `test_enums.py`, `test_cli_serve.py`), eliminated banner/bell stdout leaks (`test_static_safety.py`, `test_tui_watch.py`), and optimized `test_architecture_layers.py` and `test_storage_integration.py` (`0B` stdout leakage across all fixed modules). See [`p2-12-l2-test-suite-runtime-and-stdout-leakage-plan.md`](../plans/fixes/p2/p2-12-l2-test-suite-runtime-and-stdout-leakage-plan.md).
