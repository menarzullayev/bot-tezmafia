"""Game modes (moved from bot.py, L3 PR 4)."""

MODES: dict[str, dict[str, int]] = {
    "classic": {},
    "chaos": {},
    "secret": {},
    "fast": {"night": 25, "day": 45, "vote": 25, "lynch": 15},
}
