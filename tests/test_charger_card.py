"""The optional home charger panel, with a mocked hass only.

The panel lives in geely-card-charger.js and is asked for only when a card's
config has `charger:`. These cases check config parsing, that a card without
`charger:` never asks for the file, and that Start / Stop use the cards'
two-tap confirmation. No Home Assistant service is called for real.
"""
import json
import os
import subprocess

from conftest import PKG

CARD = os.path.join(PKG, "geely-card.js")
CHARGER = os.path.join(PKG, "geely-card-charger.js")


def _source(path):
    return open(path, encoding="utf-8").read()


def _parse(config):
    src = _source(CHARGER)
    start = src.index("const KEYS")
    end = src.index("const stateOf")
    script = src[start:end] + f"\nconsole.log(JSON.stringify(parse({json.dumps(config)})));"
    got = subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)
    return json.loads(got.stdout)


def test_charger_config_is_read_only_from_charger():
    assert _parse({}) is None
    assert _parse({"charger": False}) is None
    assert _parse({"charger_switch": "switch.wallbox"}) is None
    got = _parse({"charger": {
        "switch": "switch.wallbox", "status": "sensor.wallbox_status",
        "power": "sensor.wallbox_power", "energy": "sensor.wallbox_energy",
        "current": "number.wallbox_current",
    }})
    assert got == {
        "switch": "switch.wallbox", "status": "sensor.wallbox_status",
        "power": "sensor.wallbox_power", "energy": "sensor.wallbox_energy",
    }
    assert _parse({"charger": {"switch": "not an id"}}) is None


def test_the_charger_file_has_no_detection_or_current_control():
    src = _source(CHARGER) + _source(CARD)
    for word in ("detectCharger", "chargerStatusKind", "charger_current", "CHARGER_PLATFORMS"):
        assert word not in src, word
    assert "formatEntityState" in _source(CHARGER)
    assert "geely-card-charger.js" in _source(CARD)


def test_the_charger_file_parses_where_the_cards_do():
    import re
    for number, line in enumerate(_source(CHARGER).split("\n"), 1):
        assert not re.search(r"\?\.(?!\d)|\?\?", line), (number, line.strip())


_WALLBOX = """
window.addWallbox = (hass, status, power, energy, sw) => {
  const put = (id, state, attrs = {}) => { hass.states[id] = { entity_id: id, state, attributes: attrs }; };
  put("switch.wallbox", sw || "off");
  put("sensor.wallbox_status", status);
  put("sensor.wallbox_power", String(power), { unit_of_measurement: "kW", device_class: "power" });
  put("sensor.wallbox_energy", String(energy), { unit_of_measurement: "kWh", device_class: "energy" });
  hass.callService = (d, s, data) => { hass.serviceCalls.push([d, s, data]); return Promise.resolve(); };
  hass.formatEntityState = (st) => `HA:${st.state}`;
  return hass;
};
window.chargerConfig = {
  switch: "switch.wallbox", status: "sensor.wallbox_status",
  power: "sensor.wallbox_power", energy: "sensor.wallbox_energy",
};
window.readyCharger = async (el) => {
  const until = Date.now() + 2000;
  while (!el.shadowRoot.querySelector("[data-charger]") && Date.now() < until) {
    await new Promise((ok) => setTimeout(ok, 20));
  }
};
"""


def _page(script):
    """Load the card the way the other browser cases do, and serve the charger file."""
    from test_cards_in_a_browser import _HASS_FACTORY, _source as card_source
    from run import skip
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        skip("playwright not installed")
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True)
    except Exception as e:
        pw.stop()
        skip(f"chromium unavailable: {str(e)[:60]}")
    try:
        page = browser.new_page()
        asked = []
        page.route("**/geely-card-charger.js*", lambda route: (
            asked.append(route.request.url),
            route.fulfill(status=200, content_type="text/javascript", body=_source(CHARGER)),
        ))
        page.set_content("<!DOCTYPE html><html><head><meta charset='utf-8'>"
                         "<script src='http://ha.test/geely_connect/geely-card.js?v=9.9.9&m=1'></script>"
                         "</head><body></body></html>")
        # The tag above is not fetched: the card is injected, as the other cases do.
        page.add_script_tag(content=_HASS_FACTORY)
        page.add_script_tag(content=card_source(CARD))
        page.add_script_tag(content=_WALLBOX)
        page.wait_for_function("() => window.mkHass && !!customElements.get('geely-card-compact')")
        value = page.evaluate(script)
        return value, asked
    finally:
        browser.close()
        pw.stop()


def test_a_card_without_charger_does_not_ask_for_the_file():
    got, asked = _page("""async () => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = addWallbox(window.mkHass({}), "Available", 0, 0, "off");
        await new Promise((ok) => setTimeout(ok, 200));
        return !!el.shadowRoot.querySelector("[data-charger]");
    }""")
    assert got is False
    assert asked == []


def test_the_panel_shows_home_assistant_state_and_does_not_start_on_render():
    got, asked = _page("""async () => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({ charger: chargerConfig });
        const hass = addWallbox(window.mkHass({}), "ready_to_charge", 0, 0, "off");
        el.hass = hass;
        await readyCharger(el);
        const panel = el.shadowRoot.querySelector("[data-charger]");
        return {
          text: panel && panel.textContent.replace(/\\s+/g, " ").trim(),
          calls: hass.serviceCalls.slice(),
          asked: true,
        };
    }""")
    assert "Home charger" in got["text"]
    assert "HA:ready_to_charge" in got["text"]
    assert "HA:0" in got["text"]
    assert got["calls"] == []
    assert asked, "charger: set must ask for the panel's file"


def test_start_needs_a_second_tap_after_the_confirm_gap():
    got, _asked = _page("""async () => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({ charger: chargerConfig });
        const hass = addWallbox(window.mkHass({}), "Available", 0, 0, "off");
        el.hass = hass;
        await readyCharger(el);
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
