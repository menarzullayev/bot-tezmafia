from __future__ import annotations

import logging
import time

from sqlalchemy import func, select, text

from tezmafia.shared.infrastructure.db_dialect import _rowcount
from tezmafia.shared.infrastructure.db_models import Clan, ClanMember, SeasonStat
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class ClanStore(StoreBase):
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
