# Implementation Plan: G8 — Light-Background TUI Theme (`--theme light`) & `--compact` Layout

> **Parent Analysis:** [`glances-inspired-rules-skills-and-features.md`](../../architecture/glances-inspired-rules-skills-and-features.md)
> **Status:** `[COMPLETED]`
> **Scope:** Add `ThemeProfile.LIGHT` (`--theme light`) for light-background terminals and a `--compact` single-pane TUI layout (`40x12` floor, runtime `z`/`Z` toggle) across Layer 2 (`railmon/domain/`) and Layer 4 (`railmon/tui/`, `railmon/cli/`). Zero third-party runtime dependencies.

---

## 1. Problem Statement & Assumptions

- [`railmon/tui/theme.py`](../../../railmon/tui/theme.py) provides 5 themes (`azure`, `amber`, `matrix`, `solarized`, `monochrome`), none tuned for light/white terminal backgrounds.
- [`railmon/tui/renderer.py`](../../../railmon/tui/renderer.py) enforces a fixed `80x24` multi-pane floor (`MIN_COLS=80, MIN_ROWS=24`), causing narrow `tmux` splits to hit the undersized banner.

### Key Design Decisions & Trade-Offs

1. **Default `--compact` pane:** Starts in `LayoutMode.COMPACT_ROSTER` (single-pane train roster, matching Glances' `--light` overview). Pressing `z` / `Z` cycles `FULL -> COMPACT_ROSTER -> COMPACT_MAP -> FULL` (mirrors `tmux` pane zoom, currently unbound in `_dispatch_normal_action`).
2. **Minimum dimensions:** `LayoutMode.FULL` keeps `80x24` (`MIN_COLS=80, MIN_ROWS=24`). Compact modes lower the floor to `40x12` (`MIN_COMPACT_COLS=40, MIN_COMPACT_ROWS=12`).
3. **Light theme background:** `ThemeProfile.LIGHT` uses terminal default background (`bg=-1`, `has_custom_bg=False`, matching `AZURE`) with dark foregrounds so native light/white/cream terminal backgrounds render cleanly. In 16-color fallback, `PAIR_STATION` and `PAIR_TRAIN_WARN` avoid low-contrast yellow-on-white by using dark/magenta/bold tones.
4. **Enum over boolean:** `LayoutMode` lives in [`railmon/domain/enums.py`](../../../railmon/domain/enums.py) (alongside `ThemeProfile` and `GlyphMode`) so `railmon/cli/` and `railmon/tui/` pass strongly-typed enums across `run_tui_mode`, `TUIViewState`, `PaneGeometry.calculate`, and `TUIApp` without circular imports.

---

## 2. Architecture & Data Flow

All changes preserve `railmon`'s strict 4-layer acyclic dependency graph enforced by [`scripts/check_architecture.py`](../../../scripts/check_architecture.py).

```mermaid
flowchart TD
    subgraph L2 ["Layer 2: Domain (railmon/domain/)"]
        E["enums.py<br/>ThemeProfile.LIGHT<br/>LayoutMode (FULL, COMPACT_ROSTER, COMPACT_MAP)"]
    end

    subgraph L4 ["Layer 4: TUI & CLI (railmon/tui/, railmon/cli/)"]
        TH["tui/theme.py<br/>build_light_theme(), THEME_REGISTRY, aliases"]
        VS["tui/view_state.py<br/>TUIViewState.layout_mode, StateSnapshot.layout_mode"]
        RN["tui/renderer.py<br/>PaneGeometry.calculate(layout_mode), MIN_COMPACT_*"]
        AP["tui/app.py<br/>rebuild_windows(), hotkey z/Z, mouse bounds"]
        CL["cli/parser.py, main.py, commands/{core,daemons}.py<br/>--theme light, --compact"]
    end

    TH --> E
    VS --> E
    RN --> E
    RN --> TH
    RN --> VS
    AP --> RN
    AP --> VS
    CL --> E
    CL --> AP
```

```text
+--------------------------------------------------------------------------+
| LAYER 2: railmon/domain/enums.py                                         |
|   ThemeProfile.LIGHT = "light" (appended to _THEME_CYCLE_ORDER)          |
|   LayoutMode: FULL | COMPACT_ROSTER | COMPACT_MAP                        |
+------------------------------------+-------------------------------------+
                                     |
                                     v
+--------------------------------------------------------------------------+
| LAYER 4: railmon/tui/ & railmon/cli/                                     |
|  - theme.py      : build_light_theme() (17 pairs, bg=-1, dark fg)        |
|  - view_state.py : TUIViewState.layout_mode + StateSnapshot.layout_mode  |
|  - renderer.py   : PaneGeometry.calculate(h, w, layout_mode)             |
|                    FULL (80x24): Header + Map | Roster/Inspector + Bar   |
|                    COMPACT_ROSTER (40x12): Header + Roster + Bar         |
|                    COMPACT_MAP    (40x12): Header + Map    + Bar         |
|  - app.py        : Hotkey z/Z cycle, subwin skip for 0x0 panes, mouse    |
|  - cli/          : --theme light, --compact (live, demo, --replay)       |
+--------------------------------------------------------------------------+
```

---

## 3. Phased Implementation Plan

### Phase 1 — Layer 2 Domain Enums
- [`railmon/domain/enums.py`](../../../railmon/domain/enums.py)
  - Add `ThemeProfile.LIGHT = "light"` and append to `_THEME_CYCLE_ORDER`.
  - Add `@unique class LayoutMode(Enum)` with `FULL = "full"`, `COMPACT_ROSTER = "compact_roster"`, `COMPACT_MAP = "compact_map"`, and `get_next_layout_mode(current: LayoutMode) -> LayoutMode`.
- [`railmon/domain/__init__.py`](../../../railmon/domain/__init__.py)
  - Export `LayoutMode` and `get_next_layout_mode` in `__all__`.

### Phase 2 — Light-Background Theme (`ThemeProfile.LIGHT`)
- [`railmon/tui/theme.py`](../../../railmon/tui/theme.py)
  - Add `build_light_theme() -> ThemeSpec` defining all 17 `PAIR_*` entries (including `PAIR_TRAIN_CAREFUL`) with dark 256-color and 16-color foregrounds on default background (`-1`), and high-contrast inverted `PAIR_ROSTER_SELECT` / `PAIR_STATUS_BAR`.
  - Append `ThemeProfile.LIGHT` to `THEME_ORDER` and `THEME_REGISTRY`.
  - Add `parse_theme_name()` aliases: `"white"`, `"day"`, `"daylight"`, `"light_bg"` -> `ThemeProfile.LIGHT`.

### Phase 3 — Compact Layout State, Geometry & Rendering
- [`railmon/tui/view_state.py`](../../../railmon/tui/view_state.py)
  - Add `layout_mode: LayoutMode = LayoutMode.FULL` to `StateSnapshot`.
  - Add `initial_layout: LayoutMode = LayoutMode.FULL` to `TUIViewState.__init__`, plus `layout_mode` property, `set_layout_mode(mode)`, and `cycle_layout_mode() -> LayoutMode`.
  - Delegate `set_layout_mode` and `cycle_layout_mode` on `TrainStateStore`.
- [`railmon/tui/renderer.py`](../../../railmon/tui/renderer.py)
  - Add `MIN_COMPACT_COLS = 40`, `MIN_COMPACT_ROWS = 12`.
  - Add `layout_mode: LayoutMode = LayoutMode.FULL` to `PaneGeometry` and `PaneGeometry.calculate(height, width, layout_mode=LayoutMode.FULL)`:
    - `FULL`: unchanged 3-pane split (`is_valid = width >= 80 and height >= 24`).
    - `COMPACT_ROSTER`: `roster` fills `(usable_h, width)`; `map` and `inspector` are `0x0`; `is_valid = width >= 40 and height >= 12`.
    - `COMPACT_MAP`: `map` fills `(usable_h, width)`; `roster` and `inspector` are `0x0`; `is_valid = width >= 40 and height >= 12`.
  - Update `render_undersized` to display required dimensions for active `layout_mode` and hint `Press 'z' for Compact Mode` when in `FULL` mode on terminals `>= 40x12`.
  - Ensure `render_header`, `render_roster`, `render_status_bar`, and `render_help_modal` render cleanly at 40-column width, show a compact mode indicator when active, and document `Light` + `z / Z` in help.
- [`railmon/tui/app.py`](../../../railmon/tui/app.py)
  - Accept `initial_layout: LayoutMode = LayoutMode.FULL` in `TUIApp.__init__` and `run_tui()`.
  - Update `rebuild_windows()` to pass `layout_mode=self.view_state.layout_mode` to `PaneGeometry.calculate` and allocate `subwin` only for panes with `h > 0 and w > 0`.
  - Add `cycle_layout_mode()` (cycles `LayoutMode`, rebuilds windows, clears screen, sets toast, forces redraw) bound to `z` and `Z` in `_dispatch_normal_action`.
  - Guard `_handle_mouse_input()` pane hit-tests with `w > 0 and h > 0`.

### Phase 4 — CLI Wiring & Docs
- [`railmon/cli/parser.py`](../../../railmon/cli/parser.py)
  - Add `"light"` to `--theme` `choices`.
  - Add top-level `--compact` (`action="store_true"`, default `False`).
- [`railmon/cli/main.py`](../../../railmon/cli/main.py) & [`railmon/cli/commands/daemons.py`](../../../railmon/cli/commands/daemons.py)
  - Map `args.compact` to `LayoutMode.COMPACT_ROSTER` / `LayoutMode.FULL` and pass `layout_mode` to `run_tui_mode` (both live/demo and `--replay`).
- [`railmon/cli/commands/core.py`](../../../railmon/cli/commands/core.py)
  - Accept `layout_mode: LayoutMode = LayoutMode.FULL` in `run_tui_mode` and forward to `TUIViewState` / `run_tui`.
- [`docs/architecture/glances-inspired-rules-skills-and-features.md`](../../architecture/glances-inspired-rules-skills-and-features.md)
  - Mark `G8` as `COMPLETED` once implemented and verified.

### Phase 5 — Automated Tests
- Update [`tests/test_tui_theme.py`](../../../tests/test_tui_theme.py):
  - Update `ThemeProfile` count (`6`), `THEME_ORDER`, `get_next_theme` cycle, `PAIR_TRAIN_CAREFUL` pair coverage, `ThemeProfile.LIGHT` 256/16-color contrast assertions, `has_custom_bg=False`, and `parse_theme_name` aliases (`light`, `white`, `day`, `daylight`, `light_bg`).
- Add `tests/test_tui_compact_layout.py`:
  - `LayoutMode` enum & `get_next_layout_mode` cycling.
  - `PaneGeometry.calculate` across `FULL`, `COMPACT_ROSTER`, `COMPACT_MAP` at `39x11`, `40x12`, `60x18`, `80x24`, `200x60`.
  - `TUIViewState` / `TrainStateStore` layout transitions leave `telemetry_version` unchanged.
  - `TUIApp` `z`/`Z` hotkey cycling, subwindow allocation omitting hidden panes, mouse hit-testing ignoring hidden panes, and `render_all` at `40x12` (UTF-8 and ASCII) without `curses.error`.
  - CLI parser tests for `--theme light`, `$RAILMON_THEME=light`, and `--compact`.

---

## 4. Verification Plan (Done Criteria)

```bash
python -m unittest tests/test_tui_theme.py tests/test_tui_compact_layout.py tests/test_tui_renderer.py tests/test_tui_view_state.py tests/test_tui_controls.py
python -m unittest discover -s tests
python scripts/check_architecture.py --strict
python .agents/skills/static-safety-analyzer/scripts/safety_ast_audit.py --strict
ruff check railmon scripts tests
mypy --strict railmon/domain railmon/topology railmon/safety railmon/store railmon/storage railmon/alerts railmon/http
bandit -r railmon -c pyproject.toml
```
