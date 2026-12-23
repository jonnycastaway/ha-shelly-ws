"""Config flow for Shelly WebSocket integration."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_DEVICE_TYPE,
    CONF_MODEL,
    DEFAULT_MODEL_DIMMER,
    DEFAULT_MODEL_EM,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEVICE_TYPE_DIMMER,
    DEVICE_TYPE_EM,
    DOMAIN,
    MODEL_NAMES,
)
from .websocket_client import (
    ShellyAuthError,
    ShellyRpcError,
    ShellyWebSocketClient,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME, default=DEFAULT_NAME): str,
        vol.Required(CONF_HOST): str,
        vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
        vol.Optional(CONF_USERNAME, default=""): str,
        vol.Optional(CONF_PASSWORD, default=""): str,
    }
)


def _detect_device_type(device_info: dict, status: dict) -> str:
    """Detect whether the Shelly is a dimmer or an EM1 energy meter."""
    if any(
        key.startswith(("em1:", "em1data:"))
        for key in status
    ):
        return DEVICE_TYPE_EM

    model = str(device_info.get("model") or "").upper()
    app = str(device_info.get("app") or "").upper()
    device_id = str(device_info.get("id") or "").upper()
    if (
        model.startswith("S4EM")
        or "EMMINI" in app
        or "EMMINI" in device_id
    ):
        return DEVICE_TYPE_EM
    return DEVICE_TYPE_DIMMER


def _model_display_name(device_info: dict, device_type: str) -> str:
    """Return a friendly model name for DeviceInfo."""
    for candidate in (device_info.get("model"), device_info.get("app")):
        if candidate and str(candidate) in MODEL_NAMES:
            return MODEL_NAMES[str(candidate)]
    raw = device_info.get("model") or device_info.get("app")
    if raw:
        return str(raw)
    if device_type == DEVICE_TYPE_EM:
        return DEFAULT_MODEL_EM
    return DEFAULT_MODEL_DIMMER


async def _probe_device(
    host: str, port: int, username: str, password: str
) -> tuple[dict, dict]:
    """Connect via WebSocket and fetch device info + status."""
    client = ShellyWebSocketClient(
        host=host,
        port=port,
        username=username or None,
        password=password or None,
        on_update=lambda _data: None,
    )
    await client.start()
    try:
        await client.wait_connected(5)
        device_info = await client.call("Shelly.GetDeviceInfo")
        try:
            status = await client.call("Shelly.GetStatus")
        except (ShellyAuthError, ShellyRpcError):
            status = {}
        return device_info, status
    finally:
        await client.stop()


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle the UI config flow."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input.get(CONF_PORT, DEFAULT_PORT)
            username = user_input.get(CONF_USERNAME, "").strip()
            password = user_input.get(CONF_PASSWORD, "").strip()
            name = user_input[CONF_NAME].strip()

            # Prevent duplicate entries for the same host
            await self.async_set_unique_id(f"{host}:{port}")
            self._abort_if_unique_id_configured()

            try:
                device_info, status = await _probe_device(
                    host, port, username, password
                )
            except ShellyAuthError:
                errors["base"] = "invalid_auth"
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ConnectionError):
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Unexpected error during connection test")
                errors["base"] = "unknown"
            else:
                device_type = _detect_device_type(device_info, status)
                model = _model_display_name(device_info, device_type)
                _LOGGER.debug(
                    "Shelly %s detected as %s (%s), status components: %s",
                    host,
                    device_type,
                    model,
                    sorted(status.keys()),
                )
                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_NAME: name,
                        CONF_HOST: host,
                        CONF_PORT: port,
                        CONF_USERNAME: username,
                        CONF_PASSWORD: password,
                        CONF_DEVICE_TYPE: device_type,
                        CONF_MODEL: model,
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )
