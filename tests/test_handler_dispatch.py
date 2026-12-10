"""The dispatcher's routing is behaviour; these tests pin it without fixing where a handler lives (L3 PR 4).

Checks, all through the real dispatcher with the handler bodies replaced by recorders (filters, routers and their
registration stay the real ones):
1. DISPATCH: a real Update for every command and alias (private and group), every callback prefix, plain text (private
   and group), successful_payment, pre_checkout_query, inline_query and my_chat_member. The handler reached must equal
   TABLE, which was recorded on origin/main 4f381bd, before any handler moved.
2. ERROR: a handler that raises reaches the error handler.
3. GROUP: a command in a group reaches the command, never night_delete (the catch-all for group messages).
4. ROWS: the set of (observer, handler name, decorator arguments) is the one recorded at 4f381bd. Set equality: moving
   handlers between routers keeps the same routing set; the order is covered by the dispatch checks above.
5. PREFIXES: no registered callback prefix is a prefix of another (an overlap would make one of them unreachable).
"""

import ast
import asyncio
import inspect
import sys
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import Update

from tezmafia.runtime import routing as bot_mod

ROWS: list[tuple[str, str, str]] = [
    ("message", "cmd_mafia", "message(Command('mafia', 'newgame', 'game'))"),
    ("message", "cmd_join", "message(Command('join'))"),
    ("message", "cmd_cancel", "message(Command('cancel', 'stopmafia', 'stop'))"),
    ("message", "cmd_status", "message(Command('status'))"),
    ("message", "cmd_roles", "message(Command('roles'))"),
    ("message", "cmd_leave", "message(Command('leave'))"),
    ("message", "cmd_extend", "message(Command('extend', 'prolong'))"),
    ("message", "cmd_next", "message(Command('next'))"),
    ("message", "cmd_top", "message(Command('top'))"),
    ("message", "cmd_history", "message(Command('history'))"),
    ("message", "cmd_profile", "message(Command('profile'))"),
    ("message", "cmd_shop", "message(Command('shop'))"),
    ("message", "cmd_buy", "message(Command('buy'))"),
    ("message", "cmd_chats", "message(Command('chats', 'enter'))"),
    ("message", "cmd_settings", "message(Command('settings', 'lang'))"),
    ("message", "cmd_help", "message(Command('help'))"),
    ("message", "cmd_config", "message(Command('config'))"),
    ("message", "cmd_app", "message(Command('app'))"),
    ("message", "cmd_daily", "message(Command('daily'))"),
    ("message", "cmd_quests", "message(Command('quests'))"),
    ("message", "cmd_invite", "message(Command('invite'))"),
    ("message", "cmd_schedule", "message(Command('schedule'))"),
    ("message", "cmd_clan", "message(Command('clan'))"),
    ("message", "cmd_tournament", "message(Command('tournament'))"),
    ("message", "cmd_kick", "message(Command('kick'))"),
    ("message", "cmd_ban", "message(Command('ban'))"),
    ("message", "cmd_unban", "message(Command('unban'))"),
    ("message", "cmd_groupstats", "message(Command('groupstats'))"),
    ("message", "cmd_pass", "message(Command('pass'))"),
    ("message", "cmd_premium", "message(Command('premium'))"),
    ("message", "cmd_addbot", "message(Command('addbot'))"),
    ("message", "cmd_skins", "message(Command('skins'))"),
    ("message", "cmd_weekly", "message(Command('weekly'))"),
    ("message", "cmd_privacy", "message(Command('privacy'))"),
    ("message", "cmd_terms", "message(Command('terms'))"),
    ("message", "cmd_paysupport", "message(Command('paysupport'))"),
    ("message", "cmd_deletemydata", "message(Command('deletemydata'))"),
    ("message", "cmd_startgame", "message(Command('startgame'))"),
    ("message", "cmd_action", "message(Command('action'))"),
    ("message", "cmd_vote", "message(Command('vote'))"),
    ("message", "cmd_start", "message(CommandStart())"),
    ("message", "on_paid", "message(F.successful_payment)"),
    ("message", "cmd_refund", "message(Command('refund'))"),
    ("message", "on_last_words", "message(F.chat.type == ChatType.PRIVATE, F.text, ~F.text.startswith('/'))"),
    ("message", "night_delete", "message(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}))"),
    ("inline_query", "on_inline", "inline_query()"),
    ("callback_query", "cb_role_card", "callback_query(F.data.startswith('hr:'))"),
    ("callback_query", "cb_top", "callback_query(F.data.startswith('top:'))"),
    ("callback_query", "cb_recruiter_toggle", "callback_query(F.data == 'rec:toggle')"),
    ("callback_query", "cb_config", "callback_query(F.data.startswith('cfg:'))"),
    ("callback_query", "cb_config_role", "callback_query(F.data.startswith('cfr:'))"),
    ("callback_query", "cb_rematch", "callback_query(F.data.startswith('rm:'))"),
    ("callback_query", "cb_subscribe", "callback_query(F.data.startswith('sub:'))"),
    ("callback_query", "cb_pass", "callback_query(F.data.startswith('ps:'))"),
    ("callback_query", "cb_premium", "callback_query(F.data.startswith('gp:'))"),
    ("callback_query", "cb_addbot", "callback_query(F.data.startswith('ab:'))"),
    ("callback_query", "cb_skin", "callback_query(F.data.startswith('sk:'))"),
    ("callback_query", "cb_delete", "callback_query(F.data.startswith('del:'))"),
    ("callback_query", "cb_start", "callback_query(F.data.startswith('s:'))"),
    ("callback_query", "cb_leave", "callback_query(F.data.startswith('l:'))"),
    ("callback_query", "cb_night", "callback_query(F.data.regexp('^n[a-z]:'))"),
    ("callback_query", "cb_vote", "callback_query(F.data.startswith('v:'))"),
    ("callback_query", "cb_vote_clear", "callback_query(F.data.startswith('vx:'))"),
    ("callback_query", "cb_my_role", "callback_query(F.data.startswith('me:'))"),
    ("callback_query", "cb_lynch", "callback_query(F.data.startswith('ly:'))"),
    ("callback_query", "cb_lang", "callback_query(F.data.startswith('lang:'))"),
    ("callback_query", "cb_menu", "callback_query(F.data.startswith('m:'))"),
    ("callback_query", "cb_buy", "callback_query(F.data.startswith('buy:'))"),
    ("callback_query", "cb_stars", "callback_query(F.data.startswith('st:'))"),
    ("callback_query", "cb_badge", "callback_query(F.data.startswith('gb:'))"),
    ("pre_checkout_query", "on_pre_checkout", "pre_checkout_query()"),
    ("my_chat_member", "on_my_member", "my_chat_member()"),
    ("error", "on_error", "errors()"),
]

TABLE: list[tuple[str, str]] = [
    ("callback regexp '^n[a-z]:'", "cb_night"),
    ("private /mafia", "cmd_mafia"),
    ("group /mafia", "cmd_mafia"),
    ("private /newgame", "cmd_mafia"),
    ("group /newgame", "cmd_mafia"),
    ("private /game", "cmd_mafia"),
    ("group /game", "cmd_mafia"),
    ("private /join", "cmd_join"),
    ("group /join", "cmd_join"),
    ("private /cancel", "cmd_cancel"),
    ("group /cancel", "cmd_cancel"),
    ("private /stopmafia", "cmd_cancel"),
    ("group /stopmafia", "cmd_cancel"),
    ("private /stop", "cmd_cancel"),
    ("group /stop", "cmd_cancel"),
    ("private /status", "cmd_status"),
    ("group /status", "cmd_status"),
    ("private /roles", "cmd_roles"),
    ("group /roles", "cmd_roles"),
    ("private /leave", "cmd_leave"),
    ("group /leave", "cmd_leave"),
    ("private /extend", "cmd_extend"),
    ("group /extend", "cmd_extend"),
    ("private /prolong", "cmd_extend"),
    ("group /prolong", "cmd_extend"),
    ("private /next", "cmd_next"),
    ("group /next", "cmd_next"),
    ("private /top", "cmd_top"),
    ("group /top", "cmd_top"),
    ("private /history", "cmd_history"),
    ("group /history", "cmd_history"),
    ("private /profile", "cmd_profile"),
    ("group /profile", "cmd_profile"),
    ("private /shop", "cmd_shop"),
    ("group /shop", "cmd_shop"),
    ("private /buy", "cmd_buy"),
    ("group /buy", "cmd_buy"),
    ("private /chats", "cmd_chats"),
    ("group /chats", "cmd_chats"),
    ("private /enter", "cmd_chats"),
    ("group /enter", "cmd_chats"),
    ("private /settings", "cmd_settings"),
    ("group /settings", "cmd_settings"),
    ("private /lang", "cmd_settings"),
    ("group /lang", "cmd_settings"),
    ("private /help", "cmd_help"),
    ("group /help", "cmd_help"),
    ("private /config", "cmd_config"),
    ("group /config", "cmd_config"),
    ("private /app", "cmd_app"),
    ("group /app", "cmd_app"),
    ("private /daily", "cmd_daily"),
    ("group /daily", "cmd_daily"),
    ("private /quests", "cmd_quests"),
    ("group /quests", "cmd_quests"),
    ("private /invite", "cmd_invite"),
    ("group /invite", "cmd_invite"),
    ("private /schedule", "cmd_schedule"),
    ("group /schedule", "cmd_schedule"),
    ("private /clan", "cmd_clan"),
    ("group /clan", "cmd_clan"),
    ("private /tournament", "cmd_tournament"),
    ("group /tournament", "cmd_tournament"),
    ("private /kick", "cmd_kick"),
    ("group /kick", "cmd_kick"),
    ("private /ban", "cmd_ban"),
    ("group /ban", "cmd_ban"),
    ("private /unban", "cmd_unban"),
    ("group /unban", "cmd_unban"),
    ("private /groupstats", "cmd_groupstats"),
    ("group /groupstats", "cmd_groupstats"),
    ("private /pass", "cmd_pass"),
    ("group /pass", "cmd_pass"),
    ("private /premium", "cmd_premium"),
    ("group /premium", "cmd_premium"),
    ("private /addbot", "cmd_addbot"),
    ("group /addbot", "cmd_addbot"),
    ("private /skins", "cmd_skins"),
    ("group /skins", "cmd_skins"),
    ("private /weekly", "cmd_weekly"),
    ("group /weekly", "cmd_weekly"),
    ("private /privacy", "cmd_privacy"),
    ("group /privacy", "cmd_privacy"),
    ("private /terms", "cmd_terms"),
    ("group /terms", "cmd_terms"),
    ("private /paysupport", "cmd_paysupport"),
    ("group /paysupport", "cmd_paysupport"),
    ("private /deletemydata", "cmd_deletemydata"),
    ("group /deletemydata", "cmd_deletemydata"),
    ("private /startgame", "cmd_startgame"),
    ("group /startgame", "cmd_startgame"),
    ("private /action", "cmd_action"),
    ("group /action", "cmd_action"),
    ("private /vote", "cmd_vote"),
    ("group /vote", "cmd_vote"),
    ("private /refund", "cmd_refund"),
    ("group /refund", "cmd_refund"),
    ("callback prefix 'hr:'", "cb_role_card"),
    ("callback prefix 'top:'", "cb_top"),
    ("callback exact 'rec:toggle'", "cb_recruiter_toggle"),
    ("callback prefix 'cfg:'", "cb_config"),
    ("callback prefix 'cfr:'", "cb_config_role"),
    ("callback prefix 'rm:'", "cb_rematch"),
    ("callback prefix 'sub:'", "cb_subscribe"),
    ("callback prefix 'ps:'", "cb_pass"),
    ("callback prefix 'gp:'", "cb_premium"),
    ("callback prefix 'ab:'", "cb_addbot"),
    ("callback prefix 'sk:'", "cb_skin"),
    ("callback prefix 'del:'", "cb_delete"),
    ("callback prefix 's:'", "cb_start"),
    ("callback prefix 'l:'", "cb_leave"),
    ("callback prefix 'v:'", "cb_vote"),
    ("callback prefix 'vx:'", "cb_vote_clear"),
    ("callback prefix 'me:'", "cb_my_role"),
    ("callback prefix 'ly:'", "cb_lynch"),
    ("callback prefix 'lang:'", "cb_lang"),
    ("callback prefix 'm:'", "cb_menu"),
    ("callback prefix 'buy:'", "cb_buy"),
    ("callback prefix 'st:'", "cb_stars"),
    ("callback prefix 'gb:'", "cb_badge"),
    ("private plain text", "on_last_words"),
    ("private successful_payment", "on_paid"),
    ("group plain text", "night_delete"),
    ("group successful_payment", "on_paid"),
    ("pre_checkout_query", "on_pre_checkout"),
    ("inline_query", "on_inline"),
    ("my_chat_member", "on_my_member"),
]

USER = {"id": 7, "is_bot": False, "first_name": "u"}
BOT_USER = {"id": 5, "is_bot": True, "first_name": "b"}


def _chat(kind: str) -> dict[str, Any]:
    if kind == "private":
        return {"id": 9, "type": "private"}
    return {"id": -100, "type": "supergroup", "title": "g"}


def _message(
    kind: str, text: str | None = None, entities: list[dict[str, Any]] | None = None, **extra: Any
) -> dict[str, Any]:
    msg: dict[str, Any] = {"message_id": 1, "date": 0, "chat": _chat(kind), "from": USER}
    if text is not None:
        msg["text"] = text
    if entities:
        msg["entities"] = entities
    msg.update(extra)
    return {"update_id": 1, "message": msg}


def _command(kind: str, alias: str) -> dict[str, Any]:
    text = "/" + alias
    return _message(kind, text, [{"type": "bot_command", "offset": 0, "length": len(text)}])


def _command_aliases(filt: str) -> list[str] | None:
    """Aliases of a message(Command(...)) row, or None for any other message filter."""
    call = ast.parse(filt, mode="eval").body
    inner = call.args[0] if isinstance(call, ast.Call) and call.args else None
    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name) and inner.func.id == "Command":
        return [ast.literal_eval(a) for a in inner.args]
    return None


def _cases() -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    for observer, _name, filt in ROWS:
        command = _command_aliases(filt) if observer == "message" else None
        if command:
            for alias in command:
                for kind in ("private", "group"):
                    out.append((f"{kind} /{alias}", _command(kind, alias)))
        if observer == "callback_query":
            expr = filt[len("callback_query(") : -1]
            if expr.startswith("F.data.startswith("):
                value = ast.literal_eval(expr[len("F.data.startswith(") : -1])
                data, label = value + "sample", f"callback prefix {value!r}"
            elif expr.startswith("F.data.regexp("):
                data, label = "na:sample", "callback regexp '^n[a-z]:'"  # the only pattern (cb_night)
            else:
                value = ast.literal_eval(expr.split("==", 1)[1].strip())
                data, label = value, f"callback exact {value!r}"
            callback = {
                "id": "1",
                "from": USER,
                "chat_instance": "x",
                "data": data,
                "message": _message("private")["message"],
            }
            out.append((label, {"update_id": 1, "callback_query": callback}))
    payment = {
        "currency": "XTR",
        "total_amount": 1,
        "invoice_payload": "x",
        "telegram_payment_charge_id": "a",
        "provider_payment_charge_id": "b",
    }
    for kind in ("private", "group"):
        out.append((f"{kind} plain text", _message(kind, "hello")))
        out.append((f"{kind} successful_payment", _message(kind, successful_payment=payment)))
    out.append(
        (
            "pre_checkout_query",
            {
                "update_id": 1,
                "pre_checkout_query": {
                    "id": "1",
                    "from": USER,
                    "currency": "XTR",
                    "total_amount": 1,
                    "invoice_payload": "x",
                },
            },
        )
    )
    out.append(
        ("inline_query", {"update_id": 1, "inline_query": {"id": "1", "from": USER, "query": "x", "offset": ""}})
    )
    member = {
        "chat": _chat("group"),
        "from": USER,
        "date": 0,
        "old_chat_member": {"user": BOT_USER, "status": "left"},
        "new_chat_member": {"user": BOT_USER, "status": "member"},
    }
    out.append(("my_chat_member", {"update_id": 1, "my_chat_member": member}))
    return out


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[list[str], set[str]]]:
    calls: list[str] = []
    raise_for: set[str] = set()

    def make(name: str) -> Any:
        async def stub(*_a: Any, **_k: Any) -> None:
            calls.append(name)
            if name in raise_for:
                raise RuntimeError(name)

        return stub

    for router in bot_mod.router.chain_tail:
        for observer in router.observers.values():
            for handler in observer.handlers:
                monkeypatch.setattr(handler, "callback", make(handler.callback.__qualname__))
    return calls, raise_for


_DISPATCHER: Dispatcher | None = None


def _dispatcher() -> Dispatcher:
    """The router attaches to one dispatcher for the life of the process; build it once."""
    global _DISPATCHER
    if _DISPATCHER is None:
        _DISPATCHER = Dispatcher()
        _DISPATCHER.include_router(bot_mod.router)
    return _DISPATCHER


@pytest.fixture
def feeder(recorder: tuple[list[str], set[str]]) -> Iterator[Any]:
    """One real Dispatcher per test (a router can be attached to one dispatcher only)."""
    calls, _raise_for = recorder
    dp = _dispatcher()
    bot = Bot(token="123456:TEST-TOKEN-NOT-REAL")

    def feed(upd: dict[str, Any]) -> list[str]:
        async def run() -> list[str]:
            calls.clear()
            await dp.feed_update(bot, Update.model_validate(upd))
            return list(calls[:2])

        return asyncio.run(run())

    yield feed
    asyncio.run(bot.session.close())


def test_dispatch_reaches_the_recorded_handler(recorder: tuple[list[str], set[str]], feeder: Any) -> None:
    expected = dict(TABLE)
    cases = _cases()
    assert len(cases) == len(TABLE)
    for label, upd in cases:
        assert feeder(upd) == [expected[label]], label


def test_error_in_a_command_reaches_on_error(recorder: tuple[list[str], set[str]], feeder: Any) -> None:
    _calls, raise_for = recorder
    raise_for.add("cmd_mafia")
    assert feeder(_command("private", "mafia")) == ["cmd_mafia", "on_error"]


def test_group_command_reaches_the_command_not_night_delete(recorder: tuple[list[str], set[str]], feeder: Any) -> None:
    for alias in ("mafia", "join", "status", "shop", "clan", "daily", "pass", "vote"):
        reached = feeder(_command("group", alias))
        assert reached, alias
        assert reached[0] != "night_delete", alias


def test_registered_rows_are_the_recorded_set() -> None:
    rows = []
    for router in bot_mod.router.chain_tail:
        for observer in router.observers.values():
            for handler in observer.handlers:
                for dec_attr, args in _decorator_rows(handler.callback):
                    rows.append((observer.event_name, handler.callback.__qualname__, f"{dec_attr}({args})"))
    assert len(rows) == len(ROWS) == 73
    assert sorted(rows) == sorted(ROWS)


def test_callback_prefixes_do_not_overlap() -> None:
    prefixes = [
        ast.literal_eval(filt[len("callback_query(F.data.startswith(") : -2])
        for observer, _name, filt in ROWS
        if observer == "callback_query" and filt.startswith("callback_query(F.data.startswith(")
    ]
    assert len(prefixes) == len(set(prefixes))
    for a in prefixes:
        for b in prefixes:
            assert a == b or not b.startswith(a), (a, b)


_SOURCES: dict[str, ast.Module] = {}


def _decorator_rows(callback: Any) -> list[tuple[str, str]]:
    module = callback.__module__
    if module not in _SOURCES:
        _SOURCES[module] = ast.parse(inspect.getsource(sys.modules[module]))
    for node in _SOURCES[module].body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == callback.__qualname__:
            out = []
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                    args = [ast.unparse(a) for a in dec.args]
                    args += [f"{k.arg}={ast.unparse(k.value)}" for k in dec.keywords]
                    out.append((dec.func.attr, ", ".join(args)))
            return out
    raise AssertionError(callback.__qualname__)


def test_moved_handlers_receive_app_through_the_dispatcher() -> None:
    """A feature handler takes `app` from dp["app"] (aiogram injects it by name).

    One message, one callback, one payment. The bodies are stubbed; the check is that the handler gets the object
    the dispatcher was given."""
    received: dict[str, object] = {}

    def spy(name: str) -> Any:
        async def stub(*_a: Any, **kwargs: Any) -> None:
            received[name] = kwargs.get("app")

        return stub

    targets = {
        "cmd_shop": ("message", "shop"),
        "cb_pass": ("callback_query", "season_pass"),
        "on_paid": ("message", "legal"),
    }
    handlers = {}
    for router in bot_mod.router.chain_tail:
        for observer in router.observers.values():
            for handler in observer.handlers:
                name = handler.callback.__qualname__
                if name in targets:
                    handlers[name] = handler
    assert set(handlers) == set(targets)
    originals = {name: h.callback for name, h in handlers.items()}
    dp = _dispatcher()
    for name, h in handlers.items():
        h.callback = spy(name)
    try:
        fake_app = SimpleNamespace(name="fake-app")
        dp["app"] = fake_app
        feeder_bot = Bot(token="123456:TEST-TOKEN-NOT-REAL")
        upd = _command("private", "shop")
        asyncio.run(dp.feed_update(feeder_bot, Update.model_validate(upd)))
        asyncio.run(
            dp.feed_update(
                feeder_bot,
                Update.model_validate(
                    {
                        "update_id": 2,
                        "callback_query": {
                            "id": "1",
                            "from": USER,
                            "chat_instance": "x",
                            "data": "ps:buy",
                            "message": _message("private")["message"],
                        },
                    }
                ),
            )
        )
        payment = {
            "currency": "XTR",
            "total_amount": 1,
            "invoice_payload": "x",
            "telegram_payment_charge_id": "a",
            "provider_payment_charge_id": "b",
        }
        asyncio.run(dp.feed_update(feeder_bot, Update.model_validate(_message("private", successful_payment=payment))))
        asyncio.run(feeder_bot.session.close())
        assert received == {"cmd_shop": fake_app, "cb_pass": fake_app, "on_paid": fake_app}
    finally:
        for name, h in handlers.items():
            h.callback = originals[name]
        dp.workflow_data.pop("app", None)
