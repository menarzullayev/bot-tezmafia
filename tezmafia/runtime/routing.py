from __future__ import annotations

from aiogram import Router

from tezmafia.modules.chat.presentation import handlers as chat_handlers
from tezmafia.modules.clans.presentation import handlers as clans_handlers
from tezmafia.modules.game.presentation import handlers as game_handlers
from tezmafia.modules.legal.presentation import handlers as legal_handlers
from tezmafia.modules.moderation.presentation import handlers as moderation_handlers
from tezmafia.modules.progress.presentation import handlers as progress_handlers
from tezmafia.modules.retention.presentation import handlers as retention_handlers
from tezmafia.modules.schedule.presentation import handlers as schedule_handlers
from tezmafia.modules.season_pass.presentation import handlers as season_pass_handlers
from tezmafia.modules.shop.presentation import handlers as shop_handlers
from tezmafia.modules.social.presentation import handlers as social_handlers
from tezmafia.modules.stats.presentation import handlers as stats_handlers

router = Router(name="tezmafia")


router.include_router(game_handlers.router)
router.include_router(season_pass_handlers.router)
router.include_router(shop_handlers.router)
router.include_router(progress_handlers.router)
router.include_router(stats_handlers.router)
router.include_router(social_handlers.router)
router.include_router(retention_handlers.router)
router.include_router(clans_handlers.router)
router.include_router(schedule_handlers.router)
router.include_router(chat_handlers.router)
router.include_router(moderation_handlers.router)
router.include_router(legal_handlers.router)
router.include_router(game_handlers.catchall)
