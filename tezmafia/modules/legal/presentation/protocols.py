from __future__ import annotations

import logging
from typing import Any, Protocol

from aiogram import Bot

from tezmafia.modules.game.domain.engine import (
    Game,
)
from tezmafia.shared.config import Settings
from tezmafia.shared.infrastructure.db_models import Payment
from tezmafia.shared.presentation.protocols import SharedApp
from tezmafia.shared.runtime import Alerter

log = logging.getLogger(__name__)


class LegalStoreView(Protocol):
    async def by_user_lobby_or_live(self, user_id: int) -> Game | None: ...
    async def delete_user(self, user_id: int) -> dict[str, int]: ...
    async def get_account(self, user_id: int) -> dict[str, Any]: ...
    async def record_payment(
        self, charge_id: str, user_id: int, name: str, product: str, stars: int, coins: int
    ) -> bool: ...
    async def refund(self, charge_id: str) -> Payment | None: ...
    async def set_chat_premium(self, chat_id: int, payer: int, until: float, title: str) -> None: ...
    async def set_pass_premium(self, season: str, user_id: int) -> None: ...
    async def set_vip(self, user_id: int, name: str, until: float) -> None: ...


class LegalApp(SharedApp, Protocol):
    @property
    def alerts(self) -> Alerter: ...
    @property
    def bot(self) -> Bot: ...
    @property
    def settings(self) -> Settings: ...
    @property
    def store(self) -> LegalStoreView: ...
