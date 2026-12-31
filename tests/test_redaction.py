"""Nothing identifying may reach a log, an exception, or the re-auth card.

These are the tests that guard the work in 1.8.1, 1.10.1 and 1.10.2. Every one
of them corresponds to something that actually leaked at some point.
"""
import json

from conftest import FAKE_VIN, have_homeassistant, load
from run import skip

api = load("api")

TOKEN = "eyJhbGciOiJIUzI1NiJ9.header.signature"
EMAIL = "owner@example.com"
USER_ID = "8817263412"


def test_secrets_are_removed_entirely():
    out = api.redact({
        "accessToken": TOKEN, "cidpsso_token": TOKEN, "passToken": TOKEN,
        "appSecret": "48d6fff3ea19447bbf6f3ed76a608ff9", "captchaOutput": "x",
    })
    for k, v in out.items():
        assert v == "***redacted***", f"{k} survived as {v!r}"


def test_a_locally_supplied_region_key_pair_is_masked_in_both_passes():
    """A UAE owner's app id and secret live in a local file (#105) and never
    in the entry; should either ever be folded into a log line or a report,
    both passes mask it, under the key spellings a body would use."""
    out = api.redact({"app_id": "FAKEAPPID01", "appId": "FAKEAPPID01",
                      "APP-ID": "FAKEAPPID01", "app_secret": "fakesecret0123",
                      "appSecret": "fakesecret0123"})
    for k, v in out.items():
        assert v == "***redacted***", f"{k} survived as {v!r}"
    diag = load("diagnostics")
    assert {"app_id", "app_secret"} <= diag._REDACT


def test_the_session_exchange_tokens_are_masked_in_both_passes():
    """The original platform's session exchange answers with idToken and
    tcToken beside the access and refresh tokens (#101). Nothing stores
    either; should a log line or a report ever meet one, the first pass masks
    it under any spelling, and the second lists the answer's own two."""
    out = api.redact({"idToken": TOKEN, "id_token": TOKEN, "tcToken": TOKEN,
                      "TC-TOKEN": TOKEN, "expiresIn": 7200})
    assert TOKEN not in str(out), out
    assert out["expiresIn"] == 7200
    diag = load("diagnostics")
    assert {"idToken", "tcToken"} <= diag._REDACT


def test_a_session_user_id_is_masked_in_both_passes():
    """A renewed session's user id (#101) may sit in an entry beside the
    session tokens, and an entry keeps it after going back to a version that
    does not store it. Under a name neither pass knew, the report showed it
    in clear unless the by-value mask happened to catch it, which it does
    only for a user id the report already holds. The first pass shortens it
    like any user id, and the second drops it under both spellings."""
    other = "9917263412"     # not USER_ID, so the by-value mask cannot catch it
    out = api.redact({"session_user_id": other, "sessionUserId": other,
                      "SESSION-USER-ID": other})
    assert other not in str(out), out
    assert set(out.values()) == {"...3412"}, out
    diag = load("diagnostics")
    assert {"session_user_id", "sessionUserId"} <= diag._REDACT
    if not have_homeassistant():
        skip("homeassistant not installed")
    report = diag._clean({"user_id": USER_ID, "session_user_id": other,
                          "sessionUserId": other})
    # The second pass's own mark, not the first pass's shortened tail.
    assert report["session_user_id"] == report["sessionUserId"] == "**REDACTED**", report


def test_a_body_that_names_the_vehicle_token_back_is_masked():
    """The new platform's vehicle token travels in the `x-vin` header, and the
    Scheduled trip read hands the gateway's body on whole to the report. A body
    that named the token back under the header's name, or as xVin / encVin, in
    any case and with any separator, is masked by the first pass; the second
    list holds the three exact spellings. The trip's own fields stay readable."""
    token = "FAKEXVINTOKEN0123456789=="
    body = {"code": 1000, "data": {
        "btActive": True, "bw": "1", "xVin": token, "x-vin": token,
        "X_VIN": token, "encVin": token, "enc_vin": token,
        "list": [{"XVin": token}]}}
    out = api.redact(body)
    assert token not in str(out), out
    assert out["data"]["btActive"] is True and out["data"]["bw"] == "1"
    diag = load("diagnostics")
    assert {"x-vin", "xVin", "encVin"} <= diag._REDACT


def test_identifiers_are_shortened_not_removed():
    out = api.redact({"vin": FAKE_VIN, "userId": USER_ID, "email": EMAIL})
    assert out["vin"] == "...0000", out["vin"]
    assert out["userId"] == "...3412", out["userId"]
    assert FAKE_VIN not in str(out) and USER_ID not in str(out)


def test_redaction_reaches_nested_lists_and_dicts():
    out = api.redact({"data": {"list": [{"vin": FAKE_VIN, "token": TOKEN}]}})
    blob = str(out)
    assert FAKE_VIN not in blob and TOKEN not in blob


def test_pin_field_is_masked_because_it_carries_the_vin():
    # The scheduled-charging body sends the VIN in "pin".
    out = api.redact({"pin": FAKE_VIN})
    assert out["pin"] == "***redacted***"


def test_the_certificate_paths_are_masked_by_both_passes():
    """cert_path, key_path and legacy_cert_paths carry VINs: both redaction
    passes must drop all three so neither is a single point of failure."""
    sample = {
        "cert_path": f"/config/.storage/geely_connect/{FAKE_VIN}/cert.pem",
        "keyPath": f"/config/.storage/geely_connect/{FAKE_VIN}/key.pem",
        "legacy_cert_paths": [{"vin": FAKE_VIN}],
    }
    out = api.redact(sample)
    assert out == {
        "cert_path": "***redacted***",
        "keyPath": "***redacted***",
        "legacy_cert_paths": "***redacted***",
    }, out
    assert FAKE_VIN not in str(out)
    diag = load("diagnostics")
    assert {"cert_path", "key_path", "legacy_cert_paths"} <= diag._REDACT


def test_legacy_vin_records_are_masked_even_by_v161_style_redaction():
    """Rolling back to v1.61.0 leaves an entry with legacy_cert_paths on a build
    whose redaction lists do not know that key. Storing [{"vin": "<old>"}]
    ensures redaction knowing only "vin" still masks every stored legacy VIN."""
    from unittest.mock import patch
    sample = {"legacy_cert_paths": [{"vin": FAKE_VIN}]}
    v161_secret_keys = api._SECRET_KEYS - {"legacycertpaths"}
    with patch.object(api, "_SECRET_KEYS", v161_secret_keys):
        out = api.redact(sample)
    assert out == {"legacy_cert_paths": [{"vin": f"...{FAKE_VIN[-4:]}"}]}, out
    assert FAKE_VIN not in str(out)
    if have_homeassistant():
        diag = load("diagnostics")
        ha_out = diag.async_redact_data(sample, {"vin"})
        assert ha_out == {"legacy_cert_paths": [{"vin": "**REDACTED**"}]}, ha_out
        assert FAKE_VIN not in str(ha_out)


def test_the_login_account_and_an_authorization_header_are_covered():
    """The login bodies spell the email "account", and the new platform's HF
    JWT travels in an Authorization header; a failure body or a header dump
    folded into a log must not print either."""
    out = api.redact({"account": EMAIL, "Authorization": TOKEN})
    assert out["account"] == "....com", out
    assert out["Authorization"] == "***redacted***", out
    assert EMAIL not in str(out) and TOKEN not in str(out)


def test_zeekr_platform_secrets_are_masked_but_the_expiry_stays_readable():
    # Forward-support for the new EM platform (#33): the entry stores the
    # account password and three session tokens - one of which (the HF JWT)
    # authorises control, not just status - so a diagnostics download must
    # never surface them. The HF expiry is a timestamp and must stay visible.
    out = api.redact({
        "zeekr_access_token": TOKEN, "zeekr_refresh_token": TOKEN,
        "zeekr_hf_token": TOKEN, "zeekr_password": "MyReal-Passw0rd!",
        # The per-vehicle x-vin token: with a session it addresses AND controls
        # the car, so it is a capability secret and must be masked like the rest.
        "zeekr_enc_vin": "b2FzZGtqYXNkb2lqYXNkb2lqYXNkMTIzNDU2Nzg=",
        "zeekr_hf_expiry": 1786000000, "platform": "zeekr",
    })
    for k in ("zeekr_access_token", "zeekr_refresh_token", "zeekr_hf_token",
              "zeekr_password", "zeekr_enc_vin"):
        assert out[k] == "***redacted***", f"{k} survived as {out[k]!r}"
    assert TOKEN not in json.dumps(out)
    assert "b2FzZGtq" not in json.dumps(out), "the x-vin token leaked"
    assert out["zeekr_hf_expiry"] == 1786000000  # not a secret
    assert out["platform"] == "zeekr"


def test_control_parameter_names_stay_readable():
    # "key" is a secret in provisioning but a parameter NAME in control calls.
    # Masking it made the command logs useless, which is a real regression.
    out = api.redact([{"key": "operation", "value": "1"},
                      {"key": "rcs.restart", "value": "1"}])
    assert out[0]["key"] == "operation"
    assert out[1]["key"] == "rcs.restart"


def test_key_holding_pem_material_is_still_masked():
    pem = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkq\n-----END PRIVATE KEY-----"
    assert api.redact({"key": pem})["key"] == "***redacted***"
    assert api.redact({"key": "A" * 64})["key"] == "***redacted***"


def test_redact_does_not_mutate_its_input():
    src = {"vin": FAKE_VIN, "nested": {"token": TOKEN}}
    api.redact(src)
    assert src["vin"] == FAKE_VIN
    assert src["nested"]["token"] == TOKEN


def test_redact_survives_odd_shapes():
    for value in (None, "", [], {}, 0, {1: "x", None: "y"}):
        api.redact(value)          # must not raise


def test_vin_is_masked_in_urls_and_storage_paths():
    # GeelyAuthError text is shown on Home Assistant's re-auth card, so a VIN
    # inside a request path was on screen, not just in the log.
    for path in (
        f"/remote-control/vehicle/telematics/{FAKE_VIN}",
        f"/charge-server/ecarx_charge_set/{FAKE_VIN}?bizType=6",
        f"/config/.storage/geely_connect/{FAKE_VIN}/key.pem",
        f"C:/ha/.storage/geely_connect/{FAKE_VIN}/server_pins.json",
    ):
        masked = api.mask_path(path)
        assert FAKE_VIN not in masked, masked
        assert "...0000" in masked, masked


def test_mask_path_keeps_real_path_components_readable():
    masked = api.mask_path(f"/config/.storage/geely_connect/{FAKE_VIN}/server_pins.json")
    for part in ("geely_connect", "server_pins.json", ".storage"):
        assert part in masked, f"{part} was mangled: {masked}"


def test_every_secret_key_list_entry_is_normalised():
    # redact() compares against lowercased, separator-free keys. An entry with
    # an underscore or a capital would silently never match.
    for k in api._SECRET_KEYS | api._IDENTIFYING_KEYS:
        assert k == k.lower().replace("_", "").replace("-", ""), k


# ------------------------------------- the {key, value} parameter pair shape ---
# serviceParameters carry the field name as a *value*, so matching on key names
# never sees it. fire_control prints this shape at WARNING level and the command
# trail stores it in the diagnostics report, so a secret passed as a parameter
# used to reach both. It is the same class of miss that let the VIN out through
# the scheduled-charging `pin` field.

def test_a_secret_passed_as_a_parameter_pair_is_masked():
    got = api.redact([{"key": "sessionId", "value": TOKEN},
                      {"key": "accessToken", "value": TOKEN}])
    assert TOKEN not in json.dumps(got), got
    assert all(p["value"] == "***redacted***" for p in got), got


def test_a_vin_passed_as_a_parameter_pair_keeps_only_its_tail():
    got = api.redact([{"key": "vin", "value": FAKE_VIN}])
    assert got[0]["value"] == f"...{FAKE_VIN[-4:]}"


def test_a_vin_under_each_spelling_a_vehicle_record_uses_keeps_only_its_tail():
    """zeekr_client.vehicle_vin() reads a vehicle record's VIN under
    vehicleVin, vinCode and tboxVin as well as vin, and redact() knew only
    the last: a record quoted under another spelling - another car in the
    same garage, which no value pass knows - kept its whole VIN. Both
    passes of a report know all five spellings vehicle_vin() reads."""
    for k in ("VIN", "vehicleVin", "vinCode", "tboxVin"):
        got = api.redact({k: FAKE_VIN, "nickname": "car"})
        assert got == {k: f"...{FAKE_VIN[-4:]}", "nickname": "car"}, got
    if have_homeassistant():
        diag = load("diagnostics")
        assert {"vin", "VIN", "vehicleVin", "vinCode", "tboxVin"} <= diag._REDACT


def test_ordinary_control_parameters_stay_completely_readable():
    """The trail and the log are worthless if every parameter is stars. These
    are the real ones from the AVD captures."""
    params = [{"key": "rce.conditioner", "value": "1"},
              {"key": "rce.temp", "value": "15.5"},
              {"key": "rce.heat", "value": "front-left"},
              {"key": "operation", "value": "4"},
              {"key": "door", "value": "all"}]
    assert api.redact(params) == params


def test_key_material_under_the_key_field_is_still_caught():
    """The pair rule must not become a way in: a long blob under `key` is
    credential material, not a parameter name, and the older rule handles it."""
    got = api.redact({"key": "-----BEGIN PRIVATE KEY-----AAAA", "value": "x"})
    assert got["key"] == "***redacted***"
    assert "BEGIN PRIVATE KEY" not in json.dumps(got)


def test_a_pair_shaped_dict_with_extra_fields_is_still_handled():
    """The command trail stores notes alongside the pair, so the rule cannot
    depend on the dict holding exactly two items."""
    got = api.redact({"key": "sessionId", "value": TOKEN, "note": "probe"})
    assert got["value"] == "***redacted***" and got["note"] == "probe"


# ----------------------------------------------- the two passes, key by key ---
# A report runs two passes over the entry so that neither has to be the one
# that is right. That holds only while EACH of them, alone, masks every
# sensitive key an entry stores, and nothing checked it: the two lists were
# compared by eye, which is how cert_path and key_path sat on the literal list
# alone until the first pass was found letting them through.

# Every key a config entry stores, sorted by whether a report may show it. A
# new CONF_* constant fails the first test below until it is put on one side,
# and one put on the hiding side fails the next two until both passes mask it.
_A_REPORT_MAY_SHOW = {
    "country_code", "region", "platform", "zeekr_region",
    "zeekr_hf_expiry",        # a timestamp, kept readable on purpose
    "store_password",         # the yes/no choice, not the password
    "vehicle_nickname", "vehicle_series", "vehicle_model_code",
    "vehicle_color", "vehicle_power_type",
    "pressure_unit", "poll_mode", "full_exposure",
    "battery_capacity_kwh", "exterior_temp_offset",
    "beta_features", "proximity_since",       # a yes, and when it was
    "session_renewal", "commands_in_turn",
}
_A_REPORT_MUST_HIDE = {
    "email", "user_id", "vin", "device_id", "device_idfa", "device_idfv",
    "cert_path", "key_path", "legacy_cert_paths", "cidpsso_token",
    "access_token", "refresh_token",          # the session pair (#101)
    "session_user_id",                        # and whom it was issued to
    "zeekr_access_token", "zeekr_refresh_token", "zeekr_hf_token",
    "zeekr_password", "zeekr_enc_vin", "proximity_phones", "proximity_bluetooth",
}
# The report's literal list also drops coordinates, which redact() has never
# masked; they are left out of the comparison between the two.
_COORDINATE_KEYS = {"latitude", "longitude", "lat", "lon", "lng"}
_MARK = "MARK0123456789abcdef"


def test_every_config_entry_key_is_sorted_into_show_or_hide():
    const = load("const")
    stored = {v for k, v in vars(const).items()
              if k.startswith("CONF_") and isinstance(v, str)}
    assert not _A_REPORT_MAY_SHOW & _A_REPORT_MUST_HIDE
    unsorted = stored - _A_REPORT_MAY_SHOW - _A_REPORT_MUST_HIDE
    assert not unsorted, (
        f"{sorted(unsorted)}: decide whether a diagnostics report may show it; "
        "if not, add it to api._SECRET_KEYS (or _IDENTIFYING_KEYS) AND to "
        "diagnostics._REDACT")
    gone = (_A_REPORT_MAY_SHOW | _A_REPORT_MUST_HIDE) - stored
    assert not gone, f"{sorted(gone)} is no longer a config key; drop it here"


def test_the_first_pass_alone_masks_every_sensitive_entry_key():
    out = api.redact({k: _MARK for k in _A_REPORT_MUST_HIDE})
    for k in sorted(_A_REPORT_MUST_HIDE):
        assert _MARK not in str(out[k]), f"redact() lets {k} through"
    # ...and nothing a report is meant to show is eaten along the way.
    shown = {k: _MARK for k in _A_REPORT_MAY_SHOW}
    assert api.redact(shown) == shown


def test_the_literal_list_alone_masks_every_sensitive_entry_key():
    if not have_homeassistant():
        skip("homeassistant not installed")
    diag = load("diagnostics")
    out = diag.async_redact_data({k: _MARK for k in _A_REPORT_MUST_HIDE},
                                 diag._REDACT)
    for k in sorted(_A_REPORT_MUST_HIDE):
        assert _MARK not in str(out[k]), f"diagnostics._REDACT lets {k} through"
    assert not _A_REPORT_MAY_SHOW & diag._REDACT


def test_whatever_the_literal_list_names_the_first_pass_masks_as_well():
    """The literal list matches exact spellings, so a key on it alone is one
    capital letter away from a leak. Everything it names, coordinates aside,
    must also be on the normalised lists."""
    if not have_homeassistant():
        skip("homeassistant not installed")
    diag = load("diagnostics")
    assert _COORDINATE_KEYS <= diag._REDACT
    names = diag._REDACT - _COORDINATE_KEYS
    out = api.redact({k: _MARK for k in names})
    for k in sorted(names):
        assert _MARK not in str(out[k]), f"{k} is on diagnostics._REDACT only"
