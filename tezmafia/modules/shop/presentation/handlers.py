from __future__ import annotations

import contextlib
import logging
from html import escape
from typing import cast

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
)
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    LabeledPrice,
    Message,
)

from tezmafia.modules.progress.presentation import texts as progress_texts
from tezmafia.modules.shop.domain.shop import (
    BADGES,
    GROUP_PREMIUM_STARS,
    SKIN_COST,
    SKINS,
    SPECIAL_BADGES,
    VIP_PERIOD,
    resolve_item,
    resolve_role,
)
from tezmafia.modules.shop.presentation import texts as shop_texts
from tezmafia.modules.shop.presentation.keyboards import gems_kb, premium_kb, shop_kb, skins_kb
from tezmafia.modules.shop.presentation.products import _product
from tezmafia.modules.shop.presentation.protocols import ShopApp
from tezmafia.shared import texts
from tezmafia.shared.brand import media
from tezmafia.shared.i18n import t
from tezmafia.shared.keyboards import link_kb
from tezmafia.shared.presentation.common import _answer_with_photo, _cb_parts, _is_group, _lang

log = logging.getLogger(__name__)
router = Router(name="shop")


@router.message(Command("shop"))
async def cmd_shop(message: Message, app: ShopApp) -> None:
    if not message.from_user:
        return
    lang = await _lang(app, message.chat.id)
    acc = await app.store.get_account(message.from_user.id)
    await _answer_with_photo(
        message,
        media("menu_shop"),
        shop_texts.shop_text(acc["coins"], acc["gems"], acc["inventory"], lang),
        reply_markup=shop_kb(lang),
    )


@router.message(Command("buy"))
async def cmd_buy(message: Message, command: CommandObject, app: ShopApp) -> None:
    if not message.from_user:
        return
    lang = await _lang(app, message.chat.id)
    raw = (command.args or "").strip()
    if not raw:
        await message.answer(t(lang, "buy.usage"))
        return
    low = raw.lower()
    if low.startswith("role ") or low.startswith("rol "):
        role = resolve_role(raw.split(None, 1)[1])
        if not role:
            await message.answer(texts.action_reason("no_item", lang))
            return
        ok, reason = await app.store.buy_next_role(message.from_user.id, message.from_user.first_name, role)
        await message.answer(texts.action_reason("bought" if ok else reason, lang))
        if ok:
            acc = await app.store.get_account(message.from_user.id)
            await message.answer(
                progress_texts.profile_text(
                    acc["name"] or message.from_user.first_name,
                    acc["games"],
                    acc["wins"],
                    acc["coins"],
                    acc["gems"],
                    acc["inventory"],
                    acc.get("next_role", ""),
                    vip_until=acc.get("vip_until"),
                    badge=acc.get("badge", ""),
                    xp=acc.get("xp", 0),
                    achievements=await app.store.achievement_count(message.from_user.id),
                    lang=lang,
                )
            )
        return
    key = resolve_item(raw)
    if not key:
        await message.answer(texts.action_reason("no_item", lang))
        return
    ok, reason = await app.store.buy_item(message.from_user.id, message.from_user.first_name, key)
    await message.answer(texts.action_reason("bought" if ok else reason, lang))
    if ok:
        acc = await app.store.get_account(message.from_user.id)
        await message.answer(
            shop_texts.shop_text(acc["coins"], acc["gems"], acc["inventory"], lang),
            reply_markup=shop_kb(lang),
        )


@router.callback_query(F.data.startswith("buy:"))
async def cb_buy(query: CallbackQuery, app: ShopApp) -> None:
    if not query.from_user or not query.data:
        return
    lang = await _lang(app, query.from_user.id)
    item_key = query.data.split(":", 1)[1]
    ok, reason = await app.store.buy_item(query.from_user.id, query.from_user.first_name, item_key)
    await query.answer(texts.action_reason(reason if not ok else "bought", lang), show_alert=True)
    if query.message:
        acc = await app.store.get_account(query.from_user.id)
        text = shop_texts.shop_text(acc["coins"], acc["gems"], acc["inventory"], lang)
        try:
            # The shop may be a photo with the text as its caption.
            if cast(Message, query.message).photo:
                await cast(Message, query.message).edit_caption(caption=text, reply_markup=shop_kb(lang))
            else:
                await cast(Message, query.message).edit_text(text, reply_markup=shop_kb(lang))
        except TelegramAPIError:
            pass


@router.message(Command("skins"))
async def cmd_skins(message: Message, app: ShopApp) -> None:
    if not message.from_user:
        return
    lang = await _lang(app, message.chat.id)
    worn, owned = await app.store.skins_of(message.from_user.id)
    gems = (await app.store.get_account(message.from_user.id))["gems"]
    await _answer_with_photo(
        message, "raven/skins/preview.jpg", _skins_text(gems, lang), reply_markup=skins_kb(owned, worn, lang)
    )


@router.callback_query(F.data.startswith("sk:"))
async def cb_skin(query: CallbackQuery, app: ShopApp) -> None:

    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user or not query.message:
        await query.answer()
        return
    user = query.from_user
    lang = await _lang(app, user.id)
    if parts[1] == "off":
        await app.store.take_off_skin(user.id)
        note = t(lang, "skins.removed")
    elif parts[1] in SKINS:
        result = await app.store.buy_skin(user.id, user.first_name, parts[1], SKIN_COST)
        note = t(lang, {"bought": "skins.bought", "owned": "skins.worn", "no_gems": "gems.no_gems"}[result])
    else:
        await query.answer()
        return
    await query.answer(note, show_alert=True)
    worn, owned = await app.store.skins_of(user.id)
    gems = (await app.store.get_account(user.id))["gems"]
    try:
        await cast(Message, query.message).edit_caption(
            caption=_skins_text(gems, lang), reply_markup=skins_kb(owned, worn, lang)
        )
    except TelegramAPIError:
        await query.message.answer(_skins_text(gems, lang), reply_markup=skins_kb(owned, worn, lang))


@router.callback_query(F.data.startswith("st:"))
async def cb_stars(query: CallbackQuery, app: ShopApp) -> None:
    """Send a Stars invoice (or the VIP subscription link) to the buyer's private chat."""
    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user:
        await query.answer()
        return
    user_id = query.from_user.id
    lang = await _lang(app, user_id)
    product = _product(parts[1], lang)
    if not product:
        await query.answer()
        return
    title, desc, stars, _coins = product
    payload = f"{parts[1]}:{user_id}"
    try:
        if parts[1] == "vip":
            link = await app.bot.create_invoice_link(
                title=title,
                description=desc,
                payload=payload,
                currency="XTR",
                prices=[LabeledPrice(label=title, amount=stars)],
                subscription_period=VIP_PERIOD,
            )
            await app.bot.send_message(user_id, t(lang, "stars.vip_link"), reply_markup=link_kb(title, link))
        else:
            await app.bot.send_invoice(
                user_id,
                title=title,
                description=desc,
                payload=payload,
                currency="XTR",
                prices=[LabeledPrice(label=title, amount=stars)],
            )
    except TelegramForbiddenError:
        await query.answer(t(lang, "stars.open_dm"), show_alert=True)
        return
    private = query.message is not None and query.message.chat.type == ChatType.PRIVATE
    await query.answer(None if private else t(lang, "stars.sent_dm"), show_alert=not private)


@router.callback_query(F.data.startswith("gb:"))
async def cb_badge(query: CallbackQuery, app: ShopApp) -> None:
    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user or not query.message:
        await query.answer()
        return
    user = query.from_user
    lang = await _lang(app, user.id)
    if parts[1] == "off":
        await app.store.take_off_badge(user.id)
        note = t(lang, "gems.removed")
    elif parts[1] in BADGES or parts[1] in SPECIAL_BADGES:
        result = await app.store.buy_badge(user.id, user.first_name, parts[1])
        if result == "no_item":
            await query.answer()
            return
        note = t(lang, {"bought": "gems.bought", "owned": "gems.equipped", "no_gems": "gems.no_gems"}[result])
    else:
        await query.answer()
        return
    await query.answer(note, show_alert=True)
    acc = await app.store.get_account(user.id)
    owned = await app.store.owned_badges(user.id)
    with contextlib.suppress(TelegramAPIError):
        await cast(Message, query.message).edit_text(
            shop_texts.gems_text(acc["gems"], lang), reply_markup=gems_kb(owned, acc["badge"], lang)
        )


@router.message(Command("premium"))
async def cmd_premium(message: Message, app: ShopApp) -> None:

    lang = await _lang(app, message.chat.id)
    if not _is_group(message):
        await message.answer(t(lang, "mafia.group_only"))
        return
    active = await app.store.chat_premium(message.chat.id)
    status = t(lang, "premium.active", date=texts.date_tag(active[0])) if active else ""
    text = f"<b>{t(lang, 'premium.title')}</b>\n{status}\n{t(lang, 'premium.pitch', stars=GROUP_PREMIUM_STARS)}"
    await message.answer(text.replace("\n\n", "\n"), reply_markup=premium_kb(message.chat.id, lang))


@router.callback_query(F.data.startswith("gp:"))
async def cb_premium(query: CallbackQuery, app: ShopApp) -> None:
    """Any member: the subscription link goes to their private chat (payload gp:<payer>:<group>)."""
    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user or not parts[1].lstrip("-").isdigit():
        await query.answer()
        return
    user_id, chat_id = query.from_user.id, int(parts[1])
    lang = await _lang(app, user_id)
    prod = _product("gp", lang)
    if prod is None:
        raise RuntimeError("missing Stars product: gp")
    title, desc, stars, _coins = prod
    group = query.message.chat.title if query.message and query.message.chat.title else str(chat_id)
    try:
        link = await app.bot.create_invoice_link(
            title=title,
            description=desc,
            payload=f"gp:{user_id}:{chat_id}",
            currency="XTR",
            prices=[LabeledPrice(label=title, amount=stars)],
            subscription_period=VIP_PERIOD,
        )
        await app.bot.send_message(
            user_id, t(lang, "premium.link_dm", title=escape(group)), reply_markup=link_kb(title, link)
        )
    except TelegramForbiddenError:
        await query.answer(t(lang, "stars.open_dm"), show_alert=True)
        return
    await query.answer(t(lang, "premium.link_sent"), show_alert=True)


def _skins_text(gems: int, lang: str) -> str:

    return f"<b>{t(lang, 'skins.title')}</b>\n{t(lang, 'skins.body', cost=SKIN_COST, gems=gems)}"
