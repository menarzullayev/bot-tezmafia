"""Bind the update context to every log line of an aiogram bot (decision 0008.76).

    dp.update.outer_middleware(UpdateLogContext())
    dp.message.middleware(HandlerLogContext())          # and callback_query, inline_query, ... as
    used

Only numeric ids are bound: never username, phone or message text.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, Update


class UpdateLogContext(BaseMiddleware):
    """Outer update middleware: a clean context per update with update_id, user_id and chat_id."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        structlog.contextvars.clear_contextvars()
        if isinstance(event, Update):
            structlog.contextvars.bind_contextvars(update_id=event.update_id, event_type=event.event_type)
        user = data.get("event_from_user")
        chat = data.get("event_chat")
        structlog.contextvars.bind_contextvars(
            user_id=getattr(user, "id", None),
            chat_id=getattr(chat, "id", None),
        )
        result = await handler(event, data)
        # On an error the context stays: the framework logs the exception after this frame, and the
        # next update or request starts clean.
        structlog.contextvars.clear_contextvars()
        return result


class HandlerLogContext(BaseMiddleware):
    """Inner middleware: adds the name of the handler that serves the event."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        target = data.get("handler")
        callback = getattr(target, "callback", None)
        if callback is not None:
            name = f"{getattr(callback, '__module__', '?')}.{getattr(callback, '__qualname__', '?')}"
            structlog.contextvars.bind_contextvars(handler=name)
        return await handler(event, data)
