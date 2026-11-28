---
name: typing-ratchet-validator
description: >-
  Validates and ratchets mypy --strict coverage across railmon/ subsystems,
  verifies PEP 561 py.typed packaging, audits # type: ignore specificity,
  and checks __all__ public API exports. Use this skill when adding typed
  modules, expanding mypy coverage, or refactoring public interfaces.
---

# Typing Ratchet & Public API Validator

Supports incremental expansion of `mypy --strict` across all `railmon/` subsystems while enforcing [`.agents/rules/typing-and-static-analysis.md`](../../rules/typing-and-static-analysis.md) and [`.agents/rules/api-stability-and-deprecation.md`](../../rules/api-stability-and-deprecation.md).

## When to Apply
- After authoring a new module under `railmon/`.
- When refactoring mixins into typed `Protocol` delegates or composition.
- Before expanding the `mypy --strict` target list in `.github/workflows/ci.yml`.

## Validation Procedure

### 1. Run `mypy --strict` Per Subsystem
Check each architectural layer incrementally to measure remaining errors by package:
```bash
mypy --strict railmon/domain scripts/check_architecture.py
mypy --strict railmon/topology
mypy --strict railmon/safety
mypy --strict railmon/storage
mypy --strict railmon/store
mypy --strict railmon/ingestion
mypy --strict railmon/alerts
mypy --strict railmon/http
mypy --strict railmon/tui
mypy --strict railmon/cli
```

### 2. Audit Bare `# type: ignore` Comments
Ensure every `# type: ignore` specifies an explicit MyPy error code (e.g., `# type: ignore[arg-type]`):
```bash
grep -REn "#\s*type:\s*ignore(\s|$|#)" railmon/ scripts/
```
**Pass Criteria:** Zero bare `# type: ignore` occurrences.

### 3. Verify `__all__` Exports & PEP 561 Marker
```bash
python -c "
import pathlib
for p in sorted(pathlib.Path('railmon').rglob('__init__.py')):
    text = p.read_text(encoding='utf-8')
    if len(text.splitlines()) > 3 and '__all__' not in text:
        print('Missing __all__:', p.as_posix())
print('py.typed present:', pathlib.Path('railmon/py.typed').exists())
"
```

### 4. Pass Criteria
- Zero regressions on already-strict packages (`railmon/domain`, `scripts/check_architecture.py`).
- Zero bare `# type: ignore` comments.
- All public `railmon/*/__init__.py` modules declare explicit `__all__`.
