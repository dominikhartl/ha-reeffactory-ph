"""WebSocket connection manager for Reef Factory pH meter."""

from __future__ import annotations

import asyncio
import logging
import struct

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import (
    CALIBRATION_UNLOCK_TIMEOUT,
    DEFAULT_PH_FILTER_MODE,
    DEFAULT_PH_LIVE_DURING_CALIBRATION,
    DEFAULT_PH_UPDATE_INTERVAL,
    DOMAIN,
    PH_SCALE_FACTOR,
    PING_INTERVAL,
    PONG_TIMEOUT,
    SIGNAL_CALIBRATION_LOCK,
    SIGNAL_CONNECTION_STATE,
    SIGNAL_DATA_UPDATED,
    WS_PATH,
    WS_SUBPROTOCOL,
)
from .protocol import (
    PhSettings,
    build_message,
    encode_ph_value,
    parse_config_response,
    parse_message,
    parse_ph_settings,
)

_LOGGER = logging.getLogger(__name__)


class ReeffactoryCoordinator:
    """Manages the persistent WebSocket connection to a Reef Factory pH device."""

    def __init__(
        self,
        hass: HomeAssistant,
        host: str,
        name: str,
        serial_number: str | None = None,
        firmware_version: str = "0.0.0",
        entry: ConfigEntry | None = None,
        ph_update_interval: int = DEFAULT_PH_UPDATE_INTERVAL,
        ph_filter_mode: str = DEFAULT_PH_FILTER_MODE,
        ph_live_during_calibration: bool = DEFAULT_PH_LIVE_DURING_CALIBRATION,
    ) -> None:
        self.hass = hass
        self.host = host
        self.name = name
        self.serial_number: str | None = serial_number
        self.firmware_version: str = firmware_version or "0.0.0"
        self.data: PhSettings | None = None
        self.available: bool = False
        self.calibration_unlocked: bool = False
        self.ph_update_interval: int = ph_update_interval
        self.ph_filter_mode: str = ph_filter_mode
        self.ph_live_during_calibration: bool = ph_live_during_calibration
        self._entry = entry

        signal_id = entry.entry_id if entry is not None else (serial_number or host)
        self.signal_data_updated = f"{SIGNAL_DATA_UPDATED}_{signal_id}"
        self.signal_connection_state = f"{SIGNAL_CONNECTION_STATE}_{signal_id}"
        self.signal_calibration_lock = f"{SIGNAL_CALIBRATION_LOCK}_{signal_id}"

        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._session: aiohttp.ClientSession | None = None
        self._connect_task: asyncio.Task | None = None
        self._listen_task: asyncio.Task | None = None
        self._ping_task: asyncio.Task | None = None
        self._reconnect_task: asyncio.Task | None = None
        self._cal_lock_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._pong_received = asyncio.Event()
        self._retry_count = 0

    @property
    def unique_id_prefix(self) -> str:
        """Return a stable unique ID prefix for entities."""
        return self.serial_number or self.host

    @property
    def device_info(self) -> dict:
        """Return device info for the HA device registry."""
        info: dict = {
            "identifiers": {(DOMAIN, self.unique_id_prefix)},
            "name": self.name,
            "manufacturer": "Reef Factory",
            "model": "pH Meter",
            "sw_version": self.firmware_version,
            "configuration_url": f"http://{self.host}",
        }
        if self.serial_number:
            info["serial_number"] = self.serial_number
        return info

    @callback
    def update_options(
        self,
        ph_update_interval: int,
        ph_filter_mode: str,
        ph_live_during_calibration: bool,
    ) -> None:
        """Update pH filter options live without reconnecting."""
        new_opts = (ph_update_interval, ph_filter_mode, ph_live_during_calibration)
        old_opts = (
            self.ph_update_interval,
            self.ph_filter_mode,
            self.ph_live_during_calibration,
        )
        if new_opts == old_opts:
            return
        self.ph_update_interval = ph_update_interval
        self.ph_filter_mode = ph_filter_mode
        self.ph_live_during_calibration = ph_live_during_calibration
        _LOGGER.info(
            "Updated pH filter options on %s: interval=%ss, mode=%s, live_during_cal=%s",
            self.host,
            ph_update_interval,
            ph_filter_mode,
            ph_live_during_calibration,
        )
        if self.data is not None:
            async_dispatcher_send(self.hass, self.signal_data_updated)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def async_start(self) -> None:
        """Start the WebSocket connection without blocking HA startup."""
        self._stop_event.clear()
        if self._connect_task and not self._connect_task.done():
            return
        self._connect_task = self.hass.async_create_background_task(
            self._connect(),
            f"{DOMAIN}_{self.host}_connect",
        )

    async def async_stop(self) -> None:
        """Disconnect and clean up all resources."""
        self._stop_event.set()
        self._cancel_cal_lock_timer()
        self.calibration_unlocked = False
        for task_attr in ("_connect_task", "_ping_task", "_reconnect_task"):
            task = getattr(self, task_attr)
            if task and not task.done():
                task.cancel()
            setattr(self, task_attr, None)
        if self._ws and not self._ws.closed and self.serial_number:
            try:
                leave_payload = self.serial_number.encode("ascii") + b"\x00"
                msg = build_message(
                    self.serial_number, "pmConnect", "leave", payload=leave_payload
                )
                await self._ws.send_bytes(msg)
            except Exception:  # noqa: BLE001
                pass
        if self._listen_task and not self._listen_task.done():
            self._listen_task.cancel()
        self._listen_task = None
        if self._ws and not self._ws.closed:
            await self._ws.close()
        if self._session and not self._session.closed:
            await self._session.close()
        self._ws = None
        self._session = None

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    async def _close_connection(self) -> None:
        """Close existing WebSocket and session if open."""
        current = asyncio.current_task()
        for task_attr in (
            "_connect_task",
            "_listen_task",
            "_ping_task",
            "_reconnect_task",
        ):
            task = getattr(self, task_attr)
            if task and task is not current and not task.done():
                task.cancel()
            if task is not current:
                setattr(self, task_attr, None)
        if self._ws and not self._ws.closed:
            await self._ws.close()
        if self._session and not self._session.closed:
            await self._session.close()
        self._ws = None
        self._session = None

    async def _connect(self) -> None:
        """Establish a WebSocket connection to the device."""
        if self._stop_event.is_set():
            return
        url = f"ws://{self.host}/{WS_PATH}"
        try:
            await self._close_connection()
            self._session = aiohttp.ClientSession()
            self._ws = await self._session.ws_connect(
                url, protocols=[WS_SUBPROTOCOL], timeout=10
            )
            self._retry_count = 0
            _LOGGER.debug("Connected to %s", url)

            # Request device config (serial number + firmware version)
            msg = build_message("0000000000000000", "get", "config")
            await self._ws.send_bytes(msg)

            self._listen_task = self.hass.async_create_background_task(
                self._listen(),
                f"{DOMAIN}_{self.host}_listen",
            )
            self._ping_task = self.hass.async_create_background_task(
                self._ping_loop(),
                f"{DOMAIN}_{self.host}_ping",
            )

        except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as err:
            _LOGGER.warning("Connection to %s failed: %s", self.host, err)
            if self._session and not self._session.closed:
                await self._session.close()
            self._ws = None
            self._session = None
            self._set_unavailable("connection failed")
            self._schedule_reconnect_task()
        finally:
            if self._connect_task is asyncio.current_task():
                self._connect_task = None

    async def _listen(self) -> None:
        """Read incoming WebSocket messages until disconnection."""
        try:
            async for ws_msg in self._ws:  # type: ignore[union-attr]
                if ws_msg.type == aiohttp.WSMsgType.BINARY:
                    self._handle_message(ws_msg.data)
                elif ws_msg.type in (
                    aiohttp.WSMsgType.ERROR,
                    aiohttp.WSMsgType.CLOSE,
                    aiohttp.WSMsgType.CLOSING,
                    aiohttp.WSMsgType.CLOSED,
                ):
                    break
        except asyncio.CancelledError:
            return
        except Exception:
            _LOGGER.exception("WebSocket listener error for %s", self.host)
        finally:
            if not self._stop_event.is_set():
                self._set_unavailable("websocket disconnected")
                await self._cleanup_and_reconnect()

    def _set_unavailable(self, reason: str = "offline") -> None:
        """Mark the device as unavailable, relock calibration, and notify entities."""
        self._cancel_cal_lock_timer()
        cal_changed = self.calibration_unlocked
        self.calibration_unlocked = False
        if cal_changed:
            _LOGGER.info("Calibration relocked (%s) for %s", reason, self.host)
            async_dispatcher_send(self.hass, self.signal_calibration_lock, False)
        if self.available:
            self.available = False
            async_dispatcher_send(self.hass, self.signal_connection_state, False)

    async def _cleanup_and_reconnect(self) -> None:
        """Close current session and schedule reconnect."""
        await self._close_connection()
        self._schedule_reconnect_task()

    def _schedule_reconnect_task(self) -> None:
        """Start the reconnect timer without blocking the caller."""
        if self._stop_event.is_set():
            return
        if self._reconnect_task and not self._reconnect_task.done():
            return
        self._reconnect_task = self.hass.async_create_background_task(
            self._schedule_reconnect(),
            f"{DOMAIN}_{self.host}_reconnect",
        )

    async def _schedule_reconnect(self) -> None:
        """Reconnect with progressive back-off."""
        if self._stop_event.is_set():
            return
        self._retry_count += 1
        if self._retry_count <= 3:
            delay = 5
        elif self._retry_count <= 10:
            delay = 15
        else:
            delay = 30
        _LOGGER.debug(
            "Reconnecting to %s in %ss (attempt %d)",
            self.host,
            delay,
            self._retry_count,
        )
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        self._reconnect_task = None
        if not self._stop_event.is_set():
            self._connect_task = self.hass.async_create_background_task(
                self._connect(),
                f"{DOMAIN}_{self.host}_connect",
            )

    # ------------------------------------------------------------------
    # Message handling
    # ------------------------------------------------------------------

    @callback
    def _handle_message(self, data: bytes) -> None:
        """Parse and dispatch an incoming binary message."""
        msg = parse_message(data)

        if msg.command == "refresh" and msg.subcommand == "config":
            self._handle_config(msg.payload)
        elif msg.command == "pmRefresh" and msg.subcommand == "settings":
            self._handle_ph_settings(msg.payload)
        elif msg.command == "pong":
            self._pong_received.set()

    def _handle_config(self, payload: bytes) -> None:
        """Process the config response to get serial number and firmware."""
        config = parse_config_response(payload)
        if config["serial_number"]:
            self.serial_number = config["serial_number"]
        if config["firmware_version"]:
            self.firmware_version = config["firmware_version"]

        if self._entry is not None:
            updated_data = dict(self._entry.data)
            changed = False
            if (
                self.serial_number
                and updated_data.get("serial_number") != self.serial_number
            ):
                updated_data["serial_number"] = self.serial_number
                changed = True
            if (
                self.firmware_version
                and updated_data.get("firmware_version") != self.firmware_version
            ):
                updated_data["firmware_version"] = self.firmware_version
                changed = True
            if changed:
                self.hass.config_entries.async_update_entry(
                    self._entry, data=updated_data
                )

        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get_device(
            identifiers={(DOMAIN, self.unique_id_prefix)}
        )
        if device is not None:
            update_kwargs: dict[str, str] = {"sw_version": self.firmware_version}
            if self.serial_number:
                update_kwargs["serial_number"] = self.serial_number
            dev_reg.async_update_device(device.id, **update_kwargs)

        self.available = True
        _LOGGER.info(
            "Reef Factory device %s, firmware %s",
            self.serial_number,
            self.firmware_version,
        )
        async_dispatcher_send(self.hass, self.signal_connection_state, True)
        self.hass.async_create_background_task(
            self._subscribe(),
            f"{DOMAIN}_{self.host}_subscribe",
        )

    async def _subscribe(self) -> None:
        """Send pmConnect/join to start receiving pH data."""
        if not self._ws or self._ws.closed or not self.serial_number:
            return
        join_payload = self.serial_number.encode("ascii") + b"\x00"
        msg = build_message(
            self.serial_number, "pmConnect", "join", payload=join_payload
        )
        try:
            await self._ws.send_bytes(msg)
        except (aiohttp.ClientError, OSError) as err:
            _LOGGER.warning("Failed to send pmConnect/join to %s: %s", self.host, err)

    def _handle_ph_settings(self, payload: bytes) -> None:
        """Decode pH data and notify sensor entities."""
        try:
            self.data = parse_ph_settings(payload, self.firmware_version)
        except (ValueError, struct.error) as err:
            _LOGGER.warning("Ignoring invalid pmRefresh/settings payload: %s", err)
            return
        if not self.available:
            self.available = True
            async_dispatcher_send(self.hass, self.signal_connection_state, True)
        async_dispatcher_send(self.hass, self.signal_data_updated)

    # ------------------------------------------------------------------
    # Ping / pong
    # ------------------------------------------------------------------

    async def _ping_loop(self) -> None:
        """Send periodic pings and verify pong responses."""
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(PING_INTERVAL)
                if not self._ws or self._ws.closed:
                    break
                self._pong_received.clear()
                serial = self.serial_number or "0000000000000000"
                msg = build_message(serial, "ping", "ping")
                try:
                    await self._ws.send_bytes(msg)
                except Exception:
                    if self._ws and not self._ws.closed:
                        await self._ws.close()
                    break
                try:
                    await asyncio.wait_for(
                        self._pong_received.wait(), timeout=PONG_TIMEOUT
                    )
                except asyncio.TimeoutError:
                    _LOGGER.warning("Pong timeout from %s", self.host)
                    if self._ws and not self._ws.closed:
                        await self._ws.close()
                    break
        except asyncio.CancelledError:
            return

    # ------------------------------------------------------------------
    # Calibration safety lock
    # ------------------------------------------------------------------

    def _cancel_cal_lock_timer(self) -> None:
        """Cancel any running calibration auto-relock timer."""
        if self._cal_lock_task and not self._cal_lock_task.done():
            self._cal_lock_task.cancel()
        self._cal_lock_task = None

    @callback
    def set_calibration_unlocked(self, unlocked: bool) -> None:
        """Lock or unlock calibration buttons with automatic relock."""
        if unlocked and not self.available:
            raise HomeAssistantError(
                "Device is offline; calibration cannot be unlocked."
            )
        self._cancel_cal_lock_timer()
        changed = self.calibration_unlocked != unlocked
        self.calibration_unlocked = unlocked
        if unlocked:
            self._cal_lock_task = self.hass.async_create_background_task(
                self._auto_relock_calibration(),
                f"{DOMAIN}_{self.host}_cal_lock",
            )
            if changed:
                _LOGGER.info(
                    "Calibration unlocked for %ss on %s",
                    CALIBRATION_UNLOCK_TIMEOUT,
                    self.host,
                )
        elif changed:
            _LOGGER.info("Calibration manually locked on %s", self.host)
        if changed:
            async_dispatcher_send(self.hass, self.signal_calibration_lock, unlocked)

    async def _auto_relock_calibration(self) -> None:
        """Automatically relock calibration after the timeout."""
        try:
            await asyncio.sleep(CALIBRATION_UNLOCK_TIMEOUT)
        except asyncio.CancelledError:
            return
        self._cal_lock_task = None
        if self.calibration_unlocked:
            self.calibration_unlocked = False
            _LOGGER.info(
                "Calibration auto-relocked after %ss on %s",
                CALIBRATION_UNLOCK_TIMEOUT,
                self.host,
            )
            async_dispatcher_send(self.hass, self.signal_calibration_lock, False)

    def _ensure_calibration_unlocked(self) -> None:
        """Guard against calibration calls while locked and extend the timer."""
        if not self.calibration_unlocked:
            raise HomeAssistantError(
                "Calibration is locked. Turn on 'Calibration Unlock' first."
            )
        self.set_calibration_unlocked(True)

    # ------------------------------------------------------------------
    # Device commands
    # ------------------------------------------------------------------

    async def _send_command(
        self,
        command: str,
        subcommand: str,
        payload: bytes | None = None,
    ) -> None:
        """Send a command to the device."""
        if not self._ws or self._ws.closed or not self.serial_number:
            raise ConnectionError("Not connected to device")
        msg = build_message(self.serial_number, command, subcommand, payload=payload)
        await self._ws.send_bytes(msg)

    async def async_calibration_start(self) -> None:
        """Begin a calibration cycle."""
        self._ensure_calibration_unlocked()
        await self._send_command("pmSet", "calibrationStart")

    async def async_calibration_low(self) -> None:
        """Confirm pH 4 (low-point) calibration."""
        self._ensure_calibration_unlocked()
        await self._send_command("pmSet", "calibrationLow")

    async def async_calibration_high(self) -> None:
        """Confirm pH 7 (high-point) calibration."""
        self._ensure_calibration_unlocked()
        await self._send_command("pmSet", "calibrationHigh")

    async def async_calibration_stop(self) -> None:
        """Cancel an in-progress calibration (always allowed while online)."""
        await self._send_command("pmSet", "calibrationStop")

    async def async_set_sound(self, enabled: bool) -> None:
        """Turn device alarm sound on or off."""
        await self._send_command("pmSound", "on" if enabled else "off")

    async def async_set_alarm_thresholds(
        self, alarm_low: float, alarm_high: float
    ) -> None:
        """Update alarm pH thresholds on the device."""
        payload = bytearray(17)
        struct.pack_into(">I", payload, 0, int(round(alarm_low * PH_SCALE_FACTOR)))
        struct.pack_into(">I", payload, 4, int(round(alarm_high * PH_SCALE_FACTOR)))
        await self._send_command("pmSet", "settings", bytes(payload))

    async def async_adjust_ph(self, value: float) -> None:
        """Apply a pH measurement adjustment/offset."""
        await self._send_command("pmSet", "adjust", encode_ph_value(value))