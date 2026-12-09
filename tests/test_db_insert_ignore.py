"""INSERT OR IGNORE keeps the first row and reports 1 then 0 on every engine (decision 0008.43).

Reads DATABASE_URL, so db_matrix_local.sh runs it on PostgreSQL 18, MySQL 8.4 and SQLite; without it the
test runs on in-memory SQLite (the CI verify sets DATABASE_URL to the same).
"""

import os

import pytest
from sqlalchemy import text

from tezmafia.db import Store


@pytest.mark.asyncio
async def test_insert_or_ignore_keeps_first_row() -> None:
    store = Store(os.environ.get("DATABASE_URL") or "sqlite+aiosqlite:///:memory:")
    await store.init()
    sql = text("INSERT OR IGNORE INTO referral_tiers (user_id, tier, at) VALUES (:u, :n, :t)")
    try:
        async with store.engine.begin() as conn:
            first = await conn.execute(sql, {"u": 1, "n": 1, "t": 1.5})
            second = await conn.execute(sql, {"u": 1, "n": 1, "t": 9.0})
            kept = (
                await conn.execute(text("SELECT at FROM referral_tiers WHERE user_id = 1 AND tier = 1"))
            ).scalar_one()
        assert first.rowcount == 1
        assert second.rowcount == 0
        assert float(kept) == 1.5
    finally:
        await store.engine.dispose()
