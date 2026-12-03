---
trigger: model_decision
description: Apply regression-prevention invariants (baseline verification, red-green-lock bug tests, blast-radius analysis, backward-compatible feature design, and no-weakened-tests discipline) whenever fixing a bug, adding a new feature, or modifying existing behavior.
---

# Regression Prevention Policy

Every bug fix and new feature in `railmon` must preserve existing behavior, public contracts, and test invariants across all four architectural layers.

## 1. Baseline & Blast-Radius First
- **Run Baseline Before Editing:** Run the relevant existing test modules before changing production code so pre-existing failures are separated from new regressions.
- **Map Callers & Consumers:** Before altering a function, dataclass, CLI flag, HTTP payload, or SQLite table, trace all callers across `domain`, `topology`, `safety`, `storage`, `store`, `ingestion`, `alerts`, `http`, `tui`, `cli`, and legacy top-level shims.

## 2. Bug-Fix Regression Contract (Red → Green → Lock)
- **Reproduce First (Red):** Add a minimal, deterministic unit test that fails on the current bug before applying the fix. Mock network/clock/filesystem boundaries; never hit live `railway.gov.gr`.
- **Fix Root Cause & Siblings:** Fix the underlying cause rather than patching a symptom, and audit sibling code paths (e.g. `HEAD` vs `GET`, CLI vs HTTP, TUI vs headless) for the same defect pattern.
- **Lock Permanently (Green):** Keep the new regression test in `tests/` with a clear name/docstring describing the bug and expected invariant.
- **Never Weaken Existing Tests:** Do not delete, skip, or relax existing assertions to make a fix pass unless the old test explicitly encoded the buggy behavior and the change is justified.

## 3. New-Feature Compatibility Contract
- **Additive by Default:** Prefer optional parameters with backward-compatible defaults, additive JSON/SSE fields, and idempotent `PRAGMA user_version` migrations over breaking signature or schema changes.
- **Preserve Existing Defaults:** Enabling a new feature must not alter default CLI output, exit codes, HTTP status/headers/ETag semantics, Prometheus metric names, GTFS-RT fields, or TUI keybindings when the feature is unused.
- **Test Both Paths:** Add tests covering (a) the new feature's happy path and edge/error cases, and (b) backward compatibility proving existing defaults and callers behave identically.

## 4. Mandatory Verification Scope
- Run targeted subsystem tests first, then the full suite (`python -m unittest discover -s tests`) and architecture/safety gates ([`scripts/check_architecture.py`](../../scripts/check_architecture.py), [`safety_ast_audit.py`](../skills/static-safety-analyzer/scripts/safety_ast_audit.py)).
- For multi-step workflows, invoke [`bug-fix-regression-guard`](../skills/bug-fix-regression-guard/SKILL.md) or [`feature-regression-guard`](../skills/feature-regression-guard/SKILL.md), and finish with [`ci-quality-gate`](../skills/ci-quality-gate/SKILL.md) before committing.
