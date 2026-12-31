"""Geely climate entity.

AVD-verified 2026-05-01:
  AC ON     → RCE_2 / start / [{rce.conditioner:"1"}, {rce.temp:"<C>"}], duration:180
  AC OFF    → RCE_2 / stop  / [{rce.conditioner:"1"}, {rce.temp:"<last>"}], duration:0
  Temp set  → same as AC ON (single command both turns on AND sets temp)
  Defrost   → see preset handling below

A car whose catalogue speaks the 1.0 scheme (an E2, captured from its app, #72):
  AC ON / temp set → RCE / start / [{rce:"<whole C>"}], duration:60
  AC OFF           → RCE / stop  / [{rce:"<last>"}],    duration:60

Status fields (under vehicleStatus.additionalVehicleStatus.climateStatus):
  preClimateActive  → True iff AC pre-cond cycle running (the AC indicator)
  defrost           → "true" iff defrost running
  airBlowerActive   → True iff blower fan running. Specifically G-clean on
                      this trim - does NOT flip for AC or defrost. Don't
                      use for AC mode.
  interiorTemp      → current cabin temp
  exteriorTemp      → outside temp

Target temp: NOT readable from any server endpoint. The Geely cloud's
capability catalog explicitly lists `temperature_2` (which is the only
remote_status temp query) as returning `temperature_in_car` only.
We track the user-set value locally and surface it as `target_temperature`.

Scope: this entity controls REMOTE pre-conditioning only. The Geely
cloud does not report manual in-cabin HVAC operation - preClimateActive
flips true only while a remote pre-climate cycle is running, and ends
when the car starts (verified on EX5, 2026-08). A car driven with the
cabin heater on still reports OFF here, exactly like the phone app,
whose AC indicator is the same field. The entity name reflects that
scope.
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
from dataclasses import dataclass
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
# The climate package's ATTR_TEMPERATURE is a deprecated re-export on Home
# Assistant's development branch for 2027.1 (removed in 2028.2): importing it
# there logs a warning that names this integration. homeassistant.const's has
# the same value and is not deprecated.
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify
from homeassistant.util.unit_conversion import TemperatureConverter

from .api import GeelyControlError, redact

from .const import (
    CLIMATE_MAX_TEMP_C,
    CLIMATE_MIN_TEMP_C,
    CLIMATE_TEMP_STEP_C,
    DOMAIN,
    PRESET_NONE,
    PRESET_RAPID_COOLING,
    PRESET_RAPID_WARMING,
    RCE_1_0_DURATION_SEC,
    RCE_1_0_KEY,
    RCE_AC_DURATION_SEC,
    RCE_KEY_CONDITIONER,
    RCE_KEY_TEMP,
    RCE_VAL_AC,
    SERVICE_CLIMATE,
    SERVICE_CLIMATE_1_0,
)
from .helpers import (
    walk as _walk,
    truthy as _truthy,
    number,
    car_refused,
    exterior_temp_is_stale,
    in_turn,
    NOT_SENT,
    quote_failure,
    schedule_refresh,
    send_ahead,
    send_to_cabin,
    steering_wheel_fitted,
)

_LOGGER = logging.getLogger(__name__)

# A temperature goes to the car as a start, so one that comes with an Off, or
# this many seconds after it, is only remembered. Home Assistant puts a climate
# back as a scene has it in two calls, the mode and then the temperature, and
# HomeKit sends the two together: with the climate off, the second started it.
_OFF_KEEPS_S = 5

# The notice that a rapid press was not confirmed is watched for so many
# seconds, and the car asked once more within them, since a parked one may not
# be polled again for a quarter of an hour: it is taken down when the car says
# the cycle runs after all. A Starray that had slept never said so, and warmed
# from -3.6 to 9 degrees in the six minutes after the notice (#140): a cabin
# that gains this many degrees Celsius counts as well. The sun gives a closed
# car two to three and a half in five minutes.
_RAPID_WATCH_S = 420
_RAPID_ASK_AGAIN_S = 300
_RAPID_WARMED_C = 5.0

_CLIMATE_PATH       = ("vehicleStatus", "additionalVehicleStatus", "climateStatus")
_INTERIOR_TEMP_PATH = (*_CLIMATE_PATH, "interiorTemp")
_EXTERIOR_TEMP_PATH = (*_CLIMATE_PATH, "exteriorTemp")
_PRECLIMATE_PATH    = (*_CLIMATE_PATH, "preClimateActive")
_DEFROST_PATH       = (*_CLIMATE_PATH, "defrost")






def _to_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return number(v)
    except (TypeError, ValueError):
        return None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    bundle = hass.data[DOMAIN][entry.entry_id]
    caps = bundle.get("capabilities") or {}
    if not caps.get("ac.enabled", True):
        _LOGGER.info("Capability says AC not supported on this trim - skipping climate entity")
        return
    add_entities([GeelyClimate(hass, bundle)])


@dataclass
class GeelyClimateExtraData(ExtraStoredData):
    """Setpoint carried across restarts in native Celsius, unconverted."""

    target_temp_c: float

    def as_dict(self) -> dict[str, Any]:
        return {"target_temp_c": self.target_temp_c}


class GeelyClimate(CoordinatorEntity, ClimateEntity, RestoreEntity):
    _attr_has_entity_name = True
    # The unit, and the two temperatures below, under both of Home
    # Assistant's names. From 2026.11 the climate base reads the native_
    # ones, and a class that provides only the old ones is served through a
    # shim that logs a warning at every start and stops working in 2027.11;
    # a class that provides the native names as well is left alone. Earlier
    # versions read only the old names.
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT_COOL]

    def __init__(self, hass: HomeAssistant, bundle: dict) -> None:
        super().__init__(bundle["coordinator"])
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._caps = bundle.get("capabilities") or {}
        # Which AC request this car's catalogue speaks - see _fire_ac.
        self._scheme_1_0 = bool(self._caps.get("ac.rce_1_0"))

        # Capability-driven bounds (fall back to const defaults).
        self._attr_min_temp = float(self._caps.get("ac.min", CLIMATE_MIN_TEMP_C))
        self._attr_max_temp = float(self._caps.get("ac.max", CLIMATE_MAX_TEMP_C))
        self._attr_target_temperature_step = float(self._caps.get("ac.step", CLIMATE_TEMP_STEP_C))

        # Preset support - rapid warming / rapid cooling only (stateless
        # one-shots that bundle AC + seat heat or vent). Defrost has its
        # own switch (real server status), not a preset.
        self._attr_preset_modes = [PRESET_NONE, PRESET_RAPID_WARMING, PRESET_RAPID_COOLING]
        # Optimistic preset: shown briefly after the user picks rapid_*,
        # then auto-clears back to "none" since there's no server flag.
        self._optimistic_preset: str | None = None
        self._optimistic_preset_until: float = 0.0
        # Optimistic hvac_action - set when the user fires temp/AC so the
        # UI doesn't flicker through IDLE while the cabin temp catches up.
        self._optimistic_action: HVACAction | None = None
        self._optimistic_action_until: float = 0.0
        # Moved on by every command of this entity's that the gateway accepts,
        # so the rapid check that runs a minute after a press can tell it has
        # been overtaken. Neither defrost, which is its own entity, nor the admin
        # services, which call the API directly, count.
        self._commands_accepted = 0
        # While the notice of an unconfirmed rapid press is watched: which
        # press, until when, and the cabin's readings since.
        self._rapid_notice: tuple[int, float, list[float]] | None = None
        self._rapid_pressed_at: float = 0.0

        features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        if self._attr_preset_modes:
            features |= ClimateEntityFeature.PRESET_MODE
        self._attr_supported_features = features

        self._attr_unique_id = f"geely_{self._vin}_climate"
        self._attr_name = "Remote Pre-Conditioning"
        device_name = bundle.get("device_name") or f"Geely ({self._vin})"
        # The display name says "Remote Pre-Conditioning", but the object_id
        # must stay `<device>_climate`: every shipped dashboard, card and
        # automation references climate.<device>_climate, and existing
        # installs already carry that id in the entity registry. Without this
        # suggestion a *fresh* install would generate
        # climate.<device>_remote_pre_conditioning and match none of them.
        # HA only honours entity_id suggestions on first registration.
        self.entity_id = f"climate.{slugify(f'{device_name} Climate')}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=device_name,
        )

        # Local cache: target temp is not server-readable, so we remember
        # the last value the user set and surface it as `target_temperature`.
        self._cached_target_temp: float = max(
            self._attr_min_temp, min(self._attr_max_temp, 22.0)
        )
        self._optimistic_hvac_mode: HVACMode | None = None
        self._optimistic_until: float = 0.0
        # Until when a temperature belongs to an Off (_OFF_KEEPS_S); 0 once a
        # start was asked for.
        self._off_until: float = 0.0
        # The last start that is still on its way to the car, and its number,
        # where commands wait their turn.
        self._starting: tuple[object, float] | None = None

    @property
    def extra_restore_state_data(self) -> GeelyClimateExtraData:
        """Persist the setpoint in native Celsius.

        The `temperature` state attribute is written in the *display* unit, so
        restoring from it on a Fahrenheit install reads 72 as 72 °C. Extra
        restore data is stored verbatim and is not unit-converted.
        """
        return GeelyClimateExtraData(self._cached_target_temp)

    async def async_added_to_hass(self) -> None:
        """Restore last target temp from HA's recorder on startup.

        Target temp is local-cache only (the Geely cloud doesn't store it).
        Without RestoreEntity, HA forgets the user's setpoint across
        restarts and shows the default 22°C.
        """
        await super().async_added_to_hass()

        extra = await self.async_get_last_extra_data()
        if extra is not None:
            stored = (extra.as_dict() or {}).get("target_temp_c")
            if stored is not None:
                try:
                    self._cached_target_temp = self._clamp_temp(float(stored))
                except (TypeError, ValueError):
                    pass
                else:
                    _LOGGER.debug("Restored target temp: %.1f °C",
                                  self._cached_target_temp)
                    return

        # Entries written before the native value was stored only have the
        # display-unit attribute. Convert it back rather than trusting it.
        last_state = await self.async_get_last_state()
        if last_state is None:
            return
        last_temp = last_state.attributes.get("temperature")
        if last_temp is None:
            return
        try:
            t = float(last_temp)
        except (TypeError, ValueError):
            return
        display_unit = self.hass.config.units.temperature_unit
        if display_unit != UnitOfTemperature.CELSIUS:
            t = TemperatureConverter.convert(
                t, display_unit, UnitOfTemperature.CELSIUS
            )
        self._cached_target_temp = self._clamp_temp(t)
        _LOGGER.debug("Restored target temp from legacy attribute: %.1f °C",
                      self._cached_target_temp)

    def _clamp_temp(self, value: float) -> float:
        value = max(self._attr_min_temp, min(self._attr_max_temp, value))
        # The 1.0 request carries whole degrees only, as its app sends them.
        return float(round(value)) if self._scheme_1_0 else value

    # ---- read state ----

    @property
    def native_current_temperature(self) -> float | None:
        return _to_float(_walk(self.coordinator.data or {}, _INTERIOR_TEMP_PATH))

    @property
    def current_temperature(self) -> float | None:
        # The name Home Assistant reads before 2026.11 (see the unit above).
        return self.native_current_temperature

    @property
    def native_target_temperature(self) -> float | None:
        return self._cached_target_temp

    @property
    def target_temperature(self) -> float | None:
        # The name Home Assistant reads before 2026.11 (see the unit above).
        return self.native_target_temperature

    @property
    def hvac_mode(self) -> HVACMode:
        if self._optimistic_hvac_mode is not None and time.time() < self._optimistic_until:
            return self._optimistic_hvac_mode
        if _truthy(_walk(self.coordinator.data or {}, _PRECLIMATE_PATH)):
            return HVACMode.HEAT_COOL
        if _truthy(_walk(self.coordinator.data or {}, _DEFROST_PATH)):
            return HVACMode.HEAT_COOL
        return HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction | None:
        # Off → OFF. Defrost takes precedence over heat/cool inference.
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        if _truthy(_walk(self.coordinator.data or {}, _DEFROST_PATH)):
            return HVACAction.DEFROSTING
        # Optimistic action while a recent user action is settling - avoids
        # the dropdown flickering between Cooling and Idle as the cabin
        # temp drifts across the dead-band.
        if (self._optimistic_action is not None
                and time.time() < self._optimistic_action_until):
            return self._optimistic_action
        # Compare cached target vs current interior temp. ±1.0°C dead-band
        # → IDLE. Wider than the typical 0.5° AC step so small temp drift
        # doesn't constantly flip the action.
        target = self._cached_target_temp
        current = _to_float(_walk(self.coordinator.data or {}, _INTERIOR_TEMP_PATH))
        if target is not None and current is not None:
            if target > current + 1.0:
                return HVACAction.HEATING
            if target < current - 1.0:
                return HVACAction.COOLING
        return HVACAction.IDLE

    @property
    def preset_mode(self) -> str | None:
        # Rapid warming / cooling are stateless - show optimistically for
        # ~30s after firing, then revert to "none". Defrost is NOT a
        # preset (it has a real server status, exposed as a switch).
        if (self._optimistic_preset is not None
                and time.time() < self._optimistic_preset_until):
            return self._optimistic_preset
        return PRESET_NONE

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # Unknown where the car disowns the reading, as the sensor has it: an
        # E2 sends 125 there beside a flag that says it is not valid (#72).
        data = self.coordinator.data or {}
        stale = exterior_temp_is_stale(_walk(data, _CLIMATE_PATH))
        return {
            "exterior_temperature": None if stale else _to_float(
                _walk(data, _EXTERIOR_TEMP_PATH)),
        }

    # ---- writes ----

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        # Fire FIRST, then apply optimistic state - so a server-rejected
        # command doesn't leave the UI showing a state the car never reached.
        if hvac_mode == HVACMode.HEAT_COOL:
            self._off_until = 0.0
            # It goes out instead of a start that still waits for the car, so it
            # has the number that one was asked for with.
            waiting = self._starting
            temp = waiting[1] if waiting else self._cached_target_temp
            if not await self._start(temp):
                return
            if waiting:
                self._cached_target_temp = temp
            self._set_optimistic(HVACMode.HEAT_COOL)
        elif hvac_mode == HVACMode.OFF:
            self._off_until, taken = time.monotonic() + _OFF_KEEPS_S, False
            try:
                taken = await self._fire_ac("stop", self._cached_target_temp)
            finally:
                if not taken:
                    self._off_until = 0.0
                elif self._off_until:
                    self._off_until = time.monotonic() + _OFF_KEEPS_S
            if not taken:
                return
            self._commands_accepted += 1
            # One command, and no optimistic Off while the defroster is still
            # running. This used to chain a second stop for the defroster, so
            # that hvac_mode - which reports HEAT_COOL for defrost as well as
            # pre-climate - would not show Off and then flip back. But the car
            # executes one remote command at a time and rejects the next with
            # "the last request has not yet been executed": the AC did stop,
            # the second command failed, the exception skipped the optimistic
            # update entirely, and the user got an error for an action that
            # worked. It is the same double-fire that broke rapid warming.
            #
            # So: stop the AC, and if the defroster is still on, say so rather
            # than claim Off. hvac_mode keeps reporting HEAT_COOL from the
            # defrost field, which is the truth, and switch.defrost turns that
            # off in its own single command.
            if _truthy(_walk(self.coordinator.data or {}, _DEFROST_PATH)):
                _LOGGER.debug(
                    "AC stopped; defroster still running, so hvac_mode stays "
                    "heat_cool - use switch.defrost to stop it"
                )
            else:
                self._set_optimistic(HVACMode.OFF)
        self.async_write_ha_state()

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT_COOL)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        temp = kwargs.get(ATTR_TEMPERATURE)
        if temp is None:
            return
        clamped = self._clamp_temp(float(temp))
        mode = kwargs.get("hvac_mode")
        going_off = time.monotonic() < self._off_until
        if mode == HVACMode.OFF or (going_off and mode is None):
            self._cached_target_temp = clamped
            if going_off:
                self.async_write_ha_state()
            else:
                await self.async_set_hvac_mode(HVACMode.OFF)
            return
        self._off_until = 0.0
        # Fire FIRST - only update cached target + optimistic action if
        # the server accepts. Avoids the UI showing a temp the car never
        # received.
        if not await self._start(clamped):
            return
        # The setpoint goes out as a start, so on a car that was off it turns
        # the climate on. Without this the entity went on saying Off, and
        # hvac_action - which answers OFF whenever the mode is Off - hid the
        # optimistic action set below.
        self._set_optimistic(HVACMode.HEAT_COOL)
        # Optimistic action so the UI doesn't flicker through IDLE while
        # the dead-band recomputes against the not-yet-changed cabin temp.
        current = _to_float(_walk(self.coordinator.data or {}, _INTERIOR_TEMP_PATH))
        if current is not None:
            if clamped > current + 1.0:
                self._optimistic_action = HVACAction.HEATING
            elif clamped < current - 1.0:
                self._optimistic_action = HVACAction.COOLING
            else:
                self._optimistic_action = HVACAction.IDLE
            self._optimistic_action_until = time.time() + 60
        self._cached_target_temp = clamped
        self.async_write_ha_state()

    async def _start(self, temp: float) -> bool:
        """The AC on at `temp`. False if a newer command took its place."""
        mine = self._starting = (object(), temp) if in_turn(self.coordinator) else None
        try:
            taken = await self._fire_ac("start", temp)
        finally:
            if self._starting is mine:
                self._starting = None
        if taken:
            self._commands_accepted += 1
        return taken

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == PRESET_RAPID_WARMING:
            await self._fire_rapid(warming=True)
        elif preset_mode == PRESET_RAPID_COOLING:
            await self._fire_rapid(warming=False)
        elif preset_mode == PRESET_NONE:
            # User explicitly chose "none" - clear any optimistic preset
            # immediately. There's no server-side action; defrost is its
            # own switch.
            self._optimistic_preset = None
            self._optimistic_preset_until = 0.0
            self.async_write_ha_state()

    async def _fire_rapid(self, *, warming: bool) -> None:
        """Compound rapid warming/cooling - bundles AC + both seat features.

        Fires the charge-server compound POST FIRST. Only on server-accept
        do we update cached temp + optimistic preset/mode/action so the UI
        never shows a state the server didn't accept.

        One command, deliberately. v1.21.5 followed this with per-seat RCE_2
        calls, on the theory that a car ignoring its warm seats had ignored
        the bundle's seat block. A log on #19 disproved that and showed the
        harm: the accepted request already carries `paa.heat.11: 3` and
        `paa.heat.19: 3`, so the seats were always in it - and the follow-up
        calls arrived while the car was still executing the bundle, were
        rejected with "the last request has not yet been executed", and left
        the climate itself not running. A car that ignores the seat half of
        an accepted request needs a fix in the request, not a second request
        racing the first.
        """
        self._off_until = 0.0
        target = self._attr_max_temp if warming else self._attr_min_temp
        # The app's own rapid-warming body carries the steering wheel as
        # "sw": "true" (captured on a real car, #4). Sent only when the car
        # shows evidence of the wheel and only when warming - every other
        # car keeps the exact body verified working on #19, where sw never
        # appeared and the seats still warmed.
        wheel = warming and steering_wheel_fitted(
            self._caps, self.coordinator.data)
        def call():
            return self._api.rapid_climate(
                ac=True,
                temp=_fmt_temp(target),
                heat_seats=["11", "19"] if warming else None,
                vent_seats=None if warming else ["11", "19"],
                vlt=not warming,
                sw=True if wheel else None,
            )
        try:
            if warming:
                resp = await send_to_cabin(self, call, rapid=True)
                if resp is NOT_SENT:
                    return
            else:
                # It can open the windows a crack, so it does not wait its turn.
                # The front seats are in the request: what of theirs still waits
                # is older, and would undo it.
                resp = await send_ahead(self, call, thing="windows", rapid=True, covers=[
                    self.unique_id, *(f"geely_{self._vin}_sel_seat_{what}_{seat}"
                                      for what in ("heat", "vent") for seat in ("driver", "passenger"))])
        except GeelyControlError as e:
            raise car_refused(f"Geely rapid {('warming' if warming else 'cooling')}: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "rapid %s",
                                 "warm" if warming else "cool")
            raise HomeAssistantError(f"Geely rapid failure: {said}") from None
        # Server accepted - apply optimistic state.
        self._cached_target_temp = target
        self._set_optimistic(HVACMode.HEAT_COOL)
        # Optimistic action while cabin temp catches up (won't flicker
        # because the dead-band crossing happens off-screen).
        if warming:
            self._optimistic_action = HVACAction.HEATING
        else:
            self._optimistic_action = HVACAction.COOLING
        self._optimistic_action_until = time.time() + 60
        # Surface the chosen preset briefly, then auto-revert to "none".
        self._optimistic_preset = (
            PRESET_RAPID_WARMING if warming else PRESET_RAPID_COOLING
        )
        self._optimistic_preset_until = time.time() + 30
        _LOGGER.debug("Geely rapid %s response=%s",
                      "warming" if warming else "cooling",
                      self._api.without_secrets(redact(resp)))

        # Three polls, then a verdict. The first two are the seat read-back
        # story (#19): the rapid bundle asks for the cabin AND both front
        # seats in one request, the seat state arrives on the car's own
        # schedule, and a single poll at eight seconds can land before it.
        #
        # The third poll and the `after` are newer, and they exist because
        # "accepted" was being worn as "running". The gateway answers 1000 to
        # a rapid it will never deliver - the maintainer pressed Rapid cool,
        # watched the card show it on for the optimistic window, and the car
        # outside never started. The entity had the counter-evidence at t=8
        # and t=20 (preClimateActive never moved) and did nothing with it.
        # After the last poll, _verify_rapid either lets a visibly-running
        # cycle stand, or drops every optimistic override and says out loud
        # that the car has not reported starting.
        self._rapid_warming = warming
        self._rapid_pressed_at = time.time()
        self._commands_accepted += 1
        press = self._commands_accepted
        schedule_refresh(self._hass, self.coordinator, 8, 20, 40,
                         after=lambda: self._verify_rapid(press))
        self.async_write_ha_state()

    # ---- helpers ----

    def _verify_rapid(self, press: int | None = None) -> None:
        """The gateway said yes; this is whether the car did.

        Runs after the last post-rapid poll, ~70s in. A cycle that started
        shows as preClimateActive by then (owners confirm rapid inside ~30s,
        #4), so its absence across three polls is read as "did not start":
        every optimistic override is dropped, and the failure is said out
        loud instead of being left to expire quietly minutes later with the
        owner still waiting for cold air.

        Worded as "has not reported starting" rather than "failed", because
        a car can be asleep and catch up late - rare, and a wrong "it is
        running" costs more than a wrong "check the car".

        `press` is the count of accepted commands when the cycle was asked
        for. Anything accepted since - Off, a new setpoint, a second press -
        has overtaken it, and the check says nothing: turning the climate off
        within the minute drew "has not reported starting" for a cycle the
        owner had ended, and a second press had the first check clear the
        second one's state.
        """
        if press is not None and press != self._commands_accepted:
            return                          # overtaken by a later command
        if _truthy(_walk(self.coordinator.data or {}, _PRECLIMATE_PATH)):
            return                          # visibly running - nothing to say
        self._optimistic_hvac_mode = None
        self._optimistic_until = 0.0
        self._optimistic_action = None
        self._optimistic_action_until = 0.0
        self._optimistic_preset = None
        self._optimistic_preset_until = 0.0
        self.async_write_ha_state()
        what = "warming" if getattr(self, "_rapid_warming", False) else "cooling"
        self._notify_rapid_silence(what)
        self._rapid_notice = (self._commands_accepted, time.time() + _RAPID_WATCH_S, [])
        self._rapid_shows()                 # the reading the next is held against
        schedule_refresh(self._hass, self.coordinator, _RAPID_ASK_AGAIN_S)

    def _rapid_shows(self) -> bool:
        """Whether the car shows, after all, that a rapid press took: it says
        the cycle runs, or its cabin warms as was asked. For the cabin only
        readings the car sent since the press count - the last one from before
        a sleep can be hours old - and none once another climate command is
        out or the defroster runs."""
        data = self.coordinator.data or {}
        if _truthy(_walk(data, _PRECLIMATE_PATH)):
            return True
        press, _, seen = self._rapid_notice
        sent = _to_float(_walk(data, ("vehicleStatus", "updateTime")))
        inside = self.native_current_temperature
        if (not getattr(self, "_rapid_warming", False) or press != self._commands_accepted
                or _truthy(_walk(data, _DEFROST_PATH)) or inside is None
                or sent is None or sent / 1000 < self._rapid_pressed_at):
            return False
        seen.append(inside)
        return inside - min(seen) >= _RAPID_WARMED_C

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._rapid_notice is not None:
            if time.time() > self._rapid_notice[1]:
                self._rapid_notice = None
            elif self._rapid_shows():
                self._rapid_notice = None
                self._withdraw_rapid_silence()
        super()._handle_coordinator_update()

    def _withdraw_rapid_silence(self) -> None:
        """Take the notice down; one its owner dismissed already is no error."""
        from homeassistant.components import persistent_notification
        persistent_notification.async_dismiss(self._hass, f"geely_rapid_{self._vin}")

    def _notify_rapid_silence(self, what: str) -> None:
        """One visible notice beats a control that quietly un-presses itself.

        Separate method so tests can observe it without faking Home
        Assistant's notification machinery, and guarded so a notification
        failure can never break the state cleanup that precedes it.
        """
        try:
            from homeassistant.components import persistent_notification
            persistent_notification.async_create(
                self._hass,
                (f"The cloud accepted rapid {what}, but the car has not "
                 f"reported starting it after a minute. It may be asleep or "
                 f"out of coverage - worth a glance at the car or the app "
                 f"before assuming it is running. If the car shows in the next "
                 f"few minutes that it is, this notice goes by itself."),
                title="Geely: rapid command not confirmed",
                notification_id=f"geely_rapid_{self._vin}",
            )
        except Exception:  # noqa: BLE001 - the cleanup above must stand
            _LOGGER.warning(
                "rapid %s accepted by the cloud but never confirmed by the "
                "car; notification could not be created", what)

    def _set_optimistic(self, mode: HVACMode) -> None:
        self._optimistic_hvac_mode = mode
        self._optimistic_until = time.time() + 30

    async def _fire_ac(self, command: str, temp: float) -> bool:
        """The AC request, in the scheme this car's catalogue speaks. False if a
        newer command took its place.

        The 1.0 one is an E2 app's own (#72): one parameter, the setpoint as a
        whole number, and duration 60 on the stop as well as the start.
        """
        if self._scheme_1_0:
            return await self._fire(command, [{"key": RCE_1_0_KEY, "value": str(round(temp))}],
                                    RCE_1_0_DURATION_SEC, SERVICE_CLIMATE_1_0)
        return await self._fire(
            command,
            [
                {"key": RCE_KEY_CONDITIONER, "value": RCE_VAL_AC},
                {"key": RCE_KEY_TEMP, "value": _fmt_temp(temp)},
            ],
            RCE_AC_DURATION_SEC if command == "start" else 0,
        )

    async def _fire(self, command: str, params: list[dict], duration: int,
                    service_id: str = SERVICE_CLIMATE) -> bool:
        # Callers set optimistic state AFTER awaiting this method, so on
        # error there's nothing to clean up here - just surface the error.
        try:
            resp = await send_to_cabin(
                self, lambda: self._api.control(service_id, params, command, duration),
                ends=command == "stop")
        except GeelyControlError as e:
            raise car_refused(f"Geely climate: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "climate %s", command)
            raise HomeAssistantError(f"Geely climate failure: {said}") from None
        if resp is NOT_SENT:
            return False
        _LOGGER.debug(
            "Geely climate %s params=%s duration=%d response=%s",
            command, redact(params), duration,
            self._api.without_secrets(redact(resp)),
        )

        schedule_refresh(self._hass, self.coordinator, 8)
        return True


def _fmt_temp(t: float) -> str:
    """Format temp as the Geely API expects: '22.0', '15.5', '17.5' etc."""
    return f"{t:.1f}"
