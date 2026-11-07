"""Connectivity entities for Zalo Server, refreshed only after HA starts."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
import logging
from typing import Any

import aiohttp
from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import EVENT_HOMEASSISTANT_STARTED, HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from . import get_device_info
from .const import CONF_PASSWORD, CONF_USERNAME, CONF_ZALO_SERVER, DOMAIN
from .diagnostics import fingerprint, log_event

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(minutes=1)
_EMPTY = {"logged_in": False, "total": 0, "accounts": []}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Create local entities without waiting for the external Zalo Server."""
    config = hass.data[DOMAIN][entry.entry_id]
    coordinator = ZaloLoginCoordinator(
        hass,
        str(config.get(CONF_ZALO_SERVER) or "").rstrip("/"),
        str(config.get(CONF_USERNAME) or ""),
        str(config.get(CONF_PASSWORD) or ""),
    )
    hass.data[DOMAIN].setdefault("_coordinators", {})[entry.entry_id] = coordinator
    async_add_entities(
        [ZaloLoginBinarySensor(coordinator, entry), ZaloServerBinarySensor(coordinator, entry)]
    )

    @callback
    def start_initial_refresh(_event=None) -> None:
        # Network polling never enters the config-entry setup critical path.
        coordinator.update_interval = SCAN_INTERVAL
        entry.async_create_background_task(
            hass, coordinator.async_refresh(), "Zalo Bot initial connectivity refresh"
        )

    if hass.is_running:
        start_initial_refresh()
    else:
        entry.async_on_unload(
            hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, start_initial_refresh)
        )


class ZaloLoginCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Poll health and account counts, preserving unavailable/error distinctions."""

    def __init__(
        self, hass: HomeAssistant, zalo_server: str, username: str, password: str
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="Zalo Bot connectivity",
            update_interval=None,
            # Health/status changes even when account count is unchanged.
            always_update=True,
        )
        self.zalo_server = zalo_server
        self.username = username
        self.password = password
        self.session = async_create_clientsession(
            hass,
            cookie_jar=aiohttp.CookieJar(unsafe=True),
            timeout=aiohttp.ClientTimeout(total=10),
        )
        self.data = dict(_EMPTY)
        self.server_reachable = False
        self.login_success = False
        self.accounts_available = False
        self.has_checked = False
        self.last_error: str | None = None
        self.last_check: str | None = None
        self._previous_status: tuple[bool, bool, bool, str | None] | None = None

    def _failure(self, reason: str) -> dict[str, Any]:
        """Keep account status unavailable instead of claiming 'logged out'."""
        self.accounts_available = False
        self.last_error = reason
        self._log_connectivity()
        return dict(_EMPTY)

    async def _async_login(self) -> bool:
        """Authenticate the polling session independently of action requests."""
        try:
            async with self.session.post(
                f"{self.zalo_server}/api/login",
                json={"username": self.username, "password": self.password},
                allow_redirects=False,
            ) as resp:
                if resp.status != 200:
                    self.last_error = f"login_http_{resp.status}"
                    self.login_success = False
                    return False
                payload = await resp.json(content_type=None)
                if not isinstance(payload, dict):
                    raise ValueError("invalid login JSON structure")
                self.login_success = payload.get("success") is True
                if not self.login_success:
                    self.last_error = "login_rejected"
                return self.login_success
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError) as err:
            self.last_error = f"login_{type(err).__name__}"
            self.login_success = False
            return False

    async def _async_server_health(self) -> bool:
        """Prefer /api/health, falling back to / only for legacy 404 servers."""
        try:
            async with self.session.get(
                f"{self.zalo_server}/api/health", allow_redirects=False
            ) as resp:
                if resp.status == 200:
                    return True
                if resp.status != 404:
                    self.last_error = f"health_http_{resp.status}"
                    return False
            async with self.session.get(
                self.zalo_server, allow_redirects=False
            ) as resp:
                if resp.status < 400:
                    return True
                self.last_error = f"health_fallback_http_{resp.status}"
                return False
        except (aiohttp.ClientError, TimeoutError) as err:
            self.last_error = f"health_{type(err).__name__}"
            return False

    async def _async_fetch_accounts(self) -> dict[str, Any] | None:
        """Fetch once; after 401, refresh the cookie and retry exactly once."""
        for attempt in range(2):
            async with self.session.get(
                f"{self.zalo_server}/api/accounts",
                headers={"Accept": "application/json"},
                allow_redirects=False,
            ) as resp:
                if resp.status == 401 and attempt == 0:
                    self.login_success = False
                    if not await self._async_login():
                        return None
                    continue
                if resp.status != 200:
                    self.last_error = f"accounts_http_{resp.status}"
                    return None
                payload = await resp.json(content_type=None)
                if not isinstance(payload, dict):
                    self.last_error = "accounts_invalid_json_shape"
                    return None
                return payload
        return None

    async def _async_update_data(self) -> dict[str, Any]:
        """Return only verified data; never fabricate an account count on error."""
        self.has_checked = True
        self.last_check = datetime.now(UTC).isoformat(timespec="seconds")
        self.last_error = None
        self.server_reachable = await self._async_server_health()
        if not self.server_reachable:
            self.login_success = False
            return self._failure(self.last_error or "server_unreachable")

        if not self.login_success and not await self._async_login():
            return self._failure(self.last_error or "authentication_failed")

        try:
            response = await self._async_fetch_accounts()
            if response is None:
                return self._failure(self.last_error or "accounts_unavailable")
            if response.get("success") is not True:
                return self._failure("accounts_rejected")

            raw_accounts = response.get("data", [])
            if not isinstance(raw_accounts, list):
                return self._failure("accounts_invalid_data_shape")
            raw_total = response.get("total", len(raw_accounts))
            if isinstance(raw_total, bool) or not str(raw_total).isdigit():
                return self._failure("accounts_invalid_total")
            total = int(raw_total)
            if total < len(raw_accounts):
                return self._failure("accounts_count_mismatch")

            # Do not put API payloads (which may contain access tokens and
            # personal data) into recorder-backed entity attributes.
            summaries = [
                {"account_hash": fingerprint(account.get("ownId") or account.get("id"))}
                for account in raw_accounts[:20]
                if isinstance(account, dict)
                and (account.get("ownId") or account.get("id")) is not None
            ]
            self.accounts_available = True
            self.last_error = None
            self._log_connectivity()
            return {"logged_in": total > 0, "total": total, "accounts": summaries}
        except (aiohttp.ClientError, TimeoutError, ValueError, TypeError) as err:
            _LOGGER.debug("Zalo accounts polling failed (%s)", type(err).__name__)
            return self._failure(f"accounts_{type(err).__name__}")

    def _log_connectivity(self) -> None:
        status = (
            self.server_reachable,
            self.login_success,
            self.accounts_available,
            self.last_error,
        )
        if status != self._previous_status:
            self._previous_status = status
            log_event(
                logging.INFO if all(status[:3]) else logging.WARNING,
                "connectivity.changed",
                server_reachable=status[0],
                authenticated=status[1],
                accounts_available=status[2],
                reason=status[3],
            )


class ZaloLoginBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Whether at least one Zalo account is reported logged in."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Zalo Login"
    _attr_translation_key = "login_status"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_icon = "mdi:account"

    def __init__(self, coordinator: ZaloLoginCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_login_status"
        self._attr_device_info = get_device_info()

    @property
    def available(self) -> bool:
        return self.coordinator.has_checked and self.coordinator.accounts_available

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.get("logged_in", False))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "total_accounts": self.coordinator.data.get("total") if self.available else None,
            "accounts": self.coordinator.data.get("accounts", []) if self.available else [],
            "last_check": self.coordinator.last_check,
            "error_code": self.coordinator.last_error,
        }


class ZaloServerBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """Whether the Zalo Server health endpoint is reachable."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Zalo Server"
    _attr_translation_key = "server_status"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_icon = "mdi:server"

    def __init__(self, coordinator: ZaloLoginCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_server_status"
        self._attr_device_info = get_device_info()

    @property
    def available(self) -> bool:
        return self.coordinator.has_checked

    @property
    def is_on(self) -> bool:
        return self.coordinator.server_reachable

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "last_check": self.coordinator.last_check,
            "error_code": self.coordinator.last_error,
        }
