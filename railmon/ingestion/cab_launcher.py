"""Locomotive cab video stream URL validation and detached player launcher (Layer 3)."""

import logging
import os
import re
import shutil
import subprocess
import sys
from typing import Any, List, Optional, Tuple
import urllib.parse
import webbrowser

from railmon.domain.models import CabStreamInfo

logger = logging.getLogger("railmon.ingestion.cab_launcher")

def validate_stream_url(url: str) -> str:
    """Validate that stream URL strictly uses http or https scheme.

    Args:
        url: URL string to validate.

    Returns:
        Validated URL string.

    Raises:
        ValueError: If scheme is not http or https, or URL is malformed.
    """
    clean_url = (url or "").strip()
    if not clean_url:
        raise ValueError("Stream URL must not be empty.")
    parts = urllib.parse.urlsplit(clean_url)
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError(
            f"Insecure or invalid stream URL scheme: '{parts.scheme}'. Only http and https are allowed."
        )
    if not parts.netloc:
        raise ValueError(f"Invalid stream URL missing hostname: '{clean_url}'")
    return clean_url


def validate_cab_train_identifier(identifier: str) -> str:
    """Validate train number or identifier against command injection.

    Args:
        identifier: Train number or identifier string.

    Returns:
        Validated train number string.

    Raises:
        ValueError: If train number contains illegal characters or is empty.
    """
    clean_id = (identifier or "").strip()
    if not clean_id or not re.match(r"^[A-Za-z0-9\- ]{1,32}$", clean_id):
        raise ValueError(
            f"Invalid train identifier: '{identifier}'. Must be 1-32 alphanumeric characters, dashes, or spaces."
        )
    return clean_id


# Backward-compatible alias (distinct from railmon.storage.exporters.sanitize_train_identifier)
sanitize_train_identifier = validate_cab_train_identifier


def detect_video_player(preferred_player: Optional[str] = None) -> Tuple[str, Optional[str]]:
    """Detect available media player executable in prioritized order.

    Priority:
        1. Preferred override (preferred_player or RAILMON_PLAYER env var)
        2. mpv
        3. ffplay
        4. vlc
        5. browser fallback

    Returns:
        Tuple of (player_name, binary_path). If player is browser, binary_path is None.
    """
    override = preferred_player or os.environ.get("RAILMON_PLAYER")
    if override:
        clean_override = override.strip()
        if clean_override.lower() == "browser":
            return ("browser", None)
        path = shutil.which(clean_override)
        if path:
            return (clean_override.lower(), path)
        if os.path.isfile(clean_override) and os.access(clean_override, os.X_OK):
            return (os.path.basename(clean_override).lower(), clean_override)

    for player in ("mpv", "ffplay", "vlc"):
        path = shutil.which(player)
        if path:
            return (player, path)

    return ("browser", None)


def build_player_command(
    player_name: str,
    binary_path: Optional[str],
    playlist_url: str,
    train_number: str,
) -> List[str]:
    """Construct argument list for external media player execution.

    Args:
        player_name: Name of player ('mpv', 'ffplay', 'vlc', or custom).
        binary_path: Resolved binary path or command name.
        playlist_url: Validated HLS playlist URL.
        train_number: Clean train number string.

    Returns:
        List of command arguments.
    """
    exe = binary_path or player_name
    title = f"railmon: {train_number} Forward Cab View"
    p_lower = player_name.lower()

    if "mpv" in p_lower:
        return [
            exe,
            f"--title={title}",
            "--geometry=960x540-20+40",
            "--no-terminal",
            "--force-window=yes",
            "--ontop",
            "--",
            playlist_url,
        ]
    elif "ffplay" in p_lower:
        return [
            exe,
            "-window_title",
            title,
            "-autoexit",
            "-loglevel",
            "error",
            "-x",
            "960",
            "-y",
            "540",
            "-i",
            playlist_url,
        ]
    elif "vlc" in p_lower:
        return [
            exe,
            f"--meta-title={title}",
            "--play-and-exit",
            "--video-on-top",
            "--",
            playlist_url,
        ]
    else:
        return [exe, "--", playlist_url]


def launch_detached_player(
    cmd_args: List[str],
    is_windows: Optional[bool] = None,
) -> subprocess.Popen[Any]:
    """Launch a media player subprocess fully detached from the terminal session.

    Args:
        cmd_args: List of command arguments.
        is_windows: Optional platform override (defaults to sys.platform == 'win32').

    Returns:
        Running subprocess.Popen instance.
    """
    if is_windows is None:
        is_windows = (sys.platform == "win32")

    if is_windows:
        detached_flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
        return subprocess.Popen(
            cmd_args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=detached_flags,
            close_fds=True,
        )
    else:
        return subprocess.Popen(
            cmd_args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )


def launch_cab_stream(
    stream_info: CabStreamInfo,
    preferred_player: Optional[str] = None,
) -> Tuple[bool, str, str]:
    """Orchestrate player detection, validation, and detached playback launch.

    Args:
        stream_info: Populated CabStreamInfo with valid playlist URL.
        preferred_player: Optional player executable name or 'browser'.

    Returns:
        Tuple of (success: bool, player_name: str, message: str).
    """
    if not stream_info.has_stream or not stream_info.playlist_url:
        return (False, "none", stream_info.error_message or "No stream available.")

    try:
        url = validate_stream_url(stream_info.playlist_url)
        train_num = validate_cab_train_identifier(stream_info.train_number)
    except ValueError as exc:
        return (False, "invalid", str(exc))

    player_name, binary_path = detect_video_player(preferred_player)

    if player_name == "browser":
        try:
            opened = webbrowser.open(url)
            if opened:
                return (True, "browser", f"Opened stream in default web browser for train {train_num}.")
            return (False, "browser", "Failed to launch default web browser.")
        except Exception as exc:
            return (False, "browser", f"Web browser launch error: {str(exc)}")

    try:
        cmd = build_player_command(player_name, binary_path, url, train_num)
        launch_detached_player(cmd)
        return (True, player_name, f"Launched {player_name} for train {train_num}.")
    except Exception as exc:
        try:
            webbrowser.open(url)
            return (True, "browser", f"Player '{player_name}' failed ({exc}); fell back to web browser.")
        except Exception:
            return (False, player_name, f"Failed to execute '{player_name}': {str(exc)}")


