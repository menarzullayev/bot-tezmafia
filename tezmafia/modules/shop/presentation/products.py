from __future__ import annotations

import time

from tezmafia.modules.shop.domain.shop import (
    STAR_PACKS,
    VIP_STARS,
)
from tezmafia.shared.i18n import t


def _product(key: str, lang: str) -> tuple[str, str, int, int] | None:
    """(title, description, stars, coins) for a Stars product key, or None."""
    if key == "vip":
        return "TezMafia VIP", t(lang, "stars.inv_desc_vip"), VIP_STARS, 0
    if key == "pass":
        from tezmafia.modules.season_pass.domain.season_pass import PASS_STARS

        season = time.strftime("%Y-%m")
        return f"Qorashahar pass {season}", t(lang, "pass.inv_desc", season=season), PASS_STARS, 0
    if key == "gp":
        from tezmafia.modules.shop.domain.shop import GROUP_PREMIUM_STARS

        title = "TezMafia Premium"
        return title, t(lang, "premium.inv_desc", title=title), GROUP_PREMIUM_STARS, 0
    if key in STAR_PACKS:
        stars, coins = STAR_PACKS[key]
        return t(lang, "stars.inv_title_pack", coins=coins), t(lang, "stars.inv_desc_pack", coins=coins), stars, coins
    return None
