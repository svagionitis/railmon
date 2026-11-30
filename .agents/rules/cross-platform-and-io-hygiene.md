---
trigger: glob
globs: "**/railmon/**/*.py, **/scripts/**/*.py"
---

# Cross-Platform, `pathlib` & I/O Hygiene

Because `railmon` runs natively on Linux, macOS, and Windows with zero external runtime dependencies (except `windows-curses` on Win32), all filesystem, encoding, and timing code must be strictly cross-platform.

## 1. `pathlib.Path` & Explicit UTF-8 Encoding
- Prefer `pathlib.Path` over `os.path` string manipulation for path joining, suffix handling, and traversal checks.
- **Mandatory `encoding="utf-8"`:** Every `open()`, `Path.read_text()`, and `Path.write_text()` call on text files must pass `encoding="utf-8"` explicitly. Never rely on the platform default locale encoding (Windows defaults to `cp1252`, which breaks Greek station names and Unicode Braille output).
- **CSV Newline Handling:** Always pass `newline=""` alongside `encoding="utf-8"` when opening files for `csv.reader` or `csv.writer` to avoid doubled blank lines on Windows.

## 2. Atomic File Writes & Windows Lock Resilience
- When writing persistent output files (exports, GTFS-RT `.pb` feeds, config snapshots), write to a temporary file in the **same target directory** (`tempfile.mkstemp(dir=target.parent)`) and atomically swap via `os.replace(tmp_path, target)`.
- On Windows, wrap `os.replace()` with a short bounded retry loop on transient `PermissionError` caused by concurrent readers or antivirus scanners, and always unlink the temp file on failure.
- Validate user-supplied export filenames against path traversal (`..`), Windows reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`), and NTFS Alternate Data Streams (`:`).

## 3. Monotonic vs. Wall-Clock Time Discipline
- **Elapsed Time & Deadlines:** Always use `time.monotonic()` for timeouts, HTTP header deadlines, backoff timers, cache TTLs, rate limiters, and sensor-freeze/drop durations so NTP or DST clock jumps never corrupt logic.
- **Wall-Clock Timestamps:** Always use timezone-aware UTC (`datetime.now(timezone.utc)`) for database persistence, logs, and wire protocols (never naive `datetime.utcnow()`). Use [`railmon/domain/timezone.py`](../../railmon/domain/timezone.py) (`ATHENS_TZ`) for Greek local timetable presentation.
