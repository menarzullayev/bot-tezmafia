from __future__ import annotations

import logging
import time
from html import escape
from typing import Any, cast

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import (
    TelegramAPIError,
)
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    Message,
    PreCheckoutQuery,
)

from tezmafia.modules.legal.presentation.protocols import LegalApp
from tezmafia.modules.shop.domain.shop import (
    VIP_PERIOD,
)
from tezmafia.modules.shop.presentation.products import _product
from tezmafia.shared import texts
from tezmafia.shared.i18n import t
from tezmafia.shared.keyboards import delete_kb
from tezmafia.shared.presentation.common import NO_PREVIEW, _cb_parts, _lang
from tezmafia.shared.resilience.calls import chat_info

log = logging.getLogger(__name__)
router = Router(name="legal")


@router.message(Command("privacy"))
async def cmd_privacy(message: Message, app: LegalApp) -> None:
    lang = await _lang(app, message.chat.id)
    await message.answer(texts.privacy_text(lang, app.settings.retention_days), link_preview_options=NO_PREVIEW)


@router.message(Command("terms"))
async def cmd_terms(message: Message, app: LegalApp) -> None:
    lang = await _lang(app, message.chat.id)
    await message.answer(texts.terms_text(lang), link_preview_options=NO_PREVIEW)


@router.message(Command("paysupport"))
async def cmd_paysupport(message: Message, command: CommandObject, app: LegalApp) -> None:
    """Telegram requires bots that sell for Stars to answer /paysupport; requests go to the owner."""
    lang = await _lang(app, message.chat.id)
    request = (command.args or "").strip()
    if not request or not message.from_user:
        await message.answer(t(lang, "paysupport.help"))
        return
    user = message.from_user
    who = f"@{user.username}" if user.username else user.first_name
    await app.alerts.send(
        f"paysupport:{user.id}:{message.message_id}",
        t("uz", "alert.paysupport", who=who, uid=user.id, chat=message.chat.id, request=request[:3000]),
    )
    await message.answer(t(lang, "paysupport.sent"))


@router.message(Command("deletemydata"))
async def cmd_deletemydata(message: Message, app: LegalApp) -> None:
    lang = await _lang(app, message.chat.id)
    if message.chat.type != ChatType.PRIVATE:
        await message.answer(t(lang, "dm.only"))
        return
    await message.answer(t(lang, "delete.ask"), reply_markup=delete_kb(lang))


@router.callback_query(F.data.startswith("del:"))
async def cb_delete(query: CallbackQuery, app: LegalApp) -> None:
    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user or not query.message:
        await query.answer()
        return
    lang = await _lang(app, query.from_user.id)
    if parts[1] != "yes":
        await query.answer()
        await cast(Message, query.message).edit_text(t(lang, "delete.cancelled"))
        return
    if await app.store.by_user_lobby_or_live(query.from_user.id):
        await query.answer(t(lang, "delete.busy"), show_alert=True)
        return
    result = await app.store.delete_user(query.from_user.id)
    log.info("user data deleted user=%s %s", query.from_user.id, result)
    await query.answer()
    await cast(Message, query.message).edit_text(t(lang, "delete.done"))


@router.message(F.successful_payment)
async def on_paid(message: Message, app: LegalApp) -> None:
    pay = message.successful_payment
    if not pay or not message.from_user:
        return
    user = message.from_user
    lang = await _lang(app, user.id)
    key = pay.invoice_payload.partition(":")[0]
    product = _product(key, lang)
    coins = product[3] if product else 0
    fresh = await app.store.record_payment(
        pay.telegram_payment_charge_id, user.id, user.first_name, key, pay.total_amount, coins
    )
    if not fresh:
        return  # replayed update: already credited
    who = f"@{user.username}" if user.username else user.first_name
    await app.alerts.send(
        f"paid:{pay.telegram_payment_charge_id}", f"💰 +{pay.total_amount}⭐ {key} — {who} (id {user.id})"
    )
    if key == "vip":
        until = float(pay.subscription_expiration_date or (time.time() + VIP_PERIOD))
        await app.store.set_vip(user.id, user.first_name, until)
        await message.answer(t(lang, "stars.paid_vip", date=texts.date_tag(until)))
        return
    if key == "gp":
        await _activate_premium(app, pay, user, lang, message)
        return
    if key == "pass":
        parts = pay.invoice_payload.split(":")
        season = parts[2] if len(parts) > 2 else time.strftime("%Y-%m")
        await app.store.set_pass_premium(season, user.id)
        await message.answer(t(lang, "pass.paid", season=season))
        return
    acc = await app.store.get_account(user.id)
    await message.answer(t(lang, "stars.paid_coins", coins=coins, balance=acc["coins"]))


@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery, app: LegalApp) -> None:
    """Telegram waits up to 10 s for this answer; reject anything that does not match our catalogue."""
    lang = await _lang(app, query.from_user.id)
    key, _, rest = query.invoice_payload.partition(":")
    owner = rest.split(":")[0]  # "gp:<user>:<chat>" carries the group after the payer
    product = _product(key, lang)
    ok = (
        product is not None
        and owner == str(query.from_user.id)
        and query.currency == "XTR"
        and query.total_amount == product[2]
    )
    await query.answer(ok=ok, error_message=None if ok else t(lang, "stars.bad_payload"))


@router.message(Command("refund"))
async def cmd_refund(message: Message, command: CommandObject, app: LegalApp) -> None:
    """Owner only: /refund <telegram_payment_charge_id> returns the Stars and takes the goods back."""
    if not message.from_user or message.from_user.id != app.settings.owner_id:
        return
    charge = (command.args or "").strip()
    pay = await app.store.refund(charge) if charge else None
    if not pay:
        await message.answer(t("uz", "pay.not_found"), parse_mode=None)
        return
    try:
        await app.bot.refund_star_payment(pay.user_id, charge)
        if pay.product in ("vip", "gp"):
            await app.bot.edit_user_star_subscription(pay.user_id, charge, is_canceled=True)
    except TelegramAPIError as exc:
        await message.answer(t("uz", "pay.marked_not_refunded", exc=exc), parse_mode=None)
        return
    await message.answer(
        t("uz", "pay.refunded", stars=pay.stars, uid=pay.user_id, product=pay.product), parse_mode=None
    )


async def _activate_premium(app: LegalApp, pay: Any, user: Any, lang: str, message: Message) -> None:
    parts = pay.invoice_payload.split(":")
    chat_id = int(parts[2]) if len(parts) > 2 and parts[2].lstrip("-").isdigit() else 0
    if not chat_id:
        log.error("premium payment without a group: %s", pay.invoice_payload)
        return
    until = float(pay.subscription_expiration_date or (time.time() + VIP_PERIOD))
    title = ""
    try:
        title = (await chat_info(app.bot, chat_id)).title or ""
    except TelegramAPIError:
        log.info("premium: group title unavailable chat=%s", chat_id)
    await app.store.set_chat_premium(chat_id, user.id, until, title)
    note = t(await _lang(app, chat_id), "premium.paid", name=escape(user.first_name), date=texts.date_tag(until))
    await message.answer(note)
    try:
        await app.bot.send_message(chat_id, note)
    except TelegramAPIError:
        log.info("premium: group announcement failed chat=%s", chat_id)
