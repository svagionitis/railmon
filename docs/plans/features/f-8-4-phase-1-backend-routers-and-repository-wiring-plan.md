# Implementation Plan — F-8.4 Phase 1: Backend Architecture, Modular Routers & Read-Only Repository Wiring

> **Status:** **COMPLETED** (2026-11-29)  
> **Parent Plan:** [`f-8-4-unified-all-information-web-dashboard-plan.md`](./f-8-4-unified-all-information-web-dashboard-plan.md) (Section 4 — Phase 1)  
> **Target Package:** [`railmon/http/web/`](../../../railmon/http/web/) + [`railmon/cli/commands/daemons.py`](../../../railmon/cli/commands/daemons.py)  
> **Architectural Constraints:** Layer 3 `railmon.http` may import **only** `railmon.domain`, `railmon.topology`, `railmon.safety`, `railmon.store`, `railmon.storage`, and `railmon.http` (`ARCH-01`/`ARCH-02`). All new modules must pass `mypy --strict`, `safety_ast_audit.py --strict` (McCabe CC <= 20, function names <= 30 chars), and `refactor_dedup_audit.py --strict`.

---

## 1. Goal & Scope

Phase 1 delivers the complete, strictly-typed, headless read-only backend API layer for the unified all-information web dashboard without touching the frontend SPA yet. Every new endpoint is decomposed into dedicated, low-complexity router modules under `railmon/http/web/` so [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py) stays thin, acyclic, and well below the McCabe CC <= 20 ceiling.

### Phase 1 Deliverables
1. **`railmon/http/web/boards.py`** — Pure headless station proximity & departure board engine (`compute_web_station_board`) using only `railmon.topology` + `railmon.store` (zero `railmon.tui` import).
2. **`railmon/http/web/live_api.py`** — Modular read-only router & serializers for live operational endpoints:
   - `GET /api/sensor-health`
   - `GET /api/slow-orders`
   - `GET /api/stations/<station_id>/board`
   - `GET /api/schedules/train/<train_number>`
   - `GET /api/metrics/summary`
3. **`railmon/http/web/analytics_api.py`** — Modular read-only router & serializers for SQLite historical analytics, history tables, and streaming exports:
   - `GET /api/analytics/punctuality`
   - `GET /api/analytics/dwell`
   - `GET /api/analytics/bottlenecks`
   - `GET /api/analytics/segments`
   - `GET /api/history/trips`
   - `GET /api/history/sessions`
   - `GET /api/history/stats`
   - `GET /api/export` (`format=geojson|csv`)
4. **Daemon, Config & CLI Wiring:**
   - [`railmon/http/web/daemon.py`](../../../railmon/http/web/daemon.py): Attach optional read-only `Database(path, auto_migrate=False, read_only=True)` + `HistoricalRepository` (closed cleanly in `stop()`), plus DI-injected `schedule_fetcher` wrapped in a bounded monotonic TTL cache (`60s` TTL, `maxsize=128`).
   - [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py): Add compact prefix-delegated routing in `_dispatch()`, enrich `/api/health` with `db_available` and `schedule_fetcher_available` flags, and add a reusable `_send_json_payload()` helper with `allow_nan=False` + optional `gzip` + `ETag`.
   - [`railmon/cli/commands/daemons.py`](../../../railmon/cli/commands/daemons.py): Update `run_serve_mode()` to pass `db_path` whenever `--db` points to an existing SQLite file (even without `--record`) and inject `_make_sched_fetcher(enrich=True, demo=(source == TelemetrySource.DEMO))`.
5. **Unit & Integration Tests (`tests/test_web_dashboard_api.py`):** Full coverage (`TC-F84-P1-01`–`TC-F84-P1-08`) across live endpoints, station boards, schedule TTL cache, read-only SQLite analytics, CSV/GeoJSON exports, error envelopes, and strict AST/architecture invariants.

---

## 2. Module Decomposition & Request Flow

### A. ASCII Diagram

```text
  HTTP GET / HEAD Request
             |
             v
  +------------------------------------------------------------------------+
  |  WebMapRequestHandler._dispatch()   (railmon/http/web/handler.py)      |
  |    - Existing routes: /, /api/stream, /api/trains, /api/tracks, ...    |
  |    - /api/health  (enriched with db_available, schedule_available)     |
  |    - Live prefix/exact routes  ---> live_api.py                        |
  |    - Analytics/history/export  ---> analytics_api.py                   |
  +------------------------------------------------------------------------+
             |                                      |
             v                                      v
  +-----------------------------------+   +-----------------------------------+
  | railmon/http/web/live_api.py      |   | railmon/http/web/analytics_api.py |
  |                                   |   |                                   |
  | - build_sensor_health_payload()   |   | - build_punctuality_payload()     |
  | - build_slow_orders_payload()     |   | - build_dwell_payload()           |
  | - build_station_board_payload()   |   | - build_bottlenecks_payload()     |
  |     -> boards.py                  |   | - build_segments_payload()        |
  | - build_train_schedule_payload()  |   | - build_trips_payload()           |
  |     -> server.schedule_cache (DI) |   | - build_sessions_payload()        |
  | - build_metrics_summary_payload() |   | - build_db_stats_payload()        |
  |     -> server.metric_registry     |   | - build_export_response()         |
  +-----------------------------------+   +-----------------------------------+
             |                                      |
             v                                      v
  +-----------------------------------+   +-----------------------------------+
  | TelemetryStore + railmon.topology |   | HistoricalRepository (read_only)  |
  | + railmon.safety + MetricRegistry |   |   Database(auto_migrate=False,    |
  +-----------------------------------+   |            read_only=True)        |
                                          +-----------------------------------+
```

### B. Mermaid Sequence Diagram (Request Dispatch & DI Boundaries)

```mermaid
sequenceDiagram
    autonumber
    participant C as Client / Browser
    participant H as WebMapRequestHandler
    participant L as live_api.py / boards.py
    participant A as analytics_api.py
    participant S as TelemetryStore
    participant R as HistoricalRepository (RO)
    participant F as Injected ScheduleCache

    C->>H: GET /api/stations/athens/board?radius_km=80
    H->>L: build_station_board_payload(store, "athens", radius_km=80)
    L->>S: get_snapshot()
    L-->>H: (200, JSON bytes)
    H-->>C: 200 OK (application/json, gzip, ETag)

    C->>H: GET /api/schedules/train/IC52
    H->>L: build_train_schedule_payload(cache, "IC52")
    L->>F: get(None, "IC52")
    F-->>L: cached dict (60s monotonic TTL)
    L-->>H: (200 or 503, JSON bytes)
    H-->>C: 200 OK / 503 Service Unavailable

    C->>H: GET /api/analytics/bottlenecks?limit=25
    H->>A: dispatch_analytics(repo, path, query)
    A->>R: get_corridor_bottlenecks(limit=25)
    R-->>A: List[StationBottleneck]
    A-->>H: (200, JSON bytes)
    H-->>C: 200 OK (application/json)
```

---

## 3. Detailed Workstream Breakdown

### Workstream 1 — Headless Station Board Engine (`railmon/http/web/boards.py`)
1. **Create [`railmon/http/web/boards.py`](../../../railmon/http/web/boards.py)** (`mypy --strict`, zero `railmon.tui` imports):
   - Define frozen dataclass `WebStationBoardEntry`:
     - `train_id: str`, `train_number: str`, `train_type: str`, `origin: str`, `destination: str`, `next_station: str`, `direction: str`, `distance_km: float`, `eta_str: str`, `delay_min: int`, `speed_kmh: float`, `is_ghost: bool`, `sensor_state: str`.
   - Implement `resolve_web_station(query: str, stations: Mapping[str, StationNode]) -> Optional[StationNode]` using `normalize_station_key` and `build_station_index` from [`railmon/topology/loader.py`](../../../railmon/topology/loader.py).
   - Implement `compute_web_station_board(station: StationNode, snapshot: TelemetrySnapshot, stations: Mapping[str, StationNode], radius_km: float = 80.0) -> List[WebStationBoardEntry]`:
     - Evaluate live trains (`snapshot.trains.values()`) and scheduled ghosts (`snapshot.ghosts.values()`) within `radius_km` OR whose `next_station`/`origin`/`destination` resolves to `station`.
     - Compute Haversine distance (`haversine_distance_km`), 16-point compass heading (`calculate_bearing`), and kinematic ETA (`AT`, `<1m`, `~Xm`, `~XhYY`, `--`).
     - Sort by ascending `distance_km` with deterministic `train_number` tie-breaking.
   - Define explicit `__all__`.

---

### Workstream 2 — Live Operational API Router (`railmon/http/web/live_api.py`)
1. **Create [`railmon/http/web/live_api.py`](../../../railmon/http/web/live_api.py)** (`mypy --strict`, explicit `__all__`):
   - Define `ScheduleFetcher = Callable[[Optional[str], str], Optional[Dict[str, Any]]]` and a thread-safe, bounded `WebScheduleCache` (`ttl_sec: float = 60.0`, `max_entries: int = 128`, `time.monotonic()`, FIFO/LRU eviction on cap).
   - Define lightweight `ApiResponse(status: int, body: bytes, content_type: str = "application/json; charset=utf-8", extra_headers: Tuple[Tuple[str, str], ...] = ())` dataclass shared with `analytics_api.py`.
   - Implement pure builder functions (each <= 15 McCabe CC, function names <= 30 chars):
     - **`build_sensor_health_resp(store: TelemetryStore, query: Mapping[str, List[str]]) -> ApiResponse`**:
       - Reads `snapshot = store.get_snapshot()`.
       - Supports optional `?state=<SensorHealthState>` filter (validates against enum; returns `400` on invalid value).
       - Returns `{"generated_at": ..., "counts": {...}, "total": N, "assessments": [...]}` serialized with `allow_nan=False`.
     - **`build_slow_orders_resp(store: TelemetryStore, query: Mapping[str, List[str]]) -> ApiResponse`**:
       - Loads canonical speed limits & slow orders via `railmon.safety.speed.load_speed_limits()` and `load_slow_orders(active_only=...)` (cached on first load).
       - Filters by optional `corridor=` and attaches currently overspeeding trains from `snapshot.trains` (`overspeed_result.is_overspeed`).
     - **`build_station_board_resp(store: TelemetryStore, station_id: str, query: Mapping[str, List[str]], stations: Mapping[str, StationNode]) -> ApiResponse`**:
       - Parses & clamps `radius_km` (`1.0 <= r <= 500.0`, default `80.0`, returns `400` on non-finite/negative).
       - Resolves `station_id` (`404` if not found) and returns station metadata + `entries` from `compute_web_station_board()`.
     - **`build_train_schedule_resp(store: TelemetryStore, schedule_cache: Optional[WebScheduleCache], train_number: str) -> ApiResponse`**:
       - Validates `train_number` (non-empty, `<= 32` chars, safe charset; `400` otherwise).
       - Returns `503` with `{"available": false, "message": "Schedule fetcher not configured"}` if `schedule_cache is None`.
       - Looks up active `schedule_id` from `store.get_snapshot()` if present, calls `schedule_cache.get(schedule_id, train_number)`, attaches `cab_stream_available` metadata, and returns `200` (or `404` if upstream returns `None`, `503` on upstream error without leaking stack traces).
     - **`build_metrics_summary_resp(metric_registry: Any) -> ApiResponse`**:
       - Collects families from `metric_registry.collect_all()` and returns a compact JSON dict of key operational metrics (`active_trains`, `conflicts_by_severity`, `sensor_health_by_state`, `stream_messages_total`, `stream_reconnects_total`, `process_uptime_seconds`, `storage_rows_total` if present).

---

### Workstream 3 — Historical Analytics & Export Router (`railmon/http/web/analytics_api.py`)
1. **Create [`railmon/http/web/analytics_api.py`](../../../railmon/http/web/analytics_api.py)** (`mypy --strict`, explicit `__all__`):
   - Shared query-parameter parsers with strict bounds (`_parse_int_param(query, name, default, minimum, maximum)` clamping `limit` to `1..1000`, `_parse_float_param(...)`, `_parse_str_param(...)`).
   - Guard helper: when `repo is None`, return `503` JSON `{"error": 503, "db_available": false, "message": "Historical SQLite database not attached. Start railmon serve with --db, --record, or --replay."}`.
   - Implement typed endpoint builders (catching `sqlite3.Error` cleanly -> `503`, `ValueError` -> `400`):
     - `build_punctuality_resp(repo, query)` -> `repo.get_corridor_punctuality(corridor=..., start_date=..., end_date=..., on_time_threshold_min=...)`
     - `build_dwell_resp(repo, query)` -> `repo.get_station_dwell_times(train_number=..., start_time=..., end_time=..., speed_threshold_kmh=..., min_dwell_sec=...)` (sliced to `limit`)
     - `build_bottlenecks_resp(repo, query)` -> `repo.get_corridor_bottlenecks(start_time=..., end_time=..., min_dwell_sec=..., limit=...)`
     - `build_segments_resp(repo, query)` -> `repo.get_segment_transit_times(corridor=..., start_time=..., end_time=..., limit=...)`
     - `build_trips_resp(repo, query)` -> `repo.get_active_trips(service_date=..., corridor=..., limit=...)`
     - `build_sessions_resp(repo, query)` -> `repo.get_recording_sessions(limit=...)`
     - `build_db_stats_resp(repo)` -> `repo.get_database_stats()`
     - `build_export_resp(repo, query)` -> supports `format=geojson` (`repo.export_trip_geojson(...)` serialized with `allow_nan=False`) and `format=csv` (`repo.export_csv(query_type=..., target=io.StringIO(), params=...)` — inherits formula-injection neutralization!), returning `Content-Disposition: attachment; filename="railmon_<safe_name>.<ext>"` sanitized via `sanitize_train_identifier`.
   - Provide `dispatch_analytics_route(repo, raw_path, query) -> Optional[ApiResponse]` so `handler.py` delegates all `/api/analytics/*`, `/api/history/{trips,sessions,stats}`, and `/api/export` routes in 3 lines!

---

### Workstream 4 — `WebMapServer`, `WebMapRequestHandler` & CLI `run_serve_mode` Wiring
1. **[`railmon/http/web/daemon.py`](../../../railmon/http/web/daemon.py):**
   - Extend `WebMapServer.__init__` with optional keyword-only (or defaulted) arguments:
     - `schedule_fetcher: Optional[ScheduleFetcher] = None`
     - `repository: Optional[HistoricalRepository] = None` (optional injection for tests)
   - Initialize `self.schedule_cache: Optional[WebScheduleCache] = WebScheduleCache(schedule_fetcher) if schedule_fetcher else None`.
   - Initialize `self._ro_db: Optional[Database] = None` and `self.repository: Optional[HistoricalRepository] = repository`:
     - If `self.repository is None`, resolve `target_db = self.config.replay_db or self.config.db_path`.
     - If `target_db` is set and `Path(target_db).is_file()`, open `self._ro_db = Database(target_db, auto_migrate=False, read_only=True)` and `self.repository = HistoricalRepository(self._ro_db)` (logging a warning and leaving `None` if `sqlite3.Error` / `OSError` occurs so the live map daemon never fails to start).
   - Cache canonical station map `self._stations: Dict[str, StationNode] = load_stations()` once at startup for fast `/api/stations/<id>/board` lookups.
   - In `WebMapServer.stop()`: close `self._ro_db` cleanly in a `try/finally` block if owned by the server.
2. **[`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py):**
   - Add `_send_api_response(self, resp: ApiResponse, is_head: bool = False) -> None` supporting `ETag`, `If-None-Match` (`304`), `gzip` when `accepts_gzip(...)` and `len(body) >= 512`, `extra_headers` (e.g., `Content-Disposition`), security headers, and CORS.
   - Delegate new paths cleanly from `_dispatch()` to `live_api.py` and `analytics_api.py` (keeping `_dispatch()` CC <= 16).
   - Enrich `_handle_health()` payload with `"db_available": self.server.repository is not None` and `"schedule_fetcher_available": self.server.schedule_cache is not None`.
3. **[`railmon/cli/commands/daemons.py`](../../../railmon/cli/commands/daemons.py):**
   - In `run_serve_mode()` (lines 386–410):
     - Set `effective_db_path = db_path if (is_rec or (db_path and os.path.isfile(db_path))) else None` on `ServerConfig.db_path` so passing `--db existing.db` enables read-only analytics even without `--record`.
     - Create `sched_fetcher = _make_sched_fetcher(enrich=True, demo=(source == TelemetrySource.DEMO))` and pass `schedule_fetcher=sched_fetcher` to `WebMapServer(...)`.
4. **[`railmon/http/web/__init__.py`](../../../railmon/http/web/__init__.py):**
   - Export `WebStationBoardEntry`, `compute_web_station_board`, `WebScheduleCache`, and `ApiResponse` in `__all__`.

---

### Workstream 5 — Automated Test Suite (`tests/test_web_dashboard_api.py`)
Create [`tests/test_web_dashboard_api.py`](../../../tests/test_web_dashboard_api.py) with deterministic tests (`TC-F84-P1-01`–`TC-F84-P1-08`) spinning up `WebMapServer(server_address=("127.0.0.1", 0), ...)` against both live/mock `TelemetryStore` and a populated temp SQLite WAL database:
- **`TC-F84-P1-01`**: `GET /api/sensor-health` returns counts + assessments, honors `?state=DROPPED`, rejects invalid `?state=BOGUS` with `400`.
- **`TC-F84-P1-02`**: `GET /api/slow-orders` returns active TSRs, speed limits summary, and overspeeding trains; honors `?corridor=` filter.
- **`TC-F84-P1-03`**: `GET /api/stations/<id>/board` returns distance-sorted approaching trains + ghosts, clamps/validates `radius_km`, and returns `404` for unknown station IDs.
- **`TC-F84-P1-04`**: `GET /api/schedules/train/<num>` uses injected `WebScheduleCache` (verifies second call hits TTL cache without re-invoking fetcher), returns `503` when no fetcher is configured, and rejects invalid train numbers with `400`.
- **`TC-F84-P1-05`**: `GET /api/metrics/summary` and `GET /api/health` return operational summary fields including `db_available` and `schedule_fetcher_available`.
- **`TC-F84-P1-06`**: `GET /api/analytics/{punctuality,dwell,bottlenecks,segments}` and `GET /api/history/{trips,sessions,stats}` return `200` valid JSON against a seeded read-only SQLite WAL database, and clean `503` (`db_available: false`) when no DB is attached.
- **`TC-F84-P1-07`**: `GET /api/export?format=geojson` returns valid RFC 7946 `FeatureCollection` with `Content-Disposition: attachment`; `GET /api/export?format=csv` returns sanitized CSV neutralizing formula-injection payloads (`=SUM(A1)`); invalid `format` returns `400`.
- **`TC-F84-P1-08`**: `HEAD` requests return `200` with `Content-Length` and empty body; `POST` returns `405`; `WebMapServer.stop()` closes the read-only `Database` handle with zero `ResourceWarning`s.

---

## 4. Verification Matrix & Acceptance Criteria

| Check ID | Command / Verification | Pass Criteria |
|---|---|---|
| `TC-F84-P1-01..08` | `python -m unittest tests/test_web_dashboard_api.py -v` | 100% pass across all live, board, schedule, analytics, history, export, and lifecycle tests. |
| `TC-F84-P1-09` | `python -m unittest tests/test_server_daemon.py tests/test_server_models.py tests/test_server_assets.py tests/test_server_sse.py tests/test_cli_serve.py -q` | Zero regressions in existing web server and CLI serve tests. |
| `TC-F84-P1-10` | `python scripts/check_architecture.py --strict` | **0 violations** (`railmon.http.web` has zero `railmon.tui` or `railmon.ingestion` imports; zero intra-package runtime cycles). |
| `TC-F84-P1-11` | `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict` + `--advisory --max-advisory 35` + `refactor_dedup_audit.py --strict` | **0** safety errors/warnings (CC <= 20), advisory count `<= 35`, **0** dedup findings. |
| `TC-F84-P1-12` | `mypy --strict railmon/http/web/boards.py railmon/http/web/live_api.py railmon/http/web/analytics_api.py` | **0** strict typing errors. |

---

## 5. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `feat(web): add headless station board and live operational API routers (F-8.4 Phase 1)` | Workstreams 1 & 2 (`railmon/http/web/boards.py`, `railmon/http/web/live_api.py`) |
| 2 | `feat(web): add read-only SQLite historical analytics, history, and export API router (F-8.4 Phase 1)` | Workstream 3 (`railmon/http/web/analytics_api.py`) |
| 3 | `feat(web,cli): wire modular routers, read-only HistoricalRepository, and DI ScheduleCache into WebMapServer (F-8.4 Phase 1)` | Workstream 4 (`railmon/http/web/daemon.py`, `railmon/http/web/handler.py`, `railmon/http/web/__init__.py`, `railmon/cli/commands/daemons.py`) |
| 4 | `test(web): add TC-F84-P1-01..08 backend API, cache, and read-only SQLite tests` | Workstream 5 (`tests/test_web_dashboard_api.py`) |
| 5 | `docs(features): mark F-8.4 Phase 1 backend routers and repository wiring as completed` | Docs sync (`docs/plans/features/f-8-4-phase-1-backend-routers-and-repository-wiring-plan.md`, `docs/plans/features/f-8-4-unified-all-information-web-dashboard-plan.md`, `docs/README.md`) |
