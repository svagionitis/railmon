# Implementation Plan — P2-12 (L-2): Test Suite Runtime, Hanging Mock Targets & Stdout Leakage

> **Status:** **COMPLETED** (2026-11-29)  
> **Reference Review:** [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md#L170-L172) (Section 2.3 — Finding `L-2`)  
> **Baseline Commits:** `1169419` (Phase 3 / `P2-6`), `76e4195` (`P2-10` / `M-3`), and `7a20d76` (`P2-11` / `L-1` `AthensFallbackTZ` PEP 495 Hardening)  
> **Baseline Defect:** Per-module profiling across all **77** test files (`tests/test_*.py`, `157.0s` cumulative module runtime with 3 hard `15s` timeouts) uncovered the exact root causes of the >70s suite runtime and live mock train table stdout spam reported in Finding `L-2`: (1) **Stale Phase-3 `@patch()` targets causing real infinite daemon/stream loops** in [`tests/test_cli.py`](../../../../tests/test_cli.py) (TIMEOUT >15s + `10,688B` stdout spam — patches `railmon.cli.main.run_plain_stream_mode` instead of `railmon.cli.commands.core.run_plain_stream_mode`, letting `run_tui_mode(demo=True)` fall back into the real infinite mock stream!), [`tests/test_enums.py`](../../../../tests/test_enums.py) (TIMEOUT >15s + `10,424B` stdout spam — same stale patch in `test_run_tui_mode_legacy_bool_normalization`), and [`tests/test_cli_serve.py`](../../../../tests/test_cli_serve.py#L392-L396) (TIMEOUT >15s — `test_cli_public_lan_security_notice_tc_edge_16` patches `train_tracker.install_signal_handlers` instead of `railmon.cli.commands.daemons.install_signal_handlers`, so `WebMapServer` never receives the pre-set `stop_event`); (2) **Direct stdout leakage** in [`tests/test_static_safety.py`](../../../../tests/test_static_safety.py) (`537B` uncaptured `safety_ast_audit.main()` banner) and [`tests/test_tui_watch.py`](../../../../tests/test_tui_watch.py#L123) (`\x07\x07\x07` terminal bell leak from stale `@patch("railmon_watchdog.dispatch_terminal_bell")`); and (3) **Avoidable wall-clock latency** from sequential subprocess fan-out in [`tests/test_architecture_layers.py`](../../../../tests/test_architecture_layers.py) (`11.37s`) and fixed `time.sleep()` waits (`77` calls across `tests/`, concentrated in `test_storage_recorder.py` `6.30s` and `test_storage_integration.py` `5.02s`).  
> **Target State:** Zero hanging/timeout test modules, **0 bytes** of leaked stdout during `python -m unittest discover -s tests -q`, all stale post-Phase-3 `@patch()` targets updated to canonical `railmon.*` lookup namespaces, deterministic bounded waits in slow test modules, and an automated test-hygiene regression check (`TC-L2-01`–`TC-L2-04`) keeping total suite runtime well under budget.  
> **Relevant Existing Standards:** [`testing.md`](../../../../.agents/rules/testing.md), [`test-hygiene-and-flakiness-profiler/SKILL.md`](../../../../.agents/skills/test-hygiene-and-flakiness-profiler/SKILL.md), [`api-stability-and-deprecation.md`](../../../../.agents/rules/api-stability-and-deprecation.md)

---

## 1. Goal & Empirical Profiling Baseline

### 1.1 Per-Module Profiling Results (All 77 `tests/test_*.py` Modules)

Running each test module in isolation (`python -m unittest tests.<mod> -q`, `15s` timeout cap):

| Test Module | Baseline Time | Stdout Leaked | Root Cause |
|---|---:|---:|---|
| [`tests/test_cli.py`](../../../../tests/test_cli.py) | **TIMEOUT (>15s)** | **`10,688 B`** | 5 tests patch `railmon.cli.main.run_plain_stream_mode` / `is_tty_supported` instead of `railmon.cli.commands.core.*` -> executes real infinite demo stream printing live train tables |
| [`tests/test_enums.py`](../../../../tests/test_enums.py) | **TIMEOUT (>15s)** | **`10,424 B`** | `test_run_tui_mode_legacy_bool_normalization` patches `railmon.cli.main.run_plain_stream_mode` / `is_tty_supported` instead of `railmon.cli.commands.core.*` |
| [`tests/test_cli_serve.py`](../../../../tests/test_cli_serve.py) | **TIMEOUT (>15s)** | `0 B` | `test_cli_public_lan_security_notice_tc_edge_16` patches `train_tracker.install_signal_handlers` instead of `railmon.cli.commands.daemons.install_signal_handlers` -> `WebMapServer` runs indefinitely |
| [`tests/test_static_safety.py`](../../../../tests/test_static_safety.py) | `4.50s` | **`537 B`** | Calls `safety_ast_audit.main()` without `contextlib.redirect_stdout(io.StringIO())` |
| [`tests/test_tui_watch.py`](../../../../tests/test_tui_watch.py) | `0.77s` | **`3 B`** (`\x07\x07\x07`) | Patches stale `railmon_watchdog.dispatch_terminal_bell` instead of canonical `railmon.alerts.dispatchers` / `railmon.tui.app` binding |
| [`tests/test_architecture_layers.py`](../../../../tests/test_architecture_layers.py) | `11.37s` | `0 B` | `TC-M3-06` spawns 9 sequential Python subprocesses (`~1s` each on Windows) instead of parallel/batched verification |
| [`tests/test_storage_recorder.py`](../../../../tests/test_storage_recorder.py) | `6.30s` | `0 B` | 21 fixed `time.sleep(0.2..0.3)` waits instead of event/poll synchronization |
| [`tests/test_storage_integration.py`](../../../../tests/test_storage_integration.py) | `5.02s` | `0 B` | Fixed `time.sleep(0.3..0.4)` waits |

### 1.2 Why Stale Patch Targets Caused Infinite Streams & Stdout Leakage

#### A. ASCII Diagram

```text
  BEFORE (Post-Phase 3 Stale Patch Target):
  +--------------------------------------+     patches only
  | tests/test_cli.py                    | -----------------> railmon.cli.main.run_plain_stream_mode
  |   @patch("railmon.cli.main.          |                    (re-export alias; NOT the binding used!)
  |          run_plain_stream_mode")     |
  +--------------------------------------+
                 | calls run_tui_mode(demo=True)
                 v
  +--------------------------------------+     resolves global in defining module!
  | railmon/cli/commands/core.py         | -----------------> REAL run_plain_stream_mode(demo=True)
  |   run_tui_mode() -> fallback         |                    -> infinite MockTelemetryEngine loop
  +--------------------------------------+                    -> 10 KB+ live train tables to stdout!

  AFTER (P2-12 Canonical Patch Target):
  +--------------------------------------+     patches defining module global
  | tests/test_cli.py                    | -----------------> railmon.cli.commands.core.run_plain_stream_mode
  +--------------------------------------+                    -> Mock intercepts fallback in <1ms, 0B stdout!
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    TEST["Unit Test (@patch)"]
    OLD["railmon.cli.main.run_plain_stream_mode\n(Re-export Alias — MISSED)"]
    REAL["railmon.cli.commands.core.run_plain_stream_mode\n(Defining Module Global)"]
    LOOP["Infinite MockTelemetryEngine Loop\n(10 KB+ stdout + >15s hang)"]
    MOCK["MagicMock Interception\n(<1ms, 0 B stdout)"]

    TEST -.->|"Before (stale patch)"| OLD
    REAL -->|"unpatched fallback"| LOOP
    TEST -->|"After (P2-12 canonical patch)"| REAL
    REAL -->|"intercepted"| MOCK
```

---

## 2. Proposed Changes by Workstream

### Workstream A — Fix Stale `@patch()` Targets Causing Infinite Loops & Stdout Spam

1. **[`tests/test_cli.py`](../../../../tests/test_cli.py):**
   - Update all `@patch("railmon.cli.main.run_plain_stream_mode")` and `@patch("railmon.cli.main.is_tty_supported")` decorators on `run_tui_mode()` fallback tests (lines 186–375) to target `railmon.cli.commands.core.run_plain_stream_mode` and `railmon.cli.commands.core.is_tty_supported`.
   - Keep `@patch("railmon.cli.main.run_tui_mode")` / `@patch("railmon.cli.main.run_plain_stream_mode")` only on tests calling `railmon.cli.main.main([...])` where dispatch resolves through `railmon.cli.main` (or `railmon.cli.main._dispatch_subcommand_mode`).
   - Capture `sys.stderr` / `sys.stdout` on fallback warning paths so `test_cli.py` emits **0 bytes** to stdout.
2. **[`tests/test_enums.py`](../../../../tests/test_enums.py#L199-L226):**
   - Update `test_run_tui_mode_legacy_bool_normalization` to patch `railmon.cli.commands.core.run_plain_stream_mode` and `railmon.cli.commands.core.is_tty_supported`.
   - Verify `test_run_plain_stream_mode_legacy_bool_normalization` patches `railmon.cli.commands.core` bindings and emits **0 bytes** to stdout.
3. **[`tests/test_cli_serve.py`](../../../../tests/test_cli_serve.py#L380-L399):**
   - Update `test_cli_public_lan_security_notice_tc_edge_16` to patch `railmon.cli.commands.daemons.install_signal_handlers` (and `WebMapServer.serve_forever` / `stop_event` cleanly) so `run_serve_mode(args)` exits deterministically in `< 0.2s` after printing `[SECURITY NOTICE]`.

---

### Workstream B — Eliminate Remaining Stdout Leaks (`test_static_safety.py`, `test_tui_watch.py`)

1. **[`tests/test_static_safety.py`](../../../../tests/test_static_safety.py):**
   - Wrap `self.auditor.main(...)` calls in `contextlib.redirect_stdout(io.StringIO())` so the 537-byte ASCII banner is captured and asserted cleanly without leaking to stdout.
2. **[`tests/test_tui_watch.py`](../../../../tests/test_tui_watch.py#L123):**
   - Update `@patch("railmon_watchdog.dispatch_terminal_bell")` to patch the canonical binding used by `TUIApp` (`railmon.alerts.dispatchers.dispatch_terminal_bell` / `railmon.tui.app.dispatch_terminal_bell`), eliminating the `\x07\x07\x07` terminal bell stdout leak and fixing the failing assertion.

---

### Workstream C — Reduce High-Latency Test Modules (`test_architecture_layers.py`, `test_storage_recorder.py`, `test_storage_integration.py`)

1. **[`tests/test_architecture_layers.py`](../../../../tests/test_architecture_layers.py#L170-L220):**
   - Run the 8 legacy-shim `DeprecationWarning` subprocess probes in `TC-M3-06` concurrently via `concurrent.futures.ThreadPoolExecutor` (or a single-subprocess loop per isolated import with `sys.modules` cleanup), cutting `test_architecture_layers.py` from `11.37s` to **`< 2.5s`**.
2. **[`tests/test_storage_recorder.py`](../../../../tests/test_storage_recorder.py) & [`tests/test_storage_integration.py`](../../../../tests/test_storage_integration.py):**
   - Replace fixed `time.sleep(0.2..0.4)` polling delays with a small bounded `wait_until(predicate, timeout=1.0, interval=0.01)` helper (polling every `10ms`), cutting both modules from `~11.3s` combined to **`< 3.0s`** while improving determinism on loaded CI runners.

---

### Workstream D — Hygiene Regression Guard & Documentation Sync

1. **Add test-hygiene verification checks (`TC-L2-01`–`TC-L2-04`):**
   - Verify `tests/test_cli.py`, `tests/test_enums.py`, `tests/test_cli_serve.py`, `tests/test_static_safety.py`, and `tests/test_tui_watch.py` each complete in `< 5.0s` with **0 bytes** of stdout leakage and exit code `0`.
   - Verify full `python -m unittest discover -s tests -q` completes without hanging and with **0 bytes** of leaked mock train tables.
2. **Documentation sync:**
   - Update [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md) to mark `L-2` (the final open review finding) as **RESOLVED via `P2-12`** upon completion.
   - Update [`docs/README.md`](../../../README.md) with `[COMPLETED]` for `P2-12`.

---

## 3. Verification Matrix & Acceptance Criteria

| Check ID | Command / Test | Pass Criteria |
|---|---|---|
| `TC-L2-01` | `python -m unittest tests/test_cli.py tests/test_enums.py tests/test_cli_serve.py -q` | All 3 previously-hanging modules exit `0` in **`< 3.0s` total** with **0 bytes** of stdout. |
| `TC-L2-02` | `python -m unittest tests/test_static_safety.py tests/test_tui_watch.py -q` | Both modules exit `0` with **0 bytes** of stdout (no ASCII banner leak, no `\x07` bell leak). |
| `TC-L2-03` | `python -m unittest tests/test_architecture_layers.py tests/test_storage_recorder.py tests/test_storage_integration.py -q` | All 3 modules exit `0` in **`< 8.0s` combined** (down from `22.7s`). |
| `TC-L2-04` | Per-module stdout & runtime audit across `tests/test_*.py` + `scripts/check_architecture.py --strict` + `safety_ast_audit.py --strict` | **0** timeout modules, **0 bytes** leaked stdout across all fixed modules, and **0** AST/safety violations. |

---

## 4. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `fix(tests): update stale Phase-3 @patch targets in test_cli, test_enums, and test_cli_serve (P2-12)` | Workstream A (`tests/test_cli.py`, `tests/test_enums.py`, `tests/test_cli_serve.py`) |
| 2 | `fix(tests): eliminate stdout banner and bell leakage in test_static_safety and test_tui_watch (P2-12)` | Workstream B (`tests/test_static_safety.py`, `tests/test_tui_watch.py`) |
| 3 | `perf(tests): parallelize shim subprocess probes and replace fixed sleeps with bounded polling (P2-12)` | Workstream C (`tests/test_architecture_layers.py`, `tests/test_storage_recorder.py`, `tests/test_storage_integration.py`) |
| 4 | `docs(architecture,plans): mark L-2 / P2-12 test suite runtime and stdout leakage fix as resolved` | Workstream D (`docs/plans/fixes/p2/p2-12-l2-test-suite-runtime-and-stdout-leakage-plan.md`, `docs/architecture/post-refactoring-engineering-and-governance-review.md`, `docs/README.md`) |
