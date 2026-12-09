from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup

from tezmafia.shared.keyboards import _btn


def shop_kb(lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.modules.shop.domain.shop import ITEMS, STAR_PACKS, VIP_STARS
    from tezmafia.shared.i18n import item_title, t

    rows = [
        [_btn(f"{item_title(lang, key)} — ${item['cost']}", callback_data=f"buy:{key}", emoji="star")]
        for key, item in ITEMS.items()
    ]
    packs = [
        _btn(t(lang, "btn.stars_pack", coins=coins, stars=stars), callback_data=f"st:{key}", style="primary")
        for key, (stars, coins) in STAR_PACKS.items()
    ]
    rows += [packs[i : i + 2] for i in range(0, len(packs), 2)]
    rows.append([_btn(t(lang, "btn.vip", stars=VIP_STARS), callback_data="st:vip", style="success", emoji="star")])
    rows.append([_btn(t(lang, "btn.gems_shop"), callback_data="m:gems", emoji="party")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def gems_kb(owned: list[str], worn: str, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.modules.shop.domain.shop import BADGES, SPECIAL_BADGES
    from tezmafia.shared.i18n import t

    rows = []
    shown = {**BADGES, **{k: v for k, v in SPECIAL_BADGES.items() if k in owned}}
    for key, (emoji, cost) in shown.items():
        label = (
            t(lang, "btn.badge_wear", icon=emoji) if key in owned else t(lang, "btn.badge_buy", icon=emoji, cost=cost)
        )
        rows.append([_btn(label, callback_data=f"gb:{key}", style="success" if emoji == worn else None)])
    if worn:
        rows.append([_btn(t(lang, "btn.badge_off"), callback_data="gb:off", emoji="cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def premium_kb(chat_id: int, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.modules.shop.domain.shop import GROUP_PREMIUM_STARS
    from tezmafia.shared.i18n import t

    label = t(lang, "btn.premium_buy", stars=GROUP_PREMIUM_STARS)
    return InlineKeyboardMarkup(inline_keyboard=[[_btn(label, callback_data=f"gp:{chat_id}", style="success")]])


def skins_kb(owned: list[str], worn: str, lang: str = "uz") -> InlineKeyboardMarkup:
    from tezmafia.modules.shop.domain.shop import SKIN_COST, SKINS
    from tezmafia.shared.i18n import t

    rows = []
    for key, mark in SKINS.items():
        name = f"{mark} {t(lang, f'skin.{key}')}"
        label = (
            t(lang, "btn.skin_wear", name=name) if key in owned else t(lang, "btn.skin_buy", name=name, cost=SKIN_COST)
        )
        rows.append([_btn(("✓ " if key == worn else "") + label, callback_data=f"sk:{key}")])
    if worn:
        rows.append([_btn(t(lang, "btn.skin_off"), callback_data="sk:off", emoji="cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)
