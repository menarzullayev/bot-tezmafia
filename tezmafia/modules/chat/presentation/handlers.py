from __future__ import annotations

import contextlib
import logging
from typing import cast

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import (
    TelegramAPIError,
)
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InputRichMessage,
    Message,
)

from tezmafia.modules.chat.presentation.keyboards import chats_kb, config_roles_kb, roles_kb
from tezmafia.modules.chat.presentation.protocols import ChatApp
from tezmafia.modules.game.domain.modes import MODES
from tezmafia.modules.game.domain.roles import SPECIALS
from tezmafia.modules.progress.presentation import texts as progress_texts
from tezmafia.modules.shop.presentation import texts as shop_texts
from tezmafia.modules.shop.presentation.keyboards import gems_kb, shop_kb
from tezmafia.shared import texts
from tezmafia.shared.brand import media
from tezmafia.shared.i18n import t
from tezmafia.shared.keyboards import config_kb, lang_kb, menu_kb
from tezmafia.shared.presentation.common import _answer_with_photo, _cb_parts, _is_admin, _is_group, _lang, _send_app

log = logging.getLogger(__name__)
router = Router(name="chat")


@router.message(Command("chats", "enter"))
async def cmd_chats(message: Message, app: ChatApp) -> None:
    if not message.from_user:
        return
    lang = await _lang(app, message.chat.id)
    games = await app.store.games_for_user(message.from_user.id)
    await message.answer(
        texts.chats_text(len(games), lang),
        reply_markup=chats_kb(games, app.settings.bot_username, lang),
    )


@router.message(Command("settings", "lang"))
async def cmd_settings(message: Message, app: ChatApp) -> None:
    lang = await app.store.get_lang(message.chat.id)
    if _is_group(message) and message.from_user and not await _is_admin(app, message.chat.id, message.from_user.id):
        await message.answer(t(lang, "lang.admin_only"))
        return
    await message.answer(texts.settings_text(lang), reply_markup=await _settings_kb(app, message, lang))


@router.callback_query(F.data.startswith("lang:"))
async def cb_lang(query: CallbackQuery, app: ChatApp) -> None:
    parts = _cb_parts(query.data, 2)
    if not parts or not query.message or not query.from_user:
        await query.answer()
        return
    lang = parts[1]
    chat = query.message.chat
    if chat.type in {ChatType.GROUP, ChatType.SUPERGROUP} and not await _is_admin(app, chat.id, query.from_user.id):
        await query.answer(t(await _lang(app, chat.id), "lang.admin_only"), show_alert=True)
        return
    saved = await app.store.set_lang(chat.id, lang)
    await query.answer(texts.lang_switched(saved))
    await query.message.answer(texts.lang_switched(saved))


@router.message(Command("config"))
async def cmd_config(message: Message, app: ChatApp) -> None:
    lang = await _lang(app, message.chat.id)
    if not _is_group(message):
        await message.answer(t(lang, "mafia.group_only"))
        return
    cfg = await app.chat_cfg(message.chat.id)
    await message.answer(texts.config_text(cfg, lang), reply_markup=config_kb(cfg, lang))


@router.callback_query(F.data.startswith("cfg:"))
async def cb_config(query: CallbackQuery, app: ChatApp) -> None:
    parts = (query.data or "").split(":")
    if len(parts) not in (2, 3) or not query.from_user or not query.message:
        await query.answer()
        return
    chat_id = query.message.chat.id
    lang = await _lang(app, chat_id)
    if not await _is_admin(app, chat_id, query.from_user.id):
        await query.answer(t(lang, "config.admin_only"), show_alert=True)
        return
    cfg = await app.chat_cfg(chat_id)
    key = parts[1]
    if key == "mode" and len(parts) == 3 and parts[2] in MODES:
        await app.store.set_chat_setting(chat_id, "mode", parts[2])
    elif key in ("reveal", "mute", "anon"):
        await app.store.set_chat_setting(chat_id, key, not cfg[key])
    elif key == "roles":
        await query.answer()
        with contextlib.suppress(TelegramAPIError):
            await cast(Message, query.message).edit_text(
                t(lang, "config.roles_title"), reply_markup=config_roles_kb(cfg["off"], lang)
            )
        return
    elif key == "back":
        pass
    elif key in ("day", "night"):
        from tezmafia.modules.shop.domain.shop import PREMIUM_DAY_CHOICES, PREMIUM_NIGHT_CHOICES

        choices: tuple[int, ...]
        if await app.store.chat_premium(chat_id):
            choices = PREMIUM_DAY_CHOICES if key == "day" else PREMIUM_NIGHT_CHOICES
        else:
            choices = DAY_CHOICES if key == "day" else NIGHT_CHOICES
        nxt = choices[(choices.index(cfg[key]) + 1) % len(choices)] if cfg[key] in choices else choices[0]
        await app.store.set_chat_setting(chat_id, key, nxt)
    else:
        await query.answer()
        return
    cfg = await app.chat_cfg(chat_id)
    await query.answer(t(lang, "config.saved"))
    with contextlib.suppress(TelegramAPIError):
        await cast(Message, query.message).edit_text(texts.config_text(cfg, lang), reply_markup=config_kb(cfg, lang))


@router.callback_query(F.data.startswith("cfr:"))
async def cb_config_role(query: CallbackQuery, app: ChatApp) -> None:
    """Switch one special role on or off for the group's next tables."""
    parts = _cb_parts(query.data, 2)
    if not parts or parts[1] not in SPECIALS or not query.from_user or not query.message:
        await query.answer()
        return
    chat_id = query.message.chat.id
    lang = await _lang(app, chat_id)
    if not await _is_admin(app, chat_id, query.from_user.id):
        await query.answer(t(lang, "config.admin_only"), show_alert=True)
        return
    off = (await app.chat_cfg(chat_id))["off"]
    off = [r for r in off if r != parts[1]] if parts[1] in off else [*off, parts[1]]
    await app.store.set_chat_setting(chat_id, "off", off)
    await query.answer(t(lang, "config.saved"))
    with contextlib.suppress(TelegramAPIError):
        await cast(Message, query.message).edit_reply_markup(reply_markup=config_roles_kb(off, lang))


@router.message(Command("app"))
async def cmd_app(message: Message, app: ChatApp) -> None:
    await _send_app(app, message, await _lang(app, message.chat.id))


@router.callback_query(F.data.startswith("m:"))
async def cb_menu(query: CallbackQuery, app: ChatApp) -> None:
    if not query.from_user or not query.data:
        return
    action = query.data.split(":", 1)[1]
    await query.answer()
    if not query.message:
        return
    lang = await _lang(app, query.message.chat.id)
    if action == "profile":
        acc = await app.store.get_account(query.from_user.id)
        await _answer_with_photo(
            cast(Message, query.message),
            media("menu_profile"),
            progress_texts.profile_text(
                acc["name"] or query.from_user.first_name,
                acc["games"],
                acc["wins"],
                acc["coins"],
                acc["gems"],
                acc["inventory"],
                acc.get("next_role", ""),
                vip_until=acc.get("vip_until"),
                badge=acc.get("badge", ""),
                xp=acc.get("xp", 0),
                achievements=await app.store.achievement_count(query.from_user.id),
                recruiter=await app.store.has_ref_title(query.from_user.id),
                lang=lang,
            ),
        )
        return
    if action == "shop":
        acc = await app.store.get_account(query.from_user.id)
        await _answer_with_photo(
            cast(Message, query.message),
            media("menu_shop"),
            shop_texts.shop_text(acc["coins"], acc["gems"], acc["inventory"], lang),
            reply_markup=shop_kb(lang),
        )
        return
    if action == "roles":
        await query.message.answer(texts.roles_catalog(lang), reply_markup=roles_kb(lang))
        return
    if action == "gems":
        acc = await app.store.get_account(query.from_user.id)
        owned = await app.store.owned_badges(query.from_user.id)
        await query.message.answer(
            shop_texts.gems_text(acc["gems"], lang), reply_markup=gems_kb(owned, acc["badge"], lang)
        )
        return
    if action == "lang":
        private = query.message.chat.type == ChatType.PRIVATE
        hidden = await app.store.recruiter_hidden(query.from_user.id) if private else None
        await query.message.answer(texts.settings_text(lang), reply_markup=lang_kb(lang, hidden))
        return
    if action == "chats":
        games = await app.store.games_for_user(query.from_user.id)
        await query.message.answer(
            texts.chats_text(len(games), lang),
            reply_markup=chats_kb(games, app.settings.bot_username, lang),
        )


@router.message(Command("help"))
async def cmd_help(message: Message, app: ChatApp) -> None:
    lang = await _lang(app, message.chat.id)
    rich_ok = False
    try:
        await cast(Bot, message.bot).send_rich_message(
            message.chat.id,
            InputRichMessage(html=texts.help_html(lang)),
        )
        rich_ok = True
    except TelegramAPIError:
        pass
    await _answer_with_photo(
        message,
        media("menu_help"),
        t(lang, "btn.shortcuts") if rich_ok else texts.help_text(lang),
        reply_markup=menu_kb(lang),
    )


async def _settings_kb(app: ChatApp, message: Message, lang: str) -> InlineKeyboardMarkup:
    """Language buttons, plus the recruiters-list visibility toggle in a private chat."""
    private = message.chat.type == ChatType.PRIVATE and message.from_user is not None
    hidden = await app.store.recruiter_hidden(message.chat.id) if private else None
    return lang_kb(lang, hidden)


DAY_CHOICES = (60, 90, 120)


NIGHT_CHOICES = (30, 45, 60)
