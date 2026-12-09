from __future__ import annotations

import logging
from typing import Any, Protocol

from aiogram import Bot

from tezmafia.shared.presentation.protocols import SharedApp

log = logging.getLogger(__name__)


class SeasonPassStoreView(Protocol):
    async def claim_pass(self, season: str, user_id: int, name: str) -> dict[str, Any]: ...
    async def pass_state(self, season: str, user_id: int) -> tuple[int, bool, set[str]]: ...


class SeasonPassApp(SharedApp, Protocol):
    @property
    def bot(self) -> Bot: ...
    @property
    def store(self) -> SeasonPassStoreView: ...
