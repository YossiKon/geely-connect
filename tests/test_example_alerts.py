"""What the shipped automations and blueprints say, and when.

They are pasted or imported into somebody's home, and what they send is an
alert on a phone. So they run here in Home Assistant's own automation
integration, over the readings a car gives on such a day: a charge that stops
at its limit, a connection lost and back. The waits are cut short; nothing
else of them is changed.
"""
import asyncio
import logging
import pathlib
import re
import shutil
import tempfile

from conftest import have_homeassistant
from run import skip

ROOT = pathlib.Path(__file__).resolve().parent.parent
CAR = "my_geely_ex5"
GONE = ("unknown", "unavailable")


def _short(node):
    """The same automation with its waits cut to a millisecond."""
    if isinstance(node, dict):
        return {k: {"milliseconds": 1} if k in ("for", "delay") else _short(v)
                for k, v in node.items()}
    if isinstance(node, list):
        return [_short(x) for x in node]
    # Python's strftime has no %-I on Windows, where these tests also run.
    return node.replace("%-I", "%I") if isinstance(node, str) else node


def _automation(file, alias_id):
    from homeassistant.util.yaml import loader
    return _short(next(a for a in loader.load_yaml(str(ROOT / "automations" / file))
                       if a["id"] == alias_id))


def _blueprint(name, **inputs):
    return {"alias": name, "use_blueprint": {
        "path": f"geely_connect/{name}.yaml",
        "input": {**inputs, "notify_target": "notify.mobile_app_your_phone"}}}


def _said(automation, first, *days, on_screen=False):
    """The messages sent at each step of each day, and the lock commands. A day
    starts from the same `first` states; a step is a dict of new states by their
    short id, or "away" for a connection lost and "back" for its return. With
    `on_screen`, what the phone shows after each step instead: a message stays
    until another has its tag, or it is cleared."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    from homeassistant import config_entries, loader
    from homeassistant.bootstrap import async_load_base_functionality
    from homeassistant.core import CoreState, HomeAssistant
    from homeassistant.setup import async_setup_component

    async def day(steps):
        folder = pathlib.Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / "blueprints", folder / "blueprints")
        for path in (folder / "blueprints").rglob("*.yaml"):
            text = path.read_text(encoding="utf-8").replace("%-I", "%I")
            path.write_text(re.sub(r"\b(?:minutes|seconds): (?:!input \w+|\d+)(?=\n)",
                                   "milliseconds: 1", text), encoding="utf-8")
        hass = HomeAssistant(str(folder))
        hass.config.skip_pip = True
        hass.config_entries = config_entries.ConfigEntries(hass, {"_": "x"})
        loader.async_setup(hass)
        said, screen, out = [], {}, []

        async def record(call):
            message = call.data.get("message")
            tag = (call.data.get("data") or {}).get("tag")
            if message == "clear_notification":
                screen.pop(tag, None)
                return
            screen[tag] = message
            said.append(message or f"{call.domain}.{call.service}")

        def put(states):
            for short, value in states.items():
                domain, suffix = short.split(".")
                state, attributes = value if isinstance(value, tuple) else (value, {})
                hass.states.async_set(f"{domain}.{CAR}_{suffix}", state, attributes)

        async def settle():
            for _ in range(4):
                await hass.async_block_till_done()
                await asyncio.sleep(.01)

        try:
            await async_load_base_functionality(hass)
            hass.set_state(CoreState.running)
            hass.services.async_register("notify", "mobile_app_your_phone", record)
            hass.services.async_register("lock", "lock", record)
            now = dict(first)
            put(now)
            assert await async_setup_component(hass, "automation", {"automation": [automation]})
            await settle()
            for step in steps:
                said.clear()
                if step == "away":
                    put({k: "unavailable" for k in now})
                elif step == "back":
                    put(now)
                else:
                    now.update(step)
                    put(step)
                await settle()
                out.append(sorted(screen.values()) if on_screen else list(said))
            return out
        finally:
            await hass.async_stop(force=True)
            shutil.rmtree(folder, ignore_errors=True)

    return [asyncio.run(day(steps)) for steps in days]


def _battery(percent):
    return {"sensor.battery": (str(percent), {"unit_of_measurement": "%"})}


def _tire(value, unit, **attributes):
    return (str(value), {"unit_of_measurement": unit, "friendly_name": "Tire", **attributes})


# --------------------------------------------------------------- the battery ---

def test_a_charge_to_the_target_is_told_of_once():
    """"Above 100%" can never be, so a target of 100 told nobody anything, and
    one of 80 was silent on a car set to stop there. And whenever a lost
    connection came back with the battery above the target, it had just been
    reached."""
    for target in (80, 100):
        up, back = _said(
            _blueprint("charge_complete", battery_sensor=f"sensor.{CAR}_battery", target_level=target),
            _battery(target - 2),
            [_battery(target - 1), _battery(target)],
            [_battery(target), "away", "back", "away", "back"])
        assert up == [[], [f"Battery reached {target}%."]], up
        assert back[1:] == [[], [], [], []], back


def test_a_low_battery_is_told_of_when_it_drops_and_not_each_time_it_is_read():
    """The blueprint spoke again whenever a lost connection came back. And a
    battery that drops while the connection is lost has to be told of after:
    the automation, which knew the first of the two, never did."""
    for automation, words in (
            (_blueprint("low_battery", battery_sensor=f"sensor.{CAR}_battery", threshold=20), "Battery is at"),
            (_automation("charging.yaml", "geely_low_battery"), "Battery is down to")):
        first = {**_battery(25), "sensor.electric_range": ("60", {"unit_of_measurement": "km"}),
                 "sensor.charger_connection": "Disconnected"}
        down, meanwhile = _said(
            automation, first,
            [_battery(20), _battery(19), _battery(18), "away", "back"],
            ["away", _battery(15), "away", "back"])
        assert [len(x) for x in down] == [0, 1, 0, 0, 0] and down[1][0].startswith(f"{words} 19%"), down
        assert [len(x) for x in meanwhile] == [0, 1, 0, 0], meanwhile


def test_a_session_that_ends_at_an_80_percent_limit_is_finished():
    """"Above 80" left 80 out, which is where most of the cars set to stop
    before full do stop."""
    first = {**_battery(79), "sensor.charger_connection": "Charging",
             "sensor.electric_range": ("250", {"unit_of_measurement": "km"})}
    limit, early = _said(
        _automation("charging.yaml", "geely_charging_finished"), first,
        [{**_battery(80), "sensor.charger_connection": "Plugged in"}],
        [{"sensor.charger_connection": "Disconnected"}])
    assert len(limit[0]) == 1 and "Battery 80%, 250 km of range" in limit[0][0], limit
    assert early == [[]], early


# -------------------------------------------------------------- the countdown ---

def _countdowns():
    sensors = {key: f"sensor.{CAR}_{suffix}" for key, suffix in (
        ("connection_sensor", "charger_connection"), ("charge_complete_sensor", "charge_complete"),
        ("battery_sensor", "battery"), ("range_sensor", "electric_range"),
        ("power_sensor", "charging_power"))}
    return (_automation("charging.yaml", "geely_charging_countdown_notification"),
            _blueprint("charging_countdown_notification", **sensors))


def _at_the_charger(percent, connection, power="0"):
    """In the order the integration writes them, the power last of all."""
    return {**_battery(percent), "sensor.electric_range": ("250", {"unit_of_measurement": "km"}),
            "sensor.charger_connection": connection,
            "sensor.charge_complete": "2030-01-01T10:00:00+00:00" if connection == "Charging" else "unknown",
            "sensor.charging_power": (power, {"unit_of_measurement": "kW"})}


def test_a_lost_connection_is_not_the_end_of_a_charge():
    """In the middle of a charge a few polls went unanswered, and the phone
    said "Charging stopped", at 0%. The countdown runs on."""
    idle, charging = _at_the_charger(60, "Disconnected"), _at_the_charger(60, "Charging", "6.8")
    for automation in _countdowns():
        lost, ended, stopped = _said(
            automation, idle,
            [charging, "away", "back"],
            [charging, "away", _at_the_charger(90, "Plugged in")],
            [charging, _at_the_charger(80, "Plugged in")])
        assert lost[1] == [], lost
        assert lost[2] and all(m.startswith("Ready by") and "6.8 kW" in m for m in lost[2]), lost
        assert ended[1:] == [[], []], ended
        assert stopped[1] == ["Stopped at 80% " + chr(0xb7) + " 250 km"], stopped


def test_the_countdown_leaves_the_phone_and_the_summary_stays():
    """A countdown is pinned to the screen and would tick on for ever, so it
    goes with the charge, however much of its end was missed. The summary is
    there to be read, until the next charge."""
    idle, charging = _at_the_charger(60, "Disconnected"), _at_the_charger(60, "Charging", "6.8")
    summary = "Stopped at 42% " + chr(0xb7) + " 250 km"
    for automation in _countdowns():
        missed, full, night = _said(
            automation, idle,
            [charging, "away", _at_the_charger(90, "Plugged in")],
            [charging, "away", _at_the_charger(100, "Charging", "6.8"), _at_the_charger(100, "Plugged in")],
            [charging, _at_the_charger(42, "Plugged in"), "away", "back", charging], on_screen=True)
        counting = missed[0]
        assert len(counting) == 1 and counting[0].startswith("Ready by"), counting
        assert missed[1:] == [counting, []], missed
        assert full[1:] == [counting, counting, []], full
        assert night[1:4] == [[summary]] * 3 and night[4] == counting, night


def test_the_countdown_starts_with_the_power_of_this_poll():
    """The connection changes first and the power last, and the message was
    made in between: every charge began with "0 kW"."""
    for automation in _countdowns():
        (start,), (early, then) = _said(
            automation, _at_the_charger(60, "Disconnected"),
            [_at_the_charger(60, "Charging", "6.8")],
            [_at_the_charger(60, "Charging", "0.0"),
             {**_at_the_charger(60, "Charging", "6.8"),
              "sensor.charge_complete": "2030-01-01T10:01:00+00:00"}])
        assert start and all(m.startswith("Ready by") and m.endswith(" \u00b7 6.8 kW") for m in start), start
        # Before the car has measured what comes in, there is nothing to say.
        assert early and all(m.startswith("Ready by") and "kW" not in m for m in early), early
        assert then and all(m.endswith(" \u00b7 6.8 kW") for m in then), then


def test_a_full_battery_is_told_of_once():
    for automation in _countdowns():
        (_, full, *later), = _said(
            automation, _at_the_charger(90, "Disconnected"),
            [_at_the_charger(99, "Charging", "6.8"), _at_the_charger(100, "Charging", "6.8"),
             _at_the_charger(100, "Plugged in"), "away", "back", "away", "back"])
        assert len(full) == 1 and "250 km" in full[0], full
        assert later == [[]] * 5, later


def test_the_wall_switch_is_asked_about_after_plugging_in_alone():
    """A charge that ended at the car's limit leaves the cable in and no power,
    and so does a lost connection that is back: neither is a switch left off."""
    for automation in _countdowns():
        plugged, limit, back = _said(
            automation, _at_the_charger(60, "Disconnected"),
            [_at_the_charger(60, "Plugged in")],
            [_at_the_charger(60, "Charging", "6.8"), _at_the_charger(80, "Plugged in")],
            [_at_the_charger(60, "Plugged in"), "away", "back"])
        assert len(plugged[0]) == 1 and "wall switch" in plugged[0][0], plugged
        assert not any("wall switch" in m for m in limit[1]), limit
        assert back[1:] == [[], []], back


# ------------------------------------------------------- the lock and the tires ---

def test_a_car_whose_place_is_not_known_is_not_away_from_home():
    """It was locked, and its owner told that it had stood unlocked away from
    home, whenever the position was missing."""
    for auto_lock in (False, True):
        automation = _blueprint(
            "unlocked_when_away", lock_entity=f"lock.{CAR}_doors",
            car_tracker=f"device_tracker.{CAR}_location", grace_minutes=1, auto_lock=auto_lock)
        for place, calls in (*((gone, 0) for gone in GONE), ("home", 0), ("not_home", 1 + auto_lock)):
            (got,), = _said(automation, {"lock.doors": "locked", "device_tracker.location": place},
                            [{"lock.doors": "unlocked"}])
            assert len(got) == calls and ("lock.lock" in got) is (calls == 2), (place, auto_lock, got)


def test_a_car_without_a_sunroof_is_told_of_its_windows_and_logs_nothing():
    """An E2 and an EX2 have no entity for one (#63), and a state condition on a
    missing entity writes to the log each time it is asked."""
    leaving = _automation("security.yaml", "geely_ex5_security_windows_open_leaving_home")
    rain = _automation("security.yaml", "geely_ex5_security_windows_open_rain_forecast")
    assert rain["conditions"][0] in leaving["actions"]
    logged, handler = [], logging.Handler(logging.WARNING)
    handler.emit = lambda record: logged.append(record.getMessage())
    logging.getLogger().addHandler(handler)
    try:
        for windows, says in (("open", ["You left home with the windows open."]), ("closed", [])):
            (got,), = _said(leaving, {"device_tracker.location": "home", "cover.all_windows": windows},
                            [{"device_tracker.location": "not_home"}])
            assert got == says, (windows, got)
    finally:
        logging.getLogger().removeHandler(handler)
    assert not [line for line in logged if "sunroof" in line], logged


def test_a_tires_limit_holds_in_every_unit():
    """The limits are in psi. A tire shown in kPa or bar was compared as it
    stood: the blueprint found 250 kPa over 42, and the automation never found
    100 kPa under 28."""
    psi = 6.894757
    for unit, per_kpa in (("psi", 1 / psi), ("kPa", 1), ("bar", .01)):
        def shown(kpa):
            return _tire(round(kpa * per_kpa, 2), unit, psi=round(kpa / psi, 1))

        (well, low, high), = _said(
            _blueprint("tire_pressure_alert", tire_sensor=f"sensor.{CAR}_tire_front_left"),
            {"sensor.tire_front_left": shown(250)},
            [{"sensor.tire_front_left": shown(v)} for v in (245, 200, 300)])
        assert well == [] and len(low) == len(high) == 1, (unit, well, low, high)
        assert low[0].endswith(f" {unit}."), low
        (well, asleep, awake, soft), = _said(
            _automation("comfort-and-maintenance.yaml", "geely_tire_pressure_low"),
            {f"sensor.tire_{corner}": shown(250) for corner in (
                "front_left", "front_right", "rear_left", "rear_right")},
            [{"sensor.tire_front_left": shown(v)} for v in (245, 0, 245, 180)])
        assert well == asleep == awake == [] and len(soft) == 1, (unit, well, asleep, awake, soft)


def test_a_service_is_told_of_when_it_comes_near_and_not_each_time_it_is_read():
    first = {"sensor.days_to_service": "31", "sensor.distance_to_service": ("5000", {"unit_of_measurement": "km"})}
    (near, *later), = _said(
        _automation("comfort-and-maintenance.yaml", "geely_service_due_soon"), first,
        [{"sensor.days_to_service": "29"}, "away", "back", "away", "back"])
    assert len(near) == 1 and "29 days / 5000 km" in near[0], near
    assert later == [[]] * 4, later
