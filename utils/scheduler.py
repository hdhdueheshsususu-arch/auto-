import asyncio
import logging
import os
import time

from aiogram import BaseMiddleware, Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import BufferedInputFile, FSInputFile, Message

from config import (
    BANNER_FILE_ID,
    BANNER_PATH,
    BOT_USERNAME,
    OWNER_ID,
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
    get_group,
    get_groups_cache_version,
    is_message_protected,
    protect_message,
    unprotect_message,
    update_group_field,
)
from utils.dp_banner import build_thanks_gif, build_welcome_gif
from utils.fonts import announcement_keyboard, announcement_text, thanks_farewell_caption

logger = logging.getLogger("versora.scheduler")
_RUNTIME_WELCOME_FID: str = ""
_PENDING_INSTANT_DELETES: set[tuple[int, int]] = set()
_ACTIVE_DELETE_TASKS: set[asyncio.Task] = set()
_GROUP_IDEL_CACHE: dict[int, tuple[bool, int, bool, float]] = {}
_GROUP_IDEL_CACHE_VER: int = -1
_ADMIN_STATUS_CACHE: dict[tuple[int, int], tuple[bool, float]] = {}

_PROTECTED_GROUP_COMMANDS = (
    "/settings",
    "/instantdel",
    "/autodelete",
    "/2sdel",
    "/owner",
    "/panel",
    "/autoclean",
    "/announce",
    "/setannouncement",
    "/clearannounce",
    "/setchannel",
    "/autopost",
    "/ottcheck",
    "/monthlyreport",
)


def is_protected_admin_command(message: Message) -> bool:
    txt = (message.text or "").strip().lower()
    if not txt.startswith("/"):
        return False
    cmd = txt.split()[0].split("@")[0]
    return cmd in _PROTECTED_GROUP_COMMANDS


async def bot_can_delete_in_chat(bot: Bot, chat_id: int) -> bool:
    try:
        me = await bot.get_me()
        member = await bot.get_chat_member(chat_id, me.id)
        if member.status == ChatMemberStatus.CREATOR:
            return True
        if member.status == ChatMemberStatus.ADMINISTRATOR:
            return bool(getattr(member, "can_delete_messages", False))
        return False
    except Exception as exc:
        logger.warning("Could not verify bot delete rights in %s: %s", chat_id, exc)
        return False


async def _delete_after_delay(bot: Bot, chat_id: int, message_id: int, delay_seconds: int) -> None:
    key = (int(chat_id), int(message_id))
    try:
        await asyncio.sleep(max(1, int(delay_seconds or 2)))
        if await is_message_protected(chat_id, message_id):
            return
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
            logger.info("Instant deleted msg %s in %s after %ss", message_id, chat_id, delay_seconds)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                await bot.delete_message(chat_id=chat_id, message_id=message_id)
            except Exception as inner_exc:
                logger.warning("Instant delete retry failed %s/%s: %s", chat_id, message_id, inner_exc)
        except TelegramForbiddenError as exc:
            logger.warning("Instant delete FORBIDDEN in %s/%s (make bot Admin with Delete Messages!): %s", chat_id, message_id, exc)
        except TelegramBadRequest as exc:
            if "not found" not in str(exc).lower():
                logger.warning("Instant delete FAILED in %s/%s: %s", chat_id, message_id, exc)
        except Exception as exc:
            logger.warning("Instant delete error %s/%s: %s", chat_id, message_id, exc)
    finally:
        _PENDING_INSTANT_DELETES.discard(key)


def schedule_instant_delete(bot: Bot, chat_id: int, message_id: int, delay_seconds: int = 2) -> None:
    # Strictly group-only! Never auto-delete positive chat_id (bot DM chats).
    if int(chat_id) > 0:
        return
    key = (int(chat_id), int(message_id))
    if key in _PENDING_INSTANT_DELETES:
        return
    _PENDING_INSTANT_DELETES.add(key)
    # Keep a strong reference to prevent Python 3.12 from garbage-collecting mid-sleep!
    task = asyncio.create_task(_delete_after_delay(bot, chat_id, message_id, delay_seconds))
    _ACTIVE_DELETE_TASKS.add(task)
    task.add_done_callback(_ACTIVE_DELETE_TASKS.discard)


async def _get_instant_delete_cfg(chat_id: int) -> tuple[bool, int, bool]:
    global _GROUP_IDEL_CACHE_VER
    now = time.monotonic()
    ver = get_groups_cache_version()
    if ver != _GROUP_IDEL_CACHE_VER:
        _GROUP_IDEL_CACHE.clear()
        _GROUP_IDEL_CACHE_VER = ver
    cached = _GROUP_IDEL_CACHE.get(chat_id)
    if cached and now < cached[3]:
        return cached[0], cached[1], cached[2]
    group = await get_group(chat_id)
    enabled = bool(group and group.get("instant_delete_enabled"))
    delay_sec = max(1, int((group or {}).get("instant_delete_seconds") or 2))
    delete_all = bool(group and group.get("instant_delete_all"))
    _GROUP_IDEL_CACHE[chat_id] = (enabled, delay_sec, delete_all, now + 3.0)
    return enabled, delay_sec, delete_all


async def _is_exempt_sender(bot: Bot, message: Message, delete_all: bool = False) -> bool:
    chat_id = message.chat.id
    user = message.from_user
    if user and user.id == bot.id:
        return True
    # Always spare admin control commands so admins can never lock themselves out
    if is_protected_admin_command(message):
        return True
    # When Scope = Everyone, delete even Admin/Owner non-command messages!
    if delete_all:
        return False
    # Anonymous group admin posting as the group itself
    if message.sender_chat and message.sender_chat.id == chat_id:
        return True
    if not user:
        return False
    if OWNER_ID and user.id == OWNER_ID:
        return True
    now = time.monotonic()
    ck = (chat_id, user.id)
    cached = _ADMIN_STATUS_CACHE.get(ck)
    if cached and now < cached[1]:
        return cached[0]
    try:
        member = await bot.get_chat_member(chat_id, user.id)
        is_adm = member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR)
    except Exception:
        is_adm = False
    _ADMIN_STATUS_CACHE[ck] = (is_adm, now + 30.0)
    return is_adm


class InstantDeleteMiddleware(BaseMiddleware):
    """Deletes every member message in a group after 2s (configurable) when enabled."""

    async def __call__(self, handler, event, data):
        if isinstance(event, Message) and event.chat.type in ("group", "supergroup"):
            bot = data.get("bot") or event.bot
            if bot is not None:
                try:
                    enabled, delay_sec, delete_all = await _get_instant_delete_cfg(event.chat.id)
                    if enabled and not await _is_exempt_sender(bot, event, delete_all=delete_all):
                        if not await is_message_protected(event.chat.id, event.message_id):
                            schedule_instant_delete(bot, event.chat.id, event.message_id, delay_sec)
                except Exception as exc:
                    logger.warning("InstantDeleteMiddleware skip: %s", exc)
        return await handler(event, data)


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


async def _run_channel_release_updates(bot: Bot) -> None:
    try:
        from utils.releases import (
            post_monthly_ott_release_report,
            post_monthly_roundup_to_channel,
            post_new_updates_to_channel,
            post_weekly_ott_digest_to_channel,
            run_monthly_news_cleanup,
        )
        await run_monthly_news_cleanup(bot, force=False)
        await post_new_updates_to_channel(bot, force=False, max_posts=6)
        await post_weekly_ott_digest_to_channel(bot, force=False)
        await post_monthly_ott_release_report(bot, force=False)
        await post_monthly_roundup_to_channel(bot, force=False)
    except Exception as exc:
        logger.warning("Release updater cycle failed: %s", exc)


async def start_background_tasks(bot: Bot) -> None:
    while True:
        try:
            await _run_auto_clean(bot)
            await _run_dm_farewells(bot)
            await _run_auto_announcements(bot)
            await _run_channel_release_updates(bot)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Scheduler loop error: %s", exc)
        await asyncio.sleep(max(10, SCHEDULER_TICK_SECONDS))
