"""Charging power, and the leg-selection trap behind it.

The car sends two independent volt/amp pairs and never says which is live, and
the DC pair is the pack rather than a charge leg: it reads 349 V parked, and
338.2 V at +52.4 A while driving. No rule over the readings alone can tell a
charge from a drive, so the car's own charging state gates them and the pack
flow gets its own signed entity.

`_status` is therefore disconnected by default and `_charging` is the
plugged-in-and-charging payload; a fixture that sets volts and amps without a
charging status describes something the car never sends.
"""
from conftest import FAKE_VIN, have_homeassistant, load
from run import skip


def _status(**ev):
    base = {"chargeUAct": "0.0", "chargeIAct": "0.000",
            "dcChargeUAct": "349.0", "dcChargeIAct": "0.0",
            "chargeLevel": "100", "statusOfChargerConnection": "0"}
    base.update(ev)
    return {"vehicleStatus": {"basicVehicleStatus": {}, "additionalVehicleStatus": {
        "electricVehicleStatus": base, "maintenanceStatus": {},
        "runningStatus": {}, "climateStatus": {}, "drivingSafetyStatus": {}}},
        "_state": {}, "_scheduled_charging": {}}


def _charging(**ev):
    """The same payload with the car reporting that it is charging (code 3)."""
    ev.setdefault("statusOfChargerConnection", "3")
    return _status(**ev)


class _Coord:
    def __init__(self, data):
        self.data = data
        self.last_update_success = True

    def async_add_listener(self, cb, *a, **k):
        return lambda: None


def _make(cls_name, data):
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    return getattr(sensor, cls_name)(_Coord(data), FAKE_VIN, "Geely (0000)")


def _power(data):
    return _make("GeelyChargePowerSensor", data).native_value


# ------------------------------------------------------------ leg choice ---

def test_a_parked_car_reads_zero_not_the_pack_voltage_times_nothing():
    """The real payload from an idle car: dcChargeUAct is 349 V with no current.
    Anything other than 0 kW here is a phantom charge on the graph."""
    assert _power(_status()) == 0.0


def test_ac_charging_uses_the_ac_pair():
    """240 V at 30 A -> 7.2 kW, and the idle 349 V DC leg must not win."""
    assert _power(_charging(chargeUAct="240.0", chargeIAct="30.0")) == 7.2


def test_dc_charging_uses_the_dc_pair():
    """400 V at 125 A -> 50 kW on a fast charger, with the AC pair at zero."""
    assert _power(_charging(dcChargeUAct="400.0", dcChargeIAct="125.0")) == 50.0


# --------------------------------------------------- #36: three-phase AC ---

def test_a_three_phase_wallbox_is_not_reported_a_third_low():
    """The car reports the LINE voltage against ONE phase's current, so their
    product is short by root 3 on three phases.

    Measured (#36): the car's own screen read 400 V, 14 A and 9.8 kW - numbers
    that visibly do not multiply - while this entity published 5.72 kW from
    400.2 V x 14.3 A and the wallbox metered 10.12 kW at the wall."""
    assert _power(_charging(chargeUAct="400.2", chargeIAct="14.3")) == 9.91


def test_a_single_phase_charge_keeps_its_honest_product():
    """The case that must not regress: #17's real payload, which matched the
    6.7 kW wallbox it was plugged into exactly as volts x amps."""
    assert _power(_charging(chargeUAct="236.7", chargeIAct="28.4")) == 6.72


def test_a_second_real_single_phase_car_agrees():
    """A different owner's home charger (#10), and the one sample with an
    independent cross-check: 3.27 kW at the plug against a Pack Power of
    -2.97 kW is a 9% gap, which is what AC-DC conversion loss looks like. A
    root-3 factor here would make it 5.66 kW against the same pack draw -
    a charger that delivers less than it takes, which is the shape of wrong
    that this asserts against from below."""
    assert _power(_charging(chargeUAct="231.7", chargeIAct="14.1")) == 3.27


def test_a_dc_session_never_gets_the_three_phase_factor():
    """A DC charge is one circuit into the pack and its product is already the
    power. This is the same 400 V that means three phases on the AC leg, so the
    two legs have to be told apart rather than judged by voltage alone -
    multiplying here would publish 86.6 kW on a 50 kW charger."""
    assert _power(_charging(dcDcConnectStatus="3", dcChargeUAct="400.0",
                            dcChargeIAct="-125.0")) == 50.0


def test_the_power_says_which_supply_and_how_many_phases_it_assumed():
    """The phase count is the one input to this number that cannot be seen from
    outside, so a wrong reading can be diagnosed from the entity itself."""
    attrs = _make("GeelyChargePowerSensor",
                  _charging(chargeUAct="400.2", chargeIAct="14.3")
                  ).extra_state_attributes
    assert attrs == {"volts": 400.2, "amps": 14.3, "supply": "AC", "phases": 3}
    dc = _make("GeelyChargePowerSensor",
               _charging(dcDcConnectStatus="3", dcChargeUAct="400.0",
                         dcChargeIAct="-125.0")).extra_state_attributes
    assert dc["supply"] == "DC" and dc["phases"] == 1


def test_a_payload_with_no_ac_pair_still_reports_the_fast_charge():
    """A trim that omits the AC keys entirely must not read unknown while DC
    fast charging - one absent pair falls through to the other."""
    data = _charging(dcChargeUAct="400.0", dcChargeIAct="125.0")
    ev = data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]
    del ev["chargeUAct"], ev["chargeIAct"]
    assert _power(data) == 50.0


def test_the_live_leg_is_chosen_by_current_never_by_voltage():
    """The trap: DC volts are always the larger number. If the rule compared
    voltages, an AC charge would be reported at the DC pack voltage."""
    v = _power(_charging(chargeUAct="240.0", chargeIAct="32.0",
                        dcChargeUAct="349.0", dcChargeIAct="0.0"))
    assert abs(v - 7.68) < 0.01, v


def test_a_sense_current_with_no_voltage_does_not_win_the_leg():
    """Measured on the real car, plugged in and not charging: the AC leg reads
    0.2 A at 0.0 V. A "first leg with current" rule picks that leg, so a DC
    fast charge happening alongside this noise reported 0 kW."""
    v = _power(_charging(chargeUAct="0.0", chargeIAct="0.2",
                        dcChargeUAct="400.0", dcChargeIAct="125.0"))
    assert v == 50.0, v


def test_that_same_noise_alone_still_reads_zero():
    """With nothing charging, 0.2 A behind 0 V is 0 kW, not a phantom draw."""
    assert _power(_status(chargeUAct="0.0", chargeIAct="0.2")) == 0.0


def test_the_contactor_decides_between_live_looking_legs():
    """Product comparison is dead: #17 proved a nonsense DC voltage can carry
    the bigger product through an AC session. The DC contactor is the
    referee - closed hands the session to the DC pair, open or absent hands
    it to a plausible AC pair even when the DC product is larger."""
    both = dict(chargeUAct="240.0", chargeIAct="0.1",
                dcChargeUAct="349.0", dcChargeIAct="100.0")
    assert _power(_charging(dcDcConnectStatus="3", **both)) == 34.9
    assert _power(_charging(**both)) == 0.02


# ------------------------------------------------ measured on the real car ---

def test_driving_is_not_charging_however_large_the_dc_product():
    """The defect this gate exists for, with the numbers it was found on.

    Driving home unplugged, the DC pair read 338.2 V at +52.4 A. Both halves
    are positive, so a product rule called it a 17.7 kW charge and wrote that
    into the long-term statistics of a car whose supply tops out near 1.8 kW.
    """
    assert _power(_status(dcChargeUAct="338.2", dcChargeIAct="52.4")) == 0.0


def test_the_real_charging_payload_reads_the_wall_leg():
    """Charging at 8 A from a 233 V lead, the pack draws -4.4 A at 346.7 V.

    The negative sign is what makes the DC leg lose here, but it only appears
    once a charge is under way - which is why the sign cannot be the gate."""
    v = _power(_charging(chargeUAct="233.0", chargeIAct="7.800",
                         dcChargeUAct="346.7", dcChargeIAct="-4.4"))
    assert abs(v - 1.82) < 0.01, v


def test_plugged_in_but_idle_reads_zero_not_the_sense_current():
    """Code 1/2 is "Plugged in", not charging: the 0.2 A sense current on the
    AC leg is real and means nothing, so the rate is 0 kW."""
    for code in ("1", "2"):
        v = _power(_status(statusOfChargerConnection=code,
                           chargeUAct="0.0", chargeIAct="0.2"))
        assert v == 0.0, (code, v)


# ---------------------------------------------------------- pack power ---

def _pack(data):
    return _make("GeelyPackPowerSensor", data).native_value


def test_pack_power_is_positive_while_driving():
    """The 17.7 kW the charge sensor must not claim is real, and belongs here."""
    v = _pack(_status(dcChargeUAct="338.2", dcChargeIAct="52.4"))
    assert abs(v - 17.72) < 0.01, v


def test_pack_power_is_negative_while_charging():
    """Into the pack is negative, keeping the car's own sign convention."""
    v = _pack(_charging(dcChargeUAct="346.7", dcChargeIAct="-4.4"))
    assert abs(v + 1.53) < 0.01, v


def test_pack_power_is_not_gated_on_the_charger():
    """Unlike the charge sensors: the flow is real with nothing plugged in,
    which is the reason it is a separate entity rather than a mode of one."""
    assert _pack(_status(dcChargeUAct="349.0", dcChargeIAct="0.0")) == 0.0
    assert _pack(_status(dcChargeUAct="340.0", dcChargeIAct="13.2")) != 0.0


def test_pack_power_records_statistics_and_reports_none_when_absent():
    s = _make("GeelyPackPowerSensor", _status())
    assert s.device_class == "power"
    assert s.state_class == "measurement"
    assert s.native_unit_of_measurement == "kW"
    bare = {"vehicleStatus": {"basicVehicleStatus": {},
                              "additionalVehicleStatus": {"electricVehicleStatus": {}}},
            "_state": {}, "_scheduled_charging": {}}
    assert _pack(bare) is None


# --------------------------------------------------------------- absence ---

def test_no_charge_telemetry_at_all_is_unknown_not_zero():
    """A trim that reports no charge fields must not claim a confident 0 kW."""
    bare = {"vehicleStatus": {"basicVehicleStatus": {},
                              "additionalVehicleStatus": {"electricVehicleStatus": {}}},
            "_state": {}, "_scheduled_charging": {}}
    assert _power(bare) is None


def test_junk_readings_do_not_raise():
    for junk in ("", None, "abc", {}):
        v = _power(_status(chargeUAct=junk, chargeIAct=junk))
        assert v is None or v >= 0, f"{junk!r} -> {v!r}"


def test_a_negative_current_is_not_negative_power():
    """Discharge on the same pins (V2L) must not read as negative charging.

    It used to read 0 kW, because the last-resort return handed back the raw
    AC pair and the power sensor's own amps<=0 guard caught it. The leg
    election now refuses an implausible pair outright, so the honest answer is
    unknown - the point being only that a negative number never appears."""
    v = _power(_charging(chargeUAct="240.0", chargeIAct="-10.0"))
    assert v is None or v == 0.0, v


# ----------------------------------------------- current and voltage pair ---

def test_current_and_voltage_report_the_same_leg_as_power():
    """Split resolvers would let power say DC while current says AC."""
    data = _charging(chargeUAct="240.0", chargeIAct="32.0")
    amps = _make("GeelyChargeCurrentSensor", data).native_value
    volts = _make("GeelyChargeVoltageSensor", data).native_value
    assert (volts, amps) == (240.0, 32.0)
    assert abs(volts * amps / 1000.0 - _power(data)) < 0.01


def test_the_dc_leg_is_reported_whole_when_it_is_the_live_one():
    data = _charging(dcChargeUAct="400.0", dcChargeIAct="125.0")
    assert _make("GeelyChargeVoltageSensor", data).native_value == 400.0
    assert _make("GeelyChargeCurrentSensor", data).native_value == 125.0


# --------------------------------------------------------------- metadata ---

def test_charge_power_is_a_power_entity_so_statistics_work():
    """Without device_class/state_class it records no long-term statistics and
    cannot appear in the energy dashboard - the reason to make it an entity."""
    s = _make("GeelyChargePowerSensor", _status())
    assert s.device_class == "power"
    assert s.state_class == "measurement"
    assert s.native_unit_of_measurement == "kW"


def test_the_raw_charge_fields_are_not_duplicated_by_full_exposure():
    """Each of the four paths a computed sensor owns must be excluded from the
    raw pass, or turning it on yields a twin of every one. The setup adds
    _CHARGE_LEG_PATHS to what the raw pass skips on a car that charges."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    ev = "vehicleStatus.additionalVehicleStatus.electricVehicleStatus"
    for k in ("chargeUAct", "chargeIAct", "dcChargeUAct", "dcChargeIAct"):
        assert f"{ev}.{k}" in sensor._CHARGE_LEG_PATHS, k


# ---------------------------------------------------- the DC session of #10 -
# A real 41-minute DC fast charge on an AU-market EX5, logged poll by poll:
# statusOfChargerConnection sat at 1 ("Plugged in") from plug to unplug while
# the car pulled ~92 kW. The DC contactor (dcDcConnectStatus 3) and the sign
# of dcChargeIAct (negative = into the pack) are the signals that actually
# moved. Values below are verbatim samples from that log.

def _dc_session(**ev):
    ev.setdefault("statusOfChargerConnection", "1")
    ev.setdefault("dcDcConnectStatus", "3")
    ev.setdefault("chargerState", "15")
    return _status(**ev)


def test_a_dc_fast_charge_reports_its_power_despite_the_stuck_status():
    """23:21:11 - 459.7 V at -198.9 A, status still 1 -> 91.43 kW, not 0."""
    data = _dc_session(dcChargeUAct="459.7", dcChargeIAct="-198.9")
    assert _power(data) == 91.43


def test_the_dc_taper_steps_read_correctly_too():
    """23:57:59 - 458.5 V at -56.7 A near the top of the charge."""
    assert _power(_dc_session(dcChargeUAct="458.5", dcChargeIAct="-56.7")) == 26.0


def test_dc_current_reports_magnitude_not_direction():
    """The Charge Current entity is device_class current on a charge port:
    198.9 A, not -198.9 A - the sign is the pack's bookkeeping."""
    data = _dc_session(dcChargeUAct="459.7", dcChargeIAct="-198.9")
    assert _make("GeelyChargeCurrentSensor", data).native_value == 198.9


def test_driving_with_a_glitched_contactor_still_reads_zero():
    """The pack pair reads +52.4 A while DRIVING (positive = out of the pack).
    Even if dcDcConnectStatus glitched to 3 on the road, the current's sign
    must keep the phantom 17.7 kW charge off the graph."""
    data = _status(statusOfChargerConnection="0", dcDcConnectStatus="3",
                   dcChargeUAct="338.2", dcChargeIAct="52.4")
    assert _power(data) == 0.0


def test_plugged_idle_after_a_dc_session_reads_zero():
    """00:02:35, just unplugged: 452.0 V, 0.5 A, contactor back to 0."""
    data = _status(statusOfChargerConnection="0", dcDcConnectStatus="0",
                   dcChargeUAct="452.0", dcChargeIAct="0.5")
    assert _power(data) == 0.0


def test_a_contactor_without_a_current_field_is_not_charging():
    """A trim that reports dcDcConnectStatus but no dcChargeIAct must fall
    back to the official field rather than guess."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    data = _status(statusOfChargerConnection="1", dcDcConnectStatus="3")
    ev = data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]
    del ev["dcChargeIAct"]
    assert sensor._is_charging(data) is False


def test_the_charging_switch_follows_the_dc_session():
    """switch.charging gates on the same composite: on mid-session, off after
    unplug - the field it used to read alone never says DC."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    switch = load("switch")
    sensor = load("sensor")
    mid = _dc_session(dcChargeUAct="459.7", dcChargeIAct="-198.9")
    after = _status(statusOfChargerConnection="0", dcDcConnectStatus="0",
                    dcChargeUAct="452.0", dcChargeIAct="0.5")
    assert sensor._is_charging(mid) is True
    assert sensor._is_charging(after) is False


def test_the_connection_label_says_charging_during_a_dc_session():
    """The raw field says 1 ("Plugged in") for the entire DC session; a label
    reading "Plugged in" during a 90 kW charge is practically wrong."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    mid = _dc_session(dcChargeUAct="459.7", dcChargeIAct="-198.9")
    s = sensor.GeelySensor(_Coord(mid), FAKE_VIN, "Geely (0000)",
                           "charger_connected", "Charger Connection",
                           ("vehicleStatus", "additionalVehicleStatus",
                            "electricVehicleStatus", "statusOfChargerConnection"),
                           None, None, "map", sensor._CHARGER_CONNECTION_MAP)
    assert s.native_value == "Charging"
    idle = _status(statusOfChargerConnection="1")
    s2 = sensor.GeelySensor(_Coord(idle), FAKE_VIN, "Geely (0000)",
                            "charger_connected", "Charger Connection",
                            ("vehicleStatus", "additionalVehicleStatus",
                             "electricVehicleStatus", "statusOfChargerConnection"),
                            None, None, "map", sensor._CHARGER_CONNECTION_MAP)
    assert s2.native_value == "Plugged in"


def test_a_1_0_car_with_the_cable_in_is_charging_only_when_it_says_so():
    """Ten diagnostics files from one E2 (#72): statusOfChargerConnection 3 at
    idle on 100 %, at idle on 58 % with the schedule holding the charge off,
    and while charging on 59 %. isCharging read false/false/true and
    timeToFullyCharged 0/0/155. On that car the code means the cable is in,
    and the catalogue's 1.0 charge scheme is what says so - every other car
    keeps reading 3 as charging, since a token-served Geely EM car's isCharging
    read false through a real charge (#88)."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    f = sensor.charging_from_fields
    idle = _charging(isCharging="false", timeToFullyCharged="0")
    live = _charging(isCharging="true", timeToFullyCharged="155")
    assert f(idle, code_3_is_plugged=True) is False
    assert f(live, code_3_is_plugged=True) is True
    assert f(_charging(isCharging="false", timeToFullyCharged="40"),
             code_3_is_plugged=True) is True, "minutes still counting"
    assert f(_charging(isCharging=False), code_3_is_plugged=True) is False, "a real bool"
    assert f(_charging(isCharging="false", timeToFullyCharged="2047"),
             code_3_is_plugged=True) is False, "2047 is the car's 'no estimate', not minutes"
    assert f(_charging(), code_3_is_plugged=True) is True, \
        "a payload that says neither keeps the code's word"
    assert f(idle) is True and f(live) is True, "no flag: 3 is charging, as on an EX5"
    # The poller's verdict rides in the snapshot; a bare payload still answers.
    assert sensor._is_charging(idle) is True
    idle[sensor.CHARGING_VERDICT_KEY] = False
    assert sensor._is_charging(idle) is False
    live[sensor.CHARGING_VERDICT_KEY] = True
    assert sensor._is_charging(live) is True


def test_the_connection_label_follows_the_verdict_both_ways():
    """An E2 on a full battery with the cable in lit the cards "charging" all
    night (#72): the map says Charging for 3, and the label now defers to the
    composite in that direction too."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    path = ("vehicleStatus", "additionalVehicleStatus",
            "electricVehicleStatus", "statusOfChargerConnection")
    idle = _charging(isCharging="false", timeToFullyCharged="0")
    idle[sensor.CHARGING_VERDICT_KEY] = False
    s = sensor.GeelySensor(_Coord(idle), FAKE_VIN, "Geely (0000)",
                           "charger_connected", "Charger Connection", path,
                           None, None, "map", sensor._CHARGER_CONNECTION_MAP)
    assert s.native_value == "Plugged in"
    idle[sensor.CHARGING_VERDICT_KEY] = True
    assert s.native_value == "Charging"
    del idle[sensor.CHARGING_VERDICT_KEY]
    assert s.native_value == "Charging", "no verdict: the code's word, as before"


def test_charge_complete_survives_a_dc_session():
    """timeToFullyCharged counted 60 down to 16 during the #10 session while
    the old status gate hid the estimate completely."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    mid = _dc_session(dcChargeUAct="459.7", dcChargeIAct="-198.9",
                      timeToFullyCharged="42")
    s = sensor.GeelyChargeCompleteSensor(_Coord(mid), FAKE_VIN, "Geely (0000)")
    assert s.native_value is not None
    idle = _status(timeToFullyCharged="2047")
    s2 = sensor.GeelyChargeCompleteSensor(_Coord(idle), FAKE_VIN, "Geely (0000)")
    assert s2.native_value is None


def test_an_impossible_ac_pair_loses_to_the_pack():
    """#17, verbatim: chargeUAct 1581 V at 16.3 A on a 240 V / 6 kW wallbox.
    No AC supply reaches 1581 V - the mis-scaled pair published 25.77 kW.
    The pack pair carries the truthful rate and must win."""
    data = _charging(chargeUAct="1581.0", chargeIAct="16.3",
                     dcChargeUAct="460.0", dcChargeIAct="-13.7")
    assert _power(data) == 6.3
    assert _make("GeelyChargeVoltageSensor", data).native_value == 460.0
    assert _make("GeelyChargeCurrentSensor", data).native_value == 13.7


def test_a_plausible_ac_pair_still_wins_by_product():
    """The EU car's honest 233 V x 29.5 A must keep beating the pack pair -
    the gate is a wall against impossible values, not a DC preference."""
    data = _charging(chargeUAct="233.0", chargeIAct="29.5",
                     dcChargeUAct="460.0", dcChargeIAct="-13.7")
    assert _power(data) == 6.87


def test_the_real_17_payload_reads_the_wallbox_not_the_nonsense():
    """#17's raw AC-session payload, verbatim: the AC pair is honest
    (236.7 V x 28.4 A = the 6.7 kW wallbox) while dcChargeUAct reads 1586.
    The open DC contactor (dcDcConnectStatus 0) must hand the session to the
    AC pair - apparent-power comparison chose 25.53 kW of fiction here."""
    data = _charging(chargeUAct="236.7", chargeIAct="28.400",
                     dcChargeUAct="1586", dcChargeIAct="-16.1",
                     dcDcConnectStatus="0", chargerState="2")
    assert _power(data) == 6.72
    assert _make("GeelyChargeVoltageSensor", data).native_value == 236.7
    assert _make("GeelyChargeCurrentSensor", data).native_value == 28.4


def test_a_closed_contactor_with_a_dead_dc_pair_falls_back_to_ac():
    """Contactor says DC but the DC pair reads nothing usable - a plausible
    AC pair is better than inventing zeros from a dead leg."""
    data = _charging(dcDcConnectStatus="3", dcChargeUAct="0.0",
                     dcChargeIAct="0.0", chargeUAct="240.0", chargeIAct="30.0")
    assert _power(data) == 7.2


def test_pack_power_refuses_an_impossible_pack_voltage():
    """#22: the same mis-scaled 1586 V that broke the leg election also made
    Pack Power publish -25.5 kW on a 6.7 kW wallbox. This entity feeds
    long-term statistics, so a gap is better than a fabricated figure."""
    data = _charging(dcChargeUAct="1586", dcChargeIAct="-16.1",
                     chargeUAct="236.7", chargeIAct="28.4")
    assert _make("GeelyPackPowerSensor", data).native_value is None


def test_pack_power_still_reports_both_directions_of_a_real_flow():
    """The whole point of this entity: signed pack flow, ungated by charging
    state, as the car's own dashboard shows it."""
    driving = _status(dcChargeUAct="338.2", dcChargeIAct="52.4")
    assert _make("GeelyPackPowerSensor", driving).native_value == 17.72
    charging = _charging(dcChargeUAct="459.7", dcChargeIAct="-198.9")
    assert _make("GeelyPackPowerSensor", charging).native_value == -91.43
    idle = _status(dcChargeUAct="349.0", dcChargeIAct="0.0")
    assert _make("GeelyPackPowerSensor", idle).native_value == 0.0


def test_the_dc_leg_gets_the_same_voltage_wall_as_the_pack():
    """#22 follow-through: with no contactor reported and the AC pair not yet
    plausible, the impossible 1586 V could still win the leg election by the
    fallback branch and publish it as Charge Voltage. The wall is on both
    legs now, so the reading is refused rather than repackaged."""
    data = _charging(chargeUAct="0.0", chargeIAct="0.2",
                     dcChargeUAct="1586", dcChargeIAct="-16.1")
    assert _make("GeelyChargeVoltageSensor", data).native_value is None
    assert _power(data) is None
    # A pack voltage that can be real is still taken there: with nothing said
    # of a contactor, or a blank, this is how a fast charge reads.
    for said in ({}, {"dcDcConnectStatus": ""}, {"chargeUAct": "231.0", "chargeIAct": "0.0"}):
        data = _charging(**{"chargeUAct": "0.0", "chargeIAct": "0.2",
                            "dcChargeUAct": "400.0", "dcChargeIAct": "-25.0", **said})
        assert _make("GeelyChargeVoltageSensor", data).native_value == 400.0, said
        assert _power(data) == 10.0, said


def test_a_charge_from_the_wall_does_not_begin_as_a_fast_charge():
    """An EX5's owner found the first readings of a charge from the wall to be
    the battery's, marked DC. The car says it is charging before its AC pair
    has come up, and the pack's pair reads all the time."""
    for volts, amps, pack in (("0.0", "0.2", "-15.9"), ("0.0", "0.000", "3.1"),
                              ("231.0", "0.0", "-0.4"), ("0.0", "0.0", "-56.0")):
        data = _charging(chargeUAct=volts, chargeIAct=amps,
                         dcChargeUAct="388.0", dcChargeIAct=pack, dcDcConnectStatus="0")
        power = _make("GeelyChargePowerSensor", data)
        assert power.native_value == 0.0, (volts, amps, pack)
        assert power.extra_state_attributes["supply"] == "AC"
        # The port's own readings, less a current with no voltage behind it.
        assert _make("GeelyChargeVoltageSensor", data).native_value == float(volts)
        assert _make("GeelyChargeCurrentSensor", data).native_value == 0.0
        assert _make("GeelyDCChargeCurrentSensor", data).native_value is None
        # The pack's flow keeps its own entity.
        assert _make("GeelyPackPowerSensor", data).native_value == round(
            388.0 * float(pack) / 1000, 2)


def test_more_than_a_wall_gives_is_a_fast_charge_with_the_contactor_open():
    """An EX2 held the contactor at 0 through a fast charge of 54 kW (#79)."""
    data = _charging(chargeUAct="0.0", chargeIAct="0.0", dcChargeUAct="400.0",
                     dcChargeIAct="-135.0", dcDcConnectStatus="0")
    power = _make("GeelyChargePowerSensor", data)
    assert (power.native_value, power.extra_state_attributes["supply"]) == (54.0, "DC")
    # Out of the pack, it is not a charge at all.
    data = _charging(chargeUAct="0.0", chargeIAct="0.0", dcChargeUAct="400.0",
                     dcChargeIAct="135.0", dcDcConnectStatus="0")
    assert _power(data) == 0.0


def test_an_open_contactor_leaves_an_unusable_ac_pair_unknown():
    """No reading of the port to go by: a gap, where the pack's flow used to
    be published as the charge."""
    pack = dict(dcChargeUAct="388.0", dcChargeIAct="-15.9", dcDcConnectStatus="0")
    for bad in ({"chargeUAct": "1581.0", "chargeIAct": "16.3"},
                {"chargeUAct": "231.0", "chargeIAct": "-10.0"},
                {"chargeUAct": "231.0", "chargeIAct": "151.0"},
                {"chargeUAct": "n/a"}):
        data = _charging(**{**pack, **bad})
        assert _power(data) is None, bad
        assert _make("GeelyChargePowerSensor", data).extra_state_attributes is None
        assert _make("GeelyChargeCurrentSensor", data).native_value is None
        assert _make("GeelyDCChargeCurrentSensor", data).native_value is None


def test_a_real_dc_fast_charge_still_passes_the_wall():
    """The window has to be wide enough for an 800 V-class pack: the #10
    session ran at 459.7 V and must be unaffected."""
    data = _charging(dcDcConnectStatus="3", dcChargeUAct="459.7",
                     dcChargeIAct="-198.9")
    assert _power(data) == 91.43
    assert _make("GeelyChargeVoltageSensor", data).native_value == 459.7


# ------------------------------------------------- an EX2 on Geely EM ---
# Its payload has no dcChargeUAct: the pack's voltage comes as the pile's. The
# numbers are the ones owners posted: in an AC charge (#88), parked (#135),
# driven (#79).

def _ex2(**ev):
    data = _status(**{"dcChargePileUAct": "399.0", "dcDcConnectStatus": "0", **ev})
    if "dcChargeUAct" not in ev:
        del data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]["dcChargeUAct"]
    return data


def test_the_pack_of_an_ex2_on_geely_em_is_read_under_the_piles_name():
    """Pack Power had read unknown on this car, always."""
    wall = _ex2(statusOfChargerConnection="3", chargerState="2", chargeUAct="227.5",
                chargeIAct="30.0", dcChargePileUAct="404.25", dcChargeIAct="-15.9")
    assert _pack(wall) == -6.43
    assert _power(wall) == 6.83, "the charge itself is the wall's pair, as before"
    assert _make("GeelyDCChargeVoltageSensor", wall).native_value is None
    # And a fast charge that such a car does flag.
    fast = _make("GeelyChargePowerSensor", _ex2(
        dcDcConnectStatus="3", dcChargePileUAct="400.25", dcChargeIAct="-135.0"))
    assert (fast.native_value, fast.extra_state_attributes["supply"]) == (54.03, "DC")
    assert _pack(_ex2()) == 0.0
    assert _pack(_ex2(dcChargePileUAct="394.75", dcChargeIAct="54.9")) == 21.67
    # The name every other car uses comes first, its impossible number included.
    both = _status(dcChargeUAct="1586", dcChargeIAct="-16.1", dcChargePileUAct="399.0")
    assert _pack(both) is None
    assert _pack(_ex2(dcChargeUAct="", dcChargeIAct="10")) == 3.99, "a blank is no voltage"
    assert _pack(_ex2(dcChargePileUAct="")) is None


def test_the_charging_switch_really_reads_the_composite():
    """An audit deleted the composite branch from the switch and the suite
    stayed green: the older test called load("switch") and then only asserted
    on sensor._is_charging. This drives the entity itself."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    switch = load("switch")
    mid = _dc_session(dcChargeUAct="459.7", dcChargeIAct="-198.9")
    after = _status(statusOfChargerConnection="0", dcDcConnectStatus="0",
                    dcChargeUAct="452.0", dcChargeIAct="0.5")

    def _switch(data):
        defn = next(d for d in switch.SWITCH_DEFS if d[0] == "charging")
        hass = type("H", (), {"data": {}})()
        bundle = {"coordinator": _Coord(data), "api": None, "vin": FAKE_VIN,
                  "device_name": "Geely (0000)"}
        return switch.GeelySwitch(hass, bundle, *defn[:-1])

    assert _switch(mid).is_on is True, "a DC session must show the switch on"
    assert _switch(after).is_on is False


def test_the_charging_switch_works_without_the_raw_field_at_all():
    """The composite exists so the connection field is not needed. A trim that
    omits it entirely used to report unknown for a whole DC session, because
    the missing-value guard ran first."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    switch = load("switch")
    data = _dc_session(dcChargeUAct="459.7", dcChargeIAct="-198.9")
    ev = data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]
    del ev["statusOfChargerConnection"]
    defn = next(d for d in switch.SWITCH_DEFS if d[0] == "charging")
    hass = type("H", (), {"data": {}})()
    ent = switch.GeelySwitch(hass, {"coordinator": _Coord(data), "api": None,
                                    "vin": FAKE_VIN, "device_name": "G"}, *defn[:-1])
    assert ent.is_on is True


def test_no_leg_at_all_beats_publishing_an_impossible_one():
    """The last-resort returns used to hand back the raw pair, so 1586 V
    reached Charge Voltage - which records long-term statistics - while Pack
    Power rejected the same two numbers. Three entities disagreeing about one
    payload is worse than a gap."""
    data = _charging(dcDcConnectStatus="3", dcChargeUAct="1586",
                     dcChargeIAct="16.1")
    ev = data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]
    del ev["chargeUAct"], ev["chargeIAct"]
    assert _make("GeelyChargeVoltageSensor", data).native_value is None
    assert _make("GeelyChargeCurrentSensor", data).native_value is None
    assert _power(data) is None
    assert _make("GeelyPackPowerSensor", data).native_value is None


def test_a_negative_ac_current_is_never_published_as_a_charge_current():
    """V2L discharge on the AC pins: the wall rejects it for power, so it must
    not slip out through the current entity either."""
    data = _charging(chargeUAct="230", chargeIAct="-10")
    ev = data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]
    del ev["dcChargeUAct"], ev["dcChargeIAct"]
    amps = _make("GeelyChargeCurrentSensor", data).native_value
    assert amps is None or amps >= 0, amps


# ------------------------------------------- DC-only current / voltage views ---

def test_dc_sensors_show_the_pile_readings_during_a_dc_session():
    """A live DC fast charge: the DC Charge Current is the magnitude of
    dcChargeIAct, and the DC Charge Voltage is the pile's own output
    (dcChargePileUAct), not the pack's dcChargeUAct."""
    data = _charging(dcDcConnectStatus="3", dcChargeUAct="400.0",
                     dcChargeIAct="-125.0", dcChargePileUAct="398.5")
    assert _make("GeelyDCChargeCurrentSensor", data).native_value == 125.0
    assert _make("GeelyDCChargeVoltageSensor", data).native_value == 398.5


def test_dc_sensors_are_blank_when_idle_even_with_stale_pile_values():
    """The DC fields keep their last-session numbers when parked (or driving),
    so the sensors must read None off a session, not publish 396 V forever."""
    data = _status(dcChargePileUAct="396.0", dcChargeIAct="7.6")
    assert _make("GeelyDCChargeCurrentSensor", data).native_value is None
    assert _make("GeelyDCChargeVoltageSensor", data).native_value is None


def test_dc_sensors_stay_blank_through_an_ac_session():
    """An AC wallbox is charging and the DC pile field still carries a stale
    reading - the DC-only entities must not leak it into an AC charge."""
    data = _charging(chargeUAct="240.0", chargeIAct="30.0",
                     dcChargePileUAct="396.0", dcChargeIAct="7.6")
    assert _make("GeelyDCChargeCurrentSensor", data).native_value is None
    assert _make("GeelyDCChargeVoltageSensor", data).native_value is None


def test_dc_voltage_rejects_an_implausible_pile_reading():
    """The same plausibility wall Pack Power uses: a DC session whose pile
    voltage is nonsense reads the volts Charging Power is worked out from."""
    data = _charging(dcDcConnectStatus="3", dcChargeUAct="400.0",
                     dcChargeIAct="-125.0", dcChargePileUAct="1586.0")
    assert _make("GeelyDCChargeVoltageSensor", data).native_value == 400.0
    assert _make("GeelyDCChargeCurrentSensor", data).native_value == 125.0


def test_dc_voltage_is_the_packs_when_the_pile_field_is_absent():
    """No EX5 posted here sends the pile's voltage, and on them the entity
    stayed blank through a fast charge."""
    data = _charging(dcDcConnectStatus="3", dcChargeUAct="400.0",
                     dcChargeIAct="-125.0")   # no dcChargePileUAct
    assert _make("GeelyDCChargeVoltageSensor", data).native_value == 400.0
    assert _make("GeelyDCChargeCurrentSensor", data).native_value == 125.0
