# Glances-Inspired Rules, Skills & Feature Roadmap

> Comparative analysis of [`nicolargo/glances`](https://github.com/nicolargo/glances) ([docs](https://nicolargo.github.io/glances/)) against `railmon`'s `.agents/` governance suite and 4-layer zero-dependency architecture.

---

## 1. Source Audit: `nicolargo/glances`

### 1.1 Governance & AI Agent Configuration
`nicolargo/glances` contains no `.agents/`, `.claude/skills/`, or Copilot skill suite. Its developer and AI guidance consists of:
- **`CLAUDE.md` (on `develop`):** Adopts Andrej Karpathy's four behavioral guidelines:
  1. **Think Before Coding** — Surface assumptions, state trade-offs, and ask when uncertain.
  2. **Simplicity First** — Prefer minimal implementations; reject speculative abstractions.
  3. **Surgical Changes** — Restrict diffs strictly to task scope.
  4. **Goal-Driven Execution** — Define verifiable completion criteria before editing.
- **`CONTRIBUTING.md`:** Standard git-flow (`master`/`develop`) and issue reporting conventions.

### 1.2 Architectural & Feature Surface
Glances is a Python curses/web monitoring tool supporting:
- Standalone TUI, Client/Server (`-s` / `-c`), and Web/REST API (`-w`) modes.
- INI configuration (`glances.conf`, `-C PATH`) for global settings, thresholds, and actions.
- Embedded Model Context Protocol (MCP) server (`--enable-mcp`) for AI assistant queries.
- Scriptable one-shot/interval field extraction (`--stdout`, `--stdout-csv`, `--stdout-json`).
- Four-tier alert thresholds (`OK`, `CAREFUL`, `WARNING`, `CRITICAL`) with alert history and action hooks.
- Light-background theme (`--theme-white`) and compact mode (`--light`).
- Interactive OpenAPI documentation on its HTTP server and diagnostic reporting for issues.

---

## 2. Governance Gap Analysis vs. `railmon`

`railmon` maintained **25 rules** in [`.agents/rules/`](../../.agents/rules/) and **16 skills** in [`.agents/skills/`](../../.agents/skills/) at audit time; following completion of [`glances-rules-and-skills-implementation-plan.md`](../plans/features/glances-rules-and-skills-implementation-plan.md), governance coverage expanded to **26 rules** and **18 skills**.

```text
+----------------------------------+------------------------------+-------------------------------------+
| Source / Capability              | Current railmon Coverage     | Recommended Addition                |
+----------------------------------+------------------------------+-------------------------------------+
| Glances CLAUDE.md:               | Partial: Minimal diffs in    | Expand .agents/rules/               |
| Simplicity First & Assumptions   | communication.md             | communication.md                    |
+----------------------------------+------------------------------+-------------------------------------+
| HTTP / REST / SSE / OpenAPI /    | No dedicated rule or         | New rule: http-api-contracts.md     |
| MCP Server Contracts             | validation skill             | New skill: http-api-contract-       |
|                                  |                              | validator                           |
+----------------------------------+------------------------------+-------------------------------------+
| Config File <-> Env <-> CLI      | Only CLI flags +             | New skill (paired with config       |
| Precedence Parity                | $RAILMON_THEME               | feature): config-cli-parity-auditor |
+----------------------------------+------------------------------+-------------------------------------+
```

```mermaid
flowchart LR
    subgraph Glances ["Glances Patterns"]
        G1["CLAUDE.md (4 Principles)"]
        G2["REST / OpenAPI / MCP"]
        G3["glances.conf Precedence"]
    end

    subgraph Rules [".agents/rules/"]
        R1["communication.md (Expand)"]
        R2["http-api-contracts.md (New)"]
    end

    subgraph Skills [".agents/skills/"]
        S1["http-api-contract-validator (New)"]
        S2["config-cli-parity-auditor (New)"]
    end

    G1 --> R1
    G2 --> R2
    R2 --> S1
    G3 --> S2
```

### 2.1 Proposed Rules (`[COMPLETED]`)
1. **Expand [`.agents/rules/communication.md`](../../.agents/rules/communication.md):**
   - Add **Simplicity First**: forbid speculative abstractions, premature generalization, or unrequested configurability.
   - Add **Surface Assumptions & Verifiable Done Criteria**: state key assumptions/trade-offs before editing and list explicit verification commands/assertions before execution.
2. **Add [`.agents/rules/http-api-contracts.md`](../../.agents/rules/http-api-contracts.md):**
   - Governs [`railmon/http/`](../../railmon/http/) (`web/`, `metrics/`, `gtfs_rt/`, and future MCP endpoints).
   - Standardizes HTTP status codes, JSON error envelopes, `HEAD`/ETag/`304` parity, `gzip` negotiation, CORS/Host/CSP security headers, SSE heartbeat/teardown framing, and OpenAPI schema parity.

### 2.2 Proposed Skills (`[COMPLETED]`)
1. **[`http-api-contract-validator`](../../.agents/skills/http-api-contract-validator/SKILL.md)** (`.agents/skills/http-api-contract-validator/SKILL.md`):
   - Validates HTTP/SSE/exporter contracts across [`railmon/http/web/handler.py`](../../railmon/http/web/handler.py), [`railmon/http/metrics/server.py`](../../railmon/http/metrics/server.py), and [`railmon/http/gtfs_rt/server.py`](../../railmon/http/gtfs_rt/server.py).
   - Runs targeted contract, security, and boundary suites ([`tests/test_web_dashboard_api.py`](../../tests/test_web_dashboard_api.py), [`tests/test_http_host_cors.py`](../../tests/test_http_host_cors.py), [`tests/test_http_bounds.py`](../../tests/test_http_bounds.py), [`tests/test_web_security_hardening.py`](../../tests/test_web_security_hardening.py), [`tests/test_cli_metrics.py`](../../tests/test_cli_metrics.py), [`tests/test_gtfs_server.py`](../../tests/test_gtfs_server.py)).
2. **[`config-cli-parity-auditor`](../../.agents/skills/config-cli-parity-auditor/SKILL.md)** (`.agents/skills/config-cli-parity-auditor/SKILL.md`):
   - Activated alongside configuration-file support.
   - Verifies strict precedence (`CLI > Env > Config File > Default`), unknown-key rejection, secret redaction in logs/diagnostics, and parser parity in [`railmon/cli/parser.py`](../../railmon/cli/parser.py).

See the completed phased execution plan in [`glances-rules-and-skills-implementation-plan.md`](../plans/features/glances-rules-and-skills-implementation-plan.md).

---

## 3. Glances-Inspired Feature Candidates for `railmon`

All candidates respect `railmon`'s **zero-dependency Python 3.10+ stdlib** constraint and strict **4-layer acyclic architecture** (enforced by [`scripts/check_architecture.py`](../../scripts/check_architecture.py)).

```mermaid
flowchart TD
    subgraph L2 ["Layer 2: Domain & Topology"]
        F5_D["Tiered Severity Enum (OK/CAREFUL/WARN/CRIT)"]
        F1_D["Config Schema & Precedence Resolver"]
    end

    subgraph L3 ["Layer 3: Store, Ingestion & Alerts"]
        F3_I["RemoteSSEClient (--client hub consumer)"]
        F5_A["Alert History Ring Buffer & Evaluator"]
    end

    subgraph L4 ["Layer 4: HTTP, TUI & CLI Adapters"]
        F1_C["railmon.conf Loader (-C/--config)"]
        F2_M["Embedded MCP Server (JSON-RPC 2.0)"]
        F4_Q["railmon query (--fields / csv / json)"]
        F6_D["railmon doctor (Diagnostics)"]
        F7_O["/openapi.json Endpoint"]
        F8_T["ThemeProfile.LIGHT & --compact TUI"]
    end

    L4 --> L3
    L4 --> L2
    L3 --> L2
```

```text
+----+--------------------------------------+----------+-------------+-----------+----------------------------------------+
| ID | Feature                              | Priority | Layer(s)    | Status    | Stdlib Implementation                  |
+----+--------------------------------------+----------+-------------+-----------+----------------------------------------+
| G1 | User Config File (railmon.conf / -C) | High     | L2, L4      | COMPLETED | configparser + XDG/AppData paths       |
| G2 | Embedded MCP Server (--enable-mcp)   | High     | L4          | Candidate | JSON-RPC 2.0 over stdio / http.server  |
| G3 | Client/Server TUI (--client URL)     | High     | L3, L4      | Candidate | urllib SSE client -> railmon serve hub |
| G4 | One-Shot Field Queries (query)       | High     | L4          | Candidate | csv / json / tsv over TelemetryStore   |
| G5 | Tiered Thresholds + Alert Log Panel  | Med-High | L2, L3, L4  | COMPLETED | Enum + bounded deque + TUI/Web panel   |
| G6 | Diagnostics Command (railmon doctor) | Medium   | L4          | Candidate | sys/locale/curses/sqlite3/urllib probe |
| G7 | OpenAPI Spec (/openapi.json)         | Medium   | L4          | COMPLETED | Static/generated schema in handler.py  |
| G8 | Light Theme & --compact TUI Mode     | Low-Med  | L2, L4      | COMPLETED | ThemeProfile.LIGHT + single-pane flag  |
+----+--------------------------------------+----------+-------------+-----------+----------------------------------------+
```

### G1. User Configuration File (`railmon.conf`, `-C/--config`) (`[COMPLETED]`)
- **Problem:** Settings (`--db`, `--theme`, `--fps`, default corridor, alert webhooks, delay thresholds) must be passed via CLI flags on every invocation; only `$RAILMON_THEME` is persisted via environment variable ([`railmon/cli/parser.py`](../../railmon/cli/parser.py)).
- **Design:** Parse INI configuration via stdlib `configparser` from `-C/--config`, `~/.config/railmon/railmon.conf` (Linux/macOS), or `%APPDATA%\railmon\railmon.conf` (Windows). Enforce strict precedence: `CLI > Env > Config > Default`.
- **Implementation Plan:** [`g-1-user-configuration-file-plan.md`](../plans/features/g-1-user-configuration-file-plan.md)

### G2. Embedded MCP Server (`railmon mcp` / `railmon serve --enable-mcp`)
- **Problem:** AI assistants cannot natively query live Hellenic Railways state without shelling out to CLI commands and parsing text.
- **Design:** Implement a read-only Model Context Protocol (JSON-RPC 2.0) adapter in Layer 4 over `stdio` or HTTP/SSE exposing `get_active_trains`, `get_departures`, `get_train_schedule`, `get_conflicts`, and `get_punctuality`. Zero third-party dependencies.

### G3. Client/Server Remote TUI Mode (`railmon --tui --client http://host:8080`)
- **Problem:** Multiple local or remote TUI sessions open redundant SSE connections to `railway.gov.gr`.
- **Design:** Allow `railmon --tui` and `railmon stream` to attach to an existing `railmon serve` instance via [`railmon/http/web/sse.py`](../../railmon/http/web/sse.py) and `/api/trains`, sharing a single upstream connection and optional recorder.

### G4. Composable One-Shot Field Queries (`railmon query`)
- **Problem:** Shell pipelines, `tmux` status lines, Waybar/Polybar widgets, and cron scripts require concise field extraction rather than full tables or verbose JSON.
- **Design:** Add `railmon query [TRAIN_ID] --fields train_id,speed,delay --format csv|json|tsv --once` (or `--interval N`) reading from live SSE, `--client`, or `--demo`.

### G5. Tiered Thresholds (`OK`/`CAREFUL`/`WARNING`/`CRITICAL`) & Alert History Log (`[COMPLETED]`)
- **Problem:** Alert severities and thresholds are split across [`railmon/alerts/evaluator.py`](../../railmon/alerts/evaluator.py), [`railmon/safety/`](../../railmon/safety/), and TUI color pairs with no persistent in-UI alert history log.
- **Design:** Unify severity tiers in [`railmon/domain/enums.py`](../../railmon/domain/enums.py) (`AlertSeverity`, `AlertCategory`) and [`railmon/domain/models.py`](../../railmon/domain/models.py) (`ThresholdConfig`, `AlertLogEntry`), maintain a bounded, transition-deduplicated alert ring buffer (`AlertHistoryLog`) in `railmon/store/alert_log.py` composed into `TelemetryStore`, and render toggleable alert history views in both the TUI (`L` hotkey modal + `PAIR_TRAIN_CAREFUL`) and Web UI (`GET`/`HEAD` `/api/alerts` + Safety Center card). Any future external action hooks must enforce strict allowlists per [`.agents/rules/security-and-data-protection.md`](../../.agents/rules/security-and-data-protection.md).
- **Implementation Plan:** [`g-5-tiered-thresholds-and-alert-history-log-plan.md`](../plans/features/g-5-tiered-thresholds-and-alert-history-log-plan.md)

### G6. Diagnostic Report Command (`railmon doctor`)
- **Problem:** Environment bugs (missing `python3-curses`, non-UTF-8 locales, Braille font issues, SQLite WAL locks, upstream TLS/SSE reachability) require manual triage.
- **Design:** Add `railmon doctor [--json]` reporting Python version, OS, terminal size/encoding/color count, SQLite WAL status, and redacted config/connectivity checks.

### G7. Self-Documenting OpenAPI Schema (`/openapi.json`) (`[COMPLETED]`)
- **Problem:** `railmon serve` exposes 10+ REST, SSE, metrics, and GTFS-RT endpoints ([`railmon/http/web/handler.py`](../../railmon/http/web/handler.py)) with no machine-readable contract.
- **Design:** Serve an OpenAPI 3.1 JSON document at `/openapi.json` (with ETag/`HEAD` support) so clients and `http-api-contract-validator` can verify endpoint schemas automatically.
- **Implementation Plan:** [`g-7-openapi-schema-endpoint-plan.md`](../plans/features/g-7-openapi-schema-endpoint-plan.md)

### G8. Light-Background TUI Theme (`--theme light`) & `--compact` Layout (`[COMPLETED]`)
- **Problem:** [`railmon/tui/theme.py`](../../railmon/tui/theme.py) provides 5 themes (`azure`, `amber`, `matrix`, `solarized`, `monochrome`), none tuned specifically for white/light terminal backgrounds, and narrow `tmux` splits hit the `80x24` multi-pane floor quickly.
- **Design:** Add `ThemeProfile.LIGHT` (dark foregrounds on default/light background) and a `--compact` single-pane roster or map toggle.
- **Implementation Plan:** [`g-8-light-theme-and-compact-layout-plan.md`](../plans/features/g-8-light-theme-and-compact-layout-plan.md)
