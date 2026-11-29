# Implementation Plan — P2-10 (M-3): CI & Static Governance Blind Spots

> **Status:** **COMPLETED** (2026-11-29)  
> **Reference Review:** [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md#L150-L160) (Section 2.2 — Finding `M-3`)  
> **Baseline Commits:** `1169419` (Phase 3 / `P2-6`), `53fea86` (C4 Architecture Models), `8d680ac` (`P2-7` `.agents/` Governance Sync), `2f5d33a` (`P1-15` / `H-1` Deduplication), `6edebf3` (`P1-16` / `H-2` `TUIViewState` Extraction), `5f4429d` (`P1-17` / `H-3` GIS Asset Consolidation), `d590cc3` (`P2-8` / `M-1` `TelemetryListener` Fault Isolation), and `64ef36b` (`P2-9` / `M-2` `HistoricalRepository` Composition Decomposition)  
> **Baseline Defect:** Despite passing `--strict` on `check_architecture.py`, `safety_ast_audit.py`, and `refactor_dedup_audit.py`, six CI and static-governance blind spots remain: (1) [`.github/workflows/ci.yml`](../../../../.github/workflows/ci.yml#L60-L61) only type-checks `railmon/domain` (`850` LOC = `2.2%` of `railmon/`'s `38,371` LOC across `75` files) and `scripts/check_architecture.py`, and `railmon/py.typed` (PEP 561) is missing; (2) `black --check` is omitted from CI and `flake8` vs `ruff` parity drifts across `requirements-dev.txt`, `ci.yml`, and `ci-quality-gate/SKILL.md`; (3) `pytest --cov=railmon` lacks a `--cov-fail-under` floor, GitHub Actions use mutable tags (`@v4`/`@v5`), CI installs floating packages (`pytest`, `pytest-cov`, `build`, `gtfs-realtime-bindings`), and `promtool` is downloaded via `curl` without SHA-256 verification; (4) [`scripts/check_architecture.py`](../../../../scripts/check_architecture.py) ignores relative imports (`node.level > 0`), checks cycles only at the subsystem level (missing intra-package module cycles), hardcodes `line=1` for `ARCH-04` undefined globals, and exceeds McCabe CC > 15 itself (`check_architecture` CC = 17); (5) `safety_ast_audit.py --advisory` still flags **41 functions** exceeding McCabe CC > 15 (concentrated in `renderer.py`, `app.py`, `mock_engine.py`, `cli/commands/`, `evaluator.py`, `conflicts.py`, `telemetry_store.py`) while `ruff` allows `max-complexity = 25`; and (6) all **36 legacy top-level shim files** (`train_tracker.py`, `railmon_http.py`, `railmon_watchdog.py`, `tui/`, `storage/`, `server/`, `exporter/`, `gtfs_rt/`) emit zero `DeprecationWarning`s ahead of `v1.0.0`.  
> **Target State:** Hardened [`scripts/check_architecture.py`](../../../../scripts/check_architecture.py) resolving relative imports, detecting intra-package runtime module cycles (excluding `if TYPE_CHECKING:` blocks), and reporting exact `ARCH-04` line numbers; PEP 561 `railmon/py.typed` packaged in the wheel and ratcheted `mypy --strict` CI coverage across Layer 2, `railmon/storage`, `railmon/alerts`, `railmon/http/base.py`, and `railmon/store/listeners.py`; `black --check --diff` + calibrated `--cov-fail-under` enforced in CI with local-to-CI linter parity; SHA-pinned GitHub Actions, pinned CI tool versions, and `sha256sum -c` verification for `promtool`; top CC >= 21 hotspots decomposed and `[tool.ruff.lint.mccabe] max-complexity` ratcheted from `25` to `20`; and explicit `DeprecationWarning` (`stacklevel=2`, naming canonical `railmon.*` imports and `v1.0.0` removal) on legacy top-level shims.  
> **Relevant Existing Standards:** [`supply-chain-and-ci-hygiene.md`](../../../../.agents/rules/supply-chain-and-ci-hygiene.md), [`typing-and-static-analysis.md`](../../../../.agents/rules/typing-and-static-analysis.md), [`code-style-and-formatting.md`](../../../../.agents/rules/code-style-and-formatting.md), [`api-stability-and-deprecation.md`](../../../../.agents/rules/api-stability-and-deprecation.md), [`misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md), [`architecture.md`](../../../../.agents/rules/architecture.md)

---

## 1. Goal & Empirical Baseline Audit

### 1.1 Baseline Governance Coverage & Blind-Spot Inventory

| Governance Dimension | Current Baseline (`64ef36b`) | Blind Spot / Gap | P2-10 Target State |
|---|---|---|---|
| **AST Architecture Gate** ([`scripts/check_architecture.py`](../../../../scripts/check_architecture.py)) | Checks absolute imports (`node.module` only), subsystem-level cycles, hardcoded `line=1` on `ARCH-04`; `check_architecture()` CC = 17 | Relative imports (`from . import x`, `from ..tui import y`) silently bypassed; intra-package runtime cycles undetected; inaccurate `ARCH-04` line numbers | Resolves `node.level > 0` imports; checks runtime intra-package module cycles (excluding `if TYPE_CHECKING:`); exact `ast.Name` load line numbers; `check_architecture()` CC <= 15 |
| **`mypy --strict` & PEP 561** ([`.github/workflows/ci.yml#L60-L61`](../../../../.github/workflows/ci.yml#L60-L61)) | Checks `railmon/domain` (`6` files, `850` LOC = `2.2%`) + `scripts/check_architecture.py`; `railmon/py.typed` absent | `97.8%` of `railmon/` (`69` files, `37,521` LOC) unchecked in CI; downstream type-checkers cannot consume `railmon` types | Ship `railmon/py.typed` in wheel; ratchet `mypy --strict` in CI to `railmon/domain`, `railmon/topology`, `railmon/safety`, `railmon/storage`, `railmon/alerts`, `railmon/http/base.py`, `railmon/store/listeners.py`, `scripts/check_architecture.py` (`>35%` of `railmon/`) |
| **Formatter & Linter Parity** ([`pyproject.toml`](../../../../pyproject.toml), [`ci.yml`](../../../../.github/workflows/ci.yml)) | `ruff check` & `bandit` run in CI; `black --check` missing; `flake8` listed in `requirements-dev.txt` & `ci-quality-gate` but not in CI | Unformatted code merges into `master`; local vs CI tool expectations diverge | Enforce `black --check --diff railmon scripts tests` in CI; align `ci-quality-gate/SKILL.md`, `requirements-dev.txt`, and `ci.yml` on single-source `ruff` + `black` + `mypy` + `bandit` |
| **Coverage Floor & Supply Chain** ([`ci.yml`](../../../../.github/workflows/ci.yml)) | `pytest --cov=railmon` has no `--cov-fail-under`; `actions/checkout@v4` & `actions/setup-python@v5` mutable tags; floating `pip install`; unverified `curl` of `promtool` | Silent coverage regression; mutable tag / compromised release tarball risk | Calibrated `--cov-fail-under` in `pyproject.toml` & CI; 40-char SHA-pinned GitHub Actions; pinned CI tool versions; `sha256sum -c` check on `promtool` tarball before extraction |
| **Complexity Hotspots** ([`safety_ast_audit.py`](../../../../.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py)) | **41** functions with CC > 15 (`14` functions with CC >= 21, max CC = 25); `ruff` `max-complexity = 25` | High-CC functions in `renderer.py`, `app.py`, `mock_engine.py`, `cli/commands/`, `evaluator.py`, `conflicts.py`, `telemetry_store.py` impede maintenance | Decompose all CC >= 21 hotspots into focused helpers; ratchet `[tool.ruff.lint.mccabe] max-complexity` from `25` to `20`; add advisory-count ratchet check |
| **Legacy Shims** (`36` files across `8` roots) | `train_tracker.py`, `railmon_http.py`, `railmon_watchdog.py`, `tui/`, `storage/`, `server/`, `exporter/`, `gtfs_rt/` emit zero warnings | Downstream importers receive no migration signal before `v1.0.0` removal | Emit `DeprecationWarning` (`stacklevel=2`) naming canonical `railmon.*` path & `v1.0.0` removal while preserving headless `tui/` PEP 562 laziness |

### 1.2 Hardened CI & Static Governance Pipeline Architecture

#### A. ASCII Diagram

```text
+----------------------------------------------------------------------------------+
|                    Railmon Hardened CI & Governance Pipeline                     |
|  All GitHub Actions pinned to 40-char SHAs | Pinned CI packages | Zero-dep wheel |
+----------------------------------------------------------------------------------+
        |                         |                         |
        v                         v                         v
+---------------------+  +-----------------------+  +------------------------------+
|  static-governance  |  |     test-matrix       |  |    protocol-golden-gates     |
|  (ubuntu-latest)    |  | (ubuntu + windows,    |  |    (ubuntu-latest)           |
|                     |  |  Python 3.10..3.12)   |  |                              |
| 1. check_arch --str |  | 1. pinned pytest      |  | 1. pinned gtfs-rt-bindings   |
|    + rel imports    |  | 2. unittest discover  |  |    protoc golden decode      |
|    + intra-pkg DAG  |  | 3. pytest --cov       |  | 2. curl promtool tarball     |
|    + exact ARCH-04  |  |    --cov-fail-under   |  |    + sha256sum -c VERIFY     |
| 2. safety_ast --str |  |                       |  |    + promtool check metrics  |
| 3. dedup_audit --str|  +-----------------------+  +------------------------------+
| 4. ruff (CC <= 20)  |              |
| 5. black --check    |              v
| 6. bandit -r        |  +---------------------------------------------------------+
| 7. mypy --strict    |  |  packaging-headless-smoke (ubuntu + windows)            |
|    (Tier-1 ratchet) |  |  - Isolated --no-deps venv outside repo                 |
| 8. pip-audit (dev)  |  |  - Assert railmon/py.typed + railmon/topology/data/*    |
+---------------------+  |  - Assert ZERO tui/data/* duplicates                    |
                         |  - Assert ZERO DeprecationWarnings on railmon.* imports |
                         +---------------------------------------------------------+
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    CI["GitHub Actions CI (SHA-Pinned Actions)"]
    SG["static-governance\ncheck_architecture + safety_ast + dedup_audit\nruff (CC<=20) + black --check + bandit\nmypy --strict (Tier 1) + pip-audit"]
    TM["test-matrix (Ubuntu + Windows, Py 3.10-3.12)\nPinned pytest + unittest + --cov-fail-under"]
    PK["packaging-headless-smoke (Ubuntu + Windows)\nIsolated --no-deps wheel\nVerify py.typed + canonical GIS JSON + headless imports"]
    PG["protocol-golden-gates (Ubuntu)\nPinned gtfs-realtime-bindings (protoc)\npromtool tarball -> sha256sum -c -> check metrics"]
    SHIM["Legacy Shims (36 files)\nDeprecationWarning (stacklevel=2) -> railmon.* (v1.0.0)"]

    CI --> SG
    CI --> TM
    CI --> PK
    CI --> PG
    SG -.->|"enforces ARCH-02 no shim imports"| SHIM
```

---

## 2. Proposed Changes by Workstream

### Workstream A — Harden `scripts/check_architecture.py` AST Verifier

1. **Resolve relative imports (`node.level > 0`) in [`scripts/check_architecture.py`](../../../../scripts/check_architecture.py#L142-L151):**
   - Replace `_extract_imports(tree)` with `_extract_imports(tree: ast.AST, current_module: str, is_package: bool) -> List[Tuple[int, str, bool]]` returning `(lineno, resolved_module, is_type_checking)`.
   - Compute the enclosing package path (`current_module` if `is_package` else parent of `current_module`). For `ast.ImportFrom` with `node.level > 0`:
     - Walk up `node.level - 1` package segments; if `node.module` is present, join `base + [node.module]`.
     - If `node.module is None` (e.g., `from .. import tui` or `from . import db`), resolve each `alias.name` as `base + [alias.name]` so sibling/parent submodule imports cannot bypass `ARCH-02` or `ARCH-01`.
   - Track `if TYPE_CHECKING:` (and `if typing.TYPE_CHECKING:`) subtrees explicitly during an iterative AST traversal so every extracted import carries `is_type_checking: bool`.
2. **Intra-package runtime module cycle detection (`ARCH-01`):**
   - In addition to `subsystem_graph`, build `module_graph: Dict[str, Set[str]]` across all `railmon/` modules using only **runtime** imports (`not is_type_checking`).
   - Exclude self-edges (`target == mod_name`) and package-level `__init__` -> submodule re-export edges when `target.startswith(f"{mod_name}.")` only if the submodule does not import back into the package `__init__` (genuine `pkg.__init__ -> pkg.sub -> pkg.__init__` cycles remain flagged; PEP 484 `if TYPE_CHECKING:` edges such as [`railmon/http/web/handler.py#L21-L22`](../../../../railmon/http/web/handler.py#L21-L22) are cleanly excluded from runtime cycle checks while still subject to `ARCH-02` layer checks).
   - Run iterative `_find_import_cycles(module_graph)` and emit `ARCH-01` violations for any intra-package module cycle (`Circular module dependency detected: a -> b -> a`).
3. **Exact line numbers for `ARCH-04` (`_check_undefined_globals`):**
   - Pass the parsed `tree: ast.AST` into `_check_undefined_globals(src: str, filepath: str, tree: ast.AST)`.
   - Pre-scan `tree` once to map each `ast.Name` with `isinstance(node.ctx, ast.Load)` to its earliest `node.lineno` (`first_load_line.setdefault(node.id, node.lineno)`).
   - Report `line=first_load_line.get(name, 1)` instead of hardcoded `line=1`.
4. **Reduce self-complexity of `check_architecture()`:**
   - Extract `_check_file_imports(...)` and `_check_monkey_patching(...)` helpers so `check_architecture()` drops from CC = 17 to CC <= 12 (zero `PY-MISRA-08` advisory warnings in `scripts/check_architecture.py`).

---

### Workstream B — PEP 561 `py.typed` & Incremental `mypy --strict` CI Ratchet

1. **Add PEP 561 marker [`railmon/py.typed`](../../../../railmon/py.typed):**
   - Create empty `railmon/py.typed`.
   - Update [`pyproject.toml`](../../../../pyproject.toml#L97-L98):
     ```toml
     [tool.setuptools.package-data]
     "railmon" = ["py.typed"]
     "railmon.topology.data" = ["*.json"]
     ```
   - Update the wheel inspection assertion in [`.github/workflows/ci.yml#L89`](../../../../.github/workflows/ci.yml#L89) to also assert `'railmon/py.typed' in names`.
2. **Tier-1 `mypy --strict` ratchet across Layer 2 & clean Layer 3 subsystems:**
   - Verify and fix any strict typing issues across:
     - `railmon/domain` (`6` files, `850` LOC — already in CI)
     - `railmon/topology` (`7` files, `2,070` LOC)
     - `railmon/safety` (`4` files, `2,048` LOC)
     - `railmon/http/base.py` (`1` file — pure stdlib leaf)
     - `railmon/storage` (`11` files, `5,703` LOC — `5` repository modules already strict-clean from `P2-9`; close remaining `6` modules: `__init__.py`, `db.py`, `filter.py`, `models.py`, `recorder.py`, `schema.py`)
     - `railmon/store/listeners.py` (`1` file — strict-clean from `P2-8`)
     - `railmon/alerts` (`3` files, `1,234` LOC)
     - `scripts/check_architecture.py` (`1` file — already in CI)
   - Update [`.github/workflows/ci.yml#L60-L61`](../../../../.github/workflows/ci.yml#L60-L61) to run `mypy --strict` on the full Tier-1 target list (raising CI strict-typed coverage from `2.2%` to **`~35%`** of `railmon/`).
   - Audit all `# type: ignore` comments across `railmon/` to confirm zero bare `# type: ignore` exist (every suppression must specify `[error-code]` per [`typing-and-static-analysis.md`](../../../../.agents/rules/typing-and-static-analysis.md#L14-L19)).
   - Document remaining Tier-2 subsystems (`railmon/store/telemetry_store.py`, `railmon/ingestion`, `railmon/http/{web,metrics,gtfs_rt}`, `railmon/tui`, `railmon/cli`) as the next ratchet milestone via `.agents/skills/typing-ratchet-validator/SKILL.md`.

---

### Workstream C — Formatter/Linter Parity & Coverage Floor in CI

1. **Enforce `black --check --diff` in CI:**
   - Run `black railmon scripts tests` locally in a dedicated style-only commit (if any files require formatting under `line-length = 100`, `target-version = ["py310"]`).
   - Add a `Black Format Check` step (`black --check --diff railmon scripts tests`) to `static-governance` in [`.github/workflows/ci.yml`](../../../../.github/workflows/ci.yml#L56-L61).
2. **Resolve `flake8` vs `ruff` parity:**
   - Standardize on `ruff` (which already enforces `E`, `W`, `F`, `B` bugbear, `BLE`, `C90`, `S`, `RET`, `SIM`, `PIE`, `PLC`, `PLE`, `PLW`, `RUF` from `pyproject.toml`) + `black` + `mypy` + `bandit` as the canonical linter stack, removing redundant `flake8` / `flake8-bugbear` drift from [`requirements-dev.txt`](../../../../requirements-dev.txt), [`pyproject.toml`](../../../../pyproject.toml#L51-L52), and [`.agents/skills/ci-quality-gate/SKILL.md`](../../../../.agents/skills/ci-quality-gate/SKILL.md) (or alternatively add an explicit `flake8` step in `ci.yml` if retaining `flake8` is preferred — single-stack `ruff` + `black` is recommended per [`code-style-and-formatting.md`](../../../../.agents/rules/code-style-and-formatting.md#L19-L24)).
3. **Calibrate and enforce `--cov-fail-under`:**
   - Measure baseline `pytest --cov=railmon` percentage on `ubuntu-latest` (and `windows-latest`), then set `[tool.coverage.report] fail_under = <baseline - 2>` (minimum `75` if baseline >= `77%`) in [`pyproject.toml`](../../../../pyproject.toml#L161-L169) and pass `--cov-fail-under=<floor>` in [`.github/workflows/ci.yml#L36`](../../../../.github/workflows/ci.yml#L36).

---

### Workstream D — CI Supply-Chain Hardening ([`.github/workflows/ci.yml`](../../../../.github/workflows/ci.yml))

1. **Pin all GitHub Actions to 40-character commit SHAs:**
   - Replace every `actions/checkout@v4` and `actions/setup-python@v5` across all 5 jobs in `.github/workflows/ci.yml` with immutable commit SHAs plus inline version comments (e.g., `actions/checkout@<40-char-sha> # v4.2.2`, `actions/setup-python@<40-char-sha> # v5.x.x`), verified against the official GitHub releases at implementation time.
2. **Pin CI tool installations:**
   - Replace floating installs in `.github/workflows/ci.yml`:
     - Line 30: pin `pytest` and `pytest-cov` (and `windows-curses` on Windows) to bounded/exact versions consistent with `requirements-dev.txt`.
     - Line 77: pin `build` version (e.g., `build==1.2.2.post1` or via a pinned `requirements-ci.txt`).
     - Line 105: pin `gtfs-realtime-bindings` (and `protobuf` upper bound if needed) for deterministic `protoc` golden decoding.
   - Tighten version ranges in [`requirements-dev.txt`](../../../../requirements-dev.txt) (or add `requirements-ci.txt` for reproducible CI installs) and add `pip-audit -r requirements-dev.txt` to `static-governance` (non-blocking or blocking once verified clean) per [`supply-chain-and-ci-hygiene.md`](../../../../.agents/rules/supply-chain-and-ci-hygiene.md#L15).
3. **SHA-256 verification for Prometheus `promtool`:**
   - In `protocol-golden-gates` ([`.github/workflows/ci.yml#L110-L113`](../../../../.github/workflows/ci.yml#L110-L113)), pin the official `sha256sums.txt` digest for `prometheus-2.55.1.linux-amd64.tar.gz` and verify before extraction:
     ```bash
     PROM_VER="2.55.1"
     PROM_SHA256="<official-release-sha256-for-prometheus-2.55.1.linux-amd64.tar.gz>"
     curl -fsSL "https://github.com/prometheus/prometheus/releases/download/v${PROM_VER}/prometheus-${PROM_VER}.linux-amd64.tar.gz" -o /tmp/prom.tar.gz
     echo "${PROM_SHA256}  /tmp/prom.tar.gz" | sha256sum -c -
     tar -xzf /tmp/prom.tar.gz -C /tmp "prometheus-${PROM_VER}.linux-amd64/promtool"
     ```

---

### Workstream E — Complexity Hotspot Decomposition & McCabe Ratchet

1. **Decompose top CC >= 21 hotspots (`14` functions in baseline `safety_ast_audit.py --advisory`):**
   - [`railmon/tui/renderer.py`](../../../../railmon/tui/renderer.py): `render_inspector` (CC=25), `render_roster` (CC=24), `compute_station_board_entries` (CC=23), `render_station_inspector` (CC=23), `render_all` (CC=23).
   - [`railmon/tui/app.py`](../../../../railmon/tui/app.py): `_handle_normal_input` (CC=24), `run_loop` (CC=23).
   - [`railmon/tui/mock_engine.py`](../../../../railmon/tui/mock_engine.py): `generate_mock_train_schedule` (CC=23).
   - [`railmon/cli/commands/daemons.py`](../../../../railmon/cli/commands/daemons.py): `run_serve_mode` (CC=24); [`railmon/cli/commands/schedules.py`](../../../../railmon/cli/commands/schedules.py): `run_watch_mode` (CC=24); [`railmon/cli/commands/core.py`](../../../../railmon/cli/commands/core.py): `run_history_mode` (CC=23).
   - [`railmon/alerts/evaluator.py`](../../../../railmon/alerts/evaluator.py): `WatchdogEvaluator.evaluate_position` (CC=24).
   - [`railmon/safety/conflicts.py`](../../../../railmon/safety/conflicts.py): `evaluate_train_conflicts` (CC=22).
   - [`railmon/store/telemetry_store.py`](../../../../railmon/store/telemetry_store.py): `TelemetryStore.prune_stale_trains` (CC=21).
   - [`railmon/safety/sensor_health.py`](../../../../railmon/safety/sensor_health.py): `evaluate_sensor_health` (CC=21).
   - Extract cohesive, well-named private helpers (all <= 30 chars per `PY-MISRA-05` and strictly typed) to bring every function in `railmon/` to **CC <= 20**.
2. **Ratchet McCabe ceiling in [`pyproject.toml`](../../../../pyproject.toml#L147-L148):**
   - Lower `[tool.ruff.lint.mccabe] max-complexity` from `25` to **`20`** so CI (`ruff check railmon scripts tests`) permanently prevents regression above CC = 20.
   - Add an optional `--max-advisory <N>` flag to [`safety_ast_audit.py`](../../../../.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py) so CI can ratchet the remaining CC 16–20 advisory count downward over time.

---

### Workstream F — Legacy Top-Level Shim `DeprecationWarning` Migration Signal

1. **Add a tiny zero-dependency deprecation helper in [`railmon/domain/_deprecation.py`](../../../../railmon/domain/_deprecation.py) (or inline `warnings.warn`):**
   - Helper `warn_legacy_shim(legacy_name: str, canonical_name: str, removal_version: str = "1.0.0") -> None` emitting:
     ```python
     warnings.warn(
         f"Importing '{legacy_name}' is deprecated and will be removed in railmon v{removal_version}; "
         f"import from '{canonical_name}' instead.",
         DeprecationWarning,
         stacklevel=3,  # or stacklevel=2 when called directly at module top level
     )
     ```
2. **Wire deprecation warnings into all 8 legacy shim entrypoints (36 files):**
   - Root modules: [`train_tracker.py`](../../../../train_tracker.py) -> `railmon.cli` / `railmon.domain`, [`railmon_http.py`](../../../../railmon_http.py) -> `railmon.http.base`, [`railmon_watchdog.py`](../../../../railmon_watchdog.py) -> `railmon.alerts`.
   - Legacy package `__init__.py` & submodules:
     - `tui/` -> `railmon.tui` (preserving PEP 562 `__getattr__` lazy loading in [`tui/__init__.py`](../../../../tui/__init__.py) so importing `tui.state` or `tui.geo` never imports `curses`).
     - `storage/` -> `railmon.storage`
     - `server/` -> `railmon.http.web`
     - `exporter/` -> `railmon.http.metrics`
     - `gtfs_rt/` -> `railmon.http.gtfs_rt`
   - Ensure `python -m railmon` / `bin/railmon` and all canonical `railmon.*` imports emit **zero** `DeprecationWarning`s.

---

### Workstream G — Tests & Documentation Sync

1. **Extend [`tests/test_architecture_layers.py`](../../../../tests/test_architecture_layers.py) (and add `tests/test_governance_gates.py` if needed):**
   - `TC-M3-01`: Unit tests on synthetic temp packages verifying `check_architecture.py` catches relative-import layer violations (`from ..tui import renderer`, `from .. import tui`) and intra-package runtime module cycles (`a.py <-> b.py`), while permitting `if TYPE_CHECKING:` back-references (`handler.py -> daemon.py`).
   - `TC-M3-02`: Unit test verifying `ARCH-04` reports the exact non-`1` line number of an undefined global reference.
   - `TC-M3-03`: Packaging test verifying `railmon/py.typed` exists and is declared in `pyproject.toml` `[tool.setuptools.package-data]`.
   - `TC-M3-04`: Static CI workflow test parsing `.github/workflows/ci.yml` to verify all `uses:` entries use 40-char commit SHAs, `promtool` uses `sha256sum -c`, `black --check` and `--cov-fail-under` are present, and `mypy --strict` covers all Tier-1 subsystems.
   - `TC-M3-05`: Verify `[tool.ruff.lint.mccabe] max-complexity <= 20` in `pyproject.toml` and `safety_ast_audit.py --strict` passes with `0` errors.
   - `TC-M3-06`: Verify each top-level legacy shim (`train_tracker`, `railmon_http`, `railmon_watchdog`, `tui`, `storage`, `server`, `exporter`, `gtfs_rt`) emits `DeprecationWarning` naming its canonical `railmon.*` replacement and `v1.0.0`, while importing `railmon.*` emits zero `DeprecationWarning`s.
2. **Documentation updates:**
   - Update [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md) to link Finding `M-3` to `P2-10` (initially `PLANNED`, then `RESOLVED` upon completion).
   - Update [`docs/README.md`](../../../README.md) with the `P2-10` entry in the P2 table.
   - Sync [`.agents/skills/ci-quality-gate/SKILL.md`](../../../../.agents/skills/ci-quality-gate/SKILL.md) with the finalized `ci.yml` gates.

---

## 3. Verification Matrix & Acceptance Criteria

| Check ID | Command / Test | Pass Criteria |
|---|---|---|
| `TC-M3-01` | `pytest tests/test_architecture_layers.py -k "tc_m3_01"` | `check_architecture.py` detects relative-import layer violations (`node.level > 0`) and intra-package runtime module cycles while allowing `if TYPE_CHECKING:` edges. |
| `TC-M3-02` | `pytest tests/test_architecture_layers.py -k "tc_m3_02"` | `ARCH-04` reports exact `ast.Name` load line numbers rather than hardcoded `line=1`. |
| `TC-M3-03` | `pytest tests/test_architecture_layers.py -k "tc_m3_03"` + wheel build smoke | `railmon/py.typed` exists, is declared in `pyproject.toml`, and is present inside `dist/railmon-*.whl`. |
| `TC-M3-04` | `pytest tests/test_architecture_layers.py -k "tc_m3_04"` | `.github/workflows/ci.yml` has 40-char SHA-pinned actions, `sha256sum -c` for `promtool`, `black --check`, `--cov-fail-under`, and Tier-1 `mypy --strict`. |
| `TC-M3-05` | `mypy --strict railmon/domain railmon/topology railmon/safety railmon/storage railmon/alerts railmon/http/base.py railmon/store/listeners.py scripts/check_architecture.py` | **0 errors** across all Tier-1 strict-typed modules (`>35%` of `railmon/`) and zero bare `# type: ignore`. |
| `TC-M3-06` | `ruff check railmon scripts tests`, `black --check --diff railmon scripts tests`, `bandit -r railmon -c pyproject.toml`, `python scripts/check_architecture.py --strict`, `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict`, `python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict` | **0 violations** across all static gates with `max-complexity = 20` and zero CC > 20 functions in `railmon/`. |
| `TC-M3-07` | `pytest tests/test_architecture_layers.py -k "tc_m3_06"` + full `pytest --cov=railmon --cov-fail-under=<floor>` | Every legacy top-level shim emits `DeprecationWarning` naming its canonical `railmon.*` replacement and `v1.0.0`; `railmon.*` imports emit zero warnings; full test suite passes above coverage floor. |

---

## 4. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `feat(governance): harden check_architecture.py for relative imports, intra-package cycles, and exact ARCH-04 lines (P2-10)` | Workstream A (`scripts/check_architecture.py`, `tests/test_architecture_layers.py`) |
| 2 | `feat(typing): add PEP 561 py.typed and ratchet mypy --strict across Layer 2, storage, and alerts (P2-10)` | Workstream B (`railmon/py.typed`, `pyproject.toml`, `railmon/topology/`, `railmon/safety/`, `railmon/storage/`, `railmon/alerts/`, `railmon/http/base.py`) |
| 3 | `style: apply black formatting across railmon, scripts, and tests (P2-10)` | Workstream C (mechanical `black` formatting-only commit for clean diffs) |
| 4 | `refactor(complexity): decompose CC > 20 hotspots and ratchet ruff max-complexity to 20 (P2-10)` | Workstream E (`railmon/tui/`, `railmon/cli/commands/`, `railmon/alerts/evaluator.py`, `railmon/safety/`, `railmon/store/telemetry_store.py`, `pyproject.toml`, `safety_ast_audit.py`) |
| 5 | `feat(deprecations): emit DeprecationWarning on legacy top-level shims ahead of v1.0.0 (P2-10)` | Workstream F (`railmon/domain/_deprecation.py`, `train_tracker.py`, `railmon_http.py`, `railmon_watchdog.py`, `tui/`, `storage/`, `server/`, `exporter/`, `gtfs_rt/`) |
| 6 | `ci(security,governance): pin action SHAs, verify promtool SHA-256, enforce black/mypy/coverage floor (P2-10)` | Workstreams C & D (`.github/workflows/ci.yml`, `requirements-dev.txt`, `pyproject.toml`, `.agents/skills/ci-quality-gate/SKILL.md`) |
| 7 | `test(governance): add M-3 AST, CI policy, py.typed, and shim deprecation regression tests (P2-10)` | Workstream G (`tests/test_architecture_layers.py`) |
| 8 | `docs(architecture,plans): mark M-3 / P2-10 CI & static governance hardening as resolved` | Workstream G (`docs/plans/fixes/p2/p2-10-m3-ci-and-static-governance-blind-spots-plan.md`, `docs/architecture/post-refactoring-engineering-and-governance-review.md`, `docs/README.md`) |
