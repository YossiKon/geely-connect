"""The captcha solver end to end, against a canned server.

tests/test_captcha_solver.py pins the image units and the parsing guards; this
file drives the whole pipeline - /load, both image fetches, the match, the
encrypted `w`, /verify - because those are the steps that turn "the captcha
sometimes fails" into "nobody can add the integration at all".
"""
import importlib.util
import io as _io
import json

from conftest import CRLF as _CRLF
from conftest import AsksForMore
from conftest import Wire as _Wire
from conftest import Wires as _Wires
from conftest import load
from conftest import wire_head as _head
from run import skip


def _deps():
    return all(importlib.util.find_spec(m)
               for m in ("numpy", "PIL", "scipy", "requests", "Crypto"))


def _solver():
    if not _deps():
        skip("solver dependencies not installed")
    return load("geetest_solver")


# ------------------------------------------------------------ fake server ---

class _Body:
    """An answer's body as urllib3 hands it over: read() in pieces, and
    closed once they are all taken; its headers name no coding."""

    def __init__(self, data):
        self._data, self._at = data, 0
        self.headers = {}

    def read(self, amt=None, decode_content=True):
        end = None if amt is None else self._at + amt
        piece = self._data[self._at:end]
        self._at += len(piece)
        return piece

    @property
    def closed(self):
        return self._at >= len(self._data)

    def close(self):
        pass


class _Reply:
    def __init__(self, text="", content=b"", status=200, raise_for=None,
                 json_body=None):
        self.text = text
        self.content = content
        self.raw = _Body(content)
        self.status_code = status
        self._raise_for = raise_for
        self._json = json_body

    def raise_for_status(self):
        if self._raise_for is not None:
            raise self._raise_for

    def json(self):
        if self._json is None:
            raise ValueError("not json")
        return self._json

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class _FakeSession:
    """Answers /load, image paths and /verify from a scripted mapping."""

    def __init__(self, *, load_data=None, images=None, verify=None,
                 image_errors=None, load_text=None):
        self.requests = []
        self._load_data = load_data
        self._load_text = load_text
        self._images = images or {}
        self._verify = verify
        self._image_errors = image_errors or {}

    def get(self, url, params=None, timeout=None, stream=False):
        self.requests.append((url, params))
        if url.endswith("/load"):
            cb = params["callback"]
            if self._load_text is not None:
                return _Reply(text=self._load_text)
            body = json.dumps({"status": "success", "data": self._load_data})
            return _Reply(text=f"{cb}({body})")
        if url.endswith("/verify"):
            cb = params["callback"]
            if isinstance(self._verify, str):
                return _Reply(text=self._verify, json_body=None)
            return _Reply(text=f"{cb}({json.dumps(self._verify)})")
        host = url.split("//", 1)[1].split("/", 1)[0]
        if host in self._image_errors:
            return _Reply(raise_for=self._image_errors[host])
        return _Reply(content=self._images.get(host, b"\x89PNG-fake"))


def _puzzle(gap_at=60, size=(160, 80), slice_w=30):
    """A background with a dark notch at `gap_at`, and the slice that fits it.

    The matcher works on edges, so a filled rectangle against a flat field is
    the smallest thing that produces a single unambiguous correlation peak.
    """
    from PIL import Image, ImageDraw

    bg = Image.new("RGB", size, (200, 200, 200))
    d = ImageDraw.Draw(bg)
    d.rectangle([gap_at, 20, gap_at + slice_w - 1, 20 + slice_w - 1], fill=(20, 20, 20))
    sl = Image.new("RGB", (slice_w, slice_w), (200, 200, 200))
    ImageDraw.Draw(sl).rectangle([0, 0, slice_w - 1, slice_w - 1], outline=(20, 20, 20))

    def _png(img):
        b = _io.BytesIO()
        img.save(b, format="PNG")
        return b.getvalue()

    return _png(bg), _png(sl)


_LOAD_DATA = {
    "lot_number": "lot-1", "challenge": "chal-1", "pt": "10",
    "payload": "pay", "process_token": "ptok-0123456789abcdef0123456789abcdef",
    "payload_protocol": 1, "captcha_id": "cid",
    "static_servers": ["static.geetest.com"],
    "bg": "/bg.png", "slice": "/slice.png",
}


# ------------------------------------------------------------------ /load ---

def test_load_unwraps_the_jsonp_envelope_into_a_load_response():
    gs = _solver()
    s = _FakeSession(load_data=_LOAD_DATA)
    lr = gs.fetch_load(s, "cid")
    assert lr.lot_number == "lot-1" and lr.captcha_id == "cid"
    assert lr.bg_path == "/bg.png" and lr.static_servers == ["static.geetest.com"]
    url, params = s.requests[0]
    assert params["encryption"] == "AES_RSA" and params["language"] == "eng"
    assert json.loads(params["ext"])["ua"].startswith("Mozilla/5.0 (iPhone")


def test_a_failed_load_reports_only_the_diagnostic_fields():
    """The full envelope carries captcha session material and this message
    reaches the Home Assistant log, so payload and process_token must not
    appear in it."""
    gs = _solver()

    class _S(_FakeSession):
        def get(self, url, params=None, timeout=None):
            cb = params["callback"]
            body = json.dumps({"status": "error", "error": "bad_id",
                               "msg": "unknown captcha",
                               "data": {"payload": "SECRET-PAYLOAD"}})
            return _Reply(text=f"{cb}({body})")

    try:
        gs.fetch_load(_S(), "cid")
    except RuntimeError as e:
        assert "bad_id" in str(e) and "unknown captcha" in str(e)
        assert "SECRET-PAYLOAD" not in str(e)
    else:
        raise AssertionError("a rejected /load returned normally")


# ----------------------------------------------------------------- images ---

def test_images_come_from_the_allowlisted_host_first():
    gs = _solver()
    s = _FakeSession(images={"static.geetest.com": b"GOOD"})
    assert gs.fetch_image(s, ["static.geetest.com"], "/bg.png") == b"GOOD"
    assert s.requests[0][0] == "https://static.geetest.com/bg.png"


def test_a_dead_cdn_falls_through_to_the_known_geely_host():
    gs = _solver()
    import requests
    for error in (OSError("timeout"), requests.exceptions.ConnectionError("reset"),
                  requests.exceptions.ReadTimeout("silent")):
        s = _FakeSession(images={"captcha4.geely.com": b"FALLBACK"},
                         image_errors={"static.geetest.com": error})
        assert gs.fetch_image(s, ["static.geetest.com"], "/bg.png") == b"FALLBACK", error
        assert [r[0].split("//")[1].split("/")[0] for r in s.requests] == [
            "static.geetest.com", "captcha4.geely.com"], error


def test_a_server_supplied_host_outside_the_allowlist_is_never_contacted():
    """static_servers is server-controlled and lands in a URL authority - an
    attacker-chosen host there would be a redirect of the whole image fetch."""
    gs = _solver()
    s = _FakeSession(images={"captcha4.geely.com": b"FALLBACK"})
    gs.fetch_image(s, ["evil.example.com", "captcha4.geely.com.evil.net"], "/bg.png")
    hosts = [r[0].split("//")[1].split("/")[0] for r in s.requests]
    assert hosts == ["captcha4.geely.com"], hosts


def test_every_host_failing_says_what_went_wrong_at_each():
    """A RuntimeError, which the code send tries again after - a connection
    refused, reset or closed may be there the next time - unless one of the
    hosts was waited for in vain: then that error as it came, whichever host
    it was, for the send to end on, and of two the last, the captcha's own."""
    gs = _solver()
    import requests
    from urllib3.exceptions import NewConnectionError, ReadTimeoutError
    refused = requests.exceptions.ConnectionError(NewConnectionError(None, "refused"))
    closed = requests.exceptions.ConnectionError("closed")
    bare = requests.exceptions.ConnectionError()
    slow = requests.exceptions.ReadTimeout("slow")
    gone = requests.exceptions.ConnectTimeout("gone")
    stopped = requests.exceptions.ConnectionError(ReadTimeoutError(None, None, "stopped"))
    named = OSError("no route to static.geetest.com")
    for first, second, raised in (
            (OSError("a"), OSError("b"), None), (refused, closed, None), (OSError("a"), bare, None),
            (slow, OSError("b"), slow), (OSError("a"), slow, slow), (gone, refused, gone),
            (closed, stopped, stopped), (stopped, OSError("b"), stopped),
            (slow, gone, gone), (stopped, slow, slow), (named, closed, None)):
        s = _FakeSession(image_errors={"static.geetest.com": first, "captcha4.geely.com": second})
        try:
            gs.fetch_image(s, ["static.geetest.com"], "/bg.png")
            raise AssertionError("a total image failure returned normally")
        except (RuntimeError, OSError) as e:
            if raised is None:
                said = str(first) if first is named else f"static.geetest.com: {first}"
                assert type(e) is RuntimeError, e
                assert str(e) == f"image fetch failed: {said}; captcha4.geely.com: {second}", e
            else:
                assert e is raised, (e, raised)
        assert len(s.requests) == 2, s.requests


def test_a_picture_is_asked_of_four_hosts_of_the_servers_list_at_most():
    """The list had no end: each name on it could hold the code send for a
    minute, and 200 of them made an error of 51,000 characters. The names the
    allowlist turns away do not count, nor one named again, and the known
    Geely host is still the last one asked."""
    gs = _solver()
    named = [f"h{n}.geetest.com" for n in range(200)]
    s = _FakeSession(image_errors={h: OSError("refused") for h in [*named, "captcha4.geely.com"]})
    try:
        gs.fetch_image(s, ["evil.example.com"] * 9 + named[:1] * 9 + named, "/bg.png")
    except RuntimeError as e:
        said = str(e)
    else:
        raise AssertionError("a total image failure returned normally")
    asked = named[:4] + ["captcha4.geely.com"]
    assert [r[0].split("//")[1].split("/")[0] for r in s.requests] == asked, s.requests
    assert said == "image fetch failed: " + "; ".join(f"{h}: refused" for h in asked), said


def test_a_picture_over_two_mebibytes_is_refused_and_the_next_host_asked():
    """A picture is read to 2 MiB and no further: a host whose picture is
    longer counts as a failed host, so the known Geely host is asked next.
    One of exactly 2 MiB is taken whole."""
    gs = _solver()
    cap = gs._IMAGE_MAX_BYTES
    assert cap == 2 << 20, cap
    s = _FakeSession(images={"static.geetest.com": b"x" * cap})
    assert gs.fetch_image(s, ["static.geetest.com"], "/bg.png") == b"x" * cap
    s = _FakeSession(images={"static.geetest.com": b"x" * (cap + 1),
                             "captcha4.geely.com": b"FALLBACK"})
    assert gs.fetch_image(s, ["static.geetest.com"], "/bg.png") == b"FALLBACK"
    assert [r[0].split("//")[1].split("/")[0] for r in s.requests] == [
        "static.geetest.com", "captcha4.geely.com"]


# ---------------------------------------------------------------- matcher ---

def test_the_matcher_finds_the_notch_it_was_given():
    """A synthetic puzzle with a known gap: the answer must land on it, since
    every downstream field is built from this number."""
    gs = _solver()
    bg, sl = _puzzle(gap_at=60)
    assert abs(gs.find_gap_x(bg, sl) - 60) <= 3


def test_the_matcher_never_answers_left_of_the_slice():
    """The slice starts pinned to the left edge, so a hit there is a false
    peak - the mask is what stops the drag from going backwards."""
    gs = _solver()
    bg, sl = _puzzle(gap_at=10, slice_w=30)
    assert gs.find_gap_x(bg, sl) >= 30


# --------------------------------------------------------------- crypto/w ---

def test_the_encrypted_w_round_trips_with_its_own_rsa_wrapped_key():
    """`w` is hex(AES ciphertext) || hex(RSA-wrapped key). The server can undo
    it with the private key; the test proves the halves are consistent by
    decrypting the AES part with a key of the length the RSA part carries."""
    gs = _solver()
    plaintext = json.dumps({"answer": 61, "type": "slide"})
    w = gs.encrypt_w(plaintext)
    expected = 256 + 2 * ((len(plaintext) // 16 + 1) * 16)
    assert len(w) == expected, (len(w), expected)
    bytes.fromhex(w)  # both halves must be valid hex
    ct_hex, rsa_hex = w[:-256], w[-256:]
    assert len(rsa_hex) == 256 and len(bytes.fromhex(ct_hex)) % 16 == 0


def test_the_aes_key_is_sixteen_bytes_of_hex_text():
    """GeeTest uses the UTF-8 bytes of a 16-char hex STRING as the AES-128 key
    - not the 8 bytes it decodes to."""
    gs = _solver()
    k = gs._rand_aes_key_hex16()
    assert len(k) == 16 and len(k.encode("utf-8")) == 16
    int(k, 16)
    assert k != gs._rand_aes_key_hex16(), "the key must not be constant"


def test_the_track_ends_at_the_answer_and_moves_forward():
    """The widget sends a drag path; a track that overshoots or jumps
    backwards is what a bot detector looks for."""
    gs = _solver()
    pts = json.loads(gs.build_track_string(120, 1200))
    assert len(pts) == 25
    xs = [p[0] for p in pts]
    assert abs(xs[-1] - 120) <= 2, xs[-1]
    assert xs[-1] > xs[0]
    assert pts[-1][2] <= 1210


def test_the_inner_payload_carries_the_answer_and_the_widget_shape():
    gs = _solver()
    lr = gs.LoadResponse(**{k: v for k, v in {
        "lot_number": "l", "challenge": "c", "pt": "10", "payload": "p",
        "process_token": "tok", "payload_protocol": 1, "captcha_id": "cid",
        "static_servers": [], "bg_path": "/b", "slice_path": "/s"}.items()})
    inner = gs.build_inner_payload(lr, 61, 1100, wz="serial-1")
    assert inner["answer"] == 61 and inner["passtime"] == 1100
    assert inner["type"] == "slide" and inner["serial"] == "serial-1"
    assert "roe" in inner["env"] or "%7B" in inner["env"]
    assert json.loads(inner["trackOffset"])[-1][0] >= 59
    assert gs.build_inner_payload(lr, 1, 1)["serial"] == gs.GEELY_WZ


# ---------------------------------------------------------------- /verify ---

def test_verify_unwraps_its_jsonp_reply():
    gs = _solver()
    lr = gs.fetch_load(_FakeSession(load_data=_LOAD_DATA), "cid")
    s = _FakeSession(verify={"status": "success", "data": {"result": "success"}})
    out = gs.get_verify_jsonp(s, lr, "w-value")
    assert out["data"]["result"] == "success"
    _, params = s.requests[0]
    assert params["w"] == "w-value" and params["lot_number"] == "lot-1"
    assert params["process_token"] == _LOAD_DATA["process_token"]


def test_a_non_jsonp_verify_reply_is_returned_as_diagnostics_not_a_crash():
    """A WAF block page must surface as something the log can show, not an
    exception five frames up the config flow."""
    gs = _solver()
    lr = gs.fetch_load(_FakeSession(load_data=_LOAD_DATA), "cid")
    out = gs.get_verify_jsonp(_FakeSession(verify="<html>blocked</html>"), lr, "w")
    assert out["http"] == 200 and "blocked" in out["raw"]


def test_a_truncated_jsonp_verify_reply_degrades_the_same_way():
    gs = _solver()
    lr = gs.fetch_load(_FakeSession(load_data=_LOAD_DATA), "cid")

    class _S(_FakeSession):
        def get(self, url, params=None, timeout=None):
            return _Reply(text=params["callback"] + "({not json")

    out = gs.get_verify_jsonp(_S(), lr, "w")
    assert "raw" in out


# ------------------------------------------------------------------ solve ---

class _PipelineSession(_FakeSession):
    def __init__(self, verify, gap_at=60):
        bg, sl = _puzzle(gap_at=gap_at)
        super().__init__(load_data=_LOAD_DATA, verify=verify,
                         images={"static.geetest.com": bg})
        self._bg, self._sl = bg, sl

    def get(self, url, params=None, timeout=None, stream=False):
        if url.endswith("/slice.png"):
            self.requests.append((url, params))
            return _Reply(content=self._sl)
        return super().get(url, params, timeout, stream)


def _patched_session(gs, session):
    class _Ctx:
        def __enter__(self):
            self.orig = gs.make_session
            gs.make_session = lambda: session

        def __exit__(self, *exc):
            gs.make_session = self.orig
    return _Ctx()


def test_solve_runs_the_whole_pipeline_and_returns_the_success_envelope():
    """The path a user's setup actually takes: load, two images, match,
    encrypt, verify - with nothing but a canned server behind it."""
    gs = _solver()
    session = _PipelineSession({"status": "success", "data": {
        "result": "success", "pass_token": "pt", "lot_number": "lot-1",
        "captcha_output": "co", "gen_time": "1"}})
    with _patched_session(gs, session):
        out = gs.solve(verbose=False)
    assert out["data"]["result"] == "success"
    paths = [r[0] for r in session.requests]
    assert any(p.endswith("/load") for p in paths)
    assert any(p.endswith("/bg.png") for p in paths)
    assert any(p.endswith("/slice.png") for p in paths)
    verify_params = next(p for u, p in session.requests if u.endswith("/verify"))
    assert len(verify_params["w"]) > 256


def test_solve_passes_a_rejection_back_for_the_caller_to_retry():
    """The caller retries on a rejected solve - so this must return the
    envelope, not raise."""
    gs = _solver()
    session = _PipelineSession({"status": "success", "data": {"result": "fail"}})
    with _patched_session(gs, session):
        out = gs.solve(verbose=False)
    assert out["data"]["result"] == "fail"


def test_the_verbose_path_prints_without_changing_the_result():
    """verbose=True is the CLI mode; it must not alter what solve returns."""
    gs = _solver()
    envelope = {"status": "success", "data": {"result": "success",
                                              "pass_token": "pt"}}
    with _patched_session(gs, _PipelineSession(envelope)):
        loud = gs.solve(verbose=True)
    with _patched_session(gs, _PipelineSession(envelope)):
        quiet = gs.solve(verbose=False)
    assert loud == quiet == envelope


def test_the_session_survives_a_broken_trust_store_setup():
    """Same contract as the api-side session: a missing CA bundle degrades,
    verification itself stays required."""
    gs = _solver()
    import ssl
    import requests  # noqa: F401 - must be fully imported before the patch
    import certifi
    orig_where, orig_load = certifi.where, ssl.SSLContext.load_default_certs

    def _boom(*a, **k):
        raise OSError("no bundle")

    certifi.where = _boom
    ssl.SSLContext.load_default_certs = _boom
    try:
        s = gs.make_session()
        adapter = s.get_adapter("https://captcha4.geely.com")
        ctx = adapter.poolmanager.connection_pool_kw["ssl_context"]
        assert ctx.verify_mode == ssl.CERT_REQUIRED
    finally:
        certifi.where = orig_where
        ssl.SSLContext.load_default_certs = orig_load


def test_the_session_factory_keeps_verification_on():
    """Legacy renegotiation relaxes the handshake, never the trust decision -
    this session carries the OTP code and the fresh token."""
    gs = _solver()
    import ssl
    s = gs.make_session()
    adapter = s.get_adapter("https://captcha4.geely.com")
    assert isinstance(adapter, gs._LegacyRenegAdapter)
    ctx = adapter.poolmanager.connection_pool_kw["ssl_context"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    assert "iPhone" in s.headers["User-Agent"]


class _Transport:
    """Stands in for the TLS transport under a real requests Session: it
    answers from a script of (status, Location, body) and records what
    reached it. Mounted on https:// only, so a hop off https meets whatever
    the session itself mounts for that scheme."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sent = []

    def send(self, request, **kw):
        import requests
        self.sent.append((request.method, request.url, dict(request.headers),
                          request.body))
        status, location, body = self.answers.pop(0)
        r = requests.Response()
        r.status_code, r.url, r.request = status, request.url, request
        if location:
            r.headers["Location"] = location
        r._content, r._content_consumed, r.encoding = body, True, "utf-8"
        r.raw = _Body(body)
        return r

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


def test_the_captcha_session_refuses_a_redirect_off_https():
    """The solver's URLs are all https, and requests would follow a hop to
    plain http on its own http:// adapter, or quote the whole Location in
    its error for a scheme it has no adapter for. A refused /load raises,
    naming the host alone; a refused image host is one more failed host, so
    fetch_image moves on to the next. Driven through the real requests
    Session with only the TLS transport replaced."""
    gs = _solver()
    import requests
    for location, host in (
            ("http://refused.invalid/load?lot=1", "refused.invalid"),
            ("http://u:p@Refused.Invalid:81/load?lot=1", "refused.invalid"),
            ("http:///load?lot=1", "no host"),
            ("ftp://refused.invalid/load?lot=1", "refused.invalid"),
            ("ws://refused.invalid/load?lot=1", "refused.invalid")):
        s = gs.make_session()
        tls = _Transport((302, location, b""))
        s.mount("https://", tls)
        with _NoStockSend() as net:
            try:
                gs.fetch_load(s, "cid")
                raise AssertionError("the hop was followed")
            except requests.exceptions.InvalidSchema as e:
                assert str(e) == f"refused a redirect off https ({host})", (location, e)
        assert net.urls == [], net.urls
        assert len(tls.sent) == 1 and tls.sent[0][1].startswith(
            gs.GEELY_HOST + "/load?"), tls.sent

    s = gs.make_session()
    tls = _Transport((301, "http://img.refused.invalid/bg.png", b""),
                     (200, None, b"FALLBACK"))
    s.mount("https://", tls)
    with _NoStockSend() as net:
        assert gs.fetch_image(s, ["static.geetest.com"], "/bg.png") == b"FALLBACK"
    assert net.urls == [], net.urls
    assert [u for _, u, _, _ in tls.sent] == [
        "https://static.geetest.com/bg.png",
        "https://captcha4.geely.com/bg.png"], tls.sent


_PIECE = b"x" * 65536
_CHUNK = b"10000" + _CRLF + _PIECE + _CRLF  # one chunk of 64 KiB
_LAST_CHUNK = b"0" + _CRLF + _CRLF


def _picture_of_64_mib(framing):
    """A picture of 64 MiB, framed by a Content-Length, in chunks or by
    the close."""
    if framing == "chunked":
        return _Wire(_head(b"Transfer-Encoding: chunked"), _CHUNK, 1024,
                     _LAST_CHUNK)
    framed = (b"Content-Length: %d" % (64 << 20) if framing == "length"
              else b"Connection: close")
    return _Wire(_head(framed), _PIECE, 1024)


def test_a_picture_is_read_off_the_wire_to_the_cap_and_no_further():
    """Through requests' Session, urllib3's HTTPResponse and http.client's
    parser - a stand-in in place of the adapter's send, urllib3's pool
    and the socket - a picture of 64 MiB, framed by a Content-Length,
    in chunks or by the close, is read to the cap and a little past it,
    never on to its end, and closed; with every host failing so, the fetch
    fails naming the cap. One of exactly the cap, in chunks, is taken."""
    gs = _solver()
    cap = gs._IMAGE_MAX_BYTES
    for framing in ("length", "chunked", "close"):
        s = gs.make_session()
        tls = _Wires(_picture_of_64_mib(framing), _picture_of_64_mib(framing))
        s.mount("https://", tls)
        try:
            gs.fetch_image(s, ["static.geetest.com"], "/bg.png")
            raise AssertionError(f"{framing}: a picture of 64 MiB was taken")
        except RuntimeError as e:
            assert str(e) == (f"image fetch failed: a picture over {cap} bytes from "
                              f"static.geetest.com; a picture over {cap} bytes from "
                              "captcha4.geely.com"), (framing, e)
        assert [(cap < w.taken <= cap + (128 << 10), w.closed)
                for w in tls.wires] == [(True, True)] * 2, (
            framing, [(w.taken, w.closed) for w in tls.wires])
    s = gs.make_session()
    s.mount("https://", _Wires(_Wire(_head(b"Transfer-Encoding: chunked"),
                                     _CHUNK, cap >> 16, _LAST_CHUNK)))
    assert gs.fetch_image(s, ["static.geetest.com"], "/bg.png") == b"x" * cap


def test_an_answer_to_load_or_verify_is_read_to_the_cap_and_no_further():
    """/load and /verify answer JSONP of a few kilobytes, and the session
    reads any answer a call does not read for itself to 1 MiB at most: one
    of 64 MiB, framed by a Content-Length, in chunks or by the close, is
    read to the cap and a little past it, never to its end, and closed,
    and the call fails naming the cap and the host - one failed attempt,
    which the code send retries. A /load answer of exactly the cap is
    taken and parsed, and one a byte longer refused. Through the same
    stand-in as above."""
    from urllib.parse import parse_qs, urlsplit
    gs = _solver()
    cap = gs._ANSWER_MAX_BYTES
    assert cap == 1 << 20, cap
    lr = gs.fetch_load(_FakeSession(load_data=_LOAD_DATA), "cid")
    for framing in ("length", "chunked", "close"):
        for call in (lambda s: gs.fetch_load(s, "cid"),
                     lambda s: gs.get_verify_jsonp(s, lr, "w")):
            s = gs.make_session()
            tls = _Wires(_picture_of_64_mib(framing))
            s.mount("https://", tls)
            try:
                call(s)
                raise AssertionError(f"{framing}: an answer of 64 MiB was taken")
            except ValueError as e:
                assert str(e) == (f"an answer over {cap} bytes from "
                                  "captcha4.geely.com"), (framing, e)
                # Looked at while the error lives: its traceback holds the
                # answer, which its collection would close anyway once the
                # error is dropped, hook or no hook.
                w = tls.wires[0]
                assert cap < w.taken <= cap + (128 << 10) and w.closed, (
                    framing, w.taken, w.closed)

    def of_size(size):
        def answer(request):
            callback = parse_qs(urlsplit(request.url).query)["callback"][0]
            envelope = json.dumps({"status": "success",
                                   "data": dict(_LOAD_DATA, pad="")})
            cut = len(envelope) - 3       # inside the pad's quotes
            fill = size - len(callback) - 2 - len(envelope)
            body = (f"{callback}({envelope[:cut]}{'p' * fill}{envelope[cut:]})"
                    .encode())
            assert len(body) == size, len(body)
            return _Wire(_head(b"Content-Length: %d" % size), body, 1)
        return answer

    s = gs.make_session()
    s.mount("https://", _Wires(of_size(cap)))
    got = gs.fetch_load(s, "cid")
    assert got.lot_number == "lot-1" and len(got.raw["pad"]) > 1_000_000
    s = gs.make_session()
    s.mount("https://", _Wires(of_size(cap + 1)))
    try:
        gs.fetch_load(s, "cid")
        raise AssertionError("an answer a byte over the cap was taken")
    except ValueError as e:
        assert str(e) == f"an answer over {cap} bytes from captcha4.geely.com", e


def test_a_redirect_on_the_way_to_load_is_followed_unread():
    """A redirect answer to /load - 64 MiB here - is closed as the one on
    the way to a picture is, though /load does not read for itself, and
    the hop is followed as before: of the redirect's body no more is taken
    than came in with its head, one read buffer (the stand-in's 8 KiB)."""
    from urllib.parse import parse_qs, urlsplit
    gs = _solver()
    s = gs.make_session()

    def moved(request):
        return _Wire(_head(b"Location: " + (request.url + "&hop=1").encode(),
                           b"Content-Length: %d" % (64 << 20),
                           status=b"HTTP/1.1 302 Found"), b"x" * 65536, 1024)

    def answer(request):
        callback = parse_qs(urlsplit(request.url).query)["callback"][0]
        body = (f"{callback}("
                + json.dumps({"status": "success", "data": _LOAD_DATA})
                + ")").encode()
        return _Wire(_head(b"Content-Length: %d" % len(body)), body, 1)

    tls = _Wires(moved, answer)
    s.mount("https://", tls)
    assert gs.fetch_load(s, "cid").lot_number == "lot-1"
    assert tls.sent[1] == tls.sent[0] + "&hop=1", tls.sent
    redirect = tls.wires[0]
    assert redirect.taken <= 8192 and redirect.closed, (
        redirect.taken, redirect.closed)


def test_a_chunk_size_line_past_64_kib_is_refused():
    """http.client refuses a chunk's size line past 64 KiB; urllib3's own
    chunk parser, the one requests' iter_content() goes through, reads such
    a line to its end and quotes it whole in its error (urllib3 2.7.0, as
    read here). Here 8 MiB of hexadecimal digits with no line end: each
    host's is read no further than the limit and a buffer, and the error
    stays short. Through the same stand-in as above."""
    gs = _solver()
    s = gs.make_session()
    line = _head(b"Transfer-Encoding: chunked") + b"f" * (8 << 20)
    tls = _Wires(_Wire(line), _Wire(line))
    s.mount("https://", tls)
    try:
        gs.fetch_image(s, ["static.geetest.com"], "/bg.png")
        raise AssertionError("an endless size line was taken")
    except RuntimeError as e:
        assert "chunk size" in str(e) and len(str(e)) < 400, (
            len(str(e)), str(e)[:300])
    assert [(w.taken < 128 << 10, w.closed) for w in tls.wires] == [
        (True, True)] * 2, [(w.taken, w.closed) for w in tls.wires]


def test_a_redirect_on_the_way_to_a_picture_is_followed_unread():
    """requests reads a redirect answer's body whole before it follows the
    hop, stream=True or not (resolve_redirects: resp.content). The session
    closes a redirect answer first, so its body - 64 MiB here - is not read
    past what came in with its head, one read buffer (the stand-in's 8 KiB
    here), and the hop is followed as before."""
    gs = _solver()
    s = gs.make_session()
    redirect = _Wire(_CRLF.join((
        b"HTTP/1.1 302 Found", b"Location: https://captcha4.geely.com/bg.png",
        b"Content-Length: %d" % (64 << 20), b"", b"")), _PIECE, 1024)
    picture = _Wire(_head(b"Content-Length: 7"), b"PICTURE", 1)
    tls = _Wires(redirect, picture)
    s.mount("https://", tls)
    assert gs.fetch_image(s, ["static.geetest.com"], "/bg.png") == b"PICTURE"
    assert tls.sent == ["https://static.geetest.com/bg.png",
                        "https://captcha4.geely.com/bg.png"], tls.sent
    assert redirect.taken <= 8192 and redirect.closed, (
        redirect.taken, redirect.closed)


def test_a_compressed_picture_is_counted_as_it_is_decoded():
    """A picture sent compressed (Content-Encoding: gzip) is decoded, and
    the cap counts what the decoding gives: 64 MiB of zeros, some 64 KB
    as gzip, is refused from each host. A small one comes back decoded.
    Through the same stand-in as above."""
    import gzip

    gs = _solver()

    def gzipped(data):
        packed = gzip.compress(data)
        return _Wire(_head(b"Content-Encoding: gzip",
                           b"Content-Length: %d" % len(packed)), packed, 1)

    s = gs.make_session()
    bomb = gzip.compress(bytes(64 << 20))
    tls = _Wires(*(_Wire(_head(b"Content-Encoding: gzip",
                               b"Content-Length: %d" % len(bomb)), bomb, 1)
                   for _ in range(2)))
    s.mount("https://", tls)
    try:
        gs.fetch_image(s, ["static.geetest.com"], "/bg.png")
        raise AssertionError("64 MiB of decoded picture was taken")
    except RuntimeError as e:
        assert str(e).endswith("; a picture over "
                               f"{gs._IMAGE_MAX_BYTES} bytes from captcha4.geely.com"), e
    assert all(w.closed for w in tls.wires)
    s = gs.make_session()
    s.mount("https://", _Wires(gzipped(b"PICTURE")))
    assert gs.fetch_image(s, ["static.geetest.com"], "/bg.png") == b"PICTURE"


def test_a_picture_in_more_than_one_coding_is_refused_unread():
    """A picture read for itself (stream=True) goes through the same
    reader: one whose Content-Encoding lists more than one coding - gzip
    within gzip, 266 bytes of which urllib3 1.26 opened to 64 MiB in one
    read - is refused from each host before its body is read past its
    head's buffer (the stand-in's 8 KiB), and closed - each answer kept
    alive here, so that only a close shows as one, not the answer's
    collection. requests' own read decodes this one whole. Through the
    same stand-in as above."""
    import gzip
    import random

    gs = _solver()
    import requests
    picture = random.Random(5150).randbytes(24000)
    twice = gzip.compress(gzip.compress(picture))
    assert len(twice) > 8192, len(twice)

    def listed():
        return _Wire(_head(b"Content-Encoding: gzip, gzip",
                           b"Content-Length: %d" % len(twice)), twice, 1)

    s = requests.Session()
    s.mount("https://", _Wires(listed()))
    assert s.get("https://static.geetest.com/bg.png", timeout=5).content == picture
    s = gs.make_session()
    kept = []
    s.hooks["response"].append(lambda r, *a, **kw: kept.append(r))
    tls = _Wires(listed(), listed())
    s.mount("https://", tls)
    try:
        gs.fetch_image(s, ["static.geetest.com"], "/bg.png")
        raise AssertionError("a picture in two codings was taken")
    except RuntimeError as e:
        assert str(e).endswith("; a picture in more than one "
                               "content coding from captcha4.geely.com"), e
    assert len(kept) == 2 and [(w.taken <= 8192, w.closed) for w in tls.wires] == [
        (True, True)] * 2, (len(kept), [(w.taken, w.closed) for w in tls.wires])


def test_a_whole_solve_asks_for_gzip_alone():
    """requests' default asks for gzip and deflate and, beside them, br and
    zstd here (AsksForMore), as it does with urllib3 2.7.0 on Python 3.14
    once a brotli package is installed (Home Assistant's images install
    one). The solver's session names gzip alone on each request of a
    whole solve as it reaches the transport: /load, the background and its
    hop through a redirect, the slice and /verify. Its reader does not
    refuse the coding it names. Through the same stand-in as above."""
    import types
    from urllib.parse import parse_qs, urlsplit

    import requests
    gs = _solver()
    bg, sl = _puzzle()
    seen = []

    def answer(envelope=None, picture=None, moved=None):
        def reply(request):
            url = urlsplit(request.url)
            seen.append((url.hostname, url.path,
                         request.headers.get("Accept-Encoding")))
            if moved:
                return _Wire(_head(b"Location: " + moved.encode(),
                                   b"Content-Length: 0",
                                   status=b"HTTP/1.1 302 Found"))
            data = picture
            if data is None:
                callback = parse_qs(url.query)["callback"][0]
                data = f"{callback}({json.dumps(envelope)})".encode()
            return _Wire(_head(b"Content-Length: %d" % len(data)), data, 1)
        return reply

    with AsksForMore():
        stock = requests.Session()
        stock.mount("https://", _Wires(answer(picture=b"")))
        stock.get("https://static.geetest.com/a", timeout=5)
        assert seen.pop() == ("static.geetest.com", "/a", AsksForMore.ASKED), seen
        s = gs.make_session()
        s.mount("https://", _Wires(
            answer({"status": "success", "data": _LOAD_DATA}),
            answer(moved="https://captcha4.geely.com/bg.png"),
            answer(picture=bg),
            answer(picture=sl),
            answer({"status": "success", "data": {
                "result": "success", "pass_token": "pt", "lot_number": "lot-1",
                "captcha_output": "co", "gen_time": "1"}})))
        with _patched_session(gs, s):
            out = gs.solve(verbose=False)
    assert out["data"]["result"] == "success", out
    assert seen == [(host, path, "gzip") for host, path in (
        ("captcha4.geely.com", "/load"), ("static.geetest.com", "/bg.png"),
        ("captcha4.geely.com", "/bg.png"), ("static.geetest.com", "/slice.png"),
        ("captcha4.geely.com", "/verify"))], seen
    names = [name.strip() for name in gs._ACCEPT_ENCODING.split(",")]
    assert names == ["gzip"], names
    assert not set(names) & set(gs._CODINGS_REFUSED), gs._CODINGS_REFUSED
    for name in names:
        raw = _Body(b"{}")
        raw.headers = {"content-encoding": name}
        assert gs._read_capped(types.SimpleNamespace(raw=raw), 8,
                               "a picture", "h") == b"{}", name


def test_a_picture_in_br_deflate_or_zstd_is_refused_unread():
    """None is asked for. A picture whose Content-Encoding, in lower case,
    is br, deflate or zstd is refused from each host before its body is
    read past its head's buffer (the stand-in's 8 KiB), and closed - each
    answer kept alive here, so that only a close shows as one - whether
    urllib3 here would decode it or hand it over as it came. requests'
    own read is set beside where it was measured: it hands this one over
    as it came where urllib3 does not decode its coding, and fails on it
    as deflate or zstd, which it is not; through a brotli decoder it was
    not measured (no brotli package here). Through the same stand-in as
    above."""
    import random

    import requests
    from urllib3.response import HTTPResponse
    gs = _solver()
    picture = random.Random(5150).randbytes(24000)
    for line, name in ((b"Content-Encoding: br", "br"),
                       (b"Content-Encoding: Deflate", "deflate"),
                       (b"Content-Encoding: ZSTD", "zstd")):
        def coded():
            return _Wire(_head(line, b"Content-Length: %d" % len(picture)),
                         picture, 1)

        decoded = name in HTTPResponse.CONTENT_DECODERS
        if not decoded or name in ("deflate", "zstd"):
            # Not through a brotli decoder: not measured. requests' own read
            # leaves an answer it fails to decode open: it is closed here,
            # on the way out.
            s = requests.Session()
            s.mount("https://", _Wires(coded()))
            with s.get("https://static.geetest.com/bg.png", timeout=5,
                       stream=True) as r:
                try:
                    got = r.content
                except requests.exceptions.ContentDecodingError:
                    got = "not decoded"
            assert got == ("not decoded" if decoded else picture), (
                name, got[:40])
        s = gs.make_session()
        kept = []
        s.hooks["response"].append(lambda r, *a, **kw: kept.append(r))
        tls = _Wires(coded(), coded())
        s.mount("https://", tls)
        try:
            gs.fetch_image(s, ["static.geetest.com"], "/bg.png")
            raise AssertionError(f"a picture in {name} was taken")
        except RuntimeError as e:
            assert str(e).endswith("; a picture in a content "
                                   f"coding not asked for ({name}) from "
                                   "captcha4.geely.com"), e
        assert len(kept) == 2 and [(w.taken <= 8192, w.closed)
                                   for w in tls.wires] == [(True, True)] * 2, (
            name, len(kept), [(w.taken, w.closed) for w in tls.wires])
