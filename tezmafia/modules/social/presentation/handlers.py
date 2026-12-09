from __future__ import annotations

import contextlib
import logging
from html import escape
from typing import Any, cast

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import (
    TelegramAPIError,
)
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultCachedPhoto,
    InputTextMessageContent,
    Message,
)

from tezmafia.modules.retention.domain.retention import REF_INVITER_COINS, REF_NEW_COINS
from tezmafia.modules.social.presentation import texts as social_texts
from tezmafia.modules.social.presentation.protocols import SocialApp
from tezmafia.shared.i18n import t
from tezmafia.shared.keyboards import invite_inline_kb, invite_kb, lang_kb
from tezmafia.shared.presentation.common import NO_PREVIEW, _lang

log = logging.getLogger(__name__)
router = Router(name="social")


@router.message(Command("invite"))
async def cmd_invite(message: Message, app: SocialApp) -> None:
    if not message.from_user:
        return

    lang = await _lang(app, message.chat.id)
    link = f"https://t.me/{app.settings.bot_username}?start=ref_{message.from_user.id}"
    n = await app.store.referral_count(message.from_user.id)
    qualified, nxt = await app.store.next_ref_tier(message.from_user.id)
    await message.answer(
        t(lang, "invite.text", you=REF_INVITER_COINS, them=REF_NEW_COINS, n=n, link=link)
        + "\n\n"
        + social_texts.invite_progress(qualified, nxt, lang),
        reply_markup=invite_kb(link, lang),
        link_preview_options=NO_PREVIEW,
    )


@router.callback_query(F.data == "rec:toggle")
async def cb_recruiter_toggle(query: CallbackQuery, app: SocialApp) -> None:
    if not query.from_user or not query.message or query.message.chat.type != ChatType.PRIVATE:
        await query.answer()
        return
    lang = await _lang(app, query.from_user.id)
    hidden = not await app.store.recruiter_hidden(query.from_user.id)
    await app.store.set_recruiter_hidden(query.from_user.id, hidden)
    await query.answer(t(lang, "recruit.hidden_on" if hidden else "recruit.hidden_off"), show_alert=True)
    with contextlib.suppress(TelegramAPIError):
        await cast(Message, query.message).edit_reply_markup(reply_markup=lang_kb(lang, hidden))


@router.inline_query()
async def on_inline(query: InlineQuery, app: SocialApp) -> None:
    """Inline mode: the player's latest result card (query "card") and an invite card for any chat."""
    lang = await _lang(app, query.from_user.id)
    results: list[Any] = []
    card = await app.store.last_card(query.from_user.id)
    if card:
        results.append(
            InlineQueryResultCachedPhoto(
                id="card",
                photo_file_id=card.file_id,
                title=t(lang, "inline.card_title"),
                caption=escape(card.caption),
                reply_markup=invite_inline_kb(app.settings.bot_username, lang),
            )
        )
    results.append(
        InlineQueryResultArticle(
            id="invite",
            title=t(lang, "inline.invite_title"),
            description=t(lang, "inline.invite_desc"),
            input_message_content=InputTextMessageContent(message_text=t(lang, "inline.invite_text")),
            reply_markup=invite_inline_kb(app.settings.bot_username, lang),
        )
    )
    if query.query.strip().lower() != "card":
        results.reverse()  # plain mention: the invite first
    await query.answer(results, cache_time=0, is_personal=True)
