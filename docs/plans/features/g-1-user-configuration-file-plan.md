# Implementation Plan: G1 — User Configuration File (`railmon.conf`, `-C/--config`)

> **Parent Analysis:** [`glances-inspired-rules-skills-and-features.md`](../../architecture/glances-inspired-rules-skills-and-features.md)
> **Status:** `[COMPLETED]`
> **Scope:** Add stdlib INI configuration (`railmon.conf`, `-C/--config`) with strict 4-tier precedence (`CLI > Env > Config File > Default`), cross-platform XDG/AppData path discovery, unknown-key/bounds validation, secret redaction, and CLI/TUI/daemon integration across Layer 2 (`railmon/domain/`) and Layer 4 (`railmon/cli/`). Zero third-party runtime dependencies.

---

## 1. Problem Statement & Assumptions

- Persistent user settings (`--db`, `--theme`, `--fps`, `--compact`, `--reconnect-delay`, `--retention-days`, `--log-level`, `serve` bind/tiles/CORS, `watch` webhooks, and G5 delay/stale/overspeed thresholds) must currently be passed on every CLI invocation; only isolated env vars (`$RAILMON_THEME`, `$RAILMON_ASCII`, `$RAILMON_WEBHOOK_*`) exist.
- [`.agents/skills/config-cli-parity-auditor/SKILL.md`](../../../.agents/skills/config-cli-parity-auditor/SKILL.md) defines the required precedence, validation, secret-redaction, and cross-platform path contracts.

### Key Design Decisions & Trade-Offs

1. **Pure stdlib INI (`configparser`, `interpolation=None`):** Rejects unknown sections, unknown keys, malformed INI syntax, and out-of-range values with `ConfigError` before starting TUI or daemons.
2. **Failure semantics:**
   - Missing default config file (`~/.config/railmon/railmon.conf` or `%APPDATA%\railmon\railmon.conf`): silently falls back to built-in defaults (zero warnings/errors).
   - Missing explicit `-C/--config PATH` (or `$RAILMON_CONFIG`): fails fast with a clear `stderr` message and exit code `2`.
3. **Backward-compatible CLI parsing:** Keep existing `default=...` values on [`railmon/cli/parser.py`](../../../railmon/cli/parser.py) so existing parser tests never break; determine explicitly supplied CLI flags from `argv` tokens (supporting `--flag val` and `--flag=val`) so omitted CLI flags fall through cleanly to Env/Config without clobbering them, while explicit flags (even matching the built-in default, e.g., `--fps 15.0`) override Env and Config.
4. **Secret redaction:** `RailmonConfig.redacted_dict()` masks non-empty `webhook_url`, `webhook_token`, and `webhook_chat_id` as `"***"` for `--debug` logs and future `railmon doctor` (G6) diagnostics.

---

## 2. Architecture & Precedence Flow

All changes respect `railmon`'s 4-layer acyclic architecture enforced by [`scripts/check_architecture.py`](../../../scripts/check_architecture.py).

```mermaid
flowchart TD
    subgraph Sources ["Configuration Sources (Highest -> Lowest)"]
        CLI["1. CLI Flags (argv explicit overrides)"]
        ENV["2. Environment Variables (RAILMON_*)"]
        INI["3. INI File (-C/--config or XDG/AppData railmon.conf)"]
        DEF["4. Built-in Defaults"]
    end

    subgraph L2 ["Layer 2: railmon/domain/config.py"]
        PATH["resolve_default_config_path()"]
        LOAD["load_config() + strict validator"]
        DTO["RailmonConfig (frozen) + ThresholdConfig<br/>redacted_dict()"]
    end

    subgraph L4 ["Layer 4: railmon/cli/"]
        PAR["cli/parser.py (-C/--config)"]
        MAIN["cli/main.py (merge + ConfigError -> exit 2)"]
        CMD["cli/commands/{core,daemons,schedules}.py"]
    end

    PATH --> LOAD
    CLI --> LOAD
    ENV --> LOAD
    INI --> LOAD
    DEF --> LOAD
    LOAD --> DTO
    PAR --> MAIN
    MAIN --> LOAD
    DTO --> CMD
```

```text
+--------------------------------------------------------------------------+
| PRECEDENCE RESOLUTION (Highest -> Lowest)                                |
|   CLI Flag (explicit)  >  Environment (RAILMON_*)  >  railmon.conf  >  Default
+------------------------------------+-------------------------------------+
                                     |
                                     v
+--------------------------------------------------------------------------+
| LAYER 2: railmon/domain/config.py (Zero upward dependencies)             |
|   - resolve_default_config_path():                                       |
|       Linux/macOS : $XDG_CONFIG_HOME/railmon/railmon.conf                |
|                     (fallback: ~/.config/railmon/railmon.conf)           |
|       Windows     : %APPDATA%\railmon\railmon.conf                       |
|   - Sections: [general], [tui], [serve], [alerts], [thresholds]          |
|   - Validation: strict section/key allowlist, bounds, ThresholdConfig    |
|   - Redaction : RailmonConfig.redacted_dict() masks webhook secrets      |
+------------------------------------+-------------------------------------+
                                     |
                                     v
+--------------------------------------------------------------------------+
| LAYER 4: railmon/cli/{parser.py, main.py, commands/}                     |
|   - Top-level flag: -C / --config PATH                                   |
|   - Explicit argv flag extraction preserves build_parser() defaults      |
|   - Wires RailmonConfig into TUI, record, stream, serve, replay, watch   |
+--------------------------------------------------------------------------+
```

---

## 3. Configuration File Schema (`railmon.conf`)

| Section | Key | Type / Allowed Values | Env Override | Default |
|---|---|---|---|---|
| `[general]` | `db` | `str` (non-empty) | `RAILMON_DB` | `"railway_history.db"` |
| `[general]` | `reconnect_delay` | `float > 0` | `RAILMON_RECONNECT_DELAY` | `3.0` |
| `[general]` | `retention_days` | `int > 0` or empty | `RAILMON_RETENTION_DAYS` | `None` |
| `[general]` | `log_level` | `DEBUG\|INFO\|WARNING\|ERROR\|CRITICAL` | `RAILMON_LOG_LEVEL` | `"INFO"` |
| `[general]` | `log_file` | `str` or empty | `RAILMON_LOG_FILE` | `None` |
| `[tui]` | `theme` | `azure\|amber\|matrix\|solarized\|monochrome\|light` | `RAILMON_THEME` | `"azure"` |
| `[tui]` | `fps` | `float` (`1.0 <= fps <= 15.0`) | `RAILMON_FPS` | `15.0` |
| `[tui]` | `compact` | `bool` (`true`/`false`/`1`/`0`) | `RAILMON_COMPACT` | `False` |
| `[tui]` | `ascii` | `bool` | `RAILMON_ASCII` | `False` |
| `[serve]` | `host` | `str` (non-empty) | `RAILMON_SERVE_HOST` | `"127.0.0.1"` |
| `[serve]` | `port` | `int` (`1..65535`) | `RAILMON_SERVE_PORT` | `8080` |
| `[serve]` | `tile_provider` | `carto-dark\|carto-light\|osm` | `RAILMON_TILE_PROVIDER` | `"carto-dark"` |
| `[serve]` | `cors` | `bool` | `RAILMON_SERVE_CORS` | `False` |
| `[alerts]` | `webhook_url` | `str` (redacted) | `RAILMON_WEBHOOK_URL` | `None` |
| `[alerts]` | `webhook_format` | `auto\|generic\|telegram\|discord\|slack` | `RAILMON_WEBHOOK_FORMAT` | `"auto"` |
| `[alerts]` | `webhook_chat_id` | `str` (redacted) | `RAILMON_WEBHOOK_CHAT_ID` | `None` |
| `[alerts]` | `webhook_token` | `str` (redacted) | `RAILMON_WEBHOOK_TOKEN` | `None` |
| `[thresholds]` | `delay_{careful,warning,critical}_min` | `float >= 0` (monotonic) | — | `3.0 / 10.0 / 20.0` |
| `[thresholds]` | `stale_{careful,warning,critical}_sec` | `float >= 0` (monotonic) | — | `30.0 / 90.0 / 180.0` |
| `[thresholds]` | `overspeed_{careful,warning,critical}_kmh` | `float >= 0` (monotonic) | — | `0.0 / 10.0 / 20.0` |

---

## 4. Phased Implementation Plan

### Phase 1 — Layer 2 Config Schema, Loader & Validator
- **New:** `railmon/domain/config.py`
  - `ConfigError(ValueError)`, `RailmonConfig` (frozen dataclass with `redacted_dict()`), `resolve_default_config_path()`, `load_config(config_path=None, env=None, cli_overrides=None)`.
  - Explicit `encoding="utf-8"` file reading, `configparser.ConfigParser(interpolation=None)`, strict section/key allowlists, typed parsers, and `ThresholdConfig` monotonicity validation.
- [`railmon/domain/__init__.py`](../../../railmon/domain/__init__.py): export `ConfigError`, `RailmonConfig`, `load_config`, and `resolve_default_config_path`.

### Phase 2 — Layer 4 CLI Integration
- [`railmon/cli/parser.py`](../../../railmon/cli/parser.py)
  - Add top-level `-C`, `--config` argument (`metavar="PATH"`, `default=None`).
  - Add `extract_explicit_cli_overrides(args, argv) -> Dict[str, Any]` extracting only flags explicitly passed in `argv`.
- [`railmon/cli/main.py`](../../../railmon/cli/main.py)
  - Load `RailmonConfig` via `load_config(...)`, handle `ConfigError` with concise stderr output and exit code `2`, merge effective values onto `args`, log `config.redacted_dict()` at `DEBUG`, and forward `thresholds=config.thresholds` to TUI and `serve`.
- [`railmon/cli/commands/core.py`](../../../railmon/cli/commands/core.py), [`railmon/cli/commands/daemons.py`](../../../railmon/cli/commands/daemons.py), [`railmon/cli/commands/schedules.py`](../../../railmon/cli/commands/schedules.py)
  - Accept optional `thresholds: Optional[ThresholdConfig] = None` in `run_tui_mode` / `run_serve_mode` and apply to `TelemetryStore.set_threshold_config(thresholds)`.
  - Respect resolved `webhook_*` config values in `run_watch_mode` when CLI/env are omitted.

### Phase 3 — Tests, Skill & Documentation
- **New:** `tests/test_cli_config.py`
  - Default-missing silent fallback vs. explicit `-C`/`--config` missing -> `ConfigError` / exit `2`.
  - Full 4-tier precedence matrix (`CLI > Env > Config File > Default`), including explicit CLI matching default overriding config file.
  - Strict validation: malformed INI, unknown section, unknown key, invalid `fps`, `port`, `theme`, `log_level`, `tile_provider`, non-monotonic thresholds.
  - Secret redaction (`redacted_dict()` masks `webhook_url`, `webhook_token`, `webhook_chat_id` as `"***"`).
  - Cross-platform path resolution (`XDG_CONFIG_HOME`, POSIX `~/.config`, Windows `%APPDATA%`).
- [`docs/architecture/glances-inspired-rules-skills-and-features.md`](../../architecture/glances-inspired-rules-skills-and-features.md): mark `G1` as `COMPLETED` after implementation and verification.

---

## 5. Verification Plan (Done Criteria)

```bash
python -m unittest tests/test_cli_config.py tests/test_tui_theme.py tests/test_tui_compact_layout.py tests/test_tui_alert_log.py
python -m unittest discover -s tests -p "test_cli*.py"
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict
```
