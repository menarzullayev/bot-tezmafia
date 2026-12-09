"""Retry policy for external calls: Telegram API, AI providers, HTTP, database (decision 0008.81).

    @external_retry()
    async def send_report(bot: Bot, chat_id: int, text: str) -> None:
        await bot.send_message(chat_id, text)

Rules:
* only transient failures are retried: network errors, timeouts, HTTP 408/425/429/5xx, Telegram
flood waits
  and server errors; a bad request, a forbidden chat or a validation error fails at once;
* a Telegram flood wait (aiogram `TelegramRetryAfter.retry_after`, Kurigram `FloodWait.value`) is
honoured,
  up to `MAX_FLOOD_WAIT` seconds; a longer one is raised to the caller instead of blocking;
* other waits grow exponentially with jitter, capped at `MAX_BACKOFF`;
* attempts are bounded and the last exception is re-raised unchanged.
Async callables only (every bot here is asyncio). No Telegram or HTTP library is imported:
exceptions
are recognised by their attributes and class names, so one policy serves aiogram, Kurigram, aiohttp
and httpx.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import structlog
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

T = TypeVar("T")

TRANSIENT_HTTP_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
TRANSIENT_CLASS_NAMES = frozenset(
    {
        "TelegramNetworkError",  # aiogram
        "TelegramServerError",  # aiogram
        "ServerDisconnectedError",  # aiohttp
        "ClientConnectionError",  # aiohttp
        "ClientConnectorError",  # aiohttp
        "ConnectError",  # httpx
        "ReadTimeout",  # httpx
        "ConnectTimeout",  # httpx
        "RemoteProtocolError",  # httpx
        "InternalServerError",  # Kurigram 5xx
        "ServiceUnavailable",  # Kurigram 503
    }
)
MAX_FLOOD_WAIT = 60.0
MAX_BACKOFF = 30.0
DEFAULT_ATTEMPTS = 5

log = structlog.get_logger(__name__)


def flood_wait_seconds(exc: BaseException) -> float | None:
    """Seconds Telegram asked us to wait, or None when the exception is not a flood wait."""
    value = getattr(exc, "retry_after", None)
    if value is None and "FloodWait" in type(exc).__name__:
        value = getattr(exc, "value", None)
    if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0:
        return float(value)
    return None


def http_status(exc: BaseException) -> int | None:
    status = getattr(exc, "status", None)  # aiohttp ClientResponseError
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)  # httpx HTTPStatusError
    return status if isinstance(status, int) and not isinstance(status, bool) else None


def is_transient(exc: BaseException) -> bool:
    """True when retrying the same call may succeed."""
    if flood_wait_seconds(exc) is not None:
        return True
    status = http_status(exc)
    if status is not None:
        return status in TRANSIENT_HTTP_STATUS
    if isinstance(exc, TimeoutError | ConnectionError):
        return True
    return any(cls.__name__ in TRANSIENT_CLASS_NAMES for cls in type(exc).__mro__)


def _retryable(exc: BaseException) -> bool:
    flood = flood_wait_seconds(exc)
    if flood is not None and flood > MAX_FLOOD_WAIT:
        return False  # too long to block a handler; the caller decides (queue it, tell the user)
    return is_transient(exc)


_backoff = wait_exponential_jitter(multiplier=0.5, max=MAX_BACKOFF, jitter=0.5)


def _wait(state: RetryCallState) -> float:
    exc = state.outcome.exception() if state.outcome else None
    flood = flood_wait_seconds(exc) if exc is not None else None
    if flood is not None:
        return min(flood + 0.5, MAX_FLOOD_WAIT)
    return float(_backoff(state))


def _log_before_sleep(state: RetryCallState) -> None:
    exc = state.outcome.exception() if state.outcome else None
    log.warning(
        "external_call_retry",
        attempt=state.attempt_number,
        wait_s=round(state.next_action.sleep, 2) if state.next_action else None,
        error=type(exc).__name__ if exc else None,
        call=getattr(state.fn, "__qualname__", None),
    )


def external_retry(
    attempts: int = DEFAULT_ATTEMPTS,
    *,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> Callable[[Callable[..., Awaitable[T]]], Callable[..., Awaitable[T]]]:
    """Decorator: retry an async external call on transient failures (see the module docstring)."""
    return retry(
        retry=retry_if_exception(_retryable),
        stop=stop_after_attempt(attempts),
        wait=_wait,
        sleep=sleep,
        before_sleep=_log_before_sleep,
        reraise=True,
    )
