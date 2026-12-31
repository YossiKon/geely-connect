"""The order in which a car is sent its commands (#137).

The gateway refuses a command with 8070 - "the last request has not yet been
executed" - while the car has not carried out the one before it, and drops what
it refuses. Those for the cabin wait their turn and are sent again; the others
go ahead of them. The entities here talk to a stand-in for that gateway, on an
event loop whose clock jumps to the next thing due, so a minute of waiting takes
no time.
"""
import asyncio
import contextlib
import types

from conftest import have_homeassistant, load
from run import skip
from test_command_entities import (
    _bundle, _patched, _quiet, _RefreshRec, _seat, _status,
)

BUSY = "The last request has not yet been executed, please send the command later!"
PLATFORMS = ("switch", "select", "climate", "lock", "cover", "button")


class _Loop(asyncio.SelectorEventLoop):
    """Its clock starts at 0 and skips the waits."""

    now = 0.0

    def time(self):
        return self.now

    def _run_once(self):
        if not self._ready and self._scheduled:
            self.now = max(self.now, self._scheduled[0].when())
        super()._run_once()


class _Gateway:
    """The api of one car, which takes `needs` seconds over a command. Every
    call goes on record: when, what, and whether it was taken."""

    round_trip = 1.0

    def __init__(self, loop, needs):
        self.loop, self.needs = loop, needs
        self.busy_until = float("-inf")
        self.calls = []
        self.sent = []                 # what the taken ones said, whole
        self.fail = None

    def _asked(self, what, *whole):
        now = self.loop.time()
        if self.fail is not None:
            self.calls.append((now, what, "failed"))
            raise self.fail
        if now < self.busy_until:
            self.calls.append((now, what, "busy"))
            raise load("api").GeelyControlError("8070", BUSY)
        self.busy_until = now + (self.needs.pop(0) if isinstance(self.needs, list) else self.needs)
        self.calls.append((now, what, "taken"))
        self.sent.append(whole)
        return {"code": "1000"}

    def control(self, service_id, parameters=None, command="start", duration=0):
        last = (parameters or [{"value": ""}])[-1]["value"]
        return self._asked(f"{service_id} {command} {last}", service_id, command,
                           [(p["key"], p["value"]) for p in parameters or ()])

    def rapid_climate(self, *, vlt, **_):
        return self._asked("rapid cooling" if vlt else "rapid warming")

    def without_secrets(self, text):
        return str(text)

    def taken(self):
        return [what for _, what, how in self.calls if how == "taken"]

    def tries(self, what):
        return [(t, how) for t, said, how in self.calls if said.startswith(what)]


def _car(loop, needs, in_turn=True):
    """A car: its gateway, and its entities by name."""
    api = _Gateway(loop, needs)
    hass, b = _bundle(_status(climate={"drvHeatSts": "0", "steerWhlHeatingSts": "2"}), api=api)
    b["coordinator"].geely_in_turn = in_turn

    async def job(fn, *args):
        await asyncio.sleep(api.round_trip / 2)
        try:
            return fn(*args)
        finally:
            await asyncio.sleep(api.round_trip / 2)

    hass.async_add_executor_job = job
    sw, sel, climate, lock, cover, button = (load(n) for n in PLATFORMS)
    named = {spec[0]: spec for spec in button.SIMPLE_BUTTONS}

    def pressed(key):
        name, icon, service, params = named[key][1:5]
        return _quiet(button.GeelyTelematicsButton(hass, b, key, name, icon, service, params))

    return api, {
        "coordinator": b["coordinator"],
        "climate": _quiet(climate.GeelyClimate(hass, b)),
        "driver": _seat(sel, hass, b, "seat_heat_driver"),
        "driver_vent": _seat(sel, hass, b, "seat_vent_driver"),
        "passenger": _seat(sel, hass, b, "seat_heat_passenger"),
        "wheel": _quiet(sw.GeelySteeringWheelHeatSwitch(hass, b)),
        "defrost": _quiet(sw.GeelyDefrostSwitch(hass, b)),
        "air": _quiet(sw.GeelyGCleanSwitch(hass, b)),
        "vent": _quiet(sw.GeelyWindowVentilationSwitch(hass, b)),
        "lock": _quiet(lock.GeelyLock(hass, b)),
        "windows": _quiet(cover.GeelyWindows(hass, b)),
        "sunroof": _quiet(cover.GeelySunroof(hass, b)),
        "sunshade": _quiet(cover.GeelySunshade(hass, b)),
        "trunk": pressed("unlock_trunk"), "find": pressed("find_car"),
    }


def _drive(needs, story, **as_set):
    """Run `story(api, car)` against a car that takes `needs` seconds over a
    command, and hand back its result."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    loop, rec = _Loop(), _RefreshRec()

    async def main():
        return await story(*_car(loop, needs, **as_set))

    try:
        with contextlib.ExitStack() as put_back:
            for name in PLATFORMS:
                if hasattr(load(name), "schedule_refresh"):
                    put_back.enter_context(_patched(load(name), schedule_refresh=rec))
            put_back.enter_context(_patched(load("climate"), time=types.SimpleNamespace(
                time=loop.time, monotonic=lambda: 1000 + loop.time())))
            return loop.run_until_complete(asyncio.wait_for(main(), 600))
    finally:
        loop.close()


async def _all(*calls):
    """As Home Assistant runs a scene, or one action on several entities: all
    at once. What each came back with."""
    return [None if e is None else str(e) for e in
            await asyncio.gather(*calls, return_exceptions=True)]


def _later(seconds, call):
    async def wait():
        await asyncio.sleep(seconds)
        return await call()
    return wait()


def test_unless_its_owner_asked_for_it_every_command_goes_out_at_once_and_once():
    """A beta feature: without it all is as it was. Nothing waits for another,
    nothing is sent again, and the car's own words come back."""
    async def story(api, car):
        said = await _all(*_scene(car), car["defrost"].async_turn_on(), car["air"].async_turn_on(),
                          car["driver_vent"].async_select_option("Low"), car["lock"].async_lock(),
                          car["windows"].async_close_cover(), car["sunroof"].async_close_cover(),
                          car["vent"].async_turn_off(), car["trunk"].async_press(), car["find"].async_press())
        asked = len(api.calls)
        presets = await _all(car["climate"].async_set_preset_mode("Rapid Warming"))
        return api, said, asked, presets, asyncio.get_running_loop().time()

    api, said, asked, presets, took = _drive(1000, story, in_turn=False)
    assert asked == len(said) == 13 and len(api.calls) == 14, api.calls
    assert {t for t, _, _ in api.calls[:asked]} == {.5}, "one of them waited"
    assert api.taken() == ["RCE_2 start 24.0"] and took == 2, (api.calls, took)
    assert said[0] is None and all(BUSY in s for s in said[1:] + presets), said

    async def on_the_way(api, car):
        """A temperature on its way is not the number of a start beside it."""
        await _all(car["climate"].async_set_temperature(temperature=25), car["climate"].async_turn_on())
        return api

    api = _drive(0, on_the_way, in_turn=False)
    assert api.taken() == ["RCE_2 start 25.0", "RCE_2 start 22.0"], api.calls


def test_a_start_whose_answer_comes_late_brings_no_older_number_back():
    """HomeKit asks for on and for a number in two calls at once, and a climate that
    is put back as it was is off at a number. What was set last is what holds."""
    async def story(api, car, **asked):
        climate, waits = car["climate"], iter((3, .2))

        async def job(fn, *args):
            answer, wait = fn(*args), next(waits)
            await asyncio.sleep(wait)
            return answer
        climate._hass.async_add_executor_job = job
        said = await _all(climate.async_turn_on(), _later(.1, lambda: climate.async_set_temperature(**asked)))
        return said, climate.target_temperature

    for in_turn in (False, True):
        for asked in ({"temperature": 25}, {"temperature": 20, "hvac_mode": "off"}):
            said, number = _drive(0, lambda api, car: story(api, car, **asked), in_turn=in_turn)
            assert said == [None, None] and number == asked["temperature"], (in_turn, asked, said, number)


# ------------------------------------------------------------ the cabin's line ---

def _scene(car):
    return (car["climate"].async_set_temperature(temperature=24),
            car["driver"].async_select_option("High"),
            car["passenger"].async_select_option("Low"),
            car["wheel"].async_turn_on())


def test_a_scene_of_four_reaches_the_car_whole_and_in_order():
    """It lost three of the four: they came while the car was at the first."""
    async def story(api, car):
        return api, await _all(*_scene(car)), asyncio.get_running_loop().time()

    for needs, longest in ((4, 20), (6, 30), (12, 60)):
        api, said, took = _drive(needs, story)
        assert said == [None] * 4, (needs, said)
        assert api.taken() == ["RCE_2 start 24.0", "RCE_2 start front-left",
                               "RCE_2 start front-right", "RCE_2 start steering_wheel"], api.calls
        assert took <= longest, (needs, took)


def test_a_car_that_has_to_wake_up_gets_the_whole_scene():
    """The first command can take it more than a minute (72 seconds in one report),
    and a minute from when all were asked for was over before the others had their
    turn. What goes ahead of the line shows as well that the car takes commands."""
    async def story(api, car):
        return api, await _all(*_scene(car))

    for first in (40, 72):
        api, said = _drive([first, 9, 9, 9], story)
        assert said == [None] * 4 and len(api.taken()) == 4, (first, said, api.calls)

    async def with_the_windows(api, car):
        return api, await _all(*_scene(car), _later(30, car["windows"].async_open_cover))

    api, said = _drive([28, 72, 4, 4, 4], with_the_windows)
    assert said == [None] * 5 and api.calls[-1][0] > 90, (said, api.calls)


def test_a_refused_command_goes_again_before_the_one_behind_it():
    async def story(api, car):
        await car["climate"].async_turn_on()
        await _all(car["wheel"].async_turn_on(), car["driver"].async_select_option("High"))
        return api

    api = _drive(6, story)
    assert [(what, how) for _, what, how in api.calls][1:] == [
        ("RCE_2 start steering_wheel", "busy"), ("RCE_2 start steering_wheel", "taken"),
        ("RCE_2 start front-left", "busy"), ("RCE_2 start front-left", "taken")], api.calls


def test_an_off_goes_out_in_the_place_of_its_start():
    """It does not go to the end of the line. The start is not sent and says
    nothing, as its owner has changed their mind."""
    async def story(api, car):
        await car["driver"].async_select_option("High")
        warm = asyncio.ensure_future(car["climate"].async_set_temperature(temperature=26))
        await asyncio.sleep(4)                      # refused once by now
        wheel = asyncio.ensure_future(car["wheel"].async_turn_on())
        seat = asyncio.ensure_future(car["passenger"].async_select_option("Low"))
        air = asyncio.ensure_future(car["air"].async_turn_on())
        await asyncio.sleep(0.1)
        at = asyncio.get_running_loop().time()
        said = await _all(car["passenger"].async_select_option("Off"), car["wheel"].async_turn_off(),
                          car["climate"].async_turn_off(), warm, wheel, seat, air)
        return api, said, at, car["climate"]

    api, said, at, climate = _drive(6, story)
    assert api.taken() == ["RCE_2 start front-left", "RCE_2 stop 22.0",
                           "RCE_2 stop steering_wheel", "RCE_2 stop front-right",
                           "RCC_2 start cabin"], api.calls
    assert said == [None] * 7, said
    assert api.tries("RCE_2 stop 22.0")[0][0] <= at + 3.5, "the Off waited out the start's pause"
    assert climate.target_temperature == 22.0, "the start that was not sent left its number"


def test_a_start_goes_behind_what_was_asked_for_before_it():
    """What the car was asked for last is what it ends on: a seat heated, then
    cooled, then heated again a little less."""
    async def story(api, car):
        await car["air"].async_turn_on()
        return api, await _all(car["driver"].async_select_option("High"),
                               _later(.1, lambda: car["driver_vent"].async_select_option("High")),
                               _later(.2, lambda: car["driver"].async_select_option("Low")))

    api, said = _drive(4, story)
    assert said == [None] * 3 and api.sent[1:] == [
        ("RCE_2", "start", [("rce.level", "3"), ("rce.ventilation", "front-left")]),
        ("RCE_2", "start", [("rce.level", "1"), ("rce.heat", "front-left")])], (said, api.sent)


def test_what_a_dropped_command_asked_for_is_not_shown():
    async def story(api, car):
        await car["climate"].async_turn_on()
        high = asyncio.ensure_future(car["driver"].async_select_option("High"))
        wheel = asyncio.ensure_future(car["wheel"].async_turn_on())
        air = asyncio.ensure_future(car["air"].async_turn_on())
        frost = asyncio.ensure_future(car["defrost"].async_turn_on())
        await asyncio.sleep(1)
        api.fail = OSError("wire cut")
        said = await _all(car["driver"].async_select_option("Low"), car["wheel"].async_turn_off(),
                          car["air"].async_turn_off(), car["defrost"].async_turn_off(),
                          high, wheel, air, frost)
        return said, (car["driver"].current_option, car["wheel"].is_on, car["air"].is_on,
                      car["defrost"].is_on)

    said, shown = _drive(2, story)
    assert all("wire cut" in s for s in said[:4]) and said[4:] == [None] * 4, said
    assert shown[0] == "Off" and not any(shown[1:]), shown


def test_a_climate_that_was_turned_off_before_it_started_shows_off():
    from homeassistant.components.climate import HVACMode
    for start in (lambda e: e.async_turn_on(), lambda e: e.async_set_temperature(temperature=26),
                  lambda e: e.async_set_preset_mode("Rapid Warming")):
        async def story(api, car, start=start):
            await car["air"].async_turn_on()
            said = await _all(start(car["climate"]), _later(1, car["climate"].async_turn_off))
            return api, said, car["climate"]

        api, said, climate = _drive(4, story)
        assert said == [None, None] and api.taken()[1:] == ["RCE_2 stop 22.0"], (said, api.calls)
        assert (climate.hvac_mode, climate.preset_mode, climate.target_temperature) == (
            HVACMode.OFF, "none", 22.0)


def test_two_commands_never_go_out_together():
    """The newer one is there while the older is on its way: it waits for the
    answer, whatever that is."""
    async def story(api, car):
        await car["climate"].async_turn_on()
        await asyncio.sleep(2)
        high = asyncio.ensure_future(car["driver"].async_select_option("High"))
        await asyncio.sleep(1.2)                    # sent, and not answered yet
        off = asyncio.ensure_future(car["driver"].async_select_option("Off"))
        return api, await _all(high, off)

    api, said = _drive(5, story)
    assert [(what, how) for _, what, how in api.calls][1:] == [
        ("RCE_2 start front-left", "busy"), ("RCE_2 stop front-left", "taken")], api.calls
    assert said == [None, None], said
    at = [t for t, _, _ in api.calls]
    assert at[2] == at[1] + api.round_trip + 3, at


def test_the_waits_are_three_six_ten_and_then_fifteen_seconds_after_an_answer():
    async def story(api, car):
        await car["defrost"].async_turn_on()
        return api, await asyncio.gather(car["driver"].async_select_option("High"), return_exceptions=True)

    api, (said,) = _drive(1000, story)
    at = [round(t, 1) for t, _, _ in api.calls]
    # A second there and back each; 3 s after the first was answered.
    assert at == [0.5, 4.5, 8.5, 15.5, 26.5, 42.5, 58.5, 74.5, 90.5], at
    assert str(said) == ("Geely seat heat (front-left): the car was still busy with an "
                         "earlier command after 90 seconds"), said
    assert said.translation_key is None, "by the busy car's a card sends it once more"


def test_nobody_waits_much_over_a_minute_and_a_half():
    """However many are in the line, and however long one call takes: a command
    is not sent any more once a car has taken none for so long."""
    async def story(api, car):
        await car["climate"].async_turn_on()
        began = asyncio.get_running_loop().time()
        return api, await _all(
            car["driver"].async_select_option("High"),
            car["passenger"].async_select_option("High"),
            car["wheel"].async_turn_on(), car["air"].async_turn_on()), began

    api, said, began = _drive(1000, story)
    assert all("still busy with an earlier command" in s for s in said), said
    assert max(t for t, _, _ in api.calls) <= began + 90, api.calls

    async def outage(api, car):
        api.round_trip, api.fail = 30.0, OSError("timed out")
        began = asyncio.get_running_loop().time()
        said = await _all(*_scene(car), car["air"].async_turn_on())
        return api, said, asyncio.get_running_loop().time() - began

    api, said, took = _drive(1, outage)
    assert len(api.calls) == 3 and took <= 91, (api.calls, took)
    assert [("timed out" in s, "after 90 seconds" in s) for s in said] == (
        [(True, False)] * 3 + [(False, True)] * 2), said


def test_a_lone_command_goes_out_at_once():
    async def story(api, car):
        await car["driver"].async_select_option("High")
        await asyncio.sleep(3)
        await car["driver"].async_select_option("Off")
        return api

    api = _drive(1, story)
    assert [t for t, _, _ in api.calls] == [0.5, 4.5], api.calls


def test_another_refusal_is_said_at_once():
    for err, words in ((load("api").GeelyControlError("failure", "Operation failed"),
                        "Operation failed"), (OSError("wire cut"), "wire cut")):
        for name, press in (("driver", lambda e: e.async_select_option("High")),
                            ("lock", lambda e: e.async_lock())):
            async def story(api, car, err=err, name=name, press=press):
                api.fail = err
                said = await _all(press(car[name]))
                api.fail = None                       # and the way is free again
                await car["driver"].async_select_option("High")
                return api, said

            api, (said,) = _drive(1, story)
            assert words in said, said
            assert [how for _, _, how in api.calls] == ["failed", "taken"], api.calls


def test_a_command_given_up_by_its_caller_frees_the_way():
    async def story(api, car):
        await car["climate"].async_turn_on()
        seat = asyncio.ensure_future(car["driver"].async_select_option("High"))
        await asyncio.sleep(5)
        seat.cancel()
        await _all(car["wheel"].async_turn_on())
        return api

    api = _drive(6, story)
    assert api.taken() == ["RCE_2 start 22.0", "RCE_2 start steering_wheel"], api.calls


def test_each_car_has_its_own_line():
    async def story(api, car):
        other, its = _car(asyncio.get_running_loop(), 1000)
        await car["climate"].async_turn_on()
        seat = asyncio.ensure_future(car["driver"].async_select_option("High"))
        await asyncio.sleep(1)
        at = asyncio.get_running_loop().time()
        await its["driver"].async_select_option("High")
        await _all(seat)
        return other, at

    other, at = _drive(1000, story)
    assert other.calls == [(at + 0.5, "RCE_2 start front-left", "taken")], other.calls


def test_nothing_goes_out_for_an_entry_that_was_unloaded():
    """After a reload, a start from before it went out behind the Off of after it."""
    async def story(api, car):
        await car["climate"].async_turn_on()
        waiting = [asyncio.ensure_future(c) for c in (
            car["driver"].async_select_option("High"), car["wheel"].async_turn_on(),
            car["lock"].async_lock())]
        await asyncio.sleep(3)
        load("helpers").close_lane(car["coordinator"])
        sent = len(api.calls)
        return api, await _all(*waiting), sent

    api, said, sent = _drive(1000, story)
    assert len(api.calls) == sent, api.calls
    assert all("reloaded or removed meanwhile" in s for s in said[:2]), said
    assert "still busy" in said[2], said


# ------------------------------------------------------------------- the climate ---

def test_a_climate_turned_on_goes_out_with_the_number_that_waits():
    """`turn_on` took the number the car had been given last, not the one just
    asked for: the car got 26 and then 22, and Home Assistant showed 26."""
    async def story(api, car):
        await car["driver"].async_select_option("High")
        await _all(car["climate"].async_set_temperature(temperature=24),
                   _later(.1, lambda: car["climate"].async_set_temperature(temperature=26)),
                   _later(.2, car["climate"].async_turn_on))
        before = car["climate"].target_temperature
        await car["climate"].async_turn_on()
        return api, before

    api, shown = _drive(4, story)
    assert api.taken()[1:] == ["RCE_2 start 26.0"] * 2 and shown == 26.0, (api.calls, shown)


def test_a_climate_scene_is_put_back_as_it_was():
    """On, Home Assistant asks for the mode and then the temperature: the second
    was refused, and the car kept its last number. Off, see
    test_climate_commands.py."""
    from homeassistant.components.climate import HVACMode

    async def story(api, car):
        await car["climate"].async_set_hvac_mode(HVACMode.HEAT_COOL)
        await car["climate"].async_set_temperature(temperature=25)
        return api, car["climate"].target_temperature

    api, shown = _drive(5, story)
    assert api.taken() == ["RCE_2 start 22.0", "RCE_2 start 25.0"] and shown == 25, api.calls


def test_an_off_and_its_temperature_are_one_command():
    """HomeKit sends the two together, and a scene the second once the first was
    taken, however long that took."""
    from homeassistant.components.climate import HVACMode

    async def homekit(api, car, **mode):
        said = await _all(car["climate"].async_turn_off(),
                          car["climate"].async_set_temperature(temperature=25, **mode))
        return api, said, car["climate"].target_temperature

    async def scene(api, car):
        await car["driver"].async_select_option("High")
        await car["climate"].async_turn_off()
        await car["climate"].async_set_temperature(temperature=25)
        return api, [None, None], car["climate"].target_temperature

    for story, needs in ((homekit, 2), (lambda a, c: homekit(a, c, hvac_mode=HVACMode.OFF), 2),
                         (scene, 15)):
        api, said, number = _drive(needs, story)
        assert [w for w in api.taken() if "front" not in w] == ["RCE_2 stop 22.0"], api.calls
        assert said == [None, None] and number == 25, (said, number)


def test_a_temperature_long_after_an_off_that_still_waits_is_a_start():
    """It is the owner's own, and not the scene's that turned the climate off."""
    async def story(api, car):
        await car["driver"].async_select_option("High")
        await _all(car["climate"].async_turn_off(),
                   _later(9, lambda: car["climate"].async_set_temperature(temperature=25)))
        return api

    api = _drive(15, story)
    assert api.taken() == ["RCE_2 start front-left", "RCE_2 start 25.0"], api.calls


def test_behind_a_rapid_preset_the_line_waits_half_a_minute():
    """A seat sent right behind it left the climate not running (#19). A Lock
    meanwhile goes out, and does not cut the wait short."""
    for preset, sent in (("Rapid Warming", "rapid warming"), ("Rapid Cooling", "rapid cooling")):
        async def story(api, car, preset=preset):
            await car["air"].async_turn_on()
            await asyncio.sleep(5)
            await _all(car["climate"].async_set_preset_mode(preset),
                       _later(.1, car["wheel"].async_turn_on), _later(8, car["lock"].async_lock))
            return api

        api = _drive(2, story)
        assert api.taken() == ["RCC_2 start cabin", sent, "RDL_2 start all",
                               "RCE_2 start steering_wheel"], api.calls
        at = {what: t for t, what, how in api.calls if how == "taken"}
        assert at["RCE_2 start steering_wheel"] - at[sent] == 31.0, api.calls


def test_the_climates_own_next_command_does_not_wait_for_that():
    """Off, four seconds after Rapid Cooling, came back after 27. And with the
    preset over, the seats need not wait for it either."""
    for preset in ("Rapid Warming", "Rapid Cooling"):
        async def story(api, car, preset=preset):
            await car["climate"].async_set_preset_mode(preset)
            await asyncio.sleep(3)
            at = asyncio.get_running_loop().time()
            await car["climate"].async_turn_off()
            await car["driver"].async_select_option("High")
            return api, at

        api, at = _drive(2, story)
        assert [(what, round(t - at, 1)) for t, what, _ in api.calls][1:] == [
            ("RCE_2 stop 28.5" if preset == "Rapid Warming" else "RCE_2 stop 15.5", .5),
            ("RCE_2 start front-left", 4.5)], api.calls


def test_an_off_behind_a_preset_does_not_stand_behind_the_rest():
    """The wheel waits for the preset's half minute, and the Off stood behind it."""
    async def story(api, car):
        await car["climate"].async_set_preset_mode("Rapid Cooling")
        wheel = asyncio.ensure_future(car["wheel"].async_turn_on())
        await asyncio.sleep(4)
        await car["climate"].async_turn_off()
        await wheel
        return api

    api = _drive(2, story)
    assert [(what, t) for t, what, _ in api.calls] == [
        ("rapid cooling", .5), ("RCE_2 stop 15.5", 5.5), ("RCE_2 start steering_wheel", 9.5)], api.calls


def test_once_the_half_minute_is_over_the_climate_stands_in_line_again():
    async def story(api, car):
        await car["climate"].async_set_preset_mode("Rapid Warming")
        await asyncio.sleep(40)
        said = await _all(car["driver"].async_select_option("High"), car["wheel"].async_turn_on(),
                          car["climate"].async_set_temperature(temperature=24))
        return api, said

    api, said = _drive(4, story)
    assert said == [None] * 3 and api.taken()[1:] == [
        "RCE_2 start front-left", "RCE_2 start steering_wheel", "RCE_2 start 24.0"], api.calls


def test_what_is_asked_for_while_a_preset_is_on_its_way_goes_out_behind_it():
    """An Off right behind Rapid Cooling was dropped without a word, and the car
    went on cooling with its windows open a crack."""
    async def story(api, car):
        said = await _all(car["climate"].async_set_preset_mode("Rapid Cooling"),
                          _later(.2, car["climate"].async_turn_off),
                          _later(.2, lambda: car["driver"].async_select_option("Off")))
        return api, said

    api, said = _drive(2, story)
    assert said == [None] * 3 and api.taken() == [
        "rapid cooling", "RCE_2 stop 22.0", "RCE_2 stop front-left"], (said, api.calls)


def test_a_seat_set_while_a_preset_waits_goes_behind_it():
    async def story(api, car):
        await car["air"].async_turn_on()
        return api, await _all(car["climate"].async_set_preset_mode("Rapid Warming"),
                               _later(1, lambda: car["driver"].async_select_option("Low")))

    api, said = _drive(5, story)
    assert said == [None, None], said
    assert api.taken() == ["RCC_2 start cabin", "rapid warming", "RCE_2 start front-left"], api.calls


def test_rapid_cooling_goes_at_once_and_only_once():
    """It can open the windows a crack: sent later than it was asked for, it
    could open them after a Lock. Taken, it holds the climate and the front seats,
    so what of theirs still waited is not sent on top of it. Refused, it changes
    nothing: a start was gone without a word for a preset that never ran."""
    for needs, waits_for_it in ((5, 5), (1000, 2)):
        async def story(api, car, pause=waits_for_it):
            await car["wheel"].async_turn_on()
            waiting = [asyncio.ensure_future(c) for c in (
                car["climate"].async_set_temperature(temperature=26),
                car["driver"].async_select_option("High"))]
            await asyncio.sleep(pause)
            at = asyncio.get_running_loop().time()
            said = await _all(car["climate"].async_set_preset_mode("Rapid Cooling"))
            return api, at, said + await _all(*waiting)

        api, at, said = _drive(needs, story)
        ((when, how),) = api.tries("rapid cooling")
        assert when == at + 0.5, api.calls
        if how == "taken":
            assert said == [None] * 3 and api.taken()[1:] == ["rapid cooling"], (said, api.calls)
        else:
            assert said[0] == f"Geely rapid cooling: {BUSY}", said
            assert all("still busy with an earlier" in s for s in said[1:]), said


# --------------------------------------------------------- those ahead of the line ---

def test_a_lock_does_not_wait_and_the_line_makes_room_for_it():
    """The line keeps the car busy without a break. A Lock sent once met a busy
    car all that time, 16 s for four commands instead of 4, and the car stayed
    unlocked."""
    for needs in (2, 4, 6):
        for after in (0, 1, 3, 5, 9, 14):
            async def story(api, car, after=after):
                return api, await _all(*_scene(car), _later(after, car["lock"].async_lock))

            api, said = _drive(needs, story)
            assert said == [None] * 5, (needs, after, said, api.calls)
            tried = api.tries("RDL_2")
            assert tried[0][0] == after + 0.5, (needs, after, tried)
            assert tried[-1][1] == "taken" and tried[-1][0] <= after + 12, (needs, after, tried)
            assert len(api.taken()) == 5, (needs, after, api.calls)


def test_the_line_waits_for_the_answer_of_a_lock_on_its_way():
    """Sent into it, one of the two is refused."""
    async def story(api, car):
        await car["climate"].async_turn_on()                      # answered at 1.0
        said = await _all(car["driver"].async_select_option("High"),
                          _later(2.8, car["lock"].async_lock))    # the seat is due at 4.0
        return api, said

    api, said = _drive(2, story)
    assert said == [None, None], said
    assert [how for _, _, how in api.calls] == ["taken"] * 3, api.calls


def test_closing_is_sent_until_the_car_takes_it_and_opening_once():
    """A Lock has three more tries, what closes two: somebody may be leaning in
    at the window by then. What opens goes once, whatever comes back."""
    closing = {"lock": "async_lock", "windows": "async_close_cover", "sunroof": "async_close_cover",
               "sunshade": "async_close_cover", "vent": "async_turn_off"}
    opening = {"lock": "async_unlock", "windows": "async_open_cover", "sunroof": "async_open_cover",
               "sunshade": "async_open_cover", "vent": "async_turn_on", "trunk": "async_press",
               "find": "async_press"}
    for table in (closing, opening):
        for name, method in table.items():
            tries = 1 if table is opening else 4 if name == "lock" else 3
            async def story(api, car, name=name, method=method):
                await car["climate"].async_turn_on()
                before, at = len(api.calls), asyncio.get_running_loop().time()
                (said,) = await _all(getattr(car[name], method)())
                return api.calls[before:], said, asyncio.get_running_loop().time() - at

            calls, said, took = _drive(1000, story)
            assert len(calls) == tries, (name, method, calls)
            if tries == 1:
                assert said.endswith(BUSY) and took == 1.0, "in the gateway's own words, at once"
            else:
                seconds = 23 if name == "lock" else 12
                assert f"still busy with an earlier command after {seconds} seconds" in said, said
                assert "not yet been executed" not in said, "or a card sends it once more"


def test_a_second_press_of_an_unlock_finds_the_car_free():
    """Once the car is done with the command it was at. The line made it busy
    again right away, and the second press was refused as well. Proximity Lock's
    second try is ten seconds after the first, and a reading of the car."""
    for needs, again in ((2, 1), (2, 3), (4, 3), (4, 6), (6, 6), (4, 11.5), (8, 11.5)):
        async def story(api, car, again=again):
            scene = [asyncio.ensure_future(c) for c in _scene(car)]
            await asyncio.sleep(1)
            first = await _all(car["lock"].async_unlock())
            await asyncio.sleep(again)
            second = await _all(car["lock"].async_unlock())
            return api, first + second + await _all(*scene)

        api, said = _drive(needs, story)
        assert said[0].endswith(BUSY) and said[1:] == [None] * 5, (needs, again, said)
        assert api.taken()[1].startswith("RDU"), (needs, again, api.calls)


def test_a_lock_in_between_does_not_cut_that_room_short():
    async def story(api, car):
        await car["climate"].async_turn_on()                              # answered at 1.0
        said = await _all(car["trunk"].async_press(),                     # refused at 2.0
                          _later(.2, lambda: car["driver"].async_select_option("High")),
                          _later(2, car["lock"].async_lock))              # taken, 4.0
        return api, said

    api, said = _drive(2, story)
    assert said[0].endswith(BUSY) and said[1:] == [None, None], said
    assert api.tries("RCE_2 start front-left") == [(17.5, "taken")], api.calls


def test_a_lock_is_not_sent_over_what_opened_the_car_since():
    """The same pairs as the cards' (SECURING in geely-card.js). In words of its
    own: the cards read the gateway's as a busy car, and sent the Lock again over
    the newer Unlock."""
    rapid = ("climate", lambda e: e.async_set_preset_mode("Rapid Cooling"))
    do = lambda method: lambda e: getattr(e, method)()
    opens, shuts, press = do("async_open_cover"), do("async_close_cover"), do("async_press")
    pairs = [("lock", do("async_lock"), [("lock", do("async_unlock")), ("trunk", press)]),
             ("windows", shuts, [("windows", opens), ("vent", do("async_turn_on")), rapid]),
             ("vent", do("async_turn_off"), [("windows", opens)]),
             ("sunroof", shuts, [("sunroof", opens)]), ("sunshade", shuts, [("sunshade", opens)])]
    others = [("find", press), ("sunroof", opens), ("lock", do("async_lock"))]
    for name, close, openers in pairs:
        for by, act in openers + [o for o in others if o[0] != name]:
            async def story(api, car, name=name, close=close, by=by, act=act):
                await car["air"].async_turn_on()
                (said, _) = await _all(close(car[name]), _later(2, lambda: act(car[by])))
                return said

            said = _drive(1000, story)
            overtaken = "not sent again, a newer command came meanwhile" in said
            assert overtaken is ((by, act) in openers), (name, by, said)
            assert "not yet been executed" not in said and "8070" not in said, said


def test_two_locks_do_not_give_way_to_each_other():
    """From two callers. The first came back refused though the car was locked;
    and with the second one's caller gone, nobody sent it again."""
    async def story(api, car):
        await car["climate"].async_turn_on()
        first = asyncio.ensure_future(car["lock"].async_lock())
        await asyncio.sleep(2)
        second = asyncio.ensure_future(car["lock"].async_lock())
        await asyncio.sleep(1.5)
        second.cancel()
        return api, await _all(first)

    api, said = _drive(6, story)
    assert said == [None] and api.taken()[-1] == "RDL_2 start all", (said, api.calls)

    async def both(api, car):
        await car["climate"].async_turn_on()
        return api, await _all(car["lock"].async_lock(), _later(2, car["lock"].async_lock))

    api, said = _drive(6, both)
    assert said == [None, None], said
    assert api.taken().count("RDL_2 start all") == 1, "a second one locks a car opened by its key"


def test_a_car_that_leaves_is_locked_behind_its_last_command():
    """A script that turns everything off and then locks: the Lock follows a
    taken command by a second, was refused, and was not sent again."""
    async def story(api, car):
        for call in (car["climate"].async_turn_off, car["wheel"].async_turn_off,
                     car["lock"].async_lock, car["windows"].async_close_cover):
            await call()
        return api

    api = _drive(6, story)
    assert [what.split()[0] for what in api.taken()] == ["RCE_2", "RCE_2", "RDL_2", "RWS_2"], api.calls
