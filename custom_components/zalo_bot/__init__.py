"""Zalo Bot integration for Home Assistant."""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import uuid
from urllib.parse import urlsplit
from collections.abc import Callable
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send

from . import (
    account_features,
    chat_features,
    file_handling,
    group_features,
    login_qr_service,
    misc_features,
    quickmsg_features,
    reminder_features,
    sticker_features,
    user_features,
    zca_v22_features,
)

from .diagnostics import fingerprint, log_event, payload_summary, safe_text
from .helpers import normalize_zalo_json_payload

from .const import (

    CONF_ENABLE_NOTIFICATIONS,
    CONF_MARKDOWN_COLOR,
    CONF_MARKDOWN_ENABLED,
    CONF_ZALO_SERVER,
    CONF_USERNAME,
    CONF_PASSWORD,
    DEFAULT_ENABLE_NOTIFICATIONS,
    DEFAULT_MARKDOWN_COLOR,
    DEFAULT_MARKDOWN_ENABLED,
    DOMAIN,
    PLATFORMS,
    SIGNAL_NOTIFICATION_TOGGLE,
    SERVICE_ADD_PROXY_SCHEMA,
    SERVICE_REMOVE_PROXY_SCHEMA,
    SERVICE_GET_PROXIES_SCHEMA,
    SERVICE_RESET_HIDDEN_CONVERS_PIN_SCHEMA,
    SERVICE_GET_MUTE_SCHEMA,
    SERVICE_GET_PIN_CONVERSATIONS_SCHEMA,
    SERVICE_ADD_REACTION_SCHEMA,
    SERVICE_DELETE_MESSAGE_SCHEMA,
    SERVICE_FORWARD_MESSAGE_SCHEMA,
    SERVICE_PARSE_LINK_SCHEMA,
    SERVICE_SEND_CARD_SCHEMA,
    SERVICE_SEND_LINK_SCHEMA,
    SERVICE_GET_LABELS_SCHEMA,
    SERVICE_BLOCK_VIEW_FEED_SCHEMA,
    SERVICE_CHANGE_ACCOUNT_AVATAR_SCHEMA,
    SERVICE_SEND_MESSAGE_SCHEMA,
    SERVICE_SEND_FILE_SCHEMA,
    SERVICE_SEND_IMAGE_SCHEMA,
    SERVICE_SEND_VIDEO_SCHEMA,
    SERVICE_GET_LOGGED_ACCOUNTS_SCHEMA,
    SERVICE_GET_ACCOUNT_DETAILS_SCHEMA,
    SERVICE_FIND_USER_SCHEMA,
    SERVICE_GET_USER_INFO_SCHEMA,
    SERVICE_SEND_FRIEND_REQUEST_SCHEMA,
    SERVICE_CREATE_GROUP_SCHEMA,
    SERVICE_GET_GROUP_INFO_SCHEMA,
    SERVICE_ADD_USER_TO_GROUP_SCHEMA,
    SERVICE_REMOVE_USER_FROM_GROUP_SCHEMA,
    SERVICE_SEND_IMAGE_TO_USER_SCHEMA,
    SERVICE_SEND_IMAGE_TO_GROUP_SCHEMA,
    SERVICE_UPDATE_HIDDEN_CONVERS_PIN_SCHEMA,
    SERVICE_GET_STICKERS_SCHEMA,
    SERVICE_GET_STICKERS_DETAIL_SCHEMA,
    SERVICE_CREATE_NOTE_GROUP_SCHEMA,
    SERVICE_EDIT_NOTE_GROUP_SCHEMA,
    SERVICE_GET_LIST_BOARD_SCHEMA,
    SERVICE_CREATE_POLL_SCHEMA,
    SERVICE_GET_POLL_DETAIL_SCHEMA,
    SERVICE_LOCK_POLL_SCHEMA,
    SERVICE_EDIT_REMINDER_SCHEMA,
    SERVICE_GET_REMINDER_SCHEMA,
    SERVICE_GET_LIST_REMINDER_SCHEMA,
    SERVICE_GET_REMINDER_RESPONSES_SCHEMA,
    SERVICE_ADD_QUICK_MESSAGE_SCHEMA,
    SERVICE_GET_QUICK_MESSAGE_SCHEMA,
    SERVICE_REMOVE_QUICK_MESSAGE_SCHEMA,
    SERVICE_UPDATE_QUICK_MESSAGE_SCHEMA,
    SERVICE_GET_AVATAR_LIST_SCHEMA,
    SERVICE_LAST_ONLINE_SCHEMA,
    SERVICE_SEND_TYPING_EVENT_SCHEMA,
    SERVICE_SEND_IMAGES_TO_USER_SCHEMA,
    SERVICE_SEND_IMAGES_TO_GROUP_SCHEMA,
    SERVICE_GET_ACCOUNT_WEBHOOKS_SCHEMA,
    SERVICE_GET_ACCOUNT_WEBHOOK_SCHEMA,
    SERVICE_SET_ACCOUNT_WEBHOOK_SCHEMA,
    SERVICE_DELETE_ACCOUNT_WEBHOOK_SCHEMA,
    SERVICE_ACCEPT_FRIEND_REQUEST_SCHEMA,
    SERVICE_BLOCK_USER_SCHEMA,
    SERVICE_UNBLOCK_USER_SCHEMA,
    SERVICE_SEND_STICKER_SCHEMA,
    SERVICE_UNDO_MESSAGE_SCHEMA,
    SERVICE_CREATE_REMINDER_SCHEMA,
    SERVICE_REMOVE_REMINDER_SCHEMA,
    SERVICE_CHANGE_GROUP_NAME_SCHEMA,
    SERVICE_CHANGE_GROUP_AVATAR_SCHEMA,
    SERVICE_SEND_VOICE_SCHEMA,
    SERVICE_GET_ALL_FRIENDS_SCHEMA,
    SERVICE_GET_RECEIVED_FRIEND_REQUESTS_SCHEMA,
    SERVICE_GET_SENT_FRIEND_REQUESTS_SCHEMA,
    SERVICE_UNDO_FRIEND_REQUEST_SCHEMA,
    SERVICE_REMOVE_FRIEND_SCHEMA,
    SERVICE_CHANGE_FRIEND_ALIAS_SCHEMA,
    SERVICE_REMOVE_FRIEND_ALIAS_SCHEMA,
    SERVICE_GET_ALL_GROUPS_SCHEMA,
    SERVICE_GET_GROUP_CHAT_HISTORY_SCHEMA,
    SERVICE_ADD_GROUP_DEPUTY_SCHEMA,
    SERVICE_REMOVE_GROUP_DEPUTY_SCHEMA,
    SERVICE_CHANGE_GROUP_OWNER_SCHEMA,
    SERVICE_DISPERSE_GROUP_SCHEMA,
    SERVICE_ENABLE_GROUP_LINK_SCHEMA,
    SERVICE_DISABLE_GROUP_LINK_SCHEMA,
    SERVICE_JOIN_GROUP_SCHEMA,
    SERVICE_LEAVE_GROUP_SCHEMA,
    SERVICE_UPDATE_PROFILE_SCHEMA,
    SERVICE_UPDATE_SETTINGS_SCHEMA,
    SERVICE_SET_MUTE_SCHEMA,
    SERVICE_SET_PINNED_CONVERSATION_SCHEMA,
    SERVICE_GET_UNREAD_MARK_SCHEMA,
    SERVICE_ADD_UNREAD_MARK_SCHEMA,
    SERVICE_REMOVE_UNREAD_MARK_SCHEMA,
    SERVICE_DELETE_CHAT_SCHEMA,
    SERVICE_GET_ARCHIVED_CHAT_LIST_SCHEMA,
    SERVICE_GET_AUTO_DELETE_CHAT_SCHEMA,
    SERVICE_UPDATE_AUTO_DELETE_CHAT_SCHEMA,
    SERVICE_GET_HIDDEN_CONVERSATIONS_SCHEMA,
    SERVICE_SET_HIDDEN_CONVERSATIONS_SCHEMA,
    SERVICE_GET_LOGIN_QR_SCHEMA,
    SERVICE_GET_SCHEDULED_RECALLS_SCHEMA,
    SERVICE_CREATE_BANK_ACCOUNT_SCHEMA,
    SERVICE_UPDATE_BANK_ACCOUNT_SCHEMA,
    SERVICE_DELETE_BANK_ACCOUNT_SCHEMA,
    SERVICE_GET_LIST_BANK_SCHEMA,
    SERVICE_GET_LIST_BANK_ACCOUNT_SCHEMA,
    SERVICE_GET_LIST_DEVICE_SCHEMA,
    SERVICE_LOST_FOCUS_SCHEMA,
    SERVICE_REGISTER_CATALOG_SCHEMA,
    SERVICE_SCAN_URL_SCHEMA,
    INTEGRATION_VERSION,
)

_LOGGER = logging.getLogger(__name__)


def target_path_is_text_send(url: str) -> bool:
    """Only apply the shorter read timeout to text-send endpoints."""
    return urlsplit(url).path in ("/api/sendMessageByAccount", "/api/sendMessage")


class TimeoutSession(requests.Session):
    """Persistent authenticated HTTP session for Zalo Server.

    The old integration logged in before every service action. This client keeps
    the authenticated cookie, refreshes it lazily, and retries one request after
    a 401. This removes one HTTP round-trip from almost every action while still
    recovering cleanly after a Zalo Server restart/session expiry.
    """

    def __init__(self, server: str, username: str, password: str) -> None:
        super().__init__()
        self.server = server.rstrip("/")
        self.username = username
        self.password = password
        self._auth_lock = threading.RLock()
        self._authenticated_at = 0.0
        self._auth_ttl = 6 * 60 * 60
        adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=0, pool_block=False)
        self.mount("http://", adapter)
        self.mount("https://", adapter)

    def authenticate(self, force: bool = False) -> None:
        """Ensure the session has a valid Zalo Server login cookie."""
        now = time.monotonic()
        if not force and self._authenticated_at and now - self._authenticated_at < self._auth_ttl:
            return

        with self._auth_lock:
            now = time.monotonic()
            if not force and self._authenticated_at and now - self._authenticated_at < self._auth_ttl:
                return

            auth_start = time.monotonic()
            log_event(logging.DEBUG, 'auth.login_start')
            try:
                resp = super().request(
                    "POST",
                    f"{self.server}/api/login",
                    json={"username": self.username, "password": self.password},
                    timeout=(3.0, 8.0),
                    allow_redirects=False,
                )
            except requests.RequestException as err:
                log_event(logging.ERROR, 'auth.transport_failed', error_type=type(err).__name__, error=safe_text(err))
                raise
            log_event(logging.DEBUG if resp.status_code == 200 else logging.WARNING,
                      'auth.http_response', http_status=resp.status_code,
                      duration_ms=round((time.monotonic() - auth_start) * 1000))
            try:
                data = resp.json()
            except ValueError as err:
                raise ConnectionError(
                    f"Zalo Server trả về dữ liệu đăng nhập không hợp lệ (HTTP {resp.status_code})"
                ) from err

            if not isinstance(data, dict):
                raise ConnectionError("Zalo Server trả về JSON đăng nhập không đúng cấu trúc")
            if resp.status_code != 200 or data.get("success") is not True:
                self._authenticated_at = 0.0
                raise ConnectionError(
                    f"Đăng nhập Zalo Server thất bại (HTTP {resp.status_code}): "
                    f"{data.get('message') or data.get('error') or 'unknown error'}"
                )
            self._authenticated_at = time.monotonic()
            log_event(logging.INFO, 'auth.login_success', duration_ms=round((time.monotonic() - auth_start) * 1000))

    def request(self, method, url, **kwargs):
        """Serialize cookie/session access from concurrent executor workers.

        requests.Session is not thread-safe; its login cookie is shared by all
        Zalo service calls. Use a reentrant lock so authenticate() may execute
        inside this critical section without deadlock.
        """
        request_id = str(uuid.uuid4())
        headers = dict(kwargs.get('headers') or {})
        headers['X-Request-ID'] = request_id
        kwargs['headers'] = headers
        path = urlsplit(str(url)).path
        details = payload_summary(kwargs.get('json'))
        start = time.monotonic()
        log_event(logging.DEBUG, 'http.request', request_id=request_id, method=method, path=path, **details)
        try:
            with self._auth_lock:
                response = self._request_locked(method, url, **kwargs)
        except requests.HTTPError as err:
            response = err.response
            body = {}
            try:
                candidate = response.json() if response is not None else None
                if isinstance(candidate, dict):
                    body = candidate
            except ValueError:
                pass
            log_event(logging.ERROR, 'http.failed', request_id=request_id,
                      server_request_id=(getattr(response, 'headers', {}).get('X-Request-ID') if response is not None else None),
                      method=method, path=path,
                      http_status=(response.status_code if response is not None else None),
                      code=body.get('code'), sdk_code=body.get('sdkCode'),
                      retryable=body.get('retryable'), delivery_status=body.get('deliveryStatus'),
                      error=safe_text(body.get('error') or str(err)),
                      duration_ms=round((time.monotonic() - start) * 1000), **details)
            raise
        except (requests.RequestException, ConnectionError, TimeoutError) as err:
            log_event(logging.ERROR, 'http.transport_failed', request_id=request_id,
                      method=method, path=path, error_type=type(err).__name__,
                      error=safe_text(err), duration_ms=round((time.monotonic() - start) * 1000), **details)
            raise
        except Exception as err:
            log_event(logging.ERROR, 'http.internal_failed', request_id=request_id,
                      method=method, path=path, error_type=type(err).__name__, error=safe_text(err),
                      duration_ms=round((time.monotonic() - start) * 1000))
            raise
        elapsed = round((time.monotonic() - start) * 1000)
        log_event(logging.INFO if elapsed >= 3000 else logging.DEBUG,
                  'http.completed', request_id=request_id, method=method, path=path,
                  server_request_id=getattr(response, 'headers', {}).get('X-Request-ID'),
                  http_status=response.status_code, duration_ms=elapsed, slow=elapsed >= 3000, **details)
        return response

    def close(self) -> None:
        """Close connection pools after any in-flight executor action completes."""
        with self._auth_lock:
            super().close()
            self._authenticated_at = 0.0

    def _request_locked(self, method, url, **kwargs):
        """Perform a request with timeout, cached login, and one 401 retry."""
        # Tight connect timeout; preserve a longer read timeout for media/actions.
        is_text_send = target_path_is_text_send(str(url))
        kwargs.setdefault("timeout", (3.0, 25.0) if is_text_send else (3.0, 60.0))
        kwargs.setdefault("allow_redirects", False)
        target = str(url)
        is_login = target.rstrip("/") == f"{self.server}/api/login"
        target_parts = urlsplit(target)
        server_parts = urlsplit(self.server)
        is_our_server = (
            target_parts.scheme == server_parts.scheme
            and target_parts.netloc == server_parts.netloc
        )

        if is_our_server and not is_login:
            self.authenticate()

        # Zalo IDs routinely exceed JavaScript's Number.MAX_SAFE_INTEGER.
        # Force all known identifier fields to JSON strings before the request
        # reaches the Node.js server so no precision can be lost in JSON.parse.
        if is_our_server and "json" in kwargs:
            kwargs["json"] = normalize_zalo_json_payload(kwargs["json"])

        response = super().request(method, url, **kwargs)
        if is_our_server and not is_login and response.status_code == 401:
            response.close()
            self.authenticate(force=True)
            response = super().request(method, url, **kwargs)

        if response.status_code >= 400:
            detail = None
            failure_code = None
            try:
                body = response.json()
                if isinstance(body, dict):
                    detail = body.get("error") or body.get("message")
                    failure_code = body.get("code")
            except ValueError:
                detail = None
            if not detail:
                text = response.text.strip()
                detail = text[:500] if text else response.reason
            description = f"Zalo Server HTTP {response.status_code}"
            if failure_code:
                description += f" [{failure_code}]"
            raise requests.HTTPError(
                f"{description}: {detail}",
                response=response,
            )

        return response


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

session: TimeoutSession | None = None
zalo_server: str | None = None
_admin_user: str | None = None
_admin_pass: str | None = None
WWW_DIR: str | None = None
PUBLIC_DIR: str | None = None

SERVICE_DEFINITIONS = (
    # zca-js 2.2.0 actions: no SDK/network traffic is triggered on registration.
    ("create_bank_account", zca_v22_features.make_handler("createBankAccount", {'bin_bank': 'binBank', 'num_acc_bank': 'numAccBank', 'name_acc_bank': 'nameAccBank'}), SERVICE_CREATE_BANK_ACCOUNT_SCHEMA),
    ("update_bank_account", zca_v22_features.make_handler("updateBankAccount", {'account_id': 'accountId', 'bin_bank': 'binBank', 'num_acc_bank': 'numAccBank', 'name_acc_bank': 'nameAccBank'}), SERVICE_UPDATE_BANK_ACCOUNT_SCHEMA),
    ("delete_bank_account", zca_v22_features.make_handler("deleteBankAccount", {'account_id': 'accountId', 'is_default': 'isDefault'}), SERVICE_DELETE_BANK_ACCOUNT_SCHEMA),
    ("get_list_bank", zca_v22_features.make_handler("getListBank", {}), SERVICE_GET_LIST_BANK_SCHEMA),
    ("get_list_bank_account", zca_v22_features.make_handler("getListBankAccount", {'page': 'page', 'limit': 'limit'}), SERVICE_GET_LIST_BANK_ACCOUNT_SCHEMA),
    ("get_list_device", zca_v22_features.make_handler("getListDevice", {}), SERVICE_GET_LIST_DEVICE_SCHEMA),
    ("lost_focus", zca_v22_features.make_handler("lostFocus", {}), SERVICE_LOST_FOCUS_SCHEMA),
    ("register_catalog", zca_v22_features.make_handler("registerCatalog", {'enable': 'enable'}), SERVICE_REGISTER_CATALOG_SCHEMA),
    ("scan_url", zca_v22_features.make_handler("scanURL", {'url': 'url'}), SERVICE_SCAN_URL_SCHEMA),
    ("send_message", chat_features.async_send_message_service, SERVICE_SEND_MESSAGE_SCHEMA),
    ("get_scheduled_recalls", chat_features.async_get_scheduled_recalls_service, SERVICE_GET_SCHEDULED_RECALLS_SCHEMA),
    ("send_file", chat_features.async_send_file_service, SERVICE_SEND_FILE_SCHEMA),
    ("send_image", chat_features.async_send_image_service, SERVICE_SEND_IMAGE_SCHEMA),
    ("send_video", chat_features.async_send_video_service, SERVICE_SEND_VIDEO_SCHEMA),
    ("get_logged_accounts", account_features.async_get_logged_accounts_service, SERVICE_GET_LOGGED_ACCOUNTS_SCHEMA),
    ("get_account_details", account_features.async_get_account_details_service, SERVICE_GET_ACCOUNT_DETAILS_SCHEMA),
    ("find_user", user_features.async_find_user_service, SERVICE_FIND_USER_SCHEMA),
    ("get_user_info", user_features.async_get_user_info_service, SERVICE_GET_USER_INFO_SCHEMA),
    ("send_friend_request", user_features.async_send_friend_request_service, SERVICE_SEND_FRIEND_REQUEST_SCHEMA),
    ("create_group", group_features.async_create_group_service, SERVICE_CREATE_GROUP_SCHEMA),
    ("get_group_info", group_features.async_get_group_info_service, SERVICE_GET_GROUP_INFO_SCHEMA),
    ("add_user_to_group", group_features.async_add_user_to_group_service, SERVICE_ADD_USER_TO_GROUP_SCHEMA),
    ("remove_user_from_group", group_features.async_remove_user_from_group_service, SERVICE_REMOVE_USER_FROM_GROUP_SCHEMA),
    ("send_image_to_user", chat_features.async_send_image_to_user_service, SERVICE_SEND_IMAGE_TO_USER_SCHEMA),
    ("send_image_to_group", chat_features.async_send_image_to_group_service, SERVICE_SEND_IMAGE_TO_GROUP_SCHEMA),
    ("get_proxies", account_features.async_get_proxies_service, SERVICE_GET_PROXIES_SCHEMA),
    ("add_proxy", account_features.async_add_proxy_service, SERVICE_ADD_PROXY_SCHEMA),
    ("remove_proxy", account_features.async_remove_proxy_service, SERVICE_REMOVE_PROXY_SCHEMA),
    ("accept_friend_request", user_features.async_accept_friend_request_service, SERVICE_ACCEPT_FRIEND_REQUEST_SCHEMA),
    ("block_user", user_features.async_block_user_service, SERVICE_BLOCK_USER_SCHEMA),
    ("unblock_user", user_features.async_unblock_user_service, SERVICE_UNBLOCK_USER_SCHEMA),
    ("send_sticker", chat_features.async_send_sticker_service, SERVICE_SEND_STICKER_SCHEMA),
    ("undo_message", misc_features.async_undo_message_service, SERVICE_UNDO_MESSAGE_SCHEMA),
    ("get_received_friend_requests", user_features.async_get_received_friend_requests_service, SERVICE_GET_RECEIVED_FRIEND_REQUESTS_SCHEMA),
    ("get_sent_friend_requests", user_features.async_get_sent_friend_requests_service, SERVICE_GET_SENT_FRIEND_REQUESTS_SCHEMA),
    ("undo_friend_request", user_features.async_undo_friend_request_service, SERVICE_UNDO_FRIEND_REQUEST_SCHEMA),
    ("remove_friend", user_features.async_remove_friend_service, SERVICE_REMOVE_FRIEND_SCHEMA),
    ("change_friend_alias", user_features.async_change_friend_alias_service, SERVICE_CHANGE_FRIEND_ALIAS_SCHEMA),
    ("remove_friend_alias", user_features.async_remove_friend_alias_service, SERVICE_REMOVE_FRIEND_ALIAS_SCHEMA),
    ("get_all_groups", group_features.async_get_all_groups_service, SERVICE_GET_ALL_GROUPS_SCHEMA),
    ("get_group_chat_history", group_features.async_get_group_chat_history_service, SERVICE_GET_GROUP_CHAT_HISTORY_SCHEMA),
    ("add_group_deputy", group_features.async_add_group_deputy_service, SERVICE_ADD_GROUP_DEPUTY_SCHEMA),
    ("remove_group_deputy", group_features.async_remove_group_deputy_service, SERVICE_REMOVE_GROUP_DEPUTY_SCHEMA),
    ("change_group_owner", group_features.async_change_group_owner_service, SERVICE_CHANGE_GROUP_OWNER_SCHEMA),
    ("disperse_group", group_features.async_disperse_group_service, SERVICE_DISPERSE_GROUP_SCHEMA),
    ("enable_group_link", group_features.async_enable_group_link_service, SERVICE_ENABLE_GROUP_LINK_SCHEMA),
    ("disable_group_link", group_features.async_disable_group_link_service, SERVICE_DISABLE_GROUP_LINK_SCHEMA),
    ("join_group", group_features.async_join_group_service, SERVICE_JOIN_GROUP_SCHEMA),
    ("leave_group", group_features.async_leave_group_service, SERVICE_LEAVE_GROUP_SCHEMA),
    ("update_profile", user_features.async_update_profile_service, SERVICE_UPDATE_PROFILE_SCHEMA),
    ("update_settings", misc_features.async_update_settings_service, SERVICE_UPDATE_SETTINGS_SCHEMA),
    ("set_mute", misc_features.async_set_mute_service, SERVICE_SET_MUTE_SCHEMA),
    ("set_pinned_conversation", misc_features.async_set_pinned_conversation_service, SERVICE_SET_PINNED_CONVERSATION_SCHEMA),
    ("get_unread_mark", misc_features.async_get_unread_mark_service, SERVICE_GET_UNREAD_MARK_SCHEMA),
    ("add_unread_mark", misc_features.async_add_unread_mark_service, SERVICE_ADD_UNREAD_MARK_SCHEMA),
    ("remove_unread_mark", misc_features.async_remove_unread_mark_service, SERVICE_REMOVE_UNREAD_MARK_SCHEMA),
    ("delete_chat", misc_features.async_delete_chat_service, SERVICE_DELETE_CHAT_SCHEMA),
    ("get_archived_chat_list", misc_features.async_get_archived_chat_list_service, SERVICE_GET_ARCHIVED_CHAT_LIST_SCHEMA),
    ("get_auto_delete_chat", misc_features.async_get_auto_delete_chat_service, SERVICE_GET_AUTO_DELETE_CHAT_SCHEMA),
    ("update_auto_delete_chat", misc_features.async_update_auto_delete_chat_service, SERVICE_UPDATE_AUTO_DELETE_CHAT_SCHEMA),
    ("get_hidden_conversations", misc_features.async_get_hidden_conversations_service, SERVICE_GET_HIDDEN_CONVERSATIONS_SCHEMA),
    ("set_hidden_conversations", misc_features.async_set_hidden_conversations_service, SERVICE_SET_HIDDEN_CONVERSATIONS_SCHEMA),
    ("update_hidden_convers_pin", misc_features.async_update_hidden_convers_pin_service, SERVICE_UPDATE_HIDDEN_CONVERS_PIN_SCHEMA),
    ("reset_hidden_convers_pin", misc_features.async_reset_hidden_convers_pin_service, SERVICE_RESET_HIDDEN_CONVERS_PIN_SCHEMA),
    ("get_mute", misc_features.async_get_mute_service, SERVICE_GET_MUTE_SCHEMA),
    ("get_pin_conversations", misc_features.async_get_pin_conversations_service, SERVICE_GET_PIN_CONVERSATIONS_SCHEMA),
    ("add_reaction", misc_features.async_add_reaction_service, SERVICE_ADD_REACTION_SCHEMA),
    ("delete_message", misc_features.async_delete_message_service, SERVICE_DELETE_MESSAGE_SCHEMA),
    ("forward_message", misc_features.async_forward_message_service, SERVICE_FORWARD_MESSAGE_SCHEMA),
    ("parse_link", misc_features.async_parse_link_service, SERVICE_PARSE_LINK_SCHEMA),
    ("send_card", misc_features.async_send_card_service, SERVICE_SEND_CARD_SCHEMA),
    ("send_link", misc_features.async_send_link_service, SERVICE_SEND_LINK_SCHEMA),
    ("get_stickers", sticker_features.async_get_stickers_service, SERVICE_GET_STICKERS_SCHEMA),
    ("get_stickers_detail", sticker_features.async_get_stickers_detail_service, SERVICE_GET_STICKERS_DETAIL_SCHEMA),
    ("create_note_group", group_features.async_create_note_group_service, SERVICE_CREATE_NOTE_GROUP_SCHEMA),
    ("edit_note_group", group_features.async_edit_note_group_service, SERVICE_EDIT_NOTE_GROUP_SCHEMA),
    ("get_list_board", group_features.async_get_list_board_service, SERVICE_GET_LIST_BOARD_SCHEMA),
    ("create_poll", group_features.async_create_poll_service, SERVICE_CREATE_POLL_SCHEMA),
    ("get_poll_detail", group_features.async_get_poll_detail_service, SERVICE_GET_POLL_DETAIL_SCHEMA),
    ("lock_poll", group_features.async_lock_poll_service, SERVICE_LOCK_POLL_SCHEMA),
    ("edit_reminder", reminder_features.async_edit_reminder_service, SERVICE_EDIT_REMINDER_SCHEMA),
    ("get_reminder", reminder_features.async_get_reminder_service, SERVICE_GET_REMINDER_SCHEMA),
    ("get_list_reminder", reminder_features.async_get_list_reminder_service, SERVICE_GET_LIST_REMINDER_SCHEMA),
    ("get_reminder_responses", reminder_features.async_get_reminder_responses_service, SERVICE_GET_REMINDER_RESPONSES_SCHEMA),
    ("add_quick_message", quickmsg_features.async_add_quick_message_service, SERVICE_ADD_QUICK_MESSAGE_SCHEMA),
    ("get_quick_message", quickmsg_features.async_get_quick_message_service, SERVICE_GET_QUICK_MESSAGE_SCHEMA),
    ("remove_quick_message", quickmsg_features.async_remove_quick_message_service, SERVICE_REMOVE_QUICK_MESSAGE_SCHEMA),
    ("update_quick_message", quickmsg_features.async_update_quick_message_service, SERVICE_UPDATE_QUICK_MESSAGE_SCHEMA),
    ("get_labels", misc_features.async_get_labels_service, SERVICE_GET_LABELS_SCHEMA),
    ("block_view_feed", misc_features.async_block_view_feed_service, SERVICE_BLOCK_VIEW_FEED_SCHEMA),
    ("change_account_avatar", misc_features.async_change_account_avatar_service, SERVICE_CHANGE_ACCOUNT_AVATAR_SCHEMA),
    ("get_avatar_list", user_features.async_get_avatar_list_service, SERVICE_GET_AVATAR_LIST_SCHEMA),
    ("last_online", user_features.async_last_online_service, SERVICE_LAST_ONLINE_SCHEMA),
    ("send_typing_event", chat_features.async_send_typing_event_service, SERVICE_SEND_TYPING_EVENT_SCHEMA),
    ("send_images_to_user", chat_features.async_send_images_to_user_service, SERVICE_SEND_IMAGES_TO_USER_SCHEMA),
    ("get_account_webhooks", account_features.async_get_account_webhooks_service, SERVICE_GET_ACCOUNT_WEBHOOKS_SCHEMA),
    ("get_account_webhook", account_features.async_get_account_webhook_service, SERVICE_GET_ACCOUNT_WEBHOOK_SCHEMA),
    ("set_account_webhook", account_features.async_set_account_webhook_service, SERVICE_SET_ACCOUNT_WEBHOOK_SCHEMA),
    ("delete_account_webhook", account_features.async_delete_account_webhook_service, SERVICE_DELETE_ACCOUNT_WEBHOOK_SCHEMA),
    ("send_images_to_group", chat_features.async_send_images_to_group_service, SERVICE_SEND_IMAGES_TO_GROUP_SCHEMA),
    ("create_reminder", misc_features.async_create_reminder_service, SERVICE_CREATE_REMINDER_SCHEMA),
    ("remove_reminder", misc_features.async_remove_reminder_service, SERVICE_REMOVE_REMINDER_SCHEMA),
    ("change_group_name", group_features.async_change_group_name_service, SERVICE_CHANGE_GROUP_NAME_SCHEMA),
    ("change_group_avatar", group_features.async_change_group_avatar_service, SERVICE_CHANGE_GROUP_AVATAR_SCHEMA),
    ("send_voice", chat_features.async_send_voice_service, SERVICE_SEND_VOICE_SCHEMA),
    ("get_all_friends", user_features.async_get_all_friends_service, SERVICE_GET_ALL_FRIENDS_SCHEMA),
    ("get_login_qr", login_qr_service.async_get_login_qr, SERVICE_GET_LOGIN_QR_SCHEMA),
)


def get_device_info() -> DeviceInfo:
    """Return device information shared by all Zalo Bot entities."""
    return DeviceInfo(
        identifiers={(DOMAIN, "zalo_bot")},
        name="Zalo Bot",
        manufacturer="Smarthome Black",
        model="Zalo Bot",
        sw_version=INTEGRATION_VERSION,
    )


def _zalo_login() -> None:
    """Ensure the shared Zalo Server session is authenticated."""
    if session is None or not zalo_server:
        raise ConnectionError("Zalo Bot chưa được cấu hình hoặc config entry chưa được tải")
    session.authenticate()


def _make_service_handler(
    hass: HomeAssistant,
    handler: Callable[..., Any],
    service_name: str,
) -> Callable[[ServiceCall], Any]:
    """Wrap a feature service so services can be registered in async_setup."""

    async def _handle(call: ServiceCall):
        if (
            not zalo_server
            or session is None
            or not any(
                entry.state is ConfigEntryState.LOADED
                for entry in hass.config_entries.async_entries(DOMAIN)
            )
        ):
            raise ServiceValidationError(
                "Zalo Bot chưa có config entry đang hoạt động. "
                "Hãy cấu hình hoặc tải lại integration Zalo Bot."
            )
        start = time.monotonic()
        log_event(logging.DEBUG, 'service.start', service=service_name, **payload_summary(call.data))
        try:
            result = await handler(hass, call, _zalo_login)
        except HomeAssistantError as err:
            log_event(logging.ERROR, 'service.failed', service=service_name,
                      error_type=type(err).__name__, error=safe_text(err),
                      duration_ms=round((time.monotonic() - start) * 1000))
            raise
        except requests.HTTPError as err:
            code = err.response.status_code if err.response is not None else None
            log_event(logging.ERROR, 'service.http_failed', service=service_name,
                      http_status=code, error=safe_text(err),
                      duration_ms=round((time.monotonic() - start) * 1000))
            if code in (400, 404, 409, 422):
                raise ServiceValidationError(str(err)) from err
            raise HomeAssistantError(str(err)) from err
        except (requests.RequestException, ConnectionError, TimeoutError) as err:
            log_event(logging.ERROR, 'service.transport_failed', service=service_name,
                      error_type=type(err).__name__, error=safe_text(err),
                      duration_ms=round((time.monotonic() - start) * 1000))
            raise HomeAssistantError(f"Không thể giao tiếp với Zalo Server: {err}") from err
        except (KeyError, ValueError) as err:
            raise ServiceValidationError(f"Dữ liệu action {service_name} không hợp lệ: {err}") from err
        except Exception as err:
            log_event(logging.ERROR, 'service.internal_failed', service=service_name,
                      error_type=type(err).__name__, error=safe_text(err),
                      duration_ms=round((time.monotonic() - start) * 1000))
            raise

        # Feature modules preserve legacy behavior by returning {"error": ...}.
        # Surface that as a real HA action failure so automations can react.
        if isinstance(result, dict):
            if result.get("error"):
                log_event(logging.ERROR, 'service.result_error', service=service_name,
                          status=result.get('status'), error=safe_text(result.get('error')),
                          duration_ms=round((time.monotonic() - start) * 1000))
                if result.get("status") in (400, 404, 409, 422):
                    raise ServiceValidationError(str(result["error"]))
                raise HomeAssistantError(str(result["error"]))
            if result.get("success") is False:
                log_event(logging.ERROR, 'service.result_failed', service=service_name,
                          error=safe_text(result.get('message')),
                          duration_ms=round((time.monotonic() - start) * 1000))
                raise HomeAssistantError(
                    str(result.get("message") or "Zalo Server báo thao tác thất bại")
                )
        log_event(logging.DEBUG, 'service.completed', service=service_name,
                  duration_ms=round((time.monotonic() - start) * 1000),
                  result_status=(result.get('deliveryStatus') or result.get('status') if isinstance(result, dict) else None))
        if isinstance(result, dict) and "text" in result and set(result) == {"text"}:
            # Do not silently mark an HTTP 200 HTML page as an action success.
            raise HomeAssistantError(
                f"Zalo Server trả về phản hồi không phải JSON cho action {service_name}"
            )
        if not call.return_response:
            return None
        if isinstance(result, dict):
            return result
        # HA requires ServiceResponse to be a JSON-serializable dict.
        return {"data": result}

    return _handle


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up Zalo Bot and register service actions once."""
    hass.data.setdefault(DOMAIN, {})

    for service_name, handler, schema in SERVICE_DEFINITIONS:
        if hass.services.has_service(DOMAIN, service_name):
            continue
        hass.services.async_register(
            DOMAIN,
            service_name,
            _make_service_handler(hass, handler, service_name),
            schema=schema,
            supports_response=SupportsResponse.OPTIONAL,
        )

    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Move legacy connection options to entry.data without losing credentials.

    Old options flows stored server/username/password inside options; HA's
    reconfigure flow now owns those values in data. This is an in-memory entry
    migration with no network I/O and no blocking filesystem access.
    """
    if entry.version > 2:
        raise ConfigEntryError(f"Zalo Bot config version {entry.version} is unsupported")
    if entry.version == 2:
        return

    old_version = entry.version
    data = dict(entry.data)
    options = dict(entry.options)
    for key in (CONF_ZALO_SERVER, CONF_USERNAME, CONF_PASSWORD):
        if key in options:
            data[key] = options.pop(key)
    if CONF_ENABLE_NOTIFICATIONS in options:
        data.pop(CONF_ENABLE_NOTIFICATIONS, None)
    else:
        options[CONF_ENABLE_NOTIFICATIONS] = data.pop(
            CONF_ENABLE_NOTIFICATIONS, DEFAULT_ENABLE_NOTIFICATIONS
        )

    hass.config_entries.async_update_entry(entry, data=data, options=options, version=2)
    log_event(logging.INFO, "config.migration_complete", old_version=old_version, new_version=2)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Set up Zalo Bot from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    config = {**entry.data, **entry.options}

    if CONF_ENABLE_NOTIFICATIONS not in config:
        config[CONF_ENABLE_NOTIFICATIONS] = DEFAULT_ENABLE_NOTIFICATIONS

    hass.data[DOMAIN][CONF_MARKDOWN_ENABLED] = DEFAULT_MARKDOWN_ENABLED
    hass.data[DOMAIN][CONF_MARKDOWN_COLOR] = DEFAULT_MARKDOWN_COLOR

    global session, zalo_server, _admin_user, _admin_pass, WWW_DIR, PUBLIC_DIR
    if not config.get(CONF_ZALO_SERVER):
        raise ConfigEntryError("Không tìm thấy URL Zalo Server trong config entry")
    zalo_server = str(config[CONF_ZALO_SERVER]).rstrip("/")
    _admin_user = config.get(CONF_USERNAME, "admin")
    _admin_pass = config.get(CONF_PASSWORD, "admin")
    session = TimeoutSession(zalo_server, _admin_user, _admin_pass) if zalo_server else None

    hass.data[DOMAIN][entry.entry_id] = config
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    config_dir = hass.config.path()
    WWW_DIR = os.path.join(config_dir, "www")
    # Host-side path shared with the v1.0.4+ Docker stack:
    # /opt/home-assistant/config/www/zalo_bot -> /config/www/zalo_bot
    PUBLIC_DIR = os.path.join(WWW_DIR, "zalo_bot")

    file_handling.PUBLIC_DIR = PUBLIC_DIR
    chat_features.set_globals(session, zalo_server)
    group_features.set_globals(session, zalo_server)
    user_features.set_globals(hass, session, zalo_server)
    account_features.set_globals(hass, session, zalo_server)
    misc_features.set_globals(session, zalo_server)
    sticker_features.set_globals(session, zalo_server)
    reminder_features.set_globals(session, zalo_server)
    quickmsg_features.set_globals(session, zalo_server)
    login_qr_service.set_globals(session, zalo_server)
    zca_v22_features.set_globals(session, zalo_server)

    log_event(logging.INFO, 'integration.setup', entry_id_hash=hashlib.sha256(entry.entry_id.encode()).hexdigest()[:12],
              server_host_hash=fingerprint(urlsplit(zalo_server).hostname), network_wait=False)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        # Do not keep stale module-level clients if HA rejects a platform.
        # Setup performs no network calls; closing the unused session is cheap.
        _reset_clients(hass)
        hass.data[DOMAIN].pop(entry.entry_id, None)
        log_event(logging.ERROR, 'integration.platform_setup_failed')
        raise

    device_registry = dr.async_get(hass)
    device_info = get_device_info()
    device_registry.async_get_or_create_from_info(
        config_entry_id=entry.entry_id,
        device_info=device_info,
    )


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply notification preference instantly; reload only network settings."""
    previous = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    updated = {**entry.data, **entry.options}
    if isinstance(previous, dict):
        keys = previous.keys() | updated.keys()
        changed = {key for key in keys if previous.get(key) != updated.get(key)}
        if changed <= {CONF_ENABLE_NOTIFICATIONS}:
            enabled = bool(updated.get(CONF_ENABLE_NOTIFICATIONS, DEFAULT_ENABLE_NOTIFICATIONS))
            previous[CONF_ENABLE_NOTIFICATIONS] = enabled
            async_dispatcher_send(hass, SIGNAL_NOTIFICATION_TOGGLE, enabled)
            log_event(logging.INFO, "config.preferences_applied", notifications_enabled=enabled)
            return
    log_event(logging.INFO, "config.connection_updated", entry_id_hash=fingerprint(entry.entry_id))
    await hass.config_entries.async_reload(entry.entry_id)


def _reset_clients(hass: HomeAssistant) -> None:
    """Remove stale global references after unload or failed setup."""
    global session, zalo_server, _admin_user, _admin_pass, WWW_DIR, PUBLIC_DIR
    chat_features.set_globals(None, None)
    group_features.set_globals(None, None)
    user_features.set_globals(hass, None, None)
    account_features.set_globals(hass, None, None)
    misc_features.set_globals(None, None)
    sticker_features.set_globals(None, None)
    reminder_features.set_globals(None, None)
    quickmsg_features.set_globals(None, None)
    login_qr_service.set_globals(None, None)
    zca_v22_features.set_globals(None, None)
    file_handling.PUBLIC_DIR = None
    session = None
    zalo_server = None
    _admin_user = None
    _admin_pass = None
    WWW_DIR = None
    PUBLIC_DIR = None


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Unload platforms and release the HTTP session outside the event loop."""
    log_event(logging.INFO, 'integration.unload_start')
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)

    hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    coordinators = hass.data.get(DOMAIN, {}).get('_coordinators')
    if isinstance(coordinators, dict):
        coordinators.pop(entry.entry_id, None)

    old_session = session
    _reset_clients(hass)
    if old_session is not None:
        await hass.async_add_executor_job(old_session.close)
    log_event(logging.INFO, 'integration.unload_complete', success=True)
