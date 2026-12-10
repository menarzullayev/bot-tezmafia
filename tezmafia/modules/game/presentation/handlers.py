"""Game table handlers for the group lobby, night actions, votes, lynch and last words (L3 PR 5b).

Routers: `router` (commands and callbacks, attached first) and `catchall` (attached last: last words and night
deletion). Registration order is the order of the decorators here, so the routing order of the bot is unchanged.
"""

from __future__ import annotations

import functools
import logging
import time
from html import escape

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import (
    TelegramAPIError,
)
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    ChatMemberUpdated,
    EphemeralMessageParameters,
    ErrorEvent,
    Message,
)

from tezmafia.modules.game.domain.engine import (
    Game,
    Phase,
    add_bot,
    can_start,
    cancel,
    extend_lobby,
    join,
    leave,
    mark_dm_ok,
    set_lynch_vote,
    set_night_action,
    set_vote,
)
from tezmafia.modules.game.infrastructure.mute import unmute_all
from tezmafia.modules.game.presentation import texts as game_texts
from tezmafia.modules.game.presentation.protocols import GameApp
from tezmafia.modules.retention.domain.retention import (
    normalize_source,
)
from tezmafia.shared import texts
from tezmafia.shared.brand import media
from tezmafia.shared.emoji import FX
from tezmafia.shared.i18n import phase_label, t
from tezmafia.shared.keyboards import host_kb
from tezmafia.shared.presentation.common import (
    NO_PREVIEW,
    _answer_with_photo,
    _cb_parts,
    _is_group,
    _lang,
    _seat,
    _send_app,
)
from tezmafia.shared.resilience.calls import chat_member

log = logging.getLogger(__name__)
router = Router(name="game")
catchall = Router(name="catchall")


async def _wear_badge(app: GameApp, game: Game, user_id: int) -> None:
    player = game.by_user(user_id)
    if player:
        player.badge = await app.store.shown_badge(user_id)


async def _in_chat(app: GameApp, chat_id: int, user_id: int) -> bool:
    """Whether the user is currently a member of the group; unknown counts as yes."""
    try:
        member = await chat_member(app.bot, chat_id, user_id)
    except TelegramAPIError:
        return True
    return member.status not in {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}


@router.message(Command("mafia", "newgame", "game"))
async def cmd_mafia(message: Message, app: GameApp) -> None:
    if not message.from_user or not _is_group(message):
        await message.answer(t(await _lang(app, message.chat.id), "mafia.group_only"))
        return
    async with app.locks(message.chat.id):
        existing = await app.store.active_in_chat(message.chat.id)
        if existing and existing.phase != Phase.FINISHED:
            if existing.phase == Phase.LOBBY:
                await app.refresh_lobby(existing)
            else:
                lang = await _lang(app, message.chat.id)
                await message.answer(t(lang, "mafia.busy", phase=phase_label(lang, existing.phase)))
            return
        user = message.from_user
        if await app.store.is_banned(message.chat.id, user.id):
            await message.answer(t(await _lang(app, message.chat.id), "mod.you_banned"))
            return
        await app.open_lobby(message.chat.id, user.id, user.first_name, user.username)


@router.message(Command("join"))
async def cmd_join(message: Message, app: GameApp) -> None:
    if not message.from_user or not _is_group(message):
        return
    async with app.locks(message.chat.id):
        game = await app.store.active_in_chat(message.chat.id)
        if not game or game.phase != Phase.LOBBY:
            await message.answer(t(await _lang(app, message.chat.id), "extend.no_lobby"))
            return
        if await app.store.is_banned(message.chat.id, message.from_user.id):
            await message.answer(t(await _lang(app, message.chat.id), "mod.you_banned"))
            return
        ok, reason = join(game, message.from_user.id, message.from_user.first_name, message.from_user.username)
        await _wear_badge(app, game, message.from_user.id)
        await app.persist(game)
        if not ok and reason == "full":
            await message.answer(texts.action_reason("full", await _lang(app, message.chat.id)))
            return
        await app.refresh_lobby(game)
        if not (player := game.by_user(message.from_user.id)) or not player.dm_ok:
            await message.answer(
                t(
                    await _lang(app, message.chat.id),
                    "join.open_dm",
                    link=f"https://t.me/{app.settings.bot_username}?start=g_{game.id}",
                ),
                link_preview_options=NO_PREVIEW,
            )


@router.message(Command("cancel", "stopmafia", "stop"))
async def cmd_cancel(message: Message, app: GameApp) -> None:
    if not message.from_user or not _is_group(message):
        return
    async with app.locks(message.chat.id):
        game = await app.store.active_in_chat(message.chat.id)
        lang = await _lang(app, message.chat.id)
        if not game:
            await message.answer(t(lang, "status.none"))
            return
        if message.from_user.id not in {game.host_id, app.settings.owner_id}:
            await message.answer(t(lang, "cancel.host_only"))
            return
        app.cancel_timer(game.id)
        cancel(game)
        await app.persist(game)
        await app.unpin_lobby(game)
        await unmute_all(app.bot, game)
        await message.answer(texts.cancelled(lang))


@router.message(Command("status"))
async def cmd_status(message: Message, app: GameApp) -> None:
    if not _is_group(message):
        lang = await _lang(app, message.chat.id)
        game = await app.store.by_user_lobby_or_live(message.from_user.id) if message.from_user else None
        if not game:
            await message.answer(t(lang, "status.none"))
            return
        await message.answer(t(lang, "status.phase", phase=phase_label(lang, game.phase), n=len(game.alive_players())))
        return
    lang = await _lang(app, message.chat.id)
    game = await app.store.active_in_chat(message.chat.id)
    if not game:
        await message.answer(t(lang, "status.none"))
        return
    if game.phase == Phase.LOBBY:
        await app.refresh_lobby(game)
        return
    await message.answer(
        t(
            lang,
            "status.live",
            phase=phase_label(lang, game.phase),
            round=game.round,
            n=len(game.alive_players()),
        )
    )


@router.message(Command("leave"))
async def cmd_leave(message: Message, app: GameApp) -> None:
    if not message.from_user or not _is_group(message):
        return
    async with app.locks(message.chat.id):
        game = await app.store.active_in_chat(message.chat.id)
        if not game or game.phase != Phase.LOBBY:
            await message.answer(t(await _lang(app, message.chat.id), "leave.not_lobby"))
            return
        leave(game, message.from_user.id)
        await app.persist(game)
        await app.refresh_lobby(game)
        await message.answer(t(await _lang(app, message.chat.id), "leave.ok"))


@router.message(Command("extend", "prolong"))
async def cmd_extend(message: Message, app: GameApp) -> None:
    if not message.from_user or not _is_group(message):
        return
    async with app.locks(message.chat.id):
        game = await app.store.active_in_chat(message.chat.id)
        if not game:
            await message.answer(t(await _lang(app, message.chat.id), "extend.no_lobby"))
            return
        lang = await _lang(app, message.chat.id)
        if message.from_user.id not in {game.host_id, app.settings.owner_id}:
            await message.answer(t(lang, "next.host_only"))
            return
        ok, reason = extend_lobby(game, app.settings.extend_seconds, app.settings.max_extends)
        if not ok:
            await message.answer(texts.action_reason(reason, lang))
            return
        await app.persist(game)
        remain = max(1.0, (game.deadline or time.time()) - time.time())
        app.schedule(game.id, remain, functools.partial(app._timed_lobby_expire, game.id))
        await message.answer(texts.extended(app.settings.extend_seconds, lang))


@router.message(Command("next"))
async def cmd_next(message: Message, app: GameApp) -> None:
    if not message.from_user or not _is_group(message):
        return
    game = await app.store.active_in_chat(message.chat.id)
    if not game:
        await message.answer(t(await _lang(app, message.chat.id), "status.none"))
        return
    lang = await _lang(app, message.chat.id)
    if message.from_user.id not in {game.host_id, app.settings.owner_id}:
        await message.answer(t(lang, "next.host_only"))
        return
    if await app.skip_phase(game):
        await message.answer(texts.next_phase(lang))
    else:
        await message.answer(
            texts.start_reason("too_few", lang) if game.phase == Phase.LOBBY else texts.action_reason("not_night", lang)
        )


@router.callback_query(F.data.startswith("rm:"))
async def cb_rematch(query: CallbackQuery, app: GameApp) -> None:
    """One tap after a game: a new lobby in the same group, and the previous players get a DM invite."""
    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user or not query.message:
        await query.answer()
        return
    old = await app.store.load(parts[1])
    chat_id = query.message.chat.id
    lang = await _lang(app, chat_id)
    if not old or old.chat_id != chat_id:
        await query.answer()
        return
    user = query.from_user
    async with app.locks(chat_id):
        existing = await app.store.active_in_chat(chat_id)
        if existing:
            await query.answer(t(lang, "mafia.busy", phase=phase_label(lang, existing.phase)), show_alert=True)
            return
        game = await app.open_lobby(chat_id, user.id, user.first_name, user.username)
    await query.answer()
    link = f"https://t.me/{app.settings.bot_username}?start=g_{game.id}"
    for p in old.players:
        if p.user_id != user.id:
            await app.dm(
                p.user_id, t(await app.lang(p.user_id), "rematch.invite", host=escape(user.first_name), link=link)
            )


async def _seat_bots(app: GameApp, game: Game, user_id: int, count: int, lang: str) -> str | None:
    """Host (or owner) fills seats with bots; returns a refusal text or None."""
    if user_id not in {game.host_id, app.settings.owner_id}:
        return t(lang, "next.host_only")
    for _ in range(max(1, min(count, 22))):
        ok, reason = add_bot(game, t(lang, "bot.name"))
        if not ok:
            if reason == "full":
                break
            return t(lang, "extend.no_lobby")
    await app.persist(game)
    await app.refresh_lobby(game)
    return None


@router.message(Command("addbot"))
async def cmd_addbot(message: Message, command: CommandObject, app: GameApp) -> None:
    if not message.from_user or not _is_group(message):
        return
    lang = await _lang(app, message.chat.id)
    arg = (command.args or "").strip()
    async with app.locks(message.chat.id):
        game = await app.store.active_in_chat(message.chat.id)
        if not game or game.phase != Phase.LOBBY:
            await message.answer(t(lang, "extend.no_lobby"))
            return
        refusal = await _seat_bots(app, game, message.from_user.id, int(arg) if arg.isdigit() else 1, lang)
    if refusal:
        await message.answer(refusal)


@router.callback_query(F.data.startswith("ab:"))
async def cb_addbot(query: CallbackQuery, app: GameApp) -> None:
    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user:
        await query.answer()
        return
    lang = await _lang(app, query.from_user.id)
    async with app.game_lock(parts[1]):
        game = await app.store.load(parts[1])
        if not game or game.phase != Phase.LOBBY:
            await query.answer(t(lang, "extend.no_lobby"), show_alert=True)
            return
        refusal = await _seat_bots(app, game, query.from_user.id, 1, lang)
    await query.answer(refusal or "🤖", show_alert=bool(refusal))


@router.message(Command("startgame"))
async def cmd_startgame(message: Message, app: GameApp) -> None:
    if not message.from_user or not _is_group(message):
        return
    async with app.locks(message.chat.id):
        game = await app.store.active_in_chat(message.chat.id)
        lang = await _lang(app, message.chat.id)
        if not game:
            await message.answer(t(lang, "extend.no_lobby"))
            return
        if message.from_user.id not in {game.host_id, app.settings.owner_id}:
            await message.answer(t(lang, "startgame.host_only"))
            return
        ok, reason = can_start(game)
        if not ok:
            await message.answer(texts.start_reason(reason, lang))
            return
        await app.start_game(game)


@router.message(Command("action"))
async def cmd_action(message: Message, command: CommandObject, app: GameApp) -> None:
    if not message.from_user or message.chat.type != ChatType.PRIVATE:
        return
    try:
        seat = int((command.args or "").strip())
    except ValueError:
        await message.answer(t(await _lang(app, message.chat.id), "action.usage"))
        return
    lang = await _lang(app, message.chat.id)
    found = await app.store.by_user_lobby_or_live(message.from_user.id)
    if not found:
        await message.answer(t(lang, "no_game"))
        return
    async with app.game_lock(found.id):
        game = await app.store.load(found.id)
        if not game:
            await message.answer(t(lang, "no_game"))
            return
        ok, reason = set_night_action(game, message.from_user.id, seat)
        if not ok:
            await message.answer(texts.action_reason(reason, lang))
            return
        await app.persist(game)
        target = game.by_seat(seat)
        await message.answer(texts.picked(target.html_label() if target else str(seat), lang))


@router.message(Command("vote"))
async def cmd_vote(message: Message, command: CommandObject, app: GameApp) -> None:
    if not message.from_user:
        return
    try:
        seat = int((command.args or "").strip())
    except ValueError:
        await message.answer(t(await _lang(app, message.chat.id), "vote.usage"))
        return
    lang = await _lang(app, message.chat.id)
    found = (
        await app.store.active_in_chat(message.chat.id)
        if _is_group(message)
        else await app.store.by_user_lobby_or_live(message.from_user.id)
    )
    if not found:
        await message.answer(t(lang, "no_game"))
        return
    async with app.game_lock(found.id):
        game = await app.store.load(found.id)
        if not game:
            await message.answer(t(lang, "no_game"))
            return
        ok, reason = set_vote(game, message.from_user.id, seat)
        if not ok:
            await message.answer(texts.action_reason(reason, lang))
            return
        await app.persist(game)
        target = game.by_seat(seat)
        await app.refresh_vote(game)
        await message.answer(texts.voted(target.html_label() if target else str(seat), lang))


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, app: GameApp) -> None:
    if not message.from_user:
        return
    payload = (command.args or "").strip()
    if message.chat.type != ChatType.PRIVATE:
        await cmd_mafia(message, app)
        return
    lang = await _lang(app, message.chat.id)

    await app.store.record_source(message.from_user.id, normalize_source(payload))
    if payload.startswith("ref_") and payload[4:].isdigit():
        from tezmafia.modules.retention.domain.retention import REF_NEW_COINS

        if await app.store.add_referral(message.from_user.id, int(payload[4:])):
            await message.answer(t(lang, "invite.welcome", coins=REF_NEW_COINS))
        payload = ""
    if payload == "app":
        await _send_app(app, message, lang)
        return
    if not payload.startswith("g_"):
        await _answer_with_photo(
            message,
            media("menu_start"),
            texts.host_menu_text(lang),
            reply_markup=host_kb(app.settings.bot_username, lang),
        )
        return
    game_id = payload[2:]
    async with app.game_lock(game_id):
        game = await app.store.load(game_id)
        if not game:
            await message.answer(t(lang, "start.not_found"))
            return
        if game.phase == Phase.LOBBY and not game.by_user(message.from_user.id):
            if not await _in_chat(app, game.chat_id, message.from_user.id):
                await message.answer(t(lang, "start.not_member"))
                return
            if await app.store.is_banned(game.chat_id, message.from_user.id):
                await message.answer(t(lang, "mod.you_banned"))
                return
            join(game, message.from_user.id, message.from_user.first_name, message.from_user.username)
            await _wear_badge(app, game, message.from_user.id)
        player = game.by_user(message.from_user.id)
        if not player:
            await message.answer(t(lang, "start.not_in"))
            return
        mark_dm_ok(game, message.from_user.id)
        await app.persist(game)
        await message.answer(texts.dm_opened(lang), message_effect_id=FX["thumbsup"])
        if game.phase == Phase.LOBBY:
            await app.refresh_lobby(game)


@router.callback_query(F.data.startswith("s:"))
async def cb_start(query: CallbackQuery, app: GameApp) -> None:
    if not query.from_user or not query.data:
        return
    parts = _cb_parts(query.data, 2)
    if not parts:
        await query.answer()
        return
    game_id = parts[1]
    async with app.game_lock(game_id):
        game = await app.store.load(game_id)
        lang = await _lang(app, query.from_user.id)
        if not game:
            await query.answer(t(lang, "cb.no_game"), show_alert=True)
            return
        if query.from_user.id != game.host_id:
            await query.answer(t(lang, "cb.host_only"), show_alert=True)
            return
        ok, reason = can_start(game)
        if not ok:
            await query.answer(texts.start_reason(reason, lang), show_alert=True)
            return
        await query.answer(t(lang, "cb.starting"))
        await app.start_game(game)


@router.callback_query(F.data.startswith("l:"))
async def cb_leave(query: CallbackQuery, app: GameApp) -> None:
    if not query.from_user or not query.data:
        return
    parts = _cb_parts(query.data, 2)
    if not parts:
        await query.answer()
        return
    game_id = parts[1]
    async with app.game_lock(game_id):
        game = await app.store.load(game_id)
        lang = await _lang(app, query.from_user.id)
        if not game or game.phase != Phase.LOBBY:
            await query.answer(t(lang, "cb.lobby_closed"), show_alert=True)
            return
        leave(game, query.from_user.id)
        await app.persist(game)
        await query.answer(t(lang, "leave.ok"))
        await app.refresh_lobby(game)


@router.callback_query(F.data.regexp(r"^n[a-z]:"))
async def cb_night(query: CallbackQuery, app: GameApp) -> None:
    if not query.from_user or not query.data or query.message is None:
        return
    if query.message.chat.type != ChatType.PRIVATE:
        await query.answer(t(await _lang(app, query.from_user.id), "cb.dm_only"), show_alert=True)
        return
    parts = _cb_parts(query.data, 3)
    seat = _seat(parts[2]) if parts else None
    if not parts or seat is None:
        await query.answer()
        return
    prefix, game_id, seat_s = parts
    lang = await _lang(app, query.from_user.id)
    async with app.game_lock(game_id):
        game = await app.store.load(game_id)
        if not game:
            await query.answer(t(lang, "cb.no_game"), show_alert=True)
            return
        kind = "shoot" if prefix == "ns" else ""
        ok, reason = set_night_action(game, query.from_user.id, seat, kind=kind)
        if not ok:
            await query.answer(texts.action_reason(reason, lang), show_alert=True)
            return
        await app.persist(game)
        target = game.by_seat(seat)
        await query.answer(texts.picked(target.html_label() if target else seat_s, lang))


@router.callback_query(F.data.startswith("v:"))
async def cb_vote(query: CallbackQuery, app: GameApp) -> None:
    if not query.from_user or not query.data:
        return
    parts = _cb_parts(query.data, 3)
    seat = _seat(parts[2]) if parts else None
    if not parts or seat is None:
        await query.answer()
        return
    _, game_id, seat_s = parts
    async with app.game_lock(game_id):
        game = await app.store.load(game_id)
        lang = await _lang(app, query.from_user.id)
        if not game:
            await query.answer(t(lang, "cb.no_game"), show_alert=True)
            return
        ok, reason = set_vote(game, query.from_user.id, seat)
        if not ok:
            await query.answer(texts.action_reason(reason, lang), show_alert=True)
            return
        await app.persist(game)
        target = game.by_seat(seat)
        await app.refresh_vote(game)
        await query.answer(texts.voted(target.html_label() if target else seat_s, lang), show_alert=False)


@router.callback_query(F.data.startswith("vx:"))
async def cb_vote_clear(query: CallbackQuery, app: GameApp) -> None:
    if not query.from_user or not query.data:
        return
    parts = _cb_parts(query.data, 2)
    if not parts:
        await query.answer()
        return
    game_id = parts[1]
    async with app.game_lock(game_id):
        game = await app.store.load(game_id)
        lang = await _lang(app, query.from_user.id)
        if not game:
            await query.answer(t(lang, "cb.no_game"), show_alert=True)
            return
        ok, reason = set_vote(game, query.from_user.id, None)
        if not ok:
            await query.answer(texts.action_reason(reason, lang), show_alert=True)
            return
        await app.persist(game)
        await app.refresh_vote(game)
        await query.answer(texts.action_reason("cleared", lang))


@router.callback_query(F.data.startswith("me:"))
async def cb_my_role(query: CallbackQuery, app: GameApp) -> None:
    """Role reminder in the group, seen only by the presser (ephemeral message, Bot API 10.2)."""
    parts = _cb_parts(query.data, 2)
    if not parts or not query.from_user or not query.message:
        await query.answer()
        return
    lang = await _lang(app, query.from_user.id)
    game = await app.store.load(parts[1])
    player = game.by_user(query.from_user.id) if game else None
    if not game or not player or not player.role:
        await query.answer(t(lang, "role.not_playing"), show_alert=True)
        return
    try:
        await app.bot.send_message(
            query.message.chat.id,
            game_texts.role_dm(game, query.from_user.id, lang),
            ephemeral_message_parameters=EphemeralMessageParameters(
                receiver_user_id=query.from_user.id, callback_query_id=query.id
            ),
            link_preview_options=NO_PREVIEW,
        )
        await query.answer()
    except TelegramAPIError:
        # Older clients or a rejected ephemeral: a private alert carries the role title instead.
        from tezmafia.shared.i18n import role_title

        await query.answer(f"🔒 {role_title(lang, player.role)}", show_alert=True)


@router.my_chat_member()
async def on_my_member(update: ChatMemberUpdated, app: GameApp) -> None:
    """Greets a group when the bot is added; cancels its table when the bot is removed."""
    if update.chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP}:
        return
    old, new = update.old_chat_member.status, update.new_chat_member.status
    gone = {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}
    lang = await _lang(app, update.chat.id)
    if new in gone:
        async with app.locks(update.chat.id):
            game = await app.store.active_in_chat(update.chat.id)
            if game:
                app.cancel_timer(game.id)
                cancel(game)
                await app.persist(game)
        log.info("bot removed from chat=%s", update.chat.id)
        return
    if old in gone:
        adder = getattr(update, "from_user", None)
        if adder and not adder.is_bot:
            await app.store.record_founder(update.chat.id, adder.id)
        text = t(lang, "group.welcome")
        if new != ChatMemberStatus.ADMINISTRATOR:
            text += "\n\n" + t(lang, "group.need_admin")
        try:
            await app.bot.send_message(update.chat.id, text, link_preview_options=NO_PREVIEW)
        except TelegramAPIError:
            log.info("welcome not sent chat=%s", update.chat.id, exc_info=True)


@router.callback_query(F.data.startswith("ly:"))
async def cb_lynch(query: CallbackQuery, app: GameApp) -> None:
    if not query.from_user or not query.data:
        return
    parts = _cb_parts(query.data, 3)
    if not parts or parts[2] not in {"0", "1"}:
        await query.answer()
        return
    _prefix, game_id, bit = parts
    async with app.game_lock(game_id):
        game = await app.store.load(game_id)
        lang = await _lang(app, query.from_user.id)
        if not game:
            await query.answer(t(lang, "cb.no_game"), show_alert=True)
            return
        ok, reason = set_lynch_vote(game, query.from_user.id, bit == "1")
        if not ok:
            await query.answer(texts.action_reason(reason, lang), show_alert=True)
            return
        await app.persist(game)
        await query.answer(t(lang, "cb.yes" if bit == "1" else "cb.no"))


@router.errors()
async def on_error(event: ErrorEvent, app: GameApp) -> bool:
    """Last line of defence: log, tell the user something failed, alert the owner."""
    exc = event.exception
    log.error("handler failed: %r", exc, exc_info=exc)
    update = event.update
    try:
        if update.callback_query:
            lang = await _lang(app, update.callback_query.from_user.id)
            await update.callback_query.answer(t(lang, "error.generic"), show_alert=True)
        elif update.message and update.message.chat.type == ChatType.PRIVATE:
            await update.message.answer(t(await _lang(app, update.message.chat.id), "error.generic"))
    except Exception:
        log.debug("error reply failed", exc_info=True)
    await app.alerts.send(f"handler:{type(exc).__name__}", t("uz", "alert.handler_error", exc=repr(exc)))
    return True


@catchall.message(F.chat.type == ChatType.PRIVATE, F.text, ~F.text.startswith("/"))
async def on_last_words(message: Message, app: GameApp) -> None:
    """The first plain message an eliminated player sends within the window goes to the group."""
    if not message.from_user or not message.text:
        return
    pending = app.pending_words.pop(message.from_user.id, None)
    if not pending or time.time() > pending[2]:
        await _relay_dead(app, message)
        return
    chat_id, label, _expires = pending
    group_lang = await _lang(app, chat_id)
    text = escape(message.text.strip()[:300])
    try:
        await app.bot.send_message(chat_id, "📜 " + t(group_lang, "words.post", name=label, text=text))
    except TelegramAPIError:
        log.info("last words not delivered chat=%s", chat_id, exc_info=True)
        return
    await message.answer(t(await _lang(app, message.from_user.id), "words.sent"))


async def _relay_dead(app: GameApp, message: Message) -> None:
    """Room of the dead: a dead player's DM goes to the other dead players of the same live game."""
    if not message.from_user or not message.text:
        return
    game = await app.store.by_user_lobby_or_live(message.from_user.id)
    if not game or game.phase in (Phase.LOBBY, Phase.FINISHED):
        return
    me = game.by_user(message.from_user.id)
    if not me or me.alive:
        return
    text = f"💀 {me.html_label()}: {escape(message.text.strip()[:300])}"
    for p in game.players:
        if not p.alive and p.user_id != me.user_id:
            await app.dm(p.user_id, text)


@catchall.message(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))
async def night_delete(message: Message, app: GameApp) -> None:
    if not message.from_user or message.from_user.is_bot:
        return
    if message.text and message.text.startswith("/"):
        return
    game = await app.store.active_in_chat(message.chat.id)
    if not game or game.phase != Phase.NIGHT:
        return
    try:
        await message.delete()
    except TelegramAPIError:
        return
