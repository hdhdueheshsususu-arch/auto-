import os

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, ChatMemberUpdated, FSInputFile, Message

from config import BANNER_FILE_ID, BANNER_PATH, BOT_USERNAME
from database.db import delete_group, ensure_group, upsert_user
from utils.fonts import (
    back_keyboard,
    help_text,
    start_keyboard,
    welcome_caption,
)

router = Router()


async def send_welcome(message: Message) -> None:
    me = await message.bot.get_me()
    username = BOT_USERNAME or me.username or ""
    caption = welcome_caption()
    kb = start_keyboard(username)

    if BANNER_FILE_ID:
        try:
            await message.answer_animation(
                animation=BANNER_FILE_ID,
                caption=caption,
                reply_markup=kb,
            )
            return
        except Exception:
            pass

    if BANNER_PATH and os.path.exists(BANNER_PATH):
        try:
            await message.answer_animation(
                animation=FSInputFile(BANNER_PATH),
                caption=caption,
                reply_markup=kb,
            )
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
async def cmd_start(message: Message) -> None:
    if message.from_user:
        await upsert_user(
            message.from_user.id,
            message.from_user.first_name or "",
            message.from_user.username,
        )
    if message.chat.type in ("group", "supergroup"):
        await ensure_group(message.chat.id, message.chat.title or "Group")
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
