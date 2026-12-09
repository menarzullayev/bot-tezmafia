from __future__ import annotations

from typing import Any

from tezmafia.shared.i18n import t


def tier_rewards(tier: Any, lang: str = "uz") -> str:
    """'+150 coins, 🤝 badge' for one referral tier."""
    from tezmafia.modules.shop.domain.shop import SPECIAL_BADGES

    parts = []
    if tier.coins:
        parts.append(t(lang, "reward.coins", n=tier.coins))
    if tier.gems:
        parts.append(t(lang, "reward.gems", n=tier.gems))
    if tier.badge:
        parts.append(t(lang, "reward.badge", icon=SPECIAL_BADGES[tier.badge][0]))
    if tier.title:
        parts.append(t(lang, "reward.title", title=t(lang, "recruiter.title")))
    return ", ".join(parts)


def invite_progress(qualified: int, nxt: Any, lang: str = "uz") -> str:
    if nxt is None:
        return t(lang, "invite.progress_max", q=qualified)
    return t(lang, "invite.progress", q=qualified, next=nxt.invites, rewards=tier_rewards(nxt, lang))
