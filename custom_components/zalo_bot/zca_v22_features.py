"""Opt-in Home Assistant action adapters for zca-js v2.2.0.

All network I/O occurs in executor jobs after an explicit service call. There
is no Zalo request during integration import or startup.
"""
from __future__ import annotations

from functools import partial
from typing import Any

import requests
from homeassistant.exceptions import HomeAssistantError

_session: requests.Session | None = None
_server: str | None = None


def set_globals(session: requests.Session | None, server: str | None) -> None:
    """Receive the shared lazy-auth session from async_setup_entry/unload."""
    global _session, _server
    _session = session
    _server = server


def make_handler(endpoint: str, fields: dict[str, str]):
    """Build a Home Assistant service handler with a fixed endpoint/field map."""
    async def handler(hass, call, _zalo_login):
        if _session is None or not _server:
            raise HomeAssistantError("Zalo Bot chưa được cấu hình")
        payload: dict[str, Any] = {"accountSelection": call.data["account_selection"]}
        for local_field, server_field in fields.items():
            if local_field in call.data:
                payload[server_field] = call.data[local_field]
        # TimeoutSession performs lazy authentication and retries one 401.
        # Never block HA's event loop, including when Zalo Server is offline.
        response = await hass.async_add_executor_job(
            partial(_session.post, f"{_server}/api/{endpoint}ByAccount", json=payload)
        )
        try:
            return response.json()
        except ValueError as err:
            raise HomeAssistantError("Zalo Server trả về JSON không hợp lệ") from err

    return handler
