"""Registration order of the real dispatcher is behaviour: aiogram runs the first handler whose filters match.

EXPECTED was dumped from origin/main 4f381bd (73 decorated handlers, in dispatch order: router, then its sub-routers
in include order). The test reads the same order from tezmafia.bot.router; it must pass unchanged after handlers move
between modules, because the rows hold the observer, the function name and the decorator arguments only.
"""

import ast
import inspect
import sys
from typing import Any

from aiogram import Dispatcher

import tezmafia.bot as bot_mod

EXPECTED: list[tuple[str, str, str]] = [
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

_SOURCES: dict[str, ast.Module] = {}


def _decorator_rows(callback: Any) -> list[tuple[str, str]]:
    module = callback.__module__
    if module not in _SOURCES:
        _SOURCES[module] = ast.parse(inspect.getsource(sys.modules[module]))
    for node in _SOURCES[module].body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == callback.__qualname__:
            rows = []
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                    args = [ast.unparse(a) for a in dec.args]
                    args += [f"{k.arg}={ast.unparse(k.value)}" for k in dec.keywords]
                    rows.append((dec.func.attr, ", ".join(args)))
            return rows
    raise AssertionError(f"{callback.__qualname__} is not a top-level def in {module}")


def _dispatch_rows() -> list[tuple[str, str, str]]:
    Dispatcher().include_router(bot_mod.router)  # the same registration run() performs
    rows = []
    for router in bot_mod.router.chain_tail:
        for observer in router.observers.values():
            for handler in observer.handlers:
                for event, args in _decorator_rows(handler.callback):
                    rows.append((observer.event_name, handler.callback.__qualname__, f"{event}({args})"))
    return rows


def test_registration_order_is_unchanged() -> None:
    assert _dispatch_rows() == EXPECTED
