import asyncio
import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

from config import SCHEDULER_TICK_SECONDS
from database.db import (
    delete_tracked_ids,
    fetch_due_messages,
    get_all_groups,
    update_group_field,
)
from utils.fonts import announcement_text

logger = logging.getLogger("versora.scheduler")


async def _run_auto_clean(bot: Bot) -> None:
    due = await fetch_due_messages(limit=60)
    if not due:
        return
    done_ids: list[int] = []
    for item in due:
        try:
            await bot.delete_message(chat_id=item["chat_id"], message_id=item["message_id"])
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            continue
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
        except Exception as exc:
            logger.debug("Clean skip: %s", exc)
        done_ids.append(item["id"])
    await delete_tracked_ids(done_ids)


async def _run_auto_announcements(bot: Bot) -> None:
    now = int(time.time())
    groups = await get_all_groups()
    for g in groups:
        if not g.get("announce_enabled"):
            continue
        text = (g.get("announce_text") or "").strip()
        if not text:
            continue
        interval_sec = max(5, int(g.get("announce_interval") or 60)) * 60
        last_at = int(g.get("last_announce_at") or 0)
        if now - last_at < interval_sec:
            continue

        chat_id = g["chat_id"]
        if g.get("delete_prev_announce") and g.get("last_announce_msg_id"):
            try:
                await bot.delete_message(chat_id=chat_id, message_id=g["last_announce_msg_id"])
            except Exception:
                pass

        try:
            sent = await bot.send_message(chat_id=chat_id, text=announcement_text(text))
            await update_group_field(chat_id, "last_announce_msg_id", sent.message_id)
            await update_group_field(chat_id, "last_announce_at", now)
        except TelegramForbiddenError:
            await update_group_field(chat_id, "announce_enabled", 0)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
        except Exception as exc:
            logger.warning("Announcement failed in %s: %s", chat_id, exc)


async def start_background_tasks(bot: Bot) -> None:
    while True:
        try:
            await _run_auto_clean(bot)
            await _run_auto_announcements(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Scheduler loop error: %s", exc)
        await asyncio.sleep(max(10, SCHEDULER_TICK_SECONDS))
