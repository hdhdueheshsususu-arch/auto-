import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from config import BOT_TOKEN, BRAND_NAME
from database.db import init_db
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

    dp = Dispatcher()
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


if __name__ == "__main__":
    asyncio.run(main())
