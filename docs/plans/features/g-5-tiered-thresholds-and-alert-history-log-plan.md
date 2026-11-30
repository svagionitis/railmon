# Implementation Plan: G5 — Tiered Thresholds (`OK`/`CAREFUL`/`WARNING`/`CRITICAL`) & Alert History Log

> **Parent Analysis:** [`glances-inspired-rules-skills-and-features.md`](../../architecture/glances-inspired-rules-skills-and-features.md)
> **Status:** `[COMPLETED]`
> **Scope:** Unify alert severity tiers across Layers 2–4, add a bounded, deduplicated alert history ring buffer in Layer 3 (`railmon/store/`), and expose toggleable Alert History Log views in both the Curses TUI (`railmon/tui/`) and Web Dashboard (`railmon/http/web/`). Zero third-party runtime dependencies.

---

## 1. Problem Statement & Objectives

Today, severity classifications and visual thresholds are fragmented across four subsystems:

| Subsystem | Current Module | Current Severity Representation | Gap |
|---|---|---|---|
| Track Conflicts (F-5.1) | [`railmon/safety/conflicts.py`](../../../railmon/safety/conflicts.py) | `ConflictSeverity` (`CRITICAL`, `WARNING`, `ADVISORY`) | No shared domain severity enum; no history after conflict clears |
| Sensor Health (F-5.2) | [`railmon/safety/sensor_health.py`](../../../railmon/safety/sensor_health.py) | `SensorHealthState` + `is_alert` / `is_critical` booleans | Binary alert flags; drops/freezes vanish when recovered |
| Speed Limits & TSRs (F-5.3) | [`railmon/safety/speed.py`](../../../railmon/safety/speed.py) | `OverspeedSeverity` (`NORMAL`, `ADVISORY`, `OVERSPEED`, `TSR_VIOLATION`) | Hardcoded integer tone constants (`_SEVERITY_*_TONE`); no transition log |
| Trip Watchdog (F-6.3) | [`railmon/alerts/evaluator.py`](../../../railmon/alerts/evaluator.py) | `WatchTriggerType` (unranked) | `WatchAlertEvent` carries no explicit severity tier |
| TUI Renderer | [`railmon/tui/renderer.py`](../../../railmon/tui/renderer.py) | Hardcoded `delay > 3.0` (`WARN`), `delay > 10.0` (`ALERT`) | Only 3 delay bands; no `CAREFUL` tier; no in-TUI alert history panel |
| Web Safety View | [`railmon/http/web/static/view_safety.js`](../../../railmon/http/web/static/view_safety.js) | Point-in-time tables only (`/api/conflicts`, `/api/sensor-health`, `/api/slow-orders`) | No unified `/api/alerts` endpoint or chronological alert log |

### Objectives & Done Criteria

1. **Unified Layer 2 Severity Model:** Introduce `AlertSeverity` (`OK`, `CAREFUL`, `WARNING`, `CRITICAL`), `AlertCategory`, `ThresholdConfig`, and `AlertLogEntry` in [`railmon/domain/`](../../../railmon/domain/) with pure-stdlib threshold evaluation.
2. **Backward-Compatible Watchdog Bridges:** Map `ConflictSeverity`, `OverspeedSeverity`, `SensorHealthAssessment`, and `WatchTriggerType` to `AlertSeverity` without breaking or renaming any existing enum members or JSON fields (per [`.agents/rules/api-stability-and-deprecation.md`](../../../.agents/rules/api-stability-and-deprecation.md)).
3. **Bounded, Deduplicated Alert History Ring Buffer:** Add `AlertHistoryLog` in `railmon/store/alert_log.py` integrated into [`TelemetryStore`](../../../railmon/store/telemetry_store.py) with state-transition deduplication (escalation, de-escalation, and resolution tracking) and bounded memory (`collections.deque(maxlen=200)`).
4. **TUI Alert History Panel & 4-Tier Palette:** Add `PAIR_TRAIN_CAREFUL` across all 5 themes in [`railmon/tui/theme.py`](../../../railmon/tui/theme.py), wire `ThresholdConfig` into [`railmon/tui/renderer.py`](../../../railmon/tui/renderer.py), and add a toggleable Alert History Log modal (`L` hotkey, `InputMode.ALERT_LOG`) plus header active-alert badge.
5. **Web API & Safety Center Alert Log:** Add `GET`/`HEAD` `/api/alerts` in [`railmon/http/web/live_api.py`](../../../railmon/http/web/live_api.py) and [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py) conforming to [`.agents/rules/http-api-contracts.md`](../../../.agents/rules/http-api-contracts.md), and render a filterable Alert History Log card in [`railmon/http/web/static/view_safety.js`](../../../railmon/http/web/static/view_safety.js).
6. **Zero Architectural / Quality Regressions:** Pass [`scripts/check_architecture.py`](../../../scripts/check_architecture.py), [`.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py`](../../../.agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py), [`.agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py`](../../../.agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py), `mypy --strict` on touched modules, `ruff`, `black --check`, and `pytest`.

---

## 2. Architecture & Data Flow

All new and modified modules preserve `railmon`'s strict 4-layer acyclic dependency graph enforced by [`scripts/check_architecture.py`](../../../scripts/check_architecture.py).

```mermaid
flowchart TD
    subgraph L2 ["Layer 2: Domain & Safety (Zero Internal Upward Deps)"]
        D_E["railmon/domain/enums.py<br/>AlertSeverity, AlertCategory"]
        D_M["railmon/domain/models.py<br/>ThresholdConfig, AlertLogEntry"]
        S_C["railmon/safety/conflicts.py<br/>to_alert_severity()"]
        S_H["railmon/safety/sensor_health.py<br/>alert_severity property"]
        S_S["railmon/safety/speed.py<br/>to_alert_severity()"]
    end

    subgraph L3 ["Layer 3: Headless Store & Alerts"]
        ST_L["railmon/store/alert_log.py<br/>AlertHistoryLog (Bounded Deque)"]
        ST_T["railmon/store/telemetry_store.py<br/>TelemetryStore & TelemetrySnapshot"]
        AL_E["railmon/alerts/evaluator.py<br/>WatchAlertEvent.severity"]
    end

    subgraph L4 ["Layer 4: TUI, Web & Metrics Adapters"]
        TUI_TH["railmon/tui/theme.py<br/>PAIR_TRAIN_CAREFUL"]
        TUI_VS["railmon/tui/view_state.py<br/>InputMode.ALERT_LOG, StateSnapshot"]
        TUI_UI["railmon/tui/app.py & renderer.py<br/>Hotkey L Modal & Header Badge"]
        WEB_API["railmon/http/web/live_api.py & handler.py<br/>GET/HEAD /api/alerts (ETag/304)"]
        WEB_UI["railmon/http/web/static/view_safety.js<br/>Alert History Log Card"]
        MET["railmon/http/metrics/collector.py<br/>railmon_alerts_active & total"]
    end

    S_C --> D_E
    S_H --> D_E
    S_S --> D_E
    ST_L --> D_E
    ST_L --> D_M
    ST_T --> ST_L
    ST_T --> S_C
    ST_T --> S_H
    ST_T --> S_S
    AL_E --> D_E
    TUI_VS --> ST_T
    TUI_UI --> TUI_VS
    TUI_UI --> TUI_TH
    WEB_API --> ST_T
    WEB_UI --> WEB_API
    MET --> ST_T
```

```text
+--------------------------------------------------------------------------+
| LAYER 2: railmon/domain/ & railmon/safety/                               |
|   AlertSeverity (OK < CAREFUL < WARNING < CRITICAL)                      |
|   ThresholdConfig + evaluate_threshold() + AlertLogEntry (frozen DTO)    |
|   Bridges: ConflictSeverity, OverspeedSeverity, SensorHealthAssessment   |
+------------------------------------+-------------------------------------+
                                     |
                                     v
+--------------------------------------------------------------------------+
| LAYER 3: railmon/store/alert_log.py & telemetry_store.py                 |
|   AlertHistoryLog (RLock + deque(maxlen=200) + active source_key index)  |
|   Records only state transitions (OPEN / ESCALATE / DE-ESCALATE / CLEAR) |
|   Exposed on TelemetrySnapshot (CoW tuple + per-severity active counts)  |
+-------------------+----------------------------------+-------------------+
                    |                                  |
                    v                                  v
+--------------------------------------+  +--------------------------------+
| LAYER 4A: Curses TUI (railmon/tui/)  |  | LAYER 4B: Web & Metrics        |
|  - PAIR_TRAIN_CAREFUL (5 themes)     |  |  - GET/HEAD /api/alerts        |
|  - Hotkey 'L': Alert Log Overlay     |  |  - ETag / 304 / gzip / filters |
|  - Header Badge: [CRIT:1 WARN:2]     |  |  - view_safety.js History Card |
|  - 4-tier delay coloring             |  |  - Prometheus alert gauges     |
+--------------------------------------+  +--------------------------------+
```

### Alert Lifecycle State Machine (Deduplication)

To prevent high-frequency SSE frames (1–5 Hz) from flooding the bounded ring buffer with identical alerts, `AlertHistoryLog` tracks active alerts by deterministic `source_key` (e.g., `delay:<train_id>`, `conflict:<alert_id>`, `sensor:<train_id>`, `speed:<train_id>`):

```mermaid
stateDiagram-v2
    [*] --> OK
    OK --> CAREFUL : metric >= careful (append entry)
    OK --> WARNING : metric >= warning (append entry)
    OK --> CRITICAL : metric >= critical (append entry)
    CAREFUL --> WARNING : escalate (append entry)
    CAREFUL --> CRITICAL : escalate (append entry)
    WARNING --> CRITICAL : escalate (append entry)
    CRITICAL --> WARNING : de-escalate (append entry)
    WARNING --> CAREFUL : de-escalate (append entry)
    CAREFUL --> OK : resolve (mark resolved_at)
    WARNING --> OK : resolve (mark resolved_at)
    CRITICAL --> OK : resolve (mark resolved_at)
```

```text
  [OK] --(breach)--> [CAREFUL] --(escalate)--> [WARNING] --(escalate)--> [CRITICAL]
   ^                     |                         |                         |
   +-----(resolve)-------+--------(resolve)--------+--------(resolve)--------+
   (Same tier on next SSE frame = no-op; updates only last_seen / zero ring spam)
```

---

## 3. Detailed Phase Breakdown

### Phase 1: Layer 2 Domain Severity, Thresholds & Watchdog Bridges

1. **[`railmon/domain/enums.py`](../../../railmon/domain/enums.py):**
   - Add `@unique class AlertSeverity(str, Enum)`:
     - `OK = "OK"`
     - `CAREFUL = "CAREFUL"`
     - `WARNING = "WARNING"`
     - `CRITICAL = "CRITICAL"`
   - Add `SEVERITY_RANK: Mapping[AlertSeverity, int]` (`OK: 0`, `CAREFUL: 1`, `WARNING: 2`, `CRITICAL: 3`) and `severity_rank(sev: AlertSeverity) -> int`.
   - Add `@unique class AlertCategory(str, Enum)`:
     - `DELAY = "delay"`
     - `CONFLICT = "conflict"`
     - `SENSOR_HEALTH = "sensor_health"`
     - `SPEED = "speed"`
     - `WATCHDOG = "watchdog"`
     - `SYSTEM = "system"`

2. **[`railmon/domain/models.py`](../../../railmon/domain/models.py):**
   - Add `@dataclass(frozen=True) class ThresholdConfig`:
     - Delay tiers (minutes): `delay_careful_min: float = 3.0`, `delay_warning_min: float = 10.0`, `delay_critical_min: float = 20.0`.
     - Telemetry age tiers (seconds): `stale_careful_sec: float = 30.0`, `stale_warning_sec: float = 90.0`, `stale_critical_sec: float = 180.0`.
     - Overspeed exceedance tiers (km/h above limit): `overspeed_careful_kmh: float = 0.0`, `overspeed_warning_kmh: float = 10.0`, `overspeed_critical_kmh: float = 20.0`.
     - Validate monotonicity (`careful <= warning <= critical`, all finite) in `__post_init__`, raising `ValueError` on invalid bounds.
   - Add pure helper `evaluate_threshold(value: float, careful: float, warning: float, critical: float) -> AlertSeverity`:
     - Non-finite (`NaN`/`Inf`) inputs return `AlertSeverity.OK` safely.
     - `value >= critical` -> `CRITICAL`, `value >= warning` -> `WARNING`, `value >= careful` -> `CAREFUL`, else `OK`.
   - Add `@dataclass(frozen=True) class AlertLogEntry`:
     - Fields: `entry_id: int`, `timestamp: float`, `severity: AlertSeverity`, `category: AlertCategory`, `source_key: str`, `headline: str`, `message: str`, `train_id: Optional[str] = None`, `train_number: Optional[str] = None`, `previous_severity: Optional[AlertSeverity] = None`, `resolved_at: Optional[float] = None`.
     - Method `to_dict() -> Dict[str, Any]` producing strict RFC 8259 JSON-safe primitives (`allow_nan=False`).
   - Re-export new types in [`railmon/domain/__init__.py`](../../../railmon/domain/__init__.py).

3. **Safety & Watchdog Bridges (Zero Breaking Changes):**
   - [`railmon/safety/conflicts.py`](../../../railmon/safety/conflicts.py): Add `ConflictSeverity.to_alert_severity(self) -> AlertSeverity` (`CRITICAL -> CRITICAL`, `WARNING -> WARNING`, `ADVISORY -> CAREFUL`).
   - [`railmon/safety/speed.py`](../../../railmon/safety/speed.py): Add `OverspeedSeverity.to_alert_severity(self) -> AlertSeverity` (`TSR_VIOLATION -> CRITICAL`, `OVERSPEED -> WARNING`, `ADVISORY -> CAREFUL`, `NORMAL -> OK`).
   - [`railmon/safety/sensor_health.py`](../../../railmon/safety/sensor_health.py): Add `SensorHealthAssessment.alert_severity` property (`DROPPED`/`FROZEN -> CRITICAL`, `STALE -> WARNING`, `SIGNAL_HALT`/`TUNNEL_TRANSIT -> CAREFUL`, `NORMAL_MOTION`/`STATION_DWELL -> OK`).
   - [`railmon/alerts/evaluator.py`](../../../railmon/alerts/evaluator.py): Add `severity: AlertSeverity = AlertSeverity.WARNING` (populated deterministically per `WatchTriggerType`: `CONFLICT_CRITICAL`/`TELEMETRY_LOST`/`SENSOR_FROZEN -> CRITICAL`, `CONFLICT_WARNING`/`DELAY_INCREASE -> WARNING`, `PROXIMITY_DISTANCE`/`PROXIMITY_ETA -> CAREFUL`, `DEPARTURE`/`ARRIVAL`/`DELAY_REDUCED -> OK`) to `WatchAlertEvent` and include `"severity": self.severity.value` in `to_dict()`.

---

### Phase 2: Layer 3 Alert History Ring Buffer & `TelemetryStore` Integration

1. **Create `railmon/store/alert_log.py`:**
   - Constants: `DEFAULT_ALERT_HISTORY_MAXLEN: int = 200`, `MIN_ALERT_HISTORY_MAXLEN: int = 10`, `MAX_ALERT_HISTORY_MAXLEN: int = 2000`.
   - Class `AlertHistoryLog`:
     - Protected by `threading.RLock`.
     - Backing store: `self._entries: Deque[AlertLogEntry] = deque(maxlen=maxlen)`.
     - Active state map: `self._active: Dict[str, AlertLogEntry] = {}` keyed by `source_key`.
     - Cumulative counters: `self._total_by_severity: Dict[AlertSeverity, int]`.
     - Core methods:
       - `sync_condition(source_key, severity, category, headline, message, *, train_id=None, train_number=None, now=None) -> bool`:
         - If `severity == AlertSeverity.OK`: resolves any active entry for `source_key` (records `resolved_at` by replacing the matching entry in `_entries` if still present, removes from `_active`), returns `True` iff an active alert was resolved.
         - If `source_key` is already active at the **same** `severity`: returns `False` (no duplicate log spam).
         - Otherwise (new breach, escalation, or de-escalation): assigns monotonic `entry_id`, appends `AlertLogEntry` with `previous_severity`, updates `_active[source_key]`, increments `_total_by_severity[severity]`, returns `True`.
       - `record_event(severity, category, headline, message, *, source_key="", train_id=None, train_number=None, now=None) -> AlertLogEntry`: Appends a discrete point-in-time alert (e.g., from `WatchdogEvaluator` or `TelemetryStore.record_external_alert()`).
       - `resolve_missing_prefix(prefix: str, active_keys: Set[str], now: Optional[float] = None) -> int`: Resolves stale `conflict:*` or evicted train alerts whose `source_key` is no longer active.
       - `snapshot() -> Tuple[Tuple[AlertLogEntry, ...], Dict[str, int], Dict[str, int]]`: Returns immutable newest-first tuple of entries, active counts per severity, and cumulative totals per severity.
       - `query(*, min_severity=None, category=None, active_only=False, limit=100) -> Tuple[AlertLogEntry, ...]`: Deterministic filtered query.
       - `clear() -> None`: Clears ring buffer and active map.

2. **Wire into [`railmon/store/telemetry_store.py`](../../../railmon/store/telemetry_store.py):**
   - Add `threshold_config: Optional[ThresholdConfig] = None` and `alert_history_maxlen: int = DEFAULT_ALERT_HISTORY_MAXLEN` parameters to `TelemetryStore.__init__()`.
   - Add `get_threshold_config()`, `set_threshold_config()`, `get_alert_log()`, `record_external_alert()`, and `clear_alert_log()`.
   - Sync conditions into `self._alert_log` inside:
     - `_upsert_train_position()` & `apply_delay_updates()` -> delay tier (`delay:<train_id>`) and overspeed/TSR tier (`speed:<train_id>`).
     - `evaluate_all_sensor_health()` -> sensor health tier (`sensor:<train_id>`).
     - `_recompute_conflicts()` -> conflict tier (`conflict:<alert_id>`) + `resolve_missing_prefix("conflict:", ...)`.
     - `prune_stale_trains()` -> resolve active alerts for evicted train IDs.
   - Extend `TelemetrySnapshot` with:
     - `alert_history: Tuple[AlertLogEntry, ...] = ()`
     - `active_alert_counts: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))`
     - `total_alert_counts: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))`
   - Bump `self._telemetry_version` whenever `sync_condition()` or `record_external_alert()` mutates the log so HTTP ETags invalidate accurately.

---

### Phase 3: Layer 4 Curses TUI Palette, Delay Coloring & Alert Log Modal

1. **Theme & Palette ([`railmon/tui/theme.py`](../../../railmon/tui/theme.py)):**
   - Add `PAIR_TRAIN_CAREFUL = 17` across all 5 theme builders (`azure`, `amber`, `matrix`, `solarized`, `monochrome`):
     - `azure`: 256-color `117` (sky/amber-cyan) or `228` (soft yellow), 16-color `_COLOR_CYAN` (distinct from `PAIR_TRAIN_WARN` yellow and `PAIR_TRAIN_ALERT` red).
     - `amber`: 256-color `179`, 16-color `_COLOR_YELLOW` (`_A_NORMAL`).
     - `matrix`: 256-color `114`, 16-color `_COLOR_GREEN` (`_A_BOLD`).
     - `solarized`: 256-color `136` (yellow), 16-color `_COLOR_YELLOW`; shift `PAIR_TRAIN_WARN` to orange `166`.
     - `monochrome`: 256-color `255`, 16-color `_COLOR_WHITE`, `attr_override=_A_UNDERLINE`.
   - Add `get_severity_color_pair(severity: AlertSeverity) -> int`:
     - `OK -> PAIR_TRAIN_ON_TIME`
     - `CAREFUL -> PAIR_TRAIN_CAREFUL`
     - `WARNING -> PAIR_TRAIN_WARN`
     - `CRITICAL -> PAIR_TRAIN_ALERT`

2. **TUI View State ([`railmon/tui/view_state.py`](../../../railmon/tui/view_state.py)):**
   - Add `ALERT_LOG = auto()` to `InputMode`.
   - Add `alert_log_scroll_offset: int = 0` and `alert_log_min_severity: Optional[AlertSeverity] = None` to `TUIViewState`.
   - Propagate `alert_history`, `active_alert_counts`, `alert_log_scroll_offset`, and `alert_log_min_severity` onto `StateSnapshot`.

3. **TUI Keybindings & Renderer ([`railmon/tui/app.py`](../../../railmon/tui/app.py), [`railmon/tui/renderer.py`](../../../railmon/tui/renderer.py)):**
   - **Hotkey `L` (Shift+L):** Toggles `InputMode.ALERT_LOG` (lowercase `l` remains vim pan-right).
   - **Modal Controls inside `InputMode.ALERT_LOG`:**
     - `j`/`k`/`Up`/`Down`/`PgUp`/`PgDn`: Scroll alert log entries.
     - `0`: Show all severities (`None`); `1`: `CAREFUL+`; `2`: `WARNING+`; `3`: `CRITICAL` only.
     - `x`: Clear alert history log.
     - `Esc`/`L`/`q`: Close modal and return to `InputMode.NORMAL`.
   - **Renderer Updates:**
     - Update `get_delay_color_pair(delay_min, thresholds=...)` to use `evaluate_threshold()` + `get_severity_color_pair()`.
     - Render compact active-alert counter pill in the top header bar (e.g., `[CRIT:1 WARN:2 CARE:3]`) when any active alerts exist, degrading gracefully at `80x24` and monochrome terminals.
     - Implement `_render_alert_log_modal()` showing newest-first entries: `[HH:MM:SS] [SEV ] [CAT   ] [TRAIN] Headline — status (ACTIVE / RESOLVED)`.
     - Update the `?` Help overlay text to document `L : Alert History Log`.

---

### Phase 4: Layer 4 Web API (`/api/alerts`), Web Dashboard & Prometheus Metrics

1. **HTTP Contract ([`railmon/http/web/live_api.py`](../../../railmon/http/web/live_api.py) & [`railmon/http/web/handler.py`](../../../railmon/http/web/handler.py)):**
   - Add `build_alerts_resp(store: TelemetryStore, query: Mapping[str, List[str]]) -> ApiResponse`.
   - Register `GET` and `HEAD` `/api/alerts` in `WebMapRequestHandler` with ETag (`"alerts-<telemetry_version>-<query_hash>"`), `If-None-Match` -> `304 Not Modified`, `gzip`, `X-Content-Type-Options: nosniff`, and strict `allow_nan=False` JSON.
   - Supported query parameters:
     - `severity`: Optional minimum tier (`OK`, `CAREFUL`, `WARNING`, `CRITICAL`); invalid value returns `400` structured JSON error (`{"error": ..., "code": "INVALID_SEVERITY"}`).
     - `category`: Optional `AlertCategory` filter; invalid value returns `400` (`"code": "INVALID_CATEGORY"`).
     - `active_only`: `1`/`true` or `0`/`false` (default `0`).
     - `limit`: Bounded integer `[1, 500]` (default `100`); out-of-range or non-integer returns `400` (`"code": "INVALID_LIMIT"`).
   - Response JSON shape:
     ```json
     {
       "generated_at": 1732960000.0,
       "active_counts": {"OK": 0, "CAREFUL": 2, "WARNING": 1, "CRITICAL": 0},
       "total_counts": {"OK": 0, "CAREFUL": 5, "WARNING": 2, "CRITICAL": 1},
       "total": 3,
       "alerts": [
         {
           "entry_id": 12,
           "timestamp": 1732959990.5,
           "severity": "WARNING",
           "category": "delay",
           "source_key": "delay:train-52",
           "train_id": "train-52",
           "train_number": "IC 52",
           "headline": "DELAY WARNING: Train IC 52 (+14m)",
           "message": "Train IC 52 delay reached +14m (threshold >= 10m).",
           "previous_severity": "CAREFUL",
           "resolved_at": null,
           "is_active": true
         }
       ]
     }
     ```

2. **Web Safety Center UI ([`railmon/http/web/static/views.css`](../../../railmon/http/web/static/views.css) & [`railmon/http/web/static/view_safety.js`](../../../railmon/http/web/static/view_safety.js)):**
   - Add `.badge-careful` pill style in `views.css` (distinct amber-cyan/gold tone between `.badge-ok` and `.badge-warn`).
   - Fetch `/api/alerts?limit=100` alongside existing safety endpoints in `loadSafety()` and render a new **Alert History Log (G5)** card with severity filter pills (`ALL`, `CRITICAL`, `WARNING`, `CAREFUL`), active/resolved toggle, and safe `RailmonDOM.el()` table rendering (zero `innerHTML`, strict nonce-CSP compliant).

3. **OpenMetrics / Prometheus Exporter ([`railmon/http/metrics/collector.py`](../../../railmon/http/metrics/collector.py)):**
   - Add two additive OpenMetrics 1.0.0 compliant families in `SafetyMetricsCollector`:
     - `railmon_alerts_active` (`GAUGE`, label `severity` in `careful|warning|critical`).
     - `railmon_alerts` (`COUNTER` -> `_total`, labels `severity`, `category`).

---

### Phase 5: Security Guardrails for Future Action Hooks

Glances pairs tiered thresholds with configurable shell action hooks (`_action`). Per [`.agents/rules/security-and-data-protection.md`](../../../.agents/rules/security-and-data-protection.md) and [`p0-15-desktop-notification-rce-and-web-spa-xss-fix-plan.md`](../fixes/p0/p0-15-desktop-notification-rce-and-web-spa-xss-fix-plan.md):
- **G5 intentionally excludes arbitrary shell command hooks.**
- Outbound notifications continue to route exclusively through the hardened [`railmon/alerts/dispatchers.py`](../../../railmon/alerts/dispatchers.py) channels (`BELL`, `DESKTOP` without `shell=True`, SSRF-validated `WEBHOOK`, and `TUI_TOAST`).
- If G1 (`railmon.conf`) later adds threshold configuration (`[thresholds]` section), only numeric threshold overrides (`delay_careful_min`, `delay_warning_min`, `delay_critical_min`, etc.) are accepted and validated through `ThresholdConfig`.

---

## 4. Verification & Test Matrix

| Test ID | Target Suite | Verification Scope |
|---|---|---|
| `TC-G5-01` | `tests/test_alert_thresholds.py` | `AlertSeverity` ordering, `ThresholdConfig` monotonicity validation, `evaluate_threshold()` edge cases (`NaN`, `Inf`, negative, boundary values), and watchdog enum bridges. |
| `TC-G5-02` | `tests/test_alert_history_log.py` | `AlertHistoryLog` bounded `deque` eviction, deduplication on steady-state frames, escalation/de-escalation logging, `resolved_at` stamping, thread safety under concurrent writers/readers, and `TelemetryStore` CoW snapshot integration. |
| `TC-G5-03` | `tests/test_tui_alert_log.py` | `PAIR_TRAIN_CAREFUL` across all 5 themes (`azure`, `amber`, `matrix`, `solarized`, `monochrome`), 4-tier `get_delay_color_pair()`, `L` hotkey toggling `InputMode.ALERT_LOG`, scrolling/filtering, and `80x24` / `40x10` headless rendering. |
| `TC-G5-04` | `tests/test_web_alerts_api.py` | `GET`/`HEAD` `/api/alerts` status codes, query filters (`severity`, `category`, `active_only`, `limit`), `400` JSON error envelopes, ETag/`304 Not Modified`, `gzip`, `allow_nan=False`, and Host/CORS hardening. |
| `TC-G5-05` | `tests/test_cli_metrics.py` | Additive `railmon_alerts_active` and `railmon_alerts_total` OpenMetrics 1.0.0 formatting parity. |

### Quality Gate Commands

```bash
python3 scripts/check_architecture.py --strict
python3 .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
python3 .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict
mypy --strict railmon/domain/enums.py railmon/domain/models.py railmon/store/alert_log.py railmon/http/web/live_api.py
ruff check railmon/ tests/
black --check railmon/ tests/
pytest tests/test_alert_thresholds.py tests/test_alert_history_log.py tests/test_tui_alert_log.py tests/test_web_alerts_api.py tests/test_web_dashboard_api.py tests/test_http_host_cors.py -v
```

---

## 5. Risks & Mitigations

| Risk | Mitigation |
|---|---|
| High-frequency SSE updates flooding the alert log | Deduplicate strictly by `source_key` + `AlertSeverity`; only emit entries on state transitions (`OPEN`, `ESCALATE`, `DE-ESCALATE`, `RESOLVE`). |
| Breaking existing JSON/TUI consumers of `ConflictSeverity` / `OverspeedSeverity` | Keep existing enums and JSON keys untouched; expose `AlertSeverity` via additive bridge methods and the new `/api/alerts` route. |
| Exceeding `init_pair` limits or breaking monochrome terminals | `PAIR_TRAIN_CAREFUL = 17` stays well below standard 64-pair limits; monochrome theme uses `_A_UNDERLINE` for visual distinction without color. |
| `TelemetryStore` lock contention or ETag churn | Perform deduplication in $O(1)$ dict lookup inside `AlertHistoryLog`; increment `telemetry_version` only when `sync_condition()` returns `True`. |
| Unbounded memory growth in long-running daemons | Enforce hard `maxlen` (`[10, 2000]`, default `200`) on `collections.deque` and purge `_active` entries when `prune_stale_trains()` evicts stale trains. |
