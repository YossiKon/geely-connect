"""The setup flow itself.

Driven through the real ConfigFlow class with the network calls stubbed, so
these exercise the actual branch logic rather than a copy of it. The guards on
identifiers live in test_config_flow_guards.py.
"""
import asyncio
import json
import logging
import os

from conftest import FAKE_VIN, PKG, have_homeassistant, load
from run import skip

EMAIL = "owner@example.com"
OTHER_EMAIL = "someone.else@example.com"
TOKEN = "cidpsso-token"
USER_ID = "8817263412"


def _flow(monkey=None):
    """A ConfigFlow with hass stubbed and the API calls replaced."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    cf = load("config_flow")
    flow = cf.GeelyIntlConfigFlow()

    class _Entries:
        @staticmethod
        def async_entries(domain):
            return []

        @staticmethod
        def async_update_entry(entry, **kw):
            for k, v in kw.items():
                setattr(entry, k, v)

        @staticmethod
        async def async_reload(entry_id):
            return True

    class _Hass:
        config_entries = _Entries()

        class config:
            @staticmethod
            def path(p):
                return "/config/" + p

        @staticmethod
        async def async_add_executor_job(fn, *a):
            return fn(*a)

    flow.hass = _Hass()
    # Home Assistant fills these in; the stubs keep the flow self-contained.
    flow.async_set_unique_id = lambda uid: asyncio.sleep(0)
    flow._abort_if_unique_id_configured = lambda: None
    flow.async_show_form = lambda **kw: {"type": "form", **kw}
    flow.async_abort = lambda **kw: {"type": "abort", **kw}
    flow.async_create_entry = lambda **kw: {"type": "create_entry", **kw}
    return cf, flow


def _vehicle(vin=FAKE_VIN, **over):
    v = {"vin": vin, "nickname": "My EX5", "modelCode": "E245-J1",
         "tspInfo": [{"serviceRegion": "EU"}]}
    v.update(over)
    return v


# ------------------------------------------------------------ first step ---

def test_the_first_form_offers_the_expected_choices():
    cf, flow = _flow()
    res = asyncio.run(flow.async_step_user(None))
    assert res["type"] == "form" and res["step_id"] == "user"
    keys = {str(k) for k in res["data_schema"].schema}
    for expected in ("email", "country_code", "pressure_unit", "poll_mode"):
        assert expected in keys, f"{expected} missing from the setup form"


def _field(form, key):
    """The field of a form that asks for `key`."""
    schema = form["data_schema"].schema
    return schema[next(k for k in schema if str(k) == key)]


def _takes(field, value):
    """Whether a submit of `value` is accepted."""
    import voluptuous as vol
    try:
        return field(value) == value
    except vol.Invalid:
        return False


def test_the_country_and_poll_dropdowns_are_closed_lists():
    """Free text here is how a user gets stuck at the OTP step."""
    cf, flow = _flow()
    const = load("const")
    res = asyncio.run(flow.async_step_user(None))
    country = _field(res, "country_code")
    assert all(_takes(country, code) for code in const.SUPPORTED_COUNTRIES)
    assert not _takes(country, "UA") and not _takes(country, "Germany") and not _takes(country, "gb")
    for key, allowed in (("platform", ["legacy", "zeekr"]), ("poll_mode", list(const.POLL_PROFILES))):
        field = _field(res, key)
        # Worded by the browser, from selector.<key>.options of its language.
        assert field.config["options"] == allowed and field.config["translation_key"] == key, field.config
        assert all(_takes(field, value) for value in allowed), key
        assert not _takes(field, "weekly") and not _takes(field, allowed[0].upper()), key


def test_every_form_that_asks_shows_the_same_closed_lists():
    """The first form, the picker of a reconfiguration, Geely EM's own."""
    cf, flow = _flow()
    first = asyncio.run(flow.async_step_user(None))
    picker = asyncio.run(flow.async_step_platform(None))
    em = asyncio.run(flow.async_step_zeekr_login(None))
    assert _field(picker, "platform").config == _field(first, "platform").config
    assert _field(em, "poll_mode").config == _field(first, "poll_mode").config
    region = _field(em, "zeekr_region")
    assert region.config["translation_key"] == "zeekr_region" and _takes(region, "eu"), region.config
    for form in (first, em):
        assert _takes(_field(form, "country_code"), "AU") and not _takes(_field(form, "country_code"), "Australia")


def test_the_countries_are_named_and_sorted_by_home_assistant():
    """Grouped by backend, the list put Australia near the bottom, under the
    APAC group, and an Australian owner looking beside Austria didn't find it
    (#94): with no_sort it would be so again."""
    cf, flow = _flow()
    const = load("const")
    res = asyncio.run(flow.async_step_user(None))
    field = _field(res, "country_code")
    assert field.selector_type == "country" and not field.config.get("no_sort"), field.config
    assert field.config["countries"] == list(const.SUPPORTED_COUNTRIES), field.config


def test_a_failed_otp_send_re_renders_the_form_with_an_error():
    cf, flow = _flow()
    cf.geely_api.cidpsso_send_otp = lambda *a, **k: {"code": 500}
    res = asyncio.run(flow.async_step_user(
        {"email": EMAIL, "country_code": "GB", "pressure_unit": "psi",
         "poll_mode": "normal"}))
    assert res["type"] == "form"
    assert res["errors"]["base"] == "send_code_failed"


def test_an_unreachable_captcha_host_gets_its_own_error():
    """The generic "try again in a minute" on a network-level failure sent
    users into a useless retry loop (issue #5). The distinct key maps to a
    message naming the blocked host."""
    cf, flow = _flow()

    def _boom(*a, **k):
        raise cf.geely_api.GeelyCaptchaUnreachableError(
            "cannot reach https://captcha4.geely.com")

    cf.geely_api.cidpsso_send_otp = _boom
    res = asyncio.run(flow.async_step_user(
        {"email": EMAIL, "country_code": "GB", "pressure_unit": "psi",
         "poll_mode": "normal"}))
    assert res["type"] == "form"
    assert res["errors"]["base"] == "captcha_unreachable"


def test_the_form_is_prefilled_after_an_error():
    """The captcha behind the OTP send is unreliable, so retyping the address
    on every retry is the normal case. The two choices below it went back to
    their defaults unseen, and the entry was made with those."""
    cf, flow = _flow()
    cf.geely_api.cidpsso_send_otp = lambda *a, **k: {"code": 500}
    asyncio.run(flow.async_step_user(
        {"email": EMAIL, "country_code": "DE", "pressure_unit": "bar",
         "poll_mode": "manual"}))
    res = asyncio.run(flow.async_step_user(None))
    defaults = {str(k): k.default() for k in res["data_schema"].schema
                if hasattr(k, "default")}
    assert defaults.get("email") == EMAIL
    assert defaults.get("country_code") == "DE"
    assert defaults.get("pressure_unit") == "bar" and defaults.get("poll_mode") == "manual"


# ------------------------------------------------------------- the region ---

def test_an_unsupported_region_aborts_before_any_network_call():
    """Two independent guards produce `wrong_region`: this pre-check, and a
    GeelyRegionError from the server during provisioning. This test pins the
    first one, so it must assert that provisioning was never reached - checking
    only the abort reason passes even with this gate removed, because the
    server-side guard then produces the same answer.
    """
    cf, flow = _flow()
    called = []
    cf.geely_api.provision_user_cert = lambda **kw: called.append(kw)
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, USER_ID, TOKEN
    res = asyncio.run(flow._finish_with_vehicle(
        _vehicle(tspInfo=[{"serviceRegion": "SA"}])))
    assert res["type"] == "abort" and res["reason"] == "wrong_region"
    assert not called, (
        "setup contacted the certificate server for a region we have no "
        "credentials for, instead of stopping first"
    )


def test_a_server_side_region_rejection_also_aborts_cleanly():
    """The backend can disagree with the vehicle record, so 1501/1445 during
    provisioning must produce the same clear message, not a generic failure.
    The abort points at a log line that names the region detected; the error
    itself names only the server that refused, and a record that gives just a
    market no backend here knows (TR) falls back to another region's backend.
    A UAE record (AE, #105) no longer gets this far without its keys: see the
    next test."""
    cf, flow = _flow()

    def boom(**kw):
        raise cf.geely_api.GeelyRegionError("code 1501: geelyos verify error")

    cf.geely_api.provision_user_cert = boom
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, USER_ID, TOKEN
    lines = []

    class _Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = _Lines(level=logging.ERROR)
    cf._LOGGER.addHandler(handler)
    try:
        res = asyncio.run(flow._finish_with_vehicle(
            _vehicle(tspInfo=[], saleMarket="TR", tcamMarket="TR")))
    finally:
        cf._LOGGER.removeHandler(handler)
    assert res["type"] == "abort" and res["reason"] == "wrong_region"
    refused = [line for line in lines if "refused" in line]
    assert len(refused) == 1 and "region TR" in refused[0], lines
    assert "geelyos verify error" in refused[0], refused
    # The hint about local keys belongs to an area signed with them alone.
    assert "geely_region_keys.json" not in refused[0], refused
    # A record that names no region at all is not "detected as" the default.
    lines.clear()
    cf._LOGGER.addHandler(handler)
    try:
        asyncio.run(flow._finish_with_vehicle(_vehicle(tspInfo=[])))
    finally:
        cf._LOGGER.removeHandler(handler)
    refused = [line for line in lines if "refused" in line]
    assert len(refused) == 1, lines
    assert "names no region" in refused[0] and "detected" not in refused[0], refused
    assert "geely_region_keys.json" not in refused[0], refused


def _uae_flow(keys_file_content):
    """A flow whose Home Assistant config dir is a temp dir, holding the UAE
    keys file when given (#105)."""
    import json
    import os
    import tempfile

    cf, flow = _flow()
    root = tempfile.mkdtemp()
    if keys_file_content is not None:
        with open(os.path.join(root, "geely_region_keys.json"), "w") as f:
            f.write(json.dumps(keys_file_content) if isinstance(
                keys_file_content, dict) else keys_file_content)
    flow.hass.config = type("config", (), {
        "path": staticmethod(lambda p: os.path.join(root, p))})
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, USER_ID, TOKEN
    return cf, flow


_UAE_KEYS = {"region": "AE", "app_id": "FAKEAPPID01",
             "app_secret": "fakesecret0123456789abcdef"}


def _error_lines(cf, run):
    lines = []

    class _Lines(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = _Lines(level=logging.ERROR)
    cf._LOGGER.addHandler(handler)
    try:
        return run(), lines
    finally:
        cf._LOGGER.removeHandler(handler)


def test_a_uae_car_without_its_keys_stops_before_the_cert_server():
    """A UAE record names only its market, AE, and was signed for the EU,
    which answered 1501 (#105). Its app credentials are the owner's to
    supply; without the file - or with one that is invalid or for another
    area - setup stops with the region message before any certificate
    request, and the log line names the file and the doc, never a value."""
    for content in (None, "{not json", dict(_UAE_KEYS, region="SA"),
                    dict(_UAE_KEYS, cert_host="evil.example.com")):
        cf, flow = _uae_flow(content)
        called = []
        cf.geely_api.provision_user_cert = lambda **kw: called.append(kw)
        res, lines = _error_lines(cf, lambda: asyncio.run(flow._finish_with_vehicle(
            _vehicle(tspInfo=[], saleMarket="AE", tcamMarket="AE"))))
        assert res["type"] == "abort" and res["reason"] == "wrong_region", content
        assert not called, ("contacted a cert server without the area's keys", content)
        said = [line for line in lines if "AE region" in line]
        assert len(said) == 1 and "geely_region_keys.json" in said[0], lines
        if content is None:
            assert "docs/LOCAL-REGION-KEYS.md" in said[0], said
        for value in ("FAKEAPPID01", "fakesecret0123456789abcdef", FAKE_VIN):
            assert value not in said[0], said


def test_a_uae_car_with_its_keys_is_provisioned_against_the_uae_servers():
    """With the owner's file, the certificate is requested from the UAE cert
    server, signed with the file's app id and secret; the entry records the
    area and nothing of the file, so every later start reads it again."""
    cf, flow = _uae_flow(_UAE_KEYS)
    const = load("const")
    seen = {}
    cf.geely_api.provision_user_cert = lambda **kw: seen.update(kw)
    res = asyncio.run(flow._finish_with_vehicle(
        _vehicle(tspInfo=[], saleMarket="AE", tcamMarket="AE")))
    assert res["type"] == "create_entry", res
    assert seen["cert_host"] == const.LOCAL_KEY_REGIONS["AE"]["cert_host"]
    assert seen["app_id"] == "FAKEAPPID01"
    assert seen["app_secret"] == "fakesecret0123456789abcdef"
    data = res["data"]
    assert data["region"] == "AE"
    flat = repr(data) + repr(res.get("options"))
    for value in ("FAKEAPPID01", "fakesecret0123456789abcdef"):
        assert value not in flat, "a local key was written into the entry"


def test_a_uae_refusal_points_at_the_keys_in_the_file():
    """With the owner's keys, a 1445 or 1501 comes from the UAE cert server
    itself, so a typo in the file is the likeliest cause: the log line says
    to check app_id and app_secret there, and still carries neither."""
    cf, flow = _uae_flow(_UAE_KEYS)

    def refuse(**kw):
        raise cf.geely_api.GeelyRegionError("code 1445: signature error")

    cf.geely_api.provision_user_cert = refuse
    res, lines = _error_lines(cf, lambda: asyncio.run(flow._finish_with_vehicle(
        _vehicle(tspInfo=[], saleMarket="AE", tcamMarket="AE"))))
    assert res["type"] == "abort" and res["reason"] == "wrong_region"
    refused = [line for line in lines if "refused" in line]
    assert len(refused) == 1, lines
    assert "region AE" in refused[0] and "geely_region_keys.json" in refused[0], refused
    assert "app_id and app_secret" in refused[0], refused
    for value in ("FAKEAPPID01", "fakesecret0123456789abcdef"):
        assert value not in refused[0], refused


def test_a_provisioning_failure_is_reported_as_such():
    cf, flow = _flow()

    def boom(**kw):
        raise RuntimeError("TLS handshake failed")

    cf.geely_api.provision_user_cert = boom
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, USER_ID, TOKEN
    res = asyncio.run(flow._finish_with_vehicle(_vehicle()))
    assert res["type"] == "abort" and res["reason"] == "cert_failed"


def test_a_successful_setup_creates_the_entry_with_the_expected_data():
    cf, flow = _flow()
    cf.geely_api.provision_user_cert = lambda **kw: None
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, USER_ID, TOKEN
    flow._pressure_unit, flow._poll_mode = "bar", "manual"
    flow._idfa, flow._idfv = "A", "V"
    res = asyncio.run(flow._finish_with_vehicle(_vehicle()))
    assert res["type"] == "create_entry"
    data = res["data"]
    assert data["vin"] == FAKE_VIN
    assert data["email"] == EMAIL
    assert data["region"] == "EU"
    assert data["pressure_unit"] == "bar"
    assert data["poll_mode"] == "manual"
    # the fingerprint must be carried, or the next login logs the phone out
    assert data["device_idfa"] == "A" and data["device_idfv"] == "V"


def test_a_malformed_vin_stops_setup_instead_of_reaching_the_filesystem():
    cf, flow = _flow()
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, USER_ID, TOKEN
    res = asyncio.run(flow._finish_with_vehicle(_vehicle(vin="../../etc/passwd")))
    assert res["type"] == "abort" and res["reason"] == "unknown"


def test_a_malformed_user_id_stops_setup():
    cf, flow = _flow()
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, "../evil", TOKEN
    res = asyncio.run(flow._finish_with_vehicle(_vehicle()))
    assert res["type"] == "abort" and res["reason"] == "unknown"


# ------------------------------------------------------------- the reauth ---

class _Entry:
    def __init__(self, email=EMAIL):
        self.entry_id = "e1"
        self.version = 6
        # A real legacy entry always carries the three provisioned
        # credentials - they are written when it is created, and a re-auth
        # that finds them missing now re-provisions rather than writing a
        # token into an entry that cannot set up (#81).
        self.data = {"vin": FAKE_VIN, "email": email, "user_id": USER_ID,
                     "cidpsso_token": "old-token", "device_idfa": "A",
                     "device_idfv": "V", "device_id": "dev-1",
                     "cert_path": "/c/cert.pem", "key_path": "/c/key.pem"}
        self.options: dict = {}


def test_reauth_with_a_different_account_is_refused():
    """The entry's unique_id is email:vin and is not recomputed here, so this
    would leave it labelled with one address while operating as another."""
    cf, flow = _flow()
    flow._reauth_entry = _Entry(email=EMAIL)
    flow._email, flow._user_id, flow._cidpsso_token = OTHER_EMAIL, USER_ID, "new"
    res = asyncio.run(flow._finish_with_vehicle(_vehicle()))
    assert res["type"] == "abort"
    assert res["reason"] == "reauth_account_mismatch"


def test_reauth_with_the_same_account_refreshes_the_token():
    cf, flow = _flow()
    entry = _Entry(email=EMAIL)
    # The old token's session pair, as a poll keeps it (#101).
    entry.data.update(access_token="old-jwt", refresh_token="old-rt",
                      session_user_id="old-uid")
    flow._reauth_entry = entry
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, USER_ID, "new-token"
    flow._idfa, flow._idfv = "A", "V"
    res = asyncio.run(flow._finish_with_vehicle(_vehicle()))
    assert res["type"] == "abort" and res["reason"] == "reauth_successful"
    assert entry.data["cidpsso_token"] == "new-token"
    for kept in ("access_token", "refresh_token", "session_user_id"):
        assert kept not in entry.data, "the new login starts its own session"


def test_reauth_email_comparison_ignores_case_and_whitespace():
    cf, flow = _flow()
    entry = _Entry(email="Owner@Example.com")
    flow._reauth_entry = entry
    flow._email, flow._user_id, flow._cidpsso_token = "owner@example.com", USER_ID, "new"
    flow._idfa, flow._idfv = "A", "V"
    res = asyncio.run(flow._finish_with_vehicle(_vehicle()))
    assert res["reason"] == "reauth_successful", "same account rejected on case alone"


def test_reauth_preserves_the_install_fingerprint():
    """Losing idfa/idfv makes the next login look like a new device, and Geely
    allows one session per account - it would sign the phone app out."""
    cf, flow = _flow()
    entry = _Entry()
    flow._reauth_entry = entry
    flow._email, flow._user_id, flow._cidpsso_token = EMAIL, USER_ID, "new"
    flow._idfa, flow._idfv = "A", "V"
    asyncio.run(flow._finish_with_vehicle(_vehicle()))
    assert entry.data["device_idfa"] == "A"
    assert entry.data["device_idfv"] == "V"


# ------------------------------------------------------------- the options ---

def test_the_options_form_can_change_polling_and_units_after_setup():
    cf, flow = _flow()
    const = load("const")

    class Entry:
        entry_id = "e1"
        data = {"poll_mode": "normal", "pressure_unit": "psi"}
        options: dict = {}

    entry = Entry()
    opts = cf.GeelyIntlOptionsFlow()
    # Since HA 2024.12 config_entry is a read-only property: it reads the id
    # from `handler` and looks the entry up. That is exactly the pattern this
    # flow relies on, so drive it the same way the framework does.
    opts.handler = entry.entry_id
    flow.hass.config_entries.async_get_known_entry = lambda _id: entry
    opts.hass = flow.hass
    opts.async_show_form = flow.async_show_form
    res = asyncio.run(opts.async_step_init(None))
    keys = {str(k) for k in res["data_schema"].schema}
    assert "poll_mode" in keys and "pressure_unit" in keys
    field = _field(res, "poll_mode")
    assert field.config["options"] == list(const.POLL_PROFILES)
    assert field.config["translation_key"] == "poll_mode"


def test_manual_is_offered_in_the_options_not_only_at_setup():
    cf, flow = _flow()
    res = asyncio.run(flow.async_step_user(None))
    assert "manual" in _field(res, "poll_mode").config["options"]


def test_a_zeekr_entry_gets_the_x_vin_field_and_strips_it_on_save():
    """New-platform entries get the optional x-vin token field in the options
    form, and a pasted value is trimmed on save. A non-zeekr entry never sees
    the field, so the two are tested together."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    cf, flow = _flow()
    const = load("const")

    class Entry:
        entry_id = "z1"
        data = {"poll_mode": "normal", "pressure_unit": "psi",
                const.CONF_PLATFORM: const.PLATFORM_ZEEKR}
        options: dict = {}

    entry = Entry()
    opts = cf.GeelyIntlOptionsFlow()
    opts.handler = entry.entry_id
    flow.hass.config_entries.async_get_known_entry = lambda _id: entry
    opts.hass = flow.hass
    opts.async_show_form = flow.async_show_form
    opts.async_create_entry = lambda **kw: {"type": "create_entry", **kw}

    # The field appears for a zeekr entry (line that builds `extra`).
    res = asyncio.run(opts.async_step_init(None))
    keys = {str(k) for k in res["data_schema"].schema}
    assert const.CONF_ZEEKR_ENC_VIN in keys, keys

    # And a pasted value is stripped on save.
    saved = asyncio.run(opts.async_step_init({
        "poll_mode": "normal", "pressure_unit": "psi",
        const.CONF_ZEEKR_ENC_VIN: "  TOKEN==  "}))
    assert saved["data"][const.CONF_ZEEKR_ENC_VIN] == "TOKEN=="

    # Not only at the ends. A token copied from a wrapped line carries the
    # break, and a one-line field can turn it into a space in the middle -
    # which was saved and sent as it stood.
    for pasted in ("TOK EN==", "TOK\nEN==", " TOK\r\n  EN==\t"):
        saved = asyncio.run(opts.async_step_init({
            "poll_mode": "normal", "pressure_unit": "psi",
            const.CONF_ZEEKR_ENC_VIN: pasted}))
        assert saved["data"][const.CONF_ZEEKR_ENC_VIN] == "TOKEN==", repr(pasted)
    # An emptied field still clears the token.
    for emptied in ("", "   ", None):
        saved = asyncio.run(opts.async_step_init({
            "poll_mode": "normal", "pressure_unit": "psi",
            const.CONF_ZEEKR_ENC_VIN: emptied}))
        assert saved["data"][const.CONF_ZEEKR_ENC_VIN] == "", repr(emptied)


def test_every_field_of_the_options_form_has_a_label():
    """The battery size and the exterior temperature offset reached the form
    with no label in any language, so Configure showed their raw keys while
    the README sent owners looking for "Usable battery capacity (kWh)". The
    translations are held to strings.json elsewhere; this holds strings.json to
    the form."""
    cf, flow = _flow()
    const = load("const")
    with open(os.path.join(PKG, "strings.json"), encoding="utf-8") as fh:
        labels = json.load(fh)["options"]["step"]["init"]["data"]

    class Entry:
        entry_id = "z1"
        # A new-platform entry: its form is the widest, with the x-vin field.
        data = {"poll_mode": "normal", "pressure_unit": "psi",
                const.CONF_PLATFORM: const.PLATFORM_ZEEKR}
        options: dict = {}

    entry = Entry()
    opts = cf.GeelyIntlOptionsFlow()
    opts.handler = entry.entry_id
    flow.hass.config_entries.async_get_known_entry = lambda _id: entry
    opts.hass = flow.hass
    opts.async_show_form = flow.async_show_form
    fields = {str(k) for k in
              asyncio.run(opts.async_step_init(None))["data_schema"].schema}
    assert len(fields) >= 6, fields
    assert not fields - set(labels), f"no label for {sorted(fields - set(labels))}"


def test_an_emptied_x_vin_field_clears_the_override():
    """The form leaves an emptied optional field out of what it sends, and a
    default is then put back: with the token as the field's default, a pasted
    token could never be removed. Read from the entry data as well, the token
    derived at setup was saved back on every visit as an override."""
    cf, flow = _flow()
    import voluptuous as vol
    const = load("const")

    class Entry:
        entry_id = "z1"
        data = {"poll_mode": "normal", "pressure_unit": "psi",
                const.CONF_PLATFORM: const.PLATFORM_ZEEKR,
                const.CONF_ZEEKR_ENC_VIN: "DERIVED=="}
        options = {const.CONF_ZEEKR_ENC_VIN: "PASTED=="}

    entry = Entry()
    opts = cf.GeelyIntlOptionsFlow()
    opts.handler = entry.entry_id
    flow.hass.config_entries.async_get_known_entry = lambda _id: entry
    opts.hass = flow.hass
    opts.async_show_form = flow.async_show_form
    opts.async_create_entry = lambda **kw: {"type": "create_entry", **kw}

    def x_vin_field():
        schema = asyncio.run(opts.async_step_init(None))["data_schema"]
        return schema, next(k for k in schema.schema
                            if str(k) == const.CONF_ZEEKR_ENC_VIN)

    schema, field = x_vin_field()
    assert field.default is vol.UNDEFINED, "a default comes back when emptied"
    assert field.description == {"suggested_value": "PASTED=="}
    # What the form sends once the owner has emptied the field: no key at all.
    sent = schema({"poll_mode": "normal", "pressure_unit": "psi"})
    assert const.CONF_ZEEKR_ENC_VIN not in sent, sent
    saved = asyncio.run(opts.async_step_init(sent))
    assert saved["data"][const.CONF_ZEEKR_ENC_VIN] == "", saved

    # An entry whose only token is the derived one is offered an empty field,
    # so saving the form leaves that token where it is rather than turning it
    # into an override.
    entry.options = {}
    _schema, field = x_vin_field()
    assert field.description == {"suggested_value": ""}
