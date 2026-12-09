"""Outgoing rate limits for Telegram bulk sends and quota-bound APIs (decision 0008.82).

    limiter = TelegramSendLimiter()
    for chat_id in recipients:
        async with limiter.slot(chat_id):
            await bot.send_message(chat_id, text)

Telegram's published limits: about 30 messages per second overall, 1 message per second to one
private
chat, 20 messages per minute to one group or channel. The defaults stay under them (25/s, 1/s,
20/min).
A group or channel has a negative chat id. Per-chat limiters are kept for the most recent
`max_chats`
chats only, so a long broadcast does not grow memory without bound.

For another API quota use aiolimiter directly: `openai_limit = AsyncLimiter(max_rate=50,
time_period=60)`
and `async with openai_limit: ...`. Retries after a flood signal stay with `external_retry`
(0008.81).
"""

from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from aiolimiter import AsyncLimiter


class TelegramSendLimiter:
    def __init__(
        self,
        *,
        global_per_second: float = 25,
        private_per_second: float = 1,
        group_per_minute: float = 20,
        max_chats: int = 10_000,
    ) -> None:
        self._global = AsyncLimiter(global_per_second, 1)
        self._private_rate = private_per_second
        self._group_rate = group_per_minute
        self._max_chats = max_chats
        self._chats: OrderedDict[int, AsyncLimiter] = OrderedDict()

    def _chat_limiter(self, chat_id: int) -> AsyncLimiter:
        limiter = self._chats.get(chat_id)
        if limiter is None:
            limiter = AsyncLimiter(self._group_rate, 60) if chat_id < 0 else AsyncLimiter(self._private_rate, 1)
            self._chats[chat_id] = limiter
            if len(self._chats) > self._max_chats:
                self._chats.popitem(last=False)
        else:
            self._chats.move_to_end(chat_id)
        return limiter

    @asynccontextmanager
    async def slot(self, chat_id: int) -> AsyncIterator[None]:
        """Wait for both the chat's and the global budget, then send inside the block."""
        async with self._chat_limiter(chat_id), self._global:
            yield

    @asynccontextmanager
    async def global_slot(self) -> AsyncIterator[None]:
        """Wait for the overall budget only: single messages (game DMs) that are not a mass send."""
        async with self._global:
            yield

    @property
    def tracked_chats(self) -> int:
        return len(self._chats)
