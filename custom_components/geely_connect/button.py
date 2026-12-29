"""Geely one-shot action buttons.

  Find car        → RHL / [{rhl: "horn-light-flash"}]     verified live
  Unlock Trunk    → RDU_2 / [{target: "trunk"}]
                    RTU / []  where the catalogue speaks 1.0 (an E2, #72)
      Unlocks the tailgate LATCH. It does not open the tailgate electrically -
      the gate still has to be lifted by hand, and it re-locks itself after a
      short window if nobody does. Four owners across three trims have confirmed
      the official app does the same, so this is the whole of the feature rather
      than an approximation of it; see const.py. On an Australian EX2 on Geely
      EM, after a press as after the app's own tailgate button, a pull by hand
      did not open the gate and the button on the tailgate did (#135).
      The label "AVD-verified 2026-05-01" used to appear here; it predates this
      repository's public history and nobody can produce the capture, so it is
      gone rather than left to lend false confidence.
  Unlock Frunk    → rlu / [{operation: "1"}, {rlu.target: "1"}]
      Only where the catalogue names a front trunk (an E2's does, #72). The
      E2's app sends it; fired from Home Assistant it popped an EX2 Max's frunk.
                    RDU_2 / [{target: "hood"}]  on Geely EM's vehicle-token
      route, where the catalogue names the frunk as the unlock target `hood`.
      Fired from Home Assistant it released an Australian EX2's frunk (#135).

Rapid warming / cooling are exposed as climate.preset_modes - see
climate.py - because they're a "set the climate to a mode" action, not
a true one-shot, so the preset UX is cleaner.
"""
# -----------------------------------------------------------------------------
# Portions of this file - the reverse-engineered Geely protocol / field mappings
# (the parts that required protocol research) - are derived from
# nitaybz/geely-global-ha, used under the MIT License. See NOTICE.txt.
# Original framework, security hardening and transport are our own work.
# -----------------------------------------------------------------------------
from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import GeelyControlError, redact
from .helpers import car_refused, quote_failure, send_ahead

from .const import (
    DOMAIN,
    SERVICE_FIND_CAR,
    SERVICE_FIND_CAR_PARAMS,
    SERVICE_FRUNK,
    SERVICE_FRUNK_HOOD,
    SERVICE_FRUNK_HOOD_PARAMS,
    SERVICE_FRUNK_PARAMS,
    SERVICE_TAILGATE,
    SERVICE_TAILGATE_1_0,
    SERVICE_TAILGATE_1_0_PARAMS,
    SERVICE_TAILGATE_PARAMS,
)

_LOGGER = logging.getLogger(__name__)


# Standard telematics buttons (PUT /remote-control/vehicle/telematics/{VIN})
# (key, name, icon, service_id, params, capability_flag_or_None)
SIMPLE_BUTTONS: list[tuple[str, str, str, str, list[dict], str | None]] = [
    ("find_car",     "Find Car",     "mdi:car-search", SERVICE_FIND_CAR,  SERVICE_FIND_CAR_PARAMS, "find_car.enabled"),
    ("unlock_trunk", "Unlock Trunk", "mdi:car-back",   SERVICE_TAILGATE,  SERVICE_TAILGATE_PARAMS, "tailgate.enabled"),
]

# Note: rapid warming / rapid cooling are exposed as climate presets
# (see climate.py), not as separate buttons. They're a "set the climate
# to a mode" action, not a true one-shot, so the preset UX is cleaner.


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    bundle = hass.data[DOMAIN][entry.entry_id]
    caps = bundle.get("capabilities") or {}

    entities: list[ButtonEntity] = []
    for key, name, icon, sid, params, flag in SIMPLE_BUTTONS:
        if flag and not caps.get(flag, True):
            _LOGGER.debug("button %s skipped (capability flag %s=False)", key, flag)
            continue
        if key == "unlock_trunk" and caps.get("tailgate.rtu"):
            sid, params = SERVICE_TAILGATE_1_0, SERVICE_TAILGATE_1_0_PARAMS
        entities.append(GeelyTelematicsButton(hass, bundle, key, name, icon, sid, params))

    # Unlock Frunk is built outside the list above on purpose: there a missing
    # flag means "create", and every EX5 and Starray would get a frunk button.
    # This one exists only where the catalogue names a front trunk (#72).
    if caps.get("frunk.enabled"):
        entities.append(GeelyTelematicsButton(
            hass, bundle, "unlock_frunk", "Unlock Frunk", "mdi:car",
            SERVICE_FRUNK, SERVICE_FRUNK_PARAMS))
    # The same button on a Geely EM car, whose new-gateway catalogue names the
    # frunk as the unlock target `hood` (#135). Built only while the entry
    # reads that catalogue and sends on the vehicle-token route, and the press
    # checks the route again - see GeelyTokenRouteButton.
    elif ("hood" in (caps.get("unlock.targets") or ())
          and getattr(bundle["api"], "enc_vin", "")):
        entities.append(GeelyTokenRouteButton(
            hass, bundle, "unlock_frunk", "Unlock Frunk", "mdi:car",
            SERVICE_FRUNK_HOOD, SERVICE_FRUNK_HOOD_PARAMS))

    # Manual "Refresh now" - forces an immediate poll, bypassing the back-off.
    entities.append(GeelyRefreshButton(hass, bundle))

    add_entities(entities)


class GeelyRefreshButton(ButtonEntity):
    """Fetch fresh vehicle data right now, regardless of the polling interval."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:refresh"

    def __init__(self, hass: HomeAssistant, bundle: dict) -> None:
        self._hass = hass
        self._api = bundle["api"]
        self._coordinator = bundle["coordinator"]
        self._poll_state = bundle.get("poll_state")
        vin = bundle["vin"]
        self._attr_unique_id = f"geely_{vin}_btn_refresh"
        self._attr_name = "Refresh Data"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({vin})",
        )

    async def async_press(self) -> None:
        """Fetch now and tell the user if it failed.

        async_request_refresh() is debounced and returns without waiting, which
        is right for the automatic post-command polls but wrong here: in Manual
        polling mode this button is the only thing that fetches data, so a
        press has to actually run the poll and surface a failure instead of
        silently leaving stale values on screen.

        It also asks for the secondary endpoints, which the timer only fetches
        every few cycles: a press means "everything, now", and without this
        three presses in four left the vehicle-state block untouched (#4).
        """
        if self._poll_state is not None:
            self._poll_state["force_secondary"] = True
            # A new press may wake the car once more for a position fix (#95).
            self._poll_state.pop("force_woke", None)
        await self._coordinator.async_refresh()
        if not self._coordinator.last_update_success:
            # Quoted through the client like any caught error: an unexpected
            # one reaches last_exception as it was raised.
            err = self._coordinator.last_exception
            raise HomeAssistantError(
                f"Geely sync failed: {self._api.without_secrets(err)}" if err
                else "Geely sync failed"
            )


class GeelyTelematicsButton(ButtonEntity):
    _attr_has_entity_name = True

    def __init__(self, hass: HomeAssistant, bundle: dict, key: str, name: str,
                 icon: str, service_id: str, params: list[dict]) -> None:
        self._hass = hass
        self.coordinator = bundle["coordinator"]
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._service_id = service_id
        self._params = params
        self._attr_unique_id = f"geely_{self._vin}_btn_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )

    async def async_press(self) -> None:
        try:
            # A Lock that still waits for the car is not sent over the trunk's
            # or the frunk's release.
            resp = await send_ahead(
                self, lambda: self._api.control(self._service_id, self._params),
                thing="" if self._service_id == SERVICE_FIND_CAR else "doors")
        except GeelyControlError as e:
            raise car_refused(f"Geely {self._service_id}: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "Button %s", self._service_id)
            raise HomeAssistantError(f"Geely {self._service_id} failure: {said}") from None
        _LOGGER.debug("Geely button %s response: %s", self._service_id,
                      self._api.without_secrets(redact(resp)))


class GeelyTokenRouteButton(GeelyTelematicsButton):
    """A request seen working only on Geely EM's vehicle-token route: the
    frunk's `hood` target (#135).

    Without a token, ZeekrAdapter sends a command on the original platform's
    route, where RDU_2 unlocked a whole E2 whatever the target (#72). The
    token is set before the platforms load, and a change of it reloads the
    entry, so a press should always find it. The press checks anyway, so the
    rule does not rest on the token never changing."""

    async def async_press(self) -> None:
        if not getattr(self._api, "enc_vin", ""):
            raise HomeAssistantError(
                f"Geely {self._service_id}: sent only with the Geely EM "
                "vehicle token, and this entry has none")
        await super().async_press()


