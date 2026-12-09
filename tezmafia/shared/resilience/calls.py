"""Idempotent Telegram reads with the retry policy (decision 0008.81).

Sends are not here: a repeated send_message is a user-visible duplicate, so sends keep their single attempt
(aiogram's RetryAfterMiddleware still honours flood waits for them).
"""

from aiogram import Bot
from aiogram.types import Chat, ChatMemberUnion

from tezmafia.shared.resilience.retry import external_retry


@external_retry()
async def chat_member(bot: Bot, chat_id: int, user_id: int) -> ChatMemberUnion:
    return await bot.get_chat_member(chat_id, user_id)


@external_retry()
async def chat_info(bot: Bot, chat_id: int) -> Chat:
    return await bot.get_chat(chat_id)
