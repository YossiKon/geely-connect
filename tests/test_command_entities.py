"""Command paths of the switch, select and time platforms.

test_entities.py proves the platforms BUILD; this file proves the built
entities FIRE correctly: the exact serviceId / params each command sends,
the state each entity derives from its documented status path, the
optimistic windows that bridge the slow server propagation, and the
GeelyControlError -> HomeAssistantError wrapping the user actually sees.

Everything runs against a recorder fake for the API - no network, and no
sleeps: `schedule_refresh` is replaced with a recorder and the platforms'
`time` modules with a pinned clock, both restored in try/finally.
"""
import ast
import asyncio
import glob
import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import time as dtime

from conftest import FAKE_VIN, have_homeassistant, load
from run import skip

# Any fixed epoch works - only deltas matter. Deliberately in the past, so
# an optimistic window computed against the pinned clock reads as already
# expired if an assert accidentally runs against the real clock.
_PIN = 1_700_000_000.0


# ---------------------------------------------------------------- harness ---

class _Clock:
    """Stands in for the `time` module inside a platform (.time() and
    .monotonic(), which a switch reading the state block calls on a press)."""

    def __init__(self, now: float = _PIN):
        self.now = now

    def time(self):
        return self.now

    def monotonic(self):
        return self.now


class _RefreshRec:
    """Records schedule_refresh(hass, coordinator, *delays) calls."""

    def __init__(self):
        self.calls = []

    def __call__(self, hass, coordinator, *delays, **kw):
        self.calls.append(delays)


class _Api:
    """Recorder fake for bundle["api"]: logs every call, optionally raises."""

    def __init__(self, raise_=None):
        self.calls = []
        self.raise_ = raise_

    def control(self, service_id, parameters=None, command="start", duration=0):
        self.calls.append(("control", service_id, parameters, command, duration))
        if self.raise_ is not None:
            raise self.raise_
        return {"code": "1000"}

    def scheduled_charging_set(self, *, command, start_time, end_time,
                               rbc_target="2", rbc="2", charge_model="0"):
        self.calls.append(("scheduled_charging_set", {
            "command": command, "start_time": start_time,
            "end_time": end_time, "rbc_target": rbc_target,
            "charge_model": charge_model}))
        if self.raise_ is not None:
            raise self.raise_
        return {"code": "1000"}

    def scheduled_charging_set_slot_2(self, *, command, start_time, end_time, day):
        self.calls.append(("slot_2", command, start_time, end_time, day))
        if self.raise_ is not None:
            raise self.raise_
        return {"code": "1000"}

    def without_secrets(self, text):
        # The platforms quote an error and an answer through the client (the
        # real one is GeelyApi.without_secrets); this fake holds no secrets.
        return str(text)


class _Coord:
    last_update_success = True

    def __init__(self, data):
        self.data = data

    def async_add_listener(self, cb, *a, **k):
        return lambda: None


class _Entry:
    entry_id = "e1"
    data = {"vin": FAKE_VIN, "pressure_unit": "psi"}
    options: dict = {}

    def async_on_unload(self, fn):
        return fn


class _Hass:
    def __init__(self):
        self.data = {}

    async def async_add_executor_job(self, fn, *args):
        return fn(*args)

    def async_create_task(self, coro, *a, **k):
        coro.close()
        return None


def _status(climate=None, ev=None, state=None, sched=None):
    return {
        "vehicleStatus": {
            "basicVehicleStatus": {},
            "additionalVehicleStatus": {
                "climateStatus": climate if climate is not None else {},
                "electricVehicleStatus": ev if ev is not None else {},
            },
        },
        "_state": state if state is not None else {},
        "_scheduled_charging": sched if sched is not None else {},
    }


def _bundle(data, api=None, caps=None):
    hass = _Hass()
    b = {"api": api if api is not None else _Api(),
         "coordinator": _Coord(data), "vin": FAKE_VIN,
         "device_name": "Geely EX5 (0000)", "capabilities": caps or {}}
    hass.data["geely_connect"] = {"e1": b}
    return hass, b


@contextmanager
def _patched(mod, **attrs):
    """Swap module attributes for the duration of a with-block."""
    old = {k: getattr(mod, k) for k in attrs}
    for k, v in attrs.items():
        setattr(mod, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(mod, k, v)


def _quiet(ent):
    """Entities call async_write_ha_state after a fire; a bare stub has no
    hass to write to, so silence it on the instance."""
    ent.async_write_ha_state = lambda: None
    return ent


def _expect_error(coro):
    """Run a command; it must raise HomeAssistantError. Returns the error."""
    from homeassistant.exceptions import HomeAssistantError
    logging.disable(logging.CRITICAL)   # the failure paths log tracebacks
    try:
        asyncio.run(coro)
    except HomeAssistantError as e:
        assert FAKE_VIN not in str(e), "VIN leaked into user-facing error text"
        return e
    finally:
        logging.disable(logging.NOTSET)
    raise AssertionError("HomeAssistantError not raised")


def _switch_def(sw, key):
    return next(d for d in sw.SWITCH_DEFS if d[0] == key)


def _seat(sel, hass, bundle, key):
    defn = next(d for d in sel.SEAT_DEFS if d[0] == key)
    return _quiet(sel.GeelySeatLevel(hass, bundle, *defn))


# ------------------------------------------------------- switch: GeelySwitch ---

def test_charging_switch_sends_the_documented_rcs_params():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    hass, b = _bundle(_status(), api=api)
    ent = sw.GeelySwitch(hass, b, *_switch_def(sw, "charging")[:-1])
    rec = _RefreshRec()
    with _patched(sw, schedule_refresh=rec):
        asyncio.run(ent.async_turn_on())
        asyncio.run(ent.async_turn_off())
    assert api.calls == [
        ("control", "RCS", [{"key": "operation", "value": "1"},
                            {"key": "rcs.restart", "value": "1"}], "start", 0),
        ("control", "RCS", [{"key": "operation", "value": "0"},
                            {"key": "rcs.terminate", "value": "1"}], "stop", 0),
    ], api.calls
    assert rec.calls == [(8,), (8,)], rec.calls


def test_parking_comfort_switch_fires_rsm_with_no_params():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    hass, b = _bundle(_status(), api=api)
    ent = sw.GeelySwitch(hass, b, *_switch_def(sw, "parking_comfort")[:-1])
    with _patched(sw, schedule_refresh=_RefreshRec()):
        asyncio.run(ent.async_turn_on())
        asyncio.run(ent.async_turn_off())
    assert api.calls == [("control", "RSM", [], "start", 0),
                         ("control", "RSM", [], "stop", 0)], api.calls


def test_a_parking_comfort_press_reads_the_state_block_after_its_hold():
    """Its state is in the vehicle-state block, which the poller reads only
    every few polls, and nothing redraws a switch when its 45 s hold lapses.
    So a press asks the polls up to a refresh just after the hold for the
    block - one refresh, as before, not an extra one. Charging reads the main
    status block, and a Geely EM entry reads no state block: both keep the
    plain refresh at 8 s."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")

    class _NoStateApi(_Api):
        serves_state = False        # a Geely EM entry reads no state block

    hass, b = _bundle(_status(state={"parkComfortState": "1"}))
    b["poll_state"] = {}
    rec = _RefreshRec()
    parking = sw.GeelySwitch(hass, b, *_switch_def(sw, "parking_comfort")[:-1])
    with _patched(sw, schedule_refresh=rec):
        asyncio.run(parking.async_turn_on())
    assert b["poll_state"]["state_until"] > time.monotonic() + 85, b["poll_state"]
    assert rec.calls == [(48,)], rec.calls

    for key, api in (("charging", _Api()), ("parking_comfort", _NoStateApi())):
        b["poll_state"].clear()
        rec.calls.clear()
        b["api"] = api
        ent = sw.GeelySwitch(hass, b, *_switch_def(sw, key)[:-1])
        with _patched(sw, schedule_refresh=rec):
            asyncio.run(ent.async_turn_on())
        assert b["poll_state"] == {} and rec.calls == [(8,)], (
            key, b["poll_state"], rec.calls)


def test_generic_switch_state_comes_from_its_declared_path():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    data = _status(ev={"statusOfChargerConnection": "3"})
    hass, b = _bundle(data)
    charging = sw.GeelySwitch(hass, b, *_switch_def(sw, "charging")[:-1])
    assert charging.is_on is True
    data["vehicleStatus"]["additionalVehicleStatus"][
        "electricVehicleStatus"]["statusOfChargerConnection"] = "0"
    assert charging.is_on is False
    # The path being absent no longer means unknown for THIS switch: the
    # charging composite does not need statusOfChargerConnection, so a trim
    # that omits it still gets a real answer (False here - no contactor, no
    # current). The generic missing-value rule is pinned on another switch
    # below, where it still applies.
    hass2, b2 = _bundle(_status())          # path absent entirely
    assert sw.GeelySwitch(hass2, b2, *_switch_def(sw, "charging")[:-1]).is_on is False
    parking = sw.GeelySwitch(hass2, b2, *_switch_def(sw, "parking_comfort")[:-1])
    assert parking.is_on is None, "a switch with no composite still reads unknown"


def test_parking_comfort_is_on_only_while_parkcomfortstate_reads_2():
    """The app's own decode (#45): 2 is on and every other value off. An EX5
    read 1 with the feature off and 2 with Camping mode switched on; a P145-J1
    read 1 with it off, beside five other `*State` fields at 1 (#13), which is
    why reading the field as truthy pinned the switch to `on`."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")

    def is_on(state):
        hass, b = _bundle(_status(state=state))
        return sw.GeelySwitch(
            hass, b, *_switch_def(sw, "parking_comfort")[:-1]).is_on

    for raw, expected in (("2", True), (2, True), ("1", False), (1, False),
                          ("0", False)):
        assert is_on({"parkComfortState": raw}) is expected, raw
    p145 = {k: "1" for k in ("parkComfortState", "activateState",
                             "inhibitionState", "liveDetectionState",
                             "positionUploadState", "svtState")}
    assert is_on(p145) is False
    # A state block without the field is no reading at all, not an off -
    # and nor is a payload with no state block, which is all a Geely EM
    # entry polls.
    assert is_on({"svtState": "1"}) is None
    no_block = {k: v for k, v in _status().items() if k != "_state"}
    hass, b = _bundle(no_block)
    assert sw.GeelySwitch(
        hass, b, *_switch_def(sw, "parking_comfort")[:-1]).is_on is None


def test_a_rejected_generic_switch_command_raises_homeassistanterror():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    gce = load("api").GeelyControlError
    rec = _RefreshRec()

    boom = gce("8070", "The last request has not yet been executed")
    api = _Api(raise_=boom)
    hass, b = _bundle(_status(), api=api)
    ent = sw.GeelySwitch(hass, b, *_switch_def(sw, "charging")[:-1])
    with _patched(sw, schedule_refresh=rec):
        e = _expect_error(ent.async_turn_on())
    assert "Geely RCS: The last request has not yet been executed" in str(e), e
    assert e.__cause__ is boom
    assert rec.calls == [], "a failed command must not schedule a refresh"

    api2 = _Api(raise_=RuntimeError("socket closed"))
    hass2, b2 = _bundle(_status(), api=api2)
    ent2 = sw.GeelySwitch(hass2, b2, *_switch_def(sw, "charging")[:-1])
    with _patched(sw, schedule_refresh=rec):
        e2 = _expect_error(ent2.async_turn_off())
    assert "Geely RCS failure: socket closed" in str(e2), e2
    assert rec.calls == []


def test_a_busy_car_is_said_in_the_user_s_language():
    """A press refused because the car was not done with the command before
    carries the key of Home Assistant's own message for it, and the server's
    words as its text. Any other refusal has those words only."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw, gce = load("switch"), load("api").GeelyControlError
    busy = "The last request has not yet been executed, please send the command later!"
    for code, words, key in (("8070", busy, "car_busy"), (8070, "code 8070", "car_busy"),
                             ("8500", busy, "car_busy"), ("1404", "Operation failed", None)):
        hass, b = _bundle(_status(), api=_Api(raise_=gce(code, words)))
        with _patched(sw, schedule_refresh=_RefreshRec()):
            e = _expect_error(sw.GeelySwitch(hass, b, *_switch_def(sw, "charging")[:-1]).async_turn_on())
        assert e.translation_key == key and e.translation_domain == (key and "geely_connect"), (code, e.translation_key)
        assert str(e) == f"Geely RCS: {words}", e
    with open(os.path.join(os.path.dirname(sw.__file__), "strings.json"), encoding="utf-8") as f:
        assert "car_busy" in json.load(f)["exceptions"]


def test_every_refused_command_is_raised_by_car_refused():
    """The platforms' and the services' alike: an `except GeelyControlError`
    that raises an error of its own would show the server's English for a busy
    car (test_a_busy_car_is_said_in_the_user_s_language)."""
    raised = {}
    for path in sorted(glob.glob(os.path.join(os.path.dirname(load("helpers").__file__), "*.py"))):
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and node.type and "GeelyControlError" in {
                    n.id for n in ast.walk(node.type) if isinstance(n, ast.Name)}:
                for r in ast.walk(node):
                    if isinstance(r, ast.Raise) and r.exc is not None:
                        raised[os.path.basename(path), r.lineno] = ast.unparse(r.exc).split("(")[0]
    assert len(raised) > 14 and set(raised.values()) == {"car_refused"}, raised


def test_capability_flags_skip_exactly_the_flagged_switches():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    # Flag off the two table-driven switches: the four dedicated classes stay.
    hass, b = _bundle(_status(), caps={"parking_comfort.enabled": False,
                                       "charging.enabled": False})
    got = []
    asyncio.run(sw.async_setup_entry(hass, _Entry(), lambda e, *a, **k: got.extend(e)))
    assert sorted(type(e).__name__ for e in got) == [
        "GeelyDefrostSwitch", "GeelyGCleanSwitch",
        "GeelyScheduledChargingSwitch", "GeelyWindowVentilationSwitch"], got
    # Flag off everything else: only the table-driven parking switch is left
    # (charging.enabled=False kills both the RCS switch and - together with
    # scheduled_charging.enabled=False - the scheduled-charging switch).
    hass, b = _bundle(_status(), caps={
        "windows.enabled": False, "gclean.enabled": False,
        "defrost.enabled": False, "scheduled_charging.enabled": False,
        "charging.enabled": False})
    got = []
    asyncio.run(sw.async_setup_entry(hass, _Entry(), lambda e, *a, **k: got.extend(e)))
    assert [type(e).__name__ for e in got] == ["GeelySwitch"], got
    assert got[0]._attr_unique_id == f"geely_{FAKE_VIN}_sw_parking_comfort"


# ------------------------------------------------ switch: dedicated classes ---

def test_window_ventilation_commands_and_state():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    climate = {"winStatusDriver": "2", "winStatusPassenger": "2",
               "winStatusDriverRear": "2", "winStatusPassengerRear": "2"}
    data = _status(climate=climate)
    hass, b = _bundle(data, api=api)
    ent = sw.GeelyWindowVentilationSwitch(hass, b)
    rec = _RefreshRec()
    with _patched(sw, schedule_refresh=rec):
        asyncio.run(ent.async_turn_on())
        asyncio.run(ent.async_turn_off())
    assert api.calls == [
        ("control", "RWS_2", [{"key": "target", "value": "ventilate"}], "start", 0),
        ("control", "RWS_2", [{"key": "target", "value": "window"}], "stop", 0),
    ], api.calls
    assert rec.calls == [(8,), (8,)]
    assert ent.is_on is False                 # all four corners closed
    climate["winStatusDriver"] = "1"
    assert ent.is_on is True                  # any corner off its stop


def test_window_ventilation_on_a_1_0_car_sends_what_its_app_sends():
    """An E2's app cracks the windows with RWS `rws: ventilate` start and
    closes them with the same parameter on stop (#72). RWS_2 was forwarded to
    that car and never carried out."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    hass, b = _bundle(_status(climate={}), api=api, caps={"windows.rws_1_0": True})
    ent = sw.GeelyWindowVentilationSwitch(hass, b)
    with _patched(sw, schedule_refresh=_RefreshRec()):
        asyncio.run(ent.async_turn_on())
        asyncio.run(ent.async_turn_off())
    assert api.calls == [
        ("control", "RWS", [{"key": "rws", "value": "ventilate"}], "start", 0),
        ("control", "RWS", [{"key": "rws", "value": "ventilate"}], "stop", 0),
    ], api.calls
    hass2, b2 = _bundle(_status())
    assert sw.GeelyWindowVentilationSwitch(hass2, b2).is_on is None


def test_gclean_commands_carry_cabin_and_six_seconds():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    hass, b = _bundle(_status(), api=api)
    ent = sw.GeelyGCleanSwitch(hass, b)
    rec = _RefreshRec()
    with _patched(sw, schedule_refresh=rec):
        asyncio.run(ent.async_turn_on())
        asyncio.run(ent.async_turn_off())
    assert api.calls == [
        ("control", "RCC_2", [{"key": "rcc.ventilation", "value": "cabin"}], "start", 6),
        ("control", "RCC_2", [{"key": "rcc.ventilation", "value": "cabin"}], "stop", 6),
    ], api.calls
    assert rec.calls == [(8,), (8,)]


def test_gclean_state_and_the_ac_defrost_mutex():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    climate = {}
    data = _status(climate=climate)
    hass, b = _bundle(data)
    ent = sw.GeelyGCleanSwitch(hass, b)
    assert ent.is_on is None                  # no airBlowerActive reported
    climate["airBlowerActive"] = "true"
    assert ent.is_on is True
    climate["airBlowerActive"] = "false"
    assert ent.is_on is False
    assert ent.available is True
    climate["preClimateActive"] = "true"      # AC on -> car rejects G-clean
    assert ent.available is False
    climate["preClimateActive"] = "false"
    climate["defrost"] = "true"               # defrost on -> same mutex
    assert ent.available is False
    climate["defrost"] = "false"
    assert ent.available is True
    b["coordinator"].last_update_success = False
    try:
        assert ent.available is False         # coordinator failure wins
    finally:
        b["coordinator"].last_update_success = True


def test_defrost_commands_carry_conditioner_2_level_2():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    hass, b = _bundle(_status(), api=api)
    ent = sw.GeelyDefrostSwitch(hass, b)
    rec = _RefreshRec()
    with _patched(sw, schedule_refresh=rec):
        asyncio.run(ent.async_turn_on())
        asyncio.run(ent.async_turn_off())
    params = [{"key": "rce.conditioner", "value": "2"},
              {"key": "rce.level", "value": "2"}]
    assert api.calls == [("control", "RCE_2", params, "start", 90),
                        ("control", "RCE_2", params, "stop", 0)], api.calls
    assert rec.calls == [(8,), (8,)]


def test_defrost_state_reads_climate_defrost():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    climate = {}
    hass, b = _bundle(_status(climate=climate))
    ent = sw.GeelyDefrostSwitch(hass, b)
    assert ent.is_on is None
    climate["defrost"] = "true"
    assert ent.is_on is True
    climate["defrost"] = "false"
    assert ent.is_on is False


# ------------------------------------------- switch: steering wheel heat ---
# The command is a capture of the official app's own button (#4, 2026-08-10),
# not a guess: rce.heat carries "steering_wheel" - an underscore, where every
# seat name on the same key is hyphenated - with no rce.level, and the app's
# start uses scheduling duration 48. These tests pin that capture.

def test_steering_wheel_heat_sends_the_captured_command():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    hass, b = _bundle(_status(climate={"steerWhlHeatingSts": "2"}), api=api)
    ent = _quiet(sw.GeelySteeringWheelHeatSwitch(hass, b))
    rec = _RefreshRec()
    with _patched(sw, schedule_refresh=rec):
        asyncio.run(ent.async_turn_on())
        asyncio.run(ent.async_turn_off())
    params = [{"key": "rce.heat", "value": "steering_wheel"}]
    assert api.calls == [("control", "RCE_2", params, "start", 48),
                         ("control", "RCE_2", params, "stop", 0)], api.calls
    # The field lags, so the switch polls the car twice after each command.
    assert rec.calls == [(8, 30), (8, 30)]


def test_steering_wheel_heat_shows_its_requested_state_optimistically():
    """The owner reported the toggle "very slow to respond" (#4): the field lags,
    so a press must show its requested state at once and only defer to the field
    once the optimistic window has passed."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    climate = {"steerWhlHeatingSts": "2"}   # car says off
    hass, b = _bundle(_status(climate=climate), api=_Api())
    ent = _quiet(sw.GeelySteeringWheelHeatSwitch(hass, b))
    with _patched(sw, schedule_refresh=_RefreshRec()):
        asyncio.run(ent.async_turn_on())
    assert ent.is_on is True, "must show on at once, before the field catches up"
    ent._optimistic_until = 0.0             # window elapsed
    assert ent.is_on is False, "then it defers to the real field again"


def test_steering_wheel_heat_state_reads_the_measured_convention():
    """1 = heating at any level, 2 = off, 0 = not fitted (#4). 0 and absence
    must both read unknown - reporting 0 as "off" is what v1.27.0 got wrong."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    climate = {}
    hass, b = _bundle(_status(climate=climate))
    ent = sw.GeelySteeringWheelHeatSwitch(hass, b)
    assert ent.is_on is None                      # field absent
    for raw, expect in (("1", True), (1, True), ("2", False), (2, False),
                        ("0", None), (0, None), ("banana", None)):
        climate["steerWhlHeatingSts"] = raw
        assert ent.is_on is expect, raw


def test_steering_wheel_heat_switch_exists_only_on_evidence():
    """Not default-permissive like the other gates: the switch appears when
    the catalogue advertises the wheel OR the status field uses the fitted
    1/2 convention - never on a car reading 0, and never on no data."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")

    def built(data, caps):
        hass, b = _bundle(data, caps=caps)
        got = []
        asyncio.run(sw.async_setup_entry(hass, _Entry(),
                                         lambda e, *a, **k: got.extend(e)))
        return [type(e).__name__ for e in got]

    assert "GeelySteeringWheelHeatSwitch" in built(
        _status(), {"steering_wheel_heat.enabled": True})
    assert "GeelySteeringWheelHeatSwitch" in built(
        _status(climate={"steerWhlHeatingSts": "2"}), {})
    assert "GeelySteeringWheelHeatSwitch" not in built(
        _status(climate={"steerWhlHeatingSts": "0"}), {})
    assert "GeelySteeringWheelHeatSwitch" not in built(_status(), {})


def test_a_rejected_steering_wheel_command_raises_homeassistanterror():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    gce = load("api").GeelyControlError
    rec = _RefreshRec()

    boom = gce("8070", "The last request has not yet been executed")
    hass, b = _bundle(_status(), api=_Api(raise_=boom))
    ent = sw.GeelySteeringWheelHeatSwitch(hass, b)
    with _patched(sw, schedule_refresh=rec):
        e = _expect_error(ent.async_turn_on())
    assert "Geely Steering Wheel Heat: The last request" in str(e), e
    assert e.__cause__ is boom
    assert rec.calls == [], "a failed command must not schedule a refresh"

    hass2, b2 = _bundle(_status(), api=_Api(raise_=RuntimeError("socket closed")))
    ent2 = sw.GeelySteeringWheelHeatSwitch(hass2, b2)
    with _patched(sw, schedule_refresh=rec):
        e2 = _expect_error(ent2.async_turn_off())
    assert "Geely Steering Wheel Heat failure: socket closed" in str(e2), e2
    assert rec.calls == []


# ------------------------------------------- switch: scheduled charging ---

def test_scheduled_charging_switch_writes_the_full_body():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    sched = {"rbcStartTime": "22:30", "rbcEndTime": "06:15",
             "rbcTarget": "1", "rbcModel": "5", "bcCycleActive": "false"}
    data = _status(sched=sched)
    hass, b = _bundle(data, api=api)
    ent = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
    rec, clock = _RefreshRec(), _Clock()
    with _patched(sw, schedule_refresh=rec, time=clock):
        asyncio.run(ent.async_turn_on())
    # The whole current schedule rides along - only `command` flips.
    assert api.calls == [("scheduled_charging_set", {
        "command": "start", "start_time": "22:30", "end_time": "06:15",
        "rbc_target": "1", "charge_model": "5"})], api.calls
    # Peer entities read the flip from the patched coordinator data.
    assert sched["bcCycleActive"] == "true"
    assert ent._optimistic_on is True
    assert ent._optimistic_until == clock.now + 60
    assert rec.calls == [(15, 20, 20)], rec.calls


def test_scheduled_charging_switch_defaults_an_empty_schedule():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    data = _status(sched={})
    hass, b = _bundle(data, api=api)
    ent = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
    with _patched(sw, schedule_refresh=_RefreshRec(), time=_Clock()):
        asyncio.run(ent.async_turn_off())
    assert api.calls == [("scheduled_charging_set", {
        "command": "stop", "start_time": "23:00", "end_time": "07:00",
        "rbc_target": "2", "charge_model": "0"})], api.calls
    assert data["_scheduled_charging"]["bcCycleActive"] == "false"


def test_scheduled_charging_is_on_and_its_60s_optimistic_hold():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:00",
             "bcCycleActive": "true"}
    data = _status(sched=sched)
    hass, b = _bundle(data, api=_Api())
    ent = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
    rec, clock = _RefreshRec(), _Clock()
    with _patched(sw, schedule_refresh=rec, time=clock):
        assert ent.is_on is True              # from bcCycleActive
        asyncio.run(ent.async_turn_off())
        assert ent.is_on is False             # optimistic, immediately
        # The server keeps reporting the STALE state for ~30s - the
        # override must not be defeated by it.
        sched["bcCycleActive"] = "true"
        assert ent.is_on is False
        clock.now += 61                       # hold expires after 60s
        assert ent.is_on is True              # back to reading the server
    # State derivations without any optimistic override:
    hass2, b2 = _bundle(_status(sched={}))
    assert sw.GeelyScheduledChargingSwitch(hass2, b2).is_on is None
    hass3, b3 = _bundle(_status(sched={"rbcStartTime": "23:00"}))
    # Schedule data present but bcCycleActive absent = schedule OFF, not unknown.
    assert sw.GeelyScheduledChargingSwitch(hass3, b3).is_on is False


def test_every_dedicated_switch_wraps_rejections_in_homeassistanterror():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    gce = load("api").GeelyControlError
    cases = [
        (sw.GeelyWindowVentilationSwitch, "Geely Window Ventilation"),
        (sw.GeelyGCleanSwitch, "Geely G-Clean"),
        (sw.GeelyDefrostSwitch, "Geely Defrost"),
        (sw.GeelyScheduledChargingSwitch, "Geely Scheduled Charging"),
    ]
    rec = _RefreshRec()
    for cls, label in cases:
        # A server rejection carries the server's message.
        api = _Api(raise_=gce("failure", "Operation failed"))
        sched = {"rbcStartTime": "23:00"}
        hass, b = _bundle(_status(sched=sched), api=api)
        ent = _quiet(cls(hass, b))
        with _patched(sw, schedule_refresh=rec, time=_Clock()):
            e = _expect_error(ent.async_turn_on())
        assert f"{label}: Operation failed" in str(e), (label, e)
        # An unexpected exception is wrapped, not swallowed.
        api2 = _Api(raise_=RuntimeError("boom"))
        hass2, b2 = _bundle(_status(sched={"rbcStartTime": "23:00"}), api=api2)
        ent2 = _quiet(cls(hass2, b2))
        with _patched(sw, schedule_refresh=rec, time=_Clock()):
            e2 = _expect_error(ent2.async_turn_off())
        assert f"{label} failure: boom" in str(e2), (label, e2)
    assert rec.calls == [], "a failed command must not schedule a refresh"
    # The scheduled-charging failure must leave no optimistic residue and
    # must not patch the coordinator's schedule.
    assert ent._optimistic_on is None and ent2._optimistic_on is None
    assert "bcCycleActive" not in sched


# ------------------------------------------------------------------ select ---

def test_seat_selects_send_level_and_seat_params():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sel = load("select")
    api = _Api()
    hass, b = _bundle(_status(), api=api)
    heat = _seat(sel, hass, b, "seat_heat_driver")
    vent = _seat(sel, hass, b, "seat_vent_passenger")
    rec, clock = _RefreshRec(), _Clock()
    with _patched(sel, schedule_refresh=rec, time=clock):
        asyncio.run(heat.async_select_option("High"))
        asyncio.run(heat.async_select_option("Off"))
        asyncio.run(vent.async_select_option("Low"))
    assert api.calls == [
        ("control", "RCE_2", [{"key": "rce.level", "value": "3"},
                              {"key": "rce.heat", "value": "front-left"}], "start", 90),
        ("control", "RCE_2", [{"key": "rce.level", "value": "0"},
                              {"key": "rce.heat", "value": "front-left"}], "stop", 90),
        ("control", "RCE_2", [{"key": "rce.level", "value": "1"},
                              {"key": "rce.ventilation", "value": "front-right"}], "start", 90),
    ], api.calls
    assert rec.calls == [(8, 17)] * 3, rec.calls


def test_an_unknown_seat_level_is_ignored_not_sent():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sel = load("select")
    api = _Api()
    hass, b = _bundle(_status(), api=api)
    ent = _seat(sel, hass, b, "seat_heat_driver")
    rec = _RefreshRec()
    logging.disable(logging.CRITICAL)         # it warns, deliberately
    try:
        with _patched(sel, schedule_refresh=rec):
            asyncio.run(ent.async_select_option("Turbo"))
    finally:
        logging.disable(logging.NOTSET)
    assert api.calls == [] and rec.calls == [], (api.calls, rec.calls)


def test_seat_state_decoding_heat_and_vent_disagree_on_purpose():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sel = load("select")
    climate = {}
    hass, b = _bundle(_status(climate=climate))
    heat = _seat(sel, hass, b, "seat_heat_driver")
    vent = _seat(sel, hass, b, "seat_vent_driver")
    assert heat.current_option == "Off"       # nothing reported
    # HEAT: *HeatSts is the level directly.
    for sts, want in (("3", "High"), ("2", "Medium"), ("1", "Low"), ("0", "Off"),
                      ("x", "Off"), ("7", "Off"), ("-1", "Off")):
        climate["drvHeatSts"] = sts
        assert heat.current_option == want, (sts, heat.current_option)
    # VENT: *VentSts is a 1=on / 2=off flag; the level lives in *VentDetail.
    climate["drvVentSts"], climate["drvVentDetail"] = "2", "3"
    assert vent.current_option == "Off"       # sts says off, detail ignored
    climate["drvVentSts"] = "1"
    assert vent.current_option == "High"
    climate["drvVentDetail"] = "2"
    assert vent.current_option == "Medium"
    del climate["drvVentDetail"]
    assert vent.current_option == "Off"       # on with no level reads Off
    climate["drvVentDetail"] = "x"
    assert vent.current_option == "Off"
    climate["drvVentDetail"] = "9"
    assert vent.current_option == "Off"       # out of range


def test_seat_select_optimism_drops_on_server_match_or_timeout():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sel = load("select")
    api = _Api()
    climate = {"drvHeatSts": "0"}
    hass, b = _bundle(_status(climate=climate), api=api)
    ent = _seat(sel, hass, b, "seat_heat_driver")
    rec, clock = _RefreshRec(), _Clock()
    with _patched(sel, schedule_refresh=rec, time=clock):
        asyncio.run(ent.async_select_option("High"))
        assert ent.current_option == "High"   # server still stale at "0"
        climate["drvHeatSts"] = "3"           # server caught up
        assert ent.current_option == "High"
        assert ent._optimistic_option is None, "override not dropped on match"
        climate["drvHeatSts"] = "0"           # override gone - server rules
        assert ent.current_option == "Off"
        asyncio.run(ent.async_select_option("Low"))
        assert ent.current_option == "Low"
        clock.now += 31                       # 30s window expires
        assert ent.current_option == "Off"


def test_a_rejected_seat_command_sets_no_optimistic_state():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sel = load("select")
    gce = load("api").GeelyControlError
    rec = _RefreshRec()
    api = _Api(raise_=gce("8070", "The last request has not yet been executed"))
    hass, b = _bundle(_status(climate={"drvHeatSts": "0"}), api=api)
    ent = _seat(sel, hass, b, "seat_heat_driver")
    with _patched(sel, schedule_refresh=rec, time=_Clock()):
        e = _expect_error(ent.async_select_option("High"))
        assert "Geely seat heat (front-left): The last request" in str(e), e
        # Fire-first: a rejected command must not make the UI lie.
        assert ent._optimistic_option is None
        assert ent.current_option == "Off"
    api2 = _Api(raise_=RuntimeError("boom"))
    hass2, b2 = _bundle(_status(), api=api2)
    ent2 = _seat(sel, hass2, b2, "seat_vent_driver")
    with _patched(sel, schedule_refresh=rec, time=_Clock()):
        e2 = _expect_error(ent2.async_select_option("Medium"))
    assert "Geely seat vent failure: boom" in str(e2), e2
    assert rec.calls == []


# -------------------------------------------------------------------- time ---

def test_hhmm_parse_and_format():
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    assert t._parse_hhmm("23:05") == dtime(23, 5)
    assert t._parse_hhmm("7:5") == dtime(7, 5)
    assert t._parse_hhmm(None) is None
    assert t._parse_hhmm("") is None
    assert t._parse_hhmm("0705") is None      # no colon
    assert t._parse_hhmm("xx:yy") is None     # not numbers
    assert t._parse_hhmm("25:00") is None     # not a valid hour
    assert t._parse_hhmm(2300) is None        # a number, not a time string
    assert t._fmt_hhmm(dtime(7, 5)) == "07:05"
    assert t._fmt_hhmm(dtime(23, 59)) == "23:59"


def test_an_e2_catalogue_gets_its_slot_2_schedule_and_no_charge_switch():
    """The chain, end to end: the 1.0-scheme rows two real E2s declare (#72)
    go through capabilities.parse, and out the other side there is no
    Charging switch - the app has no start/stop there - while Scheduled
    Charging and its two times exist, set up for slot 2."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    cap = load("capabilities")
    sw = load("switch")
    t = load("time")
    caps = cap.parse([
        {"functionId": "remote_charge_1", "valueEnable": True,
         "valueEnum": "remote_charge_1_chargestart",
         "paramsJson": [{"nameKey": "remote_charge_1_chargestarttime",
                         "config": "remote_charge_1_chargestart"}]},
        {"functionId": "remote_appointment_charging", "valueEnable": True,
         "paramsJson": [{"nameKey": "booking_travel_1_AC", "config": "booking_travel_1_AC"},
                        {"nameKey": "remote_charge_1_chargestarttime",
                         "config": "remote_charge_1_chargestart"}]},
        {"functionId": "honk_flash", "valueEnable": True},
    ])
    hass, b = _bundle(_status(), caps=caps)
    got = []
    asyncio.run(sw.async_setup_entry(hass, _Entry(), lambda e, *a, **k: got.extend(e)))
    names = sorted(type(e).__name__ for e in got)
    sched = next(e for e in got if type(e).__name__ == "GeelyScheduledChargingSwitch")
    assert sched._slot_2 is True
    uids = [e._attr_unique_id for e in got]
    assert f"geely_{FAKE_VIN}_sw_charging" not in uids, got
    # Parking Comfort goes with them on a 1.0 catalogue - the app has no such
    # option on that car (#72) - while the dedicated switches survive, so the
    # rule cut exactly the controls the owner reported pressing to no effect.
    assert f"geely_{FAKE_VIN}_sw_parking_comfort" not in uids, got
    assert "GeelyWindowVentilationSwitch" in names and "GeelyDefrostSwitch" in names, names
    got = []
    asyncio.run(t.async_setup_entry(hass, _Entry(), lambda e, *a, **k: got.extend(e)))
    assert [(e._kind, e._slot_2) for e in got] == [("start", True), ("end", True)], got


def test_time_entities_skip_only_when_both_capability_flags_deny():
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    hass, b = _bundle(_status(), caps={"scheduled_charging.enabled": False,
                                       "charging.enabled": False})
    got = []
    asyncio.run(t.async_setup_entry(hass, _Entry(), lambda e, *a, **k: got.extend(e)))
    assert got == [], got
    # One flag still on keeps the pair (the two flags are alternates).
    hass, b = _bundle(_status(), caps={"scheduled_charging.enabled": False})
    got = []
    asyncio.run(t.async_setup_entry(hass, _Entry(), lambda e, *a, **k: got.extend(e)))
    assert sorted(e._attr_unique_id for e in got) == [
        f"geely_{FAKE_VIN}_time_scheduled_charging_end",
        f"geely_{FAKE_VIN}_time_scheduled_charging_start"], got


def test_time_set_writes_the_full_body_and_preserves_the_command():
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    api = _Api()
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:00",
             "bcCycleActive": "true", "rbcTarget": "1", "rbcModel": "4"}
    data = _status(sched=sched)
    hass, b = _bundle(data, api=api)
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    rec, clock = _RefreshRec(), _Clock()
    with _patched(t, schedule_refresh=rec, time_mod=clock):
        asyncio.run(start.async_set_value(dtime(21, 45)))
    # Full body: new start, UNCHANGED end/target/model, and command=start
    # because the schedule is currently active - editing the time alone
    # must not toggle it.
    assert api.calls == [("scheduled_charging_set", {
        "command": "start", "start_time": "21:45", "end_time": "07:00",
        "rbc_target": "1", "charge_model": "4"})], api.calls
    # Coordinator data is patched so the switch reads the fresh time.
    assert sched["rbcStartTime"] == "21:45"
    assert rec.calls == [(15, 20, 20)], rec.calls


def test_time_set_on_an_inactive_or_empty_schedule_keeps_it_off():
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    api = _Api()
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:00"}  # no bcCycleActive
    hass, b = _bundle(_status(sched=sched), api=api)
    end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
        asyncio.run(end.async_set_value(dtime(6, 30)))
    assert api.calls == [("scheduled_charging_set", {
        "command": "stop", "start_time": "23:00", "end_time": "06:30",
        "rbc_target": "2", "charge_model": "0"})], api.calls
    assert sched["rbcEndTime"] == "06:30"
    # A car with no schedule at all falls back to the documented defaults.
    api2 = _Api()
    hass2, b2 = _bundle(_status(sched={}), api=api2)
    start2 = _quiet(t.GeelyScheduledChargingTime(hass2, b2, "start"))
    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
        asyncio.run(start2.async_set_value(dtime(1, 5)))
    assert api2.calls == [("scheduled_charging_set", {
        "command": "stop", "start_time": "01:05", "end_time": "07:00",
        "rbc_target": "2", "charge_model": "0"})], api2.calls


def test_a_window_change_while_off_is_refused_where_windows_need_start():
    """The new platform's charge service keeps a window only when it comes
    with `start`; sent with `stop` it is acknowledged and lost. The time
    entity is the one caller that knows it is changing the window, so it
    refuses there - with or without a window on the car (#114 review, 2, 6)."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    for sched in ({"rbcStartTime": "23:00", "rbcEndTime": "07:00",
                   "bcCycleActive": "false"}, {}):
        api = _Api()
        api.stores_window_only_with_start = True
        hass, b = _bundle(_status(sched=sched), api=api)
        ent = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
        with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
            e = _expect_error(ent.async_set_value(dtime(22, 30)))
        assert "switch it on first" in str(e), e
        assert api.calls == [] and ent._optimistic_value is None
    # With the schedule on, the change goes out with `start` as before.
    api = _Api()
    api.stores_window_only_with_start = True
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:00", "bcCycleActive": "true"}
    hass, b = _bundle(_status(sched=sched), api=api)
    ent = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
        asyncio.run(ent.async_set_value(dtime(22, 30)))
    assert api.calls[0][1]["command"] == "start"
    assert api.calls[0][1]["start_time"] == "22:30"


def test_time_value_reads_its_field_and_holds_optimistically():
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:15"}
    hass, b = _bundle(_status(sched=sched), api=_Api())
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
    assert start.native_value == dtime(23, 0)
    assert end.native_value == dtime(7, 15)
    hass2, b2 = _bundle(_status(sched={}))
    assert t.GeelyScheduledChargingTime(hass2, b2, "start").native_value is None
    rec, clock = _RefreshRec(), _Clock()
    with _patched(t, schedule_refresh=rec, time_mod=clock):
        asyncio.run(start.async_set_value(dtime(21, 45)))
        sched["rbcStartTime"] = "23:00"       # a stale poll writes back
        assert start.native_value == dtime(21, 45)   # held for 60s
        clock.now += 61
        assert start.native_value == dtime(23, 0)    # then the server rules


def test_a_rejected_time_write_leaves_no_optimistic_trace():
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    gce = load("api").GeelyControlError
    rec = _RefreshRec()
    api = _Api(raise_=gce("8070", "The last request has not yet been executed"))
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:00"}
    hass, b = _bundle(_status(sched=sched), api=api)
    ent = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    with _patched(t, schedule_refresh=rec, time_mod=_Clock()):
        e = _expect_error(ent.async_set_value(dtime(1, 30)))
    assert "Geely Scheduled Charging time: The last request" in str(e), e
    assert ent._optimistic_value is None
    assert sched["rbcStartTime"] == "23:00", "failed write patched the data"
    assert rec.calls == []
    api2 = _Api(raise_=RuntimeError("boom"))
    hass2, b2 = _bundle(_status(sched={}), api=api2)
    ent2 = _quiet(t.GeelyScheduledChargingTime(hass2, b2, "end"))
    with _patched(t, schedule_refresh=rec, time_mod=_Clock()):
        e2 = _expect_error(ent2.async_set_value(dtime(2, 0)))
    assert "Geely Scheduled Charging time failure: boom" in str(e2), e2


# ----------------------------------------- the optimistic hold on toggles ---

def test_a_toggle_holds_its_requested_state_through_a_stale_poll():
    """The poll 8s after a command routinely re-reads the snapshot from BEFORE
    the command, and every unheld switch snapped back to its old state on
    screen while the car was executing - reported live by an owner pressing
    Defrost and watching it revert. The hold ignores a contradicting poll
    inside the window, because a snapshot older than the command cannot
    testify about it."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    data = _status(climate={"defrost": "false"})
    hass, b = _bundle(data)
    ent = sw.GeelyDefrostSwitch(hass, b)
    with _patched(sw, schedule_refresh=_RefreshRec()):
        asyncio.run(ent.async_turn_on())
    # The stale poll still says off; the switch must not follow it.
    assert ent.is_on is True, "a stale poll snapped the toggle back"


def test_the_hold_ends_the_moment_a_poll_confirms():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    data = _status(climate={"defrost": "false"})
    hass, b = _bundle(data)
    ent = sw.GeelyDefrostSwitch(hass, b)
    with _patched(sw, schedule_refresh=_RefreshRec()):
        asyncio.run(ent.async_turn_on())
    data["vehicleStatus"]["additionalVehicleStatus"]["climateStatus"]["defrost"] = "true"
    assert ent.is_on is True
    assert ent._hold_state is None, "a confirming poll did not release the hold"
    # And once released, raw state rules again - including a later off.
    data["vehicleStatus"]["additionalVehicleStatus"]["climateStatus"]["defrost"] = "false"
    assert ent.is_on is False


def test_the_hold_expires_rather_than_pinning_a_refused_command():
    """If the car never confirms - a genuinely refused command - the window
    runs out and the raw state returns. Optimism is bounded."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    data = _status(climate={"defrost": "false"})
    hass, b = _bundle(data)
    ent = sw.GeelyDefrostSwitch(hass, b)
    with _patched(sw, schedule_refresh=_RefreshRec()):
        asyncio.run(ent.async_turn_on())
    ent._hold_until = 0.0                       # the 45s window has passed
    assert ent.is_on is False, "expired optimism beat the raw state"


def test_every_command_switch_carries_the_hold():
    """The bounce was reported on 'the built-in cards' generally, not one
    switch, so the fix has to cover every toggle a card renders. A new switch
    class that forgets the mixin lands right back in the bug."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    for cls in (sw.GeelySwitch, sw.GeelyGCleanSwitch, sw.GeelyDefrostSwitch,
                sw.GeelyWindowVentilationSwitch):
        assert issubclass(cls, sw._OptimisticHold), cls.__name__


def test_the_hold_writes_state_when_the_entity_is_on_hass():
    """_write_held_state is guarded because tests drive bare entities, but on a
    real entity (hass set) it must actually push the held state so the toggle
    shows its requested value at once rather than waiting for the next poll."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    hass, b = _bundle(_status(climate={"defrost": "false"}))
    ent = sw.GeelyDefrostSwitch(hass, b)
    ent.hass = hass                      # as if added to Home Assistant
    writes = []
    ent.async_write_ha_state = lambda: writes.append(1)
    ent._hold(True)
    ent._write_held_state()
    assert writes == [1], "the held state was not written on a live entity"


# --------------------------------- scheduled charging in slot 2 (an E2) ---

_SLOT_2_CAPS = {"scheduled_charging.enabled": True, "scheduled_charging.slot_2": True}


def _slot_2(timer_id="1", window=True):
    """The slot as an E2 reads it back (#72): `timerId` "1" while on."""
    sched = {"bizType": 2, "id": 898610, "timerId": timer_id, "scheduleList": []}
    if window:
        sched["scheduleList"] = [{"duration": "07:00", "endtime": "17:00",
                                  "startTime": "10:00", "timerActivation": "1",
                                  "day": "1,2,3,4,5,6,7"}]
    return sched


def test_the_slot_2_switch_reads_charge_sts_and_falls_back_to_the_timer_id():
    """Ten files from the one E2 (#72): `chargeSts` "1" after every start and
    "0" after every stop, the app's and HA's, charging or not. `timerId` went
    to "1" for the app's toggle only, so it decides when `chargeSts` is
    missing. Anything else is unknown, not off."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    cases = (
        ({"chargeSts": "1"}, "2", True),      # 19 Oct, 1.json: HA start, car not charging
        ({"chargeSts": "0"}, "1", False),     # app-on then a stop from here
        ({"chargeSts": 1}, "2", True),
        ({"chargeSts": ""}, "1", True),       # fallback
        ({}, "1", True), ({}, "2", False), ({}, "0", None), ({}, None, None),
    )
    for ev, timer_id, want in cases:
        hass, b = _bundle(_status(ev=ev, sched=_slot_2(timer_id)), caps=_SLOT_2_CAPS)
        assert sw.GeelyScheduledChargingSwitch(hass, b).is_on is want, (ev, timer_id)
    # An empty slot (the read failed) does not blank a state the car reports.
    hass, b = _bundle(_status(ev={"chargeSts": "1"}), caps=_SLOT_2_CAPS)
    assert sw.GeelyScheduledChargingSwitch(hass, b).is_on is True
    hass, b = _bundle(None, caps=_SLOT_2_CAPS)
    assert sw.GeelyScheduledChargingSwitch(hass, b).is_on is None
    hass, b = _bundle(_status(ev={"chargeSts": "1"}, sched=_slot_2("1")))
    assert sw.GeelyScheduledChargingSwitch(hass, b).is_on is False   # slot 6 rules


def test_a_slot_2_press_writes_both_fields_the_switch_reads():
    """The coordinator's copy of the car says what was just asked for, in
    `chargeSts` and `timerId` alike, until the next poll. With no status
    block and no slot there is nothing to write and nothing breaks."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    data = _status(ev={"chargeSts": "0"}, sched=_slot_2("2"))
    hass, b = _bundle(data, caps=_SLOT_2_CAPS)
    ent = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
    with _patched(sw, schedule_refresh=_RefreshRec(), time=_Clock()):
        asyncio.run(ent.async_turn_on())
    ev = data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]
    assert (ev["chargeSts"], data["_scheduled_charging"]["timerId"]) == ("1", "1")
    h = load("helpers")
    bare = {"_scheduled_charging": None}
    h.note_slot_2_state(bare, False)
    assert bare == {"_scheduled_charging": None}
    h.note_slot_2_state(None, True)


def test_maknijs_19_october_sequence_sends_the_time_change_as_start():
    """Switch on from HA at 13:16Z; the car honoured it (plugged in at 58 %,
    outside the window, not charging) and `chargeSts` read "1", but the slot's
    `timerId` stayed "2", so the switch showed off and the two time changes
    at 13:20Z went out as `stop`. Read `chargeSts` and they go out as start."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw, t = load("switch"), load("time")
    api = _Api()
    data = _status(ev={"chargeSts": "0"}, sched=_slot_2("2"))
    hass, b = _bundle(data, api=api, caps=_SLOT_2_CAPS)
    switch = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    clock = _Clock()
    with _patched(sw, schedule_refresh=_RefreshRec(), time=clock), \
            _patched(t, schedule_refresh=_RefreshRec(), time_mod=clock):
        asyncio.run(switch.async_turn_on())
        # The car's answer, as the polls read it back: chargeSts moved, timerId did not.
        data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]["chargeSts"] = "1"
        data["_scheduled_charging"]["timerId"] = "2"
        clock.now += 141                        # the 60 s hold is long gone
        assert switch.is_on is True
        asyncio.run(start.async_set_value(dtime(13, 59)))
    assert [c[:2] for c in api.calls] == [("slot_2", "start"), ("slot_2", "start")], api.calls


def test_the_slot_2_switch_sends_the_window_the_car_holds():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api = _Api()
    sched = _slot_2("2")
    hass, b = _bundle(_status(sched=sched), api=api, caps=_SLOT_2_CAPS)
    ent = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
    rec, clock = _RefreshRec(), _Clock()
    with _patched(sw, schedule_refresh=rec, time=clock):
        asyncio.run(ent.async_turn_on())
        assert ent.is_on is True
        asyncio.run(ent.async_turn_off())
    assert api.calls == [("slot_2", "start", "10:00", "17:00", "1,2,3,4,5,6,7"),
                         ("slot_2", "stop", "10:00", "17:00", "1,2,3,4,5,6,7")], api.calls
    assert sched["timerId"] == "2" and ent._optimistic_until == clock.now + 60
    assert rec.calls == [(15, 20, 20), (15, 20, 20)], rec.calls
    # A window read back without `day` still goes out with every day.
    del sched["scheduleList"][0]["day"]
    with _patched(sw, schedule_refresh=_RefreshRec(), time=_Clock()):
        asyncio.run(ent.async_turn_on())
    assert api.calls[-1][-1] == "1,2,3,4,5,6,7", api.calls


def test_the_slot_2_switch_invents_no_window_and_reports_failures():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw = load("switch")
    api_mod = load("api")
    for sched in (_slot_2("2", window=False),
                  {"timerId": "2", "scheduleList": [{"startTime": "10:00"}]},
                  {"timerId": "2", "scheduleList": ["10:00"]}):
        api = _Api()
        hass, b = _bundle(_status(sched=sched), api=api, caps=_SLOT_2_CAPS)
        e = _expect_error(_quiet(sw.GeelyScheduledChargingSwitch(hass, b)).async_turn_on())
        assert "set the start and end once in the Geely app" in str(e), e
        assert api.calls == [], sched
    for err, text in ((api_mod.GeelyControlError("8070", "busy"), "Geely Scheduled Charging: "),
                      (RuntimeError("socket closed"), "failure: socket closed")):
        hass, b = _bundle(_status(sched=_slot_2("2")), api=_Api(raise_=err), caps=_SLOT_2_CAPS)
        ent = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
        with _patched(sw, schedule_refresh=_RefreshRec(), time=_Clock()):
            e = _expect_error(ent.async_turn_on())
        assert text in str(e), e
        assert ent._optimistic_on is None


def test_the_slot_2_times_read_and_write_the_window():
    """A new time goes out with the other end unchanged and the switch's
    current command, so editing a time does not toggle the schedule."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    for timer_id, command in (("1", "start"), ("2", "stop")):
        api = _Api()
        sched = _slot_2(timer_id)
        hass, b = _bundle(_status(sched=sched), api=api, caps=_SLOT_2_CAPS)
        start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
        end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
        assert (start.native_value, end.native_value) == (dtime(10, 0), dtime(17, 0))
        rec, clock = _RefreshRec(), _Clock()
        with _patched(t, schedule_refresh=rec, time_mod=clock):
            asyncio.run(end.async_set_value(dtime(6, 30)))
        assert api.calls == [("slot_2", command, "10:00", "06:30", "1,2,3,4,5,6,7")], api.calls
        assert sched["scheduleList"][0] == {
            "duration": "20:30", "endtime": "06:30", "startTime": "10:00",
            "timerActivation": "1", "day": "1,2,3,4,5,6,7"}, sched
        assert end.native_value == dtime(6, 30) and rec.calls == [(15, 20, 20)]
    api = _Api()
    sched = _slot_2("1")
    del sched["scheduleList"][0]["day"]
    hass, b = _bundle(_status(sched=sched), api=api, caps=_SLOT_2_CAPS)
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
        asyncio.run(start.async_set_value(dtime(23, 0)))
    assert api.calls == [("slot_2", "start", "23:00", "17:00", "1,2,3,4,5,6,7")], api.calls


def test_a_time_change_after_a_switch_press_keeps_the_pressed_state():
    """maknij's sequence on their E2 (#72): switch on from HA, a poll puts the
    server's stale `timerId` "2" back, then a time change a minute later. It
    went out as `stop` and switched the schedule off. For the switch's 60 s
    hold the time entity sends what was pressed; after it, what the slot
    reads. The same for slot 6, whose `bcCycleActive` lags the same way."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw, t = load("switch"), load("time")
    def stale_slot_2(data):
        data["_scheduled_charging"]["timerId"] = "2"
        data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]["chargeSts"] = "0"

    cases = (
        (_SLOT_2_CAPS, _slot_2("2"), {"chargeSts": "0"}, stale_slot_2, "slot_2"),
        ({}, {"rbcStartTime": "10:00", "rbcEndTime": "17:00"}, None,
         lambda d: d["_scheduled_charging"].pop("bcCycleActive", None),
         "scheduled_charging_set"),
    )
    for caps, sched, ev, stale_poll, call in cases:
        api = _Api()
        data = _status(ev=ev, sched=sched)
        hass, b = _bundle(data, api=api, caps=caps)
        switch = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
        end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
        clock = _Clock()
        with _patched(sw, schedule_refresh=_RefreshRec(), time=clock), \
                _patched(t, schedule_refresh=_RefreshRec(), time_mod=clock):
            asyncio.run(switch.async_turn_on())
            stale_poll(data)                       # the re-read says still off
            clock.now += 59
            asyncio.run(end.async_set_value(dtime(16, 0)))
            clock.now += 2                         # the hold has lapsed
            asyncio.run(end.async_set_value(dtime(17, 0)))
        sent = [(c[0], c[1] if call == "slot_2" else c[1]["command"]) for c in api.calls]
        assert sent == [(call, "start"), (call, "start"), (call, "stop")], (caps, api.calls)


def test_the_slot_2_times_refuse_what_the_app_could_not_send():
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    api_mod = load("api")
    api = _Api()
    hass, b = _bundle(_status(sched=_slot_2("1", window=False)), api=api, caps=_SLOT_2_CAPS)
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    assert start.native_value is None
    e = _expect_error(start.async_set_value(dtime(23, 0)))
    assert "set the start and end once in the Geely app" in str(e), e
    hass, b = _bundle(_status(sched=_slot_2("1")), api=api, caps=_SLOT_2_CAPS)
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    e = _expect_error(start.async_set_value(dtime(17, 0)))
    assert "can't be the same" in str(e), e
    assert api.calls == []
    for err, text in ((api_mod.GeelyControlError("8070", "busy"), "Scheduled Charging time: "),
                      (RuntimeError("socket closed"), "time failure: socket closed")):
        hass, b = _bundle(_status(sched=_slot_2("1")), api=_Api(raise_=err), caps=_SLOT_2_CAPS)
        end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
        with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
            e = _expect_error(end.async_set_value(dtime(6, 0)))
        assert text in str(e), e
        assert end._optimistic_value is None


# ----------------------------------------- one schedule write at a time ---
# Each write sends the whole schedule, built from the coordinator's copy
# before its call, and patches the copy after the car answers. Two writes
# out together each sent the copy from before the other's change. Here the
# car's answer waits for the test, so a second write can start meanwhile.

class _GatedHass(_Hass):
    """Holds each executor job until release(), oldest first."""

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.held = []

    async def async_add_executor_job(self, fn, *args):
        gate = asyncio.Event()
        self.held.append(gate)
        await gate.wait()
        return fn(*args)

    async def release(self):
        self.held.pop(0).set()
        await _settle()


async def _settle():
    """Turns of the loop, no time: every task that can move does."""
    for _ in range(20):
        await asyncio.sleep(0)


def _together(hass, first, second):
    """Run `first` until its call is out, start `second`, and let the car
    answer each in turn. Returns how many calls were out before the first
    answer and each write's error, if any."""
    async def run():
        one = asyncio.ensure_future(first())
        await _settle()
        two = asyncio.ensure_future(second())
        await _settle()
        out = len(hass.held)
        while hass.held:
            await hass.release()
        # A write still waiting now waits for a lock nothing will free: it
        # fails the test as cancelled rather than hanging it.
        for task in (one, two):
            if not task.done():
                task.cancel()
        got = await asyncio.gather(one, two, return_exceptions=True)
        return out, got
    return asyncio.run(run())


def _gated(data, api, caps=None):
    hass, b = _bundle(data, api=api, caps=caps)
    return _GatedHass(hass.data), b


def test_two_times_set_together_go_out_one_after_the_other():
    """An end set while the start's call was out went to the car with the
    old start, and the later answer kept it. Now the end waits for the
    start's answer and goes with the new start, on slot 6 and slot 2."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:00",
             "bcCycleActive": "true", "rbcTarget": "1", "rbcModel": "4"}
    cases = (({}, sched, [("21:45", "07:00"), ("21:45", "06:30")]),
             (_SLOT_2_CAPS, _slot_2("1"), [("21:45", "17:00"), ("21:45", "06:30")]))
    for caps, sched, want in cases:
        api = _Api()
        hass, b = _gated(_status(sched=sched), api, caps)
        start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
        end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
        with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
            out, got = _together(hass, lambda: start.async_set_value(dtime(21, 45)),
                                 lambda: end.async_set_value(dtime(6, 30)))
        assert out == 1 and got == [None, None], (caps, out, got)
        sent = [(c[2], c[3]) if c[0] == "slot_2" else
                (c[1]["start_time"], c[1]["end_time"]) for c in api.calls]
        assert sent == want, (caps, api.calls)
        assert (start.native_value, end.native_value) == (dtime(21, 45), dtime(6, 30))


def test_the_switch_and_a_time_together_go_out_one_after_the_other():
    """A time set while the switch was switching on read the old off and
    went out as stop - or was refused where a window needs start - and the
    switch pressed during a time's call sent the old window back."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw, t = load("switch"), load("time")
    off6 = {"rbcStartTime": "23:00", "rbcEndTime": "07:00"}
    on6 = {"rbcStartTime": "23:00", "rbcEndTime": "07:00", "bcCycleActive": "true"}
    cases = (
        # the switch first, then a time
        ({}, dict(off6), None, False, True,
         [("start", "23:00", "07:00"), ("start", "23:00", "06:30")]),
        ({}, dict(off6), None, True, True,
         [("start", "23:00", "07:00"), ("start", "23:00", "06:30")]),
        (_SLOT_2_CAPS, _slot_2("2"), {"chargeSts": "0"}, False, True,
         [("start", "10:00", "17:00"), ("start", "10:00", "06:30")]),
        # a time first, then the switch
        ({}, dict(on6), None, False, False,
         [("start", "23:00", "06:30"), ("stop", "23:00", "06:30")]),
        (_SLOT_2_CAPS, _slot_2("1"), {"chargeSts": "1"}, False, False,
         [("start", "10:00", "06:30"), ("stop", "10:00", "06:30")]),
    )
    for caps, sched, ev, window_needs_start, switch_first, want in cases:
        api = _Api()
        if window_needs_start:
            api.stores_window_only_with_start = True
        hass, b = _gated(_status(ev=ev, sched=sched), api, caps)
        switch = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
        end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
        press = (lambda: switch.async_turn_on()) if switch_first else (lambda: switch.async_turn_off())
        set_end = lambda: end.async_set_value(dtime(6, 30))  # noqa: E731
        clock = _Clock()
        with _patched(sw, schedule_refresh=_RefreshRec(), time=clock), \
                _patched(t, schedule_refresh=_RefreshRec(), time_mod=clock):
            pair = (press, set_end) if switch_first else (set_end, press)
            out, got = _together(hass, *pair)
        assert out == 1 and got == [None, None], (caps, sched, out, got)
        sent = [(c[1], c[2], c[3]) if c[0] == "slot_2" else
                (c[1]["command"], c[1]["start_time"], c[1]["end_time"]) for c in api.calls]
        assert sent == want, (caps, sched, api.calls)


def test_each_car_writes_its_schedule_without_waiting_for_another():
    """The lock is the car's: two cars' writes go out together."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    api_a, api_b = _Api(), _Api()
    hass, a = _gated(_status(sched={"rbcStartTime": "23:00", "rbcEndTime": "07:00"}), api_a)
    _, b = _bundle(_status(sched={"rbcStartTime": "22:00", "rbcEndTime": "06:00"}), api=api_b)
    start_a = _quiet(t.GeelyScheduledChargingTime(hass, a, "start"))
    start_b = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
        out, got = _together(hass, lambda: start_a.async_set_value(dtime(21, 0)),
                             lambda: start_b.async_set_value(dtime(20, 0)))
    assert out == 2 and got == [None, None], (out, got)
    assert [c[1]["start_time"] for c in api_a.calls + api_b.calls] == ["21:00", "20:00"]


def test_a_failed_or_refused_schedule_write_lets_the_next_one_go():
    """A write that fails, is refused before it goes, or is cancelled
    patches nothing and frees the lock: the next goes with the car's own
    schedule. The switch's own failure frees it as well."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw, t = load("switch"), load("time")
    from homeassistant.exceptions import HomeAssistantError
    gce = load("api").GeelyControlError
    # The first's call fails.
    api = _Api()
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:00", "bcCycleActive": "true"}
    hass, b = _gated(_status(sched=sched), api)
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))

    async def failing_start():
        api.raise_ = gce("8070", "The last request has not yet been executed")
        try:
            await start.async_set_value(dtime(21, 45))
        finally:
            api.raise_ = None

    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
        out, got = _together(hass, failing_start, lambda: end.async_set_value(dtime(6, 30)))
    assert out == 1 and isinstance(got[0], HomeAssistantError) and got[1] is None, got
    # The failed call went out with 21:45; the end goes with the car's 23:00.
    assert [(c[1]["start_time"], c[1]["end_time"]) for c in api.calls] == [
        ("21:45", "07:00"), ("23:00", "06:30")], api.calls
    # The switch's call fails: a time after it goes with the car's off.
    api = _Api()
    hass, b = _gated(_status(sched={"rbcStartTime": "23:00", "rbcEndTime": "07:00"}), api)
    switch = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
    end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))

    async def failing_switch():
        api.raise_ = gce("8070", "The last request has not yet been executed")
        try:
            await switch.async_turn_on()
        finally:
            api.raise_ = None

    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()), \
            _patched(sw, schedule_refresh=_RefreshRec(), time=_Clock()):
        out, got = _together(hass, failing_switch, lambda: end.async_set_value(dtime(6, 30)))
    assert out == 1 and isinstance(got[0], HomeAssistantError) and got[1] is None, got
    assert [(c[1]["command"], c[1]["end_time"]) for c in api.calls] == [
        ("start", "07:00"), ("stop", "06:30")], api.calls
    # The first is refused before its call (a window while off, where a
    # window needs start).
    api = _Api()
    api.stores_window_only_with_start = True
    hass, b = _gated(_status(sched={"rbcStartTime": "23:00", "rbcEndTime": "07:00"}), api)
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    switch = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()), \
            _patched(sw, schedule_refresh=_RefreshRec(), time=_Clock()):
        out, got = _together(hass, lambda: start.async_set_value(dtime(21, 45)),
                             lambda: switch.async_turn_on())
    assert out == 1 and isinstance(got[0], HomeAssistantError) and got[1] is None, got
    assert [c[1]["command"] for c in api.calls] == ["start"], api.calls
    # The first is cancelled while its call is out.
    api = _Api()
    hass, b = _gated(_status(sched={"rbcStartTime": "23:00", "rbcEndTime": "07:00"}), api)
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))

    async def cancelled():
        one = asyncio.ensure_future(start.async_set_value(dtime(21, 45)))
        await _settle()
        two = asyncio.ensure_future(end.async_set_value(dtime(6, 30)))
        await _settle()
        assert len(hass.held) == 1
        one.cancel()
        await _settle()
        assert len(hass.held) == 2, "the cancelled write kept the lock"
        hass.held.pop(0)                # the start's never answers
        await hass.release()
        assert two.done()
        await two
        return one.cancelled()

    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
        assert asyncio.run(cancelled()) is True
    assert [(c[1]["start_time"], c[1]["end_time"]) for c in api.calls] == [
        ("23:00", "06:30")], api.calls


def test_a_schedule_write_cancelled_while_it_waits_does_not_go():
    """A write waiting for another's answer can be cancelled - a script
    or an automation stopped, Home Assistant stopping - and then it does
    not go. Without the lock it had gone already, with the copy from before
    the first write."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    t = load("time")
    api = _Api()
    sched = {"rbcStartTime": "23:00", "rbcEndTime": "07:00", "bcCycleActive": "true"}
    hass, b = _gated(_status(sched=sched), api)
    start = _quiet(t.GeelyScheduledChargingTime(hass, b, "start"))
    end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))

    async def run():
        one = asyncio.ensure_future(start.async_set_value(dtime(21, 45)))
        await _settle()
        two = asyncio.ensure_future(end.async_set_value(dtime(6, 30)))
        await _settle()
        out = len(hass.held)
        two.cancel()
        await _settle()
        while hass.held:
            await hass.release()
        await one
        return out, two.cancelled()

    with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
        out, cancelled = asyncio.run(run())
    assert out == 1 and cancelled, (out, cancelled)
    assert [(c[1]["start_time"], c[1]["end_time"]) for c in api.calls] == [
        ("21:45", "07:00")], api.calls
    assert (start.native_value, end.native_value) == (dtime(21, 45), dtime(7, 0))


def test_a_time_set_while_the_switch_switches_off_follows_the_off():
    """The switch switching off, then a time: the time read the old on
    and went as start, switching the schedule back on. Now it waits for
    the off and follows it, as the two give one after the other: as stop
    with the new window on slot 6 and slot 2, and refused where a window
    needs start."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sw, t = load("switch"), load("time")
    from homeassistant.exceptions import HomeAssistantError
    on6 = {"rbcStartTime": "23:00", "rbcEndTime": "07:00", "bcCycleActive": "true"}
    cases = (
        ({}, dict(on6), None, False,
         [("stop", "23:00", "07:00"), ("stop", "23:00", "06:30")]),
        (_SLOT_2_CAPS, _slot_2("1"), {"chargeSts": "1"}, False,
         [("stop", "10:00", "17:00"), ("stop", "10:00", "06:30")]),
        ({}, dict(on6), None, True, [("stop", "23:00", "07:00")]),
    )
    for caps, sched, ev, window_needs_start, want in cases:
        api = _Api()
        if window_needs_start:
            api.stores_window_only_with_start = True
        hass, b = _gated(_status(ev=ev, sched=sched), api, caps)
        switch = _quiet(sw.GeelyScheduledChargingSwitch(hass, b))
        end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
        clock = _Clock()
        with _patched(sw, schedule_refresh=_RefreshRec(), time=clock), \
                _patched(t, schedule_refresh=_RefreshRec(), time_mod=clock):
            out, got = _together(hass, lambda: switch.async_turn_off(),
                                 lambda: end.async_set_value(dtime(6, 30)))
        assert out == 1 and got[0] is None, (caps, out, got)
        if window_needs_start:
            assert isinstance(got[1], HomeAssistantError), (caps, got)
        else:
            assert got[1] is None, (caps, got)
        sent = [(c[1], c[2], c[3]) if c[0] == "slot_2" else
                (c[1]["command"], c[1]["start_time"], c[1]["end_time"]) for c in api.calls]
        assert sent == want, (caps, sched, api.calls)


# ------------------------------------------------------- the session left out ---
# An error raised outside the client - here a socket's that repeats what the
# request sent - was never scrubbed where it was raised. The toast, the log
# line and the traceback Home Assistant prints at debug quote it through the
# client (a real GeelyApi's without_secrets, holding invented values).

def _session_api(words, quote):
    api = _Api(raise_=OSError(words))
    api.without_secrets = quote
    return api


def _logged_error(lines, where):
    errors = [text for level, text in lines if level >= logging.ERROR]
    assert any(f"failed (OSError at {where}:" in text for text in errors), errors


def test_a_failed_switch_command_is_quoted_without_the_session():
    if not have_homeassistant():
        skip("homeassistant not installed")
    from test_init_lifecycle import _quoted_failure, _real_quoter
    sw = load("switch")
    quote, secret, words = _real_quoter()
    cases = (
        (lambda h, b: sw.GeelySwitch(h, b, *_switch_def(sw, "charging")[:-1]),
         "Geely RCS", {}, {}),
        (sw.GeelyGCleanSwitch, "Geely G-Clean", {}, {}),
        (sw.GeelyDefrostSwitch, "Geely Defrost", {}, {}),
        (sw.GeelySteeringWheelHeatSwitch, "Geely Steering Wheel Heat", {}, {}),
        (sw.GeelyScheduledChargingSwitch, "Geely Scheduled Charging",
         {"rbcStartTime": "23:00"}, {}),
        (sw.GeelyScheduledChargingSwitch, "Geely Scheduled Charging",
         _slot_2("2"), _SLOT_2_CAPS),
        (sw.GeelyWindowVentilationSwitch, "Geely Window Ventilation", {}, {}),
    )
    rec = _RefreshRec()
    for build, label, sched, caps in cases:
        hass, b = _bundle(_status(sched=sched), api=_session_api(words, quote), caps=caps)
        ent = _quiet(build(hass, b))
        with _patched(sw, schedule_refresh=rec, time=_Clock()):
            e, lines = _quoted_failure(ent.async_turn_on, secret)
        assert f"{label} failure: denied for " in str(e), (label, e)
        assert f"...{FAKE_VIN[-4:]}" in str(e), (label, e)
        _logged_error(lines, "switch.py")
    assert rec.calls == [], "a failed command must not schedule a refresh"


def test_a_switch_answer_reaches_the_debug_log_without_the_session():
    """redact() goes by key name; an answer worded around what was sent
    reached the debug line whole."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    from test_init_lifecycle import _Lines, _quoted_clean, _real_quoter
    sw = load("switch")
    quote, secret, words = _real_quoter()
    api = _Api()
    api.without_secrets = quote
    api.control = lambda *a, **k: {"code": "1000", "message": words}
    hass, b = _bundle(_status(), api=api)
    ent = _quiet(sw.GeelyDefrostSwitch(hass, b))
    root = logging.getLogger()
    handler, old = _Lines(), root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        with _patched(sw, schedule_refresh=_RefreshRec(), time=_Clock()):
            asyncio.run(ent.async_turn_on())
    finally:
        root.removeHandler(handler)
        root.setLevel(old)
    said = [text for _, text in handler.lines if "response=" in text]
    assert said and "denied for " in said[0], handler.lines
    for _, text in handler.lines:
        _quoted_clean(text, secret)


def test_a_failed_seat_command_is_quoted_without_the_session():
    if not have_homeassistant():
        skip("homeassistant not installed")
    from test_init_lifecycle import _quoted_failure, _real_quoter
    sel = load("select")
    quote, secret, words = _real_quoter()
    hass, b = _bundle(_status(), api=_session_api(words, quote))
    ent = _seat(sel, hass, b, "seat_vent_driver")
    with _patched(sel, schedule_refresh=_RefreshRec()):
        e, lines = _quoted_failure(
            lambda: ent.async_select_option(sel.CLIMATE_SEAT_LEVELS[1]), secret)
    assert "Geely seat vent failure: denied for " in str(e), e
    assert ent._optimistic_option is None
    _logged_error(lines, "select.py")


def test_a_failed_charging_time_is_quoted_without_the_session():
    if not have_homeassistant():
        skip("homeassistant not installed")
    from test_init_lifecycle import _quoted_failure, _real_quoter
    t = load("time")
    quote, secret, words = _real_quoter()
    for sched, caps in (({"rbcStartTime": "23:00", "rbcEndTime": "07:00",
                          "bcCycleActive": "true"}, {}),
                        (_slot_2("1"), _SLOT_2_CAPS)):
        hass, b = _bundle(_status(sched=sched), api=_session_api(words, quote), caps=caps)
        end = _quiet(t.GeelyScheduledChargingTime(hass, b, "end"))
        with _patched(t, schedule_refresh=_RefreshRec(), time_mod=_Clock()):
            e, lines = _quoted_failure(lambda: end.async_set_value(dtime(6, 0)), secret)
        assert "Geely Scheduled Charging time failure: denied for " in str(e), (caps, e)
        assert end._optimistic_value is None
        _logged_error(lines, "time.py")
