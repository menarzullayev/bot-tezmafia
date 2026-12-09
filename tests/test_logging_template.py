"""Tests of the logging template (decisions 0008.75-0008.79). A project that copies the template keeps
the tests it needs and changes only the imports below.

Run: uv run --no-project --with structlog==26.1.0 --with aiogram==3.34.0 --with aiohttp==3.14.5
     --with pytest==9.2.0 --with pytest-asyncio==1.5.0 python -m pytest standards/logging/tests -q
"""

import io
import json
import logging
from types import SimpleNamespace
from typing import Any

import pytest
import structlog

from tezmafia.shared.observability.context_aiogram import HandlerLogContext, UpdateLogContext
from tezmafia.shared.observability.logging_setup import MASK, configure_logging

# Built at run time so no token-shaped literal sits in the source (secret scanners).
FAKE_BOT_TOKEN = "12345678" + ":" + "fake" * 9
FAKE_SECRET = "not-a-real-secret-" + "value"


@pytest.fixture
def buf(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
    monkeypatch.delenv("LOG_FORMAT", raising=False)
    structlog.contextvars.clear_contextvars()
    out = io.StringIO()
    configure_logging(stream=out)
    return out


def lines(out: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]


def test_structlog_line_is_json_with_required_keys(buf: io.StringIO) -> None:
    structlog.get_logger("app").info("started", workers=2)
    (line,) = lines(buf)
    assert line["event"] == "started"
    assert line["level"] == "info"
    assert line["logger"] == "app"
    assert line["workers"] == 2
    assert line["timestamp"].endswith("Z")


def test_stdlib_line_goes_through_the_same_chain(buf: io.StringIO) -> None:
    logging.getLogger("aiogram.dispatcher").warning("polling %s", "stopped", extra={"api_key": FAKE_SECRET})
    (line,) = lines(buf)
    assert line["event"] == "polling stopped"
    assert line["level"] == "warning"
    assert line["api_key"] == MASK


def test_secret_keys_and_bot_tokens_are_masked(buf: io.StringIO) -> None:
    log = structlog.get_logger("app")
    log.info(
        f"connecting with {FAKE_BOT_TOKEN}",
        token=FAKE_SECRET,
        db={"dsn": FAKE_SECRET, "host": "db"},
        headers=[{"Authorization": FAKE_SECRET}],
        init_data=FAKE_SECRET,
        phone_number=FAKE_SECRET,
        url=f"https://api.telegram.org/bot{FAKE_BOT_TOKEN}/getMe",
        user_id=42,
    )
    raw = buf.getvalue()
    assert FAKE_SECRET not in raw
    assert FAKE_BOT_TOKEN not in raw
    (line,) = lines(buf)
    assert line["token"] == MASK
    assert line["db"] == {"dsn": MASK, "host": "db"}
    assert line["user_id"] == 42  # numeric ids are not secrets (0008.76)


def test_exception_text_is_masked(buf: io.StringIO) -> None:
    try:
        raise RuntimeError(f"bad token {FAKE_BOT_TOKEN}")
    except RuntimeError:
        logging.getLogger("app").exception("send failed")
    assert FAKE_BOT_TOKEN not in buf.getvalue()
    assert "RuntimeError" in lines(buf)[0]["exception"]


def test_bound_context_is_on_structlog_and_stdlib_lines(buf: io.StringIO) -> None:
    structlog.contextvars.bind_contextvars(update_id=7, user_id=8, chat_id=9)
    structlog.get_logger("app").info("a")
    logging.getLogger("lib").info("b")
    for line in lines(buf):
        assert (line["update_id"], line["user_id"], line["chat_id"]) == (7, 8, 9)
    structlog.contextvars.clear_contextvars()


def test_console_format_only_on_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_FORMAT", "console")
    out = io.StringIO()
    configure_logging(stream=out)
    structlog.get_logger("app").info("hello", token=FAKE_SECRET)
    text = out.getvalue()
    assert "hello" in text
    assert FAKE_SECRET not in text
    with pytest.raises(json.JSONDecodeError):
        json.loads(text.splitlines()[0])


def test_unknown_log_format_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_FORMAT", "xml")
    with pytest.raises(ValueError, match="LOG_FORMAT"):
        configure_logging(stream=io.StringIO())


async def test_aiogram_middlewares_bind_and_clear_context() -> None:
    from aiogram.types import Update

    update = Update.model_validate(
        {
            "update_id": 5,
            "message": {
                "message_id": 1,
                "date": 0,
                "chat": {"id": 9, "type": "private"},
                "from": {"id": 7, "is_bot": False, "first_name": "u"},
                "text": "hi",
            },
        }
    )
    seen: dict[str, Any] = {}

    async def on_message(*_: Any) -> None: ...

    async def inner(event: Any, data: dict[str, Any]) -> None:
        async def leaf(_e: Any, _d: dict[str, Any]) -> None:
            seen.update(structlog.contextvars.get_contextvars())

        await HandlerLogContext()(leaf, event, data)

    data = {
        "event_from_user": SimpleNamespace(id=7),
        "event_chat": SimpleNamespace(id=9),
        "handler": SimpleNamespace(callback=on_message),
    }
    structlog.contextvars.bind_contextvars(stale="x")
    await UpdateLogContext()(inner, update, data)
    assert seen["update_id"] == 5
    assert (seen["user_id"], seen["chat_id"], seen["event_type"]) == (7, 9, "message")
    assert seen["handler"].endswith("on_message")
    assert "stale" not in seen
    assert structlog.contextvars.get_contextvars() == {}


def test_valid_log_level_is_applied(buf: io.StringIO) -> None:
    configure_logging("WARNING", stream=buf)
    assert logging.getLogger().level == logging.WARNING


def test_invalid_log_level_falls_back_to_info_with_one_warning(buf: io.StringIO) -> None:
    configure_logging("BOGUS", stream=buf)
    assert logging.getLogger().level == logging.INFO
    events = [json.loads(line)["event"] for line in buf.getvalue().splitlines() if line.strip()]
    assert events.count("log_level_invalid") == 1
