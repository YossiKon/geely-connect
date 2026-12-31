"""What Proximity Lock goes by besides the phones: a radius, what it does, and
from which hour until which (proximity.py). Loaded, like that, only for an owner
who has chosen a phone."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from typing import Any

from homeassistant.components.number import NumberDeviceClass, NumberMode, RestoreNumber
from homeassistant.components.select import SelectEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.time import TimeEntity
from homeassistant.const import STATE_ON, UnitOfLength
from homeassistant.core import State
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .const import CONF_PROXIMITY_SINCE, DOMAIN

# The entities below without which it cannot tell what it is to do, each by its
# platform and the end of its unique id.
SETTINGS = (("number", "num_proximity_radius"), ("select", "sel_proximity_mode"),
            ("time", "time_proximity_from"), ("time", "time_proximity_until"))

# What it does, by the option's name: whether it unlocks, and whether it locks.
# Cars with a phone for a key let each be chosen by itself.
MODES = {"Unlock and lock": (True, True), "Lock only": (False, True), "Unlock only": (True, False)}


class ProximitySettings:
    """What the switch and the entities beside it share."""

    def __init__(self, since: datetime | None = None) -> None:
        # When the phones were chosen; None: in v1.72.0.
        self.since = since
        # The car opens in the last metres before the door then. Any less, and most
        # who come wait there for it.
        self.radius: float = 10
        self.mode = "Unlock and lock"
        # Whether it unlocks the car where it stands at home, too.
        self.at_home = False
        # The same hour twice, as it is to begin with, is all day.
        self.hours = {"from": time(0), "until": time(0)}
        self.changed: Callable[[], None] = lambda: None
        # What the diagnostics report says of it: the switch's to fill.
        self.report: Callable[[], dict] = dict

    def works_at(self, hour: time) -> bool:
        """Whether it is the time for it: over midnight, where it ends at an
        earlier hour than it begins."""
        begins, ends = self.hours["from"], self.hours["until"]
        if begins < ends:
            return begins <= hour < ends
        return begins == ends or hour >= begins or hour < ends


def proximity_settings(bundle: dict) -> ProximitySettings:
    """A car's own, made by whichever of its entities comes first."""
    if "proximity" not in bundle:
        since = bundle["coordinator"].config_entry.options.get(CONF_PROXIMITY_SINCE)
        bundle["proximity"] = ProximitySettings(dt_util.parse_datetime(since) if since else None)
    return bundle["proximity"]


class Remembered(RestoreEntity):
    """Kept over a restart, but not from before the phones were chosen. Home
    Assistant remembers an entity that is gone for a week: with the box for beta
    features unticked and ticked again, Proximity Lock would be on before its owner
    turned it on, by the settings of last time."""

    _settings: ProximitySettings

    async def async_get_last_state(self) -> State | None:
        last, since = await super().async_get_last_state(), self._settings.since
        return last if last is None or since is None or last.last_updated >= since else None


class _Setting:
    """A setting of Proximity Lock, kept over a restart."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    def __init__(self, bundle: dict) -> None:
        vin = bundle["vin"]
        self._settings = proximity_settings(bundle)
        self._vin = vin
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({vin})")


class GeelyProximityRadius(_Setting, Remembered, RestoreNumber):
    """How near a phone has to be for the car to unlock, and how far for it to
    lock."""

    _attr_name = "Proximity Radius"
    _attr_icon = "mdi:map-marker-radius"
    _attr_device_class = NumberDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.METERS
    _attr_native_min_value = 5
    _attr_native_max_value = 500
    _attr_native_step = 5
    _attr_mode = NumberMode.BOX

    def __init__(self, bundle: dict) -> None:
        super().__init__(bundle)
        self._attr_unique_id = f"geely_{self._vin}_num_proximity_radius"

    @property
    def native_value(self) -> float:
        return self._settings.radius

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data() if await self.async_get_last_state() else None
        if last is not None and last.native_value is not None:
            self._settings.radius = last.native_value
            self._settings.changed()

    async def async_set_native_value(self, value: float) -> None:
        self._settings.radius = value
        self._settings.changed()
        self.async_write_ha_state()


class GeelyProximityMode(_Setting, Remembered, SelectEntity):
    """Whether it unlocks the car, locks it, or both."""

    _attr_name = "Proximity Lock Mode"
    _attr_icon = "mdi:lock-open-check"
    _attr_options = list(MODES)

    def __init__(self, bundle: dict) -> None:
        super().__init__(bundle)
        self._attr_unique_id = f"geely_{self._vin}_sel_proximity_mode"

    @property
    def current_option(self) -> str:
        return self._settings.mode

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in MODES:
            self._settings.mode = last.state
            self._settings.changed()

    async def async_select_option(self, option: str) -> None:
        self._settings.mode = option
        self._settings.changed()
        self.async_write_ha_state()


class GeelyProximityAtHome(_Setting, Remembered, SwitchEntity):
    """Whether it unlocks the car at home as well. Off, it only locks it there."""

    _attr_name = "Proximity Unlock At Home"
    _attr_icon = "mdi:home-lock-open"

    def __init__(self, bundle: dict) -> None:
        super().__init__(bundle)
        self._attr_unique_id = f"geely_{self._vin}_sw_proximity_at_home"

    @property
    def is_on(self) -> bool:
        return self._settings.at_home

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_ON:
            self._settings.at_home = True
            self._settings.changed()

    async def async_turn_on(self, **_: Any) -> None:
        self._set(True)

    async def async_turn_off(self, **_: Any) -> None:
        self._set(False)

    def _set(self, on: bool) -> None:
        self._settings.at_home = on
        self._settings.changed()
        self.async_write_ha_state()


class GeelyProximityHour(_Setting, Remembered, TimeEntity):
    """When Proximity Lock begins to work, or ends, while it is on."""

    def __init__(self, bundle: dict, which: str) -> None:
        super().__init__(bundle)
        self._which = which
        self._attr_unique_id = f"geely_{self._vin}_time_proximity_{which}"
        self._attr_name = f"Proximity Lock {which.title()}"
        self._attr_icon = "mdi:clock-start" if which == "from" else "mdi:clock-end"

    @property
    def native_value(self) -> time:
        return self._settings.hours[self._which]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        hour = dt_util.parse_time(last.state) if last is not None else None
        if hour is not None:
            self._settings.hours[self._which] = hour
            self._settings.changed()

    async def async_set_value(self, value: time) -> None:
        self._settings.hours[self._which] = value
        self._settings.changed()
        self.async_write_ha_state()
