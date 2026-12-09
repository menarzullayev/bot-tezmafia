from __future__ import annotations

import json
import logging
import time

from sqlalchemy import select, text

from tezmafia.modules.game.domain.engine import Game, from_dict, to_dict
from tezmafia.modules.shop.domain.shop import (
    PLAY_COINS,
    VIP_COIN_BONUS,
    WIN_COINS,
    WIN_GEMS,
)
from tezmafia.shared.infrastructure.db_models import GamePlayer, GameRow, LastCard, UserStat
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger(__name__)


class GameStore(StoreBase):
    async def bump_stat(self, user_id: int, name: str, won: bool, alive: bool = False) -> dict[str, int]:
        """Record one finished game; returns the totals after it (games, wins, xp)."""
        from tezmafia.modules.progress.domain.progress import xp_for

        coins = PLAY_COINS + (WIN_COINS if won else 0)
        gems = WIN_GEMS if won else 0
        # The row first, in its own short transaction (see _credit_wallet): no insert gap locks held by the update.
        async with self.session() as s:
            await self._ensure(s, user_id, name)
            await s.commit()
        async with self.session() as s:
            vip_until = (await s.execute(select(UserStat.vip_until).where(UserStat.user_id == user_id))).scalar()
            if vip_until and vip_until > time.time():
                coins += int(coins * VIP_COIN_BONUS)
            await s.execute(
                text(
                    "UPDATE stats SET name = :n, games = games + 1, wins = wins + :w, coins = COALESCE(coins, 0) + :c,"
                    " gems = COALESCE(gems, 0) + :g, xp = COALESCE(xp, 0) + :x WHERE user_id = :u"
                ),
                {"n": name[:128], "w": 1 if won else 0, "c": coins, "g": gems, "x": xp_for(won, alive), "u": user_id},
            )
            row = (
                await s.execute(select(UserStat.games, UserStat.wins, UserStat.xp).where(UserStat.user_id == user_id))
            ).one()
            await s.commit()
        return {"games": row[0], "wins": row[1], "xp": row[2] or 0}

    async def record_game(
        self,
        game_id: str,
        chat_id: int,
        rows: list[tuple[int, str, bool, bool, bool]],
        season: str,
        week: str,
        fair: tuple[int, int],
        tier: str = "full",
    ) -> dict[int, dict[str, int]]:
        """Every per-player row a finished game writes, in one transaction (safe to retry as a whole).

        rows: (user_id, name, won, alive, afk). Same effects as bump_stat + bump_season + bump_week +
        adjust_fair_play + link_game; returns each player's totals after the game.
        tier (games with bots, DECISION-17): "full" 5+ people; "half" 3-4 people = half XP and coins, no
        gems, season or weekly points; "xp" 1-2 people = XP only.
        """
        from tezmafia.modules.progress.domain.progress import xp_for

        penalty, bonus = fair
        now = time.time()
        totals: dict[int, dict[str, int]] = {}
        async with self.session() as s:
            for uid, name, won, alive, afk in rows:
                await self._ensure(s, uid, name)
                coins = PLAY_COINS + (WIN_COINS if won else 0)
                vip_until = (await s.execute(select(UserStat.vip_until).where(UserStat.user_id == uid))).scalar()
                if vip_until and vip_until > now:
                    coins += int(coins * VIP_COIN_BONUS)
                xp = xp_for(won, alive)
                if tier == "half":
                    coins, xp = coins // 2, xp // 2
                elif tier == "xp":
                    coins = 0
                w = 1 if won else 0
                p = {"u": uid, "n": name[:128], "w": w}
                await s.execute(
                    text(
                        "UPDATE stats SET name = :n, games = games + 1, wins = wins + :w, coins = COALESCE(coins, 0) "
                        "+ :c,"
                        " gems = COALESCE(gems, 0) + :g, xp = COALESCE(xp, 0) + :x WHERE user_id = :u"
                    ),
                    {**p, "c": coins, "g": WIN_GEMS if won and tier == "full" else 0, "x": xp},
                )
                for scope in {0, chat_id} if tier == "full" else ():
                    await s.execute(
                        text(
                            "INSERT INTO season_stats (season, chat_id, user_id, name, games, wins) VALUES (:s, :c, "
                            ":u, :n, 1, :w)"
                            " ON CONFLICT(season, chat_id, user_id) DO UPDATE SET name = :n, games = "
                            "season_stats.games + 1, wins = season_stats.wins + :w"
                        ),
                        {**p, "s": season, "c": scope},
                    )
                if tier == "full":  # no weekly tournament points with bots at the table
                    await s.execute(
                        text(
                            "INSERT INTO weekly_stats (week, user_id, name, games, wins, points)"
                            " VALUES (:k, :u, :n, 1, :w, :pt) ON CONFLICT(week, user_id) DO UPDATE SET name = :n,"
                            " games = weekly_stats.games + 1, wins = weekly_stats.wins + :w, points = "
                            "weekly_stats.points + :pt"
                        ),
                        {**p, "k": week, "pt": 1 + 3 * w},
                    )
                from tezmafia.modules.season_pass.domain.season_pass import active as pass_active

                if pass_active(season):
                    await s.execute(
                        text(
                            "INSERT INTO pass_progress (season, user_id, xp, premium, claimed) VALUES (:s, :u, :x, "
                            "0, '[]')"
                            " ON CONFLICT(season, user_id) DO UPDATE SET xp = pass_progress.xp + :x"
                        ),
                        {"s": season, "u": uid, "x": xp},
                    )
                delta = -penalty if afk else bonus
                await s.execute(
                    text(
                        "INSERT INTO fair_play (user_id, score, afk) VALUES (:u, MAX(0, MIN(100, 100 + :d)), :a)"
                        " ON CONFLICT(user_id) DO UPDATE SET score = MAX(0, MIN(100, COALESCE(fair_play.score, 100) "
                        "+ :d)),"
                        " afk = COALESCE(fair_play.afk, 0) + :a"
                    ),
                    {"u": uid, "d": delta, "a": 1 if afk else 0},
                )
                await s.execute(
                    text("INSERT OR IGNORE INTO game_players (game_id, user_id, at) VALUES (:g, :u, :t)"),
                    {"g": game_id, "u": uid, "t": now},
                )
                row = (
                    await s.execute(select(UserStat.games, UserStat.wins, UserStat.xp).where(UserStat.user_id == uid))
                ).one()
                totals[uid] = {"games": row[0], "wins": row[1], "xp": row[2] or 0}
            await s.commit()
        return totals

    async def link_game(self, game_id: str, user_ids: list[int]) -> None:
        async with self.session() as s:
            for uid in user_ids:
                await s.merge(GamePlayer(game_id=game_id, user_id=uid, at=time.time()))
            await s.commit()

    async def user_games(self, user_id: int, limit: int = 10) -> list[Game]:
        """The player's finished games, newest first (pruned games drop out on their own)."""
        async with self.session() as s:
            q = await s.execute(
                select(GameRow.payload)
                .join(GamePlayer, GamePlayer.game_id == GameRow.id)
                .where(GamePlayer.user_id == user_id, GameRow.status == "finished")
                .order_by(GamePlayer.at.desc())
                .limit(limit)
            )
            return [from_dict(json.loads(p)) for p in q.scalars()]

    async def save_card(self, user_id: int, file_id: str, caption: str) -> None:
        async with self.session() as s:
            await s.merge(LastCard(user_id=user_id, file_id=file_id, caption=caption[:1000]))
            await s.commit()

    async def last_card(self, user_id: int) -> LastCard | None:
        async with self.session() as s:
            return await s.get(LastCard, user_id)

    async def recent_games(self, chat_id: int, limit: int = 5) -> list[Game]:
        async with self.session() as s:
            q = await s.execute(
                select(GameRow.payload)
                .where(GameRow.chat_id == chat_id, GameRow.status == "finished")
                .order_by(GameRow.updated_at.desc())
                .limit(limit)
            )
            return [from_dict(json.loads(p)) for p in q.scalars()]

    async def games_for_user(self, user_id: int) -> list[Game]:
        found: list[Game] = []
        for game in await self.unfinished():
            if game.by_user(user_id):
                found.append(game)
        return found

    async def save(self, game: Game) -> None:
        async with self.session() as s:
            row = await s.get(GameRow, game.id)
            payload = json.dumps(to_dict(game), ensure_ascii=False)
            if row is None:
                s.add(
                    GameRow(
                        id=game.id,
                        chat_id=game.chat_id,
                        status=game.phase,
                        payload=payload,
                        version=game.version,
                    )
                )
            else:
                row.chat_id = game.chat_id
                row.status = game.phase
                row.payload = payload
                row.version = game.version
                row.updated_at = time.time()
            if game.phase == "finished" and game.players:
                await s.execute(
                    text("INSERT OR IGNORE INTO game_players (game_id, user_id, at) VALUES (:g, :u, :t)"),
                    [{"g": game.id, "u": p.user_id, "t": time.time()} for p in game.players if p.user_id > 0],
                )
            await s.commit()

    async def load(self, game_id: str) -> Game | None:
        async with self.session() as s:
            row = await s.get(GameRow, game_id)
            if not row:
                return None
            return from_dict(json.loads(row.payload))

    async def active_in_chat(self, chat_id: int) -> Game | None:
        async with self.session() as s:
            q = await s.execute(
                select(GameRow)
                .where(GameRow.chat_id == chat_id, GameRow.status != "finished")
                .order_by(GameRow.version.desc())
            )
            row = q.scalars().first()
            if not row:
                return None
            return from_dict(json.loads(row.payload))

    async def by_user_lobby_or_live(self, user_id: int) -> Game | None:
        async with self.session() as s:
            q = await s.execute(select(GameRow).where(GameRow.status != "finished"))
            for row in q.scalars():
                game = from_dict(json.loads(row.payload))
                if game.by_user(user_id):
                    return game
        return None

    async def unfinished(self) -> list[Game]:
        async with self.session() as s:
            q = await s.execute(select(GameRow).where(GameRow.status != "finished"))
            return [from_dict(json.loads(r.payload)) for r in q.scalars()]
