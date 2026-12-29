"""Translating the new platform's capability catalogue into the old shape.

Rows here are copied from a real catalogue (Geely EX2, 74 rows, 2026-08-28).
The vendor ships a `functionName` label with every row, which is what makes
the service-shaped codes readable at all:

    C_RDU_2_2  远程解锁-控制设备_后备箱   remote unlock, control device: tailgate
    C_RWS_1    远程一键透气_远程车窗微开  one-touch ventilate: window slightly open
    C_PAA_6    …PAA是否支持方向盘加热     steering-wheel heating supported
"""
from __future__ import annotations

from conftest import load

adapter = load("zeekr_adapter")
capabilities = load("capabilities")


def _row(code, use="Y", category="remote_control", param=None):
    return {"functionCategory": category, "functionCode": code,
            "functionName": "", "paramCode": param, "paramName": None,
            "paramValueCode": None, "paramValueName": None,
            "paramValueUse": use, "logicSymbol": None, "dataType": None}


REAL = [
    _row("remote_climate_control", param="control_device"),
    _row("remote_control_lock_2", param="control_device"),
    _row("remote_control_unlock_2", param="control_device"),
    _row("remote_charge_2", param="battery_type"),
    _row("remote_window_ventilate"),
    _row("parking_comfortable_2"),
    _row("honk_flash"),
    _row("C_RDU_2_1"), _row("C_RDU_2_2"), _row("C_RDU_2_3"),
    _row("C_RWS_1"), _row("C_RWS_1_5"),
    _row("C_PAA_1"), _row("C_PAA_5_1"), _row("C_PAA_5_2"),
    _row("C_PAA_6"), _row("C_PAA_9", use="1,2,3"),
    _row("C_RHL_1"), _row("C_RHL_2"), _row("C_RHL_3"),
    _row("V_RVS_8", category="remote_vehicle_status"),
    _row("V_RVS_8_1", category="remote_vehicle_status"),
    _row("sunroof_automatic_close", category="message_box",
         param="notification_method"),
]


def _view(rows):
    return capabilities.parse(adapter.translate_capabilities(rows))


def test_the_features_this_car_has_survive_translation():
    view = _view(REAL)
    for flag in ("ac.enabled", "defrost.enabled", "charging.enabled",
                 "find_car.enabled", "lock.enabled", "unlock.enabled",
                 "tailgate.enabled", "window_vent.enabled", "windows.enabled",
                 "seat.heat.enabled", "steering_wheel_heat.enabled",
                 "parking_comfort.enabled"):
        assert view.get(flag) is True, f"{flag} was lost in translation"


def test_seat_positions_and_unlock_targets_come_from_the_codes():
    view = _view(REAL)
    assert view["seat.heat.positions"] == ["front-left", "front-right"]
    assert set(view["unlock.targets"]) == {"door", "trunk", "hood"}


def test_a_notification_row_is_not_a_feature():
    """`sunroof_automatic_close` is a message_box preference, not a sunroof."""
    view = _view(REAL)
    assert "sunroof.enabled" not in view
    assert "sunshade.enabled" not in view


def test_defrost_is_asserted_because_the_service_cannot_be_asked():
    """The climate entry is labelled 空调服务不区分命令 - the AC service does
    not distinguish commands - so the catalogue cannot say whether defrost
    exists. Asserting it keeps a working control; reading the silence as "no
    defrost" would remove one."""
    view = _view([_row("remote_climate_control")])
    assert view.get("defrost.enabled") is True
    assert view.get("ac.enabled") is True


def test_disabled_rows_do_not_enable_anything():
    for flag in ("N", "0", "", "false"):
        rows = [_row("remote_charge_2", use=flag), _row("honk_flash", use=flag)]
        assert adapter.translate_capabilities(rows) == []


def test_a_row_with_no_enable_flag_at_all_enables_nothing():
    """`paramValueUse` is absent on some rows rather than "N" - a missing flag
    is not an enabled feature."""
    row = _row("honk_flash")
    row["paramValueUse"] = None
    assert adapter.translate_capabilities([row]) == []


def test_an_empty_or_unknown_catalogue_stays_permissive():
    """Returning [] makes capabilities.py fall back to the all-features view,
    so a car whose catalogue we cannot read keeps every entity it has today."""
    assert adapter.translate_capabilities([]) == []
    assert adapter.translate_capabilities([_row("some_code_we_have_never_seen")]) == []


def test_a_roof_a_shade_and_seat_vents_go_by_the_vendors_words():
    """No car read here has one, so their codes are not known (#63). A label that
    names one keeps it, also on a series that is known not to have it; the label
    of a notification or of a row that is off names nothing."""
    flags = {"远程天窗控制": "sunroof.enabled", "远程遮阳控制": "sunshade.enabled",
             "PAA座椅通风_1": "seat.vent.enabled"}
    for label, flag in flags.items():
        for kw, there in (({}, True), ({"use": "N"}, False),
                          ({"category": "message_box"}, False)):
            row = {**_row("C_NEW", **kw), "functionName": label}
            out = capabilities.parse(adapter.translate_capabilities([*REAL, row]), "E22H-GP")
            assert {f: out[f] for f in flags.values()} == {
                f: there and f == flag for f in flags.values()}, (label, kw)
            assert out.get("seat.vent.positions") == (
                ["front-left", "front-right"] if out["seat.vent.enabled"] else None)


def test_wheel_heat_needs_its_own_code():
    without = _view([_row("remote_climate_control"), _row("C_PAA_5_1")])
    assert "steering_wheel_heat.enabled" not in without
    with_it = _view([_row("remote_climate_control"), _row("C_PAA_6")])
    assert with_it.get("steering_wheel_heat.enabled") is True


def test_no_catalogue_on_this_platform_declares_the_e2_charging_scheme():
    """Plugged In (reported) is built where the catalogue declares the E2's
    charging scheme (`charging.code_3_is_plugged`), and on this platform's
    token route `isPluggedIn` read false through a real charge (#88). The gate
    holds there because the translation emits no `remote_charge_1` row.

    An enabled `remote_charge_2` would hide one - the parser reads the EX5's
    scheme first - so none is in these rows: each code the table knows on its
    own and beside a stray `remote_charge_1` row, and all of them at once."""
    codes = [c for c in (*adapter._CAPABILITY_CODES, *adapter._SEAT_HEAT_POSITIONS,
                         adapter._WHEEL_HEAT_CODE, "C_RDU_2_1")
             if c != "remote_charge_2"]
    stray = _row("remote_charge_1")
    cases = [[stray], [_row(c) for c in codes], [*(_row(c) for c in codes), stray]]
    cases += [[_row(c)] for c in codes] + [[_row(c), stray] for c in codes]
    for rows in cases:
        assert "charging.code_3_is_plugged" not in _view(rows), rows
        out = adapter.translate_capabilities(rows)
        assert "remote_charge_1" not in {e.get("functionId") for e in out}, rows
    # And on every path, codes nobody has seen included: the adapter never
    # names the row at all.
    import io
    import os
    from conftest import PKG
    src = io.open(os.path.join(PKG, "zeekr_adapter.py"), encoding="utf-8").read()
    assert "remote_charge_1" not in src, \
        "a token-served car would build Plugged In (reported) from that row (#88)"
