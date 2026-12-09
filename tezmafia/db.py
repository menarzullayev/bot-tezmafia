from __future__ import annotations

import logging

from tezmafia.modules.chat.infrastructure.store import ChatStore
from tezmafia.modules.clans.infrastructure.store import ClanStore
from tezmafia.modules.game.infrastructure.store import GameStore
from tezmafia.modules.moderation.infrastructure.store import ModerationStore
from tezmafia.modules.progress.infrastructure.store import ProgressStore
from tezmafia.modules.retention.infrastructure.store import RetentionStore
from tezmafia.modules.schedule.infrastructure.store import ScheduleStore
from tezmafia.modules.season_pass.infrastructure.store import SeasonPassStore
from tezmafia.modules.shop.infrastructure.store import ShopStore
from tezmafia.modules.social.infrastructure.store import ReferralStore
from tezmafia.modules.stats.infrastructure.store import StatsStore
from tezmafia.shared.infrastructure.db_dialect import (
    _ACTIVE_USERS_SQL,
    _WINDOW_SQL,
    _ddl_for,
    _game_players_backfill_sql,
    _json_text,
    _portable_sql,
    _rewrite_insert_ignore,
    _rowcount,
    _sqlite_pragmas,
    _stat,
    _transient_lock,
    _window_sql,
    make_engine,
)
from tezmafia.shared.infrastructure.db_models import (
    Achievement,
    Activity,
    Base,
    ChatBan,
    ChatPref,
    ChatPremium,
    ChatSettings,
    Clan,
    ClanMember,
    Cosmetic,
    FairPlay,
    GamePlayer,
    GameRow,
    GroupFounder,
    LastCard,
    PassProgress,
    Payment,
    QuestProgress,
    RecruiterAward,
    RecruiterHidden,
    Referral,
    ReferralTier,
    Schedule,
    ScheduleSub,
    SeasonStat,
    TournamentAward,
    UserSource,
    UserStat,
    WeeklyStat,
)
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


__all__ = [
    "_ACTIVE_USERS_SQL",
    "_WINDOW_SQL",
    "Achievement",
    "Activity",
    "Base",
    "ChatBan",
    "ChatPref",
    "ChatPremium",
    "ChatSettings",
    "Clan",
    "ClanMember",
    "Cosmetic",
    "FairPlay",
    "GamePlayer",
    "GameRow",
    "GroupFounder",
    "LastCard",
    "PassProgress",
    "Payment",
    "QuestProgress",
    "RecruiterAward",
    "RecruiterHidden",
    "Referral",
    "ReferralTier",
    "Schedule",
    "ScheduleSub",
    "SeasonStat",
    "Store",
    "TournamentAward",
    "UserSource",
    "UserStat",
    "WeeklyStat",
    "_ddl_for",
    "_game_players_backfill_sql",
    "_json_text",
    "_portable_sql",
    "_rewrite_insert_ignore",
    "_rowcount",
    "_sqlite_pragmas",
    "_stat",
    "_transient_lock",
    "_window_sql",
    "make_engine",
]


class Store(
    ModerationStore,
    ChatStore,
    ScheduleStore,
    ClanStore,
    StatsStore,
    ProgressStore,
    RetentionStore,
    GameStore,
    ReferralStore,
    SeasonPassStore,
    ShopStore,
    StoreBase,
):
    pass
