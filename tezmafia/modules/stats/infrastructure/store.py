from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy import func, select, text

from tezmafia.shared.infrastructure.db_dialect import _json_text, _rowcount, _window_sql
from tezmafia.shared.infrastructure.db_models import GameRow, GroupFounder, SeasonStat, UserStat, WeeklyStat
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class StatsStore(StoreBase):
    async def group_stats(self, chat_id: int, season: str) -> dict[str, Any]:
        async with self.session() as s:
            winner = _json_text(self.engine.dialect.name, GameRow.payload, "winner")
            winners = await s.execute(
                select(winner, func.count())
                .where(GameRow.chat_id == chat_id, GameRow.status == "finished")
                .group_by(winner)
            )
            results = {str(w): int(n) for w, n in winners.all() if w}
            players = (
                await s.execute(
                    select(func.count())
                    .select_from(SeasonStat)
                    .where(SeasonStat.chat_id == chat_id, SeasonStat.season == season)
                )
            ).scalar_one()
        return {
            "games": sum(results.values()),
            "results": sorted(results.items(), key=lambda kv: -kv[1]),
            "players": int(players),
            "top": await self.season_top(season, chat_id=chat_id, limit=5),
        }

    async def funnel(self, since: float, until: float | None = None) -> dict[str, int]:
        """Bot added → lobby → started → finished → played again, for games created in the window."""
        until = until or time.time()
        async with self.session() as s:
            added = (
                await s.execute(
                    select(func.count())
                    .select_from(GroupFounder)
                    .where(GroupFounder.added_at >= since, GroupFounder.added_at < until)
                )
            ).scalar_one()
            # One pass over the window: each payload's JSON is parsed once (MATERIALIZED), not once per figure.
            lobbies, started, finished, repeat = (
                await s.execute(
                    text(_window_sql(self.engine.dialect.name)),
                    {"a": since, "b": until},
                )
            ).one()
        return {"added": added, "lobbies": lobbies, "started": int(started), "finished": finished, "repeat": repeat}

    async def week_players(self, week: str) -> int:
        async with self.session() as s:
            return (
                await s.execute(select(func.count()).select_from(WeeklyStat).where(WeeklyStat.week == week))
            ).scalar_one()

    async def bump_week(self, week: str, user_id: int, name: str, won: bool, pts: int) -> None:
        async with self.session() as s:
            await s.execute(
                text(
                    "INSERT INTO weekly_stats (week, user_id, name, games, wins, points) VALUES (:w, :u, :n, 1, :x, :p)"
                    " ON CONFLICT(week, user_id) DO UPDATE SET name = :n, games = weekly_stats.games + 1, wins = "
                    "weekly_stats.wins + :x,"
                    " points = weekly_stats.points + :p"
                ),
                {"w": week, "u": user_id, "n": name[:128], "x": 1 if won else 0, "p": pts},
            )
            await s.commit()

    async def week_top(self, week: str, limit: int = 10) -> list[tuple[int, str, int]]:
        """(user_id, name, points) best first; ties go to more wins, then fewer games."""
        async with self.session() as s:
            q = await s.execute(
                select(WeeklyStat.user_id, WeeklyStat.name, WeeklyStat.points)
                .where(WeeklyStat.week == week)
                .order_by(WeeklyStat.points.desc(), WeeklyStat.wins.desc(), WeeklyStat.games)
                .limit(limit)
            )
            return [(r[0], r[1], r[2]) for r in q.all()]

    async def claim_tournament(self, week: str) -> bool:
        """True only the first time a week's prizes are handed out."""
        async with self.session() as s:
            res = await s.execute(
                text("INSERT OR IGNORE INTO tournament_awards (week, at) VALUES (:w, :t)"),
                {"w": week, "t": time.time()},
            )
            await s.commit()
            return bool(_rowcount(res))

    async def bump_season(self, season: str, chat_id: int, user_id: int, name: str, won: bool) -> None:
        async with self.session() as s:
            for scope in {0, chat_id}:
                await s.execute(
                    text(
                        "INSERT INTO season_stats (season, chat_id, user_id, name, games, wins) VALUES (:s, :c, :u, "
                        ":n, 1, :w)"
                        " ON CONFLICT(season, chat_id, user_id) DO UPDATE SET name = :n, games = season_stats.games "
                        "+ 1, wins = season_stats.wins + :w"
                    ),
                    {"s": season, "c": scope, "u": user_id, "n": name[:128], "w": 1 if won else 0},
                )
            await s.commit()

    async def season_top(self, season: str, chat_id: int = 0, limit: int = 10) -> list[tuple[str, int, int]]:
        async with self.session() as s:
            q = await s.execute(
                select(SeasonStat)
                .where(SeasonStat.season == season, SeasonStat.chat_id == chat_id)
                .order_by(SeasonStat.wins.desc(), SeasonStat.games.desc())
                .limit(limit)
            )
            return [(r.name or str(r.user_id), r.games, r.wins) for r in q.scalars()]

    async def top_stats(self, limit: int = 10) -> list[tuple[str, int, int]]:
        async with self.session() as s:
            q = await s.execute(select(UserStat).order_by(UserStat.wins.desc(), UserStat.games.desc()).limit(limit))
            return [(r.name or str(r.user_id), r.games, r.wins) for r in q.scalars()]
