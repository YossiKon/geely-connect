"""Proximity Lock: the car unlocks as a chosen phone comes near, and locks as it
leaves.

None of it exists for an owner who has not chosen a phone under Configure, and
while its switch is off, as it is to begin with, or outside of the hours it was
given, nothing is listened to and nothing is compared.

What a phone's report asks for (proximity_logic.py) is no more than a wish: the
car is read before anything is sent, one on the road is left alone, and one that
was parked somewhere else meanwhile is compared there.

Who relies on a car that locks itself has to hear when it does not: a door left
open, a car left switched on, one that has not been heard of since it drove off.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import (
    ATTR_LATITUDE,
    ATTR_LONGITUDE,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util, slugify

from .const import DOMAIN
from .helpers import SUCCESS_CODES
from .helpers import number as finite_number
from .proximity_logic import (
    LOCK,
    UNLOCK,
    Car,
    Fix,
    Proximity,
    Stand,
    Ways,
    metres_between,
    read_car,
)
from .proximity_settings import MODES, SETTINGS, proximity_settings

_LOGGER = logging.getLogger(__name__)

# When to try again what could not be done, in seconds; and after how many tries
# the owner is told, while they go on: a door is closed some time.
_AGAIN_S = {UNLOCK: (10, 20), LOCK: (20, 60, 120, 240, 600, 600, 600, 600, 600)}
_TELL_AFTER = 2
# After a command the car is looked at again: after a lock because it can take a
# minute to say so, after an unlock because nobody may have come. If somebody
# may be at it then, it is looked at once more, and locked if nobody was.
_CHECK_S = {LOCK: (75,), UNLOCK: (120, 600)}
# What failed for want of an answer is tried again after so many seconds: a look
# at the car, and the question for its place, that one so often in all.
_NO_ANSWER_S, _FINDS = 60, 3
# A clock that says so many seconds less than it did was put back.
_PUT_BACK_S = 60
# With a door open, or switched on, for so long, its owner is told; and when it
# stands unlocked and could not be read for so long.
_TELL_OPEN_S, _TELL_UNREAD_S = 1800, 900
_TICK_S = 5


def phone_fix(state: State | None) -> Fix | None:
    """The place in a phone's state; None where it names none, or not how well
    it knows: an app that sends no accuracy has 0 for it."""
    at = state.attributes if state is not None else {}
    try:
        fix = Fix(finite_number(at[ATTR_LATITUDE]), finite_number(at[ATTR_LONGITUDE]),
                  finite_number(at["gps_accuracy"]),
                  finite_number(at["speed"]) if at.get("speed") is not None else None)
    except (KeyError, TypeError, ValueError):
        return None
    return fix if fix.accuracy > 0 else None


def bluetooth_sensors(hass: HomeAssistant, trackers: list[str]) -> dict[str, str]:
    """The sensors by which phones say what they are connected to, each with its
    phone. Home Assistant's app has one on Android, where its owner turns it on."""
    registry, found = er.async_get(hass), {}
    for who in trackers:
        phone = registry.async_get(who)
        if phone is not None and phone.device_id is not None:
            found.update({
                e.entity_id: who for e in er.async_entries_for_device(registry, phone.device_id)
                if e.platform == "mobile_app" and e.unique_id.endswith("_bluetooth_connection")})
    return found


def bluetooth_names(state: State | None, which: str) -> set[str]:
    """The names in one of the lists of such a sensor: `paired_devices`, or
    `connected_paired_devices`. It has them as "11:22:33:44:55:66 (My car)"."""
    listed = state.attributes.get(which) if state is not None else None
    return {re.sub(r"^[0-9A-Fa-f:]{17} \((.*)\)$", r"\1", str(one))
            for one in (listed if isinstance(listed, (list, tuple)) else ())}


class GeelyProximityLock(SwitchEntity, RestoreEntity):
    """Unlocks the car as a chosen phone comes near and locks it as the phone
    leaves, while it is on."""

    _attr_has_entity_name = True
    _attr_name = "Proximity Lock (beta)"
    _attr_icon = "mdi:car-key"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False
    _attr_is_on = False
    _unrecorded_attributes = frozenset({"working", "phones", "last_action", "last_action_at"})

    def __init__(self, hass: HomeAssistant, bundle: dict, chosen: list[str],
                 bluetooth: list[str]) -> None:
        self._hass = hass
        self._api = bundle["api"]
        self._coordinator = bundle["coordinator"]
        self._vin = bundle["vin"]
        self._settings = proximity_settings(bundle)
        # The phones by their registry ids, as they were chosen; and by the entity
        # ids that they have, each with its number among those, as far as Home
        # Assistant had them when it began.
        self._chosen = chosen
        self._phones: dict[str, int] = {}
        self._missing = 0
        # The car's name on the phones' lists of Bluetooth devices, and the
        # sensors that have those.
        self._bluetooth = set(bluetooth)
        self._sensors: dict[str, str] = {}
        self._car_name = bundle.get("device_name") or f"Geely ({self._vin})"
        self._attr_unique_id = f"geely_{self._vin}_sw_proximity_lock"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._vin)}, manufacturer="Geely", name=self._car_name)
        self._logic: Proximity | None = None
        self._busy = asyncio.Lock()
        # What it listens to while it works, and the hours it was given; what
        # is due again, by phone.
        self._ends: list[Callable[[], None]] = []
        self._hours: list[Callable[[], None]] = []
        self._due: dict[str, tuple[str, Callable[[], None]]] = {}
        # The look at the car that follows the last command.
        self._after: Callable[[], None] = lambda: None
        # When it unlocked the car, until somebody is known to have come to it.
        self._opened: datetime | None = None
        # What the clock said at the last tick.
        self._ticked: datetime | None = None
        self._last: dict[str, str] = {}
        # Where the car was asked for its place: when next, how often so far.
        self._find: tuple[Stand | None, datetime | None, int] = (None, None, 0)
        # What the owner was told of, "open", "road" or "off", and in which words,
        # until that is over.
        self._told: tuple[str, str] | None = None
        # What was asked for and what came of it, for the diagnostics report.
        self._trail: deque[dict[str, Any]] = deque(maxlen=20)
        self._ways = Ways()

    @property
    def suggested_object_id(self) -> str:
        """Its id has no "beta" in it, and stays when its name loses it."""
        return "Proximity Lock"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not self._ends:
            return {"working": False, **self._last}
        words = {True: "near", False: "away", None: "unknown"}
        known = self._logic.phones
        return {"working": True, "phones": {
            who: words[None] if who not in known
            else "connected" if known[who].linked and known[who].near and not known[who].out
            else words[known[who].near] for who in self._phones}, **self._last}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._settings.changed = self._start_again
        self._settings.report = self._report
        last = await self.async_get_last_state()
        if last is None or last.state != STATE_ON:
            return
        self._last = {k: last.attributes[k] for k in ("last_action", "last_action_at")
                      if k in last.attributes}
        self._start()
        # Unlocked just before the restart: did anybody come?
        sent = dt_util.parse_datetime(str(self._last.get("last_action_at")))
        if (self._logic is not None and sent is not None
                and self._last.get("last_action") == f"{UNLOCK}ed"
                and (dt_util.utcnow() - sent).total_seconds() < _CHECK_S[UNLOCK][1]):
            self._check(self._logic, UNLOCK, sent, 1)

    async def async_will_remove_from_hass(self) -> None:
        self._settings.changed = lambda: None
        self._stop()
        # Loaded anew, it does not know what it told before.
        self._tell_of_missing(0)
        if self._told is not None:
            self._told_no_more(self._told[0])

    async def async_turn_on(self, **_: Any) -> None:
        self._start()
        self.async_write_ha_state()

    async def async_turn_off(self, **_: Any) -> None:
        self._stop()
        self._tell_of_missing(0)
        self._told_no_more("off")
        self._attr_is_on, self._opened = False, None
        self.async_write_ha_state()

    def _report(self) -> dict[str, Any]:
        """For the diagnostics report: no phone's name and no place."""
        logic = self._logic
        now, place, phones = dt_util.utcnow(), logic and logic.place, []
        for who, p in logic.phones.items() if logic is not None else ():
            phones.append({"who": self._phones.get(who), "near": p.near, "linked": p.linked,
                           "asked": p.asked, "words": p.words, "moving": p.moving,
                           "usual_gap_s": p.usual_gap(), **({
                "accuracy": round(p.fix.accuracy), "seconds_ago": round((now - p.at).total_seconds()),
                "metres_from_the_car": round(metres_between(p.fix, place)) if place else None,
            } if p.fix is not None else {})})
        return {"on": bool(self._attr_is_on), "working": bool(self._ends),
                "radius": self._settings.radius, "mode": self._settings.mode,
                "at_home": self._settings.at_home,
                "hours": {which: str(at) for which, at in self._settings.hours.items()},
                "chosen": len(self._chosen), "missing": self._missing,
                "bluetooth": [len(self._bluetooth), len(self._sensors)],
                "car_found": bool(place), "known": phones, "trail": list(self._trail),
                "ways": self._ways.report()}

    @callback
    def _note(self, logic: Proximity, who: str, want: str, came: str) -> None:
        fix, place = logic.phones[who].fix, logic.place
        self._trail.append({
            "at": dt_util.utcnow().isoformat(timespec="seconds"),
            "who": self._phones.get(who), "asked_for": want, "came_of_it": came,
            "metres": round(metres_between(fix, place)) if fix and place else None,
            "accuracy": round(fix.accuracy) if fix else None})

    # ------------------------------------------------- the chosen phones ---

    @callback
    def _find_phones(self) -> dict[str, int]:
        """The chosen phones that Home Assistant has, by their entity ids as those
        are now, each with its number among the chosen ones."""
        registry = er.async_get(self._hass)
        found = ((registry.async_get(one), n) for n, one in enumerate(self._chosen, 1))
        return {phone.entity_id: n for phone, n in found
                if phone is not None and phone.disabled_by is None}

    @callback
    def _tell_of_missing(self, missing: int) -> None:
        """A phone that is gone, or disabled, is not heard of any more, and nothing
        else says why the car takes no notice of it."""
        if missing == self._missing:
            return
        self._missing, notice = missing, f"geely_proximity_phone_{self._vin}"
        if not missing:
            persistent_notification.async_dismiss(self._hass, notice)
            return
        _LOGGER.warning("Proximity Lock: Home Assistant does not have a phone that was chosen for it")
        persistent_notification.async_create(
            self._hass, "Home Assistant does not have a phone any more that was chosen for "
            f"Proximity Lock, or it is disabled. {self._car_name} does not open as that phone "
            "comes near, and is not locked as the phone leaves. Choose it again, or the one "
            "in its place, under Settings > Devices & services > Geely Connect > Configure: "
            "saved there without a phone, Proximity Lock is gone with its settings.",
            title="Geely: a phone is missing", notification_id=notice)

    # ------------------------------------------------------- on and off ---

    @callback
    def _start(self) -> None:
        """Switched on, or set anew: work, if it is the hour for it."""
        self._stop()
        self._attr_is_on = True
        self._told_no_more("off")
        registry = er.async_get(self._hass)
        for domain, unique_id in SETTINGS:
            entity_id = registry.async_get_entity_id(domain, DOMAIN, f"geely_{self._vin}_{unique_id}")
            entity = registry.async_get(entity_id) if entity_id else None
            if entity is not None and entity.disabled_by is not None:
                # What it was set to is not known, and the rest cannot tell.
                self._tell(f"Proximity Lock is on, but it does not work while one of its settings is "
                           f"disabled: {entity_id}. {self._car_name} is not locked as you leave it.",
                           "off")
                self._tell_of_missing(0)
                return
        self._wait_for_its_hours()
        if self._settings.works_at(dt_util.now().time()):
            self._begin()

    @callback
    def _wait_for_its_hours(self) -> None:
        for end in self._hours:
            end()
        begins, ends = self._settings.hours.values()
        self._hours = [async_track_time_change(
            self._hass, self._an_hour_came, hour=at.hour, minute=at.minute, second=at.second)
            for at in (begins, ends)] if begins != ends else []

    @callback
    def _an_hour_came(self, now: datetime) -> None:
        if self._settings.works_at(now.time()):
            if not self._ends:
                self._begin()
        elif self._ends:
            self._rest()
            self._tell_of_missing(0)
            for who, (want, cancel) in list(self._due.items()):
                if want == UNLOCK:
                    cancel()
                    del self._due[who]
            stand = self._logic.stand
            if self._logic.locks and stand is not None and stand.unlocked_since is not None:
                self._tell(f"The hours of Proximity Lock are over, and {self._car_name} is "
                           "unlocked. From now on it is not locked as you leave it.")
        self.async_write_ha_state()

    @callback
    def _rest(self) -> None:
        """Hear and compare nothing any more. A lock that is due again is still
        seen to: the car would stay open over an hour that came."""
        for end in self._ends:
            end()
        self._ends = []

    @callback
    def _begin(self) -> None:
        """Start from where the car and the phones are now, and listen."""
        logic = self._logic = Proximity(self._settings.radius, *MODES[self._settings.mode])
        now = self._ticked = dt_util.utcnow()
        self._phones = self._find_phones()
        self._tell_of_missing(len(self._chosen) - len(self._phones))
        self._sensors = bluetooth_sensors(self._hass, list(self._phones)) if self._bluetooth else {}
        self._car_was_read()
        for who in self._phones:
            fix = phone_fix(self._hass.states.get(who))
            if fix is not None:
                logic.report(who, fix, now)
        for sensor in self._sensors:
            self._hear_link(sensor, self._hass.states.get(sensor))
        self._ends = [
            async_track_state_change_event(self._hass, list(self._phones), self._phone_reported),
            self._coordinator.async_add_listener(self._car_was_read),
            async_track_time_interval(self._hass, self._tick, timedelta(seconds=_TICK_S))]
        if self._sensors:
            self._ends.append(async_track_state_change_event(
                self._hass, list(self._sensors), self._link_changed))

    @callback
    def _stop(self) -> None:
        self._rest()
        self._logic = None
        for end in (*self._hours, *(cancel for _, cancel in self._due.values()), self._after):
            end()
        self._hours, self._due, self._after = [], {}, lambda: None

    @callback
    def _start_again(self) -> None:
        """Another radius, other hours, a clock put back, or a phone that has another
        id, is gone or there again: nothing is known by them yet. As Home Assistant
        starts, each setting comes by here as well. But a car that was unlocked for
        nobody is still looked at: in Unlock only nothing else would lock it
        again."""
        if self._attr_is_on:
            self._start()
            if self._logic is not None and self._opened is not None:
                self._check(self._logic, UNLOCK, min(self._opened, dt_util.utcnow()), 1)
            self.async_write_ha_state()

    # ------------------------------------------------- what it hears of ---

    @callback
    def _car_was_read(self) -> None:
        """A poll ended. One that failed brings the last reading again, and one
        from before the clock was put back is from a time to come."""
        at = getattr(self._coordinator, "geely_last_successful_contact", None)
        car = self._logic.car
        if at is not None and at <= dt_util.utcnow() and (car is None or at > car.at):
            self._take(read_car(self._coordinator.data or {}, at))

    @callback
    def _take(self, car: Car) -> None:
        logic = self._logic
        logic.home = None if self._settings.at_home else self._home()
        logic.read(car)
        if self._opened is not None and self._came(logic, self._opened):
            self._opened = None
        if not logic.unheard_of(car.at):
            self._told_no_more("road")
        if car.locked or logic.stand is None:
            self._told_no_more("open")
        for who in logic.phones:
            self._see_to(who)

    def _home(self) -> tuple[float, float, float]:
        """Home Assistant's home zone. Nobody wants the car in front of the house
        to open because a phone in it seems to come nearer."""
        zone, config = self._hass.states.get("zone.home"), self._hass.config
        at = zone.attributes if zone is not None else {}
        return (at.get(ATTR_LATITUDE, config.latitude), at.get(ATTR_LONGITUDE, config.longitude),
                at.get("radius", 100))

    @callback
    def _phone_reported(self, event) -> None:
        who, fix = event.data["entity_id"], phone_fix(event.data["new_state"])
        if fix is None:
            return
        logic = self._logic
        logic.report(who, fix, dt_util.utcnow())
        self._see_to(who)
        if logic.phones[who].back == 1:
            # Near for the first time since it was away: one word more from it.
            self._hass.async_create_task(self._ask(who))
        self._ways.heard(self._phones[who], logic.phones[who], logic.place, logic.radius)
        self.async_write_ha_state()

    @callback
    def _link_changed(self, event) -> None:
        self._hear_link(event.data["entity_id"], event.data["new_state"])
        self.async_write_ha_state()

    @callback
    def _hear_link(self, sensor: str, state: State | None) -> None:
        """Whether the phone is connected to the car. With its Bluetooth off, or
        the car not among its devices, that is not known."""
        known = self._bluetooth & bluetooth_names(state, "paired_devices")
        linked = bool(known & bluetooth_names(state, "connected_paired_devices")) if known else None
        self._logic.link(self._sensors[sensor], linked, dt_util.utcnow())

    @callback
    def _tick(self, now: datetime) -> None:
        was, self._ticked = self._ticked, now
        put_back = (was - now).total_seconds() > _PUT_BACK_S
        if put_back:
            self._wait_for_its_hours()           # the next was one of tomorrow's
        if not self._settings.works_at(dt_util.now().time()):
            # The hour it ends at was left out, as the clocks went forward.
            self._an_hour_came(dt_util.now())
            return
        if put_back or self._find_phones() != self._phones:
            # Until the clock is there again no reading would count as a new
            # one, and an open car would stay open. A phone has another id, or
            # is gone, or is there again.
            self._start_again()
            return
        logic, stand = self._logic, self._logic.stand
        for who in logic.asks(now):
            self._hass.async_create_task(self._ask(who))
        for who in logic.phones:
            self._see_to(who)
        if self._told is None and logic.locks:
            self._tell_of_trouble(logic, now)
        if self._busy.locked():
            return
        if stand is not None and stand.asked_at is None and self._is_to_be_found(stand, now):
            self._hass.async_create_task(self._find_it(logic, stand))
        elif logic.due(now):
            self._hass.async_create_task(self._look_again(logic))
        elif logic.locks and logic.nobody_at_it(now):
            self._hass.async_create_task(self._stands_unlocked(logic))

    @callback
    def _tell_of_trouble(self, logic: Proximity, now: datetime) -> None:
        """What keeps the car open, or its owner from knowing, for so long that
        it is more than a stop."""
        stand, car = logic.stand, logic.car
        if logic.unheard_of(now):
            self._tell(f"{self._car_name} was on the road when it was last heard of, more than half "
                       "an hour ago. If it is parked where it has no reception, nobody can tell "
                       "whether it is locked, and Proximity Lock cannot lock it.", "road")
        elif stand is None or stand.unlocked_since is None:
            return
        elif (car.open or car.on) and (now - stand.unlocked_since).total_seconds() >= _TELL_OPEN_S:
            self._tell(f"{self._car_name} has been unlocked for half an hour: {self._why(car)}.")
        elif logic.no_answer() and (now - car.at).total_seconds() >= _TELL_UNREAD_S:
            self._tell(f"{self._car_name} was unlocked when it was last read, a quarter of an hour ago. "
                       "Geely's server has not answered since, and Proximity Lock cannot lock it.")

    @staticmethod
    def _why(car: Car) -> str:
        return (f"{' and '.join(car.open)} stood open" if car.open else "it is still switched on")

    # ------------------------------------------------- what it asks for ---

    @callback
    def _is_to_be_found(self, stand: Stand, now: datetime) -> bool:
        of, at, tries = self._find
        return of is not stand or (tries < _FINDS and now >= at)

    async def _find_it(self, logic: Proximity, stand: Stand) -> None:
        """Ask the car where it stands, unless the poll has just done so. The
        server has its place only from when it was last asked for."""
        async with self._busy:
            if self._logic is not logic or logic.stand is not stand:
                return
            now, ago = dt_util.utcnow(), self._api.position_asked_ago()
            asked_at = now - timedelta(seconds=ago) if ago is not None else None
            if asked_at is not None and asked_at >= (
                    stand.used_at or stand.since) - timedelta(seconds=5):
                stand.asked_at = asked_at
                return
            tries = self._find[2] + 1 if self._find[0] is stand else 1
            self._find = (stand, now + timedelta(seconds=_NO_ANSWER_S), tries)
            try:
                await self._hass.async_add_executor_job(self._api.request_position_refresh)
            except Exception as e:  # noqa: BLE001 - nothing is unlocked without it
                _LOGGER.debug("Proximity Lock could not ask the car where it stands: %s",
                              self._api.without_secrets(e))
            else:
                stand.asked_at = dt_util.utcnow()
                self._find = (None, None, 0)

    async def _look_again(self, logic: Proximity) -> None:
        async with self._busy:
            if self._logic is logic:
                await self._look(logic)

    async def _ask(self, who: str) -> None:
        """Ask a phone where it is, with the command of Home Assistant's app. An
        iPhone answers when it can; Android asks for the app's "Single accurate
        location" to be on, and for this priority to be heard while it sleeps."""
        registry = er.async_get(self._hass)
        entity = registry.async_get(who)
        phone = dr.async_get(self._hass).async_get(entity.device_id) if entity is not None else None
        if phone is None:
            return
        # As the action named after the phone. The phone's own notify entity has
        # no room for the priority; it is asked where that action is not there.
        service, message = slugify(f"mobile_app_{phone.name}"), "request_location_update"
        try:
            if self._hass.services.has_service("notify", service):
                await self._hass.services.async_call("notify", service, {
                    "message": message, "data": {"priority": "high", "ttl": 0}}, blocking=True)
                return
            for e in er.async_entries_for_device(registry, entity.device_id):
                if e.domain == "notify" and e.platform == "mobile_app":
                    await self._hass.services.async_call("notify", "send_message", {
                        "entity_id": e.entity_id, "message": message}, blocking=True)
        except Exception as e:  # noqa: BLE001 - its next report comes without it
            _LOGGER.debug("Proximity Lock could not ask a phone where it is: %s", type(e).__name__)

    async def _look(self, logic: Proximity) -> bool:
        """Read the car now, unless that was done a moment ago. Without an answer
        it is noted when, so as not to try every few seconds until there is one."""
        if logic.car is not None and 0 <= (dt_util.utcnow() - logic.car.at).total_seconds() < 5:
            return True
        data = None
        try:
            answer = await self._hass.async_add_executor_job(self._api.vehicle_status)
            data = answer["data"] if answer.get("code") in SUCCESS_CODES else None
        except Exception as e:  # noqa: BLE001 - nothing is sent without a reading
            _LOGGER.log(logging.DEBUG if logic.no_answer() else logging.WARNING,
                        "Proximity Lock could not read the car: %s", self._api.without_secrets(e))
        if self._logic is not logic:
            return False
        if not isinstance(data, dict) or not data.get("vehicleStatus"):
            logic.tried_at = dt_util.utcnow()
            return False
        stood = logic.stand is not None
        self._take(read_car(data, dt_util.utcnow()))
        if stood and logic.stand is None:
            # The polls quicken with a car on the road, and see it park.
            self._hass.async_create_task(self._coordinator.async_request_refresh())
        return True

    # ------------------------------------------------------ what it does ---

    @callback
    def _see_to(self, who: str) -> None:
        """Start on what a phone asks for, and drop what it asks for no more."""
        want, due = self._logic.wish(who, dt_util.utcnow()), self._due.get(who)
        if want == UNLOCK and not self._ends:
            want = None                          # the hour is over
        if due is not None:
            if due[0] == want:
                return                           # at work, or again at its own time
            due[1]()
            del self._due[who]
        if want is not None:
            self._try(who, want, 0)

    @callback
    def _try(self, who: str, want: str, tried: int) -> None:
        mine = self._due[who] = (want, lambda: None)
        self._hass.async_create_task(self._act(who, want, tried, mine))

    async def _act(self, who: str, want: str, tried: int, mine: tuple) -> None:
        """Read the car, and do what a phone asks for if that is still so."""
        async with self._busy:
            if self._due.get(who) is not mine:
                return                           # it asks for something else by now
            logic = self._logic
            again = await self._do(logic, who, want, tried, mine)
            if self._due.get(who) is not mine:
                return
            del self._due[who]
            if not again:
                return
            if tried == len(_AGAIN_S[want]):
                logic.settle(who, want)
                return

            @callback
            def try_again(_now: datetime) -> None:
                self._try(who, want, tried + 1)
            self._due[who] = (want, async_call_later(self._hass, _AGAIN_S[want][tried], try_again))

    async def _do(self, logic: Proximity, who: str, want: str, tried: int, mine: tuple) -> bool:
        """Whether it has to be tried again."""
        why = "Geely's server did not say how it stands"
        if await self._look(logic):
            if logic.stand is None:
                self._note(logic, who, want, "the car is on its way")
                return False
            if self._due.get(who) is not mine:
                return False                     # not where it stands now, or not at this hour
            do = logic.decide(who, dt_util.utcnow())
            if do is None and not logic.car.on:
                self._note(logic, who, want, "nothing to do")
                self.async_write_ha_state()
                return False
            if do is None or do == LOCK and logic.car.open:
                why = self._why(logic.car)
            else:
                try:
                    await self._send(logic, do)
                except HomeAssistantError as e:
                    why = self._api.without_secrets(e)
                else:
                    self._note(logic, who, want, "sent")
                    logic.settle(who, do)
                    self.async_write_ha_state()
                    return False
        if self._logic is not logic:
            return False                         # switched off, or set anew
        self._note(logic, who, want, why)
        if want == LOCK and tried >= _TELL_AFTER:
            self._tell(f"Your phone has left {self._car_name}, and Proximity Lock could "
                       f"not lock it: {why}.")
        return True

    async def _send(self, logic: Proximity, what: str, checks: int = 0) -> None:
        """Through the car's own lock entity, which shows it and polls after.
        Then the car is looked at once more: the server's yes is not its own,
        and no answer from it is no no."""
        registry = er.async_get(self._hass)
        entity_id = registry.async_get_entity_id("lock", DOMAIN, f"geely_{self._vin}_lock")
        entity = registry.async_get(entity_id) if entity_id else None
        if entity is None or entity.disabled_by is not None:
            raise HomeAssistantError("the car's Doors entity is missing or disabled")
        if not self._can_be_sent_to(entity_id):
            # After some polls that failed it is unavailable until the next one,
            # and Home Assistant leaves it out of a command without a word.
            await self._coordinator.async_refresh()
            if not self._can_be_sent_to(entity_id):
                raise HomeAssistantError("the car's Doors entity is unavailable")
        if what == UNLOCK:
            self._check(logic, what, dt_util.utcnow(), checks)
        await self._hass.services.async_call(
            "lock", what, {"entity_id": entity_id}, blocking=True)
        now = dt_util.utcnow()
        self._last = {"last_action": f"{what}ed", "last_action_at": now.isoformat()}
        _LOGGER.info("Proximity Lock: %s sent", what)
        if self._logic is not logic:
            return                               # switched off meanwhile
        logic.car = logic.car._replace(locked=what == LOCK)
        if what == LOCK:
            if logic.stand is not None:
                logic.stand.unlocked_since = None
            self._check(logic, what, now, checks)

    def _can_be_sent_to(self, entity_id: str) -> bool:
        state = self._hass.states.get(entity_id)
        return state is not None and state.state != STATE_UNAVAILABLE

    @callback
    def _check(self, logic: Proximity, what: str, sent: datetime, checks: int) -> None:
        """Look at the car again, so long after a command."""
        self._after()
        self._opened = sent if what == UNLOCK else None

        async def then(_now: datetime) -> None:
            async with self._busy:
                if self._logic is not logic:
                    return
                if logic.no_answer(dt_util.utcnow()) or not await self._look(logic):
                    if self._logic is logic:
                        self._after = async_call_later(self._hass, _NO_ANSWER_S, then)
                    return
                if what == LOCK:
                    await self._did_it_lock(logic, sent, checks)
                else:
                    await self._did_nobody_come(logic, sent, checks)
        waited = (dt_util.utcnow() - sent).total_seconds()
        self._after = async_call_later(
            self._hass, max(_TICK_S, _CHECK_S[what][min(checks, len(_CHECK_S[what]) - 1)] - waited), then)

    async def _did_it_lock(self, logic: Proximity, sent: datetime, checks: int) -> None:
        """A car that took the command and is open all the same gets it once
        more, and then its owner is told. One that was locked since, and is
        open, was opened by somebody."""
        stand = logic.stand
        if logic.car.locked is not False or logic.car.on or stand is None or (
                stand.locked_at is not None and stand.locked_at >= sent):
            return
        if not checks:
            with contextlib.suppress(HomeAssistantError):
                await self._send(logic, LOCK, 1)
                return
        self._tell(f"Proximity Lock sent {self._car_name} the command to lock, and it "
                   "still reads unlocked.")

    @staticmethod
    def _came(logic: Proximity, since: datetime) -> bool:
        """Whether somebody was at the car after that, or has driven it."""
        stand = logic.stand
        return stand is None or (stand.touched_at is not None and stand.touched_at >= since) or (
            logic.driven and stand.since > since)

    async def _did_nobody_come(self, logic: Proximity, sent: datetime, checks: int) -> None:
        """A phone came near and the car opened for it, and nobody was at it
        since. Some cars lock again of themselves; this is for the others. One
        that has driven since, or that a phone is connected to, which takes an
        open door, had somebody come to it."""
        self._opened = None
        if logic.car.locked is not False or logic.linked(logic.car.at) or self._came(logic, sent):
            return
        if not checks and logic.may_be_at_it(sent):
            self._check(logic, UNLOCK, sent, 1)
            return
        try:
            await self._send(logic, LOCK)
        except HomeAssistantError as e:
            self._tell(f"{self._car_name} unlocked as your phone came near, nobody opened "
                       f"it, and it could not be locked again: {self._api.without_secrets(e)}.")

    async def _stands_unlocked(self, logic: Proximity) -> None:
        """Nobody was at the car for ten minutes, and no phone was seen to leave:
        indoors beside the car one can still be within the radius."""
        async with self._busy:
            now = dt_util.utcnow()
            if self._logic is not logic or not await self._look(logic) or not logic.nobody_at_it(now):
                return
            stand = logic.stand
            try:
                await self._send(logic, LOCK)
            except HomeAssistantError as e:
                stand.touched_at = now           # to be tried again
                self._tell(f"{self._car_name} has been standing unlocked for ten minutes, "
                           f"and Proximity Lock could not lock it: {self._api.without_secrets(e)}.")
            stand.tries += 1
            self.async_write_ha_state()

    @callback
    def _told_no_more(self, of: str) -> None:
        """What the owner was told is over."""
        if self._told is not None and self._told[0] == of:
            self._told = None
            persistent_notification.async_dismiss(self._hass, f"geely_proximity_{self._vin}")

    @callback
    def _tell(self, what: str, of: str = "open") -> None:
        if (of, what) == self._told:
            return                               # its owner may have put it away
        self._told = (of, what)
        _LOGGER.warning("Proximity Lock: the car may not be locked")
        persistent_notification.async_create(
            self._hass, what, title="Geely: the car may not be locked",
            notification_id=f"geely_proximity_{self._vin}")
