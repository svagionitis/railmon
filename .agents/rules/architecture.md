---
trigger: always_on
---

# Architecture & Layer Boundaries

## 1. System Architecture & 4-Layer Acyclic Package Hierarchy

`railmon` is a zero-dependency Python client, TUI, SQLite analytics engine, and HTTP daemon suite for tracking real-time train positions, schedules, and railway network telemetry from the official Hellenic Railways (`railway.gov.gr`) portal. Code under `railmon/` must adhere strictly to the following 4-layer acyclic hierarchy (enforced automatically in CI by `scripts/check_architecture.py --strict`):

```text
+------------------------------------------------------------------------------+
|                   Layer 4: Presentation & Daemon Adapters                    |
|  railmon/cli/             railmon/tui/                 railmon/http/         |
|  (parser, commands,       (curses app, renderer,       (base.py stdlib leaf, |
|   formatters, main)        theme, canvas, view_state)   web, metrics, gtfs)  |
+------------------------------------------------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|                 Layer 3: Application Services & Persistence                  |
|  railmon/ingestion/       railmon/store/    railmon/storage/  railmon/alerts/|
|  (Client, Workers, Cab)   (CoW Store+Bus)   (DB,Rec,Repo,Anl) (Watchdog+Push)|
+------------------------------------------------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|         Layer 2: Pure Headless Domain & GIS Engine (Zero curses/I/O)         |
|  railmon/topology/             railmon/safety/               railmon/domain/ |
|  (data/*.json, snapping)       (Speed, Sensor, Conflicts)    (DTOs, TZ, Ver) |
+------------------------------------------------------------------------------+
```

## 2. Layer Boundaries & Invariants

1. **Layer 2 (`railmon.domain`, `railmon.topology`, `railmon.safety`):**
   - Pure Python standard library; zero `curses`, `_curses`, `sqlite3`, `urllib`, or `http.server` dependencies.
   - `railmon.domain` has **0** internal dependencies; `railmon.topology` imports only `domain`; `railmon.safety` imports only `domain` and `topology`.
2. **Layer 3 (`railmon.storage`, `railmon.store`, `railmon.ingestion`, `railmon.alerts`):**
   - Strictly headless (zero `curses` or `railmon.tui` imports).
   - `railmon.store` exposes an explicit `TelemetryListener` observer bus — runtime monkey-patching of store methods is prohibited.
   - `railmon.storage` imports only `railmon.domain` (zero `tui` imports).
3. **Layer 4 (`railmon.http`, `railmon.tui`, `railmon.cli`):**
   - `railmon.http.base` is a pure-stdlib acyclic leaf (`0` internal `railmon.*` imports).
   - `railmon.http.{web,metrics,gtfs_rt}` are strictly headless (zero `curses` or `railmon.tui` imports).
   - `railmon.cli` is the sole composition root; Layers 2–3, `railmon.http`, and `railmon.tui` must never import `railmon.cli`.
4. **Remote Telemetry Contract:**
   - Always treat coordinates as WGS84 (`lat`, `lng`).
   - Maintain speed in km/h, distances in meters (`chainage_m`, `distanceToDestination_m`), and delays in minutes.
