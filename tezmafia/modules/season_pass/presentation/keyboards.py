from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from tezmafia.shared.keyboards import _btn


def pass_kb(claimable: int, premium: bool, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.modules.season_pass.domain.season_pass import PASS_STARS
    from tezmafia.shared.i18n import t

    rows = []
    if claimable:
        rows.append([_btn(t(lang, "btn.pass_claim", n=claimable), callback_data="ps:claim", style="success")])
    if not premium:
        rows.append([_btn(t(lang, "btn.pass_buy", stars=PASS_STARS), callback_data="ps:buy")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
