"""Geely EM: error text built from a gateway's answer never repeats what the
request sent - the vehicle token, the VIN, the session tokens, the email.

redact() masks by key name, so a value the gateway words into a sentence went
whole into the log, the errors Home Assistant shows, the command trail and the
diagnostics report. No answer seen so far quotes one; these gateways quote
whatever they like, so every answer here does. Driven through the real client
with only the HTTPS connection replaced: the scrub sits inside the transport.
"""
import asyncio
import json
import logging
import types
from unittest.mock import patch

from conftest import FAKE_VIN, have_homeassistant, load
from run import skip

zc = load("zeekr_client")
ad = load("zeekr_adapter")

# Invented values, each long enough to be taken out (zc._HIDE_MIN_LEN).
TOKEN = "ZmFrZS12ZWhpY2xlLXRva2VuLWZvci10ZXN0cw=="
ACCESS = "fake-access-token-0123456789"
HF = "fake-hf-jwt-0123456789"
EMAIL = "owner@example.invalid"
LOGIN = "fake-idaas-token-value-0123"
USER = "fake-user-0001"
SECRETS = (TOKEN, FAKE_VIN, ACCESS, HF, EMAIL, LOGIN, USER)


def _clean(text):
    for secret in SECRETS:
        assert secret not in text, (secret, text)


class _Answer:
    def __init__(self, status, body):
        self.status = status
        self._raw = json.dumps(body).encode()
        self.length = len(self._raw)  # as its Content-Length says

    def read(self):
        return self._raw

    def close(self):
        pass


class _Gateway:
    """An HTTPS connection answered by `reply(headers)` - which sees what the
    request sent, the x-vin header included."""

    reply = None

    def __init__(self, host, *args, **kwargs):
        self.host = host

    def request(self, method, path, body=b"", headers=None):
        self._answer = _Answer(*type(self).reply(headers or {}))

    def getresponse(self):
        return self._answer

    def close(self):
        pass


def _through(reply, fn, *args):
    _Gateway.reply = staticmethod(reply)
    with patch.object(zc.http.client, "HTTPSConnection", _Gateway):
        return fn(*args)


def _raises(fn, *args):
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - the error is what is checked
        return exc
    raise AssertionError("expected an error")


def _says(status, body):
    return lambda headers: (status, body)


def _client():
    c = zc.ZeekrClient(EMAIL, "", gateway="https://gw.example.invalid",
                       access_token=ACCESS)
    c.hf_token = HF
    c.enc_vin = TOKEN
    c.vin = FAKE_VIN
    c.user_id = USER
    return c


def _adapter():
    return ad.ZeekrAdapter(
        email=EMAIL, vin=FAKE_VIN, user_id=USER,
        access_token=ACCESS, refresh_token="fake-refresh-0123",
        hf_token=HF, hf_expiry=10 ** 15, gateway="https://gw.example.invalid",
        enc_vin=TOKEN)


class _Records(logging.Handler):
    """Every line logged, as a handler prints it - a traceback included,
    which record.getMessage() leaves out."""

    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append((record.levelno, logging.Formatter().format(record)))


def _logged(fn):
    """fn's result and every line logged meanwhile, from debug up."""
    root = logging.getLogger()
    handler, old = _Records(), root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        return fn(), handler.lines
    finally:
        root.removeHandler(handler)
        root.setLevel(old)


def test_hide_values_takes_the_longest_first_and_leaves_short_ones():
    inner, outer = "abcdefgh", "abcdefgh-ijkl"
    text = f"x {outer} y {inner} z"
    assert zc.hide_values(text, [inner, outer]) == \
        "x XXXXXXXX*XXXX y XXXXXXXX z", "the longer value must not be split"
    # A short value would take pieces out of words the classifiers read.
    assert zc.hide_values("token tok", ["tok", "", None]) == "token tok"


def test_forms_of_one_length_go_in_a_fixed_order():
    """Two values of one length that overlap in the text: the first in order
    goes first, whatever order a set hands them in, so the same text comes
    out on every run."""
    for values in (["cdefgh", "abcdef"], ["abcdef", "cdefgh"]):
        assert zc.hide_values("x abcdefgh y", values) == "x XXXXXXgh y", values


def test_a_hidden_value_moves_no_word_boundary():
    """A code written right against a value: `401` ran into the token's first
    letter, so no word ended after it, and an asterisk there would end one -
    and `code=401` read on its own is a dead session, a password login."""
    c = _client()
    e = _raises(_through, _says(500, {"message": f"code=401{TOKEN}"}),
                c.vehicle_status_new_resp)
    _clean(str(e))
    assert not ad._looks_authy(str(e)), str(e)


def test_a_value_with_nothing_to_escape_is_matched_as_it_stands_only():
    """The quoted forms add nothing for a value repr() leaves alone, so every
    classifier test here reads the same text it read before them."""
    api = load("api")
    import test_api_client as tac
    import test_config_flow_error_text as tcf
    fixtures = (*SECRETS, "fake-refresh-0123", "fake-newer-session-0123",
                tac._JWT, tac._CIDPSSO, tac._USER, tac._EMAIL,
                tcf.EMAIL, tcf.OTP, tcf.TOKEN, tcf.USER_ID, tcf.IDFA, tcf.IDFV)
    for value in fixtures:
        assert api._quoted_forms(value) == {value}, value


def test_a_value_a_transport_refuses_is_hidden_in_its_own_words():
    """A token holding a line break is refused when it goes into a header,
    and the refusal names it escaped - requests as text, http.client as
    bytes - as does str() of an answer that repeats it. Neither side of the
    break may survive."""
    import http.client
    import requests
    api = load("api")
    # A latin-1 letter as well, which the two quote apart: requests writes
    # it as it is, http.client as a \x escape.
    value = "fake-session-t\xf6k\nen-0123456789"
    as_text = "fake-session-t\xf6k\\nen-0123456789"
    as_bytes = "fake-session-t\\xf6k\\nen-0123456789"
    said = []
    try:
        requests.utils.check_header_validity(("token", value))
    except requests.exceptions.InvalidHeader as e:
        said.append((str(e), as_text))
    conn = http.client.HTTPConnection("gw.example.invalid")
    try:
        conn.request("GET", "/", headers={"Authorization": value})
    except ValueError as e:
        said.append((str(e), as_bytes))
    finally:
        conn.close()
    said.append((str(api.redact({"message": f"session {value} expired"})), as_text))
    assert len(said) == 3, said
    for text, form in said:
        assert form in text, ("not quoted as expected", form, text)
        masked = zc.hide_values(text, [value])
        assert masked == text.replace(form, api._mask(form)), (text, masked)
        assert "fake-session" not in masked and "en-0123456789" not in masked, masked


def test_a_value_beyond_latin_1_has_no_bytes_form():
    """http.client encodes a header to latin-1 before it checks it, so a
    letter beyond latin-1 stops it with an error that names the letter and
    its place, never the value. requests quotes the value as text, the form
    left to match."""
    import http.client
    import requests
    api = load("api")
    value = "fake-session-t€k\nen-0123456789"
    as_text = "fake-session-t€k\\nen-0123456789"
    assert api._quoted_forms(value) == {value, as_text}
    try:
        requests.utils.check_header_validity(("token", value))
    except requests.exceptions.InvalidHeader as e:
        text = str(e)
    else:
        raise AssertionError("requests let a line break into a header")
    masked = zc.hide_values(text, [value])
    assert masked == text.replace(as_text, api._mask(as_text)), (text, masked)
    conn = http.client.HTTPConnection("gw.example.invalid")
    try:
        conn.request("GET", "/", headers={"Authorization": value})
    except UnicodeEncodeError as e:
        said = str(e)
    else:
        raise AssertionError("http.client sent a header it cannot encode")
    finally:
        conn.close()
    assert "fake-session" not in said and "en-0123456789" not in said, said


def test_a_value_quoted_with_an_escaped_apostrophe_is_hidden():
    """repr() writes a string holding both quote marks between single
    quotes, each apostrophe escaped: an answer that names an address in
    double quotes, folded in with str(), writes an address holding an
    apostrophe so - a form neither repr() of the address alone gives."""
    api = load("api")
    address = "john.o'brien@example.invalid"
    text = str({"code": 10010003,
                "message": f'Account "{address}" is not registered'})
    escaped = "john.o\\'brien@example.invalid"
    assert escaped in text and address not in text, text
    masked = zc.hide_values(text, [address])
    assert masked == text.replace(escaped, api._mask(escaped)), masked
    assert "brien" not in masked, masked
    # The escaped form in another case, as an answer naming the address as
    # it was registered writes it.
    text = str({"code": 10010003,
                "message": f'Account "{address.upper()}" is not registered'})
    assert escaped.upper() in text, text
    masked = zc.hide_values(text, [address])
    assert masked == text.replace(escaped.upper(), api._mask(escaped)), masked


def test_each_quoter_writes_its_own_form_and_each_is_hidden():
    """One value holding an apostrophe, a latin-1 letter and a line break,
    quoted four ways: requests quotes it alone, as text, between double
    quotes; http.client alone, as bytes, between double quotes; str() of
    an answer naming it in double quotes, as text between single quotes,
    the apostrophe escaped; and the same sentence as bytes. Each form is
    one only that quoter writes."""
    import http.client
    import requests
    api = load("api")
    value = "fake-o'tok\xf6\nen-0001"
    said = []
    try:
        requests.utils.check_header_validity(("token", value))
    except requests.exceptions.InvalidHeader as e:
        said.append((str(e), "fake-o'tok\xf6\\nen-0001"))
    conn = http.client.HTTPConnection("gw.example.invalid")
    try:
        conn.request("GET", "/", headers={"Authorization": value})
    except ValueError as e:
        said.append((str(e), "fake-o'tok\\xf6\\nen-0001"))
    finally:
        conn.close()
    sentence = f'Account "{value}" is not registered'
    said.append((str({"message": sentence}), "fake-o\\'tok\xf6\\nen-0001"))
    said.append((repr(sentence.encode("latin-1")), "fake-o\\'tok\\xf6\\nen-0001"))
    assert len(said) == 4 and len({form for _, form in said}) == 4, said
    for text, form in said:
        assert form in text, ("not quoted as expected", form, text)
        masked = zc.hide_values(text, [value])
        assert masked == text.replace(form, api._mask(form)), (text, masked)
        assert "fake-o" not in masked and "en-0001" not in masked, masked


def test_an_address_is_hidden_in_any_case_and_a_token_is_not():
    """The original platform keeps the address as it was typed and the new
    one lower-cases it, and a gateway may name it lower-cased or as the
    account was registered. An address - a value with an @ in it - is
    matched in any case and masked as it stands in the text. A token in
    another case is another value, and is left; of the rest, only a VIN its
    holder marks is matched in any case (test_vin_any_case)."""
    api = load("api")
    typed = "Owner.Name+cars@Example.COM"
    for held, said in ((typed, typed.lower()), (typed.lower(), typed),
                       (typed, typed.upper())):
        text = f"account {said} is locked ({said})"
        mask = api._mask(said)
        assert zc.hide_values(text, [held]) == \
            f"account {mask} is locked ({mask})", (held, said)
    # Named as it stands, it is masked as it always was - beside a copy in
    # another case too, as an answer naming the account as it was sent and
    # as it was registered would.
    assert zc.hide_values(f"for {typed}.", [typed]) == f"for {api._mask(typed)}."
    both = f"{typed.lower()} (registered as {typed})"
    assert zc.hide_values(both, [typed.lower()]) == \
        f"{api._mask(typed)} (registered as {api._mask(typed)})"
    token = "AbCdEf-token-0001"
    for said in (token.lower(), token.upper()):
        assert zc.hide_values(f"for {said}", [token]) == f"for {said}", said


def test_an_address_in_another_case_goes_in_its_place_in_the_order():
    """Longest first, an address in another case as well: a local part held
    on its own, taken out first, would leave the domain beside it, where no
    match of the address finds it."""
    assert zc.hide_values("to localpart@EXAMPLE.com",
                          ["localpart", "localpart@example.com"]) == \
        "to XXXXXXXXX*XXXXXXX*XXX"


def test_an_address_beyond_ascii_keeps_its_length_in_any_case():
    """A match in another case takes one character for each of the
    address's - a capital sharp s for its ß, an I for its dotless ı - and
    the mask is of the text as it stands, so nothing around it moves."""
    api = load("api")
    for held, said in (("jürgen.weiß@beispiel.de", "JÜRGEN.WEIẞ@BEISPIEL.DE"),
                       ("kırmızı.araba@örnek.com.tr", "KIRMIZI.ARABA@ÖRNEK.COM.TR")):
        text = f"account {said} is locked"
        out = zc.hide_values(text, [held])
        assert len(out) == len(text), (text, out)
        assert out == f"account {api._mask(said)} is locked", out


def test_a_match_in_another_case_is_masked_as_it_stands_in_the_text():
    """Of the pairs a case-blind match takes for one another, one is a letter
    and a mark: GREEK CAPITAL LETTER IOTA and COMBINING GREEK YPOGEGRAMMENI.
    The mask is of the text, not of the address held, so the mark becomes an
    asterisk, and no word boundary comes or goes."""
    held, said = "\u0399oannis@example.gr", "\u0345oannis@example.gr"
    assert zc.hide_values(f"for {said}.", [held]) == "for *XXXXXX*XXXXXXX*XX."


def test_a_login_token_holding_a_line_break_is_refused_before_a_header():
    """The IDaaS login token goes from leg to leg of a sign-in - setup's and
    the adapter's silent renewal - in the Authorization header, and nothing
    hidden() reads holds it: http.client refused one holding a bare line
    break with an error naming it, which went whole into the coordinator's
    warning and UpdateFailed. It is refused by name before any connection,
    with the ValueError http.client raised. A bare CR, a bare LF, a CRLF."""
    made = []

    class _NoConnection:
        def __init__(self, *a, **k):
            made.append(a)

    class _Idaas(zc.ZeekrIdaas):
        def login_by_email_password(self, email, password):
            return broken

    for broken in ("idaas-tok\ren-0000001", "idaas-tok\nen-0000001",
                   "idaas-tok\r\nen-0000001"):
        head, tail = "idaas-tok", "en-0000001"
        said = []
        with patch.object(zc.http.client, "HTTPSConnection", _NoConnection):
            for call in (lambda: zc.idaas_headers("GET", "/p", b"", token=broken),
                         lambda: zc.ZeekrClient("", "").login_tsp(broken)):
                e = _raises(call)
                assert type(e) is ValueError, repr(e)
                said.append(str(e))
            with patch.object(ad, "ZeekrIdaas", _Idaas):
                adapter = ad.ZeekrAdapter(
                    email=EMAIL, vin=FAKE_VIN, user_id=USER, access_token=ACCESS,
                    refresh_token="fake-refresh-0123", hf_token=HF,
                    password="fake-stored-password")
                e = _raises(adapter._renew_hf)
                assert type(e) is ValueError, repr(e)
                said += [str(e), adapter.without_secrets(e)]
        assert not made, "a connection was opened for a token no header can carry"
        for text in said:
            assert text == "the IDaaS login token holds a line break; it was not sent", text
            assert head not in text and tail not in text, text
    # A token without one goes out as before.
    headers = zc.idaas_headers("GET", "/p", b"", token=LOGIN)
    assert headers["Authorization"] == LOGIN, headers


def test_an_identity_gateway_refusal_carries_its_status_and_leaves_out_the_access_key():
    """The access key goes out in a header, and with Europe selected it is
    the key file's own value: a refusal naming it went whole into setup's
    warning (#139). Both IDaaS calls, refused by the gateway and in an
    answer, with the built-in key and a European file's. Only the gateway's
    own refusal carries an HTTP status."""
    from test_zeekr_europe import FAKE_PROFILE
    api = load("api")
    for profile in (None, FAKE_PROFILE):
        key = FAKE_PROFILE.hmac_access_key if profile else zc.HMAC_ACCESS_KEY
        idaas = zc.ZeekrIdaas(country="DE", profile=profile)
        sign_in = lambda: idaas.login_by_email_password(EMAIL, "fake-password-0123")
        tsp_code = lambda: idaas.tsp_code(LOGIN)
        for status, body, call, starts, cls in (
                (401, {"code": "0001", "message": f"Invalid access key {key}"},
                 sign_in, "HTTP 401: ", zc.ZeekrApiError),
                (401, {"code": "0001", "message": f"Invalid access key {key}"},
                 tsp_code, "HTTP 401: ", zc.ZeekrApiError),
                (200, {"success": False, "code": "9300", "message": f"refused {key}"},
                 sign_in, "code=9300 ", zc.ZeekrApiError),
                (200, {"success": False, "code": "9300", "message": f"refused {key}"},
                 tsp_code, "code=9300 ", zc.ZeekrApiError),
                (200, {"success": True, "message": f"no token for {key}", "data": {}},
                 sign_in, "loginByEmailEncrypt(password) returned no tokenValue: ",
                 zc.ZeekrAuthError)):
            e = _raises(_through, _says(status, body), call)
            assert type(e) is cls, repr(e)
            assert getattr(e, "status", None) == (401 if status == 401 else None), e
            text = str(e)
            assert text.startswith(starts), text
            assert key not in text and api._mask(key) in text, (key, text)
            _clean(text)


def test_a_refusal_whose_message_is_not_a_sentence_is_redacted_by_key():
    """_check_resp quotes the gateway's message. One that arrives as a
    structure is masked by key first, as the old platform's control refusal
    and the poller already mask theirs, so a token named in it under a key
    redact() knows - one the request never sent, which the value pass cannot
    know - is not quoted whole. A sentence is quoted as before."""
    issued = "srv-issued-token-0001"
    said = {"accessToken": issued, "reason": "refused"}
    for field, words in (("message", said), ("msg", said), ("message", [said])):
        e = _raises(zc._check_resp, {"success": False, "code": "9300", field: words})
        assert type(e) is zc.ZeekrApiError, repr(e)
        text = str(e)
        assert issued not in text and "***redacted***" in text, text
        assert text.startswith("code=9300 message=") and "refused" in text, text
    e = _raises(zc._check_resp, {"success": False, "code": "9300", "message": "busy"})
    assert str(e) == "code=9300 message=busy", str(e)


def test_a_named_call_keeps_the_text_the_classifiers_read():
    """A call's name rides as a note: the text _session_dead and the other
    classifiers read stays the gateway's, the innermost block names the
    call, and an error of another kind passes through unnamed."""
    for cls in (zc.ZeekrAuthError, zc.ZeekrApiError):
        foreign = cls("HTTP 401: token expired")
        foreign.add_note("a note from elsewhere")
        e = _raises(_named_twice, foreign)
        assert e is foreign and str(e) == "HTTP 401: token expired", e
        assert zc._session_dead(e), e
        assert zc.call_name(e) == "inner call", e.__notes__
    other = ValueError("not a gateway's")
    e = _raises(_named_twice, other)
    assert e is other and zc.call_name(e) is None and not hasattr(e, "__notes__"), e
    assert zc.call_name(RuntimeError("bare")) is None


def _named_twice(exc):
    with zc.named_call("outer call"):
        with zc.named_call("inner call"):
            raise exc


def test_the_password_encryption_is_not_named_as_the_gateway_call():
    """Encrypting the password sends nothing, so its failure is not named
    as the identity gateway's call: the warning would read as a refusal."""
    broken = zc.ZeekrAuthError("cryptography not available for RSA password: x")

    def no_rsa(plain):
        raise broken

    made = []

    class _NoConnection:
        def __init__(self, *a, **k):
            made.append(a)

    with patch.object(zc, "_rsa_encrypt_password", no_rsa), \
            patch.object(zc.http.client, "HTTPSConnection", _NoConnection):
        e = _raises(zc.ZeekrIdaas(country="DE").login_by_email_password,
                    EMAIL, "fake-password-0123")
    assert e is broken and zc.call_name(e) is None, getattr(e, "__notes__", None)
    assert not made, "a connection was opened for a password never encrypted"


def test_a_session_replaced_while_a_call_is_out_is_still_left_out():
    """Another sign-in can replace the session while a call is out: the
    error is about the session the call went out with."""
    c = _client()

    def reply(headers):
        c.access_token = "fake-newer-session-0123"
        return 401, {"message": f"session {ACCESS} was replaced"}

    e = _raises(_through, reply, c.vehicle_status_new_resp)
    _clean(str(e))
    assert "was replaced" in str(e), str(e)


def test_a_hidden_value_moves_nothing_around_it():
    """The body is cut at 200 characters after the values are taken out, and
    the classifiers read what is left: a mask shorter than the value would
    pull a word from past the cut into the text - here "session", which
    reads as a dead session and sets off a password login."""
    c = _client()
    head = str({"code": "500100", "message": "MARK"}).split("MARK")[0]
    said = "x" * (200 - len(head) - len(TOKEN)) + TOKEN + " session closed"
    e = _raises(_through, _says(500, {"code": "500100", "message": said}),
                c.vehicle_status_new_resp)
    _clean(str(e))
    assert "session" not in str(e) and not ad._looks_authy(str(e)), str(e)


def test_a_sign_in_answer_quoting_the_session_it_replaced_leaves_it_out():
    """The ms-user-auth leg stores the answer's tokens before it words the
    error; the session the call went out with, and the one-time code in its
    body, must still be left out."""
    c = _client()
    code = "fake-one-time-code-0123"
    said = f"replaced {ACCESS} for {code}"
    e = _raises(_through, _says(200, {"success": True, "data": {"note": said}}),
                c._ms_user_auth_login, code)
    assert isinstance(e, zc.ZeekrAuthError) and "no accessToken" in str(e), e
    _clean(str(e))
    assert code not in str(e), str(e)
    e = _raises(_through, _says(401, {"message": said}), c._ms_user_auth_login, code)
    assert code not in str(e) and "401" in str(e), str(e)


def test_the_hf_exchange_leaves_out_its_one_time_code():
    c = _client()
    code2 = "fake-hf-auth-code-0123"

    def reply(headers):
        return 200, {"success": True, "data": {"code": code2}}

    def exchange_fails(headers):
        if headers.get("Authorization") == LOGIN:     # the IDaaS tspCode leg
            return reply(headers)
        return 403, {"message": f"authCode {code2} already used"}

    e = _raises(_through, exchange_fails, c.login_hf, LOGIN)
    assert code2 not in str(e) and "403" in str(e), str(e)
    _clean(str(e))


def test_a_refusal_quoting_the_request_comes_out_without_it():
    c = _client()
    said = (f"Decrypt X-VIN failed: {TOKEN} ({FAKE_VIN}) on session {ACCESS} "
            f"for {EMAIL}")
    e = _raises(_through, _says(200, {"success": False, "code": "079025",
                                      "message": said}), c.capabilities_new)
    _clean(str(e))
    # What decides a renewal, a refusal and a probe's verdict still reads.
    assert zc._x_vin_rejected(e) and ad._refusal_code(e) == "079025", e
    assert "Decrypt X-VIN failed" in str(e), e


def test_a_cut_through_the_token_leaves_no_piece_of_it():
    """The body is cut at 200 characters; a token across the cut used to
    leave its first characters behind, where no later replace finds it."""
    c = _client()
    head = str({"code": "079001", "message": "MARK"}).split("MARK")[0]
    said = "x" * (200 - len(head) - 10) + TOKEN
    e = _raises(_through, _says(401, {"code": "079001", "message": said}),
                c.charging_plan_new)
    assert TOKEN[:10] not in str(e), str(e)
    assert zc._car_refused(e), e


def test_the_old_route_leaves_out_the_jwt_and_the_vin_it_sent():
    c = _client()
    said = f"vehicle {FAKE_VIN} is unknown to session {HF}"
    for status, body in ((200, {"code": 8060, "message": said}),
                         (403, {"message": said})):
        e = _raises(_through, _says(status, body), c.vehicle_status_resp, FAKE_VIN)
        _clean(str(e))
        assert str(status if status != 200 else 8060) in str(e), e
    # The module transport leaves out what it was handed, client or none.
    e = _raises(_through, _says(403, {"message": said}),
                lambda: zc._hf_request("GET", "/x", token=HF, vin=FAKE_VIN))
    _clean(str(e))


def test_an_answer_handed_back_has_its_sentence_cleared_and_its_data_kept():
    """A code that is not a success, without success:false, is handed back -
    the coordinator words a failed poll around its msg - and the data in it
    is data: the garage's VINs are compared."""
    c = _client()
    got = _through(_says(200, {"code": "079001",
                               "msg": f"car {FAKE_VIN} refused on {TOKEN}",
                               "data": {"vin": FAKE_VIN}}),
                   c.vehicle_status_new_resp)
    _clean(got["msg"])
    assert got["code"] == "079001" and got["data"] == {"vin": FAKE_VIN}, got


def test_the_sign_in_service_leaves_out_the_email_and_the_login_token():
    idaas = zc.ZeekrIdaas()
    e = _raises(_through, _says(200, {"success": False, "code": "3001",
                                      "message": f"account {EMAIL} is locked"}),
                idaas.login_by_email_password, EMAIL, "fake-password")
    _clean(str(e))
    assert "3001" in str(e), e
    e = _raises(_through, _says(200, {"success": True,
                                      "data": {"note": f"welcome {EMAIL}"}}),
                idaas.login_by_email_password, EMAIL, "fake-password")
    _clean(str(e))
    assert "returned no tokenValue" in str(e), e
    e = _raises(_through, _says(401, {"message": f"login token {LOGIN} expired"}),
                idaas.tsp_code, LOGIN)
    _clean(str(e))
    assert "401" in str(e), e


def test_the_sign_in_service_naming_the_address_as_registered_leaves_it_out():
    """Setup lower-cases the address it signs in with; the sign-in service
    may name it as the account was registered."""
    registered = "Owner.Name+cars@Example.COM"
    idaas = zc.ZeekrIdaas()
    e = _raises(_through, _says(200, {"success": False, "code": "3001",
                                      "message": f"account {registered} is locked"}),
                idaas.login_by_email_password, registered.lower(), "fake-password")
    assert registered.lower() not in str(e).lower(), e
    assert "3001" in str(e) and "is locked" in str(e), e


def test_an_address_in_another_case_leaves_no_piece_and_moves_no_verdict():
    """An address in another case is masked before the 200-character cut,
    so a cut through it leaves no piece of it; written right against a
    code, its mask ends no word there, so `code=401` reads as it did."""
    c = _client()
    said_as = EMAIL.upper()
    head = str({"code": "079001", "message": "MARK"}).split("MARK")[0]
    said = "x" * (200 - len(head) - 10) + said_as
    e = _raises(_through, _says(401, {"code": "079001", "message": said}),
                c.charging_plan_new)
    assert said_as[:10] not in str(e), str(e)
    assert zc._car_refused(e), e
    e = _raises(_through, _says(500, {"message": f"code=401{said_as}"}),
                c.vehicle_status_new_resp)
    assert EMAIL not in str(e).lower(), str(e)
    assert not ad._looks_authy(str(e)), str(e)


def test_a_probe_summary_carries_no_candidate_and_no_vin():
    """The probe cuts each outcome at 80 characters and setup's warning names
    the summary; each candidate is the token in use while it is tried."""
    c = zc.ZeekrClient("", "", gateway="https://gw.example.invalid",
                       access_token=ACCESS)
    candidates = [zc.derive_x_vin(FAKE_VIN, key, iv)
                  for key, iv, _ in zc._X_VIN_MATERIAL]
    head = "HTTP 400: " + str({"code": "079025", "message": "MARK"}).split("MARK")[0]

    def reply(headers):
        return 400, {"code": "079025", "message":
                     "y" * (70 - len(head)) + headers.get("x-vin", "")
                     + f" for {FAKE_VIN}"}

    assert _through(reply, c.probe_x_vin, FAKE_VIN) == ""
    assert not c.car_refused and "079025" in c.probe_summary, c.probe_summary
    for candidate in candidates:
        assert candidate[:10] not in c.probe_summary, c.probe_summary
    assert FAKE_VIN not in c.probe_summary and c.enc_vin == ""


def test_the_schedule_read_warning_leaves_the_token_out():
    a = _adapter()
    said = f"[SDK] not authorised for {TOKEN} / {FAKE_VIN}"
    e, lines = _logged(lambda: _raises(
        _through, _says(401, {"code": "079001", "message": said}),
        a.charge_server_get, "6"))
    warned = [text for level, text in lines if level >= logging.WARNING]
    assert len(warned) == 1 and "refused this car" in warned[0], warned
    assert "079001" in warned[0] and "079001" in str(e), (warned, e)
    _clean(warned[0])
    _clean(str(e))
    assert not a.reads_charge_server


def test_a_failure_from_outside_the_client_is_scrubbed_in_that_warning_too():
    """A timeout or a dropped connection on the read a renewal was spent on
    stops the reads as well, and its text did not come through the client."""
    a = _adapter()
    a._renew_hf = lambda seen=None: None
    tries = []

    def read():
        tries.append(1)
        if len(tries) == 1:
            raise zc.ZeekrApiError("code=079021 message=logged in elsewhere")
        raise OSError(f"connection reset after sending {TOKEN} for {FAKE_VIN}")

    e, lines = _logged(lambda: _raises(lambda: a._authed_charge(read, read=True)))
    assert isinstance(e, OSError), e
    warned = [text for level, text in lines if level >= logging.WARNING]
    assert len(warned) == 1 and "fresh session" in warned[0], warned
    _clean(warned[0])


def test_a_refused_command_reaches_neither_its_error_nor_the_trail_whole():
    """The platforms show a refusal as `Geely <command>: <message>`."""
    a = _adapter()
    said = f"bad x-vin {TOKEN} for {FAKE_VIN}"
    e = _raises(_through, _says(200, {"success": False, "code": "079025",
                                      "message": said}),
                a.control, "RDL_2", [], "start")
    assert isinstance(e, ad.GeelyControlError) and e.code == "079025", e
    _clean(e.message)
    note, = a.command_trail
    assert note["code"] == "079025", note
    _clean(json.dumps(note))


def test_text_from_outside_the_client_reaches_the_trail_without_the_session():
    """The trail used to take out the token and the VIN only: a session token
    or the email in, say, a dropped connection's text went in whole."""
    a = _adapter()

    def dropped(*args):
        raise OSError(f"connection reset: {ACCESS} {EMAIL} {TOKEN}")

    a._client.control_new_resp = dropped
    e = _raises(a.control, "RDL_2", [], "start")
    assert isinstance(e, OSError), e
    note, = a.command_trail
    assert note["outcome"] == "error" and "connection reset" in note["message"], note
    _clean(json.dumps(note))


def test_an_answer_naming_the_user_id_leaves_it_out():
    """The old route sends the account's user id - the status read in its
    query, a command in its body - and a gateway can name it back. It was
    the one value the client's error text kept: a refusal reached the
    toast and the trail with it, and so did an error from outside the
    client, through the adapter's quote."""
    said = f"user {USER} is not bound to this car"
    c = _client()
    for status, body in ((200, {"code": 8060, "message": said}),
                         (403, {"message": said})):
        e = _raises(_through, _says(status, body), c.vehicle_status_resp, FAKE_VIN)
        _clean(str(e))
        assert zc._mask(USER) in str(e), str(e)
    a = _adapter()
    e = _raises(_through, _says(200, {"success": False, "code": "079025",
                                      "message": said}),
                a.control, "RDL_2", [], "start")
    assert isinstance(e, ad.GeelyControlError) and e.code == "079025", e
    _clean(e.message)
    note, = a.command_trail
    _clean(json.dumps(note))
    _clean(a.without_secrets(OSError(said)))


def test_masking_the_user_id_moves_a_classifier_only_through_the_id():
    """What decides a password login reads the masked text the way it read
    the raw one wherever the id stands apart from the hints: a mask writes
    only X and *, each where a character of the same kind stood, and adds no
    hint. What it can take away is a hint the id made part of - a 401 inside
    a numeric id - and since 079001 and 079025 veto a dead session, taking
    one of those away, run into the id, turns that verdict on."""
    hints = sorted({*zc._SESSION_DEAD_HINTS, *zc._CAR_REFUSED_HINTS,
                    *zc._X_VIN_REJECTED_HINTS, *ad._AUTH_HINTS,
                    *ad._SESSION_REPLACED, "HTTP 401:", "code=403 ", "'code': '401'"})

    def verdicts(text):
        err = zc.ZeekrApiError(text)
        return (zc._x_vin_rejected(err), zc._car_refused(err), zc._session_dead(err),
                ad._looks_authy(text), ad._refusal_code(err),
                any(h in text.lower() for h in ad._SESSION_REPLACED))

    for uid in (USER, "1764023456789", "a1b2c3d4e5"):
        for hint in hints:
            for text in (f"{hint} for {uid}", f"{uid} {hint}", f"{uid}{hint}",
                         f"{hint}{uid}", f"code={hint} message=user {uid}",
                         f"user {uid} says nothing"):
                masked = zc.hide_values(text, [uid])
                assert uid not in masked, masked
                assert verdicts(masked) == verdicts(text), (uid, hint, text, masked)
    inside = "busy for 1401234567890"
    assert zc._session_dead(zc.ZeekrApiError(inside))
    assert not zc._session_dead(zc.ZeekrApiError(zc.hide_values(inside, ["1401234567890"])))
    # The veto: 079001 across the code's end and the id's first digit.
    glued = "HTTP 401: 07900" + "1764023456789"
    assert not zc._session_dead(zc.ZeekrApiError(glued))
    assert zc._session_dead(zc.ZeekrApiError(zc.hide_values(glued, ["1764023456789"])))


def test_the_diagnostics_free_text_leaves_the_token_out():
    """The sweep's error rows and the last poll error: text from anywhere,
    not only from the client."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    diag = load("diagnostics")
    a = _adapter()

    def slot_fails(slot):
        raise RuntimeError(f"slot {slot} failed for {TOKEN}")

    a.charge_server_get = slot_fails
    coordinator = types.SimpleNamespace(
        data={}, update_interval=None, last_update_success=False,
        last_exception=RuntimeError(f"poll failed for {TOKEN} ({FAKE_VIN})"))

    class Entry:
        entry_id = "e1"
        data = types.MappingProxyType({"vin": FAKE_VIN})
        options = types.MappingProxyType({})

    class Hass:
        data = {"geely_connect": {"e1": {"api": a, "coordinator": coordinator}}}

        async def async_add_executor_job(self, fn, *args):
            return fn(*args)

    got = asyncio.run(diag.async_get_config_entry_diagnostics(Hass(), Entry()))
    rows = got["charge_server"]
    assert rows and all("error" in row for row in rows.values()), rows
    _clean(json.dumps(rows))
    _clean(got["polling"]["last_exception"])
    assert "poll failed" in got["polling"]["last_exception"], got["polling"]


def test_a_failed_poll_is_worded_without_the_token():
    """What the coordinator makes of the client's errors and answers: the
    warning that reuses the last snapshot, UpdateFailed and the re-auth."""
    from test_zeekr_init import _mod, _Patched, _setup_zeekr
    from test_init_lifecycle import _FakeCoordinator, _instant_sleep

    m = _mod()
    c = _client()
    said = f"bad x-vin {TOKEN} for {FAKE_VIN}"
    refused = _raises(_through, _says(200, {"success": False, "code": "079025",
                                            "message": said}),
                      c.vehicle_status_new_resp)
    answer = _through(_says(200, {"code": "079001", "msg": said}),
                      c.vehicle_status_new_resp)
    ok, hass, entry, api = _setup_zeekr(m)
    assert ok is True
    fast = types.SimpleNamespace(sleep=_instant_sleep,
                                 CancelledError=asyncio.CancelledError)

    def poll():
        with _Patched(m, asyncio=fast):
            return _raises(lambda: asyncio.run(_FakeCoordinator.instance.refresh()))

    def failing(exc):
        def status():
            raise exc
        return status

    # The first failure reuses the snapshot and says why, at warning.
    api.vehicle_status = failing(refused)
    with _Patched(m, asyncio=fast):
        _, lines = _logged(lambda: asyncio.run(_FakeCoordinator.instance.refresh()))
    warned = [text for level, text in lines if level >= logging.WARNING]
    assert warned and "reusing last snapshot" in warned[0], warned
    for text in warned:
        _clean(text)
    # An answer handed back with a code that is not a success: the second
    # poll in a row, and the third.
    api.vehicle_status = lambda: answer
    with _Patched(m, asyncio=fast):
        _, lines = _logged(lambda: asyncio.run(_FakeCoordinator.instance.refresh()))
    (text,) = [text for level, text in lines if level >= logging.WARNING]
    assert "(2/2 consecutive)" in text and "079001" in text, text
    _clean(text)
    e = poll()
    assert isinstance(e, m.UpdateFailed) and "079001" in str(e), e
    _clean(str(e))
    # A sign-in failure, as the adapter raises it.
    api.vehicle_status = failing(ad.GeelyAuthError(str(refused)))
    e = poll()
    assert isinstance(e, m.ConfigEntryAuthFailed), e
    _clean(str(e))


def test_the_adapter_quotes_any_text_without_the_token_for_the_coordinator():
    """The adapter's without_secrets() is what the coordinator and the
    actions quote an error through: the client's values masked, the VIN
    shortened, as the trail shows it."""
    said = _adapter().without_secrets(
        OSError(f"reset while sending {TOKEN} {ACCESS} {HF} {EMAIL} for {FAKE_VIN}"))
    _clean(said)
    assert f"...{FAKE_VIN[-4:]}" in said and zc._mask(TOKEN) in said, said


def test_the_adapter_and_the_client_cut_what_they_quote_after_the_masking():
    """As the original platform's client does: a cut through the token would
    leave a part of it that nothing matches."""
    adapter, most = _adapter(), load("api")._QUOTE_MAX
    for quote, vin in ((adapter.without_secrets, f"...{FAKE_VIN[-4:]}yyy"),
                       (adapter._client.without_secrets, zc._mask(FAKE_VIN)[:10])):
        lead = "x" * (most - 5)
        assert quote(OSError(lead + TOKEN + "y" * 9000)) == lead + zc._mask(TOKEN)[:5] + "..."
        lead = "x" * (most - 10)
        assert quote(lead + FAKE_VIN + "y" * 9000) == lead + vin + "..."
        assert quote("x" * most) == "x" * most


def test_a_refused_command_and_a_refused_catalogue_are_quoted_short():
    """An answer runs to 1 MiB here, and a refusal in one was the error of the
    press whole, and the debug line of a catalogue read, by the token's route
    and by the old one. The cut leaves its code, and no part of a value."""
    lead = "code=037000 message="
    lead += "x" * (load("api")._QUOTE_MAX - len(lead) - 5)
    want = lead + zc._mask(HF)[:5] + "..."
    refusal = {"success": False, "code": "037000",
               "message": lead.partition("message=")[2] + HF + "y" * 90_000}
    for token in (TOKEN, ""):
        a = _adapter()
        a._client.enc_vin = token
        calls = [lambda: a.control("RDL_2", [], "start"),
                 lambda: a.rapid_climate(ac=True, temp="22.0")]
        if token:                       # the old route has no schedule to write
            calls.append(lambda: a.scheduled_charging_set(
                command="start", start_time="23:00", end_time="05:00"))
        for call in calls:
            e = _raises(_through, _says(200, refusal), call)
            assert isinstance(e, ad.GeelyControlError) and e.code == "037000", e
            assert e.message == str(e) == want, (len(e.message), e.message[-20:])
        rows, lines = _logged(lambda: _through(_says(200, refusal), a.fetch_capabilities))
        (line,) = [text for _, text in lines if "capability fetch failed: " in text]
        assert rows == [] and line.partition(": ")[2] == want, (len(line), line[-20:])


def test_a_command_is_taken_only_when_its_answer_says_so():
    """What comes back as taken goes into the trail as accepted, and the
    entity shows it as done: Locked, on the lock. An answer with another code
    and no mark, or with nothing in it, used to come back so."""
    for token, good in ((TOKEN, "000000"), ("", "1000")):
        a = _adapter()
        a._client.enc_vin = token
        calls = [lambda: a.control("RDL_2", [], "start"),
                 lambda: a.rapid_climate(ac=True, temp="22.0")]
        if token:
            calls += [lambda: a.control("RCS", [{"key": "rcs.restart", "value": "1"}]),
                      lambda: a.scheduled_charging_set(
                          command="start", start_time="23:00", end_time="05:00")]
        for call in calls:
            for body, code, words in (
                    ({"code": "037005", "msg": "execution failed"}, "037005",
                     "code=037005 message=execution failed"),
                    ({}, "8500", "the answer does not say that the command was taken"),
                    ({"status": 200, "path": "/x", "code": None}, "8500",
                     "the answer does not say that the command was taken")):
                e = _raises(_through, _says(200, body), call)
                assert isinstance(e, ad.GeelyControlError), repr(e)
                assert (e.code, e.message) == (code, words), e
                note = a.command_trail[-1]
                assert (note["outcome"], note["code"]) == ("rejected", code), note
            for body in ({"code": good}, {"success": True}, {"success": "true", "code": "7"}):
                _through(_says(200, body), call)
                assert a.command_trail[-1]["outcome"] == "accepted", body
        # Nor is a command taken by a session that another sign-in has
        # replaced: it is renewed - here with no password to renew it by.
        e = _raises(_through, _says(200, {
            "code": "079021", "msg": "The account is currently logged in elsewhere"}), calls[0])
        assert isinstance(e, ad.GeelyAuthError), repr(e)
        assert a.command_trail[-1]["outcome"] == "session-expired"


def test_a_wake_that_was_not_taken_is_let_be():
    """The poller asks the car for its position, and shows nobody what came
    of it. A refusal worded like a dead session would sign in anew at every
    start, and end the setup with a request to sign in."""
    a = _adapter()
    for body in ({"code": "037010", "msg": "the remote service has expired"}, {}):
        assert _through(_says(200, body), a.request_position_refresh) == body
    assert not getattr(a, "command_trail", None)


def test_a_failed_poll_quotes_an_outside_error_without_the_token():
    """An error raised outside the client - here a socket's that repeats
    what was sent - was never scrubbed where it was raised: the retries'
    debug lines, the warning that reuses the last snapshot and UpdateFailed
    quote it through the adapter."""
    from test_zeekr_init import _mod, _Patched, _setup_zeekr
    from test_init_lifecycle import _FakeCoordinator, _instant_sleep

    m = _mod()
    ok, hass, entry, api = _setup_zeekr(m)
    assert ok is True
    api.without_secrets = _adapter().without_secrets
    fast = types.SimpleNamespace(sleep=_instant_sleep,
                                 CancelledError=asyncio.CancelledError)

    def failing():
        raise OSError(f"reset while sending {TOKEN} {ACCESS} for {FAKE_VIN}")

    api.vehicle_status = failing
    failed, lines = None, []
    for _ in range(4):
        with _Patched(m, asyncio=fast):
            e, more = _logged(lambda: _raises_or_none(
                lambda: asyncio.run(_FakeCoordinator.instance.refresh())))
        lines += more
        failed = failed or e
    warned = [text for level, text in lines if level >= logging.WARNING]
    assert warned and "reusing last snapshot" in warned[0], warned
    assert any("transient" in text for level, text in lines), lines
    for _, text in lines:
        _clean(text)
    assert isinstance(failed, m.UpdateFailed), failed
    _clean(str(failed))


def _raises_or_none(fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - the error is what is checked
        return exc
    return None
