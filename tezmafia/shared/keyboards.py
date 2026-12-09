from __future__ import annotations

from typing import Any

from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup

from tezmafia.shared.emoji import icon


def _btn(
    text: str,
    *,
    callback_data: str | None = None,
    url: str | None = None,
    style: str | None = None,
    emoji: str | None = None,
    copy_text: str | None = None,
) -> InlineKeyboardButton:
    kwargs: dict[str, Any] = {"text": text}
    if callback_data:
        kwargs["callback_data"] = callback_data
    if url:
        kwargs["url"] = url
    if style:
        kwargs["style"] = style
    eid = icon(emoji) if emoji else None
    if eid:
        kwargs["icon_custom_emoji_id"] = eid
    if copy_text:
        kwargs["copy_text"] = CopyTextButton(text=copy_text)
    return InlineKeyboardButton(**kwargs)


def add_group_url(bot_username: str) -> str:
    return (
        f"https://t.me/{bot_username}?startgroup=mafia&admin=restrict_members+pin_messages+delete_messages+invite_users"
    )


def host_kb(bot_username: str, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn(t(lang, "btn.add_group"), url=add_group_url(bot_username), emoji="robot")],
            [_btn(t(lang, "btn.enter"), callback_data="m:chats", style="primary", emoji="door")],
            [_btn(t(lang, "btn.lang"), callback_data="m:lang", emoji="info")],
            [
                _btn(t(lang, "btn.profile"), callback_data="m:profile", emoji="search"),
                _btn(t(lang, "btn.roles"), callback_data="m:roles", emoji="book"),
            ],
        ]
    )


def menu_kb(lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _btn(t(lang, "btn.profile"), callback_data="m:profile", emoji="search"),
                _btn(t(lang, "btn.shop"), callback_data="m:shop", emoji="star"),
            ],
            [_btn(t(lang, "btn.enter"), callback_data="m:chats", emoji="door")],
            [
                _btn(t(lang, "btn.roles"), callback_data="m:roles", emoji="book"),
                _btn(t(lang, "btn.lang"), callback_data="m:lang", emoji="info"),
            ],
        ]
    )


def link_kb(text: str, url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_btn(text, url=url, style="success", emoji="star")]])


def lang_kb(lang: str = "uz", recruiter_hidden: bool | None = None) -> InlineKeyboardMarkup:
    """Language buttons; in a private chat `recruiter_hidden` adds the leaderboard visibility toggle."""
    from tezmafia.shared.i18n import LANGS, t

    current = lang if lang in LANGS else "uz"
    rows = [
        [_btn(label, callback_data=f"lang:{code}", style="primary" if code == current else None)]
        for code, label in LANGS.items()
    ]
    if recruiter_hidden is not None:
        key = "btn.recruit_hidden" if recruiter_hidden else "btn.recruit_shown"
        rows.append([_btn(t(lang, key), callback_data="rec:toggle")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def delete_kb(lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _btn(t(lang, "btn.delete_yes"), callback_data="del:yes", style="danger", emoji="warning"),
                _btn(t(lang, "btn.delete_no"), callback_data="del:no", emoji="cancel"),
            ]
        ]
    )


def config_kb(cfg: dict[str, Any], lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    def mode_btn(key: str) -> InlineKeyboardButton:
        chosen = cfg["mode"] == key
        return _btn(
            ("● " if chosen else "") + t(lang, f"mode.{key}"),
            callback_data=f"cfg:mode:{key}",
            style="success" if chosen else None,
        )

    def toggle(label: str, on: bool, key: str) -> InlineKeyboardButton:
        return _btn(f"{'✅' if on else '❌'} {label}", callback_data=f"cfg:{key}")

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [mode_btn("classic"), mode_btn("chaos")],
            [mode_btn("secret"), mode_btn("fast")],
            [
                toggle(t(lang, "btn.cfg_reveal"), cfg["reveal"], "reveal"),
                toggle(t(lang, "btn.cfg_mute"), cfg["mute"], "mute"),
            ],
            [
                _btn(t(lang, "btn.cfg_day", n=cfg["day"]), callback_data="cfg:day", emoji="day"),
                _btn(t(lang, "btn.cfg_night", n=cfg["night"]), callback_data="cfg:night", emoji="night"),
            ],
            [
                toggle(t(lang, "btn.cfg_anon"), cfg.get("anon", False), "anon"),
                _btn(f"🎭 {t(lang, 'btn.cfg_roles')}", callback_data="cfg:roles"),
            ],
        ]
    )


def top_kb(view: str, in_group: bool, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    views = ["season", "group", "all", "recruit"] if in_group else ["season", "all", "recruit"]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _btn(t(lang, f"btn.top_{v}"), callback_data=f"top:{v}", style="primary" if v == view else None)
                for v in views
            ]
        ]
    )


def remind_kb(schedule_id: int, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn(t(lang, "btn.remind"), callback_data=f"sub:{schedule_id}", style="primary", emoji="timer")]
        ]
    )


def invite_kb(link: str, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(inline_keyboard=[[_btn(t(lang, "btn.link"), copy_text=link, emoji="pin")]])


def share_kb(lang: str = "uz") -> InlineKeyboardMarkup:
    """Opens the chat picker with the bot's inline mode pre-filled with "card"."""
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t(lang, "btn.share"), switch_inline_query="card")]]
    )


def invite_inline_kb(bot_username: str, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.shared.i18n import t

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_btn(t(lang, "btn.add_group"), url=add_group_url(bot_username), emoji="robot")],
            [_btn(t(lang, "app.open"), url=f"https://t.me/{bot_username}?start=app", emoji="door")],
        ]
    )
