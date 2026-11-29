# Implementation Plan — F-8.4 Phase 2: Modular Packaged Static Assets & CSP-Safe Frontend Shell

> **Status:** **COMPLETED** (2026-11-29)  
> **Parent Plan:** [`f-8-4-unified-all-information-web-dashboard-plan.md`](./f-8-4-unified-all-information-web-dashboard-plan.md) (Section 4 — Phase 2)  
> **Prerequisite:** [`f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md`](./f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md) (**COMPLETED**)  
> **Target Package:** [`railmon/http/web/`](../../../railmon/http/web/) + `railmon/http/web/static/` + [`pyproject.toml`](../../../pyproject.toml)  
> **Security & Governance Constraints:** Strict per-request CSP nonce (zero `'unsafe-inline'` scripts, zero `eval`), strict basename allowlisting on `GET /static/<file>` (zero path traversal), zero `innerHTML` sinks with untrusted data, zero external runtime dependencies, wheel-packaged via `importlib.resources`, and 100% backwards compatibility with existing [`tests/test_server_assets.py`](../../../tests/test_server_assets.py) (`TC-AST-01`..`TC-AST-12`).

---

## 1. Goal & Scope

[`railmon/http/web/assets.py`](../../../railmon/http/web/assets.py) is currently `1,707` LOC with the entire Leaflet SPA inlined inside a single Python string literal. Adding 5 new dashboard views directly into `assets.py` would make the frontend unmaintainable and inflate Python module complexity.

**Phase 2** establishes a clean, zero-dependency, wheel-packaged static asset pipeline and a CSP-hardened multi-view frontend shell:
1. **Packaged Static Asset Subpackage (`railmon/http/web/static/`):**
   - `railmon/http/web/static/__init__.py` (empty package marker for `importlib.resources.files("railmon.http.web.static")`)
   - `railmon/http/web/static/shell.css` — Unified control-center layout, responsive 6-tab navigation rail, top status bar, alert pills, and theme tokens (`dark`, `light`, `high-contrast`).
   - `railmon/http/web/static/dom_utils.js` — XSS-safe DOM builder (`el()`, `clearNode()`, `safeExternalUrl()` enforcing `https://` only, `formatAthensTime()`, `formatDelayBadge()`).
   - `railmon/http/web/static/store.js` — Shared singleton `RailmonStore` managing the single `EventSource("/api/stream")` connection with exponential backoff (`1s..30s`), `/api/health` capability discovery (`db_available`, `schedule_fetcher_available`), and pub/sub view subscriptions.
   - `railmon/http/web/static/router.js` — Hash-based client router (`#map`, `#fleet`, `#stations`, `#safety`, `#analytics`, `#ops`) with deep-link query parsing (`#map?train=IC52`, `#stations?id=athens`), active tab highlighting, and view mount lifecycle hooks.
   - `railmon/http/web/static/shell.js` — Shell bootstrapper wiring the top status bar (connection badge, train/ghost counts, alert summary pill, Athens `EET/EEST` clock, recording badge, theme toggle) and registering view containers for Phase 3.
2. **Allowlisted Static Asset Loader (`railmon/http/web/static_assets.py`):**
   - Strictly-typed, thread-safe in-memory cache loading only explicitly allowlisted basenames from `importlib.resources.files("railmon.http.web.static")` (with filesystem fallback for editable dev installs).
   - Rejects any path containing `/`, `\`, `..`, null bytes, or non-allowlisted names (`404` / `400`).
3. **HTTP Route & CSP Integration ([`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py), [`railmon/http/web/assets.py`](../../../railmon/http/web/assets.py)):**
   - Serve `GET /static/<filename>` (and `HEAD`) via `_send_api_response()` with `ETag`, `304 Not Modified`, `gzip`, `X-Content-Type-Options: nosniff`, and exact `Content-Type`.
   - Update [`build_spa_csp_header()`](../../../railmon/http/web/handler.py#L39-L53) to permit `'self'` scripts alongside `'nonce-{csp_nonce}'` (still zero `'unsafe-inline'` scripts) and attach `nonce="{csp_nonce}"` to every `<script src="/static/..." defer nonce="...">` tag in the HTML shell.
   - Integrate the 6-tab navigation rail, top status bar, and view container slots into [`get_spa_html()`](../../../railmon/http/web/assets.py#L1687) while keeping the existing Leaflet map (`#map`, `#sidebar`, `<header>`, `<footer>`, `#railmon-config` JSON block) 100% functional and backwards-compatible with `TC-AST-06`..`TC-AST-12`.
4. **Wheel Packaging & CI Smoke Verification ([`pyproject.toml`](../../../pyproject.toml), [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml)):**
   - Register `"railmon.http.web.static"` in `[tool.setuptools] packages` and `"railmon.http.web.static" = ["*.css", "*.js"]` in `[tool.setuptools.package-data]`.
   - Assert static assets are present in the built wheel in CI `packaging-headless-smoke`.

---

## 2. Static Asset Delivery & Frontend Shell Architecture

### A. ASCII Diagram

```text
  Browser GET /
     |
     v
  WebMapRequestHandler._handle_root()
     |-- Generates per-request csp_nonce = secrets.token_urlsafe(16)
     |-- Sets strict CSP: script-src 'self' 'nonce-<N>' leaflet.js; style-src 'self' 'unsafe-inline' leaflet.css
     |-- Returns HTML shell (<link href="/static/shell.css"> + <script src="/static/*.js" defer nonce="<N>">)
     |
     +---> GET /static/shell.css     ---> static_assets.py (STRICT ALLOWLIST + importlib.resources)
     +---> GET /static/dom_utils.js  --->   - Rejects .., /, \, %2e%2e, unknown names (400/404)
     +---> GET /static/store.js      --->   - Returns ApiResponse + ETag / 304 / gzip / nosniff
     +---> GET /static/router.js
     +---> GET /static/shell.js
     |
     v
  +-------------------------------------------------------------------------------+
  |  Browser Unified Control Center Shell                                         |
  |  +-------------------------------------------------------------------------+  |
  |  | Top Status Bar: [LIVE/DEMO] | Trains | Ghosts | Alerts | Athens Clock   |  |
  |  |                 | REC Badge | Theme [Dark / Light / High-Contrast]      |  |
  |  +-------------------------------------------------------------------------+  |
  |  | Nav Rail   | Active View Stage (Hash-Routed by router.js)               |  |
  |  | [#map]     |  - #map      : Existing Leaflet Map + Docked Roster        |  |
  |  | [#fleet]   |  - #fleet    : Full-Width Fleet Table Slot (Phase 3)       |  |
  |  | [#stations]|  - #stations : Station Departure Board Slot (Phase 3)      |  |
  |  | [#safety]  |  - #safety   : Conflicts/Sensor/TSR Slot (Phase 3)         |  |
  |  | [#analytics]| - #analytics: SQLite Analytics & Export Slot (Phase 3)    |  |
  |  | [#ops]     |  - #ops      : Health/Metrics/GTFS-RT Slot (Phase 3)       |  |
  |  +------------+------------------------------------------------------------+  |
  |  Shared EventSource("/api/stream") + /api/health capability store (store.js)  |
  +-------------------------------------------------------------------------------+
```

### B. Mermaid Diagram

```mermaid
flowchart TD
    BR["Browser Client"]
    ROOT["GET / (handler.py)\nPer-request CSP nonce + HTML Shell"]
    STAT["GET /static/<file> (static_assets.py)\nAllowlist + importlib.resources + ETag/Gzip"]
    SSE["GET /api/stream + /api/health"]
    STORE["store.js\nShared SSE + Backoff + Capabilities"]
    ROUTER["router.js\nHash Router (#map..#ops) + Deep Links"]
    DOM["dom_utils.js\nXSS-Safe DOM Builder (textContent only)"]
    SHELL["shell.js + shell.css\nTop Bar + 6-Tab Nav Rail + Theme Switcher"]

    BR --> ROOT
    BR --> STAT
    STAT --> SHELL
    STAT --> STORE
    STAT --> ROUTER
    STAT --> DOM
    STORE <--> SSE
    SHELL --> STORE
    SHELL --> ROUTER
    SHELL --> DOM
```

---

## 3. Detailed Workstream Breakdown

### Workstream 1 — Allowlisted Static Asset Loader (`railmon/http/web/static_assets.py`)
1. **Create [`railmon/http/web/static_assets.py`](../../../railmon/http/web/static_assets.py)** (`mypy --strict`, CC <= 15, explicit `__all__`):
   - Define `STATIC_ASSET_MIME: Final[Dict[str, str]]` mapping **only** the allowlisted basenames:
     - `"shell.css": "text/css; charset=utf-8"`
     - `"dom_utils.js": "application/javascript; charset=utf-8"`
     - `"store.js": "application/javascript; charset=utf-8"`
     - `"router.js": "application/javascript; charset=utf-8"`
     - `"shell.js": "application/javascript; charset=utf-8"`
   - Implement `validate_static_filename(raw_name: str) -> Optional[str]`:
     - Reject empty strings, strings containing `/`, `\`, `..`, `\x00`, or names not in `STATIC_ASSET_MIME`.
     - Return the exact allowlisted key if valid, else `None`.
   - Implement `StaticAssetCache` (thread-safe in-memory cache):
     - Loads bytes via `importlib.resources.files("railmon.http.web.static").joinpath(filename).read_bytes()` with `Path(__file__).resolve().parent / "static" / filename` fallback.
     - Exposes `get_static_response(raw_name: str) -> ApiResponse`:
       - Returns `400` if `raw_name` contains traversal characters (`..`, `/`, `\`, `%`).
       - Returns `404` if not in `STATIC_ASSET_MIME`.
       - Returns `200` `ApiResponse` with exact `Content-Type` and `Cache-Control: public, max-age=300`.

---

### Workstream 2 — Modular Zero-Dependency Frontend Shell (`railmon/http/web/static/`)
1. **`railmon/http/web/static/__init__.py`:** Empty package marker with docstring.
2. **`railmon/http/web/static/shell.css`:**
   - Define theme CSS custom properties for `data-theme="dark"` (default), `data-theme="light"`, and `data-theme="high-contrast"`.
   - Style the compact left navigation rail (`64px` collapsed / `180px` wide desktop, bottom bar on narrow mobile `< 768px`), view stage visibility (`.view-panel[hidden]`), top status bar alert pills, connection status dot, and theme switcher button.
3. **`railmon/http/web/static/dom_utils.js`:**
   - Expose `window.RailmonDOM` with:
     - `el(tag, attrs, children)`: creates DOM nodes safely using `textContent` (never `innerHTML`).
     - `clearNode(node)`: removes all child nodes safely.
     - `safeExternalUrl(url)`: validates `new URL(url)` has `protocol === "https:"`; returns `null` for `javascript:`, `data:`, `file:`, or malformed URLs.
     - `formatAthensClock(date)`: formats live Athens wall time (`Europe/Athens` via `Intl.DateTimeFormat` with UTC fallback).
4. **`railmon/http/web/static/store.js`:**
   - Expose `window.RailmonStore` managing:
     - Initial `/api/health` + `/api/trains` + `/api/conflicts` hydration.
     - Single `EventSource("/api/stream")` with exponential backoff (`1000ms` base, `30000ms` cap) on error.
     - State snapshot (`trains`, `ghosts`, `conflicts`, `health`, `connectionStatus`, `capabilities: { dbAvailable, scheduleAvailable }`).
     - `subscribe(listener)` / `getState()` API for all 6 views.
5. **`railmon/http/web/static/router.js`:**
   - Expose `window.RailmonRouter` supporting 6 routes (`map`, `fleet`, `stations`, `safety`, `analytics`, `ops`), URL-hash parsing (`#stations?id=athens`), `navigate(route, params)`, `registerView(route, { onMount, onUpdate })`, and automatic Leaflet `map.invalidateSize()` hook when returning to `#map`.
6. **`railmon/http/web/static/shell.js`:**
   - Initializes theme from `localStorage` (`dark`/`light`/`high-contrast`), binds nav rail clicks & keyboard shortcuts (`1`–`6` when not typing in an input), updates top status bar counters & Athens clock (`1s` interval), shows live alert count badge on `#safety` tab, and wires `RailmonStore` -> `RailmonRouter`.

---

### Workstream 3 — Route, CSP, HTML Shell & Packaging Integration
1. **[`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py):**
   - Update `build_spa_csp_header(csp_nonce)` line 43 to:
     `f"script-src 'self' 'nonce-{csp_nonce}' https://unpkg.com/leaflet@1.9.4/dist/leaflet.js; "`
   - In `_dispatch_extended_api()` (or `_dispatch()`), route `GET`/`HEAD` `/static/<filename>` to `get_static_asset_response(raw_name)` and send via `_send_api_response()`.
2. **[`railmon/http/web/assets.py`](../../../railmon/http/web/assets.py):**
   - Link `<link rel="stylesheet" href="/static/shell.css">` in `<head>` and `<script src="/static/dom_utils.js" defer nonce="{nonce}">` (and `store.js`, `router.js`, `shell.js`) at end of `<body>` in `get_spa_html()`.
   - Add the 6-tab `<nav id="railmon-nav">` rail, top status bar slots (alert pill, Athens clock, theme toggle), and `<section class="view-panel" data-view="...">` containers for `#fleet`, `#stations`, `#safety`, `#analytics`, `#ops` while preserving `#map`, `#sidebar`, `<header>`, `<footer>`, and `#railmon-config` intact.
3. **[`railmon/http/web/__init__.py`](../../../railmon/http/web/__init__.py):**
   - Export `STATIC_ASSET_MIME`, `StaticAssetCache`, and `get_static_asset_response` in `__all__`.
4. **[`pyproject.toml`](../../../pyproject.toml) & [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml):**
   - Add `"railmon.http.web.static"` to `[tool.setuptools] packages` and `"railmon.http.web.static" = ["*.css", "*.js"]` to `[tool.setuptools.package-data]`.
   - Update CI wheel smoke assertion in [`.github/workflows/ci.yml#L94`](../../../.github/workflows/ci.yml#L94) to assert `'railmon/http/web/static/shell.js' in names`.

---

### Workstream 4 — Security, Packaging & Shell Tests (`tests/test_web_static_shell.py`)
Create [`tests/test_web_static_shell.py`](../../../tests/test_web_static_shell.py) (`TC-F84-P2-01`–`TC-F84-P2-06`):
- **`TC-F84-P2-01`**: `GET /static/<file>` returns `200` with exact `Content-Type`, `ETag`, `X-Content-Type-Options: nosniff`, `304 Not Modified` on matching `If-None-Match`, and `gzip` when `Accept-Encoding: gzip` is sent.
- **`TC-F84-P2-02`**: Path traversal probes (`/static/../assets.py`, `/static/%2e%2e/daemon.py`, `/static/..%5cdaemon.py`, `/static/unknown.js`) are rejected with `400` or `404` and never read outside `railmon/http/web/static/`.
- **`TC-F84-P2-03`**: `GET /` emits strict CSP header containing per-request `'nonce-...'`, `'self'`, zero `'unsafe-inline'` in `script-src`, and every `/static/*.js` `<script>` tag carries the exact matching `nonce="..."` attribute.
- **`TC-F84-P2-04`**: Static JS audit verifies zero `.innerHTML =`, zero `document.write(`, and zero `eval(` calls across all files in `railmon/http/web/static/*.js`.
- **`TC-F84-P2-05`**: `get_spa_html()` includes the 6-tab navigation rail (`#map`, `#fleet`, `#stations`, `#safety`, `#analytics`, `#ops`), view panel containers, and preserves 100% compatibility with existing `tests/test_server_assets.py`.
- **`TC-F84-P2-06`**: `pyproject.toml` declares `"railmon.http.web.static"` in `packages` and `package-data`, and `importlib.resources.files("railmon.http.web.static")` loads every allowlisted asset cleanly.

---

## 4. Verification Matrix & Acceptance Criteria

| Check ID | Command / Verification | Pass Criteria |
|---|---|---|
| `TC-F84-P2-01..06` | `python -m unittest tests/test_web_static_shell.py tests/test_server_assets.py tests/test_web_dashboard_api.py -v` | 100% pass across all new static/CSP/shell tests and existing asset/API tests. |
| `TC-F84-P2-07` | `python scripts/check_architecture.py --strict` | **0 violations**. |
| `TC-F84-P2-08` | `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict` + `--advisory --max-advisory 35` + `refactor_dedup_audit.py --strict` | **0** safety errors/warnings, advisory count `<= 35`, **0** dedup findings. |
| `TC-F84-P2-09` | `mypy --strict railmon/http/web/static_assets.py` | **0** strict typing errors. |

---

## 5. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `feat(web): add allowlisted importlib.resources static asset loader and packaged shell assets (F-8.4 Phase 2)` | Workstreams 1 & 2 (`railmon/http/web/static_assets.py`, `railmon/http/web/static/*`) |
| 2 | `feat(web,packaging): wire /static/ route, nonce-CSP shell, 6-tab nav rail, and wheel packaging (F-8.4 Phase 2)` | Workstream 3 (`railmon/http/web/handler.py`, `railmon/http/web/assets.py`, `railmon/http/web/__init__.py`, `pyproject.toml`, `.github/workflows/ci.yml`) |
| 3 | `test(web): add TC-F84-P2-01..06 static allowlist, traversal, CSP nonce, and XSS hygiene tests` | Workstream 4 (`tests/test_web_static_shell.py`) |
| 4 | `docs(features): mark F-8.4 Phase 2 static assets and CSP frontend shell as completed` | Docs sync (`docs/plans/features/f-8-4-phase-2-static-assets-and-csp-frontend-shell-plan.md`, `docs/plans/features/f-8-4-unified-all-information-web-dashboard-plan.md`, `docs/README.md`) |
