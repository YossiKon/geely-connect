"""Proximity Lock: the car unlocks as a chosen phone comes near, and locks as it
leaves (proximity.py, proximity_logic.py).

Home Assistant and its clock are stand-ins here, so that a day takes a moment:
what is due runs when the clock gets there. The car is a status answer like the
real ones, which has its place from when it was last asked for, and the lock's
service changes it.
"""
import asyncio
import copy
import json
import logging
import os
import sys
import types
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone

from conftest import have_homeassistant, load
from run import skip

PHONE, OTHER = "device_tracker.phone", "device_tracker.other"
LINK = "sensor.phone_bluetooth_connection"
LAT, LON = 32.0, 34.0
METRE = 1 / 110_885                              # of latitude there, in degrees
AWAY, NEAR = "away", "near"


def _at(metres, accuracy=8, speed=1, **more):
    """A phone so many metres north of where the car stands at first, walking."""
    return {"latitude": LAT + metres * METRE, "longitude": LON, "gps_accuracy": accuracy, "speed": speed, **more}


def _status(metres=0, locked=True, km=1000, **basic):
    """The car, so many metres north of there."""
    opened = {f: "1" for f in basic.pop("open", ())}
    climate = {"preClimateActive": basic.pop("climate", False)}
    position = {"latitude": str((LAT + metres * METRE) * 3.6e6), "longitude": str(LON * 3.6e6),
                "posCanBeTrusted": "true", "marsCoordinates": "false", **basic.pop("position", {})}
    return {"vehicleStatus": {
        "updateTime": basic.pop("heard", None),
        "basicVehicleStatus": {"speed": "0.0", "speedValidity": "false", "engineStatus": "engine_off",
                               "usageMode": "0", "position": position, **basic},
        "additionalVehicleStatus": {
            "climateStatus": climate, "runningStatus": {"tripMeter1": f"{km:.1f}"},
            "drivingSafetyStatus": {"centralLockingStatus": {True: "1", False: "0", None: None}[locked], **opened},
            "maintenanceStatus": {"odometer": f"{int(km)}.000"}}}}


def _tracker(entity_id, id=None):
    """A phone in the entity registry."""
    return types.SimpleNamespace(platform="mobile_app", entity_id=entity_id, id=id or f"id of {entity_id}",
                                 device_id=entity_id, disabled_by=None)


ROAD = {"speed": "50.0", "speedValidity": "true", "engineStatus": "engine_running", "usageMode": "13", "locked": False}


class _World:
    """A house with one car: its clock, its phones and what was sent."""

    def __init__(self, **car):
        self.p, self.g = load("proximity"), load("proximity_logic")
        self.s = load("proximity_settings")
        self.now = datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc)
        self.car = _status(**car)
        self.timers, self.sent, self.asked, self.looks, self.notices = [], [], [], 0, {}
        self.listener = self.reported = self.linked = None
        self.hours, self.places, self.fails, self.deaf = [], {}, [], 0
        self.down = False
        # What the server says of the car's place is some centimetres off after
        # each time the car was asked for it, and what it was before until then.
        self.wakes, self.stale, self.refuses, self.woken_at = 0, None, 0, None
        self.lock = types.SimpleNamespace(entity_id="lock.car", disabled_by=None)
        self.disabled = None
        self.trackers = {who: _tracker(who) for who in (PHONE, OTHER)}
        self.on_device = {}
        self.services = True
        self.coordinator = types.SimpleNamespace(
            data=self.told(), geely_last_successful_contact=self.now, refreshes=0,
            async_add_listener=self._listen, async_request_refresh=self._refresh,
            async_refresh=self._refresh_now, config_entry=types.SimpleNamespace(options={}))
        self.lock_state = "locked"               # of the Doors entity
        self.bundle = {"api": types.SimpleNamespace(
            vehicle_status=self._answer, without_secrets=str, request_position_refresh=self._wake,
            position_asked_ago=lambda: None if self.woken_at is None else (self.now - self.woken_at).total_seconds()),
            "coordinator": self.coordinator, "vin": "V", "device_name": "Car"}
        self.home = None                         # its home zone: how far away
        self.hass = types.SimpleNamespace(
            states=types.SimpleNamespace(get=self._state),
            config=types.SimpleNamespace(latitude=LAT + 9000 * METRE, longitude=LON),
            services=types.SimpleNamespace(
                async_call=self._call, has_service=lambda d, s: self.services and s.startswith("mobile_app_")),
            async_create_task=self._task, async_add_executor_job=self._job)
        self.tasks = []

    # --------------------------------------------------- Geely's server ---
    def told(self):
        """The status as the server has it."""
        said = copy.deepcopy(self.car)
        at = said.get("vehicleStatus", {}).get("basicVehicleStatus", {}).get("position")
        if at and at["latitude"]:
            at["latitude"] = str(float(self.stale if self.stale is not None else at["latitude"]) + self.wakes)
        return said

    def _answer(self):
        self.looks += 1
        if self.down:
            raise TimeoutError("timed out")
        said = self.told()
        return said if "code" in said else {"code": 1000, "data": said}

    def _wake(self):
        if self.refuses:
            self.refuses -= 1
            raise TimeoutError("busy")
        self.wakes, self.stale, self.woken_at = self.wakes + 1, None, self.now

    # ------------------------------------------------ Home Assistant ---
    def _task(self, coro):
        self.tasks.append(asyncio.ensure_future(coro))

    async def _job(self, fn):
        return fn()

    def _listen(self, cb):
        self.listener = cb
        return lambda: setattr(self, "listener", None)

    async def _refresh(self):
        self.coordinator.refreshes += 1

    async def _refresh_now(self):
        self.lock_state = self.after_a_poll
        await self.poll_now()

    after_a_poll = "locked"

    def _state(self, who):
        if who == "lock.car":
            return self.lock_state and types.SimpleNamespace(state=self.lock_state, attributes={})
        if who == "zone.home":
            return self.home and types.SimpleNamespace(state="0", attributes=self.home)
        at = self.places.get(who)
        return None if at is None else types.SimpleNamespace(attributes=at, state="not_home")

    async def _call(self, domain, service, data, blocking):
        from homeassistant.exceptions import HomeAssistantError
        if domain == "notify":
            self.asked.append((service, data))
            return
        self.sent.append(service)
        if self.fails:
            raise HomeAssistantError(self.fails.pop(0))
        if self.deaf:
            self.deaf -= 1
            return
        self.safety["centralLockingStatus"] = "1" if service == "lock" else "0"

    @property
    def safety(self):
        return self.car["vehicleStatus"]["additionalVehicleStatus"]["drivingSafetyStatus"]

    def _timer(self, seconds, fn, every=None):
        entry = [self.now + timedelta(seconds=seconds), fn, every]
        self.timers.append(entry)
        return lambda: entry in self.timers and self.timers.remove(entry)

    def _hour(self, hass, fn, hour, minute, second):
        entry = (time(hour, minute, second), fn)
        self.hours.append(entry)
        return lambda: self.hours.remove(entry)

    def _watch(self, hass, entities, cb):
        which = "linked" if entities == [LINK] else "reported"
        if which == "reported":
            self.watched = entities
        setattr(self, which, cb)
        return lambda: setattr(self, which, None)

    def _entity(self, entity_id):
        if entity_id == "lock.car":
            return self.lock
        if entity_id.startswith("ours."):
            return types.SimpleNamespace(disabled_by="user" if entity_id == self.disabled else None)
        return next((t for t in self.trackers.values() if entity_id in (t.entity_id, t.id)), None)

    def _entity_id(self, domain, platform, unique_id):
        assert platform == "geely_connect"
        if domain == "lock":
            return "lock.car" if self.lock and unique_id == "geely_V_lock" else None
        return f"ours.{unique_id}" if domain != "time" else None

    @contextmanager
    def patched(self):
        registry = types.SimpleNamespace(async_get=self._entity, async_get_entity_id=self._entity_id)
        devices = types.SimpleNamespace(
            async_get=lambda i: None if i is None else types.SimpleNamespace(name=f"My {i.split('.')[-1]}"))
        fake = dict(
            async_call_later=lambda hass, s, fn: self._timer(s, fn),
            async_track_time_interval=lambda hass, fn, every: self._timer(every.total_seconds(), fn, every),
            async_track_time_change=self._hour, async_track_state_change_event=self._watch,
            dt_util=types.SimpleNamespace(utcnow=lambda: self.now, now=lambda: self.now,
                                          parse_datetime=lambda s: datetime.fromisoformat(s) if s[:1].isdigit() else None),
            er=types.SimpleNamespace(async_get=lambda hass: registry,
                                     async_entries_for_device=lambda reg, device: self.on_device.get(device, [])),
            dr=types.SimpleNamespace(async_get=lambda hass: devices),
            persistent_notification=types.SimpleNamespace(
                async_create=lambda hass, text, title, notification_id: self.notices.update({notification_id: text}),
                async_dismiss=lambda hass, i: self.notices.pop(i, None)))
        old = {k: getattr(self.p, k) for k in fake}
        for k, v in fake.items():
            setattr(self.p, k, v)
        try:
            yield
        finally:
            for k, v in old.items():
                setattr(self.p, k, v)

    # ------------------------------------------------------- the day ---
    @property
    def notice(self):
        return self.notices.get("geely_proximity_V", "")

    async def settle(self):
        for _ in range(30):
            await asyncio.sleep(0)
        for t in self.tasks:
            assert t.done(), "a task hangs"
            t.result()
        self.tasks.clear()

    async def wait(self, seconds):
        until = self.now + timedelta(seconds=seconds)
        while True:
            due = min((t for t in self.timers if t[0] <= until), key=lambda t: t[0], default=None)
            if due is None:
                break
            self.now = max(self.now, due[0])
            if due[2] is None:
                self.timers.remove(due)
            else:
                due[0] += due[2]
            got = due[1](self.now)
            if asyncio.iscoroutine(got):
                await got
            await self.settle()
        self.now = until

    async def phone(self, metres, who=PHONE, after=None, **more):
        """The phone reports from there, `after` seconds later; if it is not
        said, after five, or as many as a quick walk there takes, or a ride."""
        if after is None:
            was = self.places.get(who, {}).get("latitude")
            gone = abs(was - LAT - metres * METRE) / METRE if was and metres is not None else 0
            after = max(5, gone / 4) if gone < 300 else 40
        await self.wait(after)
        self.places[who] = _at(metres, **more) if metres is not None else more
        if self.reported is not None and who in self.watched:
            self.reported(types.SimpleNamespace(data={"entity_id": who, "new_state": self._state(who)}))
        await self.settle()

    async def bluetooth(self, connected, paired=("11:22:33:44:55:66 (My car)", "11:22:33:44:55:67 (Watch)"), after=1):
        """The phone says what it is connected to by Bluetooth."""
        await self.wait(after)
        up = [d for d in paired if "Watch" in d or connected]
        self.places[LINK] = {"paired_devices": list(paired), "connected_paired_devices": up}
        if self.linked is not None:
            self.linked(types.SimpleNamespace(data={"entity_id": LINK, "new_state": self._state(LINK)}))
        await self.settle()

    def is_now(self, **car):
        """The car is like this from now on, for whoever reads it. Where it is
        the server hears only as it is asked for."""
        if self.stale is None and car.get("metres", 0) != 0:
            self.stale = self.car["vehicleStatus"]["basicVehicleStatus"]["position"]["latitude"]
        self.car.clear()
        self.car.update(_status(**car))

    async def poll(self, **car):
        """The coordinator read the car, a second later. It has asked for its
        place while it was on the road, and once it was parked."""
        await self.wait(1)
        if car:
            self.is_now(**car)
        await self.poll_now(car.get("metres"))
        await self.settle()

    async def poll_now(self, woken=None):
        self.coordinator.data, self.coordinator.geely_last_successful_contact = self.told(), self.now
        if woken:
            self._wake()
        if self.listener is not None:
            self.listener()

    def switch(self, phones=(PHONE,), last=None, bluetooth=()):
        if "proximity" not in self.bundle:
            self.s.proximity_settings(self.bundle).radius = 30      # by which the days here go
        e = self.p.GeelyProximityLock(self.hass, self.bundle, list(phones), list(bluetooth))
        e.async_write_ha_state = lambda: None

        async def last_state():
            return last
        e.async_get_last_state = last_state
        self.settings = self.s.proximity_settings(self.bundle)
        self.settings.report = e._report
        return e


def _day(fn):
    """A test as a day in a world of its own."""
    def test():
        if not have_homeassistant():
            skip("homeassistant not installed")
        w = _World()

        async def run():
            with w.patched():
                await fn(w, w.switch())
        asyncio.run(run())
    test.__name__, test.__doc__ = fn.__name__, fn.__doc__
    return test


async def _on(w, e, metres=200, **more):
    """Switched on, with the phone there, and the car asked where it stands."""
    w.places[PHONE] = _at(metres, **more)
    await e.async_turn_on()
    e._logic.phones[PHONE].stay.since -= timedelta(hours=1)      # it lies there
    await w.wait(20)
    assert w.settings.report()["car_found"] is True


async def _on_and_away(w, e):
    """Switched on with the phone at home, two hundred metres off."""
    await _on(w, e)
    await _go_away(w)


def _put_back(w, **by):
    """The clock is, and what is due stays as far off as it was."""
    w.now -= timedelta(**by)
    for timer in w.timers:
        timer[0] -= timedelta(**by)


async def _go_away(w, who=PHONE):
    for metres in (201, 199):
        await w.phone(metres, who)


async def _come(w, who=PHONE):
    for metres in (90, 25, 12):
        await w.phone(metres, who)


async def _leave(w, who=PHONE):
    for metres in (60, 70):
        await w.phone(metres, who)


def _phones(e):
    return e.extra_state_attributes["phones"]


# ---------------------------------------------------------- off and on ---

@_day
async def test_while_it_is_off_nothing_is_listened_to(w, e):
    """Off is how it begins: no phone is watched or asked, and the car is not
    read or woken, whatever comes near it."""
    await e.async_added_to_hass()
    assert e.is_on is False and e.extra_state_attributes == {"working": False}
    assert e.name == "Proximity Lock (beta)" and e.suggested_object_id == "Proximity Lock"
    await _on_and_away(w, e)
    await e.async_turn_off()
    w.looks = w.wakes = 0
    assert (w.reported, w.listener, w.timers, w.hours) == (None, None, [], [])
    await _come(w)
    await w.wait(86400)
    assert (e.is_on, w.sent, w.asked, w.looks, w.wakes) == (False, [], [], 0, 0)


@_day
async def test_it_unlocks_as_the_phone_comes_and_locks_as_it_goes(w, e):
    await _on_and_away(w, e)
    await _come(w)
    assert w.sent == ["unlock"], "one that is near by two reports, and once"
    assert _phones(e) == {PHONE: NEAR} and e.extra_state_attributes["last_action"] == "unlocked"
    for metres in (5, 1, 0):
        await w.phone(metres)
    await w.poll(locked=False, open=("doorOpenStatusDriver",))
    await w.poll(locked=False)
    await w.phone(20)
    looks = w.looks
    await w.phone(60)
    assert w.sent == ["unlock"], "one report from there can be off"
    await w.phone(70)
    assert w.sent == ["unlock", "lock"] and w.looks == looks + 1
    assert _phones(e) == {PHONE: AWAY}
    await w.wait(200)                            # and it did lock
    assert w.sent == ["unlock", "lock"] and w.notices == {} and w.wakes == 1
    assert [(t["asked_for"], t["came_of_it"]) for t in w.settings.report()["trail"]] == [
        ("unlock", "sent"), ("lock", "sent")]


@_day
async def test_where_it_starts_from_asks_for_nothing(w, e):
    """Switched on, or Home Assistant started, with the phone away from an open
    car or beside a locked one."""
    await _on(w, e, 5)
    await w.phone(6)
    await e.async_turn_off()
    await w.poll(locked=False)
    await _on(w, e, 300)
    await w.phone(310)
    assert w.sent == []


def test_it_is_on_after_a_restart_if_it_was():
    if not have_homeassistant():
        skip("homeassistant not installed")
    for state, on in (("on", True), ("off", False), ("unavailable", False), (None, False)):
        w = _World()
        last = None if state is None else types.SimpleNamespace(state=state, attributes={})

        async def run(w=w, last=last, state=state, on=on):
            with w.patched():
                e = w.switch(last=last)
                await e.async_added_to_hass()
                assert e.is_on is on and (w.reported is not None) is on, state
                await e.async_will_remove_from_hass()
                assert w.reported is None and w.timers == []
        asyncio.run(run())


def test_a_car_unlocked_just_before_a_restart_is_not_forgotten():
    """Nobody came, and in Unlock only nothing else would lock it again. Each of
    its settings has it start anew, if it is what it was again after the switch."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    for minutes, action, sent, settings in ((3, "unlocked", ["lock"], 0), (3, "unlocked", ["lock"], 5),
                                            (3, "locked", [], 5), (15, "unlocked", [], 5)):
        w = _World(locked=False)
        at = (w.now - timedelta(minutes=minutes)).isoformat()
        last = types.SimpleNamespace(state="on", attributes={"last_action": action, "last_action_at": at, "working": True})

        async def run(w=w, last=last, action=action, sent=sent, minutes=minutes, settings=settings):
            with w.patched():
                e = w.switch(last=last)
                w.settings.mode = "Unlock only"
                await e.async_added_to_hass()
                assert e.extra_state_attributes["last_action"] == action
                for _ in range(settings):
                    w.settings.changed()
                await w.wait(400)
                assert w.sent == [], "ten minutes since it was unlocked"
                await w.wait(30)
                assert w.sent == sent, (minutes, action)
        asyncio.run(run())


# ------------------------------------------------------------ the phone ---

@_day
async def test_a_phone_that_lies_still_does_not_open_the_car(w, e):
    """Indoors it is tens of metres off now and then: near reports that are not
    two in a row, and from a phone that has been far lately, are no walk."""
    await _on_and_away(w, e)
    for metres, accuracy in ((20, 8), (75, 8), (28, 8), (45, 30), (20, 8), (60, 40), (22, 8)):
        await w.phone(metres, accuracy=accuracy)
    assert w.sent == []
    await w.phone(20)
    assert w.sent == ["unlock"], "it was far only a minute ago"
    await w.poll(locked=True)
    for metres in (55, 58, 20, 10, 60, 62, 25, 15):      # never far enough to come back
        await w.phone(metres)
    assert w.sent == ["unlock"]
    await _go_away(w)
    await w.phone(60, after=200)
    await w.phone(20, after=100)
    await w.phone(18)
    assert w.sent == ["unlock"], "five minutes ago"


@_day
async def test_a_place_that_wanders_is_no_walk(w, e):
    """The error of a phone at rest goes one way for minutes and then the other,
    and takes it from a street away to the car. It says that it does not move."""
    await _on(w, e, 200, speed=0)
    for metres in (201, 150, 120, 90, 25, 20, 15, 10):
        await w.phone(metres, speed=0)
    assert w.sent == [] and _phones(e) == {PHONE: AWAY}
    await w.phone(95, speed=0)
    for metres, speed in ((90, 1), (25, 0), (18, 1), (18, 1)):
        await w.phone(metres, speed=speed)
    assert w.sent == [], "one near report since it walks, and the same again"
    await w.phone(12, speed=0)
    assert w.sent == ["unlock"]
    for metres in (60, 60):
        await w.poll(locked=False)
        await w.phone(metres)
    assert w.sent == ["unlock"], "nor does the same again count from outside"


@_day
async def test_at_home_the_car_only_locks(w, e):
    """With a phone in the house nobody wants the car in front of it to open.
    Who does has a switch for it."""
    assert w.s.ProximitySettings().at_home is False
    w.home = {"latitude": LAT + 60 * METRE, "longitude": LON, "radius": 100}
    await _on_and_away(w, e)
    await _come(w)
    assert w.sent == [] and _phones(e) == {PHONE: NEAR}, "it is with the car all the same"
    await w.poll(locked=False)
    await _leave(w)
    assert w.sent == ["lock"]
    await w.poll(locked=True)
    at_home = _setting(w, "GeelyProximityAtHome")
    await at_home.async_added_to_hass()
    assert at_home.is_on is False and at_home.name == "Proximity Unlock At Home"
    await at_home.async_turn_on()                # looked at from the next time on
    assert at_home.is_on is True
    for home, opens in ((w.home, True), (None, True)):
        w.home, w.sent[:] = home, []
        await _on_and_away(w, e)
        await _come(w)
        assert (w.sent == ["unlock"]) is opens
        await w.poll(locked=True)
    await at_home.async_turn_off()
    assert at_home.is_on is False
    # Where there is no zone, by the place of the house in the settings.
    w.hass.config.latitude, w.sent[:] = LAT + 99 * METRE, []
    await _on_and_away(w, e)
    await _come(w)
    assert w.sent == []
    w.hass.config.latitude = LAT + 101 * METRE
    await w.poll(locked=True)
    await _go_away(w)
    await _come(w)
    assert w.sent == ["unlock"]
    for state, on in (("on", True), ("off", True), ("unavailable", True)):
        await _setting(w, "GeelyProximityAtHome", last=types.SimpleNamespace(state=state)).async_added_to_hass()
        assert at_home.is_on is on


@_day
async def test_a_phone_that_stays_somewhere_near_does_not_come(w, e):
    """At work beside the car, or in somebody's house: its place wanders far off
    and back, and it says that it walks, about the rooms."""
    await _on(w, e, 60)
    for _ in range(4):
        for metres in (61, 95, 140, 100, 60, 28, 20, 25, 60):
            await w.phone(metres)
    assert w.sent == []
    for metres in (100, 140, 180, 220, 180, 140, 100, 60, 28, 20):
        await w.phone(metres, after=30)
    assert w.sent == ["unlock"], "it did go away, and comes back"


@_day
async def test_from_down_the_street_one_does_come(w, e):
    """A quarter of an hour in a shop 170 metres off; and a bus, which is as fast
    as it says, to a stop not far from the car."""
    await _on(w, e, 3)
    for metres in range(3, 171, 7):
        await w.phone(metres)
    for _ in range(15):
        await w.phone(170, after=60, speed=0)
    for metres in range(170, 5, -7):
        await w.phone(metres)
    assert w.sent == ["unlock"]
    await w.poll(locked=False)
    await _leave(w)
    await w.phone(900)
    await w.poll(locked=True)
    w.sent.clear()
    for metres in range(480, 60, -60):
        await w.phone(metres, after=5, speed=12)
    for metres in range(85, 5, -7):
        await w.phone(metres)
    assert w.sent == ["unlock"]


@_day
async def test_a_place_that_jumps_is_no_walk(w, e):
    """All at once it is somewhere else, and says that it walks: what it says
    now is wrong, or was before. So nothing opens for it, and one such word is
    not enough to lock by either."""
    await _on(w, e, 92)
    for _ in range(3):
        for metres in (92, 93, 6, 8, 7, 5):
            await w.phone(metres, after=5)
    assert w.sent == [] and _phones(e) == {PHONE: NEAR}
    await w.poll(locked=False)
    for metres in (200, 6, 7, 200):
        await w.phone(metres, after=5)
    assert w.sent == []
    await w.phone(201, after=5)
    assert w.sent == ["lock"]
    for metres in (150, 100, 60, 28, 20):
        await w.phone(metres)
    assert w.sent == ["lock", "unlock"], "and this is a walk"


@_day
async def test_a_vague_report_says_nothing(w, e):
    await _on_and_away(w, e)
    for more in ({"accuracy": 90}, {"accuracy": 0}, {"accuracy": None}, {"accuracy": "nan"}):
        await w.phone(5, **more)
        await w.phone(6, **more)
    await w.phone(None, zone="home")
    w.reported(types.SimpleNamespace(data={"entity_id": PHONE, "new_state": None}))
    await w.settle()
    assert w.sent == []


@_day
async def test_one_that_passes_by_does_not_open_the_car(w, e):
    await _on_and_away(w, e)
    for metres, speed in ((20, 12), (5, 3), (15, 12), (25, 2), (300, 12)):
        await w.phone(metres, speed=speed)
    assert w.sent == []
    await w.phone(320, speed=None)
    await _come(w)
    assert w.sent == ["unlock"]


@_day
async def test_the_radius_begins_with_the_last_metres_before_the_door(w, e):
    """And one beside the car can be thirty metres off by what the phone says: that
    does not lock it in front of its owner."""
    assert w.s.ProximitySettings().radius == 10
    w.settings.radius = 10
    await _on_and_away(w, e)
    for metres in (90, 35, 28, 21, 14):
        await w.phone(metres)
    assert w.sent == [], "one report from within ten metres, and ten more for the command"
    await w.phone(7)
    assert w.sent == ["unlock"]
    await w.poll(locked=False, open=("doorOpenStatusDriver",))
    await w.poll(locked=False)
    w.asked.clear()
    await w.wait(34)
    assert w.asked == [], "it cannot have left yet"
    await w.wait(7)
    assert len(w.asked) == 1
    for metres in (30, 37, 38, 36):              # but for eight, not more than thirty
        await w.phone(metres, after=5)
    await w.phone(85, after=20)                  # nor surely away, by one report
    await w.phone(5, after=20)
    assert w.sent == ["unlock"]
    await w.phone(92, after=20)
    assert w.sent == ["unlock", "lock"]
    await w.poll(locked=False)
    await _come(w)
    for metres in (39, 41):
        await w.phone(metres, after=5)
    assert w.sent == ["unlock", "lock", "lock"]


@_day
async def test_a_wide_radius_is_for_locking(w, e):
    """Unlocked while its owner is a street away, a car is open for anybody."""
    w.settings.radius = 200
    await _on(w, e, 400)
    await w.phone(410)
    for metres in (150, 100, 60, 45, 40, 35):
        await w.phone(metres)
    assert w.sent == [], "a car that nobody opens locks itself again within half a minute"
    for metres in (28, 24):
        await w.phone(metres)
    assert w.sent == ["unlock"]
    await w.poll(locked=False, open=("doorOpenStatusDriver",))
    await w.poll(locked=False)
    for metres in (150, 200):
        await w.phone(metres)
    assert w.sent == ["unlock"]
    await w.phone(280)                           # this far out one word is enough
    assert w.sent == ["unlock", "lock"]


@_day
async def test_the_last_of_the_phones_locks_it(w, _):
    e = w.switch(phones=(PHONE, OTHER))
    w.places[OTHER] = _at(200)
    await _on_and_away(w, e)
    await _come(w)
    await w.poll(locked=False)
    await w.phone(8, OTHER)
    await _leave(w)
    assert w.sent == ["unlock"], "the other is at the car still"
    await _leave(w, OTHER)
    assert w.sent == ["unlock", "lock"]
    # Two that leave together do not wait for each other.
    await w.poll(locked=False)
    for metres in (5, 60, 70):
        for who in (OTHER, PHONE):
            await w.phone(metres, who)
    assert w.sent == ["unlock", "lock", "lock"]
    # One that has said nothing for over an hour holds nothing up.
    await w.phone(5, OTHER)
    await w.phone(5)
    await w.wait(3700)
    w.sent.clear()
    await w.poll(locked=False)
    await w.phone(9)
    await _leave(w)
    assert w.sent == ["lock"]


# -------------------------------------------------------------- the car ---

@_day
async def test_the_car_is_read_before_anything_is_sent(w, e):
    """The last poll can be long ago: unlocked already, or gone."""
    await _on_and_away(w, e)
    w.is_now(locked=False)                       # with the key, a minute ago
    looks = w.looks
    await _come(w)
    assert w.sent == [] and w.looks == looks + 1
    w.is_now()
    await _leave(w)
    assert w.sent == [] and w.looks == looks + 2, "locked with the key as well"
    await _go_away(w)
    w.is_now(metres=300, km=1000.3)              # somebody has taken it round the corner
    await _come(w)
    assert w.sent == [] and w.looks == looks + 3
    # A car that does not say whether it is locked is told all the same.
    w.is_now(metres=300, km=1000.3, locked=None)
    await w.wait(60)
    for metres in (500, 510, 390, 320, 310):
        await w.phone(metres)
    assert w.sent == ["unlock"]


@_day
async def test_the_place_the_server_has_can_be_an_old_one(w, e):
    """Where the car stands it hears only as it asks for it. Nothing goes by
    the place where it stood before, or by one from the road."""
    await _on_and_away(w, e)
    await _come(w)
    await w.poll(locked=False)
    wakes = w.wakes
    w.is_now(**ROAD, km=1001)
    await w.phone(900)
    await w.phone(5000, after=200)
    assert w.sent == ["unlock"]
    w.is_now(metres=5000, km=1005, locked=False)
    w.refuses = 1                                # nor is it asked twice at once
    looks = w.looks
    while w.looks == looks:
        await w.wait(5)
    await w.wait(30)
    assert w.wakes == wakes and w.settings.report()["car_found"] is False
    for metres in (0, 2, 1):                     # home without it, and past where it stood
        await w.phone(metres)
    assert w.sent == ["unlock"]
    await w.wait(100)
    assert w.wakes == wakes + 1 and w.settings.report()["car_found"] is True
    assert _phones(e) == {PHONE: AWAY} and w.sent == ["unlock"]
    # A car that never answers has not said where it stands.
    w.is_now(**ROAD, km=1006, metres=6000)
    await w.poll(**ROAD, km=1006, metres=6000)
    was = w.stale = w.told()["vehicleStatus"]["basicVehicleStatus"]["position"]["latitude"]
    w.bundle["api"].request_position_refresh = lambda: None
    w.is_now(metres=9000, km=1009, locked=False)
    w.stale = str(float(was) - w.wakes)
    await w.wait(3000)
    assert w.wakes == wakes + 2


@_day
async def test_a_place_that_does_not_change_after_a_drive_can_be_from_the_road(w, e):
    """The car took the question, and had nothing newer: in a garage, or at a
    standstill. It counts if the phone that came along was there as well, for
    certain."""
    await _on(w, e, 3)
    for metres, km, says, found in ((5000, 1005, dict(metres=5400), False), (9000, 1009, dict(metres=9010), True),
                                    (12000, 1012, dict(metres=12010, accuracy=150), False)):
        await w.poll(metres=metres, km=km - 2, **ROAD)
        await w.phone(metres)
        await w.poll(metres=metres, km=km, locked=False)      # there, by the last word from the road
        w.wakes -= 1                             # and by the next one
        await w.phone(**says)
        await w.wait(60)
        assert w.settings.report()["car_found"] is found, metres
        await w.wait(600)
        assert w.sent == ["lock"], "ten minutes after in any case"
        w.sent.clear()


@_day
async def test_a_car_that_was_used_is_asked_again_where_it_stands(w, e):
    """Put a few metres further on, no meter shows it. Not so soon after it was
    asked, as one parks and leaves."""
    await _on_and_away(w, e)
    wakes = w.wakes
    await w.poll(locked=False)
    await w.poll(locked=True)
    await w.wait(30)
    assert w.wakes == wakes
    await w.wait(400)
    await w.poll(locked=False)
    w.is_now(metres=60)
    await w.wait(5)
    await w.poll()
    await w.wait(20)
    assert w.wakes == wakes + 1
    await _go_away(w)
    await _come(w)
    assert w.sent == [], "where it stood before"
    for metres in (150, 160, 50, 58):
        await w.phone(metres)
    assert w.sent == ["unlock"]


@_day
async def test_a_car_that_says_the_same_place_is_there(w, e):
    """Asked for its place where it stands, it can have nothing newer to say."""
    w.bundle["api"].request_position_refresh = lambda: None
    w.places[PHONE] = _at(200)
    await e.async_turn_on()
    await w.wait(40)
    assert w.settings.report()["car_found"] is False
    await w.wait(20)
    assert w.settings.report()["car_found"] is True and w.looks == 3
    # It is not asked for ever where that fails.
    for metres, km in ((400, 1000.4), (800, 1000.8)):
        w.refuses = 9
        w.bundle["api"].request_position_refresh = w._wake
        w.is_now(metres=metres, km=km)
        w.coordinator.data, w.coordinator.geely_last_successful_contact = w.told(), w.now
        w.listener()
        await w.wait(600)
        assert w.refuses == 6 and w.settings.report()["car_found"] is False


@_day
async def test_a_car_on_the_road_is_left_alone(w, e):
    """The phone leaves the place with the car, and beside it all the while."""
    await _on_and_away(w, e)
    await _come(w)
    await w.poll(locked=False)
    w.is_now(**{**ROAD, "speed": "0.0"})
    await _leave(w)
    assert w.sent == ["unlock"], "it is switched on, and there still"
    w.is_now(**ROAD, km=1000.9)
    await w.wait(30)
    assert w.coordinator.refreshes == 1, "and the polls quicken"
    looks = w.looks
    for metres in (900, 1000, 1100):
        await w.phone(metres, after=5)
    assert w.sent == ["unlock"] and w.looks == looks, "read once: it is on its way"
    await w.wait(150)                            # nothing polls it here, as in Manual
    assert w.looks > looks
    w.down, looks = True, w.looks
    await w.wait(600)
    assert 3 <= w.looks - looks <= 10, "no answer: not every five seconds until there is one"
    w.down = False
    w.is_now(metres=5000, km=1005, **{**ROAD, "speed": "0.0"})
    looks = w.looks
    while w.looks == looks:
        await w.wait(5)
    assert w.settings.report()["car_found"] is False, "at a red light, for all that is known"
    w.is_now(metres=5000, locked=False, km=1005)
    await w.wait(150)
    await w.phone(5004)
    assert w.sent == ["unlock"] and _phones(e) == {PHONE: NEAR}
    for metres in (5060, 5070):
        await w.phone(metres)
    assert w.sent == ["unlock", "lock"]


@_day
async def test_a_phone_that_got_out_before_that_was_known_locks_it(w, e):
    """The car was parked and left between two readings: the first report from
    there is from a walk already."""
    await _on_and_away(w, e)
    await _come(w)
    await w.poll(locked=False)
    await w.phone(12)
    await w.poll(metres=2000, km=1002, **ROAD)
    await w.phone(2100)
    await w.wait(40)
    await w.poll(metres=5000, locked=False, km=1005)
    await w.phone(5150, after=5)
    assert w.sent == ["unlock"], "asked for its place, and not heard yet"
    await w.wait(15)
    assert w.sent == ["unlock", "lock"]


@_day
async def test_switched_on_in_a_moving_car_it_locks_it_all_the_same(w, e):
    w.coordinator.data = _status(metres=900, **ROAD)
    w.is_now(metres=900, **ROAD)
    w.places[PHONE] = _at(900)
    await e.async_turn_on()
    await w.phone(3000)
    await w.poll(metres=5000, locked=False, km=1005)
    await w.wait(15)
    await w.phone(5150)
    assert w.sent == ["lock"]


@_day
async def test_a_phone_that_stayed_behind_does_not_lock_it(w, e):
    """Somebody else took the car, to a place not far from the phone's."""
    await _on(w, e, 3)
    await w.phone(4)
    await w.wait(600)
    await w.poll()
    await w.poll(metres=300, km=1000.3, **{**ROAD, "engineStatus": "engine-running"})
    await w.wait(60)
    await w.poll(metres=700, km=1000.7, locked=False)
    await w.wait(15)
    await w.phone(5)
    assert w.sent == [] and _phones(e) == {PHONE: AWAY}


@_day
async def test_a_place_that_jumps_is_no_ride_either(w, e):
    """The phone lies at home, a little way off, and one wild word comes from it
    while somebody else takes the car round the corner, and stays in it."""
    await _on(w, e, 200, speed=0)
    await w.poll(locked=False)
    await w.poll(metres=300, km=1000.3, **ROAD)
    for metres in (201, 331, 202):
        await w.phone(metres, after=10, speed=0)
    await w.poll(metres=700, km=1000.7, locked=False)
    await w.wait(15)
    for metres in (201, 202, 203):
        await w.phone(metres, after=60, speed=0)
    assert w.sent == [] and _phones(e) == {PHONE: AWAY}


@_day
async def test_a_phone_out_for_a_walk_was_not_on_board(w, e):
    """Somebody else parks the car, and sits in it, while its owner walks by
    half a kilometre off. One that was heard of far away before did ride here."""
    await _on(w, e, 200)
    await w.phone(300, after=60)
    await w.poll(metres=300, km=1000.3, **ROAD)
    await w.phone(400, after=60)
    await w.phone(500, after=60)
    await w.poll(metres=900, km=1000.9, locked=False)
    await w.wait(15)
    for metres in (560, 640):
        await w.phone(metres, after=60)
    assert w.sent == [] and _phones(e) == {PHONE: AWAY}
    await w.poll(metres=3000, km=1003, **ROAD)
    await w.poll(metres=6000, km=1006, locked=False)
    await w.wait(2500)
    assert w.sent == ["lock"], "ten minutes after, as nobody was at it"
    await w.poll(metres=6000, km=1006, locked=False)
    await w.phone(6200)
    assert w.sent == ["lock"] * 2


@_day
async def test_a_phone_left_at_home_holds_no_lock_up(w, _):
    """Both are chosen, and one comes along. The other was beside the car where
    it stood before, and has not said a word since."""
    e = w.switch(phones=(PHONE, OTHER))
    w.places[OTHER] = _at(4)
    await _on(w, e, 3)
    await w.wait(60)
    await w.poll(locked=False)
    await w.wait(60)
    await w.poll(metres=2000, km=1002, **ROAD)
    await w.phone(2000)
    await w.poll(metres=5000, locked=False, km=1005)
    await w.wait(15)
    await w.phone(5150)
    assert w.sent == ["lock"]
    # And one that came along, and has not said a word since, may be in it.
    w.sent.clear()
    await w.poll(metres=5000, locked=True, km=1005)
    await w.poll(metres=5000, locked=False, km=1005)
    await w.phone(5003)
    await w.phone(5004, OTHER)
    await w.poll(metres=5000, locked=False, km=1005)
    await w.wait(60)
    await w.poll(metres=7000, km=1007, **ROAD)
    await w.phone(7000)
    await w.phone(7100, OTHER)
    await w.poll(metres=9000, locked=False, km=1009)
    await w.wait(15)
    await w.phone(9150)
    assert w.sent == []
    await w.phone(9150, OTHER)
    assert w.sent == ["lock"]


@_day
async def test_a_car_moved_without_a_word_is_found_again(w, e):
    """Towed, or one whose meters are not in its answers."""
    await _on_and_away(w, e)
    wakes = w.wakes
    await w.poll(metres=400)
    await w.poll()
    await w.wait(60)
    await _come(w)
    assert w.sent == [] and w.wakes == wakes + 1
    for metres in (405, 403):
        await w.phone(metres)
    assert w.sent == ["unlock"] and _phones(e) == {PHONE: NEAR}


@_day
async def test_a_place_the_car_cannot_vouch_for_is_none(w, e):
    nothing = w.g.Car(None, False, False, None, (), (None, None, None), None, w.now)
    for position in ({"posCanBeTrusted": "false"}, {"marsCoordinates": "1"}, {"latitude": None}, {"longitude": "0"}):
        assert w.g.read_car(_status(position=position), w.now).place is None, position
    assert w.g.read_car({}, w.now) == nothing
    odd = {"vehicleStatus": {"basicVehicleStatus": {"position": "?", "speed": "?", "speedValidity": "true"},
                             "additionalVehicleStatus": {"drivingSafetyStatus": "?", "runningStatus": None}}}
    assert w.g.read_car(odd, w.now) == nothing
    w.is_now(position={"posCanBeTrusted": "false"})
    w.coordinator.data = w.told()
    w.places[PHONE] = _at(200)
    await e.async_turn_on()
    await w.wait(100)
    await _go_away(w)
    await _come(w)
    r = w.settings.report()
    assert w.sent == [] and r["car_found"] is False and r["known"][0]["metres_from_the_car"] is None


@_day
async def test_a_car_heated_from_afar_is_not_in_use(w, e):
    """A posted report says that its engine runs then (#72)."""
    for status, on in ((dict(engineStatus="engine_running"), True), (dict(engineStatus="engine_running", climate=True), False),
                       (dict(usageMode="11", climate=True), True), (dict(usageMode="2"), False)):
        assert w.g.read_car(_status(**status), w.now).on is on, status
    await _on_and_away(w, e)
    w.is_now(engineStatus="engine_running", climate=True)
    await _come(w)
    assert w.sent == ["unlock"]


@_day
async def test_before_the_first_poll_there_is_no_car_to_go_by(w, e):
    w.coordinator.data, w.coordinator.geely_last_successful_contact = None, None
    w.places[PHONE] = _at(200)
    w.down = True
    await e.async_turn_on()
    await w.phone(210)
    assert w.sent == [] and _phones(e) == {PHONE: "unknown"}
    await w.wait(50)
    assert w.looks == 1, "it is read soon, and not every few seconds"
    w.down = False
    await w.wait(80)
    await _go_away(w)
    await _come(w)
    assert w.sent == ["unlock"]


# ------------------------------------------------------- the Bluetooth ---

def _with_bluetooth(w):
    w.on_device[PHONE] = [
        types.SimpleNamespace(platform="mobile_app", unique_id="hook_bluetooth_connection", entity_id=LINK, domain="sensor"),
        types.SimpleNamespace(platform="mobile_app", unique_id="hook_battery_level", entity_id="sensor.b", domain="sensor"),
        types.SimpleNamespace(platform="other", unique_id="x_bluetooth_connection", entity_id="sensor.c", domain="sensor")]
    return w.switch(bluetooth=("My car",))


@_day
async def test_the_connection_to_the_car_tells_when_one_leaves_it(w, _):
    """It is lost some metres off: the car is read and the phone asked then, and
    not when the next poll or report happens to come."""
    e = _with_bluetooth(w)
    await _on_and_away(w, e)
    await _come(w)
    await w.poll(locked=False, open=("doorOpenStatusDriver",))
    await w.bluetooth(True)
    assert _phones(e) == {PHONE: "connected"}
    await w.wait(100)
    w.is_now(locked=False)
    looks = w.looks
    await w.bluetooth(False)
    assert _phones(e) == {PHONE: NEAR}
    await w.wait(6)
    assert w.looks == looks + 1, "read at once"
    w.asked.clear()
    await w.wait(45)
    assert len(w.asked) == 1
    await w.phone(100, after=1)
    assert w.sent == ["unlock", "lock"]
    await w.phone(90, after=1000)
    await w.wait(1000)
    assert w.sent == ["unlock", "lock"]


@_day
async def test_in_a_garage_the_lost_connection_is_all_there_is(w, _):
    """No report there is certain. After two minutes the car is locked, unless
    the phone said since that it is in it: the car can have gone to sleep."""
    e = _with_bluetooth(w)
    await _on(w, e, 5)
    for says, sent in ((None, ["lock"]), (dict(metres=40, accuracy=60), ["lock"]), (dict(metres=4), [])):
        await w.poll(locked=True)
        w.sent.clear()
        await w.bluetooth(True)
        await w.poll(locked=False)
        await w.bluetooth(False)
        await w.wait(60)
        if says is not None:
            await w.phone(**says)
        assert w.sent == [], says
        await w.wait(70)
        assert w.sent == sent, says
    await w.phone(40, accuracy=60)
    await w.wait(100)
    assert w.sent == [], "and what is vague later does not take it back"


@_day
async def test_a_phone_connected_before_the_car_was_found_is_with_it(w, _):
    e = _with_bluetooth(w)
    w.places[PHONE] = _at(60)
    await e.async_turn_on()
    await w.bluetooth(True)
    await w.phone(61)
    assert _phones(e) == {PHONE: "connected"}
    await w.wait(20)
    assert w.settings.report()["car_found"] is True and _phones(e) == {PHONE: "connected"} and w.sent == []


@_day
async def test_a_connected_phone_is_in_the_car(w, _):
    """Whoever sits in a parked car for ten minutes is not locked in, and a
    report from down the street is off. But the house can be so near that it is
    connected all night, and the phone's word can be an old one."""
    e = _with_bluetooth(w)
    await _on(w, e, 5)
    await w.bluetooth(True)
    for sent in ([], [], ["lock"]):
        await w.poll(locked=False)
        await w.phone(60)
        await w.phone(75)
        await w.wait(650)
        assert w.sent == sent and _phones(e) == {PHONE: "connected"} and w.asked == [] and w.notices == {}
    await w.poll(locked=False)
    w.sent.clear()
    await w.phone(200)
    assert w.sent == ["lock"], "Bluetooth does not reach that far"
    # Heard of an hour ago and more: it holds nothing up.
    await w.poll(locked=True)
    await w.bluetooth(True)
    await w.phone(5)
    await w.wait(3700)
    await w.poll(locked=False)
    w.sent.clear()
    await w.wait(620)
    assert w.sent == ["lock"]


@_day
async def test_the_connection_on_the_road_is_no_leaving(w, _):
    """The phone's Bluetooth switched off at the wheel, or the car not among its
    devices any more, says nothing of where it is."""
    e = _with_bluetooth(w)
    await _on(w, e, 5)
    await w.bluetooth(True)
    await w.poll(metres=1000, km=1001, **ROAD)
    await w.phone(1000)
    await w.bluetooth(False)
    await w.poll(metres=2000, km=1002, **ROAD)
    await w.phone(5000)
    await w.poll(metres=5000, km=1005, locked=False)
    await w.wait(15)
    await w.phone(5005)
    await w.wait(200)
    assert w.sent == []
    await w.bluetooth(True)
    for paired in ((), ("11:22:33:44:55:67 (Watch)",)):
        await w.bluetooth(False, paired=paired)
        await w.wait(130)
        assert w.sent == [], paired
    # Lost between two readings of the car: it came along, and left it.
    await w.bluetooth(True)
    await w.poll(metres=5000, km=1005, locked=False)
    w.is_now(metres=9000, km=1009, locked=False)
    await w.phone(9000, accuracy=70)
    await w.bluetooth(False)
    await w.wait(130)
    assert w.sent == ["lock"]


# ----------------------------------------------------- what goes wrong ---

@_day
async def test_a_door_left_open_is_told_of_and_waited_for(w, e):
    await _on_and_away(w, e)
    await _come(w)
    w.is_now(locked=False, open=("doorOpenStatusDriver", "trunkOpenStatus"))
    await _leave(w)
    assert w.sent == ["unlock"] and w.notices == {}
    await w.wait(90)
    assert "the driver door and the trunk stood open" in w.notice, w.notices
    w.is_now(locked=False)
    await w.wait(600)
    assert w.sent == ["unlock", "lock"] and w.notices == {}, "it is locked, and the notice is gone"


@_day
async def test_a_car_left_switched_on_is_told_of(w, e):
    """Where it stood, or at a new place: the notice stays until the car is
    locked or drives, and once it is off the car is locked."""
    await _on_and_away(w, e)
    await _come(w)
    w.is_now(**{**ROAD, "speed": "0.0"})
    await _leave(w)
    await w.wait(90)
    assert "it is still switched on" in w.notice
    for _ in range(3):
        await w.poll(**{**ROAD, "speed": "0.0"})
        await w.wait(60)
    assert "it is still switched on" in w.notice and w.sent == ["unlock"]
    await w.poll(metres=900, km=1001, **ROAD)
    assert w.notices == {}
    await w.phone(5000)
    for _ in range(4):
        await w.poll(metres=5000, km=1005, **{**ROAD, "speed": "0.0"})
        await w.wait(30)
    await w.phone(5150)
    await w.wait(100)
    assert "it is still switched on" in w.notice
    await w.poll(metres=5000, km=1005, locked=False)
    await w.wait(700)
    assert w.sent == ["unlock", "lock"] and w.notices == {}


@_day
async def test_a_car_open_for_half_an_hour_is_told_of(w, e):
    """With a door ajar, and the house within the radius: no phone leaves, and
    somebody could be at it. Once, and until it is locked."""
    await _on(w, e, 10)
    await w.poll(locked=False, open=("trunkOpenStatus",))
    await w.wait(1700)
    assert w.notices == {}
    await w.wait(120)
    assert w.notice == "Car has been unlocked for half an hour: the trunk stood open."
    w.notices.clear()
    await w.wait(3600)
    assert w.notices == {}, "its owner has read it"
    await w.poll(locked=False)
    await w.wait(700)
    assert w.sent == ["lock"]


@_day
async def test_a_car_not_heard_of_since_it_drove_is_told_of(w, e):
    """Parked where it has no reception, it reads as on the road for ever."""
    await _on(w, e, 5)
    await w.poll(metres=900, km=1001, heard="1", **ROAD)
    looks = w.looks
    await w.wait(1500)
    assert w.notices == {}
    await w.wait(400)
    assert "on the road when it was last heard of" in w.notice
    await w.wait(6 * 3600)
    assert w.looks - looks < 20, "read less and less often"
    await w.poll(metres=900, km=1001, heard="2", locked=False)
    assert w.notices == {}


@_day
async def test_a_busy_car_gets_the_command_again(w, e):
    await _on_and_away(w, e)
    w.fails = ["busy"]
    await _come(w)
    assert w.sent == ["unlock"] and _phones(e) == {PHONE: AWAY}
    await w.phone(8, after=1)
    assert w.sent == ["unlock"], "at its own time, not with every report"
    await w.wait(12)
    assert w.sent == ["unlock", "unlock"] and _phones(e) == {PHONE: NEAR}
    w.sent.clear()
    await _leave(w)
    assert w.sent == ["lock"]
    # Given up after some tries: it is not opened minutes later.
    await _go_away(w)
    w.sent.clear()
    w.fails = ["busy"] * 9
    await _come(w)
    await w.wait(300)
    assert w.sent == ["unlock"] * 3 and w.notices == {}


@_day
async def test_a_phone_that_turns_round_calls_the_command_off(w, e):
    await _on_and_away(w, e)
    w.fails = ["busy"] * 9
    await _come(w)
    await w.phone(90, after=1)
    await w.wait(60)
    assert w.sent == ["unlock"]
    # In the very moment: two reports before anything could begin.
    await _go_away(w)
    await w.phone(25)
    w.now += timedelta(seconds=6)
    for metres in (12, 90):
        w.places[PHONE] = _at(metres)
        w.reported(types.SimpleNamespace(data={"entity_id": PHONE, "new_state": w._state(PHONE)}))
    await w.settle()
    assert w.sent == ["unlock"]


@_day
async def test_a_car_that_takes_the_lock_and_stays_open_gets_it_once_more(w, e):
    for deaf, told in ((1, False), (9, True)):
        w.sent.clear()
        await w.poll(locked=False)
        await _on(w, e, 3)
        await w.phone(4)
        w.deaf = deaf
        await _leave(w)
        await w.wait(200)
        assert w.sent == ["lock"] * 2 and bool(w.notices) is told, (deaf, w.sent, w.notices)
        w.deaf = 0
    # The server says nothing as it is looked at: nor is anything said here.
    await w.poll(locked=True)
    await w.poll(locked=False)
    await w.phone(4)
    w.sent.clear()
    await _leave(w)
    w.down = True
    await w.wait(100)
    w.down = False
    assert w.sent == ["lock"] and w.notices == {}
    # Refused the second time: told as well.
    await w.poll(locked=True)
    await w.poll(locked=False)
    await w.phone(4)
    w.deaf, w.sent[:] = 1, []
    await _leave(w)
    w.fails = ["busy"]
    await w.wait(80)
    assert w.sent == ["lock"] * 2 and "still reads unlocked" in w.notice


@_day
async def test_a_lock_that_does_not_hold_is_told_of_with_a_phone_connected(w, _):
    """In a house beside the car it can be, the whole night."""
    e = _with_bluetooth(w)
    await _on(w, e, 10)
    await w.bluetooth(True)
    await w.poll(locked=False)
    w.deaf = 9
    for i in range(12):
        await w.phone(10 + i % 2, after=300)
    assert w.sent[:2] == ["lock"] * 2 and "still reads unlocked" in w.notice


@_day
async def test_a_car_nobody_came_to_is_locked_again(w, e):
    """Some do that of themselves, with no door opened; the rest stood open."""
    await _on_and_away(w, e)
    await _come(w)
    await w.phone(35, accuracy=5)                # there, and not at the car
    await w.wait(130)
    assert w.sent == ["unlock", "lock"] and e.extra_state_attributes["last_action"] == "locked"
    for seen in (dict(locked=False, open=("doorOpenStatusPassenger",)), dict(locked=False, usageMode="11"), dict(locked=True)):
        await _go_away(w)
        await w.poll(locked=True)
        w.sent.clear()
        await _come(w)
        await w.phone(35, accuracy=5)
        await w.poll(**seen)
        await w.poll(locked=seen["locked"])
        await w.wait(130)
        assert w.sent == ["unlock"], (seen, w.sent)
    await _go_away(w)
    await w.poll(locked=True)
    await _come(w)
    await w.phone(35, accuracy=5)
    w.fails = ["busy"]
    await w.wait(130)
    assert "could not be locked again: busy" in w.notice
    # Without an answer it is looked at again a minute later.
    w.settings.mode = "Unlock only"
    await w.poll(locked=True)
    await _on_and_away(w, e)
    w.sent.clear()
    await _come(w)
    await w.phone(35, accuracy=5)
    w.down, looks = True, w.looks
    await w.wait(130)
    assert w.sent == ["unlock"] and w.looks - looks == 1
    await w.wait(3 * 3600)
    assert w.looks - looks < 50
    w.down = False
    await w.wait(670)
    assert w.sent == ["unlock", "lock"]


def test_a_car_unlocked_in_vain_is_locked_whatever_began_anew_since():
    """In Unlock only nothing else would lock it: the clock was put back, or the
    radius is another, step by step. But not one that somebody came to, who may
    sit in it."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    for by, settings in (({"hours": 2}, 0), ({"seconds": 90}, 0), ({}, 1), ({}, 3), ({"hours": 2}, 1)):
        for came in (False, True):
            w = _World()

            async def run(w=w, by=by, settings=settings, came=came):
                with w.patched():
                    e = w.switch()
                    await e.async_added_to_hass()
                    w.settings.mode = "Unlock only"
                    await _on_and_away(w, e)
                    await _come(w)
                    if came:
                        await w.poll(locked=False, open=("doorOpenStatusDriver",))
                        await w.poll(locked=False)
                    await w.wait(30)
                    _put_back(w, **by)
                    await w.wait(5)
                    for _ in range(settings):
                        w.settings.changed()
                    await w.wait(495)
                    assert w.sent == ["unlock"], "ten minutes since it was unlocked"
                    await w.wait(200)
                    assert w.sent == (["unlock"] if came else ["unlock", "lock"]), came
            asyncio.run(run())


@_day
async def test_an_unlock_in_vain_is_over_at_some_time(w, e):
    """A car that its owner opens later is not locked for the sake of one from
    before: it was locked again, from here or by itself, this was switched off
    meanwhile, or its hours are over."""
    await e.async_added_to_hass()
    w.settings.mode = "Unlock only"

    async def in_vain():
        await w.poll(locked=True)
        w.sent.clear()
        await _on_and_away(w, e)
        await _come(w)
        assert w.sent == ["unlock"]

    async def opened_by_hand():
        await w.poll(locked=False)
        w.settings.changed()
        await w.wait(1300)
        return w.sent
    await in_vain()
    await w.wait(700)
    assert await opened_by_hand() == ["unlock", "lock"]
    await in_vain()
    await w.poll(locked=True)
    await w.wait(700)
    assert await opened_by_hand() == ["unlock"]
    await in_vain()
    await e.async_turn_off()
    await e.async_turn_on()
    assert await opened_by_hand() == ["unlock"]
    await in_vain()
    w.settings.hours = {"from": time(1), "until": time(2)}
    assert await opened_by_hand() == ["unlock"]


@_day
async def test_it_is_not_locked_on_somebody_who_may_be_in_it(w, e):
    """A door that opened and closed between two polls is in no reading. With
    the phone at the car, or not heard of since, it waits for ten minutes."""
    w.settings.mode = "Unlock only"
    for metres in (2, None):
        await _on_and_away(w, e)
        w.sent.clear()
        await _come(w)
        if metres is not None:
            await w.phone(metres)
        await w.wait(500)
        assert w.sent == ["unlock"], metres
        await w.wait(120)
        assert w.sent == ["unlock", "lock"], metres
    # It drove since, or a phone is connected, for which a door has to open:
    # somebody did come, and may sit in it.
    e = _with_bluetooth(w)
    for came in ("connected", "drove"):
        await _on_and_away(w, e)
        await w.poll(locked=True)
        w.sent.clear()
        await _come(w)
        await w.poll(locked=False)
        if came == "connected":
            await w.bluetooth(True)
        else:
            await w.poll(metres=5000, km=1005, **ROAD)
            await w.poll(km=1010, locked=False)
        await w.phone(3, after=60)
        await w.wait(560)
        assert w.sent == ["unlock"], came
        await w.bluetooth(False)
        await e.async_turn_off()


@_day
async def test_an_unlock_without_an_answer_is_not_forgotten(w, e):
    """The car did open, and nobody comes: it is locked again all the same."""
    w.settings.mode = "Unlock only"
    await _on_and_away(w, e)
    call = w.hass.services.async_call

    async def lost(*a, **k):
        await call(*a, **k)
        if a[:2] == ("lock", "unlock"):
            from homeassistant.exceptions import HomeAssistantError
            raise HomeAssistantError("timed out")
    w.hass.services.async_call = lost
    await _come(w)
    await w.phone(35, accuracy=5)
    await w.wait(130)
    assert w.sent == ["unlock", "lock"]


@_day
async def test_a_server_that_does_not_answer_is_asked_again(w, e):
    await _on_and_away(w, e)
    w.down, looks = True, w.looks
    await _come(w)
    assert w.sent == [] and w.looks == looks + 1
    w.down = False
    w.car["code"] = "8500"
    await w.wait(12)
    assert w.sent == [] and w.looks == looks + 2, "no answer to go by"
    del w.car["code"]
    await w.wait(20)
    assert w.sent == ["unlock"]
    await w.poll(locked=False)
    w.down = True
    await _leave(w)
    await w.wait(90)
    assert "did not say how it stands" in w.notice


@_day
async def test_nothing_is_unlocked_by_an_old_word(w, e):
    """The look at the car took three minutes, and the phone has said nothing
    since: nobody knows where it is by now."""
    await _on_and_away(w, e)
    await w.phone(90)
    await w.phone(25)
    real = w.hass.async_add_executor_job

    async def slow(fn):
        said = await real(fn)
        w.now += timedelta(seconds=170)
        return said
    w.hass.async_add_executor_job = slow
    await w.phone(12)
    assert w.sent == []
    w.hass.async_add_executor_job = real
    await w.phone(8)
    assert w.sent == ["unlock"], "here it is"


@_day
async def test_a_doors_entity_that_is_away_is_fetched_back(w, e):
    """After some polls that failed it is unavailable until the next one, and
    Home Assistant leaves it out of a command without a word."""
    await _on(w, e, 3)
    await w.phone(4)
    await w.poll(locked=False)
    w.lock_state = "unavailable"
    await _leave(w)
    assert w.sent == ["lock"] and w.lock_state == "locked"
    await w.poll(locked=False)
    await w.phone(5)
    w.sent.clear()
    for w.after_a_poll in ("unavailable", None):
        w.lock_state = "unavailable"
        await w.phone(4)
        await _leave(w)
        await w.wait(90)
        assert w.sent == [] and "Doors entity is unavailable" in w.notice


@_day
async def test_a_server_that_is_down_while_the_car_is_open(w, e):
    """It is asked less and less often, with one line in the log, its owner hears
    of it, and the car is locked soon after it is back."""
    await _on(w, e, 10)
    await w.poll(locked=False)
    w.down, looks, lines, log = True, w.looks, [], w.p._LOGGER
    w.p._LOGGER = types.SimpleNamespace(log=lambda level, *a: lines.append(level), warning=log.warning)
    try:
        await w.wait(1200)
        assert "has not answered since, and Proximity Lock cannot lock it" in w.notice
        assert w.looks - looks < 12
        await w.wait(3 * 3600)
        assert w.looks - looks < 50 and w.sent == []
        looks = w.looks
        await w.wait(10 * 3600)
        assert 50 < w.looks - looks < 70, "every ten minutes, from then on"
    finally:
        w.p._LOGGER = log
    assert lines[0] == logging.WARNING and logging.WARNING not in lines[1:]
    w.down = False
    await w.wait(610)
    assert w.sent == ["lock"]
    await w.poll(locked=True)
    assert w.notices == {}


@_day
async def test_a_clock_put_back_by_hours_starts_it_anew(w, e):
    """What it knew is from a time to come then, and so is the last poll's
    reading. The car is read again, and one left open is locked as ever."""
    await _on(w, e, 10)
    await w.poll(locked=False)
    await w.wait(300)
    _put_back(w, hours=2)
    looks, logic = w.looks, e._logic
    await w.wait(30)
    assert 1 <= w.looks - looks <= 3 and e._logic.car.at <= w.now and e._logic is not logic
    await w.wait(630)
    assert w.sent == ["lock"]
    # By less than a minute it is only so much later.
    await w.poll(locked=False)
    logic = e._logic
    _put_back(w, seconds=50)
    await w.wait(30)
    assert e._logic is logic
    # With one of its settings disabled meanwhile it does not start again.
    w.disabled = "ours.geely_V_num_proximity_radius"
    _put_back(w, hours=2)
    await w.wait(5)
    assert e.extra_state_attributes["working"] is False and "settings is disabled" in w.notice


@_day
async def test_a_clock_put_back_while_the_server_was_away(w, e):
    """The last reading is older than that then, but not the last try."""
    await _on(w, e, 10)
    await w.poll(locked=False)
    w.down = True
    await w.wait(3 * 3600)
    _put_back(w, hours=2)
    w.down = False
    await w.wait(700)
    assert w.sent == ["lock"]


@_day
async def test_a_clock_put_back_to_before_its_hours(w, e):
    """Each hour is waited for anew: the next one was tomorrow's by then."""
    w.settings.hours = {"from": time(8), "until": time(22)}
    await _on(w, e, 10)
    await w.poll(locked=False)
    waited_for = list(w.hours)
    _put_back(w, hours=2)
    await w.wait(5)
    assert e.extra_state_attributes["working"] is False and "hours of Proximity Lock are over" in w.notice
    assert [at for at, _ in w.hours] == [time(8), time(22)]
    assert not any(now is then for now in w.hours for then in waited_for)


@_day
async def test_a_clock_put_back_does_not_make_a_reading_new(w, e):
    await _on_and_away(w, e)
    await w.phone(90)
    await w.phone(25)
    w.is_now(locked=False)
    looks = w.looks
    _put_back(w, hours=1)
    await w.phone(12, after=1)                   # sooner than it is found out
    assert w.looks == looks + 1 and w.sent == []
    await w.wait(30)
    assert w.sent == []


@_day
async def test_without_the_lock_entity_nothing_can_be_sent(w, e):
    for gone in (types.SimpleNamespace(entity_id="lock.car", disabled_by="user"), None):
        w.lock = gone
        await w.poll(locked=True)
        await w.poll(locked=False)
        await _on(w, e, 3)
        await w.phone(4)
        await _leave(w)
        await w.wait(90)
        assert w.sent == [] and "Doors entity is missing or disabled" in w.notice


@_day
async def test_a_car_left_open_is_locked_though_no_phone_was_seen_to_leave(w, e):
    """The house is within the radius, or the phone is off. Ten minutes with
    nobody at the car: not while a door opens now and then, or it is on."""
    await _on(w, e, 10)
    await w.poll(locked=False)
    await w.wait(400)
    await w.poll(locked=False, open=("trunkOpenStatus",))
    await w.poll(locked=False)
    await w.wait(590)
    assert w.sent == []
    await w.wait(30)
    assert w.sent == ["lock"] and w.notices == {} and e.extra_state_attributes["last_action"] == "locked"
    await w.poll(**{**ROAD, "speed": "0.0"})
    await w.wait(1200)
    assert w.sent == ["lock"]
    # Locked in the meantime, which no poll has brought yet: nothing to do.
    await w.poll(locked=False)
    w.is_now()
    await w.wait(900)
    assert w.sent == ["lock"]
    # It cannot be: told, and tried again after twice as long each time.
    await w.poll(locked=False)
    w.fails = ["busy"] * 2
    await w.wait(700)
    assert w.sent == ["lock"] * 2 and "ten minutes, and Proximity Lock could not lock it: busy" in w.notice, w.notices
    for seconds, sent in ((1000, 2), (300, 3), (2000, 3), (600, 4)):
        await w.wait(seconds)
        assert w.sent == ["lock"] * sent, seconds
    assert w.notices == {}
    # One that takes the command and stays open does not get it all night long.
    await w.poll(locked=False)
    w.sent.clear()
    w.deaf = 99
    await w.wait(9 * 3600)
    assert w.sent == ["lock"] * 2 * 5 and "still reads unlocked" in w.notice


@_day
async def test_it_can_only_lock_or_only_unlock(w, e):
    """As cars with a phone for a key let their owners choose."""
    await e.async_added_to_hass()
    mode = _setting(w, "GeelyProximityMode", last=types.SimpleNamespace(state="Lock only"))
    assert mode.current_option == "Unlock and lock" and mode.options == ["Unlock and lock", "Lock only", "Unlock only"]
    await mode.async_added_to_hass()
    assert mode.current_option == "Lock only"
    await _on_and_away(w, e)
    await _come(w)
    assert w.sent == [] and _phones(e) == {PHONE: NEAR}
    await w.poll(locked=False)
    await _leave(w)
    assert w.sent == ["lock"]
    w.sent.clear()
    await mode.async_select_option("Unlock only")
    await w.wait(20)
    await _go_away(w)
    await _come(w)
    assert w.sent == ["unlock"]
    await w.poll(locked=False, open=("doorOpenStatusDriver",))
    await w.poll(locked=False)
    await _leave(w)
    w.asked.clear()
    await w.wait(3600)
    assert w.sent == ["unlock"] and w.asked == [] and _phones(e) == {PHONE: AWAY} and w.notices == {}
    for odd in (None, types.SimpleNamespace(state="unavailable")):
        await _setting(w, "GeelyProximityMode", last=odd).async_added_to_hass()
    assert mode.current_option == "Unlock only"


# ------------------------------------------------------ asking a phone ---

@_day
async def test_a_phone_is_asked_where_it_is_while_that_matters(w, e):
    """Android takes one such question a minute, and an iPhone hears two or
    three an hour: a few, at the times when one can have left."""
    ask = ("mobile_app_my_phone", {"message": "request_location_update", "data": {"priority": "high", "ttl": 0}})
    await _on_and_away(w, e)
    await w.wait(4 * 3600)
    assert w.asked == [], "neither at home, nor beside a locked car"
    await _go_away(w)
    await w.phone(20)
    assert w.asked == [ask], "one word more, and the car opens"
    await w.phone(10)
    await w.wait(10)
    await w.poll(locked=False, open=("doorOpenStatusDriver",))
    await w.poll(locked=False)
    w.asked.clear()
    at = []
    for second in range(0, 595, 5):              # beside an open car: it may leave
        await w.wait(5)
        if len(w.asked) > len(at):
            at.append(second + 5)
    assert at == [45, 135, 310, 550], "each after twice as long"
    await w.poll(locked=True)
    w.asked.clear()
    await w.wait(900)
    assert w.asked == [], "beside a locked one"


@_day
async def test_only_a_phone_that_can_be_asked_is(w, e):
    """Where the phone has no action of its own name, by its notify entity."""
    await _on(w, e, 5)
    for services, device, on_it, asked in (
            (True, PHONE, [], ["mobile_app_my_phone"]),
            (False, PHONE, [types.SimpleNamespace(domain="sensor", platform="mobile_app", entity_id="sensor.x"),
                            types.SimpleNamespace(domain="notify", platform="mobile_app", entity_id="notify.phone")], ["send_message"]),
            (False, PHONE, [], []), (True, None, [], [])):
        w.services, w.on_device[PHONE] = services, on_it
        w.trackers[PHONE].device_id = device
        await w.poll(locked=True)
        await w.wait(600)
        await w.poll(locked=False)
        w.asked.clear()
        await w.wait(50)
        assert [a[0] for a in w.asked] == asked, (services, device)
    phone = w.trackers.pop(PHONE)
    await w.poll(locked=True)
    await w.wait(600)
    await w.poll(locked=False)
    await w.wait(50)
    assert w.asked == []

    async def broken(*a, **k):
        raise ValueError("no such service")
    phone.device_id, w.trackers[PHONE] = PHONE, phone
    w.hass.services.async_call, w.services = broken, True
    await w.poll(locked=True)
    await w.wait(600)
    await w.poll(locked=False)
    await w.wait(90)
    assert w.notices == {}


# ------------------------------------------------ the hours, the radius ---

@_day
async def test_it_works_between_its_hours(w, e):
    s = w.s.ProximitySettings()
    noon, evening = time(12), time(22, 30)
    assert all(s.works_at(at) for at in (time(0), noon, time(23, 59))), "the same hour twice: all day"
    s.hours.update({"from": noon, "until": evening})
    assert [s.works_at(at) for at in (time(11, 59), noon, time(22, 29), evening)] == [False, True, True, False]
    s.hours.update({"from": evening, "until": noon})     # over midnight
    assert [s.works_at(at) for at in (time(11, 59), noon, time(22, 29), evening, time(0))] == [
        True, False, False, True, True]
    w.settings.hours.update({"from": noon, "until": evening})
    w.places[PHONE] = _at(200)
    await e.async_turn_on()                      # it is nine o'clock
    assert e.is_on is True and w.reported is None and w.timers == []
    assert e.extra_state_attributes["working"] is False and [h[0] for h in w.hours] == [noon, evening]
    w.now = w.now.replace(hour=12)
    for _ in range(2):
        w.hours[0][1](w.now)
        assert e.extra_state_attributes["working"] is True and len(w.timers) == 1
    await w.wait(20)
    await _go_away(w)
    await _come(w)
    assert w.sent == ["unlock"]
    # The end of it finds a lock that is due again: that one is still seen to.
    await w.poll(locked=False)
    w.fails = ["busy"]
    await _leave(w)

    def end():
        until, w.now = w.now, w.now.replace(hour=22, minute=30, second=0)
        for t in w.timers:
            t[0] += w.now - until
        w.hours[1][1](w.now)
    end()
    assert w.reported is None and e.extra_state_attributes["working"] is False
    assert "The hours of Proximity Lock are over, and Car is unlocked" in w.notice
    await w.wait(120)
    assert w.sent == ["unlock", "lock", "lock"] and w.notices == {}
    end()                                        # nothing more to end
    # An unlock is not: nobody opens a car after hours.
    await w.poll(locked=True)
    w.now = w.now.replace(day=31, hour=12)
    w.hours[0][1](w.now)
    await w.wait(20)
    await _go_away(w)
    w.fails, w.sent[:] = ["busy"], []
    await _come(w)
    end()
    e._logic.phones[PHONE].at = w.now            # as fresh as can be
    e._take(e._logic.car)
    await w.wait(600)
    assert w.sent == ["unlock"] and w.notices == {}
    await e.async_turn_off()
    assert w.hours == []


@_day
async def test_an_hour_the_clocks_leave_out_still_ends_it(w, e):
    w.settings.hours.update({"from": time(8), "until": time(10)})
    await _on_and_away(w, e)
    await w.wait(3600)
    assert w.reported is None and e.extra_state_attributes["working"] is False


def _setting(w, cls, *args, last=None):
    e = getattr(w.s, cls)(w.bundle, *args)
    e.async_write_ha_state = lambda: None

    async def one():
        return last
    e.async_get_last_state = e.async_get_last_number_data = one
    return e


@_day
async def test_another_radius_or_other_hours_begin_anew(w, e):
    await e.async_added_to_hass()
    radius = _setting(w, "GeelyProximityRadius", last=types.SimpleNamespace(native_value=80))
    assert radius.native_value == 30 and radius.native_min_value == 5
    await radius.async_added_to_hass()
    assert radius.native_value == 80 and e.is_on is False, "a setting does not switch it on"
    await _on_and_away(w, e)
    assert _phones(e) == {PHONE: AWAY}
    await radius.async_set_native_value(300)
    assert _phones(e) == {PHONE: "unknown"} and w.sent == []
    begins, ends = (_setting(w, "GeelyProximityHour", which, last=types.SimpleNamespace(state=at))
                    for which, at in (("from", "22:00:00"), ("until", "unknown")))
    await begins.async_added_to_hass()
    await ends.async_added_to_hass()
    assert (begins.native_value, ends.native_value) == (time(22), time(0)) and w.reported is None
    await ends.async_set_value(time(10))
    assert w.reported is not None, "nine o'clock is between them"
    assert (begins.name, ends.name) == ("Proximity Lock From", "Proximity Lock Until")
    for e2 in (_setting(w, "GeelyProximityRadius"), _setting(w, "GeelyProximityHour", "from")):
        await e2.async_added_to_hass()           # nothing to restore
    assert radius.native_value == 300 and begins.native_value == time(22)
    await e.async_will_remove_from_hass()
    await radius.async_set_native_value(20)
    assert w.reported is None


@_day
async def test_with_a_setting_disabled_it_does_not_work(w, e):
    """What "Lock only" was set to is not known then, and it could unlock."""
    ids = {f"geely_V_{unique_id}" for _, unique_id in w.s.SETTINGS}
    assert ids == {_setting(w, cls, *args).unique_id for cls, args in (
        ("GeelyProximityRadius", ()), ("GeelyProximityMode", ()),
        ("GeelyProximityHour", ("from",)), ("GeelyProximityHour", ("until",)))}
    w.disabled = "ours.geely_V_sel_proximity_mode"
    await e.async_turn_on()
    assert e.is_on is True and w.reported is None and e.extra_state_attributes == {"working": False}
    assert "does not work while one of its settings is disabled: ours.geely_V_sel_proximity_mode" in w.notice
    w.disabled = None
    await e.async_turn_on()
    assert w.reported is not None and w.notices == {}


GONE = "geely_proximity_phone_V"                 # the notice of a phone that is not there


@_day
async def test_a_phone_is_the_one_that_was_chosen_whatever_its_name(w, _):
    """Renamed it is followed, and another phone that gets its name is no key to the
    car: nobody chose that one."""
    mine, new = w.trackers[PHONE], "device_tracker.new_name"
    e = w.switch((mine.id,))
    await e.async_added_to_hass()
    await _on_and_away(w, e)
    mine.entity_id = new
    w.places[new] = w.places[PHONE]
    await w.wait(5)
    assert _phones(e) == {new: "unknown"} and w.notices == {}
    w.trackers["another"] = _tracker(PHONE, "another")
    await w.wait(20)
    for who, sent in ((PHONE, []), (new, ["unlock"])):
        await _go_away(w, who)
        await _come(w, who)
        assert w.sent == sent, who
    # Gone, and the name with another phone: that one is not taken for it.
    await w.poll(locked=True)
    del w.trackers[PHONE]
    w.trackers["another"].entity_id = new
    await w.wait(5)
    assert _phones(e) == {} and list(w.notices) == [GONE]
    await _go_away(w, new)
    await _come(w, new)
    assert w.sent == ["unlock"] and w.settings.report()["known"] == []
    # And there again, under its number: the second of two.
    e = w.switch((OTHER, mine.id))
    w.trackers[PHONE] = mine
    del w.trackers["another"]
    await e.async_turn_on()
    assert e._phones == {OTHER: 1, new: 2}


@_day
async def test_a_chosen_phone_that_is_gone_is_told_of(w, e):
    """It is never heard of again, and nothing else would say why the car stays
    open behind its owner."""
    await e.async_added_to_hass()
    await _on(w, e, 3)
    tracker = w.trackers.pop(PHONE)
    assert w.notices == {}
    await w.wait(10)
    assert "Car does not open as that phone comes near, and is not locked as" in w.notices[GONE]
    assert "saved there without a phone, Proximity Lock is gone" in w.notices[GONE]
    w.notices.clear()
    await w.wait(60)
    w.settings.changed()
    assert w.notices == {}, "its owner has put that away"
    w.trackers[PHONE] = tracker
    await w.wait(5)
    # Disabled is as good as gone. It is over with the phone there again, with the
    # switch off, over its hours, and as this entry is loaded anew.

    async def enabled():
        tracker.disabled_by = None
        await w.wait(5)

    async def after_hours():
        w.settings.hours = {"from": time(1), "until": time(2)}
        e._an_hour_came(w.now)
    for over in (enabled, e.async_turn_off, after_hours, e.async_will_remove_from_hass):
        w.settings.hours = {"from": time(0), "until": time(0)}
        tracker.disabled_by = "user"
        await e.async_turn_on()
        assert list(w.notices) == [GONE] and w.settings.report()["missing"] == 1, over
        await over()
        assert w.notices == {}, over
    # Nor does it stay up where it cannot work at all.
    w.settings.hours = {"from": time(0), "until": time(0)}
    tracker.disabled_by, w.disabled = "user", None
    await e.async_turn_on()
    assert list(w.notices) == [GONE]
    w.disabled = "ours.geely_V_sel_proximity_mode"
    await e.async_turn_on()
    assert GONE not in w.notices and "one of its settings is disabled" in w.notice
    w.disabled = None
    await e.async_turn_off()
    assert w.notices == {}
    # Of two, the one that is there still works.
    w.trackers.pop(OTHER)
    e = w.switch((OTHER, PHONE))
    w.settings.hours = {"from": time(0), "until": time(0)}
    tracker.disabled_by = None
    await _on_and_away(w, e)
    await _come(w)
    assert w.sent == ["unlock"] and list(w.notices) == [GONE] and _phones(e) == {PHONE: NEAR}


@_day
async def test_what_it_told_is_taken_back_as_the_entry_is_loaded_anew(w, e):
    """The next one does not know of it, and would leave it there for good."""
    await e.async_added_to_hass()
    await _on(w, e, 3)
    await w.poll(locked=False, open=("doorOpenStatusDriver",))
    await w.wait(1900)
    assert "has been unlocked for half an hour" in w.notice
    await e.async_will_remove_from_hass()
    assert w.notices == {}


@_day
async def test_what_changes_while_the_car_is_read_calls_it_off(w, e):
    """Switched off, or set anew, with the look or the command out."""
    await e.async_added_to_hass()

    async def round_the_corner():
        w.is_now(metres=300, km=1000.3)
    for change in (e.async_turn_off, round_the_corner,
                   lambda: _setting(w, "GeelyProximityRadius").async_set_native_value(30)):
        w.is_now()
        await _on_and_away(w, e)
        await w.phone(90)
        await w.phone(25)
        gate = asyncio.Event()

        async def job(fn, gate=gate):
            await gate.wait()
            return fn()
        w.hass.async_add_executor_job = job
        w.places[PHONE] = _at(12)
        w.now += timedelta(seconds=6)
        w.reported(types.SimpleNamespace(data={"entity_id": PHONE, "new_state": w._state(PHONE)}))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        looks, tick = w.looks, next(t[1] for t in w.timers if t[2] is not None)
        w.now += timedelta(seconds=600)
        tick(w.now)
        assert w.looks == looks, "one look at a time"
        await change()
        gate.set()
        await w.settle()
        assert w.sent == []
        w.hass.async_add_executor_job = w._job
        await e.async_turn_off()
    # A look that waits for its turn, or for its answer, as it is switched off.
    w.is_now()
    for waits in (True, False):
        await _on(w, e, 3)
        logic, looks = e._logic, w.looks
        e._check(logic, "unlock", w.now, 0)
        look = next(t[1] for t in w.timers if t[2] is None)
        if waits:
            async with e._busy:
                w._task(look(w.now))
                w._task(e._look_again(logic))
                await asyncio.sleep(0)
                await e.async_turn_off()
            await w.settle()
        else:
            async def off_and_down(fn):
                await e.async_turn_off()
                raise TimeoutError("timed out")
            w.now += timedelta(seconds=60)
            w.hass.async_add_executor_job = off_and_down
            await look(w.now)
            w.hass.async_add_executor_job = w._job
        assert w.looks == looks and w.timers == []
    # The car is on the road before it can be asked where it stands.
    w.places[PHONE] = _at(200)
    await e.async_turn_on()
    gate, wakes = asyncio.Event(), w.wakes
    async with e._busy:
        w.now += timedelta(seconds=5)
        e._hass.async_create_task(e._find_it(e._logic, e._logic.stand))
        await asyncio.sleep(0)
        w.is_now(**ROAD, km=1001)
        w.coordinator.data, w.coordinator.geely_last_successful_contact = w.told(), w.now
        w.listener()
    await w.settle()
    assert w.wakes == wakes and w.settings.report()["car_found"] is False
    await e.async_turn_off()
    # It drives off with the command to lock on its way.
    await w.poll(locked=False)
    await _on(w, e, 4)
    await w.phone(5)
    call = w.hass.services.async_call

    async def drives_meanwhile(*a, **k):
        await call(*a, **k)
        w.now += timedelta(seconds=2)
        w.is_now(**ROAD, km=1002)
        w.coordinator.data, w.coordinator.geely_last_successful_contact = w.told(), w.now
        w.listener()
    w.hass.services.async_call = drives_meanwhile
    await _leave(w)
    assert w.sent == ["lock"] and w.settings.report()["car_found"] is False
    w.hass.services.async_call, w.sent[:] = call, []
    await e.async_turn_off()
    # With the command out: it is on its way, and nothing follows it.
    await w.poll(locked=True)
    await _on_and_away(w, e)
    call = w.hass.services.async_call

    async def off_meanwhile(*a, **k):
        await call(*a, **k)
        if a[0] == "lock":
            await e.async_turn_off()
    w.hass.services.async_call = off_meanwhile
    await _come(w)
    assert (w.sent, w.timers, e.is_on) == (["unlock"], [], False)


@_day
async def test_the_report_names_no_phone_and_no_place(w, _):
    e = _with_bluetooth(w)
    await e.async_added_to_hass()
    w.settings.radius = 40
    assert w.settings.report() == {
        "on": False, "working": False, "radius": 40, "mode": "Unlock and lock", "at_home": False,
        "hours": {"from": "00:00:00", "until": "00:00:00"}, "bluetooth": [1, 0],
        "chosen": 1, "missing": 0, "car_found": False, "known": [], "trail": [], "ways": []}
    await e.async_turn_on()
    r = w.settings.report()
    assert r["known"] == [{"who": 1, "near": None, "linked": None, "asked": 0, "words": 0, "moving": 0,
                           "usual_gap_s": None}] and r["bluetooth"] == [1, 1]
    await _on_and_away(w, e)
    await _come(w)
    r = w.settings.report()
    assert r["known"][0]["near"] is True and r["known"][0]["metres_from_the_car"] == 12, r
    assert [t["asked_for"] for t in r["trail"]] == ["unlock"] and r["trail"][0]["metres"] == 12, r
    assert PHONE not in str(r) and "32.0" not in str(r) and "My car" not in str(r)


def _ways(w):
    return [(way["who"], way["said"]) for way in w.settings.report()["ways"]]


@_day
async def test_the_report_has_what_a_phone_said_on_its_ways(w, _):
    """How often it speaks, how well it knows, how fast it is, and what was made of
    that: what a street shows, and no simulation. For the minutes around each time,
    with no place, and beyond a kilometre only that it is further."""
    e = w.switch((OTHER, PHONE))
    await _on(w, e, 3)
    for metres in (4, 12):
        await w.phone(metres, after=100)
    await w.phone(5000, OTHER, after=0, accuracy=20)
    assert _ways(w) == [], "it was there to begin with, and the other one is not coming"
    for metres, accuracy in ((20, 5), (55, 40), (85, 5)):
        await w.phone(metres, after=100, accuracy=accuracy)
    assert _ways(w) == [], "85 m, but for five, is not yet 80 m away"
    await w.phone(110, after=30, speed=None)
    left = ["-230 s: 20 m, +-5, 1 m/s: near", "-130 s: 55 m, +-40, 1 m/s: in between",
            "-30 s: 85 m, +-5, 1 m/s: leaves, 2 of 2", "+0 s: 110 m, +-8: far, 1 of 2"]
    assert _ways(w) == [(2, left)] and w.settings.report()["ways"][0]["at"] == w.now.isoformat()
    for n in range(6):
        await w.phone(250 + n, after=60, speed=0)
    (_, said), = _ways(w)
    assert len(said) == 9 and said[-1] == "+300 s: 254 m, +-8, 0 m/s: far, 2 of 2", said
    # And back, by one word every five seconds: a dozen up to there, twenty in all.
    for metres in (*range(249, 0, -7), *(1, 2) * 5):
        await w.phone(metres, after=5)
    _, (who, said) = _ways(w)
    assert who == 2 and len(said) == 20 and said[0] == "-55 s: 102 m, +-8, 1 m/s: far, 2 of 2", said
    assert said[10:13] == ["-5 s: 32 m, +-8, 1 m/s: in between", "+0 s: 25 m, +-8, 1 m/s: near, 1 of 2",
                           "+5 s: 18 m, +-8, 1 m/s: near, 2 of 2"] and w.sent == ["unlock"], said
    # The other one, from afar, each time to the car and away again.
    await w.phone(4000, OTHER, after=60)
    await w.phone(10, OTHER, after=60)
    assert _ways(w)[2] == (1, ["-60 s: over 1 km, +-8, 1 m/s: far, 1 of 2",
                              "+0 s: 10 m, +-8, 1 m/s: near, but not from far away lately"])
    for _ in range(6):
        await w.phone(200, OTHER, after=60)
        await w.phone(5, OTHER, after=60)
    assert [who for who, _ in _ways(w)] == [1] * 10, "the last ten"
    report = w.settings.report()
    known = sorted((p["who"], p["words"], p["moving"], p["usual_gap_s"]) for p in report["known"])
    assert known == [(1, 15, 15, 60), (2, 59, 52, 5)], known
    assert {v["who"] for v in report["trail"]} == {1, 2} and load("diagnostics")._clean(report) == report


@_day
async def test_the_ways_of_phones_that_rode_along(w, _):
    """The car is found some seconds after it came to stand, and who got out has left
    by then: that is a way from the car, too, and one of somebody who was fetched
    on the road. Each has its own words, by the place where the car stood then.
    Driving off is none, though the car is there still by the last that was read."""
    w.settings.radius = 60
    e = w.switch((PHONE, OTHER))
    await _on(w, e, 3)
    await w.phone(3000, OTHER)
    await w.phone(5, after=10)
    await w.phone(300, after=30, speed=14)
    await w.phone(900, after=60, speed=0)        # a red light
    await w.poll(metres=5000, km=1005, **ROAD)
    for metres in (2000, 3500, 4990):
        await w.phone(metres, after=60, speed=14)
    await w.phone(4995, OTHER, after=0, speed=14)
    assert _ways(w) == []
    await w.poll(metres=5000, km=1005.1, locked=False)
    await w.phone(5030, after=2)
    await w.wait(60)
    await w.phone(5100, after=1)
    assert _ways(w) == [], "100 m are not yet 50 beyond a radius of 60"
    await w.phone(5120, after=5)
    await w.phone(5130, OTHER, after=5)
    await w.phone(5140, after=5)
    ways = [(1, ["-129 s: over 1 km, +-8, rides: the car is not found", "-69 s: 10 m, +-8, rides: the car is not found",
                 "-66 s: 30 m, +-8, 1 m/s: the car is not found", "-5 s: 100 m, +-8, 1 m/s: leaves, 2 of 2",
                 "+0 s: 120 m, +-8, 1 m/s: far, 1 of 2", "+10 s: 140 m, +-8, 1 m/s: far, 2 of 2"]),
            (2, ["-74 s: 5 m, +-8, rides: the car is not found", "+0 s: 130 m, +-8, 1 m/s: leaves, 2 of 2"])]
    assert [(who, said[-6:]) for who, said in _ways(w)] == ways, _ways(w)
    await w.poll(metres=9000, km=1010, **ROAD)
    await w.poll(metres=9000, km=1010.1)
    await w.phone(9010, after=400, speed=0)
    assert [(who, said[-6:]) for who, said in _ways(w)] == ways, "from where the car stood"


@_day
async def test_who_comes_in_the_car_did_not_walk_to_it(w, _):
    """Fetched on the road, and back to where the car stood before. Nor did somebody
    who is far away all the time."""
    e = w.switch((PHONE, OTHER))
    await _on_and_away(w, e)
    await w.poll(metres=3000, km=1003, **ROAD)
    await w.phone(3000, after=60, speed=14)
    await w.phone(9000, OTHER)
    await w.poll(metres=0, km=1006, locked=False)
    await w.wait(60)
    assert w.settings.report()["car_found"] is True
    await w.phone(3, after=5, speed=0)
    await w.phone(9010, OTHER)
    assert _ways(w) == []


def test_how_often_a_phone_speaks_is_while_its_owner_is_about():
    """Not at night, not on the road, and not the same place again."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    g = load("proximity_logic")
    p, start = g.Proximity(30), datetime(2026, 12, 30, tzinfo=timezone.utc)
    for seconds, metres in ((0, 0), (60, 80), (120, 160), (30000, 170), (30060, 5000), (30150, 5080), (30210, 5080)):
        p.report("a", g.Fix(LAT + metres * METRE, LON, 8, 1), start + timedelta(seconds=seconds))
    assert list(p.phones["a"].gaps) == [60, 60, 90] and p.phones["a"].usual_gap() == 60


@_day
async def test_the_report_says_why_the_car_stays_shut(w, e):
    """All that keeps it so looks the same from the street."""
    async def come(*words, **more):
        for metres in words:
            await w.phone(metres, **more)
        return e._logic.phones[PHONE].view
    await _on(w, e, 200, speed=None)
    assert await come(201, 199, 90, 25, 12, speed=None) == "near, but no walk"
    await _go_away(w)
    assert await come(90) == "far, 2 of 2" and await come(35) == "in between"
    assert await come(25, speed=6) == "near, but too fast"
    assert await come(20) == "near, 1 of 2" and await come(20) == "near, but the same again"
    assert await come(200, 200) == "away, the same again" and await come(60) == "away"
    w.home = {"latitude": LAT, "longitude": LON, "radius": 100}
    await w.poll(locked=True)
    await _go_away(w)
    assert await come(90, 25) == "near, but it only locks" and await come(12) == "near"
    w.home = None
    w.settings.mode = "Lock only"
    await e.async_turn_on()
    await w.wait(60)
    await _go_away(w)
    assert await come(90, 25) == "near, but it only locks"
    w.settings.mode = "Unlock and lock"
    await e.async_turn_on()
    await w.wait(60)
    assert await come(24) == "near" and await come(60) == "leaves, 1 of 2"
    await w.phone(70, accuracy=30)
    await e.async_turn_on()
    await w.wait(60)
    assert await come(60, 62) == "away" and await come(25) == "near, but not from far away lately"
    await _on(w, e, 90)
    for metres in (91, 92, 93):
        await w.phone(metres, after=100)
    assert await come(95, 25) == "near, but it stays hereabouts"
    await w.poll(metres=300, km=1001, position={"posCanBeTrusted": "false"})
    assert await come(320) == "the car is not found" and w.sent == []


# ----------------------------------------------- where it is wired in ---

MODULES = ("proximity", "proximity_logic", "proximity_settings")


class _Entry:
    entry_id = "e1"
    data = {"vin": "V", "platform": "legacy"}

    def __init__(self, phones=None, **more):
        self.options = {**({} if phones is None else {"proximity_phones": phones}), **more}


def _built(platform, phones):
    """The unique ids a platform builds for a car, the coordinator a stand-in."""
    from test_command_entities import _bundle, _status as status
    hass, b = _bundle(status())
    b["coordinator"].config_entry = _Entry(phones)
    hass.states = types.SimpleNamespace(get=lambda who: None)
    built = []
    asyncio.run(load(platform).async_setup_entry(hass, _Entry(phones), lambda new: built.extend(new)))
    return {e.unique_id.split("_", 2)[-1]: e for e in built}, b


def test_none_of_it_is_there_for_who_did_not_ask():
    """No phone chosen: no entity, and the module that does the work is not
    even loaded for that car."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    for platform, ids in (("switch", {"sw_proximity_lock", "sw_proximity_at_home"}), ("number", {"num_proximity_radius"}),
                          ("select", {"sel_proximity_mode"}), ("time", {"time_proximity_from", "time_proximity_until"})):
        kept = {n: sys.modules.pop(f"geely_connect.{n}", None) for n in MODULES}
        try:
            for none in (None, []):
                built, b = _built(platform, none)
                assert not ids & set(built) and "proximity" not in b, platform
                assert not {f"geely_connect.{n}" for n in MODULES} & set(sys.modules)
        finally:
            sys.modules.update({f"geely_connect.{n}": mod for n, mod in kept.items() if mod is not None})
        built, b = _built(platform, [PHONE])
        assert ids <= set(built), (platform, set(built))
        for i in ids:
            assert built[i].entity_category == "config" and built[i].should_poll is False, i
            assert built[i]._settings is b["proximity"]
    switch = _built("switch", [PHONE])[0]["sw_proximity_lock"]
    assert switch.is_on is False
    assert switch._unrecorded_attributes == {"working", "phones", "last_action", "last_action_at"}


def test_an_entry_without_phones_loses_the_entities_and_nothing_else():
    if not have_homeassistant():
        skip("homeassistant not installed")
    from test_init_lifecycle import _EntityRegistry, _er_module, _mod, _Patched
    m = _mod()
    ours = {"switch.a": "geely_V_sw_proximity_lock", "switch.b": "geely_V_sw_proximity_at_home", "number.a": "geely_V_num_proximity_radius",
            "select.a": "geely_V_sel_proximity_mode", "time.a": "geely_V_time_proximity_from",
            "time.b": "geely_V_time_proximity_until", "time.c": "geely_V_time_scheduled_charging_end",
            "lock.a": "geely_V_lock"}
    rows = [types.SimpleNamespace(entity_id=e, unique_id=u, platform="geely_connect") for e, u in ours.items()]
    for phones, gone in ((None, ["number.a", "select.a", "switch.a", "switch.b", "time.a", "time.b"]), ([PHONE], [])):
        reg = _EntityRegistry([])
        with _Patched(m, er=_er_module(reg, per_entry=rows)):
            m._purge_unserved_entities(object(), _Entry(phones), object())
        assert sorted(reg.removed) == gone, phones


def test_the_phones_of_v1_72_0_are_kept_by_their_registry_ids():
    """It had them by their entity ids. Written once, and without a reload."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    m = load("__init__")

    class Hass:
        data = {"entity_registry": _registry(_tracker(PHONE, "1"))}
        config_entries = types.SimpleNamespace(
            async_update_entry=lambda entry, options: (setattr(entry, "options", options), written.append(options)))
    hass = Hass()
    for phones, keeps, times in (([PHONE, "device_tracker.gone"], ["1", "device_tracker gone"], 1), (["1"], ["1"], 0),
                                 (None, None, 0), ([], [], 0)):
        entry, written = _Entry(phones, poll_mode="eco"), []
        for _ in range(2):
            m._keep_phones_by_id(hass, entry)
        assert entry.options.get("proximity_phones") == keeps and len(written) == times, phones
        assert entry.options["poll_mode"] == "eco"
    # Another phone that comes by the name of the one that was gone is not it.
    entry = _Entry([PHONE, "device_tracker.gone"])
    m._keep_phones_by_id(hass, entry)
    Hass.data["entity_registry"] = _registry(_tracker(PHONE, "1"), _tracker("device_tracker.gone", "2"))
    m._keep_phones_by_id(hass, entry)
    assert entry.options["proximity_phones"] == ["1", "device_tracker gone"]


PAIRED = {"paired_devices": ["11:22:33:44:55:66 (My car)", "11:22:33:44:55:67"], "connected_paired_devices": []}


def _registry(*trackers):
    """An entity registry that has these phones, by their entity ids and its own."""
    return types.SimpleNamespace(async_get=lambda one: next(
        (t for t in trackers if one in (t.entity_id, t.id)), None))


def _options(entry, *trackers):
    """The options of an entry: what answers them, and their first page."""
    from test_config_flow import _flow
    cf, flow = _flow()
    flow.hass.data = {"entity_registry": _registry(*trackers)}
    flow.hass.states = types.SimpleNamespace(get=lambda e: types.SimpleNamespace(attributes=PAIRED))
    entry.data = {**entry.data, "pressure_unit": "psi"}
    opts = cf.GeelyIntlOptionsFlow()
    opts.handler, opts.hass = entry.entry_id, flow.hass
    flow.hass.config_entries.async_get_known_entry = lambda _id: entry
    opts.async_show_form = flow.async_show_form
    opts.async_show_menu = lambda **kw: {"type": "menu", **kw}
    opts.async_create_entry = lambda **kw: {"type": "create_entry", **kw}
    return opts, asyncio.run(opts.async_step_init(None))["data_schema"]


REST = {"poll_mode": "normal", "pressure_unit": "psi", "full_exposure": False}


def _beta_page(entry, *trackers):
    """The page behind the box for beta features and the yes to it."""
    opts, schema = _options(entry, *trackers)
    said = asyncio.run(opts.async_step_init(schema({**REST, "beta_features": True})))
    assert said["type"] == "menu" and said["menu_options"] == ["beta", "beta_no"], said
    return opts, asyncio.run(opts.async_step_beta(None))["data_schema"]


def test_what_is_still_being_tested_is_shown_to_who_asked_for_it():
    """Nobody comes by Proximity Lock through a slip: there is a box for it, a
    question whether that is meant, and only then its settings."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    mine = _tracker(PHONE, "1")
    mine.device_id = None
    said_yes = {"beta_features": True}
    for phones, more, ticked, asked in ((None, {}, False, True), (None, said_yes, True, False), (["1"], said_yes, True, False),
                                        (["1"], {}, True, True), (None, {"beta_features": False}, False, True)):
        entry = _Entry(phones, **more)
        opts, schema = _options(entry, mine)
        assert not any("proximity" in str(k) for k in schema.schema), "not a word of it on the first page"
        rest = schema(REST)
        assert rest["beta_features"] is ticked, (phones, more)
        # Not ticked, or not any more: nothing of it is kept.
        saved = asyncio.run(opts.async_step_init({**rest, "beta_features": False}))
        assert saved["type"] == "create_entry" and saved["data"] == {**rest, "beta_features": False}, saved
        said = asyncio.run(opts.async_step_init({**rest, "beta_features": True}))
        for step in (said["step_id"], *said.get("menu_options", ())):
            assert callable(getattr(opts, f"async_step_{step}")), "Home Assistant refuses a page without one"
        if asked:
            assert (said["step_id"], said["menu_options"]) == ("beta_ask", ["beta", "beta_no"])
            no = asyncio.run(opts.async_step_beta_no(None))
            assert no["data"] == {**rest, "beta_features": False}
            asyncio.run(opts.async_step_init({**rest, "beta_features": True}))
            said = asyncio.run(opts.async_step_beta(None))
        assert said["step_id"] == "beta" and [str(k) for k in said["data_schema"].schema] == [
            "proximity_phones", "commands_in_turn", "session_renewal"]
        saved = asyncio.run(opts.async_step_beta({"proximity_phones": [PHONE]}))
        since = saved["data"].pop("proximity_since", None)
        assert saved["data"] == {**rest, "beta_features": True, "proximity_phones": ["1"]} and (since is None) is bool(phones)
        assert asyncio.run(opts.async_step_beta({}))["data"] == {**rest, "beta_features": True}, "and no phone is one, too"


def test_the_further_beta_features_have_a_tick_each_and_start_off():
    if not have_homeassistant():
        skip("homeassistant not installed")
    both = {"commands_in_turn", "session_renewal"}
    for data, offered in (({}, both), ({"region": "NA"}, both), ({"region": "AE"}, both), ({"region": None}, both),
                          ({"region": "APAC"}, {"commands_in_turn"}), ({"region": "apac"}, {"commands_in_turn"}),
                          ({"platform": "zeekr"}, {"commands_in_turn"})):
        entry = _Entry(beta_features=True)
        entry.data = {**entry.data, **data}
        opts, schema = _options(entry)
        first = schema({k: v for k, v in REST.items()})
        assert not both & first.keys(), "not a word of them on the first page"
        page = asyncio.run(opts.async_step_init({**first, "beta_features": True}))["data_schema"]
        assert page({}) == dict.fromkeys(offered, False), data
        saved = asyncio.run(opts.async_step_beta(page({"commands_in_turn": True})))["data"]
        assert saved["commands_in_turn"] is True and not saved.get("session_renewal"), "one is not the other"
        # Ticked it stays, until the box is unticked for all of them.
        entry.options = saved
        opts, schema = _options(entry)
        again = asyncio.run(opts.async_step_init({**schema(REST)}))["data_schema"]
        assert again({})["commands_in_turn"] is True
        assert not both & asyncio.run(opts.async_step_init({**schema(REST), "beta_features": False}))["data"].keys()


def test_when_the_phones_were_chosen_is_kept_as_long_as_there_are_any():
    """Of an entity that is gone Home Assistant remembers the last state for a week:
    what it was before the phones were chosen is of another time."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    mine, other = _tracker(PHONE, "1"), _tracker(OTHER, "2")
    mine.device_id = other.device_id = None

    def saved(entry, *phones):
        opts, schema = _options(entry, mine, other)
        asyncio.run(opts.async_step_init(schema({**REST, "beta_features": True})))
        return asyncio.run(opts.async_step_beta({"proximity_phones": list(phones)} if phones else {}))["data"]
    before = datetime.now(timezone.utc)
    first = saved(_Entry(beta_features=True), PHONE)
    assert before <= datetime.fromisoformat(first["proximity_since"]) <= datetime.now(timezone.utc)
    assert saved(_Entry(**first), OTHER)["proximity_since"] == first["proximity_since"], "another phone is no new beginning"
    assert "proximity_since" not in saved(_Entry(**first)), "nor is there one without"
    assert "proximity_since" not in saved(_Entry(["1"]), OTHER), "in v1.72.0 nobody wrote it down, and it goes on as it was"


def test_nothing_of_before_the_phones_were_chosen_is_remembered():
    """The box unticked and ticked again: Proximity Lock begins switched off, and by
    the settings that it begins with, not by those of last time."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    from homeassistant.core import State
    from homeassistant.helpers.restore_state import RestoreEntity
    was = datetime(2026, 12, 30, 8, 0, tzinfo=timezone.utc)
    real = RestoreEntity.async_get_last_state
    states = {"sw_proximity_lock": "on", "sw_proximity_at_home": "on", "sel_proximity_mode": "Unlock only",
              "time_proximity_from": "07:00:00", "time_proximity_until": "09:30:00", "num_proximity_radius": "200"}

    async def last(self):
        return State("x.y", states[self.unique_id[len("geely_V_"):]], last_updated=was)

    async def nothing(self):
        return None

    async def number(self):
        return types.SimpleNamespace(native_value=200)
    for since, begins_anew, last in (
            (None, False, last), (was - timedelta(seconds=1), False, last), (was + timedelta(seconds=1), True, last),
            (was, True, nothing), (None, True, nothing)):
        w = _World()
        w.coordinator.config_entry.options = {"proximity_since": since.isoformat()} if since else {}

        async def run(w=w, begins_anew=begins_anew):
            with w.patched():
                s, b = w.s, w.bundle
                lock = w.p.GeelyProximityLock(w.hass, b, [PHONE], [])
                entities = [lock, s.GeelyProximityAtHome(b), s.GeelyProximityMode(b), s.GeelyProximityHour(b, "from"),
                            s.GeelyProximityHour(b, "until"), s.GeelyProximityRadius(b)]
                for e in entities:
                    e.async_write_ha_state = lambda: None
                    await e.async_added_to_hass()
                now = b["proximity"]
                is_now = (lock.is_on, now.at_home, now.mode, *now.hours.values(), now.radius)
                assert is_now == ((False, False, "Unlock and lock", time(0), time(0), 10) if begins_anew else (
                    True, True, "Unlock only", time(7), time(9, 30), 200)), (since, is_now)
        RestoreEntity.async_get_last_state = last
        old, w.s.RestoreNumber.async_get_last_number_data = w.s.RestoreNumber.async_get_last_number_data, number
        try:
            asyncio.run(run())
        finally:
            RestoreEntity.async_get_last_state, w.s.RestoreNumber.async_get_last_number_data = real, old


def test_nothing_is_changed_before_the_last_page_is_saved():
    """The tires' unit is set in the entity registry, at once."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    opts, schema = _options(_Entry())
    done, module = [], sys.modules[type(opts).__module__]
    real, module._apply_pressure_unit = module._apply_pressure_unit, lambda hass, entry, unit: done.append(unit)
    try:
        asyncio.run(opts.async_step_init(schema({**REST, "pressure_unit": "bar", "beta_features": True})))
        asyncio.run(opts.async_step_beta(None))
        assert done == []
        saved = asyncio.run(opts.async_step_beta({}))
        assert done == ["bar"] and saved["data"]["pressure_unit"] == "bar"
    finally:
        module._apply_pressure_unit = real


def test_the_pages_of_the_beta_have_their_words():
    """All that the frontend looks for: the box, the question and both its answers,
    and the fields behind them."""
    root = os.path.dirname(load("const").__file__)
    for name in ("strings.json", "translations/en.json"):
        with open(os.path.join(root, name), encoding="utf-8") as f:
            step = json.load(f)["options"]["step"]
        assert "own risk" in step["init"]["data"]["beta_features"] and step["init"]["data_description"]["beta_features"]
        assert set(step["beta_ask"]["menu_options"]) == {"beta", "beta_no"} and step["beta_ask"]["title"]
        assert "at your own risk" in step["beta_ask"]["description"] and "Proximity Lock" in step["beta_ask"]["description"]
        fields = {"proximity_phones", "proximity_bluetooth", "commands_in_turn", "session_renewal"}
        assert set(step["beta"]["data"]) == set(step["beta"]["data_description"]) == fields
        assert not fields & set(step["init"]["data"]) and "roximity" not in str(step["init"]), "nor on the first page"
        assert all("(beta)" in step["beta"]["data"][f] for f in ("commands_in_turn", "session_renewal"))


def test_the_options_form_offers_the_app_s_own_phones():
    """Not a person, which has no speed and can be two devices in two places,
    nor the cars' own trackers."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    mine, other = _tracker("device_tracker.new_name", "1"), _tracker(OTHER, "2")
    mine.device_id = other.device_id = None      # and so no Bluetooth sensor
    opts, schema = _beta_page(_Entry(["1", "gone"]), mine, other)
    field = next(k for k in schema.schema if str(k) == "proximity_phones")
    assert field.description == {"suggested_value": ["device_tracker.new_name"]}, "by the id it has now"
    config = schema.schema[field].config
    assert config["multiple"] is True and config["filter"] == [{"integration": "mobile_app", "domain": ["device_tracker"]}]
    # Emptied, the form can leave the field out: then there is no phone any more.
    assert "proximity_phones" not in schema({})
    saved = asyncio.run(opts.async_step_beta(schema({"proximity_phones": [mine.entity_id, OTHER, OTHER]})))
    assert saved["data"]["proximity_phones"] == ["1", "2"], "by what a rename leaves alone, and once each"


def test_the_car_s_bluetooth_is_asked_for_where_a_phone_tells():
    """Nobody else sees the field: not without a phone, nor with an iPhone."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    p = load("proximity")
    sensor = types.SimpleNamespace(platform="mobile_app", unique_id="hook_bluetooth_connection", entity_id=LINK, domain="sensor")
    registry = types.SimpleNamespace(async_get={PHONE: types.SimpleNamespace(device_id="d")}.get)
    old = p.er
    try:
        for phones, stored, on_it, offers in (
                (None, None, [sensor], None), ([PHONE], None, [], None), ([OTHER], None, [sensor], None),
                ([PHONE], None, [sensor], ["11:22:33:44:55:67", "My car"]),
                ([PHONE], ["Old car"], [], ["Old car"]),
                ([PHONE], ["Old car"], [sensor], ["11:22:33:44:55:67", "My car", "Old car"])):
            p.er = types.SimpleNamespace(async_get=lambda hass: registry, async_entries_for_device=lambda r, d, on_it=on_it: on_it)
            entry = _Entry(phones, **({"proximity_bluetooth": stored} if stored else {}))
            opts, schema = _beta_page(entry)
            field = next((k for k in schema.schema if str(k) == "proximity_bluetooth"), None)
            assert (field is not None) is (offers is not None), (phones, stored)
            if field is not None:
                assert schema.schema[field].config["options"] == offers and field.description == {"suggested_value": stored or []}
                assert "proximity_bluetooth" not in schema({})
                saved = asyncio.run(opts.async_step_beta(schema({"proximity_bluetooth": offers[:1]})))
                assert saved["data"]["proximity_bluetooth"] == offers[:1]
    finally:
        p.er = old


def test_how_long_ago_the_car_was_asked_for_its_place():
    api = load("api")
    trail = api.CommandTrail()
    assert trail.position_asked_ago() is None
    trail._position_asked = api.time.monotonic() - 7
    assert 7 <= trail.position_asked_ago() < 60


def test_a_diagnostics_report_says_what_it_did_and_names_nobody():
    if not have_homeassistant():
        skip("homeassistant not installed")
    diag = load("diagnostics")
    entry = _Entry(["device_tracker.anna_s_phone"], proximity_bluetooth=["Anna's car"])
    settings = types.SimpleNamespace(report=lambda: {"on": True, "trail": [{"asked_for": "unlock", "metres": 12}]})
    for bundle, says in (({"proximity": settings}, settings.report()), ({}, {})):
        hass = types.SimpleNamespace(data={"geely_connect": {"e1": bundle}})
        r = asyncio.run(diag.async_get_config_entry_diagnostics(hass, entry))
        assert r["proximity"] == says and "anna" not in str(r).lower(), r["proximity"]
