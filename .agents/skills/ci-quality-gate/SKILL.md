---
name: ci-quality-gate
description: >-
  Runs the full production quality gate: pytest test suite with coverage,
  mypy strict type checking, flake8 linting, and black code formatting verification.
  Use this skill before committing code changes, creating releases, or validating pull requests.
---

# CI Quality Gate

Automates execution of all code quality, type safety, test coverage, and style checks required for production readiness.

## When to Apply
- Prior to submitting any significant feature or bug fix.
- When preparing a pull request or release tag.
- When verifying that a refactoring did not introduce type or lint regressions.

## Quality Checks Procedure

### 0. Architecture & MISRA / AUTOSAR / NASA JPL Static Safety AST Gates
Run both zero-dependency AST gates first:
```bash
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
```
**Pass Criteria:**
- Zero 4-layer architecture/acyclicity violations.
- Zero safety rule errors or warnings (`PY-MISRA-01` through `PY-MISRA-10`).

### 1. Test Suite & Coverage Verification
Run the complete unit and integration test suite:
```bash
# Using pytest with coverage (when dev dependencies are installed):
pytest --cov=railmon --cov-report=term-missing
# Or using standard library unittest runner (zero-dependency environment):
python -m unittest discover -s tests
```
**Pass Criteria:**
- 100% test pass rate (0 failures, 0 errors).
- No regression in branch or line coverage.

### 2. Static Type Checking with MyPy
Run strict type checking using the configuration in `pyproject.toml`:
```bash
mypy --strict railmon/domain scripts/check_architecture.py
```

**Pass Criteria:**
- Zero type errors reported.
- All public function arguments and return types must be fully typed.

### 3. Linting & Security with Ruff / Flake8 / Bandit
Run static linters and security checks over `railmon/`, `scripts/`, and `tests/`:
```bash
ruff check railmon scripts tests
bandit -r railmon -c pyproject.toml
flake8 railmon scripts tests --max-line-length=100 --extend-ignore=E203,W503
```
**Pass Criteria:**
- Zero warnings or errors.

### 4. Code Formatting Check with Black
Verify that code conforms to the standard black code style:
```bash
black --check --diff railmon scripts tests
```
**Pass Criteria:**
- Clean diff (no reformatting required). If formatting errors occur, run `black railmon scripts tests` to fix.

## Reporting Results
Summarize the pass/fail status of each gate:
- Tests & Coverage: Passed / Failed
- MyPy: Passed / Failed
- Flake8: Passed / Failed
- Black: Clean / Unformatted
