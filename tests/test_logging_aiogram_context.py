"""The update context survives a handler error and does not leak into the next update (logging standard, 0008.76).

Runs a real aiogram Dispatcher: an error from a handler is reported through the dispatcher's error event, which is
where the framework logs it. The context must still hold update_id, user_id and chat_id there, and the next update
must start with none of the previous ids.
"""

from typing import Any

import pytest
import structlog
from aiogram import Bot, Dispatcher
from aiogram.types import ErrorEvent, Update

from tezmafia.shared.observability.context_aiogram import HandlerLogContext, UpdateLogContext


def _message_update(update_id: int, user_id: int | None, chat_id: int) -> Update:
    message: dict[str, Any] = {
        "message_id": update_id,
        "date": 0,
        "chat": {"id": chat_id, "type": "private"},
        "text": "boom",
    }
    if user_id is not None:
        message["from"] = {"id": user_id, "is_bot": False, "first_name": "u"}
    return Update.model_validate({"update_id": update_id, "message": message})


@pytest.mark.asyncio
async def test_error_log_keeps_ids_and_next_update_starts_clean() -> None:
    dp = Dispatcher()
    dp.update.outer_middleware(UpdateLogContext())
    dp.message.middleware(HandlerLogContext())
    seen_in_error: dict[str, Any] = {}
    seen_next: dict[str, Any] = {}

    @dp.error()
    async def on_error(event: ErrorEvent) -> None:
        seen_in_error.update(structlog.contextvars.get_contextvars())

    @dp.message()
    async def handler(message: Any) -> None:
        if message.text == "boom":
            raise ValueError("handler failed")
        seen_next.update(structlog.contextvars.get_contextvars())

    bot = Bot(token="123456:TEST-TOKEN-NOT-REAL")
    try:
        structlog.contextvars.clear_contextvars()
        await dp.feed_update(bot, _message_update(update_id=11, user_id=7, chat_id=9))
        assert seen_in_error["update_id"] == 11
        assert (seen_in_error["user_id"], seen_in_error["chat_id"]) == (7, 9)
        assert seen_in_error["handler"].endswith("handler")

        # A later update with no sender must not inherit user 7 or chat 9 or update 11.
        msg = _message_update(update_id=12, user_id=None, chat_id=10)
        await dp.feed_update(bot, msg.model_copy(update={"message": msg.message.model_copy(update={"text": "ok"})}))
        assert seen_next["update_id"] == 12
        assert seen_next["user_id"] is None
        assert seen_next["chat_id"] == 10
        assert "handler" in seen_next
    finally:
        await bot.session.close()
        structlog.contextvars.clear_contextvars()
