from __future__ import annotations

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SUPPORTED_DATABASE_URLS = ("sqlite+aiosqlite:", "postgresql+asyncpg:", "mysql+asyncmy:")


class Settings(BaseSettings):
    """DECISION-01: single-node — sqlite + polling + in-process lock."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str
    # Only the production machine sets TEZMAFIA_PRODUCTION=1; without it the bot never polls, so a cloud or dev copy
    # holding the real token cannot knock the live bot off Telegram (409 Conflict) or answer players twice.
    tezmafia_production: bool = False
    bot_username: str = "qorashahar_mafia_bot"
    owner_id: int | None = None
    database_url: str = "sqlite+aiosqlite:///./data/tezmafia.db"

    @field_validator("database_url")
    @classmethod
    def supported_database(cls, value: str) -> str:
        # DECISION-01 (single-node, SQLite only) is superseded by 0008.43: the three engines the CI tests.
        if not value.startswith(SUPPORTED_DATABASE_URLS):
            raise ValueError("database_url must be sqlite+aiosqlite, postgresql+asyncpg or mysql+asyncmy (0008.43)")
        return value

    min_players: int = 5
    max_players: int = 23
    # Lobby and vote-board edits within this many seconds are merged into one Telegram call (0 = edit at once).
    edit_debounce: float = 1.5
    # Weekly digest target (channel id like -100... or @username); empty disables the post.
    news_channel: str = ""
    discussion_seconds: int = 90
    night_action_seconds: int = 45
    voting_seconds: int = 45
    lynch_seconds: int = 25
    lobby_seconds: int = 180
    extend_seconds: int = 90
    max_extends: int = 3
    mafia_resolve: str = "majority"
    reveal_on_death: bool = True
    first_phase: str = "night_kill"
    mute_night: bool = True
    log_level: str = "INFO"
    # When set, the bot also writes a rotating UTF-8 log file here (the Windows runner sets it).
    log_file: str = ""
    # Mini App: the API always listens on 127.0.0.1:<port>; webapp_url is its public HTTPS address
    # (a tunnel). Without a URL the server still runs, but no button points to it.
    webapp_port: int = 8796
    # Operations (L3 PR 9): /health, /ready and /metrics on 127.0.0.1:<ops_port>; the Healthchecks.io ping key (empty:
    # no pings, the minute loop still runs); the Sentry DSN (empty: no error reporting).
    ops_port: int = 8797
    hc_ping_key: str = ""
    sentry_dsn: str = ""
    webapp_url: str = ""
    # Owner's daily report, local hour of the machine running the bot.
    report_hour: int = 9
    # Finished games older than this are deleted (privacy policy promises the same).
    retention_days: int = 90
