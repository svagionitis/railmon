"""Structured logging setup and async-signal-safe shutdown handlers (Layer 2 pure stdlib)."""

import contextlib
import logging
import logging.handlers
import os
import signal
import sys
import threading
from typing import Any, Dict, Generator, List, Optional

LOG_FORMAT = "%(asctime)s [%(levelname)s] [%(threadName)s] %(name)s: %(message)s"
MAX_LOG_BYTES = 10_485_760  # 10 MB
BACKUP_COUNT = 3


def resolve_default_log_path() -> str:
    """Determine platform-standard persistent log file destination."""
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data or not local_app_data.strip():
            local_app_data = os.path.expanduser(r"~\AppData\Local")
        return os.path.join(local_app_data.strip(), "railmon", "logs", "railmon.log")

    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state and xdg_state.strip():
        base_dir = os.path.abspath(xdg_state.strip())
    else:
        base_dir = os.path.expanduser("~/.local/state")
    return os.path.join(base_dir, "railmon", "railmon.log")


def _ensure_secure_log_path(log_path: str) -> bool:
    """Create parent directories and enforce 0700/0600 POSIX permissions without umask races."""
    try:
        log_dir = os.path.dirname(os.path.abspath(log_path))
        if not os.path.exists(log_dir):
            os.makedirs(log_dir, mode=0o700, exist_ok=True)
            if sys.platform != "win32":
                try:
                    os.chmod(log_dir, 0o700)
                except OSError:
                    pass

        if sys.platform != "win32":
            if not os.path.exists(log_path):
                flags = os.O_CREAT | os.O_WRONLY | os.O_APPEND
                fd = os.open(log_path, flags, 0o600)
                os.close(fd)
            try:
                os.chmod(log_path, 0o600)
            except OSError:
                pass
        return True
    except OSError:
        return False


def setup_logging(
    log_file: Optional[str] = None,
    log_level: str = "INFO",
    is_tui: bool = False,
    enable_console: bool = False,
) -> logging.Logger:
    """Configure structured logging hierarchy for railmon."""
    railmon_logger = logging.getLogger("railmon")
    numeric_level = getattr(logging, log_level.upper(), logging.INFO)
    railmon_logger.setLevel(numeric_level)
    railmon_logger.propagate = False

    for h in list(railmon_logger.handlers):
        railmon_logger.removeHandler(h)
        h.close()

    target_path = os.path.abspath(log_file) if log_file else resolve_default_log_path()
    try:
        if _ensure_secure_log_path(target_path):
            formatter = logging.Formatter(LOG_FORMAT)
            file_handler = logging.handlers.RotatingFileHandler(
                target_path,
                maxBytes=MAX_LOG_BYTES,
                backupCount=BACKUP_COUNT,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            file_handler.setLevel(numeric_level)
            railmon_logger.addHandler(file_handler)

            if sys.platform != "win32" and os.path.exists(target_path):
                try:
                    os.chmod(target_path, 0o600)
                except OSError:
                    pass
    except OSError:
        pass

    if not railmon_logger.handlers:
        railmon_logger.addHandler(logging.NullHandler())

    if enable_console and not is_tui:
        console_handler = logging.StreamHandler(sys.stderr)
        formatter = logging.Formatter(LOG_FORMAT)
        console_handler.setFormatter(formatter)
        console_handler.setLevel(numeric_level)
        railmon_logger.addHandler(console_handler)

    return railmon_logger


@contextlib.contextmanager
def install_signal_handlers(
    stop_event: Optional[threading.Event] = None,
) -> Generator[threading.Event, None, None]:
    """Register SIGINT, SIGTERM, and POSIX SIGHUP handlers to set a shared stop_event."""
    event = stop_event or threading.Event()

    if threading.current_thread() is not threading.main_thread():
        yield event
        return

    signals_to_trap: List[int] = [signal.SIGINT, signal.SIGTERM]
    if sys.platform != "win32" and hasattr(signal, "SIGHUP"):
        signals_to_trap.append(getattr(signal, "SIGHUP"))

    previous_handlers: Dict[int, Any] = {}

    def _handle_signal(signum: int, _frame: Any) -> None:
        # Strictly async-signal-safe: never acquire logging locks inside a signal handler.
        if event.is_set() and signum == signal.SIGINT:
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            raise KeyboardInterrupt
        event.set()

    for sig in signals_to_trap:
        try:
            previous_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _handle_signal)
        except (OSError, ValueError):
            pass

    try:
        yield event
    finally:
        for sig, prev in previous_handlers.items():
            try:
                signal.signal(sig, prev)
            except (OSError, ValueError):
                pass


def is_tty_supported() -> bool:
    """Validate whether stdout supports interactive full-screen curses rendering.

    Returns:
        bool: True if sys.stdout is an interactive terminal with an active TTY;
              False if redirected to a pipe, regular file, or null device.
    """
    return bool(hasattr(sys.stdout, "isatty") and sys.stdout.isatty())
