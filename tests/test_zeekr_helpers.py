"""At-rest credential encryption in helpers.py.

The zeekr flow stores the account password so the HF session can renew
itself. With a `geely_password_key` in secrets.yaml the value is AES-256-GCM
encrypted ("enc:" prefix); without one it degrades to plaintext with a
warning - the same posture as the integration's existing private-key storage.
"""

import logging
import os
import tempfile

from conftest import have_homeassistant, load
from run import skip


def _helpers():
    if not have_homeassistant():
        skip("homeassistant not installed")
    return load("helpers")


class _Hass:
    def __init__(self, secrets_content=None):
        self._dir = tempfile.mkdtemp(prefix="geely-helpers-")
        if secrets_content is not None:
            with open(os.path.join(self._dir, "secrets.yaml"), "w") as f:
                f.write(secrets_content)
        self.config = type("_Cfg", (), {
            "path": lambda cfg, p: os.path.join(self._dir, p)})()


def test_encrypt_decrypt_roundtrip_with_a_key():
    h = _helpers()
    hass = _Hass(secrets_content="geely_password_key: s3cret-key-123\n")
    stored = h.password_encrypt(hass, "hunter2")
    assert stored.startswith("enc:"), f"expected enc: prefix, got {stored!r}"
    assert "hunter2" not in stored, "plaintext must not appear in the value"
    assert h.password_decrypt(hass, stored) == "hunter2"


def test_encrypt_without_a_key_falls_back_to_plaintext():
    h = _helpers()
    hass = _Hass()  # no secrets.yaml at all
    assert h.password_encrypt(hass, "hunter2") == "hunter2"


def test_a_broken_secrets_yaml_refuses_to_store_the_password_in_clear():
    """A secrets.yaml that exists but cannot be parsed used to count as "no
    key", and the password went into .storage in plain text under a warning
    that said no key was configured. Unknown is not "no": the flow refuses,
    with a message that names the file and never a value."""
    h = _helpers()
    hass = _Hass(secrets_content="::: this is not yaml :::\n\tbroken")
    try:
        h.password_encrypt(hass, "hunter2")
    except h.PasswordKeyError as e:
        assert "hunter2" not in str(e) and "secrets.yaml" in str(e), str(e)
    else:
        raise AssertionError("a broken secrets.yaml stored the password in clear")
    # A file that parses to something other than a mapping is just as unknown.
    try:
        h.password_encrypt(_Hass(secrets_content="- a\n- b\n"), "hunter2")
    except h.PasswordKeyError:
        pass
    else:
        raise AssertionError("a list-shaped secrets.yaml stored the password in clear")
    # An empty file is an explicit "nothing configured", like a missing one.
    assert h.password_encrypt(_Hass(secrets_content=""), "hunter2") == "hunter2"


def test_decrypting_under_a_broken_secrets_yaml_fails_closed_without_raising():
    h = _helpers()
    stored = h.password_encrypt(
        _Hass(secrets_content="geely_password_key: key-a\n"), "hunter2")
    broken = _Hass(secrets_content="::: this is not yaml :::\n\tbroken")
    assert h.password_decrypt(broken, stored) == ""


def test_decrypt_passes_plaintext_through():
    h = _helpers()
    hass = _Hass()
    assert h.password_decrypt(hass, "") == ""
    assert h.password_decrypt(hass, "hunter2") == "hunter2"
    assert h.password_decrypt(hass, "enc:not-a-real-value") == "", \
        "malformed enc: values must not raise"


def test_decrypt_with_the_wrong_key_returns_empty():
    h = _helpers()
    hass_a = _Hass(secrets_content="geely_password_key: key-a\n")
    hass_b = _Hass(secrets_content="geely_password_key: key-b\n")
    stored = h.password_encrypt(hass_a, "hunter2")
    assert h.password_decrypt(hass_b, stored) == "", \
        "wrong key must fail closed, not raise"


def test_decrypt_without_the_key_returns_empty():
    h = _helpers()
    hass_key = _Hass(secrets_content="geely_password_key: key-a\n")
    hass_no_key = _Hass()
    stored = h.password_encrypt(hass_key, "hunter2")
    assert h.password_decrypt(hass_no_key, stored) == ""


def test_a_password_kept_in_the_clear_is_sealed_once_a_key_exists():
    """A key added after the entry did nothing until the password was typed
    in again. What is sealed already, not there, or without a key to seal it
    with, is left as it is without a word. Where it cannot be told, or the
    sealing fails, the log says that the password stays as it is, and
    nothing is raised: the car has a password to go on with."""
    h = _helpers()
    hass = _Hass(secrets_content="geely_password_key: key-a\n")

    class _Lines(logging.Handler):
        def emit(self, record):
            said.append((record.levelname, record.getMessage()))

    said, handler, plain_seal = [], _Lines(), h._sealed
    h._LOGGER.addHandler(handler)
    try:
        sealed = h.password_seal(hass, "hunter2")
        assert sealed.startswith("enc:") and "hunter2" not in sealed, sealed
        assert h.password_decrypt(hass, sealed) == "hunter2"
        assert h.password_seal(hass, sealed) == "", "sealed twice"
        assert h.password_seal(hass, "") == "", "an entry that keeps none"
        for contents in (None, "", "some_other_key: 12345\n"):
            assert h.password_seal(_Hass(secrets_content=contents), "hunter2") == "", contents
        assert said == [], said
        for contents in ("::: this is not yaml :::\n\tbroken", "- a\n- b\n"):
            assert h.password_seal(_Hass(secrets_content=contents), "hunter2") == "", contents

        def refuses(key, plain):
            raise ValueError(f"{plain} cannot be sealed")
        h._sealed = refuses
        assert h.password_seal(hass, "hunter2") == ""
    finally:
        h._sealed = plain_seal
        h._LOGGER.removeHandler(handler)
    assert [level for level, _ in said] == ["WARNING"] * 3, said
    assert all("stays in plain text" in text and "hunter2" not in text
               for _, text in said), said
    assert "secrets.yaml" in said[0][1] and "ValueError" in said[2][1], said


def test_a_secrets_file_without_the_key_falls_back_to_plaintext():
    h = _helpers()
    hass = _Hass(secrets_content="some_other_key: 12345\n")
    assert h.password_encrypt(hass, "hunter2") == "hunter2"
