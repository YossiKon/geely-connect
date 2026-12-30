"""Geely time entities - Scheduled Charging start / end times.

Reads from `data["_scheduled_charging"]` (populated by the coordinator
each poll via `api.charge_server_get("6")`):
  rbcStartTime: "23:00"
  rbcEndTime:   "07:00"
  bcCycleActive: "true" (only present when scheduled charging is on)
  rbcTarget:    "2"
  rbcModel:     ""

Writes via `api.scheduled_charging_set()` while scheduled charging is on:
the full body with `start`, which re-asserts it with the new window. While it
is off nothing goes out. The car drops a window that comes with `stop`, so the
time waits here and goes with the next start (helpers.keep_window_end, #123).

On a car whose catalogue puts the schedule in slot 2 (an E2, #72) both read
the slot's own window, `startTime` and `endtime`, and a change goes out in
the E2 app's body at once, with `start` while the schedule is on and `stop`
while it is off. The E2's app sends its
window only with the toggle; that a stop stores it is shown by the car's
read-back after one, while resending start while on, or stop while off, is
untried there.
"""
# -----------------------------------------------------------------------------
# Portions of this file - the reverse-engineered Geely protocol / field mappings
# (the parts that required protocol research) - are derived from
# nitaybz/geely-global-ha, used under the MIT License. See NOTICE.txt.
# Original framework, security hardening and transport are our own work.
# -----------------------------------------------------------------------------
from __future__ import annotations

import logging
import time as time_mod
from dataclasses import dataclass
from datetime import time as dtime
from typing import Any

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import GeelyControlError, redact, window_length
from .const import CONF_PROXIMITY_PHONES, DOMAIN
from .helpers import (api_serves, car_refused, charging_window, keep_window_end,
                      kept_window_end, note_schedule_write, note_window_sent,
                      note_slot_2_window_sent, quote_failure, read_slot_6,
                      redraw_schedule, restore_window_end, schedule_6_is_on,
                      schedule_intent, schedule_lock, schedule_refresh, slot_2_is_on,
                      slot_2_window, slot_2_window_now, waiting_window, watch_schedule)

_LOGGER = logging.getLogger(__name__)


def _parse_hhmm(s: str | None) -> dtime | None:
    # A number where the slot holds a time would raise TypeError inside
    # native_value, on every state write.
    if not isinstance(s, str) or ":" not in s:
        return None
    try:
        h, m = s.split(":", 1)
        return dtime(int(h), int(m))
    except (TypeError, ValueError):
        return None


def _fmt_hhmm(t: dtime) -> str:
    return f"{t.hour:02d}:{t.minute:02d}"




async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    bundle = hass.data[DOMAIN][entry.entry_id]
    if entry.options.get(CONF_PROXIMITY_PHONES):
        from .proximity_settings import GeelyProximityHour
        add_entities([GeelyProximityHour(bundle, "from"), GeelyProximityHour(bundle, "until")])
    caps = bundle.get("capabilities") or {}
    verdict = bundle.get("propulsion")
    if verdict and not verdict.charges:
        _LOGGER.debug("No socket on this car - skipping the charging schedule")
        return
    if not caps.get("scheduled_charging.enabled", True) and not caps.get("charging.enabled", True):
        _LOGGER.info("Capability says scheduled charging not supported - skipping time entities")
        return
    # Read and written through the charge-server, which a new-platform car
    # serves only with a vehicle token - see helpers.api_serves (#88, #114).
    if not api_serves(bundle.get("api"), "charge_server"):
        _LOGGER.debug("No charge-server on this platform - skipping the charging schedule")
        return
    add_entities([
        GeelyScheduledChargingTime(hass, bundle, "start"),
        GeelyScheduledChargingTime(hass, bundle, "end"),
    ])


@dataclass
class _WaitingEnd(ExtraStoredData):
    """An end of the window that waits for a start, over a restart, and the
    window the car held when it was set."""

    end: str
    car: list

    def as_dict(self) -> dict[str, Any]:
        return {"end": self.end, "car": self.car}


class GeelyScheduledChargingTime(CoordinatorEntity, RestoreEntity, TimeEntity):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG
    _unrecorded_attributes = frozenset({"not_sent_yet"})

    def __init__(self, hass: HomeAssistant, bundle: dict, kind: str) -> None:
        super().__init__(bundle["coordinator"])
        assert kind in ("start", "end")
        self._hass = hass
        self._api = bundle["api"]
        self._vin = bundle["vin"]
        self._kind = kind
        self._field = "rbcStartTime" if kind == "start" else "rbcEndTime"
        self._attr_unique_id = f"geely_{self._vin}_time_scheduled_charging_{kind}"
        self._attr_name = f"Scheduled Charging {kind.title()}"
        self._attr_icon = "mdi:clock-time-four-outline"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)},
            manufacturer="Geely",
            name=bundle.get("device_name") or f"Geely ({self._vin})",
        )
        # Optimistic value: stays for 60s after a successful set so the
        # slow Geely server propagation (about 30s for scheduled charging)
        # doesn't briefly revert the displayed time.
        self._optimistic_value: dtime | None = None
        self._optimistic_until: float = 0.0
        self._slot_2 = bool((bundle.get("capabilities") or {})
                            .get("scheduled_charging.slot_2"))

    def _sched(self) -> dict:
        return (self.coordinator.data or {}).get("_scheduled_charging") or {}

    def _waiting(self) -> str | None:
        """This end of the window, while it waits for the switch. None ever
        does on an E2, which keeps a window that comes with `stop`."""
        return waiting_window(self.coordinator, time_mod.time()).get(self._field)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        return {"not_sent_yet": True} if self._waiting() else None

    @property
    def extra_restore_state_data(self) -> _WaitingEnd | None:
        kept = kept_window_end(self.coordinator, self._field, time_mod.time())
        return kept and _WaitingEnd(*kept)

    async def async_added_to_hass(self) -> None:
        """Take a time that waited through a restart up again."""
        await super().async_added_to_hass()
        self.async_on_remove(watch_schedule(self.coordinator, self.async_write_ha_state))
        last = await self.async_get_last_extra_data()
        kept = last.as_dict() if last is not None and not self._slot_2 else {}
        car = kept.get("car")
        if _parse_hhmm(kept.get("end")) is not None and isinstance(car, list) and len(car) == 2:
            restore_window_end(self.coordinator, self._field, kept["end"], car, time_mod.time())

    @property
    def native_value(self) -> dtime | None:
        # Optimistic override - holds for the full 60s. Don't drop early
        # on server match: we patch coordinator.data ourselves after a
        # fire, so the "match" check would always succeed and defeat
        # the guard.
        if (self._optimistic_value is not None
                and time_mod.time() < self._optimistic_until):
            return self._optimistic_value
        if self._slot_2:
            window = slot_2_window(self._sched()) or {}
            return _parse_hhmm(window.get("startTime" if self._kind == "start" else "endtime"))
        return _parse_hhmm(charging_window(self.coordinator, time_mod.time()).get(self._field))

    async def async_set_value(self, value: dtime) -> None:
        # One write to the schedule at a time (helpers.schedule_lock): the
        # other end of the window and the on/off are read under it.
        async with schedule_lock(self.coordinator):
            if self._slot_2:
                await self._set_slot_2(value)
            else:
                await self._set_slot_6(value)

    async def _set_slot_6(self, value: dtime) -> None:
        now = time_mod.time()
        if schedule_intent(self.coordinator, now) is None:
            # On or off as the car has it, unless the switch was just pressed
            # here: for a while the server can still answer from before that.
            await read_slot_6(self._hass, self._api, self.coordinator)
            redraw_schedule(self.coordinator)
            now = time_mod.time()
        sched = self._sched()
        if not sched:
            # Neither on nor off, so neither to be sent nor to wait.
            raise HomeAssistantError(
                "Geely Scheduled Charging time: the car's charging schedule has "
                "not been read yet - try again in a minute")
        if not schedule_6_is_on(self.coordinator, now):
            keep_window_end(self.coordinator, self._field, _fmt_hhmm(value), now)
            self._optimistic_value = None
            self.async_write_ha_state()
            return
        window = {**charging_window(self.coordinator, now), self._field: _fmt_hhmm(value)}
        new_start = window["rbcStartTime"] or "23:00"
        new_end = window["rbcEndTime"] or "07:00"
        rbc_target = sched.get("rbcTarget") or "2"
        # GET echoes `rbcModel`; SET writes it as `chargeModel`.
        charge_model = sched.get("rbcModel") or "0"
        try:
            resp = await self._hass.async_add_executor_job(
                lambda: self._api.scheduled_charging_set(
                    command="start",
                    start_time=new_start,
                    end_time=new_end,
                    rbc_target=rbc_target,
                    charge_model=charge_model,
                )
            )
        except GeelyControlError as e:
            raise car_refused(f"Geely Scheduled Charging time: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "scheduled-charging set time")
            raise HomeAssistantError(
                f"Geely Scheduled Charging time failure: {said}") from None
        _LOGGER.debug("Set scheduled charging %s=%s response=%s",
                      self._kind, _fmt_hhmm(value),
                      self._api.without_secrets(redact(resp)))

        # Held for 60 s, until the slow server propagation (about 30 s)
        # catches up: the other end and the switch build their bodies from it.
        self._optimistic_value = value
        self._optimistic_until = time_mod.time() + 60
        note_window_sent(self.coordinator, new_start, new_end, time_mod.time())
        note_schedule_write(self.coordinator)
        self.async_write_ha_state()

        # Server takes about 30s to propagate, so refresh at 15, 35 and 55s.
        # Delays are relative.
        schedule_refresh(self._hass, self.coordinator, 15, 20, 20)

    async def _set_slot_2(self, value: dtime) -> None:
        window = slot_2_window_now(self.coordinator, time_mod.time())
        if window is None:
            raise HomeAssistantError(
                "Geely Scheduled Charging time: the car holds no charging window "
                "yet - set the start and end once in the Geely app")
        start = _fmt_hhmm(value) if self._kind == "start" else window["startTime"]
        end = _fmt_hhmm(value) if self._kind == "end" else window["endtime"]
        if start == end:
            raise HomeAssistantError(
                "Geely Scheduled Charging time: the start and the end can't be the same")
        # `chargeSts` first, `timerId` as the fallback (helpers.slot_2_is_on):
        # a start from here moves the first and not the second, and reading
        # the second sent every later time change out as `stop` (#72).
        # What the owner just asked the switch for comes first: a poll in
        # between puts the server's stale answer back, on an E2 with every
        # poll while the plug is in (#72).
        intent = schedule_intent(self.coordinator, time_mod.time())
        on = slot_2_is_on(self.coordinator.data) is True if intent is None else intent
        command = "start" if on else "stop"
        try:
            resp = await self._hass.async_add_executor_job(
                lambda: self._api.scheduled_charging_set_slot_2(
                    command=command, start_time=start, end_time=end,
                    day=window.get("day") or "1,2,3,4,5,6,7",
                )
            )
        except GeelyControlError as e:
            raise car_refused(f"Geely Scheduled Charging time: {e.message}", e.code) from e
        except Exception as e:
            said = quote_failure(_LOGGER, self._api, e, "scheduled-charging set time")
            raise HomeAssistantError(
                f"Geely Scheduled Charging time failure: {said}") from None
        _LOGGER.debug("Set scheduled charging %s=%s response=%s",
                      self._kind, _fmt_hhmm(value),
                      self._api.without_secrets(redact(resp)))
        self._optimistic_value = value
        self._optimistic_until = time_mod.time() + 60
        current = slot_2_window(self._sched())
        if current is not None:
            current.update(startTime=start, endtime=end, duration=window_length(start, end))
        note_slot_2_window_sent(self.coordinator, start, end, time_mod.time())
        note_schedule_write(self.coordinator)
        self.async_write_ha_state()
        schedule_refresh(self._hass, self.coordinator, 15, 20, 20)
