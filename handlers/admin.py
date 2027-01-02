import asyncio
import io
import logging
import re
import time

from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, ChatJoinRequest, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import BOT_USERNAME, OWNER_ID
from database.db import (
    cache_movie,
    ensure_group,
    get_all_user_ids,
    get_bot_setting,
    get_cached_movie,
    get_protected_message_ids,
    get_stats,
    get_user_movie_rating,
    get_user_nextwatch,
    get_user_watchlist,
    import_user_ids_bulk,
    init_mongo,
    is_in_nextwatch,
    list_mongo_collections,
    protect_message,
    save_watchlist_entry,
    set_bot_setting,
    toggle_nextwatch_entry,
    track_message,
    update_group_field,
    upsert_user,
)
logger = logging.getLogger(__name__)
from handlers.settings import _is_admin, open_group_selector
from utils.dp_banner import build_nextwatch_gif, build_watchlist_gif
from utils.fonts import DIVIDER, announcement_keyboard, announcement_text, fmt
from utils.imdb import (
    build_movie_keyboard,
    format_letterboxd_card,
    format_movie_card,
    lookup_letterboxd_user,
    lookup_movie,
)

router = Router()


async def _send_movie_result(message: Message, status: Message, movie: dict) -> None:
    movie_key = await cache_movie(movie)
    existing_stars = await get_user_movie_rating(message.from_user.id, movie_key) if message.from_user else 0
    queued = await is_in_nextwatch(message.from_user.id, movie_key) if message.from_user else False
    caption, kb = format_movie_card(movie, movie_key=movie_key, selected_stars=existing_stars, in_nextwatch=queued)
    if movie.get("poster"):
        try:
            await status.delete()
            await message.answer_photo(photo=movie["poster"], caption=caption, reply_markup=kb)
            return
        except Exception:
            pass
    await status.edit_text(caption, reply_markup=kb)


@router.message(Command("imdb", ignore_case=True))
async def cmd_imdb(message: Message, command: CommandObject) -> None:
    query = (command.args or "").strip()
    if not query:
        await message.reply("Usage: <code>/imdb Interstellar</code> (or <code>/imdb Kumbalangi Nights 2019</code>)")
        return
    status = await message.answer(f"<i>{fmt('Searching exact movie...')}</i>")
    movie = await lookup_movie(query)
    if not movie:
        await status.edit_text(f"No match found for <b>{escape(query)}</b>.")
        return
    await _send_movie_result(message, status, movie)


@router.message(Command("letterboxd", "lb", ignore_case=True))
async def cmd_letterboxd(message: Message, command: CommandObject) -> None:
    raw = (command.args or "").strip()
    if not raw:
        await message.reply(
            "Usage:\n"
            "• <code>/letterboxd Inception</code> — Exact film card + 4★ Watchlist\n"
            "• <code>/lb @username</code> — Public Letterboxd diary (RSS)"
        )
        return

    # Explicit @username -> public Letterboxd RSS diary
    if raw.startswith("@"):
        uname = raw.lstrip("@").strip()
        status = await message.answer(f"<i>{fmt('Fetching Letterboxd diary...')}</i>")
        profile = await lookup_letterboxd_user(uname, limit=5)
        if not profile:
            await status.edit_text(f"Could not find public Letterboxd profile for <b>{escape(uname)}</b>.")
            return
        caption, kb = format_letterboxd_card(profile)
        if profile.get("poster"):
            try:
                await status.delete()
                await message.answer_photo(photo=profile["poster"], caption=caption, reply_markup=kb)
                return
            except Exception:
                pass
        await status.edit_text(caption, reply_markup=kb, disable_web_page_preview=True)
        return

    # Otherwise -> accurate multi-source movie search with 4-star rating buttons!
    status = await message.answer(f"<i>{fmt('Searching Letterboxd & IMDb...')}</i>")
    movie = await lookup_movie(raw)
    if movie:
        await _send_movie_result(message, status, movie)
        return

    # Fallback: if no movie match and no spaces, try Letterboxd profile RSS
    if " " not in raw:
        profile = await lookup_letterboxd_user(raw, limit=5)
        if profile:
            caption, kb = format_letterboxd_card(profile)
            await status.edit_text(caption, reply_markup=kb, disable_web_page_preview=True)
            return

    await status.edit_text(
        f"Could not find <b>{escape(raw)}</b>. Try adding the year, e.g. <code>/lb {escape(raw)} 2019</code>."
    )


@router.callback_query(F.data.startswith("wl:r:"))
async def cb_rate_movie(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.data:
        await callback.answer()
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        await callback.answer("Invalid rating button.", show_alert=True)
        return
    movie_key = parts[2]
    try:
        stars = int(parts[3])
    except ValueError:
        await callback.answer()
        return
    if stars < 1 or stars > 4:
        await callback.answer()
        return

    movie = await get_cached_movie(movie_key)
    if not movie:
        await callback.answer("Movie expired — search again with /letterboxd.", show_alert=True)
        return

    total = await save_watchlist_entry(callback.from_user.id, movie, stars)
    queued = await is_in_nextwatch(callback.from_user.id, movie_key)
    new_kb = build_movie_keyboard(movie, movie_key=movie_key, selected_stars=stars, in_nextwatch=queued)
    try:
        await callback.message.edit_reply_markup(reply_markup=new_kb)
    except Exception:
        pass
    await callback.answer(
        f"{'★' * stars}{'☆' * (4 - stars)} Added \"{movie['title'][:32]}\" to your Watchlist! (Total: {total})",
        show_alert=False,
    )


@router.callback_query(F.data.startswith("nw:t:"))
async def cb_toggle_nextwatch(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.data:
        await callback.answer()
        return
    parts = callback.data.split(":")
    if len(parts) != 3:
        await callback.answer("Invalid button.", show_alert=True)
        return
    movie_key = parts[2]
    movie = await get_cached_movie(movie_key)
    if not movie:
        await callback.answer("Movie expired — search again with /letterboxd or /imdb.", show_alert=True)
        return

    saved_now, total = await toggle_nextwatch_entry(callback.from_user.id, movie)
    existing_stars = await get_user_movie_rating(callback.from_user.id, movie_key)
    new_kb = build_movie_keyboard(
        movie,
        movie_key=movie_key,
        selected_stars=existing_stars,
        in_nextwatch=saved_now,
    )
    try:
        await callback.message.edit_reply_markup(reply_markup=new_kb)
    except Exception:
        pass
    if saved_now:
        await callback.answer(
            f"🕒 Added \"{movie['title'][:32]}\" to /Nextwatch! (Total: {total})",
            show_alert=False,
        )
    else:
        await callback.answer(
            f"Removed \"{movie['title'][:32]}\" from /Nextwatch. (Total: {total})",
            show_alert=False,
        )


async def _download_user_dp(bot, user_id: int) -> bytes | None:
    try:
        photos = await bot.get_user_profile_photos(user_id, limit=1)
        if photos.total_count > 0 and photos.photos:
            largest = photos.photos[0][-1]
            buf = io.BytesIO()
            await bot.download(largest.file_id, destination=buf)
            return buf.getvalue()
    except Exception:
        pass
    return None


async def _send_watchlist_card(bot, chat_id: int, user) -> None:
    movies = await get_user_watchlist(user.id)
    count = len(movies)
    avg = round(sum(int(m.get("stars") or 0) for m in movies) / count, 1) if count else 0.0
    dp_bytes = await _download_user_dp(bot, user.id)

    gif_bytes = await asyncio.to_thread(
        build_watchlist_gif,
        user.full_name or "Cinephile",
        user.id,
        dp_bytes,
        user.username,
        movies,
    )

    header = (
        f"<b>🎬 {fmt((user.full_name or 'USER').upper())} · {fmt('WATCHLIST')}</b>\n"
        f"{DIVIDER}\n"
        f"<b>◈</b>  {fmt('Total Starred Films')}: <b>{count}</b>   ·   {fmt('Avg')}: <b>{avg} / 4 ★</b>\n\n"
    )
    if not movies:
        body = (
            f"<blockquote>{fmt('Your Watchlist is empty right now.')}\n"
            f"{fmt('Search any film with')} <code>/letterboxd movie</code> {fmt('and tap 1–4 stars to add it!')}</blockquote>"
        )
        overflow_lines: list[str] = []
    else:
        cap_lines: list[str] = []
        overflow_lines = []
        for idx, m in enumerate(movies, start=1):
            st = max(1, min(4, int(m.get("stars") or 1)))
            star_bar = "★" * st + "☆" * (4 - st)
            yr = f" ({escape(str(m['year']))})" if m.get("year") and str(m.get("year")) != "N/A" else ""
            title_txt = escape(str(m.get("title") or "Movie"))
            lb_url = str(m.get("lb_url") or "")
            title_html = f'<a href="{escape(lb_url)}">{title_txt}</a>' if lb_url else f"<b>{title_txt}</b>"
            plot = str(m.get("plot") or m.get("genre") or "").strip()
            snippet = f"\n   <i>{escape(plot[:78] + ('…' if len(plot) > 78 else ''))}</i>" if plot else ""
            entry = f"<b>{idx}.</b> {title_html}{yr}  <b>{star_bar}</b>{snippet}"
            if len(header) + len("\n".join(cap_lines + [entry])) <= 940 and idx <= 6:
                cap_lines.append(entry)
            else:
                overflow_lines.append(entry)
        body = "\n".join(cap_lines)

    caption = (header + body)[:1020]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"↻  {fmt('Refresh')}", callback_data="wl:open"),
                InlineKeyboardButton(text=f"←  {fmt('Start')}", callback_data="menu:home"),
            ]
        ]
    )
    await bot.send_animation(
        chat_id=chat_id,
        animation=BufferedInputFile(gif_bytes, filename=f"watchlist_{user.id}.gif"),
        caption=caption,
        reply_markup=kb,
    )
    if overflow_lines:
        extra = "\n".join(overflow_lines[:15])
        await bot.send_message(
            chat_id=chat_id,
            text=f"<b>◈ {fmt('MORE RATED FILMS')}</b>\n{DIVIDER}\n{extra}",
            disable_web_page_preview=True,
        )


@router.message(Command("watchlist", "wl", ignore_case=True))
async def cmd_watchlist(message: Message) -> None:
    if not message.from_user:
        return
    status = await message.answer(f"<i>{fmt('Rendering your animated Watchlist card...')}</i>")
    try:
        await _send_watchlist_card(message.bot, message.chat.id, message.from_user)
        await status.delete()
    except Exception as exc:
        await status.edit_text(f"Could not render watchlist card: <code>{escape(str(exc))}</code>")


@router.callback_query(F.data == "wl:open")
async def cb_open_watchlist(callback: CallbackQuery) -> None:
    if not callback.from_user:
        await callback.answer()
        return
    await callback.answer("Rendering your animated Watchlist...")
    await _send_watchlist_card(callback.bot, callback.message.chat.id, callback.from_user)


async def _send_nextwatch_card(bot, chat_id: int, user) -> None:
    movies = await get_user_nextwatch(user.id)
    count = len(movies)
    dp_bytes = await _download_user_dp(bot, user.id)

    gif_bytes = await asyncio.to_thread(
        build_nextwatch_gif,
        user.full_name or "Cinephile",
        user.id,
        dp_bytes,
        user.username,
        movies,
    )

    header = (
        f"<b>🕒 {fmt((user.full_name or 'USER').upper())} · {fmt('NEXT WATCH')}</b>\n"
        f"{DIVIDER}\n"
        f"<b>◈</b>  {fmt('Total Movies To Watch')}: <b>{count}</b>\n\n"
    )
    if not movies:
        body = (
            f"<blockquote>{fmt('Your Next Watch list is empty right now.')}\n"
            f"{fmt('Search any movie with')} <code>/letterboxd</code> {fmt('or')} <code>/imdb</code> "
            f"{fmt('and tap')} <b>🕒 Watch Later</b> {fmt('to add it!')}</blockquote>"
        )
        overflow_lines: list[str] = []
    else:
        cap_lines: list[str] = []
        overflow_lines = []
        for idx, m in enumerate(movies, start=1):
            yr = f" ({escape(str(m['year']))})" if m.get("year") and str(m.get("year")) != "N/A" else ""
            title_txt = escape(str(m.get("title") or "Movie"))
            lb_url = str(m.get("lb_url") or "")
            title_html = f'<a href="{escape(lb_url)}">{title_txt}</a>' if lb_url else f"<b>{title_txt}</b>"
            plot = str(m.get("plot") or m.get("genre") or "").strip()
            snippet = f"\n   <i>{escape(plot[:82] + ('…' if len(plot) > 82 else ''))}</i>" if plot else ""
            entry = f"<b>{idx}.</b> 🕒 {title_html}{yr}{snippet}"
            if len(header) + len("\n".join(cap_lines + [entry])) <= 940 and idx <= 6:
                cap_lines.append(entry)
            else:
                overflow_lines.append(entry)
        body = "\n".join(cap_lines)

    caption = (header + body)[:1020]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"↻  {fmt('Refresh')}", callback_data="nw:open"),
                InlineKeyboardButton(text=f"🎬  {fmt('Watchlist')}", callback_data="wl:open"),
            ],
            [
                InlineKeyboardButton(text=f"←  {fmt('Start')}", callback_data="menu:home"),
            ],
        ]
    )
    await bot.send_animation(
        chat_id=chat_id,
        animation=BufferedInputFile(gif_bytes, filename=f"nextwatch_{user.id}.gif"),
        caption=caption,
        reply_markup=kb,
    )
    if overflow_lines:
        extra = "\n".join(overflow_lines[:18])
        await bot.send_message(
            chat_id=chat_id,
            text=f"<b>🕒 {fmt('MORE ON YOUR NEXT WATCH LIST')}</b>\n{DIVIDER}\n{extra}",
            disable_web_page_preview=True,
        )


@router.message(Command("nextwatch", "nw", ignore_case=True))
async def cmd_nextwatch(message: Message) -> None:
    if not message.from_user:
        return
    status = await message.answer(f"<i>{fmt('Rendering your animated Next Watch card...')}</i>")
    try:
        await _send_nextwatch_card(message.bot, message.chat.id, message.from_user)
        await status.delete()
    except Exception as exc:
        await status.edit_text(f"Could not render Next Watch card: <code>{escape(str(exc))}</code>")


@router.callback_query(F.data == "nw:open")
async def cb_open_nextwatch(callback: CallbackQuery) -> None:
    if not callback.from_user:
        await callback.answer()
        return
    await callback.answer("Rendering your animated Next Watch card...")
    await _send_nextwatch_card(callback.bot, callback.message.chat.id, callback.from_user)


@router.message(Command("profile", "card", "me", ignore_case=True))
async def cmd_profile_card(message: Message) -> None:
    if not message.from_user:
        return
    from handlers.start import send_profile_card
    status = await message.answer(f"<i>{fmt('Rendering your animated Cinema Passport...')}</i>")
    try:
        await send_profile_card(message.bot, message.chat.id, message.from_user)
        await status.delete()
    except Exception as exc:
        await status.edit_text(f"Could not render Cinema Passport: <code>{escape(str(exc))}</code>")


@router.message(Command("pick", "tonight", ignore_case=True))
async def cmd_pick(message: Message) -> None:
    from handlers.start import send_movie_pick
    await send_movie_pick(message)


@router.message(Command("mood", ignore_case=True))
async def cmd_mood(message: Message) -> None:
    from utils.fonts import mood_keyboard
    await message.answer(
        f"<b>🎭 {fmt('MOOD MOVIE PICKER')}</b>\n{DIVIDER}\n"
        f"<blockquote>{fmt('Pick your vibe right now and get a hand-picked cinema gem with 4★ rating & Watch Later!')}</blockquote>",
        reply_markup=mood_keyboard(),
    )


@router.message(Command("top", "leaderboard", ignore_case=True))
async def cmd_top_cinephiles(message: Message) -> None:
    from handlers.start import send_leaderboard
    await send_leaderboard(message)


@router.message(Command("ottrelases", "ottreleases", "ottlist", ignore_case=True))
async def cmd_ott_releases_dm(message: Message) -> None:
    """Public member DM command: show verified 2027+ OTT releases (released + upcoming) with platforms in monospace."""
    from utils.releases import get_ott_releases_dm_pages
    status = await message.answer("<pre>Researching verified 2027 OTT releases across all official platforms…</pre>")
    try:
        pages = await get_ott_releases_dm_pages(force_refresh=False)
    except Exception as exc:
        logger.warning("DM /ottreleases failed: %s", exc)
        await status.edit_text("<pre>Could not fetch OTT list right now. Please try again in a moment.</pre>")
        return
    if not pages:
        await status.edit_text("<pre>No verified 2027 OTT releases found yet.</pre>")
        return
    try:
        await status.edit_text(pages[0], disable_web_page_preview=True)
    except Exception:
        await message.answer(pages[0], disable_web_page_preview=True)
    for extra in pages[1:]:
        await message.answer(extra, disable_web_page_preview=True)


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


@router.message(Command("instantdel", "autodelete", "2sdel", ignore_case=True))
async def cmd_instant_delete(message: Message, command: CommandObject) -> None:
    if message.chat.type == "private":
        await open_group_selector(message, message.from_user.id, purpose="panel")
        return
    if not await _is_admin(message.bot, message.chat.id, message.from_user.id):
        return
    from utils.scheduler import bot_can_delete_in_chat
    can_del = await bot_can_delete_in_chat(message.bot, message.chat.id)
    warn = "" if can_del else "\n\n⚠️ <b>Action Needed:</b> Make bot Admin and enable <b>Delete Messages</b>!"
    arg = (command.args or "").strip().lower()
    await ensure_group(message.chat.id, message.chat.title or "Group")
    if arg in ("on", "enable", "1"):
        await update_group_field(message.chat.id, "instant_delete_enabled", 1)
        await message.answer(f"<b>⚡ {fmt('2s Auto Delete Enabled')}</b> · <code>2 sec</code>{warn}")
    elif arg in ("off", "disable", "0"):
        await update_group_field(message.chat.id, "instant_delete_enabled", 0)
        await message.answer(f"<b>✓ {fmt('2s Auto Delete Disabled')}</b>")
    elif arg in ("all", "everyone"):
        await update_group_field(message.chat.id, "instant_delete_all", 1)
        await update_group_field(message.chat.id, "instant_delete_enabled", 1)
        await message.answer(f"<b>⚡ {fmt('2s Delete Scope: EVERYONE')}</b> (incl. Admin/Owner chat){warn}")
    elif arg in ("members", "member"):
        await update_group_field(message.chat.id, "instant_delete_all", 0)
        await message.answer(f"<b>✓ {fmt('2s Delete Scope: MEMBERS ONLY')}</b>{warn}")
    elif arg.isdigit():
        sec = max(1, min(60, int(arg)))
        await update_group_field(message.chat.id, "instant_delete_seconds", sec)
        await update_group_field(message.chat.id, "instant_delete_enabled", 1)
        await message.answer(f"<b>⚡ {fmt('2s Auto Delete Set To')}</b> <code>{sec} sec</code>{warn}")
    else:
        await message.reply("Usage: <code>/instantdel on | off | 2 | all | members</code>")


@router.message(Command("clean", ignore_case=True))
async def cmd_clean_dm(message: Message) -> None:
    """Clean bot DM chat on demand — deletes all recent non-broadcast messages, keeps broadcasts safe."""
    if message.chat.type != "private":
        await message.reply("Use <code>/clean</code> in bot DM! For groups use <code>/autoclean</code> or <code>/instantdel</code>.")
        return

    chat_id = message.chat.id
    protected_ids = await get_protected_message_ids(chat_id)
    start_id = max(1, message.message_id - 199)
    to_delete = [mid for mid in range(message.message_id, start_id - 1, -1) if mid not in protected_ids]

    deleted_batches = 0
    for i in range(0, len(to_delete), 100):
        chunk = to_delete[i : i + 100]
        try:
            await message.bot.delete_messages(chat_id=chat_id, message_ids=chunk)
            deleted_batches += 1
        except Exception:
            for mid in chunk:
                try:
                    await message.bot.delete_message(chat_id=chat_id, message_id=mid)
                except Exception:
                    pass

    kept = len(protected_ids)
    note = await message.bot.send_message(
        chat_id=chat_id,
        text=(
            f"<b>✨ {fmt('DM CHAT CLEANED')}</b>\n"
            f"<i>{fmt('Protected broadcast messages kept safe')}: <b>{kept}</b></i>"
        ),
    )
    await asyncio.sleep(3)
    try:
        await message.bot.delete_message(chat_id=chat_id, message_id=note.message_id)
    except Exception:
        pass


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


@router.message(Command("checkmongo"))
async def cmd_check_mongo(message: Message) -> None:
    """Owner-only: list every database & collection in your MongoDB Atlas cluster."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    cols = await list_mongo_collections()
    if not cols:
        await message.answer("MongoDB disconnected — retrying connection...")
        await init_mongo()
        cols = await list_mongo_collections()
    s = await get_stats()
    if not cols:
        await message.answer(
            "No MongoDB collections found (or Atlas unreachable).\n"
            "Check MongoDB Atlas: Cluster is Active (not Paused) & Network Access has 0.0.0.0/0."
        )
        return
    lines = "\n".join(f"<b>◈</b>  <code>{c}</code>" for c in cols[:40])
    await message.answer(
        f"<b>🗄 {fmt('MONGODB COLLECTIONS')}</b>\n{lines}\n\n"
        f"<b>◈</b>  {fmt('Total Unique Members (Old + New)')}: <code>{s['users']}</code>\n"
        f"<i>All old member collections auto-merge into /stats &amp; /broadcast.</i>"
    )


@router.message(Command("importusers"))
async def cmd_import_users(message: Message, command: CommandObject) -> None:
    """Owner-only: import old Telegram user IDs from text or replied .txt/.csv/.json file."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return

    raw_text = (command.args or "").strip()
    reply_msg = message.reply_to_message
    if reply_msg:
        if reply_msg.document:
            buf = io.BytesIO()
            await message.bot.download(reply_msg.document, destination=buf)
            raw_text += " " + buf.getvalue().decode("utf-8", errors="ignore")
        elif reply_msg.text or reply_msg.caption:
            raw_text += " " + (reply_msg.text or reply_msg.caption or "")

    found = [int(x) for x in re.findall(r"\b\d{5,15}\b", raw_text)]
    if not found:
        await message.answer(
            "Reply <code>/importusers</code> to a <code>.txt</code> / <code>.json</code> / <code>.csv</code> file "
            "or paste IDs: <code>/importusers 123456789 987654321</code>"
        )
        return

    status = await message.answer(f"<i>{fmt('Importing')} {len(set(found))} {fmt('unique user IDs...')}</i>")
    saved = await import_user_ids_bulk(found)
    s = await get_stats()
    await status.edit_text(
        f"<b>✓ {fmt('IMPORT COMPLETE')}</b>\n"
        f"<b>◈</b>  {fmt('Processed')}: <code>{saved}</code>\n"
        f"<b>◈</b>  {fmt('Total Members Now')}: <code>{s['users']}</code>"
    )


@router.message(Command("ott", "releases", "newmovies", ignore_case=True))
async def cmd_latest_ott(message: Message) -> None:
    """Public live OTT & new movie releases command."""
    from utils.releases import fetch_live_release_updates, format_latest_ott_list
    status = await message.answer(f"<i>{fmt('Fetching latest OTT & movie releases...')}</i>")
    items = await fetch_live_release_updates(limit=10)
    text, kb = format_latest_ott_list(items)
    await status.edit_text(text, reply_markup=kb)


@router.message(Command("setchannel", ignore_case=True))
async def cmd_set_channel(message: Message, command: CommandObject) -> None:
    """Owner-only: connect or clear the automatic OTT/movie updates channel."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    from database.db import set_bot_setting
    raw = (command.args or "").strip()
    if not raw:
        from utils.releases import get_active_updates_channel
        cur = await get_active_updates_channel()
        await message.answer(
            f"<b>📡 {fmt('UPDATES CHANNEL')}</b>\n{DIVIDER}\n"
            f"Current: <code>{escape(cur or 'Not Set')}</code>\n\n"
            f"Set: <code>/setchannel @yourchannel</code> or <code>/setchannel -1001234567890</code>\n"
            f"Disable: <code>/setchannel off</code>"
        )
        return
    if raw.lower() in ("off", "clear", "none", "disable"):
        await set_bot_setting("updates_channel_id", "")
        await set_bot_setting("autopost_enabled", "0")
        await message.answer("Updates channel cleared and auto-post disabled.")
        return
    target = int(raw) if re.fullmatch(r"-?\d+", raw) else (raw if raw.startswith("@") else f"@{raw}")
    try:
        chat = await message.bot.get_chat(target)
        me = await message.bot.get_me()
        member = await message.bot.get_chat_member(chat.id, me.id)
        if member.status not in ("administrator", "creator"):
            await message.answer(
                f"⚠️ Make me <b>Admin</b> (with Post Messages permission) in <b>{escape(chat.title or str(target))}</b> first!"
            )
            return
        save_val = f"@{chat.username}" if getattr(chat, "username", None) else str(chat.id)
        from utils.releases import is_autoforward_channel
        if await is_autoforward_channel(str(chat.id)) or await is_autoforward_channel(save_val):
            await message.answer(
                f"⚠️ <b>{escape(chat.title or save_val)}</b> is connected for <b>Auto Forward</b>.\n"
                f"News & OTT updates are strictly blocked on Auto Forward channels."
            )
            return
        await set_bot_setting("updates_channel_id", save_val)
        await set_bot_setting("autopost_enabled", "1")
        status_msg = await message.answer(
            f"✅ <b>{fmt('UPDATES CHANNEL CONNECTED')}</b>\n"
            f"Channel: <b>{escape(chat.title or save_val)}</b> (<code>{escape(save_val)}</code>)\n"
            f"Auto-Post: <b>ON</b> (every 2 min · Movies, OTT, Teasers, Trailers, Songs, Albums & Rumours)\n\n"
            f"<i>Posting first live batch right now...</i>"
        )
        from utils.releases import post_new_updates_to_channel
        _, post_res = await post_new_updates_to_channel(message.bot, force=True, max_posts=6)
        await status_msg.edit_text(
            f"✅ <b>{fmt('UPDATES CHANNEL CONNECTED')}</b>\n"
            f"Channel: <b>{escape(chat.title or save_val)}</b> (<code>{escape(save_val)}</code>)\n"
            f"Auto-Post: <b>ON</b> (every 2 min · ⚠️ RUMOUR / ✅ CONFIRMED labels)\n"
            f"First batch: <i>{escape(post_res)}</i>"
        )
    except Exception as exc:
        await message.answer(f"Could not connect channel: <code>{escape(str(exc))}</code>")


@router.message(Command("autopost", ignore_case=True))
async def cmd_autopost(message: Message, command: CommandObject) -> None:
    """Owner-only: enable or disable automatic OTT/movie channel updates."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    from database.db import set_bot_setting
    arg = (command.args or "").strip().lower()
    if arg in ("on", "enable", "1", "true"):
        await set_bot_setting("autopost_enabled", "1")
        await message.answer("✅ <b>OTT & Movie Auto-Post: ON</b>")
    elif arg in ("off", "disable", "0", "false"):
        await set_bot_setting("autopost_enabled", "0")
        await message.answer("🛑 <b>OTT & Movie Auto-Post: OFF</b>")
    else:
        await message.answer("Usage: <code>/autopost on</code> or <code>/autopost off</code>")


@router.message(Command("ottcheck", ignore_case=True))
async def cmd_ott_check(message: Message) -> None:
    """Owner-only: immediately fetch & post latest OTT/movie releases to the connected channel."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    from utils.releases import post_new_updates_to_channel
    status = await message.answer(f"<i>{fmt('Scanning worldwide OTT & new releases...')}</i>")
    _, msg = await post_new_updates_to_channel(message.bot, force=True, max_posts=3)
    await status.edit_text(f"<b>📡 {fmt('CHANNEL UPDATE RESULT')}</b>\n{escape(msg)}")


@router.message(Command("monthlyreport", "pinott", ignore_case=True))
async def cmd_monthly_report(message: Message) -> None:
    """Owner-only: immediately scan worldwide OTT releases (keyless JustWatch + TMDB + RSS) and post/update the pinned table."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    from utils.releases import post_monthly_ott_release_report
    status = await message.answer(f"<i>{fmt('Scanning worldwide OTT releases & updating pinned table...')}</i>")
    _, msg = await post_monthly_ott_release_report(message.bot, force=True)
    await status.edit_text(f"<b>📺 {fmt('MONTHLY OTT TABLE')}</b>\n{escape(msg)}")


@router.message(Command("cleanchannel", ignore_case=True))
async def cmd_clean_channel(message: Message) -> None:
    """Owner-only: delete old untracked channel messages in a message-ID range (preserves current pinned OTT report)."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    parts = (message.text or "").split()
    if len(parts) < 3 or not parts[1].isdigit() or not parts[2].isdigit():
        await message.answer(
            "<b>🧹 Clean Old Channel Posts</b>\n"
            "Usage: <code>/cleanchannel &lt;from_id&gt; &lt;to_id&gt;</code>\n"
            "<i>Tip: Right-click / Copy Link of oldest &amp; newest old posts in your channel — the last number in the link is the message ID.</i>"
        )
        return
    start_id, end_id = int(parts[1]), int(parts[2])
    if start_id > end_id:
        start_id, end_id = end_id, start_id
    if end_id - start_id > 500:
        await message.answer("⚠️ Max 500 messages per run. Split into smaller ranges.")
        return
    from utils.releases import _normalize_chat_target, get_active_updates_channel, _ist_today
    from database.db import get_monthly_report
    channel = await get_active_updates_channel()
    if not channel:
        await message.answer("⚠️ No channel configured. Use /setchannel first.")
        return
    target = _normalize_chat_target(channel)
    cur_rep = await get_monthly_report(_ist_today().strftime("%Y-%m"))
    protected_mid = int((cur_rep or {}).get("message_id") or 0)
    status = await message.answer(f"<i>Deleting channel messages {start_id}–{end_id}...</i>")
    deleted, failed = 0, 0
    for mid in range(start_id, end_id + 1):
        if protected_mid and mid == protected_mid:
            continue
        try:
            await message.bot.delete_message(chat_id=target, message_id=mid)
            deleted += 1
        except Exception:
            failed += 1
        if (deleted + failed) % 20 == 0:
            await asyncio.sleep(0.5)
    await status.edit_text(
        f"<b>🧹 {fmt('CHANNEL CLEANUP DONE')}</b>\n"
        f"Deleted: <b>{deleted}</b> · Skipped/Missing: <b>{failed}</b>"
    )


@router.message(Command("joinreq", "joinrequest", ignore_case=True))
async def cmd_joinreq(message: Message, command: CommandObject) -> None:
    """Owner-only: toggle & inspect Auto Join Request Accept + Mandatory DM Mode."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        uid = message.from_user.id if message.from_user else None
        logger.warning("cmd_joinreq non-owner: sender=%s chat=%s", uid, message.chat.id)
        await message.answer(
            f"<b>🚪 {fmt('HOW AUTO JOIN REQUEST WORKS')}</b>\n{DIVIDER}\n"
            f"1. Send a join request to our connected group or channel.\n"
            f"2. Our bot automatically detects your request and sends you an approval DM before accepting.\n"
            f"3. Your request is instantly approved right after.\n"
            f"4. Open the bot DM and send <code>/start</code> to receive all updates.\n\n"
            f"<i>Note: Only the bot owner can change Auto Join Request settings.</i>"
        )
        return
    raw = (command.args or "").strip().lower()
    parts = raw.split()
    if parts:
        if parts[0] in ("on", "enable", "1"):
            await set_bot_setting("joinreq_auto_approve", "1")
        elif parts[0] in ("off", "disable", "0"):
            await set_bot_setting("joinreq_auto_approve", "0")
        elif parts[0] == "dm" and len(parts) >= 2:
            if parts[1] in ("on", "enable", "1"):
                await set_bot_setting("joinreq_mandatory_dm", "1")
            elif parts[1] in ("off", "disable", "0"):
                await set_bot_setting("joinreq_mandatory_dm", "0")
    jr_on = (await get_bot_setting("joinreq_auto_approve", "1")).strip() != "0"
    dm_on = (await get_bot_setting("joinreq_mandatory_dm", "1")).strip() != "0"
    jr_app = int((await get_bot_setting("joinreq_approved_count", "0")) or "0")
    jr_dm_ok = int((await get_bot_setting("joinreq_dm_sent_count", "0")) or "0")
    jr_dm_fail = int((await get_bot_setting("joinreq_dm_failed_count", "0")) or "0")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=f"{'🟢' if jr_on else '🔴'}  Auto Join Accept: {'ON' if jr_on else 'OFF'}",
                callback_data="own:joinreq_toggle",
            ),
            InlineKeyboardButton(
                text=f"{'🟢' if dm_on else '🔴'}  Mandatory DM: {'ON' if dm_on else 'OFF'}",
                callback_data="own:joinreq_dm_toggle",
            ),
        ],
        [InlineKeyboardButton(text=f"👑  {fmt('Open Owner Panel')}", callback_data="own:panel")],
    ])
    await message.answer(
        f"<b>🚪 {fmt('AUTO JOIN REQUEST SETTINGS')}</b>\n{DIVIDER}\n"
        f"<b>◈</b>  Auto Accept: <b>{'ON' if jr_on else 'OFF'}</b>\n"
        f"<b>◈</b>  Mandatory DM Mode: <b>{'ON' if dm_on else 'OFF'}</b>\n"
        f"<b>◈</b>  Approved: <code>{jr_app}</code> · DM Sent: <code>{jr_dm_ok}</code> · DM Failed/Blocked: <code>{jr_dm_fail}</code>\n\n"
        f"<i>Commands:</i> <code>/joinreq on|off</code> · <code>/joinreq dm on|off</code>",
        reply_markup=kb,
    )


async def _inc_bot_counter(key: str) -> int:
    try:
        cur = int((await get_bot_setting(key, "0")) or "0") + 1
        await set_bot_setting(key, str(cur))
        return cur
    except Exception:
        return 0


@router.chat_join_request()
async def on_chat_join_request(event: ChatJoinRequest) -> None:
    """MANDATORY DM MODE:
    1) Detect join request on ANY connected channel/group (when Auto Join Accept toggle is ON).
    2) Send DM to Telegram's temporary user_chat_id BEFORE approving the request
       (creates the bot chat in the user's Telegram chat list with NO prior /start needed!).
    3) Auto-approve the join request immediately after the DM attempt.
    4) Permanently save user record in SQLite + MongoDB so they show in /stats & /broadcast."""
    user = event.from_user
    if not user:
        return
    try:
        auto_on = (await get_bot_setting("joinreq_auto_approve", "1")).strip() != "0"
    except Exception:
        auto_on = True
    if not auto_on:
        logger.info("Join request skipped (Auto Join Accept is OFF): user=%s", user.id)
        return
    try:
        mandatory_dm = (await get_bot_setting("joinreq_mandatory_dm", "1")).strip() != "0"
    except Exception:
        mandatory_dm = True

    dm_chat_id = int(getattr(event, "user_chat_id", 0) or user.id)
    default_label = "Group" if getattr(event.chat, "type", "") in ("group", "supergroup") else "Channel"
    channel_title = (getattr(event.chat, "title", None) or default_label).strip()
    dm_text = (
        f"<b>Our Request Bot</b>\n"
        f"Your request to join <b>{escape(channel_title)}</b> has been approved!\n\n"
        f"Send /start for more updates."
    )

    dm_sent = False
    if mandatory_dm:
        for attempt in range(1, 4):
            try:
                await event.bot.send_message(
                    chat_id=dm_chat_id,
                    text=dm_text,
                    disable_web_page_preview=True,
                )
                dm_sent = True
                logger.info("Join request DM sent BEFORE approval: user=%s chat_id=%s channel=%s", user.id, dm_chat_id, channel_title)
                break
            except TelegramRetryAfter as exc:
                await asyncio.sleep(float(getattr(exc, "retry_after", 1)) + 0.5)
            except TelegramForbiddenError:
                logger.warning("Join request DM blocked by user=%s channel=%s", user.id, channel_title)
                break
            except TelegramBadRequest as exc:
                if dm_chat_id != user.id:
                    try:
                        await event.bot.send_message(
                            chat_id=user.id,
                            text=dm_text,
                            disable_web_page_preview=True,
                        )
                        dm_sent = True
                        logger.info("Join request DM sent via fallback user.id=%s channel=%s", user.id, channel_title)
                        break
                    except Exception:
                        pass
                logger.warning("Join request DM bad request user=%s: %s", user.id, exc)
                break
            except Exception as exc:
                if attempt < 3:
                    await asyncio.sleep(0.8)
                else:
                    logger.warning("Join request DM failed user=%s channel=%s: %s", user.id, channel_title, exc)
        await _inc_bot_counter("joinreq_dm_sent_count" if dm_sent else "joinreq_dm_failed_count")

    approved_ok = False
    for attempt in range(1, 3):
        try:
            await event.approve()
            approved_ok = True
            logger.info("Join request auto-approved: user=%s channel=%s dm_sent=%s", user.id, channel_title, dm_sent)
            break
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(getattr(exc, "retry_after", 1)) + 0.5)
        except TelegramBadRequest as exc:
            err = str(exc).lower()
            if "already" in err or "hide_requester_missing" in err:
                logger.info("Join request already handled: user=%s channel=%s (%s)", user.id, channel_title, exc)
            else:
                logger.warning("Join request approve failed: user=%s channel=%s (%s)", user.id, channel_title, exc)
            break
        except Exception as exc:
            if attempt < 2:
                await asyncio.sleep(0.5)
            else:
                logger.warning("Join request approve error: user=%s channel=%s: %s", user.id, channel_title, exc)
    if approved_ok:
        await _inc_bot_counter("joinreq_approved_count")

    try:
        await upsert_user(user.id, user.first_name or "User", user.username)
    except Exception as exc:
        logger.debug("Join request upsert_user skip user=%s: %s", user.id, exc)


async def _resolve_channel_ref(message: Message, raw_arg: str) -> tuple[str, str, str, str | None]:
    """Resolve a Source/Target channel from command arg (@username / -100id) OR replied forwarded channel post."""
    ref: str | int | None = None
    arg = (raw_arg or "").strip()
    if arg:
        if arg.lstrip("-").isdigit():
            ref = int(arg)
        elif arg.startswith("@"):
            ref = arg
        else:
            ref = f"@{arg}"
    elif message.reply_to_message:
        r = message.reply_to_message
        fwd_chat = getattr(r, "forward_from_chat", None)
        if not fwd_chat:
            origin = getattr(r, "forward_origin", None)
            fwd_chat = getattr(origin, "chat", None) if origin else None
        if fwd_chat and getattr(fwd_chat, "id", None):
            ref = int(fwd_chat.id)
    if ref is None:
        return "", "", "", "Provide a channel ID/username (e.g. <code>-1001234567890</code> or <code>@mychannel</code>) or reply to a forwarded message from that channel."
    try:
        chat = await message.bot.get_chat(ref)
        title = (getattr(chat, "title", None) or getattr(chat, "username", None) or str(chat.id)).strip()
        uname = f"@{chat.username.lower()}" if getattr(chat, "username", None) else ""
        return str(chat.id), title, uname, None
    except Exception as exc:
        return "", "", "", f"Could not access channel (make sure bot is Admin in that channel): <code>{escape(str(exc))}</code>"


async def render_autoforward_status() -> tuple[str, InlineKeyboardMarkup]:
    af_on = (await get_bot_setting("autoforward_enabled", "0")).strip() == "1"
    hs_on = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    src_id = (await get_bot_setting("autoforward_source_id", "")).strip()
    src_title = (await get_bot_setting("autoforward_source_title", "")).strip()
    tgt_id = (await get_bot_setting("autoforward_target_id", "")).strip()
    tgt_title = (await get_bot_setting("autoforward_target_title", "")).strip()
    ok_cnt = int((await get_bot_setting("autoforward_count", "0")) or "0")
    fail_cnt = int((await get_bot_setting("autoforward_failed_count", "0")) or "0")
    src_disp = f"{escape(src_title)} (<code>{escape(src_id)}</code>)" if src_id else "<i>Not Connected — use</i> <code>/setsource &lt;id/@username&gt;</code>"
    tgt_disp = f"{escape(tgt_title)} (<code>{escape(tgt_id)}</code>)" if tgt_id else "<i>Not Connected — use</i> <code>/settarget &lt;id/@username&gt;</code>"
    mode_lbl = "Copy Mode (No Forward Tag / Hide Sender ON)" if hs_on else "Forward Mode (Sender Tag Visible)"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=f"{'🟢' if af_on else '🔴'}  Auto Forward: {'ON' if af_on else 'OFF'}",
                callback_data="own:af_toggle",
            ),
            InlineKeyboardButton(
                text=f"{'🟢' if hs_on else '🔴'}  Hide Sender: {'ON' if hs_on else 'OFF'}",
                callback_data="own:af_hidesender_toggle",
            ),
        ],
        [
            InlineKeyboardButton(
                text="🔄  Swap 1 ⇄ 2",
                callback_data="own:af_swap",
            ),
            InlineKeyboardButton(
                text="♻️  Reset Both",
                callback_data="own:af_clear_all",
            ),
        ],
        [
            InlineKeyboardButton(
                text="🗑  Clear Source (1st)",
                callback_data="own:af_clear_src",
            ),
            InlineKeyboardButton(
                text="🗑  Clear Target (2nd)",
                callback_data="own:af_clear_tgt",
            ),
        ],
        [InlineKeyboardButton(text=f"👑  {fmt('Open Owner Panel')}", callback_data="own:panel")],
    ])
    text = (
        f"<b>🔀 {fmt('AUTO FORWARD CONNECTOR')}</b>\n{DIVIDER}\n"
        f"<b>1️⃣  Source Channel (Files From):</b>\n"
        f"    {src_disp}\n"
        f"        <b>⬇️</b>\n"
        f"<b>2️⃣  Target Channel (Send To):</b>\n"
        f"    {tgt_disp}\n\n"
        f"<b>◈</b>  Auto Forward: <b>{'ON' if af_on else 'OFF'}</b>\n"
        f"<b>◈</b>  Hide Sender Name: <b>{'ON' if hs_on else 'OFF'}</b>\n"
        f"<b>◈</b>  Mode: <i>{mode_lbl}</i>\n"
        f"<b>◈</b>  Forwarded: <code>{ok_cnt}</code> · Failed: <code>{fail_cnt}</code>\n\n"
        f"<i>Setup / Edit:</i>\n"
        f"• <code>/setsource -100...</code> · <code>/settarget -100...</code>\n"
        f"• <code>/forwardold 1 500</code> (or paste 2 post links · old files!)\n"
        f"• <code>/forwardstop</code> · <code>/forward swap</code> · <code>/forward clear</code>\n"
        f"• <code>/forward on|off</code> · <code>/forward hidesender on|off</code>"
    )
    return text, kb


async def _set_af_channel(message: Message, role: str, raw_arg: str) -> None:
    cid, title, uname, err = await _resolve_channel_ref(message, raw_arg)
    if err:
        await message.answer(f"<b>⚠️ {err}</b>")
        return
    other_role = "target" if role == "source" else "source"
    cur_id = (await get_bot_setting(f"autoforward_{role}_id", "")).strip()
    cur_title = (await get_bot_setting(f"autoforward_{role}_title", "")).strip()
    cur_uname = (await get_bot_setting(f"autoforward_{role}_uname", "")).strip()
    other_id = (await get_bot_setting(f"autoforward_{other_role}_id", "")).strip()
    swapped_note = ""
    if other_id and other_id == cid:
        if cur_id and cur_id != cid:
            await set_bot_setting(f"autoforward_{other_role}_id", cur_id)
            await set_bot_setting(f"autoforward_{other_role}_title", cur_title)
            await set_bot_setting(f"autoforward_{other_role}_uname", cur_uname)
            swapped_note = " <i>(Auto-swapped 1st ⇄ 2nd)</i>"
        else:
            await set_bot_setting(f"autoforward_{other_role}_id", "")
            await set_bot_setting(f"autoforward_{other_role}_title", "")
            await set_bot_setting(f"autoforward_{other_role}_uname", "")
            await set_bot_setting("autoforward_enabled", "0")
            swapped_note = f" <i>(Moved from {other_role} — set a new {other_role})</i>"
    await set_bot_setting(f"autoforward_{role}_id", cid)
    await set_bot_setting(f"autoforward_{role}_title", title)
    await set_bot_setting(f"autoforward_{role}_uname", uname)
    # Never allow an Auto Forward channel to stay linked as the News/OTT Updates Channel
    unlinked_note = ""
    cur_updates = (await get_bot_setting("updates_channel_id", "")).strip().lower()
    if cur_updates and cur_updates in {cid.lower(), uname.lower()}:
        await set_bot_setting("updates_channel_id", "")
        await set_bot_setting("autopost_enabled", "0")
        unlinked_note = "\n<i>🛑 Also unlinked from News/OTT Updates Channel so news will NEVER post here.</i>"
    text, kb = await render_autoforward_status()
    step_lbl = "1st — Source Channel" if role == "source" else "2nd — Target Channel"
    await message.answer(
        f"<b>✅ Connected ({step_lbl}):</b> <code>{escape(title)}</code>{swapped_note}{unlinked_note}\n\n{text}",
        reply_markup=kb,
    )


@router.message(Command("setsource", ignore_case=True))
async def cmd_set_source(message: Message, command: CommandObject) -> None:
    """Owner-only: connect 1st channel (Source channel where files come from)."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    await _set_af_channel(message, "source", command.args or "")


@router.message(Command("settarget", ignore_case=True))
async def cmd_set_target(message: Message, command: CommandObject) -> None:
    """Owner-only: connect 2nd channel (Target channel where files are sent)."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    await _set_af_channel(message, "target", command.args or "")


@router.message(Command("forward", "autoforward", ignore_case=True))
async def cmd_forward(message: Message, command: CommandObject) -> None:
    """Owner-only: Channel -> Channel Auto Forward connector & Hide Sender Name toggles."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        uid = message.from_user.id if message.from_user else None
        logger.warning("cmd_forward non-owner: sender=%s chat=%s", uid, message.chat.id)
        await message.answer(
            f"<b>🔀 {fmt('AUTO FORWARD')}</b>\n{DIVIDER}\n"
            f"This feature automatically copies files from one connected channel to another with the sender name hidden.\n\n"
            f"<i>Note: Only the bot owner can configure Auto Forward channels and settings.</i>"
        )
        return
    raw = (command.args or "").strip()
    parts = raw.split(maxsplit=1)
    if parts:
        sub = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""
        if sub in ("source", "src", "from", "1"):
            await _set_af_channel(message, "source", rest)
            return
        if sub in ("target", "dest", "to", "2"):
            await _set_af_channel(message, "target", rest)
            return
        if sub in ("on", "enable", "1"):
            src_id = (await get_bot_setting("autoforward_source_id", "")).strip()
            tgt_id = (await get_bot_setting("autoforward_target_id", "")).strip()
            if not src_id or not tgt_id:
                await message.answer("<b>⚠️ Connect BOTH Source (1st) and Target (2nd) channels first!</b>\nUse <code>/setsource</code> and <code>/settarget</code>.")
                return
            await set_bot_setting("autoforward_enabled", "1")
        elif sub in ("off", "disable", "0"):
            await set_bot_setting("autoforward_enabled", "0")
        elif sub in ("hidesender", "hide", "copy"):
            val = rest.lower()
            if val in ("on", "enable", "1"):
                await set_bot_setting("autoforward_hide_sender", "1")
            elif val in ("off", "disable", "0"):
                await set_bot_setting("autoforward_hide_sender", "0")
        elif sub in ("desc", "description", "caption", "captions"):
            val = rest.lower()
            if val in ("off", "hide", "strip", "remove", "0", "none"):
                await set_bot_setting("autoforward_strip_caption", "1")
            elif val in ("on", "show", "keep", "1"):
                await set_bot_setting("autoforward_strip_caption", "0")
        elif sub in ("swap", "switch", "reverse"):
            s_id = (await get_bot_setting("autoforward_source_id", "")).strip()
            s_title = (await get_bot_setting("autoforward_source_title", "")).strip()
            s_uname = (await get_bot_setting("autoforward_source_uname", "")).strip()
            t_id = (await get_bot_setting("autoforward_target_id", "")).strip()
            t_title = (await get_bot_setting("autoforward_target_title", "")).strip()
            t_uname = (await get_bot_setting("autoforward_target_uname", "")).strip()
            await set_bot_setting("autoforward_source_id", t_id)
            await set_bot_setting("autoforward_source_title", t_title)
            await set_bot_setting("autoforward_source_uname", t_uname)
            await set_bot_setting("autoforward_target_id", s_id)
            await set_bot_setting("autoforward_target_title", s_title)
            await set_bot_setting("autoforward_target_uname", s_uname)
        elif sub in ("clear", "reset", "disconnect"):
            await set_bot_setting("autoforward_enabled", "0")
            which = rest.lower()
            if which in ("source", "src", "1"):
                await set_bot_setting("autoforward_source_id", "")
                await set_bot_setting("autoforward_source_title", "")
                await set_bot_setting("autoforward_source_uname", "")
            elif which in ("target", "dest", "2"):
                await set_bot_setting("autoforward_target_id", "")
                await set_bot_setting("autoforward_target_title", "")
                await set_bot_setting("autoforward_target_uname", "")
            else:
                await set_bot_setting("autoforward_source_id", "")
                await set_bot_setting("autoforward_source_title", "")
                await set_bot_setting("autoforward_source_uname", "")
                await set_bot_setting("autoforward_target_id", "")
                await set_bot_setting("autoforward_target_title", "")
                await set_bot_setting("autoforward_target_uname", "")
        elif sub in ("stop", "cancel"):
            await _stop_forwardold(message)
            return
        elif sub in ("old", "all", "copyold", "batch"):
            await _start_forwardold_from_args(message, rest)
            return
    text, kb = await render_autoforward_status()
    await message.answer(text, reply_markup=kb)


_AF_BATCH_STOP = False
_AF_BATCH_RUNNING = False
_AF_BATCH_TASK: asyncio.Task | None = None


def _parse_msg_id_or_link(raw: str) -> int | None:
    s = (raw or "").strip().split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if not s:
        return None
    if s.isdigit():
        val = int(s)
        return val if val > 0 else None
    m = re.search(r"t\.me/(?:c/\d+|[A-Za-z0-9_]+)(?:/\d+)?/(\d+)$", s)
    if m:
        val = int(m.group(1))
        return val if val > 0 else None
    return None


def _parse_channel_post_link(raw: str) -> tuple[str | int | None, int | None]:
    """Parse a Telegram channel post link into (chat_ref, message_id).
    Supports private (t.me/c/1234567890/42) and public (t.me/mychannel/42) links, with optional topic/query."""
    s = (raw or "").strip()
    if not s:
        return None, None
    s = s.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    m_priv = re.search(r"(?:^|//|www\.)t\.me/c/(\d+)(?:/\d+)?/(\d+)$", s, re.IGNORECASE)
    if m_priv:
        mid = int(m_priv.group(2))
        return (int(f"-100{m_priv.group(1)}"), mid) if mid > 0 else (None, None)
    m_pub = re.search(r"(?:^|//|www\.)t\.me/([A-Za-z][A-Za-z0-9_]{3,})(?:/\d+)?/(\d+)$", s, re.IGNORECASE)
    if m_pub:
        uname = m_pub.group(1).lower()
        if uname not in ("c", "joinchat", "addstickers", "share", "s", "proxy", "socks", "iv", "login"):
            mid = int(m_pub.group(2))
            return (f"@{uname}", mid) if mid > 0 else (None, None)
    return None, None


def _extract_forwarded_channel_post(message: Message) -> tuple[int | None, str, int | None]:
    """Extract (channel_id, channel_title, original_message_id) from a post forwarded to the bot DM."""
    origin = getattr(message, "forward_origin", None)
    if origin is not None:
        ch = getattr(origin, "chat", None)
        mid = getattr(origin, "message_id", None)
        if ch and getattr(ch, "id", None) and mid:
            title = (getattr(ch, "title", None) or getattr(ch, "username", None) or str(ch.id)).strip()
            return int(ch.id), title, int(mid)
    fwd_ch = getattr(message, "forward_from_chat", None)
    fwd_mid = getattr(message, "forward_from_message_id", None)
    if fwd_ch and getattr(fwd_ch, "id", None) and fwd_mid:
        title = (getattr(fwd_ch, "title", None) or getattr(fwd_ch, "username", None) or str(fwd_ch.id)).strip()
        return int(fwd_ch.id), title, int(fwd_mid)
    return None, "", None


async def _stop_forwardold(target) -> None:
    global _AF_BATCH_STOP
    if not _AF_BATCH_RUNNING:
        if isinstance(target, CallbackQuery):
            await target.answer("No batch forward is running.", show_alert=True)
        else:
            await target.answer("<i>No old-files batch forward is running right now.</i>")
        return
    _AF_BATCH_STOP = True
    if isinstance(target, CallbackQuery):
        await target.answer("Stopping batch forward safely...")
    else:
        await target.answer("<b>⏹ Stopping old-files batch forward...</b>")


_AF_RATE_PER_MINUTE = 40
_AF_SLOT_SECONDS = 60.0 / _AF_RATE_PER_MINUTE  # 1.50s per copied file = exactly 40 files/min


async def _copy_or_forward_one(
    bot,
    src_id: int,
    tgt_id: int,
    msg_id: int,
    hide_sender: bool,
    strip_caption: bool = True,
) -> str:
    """Returns 'ok', 'skip' (missing/deleted/service message), or 'fail'.
    Retries FloodWait independently so zero files are dropped under rate limits.
    When strip_caption=True with hide_sender=True, sends caption='' so ONLY the built-in file name remains."""
    flood_retries = 0
    err_retries = 0
    use_strip = bool(strip_caption)
    while True:
        try:
            if hide_sender:
                if use_strip:
                    await bot.copy_message(
                        chat_id=tgt_id,
                        from_chat_id=src_id,
                        message_id=msg_id,
                        caption="",
                    )
                else:
                    await bot.copy_message(
                        chat_id=tgt_id,
                        from_chat_id=src_id,
                        message_id=msg_id,
                    )
            else:
                await bot.forward_message(chat_id=tgt_id, from_chat_id=src_id, message_id=msg_id)
            return "ok"
        except TelegramRetryAfter as exc:
            flood_retries += 1
            if flood_retries > 12:
                logger.warning("Old-forward too many FloodWaits src=%s tgt=%s msg=%s", src_id, tgt_id, msg_id)
                return "fail"
            await asyncio.sleep(float(getattr(exc, "retry_after", 1)) + 0.6)
        except TelegramBadRequest as exc:
            err = str(exc).lower()
            if use_strip and hide_sender and any(k in err for k in ("caption", "parse", "entity")):
                # Fallback once without caption kwarg for special message types
                use_strip = False
                continue
            if any(k in err for k in ("not found", "message to copy", "message to forward", "can't be copied", "can't be forwarded", "empty", "deleted", "service")):
                return "skip"
            logger.warning("Old-forward bad request src=%s tgt=%s msg=%s: %s", src_id, tgt_id, msg_id, exc)
            return "fail"
        except TelegramForbiddenError as exc:
            logger.warning("Old-forward forbidden src=%s tgt=%s msg=%s: %s", src_id, tgt_id, msg_id, exc)
            return "fail"
        except Exception as exc:
            err_retries += 1
            if err_retries < 5:
                await asyncio.sleep(0.8 * err_retries)
            else:
                logger.warning("Old-forward error src=%s tgt=%s msg=%s: %s", src_id, tgt_id, msg_id, exc)
                return "fail"


def _af_stop_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏹  Stop Forwarding", callback_data="afold:stop")]
    ])


async def _run_ordered_batch_forward(
    bot,
    status_msg: Message,
    src_raw: str,
    tgt_raw: str,
    start_id: int,
    end_id: int | None,
    probe_after_end: bool = False,
) -> None:
    """Strictly copy messages in exact ascending order (start_id -> end_id) at 40 files/minute (1.5s/file)
    with NO gaps skipped early and descriptions stripped (File Name Only) by default."""
    global _AF_BATCH_STOP, _AF_BATCH_RUNNING
    hide_sender = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    strip_caption = (await get_bot_setting("autoforward_strip_caption", "1")).strip() != "0"
    src_title = (await get_bot_setting("autoforward_source_title", src_raw)).strip()
    tgt_title = (await get_bot_setting("autoforward_target_title", tgt_raw)).strip()
    mode_lbl = (
        "File Name Only · Hide Sender ON"
        if (hide_sender and strip_caption)
        else ("Hide Sender ON (Copy Mode)" if hide_sender else "Forward Tag ON")
    )
    range_lbl = (
        f"{start_id} → {end_id}+ (ordered)"
        if (end_id is not None and probe_after_end)
        else (f"{start_id} → {end_id} (ordered)" if end_id is not None else f"{start_id} → Latest (ordered)")
    )
    _AF_BATCH_STOP = False
    _AF_BATCH_RUNNING = True
    copied = 0
    skipped = 0
    failed = 0
    consecutive_empty = 0
    last_id = start_id
    last_copied_id = 0
    stopped = False
    batch_started = time.monotonic()
    try:
        src_int = int(src_raw)
        tgt_int = int(tgt_raw)
        msg_id = start_id
        while True:
            if _AF_BATCH_STOP:
                stopped = True
                break
            if end_id is not None and not probe_after_end and msg_id > end_id:
                break
            last_id = msg_id
            slot_start = time.monotonic()
            res = await _copy_or_forward_one(
                bot, src_int, tgt_int, msg_id, hide_sender, strip_caption=strip_caption
            )
            if res == "ok":
                copied += 1
                last_copied_id = msg_id
                consecutive_empty = 0
                await _inc_bot_counter("autoforward_count")
                await set_bot_setting("autoforward_last_id", str(msg_id))
                if copied % 10 == 0 or copied == 1:
                    elapsed_min = max((time.monotonic() - batch_started) / 60.0, 1.0 / 60.0)
                    avg_rate = copied / elapsed_min
                    try:
                        await status_msg.edit_text(
                            f"<b>📦 {fmt('OLD FILES FORWARDING IN ORDER...')}</b>\n"
                            f"<code>{escape(src_title)}</code> ➜ <code>{escape(tgt_title)}</code>\n"
                            f"At ID: <code>{msg_id}</code> ({range_lbl})\n"
                            f"Speed: <code>{avg_rate:.1f}/min</code> (Target: <code>{_AF_RATE_PER_MINUTE}/min</code>)\n"
                            f"Mode: <i>{mode_lbl}</i>\n"
                            f"✅ Copied: <code>{copied}</code> · ⏭ Skipped: <code>{skipped}</code> · ❌ Failed: <code>{failed}</code>",
                            reply_markup=_af_stop_keyboard(),
                        )
                    except Exception:
                        pass
                # Exact monotonic pacing: 1.50s per copied file = 40 files/minute consistently
                wait_s = _AF_SLOT_SECONDS - (time.monotonic() - slot_start)
                if wait_s > 0:
                    await asyncio.sleep(wait_s)
            elif res == "skip":
                skipped += 1
                consecutive_empty += 1
                past_end = (end_id is None) or (probe_after_end and msg_id > end_id)
                if past_end:
                    if (end_id is not None and consecutive_empty >= 40):
                        break
                    if end_id is None and copied > 0 and consecutive_empty >= 40:
                        break
                    if end_id is None and copied == 0 and consecutive_empty >= 250:
                        break
                await asyncio.sleep(0.06)
            else:
                failed += 1
                await _inc_bot_counter("autoforward_failed_count")
                await asyncio.sleep(0.35)
            msg_id += 1
    finally:
        _AF_BATCH_RUNNING = False
        _AF_BATCH_STOP = False
    total_sec = max(time.monotonic() - batch_started, 0.1)
    avg_rate_final = copied / (total_sec / 60.0)
    hdr = "OLD FILES FORWARD STOPPED" if stopped else "ALL OLD FILES FORWARDED"
    resume_note = (
        f"\n<i>Resume anytime:</i> <code>/forwardold {last_copied_id + 1}</code>"
        if (stopped and last_copied_id > 0)
        else ""
    )
    try:
        await status_msg.edit_text(
            f"<b>{'⏹' if stopped else '✅'} {fmt(hdr)}</b>\n{DIVIDER}\n"
            f"<code>{escape(src_title)}</code> ➜ <code>{escape(tgt_title)}</code>\n"
            f"Range: <code>{range_lbl}</code> · Last ID: <code>{last_id}</code>\n"
            f"Mode: <i>{mode_lbl}</i>\n"
            f"Speed: <code>{avg_rate_final:.1f}/min</code> · Time: <code>{int(total_sec)}s</code>\n"
            f"✅ Copied: <code>{copied}</code>\n"
            f"⏭ Skipped (deleted/service): <code>{skipped}</code>\n"
            f"❌ Failed: <code>{failed}</code>{resume_note}"
        )
    except Exception:
        pass


def _launch_batch_task(coro) -> None:
    global _AF_BATCH_TASK
    _AF_BATCH_TASK = asyncio.create_task(coro)


async def _start_forwardold_from_args(message: Message, raw_args: str) -> None:
    arg = (raw_args or "").strip()
    if arg.lower() in ("stop", "cancel"):
        await _stop_forwardold(message)
        return
    if _AF_BATCH_RUNNING:
        await message.answer(
            "<b>⚠️ Old-files batch forward is already running!</b>",
            reply_markup=_af_stop_keyboard(),
        )
        return
    src_raw = (await get_bot_setting("autoforward_source_id", "")).strip()
    tgt_raw = (await get_bot_setting("autoforward_target_id", "")).strip()
    if not src_raw or not tgt_raw or src_raw == tgt_raw:
        await message.answer(
            "<b>⚠️ Connect BOTH channels first!</b>\n"
            "• <code>/setsource -100...</code> (1st — old files channel)\n"
            "• <code>/settarget -100...</code> (2nd — target channel)"
        )
        return
    parts = arg.split()
    if not parts:
        last_saved = (await get_bot_setting("autoforward_last_id", "")).strip()
        last_hint = f"\n• Last copied ID: <code>{last_saved}</code> (resume: <code>/forwardold {int(last_saved) + 1}</code>)" if last_saved.isdigit() else ""
        await message.answer(
            f"<b>📦 {fmt('FORWARD ALL OLD FILES')}</b>\n{DIVIDER}\n"
            f"<b>Easiest way:</b> Simply <b>forward ANY file (best: the latest file)</b> from your 1st (Source) channel to this bot DM → tap <b>✅ Accept — Forward ALL</b>!\n\n"
            f"Or use commands:\n"
            f"• <code>/forwardold 1 500</code> — exact range 1 to 500\n"
            f"• <code>/forwardold &lt;link1&gt; &lt;link2&gt;</code> — paste 2 post links\n"
            f"• <code>/forwardall</code> — auto-scans from file #1 to latest\n"
            f"• <code>/forwardstop</code> — stop anytime{last_hint}\n\n"
            f"<i>Strictly ordered (oldest → newest) · Hide Sender Name ON (Copy Mode).</i>"
        )
        return
    start_id = _parse_msg_id_or_link(parts[0])
    if start_id is None:
        await message.answer("<b>⚠️ Invalid start ID or link.</b> Example: <code>/forwardold 1 500</code>")
        return
    end_id: int | None = None
    if len(parts) >= 2:
        end_id = _parse_msg_id_or_link(parts[1])
        if end_id is None:
            await message.answer("<b>⚠️ Invalid end ID or link.</b> Example: <code>/forwardold 1 500</code>")
            return
        if end_id < start_id:
            start_id, end_id = end_id, start_id
    src_title = (await get_bot_setting("autoforward_source_title", src_raw)).strip()
    tgt_title = (await get_bot_setting("autoforward_target_title", tgt_raw)).strip()
    hide_sender = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    mode_lbl = "Hide Sender ON (Copy Mode)" if hide_sender else "Forward Tag ON"
    range_lbl = f"{start_id} → {end_id}" if end_id is not None else f"{start_id} → Latest"
    status = await message.answer(
        f"<b>📦 {fmt('OLD FILES FORWARD STARTED')}</b>\n"
        f"<code>{escape(src_title)}</code> ➜ <code>{escape(tgt_title)}</code>\n"
        f"Range: <code>{range_lbl}</code> · Mode: <i>{mode_lbl}</i>",
        reply_markup=_af_stop_keyboard(),
    )
    _launch_batch_task(
        _run_ordered_batch_forward(
            message.bot, status, src_raw, tgt_raw, start_id, end_id, probe_after_end=False
        )
    )


_PENDING_AF_WIZARD: dict[int, dict] = {}


def _is_owner_af_target_reply(message: Message) -> bool:
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return False
    if not message.chat or message.chat.type != "private":
        return False
    if message.from_user.id not in _PENDING_AF_WIZARD:
        return False
    txt = (message.text or "").strip()
    if txt.startswith("/"):
        return False
    return bool(
        txt
        or getattr(message, "forward_origin", None) is not None
        or getattr(message, "forward_from_chat", None) is not None
    )


def _is_owner_private_post_link(message: Message) -> bool:
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return False
    if not message.chat or message.chat.type != "private":
        return False
    txt = (message.text or "").strip()
    if not txt or txt.startswith("/"):
        return False
    chat_ref, mid = _parse_channel_post_link(txt)
    return bool(chat_ref is not None and mid is not None)


def _is_owner_private_forwarded(message: Message) -> bool:
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return False
    if not message.chat or message.chat.type != "private":
        return False
    return bool(
        getattr(message, "forward_origin", None) is not None
        or getattr(message, "forward_from_chat", None) is not None
    )


async def _commit_and_start_wizard_forward(
    bot,
    reply_target,
    owner_id: int,
    src_raw: str,
    src_title: str,
    src_uname: str,
    tgt_raw: str,
    tgt_title: str,
    tgt_uname: str,
    last_mid: int,
    edit_existing: bool = False,
    start_id: int = 1,
    end_id: int | None = None,
) -> None:
    if _AF_BATCH_RUNNING:
        await reply_target.answer(
            "<b>⚠️ Old-files batch forward is already running!</b>",
            reply_markup=_af_stop_keyboard(),
        )
        return
    if src_raw == tgt_raw:
        await reply_target.answer("<b>⚠️ Target channel cannot be the same as Source channel! Send a different Target channel ID.</b>")
        return
    # Verify bot can access both channels before launching
    for label, ref in (("Source (1st)", int(src_raw)), ("Target (2nd)", int(tgt_raw))):
        try:
            chat = await bot.get_chat(ref)
            if label.startswith("Source") and not src_uname and getattr(chat, "username", None):
                src_uname = f"@{chat.username.lower()}"
            if label.startswith("Target") and not tgt_uname and getattr(chat, "username", None):
                tgt_uname = f"@{chat.username.lower()}"
        except Exception as exc:
            await reply_target.answer(
                f"<b>⚠️ Bot cannot access {label} channel!</b>\n"
                f"Make sure the bot is <b>Admin</b> (Post Messages ON in Target).\n<code>{escape(str(exc))}</code>"
            )
            return
    _PENDING_AF_WIZARD.pop(owner_id, None)
    await set_bot_setting("autoforward_source_id", src_raw)
    await set_bot_setting("autoforward_source_title", src_title)
    await set_bot_setting("autoforward_source_uname", src_uname)
    await set_bot_setting("autoforward_target_id", tgt_raw)
    await set_bot_setting("autoforward_target_title", tgt_title)
    await set_bot_setting("autoforward_target_uname", tgt_uname)
    await set_bot_setting("autoforward_enabled", "1")
    # Strictly block News/OTT updates on BOTH Auto Forward channels
    cur_updates = (await get_bot_setting("updates_channel_id", "")).strip().lower()
    blocked_now = {x.lower() for x in (src_raw, tgt_raw, src_uname, tgt_uname) if x}
    if cur_updates and cur_updates in blocked_now:
        await set_bot_setting("updates_channel_id", "")
        await set_bot_setting("autopost_enabled", "0")
    hide_sender = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    strip_caption = (await get_bot_setting("autoforward_strip_caption", "1")).strip() != "0"
    mode_lbl = (
        "File Name Only · Hide Sender ON"
        if (hide_sender and strip_caption)
        else ("Hide Sender ON (Copy Mode)" if hide_sender else "Forward Tag ON")
    )
    eff_end = end_id if end_id is not None else (None if start_id > 1 else last_mid)
    range_lbl = (
        f"{start_id} → Latest (ordered)"
        if eff_end is None
        else f"{start_id} → {eff_end}+ (ordered)"
    )
    start_txt = (
        f"<b>📦 {fmt('OLD FILES FORWARD STARTED')}</b>\n"
        f"<code>{escape(src_title)}</code> ➜ <code>{escape(tgt_title)}</code>\n"
        f"Range: <code>{range_lbl}</code> · Speed: <code>{_AF_RATE_PER_MINUTE} files/min</code>\n"
        f"Mode: <i>{mode_lbl}</i>\n"
        f"Auto Forward: <b>ON</b> (new posts also copy automatically)\n"
        f"<i>Copying EVERY file from #{start_id} to latest in exact order — no description, file names only.</i>"
    )
    if edit_existing:
        try:
            status_msg = await reply_target.edit_text(start_txt, reply_markup=_af_stop_keyboard())
        except Exception:
            status_msg = await reply_target.answer(start_txt, reply_markup=_af_stop_keyboard())
        if not hasattr(status_msg, "edit_text"):
            status_msg = reply_target
    else:
        status_msg = await reply_target.answer(start_txt, reply_markup=_af_stop_keyboard())
    _launch_batch_task(
        _run_ordered_batch_forward(
            bot,
            status_msg,
            src_raw,
            tgt_raw,
            start_id=start_id,
            end_id=eff_end,
            probe_after_end=True,
        )
    )


@router.message(_is_owner_af_target_reply)
async def on_owner_af_target_reply(message: Message) -> None:
    """Step 2 of the wizard: owner sends the Target Channel ID (@username, post link, or forwarded post)."""
    uid = message.from_user.id
    wiz = _PENDING_AF_WIZARD.get(uid)
    if not wiz:
        return
    raw_txt = (message.text or "").strip()
    if raw_txt.lower() in ("cancel", "stop", "exit", "no"):
        _PENDING_AF_WIZARD.pop(uid, None)
        await message.answer("<i>❌ Cancelled.</i>")
        return
    link_ref, link_mid = _parse_channel_post_link(raw_txt)
    # If owner forwards a post while waiting for Target:
    if getattr(message, "forward_origin", None) is not None or getattr(message, "forward_from_chat", None) is not None:
        fwd_cid, fwd_title, fwd_mid = _extract_forwarded_channel_post(message)
        if not fwd_cid:
            await message.answer("<b>⚠️ Could not read channel from that forwarded message.</b> Send the Target channel ID (e.g. <code>-100...</code>).")
            return
        if str(fwd_cid) == wiz["src_id"]:
            # Owner forwarded another post from the SAME Source channel -> update latest post ID and re-prompt
            wiz["last_mid"] = max(int(wiz.get("last_mid") or 1), int(fwd_mid or 1))
            await message.answer(
                f"<b>ℹ️ That's from the same Source channel</b> (<code>{escape(wiz['src_title'])}</code>).\n"
                f"Updated latest Post ID: <code>{wiz['last_mid']}</code>\n\n"
                f"Now send the <b>2nd TARGET channel ID</b> (e.g. <code>-100...</code>) or forward a post from the Target channel."
            )
            return
        tgt_raw, tgt_title, tgt_uname = str(fwd_cid), fwd_title, ""
    elif link_ref is not None and link_mid is not None:
        tgt_raw, tgt_title, tgt_uname, err = await _resolve_channel_ref(message, str(link_ref))
        if err:
            await message.answer(f"<b>⚠️ {err}</b>\nSend the <b>Target channel ID</b> (e.g. <code>-100...</code>) or tap Cancel.")
            return
        if tgt_raw == wiz["src_id"]:
            if wiz.get("from_link"):
                wiz["start_id"] = int(link_mid)
                wiz["last_mid"] = int(link_mid)
                await message.answer(
                    f"<b>ℹ️ Updated start post from link:</b> <code>#{link_mid}</code> in <code>{escape(wiz['src_title'])}</code>\n\n"
                    f"Now send the <b>2nd TARGET channel ID</b> (e.g. <code>-100...</code>) or forward a post from Target."
                )
            else:
                wiz["last_mid"] = max(int(wiz.get("last_mid") or 1), int(link_mid))
                await message.answer(
                    f"<b>ℹ️ That's from the same Source channel</b> (<code>{escape(wiz['src_title'])}</code>).\n"
                    f"Updated latest Post ID: <code>{wiz['last_mid']}</code>\n\n"
                    f"Now send the <b>2nd TARGET channel ID</b> (e.g. <code>-100...</code>) or forward a post from Target."
                )
            return
    else:
        tgt_raw, tgt_title, tgt_uname, err = await _resolve_channel_ref(message, raw_txt)
        if err:
            await message.answer(f"<b>⚠️ {err}</b>\nSend the <b>Target channel ID</b> (e.g. <code>-100...</code>) or tap Cancel.")
            return
    eff_start = int(wiz.get("start_id") or 1)
    eff_end = None if wiz.get("from_link") else int(wiz["last_mid"])
    logger.info("AF wizard starting: src=%s -> tgt=%s start_id=%s end_id=%s", wiz["src_id"], tgt_raw, eff_start, eff_end)
    await _commit_and_start_wizard_forward(
        message.bot,
        message,
        uid,
        wiz["src_id"],
        wiz["src_title"],
        wiz.get("src_uname", ""),
        tgt_raw,
        tgt_title,
        tgt_uname,
        int(wiz["last_mid"]),
        edit_existing=False,
        start_id=eff_start,
        end_id=eff_end,
    )


@router.message(_is_owner_private_post_link)
async def on_owner_channel_post_link(message: Message) -> None:
    """Owner pastes a Telegram channel post link (t.me/c/.../id or t.me/user/id) in bot DM:
    Copies ALL files from that linked post onwards to Latest in exact order with Hide Sender ON."""
    chat_ref, link_mid = _parse_channel_post_link(message.text or "")
    if chat_ref is None or link_mid is None:
        return
    src_raw, src_title, src_uname, err = await _resolve_channel_ref(message, str(chat_ref))
    if err:
        await message.answer(
            f"<b>⚠️ Bot cannot access that channel!</b>\n"
            f"Make sure the bot is <b>Admin</b> in that channel.\n<code>{escape(err)}</code>"
        )
        return
    uid = message.from_user.id
    _PENDING_AF_WIZARD[uid] = {
        "src_id": src_raw,
        "src_title": src_title,
        "src_uname": src_uname,
        "start_id": int(link_mid),
        "last_mid": int(link_mid),
        "from_link": True,
    }
    logger.info("AF link wizard Step 1: owner=%s src=%s (%s) start_id=%s", uid, src_raw, src_title, link_mid)
    saved_tgt_id = (await get_bot_setting("autoforward_target_id", "")).strip()
    saved_tgt_title = (await get_bot_setting("autoforward_target_title", saved_tgt_id)).strip()
    hide_sender = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    mode_lbl = "Hide Sender ON (Copy Mode)" if hide_sender else "Forward Tag ON"
    has_saved_tgt = bool(saved_tgt_id and saved_tgt_id != src_raw)
    rows: list[list[InlineKeyboardButton]] = []
    if has_saved_tgt:
        rows.append([
            InlineKeyboardButton(
                text=f"✅  Forward #{link_mid} → Latest ({saved_tgt_title[:18]})",
                callback_data=f"afold:use_saved_from:{link_mid}",
            )
        ])
        rows.append([
            InlineKeyboardButton(
                text=f"⏪  Forward ALL #1 → Latest ({saved_tgt_title[:16]})",
                callback_data=f"afold:use_saved_all:{link_mid}",
            )
        ])
    rows.append([InlineKeyboardButton(text="❌  Cancel", callback_data="afold:cancel")])
    saved_hint = (
        f"\n• Tap <b>✅ Forward #{link_mid} → Latest</b> above (auto-enables Auto Forward), <b>OR</b>"
        if has_saved_tgt
        else ""
    )
    await message.answer(
        f"<b>🔗 {fmt('POST LINK DETECTED — AUTO FORWARD?')}</b>\n{DIVIDER}\n"
        f"<b>1️⃣  Source Channel:</b> <b>{escape(src_title)}</b> (<code>{src_raw}</code>)\n"
        f"<b>◈</b>  Start From Post: <code>#{link_mid}</code> → <b>Latest</b> (exact order)\n"
        f"<b>◈</b>  Mode: <i>{mode_lbl}</i>\n"
        f"<b>◈</b>  News Block: <b>ON</b> (no news in either channel)\n\n"
        f"<b>Next step:</b>{saved_hint}\n"
        f"• <b>Send the Target Channel ID</b> (<code>-100...</code>, <code>@channel</code>, post link, or forward a post from Target).",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(_is_owner_private_forwarded)
async def on_owner_forwarded_channel_file(message: Message) -> None:
    """Step 1 of the wizard: owner forwards ANY file from their Source channel to the bot DM.
    Bot asks if they want to forward ALL files from this channel and prompts for the Target channel ID."""
    fwd_cid, fwd_title, fwd_mid = _extract_forwarded_channel_post(message)
    if not fwd_cid or not fwd_mid:
        return
    uid = message.from_user.id
    _PENDING_AF_WIZARD[uid] = {
        "src_id": str(fwd_cid),
        "src_title": fwd_title,
        "src_uname": "",
        "start_id": 1,
        "last_mid": int(fwd_mid),
        "from_link": False,
    }
    logger.info("AF wizard Step 1: owner=%s forwarded from src=%s (%s) post_id=%s", uid, fwd_cid, fwd_title, fwd_mid)
    saved_tgt_id = (await get_bot_setting("autoforward_target_id", "")).strip()
    saved_tgt_title = (await get_bot_setting("autoforward_target_title", saved_tgt_id)).strip()
    hide_sender = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    mode_lbl = "Hide Sender ON (Copy Mode)" if hide_sender else "Forward Tag ON"
    rows: list[list[InlineKeyboardButton]] = []
    if saved_tgt_id and saved_tgt_id != str(fwd_cid):
        rows.append([
            InlineKeyboardButton(
                text=f"✅  Yes, Forward ALL → {saved_tgt_title[:24]}",
                callback_data=f"afold:use_saved:{fwd_mid}",
            )
        ])
    rows.append([InlineKeyboardButton(text="❌  Cancel", callback_data="afold:cancel")])
    saved_hint = (
        f"\n• Tap <b>✅ Yes, Forward ALL → {escape(saved_tgt_title)}</b> above, <b>OR</b>"
        if (saved_tgt_id and saved_tgt_id != str(fwd_cid))
        else ""
    )
    await message.answer(
        f"<b>📦 {fmt('FORWARD ALL FILES FROM THIS CHANNEL?')}</b>\n{DIVIDER}\n"
        f"<b>1️⃣  Source Channel:</b> <b>{escape(fwd_title)}</b> (<code>{fwd_cid}</code>)\n"
        f"<b>◈</b>  Detected Post ID: <code>{fwd_mid}</code>\n"
        f"<b>◈</b>  Order: <b>First file (1) → Last file ({fwd_mid}+) in exact order</b>\n"
        f"<b>◈</b>  Mode: <i>{mode_lbl}</i>\n\n"
        f"<b>Next step:</b>{saved_hint}\n"
        f"• <b>Send the Target Channel ID</b> (e.g. <code>-1001234567890</code>, <code>@channel</code>, or post link) where ALL files should be forwarded — <i>or forward any post from the Target channel!</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("afold:"))
async def cb_afold_action(call: CallbackQuery) -> None:
    if not OWNER_ID or not call.from_user or call.from_user.id != OWNER_ID:
        await call.answer("Owner only.", show_alert=True)
        return
    data = call.data or ""
    if data == "afold:cancel":
        _PENDING_AF_WIZARD.pop(call.from_user.id, None)
        await call.answer("Cancelled.")
        try:
            await call.message.edit_text("<i>❌ Old files forward cancelled.</i>")
        except Exception:
            pass
        return
    if data == "afold:stop":
        await _stop_forwardold(call)
        return
    if _AF_BATCH_RUNNING:
        await call.answer("Already running! Tap Stop first.", show_alert=True)
        return
    parts = data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        await call.answer("Invalid action.", show_alert=True)
        return
    mode, mid = parts[1], int(parts[2])
    if mode in ("use_saved", "use_saved_from", "use_saved_all"):
        wiz = _PENDING_AF_WIZARD.get(call.from_user.id)
        if not wiz:
            await call.answer("Wizard expired — send the link or forward the file again.", show_alert=True)
            return
        tgt_raw = (await get_bot_setting("autoforward_target_id", "")).strip()
        tgt_title = (await get_bot_setting("autoforward_target_title", tgt_raw)).strip()
        tgt_uname = (await get_bot_setting("autoforward_target_uname", "")).strip()
        if not tgt_raw:
            await call.answer("No saved Target channel — send the Target ID in chat.", show_alert=True)
            return
        if mode == "use_saved_from":
            eff_start, eff_end = int(wiz.get("start_id") or mid), None
        elif mode == "use_saved_all":
            eff_start, eff_end = 1, None
        else:
            eff_start, eff_end = 1, int(wiz.get("last_mid") or mid)
        await call.answer("Accepted! Starting ordered copy...")
        await _commit_and_start_wizard_forward(
            call.bot,
            call.message,
            call.from_user.id,
            wiz["src_id"],
            wiz["src_title"],
            wiz.get("src_uname", ""),
            tgt_raw,
            tgt_title,
            tgt_uname,
            int(wiz.get("last_mid") or mid),
            edit_existing=True,
            start_id=eff_start,
            end_id=eff_end,
        )
        return
    src_raw = (await get_bot_setting("autoforward_source_id", "")).strip()
    tgt_raw = (await get_bot_setting("autoforward_target_id", "")).strip()
    if not src_raw or not tgt_raw or src_raw == tgt_raw:
        await call.answer("Connect BOTH Source (1st) and Target (2nd) channels first!", show_alert=True)
        return
    src_title = (await get_bot_setting("autoforward_source_title", src_raw)).strip()
    tgt_title = (await get_bot_setting("autoforward_target_title", tgt_raw)).strip()
    hide_sender = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    mode_lbl = "Hide Sender ON (Copy Mode)" if hide_sender else "Forward Tag ON"
    start_id = 1 if mode == "all" else mid
    end_id = mid if mode == "all" else None
    range_lbl = f"1 → {mid}+ (ordered)" if mode == "all" else f"{mid} → Latest (ordered)"
    await call.answer("Accepted! Starting ordered copy...")
    try:
        status_msg = await call.message.edit_text(
            f"<b>📦 {fmt('OLD FILES FORWARD STARTED')}</b>\n"
            f"<code>{escape(src_title)}</code> ➜ <code>{escape(tgt_title)}</code>\n"
            f"Range: <code>{range_lbl}</code> · Mode: <i>{mode_lbl}</i>",
            reply_markup=_af_stop_keyboard(),
        )
    except Exception:
        status_msg = await call.message.answer(
            f"<b>📦 {fmt('OLD FILES FORWARD STARTED')}</b>\n"
            f"<code>{escape(src_title)}</code> ➜ <code>{escape(tgt_title)}</code>\n"
            f"Range: <code>{range_lbl}</code> · Mode: <i>{mode_lbl}</i>",
            reply_markup=_af_stop_keyboard(),
        )
    _launch_batch_task(
        _run_ordered_batch_forward(
            call.bot,
            status_msg,
            src_raw,
            tgt_raw,
            start_id=start_id,
            end_id=end_id,
            probe_after_end=True,
        )
    )


@router.message(Command("forwardold", "forwardall", "copyold", ignore_case=True))
async def cmd_forward_old(message: Message, command: CommandObject) -> None:
    """Owner-only: copy/forward existing OLD files from Source (1st) to Target (2nd) channel."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    args = (command.args or "").strip()
    if (message.text or "").lower().startswith("/forwardall") and not args:
        args = "1"
    await _start_forwardold_from_args(message, args)


@router.message(Command("forwardstop", ignore_case=True))
async def cmd_forward_stop(message: Message) -> None:
    """Owner-only: stop an active /forwardold batch copy."""
    if not OWNER_ID or not message.from_user or message.from_user.id != OWNER_ID:
        return
    await _stop_forwardold(message)


@router.channel_post()
async def on_channel_post_autoforward(message: Message) -> None:
    """Automatically copy/forward every new post/file from Source Channel (1st) -> Target Channel (2nd).
    With Hide Sender Name ON (default), uses copy_message so the 'Forwarded from' header is completely hidden."""
    if not message.chat or not message.bot:
        return
    try:
        af_on = (await get_bot_setting("autoforward_enabled", "0")).strip() == "1"
    except Exception:
        return
    if not af_on:
        return
    src_id = (await get_bot_setting("autoforward_source_id", "")).strip()
    tgt_id = (await get_bot_setting("autoforward_target_id", "")).strip()
    if not src_id or not tgt_id or src_id == tgt_id:
        return
    if str(message.chat.id) != src_id:
        return
    hide_sender = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    strip_caption = (await get_bot_setting("autoforward_strip_caption", "1")).strip() != "0"
    use_strip = strip_caption
    ok = False
    for attempt in range(1, 4):
        try:
            if hide_sender:
                if use_strip:
                    await message.bot.copy_message(
                        chat_id=int(tgt_id),
                        from_chat_id=message.chat.id,
                        message_id=message.message_id,
                        caption="",
                    )
                else:
                    await message.bot.copy_message(
                        chat_id=int(tgt_id),
                        from_chat_id=message.chat.id,
                        message_id=message.message_id,
                    )
            else:
                await message.bot.forward_message(
                    chat_id=int(tgt_id),
                    from_chat_id=message.chat.id,
                    message_id=message.message_id,
                )
            ok = True
            logger.info(
                "Auto-forward OK: src=%s -> tgt=%s msg=%s hide_sender=%s strip_caption=%s",
                src_id, tgt_id, message.message_id, hide_sender, use_strip,
            )
            break
        except TelegramRetryAfter as exc:
            await asyncio.sleep(float(getattr(exc, "retry_after", 1)) + 0.5)
        except TelegramBadRequest as exc:
            err = str(exc).lower()
            if use_strip and hide_sender and any(k in err for k in ("caption", "parse", "entity")):
                use_strip = False
                continue
            logger.warning("Auto-forward bad request src=%s tgt=%s msg=%s: %s", src_id, tgt_id, message.message_id, exc)
            break
        except TelegramForbiddenError as exc:
            logger.warning("Auto-forward blocked src=%s tgt=%s msg=%s: %s", src_id, tgt_id, message.message_id, exc)
            break
        except Exception as exc:
            if attempt < 3:
                await asyncio.sleep(0.8)
            else:
                logger.warning("Auto-forward error src=%s tgt=%s msg=%s: %s", src_id, tgt_id, message.message_id, exc)
    await _inc_bot_counter("autoforward_count" if ok else "autoforward_failed_count")


# Track ordinary group messages for Auto Clean & 2s Member Delete fallback (MUST stay at the very bottom of the router)
@router.message(F.chat.type.in_({"group", "supergroup"}))
async def track_group_message(message: Message) -> None:
    group = await ensure_group(message.chat.id, message.chat.title or "Group")
    if group.get("instant_delete_enabled") and message.bot is not None:
        from utils.scheduler import is_protected_admin_command, schedule_instant_delete
        if not is_protected_admin_command(message):
            delete_all = bool(group.get("instant_delete_all"))
            is_anon_admin = bool(message.sender_chat and message.sender_chat.id == message.chat.id)
            is_adm = (not delete_all) and (
                is_anon_admin
                or (
                    message.from_user is not None
                    and await _is_admin(message.bot, message.chat.id, message.from_user.id)
                )
            )
            if not is_adm:
                schedule_instant_delete(
                    message.bot,
                    message.chat.id,
                    message.message_id,
                    int(group.get("instant_delete_seconds") or 2),
                )
                return
    if message.text and message.text.startswith("/"):
        return
    if group.get("clean_enabled"):
        await track_message(message.chat.id, message.message_id, int(group.get("clean_interval") or 60))
