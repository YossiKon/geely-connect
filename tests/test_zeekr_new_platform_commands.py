"""New-platform remote-command translation (doors, find, windows, climate,
air-clean).

The find, windows, climate and air-clean mappings follow captures of the
official app (2026-08-27..29): the request is watched on the wire, not read
off the service names. The door mappings were run at a car (#55, #135).
"""
from conftest import load

adapter = load("zeekr_adapter")
tc = adapter._translate_command


def test_find_car_and_lights_pass_through():
    # The app sends RHL unchanged; the value picks the effect.
    assert tc("RHL", "start", [{"key": "rhl", "value": "horn-light-flash"}]) == (
        "RHL", "start", [{"key": "rhl", "value": "horn-light-flash"}])
    assert tc("RHL", "start", [{"key": "rhl", "value": "light-flash"}]) == (
        "RHL", "start", [{"key": "rhl", "value": "light-flash"}])


def test_windows_open_close_and_vent():
    # serviceId RWS (no _2); start = open/down, stop = close/up.
    assert tc("RWS_2", "start", [{"key": "target", "value": "window"}]) == (
        "RWS", "start", [{"key": "target", "value": "window"}])
    assert tc("RWS_2", "stop", [{"key": "target", "value": "window"}]) == (
        "RWS", "stop", [{"key": "target", "value": "window"}])
    assert tc("RWS_2", "start", [{"key": "target", "value": "ventilate"}]) == (
        "RWS", "start", [{"key": "target", "value": "ventilate"}])


def test_steering_wheel_carries_conditioner_5_even_without_a_level():
    # The wheel switch fires with no rce.level; the captured body always
    # carries rce.conditioner=5 on BOTH on and off. Without it the car heats
    # but never turns off (it cannot tell which conditioner to stop).
    on = tc("RCE_2", "start", [{"key": "rce.heat", "value": "steering_wheel"}])
    off = tc("RCE_2", "stop", [{"key": "rce.heat", "value": "steering_wheel"}])
    assert on == ("RCE", "start", [{"key": "rce.heat", "value": "steering_wheel"},
                                   {"key": "rce.conditioner", "value": "5"}])
    assert off == ("RCE", "stop", [{"key": "rce.heat", "value": "steering_wheel"},
                                   {"key": "rce.conditioner", "value": "5"}])


def test_seat_heat_levels_and_off():
    # front-left = driver, front-right = passenger; 1/2/3 = start, 0 = stop;
    # rce.conditioner=3 for seats.
    assert tc("RCE_2", "start", [{"key": "rce.level", "value": "2"},
                                 {"key": "rce.heat", "value": "front-left"}]) == (
        "RCE", "start", [{"key": "rce.heat.front-left", "value": "2"},
                         {"key": "rce.conditioner", "value": "3"}])
    assert tc("RCE_2", "stop", [{"key": "rce.level", "value": "0"},
                                {"key": "rce.heat", "value": "front-right"}]) == (
        "RCE", "stop", [{"key": "rce.heat.front-right", "value": "0"},
                        {"key": "rce.conditioner", "value": "3"}])


def test_defrost_and_ac_pass_their_parameters_through():
    assert tc("RCE_2", "start", [{"key": "rce.conditioner", "value": "2"}]) == (
        "RCE", "start", [{"key": "rce.conditioner", "value": "2"}])
    ac = [{"key": "rce.conditioner", "value": "1"}, {"key": "rce.temp", "value": "22.0"}]
    assert tc("RCE_2", "start", ac) == ("RCE", "start", ac)


def test_air_clean_maps_to_rcc():
    sid, cmd, params = tc("RCC_2", "start", [])
    assert sid == "RCC" and cmd == "start"
    assert {p["key"]: p["value"] for p in params} == {
        "rcc.conditioner": "50", "rcc.ventilation": "0"}


def test_an_uncaptured_service_is_refused():
    assert tc("SOMETHING_NEW", "start", []) is None


# ---- lock / unlock -----------------------------------------------------
# The directions were the held part: verified against centralLockingStatus,
# not the service names, because RDU+stop UNLOCKS and RDL+start LOCKS. This
# was held back until a second new-platform owner had run the cycle; two
# Australian cars now lock and unlock as written (#55).

def test_lock_is_rdl_start():
    assert tc("RDL_2", "start", [{"key": "door", "value": "all"}]) == (
        "RDL", "start", [{"key": "door", "value": "all"}])


def test_unlock_is_rdu_stop():
    assert tc("RDU_2", "start", [{"key": "door", "value": "all"}]) == (
        "RDU", "stop", [{"key": "door", "value": "all"}])


def test_tailgate_and_frunk_are_rdu_targets():
    assert tc("RDU_2", "start", [{"key": "target", "value": "trunk"}]) == (
        "RDU", "stop", [{"key": "target", "value": "trunk"}])
    assert tc("RDU_2", "start", [{"key": "target", "value": "hood"}]) == (
        "RDU", "start", [{"key": "target", "value": "hood"}])


def test_an_uncaptured_rdu_target_is_refused():
    assert tc("RDU_2", "start", [{"key": "target", "value": "sunroof"}]) is None
