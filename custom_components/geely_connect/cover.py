"""Cover entities: sunshade (sun-curtain), sunroof and all windows.

Service `RWS_2` with `target=sunshade|sunroof|window` - same on Geely /
Zeekr. A car whose catalogue speaks the 1.0 scheme (an E2, #72) moves its
windows with `RWS` and `rws` instead: start `window` to open, stop `all` to
close.

Open and close only, and that is the whole of what the API offers rather than
a gap in this file. The capability catalogue looks like it promises more: an
EX5 declares `remote_control_skylight_2`, `remote_control_curtain_2` and
`remote_control_window_2` with `valueRange: "0|100"` and a step of 4, which
reads exactly like positional control. An owner probed it on a real car (#35)
with the position passed four ways alongside `target` - `position`, `open`,
`rws.position` and the catalogue's own `skylight_open` - at several values.
Every one of them opened the roof or the blind FULLY: the position is ignored
and the command falls back to plain open.

So `valueRange` in that catalogue is declaration-side only, and not evidence
that a command accepts a value. Worth remembering before reading a range in
any other entry as a feature - which is the same lesson the parameter names
taught in #4, where the catalogue's own spellings were not the request's.
"""
# -----------------------------------------------------------------------------
# Portions of this file - the reverse-engineered Geely protocol / field mappings
# (the parts that required protocol research) - are derived from
# nitaybz/geely-global-ha, used under the MIT License. See NOTICE.txt.
# Original framework, security hardening and transport are our own work.
# -----------------------------------------------------------------------------
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import GeelyControlError, redact
from .const import (
    DOMAIN,
    RWS_1_0_CLOSE,
    RWS_1_0_KEY,
    RWS_1_0_OPEN,
    SERVICE_WINDOW,
    SERVICE_WINDOW_1_0,
)
from .helpers import (
    send_ahead,
    walk as _walk, windows_open, windows_position, schedule_refresh,
    sunroof_is_stale, open_windows, car_refused, quote_failure,
)

_LOGGER = logging.getLogger(__name__)

_CLIMATE_PATH = ("vehicleStatus", "additionalVehicleStatus", "climateStatus")




async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    bundle = hass.data[DOMAIN][entry.entry_id]
    caps = bundle.get("capabilities") or {}
    # A roof or a shade the car is known not to have gets no cover; one that
    # its catalogue merely does not name keeps it (capabilities.parse).
    add_entities([
        cover(hass, bundle) for cover, flag in (
            (GeelySunshade, "sunshade.enabled"), (GeelySunroof, "sunroof.enabled"),
            (GeelyWindows, None))
        if caps.get(flag) is not False
    ])


class _BaseGeelyCover(CoordinatorEntity, CoverEntity):
    _attr_has_entity_name = True
    _attr_supported_features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE
    _target: str = ""   # "sunshade", "sunroof" or "window"
    _device_class: CoverDeviceClass | None = None
    _key: str = ""
    _entity_name: str = ""

    def __init__(self, hass: HomeAssistant, bundle: dict) -> None:
        super().__init__(bundle["coordinator"])
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._caps = bundle.get("capabilities") or {}
        self._attr_unique_id = f"geely_{self._vin}_cover_{self._key}"
        self._attr_name = self._entity_name
        if self._device_class:
            self._attr_device_class = self._device_class
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )

    async def async_open_cover(self, **_: Any) -> None:
        await self._fire("start")

    async def async_close_cover(self, **_: Any) -> None:
        await self._fire("stop")

    def _request(self, command: str) -> tuple[str, list[dict]]:
        return SERVICE_WINDOW, [{"key": "target", "value": self._target}]

    async def _fire(self, command: str) -> None:
        service_id, params = self._request(command)
        try:
            resp = await send_ahead(
                self, lambda: self._api.control(service_id, params, command),
                thing=self._key, tries=3 if command == "stop" else 1)
        except GeelyControlError as e:
            raise car_refused(f"Geely cover ({self._target}): {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "cover %s %s",
                                 self._target, command)
            raise HomeAssistantError(f"Geely cover failure: {said}") from None
        _LOGGER.debug("Geely cover %s %s response=%s", self._target, command,
                      self._api.without_secrets(redact(resp)))

        schedule_refresh(self._hass, self.coordinator, 8)


class GeelySunshade(_BaseGeelyCover):
    _target = "sunshade"
    _device_class = CoverDeviceClass.SHADE
    _key = "sunshade"
    _entity_name = "Sunshade"

    @property
    def is_closed(self) -> bool | None:
        climate = _walk(self.coordinator.data or {}, _CLIMATE_PATH) or {}
        # curtainOpenStatus: "1" = closed, "2" = open
        v = climate.get("curtainOpenStatus")
        if v is None:
            return None
        return str(v) == "1"


class GeelySunroof(_BaseGeelyCover):
    _target = "sunroof"
    _device_class = CoverDeviceClass.WINDOW
    _key = "sunroof"
    _entity_name = "Sunroof"

    @property
    def is_closed(self) -> bool | None:
        climate = _walk(self.coordinator.data or {}, _CLIMATE_PATH) or {}
        # A car that disowns the field - `sunroofOpenStatusValidity` false,
        # which is how an E2 with no roof reports it - reads unknown rather
        # than closed. See helpers.sunroof_is_stale.
        if sunroof_is_stale(climate):
            return None
        # sunroofOpenStatus: "1" = closed, "2" = open (mirrors curtain
        # convention)
        v = climate.get("sunroofOpenStatus")
        if v is None:
            return None
        return str(v) == "1"


class GeelyWindows(_BaseGeelyCover):
    _target = "window"
    _device_class = CoverDeviceClass.WINDOW
    _key = "windows"
    _entity_name = "All Windows"

    def _request(self, command: str) -> tuple[str, list[dict]]:
        # An E2's app opens with `window` and closes with `all` (#72).
        if self._caps.get("windows.rws_1_0"):
            value = RWS_1_0_OPEN if command == "start" else RWS_1_0_CLOSE
            return SERVICE_WINDOW_1_0, [{"key": RWS_1_0_KEY, "value": value}]
        return super()._request(command)

    @property
    def is_closed(self) -> bool | None:
        # Exact complement of the ventilation switch, which reads the same
        # four fields - see helpers.windows_open for why a car that reports
        # none of them is unknown rather than open.
        opened = windows_open(self.coordinator.data)
        return None if opened is None else not opened

    @property
    def current_cover_position(self) -> int | None:
        # The car reports a per-corner winPos (0-100); expose the most-open
        # corner so the % shows how far the windows are down - a vent crack
        # reads ~8, not just "open". None when the car omits winPos entirely.
        return windows_position(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        # Which windows are open as well as whether one is, so the top-view
        # card can open each on its own side. The attribute uses the doors'
        # words, so the card maps windows exactly the way it maps doors.
        corners = open_windows(self.coordinator.data)
        return None if corners is None else {"open_windows": corners}
