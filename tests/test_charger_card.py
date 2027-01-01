"""The home charger's panel (#146): geely-card-charger.js, which geely-card.js
asks for when a card that has the panel is given `charger:`. Drawn and pressed in
a browser against a made-up wallbox; no service is called for real.
"""
import os
import re

from conftest import PKG
from test_card_3d import _browse
from test_cards_in_a_browser import _source

ALL = {"switch": "switch.wallbox", "status": "sensor.wallbox_status",
       "power": "sensor.wallbox_power", "energy": "sensor.wallbox_energy"}
CARDS = ["geely-card", "geely-card-compact", "geely-card-top", "geely-card-3d"]

_WALLBOX = """
window.house = (more = {}) => {
  const hass = window.mkHass(more.car || {});
  const put = (id, state, attrs = {}) => { hass.states[id] = { entity_id: id, state, attributes: attrs }; };
  put("switch.wallbox", "off"); put("switch.other", "off");
  put("button.start", "unknown"); put("input_button.stop", "unknown"); put("script.start", "off");
  put("sensor.wallbox_status", "ready_to_charge");
  put("sensor.wallbox_power", "7.4", { unit_of_measurement: "kW" });
  put("sensor.wallbox_energy", "12.3", { unit_of_measurement: "kWh" });
  Object.entries(more.states || {}).forEach(([id, state]) => (state === null ? delete hass.states[id] : put(id, state)));
  hass.callService = (d, s, data) => { hass.serviceCalls.push([`${d}.${s}`, data.entity_id]); return Promise.resolve(); };
  hass.formatEntityState = (st) => (st.attributes.unit_of_measurement ? `${st.state} ${st.attributes.unit_of_measurement}` : `HA:${st.state}`);
  return hass;
};
// A card on the page, its panel there or long enough waited for. The 3D card is
// one inside the one that stands for it.
window.show = async (tag, config, more) => {
  document.body.innerHTML = "";
  const el = document.createElement(tag);
  document.body.appendChild(el);
  let hass = window.house(more);
  el.setConfig(config); el.hass = hass;
  const card = () => el._card || el, find = (what) => card().shadowRoot.querySelector(what);
  const panel = () => { const p = card().querySelector("geely-home-charger"); return p && p.assignedSlot && !p.hidden ? p : null; };
  const until = Date.now() + (tag === "geely-card-3d" ? 15000 : config.charger ? 1500 : 200);
  while (!(tag === "geely-card-3d" && (!config.charger || config.hide) ? el._card && find('[data-r="view"]') : panel()) && Date.now() < until)
    await new Promise((ok) => setTimeout(ok, 20));
  const button = (what) => panel() && panel()._buttons[what];
  return window.it = { el, hass, card, find, panel, button,
    words: () => [...panel().shadowRoot.querySelectorAll("b, bdi, button")].filter((n) => !n.closest("[hidden]")).map((n) => n.textContent),
    press: (what, late) => { if (late) panel()._armedAt = -1e9; button(what).click(); },
    set: (states, more = {}) => {
      const all = { ...hass.states };
      Object.entries(states).forEach(([id, state]) => { all[id] = { ...all[id], state }; });
      hass = { ...hass, states: all, ...more }; el.hass = hass;
    } };
};
"""


def _page(script, argument=None, missing=()):
    """What `script` makes of a page with the cards on it, or what it gives when it
    is a function of that page; how often the panel's file was asked for, and what
    the console was told."""
    def run(page, asked):
        said = []
        page.on("console", lambda m: said.append(m.text) if m.type == "warning" else None)
        page.add_script_tag(content=_WALLBOX)
        got = script(page) if callable(script) else page.evaluate(script, argument)
        return got, [a for a in asked if "geely-card-charger.js" in a], said
    return _browse(run, missing=missing)


def test_nothing_of_it_is_loaded_or_looked_at_unless_a_charger_is_named():
    """Not by the cards that have no such panel either, whatever they are given."""
    got, asked, _ = _page("""async (all) => {
        const out = [];
        for (const [tag, config] of [["geely-card", {}], ["geely-card-compact", {}], ["geely-card-top", { charger: false }], ["geely-card-3d", {}],
                                     ["geely-card-3d", { charger: all, hide: ["details"] }],
                                     ["geely-card-strip", { charger: all }], ["geely-card-mini", { charger: all }]]) {
          const { card, find } = await show(tag, config);
          out.push([card().children.length, !!find("slot")]);
        }
        return out;
    }""", ALL)
    assert got == [[0, False]] * 7 and asked == [], (got, asked)


def test_the_panel_says_what_home_assistant_says():
    got, asked, _ = _page("""async ([all, tags]) => {
        const out = {};
        for (const tag of tags) {
          const { words, hass, el } = await show(tag, { charger: all });
          out[tag] = [words(), hass.serviceCalls.length];
          el.setConfig({ charger: all, language: "he" });
          out[tag].push(words()[2]);
        }
        return out;
    }""", [ALL, CARDS])
    assert len(asked) == 1, "one file for all the cards of a page"
    assert list(got) == CARDS
    for tag, (words, calls, hebrew) in got.items():
        assert calls == 0, "nothing is sent as it is drawn"
        assert words == ["Home charger", "HA:ready_to_charge",
                         "Power \u20687.4 kW\u2069 \u00b7 Charged \u206812.3 kWh\u2069", "Start", "Stop"], (tag, words)
        assert re.fullmatch("[\u05d0-\u05ea ]+\u20687.4 kW\u2069 \u00b7 [\u05d0-\u05ea ]+\u206812.3 kWh\u2069", hebrew), (tag, hebrew)


def test_the_readings_are_in_order_from_either_side():
    """As drawn: the name before its number and the number before its unit, also in
    English words on a page that is read from the right."""
    got, _, _ = _page("""async (all) => {
        const out = [];
        for (const [dir, language] of [["ltr", "en"], ["rtl", "fa"], ["rtl", "he"]]) {
          document.documentElement.dir = dir;
          const { panel } = await show("geely-card-compact", { charger: all, language });
          const node = panel()._read.firstChild, text = node.data, at = (word, last) => {
            const r = document.createRange(), i = text.indexOf(word); r.setStart(node, i); r.setEnd(node, i + word.length);
            return r.getBoundingClientRect().left;
          };
          const names = text.match(/[^\\s\\d.\\u2068\\u2069\\u00b7]{3,}/g);
          out.push([names[0], "7.4", "kW", names[1], "12.3", "kWh"].map((w) => at(w)));
        }
        return out;
    }""", ALL)
    (a, n1, u1, b, n2, u2) = got[0]
    assert a < n1 < u1 < b < n2 < u2, got[0]
    (a, n1, u1, b, n2, u2) = got[1]
    assert a < n1 < u1 < b < n2 < u2, got[1]
    (a, n1, u1, b, n2, u2) = got[2]
    assert a > n1 and n1 < u1 and n1 > b > n2 < u2, got[2]


def test_what_a_press_calls():
    """After a second tap, as Unlock: a double tap is none, nor is a held Enter."""
    got, _, _ = _page("""async () => {
        const out = {};
        for (const [name, charger] of Object.entries({
          a_switch: { switch: "switch.wallbox" }, buttons: { start: " Button.start", stop: "input_button.stop" },
          a_script: { start: "script.start" }, both: { switch: "switch.wallbox", start: "button.start" } })) {
          for (const what of ["start", "stop"]) {
            const { hass, press, button } = await show("geely-card-compact", { charger });
            if (button(what).hidden) { out[`${name} ${what}`] = null; continue; }
            press(what);
            const asks = button(what).textContent;
            press(what);
            const held = new KeyboardEvent("keydown", { key: "Enter", repeat: true, bubbles: true, composed: true, cancelable: true });
            const early = [hass.serviceCalls.length, button(what).dispatchEvent(held)];
            press(what, true);
            out[`${name} ${what}`] = [asks, early, button(what).textContent, ...hass.serviceCalls];
          }
        }
        return out;
    }""")
    asks = ["sure?", [0, False]]
    assert got == {
        "a_switch start": [*asks, "Start", ["switch.turn_on", "switch.wallbox"]],
        "a_switch stop": [*asks, "Stop", ["switch.turn_off", "switch.wallbox"]],
        "buttons start": [*asks, "Start", ["button.press", "button.start"]],
        "buttons stop": [*asks, "Stop", ["input_button.press", "input_button.stop"]],
        "a_script start": [*asks, "Start", ["script.turn_on", "script.start"]], "a_script stop": None,
        "both start": [*asks, "Start", ["switch.turn_on", "switch.wallbox"]],
        "both stop": [*asks, "Stop", ["switch.turn_off", "switch.wallbox"]]}


def test_a_tap_waits_three_seconds_for_its_second_one():
    def run(page):
        page.evaluate("async (all) => { await show('geely-card-compact', { charger: all }); it.press('start'); }", ALL)
        page.wait_for_timeout(2000)
        first = page.evaluate("() => it.button('start').textContent")
        page.wait_for_timeout(1600)
        return first, page.evaluate("() => { const said = it.button('start').textContent; it.press('start'); return [said, it.hass.serviceCalls.length]; }")
    got, _, _ = _page(run)
    assert got == ("sure?", ["Start", 0]), got


def test_what_cannot_be_reached_is_greyed_and_not_sent():
    """Home Assistant drops a command to an entity that is missing or unavailable
    without a word, so a press would seem to have worked."""
    got, _, _ = _page("""async (all) => {
        const out = [];
        for (const state of [null, "unavailable", "off"]) {
          const { hass, press, button, panel } = await show("geely-card-compact", { charger: all }, { states: { "switch.wallbox": state } });
          const grey = button("start").disabled;
          press("start"); press("start", true);
          panel()._press("start", 1); panel()._press("start", 1000);
          out.push([grey, hass.serviceCalls.length > 0]);
        }
        // And while the card is on the page: gone, and back.
        const { set, button } = await show("geely-card-compact", { charger: all });
        for (const state of ["unavailable", "off"]) { set({ "switch.wallbox": state }); out.push(button("stop").disabled); }
        return out;
    }""", ALL)
    assert got == [[True, False], [True, False], [False, True], True, False], got


def test_a_charger_is_neither_driven_nor_busy():
    """The car's controls are greyed while it is driven or works through a command;
    the wallbox at home is not."""
    got, _, _ = _page("""async (all) => {
        const out = [];
        for (const speed of ["60", "0"]) {
          const { find, hass, press, button } = await show("geely-card-compact", { charger: all }, { car: { speed } });
          if (speed === "0") find('[data-act="lock"]').click();
          out.push([find('[data-act="trunk"]').disabled || find('[data-act="trunk"]').hasAttribute("disabled"), button("start").disabled]);
          press("start"); press("start", true);
          out.push(hass.serviceCalls[hass.serviceCalls.length - 1]);
        }
        return out;
    }""", ALL)
    assert got == [[True, False], ["switch.turn_on", "switch.wallbox"]] * 2, got


def test_a_tap_does_not_wait_for_another_charger():
    """Its second tap would start the one that was named meanwhile. Nor does the
    compact card's pop-up go on with the one it was opened with."""
    got, _, _ = _page("""async (all) => {
        const other = { ...all, switch: "switch.other" };
        const { el, hass, press, panel } = await show("geely-card-compact", { charger: all });
        press("start");
        el.setConfig({ charger: all, name: "The same one" });
        const kept = panel()._armed;
        el.setConfig({ charger: other });
        press("start", true);
        el._openFullCard();
        const open = [!!el._expandDialog, el._expandCard.querySelector("geely-home-charger")._of.includes("switch.other")];
        el.setConfig({ charger: other, name: "Another name" });
        open.push(!!el._expandDialog);
        el.setConfig({});
        return [kept, hass.serviceCalls, open, !!el._expandDialog, el.children.length, !!el.shadowRoot.querySelector("slot")];
    }""", ALL)
    assert got == ["start", [], [True, True, True], False, 0, False], got


def test_a_tap_does_not_wait_while_the_card_is_off_the_page():
    """As when its view is left and opened again. And the 3D card, which keeps its
    frame, takes the panel in and lets it go as the options change."""
    got, _, _ = _page("""async (all) => {
        const { el, hass, press, button } = await show("geely-card-compact", { charger: all });
        press("start");
        el.remove(); document.body.appendChild(el);
        const said = button("start").textContent;
        press("start", true);
        const sent = hass.serviceCalls.length, { el: car, panel } = await show("geely-card-3d", {}), seen = [!!panel()];
        for (const config of [{ charger: all }, {}]) { car.setConfig(config); seen.push(!!panel()); }
        return [said, sent, seen];
    }""", ALL)
    assert got == ["Start", 0, [False, True, False]], got


def test_a_reading_leaves_the_card_as_it_stands():
    """A wallbox that charges may report every few seconds. The card is not drawn
    for it, nor is a button of the panel replaced; and the words follow Home
    Assistant's translations, which come after a page's first drawing."""
    got, _, _ = _page("""async ([all, tags]) => {
        const out = {};
        for (const tag of tags) {
          const { card, set, button, words, find, hass } = await show(tag, { charger: all });
          set({});
          const c = card(), was = c._safeRender, start = button("start"), lock = find('[data-act="lock"]');
          let drawn = 0;
          c._safeRender = function () { drawn += 1; return was.call(this); };
          for (let i = 0; i < 30; i++) set({ "sensor.wallbox_power": `${i}.5`, "switch.wallbox": i % 2 ? "on" : "off" });
          const now = words()[2].slice(0, 15);
          set({}, { formatEntityState: (st) => (st.entity_id === all.status ? "Ready" : hass.formatEntityState(st)) });
          out[tag] = [drawn, button("start") === start, find('[data-act="lock"]') === lock, now, words()[1]];
        }
        return out;
    }""", [ALL, CARDS])
    assert got == {tag: [0, True, True, "Power \u206829.5 kW\u2069", "Ready"] for tag in CARDS}, got


def test_a_drawing_of_the_card_leaves_a_press_and_the_keyboard_s_place():
    """Of a card that is being driven, whose own presses are given up for it. A
    press of Space is lost with the slot in every browser, so the drawing waits
    for it, and Firefox takes the focus with the slot, as is played here."""
    def run(page):
        out = {}
        for tag in CARDS:
            page.evaluate("""async ([tag, all]) => {
                await show(tag, { charger: all, animations: false }, { car: { speed: "60" } });
                const card = it.card(), render = card._render;
                window.drawn = 0;
                card._render = function () { drawn += 1; render.call(this); if (it.button("start") === it.panel().shadowRoot.activeElement) it.button("start").blur(); };
                window.draw = () => { card._sig = ""; card._update(); };
                it.button("start").scrollIntoView({ block: "center" });
            }""", [tag, ALL])
            page.wait_for_timeout(100)
            x, y = page.evaluate("() => { const r = it.button('start').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }")
            page.mouse.move(x, y)
            page.mouse.down()
            page.evaluate("() => draw()")
            page.mouse.up()
            pressed = page.evaluate("() => it.button('start').textContent")
            page.wait_for_timeout(600)
            page.mouse.click(x, y)
            sent = page.evaluate("() => it.hass.serviceCalls.length")
            page.evaluate("() => it.button('stop').focus()")
            page.keyboard.press("Shift+Tab")
            page.keyboard.press("Enter")
            page.evaluate("() => draw()")
            page.wait_for_timeout(600)
            page.keyboard.press("Enter")
            out[tag] = [pressed, sent, page.evaluate("() => it.hass.serviceCalls.length")]
            page.keyboard.down("Space")
            before = page.evaluate("() => { const was = drawn; draw(); return was; }")
            held = page.evaluate("() => drawn") - before
            page.keyboard.up("Space")
            page.wait_for_timeout(200)
            out[tag] += [held, page.evaluate("() => drawn") > before, page.evaluate("() => it.button('start').textContent")]
        return out
    got, _, _ = _page(run)
    assert got == {tag: ["sure?", 1, 2, 0, True, "sure?"] for tag in CARDS}, got


def test_a_click_leaves_no_place_for_space_to_press():
    """One click on Start that was thought better of, and Space pressed twice later
    to scroll the page. Who came to it by Tab keeps the place."""
    def run(page):
        page.evaluate("async (all) => { await show('geely-card-compact', { charger: all }); }", ALL)
        place = "() => { const a = it.panel().shadowRoot.activeElement; return a && a.textContent; }"
        x, y = page.evaluate("() => { const r = it.button('start').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }")
        page.mouse.click(x, y)
        out = [page.evaluate(place)]
        page.evaluate("() => it.set({ 'sensor.wallbox_power': '8' })")
        out.append(page.evaluate(place))                   # the first tap waits for its second one
        page.wait_for_timeout(3300)
        out.append(page.evaluate(place))
        page.keyboard.press("Space")
        page.wait_for_timeout(700)
        page.keyboard.press("Space")
        out.append(page.evaluate("() => it.hass.serviceCalls.length"))
        page.evaluate("() => it.button('start').focus()")
        page.keyboard.press("Tab")
        page.evaluate("() => it.set({ 'sensor.wallbox_power': '9' })")
        return out + [page.evaluate(place)]
    got, _, _ = _page(run)
    assert got == ["sure?", "sure?", None, 0, "Stop"], got


def test_a_card_made_after_the_registry_was_replaced_has_its_panel():
    """The scoped-registry polyfill some cards ship forgets every element that was
    defined before it, the panel's among them."""
    def run(page):
        page.evaluate("async (all) => { await show('geely-card-compact', { charger: all }); }", ALL)
        page.add_script_tag(content=_source(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                         "fixtures", "scoped-custom-element-registry.js")))
        page.wait_for_function("() => !!customElements.get('geely-card-compact')", timeout=8000)
        gone = page.evaluate("() => !customElements.get('geely-home-charger')")
        page.evaluate("async (all) => { await show('geely-card-compact', { charger: all }); it.press('start'); it.press('start', true); }", ALL)
        return gone, page.evaluate("() => [it.words()[0], it.hass.serviceCalls]")
    got, asked, _ = _page(run)
    assert got == (True, ["Home charger", [["switch.turn_on", "switch.wallbox"]]]) and len(asked) == 1, (got, asked)


def test_what_goes_wrong_is_left_to_home_assistant_to_say():
    """Once: nothing of it is the car's, whose own failures the cards name."""
    got, _, _ = _page("""async (all) => {
        const { hass, press, button } = await show("geely-card-compact", { charger: all });
        const told = [], loose = [];
        window.addEventListener("unhandledrejection", (ev) => loose.push(String(ev.reason)));
        document.body.addEventListener("hass-notification", (ev) => told.push(ev.detail.message));
        hass.callService = (...args) => { told.push(args); return Promise.reject(new Error("no answer")); };
        press("start"); press("start", true);
        await new Promise((ok) => setTimeout(ok, 50));
        return [told, loose, button("start").textContent];
    }""", ALL)
    assert got == [[["switch", "turn_on", {"entity_id": "switch.wallbox"}]], [], "Start"], got


def test_what_is_no_charger_is_left_out():
    got, _, _ = _page("""async () => {
        const out = [];
        for (const charger of [true, "switch.wallbox", [], { switch: "lock.front_door" }, { start: "scene.x", stop: "constructor.x" },
                               { switch: "not an id", status: 7 }, { status: "constructor" }]) {
          const { panel, find } = await show("geely-card-compact", { charger });
          out.push([!!panel(), !!find('[data-act="lock"]')]);
        }
        return out;
    }""")
    assert got == [[False, True]] * 7, got


def test_names_and_states_are_never_markup():
    got, _, _ = _page("""async (all) => {
        const bad = "<img src=x onerror=window.hurt=1>", { panel, words } = await show("geely-card-compact",
          { charger: all }, { states: { "sensor.wallbox_status": bad, "sensor.wallbox_power": bad } });
        await new Promise((ok) => setTimeout(ok, 50));
        return [words()[1], panel().shadowRoot.querySelectorAll("img").length, window.hurt || 0];
    }""", ALL)
    assert got == ["HA:<img src=x onerror=window.hurt=1>", 0, 0], got


def test_a_long_word_stays_in_the_box():
    got, _, _ = _page("""async (all) => {
        document.body.style.width = "300px";
        const { panel } = await show("geely-card-compact", { charger: all }, { states: { "sensor.wallbox_status": "charging_paused_by_dynamic_load_management_schedule" } });
        const box = panel().getBoundingClientRect();
        return ["_title", "_state", "_read"].map((n) => { const r = panel()[n].getBoundingClientRect(); return r.left >= box.left && r.right <= box.right; });
    }""", ALL)
    assert got == [True] * 3, got


def test_a_file_that_cannot_be_had_is_asked_for_again_after_a_minute():
    """Not at each drawing, and the card stays as it is without."""
    missing = ["geely-card-charger.js"]

    def run(page):
        draw = "() => { it.card()._sig = ''; it.set({}); return [!!it.panel(), !!it.find('[data-act=\"lock\"]')]; }"
        first = page.evaluate("async (all) => { await show('geely-card-compact', { charger: all }); }", ALL)
        for _ in range(4):
            first = page.evaluate(draw)
            page.wait_for_timeout(50)
        missing.clear()
        early = page.evaluate(draw)
        page.evaluate("() => { const now = performance.now.bind(performance); performance.now = () => now() + 61000; }")
        page.evaluate(draw)
        page.wait_for_timeout(500)
        return first, early, page.evaluate("() => it.words()")[0]
    got, asked, said = _page(run, missing=missing)
    assert got == ([False, True], [False, True], "Home charger") and len(asked) == 2, (got, asked)
    assert len(said) == 1 and "home charger" in said[0], said


def test_the_file_parses_where_the_cards_do():
    for number, line in enumerate(_source(os.path.join(PKG, "geely-card-charger.js")).split("\n"), 1):
        assert not re.search(r"\?\.(?!\d)|\?\?", line), (number, line.strip())
