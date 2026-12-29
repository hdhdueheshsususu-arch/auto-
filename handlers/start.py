import asyncio
import io
import os

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    ChatMemberUpdated,
    FSInputFile,
    Message,
)

from config import BANNER_FILE_ID, BANNER_PATH, BOT_USERNAME, SURPRISE_CLEAN_MINUTES
from database.db import delete_group, ensure_group, schedule_dm_farewell, upsert_user
from utils.dp_banner import build_rotating_dp_gif, build_welcome_gif
from utils.fonts import (
    back_keyboard,
    help_text,
    start_keyboard,
    surprise_caption,
    surprise_keyboard,
    welcome_caption,
)

router = Router()
_START_BANNER_FID: str = ""


async def send_surprise_card(message: Message) -> None:
    user = message.from_user
    if not user:
        return
    dp_bytes: bytes | None = None
    try:
        photos = await message.bot.get_user_profile_photos(user.id, limit=1)
        if photos.total_count > 0:
            photo_size = photos.photos[0][-1]
            tg_file = await message.bot.get_file(photo_size.file_id)
            buf = io.BytesIO()
            await message.bot.download_file(tg_file.file_path, destination=buf)
            dp_bytes = buf.getvalue()
    except Exception:
        dp_bytes = None

    gif_bytes = await asyncio.to_thread(
        build_rotating_dp_gif,
        user.full_name or "Member",
        user.id,
        dp_bytes,
        user.username,
    )
    sent = await message.answer_animation(
        animation=BufferedInputFile(gif_bytes, filename=f"versora_{user.id}.gif"),
        caption=surprise_caption(user.full_name or "Member", user.id, user.username),
        reply_markup=surprise_keyboard(),
    )
    # Auto-clean DM messages after 10 minutes and send animated Thanks farewell banner
    to_clean = [message.message_id, sent.message_id]
    await schedule_dm_farewell(message.chat.id, to_clean, delay_minutes=SURPRISE_CLEAN_MINUTES)


async def send_welcome(message: Message) -> None:
    global _START_BANNER_FID
    me = await message.bot.get_me()
    username = BOT_USERNAME or me.username or ""
    caption = welcome_caption()[:1020]
    kb = start_keyboard(username)
    active_fid = BANNER_FILE_ID or _START_BANNER_FID

    if active_fid:
        try:
            await message.answer_animation(
                animation=active_fid,
                caption=caption,
                reply_markup=kb,
            )
            return
        except Exception:
            _START_BANNER_FID = ""

    if BANNER_PATH and os.path.exists(BANNER_PATH):
        try:
            sent = await message.answer_animation(
                animation=FSInputFile(BANNER_PATH),
                caption=caption,
                reply_markup=kb,
            )
            if sent.animation:
                _START_BANNER_FID = sent.animation.file_id
            return
        except Exception:
            pass

    # Built-in auto-fallback: always send live HD animated Welcome banner even if assets/ GIF is missing!
    try:
        gif_bytes = await asyncio.to_thread(build_welcome_gif)
        sent = await message.answer_animation(
            animation=BufferedInputFile(gif_bytes, filename="versora_banner.gif"),
            caption=caption,
            reply_markup=kb,
        )
        if sent.animation:
            _START_BANNER_FID = sent.animation.file_id
        return
    except Exception:
        pass

    await message.answer(caption, reply_markup=kb)


@router.my_chat_member()
async def on_bot_membership_change(event: ChatMemberUpdated) -> None:
    """Auto-register groups when the bot is added so they appear in DM Select Your Group."""
    if event.chat.type not in ("group", "supergroup"):
        return
    new_status = event.new_chat_member.status
    if new_status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR):
        await ensure_group(event.chat.id, event.chat.title or "Group")
    elif new_status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
        await delete_group(event.chat.id)


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    if message.from_user:
        await upsert_user(
            message.from_user.id,
            message.from_user.first_name or "",
            message.from_user.username,
        )
    if message.chat.type in ("group", "supergroup"):
        await ensure_group(message.chat.id, message.chat.title or "Group")

    payload = (command.args or "").strip().lower()
    if payload == "surprise" and message.chat.type == "private":
        await send_surprise_card(message)
        return

    await send_welcome(message)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(help_text(), reply_markup=back_keyboard(show_settings=True))


@router.callback_query(F.data == "menu:home")
async def cb_home(call: CallbackQuery) -> None:
    me = await call.bot.get_me()
    username = BOT_USERNAME or me.username or ""
    kb = start_keyboard(username)
    caption = welcome_caption()
    if call.message.animation or call.message.photo:
        await call.message.edit_caption(caption=caption, reply_markup=kb)
    else:
        await call.message.edit_text(text=caption, reply_markup=kb)
    await call.answer()


@router.callback_query(F.data == "menu:help")
async def cb_help(call: CallbackQuery) -> None:
    text = help_text()
    kb = back_keyboard(show_settings=True)
    if call.message.animation or call.message.photo:
        await call.message.edit_caption(caption=text, reply_markup=kb)
    else:
        await call.message.edit_text(text=text, reply_markup=kb)
    await call.answer()
