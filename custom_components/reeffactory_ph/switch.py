"""Switch platform for Reef Factory pH Meter controls."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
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
    """Set up switch entities."""
    coordinator: ReeffactoryCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            ReeffactorySoundSwitch(coordinator),
            ReeffactoryCalibrationUnlockSwitch(coordinator),
        ]
    )


class ReeffactorySoundSwitch(SwitchEntity):
    """Switch to control the device alarm sound."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_name = "Alarm Sound"
    _attr_icon = "mdi:volume-high"

    def __init__(self, coordinator: ReeffactoryCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.unique_id_prefix}_sound"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        return self._coordinator.available

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self._coordinator.signal_data_updated, self._handle_update
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                self._coordinator.signal_connection_state,
                self._handle_connection_state,
            )
        )
        self._handle_update()

    @callback
    def _handle_connection_state(self, _connected: bool) -> None:
        self.async_write_ha_state()

    @callback
    def _handle_update(self) -> None:
        if self._coordinator.data is not None:
            self._attr_is_on = self._coordinator.data.sound_enabled
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        """Turn on the alarm sound."""
        await self._coordinator.async_set_sound(True)

    async def async_turn_off(self, **kwargs) -> None:
        """Turn off the alarm sound."""
        await self._coordinator.async_set_sound(False)


class ReeffactoryCalibrationUnlockSwitch(SwitchEntity):
    """Safety switch that arms the calibration buttons for a limited time."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_name = "Calibration Unlock"

    def __init__(self, coordinator: ReeffactoryCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.unique_id_prefix}_calibration_unlock"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        return self._coordinator.available

    @property
    def is_on(self) -> bool:
        return self._coordinator.calibration_unlocked

    @property
    def icon(self) -> str:
        return "mdi:lock-open-variant" if self.is_on else "mdi:lock"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                self._coordinator.signal_connection_state,
                self._handle_state_change,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                self._coordinator.signal_calibration_lock,
                self._handle_state_change,
            )
        )
        self.async_write_ha_state()

    @callback
    def _handle_state_change(self, _state: bool) -> None:
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        """Unlock calibration buttons."""
        self._coordinator.set_calibration_unlocked(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        """Lock calibration buttons."""
        self._coordinator.set_calibration_unlocked(False)
        self.async_write_ha_state()