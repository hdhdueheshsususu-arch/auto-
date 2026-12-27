import os

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, Message

from config import BANNER_FILE_ID, BANNER_PATH, BOT_USERNAME, OMDB_API_KEY
from database.db import ensure_group, upsert_user
from utils.fonts import (
    back_keyboard,
    help_text,
    settings_keyboard,
    settings_text,
    start_keyboard,
    welcome_caption,
)

router = Router()


async def send_welcome(message: Message) -> None:
    me = await message.bot.get_me()
    username = BOT_USERNAME or me.username or ""
    caption = welcome_caption()
    kb = start_keyboard(username)

    # 1. Fastest: cached Telegram file_id for your animated GIF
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

    # 2. Local exported animated GIF / MP4 banner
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

    # 3. Clean text fallback if banner file isn't added yet
    await message.answer(caption, reply_markup=kb)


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


@router.callback_query(F.data == "menu:settings")
async def cb_settings(call: CallbackQuery) -> None:
    group = await ensure_group(call.message.chat.id, call.message.chat.title or "Private Chat")
    group["omdb_active"] = bool(OMDB_API_KEY)
    text = settings_text(call.message.chat.title or "Private Chat", group)
    kb = settings_keyboard(group)
    if call.message.animation or call.message.photo:
        await call.message.edit_caption(caption=text, reply_markup=kb)
    else:
        await call.message.edit_text(text=text, reply_markup=kb)
    await call.answer()
