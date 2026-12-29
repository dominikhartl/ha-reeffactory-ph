"""Button platform for Reef Factory pH Meter calibration."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import ReeffactoryCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up calibration button entities."""
    coordinator: ReeffactoryCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            ReeffactoryCalibrationButton(
                coordinator,
                key="start_cal_4",
                name="Start Calibration pH 4",
                icon="mdi:beaker-outline",
                action=coordinator.async_calibration_start,
            ),
            ReeffactoryCalibrationButton(
                coordinator,
                key="confirm_cal_4",
                name="Confirm Calibration pH 4",
                icon="mdi:check-circle-outline",
                action=coordinator.async_calibration_low,
            ),
            ReeffactoryCalibrationButton(
                coordinator,
                key="start_cal_7",
                name="Start Calibration pH 7",
                icon="mdi:beaker-outline",
                action=coordinator.async_calibration_start,
            ),
            ReeffactoryCalibrationButton(
                coordinator,
                key="confirm_cal_7",
                name="Confirm Calibration pH 7",
                icon="mdi:check-circle-outline",
                action=coordinator.async_calibration_high,
            ),
            ReeffactoryCalibrationButton(
                coordinator,
                key="cancel_cal",
                name="Cancel Calibration",
                icon="mdi:close-circle-outline",
                action=coordinator.async_calibration_stop,
            ),
        ]
    )


class ReeffactoryCalibrationButton(ButtonEntity):
    """A button entity that sends a calibration command to the device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: ReeffactoryCoordinator,
        key: str,
        name: str,
        icon: str,
        action,
    ) -> None:
        self._coordinator = coordinator
        self._action = action
        self._attr_unique_id = f"{coordinator.unique_id_prefix}_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        return self._coordinator.available

    async def async_added_to_hass(self) -> None:
        """Subscribe to connection state updates."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                self._coordinator.signal_connection_state,
                self._handle_connection_state,
            )
        )
        self.async_write_ha_state()

    @callback
    def _handle_connection_state(self, _connected: bool) -> None:
        """Refresh availability when connection state changes."""
        self.async_write_ha_state()

    async def async_press(self) -> None:
        """Handle the button press."""
        await self._action()