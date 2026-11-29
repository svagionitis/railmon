# Implementation Plan — P2-8 (M-1): `TelemetryListener` Fault Isolation (`sqlite3.Error` & Non-`OSError` Subscriber Failures)

> **Status:** **COMPLETED** (2026-11-29)  
> **Reference Review:** [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md#L130-L138) (Section 2.2 — Finding `M-1`)  
> **Baseline Commits:** `1169419` (Phase 3 / `P2-6`), `53fea86` (C4 Architecture Models), `8d680ac` (`P2-7` `.agents/` Governance Sync), `2f5d33a` (`P1-15` / `H-1` Deduplication), `6edebf3` (`P1-16` / `H-2` `TUIViewState` Extraction), and `5f4429d` (`P1-17` / `H-3` GIS Asset Consolidation)  
> **Baseline Defect:** [`ListenerRegistry.notify()`](../../../../railmon/store/listeners.py#L65-L75) isolates subscriber exceptions using `except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:`. Because `sqlite3.Error` (and `queue.Full`) inherit directly from `Exception` rather than `OSError` or `RuntimeError`, any SQLite-backed or bounded-queue `TelemetryListener` raising `sqlite3.OperationalError`, `sqlite3.DatabaseError`, `sqlite3.IntegrityError`, or `queue.Full` bypasses fault isolation, starves all subsequent registered listeners, and crashes the ingestion thread (`StreamWorker` / `ReplayWorker`).  
> **Target State:** Explicit, typed `ISOLATED_LISTENER_EXCEPTIONS` contract exported from [`railmon/store/listeners.py`](../../../../railmon/store/listeners.py) and [`railmon/store/__init__.py`](../../../../railmon/store/__init__.py) covering `sqlite3.Error`, `queue.Full`, `OSError`, `RuntimeError`, `ValueError`, `TypeError`, `LookupError` (subsuming `KeyError` and `IndexError`), `AttributeError`, and `ArithmeticError`; clean `ruff` (`BLE001`) and `safety_ast_audit.py --strict` (`PY-MISRA-03`) compliance with zero suppressions; guaranteed propagation of fatal `BaseException` signals (`KeyboardInterrupt`, `SystemExit`); and full unit test coverage in [`tests/test_store_listeners.py`](../../../../tests/test_store_listeners.py).  
> **Relevant Existing Standards:** [`exceptions-and-error-handling.md`](../../../../.agents/rules/exceptions-and-error-handling.md), [`misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md), [`typing-and-static-analysis.md`](../../../../.agents/rules/typing-and-static-analysis.md), [`api-stability-and-deprecation.md`](../../../../.agents/rules/api-stability-and-deprecation.md), [`architecture.md`](../../../../.agents/rules/architecture.md)

---

## 1. Goal & Architectural Overview

In Phase 3 (`1169419`), runtime monkey-patching of `TrainStateStore` was replaced by the explicit copy-on-write [`ListenerRegistry`](../../../../railmon/store/listeners.py#L37-L75) bus in Layer 3 (`railmon/store/`). [`TelemetryStore`](../../../../railmon/store/telemetry_store.py#L827-L885) invokes `self._listeners.notify(notify_batch)` outside `self._lock` on three mutation paths:
1. `update_positions()` (live SSE / mock telemetry ingestion)
2. `ingest_replay_observations()` (DVR chronological playback)
3. `replace_replay_state()` (DVR lookback scrub / rebuild)

The current fault-isolation boundary at [`railmon/store/listeners.py#L74`](../../../../railmon/store/listeners.py#L74) catches only:
```python
except (OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:
```

In Python's stdlib exception hierarchy:
- `sqlite3.Error` (`OperationalError`, `DatabaseError`, `IntegrityError`, `ProgrammingError`, `InterfaceError`, `DataError`, `NotSupportedError`) inherits directly from `Exception` — **not** `OSError` or `RuntimeError`.
- `queue.Full` inherits directly from `Exception` — **not** `RuntimeError`.
- `IndexError` inherits from `LookupError` (sibling of `KeyError`) and `ZeroDivisionError` / `OverflowError` inherit from `ArithmeticError`.

### Why an Explicit Typed Tuple (`ISOLATED_LISTENER_EXCEPTIONS`) Instead of Blind `except Exception`

| Criterion | Explicit `ISOLATED_LISTENER_EXCEPTIONS` Tuple | Broad `except Exception` |
|---|---|---|
| `ruff` (`BLE001` blind-except, enabled in [`pyproject.toml`](../../../../pyproject.toml#L144)) | **Passes with zero `# noqa` suppressions** | Fails `BLE001` unless suppressed |
| `safety_ast_audit.py --strict` (`PY-MISRA-03`) | **Passes with zero `# safety: ignore` annotations** | Compliant when logged, but weakens static boundary specificity |
| [`exceptions-and-error-handling.md`](../../../../.agents/rules/exceptions-and-error-handling.md#L15-L16) | **Directly implements Section 3** (explicitly enumerating `sqlite3.Error` + non-`OSError` stdlib subscriber errors) | Less explicit about expected subscriber failure classes |
| Shutdown signal safety (`KeyboardInterrupt`, `SystemExit`) | **Propagates cleanly** (not subclasses of `Exception`) | Propagates cleanly |
| `mypy --strict` | Typed as `Final[Tuple[Type[Exception], ...]]` | Standard |

### Target Fault-Isolation Flow (Post P2-8 / M-1)

#### A. ASCII Diagram

```text
+------------------------------------------------------------------------------+
|  Layer 3 Producer: TelemetryStore (railmon/store/telemetry_store.py)         |
|    - update_positions()                                                      |
|    - ingest_replay_observations()                                            |
|    - replace_replay_state()                                                  |
|  [Releases self._lock before fan-out]                                        |
+------------------------------------------------------------------------------+
                                      |
                                      | notify(notify_batch)
                                      v
+------------------------------------------------------------------------------+
|  ListenerRegistry.notify() (railmon/store/listeners.py)                      |
|    1. Copy-on-write snapshot of _listeners tuple under self._lock            |
|    2. For each listener in snapshot:                                         |
|         try:                                                                 |
|             listener.on_positions_updated(positions)                         |
|         except ISOLATED_LISTENER_EXCEPTIONS as exc:                          |
|             logger.warning("TelemetryListener %r raised %s: %s", ...)        |
|             [continue to next listener — producer & siblings unaffected]     |
+------------------------------------------------------------------------------+
             |                               |                        |
             v                               v                        v
+-------------------------+   +-----------------------------+   +--------------+
| SQLite / Queue Listener |   | Subsequent Sibling Listener |   | Fatal Signal |
| raises sqlite3.Error /  |   | (e.g., SSEBroadcaster)      |   | KeyboardInt. |
| queue.Full / LookupErr  |   |                             |   | / SystemExit |
|   --> CAUGHT & LOGGED   |   |   --> INVOKED NORMALLY      |   | --> PROPAGATES|
+-------------------------+   +-----------------------------+   +--------------+
```

#### B. Mermaid Diagram

```mermaid
flowchart TD
    STORE["TelemetryStore\n(railmon/store/telemetry_store.py)\nReleases _lock before notify()"]
    BUS["ListenerRegistry.notify()\n(railmon/store/listeners.py)\nCoW tuple snapshot"]
    SUB1["Subscriber 1 (SQLite / Queue)\nRaises sqlite3.Error or queue.Full"]
    ISO{"Matches\nISOLATED_LISTENER_EXCEPTIONS?"}
    LOG["logger.warning(...)\nIsolate fault & continue loop"]
    PROP["Propagate immediately\n(KeyboardInterrupt / SystemExit)"]
    SUB2["Subscriber 2 (e.g., SSEBroadcaster)\nReceives batch without starvation"]

    STORE -->|"notify(notify_batch)"| BUS
    BUS -->|"on_positions_updated()"| SUB1
    SUB1 -->|"exception raised"| ISO
    ISO -->|"Yes (sqlite3.Error, queue.Full,\nOSError, RuntimeError, ValueError,\nTypeError, LookupError,\nAttributeError, ArithmeticError)"| LOG
    ISO -->|"No (BaseException)"| PROP
    LOG -->|"next listener in snapshot"| SUB2
```

---

## 2. Proposed Changes by Workstream

### Workstream A — Harden `ListenerRegistry` Fault Isolation & Public Exports
1. **[`railmon/store/listeners.py`](../../../../railmon/store/listeners.py):**
   - Import stdlib `queue` and `sqlite3` (zero external dependencies; Layer 3 stdlib-only imports preserve 4-layer acyclicity).
   - Define and document the explicit module-level fault-isolation contract:
     ```python
     ISOLATED_LISTENER_EXCEPTIONS: Final[Tuple[Type[Exception], ...]] = (
         OSError,
         sqlite3.Error,
         queue.Full,
         RuntimeError,
         ValueError,
         TypeError,
         LookupError,
         AttributeError,
         ArithmeticError,
     )
     ```
   - Update [`ListenerRegistry.notify()`](../../../../railmon/store/listeners.py#L65-L75) to catch `ISOLATED_LISTENER_EXCEPTIONS as exc` and preserve the existing structured warning log (`logger.warning("TelemetryListener %r raised %s: %s", listener, type(exc).__name__, exc)`).
   - Define explicit `__all__` in `railmon/store/listeners.py`:
     `__all__ = ["ISOLATED_LISTENER_EXCEPTIONS", "TelemetryListener", "CallableTelemetryListener", "ListenerRegistry"]`.
2. **[`railmon/store/__init__.py`](../../../../railmon/store/__init__.py):**
   - Re-export `ISOLATED_LISTENER_EXCEPTIONS` alongside `CallableTelemetryListener`, `ListenerRegistry`, and `TelemetryListener` in `__all__`.

---

### Workstream B — Unit & Regression Tests for Fault Isolation
1. **[`tests/test_store_listeners.py`](../../../../tests/test_store_listeners.py):**
   - Add **`TC-M1-01`** (`test_tc_m1_01_sqlite_error_fault_isolation`): Register listeners raising `sqlite3.OperationalError`, `sqlite3.DatabaseError`, and `sqlite3.IntegrityError` ahead of a healthy listener; verify all three `TelemetryStore` dispatch paths (`update_positions`, `ingest_replay_observations`, `replace_replay_state`) succeed without crashing, emit `WARNING` records on `railmon.store.listeners`, and deliver batches to the subsequent healthy listener without starvation.
   - Add **`TC-M1-02`** (`test_tc_m1_02_non_oserror_stdlib_fault_isolation`): Verify `queue.Full`, `IndexError` (`LookupError`), and `ZeroDivisionError` (`ArithmeticError`) are similarly isolated and logged without starving downstream subscribers, and assert `sqlite3.Error in ISOLATED_LISTENER_EXCEPTIONS` and `queue.Full in ISOLATED_LISTENER_EXCEPTIONS`.
   - Add **`TC-M1-03`** (`test_tc_m1_03_base_exception_propagates`): Verify `KeyboardInterrupt` and `SystemExit` are **not** caught by `ListenerRegistry.notify()` and propagate cleanly to allow graceful daemon/TUI shutdown.

---

### Workstream C — Documentation & Governance Sync
1. **[`docs/architecture/post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md):**
   - Upon completion, mark Finding `M-1` as **RESOLVED via `P2-8`** in the header banner, Section 2.2, and Section 4 Remediation Sequence.
2. **[`docs/README.md`](../../../README.md):**
   - Update the `P2-8` entry status badge from `[PLANNED]` to `[COMPLETED]` upon completion.

---

## 3. Verification Matrix & Acceptance Criteria

| Check ID | Command / Test | Pass Criteria |
|---|---|---|
| `TC-M1-01` | `pytest tests/test_store_listeners.py -k "tc_m1_01"` | `sqlite3.OperationalError`, `sqlite3.DatabaseError`, and `sqlite3.IntegrityError` are isolated and logged at `WARNING`; subsequent listeners receive all batches across live and replay paths. |
| `TC-M1-02` | `pytest tests/test_store_listeners.py -k "tc_m1_02"` | `queue.Full`, `IndexError`, and `ZeroDivisionError` are isolated and logged; `ISOLATED_LISTENER_EXCEPTIONS` is exported from `railmon.store`. |
| `TC-M1-03` | `pytest tests/test_store_listeners.py -k "tc_m1_03"` | `KeyboardInterrupt` and `SystemExit` propagate out of `ListenerRegistry.notify()` without being swallowed. |
| `TC-M1-04` | `mypy --strict railmon/store/listeners.py` | **0 errors** under strict typing. |
| `TC-M1-05` | `ruff check railmon scripts tests`, `python scripts/check_architecture.py --strict`, `python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict`, `python .agents/skills/refactor-and-dedup-auditor/scripts/refactor_dedup_audit.py --strict`, and full `pytest` suite | **0 lint/architecture/safety/dedup violations** (zero `# noqa: BLE001` or `# safety: ignore` suppressions) and **100% test pass**. |

---

## 4. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `fix(store): isolate sqlite3.Error and non-OSError subscriber failures in TelemetryListener bus (P2-8)` | Workstreams A & B (`railmon/store/listeners.py`, `railmon/store/__init__.py`, `tests/test_store_listeners.py`) |
| 2 | `docs(architecture,plans): mark M-1 / P2-8 TelemetryListener fault isolation as resolved` | Workstream C (`docs/plans/fixes/p2/p2-8-m1-telemetry-listener-fault-isolation-plan.md`, `docs/architecture/post-refactoring-engineering-and-governance-review.md`, `docs/README.md`) |
