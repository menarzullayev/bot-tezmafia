from __future__ import annotations

import logging
from typing import Protocol

from tezmafia.shared.presentation.protocols import SharedApp

log = logging.getLogger(__name__)


class RetentionStoreView(Protocol):
    async def claim_daily(self, user_id: int, name: str, today: str, yesterday: str) -> dict[str, int] | None: ...
    async def quest_state(self, day: str, user_id: int) -> dict[str, tuple[int, bool]]: ...


class RetentionApp(SharedApp, Protocol):
    @property
    def store(self) -> RetentionStoreView: ...
