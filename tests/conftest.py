"""Database fixtures for the whole suite (decision 0008.102, 0008.105).

DATABASE_URL picks the engine (db-matrix legs set it to PostgreSQL 18, MySQL 8.4 and SQLite). An in-memory
SQLite URL cannot share a schema between connections, so it falls back to a temporary file.
"""

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from db_fixtures import db_engine, db_schema, db_session
from db_marker import pytest_addoption, pytest_collection_modifyitems, pytest_configure
from sqlalchemy import MetaData

from tezmafia.shared.infrastructure.db_models import Base
from tezmafia.shared.infrastructure.store import Store

__all__ = [
    "db_engine",
    "db_schema",
    "db_session",
    "pytest_addoption",
    "pytest_collection_modifyitems",
    "pytest_configure",
]


@pytest.fixture(scope="session")
def db_url(tmp_path_factory: pytest.TempPathFactory) -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url or ":memory:" in url:
        path: Path = tmp_path_factory.mktemp("db") / "test.db"
        url = f"sqlite+aiosqlite:///{path}"
    return url


@pytest.fixture(scope="session")
def db_metadata() -> MetaData:
    return Base.metadata


@pytest.fixture
async def store(db_url: str, tmp_path: Path) -> AsyncIterator[Store]:
    """An empty Store with the current schema: a fresh file on SQLite (as before), dropped tables on the server legs."""
    is_sqlite = db_url.startswith("sqlite")
    url = f"sqlite+aiosqlite:///{tmp_path / 'store.db'}" if is_sqlite else db_url
    store = Store(url)
    if not is_sqlite:
        async with store.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    await store.init()
    yield store
    await store.engine.dispose()
