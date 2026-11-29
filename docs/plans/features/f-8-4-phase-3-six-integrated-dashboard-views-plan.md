# Implementation Plan — F-8.4 Phase 3: Six Integrated Dashboard Views (Zero-Dependency Vanilla JS + Pure SVG)

> **Status:** **COMPLETED** (2026-11-29)  
> **Parent Plan:** [`f-8-4-unified-all-information-web-dashboard-plan.md`](./f-8-4-unified-all-information-web-dashboard-plan.md) (Section 4 — Phase 3)  
> **Prerequisites:** [`f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md`](./f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md) (**COMPLETED**), [`f-8-4-phase-2-static-assets-and-csp-frontend-shell-plan.md`](./f-8-4-phase-2-static-assets-and-csp-frontend-shell-plan.md) (**COMPLETED**)  
> **Target Package:** `railmon/http/web/static/` + [`railmon/http/web/static_assets.py`](../../../railmon/http/web/static_assets.py) + [`railmon/http/web/assets.py`](../../../railmon/http/web/assets.py)  
> **Security & Governance Constraints:** Pure vanilla ES6+ JS + CSS + SVG (`createElementNS` only), zero npm/bundler/external CDN dependencies beyond existing Leaflet, zero `.innerHTML =`, zero `document.write(`, zero `eval(`, per-request CSP nonce on every `<script>` tag, strict `STATIC_ASSET_MIME` basename allowlist, and 100% backwards compatibility with `tests/test_server_assets.py` & `tests/test_web_static_shell.py`.

---

## 1. Goal & Scope

Phase 1 exposed all live operational, station board, timetable, SQLite analytics, export, and observability endpoints. Phase 2 built the allowlisted `importlib.resources` static asset pipeline and the CSP-hardened 6-tab shell (`RailmonDOM`, `RailmonStore`, `RailmonRouter`, `shell.js`).

**Phase 3** replaces the 5 Phase 2 placeholder panels (`#fleet`, `#stations`, `#safety`, `#analytics`, `#ops`) with full, interactive, real-time control-center views — plus a slide-over Train Timetable & Export Drawer — turning `railmon serve` into a complete all-information web interface.

### Phase 3 Packaged Assets (`railmon/http/web/static/`)
| Asset File | Route / Role | Backend APIs Consumed |
|---|---|---|
| `views.css` | Shared responsive KPI cards, sortable tables, severity badges, SVG bar charts, filter bars, slide-over timetable drawer | — |
| `view_fleet.js` | `#fleet` full-width searchable/sortable Fleet Roster (live + ghosts) + slide-over Train Inspector & Timetable Drawer | `RailmonStore` (`/api/trains`, `/api/stream`), `/api/schedules/train/<num>`, `/api/export` |
| `view_stations.js` | `#stations` searchable station picker + live Station Departure & Proximity Board with configurable radius | `/api/stations`, `/api/stations/<id>/board?radius_km=...` |
| `view_safety.js` | `#safety` Safety & Watchdogs Center: KPI cards + filterable Conflicts, Sensor Health & Slow Orders / Overspeed tables | `/api/conflicts`, `/api/sensor-health?state=...`, `/api/slow-orders` |
| `view_analytics.js` | `#analytics` SQLite Historical Analytics (Punctuality + pure-SVG bars, Bottlenecks + dwell bars, Segment Transit, Trips) & Export Builder | `/api/analytics/{punctuality,bottlenecks,segments}`, `/api/history/trips`, `/api/export` |
| `view_ops.js` | `#ops` Daemon Health, SQLite DB Stats, OpenMetrics Summary table & interactive GTFS-Realtime v2.0 Feed Explorer | `/api/health`, `/api/history/stats`, `/api/metrics/summary`, `/metrics`, `/gtfs-rt/*` |

---

## 2. View Registration & Live Data Flow

### A. ASCII Diagram

```text
  RailmonStore (store.js — Single EventSource("/api/stream") + /api/health)
     |
     +---> subscribe() ---> RailmonRouter (router.js — Active Tab Only)
                               |
       +-----------+-----------+-----------+-----------+-----------+
       v           v           v           v           v           v
   [#map]      [#fleet]   [#stations]  [#safety]  [#analytics]  [#ops]
   Existing    view_fleet  view_stn    view_safe   view_anl    view_ops
   Leaflet +   Table +     Station     Conflicts   Punctuality Health +
   Sidebar     Timetable   Picker +    Sensor      Bottlenecks Metrics +
               Drawer +    Proximity   Health +    Segments +  GTFS-RT
               Export      Board       Slow Orders Export CSV  Explorer
```

### B. Mermaid Diagram

```mermaid
flowchart TD
    STORE["RailmonStore (store.js)\nLive SSE + /api/health Capabilities"]
    RTR["RailmonRouter (router.js)\nHash Routes + Deep Links"]
    DOM["RailmonDOM (dom_utils.js)\ntextContent + createElementNS(SVG)"]

    V1["#map\nExisting Leaflet Map + Roster"]
    V2["#fleet (view_fleet.js)\nSearch/Sort Table + Timetable Drawer"]
    V3["#stations (view_stations.js)\nStation Picker + Live Board"]
    V4["#safety (view_safety.js)\nConflicts + Sensor Health + TSRs"]
    V5["#analytics (view_analytics.js)\nPunctuality + Bottlenecks + Export"]
    V6["#ops (view_ops.js)\nHealth + Metrics + GTFS-RT Explorer"]

    STORE --> RTR
    RTR --> V1
    RTR --> V2
    RTR --> V3
    RTR --> V4
    RTR --> V5
    RTR --> V6
    DOM -.-> V2
    DOM -.-> V3
    DOM -.-> V4
    DOM -.-> V5
    DOM -.-> V6
```

---

## 3. Detailed Workstream Breakdown

### Workstream 1 — Shared View Styles & SVG Helpers (`views.css`, `dom_utils.js`)
1. **`railmon/http/web/static/views.css`:**
   - Responsive `.kpi-grid` (`repeat(auto-fit, minmax(170px, 1fr))`), `.dash-card`, `.dash-toolbar`, `.dash-table` (sticky header, zebra rows, hover highlight, horizontal scroll on narrow screens).
   - Semantic pill badges (`.badge-ok`, `.badge-warn`, `.badge-danger`, `.badge-info`, `.badge-muted`) using `--shell-*` CSS custom properties so all 3 themes (`dark`, `light`, `high-contrast`) stay legible.
   - Slide-over `.drawer-backdrop` / `.train-drawer` for the Timetable & Export Inspector.
   - Pure-SVG `.svg-bar-row` horizontal bar chart styling.
2. **`railmon/http/web/static/dom_utils.js`:**
   - Add `svgBar(pct, label, colorVar)` helper building `<svg>` via `document.createElementNS("http://www.w3.org/2000/svg", ...)` (zero `innerHTML`).
   - Add `fetchJsonSafe(url)` helper returning `{ ok, status, data }` cleanly without uncaught promise rejections.

---

### Workstream 2 — Fleet Roster & Timetable Drawer (`view_fleet.js`) + Station Boards (`view_stations.js`)
1. **`railmon/http/web/static/view_fleet.js`:**
   - Registers on `RailmonRouter.registerView('fleet', { onMount })` and subscribes to `RailmonStore`.
   - Toolbar: search input (ID / train number / origin / destination / next station), sort selector (`train_number`, `speed`, `delay`), "Include Scheduled Ghosts" checkbox, and live row count.
   - Table columns: Train No, Type, Route (`origin -> destination`), Next Station, Speed (km/h), Delay (m), Sensor/Conflict badge, Actions (`Timetable`, `Map`).
   - Clicking `Timetable` (or a row) opens the slide-over **Train Inspector & Timetable Drawer**:
     - Fetches `/api/schedules/train/<num>`, displays intermediate stop rows (`stopSequence`, station name, scheduled/actual times, platform, status), cab camera indicator, and one-click download links for `/api/export?format=geojson&train_number=<num>` and `/api/export?format=csv&query_type=telemetry&train_number=<num>` (disabled with tooltip when `dbAvailable` is `false`).
2. **`railmon/http/web/static/view_stations.js`:**
   - Registers on `RailmonRouter.registerView('stations', { onMount })`.
   - Fetches `/api/stations` once to populate a searchable station dropdown (hubs first, then alphabetical) and honors `#stations?id=<station_id>` deep links.
   - Toolbar: station selector, radius selector (`25`, `50`, `80`, `150`, `250 km`), and `Refresh` button.
   - Fetches `/api/stations/<id>/board?radius_km=...` and renders station metadata card (Greek/English name, corridor, WGS84 coords) + live/ghost approaching train board (`Train`, `Dir`, `Dist`, `ETA`, `Speed`, `Delay`, `Status`).

---

### Workstream 3 — Safety Center (`view_safety.js`), Historical Analytics (`view_analytics.js`) & Ops Explorer (`view_ops.js`)
1. **`railmon/http/web/static/view_safety.js`:**
   - Registers on `RailmonRouter.registerView('safety', { onMount })` and refreshes on mount + `Refresh` click + periodic/SSE updates.
   - Top KPI row: Active Conflicts, Dropped/Frozen Sensors, Active TSR Slow Orders, Overspeeding Trains.
   - Section A — **Track Conflicts** (`/api/conflicts`): severity badge, type, train pair, corridor, distance (km), TTC.
   - Section B — **Sensor Health** (`/api/sensor-health`): state filter pills (`ALL`, `DROPPED`, `FROZEN`, `STALE`, `TUNNEL`, `STATION_DWELL`, `HEALTHY`) + assessment table.
   - Section C — **Speed Enforcement & Slow Orders** (`/api/slow-orders`): active overspeed violations table + active TSR slow-order table.
2. **`railmon/http/web/static/view_analytics.js`:**
   - Registers on `RailmonRouter.registerView('analytics', { onMount })`.
   - Checks `RailmonStore.getState().capabilities.dbAvailable`; if `false`, renders a clear informational card (`Start railmon serve with --db, --record, or --replay to unlock SQLite historical analytics and exports`).
   - When `true`, fetches in parallel:
     - `/api/analytics/punctuality` -> Corridor punctuality table with pure-SVG on-time percentage bars.
     - `/api/analytics/bottlenecks` -> Ranked station bottlenecks table with pure-SVG p90 dwell bars.
     - `/api/analytics/segments` -> Inter-station segment transit times table.
     - `/api/history/trips` -> Recorded trips table.
   - Includes a **Data Export Builder** card (format `geojson`/`csv`, query type `telemetry`/`punctuality`/`dwell`/`trips`, optional train number / corridor / date) that builds a safe `/api/export?...` download link.
3. **`railmon/http/web/static/view_ops.js`:**
   - Registers on `RailmonRouter.registerView('ops', { onMount })`.
   - Section A — **Daemon Health & SQLite DB Stats** (`/api/health` + `/api/history/stats` when `dbAvailable`): uptime, SSE clients, dropped frames, HTTP connection pool usage, DB size & row counts.
   - Section B — **Operational Metrics Summary** (`/api/metrics/summary` + direct link to raw `/metrics`).
   - Section C — **GTFS-Realtime v2.0 Feed Explorer**: direct links to `/gtfs-rt/vehicle-positions`, `/gtfs-rt/trip-updates`, `/gtfs-rt/alerts`, `/gtfs-rt/feed`, plus an interactive `Preview JSON Feed` button fetching `/gtfs-rt/feed?format=json` and rendering formatted JSON safely in a `<pre>` via `textContent`.

---

### Workstream 4 — Wiring, Allowlist Update & Tests
1. **[`railmon/http/web/static_assets.py`](../../../railmon/http/web/static_assets.py):**
   - Add `views.css`, `view_fleet.js`, `view_stations.js`, `view_safety.js`, `view_analytics.js`, and `view_ops.js` to `STATIC_ASSET_MIME`.
2. **[`railmon/http/web/assets.py`](../../../railmon/http/web/assets.py):**
   - Add `<link rel="stylesheet" href="/static/views.css"/>` in `<head>` and nonce-tagged `<script src="/static/view_*.js" defer__SCRIPT_NONCE_ATTR__></script>` before `shell.js` at end of `<body>`.
3. **[`tests/test_web_static_shell.py`](../../../tests/test_web_static_shell.py):**
   - Extend `TC-F84-P2-03` & `TC-F84-P2-04` (now covering all 9 JS files in `railmon/http/web/static/`) and add **`TC-F84-P3-01`–`TC-F84-P3-03`**:
     - `TC-F84-P3-01`: All 6 new Phase 3 static assets (`views.css`, `view_fleet.js`, `view_stations.js`, `view_safety.js`, `view_analytics.js`, `view_ops.js`) return `200` with exact MIME, `ETag`, and `importlib.resources` packaging.
     - `TC-F84-P3-02`: `GET /` includes matching per-request `nonce="..."` on every view `<script>` tag and links `/static/views.css`.
     - `TC-F84-P3-03`: Every `view_*.js` registers its route with `RailmonRouter.registerView(...)` and passes zero `innerHTML`/`document.write`/`eval` XSS hygiene checks.

---

## 4. Verification Matrix & Acceptance Criteria

| Check ID | Command / Verification | Pass Criteria |
|---|---|---|
| `TC-F84-P3-01..03` | `python -m unittest tests/test_web_static_shell.py tests/test_server_assets.py tests/test_web_dashboard_api.py -v` | 100% pass across all static, XSS, CSP, asset, and backend API tests. |
| `TC-F84-P3-04` | `python scripts/check_architecture.py --strict` + `safety_ast_audit.py --strict` + `safety_ast_audit.py --advisory --max-advisory 35` + `refactor_dedup_audit.py --strict` | **0** architecture, safety, or dedup violations; advisory count `<= 35`. |
| `TC-F84-P3-05` | Live smoke run (`python -m railmon serve --demo --port 8080`) | All 6 tabs render live data with zero browser console or CSP errors. |

---

## 5. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `feat(web): add views.css, pure-SVG dom_utils helpers, and Fleet/Stations view modules (F-8.4 Phase 3)` | Workstreams 1 & 2 (`railmon/http/web/static/views.css`, `dom_utils.js`, `view_fleet.js`, `view_stations.js`) |
| 2 | `feat(web): add Safety, Historical Analytics, and Ops/GTFS-RT view modules (F-8.4 Phase 3)` | Workstream 3 (`railmon/http/web/static/view_safety.js`, `view_analytics.js`, `view_ops.js`) |
| 3 | `feat(web,tests): allowlist Phase 3 static views, wire nonce scripts in SPA shell, and add TC-F84-P3 tests` | Workstream 4 (`railmon/http/web/static_assets.py`, `railmon/http/web/assets.py`, `tests/test_web_static_shell.py`) |
| 4 | `docs(features): mark F-8.4 Phase 3 six integrated dashboard views as completed` | Docs sync (`docs/plans/features/f-8-4-phase-3-six-integrated-dashboard-views-plan.md`, `docs/plans/features/f-8-4-unified-all-information-web-dashboard-plan.md`, `docs/README.md`) |
