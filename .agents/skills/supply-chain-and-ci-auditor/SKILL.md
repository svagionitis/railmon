---
name: supply-chain-and-ci-auditor
description: >-
  Audits pyproject.toml, requirements manifests, and GitHub Actions workflows
  for zero-dependency runtime purity, pinned action SHAs, verified external
  binary checksums, and dev dependency CVEs. Use before releases or CI changes.
---

# Supply Chain & CI Auditor

Enforces [`.agents/rules/supply-chain-and-ci-hygiene.md`](../../rules/supply-chain-and-ci-hygiene.md) across packaging manifests and CI workflows.

## When to Apply
- Whenever editing `.github/workflows/ci.yml`, `pyproject.toml`, `requirements.txt`, or `requirements-dev.txt`.
- Before cutting a release tag or adding new CI protocol validators.

## Audit Procedure

### 1. Verify Zero-Dependency Runtime Purity
Inspect both `requirements.txt` and `[project].dependencies` in `pyproject.toml`:
```bash
grep -v "^#" requirements.txt | grep -v "^$"
```
**Pass Criteria:** Only `windows-curses>=2.4.0; sys_platform == "win32"` is permitted as a runtime dependency.

### 2. Audit GitHub Actions Pinning & External Downloads
Inspect `.github/workflows/*.yml` for:
- Unpinned action tags (`uses: actions/checkout@v4` vs full 40-char commit SHA).
- Unpinned floating `pip install` commands without version constraints.
- External binary downloads (`curl`, `wget`) missing SHA-256 verification (`sha256sum -c`).
```bash
grep -En "uses:|curl |wget |pip install" .github/workflows/*.yml
```

### 3. Audit Dev Dependencies for Known Vulnerabilities
When `pip-audit` is installed in the dev environment:
```bash
pip-audit -r requirements-dev.txt
```
**Pass Criteria:** Zero unresolved High/Critical CVEs in dev tooling.

### 4. Inspect Built Wheel Contents
Verify the built wheel contains zero unintended secrets, build artifacts, or duplicate legacy assets:
```bash
python -m build --wheel
python -c "
import glob, zipfile
whl = sorted(glob.glob('dist/railmon-*.whl'))[-1]
with zipfile.ZipFile(whl) as zf:
    for name in sorted(zf.namelist()):
        if name.endswith('.json') or name.endswith('py.typed') or '.env' in name:
            print(name)
"
```
