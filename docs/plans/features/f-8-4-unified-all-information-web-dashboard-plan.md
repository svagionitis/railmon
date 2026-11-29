# Implementation Plan — F-8.4: Unified All-Information Single-Service Web Dashboard (`railmon serve`)

> **Status:** **COMPLETED** (2026-11-30)  
> **Builds On:** [`f-8-1-embedded-zero-dependency-web-map-daemon-plan.md`](./f-8-1-embedded-zero-dependency-web-map-daemon-plan.md) (Web Map Daemon), [`f-8-2-prometheus-openmetrics-operational-exporter-plan.md`](./f-8-2-prometheus-openmetrics-operational-exporter-plan.md) (OpenMetrics), [`f-8-3-gtfs-realtime-protocol-buffer-feed-exporter-plan.md`](./f-8-3-gtfs-realtime-protocol-buffer-feed-exporter-plan.md) (GTFS-RT v2.0), [`p0-15-desktop-notification-rce-and-web-spa-xss-fix-plan.md`](../fixes/p0/p0-15-desktop-notification-rce-and-web-spa-xss-fix-plan.md) (Strict CSP & DOM XSS Hardening), and [`p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md`](../fixes/p2/p2-9-m2-historical-repository-decomposition-and-lint-debt-plan.md) (`HistoricalRepository` Typed Composition)  
> **Target Package:** [`railmon/http/web/`](../../../railmon/http/web/) (Layer 3 — Pure Headless, Zero External Runtime Dependencies)  
> **Relevant Standards:** [`architecture.md`](../../../.agents/rules/architecture.md), [`security-and-data-protection.md`](../../../.agents/rules/security-and-data-protection.md), [`typing-and-static-analysis.md`](../../../.agents/rules/typing-and-static-analysis.md), [`misra-autosar-python.md`](../../../.agents/rules/misra-autosar-python.md), [`diagrams-and-visual-documentation.md`](../../../.agents/rules/diagrams-and-visual-documentation.md)

---

## 1. Executive Summary & Architectural Vision

`railmon serve` ([`WebMapServer`](../../../railmon/http/web/daemon.py)) already operates as a **single-process, zero-dependency HTTP service** unifying live/demo/replay SSE telemetry ingestion, SQLite WAL persistence, a Leaflet map SPA (`/`), REST JSON/GeoJSON endpoints, live browser SSE push (`/api/stream`), Prometheus/OpenMetrics (`/metrics`), and GTFS-Realtime v2.0 feeds (`/gtfs-rt/...`).

However, roughly half of `railmon`'s rich domain capabilities — **live train timetables & cab camera links (`F-6.2`, `F-7.1`)**, **station departure/proximity boards (`F-3.2`, `F-6.1`)**, **dedicated sensor-health & slow-order watchdog views (`F-5.2`, `F-5.3`)**, **SQLite historical analytics (`F-9.1` bottlenecks/dwell, `F-9.2` segment transit/ETA, corridor punctuality, trips/sessions/DB stats)**, **one-click CSV/GeoJSON downloads**, and **in-browser `/metrics` + `/gtfs-rt/` observability inspection** — are currently accessible only via the Curses TUI or CLI subcommands.

**F-8.4** upgrades `railmon serve` into a **single-service, all-information web control center** while preserving all core guarantees:
- **Single Process, Zero External Dependencies:** Runs anywhere Python 3.10+ runs (`python -m railmon serve [--demo | --record --db ... | --replay ...]`).
- **Strict 4-Layer Acyclicity (`ARCH-01` / `ARCH-02`):** `railmon.http.web` imports **only** `railmon.domain`, `railmon.topology`, `railmon.safety`, `railmon.store`, `railmon.storage`, and `railmon.http`. Upstream schedule fetching (`RailwayGovClient` / `MockTelemetryEngine`) is **dependency-injected** from Layer 4 ([`railmon/cli/commands/daemons.py`](../../../railmon/cli/commands/daemons.py)) via a `ScheduleFetcher` `Protocol` / callable (matching `GtfsRtMapper`'s existing pattern).
- **Read-Only, XSS-Safe, Nonce-CSP Hardened:** All endpoints remain strictly `GET` / `HEAD` / `OPTIONS` (`405` on mutating verbs), every dynamic HTML value is rendered via `textContent` / safe DOM builders (zero `innerHTML` with untrusted telemetry), and the SPA executes under a per-request cryptographic CSP nonce (`build_spa_csp_header`).
- **Modular Static Asset Layout:** Rather than expanding [`railmon/http/web/assets.py`](../../../railmon/http/web/assets.py) (currently `1,707` LOC), the upgraded multi-view SPA is organized into packaged static assets (`railmon/http/web/static/index.html`, `app.css`, `app.js`, and modular view scripts) loaded via `importlib.resources` and served with `ETag` + `gzip`.

---

## 2. System Architecture & Data Flow

### A. ASCII Architecture Diagram

```text
+------------------------------------------------------------------------------------+
|                    Single-Process Web Service: `railmon serve`                     |
|                     railmon/http/web/daemon.py (WebMapServer)                      |
+------------------------------------------------------------------------------------+
   |                      |                        |                        |
   | Live/Demo/Replay     | SQLite WAL (RO Pool)   | Injected Callback      | Embedded
   v                      v                        v                        v
+------------------+ +------------------+ +--------------------+ +-------------------+
| TelemetryStore   | | HistoricalRepo   | | ScheduleFetcher    | | MetricRegistry &  |
| (Layer 3 CoW)    | | (Layer 3 Typed)  | | (TTL Cache, DI     | | GtfsRtMapper /    |
| - Trains & Ghosts| | - Analytics      | |  from Layer 4 CLI) | | FeedCache         |
| - Conflicts      | | - Exporters      | | - Train timetables | | - /metrics        |
| - Sensor Health  | | - Trips/Sessions | | - Cab cam URLs     | | - /gtfs-rt/<feed> |
| - Overspeed      | | - DB Stats       | +--------------------+ +-------------------+
+------------------+ +------------------+            |                      |
          |                    |                     |                      |
          +--------------------+---------------------+----------------------+
                               |
                               v
+------------------------------------------------------------------------------------+
|            WebMapRequestHandler (railmon/http/web/handler.py + routers)            |
|  - / (Unified SPA)       - /api/stream (SSE)      - /api/trains, /api/conflicts    |
|  - /api/sensor-health    - /api/slow-orders       - /api/stations/<id>/board       |
|  - /api/schedules/train/<num>                     - /api/history/{trips,sessions,  |
|  - /api/analytics/{punctuality,dwell,bottlenecks,segments}        stats,train/<id>}|
|  - /api/export?format=geojson|csv                 - /api/health, /metrics, /gtfs-rt|
+------------------------------------------------------------------------------------+
                               |  HTTPS / HTTP (Gzip + ETag + Strict Nonce CSP)
                               v
+------------------------------------------------------------------------------------+
|            Browser Single-Page Control Center (6 Integrated Views)                 |
|  [1] Live Map & Fleet   [2] Train Inspector & Timetable   [3] Station Boards       |
|  [4] Safety Watchdogs   [5] Historical Analytics & Export [6] Feeds & Metrics      |
+------------------------------------------------------------------------------------+
```

### B. Mermaid Architecture Diagram

```mermaid
flowchart TD
    CLI["Layer 4: railmon serve\n(railmon/cli/commands/daemons.py)"]
    SRV["WebMapServer (Single Process)\nrailmon/http/web/daemon.py"]
    STORE["TelemetryStore\n(Trains, Ghosts, Conflicts, Health)"]
    REPO["HistoricalRepository (Read-Only WAL)\nAnalytics, Exporters, Trips, Stats"]
    SCHED["Injected ScheduleCache\n(Timetables + TTL Cache)"]
    OBS["MetricRegistry + GtfsRtMapper\n(/metrics & /gtfs-rt/*)"]
    HND["WebMapRequestHandler\n+ Modular API Routers"]
    SPA["Unified Web Control Center SPA\n(Map | Roster | Stations | Safety | Analytics | Ops)"]

    CLI -->|"starts & injects"| SRV
    SRV --> STORE
    SRV --> REPO
    SRV --> SCHED
    SRV --> OBS
    SRV --> HND
    HND -->|"SSE + REST JSON/GeoJSON/CSV"| SPA
```

---

## 3. Complete HTTP API Surface (Existing + New Endpoints)

### 3.1 Existing Endpoints (Preserved 100% Backwards-Compatible)
- `GET /`, `GET /index.html` — Embedded unified Web Control Center SPA (strict per-request CSP nonce).
- `GET /api/stream` — Live SSE stream (`trainPositions`, `conflicts`, `heartbeat`).
- `GET /api/trains` — Active live trains, scheduled ghosts, sensor health, overspeed status, and summary KPIs.
- `GET /api/tracks`, `/api/stations`, `/api/infrastructure`, `/api/speed-limits` — Canonical GIS & speed-limit datasets (ETag + Gzip).
- `GET /api/conflicts` — Active track conflict alerts (`CRITICAL`, `WARNING`, `ADVISORY`).
- `GET /api/history/train/<train_id>` — Per-train historical trajectory (in-memory breadcrumbs + SQLite fallback).
- `GET /api/health` — Daemon health, uptime, SSE client counters, recording/replay/DB availability flags.
- `GET /metrics` — Prometheus 0.0.4 & OpenMetrics 1.0.0 operational metrics.
- `GET /gtfs-rt/<feed>` — GTFS-Realtime v2.0 binary/JSON feeds (`vehicle-positions`, `trip-updates`, `alerts`, `feed`).

### 3.2 New Read-Only Endpoints to Add

| Endpoint | Backing Subsystem | Query Parameters | Response & Notes |
|---|---|---|---|
| `GET /static/<file>` | [`railmon/http/web/assets.py`](../../../railmon/http/web/assets.py) | — | Allowlisted static SPA assets (`app.css`, `app.js`, view modules) with `ETag`, `Cache-Control`, strict MIME types, and zero path traversal. |
| `GET /api/sensor-health` | `TelemetryStore` + `railmon/safety/sensor_health.py` | `state=` (optional filter: `DROPPED`, `FROZEN`, `STALE`, `TUNNEL`, `DWELL`, `HEALTHY`) | Summary counts by `SensorHealthState` + per-train assessment list (elapsed silence, static duration, displacement, tunnel/station context). |
| `GET /api/slow-orders` | `railmon/safety/speed.py` | `active_only=1` (default `1`), `corridor=` | Active Temporary Speed Restrictions (TSRs) + static corridor speed limits summary + currently overspeeding trains. |
| `GET /api/stations/<station_id>/board` | `TelemetryStore` + headless board calculator | `radius_km=80` (clamped `1..500`) | Approaching/at-station live & ghost trains sorted by Haversine distance with direction, kinematic ETA, delay, and station metadata (`404` if unknown station). |
| `GET /api/schedules/train/<train_number>` | Injected `ScheduleCache` (TTL `60s`, bounded `maxsize=128`) | — | Full intermediate stop timetable (Greek/English station names, scheduled vs actual times in `ATHENS_TZ`, platform, stop status) + cab camera stream link metadata (`F-7.1`). Returns `503` if offline/unavailable without crashing. |
| `GET /api/analytics/punctuality` | `HistoricalRepository.analytics` | `corridor=`, `start_date=`, `end_date=`, `threshold=5` | Corridor on-time percentage, mean/median/p95 delay, trip counts (`503` with `{"db_available": false}` if no `--db`/`--replay` attached). |
| `GET /api/analytics/dwell` | `HistoricalRepository.analytics` | `train_number=`, `start=`, `end=`, `min_dwell=60`, `limit=200` | Station dwell events & duration statistics. |
| `GET /api/analytics/bottlenecks` | `HistoricalRepository.analytics` | `start=`, `end=`, `min_dwell=60`, `limit=50` | Station bottleneck ranking (p50/p90/p95 dwell, affected trains, delay contribution). |
| `GET /api/analytics/segments` | `HistoricalRepository.analytics` | `corridor=`, `start=`, `end=`, `limit=100` | Inter-station segment transit times (mean/p50/p90 speed & duration). |
| `GET /api/history/trips` | `HistoricalRepository` | `date=`, `corridor=`, `limit=100` | Recorded trips summary table. |
| `GET /api/history/sessions` | `HistoricalRepository` | `limit=50` | Recording session audit log. |
| `GET /api/history/stats` | `HistoricalRepository` | — | SQLite database size, row counts, earliest/latest timestamps, WAL status. |
| `GET /api/export` | `HistoricalRepository.exporters` | `format=geojson\|csv`, `train_number=`, `start=`, `end=`, `query_type=telemetry\|punctuality\|dwell\|trips` | Streaming downloadable RFC 7946 GeoJSON (`allow_nan=False`) or formula-injection-sanitized CSV with `Content-Disposition: attachment; filename="..."` (sanitized via `sanitize_train_identifier`). |
| `GET /api/metrics/summary` | `WebMapServer.metric_registry` | — | Compact JSON projection of key operational counters (active trains, conflict counts, SSE drops, DB rows, uptime) for the Observability UI tab without forcing the browser to parse OpenMetrics text. |

> **Database Attachment Policy:** `railmon serve` should accept `--db <path>` **even without `--record`** (read-only historical browsing mode!) as well as `--record --db <path>` and `--replay <path>`. When a valid SQLite database exists at `db_path` or `replay_db`, `WebMapServer` opens a read-only `Database(path, read_only=True)` + `HistoricalRepository` and exposes `db_available: true` in `/api/health`; when absent, analytics/history/export endpoints return structured `503 Service Unavailable` JSON and the UI displays an informative "Attach `--db` or `--record` to enable historical analytics" empty state.

---

## 4. Phased Implementation Plan

### Phase 1 — Backend Architecture, Modular Routers & Read-Only Repository Wiring — **[COMPLETED — [`f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md`](./f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md)]**
1. **Decompose `railmon/http/web/` handlers to stay well under `max-complexity = 20`:**
   - Create [`railmon/http/web/boards.py`](../../../railmon/http/web/boards.py) (headless station proximity/departure board calculator using only `railmon.topology` + `railmon.store` — zero `railmon.tui` dependency; `railmon/tui/renderer.py` can optionally delegate to it later to stay DRY).
   - Create [`railmon/http/web/analytics_api.py`](../../../railmon/http/web/analytics_api.py) (typed handler functions for `/api/analytics/*`, `/api/history/*`, and `/api/export` with strict query-parameter validation, clamping `limit <= 1000`, ISO timestamp parsing, and RFC 7946 / CSV streaming).
   - Create [`railmon/http/web/live_api.py`](../../../railmon/http/web/live_api.py) (typed handler functions for `/api/sensor-health`, `/api/slow-orders`, `/api/stations/<id>/board`, `/api/schedules/train/<num>`, and `/api/metrics/summary`).
2. **Extend [`WebMapServer`](../../../railmon/http/web/daemon.py) & [`ServerConfig`](../../../railmon/http/web/models.py):**
   - Accept optional `schedule_fetcher: Optional[Callable[[str], Optional[Dict[str, Any]]]] = None` and wrap it in a thread-safe TTL cache (e.g., `60s` TTL, `maxsize=128`, `time.monotonic()`).
   - Open an optional read-only `Database` + `HistoricalRepository` when `config.db_path` (if file exists) or `config.replay_db` is configured; close cleanly in `WebMapServer.stop()`.
   - Update [`railmon/cli/commands/daemons.py`](../../../railmon/cli/commands/daemons.py) (`run_serve_mode`) to inject `_make_sched_fetcher(...)` (already implemented for GTFS-RT!) and pass `db_path` whenever `--db` exists on disk (even without `--record`).
3. **Wire routes in [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py):**
   - Add dispatch branches for all new endpoints while keeping `_dispatch()` clean (CC <= 15) via route-prefix delegation to `live_api.py` and `analytics_api.py`.
   - Enforce strict `allow_nan=False` JSON serialization, `ETag` + `gzip` support, and `400`/`404`/`503` error envelopes.

---

### Phase 2 — Modular Packaged Static Assets & CSP-Safe Frontend Shell — **[COMPLETED — [`f-8-4-phase-2-static-assets-and-csp-frontend-shell-plan.md`](./f-8-4-phase-2-static-assets-and-csp-frontend-shell-plan.md)]**
1. **Package static frontend files under `railmon/http/web/static/`:**
   - Add `railmon/http/web/static/__init__.py` (or package data `"railmon.http.web.static" = ["*.html", "*.css", "*.js"]` in [`pyproject.toml`](../../../pyproject.toml)) and serve them via allowlisted `GET /static/<filename>` in [`railmon/http/web/assets.py`](../../../railmon/http/web/assets.py).
   - Update `build_spa_csp_header()` in [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py#L29) to keep strict nonce-based `script-src` + `'self'` for `/static/*.js` and `/static/*.css` (still zero `unsafe-inline` scripts, zero `eval`).
2. **Build the Unified App Shell (`index.html`, `app.css`, `app.js`):**
   - **Top Status Bar:** Live connection badge (`LIVE` / `DEMO` / `REPLAY` / `RECONNECTING`), active train & ghost counts, active alert pill (conflicts + drops/freezes + overspeeds), Athens local clock (`EET/EEST`), recording badge, and theme switcher (Dark / Light / High-Contrast).
   - **Left Navigation Rail (6 Tabs, URL-hash routable `#map`, `#fleet`, `#stations`, `#safety`, `#analytics`, `#ops`):**
     - Deep-linking support (`#map?train=IC52`, `#stations?id=athens`) so operators can share URLs directly.
   - **Shared SSE State Store (`app.js`):** Single `EventSource("/api/stream")` connection with exponential backoff reconnection, hydrating all active views in real time without redundant polling.

---

### Phase 3 — Six Integrated Dashboard Views (Zero-Dependency Vanilla JS + Canvas/SVG) — **[COMPLETED — [`f-8-4-phase-3-six-integrated-dashboard-views-plan.md`](./f-8-4-phase-3-six-integrated-dashboard-views-plan.md)]**
1. **View 1 — Live Map & Fleet Roster (`#map` & `#fleet`):**
   - Enhanced Leaflet map with toggleable layers: tracks (uniform or corridor-colored), stations (all / hubs / off), tunnels/bridges/signals, speed-limit zones & active TSRs, live trains, scheduled ghosts, and historical breadcrumb trails.
   - Docked searchable/sortable Fleet Roster (sort by Train ID, Speed, Delay, Corridor; filter by corridor presets or free-text search; click to fly-to & follow train).
   - Slide-over **Train Inspector Drawer** showing full telemetry, inline SVG speed sparkline, WGS84 coordinates & chainage, next-station distance/ETA, active conflict/sensor-health badge, **Live Timetable tab** (`/api/schedules/train/<num>`), **Cab Camera launcher** (safe `https://` validated external link), and one-click **Export Trajectory (GeoJSON / CSV)**.
2. **View 2 — Station Departure & Proximity Boards (`#stations`):**
   - Station selector (searchable by Greek/English name or corridor) + click-from-map integration.
   - Live departure/proximity board (`/api/stations/<id>/board`) displaying approaching & at-station trains, heading, distance, kinematic ETA, delay badge, and ghost runs.
3. **View 3 — Safety & Watchdogs Center (`#safety`):**
   - Three live cards + filterable tables:
     - **Track Conflicts (`/api/conflicts`):** Severity (`CRITICAL`/`WARNING`/`ADVISORY`), train pair, corridor, distance, closing speed, TTC.
     - **Sensor Health (`/api/sensor-health`):** Telemetry drops, frozen sensors, stale signals, tunnel transits, station dwells.
     - **Speed Enforcement & Slow Orders (`/api/slow-orders`):** Active overspeed violations + active TSR slow-order zones with map jump links.
4. **View 4 — Historical Analytics & Data Export (`#analytics`):**
   - Powered by SQLite `HistoricalRepository` (graceful empty state if no DB attached):
     - **Corridor Punctuality:** KPI cards + lightweight pure-SVG bar charts (`/api/analytics/punctuality`).
     - **Station Bottlenecks & Dwell (`F-9.1`):** Ranked table + p50/p90/p95 dwell bars (`/api/analytics/bottlenecks`, `/api/analytics/dwell`).
     - **Segment Transit & Speed Profiles (`F-9.2`):** Inter-station transit table (`/api/analytics/segments`).
     - **Trips, Sessions & Export Builder:** Filter by train/date/corridor and download RFC 7946 GeoJSON or CSV (`/api/export`).
5. **View 5 — Operational Observability & Open Standards (`#ops`):**
   - Live server health (`/api/health`: uptime, SSE clients, dropped frames, DB stats), operational KPIs (`/api/metrics/summary`), raw `/metrics` link, and interactive **GTFS-Realtime v2.0 Feed Explorer** (`/gtfs-rt/feed?format=json`, `/gtfs-rt/vehicle-positions`, `/gtfs-rt/trip-updates`, `/gtfs-rt/alerts`).

---

### Phase 4 — Security, Performance & Comprehensive Automated Tests — **[COMPLETED — [`f-8-4-phase-4-security-performance-and-e2e-verification-plan.md`](./f-8-4-phase-4-security-performance-and-e2e-verification-plan.md)]**
1. **Security & Hardening Audit:**
   - Verify every new static asset route uses strict basename allowlisting (no `..` or symlink traversal).
   - Verify zero `innerHTML` sinks with untrusted API fields across all JS modules (DOM construction via `document.createElement` + `textContent`).
   - Verify CSV exports pass formula-injection sanitization (`=`, `+`, `-`, `@` prefix neutralization) and `Content-Disposition` filename sanitization.
   - Verify bounded query limits (`limit <= 1000`), finite JSON (`allow_nan=False`), and Host-header / opt-in CORS enforcement across all new endpoints.
2. **Automated Test Suite (`tests/test_web_dashboard_api.py` + `tests/test_server_assets.py`):**
   - **`TC-WEB-ALL-01`:** `/api/sensor-health` & `/api/slow-orders` return exact schema, state filters, and active TSRs.
   - **`TC-WEB-ALL-02`:** `/api/stations/<id>/board` returns sorted proximity/departure entries (`404` on unknown ID, clamped `radius_km`).
   - **`TC-WEB-ALL-03`:** `/api/schedules/train/<num>` uses injected TTL cache, returns `503` gracefully when unavailable, and never leaks secrets/tracebacks.
   - **`TC-WEB-ALL-04`:** `/api/analytics/*`, `/api/history/{trips,sessions,stats}`, and `/api/export?format=geojson|csv` return valid data when `--db` is attached (tested on temp SQLite WAL DB) and clean `503` when no DB is configured.
   - **`TC-WEB-ALL-05`:** `/static/<file>` serves allowlisted assets with `ETag` + `gzip`, rejects path traversal (`../`, URL-encoded `%2e%2e`) with `400`/`404`, and `/` includes strict CSP nonce with zero unsafe inline scripts.
   - **`TC-WEB-ALL-06`:** Headless `--no-deps` wheel smoke test confirms `railmon/http/web/static/*` assets are packaged and loadable via `importlib.resources` outside the repo root, and all AST/safety/typing gates (`check_architecture.py --strict`, `safety_ast_audit.py --strict`, `mypy --strict`, `refactor_dedup_audit.py --strict`) pass with **0 violations**.

---

## 5. Verification Matrix & Acceptance Criteria

| Check ID | Command / Verification | Pass Criteria |
|---|---|---|
| `TC-WEB-ALL-01..05` | `python -m unittest tests/test_web_dashboard_api.py tests/test_server_assets.py tests/test_server_daemon.py -v` | 100% pass across all new live, station, schedule, analytics, export, and static-asset endpoints. |
| `TC-WEB-ALL-06` | `python scripts/check_architecture.py --strict` + `safety_ast_audit.py --strict` + `refactor_dedup_audit.py --strict` | **0** layer violations (`railmon.http` still has zero `railmon.tui` / `railmon.ingestion` imports), **0** CC > 20 functions, **0** dedup findings. |
| `TC-WEB-ALL-07` | `mypy --strict railmon/http/web/boards.py railmon/http/web/live_api.py railmon/http/web/analytics_api.py` | **0** strict typing errors on all new web API modules. |
| `TC-WEB-ALL-08` | `python -m railmon serve --demo --record --db /tmp/test_dash.db --port 8080` + live browser walkthrough | Single process serves all 6 dashboard views with live SSE updates, zero console/CSP errors, and working GeoJSON/CSV downloads. |

---

## 6. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `feat(web): add headless station board, sensor-health, slow-order, and schedule API routers (F-8.4)` | Phase 1 (`railmon/http/web/boards.py`, `railmon/http/web/live_api.py`, `railmon/http/web/daemon.py`, `railmon/http/web/handler.py`, `railmon/cli/commands/daemons.py`) |
| 2 | `feat(web): expose read-only SQLite historical analytics, history, and GeoJSON/CSV export APIs (F-8.4)` | Phase 1 (`railmon/http/web/analytics_api.py`, `railmon/http/web/daemon.py`, `railmon/http/web/handler.py`, `railmon/http/web/models.py`) |
| 3 | `feat(web): package modular zero-dependency SPA assets and unified 6-view control center UI (F-8.4)` | Phases 2 & 3 (`railmon/http/web/static/*`, `railmon/http/web/assets.py`, `pyproject.toml`) |
| 4 | `test(web): add F-8.4 API, CSP/XSS, traversal, export, and wheel packaging test suite` | Phase 4 (`tests/test_web_dashboard_api.py`, `tests/test_server_assets.py`) |
| 5 | `docs(features): mark F-8.4 unified all-information web dashboard plan as completed` | Docs sync (`docs/plans/features/f-8-4-unified-all-information-web-dashboard-plan.md`, `docs/README.md`) |
