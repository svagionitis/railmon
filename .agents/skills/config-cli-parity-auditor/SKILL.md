---
name: config-cli-parity-auditor
description: >-
  Audits configuration precedence (CLI > Env > Config File > Default), parser
  validation, secret redaction, and cross-platform config path hygiene across
  railmon/cli/. Use when adding CLI flags, environment variables, or config
  file options.
---

# Config & CLI Parity Auditor

Verifies deterministic option resolution, strict input validation, and secret hygiene across CLI flags, environment variables, and configuration files (e.g., `railmon.conf`).

## When to Apply
- Adding or modifying CLI flags or subcommands in [`railmon/cli/parser.py`](../../../railmon/cli/parser.py) or [`railmon/cli/main.py`](../../../railmon/cli/main.py).
- Adding environment variable overrides (such as `$RAILMON_THEME`) or INI/config-file support (`-C`/`--config`).
- Updating diagnostic or logging output that prints effective runtime configuration.

## Audit Procedure

### 1. Precedence Matrix Verification
For every configurable option, verify strict resolution order:
```text
CLI Flag (highest)  >  Environment Variable  >  Config File  >  Built-in Default (lowest)
```
- Explicit CLI flags must override both environment variables and config-file values.
- Omitted CLI flags (`None` / `argparse.SUPPRESS`) must fall through cleanly without clobbering env/config values.

### 2. Validation & Failure Modes
- **Missing Default Config:** Silently fall back to built-in defaults without warnings or errors.
- **Missing Explicit `-C/--config PATH`:** Fail fast with a clear stderr message and non-zero exit code.
- **Malformed Syntax / Unknown Keys:** Reject invalid INI syntax, unknown keys, and out-of-range values (e.g., `fps <= 0`, invalid port, unknown theme) before starting daemons or TUI.

### 3. Secret Redaction
- Webhook URLs, bearer tokens, and auth headers loaded from CLI, env, or config files must be masked (`***`) in `--debug` logs, exception messages, and diagnostic reports (`railmon doctor`).

### 4. Cross-Platform Path Hygiene
- Resolve user config paths via stdlib `os.environ` / `pathlib.Path`:
  - Linux/macOS: `$XDG_CONFIG_HOME/railmon/railmon.conf` (fallback `~/.config/railmon/railmon.conf`).
  - Windows: `%APPDATA%\railmon\railmon.conf`.
- Never hardcode `/` separators or assume POSIX home layout.

### 5. Run CLI Parser & Config Tests
```bash
pytest tests/ -k "cli or parser or config or theme" -v

# Zero-dependency fallback (when pytest is not installed):
python3 -m unittest discover -s tests -p "test_cli*.py"
```
Pass criterion: All precedence, invalid-input, and default-fallback tests pass.
