import time

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from config import OWNER_ID
from database.db import ensure_group, get_stats, track_message, update_group_field
from handlers.settings import _is_admin, open_group_selector
from utils.fonts import announcement_text, fmt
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
    if not body:
        await message.reply("No announcement set yet. Use <code>/setannouncement</code> in bot DM first.")
        return
    sent = await message.answer(announcement_text(body))
    await update_group_field(message.chat.id, "last_announce_msg_id", sent.message_id)
    await update_group_field(message.chat.id, "last_announce_at", int(time.time()))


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


@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    if OWNER_ID and message.from_user and message.from_user.id != OWNER_ID:
        return
    s = await get_stats()
    await message.answer(
        f"<b>📊 {fmt('BOT STATISTICS')}</b>\n"
        f"<b>◈</b>  {fmt('Users')}: <code>{s['users']}</code>\n"
        f"<b>◈</b>  {fmt('Groups')}: <code>{s['groups']}</code>\n"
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
