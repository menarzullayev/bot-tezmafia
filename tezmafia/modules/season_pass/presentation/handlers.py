from __future__ import annotations

import contextlib
import logging
import time
from typing import Any, cast

from aiogram import F, Router
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
)
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    LabeledPrice,
    Message,
)

from tezmafia.modules.season_pass.domain.season_pass import (
    PASS_START,
    PASS_TIERS,
    PASS_XP_PER_TIER,
    active,
    claimable,
    tier_of,
)
from tezmafia.modules.season_pass.presentation.keyboards import pass_kb
from tezmafia.modules.season_pass.presentation.protocols import SeasonPassApp
from tezmafia.modules.shop.presentation.products import _product
from tezmafia.shared.i18n import t
from tezmafia.shared.presentation.common import _cb_parts, _lang

log = logging.getLogger(__name__)
router = Router(name="season_pass")


@router.message(Command("pass"))
async def cmd_pass(message: Message, app: SeasonPassApp) -> None:
    if not message.from_user:
        return
    lang = await _lang(app, message.chat.id)
    text, kb = await _pass_view(app, message.from_user.id, lang)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("ps:"))
async def cb_pass(query: CallbackQuery, app: SeasonPassApp) -> None:

    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user:
        await query.answer()
        return
    user, lang, season = query.from_user, await _lang(app, query.from_user.id), time.strftime("%Y-%m")
    if not active(season):
        await query.answer()
        return
    if parts[1] == "buy":
        prod = _product("pass", lang)
        if prod is None:
            raise RuntimeError("missing Stars product: pass")
        title, desc, stars, _coins = prod
        try:
            await app.bot.send_invoice(
                user.id,
                title=title,
                description=desc,
                payload=f"pass:{user.id}:{season}",
                currency="XTR",
                prices=[LabeledPrice(label=title, amount=stars)],
            )
        except TelegramForbiddenError:
            await query.answer(t(lang, "stars.open_dm"), show_alert=True)
            return
        await query.answer()
        return
    if parts[1] == "claim":
        got = await app.store.claim_pass(season, user.id, user.first_name)
        if not got["ids"]:
            await query.answer(t(lang, "pass.nothing"), show_alert=True)
            return
        extra = ""
        if got["skin"]:
            extra += t(lang, "pass.extra_skin", name=t(lang, f"skin.{got['skin']}"))
        if got["badge"]:
            extra += t(lang, "pass.extra_badge")
        await query.answer(t(lang, "pass.claimed", coins=got["coins"], gems=got["gems"], extra=extra), show_alert=True)
        if query.message:
            text, kb = await _pass_view(app, user.id, lang)
            with contextlib.suppress(TelegramAPIError):
                await cast(Message, query.message).edit_text(text, reply_markup=kb)
        return
    await query.answer()


async def _pass_view(app: SeasonPassApp, user_id: int, lang: str) -> tuple[str, Any]:

    season = time.strftime("%Y-%m")
    if not active(season):
        return t(lang, "pass.soon", season=PASS_START), None
    xp, premium, taken = await app.store.pass_state(season, user_id)
    tier = tier_of(xp)
    left = 0 if tier >= PASS_TIERS else (tier + 1) * PASS_XP_PER_TIER - xp
    lines = [
        f"<b>{t(lang, 'pass.title', season=season)}</b>",
        t(lang, "pass.progress", tier=tier, tiers=PASS_TIERS, xp=xp, left=left),
        "",
        t(lang, "pass.tracks"),
    ]
    if premium:
        lines.append(t(lang, "pass.premium_on"))
    return "\n".join(lines), pass_kb(len(claimable(xp, premium, taken)), premium, lang)
