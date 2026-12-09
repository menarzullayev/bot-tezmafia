from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import text

from tezmafia.shared.infrastructure.db_dialect import _stat
from tezmafia.shared.infrastructure.db_models import Cosmetic, PassProgress
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class SeasonPassStore(StoreBase):
    async def pass_state(self, season: str, user_id: int) -> tuple[int, bool, set[str]]:
        async with self.session() as s:
            row = await s.get(PassProgress, (season, user_id))
            return (row.xp, bool(row.premium), set(json.loads(row.claimed or "[]"))) if row else (0, False, set())

    async def set_pass_premium(self, season: str, user_id: int) -> None:
        async with self.session() as s:
            await s.execute(
                text(
                    "INSERT INTO pass_progress (season, user_id, xp, premium, claimed) VALUES (:s, :u, 0, 1, '[]')"
                    " ON CONFLICT(season, user_id) DO UPDATE SET premium = 1"
                ),
                {"s": season, "u": user_id},
            )
            await s.commit()

    async def claim_pass(self, season: str, user_id: int, name: str) -> dict[str, Any]:
        """Pay every reached, untaken reward once (one transaction); returns what was given."""
        from tezmafia.modules.season_pass.domain.season_pass import PASS_BADGE, claimable, total
        from tezmafia.modules.shop.domain.shop import SKINS

        async with self.session() as s:
            row = await s.get(PassProgress, (season, user_id))
            if row is None:
                return {"ids": []}
            taken = set(json.loads(row.claimed or "[]"))
            ids = claimable(row.xp, bool(row.premium), taken)
            if not ids:
                return {"ids": []}
            got = total(ids)
            await self._ensure(s, user_id, name)
            await s.execute(
                text(
                    "UPDATE stats SET coins = COALESCE(coins, 0) + :c, gems = COALESCE(gems, 0) + :g WHERE user_id = :u"
                ),
                {"c": got["coins"], "g": got["gems"], "u": user_id},
            )
            skin = ""
            if got["skin"]:
                cos = await s.get(Cosmetic, user_id)
                owned = set(json.loads(cos.skins or "[]")) if cos else set()
                skin = next((k for k in SKINS if k not in owned), "")
                if skin:
                    if cos is None:
                        s.add(Cosmetic(user_id=user_id, skin="", skins=json.dumps([skin])))
                    else:
                        cos.skins = json.dumps(sorted({*owned, skin}))
                else:
                    got["gems"] += 10  # every skin owned already: its value in gems
                    await s.execute(text("UPDATE stats SET gems = gems + 10 WHERE user_id = :u"), {"u": user_id})
            if got["badge"]:
                st = await _stat(s, user_id)
                badges = json.loads(st.badges or "[]")
                if PASS_BADGE[0] not in badges:
                    st.badges = json.dumps([*badges, PASS_BADGE[0]])
            row.claimed = json.dumps(sorted(taken | set(ids)))
            await s.commit()
            return {"ids": ids, "coins": got["coins"], "gems": got["gems"], "skin": skin, "badge": bool(got["badge"])}
