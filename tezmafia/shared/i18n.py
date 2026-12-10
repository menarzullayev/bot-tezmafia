"""MafiaAz-parity language codes + catalog lookup (DECISION-06)."""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path

from fluent.runtime import FluentBundle, FluentResource
from fluent.runtime import resolver as _fluent_resolver
from fluent.syntax import FluentParser
from fluent.syntax import ast as fl

log = logging.getLogger(__name__)
# Arguments longer than 2500 characters become {???} in fluent.runtime; a title or a list can be longer (checklist 8).
_fluent_resolver.MAX_PART_LENGTH = 1_000_000

# Order matches @MafiaAzBot /start picker (2026-09-21).
LANGS: dict[str, str] = {
    "az": "🇦🇿 Azərbaycanca",
    "tr": "🇹🇷 Türkçe",
    "en": "🇺🇸 English",
    "ru": "🇷🇺 Русский",
    "ua": "🇺🇦 Український",
    "kz": "🇰🇿 Қазақ",
    "uz": "🇺🇿 O'zbek tili",
    "kg": "🇰🇬 Кыргызча",
    "tj": "🇹🇯 Тоҷикӣ",
    "id": "🇮🇩 Indonesia",
    "br": "🇧🇷 Português",
}

ALLOWED = frozenset(LANGS)
# Telegram Bot API language_code (ISO 639-1), not MafiaAz picker codes.
TG_LANG: dict[str, str] = {
    "az": "az",
    "tr": "tr",
    "en": "en",
    "ru": "ru",
    "ua": "uk",
    "kz": "kk",
    "uz": "uz",
    "kg": "ky",
    "tj": "tg",
    "id": "id",
    "br": "pt",
}


def cmd(lang: str, key: str) -> str:
    """Bot menu description (DECISION-09); unknown commands fall back to their own name."""
    full = f"cmd.{key}"
    text = t(lang, full)
    return key if text == full else text


_LOCALES = Path(__file__).resolve().parents[1] / "locales"


def normalize_lang(raw: str) -> str:
    key = (raw or "").strip().lower()
    return key if key in ALLOWED else "uz"


def lang_label(code: str) -> str:
    return LANGS.get(normalize_lang(code), LANGS["uz"])


def _source(lang: str) -> Path:
    return _LOCALES / lang / "messages.ftl"


def _unescape(value: str) -> str:
    return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), value)


@lru_cache(maxsize=16)
def _plain(lang: str) -> dict[str, str]:
    """The text of each key without arguments, with placeables shown as {name} (the old JSON text)."""
    texts: dict[str, str] = {}
    for entry in FluentParser().parse(_source(lang).read_text(encoding="utf-8")).body:
        if not isinstance(entry, fl.Message):
            continue
        if entry.value is None:
            continue
        parts = []
        for element in entry.value.elements:
            if isinstance(element, fl.TextElement):
                parts.append(element.value)
            elif isinstance(element.expression, fl.StringLiteral):
                parts.append(_unescape(element.expression.value))
            elif isinstance(element.expression, fl.VariableReference):
                parts.append("{" + element.expression.id.name + "}")
            else:
                raise ValueError(f"unsupported placeable in {entry.id.name}")
        texts[entry.id.name.replace("-", ".")] = "".join(parts)
    return texts


def catalog_keys() -> frozenset[str]:
    return frozenset(_plain("uz"))


@lru_cache(maxsize=16)
def _bundle(lang: str) -> FluentBundle:
    # Babel (used by fluent.runtime) knows the Telegram codes (kz -> kk, ua -> uk), not the picker codes.
    bundle = FluentBundle([TG_LANG[lang]], use_isolating=False)  # no isolation marks: output equals str.format's
    bundle.add_resource(FluentResource(_source(lang).read_text(encoding="utf-8")))
    return bundle


def t(lang: str, key: str, **kwargs: object) -> str:
    lang = normalize_lang(lang)
    if not kwargs:
        raw = _plain(lang).get(key)
        if raw is None and lang != "uz":
            raw = _plain("uz").get(key)
        return key if raw is None else raw
    # Fallback order as before: the language, then uz, then the key itself.
    message_id = key.replace(".", "-")
    args = {name: format(value) for name, value in kwargs.items()}
    for code in (lang,) if lang == "uz" else (lang, "uz"):
        bundle = _bundle(code)
        message = bundle.get_message(message_id) if bundle.has_message(message_id) else None
        if message is not None and message.value is not None:
            text, errors = bundle.format_pattern(message.value, args)
            if errors:
                log.warning("i18n format error key=%s lang=%s", key, code)
            return str(text)
    return key


def role_title(lang: str, role: str) -> str:
    return t(lang, f"role.{role}")


def role_card_body(lang: str, role: str) -> str:
    return t(lang, f"role.{role}.card")


def role_dm_body(lang: str, role: str) -> str:
    return t(lang, f"role.{role}.dm")


def phase_label(lang: str, phase: str) -> str:
    return t(lang, f"phase.{phase}")


def item_title(lang: str, key: str) -> str:
    return t(lang, f"item.{key}.title")


def item_desc(lang: str, key: str) -> str:
    return t(lang, f"item.{key}.desc")


# Operator alerts, HTTP errors and refund answers exist in the code as Uzbek only; ru and en carry a copy, the other
# languages fall back to uz in t() and are not reported as missing.
UZ_ONLY = ("alert.", "api.", "pay.")


def missing_keys(lang: str) -> list[str]:
    have = set(_plain(normalize_lang(lang)))
    return sorted(k for k in catalog_keys() - have if not k.startswith(UZ_ONLY))
