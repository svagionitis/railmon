---
name: refactor-and-dedup-auditor
description: >-
  Audits railmon/ after refactorings or module extractions to detect duplicate
  top-level class/function definitions, unwired dead modules or stubs, unused
  imports, and duplicate packaged data assets. Use this skill after any
  architectural refactor, decomposition, or file relocation.
---

# Refactor & Deduplication Auditor

Prevents post-refactoring drift (split-brain duplicate dataclasses, leftover copy-paste helpers, unwired stub modules, and duplicate packaged JSON assets) using a zero-dependency AST verifier.

## When to Apply
- Immediately after extracting modules, splitting god-classes, or relocating files under `railmon/`.
- Before merging refactoring pull requests or updating compatibility shims.
- When verifying compliance with [`.agents/rules/api-stability-and-deprecation.md`](../../rules/api-stability-and-deprecation.md).

## Audit Procedure

### 1. Run the Zero-Dependency AST Dedup & Dead-Code Auditor
Execute [`refactor_dedup_audit.py`](./scripts/refactor_dedup_audit.py):
```bash
# Advisory report (lists all duplicate defs, unwired modules, duplicate JSON assets):
python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py

# Strict gate (exits non-zero on any finding):
python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict
```

#### Rules Checked:
- **`DEDUP-01` (Duplicate Definitions):** Flags public top-level `class` / `def` names defined in more than one `railmon/` module (prevents runtime `isinstance()` split-brain bugs).
- **`DEDUP-02` (Unwired Modules / Stubs):** Flags `railmon/` modules whose public classes have zero references outside their own file and package `__init__.py` re-exports.
- **`DEDUP-03` (Duplicate Packaged Assets):** Flags GIS JSON files duplicated in both `railmon/topology/data/` and legacy `tui/data/`.

### 2. Check Unused & Mid-File Imports
When `ruff` is installed, verify zero leftover unused or mid-file imports from module splits:
```bash
ruff check --select F401,F811,E402 railmon scripts
```

### 3. Pass Criteria
- Zero `DEDUP-01`, `DEDUP-02`, or `DEDUP-03` findings under `--strict`.
- Zero `F401` (unused import) or `F811` (redefined while unused) lint findings.
