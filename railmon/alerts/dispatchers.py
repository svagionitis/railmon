"""Safe OS desktop notifications, terminal bell, and SSRF-hardened webhooks (Layer 3)."""

from __future__ import annotations

import html
import ipaddress
import json
import logging
import os
import re
import socket
import ssl
import subprocess
import sys
from typing import Any, Dict, FrozenSet, List, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request

from railmon.alerts.evaluator import (
    NotificationChannel,
    WatchAlertEvent,
    WatchConfig,
    WatchTriggerType,
    WebhookFormat,
)

logger = logging.getLogger("railmon.watchdog")

_STDLIB_URLOPEN = urllib.request.urlopen
_WEBHOOK_TELEGRAM_HOSTS: FrozenSet[str] = frozenset({"api.telegram.org"})
_WEBHOOK_DISCORD_HOSTS: FrozenSet[str] = frozenset({"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"})
_WEBHOOK_SLACK_HOSTS: FrozenSet[str] = frozenset({"hooks.slack.com"})

_MAX_NOTIFICATION_TITLE_LEN: int = 256
_MAX_NOTIFICATION_BODY_LEN: int = 1024

_DARWIN_NOTIFICATION_SCRIPT: Tuple[str, ...] = (
    "on run argv",
    '  display notification (item 2 of argv) with title (item 1 of argv) subtitle "railmon"',
    "end run",
)

_WINDOWS_TOAST_PS_SCRIPT: str = (
    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
    "ContentType = WindowsRuntime] > $null; "
    "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
    "$textNodes = $template.GetElementsByTagName('text'); "
    "$textNodes.Item(0).AppendChild("
    "$template.CreateTextNode([string]$env:RAILMON_NOTIFY_TITLE)) > $null; "
    "$textNodes.Item(1).AppendChild("
    "$template.CreateTextNode([string]$env:RAILMON_NOTIFY_MSG)) > $null; "
    "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('railmon'); "
    "$notification = [Windows.UI.Notifications.ToastNotification]::new($template); "
    "$notifier.Show($notification);"
)


def _sanitize_notification_text(
    text: Any,
    max_len: int,
    allow_newlines: bool = False,
) -> str:
    """Strip NUL and disallowed control characters and bound notification length."""
    raw = "" if text is None else str(text)
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")

    cleaned_chars: List[str] = []
    for ch in normalized:
        code = ord(ch)
        if code == 0 or code == 0x7F or (0x80 <= code <= 0x9F):
            continue
        if code < 0x20:
            if allow_newlines and ch in ("\n", "\t"):
                cleaned_chars.append(ch)
            elif ch in ("\n", "\t"):
                cleaned_chars.append(" ")
            continue
        cleaned_chars.append(ch)

    cleaned = "".join(cleaned_chars)
    if not allow_newlines:
        cleaned = " ".join(cleaned.split())
    else:
        cleaned = cleaned.strip()

    if len(cleaned) > max_len:
        return cleaned[: max(0, max_len - 3)] + "..."
    return cleaned


def dispatch_terminal_bell() -> None:
    """Emit an audible terminal bell escape character to stdout."""
    try:
        sys.stdout.write("\a")
        sys.stdout.flush()
    except (OSError, ValueError) as exc:
        logger.debug("Terminal bell write skipped: %s", exc)

    # Windows console alert beep fallback
    if sys.platform == "win32":
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except (ImportError, OSError, RuntimeError) as exc:
            logger.debug("Windows console beep unavailable: %s", exc)


def dispatch_desktop_notification(title: str, message: str) -> bool:
    """Dispatch a native desktop notification across Windows, macOS, or Linux.

    Zero third-party dependencies: passes notification text strictly out-of-band
    (argv after '--' on Linux/macOS, child environment variables on Windows) so
    untrusted telemetry can never be interpreted as code or CLI flags.
    """
    safe_title = _sanitize_notification_text(
        title, max_len=_MAX_NOTIFICATION_TITLE_LEN, allow_newlines=False
    )
    safe_msg = _sanitize_notification_text(
        message, max_len=_MAX_NOTIFICATION_BODY_LEN, allow_newlines=True
    )
    system = sys.platform

    try:
        if system.startswith("linux") or "bsd" in system:
            subprocess.Popen(
                [
                    "notify-send",
                    "-a",
                    "railmon",
                    "-i",
                    "dialog-information",
                    "--",
                    safe_title,
                    safe_msg,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True

        if system == "darwin":
            cmd: List[str] = ["osascript"]
            for stmt in _DARWIN_NOTIFICATION_SCRIPT:
                cmd.extend(["-e", stmt])
            cmd.extend(["--", safe_title, safe_msg])
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True

        if system == "win32":
            child_env = os.environ.copy()
            child_env["RAILMON_NOTIFY_TITLE"] = safe_title
            child_env["RAILMON_NOTIFY_MSG"] = safe_msg
            popen_kwargs: Dict[str, Any] = {
                "env": child_env,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if create_no_window:
                popen_kwargs["creationflags"] = create_no_window
            subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    _WINDOWS_TOAST_PS_SCRIPT,
                ],
                **popen_kwargs,
            )
            return True

    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        logger.debug("Desktop notification dispatch failed: %s", exc)
    return False


def _redact_webhook_url(url: str) -> str:
    """Return scheme://host[:port]/<redacted> so webhook tokens never leak into logs."""
    try:
        parsed = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return "<redacted-url>"
    scheme = (parsed.scheme or "").lower()
    host = parsed.hostname or "<unknown>"
    if ":" in host and not host.startswith("["):
        host_fmt = f"[{host}]"
    else:
        host_fmt = host
    try:
        port_part = f":{parsed.port}" if parsed.port is not None else ""
    except ValueError:
        port_part = ""
    if scheme:
        return f"{scheme}://{host_fmt}{port_part}/<redacted>"
    return "<redacted-url>"


def _is_disallowed_webhook_ip(
    ip_obj: Union[ipaddress.IPv4Address, ipaddress.IPv6Address],
) -> bool:
    """Return True if IP address is private, loopback, link-local, or otherwise non-global."""
    target: Union[ipaddress.IPv4Address, ipaddress.IPv6Address] = ip_obj
    if isinstance(target, ipaddress.IPv6Address) and target.ipv4_mapped is not None:
        target = target.ipv4_mapped
    return bool(
        target.is_private
        or target.is_loopback
        or target.is_link_local
        or target.is_multicast
        or target.is_reserved
        or target.is_unspecified
    )


def _validate_webhook_url(url: str) -> str:
    """Validate outbound webhook URL against SSRF, non-HTTPS schemes, and private targets.

    Raises:
        ValueError: If URL uses a disallowed scheme, embeds credentials, or resolves to
            a private/loopback/link-local/reserved IP address.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Webhook URL must be a non-empty string")

    clean_url = url.strip()
    if any(ch in clean_url for ch in ("\r", "\n", "\x00")):
        raise ValueError("Webhook URL contains illegal control characters")

    parsed = urllib.parse.urlsplit(clean_url)
    scheme = (parsed.scheme or "").lower()
    if scheme != "https":
        raise ValueError(
            f"Unsupported webhook URL scheme '{scheme}'; only 'https' is permitted"
        )

    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Webhook URL must not contain embedded userinfo credentials")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("Webhook URL is missing a hostname")

    try:
        port = parsed.port or 443
    except ValueError as exc:
        raise ValueError("Webhook URL has an invalid port") from exc

    # Reject literal disallowed IP addresses directly
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_disallowed_webhook_ip(literal_ip):
            raise ValueError(
                f"Webhook target IP '{literal_ip}' is in a disallowed private/local range"
            )
        return clean_url

    # Resolve domain name and verify all returned A/AAAA addresses are globally routable
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"Unable to resolve webhook hostname '{hostname}': {exc}") from exc

    if not addr_infos:
        raise ValueError(f"Webhook hostname '{hostname}' resolved to no addresses")

    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        raw_ip = str(sockaddr[0]).split("%", 1)[0]
        resolved_ip = ipaddress.ip_address(raw_ip)
        if _is_disallowed_webhook_ip(resolved_ip):
            raise ValueError(
                f"Webhook hostname '{hostname}' resolved to disallowed IP '{resolved_ip}'"
            )

    return clean_url


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Disable all HTTP 3xx redirects for outbound webhook delivery (prevents SSRF/token leak)."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Optional[urllib.request.Request]:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "HTTP redirects are disabled for outbound webhooks",
            headers,
            fp,
        )


def _build_webhook_opener() -> urllib.request.OpenerDirector:
    """Create a hardened HTTPS-only, no-redirect URL opener for outbound webhooks."""
    ssl_ctx = ssl.create_default_context()
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl_ctx),
        _NoRedirectHandler(),
    )


def _resolve_webhook_format(config: WatchConfig) -> WebhookFormat:
    """Auto-detect webhook payload dialect from exact URL hostname when set to AUTO."""
    if config.webhook_format != WebhookFormat.AUTO:
        return config.webhook_format

    raw_url = (config.webhook_url or "").strip()
    try:
        hostname = (urllib.parse.urlsplit(raw_url).hostname or "").lower()
    except ValueError:
        return WebhookFormat.GENERIC

    if hostname in _WEBHOOK_TELEGRAM_HOSTS:
        return WebhookFormat.TELEGRAM
    if hostname in _WEBHOOK_DISCORD_HOSTS:
        return WebhookFormat.DISCORD
    if hostname in _WEBHOOK_SLACK_HOSTS:
        return WebhookFormat.SLACK
    return WebhookFormat.GENERIC


def _build_webhook_payload(
    config: WatchConfig,
    event: WatchAlertEvent,
    fmt: WebhookFormat,
    url: str,
) -> Dict[str, Any]:
    """Construct provider-specific webhook JSON payload with safe markup escaping."""
    if fmt == WebhookFormat.TELEGRAM:
        chat_id = config.webhook_chat_id
        if not chat_id and "?" in url:
            parsed = urllib.parse.urlsplit(url)
            qs = urllib.parse.parse_qs(parsed.query)
            chat_id = qs.get("chat_id", [None])[0]

        speed_str = f"{event.current_speed_kmh:.1f}"
        delay_str = f"{int(event.current_delay_min):+d}"
        safe_headline = html.escape(event.headline, quote=False)
        safe_message = html.escape(event.message, quote=False)
        text = (
            f"🚆 <b>railmon watch: {safe_headline}</b>\n\n"
            f"{safe_message}\n"
            f"<code>Speed: {speed_str} km/h | Delay: {delay_str}m</code>"
        )
        payload: Dict[str, Any] = {
            "text": text,
            "parse_mode": "HTML",
        }
        if chat_id:
            payload["chat_id"] = chat_id
        return payload

    if fmt == WebhookFormat.DISCORD:
        is_warn = "DELAY" in event.trigger_type.value.upper() or "LOST" in event.trigger_type.value.upper()
        color = 0xE67E22 if is_warn else 0x2ECC71
        return {
            "username": "railmon",
            "embeds": [
                {
                    "title": f"🚆 {event.headline}",
                    "description": event.message,
                    "color": color,
                    "fields": [
                        {"name": "Speed", "value": f"{event.current_speed_kmh:.1f} km/h", "inline": True},
                        {"name": "Delay", "value": f"{int(event.current_delay_min):+d} min", "inline": True},
                    ],
                    "footer": {"text": "Hellenic Railways Live Telemetry"},
                }
            ],
        }

    if fmt == WebhookFormat.SLACK:
        return {
            "text": (
                f"🚆 *{event.headline}*\n"
                f"{event.message} (Speed: {event.current_speed_kmh:.1f} km/h, "
                f"Delay: {int(event.current_delay_min):+d}m)"
            ),
        }

    return event.to_dict()


def dispatch_webhook(config: WatchConfig, event: WatchAlertEvent) -> bool:
    """Deliver outbound JSON push notification to a validated HTTPS webhook endpoint."""
    if not config.webhook_url:
        return False

    redacted_url = _redact_webhook_url(config.webhook_url)
    try:
        url = _validate_webhook_url(config.webhook_url)
    except ValueError as exc:
        logger.warning("Rejected unsafe outbound webhook %s: %s", redacted_url, exc)
        return False

    fmt = _resolve_webhook_format(config)
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "railmon-watchdog/1.0",
    }
    if config.webhook_token:
        headers["Authorization"] = f"Bearer {config.webhook_token}"

    payload = _build_webhook_payload(config, event, fmt, url)

    try:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        if urllib.request.urlopen is _STDLIB_URLOPEN:
            opener = _build_webhook_opener()
            with opener.open(req, timeout=5.0) as resp:
                return bool(200 <= resp.status < 300)
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return bool(200 <= resp.status < 300)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning(
            "Outbound webhook POST to %s failed: %s",
            redacted_url,
            type(exc).__name__,
        )
        return False


def dispatch_all_channels(
    config: WatchConfig,
    event: WatchAlertEvent,
) -> Dict[NotificationChannel, bool]:
    """Multiplex event delivery across all active alert channels."""
    results: Dict[NotificationChannel, bool] = {}

    if config.enable_bell:
        dispatch_terminal_bell()
        results[NotificationChannel.BELL] = True

    if config.enable_desktop:
        ok = dispatch_desktop_notification(event.headline, event.message)
        results[NotificationChannel.DESKTOP] = ok

    if config.webhook_url:
        ok = dispatch_webhook(config, event)
        results[NotificationChannel.WEBHOOK] = ok

    return results


# ==============================================================================
# Console Presentation & Formatting Utilities
# ==============================================================================

def format_watch_event_line(event: WatchAlertEvent, ascii_mode: bool = False) -> str:
    """Format single alert event for log stream or CLI display."""
    icon = "[!]" if ("DELAY" in event.trigger_type.value.upper() or "LOST" in event.trigger_type.value.upper()) else "[*]"
    if not ascii_mode:
        if event.trigger_type == WatchTriggerType.DEPARTURE:
            icon = "🚀"
        elif event.trigger_type == WatchTriggerType.ARRIVAL:
            icon = "🏁"
        elif "DELAY" in event.trigger_type.value.upper():
            icon = "⚠️"
        elif "PROXIMITY" in event.trigger_type.value.upper():
            icon = "📍"
        elif event.trigger_type == WatchTriggerType.SENSOR_FROZEN:
            icon = "❄️"
        elif event.trigger_type == WatchTriggerType.TELEMETRY_LOST:
            icon = "❌"

    return f"{event.timestamp} {icon} {event.headline} — {event.message}"


def format_watch_ticker(
    config: WatchConfig,
    state: WatchState,
    pos: Optional[Any],
    ascii_mode: bool = False,
) -> str:
    """Generate a compact multi-line ASCII/UTF-8 status panel for interactive terminal display."""
    spd = f"{pos.speed:.1f} km/h" if pos and getattr(pos, "speed", None) is not None else "0.0 km/h"
    dly_val = int(pos.delay) if pos and getattr(pos, "delay", None) is not None else 0
    dly = f"+{dly_val}m" if dly_val > 0 else (f"{dly_val}m" if dly_val < 0 else "0m")

    status_tag = "ACTIVE (En Route)" if state.has_departed else "WAITING DEPARTURE"
    if state.arrival_alert_fired:
        status_tag = "ARRIVED AT DESTINATION"
    elif state.sensor_frozen_fired:
        status_tag = "SENSOR FROZEN"
    elif state.telemetry_lost_fired:
        status_tag = "TELEMETRY LOST"

    dest_str = config.destination_name or config.destination_station or "Not specified"
    route_str = state.route_name or "Hellenic Rail Network"
    next_stn = state.next_station or "—"

    box_h = "-" if ascii_mode else "═"
    box_v = "|" if ascii_mode else "║"

    lines = [
        f"+{box_h * 68}+",
        f"{box_v} RAILMON WATCHDOG: TRAIN {config.train_number:<12} Status: {status_tag:<21} {box_v}",
        f"+{box_h * 68}+",
        f"{box_v} Route:        {route_str:<51} {box_v}",
        f"{box_v} Destination:  {dest_str:<51} {box_v}",
        f"{box_v} Next Station: {next_stn:<51} {box_v}",
        f"{box_v} Speed:        {spd:<15} Delay: {dly:<30} {box_v}",
        f"{box_v} Alerts Fired: {state.total_alerts_dispatched:<15} Bell: {'ON' if config.enable_bell else 'OFF':<9} Desktop: {'ON' if config.enable_desktop else 'OFF':<14} {box_v}",
        f"+{box_h * 68}+",
    ]
    return "\n".join(lines)

