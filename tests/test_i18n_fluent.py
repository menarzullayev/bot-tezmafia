"""t() on the Fluent source must give the same text as the texts before the change (L3 PR 8).

tests/fixtures/i18n/<lang>.json holds the SHA-256 of the old output (made from main before the JSON sources were
removed) for every language, key and argument set: the text without arguments, and ten argument sets from
tests/i18n_samples.py (HTML, braces, emoji, empty string, line breaks, leading and trailing spaces, a 6000-character
text, numbers). All 11 languages, all 568 keys, no differences.
"""

import hashlib
import json
import logging
from pathlib import Path

import pytest
from fluent.runtime import resolver

from tests.i18n_samples import ROTATIONS, arguments
from tezmafia.shared import i18n
from tezmafia.shared.i18n import LANGS, _plain, catalog_keys, missing_keys, normalize_lang, t

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "i18n"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("lang", LANGS)
def test_every_key_and_argument_set_matches_the_old_output(lang: str) -> None:
    fixture = json.loads((FIXTURES / f"{lang}.json").read_text(encoding="utf-8"))
    assert len(fixture) == 568  # the texts of the old catalog
    assert set(fixture) <= catalog_keys()
    bad = []
    for key, entry in fixture.items():
        digests = entry["sha256"]
        if _sha(t(lang, key)) != digests[0]:
            bad.append((key, "no arguments"))
        for rotation in range(ROTATIONS):
            if _sha(t(lang, key, **arguments(entry["names"], rotation))) != digests[rotation + 1]:
                bad.append((key, rotation))
    assert not bad, bad[:10]


def test_every_language_has_the_same_keys() -> None:
    uz = set(_plain("uz"))
    for lang in ("ru", "en"):
        assert set(_plain(lang)) == uz, lang
    for lang in LANGS:
        assert set(_plain(lang)) <= uz, lang  # the other languages may lack the Uzbek-only keys (fallback to uz)
        assert missing_keys(lang) == []


def test_unknown_language_and_missing_key_fall_back_as_before() -> None:
    assert t("xx", "lobby.slots") == _plain("uz")["lobby.slots"]
    assert t("xx", "lobby.slots", n=1, max=2, min=3) == t("uz", "lobby.slots", n=1, max=2, min=3)
    assert t("ru", "no.such.key", n=1) == "no.such.key"
    assert t("ru", "no.such.key") == "no.such.key"


def test_keys_map_to_unique_fluent_identifiers() -> None:
    keys = list(_plain("uz"))
    ids = [key.replace(".", "-") for key in keys]
    assert len(ids) == len(set(ids))
    assert all(i.replace("-", ".") == k for i, k in zip(ids, keys, strict=True))


def test_max_part_length_is_raised() -> None:
    assert resolver.MAX_PART_LENGTH == 1_000_000
    assert len(t("en", "day.death", name="x" * 6000, role="y")) > 6000


def test_format_error_is_logged_with_key_and_language_only(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=i18n.log.name):
        text = t("uz", "lobby.slots", n=1)  # {max} and {min} missing
    assert text.startswith("Stolda:")  # the text still comes out; the arguments are not in the log
    messages = [r.getMessage() for r in caplog.records if r.name == i18n.log.name]
    assert messages == ["i18n format error key=lobby.slots lang=uz"]


def test_plain_text_keeps_placeholders_as_written() -> None:
    assert t("uz", "lobby.slots") == _plain("uz")["lobby.slots"]
    assert "{n}" in t("uz", "lobby.slots")  # a call without arguments returns the raw text, as before


def test_normalize_language_unchanged() -> None:
    assert normalize_lang("KZ") == "kz"
    assert normalize_lang("zz") == "uz"
