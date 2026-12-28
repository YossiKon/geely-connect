# -----------------------------------------------------------------------------
# Portions of this file - the reverse-engineered Geely protocol / field mappings
# (the parts that required protocol research) - are derived from
# nitaybz/geely-global-ha, used under the MIT License. See NOTICE.txt.
# Original framework, security hardening and transport are our own work.
# -----------------------------------------------------------------------------
#!/usr/bin/env python3
"""
GeeTest BehaviorVerification v4 slide-puzzle solver - adapted for Geely's
self-hosted deployment at captcha4.geely.com.

CRYPTO SPEC:
  - Algorithm:    SM2 ECIES per GM/T 0003.4-2012 (Chinese national standard)
  - Curve:        sm2p256v1
  - KDF:          SM3-based, 32-bit BE counter starting at 1
  - Output order: C1 || C3 || C2  (gmssl default mode='1')
  - C1 layout:    64 bytes = X || Y, NO 0x04 uncompressed prefix (must strip!)
  - C2:           stream-XOR with KDF, same length as plaintext
  - C3:           SM3(x2 || M || y2), 32 bytes
  - Final w:      hex(C1) + hex(C3) + hex(C2)  - concatenated, no separators

PLAINTEXT FIELDS (the JSON that gets SM2-encrypted into `w`):
  - serial:       passToken from /load  (Geely's /load doesn't expose one - try
                  process_token / payload / lot_number)
  - pow_msg:      proof-of-work message (empty if /load has no pow_detail)
  - pow_sign:     pow hex (empty if no pow_detail)
  - env:          encodeURIComponent(JSON.stringify(fingerprint or -1))
                  Initial value before fingerprint collection: literal number -1
  - geetest:      "captcha" (constant)
  - type:         "slide" / "click" / etc.
  - answer:       slider X-pixel (integer)
  - passtime:     ms taken to solve
  - trackOffset:  string-encoded slide track (slide-only)

Validates against captcha4.geely.com /verify by mirroring the iOS app's request
shape exactly. Once `pass_token` is returned, can be fed straight into
/cidpsso/captcha/v3/getCaptcha to send the email-login code.
"""
from __future__ import annotations

import http.client
import json
import logging
import random
import re
import secrets
import sys
import time
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit
from uuid import uuid4

import io

import numpy as np
import requests
from urllib3 import connectionpool
from urllib3.exceptions import ReadTimeoutError
from PIL import Image, UnidentifiedImageError

from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey.RSA import construct as rsa_construct
from Crypto.Util.Padding import pad

# SECURITY: we deliberately do NOT call urllib3.disable_warnings() here.
# The upstream project suppressed InsecureRequestWarning process-wide, which
# would also hide warnings for any *other* integration in the same Home
# Assistant process. This captcha session verifies certificates normally
# (create_urllib3_context() defaults to CERT_REQUIRED + hostname check), so
# there are no warnings to suppress in the first place.


# The captcha's session in a line of text. Its values - the challenge, the
# lot number, the payload, the process token and, on /verify, the answer
# itself - travel in the query of /load and /verify, and go into no log line
# (_QueryUnlogged) and no error (api.cidpsso_send_otp). A query runs to the
# next white space: a quote or a bracket can stand in one as it is.
_QUERY = re.compile(r"\?\S+")
_FIELDS = re.compile(r"(?:captcha_id|lot_number|process_token)=")
# In the server's words, a run of characters long enough to be such a value.
_LONG = re.compile(r"[\w+/=-]{24,}", re.ASCII)


def without_query(text: str) -> str:
    """`text` with every query in it cut to "?...". Should it name one of the
    captcha's fields even then, it ends there."""
    text = _QUERY.sub("?...", text)
    named = _FIELDS.search(text)
    return f"{text[:named.start()]}..." if named else text


GEELY_CAPTCHA_ID = "4c1ef89633cbab987d1ee170115a8dd4"
GEELY_HOST = "https://captcha4.geely.com"

# Geely uses AES_RSA encryption (per `config.encryption` field at runtime).
# Verified by w-length math: captured /verify w = 1504 hex chars for a 612-byte
# plaintext = 256 (RSA-1024) + 2*pad16(612) = AES_RSA, NOT SM2 ECIES.
#
# **Geely customized the RSA pubkey** - the standard GeeTest one (`c1e3934d...`)
# fails. Geely's actual modulus, extracted via Playwright closure-walking of
# `window.Geetest` -> `un` (jsbn-style RSAKey with `setPublic, encrypt` proto
# methods, deob line 10233):
RSA_N_HEX = (
    "a07fe9d66006cb5ff61b6ab0c77208bca38a4674a96f121f9e8406c019ddd3b4"
    "c2fc0d76e54973328ea5cd08af91ac7cd166a200708f4f5650f405a3ab1d14f9"
    "c2dd6b94d788de87fa2249ff0826c0bb9b9a1d49d5662888afad8e891b235358"
    "7a89175cb4dc215764b067b8e4531414d4efb2d7c3cfe7b1f69355968cd9b2ab"
)
RSA_PUBKEY = rsa_construct((int(RSA_N_HEX, 16), 0x10001))
AES_IV = b"0000000000000000"   # GeeTest standard IV for the AES-CBC body cipher

# `wz` aka `serial`: a per-deployment constant for Geely's captcha_id.
# Verified constant across 3 fresh widget runs.
GEELY_WZ = "7eb32de3afb26299903b0e5bfaee17ab!!3a304286ca668d724d20f4ae2edf4481"


# ---------- HTTP session (Geely needs OpenSSL legacy renegotiation) ----------

# The most time one answer has, from when its request was sent: 60 s, as in
# api.py (_ANSWER_SECONDS), whose _ReadsInTime and _AnswerInTime the two
# classes below copy, as _read_capped further down copies api.py's - this
# module also runs on its own, as a script. Every https connection of the
# solver's session reads its answers through _AnswerInTime (the pool below),
# so no read of an answer is begun once this long has passed since its
# request: not in its status line, its headers, interim answers (100
# Continue), its body or a chunked trailer.
# Each read still waits up to the call's timeout, 15 s. Before, that was the
# only bound: 25 bytes sent 2 s apart were read for 50 s, with urllib3
# 1.26.20 and 2.7.0 alike. urllib3 takes the TimeoutError for its own read
# timeout, as it takes a read that timed out: before the headers are read,
# requests' ReadTimeout; after, _read_capped's ConnectionError. The time is
# each answer's: fetch_image gives each host its own. Through a proxy,
# requests opens its connections in a manager of its own, which the adapter
# gives this module's pool as well, but not the session's context, which it
# did not have before either. A SOCKS proxy, which needs PySocks, keeps the
# pools made for it.
_ANSWER_SECONDS = 60

# The most of an answer's head - its status line, its header lines and any
# interim answers (100 Continue) before them - the session reads: 256 KiB in
# all, as in api.py (_HEAD_MAX), whose _HeadCounted the class below copies.
# A longer head is refused with an HTTPException, which urllib3 words as a
# connection aborted, as it words http.client's refusal of too many header
# lines. It holds wherever the answer time does.
_HEAD_MAX = 256 * 1024


class _ReadsInTime(io.RawIOBase):
    """The socket reads of one answer, none begun once _ANSWER_SECONDS have
    passed since the answer was made - in getresponse(), once the request
    was sent - with a TimeoutError then, the class a read that times out
    raises."""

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


class _HeadCounted:
    """An answer's reader while _AnswerInTime.begin() reads its head: each
    line handed to http.client is counted, and the one that takes them past
    _HEAD_MAX bytes is refused instead, with an HTTPException."""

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

    def __getattr__(self, name: str):
        return getattr(self._fp, name)


def _forget_unread(headers) -> None:
    """Drop what http.client's parser could not read of an answer's header
    lines, as in api.py: urllib3 would write it to the log at WARNING,
    with the request's whole URL."""
    if headers is not None:
        headers.defects = []
        headers.set_payload(None)


class _AnswerInTime(http.client.HTTPResponse):
    """http.client's answer with its socket read through _ReadsInTime and
    its head through _HeadCounted, and nothing kept of header lines that
    could not be read (_forget_unread)."""

    def __init__(self, sock, *args, **kwargs) -> None:
        super().__init__(sock, *args, **kwargs)
        self.fp = io.BufferedReader(_ReadsInTime(self.fp.detach()))

    def begin(self, *args, **kwargs) -> None:
        # What begin() is given goes on to http.client's, as in api.py.
        fp = self.fp
        self.fp = counted = _HeadCounted(fp)
        try:
            super().begin(*args, **kwargs)
        except http.client.RemoteDisconnected:
            raise
        except (http.client.BadStatusLine, http.client.UnknownProtocol) as e:
            # Worded without the line, as in api.py.
            raise type(e)("a first line that is no status line") from None
        except RecursionError:
            # Refused as any head that cannot be read, as in api.py.
            raise http.client.HTTPException("could not read the header lines") from None
        finally:
            # The body is read through the answer's own reader, unless
            # http.client closed the answer on a status line it could not
            # read, which leaves it none.
            if self.fp is counted:
                self.fp = fp
        _forget_unread(self.headers)


class HTTPSConnectionPool(connectionpool.HTTPSConnectionPool):
    """urllib3's pool, each new connection's answers read through
    _AnswerInTime. Named as urllib3's, which names the pool in its errors,
    and the connection left urllib3's, which its errors print: their words
    stay as they were."""

    def _new_conn(self):
        conn = super()._new_conn()
        conn.response_class = _AnswerInTime
        return conn


class _LegacyRenegAdapter(requests.adapters.HTTPAdapter):
    def proxy_manager_for(self, *a, **kw):
        # A proxy's manager is urllib3's own, and so are its pools: ours in
        # their place, but for a SOCKS proxy's, which are its own kind.
        manager = super().proxy_manager_for(*a, **kw)
        pools = manager.pool_classes_by_scheme
        if pools["https"] is connectionpool.HTTPSConnectionPool:
            manager.pool_classes_by_scheme = {**pools, "https": HTTPSConnectionPool}
        return manager

    def init_poolmanager(self, *a, **kw):
        import ssl as _ssl
        from urllib3.util.ssl_ import create_urllib3_context
        ctx = create_urllib3_context()
        ctx.options |= 0x4
        # Keep certificate verification ON (a bare urllib3 context has no
        # trust store loaded, which would otherwise silently fail-open in
        # some urllib3 versions). Load a CA bundle and require validation.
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
        ctx.verify_mode = _ssl.CERT_REQUIRED
        kw["ssl_context"] = ctx
        super().init_poolmanager(*a, **kw)
        # The manager's own dict: urllib3's default stays as it is.
        self.poolmanager.pool_classes_by_scheme = {
            **self.poolmanager.pool_classes_by_scheme,
            "https": HTTPSConnectionPool}


class _RefuseOffHttpsAdapter(requests.adapters.HTTPAdapter):
    """Mounted on http:// and, as "", on every other scheme. Every URL the
    solver builds is https, so only a redirect reaches it - and requests
    follows one by default: in clear text on its own http:// adapter, or,
    for a scheme it has no adapter for, into an error quoting the whole
    Location. Refused before anything is sent, naming the host alone;
    fetch_image moves on to its next host, as on any failure."""

    def send(self, request, *a, **kw):
        raise requests.exceptions.InvalidSchema(
            "refused a redirect off https ("
            f"{urlsplit(request.url).hostname or 'no host'})")


# The most of an answer to /load or /verify that is kept: 1 MiB, as for
# the Geely EM platform's (zeekr_client._ANSWER_MAX). Each was read whole,
# however long. No answer of either is recorded here; what the solver
# takes from them is a few short fields. api.py's login session has its
# own copy of the two functions below, to the same cap: this module also
# runs on its own, as a script, and api.py's vehicle list, read at
# start-up as well, does not import this module and with it numpy and
# Pillow.
_ANSWER_MAX_BYTES = 1 << 20

# How much one read asks urllib3 for. urllib3 1.26 decodes the whole of a
# raw read before it hands any of it over: 1 KiB of gzip opened to
# 1,056,768 bytes at most in the measure here, where 10 KiB opened to
# about 10.5 MB.
_READ_BYTES = 1 << 10

# The codings the solver's session asks for: gzip alone. requests' default
# asks for gzip and deflate and, beside them, br wherever a brotli package
# is installed, as on Home Assistant's images, and zstd where urllib3 2
# finds a zstd module - Python 3.14's own, for urllib3 2.7.0. Those three
# are the codings urllib3 decodes besides gzip (in 2.7.0, as read here,
# where x-gzip is its gzip; 1.26 has deflate and br alone): an answer in
# any of them is refused before it is read.
_ACCEPT_ENCODING = "gzip"
_CODINGS_REFUSED = ("br", "deflate", "zstd")


def _read_capped(r: requests.Response, cap: int, what: str, host: str) -> bytes:
    """The body of r, keeping at most cap bytes; past that, a ValueError
    naming what was refused, the cap and the host, never the URL, whose
    query may carry the captcha's proof.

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
    passed since its request, in little memory - 0.2 MiB at most for
    8 MiB here - and with urllib3 2.7.0 within one read, which reads on
    until a read's worth has decoded or the answer ends. With urllib3 1.26
    a read decodes the whole of its
    raw read before it is counted: of gzip, 1,056,768 bytes at most in
    the measure here, where urllib3 2.7.0 gave the 1 KiB asked (the
    releases between were not measured). With urllib3 1.26 a read can
    also come back empty before the end, so the answer ends when its
    stream is closed, not at the first empty read. A read's failure is
    raised with the requests exception class iter_content() raises for
    it (a broken chunked answer is worded by http.client), so a timeout
    or a TLS failure in the middle of an answer is still a
    ConnectionError."""
    from requests.exceptions import (
        ChunkedEncodingError, ConnectionError as RequestsConnectionError,
        ContentDecodingError, SSLError as RequestsSSLError)
    from urllib3.exceptions import DecodeError, ProtocolError, SSLError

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
        raise RequestsConnectionError(e, request=r.request)
    except SSLError as e:
        raise RequestsSSLError(e, request=r.request)
    return bytes(got)


def _bound_every_answer(r: requests.Response, *args, stream: bool = False,
                        **kwargs) -> requests.Response:
    """Every answer's hook in the solver's session, run before requests
    reads a body.

    A redirect answer is closed unread. requests reads a redirect answer's
    body whole before it follows the hop, to free the connection
    (resolve_redirects: resp.content, in requests 2.34.2 as read here),
    stream=True or not - so that body had no bound. Closed, it reads as
    empty, and the hop is followed as before. Of the body, only what came
    in with the headers is taken: one read buffer of http.client's at
    most, io.DEFAULT_BUFFER_SIZE - 128 KiB on the Python 3.14 here.

    Of any other answer at most _ANSWER_MAX_BYTES are kept: it is read
    here, by _read_capped, unless the call reads for itself (stream=True:
    fetch_image), and given to the answer as the body requests would
    have read, so that .text and .json() decode it as before. Refused,
    the answer is closed."""
    if r.is_redirect:
        r.raw.close()
    elif not stream:
        try:
            r._content = _read_capped(r, _ANSWER_MAX_BYTES, "an answer",
                                      urlsplit(r.url).hostname or "no host")
        except BaseException:
            r.close()
            raise
    return r


class _QueryUnlogged(logging.Filter):
    """Cuts the query out of urllib3's own log lines about the sign-in. At
    DEBUG - which Home Assistant leaves off for urllib3 unless the owner
    asks for it by name (`logger: logs: urllib3: debug`) - it writes each
    request's path, query and all. A line that names neither a host of
    Geely's or GeeTest's (_CAPTCHA_HOST_SUFFIXES) nor, as a hop to any other
    host would, one of the captcha's fields passes as it is: another
    integration's, say.

    The header lines urllib3 could not read go with the URL, where a line
    quotes them ("Failed to parse headers"): _forget_unread leaves it none
    to quote, but for a SOCKS proxy, where _AnswerInTime is not used.
    It must not raise: that would reach whoever wrote the line. One whose
    arguments do not fit its text is left to its handler, as without this.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            text = record.getMessage()
        except Exception:  # noqa: BLE001 - see above
            return True
        if any(name in text for name in _CAPTCHA_HOST_SUFFIXES) or _FIELDS.search(text):
            if record.exc_info:
                text = re.split(r"\?|\): ", text, maxsplit=1)[0] + "..."
                record.exc_info = record.exc_text = None
            record.msg, record.args = without_query(text), None
        return True


# One for the process: a logger keeps a filter once, however often it is
# added. The two loggers a request of requests' has its URL written to:
# connectionpool in every release of urllib3, and connection for the headers'
# line since 2.0. (Its retries and its redirects, which requests makes no use
# of, have lines of their own elsewhere.)
_QUERY_UNLOGGED = _QueryUnlogged()
_URL_LOGGERS = ("urllib3.connectionpool", "urllib3.connection")


def make_session() -> requests.Session:
    for name in _URL_LOGGERS:
        logging.getLogger(name).addFilter(_QUERY_UNLOGGED)
    s = requests.Session()
    s.mount("https://", _LegacyRenegAdapter())
    s.mount("http://", _RefuseOffHttpsAdapter())
    s.mount("", _RefuseOffHttpsAdapter())
    s.hooks["response"].append(_bound_every_answer)
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) "
                      "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148",
        "Accept-Language": "en-GB,en-US;q=0.9,en;q=0.8",
        "Accept": "*/*",
        "Accept-Encoding": _ACCEPT_ENCODING,
    })
    return s


# ---------- Slide solver: find gap X with PIL+numpy edge-template-match ----------
#
# Pure-Python replacement for the original cv2-based version (cv2 has no
# Python 3.14 wheel and won't build from source on HA's container).
# Algorithm: gradient-magnitude edges (Sobel approximation) + FFT-based
# normalized cross-correlation. Functionally equivalent to cv2.Canny +
# cv2.matchTemplate(TM_CCOEFF_NORMED) for slide-puzzle inputs.

# The most pixels a captcha picture may have: 4,000,000, 2000 by 2000. The
# match takes some 48 bytes for each pixel of the background - in a local
# run 183 MiB at the cap with a small slice, and 305 MiB with a slice as
# large - while Pillow's own guard lets 89,478,485 pixels through without
# a word, and only warns up to twice that. Few bytes can declare many
# pixels: a nearly flat 3000 by 3000 PNG measured 33 KB.
_IMAGE_MAX_PIXELS = 4_000_000

# The formats a web page's pictures come in, the only ones opened. Pillow
# tries every format it knows otherwise, and not every one reads only a
# header on open: an ICO is decoded as it is opened, and an ICNS declares
# its icon type's size whatever picture it holds. Of these four, none has
# its pixels decoded on open, but not every one stops at its header
# either (local runs, Pillow 12.2.0): a PNG's compressed text is inflated,
# up to Pillow's own limit of 64 MiB; a GIF can have its first frame set
# up, one byte a pixel, up to Pillow's own limit on pixels - 171 MiB at
# most; and a WebP has its declared canvas allocated twice, with no limit
# of Pillow's before it - 489 MiB for 8000 by 8000 and 2,052 MiB for
# 16383 by 16383 on Windows, none of it written to; Linux was not
# measured. The real pictures' format is not known - none was fetched for
# this - so all four stay.
_IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")


def _to_grayscale(png: bytes) -> np.ndarray:
    """Load PNG as grayscale, ignoring alpha (cv2.IMREAD_ANYCOLOR behavior).
    Alpha-compositing against black would create spurious edges along the
    slice's transparent boundary and break template matching.

    Palette images are expanded first: a "P"-mode array holds palette indices,
    and their numeric order is arbitrary, so treating them as luminance makes
    the gradient meaningless.

    A picture Pillow cannot open as one of _IMAGE_FORMATS - in another
    format, in a variant their parsers refuse, or too damaged for them to
    identify - or one over _IMAGE_MAX_PIXELS is refused with a ValueError
    that says which, before its pixels are decoded: the size is the one
    its header declares. Past Pillow's own limit on pixels its
    DecompressionBombError comes first, and other damage keeps Pillow's
    own error. What else open() does is under _IMAGE_FORMATS.
    """
    try:
        img = Image.open(io.BytesIO(png), formats=_IMAGE_FORMATS)
    except UnidentifiedImageError as e:
        # Pillow's words name only the stream object; a sign-in that fails
        # here should say which check refused the picture.
        raise ValueError("a picture Pillow could not open as any of "
                         + ", ".join(_IMAGE_FORMATS)) from e
    width, height = img.size
    if width * height > _IMAGE_MAX_PIXELS:
        raise ValueError(f"a picture of {width}x{height} pixels, "
                         f"over {_IMAGE_MAX_PIXELS}")
    if img.mode in ("P", "PA"):
        img = img.convert("RGBA")
    arr = np.asarray(img)
    if arr.ndim == 2:                       # already single-channel ("L", "1", "I")
        return arr.astype(np.float32)
    if arr.shape[-1] in (2, 4):
        arr = arr[..., :-1]                 # drop alpha - do NOT composite
    if arr.shape[-1] == 1:                  # "LA" once alpha is dropped
        return arr[..., 0].astype(np.float32)
    if arr.shape[-1] == 3:
        # BT.601 luma. PIL hands back RGB, so R is index 0 - the cv2 formula
        # this was ported from indexes a BGR array and must not be copied
        # verbatim, or the red and blue weights end up swapped.
        return (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.float32)
    # Defensive only: PIL decodes no mode that lands here (2/4 channels lose
    # their alpha above; 1 and 3 return above), but a future PIL mode should
    # degrade to channel 0 rather than crash the login.
    return arr[..., 0].astype(np.float32)  # pragma: no cover


def _canny_edges(im: np.ndarray, low: float = 50.0, high: float = 100.0) -> np.ndarray:
    """Canny edge detector in pure numpy + scipy.ndimage. Reproduces
    cv2.Canny well enough for slide-puzzle template matching:
      1. Gaussian smoothing (sigma=1)
      2. Sobel gradient
      3. Non-maximum suppression along gradient direction (1-px-thin edges)
      4. Hysteresis double-threshold via connected-component labeling
    """
    from scipy import ndimage as _ndi

    blurred = _ndi.gaussian_filter(im, sigma=1.0)
    gx = _ndi.sobel(blurred, axis=1)
    gy = _ndi.sobel(blurred, axis=0)
    mag = np.hypot(gx, gy)

    # Quantize gradient direction into 4 bins (0°, 45°, 90°, 135°)
    angle = np.degrees(np.arctan2(gy, gx)) % 180.0
    h, w = mag.shape
    nms = np.zeros_like(mag)
    # Pad to allow neighbor lookup without index errors
    mp = np.pad(mag, 1, mode="constant")
    # Direction bins → neighbor offsets in (mp), accounting for the +1 pad
    # 0°/180°: horizontal neighbors
    bin0 = (angle < 22.5) | (angle >= 157.5)
    bin1 = (angle >= 22.5) & (angle < 67.5)    # 45°
    bin2 = (angle >= 67.5) & (angle < 112.5)   # 90°
    bin3 = (angle >= 112.5) & (angle < 157.5)  # 135°
    center = mp[1:1 + h, 1:1 + w]
    n_h1 = mp[1:1 + h, 0:w]; n_h2 = mp[1:1 + h, 2:2 + w]
    n_v1 = mp[0:h, 1:1 + w]; n_v2 = mp[2:2 + h, 1:1 + w]
    # gy is the derivative along increasing *row* index, so the angle above is
    # measured in a y-points-down frame. 45° therefore runs down-right (the
    # main diagonal) and 135° runs down-left (the anti-diagonal) - the opposite
    # of the y-points-up convention these offsets are usually written for.
    n_m1 = mp[0:h, 0:w];     n_m2 = mp[2:2 + h, 2:2 + w]  # 45°: up-left / down-right
    n_a1 = mp[0:h, 2:2 + w]; n_a2 = mp[2:2 + h, 0:w]      # 135°: up-right / down-left
    keep = np.zeros_like(mag, dtype=bool)
    keep |= bin0 & (center >= n_h1) & (center >= n_h2)
    keep |= bin1 & (center >= n_m1) & (center >= n_m2)
    keep |= bin2 & (center >= n_v1) & (center >= n_v2)
    keep |= bin3 & (center >= n_a1) & (center >= n_a2)
    nms[keep] = mag[keep]

    # Hysteresis: strong = above high; weak = above low and connected to strong
    strong = nms >= high
    weak = (nms >= low) & (nms < high)
    structure = np.ones((3, 3), dtype=bool)
    labeled, _ = _ndi.label(strong | weak, structure=structure)
    # Keep components that contain at least one strong pixel
    has_strong = np.zeros(labeled.max() + 1, dtype=bool)
    has_strong[labeled[strong]] = True
    edges = has_strong[labeled]
    return edges.astype(np.float32)


def find_gap_x(bg_png: bytes, slice_png: bytes) -> int:
    """Return the X offset (in puzzle pixels) where the slice fits the gap.
    Uses pure-Python Canny + FFT-based cross-correlation. Equivalent to
    the original cv2.Canny + cv2.matchTemplate(TM_CCOEFF_NORMED) approach.

    Constraint: in slide-puzzle captchas the slice always starts pinned to
    the left edge, so the gap is always right of it - we mask out
    correlation hits at x < slice_width."""
    from scipy.signal import fftconvolve
    bg = _to_grayscale(bg_png)
    sl = _to_grayscale(slice_png)
    e_bg = _canny_edges(bg)
    e_sl = _canny_edges(sl)
    res = fftconvolve(e_bg, e_sl[::-1, ::-1], mode="valid")
    sw = e_sl.shape[1]
    res[:, :sw] = -1.0
    flat_idx = int(res.argmax())
    return int(flat_idx % res.shape[1])


# ---------- Encrypt the w parameter ----------

def _rand_aes_key_hex16() -> str:
    """Random 16-character hex string. UTF-8 bytes of this string == 16 bytes,
    used as the AES-128 key. Matches GeeTest BV4 reference impl."""
    return secrets.token_hex(8)


def encrypt_w(plaintext: str) -> str:
    """AES_RSA encryption per GeeTest BV4 reference:
      - AES-128-CBC encrypt the plaintext with a random 16-char hex key
      - RSA-1024 PKCS1v1.5 encrypt that key (UTF-8 bytes of hex string)
      - Output: hex(AES-ciphertext) || hex(RSA-encrypted-key)
    """
    aes_key = _rand_aes_key_hex16()
    cipher = AES.new(aes_key.encode("utf-8"), AES.MODE_CBC, AES_IV)
    ct = cipher.encrypt(pad(plaintext.encode("utf-8"), AES.block_size))
    rsa_cipher = PKCS1_v1_5.new(RSA_PUBKEY)
    rsa_ct = rsa_cipher.encrypt(aes_key.encode("utf-8"))
    return ct.hex() + rsa_ct.hex()


# ---------- Track-string for slide answer ----------

def build_track_string(target_x: float, total_ms: int) -> str:
    """The widget's slide event includes a `trackOffset` - a string-encoded
    series of mouse-move samples during the drag. Synthesize a humanlike
    track that ends at `target_x`.

    Format observed in deob source (line ~21420): the widget records (x, y, t)
    triples and serializes them. JSON form is fine; string-form is also seen.
    Easiest: use a minimal JSON array.
    """
    pts = []
    n = 25
    for i in range(1, n + 1):
        progress = i / n
        eased = 1 - (1 - progress) ** 3
        x = round(target_x * eased + random.uniform(-1.0, 1.0), 0)
        y = random.randint(-2, 2)
        t = round(total_ms * eased + random.uniform(-3, 3))
        pts.append([int(x), int(y), int(t)])
    return json.dumps(pts, separators=(",", ":"))


# ---------- /load + /verify orchestration ----------

@dataclass
class LoadResponse:
    lot_number: str
    challenge: str
    pt: str
    payload: str
    process_token: str
    payload_protocol: int
    captcha_id: str
    static_servers: list[str]
    bg_path: str
    slice_path: str
    raw: dict = field(default_factory=dict)


def _check_status(r: requests.Response, what: str) -> None:
    """r.raise_for_status(), worded without the URL: requests words an HTTP
    error with the whole of it, and this error reaches the log."""
    try:
        r.raise_for_status()
    except requests.exceptions.HTTPError:
        raise RuntimeError(f"{what} answered HTTP {r.status_code}") from None


def fetch_load(s: requests.Session, captcha_id: str, *, client_type: str = "web", encryption: str = "AES_RSA") -> LoadResponse:
    """GET /load (JSONP wrapper). Mirrors iOS app shape exactly:
    `encryption=AES_RSA` URL param, `ext={ua}`, `client_type=ios`.
    """
    challenge = str(uuid4())
    callback = f"geetest_{int(time.time() * 1000)}"
    ua = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) "
          "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148")
    params = {
        "captcha_id": captcha_id,
        "challenge": challenge,
        "client_type": client_type,
        "language": "eng",
        "encryption": encryption,
        "ext": json.dumps({"ua": ua}, separators=(",", ":")),
        "callback": callback,
    }
    r = s.get(f"{GEELY_HOST}/load", params=params, timeout=15)
    _check_status(r, "/load")
    text = r.text
    # The reply is JSONP: callback({...}). A 200 that is not JSONP - a captive
    # portal, a WAF block page - would make a bare split raise IndexError, which
    # says nothing about what went wrong five frames up the config flow.
    marker = f"{callback}("
    if marker not in text:
        raise RuntimeError(
            f"/load did not return the expected JSONP envelope "
            f"(got {len(text)} bytes starting {_start(text)})"
        )
    inner = text.split(marker, 1)[1].rsplit(")", 1)[0]
    j = json.loads(inner)
    if not j.get("status") == "success":
        raise RuntimeError(f"/load failed: {verdict(j)}")
    d = j["data"]
    return LoadResponse(
        lot_number=d["lot_number"],
        challenge=d["challenge"],
        pt=str(d.get("pt", "10")),
        payload=d["payload"],
        process_token=d["process_token"],
        payload_protocol=int(d.get("payload_protocol", 1)),
        captcha_id=d["captcha_id"],
        static_servers=d.get("static_servers", []),
        bg_path=d["bg"],
        slice_path=d["slice"],
        raw=d,
    )


# \Z, not $: `$` also matches before a trailing newline, so "host\n" would pass
# this check. Today the suffix test below rejects it anyway - "x.geely.com\n"
# does not end with ".geely.com" - but that is luck, not design, and it would
# stop protecting us the moment the suffix check changed.
_CAPTCHA_HOST_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9.\-]{0,252}\Z")
_CAPTCHA_HOST_SUFFIXES = (".geely.com", ".geetest.com")

_FALLBACK_CAPTCHA_HOST = "captcha4.geely.com"

# The most hosts of the answer's own list that a picture is asked of, before
# the one above is. The list is the server's and had no end, and each name on
# it could hold the code send for a minute and take a part of its error.
_CAPTCHA_HOSTS_MAX = 4


def _allowed_captcha_hosts(static_servers: list[str]) -> list[str]:
    """Filter the CDN hosts the captcha /load response asks us to use.

    The list is server-supplied and gets interpolated straight into a URL
    authority, so without a check the response could point Home Assistant at
    any host, port or userinfo it liked. Accept only bare hostnames under the
    expected domains; port 443 is implied because ':' is rejected. The first
    _CAPTCHA_HOSTS_MAX of them, in the order given, each once."""
    hosts = []
    for host in static_servers:
        if not isinstance(host, str) or not _CAPTCHA_HOST_RE.match(host):
            continue
        if not host.lower().endswith(_CAPTCHA_HOST_SUFFIXES):
            continue
        hosts.append(host)
    return list(dict.fromkeys(hosts))[:_CAPTCHA_HOSTS_MAX]


# The most of a captcha picture that is kept: 2 MiB. r.content read the
# whole answer, however long, before a byte of it was looked at.
_IMAGE_MAX_BYTES = 2 << 20


def fetch_image(s: requests.Session, static_servers: list[str], path: str) -> bytes:
    """A captcha picture from the first host that gives one of at most
    _IMAGE_MAX_BYTES; a longer one counts as that host's failure. Read for
    itself (stream=True), to its own cap, by _read_capped. If none gives one
    and one of them did not answer in time, that is the error raised, for the
    code send to end on: to try again would be to wait for it again. Any
    other failure - a connection refused or closed among them - costs no
    time, and may be gone the next time; the error then names each host's,
    since it is the first, not the last, that a DNS filter blocks."""
    failed: list[str] = []
    silent: Exception | None = None
    for host in _allowed_captcha_hosts(static_servers) + [_FALLBACK_CAPTCHA_HOST]:
        url = f"https://{host}/{path.lstrip('/')}"
        try:
            with s.get(url, timeout=15, stream=True) as r:
                _check_status(r, host)
                return _read_capped(r, _IMAGE_MAX_BYTES, "a picture", host)
        except Exception as e:  # noqa: BLE001
            failed.append(str(e) if host in str(e) else f"{host}: {e}")
            # A body that stopped is _read_capped's ConnectionError.
            if isinstance(e, requests.exceptions.Timeout) or (
                    e.args and isinstance(e.args[0], ReadTimeoutError)):
                silent = e
    if silent is not None:
        raise silent
    raise RuntimeError(f"image fetch failed: {'; '.join(failed)}")


def build_inner_payload(load: LoadResponse, set_left: int, passtime_ms: int, *, wz: str | None = None) -> dict:
    """The JSON object that gets SM2-encrypted into `w`.

    Field order, names and shape are taken from a real captured plaintext
    produced by the actual widget:

        {"serial":"<wz value>",
         "env":"<URI-encoded JSON of {roe: {...}}>",
         "geetest":"captcha",
         "gct":"<random int as string>",
         "bjpr":"zc1h7e6d",            # constant from string table
         "em":{"ph":0,"cp":0,"ek":"11","wd":1,"nt":0,"si":0,"sc":0},
         "type":"slide",
         "answer":<int>,
         "passtime":<int>,
         "trackOffset":"<JSON-stringified array>"}

    `wz` (the `serial` field) comes from the widget's `Ce.load()` Promise.
    When unknown, we fall back to `process_token` of /load - server may or
    may not accept; tests show /verify rejects without a real wz.
    """
    track = build_track_string(set_left, passtime_ms)
    env_obj = {"roe": {
        "aup": "3", "sep": "3", "egp": "3", "auh": "3",
        "rew": "3", "snh": "1", "res": "3", "cdc": "3",
    }}
    env_str = quote(json.dumps(env_obj, separators=(",", ":")))
    return {
        "serial":      wz or GEELY_WZ,
        "env":         env_str,
        "geetest":     "captcha",
        "gct":         str(random.randint(-2147483648, 2147483647)),
        "bjpr":        "zc1h7e6d",
        "em":          {"ph": 0, "cp": 0, "ek": "11", "wd": 1, "nt": 0, "si": 0, "sc": 0},
        "type":        "slide",
        "answer":      int(set_left),
        "passtime":    int(passtime_ms),
        "trackOffset": track,
    }


def get_verify_jsonp(s: requests.Session, load: LoadResponse, w: str, *, client_type: str = "web") -> dict:
    """GET /verify with URL params - JSONP-style, NOT POST.

    The widget's verify uses dynamic <script src=/verify?...&callback=...> to
    bypass CORS. The server replies with `geetest_NNN({...})`.
    """
    callback = f"geetest_{int(time.time() * 1000)}"
    params = {
        "lot_number": load.lot_number,
        "captcha_id": load.captcha_id,
        "client_type": client_type,
        "challenge": load.challenge,
        "pt": load.pt,
        "payload": load.payload,
        "payload_protocol": load.payload_protocol,
        "process_token": load.process_token,
        "w": w,
        "callback": callback,
    }
    r = s.get(f"{GEELY_HOST}/verify", params=params, timeout=15)
    text = r.text
    # Unwrap JSONP: callback({...})
    if text.startswith(callback + "("):
        try:
            inner = text[len(callback) + 1:-1]  # strip "callback(" prefix and ")" suffix
            return json.loads(inner)
        except Exception:
            return {"http": r.status_code, "raw": text[:500]}
    try:
        return r.json()
    except Exception:
        return {"http": r.status_code, "raw": text[:500]}


def _start(text: str) -> str:
    """How an answer that is not what was asked for starts, quoted: enough to
    tell a block page, too little for a value of the captcha's. One that
    could be a value from its first character on is not quoted at all."""
    return repr("..." if re.fullmatch(r"[\w+/=-]{16}", text[:16], re.ASCII) else text[:16])


def verdict(resp) -> str:
    """What an answer of /load or /verify that is no success says, for the
    log: its status, code, result and error words, each to 200 characters.
    The rest of it is the captcha's session (lot_number, payload,
    process_token), and the words are the server's: anything in them as long
    as one of its values is left out, and anything but text or a number is
    not quoted. Of one that is not the JSON expected, its status code and how
    it starts."""
    if not isinstance(resp, dict):
        return f"a {type(resp).__name__}, not an object"
    if "raw" in resp:
        return (f"HTTP {resp.get('http')}, not the JSON expected, "
                f"starting {_start(str(resp['raw']))}")
    data = resp.get("data")
    said = (("status", resp.get("status")), ("code", resp.get("code")),
            ("result", data.get("result") if isinstance(data, dict) else None),
            ("error", resp.get("error")), ("msg", resp.get("msg") or resp.get("message")))
    return " ".join(f"{name}={_LONG.sub('...', str(word))[:200]!r}" for name, word in said
                    if isinstance(word, (str, int, float))) or "an object that says nothing"


# ---------- top-level driver ----------

def solve(captcha_id: str = GEELY_CAPTCHA_ID, verbose: bool = True) -> dict:
    s = make_session()

    if verbose: print("[1] GET /load ...")
    load = fetch_load(s, captcha_id)
    if verbose:
        print(f"    lot_number={load.lot_number}")
        print(f"    challenge ={load.challenge}")
        print(f"    pt={load.pt}  process_token={load.process_token[:32]}...")
        print(f"    bg={load.bg_path}")
        print(f"    slice={load.slice_path}")

    if verbose: print("[2] download bg + slice ...")
    bg = fetch_image(s, load.static_servers, load.bg_path)
    sl = fetch_image(s, load.static_servers, load.slice_path)
    if verbose: print(f"    bg={len(bg)} bytes, slice={len(sl)} bytes")

    if verbose: print("[3] OpenCV gap detection ...")
    gap_x = find_gap_x(bg, sl)
    if verbose: print(f"    answer (raw px) = {gap_x}")

    if verbose: print("[4] build plaintext + AES_RSA encrypt ...")
    passtime = random.randint(900, 1500)
    inner = build_inner_payload(load, gap_x, passtime)
    plaintext = json.dumps(inner, separators=(",", ":"))
    if verbose:
        print(f"    plaintext fields: {list(inner.keys())}")
        print(f"    plaintext bytes: {len(plaintext)}")
    w = encrypt_w(plaintext)
    expected = 256 + 2 * ((len(plaintext) // 16 + 1) * 16)
    if verbose: print(f"    w len = {len(w)} chars (expected {expected} for AES_RSA)")

    if verbose: print("[5] GET /verify (JSONP) ...")
    resp = get_verify_jsonp(s, load, w)
    if verbose: print(f"    response: {json.dumps(resp, indent=2, ensure_ascii=False)[:600]}")

    return resp


if __name__ == "__main__":
    result = solve()
    if isinstance(result, dict) and result.get("status") == "success":
        data = result.get("data", {})
        if data.get("result") == "success":
            print("\n[+] CAPTCHA SOLVED")
            print(f"   lot_number      = {data.get('lot_number')}")
            print(f"   pass_token      = {data.get('pass_token')}")
            print(f"   captcha_output  = {data.get('captcha_output', '')[:60]}...")
            print(f"   gen_time        = {data.get('gen_time')}")
            sys.exit(0)
        else:
            print(f"\n[!] /verify returned status=success but data.result={data.get('result')}")
            sys.exit(2)
    else:
        print("\n[!] /verify rejected - see response above for diagnostics.")
        sys.exit(3)
