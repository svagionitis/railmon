# Implementation Plan — F-8.4 Phase 4: Security, Performance & Comprehensive Automated Verification

> **Status:** **COMPLETED** (2026-11-30)  
> **Parent Plan:** [`f-8-4-unified-all-information-web-dashboard-plan.md`](./f-8-4-unified-all-information-web-dashboard-plan.md) (Section 4 — Phase 4)  
> **Prerequisites:** [`f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md`](./f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md) (**COMPLETED**), [`f-8-4-phase-2-static-assets-and-csp-frontend-shell-plan.md`](./f-8-4-phase-2-static-assets-and-csp-frontend-shell-plan.md) (**COMPLETED**), [`f-8-4-phase-3-six-integrated-dashboard-views-plan.md`](./f-8-4-phase-3-six-integrated-dashboard-views-plan.md) (**COMPLETED**)  
> **Target Files:** `tests/test_web_security_hardening.py` + [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) + [`docs/`](../../README.md)  
> **Relevant Standards:** [`security-and-data-protection.md`](../../../.agents/rules/security-and-data-protection.md), [`testing.md`](../../../.agents/rules/testing.md), [`typing-and-static-analysis.md`](../../../.agents/rules/typing-and-static-analysis.md), [`supply-chain-and-ci-hygiene.md`](../../../.agents/rules/supply-chain-and-ci-hygiene.md)

---

## 1. Goal & Scope

Phases 1–3 delivered the complete single-service web backend (`boards.py`, `live_api.py`, `analytics_api.py`, `static_assets.py`), the CSP-safe 6-tab shell, and all six zero-dependency dashboard views (`#map`, `#fleet`, `#stations`, `#safety`, `#analytics`, `#ops`).

**Phase 4** hardens and verifies the entire F-8.4 surface under adversarial security inputs, multi-threaded concurrent load, strict static typing/AST governance, and isolated wheel packaging — closing out **F-8.4** for production readiness.

### Verification Pillars
1. **Adversarial Security & Input Validation:** Host-header DNS rebinding rejection (`421`/`400`), opt-in CORS default-off enforcement, CSV formula-injection & `Content-Disposition` CRLF/quote neutralization, strict `allow_nan=False` + bounded query parameter rejection (`400`), path-traversal blocking, and static DOM-XSS sink audit (`innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, `new Function`).
2. **Concurrency, Caching & Resource Hygiene:** Multi-threaded stress test (24 concurrent requests across live, static, schedule, and read-only SQLite analytics endpoints), `ETag`/`304`/`gzip` efficiency, latency budgets, and zero unclosed SQLite/socket handles on `WebMapServer.stop()`.
3. **CI Typing & Wheel Packaging Ratchet:** Add all 4 new F-8.4 Python modules (`railmon/http/web/boards.py`, `live_api.py`, `analytics_api.py`, `static_assets.py`) to the CI `mypy --strict` gate in [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml) and verify all 11 packaged static assets in the wheel smoke check.
4. **Master Plan Closure:** Mark Phase 4 and the parent F-8.4 plan **COMPLETED** once all `TC-F84-P4-01`–`TC-F84-P4-06` gates pass.

---

## 2. Security & Performance Verification Architecture

### A. ASCII Diagram

```text
  +-------------------------------------------------------------------------------+
  |                F-8.4 Phase 4 Automated Verification Matrix                    |
  +-------------------------------------------------------------------------------+
          |                             |                             |
          v                             v                             v
  +-----------------------+   +-----------------------+   +-----------------------+
  | Security & Boundary   |   | Concurrency & Perf    |   | CI Typing & Wheel     |
  | (TC-F84-P4-01..03)    |   | (TC-F84-P4-04..05)    |   | (TC-F84-P4-06)        |
  | - Host DNS rebinding  |   | - 24-thread burst     |   | - mypy --strict on    |
  | - CORS default-off    |   |   across live/RO-DB/  |   |   4 new web modules   |
  | - CSV/CRLF injection  |   |   static/schedule     |   | - 11 static assets in |
  | - NaN/Inf/limit=99999 |   | - p95 latency budget  |   |   wheel smoke check   |
  | - Zero DOM-XSS sinks  |   | - Zero DB/socket leak |   | - check_arch + safety |
  +-----------------------+   +-----------------------+   +-----------------------+
```

### B. Mermaid Diagram

```mermaid
flowchart LR
    SEC["Security Suite\nHost / CORS / CSV / CRLF / NaN / XSS"]
    PERF["Concurrency & Perf Suite\n24-Thread Burst / TTL Cache / Teardown"]
    CI["CI & Packaging Ratchet\nmypy --strict + 11 Wheel Assets + AST Gates"]
    GATE["F-8.4 Production Ready\n(All 4 Phases Verified)"]

    SEC --> GATE
    PERF --> GATE
    CI --> GATE
```

---

## 3. Detailed Workstream Breakdown

### Workstream 1 — Security & Adversarial Boundary Test Suite (`tests/test_web_security_hardening.py`)
1. **Create [`tests/test_web_security_hardening.py`](../../../tests/test_web_security_hardening.py)** (`TC-F84-P4-01`–`TC-F84-P4-05`):
   - **`TC-F84-P4-01` (Host-Header DNS Rebinding & Opt-In CORS):**
     - Send `Host: attacker.evil` to `/api/sensor-health`, `/api/slow-orders`, `/api/stations/Athens/board`, `/api/schedules/train/IC52`, `/api/analytics/punctuality`, `/api/export?format=csv&query_type=trips`, and `/static/shell.js`; assert every route rejects with `400` or `421`.
     - Assert `Access-Control-Allow-Origin` is **absent** when `cors_enabled=False` (default) and present (`*`) only when `cors_enabled=True`.
   - **`TC-F84-P4-02` (Header Injection, CSV Formula Injection & Invalid Query Bounds):**
     - Probe `/api/export?format=csv&query_type=telemetry&train_number=...` with formula prefixes (`=CMD()`, `+1+1`, `-2`, `@SUM`) and verify CSV cells are neutralized; probe CRLF/quote strings (`IC52%0d%0aX-Injected:1`) and verify `Content-Disposition` never contains `\r`, `\n`, or raw quotes.
     - Probe invalid/out-of-range query bounds (`limit=0`, `limit=999999`, `min_dwell=-1`, `radius_km=nan`, `radius_km=inf`, `speed_threshold=nan`, `threshold=-5`) and assert clean `400` JSON errors with zero `500` responses.
   - **`TC-F84-P4-03` (Comprehensive Security Headers & Zero DOM-XSS Sinks):**
     - Assert `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Content-Security-Policy` on all new F-8.4 endpoints (live, analytics, export, static, root).
     - Scan all 9 JS files in `railmon/http/web/static/*.js` for forbidden DOM-XSS sinks (`innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval(`, `new Function`).
   - **`TC-F84-P4-04` (24-Thread Concurrency Burst & Read-Only SQLite Lock Freedom):**
     - Launch 24 concurrent worker threads querying `/`, `/static/views.css`, `/api/sensor-health`, `/api/stations/Athens/board`, `/api/schedules/train/IC52`, `/api/analytics/punctuality`, and `/api/history/stats` simultaneously against a live `WebMapServer` backed by a seeded SQLite WAL database.
     - Assert 100% `200 OK` responses, zero `sqlite3.OperationalError` errors, bounded `WebScheduleCache` invocations, and `p95` response latency `< 1.0s` (generous for loaded CI runners).
   - **`TC-F84-P4-05` (Clean Lifecycle Teardown & Zero Resource Leaks):**
     - Start and stop `WebMapServer` with an attached read-only SQLite WAL database; verify `server._ro_db is None` after `stop()`, the temp SQLite directory deletes cleanly on Windows without `PermissionError` (proving zero open file handles), and `server.is_running` is `False`.

---

### Workstream 2 — CI Typing Ratchet & Full Wheel Asset Assertion
1. **[`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml):**
   - Expand `Mypy Strict Type Check (Tier-1 Ratchet)` to include the 4 new F-8.4 modules:
     `railmon/http/web/boards.py railmon/http/web/live_api.py railmon/http/web/analytics_api.py railmon/http/web/static_assets.py`.
   - Expand `packaging-headless-smoke` wheel assertion to verify both `railmon/http/web/static/views.css` and `railmon/http/web/static/view_analytics.js` alongside `shell.js`.
2. **[`tests/test_architecture_layers.py`](../../../tests/test_architecture_layers.py):**
   - Verify `TC-M3-04` still passes cleanly after the `ci.yml` update.

---

### Workstream 3 — Master Plan & Documentation Closure
1. Update [`f-8-4-phase-4-security-performance-and-e2e-verification-plan.md`](./f-8-4-phase-4-security-performance-and-e2e-verification-plan.md) status to **COMPLETED**.
2. Update [`f-8-4-unified-all-information-web-dashboard-plan.md`](./f-8-4-unified-all-information-web-dashboard-plan.md) Phase 4 and overall status to **COMPLETED**.
3. Update [`docs/README.md`](../../README.md) with `[COMPLETED]` badges for both `F-8.4` and `F-8.4 Phase 4`.

---

## 4. Verification Matrix & Acceptance Criteria

| Check ID | Command / Verification | Pass Criteria |
|---|---|---|
| `TC-F84-P4-01..05` | `python -m unittest tests/test_web_security_hardening.py -v` | 100% pass across Host/CORS, CSV/CRLF/NaN bounds, XSS/headers, 24-thread concurrency, and clean DB teardown. |
| `TC-F84-P4-06` | `python -m unittest tests/test_web_dashboard_api.py tests/test_web_static_shell.py tests/test_server_assets.py tests/test_architecture_layers.py -q` | 100% pass across all F-8.4 Phase 1–4 tests and architecture/CI policy tests. |
| `TC-F84-P4-07` | `python scripts/check_architecture.py --strict` + `safety_ast_audit.py --strict` + `safety_ast_audit.py --advisory --max-advisory 35` + `refactor_dedup_audit.py --strict` | **0** architecture, safety, or dedup violations; advisory count `<= 35`. |

---

## 5. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `test(web,security): add F-8.4 Phase 4 security, concurrency, and resource teardown suite` | Workstream 1 (`tests/test_web_security_hardening.py`) |
| 2 | `ci(typing,packaging): ratchet mypy --strict and wheel smoke checks for F-8.4 web modules` | Workstream 2 (`.github/workflows/ci.yml`) |
| 3 | `docs(features): mark F-8.4 unified web dashboard and Phase 4 verification as completed` | Workstream 3 (`docs/plans/features/f-8-4-phase-4-security-performance-and-e2e-verification-plan.md`, `docs/plans/features/f-8-4-unified-all-information-web-dashboard-plan.md`, `docs/README.md`) |
