# Implementation Plan — P2-7: `.agents/` Governance Sync & Python Engineering Standards Expansion

> **Status:** **COMPLETED** (2026-11-28 — `7` rules & `11` skills synced, `6` new Python rules & `5` new Python skills added, `TC-GOV-01`–`TC-GOV-05` passed)  
> **Reference Review:** [`../../../architecture/post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md) (Section 3 — Audit of `.agents/rules/` and `.agents/skills/`)  
> **Baseline Commits:** `1169419` (Phase 3 Architectural Decomposition & CI Gates / `P2-6`) and `53fea86` (C4 Architecture Models)  
> **Target Scope:** All stale files in `.agents/rules/` (`7` files) and `.agents/skills/` (`11` files), `6` new Python engineering rules, `5` new Python engineering skills (+ `1` zero-dependency AST dedup/dead-code audit script), and [`../../../README.md`](../../../README.md)  
> **Relevant Existing Standards:** [`../../../../.agents/rules/architecture.md`](../../../../.agents/rules/architecture.md), [`../../../../.agents/rules/markdown-relative-paths.md`](../../../../.agents/rules/markdown-relative-paths.md), [`../../../../.agents/rules/diagrams-and-visual-documentation.md`](../../../../.agents/rules/diagrams-and-visual-documentation.md), [`../../../../.agents/rules/misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md)

---

## 1. Executive Summary & Governance Target State

Following the Phase 3 decomposition (`1169419`), `railmon` now lives under the strict 4-layer acyclic `railmon/` package hierarchy with `bin/railmon`, `python -m railmon`, and `railmon/domain/_version.py` as canonical entrypoints. However, an audit of `.agents/` found:
- **6 of 19 rules** and **11 of 11 skills** still reference pre-refactor monolithic paths (`train_tracker.py`, `storage/`, `tui/`, `./railmon`, `setup.py`, `--config-file .editorconfig`).
- **6 standard Python engineering rules** and **5 automated Python skills** found in mature Python repositories (CPython, Pydantic, FastAPI, Django, SQLAlchemy, Ruff) are missing from `.agents/`.

This plan synchronizes every existing rule and skill to the `railmon/` + `bin/railmon` layout and expands `.agents/` from **19 rules / 11 skills** to **25 rules / 16 skills** with automated verification gates.

### Governance Architecture Overview

#### A. ASCII Diagram

```text
+------------------------------------------------------------------------------+
|                  .agents/ Governance Suite (Post P2-7)                       |
+------------------------------------------------------------------------------+
|  Workstream A: Sync Existing Rules (7) & Skills (11)                         |
|    - Replace legacy train_tracker.py / storage/ / tui/ / ./railmon /         |
|      setup.py / .editorconfig refs -> railmon/*, bin/railmon, pyproject.toml |
+------------------------------------------------------------------------------+
|  Workstream B: Add 6 New Python Engineering Rules (.agents/rules/)           |
|    1. exceptions-and-error-handling.md    4. code-style-and-formatting.md    |
|    2. typing-and-static-analysis.md       5. cross-platform-and-io-hygiene.md|
|    3. api-stability-and-deprecation.md    6. supply-chain-and-ci-hygiene.md  |
+------------------------------------------------------------------------------+
|  Workstream C: Add 5 New Python Skills (.agents/skills/)                     |
|    1. refactor-and-dedup-auditor (+ scripts/refactor_dedup_audit.py)         |
|    2. typing-ratchet-validator            4. supply-chain-and-ci-auditor     |
|    3. test-hygiene-and-flakiness-profiler 5. release-and-changelog-preparer  |
+------------------------------------------------------------------------------+
|  Workstream D: Cross-Check, Self-Audit & CI Relative-Path Verification       |
|    - Zero stale legacy path targets in .agents/                              |
|    - Zero file:// or absolute paths; all relative links resolve cleanly      |
|    - safety_ast_audit.py --strict passes on new helper script                |
+------------------------------------------------------------------------------+
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    A["Workstream A: Sync 7 Rules & 11 Skills to railmon/ & bin/railmon"]
    B["Workstream B: Author 6 Missing Python Rules (.agents/rules/)"]
    C["Workstream C: Author 5 Missing Python Skills (.agents/skills/)"]
    S["Helper Script: scripts/refactor_dedup_audit.py (Zero-Dep AST)"]
    D["Workstream D: Verification Gate (Relative Links + Stale Scan + AST Audit)"]

    A --> D
    B --> C
    C --> S
    S --> D
```

---

## 2. Workstream A — Sync Stale Existing `.agents/rules/` & `.agents/skills/`

### A.1 Rules to Update (`7` files)

| File | Current Stale References | Required Canonical Update |
|---|---|---|
| [`../../../../.agents/rules/release-and-versioning.md`](../../../../.agents/rules/release-and-versioning.md) | `train_tracker.py` (`__version__`), `setup.py`, `storage/schema.py` | Point single-source `__version__` to `railmon/domain/_version.py` (`pyproject.toml` dynamic attr); remove `setup.py`; update migration path to `railmon/storage/schema.py`. |
| [`../../../../.agents/rules/misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md) | Targets `train_tracker.py`, `storage/`, `tui/` and broken legacy line anchors (`L427-L484`, `L617-L787`, etc.) | Target `railmon/`, `scripts/`, and `tests/`; update symbol links to `railmon/domain/models.py` (`TrainPosition.from_dict`), `railmon/domain/enums.py`, `railmon/ingestion/client.py`, `railmon/ingestion/workers.py`, `railmon/storage/recorder.py`, `railmon/storage/filter.py`, `railmon/topology/geometry.py`, `railmon/store/telemetry_store.py`, `railmon/tui/app.py`. |
| [`../../../../.agents/rules/logging-and-observability.md`](../../../../.agents/rules/logging-and-observability.md) | `train_tracker.py`, `storage/`, `tui/` | Update core module list to `railmon/` (`railmon/domain/`, `railmon/topology/`, `railmon/safety/`, `railmon/store/`, `railmon/storage/`, `railmon/ingestion/`, `railmon/alerts/`, `railmon/http/`, `railmon/tui/`), noting CLI stdout is restricted to `railmon/cli/`. |
| [`../../../../.agents/rules/security-and-data-protection.md`](../../../../.agents/rules/security-and-data-protection.md) | `storage/` | Update to `railmon/storage/` (and note `railmon/http/base.py` host/CORS/Slowloris hardening and `railmon/alerts/dispatchers.py` SSRF/subprocess safety). |
| [`../../../../.agents/rules/diagrams-and-visual-documentation.md`](../../../../.agents/rules/diagrams-and-visual-documentation.md) | Example paths `train_tracker.py`, `storage/db.py`, `storage/repository.py` | Update examples to canonical `railmon/cli/main.py`, `railmon/storage/db.py`, `railmon/storage/repository.py`. |
| [`../../../../.agents/rules/markdown-relative-paths.md`](../../../../.agents/rules/markdown-relative-paths.md) | Example paths `train_tracker.py`, `storage/db.py` | Update examples to canonical `railmon/ingestion/client.py`, `railmon/storage/db.py`. |
| [`../../../../.agents/rules/verification-checklist.md`](../../../../.agents/rules/verification-checklist.md) | Missing references to `check_architecture.py --strict`, `safety_ast_audit.py --strict`, and new Python rules | Add architectural boundary gate, static safety AST gate, `mypy --strict`, `ruff`, and cross-platform UTF-8/exception checks. |

### A.2 Skills to Update (`11` files)

| Skill File | Current Stale References | Required Canonical Update |
|---|---|---|
| [`ci-quality-gate/SKILL.md`](../../../../.agents/skills/ci-quality-gate/SKILL.md) | `mypy --config-file .editorconfig train_tracker.py storage/ tui/ tests/`, `flake8`/`black` on legacy dirs | Align with `pyproject.toml` and `.github/workflows/ci.yml`: run `scripts/check_architecture.py --strict`, `safety_ast_audit.py --strict`, `pytest --cov=railmon`, `ruff check railmon scripts tests`, `mypy --strict railmon/domain scripts/check_architecture.py` (plus ratchet target), `black --check railmon scripts tests`, and `bandit -r railmon -c pyproject.toml`. |
| [`package-distribution-validator/SKILL.md`](../../../../.agents/skills/package-distribution-validator/SKILL.md) | `./railmon`, `setup.py`, `train_tracker.py --help` | Update to `bin/railmon`, `railmon.bat`, `python -m railmon --help`, `python -m build --wheel`, and isolated `--no-deps` headless wheel smoke verification (matching `ci.yml` `packaging-headless-smoke`). |
| [`security-audit/SKILL.md`](../../../../.agents/skills/security-audit/SKILL.md) | `bandit`/`grep` on `train_tracker.py storage/ tui/`, `storage/cli_formatters.py` | Target `railmon/` and `scripts/` with `-c pyproject.toml`; reference `railmon/storage/exporters.py`, `railmon/http/base.py`, `railmon/alerts/dispatchers.py`, and `railmon/ingestion/cab_launcher.py`. |
| [`static-safety-analyzer/SKILL.md`](../../../../.agents/skills/static-safety-analyzer/SKILL.md) | Legacy top-level package lists in prose and `mypy`/`ruff`/`flake8`/`bandit` commands | Make `railmon/`, `scripts/`, and `tests/` primary targets (mentioning legacy root shims only as v0.x compatibility wrappers). |
| [`database-backup-and-migration-validator/SKILL.md`](../../../../.agents/skills/database-backup-and-migration-validator/SKILL.md) | `storage/schema.py`, `from storage.db import Database` | Update to `railmon/storage/schema.py` and `from railmon.storage.db import Database`. |
| [`memory-leak-profiler/SKILL.md`](../../../../.agents/skills/memory-leak-profiler/SKILL.md) | `storage/recorder.py`, `tui/state.py` | Update to `railmon/storage/recorder.py` and `railmon/store/telemetry_store.py`. |
| [`storage-benchmark-gate/SKILL.md`](../../../../.agents/skills/storage-benchmark-gate/SKILL.md) | `storage/schema.py`, `storage/recorder.py`, `storage/filter.py` | Update to `railmon/storage/schema.py`, `railmon/storage/recorder.py`, `railmon/storage/filter.py`. |
| [`stream-resilience-tester/SKILL.md`](../../../../.agents/skills/stream-resilience-tester/SKILL.md) | `train_tracker.py` | Update to `railmon/ingestion/client.py` and `railmon/ingestion/workers.py`. |
| [`tui-compatibility-tester/SKILL.md`](../../../../.agents/skills/tui-compatibility-tester/SKILL.md) | `tui/renderer.py`, `tui/app.py`, `tui/geo.py` | Update to `railmon/tui/renderer.py`, `railmon/tui/app.py`, `railmon/tui/canvas.py`, and `railmon/topology/geometry.py`. |
| [`diagrams-and-documentation/SKILL.md`](../../../../.agents/skills/diagrams-and-documentation/SKILL.md) | Example paths `train_tracker.py`, `storage/db.py` | Update examples to `railmon/cli/main.py` and `railmon/storage/db.py`. |
| [`markdown-relative-paths/SKILL.md`](../../../../.agents/skills/markdown-relative-paths/SKILL.md) | Example paths `train_tracker.py`, `storage/db.py`, `storage/recorder.py` | Update examples to `railmon/ingestion/client.py`, `railmon/storage/db.py`, `railmon/storage/recorder.py`. |

---

## 3. Workstream B — Author 6 New Python Engineering Rules (`.agents/rules/`)

Each new rule will follow the concise, enforceable structure of existing `.agents/rules/*.md` files (numbered sections, concrete `Do` / `Don't` examples, and verification commands):

1. **`.agents/rules/exceptions-and-error-handling.md`**
   - Define a cohesive project exception hierarchy (`RailmonError` base with domain, validation, ingestion/network, storage, and configuration subclasses).
   - Mandate explicit exception chaining (`raise DomainError(...) from exc` or `from None`) so root causes are never lost.
   - Restrict raw traceback printing to `--debug`/`--verbose`; CLI boundaries in `railmon/cli/` must emit concise stderr diagnostics and return standardized POSIX exit codes (`0` OK, `1` runtime error, `2` CLI usage error, `130` `SIGINT`).
   - Require observer/bus boundaries (`TelemetryListener`) to explicitly account for non-`OSError` library exceptions (e.g., `sqlite3.Error`).

2. **`.agents/rules/typing-and-static-analysis.md`**
   - Prefer `typing.Protocol` + composition over untyped multiple-inheritance mixins.
   - Use `Final`, `Literal`, `TypedDict`, `TypeGuard`, and `Mapping`/`Sequence` (covariant read-only parameter types) over concrete `Dict`/`List` where inputs are not mutated.
   - Prohibit bare `# type: ignore` — every suppression must specify an error code (`# type: ignore[arg-type]`) and a brief justification.
   - Require PEP 561 `railmon/py.typed` marker for typed package distribution and enforce an incremental `mypy --strict` ratchet across all `railmon/` packages.

3. **`.agents/rules/api-stability-and-deprecation.md`**
   - Require explicit `__all__` in public package `__init__.py` modules and document PEP 562 lazy exports (`railmon/tui/__init__.py`).
   - Treat single-underscore (`_helper`) names as private internals not imported across layer boundaries.
   - Require legacy compatibility shims (`train_tracker.py`, `tui/`, `storage/`, `server/`, `exporter/`, `gtfs_rt/`, `railmon_http.py`, `railmon_watchdog.py`) to follow a clear deprecation policy (`warnings.warn(..., DeprecationWarning, stacklevel=2)` when sunsetting for `v1.0.0`) and never duplicate business logic or packaged data assets.

4. **`.agents/rules/code-style-and-formatting.md`**
   - Establish `pyproject.toml` as the single source of truth for `black` (line length 100, `py310`), `ruff` (`E`, `W`, `F`, `I` import sorting, `UP` pyupgrade, `B`, `BLE`, `C90`, `S`, `RET`, `SIM`, `PIE`, `PL`, `RUF`), and `mypy`.
   - Standardize import grouping (stdlib -> third-party -> `railmon.*`) and ban mid-file imports (`E402`) except documented lazy-loading boundaries.
   - Recommend `.pre-commit-config.yaml` parity so local formatting/linting matches `.github/workflows/ci.yml`.

5. **`.agents/rules/cross-platform-and-io-hygiene.md`**
   - Prefer `pathlib.Path` over `os.path` string manipulation; always pass `encoding="utf-8"` explicitly on every `open()`, `Path.read_text()`, and `Path.write_text()` call (avoiding Windows `cp1252` locale bugs).
   - Always pass `newline=""` when opening files for `csv.reader`/`csv.writer`.
   - Use atomic file writes (`tempfile.mkstemp` in target directory + `os.replace` with bounded Windows retry on `PermissionError`) for persistent artifacts and feeds.
   - Strictly separate `time.monotonic()` (elapsed durations, deadlines, cache TTLs, backoffs) from `time.time()` / `datetime.now(timezone.utc)` (wall-clock timestamps and wire protocols).

6. **`.agents/rules/supply-chain-and-ci-hygiene.md`**
   - Pin GitHub Actions (`uses:`) to immutable full-length commit SHAs with version comments.
   - Pin CI/dev tool versions cleanly in `requirements-dev.txt` / CI steps and forbid unverified `curl | sh` or unhashed binary downloads (require SHA-256 verification for external binaries like `promtool`).
   - Run vulnerability audits (`pip-audit`) on dev dependencies and verify built wheels contain zero unintended duplicate assets or secrets.

---

## 4. Workstream C — Author 5 New Python Skills (`.agents/skills/`)

Each skill follows the standard YAML frontmatter (`name`, `description`) + actionable procedure + pass/fail criteria format:

1. **`.agents/skills/refactor-and-dedup-auditor/SKILL.md` + `scripts/refactor_dedup_audit.py`**
   - **Purpose:** Run after any refactoring or module extraction to catch incomplete cleanup.
   - **Zero-dependency AST script (`scripts/refactor_dedup_audit.py`):**
     - Scans `railmon/` for duplicate top-level `class` and `def` names across modules.
     - Detects unreferenced/dead modules or exported classes/dataclasses inside `railmon/` (e.g., unwired `TUIViewState`).
     - Detects duplicate packaged data files across `pyproject.toml` `package-data` entries (e.g., `railmon/topology/data/*.json` vs `tui/data/*.json`).
     - Must itself pass `safety_ast_audit.py --strict` and `mypy --strict`.

2. **`.agents/skills/typing-ratchet-validator/SKILL.md`**
   - **Purpose:** Incrementally expand `mypy --strict` coverage across `railmon/` subsystems without regressions.
   - **Procedure:** Run `mypy --strict` per subsystem (`domain`, `topology`, `safety`, `store`, `storage`, `ingestion`, `alerts`, `http`, `tui`, `cli`), report error counts by package, check for bare `# type: ignore`, verify `__all__` consistency, and verify `railmon/py.typed` presence in built wheels.

3. **`.agents/skills/test-hygiene-and-flakiness-profiler/SKILL.md`**
   - **Purpose:** Keep the 1,085+ test suite fast, deterministic, and leak-free.
   - **Procedure:** Run `pytest --durations=20` to flag tests >1s, detect stdout leakage (`-s` vs captured), detect leaked daemon threads (`threading.enumerate()`) or unclosed SQLite handles, enforce `--cov-fail-under`, and guide property/fuzz testing of wire/stream parsers (`railmon/http/gtfs_rt/wire.py`, `railmon/ingestion/client.py`).

4. **`.agents/skills/supply-chain-and-ci-auditor/SKILL.md`**
   - **Purpose:** Audit CI workflows, dependency manifests, and external binary downloads.
   - **Procedure:** Inspect `.github/workflows/*.yml` for unpinned actions, floating `pip install`, and unverified `curl` downloads; verify `requirements.txt` zero-dep purity; run `pip-audit -r requirements-dev.txt` when available.

5. **`.agents/skills/release-and-changelog-preparer/SKILL.md`**
   - **Purpose:** Standardize release preparation and SemVer hygiene.
   - **Procedure:** Verify single-source version in `railmon/domain/_version.py`, generate changelog notes from Conventional Commits since last tag, inspect wheel/sdist archives (`zipfile`/`tarfile`) for missing `py.typed` or duplicate JSON assets, and confirm deprecation notices on legacy shims.

---

## 5. Workstream D — Verification Matrix & Acceptance Criteria

Every step must pass the following automated checks before committing:

| Check ID | Command / Verification | Pass Criteria |
|---|---|---|
| `TC-GOV-01` | Stale legacy path scan across `.agents/rules/` and `.agents/skills/` | `0` stale references to `train_tracker.py`, `./railmon`, `setup.py`, `--config-file .editorconfig`, or pre-Phase 3 `storage/`/`tui/` primary targets (except explicit legacy-shim policy mentions). |
| `TC-GOV-02` | Document-relative path & broken-link validator across `.agents/` and `docs/` | `0` `file://` URIs, `0` absolute workstation paths, `0` broken relative links. |
| `TC-GOV-03` | `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict` (including new `refactor_dedup_audit.py`) | `0` errors, `0` warnings. |
| `TC-GOV-04` | `python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py` | Executes cleanly on `railmon/` and accurately reports current post-refactor findings (`mock_engine.py` duplicates, unwired `TUIViewState`, duplicate `tui/data/*.json`) as expected baseline. |
| `TC-GOV-05` | `python scripts/check_architecture.py --strict` | `0` violations (no unintended changes to production imports). |

---

## 6. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `docs(agents): sync existing rules and skills to railmon/ and bin/railmon` | Workstream A (`7` rules + `11` skills updated) |
| 2 | `docs(agents): add 6 standard Python engineering rules` | Workstream B (`6` new `.agents/rules/*.md` files) |
| 3 | `feat(agents): add 5 Python governance skills and AST dedup auditor` | Workstream C (`5` new `.agents/skills/*/SKILL.md` + `refactor_dedup_audit.py`) |
