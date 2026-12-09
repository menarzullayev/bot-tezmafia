from __future__ import annotations

import asyncio
import functools
import json
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, cast

from sqlalchemy import JSON, BigInteger, Float, Integer, String, Text, delete, event, func, select, text
from sqlalchemy import cast as sa_cast
from sqlalchemy.engine import CursorResult, Result
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tezmafia.modules.game.domain.engine import Game, from_dict, to_dict
from tezmafia.modules.retention.domain.retention import RefTier
from tezmafia.modules.shop.domain.shop import (
    BADGES,
    ITEMS,
    PLAY_COINS,
    ROLE_TICKET_COST,
    SPECIAL_BADGES,
    VIP_BADGE,
    VIP_COIN_BONUS,
    WIN_COINS,
    WIN_GEMS,
    empty_flags,
)

log = logging.getLogger(__name__)


def _rowcount(result: Result[Any]) -> int:
    """DML row count: the runtime object is a CursorResult, which SQLAlchemy's Result type does not expose."""
    return cast(CursorResult[Any], result).rowcount


async def _stat(s: AsyncSession, user_id: int) -> UserStat:
    row = await s.get(UserStat, user_id)
    if row is None:
        raise RuntimeError(f"stats row missing for user {user_id}")
    return row


class Base(DeclarativeBase):
    pass


class GameRow(Base):
    __tablename__ = "games"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    payload: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float | None] = mapped_column(Float(precision=53), default=time.time, nullable=True)
    updated_at: Mapped[float | None] = mapped_column(Float(precision=53), default=time.time, nullable=True, index=True)


class UserStat(Base):
    __tablename__ = "stats"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    games: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    coins: Mapped[int] = mapped_column(Integer, default=0)
    gems: Mapped[int] = mapped_column(Integer, default=0)
    inventory: Mapped[str] = mapped_column(Text, default="{}")
    next_role: Mapped[str] = mapped_column(String(32), default="")
    first_seen: Mapped[float | None] = mapped_column(Float(precision=53), default=time.time, nullable=True)
    vip_until: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)
    badge: Mapped[str] = mapped_column(String(16), default="")
    badges: Mapped[str] = mapped_column(Text, default="[]")
    xp: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    daily_last: Mapped[str] = mapped_column(String(10), default="", server_default="")
    daily_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class GamePlayer(Base):
    """Who played which finished game, so a player's own games are found without scanning payloads."""

    __tablename__ = "game_players"

    game_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time, index=True)


class FairPlay(Base):
    __tablename__ = "fair_play"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    score: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    afk: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ChatBan(Base):
    """Bot-level ban: the user cannot join TezMafia games in that chat (no Telegram restriction)."""

    __tablename__ = "chat_bans"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    by: Mapped[int] = mapped_column(BigInteger, default=0)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class GroupFounder(Base):
    """Who first added the bot to a group, and whether the founder reward was paid."""

    __tablename__ = "group_founders"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    added_at: Mapped[float] = mapped_column(Float(precision=53), default=time.time, index=True)
    rewarded_at: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)


class PassProgress(Base):
    """Season pass: XP earned in a month, whether the paid track is bought, and rewards taken."""

    __tablename__ = "pass_progress"

    season: Mapped[str] = mapped_column(String(7), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    xp: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    premium: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    claimed: Mapped[str] = mapped_column(Text, default="[]", server_default=text("('[]')"))


class ChatPremium(Base):
    __tablename__ = "chat_premium"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    until: Mapped[float] = mapped_column(Float(precision=53), default=0)
    payer: Mapped[int] = mapped_column(BigInteger, default=0, index=True)
    title: Mapped[str] = mapped_column(String(128), default="")


class Cosmetic(Base):
    """Owned role-card skins and the one in use."""

    __tablename__ = "cosmetics"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    skin: Mapped[str] = mapped_column(String(16), default="", server_default="")
    skins: Mapped[str] = mapped_column(Text, default="[]", server_default=text("('[]')"))
    theme: Mapped[str] = mapped_column(
        String(16), default="", server_default=""
    )  # Mini App design theme ("" = dossier)


class Clan(Base):
    __tablename__ = "clans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32))
    name_key: Mapped[str] = mapped_column(String(32), unique=True)
    owner_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class ClanMember(Base):
    __tablename__ = "clan_members"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    clan_id: Mapped[int] = mapped_column(Integer, index=True)
    joined_at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class WeeklyStat(Base):
    __tablename__ = "weekly_stats"

    week: Mapped[str] = mapped_column(String(8), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    games: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    wins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    points: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class TournamentAward(Base):
    __tablename__ = "tournament_awards"

    week: Mapped[str] = mapped_column(String(8), primary_key=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class LastCard(Base):
    """The player's latest result card (Telegram file id) for inline sharing."""

    __tablename__ = "last_cards"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_id: Mapped[str] = mapped_column(String(256))
    caption: Mapped[str] = mapped_column(Text, default="")


class QuestProgress(Base):
    __tablename__ = "quest_progress"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    done: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Referral(Base):
    __tablename__ = "referrals"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    referrer_id: Mapped[int] = mapped_column(BigInteger, index=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)
    rewarded: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # when the referral became "qualified" (paid out); NULL for unpaid rows. Drives the monthly recruiters ranking.
    rewarded_at: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)


class ReferralTier(Base):
    """A tier bonus already paid to an inviter; the primary key makes each tier pay once."""

    __tablename__ = "referral_tiers"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tier: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class RecruiterHidden(Base):
    """Users who opted out of the recruiters leaderboard (and so out of its prizes)."""

    __tablename__ = "recruiter_hidden"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class RecruiterAward(Base):
    __tablename__ = "recruiter_awards"

    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class UserSource(Base):
    """Where a user first came from: the normalized deep-link payload of their first /start."""

    __tablename__ = "user_sources"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class Schedule(Base):
    __tablename__ = "schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    at: Mapped[float] = mapped_column(Float)
    created_by: Mapped[int] = mapped_column(BigInteger)
    creator_name: Mapped[str] = mapped_column(String(128), default="")
    state: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")


class ScheduleSub(Base):
    __tablename__ = "schedule_subs"

    schedule_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class SeasonStat(Base):
    """Monthly ranking rows; chat_id 0 is the global ladder, other ids are per-group ladders."""

    __tablename__ = "season_stats"

    season: Mapped[str] = mapped_column(String(7), primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    games: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    wins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Achievement(Base):
    __tablename__ = "achievements"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class Payment(Base):
    """Telegram Stars ledger. charge_id is Telegram's id, so a replayed update is never credited twice."""

    __tablename__ = "payments"

    charge_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    product: Mapped[str] = mapped_column(String(16))
    stars: Mapped[int] = mapped_column(Integer)
    coins: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float] = mapped_column(Float(precision=53), default=time.time, index=True)
    refunded_at: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)


class Activity(Base):
    """One row per user, day and channel ("dm" / "group"): the bot's own DAU/MAU source."""

    __tablename__ = "activity"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel: Mapped[str] = mapped_column(String(8), primary_key=True)


class ChatSettings(Base):
    """Per-group /config choices as JSON; missing keys fall back to the bot-wide defaults."""

    __tablename__ = "chat_settings"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    data: Mapped[str] = mapped_column(Text, default="{}")


class ChatPref(Base):
    __tablename__ = "prefs"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    lang: Mapped[str] = mapped_column(String(8), default="uz")


def _sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
    # busy_timeout makes a writer wait for another chat's write instead of failing with "database is locked".
    # No WAL: the file is shared between Windows and Linux boots on NTFS, and a plain file copy must stay a backup.
    cur = dbapi_conn.cursor()
    # 30 s: a burst of game-end writes from many groups must queue, not fail (load test: 5 s lost stats at 100 groups).
    for pragma in ("busy_timeout=30000", "foreign_keys=ON"):
        cur.execute(f"PRAGMA {pragma}")
    cur.close()


def _portable_sql(dialect: str, statement: str) -> str:
    """Spell SQLite-only syntax for the dialect (0008.43); SQLite statements pass unchanged."""
    if dialect == "sqlite":
        return statement
    if "INSERT OR IGNORE" in statement:
        if dialect == "mysql":
            statement = statement.replace("INSERT OR IGNORE", "INSERT IGNORE", 1)
        else:
            statement = (
                statement.replace("INSERT OR IGNORE", "INSERT", 1).rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
            )
    if dialect == "mysql" and statement.lstrip().startswith("INSERT") and "achievements" in statement:
        statement = re.sub(r"(?<![`\w])key(?![`\w])", "`key`", statement)  # `key` is a reserved word in MySQL
    if dialect == "mysql":
        # MySQL's upsert has no conflict target; the assignments after DO UPDATE SET carry over unchanged.
        statement = re.sub(r"ON CONFLICT\([^)]*\) DO UPDATE SET", "ON DUPLICATE KEY UPDATE", statement)
    # SQLite's max()/min() take several arguments as scalars; PostgreSQL and MySQL need GREATEST/LEAST.
    statement = statement.replace("MAX(0, ", "GREATEST(0, ").replace("MIN(100, ", "LEAST(100, ")
    return statement


def _rewrite_insert_ignore(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, many: bool) -> Any:
    return _portable_sql(conn.dialect.name, statement), parameters


def _json_text(dialect: str, column: Any, key: str) -> Any:
    """payload[key] as text for an ORM expression (0008.43); SQLite keeps json_extract."""
    if dialect == "mysql":
        return func.nullif(func.json_unquote(func.json_extract(column, f"$.{key}")), "null")
    if dialect == "postgresql":
        return sa_cast(column, JSON)[key].as_string()
    return func.json_extract(column, f"$.{key}")


_WINDOW_SQL = {
    # SQLite: the original statement text, unchanged.
    "sqlite": (
        "WITH w AS MATERIALIZED (SELECT chat_id, json_extract(payload, '$.night_no') AS night,"
        " json_extract(payload, '$.winner') AS winner FROM games"
        " WHERE created_at >= :a AND created_at < :b)"
        " SELECT COUNT(*), COALESCE(SUM(night >= 1 OR winner IS NOT NULL), 0), COUNT(winner),"
        " (SELECT COUNT(*) FROM (SELECT chat_id FROM w WHERE winner IS NOT NULL"
        " GROUP BY chat_id HAVING COUNT(*) >= 2)) FROM w"
    ),
    "mysql": (
        "WITH w AS (SELECT chat_id, CAST(JSON_UNQUOTE(JSON_EXTRACT(payload, '$.night_no')) AS SIGNED) AS night,"
        " NULLIF(JSON_UNQUOTE(JSON_EXTRACT(payload, '$.winner')), 'null') AS winner FROM games"
        " WHERE created_at >= :a AND created_at < :b)"
        " SELECT COUNT(*), COALESCE(SUM(CASE WHEN night >= 1 OR winner IS NOT NULL THEN 1 ELSE 0 END), 0), COUNT(winner),"
        " (SELECT COUNT(*) FROM (SELECT chat_id FROM w WHERE winner IS NOT NULL"
        " GROUP BY chat_id HAVING COUNT(*) >= 2) AS t) FROM w"
    ),
    "postgresql": (
        "WITH w AS MATERIALIZED (SELECT chat_id, CAST((CAST(payload AS JSON) ->> 'night_no') AS INTEGER) AS night,"
        " (CAST(payload AS JSON) ->> 'winner') AS winner FROM games"
        " WHERE created_at >= :a AND created_at < :b)"
        " SELECT COUNT(*), COALESCE(SUM(CASE WHEN night >= 1 OR winner IS NOT NULL THEN 1 ELSE 0 END), 0), COUNT(winner),"
        " (SELECT COUNT(*) FROM (SELECT chat_id FROM w WHERE winner IS NOT NULL"
        " GROUP BY chat_id HAVING COUNT(*) >= 2)) FROM w"
    ),
}


def _window_sql(dialect: str) -> str:
    """The one-pass figures over a time window, spelled per dialect (0008.43)."""
    return _WINDOW_SQL.get(dialect, _WINDOW_SQL["sqlite"])


def _game_players_backfill_sql(dialect: str) -> str:
    """Link games saved before updated_at existed to their players (0008.43); the SELECT is spelled per dialect."""
    head = "INSERT OR IGNORE INTO game_players (game_id, user_id, at) "
    if dialect == "sqlite":
        select = "SELECT g.id, json_extract(j.value, '$.user_id'), 0 FROM games g, json_each(g.payload, '$.players') j"
    elif dialect == "mysql":
        select = (
            "SELECT g.id, j.user_id, 0 FROM games g,"
            " JSON_TABLE(g.payload, '$.players[*]' COLUMNS (user_id BIGINT PATH '$.user_id')) AS j"
        )
    else:
        select = (
            "SELECT g.id, CAST(j.value ->> 'user_id' AS BIGINT), 0 FROM games g,"
            " json_array_elements((CAST(g.payload AS JSON) -> 'players')) AS j(value)"
        )
    return head + select + " WHERE g.updated_at IS NULL AND g.status = 'finished'"


_ACTIVE_USERS_SQL = {
    "sqlite": "SELECT COUNT(DISTINCT user_id) FROM activity INDEXED BY sqlite_autoindex_activity_1 WHERE day >= :d",
    "other": "SELECT COUNT(DISTINCT user_id) FROM activity WHERE day >= :d",
}


def _ddl_for(dialect: str, ddl: str) -> str:
    """Spell a CREATE INDEX for the dialect (0008.43). MySQL has no IF NOT EXISTS for indexes (an existing index
    raises and is skipped by the caller) and no partial indexes: the plain index on the same columns is used
    (shortcut: the partial index is larger than needed on MySQL, a generated column would restore it)."""
    if dialect == "mysql" and " FLOAT" in ddl:
        # MySQL FLOAT is single precision (about 7 digits): unix timestamps lose an hour (0008.43)
        ddl = ddl.replace(" FLOAT", " DOUBLE")
    if dialect != "mysql" or not ddl.startswith("CREATE INDEX"):
        return ddl
    ddl = ddl.replace("CREATE INDEX IF NOT EXISTS", "CREATE INDEX", 1)
    return ddl.split(" WHERE ", 1)[0]


def make_engine(url: str, **kwargs: Any) -> AsyncEngine:
    """The engine every database user gets: SQLite pragmas and the per-dialect SQL rewrite (0008.43).

    Store and the test fixtures (tests/db_fixtures.py) both use it, so the rewrite lives in one place.
    """
    engine = create_async_engine(url, **kwargs)
    if url.startswith("sqlite"):
        event.listen(engine.sync_engine, "connect", _sqlite_pragmas)
    event.listen(engine.sync_engine, "before_cursor_execute", _rewrite_insert_ignore, retval=True)
    return engine


def _transient_lock(error: BaseException) -> bool:
    message = str(error)
    return any(part in message for part in ("locked", "Deadlock found", "deadlock detected", "could not serialize"))


class Store:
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
                "INSERT OR IGNORE INTO stats (user_id, name, games, wins, coins, gems, inventory, next_role, first_seen,"
                " badge, badges, xp, daily_last, daily_streak) VALUES (:u, :n, 0, 0, 0, 0, '{}', '', :t, '', '[]', 0, '', 0)"
            ),
            {"u": user_id, "n": name[:128], "t": time.time()},
        )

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
                        "UPDATE stats SET name = :n, games = games + 1, wins = wins + :w, coins = COALESCE(coins, 0) + :c,"
                        " gems = COALESCE(gems, 0) + :g, xp = COALESCE(xp, 0) + :x WHERE user_id = :u"
                    ),
                    {**p, "c": coins, "g": WIN_GEMS if won and tier == "full" else 0, "x": xp},
                )
                for scope in {0, chat_id} if tier == "full" else ():
                    await s.execute(
                        text(
                            "INSERT INTO season_stats (season, chat_id, user_id, name, games, wins) VALUES (:s, :c, :u, :n, 1, :w)"
                            " ON CONFLICT(season, chat_id, user_id) DO UPDATE SET name = :n, games = season_stats.games + 1, wins = season_stats.wins + :w"
                        ),
                        {**p, "s": season, "c": scope},
                    )
                if tier == "full":  # no weekly tournament points with bots at the table
                    await s.execute(
                        text(
                            "INSERT INTO weekly_stats (week, user_id, name, games, wins, points)"
                            " VALUES (:k, :u, :n, 1, :w, :pt) ON CONFLICT(week, user_id) DO UPDATE SET name = :n,"
                            " games = weekly_stats.games + 1, wins = weekly_stats.wins + :w, points = weekly_stats.points + :pt"
                        ),
                        {**p, "k": week, "pt": 1 + 3 * w},
                    )
                from tezmafia.modules.season_pass.domain.season_pass import active as pass_active

                if pass_active(season):
                    await s.execute(
                        text(
                            "INSERT INTO pass_progress (season, user_id, xp, premium, claimed) VALUES (:s, :u, :x, 0, '[]')"
                            " ON CONFLICT(season, user_id) DO UPDATE SET xp = pass_progress.xp + :x"
                        ),
                        {"s": season, "u": uid, "x": xp},
                    )
                delta = -penalty if afk else bonus
                await s.execute(
                    text(
                        "INSERT INTO fair_play (user_id, score, afk) VALUES (:u, MAX(0, MIN(100, 100 + :d)), :a)"
                        " ON CONFLICT(user_id) DO UPDATE SET score = MAX(0, MIN(100, COALESCE(fair_play.score, 100) + :d)),"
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

    # --- retention: daily bonus, quests, referrals, schedules -------------------------------

    async def add_xp(self, user_id: int, xp: int) -> None:
        async with self.session() as s:
            await s.execute(
                text("UPDATE stats SET xp = COALESCE(xp, 0) + :x WHERE user_id = :u"), {"x": xp, "u": user_id}
            )
            await s.commit()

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
                        "UPDATE stats SET coins = COALESCE(coins, 0) + :c, gems = COALESCE(gems, 0) + :g WHERE user_id = :u"
                    ),
                    {"c": tier.coins, "g": tier.gems, "u": referrer_id},
                )
                if tier.badge:
                    await self._add_badge(s, referrer_id, tier.badge, SPECIAL_BADGES[tier.badge][0])
                paid.append(tier)
            await s.commit()
        return paid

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
                    "SELECT u.source, COUNT(*) AS new_users, COALESCE(SUM(CASE WHEN COALESCE(st.games, 0) >= 1 THEN 1 ELSE 0 END), 0),"
                    " COALESCE(SUM(CASE WHEN EXISTS(SELECT 1 FROM weekly_stats w WHERE w.user_id = u.user_id) THEN 1 ELSE 0 END), 0)"
                    " FROM user_sources u LEFT JOIN stats st ON st.user_id = u.user_id"
                    " WHERE u.at >= :a AND u.at < :b GROUP BY u.source ORDER BY new_users DESC, u.source LIMIT :l"
                ),
                {"a": since, "b": until, "l": limit},
            )
            return [{"source": r[0], "new": int(r[1]), "played": int(r[2]), "full": int(r[3])} for r in q.all()]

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

    # --- community: chronicle, fair play, bans, group stats ------------------------------------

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

    # --- season pass ---------------------------------------------------------------------------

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

    # --- group premium -------------------------------------------------------------------------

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

    # --- cosmetics: role-card skins -----------------------------------------------------------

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

    # --- growth: founders and the funnel ------------------------------------------------------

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

    # --- social: cards, clans, weekly tournament -----------------------------------------------

    async def save_card(self, user_id: int, file_id: str, caption: str) -> None:
        async with self.session() as s:
            await s.merge(LastCard(user_id=user_id, file_id=file_id, caption=caption[:1000]))
            await s.commit()

    async def last_card(self, user_id: int) -> LastCard | None:
        async with self.session() as s:
            return await s.get(LastCard, user_id)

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

    async def bump_week(self, week: str, user_id: int, name: str, won: bool, pts: int) -> None:
        async with self.session() as s:
            await s.execute(
                text(
                    "INSERT INTO weekly_stats (week, user_id, name, games, wins, points) VALUES (:w, :u, :n, 1, :x, :p)"
                    " ON CONFLICT(week, user_id) DO UPDATE SET name = :n, games = weekly_stats.games + 1, wins = weekly_stats.wins + :x,"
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
                    "UPDATE stats SET name = CASE WHEN :n != '' THEN :n ELSE name END, coins = MAX(0, COALESCE(coins, 0) + :c),"
                    " gems = MAX(0, COALESCE(gems, 0) + :g) WHERE user_id = :u"
                ),
                {"n": name[:128], "c": coins, "g": gems, "u": user_id},
            )
            await s.commit()

    # --- Telegram Stars -------------------------------------------------------------------------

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

    # --- Gem cosmetics --------------------------------------------------------------------------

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

    async def bump_season(self, season: str, chat_id: int, user_id: int, name: str, won: bool) -> None:
        async with self.session() as s:
            for scope in {0, chat_id}:
                await s.execute(
                    text(
                        "INSERT INTO season_stats (season, chat_id, user_id, name, games, wins) VALUES (:s, :c, :u, :n, 1, :w)"
                        " ON CONFLICT(season, chat_id, user_id) DO UPDATE SET name = :n, games = season_stats.games + 1, wins = season_stats.wins + :w"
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

    async def recent_games(self, chat_id: int, limit: int = 5) -> list[Game]:
        async with self.session() as s:
            q = await s.execute(
                select(GameRow.payload)
                .where(GameRow.chat_id == chat_id, GameRow.status == "finished")
                .order_by(GameRow.updated_at.desc())
                .limit(limit)
            )
            return [from_dict(json.loads(p)) for p in q.scalars()]

    async def top_stats(self, limit: int = 10) -> list[tuple[str, int, int]]:
        async with self.session() as s:
            q = await s.execute(select(UserStat).order_by(UserStat.wins.desc(), UserStat.games.desc()).limit(limit))
            return [(r.name or str(r.user_id), r.games, r.wins) for r in q.scalars()]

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

    async def games_for_user(self, user_id: int) -> list[Game]:
        found: list[Game] = []
        for game in await self.unfinished():
            if game.by_user(user_id):
                found.append(game)
        return found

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
