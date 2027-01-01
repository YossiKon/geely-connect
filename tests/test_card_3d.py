"""The 3D card, in a real browser that draws it.

geely-card-3d.js is a file of its own, which geely-card.js asks for when the
card is about to be seen. These cases serve both files the way Home Assistant
does, mount the card, and look at what the model stands as, what a finger on
it does, and what goes to the car. The drawing itself is WebGL: Chromium's
software renderer stands in for a graphics chip, so they run on a machine
without one. They skip themselves where playwright or its Chromium is missing,
as the other browser cases do; the checks of the file's text always run.
"""
import io
import json
import os
import re

from conftest import PKG
from run import skip
from test_cards_in_a_browser import (ARROW, DASH, DEG_C, DEGREE, MID, _CUT_LINES,
                                     _DRAWN_LINES, _HASS_FACTORY, _ON_CHARGE,
                                     _PALE_WORDS, _from_the_right, _source)

MAIN = os.path.join(PKG, "geely-card.js")
FILE = os.path.join(PKG, "geely-card-3d.js")
ORIGIN = "http://ha.test"
QUERY = "?v=9.9.9&m=1"
SOFTWARE_GL = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader",
               "--ignore-gpu-blocklist"]

# A car that can be changed after the card is up. `set` takes states by their
# short id - "lock.doors": "unlocked", or [state, attributes] - and hands the
# card a new hass object, as Home Assistant does.
_GARAGE = """
window.garage = (opts = {}, cfg = {}, extra = {}) => {
  let hass = window.mkHass(opts);
  const calls = [], full = (id) => id.replace(".", ".car_");
  hass.callService = (domain, service, data) => {
    calls.push([domain, service, data.entity_id.split(".")[1].slice(4)]);
    return garage.answer ? garage.answer() : Promise.resolve();
  };
  const el = document.createElement("geely-card-3d");
  el.style.cssText = "display:block;width:420px";
  const it = {
    el, calls,
    get card() { return el._card; },
    get view() { return el._card && el._card._view3; },
    get hass() { return hass; },
    root() { return el._card.shadowRoot; },
    set(changes, more = {}) {
      const states = { ...hass.states };
      for (const id in changes) {
        const v = changes[id], key = full(id), was = states[key];
        if (v === null) { delete states[key]; continue; }
        const [state, attributes] = Array.isArray(v) ? v : [v, was ? was.attributes : {}];
        states[key] = { entity_id: key, state, attributes };
      }
      hass = { ...hass, states, ...more };
      el.hass = hass;
    },
    sheet() {
      const veil = this.root().querySelector(".veil");
      return veil.hidden ? null : veil.textContent.replace(/\\s+/g, " ").trim();
    },
    tile(part) {
      const b = this.root().querySelector(`.tile[data-part="${part}"] b`);
      return b && b.textContent;
    },
    // Where a marker is, for a mouse.
    spot(part) {
      const r = this.root().querySelector(`.spot[data-part="${part}"] i`).getBoundingClientRect();
      return [r.x + r.width / 2, r.y + r.height / 2];
    },
  };
  it.set(extra);
  el.setConfig(cfg);
  el.hass = hass;
  document.body.appendChild(el);
  return it;
};
"""
# The states most cases need beside mkHass's own.
_WHOLE_CAR = {
    "button.find_car": "unknown", "button.unlock_trunk": "unknown",
    "cover.all_windows": ["closed", {"open_windows": []}],
    "cover.sunroof": "closed", "cover.sunshade": "open",
    "switch.defrost": "off", "switch.window_ventilation": "off",
    "switch.steering_wheel_heat": "off", "switch.g_clean": "off",
    "switch.charging": "off", "switch.scheduled_charging": "off",
    "sensor.charger_connection": "Unplugged",
    "sensor.charging_power": ["0", {"unit_of_measurement": "kW"}],
    "binary_sensor.charger_plug": "off", "binary_sensor.connected": "on",
}
_READY = "() => window.it && it.view && it.view.frames > 0"
# The opening turn is over, and nothing is asked to be drawn.
_AT_REST = "() => window.it && it.view && it.view.frames > 0 && !it.view.raf"


def _browse(run, *, missing=(), context=None, before=""):
    """Open a page that serves both card files and give it to `run`.

    `run(page, asked)` gets the page, with `garage` in it, and the list of the
    addresses it asked for. `missing` names files that are answered with a
    404; it may be changed on the way. `before` runs before any of the page's
    own scripts. An uncaught error in the page fails the case.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        skip("playwright not installed")
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True, args=SOFTWARE_GL)
    except Exception as e:                       # no browser build present
        pw.stop()
        skip(f"chromium unavailable: {str(e)[:60]}")
    asked, errors = [], []

    def answer(route):
        path = route.request.url[len(ORIGIN):]
        name = path.split("?")[0].rsplit("/", 1)[-1]
        asked.append(path)
        if path == "/":
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=(
                "<!DOCTYPE html><html><body style='margin:0'><script type='module' "
                f"src='/geely_connect/geely-card.js{QUERY}'></script></body></html>"))
        elif name in ("geely-card.js", "geely-card-3d.js", "geely-card-form.js",
                      "geely-card-charger.js") and name not in missing:
            route.fulfill(status=200, content_type="text/javascript; charset=utf-8",
                          body=_source(os.path.join(PKG, name)))
        elif "/card_words/" in path and name in os.listdir(os.path.join(PKG, "card_words")):
            route.fulfill(status=200, content_type="application/json; charset=utf-8",
                          body=_source(os.path.join(PKG, "card_words", name)))
        else:
            route.fulfill(status=404, body="not here")

    try:
        page = browser.new_context(
            viewport={"width": 900, "height": 900}, **(context or {})).new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route(f"{ORIGIN}/**", answer)
        if before:
            page.add_init_script(before)
        page.add_init_script(_HASS_FACTORY + _GARAGE)
        page.goto(f"{ORIGIN}/")
        page.wait_for_function("() => !!customElements.get('geely-card-3d')", timeout=8000)
        value = run(page, asked)
        assert not errors, f"the page threw: {errors}"
        return value
    finally:
        browser.close()
        pw.stop()


def _open(page, *, cfg=None, car=None, until=_AT_REST, moving=False, **opts):
    """Put one card up and wait until it stands still. `car` adds states.

    With `moving`, what changes moves, as on a dashboard; without it the card
    is set to show every state at once (`animations: false`), so that a case
    about something else does not wait for a door to swing.
    """
    page.evaluate(
        "([o, c, s]) => { window.it = garage(o, c, s); }",
        [opts, {"animations": moving, **(cfg or {})}, {**_WHOLE_CAR, **(car or {})}])
    page.wait_for_function(until, timeout=20000)


def _settle(page):
    page.wait_for_function(_AT_REST, timeout=20000)


def _stands(page, key, want, near=.02):
    """Wait for a part of the model to come to where it should stand."""
    page.wait_for_function(
        "([k, v, e]) => Math.abs(it.view.now[k] - v) < e", arg=[key, want, near],
        timeout=15000)


def _hold(page, part):
    """A long press on a part's marker, let go once its actions are open. A
    click right after it is the release's own, and does nothing: a case that
    presses a button by script, with no finger to go down on it first, waits
    for that moment to pass."""
    page.mouse.move(*page.evaluate("(p) => it.spot(p)", part))
    page.mouse.down()
    page.wait_for_function("() => it.sheet() !== null", timeout=8000)
    page.mouse.up()
    page.wait_for_function("() => !it.card._moved3", timeout=4000)


def _read(page):
    """Wait until the open question can be answered: half a second after it
    was first on the screen, which a slow machine draws late."""
    page.wait_for_function(
        "() => it.card._sheet && performance.now() - it.card._sheet.at > 510", timeout=8000)


# ------------------------------------------------------------ the file's text ---

def _words(src):
    """{language: {key: text}} of the table at the top of geely-card-3d.js."""
    table = src[src.index("const WORDS = {"):src.index("\n  };\n")]
    out = {}
    for lang, block in re.findall(r"\n    (\w\w): \{\n(.*?)\n    \},", table, re.S):
        out[lang] = dict(re.findall(r'^      "([^"]+)": "((?:[^"\\]|\\.)*)",$', block, re.M))
    return out


def _main_dictionaries():
    """{language: {key: text}} of STR in geely-card.js."""
    src = _source(MAIN)
    body = src[src.index("const STR"):]
    out = {}
    for lang in ("en", "th", "it", "bg", "pt", "he"):
        start = body.index(f"\n    {lang}: {{")
        block = body[start:body.index("\n    },", start)]
        out[lang] = dict(re.findall(r'\n      "([^"]+)":\s*"((?:[^"\\]|\\.)*)"', block))
    return out


def test_the_3d_file_parses_where_the_cards_do():
    """The same rule as for geely-card.js: no optional chaining and no nullish
    coalescing, which browsers before Chromium 80 and Safari 13.1 cannot
    parse. There the 3D card would fall back to the car from above for a
    reason nobody could see."""
    for number, line in enumerate(_source(FILE).split("\n"), 1):
        assert not re.search(r"\?\.(?!\d)|\?\?", line), (number, line.strip())


def test_the_3d_file_fetches_nothing_and_sends_nothing_itself():
    """No library, no model file, no picture: the one address it makes is a
    blob of its own text, for the worker that builds the model. And every
    command goes through the base card's _onAction, which holds the driving
    lock and the wait between commands - never straight to Home Assistant."""
    src = _source(FILE)
    for word in ("http:", "https:", "fetch(", "XMLHttpRequest", "import(",
                 "WebSocket", "sendBeacon", "eval(", "new Function",
                 "callService", "callWS", "callApi", "sendMessage"):
        assert word not in src, word
    assert src.count("new Worker(") == src.count("createObjectURL(") == 1


def test_no_hidden_marks_in_the_card_files():
    """Direction marks and the like are written as escapes: as themselves they
    cannot be seen in an editor, and can make a line read other than it runs."""
    hidden = re.compile("[​-‏‪-‮⁠-⁩﻿]")
    for name in [n for n in os.listdir(PKG) if n.endswith(".js")]:
        for number, line in enumerate(_source(os.path.join(PKG, name)).split("\n"), 1):
            assert not hidden.search(line), (name, number)


def test_every_language_has_every_word_of_the_3d_card():
    words = _words(_source(FILE))
    assert list(words) == ["en", "th", "it", "bg", "pt", "he"], list(words)
    english = words["en"]
    assert len(english) > 60, len(english)
    holes = lambda text: sorted(set(re.findall(r"\{(\w+)\}", text)))
    for lang, own in words.items():
        assert sorted(own) == sorted(english), (
            lang, sorted(set(english) ^ set(own)))
        for key, text in own.items():
            assert text.strip(), (lang, key)
            # Bulgarian says the trunk's name itself, with its article.
            if (lang, key) == ("bg", "card3d.ask_trunk"):
                assert holes(text) == [], text
                continue
            assert holes(text) == holes(english[key]), (lang, key, text)


def test_the_hebrew_tables_are_hebrew_and_keep_each_value_in_one_piece():
    """A text left in English reads as one that was never translated. A value
    with a sign or a unit, or a sentence of the browser's, stands between
    isolate marks inside a Hebrew text, or it is drawn in pieces."""
    tables = {**_main_dictionaries()["he"], **_words(_source(FILE))["he"]}
    foreign = {key for key, text in tables.items() if not re.search("[א-ת]", text)}
    assert foreign == {"status.no_vehicle_title", "topview.unknown"}, foreign
    for key, piece in (("label.temp_in", "{temp}°"), ("label.temp_out", "{temp}°"),
                       ("label.battery_fuel_pct", "{batt}%"),
                       ("label.battery_fuel_pct", "{fuel}%"),
                       ("status.render_failed", "{error}")):
        assert f"\\u2068{piece}\\u2069" in tables[key], (key, tables[key])


def test_the_3d_card_brings_no_word_the_cards_already_have():
    """Its words join the cards' own table, so a key of the same name would
    change what the other five cards say."""
    both = set(_words(_source(FILE))["en"]) & set(_main_dictionaries()["en"])
    assert not both, both


def test_every_word_the_3d_card_looks_up_exists():
    """_t() falls back to the English it is handed, so a key missing from the
    tables would read in English in every language, and nothing would say so.
    The two texts must be the same as well, or a language without the key
    would read otherwise than English does."""
    src = _source(FILE)
    known = {**_main_dictionaries()["en"], **_words(src)["en"]}
    looked = re.findall(r'\b_?t\(\s*"([a-z0-9_]+\.[a-z0-9_]+)",\s*"((?:[^"\\]|\\.)*)"', src)
    assert len(looked) > 100, len(looked)
    for key, text in looked:
        assert key in known, key
        assert text == known[key], (key, text, known[key])


def test_the_3d_card_keeps_the_cards_own_locks():
    """It has listeners of its own, for turning the car, so the rule the other
    cards live by - none at all - cannot hold here. What it must do instead:
    wire its buttons through the base, draw the driving banner, and send only
    through _onAction."""
    src = _source(FILE)
    body = src[src.index("class GeelyCar3D extends GeelyCardTop"):]
    assert "this._wire()" in body and "_drivingNotice()" in body
    assert body.count("super._call(") == 1, "a command must go out through the base"
    assert "_send(" not in body and "_open(" not in body
    assert body.count("this._onAction(") == 1


# --------------------------------------------------------- how the card arrives ---

def test_the_3d_card_asks_for_its_file_when_it_is_about_to_be_seen():
    """190 KB that a dashboard without the card never loads - nor one with it
    further down, until it is scrolled near. The file is asked for with the
    query geely-card.js was loaded with, so the two are the same version, and
    once however many cards there are."""
    def run(page, asked):
        page.evaluate("""() => {
            document.body.innerHTML = "<div style='height:6000px'></div>";
            window.it = garage();
        }""")
        page.wait_for_timeout(500)
        early = [a for a in asked if "3d" in a]
        page.evaluate("() => scrollTo(0, 5600)")
        page.wait_for_function(_READY, timeout=20000)
        page.evaluate("() => { window.other = garage(); other.el.scrollIntoView(); }")
        page.wait_for_function("() => other.view && other.view.frames > 0", timeout=20000)
        return early, [a for a in asked if "3d" in a], page.evaluate(
            "() => it.view.model === other.view.model")

    early, late, shared = _browse(run)
    assert early == [], early
    assert late == [f"/geely_connect/geely-card-3d.js{QUERY}"], late
    assert shared, "the model is built once for the page"


def test_a_3d_card_whose_file_cannot_be_had_shows_the_car_from_above():
    """And tries again the next time it is put on the page, as after a restart
    that finished a half-done update. The card from above is whole, whatever
    `hide:` says, and the dashboard is told its size, not the 3D card's."""
    missing = ["geely-card-3d.js"]

    def run(page, asked):
        said = []
        page.on("console", lambda m: said.append(m.text) if m.type == "warning" else None)
        page.evaluate("() => { window.it = garage({}, { hide: ['details'] }); }")
        page.wait_for_function("() => it.card", timeout=8000)
        first = page.evaluate("""() => [it.card.localName,
            it.root().querySelector(".head .micro").textContent.trim(), it.el.getCardSize()]""")
        page.evaluate("() => it.set({ 'sensor.battery': ['47', { unit_of_measurement: '%' }] })")
        after = page.evaluate("() => it.root().querySelector('.head .micro').textContent.trim()")
        missing.clear()
        page.evaluate("() => { it.el.remove(); document.body.appendChild(it.el); }")
        page.wait_for_function(_READY, timeout=20000)
        return first, after, page.evaluate("() => [it.card.localName, it.el.getCardSize()]"), said

    first, after, then, said = _browse(run, missing=missing)
    assert first == ["geely-card-top", "61%", 10], first
    assert after == "47%", "the car from above must follow the car too"
    assert then == ["geely-car-3d", 7], then
    assert any("geely-card-3d: showing the car from above" in s for s in said), said


def test_a_browser_that_gives_no_webgl_shows_the_car_from_above():
    """Refused once, it is not asked again on this page: each try would put
    the 3D card up and take it down before the owner's eyes. A browser that
    never heard of WebGL is not sent the file at all."""
    before = """
        window.tries = 0;
        const real = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
          if (kind !== "webgl") return real.call(this, kind, ...rest);
          if (!this.asked) { this.asked = true; window.tries += 1; }
          return null;
        };"""

    def run(page, asked):
        page.evaluate("() => { window.it = garage({}, { hide: ['header', 'details'] }); }")
        seen = []
        for _ in range(3):
            page.wait_for_function("() => it.card && it.card.localName === 'geely-card-top'",
                                   timeout=20000)
            page.wait_for_timeout(300)
            seen.append(page.evaluate("() => window.tries"))
            page.evaluate("() => { it.el.remove(); document.body.appendChild(it.el); }")
        # Those two names are the 3D card's: this one is whole, and as large,
        # which a dashboard may ask before the card is on it.
        whole = page.evaluate("""() => {
            const next = document.createElement("geely-card-3d");
            next.setConfig({ hide: ["header", "details"] });
            return [it.el.getCardSize() - it.card.getCardSize(), next.getCardSize() - it.card.getCardSize(),
                ["head", "actions", "footer"].filter((c) => !it.root().querySelector("." + c))];
        }""")
        return seen, len([a for a in asked if "3d" in a]), whole

    assert _browse(run, before=before) == ([1, 1, 1], 1, [0, 0, []])
    assert (_browse(run, before="window.tries = 0; delete window.WebGLRenderingContext;")
            == ([0, 0, 0], 0, [0, 0, []]))


def test_the_3d_card_costs_nothing_to_a_page_that_does_not_use_it():
    """The owner's condition for having it at all: nobody who has the
    integration may feel it who did not put the card on a dashboard. The other
    five cards, and the card picker as Home Assistant opens it - it draws one
    of each card that offers a preview - ask for no 3D file, start no worker
    and take no graphics context. Nor is WebGL named: the first mention of it
    has the browser build that interface, which was most of a millisecond of
    every page."""
    before = """
        window.spent = [];
        const gl = window.WebGLRenderingContext;
        Object.defineProperty(window, "WebGLRenderingContext", { configurable: true,
          get: () => { window.spent.push("named"); return gl; } });
        const Real = window.Worker, real = HTMLCanvasElement.prototype.getContext;
        window.Worker = class extends Real { constructor(...a) { super(...a); window.spent.push("worker"); } };
        HTMLCanvasElement.prototype.getContext = function (...a) {
          window.spent.push(a[0]); return real.apply(this, a); };"""

    def run(page, asked):
        drawn = page.evaluate("""() => {
            const hass = mkHass({ seats: {} }), out = [];
            const put = (tag) => {
                const el = document.createElement(tag);
                el.setConfig(customElements.get(tag).getStubConfig ? customElements.get(tag).getStubConfig() : {});
                el.hass = hass; document.body.appendChild(el); out.push(tag);
            };
            ["geely-card", "geely-card-compact", "geely-card-top", "geely-card-mini", "geely-card-strip"].forEach(put);
            customCards.filter((c) => c.preview).forEach((c) => put(c.type));
            return out;
        }""")
        page.wait_for_timeout(1200)
        idle = (len(drawn), "geely-card-3d" in drawn, [a for a in asked if "3d" in a],
                page.evaluate("() => [window.spent, !!customElements.get('geely-car-3d')]"))
        # The same page with the card on it, to show that all of it would be seen.
        page.evaluate("() => { window.it = garage(); it.el.scrollIntoView(); }")
        page.wait_for_function(_READY, timeout=20000)
        return idle, page.evaluate("() => [...new Set(window.spent)].sort()")

    assert _browse(run, before=before) == ((10, False, [], [[], False]), ["named", "webgl", "worker"])


def test_the_3d_card_survives_a_registry_wipe():
    """The scoped-registry polyfill some cards ship forgets every element
    registered before it (#8). The watchdog puts geely-card-3d back; the card
    inside it is registered as it is made, so it is there as well."""
    polyfill = _source(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "fixtures", "scoped-custom-element-registry.js"))

    def run(page, asked):
        page.add_script_tag(content=polyfill)
        page.wait_for_function("() => !!customElements.get('geely-card-3d')", timeout=4000)
        _open(page)
        return page.evaluate("() => [it.card.localName, it.tile('doors')]")

    assert _browse(run) == ["geely-car-3d", "Locked"]


def test_the_model_is_the_same_from_a_worker_and_from_the_page():
    """A worker builds it, so that a phone's page does not stand still for it.
    Where there is none to be had - no Worker, or one a policy refuses - the
    page builds it itself, when it is idle, and the card is none the wiser."""
    def run(page, asked):
        _open(page, until=_READY)
        return page.evaluate("""async () => {
            const m = it.view.model, out = [m.buf.byteLength, m.idx.length, Object.keys(m.parts).sort().join()];
            for (const b of [m.buf, m.idx.buffer]) {
                let h = 7;
                for (const x of new Uint8Array(b)) h = (h * 31 + x) >>> 0;
                out.push(h);
            }
            return [out, window.made];
        }""")

    count = """
        window.made = 0;
        const Real = window.Worker;
        window.Worker = class extends Real { constructor(...a) { super(...a); window.made += 1; } };"""
    by_worker, made = _browse(run, before=count)
    assert made == 1, made
    assert by_worker[0] > 5e5 and "hood" in by_worker[2], by_worker
    refused = "window.made = 0; window.Worker = class { constructor() { throw new Error('no'); } };"
    by_page, _ = _browse(run, before=refused)
    assert by_page == by_worker, (by_page, by_worker)


# -------------------------------------------------------------- it costs nothing ---

def test_a_3d_card_nobody_touches_draws_nothing():
    """A wall tablet shows this card all day. A frame follows a change or a
    touch, and then no more are asked for; an update from Home Assistant that
    changes nothing on the card draws none, and one that does leaves the
    camera where the owner put it."""
    def run(page, asked):
        _open(page, moving=True)
        frames = lambda: page.evaluate("() => it.view.frames")
        camera = lambda: page.evaluate("() => JSON.stringify(it.view.cam)")
        out = {}
        start, cam = frames(), camera()
        page.wait_for_timeout(900)
        out["idle"] = frames() - start
        page.evaluate("() => { for (let i = 0; i < 5; i++) it.set({}); }")
        # Nor does one that changes the card's words alone.
        page.evaluate("() => it.set({ 'sensor.last_updated': '2026-12-26T10:00:00+00:00' })")
        page.wait_for_timeout(300)
        out["same"] = frames() - start
        out["words"] = page.evaluate("() => it.root().querySelector('[data-r=sync]').textContent.startsWith('Synced')")
        page.evaluate("() => it.set({ 'binary_sensor.door_driver': 'on' })")
        _stands(page, "dfl", 1)
        _settle(page)
        out["opened"], out["camera"] = frames() - start, camera() == cam
        # The climate blows for a while and then stands still.
        page.evaluate("""() => { const real = performance.now.bind(performance);
            it.set({ "climate.climate": ["heat_cool", { temperature: 28 }] });
            window.blows = it.view.flowUntil - real(); }""")
        page.wait_for_timeout(300)
        out["blowing"] = page.evaluate("() => !!it.view.raf")
        page.evaluate("() => { it.view.flowUntil = performance.now(); }")
        _settle(page)
        out["blows"] = page.evaluate("() => window.blows")
        return out

    out = _browse(run)
    assert out["idle"] == 0 and out["same"] == 0 and out["words"] is True, out
    assert out["opened"] > 3 and out["camera"] is True, out
    assert out["blowing"] is True and 1000 < out["blows"] < 15000, out


def test_a_3d_card_out_of_sight_draws_nothing_and_catches_up():
    def run(page, asked):
        page.evaluate("() => { document.body.style.height = '6000px'; }")
        _open(page)
        page.evaluate("() => scrollTo(0, 4000)")
        page.wait_for_function("() => it.view.shown === false", timeout=8000)
        start = page.evaluate("() => it.view.frames")
        page.evaluate("() => it.set({ 'binary_sensor.trunk': 'on' })")
        page.wait_for_timeout(500)
        away = page.evaluate("() => it.view.frames") - start
        page.evaluate("() => scrollTo(0, 0)")
        _stands(page, "trunk", 1)
        return away

    assert _browse(run) == 0


def test_a_3d_card_off_the_page_gives_its_graphics_memory_back():
    """Browsers keep a few WebGL contexts a page and drop the oldest without
    asking, so a card on a view that was left must not hold one. One that is
    only moved - Home Assistant's masonry does it in one task - keeps its
    view, and the camera is where it was after either."""
    def run(page, asked):
        _open(page)
        page.evaluate("() => { it.view.look({ yaw: 1, zoom: 2 }); }")
        _settle(page)
        return page.evaluate("""async () => {
            const nap = (ms) => new Promise((r) => setTimeout(r, ms)), el = it.el, first = it.view, gl = first.gl;
            el.remove(); document.body.appendChild(el);
            await nap(60);
            const kept = it.view === first && first.gl === gl;
            el.remove();
            await nap(60);
            const gone = !it.view && !first.gl && gl.isContextLost();
            document.body.appendChild(el);
            for (let i = 0; i < 200 && !(it.view && it.view.frames); i++) await nap(50);
            const c = it.view.cam;
            return { kept, gone, back: !!it.view.gl && it.view !== first, yaw: Math.round(c.yaw * 100) / 100, zoom: c.zoom };
        }""")

    got = _browse(run)
    assert got == {"kept": True, "gone": True, "back": True, "yaw": 1, "zoom": 2}, got


def test_a_context_the_browser_took_is_asked_for_again():
    """A phone takes the graphics memory of a page behind another app. Given
    back, the view picks up where it was; not given back, the card asks for a
    new one - once the page is in front again, not over and over behind."""
    def run(page, asked):
        _open(page)
        page.evaluate("""() => {
            window.first = it.view;
            window.ext = first.gl.getExtension("WEBGL_lose_context");
            ext.loseContext();
        }""")
        page.wait_for_function("() => first.gl === null", timeout=8000)
        page.evaluate("() => { window.was = first.frames; ext.restoreContext(); }")
        page.wait_for_function("() => first.gl && first.frames > was", timeout=8000)
        same = page.evaluate("() => it.view === first")
        page.evaluate("() => { first.gl.getExtension('WEBGL_lose_context').loseContext(); }")
        page.wait_for_function("() => it.view && it.view !== first && it.view.frames > 0", timeout=20000)
        behind = page.evaluate("""() => { window.behind = true;
            Object.defineProperty(document, "hidden", { configurable: true, get: () => window.behind });
            it.card._closeView(); it.card._openView();
            return it.card._asked3; }""")
        page.evaluate("() => { window.behind = false; document.dispatchEvent(new Event('visibilitychange')); }")
        page.wait_for_function("() => it.view && it.view.frames > 0", timeout=20000)
        return same, behind

    assert _browse(run) == (True, None)


def test_a_context_taken_while_it_is_set_up_is_asked_for_again():
    """Not a browser without WebGL: the card waits, and is the 3D one still."""
    before = """
        window.tries = 0;
        const real = HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
          const gl = real.call(this, kind, ...rest);
          if (kind === "webgl" && (window.tries += 1) === 1) gl.getExtension("WEBGL_lose_context").loseContext();
          return gl;
        };"""

    def run(page, asked):
        _open(page, until=_READY)
        return page.evaluate("() => [window.tries, it.card.localName]")

    assert _browse(run, before=before) == [2, "geely-car-3d"]


def test_a_slow_graphics_chip_is_given_fewer_points_in_motion():
    """Fed with the clock of a chip that takes 40 ms a frame, the view draws a
    motion in fewer points, and the last frame of it, the one that stays on
    screen, in all of them. Where fewer points are no quicker - a phone that
    saves its battery shows every page at thirty frames a second - it goes
    back to all of them for good. One late frame is no slow chip."""
    script = """() => {
        const v = it.view, full = v.canvas.width;
        v.draw = () => {};                             // the count of points is what matters
        const drive = (gap, frames) => {
            const widths = [];
            let t = 1e6;
            v.last = 0; v.gaps = [];
            for (let i = 0; i < frames; i++) {
                v.look({ yaw: v.cam.yaw + 1 });        // never arrives while it is driven
                cancelAnimationFrame(v.raf); v.raf = 0;
                v._frame(t);
                t += typeof gap === "function" ? gap(v, i) : gap;
                widths.push(v.canvas.width);
            }
            // And comes to rest.
            v.to = { ...v.cam }; v.spin = [0, 0];
            cancelAnimationFrame(v.raf); v.raf = 0;
            v._frame(t);
            cancelAnimationFrame(v.raf); v.raf = 0;
            return [Math.min(...widths) / full, v.canvas.width / full, v.fine, v.steady];
        };
        // The machine the test runs on may itself have been slow to open it.
        const reset = () => { v.fine = 1; v.steady = false; v.first = 0; };
        reset();
        const quick = drive(16, 40);
        const hiccup = drive((_, i) => (i % 5 ? 16 : 300), 40);
        const slow = drive((x) => (x.fine === 1 ? 40 : x.fine > .5 ? 30 : 20), 60);
        reset();
        const thirty = drive(33, 60);
        return { quick, hiccup, slow, thirty };
    }"""

    def run(page, asked):
        _open(page, moving=True)
        return page.evaluate(script)

    got = _browse(run, context={"device_scale_factor": 2})
    assert got["quick"] == [1, 1, 1, False], got
    assert got["hiccup"] == [1, 1, 1, False], got
    assert abs(got["slow"][0] - .5) < .01 and got["slow"][1:] == [1, .5, False], got
    assert got["thirty"][1:] == [1, 1, True], got


def test_a_still_card_moves_nothing():
    """`animations: false`, and a system set to reduce motion: each state is
    shown at once, one frame each."""
    def run(page, asked):
        _open(page, moving=run.moving)
        return page.evaluate("""async () => {
            const nap = (ms) => new Promise((r) => setTimeout(r, ms)), v = it.view, start = v.frames;
            it.set({ "binary_sensor.door_driver": "on", "lock.doors": "unlocked",
                     "climate.climate": ["heat_cool", { temperature: 28 }] });
            const at = v.now.dfl;
            const still = async () => { await nap(400); while (v.raf) await nap(20); };
            await still();
            const drawn = v.frames - start;
            it.card._select3("tfr");
            await still();
            return [v.still, at, drawn, v.frames - start - drawn, v.raf];
        }""")

    for run.moving, context in ((False, None), (True, {"reduced_motion": "reduce"})):
        still, at, drawn, picked, raf = _browse(run, context=context)
        assert still is True and at == 1 and raf == 0, (still, at, raf)
        assert 1 <= drawn <= 2 and 1 <= picked <= 2, (drawn, picked)


# --------------------------------------------------- the model stands as the car ---

def test_the_model_stands_as_the_car_does():
    """Each state Home Assistant reports, and the piece of the model that
    shows it. Asked for in so many words: every action has to be seen on the
    car as that same action. The glass goes by the windows' own reading
    alone: the vent switch and the rapid cooling preset read as asked for
    before the car has opened anything."""
    steps = [
        ({"binary_sensor.door_driver": "on"}, {"dfl": 1, "dfr": 0}),
        ({"binary_sensor.door_rear_right": "on"}, {"drr": 1, "drl": 0}),
        ({"binary_sensor.hood": "on", "binary_sensor.trunk": "on"}, {"hood": 1, "trunk": 1}),
        ({"cover.sunroof": "open", "cover.sunshade": "closed"}, {"roof": 1, "shade": 0}),
        ({"cover.all_windows": ["open", {"open_windows": ["passenger", "rear_left"]}]},
         {"wfr": 1, "wrl": 1, "wfl": 0, "wrr": 0}),
        # The cover tells how far down the one furthest down is.
        ({"cover.all_windows": ["open", {"open_windows": ["driver"], "current_position": 60}]},
         {"wfl": .6, "wfr": 0, "wrl": 0}),
        ({"cover.all_windows": ["closed", {"open_windows": [], "current_position": 0}],
          "switch.window_ventilation": "on"}, {"wfl": 0, "wrr": 0}),
        # Vented, the car reads every window open by some 8 %: drawn as a
        # crack that can be seen, and not as four windows down.
        ({"cover.all_windows": ["open", {"open_windows": ["driver", "passenger", "rear_left", "rear_right"],
                                         "current_position": 8}]}, {"wfl": .16, "wrr": .16}),
        ({"cover.all_windows": ["closed", {"open_windows": []}], "switch.window_ventilation": "off",
          "binary_sensor.charger_plug": "on"}, {"wfl": 0, "cable": 1, "flap": 1, "charge": 0}),
        ({"sensor.charger_connection": "Charging"}, {"charge": 1}),
        ({"lock.doors": "unlocked"}, {"fold": 0}),
        ({"lock.doors": "locked"}, {"fold": 1}),
        # Neither on its way nor unread is a lock open: the mirrors stay.
        ({"lock.doors": "unlocking"}, {"fold": 1}),
        ({"lock.doors": "unavailable"}, {"fold": 1}),
        ({"lock.doors": "unlocked"}, {"fold": 0}),
        ({"lock.doors": "locking"}, {"fold": 0}),
        ({"lock.doors": "locked"}, {"fold": 1}),
        ({"climate.climate": ["heat_cool", {"temperature": 28, "preset_mode": "none"}]},
         {"air": 1, "cab": 1, "seatl": 0}),
        ({"climate.climate": ["heat_cool", {"temperature": 28.5, "preset_mode": "Rapid Warming"}]},
         {"cab": 1.5, "seatl": .9, "seatr": .9, "steer": 1}),
        ({"climate.climate": ["heat_cool", {"temperature": 15.5, "preset_mode": "Rapid Cooling"}]},
         {"seatl": .9, "steer": 0, "wfl": 0}),
        ({"climate.climate": ["off", {"preset_mode": "none"}], "switch.defrost": "on",
          "switch.steering_wheel_heat": "on"}, {"air": 0, "melt": 1, "steer": 1, "wfl": 0}),
        ({"sensor.speed": "50"}, {"lamp": 1, "fold": 0}),
        ({"sensor.speed": "0", "sensor.tire_front_left": ["80", {"unit_of_measurement": "kPa"}],
          "sensor.tire_rear_right": ["150", {"unit_of_measurement": "kPa"}]},
         {"lamp": 0, "flatfl": 1, "lowrr": 1, "flatrr": 0, "lowfr": 0}),
        ({"sensor.battery": ["30", {"unit_of_measurement": "%"}]}, {"batt": .3}),
    ]

    def run(page, asked):
        _open(page)
        for change, want in steps:
            page.evaluate("(c) => it.set(c)", change)
            for key, value in want.items():
                try:
                    _stands(page, key, value)
                except Exception:
                    now = page.evaluate("(k) => it.view.now[k]", key)
                    raise AssertionError(f"{change}: {key} is {now}, not {value}") from None

    _browse(run)


def test_the_front_pair_follows_the_side_the_driver_sits_on():
    """Doors, windows and seats are named by role; the model has sides (#122
    is why the tires are not: theirs are sides already)."""
    def run(page, asked):
        _open(page, country=run.country, driverDoor="on", seats={"heatDriver": "High"},
              car={"cover.all_windows": ["open", {"open_windows": ["driver"]}],
                   "sensor.tire_front_left": ["80", {"unit_of_measurement": "kPa"}]})
        return page.evaluate("""() => {
            const n = it.view.goal;
            return [n.dfl, n.dfr, n.wfl, n.wfr, n.seatl, n.seatr, n.flatfl, n.flatfr, it.view.right,
                    it.card._words3(it.card._car3).fr.name];
        }""")

    run.country = "IL"
    assert _browse(run) == [1, 0, 1, 0, 1, 0, 1, 0, False, "Passenger door"]
    run.country = "AU"
    assert _browse(run) == [0, 1, 0, 1, 0, 1, 1, 0, True, "Driver door"]


def test_what_the_car_does_not_say_is_not_drawn_as_shut():
    """A lid that gives no reading, and every lid, tire and pane in an outage,
    is grey, and every part's word a dash. Windows the car says nothing of are
    grey in doors that are known. What a car has never said a word about - the
    sunroof of an E2, for which the integration has an entity all the same -
    is left off the card, and so are tires none of which has reported. A
    sunroof that has given a reading, or is cut off with the rest, is a dash
    as well."""
    def run(page, asked):
        _open(page, car={
            "cover.sunroof": "unknown", "cover.sunshade": "unknown",
            "binary_sensor.hood": "unknown", "binary_sensor.charger_plug": "on",
            **{f"sensor.tire_{c}": "unknown"
               for c in ("front_left", "front_right", "rear_left", "rear_right")}})
        tiles = "() => [...it.root().querySelectorAll('.tile')].map((t) => [t.dataset.part, it.tile(t.dataset.part)])"
        without = dict(page.evaluate(tiles))
        plain = page.evaluate("() => [it.view.ghost.hood, it.view.ghost.roof, it.view.ghost.wfl, it.view.hasShade, "
                              "it.view.goal.hood, it.view.ghost.port]")
        page.evaluate("""() => { const out = {};
            for (const id in it.hass.states) out[id.replace(".car_", ".")] = "unavailable";
            it.set(out); }""")
        page.wait_for_timeout(200)
        out = dict(page.evaluate(tiles))
        ghosts = page.evaluate("() => ['fl', 'rr', 'trunk', 'wfl', 'port', 'flap'].map((k) => it.view.ghost[k])")
        shut = page.evaluate("() => it.view.goal.trunk")
        page.evaluate("() => { it.set({ 'cover.sunroof': 'open' }); it.set({ 'cover.sunroof': 'unknown' }); }")
        roof = page.evaluate("() => [it.tile('roof'), it.view.ghost.roof, it.view.goal.roof]")
        glass = []
        for windows in (["closed", {"open_windows": []}], ["unknown", {}], "unavailable", None):
            page.evaluate("(w) => it.set({ 'binary_sensor.door_driver': 'off', 'cover.all_windows': w })", windows)
            glass.append(page.evaluate("() => [it.view.ghost.fl, it.view.ghost.gfl, it.view.goal.wfl]"))
        return without, plain, out, ghosts, shut, [*roof, *glass]

    without, plain, out, ghosts, shut, roof = _browse(run)
    assert set(without) == {"doors", "hood", "trunk", "port", "cabin", "lights"}, without
    assert without["hood"] == "—", without
    assert plain == [True, False, False, False, 0, False], plain
    assert out["doors"] == out["trunk"] == out["cabin"] == out["roof"] == "—", out
    assert "Closed" not in out.values() and "OK" not in out.values(), out
    assert ghosts == [True] * 6 and shut == 0, (ghosts, shut)
    assert roof[:3] == ["—", True, 0], roof
    # Shut, not reported, cut off, and no such entity to say anything.
    assert roof[3:] == [[False, False, 0], [False, True, 0], [False, True, 0], [False, False, 0]], roof[3:]


def test_a_grey_part_can_be_seen_to_be_one():
    """Each part that can be without a reading, painted and then grey: the
    picture changes. The sunroof is a pane, and panes are painted by another
    branch of the shader, which the grey once did not reach."""
    def run(page, asked):
        _open(page)
        return page.evaluate("""() => {
            const v = it.view, gl = v.gl, w = v.canvas.width, h = v.canvas.height, out = {}, D = Math.PI / 180;
            const shot = () => { v.draw(); const a = new Uint8Array(w * h * 4);
                gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, a); return a; };
            for (const [k, yaw, pitch] of [["fl", -60, 20], ["rr", 110, 20], ["hood", 30, 40], ["trunk", 150, 30],
                    ["roof", 20, 60], ["flap", 62, 13], ["wfl", -60, 10], ["ml", -60, 20], ["gfl", -60, 20]]) {
                v.cam = { ...v.cam, yaw: yaw * D, pitch: pitch * D };
                v.ghost = {};
                const a = shot();
                v.ghost = { [k]: true };
                const b = shot();
                let n = 0;
                for (let i = 0; i < a.length; i += 4) {
                    if (Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) > 6) n++;
                }
                out[k] = n;
            }
            return out;
        }""")

    changed = _browse(run)
    assert min(changed.values()) > 20, changed


def test_it_shows_its_top_in_the_dialog_for_a_new_card():
    """Beside the small cards there (see the other cards' case of it), once its
    own file has come and drawn it; and whole again on a dashboard."""
    def run(page, asked):
        page.evaluate("(extra) => { window.it = garage({}, { animations: false }, extra); }", _WHOLE_CAR)
        page.wait_for_function(_READY, timeout=20000)
        whole = page.evaluate("() => it.el.offsetHeight")
        page.evaluate("""() => { const host = document.createElement("hui-suggestion-card");
            host.attachShadow({ mode: "open" }).append(it.el); document.body.append(host); }""")
        page.wait_for_function("() => it.el.isConnected && it.view && it.view.frames > 0", timeout=20000)
        return whole, page.evaluate("() => [it.el.offsetHeight, it.root().querySelector('canvas').offsetHeight > 200]")

    whole, there = _browse(run)
    assert whole > 600 and there == [400, True], (whole, there)


def test_the_tiles_hold_their_words_whole():
    """Four to a row, German's "Hupen & Blinken" ended in dots on every phone. The
    words take a second line, and with one word alone too long for a tile the
    tiles stand two to a row."""
    def run(page, asked):
        page.evaluate("(extra) => { window.it = garage({}, { animations: false }, extra); }", _WHOLE_CAR)
        page.wait_for_function(_READY, timeout=20000)
        got = {}
        for lang in ("en", "de", "pl", "it", "he"):
            page.evaluate("(language) => it.set({}, { locale: { language } })", lang)
            page.wait_for_function("(l) => it.card._lang(it.card._hass) === l && it.tile('doors')", arg=lang, timeout=8000)
            page.wait_for_timeout(300)
            for width in (460, 374, 343, 299):
                got[lang, width] = page.evaluate("""async (w) => {
                    it.el.style.width = `${w}px`;
                    for (let i = 0; i < 4; i++) await new Promise((next) => requestAnimationFrame(next));
                    const box = it.root().querySelector(".tiles"), cut = [...box.querySelectorAll(".tile bdi")].filter((n) =>
                        n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 1);
                    return [box.className, new Set([...box.children].map((n) => n.offsetLeft)).size, cut.map((n) => n.textContent)];
                }""", width)
        return got

    got = _browse(run)
    assert not any(cut for _, _, cut in got.values()), {k: v for k, v in got.items() if v[2]}
    for (lang, width), (step, columns, _) in got.items():
        assert columns == (2 if "pairs" in step else 4), (lang, width, step, columns)
    assert got["en", 374][0] == got["he", 374][0] == "tiles", got
    assert got["de", 374][0] == "tiles" and "pairs" in got["pl", 299][0], got


def test_a_tile_that_stands_for_four_says_nothing_it_does_not_know():
    """"OK" is all four tires, and "Closed" all the doors: with one of them
    unread, the tile says so."""
    kpa = {"unit_of_measurement": "kPa"}
    tires = {f"sensor.tire_{c}": ["230", kpa] for c in ("front_left", "front_right", "rear_left", "rear_right")}

    def run(page, asked):
        _open(page, car=tires)
        out = []
        for change in ({}, {"sensor.tire_rear_left": "unknown"}, {"sensor.tire_front_right": ["150", kpa]},
                       {"lock.doors": "unavailable"}, {"binary_sensor.door_driver": "unknown"},
                       {"lock.doors": "locked"}, {"binary_sensor.door_rear_left": "on"}):
            page.evaluate("(c) => it.set(c)", change)
            out.append(page.evaluate("() => [it.tile('tires'), it.tile('doors')]"))
        return out

    got = _browse(run)
    assert got == [["OK", "Locked"], ["—", "Locked"], ["1 low", "Locked"], ["1 low", "Closed"],
                   ["1 low", "—"], ["1 low", "Locked"], ["1 low", "1 open"]], got


def test_the_cable_goes_in_where_the_car_has_its_port():
    """An EX5 charges at its front right, an EX2 or E2 at its rear left and a
    Starray at its rear right. The integration knows no model, so the car's
    name decides, and `charge_port:` over it."""
    def run(page, asked):
        page.evaluate("""() => { window.portOf = (cfg, name) => {
            const el = document.createElement("geely-car-3d"), hass = window.mkHass({});
            hass.devices = { d: { name } };
            el.setConfig(cfg); el.hass = hass;
            return el._portAt();
        }; }""")
        _open(page, until=_READY)
        cases = [({}, "Geely EX5"), ({}, "Geely EX2 Max"), ({}, "my_e2"), ({}, "Starray EM-i"),
                 ({}, "Family car"), ({"charge_port": "RL"}, "Geely EX5"),
                 ({"charge_port": "roof"}, "Geely EX5"), ({"name": "The EX2"}, "Family car")]
        return [page.evaluate("([c, n]) => portOf(c, n)", list(c)) for c in cases]

    assert _browse(run) == ["fr", "rl", "rl", "rr", "fr", "rl", "fr", "rl"]


def test_a_corner_learned_late_moves_the_port():
    """The car's name can reach the card after its view, and `charge_port:`
    can change while the view is on its way: the corner is part of the model,
    which is then drawn anew."""
    def run(page, asked):
        _open(page)
        port = lambda: page.evaluate("() => [it.card._port3, it.view.model.port.dot[0].map(Math.sign).join()]")
        out = [port()]
        page.evaluate("() => { window.first = it.view; it.set({}, { devices: { d: { name: 'Geely EX2' } } }); }")
        page.wait_for_function("() => it.view && it.view !== first && it.view.frames > 0", timeout=20000)
        out.append(port())
        # Any other change of the devices keeps the view.
        page.evaluate("() => { window.second = it.view; it.set({}, { devices: { d: { name: 'My EX2' } } }); }")
        kept = page.evaluate("() => it.view === second")
        # Asked for with one corner, wanted with another by the time it is there.
        page.evaluate("""() => { it.card._closeView(); it.card._openView();
            it.el.setConfig({ charge_port: "rr", animations: false }); }""")
        page.wait_for_function("() => it.view && it.view.frames > 0", timeout=20000)
        return [*out, port()], kept

    ports, kept = _browse(run)
    assert ports == [["fr", "1,1,1"], ["rl", "-1,1,-1"], ["rr", "-1,1,1"]], ports
    assert kept is True


def test_another_car_on_the_card_starts_from_its_own_state():
    """Pointed at a second car, the card shows that one as it stands: no door
    swings from the one car's state to the other's, no lamp flashes as if a
    car had just been locked, mirrors folded by the first one's lock do not
    stay so for a lock nobody has read, and a question asked for the one is
    not answered for the other."""
    def run(page, asked):
        _open(page, moving=True, cfg={"prefix": "car"}, car={"binary_sensor.door_driver": "on"})
        page.evaluate("""() => {
            const states = { ...it.hass.states }, entities = { ...it.hass.entities };
            for (const id in it.hass.states) {
                const own = id.replace(".car_", ".van_");
                states[own] = { ...it.hass.states[id], entity_id: own };
                entities[own] = { platform: "geely_connect", device_id: "v" };
            }
            states["lock.van_doors"].state = "unlocked";
            states["binary_sensor.van_door_driver"].state = "off";
            it.set({}, { states, entities });
        }""")
        _settle(page)
        there = page.evaluate("""() => {
            const flash = it.view.flashAt;
            it.card._hold3("fl");
            const asked = it.sheet() !== null;
            it.el.setConfig({ prefix: "van" });
            return [it.view.now.dfl, it.view.now.fold, it.view.flashAt === flash, it.tile("doors"), asked, it.sheet()];
        }""")
        page.evaluate("() => { it.el.setConfig({ prefix: 'car' }); }")
        back = page.evaluate("() => it.view.now.fold")
        page.evaluate("() => { it.hass.states['lock.van_doors'].state = 'unavailable'; it.el.setConfig({ prefix: 'van' }); }")
        return there, back, page.evaluate("() => it.view.now.fold")

    assert _browse(run) == ([0, 0, True, "Unlocked", True, None], 1, 0)


def test_the_charge_port_shows_the_rows_the_other_cards_do():
    """Drawn by the same function, `charge_time_format:` included, so that a
    row added there is not forgotten here."""
    def run(page, asked):
        _open(page, cfg={"charge_time_format": "hm"}, car={
            "sensor.charger_connection": "Charging",
            "sensor.charging_power": ["7.4", {"unit_of_measurement": "kW"}],
            "sensor.time_to_full_charge": ["249", {"unit_of_measurement": "min"}],
            "sensor.range_at_full_charge": ["420", {"unit_of_measurement": "km"}]})
        page.evaluate("() => it.card._select3('port')")
        return page.evaluate("""() => {
            const read = (box) => [...box.querySelectorAll(".row")]
                .map((r) => [...r.children].map((c) => c.textContent).join(" "));
            const top = document.createElement("geely-card-top");
            top.setConfig({ charge_time_format: "hm" }); top.hass = it.hass;
            return [read(it.root().querySelector(".panel")), read(top.shadowRoot.querySelector(".grid"))];
        }""")

    rows, theirs = _browse(run)
    assert rows == theirs and len(rows) >= 4, (rows, theirs)
    assert "Time to full 4h 9m" in rows, rows


def test_the_readings_of_no_part_are_behind_one_button():
    """The trip and the service, and the fuel of a car with a tank, with the
    rows the card from above draws. They stay open over an update, a service
    that is due is said on the button, and the header of a car with a tank
    names the range it shows."""
    km = {"unit_of_measurement": "km"}
    trip = {"sensor.total_mileage": ["18240", km], "sensor.trip_meter": ["312", km],
            "sensor.days_to_service": ["210", {"unit_of_measurement": "d"}]}

    def run(page, asked):
        _open(page, car=trip, **run.opts)
        look = """() => {
            const read = (box) => [...box.querySelectorAll(".row")]
                .map((r) => [...r.children].map((c) => c.textContent).join(" "));
            const top = document.createElement("geely-card-top"), more = it.root().querySelector(".more");
            top.setConfig({}); top.hass = it.hass;
            return { said: more.innerText.trim(), open: more.getAttribute("aria-expanded"),
                due: more.classList.contains("warn"), rows: read(it.root().querySelector(".panel")),
                top: read(top.shadowRoot), head: ["kind", "level", "split"].map((k) => it.card._r(k).textContent) };
        }"""
        shut = page.evaluate(look)
        page.evaluate("() => it.root().querySelector('.more').focus()")
        page.keyboard.press("Enter")
        page.evaluate("() => it.set({ 'sensor.days_to_service': '12' })")
        opened = page.evaluate(look)
        focus = page.evaluate("() => it.root().activeElement.className")
        return shut, opened, focus

    run.opts = {}
    shut, opened, focus = _browse(run)
    assert (shut["said"], shut["open"], shut["due"], shut["rows"]) == ("Trip & health", "false", False, []), shut
    assert opened["said"].startswith("Trip & health · Service in 12 d") and opened["due"], opened
    assert opened["open"] == "true" and focus == "more warn", (opened, focus)
    assert "Odometer 18240 km" in opened["rows"], opened["rows"]
    assert [r for r in opened["top"] if r in opened["rows"]] == opened["rows"], opened
    assert shut["head"][0] == shut["head"][2] == "" and shut["head"][1].endswith("%"), shut["head"]
    run.opts = {"fuel": {}}
    shut, opened, _ = _browse(run)
    assert shut["said"] == "Fuel · Trip & health", shut
    assert {"Fuel level 31 L", "Fuel range 480 km", "Odometer 18240 km"} <= set(opened["rows"]), opened["rows"]
    assert set(opened["rows"]) <= set(opened["top"]), opened
    assert "range" in shut["head"][0] and "fuel" in shut["head"][1] and "fuel" in shut["head"][2], shut["head"]


def test_the_car_can_be_alone_on_the_card():
    """`hide: [details]` draws nothing under the car and `hide: [header]`
    nothing above it, and the view then goes to the card's edge. What is left
    does what it did: a marker says its part's state, a tap goes to the part,
    a hold asks and its answer sends, and while the car is driven a hold says
    why there is nothing to press, and so does a question it drives off from.
    A change of the option draws the rest again, round the same view, and a
    question open then closes with the camera back where it was. The keyboard
    has the same actions from a marker."""
    look = """() => {
        const shell = it.root().querySelector(".shell"), view = it.root().querySelector(".view");
        const a = shell.getBoundingClientRect(), b = view.getBoundingClientRect();
        return { parts: ["head", "tiles", "panel", "footer"].filter((c) => shell.querySelector("." + c)),
                 under: Math.round(a.bottom - b.bottom), over: Math.round(b.top - a.top),
                 same: it.view === window.first && view.contains(first.canvas), size: it.el.getCardSize() };
    }"""

    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        page.evaluate("() => { window.first = it.view; }")
        out = {"whole": page.evaluate(look)}
        for name, hide in (("no details", ["details"]), ("no header", ["Header"]),
                           ("whole again", []), ("alone", ["header", "details"])):
            page.evaluate("(hide) => it.el.setConfig({ cooldown: 0, animations: false, hide })", hide)
            out[name] = page.evaluate(look)
        _settle(page)
        page.mouse.click(*page.evaluate("() => it.spot('fl')"))
        out["tap"] = page.evaluate("() => [it.card._sel, it.sheet(), it.calls.length]")
        page.evaluate("() => { it.card._select3(null); it.set({ 'binary_sensor.door_driver': 'on' }); }")
        _settle(page)
        out["marker"] = page.evaluate("() => it.root().querySelector('.spot[data-part=fl]').textContent")
        _hold(page, "fl")
        page.evaluate("() => it.root().querySelector('[data-do=unlock]').click()")
        _read(page)
        page.evaluate("() => it.root().querySelector('[data-yes]').click()")
        out["sent"] = page.evaluate("() => [it.calls, it.sheet()]")
        page.evaluate("() => { it.set({ 'sensor.speed': '50', 'sensor.engine_state': 'Running' }); it.card._hold3('fl'); }")
        out["moving"] = page.evaluate("""() => [it.sheet(), it.root().querySelectorAll("[data-do],[data-yes]").length,
            it.root().querySelectorAll(".driving").length]""")
        out["drives off"] = page.evaluate("""() => {
            it.card._shut3();
            it.set({ "sensor.speed": "0", "sensor.engine_state": "Off" });
            it.card._hold3("trunk");
            const asked = it.sheet();
            it.set({ "sensor.speed": "12", "sensor.engine_state": "Running" });
            return [asked, it.sheet(), it.root().querySelectorAll("[data-do],[data-yes]").length];
        }""")
        page.evaluate("() => { it.set({ 'sensor.speed': '0', 'sensor.engine_state': 'Off' }); it.card._select3(null); }")
        _settle(page)
        out["changed while asked"] = page.evaluate("""() => {
            const was = { ...it.view.to };
            it.card._hold3("trunk");
            const back = it.view.to.zoom < was.zoom && it.sheet() !== null;
            it.el.setConfig({ cooldown: 0, animations: false, hide: ["details"] });
            const off = ["yaw", "pitch", "zoom", "x", "y", "z"].filter((k) => Math.abs(it.view.to[k] - was[k]) > 1e-6);
            return [back, it.sheet(), off];
        }""")
        page.evaluate("() => it.root().querySelector('.spot[data-part=fl]').focus()")
        page.keyboard.press("Shift+F10")
        out["keyboard"] = page.evaluate("() => it.sheet()")
        out["calls"] = page.evaluate("() => it.calls.length")
        return out

    got = _browse(run)
    every = ["head", "tiles", "panel", "footer"]
    for name, parts in (("whole", every), ("no details", ["head"]), ("no header", every[1:]),
                        ("whole again", every), ("alone", [])):
        seen = got[name]
        assert seen["parts"] == parts and seen["same"] is True, (name, seen)
        # One pixel is the card's border.
        assert (seen["over"] == 1) is ("head" not in parts), (name, seen)
        assert (seen["under"] == 1) is ("footer" not in parts), (name, seen)
    sizes = [got[name]["size"] for name in ("whole", "no header", "no details", "alone")]
    assert sizes == sorted(set(sizes), reverse=True) and sizes[0] == 11, sizes
    assert got["tap"] == ["fl", None, 0], got["tap"]
    assert got["marker"] == "Open", got["marker"]
    assert got["sent"] == [[["lock", "unlock", "doors"]], None], got["sent"]
    assert "unavailable until the car is parked" in got["moving"][0] and got["moving"][1:] == [0, 0], got["moving"]
    asked, then, buttons = got["drives off"]
    assert "Cancel" in asked and "Release" in asked, asked
    assert "unavailable until the car is parked" in then and buttons == 0, (then, buttons)
    assert got["changed while asked"] == [True, None, []], got["changed while asked"]
    assert got["keyboard"] and "Unlock" in got["keyboard"], got["keyboard"]
    assert got["calls"] == 1, got["calls"]


def test_a_transparent_card_lets_the_dashboard_show_behind_the_car():
    """`transparent: true` takes away the card's background, its border and
    the light it draws behind the car, from the start and when it is set
    later, and the shade behind a question. The empty box that keeps the
    card's place until the 3D file is there is not seen either, nor the one
    until Home Assistant's list of entities is; a card that finds no car
    says so."""
    from PIL import Image

    def run(page, asked):
        # The colour the light behind the car is made of, as a theme gives it.
        page.evaluate("""() => { document.body.style.cssText =
            "margin:0;background:rgb(200, 0, 200);--primary-text-color:#1c1c1e"; }""")
        _open(page, cfg={"transparent": True})
        corner = """() => { const r = it.root().querySelector(".view").getBoundingClientRect();
            return { x: Math.round(r.right) - 14, y: Math.round(r.top) + 4, width: 8, height: 8 }; }"""

        def colours():
            _settle(page)
            shot = page.screenshot(clip=page.evaluate(corner), animations="disabled")
            image = Image.open(io.BytesIO(shot)).convert("RGB")
            return (sorted({c for _, c in image.getcolors()}), *page.evaluate("""() => {
                const style = (of) => getComputedStyle(it.root().querySelector(of));
                return [style(".shell").borderTopColor, style(".view").backgroundImage];
            }"""))

        out = [colours()]
        for transparent in (False, True):
            page.evaluate("(transparent) => it.el.setConfig({ animations: false, transparent })", transparent)
            out.append(colours())
        page.evaluate("() => it.card._hold3('trunk')")
        out.append(page.evaluate("() => getComputedStyle(it.root().querySelector('.veil')).backgroundImage"))
        out.append(page.evaluate("""() => [true, false].map((transparent) => {
            const el = document.createElement("geely-card-3d");
            el.setConfig({ transparent });
            return getComputedStyle(document.body.appendChild(el).shadowRoot.querySelector(".shell")).visibility;
        })"""))
        out.append(page.evaluate("""() => [[true, {}], [false, {}], [true, { "light.hall": { platform: "hue" } }]].map(
            ([transparent, entities]) => {
                const el = document.createElement(it.card.localName);
                el.setConfig({ transparent });
                el.hass = { ...it.hass, entities };
                const box = document.body.appendChild(el).shadowRoot.querySelector(".shell");
                return [getComputedStyle(box).visibility, box.textContent.includes("No Geely vehicle found")];
            })"""))
        return out

    clear, plain, again, veil, waiting, early = _browse(run)
    page_colour, no_colour = (200, 0, 200), "rgba(0, 0, 0, 0)"
    assert clear == again == ([page_colour], no_colour, "none"), (clear, again)
    assert page_colour not in plain[0] and plain[1] != no_colour and "gradient" in plain[2], plain
    assert veil == "none" and waiting == ["hidden", "visible"], (veil, waiting)
    assert early == [["hidden", False], ["visible", False], ["visible", True]], early


def test_the_3d_cards_words_in_a_colour_can_be_read_on_a_light_theme():
    """The status line, the tiles, a part's own panel and the sheet over the
    car, each in the accent, the amber or the red as the car has it."""
    charging = {key.replace("car_", "", 1): state for key, state in _ON_CHARGE.items()}
    cars = {
        "a flat tire": (("tires", "tfl", "trr", "doors", "fl"), {
            "tires": ["90", "240", "185", "260"], "driverDoor": "on",
            "service": {"days": 5}}, {"lock.doors": "unlocked"}),
        "a low tire": (("trr",), {"tires": ["230", "240", "185", "260"]}, {}),
        "charging": (("port", "cabin"), {"climate": "heat_cool"}, charging),
        "driving": (("doors",), {"speed": "62"}, {}),
    }

    def run(page, asked):
        page.evaluate("""(source) => {
            (0, eval)(source);
            document.body.style.cssText = "margin:0;background:#fff;--primary-text-color:#212121;"
                + "--secondary-text-color:#5e5e5e;--card-background-color:#fff";
        }""", _PALE_WORDS)
        found, tones = {}, set()
        for name, (parts, opts, states) in cars.items():
            _open(page, car=states, **opts)
            for part in (None, *parts):
                if part:
                    page.evaluate("(p) => { it.card._select3(p); it.card._hold3(p); }", part)
                pale = page.evaluate("() => paleWords(it.card)")
                if pale:
                    found[f"{name}, {part or 'the card'}"] = pale
                tones |= set(page.evaluate("""() => [...it.root().querySelectorAll(
                    ".status, .tile, .mate, .ph p, .sheet h4 i, .more, .driving b")].map((e) =>
                    [...(e.closest("button, .driving, .status") || e).classList].join(".") + " " + e.localName)"""))
            page.evaluate("() => it.el.remove()")
        return found, tones

    found, tones = _browse(run)
    assert found == {}, found
    for seen in ("status.danger div", "status.warn div", "status.charging div", "tile.bad button",
                 "tile.warn button", "tile.good button", "mate.bad button", "bad p", "warn p",
                 "good p", "bad i", "warn i", "good i", "more.warn button", "driving b"):
        assert seen in tones, (seen, sorted(tones))


def test_an_older_page_shows_a_flat_tire_in_red_as_well():
    """The file is asked for when a card is about to be seen, which on a page
    left open can be after an update: the older geely-card.js in it hands over
    no word of a red for words."""
    whole = globals()["_source"]

    def older(path):
        text = whole(path)
        return text.replace("WARN_TEXT, BAD_TEXT, NUM", "WARN_TEXT, NUM") if path == MAIN else text

    def run(page, asked):
        _open(page, tires=["90", "240", "240", "240"])
        return page.evaluate("() => getComputedStyle(it.root().querySelector('.tile.bad b')).color")

    assert older(MAIN) != whole(MAIN)
    globals()["_source"] = older
    try:
        assert _browse(run) == "rgb(255, 90, 96)"
    finally:
        globals()["_source"] = whole


def test_a_language_change_rewrites_the_whole_card():
    """The card's frame is drawn once, not with every update, so a change of
    language has to draw it anew - with the view in it, which goes on."""
    def run(page, asked):
        _open(page)
        page.evaluate("() => { window.first = it.view; it.set({}, { language: 'it', locale: { language: 'it' } }); }")
        page.wait_for_function("() => it.root().querySelector('.spot[data-part=fl]').style.visibility === 'visible'",
                               timeout=8000)
        return page.evaluate("""() => [it.view === first, it.root().querySelector("canvas") === first.canvas,
            it.root().querySelector("[data-zoom=home]").title, it.tile("doors"),
            it.root().querySelector(".view").getAttribute("aria-label").slice(0, 11)]""")

    assert _browse(run) == [True, True, "Tutta l'auto", "Bloccata", "L'auto in 3D"[:11]]


def test_a_line_of_the_3d_card_reads_in_order_in_a_right_to_left_page():
    """As on the other cards (test_cards_in_a_browser): in the page of an
    Urdu profile, which draws the English words, the tile of a cabin at 25
    degrees that is being cooled to 21.5 drew the two the other way round,
    21.5 then the arrow then 25, and the lines that start with a number came
    out in pieces. Every line of the card, of each part's panel and of its
    questions reads as it is written, and a part's word or name too long for
    its place even so (no phone is that narrow) is cut at its end: "Unplugged"
    lost its first letters, and read "plugged". A word that has room stands
    where the page's lines begin, on the right.

    The Hebrew words are read from the right, on the drawing too, whose own
    places are counted from the left: its marks, its hint and its questions
    take the direction of their words."""
    unit = lambda value, of: [value, {"unit_of_measurement": of}]
    car = {"sensor.interior_temperature": unit("25", DEG_C),
           "sensor.exterior_temperature": unit("-3", DEG_C),
           "climate.climate": ["heat_cool", {"temperature": 21.5, "min_temp": 15.5,
                                             "max_temp": 28.5, "preset_mode": "none"}],
           "sensor.tire_rear_left": unit("176", "kPa"),
           "sensor.charger_connection": "Charging", "sensor.charging_power": unit("7.4", "kW"),
           "sensor.time_to_full_charge": unit("249", "min"),
           "sensor.pack_power": unit("-3.2", "kW"), "sensor.total_mileage": unit("18240", "km"),
           "time.scheduled_charging_start": "22:00:00", "time.scheduled_charging_end": "06:00:00",
           "cover.all_windows": ["open", {"open_windows": ["rear_left"], "current_position": 8}]}

    def run(page, asked, lang):
        page.evaluate("""([lines, own]) => {
            document.dir = "rtl";
            const tag = document.createElement("script");
            tag.textContent = lines;
            document.head.append(tag);
            window.own = own;
        }""", [_DRAWN_LINES + _CUT_LINES,
              {"language": lang, "time_format": "24", "time_zone": "local"}])
        _open(page, car=car, cfg={"name": "2026 EX5 (blue)!"},
              fuel={}, seats={}, service={"days": "21", "km": "820"})
        return page.evaluate("""() => {
            const apart = own.language === "he", read = (el) => drawnLines(el, apart);
            const out = {}, panel = () => read(it.root().querySelector(".panel"));
            it.set({}, { language: own.language, locale: own });
            out.card = read(it.root());
            for (const part of ["doors", "tires", "hood", "trunk", "roof", "port", "cabin", "lights"]) {
                it.card._select3(part);
                out[part] = panel();
            }
            it.card._select3("doors");
            it.card._onAction("windows_open");
            out["the windows, asked twice"] = panel();
            it.card._select3(null);
            it.root().querySelector("[data-more]").click();
            out["the readings"] = panel();
            for (const part of ["doors", "port", "cabin", "tfl"]) {
                it.card._hold3(part);
                out["actions, " + part] = read(it.root().querySelector(".sheet"));
                it.card._shut3();
            }
            it.card._hold3("trunk");
            out["the trunk's question"] = read(it.root().querySelector(".sheet"));
            it.card._shut3();
            it.root().querySelector(".view").dispatchEvent(new WheelEvent("wheel", { deltaY: 60 }));
            out["the hint"] = read(it.root().querySelector(".hint").parentElement);
            it.set({ "binary_sensor.trunk": "on", "binary_sensor.hood": "on",
                     "sensor.charger_connection": "Unplugged", "sensor.charging_power": "0",
                     "sensor.combined_range": "unavailable", "sensor.electric_range": "unavailable",
                     "sensor.fuel_range": "unavailable", "sensor.distance_to_service": "unavailable" });
            it.card._select3(null);
            out["two open, no range"] = read(it.root());
            // Climate on with no goal, and the car on its way.
            it.set({ "climate.climate": ["heat_cool", { preset_mode: "none" }],
                     "sensor.interior_temperature": ["-5", { unit_of_measurement: "°C" }] });
            out["no goal"] = read(it.root());
            it.set({ "binary_sensor.trunk": "off", "binary_sensor.hood": "off",
                     "sensor.speed": ["63", { unit_of_measurement: "km/h" }],
                     "sensor.engine_state": "Running" });
            out.moving = read(it.root());
            it.set({ "sensor.speed": "0", "sensor.engine_state": "Off" });
            const end = (el) => {
                const r = document.createRange();
                r.selectNodeContents(el.querySelector("bdi") || el);    // the letters, not their box
                return el.getBoundingClientRect().right - r.getBoundingClientRect().right;
            };
            it.el.style.fontFamily = "Arial,sans-serif";    // a wide font leaves no room
            out.short = [...it.root().querySelectorAll(".tile span, .tile b")].map((el) => [el.textContent, end(el)]);
            it.el.style.cssText = "display:block;width:220px;font-family:Arial,sans-serif";
            it.card._fitActions();
            out.whole = cutLines(it.root().querySelector(".tiles"));
            it.el.style.width = "110px";
            it.card._select3("doors");
            out.cut = cutLines(it.root().querySelector(".tiles"));
            Object.assign(out.cut, cutLines(it.root().querySelector(".tiles")),
                          cutLines(it.root().querySelector(".mates")));
            return out;
        }""")

    for lang, turned, too_long, lines_of_it in (
            ("ur", str, {"Unplugged", "Passenger door"},
             ("25%s%s21.5%s" % (DEGREE, ARROW, DEGREE), "7.4kW", "1low",
              "61%%%s62%%fuel" % MID, "256EV%s480fuel" % MID, "2openingsopen",
              "12Vbattery", "21d/820km", "-3.2kW", "22:00%s06:00(off)" % ARROW,
              "Pressuresasthecarlastreportedthem.", "sure?", DASH + "km",
              "2026EX5(blue)!", "Closewindows", "Releasethetrunklatch?",
              "Ctrl+scrolltozoom", "-5%s%son" % (DEGREE, MID), "Driving%s63km/h" % MID,
              "Fuel%sTrip&health%sServicein21d/%s" % (MID, MID, DASH))),
            ("he", _from_the_right, {"לא מחובר", "דלת אחורית ימנית"},
             ("25%s%s21.5%s" % (DEGREE, ARROW, DEGREE), "1בלחץנמוך", "נמוך%s176" % MID,
              "הסוללהבטעינה%s7.4kW" % MID, "256בחשמל%s480בדלק" % MID, "פתוחיםברכב:2",
              "מצבר12V", "22:00%s06:00(כבוי)" % ARROW, "לאשר?",
              "לחץהאווירבצמיגיםלפיהדיווחהאחרוןשלהרכב.", "סגירתחלונות",
              "תאמטען:לשחרראתהנעילה?", "גלילהעםCtrlלהגדלהולהקטנה",
              "-5%s%sפועל" % (DEGREE, MID), "בנסיעה%s63km/h" % MID,
              "דלק%sנסיעהומצבהרכב%sטיפולבעוד21d/%s" % (MID, MID, DASH)))):
        got = _browse(lambda page, asked: run(page, asked, lang))
        cut, short = got.pop("cut"), got.pop("short")
        assert got.pop("whole") == {}, lang
        assert too_long <= set(cut), (lang, cut)
        assert all(seen == {"first": True, "last": False, "dots": True}
                   for seen in cut.values()), (lang, cut)
        assert len(short) == 16 and all(abs(gap) < 1.5 for _, gap in short), (lang, short)
        faults = [(where, text, drawn, turned(text)) for where, lines in got.items()
                  for text, drawn in lines if drawn != turned(text)]
        assert faults == [], (lang, faults)
        seen = {text for lines in got.values() for text, _ in lines}
        for text in lines_of_it:
            assert text in seen, (lang, text, sorted(seen))


def test_a_name_and_a_colour_are_never_markup():
    """A device's name, a translated state and the card's own settings are
    text to it, whatever is in them."""
    evil = "<img src=x onerror=\"window.hit = 1\">"

    def run(page, asked):
        page.evaluate("""([evil, car]) => {
            window.it = garage({}, { color: "red; background: url(x)", charge_port: evil, name: evil,
                                     hide: evil, nav: [evil] }, car);
            it.set({ "sensor.charging_power": ["7", { unit_of_measurement: evil }],
                     "sensor.charger_connection": "Charging", "sensor.battery": [evil, {}],
                     "lock.doors": evil });
        }""", [evil, _WHOLE_CAR])
        page.wait_for_function(_READY, timeout=20000)
        for part in ("doors", "port", "cabin", "tires", "trunk", "roof", "hood", "lights"):
            page.evaluate("(p) => { it.card._select3(p); it.card._hold3(p); }", part)
        page.wait_for_timeout(200)
        return page.evaluate("""() => [window.hit || 0, it.root().querySelectorAll("img").length,
            it.root().querySelector(".title").textContent, it.view.paint.map((n) => n.toFixed(2)).join()]""")

    hit, images, title, paint = _browse(run)
    assert hit == 0 and images == 0, (hit, images)
    assert title == evil, title
    assert paint == "0.56,0.60,0.65", "a colour the browser refuses leaves the paint alone"


def test_the_paint_is_a_colour_in_any_of_the_usual_forms():
    """A name, a hex number, rgb() and hsl(), as the README says. A form the
    browser reads but writes in another space, such as oklch(), leaves the
    paint alone, as a colour it does not know does."""
    def run(page, asked):
        _open(page, cfg={"color": "#336699"}, until=_READY)
        out = [page.evaluate("() => it.view.paint.map((n) => Math.round(n * 255)).join()")]
        for color in ("rebeccapurple", "rgb(10 20 30)", "hsl(120, 100%, 25%)", "oklch(60% .2 30)", "no colour", ""):
            page.evaluate("(c) => it.el.setConfig({ color: c })", color)
            out.append(page.evaluate("() => it.view.paint.map((n) => Math.round(n * 255)).join()"))
        return out

    got = _browse(run)
    silver = "143,153,164"
    assert got == ["51,102,153", "102,51,153", "10,20,30", "0,128,0", silver, silver, silver], got


# --------------------------------------------------------------- a finger on it ---

def test_a_tap_picks_the_part_under_it_and_a_drag_only_turns():
    def run(page, asked):
        _open(page)
        out = {}
        # Points on the skin of the model, clear of the markers.
        for part, at in (("hood", [1.45, 1.15, -.45]), ("fl", [.6, .62, -.93]), ("trl", [-1.33, .374, -.95])):
            page.evaluate("() => it.card._select3(null)")
            _settle(page)
            x, y = page.evaluate("""(at) => { const q = it.view.project("body", at, [0, 1, 0]);
                const r = it.root().querySelector(".view").getBoundingClientRect();
                return [r.x + q.x, r.y + q.y]; }""", at)
            page.mouse.click(x, y)
            out[part] = page.evaluate("() => it.card._sel")
        page.evaluate("() => it.card._select3(null)")
        _settle(page)
        # A machine too slow to bring the first move within the half second that
        # makes a press a long one opens the part's actions: then once more.
        for _ in range(6):
            yaw = page.evaluate("() => it.view.cam.yaw")
            x, y = page.evaluate("() => it.spot('fl')")
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + 80, y + 6, steps=6)
            page.mouse.up()
            if page.evaluate("() => it.sheet() === null"):
                break
            page.evaluate("() => { it.card._shut3(); it.card._select3(null); }")
            page.wait_for_function("() => !it.card._moved3", timeout=4000)
            _settle(page)
        out["turned"] = abs(page.evaluate("() => it.view.cam.yaw") - yaw) > .2
        out["picked"] = page.evaluate("() => it.card._sel")
        _settle(page)
        # Beside the car: back to the whole of it.
        page.evaluate("() => it.card._select3('hood')")
        page.evaluate("() => it.card._select3('fl')")
        _settle(page)
        r = page.evaluate("() => { const r = it.root().querySelector('.view').getBoundingClientRect(); return [r.x, r.y]; }")
        page.mouse.click(r[0] + 4, r[1] + 4)
        out["beside"] = page.evaluate("() => it.card._sel")
        return out

    got = _browse(run)
    assert got == {"hood": "hood", "fl": "fl", "trl": "trl", "turned": True,
                   "picked": None, "beside": None}, got


def test_the_wheel_scrolls_the_page_unless_ctrl_is_held():
    """A card that swallows the wheel stops the page under the pointer. Two
    fingers, and the buttons, zoom as well."""
    def run(page, asked):
        page.evaluate("() => { document.body.style.height = '4000px'; }")
        _open(page)
        zoom = lambda: page.evaluate("() => it.view.to.zoom")
        r = page.evaluate("() => { const r = it.root().querySelector('.view').getBoundingClientRect(); return [r.x + 150, r.y + 120]; }")
        page.mouse.move(*r)
        page.mouse.wheel(0, 60)
        page.wait_for_function("() => scrollY > 0", timeout=4000)
        plain, hint = zoom(), page.evaluate("() => it.root().querySelector('.hint').textContent")
        page.evaluate("() => scrollTo(0, 0)")
        page.keyboard.down("Control")
        page.mouse.wheel(0, -240)
        page.keyboard.up("Control")
        page.wait_for_function("() => it.view.to.zoom > 1.1", timeout=4000)
        stayed = page.evaluate("() => scrollY")
        page.evaluate("() => it.card._select3(null)")
        _settle(page)
        page.evaluate("""([x, y]) => {
            const el = it.root().querySelector(".view");
            const ev = (type, id, dx) => el.dispatchEvent(new PointerEvent(type, { pointerId: id,
                pointerType: "touch", clientX: x + dx, clientY: y, bubbles: true, composed: true }));
            ev("pointerdown", 21, -40); ev("pointerdown", 22, 40);
            for (let i = 1; i <= 10; i++) { ev("pointermove", 21, -40 - i * 5); ev("pointermove", 22, 40 + i * 5); }
            ev("pointerup", 21, -90); ev("pointerup", 22, 90);
        }""", r)
        pinched = zoom()
        # Until then a click could be the fingers' own.
        page.wait_for_function("() => !it.card._moved3", timeout=4000)
        page.evaluate("() => it.root().querySelector('[data-zoom=home]').click()")
        home = zoom()
        page.evaluate("() => it.root().querySelector('[data-zoom=in]').click()")
        return plain, hint, stayed, round(pinched, 2), home, round(zoom(), 2)

    plain, hint, stayed, pinched, home, button = _browse(run)
    assert plain == 1 and hint == "Ctrl + scroll to zoom", (plain, hint)
    assert stayed == 0, "Ctrl and the wheel belong to the car"
    assert pinched == 2.25 and home == 1 and button == 1.35, (pinched, home, button)


def test_a_long_press_opens_a_parts_actions_and_sends_nothing_by_itself():
    """Asked for in so many words: a tap only shows, a long press offers, and
    the action is confirmed. The two halves of a double tap are not a
    confirmation, as nowhere on these cards (CONFIRM_GAP_MS)."""
    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        out = {}
        page.mouse.click(*page.evaluate("() => it.spot('fl')"))
        out["tap"] = page.evaluate("() => [it.card._sel, it.sheet(), it.calls.length]")
        page.evaluate("() => it.card._select3(null)")
        _settle(page)
        page.evaluate("""() => {
            it.root().addEventListener("pointerdown", () => { window.downAt = performance.now(); }, true);
            new MutationObserver(() => { window.openAt = performance.now(); })
                .observe(it.root().querySelector(".veil"), { attributes: true });
        }""")
        _hold(page, "fl")
        out["after"] = page.evaluate("() => window.openAt - window.downAt")
        out["held"] = page.evaluate("() => [it.sheet(), it.calls.length]")
        out["twice"] = page.evaluate("""() => {
            it.root().querySelector("[data-do=unlock]").click();
            const asks = it.sheet();
            it.root().querySelector("[data-yes]").click();
            return [asks, it.sheet() !== null, it.calls.length];
        }""")
        _read(page)
        page.evaluate("() => it.root().querySelector('[data-yes]').click()")
        out["answered"] = page.evaluate("() => [it.calls, it.sheet(), it.root().querySelector('.hint').textContent]")
        return out

    got = _browse(run)
    assert got["tap"] == ["fl", None, 0], got["tap"]
    assert got["after"] > 400, "a press this short is still a tap"
    assert got["held"][1] == 0 and "Unlock" in got["held"][0] and "Open windows" in got["held"][0], got["held"]
    assert "Lock " not in got["held"][0].replace("Unlock", ""), "a locked car is not offered Lock"
    assert got["twice"][0].startswith("Unlock all the doors?"), got["twice"]
    assert got["twice"][1:] == [True, 0], got["twice"]
    assert got["answered"] == [[["lock", "unlock", "doors"]], None, "Sent: Unlock"], got["answered"]


def test_a_question_follows_the_car_and_closes_when_it_no_longer_means_that():
    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        sheet = lambda: page.evaluate("() => it.sheet()")
        out = {}
        # Nothing to do here, and it says so.
        _hold(page, "hood")
        out["none"] = sheet()
        page.evaluate("() => it.root().querySelector('[data-no]').click()")
        out["cancelled"] = sheet()
        # A car with a front trunk: one action, asked at once.
        page.evaluate("() => { it.card._select3(null); it.set({ 'button.unlock_frunk': 'unknown' }); }")
        _settle(page)
        _hold(page, "hood")
        out["one"] = sheet()
        # The action goes, and the question with it.
        page.evaluate("() => it.set({ 'button.unlock_frunk': 'unavailable' })")
        out["gone"] = sheet()
        # Its words are the car's now.
        page.evaluate("() => it.card._hold3('fl')")
        page.evaluate("() => it.set({ 'lock.doors': 'unlocked' })")
        out["follows"] = sheet()
        # Escape, with the focus back on the view.
        page.keyboard.press("Escape")
        out["escaped"] = [sheet(), page.evaluate("() => it.root().activeElement.className")]
        out["sent"] = page.evaluate("() => it.calls.length")
        return out

    got = _browse(run)
    assert "only reports" in got["none"], got["none"]
    assert got["cancelled"] is None
    assert got["one"].startswith("Release the hood?"), got["one"]
    assert got["gone"] is None, got["gone"]
    assert "Lock" in got["follows"] and "Unlock" not in got["follows"], got["follows"]
    assert got["escaped"] == [None, "view"], got["escaped"]
    assert got["sent"] == 0


def test_a_car_being_driven_takes_nothing_from_the_model():
    """The driving lock is the base card's; the way round it that this card
    adds is the long press."""
    def run(page, asked):
        _open(page, cfg={"cooldown": 0}, speed="50", engine="Running")
        _hold(page, "fl")
        moving = page.evaluate("""() => [it.sheet(), it.root().querySelectorAll("[data-do],[data-yes]").length,
            [...it.root().querySelectorAll("[data-act]")].filter((b) => !b.disabled).map((b) => b.dataset.act),
            !!it.root().querySelector(".driving")]""")
        # Asked while parked, answered after it drove off.
        page.evaluate("() => it.set({ 'sensor.speed': '0', 'sensor.engine_state': 'Off' })")
        page.evaluate("""() => { it.card._shut3(); it.card._hold3("trunk"); }""")
        _read(page)
        gone = page.evaluate("""() => {
            const yes = it.root().querySelector("[data-yes]");
            it.set({ "sensor.speed": "30" });
            yes.click();
            return [it.sheet(), it.root().querySelectorAll("[data-do],[data-yes]").length, it.calls.length];
        }""")
        return moving, gone

    moving, gone = _browse(run)
    assert "unavailable until the car is parked" in moving[0], moving
    assert moving[1] == 0 and moving[2] == [] and moving[3] is True, moving
    assert "unavailable until the car is parked" in gone[0] and gone[1:] == [0, 0], gone


def test_each_action_goes_out_once_and_as_itself():
    """Every action the long press can offer, by the state it is offered in:
    the question it asks, and the one command its Yes sends."""
    off = ["off", {"preset_mode": "none"}]
    on, warm, cool = (["heat_cool", {"temperature": t, "preset_mode": p}]
                      for t, p in ((22, "none"), (28.5, "Rapid Warming"), (15.5, "Rapid Cooling")))
    preset = ["climate", "set_preset_mode", "climate"]
    want = [
        # part, key, the car's state, the question, the command, and its preset
        ("fl", "lock", {"lock.doors": "unlocked"}, "Lock all the doors?", ["lock", "lock", "doors"], None),
        ("fl", "unlock", {"lock.doors": "locked"}, "Unlock all the doors?", ["lock", "unlock", "doors"], None),
        ("rr", "windows_open", {}, "Open all the windows?", ["cover", "open_cover", "all_windows"], None),
        ("rr", "windows_close", {"cover.all_windows": ["open", {"open_windows": ["driver"]}]},
         "Close all the windows?", ["cover", "close_cover", "all_windows"], None),
        ("trunk", "trunk", {}, "Release the trunk latch?", ["button", "press", "unlock_trunk"], None),
        ("hood", "frunk", {"button.unlock_frunk": "unknown"}, "Release the hood?",
         ["button", "press", "unlock_frunk"], None),
        ("roof", "sunroof_open", {"cover.sunroof": "closed"}, "Open the sunroof?",
         ["cover", "open_cover", "sunroof"], None),
        ("roof", "sunroof_close", {"cover.sunroof": "open"}, "Close the sunroof?",
         ["cover", "close_cover", "sunroof"], None),
        ("roof", "shade_open", {"cover.sunshade": "closed"}, "Open the shade?",
         ["cover", "open_cover", "sunshade"], None),
        ("roof", "shade_close", {"cover.sunshade": "open"}, "Close the shade?",
         ["cover", "close_cover", "sunshade"], None),
        ("port", "charging_sw", {"switch.charging": "off"}, "Start charging?",
         ["switch", "toggle", "charging"], None),
        ("port", "charging_sw", {"switch.charging": "on"}, "Stop charging?",
         ["switch", "toggle", "charging"], None),
        ("port", "sched_sw", {"switch.scheduled_charging": "off"}, "Turn the charging schedule on?",
         ["switch", "toggle", "scheduled_charging"], None),
        ("port", "sched_sw", {"switch.scheduled_charging": "on"}, "Turn the charging schedule off?",
         ["switch", "toggle", "scheduled_charging"], None),
        ("cabin", "climate", {"climate.climate": off}, "Turn the climate on?",
         ["climate", "turn_on", "climate"], None),
        ("cabin", "climate", {"climate.climate": on}, "Turn the climate off?",
         ["climate", "turn_off", "climate"], None),
        ("cabin", "rapidheat", {"climate.climate": off}, "Start rapid heating?", preset, "Rapid Warming"),
        ("cabin", "rapidcool", {"climate.climate": off},
         "Start rapid cooling? It opens the windows a crack.", preset, "Rapid Cooling"),
        ("cabin", "rapidheat", {"climate.climate": warm}, "End rapid heating?", ["climate", "turn_off", "climate"], None),
        ("cabin", "rapidcool", {"climate.climate": cool}, "End rapid cooling?", ["climate", "turn_off", "climate"], None),
        ("cabin", "defrost", {"switch.defrost": "off"}, "Turn the defrost on?",
         ["switch", "toggle", "defrost"], None),
        ("cabin", "defrost", {"switch.defrost": "on"}, "Turn the defrost off?",
         ["switch", "toggle", "defrost"], None),
        ("lights", "find", {}, "Flash the lights and sound the horn?", ["button", "press", "find_car"], None),
    ]

    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        return page.evaluate("""async (want) => {
            const nap = (ms) => new Promise((r) => setTimeout(r, ms)), out = [];
            const send = it.hass.callService;
            it.set({}, { callService: (d, s, data) => { it.preset = data.preset_mode || null; return send(d, s, data); } });
            for (const [part, key, state] of want) {
                it.set(state);
                it.calls.length = 0; it.preset = null;
                it.card._hold3(part);
                const go = it.root().querySelector(`[data-do="${key}"]`);
                if (go) go.click();
                it.card._sheet.at = -1e9;                 // read, and answered
                const asks = it.root().querySelector(".sheet h4").textContent;
                it.root().querySelector("[data-yes]").click();
                await nap(20);
                out.push([asks, JSON.parse(JSON.stringify(it.calls)), it.preset]);
            }
            return out;
        }""", [list(w[:3]) for w in want])

    got = _browse(run)
    for (part, key, state, asks, call, how), said in zip(want, got, strict=True):
        assert said == [asks, [call], how], (part, key, state, said)
    # Nothing it can offer is missing from the list above.
    src = _source(FILE)
    acts = src[src.index("      _acts3(part, d) {"):src.index("      _hold3(part) {")]
    keys = set(re.findall(r'\b(?:add|flip)\("(\w+)"', acts)) | set(re.findall(r'\["(\w+)", t\(', acts))
    assert keys == {w[1] for w in want}, keys ^ {w[1] for w in want}


def test_a_double_tap_on_whole_car_presses_nothing():
    """The first tap puts the action row where the part's panel was, and the
    second came down on the button that had arrived under the finger: the
    defrost went out, with no question. Nor is a second tap a press on a page
    too busy to have drawn the change. The same place, pressed later, is an
    ordinary press."""
    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        page.evaluate("() => it.card._select3('hood')")
        x, y = page.evaluate("""() => { const r = it.root().querySelector("[data-whole]").getBoundingClientRect();
            return [r.x + r.width / 2, r.y + r.height / 2]; }""")
        page.mouse.dblclick(x, y, delay=30)
        page.wait_for_timeout(150)
        under = page.evaluate("([x, y]) => { const b = it.root().elementFromPoint(x, y).closest('[data-act]'); "
                              "return b && b.dataset.act; }", [x, y])
        twice = page.evaluate("() => [it.card._sel, it.calls.length]")
        # The same with no frame drawn after the first tap, and a second one
        # made when that had plainly done nothing.
        page.evaluate("""() => { it.card._select3("hood"); window.frames3 = [];
            window.realRaf = window.requestAnimationFrame;
            window.requestAnimationFrame = (fn) => frames3.push(fn); }""")
        page.mouse.click(x, y)
        page.wait_for_timeout(700)
        page.mouse.click(x, y)
        stuck = page.evaluate("() => [it.card._sel, it.calls.length]")
        page.evaluate("""() => { window.requestAnimationFrame = realRaf;
            for (let i = 0; i < 2; i++) frames3.splice(0).forEach((fn) => requestAnimationFrame(fn)); }""")
        page.wait_for_function("() => performance.now() - it.card._swapped3 > 510", timeout=8000)
        page.mouse.click(x, y)
        return under, twice, stuck, page.evaluate("() => it.calls")

    under, twice, stuck, calls = _browse(run)
    assert under == "defrost" and twice == stuck == [None, 0], (under, twice, stuck)
    assert calls == [["switch", "toggle", "defrost"]], calls


def test_a_click_leaves_no_place_for_space_to_press():
    """As on the other cards (test_a_pointer_leaves_no_place_for_space_to_press):
    an update takes the focus off an action that was clicked, and leaves it on
    one that Tab led to."""
    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        place = "() => { const a = it.root().activeElement; return a && a.dataset.act; }"
        spot = page.evaluate("""() => { const r = it.root().querySelector('[data-act="unlock"]').getBoundingClientRect();
            return [r.x + r.width / 2, r.y + r.height / 2]; }""")
        page.mouse.click(*spot)
        page.wait_for_timeout(3300)
        clicked = page.evaluate(place)
        page.evaluate("() => it.set({ 'sensor.battery': '41' })")
        after = page.evaluate(place)
        page.keyboard.press("Space")
        page.wait_for_timeout(700)
        page.keyboard.press("Space")
        sent = page.evaluate("() => it.calls.length")
        page.evaluate("() => it.root().querySelector('[data-act=\"lock\"]').focus()")
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        page.evaluate("() => it.set({ 'sensor.battery': '42' })")
        page.wait_for_timeout(700)
        page.keyboard.press("Enter")
        return clicked, after, sent, page.evaluate("() => it.calls")

    clicked, after, sent, calls = _browse(run)
    assert (clicked, after, sent) == ("unlock", None, 0), (clicked, after, sent)
    assert calls == [["lock", "unlock", "doors"]], calls


def test_a_late_frame_of_an_earlier_tap_opens_no_way():
    """On a page slow enough, the frame the first of two changes had waited for
    came after the second, which then counted as seen: a tap on the button that
    had arrived under the finger went out. (A runner that slow showed it.)"""
    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        return page.evaluate("""async () => {
            const frames = [], real = window.requestAnimationFrame, rest = () => new Promise((ok) => setTimeout(ok, 600));
            window.requestAnimationFrame = (fn) => frames.push(fn);
            const draw = (list) => list.forEach((fn) => fn(performance.now()));
            const swap = () => { it.card._select3("hood"); it.root().querySelector("[data-whole]").click(); };
            const press = () => { it.root().querySelector('[data-act="defrost"]').click(); return it.calls.length; };
            swap();
            draw(frames.splice(0));
            const late = frames.splice(0);
            swap();
            draw(late);
            await rest();
            const unseen = press();
            for (let i = 0; i < 2; i++) draw(frames.splice(0));
            await rest();
            window.requestAnimationFrame = real;
            return [unseen, press()];
        }""")

    assert _browse(run) == [0, 1]


def test_a_question_cannot_be_answered_before_it_is_seen():
    """The half second counts from the frame that shows the question, not
    from the press that asked it - a page busy with something else draws it
    late - and from the release of the finger that asked. And the car can
    change while Yes is held, when nothing is drawn.

    A press that has to come too early is made by the page itself: asked for
    from here, on a busy machine it came after the half second."""
    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        page.evaluate("""() => { window.yes = () => {
            it.root().querySelector("[data-yes]").click(); return [it.sheet() !== null, it.calls.length]; }; }""")
        yes = "() => yes()"
        # A page that has drawn no frame yet.
        page.evaluate("""() => { window.frames3 = []; window.realRaf = window.requestAnimationFrame;
            window.requestAnimationFrame = (fn) => frames3.push(fn); it.card._hold3("trunk"); }""")
        page.wait_for_timeout(700)
        out = {"unseen": page.evaluate(yes)}
        out["just seen"] = page.evaluate("""() => {
            for (let i = 0; i < 2; i++) frames3.splice(0).forEach((fn) => fn(performance.now()));
            window.requestAnimationFrame = realRaf;
            return yes(); }""")
        _read(page)
        out["read"] = page.evaluate(yes)
        # Held for longer than the half second, then let go: that release may
        # bring a click, and the page may be late to it.
        page.evaluate("() => { it.calls.length = 0; it.card._select3(null); }")
        _settle(page)
        page.mouse.move(*page.evaluate("() => it.spot('lights')"))
        page.mouse.down()
        page.wait_for_function("() => it.sheet() !== null", timeout=8000)
        page.wait_for_timeout(700)
        page.evaluate("""() => addEventListener("pointerup", () => {
            it.card._moved3 = false; window.letGo = yes(); }, { once: true })""")
        page.mouse.up()
        out["let go"] = page.evaluate("() => letGo")
        # The schedule's switch goes away under a held Yes.
        page.evaluate("""() => { it.card._shut3(); it.card._hold3("port");
            it.root().querySelector('[data-do="sched_sw"]').click(); }""")
        _read(page)
        page.mouse.move(*page.evaluate("""() => {
            const r = it.root().querySelector("[data-yes]").getBoundingClientRect();
            return [r.x + r.width / 2, r.y + r.height / 2]; }"""))
        page.mouse.down()
        page.evaluate("() => it.set({ 'switch.scheduled_charging': 'unavailable' })")
        page.mouse.up()
        page.wait_for_timeout(50)
        out["gone"] = page.evaluate("() => [it.sheet() !== null, it.calls.length]")
        return out

    got = _browse(run)
    assert got == {"unseen": [True, 0], "just seen": [True, 0], "read": [False, 1],
                   "let go": [True, 0], "gone": [False, 0]}, got


def test_a_press_the_view_loses_does_not_stop_the_next():
    """A finger lifted where the view does not hear of it - the card was moved
    on the page - counted as held for good, and every later one as a second
    finger: no tap, no turn, no long press until a reload. A mouse let go
    outside asked for the actions all the same, and turned the car when it
    came back; a card taken off the page in the middle of a press put its
    question up there; and after a long press with the mouse the right button
    did nothing. Where a touch's own menu comes at its release, it came up
    over the question."""
    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        page.evaluate("""() => {
            window.finger = (type, id, [x, y]) => it.root().elementFromPoint(x, y).dispatchEvent(
                new PointerEvent(type, { pointerId: id, pointerType: "touch", isPrimary: true,
                    clientX: x, clientY: y, bubbles: true, composed: true }));
            window.nap = (ms) => new Promise((r) => setTimeout(r, ms));
        }""")
        out = {}
        out["moved"] = page.evaluate("""async () => {
            finger("pointerdown", 31, it.spot("fl"));
            await nap(100);
            document.body.append(it.el);                    // moved; the finger goes up elsewhere
            await nap(700);
            it.card._shut3();
            finger("pointerdown", 32, it.spot("fl"));
            await nap(600);
            const open = it.sheet() !== null;
            finger("pointerup", 32, it.spot("trl"));
            await nap(120);
            it.card._shut3();
            return open;
        }""")
        out["taken off"] = page.evaluate("""async () => {
            finger("pointerdown", 33, it.spot("fl"));
            await nap(100);
            it.el.remove();
            await nap(600);
            const there = it.card._sheet;
            document.body.append(it.el);
            return there;
        }""")
        page.wait_for_function(_AT_REST, timeout=20000)
        # The mouse goes out of the view before the press is long enough, and
        # comes back with no button down. The car is under all of the view.
        x, y = page.evaluate("""() => { window.pick = it.view.pick;
            it.view.pick = () => ({ part: "fl", glass: false, p: [0, 1, -1] });
            const r = it.root().querySelector(".view").getBoundingClientRect(); return [r.right, r.y + 20]; }""")
        yaw = page.evaluate("() => it.view.cam.yaw")
        page.evaluate("""() => { let down = 0; window.within = 0;
            addEventListener("pointerdown", () => { down = performance.now(); }, true);
            addEventListener("pointerout", () => { within = performance.now() - down; }, true); }""")
        for _ in range(6):          # a busy machine is too late with the move: once more
            page.mouse.move(x - 2, y)
            page.mouse.down()
            page.mouse.move(x + 3, y)
            if page.evaluate("() => within") < 400:
                break
            page.mouse.up()
            page.evaluate("() => it.card._shut3()")
        else:
            raise AssertionError("the mouse was late six times")
        page.wait_for_timeout(650)
        out["left"] = page.evaluate("() => it.sheet()")
        page.mouse.up()
        page.mouse.move(x - 60, y + 30, steps=4)
        out["back"] = page.evaluate("(yaw) => it.view.cam.yaw === yaw && !it.card._moved3", yaw)
        page.evaluate("() => { it.view.pick = window.pick; }")
        # A long press, its actions closed, then the right button.
        _hold(page, "fl")
        page.evaluate("() => it.card._shut3()")
        _settle(page)
        page.mouse.click(*page.evaluate("() => it.spot('hood')"), button="right")
        out["right"] = page.evaluate("() => it.sheet() !== null && it.card._sheet.part")
        out["menus"] = page.evaluate("""() => ["touch", "mouse"].map((pointerType) =>
            it.root().querySelector(".sheet").dispatchEvent(new PointerEvent("contextmenu",
                { pointerType, bubbles: true, composed: true, cancelable: true })))""")
        return out

    got = _browse(run)
    assert got == {"moved": True, "taken off": None, "left": None, "back": True, "right": "hood",
                   "menus": [False, True]}, got


# ------------------------------------------------------- what was asked, and done ---

def test_a_part_breathes_until_its_state_changes():
    """A command is seen on the model at once, as something asked: the part it
    is for breathes. The lock entity reads "unlocking" as soon as the gateway
    takes the command, and the vent switch "on": neither is an answer from
    the car, and the part breathes on."""
    def run(page, asked):
        _open(page, cfg={"cooldown": 0})
        waits = lambda: page.evaluate("() => it.view.wait && it.view.wait.parts.join()")
        out = {}
        for key, change, name in (
                ("unlock", {"lock.doors": "unlocking"}, "unlocking"),
                (None, {"lock.doors": "unlocked"}, "unlocked"),
                ("windows_open", {"cover.all_windows": ["open", {"open_windows": ["driver"]}]}, "windows"),
                ("vent", {"switch.window_ventilation": "on"}, "vent asked"),
                (None, {"cover.all_windows": ["open", {"open_windows": ["driver"], "current_position": 8}]}, "vented"),
                ("charging_sw", {"sensor.charger_connection": "Charging"}, "charging"),
                ("climate", {"climate.climate": ["heat_cool", {"temperature": 28}]}, "climate"),
                ("trunk", {"binary_sensor.trunk": "on"}, "trunk")):
            if key:
                page.evaluate("(k) => it.card._onAction(k, true)", key)
            asked_for = waits()
            page.evaluate("(c) => it.set(c)", change)
            out[name] = [asked_for, waits()]
        # Refused, it stops as well.
        begun = page.evaluate("""() => {
            garage.answer = () => Promise.reject(new Error("no"));
            it.card._onAction("defrost", true);
            return it.view.wait && it.view.wait.parts.join();
        }""")
        page.wait_for_function("() => !it.view.wait", timeout=4000)
        out["refused"] = [begun, None]
        return out

    before = "window.addEventListener('unhandledrejection', (ev) => ev.preventDefault());"
    got = _browse(run, before=before)
    doors = "fl,fr,rl,rr"
    assert got["unlocking"] == [doors + ",ml,mr", doors + ",ml,mr"], got["unlocking"]
    assert got["unlocked"][1] is None, got["unlocked"]
    assert got["windows"] == [doors, None], got["windows"]
    assert got["vent asked"] == [doors, doors] and got["vented"][1] is None, (got["vent asked"], got["vented"])
    assert got["charging"] == ["port,flap,cable", None], got["charging"]
    assert got["climate"] == ["cabin", None], got["climate"]
    assert got["trunk"] == ["trunk", None], got["trunk"]
    assert got["refused"] == ["cabin", None], got["refused"]


def test_nothing_is_said_to_be_sent_that_was_not():
    """A command the card holds back - another one is still under way - is not
    announced as sent, and the model does not wait for its answer."""
    def run(page, asked):
        _open(page, cfg={"cooldown": 30})
        return page.evaluate("""() => {
            it.card._onAction("find", true);
            const first = it.calls.length;
            it.card._hold3("trunk");
            const off = it.root().querySelector("[data-yes]").disabled;
            it.card._sheet.at = -1e9;
            it.root().querySelector("[data-yes]").disabled = false;
            it.root().querySelector(".hint").textContent = "";
            it.root().querySelector("[data-yes]").click();
            return [first, off, it.calls.length, it.root().querySelector(".hint").textContent, it.view.wait];
        }""")

    assert _browse(run) == [1, True, 1, "", None]


def test_the_keyboard_turns_the_car_and_the_focus_is_not_lost():
    def run(page, asked):
        _open(page)
        page.evaluate("() => it.root().querySelector('.view').focus()")
        yaw = page.evaluate("() => it.view.cam.yaw")
        page.keyboard.press("ArrowRight")
        turned = page.evaluate("() => it.view.cam.yaw") - yaw
        page.keyboard.press("+")
        zoom = page.evaluate("() => it.view.to.zoom")
        focus = "() => { const a = it.root().activeElement; return a && (a.dataset.part || a.dataset.act || a.className); }"
        out = []
        # An update draws the panel anew under a focused button.
        page.evaluate("() => { it.card._select3('fr'); it.root().querySelector('.panel [data-act=lock]').focus(); }")
        page.evaluate("() => it.set({ 'binary_sensor.trunk': 'on' })")
        out.append(page.evaluate(focus))
        page.evaluate("() => { it.root().querySelector('.panel [data-part=rl]').focus(); }")
        page.keyboard.press("Enter")
        out.append(page.evaluate(focus))
        # Back to the whole car: that button is gone, and the view takes it.
        page.evaluate("() => it.root().querySelector('[data-whole]').focus()")
        page.keyboard.press("Enter")
        out.append(page.evaluate(focus))
        return turned > .1, round(zoom, 2), out

    assert _browse(run) == (True, 1.2, ["lock", "rl", "view"])


def test_the_picker_offers_the_3d_card():
    def run(page, asked):
        return page.evaluate("""() => {
            const mine = customCards.filter((c) => c.type === "geely-card-3d");
            const status = customCards.find((c) => c.type === "geely-card-status").description;
            return [mine.length, mine[0].preview, status.includes("all 6 cards OK"),
                    document.createElement("geely-card-3d").getCardSize()];
        }""")

    # Without a live preview: see test_the_3d_card_costs_nothing_...
    assert _browse(run) == [1, False, True, 11]
    assert json.dumps("geely-card-3d") in _source(MAIN)
