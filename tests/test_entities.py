"""Entity-level behaviour, against a real Home Assistant install.

Skipped when homeassistant is not importable, so the offline tests still run
in a bare checkout.
"""
import asyncio
import datetime as dt

from conftest import FAKE_VIN, PKG, PKG_NAME, have_homeassistant, load
from run import skip

STATUS = {
    "vehicleStatus": {
        "basicVehicleStatus": {"speed": "0", "engineStatus": "engine_running"},
        "additionalVehicleStatus": {
            "maintenanceStatus": {
                "odometer": "4646", "daysToService": "300", "distanceToService": "9000",
                "mainBatteryStatus": {"chargeLevel": "88", "voltage": "12.6"},
                "tyreStatusDriver": "240", "tyreStatusPassenger": "252",
                "tyreStatusDriverRear": "235", "tyreStatusPassengerRear": "238"},
            "electricVehicleStatus": {
                "chargeLevel": "84", "distanceToEmptyOnBatteryOnly": "349",
                "statusOfChargerConnection": "3", "timeToFullyCharged": "95",
                "averPowerConsumption": "16.4"},
            "climateStatus": {
                "interiorTemp": "24", "exteriorTemp": "31",
                "winStatusDriver": "2", "winStatusPassenger": "2",
                "winStatusDriverRear": "2", "winStatusPassengerRear": "2",
                "curtainOpenStatus": "1", "sunroofOpenStatus": "1"},
            "drivingSafetyStatus": {
                "electricParkBrakeStatus": "1", "doorOpenStatusDriver": "0",
                "centralLockingStatus": "1"},
            "runningStatus": {"tripMeter1": "12.4", "avgSpeed": "38"},
        },
    },
    "_state": {},
    "_scheduled_charging": {},
}


class _Coord:
    data = STATUS
    last_update_success = True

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

    def async_create_task(self, coro, *a, **k):
        coro.close()
        return None


def _build_all(entry=None, **bundle_extra):
    """Set up every platform and return {platform: [entities]}.

    `bundle_extra` overrides entries in the hass.data bundle - that is how the
    propulsion verdict reaches the platforms, so it is how the gating is tested.
    `entry` overrides the config entry itself, for gates that read the entry
    rather than the bundle.
    """
    hass, entry = _Hass(), entry or _Entry()
    hass.data["geely_connect"] = {"e1": {
        "api": object(), "coordinator": _Coord(), "vin": FAKE_VIN,
        "device_name": "Geely EX5 (0000)", "capabilities": {}, **bundle_extra}}
    out = {}
    for name in ("sensor", "binary_sensor", "switch", "select", "cover",
                 "button", "lock", "climate", "device_tracker", "time"):
        mod = load(name)
        got = []
        asyncio.run(mod.async_setup_entry(hass, entry, lambda e, *a, **k: got.extend(list(e))))
        out[name] = got
    return out


def _keys(built):
    """Every unique_id suffix built, across all platforms."""
    return {getattr(e, "_attr_unique_id", "").rsplit(f"{FAKE_VIN}_", 1)[-1]
            for entities in built.values() for e in entities}


_FUEL_ONLY_KEYS = frozenset({
    "fuel_level", "fuel_level_pct", "fuel_consumption", "fuel_consumption_trip",
    "mileage_on_fuel", "mileage_on_battery", "engine_coolant_temp",
    "engine_speed", "engine_oil_health", "engine_hours_to_service",
    "fuel_range", "combined_range",
    "bs_tank_flap",   # binary_sensor unique_ids carry a bs_ prefix
})


def test_all_platforms_build_without_error():
    if not have_homeassistant():
        skip("homeassistant not installed")
    built = _build_all()
    total = sum(len(v) for v in built.values())
    assert total > 50, f"only {total} entities built"
    assert all(built.values()), [k for k, v in built.items() if not v]


def test_unique_ids_are_unique_across_every_platform():
    if not have_homeassistant():
        skip("homeassistant not installed")
    seen = {}
    for platform, entities in _build_all().items():
        for e in entities:
            uid = getattr(e, "_attr_unique_id", None)
            assert uid, f"{platform}/{type(e).__name__} has no unique_id"
            assert uid not in seen, f"{uid} used by both {seen.get(uid)} and {platform}"
            seen[uid] = platform


def test_every_unique_id_is_namespaced_by_vin():
    if not have_homeassistant():
        skip("homeassistant not installed")
    for entities in _build_all().values():
        for e in entities:
            uid = getattr(e, "_attr_unique_id", "")
            assert FAKE_VIN in uid, f"{uid} is not vehicle-specific"


def test_the_climate_object_id_stays_climate_despite_the_display_name():
    """The display name is "Remote Pre-Conditioning", but every shipped
    dashboard and the README adaptation procedure reference
    climate.<device>_climate, and existing installs already have that id in
    the registry. New installs must generate the same one."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    (entity,) = _build_all()["climate"]
    assert entity.entity_id == "climate.geely_ex5_0000_climate", entity.entity_id
    assert entity._attr_name == "Remote Pre-Conditioning"


def test_the_cars_place_is_drawn_as_a_car():
    """Home Assistant's own icon of a tracker is a person."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    (entity,) = _build_all()["device_tracker"]
    assert entity.icon == "mdi:car", entity.icon


def _ids(**extra):
    """The ids Home Assistant gives what is built, less the car: `sensor.battery`."""
    from homeassistant.util import slugify
    made = set()
    for platform, entities in _build_all(**extra).items():
        for e in entities:
            own = getattr(e, "entity_id", None)      # the climate names its id itself
            made.add(f"{platform}." + (own.split("_0000_", 1)[1] if own else slugify(e._attr_name)))
    return made


def _plug_in():
    p = load("propulsion")
    return p.Verdict(kind=p.Propulsion.HYBRID, has_tank=True, has_plug=True,
                     source="declared", declared_raw="x")


def test_every_entity_the_cards_look_for_is_one_that_is_made():
    """The cards know an entity by the end of its id, and Home Assistant makes
    the id of the entity's name. The tank's percentage, Fuel Level Percent, was
    looked for by its key, fuel_level_pct: no hybrid's card had it, and the
    cards' own tests, which make their states up, had that id as well."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import os
    import re
    made = set()
    for extra in ({}, {"entry": _new_platform_entry()}, {"capabilities": _E2_CATALOGUE}):
        made |= _ids(**{"propulsion": _plug_in(), "capabilities": _FULL_CATALOGUE, **extra})
    src = ""
    for name in ("geely-card.js", "geely-card-3d.js"):
        with open(os.path.join(PKG, name), encoding="utf-8") as f:
            src += f.read()
    listed = re.search(r"const SUFFIXES = \[(.*?)\]\.sort", src, re.S)[1]
    suffixes = set(re.findall(r'"(\w+)"', re.sub(r"//.*", "", listed)))
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    kinds = "sensor|binary_sensor|switch|select|cover|button|lock|climate|device_tracker|time"
    # Written whole (_st, the lists of what a card watches; a word's key looks
    # the same, "time.minutes"), or in two halves, to _eid, _call and _open.
    looked_up = set(re.findall(rf'(?<!_t\()["`]((?:{kinds})\.\w+)["`](?!\s*:)', src))
    for halves in (rf'_eid\(\s*"({kinds})",\s*"(\w+)"',
                   rf'_(?:call|open)\(\s*"({kinds})",[^,]*,\s*"(\w+)"'):
        looked_up |= {f"{kind}.{end}" for kind, end in re.findall(halves, src)}
    assert len(suffixes) > 60 and len(looked_up) > 60, (len(suffixes), len(looked_up))
    assert not suffixes - {m.split(".")[1] for m in made}, sorted(suffixes - {m.split(".")[1] for m in made})
    assert not looked_up - made, sorted(looked_up - made)


def _shown(node, made):
    """The entities of a dashboard's cards that are on the screen, less the car.
    A condition on an entity that does not exist reads `unavailable`. A graph
    leaves a missing one out, so a graph's list does not count."""
    if isinstance(node, list):
        for item in node:
            yield from _shown(item, made)
    elif isinstance(node, dict):
        for c in node.get("visibility", []):
            assert c["condition"] == "numeric_state" or c.get("state_not") == "unavailable", c
            if c["entity"].replace("my_geely_ex5_", "") not in made:
                return
        for key, value in node.items():
            if key == "entity" and isinstance(value, str):
                yield value.replace("my_geely_ex5_", "")
            elif key == "entities" and not str(node.get("type")).endswith("graph"):
                yield from _shown([e if isinstance(e, dict) else {"entity": e} for e in value], made)
            elif key not in ("visibility", "entities"):
                yield from _shown(value, made)


def test_the_dashboards_hide_what_a_car_does_not_have():
    """A tile of an entity that does not exist is a yellow "Entity not found".
    The climate view had four of them, for the rear seats, on every car whose
    readings owners have posted, and eleven on an EX2."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import glob
    import os
    import yaml
    no_roof = {"sunroof.enabled": False, "sunshade.enabled": False, "seat.vent.enabled": False}
    new = {"entry": _new_platform_entry(), "api": _NewPlatformApi()}
    cars = [_ids(), _ids(propulsion=_plug_in()), _ids(**new), _ids(**new, capabilities=no_roof),
            _ids(capabilities={**_E2_CATALOGUE, **no_roof, "seat.heat.enabled": False,
                               "parking_comfort.enabled": False})]
    assert "sensor.fuel_range" in cars[1] and "switch.scheduled_charging" not in cars[2]
    assert not cars[4] & {"switch.charging", "select.seat_heat_driver", "cover.sunroof", "switch.parking_comfort"}
    paths = glob.glob(os.path.join(os.path.dirname(os.path.dirname(PKG)), "dashboards", "*.yaml"))
    assert len(paths) == 2, paths
    for path in paths:
        with open(path, encoding="utf-8") as f:
            views = yaml.safe_load(f.read())["views"]
        for made in cars:
            shown = set(_shown(views, made))
            assert len(shown) > 25 and not shown - made, (os.path.basename(path), sorted(shown - made))


# ------------------------------------------------- propulsion gating ---
# STATUS above is a BEV payload: no fuelStatus, no engine fields. What a BEV
# owner must never see is a row of fuel tiles that can only read `unavailable`.

def test_a_bev_gets_no_fuel_or_engine_entities():
    if not have_homeassistant():
        skip("homeassistant not installed")
    p = load("propulsion")
    verdict = p.classify("\u7eaf\u7535\u52a8", _Coord.data)
    assert verdict.has_tank is False, "fixture is not a BEV any more"
    leaked = _keys(_build_all(propulsion=verdict)) & _FUEL_ONLY_KEYS
    assert leaked == set(), leaked


def test_an_entry_with_no_verdict_at_all_behaves_like_a_bev():
    """Belt and braces: if the verdict is ever missing from the bundle, the
    platforms must fall back to the entity set every install had before."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    leaked = _keys(_build_all()) & _FUEL_ONLY_KEYS
    assert leaked == set(), leaked


_CHARGING_KEYS = frozenset({
    "charger_connected", "time_to_full_min", "charge_complete",
    "charge_power", "charge_current", "charge_voltage",
    "dc_charge_current", "dc_charge_voltage",
    "bs_charger_plugged_in", "sw_charging", "sw_scheduled_charging",
    "time_scheduled_charging_start", "time_scheduled_charging_end",
})


def test_a_socketless_car_gets_no_charging_entities():
    """The other half of the propulsion gate: an HEV or a petrol car must not
    carry charging tiles that can only read unavailable, or charging commands
    that can only fail."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    p = load("propulsion")
    for kind in (p.Propulsion.HYBRID, p.Propulsion.FUEL):
        verdict = p.Verdict(kind=kind, has_tank=True, has_plug=False,
                            source="declared", declared_raw="x")
        leaked = _keys(_build_all(propulsion=verdict)) & _CHARGING_KEYS
        assert leaked == set(), (kind, leaked)


def test_a_missing_or_unknown_verdict_keeps_the_charging_entities():
    """A BEV with an unreadable first payload must not lose its charging
    tiles - the gate closes on positive no-plug evidence only."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    p = load("propulsion")
    for extra in ({}, {"propulsion": p.classify(None, None)}):
        got = _keys(_build_all(**extra))
        assert _CHARGING_KEYS <= got, _CHARGING_KEYS - got


_RETIRED_KEYS = frozenset({"bs_is_charging", "bs_is_plugged_in"})

# Added by the same change as the two retired ones, and present in BOTH
# platforms' payloads - a gate that swept these up would delete seven live
# entities from every existing install.
_BOTH_PLATFORM_KEYS = frozenset({
    "bs_door_lock_driver", "bs_door_lock_passenger", "bs_door_lock_rear_left",
    "bs_door_lock_rear_right", "trip_meter_2", "discharge_current",
    "discharge_voltage",
})


def _new_platform_entry():
    e = _Entry()
    e.data = {"vin": FAKE_VIN, "pressure_unit": "psi", "platform": "zeekr"}
    e.options = {"zeekr_enc_vin": "1eNc0d3d="}
    return e


def test_the_reported_charging_booleans_are_retired_everywhere():
    """On the new platform `isCharging` / `isPluggedIn` read false through a
    6.8 kW AC charge that the Charging switch, Charger Plug and Charging Power
    all reported (#88). Not built under their old keys on any platform, the
    E2's included, and purged from installs that have them."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    for extra in ({}, {"entry": _new_platform_entry()},
                  {"capabilities": _E2_CATALOGUE}):
        leaked = _keys(_build_all(**extra)) & _RETIRED_KEYS
        assert leaked == set(), (extra, leaked)
    patterns = _obsolete_patterns()
    for key in _RETIRED_KEYS:
        uid = f"geely_{FAKE_VIN}_{key}"
        assert any(p in uid for p in patterns), uid


def _obsolete_patterns():
    """__init__'s _OBSOLETE_UNIQUE_ID_PATTERNS, read from its source."""
    import ast
    import io
    import os
    src = io.open(os.path.join(PKG, "__init__.py"), encoding="utf-8").read()
    block = src.split("_OBSOLETE_UNIQUE_ID_PATTERNS: tuple[str, ...] = ", 1)[1]
    return ast.literal_eval(block[:block.index("\n)\n") + 2])


# The catalogue flags that add entities when present: Unlock Frunk, the rear
# seat selects, the steering-wheel heat switch, and - with the E2's charging
# flags - Plugged In (reported).
_EVERY_SEAT = ["front-left", "front-right", "rear-left", "rear-right"]
_FULL_CATALOGUE = {"frunk.enabled": True, "steering_wheel_heat.enabled": True,
                   "seat.heat.enabled": True, "seat.heat.positions": _EVERY_SEAT,
                   "seat.vent.enabled": True, "seat.vent.positions": _EVERY_SEAT}


def test_no_entity_built_is_purged_at_the_next_start():
    """The obsolete list is matched by substring at the start of every setup,
    before the platforms build anything, so an entity whose unique_id holds one
    of its patterns would be deleted and registered again on every start. The
    retired `is_plugged_in` is on that list; Plugged In (reported) must not
    fall under it, nor may any other entity an EX5, an E2-scheme car or a PHEV
    gets, with every catalogue flag that adds one."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    p = load("propulsion")
    phev = p.Verdict(kind=p.Propulsion.HYBRID, has_tank=True, has_plug=True,
                     source="declared", declared_raw="phev")
    patterns = _obsolete_patterns()
    for extra in ({}, {"capabilities": _E2_CATALOGUE},
                  {"capabilities": {**_E2_CATALOGUE, "frunk.enabled": True}},
                  {"capabilities": _FULL_CATALOGUE},
                  {"capabilities": {**_FULL_CATALOGUE, **_E2_CATALOGUE}},
                  {"capabilities": _FULL_CATALOGUE, "propulsion": phev}):
        for entities in _build_all(**extra).values():
            for e in entities:
                uid = getattr(e, "_attr_unique_id", "")
                hit = [p for p in patterns if p in uid]
                assert not hit, (uid, hit)


def test_the_promoted_fields_stay_on_both_platforms():
    """The seven other fields promoted alongside them are on both platforms."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    got = _keys(_build_all())          # the default entry is an old-platform one
    assert _BOTH_PLATFORM_KEYS <= got, _BOTH_PLATFORM_KEYS - got


# What a South African E2's catalogue parses to (capabilities.py): the 1.0
# charge entry, no start/stop switch.
_E2_CATALOGUE = {"charging.enabled": False, "charging.code_3_is_plugged": True}
_REPORTED_PLUG = "bs_plugged_in_reported"


def _reported_plug(value, *, drop=False):
    """The E2's Plugged In (reported) over a payload whose `isPluggedIn` is
    `value`, or that has no such field when `drop` is set."""
    import copy
    data = copy.deepcopy(STATUS)
    ev = data["vehicleStatus"]["additionalVehicleStatus"]["electricVehicleStatus"]
    if not drop:
        ev["isPluggedIn"] = value

    class C(_Coord):
        pass
    C.data = data
    bs = load("binary_sensor")
    return bs.GeelyBinarySensor(C(), FAKE_VIN, "Geely E2 (0000)",
                                *bs._PLUGGED_IN_REPORTED)


def test_the_e2s_plug_flag_is_built_where_its_catalogue_declares_that_scheme():
    """`isPluggedIn` has followed the cable on the E2s whose catalogue
    declares that charging scheme (#129, #72), so a car with that catalogue
    builds it. A catalogue that declares the EX5's scheme, an empty one - a
    failed fetch, or a migrated car whose old-platform read fails - and a car
    with no socket build none."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    p = load("propulsion")
    assert _REPORTED_PLUG in _keys(_build_all(capabilities=_E2_CATALOGUE))
    assert _REPORTED_PLUG not in _keys(_build_all())
    assert _REPORTED_PLUG not in _keys(_build_all(capabilities={"charging.enabled": True}))
    no_socket = p.Verdict(kind=p.Propulsion.FUEL, has_tank=True, has_plug=False,
                          source="declared", declared_raw="x")
    assert _REPORTED_PLUG not in _keys(_build_all(capabilities=_E2_CATALOGUE,
                                                  propulsion=no_socket))


def test_the_e2s_plug_flag_reads_the_cable_and_nothing_else():
    """Only the strings the car sends: "true" is the cable in and "false" the
    cable out (#129). Anything else - a number or a JSON boolean, which tuple
    membership would match by 1 == True - or no field, is unknown rather than
    a confident Unplugged: a false Unplugged is what retired the new
    platform's flag (#88)."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass
    assert _reported_plug("true").is_on is True
    assert _reported_plug("True").is_on is True
    assert _reported_plug("false").is_on is False
    assert _reported_plug("False").is_on is False
    for odd in (True, False, 1, 0, 1.0, 0.0, "1", "0", "", "unknown", None):
        assert _reported_plug(odd).is_on is None, odd
    assert _reported_plug(None, drop=True).is_on is None
    e = _reported_plug("true")
    assert e._attr_device_class is BinarySensorDeviceClass.PLUG
    assert e._attr_name == "Plugged In (reported)"
    assert e._attr_unique_id == f"geely_{FAKE_VIN}_{_REPORTED_PLUG}"


def _service(raw_days, capabilities):
    """(Days To Service, Distance To Service) as setup builds them for a car
    with `capabilities`, over a payload whose `daysToService` is `raw_days`."""
    import copy
    data = copy.deepcopy(STATUS)
    data["vehicleStatus"]["additionalVehicleStatus"]["maintenanceStatus"]["daysToService"] = raw_days

    class C(_Coord):
        pass
    C.data = data
    hass = _Hass()
    hass.data["geely_connect"] = {"e1": {
        "api": object(), "coordinator": C(), "vin": FAKE_VIN,
        "device_name": "Geely E2 (0000)", "capabilities": capabilities}}
    got = []
    asyncio.run(load("sensor").async_setup_entry(
        hass, _Entry(), lambda e, *a, **k: got.extend(list(e))))
    by_key = {e._attr_unique_id.rsplit(f"{FAKE_VIN}_", 1)[-1]: e for e in got}
    return (by_key["days_to_service"].native_value,
            by_key["distance_to_service"].native_value)


def test_an_e2s_constant_one_day_to_service_reads_unknown():
    """On a car whose catalogue declares the E2's charging scheme, the cloud's
    `daysToService` is a constant 1 while the car itself counts about 220 days
    (#130). Each of 22 diagnostics from two more such cars in #72 reads 1, so
    there a 1 is unknown. A real count and the distance still pass through."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _service("1", _E2_CATALOGUE) == (None, 9000)
    assert _service(1, _E2_CATALOGUE) == (None, 9000)
    assert _service("1.0", _E2_CATALOGUE) == (None, 9000)
    assert _service("220", _E2_CATALOGUE) == (220, 9000)
    assert _service("2", _E2_CATALOGUE) == (2, 9000)


def test_only_days_to_service_takes_the_e2_placeholder():
    """The stand-in belongs to one field. On an E2-scheme car, no other curated
    sensor may read a 1 as unknown: a 1.0 °C outside, a 1 km trip and a 1 %
    12 V reading are all real."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    built = _build_all(capabilities=_E2_CATALOGUE)
    holders = {e._attr_unique_id.rsplit(f"{FAKE_VIN}_", 1)[-1]
               for e in built["sensor"] if getattr(e, "_placeholder", None) is not None}
    assert holders == {"days_to_service"}, holders


def test_one_day_to_service_stays_one_on_every_other_car():
    """The stand-in belongs to the E2 scheme alone. An EX5's catalogue, an
    empty one (a failed fetch) and a catalogue that says the scheme is absent
    all keep a 1 as a 1."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    for caps in ({}, {"charging.enabled": True}, {"charging.code_3_is_plugged": False}):
        assert _service("1", caps) == (1, 9000), caps


# Live only on the secondary status block or the charge-server - or, for
# Parking Comfort, behind a command the new route does not map (#88).
_UNSERVED_KEYS = frozenset({
    "bs_battery_temp_maintenance", "bs_scheduled_trip_weekly",
    "bs_scheduled_trip_one_off", "sw_scheduled_charging",
    "time_scheduled_charging_start", "time_scheduled_charging_end",
    "sw_parking_comfort",
})


class _NewPlatformApi:
    """What the platforms see of a ZeekrAdapter with an x-vin."""
    serves_state = False
    serves_charge_server = False

    @staticmethod
    def can_send(service_id):
        return service_id not in ("RSM", "RCS")


def test_a_new_platform_car_gets_no_entity_it_could_never_feed():
    """On the new platform these read unknown forever and, where they are
    controls, fail when pressed - the scheduled-charging switch with "charge-
    server write not mapped yet". A tile that never says anything is worse than
    no tile. The Charging switch stays: its state is real."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    got = _keys(_build_all(entry=_new_platform_entry(), api=_NewPlatformApi()))
    assert got & _UNSERVED_KEYS == set(), got & _UNSERVED_KEYS
    assert "sw_charging" in got and "bs_charger_plugged_in" in got
    # The legacy client says nothing about itself and keeps every one of them.
    assert _UNSERVED_KEYS <= _keys(_build_all())


def test_parking_comfort_goes_only_where_its_command_cannot_be_sent():
    """Without an x-vin a new-platform entry commands through the legacy
    route, which takes RSM - so the switch is kept there."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    legacy_route = type("_NoXvin", (_NewPlatformApi,), {"can_send": staticmethod(lambda s: True)})
    got = _keys(_build_all(api=legacy_route()))
    assert "sw_parking_comfort" in got
    assert got & (_UNSERVED_KEYS - {"sw_parking_comfort"}) == set()


def test_full_exposure_keeps_fields_whose_curated_twin_was_not_built():
    """A path is only skipped by the raw pass when the curated entity that
    owns it was actually created. On a BEV the fuel rows do not exist, so a
    stray fuel field must still surface as a raw sensor - suppressed there it
    would be visible nowhere. The charge-leg fields stay suppressed because
    their computed owners ARE built."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import copy

    class _FullEntry(_Entry):
        data = {"vin": FAKE_VIN, "pressure_unit": "psi", "full_exposure": True}

    class _RichCoord(_Coord):
        data = copy.deepcopy(STATUS)

    add = _RichCoord.data["vehicleStatus"]["additionalVehicleStatus"]
    add["runningStatus"]["fuelLevel"] = "0"
    for k in ("chargeUAct", "chargeIAct", "dcChargeUAct", "dcChargeIAct"):
        add["electricVehicleStatus"][k] = "0.0"
    # The poller's own verdict rides in every snapshot (#72); it is not a
    # field the server returns and must not become a raw sensor.
    _RichCoord.data["_charging"] = False

    hass, entry = _Hass(), _FullEntry()
    hass.data["geely_connect"] = {"e1": {
        "api": object(), "coordinator": _RichCoord(), "vin": FAKE_VIN,
        "device_name": "Geely EX5 (0000)", "capabilities": {}}}
    got = []
    asyncio.run(load("sensor").async_setup_entry(
        hass, entry, lambda e, *a, **k: got.extend(list(e))))
    raw = {getattr(e, "_attr_unique_id", "") for e in got
           if type(e).__name__ == "GeelyRawSensor"}
    assert any(uid.endswith("runningStatus.fuelLevel") for uid in raw), \
        "the unowned fuel field vanished from full exposure"
    for k in ("chargeUAct", "chargeIAct", "dcChargeUAct", "dcChargeIAct"):
        assert not any(uid.endswith(f"electricVehicleStatus.{k}") for uid in raw), \
            f"the charge leg {k} grew a raw twin despite its computed owner"
    assert f"geely_{FAKE_VIN}_raw__charging" not in raw, "the poller's verdict became a sensor"


def test_a_hybrid_gets_the_whole_fuel_set_and_keeps_the_electric_one():
    if not have_homeassistant():
        skip("homeassistant not installed")
    p = load("propulsion")
    verdict = p.Verdict(kind=p.Propulsion.HYBRID, has_tank=True, has_plug=True,
                        source="declared", declared_raw="\u6df7\u52a8",
                        propulsion_type="3", fuel_type="2")
    built = _build_all(propulsion=verdict)
    got = _keys(built)
    assert _FUEL_ONLY_KEYS <= got, _FUEL_ONLY_KEYS - got
    # The electric half does not go away on a PHEV.
    assert {"battery", "range", "sw_charging"} <= got, sorted(got)


def test_the_hybrid_entities_carry_unique_namespaced_ids_too():
    """The uniqueness and VIN checks above only cover the BEV set."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    p = load("propulsion")
    verdict = p.Verdict(kind=p.Propulsion.HYBRID, has_tank=True, has_plug=True,
                        source="declared", declared_raw="", propulsion_type="",
                        fuel_type="")
    seen = {}
    for platform, entities in _build_all(propulsion=verdict).items():
        for e in entities:
            uid = getattr(e, "_attr_unique_id", None)
            assert uid, f"{platform}/{type(e).__name__} has no unique_id"
            assert FAKE_VIN in uid, f"{uid} is not vehicle-specific"
            assert uid not in seen, f"{uid} used by both {seen[uid]} and {platform}"
            seen[uid] = platform


def test_no_property_raises_on_a_sparse_payload():
    """A trim that reports almost nothing must not take the platform down."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sparse = {"vehicleStatus": {"basicVehicleStatus": {},
                                "additionalVehicleStatus": {}},
              "_state": {}, "_scheduled_charging": {}}
    # Only the properties this integration implements. `state` belongs to Home
    # Assistant's base classes and needs a live hass, which a stub cannot give.
    OURS = ("native_value", "is_on", "is_closed", "is_locked", "hvac_mode",
            "hvac_action", "current_option", "extra_state_attributes",
            "latitude", "longitude", "target_temperature", "current_temperature")
    original = _Coord.data
    read = 0
    try:
        _Coord.data = sparse
        for platform, entities in _build_all().items():
            for e in entities:
                for prop in OURS:
                    # defined by us, not inherited from the HA base class
                    if any(prop in k.__dict__ for k in type(e).__mro__
                           if k.__module__.startswith(PKG_NAME + ".")):
                        getattr(e, prop)      # must not raise
                        read += 1
    finally:
        _Coord.data = original
    # Our classes are told apart by the package the suite loads them
    # under: a prefix that names none of them would read nothing.
    assert read, "no property of ours was read"


def test_windows_cover_reports_unknown_when_the_car_says_nothing():
    """Not 'open'. Otherwise every 'window left open' automation fires forever."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    helpers = load("helpers")
    assert helpers.windows_open({"vehicleStatus": {"additionalVehicleStatus": {
        "climateStatus": {}}}}) is None
    closed = {"vehicleStatus": {"additionalVehicleStatus": {"climateStatus": {
        "winStatusDriver": "2", "winStatusPassenger": "2",
        "winStatusDriverRear": "2", "winStatusPassengerRear": "2"}}}}
    assert helpers.windows_open(closed) is False
    one_open = dict(closed)
    one_open["vehicleStatus"]["additionalVehicleStatus"]["climateStatus"]["winStatusDriver"] = "1"
    assert helpers.windows_open(one_open) is True


def test_a_failed_poll_does_not_strand_an_optimistic_state():
    """`after` releases the optimistic override, so it must run even on failure -
    but not when the task is cancelled, because the entity is gone by then."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    helpers = load("helpers")

    class Hass:
        def __init__(self):
            self.tasks = []

        def async_create_task(self, coro, *a, **k):
            t = asyncio.ensure_future(coro)
            self.tasks.append(t)
            return t

    class Coord:
        def __init__(self, fail):
            self.n, self.fail = 0, fail

        async def async_request_refresh(self):
            self.n += 1
            if self.fail:
                raise RuntimeError("network down")

    async def run(fail):
        h, c, ran = Hass(), Coord(fail), []
        real = asyncio.sleep

        async def fast(d, *a, **k):
            return await real(0)

        asyncio.sleep = fast
        try:
            helpers.schedule_refresh(h, c, 1, 2, after=lambda: ran.append(1))
            await asyncio.gather(*h.tasks)
        finally:
            asyncio.sleep = real
        return bool(ran)

    assert asyncio.run(run(False)) is True, "after() skipped on the happy path"
    assert asyncio.run(run(True)) is True, "a failed refresh stranded the entity"


# ------------------------------- #4: steering-wheel heat, read-only ---------

def _steering(value):
    """One steering-wheel binary sensor over a climateStatus with `value`."""
    import copy
    data = copy.deepcopy(STATUS)
    clim = data["vehicleStatus"]["additionalVehicleStatus"]["climateStatus"]
    if value is None:
        clim.pop("steerWhlHeatingSts", None)
    else:
        clim["steerWhlHeatingSts"] = value

    class C(_Coord):
        pass
    C.data = data
    bs = load("binary_sensor")
    spec = next(s for s in bs.SPECS if s[0] == "steering_wheel_heating")
    return bs.GeelyBinarySensor(C(), FAKE_VIN, "Geely EX5 (0000)", *spec)


def test_the_steering_wheel_reads_one_as_on_and_two_as_off():
    """Inverted relative to every other flag in that table, and measured on a
    real car: 1 while heating at any level, 2 while off (#4). Guessing the usual
    way round would have shown "heating" on a cold wheel, permanently."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _steering("1").is_on is True
    assert _steering("2").is_on is False
    # Levels are not reported separately - any level reads 1.
    assert _steering(1).is_on is True


def test_a_car_without_a_heated_wheel_says_unknown_not_off():
    """The feature is absent on most trims. "Off" would be a claim about
    hardware that is not there; unknown is the truth."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _steering(None).is_on is None


def test_the_steering_wheel_sensor_exists_and_is_read_only():
    """No command for it has ever been verified - every candidate fired at a
    real car returned "operation succeed" and nothing moved - so it must appear
    as a sensor and NOT as a switch anyone could press."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    built = _build_all()
    keys = _keys(built)
    assert "bs_steering_wheel_heating" in keys, sorted(k for k in keys if "steer" in k)
    assert not any("steer" in k for k in keys if k.startswith(("sw_", "select_"))), (
        "a pressable steering-wheel control appeared, with no verified command"
    )


# ------------------------------- #44: speedValidity -------------------------

def _speed(speed, validity=None, **basic_extra):
    """The speed sensor over a basicVehicleStatus with `speed` and a
    `speedValidity` flag. `validity=None` means the flag is absent (a trim
    that never reports it); pass a real value to set it."""
    import copy
    data = copy.deepcopy(STATUS)
    basic = data["vehicleStatus"]["basicVehicleStatus"]
    basic["speed"] = speed
    for k, v in basic_extra.items():
        basic[k] = v
    if validity is not None:
        basic["speedValidity"] = validity
    else:
        basic.pop("speedValidity", None)

    class C(_Coord):
        pass
    C.data = data
    sensor = load("sensor")
    spec = next(s for s in sensor.SENSOR_SPECS if s[0] == "speed")
    return sensor.GeelySensor(C(), FAKE_VIN, "Geely EX5 (0000)", *spec,
                              pressure_unit="psi")


def test_speed_is_unknown_when_speed_validity_is_false():
    """A parked EX5 sends `speed` = 0 with `speedValidity` = false; the two
    agree by coincidence. The flag going false is the car saying the value is
    stale, so the sensor must publish unknown rather than a confident zero."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _speed("0", False).native_value is None
    assert _speed("0", "false").native_value is None


def test_a_stale_nonzero_speed_is_unknown_not_real_motion():
    """The case that actually bites: flag false but the last speed was
    non-zero. Without the guard this is published as real motion, which can
    hold the driving lock and keep polling fast while the car is parked."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _speed("50", False).native_value is None
    assert _speed("50", "false").native_value is None


def test_speed_is_published_when_speed_validity_is_true():
    """The flag true means the value is live, so it passes through unchanged."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _speed("50", True).native_value == 50.0
    assert _speed("50", "true").native_value == 50.0


def test_speed_is_published_when_speed_validity_is_absent():
    """A trim that never reports the flag must keep the old behaviour - the
    guard only fires on an explicit falsy value, not on a missing one."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _speed("50").native_value == 50.0


# ------------------------------- #77: altitude ------------------------------

def _altitude(value):
    """The altitude sensor over a basicVehicleStatus position block."""
    import copy
    data = copy.deepcopy(STATUS)
    pos = data["vehicleStatus"]["basicVehicleStatus"].setdefault("position", {})
    if value is None:
        pos.pop("altitude", None)
    else:
        pos["altitude"] = value

    class C(_Coord):
        pass
    C.data = data
    sensor = load("sensor")
    spec = next(s for s in sensor.SENSOR_SPECS if s[0] == "altitude")
    return sensor.GeelySensor(C(), FAKE_VIN, "Geely EX5 (0000)", *spec,
                              pressure_unit="psi")


def test_altitude_is_a_metre_measurement_not_an_attribute():
    """It lived only as a device-tracker attribute, which carries no unit and
    no state class - so it could be read but never graphed or kept in long-term
    statistics (#77). The two real values behind the unit: 1768 on a Colombian
    car, 41 on a South African one."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    from homeassistant.components.sensor import SensorStateClass
    from homeassistant.const import UnitOfLength
    entity = _altitude("1768")
    assert entity.native_value == 1768.0
    assert entity.native_unit_of_measurement == UnitOfLength.METERS
    assert entity.state_class == SensorStateClass.MEASUREMENT, (
        "without a state class Home Assistant records no statistics, which is "
        "the half of #77 that makes it graphable")
    assert _altitude("41").native_value == 41.0


def test_altitude_is_unknown_when_the_car_omits_it():
    """A car that sends no altitude gets an empty sensor, not a confident 0 -
    sea level is a real place."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _altitude(None).native_value is None
    assert _altitude("").native_value is None


# ----------------------------- #136: cabin humidity -------------------------

def _humidity(value):
    """The cabin-humidity sensor over a pollutionStatus carrying `relHumSts`."""
    import copy
    data = copy.deepcopy(STATUS)
    add = data["vehicleStatus"]["additionalVehicleStatus"]
    add.setdefault("pollutionStatus", {})["relHumSts"] = value

    class C(_Coord):
        pass
    C.data = data
    sensor = load("sensor")
    spec = next(s for s in sensor.SENSOR_SPECS if s[0] == "cabin_humidity")
    return sensor.GeelySensor(C(), FAKE_VIN, "Geely EX5 (0000)", *spec,
                              pressure_unit="psi")


def test_cabin_humidity_is_percent_on_every_backend():
    """The European backend sends the car's own count of half percents, a whole
    number, and the others percent with a decimal. Over ten days an Israeli
    EX5 sent mostly 142 to 160, and 112, 58 and 68 (#136); a Romanian Starray
    108 and 130 around one warming (#140), where an Australian one sends
    58.5."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    for raw, want in (("112", 56.0), ("142", 71.0), ("160", 80.0), ("58", 29.0), ("108", 54.0), ("25", 12.5),
                      (130, 65.0), ("0", 0.0), ("200", 100.0),
                      ("58.5", 58.5), ("44.0", 44.0), ("12.5", 12.5), (62.5, 62.5), ("0.0", 0.0), ("100.0", 100.0)):
        assert _humidity(raw).native_value == want, raw


def test_a_humidity_no_air_can_have_is_unknown():
    if not have_homeassistant():
        skip("homeassistant not installed")
    for raw in ("201", "255", "100.5", 100.5, "-1", "-0.5", "nan", "inf", "-inf", "", None):
        assert _humidity(raw).native_value is None, raw


# --------------------------- #24: exteriorTempValidity ----------------------

def _ext_temp(temp, validity=None, offset=0.0):
    """The exterior-temperature sensor over a climateStatus carrying `temp` and
    an `exteriorTempValidity` flag. `validity=None` means the flag is absent (a
    trim that never reports it)."""
    import copy
    data = copy.deepcopy(STATUS)
    clim = data["vehicleStatus"]["additionalVehicleStatus"]["climateStatus"]
    clim["exteriorTemp"] = temp
    if validity is not None:
        clim["exteriorTempValidity"] = validity
    else:
        clim.pop("exteriorTempValidity", None)

    class C(_Coord):
        pass
    C.data = data
    sensor = load("sensor")
    spec = next(s for s in sensor.SENSOR_SPECS if s[0] == "exterior_temp")
    return sensor.GeelySensor(C(), FAKE_VIN, "Geely EX5 (0000)", *spec,
                              pressure_unit="psi", value_offset=offset)


def test_exterior_temp_is_unknown_when_its_validity_is_false():
    """A Colombian EX2 published `exteriorTemp` 130 with the flag false while
    the real air was 25-28 (#24). The car is disowning the number, so the
    sensor must publish unknown rather than a confident 130 °C."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _ext_temp("130", False).native_value is None
    assert _ext_temp("130", "false").native_value is None
    # A plausible-looking number is disowned exactly the same way: the flag,
    # not the magnitude, is what decides.
    assert _ext_temp("22.5", "false").native_value is None


def test_a_disowned_exterior_temp_is_not_rescued_by_the_offset():
    """The per-entry offset corrects a measurement; it cannot correct a value
    that is not one. Applied to a disowned 130 it would publish a wrong reading
    that looks deliberate, so the gate has to win over the offset."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _ext_temp("130", "false", offset=-10.0).native_value is None


def test_exterior_temp_is_published_when_its_validity_is_true():
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _ext_temp("22.5", True).native_value == 22.5
    assert _ext_temp("22.5", "true").native_value == 22.5
    # The offset still applies to a reading the car stands behind.
    assert _ext_temp("32.5", "true", offset=-10.0).native_value == 22.5


def test_exterior_temp_is_published_when_the_validity_flag_is_absent():
    """A trim that never reports the flag keeps the old behaviour - the guard
    fires only on an explicit falsy value, never on a missing one, so no car
    loses its temperature to this change."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _ext_temp("22.5").native_value == 22.5


def test_the_documented_entity_counts_are_the_real_ones():
    """The README promises specific numbers on the first screen, and a new entity
    silently makes them wrong - which is a small lie in the most-read paragraph
    in the repository."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import io
    import os
    import types
    prop = load("propulsion")
    bev = sum(len(v) for v in _build_all().values())
    hybrid_verdict = types.SimpleNamespace(
        has_tank=True, has_plug=True, charges=True,
        kind=prop.Propulsion.HYBRID, source="declared", declared_raw="phev")
    hybrid = sum(len(v) for v in _build_all(propulsion=hybrid_verdict).values())
    readme = io.open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "README.md"), encoding="utf-8").read()
    assert f"all {bev} entities are on from the start ({hybrid} on a" in readme, (
        f"the README's counts are stale: a battery-only car builds {bev} entities "
        f"and a hybrid {hybrid}")
    assert f"{bev} entities and a PHEV gets {hybrid}." in readme


def test_a_nonsense_pack_size_in_the_options_does_not_break_setup():
    """The field is a number in the UI, but options survive round trips and
    hand-edited storage - and a car that will not load because someone typed
    "60,22" is a far worse outcome than a range figure falling back."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import types
    sensor = load("sensor")
    for junk in ("60,22", "abc", [], {}):
        hass, entry = _Hass(), _Entry()
        entry.options = {"battery_capacity_kwh": junk}
        hass.data["geely_connect"] = {"e1": {
            "api": object(), "coordinator": _Coord(), "vin": FAKE_VIN,
            "device_name": "Geely EX5 (0000)", "capabilities": {}}}
        got = []
        asyncio.run(sensor.async_setup_entry(
            hass, entry, lambda e, *a, **k: got.extend(list(e))))
        full = next(e for e in got
                    if getattr(e, "_attr_unique_id", "").endswith("_full_range"))
        assert full._capacity_kwh == 0.0, junk
        # And it still reports, by the other method.
        assert full.extra_state_attributes["method"] == "car estimate scaled to 100%"


def test_a_car_without_a_heated_wheel_does_not_claim_to_have_one():
    """v1.27.0 shipped this reading 1=on / 2=off, from an EX5 that has the
    feature. Three Starray payloads then showed a THIRD value: 0, on cars whose
    capability catalogue does not advertise a heated wheel at all. Reported as
    Off, that told most owners their car had one, switched off."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _steering("1").is_on is True, "heating at any level"
    assert _steering("2").is_on is False, "fitted and off"
    assert _steering("0").is_on is None, "0 means not fitted, not off"
    assert _steering(0).is_on is None
    assert _steering(None).is_on is None, "absent means not fitted either"


def test_the_trunk_lock_is_readable_at_all():
    """`trunkLockStatus` sat beside the open/closed sensor in every payload,
    unread. It is the only observable signal that the Unlock Trunk button did
    anything on the cars in #20, where the latch releases without the gate
    moving - "the indicators flashed" was all anyone had to go on."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import copy
    bs = load("binary_sensor")
    spec = next(s for s in bs.SPECS if s[0] == "trunk_unlocked")

    def lock(value):
        data = copy.deepcopy(STATUS)
        safe = data["vehicleStatus"]["additionalVehicleStatus"]["drivingSafetyStatus"]
        if value is None:
            safe.pop("trunkLockStatus", None)
        else:
            safe["trunkLockStatus"] = value

        class C(_Coord):
            pass
        C.data = data
        return bs.GeelyBinarySensor(C(), FAKE_VIN, "Geely", *spec)

    # device_class lock: is_on True means UNLOCKED. 0 is the unlocked code, and
    # that is measured rather than assumed: across three real payloads this field
    # matched centralLockingStatus exactly - both 1 on a locked car, both 0 on an
    # unlocked one - and lock.py documents that field as 1/2 locked, 0 unlocked.
    assert lock("0").is_on is True
    assert lock("1").is_on is False
    assert lock("2").is_on is False, "double-locked is still locked"
    assert lock(None).is_on is None


def test_every_panel_that_opens_says_closed_rather_than_off():
    """A binary sensor with no device class has no labels to show, so Home
    Assistant falls back to On/Off. The hood was the one opening without a
    class, and it read "Off" in a row of doors reading "Closed" (#40).

    Deliberately a rule over all of them rather than a check of the one that
    was wrong, because the next panel added would land in the same trap. The
    seatbelt is not an opening; it has its own class, checked below."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    bs = load("binary_sensor")
    openings = {"door_driver", "door_passenger", "door_rear_left",
                "door_rear_right", "trunk_open", "hood_open"}
    for spec in bs.SPECS:
        if spec[0] not in openings:
            continue
        assert spec[3] is not None, f"{spec[0]} has no device class, so it reads On/Off"


def test_the_driver_seatbelt_says_which_way_round_it_is():
    """A bare On/Off told nobody whether "on" meant buckled. An E2 owner
    buckled, polled and unbuckled (#72): `true` is the belt released. Safety
    reads that as Unsafe, so the label carries the meaning; the state itself
    is what it always was."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    bs = load("binary_sensor")
    from homeassistant.components.binary_sensor import BinarySensorDeviceClass
    spec, = [s for s in bs.SPECS if s[0] == "driver_seatbelt"]
    assert spec[3] is BinarySensorDeviceClass.SAFETY, spec
    assert "true" in spec[4] and True in spec[4], "true must read on - released"


def test_the_park_brake_reads_the_codes_real_cars_send():
    """The map shipped with 0/1 and no car has ever been seen sending either.

    Two EX5s send 3 and 9 instead (#41): an owner watched the brake and read 3
    engaged, 9 released, and a second car's diagnostics attached to #20 shows
    `electricParkBrakeStatus: "3"` while parked with the engine off - which is
    the state a parked car is in. Before this, both of them saw a bare "3"
    where the entity promises a word."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    m = sensor._PARK_BRAKE_MAP
    assert m["3"] == m[3] == "Engaged"
    assert m["9"] == m[9] == "Released"
    # The originals stay: they are unproven, not disproven, and dropping them
    # on an absence would break any car that does use them.
    assert m["0"] == "Released" and m["1"] == "Engaged"


def test_an_unknown_park_brake_code_stays_visible_as_itself():
    """Two codes are known out of a set nobody has enumerated, so a third has
    to arrive as a number somebody can report - not as a guessed label, and not
    as unknown, which would hide it."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    sensor = load("sensor")
    assert sensor._coerce("7", "map", sensor._PARK_BRAKE_MAP) == "7"


def _park_brake(value):
    """The park-brake binary sensor reading one raw code."""
    import copy
    bs = load("binary_sensor")
    spec = next(s for s in bs.SPECS if s[0] == "park_brake_engaged")
    data = copy.deepcopy(STATUS)
    safe = data["vehicleStatus"]["additionalVehicleStatus"]["drivingSafetyStatus"]
    if value is None:
        safe.pop("electricParkBrakeStatus", None)
    else:
        safe["electricParkBrakeStatus"] = value

    class C(_Coord):
        pass
    C.data = data
    return bs.GeelyBinarySensor(C(), FAKE_VIN, "Geely", *spec)


def test_the_park_brake_binary_reads_the_two_measured_codes():
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _park_brake("3").is_on is True
    assert _park_brake("9").is_on is False


def test_an_unrecognised_park_brake_code_is_unknown_not_released():
    """The point of the entity, and the reporter's own design (#41): 3 and 9
    are the only codes any car has been seen sending, out of a set nobody has
    enumerated. A fourth code is most likely a fault state, and reporting a
    car whose brake state cannot be determined as *released* is the failure
    that matters - it is the direction that reads safe when it is not."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    for code in ("7", 7, "0x3", "", "engaged"):
        assert _park_brake(code).is_on is None, code
    assert _park_brake(None).is_on is None, "a missing field must not read off"


def test_every_other_binary_sensor_still_treats_unknown_as_off():
    """off_values is opt-in. Adding it must not have changed an entity that can
    say what off is - a door that is not open is closed, and always was."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    import copy
    bs = load("binary_sensor")
    spec = next(s for s in bs.SPECS if s[0] == "door_driver")
    data = copy.deepcopy(STATUS)
    data["vehicleStatus"]["additionalVehicleStatus"]["drivingSafetyStatus"][
        "doorOpenStatusDriver"] = "0"

    class C(_Coord):
        pass
    C.data = data
    assert bs.GeelyBinarySensor(C(), FAKE_VIN, "Geely", *spec).is_on is False


def _trip(key, field, value):
    """One Scheduled-trip sensor reading one raw slot-4 value."""
    import copy
    bs = load("binary_sensor")
    spec = next(s for s in bs.SPECS if s[0] == key)
    data = copy.deepcopy(STATUS)
    data["_scheduled_trip"] = {} if value is None else {field: value}

    class C(_Coord):
        pass
    C.data = data
    return bs.GeelyBinarySensor(C(), FAKE_VIN, "Geely", *spec)


def _btm(value):
    """The battery-temperature-maintenance sensor reading one raw value."""
    return _trip("battery_temp_maintenance", "bw", value)


def test_battery_temperature_maintenance_reads_bw_from_the_scheduled_trip():
    """An owner switched the toggle off with the weekday schedule armed, and
    slot 4's `bw` alone went 1 -> 0 while `btActive` and `btTempActive` held
    (#4). The flag this sensor used to read, `btTempActive`, is a one-off
    trip being armed - it matched the toggle on the first car by chance."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _btm("1").is_on is True
    assert _btm(1).is_on is True
    assert _btm("0").is_on is False
    assert _btm(0).is_on is False


def test_battery_temperature_maintenance_ignores_the_trip_flags():
    if not have_homeassistant():
        skip("homeassistant not installed")
    for field in ("btActive", "btTempActive"):
        assert _trip("battery_temp_maintenance", field, "true").is_on is None


def test_a_bw_in_another_scheme_reads_unknown_not_off():
    """A 1.0 car answers `bw: "false"` in a shape nobody has decoded (#72)."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _btm("false").is_on is None


def test_a_car_that_never_reports_the_flag_says_unknown_not_off():
    """A trim without the feature, or a payload fetched before slot 4
    arrives, must not claim the maintenance is switched off."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    assert _btm(None).is_on is None


def test_the_scheduled_trip_sensors_tell_the_weekday_schedule_from_a_one_off():
    """The four states one owner read in #4: `btActive` followed the weekday
    schedule and `btTempActive` a one-off trip for the next day."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    weekly = lambda v: _trip("scheduled_trip_weekly", "btActive", v).is_on
    one_off = lambda v: _trip("scheduled_trip_one_off", "btTempActive", v).is_on
    assert (weekly("true"), weekly("false"), weekly(None)) == (True, False, None)
    assert (one_off("true"), one_off("false"), one_off(None)) == (True, False, None)


def test_a_1_0_car_gets_no_scheduled_trip_sensors():
    """Its catalogue declares `booking_travel_1`, whose slot 4 is another
    shape, so the poll does not read it and no sensor waits on it."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    trip = {"bs_battery_temp_maintenance", "bs_scheduled_trip_weekly",
            "bs_scheduled_trip_one_off"}
    assert trip <= _keys(_build_all())
    assert not trip & _keys(_build_all(capabilities={"scheduled_trip.enabled": False}))
