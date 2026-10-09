# Zalo Bot HACS 2026.10.09.3 (pair with Server 1.2.7)

## Home Assistant compatibility
- Home Assistant 2026.10 APIs: services registered in `async_setup`; `SupportsResponse.OPTIONAL`; awaited `async_forward_entry_setups`; entry-owned `async_create_background_task` for first coordinator refresh; Home Assistant-managed `async_create_clientsession` cleanup on entry unload.
- **Startup:** no blocking network call in `async_setup_entry`. The first health/account refresh is scheduled in the config-entry background task, and is canceled on unload. Interactive config flow validation uses executor, not the event loop.
- All existing service names, payload keys and config entry data retained.

## Safer sending
- Session auth + cookie updates are serialized with a lock because `requests.Session` is not thread-safe. All blocking HTTP requests run in Home Assistant executor. The transport retains keep-alive, a cached login, and 401 re-authentication.
- Text sends use HTTP timeout connect=3s, read=25s. Other actions default to connect=3s, read=60s.
- Error code `ZALO_RECIPIENT_REJECTED` results in non-retryable client-side error. Generic HTTP 422 is no longer falsely described as a recipient rejection.
- HTTP 502/503/timeout on an outgoing POST may have an unknown send outcome. Do not resend it automatically without end-to-end deduplication.

## Shared media folder
The default public output path now matches the Server Compose volume: `<home-assistant-config>/www/zalo_bot`. Browser URL: `/local/zalo_bot/...`; Docker bind mount: `/opt/home-assistant/config/www/zalo_bot:/config/www/zalo_bot`. **If you used a custom old `www/zalo-server` folder**, change the bind mount or copy the files accordingly before activating media delivery.

## Installation
Back up `custom_components/zalo_bot`. Copy the included `custom_components/zalo_bot/` directory into the same place in your Home Assistant config, preserving config entries. Restart Home Assistant or reload the integration. Verify the binary sensors and send_message service; check that the server `/api/health` reports version 1.2.7.

## Limitations
This source audit and Python syntax tests are not substitutes for starting an actual Home Assistant 2026.10 instance or delivering a real Zalo message. No changes are made to `custom_components/conversational_assistant`, so its separate manager may still retry on HTTP 422 until patched.
