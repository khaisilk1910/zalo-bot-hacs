"""Privacy-safe observability for Home Assistant Zalo Bot HTTP/service calls."""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

LOGGER = logging.getLogger('custom_components.zalo_bot.diagnostics')
_RE_URL = re.compile(r'https?://\S+', re.IGNORECASE)
_RE_SECRET = re.compile(r'\b(password|passwd|token|cookie|secret|authorization|api[_-]?key)\b\s*[:=]\s*\S+', re.IGNORECASE)


def safe_text(value: Any) -> str:
    """Strip URLs and secret assignments from error text, without logging content."""
    value = _RE_URL.sub('[redacted-url]', str(value or ''))
    value = _RE_SECRET.sub(r'\1=[redacted]', value)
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
    for key in ('threadId', 'userId', 'ownId', 'groupId'):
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
