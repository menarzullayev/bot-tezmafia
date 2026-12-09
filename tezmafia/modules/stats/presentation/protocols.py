from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from tezmafia.shared.config import Settings
from tezmafia.shared.presentation.protocols import SharedApp

log = logging.getLogger(__name__)


class StatsStoreView(Protocol):
    async def cached(self, key: Any, fn: Callable[[], Awaitable[Any]]) -> Any: ...
    async def chat_premium(self, chat_id: int) -> tuple[float, str] | None: ...
    async def group_stats(self, chat_id: int, season: str) -> dict[str, Any]: ...
    async def season_top(self, season: str, chat_id: int = 0, limit: int = 10) -> list[tuple[str, int, int]]: ...


class StatsApp(SharedApp, Protocol):
    @property
    def settings(self) -> Settings: ...
    async def weekly_digest(self, week: str, post: bool = True) -> str: ...
    @property
    def store(self) -> StatsStoreView: ...
