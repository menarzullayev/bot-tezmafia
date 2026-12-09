from __future__ import annotations

import logging

from sqlalchemy import select, text

from tezmafia.shared.infrastructure.db_dialect import _rowcount, _stat
from tezmafia.shared.infrastructure.db_models import QuestProgress, UserStat
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class RetentionStore(StoreBase):
    async def claim_daily(self, user_id: int, name: str, today: str, yesterday: str) -> dict[str, int] | None:
        """Give today's bonus once; None if it was already taken."""
        from tezmafia.modules.retention.domain.retention import daily_reward, next_streak

        async with self.session() as s:
            await self._ensure(s, user_id, name)
            row = await _stat(s, user_id)
            streak = next_streak(row.daily_last or "", today, yesterday, row.daily_streak or 0)
            if streak is None:
                return None
            coins, gems = daily_reward(streak)
            res = await s.execute(
                text(
                    "UPDATE stats SET daily_last = :d, daily_streak = :k, coins = COALESCE(coins, 0) + :c,"
                    " gems = COALESCE(gems, 0) + :g WHERE user_id = :u AND COALESCE(daily_last, '') != :d"
                ),
                {"d": today, "k": streak, "c": coins, "g": gems, "u": user_id},
            )
            await s.commit()
            if not _rowcount(res):
                return None  # a parallel claim won
        return {"streak": streak, "coins": coins, "gems": gems}

    async def daily_state(self, user_id: int) -> tuple[str, int]:
        """(last claimed day, streak) without claiming anything."""
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
            return (row.daily_last or "", row.daily_streak or 0) if row else ("", 0)

    async def streaks_at_risk(self, yesterday: str, min_streak: int = 2) -> list[tuple[int, int]]:
        """Users who claimed yesterday (streak >= min) and not yet today."""
        async with self.session() as s:
            q = await s.execute(
                select(UserStat.user_id, UserStat.daily_streak).where(
                    UserStat.daily_last == yesterday, UserStat.daily_streak >= min_streak
                )
            )
            return [(r[0], r[1]) for r in q.all()]

    async def quest_advance(self, day: str, user_id: int, steps: dict[str, int]) -> list[str]:
        """Add progress; returns quests that became complete with this call."""
        from tezmafia.modules.retention.domain.retention import QUESTS

        finished: list[str] = []
        async with self.session() as s:
            for key, inc in steps.items():
                target = QUESTS[key][0]
                row = await s.get(QuestProgress, (day, user_id, key))
                if row is None:
                    row = QuestProgress(day=day, user_id=user_id, key=key, progress=0, done=0)
                    s.add(row)
                if row.done:
                    continue
                row.progress = min(target, (row.progress or 0) + inc)
                if row.progress >= target:
                    row.done = 1
                    finished.append(key)
            await s.commit()
        return finished

    async def quest_state(self, day: str, user_id: int) -> dict[str, tuple[int, bool]]:
        async with self.session() as s:
            q = await s.execute(select(QuestProgress).where(QuestProgress.day == day, QuestProgress.user_id == user_id))
            return {r.key: (r.progress or 0, bool(r.done)) for r in q.scalars()}
