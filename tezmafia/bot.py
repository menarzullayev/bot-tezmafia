from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from html import escape
from pathlib import Path
from typing import Any, cast

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatMemberStatus, ChatType, ParseMode
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeDefault,
    BufferedInputFile,
    CallbackQuery,
    ChatAdministratorRights,
    ChatMemberUpdated,
    EphemeralMessageParameters,
    ErrorEvent,
    FSInputFile,
    InputProfilePhotoStatic,
    InputRichMessage,
    MenuButtonWebApp,
    Message,
    ReactionTypeEmoji,
    WebAppInfo,
)

from tezmafia.modules.activity.infrastructure.analytics import ActivityMiddleware
from tezmafia.modules.chat.presentation import handlers as chat_handlers
from tezmafia.modules.clans.presentation import handlers as clans_handlers
from tezmafia.modules.game.domain import cards
from tezmafia.modules.game.domain.cards import role_card
from tezmafia.modules.game.domain.engine import (
    Game,
    Phase,
    add_bot,
    begin_lynch,
    begin_night,
    begin_voting,
    bot_lynch_votes,
    bot_night_moves,
    bot_votes,
    can_start,
    cancel,
    end_if_stalemate,
    extend_lobby,
    humans,
    is_bot,
    join,
    leave,
    mark_dm_ok,
    new_game,
    peek_votes,
    player_won,
    resolve_lynch,
    resolve_night,
    resolve_votes,
    set_lynch_vote,
    set_night_action,
    set_vote,
    start,
)
from tezmafia.modules.game.domain.modes import MODES
from tezmafia.modules.game.domain.roles import NIGHT_ROLES, ROLE_FACTION, SPECIALS, Role
from tezmafia.modules.game.infrastructure.mute import apply_phase_mutes, unmute_all
from tezmafia.modules.game.presentation import texts as game_texts
from tezmafia.modules.game.presentation.keyboards import lobby_kb, lynch_kb, my_role_kb, night_kb, rematch_kb, vote_kb
from tezmafia.modules.legal.presentation import handlers as legal_handlers
from tezmafia.modules.moderation.presentation import handlers as moderation_handlers
from tezmafia.modules.progress.domain.progress import Outcome, earned, level_of, xp_for
from tezmafia.modules.progress.presentation import handlers as progress_handlers
from tezmafia.modules.retention.domain.retention import (
    QUEST_COINS,
    QUEST_XP,
    RECRUITER_MONTH_GEMS,
    RECRUITER_MONTH_MIN,
    REF_INVITER_COINS,
    REF_NEW_COINS,
    normalize_source,
    quest_increments,
    todays_quests,
)
from tezmafia.modules.retention.presentation import handlers as retention_handlers
from tezmafia.modules.schedule.presentation import handlers as schedule_handlers
from tezmafia.modules.season_pass.presentation import handlers as season_pass_handlers
from tezmafia.modules.shop.domain.shop import (
    ROLE_TICKET_COST,
    SPECIAL_BADGES,
)
from tezmafia.modules.shop.presentation import handlers as shop_handlers
from tezmafia.modules.social.domain.social import (
    FAIR_AFK_PENALTY,
    FAIR_GAME_BONUS,
    FOUNDER_COINS,
    FOUNDER_GEMS,
    FOUNDER_MAX_GROUPS,
    FOUNDER_MIN_PLAYERS,
    TOUR_GEMS,
    reward_tier,
    week_key,
)
from tezmafia.modules.social.presentation import handlers as social_handlers
from tezmafia.modules.social.presentation import texts as social_texts
from tezmafia.modules.stats.presentation import handlers as stats_handlers
from tezmafia.runtime.store import Store
from tezmafia.shared import texts
from tezmafia.shared.brand import ASSETS, caption_fits, media, win_media
from tezmafia.shared.config import Settings
from tezmafia.shared.emoji import FX
from tezmafia.shared.i18n import LANGS, TG_LANG, cmd, phase_label, role_title, t
from tezmafia.shared.keyboards import add_group_url, host_kb, link_kb, share_kb
from tezmafia.shared.observability.context_aiogram import HandlerLogContext, UpdateLogContext
from tezmafia.shared.observability.logging_setup import configure_logging
from tezmafia.shared.presentation.common import (
    NO_PREVIEW,
    _answer_with_photo,
    _cb_parts,
    _is_group,
    _lang,
    _photo,
    _seat,
    _send_app,
)
from tezmafia.shared.resilience.calls import chat_member
from tezmafia.shared.resilience.limiter import TelegramSendLimiter
from tezmafia.shared.runtime import Alerter, ChatLocks, InstanceLock, RetryAfterMiddleware

log = logging.getLogger("tezmafia")
router = Router(name="tezmafia")
catchall = Router(name="catchall")

RECOVER_GRACE = 30.0
# Mode -> timer overrides on top of the group's day/night choice.
WORDS_SECONDS = 90  # how long an eliminated player may send last words
ALREADY_RUNNING = 75
NOT_PRODUCTION = 78  # not 75: the supervisor keeps retrying, so a missing flag on the live box is loud, not fatal


class App:
    def __init__(self, settings: Settings, store: Store, bot: Bot) -> None:
        self.settings = settings
        self.store = store
        self.bot = bot
        self.send_limiter = TelegramSendLimiter()
        self.locks = ChatLocks()
        self.timers: dict[str, asyncio.Task[Any]] = {}
        self._chat_of: dict[str, int] = {}
        # user_id -> (group chat, player label, expiry) for players invited to send last words
        self.pending_words: dict[int, tuple[int, str, float]] = {}
        self.alerts = Alerter(bot, settings.owner_id)
        self._pending_edits: dict[tuple[str, str], asyncio.Task[Any]] = {}
        # Result cards are rendered in threads; a burst of finished games must not take every core.
        self.card_slots = asyncio.Semaphore(4)

    async def chat_cfg(self, chat_id: int) -> dict[str, Any]:
        """The group's /config view: stored choices over the bot-wide defaults."""
        raw = await self.store.chat_settings(chat_id)
        s = self.settings
        return {
            "mode": raw.get("mode") if raw.get("mode") in MODES else "classic",
            "reveal": bool(raw.get("reveal", s.reveal_on_death)),
            "mute": bool(raw.get("mute", s.mute_night)),
            "day": int(raw.get("day", s.discussion_seconds)),
            "night": int(raw.get("night", s.night_action_seconds)),
            "anon": bool(raw.get("anon", False)),
            "off": [r for r in raw.get("off", []) if r in SPECIALS],
        }

    async def game_cfg(self, chat_id: int) -> dict[str, Any]:
        """new_game() arguments: the group's settings frozen into the game at /game time."""
        c = await self.chat_cfg(chat_id)
        s = self.settings
        timers = {"night": c["night"], "day": c["day"], "vote": s.voting_seconds, "lynch": s.lynch_seconds}
        timers.update(MODES[c["mode"]])
        timers["mute"] = int(c["mute"])  # stored with the timers so a running game keeps its rule
        return {
            **self.cfg(),
            "reveal_on_death": c["reveal"] and c["mode"] != "secret",
            "mode": c["mode"],
            "timers": timers,
            "disabled_roles": c["off"],
            "anon_vote": c["anon"],
        }

    def timer(self, game: Game, key: str) -> int:
        s = self.settings
        defaults = {
            "night": s.night_action_seconds,
            "day": s.discussion_seconds,
            "vote": s.voting_seconds,
            "lynch": s.lynch_seconds,
        }
        return int(game.timers.get(key) or defaults[key])

    def mute_on(self, game: Game) -> bool:
        return bool(game.timers.get("mute", int(self.settings.mute_night)))

    def cfg(self, game: Game | None = None) -> dict[str, Any]:
        s = self.settings
        return {
            "min_players": s.min_players,
            "max_players": s.max_players,
            "mafia_resolve": s.mafia_resolve,
            "reveal_on_death": s.reveal_on_death,
            "first_phase": s.first_phase,
        }

    async def persist(self, game: Game) -> None:
        self._chat_of[game.id] = game.chat_id
        await self.store.save(game)

    @asynccontextmanager
    async def game_lock(self, game_id: str) -> AsyncIterator[None]:
        """Lock of the chat a game lives in; handlers then reload the game under it."""
        chat_id = self._chat_of.get(game_id)
        if chat_id is None:
            game = await self.store.load(game_id)
            chat_id = game.chat_id if game else 0
            if game:
                self._chat_of[game_id] = chat_id
        async with self.locks(chat_id):
            yield

    async def lang(self, chat_id: int) -> str:
        return await self.store.get_lang(chat_id)

    def cancel_timer(self, game_id: str) -> None:
        task = self.timers.pop(game_id, None)
        if not task or task.done():
            return
        # finish() runs inside the phase timer; cancelling self drops Game Over.
        if task is asyncio.current_task():
            return
        task.cancel()

    def schedule(self, game_id: str, seconds: float, factory: Callable[[], Awaitable[None]]) -> None:
        self.cancel_timer(game_id)

        async def _run() -> None:
            try:
                await asyncio.sleep(max(0.5, seconds))
                await factory()
            except asyncio.CancelledError:
                return
            except Exception as exc:
                log.exception("timer failed game=%s", game_id)
                await self.alerts.send(f"timer:{type(exc).__name__}", f"⚠️ Taymer xatosi, o'yin {game_id}: {exc!r}")

        self.timers[game_id] = asyncio.create_task(_run())

    async def safe_group(self, game: Game, text: str, **kwargs: Any) -> Message | None:
        try:
            return await self.bot.send_message(
                game.chat_id,
                text,
                parse_mode=ParseMode.HTML,
                link_preview_options=NO_PREVIEW,
                **kwargs,
            )
        except TelegramBadRequest, TelegramRetryAfter, TelegramAPIError:
            log.exception("group send failed chat=%s", game.chat_id)
            return None

    async def safe_photo(self, chat_id: int, name: str, caption: str, **kwargs: Any) -> Message | None:
        photo = _photo(name)
        try:
            if photo and caption_fits(caption):
                return await self.bot.send_photo(
                    chat_id,
                    photo,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    **kwargs,
                )
            if photo:
                # Too long for a caption: the picture goes first, the text keeps its own message.
                await self.bot.send_photo(chat_id, photo, protect_content=kwargs.get("protect_content"))
            return await self.bot.send_message(
                chat_id,
                caption,
                parse_mode=ParseMode.HTML,
                link_preview_options=NO_PREVIEW,
                **kwargs,
            )
        except TelegramAPIError:
            log.exception("photo/send failed chat=%s name=%s", chat_id, name)
            return None

    async def _send_dm(self, user_id: int, text: str, **kwargs: Any) -> None:
        # Single messages use the overall budget only; per-chat limits are for mass sends (0008.82).
        async with self.send_limiter.global_slot():
            await self.bot.send_message(
                user_id,
                text,
                parse_mode=ParseMode.HTML,
                link_preview_options=NO_PREVIEW,
                **kwargs,
            )

    async def dm(self, user_id: int, text: str, **kwargs: Any) -> bool:
        if is_bot(user_id):
            return True
        try:
            await self._send_dm(user_id, text, **kwargs)
            return True
        except TelegramForbiddenError, TelegramBadRequest:
            return False
        except TelegramRetryAfter as exc:
            # Refused before Telegram accepted it: the full flood wait, then one more try (0008.81).
            await asyncio.sleep(exc.retry_after + 0.5)
        except TelegramNetworkError, TelegramServerError:
            # Kept from the original code (0008.97): a repeated DM is harmless in the game, a lost one breaks it.
            log.warning("dm failed user=%s, retrying once", user_id, exc_info=True)
            await asyncio.sleep(1)
        except TelegramAPIError:
            log.warning("dm failed user=%s", user_id, exc_info=True)
            return False
        try:
            await self._send_dm(user_id, text, **kwargs)
            return True
        except TelegramAPIError:
            return False

    async def dm_photo(self, user_id: int, name: str | None, text: str, **kwargs: Any) -> bool:
        """DM with a picture; any failure other than a closed DM falls back to the plain text DM."""
        if is_bot(user_id):
            return True
        photo = _photo(name) if name else None
        if not photo:
            return await self.dm(user_id, text, **kwargs)
        try:
            if caption_fits(text):
                await self.bot.send_photo(user_id, photo, caption=text, parse_mode=ParseMode.HTML, **kwargs)
                return True
            await self.bot.send_photo(user_id, photo, protect_content=kwargs.get("protect_content"))
        except TelegramForbiddenError:
            return False
        except TelegramAPIError:
            log.warning("dm photo failed user=%s name=%s", user_id, name, exc_info=True)
        return await self.dm(user_id, text, **kwargs)

    async def react(self, chat_id: int, message_id: int, emoji: str) -> None:
        try:
            await self.bot.set_message_reaction(
                chat_id,
                message_id,
                [ReactionTypeEmoji(emoji=emoji)],
            )
        except TelegramAPIError:
            return

    def _defer_edit(self, kind: str, game_id: str, edit: Callable[[str], Awaitable[None]]) -> bool:
        """Merge edits that arrive within edit_debounce into one; False means edit right now."""
        delay = self.settings.edit_debounce
        if delay <= 0:
            return False
        key = (kind, game_id)
        if key in self._pending_edits:
            return True

        async def later() -> None:
            await asyncio.sleep(delay)
            self._pending_edits.pop(key, None)
            try:
                await edit(game_id)
            except Exception:
                log.warning("deferred %s edit failed game=%s", kind, game_id, exc_info=True)

        self._pending_edits[key] = asyncio.create_task(later())
        return True

    async def _edit_vote_latest(self, game_id: str) -> None:
        async with self.game_lock(game_id):  # same lock as every other writer of this game
            game = await self.store.load(game_id)
            if game and game.phase == Phase.VOTING:
                await self._edit_vote(game)

    async def _edit_lobby_latest(self, game_id: str) -> None:
        # refresh_lobby may persist (new lobby message): without the lock it could write back a stale game
        async with self.game_lock(game_id):
            game = await self.store.load(game_id)
            if game and game.phase == Phase.LOBBY and game.lobby_message_id:
                await self.refresh_lobby(game, now=True)

    async def refresh_vote(self, game: Game) -> None:
        if not game.vote_message_id:
            return
        if self._defer_edit("vote", game.id, self._edit_vote_latest):
            return
        await self._edit_vote(game)

    async def _edit_vote(self, game: Game) -> None:
        if not game.vote_message_id:
            return
        try:
            await self.bot.edit_message_text(
                game_texts.vote_tally(game, await self.lang(game.chat_id)),
                chat_id=game.chat_id,
                message_id=game.vote_message_id,
                parse_mode=ParseMode.HTML,
                reply_markup=vote_kb(game, await self.lang(game.chat_id)),
                link_preview_options=NO_PREVIEW,
            )
        except TelegramBadRequest:
            pass

    async def refresh_lobby(self, game: Game, now: bool = False) -> None:
        if game.lobby_message_id and not now and self._defer_edit("lobby", game.id, self._edit_lobby_latest):
            return
        lang = await self.lang(game.chat_id)
        text = game_texts.lobby_text(game, self.settings.bot_username, lang)
        kb = lobby_kb(game, self.settings.bot_username, lang)
        if game.lobby_message_id:
            try:
                await self.bot.edit_message_text(
                    text,
                    chat_id=game.chat_id,
                    message_id=game.lobby_message_id,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                    link_preview_options=NO_PREVIEW,
                )
                return
            except TelegramBadRequest as e:
                if "not modified" in str(e).lower():  # same text: the lobby is already current
                    return
        msg = await self.safe_group(game, text, reply_markup=kb)
        if msg:
            game.lobby_message_id = msg.message_id
            try:
                await self.bot.pin_chat_message(game.chat_id, msg.message_id, disable_notification=True)
            except TelegramBadRequest:
                pass
        await self.persist(game)

    async def apply_loadout(self, game: Game) -> None:
        for p in game.players:
            skip = {"gun"} if p.role and Role(p.role) in NIGHT_ROLES else set()
            flags = await self.store.take_loadout(p.user_id, skip)
            p.shop_shield = flags.get("shield", False)
            p.shop_vote_shield = flags.get("vote_shield", False)
            p.shop_mask = flags.get("mask", False)
            p.shop_fake_id = flags.get("fake_id", False)
            p.shop_gun = flags.get("gun", False)
            p.shop_killer_shield = flags.get("killer_shield", False)

    async def apply_role_tickets(self, game: Game) -> list[tuple[int, str, str]]:
        # DECISION-02 first-wins; DECISION-03 peek only — consume after all DMs.
        claimed: set[str] = set()
        pending: list[tuple[int, str, str]] = []
        for p in game.players:
            want = ((await self.store.get_account(p.user_id)).get("next_role") or "").strip()
            if not want:
                continue
            if p.role == want:
                claimed.add(want)
                pending.append((p.user_id, p.first_name, "claim"))
                continue
            if want in claimed:
                pending.append((p.user_id, p.first_name, "refund"))
                continue
            other = next((x for x in game.players if x.role == want and x.user_id != p.user_id), None)
            if not other:
                pending.append((p.user_id, p.first_name, "refund"))
                continue
            p.role, other.role = other.role, p.role
            p.faction = ROLE_FACTION[Role(cast(str, p.role))].value
            other.faction = ROLE_FACTION[Role(cast(str, other.role))].value
            claimed.add(want)
            pending.append((p.user_id, p.first_name, "claim"))
        return pending

    async def commit_role_tickets(self, pending: list[tuple[int, str, str]]) -> None:
        for user_id, first_name, action in pending:
            taken = await self.store.take_next_role(user_id)
            if action == "refund" and taken:
                await self.store.credit_wallet(user_id, first_name, coins=ROLE_TICKET_COST)

    async def open_lobby(self, chat_id: int, user_id: int, first_name: str, username: str | None) -> Game:
        """New table with the caller seated as host; the caller holds the chat lock."""
        game = new_game(chat_id, user_id, **(await self.game_cfg(chat_id)))
        join(game, user_id, first_name, username)
        player = game.by_user(user_id)
        if player:
            player.badge = await self.store.shown_badge(user_id)
        game.deadline = time.time() + self.settings.lobby_seconds
        await self.persist(game)
        await self.refresh_lobby(game)
        self.schedule(game.id, self.settings.lobby_seconds, functools.partial(self._timed_lobby_expire, game.id))
        return game

    async def invite_last_words(self, game: Game, seats: list[int]) -> None:
        for seat in seats:
            player = game.by_seat(seat)
            if not player:
                continue
            self.pending_words[player.user_id] = (game.chat_id, player.html_label(), time.time() + WORDS_SECONDS)
            lang = await self.lang(player.user_id)
            text = t(lang, "words.prompt", sec=WORDS_SECONDS) + "\n\n💀 " + t(lang, "dead.joined")
            await self.dm(player.user_id, text)

    async def send_role_dms(self, game: Game) -> bool:
        """Role card to every player; False when at least one DM is closed."""
        for p in game.players:
            effect = FX["fire"] if p.faction == "mafia" else FX["heart"]
            skin = "" if is_bot(p.user_id) else (await self.store.skins_of(p.user_id))[0]
            ok = await self.dm_photo(
                p.user_id,
                role_card(p.role or "", skin),
                game_texts.role_dm(game, p.user_id, await self.lang(p.user_id)),
                protect_content=True,
                message_effect_id=effect,
            )
            if not ok:
                p.dm_ok = False
        return all(p.dm_ok for p in game.players)

    async def unpin_lobby(self, game: Game) -> None:
        if not game.lobby_message_id:
            return
        try:
            await self.bot.unpin_chat_message(game.chat_id, message_id=game.lobby_message_id)
        except TelegramAPIError:
            pass

    async def start_game(self, game: Game) -> None:
        start(game)
        pending = await self.apply_role_tickets(game)
        await self.persist(game)
        await self.unpin_lobby(game)
        group_lang = await self.lang(game.chat_id)
        banner = await self.safe_photo(game.chat_id, media("roles_dealt"), game_texts.roles_public(game, group_lang))
        if banner:
            await self.react(game.chat_id, banner.message_id, "🔒")
        if not await self.send_role_dms(game):
            await self.safe_group(game, texts.start_reason("dm_pending", group_lang))
            cancel(game)
            await self.persist(game)
            return
        await self.commit_role_tickets(pending)
        await self.apply_loadout(game)
        await self.persist(game)
        if self.settings.first_phase == "night_kill":
            await self.enter_night(game)
        else:
            await self.enter_day(game, from_night=False)

    async def enter_night(self, game: Game) -> None:
        if end_if_stalemate(game):
            await self.finish(game)
            return
        begin_night(game, time.time(), self.timer(game, "night"))
        bot_night_moves(game, random.Random())
        await self.persist(game)
        self.schedule(game.id, self.timer(game, "night"), lambda: self._timed_resolve_night(game.id))
        await apply_phase_mutes(self.bot, game, night=True, enabled=self.mute_on(game))
        group_lang = await self.lang(game.chat_id)
        await self.safe_photo(
            game.chat_id,
            media("night"),
            game_texts.night_group(game, group_lang),
            reply_markup=my_role_kb(game, group_lang),
        )
        for p in game.alive_players():
            kb = night_kb(game, p.user_id)
            has_action = bool(kb.inline_keyboard)
            await self.dm(
                p.user_id,
                game_texts.night_prompt(game, p.user_id, has_action, await self.lang(p.user_id)),
                reply_markup=kb if has_action else None,
            )

    async def enter_day(self, game: Game, from_night: bool) -> None:
        game.phase = Phase.DAY
        if game.round == 0:
            game.round = 1
        game.deadline = time.time() + self.timer(game, "day")
        game.version += 1
        await self.persist(game)
        self.schedule(game.id, self.timer(game, "day"), lambda: self._timed_begin_vote(game.id))
        await apply_phase_mutes(self.bot, game, night=False, enabled=self.mute_on(game))
        day_lang = await self.lang(game.chat_id)
        caption = (
            game_texts.day_group(game, game.reveal_on_death, day_lang)
            if from_night
            else game_texts.day_group(game, False, day_lang)
        )
        banner_name = media("dawn_death") if game.last_death_seat else media("dawn")
        await self.safe_photo(game.chat_id, banner_name, caption, reply_markup=my_role_kb(game, day_lang))

    async def enter_vote(self, game: Game) -> None:
        begin_voting(game, time.time(), self.timer(game, "vote"))
        bot_votes(game, random.Random())
        await self.persist(game)
        self.schedule(game.id, self.timer(game, "vote"), lambda: self._timed_resolve_vote(game.id))
        await apply_phase_mutes(self.bot, game, night=False, enabled=self.mute_on(game))
        vote_lang = await self.lang(game.chat_id)
        msg = await self.safe_group(game, game_texts.vote_tally(game, vote_lang), reply_markup=vote_kb(game, vote_lang))
        if msg:
            game.vote_message_id = msg.message_id
            await self.persist(game)

    async def record_stats(self, game: Game) -> None:

        notes: dict[int, str] = {}
        quest_notes: dict[int, list[str]] = {}
        card_jobs: list[tuple[Any, bool, dict[str, int]]] = []
        retry = self.store.retry
        afk_seats = {ev.get("seat") for ev in game.chronicle if ev.get("cause") == "afk"}
        people = humans(game)
        tier = reward_tier(len(people), len(game.players))
        rows = [(p.user_id, p.first_name, player_won(game, p), p.alive, p.seat in afk_seats) for p in people]
        all_totals = await retry(
            lambda: self.store.record_game(
                game.id,
                game.chat_id,
                rows,
                time.strftime("%Y-%m"),
                week_key(),
                (FAIR_AFK_PENALTY, FAIR_GAME_BONUS),
                tier,
            )
        )
        for p in people:
            won = player_won(game, p)
            totals = all_totals[p.user_id]
            card_jobs.append((p, won, totals))
            if tier != "full":  # with bots at the table: no quests, achievements or referral payouts (no farming)
                notes[p.user_id] = t(await self.lang(p.user_id), "bot.reward_note", humans=len(people))
                continue
            outcome = Outcome(
                role=p.role or "", faction=p.faction or "", winner=game.winner or "", won=won, alive=p.alive, **totals
            )
            day = time.strftime("%Y-%m-%d")
            uid, name, incs = p.user_id, p.first_name, quest_increments(day, outcome)
            done_quests = await retry(functools.partial(self.store.quest_advance, day, uid, incs))
            if done_quests:
                n = len(done_quests)
                await retry(functools.partial(self.store.credit_wallet, uid, name, coins=QUEST_COINS * n))
                await retry(functools.partial(self.store.add_xp, uid, QUEST_XP * n))
                state = await self.store.quest_state(day, uid)
                if all(state.get(k, (0, False))[1] for k in todays_quests(day)):
                    await retry(functools.partial(self.store.credit_wallet, uid, name, gems=1))
                quest_notes[uid] = done_quests
            # First full game pays the referral; take_referral pays once, so bot-table games played earlier don't lose it.
            await retry(functools.partial(self.reward_referral, uid, name))
            keys = earned(outcome)
            fresh = await retry(functools.partial(self.store.award, uid, keys))
            before, after = level_of(totals["xp"] - xp_for(won, p.alive)), level_of(totals["xp"])
            if fresh or after > before or uid in quest_notes:
                lang = await self.lang(uid)
                lines = [
                    texts.progress_dm(fresh, after if after > before else None, lang),
                    *texts.quest_lines(quest_notes.get(uid, []), lang),
                ]
                notes[uid] = "\n".join(line for line in lines if line)
        await self.reward_founder(game)
        for p, won, totals in card_jobs:
            # progress news rides on the card's caption: one message per player instead of two
            if not await self.send_card(game, p, won, totals, extra=notes.get(p.user_id, "")) and notes.get(p.user_id):
                await self.dm(p.user_id, notes[p.user_id])

    async def send_card(self, game: Game, player: Any, won: bool, totals: dict[str, int], extra: str = "") -> bool:
        """Shareable result card in the player's DM; its file id is kept for inline sharing."""

        lang = await self.lang(player.user_id)
        result = t(lang, "card.draw" if game.winner == "draw" else "card.win" if won else "card.loss")
        winner = t(lang, f"go.short.{game_texts.outcome_key(game)}") if game.winner else ""
        line = f"{result} — {winner}".rstrip(" —.")
        footer = t(lang, "card.footer", level=level_of(totals["xp"]), games=totals["games"])
        premium = await self.store.chat_premium(game.chat_id)
        if premium and premium[1]:
            footer = f"{premium[1]} · {footer}"
        caption = escape(line) + (f"\n\n{extra}" if extra else "")
        if len(caption) > 1024:  # Telegram's caption limit; the news then goes as its own DM
            caption, extra = escape(line), ""
        try:
            skin = (await self.store.skins_of(player.user_id))[0]
            async with self.card_slots:
                data = await asyncio.to_thread(
                    cards.result_card,
                    player.first_name,
                    player.role or "citizen",
                    role_title(lang, player.role or "citizen"),
                    won,
                    line,
                    f"{footer} · @{self.settings.bot_username}",
                    skin,
                )
            msg = await self.bot.send_photo(
                player.user_id,
                BufferedInputFile(data, "tezmafia.jpg"),
                caption=caption,
                reply_markup=share_kb(lang),
            )
        except TelegramAPIError, OSError:
            log.info("result card not sent user=%s", player.user_id, exc_info=True)
            return False
        photos = getattr(msg, "photo", None)
        if photos:
            await self.store.save_card(player.user_id, photos[-1].file_id, line)
        return bool(extra)

    async def tournament_loop(self) -> None:
        """Every Monday 10:00 local time: pay last week's top three."""
        while True:
            now = time.localtime()
            days = (7 - now.tm_wday) % 7
            target = time.mktime((now.tm_year, now.tm_mon, now.tm_mday + days, 10, 0, 0, 0, 0, -1))
            if target <= time.time():
                target += 7 * 86400
            await asyncio.sleep(target - time.time())
            try:
                await self.award_tournament()
            except Exception:
                log.exception("tournament awards failed")
            try:
                from tezmafia.modules.social.domain.social import week_key as wk

                await self.weekly_digest(wk(time.time() - 3 * 86400))
            except Exception:
                log.exception("weekly digest failed")

    async def award_tournament(self, week: str | None = None) -> list[int]:
        from tezmafia.modules.social.domain.social import week_key as wk

        week = week or wk(time.time() - 3 * 86400)  # Monday 10:00 minus 3 days lands in last week
        if not await self.store.claim_tournament(week):
            return []
        winners = await self.store.week_top(week, limit=len(TOUR_GEMS))
        emoji = SPECIAL_BADGES["trophy"][0]
        for place, ((uid, name, _pts), gems) in enumerate(zip(winners, TOUR_GEMS, strict=False), start=1):
            await self.store.credit_wallet(uid, name, gems=gems)
            await self.store.grant_badge(uid, "trophy", emoji)
            await self.dm(uid, "🏆 " + t(await self.lang(uid), "tour.won", place=place, gems=gems))
        if winners:
            await self.alerts.send(f"tour:{week}", f"🏆 Turnir {week}: " + ", ".join(n for _, n, _ in winners))
        return [uid for uid, _, _ in winners]

    async def reward_founder(self, game: Game) -> None:
        """The admin who added the bot is paid once when the group plays its first full game."""

        if not game.winner or len(humans(game)) < FOUNDER_MIN_PLAYERS:
            return
        uid = await self.store.claim_founder_reward(game.chat_id, FOUNDER_MAX_GROUPS)
        if uid is None:
            return
        await self.store.credit_wallet(uid, "", coins=FOUNDER_COINS, gems=FOUNDER_GEMS)
        await self.store.grant_badge(uid, "founder", SPECIAL_BADGES["founder"][0])
        await self.dm(uid, t(await self.lang(uid), "founder.reward", coins=FOUNDER_COINS, gems=FOUNDER_GEMS))

    async def weekly_digest(self, week: str, post: bool = True) -> str:
        """Monday digest: channel post (when configured) and the owner's funnel report."""

        season = time.strftime("%Y-%m")
        start = time.time() - 7 * 86400
        f = await self.store.funnel(start)
        winners = await self.store.week_top(week, limit=len(TOUR_GEMS))
        clans = await self.store.clan_top(season, limit=5)
        text = texts.weekly_digest(week, f["finished"], await self.store.week_players(week), winners, clans, "uz")
        if post and self.settings.news_channel:
            try:
                await self.bot.send_photo(
                    self.settings.news_channel,
                    FSInputFile(ASSETS / media("menu_top")),
                    caption=text,
                    reply_markup=link_kb(t("uz", "btn.add_group"), add_group_url(self.settings.bot_username)),
                )
            except TelegramAPIError:
                log.warning("weekly channel post failed", exc_info=True)
        sources = await self.store.source_funnel(start)
        report = "\n".join(
            [
                f"<b>{t('uz', 'funnel.title')}</b>",
                *texts.funnel_lines(f, "uz"),
                f"<b>{t('uz', 'funnel.sources')}</b>",
                *texts.source_lines(sources, "uz"),
            ]
        )
        if post and self.settings.owner_id:
            await self.dm(self.settings.owner_id, report)
        return text + "\n\n" + report

    async def reward_referral(self, user_id: int, name: str) -> None:
        """A referred player's first finished game pays both sides once."""

        referrer = await self.store.take_referral(user_id)
        if not referrer:
            return
        await self.store.credit_wallet(user_id, name, coins=REF_NEW_COINS)
        await self.store.credit_wallet(referrer, "", coins=REF_INVITER_COINS)
        claimed = await self.store.retry(lambda: self.store.claim_ref_tiers(referrer))
        lang = await self.lang(referrer)
        lines = [t(lang, "invite.reward", name=escape(name), coins=REF_INVITER_COINS)]
        if claimed:
            qualified = await self.store.qualified_count(referrer)
            lines += [
                t(lang, "invite.tier", n=tier.invites, count=qualified, rewards=social_texts.tier_rewards(tier, lang))
                for tier in claimed
            ]
        await self.dm(referrer, "\n".join(lines))

    async def award_recruiters(self, month: str | None = None) -> list[int]:
        """Pay the top three recruiters of a finished month once (default: last month)."""

        if month is None:
            now = time.localtime()
            month = f"{now.tm_year - (now.tm_mon == 1)}-{(now.tm_mon - 2) % 12 + 1:02d}"
        if not await self.store.claim_recruiter_month(month):
            return []
        top = await self.store.recruiter_top(month, limit=len(RECRUITER_MONTH_GEMS))
        winners = [row for row in top if row[2] >= RECRUITER_MONTH_MIN]
        emoji = SPECIAL_BADGES["recruiter_month"][0]
        for place, ((uid, name, _n, _titled), gems) in enumerate(
            zip(winners, RECRUITER_MONTH_GEMS, strict=False), start=1
        ):
            await self.store.credit_wallet(uid, name, gems=gems)
            lang = await self.lang(uid)
            if place == 1:
                await self.store.grant_badge(uid, "recruiter_month", emoji)
                await self.dm(uid, t(lang, "recruiter.month_first", month=month, gems=gems))
            else:
                await self.dm(uid, t(lang, "recruiter.month_won", month=month, place=place, gems=gems))
        if winners:
            await self.alerts.send(
                f"recruit:{month}", f"🏅 Recruiters {month}: " + ", ".join(n for _, n, _, _ in winners)
            )
        return [uid for uid, _, _, _ in winners]

    async def recruiter_loop(self) -> None:
        """Hourly check; the claim row makes last month's prizes go out once, even if the bot was down on the 1st."""
        while True:
            try:
                await self.award_recruiters()
            except Exception:
                log.exception("recruiter awards failed")
            await asyncio.sleep(3600)

    async def scheduler_loop(self, interval: float = 30.0) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.scheduler_pass()
            except Exception:
                log.exception("scheduler pass failed")

    async def scheduler_pass(self, now: float | None = None, lead: float = 900.0) -> None:
        """Remind subscribers ~15 minutes ahead, then open the lobby on time."""
        now = now or time.time()
        for sch in await self.store.open_schedules():
            lang = await self.lang(sch.chat_id)
            when = (
                f'<tg-time unix="{int(sch.at)}" format="t">{time.strftime("%H:%M", time.localtime(sch.at))}</tg-time>'
            )
            if sch.state == "pending" and now >= sch.at - lead:
                await self.store.set_schedule_state(sch.id, "notified")
                for uid in await self.store.schedule_subscribers(sch.id):
                    await self.dm(uid, t(await self.lang(uid), "sched.soon", when=when))
                try:
                    async with self.send_limiter.slot(sch.chat_id):
                        await self.bot.send_message(sch.chat_id, "⏰ " + t(lang, "sched.soon", when=when))
                except TelegramAPIError:
                    log.info("schedule notice failed chat=%s", sch.chat_id, exc_info=True)
            if now >= sch.at:
                await self.store.set_schedule_state(sch.id, "started")
                async with self.locks(sch.chat_id):
                    if not await self.store.active_in_chat(sch.chat_id):
                        await self.open_lobby(sch.chat_id, sch.created_by, sch.creator_name or "Host", None)

    async def streak_reminder_loop(self, hour: int = 19) -> None:
        while True:
            now = time.localtime()
            target = time.mktime((*now[:3], hour, 0, 0, 0, 0, -1))
            if target <= time.time():
                target += 86400
            await asyncio.sleep(target - time.time())
            try:
                yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
                for uid, streak in await self.store.streaks_at_risk(yesterday):
                    await self.dm(uid, t(await self.lang(uid), "daily.remind", streak=streak))
            except Exception:
                log.exception("streak reminders failed")

    async def finish(self, game: Game) -> None:
        self.cancel_timer(game.id)
        await self.persist(game)
        try:
            await self.record_stats(game)
        except Exception:
            log.warning("stats failed", exc_info=True)
        over = game_texts.game_over(game, await self.lang(game.chat_id))
        name = win_media(game.winner)
        short = game_texts.game_over_short(game, await self.lang(game.chat_id))
        try:
            photo_msg = await asyncio.wait_for(
                self.safe_photo(
                    game.chat_id, name, short, reply_markup=rematch_kb(game, await self.lang(game.chat_id))
                ),
                timeout=20,
            )
            if photo_msg is None:
                log.warning("game-over photo missing game=%s file=%s", game.id, name)
        except Exception:
            log.exception("game-over photo failed game=%s", game.id)
        await self.send_summary(game, over)
        try:
            await asyncio.wait_for(unmute_all(self.bot, game), timeout=8)
        except Exception:
            log.warning("unmute after finish failed", exc_info=True)

    async def send_summary(self, game: Game, fallback: str) -> None:
        """Final roles as a rich-message table; the classic text if the client API rejects it."""
        try:
            await self.bot.send_rich_message(
                game.chat_id, InputRichMessage(html=game_texts.game_over_rich(game, await self.lang(game.chat_id)))
            )
        except TelegramAPIError, AttributeError:
            log.info("rich summary unavailable, sending text game=%s", game.id, exc_info=True)
            await self.safe_group(game, fallback)

    async def _timed_resolve_night(self, game_id: str) -> None:
        async with self.game_lock(game_id):
            game = await self.store.load(game_id)
            if not game or game.phase != Phase.NIGHT:
                return
            result = resolve_night(game)
            await self.persist(game)
            await self.invite_last_words(game, list(game.night_deaths))
            det = result.get("detective_result")
            if det:
                checked = game.by_seat(det["seat"])
                label = checked.html_label() if checked else f"#{det['seat']}"
                await self.dm(
                    det["detective_id"],
                    texts.detective_result(label, det["is_mafia"], await self.lang(det["detective_id"])),
                    message_effect_id=FX["thumbsup"],
                )
            jour = result.get("journalist_result")
            if jour:
                watched = game.by_seat(jour["seat"])
                label = watched.html_label() if watched else f"#{jour['seat']}"
                names = []
                for seat in jour.get("visitors") or []:
                    v = game.by_seat(seat)
                    names.append(v.html_label() if v else f"#{seat}")
                await self.dm(
                    jour["journalist_id"],
                    texts.journalist_result(
                        label, names, bool(jour.get("helper")), await self.lang(jour["journalist_id"])
                    ),
                    message_effect_id=FX["thumbsup"],
                )
            if result["winner"]:
                await self.finish(game)
                return
            await self.enter_day(game, from_night=True)

    async def _timed_begin_vote(self, game_id: str) -> None:
        async with self.game_lock(game_id):
            game = await self.store.load(game_id)
            if not game or game.phase != Phase.DAY:
                return
            await self.enter_vote(game)

    async def enter_lynch(self, game: Game, seat: int) -> None:
        begin_lynch(game, seat, time.time(), self.timer(game, "lynch"))
        bot_lynch_votes(game, random.Random())
        await self.persist(game)
        self.schedule(game.id, self.timer(game, "lynch"), lambda: self._timed_resolve_lynch(game.id))
        await apply_phase_mutes(self.bot, game, night=False, enabled=self.mute_on(game))
        lynch_lang = await self.lang(game.chat_id)
        await self.safe_photo(
            game.chat_id,
            media("verdict_confirm"),
            game_texts.lynch_text(game, lynch_lang),
            reply_markup=lynch_kb(game, lynch_lang),
        )

    async def _timed_resolve_vote(self, game_id: str) -> None:
        async with self.game_lock(game_id):
            game = await self.store.load(game_id)
            if not game or game.phase != Phase.VOTING:
                return
            seat, tie, _tally = peek_votes(game)
            if seat and not tie:
                await self.enter_lynch(game, seat)
                return
            result = resolve_votes(game)
            await self.persist(game)
            await self.safe_photo(
                game.chat_id,
                media("trial"),
                game_texts.elim_group(game, result["tie"], game.reveal_on_death, await self.lang(game.chat_id)),
            )
            if result["winner"]:
                await self.finish(game)
                return
            await self.enter_night(game)

    async def _timed_resolve_lynch(self, game_id: str) -> None:
        async with self.game_lock(game_id):
            game = await self.store.load(game_id)
            if not game or game.phase != Phase.LYNCH:
                return
            result = resolve_lynch(game)
            await self.persist(game)
            if result["confirmed"] and game.last_death_seat:
                await self.invite_last_words(game, [game.last_death_seat])
            verdict = game_texts.elim_group(
                game, not result["confirmed"], game.reveal_on_death, await self.lang(game.chat_id)
            )
            if result["confirmed"]:
                await self.safe_photo(game.chat_id, media("verdict_sealed"), verdict)
            else:
                await self.safe_group(game, verdict)
            if result["winner"]:
                await self.finish(game)
                return
            await self.enter_night(game)

    async def _timed_lobby_expire(self, game_id: str) -> None:
        async with self.game_lock(game_id):
            game = await self.store.load(game_id)
            if not game or game.phase != Phase.LOBBY:
                return
            cancel(game)
            await self.persist(game)
            await self.unpin_lobby(game)
            await self.safe_group(game, texts.cancelled(await self.lang(game.chat_id)))

    async def skip_phase(self, game: Game) -> bool:
        if game.phase == Phase.LOBBY:
            async with self.game_lock(game.id):
                fresh = await self.store.load(game.id)
                if not fresh or fresh.phase != Phase.LOBBY or not can_start(fresh)[0]:
                    return False
                await self.start_game(fresh)
                return True
        if game.phase == Phase.NIGHT:
            await self._timed_resolve_night(game.id)
            return True
        if game.phase == Phase.DAY:
            await self._timed_begin_vote(game.id)
            return True
        if game.phase == Phase.VOTING:
            await self._timed_resolve_vote(game.id)
            return True
        if game.phase == Phase.LYNCH:
            await self._timed_resolve_lynch(game.id)
            return True
        return False

    def phase_timer(self, phase: str) -> Callable[[str], Awaitable[None]] | None:
        """The handler that ends a timed phase, or None for phases without a deadline."""
        handlers: dict[str, Callable[[str], Awaitable[None]]] = {
            Phase.NIGHT: self._timed_resolve_night,
            Phase.DAY: self._timed_begin_vote,
            Phase.VOTING: self._timed_resolve_vote,
            Phase.LYNCH: self._timed_resolve_lynch,
            Phase.LOBBY: self._timed_lobby_expire,
        }
        return handlers.get(phase)

    async def recover(self) -> None:
        now = time.time()
        for game in await self.store.unfinished():
            self._chat_of[game.id] = game.chat_id
            remain = (game.deadline or now) - now
            factory = self.phase_timer(game.phase)
            if factory:
                if remain <= 0:
                    remain = RECOVER_GRACE
                    game.deadline = now + remain
                    await self.persist(game)
                    log.info("recover grace game=%s phase=%s +%.0fs", game.id, game.phase, remain)
                self.schedule(game.id, remain, functools.partial(factory, game.id))
            elif game.phase == Phase.ROLE_ASSIGNMENT:
                # Crashed between dealing roles and the first night: DMs may be missing, so resend them.
                # Role tickets of that start are not charged (their claims were only in memory).
                async with self.game_lock(game.id):
                    fresh = await self.store.load(game.id)
                    if fresh and fresh.phase == Phase.ROLE_ASSIGNMENT:
                        if not await self.send_role_dms(fresh):
                            cancel(fresh)
                            await self.persist(fresh)
                            await self.safe_group(
                                fresh, texts.start_reason("dm_pending", await self.lang(fresh.chat_id))
                            )
                        else:
                            await self.apply_loadout(fresh)
                            await self.enter_night(fresh)
            log.info("recovered game=%s phase=%s", game.id, game.phase)

    async def daily_report(self) -> str:
        r = await self.store.report_since(time.time() - 86400)
        pruned = await self.store.prune_finished(self.settings.retention_days)
        await self.store.optimize()
        await self.store.prune_activity()
        yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        month = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
        dau = await self.store.active_users(yesterday)
        mau = await self.store.active_users(month)
        mau_dm = await self.store.active_users(month, "dm")
        paid, stars = await self.store.stars_since(time.time() - 86400)
        return (
            "📊 TezMafia, oxirgi 24 soat\n"
            f"O'yinlar: {r['games']} (bekor: {r['cancelled']}), guruhlar: {r['chats']}\n"
            f"O'yinchilar: {r['players']}, yangi: {r['new_users']}, jami: {r['users']}\n"
            f"Faol: kun {dau} · 30 kun {mau} (DM orqali {mau_dm})\n"
            f"Stars: {stars}⭐ ({paid} ta to'lov)\n"
            f"Hozir ochiq stollar: {r['live']}\n"
            f"Tozalangan eski o'yinlar: {pruned}"
        )

    async def daily_report_loop(self) -> None:
        while True:
            now = time.localtime()
            target = time.mktime((*now[:3], self.settings.report_hour, 0, 0, 0, 0, -1))
            if target <= time.time():
                target += 86400
            await asyncio.sleep(target - time.time())
            try:
                await self.alerts.send(f"report:{time.strftime('%Y-%m-%d')}", await self.daily_report())
            except Exception:
                log.exception("daily report failed")

    async def watchdog_pass(self, slack: float = 45.0) -> list[str]:
        """Re-arm games whose deadline passed with no live timer (lost task, crash mid-phase)."""
        now = time.time()
        rearmed: list[str] = []
        for game in await self.store.unfinished():
            task = self.timers.get(game.id)
            factory = self.phase_timer(game.phase)
            if not factory or (task and not task.done()):
                continue
            if (game.deadline or now) + slack > now:
                continue
            self._chat_of[game.id] = game.chat_id
            log.warning("watchdog re-armed game=%s phase=%s", game.id, game.phase)
            self.schedule(game.id, 1.0, functools.partial(factory, game.id))
            rearmed.append(game.id)
            await self.alerts.send(
                f"stuck:{game.id}", f"⚠️ Qotib qolgan o'yin qayta ishga tushirildi: {game.id} ({game.phase})"
            )
        return rearmed

    async def watchdog(self, interval: float = 60.0) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.watchdog_pass()
            except Exception:
                log.exception("watchdog pass failed")


app: App


def _build_label() -> str:
    """Short git commit of the running code, for the owner's startup alert."""
    head = Path(__file__).resolve().parents[2] / ".git" / "HEAD"
    try:
        ref = head.read_text(encoding="utf-8").strip()
        if ref.startswith("ref: "):
            ref = (head.parent / ref[5:]).read_text(encoding="utf-8").strip()
        return ref[:7]
    except OSError:
        return "unknown"


async def _wear_badge(app: App, game: Game, user_id: int) -> None:
    player = game.by_user(user_id)
    if player:
        player.badge = await app.store.shown_badge(user_id)


async def _in_chat(app: App, chat_id: int, user_id: int) -> bool:
    """Whether the user is currently a member of the group; unknown counts as yes."""
    try:
        member = await chat_member(app.bot, chat_id, user_id)
    except TelegramAPIError:
        return True
    return member.status not in {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED}


@router.message(Command("mafia", "newgame", "game"))
async def cmd_mafia(message: Message) -> None:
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
async def cmd_join(message: Message) -> None:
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
async def cmd_cancel(message: Message) -> None:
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
async def cmd_status(message: Message) -> None:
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
async def cmd_leave(message: Message) -> None:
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
async def cmd_extend(message: Message) -> None:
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
async def cmd_next(message: Message) -> None:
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
async def cb_rematch(query: CallbackQuery) -> None:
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


async def _seat_bots(app: App, game: Game, user_id: int, count: int, lang: str) -> str | None:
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
async def cmd_addbot(message: Message, command: CommandObject) -> None:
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
async def cb_addbot(query: CallbackQuery) -> None:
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
async def cmd_startgame(message: Message) -> None:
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
async def cmd_action(message: Message, command: CommandObject) -> None:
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
async def cmd_vote(message: Message, command: CommandObject) -> None:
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
async def cmd_start(message: Message, command: CommandObject) -> None:
    if not message.from_user:
        return
    payload = (command.args or "").strip()
    if message.chat.type != ChatType.PRIVATE:
        await cmd_mafia(message)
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
async def cb_start(query: CallbackQuery) -> None:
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
async def cb_leave(query: CallbackQuery) -> None:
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
async def cb_night(query: CallbackQuery) -> None:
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
async def cb_vote(query: CallbackQuery) -> None:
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
async def cb_vote_clear(query: CallbackQuery) -> None:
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
async def cb_my_role(query: CallbackQuery) -> None:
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
async def on_my_member(update: ChatMemberUpdated) -> None:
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
async def cb_lynch(query: CallbackQuery) -> None:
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
async def on_error(event: ErrorEvent) -> bool:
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
    await app.alerts.send(f"handler:{type(exc).__name__}", f"⚠️ Handler xatosi: {exc!r}")
    return True


@catchall.message(F.chat.type == ChatType.PRIVATE, F.text, ~F.text.startswith("/"))
async def on_last_words(message: Message) -> None:
    """The first plain message an eliminated player sends within the window goes to the group."""
    if not message.from_user or not message.text:
        return
    pending = app.pending_words.pop(message.from_user.id, None)
    if not pending or time.time() > pending[2]:
        await _relay_dead(app, message)
        return
    chat_id, label, expires = pending
    group_lang = await _lang(app, chat_id)
    text = escape(message.text.strip()[:300])
    try:
        await app.bot.send_message(chat_id, "📜 " + t(group_lang, "words.post", name=label, text=text))
    except TelegramAPIError:
        log.info("last words not delivered chat=%s", chat_id, exc_info=True)
        return
    await message.answer(t(await _lang(app, message.from_user.id), "words.sent"))


async def _relay_dead(app: App, message: Message) -> None:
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
async def night_delete(message: Message) -> None:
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


def _bot_command_lists(lang: str) -> tuple[list[BotCommand], list[BotCommand], list[BotCommand]]:
    default = [
        BotCommand(command="mafia", description=cmd(lang, "mafia")),
        BotCommand(command="join", description=cmd(lang, "join")),
        BotCommand(command="leave", description=cmd(lang, "leave")),
        BotCommand(command="extend", description=cmd(lang, "extend")),
        BotCommand(command="next", description=cmd(lang, "next")),
        BotCommand(command="status", description=cmd(lang, "status")),
        BotCommand(command="roles", description=cmd(lang, "roles")),
        BotCommand(command="profile", description=cmd(lang, "profile")),
        BotCommand(command="shop", description=cmd(lang, "shop")),
        BotCommand(command="buy", description=cmd(lang, "buy")),
        BotCommand(command="top", description=cmd(lang, "top")),
        BotCommand(command="settings", description=cmd(lang, "settings")),
        BotCommand(command="stop", description=cmd(lang, "stop")),
        BotCommand(command="help", description=cmd(lang, "help")),
        BotCommand(command="privacy", description=cmd(lang, "privacy")),
    ]
    group = [
        BotCommand(command="game", description=cmd(lang, "game")),
        BotCommand(command="join", description=cmd(lang, "join")),
        BotCommand(command="leave", description=cmd(lang, "leave")),
        BotCommand(command="extend", description=cmd(lang, "extend")),
        BotCommand(command="next", description=cmd(lang, "next")),
        BotCommand(command="status", description=cmd(lang, "status")),
        BotCommand(command="stop", description=cmd(lang, "stop")),
        BotCommand(command="config", description=cmd(lang, "config")),
        BotCommand(command="history", description=cmd(lang, "history")),
        BotCommand(command="schedule", description=cmd(lang, "schedule")),
        BotCommand(command="addbot", description=cmd(lang, "addbot")),
        BotCommand(command="premium", description=cmd(lang, "premium")),
        BotCommand(command="groupstats", description=cmd(lang, "groupstats")),
        BotCommand(command="kick", description=cmd(lang, "kick")),
        BotCommand(command="ban", description=cmd(lang, "ban")),
        BotCommand(command="unban", description=cmd(lang, "unban")),
        BotCommand(command="help", description=cmd(lang, "help")),
    ]
    private = [
        BotCommand(command="start", description=cmd(lang, "start")),
        BotCommand(command="help", description=cmd(lang, "help")),
        BotCommand(command="profile", description=cmd(lang, "profile")),
        BotCommand(command="skins", description=cmd(lang, "skins")),
        BotCommand(command="pass", description=cmd(lang, "pass")),
        BotCommand(command="shop", description=cmd(lang, "shop")),
        BotCommand(command="buy", description=cmd(lang, "buy")),
        BotCommand(command="roles", description=cmd(lang, "roles")),
        BotCommand(command="status", description=cmd(lang, "status_dm")),
        BotCommand(command="app", description=cmd(lang, "app")),
        BotCommand(command="daily", description=cmd(lang, "daily")),
        BotCommand(command="quests", description=cmd(lang, "quests")),
        BotCommand(command="invite", description=cmd(lang, "invite")),
        BotCommand(command="clan", description=cmd(lang, "clan")),
        BotCommand(command="tournament", description=cmd(lang, "tournament")),
        BotCommand(command="paysupport", description=cmd(lang, "paysupport")),
        BotCommand(command="terms", description=cmd(lang, "terms")),
        BotCommand(command="privacy", description=cmd(lang, "privacy")),
        BotCommand(command="deletemydata", description=cmd(lang, "deletemydata")),
    ]
    return default, group, private


async def _sync_bot_commands(bot: Bot) -> None:
    keys = (
        "mafia",
        "game",
        "join",
        "leave",
        "extend",
        "next",
        "status",
        "status_dm",
        "roles",
        "profile",
        "shop",
        "buy",
        "top",
        "settings",
        "stop",
        "help",
        "start",
        "privacy",
        "terms",
        "paysupport",
        "deletemydata",
        "config",
        "history",
        "app",
        "daily",
        "quests",
        "invite",
        "schedule",
        "clan",
        "tournament",
        "groupstats",
        "kick",
        "ban",
        "unban",
        "addbot",
        "skins",
        "premium",
        "pass",
    )
    digest = hashlib.sha1(
        json.dumps(
            {lang: {k: cmd(lang, k) for k in keys} for lang in LANGS}, sort_keys=True, ensure_ascii=False
        ).encode()
    ).hexdigest()[:12]
    marker = Path("data") / f".commands_{digest}"
    if marker.exists():
        return
    scopes = (
        (BotCommandScopeDefault(), 0),
        (BotCommandScopeAllGroupChats(), 1),
        (BotCommandScopeAllPrivateChats(), 2),
    )
    try:
        for lang, tg in [("uz", None), *TG_LANG.items()]:
            lists = _bot_command_lists(lang)
            for scope, idx in scopes:
                kwargs: dict[str, Any] = {"scope": scope}
                if tg:
                    kwargs["language_code"] = tg
                await bot.set_my_commands(lists[idx], **kwargs)
        Path("data").mkdir(exist_ok=True)
        for old in Path("data").glob(".commands_*"):
            if old != marker:
                old.unlink(missing_ok=True)
        marker.write_text(digest + "\n", encoding="utf-8")
    except TelegramRetryAfter as exc:
        log.warning("setMyCommands flood retry_after=%s", getattr(exc, "retry_after", "?"))
    except Exception:
        log.warning("setMyCommands skipped", exc_info=True)


async def assert_polling_contract(bot: Bot) -> None:
    """DECISION-01/10: refuse to poll if a webhook already owns updates."""
    info = await bot.get_webhook_info()
    url = getattr(info, "url", "") or ""
    if url:
        host = url.split("/")[2] if "://" in url else "set"
        raise RuntimeError(f"DECISION-10: webhook attached ({host}); polling contract broken")


async def _sync_bot_profile(bot: Bot) -> None:
    """Per-language bot description; re-applied only when the catalog texts change."""
    profile = {lang: (t(lang, "profile.short"), t(lang, "profile.desc")) for lang in LANGS}
    digest = hashlib.sha1(json.dumps(profile, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]
    marker = Path("data") / f".profile_{digest}"
    if marker.exists():
        return
    previous = list(Path("data").glob(".profile_*"))
    try:
        if not previous:
            # setMyName is flood-limited for hours; the name never changes, so set it once.
            await bot.set_my_name("TezMafia")
        for lang, tg in [("uz", None), *TG_LANG.items()]:
            short, desc = profile[lang]
            kwargs: dict[str, Any] = {"language_code": tg} if tg else {}
            await bot.set_my_short_description(short, **kwargs)
            await bot.set_my_description(desc, **kwargs)
        Path("data").mkdir(exist_ok=True)
        for old in previous:
            old.unlink(missing_ok=True)
        marker.write_text(digest + "\n", encoding="utf-8")
    except TelegramRetryAfter as exc:
        log.warning("profile texts flood retry_after=%s", getattr(exc, "retry_after", "?"))
    except Exception:
        log.warning("profile texts skipped (flood or reject)", exc_info=True)


async def setup_bot_profile(bot: Bot) -> None:
    await _sync_bot_profile(bot)
    await _sync_bot_commands(bot)
    await bot.set_my_default_administrator_rights(
        ChatAdministratorRights(
            is_anonymous=False,
            can_manage_chat=True,
            can_delete_messages=True,
            can_manage_video_chats=False,
            can_restrict_members=True,
            can_promote_members=False,
            can_change_info=False,
            can_invite_users=True,
            can_post_stories=False,
            can_edit_stories=False,
            can_delete_stories=False,
            can_send_welcome_messages=False,
            can_pin_messages=True,
            can_manage_topics=False,
        )
    )
    await _sync_profile_photo(bot)


async def _sync_profile_photo(bot: Bot) -> None:
    """Upload the avatar only when the file changed; repeated uploads clutter the bot's photo history."""
    path = ASSETS / media("avatar")
    if not path.is_file():
        return
    digest = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
    marker = Path("data") / f".avatar_{digest}"
    if marker.exists():
        return
    try:
        await bot.set_my_profile_photo(photo=InputProfilePhotoStatic(photo=FSInputFile(path)))
    except Exception:
        log.warning("profile photo rejected", exc_info=True)
        return
    Path("data").mkdir(exist_ok=True)
    for old in Path("data").glob(".avatar_*"):
        old.unlink(missing_ok=True)
    marker.write_text(digest + "\n", encoding="utf-8")


async def run() -> None:
    global app
    settings = Settings()
    configure_logging(settings.log_level)
    if settings.log_file:
        from logging.handlers import RotatingFileHandler

        Path(settings.log_file).parent.mkdir(parents=True, exist_ok=True)
        root = logging.getLogger()
        file_handler = RotatingFileHandler(settings.log_file, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        file_handler.setFormatter(root.handlers[0].formatter)
        root.addHandler(file_handler)
        # stdout (kept with stderr by the supervisor, not rotated) only gets warnings and crashes.
        root.handlers[0].setLevel(logging.WARNING)
    if not settings.tezmafia_production:
        log.error("TEZMAFIA_PRODUCTION is not set: refusing to poll Telegram (only the production machine may)")
        raise SystemExit(NOT_PRODUCTION)
    instance = InstanceLock(Path("data") / ".instance.lock")
    if not instance.acquire():
        # Exit code 75 tells the autostart wrappers not to restart: the other copy is the live one.
        log.error("another TezMafia instance already polls with this data directory")
        raise SystemExit(ALREADY_RUNNING)
    store = Store(settings.database_url)
    await store.init()
    store.cache_ttl = 60.0  # rankings may lag up to a minute; at 1M users they cost 50 ms - 1 s uncached
    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware(RetryAfterMiddleware())
    app = App(settings, store, bot)
    dp = Dispatcher()
    dp["app"] = app
    dp.update.outer_middleware(UpdateLogContext())
    dp.message.middleware(HandlerLogContext())
    dp.update.outer_middleware(ActivityMiddleware(store))
    dp.include_router(router)
    try:
        await setup_bot_profile(bot)
    except Exception:
        log.exception("setup_bot_profile failed; continuing to poll")
    await app.recover()
    await assert_polling_contract(bot)
    background = [
        asyncio.create_task(app.watchdog()),
        asyncio.create_task(app.daily_report_loop()),
        asyncio.create_task(app.scheduler_loop()),
        asyncio.create_task(app.streak_reminder_loop()),
        asyncio.create_task(app.tournament_loop()),
        asyncio.create_task(app.recruiter_loop()),
    ]
    web_runner = None
    if settings.webapp_port:
        from tezmafia.webapp.server import start_server

        try:
            web_runner = await start_server(app, settings.webapp_port)
        except OSError:
            log.exception("mini app server failed to start on port %s", settings.webapp_port)
    if settings.webapp_url:
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text="TezMafia", web_app=WebAppInfo(url=settings.webapp_url))
            )
        except TelegramAPIError:
            log.warning("menu button not set", exc_info=True)
    await app.alerts.send("startup", f"✅ TezMafia ishga tushdi ({_build_label()})")
    log.info(
        "DECISION-01 runtime=single-node store=sqlite polling=on lock=per-chat bot=@%s",
        settings.bot_username,
    )
    log.info("polling as @%s", settings.bot_username)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        for task in background:
            task.cancel()
        if web_runner:
            await web_runner.cleanup()
        instance.release()


router.include_router(season_pass_handlers.router)
router.include_router(shop_handlers.router)
router.include_router(progress_handlers.router)
router.include_router(stats_handlers.router)
router.include_router(social_handlers.router)
router.include_router(retention_handlers.router)
router.include_router(clans_handlers.router)
router.include_router(schedule_handlers.router)
router.include_router(chat_handlers.router)
router.include_router(moderation_handlers.router)
router.include_router(legal_handlers.router)
router.include_router(catchall)
