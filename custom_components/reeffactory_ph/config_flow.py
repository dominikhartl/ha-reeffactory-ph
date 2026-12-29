"""Config flow for Reef Factory pH Meter integration."""

from __future__ import annotations

import asyncio
import logging

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import callback

from .const import (
    CONF_PH_FILTER_MODE,
    CONF_PH_LIVE_DURING_CALIBRATION,
    CONF_PH_UPDATE_INTERVAL,
    DEFAULT_PH_FILTER_MODE,
    DEFAULT_PH_LIVE_DURING_CALIBRATION,
    DEFAULT_PH_UPDATE_INTERVAL,
    DOMAIN,
    PH_FILTER_MODES,
    WS_PATH,
    WS_SUBPROTOCOL,
)
from .protocol import build_message, parse_config_response, parse_message

_LOGGER = logging.getLogger(__name__)

DEFAULT_NAME = "Reef Factory pH Meter"


class ReeffactoryPhConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Reef Factory pH Meter."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> ReeffactoryPhOptionsFlow:
        """Return the options flow handler."""
        return ReeffactoryPhOptionsFlow()

    async def async_step_user(
        self, user_input: dict | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial step: manual IP entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            try:
                config = await self._async_get_device_config(host)
            except Exception:
                _LOGGER.exception("Failed to connect to %s", host)
                errors["base"] = "cannot_connect"
            else:
                serial = config["serial_number"]
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=user_input.get(CONF_NAME, DEFAULT_NAME),
                    data={
                        CONF_HOST: host,
                        CONF_NAME: user_input.get(CONF_NAME, DEFAULT_NAME),
                        "serial_number": serial,
                        "firmware_version": config["firmware_version"],
                    },
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Optional(CONF_NAME, default=DEFAULT_NAME): str,
                }
            ),
            errors=errors,
        )

    async def _async_get_device_config(self, host: str) -> dict[str, str]:
        """Connect briefly to the device and retrieve its serial + firmware."""
        url = f"ws://{host}/{WS_PATH}"
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(
                url, protocols=[WS_SUBPROTOCOL], timeout=10
            ) as ws:
                msg = build_message("0000000000000000", "get", "config")
                await ws.send_bytes(msg)
                async with asyncio.timeout(10):
                    async for ws_msg in ws:
                        if ws_msg.type == aiohttp.WSMsgType.BINARY:
                            parsed = parse_message(ws_msg.data)
                            if (
                                parsed.command == "refresh"
                                and parsed.subcommand == "config"
                            ):
                                return parse_config_response(parsed.payload)
        raise ConnectionError("No config response from device")


class ReeffactoryPhOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow for Reef Factory pH Meter."""

    async def async_step_init(
        self, user_input: dict | None = None
    ) -> config_entries.ConfigFlowResult:
        """Manage pH filter options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_PH_UPDATE_INTERVAL,
                    default=opts.get(
                        CONF_PH_UPDATE_INTERVAL, DEFAULT_PH_UPDATE_INTERVAL
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=600)),
                vol.Required(
                    CONF_PH_FILTER_MODE,
                    default=opts.get(CONF_PH_FILTER_MODE, DEFAULT_PH_FILTER_MODE),
                ): vol.In(PH_FILTER_MODES),
                vol.Required(
                    CONF_PH_LIVE_DURING_CALIBRATION,
                    default=opts.get(
                        CONF_PH_LIVE_DURING_CALIBRATION,
                        DEFAULT_PH_LIVE_DURING_CALIBRATION,
                    ),
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)