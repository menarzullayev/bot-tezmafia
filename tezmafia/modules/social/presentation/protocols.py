from __future__ import annotations

import logging
from typing import Protocol

from tezmafia.modules.retention.domain.retention import RefTier
from tezmafia.shared.config import Settings
from tezmafia.shared.infrastructure.db_models import LastCard
from tezmafia.shared.presentation.protocols import SharedApp

log = logging.getLogger(__name__)


class SocialStoreView(Protocol):
    async def last_card(self, user_id: int) -> LastCard | None: ...
    async def next_ref_tier(self, user_id: int) -> tuple[int, RefTier | None]: ...
    async def recruiter_hidden(self, user_id: int) -> bool: ...
    async def referral_count(self, referrer_id: int) -> int: ...
    async def set_recruiter_hidden(self, user_id: int, hidden: bool) -> None: ...


class SocialApp(SharedApp, Protocol):
    @property
    def settings(self) -> Settings: ...
    @property
    def store(self) -> SocialStoreView: ...
