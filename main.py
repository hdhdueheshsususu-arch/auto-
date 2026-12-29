import asyncio
import logging
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from config import BOT_TOKEN, BRAND_NAME
from database.db import init_db
from database.mongo import close_mongo
from handlers import admin, settings, start
from utils.scheduler import start_background_tasks


async def main() -> None:
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN missing in .env file!")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(start.router)
    dp.include_router(settings.router)
    dp.include_router(admin.router)

    await init_db()
    scheduler_task = asyncio.create_task(start_background_tasks(bot))

    print(f"🎬 {BRAND_NAME.upper()} BOT ONLINE")

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)
    finally:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()
        await close_mongo()


if __name__ == "__main__":
    asyncio.run(main())
