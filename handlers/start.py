
from pathlib import Path

from aiogram import Router, F
from aiogram.filters import CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    FSInputFile
)

router = Router()

BANNER = Path("assets/versora_banner.jpg")

main_menu = InlineKeyboardMarkup(
    inline_keyboard=[
        [
            InlineKeyboardButton(
                text="➕ ADD ME",
                url="https://t.me/?"
            )
        ],
        [
            InlineKeyboardButton(
                text="❓ HELP",
                callback_data="home_help"
            ),
            InlineKeyboardButton(
                text="⚙️ SETTINGS",
                callback_data="home_settings"
            )
        ]
    ]
)


@router.message(CommandStart())
async def start_handler(message: Message):
    bot = await message.bot.get_me()

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="➕ ADD ME",
                    url=f"https://t.me/{bot.username}?startgroup=true"
                )
            ],
            [
                InlineKeyboardButton(
                    text="❓ HELP",
                    callback_data="home_help"
                ),
                InlineKeyboardButton(
                    text="⚙️ SETTINGS",
                    callback_data="home_settings"
                )
            ]
        ]
    )

    caption = (
        "<b>🎬 WELCOME TO VERSORA! ✨</b>\n\n"
        "Hey! Welcome to VERSORA.\n"
        "Your All-in-One Group Management System!\n\n"
        "🎬 Movie Management\n"
        "⭐ IMDb Movie Information\n"
        "🧹 Auto Clean\n"
        "📢 Auto Announcements\n\n"
        "<b>USE THE BUTTONS BELOW TO CONTINUE!</b>"
    )

    if BANNER.exists():
        await message.answer_photo(
            FSInputFile(str(BANNER)),
            caption=caption,
            reply_markup=keyboard
        )
    else:
        await message.answer(
            caption,
            reply_markup=keyboard
        )


@router.callback_query(F.data == "home_help")
async def home_help(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "<b>❓ VERSORA HELP</b>\n\n"
        "/start - Main Menu\n"
        "/status - Group Status\n"
        "/startclean - Start Auto Clean\n"
        "/stopclean - Stop Auto Clean"
    )


@router.callback_query(F.data == "home_settings")
async def home_settings(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "<b>⚙️ VERSORA SETTINGS</b>",
        reply_markup=__import__(
            "handlers.settings",
            fromlist=["settings_keyboard"]
        ).settings_keyboard()
    )
