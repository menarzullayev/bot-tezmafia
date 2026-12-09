from __future__ import annotations

from typing import Any

from aiogram.types import DisabledButton, InlineKeyboardButton, InlineKeyboardMarkup

from tezmafia.modules.game.domain.engine import Game
from tezmafia.shared.emoji import icon
from tezmafia.shared.keyboards import _btn, add_group_url


def _start_button(game: Game, lang: str) -> InlineKeyboardButton:
    """Greyed out (Bot API 10.3 disabled button) until enough players sit at the table."""
    from tezmafia.shared.i18n import t

    label = t(lang, "btn.start")
    if len(game.players) < game.min_players:
        eid = icon("bolt")
        extra: dict[str, Any] = {"icon_custom_emoji_id": eid} if eid else {}
        return InlineKeyboardButton(
            text=f"{label} {len(game.players)}/{game.min_players}", disabled=DisabledButton(), **extra
        )
    return _btn(label, callback_data=f"s:{game.id}", style="success", emoji="bolt")


def my_role_kb(game: Game, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[[_btn(t(lang, "btn.my_role"), callback_data=f"me:{game.id}", emoji="lock")]]
    )


def lobby_kb(game: Game, bot_username: str, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    deep = f"https://t.me/{bot_username}?start=g_{game.id}"
    add = add_group_url(bot_username)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn(t(lang, "btn.join_dm"), url=deep, style="primary", emoji="door")],
            [
                _start_button(game, lang),
                _btn(t(lang, "btn.leave"), callback_data=f"l:{game.id}", style="danger", emoji="cancel"),
            ],
            [
                _btn(t(lang, "btn.link"), copy_text=deep, emoji="pin"),
                _btn(t(lang, "btn.add_group"), url=add, emoji="robot"),
            ],
            [_btn(t(lang, "btn.add_bot"), callback_data=f"ab:{game.id}", emoji="robot")],
        ]
    )


def player_buttons(
    game: Game,
    prefix: str,
    exclude_user: int | None = None,
    extra: list[list[InlineKeyboardButton]] | None = None,
    mark: str = "",
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for p in game.alive_players():
        if exclude_user and p.user_id == exclude_user:
            continue
        row.append(
            _btn(
                f"{mark}{p.seat}. {p.first_name[:12]}",
                callback_data=f"{prefix}:{game.id}:{p.seat}",
            )
        )
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if extra:
        rows.extend(extra)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def night_kb(game: Game, user_id: int) -> InlineKeyboardMarkup:
    p = game.by_user(user_id)
    if not p or not p.role:
        return InlineKeyboardMarkup(inline_keyboard=[])
    if p.role in {"mafia", "don"}:
        return player_buttons(game, "nm", exclude_user=user_id)
    if p.role == "detective":
        check = player_buttons(game, "nd", exclude_user=user_id)
        if game.night_no <= 1:
            return check
        shoot = player_buttons(game, "ns", exclude_user=user_id, mark="🔫 ")
        return InlineKeyboardMarkup(inline_keyboard=check.inline_keyboard + shoot.inline_keyboard)
    if p.role == "doctor":
        return player_buttons(game, "np")
    if p.role == "maniac":
        return player_buttons(game, "nk", exclude_user=user_id)
    if p.role == "hooker":
        return player_buttons(game, "nh", exclude_user=user_id)
    if p.role == "lawyer":
        return player_buttons(game, "nl")
    if p.role == "hobo":
        return player_buttons(game, "nb", exclude_user=user_id)
    if p.role == "journalist":
        return player_buttons(game, "nj", exclude_user=user_id)
    if p.role == "killer":
        return player_buttons(game, "ni", exclude_user=user_id)
    if p.role == "arsonist":
        return player_buttons(game, "na")
    if p.role == "crook":
        return player_buttons(game, "nc", exclude_user=user_id)
    if p.role == "snitch":
        return player_buttons(game, "nt", exclude_user=user_id)
    if p.shop_gun:
        return player_buttons(game, "ng", exclude_user=user_id, mark="🔫 ")
    return InlineKeyboardMarkup(inline_keyboard=[])


def lynch_kb(game: Game, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _btn(t(lang, "btn.lynch_yes"), callback_data=f"ly:{game.id}:1", style="danger", emoji="death"),
                _btn(t(lang, "btn.lynch_no"), callback_data=f"ly:{game.id}:0", style="success", emoji="check"),
            ]
        ]
    )


def vote_kb(game: Game, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    skip = [_btn(t(lang, "btn.vote_clear"), callback_data=f"vx:{game.id}", style="danger", emoji="cancel")]
    return player_buttons(game, "v", extra=[skip])


def rematch_kb(game: Game, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[[_btn(t(lang, "btn.rematch"), callback_data=f"rm:{game.id}", style="success", emoji="bolt")]]
    )
