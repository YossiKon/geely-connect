"""Small pieces shared across the integration.

These were each copied into six to eight platform modules before this file
existed - `_walk` alone had eight definitions - so a change to any of them
had to be made everywhere or the copies drifted apart silently.

Nothing here talks to the car by itself. It is the shaping of data the
coordinator has already fetched, two Home Assistant conveniences, and the order
in which the entities' commands go out (send_to_cabin, send_ahead).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import math
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from typing import Any

import homeassistant.util.yaml as yaml_util

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .api import GeelyControlError
from .const import (
    CONF_BETA_FEATURES,
    CONF_CERT_PATH,
    CONF_KEY_PATH,
    CONF_LEGACY_CERT_PATHS,
    CONF_VEHICLE_COLOR,
    CONF_VEHICLE_MODEL_CODE,
    CONF_VEHICLE_NICKNAME,
    CONF_VEHICLE_POWER_TYPE,
    CONF_VEHICLE_SERIES,
    CONF_VIN,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


_VIN_DIR_RE = re.compile(r"[A-Za-z0-9]{8,20}")


def _validated_storage_dir(
    root: str,
    original: str,
    *,
    source: str,
    warn: bool,
) -> str | None:
    """Return `<root>/<vin>` when `original` resolves directly inside `root`.

    Refuses non-VIN basenames, symlinks, junctions, and anything whose parent
    or target resolves outside `root`.
    """
    name = os.path.basename(original)
    directory = os.path.join(root, name)
    if (not _VIN_DIR_RE.fullmatch(name)
            or os.path.commonpath([directory, root]) != root
            or os.path.realpath(os.path.dirname(original)) != root
            or os.path.islink(original)
            or os.path.realpath(original) != directory):
        if warn:
            _LOGGER.warning(
                "Ignoring unsafe %s reference: must be a non-symlinked "
                "vehicle directory inside integration storage",
                source,
            )
        return None
    return directory


def legacy_material_dirs(
    hass: HomeAssistant,
    data: dict,
    existing_only: bool = False,
    *,
    include_legacy: bool = True,
    warn: bool = True,
) -> list[str]:
    """Validated immediate vehicle directories, never the storage root.

    Runs in the executor: realpath checks must not block HA's event loop.
    Symlinked vehicle directories and paths outside our root are refused.
    `include_legacy=False` inspects only active references (cert/key paths
    and current VIN), used when checking whether surviving sibling entries
    still rely on a directory.
    """
    root = os.path.realpath(os.path.join(hass.config.path(".storage"), DOMAIN))
    candidates: list[tuple[str, str]] = []

    for key in (CONF_CERT_PATH, CONF_KEY_PATH):
        path = data.get(key)
        if not path:
            continue
        if (not isinstance(path, str)
                or "\x00" in path
                or not os.path.isabs(path)
                or os.path.basename(path) not in ("cert.pem", "key.pem")):
            if warn:
                _LOGGER.warning(
                    "Ignoring invalid %s reference: expected an absolute "
                    "cert.pem or key.pem path",
                    key,
                )
            continue
        candidates.append((key, os.path.abspath(os.path.dirname(path))))

    vin = data.get(CONF_VIN)
    if isinstance(vin, str) and _VIN_DIR_RE.fullmatch(vin):
        candidates.append((CONF_VIN, os.path.join(root, vin)))

    if include_legacy:
        retained = data.get(CONF_LEGACY_CERT_PATHS)
        if isinstance(retained, (list, tuple)):
            for item in retained:
                old_vin = item.get(CONF_VIN) if isinstance(item, Mapping) else None
                if not isinstance(old_vin, str) or not _VIN_DIR_RE.fullmatch(old_vin):
                    if warn:
                        _LOGGER.warning(
                            "Ignoring invalid %s entry: expected a valid VIN record",
                            CONF_LEGACY_CERT_PATHS,
                        )
                    continue
                candidates.append((CONF_LEGACY_CERT_PATHS, os.path.join(root, old_vin)))
        elif retained is not None and warn:
            _LOGGER.warning(
                "Ignoring invalid %s value: expected a list of VIN records",
                CONF_LEGACY_CERT_PATHS,
            )

    directories: list[str] = []
    for source, original in candidates:
        directory = _validated_storage_dir(root, original, source=source, warn=warn)
        if directory is None:
            continue
        if existing_only and not os.path.isdir(directory):
            continue
        if directory not in directories:
            directories.append(directory)
    return directories


def vehicle_metadata(vehicle: dict) -> dict[str, str]:
    """The entry-data fields we keep about the car, from one vehicle-list record.

    Config flow writes these when the entry is created and
    `_maybe_refetch_vehicle_metadata` refreshes them later. Both go through here
    because the refresh used to rebuild the list by hand and dropped two of the
    five - and one of the dropped fields, `powerType`, is what decides whether
    the car gets fuel entities.

    Nickname is empty rather than "Geely" when the car has neither a nickname
    nor a model: the device name then falls through to the model code, which is
    more use than the literal brand.
    """
    return {
        CONF_VEHICLE_NICKNAME: (vehicle.get("nickname") or vehicle.get("nickName")
                                or vehicle.get("model") or vehicle.get("modelName")
                                or ""),
        CONF_VEHICLE_SERIES: (vehicle.get("series") or vehicle.get("seriesName")
                              or vehicle.get("appModelCode") or ""),
        CONF_VEHICLE_MODEL_CODE: (vehicle.get("modelCode") or vehicle.get("seriesCode")
                                  or vehicle.get("appModelCode") or ""),
        CONF_VEHICLE_COLOR: vehicle.get("color") or "",
        CONF_VEHICLE_POWER_TYPE: (vehicle.get("powerType") or vehicle.get("engineType")
                                  or ""),
    }


# ---- credential at-rest encryption (defense-in-depth) ----------------------
# The zeekr flow can store the account password so the HF session renews
# itself (the app does the same). .storage is plaintext on disk, so when the
# user provides a key in secrets.yaml ("geely_password_key"), the value is
# AES-256-GCM encrypted ("enc:" + base64). Without a key the value is stored
# plaintext with a warning - identical to the integration's existing posture
# (the legacy flow stores the mTLS private key in .storage) - and encrypted
# at the first start that finds one (password_seal). The key lives in
# secrets.yaml, OUTSIDE .storage, so a copy of .storage alone does not carry
# it. The AES key is one SHA-256 of the secrets.yaml value, with no salt and
# no stretching, so the encryption is only as strong as that value (README
# asks for 32 or more random letters and digits); and only the password is
# encrypted - the session and vehicle tokens beside it in the entry stay in
# clear.

_ENC_PREFIX = "enc:"
_SECRET_KEY_NAME = "geely_password_key"


class PasswordKeyError(HomeAssistantError):
    """secrets.yaml exists but cannot be read, so whether a key is configured
    is unknown. Treating that as "no key" would store the password in clear
    because of a stray YAML error; the caller refuses instead. The message
    names the file and the failure, never a value."""


def _encryption_key(hass: HomeAssistant) -> bytes | None:
    """32-byte AES key from secrets.yaml, or None when the user has not
    configured one (plaintext fallback applies).

    None means the owner chose not to set a key: no secrets.yaml, an empty
    one, or one without the key. A file that exists but cannot be read or
    parsed raises PasswordKeyError."""
    try:
        secrets = yaml_util.load_yaml(hass.config.path("secrets.yaml"))
    except FileNotFoundError:
        return None
    except Exception as e:  # noqa: BLE001 - YAML errors, permissions, encoding
        # `from None`: Home Assistant's loader has logged a parse or decoding
        # error already, and a chain would print it again with every
        # traceback of this one. (An OS error - a permission, say - is not
        # logged there, and the message names only the loader's error class.)
        raise PasswordKeyError(
            f"secrets.yaml exists but could not be read ({type(e.__cause__ or e).__name__}), "
            f"so whether it holds a '{_SECRET_KEY_NAME}' is unknown"
        ) from None
    if not secrets:
        return None
    if not isinstance(secrets, dict):
        raise PasswordKeyError("secrets.yaml is not a mapping of names to values")
    key = secrets.get(_SECRET_KEY_NAME)
    if not key:
        return None
    return hashlib.sha256(str(key).encode()).digest()


def password_encrypt(hass: HomeAssistant, plain: str) -> str:
    """Encrypt the zeekr password for at-rest storage when a secrets.yaml
    key exists; otherwise return it plaintext (warning logged once)."""
    if not plain:
        return ""
    key = _encryption_key(hass)
    if key is None:
        _LOGGER.warning(
            "no '%s' key in secrets.yaml - storing the zeekr password "
            "plaintext; add the key and restart to encrypt it at rest",
            _SECRET_KEY_NAME,
        )
        return plain
    return _sealed(key, plain)


def password_seal(hass: HomeAssistant, stored: str) -> str:
    """What to store in place of a password kept in the clear, now that
    secrets.yaml holds a key; "" where there is nothing to change.

    The form and the warning above speak of the key to somebody who is
    adding the car at that moment, so it can well be added after the
    entry; the password then stayed in the clear until it was typed in
    again. The car has a password to go on with, so a failure is said and
    raises nothing."""
    if not stored or stored.startswith(_ENC_PREFIX):
        return ""
    try:
        key = _encryption_key(hass)
        return _sealed(key, stored) if key is not None else ""
    except PasswordKeyError as e:
        _LOGGER.warning("the stored account password stays in plain text: %s", e)
    except Exception as e:  # noqa: BLE001 - said by its class, never its words
        _LOGGER.warning("the stored account password could not be encrypted (%s); "
                        "it stays in plain text", type(e).__name__)
    return ""


def _sealed(key: bytes, plain: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plain.encode(), None)
    return _ENC_PREFIX + base64.b64encode(nonce).decode() + ":" + base64.b64encode(ct).decode()


def password_decrypt(hass: HomeAssistant, stored: str) -> str:
    """Reverse of password_encrypt; plaintext values pass through."""
    if not stored:
        return ""
    if not stored.startswith(_ENC_PREFIX):
        return stored
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        key = _encryption_key(hass)
        if key is None:
            _LOGGER.warning(
                "zeekr password is stored encrypted but no '%s' key in "
                "secrets.yaml - reauthenticate or add the key",
                _SECRET_KEY_NAME,
            )
            return ""
        _, nonce_b64, ct_b64 = stored.split(":", 2)
        nonce = base64.b64decode(nonce_b64)
        ct = base64.b64decode(ct_b64)
        return AESGCM(key).decrypt(nonce, ct, None).decode()
    except PasswordKeyError as e:
        _LOGGER.error("zeekr password cannot be decrypted: %s - fix secrets.yaml "
                      "or reauthenticate", e)
        return ""
    except Exception:  # noqa: BLE001 - wrong key or tampered value
        _LOGGER.error("zeekr password decrypt failed (key changed?) - reauthenticate")
        return ""


# The four window corners, in the order the protocol names them.
WINDOW_CORNERS: tuple[str, ...] = ("Driver", "Passenger", "DriverRear", "PassengerRear")

_CLIMATE_PATH = ("vehicleStatus", "additionalVehicleStatus", "climateStatus")
_EV_PATH = ("vehicleStatus", "additionalVehicleStatus", "electricVehicleStatus")


def walk(d: Any, path: tuple[str, ...]) -> Any:
    """Follow a tuple of dict keys, returning None the moment one is missing.

    Note this cannot distinguish "key absent" from "key present and null";
    both are None. Every caller so far treats those the same.
    """
    cur = d
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
        if cur is None:
            return None
    return cur


def truthy(v: Any) -> bool:
    """The server's several spellings of yes.

    Deliberately NOT the same as switch.py's `_state_in`, which tests
    membership in a per-entity tuple. They disagree: truthy("yes") is True
    here and False there, so the two must not be merged.
    """
    return str(v).lower() in ("1", "true", "yes")


# The car reports "no estimate available" for its minute countdowns as 2047,
# which is 0x7FF - every bit of an 11-bit field set. Published verbatim it reads
# as a real 34-hour estimate, so it has to be filtered where it enters.
SIGNAL_UNAVAILABLE_MINUTES = 2047


def number(v: Any) -> float:
    """float(v), raising ValueError for what is no finite number.

    float() takes "NaN" and "Infinity", and Home Assistant refuses them as a
    sensor's state: the entity's update raises, and before Home Assistant
    2026.5 that stopped the update of every entity after it as well, doors and
    locks among them. A whole number too large for a float raises
    OverflowError there, which no reader looks for.
    """
    try:
        n = float(v)
    except OverflowError:
        n = math.inf
    if not math.isfinite(n):
        raise ValueError("not a finite number")
    return n


def minutes_or_none(v: Any) -> float | None:
    """A minute countdown from the car, or None when it has no estimate.

    Covers `timeToFullyCharged` and `timeToTargetDisCharged`. Anything
    non-numeric, non-positive, or equal to the not-available sentinel is
    absent rather than zero - a charger that is not running has no ETA, and
    zero would render as "now".
    """
    try:
        m = number(v)
    except (TypeError, ValueError):
        return None
    return m if 0 < m < SIGNAL_UNAVAILABLE_MINUTES else None


def steering_wheel_fitted(caps: dict | None, data: Any) -> bool:
    """Whether there is evidence this car has a heated steering wheel.

    Either signal is enough:
      - the capability catalogue advertises `steel_wheel_heating` (parsed
        into `steering_wheel_heat.enabled` since v1.35.1), or
      - `steerWhlHeatingSts` reads the 1/2 on/off convention a fitted wheel
        uses. Three Starrays without the feature read 0 (#4), so 0 and
        absence are "no evidence", not "off".

    Deliberately NOT default-permissive like the other capability gates: the
    catalogue flag was underivable on every car before v1.35.1, so absence
    of the flag is weak, and a pressable control on a car without the
    hardware is the failure #13 was about.
    """
    if (caps or {}).get("steering_wheel_heat.enabled"):
        return True
    return walk(data or {}, (*_CLIMATE_PATH, "steerWhlHeatingSts")) in ("1", 1, "2", 2)


def api_serves(api: Any, endpoint: str) -> bool:
    """Whether the car's api can serve one of the secondary endpoints:
    `state` (the *Active flags) or `charge_server` (the schedules).

    The new-platform adapter says no to both until they are mapped, and an
    entity that lives only on one of them can read nothing but unknown there
    and fail when pressed - so it is not created, and the poll does not ask
    (#88). The legacy client does not answer, and serves them all.
    """
    return bool(getattr(api, f"serves_{endpoint}", True))


# The gateways' codes for a read that worked; an answer can also carry none.
SUCCESS_CODES = frozenset({1000, "1000", 10000000, "10000000", None})


def api_reads_charge_server(api: Any) -> bool:
    """Whether the poll should read the schedules now: the api serves them,
    and has not stopped reading them for this session (the new platform does
    after a refusal). Kept apart from api_serves, which also decides which
    entities exist - a refusal must not remove them (#114)."""
    return (api_serves(api, "charge_server")
            and bool(getattr(api, "reads_charge_server", True)))


def api_can_send(api: Any, service_id: str) -> bool:
    """Whether a control with this serviceId would go out at all.

    On the new platform's own route only what has been captured is mapped,
    and an unmapped command fails without reaching the car; every other api
    sends whatever it is given."""
    can_send = getattr(api, "can_send", None)
    return True if can_send is None else bool(can_send(service_id))


def windows_open(data: Any) -> bool | None:
    """True if any window the car reports is not closed.

    None when the car reports no `winStatus*` field at all - a trim that does
    not publish them must read unknown, not "open", or every "left open"
    automation fires forever.
    """
    climate = walk(data or {}, _CLIMATE_PATH) or {}
    any_seen = False
    for corner in WINDOW_CORNERS:
        v = climate.get(f"winStatus{corner}")
        if v is None:
            continue
        any_seen = True
        if str(v) != "2":           # "2" = closed
            return True
    return False if any_seen else None


# The window corners in the doors' words (door_driver, door_passenger,
# door_rear_left and door_rear_right read the same four fields), so a card that
# draws the car puts each window beside its own door.
_WINDOW_ROLES: dict[str, str] = {"Driver": "driver", "Passenger": "passenger",
                                 "DriverRear": "rear_left",
                                 "PassengerRear": "rear_right"}


def open_windows(data: Any) -> list[str] | None:
    """The corners whose window is not closed, in the doors' words.

    windows_open's reading, corner by corner: "2" is closed and any other value
    the car reports is open. None when the car reports no corner at all. Then
    the attribute is absent, rather than an empty list that would read as every
    window shut.
    """
    climate = walk(data or {}, _CLIMATE_PATH) or {}
    seen = False
    out: list[str] = []
    for corner in WINDOW_CORNERS:
        v = climate.get(f"winStatus{corner}")
        if v is None:
            continue
        seen = True
        if str(v) != "2":
            out.append(_WINDOW_ROLES[corner])
    return out if seen else None


def slot_2_window(sched: Any) -> dict | None:
    """The charging window an E2 keeps in charge-server slot 2 (#72).

    The slot reads back as {timerId, scheduleList: [{startTime, endtime,
    duration, day, timerActivation}]}. None when the slot holds no window -
    there is then no time of the owner's to send, and none is invented.
    """
    windows = sched.get("scheduleList") if isinstance(sched, dict) else None
    if not (isinstance(windows, list) and windows and isinstance(windows[0], dict)):
        return None
    window = windows[0]
    if not (window.get("startTime") and window.get("endtime")):
        return None
    return window


def slot_2_is_on(data: Any) -> bool | None:
    """Whether an E2's Scheduled Charging is on, from what the car reports.

    `chargeSts` in `electricVehicleStatus` is the state. In ten diagnostics
    files from the one car that has this slot (#72, 16-19 October) it read
    "1" after every start and "0" after every stop, the app's own toggle and
    Home Assistant's alike, whether or not the car happened to be charging:
    "1" while charging at 97 %, "0" while charging at 59 %, "1" plugged in at
    58 % and *not* charging because the window had not opened - the car
    honouring a start sent from here.

    Slot 2's `timerId` ("1" on, "2" off) moved only for the app's own toggle;
    a start from here left it at "2" while `chargeSts` went to "1" within 16
    seconds. So `chargeSts` decides whenever the car sends it, and `timerId`
    only when it does not. The order matters for an app-on followed by a
    stop from here, where `timerId` would still say on.

    None when neither field answers: unknown, not off.
    """
    ev = walk(data or {}, _EV_PATH) or {}
    sts = str(ev.get("chargeSts"))
    if sts in ("0", "1"):
        return sts == "1"
    sched = data.get("_scheduled_charging") if isinstance(data, dict) else None
    sched = sched if isinstance(sched, dict) else {}
    return {"1": True, "2": False}.get(str(sched.get("timerId")))


def note_slot_2_state(data: Any, on: bool) -> None:
    """Write the state just asked for into the coordinator's copy of the car.

    Both fields `slot_2_is_on` reads, so the switch and the time entities
    agree until the next poll replaces the copy with what the car says.
    """
    ev = walk(data or {}, _EV_PATH)
    if isinstance(ev, dict):
        ev["chargeSts"] = "1" if on else "0"
    sched = data.get("_scheduled_charging") if isinstance(data, dict) else None
    if isinstance(sched, dict):
        sched["timerId"] = "1" if on else "2"


def windows_position(data: Any) -> int | None:
    """How far open the windows are, 0-100, as the most-open corner.

    The car reports a per-corner `winPos*` alongside `winStatus*`; the command
    range is 0-100 (step 4), and a vent crack reads ~8. Returns the maximum so
    the aggregate "All Windows" cover reads how open the most-open window is,
    or None when the car publishes no `winPos*` field at all.
    """
    climate = walk(data or {}, _CLIMATE_PATH) or {}
    best: int | None = None
    for corner in WINDOW_CORNERS:
        v = climate.get(f"winPos{corner}")
        if v is None:
            continue
        try:
            n = int(number(v))
        except (TypeError, ValueError):
            continue
        n = max(0, min(100, n))
        best = n if best is None else max(best, n)
    return best


def note_schedule_intent(coordinator, on: bool, until: float) -> None:
    """Remember that the owner just switched Scheduled Charging on or off.

    The switch holds its own optimistic state for 60 s, but the time entities
    read the slot the coordinator holds, and a poll in between can put the
    server's not-yet-propagated answer back there. On an E2 the slot is
    re-read on every poll while the plug is in, so a time change made a
    minute after switching the schedule on went out as `stop` and switched it
    off again (#72). The intent lives on the coordinator, which outlives
    each poll's data dict, and is read by `schedule_intent`.
    """
    coordinator.geely_schedule_intent = (bool(on), float(until))


_SCHEDULE_READ_GUARD_S = 15


def note_schedule_write(coordinator) -> None:
    """Protect the locally written window from an early charge-server read.

    An accepted original-APAC write was visible at the first read under 8 s.
    Keep early timer polls from replacing its local copy until the existing
    first post-command refresh at 15 s. This is a short read-side guard, not
    a guarantee about propagation on other vehicles or backends.
    """
    coordinator.geely_schedule_written_at = time.monotonic()


def schedule_read_due(coordinator, now: float) -> bool:
    """Whether a schedule read within a minute of a write owes this poll
    another one.

    Owed from the guard's end until a read that started a minute past the
    write brings the schedule (schedule_read_result) or a read the poll makes
    anyway, started past the guard, fails (schedule_read_missed).
    """
    if not getattr(coordinator, "geely_schedule_refetch", False):
        return False
    written_at = getattr(coordinator, "geely_schedule_written_at", None)
    return written_at is not None and now >= written_at + _SCHEDULE_READ_GUARD_S


def schedule_read_missed(coordinator, read_started: float, read_anyway: bool) -> None:
    """End an owed catch-up read once a read the poll makes anyway, started
    past the guard, has failed.

    A catch-up read that fails is tried again on the next poll, but only up
    to a read the poll makes anyway - the secondary cycle's, a Refresh
    press's, a charging or just-stopped car's, one during a switch's hold:
    once one of those has started past the guard and brought no schedule,
    the slot is read on those polls only, as it is when nothing was written.
    When the first read past the guard is such a read and fails, nothing is
    retried before the next one. Before, a failing read went out on every
    poll until one worked, the client stopped the reads or the entry
    reloaded - on a parked car up to six times the cycle's reads, each with
    up to three tries on a network error. A read that started inside the
    guard ends nothing: the read past it is still owed.
    """
    written_at = getattr(coordinator, "geely_schedule_written_at", None)
    if (read_anyway and written_at is not None
            and read_started >= written_at + _SCHEDULE_READ_GUARD_S):
        coordinator.geely_schedule_refetch = False


def schedule_read_result(coordinator, result: dict, read_started: float) -> dict:
    """Choose server truth, except for a read that could predate our write."""
    written_at = getattr(coordinator, "geely_schedule_written_at", None)
    current = (coordinator.data or {}).get("_scheduled_charging")
    if (written_at is not None and isinstance(current, dict)
            and read_started < written_at + _SCHEDULE_READ_GUARD_S):
        # Read the current copy here: a command may have patched it while
        # this poll awaited the charging GET or a later secondary read.
        # Ask the next poll past the guard to re-read the schedule so a
        # discarded read does not leave the local copy for a whole cycle -
        # and, while that read fails, the polls after it up to a read the
        # poll makes anyway (schedule_read_missed).
        coordinator.geely_schedule_refetch = True
        return current
    # The read before a change can run beside a poll's: the later one stands.
    if (isinstance(current, dict)
            and read_started < getattr(coordinator, "geely_schedule_read_at", read_started)):
        return current
    coordinator.geely_schedule_read_at = read_started
    # The server can take half a minute to answer with what was written, so an
    # answer within a minute may still be the one from before it. Taken for
    # final, it stood until the slot's next turn: the old window, or a schedule
    # just switched off read as on.
    coordinator.geely_schedule_refetch = (
        written_at is not None and read_started < written_at + _WINDOW_HOLD_S)
    return result


def schedule_lock(coordinator) -> asyncio.Lock:
    """One write to a car's charging schedule at a time.

    Each write - a start or end time, or the Scheduled Charging switch -
    sends the whole schedule in one body, built from the coordinator's copy
    before its call, and patches that copy only once the gateway has
    answered.
    A second write that started meanwhile built its body from the copy as it
    was before the first's change, and sent that back: an end set while the
    start's call was out went to the car with the old start, and a time set
    while the switch was switching on went with the old on/off. Home
    Assistant runs two such calls at once (these platforms set no
    PARALLEL_UPDATES), and the card's cooldown frees its controls after 3 s
    whether the call has returned or not. Each write holds this lock from
    its first read to its patch, so the next one reads what the last one
    sent; it waits with no limit of its own, for as long as the call before
    it takes. A call that fails or is refused before it goes patches nothing
    and lets the next one go. So does a write cancelled while its call is
    out, though that call may still reach the car: its executor thread runs
    on. A write cancelled while it waits does not go. The lock lives on the
    coordinator, as the schedule's intent and last write do, so each config
    entry has its own.
    """
    lock = getattr(coordinator, "geely_schedule_lock", None)
    if lock is None:
        lock = coordinator.geely_schedule_lock = asyncio.Lock()
    return lock


def in_beta(entry: Any, feature: str) -> bool:
    """Whether the owner asked for this one of the beta features: said yes to
    them, and ticked it on the page behind that (config_flow.py)."""
    return bool(entry.options.get(CONF_BETA_FEATURES) and entry.options.get(feature))


def by_registry_id(hass: HomeAssistant, entities: Iterable[str]) -> list[str]:
    """Each entity by the registry's own id for it, which it keeps when it is
    renamed, and which no other entity gets along with its name. One that is not
    there is left as what no entity can be called: whoever has its name later is
    not the one that was meant."""
    from homeassistant.helpers import entity_registry as er
    registry = er.async_get(hass)
    return list(dict.fromkeys(
        found.id if (found := registry.async_get(one)) is not None else one.replace(".", " ")
        for one in entities))


# What the gateway refuses a command with while the car has not carried out the
# one before it: "The last request has not yet been executed". It keeps none.
_BUSY_CODE = "8070"
# In seconds. The least between a command the car took and the next one for the
# cabin; the same between a rapid preset and what is not the climate's own,
# because a seat sent right behind one left the climate not running (#19); after
# what times a command refused as busy is sent again, one for the cabin after the
# last of them from then on; how long that goes on with a car that takes nothing;
# and how long the cabin's line stands back for a command the car was too busy
# for, so that a second press of it finds the car free, and Proximity Lock's second
# try, ten seconds and a reading of the car later.
_GAP_S = 3
_RAPID_GAP_S = 30
_WAITS_S = (3, 6, 10, 15)
_PATIENCE_S = 90
_STAND_BACK_S = 15
# What send_to_cabin() returns for a command that a newer one took the place of.
NOT_SENT = object()


class _Lane:
    """One car's commands: the line of those for the cabin, and the others, which
    go ahead of it. Kept on the coordinator, as the schedule's lock is, so each
    car has its own."""

    def __init__(self) -> None:
        self.line: list[object] = []           # those for the cabin, in turn
        self.sending = False                   # one of them is on its way
        self.ahead = 0                         # how many of the others are
        self.not_before = float("-inf")        # when the line may go on
        self.took_at = float("-inf")           # when the car took the last one
        self.preset = ("", float("-inf"))      # whose rapid preset it was, and
        #                                        when the rest of the cabin may
        self.newest: dict[str, object] = {}    # the last command, of each thing
        self.shut: dict[str, object] = {}      # the last Lock or Close that was
        #                                        taken, of each entity
        self.closed = False                    # the entry was unloaded
        self._news = asyncio.Event()

    def tell(self) -> None:
        """Something changed: all who wait in the line look again."""
        self._news.set()
        self._news = asyncio.Event()

    async def news(self, seconds: float) -> None:
        news = self._news
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await news.wait()

    def stand_back(self, until: float) -> None:
        self.not_before = max(self.not_before, until)

    def goes_at(self, whose: str) -> float:
        """When a command of this entity may go out."""
        return max(self.not_before, self.preset[1] if whose != self.preset[0] else 0)


def in_turn(coordinator) -> bool:
    """Whether the owner asked for this line: a beta feature. Without it every
    command goes out as it is given, once."""
    return getattr(coordinator, "geely_in_turn", False)


def _lane(coordinator) -> _Lane:
    lane = getattr(coordinator, "geely_lane", None)
    if lane is None:
        lane = coordinator.geely_lane = _Lane()
    return lane


def close_lane(coordinator) -> None:
    """The entry is unloaded: what still waits is not sent."""
    lane = _lane(coordinator)
    lane.closed = True
    lane.tell()


def _still_busy(seconds: float) -> GeelyControlError:
    """A command is given up. With a code and words of its own: at the gateway's
    (car_refused) a card sends the command once more by itself."""
    return GeelyControlError("still_busy", "the car was still busy with an earlier command "
                             f"after {seconds:.0f} seconds")


async def send_to_cabin(entity: Any, call: Callable[[], Any], *,
                        ends: bool = False, rapid: bool = False) -> Any:
    """Send one command for the cabin in its turn, and again while the car is busy.

    The climate, the seats, the steering wheel, the defroster and the air
    cleaning. The car carries out one command at a time and refuses the next, so
    a scene, a script, or one action on both front seats lost all but the first:
    they are asked for within the time the car needs for one. Two projects built
    on this integration each wrote a queue of their own for that (#137).

    So they go out one after the other, in the order they were asked for, and
    one refused as busy is sent again before the next. When an entity is given a
    newer command, one of its own that still waits is not sent any more and comes
    back as NOT_SENT: a start must not follow the Off that was meant to end it.
    An Off, which `ends` something, goes out in its place; anything else goes to
    the end of the line, behind what was asked for before it. The caller waits
    until its command is taken, or given up as the car has taken none for a
    minute and a half: one that sleeps can need more than one to wake up for the
    first.

    What opens or locks the car does not wait here (send_ahead).
    """
    if not in_turn(entity.coordinator):
        return await entity._hass.async_add_executor_job(call)
    lane, clock = _lane(entity.coordinator), asyncio.get_running_loop().time
    whose, me = entity.unique_id, object()
    asked_at, due, waits = clock(), float("-inf"), iter(_WAITS_S)
    before = lane.newest.get(whose)
    if ends and before in lane.line:
        lane.line[lane.line.index(before)] = me
    else:
        lane.line.append(me)
    lane.newest[whose] = me
    lane.tell()
    try:
        while True:
            if lane.closed:
                raise GeelyControlError(
                    "closed", "not sent, the integration was reloaded or removed meanwhile")
            if lane.newest[whose] is not me:
                return NOT_SENT
            waited = clock() - max(asked_at, lane.took_at)
            if waited >= _PATIENCE_S:
                raise _still_busy(clock() - asked_at)
            # While a preset holds the rest of the line, the climate's own command
            # does not stand behind them.
            first = lane.line[0] is me or (
                whose == lane.preset[0] and clock() < lane.preset[1])
            my_turn = first and not lane.sending and not lane.ahead
            wait = max(due, lane.goes_at(whose)) - clock() if my_turn else _PATIENCE_S
            if wait > 0:
                await lane.news(min(wait, _PATIENCE_S - waited))
                continue
            lane.sending = True
            try:
                resp = await entity._hass.async_add_executor_job(call)
                lane.took_at = clock()
                lane.stand_back(lane.took_at + _GAP_S)
                if rapid or whose == lane.preset[0]:
                    lane.preset = (whose, clock() + _RAPID_GAP_S if rapid else 0)
                return resp
            except GeelyControlError as err:
                if str(err.code) != _BUSY_CODE:
                    raise
                # For a command that takes this one's place meanwhile as well.
                lane.stand_back(clock() + _GAP_S)
                due = clock() + next(waits, _WAITS_S[-1])
            finally:
                lane.sending = False
    finally:
        if me in lane.line:
            lane.line.remove(me)
        lane.tell()


async def send_ahead(entity: Any, call: Callable[[], Any], *, thing: str = "",
                     tries: int = 1, rapid: bool = False,
                     covers: Iterable[str] = ()) -> Any:
    """Send one command at once, ahead of the cabin's line, which stands back.

    What opens the car goes out once, as it always did: sent later than it was
    asked for, it could open the car again after a Lock. What secures it, a Lock
    or a Close, has more `tries` while the car is busy: a line that keeps it busy
    would leave the car open. But not once something that opens the same `thing`
    was asked for; geely-card.js has the same pairs (SECURING). A Lock has three
    more, some twenty seconds. A Close has two, about twelve, before somebody
    leans in at the window.

    Once it is taken, a command of an entity it `covers`, by unique id, that was
    asked for before it and still waits in the line is not sent on top of it.
    """
    if not in_turn(entity.coordinator):
        return await entity._hass.async_add_executor_job(call)
    lane, clock = _lane(entity.coordinator), asyncio.get_running_loop().time
    me, asked_at = object(), clock()
    if tries == 1:
        lane.newest[thing] = me
    opened, shut = lane.newest.get(thing), lane.shut.get(entity.unique_id)
    older = {whose: lane.newest.get(whose) for whose in covers}
    waits = iter(_WAITS_S[:tries - 1])
    lane.ahead += 1
    lane.tell()
    try:
        while True:
            try:
                resp = await entity._hass.async_add_executor_job(call)
                lane.took_at = clock()
                lane.stand_back(lane.took_at + _GAP_S)
                if rapid:
                    lane.preset = (entity.unique_id, clock() + _RAPID_GAP_S)
                for whose, was in older.items():
                    if lane.newest.get(whose) is was:
                        lane.newest[whose] = me
                if tries > 1:
                    lane.shut[entity.unique_id] = me
                return resp
            except GeelyControlError as err:
                if str(err.code) != _BUSY_CODE:
                    raise
                lane.stand_back(clock() + _STAND_BACK_S)
                if tries == 1:
                    raise
                wait = next(waits, None)
                if wait is not None:
                    await asyncio.sleep(wait)
                if lane.newest.get(thing) is not opened:
                    raise GeelyControlError(
                        "overtaken", "not sent again, a newer command came meanwhile") from err
                if lane.shut.get(entity.unique_id) is not shut:
                    return NOT_SENT                 # the same from another caller was taken
                if wait is None or lane.closed:
                    raise _still_busy(clock() - asked_at) from err
    finally:
        lane.ahead -= 1
        lane.tell()


def schedule_intent(coordinator, now: float) -> bool | None:
    """The on/off the owner last asked for, while that hold still stands."""
    intent = getattr(coordinator, "geely_schedule_intent", None)
    if intent is None or now >= intent[1]:
        return None
    return intent[0]


# The two ends of slot 6's charging window, as the slot names them.
WINDOW_ENDS = ("rbcStartTime", "rbcEndTime")

# How long, in seconds, a window just sent is believed over the slot: the
# server can answer with the one before for about half a minute.
_WINDOW_HOLD_S = 60


def _slot_6(coordinator) -> dict:
    sched = (coordinator.data or {}).get("_scheduled_charging")
    return sched if isinstance(sched, dict) else {}


def _hour_minute(at: Any) -> tuple[int, int] | None:
    """An end of the window as a time: the slot can name 07:00 as "7:0"."""
    hour, _, minute = str(at or "").partition(":")
    return (int(hour), int(minute)) if hour.isdecimal() and minute.isdecimal() else None


async def read_slot_6(hass: HomeAssistant, api: Any, coordinator) -> None:
    """Read slot 6 now, for a change that goes by what it says.

    The copy from the last poll can be an hour old, and three on Eco. With
    the schedule switched on in the app since, a time set here would wait for
    a start that was given long ago; with it switched off there, the time
    would go out as a start. Where no answer comes the copy stands, and right
    after a write it is newer than any answer.
    """
    data = coordinator.data
    if not api_reads_charge_server(api) or not isinstance(data, dict):
        return
    started = time.monotonic()
    written_at = getattr(coordinator, "geely_schedule_written_at", None)
    if written_at is not None and started < written_at + _SCHEDULE_READ_GUARD_S:
        return
    try:
        answer = await hass.async_add_executor_job(api.charge_server_get, "6", False)
        read = answer["data"] if answer.get("code") in SUCCESS_CODES else None
    except Exception as e:  # noqa: BLE001 - the change goes by the copy then
        _LOGGER.warning("charging schedule not read before a change of it: %s",
                        api.without_secrets(e))
        return
    if not isinstance(read, dict) or not read:
        return
    data = coordinator.data                     # a poll may have ended meanwhile
    read = schedule_read_result(coordinator, read, started)
    held = data.get("_scheduled_charging")
    if not isinstance(held, dict):
        data["_scheduled_charging"] = read
    elif held is not read:
        # In place: a poll under way hands the same dict on to its own data.
        held.clear()
        held.update(read)


def schedule_6_is_on(coordinator, now: float) -> bool:
    """Whether slot 6's schedule is on: what the owner just asked the switch
    for while its hold stands, else what the slot reads. A poll between the
    press and a change of the window can put the server's stale answer back.
    """
    intent = schedule_intent(coordinator, now)
    return truthy(_slot_6(coordinator).get("bcCycleActive")) if intent is None else intent


def keep_window_end(coordinator, end: str, value: str, now: float) -> None:
    """Keep an end of the charging window set while Scheduled Charging is off.

    A car stores a window only when it comes with `start`. Sent with `stop`
    it is acknowledged and dropped: seen on the original route (#123) and on
    the new platform's (2026-11-13). So it waits here and goes out with the
    next start. An end set back to what the car holds, or was just sent, waits
    for nothing.
    """
    ends = {**waiting_window(coordinator, now), end: value}
    held = {**{name: _slot_6(coordinator).get(name) for name in WINDOW_ENDS},
            **_sent_window(coordinator, now)}
    ends = {name: at for name, at in ends.items()
            if _hour_minute(at) != _hour_minute(held[name])}
    coordinator.geely_window_waiting = (held, ends) if ends else None


def waiting_window(coordinator, now: float) -> dict[str, str]:
    """The ends that wait for a start, by the slot's names.

    None any more once the schedule is on, or the car's own window is another
    than it was: somebody set it in the app since, and that is the later word.
    A slot that names no window says neither, and a read within the hold of a
    window just sent can be from before it.
    """
    held, ends = getattr(coordinator, "geely_window_waiting", None) or ({}, {})
    if not ends:
        return {}
    slot = _slot_6(coordinator)
    moved = any(held.values()) and any(
        _hour_minute(slot.get(name)) not in (None, _hour_minute(held[name]))
        for name in WINDOW_ENDS)
    if not schedule_6_is_on(coordinator, now) and (
            not moved or _sent_window(coordinator, now)):
        return dict(ends)
    coordinator.geely_window_waiting = None
    lost = [at for name, at in ends.items()
            if _hour_minute(slot.get(name)) != _hour_minute(at)]
    if lost:
        _LOGGER.warning(
            "Scheduled Charging: the time set here while it was off (%s) is dropped: "
            "the schedule was switched on, or its window changed, outside Home "
            "Assistant since", " and ".join(lost))
    return {}


def kept_window_end(coordinator, end: str, now: float) -> tuple[str, list] | None:
    """An end that waits, and beside it the window the car held when it was
    set: what a restart needs of it (restore_window_end)."""
    at = waiting_window(coordinator, now).get(end)
    if at is None:
        return None
    held, _ = coordinator.geely_window_waiting
    return at, [held.get(name) for name in WINDOW_ENDS]


def restore_window_end(coordinator, end: str, value: str, car: list, now: float) -> None:
    """Take an end that waited through a restart up again, beside the window
    the car held when it was set: waiting_window drops it if that has moved,
    or the schedule was switched on, meanwhile."""
    coordinator.geely_window_waiting = (
        dict(zip(WINDOW_ENDS, car)), {**waiting_window(coordinator, now), end: value})


def slot_2_window_now(coordinator, now: float) -> dict | None:
    """Slot 2's window as its owner left it: the slot's own, over it what was
    just sent."""
    window = slot_2_window((coordinator.data or {}).get("_scheduled_charging"))
    return window and {**window, **_sent_window(coordinator, now)}


def note_slot_2_window_sent(coordinator, start: str, end: str, now: float) -> None:
    """An E2 accepted this window: its hold carries it into the next change."""
    coordinator.geely_window_sent = (
        {"startTime": start, "endtime": end}, now + _WINDOW_HOLD_S)


def _sent_window(coordinator, now: float) -> dict[str, str]:
    """The window that was just sent, while its hold stands."""
    window, until = getattr(coordinator, "geely_window_sent", None) or ({}, 0.0)
    return window if now < until else {}


def note_window_sent(coordinator, start: str, end: str, now: float) -> None:
    """A start was accepted with this window: nothing waits any more, and the
    coordinator's copy of the slot and the hold carry it."""
    window = dict(zip(WINDOW_ENDS, (start, end)))
    coordinator.geely_window_waiting = None
    coordinator.geely_window_sent = (window, now + _WINDOW_HOLD_S)
    if isinstance(coordinator.data, dict):
        slot = coordinator.data.setdefault("_scheduled_charging", {})
        if isinstance(slot, dict):
            slot.update(window)


def watch_schedule(coordinator, redraw: Callable[[], None]) -> Callable[[], None]:
    """Have an entity of the schedule redrawn when another of them changes what
    it shows. The coordinator's own listeners are every entity of the car: one
    counted from now, as Charge Complete is, would move on an old reading."""
    watchers = vars(coordinator).setdefault("geely_schedule_watchers", [])
    watchers.append(redraw)
    return lambda: watchers.remove(redraw)


def redraw_schedule(coordinator) -> None:
    """Redraw the switch and the two times of the charging schedule."""
    for redraw in list(getattr(coordinator, "geely_schedule_watchers", ())):
        redraw()


def charging_window(coordinator, now: float) -> dict[str, Any]:
    """Slot 6's window as its owner left it: the slot's own, over it what was
    just sent, and over both the ends that wait for a start."""
    return {**{name: _slot_6(coordinator).get(name) for name in WINDOW_ENDS},
            **_sent_window(coordinator, now), **waiting_window(coordinator, now)}


def schedule_refresh(hass: HomeAssistant, coordinator, *delays: float,
                     after: Callable[[], None] | None = None) -> None:
    """Poll the car again a little after a command, without blocking the call.

    Delays are RELATIVE and cumulative: schedule_refresh(hass, c, 15, 20, 20)
    refreshes at t=15, t=35 and t=55. The car acknowledges a command to the
    gateway well before it acts on it, so an immediate refresh would just
    re-read the old state.

    `after` runs once the last refresh is done - used to drop an optimistic
    override at the point real state is finally available. It runs even if a
    refresh fails: `after` is what releases the optimistic override, and
    skipping it would pin the entity to a guessed state until the next command.
    Cancellation (config entry unloaded, Home Assistant stopping) is the one
    case where it must not run - there is no entity left to write to.
    """
    async def _run() -> None:
        try:
            for delay in delays:
                await asyncio.sleep(delay)
                await coordinator.async_request_refresh()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - a background poll must not raise
            # The class only: a traceback would print the error's words whole.
            _LOGGER.debug("post-command refresh failed: %s", type(e).__name__)
        if after is not None:
            after()

    # Tied to the config entry, which is what cancels it on an unload - the
    # cancellation the docstring counts on. Left on hass the wait outlived a
    # reload: the coordinator that had shut down ignored its refreshes, so
    # `after` judged a rapid cycle on data frozen at the unload and could say
    # the car had not started while the new entry showed it running; and a
    # restart inside the wait drew Home Assistant's "task was still running"
    # warning.
    entry = getattr(coordinator, "config_entry", None)
    if entry is not None:
        entry.async_create_background_task(
            hass, _run(), f"{DOMAIN} post-command refresh")
    else:
        hass.async_create_task(_run())


_PACKAGE_DIR = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))


def _error_kind(err: BaseException) -> str:
    """The error's class, with its module unless it is a builtin."""
    kind = type(err)
    if kind.__module__ == "builtins":
        return kind.__qualname__
    return f"{kind.__module__}.{kind.__qualname__}"


def _package_hops(err: BaseException) -> str:
    """The error's way through this package, as `file.py:line` hops, from the
    platform's call to where it was raised.

    What a traceback tells a bug report, less what it must not carry: the
    error's own words, and the source lines, which can quote them. An error
    raised in the executor brings its frames there along on its traceback.
    Up to eight are kept whole; past that, the first two - the platform's
    call and the next - and the five nearest the fault. A cap that kept
    only the innermost dropped the platform's own hop once the client went
    six frames deep.
    """
    hops = []
    tb = err.__traceback__
    while tb is not None:
        path = tb.tb_frame.f_code.co_filename
        if os.path.normcase(os.path.dirname(os.path.abspath(path))) == _PACKAGE_DIR:
            hops.append(f"{os.path.basename(path)}:{tb.tb_lineno}")
        tb = tb.tb_next
    if len(hops) > 8:
        hops = [*hops[:2], "...", *hops[-5:]]
    return " > ".join(hops) or "outside this integration"


def car_refused(text: str, code: Any) -> HomeAssistantError:
    """The error of a command the car refused with `code`, worded `text`.

    A car still busy with the command before is what owners meet: every
    refusal in the reports they have posted is that one. Home Assistant's own
    message for it is in the user's language ("car_busy" under "exceptions" in
    the translations), and the cards know a busy car by that key. `text` stays
    the error's own words, for the log and for an automation.
    """
    if str(code) == "8070" or "has not yet been executed" in text:
        return HomeAssistantError(text, translation_domain=DOMAIN, translation_key="car_busy")
    return HomeAssistantError(text)


def quote_failure(logger: logging.Logger, api: Any, err: BaseException,
                  what: str, *args: Any) -> str:
    """Log a command that failed short of an answer, and word it for the user.

    An error raised outside the client - a socket's, a timeout's, a parser's -
    was never scrubbed where it was raised, and its text can repeat what the
    request sent, the session included. It is quoted through the client's
    without_secrets(), for the log and for the error the caller raises - which
    the caller raises `from None`, since a chained error prints whole in the
    traceback Home Assistant logs at debug. The log line used to be that
    traceback; it names the error's class and its hops through this package
    instead, which is what finds the line. The setup flow logs its steps'
    errors here as well, through its own without_secrets(): its form shows a
    key, not the text.

    It must not raise: it runs in the except block that raises the user's
    error, and an error of its own would reach Home Assistant whole, chained
    to the one it was quoting. An error the client cannot quote leaves its
    class name, never str(). The line is put together here and handed to the
    logger whole, so a `what` its arguments do not fit is caught here and
    leaves no line: formatted in a handler, the same mistake is logging's to
    report, on stderr, with the caught error chained. Only the error's class
    is read unguarded.
    """
    kind = _error_kind(err)
    try:
        said = str(api.without_secrets(err))
    except Exception:  # noqa: BLE001 - see above
        said = kind
    try:
        line = f"{what % args} failed ({kind} at {_package_hops(err)}): {said}"
        logger.error("%s", line)
    except Exception:  # noqa: BLE001 - see above
        pass
    return said


def speed_is_stale(basic: dict | None) -> bool:
    """Is `speed` in this basicVehicleStatus a value the car disowns?

    `speedValidity` sits next to `speed`, and when it goes false the number is
    whatever the car last put there. On a parked EX5 the pair reads 0.0 with
    the flag false, so they agree by coincidence - but a stale non-zero reading
    is real motion as far as anything downstream can tell (#44).

    Only an EXPLICIT falsy value counts. A trim that never reports the flag
    behaves exactly as before, which is what keeps this from silently blanking
    the speed on cars nobody has tested.

    One rule, one place, because two callers act on it and they must not
    drift: the sensor publishes unknown, and the poller must not read a
    disowned number as driving - it decides the poll interval and, through
    the driving lock, whether the card's buttons work at all.
    """
    if not isinstance(basic, dict):
        return False
    flag = basic.get("speedValidity")
    return flag is not None and str(flag).strip().lower() in ("false", "0")


def exterior_temp_is_stale(climate: dict | None) -> bool:
    """Is `exteriorTemp` a reading the car disowns?

    `exteriorTempValidity` sits beside it exactly as `speedValidity` sits
    beside the speed, and it carries the same meaning: when it is false the
    number is whatever was last left in that slot. A Colombian EX2 published
    130 with the flag false while the real air was 25-28 (#24) - and the
    per-entry temperature offset cannot rescue that one, because it is not a
    measurement to correct. Unknown is the honest reading.

    Only an EXPLICIT falsy value counts, so a trim that never reports the flag
    behaves exactly as before - the same rule that keeps the speed gate from
    blanking cars nobody has tested.
    """
    if not isinstance(climate, dict):
        return False
    flag = climate.get("exteriorTempValidity")
    return flag is not None and str(flag).strip().lower() in ("false", "0")


def sunroof_is_stale(climate: dict | None) -> bool:
    """Is `sunroofOpenStatus` a reading the car disowns?

    `sunroofOpenStatusValidity` is the third flag of this family. Two E2s with
    no sunroof (#72) send `sunroofOpenStatus: 1` beside the flag reading
    false - so the cover read "Closed" on a roof the car does not have - while
    an EX5 that has one sends the status with no flag at all. Same contract as
    the two above: only an EXPLICIT falsy value counts, so a car that never
    reports the flag is untouched.
    """
    if not isinstance(climate, dict):
        return False
    flag = climate.get("sunroofOpenStatusValidity")
    return flag is not None and str(flag).strip().lower() in ("false", "0")
