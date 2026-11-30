# Implementation Plan: Glances-Inspired Rules & Skills

> **Parent Analysis:** [`glances-inspired-rules-skills-and-features.md`](../../architecture/glances-inspired-rules-skills-and-features.md)
> **Status:** `[COMPLETED]`
> **Related Feature Plans:** [`g-5-tiered-thresholds-and-alert-history-log-plan.md`](./g-5-tiered-thresholds-and-alert-history-log-plan.md)
> **Scope:** Expand `.agents/rules/` (1 updated rule, 1 new rule) and `.agents/skills/` (2 new skills). Zero changes to runtime Python code under `railmon/`.

---

## 1. Objectives & Done Criteria

| Deliverable | Target Path | Done Criteria |
|---|---|---|
| Expanded communication rule | [`.agents/rules/communication.md`](../../../.agents/rules/communication.md) | Contains *Simplicity First* and *Surface Assumptions & Done Criteria* sections without duplicating existing *Minimal Scope & Diffs*. |
| New HTTP API contract rule | [`.agents/rules/http-api-contracts.md`](../../../.agents/rules/http-api-contracts.md) | Covers status codes, JSON error envelopes, `HEAD`/ETag/`304`, `gzip`, CORS/Host/CSP headers, SSE framing, OpenAPI, and MCP JSON-RPC hygiene. |
| New HTTP contract validator skill | [`.agents/skills/http-api-contract-validator/SKILL.md`](../../../.agents/skills/http-api-contract-validator/SKILL.md) | Valid YAML frontmatter, concrete test commands against existing `tests/test_*http*`, `test_web_*`, `test_cli_metrics.py`, `test_gtfs_server.py`, and pass/fail criteria. |
| New config/CLI parity skill | [`.agents/skills/config-cli-parity-auditor/SKILL.md`](../../../.agents/skills/config-cli-parity-auditor/SKILL.md) | Valid YAML frontmatter, `CLI > Env > Config > Default` precedence checklist, secret-redaction checks, and parser test procedure. |
| Documentation index & checks | [`docs/README.md`](../../README.md) | All new docs indexed; zero absolute/`file://` links across modified Markdown files. |

---

## 2. Execution Flow

```mermaid
flowchart TD
    P1["Phase 1: Expand communication.md"] --> P2["Phase 2: Author http-api-contracts.md"]
    P2 --> P3["Phase 3: Create http-api-contract-validator Skill"]
    P3 --> P4["Phase 4: Create config-cli-parity-auditor Skill"]
    P4 --> P5["Phase 5: Verification & Governance Gate"]
```

```text
+-----------------------------------+     +-----------------------------------+
| Phase 1: communication.md         | --> | Phase 2: http-api-contracts.md    |
| (Simplicity + Assumptions)        |     | (REST / SSE / Security / OpenAPI) |
+-----------------------------------+     +-----------------------------------+
                                                            |
                                                            v
+-----------------------------------+     +-----------------------------------+
| Phase 4: config-cli-parity-auditor| <-- | Phase 3: http-api-contract-       |
| (CLI > Env > Config > Default)    |     | validator (Test & Contract Suite) |
+-----------------------------------+     +-----------------------------------+
                  |
                  v
+-----------------------------------+
| Phase 5: Markdown & Repo Checks   |
| (Relative Paths + Frontmatter)    |
+-----------------------------------+
```

---

## 3. Detailed Phase Breakdown

### Phase 1: Expand `.agents/rules/communication.md`
- **File:** [`.agents/rules/communication.md`](../../../.agents/rules/communication.md)
- **Changes:**
  - Under `## 2. Planning & Changes`, add:
    - **Surface Assumptions & Trade-Offs:** State implicit assumptions, edge-case trade-offs, and ambiguities before editing; ask rather than silently guessing.
    - **Simplicity First:** Implement the minimal solution that satisfies the requirement; do not add speculative abstractions, unused hooks, or unrequested configurability.
    - **Verifiable Done Criteria:** Define concrete verification commands or assertions before starting implementation.
- **Constraint:** Preserve existing extreme conciseness; add no more than ~10 lines.

### Phase 2: Author `.agents/rules/http-api-contracts.md`
- **File:** `.agents/rules/http-api-contracts.md`
- **Grounded in existing modules:**
  - [`railmon/http/base.py`](../../../railmon/http/base.py)
  - [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py)
  - [`railmon/http/metrics/server.py`](../../../railmon/http/metrics/server.py)
  - [`railmon/http/gtfs_rt/server.py`](../../../railmon/http/gtfs_rt/server.py)
- **Sections:**
  1. **Zero-Dependency HTTP Hygiene:** Pure stdlib `http.server` / `socketserver`; explicit request body/header size bounds and socket timeouts.
  2. **Status Codes & Error Envelopes:** Consistent `200`/`304`/`400`/`404`/`405`/`413`/`503` semantics; structured JSON error bodies (`{"error": ..., "code": ...}`) without stack-trace leakage.
  3. **Caching, Compression & `HEAD` Parity:** Every `GET` endpoint exposing `ETag` must honor `If-None-Match` (`304 Not Modified`), support `HEAD` without body emission, and negotiate `gzip` safely.
  4. **Security Headers & Origin Validation:** Enforce `Host` allowlisting, restrictive CORS, `Content-Security-Policy` (nonce-based for SPA), `X-Content-Type-Options: nosniff`, and CRLF/header-injection rejection.
  5. **SSE & Streaming Contracts:** Correct `text/event-stream`, `Cache-Control: no-cache`, periodic heartbeats, bounded subscriber queues, and clean disconnect teardown.
  6. **Schema & OpenAPI / MCP Parity:** Any new or modified route/tool must update its schema definition and contract tests in the same PR.

### Phase 3: Create `.agents/skills/http-api-contract-validator/SKILL.md`
- **File:** `.agents/skills/http-api-contract-validator/SKILL.md`
- **YAML Frontmatter:** `name: http-api-contract-validator`, concise `description` covering `railmon serve`, `railmon metrics`, `railmon export --gtfs-rt`, and future MCP/OpenAPI endpoints.
- **Procedure in `SKILL.md`:**
  1. **Run Existing HTTP & Security Suites:**
     ```bash
     pytest tests/test_web_dashboard_api.py tests/test_http_host_cors.py \
            tests/test_http_bounds.py tests/test_web_security_hardening.py \
            tests/test_web_static_shell.py tests/test_cli_metrics.py \
            tests/test_gtfs_server.py -v
     ```
  2. **Contract Matrix Verification:**
     - `HEAD` vs. `GET` status/header parity.
     - `ETag` / `If-None-Match` -> `304`.
     - Content negotiation (`Accept: application/openmetrics-text; version=1.0.0` vs. `text/plain`).
     - Adversarial `Host`, `Origin`, CRLF, and oversized-URI rejection (`400`/`403`/`413`).
     - Bounded SSE disconnect and zero dangling server threads.
  3. **OpenAPI / MCP Drift Check (when endpoints exist):** Verify every registered route in [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py) appears in `/openapi.json`.

### Phase 4: Create `.agents/skills/config-cli-parity-auditor/SKILL.md`
- **File:** `.agents/skills/config-cli-parity-auditor/SKILL.md`
- **YAML Frontmatter:** `name: config-cli-parity-auditor`, concise `description` covering CLI flag, environment variable, and configuration file precedence and redaction checks.
- **Procedure in `SKILL.md`:**
  1. **Precedence Matrix Audit:** Verify `CLI flag > Environment variable > Config file > Default` for every configurable option in [`railmon/cli/parser.py`](../../../railmon/cli/parser.py).
  2. **Validation & Failure Modes:**
     - Reject malformed INI/config syntax with actionable error and non-zero exit code.
     - Reject unknown keys or invalid types/ranges (e.g., negative `--fps`, out-of-range ports).
     - Handle missing default config file gracefully (silent fallback to defaults); fail loudly when explicit `-C/--config PATH` is missing.
  3. **Secret Redaction:** Ensure webhook URLs, tokens, or auth headers loaded from config are masked in `--debug` logs and diagnostic output (`railmon doctor`).
  4. **Cross-Platform Config Paths:** Verify Linux/macOS (`$XDG_CONFIG_HOME` / `~/.config/railmon/`) and Windows (`%APPDATA%\railmon\`) path resolution without hardcoded separators.

### Phase 5: Verification & Governance Gate
1. **Validate YAML Frontmatter:** Confirm both new `SKILL.md` files parse cleanly and match existing skill structure (compare against [`.agents/skills/stream-resilience-tester/SKILL.md`](../../../.agents/skills/stream-resilience-tester/SKILL.md)).
2. **Validate Relative Paths:** Run across all new/modified Markdown files:
   ```bash
   grep -En "file://|/home/|/Users/|[A-Za-z]:\\\\" \
     .agents/rules/communication.md \
     .agents/rules/http-api-contracts.md \
     .agents/skills/http-api-contract-validator/SKILL.md \
     .agents/skills/config-cli-parity-auditor/SKILL.md \
     docs/README.md
   ```
   Pass criterion: zero matches (exit code `1`).
3. **Update Governance Counts:** If [`README.md`](../../../README.md) or [`docs/architecture/post-refactoring-engineering-and-governance-review.md`](../../architecture/post-refactoring-engineering-and-governance-review.md) cites exact `.agents/` rule/skill counts (`25` rules, `16` skills -> `26` rules, `18` skills), update those references when the rules and skills are actually added.

---

## 4. Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Rule bloat slowing agent context | Keep `http-api-contracts.md` under 80 lines and `communication.md` additions under 10 lines. |
| Premature `config-cli-parity-auditor` skill before `railmon.conf` exists | Clearly mark the skill's `When to Apply` trigger as applying to CLI/env/config changes; it immediately audits existing `$RAILMON_THEME` + CLI defaults and scales to `railmon.conf` once G1 lands. |
| Link rot across doc depths | Verify all document-relative links in Phase 5 with `grep`. |
