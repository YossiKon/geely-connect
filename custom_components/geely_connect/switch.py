"""Geely switches.

AVD-verified 2026-05-01 - see docs/AVD_CAPTURE_GUIDE.md.

  G-clean              → RCC_2 / [{rcc.ventilation: "cabin"}], duration=6
                         State: airBlowerActive (this trim - verified)
                         Mutex: unavailable when AC or defrost is on
  Charging start/stop  → RCS / [{rcs.restart|terminate: "1"}]
                         State: statusOfChargerConnection
  Window ventilation   → RWS_2 / [{target: ventilate|window}]
                         RWS / [{rws: ventilate}] both ways on a 1.0 car (#72)
                         State: any winStatus* != 2
  Parking Comfort      → RSM start/stop
                         State: _state.parkComfortState
  Steering wheel heat  → RCE_2 / [{rce.heat: "steering_wheel"}], duration=48
                         (captured from the official app, #4)
                         State: steerWhlHeatingSts (1 on, 2 off, 0 not fitted)

  Defrost is now a CLIMATE PRESET (see climate.py), not a switch - keeps
  preClimateActive + defrost as a unified climate state.
  Scheduled charging - left as legacy switch using rcs.setting.
"""
# -----------------------------------------------------------------------------
# Portions of this file - the reverse-engineered Geely protocol / field mappings
# (the parts that required protocol research) - are derived from
# nitaybz/geely-global-ha, used under the MIT License. See NOTICE.txt.
# Original framework, security hardening and transport are our own work.
# -----------------------------------------------------------------------------
from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo, EntityCategory

from .api import GeelyControlError, redact
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_PROXIMITY_BLUETOOTH,
    CONF_PROXIMITY_PHONES,
    DOMAIN,
    SERVICE_CHARGING_START_PARAMS,
    SERVICE_CHARGING_STOP_PARAMS,
    RCE_KEY_CONDITIONER,
    RCE_KEY_HEAT,
    RCE_KEY_LEVEL,
    RCE_STEERING_DURATION_SEC,
    RCE_VAL_DEFROST,
    RCE_VAL_STEERING_WHEEL,
    SERVICE_CHARGING,
    SERVICE_CLIMATE,
    SERVICE_GCLEAN,
    SERVICE_GCLEAN_DURATION,
    SERVICE_GCLEAN_PARAMS,
    SERVICE_PARKING_COMFORT,
    SERVICE_WINDOW,
    RWS_1_0_KEY,
    RWS_1_0_VENT,
    SERVICE_WINDOW_1_0,
)
from .helpers import (
    NOT_SENT,
    api_can_send,
    api_serves,
    car_refused,
    charging_window,
    note_schedule_intent,
    note_schedule_write,
    note_window_sent,
    note_slot_2_state,
    quote_failure,
    redraw_schedule,
    schedule_lock,
    send_ahead,
    send_to_cabin,
    slot_2_is_on,
    slot_2_window_now,
    watch_schedule,
    walk as _walk,
    steering_wheel_fitted,
    windows_open,
    schedule_refresh,
)

_LOGGER = logging.getLogger(__name__)

_CLIMATE_PATH = ("vehicleStatus", "additionalVehicleStatus", "climateStatus")
_EV_PATH      = ("vehicleStatus", "additionalVehicleStatus", "electricVehicleStatus")
# Secondary status endpoint (vehicle_status_state) - provides *Active flags.
_STATE_PATH   = ("_state",)




def _state_in(v: Any, on_values: tuple[Any, ...]) -> bool:
    """Membership test against this entity's own ON values.

    NOT helpers.truthy, which accepts "yes"/"TRUE" for every caller. Each
    switch here declares exactly which raw values mean on, so the two must
    stay apart; naming them differently is what stops them being merged
    later. The old default was never used - all call sites pass on_values.
    """
    return v in on_values


class _OptimisticHold:
    """Hold a requested state until the car confirms it or a window expires.

    The gateway acknowledges a command long before the car's telemetry
    reflects it, and the poll scheduled 8s later routinely re-reads the
    snapshot from BEFORE the command. Without a hold, that poll snaps the
    toggle back to its old state on screen while the car is executing - the
    "I pressed it and it jumped back" report. The steering-wheel switch
    proved this pattern (v1.39.1); this mixin is that pattern, shared.

    The hold ends EARLY the moment the raw reading agrees with the requested
    state, so a confirming poll hands over seamlessly. A contradicting poll
    inside the window is ignored, because a snapshot older than the command
    cannot testify about it. A raw None keeps the hold: absence of evidence
    is not the old state coming back.
    """
    _hold_state: bool | None = None
    _hold_until: float = 0.0

    def _hold(self, state: bool, seconds: float = 45.0) -> None:
        self._hold_state = state
        self._hold_until = time.time() + seconds

    def _write_held_state(self) -> None:
        """Show the held state at once. The frontend's own optimistic flip
        covers the first moment; this makes the entity agree with it rather
        than waiting for the next coordinator tick. Guarded because tests
        drive bare entities that were never added to Home Assistant."""
        if getattr(self, "hass", None) is not None:
            self.async_write_ha_state()

    def _resolve(self, raw: bool | None) -> bool | None:
        if self._hold_state is None or time.time() >= self._hold_until:
            return raw
        if raw is not None and raw == self._hold_state:
            self._hold_state = None      # confirmed - raw takes over
            return raw
        return self._hold_state


# (key, name, icon, service_id, on_params, off_params, command_on, command_off, state_path, on_when_in, capability_flag)
SWITCH_DEFS: list[tuple] = [
    # Parking Comfort - on only while parkComfortState reads 2. That is the
    # app's own decode, which takes every other value as off (#45), and it
    # was measured on an EX5: the field read 1 with the feature off and moved
    # to 2 when Camping mode was switched on in the car, campingModeActive
    # following about 30 s later. With the mode switched off in the car
    # again, the next read had it back at 1 - the drop came somewhere in the
    # 2.5 minutes between two reads - and it stayed 1 with Rest mode on: on
    # that one cycle it followed Camping mode both ways.
    #
    # It is not a plain flag. On a P145-J1 with parking comfort *off* it read
    # 1 too, alongside activateState, inhibitionState, liveDetectionState,
    # positionUploadState and svtState - six `*State` fields at 1 at once -
    # and reading it as truthy pinned the switch to `on` forever,
    # contradicting the car (#13). Until the app's decode turned up, the
    # switch watched parkComfortActive, which no payload here has carried,
    # and stayed `unknown`.
    #
    # The command is RSM start/stop with no parameters. The app builds RSM
    # with `rsm=4`; on that EX5, start and stop with it, and a stop without
    # it, were accepted with 1000 and changed nothing in the car. Whether a
    # remote write does anything waits for a capture of the app's own button
    # (#45).
    (
        "parking_comfort", "Parking Comfort", "mdi:sleep",
        SERVICE_PARKING_COMFORT, [], [],
        "start", "stop",
        (*_STATE_PATH, "parkComfortState"),
        (2, "2"),
        "parking_comfort.enabled",
    ),
    # Charging start/stop - AVD-verified 2026-05-01:
    #   start: command="start", [{operation:"1"},{rcs.restart:"1"}]
    #   stop:  command="stop",  [{operation:"0"},{rcs.terminate:"1"}]
    (
        "charging", "Charging", "mdi:ev-station",
        SERVICE_CHARGING,
        SERVICE_CHARGING_START_PARAMS,
        SERVICE_CHARGING_STOP_PARAMS,
        "start", "stop",
        (*_EV_PATH, "statusOfChargerConnection"),
        ("3", 3),
        "charging.enabled",
    ),
    # Scheduled charging is now a dedicated entity - see GeelyScheduledChargingSwitch
    # below (separate class because it uses the charge-server endpoint, not RCS).
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    bundle = hass.data[DOMAIN][entry.entry_id]
    caps = bundle.get("capabilities") or {}
    verdict = bundle.get("propulsion")
    # A car with no socket - a non-plug hybrid or a petrol car - cannot start
    # a charge, so the charging switches would only ever fail. See
    # Verdict.charges; a missing verdict keeps the pre-hybrid entity set.
    charges = verdict.charges if verdict else True
    entities: list[SwitchEntity] = []
    for defn in SWITCH_DEFS:
        if defn[0] == "charging" and not charges:
            continue
        flag = defn[-1]
        if flag and not caps.get(flag, True):
            _LOGGER.debug("switch %s skipped (capability flag %s=False)", defn[0], flag)
            continue
        # Parking Comfort on a route that cannot send RSM - the new platform's
        # own route, where its command is not mapped (#88; the app builds a
        # vehicle switch of type 3 there, #45) - would be a switch that does
        # nothing, and a Geely EM entry reads no state block for it either.
        # Charging keeps its switch: the state it reads is real.
        if defn[0] == "parking_comfort" and not api_can_send(bundle.get("api"), defn[3]):
            _LOGGER.debug("switch %s skipped (%s not sendable on this route)",
                          defn[0], defn[3])
            continue
        entities.append(GeelySwitch(hass, bundle, *defn[:-1]))
    if caps.get("windows.enabled", True):
        entities.append(GeelyWindowVentilationSwitch(hass, bundle))
    if caps.get("gclean.enabled", True):
        entities.append(GeelyGCleanSwitch(hass, bundle))
    if caps.get("ac.enabled", True) and caps.get("defrost.enabled", True):
        entities.append(GeelyDefrostSwitch(hass, bundle))
    # Evidence-gated, not default-permissive: see helpers.steering_wheel_fitted.
    # A car whose first payload lacks climateStatus and whose catalogue does
    # not advertise the wheel gets no switch until a reload finds either.
    if steering_wheel_fitted(caps, bundle["coordinator"].data):
        entities.append(GeelySteeringWheelHeatSwitch(hass, bundle))
    # Read and written through the charge-server, which a new-platform car
    # serves only with a vehicle token - see helpers.api_serves (#88, #114).
    if charges and api_serves(bundle.get("api"), "charge_server") and (
            caps.get("scheduled_charging.enabled", True)
            or caps.get("charging.enabled", True)):
        entities.append(GeelyScheduledChargingSwitch(hass, bundle))
    phones = entry.options.get(CONF_PROXIMITY_PHONES)
    if phones:
        # Loaded here, and by no car whose owner did not ask for it.
        from .proximity import GeelyProximityLock
        from .proximity_settings import GeelyProximityAtHome
        entities += [
            GeelyProximityLock(hass, bundle, list(phones),
                               entry.options.get(CONF_PROXIMITY_BLUETOOTH) or []),
            GeelyProximityAtHome(bundle)]
    add_entities(entities)


class GeelySwitch(_OptimisticHold, CoordinatorEntity, SwitchEntity):
    _attr_has_entity_name = True

    def __init__(self, hass: HomeAssistant, bundle: dict, key: str, name: str,
                 icon: str | None, service_id: str,
                 on_params: list[dict], off_params: list[dict],
                 command_on: str, command_off: str,
                 state_path: tuple[str, ...], on_when_in: tuple[Any, ...]) -> None:
        super().__init__(bundle["coordinator"])
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._service_id = service_id
        self._on_params = on_params
        self._off_params = off_params
        self._command_on = command_on
        self._command_off = command_off
        self._state_path = state_path
        self._on_when_in = on_when_in
        self._poll_state = bundle.get("poll_state")
        self._key = key
        self._attr_unique_id = f"geely_{self._vin}_sw_{key}"
        self._attr_name = name
        if icon:
            self._attr_icon = icon
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )

    @property
    def is_on(self) -> bool | None:
        v = _walk(self.coordinator.data or {}, self._state_path)
        if self._key == "charging":
            # DC fast charge never moves statusOfChargerConnection off 1 on
            # some cars (#10); the composite in sensor._is_charging reads the
            # DC contactor and current sign as well, so the switch shows on
            # for the sessions that field misses.
            # Checked before the missing-value guard below on purpose: the
            # whole point of the composite is that it does not need this
            # field, so a trim that omits statusOfChargerConnection entirely
            # would otherwise report unknown through a whole DC session.
            from .sensor import _is_charging
            return self._resolve(_is_charging(self.coordinator.data or {}))
        if v is None:
            return self._resolve(None)
        return self._resolve(_state_in(v, self._on_when_in))

    async def async_turn_on(self, **_: Any) -> None:
        await self._fire(self._on_params, self._command_on)

    async def async_turn_off(self, **_: Any) -> None:
        await self._fire(self._off_params, self._command_off)

    async def _fire(self, params: list[dict], command: str) -> None:
        try:
            resp = await send_ahead(
                self, lambda: self._api.control(self._service_id, params, command))
        except GeelyControlError as e:
            raise car_refused(f"Geely {self._service_id}: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "switch %s %s",
                                 self._service_id, command)
            raise HomeAssistantError(f"Geely {self._service_id} failure: {said}") from None
        _LOGGER.debug("Geely switch %s %s params=%s response=%s",
                      self._service_id, command, redact(params),
                      self._api.without_secrets(redact(resp)))
        self._hold(command == self._command_on)
        self._write_held_state()
        if (self._state_path[:1] == _STATE_PATH and self._poll_state is not None
                and api_serves(self._api, "state")):
            # The vehicle-state block is read only every few polls, and
            # nothing redraws the switch when its hold lapses, so a refresh at
            # 8 s would leave it on the held state until some later poll, then
            # on whatever reading the block last had. One refresh just after
            # the 45 s hold instead, with the polls up to it asked for the
            # block: the switch then shows what the car reported after the
            # press.
            self._poll_state["state_until"] = time.monotonic() + 90
            schedule_refresh(self._hass, self.coordinator, 48)
        else:
            schedule_refresh(self._hass, self.coordinator, 8)


class GeelyGCleanSwitch(_OptimisticHold, CoordinatorEntity, SwitchEntity):
    """G-clean (cabin air purification).

    AVD-verified 2026-05-01:
      ON  → RCC_2 / start / [{rcc.ventilation: "cabin"}], duration=6
      OFF → RCC_2 / stop  / [{rcc.ventilation: "cabin"}], duration=6
      State: airBlowerActive (true/false)

    Mutex: G-clean cannot be turned on while AC or defrost is active -
    the car silently rejects the command. Surface this via `available`.
    AC/defrost activating while G-clean is on auto-stops G-clean (server-
    side); HA picks that up on next status poll.
    """

    _attr_has_entity_name = True
    _attr_icon = "mdi:leaf"

    def __init__(self, hass: HomeAssistant, bundle: dict) -> None:
        super().__init__(bundle["coordinator"])
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._attr_unique_id = f"geely_{self._vin}_sw_gclean"
        self._attr_name = "G-Clean"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )

    @property
    def is_on(self) -> bool | None:
        v = _walk(self.coordinator.data or {}, (*_CLIMATE_PATH, "airBlowerActive"))
        if v is None:
            return self._resolve(None)
        return self._resolve(_state_in(v, ("true", "True", True, "1", 1)))

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        cs = _walk(self.coordinator.data or {}, _CLIMATE_PATH) or {}
        # Disable when AC pre-cond is active.
        if _state_in(cs.get("preClimateActive"), ("true", "True", True, "1", 1)):
            return False
        # Disable when defrost is active.
        if _state_in(cs.get("defrost"), ("true", "True", True, "1", 1)):
            return False
        return True

    async def async_turn_on(self, **_: Any) -> None:
        await self._fire("start")

    async def async_turn_off(self, **_: Any) -> None:
        await self._fire("stop")

    async def _fire(self, command: str) -> None:
        try:
            resp = await send_to_cabin(self, lambda: self._api.control(
                SERVICE_GCLEAN, SERVICE_GCLEAN_PARAMS, command, SERVICE_GCLEAN_DURATION),
                ends=command == "stop")
        except GeelyControlError as e:
            raise car_refused(f"Geely G-Clean: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "g-clean %s", command)
            raise HomeAssistantError(f"Geely G-Clean failure: {said}") from None
        if resp is NOT_SENT:
            return
        _LOGGER.debug("Geely g-clean %s response=%s", command,
                      self._api.without_secrets(redact(resp)))
        self._hold(command == "start")
        self._write_held_state()
        schedule_refresh(self._hass, self.coordinator, 8)


class GeelyDefrostSwitch(_OptimisticHold, CoordinatorEntity, SwitchEntity):
    """Front defrost.

    AVD-verified 2026-05-01:
      ON  → RCE_2 / start / [{rce.conditioner:"2"}, {rce.level:"2"}], duration=90
      OFF → RCE_2 / stop  / [{rce.conditioner:"2"}, {rce.level:"2"}], duration=0
      State: climateStatus.defrost ("true"/"false")
    """
    _attr_has_entity_name = True
    _attr_icon = "mdi:car-defrost-front"

    def __init__(self, hass: HomeAssistant, bundle: dict) -> None:
        super().__init__(bundle["coordinator"])
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._attr_unique_id = f"geely_{self._vin}_sw_defrost"
        self._attr_name = "Defrost"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )

    @property
    def is_on(self) -> bool | None:
        v = _walk(self.coordinator.data or {}, (*_CLIMATE_PATH, "defrost"))
        if v is None:
            return self._resolve(None)
        return self._resolve(_state_in(v, ("true", "True", True, "1", 1)))

    async def async_turn_on(self, **_: Any) -> None:
        await self._fire("start", 90)

    async def async_turn_off(self, **_: Any) -> None:
        await self._fire("stop", 0)

    async def _fire(self, command: str, duration: int) -> None:
        params = [
            {"key": RCE_KEY_CONDITIONER, "value": RCE_VAL_DEFROST},
            {"key": RCE_KEY_LEVEL, "value": "2"},
        ]
        try:
            resp = await send_to_cabin(
                self, lambda: self._api.control(SERVICE_CLIMATE, params, command, duration),
                ends=command == "stop")
        except GeelyControlError as e:
            raise car_refused(f"Geely Defrost: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "defrost %s", command)
            raise HomeAssistantError(f"Geely Defrost failure: {said}") from None
        if resp is NOT_SENT:
            return
        _LOGGER.debug("Geely defrost %s response=%s", command,
                      self._api.without_secrets(redact(resp)))
        self._hold(command == "start")
        self._write_held_state()
        schedule_refresh(self._hass, self.coordinator, 8)


class GeelySteeringWheelHeatSwitch(CoordinatorEntity, SwitchEntity):
    """Steering-wheel heating.

    Captured from the official app and CONFIRMED on a real car (#4): the app's
    own steering-wheel button, and an owner confirmed this standalone command
    turns the wheel on.
      ON  → RCE_2 / start / [{rce.heat: "steering_wheel"}], duration=48
      OFF → RCE_2 / stop  / [{rce.heat: "steering_wheel"}], duration=0
      State: climateStatus.steerWhlHeatingSts - 1 heating at any level,
             2 off, 0 not fitted (all three measured on real cars, #4).

    A switch and not a select, and that is the field's own fault: it cannot
    tell low from high, so a level picker would show a position it could
    never verify. No rce.level travels with the command either.

    steerWhlHeatingSts lags the command noticeably - the same owner reported the
    toggle "very slow to respond" - so a press shows its requested state
    optimistically for a short window and polls the car twice, rather than
    leaving the button reading the old value until the field catches up.
    """
    _attr_has_entity_name = True
    _attr_icon = "mdi:steering"

    def __init__(self, hass: HomeAssistant, bundle: dict) -> None:
        super().__init__(bundle["coordinator"])
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._attr_unique_id = f"geely_{self._vin}_sw_steering_wheel_heat"
        self._attr_name = "Steering Wheel Heat"
        # steerWhlHeatingSts is slow to reflect a press, so hold the requested
        # state until a poll confirms it. The command is verified, so this
        # cannot show a state the car will not reach.
        self._optimistic: bool | None = None
        self._optimistic_until = 0.0
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )

    @property
    def is_on(self) -> bool | None:
        if self._optimistic is not None and time.time() < self._optimistic_until:
            return self._optimistic
        v = _walk(self.coordinator.data or {}, (*_CLIMATE_PATH, "steerWhlHeatingSts"))
        if v in ("1", 1):
            return True
        if v in ("2", 2):
            return False
        # 0 (not fitted) or absent - unknown, same rule as the sensor.
        return None

    async def async_turn_on(self, **_: Any) -> None:
        await self._fire("start", RCE_STEERING_DURATION_SEC)

    async def async_turn_off(self, **_: Any) -> None:
        await self._fire("stop", 0)

    async def _fire(self, command: str, duration: int) -> None:
        params = [{"key": RCE_KEY_HEAT, "value": RCE_VAL_STEERING_WHEEL}]
        try:
            resp = await send_to_cabin(
                self, lambda: self._api.control(SERVICE_CLIMATE, params, command, duration),
                ends=command == "stop")
        except GeelyControlError as e:
            raise car_refused(f"Geely Steering Wheel Heat: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "steering wheel heat %s", command)
            raise HomeAssistantError(f"Geely Steering Wheel Heat failure: {said}") from None
        if resp is NOT_SENT:
            return
        _LOGGER.debug("Geely steering wheel heat %s response=%s", command,
                      self._api.without_secrets(redact(resp)))
        # Server accepted: show the requested state at once (the field lags),
        # and poll twice so the real reading replaces the optimistic one.
        self._optimistic = command == "start"
        self._optimistic_until = time.time() + 45
        self.async_write_ha_state()
        schedule_refresh(self._hass, self.coordinator, 8, 30)


class GeelyScheduledChargingSwitch(CoordinatorEntity, SwitchEntity):
    """Scheduled Charging on/off (charge-server bizType=6, or 2 on an E2).

    Reads `bcCycleActive` from data["_scheduled_charging"]. Writes a full
    body POST with the rbcTarget and rbcModel the slot holds: a stop with
    the slot's own window as well, a start with the window as its owner left
    it, the ends set while the schedule was off included
    (helpers.charging_window). Use the time entities to change the window.

    On a car whose catalogue puts the schedule in slot 2 (an E2, #72) the
    state is `chargeSts` in the car's status, "1" on and "0" off, which
    followed every start and stop in ten files from that car; the slot's own
    `timerId` ("1"/"2") moved only for the app's toggle and is the fallback
    (see helpers.slot_2_is_on). The window sent is the one the slot holds;
    with none, nothing is sent.

    Note: the Geely server takes ~30 seconds to reflect a scheduled-
    charging change. We use an optimistic `is_on` for 60s after a fire
    so the UI doesn't flicker through the stale server state.
    """
    _attr_has_entity_name = True
    _attr_icon = "mdi:clock-time-four"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, hass: HomeAssistant, bundle: dict) -> None:
        super().__init__(bundle["coordinator"])
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._attr_unique_id = f"geely_{self._vin}_sw_scheduled_charging"
        self._attr_name = "Scheduled Charging"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )
        self._optimistic_on: bool | None = None
        self._optimistic_until: float = 0.0
        self._slot_2 = bool((bundle.get("capabilities") or {})
                            .get("scheduled_charging.slot_2"))

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(watch_schedule(self.coordinator, self.async_write_ha_state))

    def _sched(self) -> dict:
        return (self.coordinator.data or {}).get("_scheduled_charging") or {}

    @property
    def is_on(self) -> bool | None:
        # Optimistic override - stays for the full 60s after a fire so
        # the slow server propagation (about 30s) doesn't flip the UI
        # back. Don't try to "drop early on server match" - we patch
        # coordinator.data ourselves after a fire, which would always
        # match and defeat the override.
        if (self._optimistic_on is not None
                and time.time() < self._optimistic_until):
            return self._optimistic_on
        if self._slot_2:
            # The state lives in the car's status, so an empty slot (a read
            # that failed) does not blank it.
            return slot_2_is_on(self.coordinator.data)
        sched = self._sched()
        if not sched:
            return None
        v = sched.get("bcCycleActive")
        # Server only includes bcCycleActive when the schedule is
        # active. If schedule data is present but bcCycleActive is
        # missing, the schedule is OFF, not "unknown".
        if v is None:
            return False
        return _state_in(v, ("true", "True", True, "1", 1))

    async def async_turn_on(self, **_: Any) -> None:
        await self._fire("start")

    async def async_turn_off(self, **_: Any) -> None:
        await self._fire("stop")

    async def _fire(self, command: str) -> None:
        # One write to the schedule at a time (helpers.schedule_lock): the
        # window sent with the on/off is read under it.
        async with schedule_lock(self.coordinator):
            if self._slot_2:
                await self._fire_slot_2(command)
            else:
                await self._fire_slot_6(command)

    async def _fire_slot_6(self, command: str) -> None:
        sched = self._sched()
        # A start takes along the ends set while the schedule was off, which
        # the car keeps only from it (helpers.keep_window_end).
        window = (charging_window(self.coordinator, time.time())
                  if command == "start" else sched)
        start = window.get("rbcStartTime") or "23:00"
        end = window.get("rbcEndTime") or "07:00"
        rbc_target = sched.get("rbcTarget") or "2"
        # The GET echoes the model as `rbcModel`; the SET writes it back as
        # `chargeModel` (see api.scheduled_charging_set). "0" is the value
        # the EX5 reports.
        charge_model = sched.get("rbcModel") or "0"
        try:
            resp = await self._hass.async_add_executor_job(
                lambda: self._api.scheduled_charging_set(
                    command=command,
                    start_time=start,
                    end_time=end,
                    rbc_target=rbc_target,
                    charge_model=charge_model,
                )
            )
        except GeelyControlError as e:
            raise car_refused(f"Geely Scheduled Charging: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "scheduled charging %s", command)
            raise HomeAssistantError(f"Geely Scheduled Charging failure: {said}") from None
        _LOGGER.debug("Geely scheduled-charging %s response=%s", command,
                      self._api.without_secrets(redact(resp)))

        # Set the optimistic flag so is_on returns the new state for up
        # to 60s. The Geely server takes about 30s to propagate scheduled
        # charging changes, so a short refresh window won't see the
        # update yet.
        self._optimistic_on = (command == "start")
        self._optimistic_until = time.time() + 60
        # Patch the coordinator's in-memory schedule too so peer entities
        # (the time entities) see the same state - and note the intent where
        # a poll's re-read of the slot cannot erase it (#72).
        data = self.coordinator.data
        if isinstance(data, dict):
            sched = data.setdefault("_scheduled_charging", {})
            sched["bcCycleActive"] = "true" if command == "start" else "false"
        note_schedule_intent(self.coordinator, command == "start", self._optimistic_until)
        note_schedule_write(self.coordinator)
        self.async_write_ha_state()
        if command == "start":
            note_window_sent(self.coordinator, start, end, time.time())
            # The times that waited say so at once, not with the poll below.
            redraw_schedule(self.coordinator)

        # First peek at 15s. Real confirmation usually lands at 30-35s, so
        # three tries catch it as soon as it appears without waiting out the
        # full coordinator interval. Delays are relative: 15, 35, 55.
        schedule_refresh(self._hass, self.coordinator, 15, 20, 20)

    async def _fire_slot_2(self, command: str) -> None:
        window = slot_2_window_now(self.coordinator, time.time())
        if window is None:
            raise HomeAssistantError(
                "Geely Scheduled Charging: the car holds no charging window yet - "
                "set the start and end once in the Geely app")
        try:
            resp = await self._hass.async_add_executor_job(
                lambda: self._api.scheduled_charging_set_slot_2(
                    command=command,
                    start_time=window["startTime"],
                    end_time=window["endtime"],
                    day=window.get("day") or "1,2,3,4,5,6,7",
                )
            )
        except GeelyControlError as e:
            raise car_refused(f"Geely Scheduled Charging: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "scheduled charging %s", command)
            raise HomeAssistantError(f"Geely Scheduled Charging failure: {said}") from None
        _LOGGER.debug("Geely scheduled-charging %s response=%s", command,
                      self._api.without_secrets(redact(resp)))
        self._optimistic_on = (command == "start")
        self._optimistic_until = time.time() + 60
        note_slot_2_state(self.coordinator.data, command == "start")
        note_schedule_intent(self.coordinator, command == "start", self._optimistic_until)
        note_schedule_write(self.coordinator)
        self.async_write_ha_state()
        schedule_refresh(self._hass, self.coordinator, 15, 20, 20)


class GeelyWindowVentilationSwitch(_OptimisticHold, CoordinatorEntity, SwitchEntity):
    """Cracks all four windows for fresh air. Verified ON via
    `RWS_2 target=ventilate`. OFF closes windows via `target=window` stop."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:car-door"

    def __init__(self, hass: HomeAssistant, bundle: dict) -> None:
        super().__init__(bundle["coordinator"])
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        # An E2's app cracks and closes them with RWS `rws: ventilate`, start
        # and stop (#72), where RWS_2 was forwarded and never carried out.
        self._scheme_1_0 = bool((bundle.get("capabilities") or {}).get("windows.rws_1_0"))
        self._attr_unique_id = f"geely_{self._vin}_sw_window_ventilation"
        self._attr_name = "Window Ventilation"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )

    @property
    def is_on(self) -> bool | None:
        # Ventilation is "on" whenever any window is off its closed stop -
        # the same four fields the windows cover reads, uninverted.
        return self._resolve(windows_open(self.coordinator.data))

    async def async_turn_on(self, **_: Any) -> None:
        await self._fire("start", [{"key": "target", "value": "ventilate"}])

    async def async_turn_off(self, **_: Any) -> None:
        await self._fire("stop", [{"key": "target", "value": "window"}])

    async def _fire(self, command: str, params: list[dict]) -> None:
        service_id = SERVICE_WINDOW
        if self._scheme_1_0:
            service_id, params = SERVICE_WINDOW_1_0, [{"key": RWS_1_0_KEY, "value": RWS_1_0_VENT}]
        try:
            resp = await send_ahead(
                self, lambda: self._api.control(service_id, params, command),
                thing="windows", tries=3 if command == "stop" else 1)
        except GeelyControlError as e:
            raise car_refused(f"Geely Window Ventilation: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "vent switch %s", command)
            raise HomeAssistantError(f"Geely Window Ventilation failure: {said}") from None
        _LOGGER.debug("Geely vent switch %s params=%s response=%s",
                      command, redact(params), self._api.without_secrets(redact(resp)))
        self._hold(command == "start")
        self._write_held_state()
        schedule_refresh(self._hass, self.coordinator, 8)
