"""Read-only view of App that framework-free presentation helpers use (L3 PR 4)."""

from typing import Protocol

from aiogram import Bot

from tezmafia.shared.config import Settings


class SharedApp(Protocol):
    async def lang(self, chat_id: int) -> str: ...
    @property
    def settings(self) -> Settings: ...
    @property
    def bot(self) -> Bot: ...
