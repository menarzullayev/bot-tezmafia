"""Operations (L3 PR 9): probes, heartbeat, Sentry scrubbing and the log context of the real dispatcher.

Tests only: the bot is never started here.
"""

import asyncio
import json
import multiprocessing
import socket
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
import sentry_sdk
from aiohttp.test_utils import TestClient, TestServer
from sentry_sdk.transport import Transport

from tezmafia.shared.observability import errors, heartbeat
from tezmafia.shared.observability.health import Readiness, create_app, serve

TOKEN = "123456789:AAFakeTokenForOpsTestsOnlyNotReal0000"


# --- probes -------------------------------------------------------------------------------------------------------


async def _db_ok() -> None:
    return None


async def _db_down() -> None:
    raise OSError("db gone")


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_readiness_needs_start_telegram_and_database() -> None:
    clock = _Clock()
    r = Readiness(_db_ok, clock=clock)
    assert await r.check() is False  # not started
    r.started = True
    assert await r.check() is False  # no Telegram call yet
    r.telegram_succeeded()
    assert await r.check() is True
    clock.now += 301  # last Telegram call is older than 5 minutes
    assert await r.check() is False


async def test_readiness_false_when_database_fails() -> None:
    r = Readiness(_db_down)
    r.started = True
    r.telegram_succeeded()
    assert await r.check() is False


async def test_probe_endpoints() -> None:
    r = Readiness(_db_ok)
    async with TestClient(TestServer(create_app(r))) as client:
        assert (await client.get("/health")).status == 200
        resp = await client.get("/ready")
        assert resp.status == 503
        r.started = True
        r.telegram_succeeded()
        resp = await client.get("/ready")
        assert resp.status == 200
        assert (await resp.json()) == {"ready": True}
        metrics = await client.get("/metrics")
        assert metrics.status == 200
        assert "bot_telegram_last_success_timestamp_seconds" in await metrics.text()


async def test_busy_port_is_logged_and_the_bot_goes_on() -> None:
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    port = blocker.getsockname()[1]
    try:
        async with serve(Readiness(_db_ok), port) as up:
            assert up is False  # the block still runs: the bot is not stopped by a busy port
    finally:
        blocker.close()


async def test_probes_listen_on_loopback_and_free_port() -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    async with serve(Readiness(_db_ok), port) as up:
        assert up is True
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"GET /health HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        await writer.drain()
        head = await reader.read()
        writer.close()
        assert head.startswith(b"HTTP/1.1 200")


# --- heartbeat ------------------------------------------------------------------------------------------------------


async def test_tick_pings_plain_when_ready_and_fail_when_not() -> None:
    urls: list[str] = []

    async def get(url: str) -> None:
        urls.append(url)

    async def ready() -> bool:
        return True

    async def not_ready() -> bool:
        return False

    assert await heartbeat.tick(get, "KEY", "bot-tezmafia-bot", is_ready=ready) is True
    assert await heartbeat.tick(get, "KEY", "bot-tezmafia-bot", is_ready=not_ready) is False
    assert urls == [
        "https://hc-ping.com/KEY/bot-tezmafia-bot?create=1",
        "https://hc-ping.com/KEY/bot-tezmafia-bot/fail?create=1",
    ]


async def test_pulse_runs_every_tick_without_a_key() -> None:
    pulse = AsyncMock()

    async def ready() -> bool:
        return True

    task = heartbeat.start_heartbeat("", is_ready=ready, pulse=pulse)
    assert task is not None
    await asyncio.sleep(0.05)  # the first tick runs at once
    await heartbeat.stop_heartbeat(task)
    assert pulse.await_count >= 1


async def test_no_key_and_no_pulse_means_no_loop() -> None:
    async def ready() -> bool:
        return True

    assert heartbeat.start_heartbeat("", is_ready=ready, pulse=None) is None


async def test_failed_pulse_does_not_stop_the_tick() -> None:
    urls: list[str] = []

    async def get(url: str) -> None:
        urls.append(url)

    async def pulse() -> None:
        raise OSError("network down")

    async def ready() -> bool:
        return True

    assert await heartbeat.tick(get, "K", "s", is_ready=ready, pulse=pulse) is True
    assert urls == ["https://hc-ping.com/K/s?create=1"]


# --- Sentry ---------------------------------------------------------------------------------------------------------


class _Collect(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.payloads: list[str] = []

    def capture_envelope(self, envelope: Any) -> None:
        for item in envelope.items:
            if item.type == "event" and item.payload.json is not None:
                self.payloads.append(json.dumps(item.payload.json))


@pytest.fixture
def sentry_collector() -> Any:
    transport = _Collect()
    errors.init_error_reporting("https://public@example.invalid/1", "test", TOKEN, transport=transport)
    yield transport
    sentry_sdk.get_client().close(timeout=0)


def test_one_event_without_token_user_id_or_message_text(sentry_collector: _Collect) -> None:
    logger = __import__("logging").getLogger("tezmafia")
    user_id = int("98" + "7654321")  # not a literal in the source, so no code context can show it
    secret_text = "sekret" + "-matn-42"  # built at run time: no code context may show it
    try:
        raise RuntimeError(f"Bot API failed for https://api.telegram.org/bot{TOKEN}/getMe")
    except RuntimeError:
        logger.exception("handler failed user=%s text=%s", user_id, secret_text)
    sentry_sdk.flush(timeout=5)
    assert len(sentry_collector.payloads) == 1
    sent = sentry_collector.payloads[0]
    assert TOKEN not in sent
    assert str(user_id) not in sent
    assert secret_text not in sent
    assert "[token]" in sent


def test_password_in_url_is_redacted() -> None:
    cleaned = errors._redact("postgresql://user:hunter2@db.example/x")
    assert "hunter2" not in cleaned
    assert "[password]" in cleaned


def test_empty_dsn_turns_error_reporting_off(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_init(**_: Any) -> None:
        raise AssertionError("sentry must not start without a DSN")

    monkeypatch.setattr(sentry_sdk, "init", no_init)
    errors.init_error_reporting("", "test", TOKEN)  # returns without starting Sentry


# --- log context on the real dispatcher -------------------------------------------------------------------------


class _Store:
    async def touch_activity(self, *_: Any) -> None:
        raise OSError("no database in this test")


def _update(kind: str) -> dict[str, Any]:
    user = {"id": 4242, "is_bot": False, "first_name": "u"}
    chat = {"id": -777, "type": "supergroup", "title": "g"}
    if kind == "message":
        return {
            "update_id": 91,
            "message": {
                "message_id": 1,
                "date": 0,
                "chat": chat,
                "from": user,
                "text": "/startgame",
                "entities": [{"type": "bot_command", "offset": 0, "length": 10}],
            },
        }
    return {
        "update_id": 92,
        "callback_query": {
            "id": "1",
            "from": user,
            "chat_instance": "x",
            "data": "s:1",
            "message": {"message_id": 2, "date": 0, "chat": chat, "text": "x"},
        },
    }


def _handler(router: Any, name: str) -> Any:
    for observer in router.observers.values():
        for h in observer.handlers:
            if h.callback.__qualname__ == name:
                return h
    raise AssertionError(name)


def _dispatch_child(kind: str, handler_name: str, update: dict[str, Any], token: str, out: str) -> None:
    """Runs in a spawned process: builds the real dispatcher, fails one handler, writes what the log context saw."""
    import asyncio

    import structlog
    from aiogram import Bot
    from aiogram.types import Update

    from tezmafia.modules.game.presentation import handlers as game_handlers
    from tezmafia.runtime.app import build_dispatcher

    class _Store:
        async def touch_activity(self, *_: Any) -> None:
            raise OSError("no database in this test")

    def find(name: str) -> Any:
        for observer in game_handlers.router.observers.values():
            for h in observer.handlers:
                if h.callback.__qualname__ == name:
                    return h
        raise SystemExit("no handler " + name)

    seen: dict[str, Any] = {}

    async def failing(*_: Any, **__: Any) -> None:
        seen["handler"] = dict(structlog.contextvars.get_contextvars())
        raise RuntimeError("boom")

    async def on_error(_event: Any, **__: Any) -> bool:
        seen["error"] = dict(structlog.contextvars.get_contextvars())
        return True

    failing.__qualname__ = handler_name  # the log context names the handler it serves
    failing.__module__ = "tezmafia.modules.game.presentation.handlers"
    find(handler_name).callback = failing
    find("on_error").callback = on_error
    dp = build_dispatcher(cast(Any, SimpleNamespace(store=_Store())))

    async def main() -> None:
        await dp.feed_update(Bot(token), Update.model_validate(update))

    asyncio.run(main())
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(seen, fh)


@pytest.mark.parametrize(("kind", "handler_name"), [("message", "cmd_startgame"), ("callback", "cb_start")])
def test_failing_handler_error_carries_update_and_user_ids(kind: str, handler_name: str, tmp_path: Any) -> None:
    # aiogram attaches a router to one dispatcher only, so the real dispatcher is built in a spawned process.
    out = tmp_path / "seen.json"
    child = multiprocessing.get_context("spawn").Process(
        target=_dispatch_child, args=(kind, handler_name, _update(kind), TOKEN, str(out))
    )
    child.start()
    child.join(120)
    assert child.exitcode == 0
    seen = json.loads(out.read_text(encoding="utf-8"))
    for stage in ("handler", "error"):
        ctx = seen[stage]
        assert ctx["update_id"] == _update(kind)["update_id"], stage
        assert ctx["user_id"] == 4242, stage
        assert ctx["chat_id"] == -777, stage
        assert ctx["handler"].endswith(handler_name), (stage, ctx)
