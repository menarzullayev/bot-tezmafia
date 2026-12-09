from __future__ import annotations

import logging
import time

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    Message,
)

from tezmafia.modules.schedule.presentation.protocols import ScheduleApp
from tezmafia.shared.i18n import t
from tezmafia.shared.keyboards import (
    remind_kb,
)
from tezmafia.shared.presentation.common import _cb_parts, _is_admin, _is_group, _lang

log = logging.getLogger(__name__)
router = Router(name="schedule")


@router.message(Command("schedule"))
async def cmd_schedule(message: Message, command: CommandObject, app: ScheduleApp) -> None:
    lang = await _lang(app, message.chat.id)
    if not message.from_user or not _is_group(message):
        await message.answer(t(lang, "mafia.group_only"))
        return
    if not await _is_admin(app, message.chat.id, message.from_user.id):
        await message.answer(t(lang, "config.admin_only"))
        return
    arg = (command.args or "").strip().lower()
    if arg in ("off", "stop", "cancel"):
        await app.store.cancel_schedule(message.chat.id)
        await message.answer(t(lang, "sched.off"))
        return
    at = _parse_hhmm(arg)
    if at is None:
        await message.answer(t(lang, "sched.usage"))
        return
    sid = await app.store.create_schedule(message.chat.id, at, message.from_user.id, message.from_user.first_name)
    when = f'<tg-time unix="{int(at)}" format="wDT">{time.strftime("%d.%m %H:%M", time.localtime(at))}</tg-time>'
    await message.answer("📅 " + t(lang, "sched.set", when=when), reply_markup=remind_kb(sid, lang))


@router.callback_query(F.data.startswith("sub:"))
async def cb_subscribe(query: CallbackQuery, app: ScheduleApp) -> None:
    parts = _cb_parts(query.data, 2)
    if not parts or not parts[1].isdigit() or not query.from_user:
        await query.answer()
        return
    lang = await _lang(app, query.from_user.id)
    ok = await app.store.subscribe(int(parts[1]), query.from_user.id)
    await query.answer(t(lang, "sched.subscribed") if ok else t(lang, "sched.off"), show_alert=not ok)


def _parse_hhmm(raw: str, now: float | None = None) -> float | None:
    """Next local occurrence of HH:MM (today if still ahead, else tomorrow)."""
    parts = raw.replace(".", ":").split(":")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    hh, mm = int(parts[0]), int(parts[1])
    if not (0 <= hh < 24 and 0 <= mm < 60):
        return None
    now = now or time.time()
    lt = time.localtime(now)
    at = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))
    return at if at > now + 60 else at + 86400
