# Implementation Plan: G7 — Self-Documenting OpenAPI Schema (`/openapi.json`)

> **Parent Analysis:** [`glances-inspired-rules-skills-and-features.md`](../../architecture/glances-inspired-rules-skills-and-features.md)
> **Status:** `[COMPLETED]`
> **Scope:** Expose a machine-readable OpenAPI 3.1.0 JSON schema at `GET`/`HEAD /openapi.json` on `railmon serve` ([`railmon/http/web/`](../../../railmon/http/web/)) with `ETag`/`304`, `gzip`, security headers, and automated route-drift verification. Zero third-party runtime dependencies.

---

## 1. Problem Statement & Assumptions

- [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py) exposes 30 REST, SSE, GeoJSON, Prometheus/OpenMetrics, analytics, and GTFS-RT v2.0 endpoints without a machine-readable contract.
- [`http-api-contract-validator`](../../../.agents/skills/http-api-contract-validator/SKILL.md) and [`.agents/rules/http-api-contracts.md`](../../../.agents/rules/http-api-contracts.md) specify `/openapi.json` parity as the mechanism to detect schema drift.

### Key Design Decisions & Trade-Offs

1. **Single canonical path (`/openapi.json`):** Serve OpenAPI 3.1.0 JSON at `GET`/`HEAD /openapi.json` only. Omit external-CDN Swagger UI HTML to preserve strict CSP and zero-dependency offline operation.
2. **Reuse `_send_api_response`:** Returning an `ApiResponse` from a cached builder automatically provides `HEAD` parity, deterministic `ETag` + `If-None-Match` `304 Not Modified`, `gzip` negotiation (`Vary: Accept-Encoding`), Host/CORS enforcement, and API CSP headers.
3. **Complete route coverage (30 paths):** Document every operational endpoint served by `railmon serve` across Live Telemetry, Safety & Alerts, GIS, Schedules & Boards, Analytics & Export, System/Metrics, and GTFS-RT v2.0.
4. **Zero-drift contract test:** Verify all `$ref` pointers resolve inside `components.schemas` and all routes dispatched by `handler.py`, `analytics_api.py`, and `gtfs_rt/server.py` are declared in `/openapi.json`.

---

## 2. Architecture & Data Flow

All changes reside in Layer 4 (`railmon/http/web/`) and import only Layer 2 (`railmon.domain.__version__`) plus stdlib modules, preserving the 4-layer acyclic hierarchy enforced by [`scripts/check_architecture.py`](../../../scripts/check_architecture.py).

```mermaid
flowchart LR
    C["HTTP Client / Validator"] -->|"GET / HEAD /openapi.json"| H["railmon/http/web/handler.py<br/>WebMapRequestHandler._dispatch()"]
    H --> O["railmon/http/web/openapi.py<br/>build_openapi_resp() (@lru_cache)"]
    O --> V["railmon/domain/_version.py<br/>__version__"]
    O -->|"ApiResponse(200, JSON bytes)"| S["handler._send_api_response()<br/>ETag / 304 / gzip / Security Headers"]
    S --> C
```

```text
+--------------------------------------------------------------------------+
| HTTP Client / http-api-contract-validator                                |
|   GET / HEAD /openapi.json  [If-None-Match] [Accept-Encoding: gzip]      |
+------------------------------------+-------------------------------------+
                                     |
                                     v
+--------------------------------------------------------------------------+
| LAYER 4: railmon/http/web/handler.py                                     |
|   WebMapRequestHandler._dispatch() -> build_openapi_resp()               |
|   _send_api_response(): ETag / 304 / gzip / Vary / nosniff / DENY / CSP  |
+------------------------------------+-------------------------------------+
                                     |
                                     v
+--------------------------------------------------------------------------+
| LAYER 4: railmon/http/web/openapi.py                                     |
|   OPENAPI_VERSION = "3.1.0"                                              |
|   build_openapi_spec(version=__version__) -> 30 paths + components       |
|   build_openapi_resp() -> @lru_cache(maxsize=1) UTF-8 JSON (allow_nan=F) |
+--------------------------------------------------------------------------+
```

---

## 3. Phased Implementation Plan

### Phase 1 — OpenAPI 3.1.0 Document Builder
- **New:** `railmon/http/web/openapi.py`
  - `OPENAPI_VERSION = "3.1.0"`.
  - `build_openapi_spec(version: str = __version__) -> Dict[str, Any]`: returns deterministic OpenAPI 3.1.0 schema with `info`, `tags`, `paths` (all 30 endpoints with path/query parameters, content types, and response codes `200`/`304`/`400`/`404`/`405`/`503`), and reusable `components.schemas` (`ErrorEnvelope`, `TrainSummary`, `ConflictAlert`, `SensorHealthReport`, `SlowOrdersReport`, `AlertsResponse`, `HealthResponse`, `StationBoardResponse`, `TrainScheduleResponse`, `GeoJSONFeature`, `GeoJSONFeatureCollection`, `MetricsSummaryResponse`).
  - `build_openapi_resp() -> ApiResponse`: serializes once via `@lru_cache(maxsize=1)` with `json.dumps(..., ensure_ascii=False, allow_nan=False).encode("utf-8")`.
- [`railmon/http/web/__init__.py`](../../../railmon/http/web/__init__.py): export `build_openapi_spec` and `build_openapi_resp`.

### Phase 2 — Handler Dispatch Wiring
- [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py)
  - Route `raw_path == "/openapi.json"` to `self._send_api_response(build_openapi_resp(), is_head=is_head)`.

### Phase 3 — Contract Tests, Skill & Docs Updates
- **New:** `tests/test_web_openapi.py`
  - Schema structure tests: `openapi == "3.1.0"`, `info.version == __version__`, all `$ref` pointers resolve in `components.schemas`, all operations define `operationId`, `tags`, and `responses`.
  - Live `WebMapServer` HTTP contract tests: `GET` (`200`, valid JSON, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, API CSP), `HEAD` (0 body bytes, matching `ETag` & `Content-Length`), `If-None-Match` (`304 Not Modified`), `Accept-Encoding: gzip` (compressed payload + `Vary: Accept-Encoding` + representation ETag), `POST` (`405` + `Allow: GET, HEAD, OPTIONS`).
  - Route-drift test: asserts all registered API, metrics, analytics, and GTFS-RT routes exist in `spec["paths"]`.
- [`.agents/skills/http-api-contract-validator/SKILL.md`](../../../.agents/skills/http-api-contract-validator/SKILL.md): add `tests/test_web_openapi.py` to the validation suite commands.
- [`docs/architecture/glances-inspired-rules-skills-and-features.md`](../../architecture/glances-inspired-rules-skills-and-features.md): mark `G7` as `COMPLETED` once implemented and verified.

---

## 4. Verification Plan (Done Criteria)

```bash
python -m unittest tests/test_web_openapi.py tests/test_web_dashboard_api.py tests/test_http_host_cors.py tests/test_http_bounds.py tests/test_web_security_hardening.py tests/test_web_static_shell.py tests/test_cli_metrics.py tests/test_gtfs_server.py
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict
```
