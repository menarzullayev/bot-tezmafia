"""Store: the composition of the feature stores (L3 PR 3). Import it from here."""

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
from tezmafia.shared.infrastructure.store_base import StoreBase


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
    """All feature stores, composed. Methods live in the feature modules."""
