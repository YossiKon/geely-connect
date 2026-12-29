"""The climate entity's write paths and restore logic.

Everything here talks to a recorder API - the assertions are on the exact
params the car would receive, because a wrong key or an unformatted
temperature is silently ignored by the gateway and the user just sees a
climate command that "did nothing".
"""
import asyncio
import logging
import time
import types

from conftest import FAKE_VIN, have_homeassistant, load
from run import skip


def _ha():
    if not have_homeassistant():
        skip("homeassistant not installed")


class _Coord:
    def __init__(self, data=None):
        self.data = data or {}
        self.last_update_success = True

    def async_add_listener(self, cb, *a, **k):
        return lambda: None

    async def async_request_refresh(self):
        pass


class _Api:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    def control(self, service_id, params, command, duration):
        self.calls.append((service_id, params, command, duration))
        if self.fail is not None:
            raise self.fail
        return {"success": True}

    def rapid_climate(self, **kw):
        self.calls.append(("rapid", kw))
        if self.fail is not None:
            raise self.fail
        return {"success": True}

    def without_secrets(self, text):
        # The climate entity quotes an error and an answer through the client
        # (the real one is GeelyApi.without_secrets); this fake holds none.
        return str(text)


class _Hass:
    def __init__(self):
        self.data = {}
        from homeassistant.const import UnitOfTemperature
        self.config = types.SimpleNamespace(units=types.SimpleNamespace(
            temperature_unit=UnitOfTemperature.CELSIUS))

    async def async_add_executor_job(self, fn, *args):
        return fn(*args)

    def async_create_task(self, coro):
        coro.close()


def _status(interior=None, pre=None, defrost=None, exterior=None):
    clim = {}
    if interior is not None:
        clim["interiorTemp"] = interior
    if pre is not None:
        clim["preClimateActive"] = pre
    if defrost is not None:
        clim["defrost"] = defrost
    if exterior is not None:
        clim["exteriorTemp"] = exterior
    return {"vehicleStatus": {"additionalVehicleStatus": {"climateStatus": clim}}}


def _entity(data=None, fail=None, caps=None):
    # Two commands for the cabin are kept seconds apart, and a busy car is asked
    # again (test_command_lane.py): not here.
    load("helpers")._GAP_S, load("helpers")._WAITS_S = 0, ()
    c = load("climate")
    hass = _Hass()
    api = _Api(fail=fail)
    e = c.GeelyClimate(hass, {
        "coordinator": _Coord(data), "api": api, "vin": FAKE_VIN,
        "capabilities": caps or {}, "device_name": "Geely EX5 (0000)"})
    e.hass = hass
    e.async_write_ha_state = lambda: None
    return e, api, c


def _quiet_refresh(c):
    """Silence the post-command refresh scheduling for the duration."""
    class _Ctx:
        def __enter__(self):
            self.orig = c.schedule_refresh
            c.schedule_refresh = lambda *a, **k: None
            return self

        def __exit__(self, *exc):
            c.schedule_refresh = self.orig
    return _Ctx()


# --------------------------------------------------------------------- setup ---

def test_a_trim_without_ac_gets_no_climate_entity():
    """The capability catalog is the authority: shipping a dead thermostat to
    a trim whose gateway rejects every AC command is worse than nothing."""
    _ha()
    c = load("climate")
    hass = _Hass()
    hass.data["geely_connect"] = {"e1": {
        "coordinator": _Coord(), "api": _Api(), "vin": FAKE_VIN,
        "capabilities": {"ac.enabled": False}, "device_name": "X"}}
    entry = types.SimpleNamespace(entry_id="e1")
    got = []
    asyncio.run(c.async_setup_entry(hass, entry, lambda e, *a, **k: got.extend(list(e))))
    assert got == []
    hass.data["geely_connect"]["e1"]["capabilities"] = {}
    asyncio.run(c.async_setup_entry(hass, entry, lambda e, *a, **k: got.extend(list(e))))
    assert len(got) == 1


# --------------------------------------------------------------- read state ---

def test_hvac_mode_follows_preclimate_then_defrost_then_off():
    _ha()
    from homeassistant.components.climate import HVACMode
    for status, expected in (
            (_status(pre="1"), HVACMode.HEAT_COOL),
            (_status(defrost="1"), HVACMode.HEAT_COOL),
            (_status(), HVACMode.OFF)):
        e, _, _ = _entity(status)
        assert e.hvac_mode == expected, status


def test_the_optimistic_mode_wins_only_inside_its_window():
    """After a command the cloud takes ~30 s to reflect it; the UI must not
    flash Off in between, and must stop guessing once the window closes."""
    _ha()
    from homeassistant.components.climate import HVACMode
    e, _, _ = _entity(_status())
    e._optimistic_hvac_mode = HVACMode.HEAT_COOL
    e._optimistic_until = time.time() + 30
    assert e.hvac_mode == HVACMode.HEAT_COOL
    e._optimistic_until = time.time() - 1
    assert e.hvac_mode == HVACMode.OFF


def test_hvac_action_prefers_defrost_and_uses_the_dead_band():
    _ha()
    from homeassistant.components.climate import HVACAction
    e, _, _ = _entity(_status())
    assert e.hvac_action == HVACAction.OFF
    e, _, _ = _entity(_status(pre="1", defrost="1"))
    assert e.hvac_action == HVACAction.DEFROSTING
    e, _, _ = _entity(_status(pre="1", interior="18"))
    e._cached_target_temp = 25.0
    assert e.hvac_action == HVACAction.HEATING
    e._cached_target_temp = 15.5
    assert e.hvac_action == HVACAction.COOLING
    e._cached_target_temp = 18.5
    assert e.hvac_action == HVACAction.IDLE


def test_the_optimistic_action_bridges_the_dead_band_recompute():
    _ha()
    from homeassistant.components.climate import HVACAction
    e, _, _ = _entity(_status(pre="1", interior="22"))
    e._optimistic_action = HVACAction.COOLING
    e._optimistic_action_until = time.time() + 60
    assert e.hvac_action == HVACAction.COOLING


def test_the_rapid_preset_shows_briefly_then_reverts_to_none():
    _ha()
    c = load("climate")
    e, _, _ = _entity(_status())
    e._optimistic_preset = c.PRESET_RAPID_WARMING
    e._optimistic_preset_until = time.time() + 30
    assert e.preset_mode == c.PRESET_RAPID_WARMING
    e._optimistic_preset_until = time.time() - 1
    assert e.preset_mode == c.PRESET_NONE


def test_an_exterior_temperature_the_car_disowns_is_no_attribute_either():
    """The sensor has read unknown beside a false exteriorTempValidity since
    v1.49.0; this attribute went on saying 125 degrees."""
    _ha()
    for flag, want in (("false", None), ("true", 125.0), (None, 125.0)):
        data = _status(exterior="125")
        data["vehicleStatus"]["additionalVehicleStatus"]["climateStatus"][
            "exteriorTempValidity"] = flag
        e, _, _ = _entity(data)
        assert e.extra_state_attributes == {"exterior_temperature": want}, flag
    e, _, _ = _entity({"vehicleStatus": {}})
    assert e.extra_state_attributes == {"exterior_temperature": None}


def test_a_cabin_temperature_that_is_no_finite_number_is_unknown():
    _ha()
    for odd in ("NaN", "Infinity", float("nan"), 10 ** 400):
        e, _, _ = _entity(_status(interior=odd, exterior=odd))
        assert e.current_temperature is None, odd
        assert e.extra_state_attributes == {"exterior_temperature": None}, odd


def test_the_exterior_temperature_rides_along_as_an_attribute():
    _ha()
    e, _, _ = _entity(_status(exterior="31.5"))
    assert e.extra_state_attributes == {"exterior_temperature": 31.5}


# ------------------------------------------------------------------- restore ---

def _restored(e, extra=None, last_state=None):
    from homeassistant.helpers.restore_state import RestoreEntity

    async def _extra():
        return extra

    async def _last():
        return last_state

    e.async_get_last_extra_data = _extra
    e.async_get_last_state = _last
    orig = RestoreEntity.async_added_to_hass

    async def _noop(self):
        return None

    RestoreEntity.async_added_to_hass = _noop
    try:
        asyncio.run(e.async_added_to_hass())
    finally:
        RestoreEntity.async_added_to_hass = orig
    return e


def test_restore_prefers_the_native_celsius_extra_data():
    _ha()
    e, _, _ = _entity(_status())
    _restored(e, extra=types.SimpleNamespace(as_dict=lambda: {"target_temp_c": "24.5"}))
    assert e.target_temperature == 24.5
    assert e.extra_restore_state_data.as_dict() == {"target_temp_c": 24.5}


def test_restore_converts_the_legacy_display_attribute_back():
    """Pre-native entries only stored the display-unit attribute. 72 on a
    Fahrenheit install is 22.2 C - restoring it verbatim would set 28.5."""
    _ha()
    from homeassistant.const import UnitOfTemperature
    e, _, _ = _entity(_status())
    e.hass.config.units.temperature_unit = UnitOfTemperature.FAHRENHEIT
    _restored(e, extra=types.SimpleNamespace(as_dict=lambda: {"target_temp_c": "junk"}),
              last_state=types.SimpleNamespace(attributes={"temperature": 72}))
    assert abs(e.target_temperature - 22.2) < 0.05


def test_restore_survives_having_nothing_to_restore():
    _ha()
    e, _, _ = _entity(_status())
    before = e.target_temperature
    _restored(e)
    assert e.target_temperature == before
    _restored(e, last_state=types.SimpleNamespace(attributes={}))
    assert e.target_temperature == before
    _restored(e, last_state=types.SimpleNamespace(attributes={"temperature": "junk"}))
    assert e.target_temperature == before


# -------------------------------------------------------------------- writes ---

def test_turning_on_sends_ac_with_the_cached_setpoint():
    _ha()
    const = load("const")
    e, api, c = _entity(_status())
    e._cached_target_temp = 23.5
    with _quiet_refresh(c):
        asyncio.run(e.async_turn_on())
    service, params, command, duration = api.calls[0]
    assert command == "start" and duration == const.RCE_AC_DURATION_SEC
    assert {"key": const.RCE_KEY_TEMP, "value": "23.5"} in params
    from homeassistant.components.climate import HVACMode
    assert e.hvac_mode == HVACMode.HEAT_COOL, "optimistic state must follow"


def test_a_temperature_that_comes_with_an_off_starts_nothing():
    """A scene is put back in two calls, the mode and then the temperature, and
    HomeKit sends both together and says Off in each. The temperature went to
    the car as a start: with the climate Off in the scene, it was asked to
    start right after it was asked to stop."""
    _ha()
    from homeassistant.components.climate import HVACMode, reproduce_state
    from homeassistant.core import State

    def run(*steps, **kw):
        e, api, c = _entity(_status(pre="true"), **kw)

        async def call(domain, service, data, **_):
            data = {k: v for k, v in data.items() if k != "entity_id"}
            await getattr(e, {"set_hvac_mode": "async_set_hvac_mode",
                              "set_temperature": "async_set_temperature"}[service])(**data)

        async def go():
            hass = types.SimpleNamespace(services=types.SimpleNamespace(async_call=call))
            for step in steps:
                if isinstance(step, State):
                    await reproduce_state.async_reproduce_states(hass, [step])
                else:
                    await step(e)
        with _quiet_refresh(c):
            asyncio.run(go())
        return [command for _, _, command, _ in api.calls], e

    scene = State("climate.car_climate", "off", {"temperature": 24.0})
    sent, e = run(scene)
    assert sent == ["stop"] and e.target_temperature == 24.0, (sent, e.target_temperature)
    assert e.hvac_mode == HVACMode.OFF

    async def homekit(e):
        await asyncio.gather(e.async_set_hvac_mode(HVACMode.OFF),
                             e.async_set_temperature(temperature=25, hvac_mode=HVACMode.OFF))
    sent, e = run(homekit)
    assert sent == ["stop"] and e.target_temperature == 25.0, sent
    # Off beside a temperature is an Off by itself as well.
    sent, e = run(lambda e: e.async_set_temperature(temperature=21, hvac_mode=HVACMode.OFF))
    assert sent == ["stop"] and e.target_temperature == 21.0, sent
    # A scene that has it on starts it, a mode of its own beside the temperature
    # is followed, and later a temperature is a start again.
    off = lambda e: e.async_turn_off()
    sent, _ = run(State("climate.car_climate", "heat_cool", {"temperature": 24.0}))
    assert sent == ["start", "start"], sent
    sent, _ = run(off, lambda e: e.async_set_temperature(temperature=21, hvac_mode=HVACMode.HEAT_COOL))
    assert sent == ["stop", "start"], sent

    async def later(e):
        e._off_until = time.monotonic() - .01
        await e.async_set_temperature(temperature=21)
    sent, _ = run(off, later)
    assert sent == ["stop", "start"], sent


def test_a_start_ends_what_an_off_had_begun():
    """Off, and within five seconds a scene that has the climate on at 26: Home
    Assistant sends the mode and then the number, which was only remembered.
    The car stood at the old one, and Home Assistant showed 26."""
    _ha()
    from homeassistant.components.climate import HVACMode
    e, api, c = _entity(_status(pre="true"))
    numbers = lambda: [(command, params[-1]["value"]) for _, params, command, _ in api.calls]

    async def by_hand():
        await e.async_turn_off()
        await e.async_turn_on()
        await e.async_set_temperature(temperature=26)

    async def at_once():
        job, gate = e._hass.async_add_executor_job, asyncio.Event()

        async def slow(fn, *args):
            answer = await job(fn, *args)
            await gate.wait()
            return answer
        e._hass.async_add_executor_job = slow
        off = asyncio.ensure_future(e.async_turn_off())
        await asyncio.sleep(0)
        on = asyncio.ensure_future(e.async_set_hvac_mode(HVACMode.HEAT_COOL))
        await asyncio.sleep(0)
        gate.set()
        await asyncio.gather(off, on)
        await e.async_set_temperature(temperature=27)

    with _quiet_refresh(c):
        asyncio.run(by_hand())
        assert numbers() == [("stop", "22.0"), ("start", "22.0"), ("start", "26.0")], api.calls
        asyncio.run(at_once())
        assert numbers()[-1] == ("start", "27.0") and e.target_temperature == 27, api.calls


def test_a_temperature_after_an_off_the_car_refused_is_a_start():
    _ha()
    from homeassistant.exceptions import HomeAssistantError
    api_mod = load("api")
    e, api, c = _entity(_status(pre="true"), fail=api_mod.GeelyControlError("8070", "busy"))
    with _quiet_refresh(c):
        try:
            asyncio.run(e.async_turn_off())
            raise AssertionError("a refused Off passed for one")
        except HomeAssistantError:
            pass
        api.fail = None
        asyncio.run(e.async_set_temperature(temperature=24))
    assert [command for _, _, command, _ in api.calls] == ["stop", "start"], api.calls


def test_a_1_0_car_gets_the_ac_request_its_own_app_sends():
    """An E2's app, captured on the owner's phone (#72): RCE with the setpoint
    as a whole number under `rce`, duration 60 on start and stop alike, and a
    new setpoint is another start. RCE_2 is accepted there and does nothing."""
    _ha()
    caps = {"ac.rce_1_0": True, "ac.min": 16.0, "ac.max": 28.0, "ac.step": 1.0}
    e, api, c = _entity(_status(interior="20"), caps=caps)
    with _quiet_refresh(c):
        asyncio.run(e.async_turn_on())
        asyncio.run(e.async_set_temperature(temperature=25))
        asyncio.run(e.async_set_temperature(temperature=16.6))   # whole degrees only
        asyncio.run(e.async_turn_off())
    assert api.calls == [
        ("RCE", [{"key": "rce", "value": "22"}], "start", 60),
        ("RCE", [{"key": "rce", "value": "25"}], "start", 60),
        ("RCE", [{"key": "rce", "value": "17"}], "start", 60),
        ("RCE", [{"key": "rce", "value": "17"}], "stop", 60),
    ], api.calls
    assert e.target_temperature == 17.0
    assert (e.min_temp, e.max_temp, e.target_temperature_step) == (16.0, 28.0, 1.0)


def test_turning_off_a_defrosting_car_stops_the_ac_and_says_so():
    """This test used to assert the opposite - two commands, AC then defrost -
    and in doing so enshrined a bug. The car executes one remote command at a
    time and rejects the next with "the last request has not yet been
    executed", so the second stop failed, the exception skipped the optimistic
    update, and the user got an error toast for an action that had worked. The
    fake API here cannot reject, which is why the suite never noticed.

    One command now. And rather than claim Off while the defroster is still
    running - which would flip back when the optimistic window closed, the
    original reason for chaining - the entity keeps reporting heat_cool,
    because that is the truth. switch.defrost stops the defroster in its own
    single command."""
    _ha()
    const = load("const")
    from homeassistant.components.climate import HVACMode
    e, api, c = _entity(_status(defrost="1"))
    with _quiet_refresh(c):
        asyncio.run(e.async_turn_off())
    assert len(api.calls) == 1, api.calls
    assert api.calls[0][2] == "stop"
    assert api.calls[0][1][0] == {"key": const.RCE_KEY_CONDITIONER,
                                  "value": const.RCE_VAL_AC}
    assert e.hvac_mode == HVACMode.HEAT_COOL, "defrost is still running"
    e2, api2, _ = _entity(_status())
    with _quiet_refresh(c):
        asyncio.run(e2.async_turn_off())
    assert len(api2.calls) == 1
    assert e2.hvac_mode == HVACMode.OFF, "nothing left running -> Off"


def test_set_temperature_clamps_fires_and_only_then_caches():
    _ha()
    e, api, c = _entity(_status(interior="18"))
    with _quiet_refresh(c):
        asyncio.run(e.async_set_temperature(temperature=40))
    assert e.target_temperature == e.max_temp, "40 must clamp to the cap"
    assert any(p["value"] == f"{e.max_temp:.1f}"
               for p in api.calls[0][1] if "value" in p)
    from homeassistant.components.climate import HVACAction
    assert e._optimistic_action == HVACAction.HEATING


def test_set_temperature_picks_the_matching_optimistic_action():
    """Above the band heats, below cools, inside idles - same rule the live
    dead-band uses, so the UI never contradicts itself."""
    _ha()
    from homeassistant.components.climate import HVACAction
    for interior, target, expected in (
            ("30", 16.0, HVACAction.COOLING),
            ("22", 22.5, HVACAction.IDLE)):
        e, _, c = _entity(_status(interior=interior))
        with _quiet_refresh(c):
            asyncio.run(e.async_set_temperature(temperature=target))
        assert e._optimistic_action == expected, (interior, target)


def test_a_setpoint_sent_while_off_shows_the_climate_on():
    """A new setpoint goes out as a start, so on a car that was off it turns
    the climate on - and the entity went on saying Off, which also hid the
    optimistic action it had just set."""
    _ha()
    from homeassistant.components.climate import HVACAction
    e, api, c = _entity(_status(interior="18"))
    assert e.hvac_mode == c.HVACMode.OFF
    with _quiet_refresh(c):
        asyncio.run(e.async_set_temperature(temperature=24))
    assert api.calls[0][2] == "start", api.calls
    assert e.hvac_mode == c.HVACMode.HEAT_COOL
    assert e.hvac_action == HVACAction.HEATING


def test_a_garbled_interior_temperature_reads_absent():
    """float("junk") must become None, not a crash inside the thermostat."""
    _ha()
    e, _, _ = _entity(_status(interior="junk"))
    assert e.current_temperature is None


def test_set_temperature_without_a_temperature_is_a_no_op():
    _ha()
    e, api, _ = _entity(_status())
    asyncio.run(e.async_set_temperature())
    assert api.calls == []


def test_a_rejected_temperature_never_reaches_the_cache():
    """Fire first, cache second: the UI must not show a setpoint the server
    refused."""
    _ha()
    api_mod = load("api")
    from homeassistant.exceptions import HomeAssistantError
    e, api, c = _entity(_status(),
                        fail=api_mod.GeelyControlError("failure", "Operation failed"))
    before = e.target_temperature
    with _quiet_refresh(c):
        try:
            asyncio.run(e.async_set_temperature(temperature=27))
        except HomeAssistantError as err:
            assert "Operation failed" in str(err)
        else:
            raise AssertionError("the rejection vanished")
    assert e.target_temperature == before


def test_a_generic_transport_error_is_wrapped_not_leaked():
    _ha()
    from homeassistant.exceptions import HomeAssistantError
    e, api, c = _entity(_status(), fail=OSError("socket closed"))
    with _quiet_refresh(c):
        try:
            asyncio.run(e.async_turn_on())
        except HomeAssistantError as err:
            assert "failure" in str(err)
        else:
            raise AssertionError("OSError escaped raw")


def test_rapid_warming_bundles_heat_and_rapid_cooling_bundles_vent():
    _ha()
    c = load("climate")
    e, api, _ = _entity(_status())
    with _quiet_refresh(c):
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
    kind, kw = api.calls[0]
    assert kind == "rapid"
    assert kw["heat_seats"] == ["11", "19"] and kw["vent_seats"] is None
    assert kw["temp"] == f"{e.max_temp:.1f}" and kw["vlt"] is False
    assert e.preset_mode == c.PRESET_RAPID_WARMING
    e2, api2, _ = _entity(_status())
    with _quiet_refresh(c):
        asyncio.run(e2.async_set_preset_mode(c.PRESET_RAPID_COOLING))
    _, kw2 = api2.calls[0]
    assert kw2["vent_seats"] == ["11", "19"] and kw2["heat_seats"] is None
    assert kw2["temp"] == f"{e2.min_temp:.1f}" and kw2["vlt"] is True


def test_rapid_warming_asks_for_the_wheel_only_on_evidence_of_one():
    """The app's own rapid-warming body carries sw:"true" (captured, #4).
    Only a car with evidence of the wheel gets it - every other car keeps
    the exact body #19 verified - and cooling never heats a wheel."""
    _ha()
    c = load("climate")
    # The capability catalogue advertising the wheel is evidence.
    e, api, _ = _entity(_status(), caps={"steering_wheel_heat.enabled": True})
    with _quiet_refresh(c):
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
    assert api.calls[0][1]["sw"] is True
    # So is the status field using the fitted 1/2 convention.
    data = _status()
    data["vehicleStatus"]["additionalVehicleStatus"]["climateStatus"][
        "steerWhlHeatingSts"] = "2"
    e2, api2, _ = _entity(data)
    with _quiet_refresh(c):
        asyncio.run(e2.async_set_preset_mode(c.PRESET_RAPID_WARMING))
    assert api2.calls[0][1]["sw"] is True
    # No evidence: None, which rapid_climate omits from the body entirely.
    e3, api3, _ = _entity(_status())
    with _quiet_refresh(c):
        asyncio.run(e3.async_set_preset_mode(c.PRESET_RAPID_WARMING))
    assert api3.calls[0][1]["sw"] is None
    # Cooling never carries it, wheel or no wheel.
    e4, api4, _ = _entity(_status(), caps={"steering_wheel_heat.enabled": True})
    with _quiet_refresh(c):
        asyncio.run(e4.async_set_preset_mode(c.PRESET_RAPID_COOLING))
    assert api4.calls[0][1]["sw"] is None


def test_choosing_none_clears_the_optimistic_preset_immediately():
    _ha()
    c = load("climate")
    e, api, _ = _entity(_status())
    e._optimistic_preset = c.PRESET_RAPID_WARMING
    e._optimistic_preset_until = time.time() + 30
    asyncio.run(e.async_set_preset_mode(c.PRESET_NONE))
    assert e.preset_mode == c.PRESET_NONE
    assert api.calls == [], "none is a UI reset, not a car command"


def test_a_rejected_rapid_leaves_no_optimistic_trace():
    _ha()
    api_mod = load("api")
    c = load("climate")
    from homeassistant.exceptions import HomeAssistantError
    e, api, _ = _entity(_status(),
                        fail=api_mod.GeelyControlError("failure", "no seats"))
    with _quiet_refresh(c):
        try:
            asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_COOLING))
        except HomeAssistantError as err:
            assert "no seats" in str(err)
        else:
            raise AssertionError("the rejection vanished")
    assert e.preset_mode == c.PRESET_NONE
    from homeassistant.components.climate import HVACMode
    assert e.hvac_mode == HVACMode.OFF


def test_a_crashed_rapid_is_wrapped_too():
    _ha()
    c = load("climate")
    from homeassistant.exceptions import HomeAssistantError
    e, api, _ = _entity(_status(), fail=OSError("tls reset"))
    with _quiet_refresh(c):
        try:
            asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
        except HomeAssistantError:
            pass
        else:
            raise AssertionError("OSError escaped raw")


def test_a_failed_climate_command_is_quoted_without_the_session():
    """An error raised outside the client - a socket's that repeats what the
    request sent - was never scrubbed where it was raised. The toast, the log
    line and the traceback Home Assistant prints at debug quote it through
    the client, for the AC request and for a rapid one."""
    _ha()
    from test_init_lifecycle import _quoted_failure, _real_quoter
    quote, secret, words = _real_quoter()
    c = load("climate")
    for press, label in ((lambda e: e.async_turn_on(), "Geely climate failure: "),
                         (lambda e: e.async_set_preset_mode(c.PRESET_RAPID_WARMING),
                          "Geely rapid failure: ")):
        e, api, _ = _entity(_status(), fail=OSError(words))
        api.without_secrets = quote
        with _quiet_refresh(c):
            err, lines = _quoted_failure(lambda: press(e), secret)
        assert f"{label}denied for " in str(err), err
        errors = [text for level, text in lines if level >= logging.ERROR]
        assert any("failed (OSError at climate.py:" in text for text in errors), errors
        assert e.preset_mode == c.PRESET_NONE


def test_temperatures_are_formatted_the_way_the_gateway_expects():
    """The gateway silently ignores '22' - it wants '22.0'."""
    _ha()
    c = load("climate")
    assert c._fmt_temp(22) == "22.0"
    assert c._fmt_temp(15.5) == "15.5"


# ------------------ rapid presets fire exactly one command, on purpose ------
# v1.21.5 followed the compound bundle with per-seat RCE_2 calls; a log on #19
# showed the bundle already carries paa.heat.11 and paa.heat.19, and that the
# follow-ups raced it - rejected with "the last request has not yet been
# executed", leaving the climate itself not running. Reverted, and pinned here
# so it does not come back.

def test_a_rapid_preset_sends_exactly_one_command():
    _ha()
    c = load("climate")
    for preset in (c.PRESET_RAPID_WARMING, c.PRESET_RAPID_COOLING):
        e, api, _ = _entity(_status())
        with _quiet_refresh(c):
            asyncio.run(e.async_set_preset_mode(preset))
        assert len(api.calls) == 1, api.calls
        assert api.calls[0][0] == "rapid"


def test_the_bundle_still_asks_for_the_seats_itself():
    """The seats travel inside the one request - which the #19 log confirms
    the server accepts as paa.heat.11 / paa.heat.19."""
    _ha()
    c = load("climate")
    e, api, _ = _entity(_status())
    with _quiet_refresh(c):
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
    _, kw = api.calls[0]
    assert kw["heat_seats"] == ["11", "19"]
    assert kw["vent_seats"] is None


def test_turning_the_climate_off_sends_one_command_even_with_defrost_running():
    """The car executes one remote command at a time. Chaining a defrost stop
    behind the AC stop meant the second was rejected, the exception skipped the
    optimistic update, and the user got an error for an action that worked -
    the same double-fire that broke rapid warming (#19)."""
    _ha()
    c = load("climate")
    from homeassistant.components.climate import HVACMode
    e, api, _ = _entity(_status(defrost="1"))
    with _quiet_refresh(c):
        asyncio.run(e.async_set_hvac_mode(HVACMode.OFF))
    assert len(api.calls) == 1, api.calls
    # And it must not claim Off while the defroster is still running.
    assert e.hvac_mode == HVACMode.HEAT_COOL


def test_turning_the_climate_off_without_defrost_claims_off_immediately():
    _ha()
    c = load("climate")
    from homeassistant.components.climate import HVACMode
    e, api, _ = _entity(_status())
    with _quiet_refresh(c):
        asyncio.run(e.async_set_hvac_mode(HVACMode.OFF))
    assert len(api.calls) == 1
    assert e.hvac_mode == HVACMode.OFF


def test_rapid_cooling_asks_for_the_coldest_setpoint_the_car_allows():
    """The whole point of the preset. It must come from the vehicle's own
    advertised range rather than a constant, because a trim that starts at 16.0
    would otherwise be sent 15.5 and reject the body - and the accepted request
    from a real car proves the field travels: `paa.ac.temp: 28.5` came back on
    Rapid Warming (#19)."""
    _ha()
    c = load("climate")
    for caps, low, high in (({}, "15.5", "28.5"),
                            ({"ac.min": 16.0, "ac.max": 32.0}, "16.0", "32.0")):
        e, api, _ = _entity(_status(), caps=caps)
        with _quiet_refresh(c):
            asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_COOLING))
        assert api.calls[0][1]["temp"] == low, (caps, api.calls)

        e, api, _ = _entity(_status(), caps=caps)
        with _quiet_refresh(c):
            asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
        assert api.calls[0][1]["temp"] == high, (caps, api.calls)


def test_rapid_cooling_asks_for_both_seats_at_the_highest_level():
    """Level 3 is the top of CLIMATE_SEAT_LEVELS, and cooling ventilates rather
    than heats - swapping those two silently would produce a request that warms
    the seats of someone who asked to be cooled."""
    _ha()
    c = load("climate")
    e, api, _ = _entity(_status())
    with _quiet_refresh(c):
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_COOLING))
    _, kw = api.calls[0]
    assert kw["vent_seats"] == ["11", "19"] and kw["heat_seats"] is None
    assert kw.get("level", "3") == "3"
    # Window venting is part of cooling and must not fire while warming.
    assert kw["vlt"] is True


def test_a_rapid_preset_polls_twice_so_the_seat_entities_catch_up():
    """The seat state arrives in climateStatus on the car's own schedule. A
    single poll eight seconds after firing can land before the seats are
    reported, and nothing followed it - so the seat entities read Off while the
    seats were warming, which is very likely what "it only turns on the heater"
    was (#19). The request itself is proven: the reporter fired the identical
    body by hand and both seats went to high."""
    _ha()
    c = load("climate")
    seen = []
    orig = c.schedule_refresh
    c.schedule_refresh = lambda hass, coord, *delays, **kw: seen.append(delays)
    try:
        e, api, _ = _entity(_status())
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
    finally:
        c.schedule_refresh = orig
    assert len(api.calls) == 1, "the read-back must not have become a second command"
    assert seen and len(seen[0]) >= 2, (
        f"the rapid preset still polls only once: {seen}")
    # Relative and cumulative, so the second read lands well after the first.
    assert sum(seen[0]) >= 20, seen


# ------------------------------- the rapid verdict: accepted is not running ---

def test_an_unconfirmed_rapid_drops_its_optimism_and_says_so():
    """The gateway answers 1000 to a rapid it will never deliver, and the card
    wore that as "running" for the optimistic window while the car sat idle -
    pressed, lit, and quietly un-pressed minutes later (maintainer's own EX5).
    After the last post-command poll, no preClimateActive means every override
    is dropped at once and the silence is said out loud."""
    _ha()
    e, api, c = _entity(data=_status(interior="30.0"))    # no preClimateActive
    sched = []
    orig = c.schedule_refresh
    c.schedule_refresh = lambda h, co, *d, after=None: sched.append((d, after))
    said = []
    e._notify_rapid_silence = lambda what: said.append(what)
    try:
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_COOLING))
        assert e.preset_mode == c.PRESET_RAPID_COOLING, "optimism never showed"
        (delays, after) = sched[0]
        assert delays == (8, 20, 40), "the third look is gone"
        assert callable(after), "no verdict after the last poll"
        after()
        assert e.preset_mode != c.PRESET_RAPID_COOLING, "still lit on no evidence"
        assert e.hvac_mode == c.HVACMode.OFF
        assert said == ["cooling"], "the silence stayed silent"
    finally:
        c.schedule_refresh = orig


def test_a_visibly_running_rapid_is_left_alone():
    """preClimateActive true is the car itself reporting the cycle; the
    verdict must not clear a working state or nag about it."""
    _ha()
    e, api, c = _entity(data=_status(interior="30.0", pre="true"))
    sched = []
    orig = c.schedule_refresh
    c.schedule_refresh = lambda h, co, *d, after=None: sched.append((d, after))
    said = []
    e._notify_rapid_silence = lambda what: said.append(what)
    try:
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
        sched[0][1]()
        assert said == [], "a running cycle was reported as silent"
        assert e.hvac_mode == c.HVACMode.HEAT_COOL
    finally:
        c.schedule_refresh = orig


def test_a_later_command_retires_the_rapid_check():
    """The check runs a minute after the press, whatever came between. Rapid
    cooling turned off within that minute drew "has not reported starting"
    for a cycle the owner had ended, and a second press had the first check
    clear the second one's state."""
    _ha()
    e, api, c = _entity(data=_status(interior="30.0"))    # no preClimateActive
    checks = []
    orig = c.schedule_refresh
    c.schedule_refresh = lambda h, co, *d, after=None: checks.append(after)
    said = []
    e._notify_rapid_silence = lambda what: said.append(what)
    try:
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_COOLING))
        asyncio.run(e.async_set_hvac_mode(c.HVACMode.OFF))
        checks[0]()
        assert said == [], "a cycle the owner ended was reported as silent"
        assert e.hvac_mode == c.HVACMode.OFF, "the Off the owner asked for"

        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
        asyncio.run(e.async_set_preset_mode(c.PRESET_RAPID_WARMING))
        first, second = [a for a in checks if a is not None][-2:]
        first()
        assert said == [] and e.preset_mode == c.PRESET_RAPID_WARMING, (
            "the first press's check cleared the second press")
        second()
        assert said == ["warming"], "the last press still gets its check"
    finally:
        c.schedule_refresh = orig


def test_the_rapid_silence_notice_is_created_and_survives_a_failure():
    """The real _notify_rapid_silence, both paths: it raises a persistent
    notification, and a failure creating it must not propagate - the state
    cleanup that runs before it has to stand."""
    _ha()
    e, api, c = _entity(data=_status(interior="30.0"))

    # Success path: capture the persistent_notification call.
    from homeassistant.components import persistent_notification
    created = []
    orig = persistent_notification.async_create
    persistent_notification.async_create = (
        lambda hass, message, **kw: created.append((message, kw)))
    try:
        e._notify_rapid_silence("cooling")
    finally:
        persistent_notification.async_create = orig
    assert created and "rapid cooling" in created[0][0]
    assert created[0][1]["notification_id"].startswith("geely_rapid_")

    # Failure path: a raising async_create is swallowed, not propagated.
    persistent_notification.async_create = orig
    def _boom(*a, **k):
        raise RuntimeError("notification backend down")
    persistent_notification.async_create = _boom
    try:
        e._notify_rapid_silence("warming")   # must not raise
    finally:
        persistent_notification.async_create = orig


class _Notices:
    """Home Assistant's persistent notifications, as a set of what stands."""

    def __enter__(self):
        from homeassistant.components import persistent_notification as pn
        self.pn, self.real, self.up, self.log = pn, (pn.async_create, pn.async_dismiss), set(), []
        pn.async_create = lambda hass, message, title=None, notification_id=None: (
            self.up.add(notification_id), self.log.append("up"))
        pn.async_dismiss = lambda hass, notification_id: (
            self.up.discard(notification_id), self.log.append("down"))
        return self

    def __exit__(self, *exc):
        self.pn.async_create, self.pn.async_dismiss = self.real


def _reported(inside, sent=None, pre="false", defrost="false"):
    """A status the car sent now, or at `sent`."""
    data = _status(interior=inside, pre=pre, defrost=defrost)
    data["vehicleStatus"]["updateTime"] = str(int((time.time() + 1 if sent is None else sent) * 1000))
    return data


def _silent_press(preset="PRESET_RAPID_WARMING", before="-3.3", by_the_check=None):
    """An entity whose rapid press the car has said nothing of by the check a
    minute later, which reads `by_the_check`: the notice is up. With it, the
    polls that were asked for."""
    e, _, c = _entity(data=_reported(before, sent=time.time() - 9000))
    e.polls, checks, orig = [], [], c.schedule_refresh

    def ask(hass, coordinator, *delays, after=None):
        e.polls.append(delays)
        if after is not None:
            checks.append(after)

    c.schedule_refresh = ask
    try:
        asyncio.run(e.async_set_preset_mode(getattr(c, preset)))
        if by_the_check is not None:
            e.coordinator.data = by_the_check
        checks[-1]()
    finally:
        c.schedule_refresh = orig
    return e, c


def _hear(e, *reports):
    for data in reports:
        e.coordinator.data = data
        e._handle_coordinator_update()


def test_a_cabin_that_warms_takes_the_notice_down():
    """A Starray that had slept: pressed at 06:58, "not confirmed" at 06:59
    with -3.6 degrees inside, and -2.5, 4.9 and 9.0 by 07:05, with
    preClimateActive false all along (#140). Its owner dismissed the notice by
    hand, each time."""
    _ha()
    with _Notices() as notices:
        e, _ = _silent_press(by_the_check=_reported("-3.6"))
        drawn = []
        e.async_write_ha_state = lambda: drawn.append(e.current_temperature)
        _hear(e, _reported("-2.5"), _reported("1.3"))
        assert notices.log == ["up"], "not five degrees yet"
        _hear(e, _reported("1.4"), _reported("9.0"))
        assert notices.log == ["up", "down"] and not notices.up and e._rapid_notice is None
        assert drawn == [-2.5, 1.3, 1.4, 9.0], "every update is still drawn"


def test_the_car_is_asked_once_more_while_the_notice_is_watched():
    """A parked car in the default mode is not polled again for a quarter of
    an hour after the three looks a press takes, and in Manual never: without
    a look of its own the watch heard nothing. What the check itself read
    counts as the first reading, or one look could not tell a rise."""
    _ha()
    with _Notices() as notices:
        e, c = _silent_press(by_the_check=_reported("-3.6"))
        assert e.polls == [(8, 20, 40), (300,)], e.polls
        assert 300 + 30 < c._RAPID_WATCH_S <= 600, "the look has to fall inside the watch"
        assert abs(e._rapid_notice[1] - time.time() - c._RAPID_WATCH_S) < 5
        _hear(e, _reported("9.0"))
        assert notices.log == ["up", "down"]


def test_the_lowest_reading_is_the_one_a_rise_is_held_against():
    """A report can carry an older cabin reading: 17.8 an hour after parking,
    then 7.9 (#140)."""
    _ha()
    with _Notices() as notices:
        e, _ = _silent_press(by_the_check=_reported("17.8"))
        _hear(e, _reported("7.9"), _reported("12.8"))
        assert notices.log == ["up"]
        _hear(e, _reported("12.9"))
        assert notices.log == ["up", "down"]


def test_a_cycle_the_car_reports_late_takes_the_notice_down():
    _ha()
    for preset in ("PRESET_RAPID_COOLING", "PRESET_RAPID_WARMING"):
        with _Notices() as notices:
            e, _ = _silent_press(preset, "30.0", _reported("30.0"))
            _hear(e, _reported("30.0"), _reported("30.0", pre="true"))
            assert notices.log == ["up", "down"], preset


def test_what_does_not_show_the_car_runs_leaves_the_notice():
    _ha()

    def stands(why, *reports, preset="PRESET_RAPID_WARMING", first="2.0", then=None):
        with _Notices() as notices:
            e, c = _silent_press(preset, first, _reported(first))
            if then is not None:
                then(e, c)
            _hear(e, *reports)
            assert notices.log == ["up"], why

    def off(e, c):
        with _quiet_refresh(c):
            asyncio.run(e.async_set_hvac_mode(c.HVACMode.OFF))

    def later(e, c):
        press, _, seen = e._rapid_notice
        e._rapid_notice = (press, time.time() - 1, seen)

    stands("a reading from before the press", _reported("20.0", sent=time.time() - 9000))
    no_time = _reported("20.0")
    del no_time["vehicleStatus"]["updateTime"]
    stands("a reading of no known time", no_time)
    stands("a cabin that cools is not warming", _reported("-9.0"))
    stands("the defroster warms it as well", _reported("20.0", defrost="true"))
    for value in ("", None, "--"):
        stands("no temperature", _reported(value))
    stands("an Off was asked for since", _reported("20.0"), then=off)
    stands("the watch is over", _reported("20.0"), _reported("20.0", pre="true"), then=later)
    # Shade, an open window or yesterday's reading cool a cabin as well.
    stands("a cooling is only ever said by the car", _reported("24.0"),
           preset="PRESET_RAPID_COOLING", first="45.0")
    stands("nor does the sun say it", _reported("51.0"),
           preset="PRESET_RAPID_COOLING", first="45.0")


# ------------------------------------------- both names of the climate API ---

def test_the_unit_and_both_temperatures_read_the_same_under_either_name():
    """Home Assistant from 2026.11 reads the native_ names, earlier versions
    the old ones: each pair has to give the same value, so neither version
    reads a stale or a missing one."""
    _ha()
    from homeassistant.const import UnitOfTemperature
    e, _, _ = _entity(_status(interior=21.5))
    assert e._attr_native_temperature_unit == UnitOfTemperature.CELSIUS
    assert e._attr_temperature_unit == UnitOfTemperature.CELSIUS
    assert e.native_current_temperature == e.current_temperature == 21.5
    assert e.native_target_temperature == e.target_temperature == 22.0
    e2, _, _ = _entity()
    assert e2.native_current_temperature is None and e2.current_temperature is None


def test_home_assistant_s_native_climate_api_finds_nothing_deprecated():
    """From Home Assistant 2026.11 a climate class that provides only the old
    names is served through a shim that logs a warning at every start and
    stops working in 2027.11. A class built on GeelyClimate is checked the
    way GeelyClimate was when it was defined: nothing deprecated is reported,
    and the state Home Assistant builds reads the entity's own values."""
    _ha()
    from homeassistant.components.climate import ClimateEntity
    if not hasattr(ClimateEntity, "native_temperature_unit"):
        skip("this Home Assistant predates the native climate API (2026.11)")
    from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM
    c = load("climate")
    lines = []

    class _Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler, root = _Lines(logging.WARNING), logging.getLogger()
    root.addHandler(handler)
    try:
        type("Derived", (c.GeelyClimate,), {"__module__": c.__name__})
    finally:
        root.removeHandler(handler)
    assert not [line for line in lines if "deprecated" in line], lines

    e, _, _ = _entity(_status(interior=21.5))
    assert e.native_temperature_unit == "°C"
    e.hass.config.units = METRIC_SYSTEM
    attrs = e.state_attributes
    assert (attrs["current_temperature"], attrs["temperature"]) == (21.5, 22.0), attrs
    e.hass.config.units = US_CUSTOMARY_SYSTEM
    attrs = e.state_attributes
    assert (attrs["current_temperature"], attrs["temperature"]) == (71, 72), attrs
