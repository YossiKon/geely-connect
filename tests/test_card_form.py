"""The form for a card's options in Home Assistant's card editor.

geely-card-form.js makes it out of Home Assistant's own fields (ha-form), which
a stand-in plays here: it is handed what the real one is, and answers a change
as the real one does. The cases need a browser and skip themselves without one.
"""
import json
import os
import re

from conftest import PKG, ROOT
from test_card_3d import _READY, _WHOLE_CAR, _browse, _main_dictionaries
from test_cards_in_a_browser import _source

FORM = os.path.join(PKG, "geely-card-form.js")
CARDS = ["geely-card", "geely-card-compact", "geely-card-top", "geely-card-3d",
         "geely-card-mini", "geely-card-strip"]
# In the card's YAML alone: percentages on a picture are not set in a form.
YAML_ONLY = {"car_image_hotspots"}

_EDITOR = """() => {
    customElements.define("ha-form", class extends HTMLElement {
        change(name, value) {
            this.data = { ...this.data, [name]: value };
            this.dispatchEvent(new CustomEvent("value-changed",
                { detail: { value: this.data }, bubbles: true, composed: true }));
        }
        fields(of = this.schema) {
            return of.flatMap((f) => (f.schema ? this.fields(f.schema) : [f]));
        }
        field(name) { return this.fields().find((f) => f.name === name); }
        // What an owner can choose in a list, as value: word.
        choices(name) {
            return Object.fromEntries(this.field(name).selector.select.options.map((o) => [o.value, o.label]));
        }
    });
    // As Home Assistant's editor: the card's class is asked for the form, and
    // what the form sends back is handed to it again.
    window.edit = async (tag, config = {}, more = {}) => {
        const form = await customElements.get(tag).getConfigElement();
        if (!form) return form;
        const hass = { ...window.mkHass({}), locale: { language: "en" }, ...more };
        window.saved = [];
        form.addEventListener("config-changed", (ev) => {
            saved.push(ev.detail.config);
            form.setConfig(ev.detail.config);
        });
        form.hass = hass;
        form.setConfig({ type: `custom:${tag}`, ...config });
        document.body.appendChild(form);
        return window.form = form.querySelector("ha-form");
    };
}"""


def _edit(run, **more):
    """_browse with the editor's stand-in in the page."""
    def ready(page, asked):
        page.wait_for_function("() => window.mkHass && !!customElements.get('geely-card')", timeout=8000)
        page.evaluate(_EDITOR)
        return run(page, asked)
    return _browse(ready, **more)


def _forms_of(asked):
    return [a for a in asked if "geely-card-form.js" in a]


# ------------------------------------------------------------------ the file ---

def test_the_form_parses_where_the_cards_do():
    for number, line in enumerate(_source(FORM).split("\n"), 1):
        assert not re.search(r"\?\.(?!\d)|\?\?", line), (number, line.strip())


def test_the_form_is_asked_for_when_a_card_is_edited():
    """Never by a dashboard that is only looked at, and once for all the cards."""
    def run(page, asked):
        page.evaluate("""() => ["geely-card", "geely-card-strip"].forEach((tag) => {
            const el = document.createElement(tag);
            document.body.appendChild(el); el.setConfig({}); el.hass = window.mkHass({});
        })""")
        page.wait_for_timeout(300)
        before = _forms_of(asked)
        tags = page.evaluate("""(tags) => Promise.all(tags.map(async (tag) => {
            const el = await customElements.get(tag).getConfigElement();
            return [el.localName, el.card];
        }))""", CARDS)
        return before, tags, _forms_of(asked)

    before, tags, after = _edit(run)
    assert before == [] and after == ["/geely_connect/geely-card-form.js?v=9.9.9&m=1"], (before, after)
    assert tags == [["geely-card-form", tag] for tag in CARDS], tags


def test_without_the_form_the_editor_has_its_yaml():
    """Nothing is Home Assistant's word for that. The next time it is asked for
    again, as one lost to a restart comes back."""
    missing = ["geely-card-form.js"]

    def run(page, asked):
        said = []
        page.on("console", lambda m: said.append(m.text) if m.type == "warning" else None)
        ask = "async () => { const f = await customElements.get('geely-card').getConfigElement(); return f ? f.card : f; }"
        first = page.evaluate(ask)
        missing.clear()
        return first, said, page.evaluate(ask), len(_forms_of(asked))

    first, said, second, times = _edit(run, missing=missing)
    assert first is None and second == "geely-card" and times == 2, (first, second, times)
    assert len(said) == 1 and "YAML" in said[0], said


# --------------------------------------------------------------- the options ---

def _readme_options():
    """{option: what the README says of it}, from its table."""
    readme = _source(os.path.join(ROOT, "README.md"))
    table = readme[readme.index("| Option | Default |"):]
    out = {}
    for line in table[:table.index("\n\n")].splitlines()[2:]:
        names, _, text = [c.strip() for c in line.strip("|").split("|", 2)]
        for name in re.findall(r"`(\w+):`", names):
            out[name] = text
    return out


def _fields(page, tag, config=None):
    """{field: value} of a card's form, with everything that hangs on another
    option shown."""
    return page.evaluate("""async ([tag, config]) => {
        await edit(tag, config);
        return Object.fromEntries(form.fields().map((f) => [f.name, form.data[f.name] === undefined ? null : form.data[f.name]]));
    }""", [tag, config or {}])


_SHOWN = {"car_image": "/local/x.png", "battery_size": 20}


def test_every_option_of_the_readme_is_in_the_form():
    """On the cards the README names for it, so that neither gets ahead."""
    def run(page, asked):
        return {tag: set(_fields(page, tag, {**_SHOWN, "prefix": "car", "buttons": ["maps"]})) for tag in CARDS}

    forms = _edit(run)
    options = _readme_options()
    assert len(options) > 25, sorted(options)
    # `charger:` is one option, and a field for each of its lines.
    forms = {tag: {re.sub(r"^charger_\w+$", "charger", name) for name in names} for tag, names in forms.items()}
    everywhere = set.union(*forms.values())
    assert everywhere - {"paint", "prefix"} == set(options) - YAML_ONLY, everywhere ^ set(options)
    names = {"3D card only": {"geely-card-3d"}, "Compact card only": {"geely-card-compact"},
             "Strip, mini and compact cards": {"geely-card-strip", "geely-card-mini", "geely-card-compact"},
             "Full, top and 3D cards": {"geely-card", "geely-card-top", "geely-card-3d"},
             "Full, top, 3D and compact cards": {"geely-card", "geely-card-top", "geely-card-3d", "geely-card-compact"}}
    found = 0
    for option, text in options.items():
        for said, cards in names.items():
            if text.startswith(said):
                found += 1
                assert {tag for tag in CARDS if option in forms[tag]} == cards, option
    assert found >= 8, found
    for tag in CARDS:
        assert {"prefix", "language", "cooldown", "driving_lock"} <= forms[tag], tag


# A card with everything a field could change on it.
_CAR = {"fuel": {}, "at": [32.1, 34.8], "charging": "on", "defrost": "off", "frunk": "unknown",
        "speed": "0",
        "tires": ["150", "240", "240", "240"], "seats": {}}
_SNAP = """async ([tag, config, engine = "Off"]) => {
    document.body.innerHTML = "";
    const el = document.createElement(tag);
    el.style.cssText = "display:block;width:420px";
    document.body.appendChild(el);
    const cfg = { type: `custom:${tag}`, ...config };
    const charger = {};
    ["switch", "start", "stop", "status", "power", "energy"].forEach((key) => {
      if (config[`charger_${key}`]) charger[key] = config[`charger_${key}`];
    });
    if (Object.keys(charger).length) cfg.charger = charger;
    el.setConfig(cfg);
    const h = window.mkHass({ ...%s, engine });
    const put = (id, state, attributes = {}) => { h.states[id] = { entity_id: id, state, attributes }; };
    put("sensor.car_time_to_full_charge", "249", { unit_of_measurement: "min" });
    put("sensor.car_charging_power", "7.2", { unit_of_measurement: "kW" });
    put("sensor.car_charge_complete", "2026-12-30T08:00:00+00:00", { device_class: "timestamp" });
    put("sensor.car_charger_connection", "Charging");
    put("switch.wallbox", "off");
    put("button.wallbox_start", "unknown");
    put("button.wallbox_stop", "unknown");
    put("sensor.wallbox_status", "Available");
    put("sensor.wallbox_power", "0", { unit_of_measurement: "kW", device_class: "power" });
    put("sensor.wallbox_energy", "0", { unit_of_measurement: "kWh", device_class: "energy" });
    h.locale = { language: "en", time_format: "24", time_zone: "local" };
    h.config = { country: "IL", time_zone: "UTC" };
    el.hass = h;
    if (cfg.charger) {
      const until = Date.now() + 2000;
      while (!el.shadowRoot.querySelector("[data-charger]") && Date.now() < until) {
        await new Promise((ok) => setTimeout(ok, 20));
      }
    }
    const drawn = el.shadowRoot.innerHTML;
    return [drawn, el._cooldownMs(), el._isDriving(), el.dir].join("|");
}""" % json.dumps(_CAR)

# For each field something else than what holds without it, and what else has to
# be set for that to show.
_OTHER = {
    "name": "Mine", "hide_name": True, "language": "he", "car_image": "/local/x.png",
    "car_image_facing": "right", "boot": True, "rhd": True, "animations": False, "tire_low": 100, "tire_flat": 180,
    "hide": ["trunk"], "nav": ["here"], "nav_mode": "locate", "nav_travel": "walking", "buttons": ["find", "maps"],
    "charge_time_format": "hm", "battery_size": 30, "battery_bold": False, "show_parked": True,
    "charging_countdown": True, "cooldown": 9, "driving_lock": False,
    "charger_switch": "switch.wallbox", "charger_start": "button.wallbox_start",
    "charger_stop": "button.wallbox_stop", "charger_status": "sensor.wallbox_status",
    "charger_power": "sensor.wallbox_power", "charger_energy": "sensor.wallbox_energy",
}
_WITH = {"car_image_facing": {"car_image": "/local/x.png"}, "battery_bold": {"battery_size": 30}}


def test_every_field_does_something_on_its_card():
    """And what it shows while its option is not set is what the card then does:
    set to that, the option changes nothing."""
    def run(page, asked):
        faults = []
        for tag in [t for t in CARDS if t != "geely-card-3d"]:
            small = {"buttons": ["maps", "trunk"]} if tag in ("geely-card-strip", "geely-card-mini", "geely-card-compact") else {}
            shown = _fields(page, tag, {**small, **_SHOWN})
            unset = {**shown, **_fields(page, tag, small)}
            assert {"cooldown", "language"} <= set(shown), (tag, shown)
            for name in shown:
                more = {**(small if name.startswith("nav") or name == "boot" else {}), **_WITH.get(name, {})}
                # Only a car that moves has its buttons locked.
                engine = "Running" if name == "driving_lock" else "Off"
                plain = page.evaluate(_SNAP, [tag, more, engine])
                if page.evaluate(_SNAP, [tag, {**more, name: _OTHER[name]}, engine]) == plain:
                    faults.append((tag, name, "does nothing"))
                holds = unset[name]
                if name in ("buttons", "car_image", "battery_size") or holds in (None, "auto"):
                    continue
                if page.evaluate(_SNAP, [tag, {**more, name: holds}, engine]) != plain:
                    faults.append((tag, name, "is not what holds", holds))
        return faults

    faults = _edit(run)
    assert faults == [], faults


def test_the_buttons_a_card_has_are_the_ones_its_form_shows():
    """The strip's and the mini's are a list like any other. The compact card's
    six are none a list can spell, so there it says so instead."""
    def run(page, asked):
        got = {}
        for tag in ("geely-card-strip", "geely-card-mini", "geely-card-compact"):
            data = _fields(page, tag)
            help_ = page.evaluate("() => form.computeHelper({ name: 'buttons' })")
            got[tag] = (data["buttons"], help_, page.evaluate(_SNAP, [tag, {}])
                        == page.evaluate(_SNAP, [tag, {"buttons": data["buttons"]}]))
        return got

    got = _edit(run)
    assert got["geely-card-strip"] == (["lock", "heat", "cool", "trunk", "find"], "In this order", True)
    assert got["geely-card-mini"] == (["lock", "heat", "cool"], "In this order", True)
    assert got["geely-card-compact"][:2] == ([], "Empty: the usual six"), got


def test_every_choice_in_a_list_is_one_the_card_knows():
    """Each button of the list is drawn, each thing to hide is gone, each map
    link is there - on a car that has them all."""
    count = """([tag, config]) => { (%s)([tag, config]);
        const at = document.body.firstElementChild.shadowRoot;
        return [at.querySelectorAll(".act").length, at.querySelectorAll(".nav").length, at.querySelectorAll(".cbtn, .cpair").length]; }""" % _SNAP

    def run(page, asked):
        page.evaluate("() => edit('geely-card-strip')")
        buttons = page.evaluate("() => Object.keys(form.choices('buttons'))")
        drawn = {b: page.evaluate(count, ["geely-card-strip", {"buttons": [b]}])[0] for b in buttons}
        page.evaluate("() => edit('geely-card')")
        hide, maps = page.evaluate("() => [Object.keys(form.choices('hide')), Object.keys(form.choices('nav'))]")
        whole = page.evaluate(_SNAP, ["geely-card", {}])
        kept = [h for h in hide if page.evaluate(_SNAP, ["geely-card", {"hide": [h]}]) == whole]
        links = {m: page.evaluate(count, ["geely-card", {"nav": [m]}])[1] for m in maps}
        return drawn, hide, kept, links

    drawn, hide, kept, links = _edit(run)
    assert len(drawn) == 14 and set(drawn.values()) == {1}, drawn
    # Fresh air's car has no seats that cool or heat unless it says so.
    assert len(hide) == 11 and kept == [], (hide, kept)
    assert links == {m: 1 for m in ("maps", "waze", "apple", "here")}, links


def test_the_3d_card_s_own_fields():
    def run(page, asked):
        data = _fields(page, "geely-card-3d")
        choices = page.evaluate("() => [form.choices('charge_port'), Object.keys(form.choices('hide')).slice(-2)]")
        page.evaluate("(extra) => { document.body.innerHTML = ''; window.it = garage({}, {}, extra); }", _WHOLE_CAR)
        page.wait_for_function(_READY, timeout=20000)
        state = """() => { const at = it.root(), v = it.view;
            return [v.paint.map((n) => Math.round(n * 255)), it.card._portAt(), v.still,
                    !!at.querySelector(".clear"), at.querySelectorAll(".tile").length, at.textContent.includes("256")]; }"""
        seen = {}
        for name, config in {
                "plain": {}, "color": {"color": "#102030"}, "port": {"charge_port": "rl"}, "still": {"animations": False},
                "clear": {"transparent": True}, "details": {"hide": ["details"]}, "header": {"hide": ["header"]}}.items():
            page.evaluate("(config) => { it.el.setConfig(config); it.set({}); }", config)
            page.wait_for_function(_READY, timeout=8000)
            seen[name] = page.evaluate(state)
        return data, choices, seen

    data, (ports, hide), seen = _edit(run)
    assert data["paint"] == seen["plain"][0] and data["color"] is None, (data, seen["plain"])
    assert (data["animations"], data["transparent"], data["charge_port"]) == (True, False, "auto"), data
    assert list(ports) == ["auto", "fl", "fr", "rl", "rr"] and ports["rl"] == "Rear left", ports
    assert hide == ["header", "details"]
    plain = seen["plain"]
    assert plain[1:4] == ["fr", False, False] and plain[4] == 8 and plain[5], plain
    assert seen["color"][0] == [16, 32, 48] and seen["port"][1] == "rl" and seen["still"][2] is True, seen
    assert seen["clear"][3] is True and seen["details"][4] == 0 and seen["header"][5] is False, seen


# ------------------------------------------------------------ into the config ---

def test_only_what_is_changed_is_written():
    """A look at the form changes nothing. An option put back to what holds
    without it leaves the config again, and what stood there stays."""
    def run(page, asked):
        page.evaluate("""() => edit("geely-card-top", { nav: ["maps", "waze"], car_image_hotspots: { port: [1, 2] },
                                                       grid_options: { columns: 6 } })""")
        steps = [("cooldown", 5), ("driving_lock", False), ("rhd", "true"), ("nav", ["waze"]), ("name", "Mine"),
                 ("language", "he"), ("hide", ["trunk"]), ("tire_low", 0),
                 ("cooldown", 3), ("driving_lock", True), ("rhd", "auto"), ("nav", ["maps", "waze"]), ("name", ""),
                 ("language", None), ("hide", []), ("tire_low", None)]
        opened = page.evaluate("() => saved.length")
        for name, value in steps:
            page.evaluate("([name, value]) => form.change(name, value === null ? undefined : value)", [name, value])
        return opened, page.evaluate("() => saved")

    opened, saved = _edit(run)
    was = {"type": "custom:geely-card-top", "nav": ["maps", "waze"], "car_image_hotspots": {"port": [1, 2]},
           "grid_options": {"columns": 6}}
    assert opened == 0 and len(saved) == 16, (opened, len(saved))
    assert saved[0] == {**was, "cooldown": 5}, saved[0]
    assert saved[7] == {**was, "cooldown": 5, "driving_lock": False, "rhd": True, "nav": ["waze"],
                        "name": "Mine", "language": "he", "hide": ["trunk"], "tire_low": 0}, saved[7]
    # The list that was written out and says no more than the default goes, as it
    # was changed and put back; the rest is as it came.
    del was["nav"]
    assert saved[-1] == was, saved[-1]


def test_the_home_chargers_fields_are_the_lines_of_one_option():
    """`charger:`, with whatever else its owner wrote there, and it goes with the last of them."""
    def run(page, asked):
        return page.evaluate("""async () => {
            const tell = () => saved.splice(0).map((c) => [c.charger || null, Object.keys(c).filter((k) => /^charger_/.test(k))]);
            await edit("geely-card-3d", { charger: { status: "sensor.wallbox_status", note: 1 } });
            const shown = [form.data.charger_status, form.data.charger_switch];
            form.change("charger_switch", "switch.wallbox"); form.change("charger_status", undefined);
            form.change("charger_switch", "");
            const kept = tell();
            await edit("geely-card", {});
            form.change("charger_start", "script.start"); form.change("charger_start", undefined);
            return [shown, kept, tell()];
        }""")

    shown, kept, gone = _edit(run)
    assert shown == ["sensor.wallbox_status", ""], shown
    assert kept == [[{"status": "sensor.wallbox_status", "note": 1, "switch": "switch.wallbox"}, []],
                    [{"note": 1, "switch": "switch.wallbox"}, []], [{"note": 1}, []]], kept
    assert gone == [[{"start": "script.start"}, []], [None, []]], gone


def test_a_number_can_be_deleted_and_typed_anew():
    """Its default came back the moment the field was empty, and what was typed
    next joined it: 190 and then 200 were saved as 190200. The field stays
    empty until it is left."""
    def run(page, asked):
        page.evaluate("() => edit('geely-card-top', { tire_low: 180 })")
        return page.evaluate("""() => {
            const el = form.parentElement, box = form.appendChild(document.createElement("input")), out = [];
            const say = (what) => out.push([what, form.data.tire_low === undefined ? null : form.data.tire_low,
                                            el._config.tire_low === undefined ? null : el._config.tire_low]);
            box.focus();
            form.change("tire_low", undefined); say("deleted");
            el.hass = { ...el._hass, states: {} }; say("the home changed");
            for (const n of [2, 20, 200]) { form.change("tire_low", n); say("typed"); }
            form.change("tire_low", undefined); box.blur(); say("deleted and left");
            form.change("tire_low", 175); form.change("tire_low", undefined); say("cleared from elsewhere");
            return out;
        }""")

    assert _edit(run) == [
        ["deleted", None, None], ["the home changed", None, None],
        ["typed", 2, 2], ["typed", 20, 20], ["typed", 200, 200],
        ["deleted and left", 190, None], ["cleared from elsewhere", 190, None]]


def test_what_a_config_says_is_shown_as_the_card_reads_it():
    """In capitals, as a number in quotes, as a word where a list belongs, as
    something no card knows - and none of it is changed by a look."""
    config = {"cooldown": "7", "driving_lock": 0, "boot": "true", "rhd": False, "buttons": ["Lock", "Waze", "horn"],
              "nav_mode": "LOCATE", "nav_travel": "by foot", "name": 2024, "hide_name": 1, "language": "PT-br",
              "battery_size": "26"}

    def run(page, asked):
        got = _fields(page, "geely-card-compact", config)
        wide = _fields(page, "geely-card", {"nav": "waze", "hide": "trunk", "tire_low": "x"})
        page.evaluate("(config) => edit('geely-card-compact', config)", config)
        page.evaluate("() => form.change('hide_name', false)")
        return got, wide, page.evaluate("() => saved")

    got, wide, saved = _edit(run)
    want = {"cooldown": 7, "driving_lock": True, "boot": None, "rhd": None, "buttons": ["lock", "waze", "horn"],
            "nav_mode": "locate", "name": "2024", "hide_name": True, "language": "pt", "battery_size": 26}
    assert {k: got[k] for k in want if k in got} == {k: v for k, v in want.items() if k in got}, got
    assert "nav_travel" not in got, "a pin has no route"
    assert wide["nav"] == ["maps", "waze"] and wide["hide"] == [], wide
    del config["hide_name"]
    assert saved == [{"type": "custom:geely-card-compact", **config}], saved


def test_a_field_with_no_effect_is_not_there():
    def run(page, asked):
        has = lambda tag, config, *names: [n for n in names if n in _fields(page, tag, config)]
        return [
            has("geely-card", {}, "car_image_facing"), has("geely-card", {"car_image": "/x"}, "car_image_facing"),
            has("geely-card-compact", {}, "battery_bold"), has("geely-card-compact", {"battery_size": 9}, "battery_bold"),
            has("geely-card-strip", {}, "nav_mode", "nav_travel"),
            has("geely-card-strip", {"buttons": ["maps"]}, "nav_mode", "nav_travel"),
            has("geely-card", {"nav_mode": "locate"}, "nav_mode", "nav_travel"), has("geely-card", {"nav": []}, "nav_mode"),
            has("geely-card", {"charger": {"start": "button.a"}}, "charger_start", "charger_stop"),
            has("geely-card", {"charger": {"start": "button.a", "switch": "switch.a"}}, "charger_start", "charger_stop")]

    assert _edit(run) == [[], ["car_image_facing"], [], ["battery_bold"], [], ["nav_mode", "nav_travel"], ["nav_mode"], [],
                          ["charger_start", "charger_stop"], []]


def test_the_paint_is_picked_or_named():
    def run(page, asked):
        page.evaluate("() => edit('geely-card-3d', { color: 'darkred' })")
        shown = page.evaluate("() => [form.data.paint, form.data.color]")
        page.evaluate("() => form.change('paint', [47, 95, 143])")
        page.evaluate("() => form.change('color', '')")
        page.evaluate("() => form.change('color', 'no such colour')")
        return shown, page.evaluate("() => saved"), page.evaluate("() => form.data.paint")

    shown, saved, silver = _edit(run)
    kind = {"type": "custom:geely-card-3d"}
    assert shown == [[139, 0, 0], "darkred"], shown
    assert saved == [{**kind, "color": "#2f5f8f"}, kind, {**kind, "color": "no such colour"}], saved
    assert silver == [143, 153, 164], silver


# ------------------------------------------------------------- cars and words ---

def test_the_car_is_asked_for_where_there_are_two():
    """By its name; what goes into the config is the word `prefix:` takes. One
    in a config that names no car here is shown as it is."""
    cars = """{ entities: {
        "sensor.white_battery": { platform: "geely_connect", device_id: "w" },
        "sensor.white_12v_battery": { platform: "geely_connect", device_id: "w" },
        "sensor.red_battery": { platform: "geely_connect", device_id: "r" },
        "lock.red_doors": { platform: "geely_connect", device_id: "r" },
        "sensor.phone_battery": { platform: "mobile_app", device_id: "p" },
    }, devices: { w: { name: "EX5", name_by_user: "White" }, r: { name: "EX2" }, p: { name: "Phone" } } }"""

    def run(page, asked):
        alone = "prefix" in _fields(page, "geely-card")
        page.evaluate(f"() => edit('geely-card', {{}}, {cars})")
        two = page.evaluate("() => [form.choices('prefix'), form.data.prefix === undefined]")
        page.evaluate("() => form.change('prefix', 'red')")
        saved = page.evaluate("() => saved")
        page.evaluate("() => edit('geely-card', { prefix: 'blue' })")
        return alone, two, saved, page.evaluate("() => [form.choices('prefix'), form.data.prefix]")

    alone, two, saved, other = _edit(run)
    assert alone is False and two == [{"white": "White", "red": "EX2"}, True], (alone, two)
    assert saved == [{"type": "custom:geely-card", "prefix": "red"}], saved
    assert other == [{"car": "Geely EX5", "blue": "blue"}, "blue"], other


def test_a_form_stays_as_it_is_while_the_home_changes():
    """Every state in the home hands over a new hass. The fields only get that,
    or a list that is open would shut under the finger."""
    def run(page, asked):
        page.evaluate("() => edit('geely-card')")
        return page.evaluate("""() => {
            const el = form.parentElement, { schema, data, computeLabel } = form, h = el._hass;
            el.hass = { ...h, states: { ...h.states } };
            const same = [form.schema === schema, form.data === data, form.computeLabel === computeLabel, form.hass !== h];
            form.change("cooldown", 9);
            same.push(form.schema === schema, form.data.cooldown);
            el.hass = { ...h, locale: { language: "he" } };
            return [...same, form.schema !== schema, form.computeLabel({ name: "cooldown" })];
        }""")

    hebrew = _form_words()["he"]["form.cooldown"]
    assert _edit(run) == [True, True, True, True, True, 9, True, hebrew]


def _form_words():
    """{language: {key: text}} at the top of geely-card-form.js."""
    src = _source(FORM)
    table = src[src.index("const WORDS = {"):src.index("\n  };\n")]
    return {lang: json.loads("{" + block.rstrip().rstrip(",") + "}")
            for lang, block in re.findall(r"\n    (\w\w): \{\n(.*?)\n    \},", table, re.S)}


def test_every_field_has_its_words_in_every_language():
    """The labels, the lines under them, the groups and the choices: none may be
    a key. And no word of the form's is left over."""
    words = _form_words()
    assert set(words) == set(_main_dictionaries())
    for lang, table in words.items():
        assert list(table) == list(words["en"]), lang

    def run(page, asked):
        used, texts = page.evaluate("""async (tags) => {
            const used = new Set(), texts = [];
            for (const tag of tags) for (const prefix of [undefined, "car"]) {
                await edit(tag, { prefix, car_image: "/x", battery_size: 9, buttons: prefix && ["maps"], boot: false });
                const el = form.parentElement, t = el._t;
                el._t = function (key, ...rest) { const out = t.call(this, key, ...rest); if (out) used.add(key); return out; };
                el._words = null; el._schemaOf = null; el._update();
                const walk = (list) => list.forEach((f) => {
                    if (f.title !== undefined) texts.push([tag, "group", f.title]);
                    if (f.schema) return walk(f.schema);
                    texts.push([tag, f.name, form.computeLabel(f)]);
                    const help = form.computeHelper(f);
                    if (help !== undefined) texts.push([tag, f.name, help]);
                    (f.selector.select ? f.selector.select.options : []).forEach((o) => texts.push([tag, f.name, o.label]));
                });
                walk(form.schema);
            }
            return [[...used], texts];
        }""", CARDS)
        return used, texts

    used, texts = _edit(run)
    assert len(texts) > 300
    for tag, name, text in texts:
        assert text and "form." not in text and not re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)+", text), (tag, name, text)
    left = [k for k in words["en"] if k not in used]
    assert left == [], left


def test_the_languages_are_named_in_their_own_words():
    """By Home Assistant's own list of them, and by the browser's where it has no
    such name; the first choice is the profile's."""
    def run(page, asked):
        page.evaluate("""() => edit("geely-card", {}, { translationMetadata: { translations: {
            de: { nativeName: "Deutsch (HA)" }, "sr-Latn": { nativeName: "Srpski" }, "pt-BR": { nativeName: "Portugues (BR)" } } } })""")
        return page.evaluate("() => form.choices('language')")

    got = _edit(run)
    assert len(got) == 31 and got["auto"] == "As in the profile", got
    assert (got["de"], got["sr"], got["pt"]) == ("Deutsch (HA)", "Srpski", "Portugues (BR)"), got
    assert got["he"] == "עברית" and got["en"] == "English", got
    assert "_" not in "".join(got.values())


def test_the_form_reads_in_the_page_s_language_whatever_the_card_s():
    def run(page, asked):
        page.evaluate("() => edit('geely-card', { language: 'en' }, { locale: { language: 'he' } })")
        first = page.evaluate("() => [form.computeLabel({ name: 'language' }), form.data.language]")
        page.evaluate("() => edit('geely-card', { language: 'he' }, { locale: { language: 'de' } })")
        page.wait_for_function("() => form.computeLabel({ name: 'language' }) === 'Sprache'", timeout=8000)
        return first, [a for a in asked if "card_words" in a]

    first, asked = _edit(run)
    assert first == [_form_words()["he"]["form.language"], "en"], first
    assert asked == ["/geely_connect/card_words/de.json?v=9.9.9&m=1"], asked
