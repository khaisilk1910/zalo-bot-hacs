"""Home Assistant 2026.11+ configuration and options flows for Zalo Bot."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlsplit

import probatio as vol
import requests
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import (
    CONF_ENABLE_NOTIFICATIONS,
    CONF_PASSWORD,
    CONF_USERNAME,
    CONF_ZALO_SERVER,
    DEFAULT_ENABLE_NOTIFICATIONS,
    DOMAIN,
)
from .diagnostics import fingerprint, log_event

_LOGGER = logging.getLogger(__name__)
REQUEST_TIMEOUT = 10


def _normalize_server_url(value: str) -> str:
    """Accept a server origin only, never paths, userinfo, queries or fragments."""
    value = value.strip()
    if not value.startswith(("http://", "https://")):
        value = f"http://{value}"
    value = value.rstrip("/")
    parts = urlsplit(value)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path not in ("", "/")
    ):
        raise ValueError("Invalid Zalo Server origin")
    try:
        port = parts.port
    except ValueError as err:
        raise ValueError("Invalid Zalo Server port") from err
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Invalid Zalo Server port")
    return value


def _validate_connection(server: str, username: str, password: str) -> None:
    """Validate credentials in HA's executor, never on the event loop."""
    try:
        response = requests.post(
            f"{server}/api/login",
            json={"username": username, "password": password},
            timeout=(3, REQUEST_TIMEOUT),
            allow_redirects=False,
        )
    except requests.RequestException as err:
        raise CannotConnect from err

    if response.status_code in (401, 403):
        raise InvalidAuth
    if response.status_code != 200:
        raise CannotConnect
    try:
        payload = response.json()
    except ValueError as err:
        raise CannotConnect from err
    if not isinstance(payload, dict):
        raise CannotConnect
    if payload.get("success") is not True:
        raise InvalidAuth


class CannotConnect(Exception):
    """Zalo Server is unavailable or did not return a valid login response."""


class InvalidAuth(Exception):
    """Zalo Server rejected the provided credentials."""


async def _async_check_connection(
    hass: Any, server: str, username: str, password: str, flow: str
) -> str | None:
    """Return an HA translation error key; keep credentials out of logs."""
    host_hash = fingerprint(urlsplit(server).hostname)
    log_event(logging.DEBUG, "config.connection_check", flow=flow, host_hash=host_hash)
    try:
        await hass.async_add_executor_job(_validate_connection, server, username, password)
    except CannotConnect:
        error = "cannot_connect"
    except InvalidAuth:
        error = "invalid_auth"
    except Exception:
        # Unexpected failures are actionable. No request bodies or passwords
        # are passed to the logger; traceback is available in HA debug logs.
        _LOGGER.exception("Unexpected error while validating Zalo Server configuration (%s)", flow)
        error = "unknown"
    else:
        log_event(logging.INFO, "config.connection_validated", flow=flow, host_hash=host_hash)
        return None
    log_event(logging.WARNING, "config.connection_failed", flow=flow, host_hash=host_hash, reason=error)
    return error


def _connection_schema(
    values: dict[str, Any], *, require_password: bool
) -> vol.Schema:
    """Build a valid HA form without exposing saved passwords in defaults."""
    fields: dict[Any, Any] = {
        vol.Required(
            CONF_ZALO_SERVER,
            default=values.get(CONF_ZALO_SERVER, "http://127.0.0.1:3000"),
        ): TextSelector(),
        vol.Required(
            CONF_USERNAME,
            default=values.get(CONF_USERNAME, "admin"),
        ): TextSelector(),
    }
    password_selector = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
    if require_password:
        fields[vol.Required(CONF_PASSWORD)] = password_selector
    else:
        fields[vol.Optional(CONF_PASSWORD)] = password_selector
    return vol.Schema(fields)


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create or reconfigure a single Zalo Server connection."""

    VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Create entry; no connectivity check runs during HA startup."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                server = _normalize_server_url(user_input[CONF_ZALO_SERVER])
            except (ValueError, TypeError):
                errors["base"] = "invalid_url"
            else:
                error = await _async_check_connection(
                    self.hass, server, user_input[CONF_USERNAME], user_input[CONF_PASSWORD], "setup"
                )
                if error:
                    errors["base"] = error
                else:
                    await self.async_set_unique_id(DOMAIN)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(
                        title="Zalo Bot",
                        data={
                            CONF_ZALO_SERVER: server,
                            CONF_USERNAME: user_input[CONF_USERNAME],
                            CONF_PASSWORD: user_input[CONF_PASSWORD],
                        },
                        options={
                            CONF_ENABLE_NOTIFICATIONS: user_input.get(
                                CONF_ENABLE_NOTIFICATIONS, DEFAULT_ENABLE_NOTIFICATIONS
                            )
                        },
                    )

        values = user_input or {}
        schema = _connection_schema(values, require_password=True)
        schema = schema.extend({
            vol.Optional(
                CONF_ENABLE_NOTIFICATIONS,
                default=values.get(CONF_ENABLE_NOTIFICATIONS, DEFAULT_ENABLE_NOTIFICATIONS),
            ): bool,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Edit endpoint/credentials through HA's standard Reconfigure action."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                server = _normalize_server_url(user_input[CONF_ZALO_SERVER])
            except (ValueError, TypeError):
                errors["base"] = "invalid_url"
            else:
                password = user_input.get(CONF_PASSWORD) or entry.data.get(CONF_PASSWORD, "")
                error = await _async_check_connection(
                    self.hass, server, user_input[CONF_USERNAME], password, "reconfigure"
                )
                if error:
                    errors["base"] = error
                else:
                    await self.async_set_unique_id(DOMAIN)
                    self._abort_if_unique_id_mismatch()
                    # Existing update listener performs exactly one reload.
                    # Do NOT use async_update_reload_and_abort with it.
                    return self.async_update_and_abort(
                        entry,
                        data_updates={
                            CONF_ZALO_SERVER: server,
                            CONF_USERNAME: user_input[CONF_USERNAME],
                            CONF_PASSWORD: password,
                        },
                    )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_connection_schema(user_input or dict(entry.data), require_password=False),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """HA attaches config_entry to the flow (do not assign it manually)."""
        return OptionsFlowHandler()


class OptionsFlowHandler(config_entries.OptionsFlow):
    """Change runtime preferences only, without network calls or re-auth."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Render the gear-icon form even when Zalo Server is offline."""
        if user_input is not None:
            options = dict(self.config_entry.options)
            options[CONF_ENABLE_NOTIFICATIONS] = bool(user_input[CONF_ENABLE_NOTIFICATIONS])
            log_event(
                logging.INFO, "config.options_saved",
                notifications_enabled=options[CONF_ENABLE_NOTIFICATIONS],
            )
            return self.async_create_entry(data=options)

        current = self.config_entry.options.get(
            CONF_ENABLE_NOTIFICATIONS,
            self.config_entry.data.get(CONF_ENABLE_NOTIFICATIONS, DEFAULT_ENABLE_NOTIFICATIONS),
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(CONF_ENABLE_NOTIFICATIONS, default=current): bool,
            }),
        )
