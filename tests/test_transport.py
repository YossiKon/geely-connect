"""Transport invariants: pinning, host allowlisting, request building.

Offline - nothing here opens a socket.
"""
import json
import threading
import time

from conftest import FAKE_VIN, load

api = load("api")


# ---------------------------------------------------------------- pinning ---

def test_every_private_pki_host_ships_a_pin():
    # If a host is allowlisted for the pinning fallback but has no bundled pin,
    # the first connection would trust-on-first-use whatever answered.
    for host in api._PRIVATE_PKI_HOSTS:
        assert host in api._BUNDLED_TLS_PINS, f"{host} is allowlisted with no pin"


def test_public_hosts_are_not_allowlisted_for_pinning():
    # These must validate strictly against public CAs and can never downgrade.
    for host in ("api.ecloudeu.com", "api.ecloudus.com", "api.ecloudkr.com",
                 "m-lcmsam-eu.geely.com", "m-lcmsam-kr.geely.com",
                 "captcha4.geely.com", "access-app-global.geely.com",
                 # The UAE cert and login-code servers present public
                 # certificates (#105); only its control server is Geely PKI.
                 "tsp-geely-api-uae.xcloudsvc.com", "m-lcmsam-ae.geely.com",
                 "m-lcmsam-us.geely.com"):
        assert host not in api._PRIVATE_PKI_HOSTS, host


def test_only_private_ca_verify_codes_may_fall_back():
    # 18/19/20 mean "chain is fine, we just don't know this CA". An expired
    # certificate or a hostname mismatch must never reach the pinning path.
    assert api._PRIVATE_CA_VERIFY_CODES == frozenset({18, 19, 20})


def test_pins_are_sha256_base64():
    import base64
    for host, pins in api._BUNDLED_TLS_PINS.items():
        assert pins, host
        for p in pins:
            assert len(base64.b64decode(p)) == 32, f"{host}: {p} is not a SHA-256"


# ------------------------------------------------------------- pin store ---

def test_pin_store_fails_closed_on_a_corrupt_file(tmp_path_factory=None):
    import os, tempfile
    d = tempfile.mkdtemp()
    p = os.path.join(d, "server_pins.json")
    for bad in ("{not json", "[]", '{"h": 5}'):
        open(p, "w").write(bad)
        try:
            api._load_pin_store(p)
        except api.GeelyTLSPinError:
            continue
        raise AssertionError(f"accepted a corrupt store: {bad!r}")


def test_pin_store_missing_file_is_an_empty_store():
    assert api._load_pin_store("/nonexistent/server_pins.json") == {}
    assert api._load_pin_store(None) == {}


def test_pin_store_round_trips_and_migrates_the_old_list_format():
    import os, tempfile
    p = os.path.join(tempfile.mkdtemp(), "sub", "server_pins.json")
    api._save_pin_store(p, {"h": {"pins": ["AAA="], "strict": True}})
    got = api._load_pin_store(p)
    assert got["h"]["pins"] == ["AAA="] and got["h"]["strict"] is True
    # 0.9.x wrote a bare list per host
    open(p, "w").write(json.dumps({"h": ["BBB="]}))
    got = api._load_pin_store(p)
    assert got["h"]["pins"] == ["BBB="] and got["h"]["strict"] is False


def test_an_unreadable_pin_store_names_no_vin_in_its_error():
    """open() puts the file name into the OSError, and the store sits in a
    directory named after the VIN. The error text reaches the log at ERROR and
    the re-authentication card, so the OS error is masked like the path and its
    cause is dropped so a formatted traceback does not print it raw."""
    import os, tempfile, traceback
    from conftest import FAKE_VIN
    p = os.path.join(tempfile.mkdtemp(), FAKE_VIN, "server_pins.json")
    os.makedirs(p)                       # a directory where the file should be
    try:
        api._load_pin_store(p)
    except api.GeelyTLSPinError as e:
        rendered = traceback.format_exc()
        assert FAKE_VIN not in str(e), str(e)
        assert FAKE_VIN not in rendered, rendered
        assert e.__cause__ is None and e.__suppress_context__
        assert "could not be read" in str(e)
    else:
        raise AssertionError("a directory was accepted as a pin store")


def test_an_unpersistable_first_use_pin_names_no_vin_in_its_traceback():
    """First-use pin persistence fails closed and drops the raw OSError cause
    so formatted tracebacks do not print the unmasked VIN path either."""
    import os, ssl, tempfile, traceback
    from unittest.mock import patch
    from conftest import FAKE_VIN

    class _RawSock:
        def close(self):
            pass

    class _PinSock:
        def __init__(self):
            self.closed = False

        def getpeercert(self, binary_form=False):
            return b"NEWKEY"

        def close(self):
            self.closed = True

    class _Ctx:
        def __init__(self, outcome):
            self._outcome = outcome

        def wrap_socket(self, raw, server_hostname=None):
            if isinstance(self._outcome, Exception):
                raise self._outcome
            return self._outcome

    verify_err = ssl.SSLCertVerificationError(20, "unable to get local issuer certificate")
    verify_err.verify_code = 20
    verify_err.verify_message = "unable to get local issuer certificate"
    pin_sock = _PinSock()
    p = os.path.join(tempfile.mkdtemp(), FAKE_VIN, "server_pins.json")

    def _cannot_save(path, store):
        raise PermissionError(13, "Permission denied", path)

    with patch.object(api.socket, "create_connection", return_value=_RawSock()), \
            patch.object(api, "_strict_ctx", return_value=_Ctx(verify_err)), \
            patch.object(api, "_pinning_ctx", return_value=_Ctx(pin_sock)), \
            patch.object(api, "_spki_sha256_b64", side_effect=lambda d: d.decode()), \
            patch.object(api, "_BUNDLED_TLS_PINS", {}), \
            patch.object(api, "_save_pin_store", side_effect=_cannot_save):
        try:
            api._secure_tls_connect("apis.ecloudeu.com", 443, pin_path=p)
        except api.GeelyTLSPinError as e:
            rendered = traceback.format_exc()
            assert FAKE_VIN not in str(e), str(e)
            assert FAKE_VIN not in rendered, rendered
            assert e.__cause__ is None and e.__suppress_context__
            assert "persist" in str(e)
        else:
            raise AssertionError("continued with a pin that was never saved")
    assert pin_sock.closed


# ------------------------------------------------------------- injection ---

def test_crlf_is_rejected_everywhere_it_could_be_injected():
    for bad in ("a\rb", "a\nb", "a\r\nb", f"{FAKE_VIN}\r\nX-Evil: 1"):
        try:
            api._no_crlf(bad, "test")
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")
    assert api._no_crlf("harmless/path", "test") == "harmless/path"


# ------------------------------------------------------------------ JWT ---

def test_a_real_client_constructs():
    """__new__ in the other tests skips __init__, which hides missing imports.

    A missing `import threading` survived a passing JWT-lock test for exactly
    that reason: the lock is created in __init__, which those tests never run.
    """
    a = api.GeelyApi(
        app_id="X", app_secret="Y", user_id="1", vin=FAKE_VIN,
        cidpsso_token="t", client_id="c", vehicle_series="s",
        vehicle_model="s", device_id="d", cert_path="", key_path="",
    )
    assert a._jwt is None and a._jwt_exp == 0
    assert hasattr(a._jwt_lock, "acquire"), "no usable lock"


def test_no_module_references_an_unimported_name():
    """Catches what py_compile cannot: a name used but never imported."""
    import ast, builtins, glob, io, os
    from conftest import PKG
    problems = {}
    for f in sorted(glob.glob(os.path.join(PKG, "*.py"))):
        tree = ast.parse(io.open(f, encoding="utf-8").read())
        # Module dunders are guaranteed globals but not builtins attributes.
        defined = set(dir(builtins)) | {
            "__file__", "__name__", "__package__", "__spec__", "__loader__"}
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    defined.add((a.asname or a.name).split(".")[0])
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    defined.add(a.asname or a.name)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.add(n.name)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                defined.add(n.id)
            elif isinstance(n, ast.arg):
                defined.add(n.arg)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                defined.add(n.name)
        used = {n.id for n in ast.walk(tree)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        missing = sorted(used - defined)
        if missing:
            problems[os.path.basename(f)] = missing
    assert not problems, problems


def test_generic_constants_come_from_homeassistant_const():
    """No ATTR_* or SERVICE_* name is taken from a platform package.

    On Home Assistant's development branch for 2027.1 most of those are
    deprecated (to be removed in 2028.2), and importing one logs a warning
    that names this integration and asks whoever reads the log to report it.
    Neither gate leg has the deprecation, so a log check cannot see it: the
    generic constants come from homeassistant.const, which keeps them. A name
    with no twin there needs the plain string, or the platform's enum, which
    2026.2.3 lacks. A package imported whole is checked for such reads too.
    """
    import ast, glob, io, os, re
    from conftest import PKG
    wanted = re.compile(r"(ATTR|SERVICE)_")
    found = []
    for f in sorted(glob.glob(os.path.join(PKG, "*.py"))):
        tree = ast.parse(io.open(f, encoding="utf-8").read())
        name = os.path.basename(f)
        packages = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
                if n.module.startswith("homeassistant.components."):
                    found += ["%s:%d %s" % (name, n.lineno, a.name)
                              for a in n.names if wanted.match(a.name)]
                elif n.module == "homeassistant.components":
                    packages |= {a.asname or a.name for a in n.names}
            elif isinstance(n, ast.Import):
                packages |= {a.asname for a in n.names if a.asname
                             and a.name.startswith("homeassistant.components.")}
        found += ["%s:%d %s.%s" % (name, n.lineno, n.value.id, n.attr)
                  for n in ast.walk(tree)
                  if isinstance(n, ast.Attribute)
                  and isinstance(n.value, ast.Name)
                  and n.value.id in packages and wanted.match(n.attr)]
    assert not found, found


def _api_with(jwt, exp):
    a = api.GeelyApi.__new__(api.GeelyApi)
    a.session_trail = {}
    a._jwt, a._jwt_exp, a._jwt_lock = jwt, exp, threading.Lock()
    return a


def test_concurrent_callers_trigger_exactly_one_jwt_refresh():
    # Geely allows one session per account: a duplicate refresh signs the
    # owner's phone app out a second time.
    a = _api_with(None, 0)
    calls = []

    def refresh():
        calls.append(1)
        time.sleep(0.05)
        a._jwt, a._jwt_exp = "fresh", int(time.time()) + 7200

    a.refresh_jwt = refresh
    got = []
    ts = [threading.Thread(target=lambda: got.append(a._ensure_jwt())) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1, f"{len(calls)} refreshes"
    assert set(got) == {"fresh"}


def test_callers_that_meet_the_same_1402_refresh_once_between_them():
    """The 1402 recovery refreshed outside the lock. A poll and a command that
    both met it each opened a session, and Geely keeps one per account: the
    second refresh killed the first, the caller retrying with the first token
    met 1402 again, and that reads as a dead login - a re-authentication on
    good credentials."""
    a = _api_with("stale", int(time.time()) + 3600)
    a.control_host = "control.invalid"
    a.client_id = a.vehicle_series = a.vehicle_model = a.vin = "x"
    refreshes, live = [], {}
    together = threading.Barrier(4)

    def refresh():
        refreshes.append(1)
        time.sleep(0.05)
        live["token"] = f"fresh-{len(refreshes)}"   # only the newest lives
        a._jwt, a._jwt_exp = live["token"], int(time.time()) + 7200

    def send(host, method, path, body, extra_headers=None):
        sent = extra_headers["Authorization"]
        if sent == "stale":
            together.wait(timeout=5)        # all four are refused together
        if sent != live.get("token"):
            return 200, b'{"code": 1402}'
        return 200, b'{"code": 1000, "data": {}}'

    a.refresh_jwt = refresh
    a._mtls_send = send
    got, errors = [], []

    def call():
        try:
            got.append(a._authed_apis_call("GET", "/status", b""))
        except Exception as e:  # noqa: BLE001 - collected and asserted below
            errors.append(e)

    ts = [threading.Thread(target=call) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors
    assert len(refreshes) == 1, f"{len(refreshes)} refreshes"
    assert [j["code"] for j in got] == [1000] * 4, got


def test_a_valid_token_is_reused_without_refreshing():
    a = _api_with("cached", int(time.time()) + 3600)
    a.refresh_jwt = lambda: (_ for _ in ()).throw(AssertionError("refreshed needlessly"))
    assert a._ensure_jwt() == "cached"


def test_a_refresh_that_produces_no_token_raises():
    # Otherwise None is formatted into an Authorization header.
    a = _api_with(None, 0)
    a.refresh_jwt = lambda: None
    try:
        a._ensure_jwt()
    except api.GeelyAuthError:
        return
    raise AssertionError("returned without a token")


# ------------------------------------------------------- auth escalation ---

def test_transient_apac_failures_do_not_force_a_reauth():
    # GeelyAuthError is never retried and becomes ConfigEntryAuthFailed, which
    # costs the user a captcha and a fresh email code. 8500/1445 are server
    # faults, not dead credentials.
    for code in ("8500", "1445", "9999"):
        assert not api._is_auth_failure({"code": code}), code
    for code in ("60000000", 1402, "1402"):
        assert api._is_auth_failure({"code": code}), code
