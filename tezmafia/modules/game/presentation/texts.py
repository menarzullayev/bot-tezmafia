from __future__ import annotations

from tezmafia.modules.game.domain.engine import Game
from tezmafia.modules.game.domain.roles import Role, bag_for
from tezmafia.shared.emoji import ce
from tezmafia.shared.i18n import role_card_body, role_dm_body, role_title, t
from tezmafia.shared.texts import countdown


def lobby_text(game: Game, bot_username: str, lang: str = "uz") -> str:
    lines = [
        f"{ce('pin')} <b>{t(lang, 'lobby.title')}</b>",
        f"{ce('group')} {t(lang, 'lobby.slots', n=len(game.players), max=game.max_players, min=game.min_players)}",
    ]
    if game.mode != "classic":
        lines.append(f"🎲 {t(lang, 'mode.' + game.mode)} — {t(lang, 'mode.' + game.mode + '.d')}")
    lines.append("")
    for p in game.players:
        mark = ce("check") if p.dm_ok else ce("hourglass")
        dm = t(lang, "lobby.dm_ok") if p.dm_ok else t(lang, "lobby.dm_wait")
        lines.append(f"{p.seat}. {p.html_label()} — {mark} {dm}")
    pending = [p for p in game.players if not p.dm_ok]
    if pending:
        lines.append("")
        lines.append(f"{ce('lock')} {t(lang, 'lobby.pending')}")
        lines.append(f"https://t.me/{bot_username}?start=g_{game.id}")
    else:
        lines.append("")
        lines.append(f"{ce('bolt')} {t(lang, 'lobby.ready')}")
    if game.deadline:
        lines.append(countdown(game.deadline))
    return "\n".join(lines)


def roles_public(game: Game, lang: str = "uz") -> str:
    if game.mode == "chaos" or game.disabled_roles:
        # Chaos deals a random set: count what was actually dealt, not the classic table.
        from collections import Counter

        dealt = Counter(p.role for p in game.players if p.role)
        bits = " · ".join(f"{role_title(lang, r)}: {c}" for r, c in dealt.most_common())
    else:
        bag = bag_for(len(game.players))
        bits = " · ".join(f"{n}: {c}" for n, c in bag.public_counts(lang))
    return f"{ce('lock')} <b>{t(lang, 'roles.public')}</b>\n{bits}"


def role_dm(game: Game, user_id: int, lang: str = "uz") -> str:
    p = game.by_user(user_id)
    if not p or not p.role:
        return f"{ce('warning')} {t(lang, 'role.empty')}"
    role = Role(p.role)
    title = role_title(lang, role.value)
    icon = {
        Role.MAFIA: "mafia",
        Role.DON: "mafia",
        Role.LAWYER: "mafia",
        Role.JOURNALIST: "mafia",
        Role.KILLER: "mafia",
        Role.DETECTIVE: "search",
        Role.SERGEANT: "search",
        Role.SNITCH: "search",
        Role.DOCTOR: "shield",
        Role.MANIAC: "death",
        Role.HOOKER: "wave",
        Role.SUICIDE: "warning",
        Role.HOBO: "door",
        Role.LUCKY: "bolt",
        Role.KAMIKAZE: "bolt",
        Role.MAGE: "bolt",
        Role.MAYOR: "pin",
        Role.WEREWOLF: "town",
        Role.ARSONIST: "warning",
        Role.CROOK: "info",
        Role.CITIZEN: "town",
    }.get(role, "town")
    lines = [f"{ce(icon)} <b>{t(lang, 'role.you', title=title)}</b>", role_dm_body(lang, role.value)]
    if role in (Role.MAFIA, Role.DON, Role.LAWYER, Role.JOURNALIST, Role.KILLER):
        lines.append(t(lang, "role.mates"))
        mates = [x.html_label() for x in game.alive_mafia() if x.user_id != user_id]
        lines.extend(f"• {m}" for m in mates or [t(lang, "role.alone")])
    return "\n".join(lines)


def night_prompt(game: Game, user_id: int, has_action: bool, lang: str = "uz") -> str:
    key = "night.prompt" if has_action else "night.idle"
    return f"{ce('night')} <b>{t(lang, key, n=game.round)}</b>"


def night_group(game: Game, lang: str = "uz") -> str:
    text = f"{ce('night')} {t(lang, 'night.group', n=game.round)}"
    return f"{text}\n{countdown(game.deadline)}" if game.deadline else text


def last_words(game: Game, seats: list[int] | None = None, lang: str = "uz") -> str:
    lines: list[str] = []
    for seat in seats if seats is not None else getattr(game, "afk_deaths", []) or []:
        p = game.by_seat(seat)
        if not p:
            continue
        if p.seat in getattr(game, "masked_deaths", []):
            who = p.html_label()
        else:
            role = role_title(lang, p.role) if p.role else "?"
            who = f"{p.html_label()} ({role})"
        lines.append(f"{ce('death')} {t(lang, 'last_words', who=who)}")
    return "\n".join(lines)


def day_group(game: Game, reveal: bool, lang: str = "uz") -> str:
    if game.night_miss:
        body = f"{ce('hourglass')} {t(lang, 'day.miss')}"
    elif game.night_saved:
        body = f"{ce('shield')} {t(lang, 'day.saved')}"
    elif game.last_death_seat:
        p = game.by_seat(game.last_death_seat)
        name = p.html_label() if p else f"#{game.last_death_seat}"
        extra = ""
        if reveal and game.last_death_role:
            extra = f"\n{ce('info')} {t(lang, 'day.reveal', role=role_title(lang, game.last_death_role))}"
        body = f"{ce('death')} {t(lang, 'day.death', name=name)}{extra}"
    else:
        body = f"{ce('day')} {t(lang, 'day.none')}"
    words = last_words(game, lang=lang)
    if words:
        body = f"{body}\n{words}"
    alive = ", ".join(p.html_label() for p in game.alive_players())
    text = (
        f"{ce('day')} <b>{t(lang, 'day.title', n=game.round)}</b>\n{body}\n\n"
        f"{ce('group')} {t(lang, 'day.alive', alive=alive)}"
    )
    return f"{text}\n{countdown(game.deadline)}" if game.deadline else text


def vote_group(game: Game, lang: str = "uz") -> str:
    return f"{ce('vote')} <b>{t(lang, 'vote.title')}</b>\n{t(lang, 'vote.body')}"


def vote_tally(game: Game, lang: str = "uz") -> str:
    head = vote_group(game, lang)
    lines = [head, ""]
    votes = [(p.html_label(), p.vote) for p in game.alive_players() if p.vote]
    if game.anon_vote:
        # Anonymous mode: only how many voted; the split stays hidden until the vote closes.
        lines.append(f"{ce('timer')} {t(lang, 'vote.anon', n=len(votes), m=len(game.alive_players()))}")
        return "\n".join(lines)
    if not votes:
        lines.append(f"{ce('hourglass')} {t(lang, 'vote.none')}")
        return "\n".join(lines)
    from collections import Counter

    counts = Counter(v for _, v in votes)
    for seat, n in counts.most_common():
        target = game.by_seat(seat)
        label = target.html_label() if target else f"#{seat}"
        lines.append(f"{ce('bolt')} {t(lang, 'vote.line', n=n, label=label)}")
    leftover = len(game.alive_players()) - len(votes)
    if leftover:
        lines.append(f"{ce('timer')} {t(lang, 'vote.leftover', n=leftover)}")
    return "\n".join(lines)


def elim_group(game: Game, tie: bool, reveal: bool, lang: str = "uz") -> str:
    if tie:
        return f"{ce('hourglass')} {t(lang, 'elim.tie')}"
    if not game.last_death_seat or game.last_death_cause != "vote":
        return f"{ce('hourglass')} {t(lang, 'elim.none')}"
    p = game.by_seat(game.last_death_seat)
    name = p.html_label() if p else "?"
    extra = ""
    if reveal and game.last_death_role:
        extra = f"\n{ce('info')} {t(lang, 'elim.role', role=role_title(lang, game.last_death_role))}"
    return f"{ce('death')} {t(lang, 'elim.out', name=name)}{extra}"


ROLE_CARDS: dict[str, tuple[str, str]] = {
    role.value: (role_title("uz", role.value), role_card_body("uz", role.value)) for role in Role
}


def role_card(key: str, lang: str = "uz") -> str:
    if key not in {r.value for r in Role}:
        return f"{ce('lock')} <b>?</b>\n{t(lang, 'card.unknown')}"
    return f"{ce('lock')} <b>{role_title(lang, key)}</b>\n{role_card_body(lang, key)}"


def outcome_key(game: Game) -> str:
    """The winner, with a draw split into "everyone dead" (draw) and "nobody died" (stalemate)."""
    if game.winner == "draw" and game.alive_players():
        return "stalemate"
    return game.winner or ""


def game_over(game: Game, lang: str = "uz") -> str:
    win_key = {
        "mafia": "go.mafia",
        "maniac": "go.maniac",
        "suicide": "go.suicide",
        "arsonist": "go.arsonist",
        "snitch": "go.snitch",
        "mage": "go.mage",
        "crook": "go.crook",
        "draw": "go.draw",
        "stalemate": "go.stalemate",
    }.get(outcome_key(game), "go.town")
    icon = {
        "go.mafia": "mafia",
        "go.maniac": "death",
        "go.suicide": "warning",
        "go.arsonist": "warning",
        "go.snitch": "search",
        "go.mage": "bolt",
        "go.crook": "info",
        "go.draw": "info",
        "go.stalemate": "info",
        "go.town": "town",
    }[win_key]
    title = f"{ce(icon)} <b>{t(lang, win_key)}</b>"
    lines = [f"{ce('party')} <b>{t(lang, 'go.header')}</b>\n{title}"]
    words = last_words(game, lang=lang)
    if words:
        lines.extend(["", words])
    lines.extend(["", f"{ce('book')} {t(lang, 'go.roles')}"])
    for p in game.players:
        mark = t(lang, "alive") if p.alive else t(lang, "dead")
        role = role_title(lang, p.role) if p.role else "?"
        ico = ce("check") if p.alive else ce("death")
        lines.append(f"• {ico} {p.html_label()} — {role}, {mark}")
    return "\n".join(lines)


def game_over_short(game: Game, lang: str = "uz") -> str:
    key = {
        "mafia": "go.short.mafia",
        "maniac": "go.short.maniac",
        "suicide": "go.short.suicide",
        "arsonist": "go.short.arsonist",
        "snitch": "go.short.snitch",
        "mage": "go.short.mage",
        "crook": "go.short.crook",
        "draw": "go.short.draw",
        "stalemate": "go.short.stalemate",
    }.get(outcome_key(game), "go.short.town")
    icon = {
        "go.short.mafia": "mafia",
        "go.short.maniac": "death",
        "go.short.suicide": "warning",
        "go.short.arsonist": "warning",
        "go.short.snitch": "search",
        "go.short.mage": "bolt",
        "go.short.crook": "info",
        "go.short.draw": "info",
        "go.short.stalemate": "info",
        "go.short.town": "town",
    }[key]
    return f"{ce(icon)} <b>{t(lang, 'go.header')}</b> — {t(lang, key)}"


def lynch_text(game: Game, lang: str = "uz") -> str:
    p = game.by_seat(game.lynch_seat or -1)
    name = p.html_label() if p else "?"
    return f"{ce('vote')} <b>{t(lang, 'lynch.title')}</b>\n{t(lang, 'lynch.body', name=name)}"


def chronicle_lines(game: Game, lang: str = "uz") -> list[str]:
    """Deaths in order with revealed roles; only for finished games (roles are public by then)."""
    lines = []
    for ev in game.chronicle:
        p = game.by_seat(ev.get("seat", -1))
        if not p:
            continue
        cause = ev.get("cause", "night")
        when = t(lang, "chr.day" if cause in ("vote", "kick") else "chr.night", n=max(1, ev.get("n", 1)))
        icon = "☀️" if cause in ("vote", "kick") else "🌙"
        role = role_title(lang, p.role) if p.role else "?"
        lines.append(f"{icon} {when}: {p.first_name} ({role}) — {t(lang, 'chr.cause.' + cause)}")
    return lines


def game_over_rich(game: Game, lang: str = "uz") -> str:
    """Final roles as a rich-message table (Bot API 10.1); plain emoji only, no custom emoji tags."""
    from html import escape

    plain = {
        "mafia": "🔪",
        "maniac": "🩸",
        "suicide": "🎭",
        "arsonist": "🔥",
        "snitch": "🔎",
        "mage": "✨",
        "crook": "🃏",
        "draw": "🤝",
        "stalemate": "🤝",
    }
    key = outcome_key(game)
    win_key = {k: f"go.{k}" for k in plain}.get(key, "go.town")
    head = f"<h3>🏆 {escape(t(lang, 'go.header'))}</h3><p><b>{plain.get(key, '🏙')} {escape(t(lang, win_key))}</b></p>"
    rows = "".join(
        f"<tr><td>{p.seat}</td><td>{escape(p.first_name)}</td>"
        f"<td>{escape(role_title(lang, p.role) if p.role else '?')}</td>"
        f"<td>{'✅ ' + escape(t(lang, 'alive')) if p.alive else '💀 ' + escape(t(lang, 'dead'))}</td></tr>"
        for p in game.players
    )
    table_head = f"<tr><th>#</th><th></th><th>{escape(t(lang, 'go.roles'))}</th><th></th></tr>"
    return f"{head}<table bordered striped>{table_head}{rows}</table>"
