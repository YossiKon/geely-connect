"""Config flow for Geely (international).

Multi-step setup:
  1. user enters email + country code → cidpsso captcha + OTP send
  2. user types the 6-digit code → cidpsso login → token
  3. (auto) list_vehicles → if multiple unconfigured vehicles, user picks one
  4. (auto) provision per-device mTLS cert → store paths in ConfigEntry data

Each VIN gets its own ConfigEntry (unique_id = email:vin). The flow can
be re-run to add additional vehicles on the same account; already-
configured VINs are filtered out of the picker.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import unicodedata
from collections.abc import Iterable
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow, FlowResult
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    CountrySelector,
    CountrySelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.util import dt as dt_util

from . import api as geely_api
from .const import (
    CONF_BATTERY_KWH,
    CONF_BETA_FEATURES,
    CONF_EXTERIOR_TEMP_OFFSET,
    CONF_FULL_EXPOSURE,
    CONF_IMAP_ENTRY_ID,
    CONF_IMAP_FILTER,
    CONF_IMAP_OTP_REGEX,
    CONF_IMAP_REAUTH_RETRIES,
    CONF_PLATFORM,
    CONF_REGION,
    CONF_ZEEKR_ACCESS_TOKEN,
    CONF_ZEEKR_ENC_VIN,
    CONF_ZEEKR_HF_EXPIRY,
    CONF_ZEEKR_HF_TOKEN,
    CONF_ZEEKR_PASSWORD,
    CONF_ZEEKR_REFRESH_TOKEN,
    CONF_ZEEKR_REGION,
    DEFAULT_IMAP_FILTER,
    DEFAULT_IMAP_OTP_REGEX,
    DEFAULT_ZEEKR_REGION,
    IMAP_ENTRY_NONE,
    MAX_IMAP_REAUTH_RETRIES,
    MIN_IMAP_REAUTH_RETRIES,
    ZEEKR_REGION_EU,
    ZEEKR_REGIONS,
    CONF_STORE_PASSWORD,
    DEFAULT_COUNTRY_CODE,
    DEFAULT_PLATFORM,
    DEFAULT_REGION,
    PLATFORMS,
    PLATFORM_ZEEKR,
    LOCAL_KEY_REGIONS,
    UNSUPPORTED_REGIONS,
    region_config,
    resolve_vehicle_region,
    DEFAULT_POLL_MODE,
    DEFAULT_PRESSURE_UNIT,
    POLL_PROFILES,
    PRESSURE_UNITS,
    SUPPORTED_COUNTRIES,
    CONF_CERT_PATH,
    CONF_CIDPSSO_TOKEN,
    CONF_COUNTRY_CODE,
    CONF_DEVICE_ID,
    CONF_DEVICE_IDFA,
    CONF_DEVICE_IDFV,
    CONF_EMAIL,
    CONF_KEY_PATH,
    CONF_LEGACY_CERT_PATHS,
    CONF_POLL_MODE,
    CONF_PRESSURE_UNIT,
    CONF_PROXIMITY_BLUETOOTH,
    CONF_PROXIMITY_PHONES,
    CONF_PROXIMITY_SINCE,
    CONF_USER_ID,
    CONF_VEHICLE_NICKNAME,
    CONF_VIN,
    DOMAIN,
)
from .helpers import (
    PasswordKeyError,
    by_registry_id,
    legacy_material_dirs,
    password_encrypt,
    quote_failure,
    vehicle_metadata,
)
from .imap_reauth import (
    ImapCaptchaUnreachableError,
    ImapConfigMissingError,
    ImapReauthError,
    ImapSendError,
    async_login_via_imap,
    entry_imap_config,
    imap_entry_choices,
    validate_otp_regex,
)
from .region_keys import LocalRegionKeysError, load_region_backend
from .zeekr_regions import (
    RegionKeysError, ZeekrRegion, load_region_profile,
)
from .zeekr_client import (
    CALL_GARAGE,
    CALL_NEW_GARAGE,
    CALL_SIGN_IN,
    ZeekrApiError,
    ZeekrAuthError,
    ZeekrClient,
    ZeekrIdaas,
    call_name,
    clean_x_vin,
    named_call,
    vehicle_nickname,
    vehicle_vin,
)

_LOGGER = logging.getLogger(__name__)


# SECURITY: the VIN and user_id are taken from the Geely backend's JSON and
# then flow into filesystem paths (cert/key/pin storage) and into the hand-built
# raw HTTP request line. Without validation a malicious or compromised backend
# could return a VIN like "../../config/..." (path traversal / arbitrary file
# write) or one containing CR/LF (HTTP request-line injection). We accept only
# conservative identifier characters and reject anything else.
# \Z, not $: in Python `$` also matches immediately before a trailing newline,
# so "L6T...\n" satisfied `^[A-Za-z0-9]{8,20}$` and passed this gate. The
# transport's CR/LF guard caught it downstream, but this is meant to be the
# first line of defence, not the second.
_VIN_RE = re.compile(r"\A[A-Za-z0-9]{8,20}\Z")
_USER_ID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z")

# Unique-id suffixes of the four tire-pressure sensors. Mirrors sensor.py,
# kept here so the options flow does not import a platform module. The unit
# codes ARE Home Assistant's pressure strings, so no translation is needed.
_TIRE_UNIQUE_ID_KEYS = (
    "tire_pressure_fl", "tire_pressure_fr", "tire_pressure_rl", "tire_pressure_rr",
)


# How long after a code was sent a form opened again still asks for it, in
# seconds. Later, the code has most likely run out, or never came.
_CODE_WAIT = 600


def _choice(field: str, values: Iterable[str]) -> SelectSelector:
    """A closed list whose choices the browser words in its reader's language:
    selector.<field>.options in strings.json and the translations, whose keys
    Home Assistant takes in small letters only."""
    return SelectSelector(SelectSelectorConfig(
        options=[value.lower() for value in values], translation_key=field))


def _country() -> CountrySelector:
    """The countries, which Home Assistant names and sorts in its reader's
    language (before 2026.2 in English, outside Chrome). A closed list as
    well: a country typed in by hand is how somebody gets no code."""
    return CountrySelector(CountrySelectorConfig(countries=list(SUPPORTED_COUNTRIES)))


def _valid_vin(vin: Any) -> bool:
    return isinstance(vin, str) and bool(_VIN_RE.match(vin))


def _normalized_vin(vin: Any) -> Any:
    """Compare valid identifiers case-insensitively without sanitizing bad input."""
    return vin.upper() if _valid_vin(vin) else vin


def _valid_user_id(uid: Any) -> bool:
    return isinstance(uid, str) and bool(_USER_ID_RE.match(uid))


class _LegacyProvisionError(Exception):
    """Carries the abort reason a failed legacy provisioning should show."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _plain_code(typed: str) -> str:
    """The emailed code as Geely sent it: its letters and digits alone, the
    digits written 0 to 9. One copied out of a message can bring a space
    along, or the unseen marks that keep a number in order in right-to-left
    text, and a keyboard set to Arabic or Thai can write digits of its own."""
    return "".join(str(unicodedata.decimal(c, c)) for c in typed if c.isalnum())


def _storage_paths(hass, vin: str) -> tuple[str, str]:
    if not _valid_vin(vin):
        raise ValueError("refusing to build storage path for invalid VIN")
    base = os.path.join(hass.config.path(".storage"), DOMAIN, vin)
    return os.path.join(base, "cert.pem"), os.path.join(base, "key.pem")


def _already_configured_vins(hass) -> set[str]:
    return {
        e.data.get(CONF_VIN) for e in hass.config_entries.async_entries(DOMAIN)
        if e.data.get(CONF_VIN)
    }


def _picker_choices(cars: list[tuple[str, str, dict]]) -> tuple[dict[str, str], dict[str, dict]]:
    """The vehicle picker's options, and the car each one picks.

    `cars` holds (VIN, name, record) for each car offered. The picker shows
    only at setup, re-authentication and reconfigure, so it takes the more
    private form: a car is labelled by its name and the last four characters
    of its VIN, as the entry title is, and by as much more of the VIN as
    tells two cars apart where they would otherwise read the same. The
    values are opaque keys, so no VIN goes to the browser as one; the flow
    keeps the map, so a submit picks the car the form showed. A VIN listed
    twice - a re-authentication can read the car in both garages - is
    offered once and picks its first record, as the VIN-keyed options did.
    """
    seen: set[str] = set()
    unique = []
    for car in cars:
        if car[0] not in seen:
            seen.add(car[0])
            unique.append(car)
    cars = unique
    tails = [4] * len(cars)

    def labels() -> list[str]:
        return [f"{name} ({vin[-tails[i]:]})" for i, (vin, name, _) in enumerate(cars)]

    while True:
        shown, grown = labels(), False
        for i, (vin, _, _) in enumerate(cars):
            if tails[i] < len(vin) and any(
                    j != i and shown[j] == shown[i] for j in range(len(cars))):
                tails[i] += 1
                grown = True
        if not grown:
            break
    keys = [str(n) for n in range(1, len(cars) + 1)]
    return dict(zip(keys, labels())), {key: record for key, (_, _, record) in zip(keys, cars)}


def _zeekr_login_password(email: str, password: str, country: str,
                          profile: ZeekrRegion | None = None) -> ZeekrClient:
    """Post-switch login: IDaaS password login -> tspCode leg -> logged-in client.

    The new platform has NO OTP-only login (codes are operation-bound; the
    forced migration sets a password first). Users must complete the new
    app's setup on a real device before this flow can see their vehicle.
    """
    token_value = ZeekrIdaas(country=country, profile=profile).login_by_email_password(email, password)
    # The address is for its errors to leave out: it quotes an answer's first
    # 200 characters, and of an address cut there the flow's own masking would
    # match nothing.
    client = ZeekrClient(email=email, password="", profile=profile)
    # Thread the picked country through the tspCode + HF legs too - login_tsp
    # builds its own ZeekrIdaas from client.country_code, which otherwise
    # defaults to AU and would run the second half of login as AU.
    client.country_code = country
    client.login_tsp(token_value)
    return client


class GeelyIntlConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Geely (international)."""

    VERSION = 6

    def __init__(self) -> None:
        self._email: str | None = None
        self._country_code: str = ""
        self._pressure_unit: str = DEFAULT_PRESSURE_UNIT
        self._poll_mode: str = DEFAULT_POLL_MODE
        # The first form as it was submitted with the new platform picked:
        # that platform's own form asks for the same and more.
        self._first_form: dict[str, Any] = {}
        self._cidpsso_token: str | None = None
        self._user_id: str | None = None
        # The one-time code the last login sent, and the VINs the account's
        # garage listed: what without_secrets() hides besides the above.
        self._otp: str | None = None
        self._vins: list[str] = []
        # The code the session above was opened with, and the time, on the
        # monotonic clock, up to which the last one sent is waited for
        # (async_step_code).
        self._spent_code: str | None = None
        self._code_until: float = 0.0
        self._vehicles: list[dict] = []
        # The picker's opaque keys and the car each one stands for, as the
        # form last showed them (_picker_choices).
        self._offered: dict[str, dict] = {}
        self._idfa: str | None = None
        self._idfv: str | None = None
        # Zeekr-platform flow state.
        self._zeekr_tokens: tuple[str, str] | None = None
        self._platform_default: str | None = None
        self._zeekr_hf_token: str | None = None
        self._zeekr_password: str | None = None
        self._zeekr_region: str = DEFAULT_ZEEKR_REGION
        # The logged-in client from the login step, reused in _finish_zeekr to
        # verify a derived x-vin against the gateway before storing it.
        self._zeekr_client: Any = None
        # Set when this flow is a re-auth. We update the existing entry's
        # token instead of creating a new one in that case.
        self._reauth_entry: config_entries.ConfigEntry | None = None
        # Optional HA IMAP entry used to retrieve OTP emails automatically.
        self._imap_entry_id: str = IMAP_ENTRY_NONE
        self._imap_touched: bool = False

    def without_secrets(self, text: Any) -> str:
        """`text` with what this flow sent or was handed taken out
        (hide_values), for a log line that quotes an error or an answer.

        The form shows a translation key, never the text, so the log is
        where a value could go: the address and the one-time code a sign-in
        sends, the session token and user id the original platform's login
        hands back, the install fingerprint each of its calls carries, the
        VINs the garage listed and the VIN of the entry being
        re-authenticated - its car may be in neither garage the flow read -
        and the new platform's session tokens with what its logged-in
        client hides itself. The VINs in any case (AnyCase): the flow takes
        one that differs only in letter case for the same car. Not that
        platform's password: it goes out RSA-encrypted, so no answer can
        repeat it, and masking it wherever it stood in other words would
        point at a password that is a common word."""
        held = getattr(self._zeekr_client, "hidden", None)
        entry_vin = (self._reauth_entry.data.get(CONF_VIN)
                     if self._reauth_entry is not None else None)
        vins = [geely_api.AnyCase(vin) for vin in (*self._vins, entry_vin) if vin]
        return geely_api.cut_short(geely_api.hide_values(str(text), (
            self._email, self._otp, self._cidpsso_token, self._user_id,
            self._idfa, self._idfv, *vins,
            *(self._zeekr_tokens or ()), self._zeekr_hf_token,
            *(held() if callable(held) else ()),
        )))

    def _first_country(self) -> str:
        """The country a form begins with before anybody chose one: the one
        Home Assistant is set to, where the list has it. An entry that holds
        none runs as the default, so its re-authentication begins there."""
        home = getattr(self.hass.config, "country", None)
        if self._reauth_entry is None and home in SUPPORTED_COUNTRIES:
            return home
        return DEFAULT_COUNTRY_CODE

    def _at_setup(self, unit: str, mode: str) -> dict[Any, Any]:
        """The fields a form asks only while an entry is being made. One that
        is there keeps its own unit and polling, and Configure is where they
        change: asked in a re-authentication, they stood at the defaults or at
        what the setup had been told, and what was chosen mostly went nowhere."""
        if self._reauth_entry is not None:
            return {}
        return {
            vol.Required(CONF_PRESSURE_UNIT, default=unit): vol.In(PRESSURE_UNITS),
            vol.Required(CONF_POLL_MODE, default=mode): _choice(CONF_POLL_MODE, POLL_PROFILES),
        }

    # ---- Step 0: which backend? ----

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """HA entry point for a brand-new entry.

        The legacy backend remains the default; the form carries a platform
        field (see async_step_legacy) so accounts on the new Geely EM app
        platform can route to the zeekr flow without leaving setup.
        """
        if user_input is not None and user_input.get(CONF_PLATFORM) == PLATFORM_ZEEKR:
            self._first_form = user_input
            return await self.async_step_zeekr_login()
        return await self.async_step_legacy(user_input)

    async def async_step_platform(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Backend picker (Reconfigure): an existing entry's platform is
        already known, but a legacy entry can be migrated to the new platform
        in place (the zeekr reauth branch re-stamps the entry)."""
        if user_input is not None:
            if user_input.get(CONF_PLATFORM, DEFAULT_PLATFORM) == PLATFORM_ZEEKR:
                return await self.async_step_zeekr_login()
            return await self.async_step_legacy()
        return self.async_show_form(
            step_id="platform",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_PLATFORM,
                    default=self._platform_default or DEFAULT_PLATFORM,
                ): _choice(CONF_PLATFORM, PLATFORMS),
            }),
        )

    # ---- Step 1 (legacy): email + send OTP ----

    async def async_step_legacy(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        reauth_imap = (entry_imap_config(self._reauth_entry)
                       if self._reauth_entry is not None else {})
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip()
            self._country_code = user_input[CONF_COUNTRY_CODE].strip().upper()
            self._pressure_unit = user_input.get(CONF_PRESSURE_UNIT, DEFAULT_PRESSURE_UNIT)
            self._poll_mode = user_input.get(CONF_POLL_MODE, DEFAULT_POLL_MODE)
            if CONF_IMAP_ENTRY_ID in user_input:
                self._imap_entry_id = str(user_input[CONF_IMAP_ENTRY_ID] or "").strip()
                self._imap_touched = True
            if self._reauth_account_mismatch():
                # Before a captcha is solved and a code sent for an account
                # that would be turned away with the code in hand. The form
                # comes back with the entry's own address: an abort would
                # take a re-authentication's prompt away over a slip in
                # typing, and nothing asks again by itself.
                self._email = None
                errors[CONF_EMAIL] = "other_account"
        if user_input is not None and not errors:
            # Reuse the install's fingerprint on re-auth so the server
            # doesn't see this as a new device on every refresh.
            if self._reauth_entry is not None:
                self._idfa = self._reauth_entry.data.get(CONF_DEVICE_IDFA)
                self._idfv = self._reauth_entry.data.get(CONF_DEVICE_IDFV)
            if not self._idfa or not self._idfv:
                self._idfa, self._idfv = geely_api.make_install_fingerprint()
            if self._imap_entry_id:
                try:
                    token, user_id = await async_login_via_imap(
                        self.hass,
                        email=self._email,
                        country_code=self._country_code,
                        idfa=self._idfa,
                        idfv=self._idfv,
                        imap_entry_id=self._imap_entry_id,
                        otp_filter=reauth_imap.get(CONF_IMAP_FILTER, DEFAULT_IMAP_FILTER),
                        otp_regex=reauth_imap.get(CONF_IMAP_OTP_REGEX, DEFAULT_IMAP_OTP_REGEX),
                        retries=1,
                    )
                except (geely_api.GeelyCaptchaUnreachableError, ImapCaptchaUnreachableError) as e:
                    quote_failure(_LOGGER, self, e, "send-otp")
                    errors["base"] = "captcha_unreachable"
                except (ImapSendError, ImapConfigMissingError) as e:
                    quote_failure(_LOGGER, self, e, "send-otp")
                    errors["base"] = "send_code_failed"
                except ImapReauthError as e:
                    quote_failure(_LOGGER, self, e, "imap-reauth")
                    self._spent_code = None
                    self._code_until = time.monotonic() + _CODE_WAIT
                    return await self.async_step_code(code_errors={"base": "imap_code_timeout"})
                else:
                    self._cidpsso_token = token
                    self._user_id = user_id
                    self._spent_code = None
                    self._code_until = time.monotonic() + _CODE_WAIT
                    res, post_errors = await self._after_legacy_login(held=False)
                    if res is not None:
                        return res
                    return await self.async_step_code(code_errors=post_errors)
            else:
                try:
                    resp = await self.hass.async_add_executor_job(
                        lambda: geely_api.cidpsso_send_otp(
                            self._email, self._country_code,
                            idfa=self._idfa, idfv=self._idfv,
                        )
                    )
                except geely_api.GeelyCaptchaUnreachableError as e:
                    # Issue #5: a generic "try again in a minute" on a
                    # network-level failure sent users into a useless retry loop.
                    # No traceback, here or below: it printed the error whole.
                    # The class, the hops and the scrubbed words are what a
                    # report needs (quote_failure).
                    quote_failure(_LOGGER, self, e, "send-otp")
                    errors["base"] = "captcha_unreachable"
                except Exception as e:  # noqa: BLE001 - logged, shown as a key
                    quote_failure(_LOGGER, self, e, "send-otp")
                    errors["base"] = "send_code_failed"
                else:
                    # As cidpsso_send_otp() tells them apart: a gateway's own
                    # error in JSON has no code, and nothing was sent.
                    if not resp.get("success") and resp.get("code") != 10000000:
                        _LOGGER.warning("OTP send response: %s",
                                        self.without_secrets(geely_api.redact(resp)))
                        errors["base"] = "send_code_failed"
                    else:
                        # A new code, perhaps to another address: the session an
                        # earlier one opened is not this one's.
                        self._spent_code = None
                        self._code_until = time.monotonic() + _CODE_WAIT
                        return await self.async_step_code()

        # Pre-fill the form. Home Assistant does not carry submitted values
        # across an error re-render, and the captcha solver behind the OTP send
        # is ~85% accurate, so retyping the address on every retry is the
        # normal case rather than the exception.
        defaults: dict[str, Any] = {}
        if self._email:
            defaults[CONF_EMAIL] = self._email
        if self._country_code:
            defaults[CONF_COUNTRY_CODE] = self._country_code
        if self._reauth_entry is not None:
            defaults.setdefault(CONF_EMAIL, self._reauth_entry.data.get(CONF_EMAIL, ""))
            defaults.setdefault(CONF_COUNTRY_CODE, self._reauth_entry.data.get(CONF_COUNTRY_CODE, ""))
        current_imap = (
            self._imap_entry_id if self._imap_touched
            else reauth_imap.get(CONF_IMAP_ENTRY_ID, IMAP_ENTRY_NONE)
        )
        imap_choices = imap_entry_choices(self.hass, current_id=current_imap)
        schema_fields: dict[Any, Any] = {
            vol.Required(CONF_PLATFORM, default=DEFAULT_PLATFORM):
                _choice(CONF_PLATFORM, PLATFORMS),
            vol.Required(CONF_EMAIL, default=defaults.get(CONF_EMAIL, "")): str,
            vol.Required(
                CONF_COUNTRY_CODE,
                default=defaults.get(CONF_COUNTRY_CODE) or self._first_country(),
            ): _country(),
            **self._at_setup(self._pressure_unit, self._poll_mode),
        }
        if imap_choices:
            schema_fields[vol.Optional(CONF_IMAP_ENTRY_ID, default=current_imap)] = vol.In(imap_choices)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(schema_fields),
            errors=errors,
        )

    # ---- Step 2: enter OTP, login, fetch vehicles, provision cert ----

    async def _sign_in(self, code: str) -> dict[str, str]:
        """Exchange the emailed code for a session. Returns the form's
        errors: none once the session is held."""
        self._otp = code
        try:
            login_resp = await self.hass.async_add_executor_job(
                lambda: geely_api.cidpsso_login(
                    self._email, code, self._country_code,
                    idfa=self._idfa, idfv=self._idfv,
                )
            )
        except Exception as e:  # noqa: BLE001 - logged, shown as a key
            # No answer came, or none that could be read: nobody refused the
            # code, and a form that said so sent its owner after a new one.
            quote_failure(_LOGGER, self, e, "login")
            return {"base": "no_answer"}
        if not isinstance(login_resp, dict) or "code" not in login_resp:
            # JSON, and not the login's: a gateway's own error. One that is no
            # object is named by its type, since nothing says what it holds.
            what = (login_resp if isinstance(login_resp, dict)
                    else f"a {type(login_resp).__name__}, not an object")
            _LOGGER.error("login: an answer that is not the login's: %s",
                          self.without_secrets(geely_api.redact(what)))
            return {"base": "no_answer"}
        if login_resp.get("code") != 10000000:
            _LOGGER.warning("login resp: %s",
                            self.without_secrets(geely_api.redact(login_resp)))
            return {"code": "invalid_code"}
        data = login_resp.get("data")
        data = data if isinstance(data, dict) else {}
        token, user_id = data.get("token"), data.get("userId") or data.get("id")
        if not token or not user_id:
            # The form points at the log.
            _LOGGER.error("the login was accepted, but its answer held no %s",
                          "user id" if token else "session token")
            return {"base": "unknown"}
        if not _valid_user_id(user_id):
            # SECURITY: user_id is interpolated into request paths;
            # reject anything outside a strict identifier charset.
            _LOGGER.error("server returned a malformed user_id; aborting")
            return {"base": "unknown"}
        self._cidpsso_token, self._user_id, self._spent_code = token, user_id, code
        return {}

    async def _after_legacy_login(
        self, *, held: bool
    ) -> tuple[FlowResult | None, dict[str, str]]:
        """Discover vehicles after legacy login and complete or return errors."""
        # Fetch vehicles, drop ones already configured. Only keep
        # entries whose VIN passes strict validation (SECURITY:
        # the VIN reaches the filesystem and the raw request line).
        try:
            all_v_raw = await self.hass.async_add_executor_job(
                lambda: geely_api.list_vehicles(
                    self._cidpsso_token, self._user_id,
                    self._country_code,
                    idfa=self._idfa, idfv=self._idfv,
                    empty_level=logging.WARNING,
                )
            )
            all_v = [v for v in (all_v_raw or []) if _valid_vin(v.get("vin"))]
            self._vins = [v["vin"] for v in all_v]
            # Counts, not records (VIN). Before this the empty
            # case set its error with no log at all, so an
            # owner with DEBUG on had nothing to go on (#32).
            _LOGGER.debug(
                "vehicle discovery: %d record(s) returned, "
                "%d with a valid VIN",
                len(all_v_raw or []), len(all_v))
            if all_v_raw and not all_v:
                _LOGGER.error("all vehicles had malformed VINs; aborting")
        except geely_api.GeelyAuthError as e:
            # A session held since an earlier submit has run out, and
            # the code has to be sent again. One opened a moment ago
            # has not: its account may be one that moved (below).
            quote_failure(_LOGGER, self, e, "list_vehicles")
            self._spent_code = None
            return None, {"base": "no_answer" if held else "not_on_this_backend"}
        except Exception as e:  # noqa: BLE001 - logged, shown as a key
            quote_failure(_LOGGER, self, e, "list_vehicles")
            return None, {"base": "no_answer"}

        # A garage without the car can be an account that moved to
        # the new Geely app: it signs in here still, and its car
        # is on the other backend (#53, #112). The form says which
        # platform to pick then.
        #
        # Reauth: update THIS entry's token, don't filter
        # the entry's own VIN out (otherwise we'd see
        # "all_configured" and the token never refreshes).
        if all_v_raw and not all_v:
            return None, {"base": "unknown"}       # said in the log above
        if self._reauth_entry is not None:
            target_vin = self._reauth_entry.data.get(CONF_VIN)
            matching = next(
                (v for v in all_v if v.get("vin") == target_vin),
                None,
            )
            if matching is None:
                return None, {"base": "not_on_this_backend"}
            return await self._finish_with_vehicle(matching), {}

        existing = _already_configured_vins(self.hass)
        self._vehicles = [
            v for v in all_v
            if v.get("vin") and v.get("vin") not in existing
        ]
        if not self._vehicles and not all_v:
            return None, {"base": "not_on_this_backend"}
        if not self._vehicles:
            return self.async_abort(reason="all_configured"), {}
        if len(self._vehicles) == 1:
            return await self._finish_with_vehicle(self._vehicles[0]), {}
        return await self.async_step_pick_vehicle(), {}

    async def async_step_code(
        self,
        user_input: dict[str, Any] | None = None,
        *,
        code_errors: dict[str, str] | None = None,
    ) -> FlowResult:
        if user_input is None and not code_errors and time.monotonic() >= self._code_until:
            # Home Assistant keeps a re-authentication when its form is
            # closed, and opens it again at the step it stood at. The code
            # was refused, or is old, or its form said to pick the other
            # platform: this step has no way to another code, nor to that.
            return await self.async_step_legacy()
        errors: dict[str, str] = dict(code_errors or {})
        if user_input is not None:
            code = _plain_code(user_input["code"])
            # A code opens one session. Where the sign-in went through and
            # the garage did not give the car, the same code goes on with the
            # session it opened: sent again, it would be called wrong.
            held = code == self._spent_code
            if not held:
                errors = await self._sign_in(code)
            if not errors:
                res, post_errors = await self._after_legacy_login(held=held)
                if res is not None:
                    return res
                errors = post_errors

        # Home Assistant empties the field when a form comes back with an
        # error. A code nobody refused is put back, for the next try.
        again = code if user_input is not None and errors and "code" not in errors else None
        if errors and not code_errors:
            # Closed now and opened again, the flow starts over - but where
            # the same code is to be submitted once more, which is waited for
            # as a new one is.
            self._code_until = (time.monotonic() + _CODE_WAIT
                                if errors.get("base") == "no_answer" else 0.0)
        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema({
                vol.Required("code", default=again or vol.UNDEFINED): str}),
            errors=errors,
            description_placeholders={"email": self._email or ""},
        )

    # ---- Step 3 (optional): pick vehicle when account has multiple ----

    def _picked(self, user_input: dict[str, Any]) -> dict | None:
        """The car a picker's answer names, as the form offered it."""
        key = user_input.get("vin")
        return self._offered.get(key) if isinstance(key, str) else None

    async def async_step_pick_vehicle(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            chosen = self._picked(user_input)
            if chosen is None:
                return self.async_abort(reason="unknown")
            return await self._finish_with_vehicle(chosen)

        options, self._offered = _picker_choices([
            (v["vin"], v.get("nickname") or v.get("model") or "Geely", v)
            for v in self._vehicles
        ])
        return self.async_show_form(
            step_id="pick_vehicle",
            data_schema=vol.Schema({vol.Required("vin"): vol.In(options)}),
        )

    async def _provision_legacy(self, vin: str, vehicle: dict) -> dict[str, Any]:
        """The legacy half of an entry: region, device id, and a fresh mTLS cert.

        One resolver for both callers. A first setup needs these four keys, and
        so does an entry coming back from the new platform - going there drops
        them, and the return trip used to restore only the session token, which
        left an entry that could not set up at all (#81). Provisioning is the
        same work either way: the device id is derived, not issued, and
        re-provisioning a cert for a VIN this account owns is what a fresh
        install does anyway.

        Raises _LegacyProvisionError carrying the abort reason, rather than
        returning a FlowResult - which is itself a dict and would be
        indistinguishable from the credentials on the way out.
        """
        # Which Geely backend this car lives on. It comes from the vehicle
        # record, not from the country the user picked: the two can differ, and
        # signing against the wrong one is what produces the opaque 1501
        # "geelyos verify error".
        # The fields region resolution reads, logged so an unrecognised market
        # can be diagnosed from a normal debug log. Region/market codes only -
        # but the record also carries the VIN and nickname, so it goes through
        # redact() rather than being printed whole, and through this flow's
        # scrub for a VIN under a name redact() does not know. That scrub cuts
        # a long text short, so tspInfo, a list, comes last.
        _LOGGER.debug(
            "vehicle region fields: %s",
            self.without_secrets(geely_api.redact({
                k: vehicle.get(k) for k in (
                    "serviceRegion", "saleMarket", "dcCode",
                    "deliveryCountryCode", "tcamMarket", "edgeInfo", "tspInfo",
                )
            })),
        )
        detected = resolve_vehicle_region(vehicle)
        region = detected or DEFAULT_REGION
        if region in UNSUPPORTED_REGIONS:
            _LOGGER.error(
                "vehicle %s is registered in the %s region (%s), for which no "
                "app credentials are available", vin[-4:], region,
                UNSUPPORTED_REGIONS[region],
            )
            raise _LegacyProvisionError("wrong_region")
        if region in LOCAL_KEY_REGIONS:
            # An area whose app credentials only the owner can supply (#105).
            # Without the file, stop here as for an unsupported area: signing
            # it for EU is what produced the 1501 in the first place.
            try:
                backend = await self.hass.async_add_executor_job(
                    load_region_backend, self.hass.config.path(""), region)
            except LocalRegionKeysError as e:
                _LOGGER.error("vehicle %s is registered in the %s region: %s",
                              vin[-4:], region, e)
                raise _LegacyProvisionError("wrong_region") from None
            except Exception as e:  # noqa: BLE001 - the reader words what it expects
                # Past the reader's own error, one it did not expect would
                # leave the step whole, and Home Assistant's web server logs
                # that with its traceback.
                quote_failure(_LOGGER, self, e, "reading the %s area's keys", region)
                raise _LegacyProvisionError("wrong_region") from None
        else:
            backend = region_config(region)
        _LOGGER.debug("provisioning against the %s backend (%s)",
                      region, backend["cert_host"])

        device_id = hashlib.md5(f"ha:{self._user_id}:{vin}".encode()).hexdigest()
        cert_path, key_path = _storage_paths(self.hass, vin)
        try:
            await self.hass.async_add_executor_job(
                lambda: geely_api.provision_user_cert(
                    app_id=backend["app_id"],
                    app_secret=backend["app_secret"],
                    user_id=self._user_id,
                    cidpsso_token=self._cidpsso_token,
                    cert_out_path=cert_path,
                    key_out_path=key_path,
                    cert_host=backend["cert_host"],
                )
            )
        except geely_api.GeelyRegionError as e:
            # The abort says this line names the region that was detected; the
            # error names only the server that refused, and a record that
            # gives only a market no backend here knows falls back to another
            # region's backend. A record with no region at all is said as
            # such, not as the default it fell back to. On an area signed with
            # the owner's keys (#105) the refusal came from that area's own
            # server, so the likeliest cause is the keys, and the line says so.
            hint = (
                "; the app_id and app_secret in geely_region_keys.json are the "
                "first thing to check" if region in LOCAL_KEY_REGIONS else "")
            _LOGGER.error(
                "cert provisioning refused for a vehicle %s: %s%s",
                f"detected as region {detected}" if detected
                else f"whose record names no region (tried {region})",
                self.without_secrets(e), hint)
            raise _LegacyProvisionError("wrong_region") from None
        except Exception as e:  # noqa: BLE001 - logged, shown as an abort
            quote_failure(_LOGGER, self, e, "cert provisioning")
            raise _LegacyProvisionError("cert_failed") from None

        return {
            CONF_REGION:    region,
            CONF_DEVICE_ID: device_id,
            CONF_CERT_PATH: cert_path,
            CONF_KEY_PATH:  key_path,
        }

    async def _finish_with_vehicle(self, vehicle: dict) -> FlowResult:
        vin = vehicle["vin"]

        # SECURITY: final gate - never build storage paths or a config entry
        # from a VIN / user_id that isn't a strict identifier.
        if not _valid_vin(vin) or not _valid_user_id(self._user_id):
            _LOGGER.error("refusing to finish setup with malformed VIN/user_id")
            return self.async_abort(reason="unknown")

        # On re-auth: update the existing entry's token instead of creating
        # a new entry - preserves entity history, automations, and unique IDs.
        if self._reauth_entry is not None:
            # The entry's unique_id is "email:vin" and is not recomputed here,
            # so re-authenticating as a different account would leave the entry
            # labelled with one address while it operates as another. Requiring
            # the VIN to exist in the new account does not catch this: a second
            # household account normally lists the same car.
            if self._reauth_account_mismatch():
                return self.async_abort(reason="reauth_account_mismatch")

            new_data = dict(self._reauth_entry.data)
            # Absent CONF_PLATFORM means legacy, so a legacy->legacy reauth
            # never needs to stamp it. But an entry that was on the NEW platform
            # can be reconfigured back to legacy through the shared picker, and
            # then its zeekr marker + session keys must go - otherwise __init__
            # would keep routing the entry to the new backend and silently
            # ignore the legacy credentials just obtained (a hybrid entry, the
            # mirror image of the one the zeekr branch guards against).
            for zeekr_key in (
                CONF_PLATFORM, CONF_ZEEKR_ACCESS_TOKEN, CONF_ZEEKR_REFRESH_TOKEN,
                CONF_ZEEKR_HF_TOKEN, CONF_ZEEKR_HF_EXPIRY, CONF_ZEEKR_PASSWORD,
                CONF_ZEEKR_REGION, CONF_ZEEKR_ENC_VIN,
            ):
                new_data.pop(zeekr_key, None)
            new_data[CONF_CIDPSSO_TOKEN] = self._cidpsso_token
            new_data[CONF_USER_ID] = self._user_id
            new_data[CONF_DEVICE_IDFA] = self._idfa
            new_data[CONF_DEVICE_IDFV] = self._idfv
            if self._imap_touched:
                new_data[CONF_IMAP_ENTRY_ID] = self._imap_entry_id
            # An entry returning from the new platform arrives without the
            # legacy half - the zeekr branch below drops it - and a refreshed
            # token cannot set up an entry that has no device id, no region and
            # no client certificate. Writing one anyway is what left an owner
            # with `KeyError: 'device_id'` on every reload and no way back
            # except restoring the whole instance from a backup (#81). A
            # legacy->legacy re-auth still keeps its own credentials and skips
            # this: the check is for what is missing, not for where the entry
            # has been.
            # Region is deliberately not in this list: entries created before
            # regions were tracked carry none and resolve to EU, which is the
            # backend they were provisioned against. Re-provisioning those
            # would be a behaviour change for working installs.
            if any(not new_data.get(k) for k in (
                    CONF_DEVICE_ID, CONF_CERT_PATH, CONF_KEY_PATH)):
                _LOGGER.info(
                    "this entry has no credentials for the original backend "
                    "(it was on the new platform); provisioning them again")
                try:
                    new_data.update(await self._provision_legacy(vin, vehicle))
                except _LegacyProvisionError as e:
                    return self.async_abort(reason=e.reason)
            update: dict[str, Any] = {"data": new_data}
            options = dict(getattr(self._reauth_entry, "options", None) or {})
            options_changed = False
            if CONF_ZEEKR_ENC_VIN in options:
                # The vehicle token is a capability secret of the platform the
                # entry is leaving; the option must not outlive the move.
                options.pop(CONF_ZEEKR_ENC_VIN)
                options_changed = True
            if self._imap_touched and CONF_IMAP_ENTRY_ID in options:
                options[CONF_IMAP_ENTRY_ID] = self._imap_entry_id
                options_changed = True
            if options_changed:
                update["options"] = options
            self.hass.config_entries.async_update_entry(self._reauth_entry, **update)
            await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
            return self.async_abort(
                reason="reconfigure_successful"
                if self.context.get("source") == "reconfigure"  # config_entries.SOURCE_RECONFIGURE (absent on some HA versions)
                else "reauth_successful")

        await self.async_set_unique_id(f"{self._email}:{vin}")
        self._abort_if_unique_id_configured()

        try:
            legacy = await self._provision_legacy(vin, vehicle)
        except _LegacyProvisionError as e:
            return self.async_abort(reason=e.reason)

        metadata = vehicle_metadata(vehicle)
        # The title needs something to show even for a car with neither a
        # nickname nor a model; the stored field stays empty so the device name
        # can fall through to the model code. The VIN's last four characters
        # only: Home Assistant's own log lines name an entry by its title.
        title = f"{metadata[CONF_VEHICLE_NICKNAME] or 'Geely'} ({vin[-4:]})"
        entry_data = {
            CONF_EMAIL:              self._email,
            CONF_COUNTRY_CODE:       self._country_code,
            CONF_CIDPSSO_TOKEN:      self._cidpsso_token,
            CONF_USER_ID:            self._user_id,
            CONF_VIN:                vin,
            # region, device id and the mTLS cert paths
            **legacy,
            CONF_DEVICE_IDFA:        self._idfa,
            CONF_DEVICE_IDFV:        self._idfv,
            **metadata,
            CONF_PRESSURE_UNIT:      self._pressure_unit,
            CONF_POLL_MODE:          self._poll_mode,
        }
        if self._imap_entry_id:
            entry_data[CONF_IMAP_ENTRY_ID] = self._imap_entry_id
        return self.async_create_entry(
            title=title,
            data=entry_data,
        )

    # ---- Zeekr platform (new Geely EM app backend) ---------------------------
    # Post-switch reality (live-validated 2026-08-10): the new platform has NO
    # OTP-only login. Pre-switch accounts are forced through a migration in the
    # official app (captcha/email op=addPassword -> captcha/verify ->
    # completeMigration sets a password AND links the vehicle). HA therefore
    # asks for email + password only, and tells users to finish the app-side
    # setup first. Token auth + snc signer, no per-device mTLS cert.

    async def async_step_zeekr_login(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is None and self._reauth_entry is not None:
            self._zeekr_region = self._reauth_entry.data.get(
                CONF_ZEEKR_REGION, DEFAULT_ZEEKR_REGION)
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip().lower()
            self._email = email
            # The form's values are in small letters (_choice), the entry's not.
            self._zeekr_region = user_input.get(CONF_ZEEKR_REGION, self._zeekr_region).upper()
            if self._reauth_account_mismatch():
                # The form again, not an abort: see async_step_legacy.
                errors[CONF_EMAIL] = "other_account"
        if user_input is not None and not errors:
            self._country_code = user_input[CONF_COUNTRY_CODE].strip().upper()
            self._pressure_unit = user_input.get(CONF_PRESSURE_UNIT, DEFAULT_PRESSURE_UNIT)
            self._poll_mode = user_input.get(CONF_POLL_MODE, DEFAULT_POLL_MODE)
            # The key file's values, once loaded: a refusal of them is told
            # apart below. None on SEA, which signs with the built-in values.
            profile: ZeekrRegion | None = None
            try:
                login_args = (email, user_input["password"], self._country_code)
                if self._zeekr_region == ZEEKR_REGION_EU:
                    profile = await self.hass.async_add_executor_job(
                        load_region_profile, self.hass.config.path(""), self._zeekr_region)
                    login_args += (profile,)
                client = await self.hass.async_add_executor_job(
                    _zeekr_login_password, *login_args)
                self._zeekr_client = client
                if self._reauth_entry is not None:
                    # For the garage reads' errors to leave out, as the
                    # address is.
                    client.vin = self._reauth_entry.data.get(CONF_VIN) or ""
                self._zeekr_tokens = (client.access_token or "", client.refresh_token or "")
                self._zeekr_hf_token = client.hf_token
                self._zeekr_password = (user_input["password"]
                                        if user_input.get(CONF_STORE_PASSWORD, True)
                                        else "")
                self._user_id = client.user_id
                if not _valid_user_id(self._user_id):
                    _LOGGER.error("zeekr login returned a malformed user_id; aborting")
                    errors["base"] = "unknown"
                else:
                    with named_call(CALL_GARAGE):
                        raw = await self.hass.async_add_executor_job(
                            client.list_vehicles, client.user_id)
                    self._vins = [
                        v_vin for v in raw if _valid_vin(v_vin := vehicle_vin(v))
                    ]
                    # Re-authentication must find this entry's car across both
                    # garages before offering any other car. A nonempty legacy
                    # garage can belong to a different vehicle on this account.
                    own_vin = (_normalized_vin(self._reauth_entry.data.get(CONF_VIN))
                               if self._reauth_entry is not None else None)
                    if not raw or (own_vin is not None and not any(
                            _normalized_vin(vehicle_vin(v)) == own_vin for v in raw)):
                        if not raw:
                            # The new garage is the only one: its failure is
                            # this step's, worded by the handlers below as it
                            # always was - a refusal or a server out of reach,
                            # not "no vehicles".
                            with named_call(CALL_NEW_GARAGE):
                                bff = await self.hass.async_add_executor_job(
                                    client.list_vehicles_bff)
                        else:
                            try:
                                bff = await self.hass.async_add_executor_job(
                                    client.list_vehicles_bff)
                            except Exception as e:  # noqa: BLE001 - an extra garage
                                # A warning, which a default install shows: the
                                # choice is made from the other garage alone.
                                _LOGGER.warning(
                                    "new-platform garage read failed (%s: %s); "
                                    "choosing from the old-platform garage",
                                    type(e).__name__, self.without_secrets(e))
                                bff = []
                        if bff:
                            raw = [*raw, *bff]
                            _LOGGER.info(
                                "garage found on the new-platform "
                                "ms-app-bff route")
                    self._vehicles = [v for v in raw if _valid_vin(vehicle_vin(v))]
                    self._vins = [vehicle_vin(v) for v in self._vehicles]
                    if self._reauth_entry is not None and self._vehicles:
                        self._vehicles = self._reauth_candidates(self._vehicles)
                        if not self._vehicles:
                            return self.async_abort(reason="already_configured")
                    if not self._vehicles:
                        errors["base"] = "no_vehicles"
                    elif len(self._vehicles) == 1 and (
                            self._reauth_entry is None
                            or _normalized_vin(vehicle_vin(self._vehicles[0])) == own_vin):
                        return await self._finish_zeekr(self._vehicles[0])
                    else:
                        return await self.async_step_zeekr_pick()
            except RegionKeysError:
                errors["base"] = "eu_app_keys_required"
            except (ZeekrAuthError, ZeekrApiError) as e:
                # The call that raised it, by name (named_call): unnamed,
                # this one warning read the same for every sign-in call and
                # both garage reads (#139).
                where = call_name(e)
                _LOGGER.warning("zeekr login rejected%s: %s",
                                f" at {where}" if where else "", self.without_secrets(e))
                # The identity gateway checks a request's signing values
                # before any sign-in. With Europe selected, they are the key
                # file's, and that check answered HTTP 401 `Invalid access
                # key` on #139's file; a refusal worded in an answer, such as
                # code=9300, came after it. The built-in values (SEA) leave no
                # file to replace.
                errors["base"] = ("eu_app_keys_required"
                                  if profile is not None and where == CALL_SIGN_IN
                                  and isinstance(e, ZeekrApiError) and e.status == 401
                                  else "invalid_credentials")
            except PasswordKeyError as e:
                # The login worked; storing the password did not. Nothing is
                # written: a secrets.yaml that cannot be read today must not
                # turn into a password stored in clear.
                _LOGGER.error("%s; fix secrets.yaml, or sign in without storing "
                              "the password", e)
                errors["base"] = "unknown"
            except AbortFlow:
                # _finish_zeekr's unique id, held already by another setup
                # flow or by an entry: Home Assistant shows the abort. Caught
                # below, it read as a server out of reach, the form left up.
                raise
            except Exception as e:  # noqa: BLE001 - logged, shown as a key
                quote_failure(_LOGGER, self, e, "zeekr login")
                errors["base"] = "network_unreachable"

        # The address, the country, the unit and the mode the first form was
        # told. They were asked for again, and a country chosen a moment ago
        # was back at its default without a word.
        defaults: dict[str, Any] = dict(self._first_form)
        if self._reauth_entry is not None:
            defaults[CONF_EMAIL] = self._reauth_entry.data.get(CONF_EMAIL, "")
            # Prefilled with the entry's, the first form's is that or what its
            # owner made of it.
            defaults[CONF_COUNTRY_CODE] = (defaults.get(CONF_COUNTRY_CODE)
                                           or self._reauth_entry.data.get(CONF_COUNTRY_CODE, ""))
            # An entry made without keeping the password signs in again every
            # two days: its owner said no once, and is not to clear the box
            # each time.
            if self._reauth_entry.data.get(CONF_ZEEKR_PASSWORD) == "":
                defaults[CONF_STORE_PASSWORD] = False
        if user_input is not None:
            # Home Assistant carries nothing over an error. What was
            # submitted is given back, but for the password and an address
            # refused above; the box that keeps the password came back
            # ticked for somebody who had cleared it.
            defaults.update({key: user_input[key] for key in (
                CONF_EMAIL, CONF_COUNTRY_CODE, CONF_PRESSURE_UNIT,
                CONF_POLL_MODE, CONF_STORE_PASSWORD)
                if key in user_input and key not in errors})
        return self.async_show_form(
            step_id="zeekr_login",
            data_schema=vol.Schema({
                vol.Required(CONF_ZEEKR_REGION, default=self._zeekr_region.lower()):
                    _choice(CONF_ZEEKR_REGION, ZEEKR_REGIONS),
                vol.Required(CONF_EMAIL, default=defaults.get(CONF_EMAIL, "")): str,
                vol.Required("password"): str,
                vol.Optional(CONF_STORE_PASSWORD,
                             default=defaults.get(CONF_STORE_PASSWORD, True)): bool,
                vol.Required(
                    CONF_COUNTRY_CODE,
                    default=defaults.get(CONF_COUNTRY_CODE) or self._first_country(),
                ): _country(),
                **self._at_setup(defaults.get(CONF_PRESSURE_UNIT, DEFAULT_PRESSURE_UNIT),
                                 defaults.get(CONF_POLL_MODE, DEFAULT_POLL_MODE)),
            }),
            errors=errors,
            description_placeholders={"email": self._email or ""},
        )

    def _reauth_candidates(self, vehicles: list[dict]) -> list[dict]:
        """The cars a re-authentication or reconfiguration may land on.

        The entry's own car, when the account still lists it, is the only
        candidate. A two-car account used to get the full picker here, and
        picking the other car re-pointed this entry at a car another entry
        already held: two entries on one VIN, and the first car impossible to
        add again because this entry's unique id still claimed it. When the
        account no longer lists the entry's car (a migration to the new
        platform can renumber it), the cars other entries hold are left out
        and whatever remains is offered.
        """
        own_vin = _normalized_vin(self._reauth_entry.data.get(CONF_VIN))
        own = [v for v in vehicles if _normalized_vin(vehicle_vin(v)) == own_vin]
        if own:
            return own
        held = {_normalized_vin(vin) for vin in _already_configured_vins(self.hass)} - {own_vin}
        return [v for v in vehicles if _normalized_vin(vehicle_vin(v)) not in held]

    async def async_step_zeekr_pick(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            chosen = self._picked(user_input)
            if chosen is None:
                return self.async_abort(reason="unknown")
            try:
                return await self._finish_zeekr(chosen)
            except PasswordKeyError as e:
                _LOGGER.error("%s; fix secrets.yaml, or sign in without storing "
                              "the password", e)
                return self.async_abort(reason="unknown")
        options, self._offered = _picker_choices([
            (vehicle_vin(v), vehicle_nickname(v) or "Geely", v)
            for v in self._vehicles
        ])
        return self.async_show_form(
            step_id="zeekr_pick",
            data_schema=vol.Schema({vol.Required("vin"): vol.In(options)}),
        )

    def _reauth_account_mismatch(self) -> bool:
        """True, and a line in the log, where the address signed in with is
        not the entry's: asked before a code is sent, before a garage is read
        and before an entry is written. An entry with no address stored
        takes any."""
        previous_email = (self._reauth_entry.data.get(CONF_EMAIL) or ""
                          if self._reauth_entry is not None else "")
        if previous_email and (self._email or "").lower() != previous_email.lower():
            _LOGGER.error(
                "re-authentication used a different Geely account than the "
                "one this entry was created with; refused")
            return True
        return False

    async def _finish_zeekr(self, vehicle: dict) -> FlowResult:
        vin = vehicle_vin(vehicle)
        tokens = self._zeekr_tokens
        if not _valid_vin(vin) or not _valid_user_id(self._user_id) or tokens is None:
            _LOGGER.error("refusing to finish zeekr setup with malformed VIN/user_id")
            return self.async_abort(reason="unknown")

        if self._reauth_account_mismatch():
            return self.async_abort(reason="reauth_account_mismatch")

        # password_encrypt reads secrets.yaml (and may run AES-GCM); keep that
        # blocking work off the event loop. Computed once for whichever branch.
        # Its own error goes on to the callers, which say what to fix; one it
        # did not expect would leave the vehicle picker whole.
        try:
            enc_password = await self.hass.async_add_executor_job(
                password_encrypt, self.hass, self._zeekr_password or "")
        except PasswordKeyError:
            raise
        except Exception as e:  # noqa: BLE001 - logged, shown as an abort
            quote_failure(_LOGGER, self, e, "storing the password")
            return self.async_abort(reason="unknown")

        # Auto-derive the new-platform x-vin from the VIN where the app build is
        # known, verifying the gateway accepts it before storing. For an
        # unchanged car, an owner-supplied `zeekr_enc_vin` option overrides; on
        # a changed VIN, a verified token replaces the option, which otherwise
        # stays as the fallback when no known build matches (nothing is stored
        # in entry data then, so the entry behaves as before). Mechanism per
        # PR #57; the material is public app package data, not an account
        # credential.
        existing_x_vin = ""
        vin_changed = (self._reauth_entry is not None
                       and _normalized_vin(vin) != _normalized_vin(
                           self._reauth_entry.data.get(CONF_VIN)))
        # A changed VIN drops the vehicle token stored in entry data and
        # re-probes for the selected car. A manual override in options may
        # already target the selected car, so keep it unless the probe verifies
        # a replacement for that car.
        if self._reauth_entry is not None and not vin_changed:
            entry = self._reauth_entry
            existing_x_vin = entry.options.get(CONF_ZEEKR_ENC_VIN) or ""
            # A derived token belongs to its server region. Re-probe when the
            # owner changes servers, while respecting a manual option override.
            if entry.data.get(CONF_ZEEKR_REGION, DEFAULT_ZEEKR_REGION) == self._zeekr_region:
                existing_x_vin = existing_x_vin or entry.data.get(CONF_ZEEKR_ENC_VIN) or ""
        enc_vin = existing_x_vin
        if not enc_vin and self._zeekr_client is not None:
            try:
                enc_vin = await self.hass.async_add_executor_job(
                    self._zeekr_client.probe_x_vin, vin) or ""
            except Exception as e:  # noqa: BLE001 - derivation is best-effort only
                _LOGGER.debug("x-vin auto-derivation failed (%s: %s); falling "
                              "back to the manual option",
                              type(e).__name__, self.without_secrets(e))
                enc_vin = ""
            if enc_vin:
                _LOGGER.info("derived a working new-platform x-vin for this vehicle")

        if self._reauth_entry is not None:
            entry = self._reauth_entry
            new_data = dict(entry.data)
            # Keep any existing validated legacy VIN before replacing the VIN
            # and dropping legacy credentials. Stored as {"vin": ...} records so
            # rollback to older versions still masks them via the "vin" key and
            # removal rebuilds paths from the current storage root after a move.
            try:
                directories = await self.hass.async_add_executor_job(
                    legacy_material_dirs, self.hass, entry.data, True)
            except Exception as e:  # noqa: BLE001 - best-effort retention
                _LOGGER.warning(
                    "could not inspect legacy credential directory (%s)",
                    type(e).__name__,
                )
            else:
                if directories:
                    new_data[CONF_LEGACY_CERT_PATHS] = [
                        {CONF_VIN: os.path.basename(directory)}
                        for directory in directories
                    ]
                else:
                    new_data.pop(CONF_LEGACY_CERT_PATHS, None)
            new_data[CONF_PLATFORM] = PLATFORM_ZEEKR
            new_data[CONF_ZEEKR_REGION] = self._zeekr_region
            new_data[CONF_ZEEKR_ACCESS_TOKEN] = tokens[0]
            new_data[CONF_ZEEKR_REFRESH_TOKEN] = tokens[1]
            new_data[CONF_ZEEKR_HF_TOKEN] = self._zeekr_hf_token or ""
            new_data[CONF_ZEEKR_HF_EXPIRY] = int(time.time()) + 172800
            new_data[CONF_ZEEKR_PASSWORD] = enc_password
            new_data[CONF_USER_ID] = self._user_id
            # Migration in place: the account's vehicle record now carries the
            # NEW platform's VIN (the legacy VIN is dead there), so the entry
            # must be re-pointed at the picked vehicle + its metadata.
            # Preserve existing registry/device identifiers when only the
            # garage's capitalization changed. Keep the garage's own spelling
            # on an actual move so runtime comparisons and derived tokens match.
            new_data[CONF_VIN] = vin if vin_changed else entry.data[CONF_VIN]
            new_data.update(vehicle_metadata(vehicle))
            if enc_vin:
                new_data[CONF_ZEEKR_ENC_VIN] = enc_vin
            else:
                new_data.pop(CONF_ZEEKR_ENC_VIN, None)
            # The legacy-only credentials are meaningless on the new platform
            # and their presence sent setup down the dead legacy path (a
            # hybrid entry: legacy keys + zeekr tokens + no platform marker).
            for legacy_key in (
                CONF_CIDPSSO_TOKEN, CONF_CERT_PATH, CONF_KEY_PATH,
                CONF_DEVICE_ID, CONF_DEVICE_IDFA, CONF_DEVICE_IDFV, CONF_REGION,
            ):
                new_data.pop(legacy_key, None)
            # Persist what the form offered (the user may have changed it).
            new_data[CONF_COUNTRY_CODE] = self._country_code
            update: dict[str, Any] = {"data": new_data}
            if vin_changed:
                # Re-pointed at a renumbered car: the unique id follows, or
                # the old VIN stays claimed and can never be added again.
                update["unique_id"] = f"zeekr:{self._email}:{vin}"
                old_token = entry.data.get(CONF_ZEEKR_ENC_VIN) or ""
                manual = entry.options.get(CONF_ZEEKR_ENC_VIN) or ""
                if old_token and old_token != manual:
                    _LOGGER.warning(
                        "Vehicle changed; discarded the previously stored "
                        "vehicle token")
                if manual:
                    if enc_vin:
                        new_options = dict(entry.options)
                        new_options.pop(CONF_ZEEKR_ENC_VIN, None)
                        update["options"] = new_options
                        _LOGGER.warning(
                            "Vehicle changed; replaced the manual vehicle-token "
                            "override with a verified token for the selected vehicle")
                    else:
                        _LOGGER.warning(
                            "Vehicle changed; kept the manual vehicle-token override "
                            "because no replacement was verified; confirm that it "
                            "belongs to the selected vehicle")
            self.hass.config_entries.async_update_entry(entry, **update)
            await self.hass.config_entries.async_reload(entry.entry_id)
            return self.async_abort(
                reason="reconfigure_successful"
                if self.context.get("source") == "reconfigure"  # config_entries.SOURCE_RECONFIGURE (absent on some HA versions)
                else "reauth_successful")

        if _normalized_vin(vin) in {_normalized_vin(v) for v in _already_configured_vins(self.hass)}:
            return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(f"zeekr:{self._email}:{vin}")
        self._abort_if_unique_id_configured()

        metadata = vehicle_metadata(vehicle)
        title = f"{metadata[CONF_VEHICLE_NICKNAME] or 'Geely'} ({vin[-4:]})"
        return self.async_create_entry(
            title=title,
            data={
                CONF_PLATFORM:            PLATFORM_ZEEKR,
                CONF_ZEEKR_REGION:        self._zeekr_region,
                CONF_EMAIL:               self._email,
                CONF_COUNTRY_CODE:        self._country_code,
                CONF_VIN:                 vin,
                CONF_USER_ID:             self._user_id,
                CONF_ZEEKR_ACCESS_TOKEN:  tokens[0],
                CONF_ZEEKR_REFRESH_TOKEN: tokens[1],
                CONF_ZEEKR_HF_TOKEN:      self._zeekr_hf_token or "",
                CONF_ZEEKR_HF_EXPIRY:     int(time.time()) + 172800,
                CONF_ZEEKR_PASSWORD:      enc_password,
                CONF_ZEEKR_ENC_VIN:       enc_vin,
                **metadata,
                CONF_PRESSURE_UNIT:       self._pressure_unit,
                CONF_POLL_MODE:           self._poll_mode,
            },
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> FlowResult:
        """HA enters this step when the coordinator raises ConfigEntryAuthFailed."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        if self._reauth_entry.data.get(CONF_PLATFORM, DEFAULT_PLATFORM) == PLATFORM_ZEEKR:
            return await self.async_step_zeekr_login()
        return await self.async_step_legacy()

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Reconfigure button on an errored entry (HA 2024.7+).

        Shows the backend picker (async_step_platform) so a legacy entry can
        be MIGRATED to the new platform in place (the zeekr reauth branch
        re-stamps the entry); the entry's current platform is the default.
        """
        entry_id = self.context.get("entry_id")
        entry = self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        if entry is None:
            return await self.async_step_user()
        self._reauth_entry = entry
        self._platform_default = entry.data.get(CONF_PLATFORM, DEFAULT_PLATFORM)
        return await self.async_step_platform(user_input)

    @staticmethod
    @callback
    def async_get_options_flow(
        entry: config_entries.ConfigEntry,
    ) -> GeelyIntlOptionsFlow:
        return GeelyIntlOptionsFlow()


class GeelyIntlOptionsFlow(config_entries.OptionsFlow):
    """Lets the polling mode, tire-pressure unit and language be changed after
    setup, instead of being frozen at whatever was picked the first time."""

    # What the first page was told, until the last one is saved.
    _told: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        entry = self.config_entry
        current = {**entry.data, **entry.options}

        new_platform = current.get(CONF_PLATFORM, DEFAULT_PLATFORM) == PLATFORM_ZEEKR
        imap_cfg = entry_imap_config(entry)
        imap_choices = (
            {} if new_platform
            else imap_entry_choices(self.hass, current_id=imap_cfg[CONF_IMAP_ENTRY_ID])
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            # A token pasted from a wrapped line carries the break, or a space
            # where the break was, and copied text can carry a mark that does
            # not show (clean_x_vin); none is part of it. A field the owner
            # emptied can arrive without its key - the frontend leaves an empty
            # optional field out - and either way the override is gone.
            if new_platform:
                user_input[CONF_ZEEKR_ENC_VIN] = clean_x_vin(
                    user_input.get(CONF_ZEEKR_ENC_VIN))
            elif imap_choices:
                user_input[CONF_IMAP_ENTRY_ID] = str(
                    user_input.get(CONF_IMAP_ENTRY_ID) or "").strip()
                user_input.setdefault(CONF_IMAP_FILTER, "")
                user_input.setdefault(CONF_IMAP_OTP_REGEX, "")
                if not validate_otp_regex(user_input[CONF_IMAP_OTP_REGEX]):
                    errors[CONF_IMAP_OTP_REGEX] = "invalid_regex"
            if not errors:
                self._told = user_input
                if not user_input.get(CONF_BETA_FEATURES):
                    return self._save()
                if entry.options.get(CONF_BETA_FEATURES):
                    return await self.async_step_beta()
                return await self.async_step_beta_ask()

        shown = {**current, **(user_input or {})}
        # New-platform vehicles are addressed by an opaque per-vehicle
        # token rather than the plain VIN, and it cannot be derived from
        # anything stored here. Offered only where it applies, and only as
        # an optional field: without it the entry behaves exactly as
        # before, reading status from the old platform.
        extra: dict[Any, Any] = {}
        if new_platform:
            # The owner's own override and nothing else, as a suggestion rather
            # than a default. A default is put back whenever the form leaves an
            # emptied field out, so a pasted token could never be cleared; and
            # read from the entry data as well, the token derived at setup was
            # saved back on every visit as if the owner had typed it.
            extra[vol.Optional(
                CONF_ZEEKR_ENC_VIN,
                description={"suggested_value":
                             entry.options.get(CONF_ZEEKR_ENC_VIN) or ""},
            )] = str
        elif imap_choices:
            shown_imap_id = (
                user_input.get(CONF_IMAP_ENTRY_ID, imap_cfg[CONF_IMAP_ENTRY_ID])
                if user_input is not None else imap_cfg[CONF_IMAP_ENTRY_ID]
            )
            shown_retries = (
                user_input.get(CONF_IMAP_REAUTH_RETRIES, imap_cfg[CONF_IMAP_REAUTH_RETRIES])
                if user_input is not None else imap_cfg[CONF_IMAP_REAUTH_RETRIES]
            )
            shown_filter = (
                user_input.get(CONF_IMAP_FILTER, "")
                if user_input is not None else imap_cfg[CONF_IMAP_FILTER]
            )
            if user_input is not None:
                shown_regex = user_input.get(CONF_IMAP_OTP_REGEX, "")
            elif CONF_IMAP_OTP_REGEX in entry.options:
                shown_regex = entry.options[CONF_IMAP_OTP_REGEX]
            else:
                shown_regex = entry.data.get(CONF_IMAP_OTP_REGEX, "")
            extra[vol.Optional(
                CONF_IMAP_ENTRY_ID,
                default=shown_imap_id,
            )] = vol.In(imap_choices)
            extra[vol.Optional(
                CONF_IMAP_REAUTH_RETRIES,
                default=int(shown_retries),
            )] = vol.All(
                vol.Coerce(int),
                vol.Range(min=MIN_IMAP_REAUTH_RETRIES, max=MAX_IMAP_REAUTH_RETRIES),
            )
            extra[vol.Optional(
                CONF_IMAP_FILTER,
                description={"suggested_value": shown_filter},
            )] = str
            extra[vol.Optional(
                CONF_IMAP_OTP_REGEX,
                description={"suggested_value": shown_regex},
            )] = str

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(
                    CONF_POLL_MODE,
                    default=shown.get(CONF_POLL_MODE, DEFAULT_POLL_MODE),
                ): _choice(CONF_POLL_MODE, POLL_PROFILES),
                vol.Required(
                    CONF_PRESSURE_UNIT,
                    default=shown.get(CONF_PRESSURE_UNIT, DEFAULT_PRESSURE_UNIT),
                ): vol.In(PRESSURE_UNITS),
                vol.Required(
                    CONF_FULL_EXPOSURE,
                    default=shown.get(CONF_FULL_EXPOSURE, False),
                ): bool,
                # Usable pack size in kWh. 0 leaves Range At Full Charge
                # extrapolating the car's own estimate; a real figure makes it
                # the range at this car's own measured consumption instead. No
                # payload carries it and it cannot be guessed - the EX5 alone
                # ships 49.52, 60.22 and 68.39 kWh packs, and the rated range
                # moves again with the trim's wheels and weight.
                vol.Optional(
                    CONF_BATTERY_KWH,
                    default=float(shown.get(CONF_BATTERY_KWH) or 0),
                ): vol.All(vol.Coerce(float), vol.Range(min=0, max=250)),
                # Degrees to add to Exterior Temperature, for an owner who has
                # measured their own car against its cluster. 0 for everyone
                # else, and deliberately not a shipped constant: five
                # synchronised samples read exactly +10, and a sixth, on a car
                # parked for hours, read ten the other way.
                vol.Optional(
                    CONF_EXTERIOR_TEMP_OFFSET,
                    default=float(shown.get(CONF_EXTERIOR_TEMP_OFFSET) or 0),
                ): vol.All(vol.Coerce(float), vol.Range(min=-30, max=30)),
                **extra,
                # Ticked already for who chose a phone in v1.72.0, which had no
                # such box: they are asked as well, as the form is next saved.
                vol.Required(
                    CONF_BETA_FEATURES,
                    default=bool(
                        user_input[CONF_BETA_FEATURES]
                        if user_input is not None and CONF_BETA_FEATURES in user_input
                        else entry.options.get(
                            CONF_BETA_FEATURES, entry.options.get(CONF_PROXIMITY_PHONES))
                    ),
                ): bool,
            }),
            errors=errors,
        )

    async def async_step_beta_ask(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Nobody comes by what is still being tested through a slip."""
        return self.async_show_menu(step_id="beta_ask", menu_options=["beta", "beta_no"])

    async def async_step_beta_no(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Asked whether they mean it, the owner said no."""
        return self._save({CONF_BETA_FEATURES: False})

    async def async_step_beta(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """The settings of what is still being tested. Its owner has ticked the box
        for it, and said yes when asked."""
        options = self.config_entry.options
        if user_input is not None:
            phones = user_input.get(CONF_PROXIMITY_PHONES)
            if phones:
                since = options.get(CONF_PROXIMITY_SINCE)
                if not options.get(CONF_PROXIMITY_PHONES):
                    since = dt_util.utcnow().isoformat()
                user_input[CONF_PROXIMITY_PHONES] = by_registry_id(self.hass, phones)
                user_input.update({CONF_PROXIMITY_SINCE: since} if since else {})
            return self._save(user_input)
        # As suggestions, so that a field the owner has emptied stays empty: the
        # frontend can leave it out of its answer.
        fields: dict[Any, Any] = {vol.Optional(
            CONF_PROXIMITY_PHONES,
            description={"suggested_value": _phones_now(self.hass, options)},
        ): EntitySelector(EntitySelectorConfig(
            # A person has no speed, and can be two devices in two places: the
            # app's own word on one phone.
            filter={"integration": "mobile_app", "domain": "device_tracker"},
            multiple=True))}
        names = _bluetooth_names(self.hass, options)
        if names:
            fields[vol.Optional(
                CONF_PROXIMITY_BLUETOOTH,
                description={"suggested_value":
                             options.get(CONF_PROXIMITY_BLUETOOTH) or []},
            )] = SelectSelector(SelectSelectorConfig(
                options=names, multiple=True, mode=SelectSelectorMode.DROPDOWN))
        return self.async_show_form(step_id="beta", data_schema=vol.Schema(fields))

    def _save(self, more: dict[str, Any] | None = None) -> FlowResult:
        """Write what the pages were told, and nothing before the last of them."""
        entry, told = self.config_entry, {**self._told, **(more or {})}
        # Changing the pressure unit has to reach entities that already exist:
        # Home Assistant only reads suggested_unit_of_measurement when an entity
        # is first registered, so afterwards the display unit lives in the
        # registry and nothing the integration reports will move it.
        new_unit = told.get(CONF_PRESSURE_UNIT)
        if new_unit and new_unit != {**entry.data, **entry.options}.get(CONF_PRESSURE_UNIT):
            _apply_pressure_unit(self.hass, entry, new_unit)
        return self.async_create_entry(title="", data=told)


def _phones_now(hass, options) -> list[str]:
    """The phones chosen for Proximity Lock, by the entity ids they have now. One
    that Home Assistant does not have any more is not offered again."""
    chosen = options.get(CONF_PROXIMITY_PHONES)
    if not chosen:
        return []
    registry = er.async_get(hass)
    return [phone.entity_id for one in chosen
            if (phone := registry.async_get(one)) is not None]


def _bluetooth_names(hass, options) -> list[str]:
    """What the car can be called among the Bluetooth devices of the phones
    chosen for Proximity Lock, and the name chosen before."""
    phones = options.get(CONF_PROXIMITY_PHONES)
    if not phones:
        return []
    from .proximity import bluetooth_names, bluetooth_sensors
    return sorted({*(options.get(CONF_PROXIMITY_BLUETOOTH) or []), *(
        name for sensor in bluetooth_sensors(hass, phones)
        for name in bluetooth_names(hass.states.get(sensor), "paired_devices"))})


def _apply_pressure_unit(hass, entry: config_entries.ConfigEntry, unit: str) -> None:
    """Re-point this vehicle's tire-pressure entities at a new display unit.

    Same mechanism the per-entity settings dialog uses, so history is kept and
    Home Assistant converts the stored kPa readings itself."""
    registry = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if not any(reg_entry.unique_id.endswith(f"_{k}") for k in _TIRE_UNIQUE_ID_KEYS):
            continue
        registry.async_update_entity_options(
            reg_entry.entity_id, "sensor", {"unit_of_measurement": unit}
        )
