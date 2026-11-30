"""Privacy-safe observability for Home Assistant Zalo Bot HTTP/service calls."""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

LOGGER = logging.getLogger('custom_components.zalo_bot.diagnostics')
_RE_URL = re.compile(r'https?://\S+', re.IGNORECASE)
_RE_SECRET = re.compile(r"([\"']?\b(?:password|passwd|token|cookie|secret|authorization|api[_-]?key)\b[\"']?\s*[:=]\s*)([\"']?)([^\s,}\]\"']+)([\"']?)", re.IGNORECASE)
_RE_PERSONAL_ID = re.compile(r'(?<![A-Za-z0-9])\d{10,}(?![A-Za-z0-9])')
_RE_EMAIL = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')
_RE_QR = re.compile(r'data:image/[^;\s]+;base64,[A-Za-z0-9+/=]+', re.IGNORECASE)


def safe_text(value: Any) -> str:
    """Strip URLs and secret assignments from error text, without logging content."""
    value = _RE_URL.sub('[redacted-url]', str(value or ''))
    value = _RE_QR.sub('[redacted-qr]', value)
    value = _RE_SECRET.sub(r'\1\2[redacted]\4', value)
    value = _RE_EMAIL.sub('[redacted-email]', value)
    value = _RE_PERSONAL_ID.sub('[redacted-id]', value)
    return value.replace('\r', ' ').replace('\n', ' ')[:600]


def fingerprint(value: Any) -> str | None:
    """Short stable identifier; no raw chat/account IDs in logs."""
    if value is None or value == '':
        return None
    return hashlib.sha256(str(value).encode()).hexdigest()[:12]


def payload_summary(payload: Any) -> dict[str, Any]:
    """Log metadata only; never log message, passwords, URLs or attachments."""
    if not isinstance(payload, dict):
        return {}
    result: dict[str, Any] = {}
    for key in (
        'threadId', 'thread_id', 'userId', 'user_id', 'ownId', 'own_id',
        'groupId', 'group_id', 'accountSelection', 'account_selection'
    ):
        if payload.get(key) is not None:
            result[f'{key}_hash'] = fingerprint(payload[key])
    msg = payload.get('message')
    if isinstance(msg, dict):
        msg = msg.get('msg')
    if isinstance(msg, str):
        result['message_chars'] = len(msg)
    if payload.get('ttl') is not None:
        result['ttl'] = str(payload['ttl'])[:24]
    if payload.get('type') is not None:
        result['thread_type'] = str(payload['type'])[:24]
    if payload.get('accountSelection') is not None:
        result['account_selection_set'] = True
    return result


def log_event(level: int, event: str, **fields: Any) -> None:
    if not LOGGER.isEnabledFor(level):
        return
    # Key/value fields remain grep-able in Home Assistant log output.
    formatted = ' '.join(f'{k}={safe_text(v)!r}' for k, v in fields.items() if v is not None)
    LOGGER.log(level, '%s %s', event, formatted)


async def async_get_config_entry_diagnostics(hass: Any, entry: Any) -> dict[str, Any]:
    """Support HA's Download diagnostics UI without exposing private Zalo data.

    Build a strict allow-list: never serialize config entry credentials, HTTP
    responses, account lists, QR codes or message bodies into diagnostics.
    """
    from urllib.parse import urlsplit

    from .const import CONF_ENABLE_NOTIFICATIONS, CONF_ZALO_SERVER, CONF_USERNAME, DOMAIN

    config = {**entry.data, **entry.options}
    address = urlsplit(str(config.get(CONF_ZALO_SERVER, "")))
    try:
        port = address.port
    except ValueError:
        port = None
    coordinators = hass.data.get(DOMAIN, {}).get("_coordinators", {})
    coordinator = coordinators.get(entry.entry_id) if isinstance(coordinators, dict) else None
    status: dict[str, Any] = {"polling_started": False}
    if coordinator is not None:
        status = {
            "polling_started": bool(coordinator.has_checked),
            "server_reachable": bool(coordinator.server_reachable),
            "authenticated": bool(coordinator.login_success),
            "accounts_available": bool(coordinator.accounts_available),
            "account_count": coordinator.data.get("total")
            if coordinator.accounts_available else None,
            "last_check": coordinator.last_check,
            "last_error_code": coordinator.last_error,
        }
    return {
        "integration": DOMAIN,
        "entry_id_hash": fingerprint(entry.entry_id),
        "entry_state": str(entry.state),
        "server": {
            "protocol": address.scheme,
            "hostname_hash": fingerprint(address.hostname),
            "port": port,
        },
        "username_hash": fingerprint(config.get(CONF_USERNAME)),
        "notifications_enabled": bool(config.get(CONF_ENABLE_NOTIFICATIONS, True)),
        "connectivity": status,
    }
