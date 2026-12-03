# AGENTS.md

`railmon` is a zero-dependency Python 3.10+ client, TUI, SQLite analytics engine, and HTTP daemon suite for Hellenic Railways (`railway.gov.gr`) real-time telemetry.

## Rules & Skills

Authoritative engineering rules and runbooks live under [`.agents/`](./.agents/):

- **Core rules:** [architecture](./.agents/rules/architecture.md), [communication](./.agents/rules/communication.md), [security](./.agents/rules/security-and-data-protection.md), [verification checklist](./.agents/rules/verification-checklist.md)
- **Domain & file-scoped rules:** [`.agents/rules/`](./.agents/rules/) (27 files; read the relevant subsystem rule before editing)
- **Workflow skills:** [`.agents/skills/`](./.agents/skills/) (e.g. [`bug-fix-regression-guard`](./.agents/skills/bug-fix-regression-guard/SKILL.md), [`feature-regression-guard`](./.agents/skills/feature-regression-guard/SKILL.md), [`ci-quality-gate`](./.agents/skills/ci-quality-gate/SKILL.md), [`http-api-contract-validator`](./.agents/skills/http-api-contract-validator/SKILL.md), [`static-safety-analyzer`](./.agents/skills/static-safety-analyzer/SKILL.md))

## Key Invariants

- **Zero runtime dependencies:** `railmon/` uses only the Python standard library (dev/test tools live in [`pyproject.toml`](./pyproject.toml)).
- **4-layer acyclic architecture:** `domain` → `topology` → `safety` → `storage`/`store`/`ingestion`/`alerts` → `http`/`tui`/`cli` (enforced by [`scripts/check_architecture.py`](./scripts/check_architecture.py)).
- **Security:** Strictly verified TLS, bounded timeouts, 100% parameterized SQL (`?`), `0600` POSIX mode for SQLite files, no `shell=True`.
- **Docs:** Use document-relative paths (`./`, `../`) in all repository Markdown files — no `file://` URIs or machine-local paths.

## Verification Commands

```bash
python -m unittest discover -s tests
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
ruff check railmon scripts tests
mypy --strict railmon/domain railmon/topology railmon/safety railmon/store railmon/storage railmon/alerts railmon/http
bandit -r railmon -c pyproject.toml
```
