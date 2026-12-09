"""Retry policy on reads only (decision 0008.81); sends are covered in test_characterization_bot_pr2a.py."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from aiogram.exceptions import TelegramNetworkError

from tezmafia.shared.resilience.calls import chat_member


async def test_read_is_retried_on_network_error() -> None:
    bot: Any = SimpleNamespace(
        get_chat_member=AsyncMock(side_effect=[TelegramNetworkError(method=MagicMock(), message="reset"), "member"]),
    )
    assert await chat_member(bot, -100, 1) == "member"
    assert bot.get_chat_member.await_count == 2
