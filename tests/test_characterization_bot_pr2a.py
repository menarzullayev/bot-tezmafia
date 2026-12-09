"""PR2a characterization of bot.py handlers that had no test coverage (0008.17).

These pin the behaviour the user sees, so the PR2c L3 move can prove that nothing changed.
They run unchanged on the pre-L3 code and must keep passing after the move.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError
from aiogram.types import Chat

from tests.test_bot_e2e import FakeBot, _settings
from tezmafia import bot as botmod
from tezmafia.bot import App
from tezmafia.modules.chat.presentation import handlers as chat_handlers
from tezmafia.modules.legal.presentation import handlers as legal_handlers
from tezmafia.modules.progress.presentation import handlers as progress_handlers
from tezmafia.modules.retention.presentation import handlers as retention_handlers
from tezmafia.modules.schedule.presentation import handlers as schedule_handlers
from tezmafia.modules.season_pass.presentation import handlers as season_pass_handlers
from tezmafia.modules.shop.presentation import handlers as shop_handlers
from tezmafia.runtime.store import Store
from tezmafia.shared.i18n import t
from tezmafia.shared.presentation import common as shared_common


@pytest.fixture
async def app(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    store = Store(f"sqlite+aiosqlite:///{tmp_path}/data/t.db")
    await store.init()
    application = App(_settings(), store, FakeBot())  # type: ignore[arg-type]
    botmod.app = application
    yield application
    for task in application.timers.values():
        task.cancel()
    await store.engine.dispose()


def _msg(user_id: int = 101, text: str = "", args: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        from_user=SimpleNamespace(id=user_id, first_name="Ali"),
        chat=Chat(id=-100, type=ChatType.SUPERGROUP),
        answer=AsyncMock(),
        text=text,
        args=args,
    )


def _query(data: str, user_id: int = 101, with_message: bool = True) -> SimpleNamespace:
    message = (
        SimpleNamespace(edit_caption=AsyncMock(), edit_text=AsyncMock(), answer=AsyncMock()) if with_message else None
    )
    return SimpleNamespace(
        id="cbq-1",
        data=data,
        from_user=SimpleNamespace(id=user_id, first_name="Ali"),
        message=message,
        answer=AsyncMock(),
    )


def _cmd(args: str | None) -> SimpleNamespace:
    return SimpleNamespace(args=args)


# --- /daily ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_daily_first_claim_then_already_claimed(app: App) -> None:
    m = _msg(101)
    await retention_handlers.cmd_daily(m, botmod.app)  # type: ignore[arg-type]
    first = m.answer.await_args.args[0]
    assert first.startswith("🎁 ")
    # second claim the same day is refused with the already-claimed text
    m2 = _msg(101)
    await retention_handlers.cmd_daily(m2, botmod.app)  # type: ignore[arg-type]
    assert m2.answer.await_count == 1
    assert "<tg-time" in m2.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_daily_ignores_message_without_sender(app: App) -> None:
    m = _msg()
    m.from_user = None
    await retention_handlers.cmd_daily(m, botmod.app)  # type: ignore[arg-type]
    m.answer.assert_not_awaited()


# --- /quests and /pass ----------------------------------------------------


@pytest.mark.asyncio
async def test_quests_replies_with_quest_text(app: App, monkeypatch) -> None:
    monkeypatch.setattr(
        "tezmafia.modules.retention.presentation.texts.quests_text", lambda day, state, lang: f"QUESTS:{day}"
    )
    m = _msg(101)
    await retention_handlers.cmd_quests(m, botmod.app)  # type: ignore[arg-type]
    text = m.answer.await_args.args[0]
    assert text == f"QUESTS:{time.strftime('%Y-%m-%d')}"


@pytest.mark.asyncio
async def test_pass_command_sends_pass_view(app: App, monkeypatch) -> None:
    monkeypatch.setattr(season_pass_handlers, "_pass_view", AsyncMock(return_value=("PASS", "KB")))
    m = _msg(101)
    await season_pass_handlers.cmd_pass(m, botmod.app)  # type: ignore[arg-type]
    m.answer.assert_awaited_once_with("PASS", reply_markup="KB")


@pytest.mark.asyncio
async def test_pass_buy_forbidden_dm_shows_open_dm_alert(app: App, monkeypatch) -> None:
    monkeypatch.setattr("tezmafia.modules.season_pass.domain.season_pass.active", lambda season: True)
    app.bot.send_invoice = AsyncMock(side_effect=TelegramForbiddenError(method=MagicMock(), message="blocked"))  # type: ignore[method-assign]
    q = _query("ps:buy")
    await season_pass_handlers.cb_pass(q, botmod.app)  # type: ignore[arg-type]
    assert q.answer.await_args.kwargs["show_alert"] is True


@pytest.mark.asyncio
async def test_pass_buy_sends_stars_invoice(app: App, monkeypatch) -> None:
    monkeypatch.setattr("tezmafia.modules.season_pass.domain.season_pass.active", lambda season: True)
    app.bot.send_invoice = AsyncMock()  # type: ignore[method-assign]
    q = _query("ps:buy", user_id=101)
    await season_pass_handlers.cb_pass(q, botmod.app)  # type: ignore[arg-type]
    kwargs = app.bot.send_invoice.await_args.kwargs
    assert app.bot.send_invoice.await_args.args[0] == 101
    assert kwargs["currency"] == "XTR"
    assert kwargs["payload"].startswith("pass:101:")
    q.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_pass_claim_with_nothing_to_claim_shows_alert(app: App, monkeypatch) -> None:
    monkeypatch.setattr("tezmafia.modules.season_pass.domain.season_pass.active", lambda season: True)
    q = _query("ps:claim", user_id=777)
    await season_pass_handlers.cb_pass(q, botmod.app)  # type: ignore[arg-type]
    assert q.answer.await_args.kwargs["show_alert"] is True
    q.message.edit_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_pass_inactive_season_only_answers(app: App, monkeypatch) -> None:
    monkeypatch.setattr("tezmafia.modules.season_pass.domain.season_pass.active", lambda season: False)
    monkeypatch.setattr(season_pass_handlers, "active", lambda season: False)  # the handler imports active by name
    q = _query("ps:buy")
    await season_pass_handlers.cb_pass(q, botmod.app)  # type: ignore[arg-type]
    q.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_pass_unknown_action_only_answers(app: App, monkeypatch) -> None:
    monkeypatch.setattr("tezmafia.modules.season_pass.domain.season_pass.active", lambda season: True)
    q = _query("ps:other")
    await season_pass_handlers.cb_pass(q, botmod.app)  # type: ignore[arg-type]
    q.answer.assert_awaited_once_with()


# --- /skins and sk: callbacks ---------------------------------------------


@pytest.mark.asyncio
async def test_skins_command_sends_photo_with_skin_keyboard(app: App, monkeypatch) -> None:
    photo = AsyncMock()
    monkeypatch.setattr(botmod, "_answer_with_photo", photo)
    monkeypatch.setattr(chat_handlers, "_answer_with_photo", photo)
    monkeypatch.setattr(progress_handlers, "_answer_with_photo", photo)
    monkeypatch.setattr(shop_handlers, "_answer_with_photo", photo)
    m = _msg(101)
    await shop_handlers.cmd_skins(m, botmod.app)  # type: ignore[arg-type]
    assert photo.await_args.args[1] == "raven/skins/preview.jpg"


@pytest.mark.asyncio
async def test_skin_off_removes_skin_and_edits_caption(app: App) -> None:
    q = _query("sk:off", user_id=101)
    await shop_handlers.cb_skin(q, botmod.app)  # type: ignore[arg-type]
    q.answer.assert_awaited_once()
    assert q.answer.await_args.kwargs["show_alert"] is True
    q.message.edit_caption.assert_awaited_once()


@pytest.mark.asyncio
async def test_skin_edit_failure_falls_back_to_new_message(app: App) -> None:
    q = _query("sk:off", user_id=101)
    q.message.edit_caption = AsyncMock(side_effect=TelegramBadRequest(method=MagicMock(), message="no"))
    await shop_handlers.cb_skin(q, botmod.app)  # type: ignore[arg-type]
    q.message.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_skin_buy_without_gems_says_no_gems(app: App) -> None:
    from tezmafia.modules.shop.domain.shop import SKINS

    skin = next(iter(SKINS))
    q = _query(f"sk:{skin}", user_id=101)
    await shop_handlers.cb_skin(q, botmod.app)  # type: ignore[arg-type]
    lang = await shared_common._lang(botmod.app, 101)
    assert q.answer.await_args.args[0] == t(lang, "gems.no_gems")


@pytest.mark.asyncio
async def test_skin_unknown_code_only_answers(app: App) -> None:
    q = _query("sk:not-a-skin")
    await shop_handlers.cb_skin(q, botmod.app)  # type: ignore[arg-type]
    q.answer.assert_awaited_once_with()
    q.message.edit_caption.assert_not_awaited()


# --- /refund (owner only) -------------------------------------------------


@pytest.mark.asyncio
async def test_refund_ignored_for_non_owner(app: App) -> None:
    m = _msg(user_id=app.settings.owner_id + 1)
    await legal_handlers.cmd_refund(m, _cmd("CH1"), botmod.app)  # type: ignore[arg-type]
    m.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_refund_without_charge_id_reports_not_found(app: App) -> None:
    m = _msg(user_id=app.settings.owner_id)
    await legal_handlers.cmd_refund(m, _cmd(None), botmod.app)  # type: ignore[arg-type]
    assert m.answer.await_args.args[0].startswith("Topilmadi")


@pytest.mark.asyncio
async def test_refund_telegram_rejection_is_reported(app: App, monkeypatch) -> None:
    pay = SimpleNamespace(user_id=5, product="pack", stars=50)
    monkeypatch.setattr(app.store, "refund", AsyncMock(return_value=pay))
    app.bot.refund_star_payment = AsyncMock(side_effect=TelegramAPIError(method=MagicMock(), message="rejected"))  # type: ignore[method-assign]
    m = _msg(user_id=app.settings.owner_id)
    await legal_handlers.cmd_refund(m, _cmd("CH1"), botmod.app)  # type: ignore[arg-type]
    assert "Telegram rad etdi" in m.answer.await_args.args[0]


@pytest.mark.asyncio
async def test_refund_subscription_product_cancels_subscription(app: App, monkeypatch) -> None:
    pay = SimpleNamespace(user_id=5, product="vip", stars=100)
    monkeypatch.setattr(app.store, "refund", AsyncMock(return_value=pay))
    app.bot.refund_star_payment = AsyncMock()  # type: ignore[method-assign]
    app.bot.edit_user_star_subscription = AsyncMock()  # type: ignore[method-assign]
    m = _msg(user_id=app.settings.owner_id)
    await legal_handlers.cmd_refund(m, _cmd("CH1"), botmod.app)  # type: ignore[arg-type]
    app.bot.edit_user_star_subscription.assert_awaited_once_with(5, "CH1", is_canceled=True)
    assert m.answer.await_args.args[0] == "Qaytarildi: 100⭐ → 5 (vip)"


@pytest.mark.asyncio
async def test_refund_one_off_product_does_not_cancel_subscription(app: App, monkeypatch) -> None:
    pay = SimpleNamespace(user_id=5, product="pack", stars=50)
    monkeypatch.setattr(app.store, "refund", AsyncMock(return_value=pay))
    app.bot.refund_star_payment = AsyncMock()  # type: ignore[method-assign]
    app.bot.edit_user_star_subscription = AsyncMock()  # type: ignore[method-assign]
    m = _msg(user_id=app.settings.owner_id)
    await legal_handlers.cmd_refund(m, _cmd("CH2"), botmod.app)  # type: ignore[arg-type]
    app.bot.edit_user_star_subscription.assert_not_awaited()
    assert m.answer.await_args.args[0] == "Qaytarildi: 50⭐ → 5 (pack)"


# --- sub: schedule subscription callback ----------------------------------


@pytest.mark.asyncio
async def test_subscribe_callback_rejects_non_numeric_payload(app: App) -> None:
    q = _query("sub:abc")
    await schedule_handlers.cb_subscribe(q, botmod.app)  # type: ignore[arg-type]
    q.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_subscribe_callback_rejects_negative_chat_id(app: App) -> None:
    # the payload must be all digits: a negative (supergroup) id is refused as before
    q = _query("sub:-100")
    await schedule_handlers.cb_subscribe(q, botmod.app)  # type: ignore[arg-type]
    q.answer.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_subscribe_callback_success_and_unsubscribe_alerts(app: App, monkeypatch) -> None:
    lang = await shared_common._lang(botmod.app, 101)
    monkeypatch.setattr(app.store, "subscribe", AsyncMock(return_value=True))
    q = _query("sub:123", user_id=101)
    await schedule_handlers.cb_subscribe(q, botmod.app)  # type: ignore[arg-type]
    assert q.answer.await_args.args[0] == t(lang, "sched.subscribed")
    assert q.answer.await_args.kwargs["show_alert"] is False

    monkeypatch.setattr(app.store, "subscribe", AsyncMock(return_value=False))
    q2 = _query("sub:123", user_id=101)
    await schedule_handlers.cb_subscribe(q2, botmod.app)  # type: ignore[arg-type]
    assert q2.answer.await_args.args[0] == t(lang, "sched.off")
    assert q2.answer.await_args.kwargs["show_alert"] is True


def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the dm() waits instead of sleeping (no real time passes)."""
    waits: list[float] = []

    async def fake_sleep(seconds: float, *a: object, **k: object) -> None:
        waits.append(seconds)

    monkeypatch.setattr(botmod.asyncio, "sleep", fake_sleep)
    return waits


@pytest.mark.asyncio
async def test_dm_network_error_is_retried_once_after_one_second(app: App, monkeypatch) -> None:
    waits = _no_sleep(monkeypatch)
    send = AsyncMock(side_effect=[TelegramNetworkError(method=MagicMock(), message="reset"), None])
    monkeypatch.setattr(app.bot, "send_message", send)
    assert await app.dm(101, "hi") is True
    assert send.await_count == 2
    assert waits == [1]


@pytest.mark.asyncio
async def test_dm_network_error_twice_gives_up(app: App, monkeypatch) -> None:
    waits = _no_sleep(monkeypatch)
    send = AsyncMock(side_effect=TelegramNetworkError(method=MagicMock(), message="reset"))
    monkeypatch.setattr(app.bot, "send_message", send)
    assert await app.dm(101, "hi") is False
    assert send.await_count == 2
    assert waits == [1]


@pytest.mark.asyncio
async def test_dm_flood_wait_is_waited_out_then_sent_once_more(app: App, monkeypatch) -> None:
    from aiogram.exceptions import TelegramRetryAfter

    waits = _no_sleep(monkeypatch)
    send = AsyncMock(side_effect=[TelegramRetryAfter(method=MagicMock(), message="slow", retry_after=7), None])
    monkeypatch.setattr(app.bot, "send_message", send)
    assert await app.dm(101, "hi") is True
    assert send.await_count == 2
    assert waits == [7.5]


@pytest.mark.asyncio
async def test_dm_bad_request_is_not_retried(app: App, monkeypatch) -> None:
    waits = _no_sleep(monkeypatch)
    send = AsyncMock(side_effect=TelegramBadRequest(method=MagicMock(), message="chat not found"))
    monkeypatch.setattr(app.bot, "send_message", send)
    assert await app.dm(101, "hi") is False
    assert send.await_count == 1
    assert waits == []


@pytest.mark.asyncio
async def test_dm_uses_only_the_overall_limit_per_chat_is_not_tracked(app: App, monkeypatch) -> None:
    # Two game DMs to one player back to back: no per-chat 1/s wait (only mass sends and the schedule notice use it).
    _no_sleep(monkeypatch)
    monkeypatch.setattr(app.bot, "send_message", AsyncMock())
    assert await app.dm(101, "role") is True
    assert await app.dm(101, "instructions") is True
    assert app.send_limiter.tracked_chats == 0
