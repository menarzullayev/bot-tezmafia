from __future__ import annotations

import logging
import time
from html import escape

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    Message,
)

from tezmafia.modules.clans.presentation.protocols import ClansApp
from tezmafia.modules.social.domain.social import CLAN_COST, CLAN_MAX, TOUR_GEMS, clean_clan_name, week_key
from tezmafia.shared.i18n import t
from tezmafia.shared.presentation.common import _lang

log = logging.getLogger(__name__)
router = Router(name="clans")


@router.message(Command("clan"))
async def cmd_clan(message: Message, command: CommandObject, app: ClansApp) -> None:

    if not message.from_user:
        return
    user = message.from_user
    lang = await _lang(app, message.chat.id)
    action, _, rest = (command.args or "").strip().partition(" ")
    action = action.lower()
    season = time.strftime("%Y-%m")

    async def fail(why: str) -> None:
        await message.answer(t(lang, "clan.error", why=t(lang, f"clan.why.{why}")))

    if action == "create":
        name = clean_clan_name(rest)
        if not name:
            await fail("name")
            return
        result = await app.store.create_clan(user.id, user.first_name, name, CLAN_COST)
        if result != "ok":
            await fail(result)
            return
        await message.answer("🛡 " + t(lang, "clan.created", name=escape(name)))
    elif action == "join":
        name = clean_clan_name(rest)
        result, clan = await app.store.join_clan(user.id, name or rest, CLAN_MAX) if name else ("none", None)
        if result != "ok" or not clan:
            await fail(result)
            return
        await message.answer("🛡 " + t(lang, "clan.joined", name=escape(clan.name)))
    elif action == "leave":
        if not await app.store.leave_clan(user.id):
            await fail("no_clan")
            return
        await message.answer(t(lang, "clan.left"))
    elif action == "top":
        rows = await app.store.cached(("clan_top", season), lambda: app.store.clan_top(season))
        lines = [f"🛡 <b>{t(lang, 'clan.top', season=season)}</b>"]
        lines += [f"{i}. {escape(n)} — {w} · 👥{m}" for i, (n, m, w) in enumerate(rows, start=1)]
        await message.answer("\n".join(lines) if rows else t(lang, "top.empty"))
    else:
        clan = await app.store.clan_of(user.id)
        text = t(lang, "clan.help", cost=CLAN_COST)
        if clan:
            members, wins = await app.store.clan_stats(clan.id, season)
            text = (
                "🛡 " + t(lang, "clan.info", name=escape(clan.name), n=members, max=CLAN_MAX, wins=wins) + "\n\n" + text
            )
        await message.answer(text)


@router.message(Command("tournament"))
async def cmd_tournament(message: Message, app: ClansApp) -> None:

    lang = await _lang(app, message.chat.id)
    week = week_key()
    rows = await app.store.cached(("week", week), lambda: app.store.week_top(week))
    lines = [
        f"🏆 <b>{t(lang, 'tour.title', week=week)}</b>",
        t(lang, "tour.rules", g1=TOUR_GEMS[0], g2=TOUR_GEMS[1], g3=TOUR_GEMS[2]),
        "",
    ]
    lines += [t(lang, "tour.row", i=i, name=escape(n), points=p) for i, (_, n, p) in enumerate(rows, start=1)]
    if not rows:
        lines.append(t(lang, "top.empty"))
    await message.answer("\n".join(lines))
