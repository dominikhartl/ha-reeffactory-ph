"""The Reef Factory pH Meter integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_NAME
from homeassistant.core import HomeAssistant

from .const import (
    CONF_PH_FILTER_MODE,
    CONF_PH_LIVE_DURING_CALIBRATION,
    CONF_PH_UPDATE_INTERVAL,
    DEFAULT_PH_FILTER_MODE,
    DEFAULT_PH_LIVE_DURING_CALIBRATION,
    DEFAULT_PH_UPDATE_INTERVAL,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import ReeffactoryCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Reef Factory pH Meter from a config entry."""
    coordinator = ReeffactoryCoordinator(
        hass=hass,
        host=entry.data[CONF_HOST],
        name=entry.data.get(CONF_NAME, "Reef Factory pH Meter"),
        serial_number=entry.data.get("serial_number"),
        firmware_version=entry.data.get("firmware_version", "0.0.0"),
        entry=entry,
        ph_update_interval=entry.options.get(
            CONF_PH_UPDATE_INTERVAL, DEFAULT_PH_UPDATE_INTERVAL
        ),
        ph_filter_mode=entry.options.get(CONF_PH_FILTER_MODE, DEFAULT_PH_FILTER_MODE),
        ph_live_during_calibration=entry.options.get(
            CONF_PH_LIVE_DURING_CALIBRATION, DEFAULT_PH_LIVE_DURING_CALIBRATION
        ),
    )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await coordinator.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply updated options live without reconnecting the WebSocket."""
    coordinator: ReeffactoryCoordinator = hass.data[DOMAIN][entry.entry_id]
    coordinator.update_options(
        ph_update_interval=entry.options.get(
            CONF_PH_UPDATE_INTERVAL, DEFAULT_PH_UPDATE_INTERVAL
        ),
        ph_filter_mode=entry.options.get(CONF_PH_FILTER_MODE, DEFAULT_PH_FILTER_MODE),
        ph_live_during_calibration=entry.options.get(
            CONF_PH_LIVE_DURING_CALIBRATION, DEFAULT_PH_LIVE_DURING_CALIBRATION
        ),
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    coordinator: ReeffactoryCoordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_stop()

    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
        if not hass.data[DOMAIN]:
            hass.data.pop(DOMAIN)
    return unload_ok