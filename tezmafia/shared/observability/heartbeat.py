"""Healthchecks.io heartbeat of the bot process (decision 0008.11c, model tulporgo PR 37).

At startup `/start`. Then at once and every minute: a pulse (`getMe`, which refreshes the Telegram timestamp that
/ready reads), the readiness check, and one ping: plain while ready, `/fail` when not. Without a ping key no HTTP
request is sent, but the pulse and the readiness still run. The URL holds the key: only the slug, the signal and the
error type are logged. Nothing ends the loop: a failure of one minute is logged and the next minute runs.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable

import aiohttp
import structlog

logger = structlog.get_logger(__name__)

BASE_URL = "https://hc-ping.com"
INTERVAL_S = 60.0
SLUG = "bot-tezmafia-bot"
REQUEST_TIMEOUT_S = 10.0

Check = Callable[[], Awaitable[bool]]
Pulse = Callable[[], Awaitable[None]]
Get = Callable[[str], Awaitable[None]]


def ping_url(key: str, slug: str, signal: str = "") -> str:
    return f"{BASE_URL}/{key}/{slug}{signal}?create=1"


async def _send(get: Get, key: str, slug: str, signal: str) -> None:
    try:
        await get(ping_url(key, slug, signal))
    except Exception as error:  # a failed ping is logged, never raised
        logger.warning("heartbeat_ping_failed", slug=slug, signal=signal or "ok", error_type=type(error).__name__)


async def tick(get: Get | None, key: str, slug: str, *, is_ready: Check, pulse: Pulse | None = None) -> bool:
    """One minute: pulse, readiness, then the ping when there is a sender (a ping key is set)."""
    if pulse is not None:
        try:
            await pulse()
        except Exception as error:  # a failed pulse leaves the Telegram timestamp stale, nothing else
            logger.warning("heartbeat_pulse_failed", slug=slug, error_type=type(error).__name__)
    ready = await is_ready()
    if get is not None:
        await _send(get, key, slug, "" if ready else "/fail")
    return ready


async def _beat(get: Get | None, key: str, slug: str, is_ready: Check, pulse: Pulse | None) -> None:
    while True:  # tick first: the first pulse, check and ping happen at once
        try:
            await tick(get, key, slug, is_ready=is_ready, pulse=pulse)
        except Exception as error:  # the minute is lost, not the loop
            logger.warning("heartbeat_tick_failed", slug=slug, error_type=type(error).__name__)
        await asyncio.sleep(INTERVAL_S)


async def _run(key: str, slug: str, is_ready: Check, pulse: Pulse | None) -> None:
    if not key:
        await _beat(None, key, slug, is_ready, pulse)
        return
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S)) as session:

        async def get(url: str) -> None:
            async with session.get(url) as response:
                response.raise_for_status()

        await _send(get, key, slug, "/start")
        await _beat(get, key, slug, is_ready, pulse)


def start_heartbeat(key: str, *, is_ready: Check, pulse: Pulse | None, slug: str = SLUG) -> asyncio.Task[None] | None:
    """Start the minute loop. Returns None only when there is neither a key nor a pulse."""
    if not key and pulse is None:
        return None
    return asyncio.create_task(_run(key, slug, is_ready, pulse))


async def stop_heartbeat(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
