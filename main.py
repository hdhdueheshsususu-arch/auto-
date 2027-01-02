import asyncio
import importlib.util
import logging
import sys
import types
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def _ensure_local_packages() -> None:
    """Resolve database/, handlers/, and utils/ even if flat, wrong-cased, or nested one folder deep."""
    expected = {
        "database": ["db.py"],
        "utils": ["fonts.py", "dp_banner.py", "imdb.py", "scheduler.py", "releases.py"],
        "handlers": ["start.py", "settings.py", "admin.py"],
    }

    # Check if all 3 packages live inside a single nested subfolder (e.g. versora-bot/)
    for child in BASE_DIR.iterdir():
        if child.is_dir() and (child / "handlers" / "start.py").exists() and (child / "database" / "db.py").exists():
            if str(child) not in sys.path:
                sys.path.insert(0, str(child))
            return

    missing: list[str] = []
    for pkg_name, files in expected.items():
        pkg_dir = BASE_DIR / pkg_name
        if pkg_dir.is_dir() and all((pkg_dir / f).exists() for f in files):
            continue

        # Wrong-cased folder match (e.g. Handlers/, Utils/, Database/)
        alt_dir = next(
            (c for c in BASE_DIR.iterdir() if c.is_dir() and c.name.lower() == pkg_name),
            None,
        )
        if alt_dir and all((alt_dir / f).exists() for f in files):
            pkg = types.ModuleType(pkg_name)
            pkg.__path__ = [str(alt_dir)]
            sys.modules[pkg_name] = pkg
            continue

        # Flat files placed directly in repo root next to main.py
        if all((BASE_DIR / f).exists() for f in files):
            pkg = types.ModuleType(pkg_name)
            pkg.__path__ = [str(BASE_DIR)]
            sys.modules[pkg_name] = pkg
            for f in files:
                mod_short = f[:-3]
                full_mod = f"{pkg_name}.{mod_short}"
                spec = importlib.util.spec_from_file_location(full_mod, BASE_DIR / f)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[full_mod] = mod
                    spec.loader.exec_module(mod)
                    setattr(pkg, mod_short, mod)
            continue

        for f in files:
            if not (pkg_dir / f).exists() and not (BASE_DIR / f).exists():
                missing.append(f"{pkg_name}/{f}")

    if missing:
        found = sorted(p.name + ("/" if p.is_dir() else "") for p in BASE_DIR.iterdir())
        raise ModuleNotFoundError(
            f"Missing bot files: {missing}. "
            f"Files currently in {BASE_DIR}: {found}. "
            f"Upload all missing files into their folders on GitHub."
        )


_ensure_local_packages()

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeDefault,
    MenuButtonCommands,
)

from config import BOT_TOKEN, BRAND_NAME
import database.db as _db_mod
from database.db import init_db
from handlers import admin, settings, start
from utils.scheduler import InstantDeleteMiddleware, start_background_tasks


async def main() -> None:
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN missing in .env file!")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    if not hasattr(_db_mod, "init_mongo"):
        logging.warning(
            "Old database/db.py detected! Replace database/db.py from the latest zip to load MongoDB old members."
        )

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    dp = Dispatcher(storage=MemoryStorage())
    dp.message.outer_middleware(InstantDeleteMiddleware())
    dp.include_router(start.router)
    dp.include_router(settings.router)
    dp.include_router(admin.router)

    await init_db()
    scheduler_task = asyncio.create_task(start_background_tasks(bot))

    print(f"🎬 {BRAND_NAME.upper()} BOT ONLINE")

    try:
        menu_commands = [
            BotCommand(command="start", description="Start the bot"),
            BotCommand(command="ottreleases", description="Verified 2027 OTT releases & platforms"),
            BotCommand(command="help", description="Command guide & help"),
        ]
        try:
            for scope in (
                BotCommandScopeDefault(),
                BotCommandScopeAllPrivateChats(),
                BotCommandScopeAllGroupChats(),
            ):
                await bot.set_my_commands(menu_commands, scope=scope)
            await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        except Exception as exc:
            logging.warning("Could not set bot menu commands: %s", exc)
        await bot.delete_webhook(drop_pending_updates=False)
        allowed = list(dp.resolve_used_update_types())
        if "chat_join_request" not in allowed:
            allowed.append("chat_join_request")
        if "channel_post" not in allowed:
            allowed.append("channel_post")
        logging.info("Starting polling with allowed_updates=%s", allowed)
        await dp.start_polling(bot, allowed_updates=allowed)
    finally:
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()
        close_mongo_fn = getattr(_db_mod, "close_mongo", None)
        if close_mongo_fn is not None:
            await close_mongo_fn()


if __name__ == "__main__":
    asyncio.run(main())
