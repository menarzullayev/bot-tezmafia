from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from tezmafia.modules.game.domain.engine import Game
from tezmafia.shared.keyboards import _btn, add_group_url


def roles_kb(lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.modules.game.domain.roles import Role
    from tezmafia.shared.i18n import role_title

    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for role in Role:
        row.append(_btn(role_title(lang, role.value), callback_data=f"hr:{role.value}", emoji="book"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def chats_kb(games: list[Game], bot_username: str, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import phase_label, t

    rows: list[list[InlineKeyboardButton]] = []
    for game in games[:8]:
        deep = f"https://t.me/{bot_username}?start=g_{game.id}"
        label = t(lang, "chats.table", phase=phase_label(lang, game.phase), n=len(game.players))
        rows.append([_btn(label, url=deep, emoji="door")])
    rows.append([_btn(t(lang, "btn.add_group"), url=add_group_url(bot_username), emoji="robot")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def config_roles_kb(off: list[str], lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.modules.game.domain.roles import SPECIALS
    from tezmafia.shared.i18n import role_title, t

    buttons = [
        _btn(f"{'❌' if key in off else '✅'} {role_title(lang, key)}", callback_data=f"cfr:{key}") for key in SPECIALS
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([_btn(t(lang, "btn.back"), callback_data="cfg:back", emoji="cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
