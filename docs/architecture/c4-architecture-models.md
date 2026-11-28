# Railmon — Detailed C4 Architecture Models

Comprehensive **C4 Model** architectural blueprint (Levels 1–4, plus Dynamic and Deployment views) for **`railmon` v1.0.0** — the zero-dependency Hellenic Railways (`railway.gov.gr`) live train tracker, safety watchdog suite, curses terminal map, SQLite historical analytics engine, and embedded HTTP/Prometheus/GTFS-RT daemon platform.

> [!NOTE]
> All diagrams follow the repository dual-format standard (Mermaid for rich graphical rendering + ASCII for terminal/diff readability) and strictly reflect the enforced 4-layer acyclic architecture verified by [`scripts/check_architecture.py`](../../scripts/check_architecture.py).

---

## Architectural Design Principles

| Principle | Implementation in `railmon` | Verification Mechanism |
|---|---|---|
| **Zero External Runtime Dependencies** | 100% Python 3.10+ stdlib on Linux/macOS (`windows-curses` only on Windows). Custom Proto2 wire codec, HTTP/1.1 bounded servers, SSE parsers, and Braille GIS rasterizer. | [`pyproject.toml`](../../pyproject.toml) |
| **4-Layer Acyclic Package Hierarchy** | Strict downward dependencies across Layer 4 (Presentation/HTTP/CLI), Layer 3 (Services/Store/Storage/Alerts), and Layer 2 (Pure Headless Domain/Topology/Safety). | [`scripts/check_architecture.py`](../../scripts/check_architecture.py) (`ARCH-01`–`ARCH-04`) |
| **Copy-on-Write (CoW) Concurrency** | `TelemetryStore` builds immutable `StateSnapshot` objects under `RLock` (`< 1 ms` read hold); downstream listeners execute outside the store lock via `ListenerRegistry`. | [`railmon/store/telemetry_store.py`](../../railmon/store/telemetry_store.py), [`railmon/store/listeners.py`](../../railmon/store/listeners.py) |
| **Defense-in-Depth Embedded HTTP** | Shared acyclic leaf [`railmon/http/base.py`](../../railmon/http/base.py) enforces bounded `BoundedSemaphore` concurrency, Slowloris header deadlines, DNS-rebinding `Host` allowlists, opt-in CORS, and strict SPA CSP nonces. | `tests/test_http_bounds.py`, `tests/test_http_host_cors.py` |
| **Non-Blocking WAL Persistence** | Dedicated `TelemetryRecorder` daemon drains a bounded FIFO queue (`maxsize=10,000`), applies two-phase `DeadbandFilter`, and batch-commits to SQLite in `WAL` mode. | [`railmon/storage/recorder.py`](../../railmon/storage/recorder.py), [`railmon/storage/db.py`](../../railmon/storage/db.py) |
| **High-Assurance Static Safety** | MISRA C++, AUTOSAR C++14, and NASA JPL Power-of-10 rules adapted for Python (recursion-free graph traversal, bounded queues, explicit exception narrowing, `mypy --strict`). | [`misra-autosar-python-safety-guidelines.md`](./misra-autosar-python-safety-guidelines.md) |

---

## Level 1: System Context Diagram

The System Context diagram defines the system boundary of **`railmon`**, its primary human personas, and all upstream/downstream external systems.

### 1.1 System Context (Mermaid)

```mermaid
flowchart TB
    %% Personas
    DISP["<<Person>>\nRail Operations Dispatcher\n& Analyst\nMonitors live fleet, conflicts,\nstation boards & DVR replay"]
    SRE["<<Person>>\nDevOps / SRE Engineer\nOperates headless daemons,\nPrometheus scraping & alerts"]
    INT["<<Person>>\nTransit Integrator\n& GIS Analyst\nConsumes GTFS-RT feeds &\nGeoJSON/CSV exports"]

    %% Central System
    subgraph SYS_BOUNDARY ["railmon Software System (v1.0.0)"]
        RAILMON["<<Software System>>\nrailmon Platform\n[Python 3.10+ Stdlib]\nReal-time telemetry ingestion,\nsafety watchdogs, TUI/Web maps,\nSQLite analytics, Metrics & GTFS-RT"]
    end

    %% External Systems
    OSE["<<External System>>\nHellenic Railways Portal\n(railway.gov.gr)\n[HTTPS SSE + REST + GeoJSON + HLS]\nSKA Control Hub & HEPOS RTK feed"]
    TILES["<<External System>>\nMap Tile & Leaflet CDNs\n[HTTPS]\nCartoDB / OSM tiles & Leaflet JS\n(loaded by browser SPA)"]
    PROM["<<External System>>\nObservability Stack\n[Prometheus / Grafana / Alertmanager]\nScrapes OpenMetrics / Prometheus"]
    TRANSIT["<<External System>>\nTransit Feed Consumers\n[OpenTripPlanner / MobilityData]\nPolls GTFS-RT v2.0 .pb / .json"]
    NOTIFY["<<External System>>\nAlerting & Notification Targets\n[Slack / Discord / Telegram / Webhook\n& OS Native Notifications]"]
    PLAYER["<<External System>>\nLocal Media Player\n[mpv / vlc / ffplay]\nPlays locomotive HLS cab video"]

    %% Relationships
    DISP -->|"Interactive TUI, CLI,\nWeb SPA (HTTP/SSE)"| RAILMON
    SRE -->|"CLI daemon control,\nSQLite retention & logs"| RAILMON
    INT -->|"CLI history export\n& GTFS-RT HTTP/file"| RAILMON

    RAILMON -->|"HTTPS GET /api/train-stream (SSE)\nGET /api/public/*, /api/msd/geo (REST)"| OSE
    RAILMON -.->|"Browser SPA fetches\nLeaflet & map tiles"| TILES
    PROM -->|"HTTP GET /metrics\n(OpenMetrics 1.0 / Prom 0.0.4)"| RAILMON
    TRANSIT -->|"HTTP GET /gtfs-rt/*.pb|json\n(ETag / 304, gzip)"| RAILMON
    RAILMON -->|"HTTPS POST (SSRF-hardened)\nor OS native notification"| NOTIFY
    RAILMON -->|"Spawns player with\nvalidated HLS playlist URL"| PLAYER
```

### 1.2 System Context (ASCII)

```text
+---------------------------+  +---------------------------+  +---------------------------+
| Rail Operations Dispatcher|  |   DevOps / SRE Engineer   |  |    Transit Integrator     |
|     & Analyst (Person)    |  |         (Person)          |  |     & GIS Analyst         |
+-------------+-------------+  +-------------+-------------+  +-------------+-------------+
              | TUI / CLI / Web SPA          | CLI / Daemons / Logs         | Exports / GTFS-RT
              v                              v                              v
+-----------------------------------------------------------------------------------------+
|                             railmon Platform (v1.0.0)                                   |
|   [Python 3.10+ Stdlib — Zero External POSIX Dependencies — 4-Layer Acyclic Package]    |
+-------+------------------+------------------+------------------+---------------+--------+
        |                  |                  ^                  ^               |
        | HTTPS SSE & REST | HTTPS Webhooks   | HTTP GET         | HTTP GET      | Spawn
        | (/train-stream,  | & OS Toast/Bell  | /metrics         | /gtfs-rt/*    | HLS URL
        v                  v                  |                  |               v
+---------------+  +---------------+  +-------+-------+  +-------+-------+  +-------------+
| railway.gov.gr|  | Slack/Discord |  |  Prometheus / |  | OpenTripPlan /|  | mpv / vlc / |
| (OSE / HEPOS) |  | Telegram / OS |  |    Grafana    |  | GTFS-RT Apps  |  |   ffplay    |
+---------------+  +---------------+  +---------------+  +---------------+  +-------------+
```

### 1.3 External System Interfaces

| External System | Direction | Protocol & Format | Key Security & Resilience Controls |
|---|---|---|---|
| **Hellenic Railways (`railway.gov.gr`)** | Outbound (Pull/Stream) | HTTPS/1.1+ SSE (`text/event-stream`), REST JSON, MSD GeoJSON, HLS manifest | WHATWG SSE parser, exponential backoff + `Retry-After` on HTTP 429/5xx, redirect & URL validation, WGS84 Greece bounding-box check (`19–29°E`, `34–42°N`). |
| **Prometheus / Grafana / Alertmanager** | Inbound (Scrape) | HTTP/1.1 `GET /metrics`, `GET /health` (Prometheus 0.0.4 / OpenMetrics 1.0.0, optional `gzip`) | Loopback-only default bind (`127.0.0.1:9100`), `Host` allowlist, opt-in CORS (`--cors`), `scrape_timeout_seconds` (`504` guard), `BoundedSemaphore(64)`. |
| **GTFS-Realtime Consumers** | Inbound (Poll) or File | HTTP/1.1 `GET /gtfs-rt/*.pb\|.json` (Proto2 wire binary / ProtoJSON) or atomic `.pb` files | Loopback default (`127.0.0.1:8085`), `ETag` / `If-None-Match` (`304`), monotonic `FeedCache`, atomic temp-file swap on Windows/POSIX. |
| **Webhook & OS Notification Targets** | Outbound (Push) | HTTPS `POST` (Slack/Discord/Telegram/Generic JSON); OS argv/env (`notify-send`, `osascript`, PowerShell Toast) | SSRF IP/DNS validation blocking loopback/private/link-local ranges, secret redaction in logs, out-of-band OS notification text (zero shell interpolation). |
| **Local Media Players** | Outbound (Subprocess) | Local process exec (`mpv`, `vlc`, `ffplay`) with validated HTTPS HLS URL | Allowlisted player binary lookup (`shutil.which`), URL scheme/host validation, `shell=False`. |
| **Map Tile & Leaflet CDNs** | Browser-side | HTTPS (`unpkg.com`, `*.basemaps.cartocdn.com`, `*.tile.openstreetmap.org`) | Strict per-request CSP nonce header built by `build_spa_csp_header()`. |

---

## Level 2: Container Diagram

The Container diagram zooms inside the **`railmon` Platform** boundary, illustrating its independently executable runtime modes, in-process subsystems, embedded HTTP daemons, and persistent SQLite data stores.

### 2.1 Container Diagram (Mermaid)

```mermaid
flowchart TB
    %% External actors/systems
    USER["<<Person>>\nOperator / Analyst"]
    BROWSER["<<External>>\nWeb Browser\n(Leaflet SPA)"]
    PROM["<<External>>\nPrometheus Scraper"]
    GTFS_CLI["<<External>>\nGTFS-RT Consumer"]
    OSE["<<External System>>\nrailway.gov.gr\n(SSE + REST)"]
    WEBHOOKS["<<External System>>\nWebhooks & OS\nNotifications"]

    subgraph RAILMON ["railmon Process / Deployment Boundary (Python 3.10+)"]
        CLI["<<Container>>\nCLI Composition Root\n[railmon.cli]\nArgparse subcommands, signal\nhandlers & mode orchestration"]

        subgraph PRES ["Layer 4: Presentation & Embedded HTTP Daemons"]
            TUI["<<Container>>\nInteractive Curses TUI\n[railmon.tui]\n15 FPS Braille map, roster,\ninspector, DVR & modals"]
            WEB["<<Container>>\nWeb Map Daemon\n[railmon.http.web :8080]\nLeaflet SPA, REST /api/*,\nSSE /api/stream + mounted feeds"]
            METRICS["<<Container>>\nMetrics Exporter Daemon\n[railmon.http.metrics :9100]\nPrometheus 0.0.4 &\nOpenMetrics 1.0.0"]
            GTFS["<<Container>>\nGTFS-RT Server & Exporter\n[railmon.http.gtfs_rt :8085]\nProto2 .pb, ProtoJSON .json\n& atomic file writer"]
        end

        subgraph APPL ["Layer 3: Application Services & State"]
            INGEST["<<Container>>\nIngestion & Simulation Engine\n[railmon.ingestion]\nRailwayGovClient, StreamWorker,\nReplayWorker, MockEngine, Cab"]
            STORE["<<Container>>\nIn-Memory Telemetry Core\n[railmon.store]\nCoW TelemetryStore (RLock)\n& ListenerRegistry Bus"]
            ALERTS["<<Container>>\nWatchdog & Push Alerting\n[railmon.alerts]\nWatchdogEvaluator, Webhook &\nOS Notification Dispatchers"]
            STORAGE_SVC["<<Container>>\nPersistence & Analytics Engine\n[railmon.storage]\nTelemetryRecorder, DeadbandFilter,\nRepository, Analytics & Archiver"]
        end

        subgraph CORE ["Layer 2: Pure Headless Domain & GIS Kernel"]
            KERNEL["<<Container>>\nDomain, Topology & Safety Kernel\n[railmon.domain / topology / safety]\nDTOs, Corridor Snapping, GIS,\nConflict/Speed/Sensor Watchdogs"]
        end

        DB[("<<Container: Database>>\nSQLite WAL Telemetry DB\n[railway_history.db]\nSchema V2, B-tree indexes,\nPOSIX 0600")]
        ARCHIVE_DB[("<<Container: Database>>\nSQLite Archive DB\n[*_archive.db]\nChunked rolling retention\narchive")]
    end

    %% Actor connections
    USER -->|"CLI flags & subcommands"| CLI
    CLI -->|"Launches"| TUI
    CLI -->|"Starts"| WEB
    CLI -->|"Starts"| METRICS
    CLI -->|"Starts"| GTFS
    CLI -->|"Direct REST / History /\nWatch / Record commands"| INGEST
    CLI -->|"Analytics & Exports"| STORAGE_SVC

    BROWSER -->|"HTTP :8080 (SPA, REST, SSE)"| WEB
    PROM -->|"HTTP :9100 /metrics\nor :8080 /metrics"| METRICS
    PROM -.->|"Mounted /metrics"| WEB
    GTFS_CLI -->|"HTTP :8085 /gtfs-rt/*\nor :8080 /gtfs-rt/*"| GTFS
    GTFS_CLI -.->|"Mounted /gtfs-rt/*"| WEB

    %% Internal flows
    INGEST -->|"HTTPS SSE & REST"| OSE
    INGEST -->|"update_positions()\n& multiplexed SSE events"| STORE
    INGEST -->|"Enqueue batch (non-blocking)\nFIFO queue maxsize=10,000"| STORAGE_SVC
    STORE -->|"TelemetryListener fan-out\n(outside store lock)"| WEB
    STORE -->|"TelemetryListener fan-out"| ALERTS
    TUI -->|"get_snapshot() (<1ms)\n& camera/filter controls"| STORE
    WEB -->|"get_snapshot() (<1ms)"| STORE
    METRICS -->|"Lock-free snapshot &\nread-only DB stats"| STORE
    METRICS -->|"Read-only WAL stats"| DB
    GTFS -->|"Snapshot & FeedCache\n(or --from-db)"| STORE
    GTFS -.->|"Historical --from-db"| STORAGE_SVC

    STORE -->|"Evaluates safety &\nsnaps coordinates"| KERNEL
    ALERTS -->|"Evaluates rules"| KERNEL
    ALERTS -->|"HTTPS / OS Toast / Bell"| WEBHOOKS
    STORAGE_SVC -->|"Batch WAL writes &\nanalytical SQL reads"| DB
    STORAGE_SVC -->|"Chunked archive_before()"| ARCHIVE_DB
```

### 2.2 Container Diagram (ASCII)

```text
                        +---------------------------------------+
                        |   CLI Composition Root (railmon.cli)  |
                        |   32 subcommands, signals, logging    |
                        +---+-------+-----------+-----------+---+
                            |       |           |           |
       +--------------------+       |           |           +--------------------+
       v                            v           v                                v
+-------------+            +--------------+ +--------------+            +----------------+
| Curses TUI  |            | Web Map :8080| | Metrics :9100|            | GTFS-RT :8085  |
| railmon.tui |            | http.web     | | http.metrics |            | http.gtfs_rt   |
+------+------+            +------+-------+ +------+-------+            +--------+-------+
       | get_snapshot()           | SSE/Snapshot   | Scrape                      | FeedCache
       +--------------------------+-------+--------+-----------------------------+
                                          v
                     +--------------------+--------------------+
                     |  In-Memory Telemetry Core (railmon.store)|
                     |  CoW TelemetryStore + ListenerRegistry   |
                     +----+---------------+---------------+----+
                          ^               |               |
          SSE/Mock/Replay |               | Listener Bus  | Domain/GIS/Safety
                          |               v               v
              +-----------+-----+  +------+------+  +-----+--------------------+
              | Ingestion Engine|  | Alerting    |  | Headless Kernel (Layer 2)|
              | railmon.ingestion| | railmon.    |  | domain, topology, safety |
              +--------+--------+  | alerts      |  +--------------------------+
                       |           +-------------+
                       | Queue (10k)
                       v
              +--------+----------------------------------+
              | Persistence & Analytics (railmon.storage) |
              | Recorder, DeadbandFilter, Repo, Archiver  |
              +--------+-------------------------+--------+
                       v                         v
              [(railway_history.db)]    [(*_archive.db)]
               SQLite WAL Schema V2      Rolling Archive
```

### 2.3 Container Inventory

| Container | Package Path | Runtime / Threading Model | Default Bind / Interface | Primary Responsibilities |
|---|---|---|---|---|
| **CLI Composition Root** | [`railmon/cli/`](../../railmon/cli/main.py) | Main thread; `SIGINT`/`SIGTERM`/`SIGHUP` handlers | `railmon` binary / `python -m railmon` | Parses 32 subcommands/aliases, configures rotating logs, wires dependencies, executes graceful shutdown. |
| **Interactive Curses TUI** | [`railmon/tui/`](../../railmon/tui/app.py) | Main thread event loop (1–15 FPS, idle redraw suppression) | POSIX `curses` / `windows-curses` | Braille $2\times 4$ map canvas, conformal projection, roster/inspector/timetable modals, mouse, themes, DVR scrubbing. |
| **Web Map Daemon** | [`railmon/http/web/`](../../railmon/http/web/daemon.py) | `BoundedHTTPServer` thread pool (`max_connections=64`) + `SSEBroadcaster` (`max_sse_clients=32`) | `127.0.0.1:8080` | Serves zero-build Leaflet SPA with CSP nonce, GeoJSON layers, `/api/trains`, `/api/stream` SSE, plus optional mounted `/metrics` and `/gtfs-rt/*`. |
| **Metrics Exporter Daemon** | [`railmon/http/metrics/`](../../railmon/http/metrics/server.py) | `BoundedHTTPServer` (`max_connections=64`, `scrape_timeout=10s`) | `127.0.0.1:9100` | Collects 27 canonical metric families (train, watchdog, stream, storage, process); negotiates Prometheus 0.0.4 & OpenMetrics 1.0.0. |
| **GTFS-RT Server & Exporter** | [`railmon/http/gtfs_rt/`](../../railmon/http/gtfs_rt/server.py) | `BoundedHTTPServer` (`max_connections=64`) or CLI `--watch` / `--from-db` | `127.0.0.1:8085` | Maps live or historical state to GTFS-RT v2.0 VehiclePositions, TripUpdates, ServiceAlerts; encodes Proto2 binary wire format & ProtoJSON. |
| **Ingestion & Simulation Engine** | [`railmon/ingestion/`](../../railmon/ingestion/workers.py) | Daemon threads (`StreamWorker`, `ReplayWorker`, `MockTelemetryEngine`) | Outbound HTTPS to `railway.gov.gr` | Consumes multiplexed SSE (`trainPositionsUx`, `delayUpdates`, `trainHistory`, `scheduleCards`), queries REST/GeoJSON/HLS, runs offline physics simulator. |
| **In-Memory Telemetry Core** | [`railmon/store/`](../../railmon/store/telemetry_store.py) | Thread-safe `RLock` + 1 Hz background tick + CoW `StateSnapshot` | In-process Python API | Maintains active `TrainRecord` registry, breadcrumbs, ghost runs, duplicate train disambiguation, safety alert caches, and `ListenerRegistry`. |
| **Watchdog & Push Alerting** | [`railmon/alerts/`](../../railmon/alerts/evaluator.py) | Synchronous or listener-driven evaluation | Outbound HTTPS webhooks / OS IPC | Evaluates proximity, delay, conflict, sensor-freeze, and overspeed triggers; dispatches SSRF-hardened webhooks, desktop toasts, and terminal bell. |
| **Persistence & Analytics Engine** | [`railmon/storage/`](../../railmon/storage/recorder.py) | Dedicated `TelemetryRecorder` daemon thread + read-only query connections | SQLite3 WAL (`railway_history.db`) | Two-phase `DeadbandFilter`, batched `executemany` commits, disk-full circuit breaker, rolling archival, punctuality/dwell/bottleneck SQL, RFC 7946 GeoJSON/CSV export. |
| **Domain, Topology & Safety Kernel** | [`railmon/domain/`](../../railmon/domain/models.py), [`railmon/topology/`](../../railmon/topology/geometry.py), [`railmon/safety/`](../../railmon/safety/conflicts.py) | Pure stateless functions & immutable frozen dataclasses | In-process Python API (0 I/O, 0 `curses`) | Canonical DTOs, Athens timezone/EEST handling, embedded JSON rail graph (`tracks`, `stations`, `infrastructure`, `speed_limits`), track snapping, conflict/speed/sensor watchdogs. |

---

## Level 3: Component Diagrams

### 3.1 4-Layer Acyclic Package Governance Architecture

Every module under `railmon/` is statically audited by [`scripts/check_architecture.py`](../../scripts/check_architecture.py) against four machine-enforced rules (`ARCH-01`–`ARCH-04`). Legacy top-level packages (`train_tracker.py`, `tui/`, `storage/`, `server/`, `exporter/`, `gtfs_rt/`, `railmon_http.py`, `railmon_watchdog.py`) act strictly as backward-compatibility shims and may never be imported by `railmon/`.

```mermaid
flowchart TD
    subgraph L4 ["Layer 4: Presentation, HTTP Daemons & Composition Root"]
        CLI["railmon.cli\n(Sole Composition Root)"]
        TUI["railmon.tui\n(Curses Presentation)"]
        HTTP_WEB["railmon.http.web\n(Web Map SPA & SSE)"]
        HTTP_MET["railmon.http.metrics\n(Prometheus/OpenMetrics)"]
        HTTP_GTFS["railmon.http.gtfs_rt\n(GTFS-RT v2.0)"]
        HTTP_BASE["railmon.http.base\n(Pure Stdlib Acyclic Leaf\n0 internal deps)"]
    end

    subgraph L3 ["Layer 3: Application Services & Persistence (Strictly Headless)"]
        INGEST["railmon.ingestion\n(Client, Workers, Cab)"]
        STORE["railmon.store\n(TelemetryStore + ListenerRegistry)"]
        ALERTS["railmon.alerts\n(Evaluator & Dispatchers)"]
        STORAGE["railmon.storage\n(DB, Recorder, Repo, Analytics)"]
    end

    subgraph L2 ["Layer 2: Pure Headless Domain & GIS Kernel (Zero curses / I/O)"]
        SAFETY["railmon.safety\n(Conflicts, Sensor Health, Speed)"]
        TOPO["railmon.topology\n(Geometry, Corridors, Infra, JSON Data)"]
        DOMAIN["railmon.domain\n(Models, Enums, TZ, Logging, Version\n0 internal deps)"]
    end

    CLI --> TUI
    CLI --> HTTP_WEB
    CLI --> HTTP_MET
    CLI --> HTTP_GTFS
    CLI --> INGEST
    CLI --> STORE
    CLI --> ALERTS
    CLI --> STORAGE

    TUI --> INGEST
    TUI --> STORE
    TUI --> ALERTS
    TUI --> STORAGE

    HTTP_WEB --> HTTP_BASE
    HTTP_WEB --> HTTP_MET
    HTTP_WEB --> HTTP_GTFS
    HTTP_WEB --> STORE
    HTTP_WEB --> STORAGE

    HTTP_MET --> HTTP_BASE
    HTTP_MET --> STORE
    HTTP_MET --> STORAGE

    HTTP_GTFS --> HTTP_BASE
    HTTP_GTFS --> STORE
    HTTP_GTFS --> STORAGE

    INGEST --> STORE
    INGEST --> STORAGE
    STORE --> SAFETY
    STORE --> TOPO
    ALERTS --> TOPO
    STORAGE --> DOMAIN
    SAFETY --> TOPO
    TOPO --> DOMAIN
```

```text
+---------------------------------------------------------------------------------+
|                   ARCHITECTURAL GOVERNANCE RULES (CI STRICT)                    |
+---------+-----------------------------------------------------------------------+
| Rule ID | Automated AST / Symtable Enforcement (scripts/check_architecture.py)  |
+---------+-----------------------------------------------------------------------+
| ARCH-01 | Zero circular imports across all railmon.* modules (iterative DFS).   |
| ARCH-02 | Strict layer matrix: no upward imports, zero curses in headless       |
|         | subsystems, zero legacy shim imports, 0 deps in domain & http.base.   |
| ARCH-03 | Zero runtime monkey-patching of store methods (.update_positions,     |
|         | .ingest_replay_observations, .replace_replay_state).                  |
| ARCH-04 | Zero undefined global symbols via stdlib symtable across railmon/.    |
+---------+-----------------------------------------------------------------------+
```

---

### 3.2 Core Telemetry, Topology & Safety Kernel Components (Layers 2 & 3)

```mermaid
flowchart LR
    subgraph DOMAIN ["railmon.domain (Layer 2 Leaf)"]
        D_MOD["models.py\nTrainPosition, DelayUpdate,\nGhostTrain, TrainHistoryPoint"]
        D_ENUM["enums.py\nConnectionStatus, ThemeProfile"]
        D_TZ["timezone.py\nAthens EET/EEST & UTC ISO"]
        D_LOG["logging.py\nRotatingFileHandler setup"]
    end

    subgraph TOPO ["railmon.topology (Layer 2)"]
        T_LOAD["loader.py + data/*.json\ntracks, stations, infra, speed_limits"]
        T_GEO["geometry.py\nGeoPoint, Haversine, Orthogonal\nTrack Snapping, Presets"]
        T_CORR["corridors.py\nCorridor Normalization &\nShared-Trunk Families"]
        T_INFRA["infrastructure.py\nTunnel/Bridge/Signal GIS &\ndetect_train_tunnel()"]
        T_NAMES["station_names.py\nEL/EN Alias & ID Resolver"]
    end

    subgraph SAFETY ["railmon.safety (Layer 2)"]
        S_CONF["conflicts.py\nHeadway & Opposing-Train\nAlong-Track Conflict Watchdog"]
        S_SENS["sensor_health.py\nTelemetry Drop, Tunnel Grace &\nSensor Freeze Watchdog"]
        S_SPD["speed.py\nCorridor Speed Limits &\nTemporary Slow Orders (TSR)"]
    end

    subgraph STORE ["railmon.store (Layer 3)"]
        ST_CORE["telemetry_store.py\nTelemetryStore (RLock + CoW)\nTrainRecord, StateSnapshot,\nStale Pruning & 1Hz Tick"]
        ST_BUS["listeners.py\nTelemetryListener Protocol\nListenerRegistry (Fault-Isolated)"]
    end

    T_LOAD --> T_GEO
    T_LOAD --> T_INFRA
    T_GEO --> T_CORR
    T_CORR --> S_CONF
    T_INFRA --> S_SENS
    T_LOAD --> S_SPD

    ST_CORE --> S_CONF
    ST_CORE --> S_SENS
    ST_CORE --> S_SPD
    ST_CORE --> ST_BUS
    T_GEO --> D_MOD
    S_CONF --> D_MOD
    ST_CORE --> D_MOD
    ST_CORE --> D_ENUM
```

---

### 3.3 Persistence & Historical Analytics Components (`railmon.storage`)

```mermaid
flowchart TD
    PRODUCER["StreamWorker / Replay / CLI\n(Non-blocking put_nowait)"]
    QUEUE["Bounded FIFO Queue\n(maxsize=10,000, drop counter)"]

    subgraph STORAGE ["railmon.storage (Layer 3)"]
        REC["recorder.py\nTelemetryRecorder (Daemon)\nBatching: 50 rows or 2.0s flush\nDisk-full circuit breaker"]
        FILT["filter.py\nDeadbandFilter (Two-Phase)\n15m spatial / 1m delay / 60s HB\nPost-commit state promotion"]
        DB_MGR["db.py\nDatabase Connection Manager\nWAL mode, foreign_keys=ON,\n0600 POSIX perms, lock retry"]
        SCHEMA["schema.py\nDDL & Idempotent Migrations\nPRAGMA user_version = 2"]
        ARCH["archiver.py\nRolling Retention Archiver\nChunked TOCTOU/PK-safe\narchive_before() + backoff"]
        REPO["repository.py + repository_helpers.py\nTrip, Trajectory, Schedule &\nRead-Only DB Stats Queries"]
        ANL["analytics.py\nPunctuality, Dwell Percentiles,\nBottlenecks & Run-Island Segments"]
        EXP["exporters.py\nRFC 7946 GeoJSON &\nCSV (Formula-Injection Safe)"]
    end

    SQLITE[("railway_history.db\n(SQLite3 WAL)")]
    ARCH_DB[("*_archive.db\n(SQLite3 WAL)")]

    PRODUCER --> QUEUE
    QUEUE --> REC
    REC --> FILT
    REC -->|"Batch executemany()"| DB_MGR
    REC -.->|"Periodic retention"| ARCH
    SCHEMA --> DB_MGR
    DB_MGR --> SQLITE
    ARCH --> SQLITE
    ARCH --> ARCH_DB
    REPO -->|"Concurrent WAL reads"| DB_MGR
    ANL --> REPO
    EXP --> REPO
```

---

### 3.4 Embedded HTTP Daemon Suite & Shared Bounded Base (`railmon.http`)

All three HTTP daemons inherit from [`railmon/http/base.py`](../../railmon/http/base.py) (`BoundedHTTPServer` + `BoundedHTTPRequestHandler`), guaranteeing uniform Slowloris protection, connection caps, RFC 9112 `503` overload rejection, and DNS-rebinding `Host` validation without introducing circular dependencies.

```mermaid
flowchart TD
    subgraph BASE ["railmon.http.base (Pure Stdlib Leaf — 0 internal deps)"]
        B_SRV["BoundedHTTPServer\nBoundedSemaphore(64), Backlog(64)\nRFC 9112 503 Overload Rejector"]
        B_HND["BoundedHTTPRequestHandler\n_DeadlineSocketReader (10s),\n64KB Header Cap, Keep-Alive Cap,\nLoopback Host & CORS Validators"]
    end

    subgraph WEB ["railmon.http.web (:8080)"]
        W_SRV["daemon.py — WebMapServer"]
        W_HND["handler.py — WebMapRequestHandler\n/, /api/trains, /api/stream,\n/api/tracks|stations|infra|speed-limits\n+ mounted /metrics & /gtfs-rt/*"]
        W_SSE["sse.py — SSEBroadcaster\nTelemetryListener subscriber\nCap: 32 clients, write timeout 10s"]
        W_AST["assets.py\nEmbedded Leaflet SPA HTML\n(Per-request CSP Nonce) + GeoJSON"]
    end

    subgraph METRICS ["railmon.http.metrics (:9100)"]
        M_SRV["server.py — MetricsServer\nMetricsRequestHandler\n/metrics, /health, / (504 deadline)"]
        M_COL["collector.py — MetricRegistry\nTrain, Watchdog, Stream,\nStorage (RO SQLite) & Process"]
        M_FMT["formatter.py — MetricsFormatter\nPrometheus 0.0.4 &\nOpenMetrics 1.0.0 + RFC 9110 Accept"]
    end

    subgraph GTFS ["railmon.http.gtfs_rt (:8085)"]
        G_SRV["server.py — GtfsRtServer\nGtfsRtHandler\n/gtfs-rt/{feed,vehicle-positions,\ntrip-updates,alerts}.{pb,json}"]
        G_MAP["mapper.py — GtfsRtMapper & FeedCache\nMonotonic TTL cache, km/h->m/s,\nmin->sec, EET/EEST timestamps"]
        G_WIRE["wire.py — Proto2 Wire Codec\nZero-dep varint/length-delimited\nbinary encoder + ProtoJSON"]
        G_EXP["exporter.py — Atomic File Exporter\nTemp-file + os.replace() writer"]
    end

    W_SRV --> B_SRV
    W_HND --> B_HND
    W_SRV --> W_HND
    W_HND --> W_SSE
    W_HND --> W_AST
    W_HND -.->|"Reuses formatter"| M_FMT
    W_HND -.->|"Reuses route/ETag"| G_SRV

    M_SRV --> B_SRV
    M_SRV --> B_HND
    M_SRV --> M_COL
    M_SRV --> M_FMT

    G_SRV --> B_SRV
    G_SRV --> B_HND
    G_SRV --> G_MAP
    G_MAP --> G_WIRE
    G_EXP --> G_WIRE
```

---

### 3.5 Interactive Curses TUI & Alerting Components (`railmon.tui` & `railmon.alerts`)

```mermaid
flowchart LR
    subgraph TUI ["railmon.tui (Layer 4)"]
        APP["app.py — TUIApp\nModal event loop (NORMAL, SEARCH,\nHELP, TIMETABLE), keyboard/mouse,\n1–15 FPS throttle, signal teardown"]
        VS["view_state.py — TUIViewState\nCamera pan/zoom, follow lock,\nsort/filter/layer toggles, DVR state"]
        CANVAS["canvas.py — BrailleCanvas\n2x4 dot matrix (U+2800..U+28FF),\nBresenham rasterizer, ASCII fallback,\nconformal 2.15 aspect projection"]
        REND["renderer.py — TUIRenderer\nPaneGeometry, Map/Roster/Inspector/\nHeader/Status/Modal subwindows,\nnoutrefresh() + doupdate()"]
        THEME["theme.py — ThemeManager\n5 profiles: azure, amber, matrix,\nsolarized, monochrome + safe init_pair"]
        MOCK["mock_engine.py — MockTelemetryEngine\nOffline kinematic corridor simulator"]
    end

    subgraph ALERTS ["railmon.alerts (Layer 3)"]
        EVAL["evaluator.py — WatchdogEvaluator\nWatchConfig, cooldown & hysteresis,\nproximity/delay/conflict/freeze triggers"]
        DISP["dispatchers.py\nSSRF-hardened Webhooks (Slack/Discord/\nTelegram/Generic), OS Toast, Bell"]
    end

    STORE["railmon.store\nTelemetryStore"]

    APP --> VS
    APP --> REND
    APP --> STORE
    REND --> CANVAS
    REND --> THEME
    REND --> VS
    MOCK --> STORE
    STORE -->|"TelemetryListener"| EVAL
    EVAL --> DISP
```

---

## Level 4: Code-Level Models

### 4.1 Core Domain, TelemetryStore & Listener Bus (`classDiagram`)

```mermaid
classDiagram
    class TrainPosition {
        +str id
        +str train_number
        +Optional~str~ locomotive_number
        +float lat
        +float lng
        +float speed
        +float course
        +Optional~float~ track_heading
        +int delay
        +Optional~str~ corridor
        +Optional~int~ chainage_m
        +Optional~str~ next_station
        +str timestamp
    }

    class TrainRecord {
        +str key
        +TrainPosition position
        +float last_updated
        +Deque~HistoricalBreadcrumb~ breadcrumbs
        +Optional~SensorHealthAssessment~ sensor_health
        +Optional~SpeedEnforcementResult~ speed_status
    }

    class StateSnapshot {
        <<frozen>>
        +Mapping~str, TrainRecord~ trains
        +Tuple~ConflictAlert, ...~ conflicts
        +Mapping~str, GhostTrain~ ghosts
        +ConnectionStatus connection_status
        +float generated_at
        +int total_packets_received
    }

    class TelemetryListener {
        <<Protocol>>
        +on_positions_updated(positions: Sequence~TrainPosition~) None
    }

    class ListenerRegistry {
        -Lock _lock
        -Tuple~TelemetryListener, ...~ _listeners
        +add(listener: TelemetryListener) None
        +remove(listener: TelemetryListener) None
        +notify(positions: Sequence~TrainPosition~) None
    }

    class TelemetryStore {
        -RLock _lock
        -Dict~str, TrainRecord~ _trains
        -ListenerRegistry _listeners
        -Optional~StateSnapshot~ _cached_snapshot
        +update_positions(positions: Sequence~TrainPosition~) None
        +apply_delay_updates(updates: Sequence~DelayUpdate~) None
        +get_snapshot() StateSnapshot
        +add_listener(listener: TelemetryListener) None
        +prune_stale(now: float) int
    }

    TelemetryStore "1" *-- "1" ListenerRegistry : owns
    TelemetryStore "1" o-- "*" TrainRecord : tracks
    TelemetryStore ..> StateSnapshot : produces (CoW)
    TrainRecord "1" *-- "1" TrainPosition : wraps
    ListenerRegistry "1" o-- "*" TelemetryListener : notifies outside lock
```

---

### 4.2 Bounded HTTP Server Inheritance Hierarchy (`classDiagram`)

```mermaid
classDiagram
    class ThreadingHTTPServer {
        <<stdlib http.server>>
    }
    class BaseHTTPRequestHandler {
        <<stdlib http.server>>
    }

    class HttpLimitsConfig {
        <<frozen>>
        +int max_connections = 64
        +int max_reject_workers = 8
        +float request_timeout_sec = 10.0
        +float header_timeout_sec = 10.0
        +float keepalive_timeout_sec = 5.0
        +int max_keepalive_requests = 100
        +int max_header_bytes = 65536
        +Tuple~str, ...~ allowed_hosts
    }

    class BoundedHTTPServer {
        +HttpLimitsConfig limits
        -BoundedSemaphore _conn_sem
        +process_request(request, client_address) None
        -_reject_overload(request) None
    }

    class BoundedHTTPRequestHandler {
        +parse_request() bool
        +validate_host_header() bool
        +prepare_sse_stream(timeout_sec: float) None
    }

    class WebMapServer {
        +ServerConfig config
        +TelemetryStore store
        +SSEBroadcaster broadcaster
    }
    class MetricsServer {
        +ExporterConfig config
        +MetricRegistry registry
    }
    class GtfsRtServer {
        +GtfsRtConfig config
        +GtfsRtMapper mapper
        +FeedCache cache
    }

    ThreadingHTTPServer <|-- BoundedHTTPServer
    BaseHTTPRequestHandler <|-- BoundedHTTPRequestHandler
    BoundedHTTPServer *-- HttpLimitsConfig
    BoundedHTTPServer <|-- WebMapServer
    BoundedHTTPServer <|-- MetricsServer
    BoundedHTTPServer <|-- GtfsRtServer
```

---

### 4.3 SQLite Historical Database Schema V2 (`erDiagram`)

Matches [`railmon/storage/schema.py`](../../railmon/storage/schema.py) (`CURRENT_SCHEMA_VERSION = 2`).

```mermaid
erDiagram
    schema_migrations {
        INTEGER version PK
        TIMESTAMP applied_at
        TEXT description
    }

    trains {
        TEXT train_number PK
        TEXT locomotive_number
        TEXT default_name
        TEXT train_type
        TEXT service_type
        TIMESTAMP first_observed_at
        TIMESTAMP last_observed_at
    }

    scheduled_trips {
        TEXT schedule_id PK
        TEXT train_number FK
        TEXT origin
        TEXT destination
        TEXT corridor
        TEXT service_date
        TIMESTAMP scheduled_departure
        TIMESTAMP scheduled_arrival
        TEXT raw_json
        TIMESTAMP created_at
    }

    schedule_stops {
        INTEGER id PK
        TEXT schedule_id FK
        INTEGER stop_sequence UK
        TEXT station_id
        TEXT station_name
        TIMESTAMP scheduled_arrival
        TIMESTAMP scheduled_departure
        TIMESTAMP actual_arrival
        TIMESTAMP actual_departure
        TEXT platform
        INTEGER delay_sec
    }

    telemetry_history {
        INTEGER id PK
        TEXT train_number FK
        TEXT schedule_id FK
        TEXT vehicle_id
        TIMESTAMP recorded_at
        REAL recorded_epoch
        REAL lat
        REAL lng
        REAL speed
        REAL course
        REAL track_heading
        REAL altitude
        INTEGER delay_min
        TEXT status
        REAL progress
        INTEGER chainage_m
        INTEGER dist_to_dest_m
        TEXT next_station
        TEXT corridor
    }

    recording_sessions {
        INTEGER session_id PK
        TIMESTAMP started_at
        TIMESTAMP ended_at
        TEXT mode
        INTEGER total_records_written
        TEXT client_version
    }

    trains ||--o{ scheduled_trips : "operates"
    trains ||--o{ telemetry_history : "emits"
    scheduled_trips ||--o{ schedule_stops : "calls at"
    scheduled_trips ||--o{ telemetry_history : "records under"
```

---

## Supplementary C4 Views

### 5.1 Dynamic View — Live SSE Ingestion, Safety Evaluation & Multi-Consumer Fan-Out

```mermaid
sequenceDiagram
    autonumber
    participant OSE as railway.gov.gr (SSE)
    participant SW as StreamWorker (Daemon)
    participant ST as TelemetryStore (RLock)
    participant SAF as Safety & Topology Kernel
    participant BUS as ListenerRegistry
    participant SSE as Web SSEBroadcaster
    participant REC as TelemetryRecorder (Daemon)
    participant DB as SQLite WAL DB
    participant TUI as TUI / HTTP Readers

    SW->>OSE: HTTPS GET /api/train-stream (Accept: text/event-stream)
    OSE-->>SW: event: trainPositionsUx + JSON batch
    SW->>SW: Parse & bounds-check TrainPosition DTOs

    par Non-blocking Persistence Enqueue
        SW->>REC: queue.put_nowait(batch)
        REC->>REC: DeadbandFilter.should_record()
        REC->>DB: BEGIN + executemany() + COMMIT (WAL)
        REC->>REC: DeadbandFilter.commit_state()
    and In-Memory State Update & Fan-Out
        SW->>ST: update_positions(batch)
        activate ST
        ST->>SAF: Snap track, evaluate speed/sensor/conflicts
        SAF-->>ST: Updated assessments & ConflictAlerts
        ST->>ST: Rebuild immutable CoW StateSnapshot
        deactivate ST
        Note over ST,BUS: Store RLock released BEFORE listener dispatch
        ST->>BUS: notify(batch)
        BUS->>SSE: on_positions_updated(batch)
        SSE-->>TUI: Push SSE frame to <=32 web clients
    end

    TUI->>ST: get_snapshot() (<1ms lock hold)
    ST-->>TUI: Immutable StateSnapshot
```

### 5.2 Dynamic View — StreamWorker Connection State Machine

```mermaid
stateDiagram-v2
    [*] --> DISCONNECTED
    DISCONNECTED --> CONNECTING : start()
    CONNECTING --> CONNECTED : HTTP 200 text/event-stream
    CONNECTING --> RECONNECTING : Timeout / DNS / HTTP 429 or 5xx
    CONNECTED --> RECONNECTING : Socket drop / EOF / Stale stream
    RECONNECTING --> CONNECTING : Exponential backoff or Retry-After elapsed
    CONNECTED --> PAUSED : pause() (TUI Spacebar)
    PAUSED --> CONNECTED : resume()
    CONNECTED --> [*] : stop() / SIGTERM
    RECONNECTING --> [*] : stop() / SIGTERM
    PAUSED --> [*] : stop() / SIGTERM
```

### 5.3 Deployment View — Runtime Topologies

`railmon` is packaged as a single pure-Python wheel/script and deployed across three primary operational topologies.

#### Deployment Topologies (Mermaid)

```mermaid
flowchart LR
    subgraph TOPO1 ["Topology A: Operator Workstation (Interactive)"]
        W_PROC["railmon --tui --record\n[Single Python Process]\nMain: Curses TUI (15 FPS)\nBG1: StreamWorker\nBG2: TelemetryRecorder"]
        W_DB[("Local SQLite WAL\nrailway_history.db")]
        W_PROC --> W_DB
    end

    subgraph TOPO2 ["Topology B: Headless Production Server / systemd"]
        S_WEB["railmon serve --record\n[:8080 Web + /metrics + /gtfs-rt/*]"]
        S_MET["railmon metrics\n[:9100 Dedicated Exporter]"]
        S_GTFS["railmon gtfs-rt\n[:8085 Dedicated Feed Server]"]
        S_WATCH["railmon watch\n[Headless Alerting Daemon]"]
        S_DB[("Shared SQLite WAL\n/var/lib/railmon/history.db\n+ archive.db")]
        S_WEB -->|"RW WAL"| S_DB
        S_MET -.->|"RO WAL"| S_DB
        S_GTFS -.->|"RO WAL (--from-db)"| S_DB
    end

    subgraph TOPO3 ["Topology C: Offline Demo / Incident DVR Replay"]
        D_PROC["railmon --tui --replay history.db\nor railmon --tui --demo\n[Zero Network Access]\nReplayWorker / MockTelemetryEngine"]
        D_DB[("Recorded SQLite DB\n(Read-Only)")]
        D_DB --> D_PROC
    end
```

#### Deployment Topologies (ASCII)

```text
+----------------------------------+    +-----------------------------------------+
| Topology A: Operator Workstation |    | Topology B: Headless Linux / systemd    |
|  $ railmon --tui --record        |    |  railmon serve    (127.0.0.1:8080)      |
|  - Main Thread : Curses TUI      |    |  railmon metrics  (127.0.0.1:9100)      |
|  - Daemon 1    : StreamWorker    |    |  railmon gtfs-rt  (127.0.0.1:8085)      |
|  - Daemon 2    : Recorder -> WAL |    |  railmon watch    (Webhooks / Alerts)   |
+----------------------------------+    |  Shared Storage   : SQLite WAL (0600)   |
                                        +-----------------------------------------+
+---------------------------------------------------------------------------------+
| Topology C: Air-Gapped Demo / Forensic DVR Replay                               |
|  $ railmon --tui --demo                  (Offline kinematic physics simulator)  |
|  $ railmon --tui --replay history.db     (Timeline scrubbing 1x/5x/15x/60x)     |
+---------------------------------------------------------------------------------+
```

---

## 6. Cross-Cutting Architectural Quality Attributes

| Quality Attribute | Architectural Design Decision |
|---|---|
| **Security & Hardening** | Loopback-only default binds (`127.0.0.1`), RFC 9110/9112 `Host` header validation (`400`/`421`) against DNS rebinding, opt-in CORS, per-request CSP nonces in Web SPA, SSRF IP/DNS validation on webhooks, out-of-band OS notification args (zero shell injection), CSV formula-injection neutralization, POSIX `0600` database creation, and allowlisted `PRAGMA wal_checkpoint` modes. |
| **Concurrency & Latency** | Immutable CoW `StateSnapshot` decouples high-frequency SSE ingestion from 15 FPS TUI rendering and HTTP scrapes (`< 1 ms` lock hold). `ListenerRegistry` copies subscriber tuples and dispatches outside the store lock with narrowed exception isolation. |
| **Resilience & Backpressure** | Bounded ingestion queue (`maxsize=10,000`) drops oldest/overflow gracefully with counter metrics rather than OOMing. `BoundedHTTPServer` enforces `BoundedSemaphore(64)` with RFC 9112 `503` overload rejection and 10 s Slowloris header deadlines. Disk-full circuit breaker pauses SQLite writes cleanly. |
| **Portability & Degradation** | Automatic headless TTY detection falls back from Curses to plain-text stream. Non-UTF-8 terminals degrade from Unicode Braille (`\u2800`–`\u28FF`) to 7-bit ASCII (`--ascii`). Atomic file replacement handles Windows and POSIX semantics cleanly. |
| **Maintainability & Governance** | Automated CI quality gates enforce `scripts/check_architecture.py --strict`, `safety_ast_audit.py`, `mypy --strict`, `ruff`, `bandit`, `pytest`, `protoc` GTFS-RT golden validation, and `promtool` OpenMetrics compliance. |

---

## 7. Related Documentation

- **System & Upstream Reverse-Engineering Spec:** [`./architecture.md`](./architecture.md)
- **Hellenic Railways Upstream API Reference:** [`./railway-gov-gr-api-reference.md`](./railway-gov-gr-api-reference.md)
- **Embedded SQLite Persistence & Query Manual:** [`./historical-storage-sqlite.md`](./historical-storage-sqlite.md)
- **MISRA / AUTOSAR / NASA JPL Python Safety Guidelines:** [`./misra-autosar-python-safety-guidelines.md`](./misra-autosar-python-safety-guidelines.md)
- **Codebase Architecture Review (Post-F-6–F-10):** [`./codebase-architecture-review.md`](./codebase-architecture-review.md)
- **Production Readiness Review:** [`./production-readiness-review.md`](./production-readiness-review.md)
- **Architecture Layer Rules:** [`../../.agents/rules/architecture.md`](../../.agents/rules/architecture.md)
- **AST Layer Verifier:** [`../../scripts/check_architecture.py`](../../scripts/check_architecture.py)
