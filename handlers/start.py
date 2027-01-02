import asyncio
import io
import os
import random
from html import escape

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    ChatMemberUpdated,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import BANNER_FILE_ID, BANNER_PATH, BOT_USERNAME, BRAND_NAME, OWNER_ID, SURPRISE_CLEAN_MINUTES
from database.db import (
    delete_group,
    ensure_group,
    get_top_cinephiles,
    get_user_cinema_stats,
    schedule_dm_farewell,
    upsert_user,
)
from utils.dp_banner import build_profile_card_gif, build_rotating_dp_gif, build_welcome_gif
from utils.fonts import (
    DIVIDER,
    about_keyboard,
    about_text,
    back_keyboard,
    favourites_keyboard,
    favourites_text,
    fmt,
    help_text,
    mood_keyboard,
    start_keyboard,
    surprise_caption,
    surprise_keyboard,
    welcome_caption,
)
from utils.imdb import lookup_movie

router = Router()
_START_BANNER_FID: str = ""


class MovieSearchStates(StatesGroup):
    waiting_query = State()


MOOD_CATALOG: dict[str, tuple[str, list[str]]] = {
    "action": (
        "🔥 Action",
        [
            "Vikram 2022", "Mad Max Fury Road", "John Wick", "Aavesham 2024",
            "Kaithi 2019", "Kill Bill", "Gladiator 2000", "The Dark Knight",
            "Dune Part Two", "Mission Impossible Fallout",
        ],
    ),
    "emotional": (
        "😭 Emotional",
        [
            "Kumbalangi Nights", "Premam 2015", "Soorarai Pottru", "96 2018",
            "Past Lives 2023", "The Pursuit of Happyness", "Bangalore Days",
            "Good Will Hunting", "In the Mood for Love", "Before Sunrise",
        ],
    ),
    "mind": (
        "🧠 Mind-Bending",
        [
            "Inception", "The Prestige", "Interstellar", "Shutter Island",
            "Memento 2000", "Oldboy 2003", "Parasite 2019", "Coherence 2013",
            "Fight Club", "Mulholland Drive",
        ],
    ),
    "feelgood": (
        "😂 Feel-Good",
        [
            "Premalu 2024", "Ustad Hotel", "Maheshinte Prathikaaram", "The Secret Life of Walter Mitty",
            "Little Miss Sunshine", "Spirited Away", "Ratatouille", "3 Idiots",
            "La La Land", "The Grand Budapest Hotel",
        ],
    ),
    "thriller": (
        "😱 Thriller",
        [
            "Drishyam 2013", "Memories of Murder", "Se7en", "Zodiac 2007",
            "Prisoners 2013", "Gone Girl", "Ratsasan 2018", "Anjaam Pathiraa",
            "No Country for Old Men", "The Silence of the Lambs",
        ],
    ),
    "scifi": (
        "🌌 Sci-Fi",
        [
            "Interstellar", "Arrival 2016", "Blade Runner 2049", "Dune 2021",
            "Ex Machina", "The Martian", "Everything Everywhere All at Once",
            "Tenet 2020", "Inception", "Her 2013",
        ],
    ),
}

ALL_PICKS = sorted({m for _, films in MOOD_CATALOG.values() for m in films})


async def _get_user_welcome_caption(user) -> str:
    if not user:
        return welcome_caption()[:1020]
    try:
        st = await get_user_cinema_stats(user.id)
    except Exception:
        st = {"watched": 0, "queued": 0, "rank": "New Member"}
    return welcome_caption(
        first_name=user.first_name or "",
        watched=int(st.get("watched") or 0),
        queued=int(st.get("queued") or 0),
        rank=str(st.get("rank") or "New Member"),
    )[:1020]


async def _fetch_user_dp(bot, user_id: int) -> bytes | None:
    try:
        photos = await bot.get_user_profile_photos(user_id, limit=1)
        if photos.total_count > 0 and photos.photos:
            photo_size = photos.photos[0][-1]
            tg_file = await bot.get_file(photo_size.file_id)
            buf = io.BytesIO()
            await bot.download_file(tg_file.file_path, destination=buf)
            return buf.getvalue()
    except Exception:
        pass
    return None


async def send_surprise_card(message: Message) -> None:
    user = message.from_user
    if not user:
        return
    dp_bytes = await _fetch_user_dp(message.bot, user.id)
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


async def send_profile_card(bot, chat_id: int, user) -> None:
    if not user:
        return
    stats = await get_user_cinema_stats(user.id)
    dp_bytes = await _fetch_user_dp(bot, user.id)
    gif_bytes = await asyncio.to_thread(
        build_profile_card_gif,
        user.full_name or "Cinephile",
        user.id,
        dp_bytes,
        user.username,
        stats,
    )
    fav_line = (
        f"\n<b>◈</b>  {fmt('Top Favorite')}: <b>{escape(str(stats['fav_title']))}</b>"
        + (f" ({escape(str(stats['fav_year']))})" if stats.get("fav_year") and stats["fav_year"] != "N/A" else "")
        if stats.get("fav_title")
        else ""
    )
    caption = (
        f"<b>🪪 {fmt((user.full_name or 'USER').upper())} · {fmt('CINEMA PASSPORT')}</b>\n"
        f"{DIVIDER}\n"
        f"<b>◈</b>  {fmt('Rank')}: <b>{fmt(stats['rank'])}</b>\n"
        f"<b>◈</b>  {fmt('Watched')}: <b>{stats['watched']}</b>   ·   "
        f"{fmt('Next Watch')}: <b>{stats['queued']}</b>   ·   "
        f"{fmt('Avg')}: <b>{stats['avg_stars']:.1f} / 4 ★</b>{fav_line}\n\n"
        f"<i>{fmt('Rate more films to unlock Versora Legend rank!')}</i>"
    )[:1020]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"⭐  {fmt('Watchlist')}", callback_data="wl:open"),
                InlineKeyboardButton(text=f"🕒  {fmt('Next Watch')}", callback_data="nw:open"),
            ],
            [
                InlineKeyboardButton(text=f"🎲  {fmt('Tonight Pick')}", callback_data="hub:pick"),
                InlineKeyboardButton(text=f"🏆  {fmt('Top Critics')}", callback_data="hub:board"),
            ],
            [
                InlineKeyboardButton(text=f"←  {fmt('Home')}", callback_data="menu:home"),
            ],
        ]
    )
    await bot.send_animation(
        chat_id=chat_id,
        animation=BufferedInputFile(gif_bytes, filename=f"passport_{user.id}.gif"),
        caption=caption,
        reply_markup=kb,
    )


async def send_leaderboard(target) -> None:
    rows = await get_top_cinephiles(limit=10)
    medals = ["🥇", "🥈", "🥉"]
    if not rows:
        body = (
            f"<blockquote>{fmt('No rated films yet!')}\n"
            f"{fmt('Tap Search Movie or Tonight’s Pick and drop a 1–4★ rating to claim #1!')}</blockquote>"
        )
    else:
        lines = []
        for idx, r in enumerate(rows, start=1):
            prefix = medals[idx - 1] if idx <= 3 else f"<b>{idx}.</b>"
            name = escape(str(r.get("display_name") or "Member")[:20])
            cnt = int(r.get("watched_count") or 0)
            avg = float(r.get("avg_stars") or 0.0)
            rk = escape(str(r.get("rank") or "Movie Fan"))
            lines.append(f"{prefix} <b>{name}</b> — <code>{cnt}</code> films · <b>{avg:.1f}★</b> <i>({rk})</i>")
        body = "\n".join(lines)
    text = (
        f"<b>🏆 {fmt(f'{BRAND_NAME.upper()} TOP CINEPHILES')}</b>\n"
        f"{DIVIDER}\n"
        f"{body}\n\n"
        f"<i>{fmt('Rate any film with /imdb or /letterboxd to climb the ranks!')}</i>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"🎬  {fmt('Search Movie')}", callback_data="hub:search"),
                InlineKeyboardButton(text=f"🪪  {fmt('My Card')}", callback_data="hub:card"),
            ],
            [
                InlineKeyboardButton(text=f"↻  {fmt('Refresh')}", callback_data="hub:board"),
                InlineKeyboardButton(text=f"←  {fmt('Home')}", callback_data="menu:home"),
            ],
        ]
    )
    if isinstance(target, CallbackQuery):
        await _safe_edit(target, text, kb)
    else:
        await target.answer(text, reply_markup=kb)


async def send_movie_pick(message: Message, mood_key: str = "") -> None:
    if mood_key and mood_key in MOOD_CATALOG:
        label, pool = MOOD_CATALOG[mood_key]
        status_txt = f"<i>{fmt(f'Picking a {label} film for you...')}</i>"
    else:
        label, pool = "🎲 Tonight’s Pick", ALL_PICKS
        status_txt = f"<i>{fmt('Spinning tonight’s cinema roulette...')}</i>"

    choice = random.choice(pool)
    status = await message.answer(status_txt)
    movie = await lookup_movie(choice)
    if not movie:
        await status.edit_text(f"Could not fetch a pick right now. Try <code>/pick</code> again!")
        return
    from handlers.admin import _send_movie_result
    await _send_movie_result(message, status, movie)
    next_cb = f"hub:m:{mood_key}" if mood_key in MOOD_CATALOG else "hub:pick"
    roll_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"🎲  {fmt('Roll Another')}", callback_data=next_cb),
                InlineKeyboardButton(text=f"🎭  {fmt('Moods')}", callback_data="hub:mood"),
            ]
        ]
    )
    await message.answer(f"<i>{fmt(f'Curated from {label} · Tap to spin another!')}</i>", reply_markup=roll_kb)


async def send_welcome(message: Message) -> None:
    global _START_BANNER_FID
    me = await message.bot.get_me()
    username = BOT_USERNAME or me.username or ""
    caption = await _get_user_welcome_caption(message.from_user)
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


_ACTIVE_BG_TASKS: set[asyncio.Task] = set()


def _spawn_bg_task(coro) -> None:
    task = asyncio.create_task(coro)
    _ACTIVE_BG_TASKS.add(task)
    task.add_done_callback(_ACTIVE_BG_TASKS.discard)


async def _on_channel_connected(bot, chat_id: int, username: str | None, title: str) -> None:
    from database.db import get_bot_setting, set_bot_setting
    from utils.releases import is_autoforward_channel, post_new_updates_to_channel
    save_val = f"@{username}" if username else str(chat_id)
    uname_ref = f"@{username.lower()}" if username else ""
    if await is_autoforward_channel(str(chat_id)) or (uname_ref and await is_autoforward_channel(uname_ref)):
        if OWNER_ID:
            try:
                await bot.send_message(
                    OWNER_ID,
                    f"🔀 <b>{fmt('AUTO FORWARD CHANNEL UPDATED')}</b>\n"
                    f"Channel: <b>{escape(title)}</b> (<code>{escape(save_val)}</code>)\n"
                    f"<i>News/OTT auto-post is BLOCKED on this channel.</i>",
                )
            except Exception:
                pass
        return
    existing_ch = (await get_bot_setting("updates_channel_id", "")).strip()
    if existing_ch and existing_ch.lower() not in (str(chat_id).lower(), uname_ref):
        # Never overwrite an already-connected Updates Channel (protects Auto Forward Source/Target channels!)
        if OWNER_ID:
            try:
                await bot.send_message(
                    OWNER_ID,
                    f"ℹ️ <b>{fmt('BOT MADE ADMIN IN CHANNEL')}</b>\n"
                    f"Channel: <b>{escape(title)}</b> (<code>{escape(save_val)}</code>)\n"
                    f"Updates Channel stayed: <code>{escape(existing_ch)}</code> (no news will post here).\n\n"
                    f"<i>To use this channel for Auto Forward:</i>\n"
                    f"• <code>/setsource {escape(str(chat_id))}</code> (1st — Files From)\n"
                    f"• <code>/settarget {escape(str(chat_id))}</code> (2nd — Send To)",
                )
            except Exception:
                pass
        return
    await set_bot_setting("updates_channel_id", save_val)
    await set_bot_setting("autopost_enabled", "1")
    count, msg = await post_new_updates_to_channel(bot, force=True, max_posts=4)
    if OWNER_ID:
        try:
            await bot.send_message(
                OWNER_ID,
                f"✅ <b>{fmt('CHANNEL AUTO-CONNECTED')}</b>\n"
                f"Channel: <b>{escape(title)}</b> (<code>{escape(save_val)}</code>)\n"
                f"Auto-Post: <b>ON</b> (every 2 min · OTT, Upcoming, Trailers, News & Monthly Roundup)\n"
                f"Initial batch: <i>{escape(msg)}</i>",
            )
        except Exception:
            pass


@router.my_chat_member()
async def on_bot_membership_change(event: ChatMemberUpdated) -> None:
    """Auto-register groups AND auto-connect channels when the bot is made Admin."""
    new_status = event.new_chat_member.status
    if event.chat.type == "channel":
        from database.db import get_bot_setting, set_bot_setting
        if new_status == ChatMemberStatus.ADMINISTRATOR:
            _spawn_bg_task(
                _on_channel_connected(
                    event.bot,
                    event.chat.id,
                    getattr(event.chat, "username", None),
                    event.chat.title or "Channel",
                )
            )
        elif new_status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
            cur = (await get_bot_setting("updates_channel_id", "")).strip()
            ch_uname = f"@{event.chat.username}" if getattr(event.chat, "username", None) else ""
            if cur and cur in (str(event.chat.id), ch_uname):
                await set_bot_setting("updates_channel_id", "")
                await set_bot_setting("autopost_enabled", "0")
        return

    if event.chat.type not in ("group", "supergroup"):
        return
    if new_status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR):
        await ensure_group(event.chat.id, event.chat.title or "Group")
    elif new_status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
        await delete_group(event.chat.id)


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, state: FSMContext) -> None:
    await state.clear()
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
    if payload.startswith("rel_") and message.chat.type == "private":
        parts = payload.split("_", 2)
        if len(parts) == 3:
            from utils.releases import send_release_in_dm
            if await send_release_in_dm(message, parts[1], parts[2]):
                return

    await send_welcome(message)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(help_text(), reply_markup=back_keyboard(show_settings=True))


async def _safe_edit(call: CallbackQuery, text: str, kb) -> None:
    if not call.message:
        return
    is_media = bool(call.message.animation or call.message.photo)
    if is_media:
        if len(text) > 1020:
            await call.message.answer(text=text, reply_markup=kb)
            return
        try:
            await call.message.edit_caption(caption=text, reply_markup=kb)
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc).lower():
                return
            await call.message.answer(text=text, reply_markup=kb)
            return
    try:
        await call.message.edit_text(text=text, reply_markup=kb)
    except TelegramBadRequest as exc:
        if "not modified" in str(exc).lower():
            return
        await call.message.answer(text=text, reply_markup=kb)


@router.callback_query(F.data == "menu:home")
async def cb_home(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    me = await call.bot.get_me()
    username = BOT_USERNAME or me.username or ""
    kb = start_keyboard(username)
    caption = await _get_user_welcome_caption(call.from_user)
    await _safe_edit(call, caption, kb)
    await call.answer()


@router.callback_query(F.data == "menu:help")
async def cb_help(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text = help_text()
    kb = back_keyboard(show_settings=True)
    await _safe_edit(call, text, kb)
    await call.answer()


@router.callback_query(F.data == "menu:fav")
async def cb_favourites(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    is_own = bool(OWNER_ID and call.from_user and call.from_user.id == OWNER_ID)
    text = favourites_text()
    kb = favourites_keyboard(is_owner=is_own)
    await _safe_edit(call, text, kb)
    await call.answer()


@router.callback_query(F.data == "menu:about")
async def cb_about(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text = about_text()
    kb = about_keyboard()
    await _safe_edit(call, text, kb)
    await call.answer()


@router.callback_query(F.data == "hub:search")
async def cb_hub_search(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(MovieSearchStates.waiting_query)
    cancel_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"←  {fmt('Cancel')}", callback_data="menu:home")]
        ]
    )
    prompt = (
        f"<b>🎬 {fmt('SEARCH ANY MOVIE')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt('Just send the movie name right here in this chat!')}\n"
        f"<i>{fmt('Examples: Interstellar · Kumbalangi Nights · Parasite · Premam')}</i></blockquote>"
    )
    await call.message.answer(prompt, reply_markup=cancel_kb)
    await call.answer()


@router.message(MovieSearchStates.waiting_query, F.chat.type == "private", F.text)
async def receive_movie_search_dm(message: Message, state: FSMContext) -> None:
    query = (message.text or "").strip()
    if query.startswith("/"):
        await state.clear()
        return
    await state.clear()
    status = await message.answer(f"<i>{fmt('Searching exact movie...')}</i>")
    movie = await lookup_movie(query)
    if not movie:
        await status.edit_text(f"No match found for <b>{escape(query)}</b>. Tap Search Movie to try again!")
        return
    from handlers.admin import _send_movie_result
    await _send_movie_result(message, status, movie)


@router.callback_query(F.data == "hub:mood")
async def cb_hub_mood(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    text = (
        f"<b>🎭 {fmt('MOOD MOVIE PICKER')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt('Pick your vibe right now and get a hand-picked cinema gem with 4★ rating & Watch Later!')}</blockquote>"
    )
    await _safe_edit(call, text, mood_keyboard())
    await call.answer()


@router.callback_query(F.data == "hub:pick")
async def cb_hub_pick(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer("Spinning tonight's pick...")
    await send_movie_pick(call.message)


@router.callback_query(F.data.startswith("hub:m:"))
async def cb_hub_mood_pick(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    mood_key = call.data.split(":", 2)[2]
    await call.answer("Picking your movie...")
    await send_movie_pick(call.message, mood_key=mood_key)


@router.callback_query(F.data == "hub:card")
async def cb_hub_card(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer("Rendering your Cinema Passport...")
    status = await call.message.answer(f"<i>{fmt('Rendering your animated Cinema Passport...')}</i>")
    try:
        await send_profile_card(call.bot, call.message.chat.id, call.from_user)
        await status.delete()
    except Exception as exc:
        await status.edit_text(f"Could not render Cinema Passport: <code>{escape(str(exc))}</code>")


@router.callback_query(F.data == "hub:board")
async def cb_hub_board(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer()
    await send_leaderboard(call)


@router.callback_query(F.data == "hub:ott")
async def cb_hub_ott(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.answer("Fetching latest OTT releases...")
    from utils.releases import fetch_live_release_updates, format_latest_ott_list
    items = await fetch_live_release_updates(limit=10)
    text, kb = format_latest_ott_list(items)
    await _safe_edit(call, text, kb)
