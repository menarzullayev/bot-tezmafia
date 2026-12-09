"""Per-dialect spelling of SQLite-only syntax (decision 0008.43); SQLite statements pass unchanged."""

import pytest

from tezmafia.shared.infrastructure.db_dialect import _portable_sql

UPSERT = (
    "INSERT INTO weekly_stats (week, user_id) VALUES (:k, :u) "
    "ON CONFLICT(week, user_id) DO UPDATE SET games = games + 1"
)
UPSERT_MYSQL = "INSERT INTO weekly_stats (week, user_id) VALUES (:k, :u) ON DUPLICATE KEY UPDATE games = games + 1"


@pytest.mark.parametrize("dialect", ["sqlite"])
def test_sqlite_statement_is_unchanged(dialect: str) -> None:
    sql = "INSERT OR IGNORE INTO stats (user_id) VALUES (:u)"
    assert _portable_sql(dialect, sql) == sql


def test_mysql_uses_insert_ignore() -> None:
    assert _portable_sql("mysql", "INSERT OR IGNORE INTO stats (user_id) VALUES (:u)") == (
        "INSERT IGNORE INTO stats (user_id) VALUES (:u)"
    )


def test_postgresql_adds_on_conflict_do_nothing() -> None:
    assert _portable_sql("postgresql", "INSERT OR IGNORE INTO stats (user_id) VALUES (:u);") == (
        "INSERT INTO stats (user_id) VALUES (:u) ON CONFLICT DO NOTHING"
    )


def test_statement_without_insert_or_ignore_is_unchanged() -> None:
    sql = "UPDATE stats SET games = games + 1 WHERE user_id = :u"
    assert _portable_sql("postgresql", sql) == sql
    assert _portable_sql("mysql", sql) == sql


def test_mysql_upsert_uses_on_duplicate_key_update() -> None:
    assert _portable_sql("mysql", UPSERT) == UPSERT_MYSQL


def test_postgresql_upsert_is_unchanged() -> None:
    assert _portable_sql("postgresql", UPSERT) == UPSERT


def test_max_min_become_greatest_least_outside_sqlite() -> None:
    sql = "VALUES (MAX(0, MIN(100, 100 + :d)))"
    assert _portable_sql("postgresql", sql) == "VALUES (GREATEST(0, LEAST(100, 100 + :d)))"
    assert _portable_sql("mysql", sql) == "VALUES (GREATEST(0, LEAST(100, 100 + :d)))"
    assert _portable_sql("sqlite", sql) == sql
