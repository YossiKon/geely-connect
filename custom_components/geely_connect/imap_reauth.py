"""Automatic OTP retrieval via Home Assistant's built-in IMAP integration."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
import functools
import html
import logging
import re
from time import monotonic
from typing import Any

from homeassistant.core import Event, HomeAssistant, callback

from . import api as geely_api
from .const import (
    CONF_IMAP_ENTRY_ID,
    CONF_IMAP_FILTER,
    CONF_IMAP_OTP_REGEX,
    CONF_IMAP_REAUTH_RETRIES,
    DEFAULT_IMAP_FILTER,
    DEFAULT_IMAP_OTP_REGEX,
    DEFAULT_IMAP_OTP_TIMEOUT,
    DEFAULT_IMAP_REAUTH_RETRIES,
    DEFAULT_IMAP_RETRY_DELAY,
    IMAP_ENTRY_NONE,
    MAX_IMAP_REAUTH_RETRIES,
    MIN_IMAP_REAUTH_RETRIES,
)

_LOGGER = logging.getLogger(__name__)

EVENT_IMAP = "imap_content"

_STYLE_SCRIPT_RE = re.compile(r"<(style|script)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_USER_ID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,64}\Z")
_HEADER_KEYS = frozenset({"from", "subject", "reply-to", "x-original-from"})


class ImapReauthError(Exception):
    """Raised when automatic IMAP OTP authentication fails."""


class ImapConfigMissingError(ImapReauthError):
    """Raised when the configured Home Assistant IMAP entry does not exist."""


class ImapSendError(ImapReauthError):
    """Raised when requesting a Geely OTP email fails before waiting."""


class ImapCaptchaUnreachableError(ImapReauthError):
    """Raised when Geely's captcha host cannot be reached from Home Assistant."""


def entry_imap_config(entry: Any) -> dict[str, Any]:
    """Read IMAP auto-reauth settings from a ConfigEntry (options win by key)."""
    data = getattr(entry, "data", None) or {}
    options = getattr(entry, "options", None) or {}

    def _pick(key: str, default: Any) -> Any:
        return options[key] if key in options else data.get(key, default)

    imap_entry_id = str(_pick(CONF_IMAP_ENTRY_ID, IMAP_ENTRY_NONE) or "").strip()
    try:
        retries = int(_pick(CONF_IMAP_REAUTH_RETRIES, DEFAULT_IMAP_REAUTH_RETRIES))
    except (TypeError, ValueError):
        retries = DEFAULT_IMAP_REAUTH_RETRIES
    retries = max(MIN_IMAP_REAUTH_RETRIES, min(MAX_IMAP_REAUTH_RETRIES, retries))
    otp_filter = str(_pick(CONF_IMAP_FILTER, DEFAULT_IMAP_FILTER) or "").strip()
    raw_regex = str(_pick(CONF_IMAP_OTP_REGEX, DEFAULT_IMAP_OTP_REGEX) or "").strip()
    return {
        CONF_IMAP_ENTRY_ID: imap_entry_id,
        CONF_IMAP_REAUTH_RETRIES: retries,
        CONF_IMAP_FILTER: otp_filter,
        CONF_IMAP_OTP_REGEX: raw_regex or DEFAULT_IMAP_OTP_REGEX,
    }


def imap_entry_choices(
    hass: HomeAssistant,
    *,
    current_id: str = "",
    disabled_label: str = "Disabled (manual code)",
) -> dict[str, str]:
    """Return selectable HA IMAP config entries, or {} if none are configured."""
    entries = [
        e for e in (hass.config_entries.async_entries("imap") or [])
        if getattr(e, "domain", None) == "imap"
    ]
    if not entries and not current_id:
        return {}
    choices: dict[str, str] = {IMAP_ENTRY_NONE: disabled_label}
    for imap_entry in entries:
        data = getattr(imap_entry, "data", None) or {}
        options = getattr(imap_entry, "options", None) or {}
        folder = options.get("folder") or data.get("folder") or "INBOX"
        title = getattr(imap_entry, "title", None) or data.get("username") or imap_entry.entry_id
        choices[imap_entry.entry_id] = f"{title} ({folder})"
    if current_id and current_id not in choices:
        choices[current_id] = f"{current_id} (missing)"
    return choices


def validate_otp_regex(pattern: str) -> bool:
    """Return True if `pattern` is empty or a valid regular expression."""
    if not pattern or not pattern.strip():
        return True
    try:
        re.compile(pattern)
    except re.error:
        return False
    return True


def _strip_html(text: str) -> str:
    """Strip HTML tags and style/script blocks so hex colors do not look like OTPs."""
    if "<" in text and ">" in text:
        text = _STYLE_SCRIPT_RE.sub(" ", text)
        text = _HTML_TAG_RE.sub(" ", text)
        text = html.unescape(text)
    return text


def matches_imap_entry(event_data: Mapping[str, Any], imap_entry: Any) -> bool:
    """Return True if an `imap_content` event belongs to `imap_entry`."""
    expected_entry_id = str(getattr(imap_entry, "entry_id", "") or "").strip()
    ev_entry_id = str(event_data.get("entry_id") or "").strip()
    if expected_entry_id and ev_entry_id and ev_entry_id != expected_entry_id:
        return False

    data = getattr(imap_entry, "data", None) or {}
    options = getattr(imap_entry, "options", None) or {}

    expected_user = str(data.get("username") or "").strip().lower()
    ev_user = str(event_data.get("username") or "").strip().lower()
    if expected_user and ev_user and ev_user != expected_user:
        return False

    expected_server = str(data.get("server") or "").strip().lower()
    ev_server = str(event_data.get("server") or "").strip().lower()
    if expected_server and ev_server and ev_server != expected_server:
        return False

    expected_folder = str(options.get("folder") or data.get("folder") or "INBOX").strip()
    ev_folder = str(event_data.get("folder") or "").strip()
    if expected_folder and ev_folder and ev_folder != expected_folder:
        return False

    return True


def matches_filter(event_data: Mapping[str, Any], keyword: str) -> bool:
    """Return True if `keyword` is empty or matches email metadata/body."""
    needle = (keyword or "").strip().lower()
    if not needle:
        return True
    for field in ("sender", "subject", "text"):
        if needle in str(event_data.get(field) or "").lower():
            return True
    headers = event_data.get("headers")
    if isinstance(headers, Mapping):
        for key, value in headers.items():
            if str(key).lower() not in _HEADER_KEYS:
                continue
            rendered = " ".join(str(x) for x in value) if isinstance(value, (list, tuple)) else str(value)
            if needle in rendered.lower():
                return True
    return False


def extract_otp(
    event_data: Mapping[str, Any],
    pattern: str = DEFAULT_IMAP_OTP_REGEX,
) -> str | None:
    """Extract an OTP code from email text (HTML-stripped) or subject."""
    raw_pattern = (pattern or "").strip() or DEFAULT_IMAP_OTP_REGEX
    try:
        compiled = re.compile(raw_pattern)
    except re.error:
        return None
    text = _strip_html(str(event_data.get("text") or ""))
    subject = str(event_data.get("subject") or "")
    for haystack in (text, subject):
        if not haystack:
            continue
        match = compiled.search(haystack)
        if match:
            code = (match.group(1) if match.lastindex else match.group(0)).strip()
            if code:
                return code
    return None


async def async_login_via_imap(
    hass: HomeAssistant,
    *,
    email: str,
    country_code: str,
    idfa: str | None,
    idfv: str | None,
    imap_entry_id: str,
    otp_filter: str = DEFAULT_IMAP_FILTER,
    otp_regex: str = DEFAULT_IMAP_OTP_REGEX,
    retries: int = DEFAULT_IMAP_REAUTH_RETRIES,
    timeout: float = DEFAULT_IMAP_OTP_TIMEOUT,
    retry_delay: float = DEFAULT_IMAP_RETRY_DELAY,
) -> tuple[str, str]:
    """Request a Geely OTP, wait for it via HA IMAP events, and return `(token, user_id)`."""
    imap_entry = hass.config_entries.async_get_entry(imap_entry_id)
    if imap_entry is None or getattr(imap_entry, "domain", None) != "imap":
        raise ImapConfigMissingError(
            f"Configured IMAP config entry {imap_entry_id!r} was not found"
        )

    total_attempts = max(1, int(retries))
    last_error: ImapReauthError | None = None

    for attempt in range(1, total_attempts + 1):
        queue: asyncio.Queue[str] = asyncio.Queue()

        @callback
        def _on_imap_event(event: Event) -> None:
            data = event.data or {}
            if not matches_imap_entry(data, imap_entry):
                return
            if not matches_filter(data, otp_filter):
                return
            code = extract_otp(data, otp_regex)
            if code:
                queue.put_nowait(code)

        unsub = hass.bus.async_listen(EVENT_IMAP, _on_imap_event)
        try:
            try:
                send_resp = await hass.async_add_executor_job(
                    functools.partial(
                        geely_api.cidpsso_send_otp,
                        email,
                        country_code,
                        idfa=idfa,
                        idfv=idfv,
                    )
                )
            except Exception as err:  # noqa: BLE001
                safe = geely_api.hide_values(str(err), (email, idfa, idfv))
                if isinstance(err, geely_api.GeelyCaptchaUnreachableError):
                    raise ImapCaptchaUnreachableError(safe) from None
                _LOGGER.warning(
                    "IMAP auto-reauth attempt %d/%d failed sending OTP (%s: %s)",
                    attempt, total_attempts, type(err).__name__, safe,
                )
                last_error = ImapSendError(f"failed sending OTP: {type(err).__name__}")
            else:
                if not isinstance(send_resp, dict) or (
                    not send_resp.get("success") and send_resp.get("code") != 10000000
                ):
                    what = (
                        send_resp if isinstance(send_resp, dict)
                        else f"a {type(send_resp).__name__}, not an object"
                    )
                    safe_resp = geely_api.hide_values(
                        str(geely_api.redact(what)), (email, idfa, idfv)
                    )
                    _LOGGER.warning(
                        "IMAP auto-reauth attempt %d/%d OTP send rejected: %s",
                        attempt, total_attempts, safe_resp,
                    )
                    last_error = ImapSendError("OTP send was rejected by Geely")
                else:
                    deadline = monotonic() + timeout
                    while True:
                        try:
                            code = await asyncio.wait_for(
                                queue.get(),
                                timeout=max(0.0, deadline - monotonic()),
                            )
                        except asyncio.TimeoutError:
                            _LOGGER.warning(
                                "IMAP auto-reauth attempt %d/%d timed out waiting for OTP email",
                                attempt, total_attempts,
                            )
                            last_error = ImapReauthError(
                                "timed out waiting for OTP email via IMAP"
                            )
                            break

                        try:
                            login_resp = await hass.async_add_executor_job(
                                functools.partial(
                                    geely_api.cidpsso_login,
                                    email,
                                    code,
                                    country_code,
                                    idfa=idfa,
                                    idfv=idfv,
                                )
                            )
                        except Exception as err:  # noqa: BLE001
                            safe = geely_api.hide_values(str(err), (email, code, idfa, idfv))
                            _LOGGER.warning(
                                "IMAP auto-reauth attempt %d/%d login call failed (%s: %s)",
                                attempt, total_attempts, type(err).__name__, safe,
                            )
                            last_error = ImapReauthError(
                                f"OTP login failed: {type(err).__name__}"
                            )
                            break

                        if isinstance(login_resp, dict) and login_resp.get("code") == 10000000:
                            raw_payload = login_resp.get("data")
                            payload = raw_payload if isinstance(raw_payload, dict) else {}
                            token = payload.get("token")
                            user_id = payload.get("userId") or payload.get("id")
                            if token and isinstance(user_id, str) and _USER_ID_RE.match(user_id):
                                return token, user_id
                            _LOGGER.warning(
                                "IMAP auto-reauth attempt %d/%d received invalid login payload",
                                attempt, total_attempts,
                            )
                            last_error = ImapReauthError(
                                "login succeeded without a valid token or user_id"
                            )
                            break

                        _LOGGER.debug(
                            "IMAP auto-reauth attempt %d/%d rejected candidate code; waiting for next email",
                            attempt, total_attempts,
                        )
                        last_error = ImapReauthError("OTP code rejected by Geely")
        finally:
            unsub()

        if attempt < total_attempts and retry_delay > 0:
            await asyncio.sleep(retry_delay)

    raise last_error or ImapReauthError("IMAP auto-reauth failed")
