"""Geely (international) Home Assistant integration."""
from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import os
import shutil
import socket
from datetime import timedelta
# Not `import time`: this package has a `time` platform, and when Home
# Assistant loads it the import system binds that module to the name `time`
# in this namespace. The stdlib module bound here was replaced the moment the
# platform loaded, and every poll's clock read after that failed (#72).
from time import monotonic
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import api as geely_api
from . import cards
from . import propulsion
from .api import (GeelyApi, GeelyAuthError, GeelyControlError, GeelyTLSPinError,
                  cut_short, hide_values, redact)
from .zeekr_adapter import ZeekrAdapter
from .region_keys import LocalRegionKeysError, load_region_backend
from .zeekr_regions import RegionKeysError, load_region_profile
from .const import (
    CONF_ZEEKR_REGION,
    DEFAULT_ZEEKR_REGION,
    CLIENT_ID,
    VEHICLE_SERIES,
    CONF_ACCESS_TOKEN,
    CONF_COMMANDS_IN_TURN,
    CONF_COUNTRY_CODE,
    CONF_CERT_PATH,
    CONF_CIDPSSO_TOKEN,
    CONF_DEVICE_ID,
    CONF_DEVICE_IDFA,
    CONF_DEVICE_IDFV,
    CONF_EMAIL,
    CONF_FULL_EXPOSURE,
    CONF_KEY_PATH,
    CONF_PLATFORM,
    CONF_POLL_MODE,
    CONF_PROXIMITY_PHONES,
    CONF_REFRESH_TOKEN,
    CONF_REGION,
    CONF_SESSION_RENEWAL,
    CONF_SESSION_USER_ID,
    CONF_USER_ID,
    CONF_VEHICLE_MODEL_CODE,
    CONF_VEHICLE_NICKNAME,
    CONF_VEHICLE_POWER_TYPE,
    CONF_VEHICLE_SERIES,
    CONF_VIN,
    CONF_ZEEKR_ACCESS_TOKEN,
    CONF_ZEEKR_ENC_VIN,
    CONF_ZEEKR_HF_EXPIRY,
    CONF_ZEEKR_HF_TOKEN,
    CONF_ZEEKR_PASSWORD,
    CONF_ZEEKR_REFRESH_TOKEN,
    DEFAULT_COUNTRY_CODE,
    DEFAULT_PLATFORM,
    DEFAULT_POLL_MODE,
    DOMAIN,
    PLATFORM_ZEEKR,
    POLL_PROFILES,
    SERIES_TO_FRIENDLY_NAME,
    SESSION_TRAILS,
    SERVICE_PARKING_COMFORT,
    LOCAL_KEY_REGIONS,
    region_config,
)
from .helpers import (api_can_send, api_reads_charge_server, api_serves,
                      by_registry_id, car_refused, close_lane, in_beta,
                      legacy_material_dirs, password_decrypt, password_seal,
                      vehicle_metadata, schedule_refresh, speed_is_stale,
                      schedule_read_due, schedule_read_missed,
                      schedule_read_result, SUCCESS_CODES)
# Under another name: a platform module becomes an attribute of this package
# when Home Assistant loads it, and `number` is a platform's name (#72).
from .helpers import number as finite_number

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[str] = [
    "sensor", "binary_sensor", "device_tracker",
    "lock", "climate", "switch", "select", "cover", "button", "time",
    "number",
]

# How often the session keepalive asks whether the JWT is due (#101); a tick
# not due is a clock read. It is due at minute 60 of 120.
_SESSION_KEEPALIVE = timedelta(minutes=10)


def _resolve_device_name(entry_data: dict) -> str:
    """Friendly name for the HA device record.

    Format: `<base_name> (<last4>)` where:
      * `<base_name>` is the iOS-app nickname if it's distinctive, else
        "Geely <pretty>" (e.g. "Geely EX5"). If the nickname already
        contains the model, the model isn't repeated.
      * `<last4>` is the last 4 characters of the VIN - guarantees that
        users with multiple cars of the same model get distinct device
        names + entity IDs.
    """
    nickname = (entry_data.get(CONF_VEHICLE_NICKNAME) or "").strip()
    vin = entry_data.get(CONF_VIN) or ""
    last4 = vin[-4:] if len(vin) >= 4 else vin
    series_code = (
        entry_data.get(CONF_VEHICLE_MODEL_CODE)
        or entry_data.get(CONF_VEHICLE_SERIES)
        or ""
    )
    pretty = SERIES_TO_FRIENDLY_NAME.get(series_code) or series_code

    # Decide the base name (without VIN suffix yet).
    custom_nickname = (
        nickname
        and nickname.lower() not in {"my geely", "geely", (pretty or "").lower()}
    )
    if custom_nickname:
        if pretty and pretty.lower() in nickname.lower():
            base = nickname
        elif pretty:
            base = f"{nickname} {pretty}"
        else:
            base = nickname
    elif pretty:
        base = f"Geely {pretty}"
    else:
        base = "Geely"

    return f"{base} ({last4})" if last4 else base


_OBSOLETE_UNIQUE_ID_PATTERNS: tuple[str, ...] = (
    # Old engine switch - replaced by climate entity
    "_sw_engine_pre_conditioning",
    # Old PROBE buttons - replaced by proper entities
    "_btn_probe_",
    # Old confirmed buttons that are now lock / climate / button
    "_btn_RDL_2", "_btn_RDU_2", "_btn_RES", "_btn_RWS_2", "_btn_RHL",
    # Old "Tailgate" button - renamed to Unlock Trunk (different unique_id)
    "_btn_tailgate",
    # Old rapid warming/cooling/g-clean buttons - moved to climate presets / switch
    "_btn_rapid_warming", "_btn_rapid_cooling", "_btn_g_clean",
    # Old gear sensor - gearPosition not in current API response
    "_gear",
    # Removed after EX5 feature audit: no sentry mode (no cabin camera).
    # The rear seat-heat selects are NOT listed here: select.py still creates
    # them whenever the capability catalog reports rear positions, so listing
    # them made every restart delete and re-register a live entity, losing its
    # recorded history and any customisation each time.
    "_sw_sentry_mode",
    # `charge_state` (chargeSts) field is unreliable as a charging state. On
    # an E2 it is the Scheduled Charging on/off, read by that switch (#72).
    "_charge_state",
    # Binary sensors made redundant by the new lock/switch/climate entities.
    # The `_bs_` prefix avoids accidentally matching the new switches.
    "_bs_doors_unlocked",      # → lock.doors
    "_bs_defrost_active",      # → switch.defrost
    "_bs_preclimate_active",   # → climate.climate (hvac_mode)
    "_bs_charging",            # → switch.charging
    # The new platform's isCharging / isPluggedIn, retired: false during a
    # charge that three verified entities reported (#88). See binary_sensor.
    "_bs_is_charging", "_bs_is_plugged_in",
    # Sensor renames (key changed → unique_id changed → entity needs purge)
    "_odometer",               # → renamed to total_mileage
    "_tyre_pressure_fl",       # → tire_pressure_fl  (UK→US spelling)
    "_tyre_pressure_fr",       # → tire_pressure_fr
    "_tyre_pressure_rl",       # → tire_pressure_rl
    "_tyre_pressure_rr",       # → tire_pressure_rr
    # Door binary sensor renames - "Door <Position>" so they group
    # alphabetically in HA's device page.
    "_bs_driver_door_open",    # → door_driver
    "_bs_passenger_door_open", # → door_passenger
    "_bs_rear_left_door_open", # → door_rear_left
    "_bs_rear_right_door_open",# → door_rear_right
)


async def _maybe_refetch_vehicle_metadata(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """If the entry predates any of the vehicle-metadata fields, re-fetch
    from /controlCars once and fill them in. Best-effort - silently skips on
    error so a hiccup never blocks setup.

    Key *presence* decides, not truthiness. The old truthiness guard had two
    failure modes: an entry the 3-of-5 refresh had already half-healed
    (nickname and series written, powerType and colour dropped) satisfied it
    and could never acquire the missing fields, while a car with neither
    nickname nor model stored "" and re-triggered a fresh cloud login on
    every boot - against a backend that allows one session per account. One
    successful heal writes every key (possibly empty), which both completes
    the damaged entries and terminates the loop."""
    if all(k in entry.data for k in vehicle_metadata({})):
        return
    try:
        # The install fingerprint has to go with it. Without idfa/idfv,
        # _ios_headers invents a fresh random device identity, and Geely
        # allows one session per account - so this self-heal call would kick
        # the phone app off, which is the exact thing the v1 -> v2 migration
        # generated a stable fingerprint to avoid.
        all_v = await hass.async_add_executor_job(
            functools.partial(
                geely_api.list_vehicles,
                entry.data.get(CONF_CIDPSSO_TOKEN),
                entry.data.get(CONF_USER_ID),
                entry.data.get(CONF_COUNTRY_CODE, DEFAULT_COUNTRY_CODE),
                idfa=entry.data.get(CONF_DEVICE_IDFA),
                idfv=entry.data.get(CONF_DEVICE_IDFV),
            )
        )
    except Exception as e:  # noqa: BLE001
        # No client is built yet; what the request sent is hidden as a
        # client would hide it (hide_values).
        _LOGGER.debug("metadata refetch failed (non-fatal): %s",
                      cut_short(hide_values(str(e), (
                          entry.data.get(CONF_CIDPSSO_TOKEN),
                          entry.data.get(CONF_USER_ID),
                          entry.data.get(CONF_DEVICE_IDFA),
                          entry.data.get(CONF_DEVICE_IDFV)))))
        return
    target_vin = entry.data.get(CONF_VIN)
    match = next((v for v in all_v if v.get("vin") == target_vin), None)
    if not match:
        return
    # Never downgrade: a field the server omits on the heal run must not
    # clear a value the entry already holds - powerType decides the entity
    # set, and one transient omission would flip it to telemetry-observed.
    fetched = {k: v or entry.data.get(k, "")
               for k, v in vehicle_metadata(match).items()}
    new_data = {**entry.data, **fetched}
    hass.config_entries.async_update_entry(entry, data=new_data)
    # Last 4 VIN characters only, matching _resolve_device_name, so a shared
    # log or screenshot does not reveal the full VIN.
    _LOGGER.info("Refreshed vehicle metadata for ...%s: %s",
                 (target_vin or "")[-4:], new_data[CONF_VEHICLE_NICKNAME])


def _purge_obsolete_entities(hass: HomeAssistant, entry: ConfigEntry) -> int:
    """Remove entities from prior versions of the integration. Walks ALL
    entries (not just config-entry-linked ones) since some orphans get
    detached from the config entry across reloads."""
    registry = er.async_get(hass)
    to_delete = [
        e.entity_id for e in registry.entities.values()
        if e.platform == DOMAIN
        and any(p in e.unique_id for p in _OBSOLETE_UNIQUE_ID_PATTERNS)
    ]
    for eid in to_delete:
        registry.async_remove(eid)
    if to_delete:
        _LOGGER.info("Purged %d obsolete entities: %s", len(to_delete), to_delete)
    return len(to_delete)


async def _read_slot_2_now(hass: HomeAssistant, api: Any, coordinator: Any,
                           success_codes: set) -> None:
    """One read of charge-server slot 2 into the coordinator's data (#72)."""
    if not api_reads_charge_server(api) or not isinstance(coordinator.data, dict):
        return
    try:
        sc = await hass.async_add_executor_job(api.charge_server_get, "2")
    except Exception as e:  # noqa: BLE001
        _LOGGER.debug("scheduled-charging slot 2 read failed (non-fatal): %s",
                      api.without_secrets(e))
        return
    if sc.get("code") in success_codes and isinstance(sc.get("data"), dict):
        coordinator.data["_scheduled_charging"] = sc["data"]


_TRIP_SENSORS = ("_bs_battery_temp_maintenance", "_bs_scheduled_trip_weekly",
                 "_bs_scheduled_trip_one_off")


def _catalogue_store(hass: HomeAssistant, entry: ConfigEntry) -> Store:
    """Where an entry's catalogue is kept from one start to the next."""
    return Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.catalogue", private=True)


async def _keep_catalogue(hass: HomeAssistant, entry: ConfigEntry,
                          catalogue: dict | None) -> None:
    """Keep a catalogue for the starts to come or, with None, no longer."""
    try:
        store = _catalogue_store(hass, entry)
        await (store.async_remove() if catalogue is None else store.async_save(catalogue))
    except Exception as e:  # noqa: BLE001 - nothing fails for this file
        _LOGGER.debug("the kept catalogue was not written: %s", type(e).__name__)


async def _car_catalogue(hass: HomeAssistant, entry: ConfigEntry,
                         api: Any) -> tuple[list, dict, bool]:
    """The car's catalogue, the flags it comes to, and whether it is the one
    an earlier start kept.

    It is asked for once, at the start, and says which features the car has
    and how the charging of an E2 is read (#72). A start on which it did not
    come took every car for one with all of them: an E2 with its cable in read
    as charging until the next start, its schedule as unknown, and entities it
    has no use for were added. A car does not lose a feature, so the last
    catalogue that came stands in for one that did not. With none at all we
    proceed with the default view: every feature is enabled."""
    from . import capabilities as cap_parser
    # What it is the catalogue of. A sign-in on the new platform can give the
    # entry another car, and each route names the features in its own way.
    of = [entry.data[CONF_VIN][-4:].upper(),
          "x-vin" if getattr(api, "enc_vin", "")
          else entry.data.get(CONF_PLATFORM, DEFAULT_PLATFORM)]
    series = str(entry.data.get(CONF_VEHICLE_MODEL_CODE)
                 or entry.data.get(CONF_VEHICLE_SERIES) or "")
    rows, flags = [], {}
    try:
        rows = await hass.async_add_executor_job(api.fetch_capabilities) or []
        flags = cap_parser.parse(rows, series)
    except Exception as e:  # noqa: BLE001
        _LOGGER.warning("Capability fetch failed (non-fatal): %s",
                        api.without_secrets(e))
    came, kept, old = bool(rows and flags), None, False
    try:
        kept = await _catalogue_store(hass, entry).async_load()
        if not came and kept and kept["of"] == of:
            flags = cap_parser.parse(kept["rows"], series)
            rows, old = kept["rows"], True
    except Exception as e:  # noqa: BLE001 - nothing fails for this file
        _LOGGER.debug("the kept catalogue was not read: %s", type(e).__name__)
    if came:
        # All but the VIN each row carries: the rest is the model's.
        new = {"of": of, "rows": [
            {k: v for k, v in row.items() if k != "vin"} for row in rows]}
        if new != kept:
            await _keep_catalogue(hass, entry, new)
    if flags:
        _LOGGER.info(
            "Capability catalog parsed: %d raw entries, %d derived flags%s",
            flags["raw_count"], len(flags) - 1,
            " (an earlier start's)" if old else "")
    return rows, flags, old


# What a flag that says a car does not have something leaves unbuilt, by the end
# of the unique id.
_SEATS = ("driver", "passenger", "rear_left", "rear_right")
_NOT_FITTED: dict[str, tuple[str, ...]] = {
    "sunroof.enabled": ("_cover_sunroof",),
    "sunshade.enabled": ("_cover_sunshade",),
    "seat.heat.enabled": tuple(f"_sel_seat_heat_{seat}" for seat in _SEATS),
    "seat.vent.enabled": tuple(f"_sel_seat_vent_{seat}" for seat in _SEATS),
}


def _purge_unserved_entities(hass: HomeAssistant, entry: ConfigEntry, api: Any,
                             capabilities: dict | None = None) -> int:
    """Remove this entry's entities that its api cannot feed or send for, or
    that control what the car does not have.

    The platforms no longer create them (see helpers.api_serves), but one
    created by an earlier version would otherwise stay on the device page as
    "no longer provided" until its owner deleted it by hand (#88). Per entry,
    and keyed on the api rather than listed in _OBSOLETE_UNIQUE_ID_PATTERNS:
    that list is global, and these are working entities on every car whose
    api serves them.

    The three Scheduled-trip sensors read charge-server slot 4, so they go
    with the schedule where there is no charge-server - and on a car whose
    catalogue says its slot 4 is the 1.0 shape nobody has decoded (#72),
    where the sensors are not built and Battery Temperature Maintenance, built
    there by earlier versions from a status flag, would otherwise linger.

    The sunroof, the shade and the seats go by the flags that keep the
    platforms from building them (capabilities.parse, #63). Proximity Lock and
    its settings are there while a phone is chosen for them."""
    gone: list[str] = []
    if not api_serves(api, "charge_server"):
        gone += ["_sw_scheduled_charging", "_time_scheduled_charging_start",
                 "_time_scheduled_charging_end", *_TRIP_SENSORS]
    elif (capabilities or {}).get("scheduled_trip.enabled") is False:
        gone += _TRIP_SENSORS
    if not api_can_send(api, SERVICE_PARKING_COMFORT):
        gone.append("_sw_parking_comfort")
    if not entry.options.get(CONF_PROXIMITY_PHONES):
        gone += ["_sw_proximity_lock", "_sw_proximity_at_home", "_num_proximity_radius",
                 "_sel_proximity_mode", "_time_proximity_from", "_time_proximity_until"]
    for flag, ids in _NOT_FITTED.items():
        if (capabilities or {}).get(flag) is False:
            gone += ids
    if not gone:
        return 0
    registry = er.async_get(hass)
    stale = [
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.unique_id.endswith(tuple(gone))
    ]
    for entity_id in stale:
        registry.async_remove(entity_id)
    if stale:
        _LOGGER.info("Removed %d entities this car, or this platform, does not have: %s",
                     len(stale), stale)
    return len(stale)


def _refresh_device_name(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Push the resolved friendly name into the device registry so the UI
    updates when the user renames the vehicle on iOS or when v1 entries
    self-heal their metadata."""
    device_registry = dr.async_get(hass)
    vin = entry.data.get(CONF_VIN)
    if not vin:
        return
    # Home Assistant 2027.8 removes the registry-wide lookup: an identifier is
    # no longer unique across config entries, so the replacement is scoped to
    # the entry that owns the device - which is the right lookup here anyway,
    # since this entry created it. The new method does not exist on every
    # version this integration supports (the HACS floor is 2024.12, and 2026.7
    # still ships only the old one), so ask the registry for it rather than
    # importing it and failing to load on anything older.
    by_identifier = getattr(device_registry, "async_get_device_by_identifier", None)
    if by_identifier is not None:
        device = by_identifier((DOMAIN, vin), entry.entry_id)
    else:
        device = device_registry.async_get_device(identifiers={(DOMAIN, vin)})
    if device is None:
        return
    new_name = _resolve_device_name(entry.data)
    if device.name != new_name and not device.name_by_user:
        device_registry.async_update_device(device.id, name=new_name)
        _LOGGER.info("Updated device name: %r → %r", device.name, new_name)


# --- Efficient polling ------------------------------------------------------
# The Geely backend allows only ONE active session per account, so every poll
# briefly logs the phone app out. Polling is kept as light as possible: few
# calls per cycle and long intervals whenever nothing changes. The user picks a
# profile (Eco / Normal / Live) at setup; see POLL_PROFILES in const.py.
_QUIET_HOURS = range(0, 6)       # local 00:00-05:59 → back off to the cap


# What the car calls a running drive system. Mirrors sensor._ENGINE_STATE_MAP's
# "Running" side, including the plain numeric form some trims send.
_ENGINE_RUNNING = frozenset({"engine_running", "running", "on", "1", "true"})

# A car that reports itself running forever - a stuck flag, a driver sitting
# in the car with the ignition on for an hour - must not pin the poll to its
# fastest interval indefinitely, because every poll signs the owner's phone
# app out. After this many consecutive polls with nothing at all changing,
# the data wins over the flag and the normal back-off resumes.
_STUCK_POLLS = 10


def _odometer(d: dict) -> float | None:
    """The car's cumulative distance, used as proof that it has moved.

    Strictly increasing and present in every payload, which makes it the one
    field that can answer "is the position we hold still where the car is?"
    without asking the car - and asking the car costs a wake.
    """
    if not isinstance(d, dict):
        return None
    add = (d.get("vehicleStatus") or {}).get("additionalVehicleStatus") or {}
    raw = (add.get("maintenanceStatus") or {}).get("odometer")
    try:
        return finite_number(raw)
    except (TypeError, ValueError):
        return None


def _charging_verdict(data: dict, poll_state: dict) -> None:
    """Write the poller's word on charging into the snapshot.

    Entities take only the coordinator, so what the catalogue says about this
    car's connection codes reaches them through the data: on a 1.0-scheme
    car (an E2, #72) code 3 means the cable is in, and `isCharging` or the
    minutes left say whether a charge runs. sensor._is_charging reads the
    verdict first, and the fields alone where a snapshot carries none.
    """
    from .sensor import CHARGING_VERDICT_KEY, charging_from_fields
    if isinstance(data, dict):
        data[CHARGING_VERDICT_KEY] = charging_from_fields(
            data, code_3_is_plugged=bool(poll_state.get("code_3_is_plugged")))


def _poll_flags(d: dict) -> tuple[bool, bool]:
    """(charging, driving) from a status dict, tolerant of missing fields."""
    if not isinstance(d, dict):
        return False, False
    vs = d.get("vehicleStatus") or {}
    basic = vs.get("basicVehicleStatus") or {}
    # The composite from sensor.py: DC fast charge can hold
    # statusOfChargerConnection at 1 for a whole session (#10), and a car
    # mid-fast-charge is exactly when polling should stay fast.
    from .sensor import _is_charging
    charging = _is_charging(d)
    # A speed the car disowns is not motion. #51 taught the sensor to publish
    # unknown when speedValidity is false; this is the other half the issue
    # (#44) called out, and the one with teeth: _poll_flags reads the raw
    # field, so a stale non-zero reading would hold the FAST poll interval on
    # a parked car and - through the card's driving lock, which follows the
    # same composite - grey out every button with a "Driving" banner.
    if speed_is_stale(basic):
        moving = False
    else:
        try:
            moving = finite_number(basic.get("speed")) > 0
        except (TypeError, ValueError):
            moving = False
    # Speed legitimately reads 0 while a trip is under way - every red light,
    # every queue - and treating that as "parked" cost the fast interval at
    # the exact moment live data matters most (#21). The ignition/ready state
    # stays on through those stops, so a running car counts as driving even
    # at a standstill. On a trim that never reports it this reduces to the
    # old speed test.
    # The new platform reports "engine-running" (hyphen); the legacy set uses
    # "engine_running". Normalise so the ready/running state matches on both -
    # without this a moving car whose speed momentarily reads 0 flips to parked.
    engine = str(basic.get("engineStatus", "")).strip().lower().replace("-", "_")
    running = engine in _ENGINE_RUNNING
    return charging, (moving or running)


def _poll_signature(d: dict) -> tuple:
    """Small tuple of the fields that matter for 'did anything change?'."""
    vs = (d or {}).get("vehicleStatus") or {}
    add = vs.get("additionalVehicleStatus") or {}
    ev = add.get("electricVehicleStatus") or {}
    safe = add.get("drivingSafetyStatus") or {}
    basic = vs.get("basicVehicleStatus") or {}
    maint = add.get("maintenanceStatus") or {}
    return (
        ev.get("chargeLevel"), ev.get("distanceToEmptyOnBatteryOnly"),
        ev.get("statusOfChargerConnection"), safe.get("centralLockingStatus"),
        basic.get("speed"),
        # The odometer advances only when the car actually moved between two
        # polls - the one signal a standstill sample cannot fake (#21). Its
        # presence here means any real movement resets the idle streak, even
        # on a trim that never reports an engine state. It lives under
        # maintenanceStatus, not with the other driving fields.
        maint.get("odometer"),
        # A DC session moves this one cleanly - 0 to 3 at plug-in, back at
        # unplug, "with no noise" in the #10 log - so without it a fast charge
        # can look like an idle car and slow its own polling down.
        #
        # Its companion dcChargeIAct is deliberately NOT here, though it was
        # for a day. The same log records the pack current wandering while
        # DISCONNECTED - 1.6 A drifting, with a 412 A single-sample spike - and
        # a field that changes on a parked car resets the idle streak on every
        # poll, which pins the interval at base and stops the back-off ever
        # reaching the cap. That back-off is what spares the owner's phone-app
        # session, so noise must stay out of this tuple.
        ev.get("dcDcConnectStatus"),
    )


def _adaptive_interval(data: dict, idle_streak: int, profile: dict) -> timedelta:
    """Pick the next poll interval for the chosen profile.

    - charging or driving  → the profile's FAST interval (live when it matters)
    - quiet hours & parked → the profile's idle cap (near-silent overnight)
    - otherwise            → exponential back-off from base up to cap, the
      longer nothing changes. This slashes the number of sessions we open
      (and phone-app logouts) when the car just sits parked.
    """
    charging, driving = _poll_flags(data)
    if charging or (driving and idle_streak < _STUCK_POLLS):
        return timedelta(seconds=profile["fast"])
    if driving:
        # The stuck guard has tripped while the car still says it is running.
        # Stop asking every few seconds - but do not retreat to the parked
        # ladder either, which reaches a quarter of an hour and would put the
        # coordinator back in the hole #21 reported: a frozen backend snapshot
        # during a drive produces an identical signature every poll, so the
        # streak climbs on a car that really is moving. Base interval, held
        # flat, so a thaw is picked up within a minute or two.
        return timedelta(seconds=profile["base"])
    try:
        if dt_util.now().hour in _QUIET_HOURS:
            return timedelta(seconds=profile["cap"])
    except Exception:  # noqa: BLE001
        pass
    secs = min(profile["cap"], profile["base"] * (2 ** min(idle_streak, 4)))
    return timedelta(seconds=secs)


def _x_vin_issue_id(entry: ConfigEntry) -> str:
    return f"x_vin_missing_{entry.entry_id}"


def _x_vin_repair(hass: HomeAssistant, entry: ConfigEntry, *, missing: bool) -> None:
    """Raise, or clear, the Repairs issue for a new-platform entry with no
    x-vin. The issue names the Configure field the token goes in, which is
    the one thing an owner on an uncaptured app build needs to know (#84);
    before it, the only symptom was rapid climate failing with "needs the
    new-platform x-vin" and a catalogue of zero rows in the log.
    """
    if missing:
        ir.async_create_issue(
            hass, DOMAIN, _x_vin_issue_id(entry),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="x_vin_missing",
            translation_placeholders={"name": _resolve_device_name(entry.data)},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, _x_vin_issue_id(entry))


# "The vehicle corresponding to the VIN does not exist": what the existing
# backend answers of a car that moved to the new Geely app (#53).
_CAR_UNKNOWN = "8060"


def _car_unknown_issue_id(entry: ConfigEntry) -> str:
    return f"car_unknown_{entry.entry_id}"


def _car_unknown_repair(hass: HomeAssistant, entry: ConfigEntry, *, unknown: bool) -> None:
    """Raise, or clear, the Repairs issue for a car the existing backend no
    longer knows. Its entities go unavailable and the log gives a code; what
    brings them back, Reconfigure and the other platform, is said here."""
    if unknown:
        ir.async_create_issue(
            hass, DOMAIN, _car_unknown_issue_id(entry),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="car_unknown",
            translation_placeholders={"name": _resolve_device_name(entry.data)},
            # The README's answer to the same car at the sign-in, which links
            # what a European account needs.
            learn_more_url="https://github.com/YossiKon/geely-connect"
                           "#the-code-is-accepted-but-the-vehicle-is-not-found",
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, _car_unknown_issue_id(entry))


def _server(data) -> tuple:
    """The platform and the server a stored session belongs to."""
    return (data.get(CONF_PLATFORM, DEFAULT_PLATFORM),
            data.get(CONF_ZEEKR_REGION, DEFAULT_ZEEKR_REGION))


def _keep_phones_by_id(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """v1.72.0 kept Proximity Lock's phones by their entity ids: a renamed one was
    not heard of again, and another phone could come by the name. Written before
    the update listener is registered, so it reloads nothing."""
    phones = entry.options.get(CONF_PROXIMITY_PHONES)
    if phones and (by_id := by_registry_id(hass, phones)) != phones:
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_PROXIMITY_PHONES: by_id})


_SESSION_KEYS = (CONF_ACCESS_TOKEN, CONF_REFRESH_TOKEN, CONF_SESSION_USER_ID)


def _forget_session(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Where the session is not renewed with its refresh token, nothing of one
    stays in the entry: its owner had that ticked before, or tried its branch."""
    if not in_beta(entry, CONF_SESSION_RENEWAL) and any(key in entry.data for key in _SESSION_KEYS):
        hass.config_entries.async_update_entry(entry, data={
            key: value for key, value in entry.data.items() if key not in _SESSION_KEYS})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Geely (international) from a config entry."""
    await cards.async_register_cards(hass)
    if entry.data.get(CONF_PLATFORM, DEFAULT_PLATFORM) != PLATFORM_ZEEKR:
        # New-platform entries carry their own vehicle metadata (fetched by
        # the zeekr flow); the legacy heal call would fail against the new
        # backend's tokens and only add log noise.
        await _maybe_refetch_vehicle_metadata(hass, entry)
    _purge_obsolete_entities(hass, entry)
    _refresh_device_name(hass, entry)
    _keep_phones_by_id(hass, entry)
    _forget_session(hass, entry)
    began_with = dict(entry.options)

    d = entry.data
    series_code = (
        d.get(CONF_VEHICLE_MODEL_CODE)
        or d.get(CONF_VEHICLE_SERIES)
        or VEHICLE_SERIES
    )

    if d.get(CONF_PLATFORM, DEFAULT_PLATFORM) == PLATFORM_ZEEKR:
        # The entry is where this notice sends its owner, so it comes down
        # here, whatever the first read on this platform answers.
        _car_unknown_repair(hass, entry, unknown=False)
        # New Geely EM platform: token auth, no per-device mTLS cert. The
        # adapter presents the same api surface the coordinator and entity
        # platforms call; endpoints the new backend has not been verified on
        # yet raise cleanly and are carried forward by the coordinator.
        #
        # password_decrypt reads secrets.yaml (and may run AES-GCM), so it goes
        # to the executor - a blocking file read on the event loop is exactly
        # what Home Assistant now warns about.
        stored = d.get(CONF_ZEEKR_PASSWORD) or ""
        zeekr_password = await hass.async_add_executor_job(
            password_decrypt, hass, stored)
        # Kept in the clear, with a key in secrets.yaml by now: encrypted
        # here, once. Like the x-vin below, which is stored with the rest of
        # `d`, it is written before the update listener is registered, so it
        # reloads nothing, and not over an entry that changed meanwhile.
        sealed = await hass.async_add_executor_job(password_seal, hass, stored)
        if sealed and entry.data is d:
            hass.config_entries.async_update_entry(
                entry, data={**d, CONF_ZEEKR_PASSWORD: sealed})
            d = entry.data
            _LOGGER.warning(
                "the stored account password was in plain text; it is encrypted "
                "now, with the key in secrets.yaml. A backup made before this "
                "still holds it in plain text")
        try:
            profile = await hass.async_add_executor_job(
                load_region_profile, hass.config.path(""),
                d.get(CONF_ZEEKR_REGION, DEFAULT_ZEEKR_REGION))
        except RegionKeysError as exc:
            raise ConfigEntryNotReady(str(exc)) from None
        api = ZeekrAdapter(
            profile=profile,
            email=d.get(CONF_EMAIL) or "",
            vin=d[CONF_VIN],
            user_id=d[CONF_USER_ID],
            access_token=d[CONF_ZEEKR_ACCESS_TOKEN],
            refresh_token=d.get(CONF_ZEEKR_REFRESH_TOKEN) or "",
            hf_token=d.get(CONF_ZEEKR_HF_TOKEN) or "",
            vehicle_model=series_code,
            password=zeekr_password,
            country_code=d.get(CONF_COUNTRY_CODE) or DEFAULT_COUNTRY_CODE,
            # time_zone can be None on a freshly-configured HA; it is written
            # unconditionally into the x-timezone header, where None would make
            # http.client raise on every HF request.
            timezone=hass.config.time_zone or "UTC",
            hf_expiry=int(d.get(CONF_ZEEKR_HF_EXPIRY) or 0),
            # Options win over entry data so the token can be pasted or
            # corrected from Configure without re-adding the integration.
            enc_vin=(entry.options.get(CONF_ZEEKR_ENC_VIN)
                     or d.get(CONF_ZEEKR_ENC_VIN) or ""),
        )
        # The x-vin, derived again at every start while the entry has none.
        # The flow derives it once at setup and stores "" when no known app
        # build matches - which is what an owner on an uncaptured build (iOS,
        # #84) got, silently, and nothing ever tried again: a key pair added
        # in a later release could only reach them by removing and re-adding
        # the entry. Now a restart is enough. Before the first refresh, so the
        # status read and the catalogue take the new-gateway path in this
        # same setup; persisted into the entry before the update listener
        # below is registered, so the write reloads nothing. A dead session
        # is not a missing key: the probe raises for that, and it is left to
        # the first refresh, which raises the re-auth prompt if it is real.
        if api.enc_vin:
            _x_vin_repair(hass, entry, missing=False)
        else:
            derived = None
            try:
                derived = await hass.async_add_executor_job(api.probe_x_vin, d[CONF_VIN])
            except GeelyAuthError as e:
                _LOGGER.debug("x-vin derivation skipped, the session needs "
                              "re-authentication: %s", api.without_secrets(e))
            except Exception as e:  # noqa: BLE001 - derivation is best-effort only
                _LOGGER.debug("x-vin derivation failed at setup: %s",
                              api.without_secrets(e))
            if derived:
                api.adopt_enc_vin(derived)
                # Not over an entry that changed since this start read it:
                # a sign-in that ended while the gateway was asked wrote
                # its session there, and has the entry set up again.
                if entry.data is d:
                    hass.config_entries.async_update_entry(
                        entry, data={**d, CONF_ZEEKR_ENC_VIN: derived})
                    _LOGGER.info("derived a working new-platform x-vin for this "
                                 "vehicle at setup; stored in the entry")
                _x_vin_repair(hass, entry, missing=False)
            elif derived == "":
                # A car the new gateway turns away (079001) has, on the cars
                # seen so far, no token to paste: the app reads it by its plain
                # VIN (#106). The issue would ask for one, and an earlier
                # release raised it for exactly these cars, so it comes down.
                # So it does for a car the new gateway's garage does not hold:
                # no key can be missing for it either. A garage that could not
                # be read, or whose answer cannot tell, keeps the issue.
                missing = not api.car_refused
                if missing:
                    unread = ""
                    try:
                        listed = await hass.async_add_executor_job(
                            api.new_gateway_lists_vehicle)
                    except Exception as e:  # noqa: BLE001 - keep it on doubt
                        listed, unread = None, type(e).__name__
                        _LOGGER.debug("new-gateway vehicle list failed: %s",
                                      api.without_secrets(e))
                    else:
                        if listed is None:
                            unread = "unreadable answer"
                    missing = listed is not False
                    # The advice the probe used to give at every start, given
                    # here instead: a pasted token on a car the garage does not
                    # list turns every read into 079001, and while the garage
                    # cannot be read, nobody knows yet which kind of car this is.
                    summary = api.probe_summary
                    if not missing:
                        _LOGGER.info("the new gateway does not list this "
                                     "vehicle; it stays on the old route and "
                                     "needs no vehicle token")
                    elif not summary:
                        _LOGGER.debug("x-vin derivation tried no app build "
                                      "(no new-platform session to ask on)")
                    elif unread:
                        _LOGGER.warning(
                            "x-vin auto-derivation: none of the known app "
                            "builds matched this vehicle (%s), and the new "
                            "gateway's vehicle list did not show whether it "
                            "holds this car (%s), so it is not known yet whether "
                            "a vehicle token is missing; both are checked again "
                            "at every start", summary, unread)
                    else:
                        _LOGGER.warning(
                            "x-vin auto-derivation: none of the known app "
                            "builds matched this vehicle (%s). Paste the token "
                            "from your app under Configure -> Vehicle token; the "
                            "derivation is retried at every start, so a release "
                            "that adds your build fixes this by itself", summary)
                _x_vin_repair(hass, entry, missing=missing)
    else:
        # The x-vin Repairs issue is about the new platform, but it is keyed
        # on the entry, and an entry reconfigured back to this backend keeps
        # its id. Left alone, the issue raised while it was a Geely EM entry
        # stays up and asks its owner to paste a token this backend never
        # reads (#84).
        _x_vin_repair(hass, entry, missing=False)
        # An entry that visited the new platform and came back has no legacy
        # credentials: going there drops them (they are dead on a migrated
        # account), and the return trip restored only the session token. The
        # code below used to index them, so setup died on
        # `KeyError: 'device_id'` inside async_setup_entry - which Home
        # Assistant can only show as a traceback against an entry that will
        # never load, with no button on it. The owner who hit it got out by
        # restoring the whole instance from a backup (#81). Asking for
        # re-authentication instead puts the remedy in the UI, and the flow
        # now re-provisions the missing half when it sees this state.
        missing = [k for k in (CONF_USER_ID, CONF_CIDPSSO_TOKEN, CONF_DEVICE_ID,
                               CONF_CERT_PATH, CONF_KEY_PATH) if not d.get(k)]
        if missing:
            raise ConfigEntryAuthFailed(
                "this vehicle has no credentials for the original Geely "
                f"backend (missing {', '.join(missing)}) - re-authenticate to "
                "provision them again"
            )
        # Entries created before regions were tracked carry no CONF_REGION and
        # resolve to EU, which is the backend they were provisioned against.
        # An area whose app credentials the owner supplies (#105) reads them
        # from the local file at every setup; they are never in the entry, so
        # a missing file waits rather than signing for another region.
        region = str(d.get(CONF_REGION) or "").upper()
        if region in LOCAL_KEY_REGIONS:
            try:
                backend = await hass.async_add_executor_job(
                    load_region_backend, hass.config.path(""), region)
            except LocalRegionKeysError as exc:
                raise ConfigEntryNotReady(str(exc)) from None
        else:
            backend = region_config(d.get(CONF_REGION))
        api = GeelyApi(
            app_id=backend["app_id"],
            app_secret=backend["app_secret"],
            user_id=d[CONF_USER_ID],
            vin=d[CONF_VIN],
            cidpsso_token=d[CONF_CIDPSSO_TOKEN],
            client_id=CLIENT_ID,
            vehicle_series=series_code,
            vehicle_model=series_code,
            device_id=d[CONF_DEVICE_ID],
            cert_path=d[CONF_CERT_PATH],
            key_path=d[CONF_KEY_PATH],
            control_host=backend["control_host"],
            email=d.get(CONF_EMAIL),
            mint_host=backend.get("mint_host"),
            renews=in_beta(entry, CONF_SESSION_RENEWAL),
            access_token=d.get(CONF_ACCESS_TOKEN),
            refresh_token=d.get(CONF_REFRESH_TOKEN),
            session_user_id=d.get(CONF_SESSION_USER_ID),
            session_trail=hass.data.setdefault(SESSION_TRAILS, {}).setdefault(
                entry.entry_id, {}),
        )

    _SUCCESS_CODES = SUCCESS_CODES

    # Transient network errors that warrant retry rather than failing the poll.
    # gaierror = DNS lookup failure (Errno -3 EAI_AGAIN); the rest are typical
    # cloud-API transient hiccups.
    _TRANSIENT_EXC = (socket.gaierror, ConnectionError, TimeoutError, OSError)

    async def _call_with_retry(func, *args, attempts=3, delay=2.0):
        """Run an executor job with retry on transient network errors. Auth
        failures bubble immediately; non-transient exceptions also bubble."""
        last_exc: Exception | None = None
        for i in range(attempts):
            try:
                return await hass.async_add_executor_job(func, *args)
            except GeelyAuthError:
                raise
            except _TRANSIENT_EXC as e:
                last_exc = e
                _LOGGER.debug("transient %s on %s (attempt %d/%d): %s",
                              type(e).__name__, getattr(func, "__name__", "?"),
                              i + 1, attempts, api.without_secrets(e))
                if i + 1 < attempts:
                    await asyncio.sleep(delay)
        assert last_exc is not None
        raise last_exc

    # Retain general entity availability for two failed polls. Contact outcome
    # and age are independent of this grace, including at Eco's long interval.
    _FAILURE_TOLERANCE = 2
    fail_state = {"consecutive": 0, "empty": 0, "since": 0.0}

    def _missed(prev: dict, why: str, *, empty: bool = False) -> dict:
        """A poll that brought no reading of the car: `prev`, the snapshot
        before it, stands for two of them in a row, and the next one fails the
        update. A failed update stays one - after a dead sign-in `prev` can be
        days old. `why` goes into the log, so it comes scrubbed."""
        if not fail_state["consecutive"]:
            fail_state["since"] = monotonic()
        fail_state["consecutive"] += 1
        fail_state["empty"] = fail_state["empty"] + 1 if empty else 0
        _follow_interval(None)
        if (prev and coordinator.last_update_success
                and fail_state["consecutive"] <= _FAILURE_TOLERANCE):
            coordinator.geely_status_success = False
            _LOGGER.warning(
                "vehicle_status failed (%d/%d consecutive); reusing last "
                "snapshot: %s", fail_state["consecutive"], _FAILURE_TOLERANCE, why)
            return prev
        # `from None`: a chained error carries its raw text into the
        # traceback Home Assistant prints at debug.
        raise UpdateFailed(f"vehicle_status: {why}") from None

    async def _wake() -> None:
        """Ask the car for a new position."""
        try:
            await _call_with_retry(api.request_position_refresh)
        except GeelyAuthError as e:
            raise ConfigEntryAuthFailed(api.without_secrets(e)) from e
        except GeelyTLSPinError as e:
            # A pin failure means the server key changed - an active
            # MITM or a legitimate rotation. Never hide it at DEBUG.
            _LOGGER.error("position refresh: TLS pin check failed: %s",
                          api.without_secrets(e))
        except Exception as e:  # noqa: BLE001
            _LOGGER.debug("position-refresh PAI non-fatal failure: %s",
                          api.without_secrets(e))

    # Efficient-polling state: cycle counter, idle streak, last-change signature.
    # `charge_slot` is the charge-server slot the schedule lives in: 6, until
    # the catalogue says 2 (an E2, #72) - read after the first refresh.
    # `read_trip` is whether slot 4, the scheduled trip, is read: until the
    # catalogue says the car speaks its 1.0 scheme, where that slot answers
    # in another shape (#72).
    # `code_3_is_plugged` is the catalogue's word that this car reports
    # connection code 3 whenever the cable is in (an E2, #72) - set after the
    # first refresh like the two above, and read by _charging_verdict.
    poll_state = {"cycle": 0, "idle": 0, "sig": None, "fix_odo": None,
                  "charge_slot": "6", "read_trip": True,
                  "code_3_is_plugged": False, "car_unknown": None}
    # Chosen polling profile (Eco / Normal / Live) from setup.
    profile = POLL_PROFILES.get(
        # Options win over data: the polling mode can be changed after setup.
        entry.options.get(CONF_POLL_MODE)
        or entry.data.get(CONF_POLL_MODE, DEFAULT_POLL_MODE),
        POLL_PROFILES[DEFAULT_POLL_MODE]
    )
    _SECONDARY_EVERY = profile["secondary_every"]
    _POSITION_EVERY = profile["position_every"]
    # Manual mode: no timer. The coordinator still refreshes on demand - the
    # Refresh Data button, homeassistant.update_entity, and the automatic
    # post-command polls - it just never starts one by itself.
    _MANUAL = bool(profile.get("manual"))

    def _follow_interval(data: dict | None) -> None:
        """Let the poll interval follow a snapshot; or, where a poll brought
        none, the time since the first of them: a tenth of it, up to the
        profile's cap. A car last seen on the road or on the charger was asked
        for every half a minute, three requests each, for as long as Geely's
        server was away. coordinator.update_interval is HA's; if setting it
        ever raises, the data must still reach the entities, so the setter is
        never allowed to take a poll down."""
        if _MANUAL:
            return
        try:
            if data is None:
                long = timedelta(seconds=min(profile["cap"], (monotonic() - fail_state["since"]) / 10))
                coordinator.update_interval = max(coordinator.update_interval, long)
                return
            coordinator.update_interval = _adaptive_interval(data, poll_state["idle"], profile)
        except Exception:  # noqa: BLE001
            pass

    def _session_in(data) -> tuple:
        return tuple(data.get(key) or "" for key in _SESSION_KEYS)

    # The session this setup began with, or put into the entry since, and
    # whether the setup is through.
    kept_session = {"now": _session_in(d), "through": False}

    def _keep_session(session: tuple[str, str, str]) -> None:
        """Write the original platform's renewed JWT, refresh token and the
        user id they were issued to into the entry (#101), so a restart renews
        with them instead of spending the cidpsso token. Only a changed
        session is written, flagged so the update listener skips its reload.

        Not into an entry that was removed while the call was out, one that was
        signed in again, or one that runs on another client by now. One that
        was only unloaded keeps it, unless a newer session is in it: the next
        start needs it, for the server takes the refresh token with the newest
        JWT alone."""
        held = _session_in(entry.data)
        if session == held:
            return
        bundle = hass.data.get(DOMAIN, {}).get(entry.entry_id)
        # While this setup is under way its client is the newest there is. The
        # one before it can still put a renewal of its own in on the way out.
        ours = (bundle.get("api") is api if isinstance(bundle, dict)
                else not kept_session["through"] or held == kept_session["now"])
        if (not ours or hass.config_entries.async_get_entry(entry.entry_id) is not entry
                or entry.data.get(CONF_CIDPSSO_TOKEN) != d.get(CONF_CIDPSSO_TOKEN)):
            _LOGGER.debug("session renewed; the entry has moved on without it")
            return
        new_data = dict(entry.data)
        new_data.update(zip(_SESSION_KEYS, session))
        if isinstance(bundle, dict):
            bundle["_skip_reload_once"] = True
        hass.config_entries.async_update_entry(entry, data=new_data)
        kept_session["now"] = session
        _LOGGER.debug("session renewed; entry updated")

    def _session_renewed(session: tuple[str, str, str]) -> None:
        """On the thread that renewed it: a poll's, the timer's, a press's or a
        diagnostics report's, after which no poll may follow for hours."""
        with contextlib.suppress(RuntimeError):      # the loop is closed
            # In a function of its own: asyncio names what it calls with its
            # arguments, in the line it logs of one that fails or is slow.
            hass.loop.call_soon_threadsafe(lambda: _keep_session(session))

    api.on_renewed = _session_renewed                # a Geely EM adapter never calls it

    async def _async_update():
        poll_state["cycle"] += 1
        cyc = poll_state["cycle"]
        prev = coordinator.data if coordinator is not None else None
        prev = prev if isinstance(prev, dict) else {}
        was_charging, was_driving = _poll_flags(prev)

        # Position wake (PAI) reaches the car and spends its 12 V, so it fires
        # only when the fix we hold could be wrong: while driving (the map
        # follows the car), on the first poll after a drive ends (`was_driving`
        # reads the PREVIOUS snapshot, so parking still takes one last fix -
        # where the car is parked is the reading an owner wants), when the
        # odometer has moved since the last fix (a trip that began and ended
        # inside one parked back-off window, speed zero on both sides), or on
        # Refresh Data. It deliberately no longer fires on a bare timer: an
        # odometer that has not moved is the car saying it is where it was, so a
        # car parked for a fortnight is never woken. Movement without driving -
        # towed, shipped - changes no odometer; Refresh Data covers that.
        forced = poll_state.get("force_secondary", False)
        prev_odo, fix_odo = _odometer(prev), poll_state["fix_odo"]
        have_proof = prev_odo is not None and fix_odo is not None
        moved = have_proof and prev_odo > fix_odo
        # The timer survives only for a car whose odometer we cannot read -
        # then nothing is proven and the old cadence stands exactly as before,
        # so no car loses coverage by this change. It also carries the very
        # first cycle, when there is no previous snapshot to compare.
        timer_due = (not have_proof) and ((cyc - 1) % _POSITION_EVERY == 0)
        # One press, one wake. The press itself can stay pending - it waits for
        # the state block, so a failed fetch does not swallow it - but each poll
        # it waits through used to wake the car again. A car whose state block
        # never arrived was woken on every poll until a restart (#88), and each
        # wake spends the 12 V battery a parked car lives on (#95).
        force_wake = forced and not poll_state.get("force_woke", False)
        # Nor is it woken for a server that does not answer. What calls for a
        # wake is the last snapshot, which stands until there is another: a
        # car on the road in it was woken at every poll of an outage, long
        # after it had parked. The wake waits until the car has been read. The
        # timer does not go by the snapshot, and keeps its time.
        due = was_driving or moved
        waits = due and fail_state["consecutive"] > 0
        woke = force_wake or timer_due or (due and not waits)
        if force_wake:
            poll_state["force_woke"] = True
        if woke:
            await _wake()

        # Primary status - the one call we always make.
        try:
            resp = await _call_with_retry(api.vehicle_status)
        except GeelyAuthError as e:
            raise ConfigEntryAuthFailed(api.without_secrets(e)) from e
        except Exception as e:  # noqa: BLE001
            return _missed(prev, api.without_secrets(e))
        code = resp.get("code")
        data = resp.get("data")
        has_car = isinstance(data, dict) and bool(data.get("vehicleStatus"))
        # No code and no data is no answer of Geely's: a server on the way
        # that says it is down says so in JSON of its own. Taken for a good
        # read, it turned every reading unknown with Connected on, and at a
        # start it decided which entities the car has.
        refused = code not in _SUCCESS_CODES or (
            code is None and not isinstance(data, dict))
        # Said once per change. The first read of the car after a start takes
        # down one that an earlier start left.
        unknown = (str(code) == _CAR_UNKNOWN
                   and entry.data.get(CONF_PLATFORM, DEFAULT_PLATFORM) != PLATFORM_ZEEKR)
        if poll_state["car_unknown"] is not unknown and (unknown or has_car):
            _car_unknown_repair(hass, entry, unknown=unknown)
            poll_state["car_unknown"] = unknown
        if refused:
            # The gateway's own words, handed back as data: no client scrubbed
            # them on the way, nor cut them short. The existing one calls them
            # `message`, the new one `msg`, and a server's own page `error`.
            # They are masked as they came: quoted in the line, what they hold
            # escaped is escaped once more, which the masking does not match.
            msg = resp.get("message") or resp.get("msg") or resp.get("error")
            if msg is not None:
                msg = api.without_secrets(msg if isinstance(msg, str) else redact(msg))
            return _missed(prev, api.without_secrets(
                f"code={code!r} keys={sorted(resp.keys())} msg={msg!r}"))
        if not isinstance(data, dict):
            _LOGGER.debug("vehicle_status returned non-dict data: top-level=%s",
                          api.without_secrets(redact(resp)))
            data = {}
        # Accepted, and no car in it. After a snapshot that had one, two such
        # answers in a row count as failed reads. The third is what the server
        # has, and the car's controls stay with it.
        if (not has_car and prev.get("vehicleStatus")
                and fail_state["empty"] < _FAILURE_TOLERANCE):
            return _missed(prev, api.without_secrets(
                f"code={code!r} and no reading of the car in the answer"), empty=True)
        coordinator.geely_status_success = True
        coordinator.geely_last_successful_contact = dt_util.utcnow()

        # The car is read again. The wake that waited goes out now, and the
        # next poll reads what it brought, as after any drive.
        if waits and has_car and not woke:
            woke = True
            await _wake()

        # The zeekr adapter renews the old-platform HF JWT silently from the
        # stored password; persist the refreshed token + expiry so the next
        # setup starts from the fresh session (and the 2-day cycle repeats
        # without any user action). The same login re-mints the new-platform
        # access and refresh tokens, and the entry kept the pair from setup:
        # a restart loaded tokens HA had itself replaced.
        renewed = getattr(api, "take_renewed_session", None)
        if renewed is not None:
            hf_token, hf_expiry, access_token, refresh_token = (
                renewed() or ("", 0, "", ""))
            # Not into an entry that a sign-in moved to another server while
            # this read was out: there the session is of no use.
            if hf_token and _server(entry.data) == _server(d):
                new_data = dict(entry.data)
                new_data[CONF_ZEEKR_HF_TOKEN] = hf_token
                new_data[CONF_ZEEKR_HF_EXPIRY] = hf_expiry
                # A login that came back without one leaves the stored one be.
                for key, value in ((CONF_ZEEKR_ACCESS_TOKEN, access_token),
                                   (CONF_ZEEKR_REFRESH_TOKEN, refresh_token)):
                    if value:
                        new_data[key] = value
                # This is an internal token refresh, not a reconfiguration.
                # async_update_entry fires the update listener on ANY data
                # change, and that listener reloads the whole integration - so
                # without this guard every ~2-day silent renewal (or any
                # auth-blip renewal) would tear the integration down and rebuild
                # it. Flag the write so the listener skips exactly this reload.
                bucket = hass.data.get(DOMAIN, {}).get(entry.entry_id)
                if isinstance(bucket, dict):
                    bucket["_skip_reload_once"] = True
                hass.config_entries.async_update_entry(entry, data=new_data)
                _LOGGER.info("zeekr: session silently renewed; entry updated")

        # The verdict every reader of this snapshot follows - the flags below,
        # the interval, the Charger Connection label, Charge Complete and the
        # charging power, and the Charging switch on a car that has one.
        _charging_verdict(data, poll_state)
        charging, driving = _poll_flags(data)

        # Secondary endpoints (parking-comfort/sentry flags + scheduled charging)
        # change rarely, so we only fetch them when charging or every Nth cycle;
        # otherwise we carry the previous values forward. This roughly halves the
        # calls per cycle when the car is just parked.
        # Carry the last known values forward FIRST, then overwrite them if a
        # fetch succeeds. Doing it the other way round meant an attempted-but-
        # failed fetch dropped the keys entirely - strictly worse than skipping
        # the call - and because the next cycle reads `prev` from this same
        # damaged snapshot, the loss repaired itself only when a fetch finally
        # succeeded. Parking comfort, scheduled charging and both schedule-time
        # entities read unknown for that whole window.
        if "_state" in prev:
            data["_state"] = prev["_state"]
        if "_scheduled_charging" in prev:
            data["_scheduled_charging"] = prev["_scheduled_charging"]
        if "_scheduled_trip" in prev:
            data["_scheduled_trip"] = prev["_scheduled_trip"]
        schedule_read = None

        # A user pressing Refresh Data means "fetch everything now" - three
        # presses in four otherwise re-fetched nothing but the main status,
        # which made hunting an unmapped field in the _state block a matter
        # of luck (#4).
        # (cyc - 1) % N == 0 rather than cyc % N == 1. The two are identical
        # for every N above one - 1, 5, 9, 13 for N=4 - but n % 1 is always
        # zero and never one, so the old shape was permanently FALSE in Manual
        # mode, whose profile sets both divisors to 1 precisely to mean
        # "fetch everything on every sync". Manual users got no vehicle-state
        # block and no position at all, and the const.py comment promising the
        # opposite made it invisible.
        # `forced` was read before the position wake above; not re-read here so
        # one press means one consistent answer across both gates.
        # An api that cannot serve an endpoint is not asked for it (#88): the
        # new platform raised on both, on every charging poll.
        serves_state = api_serves(api, "state")
        # This poll's own read of the block - what spends a Refresh press below.
        state_read = False
        # A press on a switch whose state lives in this block asks for it on
        # every poll until the refresh just after its hold (switch.py). Read
        # only every few polls otherwise, the block would hand the switch back
        # the reading from before the press. A read, never a wake.
        state_wanted = monotonic() < poll_state.get("state_until", 0.0)
        secondary_due = (forced or charging or was_charging or state_wanted
                         or (cyc - 1) % _SECONDARY_EVERY == 0)
        if secondary_due or (api_reads_charge_server(api)
                             and schedule_read_due(coordinator, monotonic())):
            if secondary_due and serves_state:
                try:
                    state_resp = await _call_with_retry(api.vehicle_status_state)
                    if state_resp.get("code") in _SUCCESS_CODES and isinstance(state_resp.get("data"), dict):
                        data["_state"] = state_resp["data"]
                        state_read = True
                except GeelyAuthError as e:
                    raise ConfigEntryAuthFailed(api.without_secrets(e)) from e
                except GeelyTLSPinError as e:
                    # A pin failure means the server key changed - an active
                    # MITM or a legitimate rotation. Never hide it at DEBUG.
                    _LOGGER.error("vehicle state fetch: TLS pin check failed: %s",
                                  api.without_secrets(e))
                except Exception as e:  # noqa: BLE001
                    _LOGGER.debug("vehicle_status_state non-fatal failure: %s",
                                  api.without_secrets(e))
            if api_reads_charge_server(api):
                schedule_read_started = monotonic()
                try:
                    sc = await _call_with_retry(api.charge_server_get,
                                                poll_state["charge_slot"])
                    if sc.get("code") in _SUCCESS_CODES and isinstance(sc.get("data"), dict):
                        schedule_read = (sc["data"], schedule_read_started)
                except GeelyTLSPinError as e:
                    # A pin failure means the server key changed - an active
                    # MITM or a legitimate rotation. Never hide it at DEBUG.
                    _LOGGER.error("scheduled-charging fetch: TLS pin check failed: %s",
                                  api.without_secrets(e))
                except Exception as e:  # noqa: BLE001
                    _LOGGER.debug("scheduled-charging fetch non-fatal failure: %s",
                                  api.without_secrets(e))
                if schedule_read is None:
                    schedule_read_missed(coordinator, schedule_read_started, secondary_due)
            # Slot 4, the app's Scheduled trip. Battery Temperature
            # Maintenance lives here as `bw` and nowhere in the status block:
            # an owner switched it off with the weekday schedule armed, and
            # `bw` alone went 1 -> 0 while both *Active flags held (#4).
            # Settings, not activity: read on the timer's cadence and on a
            # Refresh press, not on every poll of a charging car - a plugged-in
            # E2 reports the charging code all day (#72), and that fast path
            # exists for the state block and the charging schedule, which move.
            if (api_reads_charge_server(api) and poll_state["read_trip"]
                    and (forced or (cyc - 1) % _SECONDARY_EVERY == 0)):
                try:
                    st = await _call_with_retry(api.charge_server_get, "4")
                    if st.get("code") in _SUCCESS_CODES and isinstance(st.get("data"), dict):
                        data["_scheduled_trip"] = st["data"]
                except GeelyTLSPinError as e:
                    _LOGGER.error("scheduled-trip fetch: TLS pin check failed: %s",
                                  api.without_secrets(e))
                except Exception as e:  # noqa: BLE001
                    _LOGGER.debug("scheduled-trip fetch non-fatal failure: %s",
                                  api.without_secrets(e))
            # Cleared only by a poll whose own state read worked. Clearing it
            # before the fetch, as this did for a day, meant one failed
            # vehicle-state call silently swallowed the user's Refresh Data
            # press and the next press was needed to try again. Waiting for
            # `_state` to be in `data` did not end that: the last block is
            # carried into `data` before the fetch, so once a car had answered
            # once, a press whose own fetch failed was spent on the old block.
            #
            # Where there is no state block to wait for, the press has had all
            # it can get. Waiting for a read there held the flag up for good
            # after one press, and the flag also wakes the car for a position
            # fix - so every poll from then on woke it (#88).
            #
            # And only by a poll that saw the press: one already running when
            # it came, here for the cycle counter, a charge or a switch's
            # state_until, read `forced` as False and gave the press neither
            # its position fix nor its slot-4 read.
            if forced and (state_read or not serves_state):
                poll_state.pop("force_secondary", None)
                poll_state.pop("force_woke", None)

        fail_state.update(consecutive=0, empty=0)

        # Idle back-off tracking: if parked and nothing meaningful changed, grow
        # the idle streak so the interval stretches out (see _adaptive_interval).
        sig = _poll_signature(data)
        # Counts identical polls whatever the DRIVING flag claims - that is
        # what makes the stuck-flag guard in _adaptive_interval possible. A
        # real drive changes speed, range or the odometer every time, so the
        # streak stays at zero throughout and the fast interval holds.
        #
        # Charging is exempt, and deliberately: near the top of a charge the
        # taper can hold chargeLevel and range still for several polls in a
        # row, so counting those would slow a live charging session - the one
        # thing #10 was about. A charge also ends on its own, unlike a flag
        # that sticks, so it needs no ceiling.
        if not charging and sig == poll_state["sig"]:
            poll_state["idle"] += 1
        else:
            poll_state["idle"] = 0
        poll_state["sig"] = sig
        # Anchor the suppressor to the reading this cycle's fix belongs to, and
        # only once the fresh payload is in hand - reading it from `prev` would
        # anchor to the cycle before and re-fire for one extra wake.
        if woke:
            odo_now = _odometer(data)
            if odo_now is not None:
                poll_state["fix_odo"] = odo_now

        _follow_interval(data)
        # Choose immediately before publication, after the final await: a
        # command accepted during the later trip read patches coordinator.data
        # and must not be replaced with this poll's older charging response.
        if schedule_read is not None:
            schedule_result, schedule_started = schedule_read
            data["_scheduled_charging"] = schedule_read_result(
                coordinator, schedule_result, schedule_started)
        return data

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=DOMAIN,
        config_entry=entry,
        update_method=_async_update,
        # None means "never schedule an update yourself" - manual mode.
        update_interval=None if _MANUAL else timedelta(seconds=profile["base"]),
    )
    coordinator.geely_status_success = False
    coordinator.geely_last_successful_contact = None
    coordinator.geely_in_turn = in_beta(entry, CONF_COMMANDS_IN_TURN)
    await coordinator.async_config_entry_first_refresh()

    # Fetch the per-vehicle capability catalog once at setup. Used by
    # platform setup files to decide which entities to expose.
    raw_catalog, capabilities, catalogue_kept = await _car_catalogue(hass, entry, api)

    # The first refresh read slot 6, before the catalogue could say the car
    # keeps its schedule in slot 2. Read slot 2 now, so the switch does not
    # sit on slot 6's empty answer until the next secondary poll.
    if capabilities.get("scheduled_charging.slot_2"):
        poll_state["charge_slot"] = "2"
        await _read_slot_2_now(hass, api, coordinator, _SUCCESS_CODES)
    # The first refresh read slot 4 too; on a 1.0 car that answer is another
    # shape, so it is dropped rather than read by entities that are not built.
    if capabilities.get("scheduled_trip.enabled") is False:
        poll_state["read_trip"] = False
        (coordinator.data or {}).pop("_scheduled_trip", None)
    # The first refresh also judged charging before the catalogue could say
    # that this car reports connection code 3 with the cable merely in (an
    # E2, #72). Judge that snapshot again now, and let the interval follow,
    # or a plugged idle E2 polls fast and shows charging until the next poll.
    if capabilities.get("charging.code_3_is_plugged"):
        poll_state["code_3_is_plugged"] = True
        _charging_verdict(coordinator.data, poll_state)
        _follow_interval(coordinator.data)

    # What the car is powered by, decided once from the first refresh. Platforms
    # read this rather than each deciding for itself, so a PHEV cannot end up
    # with fuel sensors but no fuel binary sensor.
    verdict = propulsion.classify(d.get(CONF_VEHICLE_POWER_TYPE), coordinator.data)
    _LOGGER.info("Propulsion: %s (%s, tank=%s plug=%s, powerType=%r)",
                 verdict.kind, verdict.source, verdict.has_tank,
                 verdict.has_plug, verdict.declared_raw)

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "api":           api,
        "coordinator":   coordinator,
        "vin":           d[CONF_VIN],
        "device_name":   _resolve_device_name(d),
        "capabilities":  capabilities,
        # The catalog as the server sent it. `capabilities` above is a dozen
        # derived flags, and the parser drops everything it has no rule for -
        # which is how "does this trim advertise a blower level at all?" became
        # unanswerable from a diagnostics report. Kept verbatim so the next
        # question about an unmapped feature can be answered from a file the
        # owner downloads, instead of asking them to capture app traffic.
        "capabilities_raw": raw_catalog,
        "catalogue_kept": catalogue_kept,
        # On a Geely EM entry with a token, `capabilities_raw` is already the
        # translated list, so the codes the translation has no rule for are
        # gone from it; the gateway's own rows go to diagnostics as well, or
        # the first download from a car with vented seats or a sunroof on
        # that route cannot name the codes #63 waits for.
        "capabilities_new_raw": list(getattr(api, "new_catalogue_rows", None) or []),
        "propulsion":    verdict,
        # The platform series code (E245 = EX5, P145 = Starray / EX5 EM-i).
        # Nothing reads it today: it was added for a per-series temperature
        # calibration that was retracted the same day, when a second car of
        # the same platform disproved the constant (#11). Kept because the
        # next question about a model-specific quirk will want it and it costs
        # one dictionary key - but it is not load-bearing, so a reader hunting
        # for its consumer should stop here.
        "series":        series_code,
        # The Refresh Data button sets poll_state["force_secondary"] here so
        # one press fetches the secondary endpoints too, whatever the cycle
        # counter says; a switch whose state is in the vehicle-state block
        # sets poll_state["state_until"] so the polls after its press read it.
        "poll_state":    poll_state,
    }
    kept_session["through"] = True
    _purge_unserved_entities(hass, entry, api, capabilities)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Reload when the options flow changes the polling mode / pressure unit /
    # language, so the new choice takes effect without a restart.
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    if dict(entry.options) != began_with:
        # Set while this setup was under way, before there was a listener for it.
        hass.config_entries.async_schedule_reload(entry.entry_id)
    # A session kept while the platforms were set up marked its write for a
    # listener that was not there yet: the owner's next change would be skipped.
    hass.data[DOMAIN][entry.entry_id].pop("_skip_reload_once", None)

    async def _session_keepalive(_now) -> None:
        """Renew the JWT with its refresh token if due, never the car nor the
        coordinator; a failure is logged and the next poll surfaces it."""
        try:
            await hass.async_add_executor_job(api.keep_session_alive)
        except GeelyTLSPinError as e:
            _LOGGER.error("session keepalive: TLS pin check failed: %s",
                          api.without_secrets(e))
        except Exception as e:  # noqa: BLE001
            _LOGGER.debug("session keepalive failed: %s",
                          api.without_secrets(e))

    # At Super Eco's 2 h cap the session would be renewed only once it had
    # expired (#101); a PUT made then is untested. Each tick checks whether a
    # refresh token is held; there is no timer unless the owner asked for this
    # way of renewing, nor on APAC or Geely EM. Nor does Manual get one,
    # which asks nothing of Geely's server between two presses, or an entry
    # whose owner switched its polling off in Home Assistant: nobody has seen
    # yet whether this renewal signs the phone app out, as a login code does.
    applies = getattr(api, "session_keepalive_applies", None)
    if (applies is not None and applies() and not _MANUAL
            and not getattr(entry, "pref_disable_polling", False)):
        entry.async_on_unload(async_track_time_interval(
            hass, _session_keepalive, _SESSION_KEEPALIVE,
            name="geely_connect session keepalive"))
    _register_debug_service(hass)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    # A silent HF-token refresh writes entry.data (see the coordinator's
    # renewal block) and would otherwise trip this listener into a full reload.
    # That write flags itself; consume the flag and do nothing here, so only
    # real user-driven reconfigurations reload the integration.
    bucket = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if isinstance(bucket, dict) and bucket.pop("_skip_reload_once", False):
        return
    # Turning full exposure off has to clear the entities it created. The
    # sensor platform simply stops adding them, and nothing else removes them,
    # so without this they linger in the registry as ~180 unavailable rows.
    # The migration cannot do it: fresh entries are created at the current
    # VERSION and never run one.
    if not (entry.options.get(CONF_FULL_EXPOSURE)
            or entry.data.get(CONF_FULL_EXPOSURE, False)):
        _purge_raw_exposure_entities(hass, entry)
    await hass.config_entries.async_reload(entry.entry_id)


def _same_vin(held: Any, given: Any) -> bool:
    """Whether two VINs name one car: equal in any letter case. Setup takes
    a VIN that differs only in case for the same car and keeps the entry's
    spelling (#126), so the car's VIN as the app or a garage writes it can
    differ in case from the one the entry holds."""
    return (isinstance(held, str) and isinstance(given, str)
            and held.upper() == given.upper())


def _register_debug_service(hass: HomeAssistant) -> None:
    """Register `geely_connect.fire_control` and `.fire_rapid` once. Idempotent.

    Lets you fire any serviceId+params - or any shape of the compound rapid
    warm/cool body - from Developer Tools → Actions while iterating on
    un-mapped controls. Logs the response at WARNING level so it is visible
    without turning on debug logging, and schedules two polls afterwards so any
    change the command caused lands in the entities.

    Read the entities, not the response: the gateway returns
    `code 1000 / operationResult 1 / "operation succeed"` for any well-formed
    request, including targets the car does not implement. A success here
    means "the server accepted the shape of your request", nothing more.

    Example service-data YAML:
        service_id: RCT
        command: start
        params:
          - {key: temperature, value: "22.5"}
    """
    # Keyed on both names rather than one standing in for the other: they are
    # registered together today, so a guard on a sibling's name would silently
    # skip whichever service is added next.
    if all(hass.services.has_service(DOMAIN, name)
           for name in ("fire_control", "fire_rapid", "set_scheduled_trip")):
        return

    schema = vol.Schema({
        vol.Required("service_id"): cv.string,
        vol.Optional("command", default="start"): cv.string,
        vol.Optional("params", default=list): vol.All(
            cv.ensure_list, [vol.Schema({
                vol.Required("key"): cv.string,
                vol.Required("value"): cv.string,
            })],
        ),
        vol.Optional("vin"): cv.string,
        vol.Optional("latest", default=False): cv.boolean,
    })

    def _target(target_vin: str | None, target_entity: str | None = None) -> tuple[str, dict]:
        """Pick the vehicle a raw service call is aimed at.

        Omitting `vin` is only unambiguous with a single vehicle configured -
        hass.data order is entry-setup order, so picking the first would send a
        lock or window command to whichever car happened to load first, and
        that can change across restarts.

        A VIN no loaded car has is named by its last four characters only,
        in an error Home Assistant logs. A VIN names a car in any letter case
        (_same_vin). Beside an entity, it has to name that entity's car. On
        its own, one written as an entry holds it picks that entry; one held
        only in another case has to be held so by a single entry. Two entries
        made before v1.62.0 can hold one car in two spellings, and taking
        the first of them would be a pick by load order.
        """
        loaded = list((hass.data.get(DOMAIN) or {}).items())
        if not loaded:
            raise ServiceValidationError("No Geely Connect vehicle is loaded")
        if target_entity:
            entity = er.async_get(hass).async_get(target_entity)
            chosen = next((kv for kv in loaded if entity and
                           entity.platform == DOMAIN and entity.config_entry_id == kv[0]), None)
            if chosen is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="invalid_vehicle_entity")
            if target_vin and not _same_vin(chosen[1].get("vin"), target_vin):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="conflicting_vehicle_target")
            return chosen
        if target_vin:
            chosen = next((kv for kv in loaded if kv[1].get("vin") == target_vin), None)
            if chosen is None:
                alike = [kv for kv in loaded if _same_vin(kv[1].get("vin"), target_vin)]
                if len(alike) > 1:
                    raise ServiceValidationError(
                        "vin matches more than one configured vehicle in another "
                        "letter case; give it exactly as one of them holds it"
                    )
                chosen = alike[0] if alike else None
            if chosen is None:
                raise ServiceValidationError(
                    "No configured Geely vehicle with VIN "
                    f"{geely_api._mask_tail(target_vin)}"
                )
            return chosen
        if len(loaded) > 1:
            raise ServiceValidationError(
                "vin is required when more than one vehicle is configured"
            )
        return loaded[0]

    async def _send(entry_id: str, label: str, fn, api: Any) -> dict:
        """Run one blocking API call, surfacing failures the way entities do.

        Swallowing them here made a rejected command look successful, and hid
        an expired session from the reauth flow. An error is quoted through
        the client's without_secrets(), since one raised outside it was never
        scrubbed.
        """
        try:
            return await hass.async_add_executor_job(fn)
        except GeelyControlError as e:
            raise car_refused(e.message, e.code) from e
        except GeelyAuthError as e:
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry:
                entry.async_start_reauth(hass)
            raise HomeAssistantError(
                f"Geely session expired: {api.without_secrets(e)}") from None
        except Exception as e:
            # `from None`, as for UpdateFailed: the chain would print the raw
            # text in the traceback Home Assistant logs at debug.
            raise HomeAssistantError(f"{label} failed: {api.without_secrets(e)}") from None

    def _read_back(bundle: dict) -> None:
        """Poll straight after a probe, twice.

        The gateway answers "operation succeed" to any well-formed request,
        whether or not the target means anything to the car (three candidate
        tailgate commands in #20 returned byte-identical successes, and the
        seat block in #19 came back accepted from a car that ignored it). What
        separates a probe that worked from one the car ignored is whether an
        entity moved, and that needs a fetch - so a probe fired from the sofa
        becomes readable in the entity history instead of requiring someone at
        the car.
        """
        coordinator = bundle.get("coordinator")
        if coordinator is not None:
            schedule_refresh(hass, coordinator, 6, 12)

    async def _handle(call: ServiceCall) -> None:
        sid = call.data["service_id"]
        cmd = call.data.get("command", "start")
        params = call.data.get("params") or []
        entry_id, bundle = _target(call.data.get("vin"))
        # The app's second body shape (`latest: true`, no scheduling block),
        # so far seen only on an E2's frunk request (#72). Passed only when
        # asked for, so the default call keeps its three-argument shape.
        shape = {"latest": True} if call.data.get("latest") else {}
        resp = await _send(entry_id, f"fire_control {sid}", functools.partial(
            bundle["api"].control, sid, params, cmd, **shape), bundle["api"])
        _LOGGER.warning(
            "fire_control %s %s params=%s%s → response=%s",
            sid, cmd, redact(params), " latest=true" if shape else "",
            bundle["api"].without_secrets(redact(resp)),
        )
        _read_back(bundle)

    # The compound bizType=7 body, addressable by hand. `fire_control` cannot
    # reach it - that one speaks the telematics PUT, and this is the
    # charge-server POST - which is why the seat encoding in #19 has stayed a
    # guess: the request that carries it was never variable. bizType is pinned
    # to the rapid body on purpose, because 4 and 6 on the same endpoint write
    # the scheduled-trip and scheduled-charging windows and a malformed probe
    # there would clobber a schedule the owner set. rapid_climate applies
    # `extra` last, so the pin is enforced here, before the call.
    rapid_schema = vol.Schema({
        vol.Required("temp"): cv.string,
        vol.Optional("ac", default=True): cv.boolean,
        vol.Optional("heat_seats", default=list): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("vent_seats", default=list): vol.All(cv.ensure_list, [cv.string]),
        vol.Optional("level", default="3"): cv.string,
        vol.Optional("window_vent", default=False): cv.boolean,
        vol.Optional("extra", default=dict): {cv.string: cv.string},
        vol.Optional("vin"): cv.string,
    })

    async def _handle_rapid(call: ServiceCall) -> None:
        entry_id, bundle = _target(call.data.get("vin"))
        heat = call.data.get("heat_seats") or None
        vent = call.data.get("vent_seats") or None
        level = call.data.get("level", "3")
        extra = call.data.get("extra") or None
        if extra and {str(k).lower() for k in extra} & {"biztype", "command"}:
            raise ServiceValidationError(
                "fire_rapid: 'extra' cannot override bizType or command - on "
                "this endpoint 4 and 6 write the scheduled-trip and "
                "scheduled-charging slots")
        asked = {
            "ac": call.data.get("ac", True),
            "temp": call.data["temp"],
            "heat_seats": heat,
            "vent_seats": vent,
            "vlt": call.data.get("window_vent", False),
            "level": level,
            "extra": extra,
        }
        resp = await _send(entry_id, "fire_rapid", functools.partial(
            bundle["api"].rapid_climate, **asked), bundle["api"])
        # An entry on the new platform sends the app's captured body and
        # nothing more, on either of its routes. This line listed what such an
        # entry left out as if it had gone, and a probe of `extra` that probed
        # nothing read as a car that ignored the field.
        ignored = getattr(bundle["api"], "rapid_ignores", frozenset)()
        unsent = sorted({"vlt": "window_vent"}.get(k, k)
                        for k in ignored if asked.get(k))
        _LOGGER.warning(
            "fire_rapid temp=%s heat=%s vent=%s level=%s extra=%s%s → response=%s",
            call.data["temp"], heat, vent, level, redact(extra),
            (" [NOT sent - this entry's body is the app's captured one: %s]"
             % ", ".join(unsent)) if unsent else "",
            bundle["api"].without_secrets(redact(resp)),
        )
        _read_back(bundle)

    # The app's "Scheduled trip" - the master toggle over Cabin Comfort and
    # Battery Temperature Maintenance - as a service, which is the half of #4
    # that stayed open after the sensor shipped. The write is the app's own
    # captured body (api.scheduled_trip_set); what makes it safe to offer is
    # the order of operations here: slot 4 is READ first and its contents -
    # the departure above all - are sent back as they are, with only the
    # command (and, when given, the departure) changed. No read, no write:
    # a control that invented a departure would silently move the owner's
    # 07:00, which is why this is not a switch. A switch would also need a
    # readable armed state, and the one car read armed and disarmed (#4)
    # splits it in two: `btActive` for the weekly schedule, `btTempActive`
    # for a one-off - read, not written, by the two Scheduled Trip sensors. bizType 4 stays unreachable from fire_rapid for the same
    # reason: there, a malformed probe would clobber the schedule.
    trip_schema = vol.Schema({
        vol.Optional("command", default="start"): vol.In(["start", "stop"]),
        vol.Optional("departure"): cv.datetime,
        vol.Optional("vin"): cv.string,
        vol.Optional("entity_id"): cv.entity_id,
    })

    async def _handle_trip(call: ServiceCall) -> None:
        entry_id, bundle = _target(call.data.get("vin"), call.data.get("entity_id"))
        api = bundle["api"]
        command = call.data.get("command", "start")
        departure = call.data.get("departure")
        # The body below is an EX5's, whose catalogue declares the trip as
        # `booking_travel_2`. An E2 declares `booking_travel_1` instead, and
        # its slot 4 answers {bw: "false", timerId: "0"} - another shape, and a
        # request nobody has captured (#72). Sending it the EX5 body would fill
        # the blanks with defaults and switch Cabin Comfort on unasked.
        if (bundle.get("capabilities") or {}).get("scheduled_trip.enabled") is False:
            raise ServiceValidationError(
                "this car declares its scheduled trip in the 1.0 scheme, whose "
                "request has not been captured; nothing was sent")
        # A platform that reads the trip but cannot write it stops here, before
        # the read, as it did when it could do neither.
        if not api_serves(api, "trip_write"):
            raise ServiceValidationError(
                "the scheduled trip is not mapped on this platform yet; "
                "nothing was sent")
        try:
            resp = await hass.async_add_executor_job(api.charge_server_get, "4")
        except NotImplementedError as e:
            raise ServiceValidationError(
                "the scheduled trip is not mapped on this platform yet: "
                f"{api.without_secrets(e)}") from e
        except Exception as e:  # noqa: BLE001 - the read decides, so it must be seen
            raise HomeAssistantError(
                f"could not read the current scheduled trip: {api.without_secrets(e)}") from None
        # A read the gateway refused is not an empty schedule: with a
        # departure given, an empty one would send the captured defaults.
        code = resp.get("code") if isinstance(resp, dict) else None
        if code is not None and str(code) != "1000":
            raise HomeAssistantError(
                "could not read the current scheduled trip: "
                f"{api.without_secrets(redact(resp))}")
        current = resp.get("data") if isinstance(resp, dict) else None
        current = current if isinstance(current, dict) else {}
        if departure is not None:
            # The selector hands over a naive time, meant in Home Assistant's
            # zone; as_utc reads it so, where a bare timestamp() would read it
            # in the OS zone - UTC in a Docker install without TZ, hours off.
            scheduled_ms = str(int(dt_util.as_utc(departure).timestamp() * 1000))
        else:
            scheduled_ms = str(current.get("scheduledTime") or "")
        if not scheduled_ms:
            raise ServiceValidationError(
                "no departure to send: the car has no scheduled trip set and "
                "none was given")
        # A start that reuses the car's departure must reuse one still ahead.
        # A Starray running a weekday schedule held a one-off time nine days
        # gone in this slot (#4); sent back, it would arm a trip for a day
        # already past. A stop carries it harmlessly: that car disarmed with it.
        if command == "start" and departure is None:
            try:
                ahead = int(scheduled_ms) > dt_util.utcnow().timestamp() * 1000
            except ValueError:
                ahead = False
            if not ahead:
                raise ServiceValidationError(
                    "the departure the car holds has already passed; give a "
                    "departure to start the trip")
        # The captured defaults stand in only for a field the slot does not
        # carry. `or` would also replace a 0 - every capture so far sends these
        # as strings, and a `bw` of 0 is the toggle off (#4), not absent.
        def _held(key: str, default: str) -> str:
            v = current.get(key)
            return default if v is None or v == "" else str(v)
        kwargs = {
            "command": command,
            "scheduled_time_ms": scheduled_ms,
            "ac": _held("ac", "true"),
            "bw": _held("bw", "1"),
            "bwl": _held("bwl", "1"),
        }
        resp = await _send(entry_id, f"set_scheduled_trip {command}", functools.partial(
            api.scheduled_trip_set, **kwargs), api)
        _LOGGER.warning("set_scheduled_trip %s departure=%s ac=%s bw=%s bwl=%s → response=%s",
                        command, scheduled_ms, kwargs["ac"], kwargs["bw"], kwargs["bwl"],
                        api.without_secrets(redact(resp)))
        _read_back(bundle)

    # Admin-only. The entities are the supported surface and stay available to
    # every Home Assistant user; these forward a command straight to the car,
    # including ones no entity exposes, so they are raw escape hatches rather
    # than features and are gated to administrators the way Home Assistant
    # gates its other raw services.
    async_register_admin_service(hass, DOMAIN, "fire_control", _handle, schema=schema)
    async_register_admin_service(hass, DOMAIN, "fire_rapid", _handle_rapid,
                                 schema=rapid_schema)
    async_register_admin_service(hass, DOMAIN, "set_scheduled_trip", _handle_trip,
                                 schema=trip_schema)
    _LOGGER.info("Registered geely_connect.fire_control, .fire_rapid and "
                 ".set_scheduled_trip services (admin only)")


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        bundle = hass.data[DOMAIN].pop(entry.entry_id, None) or {}
        if bundle.get("coordinator"):
            close_lane(bundle["coordinator"])
        return True
    return False


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the vehicle's mTLS material when the integration is removed.

    The private key authenticates Home Assistant to Geely as this car's
    controller - whoever holds it can unlock and pre-condition the vehicle.
    Removing the config entry drops the account token, so without this the key
    and certificate would outlive the integration on disk, unreferenced and
    unnoticed, including inside every backup taken afterwards.
    """
    # A Repairs issue outliving the entry it was about would point at a
    # Configure page that no longer exists.
    ir.async_delete_issue(hass, DOMAIN, _x_vin_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, _car_unknown_issue_id(entry))
    hass.data.get(SESSION_TRAILS, {}).pop(entry.entry_id, None)
    await _keep_catalogue(hass, entry, None)
    directories = await hass.async_add_executor_job(legacy_material_dirs, hass, entry.data)
    # Never another entry's active material. Two entries on one car - which a
    # re-authentication in an earlier version could leave behind - share the
    # VIN-named directory, and removing one must not cut the other off. A
    # sibling's retired legacy_cert_paths does not keep an unowned key alive.
    shared: set[str] = set()
    for other in hass.config_entries.async_entries(DOMAIN):
        if other.entry_id != entry.entry_id:
            shared.update(await hass.async_add_executor_job(
                functools.partial(
                    legacy_material_dirs,
                    hass,
                    other.data,
                    include_legacy=False,
                    warn=False,
                )
            ))
    for vin_dir in directories:
        masked_vin = (geely_api.AnyCase(os.path.basename(vin_dir)),)
        masked_dir = geely_api.hide_values(geely_api.mask_path(vin_dir), masked_vin)
        if vin_dir in shared:
            if await hass.async_add_executor_job(os.path.lexists, vin_dir):
                _LOGGER.info("keeping %s: another entry still uses it", masked_dir)
            continue
        existed = True
        try:
            await hass.async_add_executor_job(shutil.rmtree, vin_dir)
        except FileNotFoundError:
            # Missing directory is already clean; a missing child during a
            # partial removal is not proof the directory itself disappeared.
            existed = False
        except Exception as e:  # noqa: BLE001 - removal is best-effort
            reason = geely_api.hide_values(geely_api.mask_path(e), masked_vin)
            _LOGGER.warning("could not remove %s (%s); delete it by hand to be sure "
                            "the vehicle key is gone", masked_dir, reason)
            continue
        if await hass.async_add_executor_job(os.path.lexists, vin_dir):
            _LOGGER.warning("could not remove %s; legacy material remains on disk",
                            masked_dir)
        elif existed:
            _LOGGER.info("Removed stored certificate and key for %s", masked_dir)


# Unique-id fragments of the entities that ship disabled from v3 onwards.
# entity_registry_enabled_default only applies the first time an entity is
# registered, so an install that predates that change keeps them switched on;
# the v3 migration below turns them off once.
_INTEGRATION_DISABLED = er.RegistryEntryDisabler.INTEGRATION


def _reenable_integration_disabled_entities(hass: HomeAssistant, entry: ConfigEntry) -> int:
    """Turn back on everything earlier versions switched off.

    Only entities the integration itself disabled are touched, so anything the
    user turned off by hand stays off."""
    registry = er.async_get(hass)
    restored = 0
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg_entry.disabled_by is not _INTEGRATION_DISABLED:
            continue
        registry.async_update_entity(reg_entry.entity_id, disabled_by=None)
        restored += 1
    if restored:
        _LOGGER.info("Re-enabled %d entities that earlier versions had switched off", restored)
    return restored


def _purge_raw_exposure_entities(hass: HomeAssistant, entry: ConfigEntry) -> int:
    """Remove the auto-generated full-exposure sensors.

    They are recreated on demand when full exposure is switched back on under
    Configure, so nothing is lost by clearing them: on an EX5 there are around
    180, and even disabled they bury the entities worth looking at."""
    registry = er.async_get(hass)
    stale = [
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if "_raw_" in e.unique_id
    ]
    for entity_id in stale:
        registry.async_remove(entity_id)
    if stale:
        _LOGGER.info(
            "Removed %d full-exposure diagnostic sensors; re-enable them under "
            "Configure if you need to inspect a raw field", len(stale),
        )
    return len(stale)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate older entries forward.

    v1 -> v2: generate per-install idfa/idfv so future logins don't kick the
    iPhone off. v2 -> v3: switch off the window, sunroof, sunshade and
    window-ventilation entities, which now ship disabled because opening them
    by accident from a dashboard leaves the car exposed. v3 -> v4: clear the
    ~180 auto-generated full-exposure sensors, now opt-in under Configure.
    v4 -> v6: turn every entity back on - the useful set is now everything the
    car reports plus the computed extras, with the duplicated aggregates
    removed rather than hidden. Only entities the integration disabled are
    restored, so anything switched off by hand stays off. Everything else keeps
    working; missing fields fall back to safe defaults."""
    if entry.version >= 6:
        return True

    new_data = dict(entry.data)
    if entry.version < 2:
        from .api import make_install_fingerprint
        if not new_data.get("device_idfa"):
            idfa, idfv = make_install_fingerprint()
            new_data["device_idfa"] = idfa
            new_data["device_idfv"] = idfv

    _reenable_integration_disabled_entities(hass, entry)
    _purge_raw_exposure_entities(hass, entry)
    hass.config_entries.async_update_entry(entry, data=new_data, version=6)
    _LOGGER.info("Migrated geely_connect entry %s to v6", entry.entry_id)
    return True
