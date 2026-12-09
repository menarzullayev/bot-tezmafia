from __future__ import annotations

import functools
import logging
import time
from html import escape

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    Message,
)

from tezmafia.modules.social.domain.social import week_key
from tezmafia.modules.stats.presentation.protocols import StatsApp
from tezmafia.shared import texts
from tezmafia.shared.i18n import t
from tezmafia.shared.presentation.common import _is_group, _lang

log = logging.getLogger(__name__)
router = Router(name="stats")


@router.message(Command("weekly"))
async def cmd_weekly(message: Message, command: CommandObject, app: StatsApp) -> None:
    """Owner only: /weekly shows the digest and the funnel; /weekly post also posts it to the channel."""

    if not message.from_user or message.from_user.id != app.settings.owner_id:
        return
    text = await app.weekly_digest(week_key(), post=(command.args or "").strip() == "post")
    await message.answer(text)


@router.message(Command("groupstats"))
async def cmd_groupstats(message: Message, app: StatsApp) -> None:
    lang = await _lang(app, message.chat.id)
    if not _is_group(message):
        await message.answer(t(lang, "mafia.group_only"))
        return
    season = time.strftime("%Y-%m")
    stats = await app.store.cached(
        ("group", message.chat.id, season), lambda: app.store.group_stats(message.chat.id, season)
    )
    text = texts.group_stats_text(stats, season, lang)
    if await app.store.chat_premium(message.chat.id):
        lines = ["", t(lang, "gs.months")]
        for back in range(3):
            month = _month_back(back)
            top = await app.store.season_top(month, chat_id=message.chat.id, limit=1)
            m = await app.store.cached(
                ("group", message.chat.id, month), functools.partial(app.store.group_stats, message.chat.id, month)
            )
            if top:
                name, _games, wins = top[0]
                lines.append(t(lang, "gs.month_row", month=month, players=m["players"], name=escape(name), wins=wins))
        text += "\n".join(lines) if len(lines) > 2 else ""
    await message.answer(text)


def _month_back(back: int) -> str:
    """YYYY-MM `back` months before this one."""
    y, m = time.localtime().tm_year, time.localtime().tm_mon - back
    while m <= 0:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}"
