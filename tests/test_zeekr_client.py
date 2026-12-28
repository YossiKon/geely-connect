"""The new-platform (Zeekr EM) client: signature oracles + mock-gateway roundtrip.

The client is standalone (stdlib + cryptography only), so these tests run
without Home Assistant. The mock gateway recomputes every signature exactly
like the real gateway does, so a signing or canonicalisation regression fails
here instead of on a user's car.

Only fake VINs appear in this file (conftest rule - never real ones).
"""

import ipaddress
import json
import os
import queue
import ssl as ssl_mod
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from conftest import CRLF, FAKE_VIN, load

zc = load("zeekr_client")
# api.py keeps the answer time and the class every connection here reads
# its answers through (_AnswerInTime).
_API = load("api")

# The account's legacy-platform VIN, replaced with a fake one (the original
# capture contained a personal VIN and is not committed).
LEGACY_VIN = "LJXK0EX50N00000001"

_EXPECTED_SIGS: list[bool] = []
_MOCK_PORT = 0
_ORIGINAL_HF_GATEWAY = zc.HF_GATEWAY
_ORIGINAL_IDAAS_CLASS = zc.ZeekrIdaas
_ORIGINAL_SSL_CTX = zc.ssl.create_default_context
# One verdict per "declared" answer the mock sends: did the client let
# the connection go at once, refusing the answer unread (_answer_sized)?
_LET_GO: "queue.Queue[bool]" = queue.Queue()


def test_xhmac_signature_vectors():
    # Captured from the real app through mitm (2026-08-10); no VINs involved.
    d1 = zc.hmac_sha256_b64(b'{"email":"junkprobe20260810@example.com","checkType":"1"}')
    assert d1 == "y3xKFmmlT+ooe28hs4L+ZH6XJIo4h+q4mHGxtEvVNvk=", f"digest1: {d1}"
    s1 = zc.idaas_sign(method="POST", path="/zeekr-cuc-idaas-sea/auth/checkUserV2",
                       query="", xdate="Monday, 10 Aug 2026 03:52:13 GMT")
    assert s1 == "S1dVls1aBlHHMFaplNqRgGDEqI1ucGI2T54DM8bYYc4=", f"sig1: {s1}"
    d2 = zc.hmac_sha256_b64(b'{"country":"AU"}')
    assert d2 == "lvSSQu3t9v7eUjtwcK5htLyPC0Lu+iPEmeO9+Vox+zo=", f"digest2: {d2}"
    s2 = zc.idaas_sign(method="POST", path="/overseas-app/protocol/service/getProtocol",
                       query="", xdate="Monday, 10 Aug 2026 03:50:10 GMT")
    assert s2 == "6OaWXiRb2PywlNyNTJb3Zkfvs2STK9oPtIApNlGKmcI=", f"sig2: {s2}"


# ---------------------------------------------------------------------------
# mock gateway - recomputes signatures exactly like the real gateways
# ---------------------------------------------------------------------------


class _MockGW(BaseHTTPRequestHandler):
    def _serve(self):  # noqa: C901 - route table
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        q = __import__("urllib.parse", fromlist=["urlparse"]).urlparse(self.path).query
        pth = __import__("urllib.parse", fromlist=["urlparse"]).urlparse(self.path).path
        ok = True
        if pth.startswith("/zeekr-cuc-idaas-sea/"):
            # IDaaS leg: X-HMAC-SIGNATURE / X-HMAC-DIGEST recomputation
            got = self.headers.get("X-HMAC-SIGNATURE")
            want = zc.idaas_sign(
                method=self.command, path=pth, query=q,
                xdate=self.headers.get("X-DATE", ""))
            ok = (got == want)
            _EXPECTED_SIGS.append(ok)
            want_d = zc.hmac_sha256_b64(body)
            ok = ok and (self.headers.get("X-HMAC-DIGEST") == want_d)
            _EXPECTED_SIGS.append(ok)
        elif (self.headers.get("x-app-id") == zc.HF_APP_ID
                and str(self.headers.get("x-api-signature-version", "")).startswith("1")):
            # HF leg (old-platform identity): v1.0 signature recompute
            got = self.headers.get("x-signature")
            want = zc._sign_v1(
                method=self.command, path=pth, query=q,
                accept=self.headers.get("accept", ""),
                nonce=self.headers.get("x-api-signature-nonce", ""),
                sig_version=self.headers.get("x-api-signature-version", ""),
                timestamp_ms=self.headers.get("x-timestamp", ""),
                body=body, secret=zc.HF_SECRET)
            ok = (got == want)
            _EXPECTED_SIGS.append(ok)
        else:
            # Everything else is the new gateway, which _request always
            # snc-signs: recompute X-SIGNATURE from the received headers.
            got = self.headers.get("X-SIGNATURE")
            want = zc.snc_sign(
                method=self.command,
                url=f"http://127.0.0.1:{_MOCK_PORT}{self.path}",
                headers={k: v for k, v in self.headers.items()},
                body=body)
            ok = (got == want)
            _EXPECTED_SIGS.append(ok)
            if self.headers.get("X-APP-ID") != zc.SNC_APP_ID:
                ok = False
                _EXPECTED_SIGS.append(False)
            nonce = self.headers.get("X-api-signature-nonce", "")
            if len(nonce) < 32:
                ok = False
                _EXPECTED_SIGS.append(False)

        if pth.startswith("/cap/"):
            _, _, framing, size, status = pth.split("/")
            self._answer_sized(framing, int(size), int(status))
            return
        if pth.startswith("/drip/"):
            _, _, part, count = pth.split("/")
            self._answer_dripped(part, int(count))
            return
        if pth.startswith("/head/"):
            _, _, kind, size = pth.split("/")
            self._answer_headed(kind, int(size))
            return
        if pth == "/user-service/device/http500":
            self.send_response(500)
            self.end_headers()
            return
        elif pth == "/user-service/device/code":
            payload = {"code": "1000", "success": True, "message": "ok",
                       "data": {"ddcCode": "MOCKDDC123"}}
        elif pth == "/ms-user-auth/v1.0/auth/login":
            try:
                req = json.loads(body)
            except Exception:
                req = {}
            if req.get("identifier") == "fail-identifier":
                payload = {"code": "1000", "success": True, "message": "ok", "data": {}}
            else:
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"accessToken": "mock-at", "refreshToken": "mock-rt",
                                    "userId": "mock-uid"}}
        elif pth == "/zeekr-cuc-idaas-sea/bad500":
            self.send_response(500)
            self.end_headers()
            return
        elif pth == "/zeekr-cuc-idaas-sea/auth/loginByEmailEncrypt":
            try:
                req = json.loads(body)
            except Exception:
                req = {}
            if req.get("email") == "empty@example.com":
                payload = {"code": "1000", "success": True, "message": "ok", "data": {}}
            else:
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"tokenValue": "mock-tv"}}
        elif pth == "/zeekr-cuc-idaas-sea/user/tspCode":
            payload = {"code": "1000", "success": True, "message": "ok",
                       "data": {"code": "mock-tsp-code", "clientId": "mock-client"}}
        elif pth == "/remote-control/vehicle/status/badgateway":
            self.send_response(500)
            self.end_headers()
            return
        elif pth == "/auth/account/session/secure":
            try:
                req = json.loads(body)
            except Exception:
                req = {}
            if req.get("authCode") == "empty":
                payload = {"code": "1000", "success": True, "message": "ok", "data": {}}
            elif (self.headers.get("x-app-id") == zc.HF_APP_ID
                    and str(self.headers.get("x-api-signature-version", "")).startswith("1")):
                # HF exchange (geelynos): mint the old-platform JWT
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"accessToken": "mock-hf", "expiresIn": 172800,
                                    "clientId": "MOCKCLIENT"}}
            else:
                # Only the HF exchange is sent here; anything else is a mistake.
                payload = {"code": "8500", "success": False,
                           "message": "not an HF exchange"}
                ok = False
                _EXPECTED_SIGS.append(False)
        elif pth == "/device-platform/api/v4.0/veh/vehicle-list":
            if self.headers.get("Authorization") != "mock-hf":
                payload = {"code": "8500", "success": False, "message": "bad token"}
                ok = False
                _EXPECTED_SIGS.append(False)
            elif self.headers.get("X-VEHICLE-SERIES") == "BARE":
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": [{"vin": FAKE_VIN, "nickName": "Bare EX5"}]}
            elif self.headers.get("X-VEHICLE-SERIES") == "DICT":
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"vin": FAKE_VIN, "nickName": "Dict EX5"}}
            elif self.headers.get("X-VEHICLE-SERIES") == "EMPTY":
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"foo": 1}}
            else:
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"serviceResult": {"operationResult": 0},
                                    "list": [{"vin": FAKE_VIN,
                                              "nickName": "Mock EX5",
                                              "appModelCode": "E245-J1",
                                              "engineType": "BEV"}]}}
        elif pth.startswith("/geelyTCAccess/tcservices/capability/"):
            if self.headers.get("Authorization") != "mock-hf":
                payload = {"code": "8500", "success": False, "message": "bad token"}
                ok = False
                _EXPECTED_SIGS.append(False)
            elif self.headers.get("X-Vehicle-IDENTIFIER") == "EMPTYVIN":
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"functionId": "AC"}}
            elif self.headers.get("X-Vehicle-IDENTIFIER") == "PAGEDVIN":
                # The old platform's own paging, as the legacy route reads it.
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"list": [{"functionId": "AC", "valueEnable": True},
                                             "not-a-row"],
                                    "total": 2}}
            else:
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": [{"functionId": "AC", "supported": True}]}
        elif pth.startswith("/remote-control/vehicle/status/"):
            if self.headers.get("Authorization") not in ("mock-at", "mock-hf") or \
                    self.headers.get("X-Vehicle-IDENTIFIER") not in (LEGACY_VIN, FAKE_VIN):
                payload = {"code": "8500", "success": False, "message": "bad token/vin"}
                ok = False
                _EXPECTED_SIGS.append(False)
            else:
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"result": {}, "vehicleStatus": {
                               "basicVehicleStatus": {"powerLevel": 98, "lockState": 1},
                               "additionalVehicleStatus": {"odometerValue": 12345}}}}
        elif pth.startswith("/remote-control/vehicle/telematics/"):
            if self.headers.get("Authorization") not in ("mock-at", "mock-hf"):
                payload = {"code": "8500", "success": False, "message": "bad token"}
                ok = False
                _EXPECTED_SIGS.append(False)
            else:
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"result": {"code": 1000}}}
        elif pth.startswith("/charge-server/ecarx_charge_set/"):
            if self.command != "POST" or self.headers.get("Authorization") != "mock-hf":
                payload = {"code": "8500", "success": False, "message": "bad token"}
                ok = False
                _EXPECTED_SIGS.append(False)
            else:
                payload = {"code": "1000", "success": True, "message": "ok",
                           "data": {"bizType": json.loads(body).get("bizType")}}
        else:
            payload = {"code": "404", "success": False, "message": "no route"}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _answer_sized(self, framing, size, status):
        """An answer of `size` bytes (_sized_answer) under `status`, framed
        by a Content-Length ("length"), in chunks ("chunked") or by the
        close ("close"). "declared" gives `size` as its Content-Length,
        sends 100 bytes and waits for the client to let the connection go;
        "short" gives it and sends ten bytes less. An answer in chunks over
        the client's cap never sends its last chunk, so a client that read
        on to its end would fail on the closed connection instead.
        "longline" sends, in chunks, a size line past http.client's 64 KiB
        and waits as "declared" does."""
        data = _sized_answer(size)
        crlf = bytes((13, 10))
        try:
            if framing == "longline":
                self.wfile.write(crlf.join((
                    b"HTTP/1.1 %d X" % status, b"Transfer-Encoding: chunked",
                    b"Connection: close", b"", b"")) + b"f" * 70000)
            elif framing == "chunked":
                self.wfile.write(crlf.join((
                    b"HTTP/1.1 %d X" % status, b"Transfer-Encoding: chunked",
                    b"Connection: close", b"", b"")))
                for i in range(0, size, 65536):
                    piece = data[i:i + 65536]
                    self.wfile.write(b"%x" % len(piece) + crlf + piece + crlf)
                if size <= zc._ANSWER_MAX:
                    self.wfile.write(b"0" + crlf + crlf)
            else:
                self.send_response(status)
                if framing != "close":
                    self.send_header("Content-Length", str(size))
                self.end_headers()
                self.wfile.write({"declared": data[:100],
                                  "short": data[:-10]}.get(framing, data))
            if framing in ("declared", "longline"):
                self.connection.settimeout(3)
                try:
                    let_go = self.connection.recv(1) == b""
                except TimeoutError:
                    let_go = False
                except OSError:  # reset: closed with the answer unread
                    let_go = True
                _LET_GO.put(let_go)
        except OSError:
            pass  # the client stopped reading at its cap
        self.close_connection = True

    def _answer_dripped(self, part, count):
        """A working answer (_sized_answer(200)) whose `part` comes a byte
        at a time, one each 0.1 s for `count` bytes, and the rest at once:
        "status" from the status line's start, "headers" from a header
        line's, and "length", "chunked" or "close" from the body's, framed
        so; "interim" sends `count` interim answers (100 Continue) first,
        one each 0.1 s, and then the answer whole. It stops once a write
        fails, as one does soon after the client lets the connection go."""
        crlf = bytes((13, 10))
        body = _sized_answer(200)
        framing = {"chunked": [b"Transfer-Encoding: chunked"], "close": []}.get(
            part, [b"Content-Length: %d" % len(body)])
        head = crlf.join([b"HTTP/1.1 200 X", *framing, b"X-Pad: " + b"p" * 100,
                          b"Connection: close", b"", b""])
        if part == "chunked":
            body = b"%x" % len(body) + crlf + body + crlf + b"0" + crlf + crlf
        answer = head + body
        if part == "interim":
            pieces = [b"HTTP/1.1 100 Continue" + crlf + crlf] * count
            first, rest = b"", answer
        else:
            start = {"status": 0, "headers": answer.index(b"X-Pad")}.get(part, len(head))
            pieces = [answer[i:i + 1] for i in range(start, start + count)]
            first, rest = answer[:start], answer[start + count:]
        try:
            self.wfile.write(first)
            for piece in pieces:
                time.sleep(0.1)
                self.wfile.write(piece)
            self.wfile.write(rest)
        except OSError:
            pass  # the client let the connection go
        self.close_connection = True

    def _answer_headed(self, kind, size):
        """A working answer whose head is `size` bytes in all
        (_padded_head): "lines" and "interim" with _sized_answer(200),
        "large" in header lines with _sized_answer of the client's whole
        cap, sent with its head in one write; "longline" a short head with
        one header line of `size` bytes, past http.client's 64 KiB; "both"
        that line after three of 64 KiB, so that reading it takes the head
        past 256 KiB as well (_both_limits_head)."""
        if kind == "longline":
            body = _sized_answer(200)
            answer = CRLF.join([b"HTTP/1.1 200 X", b"Content-Length: %d" % len(body),
                                b"X-Pad: " + b"p" * size, b"", b""]) + body
        elif kind == "both":
            body = _sized_answer(200)
            answer = _both_limits_head(size, len(body)) + body
        else:
            body = _sized_answer(zc._ANSWER_MAX if kind == "large" else 200)
            answer = _padded_head(size, len(body), interim=kind == "interim") + body
        try:
            self.wfile.write(answer)
        except OSError:
            pass  # the client refused the head and let the connection go
        self.close_connection = True

    do_GET = _serve
    do_POST = _serve
    do_PUT = _serve

    def log_message(self, *a):  # silence
        pass


def _make_server_cert(tmpdir: str):
    """Self-signed cert for 127.0.0.1; the client context is patched to skip
    verification, so this only needs to be a well-formed TLS certificate."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=1))
            .add_extension(
                x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                critical=False)
            .sign(key, hashes.SHA256()))
    key_path = os.path.join(tmpdir, "key.pem")
    cert_path = os.path.join(tmpdir, "cert.pem")
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption()))
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return key_path, cert_path


def _start_mock():
    """Start a TLS mock gateway and point the client's HF + IDaaS legs at it.

    The IDaaS transport is HTTPS-only (HTTPSConnection with
    ssl.create_default_context), so the mock speaks TLS with a self-signed
    cert and the test patches the client's context factory to skip
    verification for the duration."""
    global _MOCK_PORT
    tmpdir = tempfile.mkdtemp(prefix="geely-mock-")
    key_path, cert_path = _make_server_cert(tmpdir)
    srv = HTTPServer(("127.0.0.1", 0), _MockGW)
    ctx = ssl_mod.SSLContext(ssl_mod.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert_path, key_path)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    _MOCK_PORT = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def _no_verify():
        # zc.ssl IS the stdlib ssl module, so build from the saved original
        # (the patch below replaces the module attribute).
        c = _ORIGINAL_SSL_CTX()
        c.check_hostname = False
        c.verify_mode = ssl_mod.CERT_NONE
        return c

    zc.ssl.create_default_context = _no_verify
    zc.HF_GATEWAY = f"https://127.0.0.1:{_MOCK_PORT}"
    return srv, f"https://127.0.0.1:{_MOCK_PORT}", tmpdir


def _stop_mock(srv, tmpdir):
    zc.HF_GATEWAY = _ORIGINAL_HF_GATEWAY
    zc.ssl.create_default_context = _ORIGINAL_SSL_CTX
    srv.shutdown()
    srv.server_close()
    for f in ("key.pem", "cert.pem"):
        try:
            os.remove(os.path.join(tmpdir, f))
        except OSError:
            pass
    try:
        os.rmdir(tmpdir)
    except OSError:
        pass


def test_mock_gateway_roundtrip():
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()
    try:
        c = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        # The ms-user-auth leg login_tsp ends on, handed an identifier directly.
        c._ms_user_auth_login("mock-tv")
        assert c.access_token == "mock-at", f"ms-user-auth token: {c.access_token}"

        # HF leg: client-2 tspCode -> old-platform session/secure exchange
        hf_resp = zc._hf_request(
            "POST", "/auth/account/session/secure",
            query="identity_type=geelynos",
            body=json.dumps({"area": "SEA", "authCode": "MOCKTSP2"},
                            separators=(",", ":")).encode())
        assert hf_resp["data"]["accessToken"] == "mock-hf", f"hf exchange: {hf_resp}"
        c.hf_token = "mock-hf"

        # Vehicle calls ride the HF JWT on the old-platform endpoints.
        cars = c.list_vehicles("mock-uid")
        assert cars and cars[0]["vin"] == FAKE_VIN, f"list: {cars}"
        assert zc.vehicle_vin(cars[0]) == FAKE_VIN, "vin helper"
        assert zc.vehicle_nickname(cars[0]) == "Mock EX5", "nickname helper"
        st3 = c.vehicle_status_resp(FAKE_VIN, user_id="mock-uid")["data"]
        assert st3["vehicleStatus"]["basicVehicleStatus"]["powerLevel"] == 98, \
            f"hf status: {st3}"
        caps = c.fetch_capabilities(FAKE_VIN)
        assert caps and caps[0]["functionId"] == "AC", f"caps: {caps}"
        # The charge-server write a tokenless car's rapid climate goes out on.
        cs = c.charge_server_post(FAKE_VIN, {"bizType": 7})
        assert cs["code"] == "1000" and cs["data"] == {"bizType": 7}, cs

        ctl = c.control_resp(LEGACY_VIN, {"command": "start"})["data"]
        assert ctl.get("result", {}).get("code") == 1000, f"control: {ctl}"
        assert all(_EXPECTED_SIGS), f"signature failures: {_EXPECTED_SIGS}"
    finally:
        _stop_mock(srv, tmp)


def test_idaas_methods_roundtrip():
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()
    try:
        idaas = zc.ZeekrIdaas(gateway=url, path="zeekr-cuc-idaas-sea", country="AU")
        assert idaas.login_by_email_password("user@example.com", "pw") == "mock-tv"
        assert idaas.tsp_code("mock-tv")["code"] == "mock-tsp-code"
        assert all(_EXPECTED_SIGS), f"idaas signature failures: {_EXPECTED_SIGS}"
    finally:
        _stop_mock(srv, tmp)


def test_a_null_or_garbled_hf_lifetime_falls_back_to_two_days():
    """The HF lifetime was stored raw, and the adapter adds it to the clock
    after both sessions are re-minted: a null there raised before the expiry
    was saved, so the next poll ran the password login again."""
    class _Idaas:
        def __init__(self, country="AU", profile=None):
            pass

        def tsp_code(self, token_value, client_id=None, hide=()):
            return {"code": "c2"}

    original = zc.ZeekrIdaas
    zc.ZeekrIdaas = _Idaas
    try:
        # An hour or less is what the adapter renews early by.
        for lifetime, expected in ((None, 172800), ("soon", 172800),
                                   ("7200", 7200), ("3600", 172800),
                                   (True, 172800), (-5, 172800),
                                   (float("inf"), 172800)):
            c = zc.ZeekrClient("user@example.com", "pw")
            c._hf_request = lambda *a, **k: {
                "data": {"accessToken": "hf", "expiresIn": lifetime}}
            c.login_hf("tv")
            assert c.hf_expires_in == expected, (lifetime, c.hf_expires_in)
    finally:
        zc.ZeekrIdaas = original


def test_login_tsp_and_login_hf_use_the_idaas_leg():
    """login_tsp / login_hf construct ZeekrIdaas internally; point the class
    at the mock gateway for the duration of the test."""
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()

    def _factory(country: str = "AU", profile=None) -> zc.ZeekrIdaas:
        return _ORIGINAL_IDAAS_CLASS(gateway=url, path="zeekr-cuc-idaas-sea",
                                     country=country, profile=profile)

    zc.ZeekrIdaas = _factory
    try:
        c = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        c.login_tsp("mock-tv")
        assert c.access_token == "mock-at", f"tsp login token: {c.access_token}"
        assert c.hf_token == "mock-hf", "tsp login should mint the HF JWT"

        c2 = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        c2.login_hf("mock-tv")
        assert c2.hf_token == "mock-hf", "hf-only renewal failed"
        assert c2.hf_expires_in == 172800, f"expiresIn: {c2.hf_expires_in}"
        assert all(_EXPECTED_SIGS), f"tsp/hf signature failures: {_EXPECTED_SIGS}"
    finally:
        zc.ZeekrIdaas = _ORIGINAL_IDAAS_CLASS
        _stop_mock(srv, tmp)


def test_auth_errors_and_bad_gateway_responses():
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()
    try:
        # Not logged in: vehicle calls refuse without an HF session.
        c = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        try:
            c.vehicle_status_resp(FAKE_VIN)
            assert False, "expected ZeekrAuthError without an HF session"
        except zc.ZeekrAuthError:
            pass
        try:
            c.control_resp(FAKE_VIN, {"command": "start"})
            assert False, "expected ZeekrAuthError without an HF session"
        except zc.ZeekrAuthError:
            pass

        # IDaaS logins that return no tokenValue raise ZeekrAuthError.
        idaas = zc.ZeekrIdaas(gateway=url, path="zeekr-cuc-idaas-sea")
        try:
            idaas.login_by_email_password("empty@example.com", "pw")
            assert False, "expected ZeekrAuthError when no tokenValue is returned"
        except zc.ZeekrAuthError:
            pass
        assert all(_EXPECTED_SIGS), f"idaas signature failures: {_EXPECTED_SIGS}"

        # Bad token: the gateway answers 8500 -> ZeekrApiError. (The route
        # deliberately marks these requests as failed in the signature log,
        # so the all() assertion above already ran.)
        _EXPECTED_SIGS.clear()
        c.hf_token = "not-a-token"
        try:
            c.vehicle_status_resp(FAKE_VIN)
            assert False, "expected ZeekrApiError for a bad token"
        except zc.ZeekrApiError:
            pass

        # Non-200: _hf_request raises with the status.
        try:
            zc._hf_request("GET", "/remote-control/vehicle/status/badgateway")
            assert False, "expected ZeekrApiError for HTTP 500"
        except zc.ZeekrApiError as e:
            assert "500" in str(e), f"unexpected message: {e}"
    finally:
        _stop_mock(srv, tmp)


def test_a_failed_login_never_leaks_a_token_into_the_exception_text():
    """#33 security review (S2): every raise here folds the response body
    through redact(), because the adapter surfaces our error text on Home
    Assistant's re-auth card. A body carrying a token but no tokenValue must
    come out masked, not verbatim."""
    # A success envelope (so _check_resp passes) whose data carries tokens but
    # no tokenValue: login_by_email_password then raises with the body folded in.
    leaky = {"code": "1000", "success": True,
             "data": {"accessToken": "eyJLEAK.header.sig", "refreshToken": "RT-LEAK-9"}}
    orig = zc._post_json
    zc._post_json = lambda url, body, headers, hide=(): leaky
    try:
        raised = None
        try:
            zc.ZeekrIdaas().login_by_email_password("owner@example.com", "fake-password")
        except zc.ZeekrAuthError as e:
            raised = str(e)
    finally:
        zc._post_json = orig
    assert raised is not None, "expected ZeekrAuthError"
    assert "eyJLEAK" not in raised and "RT-LEAK-9" not in raised, raised
    assert "***redacted***" in raised


def test_check_resp_strict_vs_lenient_by_leg():
    """#33 review C1: the HF/vehicle gateway (code 1000 capture-verified) treats a
    200-wrapped non-1000 code as an error so the adapter's renewal/reauth re-arms;
    the IDaaS/ms-user-auth legs stay lenient because their success code is not
    captured and guessing it would raise on a good login. Explicit success:false
    is an error on either leg; affirmative success always passes."""
    # Lenient (default): only explicit success:false is an error.
    zc._check_resp({"code": "1000", "success": True})
    zc._check_resp({"code": "77", "data": {}})           # unknown code -> ok (lenient)
    zc._check_resp({"data": {"x": 1}})                    # no code/success -> ok
    try:
        zc._check_resp({"success": False, "code": "1000"})
        assert False, "explicit success:false must raise"
    except zc.ZeekrApiError:
        pass
    # Strict (HF/vehicle): a present non-1000 code is a 200-wrapped error.
    zc._check_resp({"code": 1000}, ok_codes=zc._OK_CODES)
    zc._check_resp({"data": {"x": 1}}, ok_codes=zc._OK_CODES)   # no code -> ok
    for bad in ({"code": "401", "message": "token expired"}, {"code": 4001}):
        try:
            zc._check_resp(bad, ok_codes=zc._OK_CODES)
            assert False, f"expected ZeekrApiError for {bad}"
        except zc.ZeekrApiError:
            pass


def test_a_non_json_error_body_is_dropped_from_the_exception():
    """_safe_detail must not fold an unparseable body into exception text -
    it could be anything, so it is omitted rather than guessed at."""
    assert "omitted" in zc._safe_detail(b"\x00\x01 not json")
    assert zc._safe_detail(b'{"accessToken":"eyJX.Y.Z"}') == "{'accessToken': '***redacted***'}"


def test_the_account_country_reaches_the_request_headers():
    """#33 review (N1): the country was accepted and then dropped, so every
    IDaaS call went out as AU regardless of who logged in. It must now ride the
    Country / RegistCountry headers."""
    captured: dict = {}
    orig = zc._post_json

    def _cap(url, body, headers, hide=()):
        captured.update(headers)
        return {"data": {"tokenValue": "t"}}

    zc._post_json = _cap
    try:
        zc.ZeekrIdaas(country="NZ").login_by_email_password("owner@example.com", "fake-password")
    finally:
        zc._post_json = orig
    assert captured.get("Country") == "NZ", captured.get("Country")
    assert captured.get("RegistCountry") == "NZ", captured.get("RegistCountry")


def test_rsa_password_encryption_is_pkcs1_and_wrapped():
    ct = zc._rsa_encrypt_password("hunter2")
    lines = ct.split("\n")
    assert all(len(l) <= 76 for l in lines), "base64 must wrap at 76 columns"
    assert "=" in lines[-1], "base64 padding expected on the last line"
    # PKCS#1 v1.5 of a 128-byte RSA-1024 modulus: ciphertext is 128 bytes.
    decoded = __import__("base64").b64decode("".join(lines))
    assert len(decoded) == 128, f"unexpected ciphertext length: {len(decoded)}"


def test_rsa_password_encryption_rejects_non_rsa_keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    der = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo)
    saved = zc._UB_B_G
    zc._UB_B_G = __import__("base64").b64encode(der).decode()
    try:
        try:
            zc._rsa_encrypt_password("pw")
            assert False, "expected ZeekrAuthError for a non-RSA key"
        except zc.ZeekrAuthError:
            pass
    finally:
        zc._UB_B_G = saved


def test_vehicle_record_helpers_accept_nested_shapes():
    flat = {"vin": "L6T00000000000000", "nickname": "Nested EX5"}
    nested = {"vehicleInfo": {"vin": "L6T00000000000000",
                              "carNickName": "Nested EX5"}}
    assert zc.vehicle_vin(flat) == "L6T00000000000000"
    assert zc.vehicle_vin(nested) == "L6T00000000000000"
    assert zc.vehicle_nickname(flat) == "Nested EX5"
    assert zc.vehicle_nickname(nested) == "Nested EX5"
    assert zc.vehicle_vin(None) is None
    assert zc.vehicle_vin(42) is None
    assert zc.vehicle_nickname(None) == ""
    assert zc.vehicle_nickname([]) == ""
    assert zc.vehicle_vin({"vin": "L6T00000000000000", "VIN": "x"}) == "L6T00000000000000"
    assert zc.vehicle_vin({"vehicle": {"vehicleVin": "L6T00000000000000"}}) == \
        "L6T00000000000000"
    assert zc.vehicle_nickname({"vehicleName": "A"}) == "A"
    assert zc.vehicle_nickname({"vehicleInfo": {"name": "B"}}) == "B"


def test_vehicle_status_and_no_session_guards():
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()
    try:
        # vehicle_model on the client sets the X-VEHICLE-SERIES/MODEL headers.
        c = zc.ZeekrClient("user@example.com", "pw", gateway=url,
                           vehicle_model="E245-J1")
        c.hf_token = "mock-hf"
        st = c.vehicle_status_resp(FAKE_VIN)["data"]
        assert st["vehicleStatus"]["basicVehicleStatus"]["powerLevel"] == 98, st

        # fetch_capabilities with a non-list data payload -> [].
        assert c.fetch_capabilities("EMPTYVIN") == []
        # ...and with the old platform's paged data.list -> its rows.
        assert c.fetch_capabilities("PAGEDVIN") == [
            {"functionId": "AC", "valueEnable": True}]

        # No HF session: the vehicle methods refuse with ZeekrAuthError.
        c2 = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        for call in (lambda: c2.vehicle_status_resp(FAKE_VIN),
                     lambda: c2.fetch_capabilities(FAKE_VIN),
                     lambda: c2.list_vehicles("mock-uid"),
                     lambda: c2.control_resp(FAKE_VIN, {"command": "start"}),
                     lambda: c2.charge_server_post(FAKE_VIN, {"bizType": 7})):
            try:
                call()
                assert False, "expected ZeekrAuthError without an HF session"
            except zc.ZeekrAuthError:
                pass
        assert all(_EXPECTED_SIGS), f"signature failures: {_EXPECTED_SIGS}"
    finally:
        _stop_mock(srv, tmp)


def test_request_body_and_query_options():
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()
    try:
        c = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        # A body is sent and signed.
        resp = c._request("POST", "/user-service/device/code", body=b"{}")
        assert resp["data"]["ddcCode"] == "MOCKDDC123", resp
        # query param is appended and signed.
        resp2 = c._request("GET", "/user-service/device/code", query="a=1")
        assert resp2["data"]["ddcCode"] == "MOCKDDC123", resp2
        assert all(_EXPECTED_SIGS), f"signature failures: {_EXPECTED_SIGS}"
    finally:
        _stop_mock(srv, tmp)


def test_plain_http_transport_branches():
    """The http:// branches of _request/_hf_request (a plain-HTTP gateway)."""
    _EXPECTED_SIGS.clear()
    srv = HTTPServer(("127.0.0.1", 0), _MockGW)
    global _MOCK_PORT
    _MOCK_PORT = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{_MOCK_PORT}"
        c = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        # An snc-signed call over plain HTTP, its signature recomputed by
        # the mock, then the ms-user-auth leg.
        resp = c._request("POST", "/user-service/device/code", body=b"{}")
        assert resp["data"]["ddcCode"] == "MOCKDDC123", resp
        assert _EXPECTED_SIGS, "the snc-signed call was not checked"
        c._ms_user_auth_login("mock-tv")
        assert c.access_token == "mock-at", "http login failed"
        before_hf = len(_EXPECTED_SIGS)

        zc.HF_GATEWAY = url
        cars = zc._hf_request(
            "GET", "/device-platform/api/v4.0/veh/vehicle-list",
            query="needSharedCar=true", token="mock-hf")
        assert cars["data"]["list"][0]["vin"] == FAKE_VIN, cars
        assert len(_EXPECTED_SIGS) > before_hf, "the HF leg's signature was not checked"
        assert all(_EXPECTED_SIGS), f"signature failures: {_EXPECTED_SIGS}"
    finally:
        zc.HF_GATEWAY = _ORIGINAL_HF_GATEWAY
        srv.shutdown()


def test_snc_sign_query_canonical_and_non_whitelisted_headers():
    # Direct snc_sign call with a query and a non-whitelisted header: the
    # canonical must include the sorted query and skip the foreign header.
    sig = zc.snc_sign(
        method="GET",
        url="https://gw.example.com/ms-app-bff/api/v4.0/veh/vehicle-list?needSharedCar=true&a=1",
        headers={"X-APP-ID": "GEELYSEACH001M0001", "X-FOO": "bar",
                 "Authorization": ""},
        body=b"")
    assert isinstance(sig, str) and sig, "snc signature missing"
    # Deterministic: same inputs, same signature.
    sig2 = zc.snc_sign(
        method="GET",
        url="https://gw.example.com/ms-app-bff/api/v4.0/veh/vehicle-list?needSharedCar=true&a=1",
        headers={"X-APP-ID": "GEELYSEACH001M0001", "X-FOO": "bar",
                 "Authorization": ""},
        body=b"")
    assert sig == sig2, "snc signature not deterministic"


# ---------------------------------------------------------------------------
# snc_sign against a canonical written apart from it
#
# Every other test recomputes X-SIGNATURE with zc.snc_sign itself (the mock
# gateways do), so a change inside snc_sign would leave them all green while
# the real gateway refused every Geely EM request. This builder shares no code
# with the client: it is the docstring's canonical plus the rules snc_sign
# applies that the docstring does not state (which headers are signed, an
# empty token left out, the query and body lines only when present, the path
# cut at "?", an IP gateway's own path). It catches a change to snc_sign, not
# a rule the port got wrong from the start; live use checks those only for
# the requests the integration sends.
# ---------------------------------------------------------------------------

_SNC_SIGNED = frozenset({
    "x-app-id", "content-type", "x-api-signature-nonce", "x-timestamp",
    "x-api-signature-version", "x-project-id", "authorization",
    "accept-language", "x-vin", "x-device-id", "x-platform",
})


def _independent_snc(*, method, url, headers, body, secret):
    import hashlib
    import hmac
    from base64 import b64encode
    lines = []
    for name, value in headers.items():
        low = name.lower()
        if low not in _SNC_SIGNED:
            continue
        if low in ("authorization", "x-vin") and not value:
            continue        # an empty token or x-vin is not signed
        lines.append(low + ":" + value + "\n")
    canonical = "".join(sorted(lines))
    base, _, query = url.partition("?")
    pairs = []
    for pair in query.split("&"):
        if pair:
            key, _, value = pair.partition("=")
            value = value.replace("*", "%2A").replace("%2F", "/").replace("%3F", "?")
            pairs.append(key + "=" + value)
    if pairs:
        canonical += "&".join(sorted(pairs)) + "\n"
    if body and "json" in headers.get("Content-Type", "").lower():
        canonical += b64encode(hashlib.md5(body).digest()).decode() + "\n"
    canonical += method.upper() + "\n"
    if ".com" in base:
        canonical += base[base.index(".com") + 4:]
    else:                                   # an IP gateway: the URL's own path
        canonical += "/" + base.split("://", 1)[1].split("/", 1)[1]
    return b64encode(hmac.new(secret.encode(), canonical.encode(),
                              hashlib.sha256).digest()).decode()


def _snc_headers(**more):
    headers = {
        "X-APP-ID": zc.SNC_APP_ID, "Accept": zc.ACCEPT,
        "X-AGENT-TYPE": "android", "Connection": "close",
        "Content-Type": "application/json; charset=UTF-8",
        "User-Agent": "okhttp/4.11.0", "X-PROJECT-ID": zc.SNC_PROJECT_ID,
        "AppId": "ONEX97FB91F061405", "X-API-SIGNATURE-VERSION": "2.0",
        "X-API-SIGNATURE-NONCE": "00000000-0000-0000-0000-000000000001",
        "X-TIMESTAMP": "1764150000000",
        "X-DEVICE-ID": "00000000-0000-0000-0000-000000000002",
        "X-PLATFORM": "APP", "X-APP-OS-VERSION": "17", "ACCEPT-LANGUAGE": "en-AU",
    }
    headers.update(more)
    return headers


def test_snc_sign_matches_a_canonical_built_apart_from_it():
    gw = "https://sea-snc-tsp-api-gw.zeekrlife.com"
    cases = [
        # The login leg: a JSON body, no session yet.
        ("POST", gw + "/ms-user-auth/v1.0/auth/login", _snc_headers(),
         b'{"identifier":"fake-id"}'),
        # A session and a vehicle token; a query to sort and restore.
        ("GET", gw + "/ms-app-bff/api/v4.0/veh/vehicle-list?needSharedCar=true&a=x*y%2Fz%3F",
         _snc_headers(Authorization="fake-access", **{"x-vin": "fake-x-vin-0123"}), b""),
        # Empty Authorization and x-vin are left out of the canonical.
        ("GET", gw + "/ms-vehicle-status/api/v1.0/vehicle/status/latest?target=new&latest=false",
         _snc_headers(Authorization="", **{"x-vin": ""}), b""),
        # A body under a content type that is not JSON is not hashed.
        ("POST", gw + "/ms-remote-control/x", _snc_headers(**{"Content-Type": "text/plain"}),
         b"not json"),
        # A port after a .com host stays in the signed path, as the ported
        # rule has it (the app's gateways carry no port).
        ("GET", "https://gw.example.com:8443/ms-app-bff/x?b=2&a=1", _snc_headers(), b""),
        # An IP gateway (the test mocks): the path is the URL's own.
        ("POST", "http://127.0.0.1:8080/ms-user-auth/v1.0/auth/login", _snc_headers(),
         b'{"identifier":"fake-id"}'),
    ]
    for secret in (zc.SNC_SECRET, "ZmFrZS1ldS1zZWNyZXQ="):
        for method, url, headers, body in cases:
            got = zc.snc_sign(method=method, url=url, headers=headers, body=body,
                              secret=secret)
            want = _independent_snc(method=method, url=url, headers=headers,
                                    body=body, secret=secret)
            assert got == want, (method, url)
    # Two signatures pinned once from today's signer, which the live gateway
    # accepts for the requests the integration sends. They cover two shapes,
    # the login leg and a session with x-vin and a query to restore and sort,
    # so a change made to the signer and to the builder above alike still
    # shows for these two.
    assert zc.snc_sign(method="POST", url=gw + "/ms-user-auth/v1.0/auth/login",
                       headers=_snc_headers(), body=b'{"identifier":"fake-id"}') == \
        "cBiyFtFxl4049dIGFWxcD514K3cb863IlZvufer3HlM="
    assert zc.snc_sign(
        method="GET",
        url=gw + "/ms-app-bff/api/v4.0/veh/vehicle-list?needSharedCar=true&a=x*y%2Fz%3F",
        headers=_snc_headers(Authorization="fake-access", **{"x-vin": "fake-x-vin-0123"}),
        body=b"") == "IOPhbHZzpaqxFdEAygTsFS7h1wJRC4EDHfaVma7eaCA="


def test_idaas_transport_http_errors():
    srv, url, tmp = _start_mock()
    try:
        hdrs = zc.idaas_headers("POST", "/zeekr-cuc-idaas-sea/bad500", b"{}")
        try:
            zc._post_json(f"{url}/zeekr-cuc-idaas-sea/bad500", {}, hdrs)
            assert False, "expected ZeekrApiError for HTTP 500"
        except zc.ZeekrApiError as e:
            assert "500" in str(e), f"unexpected message: {e}"
        hdrs2 = zc.idaas_headers("GET", "/zeekr-cuc-idaas-sea/bad500", b"")
        try:
            zc._get_json(f"{url}/zeekr-cuc-idaas-sea/bad500", hdrs2)
            assert False, "expected ZeekrApiError for HTTP 500"
        except zc.ZeekrApiError as e:
            assert "500" in str(e), f"unexpected message: {e}"
    finally:
        _stop_mock(srv, tmp)


def _sized_answer(size):
    """A gateway answer of exactly `size` bytes: a working envelope whose
    data pads it out."""
    head, tail = b'{"code":"1000","success":true,"data":{"pad":"', b'"}}'
    return head + b"x" * (size - len(head) - len(tail)) + tail


def _padded_head(size, length, interim=False):
    """An answer's head of `size` bytes in all, its blank lines included:
    its status line, its Content-Length (`length`) and Connection: close,
    padded with X-Pad header lines of up to 64 KiB each - or, with
    `interim`, preceded by interim answers (100 Continue) of one such line
    each."""
    final = [b"HTTP/1.1 200 X", b"Content-Length: %d" % length, b"Connection: close"]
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


def _both_limits_head(size, length):
    """A head whose last header line is `size` bytes long, past
    http.client's 64 KiB, and comes after three of 64 KiB: the read of it
    that http.client asks for - 64 KiB and a byte - takes the head past 256
    KiB as well."""
    first = CRLF.join([b"HTTP/1.1 200 X", b"Content-Length: %d" % length]) + CRLF
    first += (b"X-Pad: " + b"p" * (65536 - 9) + CRLF) * 3
    assert size > 65536 and len(first) <= 256 * 1024 < len(first) + 65537, len(first)
    return first + b"X-Pad: " + b"p" * size + CRLF + CRLF


def _refused(call, path):
    try:
        call(path)
    except Exception as exc:  # noqa: BLE001 - the error is what is checked
        return exc
    raise AssertionError(f"{path} was read")


def test_an_answer_is_read_to_a_mebibyte_and_no_further():
    """Each of the four transports reads an answer of up to 1 MiB as before,
    however the gateway frames it - a Content-Length, chunks or the close -
    and one that stops short of its Content-Length as incomplete, as
    http.client always has. A longer one is not read past the cap, and not
    at all when its Content-Length says so - and the connection goes at
    once, though such an answer owns it: under a 200 it is refused with
    http.client's own HTTPException (what setup makes of it:
    test_config_flow_error_text); under any other status the refusal keeps
    that status. A read that fails lets the connection go as well. Through
    the real client and http.client, against the TLS mock."""
    import http.client

    cap = zc._ANSWER_MAX
    assert cap == 1 << 20, cap
    srv, url, tmp = _start_mock()
    try:
        client = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        hdrs = zc.idaas_headers("GET", "/cap", b"")
        calls = {
            "_hf_request": lambda p: zc._hf_request("GET", p),
            "_get_json": lambda p: zc._get_json(url + p, hdrs),
            "_post_raw_json": lambda p: zc._post_raw_json(url + p, b"{}", hdrs),
            "_request": lambda p: client._request("GET", p),
        }
        for name, call in calls.items():
            for framing in ("length", "chunked", "close"):
                got = call(f"/cap/{framing}/{cap}/200")
                assert got == json.loads(_sized_answer(cap)), (name, framing)
            for framing in ("length", "chunked", "close", "declared"):
                err = _refused(call, f"/cap/{framing}/{cap + 1}/200")
                assert type(err) is http.client.HTTPException, (name, framing, err)
                assert str(err) == f"an answer over {cap} bytes was not read", err
                if framing == "declared":
                    assert _LET_GO.get(timeout=10) is True, name
                err = _refused(call, f"/cap/{framing}/{cap + 1}/401")
                assert isinstance(err, zc.ZeekrApiError), (name, framing, err)
                # The body past the cap is not quoted either.
                assert str(err).endswith("HTTP 401: <non-JSON body omitted>"), (
                    name, framing, err)
                if name in ("_get_json", "_post_raw_json"):
                    assert err.status == 401, (name, framing, err.status)
                if framing == "declared":
                    assert _LET_GO.get(timeout=10) is True, name
            err = _refused(call, "/cap/short/1000/200")
            assert isinstance(err, http.client.IncompleteRead), (name, err)
            # http.client refuses a chunk's size line past 64 KiB, and does
            # not close the answer itself.
            err = _refused(call, "/cap/longline/0/200")
            assert type(err) is http.client.LineTooLong, (name, err)
            assert _LET_GO.get(timeout=10) is True, name
    finally:
        _EXPECTED_SIGS.clear()
        _stop_mock(srv, tmp)


def test_an_answer_is_read_for_a_minute_at_most():
    """Each read waits up to the connection's 20 s, so an answer that came a
    byte at a time, each well within that, was read for as long as it kept
    coming, and so was a run of interim answers (100 Continue), which
    http.client skips one after another with no count. Now none is read
    further once _ANSWER_SECONDS have passed since the request was sent -
    in its status line, in its headers, in its body however framed or in
    interim answers, on each of the four transports - with a TimeoutError,
    as for a read that timed out. One that comes slowly but ends in time is
    read whole. Through the real client and http.client, against the TLS
    mock, the minute made half a second: forty pieces at 0.1 s would take
    four."""
    assert _API._ANSWER_SECONDS == 60, _API._ANSWER_SECONDS
    assert zc._AnswerInTime is _API._AnswerInTime
    srv, url, tmp = _start_mock()
    saved = _API._ANSWER_SECONDS
    try:
        client = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        hdrs = zc.idaas_headers("GET", "/drip", b"")
        calls = {
            "_hf_request": lambda p: zc._hf_request("GET", p),
            "_get_json": lambda p: zc._get_json(url + p, hdrs),
            "_post_raw_json": lambda p: zc._post_raw_json(url + p, b"{}", hdrs),
            "_request": lambda p: client._request("GET", p),
        }
        for name, call in calls.items():
            _API._ANSWER_SECONDS = 0.5
            for part in ("status", "headers", "length", "chunked", "close", "interim"):
                began = time.monotonic()
                err = _refused(call, f"/drip/{part}/40")
                took = time.monotonic() - began
                assert type(err) is TimeoutError, (name, part, err)
                assert str(err) == ("an answer still arriving after 0.5 s "
                                    "was not read further"), (name, part, err)
                assert 0.5 <= took < 2.5, (name, part, took)
            _API._ANSWER_SECONDS = 3
            got = call("/drip/length/5")
            assert got == json.loads(_sized_answer(200)), (name, got)
    finally:
        _API._ANSWER_SECONDS = saved
        _EXPECTED_SIGS.clear()
        _stop_mock(srv, tmp)


def test_an_answer_s_head_is_read_to_256_kib():
    """An answer's head - its status line, its header lines and any interim
    answers (100 Continue) before them - is read to 256 KiB in all on each
    of the four transports (api._HEAD_MAX): one exactly that long is read
    whole, and so is one sent in the same write as a body of the client's
    whole 1 MiB, which is not counted; one a byte longer - in header lines,
    or in interim answers each well within it - is refused with an
    HTTPException, the class http.client refuses too many header lines
    with. http.client's own refusal of a header line past 64 KiB stands
    beside it, though that line is longer than the whole head may be: each
    read asks for what http.client asks. A line past 64 KiB is refused as
    past 256 KiB when the 64 KiB and a byte that http.client reads of it
    take the head past 256 KiB: the count comes first, as the line is read.
    Through the real client and http.client, against the TLS mock."""
    import http.client

    budget = _API._HEAD_MAX
    assert budget == 256 * 1024, budget
    srv, url, tmp = _start_mock()
    try:
        client = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        hdrs = zc.idaas_headers("GET", "/head", b"")
        calls = {
            "_hf_request": lambda p: zc._hf_request("GET", p),
            "_get_json": lambda p: zc._get_json(url + p, hdrs),
            "_post_raw_json": lambda p: zc._post_raw_json(url + p, b"{}", hdrs),
            "_request": lambda p: client._request("GET", p),
        }
        for name, call in calls.items():
            for kind in ("lines", "interim", "large"):
                got = call(f"/head/{kind}/{budget}")
                size = zc._ANSWER_MAX if kind == "large" else 200
                assert got == json.loads(_sized_answer(size)), (name, kind)
            for kind in ("lines", "interim"):
                err = _refused(call, f"/head/{kind}/{budget + 1}")
                assert type(err) is http.client.HTTPException, (name, kind, err)
                assert str(err) == (f"got more than {budget} bytes when reading "
                                    "status and header lines"), (name, kind, err)
            err = _refused(call, "/head/longline/300000")
            assert type(err) is http.client.LineTooLong, (name, err)
            err = _refused(call, "/head/both/70000")
            assert type(err) is http.client.HTTPException, (name, err)
            assert str(err) == (f"got more than {budget} bytes when reading "
                                "status and header lines"), (name, err)
    finally:
        _EXPECTED_SIGS.clear()
        _stop_mock(srv, tmp)


def test_tsp_gateway_http_500():
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()
    try:
        c = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        try:
            c._request("POST", "/user-service/device/http500", body=b"{}")
            assert False, "expected ZeekrApiError for HTTP 500"
        except zc.ZeekrApiError as e:
            assert "500" in str(e), f"unexpected message: {e}"
        # The refused call was snc-signed like any other.
        assert _EXPECTED_SIGS and all(_EXPECTED_SIGS), f"signature failures: {_EXPECTED_SIGS}"
    finally:
        _stop_mock(srv, tmp)


def test_login_raises_on_empty_responses():
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()
    try:
        # ms-user-auth returns no accessToken for the failing identifier.
        c1 = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        try:
            c1._ms_user_auth_login("fail-identifier")
            assert False, "expected ZeekrAuthError when no accessToken is returned"
        except zc.ZeekrAuthError:
            pass

        # login_tsp / login_hf with an empty tspCode response.
        def _empty_tsp_factory(country: str = "AU", profile=None) -> zc.ZeekrIdaas:
            i = _ORIGINAL_IDAAS_CLASS(gateway=url, path="zeekr-cuc-idaas-sea",
                                      country=country, profile=profile)
            i.tsp_code = lambda token_value, client_id=None, hide=(): {}
            return i

        zc.ZeekrIdaas = _empty_tsp_factory
        try:
            c2 = zc.ZeekrClient("user@example.com", "pw", gateway=url)
            try:
                c2.login_tsp("tv")
                assert False, "expected ZeekrAuthError when tspCode is empty"
            except zc.ZeekrAuthError:
                pass
            try:
                c2.login_hf("tv")
                assert False, "expected ZeekrAuthError when tspCode(client2) is empty"
            except zc.ZeekrAuthError:
                pass
        finally:
            zc.ZeekrIdaas = _ORIGINAL_IDAAS_CLASS

        # HF exchange returns no accessToken for the empty authCode.
        def _hf_empty_factory(country: str = "AU", profile=None) -> zc.ZeekrIdaas:
            i = _ORIGINAL_IDAAS_CLASS(gateway=url, path="zeekr-cuc-idaas-sea",
                                      country=country, profile=profile)
            i.tsp_code = lambda token_value, client_id=None, hide=(): {"code": "empty"}
            return i

        zc.ZeekrIdaas = _hf_empty_factory
        try:
            c3 = zc.ZeekrClient("user@example.com", "pw", gateway=url)
            try:
                c3.login_hf("tv")
                assert False, "expected ZeekrAuthError when the HF exchange is empty"
            except zc.ZeekrAuthError:
                pass
        finally:
            zc.ZeekrIdaas = _ORIGINAL_IDAAS_CLASS
        assert all(_EXPECTED_SIGS), f"signature failures: {_EXPECTED_SIGS}"
    finally:
        _stop_mock(srv, tmp)


def test_list_vehicles_data_shapes():
    _EXPECTED_SIGS.clear()
    srv, url, tmp = _start_mock()
    try:
        c = zc.ZeekrClient("user@example.com", "pw", gateway=url)
        c.hf_token = "mock-hf"

        c.vehicle_model = "BARE"   # data is a bare list
        bare = c.list_vehicles("mock-uid")
        assert bare and bare[0]["vin"] == FAKE_VIN, f"bare: {bare}"

        c.vehicle_model = "DICT"   # data is a single vehicle record
        one = c.list_vehicles("mock-uid")
        assert one and one[0]["vin"] == FAKE_VIN, f"dict: {one}"

        c.vehicle_model = "EMPTY"  # data has no vehicle shape at all
        assert c.list_vehicles("mock-uid") == []
        assert all(_EXPECTED_SIGS), f"signature failures: {_EXPECTED_SIGS}"
    finally:
        _stop_mock(srv, tmp)


def test_vehicle_record_helpers_tail_branches():
    assert zc.vehicle_vin({"foo": 1}) is None
    assert zc.vehicle_vin({"vin": ""}) is None
    assert zc.vehicle_nickname({}) == ""
    assert zc.vehicle_nickname({"nickname": 0}) == ""
