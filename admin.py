import asyncio
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from config import BOT_USERNAME, OWNER_ID
from database.db import ensure_group, get_all_user_ids, get_stats, protect_message, track_message, update_group_field
from handlers.settings import _is_admin, open_group_selector
from utils.fonts import announcement_keyboard, announcement_text, fmt
from utils.imdb import format_movie_card, lookup_movie

router = Router()


@router.message(Command("imdb"))
async def cmd_imdb(message: Message, command: CommandObject) -> None:
    query = (command.args or "").strip()
    if not query:
        await message.reply(f"Usage: <code>/imdb Interstellar</code>")
        return
    status = await message.answer(f"<i>{fmt('Searching IMDb...')}</i>")
    movie = await lookup_movie(query)
    if not movie:
        await status.edit_text(f"No match found for <b>{query}</b>.")
        return

    caption, kb = format_movie_card(movie)
    if movie.get("poster"):
        try:
            await status.delete()
            await message.answer_photo(photo=movie["poster"], caption=caption, reply_markup=kb)
            return
        except Exception:
            pass
    await status.edit_text(caption, reply_markup=kb)


@router.message(Command("setannouncement"))
async def cmd_set_announcement(message: Message, command: CommandObject) -> None:
    # In bot DM: always open Select Your Group first!
    if message.chat.type == "private":
        await open_group_selector(message, message.from_user.id, purpose="announce")
        return
    if not await _is_admin(message.bot, message.chat.id, message.from_user.id):
        await message.reply("Only group admins can set announcements.")
        return
    text = (command.args or "").strip()
    if not text and message.reply_to_message:
        text = (message.reply_to_message.text or message.reply_to_message.caption or "").strip()
    if not text:
        await message.reply("Send <code>/setannouncement</code> in bot DM to pick a group, or pass text here.")
        return

    await ensure_group(message.chat.id, message.chat.title or "Group")
    await update_group_field(message.chat.id, "announce_text", text)
    await update_group_field(message.chat.id, "announce_enabled", 1)
    await message.answer(
        f"<b>✓ {fmt('Announcement Saved & Enabled')}</b>\n\n" + announcement_text(text)
    )


@router.message(Command("announce"))
async def cmd_announce_now(message: Message) -> None:
    if message.chat.type == "private":
        await open_group_selector(message, message.from_user.id, purpose="panel")
        return
    if not await _is_admin(message.bot, message.chat.id, message.from_user.id):
        return
    group = await ensure_group(message.chat.id, message.chat.title or "Group")
    body = (group.get("announce_text") or "").strip()
    prev_msg_id = int(group.get("last_announce_msg_id") or group.get("last_announcement_id") or 0)
    me = await message.bot.get_me()
    from utils.scheduler import post_group_announcement_replace_old
    await post_group_announcement_replace_old(
        bot=message.bot,
        chat_id=message.chat.id,
        caption=announcement_text(body),
        reply_markup=announcement_keyboard(me.username or BOT_USERNAME),
        prev_msg_id=prev_msg_id,
    )


@router.message(Command("clearannounce"))
async def cmd_clear_announce(message: Message) -> None:
    if message.chat.type == "private":
        await open_group_selector(message, message.from_user.id, purpose="panel")
        return
    if not await _is_admin(message.bot, message.chat.id, message.from_user.id):
        return
    await ensure_group(message.chat.id, message.chat.title or "Group")
    await update_group_field(message.chat.id, "announce_enabled", 0)
    await update_group_field(message.chat.id, "announce_text", "")
    await message.answer(f"<b>✓ {fmt('Auto Announcements Disabled')}</b>")


@router.message(Command("autoclean"))
async def cmd_autoclean(message: Message, command: CommandObject) -> None:
    if message.chat.type == "private":
        await open_group_selector(message, message.from_user.id, purpose="panel")
        return
    if not await _is_admin(message.bot, message.chat.id, message.from_user.id):
        return
    arg = (command.args or "").strip().lower()
    await ensure_group(message.chat.id, message.chat.title or "Group")
    if arg in ("on", "enable", "1"):
        await update_group_field(message.chat.id, "clean_enabled", 1)
        await message.answer(f"<b>✓ {fmt('Auto Clean Enabled')}</b>")
    elif arg in ("off", "disable", "0"):
        await update_group_field(message.chat.id, "clean_enabled", 0)
        await message.answer(f"<b>✓ {fmt('Auto Clean Disabled')}</b>")
    elif arg.isdigit():
        mins = max(1, min(1440, int(arg)))
        await update_group_field(message.chat.id, "clean_interval", mins)
        await update_group_field(message.chat.id, "clean_enabled", 1)
        await message.answer(f"<b>✓ {fmt('Auto Clean Set To')}</b> <code>{mins} min</code>")
    else:
        await message.reply("Usage: <code>/autoclean on | off | 60</code>")


@router.message(Command("fileid"))
async def cmd_fileid(message: Message) -> None:
    if not message.reply_to_message:
        await message.reply("Reply to your animated GIF or photo with <code>/fileid</code>.")
        return
    r = message.reply_to_message
    fid = None
    if r.animation:
        fid = r.animation.file_id
    elif r.video:
        fid = r.video.file_id
    elif r.photo:
        fid = r.photo[-1].file_id
    if not fid:
        await message.reply("That message has no animation, video, or photo.")
        return
    await message.reply(f"<b>BANNER_FILE_ID</b>\n<code>{fid}</code>")


@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message, command: CommandObject) -> None:
    """Owner-only silent broadcast — regular members receive zero reply."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return

    target_text = (command.args or "").strip()
    reply_msg = message.reply_to_message
    if not target_text and not reply_msg:
        await message.answer("Usage: <code>/broadcast your message</code> (or reply to any message).")
        return

    user_ids = await get_all_user_ids()
    if not user_ids:
        await message.answer("No users recorded yet.")
        return

    status = await message.answer(f"<i>{fmt('Broadcasting to')} {len(user_ids)} {fmt('users...')}</i>")
    sent_ok = 0
    failed = 0

    for uid in user_ids:
        try:
            if reply_msg:
                sent = await reply_msg.copy_to(chat_id=uid)
            else:
                sent = await message.bot.send_message(chat_id=uid, text=target_text)
            if getattr(sent, "message_id", None):
                await protect_message(uid, sent.message_id)
            sent_ok += 1
            await asyncio.sleep(0.05)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                if reply_msg:
                    sent = await reply_msg.copy_to(chat_id=uid)
                else:
                    sent = await message.bot.send_message(chat_id=uid, text=target_text)
                if getattr(sent, "message_id", None):
                    await protect_message(uid, sent.message_id)
                sent_ok += 1
            except Exception:
                failed += 1
        except TelegramForbiddenError:
            failed += 1
        except Exception:
            failed += 1

    await status.edit_text(
        f"<b>✓ {fmt('BROADCAST COMPLETE')}</b>\n"
        f"<b>◈</b>  {fmt('Total Members')}: <code>{len(user_ids)}</code>\n"
        f"<b>◈</b>  {fmt('Delivered')}: <code>{sent_ok}</code>\n"
        f"<b>◈</b>  {fmt('Failed')}: <code>{failed}</code>"
    )


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    """Owner-only silent stats — regular members receive zero reply."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    s = await get_stats()
    mongo_line = (
        f"<code>{s['mongo_users']}</code> ({s['mongo_source']})"
        if s.get("mongo_connected")
        else "<i>Not connected (add MONGO_URI in .env)</i>"
    )
    await message.answer(
        f"<b>📊 {fmt('BOT STATISTICS')}</b>\n"
        f"<b>◈</b>  {fmt('Total Members')}: <code>{s['users']}</code>\n"
        f"<b>◈</b>  {fmt('MongoDB Members')}: {mongo_line}\n"
        f"<b>◈</b>  {fmt('Local SQLite Users')}: <code>{s.get('sqlite_users', 0)}</code>\n"
        f"<b>◈</b>  {fmt('Groups')}: <code>{s['groups']}</code>\n"
        f"<b>◈</b>  {fmt('Movies')}: <code>{s.get('movies', 0)}</code>\n"
        f"<b>◈</b>  {fmt('Queued Deletes')}: <code>{s['queued_deletes']}</code>"
    )


# Track ordinary group messages for Auto Clean (must stay at the bottom of the router)
@router.message(F.chat.type.in_({"group", "supergroup"}))
async def track_group_message(message: Message) -> None:
    if message.text and message.text.startswith("/"):
        return
    group = await ensure_group(message.chat.id, message.chat.title or "Group")
    if group.get("clean_enabled"):
        await track_message(message.chat.id, message.message_id, int(group.get("clean_interval") or 60))
