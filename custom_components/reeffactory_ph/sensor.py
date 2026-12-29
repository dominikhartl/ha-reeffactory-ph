"""Sensor platform for Reef Factory pH Meter."""

from __future__ import annotations

import time

from homeassistant.components.sensor import (
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, PH_FILTER_MODE_AVERAGE
from .coordinator import ReeffactoryCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up pH sensor entities."""
    coordinator: ReeffactoryCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            ReeffactoryPhSensor(coordinator),
            ReeffactoryPhAdjustmentSensor(coordinator),
        ]
    )


class ReeffactoryPhSensor(SensorEntity):
    """Current pH measurement sensor with optional smoothing/throttling."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_name = "pH"
    _attr_native_unit_of_measurement = "pH"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:water"

    def __init__(self, coordinator: ReeffactoryCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.unique_id_prefix}_ph"
        self._attr_device_info = coordinator.device_info
        self._samples: list[float] = []
        self._last_write: float | None = None
        self._applied_options: tuple[int, str, bool] | None = None

    @property
    def available(self) -> bool:
        """Return True if the device is connected."""
        return self._coordinator.available

    async def async_added_to_hass(self) -> None:
        """Subscribe to data, connection state, and calibration lock updates."""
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
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                self._coordinator.signal_calibration_lock,
                self._handle_calibration_lock,
            )
        )
        self._handle_update()

    @callback
    def _handle_connection_state(self, connected: bool) -> None:
        """Refresh availability and reset filter window on disconnect."""
        if not connected:
            self._samples.clear()
            self._last_write = None
        self.async_write_ha_state()

    @callback
    def _handle_calibration_lock(self, unlocked: bool) -> None:
        """Bypass or resume filtering when calibration lock changes."""
        if not self._coordinator.ph_live_during_calibration:
            return
        self._samples.clear()
        if unlocked and self._coordinator.data is not None:
            self._attr_native_value = self._coordinator.data.current_ph
            self._last_write = time.monotonic()
            self.async_write_ha_state()
        elif not unlocked and self._coordinator.available:
            self._last_write = time.monotonic()

    @callback
    def _handle_update(self) -> None:
        """Update state from coordinator data using the configured filter."""
        data = self._coordinator.data
        if data is None:
            self.async_write_ha_state()
            return

        interval = self._coordinator.ph_update_interval
        mode = self._coordinator.ph_filter_mode
        live_cal = self._coordinator.ph_live_during_calibration
        current_options = (interval, mode, live_cal)
        if current_options != self._applied_options:
            self._applied_options = current_options
            self._samples.clear()
            self._last_write = None

        raw_ph = data.current_ph
        now = time.monotonic()

        if interval <= 0 or (live_cal and self._coordinator.calibration_unlocked):
            self._samples.clear()
            self._attr_native_value = raw_ph
            self._last_write = now
            self.async_write_ha_state()
            return

        if self._last_write is None:
            self._attr_native_value = raw_ph
            self._samples.clear()
            self._last_write = now
            self.async_write_ha_state()
            return

        self._samples.append(raw_ph)
        if now - self._last_write < interval:
            return

        if mode == PH_FILTER_MODE_AVERAGE:
            new_value = round(sum(self._samples) / len(self._samples), 2)
        else:
            new_value = raw_ph

        self._samples.clear()
        self._last_write = now
        self._attr_native_value = new_value
        self.async_write_ha_state()


class ReeffactoryPhAdjustmentSensor(SensorEntity):
    """pH adjustment/offset sensor (read-only, disabled by default)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_name = "pH Adjustment"
    _attr_native_unit_of_measurement = "pH"
    _attr_icon = "mdi:tune"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: ReeffactoryCoordinator) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.unique_id_prefix}_ph_adjustment"
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        """Return True if the device is connected."""
        return self._coordinator.available

    async def async_added_to_hass(self) -> None:
        """Subscribe to data and connection state updates."""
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
        """Refresh availability when connection state changes."""
        self.async_write_ha_state()

    @callback
    def _handle_update(self) -> None:
        """Update state from coordinator data."""
        if self._coordinator.data is not None:
            self._attr_native_value = self._coordinator.data.adjustment
        self.async_write_ha_state()