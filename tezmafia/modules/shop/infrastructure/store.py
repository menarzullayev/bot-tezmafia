from __future__ import annotations

import json
import logging
import time
from typing import cast

from sqlalchemy import func, select, text

from tezmafia.modules.shop.domain.shop import (
    BADGES,
    ITEMS,
    ROLE_TICKET_COST,
    SPECIAL_BADGES,
    VIP_BADGE,
    empty_flags,
)
from tezmafia.shared.infrastructure.db_dialect import _rowcount, _stat
from tezmafia.shared.infrastructure.db_models import ChatPremium, Cosmetic, Payment, UserStat
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class ShopStore(StoreBase):
    async def set_chat_premium(self, chat_id: int, payer: int, until: float, title: str) -> None:
        async with self.session() as s:
            row = await s.get(ChatPremium, chat_id)
            if row is None:
                s.add(ChatPremium(chat_id=chat_id, until=until, payer=payer, title=title[:128]))
            else:
                row.until, row.payer = max(row.until or 0, until), payer
                row.title = title[:128] or row.title
            await s.commit()

    async def chat_premium(self, chat_id: int) -> tuple[float, str] | None:
        """(until, group title) while premium is active, else None."""
        async with self.session() as s:
            row = await s.get(ChatPremium, chat_id)
            return (row.until, row.title or "") if row and row.until and row.until > time.time() else None

    async def skins_of(self, user_id: int) -> tuple[str, list[str]]:
        """(skin in use, owned skins)."""
        async with self.session() as s:
            row = await s.get(Cosmetic, user_id)
            return (row.skin or "", json.loads(row.skins or "[]")) if row else ("", [])

    async def buy_skin(self, user_id: int, name: str, key: str, cost: int) -> str:
        """'bought' | 'owned' (worn now) | 'no_gems' | 'no_item'. The gem charge and the grant are one transaction."""
        from tezmafia.modules.shop.domain.shop import SKINS

        if key not in SKINS:
            return "no_item"
        async with self.session() as s:
            row = await s.get(Cosmetic, user_id)
            owned = json.loads(row.skins or "[]") if row else []
            if key not in owned:
                await self._ensure(s, user_id, name)
                paid = await s.execute(
                    text("UPDATE stats SET gems = gems - :g WHERE user_id = :u AND COALESCE(gems, 0) >= :g"),
                    {"g": cost, "u": user_id},
                )
                if not _rowcount(paid):
                    await s.rollback()
                    return "no_gems"
            if row is None:
                row = Cosmetic(user_id=user_id, skin="", skins="[]")
                s.add(row)
            result = "owned" if key in owned else "bought"
            row.skins = json.dumps(sorted({*owned, key}))
            row.skin = key
            await s.commit()
            return result

    async def theme_of(self, user_id: int) -> str:
        """The Mini App design theme the user picked ('' when never chosen)."""
        async with self.session() as s:
            row = await s.get(Cosmetic, user_id)
            return (row.theme or "") if row else ""

    async def set_theme(self, user_id: int, theme: str) -> None:
        async with self.session() as s:
            row = await s.get(Cosmetic, user_id)
            if row is None:
                s.add(Cosmetic(user_id=user_id, skin="", skins="[]", theme=theme))
            else:
                row.theme = theme
            await s.commit()

    async def grant_skin(self, user_id: int, key: str) -> None:
        """Give a skin for free (season pass reward) without wearing it."""
        async with self.session() as s:
            row = await s.get(Cosmetic, user_id)
            if row is None:
                s.add(Cosmetic(user_id=user_id, skin="", skins=json.dumps([key])))
            else:
                row.skins = json.dumps(sorted({*json.loads(row.skins or "[]"), key}))
            await s.commit()

    async def take_off_skin(self, user_id: int) -> None:
        async with self.session() as s:
            row = await s.get(Cosmetic, user_id)
            if row:
                row.skin = ""
                await s.commit()

    async def credit_wallet(self, user_id: int, name: str, coins: int = 0, gems: int = 0) -> None:
        # SQLite serializes writers with busy_timeout (30 s): retrying there only multiplies the wait, so 3 tries.
        # Server databases resolve deadlocks by retrying the transaction: 10 tries.
        attempts = 3 if self.engine.dialect.name == "sqlite" else 10
        await self.retry(lambda: self._credit_wallet(user_id, name, coins, gems), attempts=attempts)

    async def _credit_wallet(self, user_id: int, name: str, coins: int, gems: int) -> None:
        # The row first, in its own short transaction (INSERT OR IGNORE is idempotent): with the balance update in the
        # same transaction, concurrent writers took the insert's gap locks and the update's row lock in conflicting
        # orders and deadlocked on MySQL (0008.43). The balance change is then one single-row UPDATE.
        async with self.session() as s:
            await self._ensure(s, user_id, name)
            await s.commit()
        async with self.session() as s:
            await s.execute(
                text(
                    "UPDATE stats SET name = CASE WHEN :n != '' THEN :n ELSE name END, "
                    "coins = MAX(0, COALESCE(coins, 0) + :c),"
                    " gems = MAX(0, COALESCE(gems, 0) + :g) WHERE user_id = :u"
                ),
                {"n": name[:128], "c": coins, "g": gems, "u": user_id},
            )
            await s.commit()

    async def record_payment(
        self, charge_id: str, user_id: int, name: str, product: str, stars: int, coins: int
    ) -> bool:
        """Store a successful payment once; False if this charge was already recorded (update replay)."""
        async with self.session() as s:
            res = await s.execute(
                text(
                    "INSERT OR IGNORE INTO payments (charge_id, user_id, product, stars, coins, created_at)"
                    " VALUES (:ch, :u, :p, :s, :c, :t)"
                ),
                {"ch": charge_id, "u": user_id, "p": product, "s": stars, "c": coins, "t": time.time()},
            )
            if not _rowcount(res):
                return False
            await self._ensure(s, user_id, name)
            if coins:
                await s.execute(
                    text("UPDATE stats SET coins = COALESCE(coins, 0) + :c WHERE user_id = :u"),
                    {"c": coins, "u": user_id},
                )
            await s.commit()
        return True

    async def set_vip(self, user_id: int, name: str, until: float) -> None:
        async with self.session() as s:
            await self._ensure(s, user_id, name)
            await s.execute(text("UPDATE stats SET vip_until = :t WHERE user_id = :u"), {"t": until, "u": user_id})
            await s.commit()

    async def vip_until(self, user_id: int) -> float | None:
        async with self.session() as s:
            return (await s.execute(select(UserStat.vip_until).where(UserStat.user_id == user_id))).scalar()

    async def refund(self, charge_id: str) -> Payment | None:
        """Mark a payment refunded and take back what it gave; None if unknown or already refunded."""
        async with self.session() as s:
            pay = await s.get(Payment, charge_id)
            if pay is None or pay.refunded_at:
                return None
            pay.refunded_at = time.time()
            if pay.coins:
                await s.execute(
                    text("UPDATE stats SET coins = MAX(0, COALESCE(coins, 0) - :c) WHERE user_id = :u"),
                    {"c": pay.coins, "u": pay.user_id},
                )
            if pay.product == "vip":
                await s.execute(text("UPDATE stats SET vip_until = NULL WHERE user_id = :u"), {"u": pay.user_id})
            if pay.product == "pass":
                await s.execute(text("UPDATE pass_progress SET premium = 0 WHERE user_id = :u"), {"u": pay.user_id})
            if pay.product == "gp":
                await s.execute(text("UPDATE chat_premium SET until = 0 WHERE payer = :u"), {"u": pay.user_id})
            await s.commit()
            return pay

    async def stars_since(self, since: float) -> tuple[int, int]:
        """(payments, stars) received since a moment, refunds excluded."""
        async with self.session() as s:
            row = (
                await s.execute(
                    select(func.count(), func.coalesce(func.sum(Payment.stars), 0)).where(
                        Payment.created_at >= since, Payment.refunded_at.is_(None)
                    )
                )
            ).one()
            return int(row[0]), int(row[1])

    async def buy_badge(self, user_id: int, name: str, key: str) -> str:
        """'bought', 'owned' (already had it), 'no_gems' or 'no_item'. Buying or owning also wears it."""
        if key in SPECIAL_BADGES:
            async with self.session() as s:
                row = await s.get(UserStat, user_id)
                if not row or key not in json.loads(row.badges or "[]"):
                    return "no_item"
                row.badge = SPECIAL_BADGES[key][0]
                await s.commit()
            return "owned"
        if key not in BADGES:
            return "no_item"
        emoji, cost = BADGES[key]
        async with self.session() as s:
            await self._ensure(s, user_id, name)
            row = await _stat(s, user_id)
            owned = json.loads(row.badges or "[]")
            if key in owned:
                row.badge = emoji
                await s.commit()
                return "owned"
            res = await s.execute(
                text("UPDATE stats SET gems = gems - :g WHERE user_id = :u AND COALESCE(gems, 0) >= :g"),
                {"g": cost, "u": user_id},
            )
            if not _rowcount(res):
                return "no_gems"
            await s.refresh(row)
            row.badges = json.dumps([*owned, key])
            row.badge = emoji
            await s.commit()
        return "bought"

    async def take_off_badge(self, user_id: int) -> None:
        async with self.session() as s:
            await s.execute(text("UPDATE stats SET badge = '' WHERE user_id = :u"), {"u": user_id})
            await s.commit()

    async def shown_badge(self, user_id: int) -> str:
        """The emoji to show before a name: the worn badge, else the VIP mark while VIP is active."""
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
        if not row:
            return ""
        if row.badge:
            return row.badge
        return VIP_BADGE if row.vip_until and row.vip_until > time.time() else ""

    async def owned_badges(self, user_id: int) -> list[str]:
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
        return json.loads(row.badges or "[]") if row else []

    async def buy_item(self, user_id: int, name: str, item_key: str) -> tuple[bool, str]:
        if item_key not in ITEMS:
            return False, "no_item"
        cost = int(cast(int, ITEMS[item_key]["cost"]))
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
            if row is None:
                s.add(UserStat(user_id=user_id, name=name[:128], inventory="{}"))
                await s.commit()
                return False, "no_money"
            spent = await s.execute(
                text("UPDATE stats SET coins = coins - :c WHERE user_id = :u AND COALESCE(coins, 0) >= :c"),
                {"c": cost, "u": user_id},
            )
            if not _rowcount(spent):
                return False, "no_money"
            await s.refresh(row)
            try:
                inv = json.loads(row.inventory or "{}")
            except json.JSONDecodeError:
                inv = {}
            if not isinstance(inv, dict):
                inv = {}
            inv[item_key] = int(inv.get(item_key, 0)) + 1
            row.inventory = json.dumps(inv, ensure_ascii=False)
            row.name = name[:128]
            await s.commit()
        return True, "ok"

    async def take_loadout(self, user_id: int, skip: set[str] | None = None) -> dict[str, bool]:
        flags = empty_flags()
        skip = skip or set()
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
            if not row:
                return flags
            try:
                inv = json.loads(row.inventory or "{}")
            except json.JSONDecodeError:
                inv = {}
            if not isinstance(inv, dict):
                inv = {}
            changed = False
            for key in ITEMS:
                if key in skip:
                    continue
                count = int(inv.get(key, 0) or 0)
                if count > 0:
                    flags[key] = True
                    inv[key] = count - 1
                    if inv[key] <= 0:
                        inv.pop(key, None)
                    changed = True
            if changed:
                row.inventory = json.dumps(inv, ensure_ascii=False)
                await s.commit()
        return flags

    async def buy_next_role(self, user_id: int, name: str, role: str) -> tuple[bool, str]:
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
            if row is None:
                s.add(UserStat(user_id=user_id, name=name[:128], inventory="{}"))
                await s.commit()
                return False, "no_money"
            if (row.next_role or "").strip():
                return False, "already_queued"
            spent = await s.execute(
                text("UPDATE stats SET coins = coins - :c WHERE user_id = :u AND COALESCE(coins, 0) >= :c"),
                {"c": ROLE_TICKET_COST, "u": user_id},
            )
            if not _rowcount(spent):
                return False, "no_money"
            await s.refresh(row)
            row.next_role = role
            row.name = name[:128]
            await s.commit()
        return True, "ok"

    async def take_next_role(self, user_id: int) -> str:
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
            if not row or not (row.next_role or "").strip():
                return ""
            role = row.next_role
            row.next_role = ""
            await s.commit()
            return role
