"""The module-level login, cert and transport functions in api.py.

These run exactly once per install - setup, reauth, cert provisioning - which
is why they had the least coverage and deserve the most: a regression here is
found by the next new user, not by anyone's running install.
"""
import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import os
import shutil
import tempfile
import types

from conftest import (CRLF, FAKE_VIN, AsksForMore, Wire, Wires,
                      have_homeassistant, load, off_the_wire, wire_head)
from run import skip


def _deps():
    import importlib.util
    return all(importlib.util.find_spec(m)
               for m in ("requests", "numpy", "PIL", "scipy", "cryptography"))


def _api():
    if not have_homeassistant():
        skip("homeassistant not installed")
    return load("api")


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _Session:
    """Records every request; answers from a scripted list of payloads."""

    def __init__(self, *payloads):
        self.calls = []
        self._payloads = list(payloads)

    def _next(self):
        return self._payloads.pop(0) if len(self._payloads) > 1 else self._payloads[0]

    def post(self, url, headers=None, json=None, timeout=None):
        self.calls.append(("POST", url, headers, json))
        return _Resp(self._next())

    def get(self, url, headers=None, timeout=None):
        self.calls.append(("GET", url, headers, None))
        return _Resp(self._next())


class _SessionPatch:
    def __init__(self, api, session):
        self.api, self.session = api, session

    def __enter__(self):
        self.orig = self.api._legacy_session
        self.api._legacy_session = lambda: self.session
        return self.session

    def __exit__(self, *exc):
        self.api._legacy_session = self.orig


# ------------------------------------------------------------- pin store ---

def test_a_failed_atomic_write_cleans_up_and_still_raises():
    """The .tmp file must not survive a crashed write - and if even the
    cleanup fails, the ORIGINAL error is the one the caller needs to see."""
    api = _api()

    class _Os:
        def __getattr__(self, name):
            return getattr(os, name)

        def replace(self, a, b):
            raise RuntimeError("disk full")

        def unlink(self, p):
            raise OSError("and unlink too")

    orig = api.os
    api.os = _Os()
    try:
        with tempfile.TemporaryDirectory() as d:
            try:
                api._save_pin_store(os.path.join(d, "pins.json"), {})
            except RuntimeError as e:
                assert "disk full" in str(e)
            else:
                raise AssertionError("the write failure was swallowed")
    finally:
        api.os = orig


# ------------------------------------------------------------- raw https ---

def test_raw_https_stops_reading_at_the_size_cap():
    """A server that streams forever must cost 200 KB, not the process."""
    api = _api()

    class _Sock:
        def __init__(self):
            self.sent = b""
            self.closed = False
            self._first = True

        def send(self, b):
            self.sent += b

        def recv(self, n):
            if self._first:
                self._first = False
                return b"HTTP/1.1 200 OK\r\n\r\n"
            return b"x" * n

        def close(self):
            self.closed = True

    sock = _Sock()
    orig = api._secure_tls_connect
    api._secure_tls_connect = lambda *a, **k: sock
    try:
        body = api._raw_https("h.example", "POST", "/p", {"A": "1"}, b"body",
                              pin_path=None)
    finally:
        api._secure_tls_connect = orig
    assert 190_000 < len(body) <= 200_000 + 4096, len(body)
    assert sock.closed
    assert b"POST /p HTTP/1.1" in sock.sent and sock.sent.endswith(b"body")


# ------------------------------------------------------ ecloudeu signing ---

def test_the_cert_endpoint_signature_is_a_real_hmac_over_the_sign_string():
    """The server rejects a bad signature with an opaque error, so the test
    recomputes it from the emitted nonce and timestamp."""
    api = _api()
    h = api._sign_request_for_api_ecloudeu(
        "app-id", "app-secret", "POST",
        "https://api.ecloudeu.com/auth/cert/info?x=1", b'{"a":1}')
    assert h["X-APP-ID"] == "app-id"
    ss = api._build_sign_string(
        method="POST", path="/auth/cert/info", query="x=1",
        accept="application/json;responseformat=3",
        nonce=h["X-api-signature-nonce"], sig_version="1.0",
        timestamp_ms=int(h["X-timestamp"]), body=b'{"a":1}')
    expected = base64.b64encode(
        hmac.new(b"app-secret", ss.encode(), hashlib.sha1).digest()).decode()
    assert h["X-signature"] == expected


# ------------------------------------------------------ cert provisioning ---

def _provision(api, info, file=None, tmpdir=None):
    """Run provision_user_cert against scripted /info and /file answers."""
    calls = []

    def _fake_raw(host, method, path, headers, body, **kw):
        calls.append((path, json.loads(body)))
        payload = info if path.endswith("/info") else file
        return json.dumps(payload).encode()

    orig = api._raw_https
    api._raw_https = _fake_raw
    try:
        return api.provision_user_cert(
            app_id="a", app_secret="s", user_id="user-1",
            cidpsso_token="tok", cert_out_path=os.path.join(tmpdir, "v", "cert.pem"),
            key_out_path=os.path.join(tmpdir, "v", "key.pem")), calls
    finally:
        api._raw_https = orig


def _provision_seq(api, infos, files, tmpdir, calls=None):
    """Like _provision, but answers /info and /file from queues.

    The 8200 retry needs a second, different answer from each endpoint, which the
    single-payload helper above cannot express. Kept separate so the existing
    tests that rely on that helper's behaviour are untouched.

    Pass `calls` to own the trail: provisioning raises on a failure path, and the
    number of requests made before it raised is exactly what those tests need.
    """
    calls = [] if calls is None else calls
    infos, files = list(infos), list(files)

    def _fake_raw(host, method, path, headers, body, **kw):
        calls.append((path, json.loads(body)))
        q = infos if path.endswith("/info") else files
        return json.dumps(q.pop(0) if len(q) > 1 else q[0]).encode()

    orig = api._raw_https
    api._raw_https = _fake_raw
    try:
        return api.provision_user_cert(
            app_id="a", app_secret="s", user_id="user-1",
            cidpsso_token="tok", cert_out_path=os.path.join(tmpdir, "v", "cert.pem"),
            key_out_path=os.path.join(tmpdir, "v", "key.pem")), calls
    finally:
        api._raw_https = orig


def test_apac_gets_a_second_chance_under_the_name_it_asked_for():
    """#32: APAC calls the same challenge `checkValue` and answers 8200 when it
    arrives as `checkCode`. The challenge is single-use, so the retry has to
    fetch a fresh one - reusing the spent value would fail for a second reason
    and look like the rename had not helped."""
    if not _deps():
        skip("cryptography not installed")
    api = _api()
    with tempfile.TemporaryDirectory() as d:
        (cert, _), calls = _provision_seq(
            api,
            infos=[{"code": 1000, "data": {"checkCode": "first"}},
                   {"code": 1000, "data": {"checkCode": "fresh"}}],
            files=[{"code": 8200, "hint": "checkValue invalid"},
                   {"code": 1000, "data": {"cert": "-----APAC CERT-----"}}],
            tmpdir=d)
        assert open(cert).read() == "-----APAC CERT-----"
        assert [c[0].rsplit("/", 1)[1] for c in calls] == ["info", "file", "info", "file"]
        assert calls[1][1]["checkCode"] == "first"        # the original attempt
        assert "checkCode" not in calls[3][1], calls[3][1]  # renamed on the retry
        assert calls[3][1]["checkValue"] == "fresh"       # and a new challenge
        # The retry must not quietly change anything else about the request.
        assert calls[3][1]["csr"] == calls[1][1]["csr"]
        assert calls[3][1]["deviceId"] == calls[1][1]["deviceId"]
        assert calls[3][1]["accessToken"] == calls[1][1]["accessToken"]


def test_an_8200_that_is_not_about_the_challenge_name_is_not_retried():
    """The retry is keyed to the hint on purpose. Retrying every 8200 would spend
    a second challenge and hide the real reason behind an identical failure."""
    if not _deps():
        skip("cryptography not installed")
    api = _api()
    seen = []
    with tempfile.TemporaryDirectory() as d:
        try:
            _provision_seq(api,
                           infos=[{"code": 1000, "data": {"checkCode": "c"}}],
                           files=[{"code": 8200, "hint": "device limit reached"}],
                           tmpdir=d, calls=seen)
        except RuntimeError as e:
            assert "cert/file failed" in str(e)
        else:
            raise AssertionError("an unrelated 8200 was swallowed")
    # The point of the test: no second challenge was spent. Asserting only on the
    # message let a mutant that retries every 8200 through, because its retry
    # failed with the same message.
    assert [c[0] for c in seen] == ["/auth/cert/info", "/auth/cert/file"], seen


def test_a_failed_retry_challenge_still_reports_the_original_failure():
    """If the fresh /info also fails there is nothing to retry with, and the user
    must see the cert error rather than a KeyError out of the retry path."""
    if not _deps():
        skip("cryptography not installed")
    api = _api()
    with tempfile.TemporaryDirectory() as d:
        try:
            _provision_seq(api,
                           infos=[{"code": 1000, "data": {"checkCode": "c"}},
                                  {"code": 500, "message": "boom"}],
                           files=[{"code": 8200, "hint": "checkValue invalid"}],
                           tmpdir=d)
        except RuntimeError as e:
            assert "cert/file failed" in str(e)
        else:
            raise AssertionError("a dead retry challenge passed silently")


def test_provisioning_writes_the_cert_and_a_private_key():
    if not _deps():
        skip("cryptography not installed")
    api = _api()
    with tempfile.TemporaryDirectory() as d:
        (cert, key), calls = _provision(
            api, info={"code": 1000, "data": {"checkCode": "chk"}},
            file={"code": 1000, "data": {"cert": "-----FAKE CERT-----"}},
            tmpdir=d)
        assert open(cert).read() == "-----FAKE CERT-----"
        assert b"PRIVATE KEY" in open(key, "rb").read()
        assert calls[0][0].endswith("/info") and calls[1][0].endswith("/file")
        assert calls[1][1]["checkCode"] == "chk"
        assert "BEGIN CERTIFICATE REQUEST" in calls[1][1]["csr"]


def test_a_failed_certificate_write_names_no_vin():
    """The OS error names the file it could not write, and the file sits in a
    directory named after the VIN; config_flow logs the failure with its
    traceback. A file where the VIN directory should be makes makedirs fail."""
    if not _deps():
        skip("cryptography not installed")
    from conftest import FAKE_VIN
    api = _api()
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, FAKE_VIN), "w").close()

        def _fake_raw(host, method, path, headers, body, **kw):
            if path.endswith("/info"):
                return json.dumps({"code": 1000, "data": {"checkCode": "chk"}}).encode()
            return json.dumps({"code": 1000, "data": {"cert": "-----FAKE CERT-----"}}).encode()

        orig = api._raw_https
        api._raw_https = _fake_raw
        try:
            api.provision_user_cert(
                app_id="a", app_secret="s", user_id="user-1", cidpsso_token="tok",
                cert_out_path=os.path.join(d, FAKE_VIN, "cert.pem"),
                key_out_path=os.path.join(d, FAKE_VIN, "key.pem"))
        except OSError as e:
            assert FAKE_VIN not in str(e), str(e)
            assert "certificate" in str(e), str(e)   # the text itself is not VIN-shaped
            # The original error, which names the path, must not ride along
            # in the traceback either.
            assert e.__cause__ is None and e.__suppress_context__, "the original error is chained"
        else:
            raise AssertionError("writing through a file as a directory succeeded")
        finally:
            api._raw_https = orig


def test_a_wrong_region_account_gets_the_explanation_not_a_dump():
    """Code 1501 means 'wrong backend', and everything before it succeeds -
    without this mapping it looks like a bug in the integration."""
    if not _deps():
        skip("cryptography not installed")
    api = _api()
    with tempfile.TemporaryDirectory() as d:
        for stage in ("info", "file"):
            info = ({"code": 1501, "hint": "geelyos verify error"}
                    if stage == "info" else {"code": 1000, "data": {"checkCode": "c"}})
            file = {"code": 1501, "hint": "geelyos verify error"}
            try:
                _provision(api, info=info, file=file, tmpdir=d)
            except api.GeelyRegionError as e:
                assert "regional backend" in str(e), stage
                # The server that refused, not a list of other backends: APAC
                # and NA are signed for now, and a UAE car was told it must be
                # on one of them (#105).
                assert "(api.ecloudeu.com)" in str(e), (stage, str(e))
                assert "North America" not in str(e), (stage, str(e))
            else:
                raise AssertionError(f"{stage}: region mismatch not raised")


def test_any_other_cert_failure_raises_with_a_redacted_body():
    if not _deps():
        skip("cryptography not installed")
    api = _api()
    with tempfile.TemporaryDirectory() as d:
        for info, file, where in (
                ({"code": 500, "message": "boom"}, None, "cert/info"),
                ({"code": 1000, "data": {"checkCode": "c"}},
                 {"code": 500, "message": "boom"}, "cert/file")):
            try:
                _provision(api, info=info, file=file, tmpdir=d)
            except RuntimeError as e:
                assert f"{where} failed" in str(e), where
            else:
                raise AssertionError(f"{where} failure passed silently")


def test_unwritable_permissions_do_not_block_the_provisioned_cert():
    """chmod fails on filesystems that don't support modes (FAT, some mounts).
    The key still lands with the O_CREAT 0600, so degrade instead of failing
    the whole setup."""
    if not _deps():
        skip("cryptography not installed")
    api = _api()

    class _Os:
        def __getattr__(self, name):
            return getattr(os, name)

        def chmod(self, *a, **k):
            raise OSError("mode bits unsupported")

    orig = api.os
    api.os = _Os()
    try:
        with tempfile.TemporaryDirectory() as d:
            (cert, key), _ = _provision(
                api, info={"code": 1000, "data": {"checkCode": "chk"}},
                file={"code": 1000, "data": {"cert": "PEM"}},
                tmpdir=d)
            assert open(cert).read() == "PEM"
    finally:
        api.os = orig


# ----------------------------------------------------------- ios headers ---

def test_session_headers_carry_the_token_and_user_only_when_present():
    api = _api()
    bare = api._ios_headers()
    assert "token" not in bare and "userid" not in bare
    full = api._ios_headers(token="t-1", user_id="u-1", idfa="A", idfv="B")
    assert full["token"] == "t-1" and full["userid"] == "u-1"
    assert full["devicehardwareidfa"] == "A"


def test_the_legacy_session_survives_a_broken_trust_store_setup():
    """certifi missing or load_default_certs failing must degrade, not stop
    login - verification itself stays required either way."""
    if not _deps():
        skip("requests not installed")
    api = _api()
    import ssl
    # Import requests (and requests.certs) BEFORE breaking certifi: the first
    # `import requests` snapshots certifi.where at module level, so patching
    # first would poison every later requests user in the process.
    import requests  # noqa: F401
    import certifi
    orig_where, orig_load = certifi.where, ssl.SSLContext.load_default_certs

    def _boom(*a, **k):
        raise OSError("no bundle")

    certifi.where = _boom
    ssl.SSLContext.load_default_certs = _boom
    try:
        s = api._legacy_session()
        assert s is not None
    finally:
        certifi.where = orig_where
        ssl.SSLContext.load_default_certs = orig_load


class _Transport:
    """Stands in for the TLS transport under a real requests Session: it
    answers from a script of (status, Location, body) and records what
    reached it. Mounted on https:// only, so a hop off https meets whatever
    the session itself mounts for that scheme."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sent = []

    def send(self, request, **kw):
        self.sent.append((request.method, request.url, dict(request.headers),
                          request.body))
        status, location, body = self.answers.pop(0)
        lines = [b"Content-Length: %d" % len(body)]
        if location:
            lines.append(b"Location: " + location.encode())
        return off_the_wire(request, Wire(
            wire_head(*lines, status=b"HTTP/1.1 %d X" % status), body, 1))

    def close(self):
        pass


class _NoStockSend:
    """For a test's duration, requests' own HTTPAdapter.send - the network -
    records the URL and refuses instead of sending, so a hop a session fails
    to refuse shows up in `urls` rather than going out. The refusing
    adapters override send and https:// is the stand-in transport, so only
    such a hop gets here. Recorded, not only raised: fetch_image swallows
    any error."""

    def __enter__(self):
        import requests
        self.cls, self.urls = requests.adapters.HTTPAdapter, []
        self.orig = self.cls.send

        def send(adapter, request, *a, **kw):
            self.urls.append(request.url)
            raise requests.exceptions.ConnectionError("not sent: a test")

        self.cls.send = send
        return self

    def __exit__(self, *exc):
        self.cls.send = self.orig


def test_the_login_session_refuses_a_redirect_off_https():
    """requests follows a redirect by default and carries onto the hop the
    custom 'token' header and, on a 307 or 308, the body: the e-mail and
    the one-time code. It would send a hop to plain http in clear text,
    and answer one to a scheme it has no adapter for with an error quoting
    the whole Location. Every hop off https is refused before anything is
    sent, and the error names the host alone, never the rest of the
    Location, which may echo what was sent. A hop that stays on https is
    followed as before. Driven through the real requests Session with only
    the TLS transport replaced."""
    if not _deps():
        skip("requests not installed")
    api = _api()
    import requests

    def run(call, *answers):
        s = api._legacy_session()
        tls = _Transport(*answers)
        s.mount("https://", tls)
        with _NoStockSend() as net, _SessionPatch(api, s):
            try:
                got = call()
            except requests.exceptions.InvalidSchema as e:
                got = e
        assert net.urls == [], net.urls
        return tls.sent, got

    sent, got = run(
        lambda: api.cidpsso_login("me@example.com", "482913",
                                  idfa="A", idfv="B"),
        (307, "http://refused.invalid/cidpsso/user/v3/login?code=482913", b""))
    assert str(got) == "refused a redirect off https (refused.invalid)", got
    # The https request alone: the body went nowhere else.
    assert [(m, u) for m, u, _, _ in sent] == [
        ("POST", api.LOGIN_HOST + "/cidpsso/user/v3/login")], sent
    assert b"482913" in sent[0][3]

    for location, host in (
            ("HTTP://Refused.Invalid/list?token=tok-5150", "refused.invalid"),
            ("http://u:p@Refused.Invalid:81/list?token=tok-5150", "refused.invalid"),
            ("http:///list?token=tok-5150", "no host"),
            ("http:refused.invalid/list?token=tok-5150", "no host"),
            ("ftp://refused.invalid/list?token=tok-5150", "refused.invalid"),
            ("ws://refused.invalid/list?token=tok-5150", "refused.invalid")):
        sent, got = run(lambda: api.list_vehicles("tok-5150", "u-1"),
                        (302, location, b""))
        assert str(got) == f"refused a redirect off https ({host})", (location, got)
        assert len(sent) == 1 and sent[0][2]["token"] == "tok-5150", sent

    sent, got = run(lambda: api.list_vehicles("tok-5150", "u-1"),
                    (302, api.APP_HOST + "/moved", b""),
                    (200, None, json.dumps({"data": [{"vin": "V"}]}).encode()))
    assert got == [{"vin": "V"}], got
    assert [u for _, u, _, _ in sent] == [
        api.APP_HOST + "/cidpcar/vehicleOwner/v2/controlCars",
        api.APP_HOST + "/moved"], sent


# ----------------------------------------------------------- answer sizes ---

def _gzip_with_extra(data, extra):
    """data as gzip whose header carries an extra field of `extra` bytes
    (FEXTRA, RFC 1952), which a gzip reader reads past. urllib3 1.26 decodes
    one raw read at a time, and a read that ends inside the header comes
    back empty, before the body."""
    import gzip
    import struct
    import zlib

    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    deflated = c.compress(data) + c.flush()
    head = (bytes((0x1F, 0x8B, 8, 4, 0, 0, 0, 0, 0, 0xFF))
            + struct.pack("<H", extra) + b"x" * extra)
    out = head + deflated + struct.pack("<II", zlib.crc32(data), len(data))
    assert gzip.decompress(out) == data
    return out


def _answers():
    """Answers as a server may send them, each a function that gives a
    fresh wire: in Content-Length, in chunks and to the close, compressed -
    one decoding past a single read, one whose header runs past one - or
    in one coding urllib3 does not decode, with and without a charset, an
    error status, an empty body - and broken in the middle by a timeout, a
    reset connection or a TLS failure, cut short of its length, or not in
    the encoding it names."""
    import gzip
    import ssl

    name = "Caf" + chr(0xE9) + " " + chr(0xFC)   # past ASCII, in UTF-8
    body = json.dumps({"code": 10000000, "data": {"nickName": name}},
                      ensure_ascii=False).encode()
    jsonp = b'geetest_1({"status": "success", "msg": "caf' + bytes((0xE9,)) + b'"})'
    chunks = b"%x" % len(body) + CRLF + body + CRLF + b"0" + CRLF + CRLF
    cars = json.dumps({"data": [{"vin": "V%06d" % i, "seq": i}
                                for i in range(12000)]}).encode()
    assert len(cars) > 300_000, len(cars)

    def sized(*lines, payload=body, status=b"HTTP/1.1 200 OK"):
        return lambda: Wire(wire_head(*lines, b"Content-Length: %d" % len(payload),
                                      status=status), payload, 1)

    def broken(fail):
        return lambda: Wire(wire_head(b"Content-Length: 99999"), b"x", 4096,
                            fail=fail)

    return {
        "JSON, its charset said": sized(b"Content-Type: application/json;charset=UTF-8"),
        "JSON, no charset": sized(b"Content-Type: application/json"),
        "no Content-Type": sized(),
        "JSONP as text/javascript, past ASCII, no charset": sized(
            b"Content-Type: text/javascript", payload=jsonp),
        "gzip": sized(b"Content-Type: application/json", b"Content-Encoding: gzip",
                      payload=gzip.compress(body)),
        "gzip, decoding past one read": sized(
            b"Content-Type: application/json", b"Content-Encoding: gzip",
            payload=gzip.compress(cars)),
        "gzip whose header runs past one read": sized(
            b"Content-Type: application/json", b"Content-Encoding: gzip",
            payload=_gzip_with_extra(body, 20000)),
        # One coding, a name urllib3 has no decoder for: taken as it came.
        "identity": sized(b"Content-Encoding: identity"),
        "a coding urllib3 does not know": sized(b"Content-Encoding: utf-8"),
        # urllib3 matches a coding whole: br with a space after is no br.
        "br with a space after": sized(b"Content-Encoding: br "),
        # urllib3 2's other name for gzip; urllib3 1.26 does not know it.
        "x-gzip": sized(b"Content-Type: application/json",
                        b"Content-Encoding: x-gzip", payload=gzip.compress(body)),
        "in chunks": lambda: Wire(wire_head(b"Transfer-Encoding: chunked"), chunks, 1),
        "to the close": lambda: Wire(wire_head(b"Connection: close"), body, 1),
        "an error status": sized(b"Content-Type: text/html", payload=b"<b>busy</b>",
                                 status=b"HTTP/1.1 503 Service Unavailable"),
        "empty": sized(payload=b""),
        "a timeout": broken(TimeoutError("timed out")),
        "a reset connection": broken(ConnectionResetError(104, "reset by peer")),
        "a TLS failure": broken(ssl.SSLError(1, "bad record mac")),
        "cut short of its length": lambda: Wire(wire_head(b"Content-Length: 99999"),
                                                b"x", 4096),
        # Longer than one read: the answer is still open when decoding fails.
        "not the gzip it says": sized(b"Content-Encoding: gzip",
                                      payload=b"plain " * 11000),
    }


def _read_by(session, wire):
    """What a GET through `session` gives for an answer off `wire`: its
    status, body, text, encoding and JSON, or the error, by class and
    words - and, when the GET raised, whether the answer was closed,
    looked at while the error lives (once it is dropped, the answer's
    collection closes it anyway)."""
    session.mount("https://", Wires(wire))

    def outcome(step):
        try:
            return step()
        except Exception as e:  # noqa: BLE001
            return ("raised", type(e), str(e))

    try:
        r = session.get("https://answers.invalid/a", timeout=5)
    except Exception as e:  # noqa: BLE001
        return ("raised", type(e), str(e)), wire.closed
    return (r.status_code, r.content, r.text, r.encoding, outcome(r.json)), None


def test_both_sign_in_sessions_read_an_answer_as_requests_would():
    """The login's session and the captcha's read every answer themselves,
    to a cap, and hand the body to requests: what a call gets - the body,
    its text and JSON, or the error, by class and words - is what requests'
    own read gives, compared here with a plain requests session over the
    same wire; an answer in more than one coding, or in br, deflate or
    zstd, both refuse instead (the tests below). A timeout or a TLS
    failure in the middle of an answer is still a ConnectionError, which
    the code send takes as a captcha host it cannot reach
    (test_the_code_send_still_fails_fast_..., below). An answer that
    failed is closed: requests' own read leaves one that is not the gzip
    it says open, as urllib3 decodes outside its own guard."""
    if not _deps():
        skip("requests not installed")
    api = _api()
    import requests
    sessions = {"login": api._legacy_session,
                "captcha": load("geetest_solver").make_session}
    raised = set()
    left_open = set()
    for name, answer in _answers().items():
        stock, stock_closed = _read_by(requests.Session(), answer())
        if stock[0] == "raised":
            raised.add(stock[1])
        if stock_closed is False:
            left_open.add(name)
        for which, make in sessions.items():
            got, closed = _read_by(make(), answer())
            assert got == stock, (name, which, got, stock)
            assert closed in (None, True), (name, which)
    # The close check above tells the sessions' own close apart only where
    # requests' read leaves the answer open; were none left so, it would
    # pass whatever the sessions did.
    assert "not the gzip it says" in left_open, left_open
    # Each error requests' own read raises for a broken answer came up.
    assert {requests.exceptions.ChunkedEncodingError,
            requests.exceptions.ContentDecodingError,
            requests.exceptions.ConnectionError,
            requests.exceptions.SSLError} <= raised, raised


def _sixty_four_mib(framing):
    """An answer of 64 MiB, framed by a Content-Length, in chunks or by
    the close."""
    piece = b"x" * 65536
    if framing == "chunked":
        return Wire(wire_head(b"Transfer-Encoding: chunked"),
                    b"10000" + CRLF + piece + CRLF, 1024, b"0" + CRLF + CRLF)
    framed = (b"Content-Length: %d" % (64 << 20) if framing == "length"
              else b"Connection: close")
    return Wire(wire_head(framed), piece, 1024)


def test_a_sign_in_answer_over_a_mebibyte_is_refused_and_not_read_on():
    """The code send, the login and the vehicle list read an answer to
    1 MiB at most: one of 64 MiB - framed by a Content-Length, in chunks
    or by the close - is read to the cap and a little past it, never to
    its end, and closed, and the call fails naming the cap and the host.
    The flow shows its usual words for a failed step: the code could not
    be sent, the code was not accepted, no vehicles were found. The
    Korean fallback's own failure stays an empty garage. An answer of
    exactly the cap, in chunks, is taken, and one a byte longer refused."""
    if not _deps():
        skip("solver deps not installed")
    api = _api()
    cap = api._ANSWER_MAX_BYTES
    assert cap == load("geetest_solver")._ANSWER_MAX_BYTES == 1 << 20, cap
    login = api.urlparse(api.LOGIN_HOST).hostname
    app = api.urlparse(api.APP_HOST).hostname
    small_empty = json.dumps({"data": []}).encode()

    def run(call, *wires):
        s = api._legacy_session()
        tls = Wires(*wires)
        s.mount("https://", tls)
        with _SessionPatch(api, s), _solver_patch(api, [_GOOD_CAPTCHA]):
            try:
                return call(), tls
            except ValueError as e:
                return e, tls

    for framing in ("length", "chunked", "close"):
        for call, host in (
                (lambda: api.cidpsso_send_otp("me@example.com", idfa="A",
                                              idfv="B", max_attempts=1), login),
                (lambda: api.cidpsso_login("me@example.com", "482913",
                                           idfa="A", idfv="B"), login),
                (lambda: api.list_vehicles("tok-5150", "u-1"), app)):
            got, tls = run(call, _sixty_four_mib(framing))
            assert str(got) == f"an answer over {cap} bytes from {host}", (
                framing, host, got)
            # got is the error, alive here: its traceback holds the answer,
            # which its collection would close anyway once the error is
            # dropped, so a close seen now is the session's own.
            w = tls.wires[0]
            assert cap < w.taken <= cap + (128 << 10) and w.closed, (
                framing, host, w.taken, w.closed)
        got, tls = run(lambda: api.list_vehicles("tok-5150", "u-1"),
                       Wire(wire_head(b"Content-Length: %d" % len(small_empty)),
                            small_empty, 1),
                       _sixty_four_mib(framing))
        assert got == [], (framing, got)
        # The fallback drops its error inside list_vehicles, so this close
        # may be the answer's collection as well as the session's.
        w = tls.wires[1]
        assert cap < w.taken <= cap + (128 << 10) and w.closed, (
            framing, w.taken, w.closed)

    head = json.dumps({"data": [{"vin": "V"}], "pad": ""}).encode()
    exact = head[:-2] + b"x" * (cap - len(head)) + head[-2:]
    assert len(exact) == cap and json.loads(exact)["data"] == [{"vin": "V"}]
    chunked = b"".join(b"%x" % len(exact[i:i + 65536]) + CRLF
                       + exact[i:i + 65536] + CRLF
                       for i in range(0, cap, 65536)) + b"0" + CRLF + CRLF
    got, _ = run(lambda: api.list_vehicles("tok-5150", "u-1"),
                 Wire(wire_head(b"Transfer-Encoding: chunked"), chunked, 1))
    assert got == [{"vin": "V"}], got
    over = head[:-2] + b"x" * (cap + 1 - len(head)) + head[-2:]
    got, _ = run(lambda: api.list_vehicles("tok-5150", "u-1"),
                 Wire(wire_head(b"Content-Length: %d" % len(over)), over, 1))
    assert str(got) == f"an answer over {cap} bytes from {app}", got


def test_a_redirect_on_the_login_calls_is_followed_unread():
    """requests reads a redirect answer's body whole before it follows the
    hop (resolve_redirects: resp.content). The login session closes a
    redirect answer first, as the captcha's does, so its body - 64 MiB
    here - is not read past what came in with its head, one read buffer
    (the stand-in's 8 KiB here), and the hop is followed as before."""
    if not _deps():
        skip("solver deps not installed")
    api = _api()
    s = api._legacy_session()
    redirect = Wire(wire_head(b"Location: " + api.APP_HOST.encode() + b"/moved",
                              b"Content-Length: %d" % (64 << 20),
                              status=b"HTTP/1.1 302 Found"), b"x" * 65536, 1024)
    answer = json.dumps({"data": [{"vin": "V"}]}).encode()
    tls = Wires(redirect, Wire(wire_head(b"Content-Length: %d" % len(answer)),
                               answer, 1))
    s.mount("https://", tls)
    with _SessionPatch(api, s):
        assert api.list_vehicles("tok-5150", "u-1") == [{"vin": "V"}]
    assert tls.sent == [api.APP_HOST + "/cidpcar/vehicleOwner/v2/controlCars",
                        api.APP_HOST + "/moved"], tls.sent
    assert redirect.taken <= 8192 and redirect.closed, (
        redirect.taken, redirect.closed)


def test_an_empty_read_before_the_end_does_not_end_the_answer():
    """urllib3 1.26 decodes one raw read at a time, and a read that
    decodes to nothing - a compressed answer's header, say - comes back
    empty before the end of the answer (test_both_sign_in_sessions_...'s
    gzip whose header runs past one read, on 1.26). Both readers go on
    to the end of the stream, which closes it, and keep the rest. Each
    read asks for 1 KiB: urllib3 1.26 decodes the whole of a raw read
    before it hands any over - of 1 KiB of gzip, 1,056,768 bytes at most
    in the measure here."""
    if not _deps():
        skip("solver deps not installed")

    for module in (_api(), load("geetest_solver")):
        assert module._READ_BYTES == 1 << 10, module
        raw = _Pieces(b"ab", b"", b"", b"cd")
        r = types.SimpleNamespace(raw=raw)
        assert module._read_capped(r, 8, "an answer", "h") == b"abcd", module
        # Four pieces, and the empty read that finds the stream closed.
        assert raw.asked == [1 << 10] * 5, (module, raw.asked)
        r = types.SimpleNamespace(raw=_Pieces(b"abcd", b"", b"efgh", b"i"))
        try:
            module._read_capped(r, 8, "an answer", "h")
            raise AssertionError(f"{module.__name__}: 9 bytes kept of 8")
        except ValueError as e:
            assert str(e) == "an answer over 8 bytes from h", e


class _Pieces:
    """Stands in for urllib3's answer under _read_capped: its reads hand
    out `pieces` in turn, recording the size each asked for, and it is
    closed once they are all out. `coding` is its Content-Encoding, looked
    up as urllib3 looks it up, in lower case."""

    def __init__(self, *pieces, coding=None):
        self.pieces, self.asked = list(pieces), []
        self.headers = {} if coding is None else {"content-encoding": coding}

    def read(self, amt=None, decode_content=True):
        self.asked.append(amt)
        return self.pieces.pop(0) if self.pieces else b""

    @property
    def closed(self):
        return not self.pieces


def _listed(plain):
    """plain in a list of content codings, as a server would send it that
    applies each coding it lists: {its Content-Encoding lines: its body}.
    urllib3 decodes the last listed first, and a name it does not know
    (none, identity) as deflate, so that requests' own read gives plain
    back whole from every one."""
    import gzip
    import zlib

    gz, df = gzip.compress, (lambda b: zlib.compress(b, 9))
    return {
        (b"Content-Encoding: gzip, gzip",): gz(gz(plain)),
        (b"Content-Encoding: gzip,gzip",): gz(gz(plain)),
        (b"Content-Encoding: GZIP, Gzip",): gz(gz(plain)),
        (b"Content-Encoding: gzip", b"Content-Encoding: gzip"): gz(gz(plain)),
        (b"Content-Encoding: deflate, gzip",): gz(df(plain)),
        (b"Content-Encoding: gzip,",): df(gz(plain)),
        (b"Content-Encoding: gzip, identity",): df(gz(plain)),
    }


def test_an_answer_in_more_than_one_coding_is_refused_unread():
    """urllib3 decodes an answer's content codings one inside another:
    with urllib3 1.26, which Home Assistant 2025.6 and older install,
    266 bytes of gzip within gzip open to 64 MiB in one read. Both sign-in
    sessions refuse an answer whose Content-Encoding lists more than one -
    a comma in it, two header lines joined as urllib3 joins them, a name
    urllib3 does not know as one of them - before a byte of its body is
    read past what came in with its head (the stand-in's 8 KiB), close
    it, and name the host alone. Each body here is benign and coded as
    listed, past one read buffer, and requests' own read decodes it whole;
    over this body coded once, each of these lists fails requests' own
    read already. A list naming no coding urllib3 decodes - "identity,
    identity" - requests reads as it came, and an empty answer under each
    of these lists as empty; both are refused as well. The reader itself
    asks for nothing of such an answer."""
    if not _deps():
        skip("solver deps not installed")
    import random
    import zlib

    import requests
    api, gs = _api(), load("geetest_solver")
    plain = random.Random(5150).randbytes(24000)

    def get(session, wire):
        session.mount("https://", Wires(wire))
        try:
            return session.get("https://answers.invalid/a", timeout=5).content
        except Exception as e:  # noqa: BLE001
            return e

    def wire(lines, payload):
        return Wire(wire_head(*lines, b"Content-Length: %d" % len(payload)),
                    payload, 1)

    def refused(lines, body):
        for make in (api._legacy_session, gs.make_session):
            w = wire(lines, body)
            got = get(make(), w)
            # got is the error, alive here, so a close seen now is the
            # session's own, not the answer's collection.
            assert str(got) == ("an answer in more than one content coding "
                                "from answers.invalid"), (lines, make, got)
            assert type(got) is ValueError and w.taken <= 8192 and w.closed, (
                lines, make, type(got), w.taken, w.closed)

    for lines, body in _listed(plain).items():
        assert len(body) > 8192, (lines, len(body))
        assert get(requests.Session(), wire(lines, body)) == plain, lines
        # Over a single coding the list fails requests' own read, which
        # leaves that answer open: it is closed here, on the way out.
        stock = requests.Session()
        stock.mount("https://", Wires(wire(lines, zlib.compress(plain, 9))))
        with stock.get("https://answers.invalid/a", timeout=5, stream=True) as r:
            try:
                r.content  # noqa: B018 - the read is the check
            except requests.exceptions.ContentDecodingError:
                pass
            else:
                raise AssertionError(f"{lines}: one coding read as a list")
        refused(lines, body)

    for lines in ((b"Content-Encoding: identity, identity",),
                  (b"Content-Encoding: identity", b"Content-Encoding: identity"),
                  (b"Content-Encoding: utf-8, identity",),
                  (b"Content-Encoding: ,",)):
        assert get(requests.Session(), wire(lines, plain)) == plain, lines
        refused(lines, plain)

    for lines in _listed(plain):
        assert get(requests.Session(), wire(lines, b"")) == b"", lines
        refused(lines, b"")

    for module in (api, gs):
        for coding in ("gzip, gzip", "gzip,", ","):
            raw = _Pieces(b"{}", coding=coding)
            try:
                module._read_capped(types.SimpleNamespace(raw=raw), 8,
                                    "an answer", "h")
                raise AssertionError(f"{module.__name__}: {coding!r} was read")
            except ValueError as e:
                assert str(e) == "an answer in more than one content coding from h", e
            assert raw.asked == [], (module, coding, raw.asked)
        raw = _Pieces(b"{}", coding="gzip")
        assert module._read_capped(types.SimpleNamespace(raw=raw), 8,
                                   "an answer", "h") == b"{}", module


def test_the_sign_in_asks_for_gzip_alone():
    """requests' default asks for gzip and deflate and, beside them, br
    wherever a brotli package is installed, as on Home Assistant's
    images, and zstd where urllib3 2 finds a zstd module - Python 3.14's
    own, for urllib3 2.7.0 - both here (AsksForMore). The login session
    names gzip alone, on each of its calls as it reaches the transport:
    the code send, the login, the vehicle list and its hop through a
    redirect, and the Korean fallback. Its reader does not refuse the
    coding it names."""
    if not _deps():
        skip("solver deps not installed")
    from urllib.parse import urlsplit

    import requests
    api = _api()
    seen = []

    def answer(payload, status=b"HTTP/1.1 200 OK", location=None):
        def reply(request):
            seen.append((urlsplit(request.url).path,
                         request.headers.get("Accept-Encoding")))
            body = json.dumps(payload).encode()
            lines = [b"Content-Length: %d" % len(body)]
            if location:
                lines.insert(0, b"Location: " + location.encode())
            return Wire(wire_head(*lines, status=status), body, 1)
        return reply

    with AsksForMore():
        stock = requests.Session()
        stock.mount("https://", Wires(answer({})))
        stock.get("https://answers.invalid/a", timeout=5)
        assert seen.pop() == ("/a", AsksForMore.ASKED), seen
        s = api._legacy_session()
        s.mount("https://", Wires(
            answer({"success": True, "code": 10000000}),
            answer({"code": 10000000, "data": {"token": "t", "userId": "u"}}),
            answer({}, status=b"HTTP/1.1 302 Found",
                   location=api.APP_HOST + "/moved"),
            answer({"data": []}),
            answer({"data": [{"vin": "V"}]})))
        with _SessionPatch(api, s), _solver_patch(api, [_GOOD_CAPTCHA]):
            api.cidpsso_send_otp("me@example.com", idfa="A", idfv="B",
                                 max_attempts=1)
            api.cidpsso_login("me@example.com", "482913", idfa="A", idfv="B")
            assert api.list_vehicles("tok-5150", "u-1") == [{"vin": "V"}]
    assert seen == [(path, "gzip") for path in (
        "/cidpsso/captcha/v3/getCaptcha", "/cidpsso/user/v3/login",
        "/cidpcar/vehicleOwner/v2/controlCars", "/moved",
        "/cidpcar/vehicleOwner/v1/listControlCars")], seen
    names = [name.strip() for name in api._ACCEPT_ENCODING.split(",")]
    assert names == ["gzip"], names
    assert not set(names) & set(api._CODINGS_REFUSED), api._CODINGS_REFUSED
    for name in names:
        raw = _Pieces(b"{}", coding=name)
        assert api._read_capped(types.SimpleNamespace(raw=raw), 8,
                                "an answer", "h") == b"{}", name


def test_an_answer_in_br_or_zstd_is_refused_unread():
    """urllib3 decodes br wherever a brotli package is installed - with no
    limit under urllib3 1.26, nor under 2.7.0 with a Brotli older than
    1.2 (read, not measured) - and zstd where urllib3 2 finds a zstd
    module. Neither is asked for. Both sign-in sessions refuse an answer
    whose Content-Encoding, in lower case, is either, before a byte of
    its body is read past what came in with its head (the stand-in's
    8 KiB), close it, and name the coding and the host alone - whether
    urllib3 here would decode it or hand it over as it came. An empty one
    is refused too. requests' own read of the same answer is set beside
    where it was measured: it hands one over as it came where urllib3
    does not decode its coding; where urllib3 decodes zstd it fails on
    one labelled zstd that is not, and decodes a real one where Python's
    own zstd module (3.14) imports; and it gives an empty one with a
    Content-Length of 0 as empty. Through a brotli decoder it was not
    measured: no brotli package here. A name urllib3 does not match -
    "br " - and x-gzip are read as before
    (test_both_sign_in_sessions_read_..., above). The reader itself asks
    for nothing of a refused answer."""
    if not _deps():
        skip("solver deps not installed")
    import random

    import requests
    from urllib3.response import HTTPResponse
    api, gs = _api(), load("geetest_solver")
    plain = random.Random(5150).randbytes(24000)
    decoded = HTTPResponse.CONTENT_DECODERS

    def get(session, wire):
        session.mount("https://", Wires(wire))
        try:
            return session.get("https://answers.invalid/a", timeout=5).content
        except Exception as e:  # noqa: BLE001
            return e

    def stock(wire):
        # requests' own read leaves an answer it fails to decode open: it
        # is closed here, on the way out.
        s = requests.Session()
        s.mount("https://", Wires(wire))
        with s.get("https://answers.invalid/a", timeout=5, stream=True) as r:
            try:
                return r.content
            except requests.exceptions.ContentDecodingError as e:
                return e

    def sized(line, payload):
        return Wire(wire_head(line, b"Content-Length: %d" % len(payload)),
                    payload, 1)

    def chunked_empty(line):
        return Wire(wire_head(line, b"Transfer-Encoding: chunked"),
                    b"0" + CRLF + CRLF, 1)

    def refused(name, wire):
        for make in (api._legacy_session, gs.make_session):
            w = wire()
            got = get(make(), w)
            # got is the error, alive here, so a close seen now is the
            # session's own, not the answer's collection.
            assert str(got) == ("an answer in a content coding not asked for "
                                f"({name}) from answers.invalid"), (name, make, got)
            assert type(got) is ValueError and w.taken <= 8192 and w.closed, (
                name, make, type(got), w.taken, w.closed)

    for line, name in ((b"Content-Encoding: br", "br"),
                       (b"Content-Encoding: BR", "br"),
                       (b"Content-Encoding: Br", "br"),
                       (b"Content-Encoding: zstd", "zstd"),
                       (b"Content-Encoding: ZSTD", "zstd")):
        if name not in decoded:
            assert stock(sized(line, plain)) == plain, line
            assert stock(sized(line, b"")) == b"", line
        elif name == "zstd":
            got = stock(sized(line, plain))
            assert isinstance(got, requests.exceptions.ContentDecodingError), (
                line, got)
            assert stock(sized(line, b"")) == b"", line
        # requests' own read through a brotli decoder was not measured: no
        # brotli package here, nor on the gate's legs.
        refused(name, lambda: sized(line, plain))
        refused(name, lambda: sized(line, b""))
        refused(name, lambda: chunked_empty(line))

    try:
        from compression import zstd
    except ImportError:          # before Python 3.14
        zstd = None
    if zstd is not None and "zstd" in decoded:
        coded = zstd.compress(plain)
        assert len(coded) > 8192, len(coded)
        line = b"Content-Encoding: zstd"
        assert stock(sized(line, coded)) == plain
        refused("zstd", lambda: sized(line, coded))

    for module in (api, gs):
        for coding in ("br", "BR", "zstd", "Zstd"):
            raw = _Pieces(b"{}", coding=coding)
            try:
                module._read_capped(types.SimpleNamespace(raw=raw), 8,
                                    "an answer", "h")
                raise AssertionError(f"{module.__name__}: {coding!r} was read")
            except ValueError as e:
                assert str(e) == ("an answer in a content coding not asked for "
                                  f"({coding.lower()}) from h"), e
            assert raw.asked == [], (module, coding, raw.asked)
        for coding in ("br ", " zstd", "brotli", "x-gzip", "identity", ""):
            raw = _Pieces(b"{}", coding=coding)
            assert module._read_capped(types.SimpleNamespace(raw=raw), 8,
                                       "an answer", "h") == b"{}", (module, coding)


def test_an_answer_in_deflate_is_refused_unread():
    """urllib3 keeps every byte of a deflate answer it reads while none of
    it decodes, to try them again as raw deflate, and what follows the
    end of the stream as well, so one that decodes to nothing is read to
    its end, however long, past a cap that counts what decodes: 8 MiB
    took three times that in memory, and 26 seconds, in the measure here,
    with urllib3 1.26.20 and 2.7.0 alike. deflate is not asked for. Both
    sign-in sessions refuse an answer whose Content-Encoding, in lower
    case, is deflate, before a byte of its body is read past what came in
    with its head (the stand-in's 8 KiB), close it, and name the coding
    and the host alone. requests' own read of each is set beside: it
    decodes a real one, in zlib's wrapping or raw; it reads the whole of
    one that decodes to nothing, a whole stream of nothing and then
    zeros, and gives it as empty; it fails on one that is not deflate;
    and it gives an empty one as empty. A name urllib3 does not match -
    "deflate " - and x-deflate, which it does not decode, are read as
    before. The reader itself asks for nothing of a refused answer."""
    if not _deps():
        skip("solver deps not installed")
    import random
    import zlib

    import requests
    api, gs = _api(), load("geetest_solver")
    plain = random.Random(5150).randbytes(24000)
    to_raw = zlib.compressobj(9, zlib.DEFLATED, -15)
    raw_deflate = to_raw.compress(plain) + to_raw.flush()
    nothing = zlib.compress(b"") + bytes(64 << 10)

    def get(session, wire):
        session.mount("https://", Wires(wire))
        try:
            return session.get("https://answers.invalid/a", timeout=5).content
        except Exception as e:  # noqa: BLE001
            return e

    def stock(wire):
        # requests' own read leaves an answer it fails to decode open: it
        # is closed here, on the way out.
        s = requests.Session()
        s.mount("https://", Wires(wire))
        with s.get("https://answers.invalid/a", timeout=5, stream=True) as r:
            try:
                return r.content
            except requests.exceptions.ContentDecodingError as e:
                return e

    def sized(line, payload):
        return Wire(wire_head(line, b"Content-Length: %d" % len(payload)),
                    payload, 1)

    def chunked_empty(line):
        return Wire(wire_head(line, b"Transfer-Encoding: chunked"),
                    b"0" + CRLF + CRLF, 1)

    def refused(wire):
        for make in (api._legacy_session, gs.make_session):
            w = wire()
            got = get(make(), w)
            # got is the error, alive here, so a close seen now is the
            # session's own, not the answer's collection.
            assert str(got) == ("an answer in a content coding not asked for "
                                "(deflate) from answers.invalid"), (make, got)
            assert type(got) is ValueError and w.taken <= 8192 and w.closed, (
                make, type(got), w.taken, w.closed)

    for line in (b"Content-Encoding: deflate", b"Content-Encoding: Deflate",
                 b"Content-Encoding: DEFLATE"):
        for body in (zlib.compress(plain, 9), raw_deflate):
            assert len(body) > 8192, (line, len(body))
            assert stock(sized(line, body)) == plain, line
            refused(lambda: sized(line, body))
        w = sized(line, nothing)
        assert stock(w) == b"" and w.taken == w.size, (line, w.taken, w.size)
        refused(lambda: sized(line, nothing))
        got = stock(sized(line, plain))
        assert isinstance(got, requests.exceptions.ContentDecodingError), (
            line, got)
        refused(lambda: sized(line, plain))
        assert stock(sized(line, b"")) == b"", line
        refused(lambda: sized(line, b""))
        assert stock(chunked_empty(line)) == b"", line
        refused(lambda: chunked_empty(line))

    for line in (b"Content-Encoding: deflate ", b"Content-Encoding: x-deflate"):
        assert stock(sized(line, nothing)) == nothing, line
        for make in (api._legacy_session, gs.make_session):
            assert get(make(), sized(line, nothing)) == nothing, (line, make)

    for module in (api, gs):
        for coding in ("deflate", "Deflate", "DEFLATE"):
            raw = _Pieces(b"{}", coding=coding)
            try:
                module._read_capped(types.SimpleNamespace(raw=raw), 8,
                                    "an answer", "h")
                raise AssertionError(f"{module.__name__}: {coding!r} was read")
            except ValueError as e:
                assert str(e) == ("an answer in a content coding not asked for "
                                  "(deflate) from h"), e
            assert raw.asked == [], (module, coding, raw.asked)
        for coding in ("deflate ", " deflate", "x-deflate"):
            raw = _Pieces(b"{}", coding=coding)
            assert module._read_capped(types.SimpleNamespace(raw=raw), 8,
                                       "an answer", "h") == b"{}", (module, coding)


def test_each_coding_urllib3_decodes_beside_gzip_is_refused():
    """A tripwire. Each coding urllib3 decodes where the tests run, beside
    gzip and x-gzip (its other name for gzip), is one both readers
    refuse, so that a coding a later urllib3 comes to decode fails this
    until it is weighed; a failure names those not refused. It sees only
    the decoders installed where it runs: deflate everywhere, zstd at
    most on the gate's legs, br wherever a brotli package is installed."""
    if not _deps():
        skip("solver deps not installed")
    from urllib3.response import HTTPResponse
    more = set(HTTPResponse.CONTENT_DECODERS) - {"gzip", "x-gzip"}
    assert "deflate" in more, sorted(more)
    for module in (_api(), load("geetest_solver")):
        assert more <= set(module._CODINGS_REFUSED), (
            module.__name__, sorted(more - set(module._CODINGS_REFUSED)))


def test_a_call_that_streams_on_the_login_session_reads_for_itself():
    """No call on the login session streams its answer today. One that
    did would read it for itself, as the captcha's picture is read: the
    session's cap is not applied to it, so its 2 MiB come through whole."""
    if not _deps():
        skip("solver deps not installed")
    api = _api()
    s = api._legacy_session()
    body = b"x" * (2 << 20)
    s.mount("https://", Wires(Wire(wire_head(b"Content-Length: %d" % len(body)),
                                   body, 1)))
    with s.get(api.APP_HOST + "/big", stream=True, timeout=5) as r:
        assert b"".join(r.iter_content(65536)) == body


def test_the_code_send_still_fails_fast_on_a_captcha_host_that_stops_answering():
    """Through the captcha's real session, not a stand-in for solve():
    a /load answer whose connection times out in the middle is still a
    ConnectionError, so the code send names a captcha host it cannot reach
    after one attempt, as before. A /load answer over the cap is one failed
    attempt of each, and the last error names the cap."""
    if not _deps():
        skip("solver deps not installed")
    api = _api()
    gs = load("geetest_solver")
    real = gs.make_session
    made = []

    def make():
        s = real()
        tls = Wires(made.pop(0))
        s.mount("https://", tls)
        return s

    gs.make_session = make
    try:
        made[:] = [Wire(wire_head(b"Content-Length: 99999"), b"x", 4096,
                        fail=TimeoutError("timed out"))]
        try:
            api.cidpsso_send_otp("me@example.com", idfa="A", idfv="B")
            raise AssertionError("a /load that stopped answering was retried")
        except api.GeelyCaptchaUnreachableError as e:
            assert str(e) == ("cannot reach https://captcha4.geely.com from this "
                              "Home Assistant host (ReadTimeoutError: None: "
                              "Read timed out.)"), str(e)
        assert made == []
        made[:] = [_sixty_four_mib("length"), _sixty_four_mib("chunked")]
        try:
            api.cidpsso_send_otp("me@example.com", idfa="A", idfv="B",
                                 max_attempts=2)
            raise AssertionError("a /load over the cap was taken")
        except RuntimeError as e:
            assert str(e) == ("captcha solver failed all 2 attempts: captcha "
                              "solve threw: an answer over 1048576 bytes from "
                              "captcha4.geely.com"), str(e)
        assert made == []
    finally:
        gs.make_session = real


# ------------------------------------------------------- an answer's time ---

_DRIP_BODY = json.dumps({"code": "1000", "pad": "p" * 100}).encode()
_LARGE_BODY = b"x" * (512 * 1024)


def _padded_head(size, length, interim=False):
    """An answer's head of `size` bytes in all, its blank lines included:
    its status line and its Content-Length (`length`), padded with X-Pad
    header lines of up to 64 KiB each - or, with `interim`, preceded by
    interim answers (100 Continue) of one such line each. It leaves its
    connection open, as an answer may."""
    final = [b"HTTP/1.1 200 X", b"Content-Length: %d" % length]
    left = size - len(CRLF.join(final + [b"", b""]))
    pieces = []
    while left > 0:
        extra = len(b"HTTP/1.1 100 Continue") + 4 if interim else 0
        line = min(left - extra, 65536)
        assert line > len(b"X-Pad: ") + 2, left
        pad = b"X-Pad: " + b"p" * (line - 9) + CRLF
        pieces.append(b"HTTP/1.1 100 Continue" + CRLF + pad + CRLF if interim else pad)
        left -= len(pieces[-1])
    if interim:
        head = b"".join(pieces) + CRLF.join(final + [b"", b""])
    else:
        head = CRLF.join(final) + CRLF + b"".join(pieces) + CRLF
    assert len(head) == size, (len(head), size)
    return head


def _headed(kind, size):
    """An answer whose head is `size` bytes in all (_padded_head): "lines"
    and "interim" with _DRIP_BODY, "large" in header lines with _LARGE_BODY,
    sent with its head in one write; "longline" a short head with one
    header line of `size` bytes, past http.client's 64 KiB; "both" that
    line after three of 64 KiB, so that reading it takes the head past 256
    KiB as well."""
    if kind == "longline":
        return CRLF.join([b"HTTP/1.1 200 X", b"Content-Length: %d" % len(_DRIP_BODY),
                          b"X-Pad: " + b"p" * size, b"", b""]) + _DRIP_BODY
    if kind == "both":
        first = CRLF.join([b"HTTP/1.1 200 X", b"Content-Length: %d" % len(_DRIP_BODY)]) + CRLF
        first += (b"X-Pad: " + b"p" * (65536 - 9) + CRLF) * 3
        assert size > 65536 and len(first) <= 256 * 1024 < len(first) + 65537, len(first)
        return first + b"X-Pad: " + b"p" * size + CRLF + CRLF + _DRIP_BODY
    body = _LARGE_BODY if kind == "large" else _DRIP_BODY
    return _padded_head(size, len(body), interim=kind == "interim") + body


class _Dripper:
    """A local TLS server (127.0.0.1, a certificate made for the test) for
    the sign-in sessions' answer time. /ok answers at once and keeps the
    connection open; /drip/<part>/<count> sends an answer of _DRIP_BODY
    whose part comes a piece each 0.1 s for `count` pieces, then the rest,
    and closes: "status" from the status line's start, "headers" from a
    header line's, "length", "chunked" or "close" from a body framed so,
    "interim" as `count` interim answers (100 Continue) before it, and
    "trailer" as `count` lines of a chunked answer's trailer. With "/keep"
    after it, the answer leaves out "Connection: close" and the connection
    is read on, as after /ok. It stops once a write fails, as one does soon
    after the client lets the connection go. /head/<kind>/<size> sends
    _headed(kind, size) and reads on, as after /ok. `accepted` counts the
    connections it took."""

    def __init__(self):
        import datetime as dt
        import ipaddress
        import socket
        import ssl
        import threading
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
        now = dt.datetime.now(dt.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - dt.timedelta(days=1))
                .not_valid_after(now + dt.timedelta(days=1))
                .add_extension(x509.BasicConstraints(ca=True, path_length=None),
                               critical=True)
                .add_extension(x509.SubjectAlternativeName(
                    [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
                .sign(key, hashes.SHA256()))
        self.tmp = tempfile.mkdtemp(prefix="geely-time-")
        self.cert = os.path.join(self.tmp, "cert.pem")
        key_path = os.path.join(self.tmp, "key.pem")
        with open(self.cert, "wb") as f:
            f.write(cert.public_bytes(serialization.Encoding.PEM))
        with open(key_path, "wb") as f:
            f.write(key.private_bytes(serialization.Encoding.PEM,
                                      serialization.PrivateFormat.TraditionalOpenSSL,
                                      serialization.NoEncryption()))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self.cert, key_path)
        self.accepted = 0
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.url = f"https://127.0.0.1:{self.port}"

        def accept():
            while True:
                try:
                    raw, _ = self.sock.accept()
                except OSError:
                    return  # closed
                self.accepted += 1
                try:
                    conn = ctx.wrap_socket(raw, server_side=True)
                except OSError:
                    raw.close()
                    continue
                threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()

    @staticmethod
    def _dripped(part, count, keep=False):
        """(first, pieces, rest) of the answer whose `part` drips."""
        framing = {"chunked": [b"Transfer-Encoding: chunked"],
                   "trailer": [b"Transfer-Encoding: chunked"], "close": []}.get(
            part, [b"Content-Length: %d" % len(_DRIP_BODY)])
        head = CRLF.join([b"HTTP/1.1 200 X", *framing, b"X-Pad: " + b"p" * 100,
                          *([] if keep else [b"Connection: close"]), b"", b""])
        body = _DRIP_BODY
        if part in ("chunked", "trailer"):
            body = b"%x" % len(body) + CRLF + body + CRLF + b"0" + CRLF
            body += b"" if part == "trailer" else CRLF
        answer = head + body
        if part == "interim":
            return b"", [b"HTTP/1.1 100 Continue" + CRLF + CRLF] * count, answer
        if part == "trailer":
            return answer, [b"X-Trailer: t" + CRLF] * count, CRLF
        start = {"status": 0, "headers": answer.index(b"X-Pad")}.get(part, len(head))
        return (answer[:start], [answer[i:i + 1] for i in range(start, start + count)],
                answer[start + count:])

    def _serve(self, conn):
        import time
        try:
            got = b""
            while True:
                while CRLF + CRLF not in got:
                    piece = conn.recv(4096)
                    if not piece:
                        return
                    got += piece
                request, _, got = got.partition(CRLF + CRLF)
                bits = request.split(b" ", 2)[1].decode().strip("/").split("/")
                if bits[0] == "ok":
                    conn.sendall(CRLF.join([b"HTTP/1.1 200 X", b"Content-Length: %d"
                                            % len(_DRIP_BODY), b"", b""]) + _DRIP_BODY)
                    continue
                if bits[0] == "head":
                    conn.sendall(_headed(bits[1], int(bits[2])))
                    continue
                keep = bits[3:] == ["keep"]
                first, pieces, rest = self._dripped(bits[1], int(bits[2]), keep)
                conn.sendall(first)
                for piece in pieces:
                    time.sleep(0.1)
                    conn.sendall(piece)
                conn.sendall(rest)
                if not keep:
                    return
        except OSError:
            pass  # the client let the connection go
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def trusted(self, session):
        """`session` with this server's certificate trusted on the context
        its https adapter made. The name is matched by urllib3 against the
        certificate's address, as it does for an address in a URL, so the
        context's own check is set aside; the certificate is still verified."""
        import ssl
        pool_kw = session.get_adapter(self.url).poolmanager.connection_pool_kw
        ctx = pool_kw["ssl_context"]
        ctx.check_hostname = False
        ctx.load_verify_locations(cafile=self.cert)
        assert ctx.verify_mode == ssl.CERT_REQUIRED
        return session

    def close(self):
        self.sock.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


@contextlib.contextmanager
def _answer_seconds(module, seconds):
    """module._ANSWER_SECONDS made `seconds` for the calls inside: an
    answer takes its time as its request is sent."""
    saved = module._ANSWER_SECONDS
    module._ANSWER_SECONDS = seconds
    try:
        yield
    finally:
        module._ANSWER_SECONDS = saved


def test_a_sign_in_answer_is_let_go_a_minute_after_its_request():
    """Each read on the two sign-in sessions waits up to the call's timeout
    (20 s on the login session, 15 s on the captcha's), so an answer that
    came a byte at a time, each well within that, was read for as long as
    it kept coming, and so were interim answers (100 Continue) and a
    chunked answer's trailer, which http.client reads one after another
    with no count. Now none is read further once _ANSWER_SECONDS have
    passed since its request was sent: in its status line, its headers or
    interim answers, requests' ReadTimeout, and in its body however framed
    or its trailer, _read_capped's ConnectionError - the class and the
    words of a read that timed out, the pool named as urllib3's. One that
    comes slowly but ends in time is read whole. Through the real sessions
    and adapters, urllib3 and http.client, against a local TLS server; the
    minute made half a second, forty pieces at 0.1 s taking four. Each case
    starts on a connection already open, so the time measured is the
    answer's, and only the cut answer has the half second."""
    if not _deps():
        skip("solver deps not installed")
    import time

    import requests
    api = _api()
    gs = load("geetest_solver")
    assert api._ANSWER_SECONDS == gs._ANSWER_SECONDS == 60
    server = _Dripper()
    try:
        for name, make, module in (("login", api._legacy_session, api),
                                   ("captcha", gs.make_session, gs)):
            s = server.trusted(make())
            for part in ("status", "headers", "interim",
                         "length", "chunked", "close", "trailer"):
                # A cut answer takes its connection with it: this opens the
                # next one, in an answer's usual time.
                assert s.get(server.url + "/ok", timeout=5).content == _DRIP_BODY
                with _answer_seconds(module, 0.5):
                    began = time.monotonic()
                    try:
                        s.get(f"{server.url}/drip/{part}/40", timeout=5)
                        raise AssertionError(f"{name}: /drip/{part}/40 was read")
                    except requests.exceptions.RequestException as e:
                        err = e
                    took = time.monotonic() - began
                head = part in ("status", "headers", "interim")
                assert type(err) is (requests.exceptions.ReadTimeout if head else
                                     requests.exceptions.ConnectionError), (name, part, err)
                assert str(err) == (
                    f"HTTPSConnectionPool(host='127.0.0.1', port={server.port}): "
                    "Read timed out." + (" (read timeout=5)" if head else "")), (
                        name, part, str(err))
                # Read whole, the forty pieces would take four seconds.
                assert 0.5 <= took < 3.5, (name, part, took)
            with _answer_seconds(module, 3):
                got = s.get(server.url + "/drip/length/5", timeout=5)
            assert got.status_code == 200 and got.content == _DRIP_BODY, (name, got)
            s.close()
    finally:
        server.close()


def test_a_sign_in_session_keeps_its_connection_and_a_cut_answer_ends_one():
    """The answer time is each answer's, from its own request: two answers
    on one connection are read as before, the connection kept between
    them, and so is a slow answer that ends in time. An answer cut at the
    time takes its connection with it - each cut one here leaves its
    connection open, as an answer may, and is still arriving, so only the
    cut ends it - and the next call opens another and reads its own answer
    whole, not the rest of the cut one. A captcha picture read for itself
    (fetch_image, stream=True) is let go as well, and fetch_image then
    fails as for a host that stopped answering."""
    if not _deps():
        skip("solver deps not installed")
    import requests
    api = _api()
    gs = load("geetest_solver")
    server = _Dripper()
    saved = gs._FALLBACK_CAPTCHA_HOST
    try:
        for make, module in ((api._legacy_session, api), (gs.make_session, gs)):
            s = server.trusted(make())
            before = server.accepted
            for _ in range(2):
                assert s.get(server.url + "/ok", timeout=5).content == _DRIP_BODY
            assert server.accepted == before + 1, server.accepted - before
            # Not cut, an answer from /keep leaves its connection to the
            # next call: the new connections below are the cuts' doing.
            got = s.get(f"{server.url}/drip/length/2/keep", timeout=5)
            assert got.content == _DRIP_BODY, got
            assert s.get(server.url + "/ok", timeout=5).content == _DRIP_BODY
            assert server.accepted == before + 1, server.accepted - before
            for opened, (part, error) in enumerate((
                    ("status", requests.exceptions.ReadTimeout),
                    ("length", requests.exceptions.ConnectionError),
                    ("trailer", requests.exceptions.ConnectionError)), start=2):
                with _answer_seconds(module, 0.5):
                    try:
                        s.get(f"{server.url}/drip/{part}/40/keep", timeout=5)
                        raise AssertionError(f"/drip/{part}/40/keep was read")
                    except requests.exceptions.RequestException as e:
                        assert type(e) is error, (part, e)
                assert s.get(server.url + "/ok", timeout=5).content == _DRIP_BODY
                assert server.accepted == before + opened, (part, server.accepted - before)
            s.close()
        # The picture: the session's fallback host made the local server's.
        gs._FALLBACK_CAPTCHA_HOST = f"127.0.0.1:{server.port}"
        s = server.trusted(gs.make_session())
        try:
            with _answer_seconds(gs, 0.5):
                gs.fetch_image(s, [], "drip/length/40")
            raise AssertionError("a picture past its time was taken")
        except RuntimeError as e:
            assert str(e) == ("image fetch failed: HTTPSConnectionPool(host="
                              f"'127.0.0.1', port={server.port}): Read timed out."), str(e)
        s.close()
    finally:
        gs._FALLBACK_CAPTCHA_HOST = saved
        server.close()


def test_a_refused_connection_is_worded_as_through_a_plain_session():
    """urllib3 names its pool in the words of its errors and prints the
    connection: the sign-in sessions' pool keeps the name of urllib3's and
    their connections stay urllib3's own, so a connection refused reads
    through each of them word for word as through a plain requests
    session (an object's address in urllib3 1.26's words aside)."""
    if not _deps():
        skip("solver deps not installed")
    import re
    import socket

    import requests
    api = _api()
    gs = load("geetest_solver")
    # Bound and not listening, the port refuses as a closed one does, and
    # no other socket can take it meanwhile.
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    url = f"https://127.0.0.1:{probe.getsockname()[1]}/ok"

    def words(session):
        try:
            session.get(url, timeout=5)
            raise AssertionError(f"{url} answered")
        except requests.exceptions.ConnectionError as e:
            return type(e), re.sub(r"0x[0-9A-Fa-f]+", "0x", str(e))
        finally:
            session.close()

    try:
        plain = words(requests.Session())
        assert re.search(r"HTTPSConnectionPool\(host='127\.0\.0\.1'.*"
                         r"HTTPSConnection(\(host=| object at)", plain[1]), plain
        for make in (api._legacy_session, gs.make_session):
            got = words(make())
            assert got == plain, (make.__name__, got, plain)
    finally:
        probe.close()


def test_a_sign_in_answer_s_head_is_read_to_256_kib():
    """On both sign-in sessions an answer's head - its status line, its
    header lines and any interim answers (100 Continue) before them - is
    read to 256 KiB in all (api._HEAD_MAX and geetest_solver's copy): one
    exactly that long is read whole, and so is one sent in the same write
    as a 512 KiB body, which is not counted, and each leaves its connection
    to the next call; one a byte longer - in header lines, or in interim
    answers each well within it - fails as http.client's refusal of too
    many header lines fails through urllib3, a connection aborted, and
    takes its connection with it - each answer here leaves its connection
    open, as an answer may, so only the refusal ends it. http.client's own
    refusal of a header line past 64 KiB stands beside it, and such a line
    is refused as past 256 KiB when the 64 KiB and a byte that http.client
    reads of it take the head past 256 KiB.
    Through the real sessions and adapters, urllib3 and http.client, against
    a local TLS server."""
    if not _deps():
        skip("solver deps not installed")
    import requests
    api = _api()
    gs = load("geetest_solver")
    budget = api._HEAD_MAX
    assert budget == gs._HEAD_MAX == 256 * 1024
    refused = ("('Connection aborted.', HTTPException('got more than "
               f"{budget} bytes when reading status and header lines'))")
    too_long = ("('Connection aborted.', LineTooLong('got more than 65536 bytes "
                "when reading header line'))")
    server = _Dripper()
    try:
        for make in (api._legacy_session, gs.make_session):
            s = server.trusted(make())
            assert s.get(server.url + "/ok", timeout=10).content == _DRIP_BODY
            before = server.accepted
            for kind in ("lines", "interim", "large"):
                got = s.get(f"{server.url}/head/{kind}/{budget}", timeout=10)
                assert got.status_code == 200, (make.__name__, kind, got)
                assert got.content == (_LARGE_BODY if kind == "large" else _DRIP_BODY), (
                    make.__name__, kind)
            # Read whole, each left its connection to the next call.
            assert s.get(server.url + "/ok", timeout=10).content == _DRIP_BODY
            assert server.accepted == before, (make.__name__, server.accepted - before)
            for path, words in ((f"head/lines/{budget + 1}", refused),
                                (f"head/interim/{budget + 1}", refused),
                                ("head/both/70000", refused),
                                ("head/longline/300000", too_long)):
                # An open connection first: the refused answer takes it.
                assert s.get(server.url + "/ok", timeout=10).content == _DRIP_BODY
                before = server.accepted
                try:
                    s.get(f"{server.url}/{path}", timeout=10)
                    raise AssertionError(f"{make.__name__}: /{path} was read")
                except requests.exceptions.ConnectionError as e:
                    assert type(e) is requests.exceptions.ConnectionError, (path, e)
                    assert str(e) == words, (make.__name__, path, str(e))
                assert s.get(server.url + "/ok", timeout=10).content == _DRIP_BODY
                assert server.accepted == before + 1, (make.__name__, path)
            s.close()
    finally:
        server.close()


def test_an_answer_s_body_is_read_through_its_own_reader():
    """_AnswerInTime - api.py's and geetest_solver's copy - reads an
    answer's head through _HeadCounted and gives the answer its own reader
    back once the head is read, a refused head too; a status line
    http.client cannot read closes the answer, which leaves it no reader at
    all, as without the count. Over a socket pair."""
    if not _deps():
        skip("solver deps not installed")
    import http.client
    import io
    import socket
    import threading

    budget = _api()._HEAD_MAX
    cases = ((_padded_head(300, 5) + b"hello", None),
             (_padded_head(budget + 1, 5) + b"hello", http.client.HTTPException),
             (b"XTTP/1.1 200 X" + CRLF + CRLF, http.client.BadStatusLine))
    for module in (_api(), load("geetest_solver")):
        for sent, error in cases:
            ours, theirs = socket.socketpair()

            def send(data=sent, peer=theirs):
                try:
                    peer.sendall(data)
                except OSError:
                    pass  # the answer was let go before all of it was read

            writer = threading.Thread(target=send, daemon=True)
            writer.start()
            resp = module._AnswerInTime(ours)
            try:
                resp.begin()
                assert error is None, (module.__name__, error)
                assert type(resp.fp) is io.BufferedReader, module.__name__
                assert resp.read() == b"hello", module.__name__
            except http.client.HTTPException as e:
                assert type(e) is error, (module.__name__, e)
                if error is http.client.BadStatusLine:
                    assert resp.fp is None, (module.__name__, resp.fp)
                else:
                    assert str(e) == (f"got more than {budget} bytes when reading "
                                      "status and header lines"), e
                    assert type(resp.fp) is io.BufferedReader, (module.__name__, resp.fp)
            finally:
                resp.close()
                ours.close()
                theirs.close()
                writer.join(5)


def test_a_head_is_refused_as_the_line_that_takes_it_past_comes():
    """_AnswerInTime - api.py's and geetest_solver's copy - refuses a head
    as the line that takes it past _HEAD_MAX is read: a server that sends
    more than that in whole header lines and then holds its connection
    open, the head not ended, is answered at once, not when the rest of
    the head comes or the connection closes - nothing waits for it, and
    none of its header lines is parsed. Over a socket pair whose reads
    give up after 5 s; the line that takes the head past is the last one
    sent, so a refusal one read late would wait too."""
    if not _deps():
        skip("solver deps not installed")
    import http.client
    import socket
    import threading
    import time

    budget = _api()._HEAD_MAX
    line = b"X-Pad: " + b"p" * (65536 - 9) + CRLF
    head = b"HTTP/1.1 200 X" + CRLF + line * 4
    assert len(line) == 65536 and len(head) > budget >= len(head) - len(line), len(head)
    for module in (_api(), load("geetest_solver")):
        ours, theirs = socket.socketpair()
        ours.settimeout(5)
        held = threading.Event()

        def send(peer=theirs, done=held):
            try:
                peer.sendall(head)
            except OSError:
                pass  # the answer was let go before all of it was read
            done.wait(10)  # the head never ends; the connection stays open

        writer = threading.Thread(target=send, daemon=True)
        writer.start()
        resp = module._AnswerInTime(ours)
        started = time.monotonic()
        try:
            resp.begin()
            raise AssertionError(f"{module.__name__}: the head was read")
        except http.client.HTTPException as e:
            took = time.monotonic() - started
            assert type(e) is http.client.HTTPException, (module.__name__, e)
            assert str(e) == (f"got more than {budget} bytes when reading "
                              "status and header lines"), e
            assert took < 4, (module.__name__, took)
        finally:
            held.set()
            resp.close()
            ours.close()
            theirs.close()
            writer.join(5)


def test_an_answer_s_begin_passes_on_what_it_is_given():
    """_AnswerInTime.begin() - api.py's and geetest_solver's copy - hands
    http.client's begin() what it is given, its head read through
    _HeadCounted all the same: CPython 3.15 passes it _max_headers when a
    connection sets max_response_headers, and CPython's main branch passes
    support_continue to every answer. With http.client's begin() stood in
    for."""
    if not _deps():
        skip("solver deps not installed")
    import http.client
    import io
    import socket

    seen = []
    real = http.client.HTTPResponse.begin

    def stand_in(self, *args, **kwargs):
        seen.append((type(self.fp).__name__, args, kwargs))

    http.client.HTTPResponse.begin = stand_in
    try:
        for module in (_api(), load("geetest_solver")):
            ours, theirs = socket.socketpair()
            resp = module._AnswerInTime(ours)
            try:
                del seen[:]
                resp.begin()
                resp.begin(_max_headers=7)
                resp.begin(support_continue=True, _max_headers=None)
                assert seen == [("_HeadCounted", (), {}),
                                ("_HeadCounted", (), {"_max_headers": 7}),
                                ("_HeadCounted", (), {"support_continue": True,
                                                      "_max_headers": None})], (
                    module.__name__, seen)
                assert type(resp.fp) is io.BufferedReader, (module.__name__, resp.fp)
            finally:
                resp.close()
                ours.close()
                theirs.close()
    finally:
        http.client.HTTPResponse.begin = real


def test_no_read_is_begun_once_an_answer_s_time_is_up():
    """_ReadsInTime - api.py's, which the login session's and the Geely EM
    platform's answers read through, and geetest_solver's copy - checks the
    time before it asks its socket's reader for anything, counting from
    when it was made - as the request was sent - not from the first byte;
    and closing it closes that reader."""
    if not _deps():
        skip("solver deps not installed")
    import time

    class _Reader:
        def __init__(self, first_wait=0.0):
            self.reads = 0
            self.closed = False
            self._first_wait = first_wait

        def readinto(self, buffer):
            if not self.reads:
                time.sleep(self._first_wait)
            self.reads += 1
            buffer[:1] = b"x"
            return 1

        def close(self):
            self.closed = True

    def refused(reads):
        try:
            reads.readinto(bytearray(4))
        except TimeoutError as e:
            return str(e)
        raise AssertionError("a read was begun past the answer's time")

    for module in (_api(), load("geetest_solver")):
        saved = module._ANSWER_SECONDS
        try:
            module._ANSWER_SECONDS = 1
            beneath = _Reader()
            reads = module._ReadsInTime(beneath)
            assert reads.readinto(bytearray(4)) == 1 and beneath.reads == 1
            time.sleep(1.1)
            assert refused(reads) == ("an answer still arriving after 1 s "
                                      "was not read further"), module.__name__
            assert beneath.reads == 1
            reads.close()
            assert beneath.closed and reads.closed
            # A first read that took the whole time leaves none for a second.
            beneath = _Reader(first_wait=1.1)
            reads = module._ReadsInTime(beneath)
            assert reads.readinto(bytearray(4)) == 1
            refused(reads)
            assert beneath.reads == 1
        finally:
            module._ANSWER_SECONDS = saved


# ------------------------------------------------------------- otp + login ---

def _solver_patch(api, results):
    """Sequence of solve() outcomes: dicts are returned, exceptions raised."""
    gs = load("geetest_solver")
    seq = list(results)

    def _solve(**kw):
        r = seq.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    class _Ctx:
        def __enter__(self):
            self.orig = gs.solve
            gs.solve = _solve

        def __exit__(self, *exc):
            gs.solve = self.orig
    return _Ctx()


_GOOD_CAPTCHA = {"status": "success", "data": {
    "result": "success", "pass_token": "pt", "lot_number": "ln",
    "captcha_output": "co", "gen_time": 1}}


def test_a_solved_captcha_sends_the_otp_email_request():
    if not _deps():
        skip("solver deps not installed")
    api = _api()
    session = _Session({"success": True, "code": 10000000})
    with _solver_patch(api, [_GOOD_CAPTCHA]), _SessionPatch(api, session):
        resp = api.cidpsso_send_otp("user@example.com", "AU")
    assert resp.get("success") is True
    method, url, headers, body = session.calls[0]
    assert url.endswith("/cidpsso/captcha/v3/getCaptcha")
    assert body["email"] == "user@example.com"
    assert body["passToken"] == "pt" and body["captchaScene"] == "101"


def test_a_rejected_solve_is_retried_until_one_passes():
    """The solver is ~85% accurate - a miss must burn a retry, not the flow."""
    if not _deps():
        skip("solver deps not installed")
    api = _api()
    session = _Session({"success": True, "code": 10000000})
    miss = {"status": "success", "data": {"result": "fail"}}
    with _solver_patch(api, [miss, ValueError("solver blew up"), _GOOD_CAPTCHA]), \
            _SessionPatch(api, session):
        resp = api.cidpsso_send_otp("user@example.com", "AU")
    assert resp.get("success") is True
    assert len(session.calls) == 1, "only the good solve may reach the server"


def test_a_server_rejection_returns_the_last_response_for_the_flow_to_show():
    if not _deps():
        skip("solver deps not installed")
    api = _api()
    session = _Session({"code": 500, "message": "rate limited"})
    with _solver_patch(api, [_GOOD_CAPTCHA, _GOOD_CAPTCHA]), _SessionPatch(api, session):
        resp = api.cidpsso_send_otp("user@example.com", "AU", max_attempts=2)
    assert resp == {"code": 500, "message": "rate limited"}
    assert len(session.calls) == 2


def test_an_unreachable_captcha_host_is_named_with_the_transports_reason():
    """The setup flow logs this error without a traceback, and at the
    default log level the traceback's chain was where a name that did not
    resolve, a refused connection or a reset one showed. The error requests
    wrapped says it: a MaxRetryError's reason - its own text names the
    request's URL, which for the verify call carries the captcha proof - or
    the error as it came, a ProtocolError for a connection aborted
    mid-request. An error that wraps nothing gives its class. The debug
    line each attempt writes says the same, and no more."""
    if not _deps():
        skip("solver deps not installed")
    import logging
    import requests
    from urllib3.exceptions import ConnectTimeoutError, MaxRetryError, ProtocolError
    api = _api()
    lines = []

    class _Lines(logging.Handler):
        def emit(self, record):
            lines.append(logging.Formatter().format(record))

    reason = ConnectTimeoutError("Connection to captcha4.geely.com timed out. (connect timeout=15)")
    aborted = ProtocolError("Connection aborted.",
                            ConnectionResetError(104, "Connection reset by peer"))
    for cause, said in (
            (requests.exceptions.ConnectTimeout(MaxRetryError(
                None, "/verify?w=W-PROOF&process_token=PT-PROOF", reason=reason)),
             "(ConnectTimeoutError: Connection to captcha4.geely.com timed out. "
             "(connect timeout=15))"),
            (requests.exceptions.ConnectionError(MaxRetryError(
                None, "/verify?w=W-PROOF&process_token=PT-PROOF")), "(ConnectionError)"),
            (requests.exceptions.ConnectionError(aborted),
             "(ProtocolError: ('Connection aborted.', "
             "ConnectionResetError(104, 'Connection reset by peer')))"),
            (requests.exceptions.ConnectionError(), "(ConnectionError)")):
        session = _Session({"success": True})
        lines.clear()
        handler, level = _Lines(level=logging.DEBUG), api._LOGGER.level
        api._LOGGER.addHandler(handler)
        api._LOGGER.setLevel(logging.DEBUG)
        try:
            with _solver_patch(api, [cause]), _SessionPatch(api, session):
                try:
                    api.cidpsso_send_otp("user@example.com", "AU")
                except api.GeelyCaptchaUnreachableError as e:
                    assert str(e) == ("cannot reach https://captcha4.geely.com from this "
                                      f"Home Assistant host {said}"), str(e)
                    assert "PROOF" not in str(e), str(e)
                else:
                    raise AssertionError("an unreachable captcha host was not said as such")
        finally:
            api._LOGGER.removeHandler(handler)
            api._LOGGER.setLevel(level)
        assert session.calls == [], "nothing may be sent past a dead captcha host"
        attempt = [line for line in lines if "could not reach the host" in line]
        assert attempt == [f"captcha attempt 1 could not reach the host: {said[1:-1]}"], lines
        assert not any("PROOF" in line for line in lines), lines


def test_a_refused_code_send_is_logged_at_debug_without_the_address():
    """redact() goes by key name: a refusal worded around the address or the
    install's identifiers the send carried logged them whole."""
    if not _deps():
        skip("solver deps not installed")
    import logging
    api = _api()
    email = "owner@example.com"
    idfa = "AAAAAAAA-1111-2222-3333-444444444444"
    idfv = "BBBBBBBB-5555-6666-7777-888888888888"
    session = _Session({"code": 500, "message": f"denied for {email} / {idfa} / {idfv}"})
    lines = []

    class _Lines(logging.Handler):
        def emit(self, record):
            lines.append(logging.Formatter().format(record))

    handler, level = _Lines(level=logging.DEBUG), api._LOGGER.level
    api._LOGGER.addHandler(handler)
    api._LOGGER.setLevel(logging.DEBUG)
    try:
        with _solver_patch(api, [_GOOD_CAPTCHA]), _SessionPatch(api, session):
            api.cidpsso_send_otp(email, "AU", max_attempts=1, idfa=idfa, idfv=idfv)
    finally:
        api._LOGGER.removeHandler(handler)
        api._LOGGER.setLevel(level)
    refused = [line for line in lines if "server-rejected" in line]
    assert len(refused) == 1, lines
    for value in (email, idfa, idfv):
        assert value not in refused[0] and api._mask(value) in refused[0], refused


def test_all_attempts_missing_raises_with_the_last_error():
    if not _deps():
        skip("solver deps not installed")
    api = _api()
    session = _Session({"success": True})
    miss = {"status": "success", "data": {"result": "fail"}}
    with _solver_patch(api, [miss, miss]), _SessionPatch(api, session):
        try:
            api.cidpsso_send_otp("user@example.com", "AU", max_attempts=2)
        except RuntimeError as e:
            assert "all 2 attempts" in str(e)
        else:
            raise AssertionError("total failure returned silently")
    assert session.calls == []


def test_login_exchanges_the_code_with_the_email_login_type():
    if not _deps():
        skip("requests not installed")
    api = _api()
    session = _Session({"data": {"token": "tok", "userId": "u"}})
    with _SessionPatch(api, session):
        resp = api.cidpsso_login("user@example.com", "123456", "AU",
                                 idfa="A", idfv="B")
    assert resp["data"]["token"] == "tok"
    _, url, headers, body = session.calls[0]
    assert url.endswith("/cidpsso/user/v3/login")
    assert body["code"] == "123456"
    assert body["loginType"] == 3 and body["accountType"] == 2
    assert headers["countrycode"] == "AU"


def test_the_vehicle_list_needs_the_token_and_tolerates_an_empty_account():
    if not _deps():
        skip("requests not installed")
    api = _api()
    session = _Session({"data": [{"vin": FAKE_VIN}]})
    with _SessionPatch(api, session):
        cars = api.list_vehicles("tok-1", "u-1", "AU")
    assert cars == [{"vin": FAKE_VIN}]
    _, url, headers, _ = session.calls[0]
    assert url.endswith("/cidpcar/vehicleOwner/v2/controlCars")
    assert headers["token"] == "tok-1" and headers["userid"] == "u-1"
    empty = _Session({"code": 200})
    with _SessionPatch(api, empty):
        assert api.list_vehicles("tok-1") == []


def test_a_non_empty_garage_never_touches_the_apac_fallback():
    """The safety property of the #32 fallback, and the one worth pinning hardest:
    every account that lists cars today must take exactly the same single request
    it always took. If this test ever fails, working installs are at risk."""
    if not _deps():
        skip("requests not installed")
    api = _api()
    session = _Session({"data": [{"vin": FAKE_VIN}]})
    with _SessionPatch(api, session):
        assert api.list_vehicles("tok-1", "u-1", "AU") == [{"vin": FAKE_VIN}]
    assert len(session.calls) == 1, session.calls
    assert "m-lcmsam-kr" not in session.calls[0][1]


def test_an_empty_garage_falls_back_to_the_korean_v1_endpoint():
    """#32: an Australian account authenticates on the global gateway and finds an
    empty garage there, while its own app reads the cars from the KR host."""
    if not _deps():
        skip("requests not installed")
    api = _api()
    session = _Session({"data": []}, {"data": [{"vin": FAKE_VIN}]})
    with _SessionPatch(api, session):
        cars = api.list_vehicles("tok-1", "u-1", "AU")
    assert cars == [{"vin": FAKE_VIN}]
    assert len(session.calls) == 2, session.calls
    first, second = session.calls[0][1], session.calls[1][1]
    assert first.endswith("/cidpcar/vehicleOwner/v2/controlCars")
    assert second == ("https://m-lcmsam-kr.geely.com"
                      "/cidpcar/vehicleOwner/v1/listControlCars")
    # Same token on both, and nothing new invented for the second request.
    assert session.calls[1][2] == session.calls[0][2]


def test_the_vehicle_list_leaves_a_diagnosable_trail_without_leaking_vins():
    """#32 again, from lanpup: an owner hit "no vehicles", turned DEBUG on, and
    the discovery step logged nothing at all. It now logs record counts at
    each stage - and counts only, never the records, which carry the VIN."""
    if not _deps():
        skip("requests not installed")
    import logging
    api = _api()

    records = []

    class _Capture(logging.Handler):
        def emit(self, r):
            records.append(r.getMessage())

    logger = logging.getLogger(api.__name__)
    h = _Capture()
    logger.addHandler(h)
    old_level = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        # v2 empty, KR fallback also empty: the case that used to be silent.
        session = _Session({"data": []}, {"data": []})
        with _SessionPatch(api, session):
            assert api.list_vehicles("tok-1", "u-1", "AU") == []
    finally:
        logger.removeHandler(h)
        logger.setLevel(old_level)

    joined = " | ".join(records)
    assert "v2/controlCars returned 0" in joined, joined
    assert "fallback" in joined.lower(), joined
    assert FAKE_VIN not in joined, "a VIN reached the log"


def test_a_broken_fallback_still_reports_an_empty_garage():
    """An account that genuinely owns no cars must get the config flow's
    "no_vehicles" message, not a stack trace out of the fallback."""
    if not _deps():
        skip("requests not installed")
    api = _api()

    class _HalfDead(_Session):
        def get(self, url, headers=None, timeout=None):
            if "m-lcmsam-kr" in url:
                raise RuntimeError("kr host unreachable")
            return super().get(url, headers=headers, timeout=timeout)

    session = _HalfDead({"data": []})
    with _SessionPatch(api, session):
        assert api.list_vehicles("tok-1", "u-1", "AU") == []
