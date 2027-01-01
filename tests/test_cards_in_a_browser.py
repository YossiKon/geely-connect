"""The card's behaviour in a real browser, run by the normal test command.

Everything else in this suite is Python. These cases are not: they load
geely-card.js into Chromium, hand it a fake `hass`, and assert on what the card
actually renders and registers. That matters because every bug pinned here was
invisible to a Python test, and three of them were publicly described as
"pinned by a browser test" while nothing enforced them - one such script had no
assertion at all, another was never executed because the runner only collects
`test_*.py`, and a third did not exist.

Skips itself when playwright or its Chromium build is missing, so a contributor
without them still gets the Python suite. CI installs both, so these run there
- the whole point being that a fix nobody can enforce is a fix that comes back.
"""
import io
import json
import os
import re

from conftest import PKG
from run import skip

HERE = os.path.dirname(os.path.abspath(__file__))
CARD = os.path.join(PKG, "geely-card.js").replace("\\", "/")
POLYFILL = os.path.join(HERE, "fixtures",
                        "scoped-custom-element-registry.js").replace("\\", "/")
# The five cards this file draws. The sixth, in 3D, is drawn by a file of its
# own and has its cases in test_card_3d.py; here it counts where every card
# must be registered.
CARD_TAGS = ("geely-card", "geely-card-compact", "geely-card-top",
             "geely-card-mini", "geely-card-strip")
ALL_TAGS = CARD_TAGS + ("geely-card-3d",)
# The mini card deliberately shows no BAR on any car - it is a range, a status
# and three buttons, with one head-row line for the readings. Cards with bars:
BAR_TAGS = ("geely-card", "geely-card-compact", "geely-card-top",
            "geely-card-strip")

# As the cards write them: degrees, and the dot between two readings.
DEGREE, DEG_C, MID = chr(0xb0), chr(0xb0) + "C", chr(0xb7)
# A reading that is not there, and what stands between a start and an end.
DASH, ARROW = chr(0x2014), chr(0x2192)

# Builds a fake `hass` inside the page. Tire pressures differ per corner on
# purpose, so a mirrored pair is visible in the rendered numbers.
_HASS_FACTORY = """
window.mkHass = (opts) => {
  const S = {}, E = {};
  const P = "car";
  const put = (id, state, attrs = {}) => { S[id] = { entity_id: id, state, attributes: attrs }; };
  (opts.entityOrder || [`sensor.${P}_battery`]).forEach((id) => {
    E[id] = { platform: "geely_connect", device_id: "d" };
  });
  put(`sensor.${P}_12v_battery`, "99", { unit_of_measurement: "%" });
  put(`sensor.${P}_battery`, "61", { unit_of_measurement: "%" });
  // Home Assistant hands the card an already-converted state when an owner
  // sets this entity to miles, so the fake does the same rather than pretending
  // the card converts anything itself.
  put(`sensor.${P}_electric_range`, "256",
      { unit_of_measurement: opts.rangeUnit || "km" });
  put(`sensor.${P}_tire_front_left`, "220", { unit_of_measurement: "kPa" });
  put(`sensor.${P}_tire_front_right`, "240", { unit_of_measurement: "kPa" });
  put(`sensor.${P}_tire_rear_left`, "260", { unit_of_measurement: "kPa" });
  put(`sensor.${P}_tire_rear_right`, "280", { unit_of_measurement: "kPa" });
  // The four corners' readings and their unit, for the tire alarms.
  if (opts.tires) {
    ["front_left", "front_right", "rear_left", "rear_right"].forEach((corner, i) => {
      put(`sensor.${P}_tire_${corner}`, opts.tires[i], { unit_of_measurement: opts.tireUnit || "kPa" });
    });
  }
  // Both small cards print this in their head row (#52); omit it with
  // noInteriorTemp to exercise the half-missing case.
  if (!opts.noInteriorTemp) {
    put(`sensor.${P}_interior_temperature`, "21.4", { unit_of_measurement: "°C" });
  }
  put(`lock.${P}_doors`, "locked");
  put(`binary_sensor.${P}_door_driver`, opts.driverDoor || "off");
  put(`binary_sensor.${P}_door_passenger`, "off");
  put(`binary_sensor.${P}_door_rear_left`, "off");
  put(`binary_sensor.${P}_door_rear_right`, "off");
  put(`binary_sensor.${P}_trunk`, "off");
  put(`binary_sensor.${P}_hood`, "off");
  // The climate panel - and therefore every seat control inside it - renders
  // only when the climate entity exists, which is what the seat tests need.
  put(`climate.${P}_climate`, opts.climate || "off", { temperature: 22, min_temp: 15.5,
      max_temp: 28.5, target_temp_step: 0.5, preset_mode: "none" });
  if (opts.parkingComfort !== undefined) {
    put(`switch.${P}_parking_comfort`, opts.parkingComfort);
  }
  if (opts.steeringWheelHeat !== undefined) {
    put(`switch.${P}_steering_wheel_heat`, opts.steeringWheelHeat);
  }
  // The Charging switch exists only on a car with a start/stop control
  // (#72), which is what the strip's `charging` button keys on (#83).
  if (opts.charging !== undefined) {
    put(`switch.${P}_charging`, opts.charging);
  }
  // Absent unless asked for, so a `defrost` button can be shown skipped (#87).
  if (opts.defrost !== undefined) {
    put(`switch.${P}_defrost`, opts.defrost);
  }
  // Absent unless asked for too: only a car with a front trunk has Unlock
  // Frunk, and the cards' Frunk button keys on it (#135). `frunkId` puts it
  // under a renamed id, registered to the same car.
  if (opts.frunk !== undefined) {
    const id = opts.frunkId || `button.${P}_unlock_frunk`;
    put(id, opts.frunk);
    if (opts.frunkId) E[id] = { platform: "geely_connect", device_id: "d" };
  }
  put(`sensor.${P}_speed`, opts.speed === undefined ? "0" : opts.speed,
      { unit_of_measurement: opts.speedUnit || "km/h" });
  // A car with a tank. The integration only creates these when the propulsion
  // verdict says the tank exists, so their presence is what the card reads.
  if (opts.fuel) {
    const f = opts.fuel;
    if (f.litres !== null) put(`sensor.${P}_fuel_level`, f.litres === undefined ? "31" : f.litres, { unit_of_measurement: "L" });
    if (f.pct !== null) put(`sensor.${P}_fuel_level_percent`, f.pct === undefined ? "62" : f.pct, { unit_of_measurement: "%" });
    if (f.range !== null) put(`sensor.${P}_fuel_range`, f.range === undefined ? "480" : f.range, { unit_of_measurement: "km" });
    if (f.combined !== null) put(`sensor.${P}_combined_range`, f.combined === undefined ? "736" : f.combined, { unit_of_measurement: "km" });
  }
  if (opts.noBattery) { delete S[`sensor.${P}_battery`]; }
  // The seat controls render only for the positions the car advertises, so a
  // trim without heated seats gets no row rather than a dead button.
  if (opts.seats) {
    const lvls = ["Off", "Low", "Medium", "High"];
    const seat = opts.seats;
    if (seat.heatDriver !== null) put(`select.${P}_seat_heat_driver`, seat.heatDriver || "Off", { options: lvls });
    if (seat.heatPassenger !== null) put(`select.${P}_seat_heat_passenger`, seat.heatPassenger || "Off", { options: lvls });
    if (seat.ventDriver !== null) put(`select.${P}_seat_vent_driver`, seat.ventDriver || "Off", { options: lvls });
    if (seat.ventPassenger !== null) put(`select.${P}_seat_vent_passenger`, seat.ventPassenger || "Off", { options: lvls });
  }
  // Covers (sunroof / sunshade / all windows) render only when the entity
  // exists, so a trim without one gets no row rather than a dead control.
  if (opts.covers) {
    const c = opts.covers;
    if (c.windows) put(`cover.${P}_all_windows`, c.windows,
        { device_class: "window",
          ...(c.windowsPos != null ? { current_position: c.windowsPos } : {}),
          ...(c.openWindows ? { open_windows: c.openWindows } : {}) });
    if (c.sunroof) put(`cover.${P}_sunroof`, c.sunroof, { device_class: "shade" });
    if (c.sunshade) put(`cover.${P}_sunshade`, c.sunshade, { device_class: "shade" });
  }
  if (opts.noElectric) { delete S[`sensor.${P}_electric_range`]; }
  if (opts.at) {
    S[`device_tracker.${P}_location`] = { entity_id: `device_tracker.${P}_location`,
      state: "not_home", attributes: { latitude: opts.at[0], longitude: opts.at[1] } };
  }
  // Absent unless asked for, so the rest of the suite renders exactly as before.
  if (opts.service) {
    if (opts.service.days !== undefined) put(`sensor.${P}_days_to_service`, opts.service.days, { unit_of_measurement: "d" });
    if (opts.service.km !== undefined) put(`sensor.${P}_distance_to_service`, opts.service.km, { unit_of_measurement: "km" });
  }
  put(`sensor.${P}_engine_state`, opts.engine || "Off");
  if (opts.parkBrake !== undefined) {
    put(`binary_sensor.${P}_park_brake_engaged`, opts.parkBrake);
  }
  const served = [];
  return { states: S, entities: E, devices: { d: { name: "Geely EX5" } },
           config: { country: opts.country || "IL" },
           serviceCalls: served,
           callService: (d, s, data) => served.push([d, s, data]) };
};
// Arm a two-tap action and confirm it, as an owner does who reads "sure?"
// first: the confirming tap is put past the card's least gap between the two
// (CONFIRM_GAP_MS) by ageing the arm, not by waiting.
window.tapTwice = (el, key) => {
  el._onAction(key);
  el._armedAt = -1e9;
  el._onAction(key);
};
"""


def _source(path):
    return io.open(path, encoding="utf-8").read()


def _load_as_module(page):
    """Load the card the way Home Assistant actually loads it.

    Every other case here injects it as a classic script, and module semantics
    are not the same: top-level `this` is undefined rather than window, and
    `document.currentScript` is null. Home Assistant registers this file as a
    Lovelace resource of `res_type: module` - so a fault that only appears under
    module semantics would have shipped invisibly, with the symptom being every
    card gone from the picker and "Configuration error" on the dashboard.
    """
    page.set_content("<!DOCTYPE html><html><head><meta charset='utf-8'>"
                     "</head><body></body></html>")
    page.add_script_tag(content=_HASS_FACTORY)
    page.add_script_tag(content=_source(CARD), type="module")


def _load(page, with_polyfill):
    """Put the card into the page, and the polyfill after it if asked - that
    order being the one that used to break everything.

    The sources are injected rather than linked: a document created with
    set_content has an about:blank origin, and Chromium refuses to load
    file:// resources into it.
    """
    page.set_content("<!DOCTYPE html><html><head><meta charset='utf-8'>"
                     "</head><body></body></html>")
    page.add_script_tag(content=_HASS_FACTORY)
    page.add_script_tag(content=_source(CARD))
    if with_polyfill:
        page.add_script_tag(content=_source(POLYFILL))


def _evaluate(script, *, with_polyfill=False, wait_for_cards=True, timeout=4000,
              arg=None, context=None):
    """Load the card, wait until it has registered, then evaluate `script`.

    Any uncaught page error fails the test: a card that throws renders nothing,
    which is precisely the class of failure these cases exist to catch.
    `context` takes Playwright's options for a browser context, such as the
    browser's own locale and time zone, which are otherwise the host's.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        skip("playwright not installed")
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True)
    except Exception as e:                       # no browser build present
        pw.stop()
        skip(f"chromium unavailable: {str(e)[:60]}")
    try:
        page = (browser.new_context(**context).new_page() if context
                else browser.new_page())
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        _load(page, with_polyfill)
        if wait_for_cards:
            page.wait_for_function(
                "() => window.mkHass && !!customElements.get('geely-card')",
                timeout=timeout)
        else:
            page.wait_for_function("() => !!window.mkHass", timeout=timeout)
        value = page.evaluate(script, arg)
        assert not errors, f"the card threw: {errors}"
        return value
    finally:
        browser.close()
        pw.stop()


def _mount(tag, probe, *, cfg=None, **hass_opts):
    """Mount one card with a fake hass and evaluate `probe` against it.

    `probe` is a JavaScript expression with `el` in scope.
    """
    script = f"""() => {{
        const el = document.createElement({json.dumps(tag)});
        document.body.appendChild(el);
        el.setConfig({json.dumps(cfg or {})});
        el.hass = window.mkHass({json.dumps(hass_opts)});
        return ({probe});
    }}"""
    return _evaluate(script)


# ------------------------------------------------------ #16: the 12V impostor

def test_the_card_binds_to_the_pack_not_the_12v_battery():
    """sensor.<prefix>_12v_battery also ends in _battery, so whichever the
    entity registry listed first used to win - and a card bound to the 12V
    auxiliary looks entirely plausible, because a 12V battery sits at a
    rock-steady 97-100% while the real pack swings underneath (#16). The
    registry here lists the impostor FIRST."""
    got = _mount("geely-card", """{
            prefix: el._prefix,
            header: el.shadowRoot.querySelector(".head .micro").textContent.trim(),
        }""", entityOrder=["sensor.car_12v_battery", "sensor.car_battery"])
    assert got["prefix"] == "car", got
    assert got["header"] == "61%", got


def test_the_cards_offer_themselves_for_what_they_show_of_a_car():
    """Home Assistant's dialog for a new card starts from an entity and asks each
    card whether it is one for it. Not for another integration's, nor for a
    reading of the car that no card shows; and with two cars the card comes
    set to the one the entity belongs to."""
    got = _evaluate("""() => {
        const own = (device_id) => ({ platform: "geely_connect", device_id });
        const one = { "sensor.car_battery": own("a"), "lock.car_doors": own("a"), "sensor.car_altitude": own("a"), "sensor.car_average_speed": own("a"),
                      "sensor.phone_battery": { platform: "mobile_app", device_id: "p" } };
        const two = { ...one, "sensor.red_battery": own("b"), "lock.red_doors": own("b") };
        const ask = (entities, id) => Object.fromEntries(customCards.map((c) =>
            [c.type, c.getEntitySuggestion ? c.getEntitySuggestion({ entities }, id) : "never asked"]));
        return { one: ask(one, "lock.car_doors"), two: ask(two, "lock.red_doors"), first: ask(two, "sensor.car_battery"),
                 nothing: ["sensor.car_altitude", "sensor.car_average_speed", "sensor.phone_battery", "sensor.lost_battery"].map((id) => ask(two, id)),
                 bare: ask(undefined, "lock.car_doors") };
    }""")
    tags = ("geely-card", "geely-card-compact", "geely-card-top", "geely-card-3d", "geely-card-mini", "geely-card-strip")

    def offers(**more):
        return {"geely-card-status": "never asked",
                **{tag: {"config": {"type": f"custom:{tag}", **more}} for tag in tags}}

    assert got["one"] == offers(), got["one"]
    assert got["two"] == offers(prefix="red"), got["two"]
    assert got["first"] == offers(prefix="car"), got["first"]
    for answers in (*got["nothing"], got["bare"]):
        assert answers == {**dict.fromkeys(tags), "geely-card-status": "never asked"}, answers


def test_a_tall_card_shows_its_top_in_the_dialog_for_a_new_card():
    """The dialog stands the cards side by side in rows as tall as the tallest, and
    the full card's 1400 px pushed the small ones out of sight. A small card is
    whole there, and every card is whole on a dashboard and in the editor."""
    got = _evaluate("""() => {
        const out = {};
        for (const place of ["hui-card-picker", "hui-suggestion-card", "hui-dialog-edit-card", ""]) {
            for (const tag of ["geely-card", "geely-card-top", "geely-card-3d", "geely-card-compact"]) {
                const host = document.createElement(place || "div"), el = document.createElement(tag);
                host.style.cssText = "display:block;width:400px";
                document.body.appendChild(host);
                (place ? host.attachShadow({ mode: "open" }) : host).appendChild(el);
                el.setConfig({}); el.hass = window.mkHass({});
                out[`${tag} ${place}`] = [el.hasAttribute("glance"), el.offsetHeight];
                host.remove();
            }
        }
        return out;
    }""")
    for tag in ("geely-card", "geely-card-top", "geely-card-compact", "geely-card-3d"):
        whole = got[f"{tag} "]
        assert whole[0] is False and got[f"{tag} hui-dialog-edit-card"] == whole, (tag, got)
        for place in ("hui-card-picker", "hui-suggestion-card"):
            assert got[f"{tag} {place}"] == [True, min(whole[1], 400)], (tag, place, got)
    assert got["geely-card "][1] > 600 and got["geely-card-compact "][1] < 330, got


def test_each_card_says_where_its_options_are_written_down():
    """Home Assistant's card editor puts a question mark beside a card that
    names its documentation, which has every option by its name in the YAML. A
    heading reworded in the README would leave the link at the top of the page."""
    got = dict(_evaluate("() => customCards.map((c) => [c.type, c.documentationURL || null])"))
    readme = _source(os.path.join(HERE, "..", "README.md"))
    headings = {re.sub(r"[^\w -]", "", line.lstrip("# ").lower()).strip().replace(" ", "-")
                for line in readme.split("\n") if re.match(r"#{2,4} ", line)}
    for tag in ALL_TAGS:
        page, _, heading = (got[tag] or "").partition("#")
        assert page == "https://github.com/YossiKon/geely-connect", (tag, got[tag])
        assert heading in headings, (tag, heading)


# --------------------------------------------- #8: the scoped-registry wipe

def test_all_six_cards_register_on_load():
    got = _evaluate("() => %s.filter((n) => !customElements.get(n))"
                    % json.dumps(list(ALL_TAGS)))
    assert got == [], f"never registered: {got}"


def test_a_registry_polyfill_really_does_hide_earlier_registrations():
    """The premise behind the watchdog. If this ever stops being true, the
    recovery test below is measuring nothing, so assert the disease as well as
    the cure: several popular cards ship
    @webcomponents/scoped-custom-element-registry, and loading it makes
    customElements.get() forget everything registered before it (#8).

    The polyfill is injected and the registry read inside a single expression,
    because the watchdog is on a 50 ms timer and a timer cannot run in the
    middle of a synchronous task. Loading the polyfill as its own script tag and
    then evaluating separately was a race with the cure - it passed alone and
    failed once under the load of the full suite, which is the worst way for a
    test to behave.
    """
    got = _evaluate(
        """(polyfillSource) => {
             const s = document.createElement("script");
             s.textContent = polyfillSource;
             document.head.appendChild(s);   // inline scripts run synchronously
             return !!customElements.get("geely-card");
           }""",
        arg=_source(POLYFILL))
    assert got is False, (
        "the polyfill no longer wipes earlier registrations - re-check why the "
        "watchdog exists before deleting it"
    )


def test_the_watchdog_puts_every_card_back_after_the_wipe():
    """It has to beat the card picker's two-second lookup budget, or the tiles
    stay spinners for ever while window.customCards still lists them."""
    got = _evaluate(
        "() => new Promise((r) => setTimeout(() => r(%s.filter("
        "(n) => !customElements.get(n))), 200))" % json.dumps(list(ALL_TAGS)),
        with_polyfill=True, wait_for_cards=False, timeout=2000)
    assert got == [], f"still missing 200ms after the wipe: {got}"


# ------------------------------------------------ #14: boot versus trunk

def test_the_boot_is_called_a_boot_where_it_is_called_a_boot():
    """Asked for by an Australian owner, and the label is ours to choose (#14).
    Deliberately not the right-hand-drive list: India drives on the left and
    says boot, the Philippines drives on the right and says trunk."""
    label = '''el.shadowRoot.querySelector('[data-act="trunk"] span').textContent'''
    for country, want in (("AU", "Boot"), ("GB", "Boot"), ("IN", "Boot"),
                          ("NZ", "Boot"), ("ZA", "Boot"),
                          ("US", "Trunk"), ("IL", "Trunk"), ("PH", "Trunk"),
                          ("DE", "Trunk"), ("CA", "Trunk")):
        for tag in ("geely-card", "geely-card-compact", "geely-card-strip"):
            got = _mount(tag, label, country=country)
            assert got == want, (country, tag, got)


def test_the_boot_wording_can_be_overridden_per_card():
    label = '''el.shadowRoot.querySelector('[data-act="trunk"] span').textContent'''
    for cfg, country, want in (({"boot": True}, "US", "Boot"),
                               ({"boot": False}, "AU", "Trunk")):
        got = _mount("geely-card", label, cfg=cfg, country=country)
        assert got == want, (cfg, country, got)


def test_the_top_views_own_caption_follows_the_same_wording():
    caption = """[...el.shadowRoot.querySelectorAll('.cartop text')]
                   .map((t) => t.textContent)
                   .filter((s) => /BOOT|TRUNK/.test(s))"""
    assert _mount("geely-card-top", caption, country="AU") == ["BOOT"]
    assert _mount("geely-card-top", caption, country="US") == ["TRUNK"]


# ------------------------------------- #18: which side the driver sits on

def test_the_top_view_draws_the_drivers_door_on_the_drivers_side():
    """The car reports doors by role - driver, passenger - and the drawing has
    sides, so a right-hand-drive car had its open driver's door painted on the
    left (#18). The reporter opened their two left-hand doors and the card lit
    the front right."""
    lit = """[...el.shadowRoot.querySelectorAll('.cartop .ind.on')]
               .map((c) => Number(c.getAttribute('cx')) < 200 ? 'left' : 'right')"""
    for country, cfg, side in (("IL", {}, "left"), ("AU", {}, "right"),
                               ("AU", {"rhd": False}, "left"),
                               ("IL", {"rhd": True}, "right")):
        got = _mount("geely-card-top", lit, cfg=cfg, country=country,
                     driverDoor="on")
        assert got == [side], (country, cfg, got)


def test_the_top_view_keeps_the_tires_on_their_own_sides():
    """The tire fields are worded driver and passenger like the front doors',
    so this view mirrored them with the doors on a right-hand-drive car. They
    name sides: an Australian EX5's own screen had its soft tire front right,
    where tire_front_right and the full card had it, and this view drew it
    front left (#122). front_left reads 220 kPa here and front_right 240,
    with rear_left 260 and rear_right 280."""
    probe = """(() => {
        const at = (x) => [...el.shadowRoot.querySelectorAll('.cartop text.tv-val')]
          .filter((t) => Number(t.getAttribute('x')) === x)
          .map((t) => t.textContent);
        return { left: at(42), right: at(358) };
    })()"""
    for country, cfg in (("IL", {}), ("AU", {}), ("AU", {"rhd": False}),
                         ("IL", {"rhd": True})):
        got = _mount("geely-card-top", probe, cfg=cfg, country=country)
        assert got["left"][0] == "220" and got["right"][0] == "240", (country, cfg, got)
        assert got["left"][1] == "260" and got["right"][1] == "280", (country, cfg, got)


# The sensor reports 2.50 bar; rounding it in the card used to print 3.
_TIRE_PRECISION_SCRIPT = r"""(cases) => cases.map((c) => {
    const el = document.createElement(c.tag);
    document.body.appendChild(el);
    el.setConfig({});
    const hass = window.mkHass({});
    const corners = ["front_left", "front_right", "rear_left", "rear_right"];
    corners.forEach((corner, i) => {
      const id = `sensor.car_tire_${corner}`;
      if (c.missing) { delete hass.states[id]; return; }
      hass.states[id] = { entity_id: id, state: c.states[i],
                         attributes: {unit_of_measurement: c.unit} };
    });
    if (c.formatted) hass.formatEntityState = (st) => {
      const i = corners.findIndex((corner) => st.entity_id.endsWith(corner));
      if (i < 0) return st.state;
      return c.bare ? c.formatted[i] : c.formatted[i] + (c.sep || "\u00a0") + c.unit;
    };
    if (c.throws) hass.formatEntityState = () => { throw new Error("not ready"); };
    el.hass = hass;
    const root = el.shadowRoot;
    const top = c.tag === "geely-card-top";
    return {
      values: [...root.querySelectorAll(top ? ".tv-val" : ".tires b")]
        .map((e) => top ? e.textContent : e.firstChild.textContent),
      units: [...root.querySelectorAll(top ? ".tv-val + .tv-lab" : ".tires i")]
        .map((e) => e.textContent),
      injected: root.querySelectorAll("script, img").length
    };
})"""


def test_tires_keep_home_assistants_precision_and_localized_spacing():
    cases = []
    for tag in ("geely-card", "geely-card-top"):
        for formatted in (["2.50", "2.35", "2.40", "2.65"],
                          ["2,50", "2,35", "2,40", "2,65"],
                          ["2.500", "2.350", "2.400", "2.650"]):
            cases.append(dict(tag=tag, unit="bar", states=["2.5", "2.35", "2.4", "2.65"],
                              formatted=formatted))
    for case, got in zip(cases, _evaluate(_TIRE_PRECISION_SCRIPT, arg=cases)):
        assert got["values"] == case["formatted"], (case, got)
        expected_units = (["BAR FL", "BAR FR", "BAR RL", "BAR RR"]
                          if case["tag"].endswith("top") else ["bar"] * 4)
        assert got["units"] == expected_units, got


def test_tires_without_a_formatter_keep_the_sensor_unit_precision():
    cases = [dict(tag=tag, unit=unit, states=[value] * 4, throws=throws)
             for tag in ("geely-card", "geely-card-top")
             for unit, value in (("bar", "2.5"), ("psi", "36.3"), ("kPa", "250"))
             for throws in (False, True)]
    expected = {"bar": "2.50", "psi": "36.3", "kPa": "250"}
    for case, got in zip(cases, _evaluate(_TIRE_PRECISION_SCRIPT, arg=cases)):
        assert got["values"] == [expected[case["unit"]]] * 4, (case, got)


def _tire_units(case):
    if case["tag"].endswith("top"):
        return [f"{case['unit'].upper()} {corner}" for corner in ("FL", "FR", "RL", "RR")]
    return [case["unit"]] * 4


def test_a_plain_space_before_the_unit_still_leaves_home_assistants_number():
    cases = [dict(tag=tag, unit="bar", states=["2.5", "2.35", "2.4", "2.65"],
                  formatted=["2,50", "2,35", "2,40", "2,65"], sep=" ")
             for tag in ("geely-card", "geely-card-top")]
    for case, got in zip(cases, _evaluate(_TIRE_PRECISION_SCRIPT, arg=cases)):
        assert got["values"] == case["formatted"], (case, got)
        assert got["units"] == _tire_units(case), got


def test_a_formatted_number_without_its_unit_falls_back_to_the_sensor_rounding():
    """The card trusts formatted text only when it ends in the sensor's unit;
    anything else, such as the bare number, gets the sensor's own rounding."""
    cases = [dict(tag=tag, unit=unit, states=[value] * 4, formatted=[value] * 4, bare=True)
             for tag in ("geely-card", "geely-card-top")
             for unit, value in (("bar", "2.5"), ("psi", "36.27"), ("kPa", "250.4"))]
    expected = {"bar": "2.50", "psi": "36.3", "kPa": "250"}
    for case, got in zip(cases, _evaluate(_TIRE_PRECISION_SCRIPT, arg=cases)):
        assert got["values"] == [expected[case["unit"]]] * 4, (case, got)
        assert got["units"] == _tire_units(case), got


def test_a_tire_unit_that_is_not_a_string_still_renders_both_cards():
    """customize passes `unit_of_measurement: 5` through as a number, and so
    does a state set from the developer tools."""
    cases = [dict(tag=tag, unit=5, states=["2.5"] * 4, formatted=formatted)
             for tag in ("geely-card", "geely-card-top")
             for formatted in (None, ["2.50"] * 4)]
    for case, got in zip(cases, _evaluate(_TIRE_PRECISION_SCRIPT, arg=cases)):
        assert got["values"] == (case["formatted"] or ["2.5"] * 4), (case, got)
        assert got["units"] == _tire_units(dict(case, unit="5")), (case, got)


def test_missing_and_non_numeric_tire_readings_do_not_become_zero():
    cases = [dict(tag=tag, unit="bar", states=[state] * 4, missing=state is None)
             for tag in ("geely-card", "geely-card-top")
             for state in (None, "unknown", "unavailable", "", "NaN")]
    for got in _evaluate(_TIRE_PRECISION_SCRIPT, arg=cases):
        assert got["values"] == ["—"] * 4, got


def test_formatted_tire_text_is_escaped_in_html_and_svg():
    malicious = "<script>throw new Error('injected')</script>"
    cases = [dict(tag=tag, unit="bar", states=["2.5"] * 4,
                  formatted=[malicious] * 4)
             for tag in ("geely-card", "geely-card-top")]
    for got in _evaluate(_TIRE_PRECISION_SCRIPT, arg=cases):
        assert got["values"] == [malicious] * 4, got
        assert got["injected"] == 0, got


# --------------------------------- every card renders what it watches

def test_no_card_renders_an_entity_it_does_not_watch():
    """The render is skipped when the watched signature is unchanged, so an
    entity that is drawn but unwatched freezes on screen. Both small cards
    showed a door count and a charging label that could not update."""
    src = open(os.path.join(PKG, "geely-card.js"), encoding="utf-8").read()
    from_carstate = {"sensor.charger_connection", "sensor.battery",
                     "sensor.electric_range", "lock.doors", "climate.climate",
                     "binary_sensor.door_driver", "binary_sensor.door_passenger",
                     "binary_sensor.door_rear_left",
                     "binary_sensor.door_rear_right",
                     "binary_sensor.trunk", "binary_sensor.hood"}
    for cls in ("GeelyCard", "GeelyCardTop", "GeelyCardCompact",
                "GeelyCardMini", "GeelyCardStrip"):
        start = src.index(f"class {cls} extends")
        rest = src[start + 1:]
        end = start + 1 + rest.index("\n  class ") if "\n  class " in rest else len(src)
        watched = src[start:end]
        missing = sorted(e for e in from_carstate if f'"{e}"' not in watched)
        assert not missing, f"{cls} renders _carState() but does not watch {missing}"


# --------------------------------------- the car is moving: nothing to press

def _driving_probe():
    """One expression, evaluated against a mounted card."""
    return """{
        banner: !!el.shadowRoot.querySelector(".driving"),
        text: (el.shadowRoot.querySelector(".driving span") ||
               el.shadowRoot.querySelector(".status") || {}).textContent || "",
        live: [...el.shadowRoot.querySelectorAll("[data-act]")]
                .filter((b) => !b.hasAttribute("disabled"))
                .map((b) => b.dataset.act),
        timers: [...el.shadowRoot.querySelectorAll("input[data-time]")]
                .filter((i) => !i.hasAttribute("disabled")).length,
    }"""


def test_every_card_says_the_car_is_driving_and_offers_nothing_to_press():
    """Asked for directly: while the car is moving each card should say so and
    refuse to offer actions. The two one-row cards carry the words on their
    status line instead of a banner - a banner would double their height - so
    the assertion is on the wording, not on the element."""
    for tag in CARD_TAGS:
        got = _mount(tag, _driving_probe(), speed="63", engine="Running")
        assert "Driving" in got["text"], (tag, got)
        # Refresh locks, opens and starts nothing, and live data is the one
        # thing worth having mid-drive - everything else has to be disabled.
        assert got["live"] in ([], ["refresh"]), (tag, got["live"])
        assert got["timers"] == 0, (tag, got["timers"])


def test_a_parked_car_still_has_all_of_its_buttons():
    """The other half of the same promise. A lock that cannot be lifted is the
    worse bug of the two."""
    for tag in CARD_TAGS:
        got = _mount(tag, _driving_probe(), speed="0", engine="Off")
        assert got["banner"] is False, tag
        assert "Driving" not in got["text"], (tag, got["text"])
        assert got["live"], f"{tag} has no usable buttons while parked"


def test_a_car_stopped_at_a_light_is_still_driving():
    """Speed reads 0 at every red light. Keying the lock on speed alone would
    hand the buttons back at each stop and take them away again on pulling
    away - the ignition state is what stays put, which is the same reason the
    poller reads both (#21)."""
    for tag in ("geely-card", "geely-card-mini"):
        got = _mount(tag, _driving_probe(), speed="0", engine="Running")
        assert "Driving" in got["text"], (tag, got)
        assert got["live"] in ([], ["refresh"]), (tag, got["live"])


def test_a_geely_em_car_with_its_engine_on_is_driving():
    """The new gateway says engine-running, with a hyphen, and its speed falls
    to 0 between the car's uploads as well as at a red light. The cards read
    that spelling for an hour and a half in August: the next change to land
    put the older line back, and took this test with it. So a moving car read
    Parked at every 0, with its buttons live."""
    for tag in ("geely-card", "geely-card-mini"):
        got = _mount(tag, _driving_probe(), speed="0", engine="engine-running")
        assert "Driving" in got["text"], (tag, got)
        assert got["live"] in ([], ["refresh"]), (tag, got["live"])
        got = _mount(tag, _driving_probe(), speed="0", engine="engine-off")
        assert "Driving" not in got["text"], (tag, got["text"])
        assert got["live"] not in ([], ["refresh"]), (tag, got["live"])
    # Remote climate on the park brake stays the one exception.
    got = _mount("geely-card", _driving_probe(), speed="0", engine="engine-running",
                 parkBrake="on", climate="heat_cool")
    assert got["banner"] is False and "Driving" not in got["text"], got


def test_remote_climate_on_the_park_brake_is_not_driving():
    """An E2 reports its engine running for as long as remote climate runs,
    and the card locked every control - the climate-off button included -
    the moment its AC came on (#72). No speed, the park brake engaged and
    remote climate running is a parked car; take away any one of the three
    and the lock stays."""
    for tag in CARD_TAGS:
        got = _mount(tag, _driving_probe(), speed="0", engine="Running",
                     parkBrake="on", climate="heat_cool")
        assert got["banner"] is False and "Driving" not in got["text"], (tag, got)
        assert got["live"] not in ([], ["refresh"]), (tag, got["live"])
    for opts in ({"parkBrake": "off", "climate": "heat_cool"},
                 {"parkBrake": "on", "climate": "off"},
                 {"parkBrake": "on", "climate": "unavailable"},
                 {"climate": "heat_cool"},
                 {"parkBrake": "unknown", "climate": "heat_cool"}):
        got = _mount("geely-card", _driving_probe(), speed="0", engine="Running", **opts)
        assert "Driving" in got["text"], (opts, got)
        assert got["live"] in ([], ["refresh"]), (opts, got["live"])
    got = _mount("geely-card", _driving_probe(), speed="38", engine="Running",
                 parkBrake="on", climate="heat_cool")
    assert "Driving" in got["text"], got


def test_the_driving_lock_lifts_when_remote_climate_starts_on_the_park_brake():
    """Every card has to redraw when the climate comes on or the park brake
    moves, not only when the engine flag does - otherwise the banner would
    stay until something else changed."""
    script = """() => {
        const out = [];
        for (const tag of ["geely-card", "geely-card-strip"]) {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig({});
            el.hass = window.mkHass({ speed: "0", engine: "Running", parkBrake: "off",
                                      climate: "heat_cool" });
            const a = !!el.shadowRoot.querySelector(".driving") ||
                el.shadowRoot.textContent.includes("Driving");
            el.hass = window.mkHass({ speed: "0", engine: "Running", parkBrake: "on",
                                      climate: "heat_cool" });
            const b = !!el.shadowRoot.querySelector(".driving") ||
                el.shadowRoot.textContent.includes("Driving");
            el.hass = window.mkHass({ speed: "0", engine: "Running", parkBrake: "on" });
            const c = !!el.shadowRoot.querySelector(".driving") ||
                el.shadowRoot.textContent.includes("Driving");
            out.push([tag, a, b, c]);
            el.remove();
        }
        return out;
    }"""
    assert _evaluate(script) == [["geely-card", True, False, True],
                                 ["geely-card-strip", True, False, True]]


def test_a_trim_that_never_reports_an_engine_state_falls_back_to_speed():
    """`engine_state` is absent on some trims, where the test has to reduce to
    the old speed check rather than concluding "parked" for ever."""
    got = _mount("geely-card", _driving_probe(), speed="41", engine="unknown")
    assert "Driving" in got["text"], got


def test_no_command_is_sent_while_driving_even_if_a_button_is_reached():
    """A disabled attribute is a styling promise, not a lock: keyboard
    activation and anything that dispatches a click another way would still
    fire a command the car is about to refuse."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ speed: "63", engine: "Running" });
        el.hass = hass;
        // Straight at the handler, past the disabled attribute entirely.
        el._onAction("unlock"); el._onAction("unlock");
        el._onAction("climate"); el._onAction("trunk");
        const blocked = hass.serviceCalls.length;
        el.hass = window.mkHass({ speed: "0", engine: "Off" });
        el._onAction("lock");
        return { blocked, afterParking: el._hass.serviceCalls.length };
    }"""
    got = _evaluate(script)
    assert got["blocked"] == 0, f"{got['blocked']} commands escaped while driving"
    assert got["afterParking"] == 1, "the lock did not lift once parked"


def test_refresh_still_works_while_driving():
    """Deliberately exempt: it locks, opens and starts nothing, and a moving
    car is when fresh data is worth most."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ speed: "63", engine: "Running" });
        el.hass = hass;
        el._onAction("refresh");
        return hass.serviceCalls.map((c) => c[0] + "." + c[1]);
    }"""
    assert _evaluate(script) == ["button.press"]


def test_the_banner_appears_without_any_other_state_changing():
    """The render is skipped when the watched signature is unchanged, so if the
    driving entities are not in it the banner never appears - or worse, appears
    and then stays after the car parks. Nothing else moves between these two
    assignments."""
    script = """() => {
        const out = [];
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({ speed: "0", engine: "Off" });
        out.push(!!el.shadowRoot.querySelector(".driving"));
        el.hass = window.mkHass({ speed: "0", engine: "Running" });
        out.push(!!el.shadowRoot.querySelector(".driving"));
        el.hass = window.mkHass({ speed: "0", engine: "Off" });
        out.push(!!el.shadowRoot.querySelector(".driving"));
        return out;
    }"""
    assert _evaluate(script) == [False, True, False]


def test_a_renamed_trip_average_is_not_mistaken_for_the_live_speed():
    """`avg_speed` and `engine_speed` both end in `_speed`. The suffix map is
    only consulted once a strict id is missing - i.e. after a rename - and a
    trip average above zero would then pin every card to "Driving" for good.
    Longest-suffix-first is what prevents it, the same rule that stops the 12V
    battery masquerading as the pack."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ speed: "0", engine: "Off" });
        // The owner renamed the live speed sensor away; the trip average, which
        // still reads 47 km/h from this morning's drive, is all that is left.
        delete hass.states["sensor.car_speed"];
        hass.states["sensor.car_average_speed"] =
          { entity_id: "sensor.car_average_speed", state: "47", attributes: {} };
        hass.entities["sensor.car_average_speed"] =
          { platform: "geely_connect", device_id: "d" };
        el.hass = hass;
        return {
            resolved: el._eid("sensor", "speed"),
            driving: el._isDriving(),
            banner: !!el.shadowRoot.querySelector(".driving"),
        };
    }"""
    got = _evaluate(script)
    assert got["resolved"] != "sensor.car_average_speed", got
    assert got["driving"] is False, got
    assert got["banner"] is False, got


def test_a_renamed_park_brake_still_lifts_the_driving_lock():
    """The driving lock reads the park brake, and a renamed entity is found only
    through the suffix list, which did not name it: a car on its brake with
    remote climate running read as driving once the engine ran, and every
    control locked (#72)."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ speed: "0", engine: "Running",
                                     climate: "heat_cool" });
        const eid = "binary_sensor.my_ex5_park_brake_engaged";
        hass.states[eid] = { entity_id: eid, state: "on", attributes: {} };
        hass.entities[eid] = { platform: "geely_connect", device_id: "d" };
        el.hass = hass;
        return {
            resolved: el._eid("binary_sensor", "park_brake_engaged"),
            driving: el._isDriving(),
        };
    }"""
    got = _evaluate(script)
    assert got == {"resolved": "binary_sensor.my_ex5_park_brake_engaged",
                   "driving": False}, got



# ------------------------------------- no reading is not good news, nor "on"

def test_only_an_unlocked_car_reads_unlocked():
    """Every lock state but locked read as Unlocked, in the warning colour on
    the compact card: an outage (unavailable), no reading (unknown), and the
    forty seconds of locking after a Lock tap. The rest is named as what it
    is."""
    got = _evaluate(r"""() => {
        const out = {};
        for (const state of ["locked", "unlocked", "unavailable", "locking"]) {
            for (const tag of ["geely-card-compact", "geely-card-strip",
                               "geely-card-mini"]) {
                const el = document.createElement(tag);
                document.body.appendChild(el);
                el.setConfig({});
                const hass = window.mkHass({});
                hass.states["lock.car_doors"].state = state;
                el.hass = hass;
                const root = el.shadowRoot;
                out[`${tag}:${state}`] = {
                    text: root.textContent.replace(/\s+/g, " "),
                    amber: [...root.querySelectorAll(".chip.warn")]
                        .map((c) => c.textContent.trim()),
                };
                el.remove();
            }
        }
        return out;
    }""")
    for tag in ("geely-card-compact", "geely-card-strip", "geely-card-mini"):
        assert "Unlocked" in got[f"{tag}:unlocked"]["text"], (tag, got)
        for state in ("locked", "unavailable", "locking"):
            assert "Unlocked" not in got[f"{tag}:{state}"]["text"], (tag, state, got)
        assert "Unavailable" in got[f"{tag}:unavailable"]["text"], (tag, got)
        assert "Locking" in got[f"{tag}:locking"]["text"], (tag, got)
    assert got["geely-card-compact:unlocked"]["amber"] == ["Unlocked"], got
    for state in ("locked", "unavailable", "locking"):
        assert got[f"geely-card-compact:{state}"]["amber"] == [], (state, got)


def test_an_unavailable_climate_is_neither_on_nor_lit():
    """In an outage the compact card said Climate on and the full card lit its
    Climate button, and a tap asked to turn off a climate nobody could read."""
    got = _evaluate(r"""() => {
        const out = {};
        for (const tag of ["geely-card-compact", "geely-card"]) {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig({});
            el.hass = window.mkHass({ climate: "unavailable" });
            const btn = el.shadowRoot.querySelector('button[data-act="climate"]');
            out[tag] = { text: el.shadowRoot.textContent,
                         lit: !!btn && btn.classList.contains("on") };
            el.remove();
        }
        return out;
    }""")
    assert "Climate on" not in got["geely-card-compact"]["text"], got
    assert got["geely-card"]["lit"] is False, got


def test_the_top_view_tells_no_reading_from_closed_or_open():
    """In an outage every door, the hood and the trunk read Closed on the top
    view, and a sunroof whose status the car marks invalid - the cover then
    stays unknown - blinked amber as Open. No reading is a dash now, and an
    unread roof is left off the drawing."""
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card-top");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ covers: { sunroof: "unknown" } });
        for (const id of Object.keys(hass.states)) {
            if (/^binary_sensor\.car_(door_|hood|trunk)/.test(id)) {
                hass.states[id].state = "unavailable";
            }
        }
        el.hass = hass;
        return {
            blinking: el.shadowRoot.querySelectorAll(".tv-stat.open").length,
            words: [...el.shadowRoot.querySelectorAll("text")]
                .map((t) => t.textContent.trim()),
        };
    }""")
    assert got["blinking"] == 0, got
    assert "Closed" not in got["words"] and "SUNROOF" not in got["words"], got


def test_an_unreadable_connection_is_not_shown_as_online():
    got = _evaluate(r"""() => {
        const out = {};
        for (const state of ["on", "off", "unavailable"]) {
            const el = document.createElement("geely-card-compact");
            document.body.appendChild(el);
            el.setConfig({});
            const hass = window.mkHass({});
            hass.states["binary_sensor.car_connected"] =
                { entity_id: "binary_sensor.car_connected", state, attributes: {} };
            el.hass = hass;
            out[state] = !!el.shadowRoot.querySelector(".dot.off");
            el.remove();
        }
        return out;
    }""")
    assert got == {"on": False, "off": True, "unavailable": True}, got


def test_an_open_pop_up_follows_what_its_full_card_draws():
    """The pop-up's full card was fed only when the compact card re-rendered,
    and the compact card does not watch the seats: with the pop-up open a seat
    stayed Off on screen after Low was sent, so the next tap sent Low again
    and Medium and High were out of reach."""
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({ seats: { heatDriver: "Off" } });
        el.shadowRoot.querySelector(".carwrap.expandable").click();
        const inner = document.querySelector("dialog.geely-expand geely-card");
        el.hass = window.mkHass({ seats: { heatDriver: "Low" } });
        const btn = inner.shadowRoot.querySelector('[data-act="seat_heat_driver"]');
        return {
            open: document.querySelector("dialog.geely-expand").open,
            seat: inner._hass.states["select.car_seat_heat_driver"].state,
            drawn: btn ? btn.textContent.replace(/\s+/g, " ").trim() : "",
        };
    }""")
    assert got["open"] is True and got["seat"] == "Low", got
    assert "Low" in got["drawn"], got


# ------------------------------- a car with a tank is a different car to read

def _energy_probe():
    return """{
        headline: (el.shadowRoot.querySelector(".num.n") ||
                   el.shadowRoot.querySelector(".num.rng") || {}).textContent || "",
        labels: [...el.shadowRoot.querySelectorAll(".micro, .pct, .status")]
                  .map((n) => n.textContent.trim()),
        bars: el.shadowRoot.querySelectorAll(".bar").length,
        fuelBars: el.shadowRoot.querySelectorAll(".bar.fuel").length,
    }"""


def test_a_battery_only_car_shows_one_bar_and_calls_it_range():
    for tag in BAR_TAGS:
        got = _mount(tag, _energy_probe())
        assert got["fuelBars"] == 0, (tag, got)
        assert got["bars"] == 1, (tag, got)
        assert "256" in got["headline"], (tag, got["headline"])
        assert not any("fuel" in l.lower() for l in got["labels"]), (tag, got["labels"])


def test_an_electric_car_s_raw_fuel_field_makes_no_tank():
    """With "expose all fields" on, an EX5's fuelLevel is a sensor too: a 0,
    under the id a hybrid's litres have (#77). While there is no data Home
    Assistant leaves out the attribute with the field it is of."""
    field = {"field_path": "vehicleStatus.additionalVehicleStatus.runningStatus.fuelLevel"}
    for tag, state, attributes in [(t, *s) for t in BAR_TAGS for s in (("0.0", field), ("unavailable", {}))]:
        got = _evaluate(f"""() => {{
            const el = document.createElement({json.dumps(tag)});
            document.body.appendChild(el);
            el.setConfig({{}});
            const hass = window.mkHass({{}}), id = "sensor.car_fuel_level";
            hass.states[id] = {{ entity_id: id, state: {json.dumps(state)}, attributes: {json.dumps(attributes)} }};
            el.hass = hass;
            return ({_energy_probe()});
        }}""")
        assert got["fuelBars"] == 0 and got["bars"] == 1, (tag, state, got)
        assert not any("fuel" in l.lower() or "Electric range" in l for l in got["labels"]), (tag, state, got["labels"])


def test_a_car_with_a_tank_leads_with_the_combined_range():
    """The electric range alone understates a hybrid's reach by hundreds of
    kilometres, so it cannot be the headline. 736 is the combined figure here;
    256 is the electric one the battery-only card leads with."""
    for tag in CARD_TAGS:
        got = _mount(tag, _energy_probe(), fuel={})
        assert "736" in got["headline"], (tag, got["headline"])
        assert "256" not in got["headline"], (tag, got["headline"])


def test_a_car_with_a_tank_gets_a_second_bar_and_both_percentages():
    """One bar cannot say which tank it means, and 61% battery beside a 62% tank
    is a different situation from 61% alone."""
    for tag in BAR_TAGS:
        got = _mount(tag, _energy_probe(), fuel={})
        assert got["fuelBars"] == 1, (tag, got)
        assert got["bars"] == 2, (tag, got)
        assert any("62% fuel" in l for l in got["labels"]), (tag, got["labels"])


def test_the_big_cards_show_the_split_behind_the_combined_number():
    """A combined range does not tell a hybrid driver how far it gets before the
    engine starts. The two halves do."""
    for tag in ("geely-card", "geely-card-compact", "geely-card-top"):
        got = _mount(tag, _energy_probe(), fuel={})
        assert any("256 EV" in l and "480 fuel" in l for l in got["labels"]), (
            tag, got["labels"])
        assert any(l == "Combined range" for l in got["labels"]), (tag, got["labels"])


def test_a_hybrid_without_a_combined_figure_falls_back_and_says_so():
    """Some trims report the two halves and not the sum. Showing a dash there
    would be worse than showing the electric range under its own name."""
    got = _mount("geely-card", _energy_probe(), fuel={"combined": None})
    assert "256" in got["headline"], got["headline"]
    assert any(l == "Electric range" for l in got["labels"]), got["labels"]


def test_a_hybrid_reporting_only_a_fuel_range_still_has_a_headline():
    got = _mount("geely-card", _energy_probe(),
                 fuel={"combined": None, "range": "412"}, noElectric=True)
    assert "412" in got["headline"] or "256" in got["headline"], got["headline"]


def test_a_tank_with_no_traction_battery_draws_the_fuel_bar_alone():
    """An empty battery bar on a car that has no traction battery reads as "this
    car cannot move", which is the opposite of the truth."""
    got = _mount("geely-card", _energy_probe(), fuel={}, noBattery=True)
    assert got["bars"] == 1 and got["fuelBars"] == 1, got


def _second_car_with_a_tank():
    """A hybrid on the same Home Assistant, registered as its own device. Its
    registry entries are listed first, as they would be for the car that was
    added first."""
    return """
        const other = {
          "sensor.other_battery": "58", "sensor.other_fuel_level": "40",
          "sensor.other_fuel_level_percent": "80", "sensor.other_fuel_range": "610",
          "sensor.other_combined_range": "905", "sensor.other_electric_range": "295",
        };
        const states = {}, ents = {};
        for (const id in other) {
          states[id] = { entity_id: id, state: other[id], attributes: { unit_of_measurement: "km" } };
          ents[id] = { platform: "geely_connect", device_id: "d2" };
        }
        hass.states = { ...states, ...hass.states };
        hass.entities = { ...ents, ...hass.entities };
        hass.devices.d2 = { name: "Geely EX5 EM-i" };
    """


def test_a_second_cars_tank_does_not_leak_into_a_battery_only_card():
    """Two cars, a hybrid added first and a battery-only E2 with `prefix:` set.
    The E2 has no fuel or combined-range sensors, so their strict ids miss, and
    the suffix map used to be built over every Geely entity in the registry -
    which handed the E2's card the hybrid's fuel level, fuel range and combined
    range (#102). The card then drew a fuel bar and led with a "combined range"
    for a car without a tank. The map is scoped to the prefix's own device."""
    for tag in BAR_TAGS:
        script = f"""() => {{
            const el = document.createElement({json.dumps(tag)});
            document.body.appendChild(el);
            el.setConfig({{ prefix: "car" }});
            const hass = window.mkHass({{}});
            {_second_car_with_a_tank()}
            el.hass = hass;
            const probe = {_energy_probe()};
            probe.combined = el._eid("sensor", "combined_range");
            probe.fuelLevel = el._eid("sensor", "fuel_level");
            return probe;
        }}"""
        got = _evaluate(script)
        assert got["combined"] == "sensor.car_combined_range", (tag, got)
        assert got["fuelLevel"] == "sensor.car_fuel_level", (tag, got)
        assert got["fuelBars"] == 0, (tag, got)
        assert got["bars"] == 1, (tag, got)
        assert "256" in got["headline"], (tag, got["headline"])
        assert not any("fuel" in l.lower() for l in got["labels"]), (tag, got["labels"])


ALL_TAGS = ("geely-card", "geely-card-compact", "geely-card-top",
            "geely-card-mini", "geely-card-strip")


def _two_more_cars():
    """Two further cars on the same Home Assistant, each its own device, each
    with a lock: slugs fleet_a and fleet_b, which both begin with `fleet`."""
    return """
        for (const [slug, dev, pct] of [["fleet_a", "d2", "58"], ["fleet_b", "d3", "47"]]) {
          for (const [dom, suffix, state] of [["sensor", "battery", pct],
                                              ["lock", "doors", "locked"],
                                              ["climate", "climate", "off"]]) {
            const id = `${dom}.${slug}_${suffix}`;
            hass.states[id] = { entity_id: id, state, attributes: {} };
            hass.entities[id] = { platform: "geely_connect", device_id: dev };
          }
          hass.devices[dev] = { name: slug };
        }
    """


def _lost_probe(tag, prefix):
    return f"""() => {{
        const el = document.createElement({json.dumps(tag)});
        document.body.appendChild(el);
        el.setConfig({{ prefix: {json.dumps(prefix)}, name: "My car" }});
        const hass = window.mkHass({{}});
        {_two_more_cars()}
        el.hass = hass;
        el._send(() => hass.callService("lock", "unlock",
                                        {{ entity_id: el._eid("lock", "doors") }}));
        return {{ lock: el._eid("lock", "doors"),
                  battery: el._eid("sensor", "battery"),
                  buttons: el.shadowRoot.querySelectorAll("[data-act]").length,
                  text: el.shadowRoot.textContent,
                  sent: hass.serviceCalls.length }};
    }}"""


def test_a_prefix_that_names_no_car_binds_to_none_where_there_are_several():
    """With no registered entity under the prefix, the suffix map was built
    over every Geely entity in the registry. In a home with more than one car
    that handed the card another car's battery to show and another car's lock
    to unlock (#117): a prefix gone stale after a rename, or one mistyped.
    The card now says no vehicle was found, draws no control and sends
    nothing - on all five cards."""
    for tag in ALL_TAGS:
        got = _evaluate(_lost_probe(tag, "gone"))
        assert got["lock"] == "lock.gone_doors", (tag, got)
        assert got["battery"] == "sensor.gone_battery", (tag, got)
        assert got["buttons"] == 0 and got["sent"] == 0, (tag, got)
        assert "prefix" in got["text"], (tag, got["text"][:80])


def test_a_shortened_prefix_two_cars_share_binds_to_neither():
    """`fleet` begins both fleet_a's ids and fleet_b's. The first match in
    registry order used to decide which car the card showed and commanded."""
    got = _evaluate(_lost_probe("geely-card", "fleet"))
    assert got["lock"] == "lock.fleet_doors", got
    assert got["buttons"] == 0 and got["sent"] == 0, got


def test_the_right_prefix_among_several_cars_binds_to_its_own():
    got = _evaluate(_lost_probe("geely-card", "fleet_b"))
    assert got["lock"] == "lock.fleet_b_doors", got
    assert got["battery"] == "sensor.fleet_b_battery", got
    assert got["buttons"] > 0 and got["sent"] == 1, got


def test_the_pop_up_shows_the_car_its_card_shows():
    """A card with no `prefix:` binds to the registry's first battery, and its
    pop-up - a full card of its own - used to do the same for itself. After
    the registry's order changed, a card showing one car opened a pop-up
    that showed, and commanded, another. The pop-up takes its card's car."""
    script = f"""() => {{
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({{}});
        const hass = window.mkHass({{}});
        el.hass = hass;
        const shown = el._prefix;
        // Another car is added, and the registry now lists it first.
        const later = window.mkHass({{}});
        {_two_more_cars().replace("hass.", "later.")}
        const first = {{}};
        for (const id in later.entities) {{
          if (id.includes("fleet_a")) first[id] = later.entities[id];
        }}
        later.entities = {{ ...first, ...later.entities }};
        el.hass = later;
        el.shadowRoot.querySelector(".carwrap.expandable").click();
        const inner = document.querySelector("dialog.geely-expand geely-card");
        return {{ shown, after: el._prefix, popup: inner._prefix,
                  lock: inner._eid("lock", "doors") }};
    }}"""
    got = _evaluate(script)
    assert got["shown"] == "car" and got["after"] == "car", got
    assert got["popup"] == "car", got
    assert got["lock"] == "lock.car_doors", got


def test_one_car_is_still_found_whatever_the_prefix_says():
    """The whole-platform map is what lets a single car's card work with the
    README's example prefix pasted as it stands, or with every id renamed.
    With one car there is no other car to mistake it for, so that stays."""
    for tag in ALL_TAGS:
        script = f"""() => {{
            const el = document.createElement({json.dumps(tag)});
            document.body.appendChild(el);
            el.setConfig({{ prefix: "my_geely_ex5" }});
            el.hass = window.mkHass({{}});
            return {{ battery: el._eid("sensor", "battery"),
                      text: el.shadowRoot.textContent }};
        }}"""
        got = _evaluate(script)
        assert got["battery"] == "sensor.car_battery", (tag, got)
        assert "61" in got["text"], (tag, got["text"][:80])


def test_a_renamed_entity_on_the_same_car_still_resolves_beside_a_second_car():
    """The scoping must not cost the rename fallback it sits inside: with the
    hybrid present, an E2 whose speed sensor was renamed still finds it, because
    the renamed entity stays on the E2's device."""
    script = f"""() => {{
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({{ prefix: "car" }});
        const hass = window.mkHass({{}});
        {_second_car_with_a_tank()}
        delete hass.states["sensor.car_speed"];
        hass.states["sensor.my_e2_speed"] =
          {{ entity_id: "sensor.my_e2_speed", state: "0", attributes: {{}} }};
        hass.entities["sensor.my_e2_speed"] = {{ platform: "geely_connect", device_id: "d" }};
        hass.states["sensor.other_speed"] =
          {{ entity_id: "sensor.other_speed", state: "0", attributes: {{}} }};
        hass.entities["sensor.other_speed"] = {{ platform: "geely_connect", device_id: "d2" }};
        el.hass = hass;
        return el._eid("sensor", "speed");
    }}"""
    assert _evaluate(script) == "sensor.my_e2_speed"


def test_the_fuel_half_appears_without_any_other_state_changing():
    """The render is skipped when the watched signature is unchanged, so if the
    fuel entities are not in it a hybrid's bar and headline would freeze."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({});
        const before = el.shadowRoot.querySelectorAll(".bar.fuel").length;
        el.hass = window.mkHass({ fuel: {} });
        const after = el.shadowRoot.querySelectorAll(".bar.fuel").length;
        el.hass = window.mkHass({ fuel: { pct: "9" } });
        const moved = [...el.shadowRoot.querySelectorAll(".micro, .pct")]
                        .some((n) => n.textContent.includes("9% fuel"));
        return { before, after, moved };
    }"""
    got = _evaluate(script)
    assert got == {"before": 0, "after": 1, "moved": True}, got


def test_the_mini_card_says_it_with_the_number_because_it_has_nothing_else():
    """It shows no bar and no percentage on any car by design. So the whole
    propulsion difference has to land in the one number it does show - and it
    must not silently keep showing the electric range on a car with a tank."""
    ev = _mount("geely-card-mini", _energy_probe())
    hy = _mount("geely-card-mini", _energy_probe(), fuel={})
    assert ev["headline"].strip() == "256", ev
    assert hy["headline"].strip() == "736", hy
    assert ev["bars"] == 0 and hy["bars"] == 0, (ev, hy)


def test_the_fuel_section_reports_the_engine_and_not_the_headline_twice():
    """The headline already is the combined figure, so repeating it in the fuel
    section wastes a row. Whether the engine is running is the one hybrid fact
    these cards could not show anywhere else."""
    probe = """[...el.shadowRoot.querySelectorAll(".row")]
                 .map((r) => r.textContent.replace(/\\s+/g, " ").trim())"""
    rows = _mount("geely-card", probe, fuel={}, engine="Running")
    assert any(r.startswith("Fuel level") for r in rows), rows
    assert any(r.startswith("Fuel range") for r in rows), rows
    # The label and value are adjacent elements, so the text runs together.
    assert any(r.startswith("Engine") and "Running" in r for r in rows), rows
    assert not any(r.startswith("Combined range") for r in rows), (
        "the combined range is the headline here and should not repeat", rows)
    # A trim that reports the halves but not the sum still gets it spelled out.
    rows = _mount("geely-card", probe, fuel={"combined": None})
    assert any(r.startswith("Fuel range") for r in rows), rows


# ------------------------------------------------ #37: miles, not just km

def test_the_range_label_follows_the_entity_rather_than_saying_km():
    """Home Assistant converts a distance entity when an owner picks miles in
    its settings - the state arrives already converted, with `mi` on it. The
    card used to print the converted number under a hard-coded "km", which is
    worse than not supporting miles at all: the number is right and the label
    lies about it (#37)."""
    for tag in CARD_TAGS:
        got = _mount(tag, """(() => {
            const u = el.shadowRoot.querySelector(".u");
            return u ? u.textContent.trim() : null;
        })()""", rangeUnit="mi")
        assert got == "mi", (tag, got)
    # And the default is unchanged for everyone who never touches it.
    assert _mount("geely-card", """
        el.shadowRoot.querySelector(".u").textContent.trim()""") == "km"


def test_the_driving_banner_speed_follows_its_entity_too():
    for tag in ("geely-card", "geely-card-top"):
        got = _mount(tag, """
            el.shadowRoot.textContent.replace(/\\s+/g, " ")""",
                     speed="63", speedUnit="mph", engine="Running")
        assert "63 mph" in got, (tag, got[:200])
        assert "km/h" not in got, (tag, got[:200])


# --------------------------------- #42: the precision the owner asked for

_PRECISION_SCRIPT = r"""() => {
    const mk = (withFmt) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({});
        // What Home Assistant hands a card once it converts km to miles: the
        // full float, with the chosen precision held in the entity registry
        // rather than on the state.
        hass.states["sensor.car_total_mileage"] = {
            entity_id: "sensor.car_total_mileage", state: "7730.479002662467",
            attributes: {unit_of_measurement: "mi", device_class: "distance"}};
        if (withFmt) {
            hass.formatEntityState = (st) => Math.round(Number(st.state)) + " mi";
        }
        el.hass = hass;
        return [...el.shadowRoot.querySelectorAll(".row")]
            .map((r) => r.textContent.replace(/\s+/g, " ").trim())
            .filter((t) => t.indexOf("Odometer") === 0)[0];
    };
    return {formatted: mk(true), fallback: mk(false)};
}"""


def test_a_row_prints_the_number_the_way_home_assistant_would():
    """The card read `state` directly, which is the raw value. That is
    invisible until Home Assistant converts one: an odometer switched to miles
    arrives as 7730.479002662467 and every digit was printed (#42).

    The precision is registry data, not state data, so the card asks the
    frontend to format rather than reimplementing rounding it would get subtly
    wrong across distances, pressures and temperatures."""
    got = _evaluate(_PRECISION_SCRIPT)
    assert got["formatted"] == "Odometer7730 mi", got


def test_a_home_assistant_without_the_formatter_still_gets_a_value():
    """The fallback is exactly what the card showed before, so an older Home
    Assistant loses nothing - a blank row would be a worse bug than an
    over-precise one."""
    got = _evaluate(_PRECISION_SCRIPT)
    assert got["fallback"] == "Odometer7730.479002662467 mi", got


# --------------------------- #47: the Service in cell and the grid it widened

_SERVICE_SCRIPT = r"""(arg) => {
    const out = {};
    for (const tag of ["geely-card", "geely-card-top"]) {
      const el = document.createElement(tag);
      document.body.appendChild(el);
      el.setConfig({});
      el.style.width = arg.width;
      const hass = window.mkHass({});
      // The whole block, because 1fr columns are sized against every row: two
      // of them leave the long cell room the real card never gives it.
      const put = (id, st, u) => { hass.states[id] = {entity_id: id, state: st,
          attributes: {unit_of_measurement: u}}; };
      put("sensor.car_total_mileage", "3192.60518571542", "mi");
      put("sensor.car_trip_meter", "3192.72945995387", "mi");
      put("sensor.car_average_consumption", "15.9", "kWh/100km");
      put("sensor.car_efficiency", "3.908", "mi/kWh");
      // A miles install: both halves arrive converted, with the precision in
      // the registry rather than on the state.
      put("sensor.car_days_to_service", "619", "d");
      put("sensor.car_distance_to_service", "16818.0326890957", "mi");
      if (arg.withFmt) {
        hass.formatEntityState = (st) => {
          const u = st.attributes.unit_of_measurement || "";
          const n = u === "mi"
            ? Math.round(Number(st.state)).toLocaleString("en") : st.state;
          return u ? `${n} ${u}` : `${n}`;
        };
      }
      el.hass = hass;
      const grid = [...el.shadowRoot.querySelectorAll(".grid.sec")].pop();
      const svc = [...grid.querySelectorAll(".row")].find(
          (r) => r.textContent.indexOf("Service in") >= 0);
      const b = svc.querySelector("b");
      out[tag] = {
        text: svc.textContent.replace(/\s+/g, " ").trim(),
        gridOverflow: Math.round(grid.scrollWidth - grid.clientWidth),
        valueClipped: b.scrollWidth > b.clientWidth,
        clipped: [...grid.querySelectorAll(".row")].filter((r) => {
          const l = r.querySelector("span"), v = r.querySelector("b");
          return (l && l.scrollWidth > l.clientWidth)
              || (v && v.scrollWidth > v.clientWidth);
        }).map((r) => r.textContent.replace(/\s+/g, " ").trim()),
      };
      el.remove();
    }
    return out;
}"""


def test_the_service_row_prints_the_owners_unit():
    """This cell passed its own `value`, so it never reached `_fmt`: it printed
    the raw state and appended a hardcoded " km". On a miles install that reads
    "16818.0326890957 km", wrong on both counts (#47). Asserted at a width
    where the value fits, and pinned as unclipped, so the text this claims is
    on screen really is."""
    got = _evaluate(_SERVICE_SCRIPT, arg={"width": "460px", "withFmt": True})
    for tag, r in got.items():
        assert r["text"] == "Service in619 d / 16,818 mi", (tag, r)
        assert not r["valueClipped"], (tag, r)


def test_the_service_row_drops_the_hardcoded_unit_without_a_formatter():
    """The fallback path changed too, since the old code appended " km"
    whatever the entity said. An older Home Assistant now gets the entity's own
    unit rather than a wrong one."""
    got = _evaluate(_SERVICE_SCRIPT, arg={"width": "460px", "withFmt": False})
    for tag, r in got.items():
        assert r["text"] == "Service in619 d / 16818.0326890957 mi", (tag, r)


def test_the_pair_stacks_rather_than_shortening_anything_on_a_phone():
    """A 1fr track floors at min-content, so one long cell widened the grid and
    pushed the right-hand column off screen (#47). Shortening the value only
    moved the problem: at 360px two columns ellipsise a label and a reading.
    One column at full width clips nothing, so the pair stacks."""
    got = _evaluate(_SERVICE_SCRIPT, arg={"width": "360px", "withFmt": True})
    for tag, r in got.items():
        assert r["gridOverflow"] == 0, (tag, r)
        assert r["clipped"] == [], (tag, r["clipped"])


# ----------------------------------- #49: the banner's kW was a string literal

_BANNER_SCRIPT = r"""(arg) => {
    const out = {};
    for (const tag of ["geely-card", "geely-card-top"]) {
      const el = document.createElement(tag);
      document.body.appendChild(el);
      el.setConfig({});
      const hass = window.mkHass({charging: true});
      hass.states["sensor.car_charging_power"] = {
          entity_id: "sensor.car_charging_power", state: arg.state,
          attributes: {unit_of_measurement: arg.unit, device_class: "power"}};
      if (arg.withFmt) {
        hass.formatEntityState = (st) =>
            `${Number(st.state).toLocaleString("en")} ${st.attributes.unit_of_measurement}`;
      }
      el.hass = hass;
      const status = el.shadowRoot.querySelector(".status");
      out[tag] = status ? status.textContent.replace(/\s+/g, " ").trim() : null;
      el.remove();
    }
    return out;
}"""


def test_the_charging_banner_reads_the_entitys_own_unit():
    """The banner appended a literal " kW" to the raw state - the last cell in
    the card doing so (#49). Invisible while kW is the default, and wrong by
    three orders of magnitude the day an owner switches the entity to watts:
    6830 W printed as "6830 kW"."""
    got = _evaluate(_BANNER_SCRIPT,
                    arg={"state": "6830", "unit": "W", "withFmt": True})
    for tag, text in got.items():
        assert "6,830 W" in text, (tag, text)
        assert "kW" not in text, (tag, text)


def test_the_charging_banner_fallback_still_shows_power():
    got = _evaluate(_BANNER_SCRIPT,
                    arg={"state": "6.83", "unit": "kW", "withFmt": False})
    for tag, text in got.items():
        assert "6.83 kW" in text, (tag, text)


# ------------------------------ the charging power in the unit its owner picked

# Where each card shows the charging power: the full and top cards' status
# line, the compact card's chip, the line its countdown moves the power to,
# and the strip and mini cards' status line. Each case is one state of
# Charging Power; `fmt` is what the stand-in for the frontend's
# formatEntityState answers, whatever it is asked.
_POWER_UNIT_SCRIPT = r"""(cases) => {
    const tidy = (t) => t == null ? null : t.replace(/\s+/g, " ").trim();
    const cards = [["full", "geely-card", {}], ["top", "geely-card-top", {}],
                   ["compact", "geely-card-compact", {}],
                   ["countdown", "geely-card-compact", {charging_countdown: true}],
                   ["strip", "geely-card-strip", {}], ["mini", "geely-card-mini", {}]];
    const out = {};
    for (const c of cases) {
      out[c.name] = {};
      for (const [name, tag, cfg] of cards) {
        const el = document.createElement(tag);
        document.body.appendChild(el);
        el.setConfig(cfg);
        const hass = window.mkHass({});
        const attributes = {device_class: "power"};
        if (c.unit !== null) attributes.unit_of_measurement = c.unit;
        hass.states["sensor.car_charging_power"] = {
            entity_id: "sensor.car_charging_power", state: c.state, attributes};
        if (c.conn) {
          hass.states["sensor.car_charger_connection"] = {
              entity_id: "sensor.car_charger_connection", state: c.conn,
              attributes: {}};
        }
        if (c.fmt) hass.formatEntityState = () => c.fmt;
        el.hass = hass;
        const root = el.shadowRoot;
        const at = root.querySelector(name === "compact" ? ".chip.on" : ".status");
        out[c.name][name] = {
            text: at ? tidy(at.textContent) : null,
            charging: !!el._carState().charging,
            plugged: [...root.querySelectorAll(".chip")]
                .some((x) => x.textContent.includes("Plugged in")),
            markup: !!root.querySelector(".status u, .chip u"),
        };
        el.remove();
      }
    }
    return out;
}"""

_SMALL_POWER_CARDS = ("compact", "countdown", "strip", "mini")


def _ends_with(text, value):
    """The text ends in `value`, as a word of its own: the compact card's
    chip holds the power alone, the status lines hold it after a dot."""
    return bool(text) and re.search(
        r"(?:^|\s)" + re.escape(value) + r"$", text) is not None


def test_the_charging_power_reads_in_its_own_unit_on_every_card():
    """The compact, strip and mini cards wrote the number with " kW" after it
    whatever unit the entity was shown in - the full and top cards stopped
    doing so in #49 - so an owner who set Charging Power to W read 6830 W as
    "6830.0 kW". They print it as Home Assistant does now, in kW too, where
    they wrote one decimal and a point: 7.7 kW for Home Assistant's 7.68 kW,
    and for 7,68 kW in German. A formatter that prints no unit - the
    frontend's stand-in before its own is built, or one that hands back a
    number - and a reading with no unit leave them at the one decimal."""
    got = _evaluate(_POWER_UNIT_SCRIPT, arg=[
        {"name": "W", "state": "6830", "unit": "W", "conn": None, "fmt": "6,830 W"},
        {"name": "W raw", "state": "6830", "unit": "W", "conn": None, "fmt": None},
        {"name": "kW", "state": "7.68", "unit": "kW", "conn": None, "fmt": "7.68 kW"},
        {"name": "kW comma", "state": "7.68", "unit": "kW", "conn": None,
         "fmt": "7,68 kW"},
        {"name": "kW bare", "state": "7.68", "unit": "kW", "conn": None, "fmt": "7.68"},
        {"name": "kW number", "state": "7.68", "unit": "kW", "conn": None, "fmt": 7.68},
        {"name": "no unit", "state": "7.68", "unit": None, "conn": None, "fmt": "7.68"},
        {"name": "MW", "state": "0.00768", "unit": "MW", "conn": None,
         "fmt": "0.00768 MW"},
    ])
    for card, seen in got["W"].items():
        assert seen["charging"] and _ends_with(seen["text"], "6,830 W"), (card, seen)
        assert "kW" not in seen["text"], (card, seen)
    for card, seen in got["W raw"].items():
        assert _ends_with(seen["text"], "6830 W"), (card, seen)
    for card, seen in got["kW"].items():
        assert _ends_with(seen["text"], "7.68 kW"), (card, seen)
    for card, seen in got["kW comma"].items():
        assert _ends_with(seen["text"], "7,68 kW"), (card, seen)
    for card in _SMALL_POWER_CARDS:
        assert _ends_with(got["kW bare"][card]["text"], "7.7 kW"), (
            card, got["kW bare"][card])
        assert _ends_with(got["kW number"][card]["text"], "7.7 kW"), (
            card, got["kW number"][card])
        assert _ends_with(got["no unit"][card]["text"], "7.7 kW"), (
            card, got["no unit"][card])
    # 7.68 kW is 0.00768 MW, which the bare number put short of 0.3: with no
    # connection field saying Charging, the car read as not charging at all.
    for card, seen in got["MW"].items():
        assert seen["charging"] and _ends_with(seen["text"], "0.00768 MW"), (card, seen)


def test_charging_starts_above_0_3_kw_in_any_unit():
    """Above 0.3 kW the car counts as charging whatever the connection field
    says (#10's fast charges). The cards held the bare number against 0.3:
    in W any reading above 0.3 W passed, and in MW a 7 kW charge fell short
    whenever the connection field did not say Charging. The line now sits at
    0.3 kW in each unit Home Assistant offers a power sensor; a unit it does
    not know keeps the bare number, as before. There is no connection
    reading here, so the power alone decides."""
    cases = []
    for unit, below, above in (("kW", "0.29", "0.31"), ("W", "299", "301"),
                               ("mW", "299000", "301000"),
                               ("MW", "0.000299", "0.000301"),
                               ("GW", "2.99e-7", "3.01e-7"),
                               ("TW", "2.99e-10", "3.01e-10"),
                               ("BTU/h", "1020", "1028"), ("kw", "0.29", "0.31")):
        for side, state in (("below", below), ("above", above)):
            cases.append({"name": f"{unit} {side}", "state": state, "unit": unit,
                          "conn": None, "fmt": None})
    got = _evaluate(_POWER_UNIT_SCRIPT, arg=cases)
    assert len(got) == 16, sorted(got)
    for case, cards in got.items():
        above = case.endswith("above")
        for card, seen in cards.items():
            assert seen["charging"] is above, (case, card, seen)
            if card == "compact":
                assert bool(seen["text"]) is above, (case, card, seen)
            else:
                said = bool(seen["text"]) and seen["text"].startswith("Charging")
                assert said is above, (case, card, seen)
    # With no formatter a reading in kW goes out as its state and unit, as
    # on the full and top cards - not rounded to one decimal.
    for card in _SMALL_POWER_CARDS:
        assert _ends_with(got["kW above"][card]["text"], "0.31 kW"), (
            card, got["kW above"][card])


def test_a_power_unit_from_customize_is_shown_as_text():
    """The compact card's chip was the one place the power went into the
    page unescaped - it only ever held digits and " kW". In another unit
    the text is the state and its unit, and a unit set through customize can
    hold anything; a number for a unit, as YAML hands one over, still draws
    the card, and a unit named like a property every object has is only a
    name, not a factor."""
    got = _evaluate(_POWER_UNIT_SCRIPT, arg=[
        {"name": "markup", "state": "6.83", "unit": "W<u>x</u>", "conn": None,
         "fmt": None},
        {"name": "number", "state": "6.83", "unit": 5, "conn": None, "fmt": None},
        {"name": "toString", "state": "6.83", "unit": "toString", "conn": None,
         "fmt": None},
    ])
    for card, seen in got["markup"].items():
        assert not seen["markup"], (card, seen)
        assert _ends_with(seen["text"], "6.83 W<u>x</u>"), (card, seen)
    for card, seen in got["number"].items():
        assert seen["charging"] and _ends_with(seen["text"], "6.83 5"), (card, seen)
    for card, seen in got["toString"].items():
        assert seen["charging"] and _ends_with(seen["text"], "6.83 toString"), (
            card, seen)


# ----------------------- a new formatter, or a unit changed alone, draws again

# What the frontend hands a card, and in its order (state-display-mixin.ts in
# frontend 20261125.7 and 20241127.4): a changed setting - the profile's
# locale, an entity's display precision in the registry - comes first, with
# the formatter still the one built over the old setting, and a formatter
# built over the new one follows in an update of its own. The stand-in below
# closes over its locale and registry as computeFormatFunctions' does. Each
# story mounts one card per face and hands it its steps in turn, each a new
# hass object; a step names only what changes. The text is where each face
# shows the charging power, as in _POWER_UNIT_SCRIPT.
_REDRAW_SCRIPT = r"""(stories) => {
    const tidy = (t) => t == null ? null : t.replace(/\s+/g, " ").trim();
    const POWER = "sensor.car_charging_power";
    const fmtOver = (locale, entities) => (st) => {
      const u = st.attributes.unit_of_measurement;
      const n = Number(st.state);
      if (st.state === "" || isNaN(n)) return st.state;
      const dp = (entities[st.entity_id] || {}).display_precision;
      const digits = dp == null ? {}
          : {minimumFractionDigits: dp, maximumFractionDigits: dp};
      const tag = locale.number_format === "decimal_comma" ? "de" : "en";
      const text = n.toLocaleString(tag, digits);
      return u ? text + " " + u : text;
    };
    // The formatter connection-mixin.ts puts in place until one is built.
    const placeholder = (stateObj, state) =>
        (state != null ? state : stateObj.state) ?? "";
    const faces = [["full", "geely-card"], ["top", "geely-card-top"],
                   ["compact", "geely-card-compact"], ["strip", "geely-card-strip"],
                   ["mini", "geely-card-mini"]];
    const out = {};
    for (const story of stories) {
      out[story.name] = {};
      for (const [face, tag] of faces) {
        const el = document.createElement(tag);
        document.body.appendChild(el);
        el.setConfig({});
        const base = window.mkHass({});
        base.states["sensor.car_charger_connection"] = {
            entity_id: "sensor.car_charger_connection", state: "Charging",
            attributes: {}};
        let locale = {language: "en", number_format: "language"};
        let entities = base.entities;
        let power = {state: "6830", unit: "W"};
        let fmt = null;
        const seen = [];
        for (const step of story.steps) {
          if (step.locale) locale = {...locale, ...step.locale};
          if (step.precision !== undefined) {
            entities = {...entities, [POWER]: {platform: "geely_connect",
                device_id: "d", display_precision: step.precision}};
          }
          if (step.power) power = step.power;
          if (step.fmt === "placeholder") fmt = placeholder;
          if (step.fmt === "build") fmt = fmtOver(locale, entities);
          const states = {...base.states, [POWER]: {entity_id: POWER,
              state: power.state, attributes: {unit_of_measurement: power.unit,
              device_class: "power"}}};
          const before = el.shadowRoot.querySelector(".shell");
          el.hass = {...base, states, entities, locale, formatEntityState: fmt};
          const root = el.shadowRoot;
          const at = root.querySelector(face === "compact" ? ".chip.on" : ".status");
          seen.push({text: at ? tidy(at.textContent) : null,
                     redrawn: root.querySelector(".shell") !== before});
        }
        out[story.name][face] = seen;
        el.remove();
      }
    }
    return out;
}"""


def test_a_setting_that_moves_no_state_reaches_every_card():
    """A value printed through the frontend's formatter follows the entity's
    display precision and the profile's number format, and a change to one
    of them moves no state. The cards drew again only when their signature
    moved, so they skipped the update that brought the formatter built over
    the change, and showed the old text until a state they watch moved.
    They draw again now when a new formatter prints what they show
    otherwise. The last story
    switches Charging Power from kW to W, with the precision Home Assistant
    scales to the new unit - 2 decimals in kW, 0 in W - arriving after the
    state in W, the order that left the old cards at 6,830.00 W."""
    got = _evaluate(_REDRAW_SCRIPT, arg=[
        {"name": "precision",
         "steps": [{"fmt": "build"}, {"precision": 1}, {"fmt": "build"}]},
        {"name": "number format",
         "steps": [{"fmt": "build"}, {"locale": {"number_format": "decimal_comma"}},
                   {"fmt": "build"}]},
        {"name": "placeholder",
         "steps": [{"fmt": "placeholder"}, {"fmt": "build"}]},
        {"name": "none first", "steps": [{}, {"fmt": "build"}]},
        {"name": "kW to W",
         "steps": [{"power": {"state": "6.83", "unit": "kW"}, "precision": 2,
                    "fmt": "build"},
                   {"power": {"state": "6830", "unit": "W"}},
                   {"precision": 0}, {"fmt": "build"}]},
        {"name": "kW placeholder",
         "steps": [{"power": {"state": "6.83", "unit": "kW"}, "precision": 2,
                    "fmt": "placeholder"}, {"fmt": "build"}]},
    ])
    for face, seen in got["precision"].items():
        assert _ends_with(seen[0]["text"], "6,830 W"), (face, seen)
        assert _ends_with(seen[-1]["text"], "6,830.0 W"), (face, seen)
    for face, seen in got["number format"].items():
        assert _ends_with(seen[0]["text"], "6,830 W"), (face, seen)
        assert _ends_with(seen[-1]["text"], "6.830 W"), (face, seen)
    # Before the first formatter is built the frontend's stand-in hands back
    # the bare state, so a card drawn then printed no unit at all.
    for face, seen in got["placeholder"].items():
        assert _ends_with(seen[0]["text"], "6830"), (face, seen)
        assert _ends_with(seen[-1]["text"], "6,830 W"), (face, seen)
    # With no formatter at all the cards print the state and its unit.
    for face, seen in got["none first"].items():
        assert _ends_with(seen[0]["text"], "6830 W"), (face, seen)
        assert _ends_with(seen[-1]["text"], "6,830 W"), (face, seen)
    for face, seen in got["kW to W"].items():
        assert _ends_with(seen[0]["text"], "6.83 kW"), (face, seen)
        assert _ends_with(seen[-1]["text"], "6,830 W"), (face, seen)
    # In kW the small cards keep their one decimal while the stand-in prints
    # the bare state, and draw Home Assistant's text when the formatter comes.
    for face, seen in got["kW placeholder"].items():
        first = "6.83" if face in ("full", "top") else "6.8 kW"
        assert _ends_with(seen[0]["text"], first), (face, seen)
        assert _ends_with(seen[-1]["text"], "6.83 kW"), (face, seen)
        assert seen[-1]["redrawn"], (face, seen)


def test_a_unit_changed_alone_reaches_every_card():
    """A unit picked in the entity's settings is printed with the number.
    Changed while the state's text stayed the same - 0.0 here - it moved
    nothing the cards watched, and they kept the old unit on screen."""
    got = _evaluate(_REDRAW_SCRIPT, arg=[
        {"name": "unit",
         "steps": [{"power": {"state": "0.0", "unit": "kW"}, "fmt": "build"},
                   {"power": {"state": "0.0", "unit": "W"}}]},
    ])
    for face, seen in got["unit"].items():
        assert _ends_with(seen[0]["text"], "0 kW"), (face, seen)
        assert _ends_with(seen[-1]["text"], "0 W"), (face, seen)


def test_an_update_that_changes_nothing_shown_still_draws_nothing():
    """Every update of any entity in Home Assistant reaches every card, so a
    card skips one that changes nothing it shows. A new hass object with the
    same formatter is such an update, and so is one with a new formatter
    that prints every entity the card draws as the last one did."""
    got = _evaluate(_REDRAW_SCRIPT, arg=[
        {"name": "same", "steps": [{"fmt": "build"}, {}, {"fmt": "build"}, {}]},
    ])
    for face, seen in got["same"].items():
        assert [step["redrawn"] for step in seen] == [True, False, False, False], (
            face, seen)
        assert all(_ends_with(step["text"], "6,830 W") for step in seen), (face, seen)


# Five cards on one hass, as on a dashboard: each step is one hass object
# handed to all five in turn. A step names only what changes - `fmt` builds a
# new formatter over the given display precisions (one that throws, or the
# frontend's stand-in), handed over with a new entities object of the same
# content, as each fetch of the registry brings; `attach` puts the cards on
# the page and hands them nothing. `calls` counts every formatter call
# during the step.
_SHARED_SCRIPT = r"""(arg) => {
    const tidy = (t) => t == null ? null : t.replace(/\s+/g, " ").trim();
    const POWER = "sensor.car_charging_power";
    const ODO = "sensor.car_total_mileage";
    let calls = 0;
    const fmtOver = (precisions, throws) => (st) => {
      calls += 1;
      if (throws) throw new Error("not ready");
      const u = st.attributes.unit_of_measurement;
      const n = Number(st.state);
      if (st.state === "" || isNaN(n)) return st.state;
      const dp = precisions[st.entity_id];
      const text = n.toLocaleString("en", dp == null ? {}
          : {minimumFractionDigits: dp, maximumFractionDigits: dp});
      return u ? text + " " + u : text;
    };
    const placeholder = (stateObj, state) => {
      calls += 1;
      return (state != null ? state : stateObj.state) ?? "";
    };
    const faces = [["full", "geely-card"], ["top", "geely-card-top"],
                   ["compact", "geely-card-compact"], ["strip", "geely-card-strip"],
                   ["mini", "geely-card-mini"]];
    const cards = faces.map(([face, tag]) => {
      const el = document.createElement(tag);
      if (!arg.late) document.body.appendChild(el);
      el.setConfig({});
      return [face, el];
    });
    const base = window.mkHass({});
    const put = (id, state, attributes) => {
      base.states[id] = {entity_id: id, state, attributes};
    };
    put("sensor.car_charger_connection", "Charging", {});
    put(POWER, "6830", {unit_of_measurement: "W", device_class: "power"});
    put(ODO, "12345.678", {unit_of_measurement: "km", device_class: "distance"});
    let fmt = null;
    let entities = base.entities;
    const out = [];
    for (const step of arg.steps) {
      if (step.fmt === "placeholder") fmt = placeholder;
      else if (step.fmt) fmt = fmtOver(step.fmt.precisions || {}, !!step.fmt.throws);
      if (step.fmt) entities = {...entities};
      const shells = cards.map(([, el]) => el.shadowRoot.querySelector(".shell"));
      const before = calls;
      if (step.attach) {
        cards.forEach(([, el]) => document.body.appendChild(el));
      } else {
        const hass = {...base, states: {...base.states}, entities, formatEntityState: fmt};
        cards.forEach(([, el]) => { el.hass = hass; });
      }
      const seen = {calls: calls - before};
      cards.forEach(([face, el], i) => {
        const root = el.shadowRoot;
        const at = root.querySelector(face === "compact" ? ".chip.on" : ".status");
        const odo = [...root.querySelectorAll(".row")].find(
            (r) => r.textContent.indexOf("Odometer") >= 0);
        seen[face] = {power: at ? tidy(at.textContent) : null,
                      odometer: odo ? tidy(odo.querySelector("b").textContent) : null,
                      redrawn: root.querySelector(".shell") !== shells[i]};
      });
      out.push(seen);
    }
    cards.forEach(([, el]) => el.remove());
    return out;
}"""

_FACES = ("full", "top", "compact", "strip", "mini")


def test_a_new_formatter_draws_only_the_cards_it_prints_otherwise():
    """Five cards on one hass. A new formatter that prints the odometer with
    another precision draws the full and top cards, which show it, with the
    new text. The compact, strip and mini cards do not show it and print the
    rest as before, so they stay as they were drawn. Each card keeps its own
    last formatter: the first card to take the new one does not take it for
    the others."""
    got = _evaluate(_SHARED_SCRIPT, arg={"steps": [
        {"fmt": {}}, {"fmt": {"precisions": {"sensor.car_total_mileage": 0}}}]})
    for face in ("full", "top"):
        assert got[0][face]["odometer"] == "12,345.678 km", (face, got)
        assert got[1][face]["redrawn"], (face, got)
        assert got[1][face]["odometer"] == "12,346 km", (face, got)
    for face in ("compact", "strip", "mini"):
        assert not got[1][face]["redrawn"], (face, got)
    for face in _FACES:
        assert _ends_with(got[1][face]["power"], "6,830 W"), (face, got)


def test_a_new_formatter_that_throws_draws_the_bare_value():
    """A formatter that throws counts as one that prints otherwise: the cards
    draw again and fall back to the state and its unit, as they do when it
    throws on a first drawing, and nothing is thrown on to the page. A good
    one after it draws them again, with its own text."""
    got = _evaluate(_SHARED_SCRIPT, arg={"steps": [
        {"fmt": {}}, {"fmt": {"throws": True}}, {"fmt": {}}]})
    for face in _FACES:
        assert got[1][face]["redrawn"], (face, got)
        assert _ends_with(got[1][face]["power"], "6830 W"), (face, got)
        assert got[2][face]["redrawn"], (face, got)
        assert _ends_with(got[2][face]["power"], "6,830 W"), (face, got)


def test_after_a_formatter_that_prints_alike_an_update_calls_none():
    """A new formatter that prints what the cards show as the last one did
    draws nothing, though it comes with a new entities object, and each card
    keeps it as its last: the next update with nothing new is skipped at
    once, with no formatter called."""
    got = _evaluate(_SHARED_SCRIPT, arg={"steps": [{"fmt": {}}, {"fmt": {}}, {}]})
    for face in _FACES:
        assert not got[1][face]["redrawn"], (face, got)
        assert not got[2][face]["redrawn"], (face, got)
    assert got[1]["calls"] > 0, got
    assert got[2]["calls"] == 0, got


def test_a_card_off_the_page_takes_a_new_formatter_there():
    """A card off the page still gets every update: one a visibility
    condition hides, say. A new formatter draws it there, so it comes on to
    the page with the new text rather than the frontend's stand-in's."""
    got = _evaluate(_SHARED_SCRIPT, arg={"late": True, "steps": [
        {"fmt": "placeholder"}, {"fmt": {}}, {"attach": True}]})
    for face in _FACES:
        assert _ends_with(got[0][face]["power"], "6830"), (face, got)
        assert _ends_with(got[2][face]["power"], "6,830 W"), (face, got)


# One card handed a first formatter and then a second, the hass otherwise the
# same, and the text it shows after each. A formatter here also words a state
# as the frontend's does once its translations have loaded: `words` maps a
# state to its text, and a state it does not map is printed as it stands.
_WORDING_SCRIPT = r"""(cases) => {
    const tidy = (t) => t == null ? null : t.replace(/\s+/g, " ").trim();
    const fmtOver = (words) => (st) => {
      const u = (st.attributes || {}).unit_of_measurement;
      const n = Number(st.state);
      if (u && st.state !== "" && !isNaN(n)) return n.toLocaleString("en") + " " + u;
      return Object.prototype.hasOwnProperty.call(words, st.state) ? words[st.state] : st.state;
    };
    const reads = {
      status: (root) => tidy((root.querySelector(".status") || {}).textContent),
      chips: (root) => [...root.querySelectorAll(".chip")].map((c) => tidy(c.textContent)).join("|"),
      engine: (root) => {
        const row = [...root.querySelectorAll(".row")].find(
            (r) => (r.querySelector("span") || {}).textContent === "Engine");
        return row ? tidy(row.querySelector("b").textContent) : null;
      },
    };
    const out = {};
    for (const c of cases) {
      const el = document.createElement(c.tag);
      document.body.appendChild(el);
      el.setConfig({});
      const base = window.mkHass(c.opts);
      base.states["sensor.car_charger_connection"] = {
          entity_id: "sensor.car_charger_connection", state: "Disconnected", attributes: {}};
      if (c.lock) base.states["lock.car_doors"].state = c.lock;
      base.locale = {language: "en", number_format: "language"};
      const seen = [];
      for (const words of c.words) {
        const shell = el.shadowRoot.querySelector(".shell");
        el.hass = {...base, states: {...base.states}, formatEntityState: fmtOver(words)};
        seen.push({text: reads[c.read](el.shadowRoot),
                   redrawn: el.shadowRoot.querySelector(".shell") !== shell});
      }
      out[c.name] = seen;
      el.remove();
    }
    return out;
}"""


def test_a_new_formatter_that_words_a_state_otherwise_reaches_the_card():
    """A formatter words a state as well as a number: a lock that is jammed
    reads Jammed once the frontend's translations load, and one that opens
    Opening (the card shows the state as it stands until then). A
    new formatter that words a state the card shows otherwise draws the
    card: the strip's status line, the compact card's chip, and the full
    card's Engine row on a car with a tank, which the full card watches only
    as one of the entities every card watches."""
    got = _evaluate(_WORDING_SCRIPT, arg=[
        {"name": "strip lock", "tag": "geely-card-strip", "opts": {}, "lock": "jammed",
         "read": "status", "words": [{}, {"jammed": "Jammed"}]},
        {"name": "compact lock", "tag": "geely-card-compact", "opts": {}, "lock": "jammed",
         "read": "chips", "words": [{}, {"jammed": "Jammed"}]},
        {"name": "strip opening", "tag": "geely-card-strip", "opts": {},
         "lock": "opening", "read": "status",
         "words": [{"opening": ""}, {"opening": "Opening"}]},
        {"name": "full engine", "tag": "geely-card", "opts": {"fuel": {}, "engine": "running"},
         "read": "engine", "words": [{}, {"running": "Running"}]},
    ])
    want = {"strip lock": ["jammed", "Jammed"], "compact lock": ["jammed", "Jammed"],
            "strip opening": ["opening", "Opening"],
            "full engine": ["running", "Running"]}
    for name, texts in want.items():
        assert [step["text"] for step in got[name]] == texts, (name, got[name])
        assert got[name][1]["redrawn"], (name, got[name])


# The unit each card prints beside its range, with the range's state text the
# same in km and in mi.
_RANGE_UNIT_SCRIPT = r"""(cases) => cases.map((c) => {
    const faces = [["full", "geely-card"], ["top", "geely-card-top"],
                   ["compact", "geely-card-compact"], ["strip", "geely-card-strip"],
                   ["mini", "geely-card-mini"]];
    const out = {};
    for (const [face, tag] of faces) {
      const el = document.createElement(tag);
      document.body.appendChild(el);
      el.setConfig({});
      const base = window.mkHass({});
      const seen = [];
      for (const unit of ["km", "mi"]) {
        const states = {...base.states, "sensor.car_electric_range": {
            entity_id: "sensor.car_electric_range", state: c.state,
            attributes: {unit_of_measurement: unit}}};
        el.hass = {...base, states};
        const u = el.shadowRoot.querySelector(".num.n .u, .num.rng .u, .num.n + .u");
        seen.push(u ? u.textContent : null);
      }
      out[face] = seen;
      el.remove();
    }
    return out;
})"""


def test_the_range_unit_changed_alone_reaches_every_card():
    """The unit beside the range follows the entity's when the state's text
    stays the same, also while the range is unavailable: the card then shows
    a dash, with the unit beside it."""
    got = _evaluate(_RANGE_UNIT_SCRIPT, arg=[{"state": "256"}, {"state": "unavailable"}])
    for case in got:
        for face, seen in case.items():
            assert seen == ["km", "mi"], (face, case)


# ------------------------ opt-in compact charging countdown (charging_countdown)

_COMPACT_COUNTDOWN_SCRIPT = r"""(arg) => {
    const el = document.createElement("geely-card-compact");
    document.body.appendChild(el);
    el.setConfig(arg.cfg);
    const hass = window.mkHass({});
    hass.states["sensor.car_charging_power"] = {
        entity_id: "sensor.car_charging_power", state: arg.power,
        attributes: { unit_of_measurement: "kW", device_class: "power" } };
    if (arg.completeMins !== null) {
        const iso = new Date(Date.now() + arg.completeMins * 60000).toISOString();
        hass.states["sensor.car_charge_complete"] = {
            entity_id: "sensor.car_charge_complete", state: iso,
            attributes: { device_class: "timestamp" } };
    }
    el.hass = hass;
    const status = el.shadowRoot.querySelector(".status.charging");
    const chip = [...el.shadowRoot.querySelectorAll(".chip")]
        .find(c => /kW|Ready|Charging/.test(c.textContent));
    const out = {
        status: status ? status.textContent.replace(/\s+/g, " ").trim() : null,
        chip: chip ? chip.textContent.replace(/\s+/g, " ").trim() : null,
        tick: !!el._minuteTick,
    };
    el.remove();   // disconnectedCallback clears the tick timer
    return out;
}"""


def test_compact_charging_countdown_moves_power_up_and_shows_ready_and_left():
    """With `charging_countdown: true` the live power becomes a status line under
    the title (like the full card) and the chip becomes a ready-by + time-left
    readout."""
    got = _evaluate(_COMPACT_COUNTDOWN_SCRIPT,
                    arg={"cfg": {"charging_countdown": True},
                         "power": "1.7", "completeMins": 135})
    assert got["status"] and "1.7 kW" in got["status"], got
    assert got["chip"] and "Ready" in got["chip"] and "left" in got["chip"], got
    assert "kW" not in got["chip"], got          # power moved to the status line
    assert got["tick"] is True, got              # a live countdown is ticking


def test_compact_charging_default_keeps_the_kw_chip_and_no_top_line():
    """Unset (the default), the card is unchanged: the kW chip stays and no
    charging status line appears, so existing users see no difference."""
    got = _evaluate(_COMPACT_COUNTDOWN_SCRIPT,
                    arg={"cfg": {}, "power": "1.7", "completeMins": 135})
    assert got["status"] is None, got
    assert got["chip"] and "1.7 kW" in got["chip"], got
    assert "Ready" not in (got["chip"] or ""), got
    assert got["tick"] is False, got


def test_compact_charging_countdown_falls_back_without_a_finish_time():
    """Opted in and charging but the car has not reported a finish time yet: the
    chip reads plainly 'Charging' and nothing ticks - a countdown needs a target."""
    got = _evaluate(_COMPACT_COUNTDOWN_SCRIPT,
                    arg={"cfg": {"charging_countdown": True},
                         "power": "1.7", "completeMins": None})
    assert got["status"] and "1.7 kW" in got["status"], got
    assert got["chip"] and "Charging" in got["chip"], got
    assert "Ready" not in got["chip"], got
    assert got["tick"] is False, got


def test_compact_charging_countdown_stops_ticking_when_charging_ends():
    """The once-a-minute self-render is armed only while a countdown is shown and
    cleared the moment charging stops, so a parked car is not re-rendering
    forever."""
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({ charging_countdown: true });
        const on = window.mkHass({});
        on.states["sensor.car_charging_power"] = { entity_id: "sensor.car_charging_power",
            state: "1.7", attributes: { unit_of_measurement: "kW", device_class: "power" } };
        on.states["sensor.car_charge_complete"] = { entity_id: "sensor.car_charge_complete",
            state: new Date(Date.now() + 3600000).toISOString(),
            attributes: { device_class: "timestamp" } };
        el.hass = on;
        const during = !!el._minuteTick;
        el.hass = window.mkHass({});   // no charging_power -> not charging
        const after = !!el._minuteTick;
        el.remove();
        return { during, after };
    }""")
    assert got["during"] is True, got
    assert got["after"] is False, got


def test_compact_charging_countdown_ticks_only_on_the_page():
    """Home Assistant's hui-card hands a card its state before it puts the
    card on the page, and takes the card off the page while a visibility
    condition hides it, still passing it every update. The minute tick runs
    only on the page: a countdown drawn off the page is drawn again when it
    arrives, which starts the tick and brings its time left up to date (a
    card hidden since the dashboard loaded may come on much later), and an
    update that changes what a hidden card shows is drawn but starts no
    tick. Before, a hidden card re-rendered every minute, and if it was then
    dropped for good, nothing stopped its timer."""
    got = _evaluate(r"""() => {
        const charging = (kw) => {
            const h = window.mkHass({});
            h.states["sensor.car_charging_power"] = { entity_id: "sensor.car_charging_power",
                state: kw, attributes: { unit_of_measurement: "kW", device_class: "power" } };
            h.states["sensor.car_charge_complete"] = { entity_id: "sensor.car_charge_complete",
                state: new Date(Date.now() + 3600000).toISOString(),
                attributes: { device_class: "timestamp" } };
            return h;
        };
        const el = document.createElement("geely-card-compact");
        const tick = () => !!el._minuteTick;
        const drawn = (re) => re.test(el.shadowRoot.textContent);
        el.setConfig({ charging_countdown: true });
        el.hass = charging("1.7");
        const out = { drawnOff: [tick(), drawn(/1h 0m left/)] };
        // On the page twenty minutes later, with nothing new from the car.
        const realNow = Date.now;
        const later = realNow() + 20 * 60000;
        Date.now = () => later;
        try { document.body.appendChild(el); } finally { Date.now = realNow; }
        out.arrived = [tick(), drawn(/40m left/)];
        el.remove();
        out.hidden = tick();
        el.hass = charging("1.8");
        out.updatedHidden = [tick(), drawn(/1\.8 kW/)];
        document.body.appendChild(el);
        out.back = tick();
        el.remove();
        out.gone = tick();
        return out;
    }""")
    assert got == {"drawnOff": [False, True], "arrived": [True, True],
                   "hidden": False, "updatedHidden": [False, True],
                   "back": True, "gone": False}, got


# ------------------------------------ a time of day follows the user's profile

# A US-English browser in New York and a British one in London: the first
# reads a time of day on a 12-hour clock and the second on a 24-hour one,
# which is what the cards showed whatever the profile said. The server is in
# Sydney, so a time in the server's zone is another hour from either.
_US = {"locale": "en-US", "timezone_id": "America/New_York"}
_GB = {"locale": "en-GB", "timezone_id": "Europe/London"}

# Every time of day the cards draw - the full and top cards' Complete at and
# Synced, the compact card's ready time - for each case, beside the browser's
# own clock for the same instant. Spaces are tidied: newer ICU puts a narrow
# no-break space before AM and PM. The isolate marks around the ready time
# are dropped, and the time between them is kept apart to be checked too.
_CLOCK = r"""(arg) => {
    const tidy = (s) => s.replace(/[\u2068\u2069]/g, "")
        .replace(/[\u00a0\u202f]/g, " ").replace(/\s+/g, " ").trim();
    const out = {};
    for (const [name, c] of Object.entries(arg)) {
        const seen = [];
        for (const tag of ["geely-card", "geely-card-top", "geely-card-compact"]) {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig(tag === "geely-card-compact" ? { charging_countdown: true } : {});
            const h = window.mkHass({});
            if (c.locale) h.locale = c.locale;
            h.config.time_zone = c.server || "Australia/Sydney";
            for (const id of ["sensor.car_charge_complete", "sensor.car_last_updated"]) {
                h.states[id] = { entity_id: id, state: c.at,
                                 attributes: { device_class: "timestamp" } };
            }
            h.states["sensor.car_charging_power"] = { entity_id: "sensor.car_charging_power",
                state: "1.7", attributes: { unit_of_measurement: "kW", device_class: "power" } };
            el.hass = h;
            const sr = el.shadowRoot;
            if (tag === "geely-card-compact") {
                const chip = sr.querySelector(".chip.on");
                seen.push(["ready", chip ? tidy(chip.textContent) : null]);
                const iso = chip && chip.textContent.match(/\u2068([^\u2069]*)\u2069/);
                seen.push(["ready isolated", iso ? tidy(iso[1]) : null]);
            } else {
                const label = el._t("row.complete_at", "Complete at");
                const row = [...sr.querySelectorAll(".row")].find(
                    (r) => tidy(r.querySelector("span").textContent) === label);
                seen.push(["complete", row ? tidy(row.querySelector("b").textContent) : null]);
                const foot = sr.querySelectorAll(".footer .micro")[1];
                seen.push(["synced", foot ? tidy(foot.textContent) : null]);
                const iso = foot && foot.textContent.match(/\u2068([^\u2069]*)\u2069/);
                seen.push(["synced isolated", iso ? tidy(iso[1]) : null]);
            }
            el.remove();
        }
        // The browser's own clock, and its 12-hour one; with `ref`, the time
        // as the browser's formatter writes it for a tag, and as it writes
        // it for the browser's language with the same options (`old`, what
        // the cards wrote).
        const at = new Date(c.at);
        const two = { hour: "2-digit", minute: "2-digit" };
        out[name] = { seen, browser: tidy(at.toLocaleTimeString([], two)),
                      browser12: tidy(at.toLocaleTimeString([],
                          { ...two, hourCycle: "h12" })) };
        if (c.ref) {
            const o = { ...two, ...c.ref.opts };
            out[name].ref = tidy(new Intl.DateTimeFormat(c.ref.lang, o).format(at));
            out[name].old = tidy(new Intl.DateTimeFormat([], o).format(at));
        }
    }
    return out;
}"""


def _clock_faults(got, want, exact=False):
    """Each drawn time against the one wanted, or None for the browser's own
    clock: the Complete at row must equal it, the Synced line must end with
    it and the ready chip must hold it before its separator, so 10:05 AM
    does not pass for 10:05, and the chip and the Synced line between their
    isolate marks. Letter case is left out unless `exact`: a day period is
    AM in one English and am in another."""
    fold = (lambda s: s) if exact else str.lower
    faults = []
    for name, case in got.items():
        time = fold(want[name] or case["browser"])
        for where, text in case["seen"]:
            low = fold(text or "")
            ok = (low == time if where in ("complete", "ready isolated",
                                           "synced isolated")
                  else text is not None and re.search(
                      r"(?:^|\s)" + re.escape(time) + r"(?:$|\s\u00b7)", low))
            if not ok:
                faults.append((name, where, text, time))
    return faults


def test_a_time_of_day_follows_the_clock_and_zone_the_profile_picks():
    """Home Assistant shows a time with the 12- or 24-hour clock and in the
    time zone the user's profile picks; the cards' ready time, Complete at
    and Synced took the browser's own. A profile set to 24 hours read
    06:05 PM in a US-English browser, one set to 12 hours read 23:05 in a
    British one, and one set to the server's time zone read the browser's
    hour. A profile left on its language's format - the default - takes
    the clock Home Assistant reads for that language: Italian reads 18:05
    in a US-English browser and 00:05 at midnight, English 11:05 PM in a
    British one and 12:05 AM at midnight, where all read the browser's
    clock before. One left on the system's keeps the browser's clock, and
    so does a language tag the browser refuses, in either browser; a zone
    the browser does not know gives way to the browser's own, the clock
    kept, rather than a blank card. The ready chip and the Synced line hold
    the time between isolate marks."""
    late = "2026-12-22T23:05:00Z"     # 18:05 in New York, 10:05 in Sydney
    us = _evaluate(_CLOCK, context=_US, arg={
        "24": {"at": late, "locale": {"language": "en", "time_format": "24",
                                      "time_zone": "local"}},
        "24 server": {"at": late, "locale": {"language": "en", "time_format": "24",
                                             "time_zone": "server"}},
        "12 server": {"at": late, "locale": {"language": "en", "time_format": "12",
                                             "time_zone": "server"}},
        "language server": {"at": late, "locale": {"language": "en",
                                                   "time_format": "language",
                                                   "time_zone": "server"}},
        "24 at midnight": {"at": "2026-12-22T05:05:00Z",
                           "locale": {"language": "en", "time_format": "24",
                                      "time_zone": "local"}},
        "language": {"at": late, "locale": {"language": "it",
                                            "time_format": "language",
                                            "time_zone": "local"}},
        "system": {"at": late, "locale": {"language": "it", "time_format": "system",
                                          "time_zone": "local"}},
        "no locale": {"at": late},
        "unknown zone": {"at": late, "server": "Nowhere/Atlantis",
                         "locale": {"language": "en", "time_format": "language",
                                    "time_zone": "server"}},
        "24 unknown zone": {"at": late, "server": "Nowhere/Atlantis",
                            "locale": {"language": "en", "time_format": "24",
                                       "time_zone": "server"}},
        "language bad tag": {"at": late, "locale": {"language": "x!y",
                                                    "time_format": "language",
                                                    "time_zone": "local"}},
        "language at midnight": {"at": "2026-12-22T05:05:00Z",
                                 "locale": {"language": "it",
                                            "time_format": "language",
                                            "time_zone": "local"}},
        "language en at midnight": {"at": "2026-12-22T05:05:00Z",
                                    "locale": {"language": "en",
                                               "time_format": "language",
                                               "time_zone": "local"}},
    })
    gb = _evaluate(_CLOCK, context=_GB, arg={
        "12": {"at": late, "locale": {"language": "en-GB", "time_format": "12",
                                      "time_zone": "local"}},
        "12 at midnight": {"at": "2026-12-23T00:05:00Z",
                           "locale": {"language": "en-GB", "time_format": "12",
                                      "time_zone": "local"}},
        "language": {"at": late, "locale": {"language": "en",
                                            "time_format": "language",
                                            "time_zone": "local"}},
        "language en-GB": {"at": late, "locale": {"language": "en-GB",
                                                  "time_format": "language",
                                                  "time_zone": "local"}},
        "language bad tag": {"at": late, "locale": {"language": "x!y",
                                                    "time_format": "language",
                                                    "time_zone": "local"}},
    })
    # The browser's own clock, for the cases that keep it.
    assert us["language"]["browser"].lower() == "06:05 pm", us["language"]
    assert gb["language"]["browser"] == "23:05", gb["language"]
    faults = _clock_faults(us, {
        "24": "18:05", "24 server": "10:05", "12 server": "10:05 AM",
        "language server": "10:05 AM", "24 at midnight": "00:05",
        "language": "18:05", "system": None, "no locale": None,
        "unknown zone": None, "24 unknown zone": "18:05",
        "language bad tag": None, "language at midnight": "00:05",
        "language en at midnight": "12:05 AM"})
    faults += _clock_faults(gb, {"12": "11:05 pm", "12 at midnight": "12:05 am",
                                 "language": "11:05 PM", "language en-GB": "23:05",
                                 "language bad tag": None})
    assert faults == [], faults
    # Three cards, five times and the isolated ones of the ready chip and the
    # two Synced lines, in every case.
    assert {len(c["seen"]) for c in (*us.values(), *gb.values())} == {8}, (us, gb)


# A Korean browser in New York: its own clock is 12-hour, and it writes the
# day period in Korean, before the time.
_KO = {"locale": "ko-KR", "timezone_id": "America/New_York"}


def test_a_time_of_day_is_written_in_the_profiles_language():
    """Home Assistant writes a time of day in the profile's language
    (format_time.ts formats with locale.language); the cards wrote it in
    the browser's. A Korean browser on an English profile wrote the day
    period in Korean, before the time, where Home Assistant writes 6:05 PM,
    and a US-English browser on a Danish-English profile 18:05 where it writes
    18.05. On a profile set to 12 or 24 hours or left on its language's
    format the words, the separator and the digits now follow the
    profile's whole tag (en-GB writes pm); a profile on the system's format
    and a tag the browser refuses keep the browser's language. A refused
    tag keeps the server's zone, and a zone the browser does not know
    keeps the profile's language. Chromium writes Hebrew's day period as
    PM, so a Hebrew browser could not show the difference."""
    late = "2026-12-22T23:05:00Z"     # 18:05 in New York, 10:05 in Sydney
    ko = _evaluate(_CLOCK, context=_KO, arg={
        "language en": {"at": late, "locale": {"language": "en",
                                               "time_format": "language",
                                               "time_zone": "local"}},
        "12 en": {"at": late, "locale": {"language": "en", "time_format": "12",
                                         "time_zone": "local"}},
        "24 en": {"at": late, "locale": {"language": "en", "time_format": "24",
                                         "time_zone": "local"}},
        "system en": {"at": late, "locale": {"language": "en",
                                             "time_format": "system",
                                             "time_zone": "local"}},
        "12 bad tag": {"at": late, "locale": {"language": "x!y",
                                              "time_format": "12",
                                              "time_zone": "local"}},
        "12 en unknown zone": {"at": late, "server": "Nowhere/Atlantis",
                               "locale": {"language": "en", "time_format": "12",
                                          "time_zone": "server"}},
    })
    # The Korean browser's own 12-hour clock: the time, with a day period
    # that is not the English one.
    base = ko["language en"]
    assert "06:05" in base["browser12"], base
    assert "pm" not in base["browser12"].lower(), base
    faults = _clock_faults(ko, {
        "language en": "06:05 PM", "12 en": "06:05 PM", "24 en": "18:05",
        "system en": None, "12 bad tag": base["browser12"],
        "12 en unknown zone": "06:05 PM"}, exact=True)
    us = _evaluate(_CLOCK, context=_US, arg={
        "12 en-GB": {"at": late, "locale": {"language": "en-GB",
                                            "time_format": "12",
                                            "time_zone": "local"}},
        "12 ca": {"at": late, "locale": {"language": "ca", "time_format": "12",
                                         "time_zone": "local"},
                  "ref": {"lang": "ca", "opts": {"hourCycle": "h12"}}},
        "24 en-DK": {"at": late, "locale": {"language": "en-DK", "time_format": "24",
                                         "time_zone": "local"},
                  "ref": {"lang": "en-DK", "opts": {"hourCycle": "h23"}}},
        "24 fa": {"at": late, "locale": {"language": "fa", "time_format": "24",
                                         "time_zone": "local"},
                  "ref": {"lang": "fa", "opts": {"hourCycle": "h23"}}},
        "language en-DK unknown zone": {"at": late, "server": "Nowhere/Atlantis",
                                     "locale": {"language": "en-DK",
                                                "time_format": "language",
                                                "time_zone": "server"},
                                     "ref": {"lang": "en-DK",
                                             "opts": {"hourCycle": "h23"}}},
        "system ko": {"at": late, "locale": {"language": "ko",
                                             "time_format": "system",
                                             "time_zone": "local"}},
        "12 bad tag server": {"at": late, "locale": {"language": "x!y",
                                                     "time_format": "12",
                                                     "time_zone": "server"}},
    })
    # Each tag's own writing differs from the browser's language's with the
    # same options - what the cards wrote - or the case would prove nothing.
    refs = ("12 ca", "24 en-DK", "24 fa", "language en-DK unknown zone")
    for name in refs:
        assert us[name]["ref"] != us[name]["old"], (name, us[name])
    faults += _clock_faults(us, {
        "12 en-GB": "06:05 pm", **{name: us[name]["ref"] for name in refs},
        "system ko": None, "12 bad tag server": "10:05 AM"}, exact=True)
    assert faults == [], faults
    assert {len(c["seen"]) for c in (*ko.values(), *us.values())} == {8}, (ko, us)


# Where a time's digits and its day period draw, left to right, in each big
# card in a page of the given direction (Range rectangles): the Synced line's,
# with its label, and Complete at's.
_TIMES_DRAWN = r"""(arg) => {
    const wrap = document.createElement("div");
    wrap.dir = arg.dir;
    document.body.appendChild(wrap);
    const out = {};
    for (const tag of ["geely-card", "geely-card-top"]) {
        const el = document.createElement(tag);
        wrap.appendChild(el);
        el.setConfig({});
        const h = window.mkHass({});
        h.locale = arg.locale;
        h.config.time_zone = "Australia/Sydney";
        for (const id of ["sensor.car_last_updated", "sensor.car_charge_complete"]) {
            h.states[id] = { entity_id: id, state: "2026-12-22T23:05:00Z",
                             attributes: { device_class: "timestamp" } };
        }
        el.hass = h;
        const drawn = (node) => {
            const s = node.data;
            const box = (a, b) => {
                const r = document.createRange();
                r.setStart(node, a);
                r.setEnd(node, b);
                const q = r.getBoundingClientRect();
                return [Math.round(q.left), Math.round(q.right)];
            };
            const m = s.match(/[0-9\u0660-\u0669\u06f0-\u06f9]+[:.][0-9\u0660-\u0669\u06f0-\u06f9]+/);
            const d0 = m.index, d1 = m.index + m[0].length;
            let p0 = d1;
            while (p0 < s.length && /\s/.test(s[p0])) p0++;
            let p1 = s.indexOf("\u2069", p0);
            if (p1 < 0) p1 = s.length;
            while (p1 > p0 && /\s/.test(s[p1 - 1])) p1--;
            return { label: d0 > 1 ? box(0, s.indexOf(" ")) : null, digits: box(d0, d1),
                     period: p1 > p0 ? box(p0, p1) : null,
                     periodText: s.slice(p0, p1) };
        };
        const row = [...el.shadowRoot.querySelectorAll(".row")].find(
            (r) => r.querySelector("span").textContent.trim() === "Complete at");
        out[tag] = { synced: drawn(el.shadowRoot.querySelectorAll(".footer .micro")[1].firstChild),
                     complete: drawn(row.querySelector("b").firstChild) };
        el.remove();
    }
    wrap.remove();
    return out;
}"""


def test_the_synced_time_keeps_its_day_period_beside_its_digits():
    """In a right-to-left page - the page of a Hebrew, Arabic or Persian
    profile - the Synced line drew "Synced 06:05" as one left-to-right
    piece, and a day period in a right-to-left script went past it, to the
    far side of the label. The line is now laid out in its label's
    direction with the time isolated, as on the ready chip: in a page of
    either direction the label comes first, a Persian day period sits
    beside its digits in its own order (left of them), and an English time
    draws as before (06:05 PM and 18:05 right of the label)."""
    cases = {
        "fa 12": {"language": "fa", "time_format": "12", "time_zone": "local"},
        "en 12": {"language": "en", "time_format": "12", "time_zone": "local"},
        "en 24": {"language": "en", "time_format": "24", "time_zone": "local"},
    }
    faults = []
    for page in ("rtl", "ltr"):
        for name, locale in cases.items():
            got = _evaluate(_TIMES_DRAWN, context=_US,
                            arg={"dir": page, "locale": locale})
            for tag, lines in got.items():
                g = lines["synced"]
                where = (page, name, tag, g)
                if g["label"][1] > g["digits"][0]:
                    faults.append(("label not first",) + where)
                if name == "fa 12":
                    # Persian's day period is written in Arabic letters.
                    if not g["periodText"] or g["periodText"].isascii():
                        faults.append(("no right-to-left day period",) + where)
                    elif not (g["label"][1] <= g["period"][0]
                              and g["period"][1] <= g["digits"][0]):
                        faults.append(("day period not beside, left",) + where)
                elif name == "en 12":
                    if g["periodText"] != "PM" or g["period"][0] < g["digits"][1]:
                        faults.append(("PM not right of the digits",) + where)
                elif g["period"] is not None:
                    faults.append(("a day period on 24 hours",) + where)
    assert faults == [], faults


def test_complete_at_keeps_its_day_period_beside_its_digits():
    """Complete at was laid out by the page: a right-to-left one drew
    06:05 PM as PM 06:05, and a left-to-right one put a Persian day period
    on the right of its digits, where the ready chip and the Synced line
    have it on the left. The row's value now goes by its own text: in a
    page of either direction PM is right of its digits and a Persian day
    period left of them."""
    faults = []
    for page in ("rtl", "ltr"):
        for lang in ("en", "fa"):
            got = _evaluate(_TIMES_DRAWN, context=_US, arg={"dir": page, "locale": {
                "language": lang, "time_format": "12", "time_zone": "local"}})
            for tag, lines in got.items():
                g = lines["complete"]
                if g["periodText"].isascii() != (lang == "en") or not g["periodText"]:
                    faults.append(("not the day period meant", page, lang, tag, g))
                elif lang == "en" and g["period"][0] < g["digits"][1]:
                    faults.append(("PM not right of the digits", page, tag, g))
                elif lang == "fa" and g["period"][1] > g["digits"][0]:
                    faults.append(("day period not left of the digits", page, tag, g))
    assert faults == [], faults


# The charging schedule's row in the full and top cards, for each case: its
# text, spaces tidied and isolate marks dropped, and the times held between
# isolate marks; beside them 22:00 and 06:00 on the browser's own clock and
# in its language, and with `ref` as the browser's formatter writes them for
# a tag on a clock.
_SCHEDULE = r"""(arg) => {
    const tidy = (s) => s.replace(/[\u2068\u2069]/g, "")
        .replace(/[\u00a0\u202f]/g, " ").replace(/\s+/g, " ").trim();
    const at = (hh) => new Date(Date.UTC(2023, 0, 1, hh, 0));
    const two = { hour: "2-digit", minute: "2-digit", timeZone: "UTC" };
    const out = {};
    for (const [name, c] of Object.entries(arg)) {
        const seen = [];
        for (const tag of ["geely-card", "geely-card-top"]) {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig({});
            const h = window.mkHass({});
            if (c.locale) h.locale = c.locale;
            h.config.time_zone = c.server || "Australia/Sydney";
            const put = (id, state) => {
                h.states[id] = { entity_id: id, state, attributes: {} };
            };
            put("switch.car_scheduled_charging", c.off ? "off" : "on");
            put("time.car_scheduled_charging_start", c.start || "22:00:00");
            put("time.car_scheduled_charging_end", c.end || "06:00:00");
            el.hass = h;
            const label = el._t("row.schedule", "Schedule");
            const row = [...el.shadowRoot.querySelectorAll(".row")].find(
                (r) => tidy(r.querySelector("span").textContent) === label);
            const text = row ? row.querySelector("b").textContent : "";
            seen.push({ text: row ? tidy(text) : null,
                        isolated: [...text.matchAll(/\u2068([^\u2069]*)\u2069/g)]
                            .map((m) => tidy(m[1])) });
            el.remove();
        }
        out[name] = { seen, browser: [22, 6].map((hh) => tidy(at(hh).toLocaleTimeString([], two))) };
        if (c.ref) {
            out[name].ref = [22, 6].map((hh) => tidy(new Intl.DateTimeFormat(
                c.ref.lang, { ...two, hourCycle: c.ref.cycle }).format(at(hh))));
        }
    }
    return out;
}"""


def _schedule_faults(got, want):
    """Each card's schedule row against the start and end wanted, or None
    for the browser's own clock: the text must read start, dash, end, and
    " (off)" for a schedule that is off, and each time must stand between
    isolate marks."""
    faults = []
    for name, case in got.items():
        start, end, off = want[name]
        if start is None:
            start, end = case["browser"]
        text = f"{start}\u2013{end}" + (" (off)" if off else "")
        for card, seen in zip(("geely-card", "geely-card-top"), case["seen"]):
            if (seen["text"], seen["isolated"]) != (text, [start, end]):
                faults.append((name, card, seen, text))
    return faults


def test_a_schedule_that_is_off_says_so_in_the_cards_language():
    """It read (off) in every language. Italian keeps it: its own word for
    the schedule's switch is on / off."""
    said = {"en": "off", "th": "ปิดใช้งานอยู่", "it": "off", "bg": "изключен",
            "pt-BR": "desligado", "he": "כבוי"}
    got = _evaluate(_SCHEDULE, arg={
        f"{lang} {switch}": {"off": switch == "off", **_profile(lang, "24")}
        for lang in said for switch in ("on", "off")})
    for lang, word in said.items():
        for seen in got[f"{lang} on"]["seen"]:
            assert seen["text"] == "22:00\u201306:00", (lang, seen)
        for seen in got[f"{lang} off"]["seen"]:
            assert seen == {"text": f"22:00\u201306:00 ({word})",
                            "isolated": ["22:00", "06:00"]}, (lang, seen)


def _profile(lang, fmt, zone="local"):
    """A case's profile: its language, its clock and its zone."""
    return {"locale": {"language": lang, "time_format": fmt, "time_zone": zone}}


def test_the_charging_schedule_is_written_with_the_profiles_clock():
    """Home Assistant shows a time entity in the profile's clock and
    language (compute_state_display.ts writes it with formatTime); the full
    and top cards printed the schedule's own 22:00-06:00, so a profile on a
    12-hour clock read 06:05 PM in Complete at above it. The schedule is
    written as the other times are now - 10:00 PM-06:00 AM on 12 hours or
    in English, 22:00-06:00 on 24 or in Italian, 22.00-06.00 in Danish English,
    the browser's own clock on the system's format or with no profile, and
    the browser's language with a tag it refuses. Its start and end are the
    car's own times: a profile on the server's zone does not move them, and
    a zone the browser does not know changes nothing. Midnight reads 12:00
    AM on 12 hours and 00:00 on 24, a minute to midnight 11:59 PM and
    23:59, and a state that is not a time of day keeps its first five
    characters, as before."""
    profile = _profile
    us = _evaluate(_SCHEDULE, context=_US, arg={
        "24": profile("en", "24"),
        "24 off": {"off": True, **profile("en", "24")},
        "12": profile("en", "12"),
        "12 midnight to noon": {"start": "00:00:00", "end": "12:00:00",
                                **profile("en", "12")},
        "24 midnight to noon": {"start": "00:00:00", "end": "12:00:00",
                                **profile("en", "24")},
        "12 a minute to midnight": {"start": "23:59:00", "end": "00:01:00",
                                    **profile("en", "12")},
        "24 a minute to midnight": {"start": "23:59:00", "end": "00:01:00",
                                    **profile("en", "24")},
        "language en": profile("en", "language"),
        "language it": profile("it", "language"),
        "12 server": profile("en", "12", "server"),
        "24 unknown zone": {"server": "Nowhere/Atlantis", **profile("en", "24", "server")},
        "system": profile("it", "system"),
        "no locale": {},
        "24 bad tag": profile("x!y", "24"),
        "24 en-DK": {"ref": {"lang": "en-DK", "cycle": "h23"}, **profile("en-DK", "24")},
        "not a time": {"start": "24:00:00", "end": "07:60:00", **profile("en", "12")},
    })
    # The US-English browser's own clock is 12-hour, so the system's format
    # and no profile show it.
    assert us["system"]["browser"] == ["10:00 PM", "06:00 AM"], us["system"]
    assert us["24 en-DK"]["ref"] == ["22.00", "06.00"], us["24 en-DK"]
    faults = _schedule_faults(us, {
        "24": ("22:00", "06:00", False), "24 off": ("22:00", "06:00", True),
        "12": ("10:00 PM", "06:00 AM", False),
        "12 midnight to noon": ("12:00 AM", "12:00 PM", False),
        "24 midnight to noon": ("00:00", "12:00", False),
        "12 a minute to midnight": ("11:59 PM", "12:01 AM", False),
        "24 a minute to midnight": ("23:59", "00:01", False),
        "language en": ("10:00 PM", "06:00 AM", False),
        "language it": ("22:00", "06:00", False),
        "12 server": ("10:00 PM", "06:00 AM", False),
        "24 unknown zone": ("22:00", "06:00", False),
        "system": (None, None, False), "no locale": (None, None, False),
        "24 bad tag": ("22:00", "06:00", False),
        "24 en-DK": ("22.00", "06.00", False),
        "not a time": ("24:00", "07:60", False)})
    gb = _evaluate(_SCHEDULE, context=_GB, arg={
        "12 en-GB": profile("en-GB", "12"),
        "language en": profile("en", "language"),
        "system": profile("en", "system"),
    })
    assert gb["system"]["browser"] == ["22:00", "06:00"], gb["system"]
    faults += _schedule_faults(gb, {
        "12 en-GB": ("10:00 pm", "06:00 am", False),
        "language en": ("10:00 PM", "06:00 AM", False),
        "system": (None, None, False)})
    ko = _evaluate(_SCHEDULE, context=_KO, arg={
        "12 en": profile("en", "12"),
        "system en": profile("en", "system"),
    })
    # The Korean browser writes its own day period, not the English one.
    assert "pm" not in ko["system en"]["browser"][0].lower(), ko["system en"]
    faults += _schedule_faults(ko, {
        "12 en": ("10:00 PM", "06:00 AM", False),
        "system en": (None, None, False)})
    assert faults == [], faults


# Where the schedule's two times draw in a page of the given direction, in
# each big card: for each time, its digits and the words beside them
# (Range rectangles, left and right), found by the text the browser writes
# for it; and what the row has between the two.
_SCHEDULE_DRAWN = r"""(arg) => {
    document.dir = arg.dir;                 // as Home Assistant sets it
    const wrap = document.createElement("div");
    document.body.appendChild(wrap);
    const out = {};
    const write = (hh) => new Intl.DateTimeFormat(arg.locale.language, {
        hour: "2-digit", minute: "2-digit", timeZone: "UTC", hourCycle: arg.cycle,
    }).format(new Date(Date.UTC(2023, 0, 1, hh, 0)));
    const digits = /[0-9\u0660-\u0669\u06f0-\u06f9]+[:.][0-9\u0660-\u0669\u06f0-\u06f9]+/;
    for (const tag of ["geely-card", "geely-card-top"]) {
        const el = document.createElement(tag);
        el.style.width = "500px";
        wrap.appendChild(el);
        el.setConfig({});
        const h = window.mkHass({});
        h.locale = arg.locale;
        const put = (id, state) => { h.states[id] = { entity_id: id, state, attributes: {} }; };
        put("switch.car_scheduled_charging", "on");
        put("time.car_scheduled_charging_start", "22:00:00");
        put("time.car_scheduled_charging_end", "06:00:00");
        el.hass = h;
        const label = el._t("row.schedule", "Schedule");
        const row = [...el.shadowRoot.querySelectorAll(".row")].find(
            (r) => r.querySelector("span").textContent.trim() === label);
        const node = row.querySelector("b").firstChild;
        const s = node.data;
        const box = (a, b) => {
            const r = document.createRange();
            r.setStart(node, a);
            r.setEnd(node, b);
            const q = r.getBoundingClientRect();
            return [Math.round(q.left), Math.round(q.right)];
        };
        const times = [22, 6].map((hh) => {
            const t = write(hh), at = s.indexOf(t), m = t.match(digits);
            if (at < 0) return { found: false, text: s };
            const words = (t.slice(0, m.index) + " " + t.slice(m.index + m[0].length)).trim();
            const w = words ? at + t.indexOf(words) : -1;
            return { found: at >= 0, digits: box(at + m.index, at + m.index + m[0].length),
                     words, period: words ? box(w, w + words.length) : null };
        });
        out[tag] = { times, between: s.slice(s.indexOf("\u2069") + 1, s.lastIndexOf("\u2068")) };
        el.remove();
    }
    wrap.remove();
    return out;
}"""


def test_the_schedule_keeps_each_day_period_beside_its_digits():
    """Without isolate marks a 12-hour schedule's day periods leave their
    digits: a right-to-left page draws an English range as PM-06:00 AM
    10:00, the start's PM on the far side of the end, and a left-to-right
    page draws a Persian range's day periods away from their digits. Each
    time is isolated, as on the ready chip and the Synced line: in a page of
    either direction PM stays right of its digits and a Persian day period
    left of its own. The start is on the left in both, like the words round
    it, whatever the language and the clock; a right-to-left page drew
    22:00-06:00 (off) as (off) 06:00-22:00. Its reader may take a range from
    either end, so an arrow stands for the dash there."""
    cases = {
        "en 12": ({"language": "en", "time_format": "12", "time_zone": "local"}, "h12"),
        "fa 12": ({"language": "fa", "time_format": "12", "time_zone": "local"}, "h12"),
        "en 24": ({"language": "en", "time_format": "24", "time_zone": "local"}, "h23"),
    }
    faults = []
    for page in ("rtl", "ltr"):
        for name, (locale, cycle) in cases.items():
            got = _evaluate(_SCHEDULE_DRAWN, context=_US,
                            arg={"dir": page, "locale": locale, "cycle": cycle})
            for tag, row in got.items():
                start, end = row["times"]
                where = (page, name, tag, start, end)
                if not (start["found"] and end["found"]):
                    faults.append(("a time not found",) + where)
                    continue
                if start["digits"][1] > end["digits"][0]:
                    faults.append(("the start is not on the left",) + where)
                if row["between"] != (" %s " % ARROW if page == "rtl" else chr(0x2013)):
                    faults.append(("between the two", ascii(row["between"])) + where)
                for t in (start, end):
                    if name == "en 12":
                        if t["words"] not in ("PM", "AM") or t["period"][0] < t["digits"][1]:
                            faults.append(("day period not right of its digits",) + where)
                    elif name == "fa 12":
                        if not t["words"] or t["words"].isascii() or t["period"][1] > t["digits"][0]:
                            faults.append(("day period not left of its digits",) + where)
                    elif t["period"] is not None:
                        faults.append(("a day period on 24 hours",) + where)
    assert faults == [], faults


# drawnLines(root): for all that is laid out as one run of text - a text and
# its inline neighbours, or a flex row's own text - that text and the same
# characters in the order they are seen in: line by line from the top, each
# line from its left edge (Range rectangles). Spaces and direction marks are
# left out of both, and so are drawings.
_DRAWN_LINES = r"""
window.drawnLines = (root, apart) => {
    const out = [];
    const texts = (n) => (n.nodeType === 3 ? [n]
        : /^(style|svg)$/.test(n.localName) ? [] : [...n.childNodes].flatMap(texts));
    const read = (run) => {
        const lines = [];
        let text = "";
        for (const node of run.flatMap(texts)) {
            for (let i = 0; i < node.data.length; i++) {
                if (/[\s\u200e\u200f\u2066-\u2069]/.test(node.data[i])) continue;
                const r = document.createRange();
                r.setStart(node, i);
                r.setEnd(node, i + 1);
                const q = r.getBoundingClientRect();
                if (!q.width) continue;
                // Two letters are on one line when they share half the smaller
                // one's height, as a small unit does with its large number.
                let line = lines.find((l) => Math.min(l.b, q.bottom) - Math.max(l.t, q.top)
                    > Math.min(l.b - l.t, q.height) / 2);
                if (!line) lines.push(line = { t: q.top, b: q.bottom, chars: [], text: "" });
                line.chars.push([q.left, node.data[i]]);
                line.text += node.data[i];
                text += node.data[i];
            }
        }
        lines.sort((a, b) => a.t - b.t);
        const drawn = (l) => l.chars.sort((a, b) => a[0] - b[0]).map((c) => c[1]).join("");
        if (apart) lines.forEach((l) => out.push([l.text, drawn(l)]));
        else if (text) out.push([text, lines.map(drawn).join("")]);
    };
    const walk = (el) => {
        if (/^(style|svg)$/.test(el.localName)) return;
        const row = /flex|grid/.test(getComputedStyle(el).display);
        let run = [];
        for (const n of el.childNodes) {
            const inline = n.nodeType === 3
                || (n.nodeType === 1 && getComputedStyle(n).display === "inline");
            if (inline && !row) { run.push(n); continue; }
            read(run);
            run = [];
            if (n.nodeType === 3) read([n]); else if (n.nodeType === 1) walk(n);
        }
        read(run);
    };
    [...root.children].forEach(walk);
    return out;
};
"""

def _lines_arg(lang, plain):
    """The states and cases the two tests below draw, `arg` for _LINES_OF_ALL,
    with a profile in `lang`."""
    own = {"language": lang, "time_format": "24", "time_zone": "local"}
    en = {"language": "en", "time_format": "12", "time_zone": "local"}
    es = {"language": "ca", "time_format": "12", "time_zone": "local"}
    charging = {"sensor.car_charger_connection": "Charging",
                "sensor.car_charging_power": ["7.4", "kW"]}
    return {
        "dir": "rtl", "lang": lang, "plain": plain,
        "cards": [[tag, {}] for tag in CARD_TAGS] + [
            ["geely-card-compact", {"battery_size": 24, "show_parked": True,
                                    "charging_countdown": True}]],
        "states": {
            "sensor.car_interior_temperature": ["-5", DEG_C],
            "sensor.car_exterior_temperature": ["-3", DEG_C],
            "sensor.car_last_updated": "2026-12-22T23:05:00Z",
            "sensor.car_charge_complete": "2026-12-22T23:05:00Z",
            "sensor.car_time_to_full_charge": ["249", "min"],
            "sensor.car_range_at_full_charge": ["410", "km"],
            "sensor.car_pack_power": ["-3.2", "kW"],
            "switch.car_scheduled_charging": "off",
            "time.car_scheduled_charging_start": "22:00:00",
            "time.car_scheduled_charging_end": "06:00:00",
            "sensor.car_total_mileage": ["18240", "km"],
            "sensor.car_average_consumption": ["16.8", "kWh/100 km"],
        },
        "cases": {
            "charging": {"locale": own, "states": charging},
            **({"charging on 12 hours": {"locale": en, "states": charging},
                "charging in Spanish time": {"locale": es, "states": charging}}
               if lang != "he" else
               {"charging on 12 hours": {"locale": {**own, "time_format": "12"},
                                         "states": charging}}),
            "two open": {"locale": own, "opts": {"driverDoor": "on", "defrost": "off"},
                         "states": {"binary_sensor.car_trunk": "on",
                                    "lock.car_doors": "unlocked"}},
            "moving": {"locale": own, "opts": {"speed": "63", "engine": "Running"}},
            "asking twice": {"locale": own, "arm": ["unlock"], "menu": True},
            "asking twice for the windows": {"locale": own, "arm": ["windows_open"]},
            "another car's name": {"locale": own, "cfg": {"name": "2026 EX5 (blue)!"}},
            "no reading": {"locale": own, "cfg": {"prefix": "nocar"}},
            "no climate now": {"locale": own, "states": {"climate.car_climate": "unavailable"}},
            "no car": {"locale": own, "none": True},
        }}


# Each card in a page of the given direction and in each state of the car,
# as drawnLines reads it; `plain`, a bare line put into the same page.
_LINES_OF_ALL = "(arg) => {" + _DRAWN_LINES + r"""
    document.dir = arg.dir;
    const wrap = document.createElement("div");
    wrap.style.width = "520px";
    document.body.appendChild(wrap);
    const plain = document.createElement("div");
    plain.innerHTML = `<p>${arg.plain}</p>`;
    wrap.appendChild(plain);
    const out = { plain: drawnLines(plain) }, apart = arg.lang === "he";
    plain.remove();
    for (const [name, c] of Object.entries(arg.cases)) {
        for (const [tag, cfg] of arg.cards) {
            const el = document.createElement(tag);
            wrap.appendChild(el);
            el.setConfig({ ...cfg, ...c.cfg });
            const h = window.mkHass({ seats: {}, fuel: {}, service: { days: "21", km: "820" },
                covers: { windows: "open", windowsPos: 8, sunroof: "closed" }, ...c.opts });
            h.language = c.locale.language;
            h.locale = c.locale;
            for (const [id, v] of Object.entries({ ...arg.states, ...c.states })) {
                const [state, unit] = Array.isArray(v) ? v : [v];
                h.states[id] = { entity_id: id, state,
                                 attributes: unit ? { unit_of_measurement: unit } : {} };
            }
            if (c.none) h.entities = { "light.hall": { platform: "hue" } };
            el.hass = h;
            for (const key of c.arm || []) el._onAction(key);
            const lines = drawnLines(el.shadowRoot, apart);
            if (c.menu && tag === "geely-card-compact") {
                el._openWindowsMenu();
                const menu = document.querySelector("dialog .win-menu");
                menu.querySelector("button").click();
                lines.push(...drawnLines(menu, apart));
                menu.parentElement.close();
            }
            out[name + ", " + tag + (cfg.battery_size ? " with its options" : "")] = lines;
            el.remove();
        }
    }
    wrap.remove();
    return out;
}"""


def test_a_line_reads_in_the_order_of_its_words_in_a_right_to_left_page():
    """The page of an Urdu or a Persian profile reads right to left, and the
    cards have neither language: their words are the English ones there,
    as they were in a Hebrew one. A line that starts with a number was drawn in
    pieces, the number past the words it belongs with: "256 EV, 480 fuel"
    as EV, 480 fuel 256, "21 d / 820 km" as d / 820 km 21, "12 V battery" as
    V battery 12, a cabin at -5 degrees with its minus after the 5, "sure?"
    as ?sure. Every line of every card must read in the order it is written
    in, whatever the car reports. `plain` shows that the page does this to a
    line nobody took care of: if it ever stops, the rest proves nothing."""
    got = _evaluate(_LINES_OF_ALL, context=_US,
                    arg=_lines_arg("ur", "256 EV %s 480 fuel" % MID))
    assert got.pop("plain") == [["256EV%s480fuel" % MID, "EV%s480fuel256" % MID]], got
    faults = [(where, text, drawn) for where, lines in got.items()
              for text, drawn in lines if drawn != text]
    assert faults == [], faults
    # The lines this is about were on the cards.
    seen = {text for lines in got.values() for text, _ in lines}
    for text in ("256EV%s480fuel" % MID, "61%%%s62%%fuel" % MID,
                 "61%%%s62%%fuel%s-5%sin" % (MID, MID, DEGREE),
                 "61%%%s-5%sin" % (MID, DEGREE), "61%%%s-5%s" % (MID, DEGREE),
                 "-5" + DEGREE, "7.4kW", "249min", "-3.2kW", "21d/820km", "12Vbattery",
                 "06:05PM", "06:05p.m.", "22:00%s06:00(off)" % ARROW,
                 "2open", "2openingsopen", "sure?", "2026EX5(blue)!", DASH + "km",
                 DASH + DEGREE):
        assert text in seen, (text, sorted(seen))
    for tag in CARD_TAGS:
        assert any(text.startswith("NoGeelyvehiclefound.") and text.endswith("_battery.")
                   for text, _ in got["no car, " + tag]), (tag, got["no car, " + tag])


def _from_the_right(text):
    """A line with Hebrew words in it as its letters stand from left to right
    where it is read from the right: the words and their letters turned over,
    and a value among them - 7.4kW, -3 degrees, 18:05 - in one piece, as it
    is written. The schedule's two times keep their order in any page, and
    a line without such a word is one that reads from the left. One line of
    the drawing at a time (drawnLines' `apart`)."""
    if not re.search("[א-ת]", text):
        return text
    pieces = re.findall("[א-ת׳]+-?|[-+]?[0-9A-Za-z](?:[0-9A-Za-z.,:/+_%s-]*[0-9A-Za-z%%%s%s])?|%s%%|."
                        % (ARROW, DEGREE, DASH, DASH), text)
    pieces = [p[::-1] if re.match("[א-ת]", p) else p for p in pieces]
    return "".join(pieces if ARROW in text else reversed(pieces))


def test_a_hebrew_line_reads_from_the_right_and_a_value_in_it_from_the_left():
    """The cards have Hebrew words, in the page that is laid out for them.
    The words of a line follow one another from the right, and each value
    among them stays in one piece: "7.4 kW" was drawn as kW 7.4 after the
    word for charging, and a cabin at -3 degrees with its minus on the far
    side, before such a value went in between isolate marks. `plain` is a
    line nobody took care of, drawn in pieces."""
    got = _evaluate(_LINES_OF_ALL, context=_US,
                    arg=_lines_arg("he", "בטעינה %s 7.4 kW" % MID))
    (text, drawn), = got.pop("plain")
    assert (text, drawn) == ("בטעינה%s7.4kW" % MID, "kW7.4%sהניעטב" % MID), (text, drawn)
    # A card that finds no car says so in a sentence that names a setting and
    # two ids: each in one piece, and the full stops on the left of their words.
    for where in [where for where in got if where.startswith("no car")]:
        text, drawn = ("".join(part) for part in zip(*got.pop(where)))
        assert text.startswith("GeelyConnectלאנמצארכבGeely.ישלהגדירprefix:"), (where, text)
        for piece in (".Geelyבכר", "prefix:", "my_geely_ex5", ".sensor.my_geely_ex5_battery"):
            assert piece in drawn, (where, piece, drawn)
    faults = [(where, text, drawn, _from_the_right(text)) for where, lines in got.items()
              for text, drawn in lines if drawn != _from_the_right(text)]
    assert faults == [], faults
    seen = {text for lines in got.values() for text, _ in lines}
    for text in ("הסוללהבטעינה%s7.4kW" % MID, "בנסיעה%s63km/h" % MID,
                 "256בחשמל%s480בדלק" % MID, "61%%%s62%%דלק%s-5%sבפנים" % (MID, MID, DEGREE),
                 "בפנים%s-3%sבחוץ" % (MID, DEGREE), "סונכרןב-18:05", "מצבר12V",
                 "טווחב-100%", "22:00%s06:00(כבוי)" % ARROW, "פתוחיםברכב:2",
                 "פתוחים:2", "לאשר?", "21d/820km", "2026EX5(blue)!"):
        assert text in seen, (text, sorted(seen))


def test_the_words_on_the_car_from_above_are_not_spaced_in_hebrew():
    """WebKit, Safari's engine, sets the letters of a spaced text in a drawing
    one at a time and from the left: the Hebrew names on the car came out
    mirrored there. Their places do not show it - that engine gives each
    letter the rectangle of the whole word - so this holds the spacing, in a
    page whose theme spaces its letters too."""
    spacing = """(() => {
        document.body.style.letterSpacing = "2px";
        return ["lab", "stat"].map((of) => getComputedStyle(
            el.shadowRoot.querySelector(".tv-" + of)).letterSpacing);
    })()"""
    got = _mount_lang("geely-card-top", spacing, "he")
    assert set(got) <= {"normal", "0px"}, got
    # Urdu has no words of its own here: the English ones keep theirs.
    for lang in ("en", "ur"):
        assert _mount_lang("geely-card-top", spacing, lang) == ["1.25px", "2px"], lang


# cutLines(root): for each element that hides what does not fit in it, and
# in which some of a line does not, that line, which of its ends is seen, and
# whether the box the line is laid out in puts an ellipsis where it stops. One
# with no width at all hides the whole of it, as the narrowest strip does its
# percentages.
_CUT_LINES = r"""
window.cutLines = (root) => {
    const out = {};
    root.querySelectorAll("*").forEach((el) => {
        if (el.closest("svg") || !el.clientWidth || getComputedStyle(el).overflowX === "visible") return;
        const chars = [], all = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
        let line = null;
        for (let n = all.nextNode(); n; n = all.nextNode()) {
            if (!/\S/.test(n.data)) continue;
            line = n.parentElement;
            while (getComputedStyle(line).display === "inline") line = line.parentElement;
            for (let i = 0; i < n.data.length; i++) {
                const r = document.createRange();
                r.setStart(n, i);
                r.setEnd(n, i + 1);
                const q = r.getBoundingClientRect();
                if (q.width && /\S/.test(n.data[i])) chars.push(q);
            }
        }
        if (!chars.length) return;
        const box = el.getBoundingClientRect();
        const [first, last] = [chars[0], chars[chars.length - 1]].map(
            (q) => q.left > box.left - 1 && q.right < box.right + 1);
        const s = getComputedStyle(line);
        const dots = s.overflowX !== "visible" && s.textOverflow === "ellipsis";
        if (!first || !last) out[el.textContent.trim()] = { first, last, dots };
    });
    return out;
};
"""


def test_a_line_too_long_for_its_place_is_cut_at_its_end_in_a_right_to_left_page():
    """Where a line does not fit, the page cut it at its own end: the left
    one in a right-to-left page, which is where the cards' English words
    begin. The strip's "Driving, actions locked", all it says of the driving
    lock, read as "g, actions locked" on a phone, and Rapid heat as "pid
    heat", before the two presets took a second line. Such a line is cut at the end of its own words, as in a
    left-to-right page. One that has room stands where the page's lines
    begin. The English words, in a page of either direction, and the Hebrew
    ones in the page a Hebrew profile gets."""
    script = "(arg) => {" + _CUT_LINES + r"""
        const out = [], short = {};
        for (const dir of arg.dirs) {
            document.dir = dir;
            const strip = document.createElement("geely-card-strip");
            strip.style.cssText = "display:block;width:480px;font-family:Arial,sans-serif";
            document.body.appendChild(strip);
            strip.setConfig({});
            strip.hass = { ...window.mkHass({}), locale: arg.locale };
            const place = strip.shadowRoot.querySelector(".status"), text = document.createRange();
            text.selectNodeContents(place.querySelector("bdi") || place);   // the letters, not their box
            const a = place.getBoundingClientRect(), b = text.getBoundingClientRect();
            short[dir] = [place.textContent, b.left - a.left, a.right - b.right];
            strip.remove();
            for (const tag of arg.tags) {
                for (const width of [300, 340, 380]) {
                    const el = document.createElement(tag);
                    el.style.cssText = `display:block;width:${width}px;font-family:Arial,sans-serif`;
                    document.body.appendChild(el);
                    el.setConfig({ name: "A long name for a car that has no room" });
                    const h = window.mkHass({ seats: {}, speed: "63", engine: "Running" });
                    h.locale = arg.locale;
                    el.hass = h;
                    out.push([dir, tag, width, cutLines(el.shadowRoot)]);
                    el.remove();
                }
            }
        }
        return [out, short];
    }"""
    for lang, dirs, locked, driving, heat, cool in (
            ("ur", ("ltr", "rtl"), "Locked", "Driving %s actions locked" % MID,
             "Rapid heat", "Rapid cool"),
            ("he", ("rtl",), "נעול", "בנסיעה %s הפעולות חסומות" % MID,
             "חימום מהיר", "קירור מהיר")):
        got, short = _evaluate(script, arg={"tags": list(CARD_TAGS), "dirs": dirs,
                                            **_profile(lang, "24")})
        faults = [(lang, dir, tag, width, text, seen) for dir, tag, width, lines in got
                  for text, seen in lines.items()
                  if seen != {"first": True, "last": False, "dots": True}]
        assert faults == [], faults
        for dir in dirs:
            near, far = (1, 2) if dir == "ltr" else (2, 1)
            assert (short[dir][0] == locked and abs(short[dir][near]) < 1.5
                    and short[dir][far] > 50), (lang, short)
        # The strip's line was cut, in every page, and the presets' were not.
        for dir in dirs:
            cut = {(tag, text) for where, tag, _, lines in got if where == dir for text in lines}
            assert ("geely-card-strip", driving) in cut, (lang, dir, cut)
            for tag in ("geely-card", "geely-card-top"):
                assert not {(tag, heat), (tag, cool)} & cut, (lang, dir, cut)


def test_the_top_views_door_words_stand_beside_the_car_in_any_page():
    """Each door's word is set by its end next to the car, and "start" and
    "end" go by the direction: a right-to-left page laid all four on the car,
    over its glass. The drawing is the same in a page of either
    direction."""
    got = _evaluate("""() => ["ltr", "rtl"].map((dir) => {
        document.dir = dir;
        const el = document.createElement("geely-card-top");
        el.style.cssText = "display:block;width:420px;font-family:Arial,sans-serif";
        document.body.appendChild(el);
        el.setConfig({ animations: false });
        el.hass = window.mkHass({ covers: { sunroof: "closed" } });
        const svg = el.shadowRoot.querySelector(".cartop"), at = svg.getBoundingClientRect();
        // The car's body is the drawing's first painted shape.
        const body = svg.querySelector(".paint").getBoundingClientRect();
        const words = [...svg.querySelectorAll("text")].map((t) => {
            const q = t.getBoundingClientRect();
            return { text: t.textContent, left: Math.round(q.left - at.left), right: Math.round(q.right - at.left),
                     on: Math.round(Math.min(q.right, body.right) - Math.max(q.left, body.left)),
                     door: t.getAttribute("text-anchor") !== "middle" };
        });
        el.remove();
        return words;
    })""")
    assert got[0] == got[1], got
    doors = [w for w in got[0] if w["door"]]
    assert [w["text"] for w in doors] == ["Closed"] * 4, doors
    assert max(w["on"] for w in doors) < 0, doors


def test_a_change_of_clock_in_the_profile_redraws_the_card():
    """A clock or zone changed in the profile moves no entity, so an
    unchanged signature would skip the render and leave the old time on the
    card until the next poll - the reason the signature carries the
    language too. Each step changes one setting and the time it shows: the
    clock, the zone, the clock back to the language's, a language that
    writes the other clock, then on 12 hours a tag alone, en to en-GB,
    which writes the day period otherwise."""
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const h = window.mkHass({});
        h.locale = { language: "en", time_format: "language", time_zone: "local" };
        h.config.time_zone = "Australia/Sydney";
        h.states["sensor.car_last_updated"] = { entity_id: "sensor.car_last_updated",
            state: "2026-12-22T23:05:00Z", attributes: { device_class: "timestamp" } };
        el.hass = h;
        const synced = () => el.shadowRoot.querySelectorAll(".footer .micro")[1]
            .textContent.replace(/[\u2068\u2069]/g, "")
            .replace(/[\u00a0\u202f]/g, " ").trim();
        const out = [synced()];
        for (const step of [{ time_format: "24" },
                            { time_format: "24", time_zone: "server" },
                            { time_zone: "server" },
                            { language: "en-GB", time_zone: "server" },
                            { time_format: "12" },
                            { language: "en-GB", time_format: "12" }]) {
            el.hass = { ...h, locale: { ...h.locale, ...step } };
            out.push(synced());
        }
        el.remove();
        return out;
    }""", context=_US)
    assert [g.lower() for g in got] == ["synced 06:05 pm", "synced 18:05",
                                       "synced 10:05", "synced 10:05 am",
                                       "synced 10:05", "synced 06:05 pm",
                                       "synced 06:05 pm"], got
    # The last step changes the tag alone, en to en-GB, both on 12 hours:
    # the day period follows it.
    assert (got[-2][-2:], got[-1][-2:]) == ("PM", "pm"), got


# ------------------------------------------- #29: the climate row on a phone

_ROWS_PROBE = """(() => {
    el.style.width = arguments0.width;
    el._fitActions();
    return [...el.shadowRoot.querySelectorAll(".crow")].map((r) => ({
        cls: r.className,
        lines: new Set([...r.children].map(
            (k) => Math.round(k.getBoundingClientRect().top))).size,
        overflow: Math.round(r.scrollWidth - r.clientWidth),
    }));
})()"""


def _rows(tag, width, **hass_opts):
    """Every climate row's line count at a given CARD width - not viewport."""
    probe = _ROWS_PROBE.replace("arguments0", json.dumps({"width": width}))
    return _mount(tag, probe, **hass_opts)


def test_the_temperature_row_stays_on_one_line_on_a_phone():
    """The stepper and the two rapid presets are one row, and at phone width
    Rapid cool dropped to a line of its own with a gap beside Rapid heat (#29).

    390px is a card on a phone; it is also a column in a desktop dashboard,
    which is why the rule behind this is a container query rather than a
    viewport media query - the viewport says nothing about how wide the card
    got. Below this a label takes a second line inside its button first."""
    for tag in ("geely-card", "geely-card-top"):
        for width in ("330px", "390px", "500px"):
            rows = _rows(tag, width)
            temp = [r for r in rows if "temprow" in r["cls"]]
            assert len(temp) == 1, (tag, width, rows)
            assert temp[0]["lines"] == 1, (tag, width, temp)
            assert temp[0]["overflow"] == 0, f"{tag} {width} overflows: {temp}"


def test_a_button_that_asks_stays_under_the_finger():
    """"sure?" is shorter than the word it stands for, or longer, so a row that was
    fitted again could go from two lines to one, or back, between the first tap
    and the second, which then landed on another button: in Portuguese a second
    tap on the trunk started the rapid heating."""
    probe = """(() => {
        const root = el.shadowRoot, out = [];
        for (const act of ["unlock", "trunk", "rapidcool"]) {
            for (let w = 470; w >= 290; w -= 5) {
                el.style.width = w + "px";
                el._fitActions();
                const b = root.querySelector(`[data-act="${act}"]`);
                if (!b) continue;
                b.scrollIntoView({ block: "center" });
                const r = b.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
                el._onAction(act);
                const asks = el._armed === act, at = root.elementFromPoint(x, y), hit = at && at.closest("[data-act]");
                out.push([act, w, asks, hit ? hit.dataset.act : null]);
                clearTimeout(el._armedTimer);
                el._armed = null; el._sig = ""; el._update();
            }
        }
        return out;
    })()"""
    for tag in ("geely-card-compact", "geely-card", "geely-card-strip", "geely-card-mini"):
        for lang in ("en", "it", "pt"):
            seen = _mount_wide(tag, 470, lang, probe)
            assert len(seen) > 40 and any(asks for _, _, asks, _ in seen), (tag, lang, seen[:5])
            wrong = [s for s in seen if s[2] and s[3] != s[0]]
            assert not wrong, (tag, lang, wrong)


def test_a_cover_that_asks_takes_no_more_room():
    """"sure?" is wider than Open in some languages. The button grew as it asked,
    its pair went to the next line, and in Dutch on a phone the second tap on
    the sunroof opened the sunshade."""
    probe = """([tag, langs]) => {
        const out = [];
        const el = document.createElement(tag);
        el.style.display = "block";
        document.body.style.margin = "0";
        document.body.appendChild(el);
        for (const language of langs) {
            el.setConfig({});
            const h = window.mkHass({ covers: { windows: "closed", sunroof: "closed", sunshade: "closed" } });
            h.locale = { language };
            el.hass = h;
            for (let w = 560; w >= 300; w -= 7) {
                el.style.width = w + "px";
                for (const act of ["windows_open", "sunroof_open"]) {
                    const place = () => { const r = el.shadowRoot.querySelector(`[data-act="${act}"]`).getBoundingClientRect();
                        return [r.left, r.top, r.width, r.height].map((n) => Math.round(n)).join(); };
                    const was = place();
                    el._onAction(act);
                    out.push([language, w, act, el._armed === act, was === place() || [was, place()]]);
                    clearTimeout(el._armedTimer);
                    el._armed = null; el._sig = ""; el._update();
                }
            }
        }
        const room = (act) => [act, el.shadowRoot.querySelector(`[data-act="${act}"]`).dataset.room || null];
        return [out, Object.fromEntries(["windows_open", "sunroof_open", "shade_open"].map(room))];
    }"""
    for tag in ("geely-card", "geely-card-top"):
        seen, rooms = _evaluate(probe, arg=[tag, ["it", "bg", "th", "pt", "he", "en"]])
        assert len(seen) > 400 and all(asks for _, _, _, asks, _ in seen), (tag, len(seen))
        moved = [s for s in seen if s[4] is not True]
        assert not moved, (tag, len(moved), moved[:4])
        # The shade's Open sends at once, and keeps no room for a question.
        assert rooms == {"windows_open": "sure?", "sunroof_open": "sure?", "shade_open": None}, (tag, rooms)


def test_the_two_presets_leave_the_temperature_s_line_together():
    """In a column of 300px - three to a view on a laptop's screen - the presets
    had 54px each beside the stepper and read "Rap|id..."; so did longer words
    on a wider card. They go to a line of their own then, both of them, with
    their words whole and no gap beside either (#29) - or to one each, where
    even half the card is too little."""
    probe = """(() => {
        const row = el.shadowRoot.querySelector(".temprow"), out = [];
        for (let w = 520; w >= 280; w -= 4) {
            el.style.width = w + "px";
            el._fitActions();
            const [temp, heat, cool] = [...row.children].map((k) => k.getBoundingClientRect());
            const cut = [...row.querySelectorAll(".cbtn span")]
                .filter((s) => s.scrollHeight > s.clientHeight + 1 || s.scrollWidth > s.clientWidth + 1);
            const split = row.classList.contains("split");
            const good = split
                ? heat.top >= temp.bottom && Math.abs(heat.width - cool.width) <= 8
                    && Math.abs(cool.right - row.getBoundingClientRect().right) <= 1
                    && (heat.top === cool.top || heat.left === cool.left)
                : temp.top === heat.top && heat.top === cool.top;
            out.push([w, split, good && !cut.length]);
        }
        return out;
    })()"""
    for tag in ("geely-card", "geely-card-top"):
        for lang in ("en", "it", "bg", "pt", "he"):
            seen = _mount_wide(tag, 520, lang, probe)
            assert all(good for _, _, good in seen), (tag, lang, [s for s in seen if not s[2]])
            splits = [split for _, split, _ in seen]
            assert splits == sorted(splits), (tag, lang, "back and forth", seen)
            assert splits[-1] and not splits[0], (tag, lang, splits)


def test_only_the_temperature_row_is_pinned_to_one_line():
    """The seat and air rows carry three to five buttons and are meant to wrap.
    Pinning them too would ellipsise every label, so the rule is scoped to the
    one row - and this is what says so."""
    rows = _rows("geely-card", "390px",
                 seats={"heatDriver": "High", "ventPassenger": "Medium"})
    others = [r for r in rows if "temprow" not in r["cls"]]
    assert others, "no seat rows rendered - the fixture stopped covering this"
    for r in others:
        assert "wrap" in r["cls"] and "nowrap" not in r["cls"], r


# ------------------------------------- seat heating and cooling on the big cards

_SEAT_PROBE = """(() => {
    const label = (sel) => [...el.shadowRoot.querySelectorAll(sel)]
        .map((n) => n.textContent.replace(/\\s+/g, " ").trim());
    return {
        headings: label(".csub"),
        buttons: [...el.shadowRoot.querySelectorAll('[data-act^="seat_"]')]
            .map((b) => ({ act: b.dataset.act,
                           text: b.textContent.replace(/\\s+/g, " ").trim(),
                           lit: b.classList.contains("on") })),
    };
})()"""


def test_the_big_cards_offer_seat_heating_and_cooling_per_seat():
    """One button per seat per feature, each showing its own level. The card is
    where these are reachable in one tap - the entities themselves are selects
    buried in the device page."""
    for tag in ("geely-card", "geely-card-top"):
        got = _mount(tag, _SEAT_PROBE, seats={"heatDriver": "High",
                                              "ventPassenger": "Medium"})
        assert any("Seat heating" in h for h in got["headings"]), (tag, got)
        assert any("Seat cooling" in h for h in got["headings"]), (tag, got)
        acts = {b["act"]: b for b in got["buttons"]}
        assert set(acts) == {"seat_heat_driver", "seat_heat_passenger",
                             "seat_vent_driver", "seat_vent_passenger"}, (tag, acts)
        assert "High" in acts["seat_heat_driver"]["text"], (tag, acts)
        assert "Medium" in acts["seat_vent_passenger"]["text"], (tag, acts)
        # A seat that is actually on has to look different from one that is off.
        assert acts["seat_heat_driver"]["lit"] is True, (tag, acts)
        assert acts["seat_heat_passenger"]["lit"] is False, (tag, acts)


_ACTION_ROW = """[...el.shadowRoot.querySelectorAll(".actions [data-act]")]
    .map((b) => b.dataset.act)"""

_ALL_ACTIONS = ["lock", "unlock", "climate", "defrost", "vent", "trunk", "find", "refresh"]


def test_hide_leaves_out_only_what_it_lists():
    """`hide:` is set per card (#92): an owner whose car has no heated seats
    hides that row and the trunk button on their own card. With no `hide:`
    every card draws exactly what it drew before the option."""
    seats = {"heatDriver": "Off", "ventPassenger": "Off"}
    for tag in ("geely-card", "geely-card-top"):
        assert _mount(tag, _ACTION_ROW) == _ALL_ACTIONS, tag
        got = _mount(tag, _SEAT_PROBE, seats=seats)
        assert {b["act"] for b in got["buttons"]} == {
            "seat_heat_driver", "seat_heat_passenger",
            "seat_vent_driver", "seat_vent_passenger"}, (tag, got)

        cfg = {"hide": ["trunk", "Seat_Heating", "no_such_part"]}
        assert _mount(tag, _ACTION_ROW, cfg=cfg) == [
            a for a in _ALL_ACTIONS if a != "trunk"], tag
        got = _mount(tag, _SEAT_PROBE, cfg=cfg, seats=seats)
        assert {b["act"] for b in got["buttons"]} == {
            "seat_vent_driver", "seat_vent_passenger"}, (tag, got)
        assert not any("Seat heating" in h for h in got["headings"]), (tag, got)
        assert any("Seat cooling" in h for h in got["headings"]), (tag, got)

        cfg = {"hide": ["seat_cooling", "lock", "refresh"]}
        assert _mount(tag, _ACTION_ROW, cfg=cfg) == [
            a for a in _ALL_ACTIONS if a not in ("lock", "refresh")], tag
        got = _mount(tag, _SEAT_PROBE, cfg=cfg, seats=seats)
        assert {b["act"] for b in got["buttons"]} == {
            "seat_heat_driver", "seat_heat_passenger"}, (tag, got)
    # Not a list: ignored, rather than hiding every name it happens to contain.
    assert _mount("geely-card", _ACTION_ROW, cfg={"hide": "trunk"}) == _ALL_ACTIONS


def test_a_trim_without_heated_seats_gets_no_row_at_all():
    """Better than a button that cannot do anything: the row is absent."""
    got = _mount("geely-card", _SEAT_PROBE)
    assert got["buttons"] == [], got
    assert not any("Seat" in h for h in got["headings"]), got


def test_only_the_advertised_seats_appear():
    got = _mount("geely-card", _SEAT_PROBE,
                 seats={"heatPassenger": None, "ventDriver": None,
                        "ventPassenger": None, "heatDriver": "Low"})
    assert [b["act"] for b in got["buttons"]] == ["seat_heat_driver"], got
    assert any("Seat heating" in h for h in got["headings"]), got
    assert not any("Seat cooling" in h for h in got["headings"]), got


def test_tapping_a_seat_steps_to_the_next_level_and_wraps():
    """Off -> Low -> Medium -> High -> Off, so one control reaches every level
    without a dropdown."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        // cooldown: 0 - the gate between commands is what this test is not
        // about, and two taps in a row is exactly what it holds back.
        el.setConfig({ cooldown: 0 });
        const hass = window.mkHass({ seats: { heatDriver: "Medium" } });
        el.hass = hass;
        el._onAction("seat_heat_driver");
        hass.states["select.car_seat_heat_driver"].state = "High";
        el._onAction("seat_heat_driver");
        return hass.serviceCalls.map((c) => [c[0], c[1], c[2].option]);
    }"""
    assert _evaluate(script) == [["select", "select_option", "High"],
                                ["select", "select_option", "Off"]]


def test_the_seat_buttons_are_locked_while_driving_like_everything_else():
    got = _mount("geely-card", """[...el.shadowRoot.querySelectorAll('[data-act^="seat_"]')]
                     .filter((b) => !b.hasAttribute("disabled")).length""",
                 seats={"heatDriver": "High"}, speed="63", engine="Running")
    assert got == 0, f"{got} seat buttons stayed live on a moving car"


# ---------------------------------------- navigating to where the car is parked

def test_the_big_cards_link_to_the_car_in_maps_and_waze():
    probe = """[...el.shadowRoot.querySelectorAll("a.nav")]
                 .map((a) => [a.textContent.trim(), a.getAttribute("href"),
                              a.getAttribute("target"), a.getAttribute("rel")])"""
    for tag in ("geely-card", "geely-card-top"):
        got = _mount(tag, probe, at=[32.0853, 34.7818])
        assert len(got) == 2, (tag, got)
        (m_label, m_href, m_t, m_rel), (w_label, w_href, _, _) = got
        assert m_label == "Maps" and w_label == "Waze", got
        assert "google.com/maps/dir/" in m_href and "32.085300,34.781800" in m_href, got
        assert "waze.com/ul?ll=32.085300,34.781800" in w_href and "navigate=yes" in w_href, got
        # Opening a map must not navigate the dashboard away, or leak the referrer.
        assert m_t == "_blank" and "noopener" in m_rel, got


def test_no_link_when_the_car_has_not_reported_where_it_is():
    """A link to 0,0 sends the owner to the Atlantic. No position, no button."""
    probe = 'el.shadowRoot.querySelectorAll("a.nav").length'
    assert _mount("geely-card", probe) == 0
    assert _mount("geely-card", probe, at=[0, 0]) == 0


def test_the_navigation_links_stay_usable_while_the_car_is_driving():
    """They open a map; they do not command the car. Someone whose car is being
    driven away is exactly who wants to see where it is."""
    probe = """[...el.shadowRoot.querySelectorAll("a.nav")]
                 .filter((a) => !a.hasAttribute("disabled")).length"""
    assert _mount("geely-card", probe, at=[32.1, 34.8],
                  speed="63", engine="Running") == 2


# ------------------------------------------ one command at a time, with a gap

def test_a_second_tap_during_the_wait_is_not_sent():
    """The car refuses a command that arrives while it is still executing the
    last one, and the refused command is dropped rather than queued - so the tap
    is lost and the owner gets an error toast. Holding it back here is the
    difference between one working command and one working plus one lost."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({});
        el.hass = hass;
        el._onAction("find");
        el._onAction("find");
        el._onAction("defrost");
        return hass.serviceCalls.map((c) => c[0] + "." + c[1]);
    }"""
    assert _evaluate(script) == ["button.press"]


def test_cooldown_zero_turns_the_gate_off_for_anyone_who_wants_it_off():
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 0 });
        const hass = window.mkHass({});
        el.hass = hass;
        el._onAction("find");
        el._onAction("find");
        return hass.serviceCalls.length;
    }"""
    assert _evaluate(script) == 2


def test_the_stepper_moves_the_number_now_and_tells_the_car_once():
    """Three taps from 22 to 23.5 used to be three commands, two of them dropped
    with "the last request has not yet been executed". The display has to keep up
    with the finger, and the car has to hear one number."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({});
        el.hass = hass;
        const shown = () => el.shadowRoot.querySelector(".tval").textContent.trim();
        el._onAction("tempup"); el._onAction("tempup"); el._onAction("tempup");
        const afterTaps = { shown: shown(), sent: hass.serviceCalls.length };
        setTimeout(() => done({ afterTaps,
            sent: hass.serviceCalls.map((c) => c[2].temperature) }), 1600);
    })"""
    got = _evaluate(script, timeout=8000)
    assert got["afterTaps"] == {"shown": "23.5\u00b0", "sent": 0}, got
    assert got["sent"] == [23.5], got


def test_a_command_the_car_refused_because_it_was_busy_is_retried_once():
    """A refused command never ran, so a retry is the only way it happens - and
    that is a different thing from the second command this project reverted in
    v1.21.5, which raced a first one that *was* running."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 0.05 });
        const hass = window.mkHass({});
        let attempts = 0;
        hass.callService = () => {
            attempts += 1;
            return attempts === 1
              ? Promise.reject({ message: "The last request has not yet been executed, please send the command later!" })
              : Promise.resolve();
        };
        el.hass = hass;
        el._onAction("find");
        setTimeout(() => done(attempts), 900);
    })"""
    assert _evaluate(script, timeout=8000) == 2


def test_a_real_refusal_is_not_retried_and_still_reaches_the_user():
    """Only "still busy" earns a retry. Anything else is the car saying no, and
    hiding it would leave the owner believing a command worked."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 0.05 });
        const hass = window.mkHass({});
        let attempts = 0, surfaced = null;
        hass.callService = () => {
            attempts += 1;
            return Promise.reject({ message: "feature not available on this vehicle" });
        };
        el.hass = hass;
        // The card raises its own toast, the way Home Assistant's cards do.
        el.addEventListener("hass-notification", (e) => { surfaced = e.detail.message; });
        el._onAction("find");
        addEventListener("unhandledrejection", (e) => e.preventDefault());
        setTimeout(() => done({ attempts, surfaced }), 700);
    })"""
    got = _evaluate(script, timeout=8000)
    assert got["attempts"] == 1, got
    assert got["surfaced"] == "Geely: feature not available on this vehicle", got


_BUSY = "The last request has not yet been executed, please send the command later!"


def _busy_said(label):
    """What the card says of a command the car was too busy for."""
    return (f"Geely: {label} was not carried out: the car is still busy with the previous"
            " command. Try again in about a minute")


def test_a_busy_unlock_is_not_sent_again_after_the_car_was_locked():
    """The quiet retry did not look at what happened since: an Unlock refused
    as busy went out again two waits later, over a Lock sent in between, and
    the car was left open. The retry never knew of the Lock - from this
    card, from another one, from the Geely app - and a timer cannot ask. So
    a command that opens the car is never sent by a timer: refused as busy,
    it is said, and the owner presses again. A Lock pressed during the
    refusal's own wait is held back, as after any refusal; one pressed after
    it goes out and stays the last word."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 0.2 });
        const hass = window.mkHass({});
        const calls = [];
        let surfaced = null;
        hass.callService = (domain, service) => {
            calls.push(`${domain}.${service}`);
            return calls.length === 1
              ? Promise.reject({ message: "%s" })
              : Promise.resolve();
        };
        el.hass = hass;
        el.addEventListener("hass-notification", (e) => { surfaced = e.detail.message; });
        addEventListener("unhandledrejection", (e) => e.preventDefault());
        tapTwice(el, "unlock");
        // One Lock inside the refusal's wait (200 ms), one after the moment
        // the old second try came due (400 ms).
        setTimeout(() => el._onAction("lock"), 30);
        setTimeout(() => el._onAction("lock"), 450);
        setTimeout(() => done({ calls, surfaced }), 1200);
    })""" % _BUSY
    got = _evaluate(script, timeout=8000)
    assert got["calls"] == ["lock.unlock", "lock.lock"], got
    assert got["surfaced"] == _busy_said("Unlock"), got


def test_no_command_that_opens_the_car_is_retried_and_a_closing_one_still_is():
    """Each action that opens something - the doors, the tailgate, the front
    trunk, the windows, the roof and its shade, the window vent, and rapid
    cooling, which cracks the windows - is sent once and its busy refusal is
    said. Lock, a close, rapid warming and the rest keep the quiet second
    try."""
    script = """() => Promise.all(%s.map(([action, taps]) => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 0.05 });
        const hass = window.mkHass({});
        const calls = [];
        let surfaced = null;
        hass.callService = (domain, service, data) => {
            calls.push(`${domain}.${service} ${data.entity_id}`);
            return calls.length === 1
              ? Promise.reject({ message: "%s" })
              : Promise.resolve();
        };
        el.hass = hass;
        el.addEventListener("hass-notification", (e) => { surfaced = e.detail.message; });
        addEventListener("unhandledrejection", (e) => e.preventDefault());
        if (taps === 2) tapTwice(el, action);
        else el._onAction(action);
        setTimeout(() => { el.remove(); done({ action, calls, surfaced }); }, 600);
    })))""" % (json.dumps([["unlock", 2], ["trunk", 2], ["frunk", 2],
                           ["windows_open", 2], ["sunroof_open", 2],
                           ["shade_open", 1], ["vent", 1], ["rapidcool", 1],
                           ["lock", 1], ["windows_close", 1], ["find", 1],
                           ["rapidheat", 1]]), _BUSY)
    got = {r["action"]: r for r in _evaluate(script, timeout=15000)}
    for action, label in (("unlock", "Unlock"), ("trunk", "Trunk"), ("frunk", "Frunk"),
                          ("windows_open", "Open Windows"), ("sunroof_open", "Open Sunroof"),
                          ("shade_open", "Open Shade"), ("vent", "Vent"), ("rapidcool", "Rapid cool")):
        assert len(got[action]["calls"]) == 1, got[action]
        assert got[action]["surfaced"] == _busy_said(label), got[action]
    assert got["rapidcool"]["calls"][0].startswith("climate.set_preset_mode"), got["rapidcool"]
    for action in ("lock", "windows_close", "find", "rapidheat"):
        calls = got[action]["calls"]
        assert len(calls) == 2 and calls[0] == calls[1], got[action]
        assert got[action]["surfaced"] is None, got[action]


def test_a_refusal_in_the_pop_up_or_after_the_card_left_still_reaches_home_assistant():
    """Home Assistant shows a card's toast from its own root element. The
    summary cards' pop-up sits in a dialog under <body>, outside that
    element, and so does a card taken off the page while its command was in
    flight: their toasts went nowhere. Now that a busy Unlock is said rather
    than sent again, the toast is the only sign it did not go out. A card
    inside the root still says it once."""
    script = """() => new Promise((done) => {
        const root = document.createElement("home-assistant");
        document.body.appendChild(root);
        const got = [];
        root.addEventListener("hass-notification", (e) => got.push(e.detail.message));
        addEventListener("unhandledrejection", (e) => e.preventDefault());
        const mk = (parent, answer) => {
            const el = document.createElement("geely-card");
            parent.appendChild(el);
            el.setConfig({ cooldown: 0.05 });
            const hass = window.mkHass({});
            hass.callService = answer;
            el.hass = hass;
            return el;
        };
        const refuse = () => Promise.reject({ message: "%s" });
        // Inside Home Assistant's root, as a card on a dashboard is.
        const inside = mk(root, refuse);
        tapTwice(inside, "unlock");
        // In a dialog under <body>, as the pop-up is.
        const dlg = document.createElement("dialog");
        document.body.appendChild(dlg);
        const popped = mk(dlg, refuse);
        tapTwice(popped, "unlock");
        // Taken off the page while its command is in flight.
        let answer;
        const gone = mk(document.body, () => new Promise((_, no) => { answer = no; }));
        tapTwice(gone, "unlock");
        gone.remove();
        answer({ message: "%s" });
        setTimeout(() => done(got), 400);
    })""" % (_BUSY, _BUSY)
    got = _evaluate(script, timeout=8000)
    assert got == [_busy_said("Unlock")] * 3, got


def test_a_car_that_stays_busy_says_so_in_the_card_s_language():
    """The gateway's own words for it are in English and name no button. After the
    second try has failed as well, each command is named by its button, a cover
    with which way it was to go. What else the car says comes as it is."""
    script = """([actions, language, message]) => Promise.all(actions.map((action) => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 0.05, language });
        const hass = window.mkHass({ frunk: "unknown", covers: { windows: "open", sunroof: "open", sunshade: "open" } });
        let calls = 0;
        const said = [];
        hass.callService = () => { calls += 1; return Promise.reject({ message }); };
        el.hass = hass;
        el.addEventListener("hass-notification", (e) => said.push([e.detail.message, e.detail.duration]));
        addEventListener("unhandledrejection", (e) => e.preventDefault());
        el._onAction(action);
        setTimeout(() => { el.remove(); done([action, calls, said]); }, 700);
    })))"""
    labels = {"lock": "Lock", "windows_close": "Close Windows", "sunroof_close": "Close Sunroof", "find": "Find",
              "rapidheat": "Rapid heat", "refresh": "Sync", "defrost": "Defrost"}
    for action, calls, said in _evaluate(script, arg=[list(labels), "en", _BUSY]):
        assert calls == 2 and said == [[_busy_said(labels[action]), 10000]], (action, calls, said)
    hebrew = _evaluate(script, arg=[["lock"], "he", _BUSY])[0][2]
    assert len(hebrew) == 1 and "busy" not in hebrew[0][0] and re.search("[\u05d0-\u05ea]", hebrew[0][0]), hebrew
    # An 8070 in some other error's text, here the end of a VIN, is no busy car.
    for words in ("RDL: feature not available", "RDL failure: no route to L6T00000000008070"):
        other = _evaluate(script, arg=[["lock"], "he", f"Geely {words}"])[0]
        assert other[1:] == [1, [[f"Geely: {words}", 10000]]], other


def test_the_integration_s_key_is_enough_to_know_a_busy_car():
    """Whatever words the gateway chooses: the error has the code's key."""
    got = _evaluate("""() => {
        const el = document.createElement("geely-card");
        return [{ code: "home_assistant_error", message: "Geely RDL: later", translation_key: "car_busy" },
                { code: "home_assistant_error", message: "Geely RDL: later" }, { code: 8070 }, undefined]
            .map((err) => el._isBusyError(err));
    }""")
    assert got == [True, False, True, False], got


def test_a_double_tap_does_not_confirm_what_it_armed():
    """The first tap draws "sure?" on the button, and a double tap - or a
    click that bounces - put its second half there before anyone could read
    it: Unlock went out on what was one gesture. A tap inside the least gap
    is ignored and leaves the button armed; one after it unlocks.

    The gap is measured between the taps, not between the handlers: on a
    slow tablet the second half waits behind the render the first one
    caused. Here two clicks made together are handled 700 ms apart, with a
    long task between them, and still do not confirm."""
    script = """() => new Promise((done) => {
        const mk = () => {
            const el = document.createElement("geely-card");
            document.body.appendChild(el);
            el.setConfig({});
            el.hass = window.mkHass({});
            return el;
        };
        const sent = (el) => el._hass.serviceCalls.map((c) => `${c[0]}.${c[1]} ${c[2].entity_id}`);
        const q = (el) => el.shadowRoot.querySelector('[data-act="unlock"]');
        const out = {};
        const el = mk();
        q(el).click(); q(el).click();
        out.double = [sent(el).length, q(el).classList.contains("armed")];
        const slow = mk();
        const first = new MouseEvent("click"), second = new MouseEvent("click");
        q(slow).dispatchEvent(first);
        const until = performance.now() + 700;
        while (performance.now() < until) { /* a long task: a slow tablet's render */ }
        q(slow).dispatchEvent(second);
        out.queued = [sent(slow).length, q(slow).classList.contains("armed")];
        // A throw inside a timer would leave this promise pending for good.
        setTimeout(() => {
            try {
                q(el).click();
                out.later = [sent(el), q(el).classList.contains("armed")];
                q(slow).click();
                out.slowLater = sent(slow);
            } catch (e) { out.error = String(e); }
            done(out);
        }, 650);
    })"""
    got = _evaluate(script, timeout=8000)
    assert got["double"] == [0, True], got
    assert got["queued"] == [0, True], got
    assert got["later"] == [["lock.unlock lock.car_doors"], False], got
    assert got["slowLater"] == ["lock.unlock lock.car_doors"], got


def _with_page(act, *, touch=False):
    """Load the card like _evaluate, then hand the page to `act`, for the
    cases that need real input: a key held down repeats, and only real key
    events press a focused button. `touch` gives the page a touch screen."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        skip("playwright not installed")
    pw = sync_playwright().start()
    try:
        browser = pw.chromium.launch(headless=True)
    except Exception as e:                       # no browser build present
        pw.stop()
        skip(f"chromium unavailable: {str(e)[:60]}")
    try:
        page = (browser.new_context(has_touch=True).new_page() if touch
                else browser.new_page())
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        _load(page, False)
        page.wait_for_function(
            "() => window.mkHass && !!customElements.get('geely-card')", timeout=4000)
        value = act(page)
        assert not errors, f"the card threw: {errors}"
        return value
    finally:
        browser.close()
        pw.stop()


def test_a_held_enter_neither_confirms_nor_loses_the_button():
    """Enter on a focused button presses it, and a held Enter repeats. On the
    full card the arming render dropped the focus, so a keyboard user had to
    find Unlock again to confirm; in the compact card's windows menu the
    focus stayed, and a held Enter opened the windows. Now the focus comes
    back to the re-drawn button, a repeat presses nothing, and a fresh press
    confirms."""
    def act(page):
        out = {}
        page.evaluate("""() => {
            const el = document.createElement("geely-card");
            document.body.appendChild(el);
            el.setConfig({});
            el.hass = window.mkHass({});
            window.full = el;
            el.shadowRoot.querySelector('[data-act="unlock"]').focus();
        }""")
        page.keyboard.down("Enter")                 # arms
        page.wait_for_timeout(700)
        page.keyboard.down("Enter")                 # still held: a repeat
        out["full_held"] = page.evaluate("""() => [window.full._hass.serviceCalls.length,
            (window.full.shadowRoot.activeElement || {}).dataset
              ? window.full.shadowRoot.activeElement.dataset.act : null]""")
        page.keyboard.up("Enter")
        page.keyboard.press("Enter")                # a fresh press
        out["full_fresh"] = page.evaluate(
            "() => window.full._hass.serviceCalls.map((c) => c[1])")
        page.evaluate("""() => {
            const el = document.createElement("geely-card-compact");
            document.body.appendChild(el);
            el.setConfig({});
            el.hass = window.mkHass({ covers: { windows: "open", windowsPos: 8 } });
            window.compact = el;
            el.shadowRoot.querySelector('[data-act="windows_menu"]').click();
            [...document.querySelectorAll("dialog[open] .win-menu button")]
              .find((b) => b.textContent.trim() === "Open").focus();
        }""")
        page.keyboard.down("Enter")                 # arms
        page.wait_for_timeout(700)
        page.keyboard.down("Enter")                 # still held: a repeat
        out["menu_held"] = page.evaluate("() => window.compact._hass.serviceCalls.length")
        page.keyboard.up("Enter")
        page.keyboard.press("Enter")                # a fresh press
        out["menu_fresh"] = page.evaluate(
            "() => window.compact._hass.serviceCalls.map((c) => c[1])")
        return out
    got = _with_page(act)
    assert got["full_held"] == [0, "unlock"], got
    assert got["full_fresh"] == ["unlock"], got
    assert got["menu_held"] == 0, got
    assert got["menu_fresh"] == ["open_cover"], got


# ---------------------------------- a time typed into the schedule's fields

# A card with Scheduled Charging on, its start at 09:00 and its end at 07:00,
# its start field focused, and a button off the card to click away to. The
# fake answers time.set_value as Home Assistant does with this integration:
# the call returns once the new time is written (time.py writes it at once,
# ahead of the car), and the card is handed that state and drawn again.
# `refuse` fails every call instead, as a refusal from the car does, and
# `delay` is how long either takes. `draws` counts each card's drawings
# after its first. The browser draws the field with its own
# clock, 12- or 24-hour, whatever the page's language, and a 12-hour field
# keeps the half of the day it had: the times typed below are all before
# noon, so they read the same on either.
_TIMES_SCRIPT = """(a) => {
    const el = document.createElement(a.tag);
    document.body.appendChild(el);
    if (!document.getElementById("away")) {
        const away = document.createElement("button");
        away.id = "away";
        away.textContent = "away";
        document.body.prepend(away);
    }
    el.setConfig(a.cfg || {});
    let h = window.mkHass({});
    const put = (id, state) => { h.states[id] = { entity_id: id, state, attributes: {} }; };
    put("switch.car_scheduled_charging", "on");
    put("time.car_scheduled_charging_start", "09:00:00");
    put("time.car_scheduled_charging_end", "07:00:00");
    // A case's own entities, and states for the ones there: id -> [state,
    // attributes added].
    Object.entries(a.extra || {}).forEach(([id, [state, attrs]]) => {
        h.states[id] = { entity_id: id, state,
                         attributes: { ...((h.states[id] || {}).attributes || {}), ...attrs } };
    });
    const calls = [];
    const give = (id, state) => {
        h = { ...h, states: { ...h.states, [id]: { ...h.states[id], state } } };
        el.hass = h;
    };
    // Attributes changed elsewhere, as the climate's target and preset.
    window.giveAttrs = (id, attrs) => {
        const st = h.states[id];
        h = { ...h, states: { ...h.states,
                              [id]: { ...st, attributes: { ...st.attributes, ...attrs } } } };
        el.hass = h;
    };
    // `busyOnce`: the first call refused as the car does while it is busy.
    let busy = !!a.busyOnce;
    h.callService = (domain, service, data) => {
        const what = `${domain}.${service} ${data.entity_id}`;
        calls.push(data.time ? `${what} ${data.time}`
                   : data.temperature != null ? `${what} ${data.temperature}` : what);
        return new Promise((done, fail) => setTimeout(() => {
            if (busy) {
                busy = false;
                return fail({ message: "The last request has not yet been executed" });
            }
            if (a.refuse) return fail({ message: "refused" });
            if (data.time) give(data.entity_id, data.time);
            done();
        }, a.delay || 20));
    };
    el.hass = h;
    el.draws = 0;
    const draw = el._safeRender.bind(el);
    el._safeRender = () => { el.draws += 1; return draw(); };
    // A new formatter from the frontend, which prints every state otherwise.
    window.reformat = () => {
        h = { ...h, formatEntityState: (st) => `${st.state} !` };
        el.hass = h;
    };
    // An update with nothing new for the card.
    window.nudge = () => {
        h = { ...h };
        el.hass = h;
    };
    window.card = el;
    window.calls = calls;
    window.give = give;
    // What the card tells the owner (_toast): with no Home Assistant root,
    // the card dispatches it itself.
    window.toasts = [];
    el.addEventListener("hass-notification", (ev) => window.toasts.push(ev.detail.message));
    window.field = (which) => el.shadowRoot.querySelector(
        `input[data-time="scheduled_charging_${which}"]`);
    // The compact card has no time fields.
    if (window.field("start")) window.field("start").focus();
}"""


def _press_start(page):
    """The mouse pressed on the start field near its left edge, clear of a
    picker's icon, and held there."""
    x, y = page.evaluate("""() => {
        const r = window.field("start").getBoundingClientRect();
        return [r.x + 6, r.y + r.height / 2];
    }""")
    page.mouse.move(x, y)
    page.mouse.down()


def _press_act(page, act, button="left"):
    """The mouse pressed in the middle of the card's button `act`, the
    button brought into view first, and held there."""
    x, y = page.evaluate("""(act) => {
        const b = window.card.shadowRoot.querySelector(`[data-act="${act}"]`);
        b.scrollIntoView({ block: "center" });
        const r = b.getBoundingClientRect();
        return [r.x + r.width / 2, r.y + r.height / 2];
    }""", act)
    page.mouse.move(x, y)
    page.mouse.down(button=button)


def _press_lock(page):
    """The mouse pressed in the middle of the card's Lock button, and held
    there."""
    _press_act(page, "lock")


def _click_act(page, act):
    """A real press in the middle of the card's button `act`, held 150 ms."""
    _press_act(page, act)
    page.wait_for_timeout(150)
    page.mouse.up()


def _press_menu(page, which):
    """The mouse pressed in the middle of the compact card's windows menu's
    button `which` (0 Open, 1 Close), and held there."""
    x, y = page.evaluate("""(i) => {
        const b = document.querySelectorAll("dialog[open] .win-menu button")[Number(i)];
        const r = b.getBoundingClientRect();
        return [r.x + r.width / 2, r.y + r.height / 2];
    }""", which)
    page.mouse.move(x, y)
    page.mouse.down()


def _click_menu(page, which):
    """A real press on the windows menu's button `which`, held 150 ms."""
    _press_menu(page, which)
    page.wait_for_timeout(150)
    page.mouse.up()


def _press_at_the_edge(page, act):
    """The page scrolled until only the top 12 px of the card's button
    `act` show, at the bottom of the window, and the mouse pressed on that
    sliver and held. Where the page then stood is `window.edgeY`."""
    x, y = page.evaluate("""(act) => {
        const b = window.card.shadowRoot.querySelector(`[data-act="${act}"]`);
        window.scrollBy(0, b.getBoundingClientRect().top - (window.innerHeight - 12));
        window.edgeY = window.scrollY;
        const r = b.getBoundingClientRect();
        return [r.x + r.width / 2, window.innerHeight - 5];
    }""", act)
    page.mouse.move(x, y)
    page.mouse.down()


def _hold_space(page):
    """Space, down already, held 3.5 s more: the key repeats, a keydown
    with `repeat` set each 100 ms (Playwright's down on a key that is
    down)."""
    for _ in range(35):
        page.wait_for_timeout(100)
        page.keyboard.down(" ")


def _hold_space_until_greyed(page):
    """The same on the windows menu, until its buttons are greyed, 6 s at
    most: let go later, the hold over, the key would press Close. Leaves
    `window.greyed`: whether the menu was greyed as the hold began, and
    how many milliseconds into it the menu was greyed (null: never)."""
    greyed = ("() => { const b = document.querySelector("
              "'dialog[open] .win-menu button'); return !b || b.disabled; }")
    start = page.evaluate("() => performance.now()")
    at_start, after = page.evaluate(greyed), None
    for _ in range(60):
        page.wait_for_timeout(100)
        page.keyboard.down(" ")
        if page.evaluate(greyed):
            after = page.evaluate("() => performance.now()") - start
            break
    page.evaluate("(v) => { window.greyed = v; }", [at_start, after])


# Steps with an argument, `verb:arg`: the mouse pressed on a button and
# held, or pressed and let go; the right-hand button pressed on one; a
# state for an entity, `id=state`; its attributes, `id=json`; a pause of
# so many milliseconds.
_ARG_STEPS = {
    "down": _press_act,
    "click": _click_act,
    "rdown": lambda page, act: _press_act(page, act, "right"),
    # A click with no pointer, as a script's: the focus stays where it was.
    "tap": lambda page, act: page.evaluate(
        "(act) => window.card.shadowRoot.querySelector(`[data-act=\"${act}\"]`).click()", act),
    # The button focused from the page, for a key.
    "focus": lambda page, act: page.evaluate(
        "(act) => window.card.shadowRoot.querySelector(`[data-act=\"${act}\"]`).focus()", act),
    # A pointer going down on the button that no end follows: no pointerup,
    # click or pointercancel comes.
    "synthdown": lambda page, act: page.evaluate(
        "(act) => window.card.shadowRoot.querySelector(`[data-act=\"${act}\"]`).dispatchEvent("
        "new PointerEvent('pointerdown', { bubbles: true, composed: true }))", act),
    "give": lambda page, arg: page.evaluate(
        "([id, state]) => window.give(id, state)", arg.split("=", 1)),
    "attrs": lambda page, arg: page.evaluate(
        "([id, attrs]) => window.giveAttrs(id, JSON.parse(attrs))", arg.split("=", 1)),
    "ms": lambda page, arg: page.wait_for_timeout(int(arg)),
    # The same on the compact card's windows menu: 0 Open, 1 Close.
    "menu": _press_menu,
    "menuclick": _click_menu,
    "menufocus": lambda page, which: page.evaluate(
        "(i) => document.querySelectorAll('dialog[open] .win-menu button')[Number(i)].focus()",
        which),
    "edgedown": _press_at_the_edge,
    # A press on the button begun inside the next click, once its own
    # handler has run: before the end of the press that click ends.
    "handover": lambda page, act: page.evaluate("""(act) => window.addEventListener(
        "click", () => window.card.shadowRoot.querySelector(`[data-act="${act}"]`).dispatchEvent(
            new PointerEvent("pointerdown", { bubbles: true, composed: true })), { once: true })""",
        act),
}


def _click_lock(page):
    """A real press in the middle of the card's Lock button, held 150 ms
    as a finger or a mouse button is."""
    _press_lock(page)
    page.wait_for_timeout(150)
    page.mouse.up()


# What a step other than a key does.
_TIME_STEPS = {
    # The owner clicks off the card.
    "away": lambda page: page.click("#away"),
    "focus": lambda page: page.evaluate("() => window.field('start').focus()"),
    # The owner moves on to the end field: focused from the page, since
    # where a click lands inside a time field depends on the field's clock.
    "focusend": lambda page: page.evaluate("() => window.field('end').focus()"),
    # A battery level the card has not drawn, as from a poll: it draws,
    # unless a time is being typed.
    "redraw": lambda page: page.evaluate("() => window.give('sensor.car_battery', '62')"),
    "reformat": lambda page: page.evaluate("() => window.reformat()"),
    "nudge": lambda page: page.evaluate("() => window.nudge()"),
    # The card's settings given again, as the dashboard does: it draws.
    "settings": lambda page: page.evaluate(
        "() => window.card.setConfig({ ...window.card._config })"),
    # A press on the card that leaves the time field.
    "lock": _click_lock,
    # The same press in two halves, so that something can come between.
    "lockdown": _press_lock,
    "lockup": lambda page: page.mouse.up(),
    "rup": lambda page: page.mouse.up(button="right"),
    # Lock focused from the page, and Space held down on it, and let go.
    "lockfocus": lambda page: page.evaluate(
        "() => window.card.shadowRoot.querySelector('[data-act=\"lock\"]').focus()"),
    "spacedown": lambda page: page.keyboard.down(" "),
    "spaceheld": _hold_space,
    "spaceheldgrey": _hold_space_until_greyed,
    "spaceup": lambda page: page.keyboard.up(" "),
    # The browser taking the press over, as for a scroll: no click comes.
    "cancel": lambda page: page.evaluate(
        "() => window.dispatchEvent(new PointerEvent('pointercancel'))"),
    # One press ends and another begins on Lock in the same task, as a
    # second finger can: the end's drawing, a task later, finds the new
    # press under way.
    "repress": lambda page: page.evaluate("""() => {
        window.dispatchEvent(new PointerEvent("pointercancel"));
        window.card.shadowRoot.querySelector('[data-act="lock"]').dispatchEvent(
            new PointerEvent("pointerdown", { bubbles: true, composed: true }));
    }"""),
    # The window's capture listeners for the ends of a press, counted from
    # here on: those added and not taken away again.
    "track": lambda page: page.evaluate("""() => {
        const ends = ["click", "pointercancel", "keyup", "pointerup"];
        const live = new Set();
        const add = window.addEventListener, drop = window.removeEventListener;
        window.addEventListener = function (type, fn, opts) {
            if (opts === true && ends.includes(type)) live.add(fn);
            return add.call(this, type, fn, opts);
        };
        window.removeEventListener = function (type, fn, opts) {
            if (opts === true && ends.includes(type)) live.delete(fn);
            return drop.call(this, type, fn, opts);
        };
        window.listening = live;
        window.counts = [];
    }"""),
    # Those listeners, counted at this step.
    "count": lambda page: page.evaluate("() => window.counts.push(window.listening.size)"),
    # The press began 2.8 s ago, as far as the card knows (PRESS_MS is
    # 3 s), and a battery level it has not drawn, in one go.
    "pressold": lambda page: page.evaluate("""() => {
        window.card._pressAt = performance.now() - 2800;
        window.give('sensor.car_battery', '62');
    }"""),
    # The minute tick of a card that shows a countdown.
    "tick": lambda page: page.evaluate("() => window.card._tick()"),
    # The start, or the end, set to another time elsewhere: an
    # automation, another dashboard.
    "elsewhere": lambda page: page.evaluate(
        "() => window.give('time.car_scheduled_charging_start', '10:00:00')"),
    "elsewhereend": lambda page: page.evaluate(
        "() => window.give('time.car_scheduled_charging_end', '08:00:00')"),
    # The car starts moving.
    "drive": lambda page: page.evaluate("() => window.give('sensor.car_speed', '40')"),
    # The last key 28 s ago, as far as the card knows (TYPING_MS is 30 s),
    # and a battery level it has not drawn, in one go; "wait" then goes
    # past the 30 s.
    "late": lambda page: page.evaluate("""() => {
        window.card._lastKeyAt = performance.now() - 28000;
        window.give('sensor.car_battery', '62');
    }"""),
    "wait": lambda page: page.wait_for_timeout(2600),
    # Unlock tapped once: armed, and the arm runs out 3 s later.
    "arm": lambda page: page.evaluate(
        "() => window.card.shadowRoot.querySelector('[data-act=\"unlock\"]').click()"),
    "armout": lambda page: page.wait_for_timeout(3200),
    # The hold a command starts (_send), without greying the field.
    "hold": lambda page: page.evaluate(
        "() => { window.card._holdUntil = Date.now() + 60000; }"),
    # The field greyed (_applyGate), as for a busy retry, with nothing held.
    "grey": lambda page: page.evaluate("""() => {
        window.card._visualHoldUntil = Date.now() + 60000;
        window.card._applyGate();
    }"""),
    # A blur that leaves the focus on the field: the window losing it.
    "winblur": lambda page: page.evaluate(
        "() => window.field('start').dispatchEvent(new FocusEvent('blur'))"),
    # A picker's choice: the time set, with no key pressed in the field.
    "pick": lambda page: page.evaluate("""() => {
        const f = window.field("start");
        f.value = "06:45";
        f.dispatchEvent(new Event("input", { bubbles: true }));
        f.dispatchEvent(new Event("change", { bubbles: true }));
    }"""),
    "pause": lambda page: page.wait_for_timeout(600),
    # The mouse pressed on the field, and let go.
    "down": _press_start,
    "up": lambda page: page.mouse.up(),
    # Two other browsers' ways of typing, as events (the gate runs
    # Chromium). Playwright's WebKit's: a key in the field, then the value
    # moved with an `input` and no `change`.
    "fakekey": lambda page: page.evaluate(
        "() => window.field('start').dispatchEvent("
        "new KeyboardEvent('keydown', { key: '1', bubbles: true }))"),
    "inputonly": lambda page: page.evaluate("""() => {
        const f = window.field("start");
        f.value = "11:30";
        f.dispatchEvent(new Event("input", { bubbles: true }));
    }"""),
    # Firefox's: the digit it held committed with no key just before, as the
    # card greys the field or as the mouse goes down on another part of it.
    "commit": lambda page: page.evaluate("""() => {
        const f = window.field("start");
        f.value = "11:30";
        f.dispatchEvent(new Event("input", { bubbles: true }));
        f.dispatchEvent(new Event("change", { bubbles: true }));
    }"""),
    # The card taken off the page; and taken off and put back in one go, as
    # Home Assistant's masonry view moves its cards.
    "remove": lambda page: page.evaluate("() => window.card.remove()"),
    # Room above and below the card, so that the page scrolls.
    "tall": lambda page: page.evaluate("""() => {
        const above = document.createElement("div");
        above.style.height = "700px";
        document.body.insertBefore(above, window.card);
        const below = document.createElement("div");
        below.style.height = "2500px";
        document.body.appendChild(below);
    }"""),
    # The focus outside the card, on the page's own button.
    "awayfocus": lambda page: page.evaluate("() => document.getElementById('away').focus()"),
    "back": lambda page: page.evaluate("() => document.body.appendChild(window.card)"),
    "move": lambda page: page.evaluate("""() => {
        const c = window.card, p = c.parentNode;
        p.removeChild(c);
        p.appendChild(c);
    }"""),
}


def _type_times(runs, *, tag="geely-card"):
    """Each run mounts a card (_TIMES_SCRIPT, with the run's `refuse`,
    `delay`, `cfg` and `extra`) and takes its `steps` in turn: _TIME_STEPS'
    names, _ARG_STEPS' `verb:arg`, and any other name is a key pressed on
    the keyboard. Gives, for each run, the number of calls and of drawings
    after each step, the calls, the drawings, both fields' times, whether
    the start field has the focus at the end, the card's button that has
    it, the page's element that has it, whether a windows menu is still
    up, how far the page moved since a press at its edge, when a held key
    saw the windows menu greyed, the stepper's number, and the class of
    each button the run's `look` names, at the end."""
    def act(page):
        out = []
        for run in runs:
            page.evaluate(_TIMES_SCRIPT, {"tag": tag, **run, "steps": None})
            trail, drawn = [], []
            for step in run["steps"]:
                if step in _TIME_STEPS:
                    _TIME_STEPS[step](page)
                elif ":" in step:
                    verb, arg = step.split(":", 1)
                    _ARG_STEPS[verb](page, arg)
                else:
                    page.keyboard.press(step)
                calls, draws = page.evaluate("() => [window.calls.length, window.card.draws]")
                trail.append(calls)
                drawn.append(draws)
            page.wait_for_timeout(run["delay"] + 600 if run.get("delay") else 150)
            out.append({"trail": trail,
                        "drawn": drawn,
                        "draws": page.evaluate("() => window.card.draws"),
                        "calls": page.evaluate("() => window.calls.slice()"),
                        "start": page.evaluate("() => (window.field('start') || {}).value"),
                        "end": page.evaluate("() => (window.field('end') || {}).value"),
                        "unlock": page.evaluate(
                            "() => (window.card.shadowRoot"
                            ".querySelector('[data-act=\"unlock\"]') || {}).textContent"),
                        "looks": page.evaluate("""(acts) => acts.map((act) => {
                            const b = window.card.shadowRoot.querySelector(
                                `[data-act="${act}"]`);
                            return b ? [b.classList.contains("on"),
                                        b.textContent.replace(/\\s+/g, " ").trim()] : null;
                        })""", run.get("look", [])),
                        "toasts": page.evaluate("() => window.toasts.slice()"),
                        "tval": page.evaluate(
                            "() => (window.card.shadowRoot.querySelector('.tval') || {})"
                            ".textContent"),
                        "listening": page.evaluate(
                            "() => window.listening ? window.listening.size : null"),
                        "counts": page.evaluate(
                            "() => window.counts ? window.counts.slice() : null"),
                        "focused": page.evaluate(
                            "() => window.card.shadowRoot.activeElement"
                            " === window.field('start')"),
                        "active": page.evaluate(
                            "() => { const a = window.card.shadowRoot.activeElement;"
                            " return a && a.dataset ? a.dataset.act || null : null; }"),
                        "doc": page.evaluate(
                            "() => { const d = document.activeElement;"
                            " return d ? d.id || d.tagName : null; }"),
                        "menu": page.evaluate(
                            "() => !!document.querySelector('dialog[open] .win-menu')"),
                        "scrolled": page.evaluate(
                            "() => window.edgeY === undefined ? null"
                            " : Math.round(window.scrollY - window.edgeY)"),
                        "greyed": page.evaluate(
                            "() => window.greyed === undefined ? null : window.greyed")})
        return out
    return _with_page(act)


_START = "time.set_value time.car_scheduled_charging_start"
_END = "time.set_value time.car_scheduled_charging_end"


def test_a_typed_time_goes_to_the_car_once_when_its_field_is_left():
    """Chromium fires `change` after each key in a time field that then holds
    a whole time, and the card sent each: 15:30 typed over 23:00 went to the
    car as 01:00, and the hold after it greyed the field and lost the other
    keys (Firefox sent 15:00 the same way). Now nothing goes while a time is
    typed, and leaving the field sends it once, on the full and the top
    card."""
    for tag in ("geely-card", "geely-card-top"):
        got, = _type_times([{"steps": ["1", "1", "3", "0", "away"]}], tag=tag)
        assert got["trail"] == [0, 0, 0, 0, 1], (tag, got)
        assert got["calls"] == [f"{_START} 11:30:00"], (tag, got)
        assert got["start"] == "11:30", (tag, got)


def test_enter_or_the_arrows_send_once_and_a_field_left_as_it_was_sends_nothing():
    """Enter sends a typed time too, once, and the arrow keys, which step the
    hour and fired `change` at each step, send the time they end on once the
    field is left. A field left untouched, or with the car's own time typed
    again, or with a time no longer whole, sends nothing and shows the car's
    time."""
    enter, arrows, untouched, same, cleared = _type_times([
        {"steps": ["0", "6", "4", "5", "Enter", "away"]},
        {"steps": ["ArrowUp", "ArrowUp", "away"]},
        {"steps": ["away"]},
        {"steps": ["0", "9", "0", "0", "away"]},
        {"steps": ["Backspace", "away"]},
    ])
    assert enter["trail"] == [0, 0, 0, 0, 1, 1], enter
    assert enter["calls"] == [f"{_START} 06:45:00"], enter
    assert arrows["trail"] == [0, 0, 1], arrows
    assert arrows["calls"] == [f"{_START} 11:00:00"], arrows
    for got in (untouched, same, cleared):
        assert got["calls"] == [], got
        assert got["start"] == "09:00", got


def test_a_drawing_or_a_greyed_field_under_a_typed_time_sends_nothing():
    """A drawing puts the field back to the car's time, and the focus goes
    with the old field, so a half-typed time is given up, not sent: the
    car starting to move is drawn at once, its controls greyed (any other
    update waits, below). Chromium also blurs a field the card greys, one
    a drawing removes and one on a card taken off the page or moved, and a
    window losing the focus blurs its field: none of them is the owner
    leaving it - the owner leaving the field after a window's blur still
    sends the time. On the old card the first key had gone to the car each
    time."""
    moving, greyed, window, removed, moved = _type_times([
        {"steps": ["1", "1", "drive", "3", "0", "away"]},
        {"steps": ["1", "1", "3", "0", "grey", "away"]},
        {"steps": ["1", "1", "3", "0", "winblur", "away"]},
        {"steps": ["1", "1", "3", "0", "remove", "away"]},
        {"steps": ["1", "1", "3", "0", "move", "away"]},
    ])
    assert moving["drawn"] == [0, 0, 1, 1, 1, 1], moving
    assert moving["calls"] == [], moving
    assert moving["start"] == "09:00", moving
    assert greyed["calls"] == [], greyed
    assert window["trail"] == [0, 0, 0, 0, 0, 1], window
    assert window["calls"] == [f"{_START} 11:30:00"], window
    assert removed["calls"] == [], removed
    assert moved["calls"] == [], moved
    assert moved["start"] == "09:00", moved


def test_an_update_while_a_time_is_typed_waits_until_the_field_is_left():
    """A drawing puts the fields back to the car's times and takes the focus
    with the old field, and a time typed into the start or the end was lost
    to whatever drew the card: a poll, a new formatter, the update after a
    command's hold, a two-tap action's arm running out, and with
    `cooldown: 0` the start's new time landing while the end was typed -
    so setting the start and then the end sent the start alone. An update
    that comes while a time is typed now waits, keys that change nothing
    included (Firefox's first digit is one), and the first update after
    the field is left draws it: the leave itself draws nothing, or a press
    on the card that left the field would land on a button the drawing had
    replaced, and be lost. TYPING_MS (30 s) after the last key a timer
    draws it anyway and the typed time is given up; a drawing that comes
    first, as the card's settings given again, stops the timer, and so
    does the card leaving the page, which draws it when it comes back."""
    (held, same, no_value, reformat, tap, two_fields, late, settings, gone,
     armed) = _type_times([
        {"steps": ["1", "1", "redraw", "3", "0", "away"]},
        {"steps": ["0", "9", "redraw", "0", "0", "away", "nudge"]},
        {"steps": ["ArrowRight", "redraw", "away", "nudge"]},
        {"steps": ["0", "9", "reformat", "0", "0", "away", "nudge"]},
        {"steps": ["ArrowRight", "redraw", "lock"]},
        {"steps": ["1", "1", "3", "0", "focusend", "pause", "0", "6", "3", "0", "away"],
         "cfg": {"cooldown": 0}},
        {"steps": ["1", "1", "late", "wait", "3", "0", "away"]},
        {"steps": ["1", "1", "late", "settings", "wait", "3", "0", "away"]},
        {"steps": ["1", "1", "late", "remove", "wait", "back"]},
        {"steps": ["arm", "focus", "1", "1", "armout", "3", "0", "away"]},
    ])
    assert held["drawn"][:5] == [0, 0, 0, 0, 0], held
    assert held["calls"] == [f"{_START} 11:30:00"], held
    assert held["start"] == "11:30", held
    assert held["draws"] >= 1, held
    for got in (same, reformat):
        assert got["drawn"] == [0, 0, 0, 0, 0, 0, 1], got
        assert got["calls"] == [], got
        assert got["start"] == "09:00", got
    assert no_value["drawn"] == [0, 0, 0, 1], no_value
    assert tap["drawn"][:2] == [0, 0], tap
    assert tap["calls"] == ["lock.lock lock.car_doors"], tap
    assert two_fields["trail"] == [0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 2], two_fields
    assert two_fields["drawn"][:10] == [0] * 10, two_fields
    assert two_fields["calls"] == [f"{_START} 11:30:00", f"{_END} 06:30:00"], two_fields
    assert two_fields["start"] == "11:30", two_fields
    assert two_fields["end"] == "06:30", two_fields
    assert late["drawn"] == [0, 0, 0, 1, 1, 1, 1], late
    assert late["calls"] == [], late
    assert late["start"] == "09:00", late
    assert settings["drawn"] == [0, 0, 0, 1, 1, 1, 1, 1], settings
    assert settings["calls"] == [], settings
    assert gone["drawn"] == [0, 0, 0, 0, 0, 1], gone
    assert armed["drawn"][:7] == [1] * 7, armed
    assert armed["calls"] == [f"{_START} 11:30:00"], armed


def test_a_press_on_the_card_is_not_lost_to_a_drawing_during_it():
    """A drawing replaces every button, and one that came while a mouse
    button or Space was held down on a button lost the press: no click
    came, in Chromium and Firefox. An update that changed what the card
    shows, landing in the middle of a tap on Lock, and nothing was sent;
    and while a typed time held the card's drawing back, any update did,
    once the press had left the field. A press on the card now holds the
    drawing back until its click has been handled, then draws it. A car
    that starts moving is drawn at once, and the press goes with it (Lock
    is greyed while it moves); a press the browser takes over, the card
    taken off the page and a press held past PRESS_MS (3 s) let the
    drawing come. The minute tick's drawing and a two-tap action's arm
    running out wait the same way, and are drawn after the press, the
    tick's with nothing else to draw (`cooldown: 0`). A key other than
    Space let go in the middle of a mouse press does not end it; a press
    with no click, as the right-hand button's, ends half a second after
    the button comes up. A press that begins in the same task as another's
    end keeps the drawing back until it ends too, and a press leaves none
    of its listeners on the window, the card taken off the page in the
    middle of one included. (A press ended by an event, as a
    pointercancel, is drawn a task later: the steps wait before the mouse
    goes up, or the real mouse's click, which no event here can stop, may
    come first - and after a key other than Space as well, so that a press
    the key ended would be drawn by then.) A time typed and left by the
    press goes after it, with `cooldown: 0` (below, the time and the press
    with a cooldown). The drawing at the end of a Space press put the
    focus on the page, and a keyboard user had to find the button again:
    the button drawn again now has it, unless the press greyed it (with a
    cooldown). A key held down repeats, and the repeats do not make the
    press last longer: Space held 3.5 s on Lock, a reading in it, is
    drawn at PRESS_MS, the key's release then pressing nothing, so that a
    key stuck down cannot hold the card's drawings back for good."""
    lock = "lock.lock lock.car_doors"
    (typed, lock_first, changed, space, tick, armout, moving, cancel, bound,
     removed, again, tracked, left, other_key, right, space_kept,
     space_held) = _type_times([
        {"steps": ["ArrowRight", "redraw", "lockdown", "nudge", "lockup"]},
        {"steps": ["1", "1", "redraw", "3", "0", "lockdown", "nudge", "lockup"],
         "cfg": {"cooldown": 0}, "delay": 1500},
        {"steps": ["lockdown", "redraw", "lockup"]},
        {"steps": ["lockfocus", "spacedown", "redraw", "spaceup"]},
        {"steps": ["lockdown", "tick", "lockup"], "cfg": {"cooldown": 0}},
        {"steps": ["arm", "ms:2000", "lockdown", "ms:1600", "lockup"]},
        {"steps": ["lockdown", "drive", "lockup"]},
        {"steps": ["lockdown", "redraw", "cancel", "pause", "lockup"]},
        {"steps": ["lockdown", "pressold", "pause", "lockup"]},
        {"steps": ["lockdown", "remove", "redraw", "back", "lockup"]},
        {"steps": ["lockdown", "redraw", "repress", "pause", "cancel", "pause", "lockup"]},
        {"steps": ["track", "lockdown", "redraw", "lockup", "pause", "lockfocus", "spacedown",
                   "spaceup", "lockdown", "cancel", "lockup"], "cfg": {"cooldown": 0}},
        {"steps": ["track", "lockdown", "remove", "count", "lockup"]},
        {"steps": ["lockdown", "redraw", "Shift", "pause", "lockup"]},
        {"steps": ["rdown:lock", "redraw", "rup", "ms:700"]},
        {"steps": ["lockfocus", "spacedown", "redraw", "spaceup"], "cfg": {"cooldown": 0}},
        {"steps": ["lockfocus", "spacedown", "redraw", "spaceheld", "spaceup"]},
    ])
    assert typed["drawn"][:4] == [0, 0, 0, 0], typed
    assert typed["calls"] == [lock], typed
    assert typed["draws"] >= 1, typed
    assert lock_first["drawn"][:7] == [0] * 7, lock_first
    assert lock_first["calls"] == [lock, f"{_START} 11:30:00"], lock_first
    assert changed["drawn"][:2] == [0, 0], changed
    assert changed["calls"] == [lock], changed
    assert changed["draws"] == 1, changed
    assert space["drawn"][:3] == [0, 0, 0], space
    assert space["calls"] == [lock], space
    assert space["draws"] == 1, space
    assert tick["drawn"][:2] == [0, 0], tick
    assert tick["calls"] == [lock], tick
    assert tick["draws"] == 1, tick
    assert armout["drawn"][:4] == [1, 1, 1, 1], armout
    assert armout["calls"] == [lock], armout
    assert armout["draws"] == 2, armout
    assert "sure?" not in armout["unlock"], armout
    assert moving["drawn"][:2] == [0, 1], moving
    assert moving["calls"] == [], moving
    assert cancel["drawn"][1] == 0, cancel
    assert cancel["drawn"][3] == 1, cancel
    assert cancel["draws"] == 1, cancel
    assert cancel["calls"] == [], cancel
    assert bound["drawn"][:3] == [0, 0, 1], bound
    assert bound["calls"] == [], bound
    assert removed["drawn"][:4] == [0, 0, 1, 2], removed
    assert removed["calls"] == [], removed
    assert again["drawn"][:4] == [0, 0, 0, 0], again
    assert again["drawn"][5] == 1, again
    assert again["draws"] == 1, again
    assert again["calls"] == [], again
    assert tracked["calls"] == [lock, lock, lock], tracked
    assert tracked["listening"] == 0, tracked
    assert left["counts"] == [0], left
    assert other_key["drawn"][:4] == [0, 0, 0, 0], other_key
    assert space_held["drawn"][:3] == [0, 0, 0], space_held
    assert space_held["drawn"][3] == 1, space_held
    assert space_held["calls"] == [], space_held
    assert other_key["calls"] == [lock], other_key
    assert right["drawn"] == [0, 0, 0, 1], right
    assert right["calls"] == [], right
    assert space_kept["drawn"][:3] == [0, 0, 0], space_kept
    assert space_kept["calls"] == [lock], space_kept
    assert space_kept["draws"] == 1, space_kept
    assert space_kept["active"] == "lock", space_kept


# A press on Lock given as events: the pointer down, a battery level the
# card has not drawn, the pointer up, and 30 ms later a click on whatever
# is under the pointer then, as a touch's click is aimed.
_LATE_CLICK = """async () => {
    window.field("start").blur();
    const lock = window.card.shadowRoot.querySelector('[data-act="lock"]');
    lock.scrollIntoView({ block: "center" });
    const r = lock.getBoundingClientRect();
    const x = r.x + r.width / 2, y = r.y + r.height / 2;
    const send = (type) => lock.dispatchEvent(new PointerEvent(type, {
        bubbles: true, composed: true, clientX: x, clientY: y }));
    const before = window.card.draws;
    send("pointerdown");
    window.give("sensor.car_battery", "62");
    send("pointerup");
    await new Promise((done) => setTimeout(done, 30));
    const under = window.card.shadowRoot.elementFromPoint(x, y).closest("[data-act]");
    const drawnAtClick = window.card.draws - before;
    under.click();
    await new Promise((done) => setTimeout(done, 50));
    return { same: under === lock, drawnAtClick, draws: window.card.draws - before,
             calls: window.calls.slice() };
}"""


def test_a_touch_on_the_card_reaches_the_button_it_pressed():
    """A touch's click comes a few milliseconds after the finger lifts,
    aimed at whatever is under it then. A drawing in between put a new
    button there, and the click went to that one. The card now waits for
    the click before it draws what came during the touch, so the click
    reaches the button that was pressed. (Chromium's touch, through its
    DevTools protocol; the gate runs Chromium. Whether its click comes
    before a drawing a task after the finger lifts varies from run to
    run, so the same press is also given as events, its click 30 ms
    after the pointer goes up.)"""
    def act(page):
        page.evaluate(_TIMES_SCRIPT, {"tag": "geely-card", "steps": None})
        page.evaluate("""() => {
            window.field("start").blur();
            window.pressed = window.card.shadowRoot.querySelector('[data-act="lock"]');
            window.reached = [];
            window.card.shadowRoot.addEventListener("click", (ev) => {
                const b = ev.composedPath().find((n) => n.dataset && n.dataset.act);
                window.reached.push(b === window.pressed);
            }, true);
        }""")
        x, y = page.evaluate("""() => {
            const r = window.pressed.getBoundingClientRect();
            return [r.x + r.width / 2, r.y + r.height / 2];
        }""")
        cdp = page.context.new_cdp_session(page)
        cdp.send("Input.dispatchTouchEvent",
                 {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
        page.evaluate("() => window.give('sensor.car_battery', '62')")
        drawn = page.evaluate("() => window.card.draws")
        page.wait_for_timeout(100)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_timeout(400)
        out = {"drawn": drawn,
               "draws": page.evaluate("() => window.card.draws"),
               "reached": page.evaluate("() => window.reached"),
               "calls": page.evaluate("() => window.calls.slice()")}
        page.evaluate(_TIMES_SCRIPT, {"tag": "geely-card", "steps": None})
        out["late"] = page.evaluate(_LATE_CLICK)
        return out
    got = _with_page(act, touch=True)
    assert got["drawn"] == 0, got
    assert got["reached"] == [True], got
    assert got["calls"] == ["lock.lock lock.car_doors"], got
    assert got["draws"] == 1, got
    late = got["late"]
    assert late["same"] is True, late
    assert late["drawnAtClick"] == 0, late
    assert late["draws"] == 1, late
    assert late["calls"] == ["lock.lock lock.car_doors"], late


_CLIMATE = "climate.car_climate"
_VENT = "switch.car_window_ventilation"
_CHARGING = "switch.car_charging"
_SEAT = "select.car_seat_heat_driver"
_LEVELS = ["Off", "Low", "Medium", "High"]


def test_a_control_that_follows_the_car_acts_on_what_it_showed():
    """While a drawing is held back - a time typed, a press under way - the
    card goes on showing the state it was drawn with, and a control whose
    command follows the car's state acted on the state as it was by then:
    Climate shown off and pressed after the climate came on elsewhere sent
    turn_off; Vent shown open and pressed after it was closed elsewhere
    sent the toggle that opened it; Rapid cool shown running and pressed
    after it ended started it again, which cracks the windows; a seat
    stepped from a level it did not show; a Start charging pressed as
    charging started stopped it; the stepper jumped from a target set
    elsewhere. Such a press now sends nothing, and the card is drawn
    showing the car as it is: at the end of the press, or at once for a
    key on a button - unless a time is still being typed, which the
    drawing would give up. With nothing held back the press goes as
    before. The button drawn again keeps the focus a key gave it, Space's
    at the end of its press as Enter's at once."""
    (typed, pressed, vent, rapid, seat, temp, confirmed, drawn, keyed,
     kept, spaced) = _type_times([
        {"steps": ["ArrowRight", f"give:{_CLIMATE}=heat_cool", "click:climate"],
         "look": ["climate"]},
        {"steps": ["away", "down:climate", f"give:{_CLIMATE}=heat_cool", "up"],
         "look": ["climate"]},
        {"steps": ["ArrowRight", f"give:{_VENT}=off", "click:vent"],
         "extra": {_VENT: ["on", {}]}, "look": ["vent"]},
        {"steps": ["ArrowRight", f'attrs:{_CLIMATE}={{"preset_mode": "none"}}',
                   "click:rapidcool"],
         "extra": {_CLIMATE: ["cool", {"preset_mode": "Rapid Cooling"}]}, "look": ["rapidcool"]},
        {"steps": ["ArrowRight", f"give:{_SEAT}=High", "click:seat_heat_driver"],
         "extra": {_SEAT: ["Low", {"options": _LEVELS}]}, "look": ["seat_heat_driver"]},
        {"steps": ["ArrowRight", f'attrs:{_CLIMATE}={{"temperature": 24}}', "click:tempup",
                   "ms:1500"]},
        # The number dialled in, sent and confirmed while a time is typed
        # (a click with no pointer leaves the focus in the field): the next
        # step goes from it.
        {"steps": ["ArrowRight", "tap:tempup", "ms:1300",
                   f'attrs:{_CLIMATE}={{"temperature": 22.5}}', "tap:tempup", "ms:1300"],
         "cfg": {"cooldown": 0}},
        {"steps": ["away", f"give:{_CLIMATE}=heat_cool", "click:climate"],
         "look": ["climate"]},
        {"steps": ["ArrowRight", f"give:{_CLIMATE}=heat_cool", "focus:climate", "Enter"],
         "look": ["climate"]},
        # A click with no pointer leaves the focus in the field, and the
        # typing goes on: the drawing still waits, and the time typed
        # around the click goes when the field is left.
        {"steps": ["1", "1", f"give:{_CLIMATE}=heat_cool", "tap:climate", "3", "0", "away"],
         "look": ["climate"]},
        {"steps": ["away", "focus:climate", "spacedown", f"give:{_CLIMATE}=heat_cool", "spaceup"],
         "look": ["climate"]},
    ])
    for got in (typed, pressed, vent, rapid, seat, temp, keyed, spaced):
        assert got["calls"] == [], got
    assert kept["drawn"][:6] == [0] * 6, kept
    assert kept["calls"] == [f"{_START} 11:30:00"], kept
    assert keyed["drawn"] == [0, 0, 0, 1], keyed
    assert keyed["looks"] == [[True, "Climate"]], keyed
    assert keyed["active"] == "climate", keyed
    assert spaced["drawn"][:4] == [0, 0, 0, 0], spaced
    assert spaced["draws"] == 1, spaced
    assert spaced["looks"] == [[True, "Climate"]], spaced
    assert spaced["active"] == "climate", spaced
    assert typed["looks"] == [[True, "Climate"]], typed
    assert pressed["looks"] == [[True, "Climate"]], pressed
    assert vent["looks"] == [[False, "Vent"]], vent
    assert rapid["looks"] == [[False, "Rapid cool"]], rapid
    assert seat["looks"] == [[True, "Driver High"]], seat
    assert temp["tval"] == "24\u00b0", temp
    temperature = "climate.set_temperature climate.car_climate"
    assert confirmed["calls"] == [f"{temperature} 22.5", f"{temperature} 23"], confirmed
    assert drawn["calls"] == ["climate.turn_off climate.car_climate"], drawn
    starting, = _type_times([
        {"steps": ["down:charging_sw", f"give:{_CHARGING}=on", "up"],
         "cfg": {"buttons": ["charging", "lock"]}, "extra": {_CHARGING: ["off", {}]},
         "look": ["charging_sw"]},
    ], tag="geely-card-compact")
    assert starting["calls"] == [], starting
    assert starting["looks"] == [[True, "Stop charging"]], starting


def test_a_press_that_leaves_a_typed_time_goes_first():
    """A press on a button of the card that left a typed time's field was
    lost: leaving the field sent the time, the hold after it greyed every
    control, the pressed button with them, and the press made no click -
    a Lock, silently, after which the controls looked as after a Lock that
    went. Whatever begins a hold in the middle of a press did the same: a
    temperature settling, a busy command's second try coming due, the
    answer to a slow command. Now the press goes first and what came in
    its middle waits for it: the time then meets the press's hold and the
    field shows the car's time again, a temperature goes back to the
    car's number - or, the press a step of the stepper, the newer number
    goes once it settles - a second try is given up and said, and an
    answer starts no hold over the press's own. A press that never ends
    holds nothing back past PRESS_MS (3 s) - counted again from a second
    pointer going down in the middle of it. What waited for a press goes
    once: the end of a later press sends it no more - unless that press
    began before the end of the first had run, inside its click: then
    the later press takes it over, and it goes once, at that press's
    end, or at PRESS_MS."""
    lock = "lock.lock lock.car_doors"
    find = "button.press button.car_find_car"
    temperature = "climate.set_temperature climate.car_climate"
    (typed, read, charging, settled, answered, retried, stepped,
     endless, renewed, regated, twice, taken, taken_cancelled) = _type_times([
        {"steps": ["1", "1", "3", "0", "click:lock"]},
        {"steps": ["1", "1", "redraw", "3", "0", "click:lock"]},
        {"steps": ["1", "1", "3", "0", "click:charging_sw"], "extra": {_CHARGING: ["off", {}]}},
        {"steps": ["away", "click:tempup", "ms:500", "down:lock", "ms:900", "up", "ms:300"]},
        {"steps": ["away", "click:find", "ms:1100", "down:lock", "ms:600", "up"],
         "cfg": {"cooldown": 1}, "delay": 1500},
        {"steps": ["away", "click:find", "ms:1300", "down:lock", "ms:1100", "up"],
         "cfg": {"cooldown": 1}, "busyOnce": True},
        {"steps": ["away", "click:tempup", "ms:500", "down:tempup", "ms:900", "up", "ms:1500"]},
        {"steps": ["away", "click:tempup", "ms:200", "synthdown:lock", "ms:3500"]},
        {"steps": ["away", "click:tempup", "ms:200", "synthdown:lock", "ms:1800",
                   "synthdown:lock", "ms:1800"]},
        # The same with a slow answer's hold: it waits for the second
        # pointer too, so Lock, pressed past the first PRESS_MS but inside
        # the second, is not greyed under the mouse.
        {"steps": ["away", "click:find", "ms:1100", "synthdown:lock", "ms:1500",
                   "synthdown:lock", "ms:1800", "down:lock", "up"],
         "cfg": {"cooldown": 1}, "delay": 1500},
        # A pause between the two presses, as a hand makes: a press that
        # begins before the end of the last has run what waited for it
        # takes it over (Lock, Find, 11:30), and with the page busy that
        # could happen here.
        {"steps": ["1", "1", "3", "0", "click:lock", "pause", "click:find"],
         "cfg": {"cooldown": 0}},
        {"steps": ["1", "1", "3", "0", "handover:find", "click:lock", "pause", "click:find",
                   "pause"], "cfg": {"cooldown": 0}},
        {"steps": ["1", "1", "3", "0", "handover:find", "click:lock", "pause", "cancel",
                   "pause"], "cfg": {"cooldown": 0}},
    ])
    assert typed["calls"] == [lock], typed
    assert typed["start"] == "09:00", typed
    assert read["calls"] == [lock], read
    assert read["start"] == "09:00", read
    assert charging["calls"] == ["switch.toggle switch.car_charging"], charging
    assert charging["start"] == "09:00", charging
    assert settled["calls"] == [lock], settled
    assert settled["tval"] == "22\u00b0", settled
    assert answered["calls"] == [find, lock], answered
    assert retried["calls"] == [find, lock], retried
    assert retried["toasts"] == ["Geely: Find was not retried: another command was sent"], retried
    assert stepped["calls"] == [f"{temperature} 23"], stepped
    assert stepped["tval"] == "23\u00b0", stepped
    assert endless["calls"] == [f"{temperature} 22.5"], endless
    assert renewed["calls"] == [], renewed
    assert regated["calls"] == [find, lock], regated
    assert twice["calls"] == [lock, f"{_START} 11:30:00", find], twice
    assert taken["trail"][4:7] == [0, 1, 1], taken
    assert taken["calls"] == [lock, find, f"{_START} 11:30:00"], taken
    assert taken_cancelled["trail"][4:7] == [0, 1, 1], taken_cancelled
    assert taken_cancelled["calls"] == [lock, f"{_START} 11:30:00"], taken_cancelled


def test_a_press_on_the_windows_menu_is_not_lost_to_a_slow_answer():
    """The compact card's windows menu is a dialog outside the card, and a
    press on it was not followed as one on the card is: the answer to a
    slow Sync, landing while Close was held down - by the mouse or by
    Space - started its hold and greyed Close under it, and the press was
    lost without a word, the menu left up with both its buttons greyed.
    Open's confirming tap the same. Now the press goes first, as on the
    card, and the answer starts no hold over the press's own. A key held
    on the menu repeats, and the repeats do not make the press last
    longer, as on the card: Space held on Close past PRESS_MS lets the
    answer's hold in at PRESS_MS, Close greyed under the key - timed, so
    that it is the press's end and not the answer's - and a key stuck
    down cannot hold the card back for good. (Each in a
    browser of its own: a menu left up keeps the rest of the page from
    the mouse.)"""
    sync = "button.press button.car_refresh_data"
    menu = {"cfg": {"buttons": ["refresh", "lock"], "cooldown": 2},
            "extra": {"cover.car_all_windows": ["open", {"current_position": 30}]}}
    opened = ["click:refresh", "ms:2300", "click:windows_menu", "ms:100"]
    got = {}
    for name, delay, steps in (
            ("mouse", 3200, ["menu:1", "ms:1400", "up"]),
            ("space", 3200, ["menufocus:1", "spacedown", "ms:1400", "spaceup"]),
            ("confirmed", 3800, ["menuclick:0", "ms:550", "menu:0", "ms:1400", "up"])):
        got[name], = _type_times([{**menu, "delay": delay, "steps": opened + steps}],
                                 tag="geely-card-compact")
    held, = _type_times([{**menu, "delay": 3800,
                          "steps": opened + ["menufocus:1", "spacedown", "spaceheldgrey",
                                             "spaceup"]}],
                        tag="geely-card-compact")
    close = [sync, "cover.close_cover cover.car_all_windows"]
    assert got["mouse"]["calls"] == close, got["mouse"]
    assert got["space"]["calls"] == close, got["space"]
    assert got["confirmed"]["calls"] == [sync, "cover.open_cover cover.car_all_windows"], got
    for run in got.values():
        assert run["menu"] is False, got
    assert held["trail"] == [1] * 8, held
    assert held["calls"] == [sync], held
    assert held["menu"] is True, held
    # Greyed late in the hold, at PRESS_MS: not by an answer that came
    # before the key went down.
    assert held["greyed"][0] is False, held
    assert held["greyed"][1] >= 2700, held


def test_the_focus_given_back_does_not_move_the_page_or_leave_it():
    """The button drawn again at the end of a press, and an armed one, take
    the focus the old one had (above), and focus() scrolled the page to
    them: Chromium just far enough to show the button, Firefox to the
    middle of the window. A press on a sliver of the button at the
    window's edge then moved the page under the pointer, and in Firefox
    the next tap at the same spot landed elsewhere - a second tap on the
    temperature's + was lost, and an armed Unlock's confirming tap missed
    it. Now the page stays where it was and the button keeps the focus:
    Lock with `cooldown: 0` and a reading in its press, and Unlock's
    arming tap, each on the top 12 px of the button. And a press that
    ends with the focus outside the card - a script's, which moves no
    focus - leaves it there."""
    lock, unlock, outside = _type_times([
        {"steps": ["tall", "edgedown:lock", "redraw", "ms:100", "up", "pause"],
         "cfg": {"cooldown": 0}},
        {"steps": ["tall", "edgedown:unlock", "up", "pause"], "cfg": {"cooldown": 0}},
        {"steps": ["awayfocus", "synthdown:lock", "redraw", "cancel", "pause"]},
    ])
    assert lock["calls"] == ["lock.lock lock.car_doors"], lock
    assert lock["drawn"][:4] == [0, 0, 0, 0], lock
    assert lock["draws"] >= 1, lock
    assert lock["active"] == "lock", lock
    assert lock["scrolled"] == 0, lock
    assert unlock["calls"] == [], unlock
    assert "sure?" in unlock["unlock"], unlock
    assert unlock["active"] == "unlock", unlock
    assert unlock["scrolled"] == 0, unlock
    assert outside["calls"] == [], outside
    assert outside["draws"] == 1, outside
    assert outside["active"] is None, outside
    assert outside["doc"] == "away", outside


def test_the_keyboard_keeps_its_place_through_any_drawing():
    """An update between the two presses of Enter on Unlock drew the card again,
    any update at all, and the second press went to the page: on a home where
    something always changes Unlock could not be confirmed from the keyboard.
    The focus stays with the button, the link or the picture it was on, whatever
    draws the card, and a card without it takes none."""
    nudged, read, settings, outside = _type_times([
        {"steps": ["focus:unlock", "Enter", "pause", "nudge", "Enter"]},
        {"steps": ["focus:unlock", "Enter", "pause", "redraw", "nudge", "give:sensor.car_battery=55", "Enter"]},
        {"steps": ["focus:lock", "settings", "redraw"]},
        {"steps": ["awayfocus", "redraw", "settings"]},
    ])
    for got in (nudged, read):
        assert got["calls"] == ["lock.unlock lock.car_doors"], got
    assert settings["draws"] >= 2 and settings["active"] == "lock", settings
    assert outside["draws"] >= 2 and outside["active"] is None and outside["doc"] == "away", outside

    got = _evaluate("""() => {
        const out = {};
        for (const tag of ["geely-card", "geely-card-compact", "geely-card-top", "geely-card-strip", "geely-card-mini"]) {
          const el = document.createElement(tag), root = el.shadowRoot;
          document.body.appendChild(el);
          let hass = window.mkHass({ at: [32.1, 34.8], seats: {}, frunk: "unknown" });
          el.setConfig({}); el.hass = hass;
          const all = () => [...root.querySelectorAll("a[href], button, [tabindex]")];
          const lost = [], count = all().length;
          for (let i = 0; i < count; i++) {
            const was = all()[i], id = "sensor.car_battery";
            was.focus();
            hass = { ...hass, states: { ...hass.states, [id]: { ...hass.states[id], state: String(20 + i) } } };
            el.hass = hass;
            if (was.isConnected || all().indexOf(root.activeElement) !== i) lost.push([was.className, was.dataset.act || ""]);
          }
          out[tag] = [count, lost];
        }
        return out;
    }""")
    assert got["geely-card"][0] > 15 and all(count >= 3 and not lost for count, lost in got.values()), got


def test_a_pointer_leaves_no_place_for_space_to_press():
    """A button that was clicked has the focus as well. Given back by every drawing,
    one click on Unlock that was thought better of, and Space pressed twice later
    to scroll the page, unlocked the car. The next update takes that place away,
    whatever key came before it, and who goes on by Tab keeps the one it leads to."""
    left, arrow, space, with_keys = _type_times([
        {"steps": ["click:unlock", "armout", "nudge", "redraw", "Space", "pause", "Space"]},
        {"steps": ["click:unlock", "ArrowDown", "nudge", "armout", "nudge", "Space", "pause", "Space"]},
        {"steps": ["click:unlock", "armout", "Space", "pause", "nudge", "Space"]},
        {"steps": ["click:unlock", "armout", "Tab", "focus:unlock", "Enter", "pause", "nudge", "Enter"]},
    ])
    for got in (left, arrow, space):
        assert got["calls"] == [] and got["active"] is None, got
    assert with_keys["calls"] == ["lock.unlock lock.car_doors"], with_keys


def test_a_field_whose_picker_is_open_is_not_drawn_away():
    """A phone's picker is open from the tap on the field until a time is chosen,
    with no key pressed, and a drawing in the meantime replaced the field. Like
    the one under a typed time it waits, half a minute at most."""
    chosen, left, late = _type_times([
        {"steps": ["down", "up", "pause", "redraw", "pick", "away"]},
        {"steps": ["down", "up", "pause", "redraw", "away", "nudge"]},
        {"steps": ["down", "up", "late", "wait"]},
    ])
    assert chosen["drawn"][:4] == [0, 0, 0, 0], chosen
    assert chosen["calls"] == [f"{_START} 06:45:00"], chosen
    assert left["drawn"] == [0, 0, 0, 0, 0, 1] and left["calls"] == [], left
    assert late["drawn"] == [0, 0, 0, 1], late


def test_keys_that_end_where_they_began_send_nothing_over_a_time_set_elsewhere():
    """While a typed time holds the card's drawing back, a field can show
    an old time: the start or the end set elsewhere meanwhile had not
    reached it. Keys that ended where they began then sent the old time
    over the new one, a change the owner never saw. A time now goes only
    if it is not the one the card put in the field, or last sent from
    it: one set in a picker and typed back goes both
    times (with `cooldown: 0`, or the picker's send greys the field), and
    so does one the car refused, typed again. The field then shows the
    car's time."""
    start, end, typed_back, retried = _type_times([
        {"steps": ["ArrowUp", "elsewhere", "ArrowDown", "away"]},
        {"steps": ["0", "9", "elsewhereend", "focusend", "ArrowUp", "ArrowDown", "away"]},
        {"steps": ["ArrowUp", "ArrowDown", "pause", "pick", "pause", "0", "9", "0", "0",
                   "away"], "cfg": {"cooldown": 0}},
        {"steps": ["1", "1", "3", "0", "away", "focus", "1", "1", "3", "0", "away"],
         "refuse": True, "cfg": {"cooldown": 0}},
    ])
    assert start["calls"] == [], start
    assert start["start"] == "10:00", start
    assert end["calls"] == [], end
    assert end["end"] == "08:00", end
    assert typed_back["calls"] == [f"{_START} 06:45:00", f"{_START} 09:00:00"], typed_back
    assert retried["calls"] == [f"{_START} 11:30:00"] * 2, retried
    assert retried["start"] == "09:00", retried


def test_a_time_set_with_no_key_goes_at_once_and_only_once():
    """A phone's picker sets the time with no key pressed in the field, and
    that goes to the car at once, as before. Picked after a key typed into
    the field, the picked time goes once: leaving the field after it, before
    the new time is written, sends nothing more - with no hold after the
    send (`cooldown: 0`) to grey the field first. A press on the field, as
    the tap that opens a phone's picker, holds back no choice made half a
    second or more after it, and a press after a picked time has gone
    does not send it again when the field is left before the new time is
    written."""
    picked, after_a_key, after_a_tap, pressed_after = _type_times([
        {"steps": ["pick", "away"]},
        {"steps": ["1", "pause", "pick", "away"], "delay": 400,
         "cfg": {"cooldown": 0}},
        {"steps": ["down", "up", "pause", "pick", "away"]},
        {"steps": ["pick", "down", "up", "away"], "delay": 1500,
         "cfg": {"cooldown": 0}},
    ])
    assert picked["trail"] == [1, 1], picked
    assert picked["calls"] == [f"{_START} 06:45:00"], picked
    assert picked["start"] == "06:45", picked
    assert after_a_key["trail"] == [0, 0, 1, 1], after_a_key
    assert after_a_key["calls"] == [f"{_START} 06:45:00"], after_a_key
    assert after_a_tap["trail"] == [0, 0, 0, 1, 1], after_a_tap
    assert after_a_tap["calls"] == [f"{_START} 06:45:00"], after_a_tap
    assert pressed_after["trail"] == [1, 1, 1, 1], pressed_after
    assert pressed_after["calls"] == [f"{_START} 06:45:00"], pressed_after


def test_a_typed_time_the_car_does_not_take_goes_back_to_the_car_s():
    """Refused, or not sent because the controls are held, a typed time goes
    back to the car's in the field: the old card left a refused one there,
    as though the car had it. A refusal that comes after the owner has typed
    into the field again leaves the new typing alone."""
    refused, held, typed_again = _type_times([
        {"steps": ["1", "1", "3", "0", "away"], "refuse": True},
        {"steps": ["1", "1", "3", "0", "hold", "away"]},
        {"steps": ["1", "1", "3", "0", "away", "focus", "0", "6"],
         "refuse": True, "delay": 1500, "cfg": {"cooldown": 0}},
    ])
    assert refused["calls"] == [f"{_START} 11:30:00"], refused
    assert refused["start"] == "09:00", refused
    assert held["calls"] == [], held
    assert held["start"] == "09:00", held
    assert typed_again["calls"] == [f"{_START} 11:30:00"], typed_again
    assert typed_again["start"] == "06:30", typed_again


def test_a_typed_time_goes_as_shown_where_the_browser_holds_a_digit_or_fires_input_only():
    """The gate runs Chromium; events stand in here for two browsers that
    type a time otherwise, both measured by hand. Firefox holds a digit that
    a second one could follow, shows it while the field's value lacks it,
    and commits it only when the owner moves on, to another part of the
    field or out of it: Enter leaves the field, so the blur sends what the
    field shows, and a stray Enter sends nothing but leaves the field too.
    Firefox also commits a held digit with no key just before it, as the
    card greys the field and as the mouse goes down on another part of it,
    and that is held like typing, not a picker's choice to send at once.
    Playwright's WebKit fires `input` for each key and `change` only when
    the time is committed: the `input` marks the field, and leaving it
    sends the time."""
    stray, greyed, clicked, input_only = _type_times([
        {"steps": ["Enter"]},
        {"steps": ["1", "grey", "pause", "commit", "away"]},
        {"steps": ["fakekey", "pause", "down", "commit", "up", "away"]},
        {"steps": ["fakekey", "inputonly", "away"]},
    ])
    assert stray["calls"] == [], stray
    assert not stray["focused"], stray
    assert stray["start"] == "09:00", stray
    assert greyed["calls"] == [], greyed
    assert clicked["trail"] == [0, 0, 0, 0, 0, 1], clicked
    assert clicked["calls"] == [f"{_START} 11:30:00"], clicked
    assert input_only["trail"] == [0, 0, 1], input_only
    assert input_only["calls"] == [f"{_START} 11:30:00"], input_only


def test_an_entity_registered_to_another_integration_is_never_used():
    """The card joins the prefix and a suffix into an id and used whatever
    held it. A template lock, or another car's integration, registered at
    `lock.<prefix>_doors` took the Unlock button. The registry says whose an
    id is: this car's own lock is found under a renamed id, or under the
    "_2" Home Assistant gives when the id is taken, and with none, Unlock
    goes to an id Home Assistant refuses, so nothing is sent to the other."""
    script = """() => {
        const run = (ownId) => {
            const el = document.createElement("geely-card");
            document.body.appendChild(el);
            el.setConfig({});
            const hass = window.mkHass({});
            hass.entities["lock.car_doors"] = { platform: "template" };
            if (ownId) {
                hass.states[ownId] = { entity_id: ownId, state: "locked", attributes: {} };
                hass.entities[ownId] = { platform: "geely_connect", device_id: "d" };
            }
            el.hass = hass;
            tapTwice(el, "unlock");
            return hass.serviceCalls.map((c) => c[2].entity_id);
        };
        return { renamed: run("lock.my_car_doors"), taken: run("lock.car_doors_2"),
                 none: run(null) };
    }"""
    got = _evaluate(script)
    assert got["renamed"] == ["lock.my_car_doors"], got
    assert got["taken"] == ["lock.car_doors_2"], got
    assert got["none"] == ["lock.car_doors__not_geely"], got


def test_a_numbered_id_stands_in_only_where_another_integration_took_the_id():
    """A "_2" id can be one of this car's own: Trip Meter 2 is
    `sensor.<prefix>_trip_meter_2`. Read as a renamed Trip Meter it put its
    reading in the "Trip meter" row whenever Trip Meter 1 was disabled. Only
    when another integration holds `sensor.<prefix>_trip_meter` does the
    numbered id stand in for it."""
    script = """() => {
        const run = (taken) => {
            const el = document.createElement("geely-card");
            document.body.appendChild(el);
            el.setConfig({});
            const hass = window.mkHass({});
            hass.states["sensor.car_trip_meter_2"] = { entity_id: "sensor.car_trip_meter_2",
                state: "167.4", attributes: { unit_of_measurement: "km" } };
            hass.entities["sensor.car_trip_meter_2"] = { platform: "geely_connect", device_id: "d" };
            if (taken) {
                hass.states["sensor.car_trip_meter"] = { entity_id: "sensor.car_trip_meter",
                    state: "9999", attributes: { unit_of_measurement: "km" } };
                hass.entities["sensor.car_trip_meter"] = { platform: "template" };
            }
            el.hass = hass;
            const text = el.shadowRoot.textContent;
            el.remove();
            return [el._eid("sensor", "trip_meter"), text.includes("167.4"), text.includes("9999")];
        };
        return { disabled: run(false), taken: run(true) };
    }"""
    got = _evaluate(script)
    assert got["disabled"] == ["sensor.car_trip_meter", False, False], got
    assert got["taken"] == ["sensor.car_trip_meter_2", True, False], got


def test_no_car_is_guessed_from_state_ids_alone():
    """With none of this integration's entities in the registry - none
    there yet, or none at all - the card guessed the car from state ids: any
    battery sensor with a climate beside it, which another maker's car has
    too, Unlock included. Now it finds no car until the registry names one,
    and binds then. Before the entity list has arrived at all the card says
    nothing, since Home Assistant draws a dashboard first; with the list in
    and no car on it, it says no vehicle was found."""
    # Nothing is tapped until the hass updates have been read: a tap re-draws
    # the card whatever it watches, and would hide a render the update skipped.
    script = """() => {
        const mk = () => {
            const el = document.createElement("geely-card");
            document.body.appendChild(el);
            el.setConfig({});
            return el;
        };
        const says = (el) => el.shadowRoot.textContent.includes("No Geely vehicle found");
        const other = () => {
            const h = window.mkHass({ entityOrder: ["sensor.car_battery"] });
            h.entities["sensor.car_battery"] = { platform: "other_cars", device_id: "x" };
            return h;
        };
        const el = mk();
        el.hass = window.mkHass({ entityOrder: [] });
        const before = [el._prefix, says(el)];
        el.hass = other();
        const none = [el._prefix, says(el)];
        el.hass = window.mkHass({});
        const after = [el._prefix, says(el)];
        // And no send without a car, before the list or with none on it.
        const sent = [window.mkHass({ entityOrder: [] }), other()].map((h) => {
            const card = mk();
            card.hass = h;
            tapTwice(card, "unlock");
            return h.serviceCalls.length;
        });
        return { before, none, after, sent };
    }"""
    got = _evaluate(script)
    assert got["before"] == [None, False], got
    assert got["none"] == [None, True], got
    assert got["after"] == ["car", False], got
    assert got["sent"] == [0, 0], got


def test_a_pop_up_or_the_windows_menu_focuses_no_control_that_sends():
    """showModal() focuses the first control in a dialog: a button of the
    pop-up's card, and Open in the compact card's windows menu, where Enter,
    held or meant for something else, sent it. The dialog itself takes the
    focus now."""
    script = """() => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({ covers: { windows: "open", windowsPos: 8 } });
        el._openFullCard();
        const popUp = document.activeElement;
        const out = { popUp: [popUp.tagName, popUp === el._expandDialog,
                              !!(popUp.shadowRoot && popUp.shadowRoot.activeElement)] };
        el._expandDialog.close();
        el._onAction("windows_menu");
        const menu = document.activeElement;
        out.menu = [menu.tagName, !!menu.querySelector(".win-menu")];
        return out;
    }"""
    got = _evaluate(script)
    assert got["popUp"] == ["DIALOG", True, False], got
    assert got["menu"] == ["DIALOG", True], got


def test_no_card_says_parked_while_it_says_driving():
    """#25: the banner said Driving and the buttons were greyed out while the
    status line two lines above still read "Parked". The line was keyed on raw
    speed and the lock on the composite - and #21 showed how often those differ:
    that owner's speed field read 0 for twenty-five minutes of a drive."""
    probe = """[...el.shadowRoot.querySelectorAll(".status, .chip, .driving span")]
                 .map((n) => n.textContent.replace(/\\s+/g, " ").trim()).join(" | ")"""
    for tag in CARD_TAGS:
        # Moving, and the speed field says 0 - the #21 backend behaviour.
        text = _mount(tag, probe, speed="0", engine="Running")
        assert "Parked" not in text, (tag, text)
        assert "Driving" in text, (tag, text)
        # And with a real speed the number is still worth showing.
        text = _mount(tag, probe, speed="63", engine="Running")
        assert "Parked" not in text, (tag, text)
    for tag in CARD_TAGS:
        text = _mount(tag, probe, speed="0", engine="Off")
        assert "Driving" not in text, (tag, text)


def test_the_speed_is_shown_when_the_car_reports_one():
    probe = 'el.shadowRoot.querySelector(".status").textContent.trim()'
    for tag in ("geely-card", "geely-card-top"):
        assert _mount(tag, probe, speed="63", engine="Running") == "Driving · 63 km/h"
        # No speed to show is not a reason to withhold the fact of driving.
        assert _mount(tag, probe, speed="0", engine="Running") == "Driving"


# --------------------------------- #26, #27: whichever map app the owner uses

def _nav_probe():
    return """[...el.shadowRoot.querySelectorAll("a.nav")]
                .map((a) => [a.textContent.trim(), a.getAttribute("href")])"""


def test_the_default_pair_is_unchanged_for_anyone_who_has_not_asked():
    got = _mount("geely-card", _nav_probe(), at=[32.0853, 34.7818])
    assert [g[0] for g in got] == ["Maps", "Waze"], got


def test_apple_maps_and_here_can_be_chosen():
    """#26 asked for Apple Maps, #27 for HERE WeGo - and supplied the URL its own
    user had already worked out, `share.here.com/r/lat,lon`."""
    got = _mount("geely-card", _nav_probe(), cfg={"nav": ["apple", "here"]},
                 at=[32.0853, 34.7818])
    labels = [g[0] for g in got]
    hrefs = dict(got)
    assert labels == ["Apple Maps", "HERE"], got
    assert hrefs["Apple Maps"] == "https://maps.apple.com/?daddr=32.085300,34.781800"
    assert hrefs["HERE"] == "https://share.here.com/r/32.085300,34.781800"


def test_all_four_at_once_and_in_the_order_asked_for():
    got = _mount("geely-card", _nav_probe(),
                 cfg={"nav": ["here", "apple", "waze", "maps"]}, at=[1.5, 2.5])
    assert [g[0] for g in got] == ["HERE", "Apple Maps", "Waze", "Maps"], got


def test_no_travel_mode_is_imposed_unless_it_is_asked_for():
    """Guessing is wrong both ways: you walk to a car parked round the corner and
    drive to one left at the airport. The app's own default is the better guess."""
    plain = dict(_mount("geely-card", _nav_probe(),
                        cfg={"nav": ["maps", "apple", "here"]}, at=[1.5, 2.5]))
    assert "travelmode" not in plain["Maps"], plain
    assert "dirflg" not in plain["Apple Maps"], plain
    assert "?" not in plain["HERE"].split("/r/")[1], plain

    walk = dict(_mount("geely-card", _nav_probe(),
                       cfg={"nav": ["maps", "apple", "here"],
                            "nav_travel": "walking"}, at=[1.5, 2.5]))
    assert "travelmode=walking" in walk["Maps"], walk
    assert "dirflg=w" in walk["Apple Maps"], walk
    assert walk["HERE"].endswith("?m=w"), walk


def test_a_travel_mode_cannot_add_parameters_to_the_maps_link():
    """nav_travel comes from the dashboard's YAML and went into the Google link
    as typed, so `walking&destination=0,0` was a second destination."""
    got = dict(_mount("geely-card", _nav_probe(),
                      cfg={"nav": ["maps"],
                           "nav_travel": "walking&destination=0,0"},
                      at=[1.5, 2.5]))
    assert got["Maps"].endswith(
        "&travelmode=walking%26destination%3D0%2C0"), got


def test_an_unknown_app_name_is_skipped_rather_than_breaking_the_card():
    got = _mount("geely-card", _nav_probe(),
                 cfg={"nav": ["maps", "tomtom", "", 7]}, at=[1.5, 2.5])
    assert [g[0] for g in got] == ["Maps"], got


def test_an_empty_list_hides_the_row_entirely():
    """Someone who does not want the links should be able to say so."""
    got = _mount("geely-card", """{
        links: el.shadowRoot.querySelectorAll("a.nav").length,
        heading: [...el.shadowRoot.querySelectorAll(".csub")]
                   .some((n) => /Navigate/.test(n.textContent)),
    }""", cfg={"nav": []}, at=[1.5, 2.5])
    assert got == {"links": 0, "heading": False}, got


def test_the_driving_lock_can_be_switched_off_when_a_flag_sticks():
    """The failure mode is total - every control on every card, with no way back -
    and this integration already knows the engine flag can stick: the poller
    carries a guard for "a stuck flag, a driver sitting in the car with the
    ignition on for an hour". So there is a way out."""
    probe = """{
        banner: !!el.shadowRoot.querySelector(".driving"),
        live: [...el.shadowRoot.querySelectorAll("[data-act]")]
                .filter((b) => !b.hasAttribute("disabled")).length,
        status: (el.shadowRoot.querySelector(".status") || {}).textContent || "",
    }"""
    locked = _mount("geely-card", probe, speed="0", engine="Running")
    assert locked["banner"] is True and locked["live"] == 1, locked

    freed = _mount("geely-card", probe, cfg={"driving_lock": False},
                   speed="0", engine="Running")
    assert freed["banner"] is False, freed
    assert freed["live"] > 1, freed
    # And the line goes back to describing the car rather than the lock.
    assert "Driving" not in freed["status"], freed


# ------------------------------------- the wait must not make the card jump

def test_a_command_does_not_rebuild_the_card():
    """The gate used to be applied by re-rendering, which replaces the whole
    shadow root - the car drawing included. One press cost two full renders and
    the card visibly jumped. Toggling attributes in place costs none."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({});
        let renders = 0;
        const orig = el._render.bind(el);
        el._render = () => { renders += 1; return orig(); };
        const disabled = () => [...el.shadowRoot.querySelectorAll("[data-act]")]
            .filter((b) => b.hasAttribute("disabled")).length;
        el._onAction("find");
        const held = disabled();
        setTimeout(() => done({ renders, held, freed: disabled() }), 4200);
    })"""
    got = _evaluate(script, timeout=12000)
    assert got["renders"] == 0, f"the card rebuilt itself {got['renders']} times"
    assert got["held"] > 0, got
    assert got["freed"] == 0, "the controls never came back"


def test_the_stepper_never_shows_a_number_going_backwards():
    """Clearing the pending value when the command fired made the display fall
    back to the entity's old target for the length of the round trip - so the
    number the user had just dialled in jumped backwards, then forwards again."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({});
        el.hass = hass;
        let renders = 0;
        const orig = el._render.bind(el);
        el._render = () => { renders += 1; return orig(); };
        const seen = [];
        const watch = setInterval(() => {
            const t = el.shadowRoot.querySelector(".tval");
            if (t) { const v = t.textContent.trim();
                     if (seen[seen.length - 1] !== v) seen.push(v); }
        }, 40);
        el._onAction("tempup"); el._onAction("tempup"); el._onAction("tempup");
        setTimeout(() => {
            clearInterval(watch);
            done({ seen, renders,
                   sent: hass.serviceCalls.map((c) => c[2].temperature) });
        }, 2600);
    })"""
    got = _evaluate(script, timeout=12000)
    numbers = [float(v.replace("\u00b0", "")) for v in got["seen"]]
    assert numbers == sorted(numbers), f"the number went backwards: {got['seen']}"
    assert numbers[-1] == 23.5, got
    assert got["sent"] == [23.5], got
    assert got["renders"] == 0, f"three taps rebuilt the card {got['renders']} times"


def test_the_pending_number_is_released_once_the_car_reports_it():
    """Otherwise the card would keep preferring a value that is no longer
    pending, and a later change made elsewhere would not show."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 0 });
        el.hass = window.mkHass({});
        el._onAction("tempup");
        setTimeout(() => {
            const before = el._pendingTemp;
            const hass = window.mkHass({});
            hass.states["climate.car_climate"].attributes.temperature = 22.5;
            el.hass = hass;
            done({ before, after: el._pendingTemp,
                   shown: el.shadowRoot.querySelector(".tval").textContent.trim() });
        }, 1500);
    })"""
    got = _evaluate(script, timeout=12000)
    assert got["before"] == 22.5 and got["after"] is None, got
    assert got["shown"] == "22.5\u00b0", got


def test_a_refused_temperature_does_not_stay_on_screen():
    """A number the car rejected must not sit there looking accepted."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 0.05 });
        const hass = window.mkHass({});
        hass.callService = () => Promise.reject({ message: "no" });
        el.hass = hass;
        addEventListener("unhandledrejection", (e) => e.preventDefault());
        el._onAction("tempup");
        setTimeout(() => done({ pending: el._pendingTemp,
            shown: el.shadowRoot.querySelector(".tval").textContent.trim() }), 1800);
    })"""
    got = _evaluate(script, timeout=12000)
    assert got["pending"] is None, got
    assert got["shown"] == "22\u00b0", got


def test_a_temperature_never_sent_does_not_stay_on_screen():
    """Temp +, then another button before the tapping settled: that command
    held the controls, the settled temperature was dropped without a word, and
    the new number stayed on screen as if the car had been told (#117). The
    temperature is still not sent - sent later it would get in the way of
    whatever was pressed after it - but the number goes back to the car's."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 1.5 });
        const hass = window.mkHass({});
        el.hass = hass;
        const shown = () => el.shadowRoot.querySelector(".tval").textContent.trim();
        const seen = {};
        el._onAction("tempup");
        setTimeout(() => el._onAction("find"), 300);
        // The settle wait ends at 1.1 s, inside find's hold, which ends at 1.8 s.
        setTimeout(() => { seen.settling = shown(); }, 700);
        setTimeout(() => { seen.settled = shown(); seen.pending = el._pendingTemp; }, 1500);
        setTimeout(() => done({ ...seen, after: shown(),
            sent: hass.serviceCalls.map((c) => c[0] + "." + c[1]) }), 2600);
    })"""
    got = _evaluate(script, timeout=12000)
    assert got["sent"] == ["button.press"], got
    assert got["settling"] == "22.5\u00b0", got
    assert got["settled"] == "22\u00b0" and got["pending"] is None, got
    assert got["after"] == "22\u00b0", got


def test_a_temperature_whose_retry_was_dropped_does_not_stay_on_screen():
    """The other way a temperature is never delivered: the car refuses it as
    busy, and the quiet retry comes due while another command holds the
    controls. That retry is dropped too, and the number must not stay."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 1.5 });
        const hass = window.mkHass({});
        const calls = [];
        hass.callService = (d, s) => {
            calls.push(d + "." + s);
            return d === "climate" ? Promise.reject({ message:
                "The last request has not yet been executed, please send the command later!" })
                : Promise.resolve();
        };
        el.hass = hass;
        el._onAction("tempup");
        // Refused at 1.1 s, so its retry is due at 4.1 s; find at 3.4 s holds
        // the controls until 4.9 s.
        setTimeout(() => el._onAction("find"), 3400);
        setTimeout(() => done({ calls, pending: el._pendingTemp,
            shown: el.shadowRoot.querySelector(".tval").textContent.trim() }), 5300);
    })"""
    got = _evaluate(script, timeout=15000)
    assert got["calls"] == ["climate.set_temperature", "button.press"], got
    assert got["pending"] is None and got["shown"] == "22\u00b0", got


def test_a_dropped_retry_does_not_take_a_newer_dial_off_the_screen():
    """The stepper tapped again while an earlier temperature waits for its
    retry: the newer number goes out and is accepted, and the old retry, due
    under that command's hold, is dropped. That drop is the old dial's, and
    must not wipe the number the car has just been sent."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 1.5 });
        const hass = window.mkHass({});
        const calls = [];
        hass.callService = (d, s, data) => {
            calls.push(d + "." + s + " " + data.temperature);
            return calls.length === 1 ? Promise.reject({ message:
                "The last request has not yet been executed, please send the command later!" })
                : Promise.resolve();
        };
        el.hass = hass;
        el._onAction("tempup");
        // 22.5 is refused at 1.1 s, so its retry is due at 4.1 s. A second tap
        // at 2.4 s settles at 3.5 s: 23 goes out and holds the controls until
        // 5.0 s, where the old retry finds them.
        setTimeout(() => el._onAction("tempup"), 2400);
        setTimeout(() => done({ calls, pending: el._pendingTemp,
            shown: el.shadowRoot.querySelector(".tval").textContent.trim() }), 4700);
    })"""
    got = _evaluate(script, timeout=15000)
    assert got["calls"] == ["climate.set_temperature 22.5", "climate.set_temperature 23"], got
    assert got["pending"] == 23 and got["shown"] == "23\u00b0", got


def test_switching_the_climate_off_cancels_a_temperature_dialled_just_before():
    """A temperature goes to the car as a start. With no wait between
    commands (`cooldown: 0`) the settled temperature followed a climate-off
    pressed after the dial and switched the climate back on; with the wait it
    was dropped, and its number stayed on screen. Either way the dial is now
    given up at the press and the number goes back. Switching the climate ON
    contradicts nothing and keeps the dial: on, then the temperature."""
    script = """() => new Promise((done) => {
        const drive = (cooldown, climate) => {
            const el = document.createElement("geely-card");
            document.body.appendChild(el);
            el.setConfig({ cooldown });
            const hass = window.mkHass({ climate });
            el.hass = hass;
            const shown = () => el.shadowRoot.querySelector(".tval").textContent.trim();
            const seen = {};
            el._onAction("tempup");
            setTimeout(() => { seen.dialled = shown(); el._onAction("climate"); seen.pressed = shown(); }, 300);
            return () => ({ ...seen, pending: el._pendingTemp,
                sent: hass.serviceCalls.map((c) => c[0] + "." + c[1]) });
        };
        const held = drive(1.5, "heat_cool"), free = drive(0, "heat_cool"), on = drive(0, "off");
        // Past the settle wait, which ends at 1.1 s.
        setTimeout(() => done({ held: held(), free: free(), on: on() }), 1900);
    })"""
    got = _evaluate(script, timeout=12000)
    want = {"dialled": "22.5\u00b0", "pressed": "22\u00b0", "pending": None,
            "sent": ["climate.turn_off"]}
    assert got["held"] == want, got
    assert got["free"] == want, got
    assert got["on"] == {"dialled": "22.5\u00b0", "pressed": "22.5\u00b0", "pending": 22.5,
                         "sent": ["climate.turn_on", "climate.set_temperature"]}, got


def test_a_rapid_preset_replaces_a_temperature_dialled_just_before():
    """A rapid preset carries its own temperature, and ending one is the
    climate's off. Tapped after a dial, either is what the car is left with:
    the dialled temperature does not follow it as a plain start, which with
    no wait between commands it did."""
    script = """() => new Promise((done) => {
        const drive = (preset) => {
            const el = document.createElement("geely-card");
            document.body.appendChild(el);
            el.setConfig({ cooldown: 0 });
            const hass = window.mkHass({ climate: "heat_cool" });
            hass.states["climate.car_climate"].attributes.preset_mode = preset;
            el.hass = hass;
            el._onAction("tempup");
            setTimeout(() => el._onAction("rapidheat"), 300);
            return () => ({ pending: el._pendingTemp,
                sent: hass.serviceCalls.map((c) => c[0] + "." + c[1]) });
        };
        const starting = drive("none"), ending = drive("Rapid Warming");
        setTimeout(() => done({ starting: starting(), ending: ending() }), 1900);
    })"""
    got = _evaluate(script, timeout=12000)
    assert got["starting"] == {"pending": None, "sent": ["climate.set_preset_mode"]}, got
    assert got["ending"] == {"pending": None, "sent": ["climate.turn_off"]}, got


# A stepper whose first temperature the car refuses as busy: its quiet second
# try is due two waits later, at 4.1 s with `cooldown: 1.5`. `steps` are the
# taps made in the meantime.
_BUSY_TEMPERATURE = """
    const BUSY = "The last request has not yet been executed, please send the command later!";
    const drive = (climate, steps) => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ cooldown: 1.5 });
        const hass = window.mkHass({ climate });
        const sent = [];
        let temperatures = 0;
        hass.callService = (d, s, data) => {
            sent.push(s === "set_temperature" ? data.temperature : s);
            if (s !== "set_temperature" || ++temperatures > 1) return Promise.resolve();
            return new Promise((_, refuse) => setTimeout(() => refuse({ message: BUSY }), 0));
        };
        el.hass = hass;
        el._onAction("tempup");
        for (const [ms, key] of steps) setTimeout(() => el._onAction(key), ms);
        // The climate entity comes to show `temperature`, as it does once a
        // command carrying it has been accepted - from wherever it was sent.
        const reach = (temperature) => {
            const id = "climate.car_climate", was = hass.states[id];
            el.hass = Object.assign({}, hass, { states: Object.assign({}, hass.states, {
                [id]: Object.assign({}, was, {
                    attributes: Object.assign({}, was.attributes, { temperature }) }) }) });
        };
        return { sent, reach,
                 shown: () => el.shadowRoot.querySelector(".tval").textContent.trim() };
    };
"""


def test_a_temperature_waiting_for_its_second_try_is_given_up_with_the_climate():
    """A temperature refused as busy is tried once more, two waits later. The
    climate switched off in between, or a rapid preset tapped, used to be
    followed by that try - a start: the climate came back on seconds after it
    was switched off, and a plain temperature went over the preset's. Those
    taps now give the try up. Left alone, or with the climate switched ON in
    between, it goes out as before."""
    script = "() => new Promise((done) => {" + _BUSY_TEMPERATURE + """
        const off = drive("heat_cool", [[1500, "climate"]]);
        const rapid = drive("heat_cool", [[1500, "rapidcool"]]);
        const alone = drive("heat_cool", []);
        const on = drive("off", [[1500, "climate"]]);
        // Past 4.1 s, when the second try is due.
        setTimeout(() => done({ off: off.sent, rapid: rapid.sent, alone: alone.sent,
            on: on.sent, shown: [off.shown(), rapid.shown(), alone.shown()] }), 4800);
    })"""
    got = _evaluate(script, timeout=15000)
    assert got["off"] == [22.5, "turn_off"], got
    assert got["rapid"] == [22.5, "set_preset_mode"], got
    assert got["alone"] == [22.5, 22.5], got
    assert got["on"] == [22.5, "turn_on", 22.5], got
    assert got["shown"] == ["22°", "22°", "22.5°"], got


def test_a_second_try_does_not_follow_a_newer_dial_already_sent():
    """The same second try, with the stepper tapped again while it waits. A
    newer dial that has already gone out sent its own number; the older one
    used to follow it and leave the car at 22.5 with 23 dialled, or, dialled
    back to the same number, go out twice. A newer dial still settling when
    the try comes due is no reason to drop it: dropping it would let the newer
    one out where the try's hold stopped it, and that hold may be what keeps
    another command's own retry from being dropped."""
    script = "() => new Promise((done) => {" + _BUSY_TEMPERATURE + """
        const early = drive("heat_cool", [[1300, "tempup"]]);
        const same = drive("heat_cool", [[1300, "tempup"], [1500, "tempdown"]]);
        // Settles at 4.6 s, after the try at 4.1 s: as before, the try goes
        // out and its hold drops the newer number, which leaves the screen.
        const late = drive("heat_cool", [[3500, "tempup"]]);
        setTimeout(() => done({ early: early.sent, same: same.sent, late: late.sent,
            shown: [early.shown(), same.shown(), late.shown()] }), 5300);
    })"""
    got = _evaluate(script, timeout=15000)
    assert got["early"] == [22.5, 23], got
    assert got["same"] == [22.5, 22.5], got
    assert got["late"] == [22.5, 22.5], got
    assert got["shown"] == ["23°", "22.5°", "22°"], got


def test_a_second_try_that_is_the_only_start_still_goes_out():
    """The climate entity keeps its target while the climate is off. Dialled
    up and back down to it, the number on screen is that target, and the next
    Home Assistant update clears the dial. The send refused as busy was the
    only start, and its second try must still go out."""
    script = "() => new Promise((done) => {" + _BUSY_TEMPERATURE + """
        // 22.5 then 22 again: settles at 1.4 s, refused, tried again at 4.4 s.
        const card = drive("off", [[300, "tempdown"]]);
        setTimeout(() => card.reach(22), 1850);
        setTimeout(() => done({ sent: card.sent }), 5200);
    })"""
    got = _evaluate(script, timeout=15000)
    assert got == {"sent": [22, 22]}, got


def test_refresh_is_held_by_the_wait_though_not_by_the_driving_lock():
    """It locks, opens and starts nothing, so a moving car may still be polled
    - but the wait blocks every command including that one, and a button that
    looks live while being silently dropped is worse than one that looks
    held."""
    probe = """(() => {
        const b = el.shadowRoot.querySelector('[data-act="refresh"]');
        return b ? !b.hasAttribute("disabled") : null;
    })()"""
    assert _mount("geely-card", probe, speed="63", engine="Running") is True
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({});
        el._onAction("find");
        const b = el.shadowRoot.querySelector('[data-act="refresh"]');
        return !b.hasAttribute("disabled");
    }"""
    assert _evaluate(script) is False, "refresh stayed live during the wait"


def test_the_trunk_button_says_it_only_unlocks():
    """The button reads BOOT or TRUNK beside a tailgate icon, so anyone would
    expect it to open one. It releases the latch and the gate still has to be
    lifted - four owners across three trims have confirmed the official app does
    the same - so the control itself has to say so, not only the README. On an
    Australian EX2 on Geely EM a pull by hand did not open the gate after the
    press and the button on the tailgate did (#135), so every language suggests
    that button when the gate does not lift."""
    probe = """(() => {
        const b = el.shadowRoot.querySelector('[data-act="trunk"]');
        return b ? { label: b.textContent.trim(), title: b.getAttribute("title") } : null;
    })()"""
    for tag, word in (("geely-card", "trunk"), ("geely-card-top", "trunk"),
                      ("geely-card-compact", "trunk"), ("geely-card-strip", "trunk")):
        got = _mount(tag, probe, country="US")
        assert got is not None, tag
        assert got["label"] == "Trunk", (tag, got)
        t = got["title"].lower()
        assert "does not open" in t and "electrically" in t, (tag, got["title"])
        assert "by hand" in t and "re-locks" in t, (tag, got["title"])
        # The button gets its own last sentence, after the re-lock window and
        # not inside it: nothing shows the unlock is what lets it open the gate.
        assert t.endswith(
            "re-locks itself. if it does not lift, try the button on the trunk."), (tag, got["title"])
    for lang, ending in (("th", "ล็อกกลับเอง ถ้ายกไม่ขึ้น ลองกดปุ่มที่ท้ายรถ"),
                         ("it", "da solo. Se non si solleva, prova a premere il pulsante sul bagagliaio."),
                         ("bg", "отново. Ако не се повдига, опитайте с бутона на багажника."),
                         ("pt", "trave de novo. Se não levantar, tente o botão no porta-malas."),
                         ("he", "מעצמה. אם דלת תא המטען לא עולה, אפשר לנסות את הכפתור שעליה.")):
        got = _mount_lang("geely-card", probe, lang)
        assert got is not None, lang
        assert got["title"].endswith(ending), (lang, got["title"])
    # And it follows the local word, so an Australian owner is not told about a
    # trunk their car does not have.
    got = _mount("geely-card", probe, country="AU")
    assert got["label"] == "Boot", got
    assert "boot latch" in got["title"].lower(), got["title"]
    assert "trunk" not in got["title"].lower(), got["title"]


def test_the_card_works_when_loaded_as_a_module():
    """Home Assistant registers it as `res_type: module`, and every other test
    here loads it as a classic script. Under module semantics top-level `this` is
    undefined and `document.currentScript` is null, so this is a genuinely
    different execution - and the failure mode is total: no element defined, every
    card gone from the picker, "Configuration error" on the dashboard."""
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
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        _load_as_module(page)
        page.wait_for_function(
            "() => !!customElements.get('geely-card')", timeout=4000)
        got = page.evaluate("""(tags) => ({
            missing: tags.filter((n) => !customElements.get(n)),
            picker: (window.customCards || []).map((c) => c.type),
        })""", list(ALL_TAGS) + ["geely-card-status"])
        assert not errors, f"the module threw: {errors}"
        assert got["missing"] == [], f"never defined as a module: {got['missing']}"
        for tag in ALL_TAGS:
            assert tag in got["picker"], (tag, got["picker"])
    finally:
        browser.close()
        pw.stop()


def test_a_module_load_still_finds_its_own_version():
    """The version banner reads it off the script tag's `src`, because
    `import.meta` is a syntax error in a classic script and
    `document.currentScript` is null in a module. Injected without a src there is
    nothing to read, and the honest answer is "?" rather than a crash."""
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
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        _load_as_module(page)
        page.wait_for_function("() => !!customElements.get('geely-card-status')",
                               timeout=4000)
        line = page.evaluate("""() => {
            const el = document.createElement("geely-card-status");
            document.body.appendChild(el);
            el.setConfig({});
            el.hass = {};
            return el.textContent.trim();
        }""")
        assert not errors, errors
        assert "Geely card status" in line, line
    finally:
        browser.close()
        pw.stop()


def test_a_malformed_version_in_the_script_url_does_not_stop_the_file():
    """The banner decodes `?v=` off the script tag. A resource URL written by
    hand - the YAML-mode fallback cards.py asks for - can carry a bad escape,
    and decodeURIComponent threw at module level, before any card was
    defined: every dashboard said "Custom element not found"."""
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
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        # A tag the version lookup finds, with an escape that cannot decode;
        # type=text/plain keeps the browser from fetching it.
        page.set_content(
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<script type='text/plain' "
            "src='https://example.invalid/geely-card.js?v=%E0%'></script>"
            "</head><body></body></html>")
        page.add_script_tag(content=_HASS_FACTORY)
        page.add_script_tag(content=_source(CARD))
        page.wait_for_function("() => !!customElements.get('geely-card')",
                               timeout=4000)
        assert not errors, errors
    finally:
        browser.close()
        pw.stop()


def _rgb(value):
    """Chromium reports a resolved color-mix() as `color(srgb f f f)` rather than
    `rgb(r, g, b)`, so accept both and return 0-255 triples either way."""
    import re
    inner = value[value.index("(") + 1:value.rindex(")")].strip()
    if inner.startswith("srgb"):
        parts = inner.split()[1:4]
        return [round(float(x) * 255) for x in parts]
    parts = re.split(r"[,\s/]+", inner)[:3]
    return [round(float(x)) for x in parts]


def test_an_active_control_is_filled_not_merely_outlined():
    """The active state used to be a tinted outline and a coloured icon. On the
    mini and strip cards the labels are hidden, so an "on" button differed from an
    off one by a barely-visible edge. A state worth showing is worth showing:
    assert the fill, the firmer border and the lift, on the computed style rather
    than on the stylesheet text."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({});   // doors locked -> LOCK is the active one
        const of = (sel) => {
            const n = el.shadowRoot.querySelector(sel);
            const s = getComputedStyle(n);
            return { bg: s.backgroundColor, border: s.borderTopColor,
                     shadow: s.boxShadow };
        };
        return { on: of('[data-act="lock"]'), off: of('[data-act="find"]') };
    }"""
    got = _evaluate(script)
    transparent = ("rgba(0, 0, 0, 0)", "transparent")
    assert got["off"]["bg"] in transparent, got["off"]
    assert got["on"]["bg"] not in transparent, (
        "an active control still has no fill", got["on"])
    assert got["on"]["border"] != got["off"]["border"], got
    assert got["on"]["shadow"] not in ("none", ""), (
        "the lift that separates it from the card is gone", got["on"])


def test_the_active_label_darkens_on_a_light_theme_and_stays_bright_on_a_dark_one():
    """The label sits on a tinted fill, so a colour picked for a dark theme is
    washed out on a light one. It is mixed with the theme's OWN text colour rather
    than branched on a media query - a Home Assistant theme is not tied to the OS
    colour scheme, so a query would be answering the wrong question."""
    def label_rgb(text_colour):
        script = """(textColour) => {
            const el = document.createElement("geely-card");
            el.style.setProperty("--primary-text-color", textColour);
            document.body.appendChild(el);
            el.setConfig({});
            el.hass = window.mkHass({});
            const n = el.shadowRoot.querySelector('[data-act="lock"] span');
            return getComputedStyle(n).color;
        }"""
        return _rgb(_evaluate(script, arg=text_colour))

    on_dark = label_rgb("#e8eaed")
    on_light = label_rgb("#1c1c1e")
    assert sum(on_light) < sum(on_dark), (
        "the active label must darken against a light theme", on_dark, on_light)
    # And it has to stay recognisably the accent, not collapse to plain text.
    assert on_dark[1] > on_dark[0] and on_dark[1] > on_dark[2], on_dark
    assert on_light[1] > on_light[0] and on_light[1] > on_light[2], on_light


def test_the_mini_cards_reading_does_not_touch_its_frame():
    """The battery and the cabin stand in the frame of the climate stepper,
    whose buttons keep its number off the edge. With none, the words met the
    line at both ends - and at half the width of a phone's section too."""
    script = """() => [420, 176].map((width) => {
        const el = document.createElement("geely-card-mini");
        el.style.cssText = `display:block;width:${width}px`;
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({});
        const box = el.shadowRoot.querySelector(".temp"), range = document.createRange();
        range.selectNodeContents(box);
        const frame = box.getBoundingClientRect(), words = range.getBoundingClientRect();
        const card = el.shadowRoot.querySelector(".shell").getBoundingClientRect();
        return { left: words.left - frame.left, right: frame.right - words.right,
                 framed: getComputedStyle(box).borderTopStyle, inside: frame.right < card.right,
                 name: el.shadowRoot.querySelector(".title em").clientWidth };
    })"""
    for got in _evaluate(script):
        assert got["framed"] == "solid" and got["inside"], got
        assert got["left"] >= 6 and got["right"] >= 6, got
        assert got["name"] > 20, got


# The words of a card that are under 4.5 to 1 with what is behind them, WCAG's
# least for text this small. Left out: the theme's own greys, which are not the
# card's to choose; a control that is off, greyed on purpose and exempt there;
# and the words on the drawing of the car, which do not lie on the card.
_PALE_WORDS = r"""window.paleWords = (el) => {
    const rgba = (c) => {
        const n = c.match(/[\d.]+(?:e[-+]?\d+)?/g).map(Number), by = c.startsWith("color(") ? 255 : 1;
        return [n[0] * by, n[1] * by, n[2] * by, n.length > 3 ? n[3] : 1];
    };
    const over = (top, under) => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
    const light = (c) => c.slice(0, 3).map((v) => v / 255)
        .map((v) => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
        .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
    const up = (n) => n.assignedSlot || n.parentElement || n.getRootNode().host || null;
    const behind = (n) => {
        const layers = [];
        for (let e = n; e; e = up(e)) layers.push(rgba(getComputedStyle(e).backgroundColor));
        return layers.reverse().reduce((under, top) => over(top, under), [255, 255, 255, 1]);
    };
    const pale = [];
    const walk = document.createTreeWalker(el.shadowRoot, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) {
        const text = walk.currentNode.data.trim(), n = walk.currentNode.parentElement;
        if (!text || !n.getClientRects().length || n.closest("style, .onbody, .onglass, .blocked, [disabled]")) continue;
        const own = getComputedStyle(n), paper = behind(n);
        const ink = over(rgba(n.closest("svg") ? own.fill : own.color), paper);
        if (Math.max(...ink.slice(0, 3)) - Math.min(...ink.slice(0, 3)) < 4) continue;
        const [a, b] = [light(ink), light(paper)].sort((x, y) => y - x);
        const ratio = Math.round((a + .05) / (b + .05) * 100) / 100;
        if (ratio < 4.5) pale.push([text, ratio]);
    }
    return pale;
};"""

# What puts words in a colour on the cards: one car for each, with the states
# mkHass has no word for and the card's options.
_ON_CHARGE = {"sensor.car_charger_connection": "Charging",
              "sensor.car_charging_power": ["6.8", {"unit_of_measurement": "kW"}]}
_COLOURED_CARS = {
    "charging": ({"climate": "heat_cool", "seats": {"heatDriver": "Low"}, "charging": "on"},
                 _ON_CHARGE, {}),
    "counting": ({}, _ON_CHARGE, {"charging_countdown": True}),
    "driving": ({"speed": "62"}, {}, {}),
    "open": ({"driverDoor": "on", "covers": {"windows": "open", "windowsPos": 40}},
             {"lock.car_doors": "unlocked"}, {}),
    "tires": ({"tires": ["90", "240", "185", "260"], "service": {"days": 5, "km": 200}}, {}, {}),
    "a low tire": ({"tires": ["230", "240", "185", "260"]}, {}, {}),
}


def test_words_in_a_colour_can_be_read_on_a_light_theme():
    """The accent is 1.9 to 1 on white and the amber 2.2, and "Charging", the
    DRIVING of the banner, "Tire pressure low" and "1 open" were written in
    them as they are. The label of a lit button, mixed a little with the
    theme's text, came to 2.7. Both of Home Assistant's light themes, today's
    text colour and the paler one it had until 2025, over every card."""
    script = """([source, tags, cars]) => {
        (0, eval)(source);
        const found = {};
        for (const ink of ["#141414", "#212121"]) for (const tag of tags) for (const name in cars) {
            const [opts, states, cfg] = cars[name];
            const el = document.createElement(tag);
            el.style.cssText = `display:block;width:420px;--primary-text-color:${ink};`
                + "--secondary-text-color:#5e5e5e;--card-background-color:#fff";
            document.body.appendChild(el);
            el.setConfig(cfg);
            const hass = window.mkHass(opts);
            for (const id in states) {
                const [state, attributes] = [].concat(states[id]);
                hass.states[id] = { entity_id: id, state, attributes: attributes || {} };
            }
            el.hass = hass;
            const add = (when) => window.paleWords(el).forEach((w) =>
                (found[`${ink} ${tag} ${name}${when}`] = found[`${ink} ${tag} ${name}${when}`] || []).push(w));
            add("");
            // The first of two taps: "sure?", in amber on amber.
            if (name === "tires") { el._onAction("unlock"); add(" asked"); }
            el.remove();
        }
        return found;
    }"""
    got = _evaluate(script, arg=[_PALE_WORDS, list(CARD_TAGS), _COLOURED_CARS], context={
        "viewport": {"width": 460, "height": 1600}})
    assert got == {}, got


def test_the_captions_on_the_cars_body_can_be_read():
    """HOOD and BOOT lie on the paint, which no theme changes: the silver of
    the drawing at its darkest under them, (234, 237, 240)."""
    fill = _rgb(_mount("geely-card-top",
                       "getComputedStyle(el.shadowRoot.querySelector('.tv-lab.onbody')).fill"))

    def light(rgb):
        return sum(share * (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4)
                   for share, v in zip((.2126, .7152, .0722), (c / 255 for c in rgb)))

    ratio = (light((234, 237, 240)) + .05) / (light(fill) + .05)
    assert ratio >= 4.5, (fill, round(ratio, 2))


def test_the_check_for_pale_words_sees_the_ones_that_shipped():
    """The accent bare on a white card, and a quarter of the way to the theme's
    text on a lit button: what the case above would have found."""
    got = _evaluate("""(source) => {
        (0, eval)(source);
        const el = document.createElement("div");
        document.body.appendChild(el);
        el.attachShadow({ mode: "open" }).innerHTML = `<div style="background:#fff">
            <p style="color:#2fd6a4">Charging</p>
            <p style="color:color-mix(in srgb, #2fd6a4 76%, #141414);
                      background:color-mix(in srgb, #2fd6a4 16%, transparent)">Lock</p>
            <p style="color:#5e5e5e">a grey</p>
            <p style="color:#0a5a40">dark enough</p></div>`;
        return window.paleWords(el);
    }""", arg=_PALE_WORDS)
    assert [w for w, _ in got] == ["Charging", "Lock"], got
    assert got[0][1] < 2 and got[1][1] < 3, got


def test_a_browser_without_color_mix_still_has_the_words():
    """A wall tablet's WebView can be older than color-mix(). A colour made of
    it is no colour there, and a text in the drawing then takes the drawing's,
    which is none: a flat tire's pressure was not there to read. They are
    written in the theme's text colour, and the red as it is."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        skip("playwright not installed")
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception as e:                   # no browser build present
            skip(f"chromium unavailable: {str(e)[:60]}")
        page = browser.new_page()
        page.set_content("<!DOCTYPE html><html><body></body></html>")
        page.add_script_tag(content=_HASS_FACTORY)
        source = _source(CARD)
        assert source.count("color-mix(") > 20
        page.add_script_tag(content=source.replace("color-mix(", "no-such-mix("))
        got = page.evaluate("""() => {
            const el = document.createElement("geely-card-top");
            document.body.appendChild(el);
            el.setConfig({});
            const colours = (opts, ...of) => {
                el.hass = window.mkHass(opts);
                return of.map((q) => { const s = getComputedStyle(el.shadowRoot.querySelector(q));
                    return q.includes("tv-") ? s.fill : s.color; });
            };
            return [...colours({ tires: ["90", "240", "185", "260"] }, ".tv-val.flat", ".tv-lab.flat",
                    ".tv-val.low", ".tv-lab.low", ".status.danger", ".act.on span"),
                ...colours({ tires: ["230", "240", "185", "260"] }, ".status.warn"),
                ...colours({ speed: "62" }, ".driving b"),
                // The windows menu, which stands outside its card.
                (() => {
                    const small = document.body.appendChild(document.createElement("geely-card-compact"));
                    small.setConfig({});
                    small.hass = window.mkHass({ covers: { windows: "closed" } });
                    small._openWindowsMenu();
                    return getComputedStyle(small._windowsMenu.querySelector("button")).color;
                })()];
        }""")
        browser.close()
    red, text = "rgb(255, 90, 96)", "rgb(28, 28, 30)"
    assert got == [red, red, text, text, red, text, text, text, text], got


def test_a_dark_theme_keeps_its_bright_words_and_a_change_of_theme_is_enough():
    """What counts is the text colour the card is given: Home Assistant calls a
    dark theme light when its file names no modes. No state moves with a change
    of theme, so nothing is drawn anew and the styles do it alone."""
    got = _evaluate("""async () => {
        const page = document.documentElement.style, wear = (text) => page.setProperty("--primary-text-color", text);
        const frame = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
        const shade = (css) => {
            const i = document.body.appendChild(document.createElement("i"));
            i.style.color = css;
            const out = getComputedStyle(i).color; i.remove(); return out;
        };
        const want = (keep, text) => shade(`color-mix(in srgb, #2fd6a4 ${keep}%, ${text})`);
        const ink = (el, of) => getComputedStyle(el.shadowRoot.querySelector(of)).color;
        const lock = '[data-act="lock"] span', out = [];
        wear("#e1e1e1");
        // Drawn before it is on the page, as Home Assistant's hui-card has it.
        const el = document.createElement("geely-card"), hass = window.mkHass({});
        el.setConfig({});
        el.hass = { ...hass, themes: { darkMode: false } };
        document.body.appendChild(el);
        const first = el.shadowRoot.querySelector(lock);
        out.push([ink(el, lock), want(76, "#e1e1e1")]);
        for (const [text, keep] of [["#141414", 50], ["color(srgb .9 .9 .9)", 76], ["#212121", 50],
                ["oklch(.9 .01 200)", 76], ["lab(10 0 0)", 50], ["lab(90 0 0)", 76], ["color(display-p3 .1 .1 .1)", 50],
                ["color(srgb none none none)", 50], ["color(srgb 1e-7 .9 .9)", 76], ["oklab(.2 0 0)", 50]]) {
            wear(text);
            el.hass = { ...hass, themes: { darkMode: false } };
            await frame();
            out.push([ink(el, lock), want(keep, text)]);
        }
        const same = el.shadowRoot.querySelector(lock) === first;
        for (const [text, keep] of [["#e1e1e1", 76], ["#141414", 50]]) {
            wear(text);
            el.hass = window.mkHass({ speed: "62" });
            out.push([ink(el, ".driving b"),
                shade(`color-mix(in srgb, #e8a13a ${keep}%, ${text})`)]);
            // The compact card's windows menu stands outside the card.
            const small = document.body.appendChild(document.createElement("geely-card-compact"));
            small.setConfig({});
            small.hass = window.mkHass({ covers: { windows: "closed" } });
            small._openWindowsMenu();
            out.push([getComputedStyle(small._windowsMenu.querySelector("button")).color, want(keep, text)]);
            small.remove();
            el.hass = hass;
        }
        // A view put back on the page gets its own theme only after that.
        wear("#141414");
        await frame();
        el.remove();
        document.body.appendChild(el);
        wear("#e1e1e1");
        await frame();
        out.push([ink(el, lock), want(76, "#e1e1e1")]);
        // And the menu is on the page, whatever its card's view wears.
        const box = document.body.appendChild(document.createElement("div"));
        box.style.setProperty("--primary-text-color", "#141414");
        const inside = box.appendChild(document.createElement("geely-card-compact"));
        inside.setConfig({});
        inside.hass = window.mkHass({ covers: { windows: "closed" } });
        inside._openWindowsMenu();
        out.push([getComputedStyle(inside._windowsMenu.querySelector("button")).color, want(76, "#e1e1e1")]);
        return { out, same };
    }""")
    for shown, want in got["out"]:
        assert shown == want, got["out"]
    assert got["same"] is True, "a theme change alone redrew the card"


# ------------------------------------ #29, #30: say what the buttons really do

def test_the_rapid_buttons_say_rapid():
    """They fire the car's own Rapid Warming / Rapid Cooling presets, not a plain
    "start heating" - and labelled Heat and Cool they read as the latter. An owner
    said exactly that: "I initially thought heat just turned on heating, not rapid
    heating" (#29)."""
    probe = """[...el.shadowRoot.querySelectorAll('[data-act^="rapid"]')]
                 .map((b) => [b.dataset.act, b.textContent.replace(/\\s+/g, " ").trim(),
                              b.getAttribute("title")])"""
    for tag in CARD_TAGS:
        got = _mount(tag, probe)
        assert got, tag
        by = {a: (label, title) for a, label, title in got}
        assert by["rapidheat"][0] == "Rapid heat", (tag, by)
        assert by["rapidcool"][0] == "Rapid cool", (tag, by)
        # And the tooltip says what the preset actually does to the car.
        assert "maximum" in by["rapidheat"][1] and "seats" in by["rapidheat"][1], by
        assert "minimum" in by["rapidcool"][1] and "windows" in by["rapidcool"][1], by


def test_parking_comfort_appears_on_the_big_cards_when_the_car_has_it():
    """Asked for on #30. It belongs beside the cabin-air controls rather than the
    one-shot actions, because it keeps the cabin liveable while the car sits."""
    probe = """(() => {
        const b = el.shadowRoot.querySelector('[data-act="pcomfort"]');
        return b ? { text: b.textContent.replace(/\\s+/g, " ").trim(),
                     title: b.getAttribute("title"),
                     lit: b.classList.contains("on") } : null;
    })()"""
    for tag in ("geely-card", "geely-card-top"):
        for state in ("on", "off", "unknown"):
            got = _mount(tag, probe, parkingComfort=state)
            assert got is not None, f"{tag} has no parking comfort button"
            assert "Parking comfort" in got["text"], (tag, got)
            # Lit with the switch, which reads the car's state since #45; an
            # unknown one must not light it either.
            assert got["lit"] is (state == "on"), (tag, state, got)
            # The hint says what the switch does today: it shows the car's
            # Camping mode; the remote write has not been seen to change a
            # car (#45), so it must not promise cabin comfort on a press.
            assert "Camping mode" in got["title"], (tag, got["title"])
            assert "keeps the cabin" not in got["title"], (tag, got["title"])
            assert "does not report" not in got["title"], (tag, got["title"])


def test_no_parking_comfort_button_on_a_car_without_the_feature():
    probe = 'el.shadowRoot.querySelectorAll(\'[data-act="pcomfort"]\').length'
    assert _mount("geely-card", probe) == 0


def test_pressing_parking_comfort_toggles_the_switch():
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ parkingComfort: "unknown" });
        el.hass = hass;
        el._onAction("pcomfort");
        return hass.serviceCalls.map((c) => [c[0], c[1], c[2].entity_id]);
    }"""
    assert _evaluate(script) == [["switch", "toggle", "switch.car_parking_comfort"]]


def test_steering_wheel_heat_appears_on_the_big_cards_when_the_car_has_it():
    """Asked for on #4 after an owner confirmed rapid warming heats the wheel.
    It sits with the cabin-air controls; the tooltip says to judge it by the wheel."""
    probe = """(() => {
        const b = el.shadowRoot.querySelector('[data-act="swheel"]');
        return b ? { text: b.textContent.replace(/\\s+/g, " ").trim(),
                     title: b.getAttribute("title"),
                     lit: b.classList.contains("on") } : null;
    })()"""
    for tag in ("geely-card", "geely-card-top"):
        got = _mount(tag, probe, steeringWheelHeat="on")
        assert got is not None, f"{tag} has no steering wheel heat button"
        assert "Wheel heat" in got["text"], (tag, got)
        assert got["lit"] is True, (tag, got)   # "on" -> the button lights
        assert "Confirmed on a real" in got["title"], (tag, got["title"])


def test_no_steering_wheel_heat_button_without_the_switch():
    probe = 'el.shadowRoot.querySelectorAll(\'[data-act="swheel"]\').length'
    assert _mount("geely-card", probe) == 0


def test_pressing_steering_wheel_heat_toggles_the_switch():
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ steeringWheelHeat: "off" });
        el.hass = hass;
        el._onAction("swheel");
        return hass.serviceCalls.map((c) => [c[0], c[1], c[2].entity_id]);
    }"""
    assert _evaluate(script) == [["switch", "toggle", "switch.car_steering_wheel_heat"]]


# ------------------------- #50: which consumption the card is showing

def test_the_consumption_row_says_it_is_the_lifetime_one():
    """An owner compared this tile with their car's screen and reported the
    integration as wrong by roughly a factor of two (#50). Both numbers were
    right: the row is the average since the car was new, and a car screen
    almost always shows the current trip - a real payload has the two 48%
    apart in the same poll. An unqualified "Consumption" sitting one row from
    "Trip meter" reads as trip-scoped, which is the whole confusion."""
    got = _evaluate(r"""() => {
        const out = {};
        for (const tag of ["geely-card", "geely-card-top"]) {
          const el = document.createElement(tag);
          document.body.appendChild(el);
          el.setConfig({});
          const hass = window.mkHass({});
          hass.states["sensor.car_average_consumption"] = {
              entity_id: "sensor.car_average_consumption", state: "29.9",
              attributes: {unit_of_measurement: "kWh/100km"}};
          el.hass = hass;
          const row = [...el.shadowRoot.querySelectorAll(".row")].find(
              (r) => /29\.9/.test(r.textContent));
          out[tag] = {text: row.textContent.replace(/\s+/g, " ").trim(),
                      title: row.getAttribute("title") || ""};
          el.remove();
        }
        return out;
    }""")
    for tag, r in got.items():
        assert "Lifetime" in r["text"], (tag, r)
        assert r["text"].strip() != "Consumption29.9 kWh/100km", (tag, r)
        # The tooltip has to name where the other figure lives, or the label
        # only tells half the story.
        assert "Trip Consumption" in r["title"], (tag, r)


# ------------------- #52: each small card's head row was missing a half

def _head_line(tag, **hass_opts):
    """The single line of readings in a small card's head row."""
    return _mount(tag, """(() => {
        const sel = el.shadowRoot.querySelector(".head .temp, .head .micro");
        return sel ? sel.textContent.replace(/\\s+/g, " ").trim() : null;
    })()""", **hass_opts)


def test_the_mini_card_shows_the_battery_percentage():
    """An owner asked for it as "the most important data point for me", and they
    were right that it was missing: the mini carried the cabin reading and no
    percentage, while the compact carried the percentage and no cabin reading
    (#52). No bar is added - that part of the mini's design is untouched."""
    line = _head_line("geely-card-mini")
    assert "61%" in line, line
    assert "21° in" in line, line
    bars = _mount("geely-card-mini", "el.shadowRoot.querySelectorAll('.bar').length")
    assert bars == 0, "the mini grew a bar it is not supposed to have"


def test_the_compact_card_shows_the_cabin_temperature():
    line = _head_line("geely-card-compact")
    assert "61%" in line, line
    assert "21° in" in line, line


def test_a_missing_reading_leaves_no_stray_separator():
    """Either half can be absent - a car that has not reported a cabin temp,
    or a percentage that is unknown - and the line must not read "61% ·" with
    nothing after it."""
    for tag in ("geely-card-mini", "geely-card-compact"):
        line = _mount(tag, """(() => {
            const sel = el.shadowRoot.querySelector(".head .temp, .head .micro");
            return sel ? sel.textContent.replace(/\\s+/g, " ").trim() : null;
        })()""", noInteriorTemp=True)
        assert "·" not in line, (tag, line)
        assert line.strip().endswith("%"), (tag, line)


# Each card mounted with its _t() adding markup and an entity to the three
# readings a translation writes whole: what it made of each, and the text and
# the element count - the card's own <bdi> round a line aside - of the head's
# readings, the strip's percentage and the sync time.
_MARKED_READINGS = """(arg) => {
    const out = {};
    for (const tag of arg.tags) {
        const el = document.createElement(tag);
        document.body.appendChild(el);
        const real = el._t;
        const made = {};
        el._t = function (key, fallback, subs) {
            const text = real.call(this, key, fallback, subs);
            if (!arg.keys.includes(key)) return text;
            made[key] = text + arg.mark;
            return made[key];
        };
        el.setConfig({});
        const h = window.mkHass({ fuel: {} });
        h.states["sensor.car_last_updated"] = { entity_id: "sensor.car_last_updated",
            state: "2026-12-22T23:05:00Z", attributes: { device_class: "timestamp" } };
        el.hass = h;
        const at = (span) => span
            ? { text: span.textContent,
                elements: span.querySelectorAll(":not(bdi)").length } : null;
        out[tag] = { made,
            head: at(el.shadowRoot.querySelector(".head .micro, .head .temp")),
            pct: at(el.shadowRoot.querySelector(".pct")),
            synced: at(el.shadowRoot.querySelectorAll(".footer .micro")[1]) };
    }
    return out;
}"""


def test_a_translated_reading_is_put_on_the_page_as_text():
    """The battery and fuel line, the cabin temperature and the sync time
    are each a translation's whole string with a reading or a time put in,
    and they went into the cards' markup unescaped, while the other
    translated words went through esc(). No shipped string holds a < or an
    &, so nothing drawn changes; a translation that did would have drawn
    its markup. Each card's _t() here adds markup and an entity to those
    three strings: every place they are drawn must show it as text, once,
    with no element made of it - and an escape done twice shows a stray
    &amp; and fails too."""
    keys = ["label.battery_fuel_pct", "label.temp_in", "label.synced"]
    mark = '<i>&amp;</i>"' + "'"
    got = _evaluate(_MARKED_READINGS, arg={
        "tags": list(CARD_TAGS), "keys": keys, "mark": mark})
    lv, tmp, syn = keys
    dot = " " + chr(183) + " "
    for tag, drawn_keys in (("geely-card", [lv, syn]),
                            ("geely-card-compact", [lv, tmp]),
                            ("geely-card-top", [lv, syn]),
                            ("geely-card-mini", [tmp]),
                            ("geely-card-strip", [lv])):
        assert sorted(got[tag]["made"]) == sorted(drawn_keys), (tag, got[tag]["made"])
    made = {tag: got[tag]["made"] for tag in got}
    want = {
        ("geely-card", "head"): made["geely-card"][lv],
        ("geely-card", "synced"): made["geely-card"][syn],
        ("geely-card-compact", "head"):
            made["geely-card-compact"][lv] + dot + made["geely-card-compact"][tmp],
        ("geely-card-top", "head"): made["geely-card-top"][lv],
        ("geely-card-top", "synced"): made["geely-card-top"][syn],
        ("geely-card-mini", "head"): "61%" + dot + made["geely-card-mini"][tmp],
        ("geely-card-strip", "pct"): made["geely-card-strip"][lv],
    }
    for (tag, where), text in want.items():
        assert text.endswith(mark) and len(text) > len(mark), (tag, where, text)
        drawn = got[tag][where]
        assert drawn == {"text": text, "elements": 0}, (tag, where, drawn, text)


def test_the_compact_card_watches_what_its_head_row_prints():
    """The render is skipped when the watched signature is unchanged, so a
    value drawn but unwatched freezes on screen - the bug that froze the door
    count and the charging label on these same two cards."""
    src = _source(os.path.join(PKG, "geely-card.js"))
    compact = src[src.index("class GeelyCardCompact"):src.index("class GeelyCard extends")]
    assert '"sensor.interior_temperature"' in compact, (
        "the compact card prints the cabin temp without watching it")


# ------------------------------------------- compact header customisation ---

def test_hide_name_removes_the_title_text():
    got = _mount("geely-card-compact", """{
            withName: (el.shadowRoot.querySelector('.title')||{}).textContent
                       ? el.shadowRoot.querySelector('.title').textContent.trim() : '',
        }""")
    assert got["withName"], got  # name present by default
    got2 = _mount("geely-card-compact", """{
            title: el.shadowRoot.querySelector('.title').textContent.trim(),
            dot: !!el.shadowRoot.querySelector('.title .dot'),
        }""", cfg={"hide_name": True})
    assert got2["title"] == "", got2       # name gone
    assert got2["dot"] is False, got2      # status dot removed with the name


def test_a_numeric_prefix_still_renders_a_title():
    """YAML hands over `prefix: 2024` as a number. With no name configured and
    no device name to fall back on, _title() called .replace on it and the
    card read "Render failed"."""
    got = _evaluate("""() => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        el.setConfig({ prefix: 2024 });
        const hass = window.mkHass({});
        // The same entities under the numeric prefix, and no registry or
        // device to name the card after.
        for (const id of Object.keys(hass.states)) {
          hass.states[id.replace("car_", "2024_")] = hass.states[id];
        }
        hass.entities = {}; hass.devices = {};
        el.hass = hass;
        const t = el.shadowRoot.querySelector(".title");
        return { title: t ? t.textContent.trim() : null,
                 failed: /Render failed/.test(el.shadowRoot.textContent) };
    }""")
    assert got["failed"] is False, got
    assert got["title"] and "2024" in got["title"], got


def test_a_seat_select_whose_options_are_not_a_list_does_not_break_the_card():
    """The tap handler already checked Array.isArray; the renderer did not,
    so a numeric `options` attribute threw inside the climate panel."""
    got = _evaluate("""() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({});
        hass.states["select.car_seat_heat_driver"] = {
          entity_id: "select.car_seat_heat_driver", state: "Off",
          attributes: { options: 3 } };
        el.hass = hass;
        return /Render failed/.test(el.shadowRoot.textContent);
    }""")
    assert got is False, "a numeric `options` took the card down"


def test_the_driving_line_escapes_the_speed_unit_once():
    """The unit was escaped inside the substitution and again when the status
    line was written, so an ampersand in a unit read "&amp;" on screen."""
    probe = "el.shadowRoot.querySelector('.status').textContent.trim()"
    for tag in ("geely-card", "geely-card-top"):
        got = _mount(tag, probe, speed="63", speedUnit="km&h", engine="Running")
        assert got == "Driving · 63 km&h", (tag, got)


def test_battery_size_promotes_the_percentage_above_the_range():
    got = _mount("geely-card-compact", """{
            battpct: (el.shadowRoot.querySelector('.battpct')||{}).textContent || null,
            size: el.shadowRoot.querySelector('.battpct')
                  ? getComputedStyle(el.shadowRoot.querySelector('.battpct')).fontSize : null,
            microHasPct: /%/.test(el.shadowRoot.querySelector('.head .micro').textContent),
        }""", cfg={"battery_size": 28})
    assert got["battpct"] and "%" in got["battpct"], got
    assert got["size"] == "28px", got            # size is the configured value
    assert got["microHasPct"] is False, got      # % moved out of the small line


def test_no_battery_size_keeps_the_percentage_in_the_small_line():
    got = _mount("geely-card-compact", """{
            battpct: !!el.shadowRoot.querySelector('.battpct'),
            microHasPct: /%/.test(el.shadowRoot.querySelector('.head .micro').textContent),
        }""")
    assert got["battpct"] is False, got
    assert got["microHasPct"] is True, got


def test_show_parked_adds_a_parked_chip_beside_locked():
    got = _mount("geely-card-compact", """
            [...el.shadowRoot.querySelectorAll('.chips .chip')].map(c => c.textContent.trim())
        """, cfg={"show_parked": True})
    assert "Parked" in got and "Locked" in got, got
    # default: no standalone Parked chip while locked
    got2 = _mount("geely-card-compact", """
            [...el.shadowRoot.querySelectorAll('.chips .chip')].map(c => c.textContent.trim())
        """)
    assert "Parked" not in got2, got2


def test_the_battery_headline_carries_the_cabin_temp_beside_the_percent():
    got = _mount("geely-card-compact", """
            (el.shadowRoot.querySelector('.battpct')||{}).textContent || ''
        """, cfg={"battery_size": 24})
    assert "%" in got and "°" in got, got   # e.g. "84% · 21°"


def test_battery_bold_can_be_turned_off():
    bold = _mount("geely-card-compact", """
            getComputedStyle(el.shadowRoot.querySelector('.battpct')).fontWeight
        """, cfg={"battery_size": 24})
    assert str(bold) in ("700", "bold"), bold
    plain = _mount("geely-card-compact", """
            getComputedStyle(el.shadowRoot.querySelector('.battpct')).fontWeight
        """, cfg={"battery_size": 24, "battery_bold": False})
    assert str(plain) in ("400", "normal"), plain


# --------------------------------------------- charge_time_format option ---

_CHARGE_TIME_SCRIPT = r"""(arg) => {
    const el = document.createElement("geely-card");
    document.body.appendChild(el);
    el.setConfig(arg.cfg || {});
    const hass = window.mkHass({});
    hass.states["sensor.car_time_to_full_charge"] = {
        entity_id: "sensor.car_time_to_full_charge", state: arg.mins,
        attributes: {unit_of_measurement: "min"}};
    el.hass = hass;
    const rows = [...el.shadowRoot.querySelectorAll(".row")];
    const r = rows.find(x => /Time to full/.test(x.textContent));
    const v = r ? r.querySelector("b").textContent.trim() : null;
    el.remove();
    return v;
}"""


def test_charge_time_hours_minutes_format():
    assert _evaluate(_CHARGE_TIME_SCRIPT,
                     arg={"mins": "249", "cfg": {"charge_time_format": "hm"}}) == "4h 9m"
    # under an hour drops the hours part
    assert _evaluate(_CHARGE_TIME_SCRIPT,
                     arg={"mins": "45", "cfg": {"charge_time_format": "hm"}}) == "45m"


def test_hours_and_minutes_are_written_in_the_cards_language():
    """Time to full as `hm` and the ready chip's time left read 4h 9m in
    every language. The short forms are the browser's own (Intl, narrow
    units), closed up where it leaves a space."""
    script = r"""(langs) => langs.map((lang) => {
        const hass = window.mkHass({}), out = [];
        hass.locale = { language: lang, time_format: "24", time_zone: "local" };
        hass.states["sensor.car_charging_power"] = {
            entity_id: "sensor.car_charging_power", state: "1.7",
            attributes: { unit_of_measurement: "kW", device_class: "power" } };
        const draw = (tag, cfg, read) => {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig(cfg);
            el.hass = hass;
            out.push(read(el, el.shadowRoot));
            el.remove();
        };
        for (const mins of [249, 45]) {
            hass.states["sensor.car_time_to_full_charge"] = {
                entity_id: "sensor.car_time_to_full_charge", state: String(mins),
                attributes: { unit_of_measurement: "min" } };
            hass.states["sensor.car_charge_complete"] = {
                entity_id: "sensor.car_charge_complete", attributes: { device_class: "timestamp" },
                state: new Date(Date.now() + mins * 60000).toISOString() };
            draw("geely-card", { charge_time_format: "hm" }, (el, root) => {
                const label = el._t("row.time_to_full", "");
                return [...root.querySelectorAll(".row")].find(
                    (r) => r.querySelector("span").textContent === label).querySelector("b").textContent;
            });
            draw("geely-card-compact", { charging_countdown: true }, (el, root) =>
                root.querySelector(".chip.on").textContent.replace(/\s+/g, " ").trim());
        }
        return out;
    })"""
    want = {"en": ("4h 9m", "45m", "left"), "th": ("4ชม. 9นาที", "45นาที", ""),
            "it": ("4h 9min", "45min", "rimanenti"), "bg": ("4ч 9мин", "45мин", ""),
            "pt-BR": ("4h 9min", "45min", ""), "he": ("4 שע׳ 9 דק׳", "45 דק׳", "")}
    got = _evaluate(script, arg=list(want))
    for (lang, (long, short, after)), (row, chip, row2, chip2) in zip(want.items(), got):
        assert (row, row2) == (long, short), (lang, row, row2)
        for text, said in ((chip, long), (chip2, short)):
            assert text.endswith(f" {said} {after}".rstrip()), (lang, text)


def test_charge_time_defaults_to_minutes():
    v = _evaluate(_CHARGE_TIME_SCRIPT, arg={"mins": "249", "cfg": {}})
    assert "249" in v, v   # unchanged from today's minutes reading


# ------------------------- #61: seat/wheel heat level as a proportional fill

def test_a_seat_button_fills_in_proportion_to_its_level():
    """The level - Low/Medium/High - is what a seat button is for, so it now
    reads as a proportional background fill (#61): full at High, a third and
    two-thirds at Low/Medium, none at Off. The fraction comes from the option's
    position, so it fits whatever levels the select offers."""
    def _lvl(state):
        return _mount("geely-card", """(() => {
            const b = el.shadowRoot.querySelector('[data-act="seat_heat_driver"]');
            return { cls: b.className,
                     lvl: b.style.getPropertyValue('--lvl').trim() };
        })()""", seats={"heatDriver": state})
    # options are Off, Low, Medium, High -> fractions 0, 1/3, 2/3, 1.
    high = _lvl("High")
    assert high["lvl"] == "1", high
    assert "lvl" in high["cls"] and "on" in high["cls"], high
    low = _lvl("Low")
    assert abs(float(low["lvl"]) - 1/3) < 1e-6, low
    off = _lvl("Off")
    assert off["lvl"] in ("0", ""), off
    assert "lvl" not in off["cls"], "an off seat must not carry the fill class"


# --------------------------------- user-supplied car image + tap to expand ---

def test_a_car_image_replaces_the_drawing_and_keeps_the_state_overlay():
    """With car_image set, the card shows the owner's photo instead of the
    drawn SVG - but the live state has to survive, so the lamp/marker overlay
    is drawn on top."""
    got = _mount("geely-card", """{
            hasImg: !!el.shadowRoot.querySelector('.photo img'),
            src: (el.shadowRoot.querySelector('.photo img') || {}).getAttribute
                 ? el.shadowRoot.querySelector('.photo img').getAttribute('src') : null,
            overlay: !!el.shadowRoot.querySelector('.photo .lamps'),
            noSvgCar: !el.shadowRoot.querySelector('svg.car'),
        }""", cfg={"car_image": "/local/geely/mycar.webp"})
    assert got["hasImg"] is True, got
    assert got["src"] == "/local/geely/mycar.webp", got
    assert got["overlay"] is True, got
    assert got["noSvgCar"] is True, got


def test_without_a_car_image_the_drawn_car_is_kept():
    got = _mount("geely-card", """{
            svgCar: !!el.shadowRoot.querySelector('svg.car'),
            noPhoto: !el.shadowRoot.querySelector('.photo'),
        }""")
    assert got["svgCar"] is True, got
    assert got["noPhoto"] is True, got


# Issue #85: a car photo has to carry the same live state as the drawing.
# A 760x300 transparent SVG: the photo box then has the drawing's proportions,
# and nothing has to be fetched.
_PHOTO = ("data:image/svg+xml," +
          "%3Csvg xmlns='http://www.w3.org/2000/svg' width='760' height='300'%3E%3C/svg%3E")

_PHOTO_SCRIPT = r"""async (arg) => {
    const el = document.createElement("geely-card");
    el.style.display = "block"; el.style.width = "470px";
    document.body.appendChild(el);
    el.setConfig(arg.cfg);
    const hass = window.mkHass({});
    const put = (id, state, attrs = {}) =>
        { hass.states[id] = { entity_id: id, state, attributes: attrs }; };
    if (arg.charging) put("sensor.car_charger_connection", "Charging");
    if (arg.brake) put("binary_sensor.car_park_brake_engaged", arg.brake);
    el.hass = hass;
    const r = el.shadowRoot, cs = (n) => n ? getComputedStyle(n) : null;
    const q = (s) => r.querySelector(s);
    // The photo box takes its height from the image, so measure after it loads.
    const pimg = q(".photo img");
    if (pimg) await pimg.decode().catch(() => {});
    const out = {};
    if (q("svg.car")) {
        out.dotAnim = cs(q(".car .portdot")).animationName;
        out.glow = cs(q(".car .glow")).fill;
    }
    if (q(".photo")) {
        const port = q(".photo .lamp.port");
        out.portAnim = cs(port).animationName;
        out.portOpacity = cs(port).opacity;
        const sh = q(".photo .ground.shadow"), gl = q(".photo .ground.glow");
        out.shadow = sh ? cs(sh).backgroundColor : null;
        out.glowBg = gl ? cs(gl).backgroundColor : null;
        // The ground must sit behind the car, not over it.
        const img = q(".photo img"), b = img.getBoundingClientRect();
        const hit = r.elementFromPoint(b.left + b.width / 2, b.bottom - 2);
        out.onTopAtTyres = hit ? hit.tagName + "." + (hit.className || "") : null;
        out.imgHeight = b.height;
        // Lamps carry their key as a class; the amber markers do not, and are
        // emitted in CAR_PHOTO's order: hood, front, rear, trunk.
        out.spots = Object.fromEntries([...r.querySelectorAll(".photo .lamp")]
            .map((n) => [n.className.replace(/\b(lamp|on)\b/g, "").trim(), n.style.left]));
        ["hood", "front", "rear", "trunk"].forEach((k, i) => {
            const n = r.querySelectorAll(".photo .pind")[i];
            if (n) out.spots[k] = n.style.left;
        });
    }
    el.remove();
    return out;
}"""


def _photo(cfg=None, **state):
    return _evaluate(_PHOTO_SCRIPT,
                       arg={"cfg": {"car_image": _PHOTO, **(cfg or {})}, **state})


def _drawn(**state):
    return _evaluate(_PHOTO_SCRIPT, arg={"cfg": {}, **state})


def test_a_car_photo_lights_the_charge_port_as_steadily_as_the_drawing():
    """#85: the drawn port dot is a steady light while charging; the photo's
    throbbed on a 1.9 s loop, so the same car read differently by card art.
    Asserted against the drawing in the same test, so it is parity and not a
    pinned value."""
    drawn, photo = _drawn(charging=True), _photo(charging=True)
    assert drawn["dotAnim"] == "none", drawn
    assert photo["portAnim"] == drawn["dotAnim"], (photo, drawn)
    assert photo["portOpacity"] == "1", photo


def test_a_car_photo_keeps_the_drawings_ground_shadow_and_charge_glow():
    """#85: the drawing stands on a shadow that turns the accent colour while
    charging; the photo had neither. Both now sit behind the image - the
    element at the tyre line is still the photo, not the shadow."""
    idle, charging = _photo(), _photo(charging=True)
    assert idle["shadow"] not in (None, "rgba(0, 0, 0, 0)"), idle
    assert idle["glowBg"] == "rgba(0, 0, 0, 0)", idle
    assert charging["glowBg"] not in (None, "rgba(0, 0, 0, 0)"), charging
    assert charging["glowBg"] != idle["glowBg"], (charging, idle)
    assert (charging["onTopAtTyres"] or "").startswith("IMG"), charging
    # and the drawing itself is unchanged: glow transparent idle, lit charging
    assert _drawn()["glow"] == "rgba(0, 0, 0, 0)"
    assert _drawn(charging=True)["glow"] != "rgba(0, 0, 0, 0)"


def test_a_right_facing_car_photo_mirrors_the_default_lamp_spots():
    """#85: the default spots were measured on a car facing LEFT. On an image
    facing right - the way the drawing faces - the park-brake ember of the
    tail lamp landed on the headlights and bonnet. `car_image_facing: right`
    mirrors the defaults; spots the owner measured on their own image are
    theirs, and are not mirrored."""
    left = _photo(brake="on")["spots"]
    assert left["taillight"] == "94.3%" and left["headlight"] == "8.5%", left
    right = _photo({"car_image_facing": "right"}, brake="on")["spots"]
    assert right["taillight"] == "5.7%", right
    assert right["headlight"] == "91.5%", right
    assert right["port"] == "13.8%", right
    assert right["hood"] == "85%" and right["trunk"] == "9%", right
    own = _photo({"car_image_facing": "right",
                  "car_image_hotspots": {"taillight": [7, 40]}})["spots"]
    assert own["taillight"] == "7%", own


def test_a_malformed_hotspot_falls_back_instead_of_breaking_the_card():
    """`car_image_hotspots` went straight into a style attribute: a string
    ended the attribute and started markup, and a null threw, so the whole
    card read "Render failed". Anything that is not a pair of numbers falls
    back to the measured default."""
    got = _photo({"car_image_hotspots": {
        "taillight": ['1" onmouseover="x', 40], "hood": None, "port": 7, "front": [None, 37]}},
        brake="on")
    spots = got["spots"]
    assert spots["taillight"] == "94.3%", spots
    assert spots["hood"] == "15%", spots
    assert spots["port"] == "86.2%", spots
    assert spots["front"] == "50%", spots


def test_the_photo_only_states_are_watched_when_a_photo_is_shown():
    """_carBody reads the plug and the park brake for the photo overlay; a
    state the card draws but does not watch freezes on screen, because the
    render is skipped while the signature is unchanged. The car's own cable
    flag, Plugged In (reported), is watched only with a photo (#129). The park
    brake is watched by every card, since the driving lock reads it too (#72)."""
    got = _evaluate(r"""() => {
        const out = {};
        for (const [tag, cfg] of [["geely-card", {car_image: "x.webp"}],
                                  ["geely-card-compact", {car_image: "x.webp"}],
                                  ["geely-card", {}]]) {
            for (const name of ["plugged_in_reported", "park_brake_engaged"]) {
                const el = document.createElement(tag);
                document.body.appendChild(el);
                el.setConfig(cfg);
                const hass = window.mkHass({});
                const eid = `binary_sensor.car_${name}`;
                hass.states[eid] = { entity_id: eid, state: "on", attributes: {} };
                el.hass = hass;
                const before = el._signature(hass);
                hass.states[eid].state = "off";
                out[`${tag}${cfg.car_image ? "+photo" : ""}:${name}`] =
                    before !== el._signature(hass);
                el.remove();
            }
        }
        return out;
    }""")
    assert got == {"geely-card+photo:plugged_in_reported": True,
                   "geely-card+photo:park_brake_engaged": True,
                   "geely-card-compact+photo:plugged_in_reported": True,
                   "geely-card-compact+photo:park_brake_engaged": True,
                   # a drawn card keeps its signature for the plug flag
                   "geely-card:plugged_in_reported": False,
                   "geely-card:park_brake_engaged": True}, got


def test_a_car_photo_glows_its_port_by_the_cars_own_cable_flag():
    """The photo overlay read a plug entity no version creates any more. On an
    E2 whose wallbox a relay switches off, Charger Plug reads unplugged with
    the cable in while Plugged In (reported) says plugged (#129): the port
    glows by either, and a change of the flag alone redraws the photo."""
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ car_image: "x.webp" });
        const put = (suffix, state) => {
            const h = window.mkHass({});
            const id = `binary_sensor.car_${suffix}`;
            h.states[id] = { entity_id: id, state, attributes: {} };
            return h;
        };
        const cls = () => el.shadowRoot.querySelector(".photo").className.split(/\s+/);
        el.hass = put("plugged_in_reported", "off");
        const off = cls();
        el.hass = put("plugged_in_reported", "on");
        const on = cls();
        el.hass = put("charger_plug", "on");
        const byPlug = cls();
        el.remove();
        return { off, on, byPlug };
    }""")
    assert "plugged" not in got["off"], got
    assert "plugged" in got["on"], got
    assert "plugged" in got["byPlug"], got


def test_a_renamed_cable_flag_still_lights_the_photos_port():
    """A renamed entity is found only through the card's suffix list, as the
    park brake's had to be (#72); the cable flag was missing from it (#129)."""
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({ car_image: "x.webp" });
        const hass = window.mkHass({});
        const eid = "binary_sensor.my_ex5_plugged_in_reported";
        hass.states[eid] = { entity_id: eid, state: "on", attributes: {} };
        hass.entities[eid] = { platform: "geely_connect", device_id: "d" };
        el.hass = hass;
        const out = { resolved: el._eid("binary_sensor", "plugged_in_reported"),
                      plugged: el.shadowRoot.querySelector(".photo").classList.contains("plugged") };
        el.remove();
        return out;
    }""")
    assert got == {"resolved": "binary_sensor.my_ex5_plugged_in_reported",
                   "plugged": True}, got


def test_a_tap_on_wheel_heat_or_a_charging_button_shows_without_waiting_for_a_poll():
    """The full and top cards draw the Wheel heat button and the compact card
    can draw a Charging button, but none of them watched the switch behind it,
    so the state written after a tap showed only at the next poll."""
    got = _evaluate(r"""() => {
        const out = {};
        for (const tag of ["geely-card", "geely-card-top"]) {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig({});
            const lit = () => el.shadowRoot.querySelector('[data-act="swheel"]').classList.contains("on");
            el.hass = window.mkHass({ steeringWheelHeat: "off" });
            const before = lit();
            el.hass = window.mkHass({ steeringWheelHeat: "on" });
            out[tag] = [before, lit()];
            el.remove();
        }
        for (const name of ["charging", "Charging"]) {
            const c = document.createElement("geely-card-compact");
            document.body.appendChild(c);
            c.setConfig({ buttons: ["lock", name] });
            const word = () => c.shadowRoot.querySelector('[data-act="charging_sw"]').textContent.trim();
            c.hass = window.mkHass({ charging: "off" });
            const start = word();
            c.hass = window.mkHass({ charging: "on" });
            out[`compact:${name}`] = [start, word()];
            c.remove();
        }
        return out;
    }""")
    assert got["geely-card"] == [False, True], got
    assert got["geely-card-top"] == [False, True], got
    assert got["compact:charging"] == ["Start charging", "Stop charging"], got
    assert got["compact:Charging"] == ["Start charging", "Stop charging"], got


def test_a_change_inside_a_cover_redraws_the_card():
    """The windows cover stays "open" while a second window opens or one goes
    further down, so a card that compared its state alone kept drawing the
    first window and the old percentage until something else changed. The
    full and compact cards did not watch the cover at all."""
    got = _evaluate(r"""() => {
        const mount = (tag) => {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig({});
            return el;
        };
        const top = mount("geely-card-top");
        top.hass = window.mkHass({ covers: { windows: "open", openWindows: ["driver"] } });
        top.hass = window.mkHass({ covers: { windows: "open", openWindows: ["driver", "rear_right"] } });
        const wins = [...top.shadowRoot.querySelectorAll(".cartop .win.open")]
            .map((w) => w.closest(".door").classList[1]).sort();
        const full = mount("geely-card");
        const pct = () => [...full.shadowRoot.querySelectorAll(".cpair span")]
            .map((s) => s.textContent.trim()).filter((s) => s.startsWith("Windows"));
        full.hass = window.mkHass({ covers: { windows: "open", windowsPos: 20 } });
        const before = pct();
        full.hass = window.mkHass({ covers: { windows: "open", windowsPos: 60 } });
        const after = pct();
        const compact = mount("geely-card-compact");
        const chip = () => {
            const c = compact.shadowRoot.querySelector('[data-act="windows_menu"]');
            return c ? c.textContent.trim() : null;
        };
        compact.hass = window.mkHass({ covers: { windows: "open", windowsPos: 20 } });
        const chipBefore = chip();
        compact.hass = window.mkHass({ covers: { windows: "open", windowsPos: 60 } });
        const chipAfter = chip();
        top.remove(); full.remove(); compact.remove();
        return { wins, before, after, chipBefore, chipAfter };
    }""")
    assert got["wins"] == ["fl", "rr"], got
    assert got["before"] == ["Windows 20%"] and got["after"] == ["Windows 60%"], got
    assert got["chipBefore"] == "Windows 20%" and got["chipAfter"] == "Windows 60%", got


def test_the_summary_card_makes_the_car_a_button_that_opens_the_full_card():
    """Tapping the car on the compact card opens the full card in a modal
    appended to document.body (so it centres against the viewport, not a
    transformed dashboard ancestor)."""
    got = _mount("geely-card-compact", """(() => {
            const wrap = el.shadowRoot.querySelector('.carwrap.expandable');
            if (!wrap) return { wrap: false };
            wrap.click();
            const dlg = document.querySelector('dialog.geely-expand');
            return {
                wrap: true,
                role: wrap.getAttribute('role'),
                dialogInBody: !!dlg && dlg.parentElement === document.body,
                open: !!dlg && dlg.open,
                hasFullCard: !!(dlg && dlg.querySelector('geely-card')),
            };
        })()""")
    assert got["wrap"] is True, got
    assert got["role"] == "button", got
    assert got["dialogInBody"] is True, got
    assert got["open"] is True, got
    assert got["hasFullCard"] is True, got


# ----------------------------------- #68/#70: the card speaks the UI language

def _mount_lang(tag, probe, lang, *, cfg=None, **hass_opts):
    """Mount a card whose fake hass carries a frontend language, so the card's
    own string table (bundled in the JS - translations/*.json can't reach a
    Lovelace card, #68) is exercised. `probe` is JS with `el` in scope."""
    script = f"""() => {{
        const el = document.createElement({json.dumps(tag)});
        document.body.appendChild(el);
        el.setConfig({json.dumps(cfg or {})});
        const h = window.mkHass({json.dumps(hass_opts)});
        h.locale = {{ language: {json.dumps(lang)} }};
        el.hass = h;
        return ({probe});
    }}"""
    return _evaluate(script)


def test_the_card_localizes_its_labels_to_the_frontend_language():
    """A Thai frontend gets Thai buttons, and an unknown language falls back to
    English - the point of #68, since hass.localize() never reaches a card, so a
    label can only follow hass.locale.language if the card carries the strings
    itself. The Lock button label is the probe; the region suffix (th-TH) must
    resolve the same as the bare language: Home Assistant offers Portuguese as
    pt and as pt-BR, and one table serves both."""
    lbl = '''el.shadowRoot.querySelector('[data-act="lock"] span').textContent'''
    en = _mount_lang("geely-card", lbl, "en")
    th = _mount_lang("geely-card", lbl, "th")
    th_region = _mount_lang("geely-card", lbl, "th-TH")   # suffix ignored
    pt, pt_br = (_mount_lang("geely-card", lbl, lang) for lang in ("pt", "pt-BR"))
    unknown = _mount_lang("geely-card", lbl, "zz")         # -> English
    assert en == "Lock", en
    assert th and th != "Lock", ("th did not localize", th)
    assert not th.isascii(), ("th is not the Thai string", th)
    assert th_region == th, ("the region suffix was not stripped", th_region, th)
    assert pt == pt_br == "Travar", (pt, pt_br)
    assert unknown == "Lock", ("an unknown language did not fall back", unknown)


def test_a_missing_translation_key_falls_through_to_the_coded_default():
    """_t() resolves STR[lang] -> STR.en -> the coded English passed at the call
    site, so a gap in any dictionary shows the English default rather than a
    blank label or a raw key name leaking to the user."""
    got = _mount_lang("geely-card",
                      '''el._t("no.such.key", "Coded Default")''', "th")
    assert got == "Coded Default", got


def test_every_shipped_language_covers_the_english_key_set():
    """The fallback hides a gap, which is exactly why a gap needs catching here:
    a language missing a key renders English inside an otherwise translated
    card, and nobody who does not read that language will notice. Also pins the
    `{token}` placeholders, since a translation that drops one silently loses
    the number it was carrying (`{batt}% - {fuel}% fuel`)."""
    # The table is a module-scope constant, so this reads the shipped source
    # rather than the DOM - no browser needed for a structural invariant.
    import re
    src = _source(CARD)
    body = src[src.index("const STR"):]
    langs = re.findall(r"\n    ([a-z]{2}): \{", body)
    assert "en" in langs and len(langs) > 1, langs

    def block(lang):
        start = body.index("\n    %s: {" % lang)
        i = body.index("{", start)
        depth = 0
        for j in range(i, len(body)):
            if body[j] == "{":
                depth += 1
            elif body[j] == "}":
                depth -= 1
                if depth == 0:
                    return body[i:j + 1]
        raise AssertionError("unterminated dictionary for " + lang)

    pair = re.compile(r'"([^"]+)"\s*:\s*"((?:[^"\\]|\\.)*)"')
    tok = re.compile(r"\{(\w+)\}")
    dicts = {lang: dict(pair.findall(block(lang))) for lang in langs}
    english = dicts["en"]
    assert len(english) > 50, len(english)
    for lang, table in dicts.items():
        if lang == "en":
            continue
        missing = sorted(set(english) - set(table))
        assert not missing, f"{lang} is missing {len(missing)} key(s): {missing}"
        unknown = sorted(set(table) - set(english))
        assert not unknown, f"{lang} defines keys English does not: {unknown}"
        for key, text in table.items():
            assert text.strip(), f"{lang}.{key} is empty"
            # A translation may DROP a placeholder - Thai needs no {plural} -
            # but inventing one it never receives renders the braces literally.
            invented = set(tok.findall(text)) - set(tok.findall(english[key]))
            assert not invented, (
                f"{lang}.{key} uses {sorted(invented)}, which the card never "
                f"substitutes: {text!r}")
            # {plural} is fed the English letter "s" (or ""), so any language
            # that does not pluralise by appending an s renders nonsense with
            # it - the Italian draft read "1 apertur aperte" / "2 aperturs
            # aperte". Translations phrase around the count instead.
            assert "plural" not in tok.findall(text), (
                f"{lang}.{key} uses {{plural}}, which is substituted with the "
                f"English \"s\" - reword so the string works for any count: "
                f"{text!r}")


# --------------------------- a narrow card keeps its buttons inside the card

# Each action row against the card's content edge: whether the row went snug
# or tight, the buttons whose right edge ends past that edge, and the labels
# whose text is cut, each with how it is cut (overflow-x, text-overflow) and
# its letter spacing.
_ROW_FIT = """((el) => {
    const shell = el.shadowRoot.querySelector(".shell");
    const edge = shell.getBoundingClientRect().right
        - parseFloat(getComputedStyle(shell).paddingRight);
    return [...el.shadowRoot.querySelectorAll(".actions")].map((row) => ({
        snug: row.classList.contains("snug"),
        tight: row.classList.contains("tight"),
        past: [...row.querySelectorAll("[data-act]")]
            .map((b) => [b.dataset.act, Math.round(b.getBoundingClientRect().right - edge)])
            .filter(([, out]) => out > 1),
        cut: [...row.querySelectorAll("[data-act] span")]
            .filter((s) => getComputedStyle(s).display !== "none"
                && s.scrollWidth > s.clientWidth + 1)
            .map((s) => {
                const cs = getComputedStyle(s);
                return [s.textContent.trim(), cs.overflowX, cs.textOverflow, cs.letterSpacing];
            }),
    }));
})"""


def _mount_wide(tag, width, lang, probe):
    """Mount a card `width` pixels wide, in `lang`, sized before its first
    drawing. `probe` is JavaScript with `el` and `frames(n)` - a promise that
    resolves n animation frames later - in scope."""
    script = f"""async () => {{
        const frames = (n) => new Promise((done) => {{
            const step = (k) => k ? requestAnimationFrame(() => step(k - 1)) : done();
            step(n);
        }});
        const el = document.createElement({json.dumps(tag)});
        el.style.display = "block";
        el.style.width = "{int(width)}px";
        document.body.style.margin = "0";
        document.body.appendChild(el);
        el.setConfig({{}});
        const h = window.mkHass({{}});
        h.locale = {{ language: {json.dumps(lang)} }};
        el.hass = h;
        return ({probe});
    }}"""
    return _evaluate(script)


def test_a_row_too_wide_for_the_card_keeps_every_button_inside_it():
    """The full and top cards set their buttons four to a row and the compact
    card in one row, and a column grows to hold its label's longest word. In
    Italian on a card 260px wide the words no longer fit side by side, even
    with their letters set closer, and the row ran past the card's edge,
    where the card's overflow cut its last buttons off - the compact card's
    Defrost and Trunk entirely. The compact card's row goes in two first; then
    such a row goes tight: equal columns, and a
    label too long for its button gives up its letter spacing and ends in an
    ellipsis, cut at the button's edge. 260px leaves room for a font
    narrower than Arial: with Calibri the full card's Italian row goes tight
    only below 284px."""
    for tag, width in (("geely-card", 260), ("geely-card-top", 260), ("geely-card-compact", 215)):
        rows = _mount_wide(tag, width, "it", _ROW_FIT + "(el)")
        assert rows, (tag, "no action row")
        for row in rows:
            assert row["past"] == [], (tag, "buttons past the card's edge", row)
            assert row["tight"], (tag, row)
            # Italian that narrow always has a label to shorten; without one the
            # case would no longer show how a cut label ends.
            assert row["cut"], (tag, row)
            # A letter spacing of 0 reads back as "normal" in Chromium.
            for text, overflow, end, spacing in row["cut"]:
                assert (overflow, end) == ("clip", "ellipsis"), (tag, text, row)
                assert spacing in ("normal", "0px"), (tag, text, row)


def test_a_row_that_fits_is_left_as_it_was():
    """Snug or tight only when a row does not fit: at 900px every shipped
    language fits, so no row changes and no label is cut - a long word keeps
    the room its column takes from the others."""
    probe = """(() => {
        const got = {};
        for (const tag of ["geely-card", "geely-card-top", "geely-card-compact"]) {
            for (const lang of ["en", "th", "it", "bg", "pt", "he"]) {
                const card = document.createElement(tag);
                card.style.display = "block";
                card.style.width = "900px";
                document.body.appendChild(card);
                card.setConfig({});
                const h = window.mkHass({});
                h.locale = { language: lang };
                card.hass = h;
                got[tag + " " + lang] = (%s)(card);
                card.remove();
            }
        }
        return got;
    })()""" % _ROW_FIT
    got = _mount_wide("geely-card", 900, "en", probe)
    assert len(got) == 18, got
    for name, rows in got.items():
        assert rows, (name, "no action row")
        for row in rows:
            assert not (row["snug"] or row["tight"] or row["past"] or row["cut"]), (name, row)


# Each grid of readings with a row in it: whether it went to one column, its
# column count, how far its rows run past it, its first label, and how each
# value too long for its row is cut (its text-overflow).
_GRID_FIT = """((el) => [...el.shadowRoot.querySelectorAll(".grid")]
    .filter((g) => g.querySelector(".row"))
    .map((g) => ({
        single: g.classList.contains("single"),
        columns: getComputedStyle(g).gridTemplateColumns.split(" ").length,
        over: Math.round(g.scrollWidth - g.clientWidth),
        first: g.querySelector(".row span").textContent.trim(),
        cut: [...g.querySelectorAll(".row b")]
            .filter((b) => b.scrollWidth > b.clientWidth + 1)
            .map((b) => getComputedStyle(b).textOverflow),
    })))"""

# A charging section: the charger's state, the power and the schedule. A
# charger named at length stands in for a long reading: Times New Roman,
# Arial and Verdana fit it beside another reading on a card 900px wide,
# and Courier New does not.
_LONG_CHARGER = ("Connected to the charger in the garage behind the house,"
                 " bay four of six, by the door")
_CHARGING_SECTION = """(h, charger) => {
    const put = (id, state, attributes) => {
        h.states[id] = { entity_id: id, state, attributes: attributes || {} };
    };
    put("sensor.car_charger_connection", charger);
    put("sensor.car_charging_power", "11.2",
        { unit_of_measurement: "kW", device_class: "power" });
    put("sensor.car_time_to_full_charge", "249", { unit_of_measurement: "min" });
    put("sensor.car_range_at_full_charge", "410", { unit_of_measurement: "km" });
    put("switch.car_scheduled_charging", "off");
    put("time.car_scheduled_charging_start", "22:00:00");
    put("time.car_scheduled_charging_end", "06:00:00");
    return h;
}"""


def test_a_grid_of_readings_too_wide_for_two_columns_goes_to_one():
    """The full and top cards set their readings two to a row on a card
    wider than about 420px, and a column takes from the other the room its
    widest reading needs. Past that the readings ran into the card's
    padding and beyond its edge, where the card's overflow cut them - in
    Chromium with Arial, the Italian charging rows on a card 425 to 450px
    wide. Such a grid goes to one column, as a narrower card's does: on a
    card narrowed from 900 to 500px in 20px steps no row runs past a grid
    at any step, the charging grid goes from two columns to one and stays
    there, and the trip grid below it, which fits, keeps two; back at
    900px the charging grid has two again. A long reading in the trip grid
    puts that grid in one column too, and a reading longer than the one
    column is wide ends in an ellipsis there, as in a narrower card's
    column."""
    probe = """(async () => {
        const fitOf = (card) => (%s)(card);
        const charging = %s;
        const out = {};
        el.remove();
        for (const tag of ["geely-card", "geely-card-top"]) {
            const card = document.createElement(tag);
            card.style.display = "block";
            card.style.width = "900px";
            document.body.appendChild(card);
            card.setConfig({});
            card.hass = charging(window.mkHass({}), %s);
            await frames(3);
            // Each width measured three frames after it is set: the card
            // measures its grids a frame after its size changes.
            const got = { sweep: [] };
            for (let w = 900; w >= 500; w -= 20) {
                card.style.width = w + "px";
                await frames(3);
                got.sweep.push([w, fitOf(card)]);
            }
            card.style.width = "900px";
            await frames(3);
            got.wide = fitOf(card);
            // A long reading in the trip grid as well, on the narrow card.
            card.style.width = "500px";
            const h = charging(window.mkHass({}), %s);
            h.states["sensor.car_trip_meter"] = {
                entity_id: "sensor.car_trip_meter", state: %s, attributes: {} };
            card.hass = h;
            await frames(3);
            got.tripLong = fitOf(card);
            // Longer than one column is wide: the reading ends in an
            // ellipsis inside the card, as in a narrower card's column.
            card.hass = charging(window.mkHass({}), %s);
            got.longer = fitOf(card);
            out[tag] = got;
            card.remove();
        }
        return out;
    })()""" % (_GRID_FIT, _CHARGING_SECTION, json.dumps(_LONG_CHARGER),
                 json.dumps(_LONG_CHARGER), json.dumps(_LONG_CHARGER),
                 json.dumps(" ".join([_LONG_CHARGER] * 3)))
    got = _mount_wide("geely-card", 900, "en", probe)
    assert set(got) == {"geely-card", "geely-card-top"}, got
    for tag, steps in got.items():
        sweep = steps.pop("sweep")
        assert [w for w, _ in sweep] == list(range(900, 499, -20)), (tag, sweep)
        single = []
        for w, grids in [*sweep, *steps.items()]:
            # The charging grid first; no grid's rows run past it.
            assert [g["first"] for g in grids][:1] == ["Charger"], (tag, w, grids)
            assert len(grids) >= 2, (tag, w, grids)
            for g in grids:
                assert g["over"] <= 1, (tag, w, "rows past the grid", g)
                assert g["columns"] == (1 if g["single"] else 2), (tag, w, g)
        for w, grids in sweep:
            # The trip grid, which fits, keeps two columns throughout.
            assert [g["single"] for g in grids[1:]] == [False] * (len(grids) - 1), (tag, w, grids)
            single.append(grids[0]["single"])
        # Two columns at 900px, one at 500px, and one from where it went.
        assert single[0] is False and single[-1] is True, (tag, single)
        assert single == sorted(single), (tag, single)
        assert [g["single"] for g in steps["wide"]] == [False] * len(steps["wide"]), (tag, steps)
        trip = [g for g in steps["tripLong"] if g["first"] == "Trip meter"]
        assert [(g["single"], g["columns"]) for g in trip] == [(True, 1)], (tag, steps)
        assert steps["tripLong"][0]["single"] is True, (tag, steps)
        assert steps["longer"][0]["single"] is True, (tag, steps)
        assert steps["longer"][0]["cut"] == ["ellipsis"], (tag, steps)


def test_a_grid_of_readings_that_fits_keeps_two_columns():
    """One column only when two do not fit: at 900px a charging section
    and the trip grid fit two to a row in every shipped language, so no
    grid changes."""
    probe = """(() => {
        const got = {};
        const charging = %s;
        el.remove();
        for (const tag of ["geely-card", "geely-card-top"]) {
            for (const lang of ["en", "th", "it", "bg", "pt", "he"]) {
                const card = document.createElement(tag);
                card.style.display = "block";
                card.style.width = "900px";
                document.body.appendChild(card);
                card.setConfig({});
                const h = charging(window.mkHass({}), "Connected");
                h.locale = { language: lang };
                card.hass = h;
                got[tag + " " + lang] = (%s)(card);
                card.remove();
            }
        }
        return got;
    })()""" % (_CHARGING_SECTION, _GRID_FIT)
    got = _mount_wide("geely-card", 900, "en", probe)
    assert len(got) == 12, got
    for name, grids in got.items():
        assert len(grids) >= 2, (name, grids)
        for g in grids:
            assert (g["single"], g["columns"], g["over"] <= 1) == (False, 2, True), (name, g)


def test_the_row_is_measured_again_when_the_card_s_size_changes():
    """A card's size changes without a drawing - a window resized, a sections
    view's column grown or shrunk - and its row follows within a few frames:
    tight when the card narrows, as it was when it widens, and the same after
    the card is moved, which takes it off the page and back."""
    probe = """(async () => {
        const fit = () => (%s)(el);
        const until = async (ok) => {
            for (let i = 0; i < 30; i++) {
                if (ok(fit())) return true;
                await frames(1);
            }
            return fit();
        };
        const tight = (rows) => rows.length > 0 && rows.every((r) => r.tight && !r.past.length);
        const loose = (rows) => rows.length > 0
            && rows.every((r) => !r.snug && !r.tight && !r.cut.length);
        const out = { wide: loose(fit()) };
        el.style.width = "280px";
        out.narrowed = await until(tight);
        el.style.width = "900px";
        out.widened = await until(loose);
        el.remove();
        document.body.appendChild(el);
        el.style.width = "280px";
        out.movedAndNarrowed = await until(tight);
        return out;
    })()""" % _ROW_FIT
    got = _mount_wide("geely-card-compact", 900, "it", probe)
    assert got == {"wide": True, "narrowed": True, "widened": True,
                   "movedAndNarrowed": True}, got


def test_resizing_a_card_reports_no_resize_observer_loop():
    """The row is measured again a frame after a resize, not inside the
    observer's callback: a change of fit there that changes the card's
    height - the size the observer watches - makes Chromium report
    "ResizeObserver loop completed with undelivered notifications" as a
    window error, an event rather than an exception, so a page-error
    listener does not see it. Whether a change of fit changes the height
    depends on how the labels wrap, and so on the font - the strip's line
    is drawn not to change it at all: the case gives a fitted row - the
    strip's line too - extra height, so that every change of fit changes
    it."""
    probe = """(async () => {
        const errors = [];
        window.addEventListener("error", (e) => errors.push(String(e.message)));
        el.remove();
        for (const tag of ["geely-card", "geely-card-top", "geely-card-compact",
                           "geely-card-strip"]) {
            for (const lang of ["en", "it"]) {
                const card = document.createElement(tag);
                card.style.display = "block";
                card.style.width = "900px";
                document.body.appendChild(card);
                card.setConfig({});
                const h = window.mkHass({});
                h.locale = { language: lang };
                card.hass = h;
                const taller = document.createElement("style");
                taller.textContent = ".actions.snug, .actions.tight, .rowline.snug,"
                    + " .rowline.tight, .rowline.tighter { padding-bottom: 24px; }";
                card.shadowRoot.appendChild(taller);
                await frames(2);
                for (const w of [280, 900, 300, 520, 260, 900]) {
                    card.style.width = w + "px";
                    await frames(4);
                }
                card.remove();
            }
        }
        return errors;
    })()"""
    assert _mount_wide("geely-card-compact", 900, "it", probe) == []


def test_a_card_off_the_page_stops_measuring_its_row():
    """Taken off the page for good, a card no longer measures its row: the
    browser reports the removed card's size going to nothing, and a card still
    watching would measure it a frame later."""
    probe = """(async () => {
        await frames(3);
        let calls = 0;
        el._fitActions = () => { calls += 1; };
        el.remove();
        await frames(5);
        return calls;
    })()"""
    assert _mount_wide("geely-card-compact", 900, "it", probe) == 0


def test_a_row_sets_its_letters_closer_before_it_cuts_a_label():
    """Narrowed a few pixels at a time, a row first stays as it was, then sets
    its labels' letters closer (snug), and only when that is not enough goes
    tight - never back the other way. Snug cuts no label. It covers the
    widths where the row ran into the card's padding with every label whole,
    which going tight at once cut - in English as in Italian and Bulgarian.
    At no width does a button end more than 2px past the card's content edge
    (the measure's leeway of a pixel, and rounding), inside its padding."""
    probe = """(() => {
        const got = {};
        el.remove();
        for (const tag of ["geely-card", "geely-card-top", "geely-card-compact"]) {
            for (const lang of ["en", "it", "bg", "th", "pt", "he"]) {
                const card = document.createElement(tag);
                card.style.display = "block";
                card.style.width = "800px";
                document.body.appendChild(card);
                card.setConfig({});
                const h = window.mkHass({});
                h.locale = { language: lang };
                card.hass = h;
                const shell = card.shadowRoot.querySelector(".shell");
                const rows = [...card.shadowRoot.querySelectorAll(".actions")];
                const seen = rows.map(() => []);
                const faults = [];
                for (let w = 800; w >= 180; w -= 3) {
                    card.style.width = w + "px";
                    card._fitActions();
                    const edge = shell.getBoundingClientRect().right
                        - parseFloat(getComputedStyle(shell).paddingRight);
                    rows.forEach((row, i) => {
                        const state = ["tight", "close", "half", "snug"]
                            .find((step) => row.classList.contains(step)) || "loose";
                        if (seen[i][seen[i].length - 1] !== state) seen[i].push(state);
                        const out = Math.max(...[...row.querySelectorAll("[data-act]")]
                            .map((b) => b.getBoundingClientRect().right - edge));
                        if (out > 2) faults.push([w, i, state, "past", Math.round(out)]);
                        const cut = [...row.querySelectorAll("[data-act] span")]
                            .filter((s) => s.scrollWidth > s.clientWidth + 1).length;
                        if (cut && state !== "tight") faults.push([w, i, state, "cut", cut]);
                    });
                }
                got[tag + " " + lang] = { seen, faults };
                card.remove();
            }
        }
        return got;
    })()"""
    got = _mount_wide("geely-card-compact", 800, "en", probe)
    assert len(got) == 18, got
    order = ["loose", "snug", "half", "close", "tight"]
    for name, found in got.items():
        assert found["seen"], (name, "no action row")
        assert found["faults"] == [], (name, found)
        for seen in found["seen"]:
            assert seen == sorted(set(seen), key=order.index), (name, seen)
            # The full and top cards' rows are four to a line as it is. Thai and
            # Hebrew words need no more than the compact card's second line.
            if "compact" not in name:
                assert seen == ["loose", "snug", "tight"], (name, seen)
            elif name.endswith((" th", " he")):
                assert seen[-1] == "half", (name, seen)
            else:
                assert seen == order, (name, seen)


def test_a_card_drawn_before_it_is_put_on_the_page_fits_its_row_at_once():
    """Home Assistant draws a card before it puts it on the page, where the
    row cannot be measured. It is measured as the card goes on, so the first
    frame painted already has it fitted - not the frame after the browser
    reports the card's size."""
    got = _evaluate("""() => {
        document.body.style.margin = "0";
        const box = document.createElement("div");
        box.style.width = "280px";
        document.body.appendChild(box);
        const el = document.createElement("geely-card-compact");
        el.style.display = "block";
        el.setConfig({});
        const h = window.mkHass({});
        h.locale = { language: "it" };
        el.hass = h;
        const drawn = el.shadowRoot.querySelectorAll(".actions").length;
        box.appendChild(el);
        return { drawn, rows: (%s)(el) };
    }""" % _ROW_FIT)
    assert got["drawn"] and got["rows"], got
    for row in got["rows"]:
        assert row["tight"] and row["past"] == [], got


def test_a_hidden_card_keeps_its_row_s_fit():
    """Hidden by display: none - as the pop-up's card is while its dialog is
    closed - a card's row is not laid out and is not measured, so it keeps
    its fit: shown again at the same width it is right from the first frame,
    rather than running past the edge until the resize is measured."""
    probe = """(async () => {
        await frames(3);
        const before = (%s)(el);
        el.style.display = "none";
        await frames(5);
        el.style.display = "block";
        return { before, shown: (%s)(el) };
    })()""" % (_ROW_FIT, _ROW_FIT)
    got = _mount_wide("geely-card-compact", 280, "it", probe)
    for key in ("before", "shown"):
        assert got[key], got
        for row in got[key]:
            assert row["tight"] and row["past"] == [], (key, got)


def test_the_pop_ups_read_from_the_card_s_side():
    """In a page as Home Assistant makes it: `rtl` in document.dir and on its own
    element, and a rule of its own that keeps the document, and so whatever is put
    on the body, from left to right. There the pop-up of a Hebrew card and its
    windows menu came out laid out from the left. It follows a change of the
    profile's language, though the pop-up is made once."""
    got = _evaluate("""() => {
        const rule = document.createElement("style");
        rule.textContent = "html { direction: ltr; }";
        document.head.append(rule);
        const ha = document.createElement("div"), el = document.createElement("geely-card-compact"), out = [];
        document.body.append(ha);
        ha.append(el);
        el.setConfig({});
        for (const [language, dir] of [["he", "rtl"], ["en", "ltr"], ["he", "rtl"]]) {
            document.dir = dir;
            ha.style.direction = dir;
            const hass = window.mkHass({ covers: { windows: "closed" } });
            hass.locale = { language };
            el.hass = hass;
            el._openFullCard();
            const row = el._expandCard.shadowRoot.querySelector(".actions"), at = (n) => n.getBoundingClientRect().left;
            const first = at(row.children[0]) < at(row.children[1]) ? "left" : "right";
            el._expandDialog.close();
            el._openWindowsMenu();
            out.push([getComputedStyle(document.body).direction, first, getComputedStyle(el._windowsMenu).direction]);
            el._windowsMenu.close();
        }
        return out;
    }""")
    assert got == [["ltr", "right", "rtl"], ["ltr", "left", "ltr"], ["ltr", "right", "rtl"]], got


def test_the_pop_up_fits_its_row_as_it_opens():
    """The pop-up's card is drawn, or last measured, while its dialog is
    closed. Its row is measured as the dialog shows, so on a narrow phone the
    pop-up's first frame has it fitted. Here the dialog opens once at its
    usual width, where the Italian row fits, and again 260px wide."""
    probe = """(async () => {
        el._openFullCard();
        const dlg = el._expandDialog;
        const first = (%s)(el._expandCard);
        dlg.close();
        dlg.style.width = "260px";
        await frames(3);
        el._openFullCard();
        const narrow = (%s)(el._expandCard);
        dlg.close();
        return { first, narrow };
    })()""" % (_ROW_FIT, _ROW_FIT)
    got = _mount_wide("geely-card", 900, "it", probe)
    assert got["first"] and got["narrow"], got
    for row in got["first"]:
        assert not (row["snug"] or row["tight"] or row["past"]), got
    for row in got["narrow"]:
        assert row["tight"] and row["past"] == [], got


# ------------------------------- the strip keeps its range clear of its buttons

# The strip's line at its present width: its fit (the step it took), and in px
# how far the range line's text - what of it has a width - reaches past the
# first button's left edge (`under` - above 0 it is drawn under a button, and
# at -10 it stands the line's 10px gap clear of it) and how far the last
# button reaches past the card's content edge (`past`); the status line's
# width, whether the percentages show, the narrowest and the widest button,
# how far each button's left edge is from the content edge, the gap between
# the range line's box and the first button and the gaps between the buttons,
# the card's height, whether the button row took a fit of its own, and the
# width of the range line's text and of the status line's.
_STRIP_LINE = """((el) => {
    const q = (s) => el.shadowRoot.querySelector(s);
    const line = q(".rowline"), top = q(".topline"), shell = q(".shell");
    const btns = [...el.shadowRoot.querySelectorAll(".actions .act")]
        .map((b) => b.getBoundingClientRect());
    const shown = [...top.children].map((c) => c.getBoundingClientRect())
        .filter((r) => r.width > 0);
    const text = Math.max(...shown.map((r) => r.right));
    const cs = getComputedStyle(shell);
    const edge = shell.getBoundingClientRect().right
        - parseFloat(cs.borderRightWidth) - parseFloat(cs.paddingRight);
    const row = q(".actions");
    const words = document.createRange();
    words.selectNodeContents(q(".status"));
    return {
        state: ["tighter", "tight", "snug"].find((c) => line.classList.contains(c)) || "loose",
        under: Math.round(text - Math.min(...btns.map((b) => b.left))),
        past: Math.round(Math.max(...btns.map((b) => b.right)) - edge),
        status: Math.round(q(".status").getBoundingClientRect().width),
        pct: q(".pct").getBoundingClientRect().width > 0,
        narrowest: Math.min(...btns.map((b) => b.width)),
        widest: Math.max(...btns.map((b) => b.width)),
        lefts: btns.map((b) => Math.round(edge - b.left)),
        gap: Math.round(Math.min(...btns.map((b) => b.left))
            - q(".left").getBoundingClientRect().right),
        apart: btns.slice(1).map((b, i) => Math.round(b.left - btns[i].right)),
        height: Math.round(el.getBoundingClientRect().height),
        rowFit: row.classList.contains("snug") || row.classList.contains("tight"),
        rangeText: Math.round(text - top.getBoundingClientRect().left),
        statusText: Math.round(words.getBoundingClientRect().width),
    };
})"""


def test_the_strip_s_range_never_runs_under_its_buttons():
    """The strip draws its range line and, beside it, its buttons at 44px each.
    On a card too narrow for both the range ran under the first buttons -
    with the default five from about 370px down, so on a 360px phone - and a
    hybrid's longer percentages wrapped, as did a range that is unavailable,
    the card growing a line at a time. Narrowed two pixels at a time, a line
    that no longer fits first lets its buttons narrow (snug); once they are
    at 24px the percentages go and the buttons take back the room (tight);
    only once they are at 24px again does the range run under them
    (tighter). While the buttons are narrowed the range stands the line's
    gap clear of the first one, the gaps narrow from 14px and 6px to 10px
    and 4px in every step, the status line shows wherever the range is
    clear, a button reaches past the card's content edge only once the range
    is under one, and the card keeps its height. A long status line - a car
    driving, in Bulgarian - takes each step at the same width as a short
    one, and the order is never reversed. The button row takes no fit of its
    own. For a battery-only car and a hybrid, in every shipped language,
    with the default five buttons and with two and seven, for a range that
    is unavailable, and for percentages drawn in a taller line than the
    range's: they keep their place in the line's height when they go."""
    probe = """(() => {
        const got = {};
        el.remove();
        const cars = { ev: {}, hybrid: { fuel: {} }, driving: { speed: "40" },
            unavailable: { noElectric: true } };
        const lists = { five: null, two: ["lock", "find"],
            seven: ["lock", "heat", "cool", "climate", "trunk", "find", "refresh"] };
        const plan = [];
        for (const car of ["ev", "hybrid"]) {
            for (const lang of ["en", "it", "bg", "th", "pt", "he"]) plan.push([car, lang, "five"]);
            for (const list of ["two", "seven"]) plan.push([car, "en", list]);
        }
        plan.push(["driving", "bg", "five"], ["unavailable", "en", "five"],
            ["hybrid", "th", "five", ".pct { line-height: 2.2; }"]);
        for (const [car, lang, list, rule] of plan) {
            const card = document.createElement("geely-card-strip");
            card.style.display = "block";
            card.style.width = "700px";
            document.body.appendChild(card);
            card.setConfig(lists[list] ? { buttons: lists[list] } : {});
            const h = window.mkHass(cars[car]);
            h.locale = { language: lang };
            card.hass = h;
            if (rule) {
                const taller = document.createElement("style");
                taller.textContent = rule;
                card.shadowRoot.appendChild(taller);
            }
            const seen = [], steps = {}, faults = [], heights = new Set();
            let first = null, prev = null;
            for (let w = 700; w >= 120; w -= 2) {
                card.style.width = w + "px";
                card._fitActions();
                const s = (%s)(card);
                const fault = (why) => faults.push([w, why, s]);
                first = first || s;
                if (seen[seen.length - 1] !== s.state) {
                    seen.push(s.state);
                    steps[s.state] = w;
                    if (prev && prev.state !== "loose" && prev.narrowest > 25.5) {
                        fault("a step taken before the buttons were at 24px");
                    }
                }
                heights.add(s.height);
                const narrowed = s.state === "snug" || s.state === "tight";
                if (s.narrowest < 23.5) fault("a button narrower than 24px");
                if (s.pct !== (s.state === "loose" || s.state === "snug")) {
                    fault("the percentages shown in the wrong step");
                }
                if (narrowed && (-s.under < 9 || (s.narrowest < 43.5 && -s.under > 11))) {
                    fault("the range not the line's gap clear of narrowed buttons");
                }
                if (s.under > 0 && (s.state !== "tighter" || s.widest > 24.5)) {
                    fault("the range under a button before the last step");
                }
                if (s.past > 1 && s.under <= 0) fault("a button past the edge, the range clear");
                if (s.under <= 0 && s.status < 1) fault("no status line");
                if (s.rowFit) fault("the button row took a fit");
                const fitted = s.state !== "loose";
                if (s.gap !== (fitted ? 10 : 14) || s.apart.some((a) => a !== (fitted ? 4 : 6))) {
                    fault("the gaps");
                }
                prev = s;
            }
            got[[car, lang, list, rule ? "tall" : ""].join(" ").trim()] = {
                seen, steps, faults, heights: [...heights], first };
            card.remove();
        }
        return got;
    })()""" % _STRIP_LINE
    got = _mount_wide("geely-card-strip", 700, "en", probe)
    assert len(got) == 19, got
    for name, found in got.items():
        assert found["faults"] == [], (name, found["faults"][:3])
        assert len(found["heights"]) == 1, (name, found["heights"])
        assert found["seen"] == ["loose", "snug", "tight", "tighter"], (name, found["seen"])
    driving, parked = got["driving bg five"], got["ev bg five"]
    assert driving["first"]["statusText"] > driving["first"]["rangeText"], driving["first"]
    assert driving["steps"] == parked["steps"], (driving["steps"], parked["steps"])


def test_a_strip_that_fits_is_left_as_it_was():
    """At 900px the strip's line fits, so it is drawn as it always was: its
    buttons 44px wide and 6px apart, the last one ending at the card's
    content edge, and the percentages beside the range - a hybrid's too."""
    probe = """(() => {
        const got = {};
        for (const car of [{}, { fuel: {} }]) {
            const h = window.mkHass(car);
            h.locale = { language: "en" };
            el.hass = h;
            got[car.fuel ? "hybrid" : "ev"] = (%s)(el);
        }
        return got;
    })()""" % _STRIP_LINE
    got = _mount_wide("geely-card-strip", 900, "en", probe)
    for car, line in got.items():
        assert line["state"] == "loose" and line["pct"], (car, line)
        assert line["narrowest"] == 44 and line["past"] == 0, (car, line)
        assert line["lefts"] == [44 + 50 * i for i in range(4, -1, -1)], (car, line)
        assert line["under"] < 0 and not line["rowFit"], (car, line)


def test_the_strip_s_line_is_fitted_as_it_goes_on_and_as_it_resizes():
    """The strip's line is measured where the other cards' rows are: as the
    card goes on the page - drawn before, where nothing can be measured, it
    is fitted from the first frame - and a frame after its size changes."""
    got = _evaluate("""async () => {
        const frames = (n) => new Promise((done) => {
            const step = (k) => k ? requestAnimationFrame(() => step(k - 1)) : done();
            step(n);
        });
        document.body.style.margin = "0";
        const box = document.createElement("div");
        box.style.width = "200px";
        document.body.appendChild(box);
        const el = document.createElement("geely-card-strip");
        el.style.display = "block";
        el.setConfig({});
        const h = window.mkHass({});
        h.locale = { language: "en" };
        el.hass = h;
        box.appendChild(el);
        const state = () => (%s)(el).state;
        const until = async (want) => {
            for (let i = 0; i < 30 && state() !== want; i++) await frames(1);
            return state();
        };
        const out = { onArrival: state() };
        box.style.width = "900px";
        out.widened = await until("loose");
        box.style.width = "330px";
        out.narrowed = await until("snug");
        return out;
    }""" % _STRIP_LINE)
    assert got == {"onArrival": "tighter", "widened": "loose", "narrowed": "snug"}, got


def test_a_hidden_strip_keeps_its_fit():
    """A strip that is hidden - on a view not shown, say - has no width to
    measure, so a measure then keeps the fit it had, and the strip shows
    fitted again from its first frame rather than drawn loose until the
    next measure."""
    probe = """(() => {
        const state = () => (%s)(el).state;
        el.style.width = "330px";
        el._fitActions();
        const before = state();
        el.style.display = "none";
        el._fitActions();
        el.style.display = "block";
        return { before, after: state() };
    })()""" % _STRIP_LINE
    got = _mount_wide("geely-card-strip", 900, "en", probe)
    assert got == {"before": "snug", "after": "snug"}, got


# ------------------------------------------ #83: the strip's buttons are yours

_ACTS = "[...el.shadowRoot.querySelectorAll('.actions [data-act]')].map((b) => b.dataset.act)"


def test_the_strip_and_mini_draw_their_usual_buttons_by_default():
    """The option must move nothing for anyone who never sets it. mkHass locks
    the doors, so the lock slot draws Unlock."""
    assert _mount("geely-card-strip", _ACTS) == ["unlock", "rapidheat", "rapidcool", "trunk", "find"]
    assert _mount("geely-card-mini", _ACTS) == ["unlock", "rapidheat", "rapidcool"]
    # A Charging switch on the car adds nothing until it is asked for.
    assert _mount("geely-card-strip", _ACTS, charging="on") == [
        "unlock", "rapidheat", "rapidcool", "trunk", "find"]


def test_buttons_picks_the_strips_buttons_in_the_order_given():
    """Unlock and stop charging are the two presses of a morning (#83); the
    strip can now be exactly those. Unknown names are skipped, not drawn dead,
    and an empty list is an empty row."""
    got = _mount("geely-card-strip", _ACTS, cfg={"buttons": ["charging", "lock"]}, charging="on")
    assert got == ["charging_sw", "unlock"], got
    got = _mount("geely-card-strip", _ACTS,
                 cfg={"buttons": ["find", "bogus", "Lock", "refresh", "climate"]})
    assert got == ["find", "unlock", "refresh", "climate"], got
    assert _mount("geely-card-strip", _ACTS, cfg={"buttons": []}) == []
    # The mini honours it too.
    got = _mount("geely-card-mini", _ACTS, cfg={"buttons": ["charging", "refresh"]}, charging="off")
    assert got == ["charging_sw", "refresh"], got


def test_the_charging_button_needs_the_switch_and_says_which_way_it_goes():
    """A car with no start/stop control has no Charging switch (#72) and gets
    no button for it, rather than one that could only ever fail. Where the
    switch exists the button reads Stop while charging and Start otherwise,
    lit while charging."""
    probe = """(() => {
        const b = el.shadowRoot.querySelector('[data-act="charging_sw"]');
        return b ? { label: b.querySelector("span").textContent.trim(),
                     title: b.getAttribute("title"), on: b.classList.contains("on") } : null;
    })()"""
    assert _mount("geely-card-strip", probe, cfg={"buttons": ["charging", "find"]}) is None
    assert _mount("geely-card-strip", _ACTS, cfg={"buttons": ["charging", "find"]}) == ["find"]
    on = _mount("geely-card-strip", probe, cfg={"buttons": ["charging"]}, charging="on")
    assert on == {"label": "Stop charging", "title": "Start / stop charging", "on": True}, on
    off = _mount("geely-card-strip", probe, cfg={"buttons": ["charging"]}, charging="off")
    assert off == {"label": "Start charging", "title": "Start / stop charging", "on": False}, off
    # And it localizes like every other label on the card.
    th = _mount_lang("geely-card-strip",
                     """el.shadowRoot.querySelector('[data-act="charging_sw"] span').textContent""",
                     "th", cfg={"buttons": ["charging"]}, charging="on")
    assert th and not th.isascii(), th


def test_tapping_the_charging_button_toggles_the_charging_switch():
    script = """() => {
        const el = document.createElement("geely-card-strip");
        document.body.appendChild(el);
        el.setConfig({ buttons: ["charging"], cooldown: 0 });
        const hass = window.mkHass({ charging: "on" });
        el.hass = hass;
        el.shadowRoot.querySelector('[data-act="charging_sw"]').click();
        return hass.serviceCalls.map((c) => [c[0], c[1], c[2].entity_id]);
    }"""
    assert _evaluate(script) == [["switch", "toggle", "switch.car_charging"]]


# ------------------------ #87: the compact's buttons too, and a map among them

_NAV_BTNS = """[...el.shadowRoot.querySelectorAll('.actions a.nav')]
    .map((a) => [a.querySelector("span").textContent.trim(), a.getAttribute("href")])"""


def test_the_compact_draws_its_six_buttons_by_default():
    """The option moves nothing for anyone who never sets it - the separate
    Lock and Unlock included - and a car with a position gains no map button
    until one is asked for."""
    assert _mount("geely-card-compact", _ACTS) == [
        "lock", "unlock", "rapidheat", "rapidcool", "defrost", "trunk"]
    assert _mount("geely-card-compact", _NAV_BTNS, at=[32.0853, 34.7818]) == []


def test_buttons_picks_the_compacts_buttons_too():
    """#87 asked for the strip's option on the compact card. In a list, `lock`
    follows the car there as it does everywhere: mkHass locks the doors, so it
    draws Unlock. Defrost is skipped on a car without the switch, as charging
    and climate are, and a name Object happens to own is still unknown."""
    got = _mount("geely-card-compact", _ACTS,
                 cfg={"buttons": ["lock", "charging", "defrost", "find"]},
                 charging="on", defrost="off")
    assert got == ["unlock", "charging_sw", "defrost", "find"], got
    got = _mount("geely-card-compact", _ACTS,
                 cfg={"buttons": ["defrost", "constructor", "lock"]})
    assert got == ["unlock"], got
    assert _mount("geely-card-compact", _ACTS, cfg={"buttons": []}) == []


# ------------------------------------ #135: Frunk, on a car that has one

_WITH_FRUNK = _ALL_ACTIONS[:6] + ["frunk"] + _ALL_ACTIONS[6:]


def test_the_frunk_button_follows_the_trunk_only_on_a_car_that_has_one():
    """Asked for on #135: an EX2 whose frunk opens from Home Assistant had its
    Unlock Frunk button in a card of its own under this one. The full and top
    cards draw Frunk after the trunk where the car has that button, `hide:`
    takes it away again, and every other car draws exactly the eight it had.
    On the small cards it is a `buttons:` name, skipped on a car without the
    button as defrost and charging are, and their defaults stay as they were.
    A button the integration no longer provides keeps a restored state that
    reads "unavailable" (a live one never does), and counts as none."""
    assert _WITH_FRUNK[5:8] == ["trunk", "frunk", "find"], _WITH_FRUNK
    for tag in ("geely-card", "geely-card-top"):
        assert _mount(tag, _ACTION_ROW) == _ALL_ACTIONS, tag
        assert _mount(tag, _ACTION_ROW, frunk="unknown") == _WITH_FRUNK, tag
        assert _mount(tag, _ACTION_ROW, frunk="2026-12-01T00:21:29+00:00") == _WITH_FRUNK, tag
        assert _mount(tag, _ACTION_ROW, frunk="unavailable") == _ALL_ACTIONS, tag
        assert _mount(tag, _ACTION_ROW, cfg={"hide": ["Frunk"]},
                      frunk="unknown") == _ALL_ACTIONS, tag
    assert _mount("geely-card-compact", _ACTS, frunk="unknown") == [
        "lock", "unlock", "rapidheat", "rapidcool", "defrost", "trunk"]
    assert _mount("geely-card-strip", _ACTS, frunk="unknown") == [
        "unlock", "rapidheat", "rapidcool", "trunk", "find"]
    assert _mount("geely-card-mini", _ACTS, frunk="unknown") == [
        "unlock", "rapidheat", "rapidcool"]
    for tag in ("geely-card-strip", "geely-card-mini", "geely-card-compact"):
        cfg = {"buttons": ["trunk", "Frunk"]}
        assert _mount(tag, _ACTS, cfg=cfg, frunk="unknown") == ["trunk", "frunk"], tag
        assert _mount(tag, _ACTS, cfg=cfg) == ["trunk"], tag
        assert _mount(tag, _ACTS, cfg=cfg, frunk="unavailable") == ["trunk"], tag


def test_the_frunk_button_says_frunk_and_looks_unlike_the_trunk():
    """Its own word in every language, never the trunk's (two TRUNK buttons
    side by side, one opening the frunk, would be worse than none), and an
    icon that shares no stroke with the trunk's: the strip and the mini draw
    no labels, so there the icon is all that tells the two apart, and the
    trunk's own strokes mirrored read the same at that size."""
    import re

    def shares_a_stroke(icon, trunk):
        strokes = re.findall(r'\bd="([^"]+)"', trunk)
        assert strokes, trunk
        return any(f'd="{s}"' in icon for s in strokes)

    probe = """(() => {
        const b = el.shadowRoot.querySelector('[data-act="frunk"]');
        const t = el.shadowRoot.querySelector('[data-act="trunk"]');
        return { label: b.querySelector("span").textContent.trim(),
                 title: b.getAttribute("title"),
                 icon: b.querySelector("svg").innerHTML,
                 trunkIcon: t.querySelector("svg").innerHTML };
    })()"""
    for tag in ("geely-card", "geely-card-top"):
        got = _mount(tag, probe, frunk="unknown", country="AU")
        assert got["label"] == "Frunk" and got["title"] == "Frunk", (tag, got)
        assert "<path" in got["icon"] and "undefined" not in got["icon"], got
        assert not shares_a_stroke(got["icon"], got["trunkIcon"]), (tag, got)
    got = _mount("geely-card-strip", probe, cfg={"buttons": ["trunk", "frunk"]},
                 frunk="unknown")
    assert not shares_a_stroke(got["icon"], got["trunkIcon"]), got
    label = """el.shadowRoot.querySelector('[data-act="frunk"] span').textContent"""
    for lang, word in (("th", "กระโปรงหน้า"), ("it", "Bagagliaio anteriore"),
                       ("bg", "Преден багажник"), ("pt", "Porta-malas dianteiro"),
                       ("he", "מכסה מנוע")):
        assert _mount_lang("geely-card", label, lang, frunk="unknown") == word, lang


def test_the_frunk_button_arms_first_and_then_presses_unlock_frunk():
    """Two taps, as Unlock and Trunk take: the first arms it and sends nothing,
    the second presses Unlock Frunk itself. The entity is named in the check,
    so a copy of the trunk's line that still pressed Unlock Trunk fails here.
    A moving car gets nothing, however the tap arrives."""
    script = """() => {
        const out = {};
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ frunk: "unknown" });
        el.hass = hass;
        const q = () => el.shadowRoot.querySelector('[data-act="frunk"]');
        q().click();
        out.armed = [q().classList.contains("armed"), q().textContent.trim(),
                     hass.serviceCalls.length];
        el._armedAt = -1e9;   // the second tap after the least gap (tapTwice)
        q().click();
        out.sent = hass.serviceCalls.map((c) => [c[0], c[1], c[2].entity_id]);

        const strip = document.createElement("geely-card-strip");
        document.body.appendChild(strip);
        strip.setConfig({ buttons: ["frunk"] });
        const h2 = window.mkHass({ frunk: "unknown" });
        strip.hass = h2;
        strip._onAction("frunk");
        const first = h2.serviceCalls.length;
        strip._armedAt = -1e9;
        strip._onAction("frunk");
        out.strip = [first, h2.serviceCalls.map((c) => c[2].entity_id)];

        const moving = document.createElement("geely-card");
        document.body.appendChild(moving);
        moving.setConfig({});
        const h3 = window.mkHass({ frunk: "unknown", speed: "63", engine: "Running" });
        moving.hass = h3;
        moving._onAction("frunk"); moving._onAction("frunk");
        out.driving = h3.serviceCalls.length;
        return out;
    }"""
    got = _evaluate(script)
    assert got["armed"] == [True, "sure?", 0], got
    assert got["sent"] == [["button", "press", "button.car_unlock_frunk"]], got
    assert got["strip"] == [0, ["button.car_unlock_frunk"]], got
    assert got["driving"] == 0, got


def test_a_renamed_frunk_button_is_still_drawn_and_pressed():
    """An entity id renamed on the same car is found by its suffix, and the
    Frunk button keys on this one: without it in that list the button would
    vanish with the rename."""
    script = """() => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ frunk: "unknown", frunkId: "button.ex2_unlock_frunk" });
        el.hass = hass;
        const row = [...el.shadowRoot.querySelectorAll(".actions [data-act]")]
            .map((b) => b.dataset.act);
        tapTwice(el, "frunk");
        return { row, sent: hass.serviceCalls.map((c) => c[2].entity_id) };
    }"""
    got = _evaluate(script)
    assert got["row"] == _WITH_FRUNK, got
    assert got["sent"] == ["button.ex2_unlock_frunk"], got


def test_the_frunk_button_appears_without_any_other_state_changing():
    """The render is skipped when the watched signature is unchanged, so a
    card that did not watch Unlock Frunk would not draw the button for a car
    that gains it on a reload until something else moved."""
    script = """() => {
        const out = [];
        for (const [tag, cfg] of [["geely-card", {}], ["geely-card-top", {}],
                                  ["geely-card-strip", { buttons: ["frunk"] }]]) {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig(cfg);
            el.hass = window.mkHass({});
            const before = !!el.shadowRoot.querySelector('[data-act="frunk"]');
            el.hass = window.mkHass({ frunk: "unknown" });
            const after = !!el.shadowRoot.querySelector('[data-act="frunk"]');
            out.push([tag, before, after]);
            el.remove();
        }
        return out;
    }"""
    assert _evaluate(script) == [["geely-card", False, True],
                                 ["geely-card-top", False, True],
                                 ["geely-card-strip", False, True]]


def test_the_defrost_button_lights_while_defrost_is_on():
    probe = """el.shadowRoot.querySelector('[data-act="defrost"]').classList.contains("on")"""
    assert _mount("geely-card-strip", probe, cfg={"buttons": ["defrost"]}, defrost="on") is True
    assert _mount("geely-card-strip", probe, cfg={"buttons": ["defrost"]}, defrost="off") is False


def test_a_map_app_can_be_one_of_the_buttons():
    """#87: navigate to the car from the compact card without a button-card
    beside it. A map name in `buttons:` draws the same link the full card's
    row does, in its place among the other buttons."""
    probe = """[...el.shadowRoot.querySelectorAll('.actions > *')].map((b) =>
        b.tagName === "A" ? ["link", b.getAttribute("href")] : ["button", b.dataset.act])"""
    got = _mount("geely-card-compact", probe, cfg={"buttons": ["lock", "maps", "waze"]},
                 at=[32.0853, 34.7818])
    assert got == [
        ["button", "unlock"],
        ["link", "https://www.google.com/maps/dir/?api=1&destination=32.085300,34.781800"],
        ["link", "https://www.waze.com/ul?ll=32.085300,34.781800&navigate=yes"],
    ], got
    # The strip and the mini take them as well.
    assert _mount("geely-card-strip", _NAV_BTNS, cfg={"buttons": ["here"]}, at=[1.5, 2.5]) == [
        ["HERE", "https://share.here.com/r/1.500000,2.500000"]]
    assert _mount("geely-card-mini", _NAV_BTNS, cfg={"buttons": ["apple"]}, at=[1.5, 2.5]) == [
        ["Apple Maps", "https://maps.apple.com/?daddr=1.500000,2.500000"]]


def test_a_map_button_waits_for_a_position():
    """A link to 0,0 is worse than none, on a button as on the row."""
    assert _mount("geely-card-compact", _NAV_BTNS, cfg={"buttons": ["maps"]}) == []
    assert _mount("geely-card-compact", _NAV_BTNS, cfg={"buttons": ["maps"]}, at=[0, 0]) == []


def test_a_map_button_is_the_size_of_the_buttons_beside_it():
    """An anchor is not a button: it brings an underline and the card's line
    height, and either would set it apart from its neighbours."""
    probe = """[...el.shadowRoot.querySelectorAll('.actions > *')].map((b) => {
        const r = b.getBoundingClientRect();
        return [Math.round(r.width), Math.round(r.height),
                getComputedStyle(b).textDecorationLine]; })"""
    for tag in ("geely-card-compact", "geely-card-strip", "geely-card-mini"):
        got = _mount(tag, probe, cfg={"buttons": ["lock", "maps"]}, at=[1.5, 2.5])
        assert len(got) == 2 and got[0] == got[1], (tag, got)


def test_a_map_button_stays_live_while_driving():
    """It opens a map and never touches the car, so the driving lock - which
    greys out every command - leaves it alone, as it does the full card's row."""
    probe = """{
        commands: [...el.shadowRoot.querySelectorAll('.actions [data-act]')].map((b) => b.disabled),
        link: el.shadowRoot.querySelector('.actions a.nav').getAttribute("href"),
    }"""
    got = _mount("geely-card-strip", probe, cfg={"buttons": ["lock", "maps"]},
                 at=[1.5, 2.5], speed="63", engine="Running")
    assert got["commands"] == [True], got
    assert got["link"].startswith("https://www.google.com/maps/"), got


def test_a_map_button_follows_the_car_when_it_moves():
    """The tracker's state is a zone name - "not_home" stays "not_home" while
    the car crosses town - so a card watching only the state would keep
    pointing at where the car used to be."""
    script = """() => {
        const el = document.createElement("geely-card-strip");
        document.body.appendChild(el);
        el.setConfig({ buttons: ["maps"] });
        el.hass = window.mkHass({ at: [1.5, 2.5] });
        el.hass = window.mkHass({ at: [3.5, 4.5] });
        return el.shadowRoot.querySelector("a.nav").getAttribute("href");
    }"""
    got = _evaluate(script)
    assert got.endswith("destination=3.500000,4.500000"), got


def test_nav_mode_locate_shows_the_car_instead_of_a_route():
    """#87: someone who knows the way only wants to see where the car is.
    `nav_mode: locate` turns every map link - the full card's row and the
    buttons alike - into the app's own show-a-place link, and drops the travel
    mode, which a pin has no use for."""
    row = dict(_mount("geely-card", _nav_probe(),
                      cfg={"nav": ["maps", "waze", "apple", "here"],
                           "nav_mode": "locate", "nav_travel": "walking"},
                      at=[1.5, 2.5]))
    assert row == {
        "Maps": "https://www.google.com/maps/search/?api=1&query=1.500000,2.500000",
        "Waze": "https://www.waze.com/ul?ll=1.500000,2.500000",
        "Apple Maps": "https://maps.apple.com/place?coordinate=1.500000,2.500000",
        "HERE": "https://share.here.com/l/1.500000,2.500000",
    }, row
    headings = _mount("geely-card", """[...el.shadowRoot.querySelectorAll(".csub")]
        .map((n) => n.textContent.trim())""", cfg={"nav_mode": "locate"}, at=[1.5, 2.5])
    assert "Where the car is" in headings and "Navigate to the car" not in headings, headings
    btn = _mount("geely-card-compact", """(() => {
            const a = el.shadowRoot.querySelector('.actions a.nav');
            return [a.getAttribute("href"), a.getAttribute("title")];
        })()""", cfg={"buttons": ["maps"], "nav_mode": "locate"}, at=[1.5, 2.5])
    assert btn == ["https://www.google.com/maps/search/?api=1&query=1.500000,2.500000",
                   "Show the car in Maps"], btn


# --------------------------------------------- windows open/close + indicator

def test_windows_cover_shows_open_close_and_lights_when_open():
    """The RWS windows command shipped, but the card had no control for it.
    The full card now carries a Windows Open/Close pair that lights when the
    windows are open - the same cover row that already does sunroof/shade."""
    got = _mount("geely-card", """(() => {
            const pairs = [...el.shadowRoot.querySelectorAll('.cpair')];
            const w = pairs.find(p => p.querySelector('[data-act="windows_open"]'));
            if (!w) return { present: false };
            return {
                present: true,
                on: w.classList.contains('on'),
                acts: [...w.querySelectorAll('[data-act]')].map(b => b.dataset.act),
            };
        })()""", covers={"windows": "open"})
    assert got["present"] is True, got
    assert got["on"] is True, got                       # open -> the pair lights
    assert got["acts"] == ["windows_open", "windows_close"], got


def test_windows_cover_is_not_lit_when_closed():
    got = _mount("geely-card", """(() => {
            const p = [...el.shadowRoot.querySelectorAll('.cpair')]
                .find(x => x.querySelector('[data-act="windows_open"]'));
            return { on: p.classList.contains('on') };
        })()""", covers={"windows": "closed"})
    assert got["on"] is False, got


def test_no_windows_control_without_the_cover_entity():
    got = _mount("geely-card", """
            !![...el.shadowRoot.querySelectorAll('[data-act="windows_open"]')].length
        """)
    assert got is False, got


def test_opening_the_windows_or_the_sunroof_asks_first_and_then_opens():
    """The windows and the sunroof open the car to anyone passing, and one
    tap on Open used to send it. Now the first tap arms the button - "sure?",
    nothing sent - and the second opens, on the full card and on the top
    card, whose climate panel draws the same row. The shade is inside the
    glass and still opens on one tap; closing anything never asks."""
    # A card per tap: a command sent holds every control for the cooldown.
    script = """() => {
        const run = (act, taps, tag = "geely-card") => {
            const el = document.createElement(tag);
            document.body.appendChild(el);
            el.setConfig({});
            el.hass = window.mkHass({ covers: { windows: "closed", sunroof: "closed",
                                                sunshade: "closed" } });
            const q = () => el.shadowRoot.querySelector(`[data-act="${act}"]`);
            q().click();
            const first = [q().classList.contains("armed"), q().textContent.trim(),
                           el._hass.serviceCalls.length];
            if (taps === 2) {
                el._armedAt = -1e9;   // the second tap after the least gap (tapTwice)
                q().click();
            }
            const calls = el._hass.serviceCalls.map((c) => [c[1], c[2].entity_id]);
            el.remove();
            return [first, calls];
        };
        return { windows: run("windows_open", 2), sunroof: run("sunroof_open", 2),
                 shade: run("shade_open", 1), close: run("windows_close", 1),
                 top: run("windows_open", 2, "geely-card-top") };
    }"""
    got = _evaluate(script)
    assert got["windows"] == [[True, "sure?", 0],
                              [["open_cover", "cover.car_all_windows"]]], got
    assert got["top"] == got["windows"], got
    assert got["sunroof"] == [[True, "sure?", 0], [["open_cover", "cover.car_sunroof"]]], got
    assert got["shade"] == [[False, "Open", 1], [["open_cover", "cover.car_sunshade"]]], got
    assert got["close"] == [[False, "Close", 1],
                            [["close_cover", "cover.car_all_windows"]]], got


def test_windows_show_their_open_percentage_when_partly_open():
    """The car reports a per-window position (a vent crack ~8%), so a partly
    open window reads e.g. "Windows 8%" rather than a bare "open"."""
    got = _mount("geely-card", """
            [...el.shadowRoot.querySelectorAll('.cpair')]
              .find(p => p.querySelector('[data-act="windows_open"]'))
              .querySelector('span').textContent.trim()
        """, covers={"windows": "open", "windowsPos": 8})
    assert got == "Windows 8%", got


def test_windows_hide_the_percentage_when_fully_open_or_closed():
    full = _mount("geely-card", """
            [...el.shadowRoot.querySelectorAll('.cpair')]
              .find(p => p.querySelector('[data-act="windows_open"]'))
              .querySelector('span').textContent.trim()
        """, covers={"windows": "open", "windowsPos": 100})
    assert full == "Windows", full   # 100% -> just "Windows" (fully down)
    closed = _mount("geely-card", """
            [...el.shadowRoot.querySelectorAll('.cpair')]
              .find(p => p.querySelector('[data-act="windows_open"]'))
              .querySelector('span').textContent.trim()
        """, covers={"windows": "closed", "windowsPos": 0})
    assert closed == "Windows", closed


# ------------------------------------- compact card: the windows chip + menu

def test_compact_windows_chip_appears_only_when_open_with_a_proportional_fill():
    got = _mount("geely-card-compact", """(() => {
            const c = el.shadowRoot.querySelector('.chip.lvl[data-act="windows_open"], .chip.lvl[data-act="windows_menu"]');
            return c ? { text: c.textContent.trim(), lvl: c.style.getPropertyValue('--lvl').trim() } : null;
        })()""", covers={"windows": "open", "windowsPos": 8})
    assert got is not None, "no windows chip while open"
    assert "8%" in got["text"], got
    assert got["lvl"] == "0.08", got            # 8% -> 0.08 of the chip lit


def test_compact_windows_chip_absent_when_closed():
    got = _mount("geely-card-compact", """
            !!el.shadowRoot.querySelector('[data-act="windows_menu"]')
        """, covers={"windows": "closed", "windowsPos": 0})
    assert got is False, got


def test_compact_windows_chip_opens_an_open_close_menu_that_acts():
    """Open asks twice here too, and the menu stays up for the second tap: a
    second tap made with the first does nothing, even when a long task holds
    it back 700 ms (the gap is timed between the taps), and one made after
    the least gap opens the windows and closes the menu. Close sends on one
    tap."""
    script = """() => new Promise((done) => {
        const el = document.createElement("geely-card-compact");
        document.body.appendChild(el);
        // A short cooldown: a command sent holds every control for it.
        el.setConfig({ cooldown: 0.05 });
        el.hass = window.mkHass({ covers: { windows: "open", windowsPos: 8 } });
        const calls = () => el._hass.serviceCalls.map((c) => [c[1], c[2].entity_id]);
        // A closed menu leaves the page a moment later (its close event).
        const menu = () => document.querySelector("dialog[open] .win-menu");
        const button = (word) => [...menu().querySelectorAll("button")]
            .find((b) => b.textContent.trim() === word);
        el.shadowRoot.querySelector('[data-act="windows_menu"]').click();
        const out = { labels: [...menu().querySelectorAll("button")].map((b) => b.textContent.trim()) };
        const first = new MouseEvent("click"), second = new MouseEvent("click");
        button("Open").dispatchEvent(first);
        out.armed = [button("sure?").classList.contains("armed"), calls().length];
        const until = performance.now() + 700;
        while (performance.now() < until) { /* a long task between the two halves */ }
        button("sure?").dispatchEvent(second);
        out.tooSoon = [calls().length, !!menu()];
        // A throw inside a timer would leave this promise pending for good.
        const step = (fn) => () => {
            try { fn(); } catch (e) { out.error = String(e); done(out); }
        };
        setTimeout(step(() => {
            button("sure?").click();
            out.opened = [calls(), !!menu()];
            setTimeout(step(() => {
                el.shadowRoot.querySelector('[data-act="windows_menu"]').click();
                button("Close").click();
                out.closed = [calls().length, !!menu()];
                done(out);
            }), 200);
        }), 650);
    })"""
    got = _evaluate(script, timeout=8000)
    assert got["labels"] == ["Open", "Close"], got
    assert got["armed"] == [True, 0], got
    assert got["tooSoon"] == [0, True], got
    assert got["opened"] == [[["open_cover", "cover.car_all_windows"]], False], got
    assert got["closed"] == [2, False], got


# The compact card's windows menu, open, on a card that leaves the page or is
# only moved (taken out and put back in the same turn).
_MENU_LEAVES = """(moved) => new Promise((done) => {
    const el = document.createElement("geely-card-compact");
    document.body.appendChild(el);
    el.setConfig({ cooldown: 0.05 });
    el.hass = window.mkHass({ covers: { windows: "open", windowsPos: 8 } });
    const calls = () => el._hass.serviceCalls.map((c) => [c[1], c[2].entity_id]);
    const open = () => document.querySelectorAll("dialog[open] .win-menu").length;
    const nodes = () => document.querySelectorAll(".win-menu").length;
    const close = () => [...document.querySelector("dialog[open] .win-menu")
        .querySelectorAll("button")].find((b) => b.textContent.trim() === "Close");
    const out = {};
    // A throw inside a timer would leave this promise pending for good.
    const step = (fn) => () => {
        try { fn(); } catch (e) { out.error = String(e); done(out); }
    };
    const finish = () => {
        out.after = [open(), nodes(), el._windowsMenu !== null, calls().length];
        if (!moved) {
            // Back on the page later, as a cached view is: a fresh menu.
            document.body.appendChild(el);
            el.shadowRoot.querySelector('[data-act="windows_menu"]').click();
        }
        out.menus = open();
        close().click();
        out.closed = [calls(), open()];
        done(out);
    };
    el.shadowRoot.querySelector('[data-act="windows_menu"]').click();
    out.up = open();
    el.remove();
    if (moved) document.body.appendChild(el);
    // A closed menu leaves the page with its close event a moment later (see
    // the test above): wait for the card to let go of it, for up to 2 s. A
    // moved card's check comes a task after the move, so 200 ms is plenty.
    const t0 = performance.now();
    const wait = step(() => {
        const waited = performance.now() - t0;
        if (moved ? waited >= 200 : (el._windowsMenu === null || waited >= 2000)) finish();
        else setTimeout(wait, 50);
    });
    setTimeout(wait, 50);
})"""


def test_a_compact_card_that_leaves_the_page_takes_its_windows_menu():
    """The windows menu is a dialog under <body>, outside the card, and the
    card's leaving took only the pop-up with it. The menu stayed over the
    next page, still sending for the card. It now closes a task after the
    card leaves, sending nothing, and the card, put back, opens one fresh
    menu whose Close sends once."""
    got = _evaluate(_MENU_LEAVES, arg=False, timeout=8000)
    assert got["up"] == 1, got
    assert got["after"] == [0, 0, False, 0], got
    assert got["menus"] == 1, got
    assert got["closed"] == [[["close_cover", "cover.car_all_windows"]], 0], got


def test_a_compact_card_only_moved_keeps_its_windows_menu():
    """A card taken out and put back in the same turn, as a layout that
    moves its cards does, keeps its windows menu up, and its Close still
    sends once."""
    got = _evaluate(_MENU_LEAVES, arg=True, timeout=8000)
    assert got["up"] == 1, got
    assert got["after"] == [1, 1, True, 0], got
    assert got["menus"] == 1, got
    assert got["closed"] == [[["close_cover", "cover.car_all_windows"]], 0], got


# A full card with Unlock armed, a compact card counting a charge down and a
# card with no hass yet, all taken out and put back: in the same task, or a
# frame later (the frontend's nextRender, which its masonry view waits on once
# a frame's placement passes 16 ms).
_PUT_BACK = """(late) => new Promise((done) => {
    const move = (el) => new Promise((back) => {
        el.remove();
        if (!late) { document.body.appendChild(el); back(); return; }
        requestAnimationFrame(() => setTimeout(() => {
            document.body.appendChild(el); back();
        }, 0));
    });
    // Set up as Home Assistant's hui-card loads a card: its config and hass
    // first, then onto the page, where the first attach draws nothing more.
    const full = document.createElement("geely-card");
    full.setConfig({});
    full.hass = window.mkHass({});
    const shell = full.shadowRoot.querySelector(".shell");
    document.body.appendChild(full);
    const firstAttach = full.shadowRoot.querySelector(".shell") === shell;
    const unlock = () => full.shadowRoot.querySelector('[data-act="unlock"]')
        .textContent.replace(/\\s+/g, " ").trim();
    full._onAction("unlock");
    // No hass yet: nothing to draw, on the way back either.
    const bare = document.createElement("geely-card");
    bare.setConfig({ prefix: "car" });
    document.body.appendChild(bare);
    const bareBefore = bare.shadowRoot.innerHTML;
    const compact = document.createElement("geely-card-compact");
    document.body.appendChild(compact);
    compact.setConfig({ charging_countdown: true });
    const hass = window.mkHass({});
    hass.states["sensor.car_charging_power"] = { entity_id: "sensor.car_charging_power",
        state: "1.7", attributes: { unit_of_measurement: "kW", device_class: "power" } };
    hass.states["sensor.car_charge_complete"] = { entity_id: "sensor.car_charge_complete",
        state: new Date(Date.now() + 3600000).toISOString(),
        attributes: { device_class: "timestamp" } };
    compact.hass = hass;
    const out = { firstAttach,
                  before: [unlock(), full._armed, !!compact._minuteTick] };
    Promise.all([move(full), move(compact), move(bare)]).then(() => {
        out.back = [unlock(), full._armed, !!compact._minuteTick];
        out.bare = [bareBefore, bare.shadowRoot.innerHTML];
        full.remove();
        compact.remove();
        bare.remove();
        out.gone = !!compact._minuteTick;
        done(out);
    });
})"""


def test_a_card_put_back_on_the_page_is_drawn_again():
    """Home Assistant's masonry view takes every card out and puts it back
    when its column count changes, on a phone turned on its side say. The way
    out drops an armed button's arm and stops the countdown's minute tick, so
    the full card read "sure?" with no arm behind it until Home Assistant's
    next update, and the compact card's countdown stood still until a watched
    state changed (an update with nothing new draws nothing). A card put back
    is drawn again, whether it comes back in the same task or a frame later;
    a first attach draws nothing more, and a card with no hass yet draws
    nothing on its way back either."""
    for late in (False, True):
        got = _evaluate(_PUT_BACK, arg=late, timeout=8000)
        assert got["firstAttach"] is True, (late, got)
        assert got["before"] == ["sure?", "unlock", True], (late, got)
        assert got["back"] == ["Unlock", None, True], (late, got)
        assert got["bare"] == ["", ""], (late, got)
        assert got["gone"] is False, (late, got)


# ------------------------------------------- #130: an E2's placeholder day

_SERVICE_ROW = """[...el.shadowRoot.querySelectorAll('.row')]
        .filter((r) => r.querySelector('span') && r.querySelector('span').textContent === 'Service in')
        .map((r) => ({ text: r.querySelector('b').textContent, warn: r.classList.contains('warn') }))"""


def test_the_service_row_keeps_the_distance_when_the_days_are_unknown():
    """An E2's cloud sends a constant 1 for the days to service, which the
    integration reads as unknown on those cars (#130). The row used to read
    just "—" then, dropping a distance that is real; before the fix it read
    "1 d" and lit amber on a car with about 220 days left. Both cards that
    carry the row are held to it."""
    for tag in ("geely-card", "geely-card-top"):
        assert _mount(tag, _SERVICE_ROW, service={"days": "unknown", "km": "17898"}) == [
            {"text": "— / 17898 km", "warn": False}], tag
        assert _mount(tag, _SERVICE_ROW, service={"days": "220", "km": "17898"}) == [
            {"text": "220 d / 17898 km", "warn": False}], tag
        assert _mount(tag, _SERVICE_ROW, service={"days": "12", "km": "unknown"}) == [
            {"text": "12 d / —", "warn": True}], tag
        assert _mount(tag, _SERVICE_ROW, service={"days": "unknown", "km": "unavailable"}) == [
            {"text": "—", "warn": False}], tag


# --------------------------------------- the top view, drawn as it stands

_TOP_STATE = r"""(() => {
    const svg = el.shadowRoot.querySelector('.cartop');
    const status = el.shadowRoot.querySelector('.status');
    return {
      cls: svg.getAttribute('class').split(/\s+/),
      wins: [...el.shadowRoot.querySelectorAll('.cartop .win.open')]
        .map((w) => w.closest('.door').classList[1]),
      tyres: Object.fromEntries([...el.shadowRoot.querySelectorAll('.cartop .tyre')]
        .map((g) => [g.classList[1], g.classList[2] || ''])),
      values: [...el.shadowRoot.querySelectorAll('.cartop text.tv-val')].map((t) => t.textContent),
      status: status.textContent.trim(),
      statusCls: status.className,
    };
})()"""


def test_the_top_view_opens_each_door_on_its_own_side():
    """A door is drawn open, not only flagged. An open door puts its
    d-<corner> class on the drawing, and the front pair follows the driver's
    side the way the dots do (#18)."""
    for country, cfg, want in (("IL", {}, "d-fl"), ("AU", {}, "d-fr"),
                               ("IL", {"rhd": True}, "d-fr")):
        got = _mount("geely-card-top", _TOP_STATE, cfg=cfg, country=country,
                     driverDoor="on")
        doors = [c for c in got["cls"] if c.startswith("d-")]
        assert doors == [want], (country, cfg, got["cls"])


def test_the_top_view_opens_the_windows_the_car_names():
    """cover.all_windows' open_windows names windows in the doors' words, so
    the front pair swaps on a right-hand-drive car as the doors do and the rear
    pair never swaps. Without the attribute, no window opens."""
    covers = {"windows": "open", "openWindows": ["driver", "rear_right"]}
    got = _mount("geely-card-top", _TOP_STATE, country="IL", covers=covers)
    assert sorted(got["wins"]) == ["fl", "rr"], got["wins"]
    got = _mount("geely-card-top", _TOP_STATE, country="AU", covers=covers)
    assert sorted(got["wins"]) == ["fr", "rr"], got["wins"]
    got = _mount("geely-card-top", _TOP_STATE, country="IL", covers={"windows": "open"})
    assert got["wins"] == [], got["wins"]


def test_the_top_view_reads_each_tire_against_the_thresholds():
    """The comparison is in kPa, whatever unit Home Assistant shows. Under
    190 is low and under 100 is flat. A 0 among reporting tires is a silent
    sensor, never a puncture. A car that reports no tire at all keeps every
    wheel plain. The card options move both thresholds."""
    got = _mount("geely-card-top", _TOP_STATE, tires=["165", "40", "0", "231"])
    assert got["tyres"] == {"fl": "low", "fr": "flat", "rl": "na", "rr": ""}, got["tyres"]
    assert got["values"][2] == "—", got["values"]
    assert got["status"] == "Puncture · check tire" and "danger" in got["statusCls"], got
    got = _mount("geely-card-top", _TOP_STATE, tires=["23", "36", "33", "34"], tireUnit="psi")
    assert got["tyres"] == {"fl": "low", "fr": "", "rl": "", "rr": ""}, got["tyres"]
    assert got["status"] == "Tire pressure low" and "warn" in got["statusCls"], got
    got = _mount("geely-card-top", _TOP_STATE, tires=["0.9", "2.4", "2.4", "2.4"], tireUnit="bar")
    assert got["tyres"]["fl"] == "flat", got["tyres"]
    got = _mount("geely-card-top", _TOP_STATE, tires=["unknown"] * 4)
    assert got["tyres"] == {"fl": "", "fr": "", "rl": "", "rr": ""}, got["tyres"]
    got = _mount("geely-card-top", _TOP_STATE, cfg={"tire_low": 240, "tire_flat": 150},
                 tires=["230", "140", "250", "260"])
    assert got["tyres"] == {"fl": "low", "fr": "flat", "rl": "", "rr": ""}, got["tyres"]


def test_the_top_view_raises_the_hood_and_tailgate_and_slides_the_roof():
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card-top");
        document.body.appendChild(el);
        el.setConfig({});
        const hass = window.mkHass({ covers: { sunroof: "open" } });
        hass.states["binary_sensor.car_hood"].state = "on";
        hass.states["binary_sensor.car_trunk"].state = "on";
        el.hass = hass;
        return {
          cls: el.shadowRoot.querySelector(".cartop").getAttribute("class").split(/\s+/),
          open: [...el.shadowRoot.querySelectorAll(".cartop .tv-stat.open")].map((t) => t.textContent.trim()),
        };
    }""")
    assert {"hood", "trunk", "sun"} <= set(got["cls"]), got
    assert got["open"] == ["Open", "Open", "Open"], got


def test_a_change_moves_the_drawing_and_only_a_lock_change_flashes():
    """The card re-renders its whole body. So the drawing first appears as it
    was, and takes the new state two frames later, which is what lets a door
    swing. An update that changes nothing about the car moves nothing and
    plays no flash. Locking or unlocking flashes the indicators once."""
    got = _evaluate(r"""async () => {
        const frames = () => new Promise((r) => requestAnimationFrame(
          () => requestAnimationFrame(() => setTimeout(r, 0))));
        const el = document.createElement("geely-card-top");
        document.body.appendChild(el);
        el.setConfig({});
        const cls = () => el.shadowRoot.querySelector(".cartop").getAttribute("class").split(/\s+/);
        el.hass = window.mkHass({});
        const first = cls();
        el.hass = window.mkHass({ driverDoor: "on" });
        const before = cls();
        await frames();
        const after = cls();
        el.hass = window.mkHass({ driverDoor: "on" });
        await frames();
        const same = cls();
        const h = window.mkHass({ driverDoor: "on" });
        h.states["lock.car_doors"].state = "unlocked";
        el.hass = h;
        await frames();
        const unlocked = cls();
        return { first, before, after, same, unlocked };
    }""")
    assert "d-fl" not in got["first"] and "flash" not in got["first"], got
    assert "d-fl" not in got["before"], got
    assert "d-fl" in got["after"], got
    assert "flash" not in got["same"], got
    assert "flash" in got["unlocked"] and "locked" not in got["unlocked"], got


def test_the_top_view_can_be_told_to_hold_still():
    """`animations: false` stops what moves, not only names a class: an open
    door then stands open with no transition and its dot does not blink."""
    probe = r"""(() => {
        const svg = el.shadowRoot.querySelector('.cartop');
        const cs = (q) => getComputedStyle(el.shadowRoot.querySelector(q));
        return { cls: svg.getAttribute('class').split(/\s+/),
                 door: cs('.cartop .door.fl').transitionDuration,
                 dot: cs('.cartop .door.fl .ind').animationName };
    })()"""
    still = _mount("geely-card-top", probe, cfg={"animations": False}, driverDoor="on")
    assert "noanim" in still["cls"] and still["door"] == "0s" and still["dot"] == "none", still
    moving = _mount("geely-card-top", probe, driverDoor="on")
    assert "noanim" not in moving["cls"] and moving["door"] != "0s", moving
    assert moving["dot"] != "none", moving


def test_find_ripples_the_top_view():
    got = _mount("geely-card-top", r"""(() => {
        el.shadowRoot.querySelector('[data-act="find"]').click();
        return el.shadowRoot.querySelector('.cartop').getAttribute('class').split(/\s+/);
    })()""")
    assert "find" in got, got


_TOP_STATUS = r"""(cases) => cases.map((c) => {
    const el = document.createElement('geely-card-top');
    document.body.appendChild(el);
    el.setConfig({});
    const h = window.mkHass(c.opts);
    if (c.charging) h.states['sensor.car_charger_connection'] =
        { entity_id: 'sensor.car_charger_connection', state: 'Charging', attributes: {} };
    el.hass = h;
    const st = el.shadowRoot.querySelector('.status');
    const out = { name: c.name, text: st.textContent.trim(), cls: st.className };
    el.remove();
    return out;
})"""


def test_the_top_views_status_line_puts_a_puncture_first_and_a_low_tire_last():
    """A puncture outranks everything, charging included. A low tire is named
    only when nothing a driver acts on first - a charge, a drive, an opening -
    holds the line, and only then does the line turn amber."""
    low, flat = ["165", "230", "230", "230"], ["40", "230", "230", "230"]
    got = _evaluate(_TOP_STATUS, arg=[
        {"name": "flat charging", "opts": {"tires": flat}, "charging": True},
        {"name": "low charging", "opts": {"tires": low}, "charging": True},
        {"name": "low door", "opts": {"tires": low, "driverDoor": "on"}},
        {"name": "low driving", "opts": {"tires": low, "speed": "50"}},
        {"name": "low alone", "opts": {"tires": low}},
    ])
    by = {g["name"]: g for g in got}
    assert by["flat charging"]["text"] == "Puncture · check tire", by
    assert "danger" in by["flat charging"]["cls"], by
    assert by["low charging"]["text"].startswith("Charging"), by
    assert "warn" not in by["low charging"]["cls"], by
    assert by["low door"]["text"] == "1 opening open", by
    assert "warn" not in by["low door"]["cls"], by
    assert by["low driving"]["text"].startswith("Driving"), by
    assert "warn" not in by["low driving"]["cls"], by
    assert by["low alone"]["text"] == "Tire pressure low" and "warn" in by["low alone"]["cls"], by


def test_an_open_door_says_so_by_standing_open_not_by_a_word():
    got = _mount("geely-card-top", r"""[...el.shadowRoot.querySelectorAll('.cartop .tv-stat')]
        .map((t) => t.textContent.trim())""", driverDoor="on")
    assert "Open" not in got and got.count("Closed") >= 3, got


def test_a_redraw_with_nothing_changed_on_the_car_keeps_the_drawing_as_it_stands():
    """Every poll re-renders the card. A render that changes something else -
    the battery here - draws the car as it already stood, with no move and no
    flash."""
    got = _evaluate(r"""async () => {
        const frames = () => new Promise((r) => requestAnimationFrame(
          () => requestAnimationFrame(() => setTimeout(r, 0))));
        const el = document.createElement("geely-card-top");
        document.body.appendChild(el);
        el.setConfig({});
        const cls = () => el.shadowRoot.querySelector(".cartop").getAttribute("class").split(/\s+/);
        el.hass = window.mkHass({ driverDoor: "on" });
        const node = el.shadowRoot.querySelector(".cartop");
        const h = window.mkHass({ driverDoor: "on" });
        h.states["sensor.car_battery"].state = "62";
        el.hass = h;
        const redrawn = el.shadowRoot.querySelector(".cartop") !== node;
        const at_once = cls();
        await frames();
        return { redrawn, at_once, after: cls() };
    }""")
    assert got["redrawn"], got
    assert "d-fl" in got["at_once"] and "flash" not in got["at_once"], got
    assert "d-fl" in got["after"] and "flash" not in got["after"], got


def test_a_card_hidden_by_a_condition_comes_back_drawing_the_car_as_it_is():
    """Home Assistant keeps handing state to a card that a condition has taken
    off the page. A door that shut meanwhile must not stand open when the card
    is shown again."""
    got = _evaluate(r"""async () => {
        const frames = () => new Promise((r) => requestAnimationFrame(
          () => requestAnimationFrame(() => setTimeout(r, 0))));
        const el = document.createElement("geely-card-top");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = window.mkHass({ driverDoor: "on" });
        await frames();
        el.remove();
        el.hass = window.mkHass({});
        await frames();
        document.body.appendChild(el);
        await frames();
        return el.shadowRoot.querySelector(".cartop").getAttribute("class").split(/\s+/);
    }""")
    assert "d-fl" not in got, got


def test_an_unread_lock_neither_unfolds_the_mirrors_nor_flashes():
    """In an outage the lock reads unavailable. That is not an unlock: the
    mirrors stay folded, and coming back locked plays no flash. A real unlock
    after the outage still flashes."""
    got = _evaluate(r"""async () => {
        const frames = () => new Promise((r) => requestAnimationFrame(
          () => requestAnimationFrame(() => setTimeout(r, 0))));
        const el = document.createElement("geely-card-top");
        document.body.appendChild(el);
        el.setConfig({});
        const cls = () => el.shadowRoot.querySelector(".cartop").getAttribute("class").split(/\s+/);
        const lock = (state) => {
          const h = window.mkHass({});
          h.states["lock.car_doors"].state = state;
          return h;
        };
        el.hass = lock("locked");
        el.hass = lock("unavailable");
        await frames();
        const outage = cls();
        el.hass = lock("locked");
        await frames();
        const back = cls();
        el.hass = lock("unavailable");
        await frames();
        el.hass = lock("unlocked");
        await frames();
        const unlocked = cls();
        return { outage, back, unlocked };
    }""")
    assert "locked" in got["outage"] and "flash" not in got["outage"], got
    assert "locked" in got["back"] and "flash" not in got["back"], got
    assert "locked" not in got["unlocked"] and "flash" in got["unlocked"], got


def test_the_mirrors_stay_out_while_a_locked_car_drives():
    """A car that locks itself at speed is still driving: the lamps are on
    and the mirrors stay out. Parked and locked, they fold."""
    probe = "el.shadowRoot.querySelector('.cartop').getAttribute('class').split(/\\s+/)"
    driving = _mount("geely-card-top", probe, speed="50")
    assert "lights" in driving and "locked" not in driving, driving
    parked = _mount("geely-card-top", probe)
    assert "locked" in parked and "lights" not in parked, parked


def test_a_tire_threshold_of_zero_turns_that_alarm_off():
    got = _mount("geely-card-top", _TOP_STATE, cfg={"tire_low": 0},
                 tires=["165", "40", "230", "230"])
    assert got["tyres"] == {"fl": "", "fr": "flat", "rl": "", "rr": ""}, got["tyres"]
    got = _mount("geely-card-top", _TOP_STATE, cfg={"tire_flat": 0},
                 tires=["165", "40", "230", "230"])
    assert got["tyres"] == {"fl": "low", "fr": "low", "rl": "", "rr": ""}, got["tyres"]


def test_the_top_view_reads_the_tires_kpa_attribute_before_the_display_unit():
    """The integration's tire sensors carry the reading in kPa as an
    attribute. A display unit relabelled by hand cannot silence the alarm."""
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card-top");
        document.body.appendChild(el);
        el.setConfig({});
        const h = window.mkHass({});
        const t = h.states["sensor.car_tire_front_left"];
        t.state = "1650"; t.attributes = { unit_of_measurement: "mbar", kPa: 165 };
        el.hass = h;
        return [...el.shadowRoot.querySelectorAll('.cartop .tyre')]
          .map((g) => g.classList[1] + ":" + (g.classList[2] || ""));
    }""")
    assert "fl:low" in got, got


def test_the_cars_own_cable_flag_draws_the_cable():
    """On an E2 whose wallbox a relay switches off, the connection reads
    unplugged with the cable in, and the car's own flag says plugged (#129)."""
    got = _evaluate(r"""() => {
        const el = document.createElement("geely-card-top");
        document.body.appendChild(el);
        el.setConfig({});
        const h = window.mkHass({});
        h.states["binary_sensor.car_plugged_in_reported"] =
          { entity_id: "binary_sensor.car_plugged_in_reported", state: "on", attributes: {} };
        el.hass = h;
        return el.shadowRoot.querySelector(".cartop").getAttribute("class").split(/\s+/);
    }""")
    assert "plugged" in got, got
