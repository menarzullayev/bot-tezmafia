"""INSERT OR IGNORE is spelled for each dialect (decision 0008.43)."""

import pytest

from tezmafia.db import _portable_sql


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
