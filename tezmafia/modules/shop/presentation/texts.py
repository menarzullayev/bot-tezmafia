from __future__ import annotations

from typing import Any

from tezmafia.shared.emoji import ce
from tezmafia.shared.i18n import item_desc, item_title, t


def shop_text(coins: int, gems: int, inventory: dict[str, Any] | None = None, lang: str = "uz") -> str:
    from tezmafia.modules.shop.domain.shop import ITEMS

    lines = [
        f"{ce('star')} <b>{t(lang, 'shop.title')}</b>",
        t(lang, "shop.wallet", coins=coins, gems=gems),
        t(lang, "shop.howto"),
        "",
    ]
    for key, item in ITEMS.items():
        have = int((inventory or {}).get(key, 0) or 0)
        own = f" · {t(lang, 'shop.own', n=have)}" if have else ""
        lines.append(f"• <b>{item_title(lang, key)}</b> — ${item['cost']}{own}\n  {item_desc(lang, key)}")
    lines += ["", f"💎 {t(lang, 'stars.vip_desc')}", f"<i>{t(lang, 'stars.note')}</i>"]
    return "\n".join(lines)


def gems_text(gems: int, lang: str = "uz") -> str:
    return f"{ce('party')} <b>{t(lang, 'gems.title')}</b>\n{t(lang, 'gems.body', gems=gems)}"
