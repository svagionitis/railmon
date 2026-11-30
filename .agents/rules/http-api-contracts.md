---
trigger: glob
globs: "**/railmon/http/**/*.py, **/tests/test_server_*.py, **/tests/test_exporter_*.py, **/tests/test_gtfs_*.py"
---

# HTTP API, SSE & Exporter Contracts

Governs embedded HTTP daemons under [`railmon/http/`](../../railmon/http/) (`web/`, `metrics/`, `gtfs_rt/`, and future OpenAPI/MCP endpoints).

## 1. Zero-Dependency Bounded HTTP Hygiene
- **Pure Stdlib Foundation:** All embedded servers must inherit the bounded primitives in [`railmon/http/base.py`](../../railmon/http/base.py) (`ThreadingHTTPServer` + `BoundedSemaphore` connection cap, Slowloris header deadlines, keep-alive caps, and clean socket-error suppression).
- **Explicit Bounds:** Enforce header byte limits (`MAX_HTTP_HEADER_BYTES`), request/write timeouts, and overload rejection (`503 Service Unavailable` with `Retry-After`).

## 2. Status Codes & Error Envelopes
- **Consistent Status Semantics:**
  - `200 OK`: Successful `GET`/`HEAD` response.
  - `304 Not Modified`: Valid `If-None-Match` ETag match (empty body).
  - `400 Bad Request`: Malformed query params, invalid `Host`, or CRLF/header-injection attempts.
  - `403 Forbidden`: Disallowed `Origin` or host-allowlist rejection.
  - `404 Not Found`: Unknown route, train ID, or static asset.
  - `405 Method Not Allowed`: Unsupported HTTP verb (include `Allow` header).
  - `413 Payload Too Large` / `431 Request Header Fields Too Large`: Bound violation.
  - `503 Service Unavailable`: Server overloaded or upstream/database unavailable.
- **Structured Error Bodies:** Return JSON errors (`{"error": "<message>", "code": "<stable_code>"}`) with `Content-Type: application/json; charset=utf-8`. Never expose raw Python tracebacks, filesystem paths, or internal SQL strings.

## 3. Caching, Compression & `HEAD` Parity
- **`HEAD` Parity:** Every `GET` route must support `HEAD` returning identical status codes and headers (`Content-Type`, `Content-Length`, `ETag`, `Cache-Control`) with zero body bytes.
- **ETag & Conditional Requests:** Endpoints emitting `ETag` must evaluate `If-None-Match` and return `304 Not Modified` when unchanged.
- **Safe Compression:** Negotiate `gzip` only when `Accept-Encoding` includes `gzip`, set `Vary: Accept-Encoding`, and never compress `text/event-stream`.
- **Content Negotiation:** Respect client `Accept` headers where versioned formats exist (e.g., OpenMetrics 1.0.0 vs. Prometheus 0.0.4 in [`railmon/http/metrics/server.py`](../../railmon/http/metrics/server.py)).

## 4. Security Headers & Origin Validation
- **Host & CORS Validation:** Validate `Host` against the configured allowlist (loopback by default) and emit restrictive CORS headers only for explicitly allowed origins.
- **Hardening Headers:** Emit `X-Content-Type-Options: nosniff` on all responses and nonce-based `Content-Security-Policy` on HTML SPA responses in [`railmon/http/web/handler.py`](../../railmon/http/web/handler.py).
- **Output Safety:** Reject `NaN`/`Infinity` in JSON serialization (`allow_nan=False`), sanitize CSV cells against formula injection, and strip CR/LF from all response headers.

## 5. SSE & Streaming Contracts
- **Framing & Headers:** Serve SSE with `Content-Type: text/event-stream`, `Cache-Control: no-cache`, and `X-Accel-Buffering: no`.
- **Bounded Fan-Out & Teardown:** Use bounded per-client queues, periodic heartbeats, `prepare_sse_stream` write timeouts, and immediate subscriber cleanup on client disconnect or server shutdown.

## 6. Schema, OpenAPI & MCP Parity
- **Atomic Contract Updates:** Adding or modifying any HTTP route, JSON field, exporter metric, or MCP JSON-RPC tool must update its schema definition (`/openapi.json` or tool descriptor) and contract tests in the same change.
- **Backward Compatibility:** Follow [`.agents/rules/api-stability-and-deprecation.md`](./api-stability-and-deprecation.md); never rename or remove published JSON keys without a deprecation cycle.
