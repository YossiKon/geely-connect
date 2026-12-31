"""GeelyApi client behavior: signing, transport, JWT lifecycle, error mapping.

Everything here is offline. The requests layer is faked at module attributes
(_raw_https / _secure_tls_connect / socket) or at instance attributes
(_mtls_send / _authed_apis_call), and every module-level monkeypatch is
restored in a finally / context manager so tests stay order-independent.

Scope: the GeelyApi class and the helpers it calls. The module-level
login/captcha/cert-provisioning functions are covered elsewhere.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import ssl
import sys
import tempfile
import time
import types
import uuid

from conftest import FAKE_VIN, have_homeassistant, load  # noqa: F401
from run import skip  # noqa: F401

api = load("api")


# --------------------------------------------------------------- plumbing ---

class _patched:
    """Swap attributes on the loaded api module for a with-block, then restore.

    The module object is shared with every other test file (conftest.load
    caches it), so a patch that leaks would poison tests that run later.
    """

    def __init__(self, **attrs):
        self._attrs = attrs

    def __enter__(self):
        self._saved = {k: getattr(api, k) for k in self._attrs}
        for k, v in self._attrs.items():
            setattr(api, k, v)
        return self

    def __exit__(self, *exc):
        for k, v in self._saved.items():
            setattr(api, k, v)
        return False


class _FakeTLSSock:
    """What _secure_tls_connect hands back: send/recv/close/getpeercert."""

    def __init__(self, response=b"", der=b"PINA"):
        self._rx = [response[i:i + 4096] for i in range(0, len(response), 4096)]
        self._der = der
        self.sent = b""
        self.closed = False

    def send(self, data):
        self.sent += data
        return len(data)

    def recv(self, n):
        return self._rx.pop(0) if self._rx else b""

    def close(self):
        self.closed = True

    def getpeercert(self, binary_form=False):
        return self._der


class _FakeRawSock:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class _FakeSocketModule:
    """Stands in for the stdlib socket module inside api's globals."""

    def __init__(self):
        self.raws = []

    def create_connection(self, addr, timeout=None):
        r = _FakeRawSock()
        self.raws.append(r)
        return r


class _FakeCtx:
    """SSLContext stand-in: wrap_socket returns a socket or raises."""

    def __init__(self, outcome):
        self.outcome = outcome
        self.cert_chain = None
        self.wrapped = 0

    def load_cert_chain(self, cert, key=None):
        self.cert_chain = (cert, key)

    def wrap_socket(self, raw, server_hostname=None):
        self.wrapped += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def _verify_error(code, message="unable to get local issuer certificate"):
    e = ssl.SSLCertVerificationError(message)
    e.verify_code = code
    e.verify_message = message
    return e


def _never_ctx():
    raise AssertionError("this TLS context must not be used in this scenario")


def _tmp_pin_path():
    return os.path.join(tempfile.mkdtemp(), "server_pins.json")


def _client(**over):
    kw = dict(
        app_id="APPID", app_secret="0" * 32, user_id="1234567", vin=FAKE_VIN,
        cidpsso_token="cidp-tok", client_id="CLIENT", vehicle_series="E245",
        vehicle_model="E245-J1", device_id="dev", cert_path="", key_path="",
        email="owner@example.com",
    )
    kw.update(over)
    a = api.GeelyApi(**kw)
    a.told = []                                  # what the entry is told of
    a.on_renewed = a.told.append
    return a


def _last_told(a):
    """The last session told of since this was last asked, or None."""
    told = a.told[-1] if a.told else None
    a.told.clear()
    return told


def _renewing_client(**over):
    """A client that renews with the refresh token, as its owner asked for: a
    beta feature. The others here are as everybody's."""
    return _client(renews=True, **over)


def _renewing_client_with_jwt(**over):
    return _client_with_jwt(renews=True, **over)


def _client_with_jwt(**over):
    a = _client(**over)
    a._jwt = "jwt0"
    a._jwt_exp = int(time.time()) + 3600
    return a


def _capture_authed(a, response=None):
    """Record what a high-level method hands to _authed_apis_call."""
    box = {}

    def fake(method, path, body):
        box.update(method=method, path=path, body=body)
        return {"code": 1000, "success": True, "data": {}} if response is None else response

    a._authed_apis_call = fake
    return box


def _scripted_mtls(a, responses):
    """Replace _mtls_send with a queue of canned JSON replies."""
    calls = []

    def fake(host, method, path, body, extra_headers=None):
        calls.append({"host": host, "method": method, "path": path,
                      "body": body, "headers": dict(extra_headers or {})})
        answer = responses.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return 200, json.dumps(answer).encode()

    a._mtls_send = fake
    return calls


# ------------------------------------------------------------ HMAC signer ---

def test_percent_encoding_keeps_the_apps_safe_set():
    """The signer's canonical query must match the app byte-for-byte -
    /:, are encoded even though urllib would leave some of them alone,
    and the app's odd safe-set (!*'();@&=+$?#[]) passes through."""
    assert api._percent_encode_value("a/b:c,d e") == "a%2Fb%3Ac%2Cd%20e"
    assert api._percent_encode_value("!*'();@&=+$?#[]") == "!*'();@&=+$?#[]"


def test_the_sign_string_is_built_exactly_as_the_gateway_expects():
    """Sorted query, percent-encoded values, md5-of-body, uppercased method.
    Any drift here makes every request fail with an unhelpful 1445."""
    md5 = base64.b64encode(hashlib.md5(b"BODY").digest()).decode()
    ss = api._build_sign_string(
        method="get", path="/p", query="b=2&a=1/", accept=None,
        nonce="N", sig_version="1.0", timestamp_ms=123, body=b"BODY",
    )
    assert ss == (
        "application/json;responseformat=3\n"          # default Accept
        "x-api-signature-nonce:N\n"
        "x-api-signature-version:1.0\n"
        "\n"                                            # canonical headers end
        "a=1%2F&b=2\n"                                  # sorted + encoded
        f"{md5}\n"
        "123\n"
        "GET\n"                                         # upper-cased
        "/p"
    )


def test_an_empty_query_stays_empty_in_the_sign_string():
    # The trailing-& strip must not eat characters out of an empty query.
    ss = api._build_sign_string(
        method="POST", path="/p", query="", accept="A",
        nonce="N", sig_version="1.0", timestamp_ms=1, body=b"",
    )
    assert ss.split("\n")[4] == ""


def test_the_nonce_matches_the_android_format():
    """3hex-12hex 7alnum 13-digit ms timestamp. Cosmetic, but a nonce that
    stops looking like the app's is a fingerprinting risk."""
    for _ in range(20):
        n = api._make_nonce()
        assert re.fullmatch(
            r"[0-9a-f]{3}-[0-9a-f]{12}[A-Z0-9]{7}[0-9]{13}", n), n


def test_sign_headers_produce_a_verifiable_hmac():
    """Recompute the signature from the returned nonce/timestamp and the
    request parts; if the header block and the signed string ever disagree,
    the gateway rejects the request with a bare 1445."""
    a = _client()
    body = b'{"authCode":"x"}'
    h = a._sign_headers("POST", "https://apis.ecloudeu.com/x/y?b=2&a=1", body)
    ss = api._build_sign_string(
        method="POST", path="/x/y", query="b=2&a=1",
        accept="application/json;responseformat=3",
        nonce=h["X-api-signature-nonce"], sig_version="1.0",
        timestamp_ms=int(h["X-timestamp"]), body=body,
    )
    expected = base64.b64encode(
        hmac.new(a.app_secret.encode(), ss.encode(), hashlib.sha1).digest()
    ).decode()
    assert h["X-signature"] == expected
    assert h["X-APP-ID"] == "APPID"
    assert h["X-DEVICE-IDENTIFIER"] == "dev"
    assert h["Accept"] == "application/json;responseformat=3"


# --------------------------------------------------------- chunked bodies ---

def test_chunked_bodies_are_reassembled():
    assert api._parse_chunked(b"4\r\nWiki\r\n5\r\npedia\r\n0\r\n\r\n") == b"Wikipedia"


def test_garbage_chunking_ends_the_parse_instead_of_raising():
    """A truncated or corrupt chunk stream comes from the network; it must
    degrade to partial data, never take the poll down with a ValueError."""
    assert api._parse_chunked(b"XYZ\r\ndata") == b""       # non-hex size
    assert api._parse_chunked(b"no-crlf-anywhere") == b""  # no size line
    assert api._parse_chunked(b"4\r\nWiki") == b"Wiki"     # truncated tail


def test_a_signed_or_padded_chunk_size_ends_the_parse():
    """int(x, 16) also takes "+4", " 4" and "4_0"; only plain hex is a chunk
    size. A negative size sent the cursor backwards, so a stream starting
    "-6\\r\\n" looped forever while the output grew by the rest of the body on
    every pass, until the process ran out of memory. The negative case runs on
    a thread so a regression fails in two seconds instead of hanging the suite."""
    assert api._parse_chunked(b"+4\r\nWiki\r\n0\r\n\r\n") == b""
    assert api._parse_chunked(b" 4\r\nWiki\r\n0\r\n\r\n") == b""
    assert api._parse_chunked(b"4_0\r\n" + b"W" * 64 + b"\r\n") == b""
    # A chunk extension (";name=value") is part of the size line and ignored.
    assert api._parse_chunked(b"4;ext=1\r\nWiki\r\n0\r\n\r\n") == b"Wiki"
    import threading
    out = []
    t = threading.Thread(
        target=lambda: out.append(api._parse_chunked(b"-6\r\n" + b"A" * 10 + b"\r\n")),
        daemon=True)
    t.start()
    t.join(2)
    assert not t.is_alive(), "a negative chunk size still loops"
    assert out == [b""], out


# ---------------------------------------------------------- error mapping ---

def test_an_auth_code_in_a_control_reply_is_an_auth_error():
    # 1402 during a control call means the session died, not that the command
    # was bad - it must trigger re-auth, not a "command failed" toast.
    try:
        api._check_control_resp({"code": 1402})
    except api.GeelyAuthError:
        pass
    else:
        raise AssertionError("auth failure was not escalated")


def test_a_gateway_ack_requires_the_success_flag_too():
    """code=1000 with success missing/false is not an accepted command."""
    try:
        api._check_control_resp({"code": 1000})
    except api.GeelyControlError as e:
        assert e.code == 1000
    else:
        raise AssertionError("accepted a reply without success=true")
    # ...but the server sometimes spells the flag as the string "true".
    assert api._check_control_resp({"code": "1000", "success": "true"})["code"] == "1000"


def test_a_refusal_with_no_message_is_worded_around_its_code():
    """The code is the gateway's word too, and is masked as a sentence is."""
    a = _session_client()
    for code, said in (("failure", "'failure'"), (1404, "1404"),
                       (f"no {_JWT}", f"'no {api._mask(_JWT)}'")):
        for answer in ({"code": code}, {"code": code, "message": ""}):
            try:
                api._check_control_resp(answer, FAKE_VIN, a.hidden())
            except api.GeelyControlError as e:
                assert e.code == code, e.code
                assert e.message == str(e) == f"Geely server returned code={said}", e
            else:
                raise AssertionError("a refusal was taken as accepted")


def test_a_non_string_key_value_counts_as_key_material():
    """redact() decides "key" fields by value; anything that is not a short
    parameter-name string must be masked rather than risked."""
    assert api._looks_like_key_material({"nested": 1}) is True
    assert api._looks_like_key_material("operation") is False
    assert api._looks_like_key_material("-----BEGIN EC PRIVATE KEY-----") is True
    assert api._looks_like_key_material("x" * 41) is True


# ------------------------------------------------------------ TLS contexts ---

def test_the_strict_context_verifies_chain_and_hostname():
    ctx = api._strict_ctx()
    assert ctx.check_hostname is True
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.options & api._TLS_LEGACY_RENEG
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_2


def test_a_broken_certifi_does_not_disable_verification():
    """certifi is an optional extra trust source; if it blows up, the OS
    store must still be used with verification ON, not silently off."""
    def _boom():
        raise RuntimeError("no bundle")

    saved = sys.modules.get("certifi")
    sys.modules["certifi"] = types.SimpleNamespace(where=_boom)
    try:
        ctx = api._strict_ctx()
        assert ctx.check_hostname is True
        assert ctx.verify_mode == ssl.CERT_REQUIRED
    finally:
        if saved is None:
            sys.modules.pop("certifi", None)
        else:
            sys.modules["certifi"] = saved


def test_the_pinning_context_disables_chain_checks_for_manual_pinning():
    # Verification happens against the stored pin after the handshake; the
    # context itself must not pretend to validate.
    ctx = api._pinning_ctx()
    assert ctx.check_hostname is False
    assert ctx.verify_mode == ssl.CERT_NONE
    assert ctx.options & api._TLS_LEGACY_RENEG
    # Explicit, not inherited from the interpreter's build profile: the pin
    # stops a foreign key, not a downgraded record layer.
    assert ctx.minimum_version == ssl.TLSVersion.TLSv1_2


def test_the_pin_is_a_key_hash_not_a_cert_hash():
    """A key pin survives routine certificate renewal (same key pair); a cert
    pin would break every connection at renewal time."""
    try:
        import datetime as dt
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except ImportError:
        skip("cryptography not installed")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "unit-test")])
    now = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now).not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    der = cert.public_bytes(serialization.Encoding.DER)
    spki = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert api._spki_sha256_b64(der) == base64.b64encode(
        hashlib.sha256(spki).digest()).decode()
    assert api._spki_sha256_b64(der) != base64.b64encode(
        hashlib.sha256(der).digest()).decode()


def test_close_quietly_swallows_close_failures():
    class _Sock:
        def close(self):
            raise OSError("already gone")
    api._close_quietly(_Sock())  # must not raise
    s = _FakeTLSSock()
    api._close_quietly(s)
    assert s.closed


def test_the_pin_store_makes_the_vin_folder_and_the_one_above_it_private():
    """The pin store can be written before the certificate step ever ran (a
    first setup that failed there), and makedirs gave its 0700 to the VIN's
    folder only: .storage/geely_connect stayed 0755, so any local account
    could list it and read the VIN off a folder name. The store tightens both
    now, as the certificate step does. A parent that is not the
    integration's folder is left alone, and a filesystem without mode bits
    does not stop the write."""
    calls = []

    class _Os:
        def __init__(self, refuse=False):
            self.refuse = refuse

        def __getattr__(self, name):
            return getattr(os, name)

        def chmod(self, path, mode):
            calls.append((os.path.relpath(path, root), mode))
            if self.refuse:
                raise OSError("mode bits unsupported")

    orig = api.os
    with tempfile.TemporaryDirectory() as root:
        base = os.path.join(".storage", "geely_connect")
        ours = os.path.join(root, base, FAKE_VIN, "server_pins.json")
        # A folder of that name anywhere but in .storage is not ours either.
        loose = os.path.join(root, "geely_connect", FAKE_VIN, "server_pins.json")
        other = os.path.join(root, "elsewhere", FAKE_VIN, "server_pins.json")
        try:
            api.os = _Os()
            api._save_pin_store(ours, {})
            api._save_pin_store(loose, {})
            api._save_pin_store(other, {})
            api.os = _Os(refuse=True)
            api._save_pin_store(ours, {"h": {"pins": [], "strict": False}})
        finally:
            api.os = orig
        with open(ours) as fh:
            assert json.load(fh) == {"h": {"pins": [], "strict": False}}
    vin_dir = os.path.join(base, FAKE_VIN)
    assert calls == [(vin_dir, 0o700), (base, 0o700),
                     (os.path.join("geely_connect", FAKE_VIN), 0o700),
                     (os.path.join("elsewhere", FAKE_VIN), 0o700),
                     (vin_dir, 0o700), (base, 0o700)], calls


def test_an_interrupted_pin_store_write_leaves_no_debris():
    """A failed write must remove the .tmp file: a stale tmp is confusing and
    a truncated real file would make _load_pin_store fail closed forever."""
    p = _tmp_pin_path()
    try:
        api._save_pin_store(p, {"h": {"pins": {"not", "json"}, "strict": False}})
    except TypeError:
        pass
    else:
        raise AssertionError("serialized the unserializable")
    assert not os.path.exists(p + ".tmp")
    assert not os.path.exists(p)


# ---------------------------------------------------- _secure_tls_connect ---
# The socket and both TLS contexts are faked; _spki_sha256_b64 is replaced by
# a function that just decodes the fake DER bytes, so a socket whose
# getpeercert() returns b"PINA" "hashes" to the pin string "PINA".

def test_a_publicly_valid_certificate_with_an_unexpected_key_is_refused():
    """A chain that validates is NOT sufficient for a pinned host: an
    interception proxy with an OS-trusted root produces exactly that."""
    ssock = _FakeTLSSock(der=b"EVIL")
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(ssock),
                  _pinning_ctx=_never_ctx,
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={"apis.ecloudeu.com": ("PINA",)}):
        p = _tmp_pin_path()
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=p)
        except api.GeelyTLSPinError as e:
            assert "not sufficient" in str(e)
        else:
            raise AssertionError("trusted a valid chain with the wrong key")
    assert ssock.closed
    assert not os.path.exists(p), "must not record strict for a refused peer"


def test_a_strictly_validated_host_is_recorded_as_strict():
    """Once a host has validated publicly, the pin store remembers it so no
    later connection can be pushed into the pinning fallback."""
    ssock = _FakeTLSSock(der=b"PINA")
    strict = _FakeCtx(ssock)
    p = _tmp_pin_path()
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: strict,
                  _pinning_ctx=_never_ctx,
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={"apis.ecloudeu.com": ("PINA",)}):
        got = api._secure_tls_connect(
            "apis.ecloudeu.com", 443, pin_path=p,
            client_cert="C.pem", client_key="K.pem")
    assert got is ssock
    assert strict.cert_chain == ("C.pem", "K.pem")
    assert api._load_pin_store(p)["apis.ecloudeu.com"]["strict"] is True


def test_a_host_with_no_pins_and_no_store_just_validates_strictly():
    # Public Geely hosts (login, captcha, cert) have no bundled pin and often
    # no pin store; strict validation alone must succeed for them.
    ssock = _FakeTLSSock()
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(ssock),
                  _pinning_ctx=_never_ctx):
        got = api._secure_tls_connect("access-app-global.geely.com", 443,
                                      pin_path=None)
    assert got is ssock


def test_failing_to_record_strict_validation_is_not_fatal():
    """The strict marker is defense in depth; a read-only filesystem must not
    take the whole connection down when validation itself succeeded."""
    ssock = _FakeTLSSock(der=b"PINA")

    def _cannot_save(path, store):
        raise OSError("read-only filesystem")

    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(ssock),
                  _pinning_ctx=_never_ctx,
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={"apis.ecloudeu.com": ("PINA",)},
                  _save_pin_store=_cannot_save):
        got = api._secure_tls_connect("apis.ecloudeu.com", 443,
                                      pin_path=_tmp_pin_path())
    assert got is ssock


def test_a_once_strict_host_can_never_downgrade_to_pinning():
    """The downgrade attack the audit found: force a verification failure,
    then be trusted via the weaker pinning path. The strict marker blocks it."""
    p = _tmp_pin_path()
    api._save_pin_store(p, {"apis.ecloudeu.com": {"pins": [], "strict": True}})
    sockmod = _FakeSocketModule()
    with _patched(socket=sockmod,
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=_never_ctx):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=p)
        except api.GeelyTLSPinError as e:
            assert "downgrade" in str(e)
        else:
            raise AssertionError("downgraded a strict host to pinning")
    assert sockmod.raws[0].closed


def test_the_pinning_fallback_is_reserved_for_private_pki_hosts():
    # Every other host answers with a public chain; a verification failure
    # there is an attack or an outage, never a reason to pin.
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=_never_ctx):
        try:
            api._secure_tls_connect("api.ecloudeu.com", 443, pin_path=None)
        except api.GeelyTLSPinError as e:
            assert "private CA" in str(e)
        else:
            raise AssertionError("pinning offered to a public host")


def test_an_expired_certificate_never_reaches_the_pinning_fallback():
    """verify_code 10 (expired) is a bad certificate however it was issued;
    only unknown-CA codes (18/19/20) may fall back."""
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(
                      _verify_error(10, "certificate has expired")),
                  _pinning_ctx=_never_ctx):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=None)
        except api.GeelyTLSPinError as e:
            assert "expired" in str(e)
        else:
            raise AssertionError("an expired cert reached the pinning path")


def test_the_pinning_fallback_accepts_the_bundled_key():
    pin_sock = _FakeTLSSock(der=b"PINA")
    pin_ctx = _FakeCtx(pin_sock)
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=lambda: pin_ctx,
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={"apis.ecloudeu.com": ("PINA",)}):
        got = api._secure_tls_connect(
            "apis.ecloudeu.com", 443, pin_path=None,
            client_cert="C.pem", client_key="K.pem")
    assert got is pin_sock
    # mTLS material must be offered on the fallback handshake too.
    assert pin_ctx.cert_chain == ("C.pem", "K.pem")


def test_the_pinning_fallback_refuses_an_unknown_key():
    pin_sock = _FakeTLSSock(der=b"EVIL")
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=lambda: _FakeCtx(pin_sock),
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={"apis.ecloudeu.com": ("PINA",)}):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=None)
        except api.GeelyTLSPinError as e:
            assert "man-in-the-middle" in str(e)
        else:
            raise AssertionError("trusted a key that matches no pin")
    assert pin_sock.closed, "must close before any credentials could flow"


def test_a_server_that_sends_no_certificate_is_refused():
    pin_sock = _FakeTLSSock(der=None)
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=lambda: _FakeCtx(pin_sock)):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=None)
        except api.GeelyTLSPinError as e:
            assert "no certificate" in str(e)
        else:
            raise AssertionError("trusted a peer with no certificate at all")
    assert pin_sock.closed


def test_first_contact_with_no_pin_store_is_refused():
    """TOFU is only acceptable if the pin can be remembered; a key that is
    trusted once and forgotten would be re-trusted differently tomorrow."""
    pin_sock = _FakeTLSSock(der=b"NEWKEY")
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=lambda: _FakeCtx(pin_sock),
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={}):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=None)
        except api.GeelyTLSPinError as e:
            assert "pin store" in str(e)
        else:
            raise AssertionError("trusted an unpersistable first-use key")
    assert pin_sock.closed


def test_first_contact_records_the_presented_key():
    pin_sock = _FakeTLSSock(der=b"NEWKEY")
    p = _tmp_pin_path()
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=lambda: _FakeCtx(pin_sock),
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={}):
        got = api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=p)
    assert got is pin_sock
    entry = api._load_pin_store(p)["apis.ecloudeu.com"]
    assert entry == {"pins": ["NEWKEY"], "strict": False}


def test_an_unpersistable_first_use_pin_is_fatal():
    pin_sock = _FakeTLSSock(der=b"NEWKEY")

    def _cannot_save(path, store):
        raise OSError("disk full")

    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=lambda: _FakeCtx(pin_sock),
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={},
                  _save_pin_store=_cannot_save):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443,
                                    pin_path=_tmp_pin_path())
        except api.GeelyTLSPinError as e:
            assert "persist" in str(e)
        else:
            raise AssertionError("continued with a pin that was never saved")
    assert pin_sock.closed


def test_network_errors_during_the_strict_handshake_propagate():
    # Only *verification* failures may consider the fallback; a reset is a
    # network problem and must surface as-is, with the socket closed.
    sockmod = _FakeSocketModule()
    with _patched(socket=sockmod,
                  _strict_ctx=lambda: _FakeCtx(ConnectionResetError("rst")),
                  _pinning_ctx=_never_ctx):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=None)
        except ConnectionResetError:
            pass
        else:
            raise AssertionError("a network error was swallowed")
    assert sockmod.raws[0].closed


def test_network_errors_during_the_pinning_handshake_propagate():
    sockmod = _FakeSocketModule()
    with _patched(socket=sockmod,
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=lambda: _FakeCtx(ConnectionResetError("rst"))):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=None)
        except ConnectionResetError:
            pass
        else:
            raise AssertionError("a network error was swallowed")
    assert sockmod.raws[1].closed, "the fallback's raw socket must be closed"


# -------------------------------------------------------------- _raw_https ---

def test_raw_https_sends_a_wellformed_request_and_returns_the_body():
    sock = _FakeTLSSock(
        response=b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"
                 b'{"code":10000000}')
    seen = {}

    def fake_connect(host, port, **kw):
        seen.update(host=host, port=port, **kw)
        return sock

    with _patched(_secure_tls_connect=fake_connect):
        out = api._raw_https("h.example", "POST", "/p",
                             {"token": "cidp-tok"}, b"data",
                             pin_path="/pins.json", timeout=15)
    assert out == b'{"code":10000000}'
    assert seen == {"host": "h.example", "port": 443, "pin_path": "/pins.json",
                    "client_cert": None, "client_key": None, "timeout": 15}
    head, _, body = sock.sent.decode().partition("\r\n\r\n")
    lines = head.split("\r\n")
    assert lines[0] == "POST /p HTTP/1.1"
    hdrs = dict(line.split(": ", 1) for line in lines[1:])
    assert hdrs["Host"] == "h.example"
    assert hdrs["Connection"] == "close"
    assert hdrs["Content-Length"] == "4"
    assert hdrs["token"] == "cidp-tok"
    assert body == "data"
    assert sock.closed


def test_raw_https_decodes_chunked_replies():
    sock = _FakeTLSSock(
        response=b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                 b"5\r\nhello\r\n0\r\n\r\n")
    with _patched(_secure_tls_connect=lambda *a, **k: sock):
        out = api._raw_https("h", "GET", "/p", {}, b"", pin_path=None)
    assert out == b"hello"


def test_raw_https_rejects_header_injection_before_connecting():
    """A CR/LF in a header value would smuggle a second request onto the
    socket; the check must run before any connection is opened."""
    def _no_connect(*a, **k):
        raise AssertionError("socket opened before the CR/LF check")

    with _patched(_secure_tls_connect=_no_connect):
        for headers, path in ((({"token": "a\r\nX-Evil: 1"}), "/p"),
                              (({}), "/p\r\nGET /evil HTTP/1.1")):
            try:
                api._raw_https("h", "POST", path, headers, b"", pin_path=None)
            except ValueError:
                continue
            raise AssertionError(f"accepted {headers!r} {path!r}")


# ------------------------------------------------------ GeelyApi.__init__ ---

def test_the_pin_store_lives_beside_the_client_certificate():
    # The pins are per-VIN state, like the mTLS material they protect.
    cert = os.path.join("certs", FAKE_VIN, "cert.pem")
    a = _client(cert_path=cert, key_path=os.path.join("certs", FAKE_VIN, "key.pem"))
    assert a.pin_path == os.path.join("certs", FAKE_VIN, "server_pins.json")
    assert _client(cert_path="").pin_path is None


# -------------------------------------------------------------- _mtls_send ---

def test_mtls_send_builds_a_signed_request_over_the_pinned_transport():
    a = _client(cert_path=os.path.join("d", "cert.pem"),
                key_path=os.path.join("d", "key.pem"))
    sock = _FakeTLSSock(
        response=b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n"
                 b'{"code":1000}')
    seen = {}

    def fake_connect(host, port, **kw):
        seen.update(host=host, port=port, **kw)
        return sock

    with _patched(_secure_tls_connect=fake_connect):
        status, body = a._mtls_send(
            "apis.ecloudeu.com", "PUT", "/x", b'{"a":1}',
            extra_headers={"Authorization": "jwt0"})
    assert (status, body) == (200, b'{"code":1000}')
    # The client cert/key and the per-VIN pin store ride on every request.
    assert seen == {"host": "apis.ecloudeu.com", "port": 443,
                    "pin_path": a.pin_path, "client_cert": a.cert_path,
                    "client_key": a.key_path, "timeout": 30}
    head, _, sent_body = sock.sent.decode().partition("\r\n\r\n")
    lines = head.split("\r\n")
    assert lines[0] == "PUT /x HTTP/1.1"
    hdrs = dict(line.split(": ", 1) for line in lines[1:])
    assert hdrs["Host"] == "apis.ecloudeu.com"
    assert hdrs["connection"] == "close"
    assert hdrs["content-length"] == "7"
    assert hdrs["Authorization"] == "jwt0"          # extra header merged in
    assert "X-signature" in hdrs and "X-APP-ID" in hdrs
    assert sent_body == '{"a":1}'
    assert sock.closed


def test_mtls_send_decodes_chunked_responses():
    a = _client()
    sock = _FakeTLSSock(
        response=b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
                 b"D\r\n{\"code\":1000}\r\n0\r\n\r\n")
    with _patched(_secure_tls_connect=lambda *a_, **k: sock):
        status, body = a._mtls_send("h", "GET", "/x", b"")
    assert (status, body) == (200, b'{"code":1000}')


def test_an_unparseable_status_line_reads_as_zero():
    # A proxy error page or garbage must not raise inside the transport.
    a = _client()
    sock = _FakeTLSSock(response=b"BOGUS\r\n\r\nnot-http")
    with _patched(_secure_tls_connect=lambda *a_, **k: sock):
        status, body = a._mtls_send("h", "GET", "/x", b"")
    assert (status, body) == (0, b"not-http")


def test_mtls_send_rejects_crlf_in_server_supplied_headers():
    """The JWT and vehicle series/model come from server JSON and end up as
    header values; a newline there would smuggle a second request. Checked
    after the merge so extra_headers are covered too."""
    a = _client()

    def _no_connect(*a_, **k):
        raise AssertionError("socket opened before the CR/LF check")

    with _patched(_secure_tls_connect=_no_connect):
        try:
            a._mtls_send("h", "GET", "/x", b"",
                         extra_headers={"Authorization": "jwt\r\nX-Evil: 1"})
        except ValueError:
            pass
        else:
            raise AssertionError("accepted an injected header")


def test_mtls_send_rejects_crlf_in_the_path():
    a = _client()

    def _no_connect(*a_, **k):
        raise AssertionError("socket opened before the CR/LF check")

    with _patched(_secure_tls_connect=_no_connect):
        try:
            a._mtls_send("h", "GET", "/x\r\nGET /evil HTTP/1.1", b"")
        except ValueError:
            pass
        else:
            raise AssertionError("accepted an injected path")


def test_mtls_send_stops_reading_a_runaway_response():
    """A server (or MITM) streaming forever must not buffer unbounded data;
    the read loop caps out around 200 kB and returns."""
    class _EndlessSock(_FakeTLSSock):
        def __init__(self):
            super().__init__()
            self._head_sent = False

        def recv(self, n):
            if not self._head_sent:
                self._head_sent = True
                return b"HTTP/1.1 200 OK\r\n\r\n"
            return b"A" * 4096

    a = _client()
    sock = _EndlessSock()
    with _patched(_secure_tls_connect=lambda *a_, **k: sock):
        status, body = a._mtls_send("h", "GET", "/x", b"")
    assert status == 200
    assert 200_000 <= len(body) + 20 <= 250_000
    assert sock.closed


class _DrippingSock(_FakeTLSSock):
    """An answer whose status line comes after `first` seconds, then `count`
    bytes of body, `gap` apart, and the close after `last` - every read well
    within any timeout."""

    def __init__(self, count, *, gap=0.05, first=0.0, last=0.0):
        super().__init__()
        self._left = count
        self._gap, self._first, self._last = gap, first, last
        self._head = b"HTTP/1.1 200 OK\r\n\r\n"

    def recv(self, n):
        if self._head:
            time.sleep(self._first)
            head, self._head = self._head, b""
            return head
        if not self._left:
            time.sleep(self._last)
            return b""
        time.sleep(self._gap)
        self._left -= 1
        return b"x"


def test_an_answer_on_the_pinned_transport_is_read_for_a_minute_at_most():
    """A read is begun only while time is left, so an answer that comes a
    byte at a time is let go once _ANSWER_SECONDS have passed since its
    request was sent - by both callers of the read, with a TimeoutError, as
    for a read that timed out, and the socket closed. The time counts from
    the request, not from the first byte, and a read begun in time is kept
    though it ends later. One that comes slowly but ends in time is read
    whole. The minute made half a second or a second here, and five seconds
    for the answer that ends in time: a thousand bytes at 0.05 s would take
    fifty."""
    assert api._ANSWER_SECONDS == 60, api._ANSWER_SECONDS
    a = _client()
    calls = {
        "_raw_https": lambda: api._raw_https("h", "GET", "/p", {}, b"", pin_path=None),
        "_mtls_send": lambda: a._mtls_send("h", "GET", "/x", b"")[1],
    }

    def read(name, call, sock, seconds):
        with _patched(_secure_tls_connect=lambda *a_, **k: sock, _ANSWER_SECONDS=seconds):
            began = time.monotonic()
            try:
                got = call()
            except TimeoutError as e:
                got = e
            took = time.monotonic() - began
        assert sock.closed, name
        return got, took

    for name, call in calls.items():
        err, took = read(name, call, _DrippingSock(1000), 0.5)
        assert isinstance(err, TimeoutError), (name, err)
        assert str(err) == ("an answer still arriving after 0.5 s "
                            "was not read further"), (name, err)
        assert 0.5 <= took < 2, (name, took)
        # A status line that took the whole time leaves none for the body.
        err, _ = read(name, call, _DrippingSock(5, gap=0, first=1.2), 1)
        assert isinstance(err, TimeoutError), (name, err)
        # The close, its read begun in time, is kept though it came after.
        got, _ = read(name, call, _DrippingSock(5, gap=0, last=1.2), 1)
        assert got == b"xxxxx", (name, got)
        got, _ = read(name, call, _DrippingSock(5), 5)
        assert got == b"xxxxx", (name, got)


def test_the_socket_is_closed_even_when_send_fails():
    class _ExplodingSock:
        def __init__(self):
            self.closed = False

        def send(self, data):
            raise ConnectionResetError("rst")

        def close(self):
            self.closed = True

    a = _client()
    sock = _ExplodingSock()
    with _patched(_secure_tls_connect=lambda *a_, **k: sock):
        try:
            a._mtls_send("h", "GET", "/x", b"")
        except ConnectionResetError:
            pass
        else:
            raise AssertionError("send failure was swallowed")
    assert sock.closed


# -------------------------------------------------------- _get_access_code ---

def test_get_access_code_posts_the_cidpsso_token():
    a = _client()
    seen = {}

    def fake_raw(host, method, path, headers, body, **kw):
        seen.update(host=host, method=method, path=path,
                    headers=headers, body=body, kw=kw)
        return json.dumps({"code": 10000000,
                           "data": {"accessCode": "AC-1"}}).encode()

    with _patched(_raw_https=fake_raw):
        assert a._get_access_code() == "AC-1"
    assert seen["host"] == "m-lcmsam-eu.geely.com"     # EU mint by default
    assert seen["method"] == "POST"
    assert seen["path"] == "/cidpsso/oauth2/v1/getCode"
    assert seen["headers"]["token"] == "cidp-tok"
    uuid.UUID(json.loads(seen["body"])["state"])       # a real UUID state
    assert seen["kw"]["pin_path"] == a.pin_path


def test_a_rejected_cidpsso_token_is_an_auth_error_with_no_secrets():
    """60000000 means the token is dead (re-auth needed), and the exception
    text lands on HA's re-auth card - the token must be redacted from it."""
    a = _client()

    def fake_raw(*a_, **k):
        return json.dumps({"code": 60000000, "token": "TOPSECRET"}).encode()

    with _patched(_raw_https=fake_raw):
        try:
            a._get_access_code()
        except api.GeelyAuthError as e:
            assert "TOPSECRET" not in str(e)
        else:
            raise AssertionError("a dead token did not trigger re-auth")


def test_an_unexpected_getcode_reply_is_a_server_fault_not_a_reauth():
    a = _client()
    with _patched(_raw_https=lambda *a_, **k: json.dumps({"code": 500}).encode()):
        try:
            a._get_access_code()
        except api.GeelyAuthError:
            raise AssertionError("a server fault must not cost the user a captcha")
        except RuntimeError:
            pass
        else:
            raise AssertionError("a failed getCode was reported as success")


# --------------------------------------------------- _apac_session_exchange ---

def test_apac_exchange_needs_the_login_email():
    # receiverId is mandatory in the APAC body; without it the request is
    # doomed, so fail before minting (and burning) an access code.
    a = _client(email=None, control_host="apis.ecloudkr.com")
    try:
        a._apac_session_exchange()
    except api.GeelyAuthError as e:
        assert "email" in str(e)
    else:
        raise AssertionError("proceeded without the receiverId email")


def test_apac_exchange_sends_the_uppercase_header_shape():
    """The APAC gateway rejects the EU header spelling with 1445: signature
    headers must be UPPERCASE, the code must be minted by the KR host, and
    the signature must cover the charset=utf-8 Accept."""
    a = _client(control_host="apis.ecloudkr.com")
    seen = {}

    def fake_ac(host=None):
        seen["ac_host"] = host
        return "AC-KR"

    a._get_access_code = fake_ac

    def fake_raw(host, method, path, headers, body, **kw):
        seen.update(host=host, method=method, path=path,
                    headers=headers, body=body)
        return json.dumps({"resultCode": "0", "accessToken": "kr-jwt",
                           "userId": "uid-kr", "expiresIn": 7200}).encode()

    with _patched(_raw_https=fake_raw):
        d = a._apac_session_exchange()
    assert d["accessToken"] == "kr-jwt"
    assert seen["ac_host"] == "m-lcmsam-kr.geely.com"  # KR-minted, not EU
    assert seen["host"] == "api.ecloudkr.com"          # public host, no mTLS
    assert seen["path"] == "/auth-center/account/session"
    h = seen["headers"]
    assert "X-SIGNATURE" in h and "X-TIMESTAMP" in h
    assert "X-signature" not in h and "X-timestamp" not in h
    assert h["Authorization"] == "cidp-tok"
    assert h["X-VIN-ID"] == FAKE_VIN
    assert h["Accept"] == "application/json; charset=utf-8"
    body = json.loads(seen["body"])
    assert body == {"identityType": "geelyos", "authCode": "AC-KR",
                    "receiverId": "owner@example.com"}
    # The signature must be reproducible from the headers it shipped with.
    ss = api._build_sign_string(
        method="POST", path=seen["path"], query="",
        accept="application/json; charset=utf-8",
        nonce=h["X-api-signature-nonce"], sig_version="1.0",
        timestamp_ms=int(h["X-TIMESTAMP"]), body=seen["body"])
    expected = base64.b64encode(
        hmac.new(a.app_secret.encode(), ss.encode(), hashlib.sha1).digest()
    ).decode()
    assert h["X-SIGNATURE"] == expected


def test_a_transient_apac_fault_is_not_an_auth_error():
    """8500/1445 from the session service are server faults. GeelyAuthError
    would become ConfigEntryAuthFailed and cost the user a captcha plus a
    fresh email code; RuntimeError is retried with the snapshot kept."""
    a = _client(control_host="apis.ecloudkr.com")
    a._get_access_code = lambda host=None: "AC-KR"

    def fake_raw(*a_, **k):
        return json.dumps({"resultCode": "8500",
                           "accessToken": "MUST-NOT-LEAK"}).encode()

    with _patched(_raw_https=fake_raw):
        try:
            a._apac_session_exchange()
        except api.GeelyAuthError:
            raise AssertionError("a transient fault escalated to re-auth")
        except RuntimeError as e:
            assert "MUST-NOT-LEAK" not in str(e)
        else:
            raise AssertionError("a failed exchange was reported as success")


def test_an_apac_auth_rejection_is_an_auth_error():
    a = _client(control_host="apis.ecloudkr.com")
    a._get_access_code = lambda host=None: "AC-KR"
    with _patched(_raw_https=lambda *a_, **k:
                  json.dumps({"resultCode": "60000000"}).encode()):
        try:
            a._apac_session_exchange()
        except api.GeelyAuthError:
            pass
        else:
            raise AssertionError("a revoked token did not trigger re-auth")


# -------------------------------------------------------------- refresh_jwt ---

def test_eu_refresh_exchanges_the_access_code_and_caches_the_jwt():
    a = _client()
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    calls = _scripted_mtls(a, [{"code": 1000, "data": {
        "accessToken": "JWT-1", "userId": "uid-9", "expiresIn": 3600}}])
    before = int(time.time())
    d = a.refresh_jwt()
    assert d["accessToken"] == "JWT-1"
    assert a._jwt == "JWT-1"
    assert a._jwt_uid == "uid-9"                 # server uid, not config uid
    assert before + 3599 <= a._jwt_exp <= int(time.time()) + 3600
    c = calls[0]
    assert c["host"] == "apis.ecloudeu.com"      # exchange runs on mTLS host
    assert c["method"] == "POST"
    assert c["path"] == "/auth/account/session/secure?identity_type=geelyos"
    assert json.loads(c["body"]) == {"authCode": "AC-EU"}


def test_a_rejected_eu_session_is_an_auth_error_without_the_token():
    a = _client()
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    _scripted_mtls(a, [{"code": 60000001,
                        "data": {"accessToken": "SECRET-JWT"}}])
    try:
        a.refresh_jwt()
    except api.GeelyAuthError as e:
        assert "SECRET-JWT" not in str(e)
    else:
        raise AssertionError("a rejected session did not trigger re-auth")


def test_a_refused_session_answer_quotes_none_of_its_tokens():
    """The session exchange answers with four tokens (#101: accessToken,
    refreshToken, idToken and tcToken), and a refused answer is quoted in the
    error text, on EU and APAC alike. None of the four may reach that text;
    the rest of the answer stays readable."""
    tokens = {"accessToken": "TOK-ACCESS", "refreshToken": "TOK-REFRESH",
              "idToken": "TOK-ID", "tcToken": "TOK-TC"}
    for code, error in ((60000001, api.GeelyAuthError), (8500, RuntimeError)):
        a = _client()
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        _scripted_mtls(a, [{"code": code, "data": dict(tokens, expiresIn=7200)}])
        try:
            a.refresh_jwt()
        except error as e:
            text = str(e)
        else:
            raise AssertionError(f"{code} was reported as success")
        assert "TOK-" not in text, text
        assert "7200" in text, text
    k = _client(control_host="apis.ecloudkr.com")
    k._get_access_code = lambda host=None: "AC-KR"
    with _patched(_raw_https=lambda *a_, **kw: json.dumps(
            dict(tokens, resultCode="8500")).encode()):
        try:
            k._apac_session_exchange()
        except RuntimeError as e:
            assert "TOK-" not in str(e), str(e)
            assert "8500" in str(e), str(e)
        else:
            raise AssertionError("a failed APAC exchange was reported as success")


def test_an_eu_server_fault_during_refresh_is_retryable_not_reauth():
    a = _client()
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    _scripted_mtls(a, [{"code": 8500}])
    try:
        a.refresh_jwt()
    except api.GeelyAuthError:
        raise AssertionError("a server fault escalated to re-auth")
    except RuntimeError:
        pass
    else:
        raise AssertionError("a failed refresh was reported as success")


def test_apac_refresh_uses_the_apac_exchange_and_its_defaults():
    """The KR envelope is flat (no data wrapper) and may omit userId and
    expiresIn; the client must fall back to the config uid and 7200s."""
    a = _client(control_host="apis.ecloudkr.com")
    a._apac_session_exchange = lambda: {"accessToken": "JWT-KR"}
    before = int(time.time())
    d = a.refresh_jwt()
    assert d == {"accessToken": "JWT-KR"}
    assert a._jwt == "JWT-KR"
    assert a._jwt_uid == "1234567"               # falls back to config uid
    assert before + 7199 <= a._jwt_exp <= int(time.time()) + 7200


def test_a_null_or_garbled_lifetime_falls_back_instead_of_refreshing_forever():
    """`expiresIn` was read raw. A null or non-numeric one raised after the
    new token was stored and before its expiry was, so every later call saw an
    expired token and refreshed again - a new session, and the phone app
    signed out, each time."""
    # 60 s or less is the minute _ensure_jwt renews early by: such a token
    # would expire on arrival and refresh on every call just the same.
    for lifetime, expected in ((None, 7200), ("soon", 7200), ("3600", 3600),
                               (0, 7200), (True, 7200), (60, 7200),
                               (float("inf"), 7200)):     # JSON's Infinity
        a = _client()
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        _scripted_mtls(a, [{"code": 1000, "data": {
            "accessToken": "JWT-1", "userId": "uid-9", "expiresIn": lifetime}}])
        before = int(time.time())
        a.refresh_jwt()
        assert before + expected - 1 <= a._jwt_exp <= int(time.time()) + expected, (
            lifetime, a._jwt_exp - before)
    k = _client(control_host="apis.ecloudkr.com")
    k._apac_session_exchange = lambda: {"accessToken": "JWT-KR", "expiresIn": None}
    before = int(time.time())
    k.refresh_jwt()
    assert before + 7199 <= k._jwt_exp <= int(time.time()) + 7200


# ----------------------------------------- the session refresh token (#101) ---
# The session/secure exchange returns a 30-day refreshToken beside the JWT.
# Dropped, every 2 h renewal spent the cidpsso token, and the session died with
# that token after 7 to 10 days. PUT session/secure renews with it instead.

def _no_access_code(host="m-lcmsam-eu.geely.com"):
    raise AssertionError("the cidpsso token must not be spent")


def _kept_pair_client(**over):
    """A client holding the pair a restart kept: a JWT and its refresh token."""
    a = _renewing_client(access_token="old-jwt", refresh_token="RT-1", **over)
    a._get_access_code = _no_access_code
    return a


def _renewal(token="JWT-2", rt="RT-1", life=7200):
    return {"code": 1000, "data": {"accessToken": token, "expiresIn": str(life),
                                   "refreshToken": rt,
                                   "refreshFailureTime": "1795859653"}}


def _exchange(token="JWT-X", rt="RT-new"):
    return {"code": 1000, "data": {"accessToken": token, "userId": "uid-9",
                                   "expiresIn": 7200, "refreshToken": rt}}


class _Log:
    """Every line the client logs at DEBUG and above, formatted."""

    def __init__(self):
        import logging
        self.lines = []
        self.handler = logging.Handler(logging.DEBUG)
        self.handler.emit = lambda r: self.lines.append(
            (r.levelname, r.getMessage()))

    def __enter__(self):
        import logging
        self.level = api._LOGGER.level
        api._LOGGER.setLevel(logging.DEBUG)
        api._LOGGER.addHandler(self.handler)
        return self

    def __exit__(self, *exc):
        api._LOGGER.removeHandler(self.handler)
        api._LOGGER.setLevel(self.level)

    def text(self):
        return " | ".join(m for _, m in self.lines)


def test_the_exchange_keeps_its_refresh_token():
    a = _renewing_client()
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    _scripted_mtls(a, [_exchange("JWT-1", "RT-1")])
    a.refresh_jwt()
    assert (a._jwt, a._rt) == ("JWT-1", "RT-1")
    assert a.told == [("JWT-1", "RT-1", "uid-9")]


def test_an_exchange_without_a_refresh_token_clears_the_kept_pair():
    """Renewal stays at expiry, as before, and the entry is told to drop a
    pair it may still hold, rather than restore a stale one."""
    for rt in (None, "", 12345):
        a = _renewing_client()
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        _scripted_mtls(a, [_exchange("JWT-1", rt)])
        a.refresh_jwt()
        assert a._rt is None and a._jwt_renew_at is None, rt
        assert not a._renew_due()
        assert _last_told(a) == ("", "", ""), rt


def test_unless_its_owner_asked_for_it_a_session_is_renewed_as_before():
    """A beta feature: without it a refresh token in an answer is let go, one that
    an entry still has as well, and each renewal takes a login code."""
    a = _client(access_token="old-jwt", refresh_token="RT-1", session_user_id="uid-1")
    assert (a._jwt, a._rt, a._jwt_uid) == (None, None, None)
    codes = []
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": codes.append(host) or "AC-EU"
    calls = _scripted_mtls(a, [_exchange("JWT-1", "RT-1"), _exchange("JWT-2", "RT-2")])
    for jwt in ("JWT-1", "JWT-2"):
        a._jwt_exp = 0
        assert a._ensure_jwt() == jwt and a._rt is None and a._jwt_renew_at is None
    assert [c["method"] for c in calls] == ["POST", "POST"] and len(codes) == 2
    assert not a.session_keepalive_applies() and set(a.told) == {("", "", "")}
    a._jwt_exp = 0
    a.keep_session_alive()
    assert len(calls) == 2, "a tick of the timer has nothing to renew with"


def test_a_held_refresh_token_renews_with_put_and_never_spends_cidpsso():
    a = _kept_pair_client()
    calls = _scripted_mtls(a, [_renewal()])
    with _Log() as log:
        a.refresh_jwt()
    assert a._jwt == "JWT-2"
    c = calls[0]
    assert c["host"] == "apis.ecloudeu.com"
    assert (c["method"], c["path"]) == ("PUT", "/auth/account/session/secure")
    assert json.loads(c["body"]) == {"refreshToken": "RT-1"}
    h = c["headers"]
    assert h["Authorization"] == "old-jwt", "the PUT carries the JWT it renews"
    assert (h["X-CLIENT-ID"], h["X-VEHICLE-SERIES"], h["X-VEHICLE-MODEL"],
            h["X-Vehicle-IDENTIFIER"]) == (
        "CLIENT", "E245", "E245-J1", FAKE_VIN)
    assert _last_told(a) == ("JWT-2", "RT-1", "")
    assert [lvl for lvl, _ in log.lines] == ["DEBUG"]
    for secret in ("old-jwt", "JWT-2", "RT-1"):
        assert secret not in log.text(), log.text()


def test_a_renewal_that_hands_back_the_same_token_is_still_a_renewal():
    """While the session lives the PUT answers with the same accessToken (19
    days of hourly renewals on one token, EU), and the refresh token is kept
    when none comes."""
    a = _kept_pair_client(session_user_id="uid-kept")
    _scripted_mtls(a, [{"code": "1000", "data": {"accessToken": "old-jwt",
                                                 "expiresIn": 7200}}])
    before = int(time.time())
    a.refresh_jwt()
    assert (a._jwt, a._rt) == ("old-jwt", "RT-1")
    assert a._jwt_exp >= before + 7200
    assert _last_told(a) == ("old-jwt", "RT-1", "uid-kept")


def test_a_restart_keeps_the_user_id_the_session_was_issued_to():
    """control() sends the session's user id, which can differ from the
    entry's; a restart must not fall back to the entry's until a new login."""
    a = _kept_pair_client(session_user_id="uid-kept")
    assert a._jwt_uid == "uid-kept"
    _scripted_mtls(a, [_renewal()])
    a.refresh_jwt()
    assert a._jwt_uid == "uid-kept", "an answer without userId keeps it"
    _scripted_mtls(a, [{"code": 1000, "data": {
        "accessToken": "JWT-3", "expiresIn": 7200, "userId": "uid-new"}}])
    a.refresh_jwt()
    assert _last_told(a) == ("JWT-3", "RT-1", "uid-new")
    for empty in ("", None):
        b = _kept_pair_client(session_user_id=empty)
        assert b._jwt_uid is None, empty


def test_a_refresh_token_session_renews_at_half_the_grant():
    # Half the grant leaves room before expiry for a lost answer or a late
    # tick: a PUT made after expiry is untested.
    a = _kept_pair_client()
    _scripted_mtls(a, [_renewal(life=7200)])
    before = int(time.time())
    a.refresh_jwt()
    assert before + 3600 <= a._jwt_renew_at <= int(time.time()) + 3600
    assert a._jwt_exp >= before + 7200
    assert not a._renew_due()
    assert a._ensure_jwt() == "JWT-2", "a fresh JWT is used without a call"
    a._jwt_renew_at = int(time.time()) - 1
    assert a._renew_due(), "past half the grant the next call renews"
    calls = _scripted_mtls(a, [_renewal("JWT-3")])
    assert a._ensure_jwt() == "JWT-3"
    assert calls[0]["method"] == "PUT"
    assert calls[0]["headers"]["Authorization"] == "JWT-2"


def _timeout(*args, **kwargs):
    raise TimeoutError("The read operation timed out")


def _half_way(a):
    """A client past half its grant whose JWT still lives."""
    _scripted_mtls(a, [_renewal()])
    a.refresh_jwt()
    _last_told(a)
    a._jwt_renew_at = int(time.time()) - 1
    return a


def test_an_early_renewal_lost_in_transit_keeps_the_live_jwt():
    def garbled(*args, **kwargs):
        return 502, b"<html>Bad Gateway</html>"

    for fault in (_timeout, garbled):
        a = _half_way(_kept_pair_client())
        a._mtls_send = fault
        with _Log() as log:
            assert a._ensure_jwt() == "JWT-2", "a live JWT must survive"
        assert a._rt == "RT-1", "a transport fault says nothing of the token"
        assert _last_told(a) is None
        assert [lvl for lvl, _ in log.lines] == ["DEBUG"], log.lines
        # ...the next PUT waits a while, rather than going ahead of every call,
        assert not a._renew_due(), fault
        assert a._jwt_renew_at <= int(time.time()) + api._RENEW_RETRY
        # ...and then tries again.
        a._jwt_renew_at = int(time.time()) - 1
        calls = _scripted_mtls(a, [_renewal("JWT-3")])
        assert a._ensure_jwt() == "JWT-3" and calls[0]["method"] == "PUT"


def test_a_renewal_retry_never_waits_past_expiry():
    a = _half_way(_kept_pair_client())
    a._jwt_exp = int(time.time()) + 120
    a._mtls_send = _timeout
    assert a._ensure_jwt() == "JWT-2"
    assert a._jwt_renew_at == a._jwt_exp - 60


def test_a_renewal_without_an_answer_after_expiry_spends_a_code():
    """The one PUT seen on a car after the session's two hours timed out. Left
    at that, a press after hours in Manual fails, and none ever goes through
    where the PUT gets no answer. With time left on the JWT it waits."""
    a = _half_way(_kept_pair_client())
    a._jwt_exp = int(time.time()) - 1
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    calls = _scripted_mtls(a, [TimeoutError("timed out"), _exchange()])
    assert a._ensure_jwt() == "JWT-X"
    assert [c["method"] for c in calls] == ["PUT", "POST"]
    assert _last_told(a) == ("JWT-X", "RT-new", "uid-9")


def test_no_answer_asks_for_a_new_sign_in_only_after_hours():
    """The login token is dead and the server silent: the refresh token may be
    good for weeks yet. But a gateway that never answers this PUT would leave
    the car unread for good, with a timeout for its only word."""
    now, trail = time.time(), {"odd_answers_since": 1}
    real = api.time.time
    try:
        for age, want in ((0, "TimeoutError"), (3600, "TimeoutError"), (21599, "TimeoutError"),
                          (21601, "GeelyAuthError")):
            api.time.time = lambda age=age: now + age
            a = _kept_pair_client(session_trail=trail)
            a._get_access_code, a._mtls_send = _dead_cidpsso, _timeout
            assert _quietly(a._ensure_jwt) == want, age
            assert (a._rt is None) is (want == "GeelyAuthError")
        # A renewal in between, and it is counted from the next one lost.
        trail.clear()
        for age, send, want in ((0, _timeout, "TimeoutError"), (600, None, "JWT-2"),
                                (90000, _timeout, "TimeoutError")):
            api.time.time = lambda age=age: now + age
            a = _kept_pair_client(session_trail=trail)
            a._get_access_code = _dead_cidpsso
            if send is None:
                _scripted_mtls(a, [_renewal()])
            else:
                a._mtls_send = send
            assert _quietly(a._ensure_jwt) == want, age
        # With the network down the login server says nothing either.
        trail.clear()
        api.time.time = real
        a = _kept_pair_client(session_trail=trail)
        a._mtls_send = a._get_access_code = _timeout
        assert _quietly(a._ensure_jwt) == "TimeoutError" and "no_answer_since" not in trail
    finally:
        api.time.time = real


def test_a_refused_refresh_token_falls_back_to_the_exchange():
    refusals = (
        {"code": 1403, "message": "refresh token invalid"},
        {"code": "1404", "message": "Access and refresh token do not match"},
        {"code": 1408, "message": "refresh token expired"},
        {"code": 1402},
        {"code": 1000, "data": {}},            # no token in a success
        {"code": 1000, "data": "JWT"},
    )
    for refusal in refusals:
        a = _kept_pair_client()
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        calls = _scripted_mtls(a, [refusal, _exchange()])
        with _Log() as log:
            a.refresh_jwt()
        assert [c["method"] for c in calls] == ["PUT", "POST"], refusal
        assert (a._jwt, a._rt, a._jwt_uid) == ("JWT-X", "RT-new", "uid-9")
        assert _last_told(a) == ("JWT-X", "RT-new", "uid-9")
        # Every sign-in in the phone app may end like this: no warning.
        assert [lvl for lvl, _ in log.lines] == ["INFO"], log.lines
        assert "refused" in log.text()


# Long enough to be taken out of text (api._HIDE_MIN_LEN), as real ones are.
_KEPT_JWT, _KEPT_RT = "jwt-session-0101-kept", "rt-session-0101-kept"


def test_a_refusal_that_echoes_the_tokens_logs_neither():
    a = _renewing_client(access_token=_KEPT_JWT, refresh_token=_KEPT_RT)
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    echo = {"code": 1403, "refreshToken": _KEPT_RT,
            "message": f"token {_KEPT_RT} does not belong to {_KEPT_JWT}"}
    _scripted_mtls(a, [echo, _exchange()])
    with _Log() as log:
        a.refresh_jwt()
    assert "does not belong to" in log.text()
    for secret in (_KEPT_JWT, _KEPT_RT):
        assert secret not in log.text(), log.text()


def test_a_refused_answer_logs_neither_id_token_nor_tc_token():
    """The exchange answers with both beside the JWT, so a refusal shaped
    like it is quoted whole in the WARNING."""
    a = _kept_pair_client()
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    odd = {"code": 1000, "data": {"idToken": "id-token-0101-secret",
                                  "tcToken": "tc-token-0101-secret"}}
    _scripted_mtls(a, [odd, _exchange()])
    with _Log() as log:
        a.refresh_jwt()
    assert "refused" in log.text()
    for secret in ("id-token-0101-secret", "tc-token-0101-secret"):
        assert secret not in log.text(), log.text()


def test_a_dead_cidpsso_token_after_a_refusal_is_still_an_auth_error():
    def dead(host="m-lcmsam-eu.geely.com"):
        raise api.GeelyAuthError("cidpsso token rejected")

    for exchange_fails in (dead, None):
        a = _kept_pair_client()
        a._get_access_code = exchange_fails or (
            lambda host="m-lcmsam-eu.geely.com": "AC-EU")
        replies = [{"code": 1404}] + ([] if exchange_fails else
                                      [{"code": 60000001}])
        _scripted_mtls(a, replies)
        try:
            a.refresh_jwt()
        except api.GeelyAuthError:
            pass
        else:
            raise AssertionError("dead credentials did not ask for re-auth")
        assert a._rt is None


def test_a_transient_exchange_fault_after_a_refusal_stays_retryable():
    """Main's split holds: a server fault is RuntimeError, never re-auth; and
    with the JWT still live it does not even fail the call."""
    a = _half_way(_kept_pair_client())
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    _scripted_mtls(a, [{"code": 1404}, {"code": 8500}])
    assert a._ensure_jwt() == "JWT-2"
    # With the refresh token gone, the retry cadence is expiry again.
    assert a._rt is None and a._jwt_renew_at is None
    assert not a._renew_due()
    a._jwt_exp = int(time.time()) - 1
    calls = _scripted_mtls(a, [{"code": 8500}])
    try:
        a._ensure_jwt()
    except api.GeelyAuthError:
        raise AssertionError("a server fault escalated to re-auth")
    except RuntimeError:
        pass
    else:
        raise AssertionError("an expired JWT was handed out after a failure")
    assert calls[0]["method"] == "POST", "a refused token is not offered again"


def _garbled(*args, **kwargs):
    return 502, b"<html>Bad Gateway</html>"


def _dead_cidpsso(host="m-lcmsam-eu.geely.com"):
    raise api.GeelyAuthError("cidpsso token rejected")


def test_a_transient_put_answer_keeps_the_live_jwt_and_refresh_token():
    """8500 is a plain transient on session/secure. Read as a refusal, one
    of them after the cidpsso token died became a re-authentication."""
    for answer in ({"code": 8500}, {"code": "9999"}, ["not", "an", "object"]):
        a = _half_way(_kept_pair_client())
        a._get_access_code = _dead_cidpsso
        _scripted_mtls(a, [answer])
        assert a._ensure_jwt() == "JWT-2", answer
        assert a._rt == "RT-1", answer
        assert not a._renew_due(), "the PUT is retried later, not every call"
    a = _half_way(_kept_pair_client())
    a._mtls_send = _garbled
    assert a._ensure_jwt() == "JWT-2" and a._rt == "RT-1"


def test_odd_answers_ask_for_a_new_sign_in_only_after_a_while():
    """With the login token dead, the next step after a refusal is to ask the
    owner. An answer that is none (8500, a gateway's HTML) is no refusal: for
    ten minutes from the first of them the call fails and is tried again, over
    as many clients as a setup that fails builds. Then the session is given
    up; and one good answer in between starts the while afresh."""
    now = time.time()
    trail = {}

    def attempt(age, answer):
        """A setup's try `age` seconds after the first, on a client of its own."""
        a = _kept_pair_client(session_trail=trail)
        a._get_access_code = _dead_cidpsso
        a._mtls_send = answer if callable(answer) else None
        if a._mtls_send is None:
            _scripted_mtls(a, [answer])
        real, api.time.time = api.time.time, lambda: now + age
        try:
            return a, a._ensure_jwt()
        except Exception as e:  # noqa: BLE001 - what was raised is the question
            return a, type(e).__name__
        finally:
            api.time.time = real

    for age, answer in ((0, {"code": 8500}), (300, _garbled), (595, ["odd"])):
        a, got = attempt(age, answer)
        assert got == "RuntimeError" and a._rt == "RT-1", (age, got)
    a, got = attempt(601, {"code": 8500})
    assert got == "GeelyAuthError" and a._rt is None, got
    trail.clear()
    assert attempt(0, {"code": 8500})[1] == "RuntimeError" and "odd_answers_since" in trail
    assert attempt(400, _renewal())[1] == "JWT-2" and "odd_answers_since" not in trail
    assert attempt(700, {"code": 8500})[1] == "RuntimeError", "counted from before the good answer"


def test_a_network_that_was_down_does_not_use_the_while_up():
    """Nine minutes without a network after a power cut, then a server that is
    odd for three: counted from the start, the owner was asked at its first
    answer."""
    now, trail = time.time(), {}
    real = api.time.time
    try:
        for age, send, want in ((0, _timeout, "TimeoutError"), (540, _timeout, "TimeoutError"),
                                (640, _garbled, "RuntimeError"), (900, _garbled, "RuntimeError")):
            api.time.time = lambda age=age: now + age
            a = _kept_pair_client(session_trail=trail)
            a._get_access_code, a._mtls_send = _dead_cidpsso, send
            try:
                a._ensure_jwt()
            except Exception as e:  # noqa: BLE001
                assert type(e).__name__ == want, (age, e)
            else:
                raise AssertionError(age)
    finally:
        api.time.time = real


def test_an_odd_answer_after_a_start_costs_no_outage_while_the_login_lives():
    """A gateway that does not know the PUT, as North America's may not: the
    car is read at once with a login code, as without a refresh token."""
    a = _kept_pair_client()
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    calls = _scripted_mtls(a, [{"code": 404}, _exchange()])
    assert a._ensure_jwt() == "JWT-X"
    assert [c["method"] for c in calls] == ["PUT", "POST"]
    assert "odd_answers_since" not in a.session_trail


def test_a_gateway_that_answers_oddly_is_asked_less_and_less():
    """With an hour left on the JWT: after 5, 15 and 35 minutes, and then not
    before its end."""
    a = _half_way(_kept_pair_client())
    now = int(time.time())
    a._jwt_exp = now + 3600
    a._get_access_code = _no_access_code
    a._mtls_send = _garbled
    waits = []
    for _ in range(4):
        a._jwt_renew_at = int(time.time()) - 1
        assert a._ensure_jwt() == "JWT-2"
        waits.append(round((a._jwt_renew_at - time.time()) / 60))
    assert waits == [5, 10, 20, 40], waits
    a._jwt_renew_at = int(time.time()) - 1
    assert a._ensure_jwt() == "JWT-2" and a._jwt_renew_at == a._jwt_exp - 60
    _scripted_mtls(a, [_renewal("JWT-3")])
    a._jwt_renew_at = int(time.time()) - 1
    assert a._ensure_jwt() == "JWT-3" and a._odd_in_a_row == 0


def test_a_press_does_not_wait_behind_a_renewal_that_hangs():
    """While the JWT has time left it is good for the press, whoever is
    renewing it; with none left there is nothing to go with."""
    import threading
    a = _half_way(_kept_pair_client())
    a._mtls_send = a._get_access_code = _no_access_code
    with a._jwt_lock:                            # a poll's PUT is out
        got = []
        press = threading.Thread(target=lambda: got.append(a._ensure_jwt()), daemon=True)
        press.start()
        press.join(5)
        assert got == ["JWT-2"], "the press hung behind the renewal"
        a._jwt_exp = int(time.time()) - 1
        late = threading.Thread(target=lambda: got.append(_quietly(a._ensure_jwt)), daemon=True)
        late.start()
        late.join(.3)
        assert late.is_alive() and got == ["JWT-2"], "a dead JWT was handed out"
    late.join(5)
    assert not late.is_alive()


def _quietly(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return type(e).__name__


def test_an_odd_put_answer_after_expiry_falls_back_to_the_exchange():
    """Once the JWT is dead the PUT cannot succeed later, so an answer that
    is not a refusal, or no readable answer at all, falls back too."""
    def expired(a):
        a._jwt_exp = int(time.time()) - 1

    def restarted(a):
        a._jwt_exp = 0

    for answer in ({"code": 8500}, None):
        for age in (expired, restarted):
            a = _half_way(_kept_pair_client())
            age(a)
            a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
            calls = []

            def put_then_post(host, method, path, body, extra_headers=None,
                              answer=answer):
                calls.append(method)
                if method == "PUT":
                    return (_garbled() if answer is None
                            else (200, json.dumps(answer).encode()))
                return 200, json.dumps(_exchange()).encode()

            a._mtls_send = put_then_post
            assert a._ensure_jwt() == "JWT-X", (answer, age)
            assert calls == ["PUT", "POST"], calls
            assert a._rt == "RT-new"


def test_keep_session_alive_renews_when_due_and_with_a_refresh_token():
    a = _half_way(_kept_pair_client())
    assert a.holds_refresh_token() and a.session_keepalive_applies()
    before = int(time.time())
    calls = _scripted_mtls(a, [_renewal("JWT-3")])
    a.keep_session_alive()
    assert [c["method"] for c in calls] == ["PUT"]
    assert _last_told(a) == ("JWT-3", "RT-1", "")
    assert a._jwt_exp >= before + 7200 and a._jwt_renew_at >= before + 3600
    a.keep_session_alive()                       # fresh: nothing to do
    assert len(calls) == 1

    def no_call(*args, **kwargs):
        raise AssertionError("no refresh token, no keepalive call")

    apac = _renewing_client(control_host="apis.ecloudkr.com", access_token="old-jwt",
                   refresh_token="RT-1")
    assert not apac.session_keepalive_applies()
    for idle in (_renewing_client(), apac):
        idle._mtls_send = idle._get_access_code = no_call
        idle._apac_session_exchange = no_call
        assert not idle.holds_refresh_token()
        idle.keep_session_alive()


def _put_only(a, answer):
    """Script the PUT's answer; any other call fails the test."""
    calls = []

    def send(host, method, path, body, extra_headers=None):
        calls.append(method)
        assert method == "PUT", "the keepalive must never exchange a code"
        if isinstance(answer, BaseException):
            raise answer
        return 200, json.dumps(answer).encode()

    a._mtls_send = send
    a._get_access_code = _no_access_code
    return calls


def test_a_keepalive_whose_put_is_refused_never_exchanges_a_code():
    """A new session signs the phone app out (one per account), and after a
    phone sign-in every tick would do it again. The keepalive drops the
    refused token and stops; the next poll or command exchanges a code."""
    for live in (True, False):
        a = _half_way(_kept_pair_client())
        if not live:
            a._jwt_exp = int(time.time()) - 1
        calls = _put_only(a, {"code": 1404})
        a.keep_session_alive()
        assert calls == ["PUT"], (live, calls)
        assert a._rt is None and a._jwt_renew_at is None
        assert _last_told(a) is None
        a.keep_session_alive()                   # idle once the token is gone
        assert calls == ["PUT"]


def test_a_keepalive_that_fails_in_transit_keeps_the_session():
    for answer in ({"code": 8500}, TimeoutError("timed out")):
        a = _half_way(_kept_pair_client())
        calls = _put_only(a, answer)
        a.keep_session_alive()                   # never raises
        assert calls == ["PUT"]
        assert (a._jwt, a._rt) == ("JWT-2", "RT-1"), answer
        assert _last_told(a) is None


def test_every_refusal_against_a_live_jwt_falls_back_to_the_exchange():
    """With the JWT live, an answer outside the refusal set is retried, not
    a refusal: each code here must stay in it, or this fails."""
    for refusal in ({"code": 1402}, {"code": "1403"}, {"code": 1404},
                    {"code": 1408}, {"code": 60000001},
                    {"code": 1000, "data": {"accessToken": ""}}):
        a = _half_way(_kept_pair_client())
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        calls = _scripted_mtls(a, [refusal, _exchange()])
        assert a._ensure_jwt() == "JWT-X", refusal
        assert [c["method"] for c in calls] == ["PUT", "POST"], refusal
        assert a._rt == "RT-new"


def test_each_renewal_is_told_at_once_and_whole():
    a = _kept_pair_client()
    assert a.told == [], "nothing renewed yet"
    _scripted_mtls(a, [_renewal("JWT-2"), _renewal("JWT-3", "RT-2")])
    a.refresh_jwt()
    a.refresh_jwt()
    assert a.told == [("JWT-2", "RT-1", ""), ("JWT-3", "RT-2", "")]
    a.on_renewed = None                          # a setup's form listens to none
    _scripted_mtls(a, [_renewal("JWT-4")])
    a.refresh_jwt()
    assert a._jwt == "JWT-4"


def test_a_restart_renews_the_kept_pair_before_the_first_call():
    """The JWT a restart restores has no known expiry, so it is renewed once
    with the PUT, never with a fresh login code."""
    a = _kept_pair_client()
    calls = _scripted_mtls(a, [_renewal(), {"code": 1000, "data": {"x": 1}}])
    assert a._authed_apis_call("GET", "/path", b"") == {"code": 1000,
                                                        "data": {"x": 1}}
    assert calls[0]["method"] == "PUT"
    assert calls[0]["headers"]["Authorization"] == "old-jwt"
    assert calls[1]["headers"]["Authorization"] == "JWT-2"


def test_half_a_kept_pair_is_not_restored():
    for kept in ({"access_token": "old-jwt"}, {"refresh_token": "RT-1"},
                 {"access_token": "old-jwt", "refresh_token": ""}):
        a = _renewing_client(**kept)
        assert (a._jwt, a._rt) == (None, None), kept


def test_the_refresh_token_is_hidden_from_error_text():
    a = _renewing_client(access_token=_KEPT_JWT, refresh_token=_KEPT_RT)
    assert _KEPT_RT in a.hidden()
    said = a.without_secrets(f"refused {_KEPT_RT} for {_KEPT_JWT}")
    assert _KEPT_RT not in said and _KEPT_JWT not in said, said


def test_a_1402_renews_with_the_refresh_token_and_the_dead_jwt():
    a = _renewing_client_with_jwt()
    a._rt = "RT-1"
    a._get_access_code = _no_access_code
    calls = _scripted_mtls(a, [
        {"code": 1402},
        _renewal("jwt1"),
        {"code": 1000, "data": {}},
    ])
    got = a._authed_apis_call("GET", "/path", b"")
    assert got == {"code": 1000, "data": {}}
    assert calls[1]["method"] == "PUT"
    assert calls[1]["headers"]["Authorization"] == "jwt0"
    assert calls[2]["headers"]["Authorization"] == "jwt1"


def test_a_1402_whose_renewal_hands_back_the_refused_token_is_tried_with_it():
    """Whether a PUT brings a session back that the phone app's sign-in ended,
    under the same JWT, has not been seen. The next answer says so, and a login
    code is spent only when it is refused again."""
    for revived in (True, False):
        a = _renewing_client_with_jwt()
        a._rt = "RT-1"
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        good = {"code": 1000, "data": {}}
        calls = _scripted_mtls(a, [{"code": 1402}, _renewal("jwt0")] + (
            [good] if revived else [{"code": 1402}, _exchange("jwt1"), good]))
        with _Log() as log:
            assert a._authed_apis_call("GET", "/path", b"") == good
        want = ["GET", "PUT", "GET"] + ([] if revived else ["POST", "GET"])
        assert [c["method"] for c in calls] == want, calls
        assert calls[-1]["headers"]["Authorization"] == ("jwt0" if revived else "jwt1")
        assert ("exchanging a login code" in log.text()) is not revived


def test_a_session_refused_after_a_code_is_a_dead_login():
    """One code to a call: a gateway that refuses the session it has just
    given is not asked for another. Without a refresh token it is one renewal
    and one more try, as it always was."""
    for rt, script, want in (
            (None, [{"code": 1402}, _exchange("jwt1", None), {"code": 1402}], ["GET", "POST", "GET"]),
            ("RT-1", [{"code": 1402}, _renewal("jwt9"), {"code": 1402}, _exchange("jwt1"), {"code": 1402}],
             ["GET", "PUT", "GET", "POST", "GET"]),
            ("RT-1", [{"code": 1402}, {"code": 1404}, _exchange("jwt1"), {"code": 1402}],
             ["GET", "PUT", "POST", "GET"])):
        a = _renewing_client_with_jwt()
        a._rt = rt
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        calls = _scripted_mtls(a, script)
        try:
            a._authed_apis_call("GET", "/path", b"")
        except api.GeelyAuthError:
            pass
        else:
            raise AssertionError("a dead login was reported as an answer")
        assert [c["method"] for c in calls] == want, (rt, calls)


def _counts(a):
    """The trail of a client: how many times each thing, and its codes."""
    assert all(("code" in row) is ("http" in row) for row in a.session_trail.values() if isinstance(row, dict))
    return {what: (row["times"], row["code"]) if "code" in row else row["times"]
            for what, row in a.session_trail.items() if isinstance(row, dict)}


def test_the_trail_tells_what_a_trial_has_to_find_out():
    """What the PUT gets while the session lives, right after a start, past the
    two hours, and once the phone app's sign-in has ended the session; and
    whether the session was alive again then. A later code hides none of it."""
    live = lambda a: None                                   # noqa: E731

    def late(a):
        a._jwt_exp = int(time.time()) - 1

    def kept(a):
        a._jwt_exp, a._jwt_renew_at = 0, None

    for when, name in ((live, ""), (late, "_past_its_time"), (kept, "_at_the_start")):
        for answers, what, code in (
                ([_renewal()], "renewed", None),
                ([{"code": "1404"}, _exchange()], "refused", "1404"),
                ([{"code": 8500}, _exchange()], "odd_answers", "8500"),
                ([["odd"], _exchange()], "odd_answers", "not a number"),
                ([TimeoutError("timed out"), _exchange()], "unanswered", None)):
            a = _half_way(_kept_pair_client())
            a.session_trail.clear()
            when(a)
            a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
            _scripted_mtls(a, list(answers))
            a._ensure_jwt()
            want = {what + name: 1 if code is None else (1, code)}
            if what == "refused" or (what != "renewed" and name):
                want["login_codes"] = 1
            assert _counts(a) == want, (name, answers)
    good = {"code": 1000, "data": {}}
    for answers, want in (
            ([{"code": 1402}, _renewal("jwt0"), good],
             {"ended_by_1402": 1, "renewed_after_1402": 1, "alive_again_after_1402": 1}),
            ([{"code": 1402}, _renewal("jwt0"), {"code": 1402}, _exchange(), good],
             {"ended_by_1402": 2, "renewed_after_1402": 1, "login_codes": 1}),
            ([{"code": 1402}, {"code": 1404}, _exchange(), good],
             {"ended_by_1402": 1, "refused_after_1402": (1, "1404"), "login_codes": 1}),
            ([{"code": 1402}, TimeoutError("timed out"), _exchange(), good],
             {"ended_by_1402": 1, "unanswered_after_1402": 1, "login_codes": 1})):
        a = _renewing_client_with_jwt()
        a._rt = "RT-1"
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        _scripted_mtls(a, list(answers))
        assert a._authed_apis_call("GET", "/path", b"") == good
        assert _counts(a) == want, answers
        assert a._ended is False, "the next PUT is on a session that lives"
    # APAC starts a session anew, as it always did: nothing was brought back.
    a = _renewing_client_with_jwt(control_host="apis.ecloudkr.com", refresh_token="RT-1", access_token="old-jwt")
    a._apac_session_exchange = lambda: {"accessToken": "jwt1"}
    calls = _scripted_mtls(a, [{"code": 1402}, good])
    assert a._authed_apis_call("GET", "/path", b"") == good and len(calls) == 2
    assert _counts(a) == {"ended_by_1402": 1}, a.session_trail


def test_the_trail_names_no_value_and_goes_on_with_the_next_client():
    trail = {}
    a = _renewing_client(access_token=_KEPT_JWT, refresh_token=_KEPT_RT, session_trail=trail)
    assert trail == {"began_with_a_kept_session": True}
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    _scripted_mtls(a, [_renewal(_KEPT_JWT, _KEPT_RT), {"code": _KEPT_RT, "message": _KEPT_JWT}, _exchange()])
    a.refresh_jwt()
    a._jwt_exp = 1
    a.refresh_jwt()
    b = _renewing_client(session_trail=trail)
    b._get_access_code = a._get_access_code
    _scripted_mtls(b, [_exchange()])
    b.refresh_jwt()
    assert trail["began_with_a_kept_session"] is False
    assert _counts(b) == {"renewed_at_the_start": 1, "odd_answers_past_its_time": (1, "not a number"),
                          "login_codes": 2}, trail
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", trail["login_codes"]["at"])
    for value in (_KEPT_JWT, _KEPT_RT, _KEPT_RT[:12], "JWT-X", "AC-EU"):
        assert value not in str(trail), value


def test_the_trail_tells_one_page_of_html_from_another():
    """Whether a gateway knows the PUT at all: a 404 of its own or a 502 on the
    way both come as a page, with no code to tell them apart."""
    for status in (404, 502):
        a = _kept_pair_client()
        a._mtls_send = lambda *x, status=status, **k: (status, b"<html>no</html>")
        assert _quietly(a._ensure_jwt) == "AssertionError"       # a code would be spent
        row = a.session_trail["odd_answers_at_the_start"]
        assert (row["code"], row["http"]) == ("not a number", str(status))


def test_an_odd_answer_after_a_1402_costs_a_code_and_no_outage():
    """The JWT has time left by the clock and is dead all the same."""
    for odd in ({"code": 8500}, TimeoutError("timed out")):
        a = _renewing_client_with_jwt()
        a._rt = "RT-1"
        a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
        good = {"code": 1000, "data": {}}
        calls = _scripted_mtls(a, [{"code": 1402}, odd, _exchange("jwt1"), good])
        assert a._authed_apis_call("GET", "/path", b"") == good
        assert [c["method"] for c in calls] == ["GET", "PUT", "POST", "GET"], calls


def test_a_command_goes_out_with_the_jwt_it_finds_while_that_is_good():
    """An hour and a half after the last call in Manual a press started the
    renewal and waited for its answer, half a minute where none came. The polls
    after it renew. Past its time the JWT is renewed first, as ever."""
    good = {"code": 1000, "data": {}}
    a = _half_way(_kept_pair_client())
    calls = _scripted_mtls(a, [good, _renewal("JWT-3"), good])
    a._authed_apis_call("PUT", "/remote-control/x", b"{}")
    a._authed_apis_call("GET", "/status", b"")
    assert [(c["path"], c["headers"]["Authorization"]) for c in calls] == [
        ("/remote-control/x", "JWT-2"), ("/auth/account/session/secure", "JWT-2"), ("/status", "JWT-3")], calls
    a._jwt_exp = a._jwt_renew_at = int(time.time()) - 1
    calls = _scripted_mtls(a, [_renewal("JWT-4"), good])
    a._authed_apis_call("PUT", "/remote-control/x", b"{}")
    assert [c["headers"]["Authorization"] for c in calls] == ["JWT-3", "JWT-4"]


def test_a_refusal_as_long_as_a_page_is_cut_in_the_log():
    a = _kept_pair_client()
    a._get_access_code = lambda host="m-lcmsam-eu.geely.com": "AC-EU"
    _scripted_mtls(a, [{"code": 1404, "message": "x" * 150_000}, _exchange()])
    with _Log() as log:
        a.refresh_jwt()
    assert "refused" in log.text() and len(log.text()) < 3000, len(log.text())


def test_the_apac_session_is_untouched_by_the_refresh_token():
    """APAC exchanges at its own public host and returns no refresh token;
    a pair kept by an entry is never offered there, and nothing is written."""
    a = _renewing_client(control_host="apis.ecloudkr.com", access_token="old-jwt",
                refresh_token="RT-1")

    def no_mtls(*args, **kwargs):
        raise AssertionError("APAC renewals never PUT on the mTLS host")

    a._mtls_send = no_mtls
    a._apac_session_exchange = lambda: {"accessToken": "JWT-KR",
                                        "expiresIn": 7200}
    assert a._ensure_jwt() == "JWT-KR"
    assert a._jwt_renew_at is None
    assert _last_told(a) is None
    k = _renewing_client(control_host="apis.ecloudkr.com")
    k._apac_session_exchange = lambda: {"accessToken": "JWT-KR"}
    k.refresh_jwt()
    assert (k._rt, k._jwt_renew_at, _last_told(k)) == (None, None, None)


# -------------------------------------------------------- _authed_apis_call ---

def test_a_live_jwt_is_attached_to_every_authed_call():
    a = _client_with_jwt()
    calls = _scripted_mtls(a, [{"code": 1000, "data": {"x": 1}}])
    j = a._authed_apis_call("GET", "/path", b"")
    assert j == {"code": 1000, "data": {"x": 1}}
    h = calls[0]["headers"]
    assert h["Authorization"] == "jwt0"
    assert h["X-CLIENT-ID"] == "CLIENT"
    assert h["X-VEHICLE-SERIES"] == "E245"
    assert h["X-VEHICLE-MODEL"] == "E245-J1"
    assert h["X-Vehicle-IDENTIFIER"] == FAKE_VIN
    assert calls[0]["host"] == "apis.ecloudeu.com"


def test_a_1402_refreshes_the_jwt_and_retries_once():
    """Opening the phone app invalidates HA's JWT (code 1402). That must
    cost one silent refresh and a retry - not a failed poll or a re-auth."""
    a = _client_with_jwt()
    refreshes = []

    def fake_refresh():
        refreshes.append(1)
        a._jwt = "jwt1"
        a._jwt_exp = int(time.time()) + 3600

    a.refresh_jwt = fake_refresh
    calls = _scripted_mtls(a, [{"code": 1402}, {"code": 1000, "data": {}}])
    j = a._authed_apis_call("GET", "/path", b"")
    assert j == {"code": 1000, "data": {}}
    assert len(refreshes) == 1
    assert calls[0]["headers"]["Authorization"] == "jwt0"
    assert calls[1]["headers"]["Authorization"] == "jwt1", \
        "the retry must carry the fresh token"


def test_a_dead_cidpsso_token_during_the_1402_retry_propagates():
    # If the refresh itself fails with an auth error, the cidpsso token is
    # gone too - that IS a re-auth condition and must not be masked.
    a = _client_with_jwt()

    def dead_refresh():
        raise api.GeelyAuthError("cidpsso token rejected")

    a.refresh_jwt = dead_refresh
    calls = _scripted_mtls(a, [{"code": 1402}])
    try:
        a._authed_apis_call("GET", "/path", b"")
    except api.GeelyAuthError:
        pass
    else:
        raise AssertionError("a dead cidpsso token did not trigger re-auth")
    assert len(calls) == 1, "no retry once the refresh itself failed"


def test_a_second_1402_is_an_auth_error_with_the_vin_masked():
    """1402 after a successful refresh means the session is truly dead. The
    exception text reaches HA's re-auth card and the log, and the path
    contains the VIN - it must appear only as its last four characters."""
    a = _client_with_jwt()

    def fake_refresh():
        a._jwt = "jwt1"
        a._jwt_exp = int(time.time()) + 3600

    a.refresh_jwt = fake_refresh
    _scripted_mtls(a, [{"code": 1402}, {"code": 1402}])
    path = f"/remote-control/vehicle/status/{FAKE_VIN}"
    try:
        a._authed_apis_call("GET", path, b"")
    except api.GeelyAuthError as e:
        assert FAKE_VIN not in str(e), "full VIN leaked into re-auth text"
        assert f"...{FAKE_VIN[-4:]}" in str(e)
    else:
        raise AssertionError("a dead session was reported as success")


def test_an_auth_rejection_never_leaks_secrets_or_the_vin():
    a = _client_with_jwt()
    _scripted_mtls(a, [{"code": "60000000", "token": "TOPSECRET"}])
    try:
        a._authed_apis_call("GET", f"/x/{FAKE_VIN}", b"")
    except api.GeelyAuthError as e:
        assert "TOPSECRET" not in str(e)
        assert FAKE_VIN not in str(e)
    else:
        raise AssertionError("an auth rejection was reported as success")


# ------------------------------------------------------------- READ paths ---

def test_vehicle_status_asks_for_the_latest_snapshot():
    """The empty latest=/target= flags are what make the cloud return the
    freshest GPS; without them it serves a stale cached position."""
    a = _client()
    box = _capture_authed(a)
    a.vehicle_status()
    assert box["method"] == "GET"
    assert box["body"] == b""
    assert box["path"] == (f"/remote-control/vehicle/status/{FAKE_VIN}"
                           "?userId=1234567&latest=&target=")


def test_the_simple_read_endpoints_hit_their_documented_paths():
    a = _client()
    for call, path in (
        (a.vehicle_status_state,
         f"/remote-control/vehicle/status/state/{FAKE_VIN}"),
        (lambda: a.charge_server_get("6"),
         f"/charge-server/ecarx_charge_set/{FAKE_VIN}?bizType=6"),
    ):
        box = _capture_authed(a)
        call()
        assert box["method"] == "GET" and box["body"] == b""
        assert box["path"] == path


def test_fetch_capabilities_returns_the_catalog_list():
    a = _client()
    catalog = [{"functionId": "remote_climate_control_2", "valueEnable": "1"}]
    box = _capture_authed(a, {"code": 1000, "data": {"list": catalog}})
    assert a.fetch_capabilities() == catalog
    assert box["path"].startswith(
        f"/geelyTCAccess/tcservices/capability/{FAKE_VIN}?pageSize=2000")


def test_an_answer_without_a_catalogue_is_an_empty_one():
    """And a call that fails says so. The setup lives with both
    (_car_catalogue)."""
    a = _client()
    _capture_authed(a, {"code": 1000, "data": None})
    assert a.fetch_capabilities() == []
    _capture_authed(a, {"code": 1000, "data": {"list": None}})
    assert a.fetch_capabilities() == []

    def boom(method, path, body):
        raise RuntimeError("gateway down")

    refusal = {"code": "8500", "message": f"busy {FAKE_VIN}", "data": None}
    for call, words in ((boom, "gateway down"), (lambda *a: refusal, "8500"),
                        (lambda *a: {"status": 503, "error": "Down"}, "Down")):
        a._authed_apis_call = call
        try:
            a.fetch_capabilities()
        except RuntimeError as e:
            assert words in str(e) and FAKE_VIN not in str(e), e
        else:
            raise AssertionError("a failed call read as a car with nothing")


# ---------------------------------------------------------------- control ---

def test_control_prefers_the_uid_the_jwt_exchange_returned():
    """The session exchange can return a different userId than the config
    entry stores; commands must run as the identity the JWT belongs to."""
    a = _client()
    a._jwt_uid = "uid-from-jwt"
    box = _capture_authed(a)
    a.control("RCC", [{"key": "operation", "value": "1"}], duration=180)
    body = json.loads(box["body"])
    assert body["userId"] == "uid-from-jwt"
    assert body["operationScheduling"]["duration"] == 180


def test_control_latest_sends_the_apps_other_body_shape():
    """An E2 app was captured opening its frunk with `latest: true` and no
    operationScheduling block (#72) - the shape request_position_refresh
    already uses for PAI. With the flag the body is that shape exactly;
    without it nothing changes."""
    a = _client()
    box = _capture_authed(a)
    params = [{"key": "operation", "value": "1"}, {"key": "rlu.target", "value": "1"}]
    a.control("rlu", params, latest=True)
    body = json.loads(box["body"])
    assert box["method"] == "PUT"
    assert box["path"] == f"/remote-control/vehicle/telematics/{FAKE_VIN}"
    assert body["latest"] is True
    assert "operationScheduling" not in body
    assert body["serviceId"] == "rlu" and body["serviceParameters"] == params
    assert body["command"] == "start" and body["creator"] == "tc"

    a.control("rlu", params)
    body = json.loads(box["body"])
    assert "latest" not in body and "operationScheduling" in body


def test_rapid_climate_bundles_ac_and_seat_heat():
    a = _client()
    box = _capture_authed(a)
    a.rapid_climate(ac=True, temp="22", heat_seats=["11", "19"],
                    vent_seats=None, vlt=True)
    assert box["method"] == "POST"
    assert box["path"] == f"/charge-server/ecarx_charge_set/{FAKE_VIN}"
    body = json.loads(box["body"])
    assert body["bizType"] == "7"
    assert body["command"] == "immediately"
    assert body["ac"] == "true" and body["vlt"] == "true"  # strings, not bools
    assert body["temp"] == "22"
    assert body["heat"] == [{"level": "3", "pos": "11"},
                            {"level": "3", "pos": "19"}]
    assert "ventilation" not in body, "unused seat blocks must be absent"


def test_rapid_climate_vent_variant_omits_the_heat_block():
    a = _client()
    box = _capture_authed(a)
    a.rapid_climate(ac=False, temp="20", heat_seats=None,
                    vent_seats=["11"], vlt=False)
    body = json.loads(box["body"])
    assert body["ac"] == "false" and body["vlt"] == "false"
    assert body["ventilation"] == [{"level": "3", "pos": "11"}]
    assert "heat" not in body


def test_a_rejected_rapid_climate_is_a_control_error():
    a = _client()
    _capture_authed(a, {"code": "failure", "message": "Operation failed"})
    try:
        a.rapid_climate(ac=True, temp="22", heat_seats=None,
                        vent_seats=None, vlt=False)
    except api.GeelyControlError as e:
        assert e.code == "failure"
    else:
        raise AssertionError("a rejected command was reported as success")


def test_the_access_code_is_minted_by_the_backend_that_will_exchange_it():
    """#9: a Brazilian account resolves to NA (apis.ecloudus.com), but the
    code was always minted by the EU cidpsso host - and the NA gateway
    refuses foreign codes with 8500, the same rule the APAC path documents.
    The mint host must follow the exchange host."""
    a = _client()
    seen = {}
    def fake_get(host="m-lcmsam-eu.geely.com"):
        seen["host"] = host
        return "AC-X"
    a._get_access_code = fake_get
    a.control_host = "apis.ecloudus.com"
    _scripted_mtls(a, [{"code": 1000, "data": {"accessToken": "T", "userId": "U"}}])
    a.refresh_jwt()
    assert seen["host"] == "m-lcmsam-us.geely.com"

    seen.clear()
    a2 = _client()
    a2._get_access_code = fake_get
    a2.control_host = "apis.ecloudeu.com"
    _scripted_mtls(a2, [{"code": 1000, "data": {"accessToken": "T", "userId": "U"}}])
    a2.refresh_jwt()
    assert seen["host"] == "m-lcmsam-eu.geely.com"

    # An area that names its own login-code host (#105, the UAE with the
    # owner's keys) mints there, whatever its control host is called.
    seen.clear()
    assert a2.mint_host is None, "a shipped region keeps the choice above"
    a3 = _client(control_host="tsp-geely-apis-uae.xcloudsvc.com",
                 mint_host="m-lcmsam-ae.geely.com")
    a3._get_access_code = fake_get
    _scripted_mtls(a3, [{"code": 1000, "data": {"accessToken": "T", "userId": "U"}}])
    a3.refresh_jwt()
    assert seen["host"] == "m-lcmsam-ae.geely.com"


# ------------------------------------------- scheduled charging, slot 2 ---

def test_the_slot_2_schedule_goes_out_in_the_e2_apps_own_body():
    """Captured from the E2's app both ways (#72): `timerId` "2" for start and
    stop alike, the window as a start and its length, in the app's key order."""
    a = _client()
    for command, start, end, length in (("start", "23:00", "07:00", "08:00"),
                                        ("stop", "10:00", "17:00", "07:00")):
        box = _capture_authed(a)
        a.scheduled_charging_set_slot_2(command=command, start_time=start, end_time=end)
        assert box["method"] == "POST"
        assert box["path"] == f"/charge-server/ecarx_charge_set/{FAKE_VIN}"
        body = json.loads(box["body"])
        assert list(body) == ["bizType", "command", "pin", "scheduleList",
                              "sessionId", "timerId", "timestamp", "vin"], body
        assert list(body["scheduleList"][0]) == ["day", "duration", "startTime",
                                                 "timerActivation"], body
        stamp = body.pop("timestamp")
        assert stamp.isdigit() and len(stamp) == 13, stamp
        assert body == {"bizType": "2", "command": command, "pin": "",
                        "scheduleList": [{"day": "1,2,3,4,5,6,7", "duration": length,
                                          "startTime": start, "timerActivation": "1"}],
                        "sessionId": "", "timerId": "2", "vin": FAKE_VIN}, body
    _capture_authed(a, {"code": 8070, "message": "busy"})
    try:
        a.scheduled_charging_set_slot_2(command="start", start_time="23:00",
                                        end_time="07:00", day="1,2,3")
    except api.GeelyControlError:
        pass
    else:
        raise AssertionError("a refused set was taken for a success")


def test_a_charging_window_length_crosses_midnight_and_is_never_empty():
    assert api.window_length("10:00", "17:00") == "07:00"
    assert api.window_length("23:00", "07:00") == "08:00"
    assert api.window_length("22:30", "06:15") == "07:45"
    assert api.window_length("00:00", "23:59") == "23:59"
    try:
        api.window_length("07:00", "07:00")
    except ValueError:
        pass
    else:
        raise AssertionError("a window with no length was accepted")


# ------------------------------------------- identifiers in error text ---

def test_a_key_that_matches_no_pin_names_no_vin_in_its_error():
    """The pin store sits in the car's own folder, named by its VIN, and the
    mismatch error - every poll's, after a key rotation - tells the owner
    where to add the new key. It reaches the log and every press's error."""
    pin_path = os.path.join(tempfile.mkdtemp(), FAKE_VIN, "server_pins.json")
    with _patched(socket=_FakeSocketModule(),
                  _strict_ctx=lambda: _FakeCtx(_verify_error(20)),
                  _pinning_ctx=lambda: _FakeCtx(_FakeTLSSock(der=b"EVIL")),
                  _spki_sha256_b64=lambda d: d.decode(),
                  _BUNDLED_TLS_PINS={"apis.ecloudeu.com": ("PINA",)}):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=pin_path)
        except api.GeelyTLSPinError as e:
            assert "man-in-the-middle" in str(e), str(e)
            assert FAKE_VIN not in str(e), str(e)
            assert f"...{FAKE_VIN[-4:]}" in str(e) and "server_pins.json" in str(e), str(e)
        else:
            raise AssertionError("trusted a key that matches no pin")


def test_a_status_read_refused_for_its_session_names_no_user_id():
    """The status read's query carries the user id, which mask_path cannot
    see: it takes out VIN-shaped segments only, and a user id has any length.
    A VIN the answer names is shortened as in the path."""
    for user_id in ("98765", "user.12345", "0123456789abcdef0123456789abcdef"):
        a = _client_with_jwt(user_id=user_id)
        _scripted_mtls(a, [{"code": 60000001,
                            "message": f"token invalid for {FAKE_VIN}"}])
        try:
            a.vehicle_status()
        except api.GeelyAuthError as e:
            assert user_id not in str(e) and FAKE_VIN not in str(e), str(e)
            assert "userId=***" in str(e) and "latest=" in str(e), str(e)
            assert f"token invalid for ...{FAKE_VIN[-4:]}" in str(e), str(e)
        else:
            raise AssertionError("a refused session read was taken as data")


def test_a_refused_command_shows_the_vin_shortened():
    """The platforms show a refusal's message as the error of the press -
    from each of the five writes that check one."""
    presses = (
        lambda a: a.control("RDL", [{"key": "door", "value": "all"}]),
        lambda a: a.scheduled_charging_set(command="start", start_time="23:00",
                                           end_time="07:00"),
        lambda a: a.scheduled_charging_set_slot_2(command="start", start_time="23:00",
                                                  end_time="07:00"),
        lambda a: a.scheduled_trip_set(command="start",
                                       scheduled_time_ms="1750000000000"),
        lambda a: a.rapid_climate(ac=True, temp="22", heat_seats=None,
                                  vent_seats=None, vlt=False),
    )
    for n, press in enumerate(presses):
        a = _client_with_jwt()
        _scripted_mtls(a, [{"code": "8070", "success": False,
                            "message": f"vehicle {FAKE_VIN} is busy"}])
        try:
            press(a)
        except api.GeelyControlError as e:
            assert e.code == "8070" and FAKE_VIN not in e.message, (n, e.message)
            assert e.message == f"vehicle ...{FAKE_VIN[-4:]} is busy", (n, e.message)
        else:
            raise AssertionError(f"press {n}: a refusal was taken as accepted")
    # No VIN to shorten, or no message at all, reads as before.
    try:
        api._check_control_resp({"code": "8070", "message": "busy"}, FAKE_VIN)
    except api.GeelyControlError as e:
        assert e.message == "busy"
    try:
        api._check_control_resp({"code": "8070"}, FAKE_VIN)
    except api.GeelyControlError as e:
        assert e.message == "Geely server returned code='8070'"


# ------------------------------------------- the session in a gateway's words ---

# Invented values, each long enough to be taken out (api._HIDE_MIN_LEN), and
# none of them a word the error wording uses.
_JWT = "jwt-session-0001-abcdef"
_CIDPSSO = "cidpsso-token-0001"
_USER = "uid-000123456"
_EMAIL = "owner@example.com"
_ONE_TIME = "AC-onetime-0001"


def _session_client(**over):
    a = _client(user_id=_USER, cidpsso_token=_CIDPSSO, email=_EMAIL, **over)
    a._jwt = _JWT
    a._jwt_exp = int(time.time()) + 3600
    return a


def _echo(*values):
    """A gateway's refusal worded around what it was sent."""
    return "denied for " + " / ".join(values)


def _left_out(text, values):
    """Each value masked where it stood, at its own length, so nothing around
    it moves."""
    for v in values:
        assert v not in text, (v, text)
        assert api._mask(v) in text, (v, text)


def test_a_status_read_refused_in_words_that_repeat_the_session_leaves_it_out():
    """redact() goes by key name, so a refusal worded around the token, the
    user id or the e-mail it was sent carried them whole into the log and the
    re-authentication card."""
    secret = (_JWT, _CIDPSSO, _USER, _EMAIL)
    a = _session_client()
    _scripted_mtls(a, [{"code": 60000001, "message": _echo(*secret)}])
    try:
        a.vehicle_status()
    except api.GeelyAuthError as e:
        _left_out(str(e), secret)
    else:
        raise AssertionError("a refused session read was taken as data")


def test_a_refusal_that_repeats_the_app_id_leaves_it_out():
    """The signed calls send the app id, which for an area signed with local
    keys is the owner's own (#105): a refusal worded around it reached the
    re-authentication card and the log whole, and so did an outside error
    quoted through without_secrets()."""
    app = "fake-app-id-0001"
    a = _session_client(app_id=app)
    _scripted_mtls(a, [{"code": 60000001, "message": _echo(app)}])
    try:
        a.vehicle_status()
    except api.GeelyAuthError as e:
        _left_out(str(e), (app,))
    else:
        raise AssertionError("a refused session read was taken as data")
    _left_out(a.without_secrets(OSError(_echo(app))), (app,))


def test_a_refusal_that_repeats_the_device_id_leaves_it_out():
    """Every call to the control host sends the device id
    (X-DEVICE-IDENTIFIER), a hash of the user id and the VIN that stays the
    same while the account holds the car. A refusal worded around it reached
    the re-authentication card and the log whole, and so did an outside error
    quoted through without_secrets()."""
    dev = "0123456789abcdef0123456789abcdef"
    a = _session_client(device_id=dev)
    _scripted_mtls(a, [{"code": 60000001, "message": _echo(dev)}])
    try:
        a.vehicle_status()
    except api.GeelyAuthError as e:
        _left_out(str(e), (dev,))
    else:
        raise AssertionError("a refused session read was taken as data")
    _left_out(a.without_secrets(OSError(_echo(dev))), (dev,))


def test_a_refusal_that_repeats_the_session_leaves_it_out_of_the_press_and_the_trail():
    """The platforms show a refusal's message as the error of the press, and
    the trail keeps it for the diagnostics report."""
    secret = (_JWT, _CIDPSSO, _USER, _EMAIL)
    a = _session_client()
    _scripted_mtls(a, [{"code": "8070", "success": False,
                        "message": _echo(*secret) + f" on {FAKE_VIN}"}])
    try:
        a.control("RDL", [{"key": "door", "value": "all"}])
    except api.GeelyControlError as e:
        _left_out(e.message, secret)
        assert f"...{FAKE_VIN[-4:]}" in e.message and FAKE_VIN not in e.message, e.message
    else:
        raise AssertionError("a refusal was taken as accepted")
    note = a.command_trail[-1]
    assert note["outcome"] == "rejected", note
    for v in secret:
        assert v not in note["message"], (v, note)
    # Any other failure the trail notes - a socket's, a parser's - goes the
    # same way, and is masked before the trail cuts it short.
    a = _session_client()

    def broken(*args, **kw):
        raise OSError(_echo(*secret))

    a._mtls_send = broken
    try:
        a.control("RDL", [{"key": "door", "value": "all"}])
    except OSError:
        pass
    note = a.command_trail[-1]
    assert note["outcome"] == "error", note
    for v in secret:
        assert v not in note["message"], (v, note)


def test_a_sign_in_refused_in_words_that_repeat_what_it_sent_leaves_it_out():
    """The one-time code is fetched with the long-lived token and exchanged
    for the session; a refusal of either, worded around what it was sent, is
    a re-authentication card or a warning in the log. Both regions' exchanges,
    and their server faults as well as their refusals."""
    for code, exc in ((60000000, api.GeelyAuthError), (500, RuntimeError)):
        a = _session_client()
        reply = json.dumps({"code": code, "message": _echo(_CIDPSSO, _USER)}).encode()
        with _patched(_raw_https=lambda *a_, **k: reply):
            try:
                a._get_access_code()
            except exc as e:
                _left_out(str(e), (_CIDPSSO, _USER))
            else:
                raise AssertionError(f"getCode {code} was taken as a code")
    for code, exc in ((60000000, api.GeelyAuthError), (8500, RuntimeError)):
        a = _session_client()
        a._jwt = None
        a._get_access_code = lambda host=None: _ONE_TIME
        _scripted_mtls(a, [{"code": code, "message": _echo(_ONE_TIME, _CIDPSSO, _USER)}])
        try:
            a.refresh_jwt()
        except exc as e:
            _left_out(str(e), (_ONE_TIME, _CIDPSSO, _USER))
        else:
            raise AssertionError(f"session/secure {code} was taken as a session")
    for code, exc in (("60000000", api.GeelyAuthError), ("8500", RuntimeError)):
        a = _session_client(control_host="apis.ecloudkr.com")
        a._get_access_code = lambda host=None: _ONE_TIME
        reply = json.dumps({"resultCode": code,
                            "resultMessage": _echo(_ONE_TIME, _CIDPSSO, _USER, _EMAIL,
                                                   FAKE_VIN)}).encode()
        with _patched(_raw_https=lambda *a_, **k: reply):
            try:
                a._apac_session_exchange()
            except exc as e:
                _left_out(str(e), (_ONE_TIME, _CIDPSSO, _USER, _EMAIL))
                assert FAKE_VIN not in str(e) and f"...{FAKE_VIN[-4:]}" in str(e), str(e)
            else:
                raise AssertionError(f"APAC exchange {code} was taken as a session")


def test_a_sign_in_refusal_naming_the_address_lower_cased_leaves_it_out():
    """The original platform keeps the address as it was typed and sends it
    so, as receiverId; the session service may name it lower-cased - and a
    failure here is a warning in the log, a refusal a re-authentication
    card."""
    typed = "Owner.Name+cars@Example.COM"
    for code, exc in (("60000000", api.GeelyAuthError), ("8500", RuntimeError)):
        a = _client(user_id=_USER, cidpsso_token=_CIDPSSO, email=typed,
                    control_host="apis.ecloudkr.com")
        a._get_access_code = lambda host=None: _ONE_TIME
        reply = json.dumps({"resultCode": code, "resultMessage":
                            f"receiverId {typed.lower()} not matched"}).encode()
        with _patched(_raw_https=lambda *a_, **k: reply):
            try:
                a._apac_session_exchange()
            except exc as e:
                assert typed.lower() not in str(e).lower(), str(e)
                assert api._mask(typed) in str(e) and "not matched" in str(e), str(e)
            else:
                raise AssertionError(f"APAC exchange {code} was taken as a session")
    # What the coordinator and the actions quote goes the same way.
    assert typed.lower() not in a.without_secrets(OSError(f"for {typed.lower()}")).lower()


def test_a_cert_server_refusal_that_repeats_the_account_leaves_it_out():
    """Certificate provisioning sends the user id, the long-lived token and
    the app id - an owner's own for an area signed with local keys (#105);
    its refusals - a fault, and the region refusal said in words - reach the
    log."""
    import importlib.util
    if importlib.util.find_spec("cryptography") is None:
        skip("cryptography not installed")
    app = "fake-app-id-0001"
    sent = (_USER, _CIDPSSO, app)
    for info, file in (({"code": 500, "message": _echo(*sent)}, None),
                       ({"code": 1000, "data": {"checkCode": "chk"}},
                        {"code": 500, "message": _echo(*sent)}),
                       ({"code": "1501", "message": _echo(*sent)}, None),
                       ({"code": 1000, "data": {"checkCode": "chk"}},
                        {"code": "1501", "message": _echo(*sent)})):
        def fake_raw(host, method, path, headers, body, **kw):
            return json.dumps(info if path.endswith("/info") else file).encode()

        with tempfile.TemporaryDirectory() as d, _patched(_raw_https=fake_raw):
            try:
                api.provision_user_cert(
                    app_id=app, app_secret="s", user_id=_USER, cidpsso_token=_CIDPSSO,
                    cert_out_path=os.path.join(d, "cert.pem"),
                    key_out_path=os.path.join(d, "key.pem"))
            except (RuntimeError, api.GeelyRegionError) as e:
                _left_out(str(e), sent)
            else:
                raise AssertionError("a refused certificate was taken as issued")


def test_a_region_refusal_whose_message_is_not_a_sentence_is_redacted_by_key():
    """The region refusal quotes the server's own words. A hint or message
    that arrives as a structure is masked by key first, as a control
    refusal's is, so a token the server names in it - one the request never
    sent, which the value pass cannot know - is not quoted whole."""
    import importlib.util
    if importlib.util.find_spec("cryptography") is None:
        skip("cryptography not installed")
    issued = "srv-issued-token-0001"
    said = {"accessToken": issued, "reason": "verify"}
    for field, words in (("hint", said), ("message", said), ("message", [said])):
        refusal = {"code": "1501", field: words}

        def fake_raw(host, method, path, headers, body, **kw):
            return json.dumps(refusal).encode()

        with tempfile.TemporaryDirectory() as d, _patched(_raw_https=fake_raw):
            try:
                api.provision_user_cert(
                    app_id="APPID", app_secret="s", user_id=_USER, cidpsso_token=_CIDPSSO,
                    cert_out_path=os.path.join(d, "cert.pem"),
                    key_out_path=os.path.join(d, "key.pem"))
            except api.GeelyRegionError as e:
                assert issued not in str(e), (field, str(e))
                assert "***redacted***" in str(e) and "verify" in str(e), (field, str(e))
            else:
                raise AssertionError("a refused certificate was taken as issued")


def test_a_cert_file_refusal_that_repeats_the_certificate_device_id_leaves_it_out():
    """The certificate request sends a device id of its own, derived from the
    user id alone and the same at every setup of the account. A refusal of
    that request worded around it - a fault, and the region refusal said in
    words - reaches the setup log."""
    import hashlib
    import importlib.util
    if importlib.util.find_spec("cryptography") is None:
        skip("cryptography not installed")
    dev = hashlib.sha256(f"{_USER}_geely_ex5_ha".encode()).hexdigest()
    for file in ({"code": 500, "message": _echo(dev)},
                 {"code": "1501", "message": _echo(dev)}):
        def fake_raw(host, method, path, headers, body, **kw):
            return json.dumps({"code": 1000, "data": {"checkCode": "chk"}}
                              if path.endswith("/info") else file).encode()

        with tempfile.TemporaryDirectory() as d, _patched(_raw_https=fake_raw):
            try:
                api.provision_user_cert(
                    app_id="APPID", app_secret="s", user_id=_USER, cidpsso_token=_CIDPSSO,
                    cert_out_path=os.path.join(d, "cert.pem"),
                    key_out_path=os.path.join(d, "key.pem"))
            except (RuntimeError, api.GeelyRegionError) as e:
                _left_out(str(e), (dev,))
            else:
                raise AssertionError("a refused certificate was taken as issued")



def test_each_of_the_five_writes_leaves_the_session_out_of_its_refusal():
    """Each write checks its answer with the client's values, the user id the
    session was issued to included - it is the userId control() sends. A message that is not a sentence is redacted by key and then
    masked as text."""
    tsp = "tsp-uid-000987"
    secret = (_JWT, _CIDPSSO, _USER, _EMAIL, tsp)
    presses = (
        lambda a: a.control("RDL", [{"key": "door", "value": "all"}]),
        lambda a: a.scheduled_charging_set(command="start", start_time="23:00",
                                           end_time="07:00"),
        lambda a: a.scheduled_charging_set_slot_2(command="start", start_time="23:00",
                                                  end_time="07:00"),
        lambda a: a.scheduled_trip_set(command="start",
                                       scheduled_time_ms="1750000000000"),
        lambda a: a.rapid_climate(ac=True, temp="22", heat_seats=None,
                                  vent_seats=None, vlt=False),
    )
    for n, press in enumerate(presses):
        a = _session_client()
        a._jwt_uid = tsp
        _scripted_mtls(a, [{"code": "8070", "success": False, "message": _echo(*secret)}])
        try:
            press(a)
        except api.GeelyControlError as e:
            _left_out(e.message, secret)
        else:
            raise AssertionError(f"press {n}: a refusal was taken as accepted")
    a = _session_client()
    _scripted_mtls(a, [{"code": "8070", "success": False,
                        "message": {"accessToken": "other-token-0001",
                                    "why": _echo(_CIDPSSO, _USER)}}])
    try:
        a.control("RDL", [{"key": "door", "value": "all"}])
    except api.GeelyControlError as e:
        assert "other-token-0001" not in e.message, e.message
        _left_out(e.message, (_CIDPSSO, _USER))
    else:
        raise AssertionError("a refusal was taken as accepted")


def test_an_auth_refusal_leaves_out_every_token_the_call_carried():
    """A 1402 renews the session and the call goes again with the new token.
    A refusal that repeats the token it was sent must not show it whole, even
    when another call has cleared the cached one meanwhile - before a retry
    and after one."""
    a = _session_client()

    def refused(host, method, path, body, extra_headers=None):
        a._jwt = None        # another call's recovery cleared the cache
        return 200, json.dumps({"code": 60000001, "message":
                                _echo(extra_headers["Authorization"])}).encode()

    a._mtls_send = refused
    try:
        a.vehicle_status()
    except api.GeelyAuthError as e:
        _left_out(str(e), (_JWT,))
    else:
        raise AssertionError("a refused read was taken as data")

    a = _session_client()
    renewed = "jwt-session-0002-renewed"
    sent = []

    def send(host, method, path, body, extra_headers=None):
        sent.append(extra_headers["Authorization"])
        if len(sent) == 1:
            return 200, json.dumps({"code": 1402}).encode()
        a._jwt = None
        return 200, json.dumps({"code": 60000001, "message":
                                _echo(extra_headers["Authorization"])}).encode()

    def refresh():
        a._jwt = renewed
        a._jwt_exp = int(time.time()) + 3600

    a._mtls_send = send
    a.refresh_jwt = refresh
    try:
        a.vehicle_status()
    except api.GeelyAuthError as e:
        assert sent == [_JWT, renewed], sent
        _left_out(str(e), (renewed,))
    else:
        raise AssertionError("a refused retry was taken as data")


def test_a_client_built_without_the_constructor_still_sends_and_refuses():
    """Instances are also made through __new__ (the trail builds its deque
    lazily for them): reading the session values for a refusal must not turn
    a working command, or a refused one, into an AttributeError."""
    a = api.GeelyApi.__new__(api.GeelyApi)
    a.vin = FAKE_VIN
    a._authed_apis_call = lambda method, path, body: {"code": 1000, "success": True}
    assert a.rapid_climate(ac=True, temp="22", heat_seats=None, vent_seats=None,
                           vlt=False)["code"] == 1000
    a._authed_apis_call = lambda method, path, body: {"code": "8070", "success": False,
                                                      "message": "busy"}
    try:
        a.rapid_climate(ac=True, temp="22", heat_seats=None, vent_seats=None, vlt=False)
    except api.GeelyControlError as e:
        assert e.message == "busy", e.message
    else:
        raise AssertionError("a refusal was taken as accepted")


def test_the_client_quotes_any_text_without_its_session_for_the_coordinator():
    """without_secrets() is what the coordinator and the actions quote an
    error through: one raised outside the client, a socket's or a parser's,
    was never scrubbed where it was raised. The session values are masked
    and the VIN shortened, and a client built without the constructor still
    answers."""
    a = _session_client()
    a._jwt_uid = "tsp-uid-000987"
    secret = (_JWT, _CIDPSSO, _USER, _EMAIL, "tsp-uid-000987")
    said = a.without_secrets(OSError(_echo(*secret) + f" on {FAKE_VIN}"))
    _left_out(said, secret)
    assert FAKE_VIN not in said and f"...{FAKE_VIN[-4:]}" in said, said
    bare = api.GeelyApi.__new__(api.GeelyApi)
    assert bare.without_secrets("socket closed") == "socket closed"


def test_a_quoted_error_is_cut_short_and_only_after_the_masking():
    """An answer runs to 200,000 bytes, and was quoted whole. Two thousand
    characters are, and a value the cut falls into is masked before it: a
    part of it nothing would match. A control refusal's own words, which the
    platforms show, the same way."""
    a = _session_client()
    most = api._QUOTE_MAX
    assert most == 2000, most

    def refused(text):
        try:
            api._check_control_resp({"code": "8070", "message": text}, FAKE_VIN, a.hidden())
        except api.GeelyControlError as e:
            return e.message
        raise AssertionError("a refusal was taken as accepted")

    for quote in (lambda text: a.without_secrets(OSError(text)), refused):
        assert quote("x" * most) == "x" * most
        assert quote("x" * (most + 1)) == "x" * most + "..."
        lead = "x" * (most - 5)
        assert quote(lead + _JWT + "y" * 9000) == lead + api._mask(_JWT)[:5] + "..."
        # The VIN is shortened apart from the rest, and before the cut too.
        lead = "x" * (most - 10)
        assert quote(lead + FAKE_VIN + "y" * 9000) == lead + f"...{FAKE_VIN[-4:]}yyy..."
