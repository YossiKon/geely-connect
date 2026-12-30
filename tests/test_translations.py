"""The setup and options dialogs' text - strings.json and translations/*.json.

Nothing checked these files, and one fault was living in two of them: the
first setup step's description carried `\\n\\n` - an escaped backslash in the
JSON - so Home Assistant printed the characters `\\n\\n` where a paragraph
break belonged. The Bulgarian translation was the one that noticed (#91).

CONTRIBUTING asks for identical key sets across the files, and nothing enforced
that either - four of the six turned out to predate the whole new-platform
setup flow, since translated. A translation missing a key shows English in
that one field, and nobody who does not read the language will notice.
"""
import glob
import json
import os
import re

from conftest import load

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "custom_components", "geely_connect")
TOKEN = re.compile(r"\{(\w+)\}")

# Keys a translation may still leave to English, by file. Empty: the gaps that
# were there when this check arrived - the new-platform setup flow, the
# reconfigure step and the x-vin repair in ar, fr, he and ru, and the repair in
# th - are translated. Kept so a future gap is a decision someone writes down,
# not something nobody notices.
KNOWN_GAPS: dict[str, frozenset] = {}


def _load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _flat(tree, prefix=""):
    out = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            out.update(_flat(value, prefix + key + "."))
        else:
            out[prefix + key] = value
    return out


def _tables():
    paths = [os.path.join(PKG, "strings.json")] + sorted(
        glob.glob(os.path.join(PKG, "translations", "*.json")))
    assert len(paths) > 2, paths
    return {os.path.relpath(p, PKG): _flat(_load(p)) for p in paths}


def test_no_dialog_shows_an_escaped_line_break():
    for name, table in _tables().items():
        for key, text in table.items():
            assert "\\n" not in text, (
                f"{name} {key} holds a literal backslash-n, which the dialog "
                f"prints as two characters - write \\n in the JSON, not \\\\n")


def test_every_translation_has_the_english_key_set_and_placeholders():
    english = _flat(_load(os.path.join(PKG, "translations", "en.json")))
    assert len(english) > 40, len(english)
    for name, table in _tables().items():
        known = KNOWN_GAPS.get(os.path.basename(name), frozenset())
        missing = set(english) - set(table)
        assert not missing - known, f"{name} is missing {sorted(missing - known)}"
        assert not known - missing, (
            f"{name} now translates {sorted(known - missing)} - take them off "
            f"KNOWN_GAPS")
        extra = sorted(set(table) - set(english))
        assert not extra, f"{name} has keys English does not: {extra}"
        for key, text in table.items():
            assert text.strip(), f"{name} {key} is empty"
            # Home Assistant fills these in. One a translation invents is
            # printed in braces; one it drops loses the email or car name the
            # sentence was about.
            assert set(TOKEN.findall(text)) == set(TOKEN.findall(english[key])), (
                f"{name} {key} has placeholders {sorted(TOKEN.findall(text))}, "
                f"English has {sorted(TOKEN.findall(english[key]))}")


# Keys a translation may keep word for word from the English, by file: a name,
# or a sentence someone decided to leave in English for now - written down here,
# like KNOWN_GAPS above, and taken off once translated. A sentence copied over
# from en.json passes the key check and shows English to everyone reading that
# language: #100's two strings sat that way in six of the seven translations
# until a Thai reader noticed (#110). Values of one or two words (Email,
# Options, Geely Connect) are not checked.
SAME_AS_ENGLISH_OK: dict[str, frozenset] = {}


def _words(text):
    return " ".join(text.split()) if isinstance(text, str) else text


def test_no_translation_leaves_a_sentence_in_english():
    english = _flat(_load(os.path.join(PKG, "translations", "en.json")))
    for path in sorted(glob.glob(os.path.join(PKG, "translations", "*.json"))):
        name = os.path.basename(path)
        if name == "en.json":
            continue
        allowed = SAME_AS_ENGLISH_OK.get(name, frozenset())
        copied = {
            key for key, text in _flat(_load(path)).items()
            if isinstance(text, str) and len(text.split()) > 2
            and _words(text) == _words(english.get(key))}
        assert not copied - allowed, (
            f"{name} still has the English text for {sorted(copied - allowed)} "
            f"- translate it, or list it for {name} in SAME_AS_ENGLISH_OK")
        assert not allowed - copied, (
            f"{name} now translates {sorted(allowed - copied)} - take them off "
            f"SAME_AS_ENGLISH_OK")


# Home Assistant looks for a profile's own language and then for English, so a
# language with a sister gets the sister's words in a file of its own.
SHARED = {"es-419.json": "es.json", "pt.json": "pt-BR.json", "sr.json": "sr-Latn.json"}


def test_the_setup_speaks_the_cards_languages():
    names = {os.path.basename(p) for p in glob.glob(os.path.join(PKG, "translations", "*.json"))}
    with open(os.path.join(PKG, "geely-card.js"), encoding="utf-8") as f:
        src = f.read()
    cards = {"en", "th", "it", "bg", "pt", "he", *re.findall(
        r'"([a-z]{2})"', re.search(r"const MORE_WORDS = \[(.*?)\];", src, re.S)[1])}
    assert {name.split(".")[0].split("-")[0] for name in names} == cards
    for name, of in SHARED.items():
        assert _load(os.path.join(PKG, "translations", name)) == _load(
            os.path.join(PKG, "translations", of)), f"{name} is to be {of}"


def test_what_stands_in_english_on_the_screen_is_named_so():
    """The names of entities, files and hosts are in English in every language:
    a text that translates one sends its reader to look for what is not there."""
    english = _flat(_load(os.path.join(PKG, "translations", "en.json")))
    fixed = ("secrets.yaml", "geely_password_key", "geely_eu_app_keys.json",
             "docs/LOCAL-EU-KEYS.md", "homeassistant.update_entity", "captcha4.geely.com", "zeekrlife.com", "x-vin",
             "Refresh Data")
    for name, table in _tables().items():
        for key, text in table.items():
            for word in fixed:
                # Between letters it is another word: "European", "Normale".
                there = [bool(re.search(rf"(?<![A-Za-z]){word}(?![A-Za-z])", t)) for t in (text, english[key])]
                assert there[0] == there[1], (name, key, word)
            assert text.count("**") == english[key].count("**"), (name, key)
            assert text.count("\n\n") == english[key].count("\n\n"), (name, key)


def _choices(table):
    """What each choice of the setup is called in a language: its label without
    the picture before it and the words in brackets after it."""
    start = "selector."
    return {key[len(start):].replace(".options.", "."): re.sub(r"^\W+ ", "", re.split(r" \(|\uff08", text)[0])
            for key, text in table.items() if key.startswith(start)}


def test_every_choice_of_the_setup_has_its_words():
    """The form sends a list's values and the page words them, so a value with
    no words shows as itself: "super_eco". hassfest takes keys in small letters."""
    const = load("const")
    offered = {f"{field}.{value.lower()}" for field, values in (
        ("platform", const.PLATFORMS), ("poll_mode", const.POLL_PROFILES),
        ("zeekr_region", const.ZEEKR_REGIONS)) for value in values}
    assert len(offered) == 9 and all(re.fullmatch(r"[a-z_]+\.[a-z_]+", key) for key in offered), offered
    for name, table in _tables().items():
        called = _choices(table)
        assert set(called) == offered, (name, set(called) ^ offered)
        assert len(set(called.values())) == len(called), (name, called)


def test_a_text_names_a_choice_as_the_list_shows_it():
    """A text that sends its reader to a choice by any other name sends them to
    look for what is not there: in English, while the lists were in English
    only, and in the list's own words since. In quotes or in bold, so that no
    one reads "manual" as a word of the sentence."""
    named = {
        "config.step.user.data_description.poll_mode": ["poll_mode.manual"],
        "config.error.invalid_credentials": ["zeekr_region.eu"],
        "config.error.not_on_this_backend": ["platform.zeekr"],
        "options.step.init.description": [f"poll_mode.{mode}" for mode in ("eco", "normal", "live", "manual")],
        "issues.car_unknown.description": ["platform.zeekr", "zeekr_region.eu"],
    }
    tables = _tables()
    english = _choices(tables["strings.json"])
    for name, table in tables.items():
        called = _choices(table)
        for key, text in table.items():
            for choice in named.get(key, ()):
                words = re.escape(called[choice])
                assert re.search(rf"(?<!\w){words}(?!\w)", text), (name, key, called[choice])
                if called != english:
                    assert re.search(rf'["\u201c\u201d\u201e\u00ab\u00bb\u300c*] ?{words} ?["\u201c\u201d\u00ab\u00bb\u300d*]', text), (
                        name, key, called[choice])
            if not key.startswith("selector."):
                for choice, words in english.items():
                    there = re.search(rf"(?<!\w){re.escape(words)}(?!\w)", text)
                    assert not there or choice in named.get(key, ()) and called[choice] == words, (name, key, words)


def test_the_polling_mode_is_explained_under_its_field():
    """Above the form it was read in a re-authentication as well, whose form has
    no such field: "pick Manual if that bothers you"."""
    for name, table in _tables().items():
        manual = _choices(table)["poll_mode.manual"]
        assert manual not in table["config.step.user.description"], name
        assert manual in table["config.step.user.data_description.poll_mode"], name


def test_geely_em_s_engine_states_are_shown_as_words():
    """Geely EM says engine-off and engine-running. The sensor leaves them as
    its state; these are what Home Assistant shows for them."""
    for name, table in _tables().items():
        words = {key.rsplit(".", 1)[-1]: text for key, text in table.items()
                 if key.startswith("entity.sensor.engine_state.state.")}
        if name in ("strings.json", os.path.join("translations", "en.json")):
            assert words == {"engine-off": "Off", "engine-running": "Running"}, name
        assert set(words) == {"engine-off", "engine-running"}, name
        assert len({*words.values()}) == 2 and "engine" not in " ".join(
            words.values()).lower(), (name, words)


def test_a_country_that_is_not_on_the_list_is_answered_under_the_field():
    """An owner in Chile looked for it in both forms and asked (#128). A page in
    a language the setup has no words for shows this text in English beside
    a list in its own, so the country is given by its code as well."""
    for name, table in _tables().items():
        text = table["config.step.user.data_description.country_code"]
        assert re.search(r"[(\uff08]GB[)\uff09]", text), (name, text)


def test_an_error_reads_from_the_right_in_hebrew_and_arabic():
    """From 2026.10 Home Assistant gives an alert the direction of its title,
    and a form's error has none: laid out from the left, a sentence that ends
    in docs/LOCAL-EU-KEYS.md came apart. Held between U+2067 and U+2069 it
    reads right in either."""
    for name, table in _tables().items():
        ours = os.path.basename(name) in ("he.json", "ar.json")
        for key, text in table.items():
            held = text.startswith("\u2067") and text.endswith("\u2069")
            assert held == (ours and key.startswith("config.error.")), (name, key)
            assert text.count("\u2067") == text.count("\u2069") == held, (name, key)


def test_strings_json_is_the_english_translation():
    """Home Assistant builds en.json from strings.json; a hand edit to one of
    them alone leaves the other stale."""
    assert _load(os.path.join(PKG, "strings.json")) == _load(
        os.path.join(PKG, "translations", "en.json"))
