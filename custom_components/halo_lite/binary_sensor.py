"""Advertisement-presence binary sensor for Astral Pool Halo Lite devices."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.components import bluetooth
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.bluetooth import (
    BluetoothCallbackMatcher,
    BluetoothChange,
    BluetoothServiceInfoBleak,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from . import HaloConfigEntry
from .const import CONF_SERIAL, DOMAIN

# These devices only advertise over BLE while powered on (a Viron pump is
# powered by, and advertises through, the chlorinator), so "no advertisement
# for a while" means off. Flag off after this long without an advertisement,
# checked on a shorter cadence so the off edge lands within CHECK_INTERVAL of
# that point. The gap absorbs a few missed advertisements without flapping.
OFF_AFTER = timedelta(minutes=5)
CHECK_INTERVAL = timedelta(seconds=30)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HaloConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the advertisement-presence binary sensor."""
    async_add_entities([HaloAdvertisingBinarySensor(entry)])


class HaloAdvertisingBinarySensor(BinarySensorEntity):
    """On while the device is advertising over BLE.

    A device like the Viron pump only advertises while it is powered on, so the
    presence of its advertisement is a reliable "running" signal. This is
    entirely passive: it listens for advertisements and never connects to the
    device, so it never contends for the device's single connection slot.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "status"
    _attr_device_class = BinarySensorDeviceClass.POWER
    _attr_should_poll = False

    def __init__(self, entry: HaloConfigEntry) -> None:
        self._address: str = entry.data[CONF_ADDRESS]
        self._attr_unique_id = f"{self._address}_advertising"
        # Monotonic time of the newest advertisement, on the bluetooth clock.
        self._last_seen: float | None = None
        serial = entry.data.get(CONF_SERIAL)
        self._attr_device_info = DeviceInfo(
            connections={(dr.CONNECTION_BLUETOOTH, self._address)},
            identifiers={(DOMAIN, self._address)},
            manufacturer="Astral Pool / Fabtronics",
            name=entry.title,
            serial_number=str(serial) if serial else None,
        )

    async def async_added_to_hass(self) -> None:
        # Seed from the last cached advertisement, judged by its real age so a
        # stale cache entry does not show as on after a restart.
        self._refresh()

        self.async_on_remove(
            bluetooth.async_register_callback(
                self.hass,
                self._advertisement_seen,
                BluetoothCallbackMatcher(address=self._address, connectable=False),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )
        self.async_on_remove(
            async_track_time_interval(self.hass, self._check_stale, CHECK_INTERVAL)
        )

    @callback
    def _refresh(self) -> bool:
        """Recompute the state, returning True if it changed.

        Home Assistant does not run callbacks for an advertisement identical
        to the previous one, but it does record when that one was heard. So
        read the time from the last service info rather than relying on the
        callback alone, or a steadily advertising device would look off.
        """
        info = bluetooth.async_last_service_info(
            self.hass, self._address, connectable=False
        )
        if info is not None:
            self._mark_seen(info.time)
        is_on = (
            self._last_seen is not None
            and bluetooth.MONOTONIC_TIME() - self._last_seen
            <= OFF_AFTER.total_seconds()
        )
        changed = is_on != self._attr_is_on
        self._attr_is_on = is_on
        return changed

    @callback
    def _mark_seen(self, seen: float) -> None:
        if self._last_seen is None or seen > self._last_seen:
            self._last_seen = seen

    @callback
    def _advertisement_seen(
        self, service_info: BluetoothServiceInfoBleak, change: BluetoothChange
    ) -> None:
        self._mark_seen(service_info.time)
        if self._refresh():
            self.async_write_ha_state()

    @callback
    def _check_stale(self, now: datetime) -> None:
        if self._refresh():
            self.async_write_ha_state()
