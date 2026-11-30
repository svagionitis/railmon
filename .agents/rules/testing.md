---
trigger: glob
globs: "**/tests/**/*.py, **/pyproject.toml"
---

# Testing & Quality Assurance

## 1. Test-Driven Development (TDD)
When addressing bugs or adding API features:
1. **Isolate with a Unit Test:** Write a test reproducing the issue or verifying the new endpoint response parser.
2. **Mock Network Boundaries:** Do not hit live upstream `railway.gov.gr` endpoints in automated CI tests. Use mock responses, fixtures, or recorded SSE stream samples.
3. **Verify Failure (Red):** Ensure the test fails prior to the implementation change.
4. **Implement Minimal Code (Green):** Apply the fix or feature.
5. **Regression Verification:** Run the full test suite and static/architecture gates to confirm zero regressions.

## 2. Test Suite Structure
All automated tests reside under `tests/` (`73` test modules, `1,085+` test cases):
- **Core Client & CLI:** `tests/test_tracker.py`, `tests/test_watchdog.py`, `tests/test_cli_*.py`
- **Architecture & Governance:** `tests/test_architecture_layers.py`, `tests/test_static_safety.py`, `tests/test_packaging.py`
- **State Store & Watchdogs:** `tests/test_store_listeners.py`, `tests/test_tui_state.py`, `tests/test_tui_conflict_watchdog_geo.py`, `tests/test_tui_sensor_health.py`
- **Storage & Analytics:** `tests/test_storage_db.py`, `tests/test_storage_recorder.py`, `tests/test_storage_repository.py`, `tests/test_bottlenecks.py`, `tests/test_eta_engine.py`
- **HTTP Daemons & Protocols:** `tests/test_server_*.py`, `tests/test_exporter_*.py`, `tests/test_gtfs_*.py`, `tests/test_phase2_hardening.py`, `tests/test_ci_golden_specs.py`
- **TUI Rendering & Compatibility:** `tests/test_tui_geo.py`, `tests/test_tui_renderer.py`, `tests/test_tui_app.py`

## 3. Running Tests & Governance Gates
```bash
# Full unit & integration suite
python -m unittest discover -s tests

# Static safety AST gate (0 errors / 0 warnings)
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict

# 4-layer acyclic architecture gate (0 violations)
python scripts/check_architecture.py --strict
```
