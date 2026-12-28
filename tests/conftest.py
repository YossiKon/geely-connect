"""Shared helpers for the geely_connect tests.

The suite runs two ways:

    python tests/run.py        # no pytest, no Home Assistant needed for most
    pytest tests/              # if you have pytest

Tests that need Home Assistant installed skip themselves when it is missing,
so the offline ones still run in a bare checkout.
"""
from __future__ import annotations

import dataclasses
import importlib.util
import io
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "custom_components", "geely_connect")

# The package name the suite loads the integration's modules under. No
# standard library module, and nothing on sys.path, may hold it: under
# "gc", the garbage collector's name, every `import gc` after the first
# load got this package, and with the collector imported first - as
# pytest imports it - a module whose relative import named a sibling not
# loaded yet could not load (test_suite_loading.py).
PKG_NAME = "geely_connect"


def package():
    """The integration's folder, registered as the package PKG_NAME without
    running its __init__.py, so that its modules' relative imports find
    each other. Every loader in the suite registers it here."""
    if PKG_NAME not in sys.modules:
        pkg = types.ModuleType(PKG_NAME)
        pkg.__path__ = [PKG]
        sys.modules[PKG_NAME] = pkg
    return sys.modules[PKG_NAME]


def load(module: str):
    """Import one integration module without importing the whole package.

    custom_components/geely_connect/__init__.py pulls in Home Assistant, which
    the pure-logic tests do not need, so each module is loaded on its own under
    a synthetic package name.
    """
    # Home Assistant first, as in production: see have_homeassistant().
    have_homeassistant()
    name = f"{PKG_NAME}.{module}"
    if name in sys.modules:
        return sys.modules[name]
    package()
    spec = importlib.util.spec_from_file_location(name, os.path.join(PKG, f"{module}.py"))
    mod = importlib.util.module_from_spec(spec)
    # Register before exec (circular imports), but drop the entry if the
    # import fails: a half-initialized module left in sys.modules makes every
    # later test report a misleading AttributeError instead of the real error.
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException as e:
        sys.modules.pop(name, None)
        # A module that needs Home Assistant, in a checkout without it: the
        # test cannot run here.
        if isinstance(e, ModuleNotFoundError) and not have_homeassistant() \
                and str(e.name).split(".")[0] == "homeassistant":
            from run import skip
            skip("homeassistant not installed")
        raise
    return mod


def have_homeassistant() -> bool:
    """Whether Home Assistant is installed - and, when it is, imported.

    From 2026.9, Home Assistant replaces voluptuous with probatio when the
    homeassistant package is imported (install_as_voluptuous() in its
    __init__.py), and in production that import always comes before any
    integration's. A module the suite loads earlier keeps the real
    voluptuous's classes while every later `import voluptuous` gets
    probatio's, so a schema check would depend on which test file ran first.
    Every loader asks this before it runs a module, so importing the package
    here keeps the production order."""
    if importlib.util.find_spec("homeassistant") is None:
        return False
    import homeassistant  # noqa: F401
    return True


# A VIN-shaped string that is obviously fake. Never use a real one in tests.
FAKE_VIN = "L6T00000000000000"


def picker_key(flow, vin):
    """The key a config flow's vehicle picker offered for the car with this
    VIN, as a user's choice in the form would send it: the picker's values
    are opaque keys, not VINs."""
    for key, record in flow._offered.items():
        if record.get("vin") == vin:
            return key
    raise AssertionError(f"the picker offered no car with VIN ...{vin[-4:]}")


def device_field(info, key):
    """One field of an entity's DeviceInfo, raising KeyError for a field the
    entity left unset, as reading the dict does.

    In the Home Assistant the gate installs, DeviceInfo is a TypedDict, so a
    plain dict. Newer releases make it a dataclass, where an unset field
    holds its default sentinel instead of being absent, and where reading it
    as a dict logs a deprecation warning: 2026.12.0b0 does, and the warning
    says 2027.12 stops allowing it."""
    if isinstance(info, dict):
        return info[key]
    value = getattr(info, key)
    unset = next(f.default for f in dataclasses.fields(info) if f.name == key)
    if value is unset:
        raise KeyError(key)
    return value


# ------------------------------------------------------ answers off a wire ---
#
# The login's and the captcha's requests sessions, driven through requests'
# Session, urllib3's HTTPResponse and http.client's parser, with a stand-in in
# place of the adapter's send, urllib3's pool and the socket.

CRLF = bytes((13, 10))


def wire_head(*lines, status=b"HTTP/1.1 200 OK"):
    """An answer's head: the status line, the header lines and the blank
    line that ends them."""
    return CRLF.join((status, *lines, b"", b""))


class Wire(io.RawIOBase):
    """What a server sends, as its socket hands it over: `head`, then
    `fill` `times` over, then `tail` - counting the bytes taken. Past
    them, `fail`, if given, is raised, as a socket raises a timeout or a
    broken connection, in place of the end of the answer."""

    def __init__(self, head, fill=b"", times=0, tail=b"", fail=None):
        self.head, self.fill, self.times, self.tail = head, fill, times, tail
        self.size = len(head) + len(fill) * times + len(tail)
        self.fail = fail
        self.taken = 0

    def readable(self):
        return True

    def readinto(self, b):
        if self.taken == self.size and self.fail is not None:
            raise self.fail
        n = min(len(b), self.size - self.taken)
        out = bytearray()
        while len(out) < n:
            at, want = self.taken + len(out), n - len(out)
            body_end = len(self.head) + len(self.fill) * self.times
            if at < len(self.head):
                out += self.head[at:at + want]
            elif at < body_end:
                k = (at - len(self.head)) % len(self.fill)
                out += self.fill[k:k + want]
            else:
                k = at - body_end
                out += self.tail[k:k + want]
        b[:n] = out
        self.taken += n
        return n


class _WireSock:
    def __init__(self, wire):
        self.wire = wire

    def makefile(self, *a, **kw):
        return io.BufferedReader(self.wire, buffer_size=8192)


def off_the_wire(request, wire):
    """An answer as requests' HTTPAdapter builds it from urllib3's, and
    urllib3 from http.client's - read from `wire`, as from a socket. The
    headers go in as a list of pairs, which urllib3 1.26 - the one Home
    Assistant 2024.12.0 installs - takes as 2.x does; 1.26 has no
    HTTPHeaderDict at its top level."""
    import http.client

    import requests
    import urllib3
    hr = http.client.HTTPResponse(_WireSock(wire), method=request.method)
    hr.begin()
    raw = urllib3.HTTPResponse(
        body=hr, headers=list(hr.msg.items()),
        status=hr.status, reason=hr.reason, preload_content=False,
        original_response=hr, request_method=request.method)
    return requests.adapters.HTTPAdapter().build_response(request, raw)


class Wires:
    """Stands in for the TLS transport: each request is answered off the
    next of `wires`, and its URL recorded. A wire may be a function of the
    request, for an answer that echoes it."""

    def __init__(self, *wires):
        self.wires, self.sent = list(wires), []

    def send(self, request, **kw):
        self.sent.append(request.url)
        wire = self.wires[len(self.sent) - 1]
        if callable(wire):
            wire = self.wires[len(self.sent) - 1] = wire(request)
        return off_the_wire(request, wire)

    def close(self):
        pass


class AsksForMore:
    """For its duration, requests' default headers ask for br and zstd
    as well as gzip and deflate - as they do with urllib3 2.7.0 on Python
    3.14 once a brotli package is installed (Home Assistant's images
    install one) - so that a session setting no Accept-Encoding of its
    own sends that."""

    ASKED = "gzip, deflate, br, zstd"

    def __enter__(self):
        import requests.sessions
        self.module = requests.sessions
        self.orig = requests.sessions.default_headers

        def default_headers():
            headers = self.orig()
            headers["Accept-Encoding"] = self.ASKED
            return headers

        self.module.default_headers = default_headers
        return self

    def __exit__(self, *exc):
        self.module.default_headers = self.orig
