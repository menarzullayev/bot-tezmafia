"""DB fixtures: schema once per session, each test in its own rolled-back transaction (0008.105).

Copy this file to tests/db_fixtures.py. The project defines two fixtures in tests/conftest.py:

    @pytest.fixture(scope="session")
    def db_url() -> str:
        return os.environ["TEST_DATABASE_URL"]  # the matrix leg's URL

    @pytest.fixture(scope="session")
    def db_metadata() -> MetaData:
        return Base.metadata  # the project's MetaData

`db_session` gives a test an AsyncSession whose work is rolled back at the end of the test.
Code under test that calls `session.commit()` only releases a SAVEPOINT
(join_transaction_mode="create_savepoint"), so the rollback still removes it.
The SQLite engine gets the documented pysqlite/aiosqlite BEGIN workaround, since
SAVEPOINT does not work with the stock driver transaction handling.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import MetaData, event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.pool import NullPool

from tezmafia.shared.infrastructure.db_dialect import make_engine


def _sqlite_begin_workaround(engine: AsyncEngine) -> None:
    """aiosqlite BEGIN and SAVEPOINT, as in the SQLAlchemy sqlite dialect docs."""

    @event.listens_for(engine.sync_engine, "connect")
    def _do_connect(dbapi_connection: Any, connection_record: Any) -> None:
        dbapi_connection.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _do_begin(conn: Any) -> None:
        conn.exec_driver_sql("BEGIN")


def _engine(url: str) -> AsyncEngine:
    engine = make_engine(url, poolclass=NullPool)
    if engine.dialect.name == "sqlite":
        _sqlite_begin_workaround(engine)
    return engine


async def _create_schema(url: str, metadata: MetaData) -> None:
    engine = _engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)
    await engine.dispose()


async def _drop_schema(url: str, metadata: MetaData) -> None:
    engine = _engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(metadata.drop_all)
    await engine.dispose()


@pytest.fixture(scope="session")
def db_schema(db_url: str, db_metadata: MetaData) -> Iterator[None]:
    """Tables created once per session and dropped at its end (sync: it runs its own loop)."""
    asyncio.run(_create_schema(db_url, db_metadata))
    yield
    asyncio.run(_drop_schema(db_url, db_metadata))


@pytest_asyncio.fixture
async def db_engine(db_url: str, db_schema: None) -> AsyncIterator[AsyncEngine]:
    """Engine per test with NullPool, so no connection outlives the test's loop."""
    engine = _engine(db_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Session on one connection inside one outer transaction; all of it is rolled back."""
    async with db_engine.connect() as connection:
        outer = await connection.begin()
        session = AsyncSession(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            await session.close()
            await outer.rollback()
