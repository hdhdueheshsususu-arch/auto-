from aiogram import Router, F
from aiogram.types import Message, CallbackQuery
from aiogram.utils.keyboard import InlineKeyboardBuilder

router = Router()


def settings_keyboard():
    builder = InlineKeyboardBuilder()

    builder.button(text="🧹 Auto Clean Settings", callback_data="clean_settings")
    builder.button(text="📢 Announcement Settings", callback_data="announce_settings")
    builder.button(text="🎬 Movie Management", callback_data="movie_settings")
    builder.button(text="⭐ IMDb / TMDB Settings", callback_data="imdb_settings")
    builder.button(text="📊 Group Status", callback_data="group_status")

    builder.adjust(1)
    return builder.as_markup()


@router.message(F.text == "⚙️ SETTINGS")
async def settings_handler(message: Message):
    await message.answer(
        "⚙️ **VERSORA SETTINGS**\n\n"
        "Choose a setting below:",
        reply_markup=settings_keyboard(),
        parse_mode="Markdown"
    )


@router.callback_query(F.data == "clean_settings")
async def clean_settings(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "🧹 Auto Clean Settings\n\n"
        "/startclean - Enable Auto Clean\n"
        "/stopclean - Disable Auto Clean"
    )


@router.callback_query(F.data == "announce_settings")
async def announce_settings(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "📢 Announcement Settings\n\n"
        "/setannounce 1 - Every 1 minute\n"
        "/setannounce 5 - Every 5 minutes\n"
        "/startannounce - Start announcements\n"
        "/stopannounce - Stop announcements"
    )


@router.callback_query(F.data == "movie_settings")
async def movie_settings(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "🎬 Movie Management\n\n"
        "/addmovie - Add a movie\n"
        "/listmovies - View saved movies\n"
        "/delmovie - Delete a movie"
    )


@router.callback_query(F.data == "imdb_settings")
async def imdb_settings(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "⭐ IMDb / TMDB Settings\n\n"
        "Movie information lookup will be configured here."
    )


@router.callback_query(F.data == "group_status")
async def group_status(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "📊 Group Status\n\n"
        "Group settings and activity status will appear here."
    )