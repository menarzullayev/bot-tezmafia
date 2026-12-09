from __future__ import annotations

import logging
from html import escape

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    Message,
)

from tezmafia.modules.game.domain.engine import (
    Game,
    Phase,
    kick,
)
from tezmafia.modules.moderation.presentation.protocols import ModerationApp
from tezmafia.shared.i18n import t
from tezmafia.shared.presentation.common import _is_admin, _is_group, _lang, _seat

log = logging.getLogger(__name__)
router = Router(name="moderation")


@router.message(Command("ban"))
async def cmd_ban(message: Message, command: CommandObject, app: ModerationApp) -> None:
    async with app.locks(message.chat.id):
        ready = await _mod_prelude(app, message, command)
        if not ready:
            return
        lang, game, (uid, name) = ready
        await app.store.ban(message.chat.id, uid, message.from_user.id if message.from_user else 0)
        if game and game.phase != Phase.FINISHED:
            await _remove_from_game(app, game, uid)
        await message.answer(t(lang, "mod.banned", name=escape(name)))


@router.message(Command("unban"))
async def cmd_unban(message: Message, command: CommandObject, app: ModerationApp) -> None:
    ready = await _mod_prelude(app, message, command)
    if not ready:
        return
    lang, _game, (uid, name) = ready
    await app.store.unban(message.chat.id, uid)
    await message.answer(t(lang, "mod.unbanned", name=escape(name)))


@router.message(Command("kick"))
async def cmd_kick(message: Message, command: CommandObject, app: ModerationApp) -> None:
    async with app.locks(message.chat.id):
        ready = await _mod_prelude(app, message, command)
        if not ready:
            return
        lang, game, (uid, name) = ready
        if not game or not await _remove_from_game(app, game, uid):
            await message.answer(t(lang, "mod.not_found"))
            return
        await message.answer(t(lang, "mod.kicked", name=escape(name)))


async def _mod_target(
    app: ModerationApp, message: Message, command: CommandObject, game: Game | None
) -> tuple[int, str] | None:
    """Target of a moderation command: the replied-to user, a seat number, or a numeric user id."""
    reply = message.reply_to_message
    if reply and reply.from_user and not reply.from_user.is_bot:
        return reply.from_user.id, reply.from_user.first_name
    arg = (command.args or "").strip()
    seat = _seat(arg)
    if game and seat:
        p = game.by_seat(seat)
        return (p.user_id, p.first_name) if p else None
    if arg.isdigit() and len(arg) > 3:
        known = (await app.store.get_account(int(arg)))["name"]  # show a name, not the raw id, when we know it
        return int(arg), known or arg
    return None


async def _mod_prelude(
    app: ModerationApp, message: Message, command: CommandObject
) -> tuple[str, Game | None, tuple[int, str]] | None:
    if not message.from_user or not _is_group(message):
        return None
    lang = await _lang(app, message.chat.id)
    if not await _is_admin(app, message.chat.id, message.from_user.id):
        await message.answer(t(lang, "mod.admin_only"))
        return None
    game = await app.store.active_in_chat(message.chat.id)
    target = await _mod_target(app, message, command, game)
    if not target:
        await message.answer(t(lang, "mod.usage"))
        return None
    return lang, game, target


async def _remove_from_game(app: ModerationApp, game: Game, user_id: int) -> bool:
    """Kick from the lobby or the running game; finishes the game if that decides it. Caller holds the lock."""
    done, winner = kick(game, user_id)
    if not done:
        return False
    if game.phase == Phase.LOBBY:
        await app.persist(game)
        await app.refresh_lobby(game)
    elif winner:
        await app.finish(game)
    else:
        await app.persist(game)
    return True
