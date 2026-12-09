from __future__ import annotations

import logging
import time

from sqlalchemy import BigInteger, Float, Integer, String, Text, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

log = logging.getLogger("tezmafia.db")


class Base(DeclarativeBase):
    pass


class GameRow(Base):
    __tablename__ = "games"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    payload: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float | None] = mapped_column(Float(precision=53), default=time.time, nullable=True)
    updated_at: Mapped[float | None] = mapped_column(Float(precision=53), default=time.time, nullable=True, index=True)


class UserStat(Base):
    __tablename__ = "stats"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    games: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    coins: Mapped[int] = mapped_column(Integer, default=0)
    gems: Mapped[int] = mapped_column(Integer, default=0)
    inventory: Mapped[str] = mapped_column(Text, default="{}")
    next_role: Mapped[str] = mapped_column(String(32), default="")
    first_seen: Mapped[float | None] = mapped_column(Float(precision=53), default=time.time, nullable=True)
    vip_until: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)
    badge: Mapped[str] = mapped_column(String(16), default="")
    badges: Mapped[str] = mapped_column(Text, default="[]")
    xp: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    daily_last: Mapped[str] = mapped_column(String(10), default="", server_default="")
    daily_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class GamePlayer(Base):
    """Who played which finished game, so a player's own games are found without scanning payloads."""

    __tablename__ = "game_players"

    game_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time, index=True)


class FairPlay(Base):
    __tablename__ = "fair_play"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    score: Mapped[int] = mapped_column(Integer, default=100, server_default="100")
    afk: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ChatBan(Base):
    """Bot-level ban: the user cannot join TezMafia games in that chat (no Telegram restriction)."""

    __tablename__ = "chat_bans"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    by: Mapped[int] = mapped_column(BigInteger, default=0)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class GroupFounder(Base):
    """Who first added the bot to a group, and whether the founder reward was paid."""

    __tablename__ = "group_founders"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    added_at: Mapped[float] = mapped_column(Float(precision=53), default=time.time, index=True)
    rewarded_at: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)


class PassProgress(Base):
    """Season pass: XP earned in a month, whether the paid track is bought, and rewards taken."""

    __tablename__ = "pass_progress"

    season: Mapped[str] = mapped_column(String(7), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    xp: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    premium: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    claimed: Mapped[str] = mapped_column(Text, default="[]", server_default=text("('[]')"))


class ChatPremium(Base):
    __tablename__ = "chat_premium"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    until: Mapped[float] = mapped_column(Float(precision=53), default=0)
    payer: Mapped[int] = mapped_column(BigInteger, default=0, index=True)
    title: Mapped[str] = mapped_column(String(128), default="")


class Cosmetic(Base):
    """Owned role-card skins and the one in use."""

    __tablename__ = "cosmetics"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    skin: Mapped[str] = mapped_column(String(16), default="", server_default="")
    skins: Mapped[str] = mapped_column(Text, default="[]", server_default=text("('[]')"))
    theme: Mapped[str] = mapped_column(
        String(16), default="", server_default=""
    )  # Mini App design theme ("" = dossier)


class Clan(Base):
    __tablename__ = "clans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32))
    name_key: Mapped[str] = mapped_column(String(32), unique=True)
    owner_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class ClanMember(Base):
    __tablename__ = "clan_members"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    clan_id: Mapped[int] = mapped_column(Integer, index=True)
    joined_at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class WeeklyStat(Base):
    __tablename__ = "weekly_stats"

    week: Mapped[str] = mapped_column(String(8), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    games: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    wins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    points: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class TournamentAward(Base):
    __tablename__ = "tournament_awards"

    week: Mapped[str] = mapped_column(String(8), primary_key=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class LastCard(Base):
    """The player's latest result card (Telegram file id) for inline sharing."""

    __tablename__ = "last_cards"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    file_id: Mapped[str] = mapped_column(String(256))
    caption: Mapped[str] = mapped_column(Text, default="")


class QuestProgress(Base):
    __tablename__ = "quest_progress"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    done: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Referral(Base):
    __tablename__ = "referrals"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    referrer_id: Mapped[int] = mapped_column(BigInteger, index=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)
    rewarded: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # when the referral became "qualified" (paid out); NULL for unpaid rows. Drives the monthly recruiters ranking.
    rewarded_at: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)


class ReferralTier(Base):
    """A tier bonus already paid to an inviter; the primary key makes each tier pay once."""

    __tablename__ = "referral_tiers"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tier: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class RecruiterHidden(Base):
    """Users who opted out of the recruiters leaderboard (and so out of its prizes)."""

    __tablename__ = "recruiter_hidden"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class RecruiterAward(Base):
    __tablename__ = "recruiter_awards"

    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class UserSource(Base):
    """Where a user first came from: the normalized deep-link payload of their first /start."""

    __tablename__ = "user_sources"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class Schedule(Base):
    __tablename__ = "schedules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    at: Mapped[float] = mapped_column(Float)
    created_by: Mapped[int] = mapped_column(BigInteger)
    creator_name: Mapped[str] = mapped_column(String(128), default="")
    state: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")


class ScheduleSub(Base):
    __tablename__ = "schedule_subs"

    schedule_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class SeasonStat(Base):
    """Monthly ranking rows; chat_id 0 is the global ladder, other ids are per-group ladders."""

    __tablename__ = "season_stats"

    season: Mapped[str] = mapped_column(String(7), primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    games: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    wins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Achievement(Base):
    __tablename__ = "achievements"

    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    at: Mapped[float] = mapped_column(Float(precision=53), default=time.time)


class Payment(Base):
    """Telegram Stars ledger. charge_id is Telegram's id, so a replayed update is never credited twice."""

    __tablename__ = "payments"

    charge_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    product: Mapped[str] = mapped_column(String(16))
    stars: Mapped[int] = mapped_column(Integer)
    coins: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float] = mapped_column(Float(precision=53), default=time.time, index=True)
    refunded_at: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)


class Activity(Base):
    """One row per user, day and channel ("dm" / "group"): the bot's own DAU/MAU source."""

    __tablename__ = "activity"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel: Mapped[str] = mapped_column(String(8), primary_key=True)


class ChatSettings(Base):
    """Per-group /config choices as JSON; missing keys fall back to the bot-wide defaults."""

    __tablename__ = "chat_settings"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    data: Mapped[str] = mapped_column(Text, default="{}")


class ChatPref(Base):
    __tablename__ = "prefs"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    lang: Mapped[str] = mapped_column(String(8), default="uz")
