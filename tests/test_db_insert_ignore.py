"""INSERT OR IGNORE keeps the first row and reports 1 then 0 on every engine (decision 0008.43).

Uses the db_session fixture, so the matrix runs it on PostgreSQL 18, MySQL 8.4 and SQLite (db-marked).
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def test_insert_or_ignore_keeps_first_row(db_session: AsyncSession) -> None:
    sql = text("INSERT OR IGNORE INTO referral_tiers (user_id, tier, at) VALUES (:u, :n, :t)")
    first = await db_session.execute(sql, {"u": 1, "n": 1, "t": 1.5})
    second = await db_session.execute(sql, {"u": 1, "n": 1, "t": 9.0})
    kept = (await db_session.execute(text("SELECT at FROM referral_tiers WHERE user_id = 1 AND tier = 1"))).scalar_one()
    assert first.rowcount == 1
    assert second.rowcount == 0
    assert float(kept) == 1.5
