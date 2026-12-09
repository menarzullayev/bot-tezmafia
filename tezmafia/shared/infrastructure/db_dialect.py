from __future__ import annotations

import logging
import re
from typing import Any, cast

from sqlalchemy import JSON, event, func
from sqlalchemy import cast as sa_cast
from sqlalchemy.engine import CursorResult, Result
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from tezmafia.shared.infrastructure.db_models import UserStat

log = logging.getLogger("tezmafia.db")


def _rowcount(result: Result[Any]) -> int:
    """DML row count: the runtime object is a CursorResult, which SQLAlchemy's Result type does not expose."""
    return cast(CursorResult[Any], result).rowcount


async def _stat(s: AsyncSession, user_id: int) -> UserStat:
    row = await s.get(UserStat, user_id)
    if row is None:
        raise RuntimeError(f"stats row missing for user {user_id}")
    return row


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
        " SELECT COUNT(*), COALESCE(SUM(CASE WHEN night >= 1 OR winner IS NOT NULL THEN 1 ELSE 0 END), 0),"
        " COUNT(winner),"
        " (SELECT COUNT(*) FROM (SELECT chat_id FROM w WHERE winner IS NOT NULL"
        " GROUP BY chat_id HAVING COUNT(*) >= 2) AS t) FROM w"
    ),
    "postgresql": (
        "WITH w AS MATERIALIZED (SELECT chat_id, CAST((CAST(payload AS JSON) ->> 'night_no') AS INTEGER) AS night,"
        " (CAST(payload AS JSON) ->> 'winner') AS winner FROM games"
        " WHERE created_at >= :a AND created_at < :b)"
        " SELECT COUNT(*), COALESCE(SUM(CASE WHEN night >= 1 OR winner IS NOT NULL THEN 1 ELSE 0 END), 0),"
        " COUNT(winner),"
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
