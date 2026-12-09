"""The Alembic baseline keeps an existing SQLite database's rows and creates the missing tables (0008.45)."""

import asyncio
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from tezmafia.shared.infrastructure.store import Store

ROOT = Path(__file__).resolve().parent.parent


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


@pytest.mark.asyncio
async def test_stamp_keeps_existing_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    url = f"sqlite+aiosqlite:///{tmp_path / 'live.db'}"
    store = Store(url)
    await store.init()  # the schema as the application created it before Alembic
    async with store.engine.begin() as conn:
        await conn.execute(text("INSERT INTO referral_tiers (user_id, tier, at) VALUES (1, 1, 1.5)"))
    await store.engine.dispose()

    monkeypatch.setenv("DATABASE_URL", url)
    # env.py runs its own event loop, so the blocking Alembic call goes to a worker thread
    await asyncio.to_thread(command.stamp, _config(), "0001")

    store = Store(url)
    async with store.engine.begin() as conn:
        rows = (await conn.execute(text("SELECT user_id, tier, at FROM referral_tiers"))).all()
    await store.engine.dispose()
    assert [tuple(r) for r in rows] == [(1, 1, 1.5)]


def test_baseline_creates_missing_tables_on_a_new_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "new.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db}")
    command.upgrade(_config(), "head")
    tables = {row[0] for row in sqlite3.connect(db).execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"games", "stats", "referral_tiers", "alembic_version"} <= tables
