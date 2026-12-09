from __future__ import annotations

import logging
import time
from typing import Any

from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import (
    TelegramAPIError,
)
from aiogram.types import (
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    WebAppInfo,
)

from tezmafia.modules.shop.domain.shop import (
    STAR_PACKS,
    VIP_STARS,
)
from tezmafia.shared.brand import ASSETS, caption_fits
from tezmafia.shared.i18n import t
from tezmafia.shared.presentation.protocols import SharedApp
from tezmafia.shared.resilience.calls import chat_member

log = logging.getLogger(__name__)


async def _answer_with_photo(message: Message, name: str | None, text: str, **kwargs: Any) -> Message:
    """Reply with a picture on top; falls back to a plain reply when the photo cannot be sent."""
    preview = kwargs.pop("link_preview_options", NO_PREVIEW)
    photo = _photo(name) if name else None
    if photo:
        try:
            if caption_fits(text):
                return await message.answer_photo(photo, caption=text, **kwargs)
            await message.answer_photo(photo)
        except TelegramAPIError:
            log.warning("menu photo failed chat=%s name=%s", message.chat.id, name, exc_info=True)
    return await message.answer(text, link_preview_options=preview, **kwargs)


def _photo(name: str) -> FSInputFile | None:
    path = ASSETS / name
    if path.is_file():
        return FSInputFile(path)
    return None


def _is_group(message: Message) -> bool:
    return message.chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}


def _cb_parts(data: str | None, count: int) -> list[str] | None:
    """Split callback data into exactly `count` parts; None for anything malformed."""
    if not data:
        return None
    parts = data.split(":")
    return parts if len(parts) == count and all(parts) else None


async def _lang(app: SharedApp, chat_id: int) -> str:
    return await app.lang(chat_id)


async def _is_admin(app: SharedApp, chat_id: int, user_id: int) -> bool:
    if user_id == app.settings.owner_id:
        return True
    try:
        member = await chat_member(app.bot, chat_id, user_id)
    except TelegramAPIError:
        return False
    return member.status in {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}


def _seat(raw: str) -> int | None:
    return int(raw) if raw.isdigit() and 0 < int(raw) <= 99 else None


async def _send_app(app: SharedApp, message: Message, lang: str) -> None:
    """web_app buttons work only in private chats; groups get a deep link that opens the bot."""
    if not app.settings.webapp_url:
        await message.answer(t(lang, "app.error"))
        return
    if _is_group(message):
        link = f"https://t.me/{app.settings.bot_username}?start=app"
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t(lang, "app.open"), url=link)]])
        await message.answer(t(lang, "app.hint"), reply_markup=kb)
        return
    await message.answer(t(lang, "app.hint"), reply_markup=_app_kb(app, lang))


def _app_kb(app: SharedApp, lang: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "app.open"), web_app=WebAppInfo(url=app.settings.webapp_url))]
        ]
    )


NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def _product(key: str, lang: str) -> tuple[str, str, int, int] | None:
    """(title, description, stars, coins) for a Stars product key, or None."""
    if key == "vip":
        return "TezMafia VIP", t(lang, "stars.inv_desc_vip"), VIP_STARS, 0
    if key == "pass":
        from tezmafia.modules.season_pass.domain.season_pass import PASS_STARS

        season = time.strftime("%Y-%m")
        return f"Qorashahar pass {season}", t(lang, "pass.inv_desc", season=season), PASS_STARS, 0
    if key == "gp":
        from tezmafia.modules.shop.domain.shop import GROUP_PREMIUM_STARS

        title = "TezMafia Premium"
        return title, t(lang, "premium.inv_desc", title=title), GROUP_PREMIUM_STARS, 0
    if key in STAR_PACKS:
        stars, coins = STAR_PACKS[key]
        return t(lang, "stars.inv_title_pack", coins=coins), t(lang, "stars.inv_desc_pack", coins=coins), stars, coins
    return None
