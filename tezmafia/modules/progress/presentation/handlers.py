from __future__ import annotations

import logging
import time
from typing import cast

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import (
    TelegramAPIError,
)
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    Message,
)

from tezmafia.modules.chat.presentation.keyboards import roles_kb
from tezmafia.modules.game.domain.cards import role_card
from tezmafia.modules.game.presentation import texts as game_texts
from tezmafia.modules.progress.presentation import texts as progress_texts
from tezmafia.modules.progress.presentation.protocols import ProgressApp
from tezmafia.shared import texts
from tezmafia.shared.brand import media
from tezmafia.shared.i18n import t
from tezmafia.shared.keyboards import top_kb
from tezmafia.shared.presentation.common import _answer_with_photo, _cb_parts, _is_group, _lang

log = logging.getLogger(__name__)
router = Router(name="progress")


@router.message(Command("profile"))
async def cmd_profile(message: Message, app: ProgressApp) -> None:
    if not message.from_user:
        return
    acc = await app.store.get_account(message.from_user.id)
    await _answer_with_photo(
        message,
        media("menu_profile"),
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
            fair=await app.store.fair_play(message.from_user.id),
            recruiter=await app.store.has_ref_title(message.from_user.id),
            lang=await _lang(app, message.chat.id),
        ),
    )


@router.message(Command("top"))
async def cmd_top(message: Message, app: ProgressApp) -> None:
    lang = await _lang(app, message.chat.id)
    view = "season" if await app.store.season_top(time.strftime("%Y-%m"), limit=1) else "all"
    text = await _top_view(app, view, message.chat.id, lang)
    await _answer_with_photo(message, media("menu_top"), text, reply_markup=top_kb(view, _is_group(message), lang))


@router.callback_query(F.data.startswith("top:"))
async def cb_top(query: CallbackQuery, app: ProgressApp) -> None:
    parts = _cb_parts(query.data, 2)
    if not parts or parts[1] not in {"season", "group", "all", "recruit"} or not query.message:
        await query.answer()
        return
    chat = query.message.chat
    in_group = chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}
    view = parts[1] if in_group or parts[1] != "group" else "season"
    lang = await _lang(app, chat.id)
    text = await _top_view(app, view, chat.id, lang)
    await query.answer()
    try:
        if cast(Message, query.message).photo:
            await cast(Message, query.message).edit_caption(caption=text, reply_markup=top_kb(view, in_group, lang))
        else:
            await cast(Message, query.message).edit_text(text, reply_markup=top_kb(view, in_group, lang))
    except TelegramAPIError:
        pass


@router.message(Command("history"))
async def cmd_history(message: Message, app: ProgressApp) -> None:
    lang = await _lang(app, message.chat.id)
    if not _is_group(message):
        await message.answer(t(lang, "mafia.group_only"))
        return
    await message.answer(progress_texts.history_text(await app.store.recent_games(message.chat.id), lang))


@router.callback_query(F.data.startswith("hr:"))
async def cb_role_card(query: CallbackQuery, app: ProgressApp) -> None:
    if not query.data:
        return
    key = query.data.split(":", 1)[1]
    await query.answer()
    if query.message:
        lang = await _lang(app, query.message.chat.id)
        await _answer_with_photo(cast(Message, query.message), role_card(key), game_texts.role_card(key, lang))


@router.message(Command("roles"))
async def cmd_roles(message: Message, app: ProgressApp) -> None:
    lang = await _lang(app, message.chat.id)
    await message.answer(texts.roles_catalog(lang), reply_markup=roles_kb(lang))


async def _top_view(app: ProgressApp, view: str, chat_id: int, lang: str) -> str:
    season = time.strftime("%Y-%m")
    if view == "all":
        return progress_texts.top_text(
            await app.store.cached(("top_all",), app.store.top_stats), lang, t(lang, "btn.top_all")
        )
    if view == "recruit":
        recruiters = await app.store.cached(("recruit", season), lambda: app.store.recruiter_top(season, 10))
        return progress_texts.recruiters_text(recruiters, season, lang)
    if view == "group":
        rows = await app.store.cached(("season", season, chat_id), lambda: app.store.season_top(season, chat_id))
        return progress_texts.top_text(rows, lang, t(lang, "top.group"))
    rows = await app.store.cached(("season", season, 0), lambda: app.store.season_top(season))
    return progress_texts.top_text(rows, lang, t(lang, "top.season", season=season))
