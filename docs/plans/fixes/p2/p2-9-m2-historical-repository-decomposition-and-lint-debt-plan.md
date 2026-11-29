# Implementation Plan — P2-9 (M-2): `HistoricalRepository` Composition Decomposition & Residual Storage Lint Debt

> **Status:** **COMPLETED** (2026-11-29)  
> **Reference Review:** [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md#L141-L150) (Section 2.2 — Finding `M-2`)  
> **Baseline Commits:** `1169419` (Phase 3 / `P2-6`), `53fea86` (C4 Architecture Models), `8d680ac` (`P2-7` `.agents/` Governance Sync), `2f5d33a` (`P1-15` / `H-1` Deduplication), `6edebf3` (`P1-16` / `H-2` `TUIViewState` Extraction), `5f4429d` (`P1-17` / `H-3` GIS Asset Consolidation), and `d590cc3` (`P2-8` / `M-1` `TelemetryListener` Fault Isolation)  
> **Baseline Defect:** During Phase 3 (`1169419`), `storage/repository.py` was mechanically split into 5 Layer 3 modules under `railmon/storage/` (`repository.py`, `analytics.py`, `exporters.py`, `archiver.py`, `repository_helpers.py`) using untyped multiple-inheritance mixins (`RepositoryAnalyticsMixin`, `RepositoryExportersMixin`, `RepositoryArchiverMixin`). This left: (1) implicit cross-mixin coupling without `Protocol` contracts that fails `mypy --strict` (`self.db`, `self._segment_stats_cache`, `self._iso_or_str`/`self._iso_or_raw`, and 5 query methods called from `RepositoryExportersMixin`), (2) a latent bug in [`RepositoryExportersMixin._safe_finite`](../../../../railmon/storage/exporters.py#L472-L478) missing `@staticmethod` (causing `self._safe_finite(r.speed)` to bind `self` as `val` and return raw `r.speed` as `default`, bypassing `math.isfinite()`), (3) mechanical split artifacts across **all 5 modules** (double module docstrings on lines 1 and 3–5, `145` total unused imports, `6` duplicated module-level constants per file, and `8` mid-file `E402` imports), and (4) accidental stdlib/typing re-exports in the legacy [`storage/repository.py`](../../../../storage/repository.py) shim.  
> **Target State:** Explicit composition on [`HistoricalRepository`](../../../../railmon/storage/repository.py) (`self.analytics: RepositoryAnalytics`, `self.exporters: RepositoryExporters`, `self.archiver: RepositoryArchiver`) backed by an explicit `ExportDataSource(Protocol)` contract in [`railmon/storage/exporters.py`](../../../../railmon/storage/exporters.py) and thin strictly-typed forwarding methods on `HistoricalRepository` for 100% backwards compatibility; single-source constants and shared timestamp/chunk helpers in [`railmon/storage/repository_helpers.py`](../../../../railmon/storage/repository_helpers.py); fixed `@staticmethod` `_safe_finite` preventing `NaN`/`Inf` GeoJSON leakage; explicit `__all__` and zero unused imports, zero duplicate docstrings, and zero `E402` violations across all 5 modules + legacy shim; and **0 errors** under `mypy --strict` across all 5 modules.  
> **Relevant Existing Standards:** [`typing-and-static-analysis.md`](../../../../.agents/rules/typing-and-static-analysis.md), [`code-style-and-formatting.md`](../../../../.agents/rules/code-style-and-formatting.md), [`api-stability-and-deprecation.md`](../../../../.agents/rules/api-stability-and-deprecation.md), [`cross-platform-and-io-hygiene.md`](../../../../.agents/rules/cross-platform-and-io-hygiene.md), [`misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md), [`architecture.md`](../../../../.agents/rules/architecture.md)

---

## 1. Goal & Architectural Overview

### 1.1 Baseline Inventory Across the 5 Split Modules

An AST audit of the 5 Layer 3 repository modules in `railmon/storage/` shows that the Phase 3 mechanical split duplicated the full header block across every file:

| Module | LOC | Double Docstring | `E402` Mid-File Imports | Unused Imports | Duplicated Constants (6x) | Implicit Cross-Mixin Coupling |
|---|---:|---|---:|---:|---|---|
| [`railmon/storage/repository.py`](../../../../railmon/storage/repository.py) | 596 | Lines 1 & 3–5 | 4 (lines 56, 57, 62, 73) | 35 | Yes (lines 47–52) | Calls `self._iso_or_str` & `self._iso_or_raw` inherited from `RepositoryArchiverMixin`; initializes `self._segment_stats_cache` owned only by `analytics.py` |
| [`railmon/storage/analytics.py`](../../../../railmon/storage/analytics.py) | 945 | Lines 1 & 3–5 | 1 (line 56) | 24 | Yes (lines 47–52) | Reads/writes undeclared `self._segment_stats_cache`; uses `time.time()` instead of `time.monotonic()` for TTL cache |
| [`railmon/storage/exporters.py`](../../../../railmon/storage/exporters.py) | 809 | Lines 1 & 3–5 | 1 (line 50) | 29 | Yes (lines 47–54) | Calls 5 undeclared methods (`get_train_history`, `iter_train_history`, `get_active_trips`, `get_corridor_punctuality`, `get_station_dwell_times`); `_safe_finite` missing `@staticmethod` (latent `NaN`/`Inf` bug) |
| [`railmon/storage/archiver.py`](../../../../railmon/storage/archiver.py) | 499 | Lines 1 & 3–5 | 2 (lines 56, 57) | 29 | Yes (lines 47–52) | Hosts `_iso_or_str` / `_iso_or_raw` needed by core `repository.py`; accesses `self.db._is_memory` |
| [`railmon/storage/repository_helpers.py`](../../../../railmon/storage/repository_helpers.py) | 173 | Lines 1 & 3–5 | 0 | 28 | Yes (lines 47–52) | Should be the single source of truth for shared constants, `_iso_or_str`, `_iso_or_raw`, and `_iter_chunks` |

### 1.2 Latent Defect Discovered in `RepositoryExportersMixin._safe_finite`

At [`railmon/storage/exporters.py#L472-L478`](../../../../railmon/storage/exporters.py#L472-L478):
```python
class RepositoryExportersMixin:
    db: Database

    def _safe_finite(val: Any, default: float = 0.0) -> float:
        try:
            f = float(val)
        except (TypeError, ValueError):
            return default
        return f if math.isfinite(f) else default
```
Because `@staticmethod` was omitted, calling `self._safe_finite(r.speed)` (lines 530, 579, 580) binds `val = self` and `default = r.speed`. `float(self)` raises `TypeError` and the `except` branch returns `default` (`r.speed`) **verbatim**, completely bypassing `math.isfinite()` and allowing `NaN`/`Inf` to leak into RFC 7946 GeoJSON payloads. Promoting `_safe_finite` to a properly typed `@staticmethod` (and module-level helper) fixes both runtime correctness and `mypy --strict`.

### 1.3 Target Composition Architecture (Post P2-9 / M-2)

Per [`typing-and-static-analysis.md`](../../../../.agents/rules/typing-and-static-analysis.md#L5-L7) ("Prefer `typing.Protocol` interfaces and explicit composition (`self.analytics`, `self.exporters`, `self.archiver`) over untyped multiple-inheritance mixins"), `HistoricalRepository` becomes a single non-mixin facade composing three typed delegates while retaining thin forwarding methods and backwards-compatible class aliases.

#### A. ASCII Diagram

```text
+----------------------------------------------------------------------------------+
|  HistoricalRepository (railmon/storage/repository.py)                            |
|    - Owns OLTP / DVR / GTFS-RT / Trip / Session / DB-Stats queries               |
|    - Implements ExportDataSource(Protocol)                                       |
|    - Composes typed delegates + exposes thin forwarding methods (100% compat)    |
+----------------------------------------------------------------------------------+
        |                             |                             |
        | self.analytics              | self.exporters              | self.archiver
        v                             v                             v
+-----------------------+   +-------------------------+   +------------------------+
| RepositoryAnalytics   |   | RepositoryExporters     |   | RepositoryArchiver     |
| (analytics.py)        |   | (exporters.py)          |   | (archiver.py)          |
| - db: Database        |   | - _source:              |   | - db: Database         |
| - _segment_stats_cache|   |     ExportDataSource    |   | - resolve_archive_path |
|   (monotonic TTL)     |   | - _safe_finite (static) |   | - archive_before       |
| - punctuality/dwell/  |   | - export_trip_geojson   |   | - chunked TOCTOU/PK    |
|   bottlenecks/segments|   | - export_csv            |   |   safe archival        |
+-----------------------+   +-------------------------+   +------------------------+
        |                             |                             |
        +-----------------------------+-----------------------------+
                                      |
                                      v
+----------------------------------------------------------------------------------+
|  railmon/storage/repository_helpers.py (Single Source of Truth)                  |
|    - Final constants: MIN_SEGMENT_TRANSIT_SEC .. SQLITE_IN_CLAUSE_CHUNK_SIZE     |
|    - Pure helpers: _epoch_to_iso_utc, parse_iso_to_epoch, _canon_ts_sql,         |
|      _append_recorded_at_filters, _build_replay_observation,                     |
|      _iso_or_str, _iso_or_raw, _iter_chunks                                      |
+----------------------------------------------------------------------------------+
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    REPO["HistoricalRepository\n(railmon/storage/repository.py)\nOLTP, DVR, GTFS-RT & Thin Forwarders"]
    ANL["RepositoryAnalytics\n(railmon/storage/analytics.py)\ndb: Database + monotonic TTL cache"]
    EXP["RepositoryExporters\n(railmon/storage/exporters.py)\nsource: ExportDataSource Protocol"]
    ARC["RepositoryArchiver\n(railmon/storage/archiver.py)\ndb: Database + chunked archival"]
    PROTO["ExportDataSource (Protocol)\nget_train_history, iter_train_history,\nget_active_trips, get_corridor_punctuality,\nget_station_dwell_times"]
    HELP["repository_helpers.py\nFinal constants + ISO/SQL/chunk helpers"]
    DB["Database\n(railmon/storage/db.py)"]

    REPO -->|"self.analytics"| ANL
    REPO -->|"self.exporters"| EXP
    REPO -->|"self.archiver"| ARC
    REPO -.->|"satisfies structurally"| PROTO
    EXP -->|"depends on"| PROTO
    REPO --> HELP
    ANL --> HELP
    EXP --> HELP
    ARC --> HELP
    REPO --> DB
    ANL --> DB
    ARC --> DB
```

---

## 2. Proposed Changes by Workstream

### Workstream A — Consolidate Shared Constants & Helpers in `repository_helpers.py`
1. **[`railmon/storage/repository_helpers.py`](../../../../railmon/storage/repository_helpers.py):**
   - Remove the duplicate docstring (lines 3–5) and all `28` unused imports.
   - Annotate the 6 shared constants with `Final`:
     - `MIN_SEGMENT_TRANSIT_SEC: Final[float] = 60.0`
     - `MAX_SEGMENT_TRANSIT_SEC: Final[float] = 21600.0`
     - `NULL_SCHEDULE_TRIP_GAP_SEC: Final[float] = 3600.0`
     - `SEGMENT_CRUISE_MIN_SPEED_KMH: Final[float] = 2.0`
     - `DEFAULT_ARCHIVE_CHUNK_SIZE: Final[int] = 5000`
     - `SQLITE_IN_CLAUSE_CHUNK_SIZE: Final[int] = 500`
   - Move `_iso_or_str(val: Any) -> str`, `_iso_or_raw(val: Any) -> Optional[str]`, and `_iter_chunks(items: Sequence[T], chunk_size: int = SQLITE_IN_CLAUSE_CHUNK_SIZE) -> Generator[Sequence[T], None, None]` (generic `TypeVar("T")`) here so neither `repository.py` nor `archiver.py` depends on each other for pure utilities.
   - Define explicit `__all__` and ensure full `mypy --strict` compliance.

---

### Workstream B — Convert Mixins to Typed Composition Delegates (`analytics.py`, `exporters.py`, `archiver.py`)
1. **[`railmon/storage/analytics.py`](../../../../railmon/storage/analytics.py):**
   - Remove duplicate docstring (lines 3–5), `24` unused imports, duplicated constants, and `E402` mid-file import.
   - Replace `RepositoryAnalyticsMixin` with **`RepositoryAnalytics`**:
     - `__init__(self, db: Database) -> None` initializes `self.db: Database = db` and `self._segment_stats_cache: Dict[str, Tuple[float, Dict[Tuple[str, str], SegmentTransitStats]]] = {}`.
     - Replace `import time` / `time.time()` in `get_segment_stats_map()` with top-level `import time` and `time.monotonic()` (immune to NTP/wall-clock jumps per [`cross-platform-and-io-hygiene.md`](../../../../.agents/rules/cross-platform-and-io-hygiene.md)).
     - Import constants and helpers from `railmon.storage.repository_helpers`.
     - Keep `RepositoryAnalyticsMixin = RepositoryAnalytics` backwards-compatibility alias and explicit `__all__`.
   - Fix any strict-typing annotations in analytical methods so `mypy --strict railmon/storage/analytics.py` reports **0 errors**.

2. **[`railmon/storage/exporters.py`](../../../../railmon/storage/exporters.py):**
   - Remove duplicate docstring (lines 3–5), `29` unused imports, duplicated constants, and `E402` mid-file import.
   - Define **`ExportDataSource(Protocol)`** declaring the 5 read-only query methods required by `export_trip_geojson` and `export_csv`:
     - `get_train_history(...) -> List[TelemetryHistoryRow]`
     - `iter_train_history(...) -> Generator[TelemetryHistoryRow, None, None]`
     - `get_active_trips(...) -> List[TripSummary]`
     - `get_corridor_punctuality(...) -> List[CorridorPunctualitySummary]`
     - `get_station_dwell_times(...) -> List[StationDwellRecord]`
   - Replace `RepositoryExportersMixin` with **`RepositoryExporters`**:
     - `__init__(self, source: ExportDataSource) -> None` stores `self._source: ExportDataSource = source`.
     - Route internal calls through `self._source.get_train_history(...)`, `self._source.iter_train_history(...)`, `self._source.get_active_trips(...)`, `self._source.get_corridor_punctuality(...)`, and `self._source.get_station_dwell_times(...)`.
     - **Fix `_safe_finite` bug:** add `@staticmethod` to `_safe_finite(val: Any, default: float = 0.0) -> float` so `self._safe_finite(r.speed)` properly sanitizes `NaN`/`±Inf` values to `0.0`.
     - Fix `os.PathLike[str]` generic parameter in `validate_export_path(path: Union[str, os.PathLike[str]], ...)` for `mypy --strict`.
     - Keep `RepositoryExportersMixin = RepositoryExporters` backwards-compatibility alias and explicit `__all__`.

3. **[`railmon/storage/archiver.py`](../../../../railmon/storage/archiver.py):**
   - Remove duplicate docstring (lines 3–5), `29` unused imports, duplicated constants, and `E402` mid-file imports.
   - Replace `RepositoryArchiverMixin` with **`RepositoryArchiver`**:
     - `__init__(self, db: Database) -> None` stores `self.db: Database = db`.
     - Import `_iso_or_str`, `_iso_or_raw`, `_iter_chunks`, `DEFAULT_ARCHIVE_CHUNK_SIZE`, and `SQLITE_IN_CLAUSE_CHUNK_SIZE` from `railmon.storage.repository_helpers` (keeping `_iso_or_str` / `_iso_or_raw` as staticmethods delegating to the helpers if any caller accesses them on the class).
     - Keep `RepositoryArchiverMixin = RepositoryArchiver` backwards-compatibility alias and explicit `__all__`.
   - Ensure `mypy --strict railmon/storage/archiver.py` reports **0 errors**.

---

### Workstream C — Refactor `HistoricalRepository` to Composition & Clean Legacy Shim
1. **[`railmon/storage/repository.py`](../../../../railmon/storage/repository.py):**
   - Remove duplicate docstring (lines 3–5), `35` unused imports, duplicated constants, and all `4` `E402` mid-file imports (consolidating all imports cleanly at top of file in PEP 8 / `isort` order).
   - Remove multiple inheritance (`class HistoricalRepository:`).
   - Compose typed delegates in `__init__(self, db: Database) -> None`:
     ```python
     self.db: Database = db
     self.analytics: RepositoryAnalytics = RepositoryAnalytics(db)
     self.archiver: RepositoryArchiver = RepositoryArchiver(db)
     self.exporters: RepositoryExporters = RepositoryExporters(self)
     ```
   - Provide `@property def _segment_stats_cache(...)` forwarding to `self.analytics._segment_stats_cache` (with setter if needed) so existing cache inspection tests remain green.
   - Use `_iso_or_str` / `_iso_or_raw` directly from `railmon.storage.repository_helpers` (retaining `@staticmethod` wrappers on `HistoricalRepository` if any test references `HistoricalRepository._iso_or_str` / `_iso_or_raw`).
   - Add thin, strictly-typed forwarding methods on `HistoricalRepository` delegating to:
     - `self.analytics`: `get_corridor_punctuality`, `get_speed_profile`, `get_station_dwell_times`, `get_corridor_bottlenecks`, `get_segment_transit_times`, `get_segment_stats_map`
     - `self.exporters`: `export_trip_geojson`, `export_csv`
     - `self.archiver`: `resolve_archive_path`, `archive_before`
   - Define explicit `__all__` re-exporting all public repository symbols, helpers, constants, and compatibility aliases (`HistoricalRepository`, `RepositoryAnalytics`, `RepositoryExporters`, `RepositoryArchiver`, `ExportDataSource`, `RepositoryAnalyticsMixin`, `RepositoryExportersMixin`, `RepositoryArchiverMixin`, `export_in_memory_csv`, `export_in_memory_geojson`, `sanitize_train_identifier`, `validate_export_path`, `parse_iso_to_epoch`, constants, and required internal helpers used by tests/workers).

2. **[`storage/repository.py`](../../../../storage/repository.py):**
   - Remove accidental stdlib/typing re-exports (`datetime`, `timezone`, `PurePath`, `Any`, `Dict`, `Generator`, `List`, `Optional`, `Sequence`, `TextIO`, `Tuple`, `Union`, `logger`) that were only present due to the Phase 3 mechanical dump and are not imported by any caller in the repository.
   - Re-export `HistoricalRepository`, the new delegate classes (`RepositoryAnalytics`, `RepositoryExporters`, `RepositoryArchiver`, `ExportDataSource`), the backwards-compatible `*Mixin` aliases, public functions, and constants cleanly in `__all__`.

3. **[`railmon/storage/__init__.py`](../../../../railmon/storage/__init__.py):**
   - Optionally export `RepositoryAnalytics`, `RepositoryExporters`, `RepositoryArchiver`, and `ExportDataSource` in `__all__` alongside `HistoricalRepository` so Layer 3/4 callers can type-hint delegates directly.

---

### Workstream D — Unit & Regression Tests (`tests/test_storage_repository.py`)
1. **[`tests/test_storage_repository.py`](../../../../tests/test_storage_repository.py):**
   - Add **`TC-M2-01`** (`test_tc_m2_01_composition_delegates_and_protocol`): Verify `HistoricalRepository` exposes typed `.analytics` (`RepositoryAnalytics`), `.exporters` (`RepositoryExporters`), and `.archiver` (`RepositoryArchiver`) attributes, does not use multiple-inheritance mixins (`HistoricalRepository.__bases__ == (object,)`), and that `RepositoryExporters` works directly with a minimal custom `ExportDataSource` stub (proving `Protocol` decoupling).
   - Add **`TC-M2-02`** (`test_tc_m2_02_safe_finite_sanitizes_nan_and_inf`): Verify `RepositoryExporters._safe_finite(float("nan")) == 0.0`, `RepositoryExporters._safe_finite(float("inf")) == 0.0`, `RepositoryExporters._safe_finite(42.5) == 42.5`, and that `export_trip_geojson()` emits valid RFC 7946 JSON (`json.dumps(..., allow_nan=False)`) even when a DB row contains `NaN`/`Inf` speed or course values.
   - Add **`TC-M2-03`** (`test_tc_m2_03_single_source_constants_and_clean_ast`): Verify all 5 modules under `railmon/storage/` (`repository.py`, `analytics.py`, `exporters.py`, `archiver.py`, `repository_helpers.py`) have exactly one module docstring, zero mid-file `E402` imports, explicit `__all__`, and share identical constant objects imported from `railmon.storage.repository_helpers`.
   - Add **`TC-M2-04`** (`test_tc_m2_04_segment_stats_cache_monotonic_ttl`): Verify `repo.get_segment_stats_map()` caches via `self.analytics._segment_stats_cache` (and `repo._segment_stats_cache` alias) using `time.monotonic()`.

---

### Workstream E — Documentation & Governance Sync
1. **[`docs/architecture/post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md):**
   - Upon completion, update Finding `M-2` from `PLANNED` to **RESOLVED via `P2-9`** in the header banner, Section 2.2, and Section 4 Remediation Sequence.
2. **[`docs/README.md`](../../../README.md):**
   - Update the `P2-9` entry status badge from `[PLANNED]` to `[COMPLETED]` upon completion.

---

## 3. Verification Matrix & Acceptance Criteria

| Check ID | Command / Test | Pass Criteria |
|---|---|---|
| `TC-M2-01` | `pytest tests/test_storage_repository.py -k "tc_m2_01"` | `HistoricalRepository` uses explicit composition (`.analytics`, `.exporters`, `.archiver`), `__bases__ == (object,)`, and `RepositoryExporters` accepts any `ExportDataSource` `Protocol` implementation. |
| `TC-M2-02` | `pytest tests/test_storage_repository.py -k "tc_m2_02"` | `_safe_finite` is a valid `@staticmethod` sanitizing `NaN`/`Inf` to `0.0`; `export_trip_geojson()` passes `json.dumps(..., allow_nan=False)` on non-finite telemetry speeds/courses. |
| `TC-M2-03` | `pytest tests/test_storage_repository.py -k "tc_m2_03"` | All 5 `railmon/storage/` repository modules have single docstrings, zero `E402` mid-file imports, explicit `__all__`, and single-source constants from `repository_helpers.py`. |
| `TC-M2-04` | `pytest tests/test_storage_repository.py -k "tc_m2_04"` | `get_segment_stats_map()` uses `time.monotonic()` TTL caching owned by `RepositoryAnalytics`. |
| `TC-M2-05` | `mypy --strict railmon/storage/repository_helpers.py railmon/storage/analytics.py railmon/storage/exporters.py railmon/storage/archiver.py railmon/storage/repository.py` | **0 errors** across all 5 modules under `mypy --strict` (zero bare `# type: ignore`). |
| `TC-M2-06` | `ruff check railmon/storage storage/repository.py`, `python scripts/check_architecture.py --strict`, `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict`, `python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict`, and full `pytest` suite | **0 lint/architecture/safety/dedup violations** and **100% test pass** across all storage, bottlenecks, ETA, GTFS-RT, metrics, and TUI tests. |

---

## 4. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `refactor(storage): decompose HistoricalRepository mixins into typed delegates and clean lint debt (P2-9)` | Workstreams A, B & C (`railmon/storage/repository_helpers.py`, `railmon/storage/analytics.py`, `railmon/storage/exporters.py`, `railmon/storage/archiver.py`, `railmon/storage/repository.py`, `railmon/storage/__init__.py`, `storage/repository.py`) |
| 2 | `test(storage): add composition, ExportDataSource protocol, and _safe_finite regression tests (P2-9)` | Workstream D (`tests/test_storage_repository.py`) |
| 3 | `docs(architecture,plans): mark M-2 / P2-9 HistoricalRepository decomposition as resolved` | Workstream E (`docs/plans/fixes/p2/p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md`, `docs/architecture/post-refactoring-engineering-and-governance-review.md`, `docs/README.md`) |
