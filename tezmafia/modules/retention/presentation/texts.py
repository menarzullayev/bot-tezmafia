from __future__ import annotations

from tezmafia.shared.emoji import ce
from tezmafia.shared.i18n import t


def quests_text(day: str, state: dict[str, tuple[int, bool]], lang: str = "uz") -> str:
    from tezmafia.modules.retention.domain.retention import QUEST_COINS, QUEST_XP, QUESTS, todays_quests

    lines = [f"{ce('check')} <b>{t(lang, 'quests.title')}</b>"]
    for key in todays_quests(day):
        target = QUESTS[key][0]
        progress, done = state.get(key, (0, False))
        mark = "✅" if done else "▫️"
        lines.append(f"{mark} {t(lang, 'q.' + key)} — {min(progress, target)}/{target}")
    lines.append("")
    lines.append(f"<i>{t(lang, 'quests.reward', coins=QUEST_COINS, xp=QUEST_XP)}</i>")
    return "\n".join(lines)
