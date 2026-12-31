"""The sensors the car does not report - we derive them.

These are the ones users notice, and the ones with real arithmetic in them:
division by zero, None operands, unit handling and values that must reset.
"""
from conftest import FAKE_VIN, have_homeassistant, load
from run import skip


def _status(**over):
    ev = {"chargeLevel": "84", "distanceToEmptyOnBatteryOnly": "349",
          "averPowerConsumption": "16.4", "timeToFullyCharged": "95",
          "statusOfChargerConnection": "3"}
    maint = {"odometer": "4646",
             "tyreStatusDriver": "240", "tyreStatusPassenger": "252",
             "tyreStatusDriverRear": "235", "tyreStatusPassengerRear": "238"}
    basic = {"speed": "0", "engineStatus": "engine_off"}
    clim = {}
    ev.update(over.pop("ev", {}))
    maint.update(over.pop("maint", {}))
    basic.update(over.pop("basic", {}))
    clim.update(over.pop("clim", {}))
    return {"vehicleStatus": {
        "basicVehicleStatus": basic,
        "additionalVehicleStatus": {"electricVehicleStatus": ev,
                                    "maintenanceStatus": maint,
                                    "climateStatus": clim, "drivingSafetyStatus": {},
                                    "runningStatus": {}}},
        "_state": {}, "_scheduled_charging": {}}


class _Coord:
    def __init__(self, data):
        self.data = data
        self.last_update_success = True

    def async_add_listener(self, cb, *a, **k):
        return lambda: None


def _make(cls_name, data, *args):
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    cls = getattr(sensor, cls_name)
    return cls(_Coord(data), FAKE_VIN, "Geely EX5 (0000)", *args)


# ----------------------------------------------------------- efficiency ---

def test_efficiency_is_km_per_kwh():
    s = _make("GeelyEfficiencySensor", _status(ev={"averPowerConsumption": "20.0"}))
    # 20 kWh/100km -> 5 km/kWh
    assert abs(s.native_value - 5.0) < 0.01, s.native_value


def test_efficiency_does_not_divide_by_zero():
    for junk in ("0", "0.0", "", None, "abc", "-1"):
        s = _make("GeelyEfficiencySensor", _status(ev={"averPowerConsumption": junk}))
        v = s.native_value
        assert v is None or v > 0, f"{junk!r} produced {v!r}"


def test_efficiency_is_none_when_the_field_is_absent():
    data = _status()
    del data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]["averPowerConsumption"]
    assert _make("GeelyEfficiencySensor", data).native_value is None


def test_energy_per_distance_sensors_can_be_switched_to_miles():
    """A unit picker only appears when the device class has a converter, and
    energy_distance is the one carrying mi/kWh (#37). Two things have to hold:
    the three entities must go through _ENERGY_DISTANCE rather than naming the
    member directly, since it is absent before Home Assistant 2025.3, and their
    unit strings must stay members of UnitOfEnergyDistance or Home Assistant
    rejects the pair instead of converting it."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    from homeassistant.components.sensor import SensorDeviceClass

    sensor = load("sensor")
    if not hasattr(SensorDeviceClass, "ENERGY_DISTANCE"):
        # Before 2025.3 (hacs.json admits 2024.12.0) neither the class nor its
        # converter exists: the three entities go without a device class
        # instead of failing the import, so there is no picker to check.
        from homeassistant.const import MAJOR_VERSION, MINOR_VERSION
        # Only there: a later release without the class would lose the picker.
        assert (MAJOR_VERSION, MINOR_VERSION) < (2025, 3)
        assert sensor._ENERGY_DISTANCE is None
        assert _make("GeelyEfficiencySensor", _status()).device_class is None
        for key in ("avg_consumption", "power_consumption_trip"):
            spec = next(x for x in sensor.SENSOR_SPECS if x[0] == key)
            assert spec[4] is None, key
        return
    from homeassistant.components.sensor.const import DEVICE_CLASS_UNITS
    from homeassistant.util.unit_conversion import EnergyDistanceConverter

    assert sensor._ENERGY_DISTANCE == SensorDeviceClass.ENERGY_DISTANCE
    allowed = DEVICE_CLASS_UNITS[SensorDeviceClass.ENERGY_DISTANCE]

    eff = _make("GeelyEfficiencySensor", _status())
    assert eff.device_class is sensor._ENERGY_DISTANCE
    assert eff.native_unit_of_measurement in allowed

    for key in ("avg_consumption", "power_consumption_trip"):
        spec = next(x for x in sensor.SENSOR_SPECS if x[0] == key)
        assert spec[4] is sensor._ENERGY_DISTANCE, key
        assert spec[3] in allowed, key

    # 15.9 kWh/100km is what a real EX5 reports; a miles install reads 3.9.
    assert round(EnergyDistanceConverter.convert(
        15.9, "kWh/100km", "mi/kWh"), 1) == 3.9


def _spec_sensor(key, data):
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    spec = next(x for x in sensor.SENSOR_SPECS if x[0] == key)
    return sensor.GeelySensor(_Coord(data), FAKE_VIN, "Geely", *spec)


def test_a_consumption_at_the_field_s_ceiling_is_no_measurement():
    """199.9 came from an EX2 Max with 10,798 km on the clock, 310 km left at
    86 % and its 39.4 kWh configured: the entities said 0.5 km/kWh, and 20 km
    for a full battery."""
    data = _status(ev={"averPowerConsumption": "199.9", "averTraPowerConsumption": "199.9",
                       "chargeLevel": "86", "distanceToEmptyOnBatteryOnly": "310"})
    assert _spec_sensor("avg_consumption", data).native_value is None
    assert _spec_sensor("power_consumption_trip", data).native_value is None
    assert _make("GeelyEfficiencySensor", data).native_value is None
    full = _make("GeelyFullRangeSensor", data, 39.4)
    assert full.native_value == 360
    assert full.extra_state_attributes["at_measured_consumption_km"] is None
    data = _status(ev={"averPowerConsumption": "250", "averTraPowerConsumption": "250"})
    assert _spec_sensor("avg_consumption", data).native_value is None
    assert _spec_sensor("power_consumption_trip", data).native_value is None
    # Anything below it is the car's own business.
    data = _status(ev={"averPowerConsumption": "199.8", "averTraPowerConsumption": "199.8"})
    assert _spec_sensor("avg_consumption", data).native_value == 199.8
    assert _spec_sensor("power_consumption_trip", data).native_value == 199.8
    assert _make("GeelyEfficiencySensor", data).native_value == 0.5


def test_a_lifetime_average_of_nothing_is_unknown():
    for sent in ("0.0", "0", 0, "-1.5", "", None, "abc"):
        s = _spec_sensor("avg_consumption", _status(ev={"averPowerConsumption": sent}))
        assert s.native_value is None, sent
    s = _spec_sensor("avg_consumption", _status(ev={"averPowerConsumption": "16.4"}))
    assert s.native_value == 16.4


def test_a_zero_consumption_can_be_shown_per_kilowatt_hour():
    """Home Assistant offers mi/kWh and km/kWh for these sensors (#37), and
    before 2026.11 it divides by the reading to show one: at 0 the entity's
    update raised and it kept its last state. Before 2026.5 every entity after
    it kept its own as well. Before 2025.3 it offers neither."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    if load("sensor")._ENERGY_DISTANCE is None:
        skip("this Home Assistant has no units for energy by distance")
    for unit in ("mi/kWh", "km/kWh"):
        for key, field in (("avg_consumption", "averPowerConsumption"),
                           ("power_consumption_trip", "averTraPowerConsumption")):
            s = _spec_sensor(key, _status(ev={field: "0.0"}))
            s._sensor_option_unit_of_measurement = unit
            assert s.native_value is None and s.state is None, (unit, key)
            s = _spec_sensor(key, _status(ev={field: "15.9"}))
            s._sensor_option_unit_of_measurement = unit
            assert round(float(s.state), 1) == {"mi/kWh": 3.9, "km/kWh": 6.3}[unit], key
    # In the car's own unit, and in Wh/km, a trip that used nothing says so.
    s = _spec_sensor("power_consumption_trip", _status(ev={"averTraPowerConsumption": "0.0"}))
    assert s.native_value == 0.0
    s._sensor_option_unit_of_measurement = "Wh/km"
    assert s.native_value == 0.0 and float(s.state) == 0.0


def _whole_car(charging_from):
    """Every number the sensors read, on a hybrid that charges on AC or DC."""
    dc = charging_from == "DC"
    data = _status(
        ev={"chargeLevel": "60", "distanceToEmptyOnBatteryOnly": "39",
            # A Starray's own figure for a full battery is 0: there it is scaled.
            "distanceToEmptyOnBattery20Soc": "85" if dc else "0",
            "distanceToEmptyOnBattery100Soc": "17" if dc else "0",
            "averPowerConsumption": "16.4", "averTraPowerConsumption": "12.0",
            "timeToFullyCharged": "95", "odometerOnBatteryOnly": "49635",
            "disChargeIAct": "1.0", "disChargeUAct": "230.0",
            "chargeUAct": "0.0" if dc else "236.7", "chargeIAct": "0.0" if dc else "28.4",
            "dcChargeUAct": "350.0", "dcChargeIAct": "-200.0" if dc else "-18.0",
            "dcChargePileUAct": "360.0", "dcDcConnectStatus": "3" if dc else "0",
            "statusOfChargerConnection": "1" if dc else "3"},
        maint={"tyreTempDriver": "21.0", "tyreTempPassenger": "21.0", "tyreTempDriverRear": "19.0",
               "tyreTempPassengerRear": "19.0", "daysToService": "32", "distanceToService": "8563",
               "engineOilHealthLevel": "92", "engineHrsToService": "764",
               "mainBatteryStatus": {"chargeLevel": "98.7", "voltage": "13.9"}},
        # And the fuel range, worked out from the litres where the car sends 0.
        basic={"speed": "12.5", "distanceToEmpty": "157" if dc else "0",
               "position": {"altitude": "29"}},
        clim={"interiorTemp": "26.5", "exteriorTemp": "34.0"})
    vehicle = data["vehicleStatus"]
    vehicle["updateTime"] = "1785990000000"
    vehicle["additionalVehicleStatus"].update({
        "runningStatus": {"fuelLevel": "11.2", "fuelLevelPct": "17", "aveFuelConsumption": "2.5",
                          "aveTraFuelConsumption": "1.5", "tripMeter1": "6409.4", "tripMeter2": "13.7",
                          "avgSpeed": "41", "engineCoolantTemperature": "18.0"},
        "fuelStatus": {"odometerOnFuelOnly": "14740"}, "pollutionStatus": {"relHumSts": "12.5"},
        "drivingBehaviourStatus": {"engineSpeed": "0.0"}})
    return data


def test_a_reading_that_is_no_finite_number_costs_no_more_than_itself():
    """Each number the sensors read, in turn, in the ways "not a number" can be
    sent. Home Assistant refuses such a state, and before 2026.5 the entity
    that gave it one took the update of every entity after it along."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import asyncio
    import math
    import types
    sensor, p = load("sensor"), load("propulsion")

    def leaves(tree, path=()):
        for key, value in tree.items():
            if isinstance(value, dict):
                yield from leaves(value, (*path, key))
            elif value.lstrip("-").replace(".", "", 1).isdigit():
                yield (*path, key)

    # Whether the car charges is read from these alone.
    for charging_from, says_so in (("AC", ("statusOfChargerConnection",)),
                                   ("DC", ("dcDcConnectStatus", "dcChargeIAct"))):
        coord = _Coord(_whole_car(charging_from))
        hass = types.SimpleNamespace(data={"geely_connect": {"e1": {
            "api": object(), "vin": FAKE_VIN, "device_name": "Geely", "capabilities": {},
            "coordinator": coord,
            "propulsion": p.Verdict(kind=p.Propulsion.HYBRID, has_tank=True, has_plug=True,
                                    source="declared")}}})
        entry = types.SimpleNamespace(entry_id="e1", data={"vin": FAKE_VIN}, options={})
        got = []
        asyncio.run(sensor.async_setup_entry(hass, entry, lambda e, *a, **k: got.extend(e)))
        read = {e.unique_id.rsplit(f"{FAKE_VIN}_", 1)[-1]: e for e in got}
        whole = {key: e.native_value for key, e in read.items()}
        # Nothing here is unknown to begin with, but what this stand-in lacks.
        assert {k for k, v in whole.items() if v is None} <= {
            "last_updated", "last_trip", "park_brake", "dc_charge_current",
            "dc_charge_voltage"}, whole
        numbers = list(leaves(coord.data["vehicleStatus"]))
        assert len(numbers) > 45, len(numbers)
        for path in numbers:
            host = coord.data["vehicleStatus"]
            for key in path[:-1]:
                host = host[key]
            kept = host[path[-1]]
            for odd in ("NaN", "Infinity", "-Infinity", "1e400", 10 ** 400, float("nan")):
                host[path[-1]] = odd
                for key, e in read.items():
                    value = e.native_value
                    # A word's sensor has no unit, and shows whatever is sent.
                    assert (e.native_unit_of_measurement is None or value is None
                            or math.isfinite(value)), (path, odd, key)
                assert sensor._is_charging(coord.data) is (path[-1] not in says_so), (path, odd)
            host[path[-1]] = kept
        read["last_trip"]._was_running = read["trip_in_progress"]._was_running = None
        again = {key: e.native_value for key, e in read.items()}
        # Charge Complete is counted from now, to the minute, and the minute can
        # turn between the two readings.
        later = again.pop("charge_complete") - whole.pop("charge_complete")
        assert 0 <= later.total_seconds() <= 120, later
        assert again == whole
    climate = {"winPosDriver": "Infinity", "winPosPassenger": "8", "winPosDriverRear": 10 ** 400}
    assert load("helpers").windows_position(
        {"vehicleStatus": {"additionalVehicleStatus": {"climateStatus": climate}}}) == 8
    # A stamp no calendar has is no stamp.
    for odd in ("1e30", 1e30, "-5", "0"):
        assert sensor._reported_at({"vehicleStatus": {"updateTime": odd}}) is None, odd


def test_geely_em_s_engine_state_is_left_as_it_is_sent():
    """An automation may compare with it, so the words Off and Running come
    from the translations, which the entity is given a key for."""
    for sent, shown in (("engine-running", "engine-running"), ("engine-off", "engine-off"),
                        ("engine_running", "Running"), ("engine_off", "Off")):
        s = _spec_sensor("engine_state", _status(basic={"engineStatus": sent}))
        assert s.native_value == shown
        assert (s.translation_key, s.name) == ("engine_state", "Engine State")
    assert _spec_sensor("speed", _status()).translation_key is None


# ---------------------------------------------------------- full range ---

def test_full_range_extrapolates_to_a_hundred_percent():
    s = _make("GeelyFullRangeSensor", _status(ev={"chargeLevel": "50",
                                                  "distanceToEmptyOnBatteryOnly": "200"}))
    assert abs(s.native_value - 400) < 1, s.native_value


def test_full_range_is_blank_at_a_low_charge_where_it_is_noise():
    s = _make("GeelyFullRangeSensor", _status(ev={"chargeLevel": "5",
                                                  "distanceToEmptyOnBatteryOnly": "20"}))
    assert s.native_value is None


# Charge, range left, and the fields named for 100 % and for 20 %, as eight
# cars sent them: five EX5s, then three EX2s on Geely EM (one of them twice).
_OWN_FIGURES = (("100", "362", "74", "362"), ("87", "315", "74", "362"),
                ("89", "323", "74", "365"), ("86", "357", "85", "415"),
                ("100", "397", "82", "397"), ("59.0", "175", "59", "296"),
                ("50.4", "148", "58", "293"), ("96.0", "332", "69", "345"),
                ("91", "268", "58", "294"))


def _full_range(charge, left, at_100=None, at_20=None, *args):
    return _make("GeelyFullRangeSensor", _status(ev={
        "chargeLevel": charge, "distanceToEmptyOnBatteryOnly": left,
        "distanceToEmptyOnBattery100Soc": at_100,
        "distanceToEmptyOnBattery20Soc": at_20}), *args)


def test_full_range_is_the_car_s_own_figure_where_it_sends_one():
    for charge, left, at_100, at_20 in _OWN_FIGURES:
        full = int(at_20)
        # What makes it that figure: it is what the range left scales up to.
        assert abs(full - _full_range(charge, left).native_value) <= 2, charge
        s = _full_range(charge, left, at_100, at_20)
        assert s.native_value == full, charge
        assert s.extra_state_attributes["car_estimate_scaled_km"] == full
        # Named the right way round, they would say the same.
        assert _full_range(charge, left, at_20, at_100).native_value == full
    # Not scaled up from anything, so no charge is too low for it.
    assert _full_range("6", "22", "74", "362").native_value == 362
    assert _full_range(None, "22", "74", "362").native_value == 362


def test_full_range_is_scaled_up_where_the_car_s_own_figure_is_missing():
    """A Starray sends 0 in both fields; one of the two alone cannot be told
    from the range at 20 %, and two alike are no pair."""
    for at_100, at_20 in (("0", "0"), (None, None), ("", ""), ("74", None),
                          (None, "362"), ("74", "0"), ("abc", "362"), ("-74", "362"),
                          ("2047", "2047"), ("362", "362"), ("150", "362")):
        assert _full_range("50", "200", at_100, at_20).native_value == 400, (at_100, at_20)


# Charge and electric range as three Starray EM-i sent them.
_STARRAYS = (("56", "34"), ("85", "67"), ("74", "54"), ("98", "81"),
             ("76", "57"), ("100", "83"))


def test_a_hybrid_s_full_range_does_not_move_with_its_charge():
    """Scaled from 0 %, the same three cars read from 9 km at 22 % of charge to
    83 at 100: a hybrid keeps a quarter of its battery for the engine's help."""
    for charge, left in _STARRAYS:
        got = _full_range(charge, left, "0", "0", 0.0, True).native_value
        assert 82 <= got <= 84, (charge, left, got)
    assert _full_range("40", "17", "0", "0", 0.0, True).native_value == 85
    for charge, left in (("39.9", "16"), ("36", "12"), ("25", "1"), ("22", "2"), ("80", "0")):
        assert _full_range(charge, left, "0", "0", 0.0, True).native_value is None, charge
    # One that sends its own figure is taken at its word, at any charge.
    assert _full_range("30", "6", "17", "85", 0.0, True).native_value == 85


def test_a_hybrid_is_never_shown_the_measured_figure():
    """Its lifetime average counts the kilometres driven on fuel as well."""
    s = _make("GeelyFullRangeSensor", _status(ev={
        "chargeLevel": "100", "distanceToEmptyOnBatteryOnly": "83",
        "averPowerConsumption": "12.6"}), 18.4, True)
    assert s.native_value == 83
    a = s.extra_state_attributes
    assert a["method"] == "car estimate scaled to 100%"
    assert a["at_measured_consumption_km"] is None
    assert a["battery_capacity_kwh"] == 18.4


def test_the_full_range_of_a_car_with_a_tank_is_a_hybrid_s():
    if not have_homeassistant():
        skip("homeassistant not installed")
    import asyncio
    import types
    sensor, p = load("sensor"), load("propulsion")
    for tank, want in ((True, 83), (False, 75)):
        kind = p.Propulsion.HYBRID if tank else p.Propulsion.ELECTRIC
        hass = types.SimpleNamespace(data={"geely_connect": {"e1": {
            "api": object(), "vin": FAKE_VIN, "device_name": "Geely", "capabilities": {},
            "coordinator": _Coord(_status(ev={"chargeLevel": "76",
                                              "distanceToEmptyOnBatteryOnly": "57"})),
            "propulsion": p.Verdict(kind=kind, has_tank=tank, has_plug=True,
                                    source="declared")}}})
        entry = types.SimpleNamespace(entry_id="e1", data={"vin": FAKE_VIN},
                                      options={"battery_capacity_kwh": 18.4} if tank else {})
        got = []
        asyncio.run(sensor.async_setup_entry(hass, entry, lambda e, *a, **k: got.extend(e)))
        full = next(e for e in got if e.unique_id.endswith("_full_range"))
        assert full.native_value in (want, want + 1), (tank, full.native_value)


def test_full_range_survives_a_zero_or_missing_charge():
    for junk in ("0", "", None, "abc"):
        s = _make("GeelyFullRangeSensor", _status(ev={"chargeLevel": junk}))
        s.native_value           # must not raise


# ------------------------------------------------------ charge complete ---

def test_charge_complete_is_a_timestamp_while_charging():
    s = _make("GeelyChargeCompleteSensor",
              _status(ev={"statusOfChargerConnection": "3", "timeToFullyCharged": "60"}))
    assert s.native_value is not None
    assert hasattr(s.native_value, "tzinfo"), "must be timezone-aware"


def test_charge_complete_is_blank_when_not_charging():
    s = _make("GeelyChargeCompleteSensor",
              _status(ev={"statusOfChargerConnection": "0", "timeToFullyCharged": "60"}))
    assert s.native_value is None


def test_charge_complete_handles_a_garbled_minute_count():
    # "nan" earns its place: it passes float() and every ordinary comparison
    # (all False), and timedelta(minutes=nan) raises inside the state write.
    for junk in ("", None, "abc", "-5", "nan", "NaN", "inf"):
        s = _make("GeelyChargeCompleteSensor",
                  _status(ev={"statusOfChargerConnection": "3", "timeToFullyCharged": junk}))
        assert s.native_value is None, junk


def test_charge_complete_rejects_the_not_available_sentinel():
    """2047 is 0x7FF - an 11-bit field with every bit set, which is how the car
    says "no estimate". Published verbatim it reads as a 34-hour charge."""
    s = _make("GeelyChargeCompleteSensor",
              _status(ev={"statusOfChargerConnection": "3",
                          "timeToFullyCharged": "2047"}))
    assert s.native_value is None


def test_time_to_full_spec_rejects_the_sentinel_too():
    """The curated minute sensor reads the same field, so it must filter the
    same value - otherwise the two disagree about the same quantity."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    assert sensor._coerce("2047", "minutes") is None
    assert sensor._coerce("95", "minutes") == 95.0
    assert sensor._coerce("0", "minutes") is None
    assert sensor._coerce("abc", "minutes") is None
    spec = next(s for s in sensor.SENSOR_SPECS if s[0] == "time_to_full_min")
    assert spec[5] == "minutes", "time_to_full_min must go through the filter"


# ------------------------------------------------------------- tires ---

def _tire(data, unit="psi"):
    # (key, friendly_name, field-path) as sensor.py builds them
    return _make("GeelyTireSensor", data, "front_left", "Tire Front-Left",
                 ("tyreStatusDriver",), unit)


def test_tire_sensor_converts_to_the_unit_picked_at_setup():
    kpa = 240.0
    expect = {"kPa": kpa, "bar": kpa / 100.0, "psi": kpa / 6.894757}
    for unit, want in expect.items():
        s = _tire(_status(), unit)
        assert s.native_value is not None, f"{unit}: no reading"
        assert abs(s.native_value - want) < 0.5, f"{unit}: {s.native_value} vs {want}"


def test_tire_sensor_exposes_all_three_units_regardless_of_the_choice():
    s = _tire(_status(), "psi")
    attrs = s.extra_state_attributes
    for unit in ("psi", "bar", "kPa"):
        assert unit in attrs, f"{unit} attribute missing"


def test_tire_sensor_is_blank_when_the_car_reports_nothing():
    data = _status()
    data["vehicleStatus"]["additionalVehicleStatus"]["maintenanceStatus"] = {}
    s = _tire(data)
    assert s.native_value is None


def test_tire_sensor_has_no_device_class():
    """A pressure device_class hands the display unit to Home Assistant, which
    is exactly what stopped the setup choice from being honoured."""
    s = _tire(_status())
    assert getattr(s, "_attr_device_class", None) is None


# -------------------------------------------------------------- trips ---

def test_a_trip_is_measured_from_the_odometer_between_engine_on_and_off():
    trip = _make("GeelyLastTripSensor", _status(basic={"engineStatus": "engine_off"}))
    trip._was_running = False
    # engine on at 4646
    trip.coordinator.data = _status(basic={"engineStatus": "engine_running"},
                                    maint={"odometer": "4646"})
    trip._advance()
    assert trip._start_km == 4646.0
    # engine off at 4696 -> 50 km
    trip.coordinator.data = _status(basic={"engineStatus": "engine_off"},
                                    maint={"odometer": "4696"})
    trip._advance()
    assert abs(trip._last_trip - 50.0) < 0.1, trip._last_trip


def test_an_engine_that_ran_without_moving_the_car_is_no_trip():
    """An E2 reports its engine running while remote climate runs (#72), so
    warming the car up in the morning put 0.0 in place of yesterday's trip."""
    trip = _make("GeelyLastTripSensor", _status())
    trip._last_trip = 12.5
    for engine, km in (("engine_running", "3678.0"), ("engine_off", "3678.0")):
        trip.coordinator.data = _status(basic={"engineStatus": engine},
                                        maint={"odometer": km})
        assert trip.native_value == 12.5, engine
    assert trip._start_km is None and trip._was_running is False
    # The next one that goes anywhere is counted from its own start.
    for engine, km in (("engine_running", "3678.0"), ("engine_off", "3678.4")):
        trip.coordinator.data = _status(basic={"engineStatus": engine},
                                        maint={"odometer": km})
        trip._advance()
    assert trip._last_trip == 0.4


def test_an_absurd_or_negative_odometer_delta_is_ignored():
    """A misreported odometer must not overwrite a good trip value."""
    trip = _make("GeelyLastTripSensor", _status())
    trip._was_running = True
    trip._start_km = 4646.0
    trip._last_trip = 50.0
    for bad in ("4000", "99999"):     # backwards, and absurdly far
        trip.coordinator.data = _status(basic={"engineStatus": "engine_off"},
                                        maint={"odometer": bad})
        trip._was_running = True
        trip._start_km = 4646.0
        trip._advance()
        assert trip._last_trip == 50.0, f"{bad} overwrote the previous trip"


def test_a_poll_with_nothing_useful_changes_no_trip_state():
    trip = _make("GeelyLastTripSensor", {"vehicleStatus": {}})
    before = (trip._start_km, trip._last_trip, trip._was_running)
    trip._advance()
    assert (trip._start_km, trip._last_trip, trip._was_running) == before


def test_trip_in_progress_reads_zero_when_parked():
    s = _make("GeelyTripInProgressSensor", _status(basic={"engineStatus": "engine_off"}))
    s._start_km = None
    assert s.native_value in (0, 0.0, None)


# ------------------------------------------- the retracted P145 "offset" ---
# A per-series exterior-temperature correction shipped in v1.21.4 and was
# retracted in v1.21.5: one P145 car reported the field a steady +10 above
# its cluster across three synchronized captures, but a second P145 read it
# 10 LOW while parked and 10 HIGH after a drive (#11). No constant can fix
# a field that behaves like that, so the value passes through untouched and
# only the generic offset plumbing remains.

def test_no_series_temperature_correction_is_applied():
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    assert not hasattr(sensor, "_exterior_temp_offset")


def test_the_offset_plumbing_still_works_for_a_future_calibration():
    """Kept deliberately: the next calibration question will want it, and an
    untested spare part is worse than none."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    data = {"vehicleStatus": {"additionalVehicleStatus": {
        "climateStatus": {"exteriorTemp": "34.0"}}}}
    class _C:
        def __init__(self): self.data = data; self.last_update_success = True
        def async_add_listener(self, cb, *a, **k): return lambda: None
    path = ("vehicleStatus", "additionalVehicleStatus", "climateStatus",
            "exteriorTemp")
    plain = sensor.GeelySensor(_C(), "VIN000", "Geely (0000)", "exterior_temp",
                               "Exterior Temperature", path, "°C", None, "float", None)
    assert plain.native_value == 34.0
    shifted = sensor.GeelySensor(_C(), "VIN000", "Geely (0000)", "exterior_temp",
                                 "Exterior Temperature", path, "°C", None, "float",
                                 None, value_offset=-10.0)
    assert shifted.native_value == 24.0


# ------------------------- Range At Full Charge: two answers, one honest state
# An owner circled this figure: their card read 426 km while the same card showed
# their lifetime consumption at 22.7 kWh/100 km, which on a 60.22 kWh pack is 265.
# Both numbers are real. 426 is the car's own optimistic estimate scaled up - it
# lands near the WLTP figure for that pack - and 265 is what this car actually
# does. The pack size is not in any payload and cannot be guessed (the EX5 alone
# ships 49.52, 60.22 and 68.39 kWh, and the rated range moves again with the
# trim's wheels), so it is configured, and only then does the honest figure win.

def test_the_measured_figure_wins_once_the_pack_size_is_known():
    s = _make("GeelyFullRangeSensor",
              _status(ev={"chargeLevel": "60", "distanceToEmptyOnBatteryOnly": "256",
                          "averPowerConsumption": "22.7"}),
              60.22)
    # 60.22 kWh at 22.7 kWh/100km
    assert s.native_value == 265
    a = s.extra_state_attributes
    assert a["method"] == "measured consumption"
    assert a["at_measured_consumption_km"] == 265
    # The optimistic one is still there to be compared against - this is the
    # 426 from the report.
    assert a["car_estimate_scaled_km"] == 427
    assert a["battery_capacity_kwh"] == 60.22


def test_without_a_pack_size_nothing_changes_for_anyone():
    s = _make("GeelyFullRangeSensor",
              _status(ev={"chargeLevel": "60", "distanceToEmptyOnBatteryOnly": "256",
                          "averPowerConsumption": "22.7"}))
    assert s.native_value == 427
    a = s.extra_state_attributes
    assert a["method"] == "car estimate scaled to 100%"
    assert a["at_measured_consumption_km"] is None
    assert a["battery_capacity_kwh"] is None


def test_a_pack_size_with_no_consumption_yet_falls_back_rather_than_blanking():
    """A car fresh from the factory reports no lifetime average. Better the
    optimistic number than an empty tile."""
    # The fixture supplies a lifetime average by default; a new car has none.
    data = _status(ev={"chargeLevel": "60", "distanceToEmptyOnBatteryOnly": "256"})
    del data["vehicleStatus"]["additionalVehicleStatus"][
        "electricVehicleStatus"]["averPowerConsumption"]
    sensor = load("sensor")
    s = sensor.GeelyFullRangeSensor(_Coord(data), FAKE_VIN, "Geely EX5 (0000)", 60.22)
    assert s.native_value == 427
    assert s.extra_state_attributes["method"] == "car estimate scaled to 100%"
    for junk in ("0", "-3", "", None, "abc"):
        s = _make("GeelyFullRangeSensor",
                  _status(ev={"chargeLevel": "60",
                              "distanceToEmptyOnBatteryOnly": "256",
                              "averPowerConsumption": junk}), 60.22)
        assert s.native_value == 427, junk


def test_the_measured_figure_stands_alone_when_the_car_estimate_is_unusable():
    """Below 10% charge the extrapolation is noise and used to blank the entity.
    With a pack size the measured figure does not depend on the charge at all."""
    s = _make("GeelyFullRangeSensor",
              _status(ev={"chargeLevel": "4", "distanceToEmptyOnBatteryOnly": "11",
                          "averPowerConsumption": "22.7"}), 60.22)
    assert s.native_value == 265
    assert s.extra_state_attributes["car_estimate_scaled_km"] is None


# ---------------------- the exterior temperature, and why it is opt-in --------
# Every synchronised sample anyone produced reads exactly +10.0 against the car's
# own cluster: three on a Starray (15->25, 15->25, 24->34), one on an EX5
# (22->32), one after a drive (19->29). A sixth, on a car parked for hours, read
# 19.7 real against 10 reported - ten the other way. A shipped constant was
# retracted for that reason (v1.21.5); this is the owner's own measurement.

def test_the_offset_moves_only_the_exterior_temperature():
    if not have_homeassistant():
        skip("homeassistant not installed")
    import asyncio
    import types
    sensor = load("sensor")

    class Hass:
        def __init__(self):
            self.data = {"geely_connect": {"e1": {
                "api": object(), "coordinator": _Coord(_status(
                    clim={"exteriorTemp": "25.0", "interiorTemp": "21.1"})),
                "vin": FAKE_VIN, "device_name": "Geely", "capabilities": {}}}}

    entry = types.SimpleNamespace(entry_id="e1",
                                  data={"vin": FAKE_VIN},
                                  options={"exterior_temp_offset": -10})
    got = []
    asyncio.run(sensor.async_setup_entry(Hass(), entry,
                                         lambda e, *a, **k: got.extend(list(e))))
    by_key = {e._attr_unique_id.rsplit(f"{FAKE_VIN}_", 1)[-1]: e
              for e in got if hasattr(e, "_attr_unique_id")}
    # The Starray pair from #11: cluster said 15, the cloud said 25.
    assert by_key["exterior_temp"].native_value == 15.0
    # Nothing else moves - the interior reading was never in question.
    assert by_key["interior_temp"].native_value == 21.1


def test_no_offset_is_applied_unless_someone_asks():
    if not have_homeassistant():
        skip("homeassistant not installed")
    import asyncio
    import types
    sensor = load("sensor")

    class Hass:
        def __init__(self):
            self.data = {"geely_connect": {"e1": {
                "api": object(), "coordinator": _Coord(_status(
                    clim={"exteriorTemp": "25.0"})),
                "vin": FAKE_VIN, "device_name": "Geely", "capabilities": {}}}}

    for options in ({}, {"exterior_temp_offset": 0},
                    {"exterior_temp_offset": "not a number"}):
        entry = types.SimpleNamespace(entry_id="e1", data={"vin": FAKE_VIN},
                                      options=options)
        got = []
        asyncio.run(sensor.async_setup_entry(Hass(), entry,
                                            lambda e, *a, **k: got.extend(list(e))))
        ext = next(e for e in got if getattr(e, "_attr_unique_id", "")
                   .endswith("_exterior_temp"))
        assert ext.native_value == 25.0, options


def test_the_tyre_temperatures_are_read_at_last():
    """In every payload the whole time, exposed by nothing. On a car that has
    stood a while they are the only ambient measurement in the payload that is
    not ten degrees out - #11's own diagnostics had them at 19-21 while
    exteriorTemp said 25 and the cluster said 15."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    data = _status(maint={"tyreTempDriver": "21.0", "tyreTempPassenger": "21.0",
                          "tyreTempDriverRear": "19.0",
                          "tyreTempPassengerRear": "19.0"})
    sensor = load("sensor")
    got = {}
    for key, want in (("tire_temp_fl", 21.0), ("tire_temp_fr", 21.0),
                      ("tire_temp_rl", 19.0), ("tire_temp_rr", 19.0)):
        spec = next(x for x in sensor.SENSOR_SPECS if x[0] == key)
        e = sensor.GeelySensor(_Coord(data), FAKE_VIN, "Geely", *spec)
        got[key] = e.native_value
        assert e.native_value == want, (key, e.native_value)
    assert len(got) == 4


# ------------------ #24: the car stops reporting when it sleeps ---------------
# An owner graphed their exterior AND interior temperatures against two real
# sensors over 24 hours. Both Geely lines sat flat - the outside one at 35 C -
# from midnight to 14:00 while the real air went 13 -> 9 -> 19, and moved only
# when the car was shifted. A poll every thirty seconds republishes a snapshot the
# car has not refreshed, and the recorder draws that as a live measurement.

def _with_update_time(ms):
    data = _status(clim={"exteriorTemp": "35.0", "interiorTemp": "17.3"})
    data["vehicleStatus"]["updateTime"] = ms
    return data


def test_the_car_reported_at_sensor_reads_the_cars_own_stamp():
    if not have_homeassistant():
        skip("homeassistant not installed")
    import datetime as dt
    s = _make("GeelyCarReportedAtSensor", _with_update_time("1785990368223"))
    got = s.native_value
    assert got is not None
    assert got.tzinfo is not None, "a timestamp entity needs an aware datetime"
    assert got == dt.datetime.fromtimestamp(1785990368.223, dt.timezone.utc)


def test_a_car_that_sent_no_stamp_says_nothing_rather_than_1970():
    if not have_homeassistant():
        skip("homeassistant not installed")
    for junk in (None, "", "0", 0, "-1", "abc", {}):
        s = _make("GeelyCarReportedAtSensor", _with_update_time(junk))
        assert s.native_value is None, junk


def test_the_two_temperatures_carry_their_own_age():
    """So that a fourteen-hour-old reading does not have to be inferred from a
    flat line on a graph."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import datetime as dt
    sensor = load("sensor")
    fourteen_hours_ago = (dt.datetime.now(dt.timezone.utc)
                          - dt.timedelta(hours=14)).timestamp() * 1000
    data = _with_update_time(str(int(fourteen_hours_ago)))
    for key in ("exterior_temp", "interior_temp"):
        spec = next(x for x in sensor.SENSOR_SPECS if x[0] == key)
        e = sensor.GeelySensor(_Coord(data), FAKE_VIN, "Geely", *spec)
        a = e.extra_state_attributes
        assert a is not None, key
        assert 835 < a["age_minutes"] < 845, (key, a)
        assert a["car_reported_at"].endswith("+00:00"), a


def test_an_age_is_shown_and_not_kept_in_the_history():
    """It is another number at every poll, so each poll of a parked car stored
    both temperatures' attributes anew. Home Assistant leaves out of the
    database what the class names, and shows it as ever."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    spec = next(x for x in sensor.SENSOR_SPECS if x[0] == "interior_temp")
    e = sensor.GeelySensor(_Coord(_with_update_time("1785990368223")), FAKE_VIN, "Geely", *spec)
    assert set(e.extra_state_attributes) == set(sensor.GeelySensor._unrecorded_attributes)


def test_nothing_else_is_cluttered_with_an_age():
    """Every field in the payload ages together; these are the two anyone holds a
    thermometer against, and 70-odd entities carrying the same attribute would be
    noise."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    data = _with_update_time("1785990368223")
    for key in ("battery", "range", "speed", "total_mileage", "12v_battery"):
        spec = next(x for x in sensor.SENSOR_SPECS if x[0] == key)
        e = sensor.GeelySensor(_Coord(data), FAKE_VIN, "Geely", *spec)
        assert e.extra_state_attributes is None, key
