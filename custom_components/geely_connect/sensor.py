"""Sensors for Geely (international).

Reads from coordinator.data, which is the `data` block of
GET /remote-control/vehicle/status/{VIN}. Live keys are nested under
`vehicleStatus.{basicVehicleStatus|additionalVehicleStatus.{...}}`.
The server sends every numeric value as a string - we coerce here.
"""
# -----------------------------------------------------------------------------
# Portions of this file - the reverse-engineered Geely protocol / field mappings
# (the parts that required protocol research) - are derived from
# nitaybz/geely-global-ha, used under the MIT License. See NOTICE.txt.
# Original framework, security hardening and transport are our own work.
# -----------------------------------------------------------------------------
from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    REVOLUTIONS_PER_MINUTE,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfLength,
    UnitOfPower,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolume,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo, EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as _dt_util
from homeassistant.util.unit_conversion import DistanceConverter

from .const import (
    CONF_BATTERY_KWH,
    CONF_EXTERIOR_TEMP_OFFSET,
    CONF_FULL_EXPOSURE,
    CONF_PRESSURE_UNIT,
    DEFAULT_PRESSURE_UNIT,
    DOMAIN,
)
from .helpers import minutes_or_none as _minutes_or_none
from .helpers import number
from .helpers import walk as _walk
from .helpers import speed_is_stale
from .helpers import exterior_temp_is_stale

# Keys that represent a tire pressure (raw value is kPa; converted per user unit).
_TIRE_KEYS = {"tire_pressure_fl", "tire_pressure_fr", "tire_pressure_rl", "tire_pressure_rr"}

# Our setup-time unit codes -> the constants Home Assistant converts between.
# The strings already match, but going through UnitOfPressure keeps us honest
# if either side ever renames one.
_PRESSURE_UNIT_TO_HA: dict[str, str] = {
    "psi": UnitOfPressure.PSI,
    "bar": UnitOfPressure.BAR,
    "kPa": UnitOfPressure.KPA,
}

# kPa (what the car sends) -> the unit picked at setup, and how many decimals
# that unit deserves.
_PRESSURE_FROM_KPA: dict[str, tuple[float, int]] = {
    "psi": (0.1450377, 1),
    "bar": (0.01, 2),
    "kPa": (1.0, 0),
}

# The four corners, in the order they sit on the car.
_TIRE_CORNERS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("front_left",  "Tire Front-Left",  ("tyreStatusDriver",)),
    ("front_right", "Tire Front-Right", ("tyreStatusPassenger",)),
    ("rear_left",   "Tire Rear-Left",   ("tyreStatusDriverRear",)),
    ("rear_right",  "Tire Rear-Right",  ("tyreStatusPassengerRear",)),
)

# Long-term statistics: measurement for live values, total_increasing for odo.
# Anything not listed here records no statistics at all, so a sensor that holds
# a number belongs in one of these sets. The enum-valued ones (engine_state,
# park_brake, charger_connected) correctly have neither.
_MEASUREMENT_KEYS = {
    "battery", "range", "interior_temp", "exterior_temp", "speed", "cabin_humidity",
    # Altitude is a measurement, not a total: it rises and falls with the road,
    # and total_increasing would read every descent as a counter rollover.
    "altitude",
    "12v_battery", "12v_voltage", "avg_consumption", "avg_speed",
    "tire_pressure_fl", "tire_pressure_fr", "tire_pressure_rl", "tire_pressure_rr",
    "tire_temp_fl", "tire_temp_fr", "tire_temp_rl", "tire_temp_rr",
    "time_to_full_min",
    # Both count DOWN towards the next service, so they are measurements -
    # total_increasing would read every service reset as a counter rollover.
    "days_to_service", "distance_to_service",
    # Resettable by the driver. Measurement rather than a total: without a
    # last_reset HA would fold the reset into the sum as a negative delta, and
    # total_mileage below already provides the cumulative distance statistic.
    "trip_meter", "trip_meter_2", "discharge_current", "discharge_voltage",
    # Hybrid-only. Fuel level and both consumption averages are instantaneous
    # readings; the engine ones are state, not counters.
    "fuel_level", "fuel_level_pct", "fuel_consumption", "fuel_consumption_trip",
    "power_consumption_trip", "engine_coolant_temp", "engine_speed",
    "engine_oil_health",
    # Counts DOWN to the next service, like days_to_service above.
    "engine_hours_to_service",
}
_TOTAL_INCREASING_KEYS = {"total_mileage", "mileage_on_fuel", "mileage_on_battery"}

# Shorthand for nested status branches
_BASIC  = ("vehicleStatus", "basicVehicleStatus")
_ADD    = ("vehicleStatus", "additionalVehicleStatus")
_MAINT  = (*_ADD, "maintenanceStatus")
_EV     = (*_ADD, "electricVehicleStatus")
_CLIM   = (*_ADD, "climateStatus")
_SAFE   = (*_ADD, "drivingSafetyStatus")
_RUN    = (*_ADD, "runningStatus")
_POLL   = (*_ADD, "pollutionStatus")   # cabin air: humidity, PM2.5
_FUELS  = (*_ADD, "fuelStatus")
_DRIVE  = (*_ADD, "drivingBehaviourStatus")

# Value mappers for sensors that should display a readable label instead
# of the raw numeric/string code from the API.
_CHARGER_CONNECTION_MAP = {
    "0": "Disconnected", 0: "Disconnected",
    "1": "Plugged in",   1: "Plugged in",
    "2": "Plugged in",   2: "Plugged in",
    "3": "Charging",     3: "Charging",
}

# Derived from the map above rather than restated: the codes that mean the car
# is actually taking charge. _charge_leg gates on this, so a label change here
# cannot leave the power sensor believing something different.
_CHARGING_CODES = frozenset(
    code for code, label in _CHARGER_CONNECTION_MAP.items() if label == "Charging"
)

# Two encodings, because real cars use the second one and nothing here knew it.
#
# 0/1 came with the original field mapping and no car has been seen reporting
# either, so they stay rather than being removed on an absence.
#
# 3/9 are measured (#41): an owner watched the brake and read 3 engaged, 9
# released. 3 is corroborated by a second EX5 whose diagnostics were attached
# to #20 - parked, `engineStatus: engine_off`, `electricParkBrakeStatus: "3"`,
# which is the state a parked car is in.
#
# An unmapped code deliberately falls through to the raw value (see _coerce),
# so a car using a third encoding shows a number somebody can report rather
# than a label invented for it. That is also why this stays a sensor and not a
# binary sensor: with two codes known out of an unknown set, "not engaged"
# cannot honestly mean released - the same trap #13 fell into by reading
# parkComfortState as a flag.
_PARK_BRAKE_MAP = {
    "0": "Released", 0: "Released",
    "1": "Engaged",  1: "Engaged",
    "9": "Released", 9: "Released",
    "3": "Engaged",  3: "Engaged",
}

_ENGINE_STATE_MAP = {
    "engine_off":     "Off",
    "engine_running": "Running",
    "running":        "Running",
    "off":            "Off",
    "1":              "Running", 1: "Running",
    "0":              "Off",     0: "Off",
}

# Icon overrides per sensor key (entries with explicit device_class get
# auto-icons from HA, but a few sensors look better with a custom icon).
_SENSOR_ICONS: dict[str, str] = {
    "time_to_full_min":  "mdi:battery-charging",
    "charger_connected": "mdi:ev-plug-type2",
    "12v_battery":       "mdi:car-battery",
    "12v_voltage":       "mdi:car-battery",
    "avg_consumption":   "mdi:lightning-bolt",
    "trip_meter":        "mdi:map-marker-distance",
    "avg_speed":         "mdi:speedometer-medium",
    "engine_state":      "mdi:engine",
    "park_brake":        "mdi:car-brake-parking",
    "tire_temp_fl":      "mdi:thermometer",
    "tire_temp_fr":      "mdi:thermometer",
    "tire_temp_rl":      "mdi:thermometer",
    "tire_temp_rr":      "mdi:thermometer",
    "tire_pressure_fl":  "mdi:car-tire-alert",
    "tire_pressure_fr":  "mdi:car-tire-alert",
    "tire_pressure_rl":  "mdi:car-tire-alert",
    "tire_pressure_rr":  "mdi:car-tire-alert",
    "days_to_service":     "mdi:calendar-clock",
    "distance_to_service": "mdi:road-variant",
    "fuel_level":        "mdi:gas-station",
    "fuel_level_pct":    "mdi:gas-station-outline",
    "fuel_consumption":  "mdi:fuel",
    "fuel_consumption_trip": "mdi:fuel",
    "fuel_range":        "mdi:map-marker-distance",
    "combined_range":    "mdi:map-marker-path",
    "mileage_on_fuel":  "mdi:road-variant",
    "mileage_on_battery": "mdi:road-variant",
    "engine_coolant_temp": "mdi:coolant-temperature",
    "engine_speed":      "mdi:engine-outline",
    "engine_oil_health": "mdi:oil",
    "engine_hours_to_service": "mdi:engine-outline",
    "power_consumption_trip": "mdi:lightning-bolt-outline",
}

# Home Assistant grew the energy_distance device class in 2025.3, and with it
# the converter that puts mi/kWh in the unit picker (#37). hacs.json still
# admits 2024.12.0, where the attribute is absent and reading it would fail
# the import and take every entity down, so ask rather than assume.
_ENERGY_DISTANCE = getattr(SensorDeviceClass, "ENERGY_DISTANCE", None)


# (key, friendly_name, dotted-path, unit, device_class, value_type, value_map?)
SENSOR_SPECS: tuple[tuple, ...] = (
    ("battery",             "Battery",              (*_EV,    "chargeLevel"),                          PERCENTAGE,                       SensorDeviceClass.BATTERY,     "float", None),
    ("range",               "Electric Range",       (*_EV,    "distanceToEmptyOnBatteryOnly"),         UnitOfLength.KILOMETERS,          SensorDeviceClass.DISTANCE,    "int",   None),
    ("total_mileage",       "Total Mileage",        (*_MAINT, "odometer"),                             UnitOfLength.KILOMETERS,          SensorDeviceClass.DISTANCE,    "float", None),
    ("interior_temp",       "Interior Temperature", (*_CLIM,  "interiorTemp"),                         UnitOfTemperature.CELSIUS,        SensorDeviceClass.TEMPERATURE, "float", None),
    # Promoted from full exposure (#43), as a plain percentage. It is one on
    # some backends only: see _humidity. Its neighbour `interiorPM25Level`
    # reads 0 on every car seen, which cannot be told apart from "not fitted",
    # so it stays a raw diagnostic until a car shows it moving.
    ("cabin_humidity",      "Cabin Humidity",       (*_POLL,  "relHumSts"),                            PERCENTAGE,                       SensorDeviceClass.HUMIDITY,    "float", None),
    ("exterior_temp",       "Exterior Temperature", (*_CLIM,  "exteriorTemp"),                         UnitOfTemperature.CELSIUS,        SensorDeviceClass.TEMPERATURE, "float", None),
    ("speed",               "Speed",                (*_BASIC, "speed"),                                UnitOfSpeed.KILOMETERS_PER_HOUR,  SensorDeviceClass.SPEED,       "float", None),
    # The car's own altitude, which until now existed only as an attribute on
    # the device tracker - and an attribute carries no unit and no state class,
    # so it could be read but never graphed or kept in long-term statistics
    # (#77). Metres, on the evidence of two cars on two continents: 1768 on a
    # Colombian EX2 and 41 on a South African E2, both plausible for where they
    # are and neither plausible in any other unit. The tracker attribute stays
    # where it is; this is the same number with somewhere to live.
    ("altitude",            "Altitude",             (*_BASIC, "position", "altitude"),                 UnitOfLength.METERS,              SensorDeviceClass.DISTANCE,    "float", None),
    ("engine_state",        "Engine State",         (*_BASIC, "engineStatus"),                         None,                             None,                          "map",   _ENGINE_STATE_MAP),
    ("park_brake",          "Park Brake",           (*_SAFE,  "electricParkBrakeStatus"),              None,                             None,                          "map",   _PARK_BRAKE_MAP),
    ("charger_connected",   "Charger Connection",   (*_EV,    "statusOfChargerConnection"),            None,                             None,                          "map",   _CHARGER_CONNECTION_MAP),
    ("time_to_full_min",    "Time To Full Charge",  (*_EV,    "timeToFullyCharged"),                   "min",                            None,                          "minutes", None),
    ("12v_battery",         "12V Battery",          (*_MAINT, "mainBatteryStatus", "chargeLevel"),     PERCENTAGE,                       None,                          "float", None),
    ("12v_voltage",         "12V Voltage",          (*_MAINT, "mainBatteryStatus", "voltage"),         UnitOfElectricPotential.VOLT,     SensorDeviceClass.VOLTAGE,     "float", None),
    ("avg_consumption",     "Average Consumption",  (*_EV,    "averPowerConsumption"),                 "kWh/100km",                      _ENERGY_DISTANCE,              "float", None),
    ("trip_meter",          "Trip Meter",           (*_RUN,   "tripMeter1"),                           UnitOfLength.KILOMETERS,          SensorDeviceClass.DISTANCE,    "float", None),
    # The second trip meter, beside the first. Same object, same units - it
    # read 167.4 against tripMeter1's own value on a real car, both plainly km.
    ("trip_meter_2",        "Trip Meter 2",         (*_RUN,   "tripMeter2"),                           UnitOfLength.KILOMETERS,          SensorDeviceClass.DISTANCE,    "float", None),
    # Vehicle-to-load. The discharge pair mirrors the charge pair exactly -
    # same object, same names with disCharge for charge - so the units carry
    # over without needing a decode. Both read 0.0 with nothing plugged in,
    # which is the honest reading rather than an absent one.
    ("discharge_current",   "Discharge Current",    (*_EV,    "disChargeIAct"),                        UnitOfElectricCurrent.AMPERE,     SensorDeviceClass.CURRENT,     "float", None),
    ("discharge_voltage",   "Discharge Voltage",    (*_EV,    "disChargeUAct"),                        UnitOfElectricPotential.VOLT,     SensorDeviceClass.VOLTAGE,     "float", None),
    ("avg_speed",           "Average Speed",        (*_RUN,   "avgSpeed"),                             UnitOfSpeed.KILOMETERS_PER_HOUR,  SensorDeviceClass.SPEED,       "float", None),
    # Tyre temperatures, from the same TPMS sensors as the pressures below.
    # Present in every payload and read by nothing until now. Worth having on
    # their own account - and worth more than that here: on a car that has
    # stood a while they are the closest thing to an ambient measurement this
    # payload contains, and unlike exteriorTemp they are not ten degrees out.
    # Same corner naming as the pressures, so a card can pair them.
    ("tire_temp_fl",        "Tire Temperature FL",  (*_MAINT, "tyreTempDriver"),                       UnitOfTemperature.CELSIUS,        SensorDeviceClass.TEMPERATURE, "float", None),
    ("tire_temp_fr",        "Tire Temperature FR",  (*_MAINT, "tyreTempPassenger"),                    UnitOfTemperature.CELSIUS,        SensorDeviceClass.TEMPERATURE, "float", None),
    ("tire_temp_rl",        "Tire Temperature RL",  (*_MAINT, "tyreTempDriverRear"),                   UnitOfTemperature.CELSIUS,        SensorDeviceClass.TEMPERATURE, "float", None),
    ("tire_temp_rr",        "Tire Temperature RR",  (*_MAINT, "tyreTempPassengerRear"),                UnitOfTemperature.CELSIUS,        SensorDeviceClass.TEMPERATURE, "float", None),
    ("tire_pressure_fl",    "Tire Pressure FL",     (*_MAINT, "tyreStatusDriver"),                     "kPa",                            SensorDeviceClass.PRESSURE,    "float", None),
    ("tire_pressure_fr",    "Tire Pressure FR",     (*_MAINT, "tyreStatusPassenger"),                  "kPa",                            SensorDeviceClass.PRESSURE,    "float", None),
    ("tire_pressure_rl",    "Tire Pressure RL",     (*_MAINT, "tyreStatusDriverRear"),                 "kPa",                            SensorDeviceClass.PRESSURE,    "float", None),
    ("tire_pressure_rr",    "Tire Pressure RR",     (*_MAINT, "tyreStatusPassengerRear"),              "kPa",                            SensorDeviceClass.PRESSURE,    "float", None),
    ("days_to_service",     "Days To Service",      (*_MAINT, "daysToService"),                        "d",                              None,                          "int",   None),
    ("distance_to_service", "Distance To Service",  (*_MAINT, "distanceToService"),                    UnitOfLength.KILOMETERS,          SensorDeviceClass.DISTANCE,    "int",   None),
    # The trip twin of avg_consumption. The server has always sent both; only
    # the lifetime one was read, which made the pair look like one reading.
    ("power_consumption_trip", "Trip Consumption",   (*_EV,    "averTraPowerConsumption"),              "kWh/100km",                      _ENERGY_DISTANCE,              "float", None),
)

# Only created for a car that burns fuel - see propulsion.py. A BEV reports none
# of these, and entities for them would sit `unavailable` forever.
#
# Mind the scale: this payload mixes three of them. `mileage_on_fuel` and
# `mileage_on_battery` arrive in units of 0.1 km, while `odometer` and
# `distanceToService` in the same response are plain km. Proof from a real
# vehicle: 630 + 332 = 962 -> 96.2 km, exactly what tripMeter1 and odometer
# report. Hence the "deci" coercion rather than "float".
HYBRID_SPECS: tuple[tuple, ...] = (
    ("fuel_level",           "Fuel Level",            (*_RUN,   "fuelLevel"),                  UnitOfVolume.LITERS,        SensorDeviceClass.VOLUME_STORAGE, "float", None),
    ("fuel_level_pct",       "Fuel Level Percent",    (*_RUN,   "fuelLevelPct"),               PERCENTAGE,                 None,                             "float", None),
    ("fuel_consumption",     "Fuel Consumption",      (*_RUN,   "aveFuelConsumption"),         "L/100km",                  None,                             "float", None),
    ("fuel_consumption_trip", "Trip Fuel Consumption", (*_RUN,  "aveTraFuelConsumption"),      "L/100km",                  None,                             "float", None),
    ("mileage_on_fuel",     "Mileage On Fuel",      (*_FUELS, "odometerOnFuelOnly"),         UnitOfLength.KILOMETERS,    SensorDeviceClass.DISTANCE,       "deci",  None),
    ("mileage_on_battery",  "Mileage On Battery",   (*_EV,    "odometerOnBatteryOnly"),      UnitOfLength.KILOMETERS,    SensorDeviceClass.DISTANCE,       "deci",  None),
    ("engine_coolant_temp",  "Engine Coolant Temperature", (*_RUN, "engineCoolantTemperature"), UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE,    "float", None),
    ("engine_speed",         "Engine Speed",          (*_DRIVE, "engineSpeed"),                REVOLUTIONS_PER_MINUTE,     None,                             "float", None),
    ("engine_oil_health",    "Engine Oil Health",     (*_MAINT, "engineOilHealthLevel"),       PERCENTAGE,                 None,                             "float", None),
    ("engine_hours_to_service", "Engine Hours To Service", (*_MAINT, "engineHrsToService"),    UnitOfTime.HOURS,           None,                             "int",   None),
)

# Sensors marked diagnostic appear in HA's collapsed "Diagnostic" section
# on the device page rather than the main entity list.
_DIAGNOSTIC_KEYS: set[str] = {
    "park_brake",
    "12v_battery", "12v_voltage",
    "avg_consumption", "trip_meter", "avg_speed",
    "tire_pressure_fl", "tire_pressure_fr",
    "tire_pressure_rl", "tire_pressure_rr",
    "days_to_service", "distance_to_service",
    # Rarely interesting on their own: engine state duplicates what the climate
    # and charging entities already show, and time-to-full is only meaningful
    # while charging.
    "engine_state", "time_to_full_min", "power_consumption_trip",
    # Hybrid: the engine internals are for troubleshooting, not the dashboard.
    # Fuel level, both fuel consumptions and the two mode odometers stay on the
    # main list - they are the half of the car that was previously invisible.
    "engine_coolant_temp", "engine_speed", "engine_oil_health",
    "engine_hours_to_service", "fuel_consumption_trip",
}




def _coerce(v: Any, kind: str, value_map: dict | None = None) -> Any:
    if v is None or v == "":
        return None
    try:
        if kind == "int":
            return int(number(v))
        if kind == "float":
            return number(v)
        if kind == "deci":
            # Tenths of a kilometre -> kilometres.
            return round(number(v) / 10.0, 1)
        if kind == "map" and value_map is not None:
            return value_map.get(v, value_map.get(str(v), v))
        if kind == "minutes":
            return _minutes_or_none(v)
    except (TypeError, ValueError):
        return None
    return v


def _humidity(raw: Any, value: float) -> float | None:
    """The cabin's relative humidity in percent, or None for no such reading.

    By all that has been posted the car measures it in half percents. The APAC
    and North American backends send percent with a decimal, and in the twelve
    readings from seven cars it is .0 or .5: "44.0", "71.5". The European one
    sends the count itself, a whole number: "108" and "130" from a Starray,
    whose model reads "58.5" in Australia, and up to "160" from an EX5 (#136).
    Read as percent, that was twice the air's, and unknown above 100.
    """
    percent = value if "." in str(raw) else value / 2
    return percent if 0 <= percent <= 100 else None


# What an EX2 Max with 10,798 km on the clock sends as its lifetime average,
# beside a range that works out near 11 kWh/100 km: by the look of it the most
# the field can say. As a measurement it made 20 km of a full battery.
_CONSUMPTION_CEILING = 199.9

# The units that turn a consumption over, as Home Assistant offers them for
# these sensors (#37). Before 2026.11 it divides by the reading to show one, and
# a 0 raises; from there on it shows such a 0 as unknown itself.
_PER_KWH = frozenset({"km/kWh", "mi/kWh"})


def _average_consumption(data: dict) -> float | None:
    """The lifetime average in kWh/100 km, or None where the car sends no
    measurement: nothing, the ceiling above, or a 0, which came from an EX5
    with 11,773 km on it."""
    kwh = _coerce(_walk(data, (*_EV, "averPowerConsumption")), "float")
    return kwh if kwh is not None and 0 < kwh < _CONSUMPTION_CEILING else None


# How many decimals a reading is worth showing, keyed by what it measures.
#
# Not cosmetic. Without it, a constant 15.38 km/kWh graphs as a spike between
# 15.379999999999999 and 15.380000000000003: the value itself is rounded, but
# Home Assistant's 5-minute statistics take a float mean, and summing N copies
# of 15.38 lands a few ulps off. The chart then auto-scales to that 1-ulp range
# and prints the full repr on the axis. Rounding harder in native_value cannot
# fix it - the noise is introduced downstream of us - but a display precision
# is applied to statistics too, so it is the only lever that works.
#
# Keyed by unit rather than per class, because precision is a property of the
# quantity, not of the entity that happens to report it - and because every
# sensor here already declares a unit, so there is nothing new to keep in sync.
_PRECISION_BY_UNIT: dict[str, int] = {
    PERCENTAGE: 0,                            # 71 % fuel, not 71.0 %
    UnitOfLength.KILOMETERS: 1,               # odometers read x.x; ranges are ints (see below)
    UnitOfTemperature.CELSIUS: 1,
    UnitOfSpeed.KILOMETERS_PER_HOUR: 0,
    UnitOfLength.METERS: 0,                   # altitude: the car sends whole metres
    UnitOfElectricPotential.VOLT: 1,          # 12 V battery health lives in the first decimal
    UnitOfElectricCurrent.AMPERE: 1,
    UnitOfPower.KILO_WATT: 2,                 # 7.68 kW - the second decimal is ~10 W, still real
    UnitOfVolume.LITERS: 1,
    REVOLUTIONS_PER_MINUTE: 0,
    UnitOfTime.HOURS: 0,
    "kWh/100km": 1,
    "L/100km": 1,
    "km/kWh": 2,
    "min": 0,
    "d": 0,
}

# Pressures are not listed above on purpose: _PRESSURE_FROM_KPA already declares
# how many decimals each pressure unit deserves, right next to its conversion
# factor. Restating them here would be a second answer to one question, and the
# copy would only cover kPa - which is exactly how the psi and bar installs
# ended up with no precision at all.
_PRECISION_BY_UNIT.update({
    _PRESSURE_UNIT_TO_HA[name]: digits
    for name, (_factor, digits) in _PRESSURE_FROM_KPA.items()
})


def _display_precision(unit: str | None, kind: str) -> int | None:
    """Decimals to display for a reading in `unit` produced by coercion `kind`.

    `kind` refines the unit because one unit can carry two precisions: an
    odometer and a remaining range are both km, but the first arrives as 96.0
    and the second as a whole number. An int coercion cannot produce a decimal,
    so showing one would invent precision the car never sent.

    Returns None for a unitless reading - the mapped string states. Giving one a
    precision would make Home Assistant demand a numeric state and raise on
    "Disconnected".
    """
    if unit is None:
        return None
    if kind == "int":
        return 0
    return _PRECISION_BY_UNIT.get(unit)


class _AutoPrecision(SensorEntity):
    """Derives display precision from the unit the entity already declares.

    Mixed into every numeric sensor here so the rule lives once. The
    alternative - `_attr_suggested_display_precision` on each class - is the
    same decision restated a dozen times, and the copies drift: the one class
    somebody forgets is the one whose graph shows float noise.

    Home Assistant looks this up through a property, so computing it costs
    nothing at construction and needs no ordering against unit assignment.
    """

    #: The same coercion kind `_coerce` takes - the spec-driven sensor sets it
    #: from its spec row, and a derived sensor declares it. "int" on a whole
    #: number keeps a km reading from being shown as "136.0 km".
    _value_kind: str = "float"

    @property
    def suggested_display_precision(self) -> int | None:
        # Home Assistant applies a suggested precision to the *display* unit:
        # the suggested unit when one is set, else the native unit. The
        # curated tire sensors report native kPa but display the setup choice,
        # so keying off the native unit would hand a psi or bar reading kPa's
        # zero decimals - "2 bar" cannot tell a flat tire from a full one.
        unit = (self.suggested_unit_of_measurement
                or self.native_unit_of_measurement)
        return _display_precision(unit, self._value_kind)


# Spec keys that only mean something on a car with a socket - see
# Verdict.charges in propulsion.py. A non-plug hybrid or a petrol car gets
# neither the tiles nor the forever-unavailable states they would carry.
_PLUG_ONLY_KEYS = frozenset({"charger_connected", "time_to_full_min"})

# The four raw fields the charge-rate resolver owns - suppressed from full
# exposure only while the resolver sensors exist to cover them.
_CHARGE_LEG_PATHS = frozenset(
    ".".join((*_EV, k))
    for k in ("chargeUAct", "chargeIAct", "dcChargeUAct", "dcChargeIAct"))


_MAX_FLATTEN_DEPTH = 12   # deeper than any real status payload nests
_MAX_LIST_ITEMS = 64      # indexed list entries kept per list


def _flatten(obj: Any, prefix: str = "", depth: int = 0) -> dict[str, Any]:
    """Flatten a nested status dict into {dotted.path: scalar}. Lists are
    indexed. Only scalar leaves (str/int/float/bool) are kept.

    Bounded on purpose: the payload is server JSON, and a few KB of nesting is
    enough to blow CPython's recursion limit. Since this runs during platform
    setup, an unbounded recurse would take every sensor down with it."""
    out: dict[str, Any] = {}
    if depth > _MAX_FLATTEN_DEPTH:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            out.update(_flatten(v, key, depth + 1))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj[:_MAX_LIST_ITEMS]):
            out.update(_flatten(v, f"{prefix}.{i}", depth + 1))
    else:
        if obj is not None and obj != "":
            out[prefix] = obj
    return out


_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _prettify(path: str) -> str:
    """Human label from a dotted path: use the last 1-2 segments, spaced."""
    segments = [p for p in path.split(".") if not p.isdigit()]
    tail = segments[-1] if segments else path
    # camelCase / snake_case -> spaced Title-ish, keep it readable but raw.
    spaced = _CAMEL_BOUNDARY.sub(" ", tail).replace("_", " ")
    return spaced[:1].upper() + spaced[1:]


# A value the cloud sends in place of a reading, on a car whose catalogue
# declares the E2's charging scheme (#129). There `daysToService` is a constant
# 1 beside `serviceWarningStatus` 0 (#130), while one owner's car showed about
# 220 days at the time. In #72, another E2's diagnostics held 1 for 46 days
# while its odometer went from 532 to 3,883 km and `distanceToService` counted
# down with it. An EX2 Max's file read 1 as well. So on these cars a 1 reads
# unknown, and a real 1 is hidden only for as long as it lasts.
_E2_PLACEHOLDERS: dict[str, Any] = {"days_to_service": 1}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add_entities: AddEntitiesCallback) -> None:
    bundle = hass.data[DOMAIN][entry.entry_id]
    coordinator = bundle["coordinator"]
    vin = bundle["vin"]
    device_name = bundle.get("device_name") or f"Geely ({vin})"
    pressure_unit = (entry.options.get(CONF_PRESSURE_UNIT)
                     or entry.data.get(CONF_PRESSURE_UNIT, DEFAULT_PRESSURE_UNIT))
    # Optional, and unset for everyone who has not been asked: Range At Full
    # Charge falls back to extrapolating the car's own estimate without it.
    try:
        battery_kwh = float(entry.options.get(CONF_BATTERY_KWH)
                            or entry.data.get(CONF_BATTERY_KWH) or 0.0)
    except (TypeError, ValueError):
        battery_kwh = 0.0

    # Opt-in, and 0 for everyone who has not measured their own car. Applied to
    # one entity only - see CONF_EXTERIOR_TEMP_OFFSET for why it is not shipped
    # as a constant.
    try:
        ext_offset = float(entry.options.get(CONF_EXTERIOR_TEMP_OFFSET)
                           or entry.data.get(CONF_EXTERIOR_TEMP_OFFSET) or 0.0)
    except (TypeError, ValueError):
        ext_offset = 0.0

    # The verdict is decided once in __init__ so every platform agrees; a BEV
    # (or a missing verdict) takes every gate the permissive way and is
    # exactly as it was before hybrids were supported.
    verdict = bundle.get("propulsion")
    has_tank = bool(verdict and verdict.has_tank)
    charges = verdict.charges if verdict else True
    placeholders = (_E2_PLACEHOLDERS
                    if (bundle.get("capabilities") or {}).get("charging.code_3_is_plugged")
                    else {})

    # 1) Curated, nicely-named sensors. A car with no socket - a non-plug
    #    hybrid or a petrol car - skips the charging rows rather than carrying
    #    tiles that can only ever read unavailable.
    add_entities(GeelySensor(coordinator, vin, device_name, *spec,
                             pressure_unit=pressure_unit,
                             value_offset=(ext_offset if spec[0] == "exterior_temp"
                                           else 0.0),
                             placeholder=placeholders.get(spec[0]))
                 for spec in SENSOR_SPECS
                 if charges or spec[0] not in _PLUG_ONLY_KEYS)

    # A car that burns fuel gets the other half of itself.
    if has_tank:
        add_entities(GeelySensor(coordinator, vin, device_name, *spec,
                                 pressure_unit=pressure_unit) for spec in HYBRID_SPECS)

    # Computed / meta sensors (our own additions).
    add_entities([
        GeelyEfficiencySensor(coordinator, vin, device_name),
        GeelyLastUpdatedSensor(coordinator, vin, device_name),
        GeelyFullRangeSensor(coordinator, vin, device_name, battery_kwh, has_tank),
        GeelyCarReportedAtSensor(coordinator, vin, device_name),
        GeelyLastTripSensor(coordinator, vin, device_name),
        GeelyTripInProgressSensor(coordinator, vin, device_name),
        # Charging: the car sends volts and amps but never their product, so
        # "how fast is it charging" has no entity without these. Gated with
        # the other charging entities - a car with a socket but no charge
        # telemetry still gets them and reports unknown rather than a wrong
        # zero, but a car with no socket gets none.
        *((GeelyChargeCompleteSensor(coordinator, vin, device_name),
           GeelyChargePowerSensor(coordinator, vin, device_name),
           GeelyChargeCurrentSensor(coordinator, vin, device_name),
           GeelyChargeVoltageSensor(coordinator, vin, device_name),
           # DC-only views of a fast charge - the current into the pack, and
           # its volts - blank on AC and idle, so a dashboard can show a fast
           # charge on its own without the AC/DC entities' idle noise.
           GeelyDCChargeCurrentSensor(coordinator, vin, device_name),
           GeelyDCChargeVoltageSensor(coordinator, vin, device_name),
           # The same DC pair, read for what it is rather than as a charge:
           # the pack's own power flow, which is what the car's dashboard
           # shows while driving. Signed, so one entity covers both
           # directions. Behind the same gate because it reads the same
           # fields - without them it could only ever be unknown.
           GeelyPackPowerSensor(coordinator, vin, device_name))
          if charges else ()),
        *(GeelyTireSensor(coordinator, vin, device_name, key, name, path,
                          pressure_unit)
          for key, name, path in _TIRE_CORNERS),
        # Derived, and only meaningful with a tank: the car reports no fuel
        # range of its own, and a combined range needs both halves.
        *((GeelyFuelRangeSensor(coordinator, vin, device_name),
           GeelyCombinedRangeSensor(coordinator, vin, device_name))
          if has_tank else ()),
    ])

    # 2) Full exposure: one diagnostic sensor for EVERY field the server
    #    returns that isn't already covered above. Off unless asked for - on an
    #    EX5 it is around 180 entities, which buries the useful ones on the
    #    device page even though they are all disabled. Turn it on under
    #    Configure if you are hunting for a field we do not expose yet.
    if not (entry.options.get(CONF_FULL_EXPOSURE)
            or entry.data.get(CONF_FULL_EXPOSURE, False)):
        return

    # Skip only the paths whose curated twin was actually created above. On a
    # BEV the hybrid rows do not exist, and on a socketless car the charging
    # rows do not - their raw fields, should the server send them anyway, must
    # stay visible here or they would be visible nowhere.
    curated: set[str] = {".".join(spec[2]) for spec in SENSOR_SPECS
                         if charges or spec[0] not in _PLUG_ONLY_KEYS}
    if has_tank:
        curated |= {".".join(spec[2]) for spec in HYBRID_SPECS}
    if charges:
        curated |= _CHARGE_LEG_PATHS
    # The poller's own verdict, not a field the server returns.
    curated.add(CHARGING_VERDICT_KEY)

    known: set[str] = set()

    def _discover_and_add() -> None:
        data = coordinator.data or {}
        flat = _flatten(data)
        new_entities = []
        for path, _val in flat.items():
            if path in known or path in curated:
                continue
            known.add(path)
            new_entities.append(GeelyRawSensor(coordinator, vin, device_name, path))
        if new_entities:
            add_entities(new_entities)

    _discover_and_add()
    entry.async_on_unload(coordinator.async_add_listener(_discover_and_add))


class GeelySensor(CoordinatorEntity, _AutoPrecision):
    _attr_has_entity_name = True
    # An age is new at every poll, and each new set of attributes a row of its
    # own in the database. When the car reported is Car Reported At's history.
    _unrecorded_attributes = frozenset({"car_reported_at", "age_minutes"})

    def __init__(self, coordinator, vin: str, device_name: str,
                 key: str, friendly_name: str, path: tuple[str, ...],
                 unit: str | None, device_class: SensorDeviceClass | None,
                 kind: str, value_map: dict | None = None,
                 pressure_unit: str = DEFAULT_PRESSURE_UNIT,
                 value_offset: float = 0.0,
                 placeholder: Any = None) -> None:
        super().__init__(coordinator)
        self._key = key
        self._path = path
        self._value_kind = kind
        self._value_map = value_map
        self._pressure_unit = pressure_unit
        self._value_offset = value_offset
        self._placeholder = placeholder
        self._attr_unique_id = f"geely_{vin}_{key}"
        self._attr_name = friendly_name
        # Tire pressures: report the raw kPa the car sends and let Home
        # Assistant convert. Setting the chosen unit as the NATIVE unit does
        # not work - for a device class Home Assistant knows how to convert,
        # it picks the display unit from suggested_unit_of_measurement and
        # falls back to the unit system's preference, so a metric install
        # re-converted our psi figure straight back to kPa.
        if key in _TIRE_KEYS:
            unit = UnitOfPressure.KPA
            self._attr_suggested_unit_of_measurement = _PRESSURE_UNIT_TO_HA.get(
                pressure_unit, UnitOfPressure.KPA
            )
        if unit is not None:
            self._attr_native_unit_of_measurement = unit
        if device_class is not None:
            self._attr_device_class = device_class
        if key in _MEASUREMENT_KEYS:
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif key in _TOTAL_INCREASING_KEYS:
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        icon = _SENSOR_ICONS.get(key)
        if icon:
            self._attr_icon = icon
        if key in _DIAGNOSTIC_KEYS:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        if key == "engine_state":
            # Geely EM says engine-off and engine-running, which the map does
            # not hold. They stay the state, since an automation may compare
            # with them; the translations show them as words.
            self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)},
            manufacturer="Geely",
            name=device_name,
        )

    @property
    def extra_state_attributes(self):
        """How old this reading is, on the two entities people check by hand.

        A parked Geely stops reporting and the cloud keeps serving its last
        snapshot, so a temperature can be hours stale while the entity looks
        live - an owner graphed both readings sitting flat for fourteen hours
        against two real sensors (#24). Every field in the payload ages together,
        but these are the two anyone compares against a thermometer, so the age
        belongs where they will see it.
        """
        if self._key not in ("interior_temp", "exterior_temp"):
            return None
        at = _reported_at(self.coordinator.data or {})
        if at is None:
            return None
        age = (_dt_util.utcnow() - at).total_seconds() / 60.0
        return {"car_reported_at": at.isoformat(),
                "age_minutes": round(max(age, 0.0), 1)}

    @property
    def native_value(self) -> Any:
        v = _walk(self.coordinator.data or {}, self._path)
        val = _coerce(v, self._value_kind, self._value_map)
        # A stand-in this car's cloud sends instead of a reading - see
        # _E2_PLACEHOLDERS.
        if (self._placeholder is not None and type(val) is type(self._placeholder)
                and val == self._placeholder):
            return None
        if self._key == "cabin_humidity" and isinstance(val, float):
            return _humidity(v, val)
        if self._key == "avg_consumption":
            return _average_consumption(self.coordinator.data or {})
        # A trip's 0 is real - a hybrid on fuel, a trip that has just begun -
        # and shown as such, except in a unit it cannot be put in.
        if self._key == "power_consumption_trip" and isinstance(val, float) and (
                val >= _CONSUMPTION_CEILING
                or (val == 0 and self.unit_of_measurement in _PER_KWH)):
            return None
        # The car publishes exteriorTempValidity beside the reading, and a
        # false flag means the number is whatever was last in that slot - 130
        # on a car sitting in 25-28 °C air (#24). Gated before the offset
        # below, because an offset applied to a disowned number only produces
        # a wrong reading that looks deliberate.
        if self._key == "exterior_temp" and exterior_temp_is_stale(
                _walk(self.coordinator.data or {}, _CLIM)):
            return None
        # Tire pressure stays in its native kPa here; Home Assistant converts
        # it to the unit chosen at setup. Converting it ourselves as well
        # would apply the factor twice.
        #
        # value_offset is a spare part, and nothing passes one today. It was
        # built for a per-series exterior-temperature correction that was
        # retracted hours later, when a second car of the same platform read
        # the field ten degrees LOW parked and ten HIGH after a drive (#11).
        # Tested rather than deleted, so the next real calibration has a
        # working lever instead of an untried one.
        if self._value_offset and isinstance(val, (int, float)):
            val = round(val + self._value_offset, 1)
        if self._key == "speed":
            # `speed` is published alongside `speedValidity`; when the flag is
            # false the value is whatever the car last put there, so a stale
            # non-zero reading would be shown as real motion. Treat it as
            # unknown instead, the same convention `steerWhlHeatingSts` = 0
            # uses for an unhelpful value. A trim that never reports the flag
            # is unaffected - only an explicit falsy value gates the sensor.
            if speed_is_stale(_walk(self.coordinator.data or {}, _BASIC)):
                return None
        if self._key == "charger_connected" and val == "Plugged in"                and _is_charging(self.coordinator.data or {}):
            # DC fast charge holds the raw field at 1 for the whole session
            # (#10), and a label that says "Plugged in" during a 90 kW charge
            # is technically true and practically wrong.
            return "Charging"
        if self._key == "charger_connected" and val == "Charging"                and not _is_charging(self.coordinator.data or {}):
            # The other way round on a 1.0-scheme car: an E2 reports 3 with
            # the cable in and nothing flowing, and the cards lit "charging"
            # on a full battery all night (#72). The composite has the
            # catalogue's word on that; on every other car 3 is charging and
            # this branch is never reached.
            return "Plugged in"
        return val


class GeelyRawSensor(CoordinatorEntity, SensorEntity):
    """Auto-generated diagnostic sensor for a single raw status field.

    Created dynamically for every field the server returns that isn't already
    exposed by a curated sensor, so nothing is hidden. Numeric-looking values
    are shown as numbers; everything else as text.
    """

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False  # available but off by default

    def __init__(self, coordinator, vin: str, device_name: str, path: str) -> None:
        super().__init__(coordinator)
        self._path = path
        self._attr_unique_id = f"geely_{vin}_raw_{path}"
        self._attr_name = _prettify(path)
        self._attr_icon = "mdi:information-outline"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)},
            manufacturer="Geely",
            name=device_name,
        )

    @property
    def native_value(self) -> Any:
        cur: Any = self.coordinator.data or {}
        for seg in self._path.split("."):
            if isinstance(cur, list):
                try:
                    cur = cur[int(seg)]
                except (ValueError, IndexError):
                    return None
            elif isinstance(cur, dict):
                cur = cur.get(seg)
            else:
                return None
            if cur is None:
                return None
        # Coerce numeric strings to numbers for nicer history graphs.
        if isinstance(cur, str):
            s = cur.strip()
            try:
                return int(s)
            except ValueError:
                try:
                    return float(s)
                except ValueError:
                    return cur[:255]
        if isinstance(cur, (int, float, bool)):
            return cur
        return str(cur)[:255]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"field_path": self._path}


# ---------------------------------------------------------------------------
# Computed / meta sensors (our own additions - not raw server fields)
# ---------------------------------------------------------------------------


class GeelyEfficiencySensor(CoordinatorEntity, _AutoPrecision):
    """Driving efficiency in km per kWh, derived from average consumption
    (server reports kWh/100km)."""

    _attr_has_entity_name = True
    _attr_device_class = _ENERGY_DISTANCE
    _attr_native_unit_of_measurement = "km/kWh"
    _attr_icon = "mdi:leaf"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_efficiency"
        self._attr_name = "Efficiency"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        kwh = _average_consumption(self.coordinator.data or {})
        return None if kwh is None else round(100.0 / kwh, 2)


class GeelyLastUpdatedSensor(CoordinatorEntity, SensorEntity):
    """When a status read last succeeded - HA shows it as a relative age."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:clock-check-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._ts = None
        self._attr_unique_id = f"geely_{vin}_last_updated"
        self._attr_name = "Last Updated"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    def _stamp(self) -> None:
        # A normal coordinator return can be the failure-grace snapshot.
        # Only the status GET records successful contact, never a listener.
        if hasattr(self.coordinator, "geely_last_successful_contact"):
            self._ts = self.coordinator.geely_last_successful_contact
        elif self.coordinator.last_update_success:
            self._ts = _dt_util.utcnow()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._stamp()

    def _handle_coordinator_update(self) -> None:
        self._stamp()
        super()._handle_coordinator_update()

    @property
    def native_value(self):
        return self._ts


class GeelyCarReportedAtSensor(CoordinatorEntity, SensorEntity):
    """When the CAR last reported, as opposed to when we last asked.

    `Last Updated` above is our own clock: it advances on every successful status
    read, including reads that bring back a snapshot the car has not refreshed. The
    difference matters more than it sounds, and #24 is why it exists.

    An owner graphed their EX5's exterior and interior temperatures against two
    real sensors over 24 hours. Both Geely lines sat perfectly flat - the outside
    one at 35 C - from midnight until 14:00, while the real air went from 13 down
    to 9 and back up to 19. They moved only when the car was shifted a couple of
    metres. A parked Geely stops reporting, the cloud keeps serving the last
    snapshot, and a poll every thirty seconds republishes it - which the recorder
    draws as a confident flat line and any owner reads as a live measurement.

    `vehicleStatus.updateTime` is the car's own stamp on that snapshot, in epoch
    milliseconds, and nothing read it until now. When it stops advancing, every
    value in the payload is history.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:car-clock"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_car_reported_at"
        self._attr_name = "Car Reported At"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        return _reported_at(self.coordinator.data or {})


def _reported_at(data: dict):
    """The car's own snapshot time, or None if it did not send one."""
    try:
        ms = number(_walk(data, ("vehicleStatus", "updateTime")))
        # Epoch milliseconds. A zero or a negative is a placeholder, not a moment.
        return _dt_util.utc_from_timestamp(ms / 1000.0) if ms > 0 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


class GeelyChargeCompleteSensor(CoordinatorEntity, SensorEntity):
    """When charging is expected to finish, as a timestamp.

    The server reports minutes remaining, which the UI renders as a bare
    number; a timestamp reads as "in 2 hours" and can drive a notification.
    Unknown while the car is not drawing current."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:battery-clock"

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_charge_complete"
        self._attr_name = "Charge Complete"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        if not _is_charging(self.coordinator.data or {}):
            # The composite, not the raw field: during the #10 DC session the
            # raw field never said charging while timeToFullyCharged counted
            # 60 down to 16 - a real ETA this sensor was hiding.
            return None
        minutes = _minutes_or_none(_walk(self.coordinator.data or {}, (*_EV, "timeToFullyCharged")))
        if minutes is None:
            return None
        # Rounded to the minute so a stable estimate does not rewrite itself
        # every poll with a few seconds of drift.
        done = _dt_util.utcnow() + timedelta(minutes=minutes)
        return done.replace(second=0, microsecond=0)


# The range the car gives for a full battery stands in the field named for
# 20 %, and its range at 20 % in the one named for 100. On eight cars, five EX5s
# and three EX2s on Geely EM, at 50 to 100 % of charge, the first is the range
# left divided by the charge, to about two kilometres, and the second a fifth of
# it. The larger of the two is read, so a server that puts the names right
# changes nothing here, and only beside a much smaller one, since a stand-in for
# "no reading" is the same in both. A Starray sends 0 in both; an EX2 on the
# original platform sends neither.
_FULL_RANGE_FIELDS = ("distanceToEmptyOnBattery20Soc",
                      "distanceToEmptyOnBattery100Soc")

# The part of its charge a plug-in hybrid keeps for driving as a hybrid, in
# percent: its electric range counts down to there, not to an empty battery.
# Three Starray EM-i sent eight electric ranges between 36 and 100 % of charge,
# and each is 83 km x (charge - 25) / 75, to a kilometre. No other hybrid has
# been seen; one that keeps less would read too high at a low charge.
_HYBRID_RESERVE = 25.0
# Below this, the percent or the kilometre lost to rounding moves the answer by
# more than about 5 km of the 83.
_HYBRID_MIN_CHARGE = 40.0


class GeelyFullRangeSensor(CoordinatorEntity, _AutoPrecision):
    """Range the car would show on a full battery, at the current efficiency.

    Remaining range on its own says nothing about whether the pack is ageing or
    the weather is costing you; at 100% it is comparable week to week. On a car
    that sends no such figure it is worked out from the range left, and unknown
    below 10% charge (40% on a hybrid), where rounding moves it too far."""

    _value_kind = "int"
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:map-marker-path"

    def __init__(self, coordinator, vin: str, device_name: str,
                 capacity_kwh: float = 0.0, hybrid: bool = False) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_full_range"
        self._attr_name = "Range At Full Charge"
        self._capacity_kwh = capacity_kwh or 0.0
        self._hybrid = hybrid
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    def _projected(self) -> float | None:
        """The car's own estimate at 100%: the figure it sends for a full
        battery, or its remaining range scaled up.

        Inherits whatever the car assumed about the driving to come, which on an
        EX5 lands near the WLTP figure - one owner's card read 426 km while the
        same card showed their lifetime consumption at 22.7 kWh/100 km, which on a
        60.22 kWh pack is 265 km. Both numbers are real; they answer different
        questions, and this one is the optimistic answer.
        """
        data = self.coordinator.data or {}
        try:
            low, full = sorted(number(_walk(data, (*_EV, k)))
                               for k in _FULL_RANGE_FIELDS)
        except (TypeError, ValueError):
            low = full = 0.0
        if 0 < low < full / 3:
            return full
        try:
            charge = number(_walk(data, (*_EV, "chargeLevel")))
            rng = number(_walk(data, (*_EV, "distanceToEmptyOnBatteryOnly")))
        except (TypeError, ValueError):
            return None
        reserve, least = ((_HYBRID_RESERVE, _HYBRID_MIN_CHARGE) if self._hybrid
                          else (0.0, 10.0))
        if charge < least or rng <= 0:
            return None
        return rng * (100.0 - reserve) / (charge - reserve)

    def _measured(self) -> float | None:
        """Pack size x the car's own measured efficiency.

        Grounded in how this car has actually been driven rather than in what it
        hopes for, but it needs the pack size, which no payload carries and which
        cannot be guessed: the EX5 ships 49.52, 60.22 and 68.39 kWh, and the
        rated range then moves again with the trim's wheels and weight. So it is
        configured, and unset means this method is simply unavailable.

        Unavailable on a hybrid too, whatever is configured: its average counts
        the kilometres driven on fuel as well. A Starray's 12.6 kWh/100 km made
        146 km of its 18.4 kWh, beside the 83 km its own estimate gave at 100%.
        """
        if not self._capacity_kwh or self._hybrid:
            return None
        kwh = _average_consumption(self.coordinator.data or {})
        return None if kwh is None else self._capacity_kwh * 100.0 / kwh

    @property
    def native_value(self):
        measured = self._measured()
        value = measured if measured is not None else self._projected()
        return None if value is None else round(value)

    @property
    def extra_state_attributes(self):
        """Both answers, and which one the state is.

        Not decoration: the two can differ by 60% on the same car, and an owner
        comparing this entity against the dashboard deserves to see why rather
        than concluding the integration is broken.
        """
        measured = self._measured()
        projected = self._projected()
        return {
            "method": "measured consumption" if measured is not None
                      else "car estimate scaled to 100%",
            "at_measured_consumption_km": None if measured is None else round(measured),
            "car_estimate_scaled_km": None if projected is None else round(projected),
            "battery_capacity_kwh": self._capacity_kwh or None,
        }


def _fuel_range_km(data: dict) -> float | None:
    """Kilometres left on the fuel in the tank.

    Reported by the car when this trim reports one: the Starray's diagnostics
    (#11) show `basicVehicleStatus.distanceToEmpty` = 157 at the very moment
    its cluster's fuel-pump readout said 157 km - while the projection below
    said 448, because a plug-in hybrid's lifetime L/100km average is
    mostly-electric driving and triples the truth.

    Projected otherwise (litres over the lifetime average), because the EX5
    carries no such field anywhere. None when both paths are missing. A
    *reported* empty tank is different from a missing one: zero litres at a
    known consumption is a true 0 km through the projection, and hiding it
    would blank Combined Range exactly when the driver is running on the last
    of both. A reported *range* of zero with litres still in the tank is the
    opposite - a placeholder, not a measurement - so it falls through.
    """
    for path in ((*_BASIC, "distanceToEmpty"),
                 (*_RUN, "distanceToEmptyOnFuel"),
                 (*_RUN, "distanceToEmptyOnFuelOnly"),
                 (*_EV, "distanceToEmptyOnFuel")):
        try:
            reported = number(_walk(data, path))
        except (TypeError, ValueError):
            continue
        if reported > 0:
            return reported
    try:
        litres = number(_walk(data, (*_RUN, "fuelLevel")))
        per_100 = number(_walk(data, (*_RUN, "aveFuelConsumption")))
    except (TypeError, ValueError):
        return None
    if litres < 0 or per_100 <= 0:
        return None
    return litres / per_100 * 100.0


class GeelyFuelRangeSensor(CoordinatorEntity, _AutoPrecision):
    """How far the fuel in the tank goes, since the car will not say."""

    _value_kind = "int"
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:map-marker-distance"

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_fuel_range"
        self._attr_name = "Fuel Range"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        km = _fuel_range_km(self.coordinator.data or {})
        return None if km is None else round(km)


class GeelyCombinedRangeSensor(CoordinatorEntity, _AutoPrecision):
    """Total distance available on both energy sources.

    Not a restatement of the electric and fuel ranges sitting beside it: it is
    the number that answers "can I get there", and on a hybrid neither half
    answers that alone. Unknown unless both halves are known, because a total
    that silently omits one is worse than no total."""

    _value_kind = "int"
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:map-marker-path"

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_combined_range"
        self._attr_name = "Combined Range"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        data = self.coordinator.data or {}
        fuel = _fuel_range_km(data)
        if fuel is None:
            return None
        try:
            electric = number(_walk(data, (*_EV, "distanceToEmptyOnBatteryOnly")))
        except (TypeError, ValueError):
            return None
        if electric < 0:
            return None
        return round(fuel + electric)


# The poller's verdict on charging, written into every snapshot it hands out
# (see __init__._async_update). Entities take only the coordinator, so what
# the catalogue says about this car's codes reaches them through the data;
# _is_charging reads the verdict where there is one and falls back to the
# fields, so a plain payload still answers.
CHARGING_VERDICT_KEY = "_charging"


def _is_charging(data: dict) -> bool:
    """Whether the car is actually charging: the poller's verdict when the
    snapshot carries one, else the fields alone (charging_from_fields)."""
    verdict = data.get(CHARGING_VERDICT_KEY) if isinstance(data, dict) else None
    if isinstance(verdict, bool):
        return verdict
    return charging_from_fields(data)


def charging_from_fields(data: dict, *, code_3_is_plugged: bool = False) -> bool:
    """Whether the car is actually charging, from either signal it gives.

    `statusOfChargerConnection == 3` is the official word, and AC sessions do
    say it. DC fast charge is another story: a 41-minute ~92 kW session on an
    AU-market EX5 (#10) held the field at 1 - "Plugged in" - from plug to
    unplug. The truthful DC signals in that log are the DC contactor
    (`dcDcConnectStatus` 3 for exactly the connected window) and the *sign* of
    the pack current: about -200 A flowing in while charging, +52 A while
    driving, 0.5 A idle. Requiring the contactor AND a clearly negative
    current keeps driving and plugged-idle out - the contactor alone would
    misfire if it ever glitched during a drive, and the current alone could
    catch regen.

    `code_3_is_plugged` is the catalogue's word on a 1.0-scheme car (an E2,
    capabilities.py): there 3 means the cable is in, and whether a charge is
    running is `isCharging`, or a `timeToFullyCharged` still counting. Ten
    files from one E2 (#72): idle on 100 %, idle on 58 % under a schedule,
    charging on 59 % - 3 in all of them, `isCharging` false/false/true and
    the minutes 0/0/155. An explicit false with no minutes left is not
    charging; a payload that says neither keeps the code's word, as every
    other car does. Not applied elsewhere: on a token-served Geely EM car
    `isCharging` read false through a real charge (#88).
    """
    if _walk(data, (*_EV, "statusOfChargerConnection")) in _CHARGING_CODES:
        if not code_3_is_plugged or _a_1_0_car_says_charging(data):
            return True
    if str(_walk(data, (*_EV, "dcDcConnectStatus"))) == "3":
        try:
            return number(_walk(data, (*_EV, "dcChargeIAct"))) < -0.5
        except (TypeError, ValueError):
            pass
    return False


def _pack_pair(data: dict) -> tuple[float, float] | None:
    """The volts and amps of the traction pack, the amps positive out of it.

    An EX2 on Geely EM sends no `dcChargeUAct`: its pack's voltage comes as
    `dcChargePileUAct`. In the middle of an AC charge one read 404.25 V at
    -15.9 A beside 227.5 V at 30.0 A from the wall, and 397.5 V at -16.1 A
    beside 30.3 A (#88): 94 and 93 % of what came in. A drive read 394.75 V
    at 54.9 A (#79), and a parked car 399.0 V at 0.
    """
    volts = _walk(data, (*_EV, "dcChargeUAct"))
    if volts in (None, ""):
        volts = _walk(data, (*_EV, "dcChargePileUAct"))
    try:
        return number(volts), number(_walk(data, (*_EV, "dcChargeIAct")))
    except (TypeError, ValueError):
        return None


def _a_1_0_car_says_charging(data: dict) -> bool:
    """On a 1.0-scheme car with the cable in: `isCharging`, or minutes still
    counting, say a charge is running; an explicit false says it is not; a
    payload with neither field leaves the connection code its word."""
    flag = str(_walk(data, (*_EV, "isCharging"))).strip().lower()
    # minutes_or_none, not a bare float: 2047 is the car's "no estimate".
    minutes = _minutes_or_none(_walk(data, (*_EV, "timeToFullyCharged")))
    if flag == "true" or minutes is not None:
        return True
    return flag != "false"


def _charge_leg(data: dict) -> tuple[float, float, bool] | None:
    """The volts and amps of whichever charge leg is actually delivering power,
    and whether that leg is the AC one - which decides the phase count below.

    The car reports two independent pairs - AC (`chargeUAct` / `chargeIAct`) and
    DC (`dcChargeUAct` / `dcChargeIAct`) - and never says which one is in use.
    Worse, the DC pair is the pack, so it reads whether or not a charger is
    attached, and no rule over the electrical readings alone survives contact
    with real data:

    * Voltage cannot decide: `dcChargeUAct` reports the pack voltage - 349 V on
      the test car - while parked and unplugged, so the DC leg would always win.
    * Current cannot either. Measured on a plugged-in, not-charging car, the AC
      leg reads 0.2 A at 0.0 V: a sense current with no voltage behind it.
    * Nor can the larger product. Measured while *driving*, the DC pair reports
      pack voltage against traction current with a positive sign - 338.2 V at
      52.4 A - so the product rule published 17.7 kW of "charging" on a car
      running on a 233 V 8 A lead, and put that in long-term statistics.

    Nor, it turned out, can the larger product be trusted even once the car
    says it is charging: one EX5 reports `dcChargeUAct` climbing through 1575,
    1580, 1586 while AC charging, and 1586 x 16.1 beats an honest 236.7 x 28.4
    every time (#17). Picking the leg by apparent power published 25.5 kW on a
    6.7 kW wallbox.

    So the gate comes first - not charging reads 0 kW, because a gap in a power
    graph is indistinguishable from a failed poll - and the leg is then chosen
    by the DC contactor rather than by comparing the two pairs. See the rule
    below. None when the fields are absent, or read what no charge can.

    One resolver for all three charge sensors: split across them, power could
    report the DC leg while current reported the AC one.
    """
    def pair(u_key: str, i_key: str) -> tuple[float, float] | None:
        try:
            return (number(_walk(data, (*_EV, u_key))),
                    number(_walk(data, (*_EV, i_key))))
        except (TypeError, ValueError):
            return None

    ac = pair("chargeUAct", "chargeIAct")
    dc = _pack_pair(data)
    if ac is None and dc is None:
        return None
    if not _is_charging(data):
        return (0.0, 0.0, True)
    # The car does say which leg is live after all: the DC contactor.
    # Raw payloads from real sessions on two cars settle the election rule:
    #
    #   DC fast charge (#10):  dcDcConnectStatus 3, dcChargeIAct ~ -200 A
    #   AC wallbox     (#17):  dcDcConnectStatus 0, chargeUAct 236.7 V at
    #                          28.4 A (honest, matches the 6.7 kW wallbox)
    #                          while dcChargeUAct reads a nonsense 1586.
    #
    # Comparing apparent power - the previous rule - let that nonsense 1586
    # win the election during AC sessions. The contactor decides instead,
    # with plausibility walls as backstops: no AC supply exceeds ~500 V or
    # ~150 A, and a negative AC current is V2L discharge, not charging. The
    # DC pair keeps its either-sign rule (charging current flows INTO the
    # pack, about -200 A in the #10 log) and reports magnitudes - within the
    # same voltage window Pack Power uses, because the 1586 V one car sends
    # would otherwise reach these entities by the other branch (#22).
    dc_ok = (dc is not None and abs(dc[1]) > 0
             and _PACK_VOLTS_MIN <= dc[0] <= _PACK_VOLTS_MAX)
    ac_fits = ac is not None and 0 <= ac[0] <= 500 and 0 <= ac[1] <= 150
    ac_ok = ac_fits and ac[0] > 0 and ac[1] > 0
    contactor = _walk(data, (*_EV, "dcDcConnectStatus"))
    if str(contactor) == "3":
        if dc_ok:
            return (dc[0], abs(dc[1]), False)
        if ac_ok:
            return (*ac, True)
        # Contactor closed but neither pair is usable. Returning the raw pair
        # here used to publish exactly what the walls above exist to refuse -
        # 1586 V as Charge Voltage, with a negative current behind it - while
        # Pack Power rejected the same two numbers. Three entities disagreeing
        # about one payload is worse than a gap.
        return None
    # Contactor open or absent: an AC session when the AC pair is plausible.
    if ac_ok:
        return (*ac, True)
    fast = dc_ok and dc[0] * dc[1] < -1000 * _WALL_KW_MAX
    if contactor not in (None, "") and not fast:
        # Reported, and not closed: a charge from the wall, whose own pair has
        # not come up yet. The pack's never stops reading, and passed for a
        # fast charge until the next report: the first readings of an EX5's
        # charge could be the battery's, marked DC. Nothing is measured at the
        # port yet, which is 0 kW; the amps behind 0 V are the sense current
        # again. A pack that takes in more than a wall gives is fast charged,
        # whatever the contactor reads.
        return (ac[0], ac[1] if ac[0] else 0.0, True) if ac_fits else None
    # The DC pair stays as fallback for trims that fast-charge without
    # reporting the contactor at all.
    if dc_ok:
        return (dc[0], abs(dc[1]), False)
    return None


# The most a charger on the wall gives, in kW: three phases of 32 A.
_WALL_KW_MAX = 22.0


def _dc_leg(data: dict) -> tuple[float, float, bool] | None:
    """The elected leg, but only while a real DC (fast-charge) session is
    delivering power - None the rest of the time.

    Reuses the leg election above rather than re-deriving it: the DC-specific
    sensors then light up on exactly the sessions Charging Power calls DC, and
    stay `None` the rest of the time - which matters because the DC fields are
    the pack's, and read on a car that is parked or driven as well.

    One resolver for both DC entities, for the same reason `_charge_leg` is one
    for all three charge sensors: split across them, the current could report a
    session the voltage called idle.
    """
    leg = _charge_leg(data or {})
    return leg if leg is not None and not leg[2] else None


# Where a single-phase supply stops and a three-phase one begins. Mains are
# 100-250 V single-phase; three-phase is 380-415 V line-to-line, and 400 V is
# what an EX5 reports on one (#36).
_THREE_PHASE_VOLTS_MIN = 300.0
_ROOT_3 = 3.0 ** 0.5


def _ac_phases(volts: float) -> int:
    """How many phases an AC supply at this voltage has.

    Known blind spot, stated rather than papered over: a 208 V three-phase
    supply - a North American commercial one - reads as single-phase here and
    would be reported a third low. Nobody has sent one, and a threshold low
    enough to catch it would wrongly multiply every 230 V household charge,
    which is the case that IS verified (#17: 236.7 V x 28.4 A = 6.7 kW against
    a 6.7 kW wallbox).
    """
    return 3 if volts >= _THREE_PHASE_VOLTS_MIN else 1


class GeelyChargePowerSensor(CoordinatorEntity, _AutoPrecision):
    """How fast the car is actually charging, in kW.

    Not reported by the car: it sends volts and amps and leaves the product to
    the client. Worth having as a real power entity rather than a template,
    because it is what tells you a charge is crawling at 2 kW on a shared
    circuit instead of the 7 kW you expected, and with device_class power it
    feeds the energy dashboard and long-term statistics.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:lightning-bolt"

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_charge_power"
        self._attr_name = "Charging Power"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        leg = _charge_leg(self.coordinator.data or {})
        if leg is None:
            return None
        volts, amps, is_ac = leg
        if volts <= 0 or amps <= 0:
            return 0.0
        # Volts x amps is the whole answer on one phase and short by root 3 on
        # three, because the car reports the LINE voltage against ONE phase's
        # current. Measured on an EX5 on a three-phase wallbox (#36): the car's
        # own screen read 400 V, 14 A and 9.8 kW - numbers that do not multiply
        # - while this entity published 5.72 kW from 400.2 V x 14.3 A and the
        # wallbox metered 10.12 kW at the wall. root 3 x 400.2 x 14.3 = 9.91 kW,
        # which is the car's figure and the wallbox's minus onboard losses.
        #
        # Only the AC leg. A DC session is one circuit into the pack, where the
        # product is already the power - and the fixture that proves it (400 V
        # at 125 A on a fast charger) would otherwise publish 86.6 kW.
        watts = volts * amps
        if is_ac and _ac_phases(volts) == 3:
            watts *= _ROOT_3
        return round(watts / 1000.0, 2)

    @property
    def extra_state_attributes(self):
        """Why the number is what it is - the two readings behind it, and the
        phase count, which is the part that cannot be seen from the outside."""
        leg = _charge_leg(self.coordinator.data or {})
        if leg is None:
            return None
        volts, amps, is_ac = leg
        return {"volts": round(volts, 1), "amps": round(amps, 1),
                "supply": "AC" if is_ac else "DC",
                "phases": _ac_phases(volts) if is_ac else 1}


class GeelyChargeCurrentSensor(CoordinatorEntity, _AutoPrecision):
    """Amps into the car - diagnostic, and the half that explains a slow charge."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.CURRENT
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_charge_current"
        self._attr_name = "Charge Current"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        leg = _charge_leg(self.coordinator.data or {})
        return None if leg is None else round(leg[1], 1)


class GeelyChargeVoltageSensor(CoordinatorEntity, _AutoPrecision):
    """Volts at the charge port - diagnostic, the other half of the power."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_charge_voltage"
        self._attr_name = "Charge Voltage"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        leg = _charge_leg(self.coordinator.data or {})
        return None if leg is None else round(leg[0], 1)


class GeelyDCChargeCurrentSensor(CoordinatorEntity, _AutoPrecision):
    """Amps flowing in during a DC fast charge - `dcChargeIAct`, as a magnitude.

    The AC/DC "Charge Current" entity already shows this while a DC session is
    live; this one is the DC-only view, blank on AC and idle, so a dashboard can
    show the fast-charge current on its own. Gated on the same DC verdict Charging
    Power uses, so it never publishes the stale idle value the field carries.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.CURRENT
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:current-dc"

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_dc_charge_current"
        self._attr_name = "DC Charge Current"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        # Read the magnitude off the elected leg rather than the raw field: the
        # leg is only DC when dcChargeIAct already parsed, so there is no second
        # failure mode to guard here.
        leg = _dc_leg(self.coordinator.data or {})
        return None if leg is None else round(leg[1], 1)


class GeelyDCChargeVoltageSensor(CoordinatorEntity, _AutoPrecision):
    """The volts of a DC fast charge.

    The pile's own, `dcChargePileUAct`, where the car sends a plausible one.
    Of the cars posted here only an EX2 on Geely EM does, and there the field
    reads the pack (_pack_pair). So everywhere else this had stayed blank
    through a fast charge; it goes by the elected leg there, the pack's
    volts, which are what the pile works against. Same DC gate, and the same
    plausibility window on both.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:current-dc"

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_dc_charge_voltage"
        self._attr_name = "DC Charge Voltage"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        data = self.coordinator.data or {}
        leg = _dc_leg(data)
        if leg is None:
            return None
        try:
            volts = number(_walk(data, (*_EV, "dcChargePileUAct")))
        except (TypeError, ValueError):
            volts = 0.0
        if not _PACK_VOLTS_MIN <= volts <= _PACK_VOLTS_MAX:
            volts = leg[0]
        return round(volts, 1)


# The window a real traction pack's voltage can occupy. Below is a reading
# that cannot power a car; above is not a pack voltage at all. Used to reject
# the mis-scaled dcChargeUAct one car sends during AC charging (#17, #22).
_PACK_VOLTS_MIN = 100.0
_PACK_VOLTS_MAX = 900.0


class GeelyPackPowerSensor(CoordinatorEntity, _AutoPrecision):
    """The pack's own power flow in kW, signed: positive out, negative in.

    The DC pair (`dcChargeUAct` / `dcChargeIAct`) is not a charge leg at all -
    it is the pack, and it reads whether or not a charger is attached. Measured
    on the test car: 338.2 V at +52.4 A while driving (17.7 kW leaving the pack)
    and 346.7 V at -4.4 A while charging from a 233 V lead (1.5 kW entering it,
    the 1.8 kW at the wall less the onboard charger's losses and the 12 V
    auxiliaries).

    That is the power flow the car's own dashboard shows, so it is worth an
    entity - but not the Charging Power one, which is about the wall. Keeping
    the car's sign convention rather than inverting it means there is one
    answer to "which way is positive", and it is the car's.

    Ungated: the flow is real whether or not a charger is connected, which is
    the whole point of separating it from the charge sensors.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:current-dc"

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"geely_{vin}_pack_power"
        self._attr_name = "Pack Power"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    @property
    def native_value(self):
        pack = _pack_pair(self.coordinator.data or {})
        if pack is None:
            return None
        volts, amps = pack
        # A traction pack lives between roughly 250 V (a flat 400 V-class
        # pack) and 800 V (a full 800 V-class one); the window enforced here is
        # wider on purpose - 100 to 900 - so an unfamiliar pack chemistry is
        # not called impossible on our say-so. One car reports
        # dcChargeUAct climbing through 1575, 1580, 1586 while AC charging
        # (#17), which multiplied out to a -25 kW pack flow on a 6.7 kW
        # wallbox (#22) - and this entity feeds long-term statistics, so a
        # fabricated number is worse than a gap. Unknown beats invented.
        if not _PACK_VOLTS_MIN <= volts <= _PACK_VOLTS_MAX:
            return None
        return round(volts * amps / 1000.0, 2)


class GeelyTireSensor(CoordinatorEntity, _AutoPrecision):
    """A tire pressure already converted to the unit picked at setup.

    The four "Tire Pressure FL/FR/RL/RR" sensors carry
    device_class: pressure, which means Home Assistant owns their display unit:
    it takes suggested_unit_of_measurement at first registration and the unit
    system's preference after that, so an install created before the unit was
    chosen keeps showing kPa no matter what the integration reports.

    These four sidestep that by having NO device_class. With no converter in
    play Home Assistant shows exactly the number and unit given here, so the
    setup choice is honoured on a fresh install and on an existing one alike,
    and it follows a later change under Configure because the entry reloads.

    The originals are left in place - anything already pointing at them keeps
    working."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:car-tire-alert"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, vin: str, device_name: str, key: str,
                 friendly_name: str, field: tuple[str, ...],
                 pressure_unit: str = DEFAULT_PRESSURE_UNIT) -> None:
        super().__init__(coordinator)
        self._path = (*_MAINT, *field)
        self._factor, self._digits = _PRESSURE_FROM_KPA.get(
            pressure_unit, _PRESSURE_FROM_KPA["kPa"])
        self._attr_unique_id = f"geely_{vin}_tire_{key}"
        self._attr_name = friendly_name
        self._attr_native_unit_of_measurement = _PRESSURE_UNIT_TO_HA.get(
            pressure_unit, UnitOfPressure.KPA)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    def _kpa(self) -> float | None:
        try:
            kpa = number(_walk(self.coordinator.data or {}, self._path))
        except (TypeError, ValueError):
            return None
        return kpa if kpa > 0 else None   # a sleeping TPMS reports 0

    @property
    def native_value(self):
        kpa = self._kpa()
        return None if kpa is None else round(kpa * self._factor, self._digits)

    @property
    def extra_state_attributes(self):
        """Every unit, always - so a card or template can pick one without
        depending on what was chosen at setup."""
        kpa = self._kpa()
        if kpa is None:
            return None
        return {
            unit: round(kpa * factor, digits)
            for unit, (factor, digits) in _PRESSURE_FROM_KPA.items()
        }


def _engine_running(data: dict) -> bool | None:
    """True while the car is on, None when it has not said.

    The server reports this field in several shapes across firmware, so it
    goes through the same map the Engine State sensor uses."""
    raw = _walk(data or {}, (*_BASIC, "engineStatus"))
    if raw is None:
        return None
    mapped = _ENGINE_STATE_MAP.get(raw)
    if mapped is None and isinstance(raw, str):
        # The new platform spells it engine-running / engine-off. The poller's
        # driving test reads the hyphen the same way; here it did not, so on a
        # Geely EM entry the trip sensors never saw a drive start or end.
        mapped = _ENGINE_STATE_MAP.get(raw.strip().lower().replace("-", "_"))
    if mapped is None:
        return None
    return mapped == "Running"


def _odometer(data: dict) -> float | None:
    try:
        km = number(_walk(data or {}, (*_MAINT, "odometer")))
    except (TypeError, ValueError):
        return None
    return km if km > 0 else None


class _GeelyTripBase(CoordinatorEntity, _AutoPrecision, RestoreSensor):
    """Shared bookkeeping for the two trip sensors.

    The car's own tripMeter1 is the trip meter A on the dash - the driver
    resets it by hand and it has nothing to do with a single journey, which
    is why it can read 0 while you are driving. These two work the distance
    out from the odometer instead: note where it stood when the engine came
    on, and read it again when the engine goes off.

    State is restored across restarts, so a Home Assistant reboot mid-journey
    does not lose the trip that was in progress."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator)
        self._start_km: float | None = None
        self._last_trip: float | None = None
        self._was_running: bool | None = None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, vin)}, manufacturer="Geely", name=device_name)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            attrs = last.attributes or {}
            self._start_km = attrs.get("trip_start_odometer")
            self._was_running = attrs.get("engine_was_running")

        # Read the distance back through the sensor channel, not from
        # `last.state`. A DISTANCE sensor's state is written in the display
        # unit, so on a miles install restoring it as kilometres shrank the
        # trip by a factor of 1.609 on every restart, compounding.
        self._last_trip = None
        if (stored := await self.async_get_last_sensor_data()) is not None:
            value, unit = stored.native_value, stored.native_unit_of_measurement
            if value is not None:
                try:
                    km = float(value)
                except (TypeError, ValueError):
                    km = None
                else:
                    if unit and unit != UnitOfLength.KILOMETERS:
                        km = DistanceConverter.convert(
                            km, unit, UnitOfLength.KILOMETERS
                        )
                self._last_trip = km

    def _advance(self) -> None:
        """Fold the newest poll into the trip bookkeeping.

        Called from both sensors, so whichever updates first does the work
        and the other sees the same numbers."""
        data = self.coordinator.data or {}
        running = _engine_running(data)
        km = _odometer(data)
        if running is None or km is None:
            return                       # nothing to learn from this poll
        if running and not self._was_running:
            self._start_km = km          # journey started
        elif not running and self._was_running and self._start_km is not None:
            covered = km - self._start_km
            # A negative or absurd delta means the odometer was misreported,
            # not that the car drove backwards - keep the previous trip. Keep
            # it at 0 as well: the engine ran and the car stayed where it was,
            # as an E2 reports for as long as its remote climate is on (#72).
            if 0 < covered < 2000:
                self._last_trip = round(covered, 1)
            self._start_km = None        # journey over
        self._was_running = running


class GeelyLastTripSensor(_GeelyTripBase):
    """How far the last completed journey went.

    Unknown until the car has been driven once with the integration running -
    there is no way to learn a journey that finished before we were watching."""

    _attr_icon = "mdi:map-marker-path"
    # Without this Home Assistant records no long-term statistics at all, so a
    # graph of trip lengths would empty out at the recorder purge window.
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator, vin, device_name)
        self._attr_unique_id = f"geely_{vin}_last_trip"
        self._attr_name = "Last Trip"

    @property
    def native_value(self):
        self._advance()
        return self._last_trip

    @property
    def extra_state_attributes(self):
        return {
            "trip_start_odometer": self._start_km,
            "engine_was_running": self._was_running,
        }


class GeelyTripInProgressSensor(_GeelyTripBase):
    """How far the current journey has gone so far. Zero when parked."""

    _attr_icon = "mdi:car-arrow-right"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, vin: str, device_name: str) -> None:
        super().__init__(coordinator, vin, device_name)
        self._attr_unique_id = f"geely_{vin}_trip_in_progress"
        self._attr_name = "Trip In Progress"

    @property
    def native_value(self):
        self._advance()
        if not self._was_running or self._start_km is None:
            return 0.0
        km = _odometer(self.coordinator.data or {})
        if km is None:
            return None
        return round(max(0.0, km - self._start_km), 1)

    @property
    def extra_state_attributes(self):
        return {
            "trip_start_odometer": self._start_km,
            "engine_was_running": self._was_running,
        }
