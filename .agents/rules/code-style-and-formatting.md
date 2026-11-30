---
trigger: glob
globs: "**/*.py, **/pyproject.toml"
---

# Code Style, Formatting & Linter Parity

This rule ensures consistent Python formatting, import ordering, and local-to-CI linter parity across `railmon/`, `scripts/`, and `tests/`.

## 1. Single Source of Tool Configuration (`pyproject.toml`)
- All formatter, linter, type-checker, and security-scanner settings must live in [`pyproject.toml`](../../pyproject.toml) (`[tool.black]`, `[tool.ruff]`, `[tool.mypy]`, `[tool.bandit]`, `[tool.pytest.ini_options]`, `[tool.coverage.*]`).
- Do not introduce conflicting per-tool dotfiles or legacy `--config-file .editorconfig` overrides for Python linters.

## 2. Formatting & Import Ordering
- **Line Length & Target Version:** `100` characters, Python `3.10+` (`target-version = ["py310"]`).
- **Import Grouping:** Group imports cleanly at the top of each module in standard `isort` order:
  1. Python standard library
  2. Third-party packages (tests / dev scripts only)
  3. First-party `railmon.*` imports
- **No Mid-File Imports (`E402`) or Unused Imports (`F401`):** Place all imports at module top level unless an explicit lazy import is required to avoid optional platform dependencies (`curses`, `winsound`) or heavy CLI startup overhead.
- **No Duplicate Module Docstrings or Shadowed Constants:** Each module must have at most one top-level docstring and must never import constants only to immediately redefine/shadow them.

## 3. Local & CI Parity
- Code must pass the same checks locally as in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml):
  ```bash
  ruff check railmon scripts tests
  black --check --diff railmon scripts tests
  bandit -r railmon -c pyproject.toml
  ```
- Contributors should run these checks (or configure `.pre-commit-config.yaml`) before pushing to avoid CI formatting churn.
