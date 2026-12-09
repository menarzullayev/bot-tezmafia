from __future__ import annotations

import logging
import time
from typing import Any, cast

from sqlalchemy import func, select, text

from tezmafia.modules.retention.domain.retention import RefTier
from tezmafia.modules.shop.domain.shop import (
    SPECIAL_BADGES,
)
from tezmafia.shared.infrastructure.db_dialect import _rowcount
from tezmafia.shared.infrastructure.db_models import RecruiterHidden, Referral, ReferralTier, UserStat
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class ReferralStore(StoreBase):
    async def add_referral(self, user_id: int, referrer_id: int) -> bool:
        """Only brand-new users (no stats row, never referred) can be referred, and not by themselves."""
        if user_id == referrer_id:
            return False
        async with self.session() as s:
            if await s.get(UserStat, user_id) is not None or await s.get(Referral, user_id) is not None:
                return False
            s.add(Referral(user_id=user_id, referrer_id=referrer_id, at=time.time(), rewarded=0))
            await s.commit()
        return True

    async def take_referral(self, user_id: int) -> int | None:
        """Referrer id the first time this referred user is rewarded; None otherwise."""
        async with self.session() as s:
            res = await s.execute(
                text("UPDATE referrals SET rewarded = 1, rewarded_at = :t WHERE user_id = :u AND rewarded = 0"),
                {"u": user_id, "t": time.time()},
            )
            if not _rowcount(res):
                return None
            ref = await s.get(Referral, user_id)
            await s.commit()
            return ref.referrer_id if ref else None

    async def referral_count(self, referrer_id: int) -> int:
        async with self.session() as s:
            return (
                await s.execute(select(func.count()).select_from(Referral).where(Referral.referrer_id == referrer_id))
            ).scalar_one()

    async def qualified_count(self, referrer_id: int) -> int:
        """Referrals that were paid out, i.e. whose player finished a first full game."""
        async with self.session() as s:
            return cast(
                int,
                (
                    await s.execute(
                        text("SELECT COUNT(*) FROM referrals WHERE referrer_id = :r AND rewarded = 1"),
                        {"r": referrer_id},
                    )
                ).scalar_one(),
            )

    async def claim_ref_tiers(self, referrer_id: int) -> list[RefTier]:
        """Pay every reached tier not yet paid; returns the tiers paid by this call.

        The tier rows and the wallet/badge writes share one transaction, and the primary key of
        referral_tiers lets only one concurrent caller win each tier.
        """
        from tezmafia.modules.retention.domain.retention import REF_TIERS

        if referrer_id <= 0:  # bot seats never earn tiers
            return []
        count = await self.qualified_count(referrer_id)
        paid: list[RefTier] = []
        async with self.session() as s:
            for tier in REF_TIERS:
                if count < tier.invites:
                    continue
                await self._ensure(s, referrer_id, "")
                res = await s.execute(
                    text("INSERT OR IGNORE INTO referral_tiers (user_id, tier, at) VALUES (:u, :n, :t)"),
                    {"u": referrer_id, "n": tier.invites, "t": time.time()},
                )
                if not _rowcount(res):
                    continue
                await s.execute(
                    text(
                        "UPDATE stats SET coins = COALESCE(coins, 0) + :c, "
                        "gems = COALESCE(gems, 0) + :g WHERE user_id = :u"
                    ),
                    {"c": tier.coins, "g": tier.gems, "u": referrer_id},
                )
                if tier.badge:
                    await self._add_badge(s, referrer_id, tier.badge, SPECIAL_BADGES[tier.badge][0])
                paid.append(tier)
            await s.commit()
        return paid

    async def has_ref_title(self, user_id: int) -> bool:
        """True once the top referral tier (the "Qorashahar recruiter" title) was reached."""
        from tezmafia.modules.retention.domain.retention import REF_TITLE_TIER

        async with self.session() as s:
            return await s.get(ReferralTier, (user_id, REF_TITLE_TIER)) is not None

    async def next_ref_tier(self, user_id: int) -> tuple[int, RefTier | None]:
        """(qualified invites, the next tier still ahead or None at the top)."""
        from tezmafia.modules.retention.domain.retention import REF_TIERS

        count = await self.qualified_count(user_id)
        return count, next((tr for tr in REF_TIERS if tr.invites > count), None)

    async def set_recruiter_hidden(self, user_id: int, hidden: bool) -> None:
        async with self.session() as s:
            if hidden:
                await s.execute(text("INSERT OR IGNORE INTO recruiter_hidden (user_id) VALUES (:u)"), {"u": user_id})
            else:
                await s.execute(text("DELETE FROM recruiter_hidden WHERE user_id = :u"), {"u": user_id})
            await s.commit()

    async def recruiter_hidden(self, user_id: int) -> bool:
        async with self.session() as s:
            return await s.get(RecruiterHidden, user_id) is not None

    @staticmethod
    def _month_bounds(month: str) -> tuple[float, float]:
        """Local-time [start, end) epoch seconds of a 'YYYY-MM' month."""
        year, mon = int(month[:4]), int(month[5:7])
        end_year, end_mon = (year + 1, 1) if mon == 12 else (year, mon + 1)
        return (
            time.mktime((year, mon, 1, 0, 0, 0, 0, 0, -1)),
            time.mktime((end_year, end_mon, 1, 0, 0, 0, 0, 0, -1)),
        )

    async def recruiter_top(self, month: str, limit: int = 10) -> list[tuple[int, str, int, bool]]:
        """(user_id, name, qualified invites in the month, has the recruiter title), best first.

        Ties go to whoever reached the count first (earlier latest qualifying invite). Bots and users who
        hid themselves are left out, so the same call decides the monthly prizes.
        """
        from tezmafia.modules.retention.domain.retention import REF_TITLE_TIER

        start, end = self._month_bounds(month)
        async with self.session() as s:
            q = await s.execute(
                text(
                    "SELECT r.referrer_id, COALESCE(st.name, ''), COUNT(*) AS n, MAX(r.rewarded_at) AS last,"
                    " EXISTS(SELECT 1 FROM referral_tiers t WHERE t.user_id = r.referrer_id AND t.tier = :tt)"
                    " FROM referrals r LEFT JOIN stats st ON st.user_id = r.referrer_id"
                    " WHERE r.rewarded = 1 AND r.rewarded_at >= :a AND r.rewarded_at < :b"
                    " AND r.referrer_id > 0 AND r.user_id > 0"
                    " AND r.referrer_id NOT IN (SELECT user_id FROM recruiter_hidden)"
                    " GROUP BY r.referrer_id, st.name ORDER BY n DESC, last ASC, r.referrer_id LIMIT :l"
                ),
                {"tt": REF_TITLE_TIER, "a": start, "b": end, "l": limit},
            )
            return [(int(r[0]), r[1], int(r[2]), bool(r[4])) for r in q.all()]

    async def claim_recruiter_month(self, month: str) -> bool:
        """True only the first time a month's recruiter prizes are handed out."""
        async with self.session() as s:
            res = await s.execute(
                text("INSERT OR IGNORE INTO recruiter_awards (month, at) VALUES (:m, :t)"),
                {"m": month, "t": time.time()},
            )
            await s.commit()
            return bool(_rowcount(res))

    async def record_source(self, user_id: int, source: str) -> bool:
        """Remember the source of a brand-new user's first /start; later /starts and old players change nothing."""
        async with self.session() as s:
            if await s.get(UserStat, user_id) is not None:
                return False
            res = await s.execute(
                text("INSERT OR IGNORE INTO user_sources (user_id, source, at) VALUES (:u, :s, :t)"),
                {"u": user_id, "s": source[:32], "t": time.time()},
            )
            await s.commit()
            return bool(_rowcount(res))

    async def source_funnel(self, since: float, until: float | None = None, limit: int = 15) -> list[dict[str, Any]]:
        """Per source for users who first arrived in the window: new → played a game → finished a full game.

        A full game leaves a weekly_stats row (tables with bots write none).
        """
        until = until or time.time()
        async with self.session() as s:
            q = await s.execute(
                text(
                    "SELECT u.source, COUNT(*) AS new_users, "
                    "COALESCE(SUM(CASE WHEN COALESCE(st.games, 0) >= 1 THEN 1 ELSE 0 END), 0),"
                    " COALESCE(SUM(CASE WHEN EXISTS(SELECT 1 FROM weekly_stats w WHERE w.user_id = u.user_id) "
                    "THEN 1 ELSE 0 END), 0)"
                    " FROM user_sources u LEFT JOIN stats st ON st.user_id = u.user_id"
                    " WHERE u.at >= :a AND u.at < :b GROUP BY u.source ORDER BY new_users DESC, u.source LIMIT :l"
                ),
                {"a": since, "b": until, "l": limit},
            )
            return [{"source": r[0], "new": int(r[1]), "played": int(r[2]), "full": int(r[3])} for r in q.all()]
