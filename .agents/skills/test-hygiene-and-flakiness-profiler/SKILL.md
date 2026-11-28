---
name: test-hygiene-and-flakiness-profiler
description: >-
  Profiles test suite execution speed, detects slow tests (>1s), stdout leaks,
  dangling daemon threads, unclosed SQLite handles, and coverage regressions.
  Use this skill when tests become slow, flaky, or when adding parser/concurrency tests.
---

# Test Hygiene & Flakiness Profiler

Keeps the `railmon` test suite fast, deterministic, isolated from live networks, and free of leaked threads, file handles, or stdout pollution.

## When to Apply
- When `python -m unittest discover -s tests` or `pytest` exceeds normal runtime budgets.
- After adding concurrency, HTTP server, SQLite, or TUI integration tests.
- When hardening binary/wire parsers (`railmon/http/gtfs_rt/wire.py`, `railmon/ingestion/client.py`).

## Profiling Procedure

### 1. Identify Slowest Tests
Run `pytest` with duration profiling to locate unmocked `time.sleep()` calls or heavy loops:
```bash
pytest --durations=20 --durations-min=0.5 -q
```
**Target:** Individual unit tests should complete in `< 0.5s`; flag any test `> 1.0s` for clock/sleep mocking.

### 2. Check Coverage Floor & Uncovered Hotspots
```bash
pytest --cov=railmon --cov-report=term-missing
```
Track coverage on safety-critical layers (`railmon/domain`, `railmon/topology`, `railmon/safety`, `railmon/store`, `railmon/storage`).

### 3. Detect Thread & Resource Leaks
Run with Python resource warnings enabled to catch unclosed sockets, file descriptors, or SQLite connections:
```bash
python -W default::ResourceWarning -m unittest discover -s tests
```
Verify that daemon threads spawned during tests (`StreamWorker`, `TelemetryRecorder`, `BoundedHTTPServer`) are deterministically stopped and joined in `tearDown()`.

### 4. Fuzz / Adversarial Boundary Checks for Parsers
Verify malformed, truncated, oversized, and `NaN`/`Inf` inputs are tested for:
- `railmon/http/gtfs_rt/wire.py` (varint truncation, unknown wire types, entity cap limits)
- `railmon/ingestion/client.py` (fragmented SSE chunks, invalid UTF-8, missing JSON keys)
- `railmon/domain/models.py` (`TrainPosition.from_dict` with `None`, out-of-range coordinates, `NaN`/`Inf`)

## Pass Criteria
- Zero `ResourceWarning` leaks from unclosed files, sockets, or SQLite connections.
- Zero tests making live external network calls.
- Slow tests (`> 1.0s`) justified or refactored to use injected monotonic clocks / mocks.
