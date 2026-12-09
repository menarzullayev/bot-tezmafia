from __future__ import annotations

import json
import logging
import time
from typing import Any

from sqlalchemy import delete, func, select, text

from tezmafia.modules.game.infrastructure.store import GameStore
from tezmafia.modules.progress.infrastructure.store import ProgressStore
from tezmafia.modules.retention.infrastructure.store import RetentionStore
from tezmafia.modules.season_pass.infrastructure.store import SeasonPassStore
from tezmafia.modules.shop.infrastructure.store import ShopStore
from tezmafia.modules.social.infrastructure.store import ReferralStore
from tezmafia.modules.stats.infrastructure.store import StatsStore
from tezmafia.shared.infrastructure.db_dialect import (
    _ACTIVE_USERS_SQL,
    _WINDOW_SQL,
    _ddl_for,
    _game_players_backfill_sql,
    _json_text,
    _portable_sql,
    _rewrite_insert_ignore,
    _rowcount,
    _sqlite_pragmas,
    _stat,
    _transient_lock,
    _window_sql,
    make_engine,
)
from tezmafia.shared.infrastructure.db_models import (
    Achievement,
    Activity,
    Base,
    ChatBan,
    ChatPref,
    ChatPremium,
    ChatSettings,
    Clan,
    ClanMember,
    Cosmetic,
    FairPlay,
    GamePlayer,
    GameRow,
    GroupFounder,
    LastCard,
    PassProgress,
    Payment,
    QuestProgress,
    RecruiterAward,
    RecruiterHidden,
    Referral,
    ReferralTier,
    Schedule,
    ScheduleSub,
    SeasonStat,
    TournamentAward,
    UserSource,
    UserStat,
    WeeklyStat,
)
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


__all__ = [
    "_ACTIVE_USERS_SQL",
    "_WINDOW_SQL",
    "Achievement",
    "Activity",
    "Base",
    "ChatBan",
    "ChatPref",
    "ChatPremium",
    "ChatSettings",
    "Clan",
    "ClanMember",
    "Cosmetic",
    "FairPlay",
    "GamePlayer",
    "GameRow",
    "GroupFounder",
    "LastCard",
    "PassProgress",
    "Payment",
    "QuestProgress",
    "RecruiterAward",
    "RecruiterHidden",
    "Referral",
    "ReferralTier",
    "Schedule",
    "ScheduleSub",
    "SeasonStat",
    "Store",
    "TournamentAward",
    "UserSource",
    "UserStat",
    "WeeklyStat",
    "_ddl_for",
    "_game_players_backfill_sql",
    "_json_text",
    "_portable_sql",
    "_rewrite_insert_ignore",
    "_rowcount",
    "_sqlite_pragmas",
    "_stat",
    "_transient_lock",
    "_window_sql",
    "make_engine",
]


class Store(StatsStore, ProgressStore, RetentionStore, GameStore, ReferralStore, SeasonPassStore, ShopStore, StoreBase):
    async def create_schedule(self, chat_id: int, at: float, created_by: int, name: str) -> int:
        async with self.session() as s:
            await s.execute(
                text(
                    "UPDATE schedules SET state = 'cancelled' WHERE chat_id = :c AND state IN ('pending', 'notified')"
                ),
                {"c": chat_id},
            )
            row = Schedule(chat_id=chat_id, at=at, created_by=created_by, creator_name=name[:128], state="pending")
            s.add(row)
            await s.commit()
            return row.id

    async def cancel_schedule(self, chat_id: int) -> bool:
        async with self.session() as s:
            res = await s.execute(
                text(
                    "UPDATE schedules SET state = 'cancelled' WHERE chat_id = :c AND state IN ('pending', 'notified')"
                ),
                {"c": chat_id},
            )
            await s.commit()
            return bool(_rowcount(res))

    async def subscribe(self, schedule_id: int, user_id: int) -> bool:
        async with self.session() as s:
            row = await s.get(Schedule, schedule_id)
            if not row or row.state not in ("pending", "notified"):
                return False
            await s.execute(
                text("INSERT OR IGNORE INTO schedule_subs (schedule_id, user_id) VALUES (:s, :u)"),
                {"s": schedule_id, "u": user_id},
            )
            await s.commit()
        return True

    async def open_schedules(self) -> list[Schedule]:
        async with self.session() as s:
            q = await s.execute(select(Schedule).where(Schedule.state.in_(("pending", "notified"))))
            return list(q.scalars())

    async def set_schedule_state(self, schedule_id: int, state: str) -> None:
        async with self.session() as s:
            await s.execute(text("UPDATE schedules SET state = :st WHERE id = :i"), {"st": state, "i": schedule_id})
            await s.commit()

    async def schedule_subscribers(self, schedule_id: int) -> list[int]:
        async with self.session() as s:
            q = await s.execute(select(ScheduleSub.user_id).where(ScheduleSub.schedule_id == schedule_id))
            return list(q.scalars())

    async def adjust_fair_play(self, user_id: int, afk: bool, penalty: int, bonus: int) -> int:
        async with self.session() as s:
            row = await s.get(FairPlay, user_id)
            if row is None:
                row = FairPlay(user_id=user_id, score=100, afk=0)
                s.add(row)
            row.score = max(0, min(100, (row.score if row.score is not None else 100) + (-penalty if afk else bonus)))
            if afk:
                row.afk = (row.afk or 0) + 1
            await s.commit()
            return row.score

    async def fair_play(self, user_id: int) -> int:
        async with self.session() as s:
            row = await s.get(FairPlay, user_id)
            return 100 if row is None or row.score is None else row.score

    async def ban(self, chat_id: int, user_id: int, by: int) -> None:
        async with self.session() as s:
            await s.merge(ChatBan(chat_id=chat_id, user_id=user_id, by=by, at=time.time()))
            await s.commit()

    async def unban(self, chat_id: int, user_id: int) -> bool:
        async with self.session() as s:
            res = await s.execute(delete(ChatBan).where(ChatBan.chat_id == chat_id, ChatBan.user_id == user_id))
            await s.commit()
            return bool(_rowcount(res))

    async def is_banned(self, chat_id: int, user_id: int) -> bool:
        async with self.session() as s:
            return await s.get(ChatBan, (chat_id, user_id)) is not None

    async def record_founder(self, chat_id: int, user_id: int) -> bool:
        """Remember the first person who added the bot to a group (re-adds keep the first)."""
        async with self.session() as s:
            res = await s.execute(
                text("INSERT OR IGNORE INTO group_founders (chat_id, user_id, added_at) VALUES (:c, :u, :t)"),
                {"c": chat_id, "u": user_id, "t": time.time()},
            )
            await s.commit()
            return bool(_rowcount(res))

    async def claim_founder_reward(self, chat_id: int, max_groups: int) -> int | None:
        """The founder to pay for this group's first full game, once, within the per-person cap."""
        async with self.session() as s:
            row = await s.get(GroupFounder, chat_id)
            if row is None or row.rewarded_at is not None:
                return None
            paid = (
                await s.execute(
                    select(func.count())
                    .select_from(GroupFounder)
                    .where(GroupFounder.user_id == row.user_id, GroupFounder.rewarded_at.is_not(None))
                )
            ).scalar_one()
            if paid >= max_groups:
                return None
            row.rewarded_at = time.time()
            await s.commit()
            return row.user_id

    async def clan_of(self, user_id: int) -> Clan | None:
        async with self.session() as s:
            m = await s.get(ClanMember, user_id)
            return await s.get(Clan, m.clan_id) if m else None

    async def create_clan(self, user_id: int, user_name: str, name: str, cost: int) -> str:
        """'ok' | 'member' | 'taken' | 'money'."""
        async with self.session() as s:
            if await s.get(ClanMember, user_id):
                return "member"
            key = name.casefold()
            if (await s.execute(select(Clan.id).where(Clan.name_key == key))).first():
                return "taken"
            await self._ensure(s, user_id, user_name)
            paid = await s.execute(
                text("UPDATE stats SET coins = coins - :c WHERE user_id = :u AND COALESCE(coins, 0) >= :c"),
                {"c": cost, "u": user_id},
            )
            if not _rowcount(paid):
                await s.rollback()
                return "money"
            clan = Clan(name=name, name_key=key, owner_id=user_id, created_at=time.time())
            s.add(clan)
            await s.flush()
            s.add(ClanMember(user_id=user_id, clan_id=clan.id, joined_at=time.time()))
            await s.commit()
        return "ok"

    async def join_clan(self, user_id: int, name: str, limit: int) -> tuple[str, Clan | None]:
        """('ok' | 'member' | 'none' | 'full', clan)."""
        async with self.session() as s:
            if await s.get(ClanMember, user_id):
                return "member", None
            clan = (await s.execute(select(Clan).where(Clan.name_key == name.casefold()))).scalar_one_or_none()
            if not clan:
                return "none", None
            count = (
                await s.execute(select(func.count()).select_from(ClanMember).where(ClanMember.clan_id == clan.id))
            ).scalar_one()
            if count >= limit:
                return "full", clan
            s.add(ClanMember(user_id=user_id, clan_id=clan.id, joined_at=time.time()))
            await s.commit()
            return "ok", clan

    async def leave_clan(self, user_id: int) -> bool:
        """Leave; an owner hands the clan to the longest member, the last one out deletes it."""
        async with self.session() as s:
            m = await s.get(ClanMember, user_id)
            if not m:
                return False
            clan = await s.get(Clan, m.clan_id)
            await s.delete(m)
            await s.flush()
            if clan and clan.owner_id == user_id:
                heir = (
                    await s.execute(
                        select(ClanMember).where(ClanMember.clan_id == clan.id).order_by(ClanMember.joined_at).limit(1)
                    )
                ).scalar_one_or_none()
                if heir:
                    clan.owner_id = heir.user_id
                else:
                    await s.delete(clan)
            await s.commit()
        return True

    async def clan_stats(self, clan_id: int, season: str) -> tuple[int, int]:
        """(members, season wins of all members on the global ladder)."""
        async with self.session() as s:
            members = (
                await s.execute(select(func.count()).select_from(ClanMember).where(ClanMember.clan_id == clan_id))
            ).scalar_one()
            wins = (
                await s.execute(
                    select(func.coalesce(func.sum(SeasonStat.wins), 0))
                    .join(ClanMember, ClanMember.user_id == SeasonStat.user_id)
                    .where(ClanMember.clan_id == clan_id, SeasonStat.season == season, SeasonStat.chat_id == 0)
                )
            ).scalar_one()
        return members, int(wins)

    async def clan_top(self, season: str, limit: int = 10) -> list[tuple[str, int, int]]:
        """(name, members, season wins) best first."""
        async with self.session() as s:
            q = await s.execute(
                select(
                    Clan.name,
                    func.count(func.distinct(ClanMember.user_id)),
                    func.coalesce(func.sum(SeasonStat.wins), 0),
                )
                .join(ClanMember, ClanMember.clan_id == Clan.id)
                .outerjoin(
                    SeasonStat,
                    (SeasonStat.user_id == ClanMember.user_id)
                    & (SeasonStat.season == season)
                    & (SeasonStat.chat_id == 0),
                )
                .group_by(Clan.id)
                .order_by(func.coalesce(func.sum(SeasonStat.wins), 0).desc(), Clan.created_at)
                .limit(limit)
            )
            return [(r[0], int(r[1]), int(r[2])) for r in q.all()]

    async def chat_settings(self, chat_id: int) -> dict[str, Any]:
        async with self.session() as s:
            row = await s.get(ChatSettings, chat_id)
        try:
            data = json.loads(row.data) if row else {}
        except json.JSONDecodeError:
            data = {}
        return data if isinstance(data, dict) else {}

    async def set_chat_setting(self, chat_id: int, key: str, value: object) -> dict[str, Any]:
        async with self.session() as s:
            row = await s.get(ChatSettings, chat_id)
            data = json.loads(row.data) if row and row.data else {}
            data[key] = value
            if row is None:
                s.add(ChatSettings(chat_id=chat_id, data=json.dumps(data)))
            else:
                row.data = json.dumps(data)
            await s.commit()
        return data

    async def get_lang(self, chat_id: int) -> str:
        async with self.session() as s:
            row = await s.get(ChatPref, chat_id)
            return row.lang if row else "uz"

    async def lang_pref(self, chat_id: int) -> str | None:
        """The language explicitly saved with /lang or the Mini App picker, or None if never chosen."""
        async with self.session() as s:
            row = await s.get(ChatPref, chat_id)
            return row.lang if row else None

    async def set_lang(self, chat_id: int, lang: str) -> str:
        from tezmafia.shared.i18n import normalize_lang

        lang = normalize_lang(lang)
        async with self.session() as s:
            row = await s.get(ChatPref, chat_id)
            if row is None:
                s.add(ChatPref(chat_id=chat_id, lang=lang))
            else:
                row.lang = lang
            await s.commit()
        return lang
