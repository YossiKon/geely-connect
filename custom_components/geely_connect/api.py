"""Self-contained Geely TSP / mTLS API client.

Bundles the proven HMAC-SHA1 7-field signer + raw-socket mTLS helper from
poc/geely_mtls.py so this integration has no external poc/ dependency at
runtime.

All public methods are sync - HA wraps them with async_add_executor_job.
"""
# -----------------------------------------------------------------------------
# Portions of this file - the reverse-engineered Geely protocol / field mappings
# (the parts that required protocol research) - are derived from
# nitaybz/geely-global-ha, used under the MIT License. See NOTICE.txt.
# Original framework, security hardening and transport are our own work.
# -----------------------------------------------------------------------------
from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import http.client
import io
import json
import logging
import os
import random
import re
import secrets
import socket
import ssl
import string
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from typing import Any
from urllib.parse import parse_qsl, quote, urlparse

_LOGGER = logging.getLogger(__name__)


class GeelyAuthError(Exception):
    """Raised when the Geely server rejects our credentials.

    Caused by: cidpsso token revoked (e.g. iPhone re-login kicked us out,
    or token aged out), or apis.ecloudeu JWT permanently invalid. The
    coordinator should catch this and surface a re-auth flow."""


class GeelyRegionError(Exception):
    """Raised when a cert server refuses the account as another region's.

    Geely runs separate backends per region (EU, APAC, NA, SA), each with its
    own app credentials, and the region is a property of the account rather
    than of the country picked at setup. An account registered elsewhere gets
    code 1501 'geelyos verify error' from the cert endpoint it was signed
    against - the login and the OTP succeed first, which is what makes it look
    like a bug rather than an unsupported region."""


class GeelyCaptchaUnreachableError(Exception):
    """Raised when the captcha host cannot be reached at the network level.

    The captcha retries exist for the solver's ~85% accuracy, not for the
    network: an unreachable host will not become reachable 45 seconds from
    now, and each dead attempt burns the full connect timeout per resolved
    address. Common causes are DNS filtering (Pi-hole/AdGuard blocklists)
    and router or firewall geo-blocking - captcha4.geely.com is hosted in
    mainland China. The config flow maps this onto a message that names the
    host so the user has something to act on."""


class GeelyControlError(Exception):
    """Raised when the Geely server rejects a control command.

    Common causes:
      - code "8070" 'The last request has not yet been executed'
        (rate-limit; previous command still pending)
      - code "failure" 'Operation failed' (wrong serviceId/params for
        this trim)
      - code 1404/1405 (feature unavailable / vehicle in wrong state)
    Entities catch this and raise what helpers.car_refused() makes of it, so
    that the user sees a toast notification.
    """

    def __init__(self, code: Any, message: str) -> None:
        self.code = code
        # The platforms show it as the error of the press. Whoever raises it
        # masks it first (cut_short).
        self.message = cut_short(message)
        super().__init__(self.message)


# Error codes the Geely gateway returns when our session is invalid.
# Distilled from observed responses + poc/geely_client.py.
_AUTH_FAILURE_CODES: set = {
    # cidpsso/cidpcar token rejected
    60000000, 60000001, 60000110,
    "60000000", "60000001", "60000110",
    # apis.ecloudeu JWT invalid / expired beyond auto-refresh
    1402, "1402",
}

# PUT session/secure answers that refuse the refresh token itself (#101):
# invalid (1403), not matching the JWT carried (1404), expired (1408).
_REFRESH_REFUSED_CODES: set = {1402, 1403, 1404, 1408,
                               "1402", "1403", "1404", "1408"}

# Once the account's login token is dead, only the owner can start a session.
# For how many seconds an odd answer to the refresh token's PUT, counted from
# the first, is taken for a server that is unwell and not for a refusal; and
# for how many none at all is, from the first time the login token was refused
# beside one. Both begin again with Home Assistant.
_ODD_ANSWERS_GRACE = 600
_NO_ANSWER_GRACE = 21600
# The first wait, in seconds, before a failed renewal is tried again.
_RENEW_RETRY = 300

# Codes we treat as "command accepted by the server".
_CONTROL_SUCCESS_CODES: set = {1000, "1000"}

# Cert-provisioning codes that mean "wrong regional backend for this account",
# not "something went wrong". 1501 is a cert server declining to verify a
# GeelyOS token issued by another backend; 1445 is the signature check failing,
# which is what a different region's app credentials produce.
_REGION_MISMATCH_CODES: set = {"1501", "1445"}


# Keys whose values are secrets and must never reach logs or exception text.
# Values compared after normalizing the key with lower() + stripping "-"/"_",
# so every entry here must be in that separator-free form.
_SECRET_KEYS: set = {
    "token", "accesstoken", "accesscode", "authcode", "refreshtoken",
    "cert", "csr", "privatekey", "password",
    "passtoken", "captchaoutput", "sessionid",
    # The captcha's session, beside its proof above: /load and /verify name
    # them so, and the code send calls the first `lotNumber`.
    "lotnumber", "processtoken",
    "cidpssotoken", "jwt", "secret", "appsecret",
    # The scheduled-charging body sends the VIN in "pin", but the field is a
    # PIN by contract and a future firmware could put a real one there.
    "pin",
    # New Geely EM (Zeekr) platform, forward-support for the in-progress #33.
    # These config-entry keys carry the account password and the platform's
    # session tokens - and the HF JWT alone authorises vehicle control, not
    # just status - so a diagnostics download must never surface them. Written
    # in the normalised (lower-cased, separator-free) form redact() compares
    # against; the code that writes them into the entry may land later, but the
    # safelist can know the names first. `zeekr_hf_expiry` is a timestamp, not
    # a secret, and is deliberately absent so it stays readable.
    "zeekraccesstoken", "zeekrrefreshtoken", "zeekrhftoken", "zeekrpassword",
    # The new platform's opaque per-vehicle `x-vin` token (CONF_ZEEKR_ENC_VIN).
    # With a live session it both addresses AND controls the car, so it is a
    # capability secret, not just an identifier - redacted like the tokens
    # above. Normalised form, matched by both passes; see diagnostics._REDACT.
    "zeekrencvin",
    # ...and the same token, should a gateway body name it back. It travels in
    # the `x-vin` header, the only name seen for it; `xVin` and `encVin` are
    # spellings a body might use. No answer seen so far carries one, but the
    # Scheduled trip read hands its body on whole to the diagnostics report,
    # as the status and the catalogue already do.
    "xvin", "encvin",
    # The IDaaS user-center session token as it appears on the wire (the new
    # platform's login responses carry it as `tokenValue`). No path folds a
    # successful login body into a log today, but masking it is a cheap hedge -
    # it is a bearer token like any other.
    "tokenvalue",
    # The original platform's session exchange answers with two more tokens
    # beside the access and refresh tokens: `idToken` and `tcToken` (#101,
    # the answer's keys as an EU EX5 listed them). Nothing reads or stores
    # either, and an accepted answer is not logged; a refused one is quoted in
    # error text, so both are masked should one ever ride along.
    "idtoken", "tctoken",
    # Locally supplied app identities must never appear in diagnostics.
    "hmacaccesskey", "hmacsecret", "sncsecret", "vinkey", "viniv",
    "vinkeyhex", "vinivhex", "euappkeys",
    # An original-login region's app id, which an owner may supply locally
    # with its secret (region_keys.py, #105); "appsecret" is covered above.
    "appid",
    # The entry's certificate and key paths are named after the VIN
    # (.storage/geely_connect/<VIN>/cert.pem), and legacy_cert_paths records
    # retired vehicle VINs for cleanup on removal. diagnostics._REDACT drops
    # them; this pass used to let cert_path/key_path through, which is the
    # drift the two lists exist to prevent.
    "certpath", "keypath", "legacycertpaths",
    # The new platform's HF JWT travels in an Authorization header. No path
    # folds headers into a log today; the hedge costs nothing.
    "authorization",
    # The phones Proximity Lock goes by and the car's name among their
    # Bluetooth devices, options of the entry: people's names, as a rule.
    "proximityphones", "proximitybluetooth",
}

# "key" is ambiguous: it holds PEM material in provisioning responses, but the
# control API uses {"key": "operation", "value": "1"} name/value pairs, where
# the value is a parameter *name* and masking it makes a debug log useless.
# Decide from the value, not the key.
_AMBIGUOUS_KEYS: set = {"key"}

# Not secrets, but they identify a specific person or car, and a debug log is
# the single most-shared artefact when someone opens an issue. Kept partially
# visible - the last four characters are enough to tell two vehicles apart in
# a log without publishing the identifier. Mirrors diagnostics.py, which
# already masks these; the two lists must not drift apart.
_IDENTIFYING_KEYS: set = {
    "vin", "userid", "deviceid", "devicehardwareidfa", "devicehardwareidfv",
    "deviceidfa", "deviceidfv", "email", "mobile", "phone", "username",
    # The login bodies spell the email "account" (cidpsso_login, the new
    # platform's code exchange); a failure body that echoes it is logged.
    "account",
    # The user id a renewed session was issued to (#101), which an entry may
    # keep beside that session's tokens - and still keeps after going back to
    # a version that does not store it.
    "sessionuserid",
    # The other spellings zeekr_client.vehicle_vin() reads a vehicle record's
    # VIN under. A record quoted whole may be another car in the same garage,
    # whose VIN no value pass knows.
    "vehiclevin", "vincode", "tboxvin",
}


def _no_crlf(value: str, what: str) -> str:
    """Guard against HTTP request-line / header injection. The VIN and user_id
    originate from the Geely backend JSON and are interpolated into a hand-built
    raw HTTP request; a CR/LF there would allow header injection / request
    smuggling. Reject rather than sanitize."""
    if "\r" in value or "\n" in value:
        raise ValueError(f"illegal CR/LF in {what}")
    return value


def _mask_tail(value: Any) -> Any:
    """Show only the last four characters of an identifier."""
    text = str(value)
    return f"...{text[-4:]}" if len(text) > 4 else "***"


# A VIN is a path segment in both the storage tree
# (.storage/geely_connect/<VIN>/key.pem) and every control URL
# (/remote-control/vehicle/telematics/<VIN>). Those strings end up in exception
# text, and GeelyAuthError text is shown on Home Assistant's re-authentication
# card as well as written to the log - so redacting response bodies is not
# enough on its own. Config_flow accepts [A-Za-z0-9]{8,20} for a VIN; requiring
# 11 here keeps real path components ("geely_connect", "server_pins.json",
# "telematics", ".storage") intact, since they all carry a separator or are
# shorter.
_VIN_LIKE_SEGMENT = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{11,20}(?![A-Za-z0-9])")


def mask_path(value: Any) -> str:
    """Replace VIN-shaped segments of a path or URL with their last 4 chars."""
    return _VIN_LIKE_SEGMENT.sub(lambda m: f"...{m.group(0)[-4:]}", str(value))


# The user id in a request's query, value and all (`?userId=...&`).
_USER_ID_IN_QUERY = re.compile(r"(?i)([?&]userid=)[^&]*")


def _looks_like_key_material(value: Any) -> bool:
    """True if a "key" field holds a credential rather than a parameter name.

    Control params carry short identifiers like "operation" or "rcs.restart";
    PEM blocks and base64 key blobs are long and have tell-tale markers.
    """
    if not isinstance(value, str):
        return True                       # dict/list under "key" - do not risk it
    return "-----BEGIN" in value or len(value) > 40


def _norm_key(name: Any) -> str | None:
    """The spelling-insensitive form the key lists are written in."""
    if not isinstance(name, str):
        return None
    return name.lower().replace("-", "").replace("_", "")


def redact(obj: Any):
    """Return a copy of a server response / dict with secret values masked.

    Used anywhere a raw response is folded into a log line or exception
    message. Prevents tokens, JWTs, and certificate material from being
    written to Home Assistant's log file, which is often shared when a
    user asks for help. Identifiers in _IDENTIFYING_KEYS are reduced to their
    last four characters rather than removed, so a log stays readable.
    """
    if isinstance(obj, dict):
        # `{"key": <name>, "value": <data>}` - the serviceParameters shape, and
        # the one fire_control prints and the command trail stores. The field
        # name is a *value* here, so matching on key names never sees it and a
        # secret sails straight through. This is the same class of miss that let
        # the VIN out through the scheduled-charging `pin` field once already.
        pair_name = obj.get("key")
        pair_norm = (_norm_key(pair_name)
                     if "value" in obj and isinstance(pair_name, str)
                     and len(pair_name) <= 40 else None)
        out = {}
        for k, v in obj.items():
            norm = _norm_key(k)
            if k == "value" and pair_norm is not None:
                norm = pair_norm      # judge the payload by the name beside it
            if norm in _SECRET_KEYS or (
                norm in _AMBIGUOUS_KEYS and _looks_like_key_material(v)
            ):
                out[k] = "***redacted***"
            elif norm in _IDENTIFYING_KEYS and not isinstance(v, (dict, list, tuple)):
                out[k] = _mask_tail(v)
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact(v) for v in obj]
    return obj


def _lifetime(value: Any, default: int) -> int:
    """A token lifetime in seconds from a login reply, or `default`.

    Read raw, a null or a non-numeric `expiresIn` raised after the new token
    was stored and before its expiry was, so the next call refreshed again:
    a new session, and the phone app signed out, on every call. A lifetime
    no longer than the minute _ensure_jwt renews early by would do the same,
    expiring on arrival."""
    try:
        seconds = int(value)
    except (TypeError, ValueError, OverflowError):   # OverflowError: Infinity
        return default
    return seconds if seconds > 60 else default


def _is_auth_failure(resp: dict) -> bool:
    return resp.get("code") in _AUTH_FAILURE_CODES


# The values hide_values is given are longer in practice: a VIN has eight
# characters at least, a token many more, an email address six or more. A
# shorter one could be a piece of a word, and the error classifiers read
# words ("token", "auth").
_HIDE_MIN_LEN = 6


class AnyCase(str):
    """A value hide_values matches in any case, as it does an address: a
    VIN, marked by whoever holds one. A garage may write a VIN in either
    case, and setup takes one that differs only in letter case for the same
    car, keeping the spelling the entry stored (#126), so a gateway can name
    the car in a spelling no copy held here has. No value is taken for a
    VIN by its shape: what setup accepts as one, 8 to 20 letters and
    digits, could as well be a user id, an app id or a short token."""

    __slots__ = ()


def _mask(value: str) -> str:
    """`value` masked character for character: a letter, digit or underscore
    becomes an X, anything else an asterisk."""
    return "".join("X" if ch.isalnum() or ch == "_" else "*" for ch in value)


def _quoted_forms(value: str) -> set[str]:
    """`value` as it stands, and as repr() writes it between quotes - as
    text, which is how requests names a header value it refuses and how
    str() quotes the strings of an answer, and as latin-1 bytes, which is
    how http.client names one (`Invalid header value b'...'`). Both refuse
    a value holding a bare line break and write the break escaped, so such
    a value is quoted only in an escaped form.

    repr() quotes a string holding an apostrophe between double quotes,
    unless it holds a double quote too: then between single quotes, with
    each apostrophe escaped. A value quoted inside such a string - a
    sentence naming an address in double quotes - is written that way, so
    each repr() is taken in both modes: as the value alone would be quoted,
    and with a double quote ahead of it. A value with nothing either repr()
    escapes, in either mode, has one form."""
    forms = {value, repr(value)[1:-1], repr('"' + value)[2:-1]}
    try:
        raw = value.encode("latin-1")
    except UnicodeEncodeError:
        return forms
    forms.update((repr(raw)[2:-1], repr(b'"' + raw)[3:-1]))
    return forms


def hide_values(text: str, values: Iterable[Any]) -> str:
    """`text` with each of `values` masked wherever it stands in it.

    redact() masks by key name, which a value inside a sentence escapes: an
    error message worded around the vehicle token, the VIN or a session token
    would carry it whole into the log, an error Home Assistant shows or a
    diagnostics report. So the error text built from an answer has those
    values taken out here, before anything cuts it short - a cut through a
    value leaves a prefix no replace can match. Both platforms' clients run
    it (GeelyApi.hidden, ZeekrClient.hidden).

    Each value is matched in each of its quoted forms too (_quoted_forms):
    an answer folded in with str() quotes a value through repr(), and a
    transport that refuses a header - for a line break in a token, say -
    names the value escaped. Matched only as it stands, a value holding a
    line break went into the text whole, escaped, and so did an address
    holding an apostrophe that an answer named in double quotes.

    The mask keeps the length and the kind of each character as it stands
    in the text (_mask), so nothing around it moves and no word boundary
    comes or goes: a cut falls where it fell, and the error classifiers,
    which decide whether a password login runs, read the same words outside
    the value as they did - a code written right against a value
    (`code=401<token>`) included. The longest form goes first, so one held
    inside another is not split, and forms of one length in a fixed order,
    so the same text comes out on every run; a value under _HIDE_MIN_LEN
    characters is left.

    An e-mail address - any value with an @ in it - is matched in any case:
    the original platform keeps the address as it was typed and the new one
    lower-cases it, and a gateway may name it lower-cased or as the account
    was registered, so matched as it stands it went in whole. A case-blind
    match takes one character for each of the address's - a ß a gateway
    writes as SS is not matched - and is masked as it stands in the text,
    so the mask keeps its shape. A letter a bytes form writes as an escape
    is matched in its own case only: an address goes in no header, and a
    transport that refuses one quotes it as it was sent. A VIN marked
    AnyCase is matched in any case the same way, in every text, and so is a
    plain copy of it among the values: a gateway may name the car in
    another case than the one its holder keeps. No other value is matched
    in another case: a token or an id in another case is another value, and
    one matched in any case could be a word. A password is never among the
    values: masked by value, one that is a word would be pointed at
    wherever the word stood."""
    return value_mask(values)(text)


def value_mask(values: Iterable[Any]) -> Callable[[str], str]:
    """hide_values for many texts: what the returned function is given comes
    back with each of `values` masked as hide_values masks it, the forms and
    their masks worked out once rather than for every text - the diagnostics
    report masks each of its thousands of strings. The forms of an address
    and of a marked VIN (AnyCase) are matched by a case-blind pattern, in
    their place in the order; an address's only in a text with an @ in it,
    since most of a report's strings have none, and nothing can match one
    in a text without one."""
    values = [v for v in values if v and len(str(v)) >= _HIDE_MIN_LEN]
    forms = {form for v in values for form in _quoted_forms(str(v))}
    blind = {form for v in values if isinstance(v, AnyCase)
             for form in _quoted_forms(str(v))}
    steps: list[tuple[str, str | None, re.Pattern | None]] = []
    for form in sorted(forms, key=lambda f: (-len(f), f)):
        if "@" in form or form in blind:
            steps.append((form, None, re.compile(re.escape(form), re.IGNORECASE)))
        else:
            steps.append((form, _mask(form), None))

    def hide(text: str) -> str:
        has_address = "@" in text
        for form, mask, any_case in steps:
            if any_case is None:
                text = text.replace(form, mask)
            elif has_address or "@" not in form:
                text = any_case.sub(_mask_match, text)
        return text
    return hide


def masked_strings(obj: Any, hide: Callable[[str], str]) -> Any:
    """`obj` with `hide` (value_mask) run over every string it holds, a
    key's included. A number is left as it is."""
    if isinstance(obj, str):
        return hide(obj)
    if isinstance(obj, Mapping):
        return {masked_strings(k, hide): masked_strings(v, hide) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [masked_strings(v, hide) for v in obj]
    return obj


def _mask_match(match: re.Match) -> str:
    """A case-blind match, masked as it stands in the text."""
    return _mask(match.group())


def _shorten_vin(text: Any, vin: str) -> Any:
    """`text` with `vin` shortened to its last four characters, as the
    command trail shows it, wherever it stands in any case - as hide_values
    matches a VIN marked AnyCase - and kept as it stands there; anything
    that is not text comes back as it was."""
    if vin and isinstance(text, str):
        return re.sub(re.escape(vin), _shortened, text, flags=re.IGNORECASE)
    return text


def _shortened(match: re.Match) -> str:
    """A VIN in the text, shortened as _shorten_vin shortens it."""
    return f"...{match.group()[-4:]}"


# The most of an error or of an answer that a log line, or the error of a
# press, quotes, in characters. An answer runs to 200,000 bytes on the pinned
# connection, and to 1 MiB in the sign-in and on the Geely EM platform.
_QUOTE_MAX = 2000


def cut_short(text: str) -> str:
    """`text` for a log line or an error, to its first _QUOTE_MAX characters.
    Only after the masking: a cut through a value would leave a part of it
    that nothing matches."""
    return text if len(text) <= _QUOTE_MAX else text[:_QUOTE_MAX] + "..."


def _check_control_resp(resp: dict, vin: str = "",
                        hide: Iterable[Any] = ()) -> dict:
    """Raise GeelyControlError if the response is not a success.

    Note: a successful response (`code=1000, success=True`) means the
    GATEWAY accepted the command - not that the car physically executed
    it. Status-field diff is the only way to verify execution. But this
    check at least catches obvious failures (wrong params, rate limit,
    unsupported feature).

    The refusal's message is the gateway's own sentence, which the platforms
    show as the error of the press (and an automation's log line repeats),
    so `vin` is shortened in it to its last four characters, as the command
    trail shortens it, and each of `hide` - the client's session values
    (GeelyApi.hidden) - is masked where the sentence repeats it. A refusal
    with no message is worded around its code.
    """
    if _is_auth_failure(resp):
        raise GeelyAuthError(f"control rejected: {resp.get('code')}")
    code = resp.get("code")
    if code in _CONTROL_SUCCESS_CODES and resp.get("success") in (True, "true"):
        return resp
    message = resp.get("message") or f"Geely server returned code={code!r}"
    if not isinstance(message, str):
        message = str(redact(message))
    raise GeelyControlError(code, _shorten_vin(hide_values(message, hide), vin))


def window_length(start: str, end: str) -> str:
    """The length of a charging window as HH:MM, across midnight if need be.

    How the E2's app states its window: 10:00 to 17:00 is "07:00", 23:00 to
    07:00 is "08:00" (#72). A window that starts where it ends has no length
    the app could have sent, so it is refused rather than sent as "00:00".
    """
    def minutes(hhmm: str) -> int:
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)
    length = (minutes(end) - minutes(start)) % (24 * 60)
    if not length:
        raise ValueError("the charging window starts where it ends")
    return f"{length // 60:02d}:{length % 60:02d}"


# ---------- HMAC signer (proven bit-exact against iOS framework) ----------

def _percent_encode_value(s: str) -> str:
    enc = quote(s, safe="!*'();@&=+$?#[]")
    return enc.replace("/", "%2F").replace(":", "%3A").replace(",", "%2C")


def _build_sign_string(*, method, path, query, accept, nonce, sig_version,
                       timestamp_ms, body) -> str:
    accept = accept or "application/json;responseformat=3"
    sh = {
        "x-api-signature-nonce": nonce,
        "x-api-signature-version": sig_version,
    }
    canonical_headers = "".join(f"{k}:{sh[k]}\n" for k in sorted(sh.keys()))
    qis = sorted(parse_qsl(query, keep_blank_values=True), key=lambda kv: kv[0])
    canonical_query = ""
    for k, v in qis:
        canonical_query += f"{k}={_percent_encode_value(v)}&"
    if len(canonical_query) >= 2:
        canonical_query = canonical_query[:-1]
    md5_b64 = base64.b64encode(hashlib.md5(body).digest()).decode()
    return "\n".join([accept, canonical_headers, canonical_query, md5_b64,
                      f"{timestamp_ms}", method.upper(), path])


_NONCE_HEX = "0123456789abcdef"
_NONCE_ALNUM = string.ascii_uppercase + string.digits


def _make_nonce() -> str:
    """Mimic Android's nonce format: 3hex-12hex 7alnum 13ts.

    Cosmetic only - the nonce just has to look like the app's and be unique
    per request; it carries no security weight, which is why `random` rather
    than `secrets` is fine here."""
    prefix = "".join(random.choices(_NONCE_HEX, k=3))
    middle = "".join(random.choices(_NONCE_HEX, k=12))
    suffix = "".join(random.choices(_NONCE_ALNUM, k=7))
    return f"{prefix}-{middle}{suffix}{int(time.time() * 1000)}"


# ---------- Raw-socket mTLS sender ----------

# A chunk-size line is plain hex, optionally followed by ";extensions". int()
# would also take a sign, whitespace and underscores - and a negative size sent
# the cursor backwards, so a stream starting "-6\r\n" looped forever while the
# output grew without bound. Match the token instead of converting it.
_CHUNK_SIZE = re.compile(rb"\A([0-9A-Fa-f]{1,8})[ \t]*(?:;.*)?\Z", re.S)


def _parse_chunked(body: bytes) -> bytes:
    out = b''
    pos = 0
    while pos < len(body):
        end = body.find(b'\r\n', pos)
        if end < 0:
            break
        m = _CHUNK_SIZE.match(body[pos:end])
        if not m:
            break
        sz = int(m.group(1), 16)
        if sz == 0:
            break
        pos = end + 2
        out += body[pos:pos + sz]
        pos += sz + 2
    return out


class GeelyTLSPinError(Exception):
    """Raised when a server's public key does not match the stored pin.

    A mismatch means the certificate the server presented is NOT the one we
    recorded on first contact - i.e. a possible man-in-the-middle. We fail
    the connection closed rather than sending any credentials."""


# ---------------------------------------------------------------------------
# Secure transport
# ---------------------------------------------------------------------------
# The upstream project connected with `check_hostname = False` +
# `verify_mode = CERT_NONE`, i.e. it trusted ANY certificate any server
# presented, on EVERY request - including the ones carrying the cidpsso
# token, the rotating JWT, and the mTLS client key. That makes a
# man-in-the-middle (rogue Wi-Fi, DNS spoof, compromised router) able to
# impersonate `apis.ecloudeu.com`, capture those credentials and then
# lock/unlock or climate-control the car.
#
# We replace that with a two-tier, always-fail-closed strategy:
#
#   1. Try a STRICT connection: full chain + hostname validation against
#      the OS trust store (public CAs). If Geely uses public certificates
#      this Just Works with zero config and is the strongest option.
#
#   2. If (and only if) strict validation fails, fall back to PUBLIC-KEY
#      PINNING - but only for the one host that provably cannot chain to a
#      public root, and only against a pin we already know. The pinned key
#      ships with the integration (_BUNDLED_TLS_PINS), so even the very
#      first connection is checked instead of trusting whatever answers.
#
# Two rules keep the fallback from becoming a downgrade attack, which is the
# mistake an audit found in the first version of this file: a host must be
# on the private-PKI allowlist to use it at all, and a host that has ever
# validated strictly is remembered and can never use it afterwards. Without
# those, an attacker could present any self-signed certificate on any
# connection, force the fallback, and be trusted on first use.

_TLS_LEGACY_RENEG = 0x4   # OP_LEGACY_SERVER_CONNECT - old handshake mode only

# Hosts that legitimately cannot validate against a public CA: the regional
# control gateways, which serve a leaf issued by Geely's own PKI ("Geely Trust
# Center / External Services Issuing EU-CA") and send no intermediate. Every
# other Geely host answers with a normal GlobalSign or Amazon chain and so must
# validate strictly.
_PRIVATE_PKI_HOSTS: frozenset = frozenset({
    "apis.ecloudeu.com",
    "apis.ecloudus.com",
    "apis.ecloudkr.com",
    # The UAE control gateway, used only with owner-supplied keys (#105).
    "tsp-geely-apis-uae.xcloudsvc.com",
})

# SubjectPublicKeyInfo SHA-256 pins (base64) for those hosts. Captured
# 2026-07-30 and cross-checked against all three published A records and two
# independent DoH resolvers, so a single poisoned network path could not have
# produced them. Because a pin is present here, the host below never uses
# trust-on-first-use - it is verified from the first connection onwards.
_BUNDLED_TLS_PINS: dict[str, tuple[str, ...]] = {
    "apis.ecloudeu.com": ("Hm0olBoClunXgMp4wFvdrr8SC5iSt+LX6iyB4N828C8=",),
    "apis.ecloudus.com": ("yTrWM8YjYq6ivb6HP1usQiBdgZYGiCwR6yuQYOm2KVs=",),
    # Captured 2026-08-03 from all three published A records
    # (3.34.148.140, 3.36.84.152, 3.39.68.203) - same SPKI on all, cross-checked
    # against the strict-failure chain (Geely Trust Center / EU-CA leaf,
    # subject CN=apis.ecloudkr.com, valid 2022-2032).
    "apis.ecloudkr.com": ("XFUV7VhyECWtALG5wEQoAj3FSWtsf3IpBq6l2mBgVWA=",),
    # Captured 2026-11-02 from all three published A records (13.124.241.156,
    # 3.34.6.92, 3.37.250.216; the same three from the system resolver, Google
    # and AdGuard DoH) - same SPKI on all, subject
    # CN=tsp-geely-apis-uae.xcloudsvc.com, valid 2025-2035. Its signature, and
    # apis.ecloudeu.com's, both verify under one P-256 key recovered from them:
    # the leaf was issued by the same Geely EU-CA as the hosts pinned above.
    "tsp-geely-apis-uae.xcloudsvc.com": ("JIGFVVeM/B567lljFZ+hktI1eY5lNFbZq60UfABgclQ=",),
}

# OpenSSL verify codes that mean "the chain is fine, we just don't have this
# CA": 18 self-signed leaf, 19 self-signed root in chain, 20 issuer not found
# locally (what apis.ecloudeu.com actually returns, since it sends no
# intermediate). An expired certificate or a hostname mismatch is a bad
# certificate no matter who issued it, so those never reach the fallback.
_PRIVATE_CA_VERIFY_CODES: frozenset = frozenset({18, 19, 20})


def _strict_ctx() -> ssl.SSLContext:
    """Verifying TLS context: OS trust store + certifi, hostname checked."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:  # noqa: BLE001 - certifi optional; OS store still loaded
        pass
    ctx.options |= _TLS_LEGACY_RENEG
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _pinning_ctx() -> ssl.SSLContext:
    """Context used ONLY for the pinning fallback. Verification is done
    manually against the stored pin after the handshake, so the context
    itself does not chain-validate - but we never trust the result unless
    the pin matches."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.options |= _TLS_LEGACY_RENEG
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    # Explicit, not inherited: a bare context takes its floor from the
    # interpreter's build profile, and some distributions defer that to
    # OpenSSL's policy, which can still allow TLS 1.0.
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def _spki_sha256_b64(der_cert: bytes) -> str:
    """SHA-256 of the certificate's SubjectPublicKeyInfo, base64. This is a
    key pin, not a cert pin, so it survives routine certificate renewals
    that keep the same key pair."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_der_x509_certificate(der_cert)
    spki = cert.public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return base64.b64encode(hashlib.sha256(spki).digest()).decode()


def _close_quietly(sock: socket.socket) -> None:
    try:
        sock.close()
    except OSError:
        pass


def _load_pin_store(pin_path: str | None) -> dict[str, dict]:
    """Read server_pins.json as {host: {"pins": [...], "strict": bool}}.

    Fails closed on purpose: a file that exists but cannot be read or parsed
    raises instead of returning an empty store, because an empty store is
    what re-opens trust-on-first-use for that host.

    Pin files written by 0.9.x stored a bare list per host; those are migrated
    in memory and rewritten on the next successful connection."""
    if not pin_path or not os.path.exists(pin_path):
        return {}
    try:
        with open(pin_path, "r") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as e:
        # The OS error names the file, and the file sits in a directory named
        # after the VIN - mask the error text as well as the path, and drop
        # the original cause so a formatted traceback does not print it raw.
        raise GeelyTLSPinError(
            f"{mask_path(pin_path)} exists but could not be read ({mask_path(e)}). "
            "Refusing to continue without the pins it should contain - fix or "
            "delete it."
        ) from None
    if not isinstance(raw, dict):
        raise GeelyTLSPinError(f"{mask_path(pin_path)} is not a JSON object; refusing to use it")

    store: dict[str, dict] = {}
    for host, entry in raw.items():
        if isinstance(entry, list):
            pins, strict = entry, False
        elif isinstance(entry, dict):
            pins, strict = entry.get("pins") or [], bool(entry.get("strict"))
        else:
            raise GeelyTLSPinError(f"{mask_path(pin_path)}: malformed entry for {host}")
        store[host] = {
            "pins": [p for p in pins if isinstance(p, str)],
            "strict": strict,
        }
    return store


def _save_pin_store(pin_path: str, store: dict) -> None:
    """Write the pin store atomically, so an interrupted write cannot leave a
    truncated file that _load_pin_store would then refuse (or, worse, that an
    older parser would read as 'no pins known').

    The store sits in the VIN's folder, and it can be written before the
    certificate step ever ran - a first setup that failed there - so this
    makes the folders private as that step does: the VIN's folder, and the
    integration's own folder above it, whose entries are named after VINs.
    makedirs gives `mode` to the leaf only. The parent is touched only when
    it is that folder, .storage/geely_connect."""
    vin_dir = os.path.dirname(pin_path)
    os.makedirs(vin_dir, mode=0o700, exist_ok=True)
    parent = os.path.dirname(vin_dir)
    # .storage/<const.DOMAIN>, written out: this module does not import const.
    ours = (os.path.basename(parent) == "geely_connect"
            and os.path.basename(os.path.dirname(parent)) == ".storage")
    for d in (vin_dir, parent) if ours else (vin_dir,):
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass   # a filesystem without mode bits (FAT, some mounts)
    tmp_path = f"{pin_path}.tmp"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(store, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, pin_path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _secure_tls_connect(host: str, port: int, *, pin_path: str | None,
                        client_cert: str | None = None,
                        client_key: str | None = None,
                        timeout: int = 30) -> ssl.SSLSocket:
    """Open a TLS connection to (host, port), fail-closed.

    Strict public-CA validation first. Only a *verification* failure, on a
    host that is both on the private-PKI allowlist and has never validated
    strictly before, may fall back to public-key pinning; anything else
    propagates and no data is sent.

    One residual exposure in the fallback: the mTLS client certificate is
    offered during the handshake, so a pin mismatch is detected only after
    an impostor has seen that certificate. It is a public certificate - the
    private key never leaves the host and the handshake signature is not
    replayable - so this leaks the vehicle's certificate to an attacker who
    is already on the path, not the ability to use it."""
    store = _load_pin_store(pin_path)
    entry = store.get(host) or {}
    accepted = set(_BUNDLED_TLS_PINS.get(host, ())) | set(entry.get("pins") or ())

    # --- Tier 1: strict public-CA validation ---
    strict = _strict_ctx()
    if client_cert:
        strict.load_cert_chain(client_cert, client_key)
    raw = socket.create_connection((host, port), timeout=timeout)
    try:
        ssock = strict.wrap_socket(raw, server_hostname=host)
    except ssl.SSLCertVerificationError as e:
        _close_quietly(raw)
        strict_error = e
    except Exception:
        _close_quietly(raw)
        raise
    else:
        # A pin is a requirement, not a fallback. Chain validation succeeding
        # is not enough for a host we ship a key for: an interception proxy
        # whose root is in the OS trust store - a corporate middlebox, an
        # antivirus TLS scanner, a mis-issuing CA - produces a chain that
        # validates here, and checking the pin only on the failure path would
        # let exactly the attacker pinning exists to stop walk straight
        # through. So verify it on this path too whenever we have one.
        if accepted:
            der = ssock.getpeercert(binary_form=True)
            spki = _spki_sha256_b64(der) if der else None
            if spki not in accepted:
                ssock.close()
                raise GeelyTLSPinError(
                    f"{host} presented a publicly-trusted certificate whose key "
                    f"{spki} is not one we expect {sorted(accepted)}. A valid "
                    "chain is not sufficient for this host - refusing to send "
                    "credentials. This is what an intercepting proxy looks "
                    "like. If Geely has genuinely moved this host to a public "
                    "CA, please open an issue so the pin can be updated."
                )
        # Remember that this host validates publicly, so no later connection
        # can be pushed into the pinning fallback by a bad certificate.
        if pin_path and not entry.get("strict"):
            store[host] = {"pins": sorted(entry.get("pins") or []), "strict": True}
            try:
                _save_pin_store(pin_path, store)
            except OSError as e:
                _LOGGER.warning(
                    "could not record that %s validates publicly (%s); the "
                    "host allowlist still blocks a pinning downgrade",
                    host, mask_path(e),
                )
        return ssock

    # --- Tier 2: public-key pinning, for Geely's private-PKI gateway only ---
    if entry.get("strict"):
        raise GeelyTLSPinError(
            f"{host} has presented a publicly-trusted certificate before but "
            f"now fails validation ({strict_error.verify_message or strict_error}). "
            "Refusing to downgrade to key pinning - possible man-in-the-middle."
        )
    if host not in _PRIVATE_PKI_HOSTS:
        raise GeelyTLSPinError(
            f"{host}: certificate validation failed "
            f"({strict_error.verify_message or strict_error}) and this host is "
            "not one that uses Geely's private CA, so key pinning does not "
            "apply. Refusing to connect."
        ) from strict_error
    if getattr(strict_error, "verify_code", None) not in _PRIVATE_CA_VERIFY_CODES:
        raise GeelyTLSPinError(
            f"{host}: certificate validation failed with "
            f"{strict_error.verify_message or strict_error}, which is not a "
            "private-CA condition - an expired certificate or a hostname "
            "mismatch is a bad certificate however it was issued. Refusing to "
            "fall back to key pinning."
        ) from strict_error

    ctx = _pinning_ctx()
    if client_cert:
        ctx.load_cert_chain(client_cert, client_key)
    raw = socket.create_connection((host, port), timeout=timeout)
    try:
        ssock = ctx.wrap_socket(raw, server_hostname=host)
    except Exception:
        _close_quietly(raw)
        raise

    der = ssock.getpeercert(binary_form=True)   # available even under CERT_NONE
    if not der:
        ssock.close()
        raise GeelyTLSPinError(f"{host}: server sent no certificate")
    spki = _spki_sha256_b64(der)

    if accepted:
        if spki in accepted:
            return ssock                          # pin matches → trusted
        ssock.close()
        # The pin file sits in the car's own folder, named by its VIN, so the
        # path is masked as in every other pin error.
        raise GeelyTLSPinError(
            f"{host}: server key {spki} does not match the expected key(s) "
            f"{sorted(accepted)} - possible man-in-the-middle; refusing to "
            "send credentials. If Geely has legitimately rotated this key, "
            f"add the new one to {mask_path(pin_path or 'server_pins.json')} "
            "and open an issue so it can ship as the bundled pin."
        )

    # No bundled pin and nothing stored: first contact with a private-PKI
    # host we do not ship a pin for. Record what it presented (TOFU) and treat
    # a failure to persist as fatal - a pin that is not written means the next
    # connection would trust a different key just as readily.
    if not pin_path:
        ssock.close()
        raise GeelyTLSPinError(
            f"{host}: no pin store available, so its key cannot be remembered; "
            "refusing to trust it for a single connection."
        )
    store[host] = {"pins": [spki], "strict": False}
    try:
        _save_pin_store(pin_path, store)
    except OSError as e:
        ssock.close()
        # Drop the raw OSError cause so formatted tracebacks do not print the
        # unmasked VIN directory inside pin_path.
        raise GeelyTLSPinError(
            f"{host}: could not persist the first-use pin to {mask_path(pin_path)} "
            f"({mask_path(e)}); refusing to continue unverified."
        ) from None
    _LOGGER.warning(
        "%s is not publicly-trusted and ships no bundled pin; recorded its "
        "public key on first use: %s. Later connections require this exact "
        "key.", host, spki,
    )
    return ssock


# An answer has this long, from when its request was sent to its last byte:
# a read of it is begun only while time is left - on the pinned transport
# (_read_to_close), in the login session (_legacy_session) and on the Geely
# EM platform (zeekr_client), the last two through _AnswerInTime below;
# geetest_solver keeps a copy for the captcha's session. Each read still
# waits no longer than the call's timeout, so a server that says nothing is
# let go at that timeout as before. One that sent a byte at a time, each
# within it, was read for as long as it kept on; it is now let go once this
# long has passed, one read's timeout later at most.
_ANSWER_SECONDS = 60


def _read_to_close(ssock) -> bytes:
    """What the server sends on `ssock` until it closes the connection, read
    in pieces of 4096 bytes and no further once past 200,000 bytes or past
    _ANSWER_SECONDS - a TimeoutError then, the class a read that times out
    raises."""
    ends = time.monotonic() + _ANSWER_SECONDS
    data = b""
    while True:
        if time.monotonic() >= ends:
            raise TimeoutError(f"an answer still arriving after {_ANSWER_SECONDS} s "
                               "was not read further")
        c = ssock.recv(4096)
        if not c:
            break
        data += c
        if len(data) > 200_000:
            break
    return data


class _ReadsInTime(io.RawIOBase):
    """The socket reads of one answer, none begun once _ANSWER_SECONDS have
    passed since the answer was made - in getresponse(), once the request
    was sent, not at its first byte - with a TimeoutError then, the class a
    read that times out raises. Each read still waits no longer than the
    connection's timeout. Before, that was the only bound: an answer sent a
    byte at a time, each within it, was read for as long as it kept coming -
    its body as far as its reader read, its status line and headers up to
    http.client's own limits on a line and on their number - and interim
    answers (100 Continue) and a chunked answer's trailer, which http.client
    reads one line after another with no count, with no limit at all. Now
    no read of it is begun after _ANSWER_SECONDS, so it ends within one
    read's timeout of that."""

    def __init__(self, raw: io.RawIOBase) -> None:
        super().__init__()
        self._raw = raw
        self._ends = time.monotonic() + _ANSWER_SECONDS

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int | None:
        if time.monotonic() >= self._ends:
            raise TimeoutError(f"an answer still arriving after {_ANSWER_SECONDS} s "
                               "was not read further")
        return self._raw.readinto(buffer)

    def close(self) -> None:
        self._raw.close()
        super().close()


# The most of an answer's head - its status line, its header lines and any
# interim answers (100 Continue) before them - that _AnswerInTime reads: 256
# KiB in all, the size of the header limit in Chromium (kMaxHeaderBufSize)
# and in OkHttp (HEADER_LIMIT). http.client reads each line to 64 KiB and
# keeps fewer than 100 header lines (100 from Python 3.15), and parsing
# those can take many times their size, in time that _ANSWER_SECONDS does
# not cut short, as the parse reads nothing: about 6 MB of them took from
# tens of MB of memory to about 700 MB, by what they held, the heaviest in
# about 25 s, in the measure here, where within 256 KiB the heaviest of
# seven contents tried took about 32 MB and 2 s. A longer head is refused
# at the line that takes it past, as soon as that line is read and before
# its header lines are parsed, with an HTTPException - the class
# http.client refuses too many header lines with, and the parent of its
# LineTooLong - so each caller words it as it words those.
_HEAD_MAX = 256 * 1024


class _HeadCounted:
    """An answer's reader while _AnswerInTime.begin() reads its head: each
    line handed to http.client is counted, and the one that takes them past
    _HEAD_MAX bytes is refused instead, with an HTTPException. Each read
    asks for what http.client asks, so within the budget its own refusals -
    a line past 64 KiB, too many header lines - come as before.
    Anything else asked of it is the reader's own."""

    def __init__(self, fp) -> None:
        self._fp = fp
        self._left = _HEAD_MAX

    def readline(self, limit: int = -1) -> bytes:
        line = self._fp.readline(limit)
        self._left -= len(line)
        if self._left < 0:
            raise http.client.HTTPException(
                f"got more than {_HEAD_MAX} bytes when reading status and header lines")
        return line

    def __getattr__(self, name: str) -> Any:
        return getattr(self._fp, name)


def _forget_unread(headers: Any) -> None:
    """Drop what http.client's parser could not read of an answer's header
    lines. By the line, it notes a defect, keeps the rest as text beside the
    headers it did read, or does both. Nothing here reads either, but
    urllib3 writes both to the log at WARNING - "Failed to parse headers",
    with the request's whole URL: a cookie or a token in one of those lines,
    and on the captcha's session, which has a copy of this, the captcha's
    values in the query. The answer is used as before, by the headers that
    were read."""
    if headers is not None:
        headers.defects = []
        headers.set_payload(None)


class _AnswerInTime(http.client.HTTPResponse):
    """http.client's answer with its socket read through _ReadsInTime and
    its head through _HeadCounted, and nothing kept of header lines that
    could not be read (_forget_unread): the response_class of every
    connection zeekr_client opens and of the login session's
    (_legacy_session)."""

    def __init__(self, sock, *args, **kwargs) -> None:
        super().__init__(sock, *args, **kwargs)
        self.fp = io.BufferedReader(_ReadsInTime(self.fp.detach()))

    def begin(self, *args: Any, **kwargs: Any) -> None:
        # What begin() is given goes on to http.client's: CPython 3.15
        # passes it _max_headers when a connection sets
        # max_response_headers, and CPython's main branch, as read when
        # this was written, passes support_continue to every answer.
        fp = self.fp
        self.fp = counted = _HeadCounted(fp)
        try:
            super().begin(*args, **kwargs)
        except http.client.RemoteDisconnected:
            raise                                 # it quotes nothing
        except (http.client.BadStatusLine, http.client.UnknownProtocol) as e:
            # http.client words these with the line itself, which can repeat
            # what the request sent: a token, the one-time code, the
            # captcha's values. The class says what happened.
            raise type(e)("a first line that is no status line") from None
        except RecursionError:
            # The parser can run out of Python's stack on header lines well
            # within the budget. Refused as any head that cannot be read:
            # as a RecursionError it passed for a fault in this code, and
            # the code send tried the captcha again for it.
            raise http.client.HTTPException("could not read the header lines") from None
        finally:
            # The body is read through the answer's own reader, unless
            # http.client closed the answer on a status line it could not
            # read, which leaves it none.
            if self.fp is counted:
                self.fp = fp
        _forget_unread(self.headers)


def _raw_https(host: str, method: str, path: str, headers: dict, body: bytes,
               *, pin_path: str | None, client_cert: str | None = None,
               client_key: str | None = None, timeout: int = 20) -> bytes:
    """Minimal HTTP/1.1 request over the verified/pinned transport. Returns
    the response body bytes. Used for the non-mTLS token calls so they get
    the same MITM protection as the main data path (the upstream project
    sent these over an unverified `urllib` connection)."""
    _no_crlf(path, "request path")
    _no_crlf(host, "host")
    h = dict(headers)
    h["Host"] = host
    h["Connection"] = "close"
    h["Content-Length"] = str(len(body))
    for _hk, _hv in h.items():
        _no_crlf(str(_hk), "header name")
        _no_crlf(str(_hv), "header value")
    head_lines = [f"{method} {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in h.items()]
    req_bytes = ("\r\n".join(head_lines) + "\r\n\r\n").encode() + body
    ssock = _secure_tls_connect(host, 443, pin_path=pin_path,
                                client_cert=client_cert, client_key=client_key,
                                timeout=timeout)
    try:
        ssock.send(req_bytes)
        data = _read_to_close(ssock)
    finally:
        ssock.close()
    head_part, _, body_part = data.partition(b"\r\n\r\n")
    if b"chunked" in head_part.lower():
        body_part = _parse_chunked(body_part)
    return body_part


# ---------- Command trail (read by diagnostics) ----------

class CommandTrail:
    """The last few remote commands and how each went.

    Shared by both logins' clients - GeelyApi below and the Geely EM adapter -
    because the diagnostics download reads it off whichever one an entry
    runs. Only GeelyApi kept one at first, so a Geely EM entry's
    `recent_commands` came back empty after every press (#104).
    """

    COMMAND_TRAIL_SIZE = 25

    # When request_position_refresh last asked the car for its position, on
    # time.monotonic()'s clock.
    _position_asked: float | None = None

    def position_asked_ago(self) -> float | None:
        """How many seconds ago the car was last asked for its position; None:
        not since Home Assistant started."""
        asked = self._position_asked
        return None if asked is None else time.monotonic() - asked

    def _note_text(self, text: Any) -> str:
        """One line of error text, with this car's VIN shortened in it, in
        any case (_shorten_vin)."""
        return _shorten_vin(str(text), getattr(self, "vin", "") or "")[:160]

    def _recorded(self, label: str, detail: Any, send):
        """Run one remote command and keep a note of how it went.

        The faults that cost this integration the most are invisible after the
        fact: a command rejected with "the last request has not yet been
        executed" is not queued, it is lost, and the only trace is a debug line
        the reporter would have had to enable *before* it happened. Nobody does.
        So the last few commands and their outcomes are kept here, and the
        diagnostics download can answer "what did the car accept, in what order,
        and how long apart" on its own.

        Recorded: the label, the parameters, the outcome, the round trip. Not
        the URL - every control path carries the VIN - and not the response
        body, which is large and adds nothing a code does not.

        Exception text is scrubbed rather than trusted. A transport error names
        the URL it failed on ("Max retries exceeded with url:
        /remote-control/vehicle/telematics/<VIN>"), and both redaction passes
        match key names, so a VIN sitting inside a sentence would travel intact
        into a shared diagnostics report.

        Deliberately not applied to `request_position_refresh`: it is fired by
        the poller rather than by anyone, and it would push every real command
        out of a 25-entry trail within an hour. It is a command to the car all
        the same, so a note says when one went out less than five minutes
        earlier: the car may still have been busy with it (#137).
        """
        trail = getattr(self, "command_trail", None)
        if trail is None:
            # Lazily built: instances are also created through __new__ (tests,
            # and any future path that skips the constructor), and a missing
            # attribute must not turn a working command into an exception.
            trail = self.command_trail = collections.deque(
                maxlen=self.COMMAND_TRAIL_SIZE)
        note: dict[str, Any] = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "command": label,
            "detail": redact(detail),
        }
        asked = self._position_asked
        started = time.monotonic()
        if asked is not None and started - asked < 300:
            note["position_asked_s_before"] = round(started - asked, 1)
        try:
            resp = send()
        except GeelyControlError as e:
            note.update(outcome="rejected", code=str(e.code),
                        message=self._note_text(e.message))
            raise
        except GeelyAuthError as e:
            note.update(outcome="session-expired", message=self._note_text(e))
            raise
        except Exception as e:
            note.update(outcome="error",
                        message=self._note_text(f"{type(e).__name__}: {e}"))
            raise
        else:
            note.update(outcome="accepted", code=str(resp.get("code")))
            return resp
        finally:
            note["ms"] = int((time.monotonic() - started) * 1000)
            trail.append(note)


# ---------- API client ----------

class GeelyApi(CommandTrail):
    """Holds the long-lived cidpsso token + per-vehicle cert/key, plus a
    rotating JWT for apis.ecloudeu.com calls."""

    # The session's refresh token (#101), held only where the owner asked for
    # it, and when to renew the JWT it renews (None: expiry minus a minute).
    _renews = False
    _rt: str | None = None
    _jwt_renew_at: int | None = None
    # Renewals that failed in a row, login codes spent, and whether the server
    # has refused the session (1402) with none started since.
    _odd_in_a_row = 0
    _login_codes = 0
    _ended = False
    # Told of each renewed session, on the thread that renewed it: the JWT, its
    # refresh token and the user id it was issued to; three empty strings where
    # the gateway gave no refresh token, so that a kept session is cleared.
    on_renewed: Callable[[tuple[str, str, str]], None] | None = None

    def __init__(
        self,
        *,
        app_id: str,
        app_secret: str,
        user_id: str,
        vin: str,
        cidpsso_token: str,
        client_id: str,
        vehicle_series: str,
        vehicle_model: str,
        device_id: str,
        cert_path: str,
        key_path: str,
        control_host: str = "apis.ecloudeu.com",
        email: str | None = None,
        mint_host: str | None = None,
        renews: bool = False,
        access_token: str | None = None,
        refresh_token: str | None = None,
        session_user_id: str | None = None,
        session_trail: dict | None = None,
    ) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self.user_id = user_id
        self.vin = vin
        self.cidpsso_token = cidpsso_token
        self.client_id = client_id
        self.vehicle_series = vehicle_series
        self.vehicle_model = vehicle_model
        self.device_id = device_id
        self.cert_path = cert_path
        self.key_path = key_path
        # Regional control endpoint; see const.REGIONS.
        self.control_host = control_host
        # The host that mints the login code this backend exchanges, for an area
        # that names its own (const.LOCAL_KEY_REGIONS); None keeps the choice
        # refresh_jwt makes from the control host.
        self.mint_host = mint_host
        # Login email: the APAC session exchange authenticates with it as
        # receiverId in the request body (the EU exchange does not).
        self.email = email
        # Server-key pin store lives next to the mTLS material for this VIN.
        self.pin_path = os.path.join(os.path.dirname(cert_path), "server_pins.json") \
            if cert_path else None
        # JWT cache. Guarded by _jwt_lock: every public method runs in a Home
        # Assistant executor thread, so refreshes can overlap (see _ensure_jwt).
        self._jwt: str | None = None
        self._jwt_uid: str | None = None
        self._jwt_exp: int = 0   # unix ms
        self._jwt_lock = threading.Lock()
        # Whether to renew the session with its refresh token, a beta feature.
        # Without it none is kept, and each renewal takes a login code.
        self._renews = renews
        # The session a restart kept. Its expiry is unknown, so the first call
        # renews it.
        if renews and access_token and refresh_token:
            self._jwt = access_token
            self._rt = refresh_token
            self._jwt_uid = session_user_id or None
        # What became of the session: counts, times and codes for the
        # diagnostics report, none of its values, and since when the PUT gets
        # odd answers or none. The caller's to keep (const.SESSION_TRAILS):
        # counted by each new client, those two whiles would never end.
        self.session_trail: dict[str, Any] = (
            session_trail if session_trail is not None else {})
        self.session_trail["began_with_a_kept_session"] = bool(self._rt)

    # ---- what error text leaves out ----

    def hidden(self) -> tuple:
        """What error text built from a gateway's answer leaves out
        (hide_values): the session token and its refresh token, the
        long-lived cidpsso token, the user id - the account's and the one the
        session was issued to - the e-mail address, the app id its signed
        calls send, which for an area signed with local keys is the owner's
        own (#105), and the device id every call to the control host sends as
        X-DEVICE-IDENTIFIER: derived from the user id and the VIN, it stays
        the same while this account holds the car. The VIN is shortened
        instead, to its last four
        characters, as the command trail shows it (_shorten_vin). A user id
        shorter than six characters is left, as everywhere hide_values runs:
        that short, it cannot be told from a code or a count. Read with
        getattr, as the trail reads the VIN: a client built without the
        constructor must not turn a working command into an exception."""
        return tuple(getattr(self, name, None) for name in
                     ("_jwt", "_rt", "cidpsso_token", "user_id", "_jwt_uid", "email",
                      "app_id", "device_id"))

    def _said(self, j: dict, *sent: Any) -> str:
        """An answer as error text: redact() by key, then hide_values() by
        value for hidden() and anything else the request sent - the one-time
        code of a session exchange, the token a refused call carried - and
        the VIN shortened to its last four characters."""
        return _shorten_vin(hide_values(str(redact(j)), self.hidden() + sent),
                            getattr(self, "vin", "") or "")

    def without_secrets(self, text: Any) -> str:
        """`text` with what hidden() names masked and the VIN shortened, for a
        caller that words an error of its own around one from this client -
        the coordinator's warning, UpdateFailed, an action's error. An error
        raised outside the client (a socket's, a parser's) was never scrubbed
        where it was raised, and a gateway's answer the client hands back as
        data was not either."""
        return cut_short(_shorten_vin(hide_values(str(text), self.hidden()),
                                      getattr(self, "vin", "") or ""))

    def _note_text(self, text: Any) -> str:
        """The trail's own scrub (CommandTrail), after taking out what
        hidden() names - before the trail cuts the line short, since a cut
        through a value leaves a prefix no replace can match. Text that did
        not come from an answer - a socket's, a parser's - passes this way
        too."""
        return super()._note_text(hide_values(str(text), self.hidden()))

    # ---- low-level helpers ----

    def _sign_headers(self, method: str, url: str, body: bytes) -> dict:
        p = urlparse(url)
        nonce = _make_nonce()
        ts_ms = int(time.time() * 1000)
        accept = "application/json;responseformat=3"
        ss = _build_sign_string(
            method=method, path=p.path, query=p.query, accept=accept,
            nonce=nonce, sig_version="1.0", timestamp_ms=ts_ms, body=body,
        )
        sig = base64.b64encode(
            hmac.new(self.app_secret.encode(), ss.encode(), hashlib.sha1).digest()
        ).decode()
        return {
            "X-APP-ID": self.app_id,
            "Accept": accept,
            "X-AGENT-TYPE": "android",
            "X-DEVICE-TYPE": "mobile",
            "X-OPERATOR-CODE": "geely",
            "X-DEVICE-IDENTIFIER": self.device_id,
            "X-ENV-TYPE": "production",
            "X-VERSION": "geelyNew",
            "X-TIMEZONE": "UTC",
            "Accept-Language": "en_US",
            "Content-Type": "application/json; charset=utf-8",
            "X-api-signature-version": "1.0",
            "X-api-signature-nonce": nonce,
            "X-timestamp": str(ts_ms),
            "X-signature": sig,
            "user-agent": "okhttp/4.11.0",
        }

    def _mtls_send(self, host: str, method: str, path: str, body: bytes,
                   extra_headers: dict | None = None) -> tuple[int, bytes]:
        _no_crlf(path, "request path")
        _no_crlf(host, "host")
        headers = self._sign_headers(method, f"https://{host}{path}", body)
        headers["Host"] = host
        headers["connection"] = "close"
        headers["content-length"] = str(len(body))
        if extra_headers:
            headers.update(extra_headers)
        # The JWT and the vehicle series/model headers come from server JSON, so
        # they get the same CR/LF check _raw_https applies - a newline in one of
        # them would otherwise terminate the header block and smuggle a second
        # request onto the socket. Checked after the update() so the merged-in
        # values are covered too.
        for _hk, _hv in headers.items():
            _no_crlf(str(_hk), "header name")
            _no_crlf(str(_hv), "header value")
        head_lines = [f"{method} {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in headers.items()]
        req_bytes = ("\r\n".join(head_lines) + "\r\n\r\n").encode() + body

        ssock = _secure_tls_connect(
            host, 443, pin_path=self.pin_path,
            client_cert=self.cert_path, client_key=self.key_path, timeout=30,
        )
        try:
            ssock.send(req_bytes)
            data = _read_to_close(ssock)
        finally:
            ssock.close()
        head_part, _, body_part = data.partition(b'\r\n\r\n')
        head_str = head_part.decode('utf-8', errors='replace')
        status_line = head_str.split('\r\n', 1)[0]
        try:
            status = int(status_line.split(' ')[1])
        except Exception:
            status = 0
        if 'chunked' in head_str.lower():
            body_part = _parse_chunked(body_part)
        return status, body_part

    # ---- high-level operations ----

    def _get_access_code(self, host: str = "m-lcmsam-eu.geely.com") -> str:
        """1-time accessCode from cidpsso (used to fetch apis JWT).

        The code must be minted by the SAME regional backend that will later
        exchange it: the APAC session service only recognises codes issued by
        m-lcmsam-kr.geely.com (EU-minted codes make it crash with 8500).
        """
        body = json.dumps({"state": str(uuid.uuid4())}).encode()
        resp_bytes = _raw_https(
            host, "POST",
            "/cidpsso/oauth2/v1/getCode",
            {
                "token": self.cidpsso_token,
                "user-agent": "okhttp/4.11.0",
                "content-type": "application/json; charset=utf-8",
            },
            body, pin_path=self.pin_path, timeout=15,
        )
        j = json.loads(resp_bytes)
        if _is_auth_failure(j):
            raise GeelyAuthError(f"cidpsso token rejected: {self._said(j)}")
        if j.get("code") != 10000000:
            raise RuntimeError(f"getCode failed: {self._said(j)}")
        return j["data"]["accessCode"]

    # ---- APAC session exchange (api.ecloudkr.com, NO mTLS) ----
    #
    # The EU flow exchanges the accessCode on the mTLS control host
    # (apis.ecloudeu.com /auth/account/session/secure). The APAC backend
    # instead runs the exchange on the PUBLIC host api.ecloudkr.com at
    # /auth-center/account/session with a receiverId body field, a
    # charset=utf-8 Accept, and UPPERCASE X-SIGNATURE/X-TIMESTAMP headers
    # (the lowercase variants are rejected with 1445 by the APAC gateway).
    # Verified end-to-end 2026-08-03: getCode via m-lcmsam-kr -> JWT
    # (HS256, uid, appId=GEELYE245) -> vehicle_status via mTLS = code 1000.

    def _apac_session_exchange(self) -> dict:
        """Exchange a KR-minted accessCode for the apis.ecloudkr.com JWT."""
        if not self.email:
            raise GeelyAuthError(
                "APAC session exchange needs the login email (receiverId) "
                "but the config entry has none - re-add the integration."
            )
        ac = self._get_access_code(host="m-lcmsam-kr.geely.com")
        body = json.dumps({
            "identityType": "geelyos",
            "authCode": ac,
            "receiverId": self.email,
        }, separators=(",", ":")).encode()

        host = "api.ecloudkr.com"
        path = "/auth-center/account/session"
        nonce = _make_nonce()
        ts_ms = int(time.time() * 1000)
        # Sign string uses the charset=utf-8 Accept; headers are UPPERCASE.
        ss = _build_sign_string(
            method="POST", path=path, query="",
            accept="application/json; charset=utf-8",
            nonce=nonce, sig_version="1.0", timestamp_ms=ts_ms, body=body,
        )
        sig = base64.b64encode(
            hmac.new(self.app_secret.encode(), ss.encode(), hashlib.sha1).digest()
        ).decode()
        headers = {
            "Accept": "application/json; charset=utf-8",
            "X-APP-ID": self.app_id,
            "X-CLIENT-TYPE": "2",
            "X-ENV-TYPE": "production",
            "X-OPERATOR-CODE": "GEELY",
            "X-VIN-ID": self.vin,
            "urlname": "user-api",
            "Authorization": self.cidpsso_token,
            "Content-Type": "application/json; charset=utf-8",
            "X-api-signature-version": "1.0",
            "X-api-signature-nonce": nonce,
            "X-TIMESTAMP": str(ts_ms),
            "X-SIGNATURE": sig,
            "user-agent": "okhttp/4.11.0",
        }
        resp_bytes = _raw_https(host, "POST", path, headers, body,
                                pin_path=self.pin_path, timeout=15)
        j = json.loads(resp_bytes)
        # APAC success envelope: {"resultCode": "0", "resultMessage":
        # "Success", "accessToken": ..., "userId": ..., "expiresIn": 7200}
        code = j.get("resultCode")
        if str(code) == "0":
            return j
        # Split auth failure from server failure, as the EU branch does.
        # GeelyAuthError is not retried and becomes ConfigEntryAuthFailed, which
        # costs the user a captcha and a fresh email code - far too harsh for
        # the transient failures this endpoint actually returns (8500 server
        # internal exception, 1445 signature rejected). The cidpsso token has
        # already been validated by _get_access_code above, so a failure here
        # is the session service's problem, not a dead credential. RuntimeError
        # surfaces as UpdateFailed instead: retried, last snapshot kept.
        if _is_auth_failure({"code": code}):
            raise GeelyAuthError(f"APAC session exchange rejected our auth: {self._said(j, ac)}")
        raise RuntimeError(f"APAC session exchange failed: {self._said(j, ac)}")

    def refresh_jwt(self) -> dict:
        """Renew the apis JWT: with the session's refresh token while one is
        held (EU/NA, PUT session/secure, #101), else by exchanging a cidpsso
        accessCode, which starts a session or replaces a refused refresh token.

        APAC uses a different exchange (public host, receiverId body); see
        _apac_session_exchange.
        """
        if self.control_host == "apis.ecloudkr.com":
            d = self._apac_session_exchange()
            self._jwt = d["accessToken"]
            self._jwt_uid = d.get("userId") or self.user_id
            self._jwt_exp = int(time.time()) + _lifetime(d.get("expiresIn"), 7200)
            return d
        # A held refresh token renews without spending the cidpsso token; the
        # login code exchange below is the fallback when the gateway refuses,
        # and once the JWT's time is over also when it gives no answer to go
        # by. On one car a PUT nine minutes late got none, and the refresh
        # token was refused from then on.
        lost: Exception | None = None
        if self._rt and self._jwt:
            try:
                d = self._renew_with_refresh_token()
            except (OSError, RuntimeError) as e:
                if self._jwt_live():
                    raise
                d, lost = None, e
            if d is not None:
                return d
        try:
            return self._exchange_login_code()
        except GeelyAuthError:
            # The login token is dead, and the refresh token was not refused:
            # it may well renew the session once the server is itself again.
            if lost is not None and self._may_yet_renew(lost):
                raise lost from None
            self._drop_refresh_token()
            raise

    def _exchange_login_code(self) -> dict:
        """Start a session with a one-time code from the account's login."""
        # The code must be minted by the SAME regional backend that will
        # exchange it - the rule the APAC path already documents. A Brazilian
        # account resolved to NA proved the EU-minted default fails the
        # apis.ecloudus.com exchange with 8500 (#9); the NA gateway wants its
        # code from the US cidpsso host.
        mint_host = self.mint_host or (
            "m-lcmsam-us.geely.com"
            if "ecloudus" in (self.control_host or "")
            else "m-lcmsam-eu.geely.com")
        ac = self._get_access_code(host=mint_host)
        body = json.dumps({"authCode": ac}).encode()
        status, resp = self._mtls_send(
            self.control_host, "POST",
            "/auth/account/session/secure?identity_type=geelyos",
            body,
        )
        j = json.loads(resp)
        if _is_auth_failure(j):
            raise GeelyAuthError(f"session/secure rejected our auth: {self._said(j, ac)}")
        if j.get("code") not in (1000, "1000"):
            # Still retryable, never GeelyAuthError: 8500 also shows up as a
            # plain transient fault on healthy EU accounts, and escalating it
            # to re-auth would cost a captcha and an email code each time.
            # But when it repeats on every attempt from the very first setup,
            # the known cause is regional (#9): the login code was minted by
            # a backend this integration has no credentials for - South
            # America / LATAM being the reported case - and this host will
            # refuse it forever. Say so, because the raw 8500 text is
            # unreadable garbage.
            hint = (
                " (if this happens on every setup attempt, the account may "
                "live on an unsupported regional backend such as South "
                "America - see issue #9)"
            ) if j.get("code") in (8500, "8500") else ""
            raise RuntimeError(f"session/secure failed{hint}: {self._said(j, ac)}")
        d = j["data"]
        self._jwt = d["accessToken"]
        self._jwt_uid = d["userId"]
        rt = d.get("refreshToken")
        self._rt = rt if self._renews and isinstance(rt, str) and rt else None
        self._set_jwt_lifetime(d)
        self._publish_pair()
        self._login_codes += 1
        self._note_session("login_codes")
        return d

    def _note_session(self, what: str, **answer: Any) -> None:
        """Count one more of `what` in the trail, with its time and, for an
        answer, its code and HTTP status: numbers, and nothing else a server
        may put there."""
        row = self.session_trail.setdefault(what, {"times": 0})
        row["times"] += 1
        row["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        for name, said in answer.items():
            row[name] = str(said) if re.fullmatch(r"\d{1,8}", str(said)) else "not a number"

    def _may_yet_renew(self, lost: Exception) -> bool:
        """Whether a PUT that failed like this says nothing yet of the refresh
        token: an odd answer not for a while, and no answer not for hours."""
        now, trail = int(time.time()), self.session_trail
        if isinstance(lost, OSError):
            return now < trail.setdefault("no_answer_since", now) + _NO_ANSWER_GRACE
        return now < trail.get("odd_answers_since", 0) + _ODD_ANSWERS_GRACE

    def _set_jwt_lifetime(self, d: dict) -> None:
        """Record the session's expiry; with a refresh token, renew at half of
        it, so a lost answer or a late tick still has time before expiry."""
        life = _lifetime(d.get("expiresIn"), 7200)
        now = int(time.time())
        self._jwt_exp = now + life
        self._jwt_renew_at = now + life // 2 if self._rt else None
        self._odd_in_a_row = 0
        self._ended = False
        for since in ("odd_answers_since", "no_answer_since"):
            self.session_trail.pop(since, None)

    def _retry_renewal_later(self) -> None:
        """After a failed early renewal, wait before the next PUT rather than
        sending one ahead of every call, longer each time, but never past
        expiry: a gateway that does not know the PUT is asked a few times in
        each session and not at every turn."""
        self._odd_in_a_row += 1
        if self._jwt_renew_at is not None:
            wait = _RENEW_RETRY * 2 ** min(self._odd_in_a_row - 1, 6)
            self._jwt_renew_at = min(int(time.time()) + wait, self._jwt_exp - 60)

    def _renew_due(self) -> bool:
        if not self._jwt:
            return True
        due = self._jwt_renew_at
        return time.time() > (self._jwt_exp - 60 if due is None else due)

    def _jwt_live(self) -> bool:
        return bool(self._jwt) and time.time() <= self._jwt_exp - 60

    def _drop_refresh_token(self) -> None:
        """Forget a refused refresh token; renewal returns to expiry."""
        self._rt = None
        self._jwt_renew_at = None

    def _renew_with_refresh_token(self) -> dict | None:
        """Renew the JWT with PUT session/secure, as the app does (#101).

        A PUT while the session lives answers with the same JWT: on one car a
        session renewed so every hour was still good after 19 days. None when
        the gateway refuses (1402, 1403, 1404, 1408, or no token in a
        success): refresh_jwt then exchanges a login code. Any other answer is
        a RuntimeError and none at all an OSError: neither says that the
        refresh token is dead, and what follows is the caller's to decide."""
        sent = (self._jwt, self._rt)
        # For the trail: a PUT on a session that lives, on one the server has
        # ended, on one a start took from the entry, or past the two hours.
        when = ("" if self._jwt_live() else "_after_1402" if self._ended
                else "_past_its_time" if self._jwt_exp else "_at_the_start")
        body = json.dumps({"refreshToken": self._rt}).encode()
        try:
            status, resp = self._mtls_send(
                self.control_host, "PUT", "/auth/account/session/secure", body,
                extra_headers=self._jwt_headers(self._jwt),
            )
        except OSError:
            self._retry_renewal_later()
            self._note_session("unanswered" + when)
            raise
        try:
            j = json.loads(resp)
        except ValueError:
            j = None
        j = j if isinstance(j, dict) else {"answer": j}
        d = j.get("data")
        token = d.get("accessToken") if isinstance(d, dict) else None
        code = j.get("code")
        if code in (1000, "1000") and isinstance(token, str) and token:
            self._jwt = token
            rt = d.get("refreshToken")
            if isinstance(rt, str) and rt:
                self._rt = rt
            # Seen only in the code exchange's answer so far; take it if sent.
            uid = d.get("userId")
            if isinstance(uid, str) and uid:
                self._jwt_uid = uid
            self._set_jwt_lifetime(d)
            self._publish_pair()
            self._note_session("renewed" + when)
            _LOGGER.debug("JWT renewed with the session refresh token "
                          "(expiresIn=%s)", _lifetime(d.get("expiresIn"), 7200))
            return d
        refused = (code in _REFRESH_REFUSED_CODES or code in (1000, "1000")
                   or _is_auth_failure(j))
        if not refused:
            self.session_trail.setdefault("odd_answers_since", int(time.time()))
            self._retry_renewal_later()
            self._note_session("odd_answers" + when, code=code, http=status)
            raise RuntimeError(
                f"session refresh failed: {self._said(j, *sent)}")
        self._note_session("refused" + when, code=code, http=status)
        _LOGGER.info("session refresh token refused; a login code exchange "
                     "replaces it: %s", cut_short(self._said(j, *sent)))
        self._drop_refresh_token()
        return None

    def _publish_pair(self) -> None:
        if self.on_renewed is not None:
            self.on_renewed((self._jwt, self._rt, self._jwt_uid or "")
                            if self._rt else ("", "", ""))

    def holds_refresh_token(self) -> bool:
        """Whether the session renews with a refresh token: any backend whose
        exchange returned one, which APAC's never does."""
        return bool(self._rt) and self.control_host != "apis.ecloudkr.com"

    def session_keepalive_applies(self) -> bool:
        """Whether one may come to be held: where the owner asked for that, on
        every backend but APAC's, whose exchange returns none. Each keepalive
        tick still needs one held."""
        return self._renews and self.control_host != "apis.ecloudkr.com"

    def keep_session_alive(self) -> None:
        """Renew a due JWT with the refresh token's PUT and nothing else, so a
        poll interval past half the grant (Super Eco's) finds it alive.
        Never the login code exchange: a new session signs the phone app out.
        A refusal drops the token; the next poll or command exchanges a code."""
        if not self.holds_refresh_token():
            return
        with self._jwt_lock:
            if not (self.holds_refresh_token() and self._jwt
                    and self._renew_due()):
                return
            try:
                self._renew_with_refresh_token()
            except (OSError, ValueError, RuntimeError) as e:
                # The JWT is untouched; a poll or the next tick tries again.
                _LOGGER.debug("session keepalive renewal failed: %s",
                              self.without_secrets(e))

    def _ensure_jwt(self) -> str:
        """Return a live JWT, refreshing it at most once across all threads.

        Home Assistant runs every call here in an executor thread, so a
        coordinator poll and a user pressing unlock can arrive together. Without
        the lock both see a stale token and both run the full refresh: two
        access codes burned, two sessions opened - and Geely allows one session
        per account, so each one signs the owner's phone app out. Whichever
        refresh finishes second also overwrites _jwt with a token the server has
        already replaced.

        Double-checked: the fast path stays lock-free once a valid token is
        cached, and the second thread re-tests expiry inside the lock so it
        reuses what the first one just fetched. While the JWT still has time
        left nobody waits for the lock: a press does not hang behind a renewal
        that gets no answer.
        """
        if not self._renew_due():
            return self._jwt
        live = self._jwt if self._jwt_live() else None
        if live and self._jwt_lock.locked():
            return live
        with self._jwt_lock:
            if self._renew_due():
                try:
                    self.refresh_jwt()
                except (OSError, ValueError, RuntimeError) as e:
                    # An early renewal that failed in transit leaves the live
                    # JWT usable; the next call tries again.
                    if not self._jwt_live():
                        raise
                    _LOGGER.debug("early JWT renewal failed, keeping the live "
                                  "token: %s", self.without_secrets(e))
            if not self._jwt:
                # refresh_jwt returned without setting a token; better to fail
                # here than to format None into an Authorization header.
                raise GeelyAuthError("JWT refresh produced no token")
            return self._jwt

    def _headers_with_jwt(self) -> dict:
        return self._jwt_headers(self._ensure_jwt())

    def _jwt_headers(self, token: str) -> dict:
        return {
            "Authorization": token,
            "X-CLIENT-ID": self.client_id,
            "X-VEHICLE-SERIES": self.vehicle_series,
            "X-VEHICLE-MODEL": self.vehicle_model,
            "X-Vehicle-IDENTIFIER": self.vin,
        }

    # ---- READ ----

    def _authed_apis_call(self, method: str, path: str, body: bytes) -> dict:
        """Call apis.ecloudeu.com with JWT. On code 1402 (JWT invalidated -
        most commonly because another client like the iOS app just logged
        in), renew the session and send again: with the refresh token's PUT
        where one is held, and with a login code if that did not do. So at
        most two renewals and three sends. Only escalates to GeelyAuthError
        when the cidpsso token itself has been revoked."""
        # Every token this call carries, for a refusal that repeats one.
        sent: list[str] = []

        def send() -> dict:
            # A command goes out with the JWT it finds while that is good: the
            # polls after it renew, and it does not wait for one that hangs.
            jwt = self._jwt
            headers = (self._jwt_headers(jwt) if jwt and method != "GET" and self._jwt_live()
                       else self._headers_with_jwt())
            sent.append(headers["Authorization"])
            _, resp = self._mtls_send(
                self.control_host, method, path, body, extra_headers=headers,
            )
            return json.loads(resp)

        j = send()
        # A refresh token's PUT may hand the same JWT back: whether that revives
        # the session is the next answer's to say, and a login code is spent
        # when it does not.
        for by_code in (False, True):
            if j.get("code") not in {1402, "1402"}:
                break
            _LOGGER.info("JWT invalidated mid-call (likely another client "
                         "logged in); renewing the session and sending again")
            # Under the same lock as _ensure_jwt, and only while the cached
            # token is still the one this call was refused with. A poll and a
            # command that met the same 1402 each refreshed: the second
            # session killed the first, the caller retrying with the first
            # token met 1402 again, and that reads as a dead login - a
            # re-authentication on good credentials. A GeelyAuthError from the
            # refresh still means the cidpsso token is dead too.
            by_put = False
            with self._jwt_lock:
                renewable = self.holds_refresh_token()
                if self._jwt == sent[-1]:
                    self._note_session("ended_by_1402")
                    self._ended = True
                    if by_code:
                        _LOGGER.info("session refresh did not bring the "
                                     "session back; exchanging a login code")
                        self._drop_refresh_token()
                    if not self._rt:
                        self._jwt = None
                    # The refresh token's PUT has to carry the refused JWT.
                    self._jwt_exp = 0
                    codes = self._login_codes
                    self.refresh_jwt()
                    by_code = by_code or self._login_codes > codes
                    by_put = not by_code and self.holds_refresh_token()
            j = send()
            if by_put and j.get("code") not in {1402, "1402"}:
                self._note_session("alive_again_after_1402")
            if by_code or not renewable:
                break
        if _is_auth_failure(j):
            # mask_path takes out VIN-shaped segments only; the status read's
            # query carries the user id, which can be any length. The answer
            # is the gateway's, so a VIN it names is shortened as well.
            where = mask_path(_USER_ID_IN_QUERY.sub(r"\1***", path))
            raise GeelyAuthError(f"{method} {where} auth-rejected: {self._said(j, *sent)}")
        return j

    def vehicle_status(self) -> dict:
        """GET full vehicle status with the same query the Geely app uses on
        map-view open: `?userId=&latest=&target=`. The empty `latest=` and
        `target=` flags signal the cloud to return the most recently uploaded
        snapshot (incl. fresh GPS if the car just pushed it). Without those
        flags the gateway serves an older cached snapshot for the position
        field. AVD-Frida confirmed (2026-05-03)."""
        path = (f"/remote-control/vehicle/status/{self.vin}"
                f"?userId={self.user_id}&latest=&target=")
        return self._authed_apis_call("GET", path, b"")

    def request_position_refresh(self) -> dict:
        """Fire PAI/operation:4/pai:1 - the Geely app fires this every time the
        map view opens to wake the car and request a fresh GPS upload. After
        the cloud ACKs (code=1000), wait a few seconds then re-fetch
        vehicle_status with `?...&latest=&target=` to read the new position.
        AVD-Frida confirmed (2026-05-03)."""
        self._position_asked = time.monotonic()
        body = {
            "command": "start",
            "creator": "tc",
            "latest": True,
            "serviceId": "PAI",
            "serviceParameters": [
                {"key": "operation", "value": "4"},
                {"key": "pai", "value": "1"},
            ],
            "timestamp": str(int(time.time() * 1000)),
            "userId": str(self.user_id),
        }
        path = f"/remote-control/vehicle/telematics/{self.vin}"
        return self._authed_apis_call("PUT", path, json.dumps(body).encode())

    def vehicle_status_state(self) -> dict:
        path = f"/remote-control/vehicle/status/state/{self.vin}"
        return self._authed_apis_call("GET", path, b"")

    def charge_server_get(self, biz_type: str, polled: bool = True) -> dict:
        """GET /charge-server/ecarx_charge_set/{VIN}?bizType=N. (`polled` is
        for the Geely EM adapter's.)

        Reads schedules for charge-server features:
          - bizType=4 → the app's Scheduled trip (departure, Cabin Comfort, `bw`, #4)
          - bizType=6 → Scheduled Charging (rbcStartTime/rbcEndTime/rbcTarget/bcCycleActive)
          - bizType=2 → an E2's Scheduled Charging (timerId/scheduleList, #72)
          - bizType=7 → Rapid (write-only; GET returns nothing useful)
        Returns the full response dict ({"code":"1000","data":{...}}).
        """
        path = f"/charge-server/ecarx_charge_set/{self.vin}?bizType={biz_type}"
        return self._authed_apis_call("GET", path, b"")

    def charge_soc_get(self, setting: str) -> dict:
        """GET /remote-control/vehicle/status/soc/{VIN}?setting=charging|discharging.

        The app's own read of the charge limit and the discharge (V2L) floor:
        its getChargeSOC, SocType CHARGE "charging" and DISCHARGE
        "discharging" (#107). An EU EX5 answered `{"soc": "1000", "socTime":
        <epoch ms>}` and `"soc": "200"`; as tenths of a percent they would be
        a 100 % limit and a 20 % floor, a reading no change of the limit has
        confirmed yet. Only the diagnostics report asks it.
        """
        path = f"/remote-control/vehicle/status/soc/{self.vin}?setting={setting}"
        return self._authed_apis_call("GET", path, b"")

    def scheduled_charging_set(self, *, command: str, start_time: str,
                                end_time: str, rbc_target: str = "2",
                                rbc: str = "2", charge_model: str = "0") -> dict:
        """Set scheduled charging. command="start" enables, "stop" disables.

        Body shape for bizType=6 (charge-server). The charge-model write key
        is `chargeModel` - NOT `rbcModel`. `rbcModel` is only the read-only
        echo the GET returns; sending it as the write key puts the server in
        a branch that rejects a populated window with
        `illegal request parameter: rbcStartTime must be empty`. With
        `chargeModel` present, `rbcStartTime`/`rbcEndTime` are the *writable*
        schedule window and must be populated (sending them empty then fails
        with `rbcEndTime is missing`). The same body shape serves both
        start (enable + arm at the window) and stop (disable); `command`
        selects the forwarded operation (1/0). Verified live 2026-05-31:
        start -> op=1 + forwarded rbc.startTime, stop -> op=0.
        """
        body = {
            "bizType": "6",
            "command": command,
            "chargeModel": charge_model,
            "endTime": "",
            "pin": self.vin,
            "rbc": rbc,
            "rbcEndTime": end_time,
            "rbcStartTime": start_time,
            "rbcTarget": rbc_target,
            "scheduledTime": "",
            "sessionId": "",
            "vin": self.vin,
        }
        body_bytes = json.dumps(body, separators=(",", ":")).encode()
        path = f"/charge-server/ecarx_charge_set/{self.vin}"
        # The body carries `pin` and `vin`; only the schedule is worth a note.
        return self._recorded(
            f"scheduled_charging {command}",
            {"start": start_time, "end": end_time, "target": rbc_target,
             "chargeModel": charge_model},
            lambda: _check_control_resp(
                self._authed_apis_call("POST", path, body_bytes), self.vin,
                self.hidden()))

    def scheduled_charging_set_slot_2(self, *, command: str, start_time: str,
                                      end_time: str,
                                      day: str = "1,2,3,4,5,6,7") -> dict:
        """Scheduled charging on a car that keeps it in slot 2 (an E2, #72).

        The E2's own app sends this body, captured both ways: `command`
        start or stop, `timerId` "2" in both, and the window as a start
        time and its length (`duration`, HH:MM) rather than a start and an
        end. The car reads it back with an `endtime` as well. Its on/off
        shows in the status block's `chargeSts` ("1"/"0"), which followed
        every start and stop sent from here; the slot's `timerId` went to
        "1" only for the app's own toggle (helpers.slot_2_is_on).
        """
        body = {
            "bizType": "2",
            "command": command,
            "pin": "",
            "scheduleList": [{
                "day": day,
                "duration": window_length(start_time, end_time),
                "startTime": start_time,
                "timerActivation": "1",
            }],
            "sessionId": "",
            "timerId": "2",
            "timestamp": str(int(time.time() * 1000)),
            "vin": self.vin,
        }
        body_bytes = json.dumps(body, separators=(",", ":")).encode()
        path = f"/charge-server/ecarx_charge_set/{self.vin}"
        return self._recorded(
            f"scheduled_charging {command}",
            {"start": start_time, "end": end_time, "slot": "2"},
            lambda: _check_control_resp(
                self._authed_apis_call("POST", path, body_bytes), self.vin,
                self.hidden()))

    def scheduled_trip_set(self, *, command: str, scheduled_time_ms: str,
                           ac: str = "true", bw: str = "1", bwl: str = "1") -> dict:
        """Arm or disarm the app's "Scheduled trip" (charge-server bizType 4).

        The body is the official app's own, captured on a real EX5 (#4, 13
        August) in both directions - the master toggle that the app shows as
        *Scheduled trip*, with *Cabin Comfort* (`ac`) and *Battery Temperature
        Maintenance* (`bw`, level `bwl`) as its contents and `scheduledTime`
        the departure in epoch milliseconds. The two captures differ in
        `command` alone: `stop` keeps the schedule's contents and disarms it.
        `bizType` is the integer 4 here, where the sibling bodies carry
        strings - copied from the capture rather than tidied.

        Not a switch, deliberately. Arming sends the departure back, so the
        caller must have *read* the current slot first and send that value,
        never one it invented - a control that silently moved somebody's
        07:00 would be worse than no control. `set_scheduled_trip` in
        __init__ does exactly that read, and refuses without one.
        """
        body = {
            "vet": "",
            "ac": ac,
            "bwl": bwl,
            "scheduledTime": str(scheduled_time_ms),
            "timerId": "",
            "bizType": 4,
            "bw": bw,
            "vst": "",
            "scheduleList": [],
            "timestamp": str(int(time.time() * 1000)),
            "command": command,
        }
        body_bytes = json.dumps(body, separators=(",", ":")).encode()
        path = f"/charge-server/ecarx_charge_set/{self.vin}"
        return self._recorded(
            f"scheduled_trip {command}",
            {"scheduledTime": str(scheduled_time_ms), "ac": ac, "bw": bw, "bwl": bwl},
            lambda: _check_control_resp(
                self._authed_apis_call("POST", path, body_bytes), self.vin,
                self.hidden()))

    # ---- WRITE (control) ----

    def control(self, service_id: str, parameters: list[dict] | None = None,
                command: str = "start", duration: int = 0, *,
                latest: bool = False) -> dict:
        """Fire a control command via PUT /remote-control/vehicle/telematics/{VIN}.

        `duration` is the value put into operationScheduling.duration. The
        AVD-captured Geely app uses 90 for seat features, 180 for AC,
        6 for G-clean, and 0 for stop commands. Default 0 (legacy behaviour).

        `latest` swaps the scheduling block for the app's other body shape:
        `"latest": true` and no operationScheduling at all. That is the shape
        request_position_refresh sends for PAI, and the one an E2 app was
        captured sending for its frunk (`rlu`, #72) - the only command seen so
        far that does not carry a scheduling block.
        """
        body_dict = {
            "command": command,
            "creator": "tc",
            "serviceId": service_id,
            "serviceParameters": parameters or [],
            "timestamp": str(int(time.time() * 1000)),
            "userId": self._jwt_uid or self.user_id,
        }
        if latest:
            body_dict["latest"] = True
        else:
            body_dict["operationScheduling"] = {
                "duration": duration, "interval": 0, "occurs": 1, "recurrentOperation": False,
            }
        body = json.dumps(body_dict, separators=(",", ":")).encode()
        path = f"/remote-control/vehicle/telematics/{self.vin}"
        return self._recorded(
            f"{service_id} {command}", parameters or [],
            lambda: _check_control_resp(
                self._authed_apis_call("PUT", path, body), self.vin,
                self.hidden()))

    # ---- Compound rapid warm/cool (different endpoint) ----

    def rapid_climate(self, *, ac: bool, temp: str, heat_seats: list[str] | None,
                      vent_seats: list[str] | None, vlt: bool,
                      duration: str = "180", vlt_duration: str = "60",
                      vlt_pos: str = "12", level: str = "3",
                      sw: bool | None = None,
                      extra: dict[str, str] | None = None) -> dict:
        """Fire compound climate command via POST /charge-server/ecarx_charge_set.

        Captured from the Android app's "rapid warming" / "rapid cooling"
        buttons (bizType=7). Bundles AC + seat heat OR vent + window vent
        in a single shot.

        seats: numeric positions - 11=driver, 19=passenger. Verified on a real
        EX5 (#19): the owner fired exactly this body through the `fire_rapid`
        service and both front seats went to high, which settled a long-running
        suspicion that the encoding was wrong. It is not - when the seats appear
        not to respond, suspect the read-back timing instead, because the seat
        state arrives in `climateStatus` after the request is already accepted.

        `sw` is the steering wheel. The app's own rapid-warming body carries
        `"sw": "true"` (captured on a real car, #4) - the field two rounds of
        probe candidates were guessing at. None omits the key entirely, which
        keeps the body byte-identical to the shape verified on cars without
        the wheel; earlier probe rounds proved the gateway accepts unknown
        extra keys, so sending it can at worst be ignored.

        `level` and `extra` exist for the `fire_rapid` probe service rather than
        the entities. `extra` is applied last and may therefore override a
        computed key: deliberate, and the reason nothing but the probe passes it.
        """
        body: dict = {
            "ac": "true" if ac else "false",
            "bizType": "7",
            "command": "immediately",
            "duration": duration,
            "paa": "0",
            "temp": temp,
            "timestamp": str(int(time.time() * 1000)),
            "vlt": "true" if vlt else "false",
            "vltDuration": vlt_duration,
            "vltPos": vlt_pos,
        }
        if heat_seats:
            body["heat"] = [{"level": level, "pos": p} for p in heat_seats]
        if vent_seats:
            body["ventilation"] = [{"level": level, "pos": p} for p in vent_seats]
        if sw is not None:
            body["sw"] = "true" if sw else "false"
        if extra:
            body.update(extra)
        body_bytes = json.dumps(body, separators=(",", ":")).encode()
        path = f"/charge-server/ecarx_charge_set/{self.vin}"
        return self._recorded(
            "rapid_climate",
            {"temp": temp, "ac": body["ac"], "heat": body.get("heat"),
             "ventilation": body.get("ventilation"), "vlt": body["vlt"],
             "sw": body.get("sw")},
            lambda: _check_control_resp(
                self._authed_apis_call("POST", path, body_bytes), self.vin,
                self.hidden()))

    # ---- Capability discovery ----

    def fetch_capabilities(self) -> list[dict]:
        """Fetch the per-vehicle feature catalog. Returns the data.list array.

        Used at coordinator setup to decide which entities to expose. The
        catalog returns one entry per `functionId` (e.g. `remote_climate_control_2`,
        `combined_climate_control`, `remote_purification`, `temperature_2`,
        plus battery/door/etc. status fields). Each entry has `valueEnable`,
        `paramsJson`, `valueRange`, `valueEnum`. See docs/AVD_CAPTURE_GUIDE.md
        for the full schema. A call that fails raises, so that the setup can
        say why it goes by the last catalogue.
        """
        path = (
            f"/geelyTCAccess/tcservices/capability/{self.vin}"
            "?pageSize=2000&pageIndex=1&vehicleType=0&sortField=&direction="
        )
        j = self._authed_apis_call("GET", path, b"")
        rows = (j.get("data") or {}).get("list") or []
        if not rows and j.get("code") not in _CONTROL_SUCCESS_CODES:
            raise RuntimeError(f"no catalogue: {self._said(j)}")
        return rows


# ---------- Cert provisioning (one-time during config_flow) ----------

def _sign_request_for_api_ecloudeu(app_id: str, app_secret: str,
                                    method: str, url: str, body: bytes) -> dict:
    """Standalone signer for /auth/cert/* on api.ecloudeu.com (no mTLS)."""
    p = urlparse(url)
    nonce = _make_nonce()
    ts_ms = int(time.time() * 1000)
    ss = _build_sign_string(
        method=method, path=p.path, query=p.query, accept="application/json;responseformat=3",
        nonce=nonce, sig_version="1.0", timestamp_ms=ts_ms, body=body,
    )
    sig = base64.b64encode(
        hmac.new(app_secret.encode(), ss.encode(), hashlib.sha1).digest()
    ).decode()
    return {
        "X-APP-ID": app_id,
        "Accept": "application/json;responseformat=3",
        "X-AGENT-TYPE": "android",
        "X-DEVICE-TYPE": "mobile",
        "X-OPERATOR-CODE": "geely",
        "X-ENV-TYPE": "production",
        "X-VERSION": "geelyNew",
        "Content-Type": "application/json; charset=utf-8",
        "X-api-signature-version": "1.0",
        "X-api-signature-nonce": nonce,
        "X-timestamp": str(ts_ms),
        "X-signature": sig,
        "user-agent": "okhttp/4.11.0",
    }


def _region_refusal(cert_host: str, j: dict,
                    hide: Iterable[Any] = ()) -> GeelyRegionError:
    """A region-mismatch code, said in words. It names the server that refused
    and no particular other backend: APAC and North America are signed for
    now, so an account refused here is on one there are no credentials for,
    or on one its vehicle record did not lead to (a record that names only a
    market no backend here matches is signed for EU). On a UAE car set up with
    owner-supplied keys (#105) it is the UAE cert server refusing, and those
    keys are the first thing to check. The server's own words are quoted with
    each of `hide` - what the request sent - masked in them; words that come
    as a structure are first masked by key, as a control refusal's are."""
    words = j.get("hint") or j.get("message")
    if words and not isinstance(words, str):
        words = redact(words)
    said = hide_values(str(words), hide)
    return GeelyRegionError(
        f"Geely's cert server ({cert_host}) rejected this account "
        f"(code {j.get('code')}: {said}). "
        "The car is registered with another regional backend: one this "
        "integration has no app credentials for, or one the vehicle record "
        "did not name."
    )


def provision_user_cert(*, app_id: str, app_secret: str, user_id: str,
                         cidpsso_token: str, cert_out_path: str,
                         key_out_path: str,
                         cert_host: str = "api.ecloudeu.com") -> tuple[str, str]:
    """Generate EC P-256 keypair + CSR, send through /auth/cert/info + /file,
    save signed cert + key. Returns (cert_path, key_path)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.x509.oid import NameOID
    from cryptography import x509

    # Pin store lives alongside the cert we're about to write.
    pin_path = os.path.join(os.path.dirname(cert_out_path), "server_pins.json")
    # What the requests below send that an answer could repeat (hide_values):
    # the app id too, which for an area signed with local keys is the
    # owner's own (#105). The secret only signs; it is never sent.
    sent = (cidpsso_token, user_id, app_id)

    # 1. Generate keypair
    priv = ec.generate_private_key(ec.SECP256R1())
    cn_short = hashlib.sha256(user_id.encode()).hexdigest()[:8]
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([
            x509.NameAttribute(NameOID.COUNTRY_NAME, "CN"),
            x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "ZheJiang"),
            x509.NameAttribute(NameOID.LOCALITY_NAME, "Hangzhou"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ECARX"),
            x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, "CloudDept"),
            x509.NameAttribute(NameOID.COMMON_NAME, cn_short),
        ]))
        .sign(priv, hashes.SHA256())
    )
    csr_pem = csr.public_bytes(serialization.Encoding.PEM).decode()

    # 2. POST /auth/cert/info → checkCode
    body = json.dumps({"checkValue": user_id}, separators=(',', ':')).encode()
    headers = _sign_request_for_api_ecloudeu(
        app_id, app_secret, "POST",
        f"https://{cert_host}/auth/cert/info", body)
    resp_bytes = _raw_https(cert_host, "POST", "/auth/cert/info",
                            headers, body, pin_path=pin_path, timeout=20)
    j = json.loads(resp_bytes)
    if j.get("code") != 1000:
        if str(j.get("code")) in _REGION_MISMATCH_CODES:
            raise _region_refusal(cert_host, j, sent)
        raise RuntimeError(f"cert/info failed: {hide_values(str(redact(j)), sent)}")
    check_code = j["data"]["checkCode"]

    # 3. POST /auth/cert/file → signed cert
    device_for_cert = hashlib.sha256(f"{user_id}_geely_ex5_ha".encode()).hexdigest()
    # Sent with the certificate request, and the same at every setup of the
    # account: an answer that repeats it is masked like the rest.
    sent = (*sent, device_for_cert)
    body = json.dumps({
        "csr": csr_pem,
        "identityType": "geelyos",
        "accessToken": cidpsso_token,
        "deviceId": device_for_cert,
        "checkCode": check_code,
    }, separators=(',', ':')).encode()
    headers = _sign_request_for_api_ecloudeu(
        app_id, app_secret, "POST",
        f"https://{cert_host}/auth/cert/file", body)
    resp_bytes = _raw_https(cert_host, "POST", "/auth/cert/file",
                            headers, body, pin_path=pin_path, timeout=30)
    j = json.loads(resp_bytes)

    # APAC names the same challenge `checkValue` and answers 8200 when it arrives
    # as `checkCode` (#32, reported from an Australian account). Retried under
    # the other name, with a FRESH challenge because it is single-use - the one
    # above has now been spent either way.
    #
    # Written as an additive branch rather than a refactor of the two requests
    # above on purpose: this path cannot be tested against a real APAC backend
    # from here, so the working sequence stays byte-for-byte as it was and only a
    # response that has already failed can reach this code.
    if (str(j.get("code")) == "8200"
            and "checkvalue" in str(j.get("hint") or j.get("message") or "").lower()):
        info_body = json.dumps({"checkValue": user_id}, separators=(',', ':')).encode()
        info_headers = _sign_request_for_api_ecloudeu(
            app_id, app_secret, "POST",
            f"https://{cert_host}/auth/cert/info", info_body)
        info = json.loads(_raw_https(cert_host, "POST", "/auth/cert/info",
                                     info_headers, info_body,
                                     pin_path=pin_path, timeout=20))
        if info.get("code") == 1000:
            body = json.dumps({
                "csr": csr_pem,
                "identityType": "geelyos",
                "accessToken": cidpsso_token,
                "deviceId": device_for_cert,
                "checkValue": info["data"]["checkCode"],
            }, separators=(',', ':')).encode()
            headers = _sign_request_for_api_ecloudeu(
                app_id, app_secret, "POST",
                f"https://{cert_host}/auth/cert/file", body)
            j = json.loads(_raw_https(cert_host, "POST", "/auth/cert/file",
                                      headers, body,
                                      pin_path=pin_path, timeout=30))

    if j.get("code") != 1000:
        # 1501 'geelyos verify error' is the cert server refusing to verify a
        # token that belongs to another backend's GeelyOS. Everything before
        # this point succeeds, so say what it means instead of dumping the
        # response.
        if str(j.get("code")) in _REGION_MISMATCH_CODES:
            raise _region_refusal(cert_host, j, sent)
        raise RuntimeError(f"cert/file failed: {hide_values(str(redact(j)), sent)}")
    cert_pem = j["data"]["cert"]

    # 4. Save to disk with owner-only permissions.
    #    SECURITY: the private key authenticates HA to Geely as this vehicle's
    #    controller. Anyone who can read key.pem + cert.pem can lock/unlock and
    #    drive the climate remotely, so the directory is 0700 and the key is
    #    0600. We open the key via os.open with mode 0600 to avoid a brief
    #    world-readable window between create and chmod.
    key_bytes = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    vin_dir = os.path.dirname(cert_out_path)
    try:
        os.makedirs(vin_dir, mode=0o700, exist_ok=True)
        # makedirs applies `mode` to the leaf only - intermediate directories
        # get the default umask. The intermediate here is .storage/geely_connect,
        # whose entries are named after the VIN, so leaving it 0755 lets any
        # local account list it and read the VIN off the directory name even
        # though the key inside is unreadable. Tighten both.
        for d in (vin_dir, os.path.dirname(vin_dir)):
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
        with open(cert_out_path, "w") as fh:
            fh.write(cert_pem)
        try:
            os.chmod(cert_out_path, 0o600)
        except OSError:
            pass
        key_fd = os.open(key_out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(key_fd, "wb") as fh:
            fh.write(key_bytes)
    except OSError as e:
        # The OS error names the file it could not write, and the file sits in
        # a directory named after the VIN. config_flow quotes this error's
        # words; the original is dropped rather than chained, so no traceback
        # printed anywhere could carry it.
        raise OSError(f"could not store the vehicle certificate: {mask_path(e)}") from None
    try:
        os.chmod(key_out_path, 0o600)
    except OSError:
        pass
    return cert_out_path, key_out_path


# ---------- cidpsso login (for config_flow) ----------

LOGIN_HOST = "https://access-app-global.geely.com"
APP_HOST   = "https://m-lcmsam-eu.geely.com"
# Same host the APAC access code is minted on - see _get_access_code. Used only
# as the vehicle-list fallback for accounts whose EU garage comes back empty.
APAC_APP_HOST = "https://m-lcmsam-kr.geely.com"


def _ios_headers(token: str | None = None, user_id: str | None = None,
                 country_code: str = "GB", *,
                 idfa: str | None = None, idfv: str | None = None) -> dict:
    """Mimic the Geely iOS app's headers verbatim - required for both cidpsso
    and cidpcar gateway calls.

    `idfa` and `idfv` should be passed from the per-install fingerprint so
    HA's session is distinguishable from the user's iPhone/Android session.
    Only used as a fallback when omitted (mostly during initial setup).
    """
    rt = int(time.time() * 1000)
    h = {
        "Content-Type":  "application/json",
        "User-Agent":    "geely/1.9.8 (iPhone; iOS 26.3.1; Scale/3.00)",
        "version":       "1.9.8",
        "devicename":    "Home Assistant",
        "model":         "iPhone",
        "system-flag":   "1",
        "systemversion": "26.3.1",
        "countrycode":   country_code,
        "accept-language": "en-GB",
        "lang":          "en-GB",
        "accept":        "*/*",
        "devicehardwareidfa": (idfa or str(uuid.uuid4()).upper()),
        "devicehardwareidfv": (idfv or str(uuid.uuid4()).upper()),
        "requesttime":   str(rt),
        "requestid":     f"{rt}{secrets.token_hex(6)}",
    }
    if token:
        h["token"] = token
    if user_id:
        h["userid"] = user_id
    return h


def make_install_fingerprint() -> tuple[str, str]:
    """Generate a (idfa, idfv) pair for this HA install. Persist these in
    the ConfigEntry data and pass them to every cidpsso/cidpcar call so the
    server treats HA as a distinct device from the user's phone."""
    return (str(uuid.uuid4()).upper(), str(uuid.uuid4()).upper())


# The most of an answer the login session keeps: 1 MiB, as for the Geely
# EM platform's (zeekr_client._ANSWER_MAX). Each was read whole, however
# long. No answer of the code send, the login or the vehicle lists is
# recorded here; what the sign-in takes from them is a status, a token
# and the cars' records. The two functions below are a copy of
# geetest_solver's, which reads the captcha's answers so: that module
# also runs on its own, as a script, and the vehicle list - read at
# start-up as well, to fill in an older entry's car details - is kept
# from importing it, and with it numpy and Pillow.
_ANSWER_MAX_BYTES = 1 << 20

# How much one read asks urllib3 for. urllib3 1.26 decodes the whole of a
# raw read before it hands any of it over: 1 KiB of gzip opened to
# 1,056,768 bytes at most in the measure here, where 10 KiB opened to
# about 10.5 MB.
_READ_BYTES = 1 << 10

# The codings the login session asks for: gzip alone. requests' default
# asks for gzip and deflate and, beside them, br wherever a brotli package
# is installed, as on Home Assistant's images, and zstd where urllib3 2
# finds a zstd module - Python 3.14's own, for urllib3 2.7.0. Those three
# are the codings urllib3 decodes besides gzip (in 2.7.0, as read here,
# where x-gzip is its gzip; 1.26 has deflate and br alone): an answer in
# any of them is refused before it is read.
_ACCEPT_ENCODING = "gzip"
_CODINGS_REFUSED = ("br", "deflate", "zstd")


def _read_capped(r, cap: int, what: str, host: str) -> bytes:
    """The body of r, a requests Response, keeping at most cap bytes;
    past that, a ValueError naming what was refused, the cap and the
    host, never the URL.

    An answer in more than one content coding - a comma in its
    Content-Encoding as urllib3 reads it, repeated header lines joined -
    is refused as well, before its body is read. urllib3 decodes the
    listed codings one inside another once one of them is a coding it
    decodes, a name it does not know among them as deflate: with urllib3
    1.26, which Home Assistant 2025.6 and older install, 266 bytes of
    gzip within gzip gave 64 MiB in one read, and 254 bytes listed as
    "gzip," as much. A list naming no coding urllib3 decodes, such as
    "identity, identity", requests reads as it came; it is refused here
    all the same.

    So is an answer in br, deflate or zstd (_CODINGS_REFUSED), its
    Content-Encoding matched as urllib3 matches a coding: in lower case,
    whole. The session asks for gzip alone (_ACCEPT_ENCODING). urllib3
    decodes br wherever a brotli package is installed - with no limit
    under urllib3 1.26, nor under 2.7.0 with a Brotli older than 1.2
    (read, not measured) - and urllib3 2 decodes zstd wherever it finds a
    zstd module. Of deflate, urllib3 keeps every byte it reads while none
    of it decodes, to try them again as raw deflate - with 1.26 all at
    once, at its first error (read, not measured) - and what follows the
    end of the stream is kept as well: 8 MiB that decoded to nothing, a
    whole stream of nothing and then zeros, were read whole here, to
    three times their size in memory and in 26 seconds, the time growing
    as the square of the length, with urllib3 1.26.20 and 2.7.0 alike.
    One that urllib3 would hand over as it came, its coding not decoded
    here, is refused all the same.

    Read with urllib3's read(), _READ_BYTES at a time, counted as it is
    decoded: requests' iter_content() goes through urllib3's own chunk
    parser, which (in urllib3 2.7.0, as read here) reads a chunk's size
    line to its end, however long; read() leaves the chunks to
    http.client, which refuses a size line past 64 KiB. What decodes to
    nothing - the framing, a compressed answer's header - is not counted,
    so the cap bounds what is kept, not what is read: a gzip answer that
    decodes to nothing is read to its end or until _ANSWER_SECONDS have
    passed since its request (_legacy_session), in little memory - 0.2 MiB
    at most for 8 MiB here - and with urllib3 2.7.0 within one read, which
    reads on until a read's worth has decoded or the answer ends. With
    urllib3 1.26 a read decodes the whole of its raw read before it is
    counted: of gzip, 1,056,768 bytes at most in the measure here, where
    urllib3 2.7.0 gave the 1 KiB asked (the releases between were not
    measured). With urllib3 1.26 a read can also come back empty before
    the end, so the answer ends when its stream is closed, not at the
    first empty read. A read's failure is
    raised with the requests exception class iter_content() raises for
    it (a broken chunked answer is worded by http.client), so a timeout
    or a TLS failure in the middle of an answer is still a
    ConnectionError."""
    from requests.exceptions import (
        ChunkedEncodingError, ConnectionError as RequestsConnectionError,
        ContentDecodingError, SSLError as RequestsSSLError)
    from urllib3.exceptions import (DecodeError, ProtocolError,
                                    ReadTimeoutError, SSLError)

    coding = (r.raw.headers.get("content-encoding") or "").lower()
    if "," in coding:
        raise ValueError(f"{what} in more than one content coding from {host}")
    if coding in _CODINGS_REFUSED:
        raise ValueError(f"{what} in a content coding not asked for ({coding}) "
                         f"from {host}")
    got = bytearray()
    try:
        while True:
            chunk = r.raw.read(_READ_BYTES, decode_content=True)
            if chunk:
                got += chunk
                if len(got) > cap:
                    raise ValueError(f"{what} over {cap} bytes from {host}")
            elif r.raw.closed:
                break
    except ProtocolError as e:
        raise ChunkedEncodingError(e)
    except DecodeError as e:
        raise ContentDecodingError(e)
    except ReadTimeoutError as e:
        raise RequestsConnectionError(e)
    except SSLError as e:
        raise RequestsSSLError(e)
    return bytes(got)


def _bound_every_answer(r, *args, stream: bool = False, **kwargs):
    """Every answer's hook in the login session, run before requests
    reads a body.

    A redirect answer is closed unread. requests reads a redirect answer's
    body whole before it follows the hop, to free the connection
    (resolve_redirects: resp.content, in requests 2.34.2 as read here),
    stream=True or not - so that body had no bound. Closed, it reads as
    empty, and the hop is followed as before. Of the body, only what came
    in with the headers is taken: one read buffer of http.client's at
    most, io.DEFAULT_BUFFER_SIZE - 128 KiB on the Python 3.14 here.

    Of any other answer at most _ANSWER_MAX_BYTES are kept: it is read
    here, by _read_capped, unless the call reads for itself (stream=True;
    none here does), and given to the answer as the body requests would
    have read, so that .text and .json() decode it as before. Refused,
    the answer is closed."""
    if r.is_redirect:
        r.raw.close()
    elif not stream:
        try:
            r._content = _read_capped(r, _ANSWER_MAX_BYTES, "an answer",
                                      urlparse(r.url).hostname or "no host")
        except BaseException:
            r.close()
            raise
    return r


def _legacy_session():
    """`requests` session with OpenSSL legacy-renegotiation enabled - Geely's
    login/captcha gateway needs it on Python 3.12+.

    SECURITY: certificate verification is left ENABLED (CERT_REQUIRED +
    hostname check) and we explicitly load a CA trust store into the custom
    context, so the login/OTP/vehicle-list calls - which carry the e-mail,
    the OTP code and the freshly issued cidpsso token - are validated
    against public CAs. The legacy-renegotiation option (0x4) only relaxes
    the handshake mode, not the trust decision.

    A redirect that leaves https is refused (_RefuseOffHttps). requests
    follows a redirect by default and carries onto the hop the custom
    'token' header and, on a 307 or 308, the body: the e-mail and the
    one-time code. Its own adapter on http:// would send them in clear
    text, and a scheme with no adapter fails with an error quoting the
    whole Location.

    It asks for gzip alone (_ACCEPT_ENCODING). Of every answer at most
    _ANSWER_MAX_BYTES are kept, one in more than one content coding, or
    in br, deflate or zstd, is refused unread, and a redirect answer's
    body is left unread (_bound_every_answer).

    Every answer has _ANSWER_SECONDS from when its request was sent: each
    https connection reads its answers through _AnswerInTime (the pool
    below), so no read of one is begun past that time - in its status
    line, its headers, interim answers, its body or a chunked trailer.
    Each read still waits up to the call's timeout, 20 s. Before, that
    was the only bound: 25 bytes sent 2 s apart were read for 50 s, with
    urllib3 1.26.20 and 2.7.0 alike. urllib3 takes the TimeoutError for
    its own read timeout, as it takes a read that timed out: before the
    headers are read, requests' ReadTimeout; after, _read_capped's
    ConnectionError. The time is each answer's: a redirect hop, or a
    call made again, has its own. Through a proxy, requests opens its
    connections in a manager of its own (proxy_manager_for), which is
    given the pool below as well, but not this context, which it did not
    have before either. A SOCKS proxy, which needs PySocks, keeps the
    pools made for it."""
    import requests
    from urllib3 import connectionpool
    from urllib3.util.ssl_ import create_urllib3_context

    def _build_ctx():
        ctx = create_urllib3_context()
        ctx.options |= 0x4
        # Guarantee a trust store is present (a bare urllib3 context has none).
        try:
            import certifi
            ctx.load_verify_locations(cafile=certifi.where())
        except Exception:  # noqa: BLE001
            pass
        try:
            ctx.load_default_certs()
        except Exception:  # noqa: BLE001
            pass
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx

    class HTTPSConnectionPool(connectionpool.HTTPSConnectionPool):
        # urllib3's pool, each new connection's answers read through
        # _AnswerInTime. Named as urllib3's, which names the pool in its
        # errors, and the connection left urllib3's, which its errors
        # print: their words stay as they were.
        def _new_conn(self):
            conn = super()._new_conn()
            conn.response_class = _AnswerInTime
            return conn

    class _Adapter(requests.adapters.HTTPAdapter):
        def proxy_manager_for(self, *a, **kw):
            # As in geetest_solver's adapter.
            manager = super().proxy_manager_for(*a, **kw)
            pools = manager.pool_classes_by_scheme
            if pools["https"] is connectionpool.HTTPSConnectionPool:
                manager.pool_classes_by_scheme = {**pools, "https": HTTPSConnectionPool}
            return manager

        def init_poolmanager(self, *a, **kw):
            kw["ssl_context"] = _build_ctx()
            super().init_poolmanager(*a, **kw)
            # The manager's own dict: urllib3's default stays as it is.
            self.poolmanager.pool_classes_by_scheme = {
                **self.poolmanager.pool_classes_by_scheme,
                "https": HTTPSConnectionPool}

    class _RefuseOffHttps(requests.adapters.HTTPAdapter):
        # Mounted on http:// and, as "", on every other scheme. Every URL
        # these calls are given is https, so only a redirect reaches it. It
        # refuses before anything is sent and names the host alone: the
        # rest of the Location is the server's and may echo what was sent.
        def send(self, request, *a, **kw):
            raise requests.exceptions.InvalidSchema(
                "refused a redirect off https ("
                f"{urlparse(request.url).hostname or 'no host'})")

    s = requests.Session()
    s.mount("https://", _Adapter())
    s.mount("http://", _RefuseOffHttps())
    s.mount("", _RefuseOffHttps())
    s.hooks["response"].append(_bound_every_answer)
    s.headers["Accept-Encoding"] = _ACCEPT_ENCODING
    return s


def cidpsso_send_otp(email: str, country_code: str = "GB", *,
                     max_attempts: int = 5,
                     idfa: str | None = None, idfv: str | None = None) -> dict:
    """Solve the Geely GeeTest captcha + trigger OTP email send.

    The captcha solver is image-based and ~85% accurate, so we retry up to
    `max_attempts` times. Returns the first successful /getCaptcha response,
    or the last response/error encountered.
    """
    import requests

    from . import geetest_solver

    last_response: dict | None = None
    last_error: str | None = None
    s = _legacy_session()
    headers = _ios_headers(country_code=country_code, idfa=idfa, idfv=idfv)

    for attempt in range(1, max_attempts + 1):
        try:
            captcha = geetest_solver.solve(verbose=False)
        except (requests.exceptions.ConnectionError,
                requests.exceptions.Timeout) as e:
            # Network-level failure, not solver inaccuracy: fail fast with
            # the host name instead of burning every retry on a dead route.
            # An answer whose head did not come in time is one as well, and
            # is a Timeout alone: tried five times, it could hold the
            # sign-in for six minutes.
            # The fault - a name that did not resolve, a connection refused
            # or reset, a handshake - goes into the message as the error
            # requests wrapped: a MaxRetryError's reason, never its text,
            # which names the request's URL - the verify call's carries the
            # captcha proof, the session material geetest_solver keeps out
            # of log text - and otherwise the error as it came: a
            # ProtocolError for a connection aborted mid-request, or an
            # OSError, neither worded with the URL. The setup flow logs the
            # message, and no traceback.
            from urllib3.exceptions import MaxRetryError

            cause = e.args[0] if e.args else None
            if isinstance(cause, MaxRetryError):
                cause = cause.reason
            why = geetest_solver.without_query(
                f"{type(cause).__name__}: {cause}"
                if isinstance(cause, BaseException) else type(e).__name__)
            _LOGGER.debug("captcha attempt %d could not reach the host: %s",
                          attempt, why)
            # A picture's host can be another than the captcha's own.
            asked = urlparse(e.request.url if e.request is not None
                             else geetest_solver.GEELY_HOST)
            raise GeelyCaptchaUnreachableError(
                f"cannot reach {asked.scheme}://{asked.netloc.rpartition('@')[2]} "
                f"from this Home Assistant host ({why})") from e
        except Exception as e:  # noqa: BLE001
            # The solver words its own errors without the captcha's values;
            # a query in anybody else's may hold them.
            said = geetest_solver.without_query(str(e))
            last_error = f"captcha solve threw: {said}"
            _LOGGER.debug("captcha attempt %d threw: %s", attempt, said)
            continue
        v = captcha.get("data") if isinstance(captcha, dict) else None
        if not (isinstance(v, dict) and captcha.get("status") == "success"
                and v.get("result") == "success"):
            said = geetest_solver.verdict(captcha)
            last_error = f"captcha solve rejected by /verify: {said}"
            _LOGGER.debug("captcha attempt %d rejected: %s", attempt, said)
            continue
        body = {
            "captchaType":   "2",
            "passToken":     v["pass_token"],
            "platform":      "ios-login",
            "lotNumber":     v["lot_number"],
            "captchaOutput": v["captcha_output"],
            "genTime":       str(v["gen_time"]),
            "email":         email,
            "captchaScene":  "101",
        }
        r = s.post(f"{LOGIN_HOST}/cidpsso/captcha/v3/getCaptcha",
                   headers=headers, json=body, timeout=20)
        resp = _json(r)
        if resp.get("success") or resp.get("code") == 10000000:
            return resp
        # A refusal can name in its own words what it was sent. The captcha's
        # proof is known here alone, so it is masked in the answer itself,
        # which the setup flow logs as well.
        resp = last_response = masked_strings(resp, value_mask((
            v["pass_token"], v["lot_number"], v["captcha_output"])))
        # redact() goes by key name: a refusal worded around the address or
        # the install's identifiers it was sent would carry them whole.
        _LOGGER.debug("getCaptcha attempt %d server-rejected: %s", attempt,
                      cut_short(hide_values(str(redact(resp)), (email, idfa, idfv))))

    if last_response is not None:
        return last_response
    raise RuntimeError(f"captcha solver failed all {max_attempts} attempts: {last_error}")


def _json(r) -> Any:
    """An answer's JSON. What is none - a gateway's error page - is named by
    its HTTP status: the parser's own words are of a line and a column."""
    try:
        return r.json()
    except ValueError:
        raise ValueError(f"HTTP {r.status_code}, and no JSON in the answer") from None


def cidpsso_login(email: str, otp: str, country_code: str = "GB", *,
                  idfa: str | None = None, idfv: str | None = None) -> dict:
    """Exchange OTP code for cidpsso session token. Returns server response.
    Token is in data.token; userId is data.userId."""
    body = {
        "countryCode":    country_code,
        "account":        email,
        "code":           otp,
        "registerSource": 102,
        "loginType":      3,    # 3 = email-code
        "accountType":    2,    # 2 = email
    }
    s = _legacy_session()
    r = s.post(f"{LOGIN_HOST}/cidpsso/user/v3/login",
               headers=_ios_headers(country_code=country_code,
                                    idfa=idfa, idfv=idfv),
               json=body, timeout=20)
    return _json(r)


def _answer_code(j: dict) -> str:
    """An answer's code for a log line: a number or a short word, as Geely's
    are, and its type for anything else, whose words are not known."""
    code = j.get("code")
    if isinstance(code, int) or (
            isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,12}", code)):
        return f"code {code}"
    return f"code of type {type(code).__name__}"


def _listed(j: dict) -> list[dict]:
    """The cars in a vehicle list's answer. A `data` that is no list holds
    none, and what is no record is left out: the read at start-up looks into
    each of them outside its guard."""
    data = j.get("data")
    return [v for v in data if isinstance(v, dict)] if isinstance(data, list) else []


def list_vehicles(cidpsso_token: str, user_id: str | None = None,
                  country_code: str = "GB", *,
                  idfa: str | None = None, idfv: str | None = None,
                  empty_level: int = logging.DEBUG) -> list[dict]:
    """List vehicles for the logged-in account. Returns the `data` list
    from /cidpcar/vehicleOwner/v2/controlCars.

    An empty v2 garage falls back to the Korean v1 endpoint. Reported by an
    Australian owner (#32) whose account authenticates on the global gateway and
    then shows no cars there, while their own app reads them from the KR host - and
    it matches a pattern this file already documents, since APAC access codes
    have to be minted on that same host (see _get_access_code).

    The fallback fires ONLY on an empty result, so an account that lists cars
    today cannot reach it: a non-empty v2 reply is authoritative and returns
    immediately. The cost of the fallback is one extra request during setup for
    an account that genuinely owns no cars, which is the case that fails anyway.

    Where neither lists a car, a session the first of them refused, and an
    answer of its that is no vehicle list at all, are raised as such, not
    returned as a garage without cars. Otherwise one line at `empty_level`
    says what each of them answered. Setup asks for a level that a default
    install shows; the read at start-up, which asks again at every start,
    does not.
    """
    s = _legacy_session()
    headers = _ios_headers(token=cidpsso_token, user_id=user_id,
                           country_code=country_code, idfa=idfa, idfv=idfv)
    r = s.get(f"{APP_HOST}/cidpcar/vehicleOwner/v2/controlCars",
              headers=headers, timeout=20)
    j, status = _json(r), r.status_code
    vehicles = _listed(j)
    # Counts only - never the records, which carry the VIN. This is the trail a
    # "no vehicles" setup failure left nothing of before (#32): an owner with
    # DEBUG on saw the error and no reason for it.
    _LOGGER.debug("vehicle-list v2/controlCars returned %d record(s)", len(vehicles))
    if vehicles:
        return vehicles
    # Same session, same headers, same pinned transport - only the host and the
    # API version differ, and both hosts already carry this token elsewhere in
    # this file. The v1 reply wraps the same `data` list.
    try:
        _LOGGER.debug("v2 empty; trying the APAC v1/listControlCars fallback")
        r = s.get(f"{APAC_APP_HOST}/cidpcar/vehicleOwner/v1/listControlCars",
                  headers=headers, timeout=20)
        k = _json(r)
        fb = _listed(k)
        _LOGGER.debug("APAC v1/listControlCars fallback returned %d record(s)",
                      len(fb))
        if fb:
            return fb
        there = _answer_code(k)
    except Exception as e:  # noqa: BLE001
        # A dead fallback must not turn "you own no cars" into a stack trace:
        # the caller's empty-list path says that no car was listed.
        _LOGGER.debug("APAC vehicle-list fallback failed: %s", cut_short(
            hide_values(str(e), (cidpsso_token, user_id, idfa, idfv))))
        there = f"no answer ({type(e).__name__})"
    here = _answer_code(j)
    if _is_auth_failure(j):
        raise GeelyAuthError(f"the vehicle list refused the session: {here}")
    if ("code" not in j and "data" not in j) or not isinstance(j.get("data") or [], list):
        # JSON, and not the list's: a gateway's own error, or cars in a shape
        # not known here.
        raise ValueError(f"HTTP {status}, and an answer that is not the vehicle list's")
    _LOGGER.log(empty_level, "no vehicle listed for this account: "
                "v2/controlCars %s, APAC v1/listControlCars %s", here, there)
    return []
