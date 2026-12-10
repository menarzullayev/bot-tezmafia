"""Data files the bot reads stay where they are; the path constants resolve to them (L3 PR 1, owner plan).

Recorded on the pre-move code first; after the move the resolved paths must be the same.
"""

import json
from pathlib import Path

from tezmafia.shared import brand, i18n, texts

ROOT = Path(__file__).resolve().parent.parent


def test_brand_assets_directory_is_the_repository_assets_folder() -> None:
    assert Path(brand.ASSETS).resolve() == (ROOT / "assets").resolve()
    assert (Path(brand.ASSETS) / "fonts").is_dir()


def test_i18n_locales_directory_is_the_package_locales_folder() -> None:
    assert Path(i18n._LOCALES).resolve() == (ROOT / "tezmafia" / "locales").resolve()
    assert any(Path(i18n._LOCALES).glob("*/messages.ftl"))


def test_legal_urls_file_is_next_to_texts_and_loads() -> None:
    legal = ROOT / "tezmafia" / "legal_urls.json"
    assert legal.is_file()
    assert isinstance(json.loads(legal.read_text(encoding="utf-8")), dict)
    assert texts._legal_url("privacy", "uz").startswith("https://")
