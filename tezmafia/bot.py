"""Compatibility surface for the bot module: App and run() live in tezmafia.runtime (L3 PR 6)."""

from tezmafia.runtime.app import (
    ALREADY_RUNNING,
    NOT_PRODUCTION,
    RECOVER_GRACE,
    REPO_ROOT,
    WORDS_SECONDS,
    App,
    _bot_command_lists,
    _build_label,
    _sync_bot_commands,
    _sync_bot_profile,
    _sync_profile_photo,
    assert_polling_contract,
    run,
    setup_bot_profile,
)
from tezmafia.runtime.routing import router

__all__ = [
    "ALREADY_RUNNING",
    "NOT_PRODUCTION",
    "RECOVER_GRACE",
    "REPO_ROOT",
    "WORDS_SECONDS",
    "App",
    "_bot_command_lists",
    "_build_label",
    "_sync_bot_commands",
    "_sync_bot_profile",
    "_sync_profile_photo",
    "assert_polling_contract",
    "router",
    "run",
    "setup_bot_profile",
]
