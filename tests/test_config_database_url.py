"""Settings accepts the three supported databases and rejects the others (0008.43 supersedes DECISION-01)."""

import pytest
from pydantic import ValidationError

from tezmafia.shared.config import Settings


@pytest.mark.parametrize(
    "url",
    [
        "sqlite+aiosqlite:///./data/tezmafia.db",
        "postgresql+asyncpg://ci:ci@127.0.0.1:5432/ci",
        "mysql+asyncmy://ci:ci@127.0.0.1:3306/ci",
    ],
)
def test_supported_database_urls_are_accepted(url: str) -> None:
    assert Settings(bot_token="1:TEST", database_url=url).database_url == url


@pytest.mark.parametrize(
    "url",
    ["mysql+aiomysql://ci:ci@127.0.0.1/ci", "mongodb://127.0.0.1/ci", "postgresql://ci:ci@127.0.0.1/ci", "not-a-url"],
)
def test_other_database_urls_are_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(bot_token="1:TEST", database_url=url)
