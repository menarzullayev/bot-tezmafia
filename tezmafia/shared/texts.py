from __future__ import annotations

from typing import Any

from tezmafia.shared.emoji import ce
from tezmafia.shared.i18n import lang_label, t


def countdown(deadline: float | None) -> str:
    """ "⏳ in 45 seconds" style relative time; the inner text is the fallback for old clients."""
    if not deadline:
        return ""
    import time

    left = max(0, int(deadline - time.time()))
    return f'⏳ <tg-time unix="{int(deadline)}" format="r">{left}s</tg-time>'


def roles_catalog(lang: str = "uz") -> str:
    return f"{ce('book')} <b>{t(lang, 'roles.catalog.title')}</b>\n{t(lang, 'roles.catalog.hint')}"


def help_html(lang: str = "uz") -> str:
    return f"{ce('book')} {t(lang, 'help.html')}"


def help_text(lang: str = "uz") -> str:
    return help_html(lang)


def start_reason(code: str, lang: str = "uz") -> str:
    key = {
        "not_lobby": "start.not_lobby",
        "too_few": "start.too_few",
        "dm_pending": "start.dm_pending",
    }.get(code)
    if not key:
        return code
    icon = {"not_lobby": "door", "too_few": "group", "dm_pending": "lock"}[code]
    return f"{ce(icon)} {t(lang, key)}"


def action_reason(code: str, lang: str = "uz") -> str:
    icons = {
        "not_night": "night",
        "not_voting": "vote",
        "dead": "death",
        "bad_target": "cross",
        "no_teamkill": "mafia",
        "no_action": "info",
        "no_self": "cancel",
        "cleared": "check",
        "lobby_closed": "door",
        "full": "group",
        "self_used": "shield",
        "blocked": "wave",
        "not_lynch": "vote",
        "not_lobby": "door",
        "no_extend": "timer",
        "no_first_shoot": "search",
        "no_item": "cancel",
        "no_money": "warning",
        "bought": "check",
        "already_queued": "info",
    }
    key = f"action.{code}"
    if code not in icons:
        return code
    return f"{ce(icons[code])} {t(lang, key)}"


def dm_opened(lang: str = "uz") -> str:
    return f"{ce('check')} {t(lang, 'dm.opened')}"


def cancelled(lang: str = "uz") -> str:
    return f"{ce('cancel')} {t(lang, 'cancelled')}"


def picked(label: str, lang: str = "uz") -> str:
    return f"{ce('check')} {t(lang, 'picked', label=label)}"


def voted(label: str, lang: str = "uz") -> str:
    return f"{ce('vote')} {t(lang, 'voted', label=label)}"


def date_tag(ts: float) -> str:
    """A date shown in the reader's own locale (date_time entity, short date)."""
    import time

    return f'<tg-time unix="{int(ts)}" format="d">{time.strftime("%Y-%m-%d", time.localtime(ts))}</tg-time>'


def recruiter_tag(titled: bool, lang: str = "uz") -> str:
    """' 🤝 Qorashahar recruiter' next to a name, or nothing."""
    return f" 🤝 {t(lang, 'recruiter.title')}" if titled else ""


def source_lines(rows: list[dict[str, Any]], lang: str = "uz") -> list[str]:
    from html import escape

    if not rows:
        return [t(lang, "funnel.sources_empty")]
    return [
        t(lang, "funnel.source_row", source=escape(r["source"]), new=r["new"], played=r["played"], full=r["full"])
        for r in rows
    ]


def funnel_lines(f: dict[str, Any], lang: str = "uz") -> list[str]:
    """Funnel rows with the share of the previous step (lobby → started → finished)."""

    def pct(a: int, b: int) -> str:
        return f" ({round(100 * a / b)}%)" if b else ""

    return [
        f"{t(lang, 'funnel.added')}: {f['added']}",
        f"{t(lang, 'funnel.lobbies')}: {f['lobbies']}",
        f"{t(lang, 'funnel.started')}: {f['started']}{pct(f['started'], f['lobbies'])}",
        f"{t(lang, 'funnel.finished')}: {f['finished']}{pct(f['finished'], f['started'])}",
        f"{t(lang, 'funnel.repeat')}: {f['repeat']}",
    ]


def weekly_digest(week: str, games: int, players: int, winners: list[Any], clans: list[Any], lang: str = "uz") -> str:
    from html import escape

    lines = [f"<b>{t(lang, 'news.title', week=week)}</b>", t(lang, "news.stats", games=games, players=players)]
    if winners:
        lines += ["", t(lang, "news.tour")]
        lines += [
            f"{medal} {escape(name)} — {pts}"
            for medal, (_, name, pts) in zip(("🥇", "🥈", "🥉"), winners, strict=False)
        ]
    if clans:
        lines += ["", t(lang, "news.clans")]
        lines += [f"{i}. {escape(n)} — {w} · 👥{m}" for i, (n, m, w) in enumerate(clans[:5], start=1)]
    lines += ["", t(lang, "news.cta")]
    return "\n".join(lines)


def group_stats_text(stats: dict[str, Any], season: str, lang: str = "uz") -> str:
    from html import escape

    lines = [
        f"{ce('group')} <b>{t(lang, 'gs.title')}</b>",
        t(lang, "gs.games", n=stats["games"]),
        t(lang, "gs.players", n=stats["players"]),
    ]
    if stats["results"]:
        lines += ["", t(lang, "gs.results")]
        lines += [f"• {t(lang, f'go.short.{w}').rstrip('.')} — {n}" for w, n in stats["results"]]
    if stats["top"]:
        lines += ["", f"<b>{t(lang, 'gs.top')}</b> ({season})"]
        lines += [f"{i}. {escape(n)} — {w}/{g}" for i, (n, g, w) in enumerate(stats["top"], start=1)]
    return "\n".join(lines)


def settings_text(lang: str) -> str:
    return f"{ce('info')} <b>{t(lang, 'settings.title')}</b>\n{t(lang, 'settings.body', label=lang_label(lang))}"


def lang_switched(lang: str) -> str:
    return f"{ce('check')} {t(lang, 'lang.switched', label=lang_label(lang))}"


def host_menu_text(lang: str = "uz") -> str:
    return f"{ce('lock')} {t(lang, 'host.menu')}"


def chats_text(n: int, lang: str = "uz") -> str:
    if n <= 0:
        return f"{ce('info')} {t(lang, 'chats.empty')}"
    return f"{ce('door')} {t(lang, 'chats.list', n=n)}"


def extended(seconds: int, lang: str = "uz") -> str:
    return f"{ce('timer')} {t(lang, 'extended', seconds=seconds)}"


def next_phase(lang: str = "uz") -> str:
    return f"{ce('bolt')} {t(lang, 'next_phase')}"


def detective_result(label: str, is_mafia: bool, lang: str = "uz") -> str:
    key = "detective.mafia" if is_mafia else "detective.town"
    icon = "mafia" if is_mafia else "town"
    return f"{ce(icon)} {t(lang, key, label=label)}"


def journalist_result(label: str, visitors: list[str], helper: bool, lang: str = "uz") -> str:
    who = ", ".join(visitors) if visitors else t(lang, "journalist.none")
    kind = t(lang, "journalist.helper") if helper else t(lang, "journalist.plain")
    return f"{ce('search')} {t(lang, 'journalist.line', label=label, who=who, kind=kind)}"


def _legal_url(kind: str, lang: str) -> str:
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "legal_urls.json"
    try:
        urls: dict[str, str] = json.loads(path.read_text(encoding="utf-8")).get(kind, {})
    except OSError, ValueError:
        return ""
    # Full pages exist in uz, ru, en; the other locales read the closest one.
    fallback = {"kg": "ru", "kz": "ru", "tj": "ru", "ua": "ru"}.get(lang, "en")
    return urls.get(lang) or urls.get(fallback) or urls.get("en", "")


def privacy_text(lang: str = "uz", days: int = 90) -> str:
    return f"{ce('lock')} {t(lang, 'legal.privacy', days=days, url=_legal_url('privacy', lang))}"


def terms_text(lang: str = "uz") -> str:
    return f"{ce('book')} {t(lang, 'legal.terms', url=_legal_url('terms', lang))}"


def config_text(cfg: dict[str, Any], lang: str = "uz") -> str:
    def flag(on: bool) -> str:
        return "✅" if on else "❌"

    mode = cfg["mode"]
    body = t(
        lang,
        "config.body",
        mode=t(lang, f"mode.{mode}"),
        desc=t(lang, f"mode.{mode}.d"),
        reveal=flag(cfg["reveal"] and mode != "secret"),
        mute=flag(cfg["mute"]),
        day=cfg["day"],
        night=cfg["night"],
    )
    extra = t(lang, "config.extra", anon=flag(cfg.get("anon", False)), off=len(cfg.get("off", [])))
    return f"⚙️ <b>{t(lang, 'config.title')}</b>\n{body}\n{extra}"


def progress_dm(new_keys: list[str], level_up: int | None, lang: str = "uz") -> str:
    lines = [f"🏅 <b>{t(lang, 'ach.unlocked')}</b>: {t(lang, f'ach.{k}')}" for k in new_keys]
    if level_up:
        lines.append(f"⭐ <b>{t(lang, 'lvl.up', level=level_up)}</b>")
    return "\n".join(lines)


def quest_lines(keys: list[str], lang: str = "uz") -> list[str]:
    return [f"✅ {t(lang, 'quests.done', quest=t(lang, 'q.' + k))}" for k in keys]
