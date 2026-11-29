# Implementation Plan — P2-11 (L-1): `AthensFallbackTZ` PEP 495 DST Ambiguity & `fromutc()` Hardening

> **Status:** **COMPLETED** (2026-11-29)  
> **Reference Review:** [`post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md#L165-L167) (Section 2.3 — Finding `L-1`)  
> **Baseline Commits:** `1169419` (Phase 3 / `P2-6`), `64ef36b` (`P2-9` / `M-2`), and `76e4195` (`P2-10` / `M-3` CI & Static Governance Hardening)  
> **Baseline Defect:** [`AthensFallbackTZ`](../../../../railmon/domain/timezone.py#L8-L45) in [`railmon/domain/timezone.py`](../../../../railmon/domain/timezone.py) (used when `tzdata` / IANA `ZoneInfo("Europe/Athens")` is absent, notably on fresh Windows installations) has three PEP 495 / `tzinfo` contract defects: (1) `_is_dst()` compares naive wall-clock bounds `[last_sun_mar 03:00, last_sun_oct 04:00)` without inspecting `dt.fold`, so ambiguous October fall-back local times `[03:00, 04:00)` with `fold=1` (second occurrence, post-transition EET `UTC+2`) erroneously return `EEST` (`UTC+3`); (2) non-existent March spring-forward gap times `[03:00, 04:00)` with `fold=0` erroneously return `EEST` (`UTC+3`) instead of pre-transition `EET` (`UTC+2`) per PEP 495; and (3) `AthensFallbackTZ` inherits the default `tzinfo.fromutc()` implementation, which evaluates `_is_dst()` on a UTC-valued `dt` during the October fall-back hour `[01:00 UTC, 02:00 UTC)` — causing `datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc).astimezone(AthensFallbackTZ())` to return **`04:30 EET (fold=0)`** (+1 hour off, non-monotonic backward jump at `02:00 UTC -> 04:00 EET`, and broken UTC round-trip) instead of **`03:30 EET (fold=1)`**.  
> **Target State:** Full PEP 495 compliance in [`AthensFallbackTZ`](../../../../railmon/domain/timezone.py) with exact `dt.fold` handling across both the March spring-forward gap (`[03:00, 04:00)` local) and the October fall-back ambiguous hour (`[03:00, 04:00)` local), an explicit `fromutc()` override computing exact EU Directive 2000/84/EC UTC transitions (`01:00 UTC` on the last Sunday of March and October) and setting `fold=1` on `[01:00 UTC, 02:00 UTC)` in October, 100% behavioral parity with `ZoneInfo("Europe/Athens")` across all transition minutes, and `mypy --strict` + `safety_ast_audit.py --strict` compliance.  
> **Relevant Existing Standards:** [`typing-and-static-analysis.md`](../../../../.agents/rules/typing-and-static-analysis.md), [`misra-autosar-python.md`](../../../../.agents/rules/misra-autosar-python.md), [`testing.md`](../../../../.agents/rules/testing.md), [`cross-platform-and-io-hygiene.md`](../../../../.agents/rules/cross-platform-and-io-hygiene.md)

---

## 1. Goal & Root-Cause Analysis

### 1.1 Observed Failure Matrix (2026-10-25 Fall-Back & 2026-03-29 Spring-Forward)

Empirical reproduction against [`railmon/domain/timezone.py`](../../../../railmon/domain/timezone.py) on `2026-10-25` (last Sunday of October 2026, transition at `01:00 UTC`):

| Input | Current `AthensFallbackTZ` Output | Expected PEP 495 / `ZoneInfo("Europe/Athens")` Output | Defect |
|---|---|---|---|
| `2026-10-25 00:30 UTC` -> `.astimezone(tz)` | `03:30 EEST (+03:00, fold=0)` | `03:30 EEST (+03:00, fold=0)` | OK |
| `2026-10-25 01:00 UTC` -> `.astimezone(tz)` | `04:00 EET (+02:00, fold=0)` | `03:00 EET (+02:00, fold=1)` | **+1h error, wrong `fold`, broken round-trip (`-> 02:00 UTC`)** |
| `2026-10-25 01:30 UTC` -> `.astimezone(tz)` | `04:30 EET (+02:00, fold=0)` | `03:30 EET (+02:00, fold=1)` | **+1h error, clock jumps backward at `02:00 UTC -> 04:00 EET`** |
| `2026-10-25 02:00 UTC` -> `.astimezone(tz)` | `04:00 EET (+02:00, fold=0)` | `04:00 EET (+02:00, fold=0)` | OK |
| Local `2026-10-25 03:30 (fold=0)` | `EEST (+03:00)` -> `00:30 UTC` | `EEST (+03:00)` -> `00:30 UTC` | OK |
| Local `2026-10-25 03:30 (fold=1)` | `EEST (+03:00)` -> `00:30 UTC` | `EET (+02:00)` -> `01:30 UTC` | **Ignores `fold=1` (-1h UTC error)** |
| Local `2026-03-29 03:30 (fold=0)` (gap) | `EEST (+03:00)` | `EET (+02:00)` (pre-transition per PEP 495) | **Inverted gap `fold=0` offset** |
| Local `2026-03-29 03:30 (fold=1)` (gap) | `EEST (+03:00)` | `EEST (+03:00)` (post-transition per PEP 495) | OK |

### 1.2 PEP 495 Transition Timeline & `fromutc()` <-> `_is_dst()` Bijection

#### A. ASCII Diagram

```text
  EU Directive 2000/84/EC — Europe/Athens (EET UTC+2 / EEST UTC+3)

  1. Spring Forward (Last Sunday of March, 01:00 UTC):
     UTC   :  ... 00:59:59 -------| 01:00:00 ------->
     Local :  ... 02:59:59 EET ---| [03:00..03:59 GAP] | 04:00:00 EEST --->
                                  | fold=0 -> EET (+2h)|
                                  | fold=1 -> EEST(+3h)|

  2. Fall Back (Last Sunday of October, 01:00 UTC):
     UTC   :  ... 00:30 ---- 00:59:59 | 01:00:00 ---- 01:30 ---- 01:59:59 | 02:00:00 --->
     Local :  ... 03:30 ---- 03:59:59 | 03:00:00 ---- 03:30 ---- 03:59:59 | 04:00:00 --->
              <--- EEST (+3h, fold=0) | <--- EET (+2h, fold=1) ---------> | EET (+2h, fold=0)
                   (first pass)       |       (second pass)               |
```

#### B. Mermaid Diagram

```mermaid
flowchart LR
    UTC["UTC Instant (fromutc)"] --> CHK{"start_utc <= utc < end_utc?"}
    CHK -->|"Yes (Mar 01:00Z .. Oct 01:00Z)"| EEST["local = utc + 3h\nfold = 0 (EEST)"]
    CHK -->|"No"| FOLD{"end_utc <= utc < end_utc + 1h?\n(Oct 01:00Z .. 02:00Z)"}
    FOLD -->|"Yes (Fall-Back 2nd Pass)"| EET1["local = utc + 2h\nfold = 1 (EET)"]
    FOLD -->|"No (Standard EET)"| EET0["local = utc + 2h\nfold = 0 (EET)"]
```

---

## 2. Proposed Changes by Workstream

### Workstream A — PEP 495 `_is_dst()` & Explicit `fromutc()` in `railmon/domain/timezone.py`

1. **[`railmon/domain/timezone.py`](../../../../railmon/domain/timezone.py):**
   - Add class-level helper `_transition_bounds_utc(cls, year: int) -> Tuple[datetime, datetime]` returning `(start_utc, end_utc)`:
     - `start_utc = datetime(year, 3, cls._last_sunday(year, 3), 1, 0)`
     - `end_utc = datetime(year, 10, cls._last_sunday(year, 10), 1, 0)`
   - Update `_is_dst(self, dt: Optional[datetime]) -> bool` to evaluate local wall time with full PEP 495 `dt.fold` semantics:
     - `if dt is None: return False`
     - `naive = dt.replace(tzinfo=None)`
     - `mar_gap_start = datetime(dt.year, 3, mar_sun, 3, 0)` / `mar_gap_end = datetime(dt.year, 3, mar_sun, 4, 0)`
     - `oct_fold_start = datetime(dt.year, 10, oct_sun, 3, 0)` / `oct_fold_end = datetime(dt.year, 10, oct_sun, 4, 0)`
     - If `naive < mar_gap_start`: return `False` (EET).
     - If `naive < mar_gap_end` (spring-forward gap): return `dt.fold == 1` (pre-transition EET for `fold=0`, post-transition EEST for `fold=1`).
     - If `naive < oct_fold_start`: return `True` (EEST).
     - If `naive < oct_fold_end` (fall-back ambiguous hour): return `dt.fold == 0` (first pass EEST for `fold=0`, second pass EET for `fold=1`).
     - Otherwise (`naive >= oct_fold_end`): return `False` (EET).
   - Override `fromutc(self, dt: datetime) -> datetime`:
     - Validate `isinstance(dt, datetime)` (`TypeError`) and `dt.tzinfo is self` (`ValueError`) per Python's `tzinfo.fromutc` contract.
     - Compute `utc_naive = dt.replace(tzinfo=None)` and `start_utc, end_utc = self._transition_bounds_utc(utc_naive.year)`.
     - If `start_utc <= utc_naive < end_utc`: return `(dt + self._STD + self._HOUR).replace(fold=0)`.
     - Compute `fold = 1 if end_utc <= utc_naive < (end_utc + self._HOUR) else 0`.
     - Return `(dt + self._STD).replace(fold=fold)`.
   - Keep `railmon/domain/timezone.py` 100% pure stdlib, explicit `__all__`, `mypy --strict` clean, and CC <= 15.

---

### Workstream B — Comprehensive Unit & Differential Parity Tests (`tests/test_timezone.py`)

1. **Create [`tests/test_timezone.py`](../../../../tests/test_timezone.py):**
   - **`TC-L1-01`** (`test_tc_l1_01_october_fallback_fold_disambiguation`): Verify local `03:00`–`03:59` on the last Sunday of October (`2025-10-26`, `2026-10-25`, `2027-10-31`) returns `EEST (+03:00)` for `fold=0` and `EET (+02:00)` for `fold=1`, and round-trips to distinct UTC instants (`00:30 UTC` vs `01:30 UTC`).
   - **`TC-L1-02`** (`test_tc_l1_02_fromutc_october_fallback_monotonic_and_bijective`): Step through `00:00 UTC` to `03:00 UTC` in 15-minute increments on the October transition Sunday; assert `utc.astimezone(AthensFallbackTZ())` produces exact local times, sets `fold=1` strictly on `[01:00 UTC, 02:00 UTC)`, and round-trips `local.astimezone(timezone.utc) == utc` for **every** instant (0-second error).
   - **`TC-L1-03`** (`test_tc_l1_03_march_spring_forward_gap_and_fromutc`): Verify `00:59:59 UTC -> 02:59:59 EET (fold=0)` and `01:00:00 UTC -> 04:00:00 EEST (fold=0)`, and verify gap local times `[03:00, 04:00)` follow PEP 495 (`fold=0 -> EET/+02:00`, `fold=1 -> EEST/+03:00`).
   - **`TC-L1-04`** (`test_tc_l1_04_fromutc_contract_validation_and_none_dt`): Verify `dst(None) == timedelta(0)`, `utcoffset(None) == timedelta(hours=2)`, `tzname(None) == "EET"`, and `fromutc()` raises `ValueError` when `dt.tzinfo is not self`.
   - **`TC-L1-05`** (`test_tc_l1_05_differential_parity_with_zoneinfo`): When `ZoneInfo("Europe/Athens")` is available in the test environment, assert `AthensFallbackTZ()` matches `ZoneInfo("Europe/Athens")` identically (`utcoffset`, `dst`, `tzname`, `fromutc`/`astimezone` hour, minute, and `fold`) across 2024–2028 transition windows.

---

### Workstream C — Documentation & Governance Sync

1. **[`docs/architecture/post-refactoring-engineering-and-governance-review.md`](../../../architecture/post-refactoring-engineering-and-governance-review.md):**
   - Update Finding `L-1` from `PLANNED` to **RESOLVED via `P2-11`** upon completion.
2. **[`docs/README.md`](../../../README.md):**
   - Update the `P2-11` entry from `[PLANNED]` to `[COMPLETED]` upon completion.

---

## 3. Verification Matrix & Acceptance Criteria

| Check ID | Command / Test | Pass Criteria |
|---|---|---|
| `TC-L1-01` | `python -m unittest tests/test_timezone.py -k "tc_l1_01"` | Ambiguous October `[03:00, 04:00)` distinguishes `fold=0` (`EEST +03:00`) from `fold=1` (`EET +02:00`). |
| `TC-L1-02` | `python -m unittest tests/test_timezone.py -k "tc_l1_02"` | `fromutc()` / `astimezone()` maps `[01:00 UTC, 02:00 UTC)` to `[03:00, 04:00) EET (fold=1)` with 100% lossless UTC round-trip. |
| `TC-L1-03` | `python -m unittest tests/test_timezone.py -k "tc_l1_03"` | March spring-forward transitions cleanly `02:59:59 EET -> 04:00:00 EEST` and obeys PEP 495 `fold` in the gap. |
| `TC-L1-04` | `python -m unittest tests/test_timezone.py -k "tc_l1_04"` | `None` arguments and invalid `fromutc()` `tzinfo` inputs follow stdlib `tzinfo` contracts. |
| `TC-L1-05` | `python -m unittest tests/test_timezone.py -k "tc_l1_05"` | Differential parity with `ZoneInfo("Europe/Athens")` across 2024–2028 transitions (skipped cleanly if `tzdata` is absent). |
| `TC-L1-06` | `python -m unittest tests/test_phase2_hardening.py tests/test_dedup_type_identity.py` + `scripts/check_architecture.py --strict` + `safety_ast_audit.py --strict` + `refactor_dedup_audit.py --strict` | 100% pass across existing GTFS-RT / dedup tests and **0** AST/safety/dedup violations. |

---

## 4. Atomic Commit Sequence

| # | Conventional Commit | Scope |
|---|---|---|
| 1 | `fix(domain): enforce PEP 495 fold and explicit fromutc() in AthensFallbackTZ (P2-11)` | Workstream A (`railmon/domain/timezone.py`) |
| 2 | `test(domain): add PEP 495 DST ambiguity, gap, and ZoneInfo parity tests for AthensFallbackTZ (P2-11)` | Workstream B (`tests/test_timezone.py`) |
| 3 | `docs(architecture,plans): mark L-1 / P2-11 AthensFallbackTZ DST ambiguity fix as resolved` | Workstream C (`docs/plans/fixes/p2/p2-11-l1-athens-fallback-tz-dst-ambiguity-plan.md`, `docs/architecture/post-refactoring-engineering-and-governance-review.md`, `docs/README.md`) |
