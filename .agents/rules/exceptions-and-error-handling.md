---
trigger: glob
globs: "**/railmon/**/*.py"
---

# Exceptions, Error Hierarchy & CLI Exit Codes

This rule defines how `railmon` models, chains, logs, and surfaces errors across library, daemon, and CLI layers.

## 1. Domain Exception Hierarchy
- Prefer a cohesive exception hierarchy rooted at a single project base class (`RailmonError(Exception)`) when introducing domain-specific errors, with focused subclasses per failure category (e.g., validation, storage, ingestion/network, configuration).
- Raise built-in `ValueError` or `TypeError` for invalid function arguments at low-level pure-stdlib boundaries (`railmon/domain/`, `railmon/topology/`).
- Never raise bare `Exception("...")` in production code.

## 2. Mandatory Exception Chaining
- When translating a low-level exception into a domain or higher-level error, always preserve causal context with `raise NewError(...) from exc`.
- Use `raise NewError(...) from None` only when deliberately suppressing an internal implementation detail at a user-facing boundary.
- Never silently drop original exception types or tracebacks inside `except` blocks.

## 3. Observer & Bus Fault Isolation
- At pub/sub or observer dispatch boundaries (such as [`ListenerRegistry.notify`](../../railmon/store/listeners.py)), ensure fault-isolation handlers explicitly cover non-`OSError` stdlib errors that subscribers may raise (notably `sqlite3.Error` alongside `OSError`, `RuntimeError`, `ValueError`, `TypeError`, `KeyError`, `AttributeError`) so a single failing subscriber cannot crash the ingestion loop or starve other listeners.

## 4. CLI Boundaries & Standardized POSIX Exit Codes
- Library and daemon modules (`railmon/domain/`, `railmon/topology/`, `railmon/safety/`, `railmon/store/`, `railmon/storage/`, `railmon/ingestion/`, `railmon/alerts/`, `railmon/http/`) must raise typed exceptions or return structured results — never call `sys.exit()` directly.
- `railmon/cli/` is the sole boundary that catches user-facing errors, writes concise diagnostics to `sys.stderr` (reserving raw tracebacks for `--debug` / verbose logging), and returns standardized exit codes:
  - `0`: Success
  - `1`: General runtime, I/O, storage, or network error
  - `2`: Invalid CLI arguments or usage error (`argparse` default)
  - `130`: Interrupted by `SIGINT` (`KeyboardInterrupt`)
