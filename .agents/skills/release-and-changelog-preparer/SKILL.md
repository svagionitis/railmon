---
name: release-and-changelog-preparer
description: >-
  Prepares semantic version releases: verifies single-source __version__ in
  railmon/domain/_version.py, drafts Keep-a-Changelog notes from Conventional
  Commits, validates wheel/sdist contents, and checks shim deprecation status.
  Use this skill when preparing or tagging a new release.
---

# Release & Changelog Preparer

Standardizes release preparation in accordance with [`.agents/rules/release-and-versioning.md`](../../rules/release-and-versioning.md) and [`.agents/rules/git-commits.md`](../../rules/git-commits.md).

## When to Apply
- When bumping `MAJOR.MINOR.PATCH` for a new `railmon` release.
- When generating release notes or verifying sdist/wheel artifacts prior to tagging.

## Release Preparation Procedure

### 1. Verify Single-Source Version Consistency
Confirm [`railmon/domain/_version.py`](../../../railmon/domain/_version.py) is the sole canonical version source and matches CLI output:
```bash
python -c "from railmon.domain._version import __version__; print('Canonical version:', __version__)"
python -m railmon --version
```

### 2. Draft Release Notes from Conventional Commits
List commits since the previous release tag grouped by commit type (`feat`, `fix`, `refactor`, `perf`, `docs`, `ci`):
```bash
git log $(git describe --tags --abbrev=0 2>/dev/null || git rev-list --max-parents=0 HEAD)..HEAD --oneline
```

### 3. Run Mandatory Pre-Release Gates
Execute the full local governance gates before tagging:
```bash
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py
python -m unittest discover -s tests
```

### 4. Build & Inspect Distribution Archives
Build both sdist and wheel and verify clean headless installation:
```bash
python -m build
python -c "
import glob, zipfile
whl = sorted(glob.glob('dist/railmon-*.whl'))[-1]
with zipfile.ZipFile(whl) as zf:
    print(f'{whl}: {len(zf.namelist())} files')
"
```

## Pass Criteria
- Single-source version in `railmon/domain/_version.py` matches `python -m railmon --version` and wheel filename.
- All governance and test gates pass with zero errors.
- Release notes accurately capture breaking changes, new features, bug fixes, and shim deprecation notices.
