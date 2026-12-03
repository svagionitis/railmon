---
name: bug-fix-regression-guard
description: >-
  Structured workflow to prevent regressions when diagnosing and fixing bugs:
  baseline test capture, minimal red-green-lock reproduction tests, root-cause
  and sibling-path auditing, and cross-layer verification. Use this skill
  whenever fixing a bug, crash, data corruption, or unexpected behavior.
---

# Bug-Fix Regression Guard

Prevents bug fixes from breaking adjacent behavior or allowing fixed defects to reappear. Complements [`.agents/rules/regression-prevention.md`](../../rules/regression-prevention.md) and [`ci-quality-gate`](../ci-quality-gate/SKILL.md).

## When to Apply
- Fixing any defect, crash, race condition, parsing error, or incorrect output in `railmon/`.
- Addressing a failing test, CI regression, or user-reported bug.

## Procedure

### 1. Capture Baseline
Run the existing tests for the affected subsystem before editing any code:
```bash
python -m unittest tests/test_<affected_module>.py
```
Record whether the baseline is clean or has pre-existing failures.

### 2. Isolate & Reproduce (Red)
1. Write the smallest deterministic test in `tests/` that reproduces the defect.
2. Mock external I/O (`railway.gov.gr`, clocks via `time.monotonic`, temp SQLite paths via `tempfile.TemporaryDirectory`).
3. Run the new test and **confirm it fails for the exact reported reason**:
   ```bash
   python -m unittest tests.test_<module>.<TestClass>.<test_bug_name>
   ```
   If the test passes before your fix, the reproduction is invalid — refine it before editing production code.

### 3. Root-Cause & Sibling Audit
Before writing the fix:
1. Identify the root cause (not just the failing call site).
2. Search for sibling patterns across layers (e.g., `HEAD` vs `GET` handlers, sync vs async/threaded callers, Windows vs POSIX paths, TUI vs headless paths, legacy shims).
3. Check callers of the function you plan to change so signature, return type, and exception contracts remain intact.

### 4. Apply Minimal Surgical Fix (Green)
1. Change only what is required to resolve the root cause; avoid unrelated refactoring.
2. Do **not** delete, skip, or loosen existing tests to make the suite pass. If an old test asserted buggy behavior, state why explicitly.
3. Re-run the new regression test and confirm it passes.

### 5. Cross-Layer Regression Verification
Run the affected subsystem tests, full test suite, and AST governance gates:
```bash
python -m unittest discover -s tests
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
```
If the fix touches a specialized subsystem, also run its validator skill:
- `railmon/http/` → [`http-api-contract-validator`](../http-api-contract-validator/SKILL.md)
- `railmon/cli/` → [`config-cli-parity-auditor`](../config-cli-parity-auditor/SKILL.md)
- `railmon/storage/` → [`database-backup-and-migration-validator`](../database-backup-and-migration-validator/SKILL.md)
- `railmon/ingestion/` → [`stream-resilience-tester`](../stream-resilience-tester/SKILL.md)
- `railmon/tui/` → [`tui-compatibility-tester`](../tui-compatibility-tester/SKILL.md)

## Reporting Results
Include a brief summary covering:
- **Root cause:** What caused the bug and whether sibling paths were affected.
- **Regression test:** Test file and test name that failed before the fix and passes after.
- **Verification:** Pass/fail status of targeted tests, full suite, and AST gates.
