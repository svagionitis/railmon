---
name: feature-regression-guard
description: >-
  Structured workflow to prevent regressions when adding new features:
  blast-radius and contract inventory, baseline verification, additive
  backward-compatible design, compatibility testing, and cross-layer gate
  checks. Use this skill whenever implementing a new feature, CLI flag, HTTP
  endpoint, storage column, or TUI capability.
---

# Feature Regression Guard

Ensures new features integrate cleanly into `railmon`'s 4-layer architecture without breaking existing APIs, defaults, schemas, or subsystem contracts. Complements [`.agents/rules/regression-prevention.md`](../../rules/regression-prevention.md) and [`ci-quality-gate`](../ci-quality-gate/SKILL.md).

## When to Apply
- Adding a new CLI option, subcommand, or environment variable.
- Adding a new HTTP endpoint, SSE event field, Prometheus metric, or GTFS-RT attribute.
- Extending domain DTOs, topology/safety analyzers, storage schema, or TUI views.

## Procedure

### 1. Blast-Radius & Contract Inventory
Before writing code, list what the new feature touches and verify each contract:
- **Layer placement:** Confirm the code lives in the lowest valid layer (`domain` → `topology` → `safety` → `storage`/`store`/`ingestion`/`alerts` → `http`/`tui`/`cli`) with zero upward imports.
- **Public API & shims:** Check `__all__` exports and legacy top-level shims (`train_tracker.py`, `railmon_http.py`, `railmon_watchdog.py`) for compatibility.
- **External contracts:** Identify any touched CLI flags/defaults, HTTP routes/status codes/JSON keys, SQLite tables/`PRAGMA user_version`, or TUI keybindings.

### 2. Baseline Verification
Run the existing tests for every subsystem you plan to touch before making edits:
```bash
python -m unittest tests/test_<subsystem>.py
```

### 3. Additive, Backward-Compatible Design
1. **Default preservation:** New parameters must have backward-compatible defaults; existing callers and CLI invocations must behave identically when the feature is not enabled.
2. **Schema & payload safety:** New JSON/SSE fields must be additive; new SQLite columns/tables must use idempotent `PRAGMA user_version` migrations that upgrade existing databases cleanly.
3. **Zero runtime dependencies:** Use only Python 3.10+ stdlib in `railmon/`.

### 4. Dual-Path Testing (New Behavior + Non-Regression)
Add deterministic unit/integration tests covering:
1. **Feature tests:** Happy path, boundary values, invalid/missing inputs, and error handling.
2. **Compatibility tests:** Verify existing defaults, return shapes, CLI precedence, HTTP `HEAD`/`ETag`/status behavior, or legacy database upgrades remain unchanged.
3. **No weakened tests:** Keep all pre-existing assertions intact.

### 5. Cross-Layer Verification & Subsystem Validators
Run the full test suite and AST gates:
```bash
python -m unittest discover -s tests
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict
```
Run any matching subsystem validator skill before finishing:
- `railmon/http/` → [`http-api-contract-validator`](../http-api-contract-validator/SKILL.md)
- `railmon/cli/` → [`config-cli-parity-auditor`](../config-cli-parity-auditor/SKILL.md)
- `railmon/storage/` → [`database-backup-and-migration-validator`](../database-backup-and-migration-validator/SKILL.md)
- `railmon/ingestion/` → [`stream-resilience-tester`](../stream-resilience-tester/SKILL.md)
- `railmon/tui/` → [`tui-compatibility-tester`](../tui-compatibility-tester/SKILL.md)
- Before commit/PR → [`ci-quality-gate`](../ci-quality-gate/SKILL.md)

## Reporting Results
Summarize:
- **Contracts touched:** Layers, public symbols, CLI/HTTP/DB surfaces affected and how backward compatibility was preserved.
- **Tests added:** New feature tests and compatibility tests.
- **Verification:** Pass/fail status of full test suite, AST gates, and any subsystem validator run.
