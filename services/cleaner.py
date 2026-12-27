import asyncio
from aiogram import Bot
from database.db import get_group


async def clean_group(bot: Bot, chat_id: int):
    try:
        messages = await bot.get_chat_history(chat_id)
    except Exception:
        return

    for message in messages:
        try:
            await bot.delete_message(
                chat_id=chat_id,
                message_id=message.message_id
            )
        except Exception:
            pass


async def cleaner_loop(bot: Bot, chat_id: int, interval: int = 60):
    while True:
        await asyncio.sleep(interval)
        await clean_group(bot, chat_id)