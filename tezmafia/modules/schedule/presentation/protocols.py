from __future__ import annotations

import logging
from typing import Protocol

from tezmafia.shared.presentation.protocols import SharedApp

log = logging.getLogger(__name__)


class ScheduleStoreView(Protocol):
    async def cancel_schedule(self, chat_id: int) -> bool: ...
    async def create_schedule(self, chat_id: int, at: float, created_by: int, name: str) -> int: ...
    async def subscribe(self, schedule_id: int, user_id: int) -> bool: ...


class ScheduleApp(SharedApp, Protocol):
    @property
    def store(self) -> ScheduleStoreView: ...
