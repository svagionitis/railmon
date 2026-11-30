---
name: http-api-contract-validator
description: >-
  Validates HTTP, SSE, Prometheus/OpenMetrics, GTFS-RT, and future OpenAPI/MCP
  server contracts across railmon/http/: status codes, HEAD/ETag/304 parity,
  gzip negotiation, Host/CORS/CSP hardening, bounded concurrency, and schema
  drift. Use when modifying railmon/http/ handlers, routers, or exporters.
---

# HTTP API Contract Validator

Validates embedded HTTP daemon contracts across `railmon serve`, `railmon metrics`, and `railmon export --gtfs-rt --serve` against [`.agents/rules/http-api-contracts.md`](../../rules/http-api-contracts.md).

## When to Apply
- Modifying [`railmon/http/base.py`](../../../railmon/http/base.py), [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py), [`railmon/http/metrics/server.py`](../../../railmon/http/metrics/server.py), or [`railmon/http/gtfs_rt/server.py`](../../../railmon/http/gtfs_rt/server.py).
- Adding or changing REST routes, JSON response payloads, SSE event frames, or static SPA assets.
- Updating OpenAPI schemas (`/openapi.json`) or embedded MCP JSON-RPC endpoints.

## Validation Procedure

### 1. Run HTTP, Security & Exporter Test Suites
```bash
pytest tests/test_web_openapi.py \
       tests/test_web_dashboard_api.py \
       tests/test_http_host_cors.py \
       tests/test_http_bounds.py \
       tests/test_web_security_hardening.py \
       tests/test_web_static_shell.py \
       tests/test_cli_metrics.py \
       tests/test_gtfs_server.py -v

# Zero-dependency fallback (when pytest is not installed):
python3 -m unittest \
       tests/test_web_openapi.py \
       tests/test_web_dashboard_api.py \
       tests/test_http_host_cors.py \
       tests/test_http_bounds.py \
       tests/test_web_security_hardening.py \
       tests/test_web_static_shell.py \
       tests/test_cli_metrics.py \
       tests/test_gtfs_server.py
```
Pass criterion: 100% pass, zero skipped security assertions, zero unclosed socket warnings.

### 2. Verify Contract Matrix
Confirm every modified endpoint satisfies:
1. **`HEAD` Parity:** `HEAD` returns the same status and `Content-Type`/`ETag` headers as `GET` with 0 body bytes.
2. **Conditional Caching:** Requests with matching `If-None-Match` return `304 Not Modified` with empty body.
3. **Content Negotiation & Compression:**
   - `/metrics` serves OpenMetrics 1.0.0 (`# EOF\n`) when requested via `Accept`, and Prometheus 0.0.4 otherwise.
   - `Accept-Encoding: gzip` sets `Content-Encoding: gzip` and `Vary: Accept-Encoding` (never applied to SSE).
4. **Adversarial & Bounds Hardening:**
   - Spoofed `Host`, disallowed `Origin`, CRLF header injection, and oversized headers/URIs return `400`/`403`/`413`/`431`.
   - JSON responses serialize with `allow_nan=False` and emit no stack traces on error.
   - Connection cap overflow returns `503 Service Unavailable` with `Retry-After`.
5. **SSE Lifecycle:** Client disconnect and daemon shutdown exit handler threads cleanly without leaks.

### 3. OpenAPI / MCP Schema Drift Check (When Present)
- Verify every route registered in [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py) matches its declared path, method, and response schema in `/openapi.json`.
- Verify every MCP tool descriptor matches its JSON-RPC handler parameters and read-only contract.
