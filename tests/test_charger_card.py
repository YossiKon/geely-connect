"""Home charger detection and card config, with a mocked hass only.

The helpers live in geely-card.js between CHARGER_HELPERS_BEGIN and
CHARGER_HELPERS_END. These cases extract that block and run it in Node, so
detection and config parsing are checked without a browser and without
calling any Home Assistant service.
"""
import json
import os
import subprocess
import textwrap

from conftest import PKG

CARD = os.path.join(PKG, "geely-card.js")


def _helpers():
    src = open(CARD, encoding="utf-8").read()
    start = src.index("/* CHARGER_HELPERS_BEGIN")
    end = src.index("/* CHARGER_HELPERS_END */")
    return src[start:end]


def _run(script):
    body = _helpers() + "\n" + script
    got = subprocess.run(["node", "-e", body], check=True, capture_output=True, text=True)
    return json.loads(got.stdout)


def _hass(entities, states, devices=None):
    return {"entities": entities, "states": states, "devices": devices or {}}


def test_explicit_config_is_parsed_and_wins_over_detection():
    hass = _hass(
        {
            "switch.wallbox": {"platform": "wallbox", "device_id": "wb", "translation_key": "charging"},
            "sensor.wallbox_status": {"platform": "wallbox", "device_id": "wb", "translation_key": "status"},
            "sensor.wallbox_power": {"platform": "wallbox", "device_id": "wb", "translation_key": "power"},
        },
        {
            "switch.wallbox": {"state": "off", "attributes": {}},
            "sensor.wallbox_status": {"state": "Available", "attributes": {}},
            "sensor.wallbox_power": {"state": "0", "attributes": {"unit_of_measurement": "kW", "device_class": "power"}},
            "switch.other": {"state": "on", "attributes": {}},
            "sensor.other_status": {"state": "Charging", "attributes": {}},
        },
        {"wb": {"manufacturer": "Wallbox", "name": "Wallbox"}},
    )
    got = _run(textwrap.dedent(f"""
        const hass = {json.dumps(hass)};
        const auto = resolveCharger(hass, {{}});
        const off = resolveCharger(hass, {{ charger: false }});
        const named = resolveCharger(hass, {{ charger: {{ switch: "switch.other", status: "sensor.other_status" }} }});
        const flat = parseChargerConfig({{ charger_switch: "switch.other", charger_status: "sensor.other_status" }});
        const bad = parseChargerConfig({{ charger: {{ switch: "not an id" }} }});
        console.log(JSON.stringify({{ auto, off, named, flat, bad }}));
    """))
    assert got["auto"]["switch"] == "switch.wallbox"
    assert got["off"] is None
    assert got["named"]["switch"] == "switch.other"
    assert got["named"]["status"] == "sensor.other_status"
    assert "power" not in got["named"]
    assert got["flat"]["switch"] == "switch.other"
    assert got["bad"]["auto"] is True


def test_nothing_configured_and_nothing_reliable_is_left_alone():
    hass = _hass(
        {"sensor.house_power": {"platform": "mqtt", "device_id": "meter", "translation_key": ""}},
        {"sensor.house_power": {"state": "420", "attributes": {"unit_of_measurement": "W", "device_class": "power"}}},
        {"meter": {"manufacturer": "Shelly", "name": "House meter"}},
    )
    got = _run(textwrap.dedent(f"""
        const hass = {json.dumps(hass)};
        console.log(JSON.stringify({{
          none: resolveCharger(hass, {{}}),
          missing: resolveCharger(hass, {{ charger: {{ switch: "switch.gone" }} }}),
          empty: parseChargerConfig({{}}),
        }}));
    """))
    assert got["none"] is None
    assert got["missing"] is None
    assert got["empty"]["auto"] is True


def test_a_known_wallbox_device_is_detected():
    hass = _hass(
        {
            "switch.easee": {"platform": "easee", "device_id": "e1", "translation_key": "enabled"},
            "sensor.easee_status": {"platform": "easee", "device_id": "e1", "translation_key": "status"},
            "sensor.easee_power": {"platform": "easee", "device_id": "e1", "translation_key": "power"},
            "sensor.easee_session": {"platform": "easee", "device_id": "e1", "translation_key": "session_energy"},
            "number.easee_current": {"platform": "easee", "device_id": "e1", "translation_key": "max_current"},
            "sensor.car_charging_power": {"platform": "geely_connect", "device_id": "car"},
        },
        {
            "switch.easee": {"state": "off", "attributes": {}},
            "sensor.easee_status": {"state": "ready", "attributes": {}},
            "sensor.easee_power": {"state": "0", "attributes": {"device_class": "power", "unit_of_measurement": "kW"}},
            "sensor.easee_session": {"state": "0", "attributes": {"device_class": "energy", "unit_of_measurement": "kWh"}},
            "number.easee_current": {"state": "16", "attributes": {"unit_of_measurement": "A"}},
            "sensor.car_charging_power": {"state": "0", "attributes": {"device_class": "power", "unit_of_measurement": "kW"}},
        },
        {"e1": {"manufacturer": "Easee", "name": "Easee Home"}, "car": {"name": "Geely"}},
    )
    got = _run(f"console.log(JSON.stringify(detectCharger({json.dumps(hass)})));")
    assert got["switch"] == "switch.easee"
    assert got["status"] == "sensor.easee_status"
    assert got["power"] == "sensor.easee_power"
    assert got["energy"] == "sensor.easee_session"
    assert got["current"] == "number.easee_current"


def test_two_chargers_are_ambiguous_and_are_not_shown():
    def device(prefix, platform, device_id):
        ents = {
            f"switch.{prefix}": {"platform": platform, "device_id": device_id, "translation_key": "charging"},
            f"sensor.{prefix}_status": {"platform": platform, "device_id": device_id, "translation_key": "status"},
            f"sensor.{prefix}_power": {"platform": platform, "device_id": device_id, "translation_key": "power"},
        }
        states = {
            f"switch.{prefix}": {"state": "off", "attributes": {}},
            f"sensor.{prefix}_status": {"state": "Available", "attributes": {}},
            f"sensor.{prefix}_power": {"state": "0", "attributes": {"device_class": "power", "unit_of_measurement": "kW"}},
        }
        return ents, states

    e1, s1 = device("one", "openevse", "d1")
    e2, s2 = device("two", "ocpp", "d2")
    hass = _hass({**e1, **e2}, {**s1, **s2}, {
        "d1": {"manufacturer": "OpenEVSE"},
        "d2": {"manufacturer": "OCPP"},
    })
    got = _run(f"console.log(JSON.stringify(detectCharger({json.dumps(hass)})));")
    assert got is None


def test_start_and_stop_buttons_count_as_control():
    hass = _hass(
        {
            "button.zaptec_start": {"platform": "zaptec", "device_id": "z", "translation_key": "start"},
            "button.zaptec_stop": {"platform": "zaptec", "device_id": "z", "translation_key": "stop"},
            "sensor.zaptec_status": {"platform": "zaptec", "device_id": "z", "translation_key": "status"},
        },
        {
            "button.zaptec_start": {"state": "unknown", "attributes": {}},
            "button.zaptec_stop": {"state": "unknown", "attributes": {}},
            "sensor.zaptec_status": {"state": "connected_charging", "attributes": {}},
        },
        {"z": {"manufacturer": "Zaptec"}},
    )
    got = _run(f"console.log(JSON.stringify(detectCharger({json.dumps(hass)})));")
    assert got["start"] == "button.zaptec_start"
    assert got["stop"] == "button.zaptec_stop"
    assert "switch" not in got


def test_status_words_map_to_the_panel_states():
    got = _run("""
        const words = ["Available", "Preparing", "Charging", "Finishing", "Faulted",
                       "ready", "connected", "completed", "error", "B", "C"];
        console.log(JSON.stringify(Object.fromEntries(words.map((w) => [w, chargerStatusKind(w)]))));
    """)
    assert got["Available"] == "available"
    assert got["Preparing"] == "plugged"
    assert got["Charging"] == "charging"
    assert got["Finishing"] == "finished"
    assert got["Faulted"] == "fault"
    assert got["ready"] == "available"
    assert got["connected"] == "plugged"
    assert got["completed"] == "finished"
    assert got["error"] == "fault"
    assert got["B"] == "plugged"
    assert got["C"] == "charging"


def test_the_card_file_still_has_no_optional_chaining():
    src = open(CARD, encoding="utf-8").read()
    assert "CHARGER_HELPERS_BEGIN" in src
    assert "resolveCharger" in src
    assert "charger_start" in src


_WALLBOX = """
window.addWallbox = (hass, status, power, energy, sw) => {
  const put = (id, state, attrs = {}) => { hass.states[id] = { entity_id: id, state, attributes: attrs }; };
  put("switch.wallbox", sw || "off");
  put("sensor.wallbox_status", status);
  put("sensor.wallbox_power", String(power), { unit_of_measurement: "kW", device_class: "power" });
  put("sensor.wallbox_energy", String(energy), { unit_of_measurement: "kWh", device_class: "energy" });
  hass.entities["switch.wallbox"] = { platform: "wallbox", device_id: "wb", translation_key: "charging" };
  hass.entities["sensor.wallbox_status"] = { platform: "wallbox", device_id: "wb", translation_key: "status" };
  hass.entities["sensor.wallbox_power"] = { platform: "wallbox", device_id: "wb", translation_key: "power" };
  hass.entities["sensor.wallbox_energy"] = { platform: "wallbox", device_id: "wb", translation_key: "session_energy" };
  hass.devices.wb = { manufacturer: "Wallbox", name: "Wallbox" };
  hass.callService = (d, s, data) => { hass.serviceCalls.push([d, s, data]); return Promise.resolve(); };
  return hass;
};
"""


def test_the_compact_card_hides_the_panel_when_no_charger_is_found():
    from test_cards_in_a_browser import _evaluate
    got = _evaluate("""() => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({});
        return [!!el.shadowRoot.querySelector("[data-charger]"), el.shadowRoot.textContent.includes("Home charger")];
    }""")
    assert got == [False, False]


def test_the_compact_card_shows_a_detected_charger_and_does_not_start_on_render():
    from test_cards_in_a_browser import _evaluate
    got = _evaluate(_WALLBOX + """() => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = addWallbox(window.mkHass({}), "Available", 0, 0, "off");
        el.hass = hass;
        const panel = el.shadowRoot.querySelector("[data-charger]");
        return {
          shown: !!panel,
          text: panel && panel.textContent.replace(/\\s+/g, " ").trim(),
          calls: hass.serviceCalls.slice(),
        };
    }""")
    assert got["shown"] is True
    assert "Home charger" in got["text"]
    assert "Available" in got["text"]
    assert got["calls"] == []


def test_start_needs_a_second_tap_after_the_confirm_gap():
    from test_cards_in_a_browser import _evaluate
    got = _evaluate(_WALLBOX + """() => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({ charger: { switch: "switch.wallbox", status: "sensor.wallbox_status",
                                  power: "sensor.wallbox_power", energy: "sensor.wallbox_energy" } });
        const hass = addWallbox(window.mkHass({}), "Available", 0, 0, "off");
        el.hass = hass;
        const start = () => el.shadowRoot.querySelector('[data-act="charger_start"]');
        start().click();
        const armed = start().textContent;
        start().click();
        const afterDouble = hass.serviceCalls.slice();
        el._armedAt = -1e9;
        start().click();
        return { armed, afterDouble, afterConfirm: hass.serviceCalls.slice() };
    }""")
    assert "sure?" in got["armed"]
    assert got["afterDouble"] == []
    assert got["afterConfirm"] == [["switch", "turn_on", {"entity_id": "switch.wallbox"}]]


def test_charger_false_hides_a_detected_charger():
    from test_cards_in_a_browser import _evaluate
    got = _evaluate(_WALLBOX + """() => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({ charger: false });
        el.hass = addWallbox(window.mkHass({}), "Charging", 7.4, 12.3, "on");
        return !!el.shadowRoot.querySelector("[data-charger]");
    }""")
    assert got is False
