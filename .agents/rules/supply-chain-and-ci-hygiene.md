---
trigger: glob
globs: "**/.github/**, **/pyproject.toml, **/requirements*.txt"
---

# Supply Chain, Dependency & CI Workflow Hygiene

This rule protects `railmon`'s zero-dependency runtime guarantee and hardens its CI/CD pipelines and development toolchain against supply-chain risks.

## 1. Zero-Dependency Runtime Purity
- Runtime dependencies in [`pyproject.toml`](../../pyproject.toml) and [`requirements.txt`](../../requirements.txt) must remain **empty on Linux and macOS** (only `windows-curses>=2.4.0; sys_platform == "win32"` is permitted).
- Development, linting, typing, and protocol-validation tools belong strictly in `[project.optional-dependencies].dev` and [`requirements-dev.txt`](../../requirements-dev.txt).

## 2. GitHub Actions & External Tool Pinning
- Pin third-party GitHub Actions (`uses:`) in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) to immutable full-length commit SHAs with an inline version comment (e.g., `actions/checkout@<sha> # v4`).
- Pin or tightly constrain CI tool installations rather than installing unversioned floating packages where reproducibility matters.
- **Checksum Verification for Downloaded Binaries:** Any external binary downloaded in CI (such as Prometheus `promtool`) must be verified against a pinned `sha256sum` before execution. Never pipe remote scripts directly into a shell (`curl ... | sh`).

## 3. Dev Dependency Auditing & Artifact Verification
- Periodically audit `requirements-dev.txt` for known vulnerabilities using `pip-audit`.
- Every release wheel (`dist/railmon-*.whl`) must be smoke-tested in a clean `--no-deps` virtual environment outside the repository root and inspected to ensure it contains only intended packages, canonical GIS data (`railmon/topology/data/*.json`), and `railmon/py.typed` — with zero duplicate legacy data copies or secrets.
