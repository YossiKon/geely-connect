"""The parts of the setup flow test_config_flow.py leaves untouched.

The OTP/code step branches, the vehicle picker, the re-auth entry point and
the options flow, driven through the real classes with the network calls
stubbed - the same harness pattern as test_config_flow.py.
"""
import asyncio
import glob
import hashlib
import json
import logging
import os
import time
import types
from unittest.mock import patch

from conftest import FAKE_VIN, PKG, have_homeassistant, load, picker_key
from run import skip

EMAIL = "owner@example.com"
USER_ID = "8817263412"
# A second obviously-fake VIN for the multi-car account tests.
FAKE_VIN_2 = "L6T00000000000001"


def _flow(entries=None):
    """A ConfigFlow with hass stubbed and the API calls replaced.

    `entries` seeds hass.config_entries.async_entries(), so a test can
    pretend some vehicles are already configured.
    """
    if not have_homeassistant():
        skip("homeassistant not installed")
    cf = load("config_flow")
    flow = cf.GeelyIntlConfigFlow()

    existing = list(entries or [])

    class _Entries:
        @staticmethod
        def async_entries(domain):
            return existing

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


def _prime(flow):
    """The state async_step_user would have left behind."""
    flow._code_until = float("inf")
    flow._email = EMAIL
    flow._country_code = "GB"
    flow._idfa, flow._idfv = "A", "V"


def _login_ok(token="tok-1", user_id=USER_ID):
    return {"code": 10000000, "data": {"token": token, "userId": user_id}}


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


USER_FORM = {"email": EMAIL, "country_code": "GB", "pressure_unit": "psi",
             "poll_mode": "normal"}


# ------------------------------------------------------------ first step ---

def test_a_successful_otp_send_advances_to_the_code_step():
    cf, flow = _flow()
    cf.geely_api.cidpsso_send_otp = lambda *a, **k: {"code": 10000000}
    res = asyncio.run(flow.async_step_user(dict(USER_FORM)))
    assert res["type"] == "form" and res["step_id"] == "code"
    # the code form tells the user which inbox to check
    assert res["description_placeholders"] == {"email": EMAIL}
    assert {str(k) for k in res["data_schema"].schema} == {"code"}


def test_a_network_error_sending_the_otp_reads_as_send_code_failed():
    """The captcha-unreachable case has its own key; every other exception
    must fall back to the generic one, not escape the flow."""
    cf, flow = _flow()

    def _boom(*a, **k):
        raise RuntimeError("connection reset")

    cf.geely_api.cidpsso_send_otp = _boom
    res = asyncio.run(flow.async_step_user(dict(USER_FORM)))
    assert res["type"] == "form" and res["step_id"] == "user"
    assert res["errors"]["base"] == "send_code_failed"


def test_reauth_reuses_the_stored_install_fingerprint_for_the_otp():
    """Geely allows one session per install fingerprint; minting a fresh one
    on re-auth would log the phone app out."""
    cf, flow = _flow()
    captured = {}

    def _send(email, country, idfa=None, idfv=None):
        captured.update(idfa=idfa, idfv=idfv)
        return {"code": 10000000}

    cf.geely_api.cidpsso_send_otp = _send
    flow._reauth_entry = _Entry()
    res = asyncio.run(flow.async_step_user(dict(USER_FORM)))
    assert res["step_id"] == "code"
    assert captured == {"idfa": "A", "idfv": "V"}, (
        "re-auth generated a new fingerprint instead of reusing the entry's"
    )


def test_reauth_with_another_address_stops_before_a_code_is_sent():
    """It was turned away with the code in hand, after a captcha and a mail.
    The form comes back with the entry's address and says so: an abort would
    take the prompt away over a slip in typing. The entry's own address goes
    on, in any letter case, and an entry that holds none takes any."""
    asked = []

    def _reauth(entry, email):
        cf, flow = _flow()
        cf.geely_api.cidpsso_send_otp = lambda email, *a, **k: (
            asked.append(email) or {"code": 10000000})
        flow._reauth_entry = entry
        return asyncio.run(flow.async_step_user(
            {**USER_FORM, "email": email, "country_code": "NZ"}))

    res = _reauth(_Entry(), "another@example.com")
    assert res["type"] == "form" and res["step_id"] == "user", res
    assert res["errors"] == {"email": "other_account"} and asked == [], (res, asked)
    given = {str(k): k.default() for k in res["data_schema"].schema}
    assert given["email"] == EMAIL and given["country_code"] == "NZ", given
    for entry, email in ((_Entry(), EMAIL.upper()), (_Entry(email=""), "any@example.com"),
                         (_Entry(email=None), "any@example.com")):
        res = _reauth(entry, email)
        assert res["step_id"] == "code" and asked.pop() == email and asked == [], (res, asked)


def test_the_reauth_entry_point_loads_the_entry_and_prefills_the_form():
    cf, flow = _flow()
    entry = _Entry()
    entry.data["country_code"] = "DE"
    flow.hass.config_entries.async_get_entry = \
        lambda eid: entry if eid == "e1" else None
    flow.context = {"entry_id": "e1", "source": "reauth"}
    res = asyncio.run(flow.async_step_reauth(dict(entry.data)))
    assert flow._reauth_entry is entry
    assert res["type"] == "form" and res["step_id"] == "user"
    defaults = {str(k): k.default() for k in res["data_schema"].schema
                if hasattr(k, "default")}
    assert defaults.get("email") == EMAIL
    assert defaults.get("country_code") == "DE"


def test_the_new_platform_s_form_begins_with_what_the_first_one_was_told():
    """Both ask for the address, the country, the unit and the polling. The
    second had its own defaults there: the address was to be typed again, and
    a country, a unit and a mode chosen a moment ago were back at theirs."""
    said = {"email": EMAIL, "country_code": "AU", "pressure_unit": "kPa", "poll_mode": "eco"}

    def given(res):
        assert res["type"] == "form" and res["step_id"] == "zeekr_login", res
        return {str(k): k.default() for k in res["data_schema"].schema if callable(k.default)}

    cf, flow = _flow()
    got = given(asyncio.run(flow.async_step_user({**said, "platform": "zeekr"})))
    assert {k: got[k] for k in said} == said and "password" not in got, got

    # After an error, what the second one was told.
    def unreachable(*a):
        raise OSError("no route")

    again = {**said, "email": "new@example.com", "country_code": "NZ"}
    with patch.object(cf, "_zeekr_login_password", unreachable):
        res = asyncio.run(flow.async_step_zeekr_login({**again, "password": "x"}))
    assert res["errors"] == {"base": "network_unreachable"} and {k: given(res)[k] for k in said} == again, res

    # In a re-authentication the entry's own address, the only one taken there,
    # and the country as the first form left it.
    cf, flow = _flow()
    flow._reauth_entry = _Entry()
    flow._reauth_entry.data["country_code"] = "GB"
    got = given(asyncio.run(flow.async_step_user({**said, "email": "new@example.com", "platform": "zeekr"})))
    assert (got["email"], got["country_code"]) == (EMAIL, "AU"), got
    # Reconfigure asks for the platform alone: both are the entry's there.
    cf, flow = _flow()
    flow._reauth_entry = _Entry()
    flow._reauth_entry.data["country_code"] = "GB"
    got = given(asyncio.run(flow.async_step_platform({"platform": "zeekr"})))
    assert (got["email"], got["country_code"]) == (EMAIL, "GB"), got


def test_both_forms_begin_with_home_assistant_s_own_country():
    """GB stood there for everyone, in a list of forty-odd, and in the reports
    owners have posted it is on cars of the APAC and the American area too."""
    def begins(home, step, entry=None):
        cf, flow = _flow()
        flow.hass.config.country = home
        flow._reauth_entry = entry
        res = asyncio.run(getattr(flow, step)())
        return {str(k): k.default() for k in res["data_schema"].schema if callable(k.default)}["country_code"]

    none_held = _Entry()
    assert "country_code" not in none_held.data
    held = _Entry()
    held.data["country_code"] = "DE"
    for step in ("async_step_user", "async_step_zeekr_login"):
        assert begins("AU", step) == "AU", step
        assert begins(None, step) == begins("ZZ", step) == "GB", step
        assert begins("AU", step, held) == "DE" and begins("AU", step, none_held) == "GB", step


def test_a_re_authentication_asks_only_for_what_it_uses():
    """The unit and the polling mode stood in both platforms' forms too, at PSI
    and Normal or at what the setup had been told, whatever Configure had made
    of them since. What was chosen there mostly went nowhere."""
    asked = {}
    for step in ("async_step_user", "async_step_zeekr_login"):
        for entry in (None, _Entry()):
            cf, flow = _flow()
            flow._reauth_entry = entry
            res = asyncio.run(getattr(flow, step)())
            asked[step, entry is None] = [str(k) for k in res["data_schema"].schema]
        both = asked[step, True]
        assert both[-2:] == ["pressure_unit", "poll_mode"] and asked[step, False] == both[:-2], asked
    # It signs in without the two and leaves them as they are.
    cf, flow = _flow()
    flow._reauth_entry = entry = _Entry()
    entry.data.update(country_code="GB", pressure_unit="bar", poll_mode="live")
    cf.geely_api.cidpsso_send_otp = lambda *a, **k: {"code": 10000000}
    _one_sign_in(cf, [[_vehicle()]])
    res = asyncio.run(flow.async_step_user({"platform": "legacy", "email": EMAIL, "country_code": "GB"}))
    assert res["step_id"] == "code", res
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["reason"] == "reauth_successful" and entry.data["cidpsso_token"] == "tok-1", res
    assert [entry.data[k] for k in ("pressure_unit", "poll_mode")] == ["bar", "live"], entry.data


# ------------------------------------------------------------- code step ---

def test_the_code_form_renders_before_any_input():
    cf, flow = _flow()
    _prime(flow)
    res = asyncio.run(flow.async_step_code(None))
    assert res["type"] == "form" and res["step_id"] == "code"
    assert res["errors"] == {}


def _put_back(res):
    """The code a returned form holds already, None where its field is empty."""
    (field,) = res["data_schema"].schema
    given = getattr(field, "default", None)
    return given() if callable(given) else None


def test_a_login_that_got_no_answer_is_not_called_a_wrong_code():
    """A timeout, a refused certificate and an error page all read as "That
    code wasn't accepted. It may have expired", so a code nobody had looked
    at was thrown away for a new captcha and a new code. The code is back in
    its field, and the same one signs in once the server answers."""
    cf, flow = _flow()
    _prime(flow)
    sent = []

    def _login(email, code, country, **k):
        sent.append(code)
        if len(sent) == 1:
            raise RuntimeError("timeout")
        return _login_ok()

    cf.geely_api.cidpsso_login = _login
    cf.geely_api.list_vehicles = lambda *a, **k: [_vehicle()]
    cf.geely_api.provision_user_cert = lambda **kw: None
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "form" and res["step_id"] == "code"
    assert res["errors"] == {"base": "no_answer"} and _put_back(res) == "123456", res
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "create_entry" and sent == ["123456"] * 2, (res, sent)


def test_an_answer_that_is_not_the_logins_is_not_called_a_wrong_code():
    """A gateway's own error can be JSON too. An object of its own read as a
    refusal of the code, and one that is no object left the step as an
    exception. The log quotes the object, short, and names the rest by type."""
    for answer, said in (({"status": 503, "error": "Service Unavailable"}, "Service Unavailable"),
                         ({"error": "x" * 5000}, "x" * 1900), (None, "a NoneType, not an object"),
                         ([], "a list, not an object"), ("down", "a str, not an object"),
                         (7, "a int, not an object")):
        cf, flow = _flow()
        _prime(flow)
        cf.geely_api.cidpsso_login = lambda *a, **k: answer
        with patch.object(cf._LOGGER, "error") as error:
            res = asyncio.run(flow.async_step_code({"code": "123456"}))
        assert res["type"] == "form" and res["step_id"] == "code", res
        assert res["errors"] == {"base": "no_answer"} and _put_back(res) == "123456", res
        (call,) = error.call_args_list
        line = call.args[0] % call.args[1:]
        assert line.startswith("login: an answer that is not the login's: "), line
        assert said in line and len(line) < 2100 and "down" not in line, line


def test_a_long_refusal_is_cut_short_after_what_it_names_is_masked():
    """A cut through a value would leave a part of it that nothing masks."""
    cf, flow = _flow()
    most = cf.geely_api._QUOTE_MAX
    said = "{'code': 40001, 'authCode': '***redacted***', 'message': '"
    lead = "x" * (most - len(said) - 5)
    cf.geely_api.cidpsso_login = cf.geely_api.cidpsso_send_otp = lambda *a, **k: {
        "code": 40001, "authCode": "fake-auth-code-0001",
        "message": f"{lead}{EMAIL} {'y' * 5000}"}
    for step, given, errors, head in (
            (flow.async_step_user, dict(USER_FORM), {"base": "send_code_failed"},
             "OTP send response: "),
            (flow.async_step_code, {"code": "123456"}, {"code": "invalid_code"}, "login resp: ")):
        with patch.object(cf._LOGGER, "warning") as warning:
            res = asyncio.run(step(given))
        assert res["errors"] == errors, res
        (call,) = warning.call_args_list
        line = call.args[0] % call.args[1:]
        assert line.startswith(head + said + "xx") and line.endswith("xXXXXX..."), line
        assert len(line) == len(head) + most + 3, len(line)


def test_a_closed_form_that_said_to_start_again_opens_at_the_first_step():
    """Home Assistant keeps a re-authentication when its form is closed, and
    opens it again at the step it stood at: asked for its form with no input.
    That was the code step for good, with no way to a new code or to the
    other platform, which is what the form had told its owner to go for. Nor
    was there one where the mail never came: ten minutes on, a form opened
    again is the first one too."""
    refused = {"code": 40001}
    broken = {"code": 10000000, "data": "x"}
    for login, garage, said, step in (
            (refused, [], {"code": "invalid_code"}, "user"),
            (broken, [], {"base": "unknown"}, "user"),
            (_login_ok(), [_vehicle(vin="../../etc/passwd")], {"base": "unknown"}, "user"),
            (_login_ok(), [], {"base": "not_on_this_backend"}, "user"),
            (_login_ok(), None, {"base": "no_answer"}, "code"),
            (None, [], {"base": "no_answer"}, "code")):
        cf, flow = _flow()
        flow._reauth_entry = _Entry()
        sent = []
        cf.geely_api.cidpsso_send_otp = lambda *a, **k: sent.append(a) or {"code": 10000000}
        res = asyncio.run(flow.async_step_user(dict(USER_FORM)))
        assert res["step_id"] == "code" and res["errors"] == {}, res
        # Closed before anything was submitted: the code is on its way, for
        # ten minutes.
        now = time.monotonic()
        for later, opened in ((0, "code"), (580, "code"), (601, "user"), (700, "sent"),
                              (1270, "code"), (1301, "user")):
            with patch.object(cf.time, "monotonic", return_value=now + later):
                if opened == "sent":         # from there, another code: ten minutes more
                    res = asyncio.run(flow.async_step_user(dict(USER_FORM)))
                    assert res["step_id"] == "code" and sent.pop() and len(sent) == 1, res
                    continue
                assert asyncio.run(flow.async_step_code(None))["step_id"] == opened, later
        cf.geely_api.cidpsso_login = lambda *a, **k: login
        cf.geely_api.list_vehicles = lambda *a, **k: garage if garage is not None else 1 / 0
        res = asyncio.run(flow.async_step_code({"code": "123456"}))
        assert res["step_id"] == "code" and res["errors"] == said, (said, res)
        res = asyncio.run(flow.async_step_code(None))
        assert res["step_id"] == step and res["errors"] == {}, (said, res)
        if step == "user":
            given = {str(k): k.default() for k in res["data_schema"].schema}
            assert given["email"] == EMAIL and len(sent) == 1, (given, sent)
            # The new code's form is the code form again, until it is refused.
            asyncio.run(flow.async_step_user(dict(USER_FORM)))
            assert asyncio.run(flow.async_step_code(None))["step_id"] == "code"
            assert len(sent) == 2, sent


def test_a_code_to_submit_again_is_waited_for_like_a_new_one():
    """A form that asks for the same code once more is still there after it
    was closed, whatever came before: a refusal, or most of the ten
    minutes. Its session would be lost with it."""
    cf, flow = _flow()
    _prime(flow)
    codes, sessions = _one_sign_in(cf, [RuntimeError("504"), [_vehicle()]])
    codes.append("")                         # the login below is not the first
    cf.geely_api.cidpsso_login = lambda email, code, country, **k: (
        codes.append(code) or (_login_ok() if code == "123456" else {"code": 40001}))
    now = time.monotonic()
    with patch.object(cf.time, "monotonic", return_value=now + 590):
        res = asyncio.run(flow.async_step_code({"code": "999999"}))
        assert res["errors"] == {"code": "invalid_code"}, res
        res = asyncio.run(flow.async_step_code({"code": "123456"}))
        assert res["errors"] == {"base": "no_answer"}, res
    with patch.object(cf.time, "monotonic", return_value=now + 1100):
        assert asyncio.run(flow.async_step_code(None))["step_id"] == "code"
        res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "create_entry" and codes == ["", "999999", "123456"], (res, codes)


def test_a_code_send_answered_by_a_gateway_sent_nothing():
    """Its JSON has no code, so the form said that a mail was on its way."""
    for answer in ({"status": 503, "error": "Service Unavailable"}, {}, {"code": 0},
                   {"code": None, "message": "busy"}):
        cf, flow = _flow()
        cf.geely_api.cidpsso_send_otp = lambda *a, **k: answer
        res = asyncio.run(flow.async_step_user(dict(USER_FORM)))
        assert res["step_id"] == "user" and res["errors"] == {"base": "send_code_failed"}, res
    for answer in ({"success": True}, {"code": 10000000}):
        cf, flow = _flow()
        cf.geely_api.cidpsso_send_otp = lambda *a, **k: answer
        assert asyncio.run(flow.async_step_user(dict(USER_FORM)))["step_id"] == "code"


def test_a_new_code_starts_with_no_session():
    """An entry that holds no address takes any. A session held past a new
    code would take the first account's code again, and be written to the
    entry, though the code asked for is a second account's."""
    cf, flow = _flow()
    entry = _Entry(email="")
    flow._reauth_entry = entry
    cf.geely_api.cidpsso_send_otp = lambda *a, **k: {"code": 10000000}
    codes, sessions = _one_sign_in(cf, [[], [_vehicle()]])
    asyncio.run(flow.async_step_user({**USER_FORM, "email": "first@example.com"}))
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["errors"] == {"base": "not_on_this_backend"}, res
    assert asyncio.run(flow.async_step_code(None))["step_id"] == "user"
    asyncio.run(flow.async_step_user({**USER_FORM, "email": "second@example.com"}))
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["errors"] == {"code": "invalid_code"} and codes == ["123456"] * 2, (res, codes)
    assert len(sessions) == 1 and entry.data["cidpsso_token"] == "old-token", (sessions, entry.data)


def test_a_login_rejection_reads_as_invalid_code():
    """And the refused code is not put back in the field."""
    cf, flow = _flow()
    _prime(flow)
    cf.geely_api.cidpsso_login = lambda *a, **k: {"code": 40001}
    res = asyncio.run(flow.async_step_code({"code": "000000"}))
    assert res["type"] == "form" and res["step_id"] == "code"
    assert res["errors"] == {"code": "invalid_code"} and _put_back(res) is None, res


def test_a_code_is_sent_without_what_a_paste_or_a_keyboard_added_to_it():
    """A space, a hyphen, the marks a mail app sets round a number in
    right-to-left text, and digits of another script."""
    cf, flow = _flow()
    _prime(flow)
    sent = []
    cf.geely_api.cidpsso_login = lambda email, code, country, **k: (
        sent.append(code) or {"code": 40001})
    arabic = "".join(chr(0x660 + n) for n in range(1, 7))
    thai = "".join(chr(0xE50 + n) for n in range(1, 7))
    typed = ["123456", " 123456 ", "123 456", "123-456", "\u200f123456\u200e",
             "\u2067123456\u2069", "\u00a0123456", arabic, thai]
    for text in typed:
        asyncio.run(flow.async_step_code({"code": text}))
    assert sent == ["123456"] * len(typed), sent
    asyncio.run(flow.async_step_code({"code": "aB12c3"}))
    assert sent[-1] == "aB12c3", sent


def test_a_login_that_returns_no_token_errors_out():
    """The form sends its reader to the log, which had no word of it. The
    line says what is missing, not what is there."""
    for data, missing in (({}, "session token"), ({"userId": USER_ID}, "session token"),
                          ({"token": "tok-1"}, "user id"), (None, "session token"),
                          (["tok-1"], "session token"), ("tok-1", "session token")):
        cf, flow = _flow()
        _prime(flow)
        cf.geely_api.cidpsso_login = lambda *a, **k: {"code": 10000000, "data": data}
        with patch.object(cf._LOGGER, "error") as error:
            res = asyncio.run(flow.async_step_code({"code": "123456"}))
        assert res["type"] == "form" and res["step_id"] == "code"
        assert res["errors"] == {"base": "unknown"}, res
        (call,) = error.call_args_list
        assert call.args[0] % call.args[1:] == (
            f"the login was accepted, but its answer held no {missing}"), call


def test_a_malformed_user_id_from_login_is_refused():
    """The user_id is interpolated into request paths, so a server response
    outside the strict identifier charset must stop the flow here."""
    cf, flow = _flow()
    _prime(flow)
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok(user_id="../evil")
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "form" and res["step_id"] == "code"
    assert res["errors"]["base"] == "unknown"


def _one_sign_in(cf, garage):
    """A login that takes a code once, and a garage that answers what
    `garage` holds, in turn. Returns the codes sent and the sessions the
    garage was read with."""
    codes, sessions = [], []

    def _login(email, code, country, **k):
        codes.append(code)
        return _login_ok() if codes == ["123456"] else {"code": 40001}

    def _list(token, user_id, *a, **k):
        # What each list answered is for a default install to show.
        assert k["empty_level"] == logging.WARNING, k
        sessions.append((token, user_id))
        answer = garage[len(sessions) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    cf.geely_api.cidpsso_login = _login
    cf.geely_api.list_vehicles = _list
    cf.geely_api.provision_user_cert = lambda **kw: None
    return codes, sessions


def test_a_garage_that_was_not_read_is_read_again_with_the_same_session():
    """It read as "no vehicles were found", and the same code sent again as a
    wrong one: a code signs in once. The session it opened is still held."""
    cf, flow = _flow()
    _prime(flow)
    codes, sessions = _one_sign_in(cf, [RuntimeError("504"), RuntimeError("504"), [_vehicle()]])
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "form" and res["step_id"] == "code"
    assert res["errors"] == {"base": "no_answer"} and _put_back(res) == "123456", res
    # Another code is another sign-in, refused here; the first is still good,
    # and is the one put back.
    res = asyncio.run(flow.async_step_code({"code": "654321"}))
    assert res["errors"] == {"code": "invalid_code"}, res
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["errors"] == {"base": "no_answer"} and _put_back(res) == "123456", res
    res = asyncio.run(flow.async_step_code({"code": " 123456"}))
    assert res["type"] == "create_entry", res
    assert codes == ["123456", "654321"], codes
    assert sessions == [("tok-1", USER_ID)] * 3, sessions
    assert res["data"]["cidpsso_token"] == "tok-1" and res["data"]["user_id"] == USER_ID


def test_a_session_the_garage_refused_is_not_held():
    """The same code is then sent again, and refused as spent: the form says
    how to get another. Held, the dead session would be asked for ever. One
    refused in the submit that opened it has not run out: that reads as an
    account whose car is elsewhere, or its owner would go round for new
    codes and never hear of the other platform."""
    cf, flow = _flow()
    _prime(flow)
    refusal = cf.geely_api.GeelyAuthError("refused")
    codes, sessions = _one_sign_in(cf, [RuntimeError("504"), refusal])
    for n, said in ((1, "): 504"), (2, "): refused")):
        with patch.object(load("helpers"), "_error_kind", return_value="K"), \
                patch.object(cf._LOGGER, "error") as error:
            res = asyncio.run(flow.async_step_code({"code": "123456"}))
        assert res["errors"] == {"base": "no_answer"} and _put_back(res) == "123456", res
        assert codes == ["123456"] and len(sessions) == n, (codes, sessions)
        (call,) = error.call_args_list       # the form points at the log
        line = call.args[0] % call.args[1:]
        assert line.startswith("list_vehicles failed (K at ") and line.endswith(said), line
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["errors"] == {"code": "invalid_code"}, res
    assert codes == ["123456"] * 2 and len(sessions) == 2, (codes, sessions)

    cf, flow = _flow()
    _prime(flow)
    codes, sessions = _one_sign_in(cf, [refusal])
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["errors"] == {"base": "not_on_this_backend"}, res
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["errors"] == {"code": "invalid_code"} and len(sessions) == 1, (res, sessions)


def test_an_empty_garage_points_at_the_other_platform():
    """An account that moved to the new Geely app signs in here still, and
    its car is on the other backend (#53, #112). The form sent its owner to
    the app, where the car was linked all along. Linked since, the car is
    found with the same code."""
    cf, flow = _flow()
    _prime(flow)
    codes, _ = _one_sign_in(cf, [[], [_vehicle()]])
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "form" and res["step_id"] == "code"
    assert res["errors"] == {"base": "not_on_this_backend"} and _put_back(res) == "123456", res
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "create_entry" and codes == ["123456"], (res, codes)


def test_the_platform_the_form_points_at_is_named_as_the_picker_names_it():
    """The picker's labels are English in every language."""
    cf, _ = _flow()
    names = [name for name in cf.PLATFORM_LABELS.values() if name.startswith("New ")]
    assert len(names) == 1 and names[0].startswith("New Geely EM app platform "), names
    files = glob.glob(os.path.join(PKG, "translations", "*.json"))
    assert len(files) >= 8, files
    for name in files:
        with open(name, encoding="utf-8") as f:
            said = json.load(f)["config"]["error"]["not_on_this_backend"]
        assert said.count("New Geely EM app platform") == 1, (name, said)


def test_vehicles_with_malformed_vins_are_dropped_not_configured():
    """A VIN reaches the filesystem and the raw request line, so a backend
    answer full of traversal shapes gives no vehicle to set up."""
    cf, flow = _flow()
    _prime(flow)
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok()
    cf.geely_api.list_vehicles = \
        lambda *a, **k: [_vehicle(vin="../../etc/passwd")]
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "form" and res["step_id"] == "code"
    assert res["errors"] == {"base": "unknown"}, res       # and the log says it


def test_reauth_whose_car_left_the_account_points_at_the_other_platform():
    """The entry's VIN no longer appears in the account's list - refreshing
    the token would leave a working entry for a car we cannot see."""
    cf, flow = _flow()
    _prime(flow)
    flow._reauth_entry = _Entry()
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok(token="tok-2")
    cf.geely_api.list_vehicles = lambda *a, **k: [_vehicle(vin=FAKE_VIN_2)]
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "form" and res["step_id"] == "code"
    assert res["errors"] == {"base": "not_on_this_backend"}, res


def test_reauth_through_the_code_step_updates_only_the_credentials():
    cf, flow = _flow()
    _prime(flow)
    entry = _Entry()
    before = dict(entry.data)
    flow._reauth_entry = entry
    # "id" instead of "userId": the login response carries either name.
    cf.geely_api.cidpsso_login = lambda *a, **k: {
        "code": 10000000, "data": {"token": "tok-2", "id": USER_ID}}
    cf.geely_api.list_vehicles = lambda *a, **k: [_vehicle()]
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "abort" and res["reason"] == "reauth_successful"
    assert entry.data["cidpsso_token"] == "tok-2"
    assert set(entry.data) == set(before), "re-auth added or dropped keys"
    changed = {k for k in entry.data if entry.data[k] != before[k]}
    assert changed <= {"cidpsso_token", "user_id",
                       "device_idfa", "device_idfv"}, changed


def _returning_from_zeekr() -> "_Entry":
    """An entry as the new platform leaves it: legacy credentials dropped,
    zeekr session keys and the platform marker in their place."""
    entry = _Entry()
    for dropped in ("device_id", "cert_path", "key_path", "region"):
        entry.data.pop(dropped, None)
    entry.data["platform"] = "zeekr"
    entry.data["zeekr_access_token"] = "zk-token"
    return entry


def test_a_reauth_returning_from_the_new_platform_reprovisions_the_legacy_half():
    """#81: coming back, the entry has no device id, no certificate and no
    region - and a refreshed token cannot set one up. The return trip used to
    write the token anyway, which left setup raising KeyError on every reload."""
    cf, flow = _flow()
    _prime(flow)
    entry = _returning_from_zeekr()
    flow._reauth_entry = entry
    provisioned = []
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok(token="tok-2")
    cf.geely_api.list_vehicles = lambda *a, **k: [_vehicle()]
    cf.geely_api.provision_user_cert = lambda **kw: provisioned.append(kw)

    res = asyncio.run(flow.async_step_code({"code": "123456"}))

    assert res["type"] == "abort" and res["reason"] == "reauth_successful"
    assert provisioned, "the client certificate was never re-provisioned"
    assert entry.data["device_id"] == hashlib.md5(
        f"ha:{USER_ID}:{FAKE_VIN}".encode()).hexdigest()
    assert entry.data["cert_path"].endswith("cert.pem")
    assert entry.data["key_path"].endswith("key.pem")
    assert entry.data["region"] == "EU"
    assert entry.data["cidpsso_token"] == "tok-2"
    assert "platform" not in entry.data, "the zeekr marker must not survive"
    assert "zeekr_access_token" not in entry.data


def test_a_return_from_the_new_platform_that_cannot_provision_leaves_the_entry_alone():
    """A named abort beats an entry updated into a state that cannot set up:
    the old token still works on the platform the entry is actually on."""
    cf, flow = _flow()
    _prime(flow)
    entry = _returning_from_zeekr()
    flow._reauth_entry = entry

    def boom(**kw):
        raise RuntimeError("cert host refused")

    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok(token="tok-2")
    cf.geely_api.list_vehicles = lambda *a, **k: [_vehicle()]
    cf.geely_api.provision_user_cert = boom

    res = asyncio.run(flow.async_step_code({"code": "123456"}))

    assert res["type"] == "abort" and res["reason"] == "cert_failed"
    assert entry.data["cidpsso_token"] == "old-token", "the entry was written"
    assert "device_id" not in entry.data


def test_a_return_from_the_new_platform_drops_its_region_and_vehicle_token_too():
    """zeekr_region and zeekr_enc_vin - the latter a capability secret of the
    platform the entry is leaving - used to survive the move back, in the
    entry's data and in its options."""
    cf, flow = _flow()
    _prime(flow)
    entry = _returning_from_zeekr()
    entry.data.update({"zeekr_region": "eu", "zeekr_enc_vin": "pasted-token"})
    entry.options = {"zeekr_enc_vin": "pasted-token", "poll_interval": 90}
    flow._reauth_entry = entry
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok(token="tok-2")
    cf.geely_api.list_vehicles = lambda *a, **k: [_vehicle()]
    cf.geely_api.provision_user_cert = lambda **kw: None

    res = asyncio.run(flow.async_step_code({"code": "123456"}))

    assert res["type"] == "abort" and res["reason"] == "reauth_successful"
    assert "zeekr_region" not in entry.data and "zeekr_enc_vin" not in entry.data
    assert entry.options == {"poll_interval": 90}, entry.options


def test_an_account_with_every_car_configured_aborts_cleanly():
    already = types.SimpleNamespace(data={"vin": FAKE_VIN})
    cf, flow = _flow(entries=[already])
    _prime(flow)
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok()
    cf.geely_api.list_vehicles = lambda *a, **k: [_vehicle()]
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "abort" and res["reason"] == "all_configured"


def test_a_single_new_vehicle_goes_straight_to_a_created_entry():
    cf, flow = _flow()
    _prime(flow)
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok(token="tok-3")
    cf.geely_api.list_vehicles = lambda *a, **k: [_vehicle()]
    cf.geely_api.provision_user_cert = lambda **kw: None
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "create_entry"
    # The VIN's last four characters only: Home Assistant's own log lines
    # name an entry by its title.
    assert res["title"] == f"My EX5 ({FAKE_VIN[-4:]})"
    data = res["data"]
    assert set(data) == {
        "email", "country_code", "region", "cidpsso_token", "user_id", "vin",
        "device_id", "cert_path", "key_path", "device_idfa", "device_idfv",
        "vehicle_nickname", "vehicle_series", "vehicle_model_code",
        "vehicle_color", "vehicle_power_type", "pressure_unit", "poll_mode",
    }, "entry data keys drifted from the documented set"
    assert data["vin"] == FAKE_VIN and data["email"] == EMAIL
    assert data["cidpsso_token"] == "tok-3" and data["user_id"] == USER_ID
    assert data["region"] == "EU"
    # the metadata fields come from helpers.vehicle_metadata
    assert data["vehicle_nickname"] == "My EX5"
    assert data["vehicle_model_code"] == "E245-J1"
    assert data["vehicle_series"] == "" and data["vehicle_color"] == ""
    assert data["vehicle_power_type"] == ""
    # stable device id derived from user and VIN, never random
    assert data["device_id"] == hashlib.md5(
        f"ha:{USER_ID}:{FAKE_VIN}".encode()).hexdigest()
    assert data["cert_path"].endswith("cert.pem") and FAKE_VIN in data["cert_path"]
    assert data["key_path"].endswith("key.pem") and FAKE_VIN in data["key_path"]


# ---------------------------------------------------------------- picker ---

def test_multiple_vehicles_offer_a_picker_then_finish_with_the_choice():
    cf, flow = _flow()
    _prime(flow)
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok()
    # the second car has neither nickname nor model, so its label falls back
    cf.geely_api.list_vehicles = lambda *a, **k: [
        _vehicle(),
        {"vin": FAKE_VIN_2, "tspInfo": [{"serviceRegion": "EU"}]},
    ]
    cf.geely_api.provision_user_cert = lambda **kw: None
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["type"] == "form" and res["step_id"] == "pick_vehicle"
    options = _options(res)
    # Opaque keys and the last four characters, as the entry title has
    # them: the full VIN is in neither a key nor a label.
    assert options == {"1": f"My EX5 ({FAKE_VIN[-4:]})",
                       "2": f"Geely ({FAKE_VIN_2[-4:]})"}, options
    shown = " ".join([*options, *options.values()])
    assert FAKE_VIN not in shown and FAKE_VIN_2 not in shown, shown

    picked = asyncio.run(flow.async_step_pick_vehicle({"vin": picker_key(flow, FAKE_VIN_2)}))
    assert picked["type"] == "create_entry"
    assert picked["data"]["vin"] == FAKE_VIN_2
    assert picked["title"] == f"Geely ({FAKE_VIN_2[-4:]})"
    assert picked["data"]["vehicle_nickname"] == ""


def _options(form):
    marker = next(k for k in form["data_schema"].schema if str(k) == "vin")
    return dict(form["data_schema"].schema[marker].container)


def test_a_choice_the_picker_never_offered_aborts():
    """The picker's answer is user input. Only a key the form offered picks a
    car: not one it did not offer, and not a VIN, the offered car's included."""
    cf, flow = _flow()
    _prime(flow)
    flow._vehicles = [_vehicle()]
    reached = []

    async def finish(vehicle):
        reached.append(vehicle)
        return {"type": "create_entry"}

    flow._finish_with_vehicle = finish
    assert asyncio.run(flow.async_step_pick_vehicle(
        {"vin": FAKE_VIN}))["reason"] == "unknown"
    res = asyncio.run(flow.async_step_pick_vehicle())
    assert _options(res) == {"1": f"My EX5 ({FAKE_VIN[-4:]})"}, res
    for answer in ("2", FAKE_VIN_2, FAKE_VIN, None, ["1"]):
        res = asyncio.run(flow.async_step_pick_vehicle({"vin": answer}))
        assert res["type"] == "abort" and res["reason"] == "unknown", (answer, res)
    assert reached == [], reached
    assert asyncio.run(flow.async_step_pick_vehicle({"vin": "1"}))["type"] == "create_entry"
    assert reached == [flow._vehicles[0]], reached


def test_cars_that_read_the_same_are_told_apart_by_more_of_the_vin_only():
    """Two cars with one name and the same last four are shown with as much
    more of the VIN as it takes; a third keeps four, and a car listed twice
    is offered once, by its first record."""
    cf, flow = _flow()
    _prime(flow)
    a, b, c = "L6T00000000012345", "L6T00000000092345", "L6T00000000000777"
    flow._vehicles = [_vehicle(a), _vehicle(b), _vehicle(c, nickname="First"),
                      _vehicle(c, nickname="Second")]
    options = _options(asyncio.run(flow.async_step_pick_vehicle()))
    assert options == {"1": "My EX5 (12345)", "2": "My EX5 (92345)",
                       "3": "First (0777)"}, options
    assert flow._offered["3"] is flow._vehicles[2], flow._offered
    flow._vehicles = [_vehicle(a, nickname="Mine"), _vehicle(b)]
    options = _options(asyncio.run(flow.async_step_pick_vehicle()))
    assert options == {"1": "Mine (2345)", "2": "My EX5 (2345)"}, options
    # Two that still read the same one character on are lengthened again.
    d, e = "L6T00000000112345", "L6T00000000212345"
    flow._vehicles = [_vehicle(d), _vehicle(e)]
    options = _options(asyncio.run(flow.async_step_pick_vehicle()))
    assert options == {"1": "My EX5 (112345)", "2": "My EX5 (212345)"}, options


def test_a_submit_picks_the_car_the_form_showed():
    """The keys resolve through the map the form was built with, not through
    positions in a list that could have changed since."""
    cf, flow = _flow()
    _prime(flow)
    cf.geely_api.cidpsso_login = lambda *a, **k: _login_ok()
    cf.geely_api.list_vehicles = lambda *a, **k: [
        _vehicle(), _vehicle(FAKE_VIN_2, nickname="Second")]
    cf.geely_api.provision_user_cert = lambda **kw: None
    res = asyncio.run(flow.async_step_code({"code": "123456"}))
    assert res["step_id"] == "pick_vehicle", res
    key = picker_key(flow, FAKE_VIN_2)
    flow._vehicles.reverse()
    picked = asyncio.run(flow.async_step_pick_vehicle({"vin": key}))
    assert picked["type"] == "create_entry" and picked["data"]["vin"] == FAKE_VIN_2, picked


# --------------------------------------------------------------- options ---

def test_the_options_flow_factory_returns_the_options_class():
    cf, flow = _flow()
    entry = types.SimpleNamespace(entry_id="e1")
    opts = cf.GeelyIntlConfigFlow.async_get_options_flow(entry)
    assert isinstance(opts, cf.GeelyIntlOptionsFlow)


def _options_flow(cf, flow, entry):
    """An options flow wired up the way the framework drives it."""
    opts = cf.GeelyIntlOptionsFlow()
    opts.handler = entry.entry_id
    flow.hass.config_entries.async_get_known_entry = lambda _id: entry
    opts.hass = flow.hass
    opts.async_show_form = flow.async_show_form
    opts.async_create_entry = flow.async_create_entry
    return opts


def test_changing_the_pressure_unit_writes_options_and_repoints_sensors():
    """HA reads suggested_unit_of_measurement only at first registration, so
    the options flow must rewrite the registry's display unit itself - but
    only for the four tire sensors, and into options, never entry.data."""
    cf, flow = _flow()

    class Entry:
        entry_id = "e1"
        data = {"poll_mode": "normal", "pressure_unit": "psi"}
        options: dict = {}

    entry = Entry()
    opts = _options_flow(cf, flow, entry)

    updates = []

    class _Registry:
        @staticmethod
        def async_update_entity_options(entity_id, domain, options):
            updates.append((entity_id, domain, options))

    reg_entries = [
        types.SimpleNamespace(entity_id="sensor.car_tire_fl",
                              unique_id=f"{FAKE_VIN}_tire_pressure_fl"),
        types.SimpleNamespace(entity_id="sensor.car_battery",
                              unique_id=f"{FAKE_VIN}_battery"),
    ]
    real_er = cf.er
    cf.er = types.SimpleNamespace(
        async_get=lambda hass: _Registry(),
        async_entries_for_config_entry=lambda registry, entry_id: reg_entries,
    )
    try:
        res = asyncio.run(opts.async_step_init(
            {"poll_mode": "manual", "pressure_unit": "bar",
             "full_exposure": True}))
    finally:
        cf.er = real_er
    assert res["type"] == "create_entry"
    assert res["data"] == {"poll_mode": "manual", "pressure_unit": "bar",
                           "full_exposure": True}
    # the flow returns the options for HA to store; the entry's immutable
    # setup data must not have been touched
    assert entry.data == {"poll_mode": "normal", "pressure_unit": "psi"}
    assert updates == [
        ("sensor.car_tire_fl", "sensor", {"unit_of_measurement": "bar"})
    ], "expected exactly the tire sensor repointed, nothing else"


def test_an_unchanged_pressure_unit_leaves_the_registry_alone():
    cf, flow = _flow()

    class Entry:
        entry_id = "e1"
        data = {"poll_mode": "normal", "pressure_unit": "psi"}
        options: dict = {}

    entry = Entry()
    opts = _options_flow(cf, flow, entry)

    calls = []
    real_apply = cf._apply_pressure_unit
    cf._apply_pressure_unit = lambda *a, **k: calls.append(a)
    try:
        res = asyncio.run(opts.async_step_init(
            {"poll_mode": "manual", "pressure_unit": "psi",
             "full_exposure": False}))
    finally:
        cf._apply_pressure_unit = real_apply
    assert res["type"] == "create_entry"
    assert res["data"]["poll_mode"] == "manual"
    assert not calls, "registry rewritten although the unit did not change"
