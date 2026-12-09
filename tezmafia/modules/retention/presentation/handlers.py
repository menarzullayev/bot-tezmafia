from __future__ import annotations

import logging
import time

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import (
    Message,
)

from tezmafia.modules.retention.presentation import texts as retention_texts
from tezmafia.modules.retention.presentation.protocols import RetentionApp
from tezmafia.shared.i18n import t
from tezmafia.shared.presentation.common import _lang

log = logging.getLogger(__name__)
router = Router(name="retention")


@router.message(Command("daily"))
async def cmd_daily(message: Message, app: RetentionApp) -> None:
    if not message.from_user:
        return
    lang = await _lang(app, message.chat.id)
    today = time.strftime("%Y-%m-%d")
    yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    got = await app.store.claim_daily(message.from_user.id, message.from_user.first_name, today, yesterday)
    if got is None:
        midnight = time.mktime((*time.localtime()[:3], 0, 0, 0, 0, 0, -1)) + 86400
        when = f'<tg-time unix="{int(midnight)}" format="r">00:00</tg-time>'
        await message.answer(t(lang, "daily.already", when=when))
        return
    gem = t(lang, "daily.gem") if got["gems"] else ""
    await message.answer("🎁 " + t(lang, "daily.got", coins=got["coins"], gem=gem, streak=got["streak"]))


@router.message(Command("quests"))
async def cmd_quests(message: Message, app: RetentionApp) -> None:
    if not message.from_user:
        return
    lang = await _lang(app, message.chat.id)
    day = time.strftime("%Y-%m-%d")
    await message.answer(retention_texts.quests_text(day, await app.store.quest_state(day, message.from_user.id), lang))
