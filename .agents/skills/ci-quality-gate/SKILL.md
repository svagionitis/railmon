---
name: ci-quality-gate
description: >-
  Runs the full production quality gate: AST architecture/safety/dedup gates,
  pytest test suite with coverage floor, mypy strict type checking, ruff linting,
  black code formatting verification, bandit security scan, and pip-audit.
  Use this skill before committing code changes, creating releases, or validating pull requests.
---

# CI Quality Gate

Automates execution of all code quality, type safety, test coverage, supply-chain, and style checks required for production readiness — maintaining exact parity with [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml).

## When to Apply
- Prior to submitting any significant feature or bug fix.
- When preparing a pull request or release tag.
- When verifying that a refactoring did not introduce type, complexity, or lint regressions.

## Quality Checks Procedure

### 0. Architecture, Static Safety & Deduplication AST Gates
Run all three zero-dependency AST gates first:
```bash
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --advisory --max-advisory 35
python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict
```
**Pass Criteria:**
- Zero 4-layer architecture, relative-import, intra-package cycle, or undefined-global violations.
- Zero safety rule errors or warnings (`PY-MISRA-01` through `PY-MISRA-10`, hard CC ceiling `<= 20`, advisory CC > 15 count `<= 35`).
- Zero duplicate definitions, dead stubs, or duplicate packaged assets (`DEDUP-01`..`DEDUP-03`).

### 1. Test Suite & Coverage Floor Verification
Run the complete unit and integration test suite:
```bash
# Using pytest with coverage floor (when dev dependencies are installed):
pytest --cov=railmon --cov-report=term-missing --cov-fail-under=70
# Or using standard library unittest runner (zero-dependency environment):
python -m unittest discover -s tests
```
**Pass Criteria:**
- 100% test pass rate (0 failures, 0 errors).
- Coverage meets or exceeds `--cov-fail-under=70` (`[tool.coverage.report] fail_under = 70`).

### 2. Static Type Checking with MyPy (Tier-1 Ratchet)
Run strict type checking using the configuration in `pyproject.toml`:
```bash
mypy --strict railmon/domain railmon/topology railmon/safety railmon/storage railmon/alerts railmon/http/base.py railmon/store/listeners.py scripts/check_architecture.py
```

**Pass Criteria:**
- Zero type errors reported and zero bare `# type: ignore` comments.
- `railmon/py.typed` (PEP 561) is present and packaged in the wheel.

### 3. Linting, Security & Supply-Chain Audit (Ruff / Bandit / pip-audit)
Run static linters and security checks over `railmon/`, `scripts/`, and `tests/`:
```bash
ruff check railmon scripts tests
bandit -r railmon -c pyproject.toml
pip-audit -r requirements-dev.txt
```
**Pass Criteria:**
- Zero warnings or errors (`[tool.ruff.lint.mccabe] max-complexity = 20`).

### 4. Code Formatting Check with Black
Verify that code conforms to the standard black code style:
```bash
black --check --diff railmon scripts tests
```
**Pass Criteria:**
- Clean diff (no reformatting required). If formatting errors occur, run `black railmon scripts tests` to fix.

## Reporting Results
Summarize the pass/fail status of each gate:
- AST Gates (Architecture / Safety / Dedup): Passed / Failed
- Tests & Coverage Floor: Passed / Failed
- MyPy Strict (Tier-1): Passed / Failed
- Ruff & Bandit & pip-audit: Passed / Failed
- Black: Clean / Unformatted
