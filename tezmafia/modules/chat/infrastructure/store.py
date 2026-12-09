from __future__ import annotations

import json
import logging
from typing import Any

from tezmafia.shared.infrastructure.db_models import ChatPref, ChatSettings
from tezmafia.shared.infrastructure.store_base import StoreBase

log = logging.getLogger("tezmafia.db")


class ChatStore(StoreBase):
    async def chat_settings(self, chat_id: int) -> dict[str, Any]:
        async with self.session() as s:
            row = await s.get(ChatSettings, chat_id)
        try:
            data = json.loads(row.data) if row else {}
        except json.JSONDecodeError:
            data = {}
        return data if isinstance(data, dict) else {}

    async def set_chat_setting(self, chat_id: int, key: str, value: object) -> dict[str, Any]:
        async with self.session() as s:
            row = await s.get(ChatSettings, chat_id)
            data = json.loads(row.data) if row and row.data else {}
            data[key] = value
            if row is None:
                s.add(ChatSettings(chat_id=chat_id, data=json.dumps(data)))
            else:
                row.data = json.dumps(data)
            await s.commit()
        return data

    async def get_lang(self, chat_id: int) -> str:
        async with self.session() as s:
            row = await s.get(ChatPref, chat_id)
            return row.lang if row else "uz"

    async def lang_pref(self, chat_id: int) -> str | None:
        """The language explicitly saved with /lang or the Mini App picker, or None if never chosen."""
        async with self.session() as s:
            row = await s.get(ChatPref, chat_id)
            return row.lang if row else None

    async def set_lang(self, chat_id: int, lang: str) -> str:
        from tezmafia.shared.i18n import normalize_lang

        lang = normalize_lang(lang)
        async with self.session() as s:
            row = await s.get(ChatPref, chat_id)
            if row is None:
                s.add(ChatPref(chat_id=chat_id, lang=lang))
            else:
                row.lang = lang
            await s.commit()
        return lang
