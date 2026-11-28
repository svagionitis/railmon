# Implementation Plan — P1-17 (H-3): Single-Source Packaged GIS JSON Assets Consolidation

> **Status:** **COMPLETED** (2026-11-29)  
> **Reference Review:** [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md#L120-L125) (Section 2.1 — Finding `H-3`)  
> **Baseline Commits:** `1169419` (Phase 3 / `P2-6`), `53fea86` (C4 Architecture Models), `8d680ac` (`P2-7` `.agents/` Governance Sync), `2f5d33a` (`P1-15` / `H-1` Deduplication), and `6edebf3` (`P1-16` / `H-2` `TUIViewState` Extraction)  
> **Baseline Audit:** [`refactor_dedup_audit.py`](../../../../.agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py) currently reports **4 `DEDUP-03`** findings (and **0 `DEDUP-01`**, **0 `DEDUP-02`**): `stations.json` (`15,712` B), `tracks.json` (`11,997` B), `infrastructure.json` (`13,658` B), and `speed_limits.json` (`6,144` B) are shipped as byte-identical physical copies (`47,511` B duplicated) in both `railmon/topology/data/` and legacy `tui/data/`.  
> **Target State:** **0 findings** across all rules in `refactor_dedup_audit.py --strict` (`0 DEDUP-01`, `0 DEDUP-02`, `0 DEDUP-03`); single canonical source of truth exclusively in `railmon/topology/data/*.json` backed by `importlib.resources.files("railmon.topology.data")`; legacy `tui/data/` directory and `tui.data` packaging entries removed from [`pyproject.toml`](../../../../pyproject.toml); `GeoAssetCache` unified on canonical `railmon.topology.loader.DATA_DIR` + `importlib.resources`; and `refactor_dedup_audit.py --strict` promoted to a permanent CI gate in [`.github/workflows/ci.yml`](../../../../.github/workflows/ci.yml).  
> **Relevant Existing Standards:** [`architecture.md`](../../../../.agents/rules/architecture.md), [`supply-chain-and-ci-hygiene.md`](../../../../.agents/rules/supply-chain-and-ci-hygiene.md), [`api-stability-and-deprecation.md`](../../../../.agents/rules/api-stability-and-deprecation.md), [`cross-platform-and-io-hygiene.md`](../../../../.agents/rules/cross-platform-and-io-hygiene.md)

---

## 1. Goal & Architectural Overview

During Phase 3 (`1169419`), canonical GIS datasets were copied into Layer 2 (`railmon/topology/data/`), while the pre-refactoring copies under `tui/data/` were left in place and dual-registered in [`pyproject.toml`](../../../../pyproject.toml#L92-L100). Keeping two physical copies of all four GIS JSON datasets creates a silent **data-drift hazard** whenever Hellenic Railways track polylines, station coordinates, tunnel geometries, or speed limits are calibrated.

A repository-wide audit confirms:
- **Zero Python imports of `tui.data`:** No module in `railmon/`, `tui/`, `server/`, `storage/`, `exporter/`, `gtfs_rt/`, `scripts/`, or `tests/` imports `tui.data`.
- **Byte-identical assets:** All four JSON files (`stations.json`, `tracks.json`, `infrastructure.json`, `speed_limits.json`) in `tui/data/` are SHA-256 identical to `railmon/topology/data/`.
- **Runtime loaders & legacy shims already point to canonical Layer 2:**
  - [`railmon/topology/loader.py`](../../../../railmon/topology/loader.py#L21-L43) and [`railmon/safety/speed.py`](../../../../railmon/safety/speed.py#L569) already load via `importlib.resources.files("railmon.topology.data")` with `DATA_DIR` fallback.
  - Legacy shims [`tui/mock_engine.py`](../../../../tui/mock_engine.py#L27-L31) and [`server/assets.py`](../../../../server/assets.py#L13) already re-export `DATA_DIR`, `DEFAULT_*_FILE`, and `load_*()` backed by `railmon/topology/data/`.
- **Only 4 touchpoints remain coupled to `tui/data/` or duplicated path logic:**
  1. [`pyproject.toml`](../../../../pyproject.toml#L92-L100): registers `"tui.data"` in `[tool.setuptools] packages` and `"tui.data" = ["*.json"]` in `[tool.setuptools.package-data]`.
  2. [`railmon/http/web/assets.py`](../../../../railmon/http/web/assets.py#L14-L46): recomputes `DATA_DIR` via a relative 3-parent path traversal (`Path(__file__).resolve().parent.parent.parent / "topology" / "data"`) and reads strictly from the filesystem instead of importing canonical `DATA_DIR` from `railmon.topology.loader` with `importlib.resources` support.
  3. [`tests/test_packaging.py`](../../../../tests/test_packaging.py#L115-L149) & [`#L464-L473`](../../../../tests/test_packaging.py#L464-L473): asserts `"tui.data" = ["*.json"]` in `pyproject.toml`, checks `tui/data/<file>` on disk, and expects `tui/data/*.json` inside the built wheel.
  4. [`tests/test_tui_conflict_watchdog_geo.py`](../../../../tests/test_tui_conflict_watchdog_geo.py#L845): hardcodes `data_dir = Path(__file__).resolve().parent.parent / "tui" / "data"` in `TC-WDG-19`.

### Target Single-Source Asset Flow (Post P1-17 / H-3)

#### A. ASCII Diagram

```text
+------------------------------------------------------------------------------+
|  Single Canonical Packaged GIS Asset Store (Layer 2)                         |
|                                                                              |
|  railmon/topology/data/  (sole [tool.setuptools.package-data] GIS entry)     |
|    |-- stations.json         (15,712 B)                                      |
|    |-- tracks.json           (11,997 B)                                      |
|    |-- infrastructure.json   (13,658 B)                                      |
|    |-- speed_limits.json     ( 6,144 B)                                      |
+------------------------------------------------------------------------------+
                   ^                                        ^
                   | importlib.resources.files(             | importlib.resources
                   |   "railmon.topology.data")             | + DATA_DIR import
                   |                                        |
+---------------------------------------+   +----------------------------------+
|  Layer 2 Loaders                      |   |  Layer 4 Web Map Assets          |
|  - railmon/topology/loader.py         |   |  - railmon/http/web/assets.py    |
|    (load_stations, load_tracks,       |   |    (GeoAssetCache, DATA_DIR)     |
|     load_infrastructure, DATA_DIR)    |   +----------------------------------+
|  - railmon/safety/speed.py            |                   ^
|    (load_speed_limits,                |                   | re-exports
|     load_slow_orders)                 |   +----------------------------------+
+---------------------------------------+   |  Legacy Shim                     |
                   ^                        |  - server/assets.py              |
                   | re-exports             +----------------------------------+
+---------------------------------------+
|  Legacy Shims (zero tui/data/ files)  |
|  - tui/mock_engine.py (DATA_DIR,      |
|    DEFAULT_*_FILE, load_*)            |
|  - tui/geo.py                         |
+---------------------------------------+
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    CANON[("railmon/topology/data/*.json\n(Single Packaged Source of Truth)")]
    LOADER["railmon/topology/loader.py\n(importlib.resources + DATA_DIR)"]
    SPEED["railmon/safety/speed.py\n(load_speed_limits / load_slow_orders)"]
    WEB["railmon/http/web/assets.py\n(GeoAssetCache + imported DATA_DIR)"]
    MOCK_SHIM["tui/mock_engine.py\n(Legacy Shim -> DATA_DIR & load_*)"]
    SRV_SHIM["server/assets.py\n(Legacy Shim -> DATA_DIR & GeoAssetCache)"]
    WHEEL["dist/railmon-*.whl\n(Contains railmon/topology/data/*.json ONLY;\nzero tui/data/* entries)"]

    LOADER -->|"importlib.resources.files"| CANON
    SPEED -->|"via _read_topology_json"| LOADER
    WEB -->|"importlib.resources / DATA_DIR"| CANON
    MOCK_SHIM -.->|"re-exports"| LOADER
    MOCK_SHIM -.->|"re-exports"| SPEED
    SRV_SHIM -.->|"re-exports"| WEB
    CANON -->|"packaged by pyproject.toml"| WHEEL
```

---

## 2. Proposed Changes by Workstream

### Workstream A — Remove Duplicate `tui/data/` Assets & Wheel Packaging Entries
1. **Delete duplicate legacy GIS directory (`tui/data/`):**
   - Remove `tui/data/stations.json`, `tui/data/tracks.json`, `tui/data/infrastructure.json`, `tui/data/speed_limits.json`, and `tui/data/__init__.py` (eliminating the empty legacy package so no zombie `tui/data/` directory remains in the repository or wheel).
2. **[`pyproject.toml`](../../../../pyproject.toml):**
   - Remove `"tui.data"` from `[tool.setuptools] packages` (line 92).
   - Remove `"tui.data" = ["*.json"]` from `[tool.setuptools.package-data]` (line 100), leaving `"railmon.topology.data" = ["*.json"]` as the sole packaged GIS dataset declaration.

---

### Workstream B — Unify `GeoAssetCache` on Canonical `railmon.topology.loader` & Verify Shims
1. **[`railmon/http/web/assets.py`](../../../../railmon/http/web/assets.py):**
   - Replace the manual `Path(__file__).resolve().parent.parent.parent / "topology" / "data"` expression (line 14) with `from railmon.topology.loader import DATA_DIR` (Layer 4 -> Layer 2 dependency, strictly acyclic).
   - In `GeoAssetCache.get_asset_raw(asset_filename)`: when `self._data_dir == DATA_DIR`, attempt `importlib.resources.files("railmon.topology.data").joinpath(asset_filename).read_text(encoding="utf-8")` first, falling back to `self._data_dir / asset_filename` (while continuing to honor custom `data_dir` paths injected in unit tests).
2. **Legacy Shims ([`tui/mock_engine.py`](../../../../tui/mock_engine.py), [`server/assets.py`](../../../../server/assets.py)):**
   - Verify all re-exported path constants (`DATA_DIR`, `DEFAULT_STATIONS_FILE`, `DEFAULT_TRACKS_FILE`, `DEFAULT_INFRASTRUCTURE_FILE`, `DEFAULT_SPEED_LIMITS_FILE`) and loader functions (`load_stations`, `load_tracks`, `load_infrastructure`, `load_speed_limits`, `load_slow_orders`) resolve identically to `railmon/topology/data/` both in-tree and from an installed wheel.

---

### Workstream C — Update Packaging, Geometry & CI Smoke Gates
1. **[`tests/test_packaging.py`](../../../../tests/test_packaging.py):**
   - `TC-PKG-04` (`test_pyproject_toml_exists_and_configured`, lines 115–116): assert `"railmon.topology.data" = ["*.json"]` is present and assert `"tui.data"` is **not** present in `pyproject.toml`.
   - `TC-PKG-06` (`test_package_data_files_exist`, lines 138–149): assert all 4 canonical JSON files exist under `REPO_ROOT / "railmon" / "topology" / "data"` and assert `not (REPO_ROOT / "tui" / "data").exists()`.
   - `TC-PKG-15b` (`test_built_wheel_contains_all_modules_and_assets`, lines 464–524): keep the 4 `railmon/topology/data/*.json` entries in `expected_wheel_entries`, remove the 4 `tui/data/*.json` entries, and explicitly assert `[n for n in archive_names if n.startswith("tui/data/")] == []`.
2. **[`tests/test_tui_conflict_watchdog_geo.py`](../../../../tests/test_tui_conflict_watchdog_geo.py):**
   - `TC-WDG-19` (`test_tc_wdg_19_gis_polyline_alignment_and_terminal_ids`, line 845): import canonical `DATA_DIR` from `railmon.topology.loader` instead of hardcoding `Path(__file__).resolve().parent.parent / "tui" / "data"`.
3. **[`.github/workflows/ci.yml`](../../../../.github/workflows/ci.yml):**
   - In `static-governance`: add `python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict` as a permanent CI gate now that `DEDUP-01`, `DEDUP-02`, and `DEDUP-03` all reach `0`.
   - In `packaging-headless-smoke`: extend the isolated `--no-deps` wheel smoke check to verify `load_tracks()`, `load_infrastructure()`, `load_speed_limits()`, `load_slow_orders()`, and `GeoAssetCache().get_tracks_geojson()` from the installed wheel, and assert zero `tui/data/` entries exist in `dist/railmon-*.whl`.

---

### Workstream D — Documentation Sync
1. Update [`docs/architecture/architecture.md`](../../../architecture/architecture.md#L420) to reference canonical `railmon/topology/data/` (`stations.json`, `tracks.json`, `infrastructure.json`, `speed_limits.json`) instead of `tui/data/`.
2. Update [`docs/architecture/post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md) to mark `H-3` as **RESOLVED via `P1-17`** (`refactor_dedup_audit.py --strict` at `0` findings) upon completion.
3. Update [`docs/README.md`](../../../README.md) status badge for `P1-17` to `[COMPLETED]` upon completion.

---

## 3. Verification Matrix & Acceptance Criteria

| Check ID | Command / Test | Pass Criteria |
|---|---|---|
| `TC-H3-01` | `python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict` | **0 findings (`PASSED`)** — `0 DEDUP-01`, `0 DEDUP-02`, `0 DEDUP-03`. |
| `TC-H3-02` | `pytest tests/test_packaging.py tests/test_tui_conflict_watchdog_geo.py tests/test_server_assets.py tests/test_mock_engine.py tests/test_dedup_type_identity.py` | **100% pass** — wheel includes `railmon/topology/data/*.json`, excludes `tui/data/*`, and all GIS geometry/web-asset/shim checks pass. |
| `TC-H3-03` | Isolated wheel build (`python -m build --wheel`) + `--no-deps` install in temp venv outside repo root | `load_stations()`, `load_tracks()`, `load_infrastructure()`, `load_speed_limits()`, `load_slow_orders()`, `GeoAssetCache().get_tracks_geojson()`, and `tui.mock_engine.load_stations()` all return non-empty canonical datasets; `zipfile` inspection confirms zero `tui/data/*` members. |
| `TC-H3-04` | `python scripts/check_architecture.py --strict` | **0 violations** (confirms `railmon/http/web/assets.py -> railmon/topology/loader.py` respects 4-layer acyclicity). |
| `TC-H3-05` | `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict` | **0 errors, 0 warnings**. |
| `TC-H3-06` | Full `pytest` suite & `ruff check railmon scripts tests` | **100% pass**, 0 regressions. |

---

## 4. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `refactor(packaging,topology,http): consolidate GIS JSON assets into railmon/topology/data and remove tui/data duplicates (P1-17)` | Workstreams A & B (`tui/data/*` deleted, `pyproject.toml`, `railmon/http/web/assets.py`) |
| 2 | `test(packaging,ci,docs): enforce single-source GIS assets in wheel, CI dedup gate, and documentation (P1-17)` | Workstreams C & D (`tests/test_packaging.py`, `tests/test_tui_conflict_watchdog_geo.py`, `.github/workflows/ci.yml`, `docs/architecture/architecture.md`, `docs/architecture/post-refactoring-engineering-and-governance-review.md`, `docs/README.md`) |
