"""Tests for automatic IMAP OTP authentication and reauthentication."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import sys
import types

from conftest import FAKE_VIN, PKG, PKG_NAME, have_homeassistant, load, package
from run import skip

EMAIL = "owner@example.com"
USER_ID = "8817263412"
IMAP_ID = "imap_entry_1"


def _ha():
    if not have_homeassistant():
        skip("homeassistant not installed")


def _init_mod():
    _ha()
    if "gc_imap_init_test" in sys.modules:
        return sys.modules["gc_imap_init_test"]
    package()
    spec = importlib.util.spec_from_file_location(
        f"{PKG_NAME}.__init__", os.path.join(PKG, "__init__.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"{PKG_NAME}.__init__"] = sys.modules["gc_imap_init_test"] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeBus:
    def __init__(self):
        self._listeners: list = []

    def async_listen(self, event_type, listener):
        entry = (event_type, listener)
        self._listeners.append(entry)

        def _unsub():
            if entry in self._listeners:
                self._listeners.remove(entry)

        return _unsub

    def fire(self, event_type, data):
        ev = types.SimpleNamespace(event_type=event_type, data=data)
        for et, cb in list(self._listeners):
            if et == event_type:
                cb(ev)


def _imap_entry(entry_id=IMAP_ID, title="rpi@example.com", folder="INBOX",
                username="rpi@example.com", server="imap.gmail.com",
                options=None, domain="imap"):
    return types.SimpleNamespace(
        entry_id=entry_id,
        domain=domain,
        title=title,
        data={"username": username, "server": server, "folder": folder},
        options=dict(options or {}),
    )


def _hass(imap_entries=None):
    imap_entries = list(imap_entries or [])
    by_id = {e.entry_id: e for e in imap_entries}
    bus = _FakeBus()

    class _Entries:
        @staticmethod
        def async_entries(domain):
            # Intentionally include a non-imap entry when present to test filtering.
            return imap_entries

        @staticmethod
        def async_get_entry(entry_id):
            return by_id.get(entry_id)

        @staticmethod
        def async_update_entry(entry, **kw):
            for k, v in kw.items():
                setattr(entry, k, v)

        @staticmethod
        async def async_reload(entry_id):
            return True

    class _Hass:
        def __init__(self):
            self.bus = bus
            self.data = {}
            self.config_entries = _Entries()
            self.config = types.SimpleNamespace(
                path=lambda p: "/config/" + p,
                time_zone="UTC",
            )

        @staticmethod
        async def async_add_executor_job(fn, *a):
            return fn(*a)

        @staticmethod
        def async_create_task(coro):
            coro.close()
            return types.SimpleNamespace(cancel=lambda: None)

    return _Hass()


# ------------------------------------------------------- pure helper tests ---

def test_entry_imap_config_respects_explicit_empty_option_overrides():
    _ha()
    ir_mod = load("imap_reauth")
    const = load("const")

    entry = types.SimpleNamespace(
        data={
            const.CONF_IMAP_ENTRY_ID: IMAP_ID,
            const.CONF_IMAP_REAUTH_RETRIES: 5,
            const.CONF_IMAP_FILTER: "geely",
            const.CONF_IMAP_OTP_REGEX: r"(\d{6})",
        },
        options={
            const.CONF_IMAP_ENTRY_ID: "",
            const.CONF_IMAP_REAUTH_RETRIES: "bad",
            const.CONF_IMAP_FILTER: "",
            const.CONF_IMAP_OTP_REGEX: "",
        },
    )
    cfg = ir_mod.entry_imap_config(entry)
    assert cfg[const.CONF_IMAP_ENTRY_ID] == ""
    assert cfg[const.CONF_IMAP_REAUTH_RETRIES] == const.DEFAULT_IMAP_REAUTH_RETRIES
    assert cfg[const.CONF_IMAP_FILTER] == ""
    assert cfg[const.CONF_IMAP_OTP_REGEX] == const.DEFAULT_IMAP_OTP_REGEX

    clamped = ir_mod.entry_imap_config(types.SimpleNamespace(
        data={const.CONF_IMAP_REAUTH_RETRIES: 99},
        options={},
    ))
    assert clamped[const.CONF_IMAP_REAUTH_RETRIES] == const.MAX_IMAP_REAUTH_RETRIES


def test_imap_entry_choices_filters_non_imap_and_handles_missing_current():
    _ha()
    ir_mod = load("imap_reauth")

    # No imap entries and no current_id -> empty dict (keeps UI clean).
    non_imap = _imap_entry(entry_id="g1", domain="geely_connect")
    assert ir_mod.imap_entry_choices(_hass([non_imap])) == {}

    # Non-imap entries ignored; options folder overrides data folder; missing current_id kept.
    e1 = _imap_entry(entry_id="i1", title="rpi@example.com", folder="INBOX",
                     options={"folder": "geely"})
    choices = ir_mod.imap_entry_choices(_hass([non_imap, e1]), current_id="gone")
    assert choices == {
        "": "Disabled (manual code)",
        "i1": "rpi@example.com (geely)",
        "gone": "gone (missing)",
    }


def test_validate_otp_regex():
    _ha()
    ir_mod = load("imap_reauth")
    assert ir_mod.validate_otp_regex("") is True
    assert ir_mod.validate_otp_regex(r"(?<!\d)(\d{6})(?!\d)") is True
    assert ir_mod.validate_otp_regex("[unclosed") is False


def test_matches_imap_entry():
    _ha()
    ir_mod = load("imap_reauth")
    entry = _imap_entry(folder="INBOX", options={"folder": "geely"})

    # HA's imap integration sets initial=True for every newly seen Message-ID.
    assert ir_mod.matches_imap_entry({
        "entry_id": IMAP_ID,
        "initial": True,
        "username": "RPI@EXAMPLE.COM",
        "server": "IMAP.GMAIL.COM",
        "folder": "geely",
    }, entry) is True
    assert ir_mod.matches_imap_entry({"entry_id": "other_imap"}, entry) is False
    assert ir_mod.matches_imap_entry({"username": "other@example.com"}, entry) is False
    assert ir_mod.matches_imap_entry({"server": "imap.other.com"}, entry) is False
    assert ir_mod.matches_imap_entry({"folder": "INBOX"}, entry) is False


def test_matches_filter_checks_body_subject_sender_and_headers():
    _ha()
    ir_mod = load("imap_reauth")

    assert ir_mod.matches_filter({"subject": "anything"}, "") is True
    assert ir_mod.matches_filter({"sender": "noreply@GeelyNotice.com"}, "geely") is True
    assert ir_mod.matches_filter({"subject": "RV: Geely APP Loggin Verification code"}, "geely") is True
    assert ir_mod.matches_filter({"text": "De: GEELY AUTO APP"}, "geely") is True
    assert ir_mod.matches_filter({
        "headers": {
            "Received": "ignore geely in unrelated header",
            "X-Original-From": ["Geely Notice <noreply@geely.com>"],
        },
    }, "geely") is True
    assert ir_mod.matches_filter({
        "sender": "friend@example.com",
        "subject": "Hello",
        "text": "Nothing here",
        "headers": {"Date": "Mon, 14 Dec 2026"},
    }, "geely") is False


def test_extract_otp_strips_html_and_supports_custom_regex():
    _ha()
    ir_mod = load("imap_reauth")

    # Real forwarded Geely HTML carries color="#000000" before the OTP; must not match.
    html_mail = {
        "text": (
            '<html><head><style>.x{color:#112233}</style></head><body>'
            '<font color="#000000">De: GEELY AUTO APP</font>'
            '<p>Su código de verificación de inicio de sesión es <b>482913</b>.</p>'
            '<script>var x = 999999;</script>'
            '</body></html>'
        ),
        "subject": "RV: Geely APP Loggin Verification code",
    }
    assert ir_mod.extract_otp(html_mail) == "482913"

    # Subject fallback when text is empty.
    assert ir_mod.extract_otp({"text": "", "subject": "Code 654321"}) == "654321"

    # Non-capturing regex and invalid regex.
    assert ir_mod.extract_otp({"text": "PIN: 778899"}, r"\b\d{6}\b") == "778899"
    assert ir_mod.extract_otp({"text": "PIN: 778899"}, "[bad") is None
    assert ir_mod.extract_otp({"text": "No digits here", "subject": ""}) is None


# ------------------------------------------------- async_login_via_imap tests ---

def test_async_login_via_imap_missing_entry_fails_fast():
    _ha()
    ir_mod = load("imap_reauth")
    hass = _hass([])
    try:
        asyncio.run(ir_mod.async_login_via_imap(
            hass,
            email=EMAIL, country_code="US", idfa="A", idfv="V",
            imap_entry_id="missing",
        ))
    except ir_mod.ImapConfigMissingError:
        pass
    else:
        raise AssertionError("expected ImapConfigMissingError")


def test_async_login_via_imap_happy_path_filters_and_hides_secrets():
    _ha()
    ir_mod = load("imap_reauth")
    entry = _imap_entry(folder="INBOX")
    hass = _hass([entry])

    orig_send = ir_mod.geely_api.cidpsso_send_otp
    orig_login = ir_mod.geely_api.cidpsso_login
    seen_logs: list[str] = []

    class _Cap(logging.Handler):
        def emit(self, record):
            seen_logs.append(record.getMessage())

    handler = _Cap(level=logging.DEBUG)
    ir_mod._LOGGER.addHandler(handler)
    try:
        def _send(email, cc, idfa=None, idfv=None):
            # Events arriving immediately during send_otp must not be missed.
            hass.bus.fire("imap_content", {
                "entry_id": "other_entry", "initial": True, "folder": "INBOX",
                "subject": "Geely", "text": "Geely 000000",
            })
            hass.bus.fire("imap_content", {
                "entry_id": IMAP_ID, "initial": True, "folder": "INBOX",
                "subject": "Other mail", "text": "Your bank code 111111",
            })
            hass.bus.fire("imap_content", {
                "entry_id": IMAP_ID, "initial": True, "folder": "INBOX",
                "subject": "Geely no code", "text": "Geely newsletter",
            })
            hass.bus.fire("imap_content", {
                "entry_id": IMAP_ID, "initial": True, "folder": "INBOX",
                "subject": "RV: Geely APP Loggin Verification code",
                "text": "Su código es 222222",
            })
            hass.bus.fire("imap_content", {
                "entry_id": IMAP_ID, "initial": True, "folder": "INBOX",
                "subject": "RV: Geely APP Loggin Verification code",
                "text": "Su código es 314159",
            })
            return {"code": 10000000}

        def _login(email, code, cc, idfa=None, idfv=None):
            if code == "222222":
                return {"code": 60000002, "msg": "expired"}
            assert code == "314159"
            return {"code": 10000000, "data": {"token": "tok-imap", "userId": USER_ID}}

        ir_mod.geely_api.cidpsso_send_otp = _send
        ir_mod.geely_api.cidpsso_login = _login
        token, uid = asyncio.run(ir_mod.async_login_via_imap(
            hass,
            email=EMAIL, country_code="US", idfa="A", idfv="V",
            imap_entry_id=IMAP_ID, retries=2, timeout=1.0, retry_delay=0.0,
        ))
    finally:
        ir_mod._LOGGER.removeHandler(handler)
        ir_mod.geely_api.cidpsso_send_otp = orig_send
        ir_mod.geely_api.cidpsso_login = orig_login

    assert token == "tok-imap" and uid == USER_ID
    joined = "\n".join(seen_logs)
    for secret in ("314159", "222222", EMAIL, "tok-imap", "Su código"):
        assert secret not in joined, f"secret {secret!r} leaked in logs"


def test_async_login_via_imap_retries_on_timeout_and_send_errors():
    _ha()
    ir_mod = load("imap_reauth")
    entry = _imap_entry(folder="INBOX")
    hass = _hass([entry])

    orig_send = ir_mod.geely_api.cidpsso_send_otp
    orig_login = ir_mod.geely_api.cidpsso_login
    try:
        # 1. Timeout across 2 retries.
        calls = []
        ir_mod.geely_api.cidpsso_send_otp = lambda *a, **k: (calls.append(1) or {"code": 10000000})
        try:
            asyncio.run(ir_mod.async_login_via_imap(
                hass,
                email=EMAIL, country_code="US", idfa="A", idfv="V",
                imap_entry_id=IMAP_ID, retries=2, timeout=0.02, retry_delay=0.01,
            ))
        except ir_mod.ImapReauthError as err:
            assert "timed out" in str(err)
            assert len(calls) == 2
        else:
            raise AssertionError("expected timeout ImapReauthError")

        # 2. Captcha unreachable fails fast (1 attempt only).
        calls.clear()

        def _unreachable(*a, **k):
            calls.append(1)
            raise ir_mod.geely_api.GeelyCaptchaUnreachableError("blocked")

        ir_mod.geely_api.cidpsso_send_otp = _unreachable
        try:
            asyncio.run(ir_mod.async_login_via_imap(
                hass,
                email=EMAIL, country_code="US", idfa="A", idfv="V",
                imap_entry_id=IMAP_ID, retries=3, timeout=0.05, retry_delay=0.0,
            ))
        except ir_mod.ImapCaptchaUnreachableError:
            assert len(calls) == 1
        else:
            raise AssertionError("expected ImapCaptchaUnreachableError")

        # 3. send_otp raises / returns non-10000000 -> ImapSendError after retries.
        ir_mod.geely_api.cidpsso_send_otp = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            asyncio.run(ir_mod.async_login_via_imap(
                hass,
                email=EMAIL, country_code="US", idfa="A", idfv="V",
                imap_entry_id=IMAP_ID, retries=2, timeout=0.05, retry_delay=0.0,
            ))
        except ir_mod.ImapSendError:
            pass
        else:
            raise AssertionError("expected ImapSendError on exception")

        ir_mod.geely_api.cidpsso_send_otp = lambda *a, **k: {"code": 500}
        try:
            asyncio.run(ir_mod.async_login_via_imap(
                hass,
                email=EMAIL, country_code="US", idfa="A", idfv="V",
                imap_entry_id=IMAP_ID, retries=1, timeout=0.05, retry_delay=0.0,
            ))
        except ir_mod.ImapSendError:
            pass
        else:
            raise AssertionError("expected ImapSendError on non-10000000")

        # Non-dict send_otp reply (e.g. gateway error string/list) must also be rejected.
        ir_mod.geely_api.cidpsso_send_otp = lambda *a, **k: ["not-a-dict"]
        try:
            asyncio.run(ir_mod.async_login_via_imap(
                hass,
                email=EMAIL, country_code="US", idfa="A", idfv="V",
                imap_entry_id=IMAP_ID, retries=1, timeout=0.05, retry_delay=0.0,
            ))
        except ir_mod.ImapSendError:
            pass
        else:
            raise AssertionError("expected ImapSendError on non-dict response")

        # Error JSON without code/success must also be rejected.
        ir_mod.geely_api.cidpsso_send_otp = lambda *a, **k: {"message": "bad gateway"}
        try:
            asyncio.run(ir_mod.async_login_via_imap(
                hass,
                email=EMAIL, country_code="US", idfa="A", idfv="V",
                imap_entry_id=IMAP_ID, retries=1, timeout=0.05, retry_delay=0.0,
            ))
        except ir_mod.ImapSendError:
            pass
        else:
            raise AssertionError("expected ImapSendError on codeless error JSON")

        # 4. cidpsso_login raises or returns malformed user_id.
        def _send_and_emit(*a, **k):
            hass.bus.fire("imap_content", {
                "initial": False, "folder": "INBOX", "subject": "Geely", "text": "Code 456789",
            })
            return {"code": 10000000}

        ir_mod.geely_api.cidpsso_send_otp = _send_and_emit
        ir_mod.geely_api.cidpsso_login = lambda *a, **k: (_ for _ in ()).throw(OSError("net"))
        try:
            asyncio.run(ir_mod.async_login_via_imap(
                hass,
                email=EMAIL, country_code="US", idfa="A", idfv="V",
                imap_entry_id=IMAP_ID, retries=1, timeout=0.1, retry_delay=0.0,
            ))
        except ir_mod.ImapReauthError:
            pass
        else:
            raise AssertionError("expected ImapReauthError when login throws")

        ir_mod.geely_api.cidpsso_login = lambda *a, **k: {
            "code": 10000000, "data": {"token": "tok", "userId": "../bad"},
        }
        try:
            asyncio.run(ir_mod.async_login_via_imap(
                hass,
                email=EMAIL, country_code="US", idfa="A", idfv="V",
                imap_entry_id=IMAP_ID, retries=1, timeout=0.1, retry_delay=0.0,
            ))
        except ir_mod.ImapReauthError:
            pass
        else:
            raise AssertionError("expected ImapReauthError on bad user_id")
    finally:
        ir_mod.geely_api.cidpsso_send_otp = orig_send
        ir_mod.geely_api.cidpsso_login = orig_login


# ---------------------------------------------- api.adopt_cidpsso_token test ---

def test_adopt_cidpsso_token_updates_token_and_clears_jwt():
    api_mod = load("api")
    client = api_mod.GeelyApi(
        app_id="a", app_secret="s", user_id="old-uid", vin=FAKE_VIN,
        cidpsso_token="old-tok", client_id="c", vehicle_series="E245",
        vehicle_model="E245", device_id="d", cert_path="", key_path="",
    )
    client._jwt = "cached-jwt"
    client._jwt_uid = "old-uid"
    client._jwt_exp = 9999999999

    client.adopt_cidpsso_token("new-tok", "new-uid")
    assert client.cidpsso_token == "new-tok"
    assert client.user_id == "new-uid"
    assert client._jwt is None
    assert client._jwt_uid is None
    assert client._jwt_exp == 0


# ------------------------------------------- __init__.py auto-reauth tests ---

def test_init_auto_reauth_recovers_poll_and_service_and_dedups_concurrent():
    m = _init_mod()
    api_mod = load("api")
    const = load("const")
    from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError

    class _FakeCoord:
        def __init__(self, hass, logger, *, name, config_entry, update_method, update_interval):
            self.hass = hass
            self.data = None
            self._update_method = update_method
            self.update_interval = update_interval
            self.geely_status_success = False
            self.geely_last_successful_contact = None
            _FakeCoord.instance = self

        async def async_config_entry_first_refresh(self):
            self.data = await self._update_method()

        async def async_request_refresh(self):
            self.data = await self._update_method()

    class _FakeApi:
        def __init__(self, **kw):
            self.cidpsso_token = kw["cidpsso_token"]
            self.user_id = kw["user_id"]
            self.vin = kw["vin"]
            self.status_calls = 0
            self.control_calls = 0

        def adopt_cidpsso_token(self, token, uid=None):
            self.cidpsso_token = token
            if uid:
                self.user_id = uid

        def without_secrets(self, x):
            return str(x)

        def request_position_refresh(self):
            return {"code": 1000}

        def vehicle_status(self):
            self.status_calls += 1
            if self.cidpsso_token == "old-tok":
                raise api_mod.GeelyAuthError("revoked")
            return {"code": 1000, "data": {"vehicleStatus": {}}}

        def vehicle_status_state(self):
            return {"code": 1000, "data": {}}

        def charge_server_get(self, slot):
            return {"code": 1000, "data": {}}

        def fetch_capabilities(self):
            return []

        def control(self, *a, **k):
            self.control_calls += 1
            if self.cidpsso_token == "tok-2":
                raise api_mod.GeelyAuthError("revoked again")
            return {"code": 1000}

    entry = types.SimpleNamespace(
        entry_id="e1",
        data={
            "vin": FAKE_VIN, "user_id": "u1", "cidpsso_token": "old-tok",
            "device_id": "dev1", "cert_path": "/c/cert.pem", "key_path": "/c/key.pem",
            "email": EMAIL, "country_code": "US", "poll_mode": "normal",
            const.CONF_IMAP_ENTRY_ID: IMAP_ID,
        },
        options={},
        async_on_unload=lambda fn: fn,
        add_update_listener=lambda fn: (lambda: None),
    )

    hass = _hass([_imap_entry()])
    registered = {}

    def _admin(h, domain, name, handler, schema=None):
        registered[name] = handler

    login_calls = []

    async def _fake_imap_login(*a, **k):
        login_calls.append(k)
        return f"tok-{len(login_calls) + 1}", USER_ID

    reloaded = []
    hass.config_entries.async_reload = lambda eid: reloaded.append(eid)
    hass.services = types.SimpleNamespace(has_service=lambda d, n: n in registered)

    orig_geely_api = m.GeelyApi
    orig_coord = m.DataUpdateCoordinator
    orig_er = m.er
    orig_ir = m.ir
    orig_dr = m.dr
    orig_admin = m.async_register_admin_service
    orig_imap_login = m.async_login_via_imap
    orig_forward = getattr(hass.config_entries, "async_forward_entry_setups", None)
    hass.config_entries.async_forward_entry_setups = lambda e, p: asyncio.sleep(0)
    try:
        m.GeelyApi = _FakeApi
        m.DataUpdateCoordinator = _FakeCoord
        m.er = types.SimpleNamespace(
            async_get=lambda h: types.SimpleNamespace(entities={}),
            async_entries_for_config_entry=lambda r, eid: [],
        )
        m.ir = types.SimpleNamespace(
            async_create_issue=lambda *a, **k: None,
            async_delete_issue=lambda *a, **k: None,
        )
        m.dr = types.SimpleNamespace(
            async_get=lambda h: types.SimpleNamespace(async_get_device=lambda **k: None),
        )
        m.async_register_admin_service = _admin
        m.async_login_via_imap = _fake_imap_login

        ok = asyncio.run(m.async_setup_entry(hass, entry))
        assert ok is True
        assert entry.data[const.CONF_CIDPSSO_TOKEN] == "tok-2"
        assert entry.data[const.CONF_DEVICE_IDFA]
        assert entry.data[const.CONF_DEVICE_IDFV]
        assert len(login_calls) == 1

        # Calling update listener once with _skip_reload_once consumed does not reload;
        # and concurrent auto_reauth with stale token returns True without re-logging in.
        bundle = hass.data[const.DOMAIN]["e1"]
        assert asyncio.run(bundle["auto_reauth"]("old-tok")) is True
        assert len(login_calls) == 1

        # Service call hits GeelyAuthError ("tok-2"), auto-reauth rotates to "tok-3" and retries.
        asyncio.run(registered["fire_control"](types.SimpleNamespace(
            data={"service_id": "RDL_2", "command": "start", "params": [], "latest": False},
        )))
        assert entry.data[const.CONF_CIDPSSO_TOKEN] == "tok-3"
        assert bundle["api"].control_calls == 2
        assert bundle["_skip_reload_once"] is True
        asyncio.run(m._async_options_updated(hass, entry))
        assert not reloaded

        # 2.5 Entry migrated to Zeekr mid-flight (before lock / while waiting / after login) aborts cleanly.
        orig_data = dict(entry.data)
        entry.data[const.CONF_PLATFORM] = const.PLATFORM_ZEEKR
        assert asyncio.run(bundle["auto_reauth"]("old-tok")) is False
        entry.data = dict(orig_data)

        async def _migrate_during_login(*a, **k):
            # Yield first so the concurrent task passes the pre-lock guard and
            # waits on reauth_lock, then mark the entry migrated.
            await asyncio.sleep(0)
            entry.data[const.CONF_PLATFORM] = const.PLATFORM_ZEEKR
            return "tok-migrated", USER_ID

        async def _run_concurrent_migration():
            return await asyncio.gather(
                bundle["auto_reauth"]("old-tok"),
                bundle["auto_reauth"]("old-tok"),
            )

        m.async_login_via_imap = _migrate_during_login
        entry.data[const.CONF_IMAP_ENTRY_ID] = IMAP_ID
        entry.data["email"] = EMAIL
        bundle["api"].cidpsso_token = "old-tok"
        assert asyncio.run(_run_concurrent_migration()) == [False, False]
        entry.data = dict(orig_data)

        # If auto-reauth fails on a future auth failure, coordinator falls back to ConfigEntryAuthFailed.
        async def _boom(*a, **k):
            raise RuntimeError("imap down")

        m.async_login_via_imap = _boom
        bundle["api"].cidpsso_token = "old-tok"
        try:
            asyncio.run(_FakeCoord.instance.async_request_refresh())
        except ConfigEntryAuthFailed:
            pass
        else:
            raise AssertionError("expected ConfigEntryAuthFailed after failed auto-reauth")

        # Missing email returns False cleanly.
        entry.data.pop("email")
        assert asyncio.run(bundle["auto_reauth"]("old-tok")) is False

        # Service call when auto_reauth fails starts HA manual reauth.
        reauths = []
        hass.config_entries.async_get_entry = lambda eid: types.SimpleNamespace(
            async_start_reauth=lambda h: reauths.append(eid))
        bundle["api"].cidpsso_token = "tok-2"
        try:
            asyncio.run(registered["fire_control"](types.SimpleNamespace(
                data={"service_id": "RDL_2", "command": "start", "params": [], "latest": False},
            )))
        except HomeAssistantError:
            pass
        else:
            raise AssertionError("expected HomeAssistantError")
        assert reauths == ["e1"]
    finally:
        m.GeelyApi = orig_geely_api
        m.DataUpdateCoordinator = orig_coord
        m.er = orig_er
        m.ir = orig_ir
        m.dr = orig_dr
        m.async_register_admin_service = orig_admin
        m.async_login_via_imap = orig_imap_login
        if orig_forward is None:
            delattr(hass.config_entries, "async_forward_entry_setups")


def test_init_auto_reauth_returns_false_for_zeekr_platform():
    """Coverage for the defensive zeekr guard inside _try_auto_reauth."""
    m = _init_mod()
    const = load("const")
    zeekr_client = load("zeekr_client")
    entry = types.SimpleNamespace(
        entry_id="z1",
        data={
            const.CONF_PLATFORM: const.PLATFORM_ZEEKR,
            const.CONF_VIN: FAKE_VIN,
            const.CONF_USER_ID: "u1",
            const.CONF_ZEEKR_ACCESS_TOKEN: "at",
            const.CONF_ZEEKR_ENC_VIN: "xv",
            const.CONF_IMAP_ENTRY_ID: IMAP_ID,
        },
        options={},
        async_on_unload=lambda fn: fn,
        add_update_listener=lambda fn: (lambda: None),
    )

    class _FakeZeekrAdapter:
        def __init__(self, **kw):
            self.enc_vin = "xv"
            self.vin = FAKE_VIN

        def without_secrets(self, x):
            return str(x)

        def vehicle_status(self):
            return {"code": 1000, "data": {"vehicleStatus": {}}}

        def fetch_capabilities(self):
            return []

    class _FakeCoord:
        def __init__(self, hass, logger, *, name, config_entry, update_method, update_interval):
            self.data = None
            self._m = update_method
            self.update_interval = update_interval
            self.geely_status_success = False
            self.geely_last_successful_contact = None

        async def async_config_entry_first_refresh(self):
            self.data = await self._m()

    hass = _hass([])
    hass.services = types.SimpleNamespace(has_service=lambda d, n: True)
    hass.config_entries.async_forward_entry_setups = lambda e, p: asyncio.sleep(0)
    orig_za, orig_lrp, orig_c = m.ZeekrAdapter, m.load_region_profile, m.DataUpdateCoordinator
    orig_er, orig_ir, orig_dr = m.er, m.ir, m.dr
    try:
        m.ZeekrAdapter = _FakeZeekrAdapter
        m.load_region_profile = lambda *a: types.SimpleNamespace(name="SEA")
        m.DataUpdateCoordinator = _FakeCoord
        m.er = types.SimpleNamespace(
            async_get=lambda h: types.SimpleNamespace(entities={}),
            async_entries_for_config_entry=lambda r, eid: [],
        )
        m.ir = types.SimpleNamespace(
            async_create_issue=lambda *a, **k: None,
            async_delete_issue=lambda *a, **k: None,
        )
        m.dr = types.SimpleNamespace(
            async_get=lambda h: types.SimpleNamespace(async_get_device=lambda **k: None),
        )
        assert asyncio.run(m.async_setup_entry(hass, entry)) is True
        bundle = hass.data[const.DOMAIN]["z1"]
        assert asyncio.run(bundle["auto_reauth"]("anything")) is False
    finally:
        m.ZeekrAdapter, m.load_region_profile, m.DataUpdateCoordinator = orig_za, orig_lrp, orig_c
        m.er, m.ir, m.dr = orig_er, orig_ir, orig_dr


# -------------------------------------------- config_flow & options flow tests ---

def _flow_with_imap(imap_entries=None):
    _ha()
    cf = load("config_flow")
    flow = cf.GeelyIntlConfigFlow()
    hass = _hass(imap_entries or [_imap_entry()])
    flow.hass = hass
    flow.async_set_unique_id = lambda uid: asyncio.sleep(0)
    flow._abort_if_unique_id_configured = lambda: None
    flow.async_show_form = lambda **kw: {"type": "form", **kw}
    flow.async_abort = lambda **kw: {"type": "abort", **kw}
    flow.async_create_entry = lambda **kw: {"type": "create_entry", **kw}
    return cf, flow


def test_config_flow_imap_auto_setup_and_fallbacks():
    cf, flow = _flow_with_imap()
    const = load("const")

    # Initial form shows imap_entry_id dropdown.
    form = asyncio.run(flow.async_step_user(None))
    assert const.CONF_IMAP_ENTRY_ID in {str(k) for k in form["data_schema"].schema}

    # 1. Happy path: IMAP returns token -> skips code step and creates entry.
    async def _ok_imap(*a, **k):
        return "tok-auto", USER_ID

    orig_imap_login = cf.async_login_via_imap
    orig_lv = cf.geely_api.list_vehicles
    orig_prov = cf.geely_api.provision_user_cert
    try:
        cf.async_login_via_imap = _ok_imap
        cf.geely_api.list_vehicles = lambda *a, **k: [{
            "vin": FAKE_VIN, "nickname": "My EX5", "modelCode": "E245-J1",
            "tspInfo": [{"serviceRegion": "EU"}],
        }]
        cf.geely_api.provision_user_cert = lambda **kw: None
        res = asyncio.run(flow.async_step_user({
            "email": EMAIL, "country_code": "US", "pressure_unit": "psi",
            "poll_mode": "normal", const.CONF_IMAP_ENTRY_ID: IMAP_ID,
        }))
        assert res["type"] == "create_entry"
        assert res["data"][const.CONF_IMAP_ENTRY_ID] == IMAP_ID

        # 2. Error branches in async_step_legacy when IMAP fails.
        for exc, step_id, err_key in (
            (cf.ImapCaptchaUnreachableError("blocked"), "user", "captcha_unreachable"),
            (cf.ImapSendError("send failed"), "user", "send_code_failed"),
            (cf.ImapConfigMissingError("missing"), "user", "send_code_failed"),
            (cf.ImapReauthError("timed out"), "code", "imap_code_timeout"),
        ):
            _, f2 = _flow_with_imap()

            async def _fail_imap(*a, _exc=exc, **k):
                raise _exc

            cf.async_login_via_imap = _fail_imap
            r2 = asyncio.run(f2.async_step_user({
                "email": EMAIL, "country_code": "US", "pressure_unit": "psi",
                "poll_mode": "normal", const.CONF_IMAP_ENTRY_ID: IMAP_ID,
            }))
            assert r2["type"] == "form" and r2["step_id"] == step_id
            assert r2["errors"]["base"] == err_key
            if step_id == "code":
                assert f2._code_until > 0

        # 3. Post-login vehicle failure after IMAP login falls back to code step with not_on_this_backend.
        _, f3 = _flow_with_imap()
        cf.async_login_via_imap = _ok_imap
        cf.geely_api.list_vehicles = lambda *a, **k: []
        r3 = asyncio.run(f3.async_step_user({
            "email": EMAIL, "country_code": "US", "pressure_unit": "psi",
            "poll_mode": "normal", const.CONF_IMAP_ENTRY_ID: IMAP_ID,
        }))
        assert r3["type"] == "form" and r3["step_id"] == "code"
        assert r3["errors"]["base"] == "not_on_this_backend"
        assert f3._code_until > 0

        # 4. Reauth with IMAP touched updates data and syncs existing option key.
        _, f4 = _flow_with_imap()
        cf.async_login_via_imap = _ok_imap
        cf.geely_api.list_vehicles = lambda *a, **k: [{
            "vin": FAKE_VIN, "nickname": "My EX5", "modelCode": "E245-J1",
            "tspInfo": [{"serviceRegion": "EU"}],
        }]
        reauth_entry = types.SimpleNamespace(
            entry_id="e1",
            data={
                "vin": FAKE_VIN, "email": EMAIL, "user_id": USER_ID,
                "cidpsso_token": "old", "device_id": "d", "cert_path": "/c", "key_path": "/k",
                "device_idfa": "A", "device_idfv": "V",
            },
            options={const.CONF_IMAP_ENTRY_ID: "old-imap"},
        )
        f4._reauth_entry = reauth_entry
        r4 = asyncio.run(f4.async_step_user({
            "email": EMAIL, "country_code": "US", "pressure_unit": "psi",
            "poll_mode": "normal", const.CONF_IMAP_ENTRY_ID: IMAP_ID,
        }))
        assert r4["type"] == "abort" and r4["reason"] == "reauth_successful"
        assert reauth_entry.data[const.CONF_IMAP_ENTRY_ID] == IMAP_ID
        assert reauth_entry.options[const.CONF_IMAP_ENTRY_ID] == IMAP_ID
    finally:
        cf.async_login_via_imap = orig_imap_login
        cf.geely_api.list_vehicles = orig_lv
        cf.geely_api.provision_user_cert = orig_prov


def test_legacy_options_flow_imap_fields_labels_and_regex_validation():
    cf, flow = _flow_with_imap()
    const = load("const")
    with open(os.path.join(PKG, "strings.json"), encoding="utf-8") as fh:
        labels = json.load(fh)["options"]["step"]["init"]["data"]

    entry = types.SimpleNamespace(
        entry_id="e1",
        data={"poll_mode": "normal", "pressure_unit": "psi"},
        options={const.CONF_IMAP_OTP_REGEX: r"code:\s*(\d{6})"},
    )
    opts = cf.GeelyIntlOptionsFlow()
    opts.handler = entry.entry_id
    flow.hass.config_entries.async_get_known_entry = lambda _id: entry
    opts.hass = flow.hass
    opts.async_show_form = flow.async_show_form
    opts.async_create_entry = flow.async_create_entry

    form = asyncio.run(opts.async_step_init(None))
    fields = {str(k) for k in form["data_schema"].schema}
    for expected in (
        const.CONF_IMAP_ENTRY_ID,
        const.CONF_IMAP_REAUTH_RETRIES,
        const.CONF_IMAP_FILTER,
        const.CONF_IMAP_OTP_REGEX,
    ):
        assert expected in fields
    assert not fields - set(labels), f"missing strings.json label for {sorted(fields - set(labels))}"

    # Check IMAP timeout keeps _code_until active so async_step_code won't bounce back.
    # (covered below in assertions)
    # Invalid regex re-shows form with field error and preserves beta_features choice.
    bad = asyncio.run(opts.async_step_init({
        "poll_mode": "normal",
        "pressure_unit": "psi",
        const.CONF_IMAP_ENTRY_ID: IMAP_ID,
        const.CONF_IMAP_REAUTH_RETRIES: 4,
        const.CONF_IMAP_OTP_REGEX: "[broken",
        const.CONF_BETA_FEATURES: True,
    }))
    assert bad["type"] == "form"
    assert bad["errors"][const.CONF_IMAP_OTP_REGEX] == "invalid_regex"
    beta_field = next(k for k in bad["data_schema"].schema
                      if str(k) == const.CONF_BETA_FEATURES)
    assert beta_field.default() is True

    # Fresh entry with empty options shows empty suggested regex and default filter.
    entry.options = {}
    fresh_form = asyncio.run(opts.async_step_init(None))
    regex_field = next(k for k in fresh_form["data_schema"].schema
                       if str(k) == const.CONF_IMAP_OTP_REGEX)
    assert regex_field.description == {"suggested_value": ""}

    # Emptying optional filter/regex stores "" so explicit override disables filter / uses default regex.
    ok = asyncio.run(opts.async_step_init({
        "poll_mode": "normal",
        "pressure_unit": "psi",
        const.CONF_IMAP_ENTRY_ID: IMAP_ID,
        const.CONF_IMAP_REAUTH_RETRIES: 4,
    }))
    assert ok["type"] == "create_entry"
    assert ok["data"][const.CONF_IMAP_FILTER] == ""
    assert ok["data"][const.CONF_IMAP_OTP_REGEX] == ""
