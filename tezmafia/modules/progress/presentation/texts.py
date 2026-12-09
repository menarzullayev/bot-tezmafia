from __future__ import annotations

from typing import Any

from tezmafia.modules.game.domain.engine import Game
from tezmafia.modules.game.domain.roles import Role
from tezmafia.shared.emoji import ce
from tezmafia.shared.i18n import item_title, role_title, t
from tezmafia.shared.texts import date_tag, recruiter_tag


def profile_text(
    name: str,
    games: int,
    wins: int,
    coins: int = 0,
    gems: int = 0,
    inventory: dict[str, Any] | None = None,
    next_role: str = "",
    lang: str = "uz",
    vip_until: float | None = None,
    badge: str = "",
    xp: int = 0,
    achievements: int = 0,
    fair: int | None = None,
    recruiter: bool = False,
) -> str:
    from html import escape

    from tezmafia.modules.shop.domain.shop import ITEMS

    shown = f"{escape(badge)} {name}" if badge else name
    lines = [
        f"{ce('search')} <b>{shown}</b>",
        f"{ce('group')} {t(lang, 'profile.games', n=games)}",
        f"{ce('party')} {t(lang, 'profile.wins', n=wins)}",
        f"{ce('star')} {t(lang, 'profile.wallet', coins=coins, gems=gems)}",
    ]
    if vip_until:
        lines.append(f"💎 {t(lang, 'profile.vip', date=date_tag(vip_until))}")
    if xp or achievements:
        from tezmafia.modules.progress.domain.progress import ACHIEVEMENTS, level_of

        lines.append(f"⭐ {t(lang, 'profile.level', level=level_of(xp), xp=xp)}")
        lines.append(f"🏅 {t(lang, 'profile.ach', n=achievements, total=len(ACHIEVEMENTS))}")
    if fair is not None:
        lines.append(f"🤝 {t(lang, 'profile.fair', score=fair)}")
    if recruiter:
        lines.append(f"📣 {t(lang, 'profile.recruiter', title=t(lang, 'recruiter.title'))}")
    bag = []
    for key, n in (inventory or {}).items():
        title = item_title(lang, key) if key in ITEMS else key
        bag.append(f"{title}×{n}")
    if bag:
        lines.append(f"{ce('lock')} {t(lang, 'profile.bag', bag=', '.join(bag))}")
    else:
        lines.append(f"{ce('info')} {t(lang, 'profile.bag_empty')}")
    if next_role:
        try:
            title = role_title(lang, Role(next_role).value)
        except ValueError:
            title = next_role
        lines.append(f"{ce('book')} {t(lang, 'profile.next', title=title)}")
    return "\n".join(lines)


def top_text(rows: list[tuple[str, int, int]], lang: str = "uz", title: str | None = None) -> str:
    from html import escape

    if not rows:
        return f"{ce('info')} {t(lang, 'top.empty')}"
    lines = [f"{ce('star')} <b>{escape(title) if title else t(lang, 'top.title')}</b>"]
    for i, (name, games, wins) in enumerate(rows, start=1):
        lines.append(t(lang, "top.row", i=i, name=escape(name), wins=wins, games=games))
    return "\n".join(lines)


def recruiters_text(rows: list[tuple[int, str, int, bool]], month: str, lang: str = "uz") -> str:
    from html import escape

    title = f"{ce('star')} <b>{t(lang, 'top.recruit', month=month)}</b>"
    if not rows:
        return f"{title}\n{t(lang, 'top.recruit_empty')}"
    lines = [title]
    for i, (_uid, name, n, titled) in enumerate(rows, start=1):
        lines.append(t(lang, "top.recruit_row", i=i, name=escape(name or "—"), tag=recruiter_tag(titled, lang), n=n))
    return "\n".join(lines)


def history_text(games: list[Game], lang: str = "uz") -> str:
    if not games:
        return f"{ce('info')} {t(lang, 'history.empty')}"
    lines = [f"{ce('book')} <b>{t(lang, 'history.title')}</b>"]
    for g in games:
        result = t(lang, f"go.short.{g.winner}") if g.winner else t(lang, "history.cancelled")
        lines.append("• " + t(lang, "history.row", date=date_tag(g.created_at), result=result, n=len(g.players)))
    return "\n".join(lines)
