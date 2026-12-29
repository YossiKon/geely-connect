"""Adapter presenting the new-platform ZeekrClient as the integration's api.

The coordinator and every platform call the legacy GeelyApi surface
(vehicle_status / control / ...). This adapter implements that surface on
top of ZeekrClient so the new platform can slot in behind the CONF_PLATFORM
flag without touching any consumer.

Error mapping:
  - ZeekrAuthError / auth-looking ZeekrApiError  -> one silent HF renewal
    (_renew_hf: re-login from the stored password and re-mint the HF JWT),
    then GeelyAuthError (which drives the HA reauth flow).
  - Non-auth ZeekrApiError propagates (coordinator counts it toward its
    failure tolerance like any transient error).

Known gaps - raise cleanly, and the coordinator already treats
secondary-endpoint failures as non-fatal and carries state forward:
  - vehicle_status_state   (legacy /remote-control/vehicle/status/state/{vin})
  - charge_server_get and scheduled_charging_set without an x-vin (with one
    they go to the new gateway's charge-manage service, #114)
  - rapid_climate on a car with an x-vin is the new gateway's setSmartTemp;
    without one it is the charge-server bizType=7 write the iOS app sends

Each gap maps to an endpoint family present in the new app's static
analysis (iovif.java lists /remote-control/* and /charge-server/* routes)
but none has been verified against the live new gateway, so they stay
explicitly unimplemented until the primary path is proven live.
"""
# Part of the new Geely EM (Zeekr) platform support first implemented by
# Scott Lorien (@scottaki) in pull request #33. See NOTICE.txt.
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any

from .api import (
    CommandTrail, GeelyAuthError, GeelyControlError, _shorten_vin, cut_short,
)
from .zeekr_client import (
    ZeekrApiError, ZeekrAuthError, ZeekrClient, ZeekrIdaas, _car_refused,
    hide_values, vehicle_vin,
)

from .zeekr_regions import ZeekrRegion

_LOGGER = logging.getLogger(__name__)

_AUTH_HINTS = (
    "token", "auth", "login", "session", "expired", "unauthor",
    "sign in", "credential",
    # The single-session eviction the docstring on _renew_hf describes. Its
    # text is "logged in elsewhere", which none of the hints above matched, so
    # the one error a renewal exists to recover from was the one it never
    # retried on.
    "079021", "logged in elsewhere",
)

# 401 and 403 as a status or a code, not as three digits anywhere: matched
# loosely, a millisecond timestamp or a request id in a 5xx body read as a
# dead session, and the renewal it set off is a password login that signs the
# phone app out. The transports word a status "HTTP 401:" / "HF HTTP 401:"
# and a refusal inside a 200 "code=401 ...", and the body an error quotes
# comes as a Python repr, 'code': '401'.
_AUTH_STATUS = re.compile(r"\bhttp\s+40[13]\b|\bcode\W{0,4}40[13]\b")


class _ChargeRefused(Exception):
    """A 079001 from the charge-manage service, carried past _authed so it is
    not mistaken for a dead session (see ZeekrAdapter._authed_charge)."""


# How the gateway words a session another sign-in has replaced (the phone
# app's, usually): the one auth failure _authed_charge still renews for once
# the schedule reads have stopped.
_SESSION_REPLACED = ("079021", "logged in elsewhere")


def _looks_authy(text: str) -> bool:
    low = text.lower()
    return any(h in low for h in _AUTH_HINTS) or bool(_AUTH_STATUS.search(low))


_CODE_IN_TEXT = re.compile(r"code=(\S+)")


def _refusal_code(err: ZeekrApiError) -> str:
    """The code a refused command came back with.

    The client words a refusal inside a 200 as `code=<code> message=<text>`,
    and the command trail records the code: a fixed 8500 would read the same
    for every refusal. Anything else - an HTTP status, a dropped connection,
    a refusal that came with no code at all (worded `code=None`) - has no
    code of its own and keeps the 8500 this mapping has always given it.
    """
    m = _CODE_IN_TEXT.match(str(err))
    return m.group(1) if m and m.group(1) != "None" else "8500"


# Capability codes on the new platform, mapped to the old catalogue's
# functionIds. Every row is justified by the vendor's own `functionName` label
# carried in the same payload, quoted here so the reasoning is checkable
# rather than remembered.
_CAPABILITY_CODES: dict[str, str] = {
    # plainly-named codes the old catalogue also uses
    "remote_control_lock_2":   "remote_control_lock_2",
    "remote_control_unlock_2": "remote_control_unlock_2",
    "remote_charge_2":         "remote_charge_2",
    "honk_flash":              "honk_flash",
    "parking_comfortable_2":   "parking_comfortable_2",
    "remote_purification":     "remote_purification",
    # service-shaped codes, read from their labels
    "C_RDU_2_2": "remote_control_open_2",       # 远程解锁-控制设备_后备箱 (tailgate)
    "C_RDU_2_3": "remote_control_unlock_2",     # 远程解锁-控制设备_车门 (doors)
    "C_RWS_1":   "remote_control_ventilate_2",  # 远程车窗微开 (window vent)
    "C_RWS_1_5": "remote_control_window_2",     # 远程车窗关闭 (windows)
    "C_RHL_1":   "honk_flash",                  # 远程闪灯鸣笛
    "C_RHL_2":   "honk_flash",                  # 单独闪灯
    "C_RHL_3":   "honk_flash",                  # 单独鸣笛
    # climate: several codes all mean "this car has remote climate"
    "remote_climate_control": "remote_climate_control_2",  # ZK空调服务不区分命令
    "C_PAA_1":  "remote_climate_control_2",     # 智能温控_PAA空调
    "C_PAA_12": "remote_climate_control_2",     # 智能温控入口
    "C_ZAF_1":  "remote_climate_control_2",     # 环境调节_空调远控指令
}

# Seat-heat positions, from the codes that name one seat each.
_SEAT_HEAT_POSITIONS: dict[str, str] = {
    "C_PAA_5_1": "front-left",    # …PAA座椅加热支持的位置_主驾
    "C_PAA_5_2": "front-right",   # …PAA座椅加热支持的位置_副驾
    "V_ZYJRZH_1_3": "front-left",   # 远程座椅加热转换-座椅位置_左前
    "V_ZYJRZH_1_4": "front-right",  # 远程座椅加热转换-座椅位置_右前
}

_WHEEL_HEAT_CODE = "C_PAA_6"      # …PAA是否支持方向盘加热


# No car read on this route so far has a sunroof, a shade or ventilated seats,
# so the codes for them are not known (#63). These are the vendor's words for
# them, as its labels have them on the original platform.
_FITTED_WORDS = {
    "天窗": "remote_control_skylight_2",  # sunroof
    "遮阳": "remote_control_curtain_2",   # shade
}
_SEAT_VENT_WORDS = "座椅通风"


def _enabled_row(row: dict) -> bool:
    """`paramValueUse` is the enable flag; "N"/"0"/blank mean not available."""
    use = row.get("paramValueUse")
    if use is None:
        return False
    text = str(use).strip()
    return bool(text) and text.upper() not in ("N", "0", "FALSE", "NO")


def translate_capabilities(rows: list[dict]) -> list[dict]:
    """New-platform catalogue -> the entry shape capabilities.py parses.

    The rule is deliberately asymmetric, because the two platforms describe a
    car at different resolutions:

      * a feature is ENABLED when a code for it is present, and
      * absence means "not fitted" ONLY for the features this catalogue
        actually enumerates.

    The distinction matters. The catalogue lists seat-heat positions one code
    per seat, so no seat-vent code is real evidence the car has none. But the
    climate entry is labelled 空调服务不区分命令 - "the AC service does not
    distinguish commands" - so it cannot say whether defrost exists, and
    reading its silence as "no defrost" would remove a control that works.
    Anything in that second class is left to the permissive default rather
    than being switched off on absence.

    An empty or unrecognised catalogue returns [] - the caller then keeps
    today's all-features behaviour, so this can never be worse than before.
    """
    if not rows:
        return []
    live = {r.get("functionCode") for r in rows if _enabled_row(r)}
    if not live:
        return []

    ids: set[str] = {_CAPABILITY_CODES[c] for c in live if c in _CAPABILITY_CODES}
    # A label that names one of those is enough, whatever its code: it has to win
    # over what is known of the car's series (capabilities.parse).
    labels = " ".join(str(r.get("functionName")) for r in rows
                      if _enabled_row(r) and r.get("functionCategory") == "remote_control")
    ids |= {fid for words, fid in _FITTED_WORDS.items() if words in labels}
    entries: list[dict] = []

    seats = sorted({pos for code, pos in _SEAT_HEAT_POSITIONS.items() if code in live})
    if "remote_climate_control_2" in ids:
        params = [
            # The service is undifferentiated, so defrost and AC are asserted
            # rather than discovered - see the docstring.
            {"nameKey": "climate_devices", "config": "AC;defrost"},
        ]
        if seats:
            params.append({"nameKey": "dpt_heat_loc", "config": ",".join(seats)})
        if _SEAT_VENT_WORDS in labels:
            params.append({"nameKey": "dpt_vent_loc", "config": "front-left,front-right"})
        if _WHEEL_HEAT_CODE in live:
            params.append({"nameKey": "steel_wheel_heating", "config": "true"})
        if "remote_control_ventilate_2" in ids:
            params.append({"nameKey": "window_ventilation", "config": "true"})
        entries.append({"functionId": "remote_climate_control_2",
                        "valueEnable": True, "paramsJson": params})
        ids.discard("remote_climate_control_2")

    if "remote_control_unlock_2" in ids:
        targets = ["door"]
        if "C_RDU_2_2" in live:
            targets.append("trunk")
        if "C_RDU_2_1" in live:            # 前备箱 (frunk)
            targets.append("hood")
        entries.append({"functionId": "remote_control_unlock_2", "valueEnable": True,
                        "paramsJson": [{"nameKey": "door", "config": ",".join(targets)}]})
        ids.discard("remote_control_unlock_2")

    entries.extend({"functionId": fid, "valueEnable": True} for fid in sorted(ids))
    return entries


def _translate_command(service_id: str, command: str,
                       parameters: list[dict] | None):
    """Legacy (serviceId, command, params) -> the new gateway's vocabulary.

    The new platform drops the `_2` suffix, and the parameter shapes differ
    per service. The climate family (RCE), air-clean (RCC), find / horn /
    lights (RHL) and windows (RWS) follow captures of the official app
    (2026-08-27..29), except the seat-ventilation key, which is inferred;
    charging start / stop (RCS) follows one from 2026-11-13. Run at a car:
    lock and unlock (RDL, RDU; #55), the tailgate and the frunk (RDU by
    target; #135), Find (RHL) on two cars, and the windows and the steering
    wheel on one (#60).

    Parameters pass through as the caller built them, unchecked: the whole
    list on RHL, RWS and the RCE fall-through (AC and defrost), the rcs.*
    entries on RCS. So a windows target no capture covered - the sunshade's,
    the sunroof's - still goes out, as does whatever fire_control is given
    on those paths.

    Returns None for a service with no branch here, and for an RDU target
    other than the tailgate's and the frunk's, so such a control fails
    loudly instead of sending a guessed body to a vehicle.
    """
    p = {q.get("key"): q.get("value") for q in (parameters or [])}

    if service_id == "RDL_2":                       # lock
        return "RDL", "start", [{"key": "door", "value": "all"}]

    if service_id == "RDU_2":
        # RDU is a general "open" service selected by target; the command
        # differs per target. Directions were checked against the car's own
        # centralLockingStatus, not the names: RDU+stop UNLOCKS, RDL+start
        # LOCKS. Mapped the other way round lock.lock silently unlocks the
        # car, which is why this was the one mapping held back until a second
        # owner had run the cycle on their own vehicle - two AU cars now lock
        # and unlock as written (#55). An unrecognised target still returns
        # None rather than guessing a direction on a door.
        target = p.get("target")
        if target == "trunk":                       # tailgate
            return "RDU", "stop", [{"key": "target", "value": "trunk"}]
        if target == "hood":                        # frunk: Unlock Frunk (#135)
            return "RDU", "start", [{"key": "target", "value": "hood"}]
        if target:
            return None
        return "RDU", "stop", [{"key": "door", "value": "all"}]   # unlock

    if service_id in ("RCE_2", "RCE"):
        level = p.get("rce.level")
        seat = p.get("rce.heat") or p.get("rce.ventilation")
        # Steering wheel: the switch fires it with no rce.level (the command
        # carries start/stop directly), and the captured body ALWAYS carries
        # rce.conditioner=5 on both on and off - without it the car does not
        # know which conditioner to stop, so the wheel would heat but never
        # turn off. Handle it before the level check so the switch path works.
        if seat == "steering_wheel":
            on = command if level is None else ("start" if str(level) != "0" else "stop")
            return "RCE", on, [{"key": "rce.heat", "value": "steering_wheel"},
                               {"key": "rce.conditioner", "value": "5"}]
        if level is not None and seat:
            # Seats move the seat name INTO the key and carry the level as the
            # value, with an rce.conditioner selector alongside.
            on = "start" if str(level) != "0" else "stop"
            kind = "heat" if p.get("rce.heat") else "vent"   # vent: inferred
            return "RCE", on, [{"key": f"rce.{kind}.{seat}", "value": str(level)},
                               {"key": "rce.conditioner", "value": "3"}]
        # AC and defrost both ride RCE with the parameters already built here
        # (defrost is rce.conditioner=2, captured exactly as this integration
        # sends it).
        return "RCE", command, list(parameters or [])

    if service_id in ("RCC_2", "RCC"):              # G-Clean / air cleaning
        return "RCC", command, [{"key": "rcc.conditioner", "value": "50"},
                                {"key": "rcc.ventilation", "value": "0"}]

    if service_id == "RHL":                         # find car / horn / lights
        # The app sends RHL unchanged, with the rhl value chosen per button -
        # horn-light-flash (Find), light-flash (lights). Pass it straight
        # through; the integration already builds the right value.
        return "RHL", command, list(parameters or [])

    if service_id == "RCS":                          # charging start / stop
        # Captured 2026-11-13: the app sends only the rcs.* flag (restart on
        # start, terminate on stop) - the legacy `operation` entry is dropped.
        # Goes out on the charge-manage route, not remote-control (see
        # ZeekrAdapter._send_control).
        return "RCS", command, [q for q in (parameters or [])
                                if str(q.get("key", "")).startswith("rcs.")]

    if service_id == "RWS_2":                        # windows / sunshade / sunroof
        # serviceId RWS (no _2); the target passes through (window /
        # ventilate / sunshade / sunroof). The captures held window and
        # ventilate; the car they came from has neither a sunshade nor a
        # sunroof (#63). start = open/down, stop = close/up.
        return "RWS", command, list(parameters or [])

    return None


def _wrap_vehicle_status(data: Any) -> Any:
    """Give the new gateway's status payload the old platform's nesting.

    Old platform:  data = {"vehicleStatus": {basicVehicleStatus,
                            additionalVehicleStatus, updateTime}}
    New gateway:   data = {basicVehicleStatus, additionalVehicleStatus,
                            updateTime}

    Every consumer reads through the "vehicleStatus" level, so without this the
    entire entity set reads unknown while the payload sits right there - and
    the few entities that read top-level fields keep working, which makes the
    symptom look like anything but a missing key. The keys are MOVED under
    vehicleStatus rather than copied - see the note at the move below for why a
    copy is worse than it sounds.

    `updateTime` is carried in too, and it is not cosmetic: it is the car's own
    stamp on the snapshot, which Car Reported At walks for at
    vehicleStatus.updateTime. On a real old-platform car it lives INSIDE
    vehicleStatus; the new gateway flattens it to the top level, so leaving it
    out blanked the one sensor whose whole job is to reveal a stale snapshot -
    exactly #24's failure, where a parked Geely stops reporting and the cloud
    keeps serving the last fix. Found on #53: a car that had driven 18 km still
    read `home` with nothing saying the data was old.
    """
    if not isinstance(data, dict) or "vehicleStatus" in data:
        return data
    if "basicVehicleStatus" not in data and "additionalVehicleStatus" not in data:
        return data
    # MOVE the keys rather than copying them. A copy leaves a second path to
    # every field - basicVehicleStatus.* as well as
    # vehicleStatus.basicVehicleStatus.* - and the full-exposure sensor sweep
    # skips only curated paths, which all start "vehicleStatus.". Every
    # duplicate therefore becomes an extra raw diagnostic entity: roughly two
    # hundred of them on this car, each a twin of one already on the list.
    moved = ("basicVehicleStatus", "additionalVehicleStatus", "updateTime")
    wrapped = {k: v for k, v in data.items() if k not in moved}
    wrapped["vehicleStatus"] = {k: v for k, v in data.items() if k in moved}
    return wrapped


class ZeekrAdapter(CommandTrail):
    """GeelyApi-shaped wrapper around ZeekrClient for the new platform."""

    def __init__(self, *, email: str, vin: str, user_id: str,
                 access_token: str, refresh_token: str,
                 hf_token: str = "", vehicle_model: str = "",
                 password: str = "", country_code: str = "AU",
                 timezone: str = "UTC", hf_expiry: int = 0,
                 gateway: str | None = None, enc_vin: str = "",
                 profile: ZeekrRegion | None = None) -> None:
        self.vin = vin
        self.user_id = user_id
        # The new gateway's catalogue rows as it sent them, from the last
        # fetch on the token route (#63). The translated list that reaches
        # the bundle drops every code this file has no rule for, which is
        # exactly what a diagnostics report must show for a feature not yet
        # mapped - the seat-vent, sunroof and sunshade codes among them.
        self.new_catalogue_rows: list[dict] = []
        self._email = email
        self._password = password
        self._country_code = country_code
        # HF JWT expiry as an absolute epoch, from the entry (0 = unknown).
        self._hf_expiry_ts: int = int(hf_expiry) if hf_expiry else 0
        self._client = ZeekrClient(email=email, password="", gateway=gateway,
                                   vehicle_model=vehicle_model, profile=profile)
        self._client.timezone = timezone
        self._client.country_code = country_code
        self._client.access_token = access_token
        self._client.refresh_token = refresh_token
        self._client.user_id = user_id
        self._client.hf_token = hf_token or None
        # Set only for vehicles that live on the new platform; selects the
        # new-gateway status path in vehicle_status() below.
        self._client.enc_vin = enc_vin or ""
        # So the client's error text leaves the VIN out (ZeekrClient.vin).
        self._client.vin = vin or ""
        # Set when a silent HF renewal happened; the coordinator persists the
        # new tokens + expiry into the config entry after the next poll.
        self.hf_dirty = False
        # One renewal at a time, and a count of them, so callers that found
        # the session dead together sign in once between them (_renew_hf).
        self._renew_lock = threading.Lock()
        self._renewals = 0
        self._charge_refused = False

    def take_renewed_session(self) -> tuple[str, int, str, str] | None:
        """Return (hf_token, expiry_ts, access_token, refresh_token) when a
        silent renewal happened since the last poll (clearing the dirty flag),
        else None. The renewal re-mints the new-platform pair along with the
        HF JWT, so the entry should hold the tokens HA last minted, not the
        ones from setup that it has since replaced. The coordinator persists
        the fresh session once per poll; HA drives polls sequentially, so the
        plain flag needs no locking."""
        if not self.hf_dirty:
            return None
        self.hf_dirty = False
        c = self._client
        return (c.hf_token or "", self._hf_expiry_ts,
                c.access_token or "", c.refresh_token or "")

    # ---- helpers ----------------------------------------------------------

    def _renew_hf(self, seen: int | None = None) -> None:
        """The app's silent renewal, mirrored: password -> IDaaS tokenValue ->
        tspCode -> both sessions re-minted.

        This re-mints the new-platform access token as well as the HF JWT.
        Renewing only the HF side leaves `access_token` frozen at whatever
        the config entry holds, and that token is single-session
        server-side: once the phone app signs in, the stored one is
        superseded and every new-gateway call answers `079021 The account
        is currently logged in elsewhere` permanently, because nothing
        ever replaces it. login_tsp re-mints the snc session and calls
        login_hf itself, so one call recovers both.

        `seen` is the renewal count the caller's session came from. A caller
        that waited behind another's renewal finds the count moved and uses
        that session: a poll and a command that found the session dead
        together each signed in, every password login signs the phone app
        out, and the second could end the session the first had just made.
        """
        with self._renew_lock:
            if seen is not None and seen != self._renewals:
                return
            if not self._password:
                raise ZeekrAuthError(
                    "no stored password for HF renewal - reauthenticate")
            token_value = ZeekrIdaas(country=self._country_code, profile=self._client.profile).login_by_email_password(
                self._email, self._password)
            self._client.login_tsp(token_value)
            self._hf_expiry_ts = int(time.time()) + self._client.hf_expires_in
            self.hf_dirty = True
            self._renewals += 1

    def _hf_expired(self) -> bool:
        if not self._client.hf_token:
            return True
        # Renew an hour early so a poll never rides an expiring token.
        return self._hf_expiry_ts > 0 and time.time() > self._hf_expiry_ts - 3600

    def _authed(self, fn, *args):
        """Run one authenticated call. Ensures a live HF JWT first (silent
        renewal from the stored password when near expiry), and on an
        auth-looking failure renews once and retries. A renewal failure or a
        second auth-y failure raises GeelyAuthError -> the HA reauth flow."""
        seen = self._renewals
        try:
            if self._hf_expired():
                self._renew_hf(seen)
                seen = self._renewals
            return fn(*args)
        except (ZeekrAuthError, ZeekrApiError) as exc:
            if isinstance(exc, ZeekrApiError) and not _looks_authy(str(exc)):
                raise
            try:
                self._renew_hf(seen)
                return fn(*args)
            except (ZeekrAuthError, ZeekrApiError) as exc2:
                # A non-authy failure on the retried call is a transient
                # gateway error, not a credential problem - let it propagate
                # (the coordinator counts it toward its failure tolerance).
                if isinstance(exc2, ZeekrApiError) and not _looks_authy(str(exc2)):
                    raise
                raise GeelyAuthError(str(exc2)) from exc2

    def _note_text(self, text: Any) -> str:
        """The trail's own scrub, after taking out what the client's error
        text leaves out (ZeekrClient.hidden): the vehicle token above all,
        which addresses and controls the car and goes out with every command
        on the new route. Text that did not come from the client - a timeout,
        say - passes this way too. The VIN is shortened to its last four
        characters, as on the original platform, not masked."""
        return super()._note_text(self.without_secrets(text))

    def without_secrets(self, text: Any) -> str:
        """`text` with what the client's error text leaves out
        (ZeekrClient.hidden) masked and the VIN shortened to its last four
        characters, in any case (_shorten_vin), for the trail and for a
        caller that words an error of its own around one from here - the
        coordinator's warning, UpdateFailed, an action's error. An error
        raised outside the client (a socket's, a parser's) was never scrubbed
        where it was raised."""
        vin = self._client.vin
        out = hide_values(str(text), [v for v in self._client.hidden() if v != vin])
        return cut_short(_shorten_vin(out, vin))

    def hidden(self) -> tuple:
        """What the client's error text leaves out (ZeekrClient.hidden), for
        a caller that masks it itself: the diagnostics report, which masks
        the VIN where the trail shortens it."""
        return self._client.hidden()

    # ---- x-vin -------------------------------------------------------------

    @property
    def enc_vin(self) -> str:
        """The new-platform vehicle token in use, "" when the entry has none."""
        return self._client.enc_vin or ""

    def adopt_enc_vin(self, value: str) -> None:
        """Take a token derived at setup into use for this session."""
        self._client.enc_vin = value or ""

    @property
    def car_refused(self) -> bool:
        """Whether the last probe found the car turned away (079001) rather
        than the token. On the cars seen so far there is no token to paste
        for such a car: the app reads it by its plain VIN (#106)."""
        return self._client.car_refused

    @property
    def probe_summary(self) -> str:
        """What each known build drew in the last probe that matched none and
        was not a refusal of the car; "" otherwise. Setup's warning names it."""
        return self._client.probe_summary

    def probe_x_vin(self, vin: str) -> str:
        """Derive and gateway-verify the x-vin from the plain VIN, "" when no
        known app build matches. Runs through the renewal wrapper so a dead
        session is renewed once and retried rather than read as "no build
        matched" - the probe raises in that case precisely so this can happen.
        """
        return self._authed(self._client.probe_x_vin, vin) or ""

    def new_gateway_lists_vehicle(self) -> bool | None:
        """Whether the new gateway's garage has this car at all: True or
        False, or None when its answer cannot tell.

        An account on the new app can have a car the new gateway does not
        list: its vehicle list answers ok with no vehicles, the car is read and
        commanded by plain VIN on the old route, and the app sends an x-vin to
        no endpoint that serves it - a pasted token turns every read into
        `079001`. No key can be missing for such a car. A list whose records
        carry no recognisable VIN cannot rule this car out, and neither can an
        answer in no shape the client reads, which is not an empty garage:
        both are None. The caller takes the x-vin Repairs issue down only on a
        False, since a car that has since moved to the new gateway must keep
        the one hint that says where its token goes, and gives the advice to
        paste a token only on a True.

        The garage's VIN is this car's in any letter case: a
        re-authentication takes one that differs only in case for the same
        car and keeps the entry's spelling (#126), so the garage can list it
        in another case than this entry holds, and matched as it stood it
        read as a car the garage does not hold.
        """
        records = self._authed(self._client.vehicle_list_bff)
        if records is None:
            return None
        vins = [vehicle_vin(r) for r in records]
        own = (self.vin or "").upper()
        if own and any(vin.upper() == own for vin in vins if vin):
            return True
        if records and not any(vins):
            return None
        return False

    # ---- coordinator surface ----------------------------------------------

    def vehicle_status(self) -> dict:
        """Full response (code/data/...) so the coordinator's success-code
        check works unchanged against the real gateway codes.

        A vehicle with an `x-vin` token lives on the new platform, where
        the old one answers 8060 (VIN unknown); read it from the new
        gateway instead, then normalise the envelope so nothing
        downstream has to know which platform answered.
        """
        if self._client.enc_vin:
            resp = self._authed(self._client.vehicle_status_new_resp)
            if isinstance(resp, dict):
                # This gateway reports success as "000000", not 1000.
                if str(resp.get("code")) in ("000000", "0"):
                    resp = {**resp, "code": 1000}
                resp = {**resp, "data": _wrap_vehicle_status(resp.get("data"))}
            return resp
        return self._authed(self._client.vehicle_status_resp,
                            self.vin, self.user_id)

    def request_position_refresh(self) -> dict:
        """Wake the car for a fresh GPS fix (PAI - position acquisition).

        The new gateway never streams position: the status payload carries the
        last *located* fix and only refreshes when something asks the car for
        one, which is why a migrated car's map could sit hours stale while every
        other value was live (#53). The Geely app fires this on every map open.

        Capture-verified on the new gateway (2026-08-29): the request is
        serviceId PAI with a single `pai=1` parameter, sent through the same
        control route as any other new-platform command. The legacy
        `operation=4` parameter is rejected here (037000 parameter incorrect),
        so only `pai=1` is sent. PAI *acquires* a position - there is no
        variant of it that moves or opens the car - so unlike the lock/unlock
        mapping its failure mode is benign.

            {"command": "start", "serviceId": "PAI",
             "setting": {"serviceParameters": [{"key": "pai", "value": "1"}]}}

        The gateway ACKs immediately; the fresh fix lands in the status payload
        a few seconds later, which the next poll reads.

        A car without an x-vin token is woken on the old route, with the body
        the iOS app (ZUOverseaSEAApp 1.3.2) was captured sending for an
        Australian EX5 whose account signs in on the new app but whose car the
        new gateway does not list (2026-10-28, code 1000, operationResult 1):
        `latest: false`, `pai=1` alone and no operationScheduling. That car
        used to get no wake at all, so its map only moved when the phone app
        happened to ask.
        """
        self._position_asked = time.monotonic()
        if self._client.enc_vin:
            return self._authed(self._client.control_new_resp, "PAI", "start",
                                [{"key": "pai", "value": "1"}])
        body = {
            "command": "start",
            "creator": "tc",
            "latest": False,
            "serviceId": "PAI",
            "serviceParameters": [{"key": "pai", "value": "1"}],
            "timestamp": str(int(time.time() * 1000)),
            "userId": str(self.user_id),
        }
        return self._authed(self._client.control_resp, self.vin, body)

    # The state block is not mapped on this platform, on either route. Said
    # here as well as by raising, so the platforms leave out the entities that
    # live only on it and the poll stops asking - see helpers.api_serves (#88).
    serves_state = False

    @property
    def serves_charge_server(self) -> bool:
        """The schedules: served on the new gateway's charge-manage service
        (capture-verified 2026-11-13) when the car has an x-vin. The
        charge-server route without a token is still unmapped.

        Tied to the token alone: setup purges the schedule entities by this
        (_purge_unserved_entities), right after a first refresh that reads
        the schedule, and a 079001 has come and gone on the same token between
        starts - one refusal must not take the entities' names and areas."""
        return bool(self._client.enc_vin)

    @property
    def reads_charge_server(self) -> bool:
        """Whether the poll still reads the schedules this session: false
        once a read of them has failed for good - see _authed_charge."""
        return not self._charge_refused

    # The scheduled trip's write has not been captured on this route, so the
    # service stops before it reads (helpers.api_serves).
    serves_trip_write = False

    @property
    def stores_window_only_with_start(self) -> bool:
        """The charge-manage service keeps a charging window only when it
        arrives with `start`: sent with `stop` it is acknowledged and dropped
        (verified 2026-11-13). A window change has to be refused at the time
        entity while the schedule is off - only the caller can tell a change
        from the switch re-sending what it last read."""
        return bool(self._client.enc_vin)

    def can_send(self, service_id: str) -> bool:
        """Whether control() would send this serviceId rather than refuse it.

        Without an x-vin every command goes the legacy route, which takes any
        serviceId; with one, only what _translate_command maps goes out."""
        if not self._client.enc_vin:
            return True
        return _translate_command(service_id, "start", None) is not None

    def vehicle_status_state(self) -> dict:
        raise NotImplementedError(
            "new-platform status/state endpoint not mapped yet"
        )

    def _authed_charge(self, fn, *args, read: bool = False):
        """_authed for the charge-manage service, minus what costs a login.

        A 079001 comes as HTTP 401, so _authed reads it as a dead session
        and renews - a password login that signs the phone app out - and the
        poll, which reads the schedules, would do it again every few cycles.
        The client reads 079001 as a refusal of the car, not of the token
        (zeekr_client._car_refused), and only one EX2 has answered this
        service so far. So a 079001 here renews nothing and is raised as a
        refusal, worded `code=079001 ...` so a command's refusal keeps its
        code. It is taken out inside the call, before _authed sees it -
        caught after, the renewal would already have happened.

        What stops the poll's schedule reads for the session
        (reads_charge_server): a 079001 on any call; an auth error out of a
        schedule read (`read=True`); an auth error out of a write or a press
        that a renewal went through for and did not cure; and any failure of
        a read a renewal had just been spent on, a timeout included - so the
        reads cost one login at most. A write or a press whose sign-in itself
        failed does not stop them: one bad moment at the sign-in service
        during a press would otherwise freeze the schedule until a restart.

        Once the reads have stopped, a call renews only for a session that
        is gone - replaced by another sign-in, or missing - which the next
        poll would renew anyway. The diagnostics sweep, a schedule write and
        a charging press do not ask reads_charge_server, and on a car whose
        charge-manage answers 403 each would spend another login; there the
        answer comes back as the refusal it is. A restart or a reauth starts
        a new session with the reads on."""
        tries = []

        def call():
            tries.append(1)
            try:
                return fn(*args)
            except ZeekrApiError as exc:
                if _car_refused(exc):
                    raise _ChargeRefused(str(exc)) from exc
                raise
        try:
            if self._charge_refused:
                try:
                    return call()
                except (ZeekrAuthError, ZeekrApiError) as exc:
                    if not (isinstance(exc, ZeekrAuthError)
                            or any(h in str(exc).lower() for h in _SESSION_REPLACED)):
                        raise
            return self._authed(call)
        except _ChargeRefused as exc:
            self._stop_charge_reads("The charging service refused this car", exc)
            raise ZeekrApiError(f"code=079001 message={exc}") from exc
        except GeelyAuthError as exc:
            # A second try means the renewal went through and changed nothing.
            if read or len(tries) > 1:
                self._stop_charge_reads(
                    "A charging-service call ended in a sign-in error", exc)
            raise
        except Exception as exc:  # noqa: BLE001 - re-raised; only counted
            if read and len(tries) > 1:
                self._stop_charge_reads(
                    "A schedule read failed again on a fresh session", exc)
            raise

    def _stop_charge_reads(self, what: str, exc: Exception) -> None:
        # The reason is any exception the call raised, so it goes through the
        # client's scrub here: a warning is on a default install's log.
        if not self._charge_refused:
            _LOGGER.warning(
                "%s (%s): the schedule is not read again this session",
                what, self._client.without_secrets(exc))
        self._charge_refused = True

    def charge_server_get(self, biz_type: str) -> dict:
        """The legacy charge-server slot read, answered from charge-manage.

        Slots 2 / 6 (the charging schedule) come from getChargingPlan and are
        handed back in the bizType-6 shape the switch and time entities read
        (bcCycleActive / rbcStartTime / rbcEndTime / rbcTarget). Slot 4 (the
        Scheduled trip) is getLatestTravelPlan, whose fields already match.

        An answer whose code is not the gateway's success is handed back as
        it came, as vehicle_status does: the callers check the code, and a
        refusal translated into an empty schedule would replace the good copy
        and have the next On write the switch's default window over the car's.
        """
        if not self._client.enc_vin:
            raise NotImplementedError(
                "new-platform charge-server GET not mapped yet")
        if str(biz_type) in ("2", "6"):
            fetch = self._client.charging_plan_new
        elif str(biz_type) == "4":
            fetch = self._client.travel_plan_new
        else:
            raise NotImplementedError(
                f"new-platform charge-server bizType {biz_type} not mapped yet")
        resp = self._authed_charge(fetch, read=True)
        if not isinstance(resp, dict) or str(resp.get("code")) not in ("000000", "0"):
            return resp
        raw = resp.get("data")
        raw = raw if isinstance(raw, dict) else {}
        if str(biz_type) == "4":
            return {**resp, "code": 1000, "data": raw}
        return {**resp, "code": 1000, "data": {
            "bcCycleActive": "true" if raw.get("bcCycleActive") in (True, "true", "1", 1) else "false",
            "bcTempActive": "true" if raw.get("bcTempActive") in (True, "true", "1", 1) else "false",
            "rbcStartTime": raw.get("startTime") or "",
            "rbcEndTime": raw.get("endTime") or "",
            "rbcTarget": str(raw.get("target") or "2"),
            "timerId": raw.get("timerId"),
        }}

    def scheduled_charging_set(self, *, command: str, start_time: str = "",
                               end_time: str = "", rbc_target: str = "2",
                               **_: Any) -> dict:
        """Scheduled charging on/off and window, via setChargingPlan.

        `stop` goes out as the app sends it, without a window: the service
        drops one sent with `stop` anyway, and the switch's `stop` carries
        only what it last read. A window change while off is refused before
        it gets here (stores_window_only_with_start). A refusal comes back
        as GeelyControlError with its code, as control() does."""
        if not self._client.enc_vin:
            raise NotImplementedError(
                "new-platform charge-server write not mapped yet")
        if command != "start":
            start_time = end_time = ""

        def send() -> dict:
            try:
                return self._ok_1000(self._authed_charge(
                    lambda: self._client.set_charging_plan_new(
                        command=command, start_time=start_time,
                        end_time=end_time, target=rbc_target)))
            except ZeekrApiError as e:
                raise GeelyControlError(_refusal_code(e), str(e)) from e

        return self._recorded(
            f"scheduled_charging {command}",
            {"start": start_time, "end": end_time, "target": rbc_target},
            send)

    def scheduled_trip_set(self, **_: Any) -> dict:
        raise NotImplementedError(
            "new-platform scheduled trip write not mapped yet")

    @staticmethod
    def _ok_1000(resp: Any) -> Any:
        """The new gateway's 000000 is the integration's 1000."""
        if isinstance(resp, dict) and str(resp.get("code")) in ("000000", "0"):
            return {**resp, "code": 1000}
        return resp

    def rapid_climate(self, *, ac: bool, temp: str,
                      heat_seats: list[str] | None = None,
                      vent_seats: list[str] | None = None,
                      vlt: bool = False, sw: bool | None = None,
                      level: str = "3", duration: str = "90",
                      **_: Any) -> dict:
        """Rapid warm / cool on the new gateway (capture-verified 2026-08-29).

        The new platform does not use the legacy charge-server bizType-7
        write; it has a dedicated endpoint (setSmartTemp / serviceId PAA)
        with an object body. Warming carries the seat-heat block and sw;
        cooling carries an (empty, on this trim) ventilation list. The
        cabin itself is driven by ac + temp either way.

        A car without an x-vin gets the charge-server bizType 7 write instead,
        in the shape the iOS app (ZUOverseaSEAApp 1.3.2) was captured sending
        for an Australian EX5 the new gateway does not list (2026-10-29, both
        answered code 1000 with a `ctrl.paa.exec` echo): the same keys for
        warming and cooling, the unused seat list sent empty, duration 180 and
        no window-vent keys. `duration`, `vlt` and the probe service's `extra`
        are not applied on that route: the body stays the captured one.
        """
        if not self._client.enc_vin:
            body = {
                "sw": "true" if sw else "false",
                "ac": "true" if ac else "false",
                "ventilation": [{"pos": p, "level": level}
                                for p in vent_seats or []],
                "scheduleList": [],
                "temp": temp,
                "bizType": 7,
                "paa": "0",
                "duration": "180",
                "timestamp": str(int(time.time() * 1000)),
                "command": "immediately",
                "heat": [{"pos": p, "level": level} for p in heat_seats or []],
            }

            def send_old() -> dict:
                try:
                    return self._authed(self._client.charge_server_post,
                                        self.vin, body)
                except ZeekrApiError as e:
                    # A refusal, as on the token route below.
                    raise GeelyControlError(_refusal_code(e), str(e)) from e

            return self._recorded(
                "rapid_climate",
                {"temp": temp, "ac": body["ac"], "heat": body["heat"],
                 "ventilation": body["ventilation"], "sw": body["sw"]},
                send_old)
        setting = {
            "ac": "true" if ac else "false",
            "duration": str(duration),
            "mode": "",
            "paa": "0",
            "scheduledTime": "",
            "sw": "true" if sw else "false",
            "temp": temp,
            "timerId": "",
        }
        if heat_seats:
            setting["heat"] = [{"level": level, "pos": p} for p in heat_seats]
        else:
            # Rapid cool: the captured body on this trim sent an empty
            # ventilation list (this car has no ventilated seats); the cool
            # comes from ac + temp. A car with ventilated seats can populate
            # this once captured.
            setting["ventilation"] = []

        def send() -> dict:
            try:
                resp = self._authed(self._client.set_smart_temp_new, setting)
            except ZeekrApiError as e:
                # A refusal, as on the control route: the trail keeps its
                # code, and the climate entity shows it as one rather than
                # logging a traceback for a car that was busy.
                raise GeelyControlError(_refusal_code(e), str(e)) from e
            if isinstance(resp, dict) and str(resp.get("code")) in ("000000", "0"):
                resp = {**resp, "code": 1000}
            return resp

        return self._recorded(
            "rapid_climate",
            {"temp": temp, "ac": setting["ac"], "heat": setting.get("heat"),
             "ventilation": setting.get("ventilation"), "sw": setting["sw"]},
            send)

    def rapid_ignores(self) -> frozenset[str]:
        """The rapid_climate arguments this entry's route leaves out of the body.

        Both routes send the app's captured body and nothing more, which the
        fire_rapid probe has to be able to say: its log line listed `extra` as
        sent, and a probe that probed nothing read as a car ignoring the field.
        """
        if self._client.enc_vin:
            return frozenset({"vent_seats", "vlt", "extra"})
        return frozenset({"vlt", "extra"})

    def fetch_capabilities(self) -> list[dict]:
        """The catalogue, in the shape capabilities.py parses.

        A vehicle addressed by an x-vin token is asked on the new gateway and
        its rows are translated. A vehicle without one is read from the old
        platform - the status read and the commands already go there - so its
        catalogue is asked there too, on the route the app itself uses with
        the HF JWT, and comes back in the old catalogue's own shape. Before,
        such an entry got no catalogue at all, and every feature was created
        whether the car has it or not (#63). A failure on either route is
        deliberately swallowed: losing the catalogue must cost a car its
        feature *filtering*, never its entities - an empty list is
        capabilities.py's permissive all-features view.
        """
        if not self._client.enc_vin:
            try:
                rows = self._authed(self._client.fetch_capabilities, self.vin)
            except (ZeekrAuthError, ZeekrApiError, GeelyAuthError) as err:
                # The old platform no longer knows a migrated car (8060 on its
                # reads), so such a car keeps the empty catalogue it always had.
                _LOGGER.debug("old-platform capability fetch failed: %s",
                              self.without_secrets(err))
                return []
            # Rows that name no function would still count as a catalogue, one
            # naming nothing - which hides every feature it gates, not none.
            rows = [r for r in rows or [] if r.get("functionId")]
            _LOGGER.debug("old-platform capabilities: %d row(s)", len(rows))
            return rows
        try:
            rows = self._authed(self._client.capabilities_new)
        except (ZeekrAuthError, ZeekrApiError, GeelyAuthError) as err:
            _LOGGER.debug("new-platform capability fetch failed: %s",
                          self.without_secrets(err))
            return []
        self.new_catalogue_rows = [dict(r) for r in rows or []]
        entries = translate_capabilities(rows or [])
        _LOGGER.debug("new-platform capabilities: %d row(s) -> %d entry/entries",
                      len(rows or []), len(entries))
        return entries

    # ---- platform surface --------------------------------------------------

    def control(self, service_id: str, parameters: list[dict] | None = None,
                command: str = "start", duration: int = 0, *,
                latest: bool = False) -> dict:
        """PUT /remote-control/vehicle/telematics/{vin} with the same body
        the legacy client sends (operationScheduling included, or the
        `latest: true` shape when asked for, as in GeelyApi.control). The new
        route below has its own body, so the flag does not apply there.

        Each command goes into the command trail, as on GeelyApi: the record
        of what Geely's server answered, which is all there is to go on when
        a press it accepted does nothing in the car (#104)."""
        return self._recorded(
            f"{service_id} {command}", parameters or [],
            lambda: self._send_control(service_id, parameters, command,
                                       duration, latest))

    def _send_control(self, service_id: str, parameters: list[dict] | None,
                      command: str, duration: int, latest: bool) -> dict:
        body = {
            "command": command,
            "creator": "tc",
            "serviceId": service_id,
            "serviceParameters": parameters or [],
            "timestamp": str(int(time.time() * 1000)),
            "userId": str(self.user_id),
        }
        if latest:
            body["latest"] = True
        else:
            body["operationScheduling"] = {
                "duration": duration, "interval": 0, "occurs": 1,
                "recurrentOperation": False,
            }
        try:
            if self._client.enc_vin:
                # New-platform vehicle: the old platform does not know this VIN
                # (8060), so a command sent there fails exactly as a status
                # read does. The new route takes a different body, so the
                # legacy fields built above are simply not sent.
                mapped = _translate_command(service_id, command, parameters)
                if mapped is None:
                    raise GeelyControlError(
                        "unsupported",
                        f"{service_id} is not mapped for the new platform yet")
                new_id, new_cmd, new_params = mapped
                # Which endpoint a command went out is otherwise invisible: both
                # routes surface the same code=... string, so this is the only
                # way to tell a new-platform send from a legacy one from a log.
                if new_id == "RCS":
                    _LOGGER.debug(
                        "control %s/%s -> NEW route POST /ms-charge-manage/"
                        "api/v1.0/charge/control (x-vin header)",
                        service_id, command)
                    resp = self._authed_charge(self._client.charge_control_new,
                                               new_cmd, new_params)
                    return self._ok_1000(resp)
                _LOGGER.debug(
                    "control %s/%s -> NEW route POST /ms-remote-control/"
                    "v1.0/remoteControl/control (x-vin header)",
                    service_id, command)
                resp = self._authed(self._client.control_new_resp,
                                    new_id, new_cmd, new_params)
                if isinstance(resp, dict) and str(resp.get("code")) in ("000000", "0"):
                    resp = {**resp, "code": 1000}
                return resp
            _LOGGER.debug(
                "control %s -> LEGACY route PUT /remote-control/vehicle/"
                "telematics/<vin> (no x-vin set)", service_id)
            return self._authed(self._client.control_resp, self.vin, body)
        except GeelyAuthError:
            raise
        except ZeekrApiError as e:
            raise GeelyControlError(_refusal_code(e), str(e)) from e
