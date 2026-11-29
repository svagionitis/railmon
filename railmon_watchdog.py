"""Backwards-compatible shim re-exporting Layer 3 railmon.alerts."""

from typing import Dict

from railmon.domain._deprecation import warn_legacy_shim
from railmon.alerts import (
    _DARWIN_NOTIFICATION_SCRIPT,
    _MAX_NOTIFICATION_BODY_LEN,
    _MAX_NOTIFICATION_TITLE_LEN,
    _NoRedirectHandler,
    _STDLIB_URLOPEN,
    _WEBHOOK_DISCORD_HOSTS,
    _WEBHOOK_SLACK_HOSTS,
    _WEBHOOK_TELEGRAM_HOSTS,
    _WINDOWS_TOAST_PS_SCRIPT,
    _build_webhook_opener,
    _build_webhook_payload,
    _is_disallowed_webhook_ip,
    _redact_webhook_url,
    _resolve_webhook_format,
    _sanitize_notification_text,
    _validate_webhook_url,
    NotificationChannel,
    WatchAlertEvent,
    WatchConfig,
    WatchState,
    WatchTriggerType,
    WatchdogEvaluator,
    WebhookFormat,
    dispatch_desktop_notification,
    dispatch_terminal_bell,
    dispatch_webhook,
    format_watch_event_line,
    format_watch_ticker,
    matches_train_number,
    normalize_train_query,
    parse_notify_minutes,
    resolve_destination_station,
)


def dispatch_all_channels(
    config: WatchConfig, event: WatchAlertEvent
) -> Dict[NotificationChannel, bool]:
    """Dispatch event across configured channels using module-patchable hooks."""
    results: Dict[NotificationChannel, bool] = {}
    if config.enable_bell:
        results[NotificationChannel.BELL] = dispatch_terminal_bell()
    if config.enable_desktop:
        results[NotificationChannel.DESKTOP] = dispatch_desktop_notification(
            f"railmon: {event.headline}", event.message
        )
    if config.webhook_url:
        results[NotificationChannel.WEBHOOK] = dispatch_webhook(
            config.webhook_url,
            event,
            webhook_format=config.webhook_format,
            chat_id=config.webhook_chat_id,
        )
    return results

__all__ = [
    "NotificationChannel",
    "WatchAlertEvent",
    "WatchConfig",
    "WatchState",
    "WatchTriggerType",
    "WatchdogEvaluator",
    "WebhookFormat",
    "_DARWIN_NOTIFICATION_SCRIPT",
    "_MAX_NOTIFICATION_BODY_LEN",
    "_MAX_NOTIFICATION_TITLE_LEN",
    "_NoRedirectHandler",
    "_STDLIB_URLOPEN",
    "_WEBHOOK_DISCORD_HOSTS",
    "_WEBHOOK_SLACK_HOSTS",
    "_WEBHOOK_TELEGRAM_HOSTS",
    "_WINDOWS_TOAST_PS_SCRIPT",
    "_build_webhook_opener",
    "_build_webhook_payload",
    "_is_disallowed_webhook_ip",
    "_redact_webhook_url",
    "_resolve_webhook_format",
    "_sanitize_notification_text",
    "_validate_webhook_url",
    "dispatch_all_channels",
    "dispatch_desktop_notification",
    "dispatch_terminal_bell",
    "dispatch_webhook",
    "format_watch_event_line",
    "format_watch_ticker",
    "matches_train_number",
    "normalize_train_query",
    "parse_notify_minutes",
    "resolve_destination_station",
]

warn_legacy_shim("railmon_watchdog", "railmon.alerts")
