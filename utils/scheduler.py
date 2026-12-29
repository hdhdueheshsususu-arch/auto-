import asyncio
import logging
import os
import time

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import BufferedInputFile, FSInputFile

from config import (
    BANNER_FILE_ID,
    BANNER_PATH,
    BOT_USERNAME,
    SCHEDULER_TICK_SECONDS,
    THANKS_BANNER_FILE_ID,
    THANKS_BANNER_PATH,
)
from database.db import (
    delete_farewell_ids,
    delete_tracked_ids,
    fetch_due_farewells,
    fetch_due_messages,
    get_all_groups,
    is_message_protected,
    protect_message,
    unprotect_message,
    update_group_field,
)
from utils.dp_banner import build_thanks_gif, build_welcome_gif
from utils.fonts import announcement_keyboard, announcement_text, thanks_farewell_caption

logger = logging.getLogger("versora.scheduler")
_RUNTIME_WELCOME_FID: str = ""


async def _run_auto_clean(bot: Bot) -> None:
    due = await fetch_due_messages(limit=60)
    if not due:
        return
    done_ids: list[int] = []
    for item in due:
        if await is_message_protected(item["chat_id"], item["message_id"]):
            done_ids.append(item["id"])
            continue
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


async def _send_thanks_banner(bot: Bot, chat_id: int) -> None:
    caption = thanks_farewell_caption()
    if THANKS_BANNER_FILE_ID:
        try:
            await bot.send_animation(chat_id=chat_id, animation=THANKS_BANNER_FILE_ID, caption=caption)
            return
        except Exception:
            pass
    if THANKS_BANNER_PATH and os.path.exists(THANKS_BANNER_PATH):
        try:
            await bot.send_animation(chat_id=chat_id, animation=FSInputFile(THANKS_BANNER_PATH), caption=caption)
            return
        except Exception:
            pass
    try:
        gif_bytes = await asyncio.to_thread(build_thanks_gif)
        await bot.send_animation(
            chat_id=chat_id,
            animation=BufferedInputFile(gif_bytes, filename="versora_thanks.gif"),
            caption=caption,
        )
    except Exception:
        await bot.send_message(chat_id=chat_id, text=caption)


async def _run_dm_farewells(bot: Bot) -> None:
    due = await fetch_due_farewells(limit=30)
    if not due:
        return
    done_ids: list[int] = []
    for item in due:
        chat_id = item["chat_id"]
        raw_ids = (item.get("delete_msg_ids") or "").split(",")
        for mid_str in raw_ids:
            mid_str = mid_str.strip()
            if not mid_str.isdigit():
                continue
            mid_int = int(mid_str)
            if await is_message_protected(chat_id, mid_int):
                continue
            try:
                await bot.delete_message(chat_id=chat_id, message_id=mid_int)
            except Exception:
                pass
        try:
            await _send_thanks_banner(bot, chat_id)
        except TelegramForbiddenError:
            pass
        except Exception as exc:
            logger.warning("Farewell banner failed for %s: %s", chat_id, exc)
        done_ids.append(item["id"])
    await delete_farewell_ids(done_ids)


async def send_group_announcement_banner(bot: Bot, chat_id: int, caption: str, reply_markup):
    """Send animated banner + Surprise description + Surprise button to a group (always animated!)."""
    global _RUNTIME_WELCOME_FID
    active_fid = BANNER_FILE_ID or _RUNTIME_WELCOME_FID

    if len(caption) <= 1024:
        if active_fid:
            try:
                return await bot.send_animation(
                    chat_id=chat_id,
                    animation=active_fid,
                    caption=caption,
                    reply_markup=reply_markup,
                )
            except Exception:
                _RUNTIME_WELCOME_FID = ""
        if BANNER_PATH and os.path.exists(BANNER_PATH):
            try:
                msg = await bot.send_animation(
                    chat_id=chat_id,
                    animation=FSInputFile(BANNER_PATH),
                    caption=caption,
                    reply_markup=reply_markup,
                )
                if msg.animation:
                    _RUNTIME_WELCOME_FID = msg.animation.file_id
                return msg
            except Exception:
                pass
        try:
            gif_bytes = await asyncio.to_thread(build_welcome_gif)
            msg = await bot.send_animation(
                chat_id=chat_id,
                animation=BufferedInputFile(gif_bytes, filename="versora_banner.gif"),
                caption=caption,
                reply_markup=reply_markup,
            )
            if msg.animation:
                _RUNTIME_WELCOME_FID = msg.animation.file_id
            return msg
        except Exception as exc:
            logger.warning("Group banner fallback failed: %s", exc)
    else:
        if active_fid:
            try:
                anim_msg = await bot.send_animation(chat_id=chat_id, animation=active_fid)
                await protect_message(chat_id, anim_msg.message_id)
            except Exception:
                _RUNTIME_WELCOME_FID = ""
        elif BANNER_PATH and os.path.exists(BANNER_PATH):
            try:
                anim_msg = await bot.send_animation(chat_id=chat_id, animation=FSInputFile(BANNER_PATH))
                await protect_message(chat_id, anim_msg.message_id)
                if anim_msg.animation:
                    _RUNTIME_WELCOME_FID = anim_msg.animation.file_id
            except Exception:
                pass
        else:
            try:
                gif_bytes = await asyncio.to_thread(build_welcome_gif)
                anim_msg = await bot.send_animation(
                    chat_id=chat_id,
                    animation=BufferedInputFile(gif_bytes, filename="versora_banner.gif"),
                )
                await protect_message(chat_id, anim_msg.message_id)
                if anim_msg.animation:
                    _RUNTIME_WELCOME_FID = anim_msg.animation.file_id
            except Exception:
                pass
    return await bot.send_message(
        chat_id=chat_id,
        text=caption,
        reply_markup=reply_markup,
    )


async def post_group_announcement_replace_old(
    bot: Bot,
    chat_id: int,
    caption: str,
    reply_markup,
    prev_msg_id: int = 0,
):
    """Send new group broadcast, protect it from Auto Clean, and delete the previous broadcast."""
    sent = await send_group_announcement_banner(
        bot=bot,
        chat_id=chat_id,
        caption=caption,
        reply_markup=reply_markup,
    )
    await protect_message(chat_id, sent.message_id)
    if prev_msg_id and prev_msg_id != sent.message_id:
        await unprotect_message(chat_id, prev_msg_id)
        try:
            await bot.delete_message(chat_id=chat_id, message_id=prev_msg_id)
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
        except Exception as exc:
            logger.debug("Old broadcast delete skip in %s: %s", chat_id, exc)
    await update_group_field(chat_id, "last_announce_msg_id", sent.message_id)
    await update_group_field(chat_id, "last_announce_at", int(time.time()))
    return sent


async def _run_auto_announcements(bot: Bot) -> None:
    now = int(time.time())
    groups = await get_all_groups()
    if not groups:
        return
    username = ""
    try:
        me = await bot.get_me()
        username = me.username or ""
    except Exception:
        username = BOT_USERNAME
    if not username:
        username = BOT_USERNAME
    kb = announcement_keyboard(username)

    for g in groups:
        if not g.get("announce_enabled"):
            continue
        text = (g.get("announce_text") or "").strip()
        interval_sec = max(1, int(g.get("announce_interval") or 1)) * 60
        last_at = int(g.get("last_announce_at") or 0)
        if now - last_at < interval_sec:
            continue

        chat_id = g["chat_id"]
        prev_msg_id = int(g.get("last_announce_msg_id") or g.get("last_announcement_id") or 0)
        try:
            await post_group_announcement_replace_old(
                bot=bot,
                chat_id=chat_id,
                caption=announcement_text(text),
                reply_markup=kb,
                prev_msg_id=prev_msg_id,
            )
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
            await _run_dm_farewells(bot)
            await _run_auto_announcements(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Scheduler loop error: %s", exc)
        await asyncio.sleep(max(10, SCHEDULER_TICK_SECONDS))
