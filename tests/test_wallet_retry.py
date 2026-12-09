"""credit_wallet retries 3 times on SQLite and 10 times on the server dialects (0008.43)."""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from tezmafia.shared.infrastructure.store import Store


async def _attempts_for(store: Store, monkeypatch: pytest.MonkeyPatch) -> int:
    seen: dict[str, int] = {}

    async def fake_retry(fn: Callable[[], Awaitable[Any]], attempts: int = 3) -> None:
        seen["attempts"] = attempts

    monkeypatch.setattr(store, "retry", fake_retry)
    await store.credit_wallet(1, "x", coins=1)
    await store.engine.dispose()
    return seen["attempts"]


async def test_sqlite_retries_three_times(tmp_path, monkeypatch) -> None:
    store = Store(f"sqlite+aiosqlite:///{tmp_path}/w.db")
    assert await _attempts_for(store, monkeypatch) == 3


async def test_server_dialects_retry_ten_times(monkeypatch) -> None:
    assert await _attempts_for(Store("postgresql+asyncpg://ci:ci@127.0.0.1:5432/ci"), monkeypatch) == 10
    assert await _attempts_for(Store("mysql+asyncmy://ci:ci@127.0.0.1:3306/ci"), monkeypatch) == 10
