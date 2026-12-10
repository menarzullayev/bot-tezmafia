"""/health (the process is alive), /ready (it can serve) and /metrics, on 127.0.0.1 only (L3 PR 9, rule 15).

Ready means: polling started, the database answers `SELECT 1` within DB_TIMEOUT_S, and the last successful Telegram
call is younger than TELEGRAM_STALE_AFTER. The port is bound here: a busy port is logged and the bot goes on.
"""

import asyncio
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import structlog
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiohttp import web
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from tezmafia.shared.observability.metrics import LAST_TELEGRAM_SUCCESS

logger = structlog.get_logger(__name__)

TELEGRAM_STALE_AFTER = 300.0
DB_TIMEOUT_S = 3.0
HOST = "127.0.0.1"


class Readiness:
    def __init__(
        self, ping_database: Callable[[], Awaitable[None]], clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ping_database = ping_database
        self._clock = clock
        self.started = False
        self._telegram_ok_at: float | None = None  # monotonic time of the last successful Bot API call

    def telegram_succeeded(self) -> None:
        self._telegram_ok_at = self._clock()
        LAST_TELEGRAM_SUCCESS.set_to_current_time()

    async def check(self) -> bool:
        if not self.started or self._telegram_ok_at is None:
            return False
        if self._clock() - self._telegram_ok_at >= TELEGRAM_STALE_AFTER:
            return False
        try:
            async with asyncio.timeout(DB_TIMEOUT_S):
                await self._ping_database()
        except Exception as error:  # any driver error means "not ready"
            logger.warning("readiness_db_failed", error_type=type(error).__name__)
            return False
        return True


class TelegramSuccessMiddleware(BaseRequestMiddleware):
    """Marks every successful Bot API call for /ready; errors pass through unchanged."""

    def __init__(self, readiness: Readiness) -> None:
        self._readiness = readiness

    async def __call__(self, make_request: Any, bot: Any, method: Any) -> Any:
        result = await make_request(bot, method)
        self._readiness.telegram_succeeded()
        return result


def create_app(readiness: Readiness) -> web.Application:
    async def health(_: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    async def ready(_: web.Request) -> web.Response:
        ok = await readiness.check()
        return web.json_response({"ready": ok}, status=200 if ok else 503)

    async def metrics(_: web.Request) -> web.Response:
        return web.Response(body=generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})

    app = web.Application()
    app.add_routes([web.get("/health", health), web.get("/ready", ready), web.get("/metrics", metrics)])
    return app


@asynccontextmanager
async def serve(readiness: Readiness, port: int) -> AsyncIterator[bool]:
    """Serve the probes while the block runs. Yields False when the port is busy: the bot still runs."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((HOST, port))
    except OSError as error:
        sock.close()
        logger.error("ops_port_unavailable", port=port, error_type=type(error).__name__)
        yield False
        return
    sock.listen(16)
    sock.setblocking(False)
    runner = web.AppRunner(create_app(readiness), access_log=None)
    await runner.setup()
    try:
        await web.SockSite(runner, sock).start()
        logger.info("ops_probes_listening", port=port)
        yield True
    finally:
        await runner.cleanup()
