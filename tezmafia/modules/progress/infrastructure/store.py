from __future__ import annotations

import json
import logging
import time

from sqlalchemy import func, select, text

from tezmafia.shared.infrastructure.db_dialect import _rowcount
from tezmafia.shared.infrastructure.db_models import Achievement, UserStat
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class ProgressStore(StoreBase):
    async def add_xp(self, user_id: int, xp: int) -> None:
        async with self.session() as s:
            await s.execute(
                text("UPDATE stats SET xp = COALESCE(xp, 0) + :x WHERE user_id = :u"), {"x": xp, "u": user_id}
            )
            await s.commit()

    async def grant_badge(self, user_id: int, key: str, emoji: str) -> None:
        """Give a non-purchasable badge (e.g. the tournament trophy) and wear it."""
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
            if not row:
                return
            owned = json.loads(row.badges or "[]")
            if key not in owned:
                row.badges = json.dumps([*owned, key])
            row.badge = emoji
            await s.commit()

    async def award(self, user_id: int, keys: set[str]) -> list[str]:
        """Grant achievements; returns only the ones the user did not have yet."""
        fresh: list[str] = []
        async with self.session() as s:
            for key in sorted(keys):
                res = await s.execute(
                    text("INSERT OR IGNORE INTO achievements (user_id, key, at) VALUES (:u, :k, :t)"),
                    {"u": user_id, "k": key, "t": time.time()},
                )
                if _rowcount(res):
                    fresh.append(key)
            await s.commit()
        return fresh

    async def achievement_keys(self, user_id: int) -> set[str]:
        async with self.session() as s:
            return set((await s.execute(select(Achievement.key).where(Achievement.user_id == user_id))).scalars())

    async def achievement_count(self, user_id: int) -> int:
        async with self.session() as s:
            return (
                await s.execute(select(func.count()).select_from(Achievement).where(Achievement.user_id == user_id))
            ).scalar_one()
