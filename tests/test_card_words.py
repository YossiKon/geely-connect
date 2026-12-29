"""The cards' other languages: one file each, fetched by the page that reads in it.

Six languages are in the card files themselves; the others are in card_words/,
served by cards.GeelyWordsView. The cases in a browser serve the files as Home
Assistant does, and skip themselves where playwright or its Chromium is missing.
"""
import asyncio
import json
import os
import re

from conftest import PKG
from test_card_3d import (FILE, MAIN, QUERY, _READY, _browse, _main_dictionaries,
                          _words)
from test_cards import _cards, _Hass, _Req
from test_cards_in_a_browser import _evaluate, _source

FOLDER = os.path.join(PKG, "card_words")
FORM = os.path.join(PKG, "geely-card-form.js")
HOLE = re.compile(r"\{(\w+)\}")


def _listed():
    """The languages geely-card.js asks for a file for."""
    return re.findall(r'"([a-z]{2})"', re.search(
        r"const MORE_WORDS = \[(.*?)\];", _source(MAIN), re.S)[1])


def _files():
    return {name[:-5]: json.loads(_source(os.path.join(FOLDER, name)))
            for name in sorted(os.listdir(FOLDER))}


def _english():
    return {**_main_dictionaries()["en"], **_words(_source(FILE))["en"], **_words(_source(FORM))["en"]}


# ------------------------------------------------------------------ the files ---

def test_the_card_asks_for_the_languages_there_are():
    assert _listed() == sorted(_files()), set(_listed()) ^ set(_files())
    both = set(_listed()) & set(_main_dictionaries())
    assert not both, f"in the card itself already: {both}"


def test_every_language_file_has_every_word():
    """A gap reads in English, and nobody who does not know the language sees
    that it is one. A hole that is left out loses its number; one that is made
    up is drawn with its braces. Grammar may need the trunk's own word where
    English fills one in."""
    english = _english()
    for lang, table in _files().items():
        assert list(table) == list(english), (lang, set(table) ^ set(english))
        for key, text in table.items():
            want = set(HOLE.findall(english[key])) - {"plural"}
            got = set(HOLE.findall(text))
            assert got == want or (want == {"word"} and not got), (lang, key, text)
            assert text.strip() == text and text, (lang, key)
            # They go into the page as they are, tags and all.
            tags = lambda s: re.sub(r" dir='ltr'", "", " ".join(re.findall(r"<[^>]*>", s)))
            assert tags(text) == tags(english[key]), (lang, key, text)


def test_no_language_file_has_a_hidden_mark():
    """Written as escapes, as in the card files."""
    for lang in _files():
        src = _source(os.path.join(FOLDER, lang + ".json"))
        assert not re.search("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\u00ad]", src), lang


def test_an_action_and_its_opposite_never_read_alike():
    pairs = [("action.lock", "action.unlock"), ("action.open", "action.close"),
             ("action.start_charging", "action.stop_charging"), ("chip.locked", "chip.unlocked"),
             ("action.rapid_heat", "action.rapid_cool"), ("topview.open", "topview.closed"),
             ("topview.tire_low", "topview.tire_flat"), ("card3d.ask_lock", "card3d.ask_unlock"),
             ("card3d.ask_start", "card3d.ask_stop"), ("card3d.climate_on", "card3d.climate_off"),
             ("card3d.ask_open_windows", "card3d.ask_close_windows"), ("action.frunk", "boot.boot"),
             ("card3d.release", "card3d.cancel"), ("label.start", "label.end"), ("level.low", "level.high")]
    tables = {**_files(), **{lang: {**table, **_words(_source(FILE))[lang]}
                             for lang, table in _main_dictionaries().items()}}
    for lang, table in tables.items():
        for a, b in pairs:
            assert table[a].casefold() != table[b].casefold(), (lang, a, b, table[a])


# ------------------------------------------------------------------ the route ---

def test_the_words_have_a_route_of_their_own():
    c = _cards()
    view = c.GeelyWordsView()
    assert view.requires_auth is False and view.url == "/geely_connect/card_words/{lang}.json"
    for lang in ("de", "ar"):
        got = asyncio.run(view.get(_Req(_Hass(), Accept_Encoding="gzip"), lang))
        assert got.status == 200 and got.content_type == "application/json"
        assert got.headers["Content-Encoding"] == "gzip" and got.headers["Cache-Control"] == "no-cache"
        again = asyncio.run(view.get(_Req(_Hass(), If_None_Match=got.headers["ETag"]), lang))
        assert again.status == 304 and not again.body
        plain = asyncio.run(view.get(_Req(_Hass()), lang))
        assert json.loads(plain.body) == _files()[lang]


def test_the_route_names_no_other_file():
    view = _cards().GeelyWordsView()
    for lang in ("xx", "..", "../manifest", "d", "deu", "DE", "de/..", "d%"):
        assert asyncio.run(view.get(_Req(_Hass()), lang)).status == 404, lang


def test_home_assistant_takes_the_route():
    from aiohttp import web
    app = web.Application()
    view = _cards().GeelyWordsView()
    app.router.add_route("get", view.url, view.get, name=view.name)
    assert [r.canonical for r in app.router.resources()] == [view.url]


# --------------------------------------------------------------- in a browser ---

_CARDS = """([tags, lang, width]) => {
    window.warned = [];
    document.body.innerHTML = "";
    window.els = tags.map((tag) => {
        const el = document.createElement(tag);
        el.style.cssText = `display:block;width:${width}px`;
        document.body.appendChild(el);
        el.setConfig({ animations: false });
        const h = window.mkHass({ doors: { door_driver: "on" } });
        h.locale = { language: lang };
        el.hass = h;
        return el;
    });
    window.lock = () => {
        const span = els[0].shadowRoot.querySelector('[data-act="lock"] span');
        return span && span.textContent;
    };
}"""
_TWO = ["geely-card", "geely-card-compact"]


def test_a_page_gets_the_file_of_its_language_and_no_other():
    """Once, however many cards there are, with the query the card came with;
    and none for a language the card has itself, or nobody has."""
    german = _files()["de"]["action.lock"]

    def run(page, asked):
        seen = {}
        for lang in ("en", "he", "pt-BR", "xx", "de-AT", "de"):
            before = len(asked)
            page.evaluate(_CARDS, [_TWO, lang, 420])
            page.wait_for_function("() => lock()", timeout=8000)
            seen[lang] = (page.evaluate("() => lock()"), asked[before:])
        return seen

    seen = _browse(run)
    for lang in ("en", "he", "pt-BR", "xx"):
        assert seen[lang][1] == [], (lang, seen[lang])
    assert seen["xx"][0] == "Lock" and seen["en"][0] == "Lock"
    assert seen["de-AT"] == (german, [f"/geely_connect/card_words/de.json{QUERY}"]), seen["de-AT"]
    assert seen["de"] == (german, []), "held for the page's life"


def _held(page):
    """The requests for the German words, kept without an answer."""
    held = []
    page.route("**/card_words/de.json*", lambda route: held.append(route))
    return held


def _give(route):
    route.fulfill(status=200, content_type="application/json",
                  body=_source(os.path.join(FOLDER, "de.json")))


def test_the_first_drawing_waits_for_the_words_a_second_at_most():
    """No flash of English where the file comes at once, and no empty card where
    it does not. When it comes, the cards are drawn again, though no state moved."""
    german = _files()["de"]["action.lock"]

    def run(page, asked):
        held = _held(page)
        took = page.evaluate("async (arg) => { const t0 = performance.now(); (" + _CARDS + """)(arg);
            const empty = els.every((el) => !el.shadowRoot.querySelector(".shell"));
            while (!lock() && performance.now() - t0 < 8000) await new Promise((next) => setTimeout(next, 20));
            return [empty, performance.now() - t0]; }""", [_TWO, "de", 420])
        late = page.evaluate("() => lock()")
        _give(held[0])
        page.wait_for_function("(w) => lock() === w", arg=german, timeout=8000)
        return took, late, len(held)

    (empty, ms), late, times = _browse(run)
    assert empty and 900 < ms < 3500, (empty, ms)
    assert late == "Lock" and times == 1, (late, times)


def test_a_file_that_cannot_be_had_leaves_the_cards_in_english():
    """And is asked for again a minute later, for every card on the page, so that
    a tablet on the wall gets its words after a restart that came in between.
    What is no table of words is no answer either."""
    german = _files()["de"]["action.lock"]
    quick = """() => {
        const real = window.setTimeout;
        window.setTimeout = (fn, ms, ...rest) => real(fn, { 60000: 300, 120000: 600 }[ms] || ms, ...rest);
        window.says = () => els.map((el) => el.shadowRoot.querySelector('[data-act="lock"] span').textContent);
    }"""

    def run(page, asked):
        said = []
        page.on("console", lambda m: said.append(m.text) if m.type == "warning" else None)
        page.evaluate(quick)
        page.route("**/card_words/de.json*", lambda route: route.fulfill(
            status=200, content_type="application/json", body="{}"), times=1)
        page.route("**/card_words/de.json*", lambda route: route.fulfill(status=404, body="gone"), times=1)
        page.evaluate(_CARDS, [_TWO, "de", 420])
        page.wait_for_function("() => lock()", timeout=8000)
        english = page.evaluate("() => says()")
        page.wait_for_function("(w) => says().every((s) => s === w)", arg=german, timeout=8000)
        return english, said

    english, said = _browse(run)
    assert english == ["Lock", "Lock"], english
    assert [s.split(": ", 2)[-1] for s in said] == ["HTTP 404", "no words in it"], said


def test_the_first_tap_shows_its_question_while_the_words_are_asked_for():
    """A drawing that waited for them held "sure?" back, and a second tap sent
    the Unlock that nobody had been asked about."""
    def run(page, asked):
        page.evaluate(_CARDS, [_TWO, "en", 420])
        page.wait_for_function("() => lock()", timeout=8000)
        held = _held(page)
        return page.evaluate("""() => {
            const el = els[0], says = () => el.shadowRoot.querySelector('[data-act="unlock"] span').textContent;
            el.hass = { ...el._hass, locale: { language: "de" } };
            const before = says();
            el._onAction("unlock");
            return [before, says(), el._hass.serviceCalls.length];
        }"""), len(held)

    (before, after, sent), asked = _browse(run)
    assert (before, after, sent) == ("Unlock", "sure?", 0), (before, after, sent)


def test_the_3d_card_changes_its_frame_too_when_the_words_come_late():
    """The tiles were in German, and what a screen reader says of the car and
    the names of the zoom buttons stayed in English."""
    german = _files()["de"]

    def run(page, asked):
        held = _held(page)
        page.evaluate("""() => { window.it = garage({}, { animations: false });
                                 it.set({}, { locale: { language: "de" } }); }""")
        page.wait_for_function(_READY, timeout=20000)
        frame = "() => [...it.root().querySelectorAll('.view, .zoom button, [data-zoom]')]" \
                ".flatMap((el) => [el.getAttribute('aria-label'), el.title]).filter(Boolean)"
        page.wait_for_function("() => it.root().querySelector('.view')", timeout=8000)
        before = page.evaluate(frame)
        _give(held[0])
        page.wait_for_function("(w) => it.root().textContent.includes(w)",
                               arg=german["card3d.doors"], timeout=8000)
        return before, page.evaluate(frame)

    before, after = _browse(run)
    assert before and not set(before) & set(after), (before, after)
    assert german["card3d.view"] in after and german["card3d.closer"] in after, after


def test_a_page_with_no_address_of_its_own_gets_english():
    """Nothing can be fetched from there, and trying must not cost the card."""
    got = _evaluate("""async () => {
        const el = document.createElement("geely-card");
        document.body.appendChild(el);
        el.setConfig({});
        el.hass = { ...window.mkHass({}), locale: { language: "de" } };
        await new Promise((done) => setTimeout(done, 50));
        return [location.href, el.shadowRoot.querySelector('[data-act="lock"] span').textContent];
    }""")
    assert got == ["about:blank", "Lock"], got


def test_an_arabic_page_reads_from_the_right_in_arabic():
    def run(page, asked):
        page.evaluate("() => { document.documentElement.dir = 'rtl'; }")
        page.evaluate(_CARDS, [_TWO, "ar", 420])
        page.wait_for_function("() => lock()", timeout=8000)
        return page.evaluate("""() => [lock(), els[0]._fromRight(), els[0]._iso('7.4 kW'),
            getComputedStyle(els[0].shadowRoot.querySelector('[data-act="lock"] span')).letterSpacing]""")

    word, right, iso, spacing = _browse(run)
    assert word == _files()["ar"]["action.lock"] and right is True
    assert spacing in ("normal", "0px"), "its letters are joined"
    assert iso == "\u20687.4 kW\u2069", iso


def test_capitals_are_written_as_the_language_writes_them():
    """Greek ones have no accent, and a Turkish i keeps its dot."""
    def run(page, asked):
        got = {}
        for lang in ("el", "tr", "de", "en", "xx"):
            page.evaluate(_CARDS, [["geely-card-top"], lang, 420])
            page.wait_for_function("() => lock()", timeout=8000)
            got[lang] = page.evaluate("() => els[0]._caps('\u03ba\u03b1\u03c0\u03cc tire')")
            if lang == "el":
                drawn = page.evaluate("() => [...els[0].shadowRoot.querySelectorAll('.tv-lab')].map((n) => n.textContent)")
        return got, drawn

    got, drawn = _browse(run)
    assert "\u039a\u0391\u03a0\u039f" in drawn, drawn                 # the hood
    assert not set("".join(drawn)) & set("\u0386\u0388\u0389\u038a\u038c\u038e\u038f"), drawn
    assert got["el"].startswith("\u039a\u0391\u03a0\u039f "), got
    assert got["tr"].endswith(" T\u0130RE"), got
    assert {got[lang][-4:] for lang in ("de", "en", "xx")} == {"TIRE"}, got


# ------------------------------------------------- a card with its own language ---

# Two of each card side by side, one with a `language:` of its own.
_OWN = """([tags, page, own]) => {
    document.body.innerHTML = "";
    document.dir = ["he", "ar"].includes(page) ? "rtl" : "ltr";
    const put = (tag, config) => {
        const el = document.createElement(tag);
        el.style.cssText = "display:block;width:420px";
        document.body.appendChild(el);
        el.setConfig({ animations: false, ...config });
        const h = window.mkHass({ doors: { door_driver: "on" } });
        h.locale = { language: page };
        el.hass = h;
        return el;
    };
    window.pairs = tags.map((tag) => [put(tag, { language: own }), put(tag, {})]);
    window.is = (el) => {
        const at = (s) => el.shadowRoot.querySelector(s), b = at('[data-act="lock"], [data-act="unlock"]');
        if (!b) return null;
        const row = [...b.parentElement.children].map((n) => n.getBoundingClientRect().left);
        return { word: (b.querySelector("span") || {}).textContent, title: b.title, dir: el.getAttribute("dir"),
                 laid: getComputedStyle(at(".shell")).direction, first: row[0] < row[1] ? "left" : "right" };
    };
}"""
_ALL = ["geely-card", "geely-card-compact", "geely-card-top", "geely-card-strip", "geely-card-mini"]


def test_a_card_speaks_the_language_in_its_config():
    """`language:` is one card's, whatever the page's: its words, and the side it
    is laid out from. The card beside it stays the page's."""
    words = {"en": _main_dictionaries()["en"], "he": _main_dictionaries()["he"], "de": _files()["de"]}

    def run(page, asked):
        got = {}
        for at, own in (("en", "he"), ("he", "en"), ("en", "de"), ("he", "de")):
            page.evaluate(_OWN, [_ALL, at, own])
            page.wait_for_function("() => pairs.flat().every(is)", timeout=8000)
            got[at, own] = page.evaluate("() => pairs.map((pair) => pair.map(is))")
        return got, [a for a in asked if "card_words" in a]

    got, asked = _browse(run)
    assert asked == [f"/geely_connect/card_words/de.json{QUERY}"], asked
    sides = {"he": ("rtl", "right")}
    for (at, own), pairs in got.items():
        for tag, (mine, other) in zip(_ALL, pairs):
            for card, lang in ((mine, own), (other, at)):
                where = (at, own, tag, card)
                laid, first = sides.get(lang, ("ltr", "left"))
                assert (card["laid"], card["first"]) == (laid, first), where
                assert words[lang]["action.unlock"] in (card["word"], card["title"]) \
                    or words[lang]["action.lock"] in (card["word"], card["title"]), where
            assert mine["dir"] == sides.get(own, ("ltr",))[0] and other["dir"] is None, (at, own, tag)


def test_the_language_is_read_however_it_is_spelled():
    """As Home Assistant's own tags are, and in capitals. One nobody has is English,
    and an empty one is the page's."""
    def run(page, asked):
        got = {}
        for own in ("DE", "de-AT", "pt-BR", "pt_BR", "PT", "xx", "", None):
            page.evaluate(_OWN, [["geely-card"], "he", own])
            page.wait_for_function("() => pairs.flat().every(is)", timeout=8000)
            got[own] = page.evaluate("() => is(pairs[0][0]).word")
        return got

    got = _browse(run)
    own = _main_dictionaries()
    want = {"DE": _files()["de"], "de-AT": _files()["de"], "pt-BR": own["pt"], "pt_BR": own["pt"],
            "PT": own["pt"], "xx": own["en"], "": own["he"], None: own["he"]}
    assert got == {k: t["action.lock"] for k, t in want.items()}, got


def test_a_change_of_the_language_draws_the_card_again():
    """In the card editor's preview: no state moves then."""
    def run(page, asked):
        page.evaluate(_OWN, [["geely-card-compact"], "en", "he"])
        page.wait_for_function("() => pairs.flat().every(is)", timeout=8000)
        return page.evaluate("""() => { const el = pairs[0][0], out = [is(el)];
            for (const language of ["en", "bg", undefined]) { el.setConfig({ language }); out.push(is(el)); }
            return [...out.map((o) => [o.word, o.dir]), ["lang", el.getAttribute("lang")]]; }""")

    own = _main_dictionaries()
    assert _browse(run) == [[own["he"]["action.lock"], "rtl"], [own["en"]["action.lock"], "ltr"],
                            [own["bg"]["action.lock"], "ltr"], [own["en"]["action.lock"], None], ["lang", None]]


def test_a_time_is_written_in_the_card_s_language_by_the_profile_s_clock():
    """12 or 24 hours is a choice of the profile's, or of the browser's where the
    profile leaves it to that; the words round the hour are the card's."""
    def run(page, asked):
        return page.evaluate("""() => {
            const el = document.createElement("geely-card");
            document.body.appendChild(el);
            const time = (language, locale) => {
                el.setConfig({ language });
                el.hass = { ...window.mkHass({}), locale };
                return el._clock(new Date(2026, 11, 22, 18, 5)).replace(/[\\u00a0\\u202f]/g, " ");
            };
            const at = (time_format, language = "en") => ({ language, time_format });
            return [time("fi", at("24")), time("fi", at("12")), time("fi", at("language")), time("fi", at("system")),
                    time("en", at("language", "fi")), time("en", at("system", "fi")), time("pt_BR", at("24")),
                    time("no such tag", at("24", "fi")), time(undefined, at("system", "fi"))];
        }""")

    got = _browse(run, context={"locale": "en-US"})
    twelve = got[1]
    assert twelve.startswith("06.05") or twelve.startswith("6.05"), got
    assert got == ["18.05", twelve, twelve, twelve, "18:05", "06:05 PM", "18:05", "18.05", "06:05 PM"], got


def test_capitals_are_the_card_s_language_s_in_any_page():
    """The browser writes them by the language of the element, which was the
    page's: a Greek card kept its accents in an English one, and lost its
    Turkish dots."""
    def run(page, asked):
        got = {}
        for at, own in (("en", "el"), ("en", "tr"), ("tr", "en"), ("en", None)):
            page.evaluate("(at) => { document.documentElement.lang = at; }", at)
            page.evaluate(_OWN, [["geely-card"], at, own])
            page.wait_for_function("() => pairs.flat().every(is)", timeout=8000)
            got[at, own] = page.evaluate("""() => { const el = pairs[0][0];
                const said = el.shadowRoot.querySelector('.act[data-act="unlock"] span');
                return [el.getAttribute("lang"), said.innerText]; }""")
        return got

    got = _browse(run)
    words = {"en": _main_dictionaries()["en"], **_files()}
    assert got["en", "el"][0] == "el" and got["en", "tr"][0] == "tr" and got["tr", "en"][0] == "en", got
    assert got["en", None][0] is None, got
    assert not set(got["en", "el"][1]) & set("\u0386\u0388\u0389\u038a\u038c\u038e\u038f"), got
    assert ("\u0130" in got["en", "tr"][1]) == ("i" in words["tr"]["action.unlock"]), got
    assert got["tr", "en"][1] == "UNLOCK", got


def test_the_pop_ups_of_a_card_have_its_language_and_its_side():
    def run(page, asked):
        page.evaluate(_OWN, [["geely-card-compact"], "en", "he"])
        page.wait_for_function("() => pairs.flat().every(is)", timeout=8000)
        return page.evaluate("""() => {
            const out = [];
            for (const el of pairs[0]) {
                el._openFullCard();
                const full = el._expandCard;
                out.push([full.shadowRoot.querySelector('[data-act="lock"] span').textContent,
                          getComputedStyle(full.shadowRoot.querySelector(".shell")).direction]);
                el._expandDialog.close();
                el._openWindowsMenu();
                const menu = el._windowsMenu;
                out.push([menu.querySelector("h4").textContent, getComputedStyle(menu).direction, menu.getAttribute("lang")]);
                menu.close();
            }
            return out;
        }""")

    own = _main_dictionaries()
    assert _browse(run) == [
        [own["he"]["action.lock"], "rtl"], [own["he"]["label.windows"], "rtl", "he"],
        [own["en"]["action.lock"], "ltr"], [own["en"]["label.windows"], "ltr", None]]


def test_a_schedule_reads_from_the_card_s_side():
    """Who reads from the right may take a range from either end, so an arrow says
    which way it goes: by the card's side, not the page's."""
    def run(page, asked):
        got = {}
        for at, own in (("en", "he"), ("he", "en"), ("he", None), ("en", None)):
            page.evaluate(_OWN, [["geely-card"], at, own])
            page.wait_for_function("() => pairs.flat().every(is)", timeout=8000)
            got[at, own] = page.evaluate("""() => pairs[0][0]._schedule(
                { state: "22:00:00" }, { state: "06:00:00" }, { state: "on" })""")
        return got

    arrows = {key: "\u2192" in text for key, text in _browse(run).items()}
    assert arrows == {("en", "he"): True, ("he", "en"): False, ("he", None): True, ("en", None): False}


def test_the_3d_card_speaks_the_language_in_its_config():
    german = _files()["de"]

    def run(page, asked):
        page.evaluate("() => { window.it = garage({}, { animations: false, language: 'de' }); }")
        page.wait_for_function(_READY, timeout=20000)
        page.wait_for_function("(w) => it.root().textContent.includes(w)", arg=german["card3d.doors"], timeout=8000)
        german_view = page.evaluate("() => it.root().querySelector('.view').getAttribute('aria-label')")
        page.evaluate("() => it.card.setConfig({ animations: false, language: 'he' })")
        return german_view, page.evaluate("""() => [it.root().querySelector('.view').getAttribute('aria-label'),
            getComputedStyle(it.root().querySelector('.shell')).direction]""")

    view, (hebrew, side) = _browse(run)
    assert view == german["card3d.view"]
    assert (hebrew, side) == (_words(_source(FILE))["he"]["card3d.view"], "rtl")


def test_a_state_that_is_a_word_is_in_the_card_s_language():
    """The charger's and the engine's row and the lock between two states had
    Home Assistant's word: the profile's language, or English in every one."""
    states = {"sensor.car_charger_connection": {"Disconnected": "state.unplugged", "Plugged in": "chip.plugged_in",
                                                "Charging": "action.charging"},
              "sensor.car_engine_state": {"Off": "state.engine_off", "engine-off": "state.engine_off",
                                          "Running": "state.engine_running", "engine-running": "state.engine_running"},
              "lock.car_doors": {s: f"state.{s}" for s in ("locking", "unlocking", "unavailable", "unknown")}}

    def run(page, asked):
        return page.evaluate("""([states, langs]) => {
            const out = [];
            const cards = Object.keys(states).flatMap((id) => (id.startsWith("lock.")
                ? ["geely-card-compact", "geely-card-strip", "geely-card-mini"] : ["geely-card", "geely-card-top"])
                .map((tag) => [id, document.body.appendChild(document.createElement(tag))]));
            for (const language of langs) {
                for (const [id, el] of cards) {
                    el.setConfig({ language, driving_lock: false });
                    for (const [state, key] of Object.entries(states[id])) {
                        const h = window.mkHass({ fuel: {} });
                        h.locale = { language: "en" };
                        h.formatEntityState = (st) => `HA:${st.state}`;
                        h.states[id] = { entity_id: id, state, attributes: {} };
                        el.hass = h;
                        out.push([language, key, el._t(key), el.shadowRoot.textContent.includes(`HA:${state}`),
                                  el.shadowRoot.textContent.includes(el._t(key))]);
                    }
                }
            }
            return out;
        }""", [states, ["en", "he"]])

    own = _main_dictionaries()
    got = _browse(run)
    assert len(got) == 2 * (2 * 3 + 2 * 4 + 3 * 4)
    for lang, key, word, ha, ours in got:
        assert word == own[lang][key] and ours and not ha, (lang, key, word, ha, ours)


# What of a card's text its place is too small for: past the card's edge, or cut.
_FIT = """() => els.map((el) => {
    const shell = el.shadowRoot.querySelector(".shell"), box = shell.getBoundingClientRect(), bad = [];
    shell.querySelectorAll("*").forEach((n) => {
        if (n.closest("svg") || !n.textContent.trim() || [...n.children].some((c) => c.textContent.trim())) return;
        const cs = getComputedStyle(n), r = n.getBoundingClientRect();
        if (cs.display === "none" || cs.visibility === "hidden" || !r.width) return;
        const text = n.textContent.trim().slice(0, 40);
        if (r.right > box.right + 1 || r.left < box.left - 1) bad.push(["past the card", text]);
        else if (cs.overflowX !== "visible" && n.scrollWidth > n.clientWidth + 1) bad.push(["cut", text]);
    });
    return [el.localName, bad];
})"""


def test_every_language_fits_the_cards():
    """At the width of a phone and of a narrow column, in each card that has
    words on it. A label a little too long is set tighter and then cut with
    dots, which is what the cards do; none may leave its card."""
    langs = _listed()

    def run(page, asked):
        found = []
        for lang in langs:
            for width in (420, 330):
                page.evaluate(_CARDS, [["geely-card", "geely-card-top", "geely-card-compact",
                                        "geely-card-strip", "geely-card-mini"], lang, width])
                page.wait_for_function("() => lock()", timeout=8000)
                page.evaluate("() => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(ok)))")
                found += [(lang, width, tag, bad) for tag, bad in page.evaluate(_FIT) if bad]
        return found

    past = [(lang, width, tag, b) for lang, width, tag, bad in _browse(run) for b in bad
            if b[0] == "past the card"]
    assert not past, past
