"""t() on Fluent must give the same text as the old str.format path, for every key, language and argument shape.

The old path is kept here as `legacy_t` (the function t() was before L3 PR 8). Every key of every language is compared
with sample arguments that contain HTML, braces, an emoji, an empty string, line breaks, leading and trailing spaces,
a 6000-character text and numbers.
"""

import json
import logging
import re
from pathlib import Path

import pytest
from fluent.runtime import resolver

from tezmafia.shared import i18n
from tezmafia.shared.i18n import LANGS, _load, normalize_lang, t

ROOT = Path(__file__).resolve().parents[1]
UZ_KEYS = sorted(json.loads((ROOT / "tezmafia" / "locales" / "uz.json").read_text(encoding="utf-8")))
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

SAMPLES: list[object] = [
    "Ali",
    "<b>Tom &amp; Jerry</b> {x} {{y}} }{",
    "🎲🔥 ✅",
    "",
    "  lead and trail  \n\n line\twith tab \n",
    "x" * 6000,
    1500,
    2.5,
    "$n \\u000A \" '",
    "⁨ ⁩ mixed\u00a0nbsp",
]


def legacy_t(lang: str, key: str, **kwargs: object) -> str:
    """The function as it was before PR 8: str.format on the JSON text; fallback uz, then the key."""
    lang = normalize_lang(lang)
    table = _load(lang)
    raw = table.get(key)
    if raw is None and lang != "uz":
        raw = _load("uz").get(key)
    if raw is None:
        raw = key
    if kwargs:
        return raw.format(**kwargs)
    return raw


def _placeholders(key: str) -> list[str]:
    names: list[str] = []
    for lang in LANGS:
        names += PLACEHOLDER.findall(_load(lang).get(key, ""))
    return sorted(set(names))


def _args_for(key: str, rotation: int) -> dict[str, object]:
    names = _placeholders(key)
    return {name: SAMPLES[(i + rotation) % len(SAMPLES)] for i, name in enumerate(names)}


def test_every_key_and_language_matches_the_old_output() -> None:
    cases = 0
    for lang in LANGS:
        for key in UZ_KEYS:
            assert t(lang, key) == legacy_t(lang, key), (lang, key)
            for rotation in range(len(SAMPLES)):
                kwargs = _args_for(key, rotation)
                if not kwargs:
                    kwargs = {"unused": SAMPLES[rotation]}  # a text without placeholders gets extra arguments too
                assert t(lang, key, **kwargs) == legacy_t(lang, key, **kwargs), (lang, key, rotation)
                cases += 1
    assert cases == len(LANGS) * len(UZ_KEYS) * len(SAMPLES)


@pytest.mark.parametrize("value", SAMPLES)
def test_each_sample_is_inserted_unchanged(value: object) -> None:
    assert t("en", "day.death", name=value, role=value) == legacy_t("en", "day.death", name=value, role=value)


def test_unknown_language_and_missing_key_fall_back_as_before() -> None:
    assert t("xx", "lobby.slots", n=1, max=2, min=3) == legacy_t("xx", "lobby.slots", n=1, max=2, min=3)
    assert t("ru", "no.such.key", n=1) == "no.such.key"
    assert t("ru", "no.such.key") == "no.such.key"


def test_keys_do_not_collide_after_the_dot_mapping() -> None:
    ids = [key.replace(".", "-") for key in UZ_KEYS]
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", i) for i in ids)


def test_max_part_length_is_raised() -> None:
    assert resolver.MAX_PART_LENGTH == 1_000_000
    assert len(t("en", "day.death", name="x" * 6000, role="y")) > 6000


def test_ftl_files_are_generated_from_the_json() -> None:
    import subprocess
    import sys

    result = subprocess.run(  # noqa: S603 - the current interpreter runs the repository script
        [sys.executable, "-I", str(ROOT / "scripts" / "locales_to_ftl.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_format_error_is_logged_with_key_and_language_only(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=i18n.log.name):
        text = t("uz", "lobby.slots", n=1)  # {max} and {min} missing
    assert text.startswith("Stolda:")  # the text still comes out; the arguments are not in the log
    messages = [r.getMessage() for r in caplog.records if r.name == i18n.log.name]
    assert messages == ["i18n format error key=lobby.slots lang=uz"]
