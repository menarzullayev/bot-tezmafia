from __future__ import annotations

import asyncio
import functools
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tezmafia.modules.game.domain.engine import Game, from_dict, to_dict
from tezmafia.shared.infrastructure.db_dialect import (
    _ACTIVE_USERS_SQL,
    _ddl_for,
    _game_players_backfill_sql,
    _json_text,
    _rowcount,
    _transient_lock,
    make_engine,
)
from tezmafia.shared.infrastructure.db_models import (
    Achievement,
    Activity,
    Base,
    ChatPref,
    Cosmetic,
    FairPlay,
    GamePlayer,
    GameRow,
    LastCard,
    PassProgress,
    QuestProgress,
    RecruiterHidden,
    ScheduleSub,
    SeasonStat,
    UserSource,
    UserStat,
    WeeklyStat,
)

log = logging.getLogger("tezmafia.db")


class StoreBase:
    def __init__(self, url: str) -> None:
        if url.startswith("sqlite"):
            Path("data").mkdir(exist_ok=True)
        self.engine = make_engine(url, echo=False)
        self.session = async_sessionmaker(self.engine, expire_on_commit=False)
        # Read-through cache for rankings; 0 disables it (tests), the running bot sets 60 s.
        self.cache_ttl = 0.0
        self._cache: dict[Any, tuple[float, Any]] = {}
        self._refreshing: dict[Any, asyncio.Task[Any]] = {}

    async def init(self) -> None:
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        # Each step is its own transaction: on PostgreSQL one failing ALTER would otherwise roll back create_all too.
        backfill_sql = _game_players_backfill_sql(self.engine.dialect.name)
        for ddl in (
            "ALTER TABLE stats ADD COLUMN coins INTEGER DEFAULT 0",
            "ALTER TABLE stats ADD COLUMN gems INTEGER DEFAULT 0",
            "ALTER TABLE stats ADD COLUMN inventory TEXT DEFAULT '{}'",
            "ALTER TABLE stats ADD COLUMN next_role VARCHAR(32) DEFAULT ''",
            "ALTER TABLE stats ADD COLUMN first_seen FLOAT",
            "ALTER TABLE stats ADD COLUMN vip_until FLOAT",
            "ALTER TABLE stats ADD COLUMN badge VARCHAR(16) DEFAULT ''",
            "ALTER TABLE stats ADD COLUMN badges TEXT DEFAULT '[]'",
            "ALTER TABLE stats ADD COLUMN xp INTEGER DEFAULT 0",
            "ALTER TABLE stats ADD COLUMN daily_last VARCHAR(10) DEFAULT ''",
            "ALTER TABLE stats ADD COLUMN daily_streak INTEGER DEFAULT 0",
            "ALTER TABLE cosmetics ADD COLUMN theme VARCHAR(16) DEFAULT ''",
            "ALTER TABLE games ADD COLUMN created_at FLOAT",
            "ALTER TABLE games ADD COLUMN updated_at FLOAT",
            "ALTER TABLE referrals ADD COLUMN rewarded_at FLOAT",
            # referrals paid before rewarded_at existed: count them from the day they were invited
            "UPDATE referrals SET rewarded_at = at WHERE rewarded = 1 AND rewarded_at IS NULL",
            "CREATE INDEX IF NOT EXISTS ix_referrals_rewarded_at ON referrals (rewarded_at) WHERE rewarded = 1",
            "CREATE INDEX IF NOT EXISTS ix_user_sources_at ON user_sources (at)",
            "CREATE INDEX IF NOT EXISTS ix_games_updated_at ON games (updated_at)",
            # Load test (1M users, 1M games): these turn full scans of the big tables into index lookups.
            "CREATE INDEX IF NOT EXISTS ix_games_active ON games (chat_id, version) WHERE status != 'finished'",
            "CREATE INDEX IF NOT EXISTS ix_stats_top ON stats (wins DESC, games DESC)",
            "CREATE INDEX IF NOT EXISTS ix_stats_daily ON stats (daily_last, daily_streak)",
            "CREATE INDEX IF NOT EXISTS ix_stats_first_seen ON stats (first_seen)",
            "CREATE INDEX IF NOT EXISTS ix_season_rank ON season_stats (season, chat_id, wins DESC, games DESC)",
            "CREATE INDEX IF NOT EXISTS ix_season_user ON season_stats (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_weekly_rank ON weekly_stats (week, points DESC, wins DESC, games)",
            "CREATE INDEX IF NOT EXISTS ix_weekly_user ON weekly_stats (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_activity_user ON activity (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_quest_user ON quest_progress (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_games_created_at ON games (created_at)",
            # games saved before updated_at existed predate game_players: link them once (index lookup, cheap)
            backfill_sql,
        ):
            async with self.engine.begin() as conn:
                try:
                    await conn.execute(text(_ddl_for(self.engine.dialect.name, ddl)))
                except Exception as e:
                    # Expected on an existing database (column or index already there): DEBUG. Anything else is
                    # a real failure and stays a WARNING.
                    message = str(e).lower()
                    expected = (
                        "duplicate column" in message or "already exists" in message or "duplicate key name" in message
                    )
                    level = log.debug if expected else log.warning
                    level("schema step not applied: %s (%s)", ddl[:80], type(e).__name__)
        if self.engine.dialect.name == "sqlite":
            async with self.engine.begin() as conn:
                await conn.execute(text("PRAGMA optimize"))

    async def optimize(self) -> None:
        """Refresh the query planner's statistics when SQLite thinks they are stale (cheap when they are not)."""
        if self.engine.dialect.name != "sqlite":
            return
        async with self.engine.begin() as conn:
            await conn.execute(text("PRAGMA optimize"))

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

    async def cached(self, key: Any, fn: Callable[[], Awaitable[Any]]) -> Any:
        if self.cache_ttl <= 0:
            return await fn()
        hit = self._cache.get(key)
        if hit is None:
            return await self._refresh(key, fn)
        if time.monotonic() - hit[0] >= self.cache_ttl and key not in self._refreshing:
            # Stale: answer with the old value now and recompute in the background, so no request waits on a
            # slow ranking query once it has been computed once.
            task = asyncio.create_task(self._refresh(key, fn))
            self._refreshing[key] = task
            task.add_done_callback(functools.partial(self._refreshed, key))
        return hit[1]

    def _refreshed(self, key: Any, task: asyncio.Task[Any]) -> None:
        self._refreshing.pop(key, None)
        if not task.cancelled() and task.exception() is not None:
            log.warning("background refresh of %r failed: %r", key, task.exception())  # the stale value stays

    async def _refresh(self, key: Any, fn: Callable[[], Awaitable[Any]]) -> Any:
        value = await fn()
        if len(self._cache) > 5000:
            self._cache.clear()
        self._cache[key] = (time.monotonic(), value)
        return value

    async def retry(self, fn: Callable[[], Awaitable[Any]], attempts: int = 3) -> Any:
        """Run one transaction again if SQLite was locked; a locked transaction has committed nothing."""
        for attempt in range(attempts):
            try:
                return await fn()
            except OperationalError as e:
                # SQLite: "database is locked"; MySQL: deadlock 1213; PostgreSQL: deadlock or serialization failure.
                # The transaction was rolled back, so running it again is safe.
                if not _transient_lock(e) or attempt == attempts - 1:
                    raise
                # Jittered: writers that collided must not retry at the same instant and collide again.
                await asyncio.sleep(0.5 * (attempt + 1) * (0.5 + secrets.randbelow(1000) / 1000))
        return None

    async def prune_activity(self, keep_days: int = 400) -> None:
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - keep_days * 86400))
        async with self.session() as s:
            await s.execute(delete(Activity).where(Activity.day < cutoff))
            await s.commit()

    async def prune_finished(self, older_than_days: float) -> int:
        """Delete finished games last touched before the cutoff (rows without a timestamp are kept)."""
        cutoff = time.time() - older_than_days * 86400
        total = 0
        while True:  # small batches, so a big prune never holds the write lock for long
            async with self.session() as s:
                ids = (
                    (
                        await s.execute(
                            select(GameRow.id)
                            .where(
                                GameRow.status == "finished",
                                GameRow.updated_at.is_not(None),
                                GameRow.updated_at < cutoff,
                            )
                            .limit(2000)
                        )
                    )
                    .scalars()
                    .all()
                )
                if not ids:
                    return total
                await s.execute(delete(GamePlayer).where(GamePlayer.game_id.in_(ids)))
                await s.execute(delete(GameRow).where(GameRow.id.in_(ids)))
                await s.commit()
            total += len(ids)
            await asyncio.sleep(0.05)

    async def delete_user(self, user_id: int) -> dict[str, int]:
        """Erase a user's data: stats/wallet row, private-chat language, and their name in finished games.

        Unfinished games are left alone; callers refuse deletion while the user is still playing.
        """
        scrubbed = 0
        async with self.session() as s:
            stats = await s.execute(delete(UserStat).where(UserStat.user_id == user_id))
            prefs = await s.execute(delete(ChatPref).where(ChatPref.chat_id == user_id))
            await s.execute(delete(Activity).where(Activity.user_id == user_id))
            await s.execute(delete(Achievement).where(Achievement.user_id == user_id))
            await s.execute(delete(QuestProgress).where(QuestProgress.user_id == user_id))
            await s.execute(delete(WeeklyStat).where(WeeklyStat.user_id == user_id))
            await s.execute(delete(LastCard).where(LastCard.user_id == user_id))
            await s.execute(delete(UserSource).where(UserSource.user_id == user_id))
            await s.execute(delete(RecruiterHidden).where(RecruiterHidden.user_id == user_id))
            game_ids = (
                (await s.execute(select(GamePlayer.game_id).where(GamePlayer.user_id == user_id))).scalars().all()
            )
            await s.execute(delete(GamePlayer).where(GamePlayer.user_id == user_id))
            await s.execute(delete(FairPlay).where(FairPlay.user_id == user_id))
            await s.execute(delete(Cosmetic).where(Cosmetic.user_id == user_id))
            await s.execute(delete(PassProgress).where(PassProgress.user_id == user_id))
            # chat_bans stay: a moderation record must not be erasable by the banned user.
            await s.execute(delete(ScheduleSub).where(ScheduleSub.user_id == user_id))
            await s.execute(delete(SeasonStat).where(SeasonStat.user_id == user_id))
            # Only the user's own games (game_players), 200 at a time: memory stays flat at any database size.
            for i in range(0, len(game_ids), 200):
                rows = (
                    (
                        await s.execute(
                            select(GameRow).where(GameRow.id.in_(game_ids[i : i + 200]), GameRow.status == "finished")
                        )
                    )
                    .scalars()
                    .all()
                )
                for row in rows:
                    data = json.loads(row.payload)
                    touched = False
                    for player in data.get("players", []):
                        if player.get("user_id") == user_id and (
                            player.get("first_name") != "—" or player.get("username")
                        ):
                            player["first_name"] = "—"
                            player["username"] = None
                            touched = True
                    if touched:
                        row.payload = json.dumps(data, ensure_ascii=False)
                        scrubbed += 1
            await s.commit()
        return {"stats": _rowcount(stats) or 0, "prefs": _rowcount(prefs) or 0, "games": scrubbed}

    async def touch_activity(self, day: str, user_id: int, channel: str) -> None:
        async with self.session() as s:
            await s.execute(
                text("INSERT OR IGNORE INTO activity (day, user_id, channel) VALUES (:d, :u, :c)"),
                {"d": day, "u": user_id, "c": channel},
            )
            await s.commit()

    async def active_users(self, since_day: str, channel: str | None = None) -> int:
        """Distinct users active on or after since_day (YYYY-MM-DD), optionally in one channel."""
        # Pinned to the (day, user_id, channel) primary key: with ix_activity_user the planner scanned all
        # 8M rows of the load-test database (33 s) instead of the date range (0.7 s).
        sql = _ACTIVE_USERS_SQL.get(self.engine.dialect.name, _ACTIVE_USERS_SQL["other"])
        if channel:
            sql += " AND channel = :c"
        async with self.session() as s:
            return cast(int, (await s.execute(text(sql), {"d": since_day, "c": channel})).scalar_one())

    async def report_since(self, since: float) -> dict[str, int]:
        """Counters for the owner's daily report."""
        recent = (GameRow.status == "finished", GameRow.updated_at >= since)
        async with self.session() as s:
            total, played, chats = (
                await s.execute(
                    select(
                        func.count(),
                        func.count(_json_text(self.engine.dialect.name, GameRow.payload, "winner")),
                        func.count(func.distinct(GameRow.chat_id)),
                    ).where(*recent)
                )
            ).one()
            players = (
                await s.execute(
                    select(func.count(func.distinct(GamePlayer.user_id)))
                    .join(GameRow, GameRow.id == GamePlayer.game_id)
                    .where(*recent)
                )
            ).scalar_one()
            live = (
                await s.execute(select(func.count()).select_from(GameRow).where(GameRow.status != "finished"))
            ).scalar_one()
            new_users = (
                await s.execute(select(func.count()).select_from(UserStat).where(UserStat.first_seen >= since))
            ).scalar_one()
            users = (await s.execute(select(func.count()).select_from(UserStat))).scalar_one()
        return {
            "games": played,
            "cancelled": total - played,
            "chats": chats,
            "players": players,
            "new_users": new_users,
            "users": users,
            "live": live,
        }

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

    async def _ensure(self, s: AsyncSession, user_id: int, name: str) -> None:
        await s.execute(
            text(
                "INSERT OR IGNORE INTO stats (user_id, name, games, wins, coins, gems, inventory, next_role, "
                "first_seen, badge, badges, xp, daily_last, daily_streak) VALUES "
                "(:u, :n, 0, 0, 0, 0, '{}', '', :t, '', '[]', 0, '', 0)"
            ),
            {"u": user_id, "n": name[:128], "t": time.time()},
        )

    async def _add_badge(self, s: AsyncSession, user_id: int, key: str, emoji: str) -> None:
        """Own a special badge; it is worn at once only when the user wears nothing."""
        row = (
            await s.execute(text("SELECT badges, badge FROM stats WHERE user_id = :u"), {"u": user_id})
        ).one_or_none()
        if row is None:
            return
        owned = json.loads(row[0] or "[]")
        if key not in owned:
            owned.append(key)
        await s.execute(
            text("UPDATE stats SET badges = :b, badge = :w WHERE user_id = :u"),
            {"b": json.dumps(owned), "w": row[1] or emoji, "u": user_id},
        )

    async def get_stat(self, user_id: int) -> tuple[str, int, int]:
        acc = await self.get_account(user_id)
        return (acc["name"], acc["games"], acc["wins"])

    async def get_account(self, user_id: int) -> dict[str, Any]:
        async with self.session() as s:
            row = await s.get(UserStat, user_id)
            if not row:
                return {
                    "name": "",
                    "games": 0,
                    "wins": 0,
                    "coins": 0,
                    "gems": 0,
                    "inventory": {},
                    "next_role": "",
                    "vip_until": None,
                    "badge": "",
                    "xp": 0,
                }
            try:
                inv = json.loads(row.inventory or "{}")
            except json.JSONDecodeError:
                inv = {}
            if not isinstance(inv, dict):
                inv = {}
            return {
                "name": row.name,
                "games": row.games,
                "wins": row.wins,
                "coins": row.coins or 0,
                "gems": row.gems or 0,
                "inventory": {str(k): int(v) for k, v in inv.items() if int(v) > 0},
                "next_role": row.next_role or "",
                "vip_until": row.vip_until if row.vip_until and row.vip_until > time.time() else None,
                "badge": row.badge or "",
                "xp": row.xp or 0,
            }
