from html import escape
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import BRAND_NAME, BRAND_SUBTITLE, FONT_STYLE

SMALL_CAPS_MAP = {
    "a": "ᴀ", "b": "ʙ", "c": "ᴄ", "d": "ᴅ", "e": "ᴇ", "f": "ꜰ", "g": "ɢ",
    "h": "ʜ", "i": "ɪ", "j": "ᴊ", "k": "ᴋ", "l": "ʟ", "m": "ᴍ", "n": "ɴ",
    "o": "ᴏ", "p": "ᴘ", "q": "ǫ", "r": "ʀ", "s": "ꜱ", "t": "ᴛ", "u": "ᴜ",
    "v": "ᴠ", "w": "ᴡ", "x": "x", "y": "ʏ", "z": "ᴢ",
}


def _map_range(text: str, upper_start: int, lower_start: int, digit_start: int | None = None) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if 65 <= code <= 90:
            out.append(chr(upper_start + (code - 65)))
        elif 97 <= code <= 122:
            out.append(chr(lower_start + (code - 97)))
        elif digit_start is not None and 48 <= code <= 57:
            out.append(chr(digit_start + (code - 48)))
        else:
            out.append(ch)
    return "".join(out)


def fmt(text: str, style: str | None = None) -> str:
    active = (style or FONT_STYLE).lower()
    if active == "small_caps":
        return "".join(SMALL_CAPS_MAP.get(ch.lower(), ch) for ch in text)
    if active == "serif_bold":
        return _map_range(text, 0x1D400, 0x1D41A, 0x1D7CE)
    if active == "sans_bold":
        return _map_range(text, 0x1D5D4, 0x1D5EE, 0x1D7EC)
    return text


DIVIDER = "━━━━━━━━━━━━━━━━━━"


def welcome_caption() -> str:
    brand_upper = BRAND_NAME.upper()
    return (
        f"<b>🎬 {fmt(f'WELCOME TO {brand_upper}')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt(f'Welcome to {BRAND_NAME}.')}\n"
        f"<i>{escape(BRAND_SUBTITLE)}</i></blockquote>\n\n"
        f"<b>◈</b>  {fmt('Movie Management')}\n"
        f"<b>◈</b>  {fmt('IMDb Movie Information')}\n"
        f"<b>◈</b>  {fmt('Auto Clean Scheduler')}\n"
        f"<b>◈</b>  {fmt('Auto Announcements')}\n\n"
        f"{DIVIDER}\n"
        f"<i>{fmt('Select an option below to continue.')}</i>"
    )


def help_text() -> str:
    brand_upper = BRAND_NAME.upper()
    return (
        f"<b>📖 {fmt(f'{brand_upper} COMMAND GUIDE')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote><b>{fmt('Movie, IMDb & Letterboxd')}</b>\n"
        f"/letterboxd <code>movie</code> — {fmt('Exact film card + 4★ + Watch Later')}\n"
        f"/lb <code>@username</code> — {fmt('Public Letterboxd diary (RSS)')}\n"
        f"/imdb <code>movie</code> — {fmt('IMDb details + 4★ + Watch Later')}\n"
        f"/watchlist — {fmt('Animated DP card + starred movies')}\n"
        f"/nextwatch — {fmt('Animated DP card + Watch Later queue')}\n"
        f"<i>{fmt('Tap 1–4 stars for Watchlist or 🕒 Watch Later for Next Watch.')}</i></blockquote>\n\n"
        f"<blockquote><b>{fmt('Group Automation')}</b>\n"
        f"/settings — {fmt('Open interactive control panel')}\n"
        f"/autoclean <code>on | off | 60</code> — {fmt('Delete old chat noise')}\n"
        f"/setannouncement <code>text</code> — {fmt('Save recurring notice')}\n"
        f"/announce — {fmt('Broadcast right now')}\n"
        f"/clearannounce — {fmt('Disable scheduled notice')}</blockquote>\n\n"
        f"<blockquote><b>{fmt('Owner Tools')}</b>\n"
        f"/stats — {fmt('Active groups & queue count')}\n"
        f"/fileid — {fmt('Reply to a GIF to grab its Telegram ID')}</blockquote>"
    )


def select_group_text(has_groups: bool = True) -> str:
    if not has_groups:
        return (
            f"<b>◈ {fmt('SELECT YOUR GROUP')}</b>\n"
            f"{DIVIDER}\n"
            f"<blockquote>{fmt('No connected groups found yet.')}\n\n"
            f"<i>{fmt('Add me to your group as Admin first, then tap Refresh below.')}</i></blockquote>"
        )
    return (
        f"<b>◈ {fmt('SELECT YOUR GROUP')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt('Choose a group below to set announcements, schedule auto clean, and manage settings directly from this DM.')}</blockquote>\n\n"
        f"<i>{fmt(f'{BRAND_NAME} shows only groups where you are an admin.')}</i>"
    )


def announce_prompt_text(group_title: str) -> str:
    return (
        f"<b>📢 {fmt('SET ANNOUNCEMENT')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt('Selected Group')}: <b>{escape(group_title)}</b>\n\n"
        f"{fmt('Send your announcement message right here in this bot DM.')}</blockquote>\n\n"
        f"<i>{fmt('It will be saved and scheduled automatically for this group.')}</i>\n"
        f"<i>{fmt('Send /cancel or tap Cancel below to abort.')}</i>"
    )


def settings_text(group_title: str, settings: dict) -> str:
    clean_state = "Enabled" if settings.get("clean_enabled") else "Disabled"
    ann_state = "Enabled" if settings.get("announce_enabled") else "Disabled"
    saved_preview = (settings.get("announce_text") or "").strip()
    saved_label = (saved_preview[:48] + "…") if len(saved_preview) > 48 else (saved_preview or "Default Surprise Banner")
    return (
        f"<b>⚙ {fmt(f'{BRAND_NAME.upper()} GROUP CONTROL')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt('Selected Group')}: <b>{escape(group_title)}</b>\n"
        f"{fmt('All changes apply directly to this group.')}</blockquote>\n\n"
        f"<b>◈</b>  {fmt('Auto Clean')}: <b>{fmt(clean_state)}</b> · <code>{settings['clean_interval']} min</code>\n"
        f"<b>◈</b>  {fmt('Auto Announcement')}: <b>{fmt(ann_state)}</b> · <code>{settings['announce_interval']} min</code>\n"
        f"<b>◈</b>  {fmt('Broadcast Mode')}: <b>{fmt('Auto-Replace Old On New')}</b>\n"
        f"<b>◈</b>  {fmt('Saved Notice')}: <i>{escape(saved_label)}</i>\n\n"
        f"<i>{fmt('Tap Set Announcement to type your message in DM.')}</i>"
    )


DEFAULT_SURPRISE_ANNOUNCEMENT = (
    "We do not display advertisements here. This space is dedicated to sharing updates and useful information with you.\n\n"
    "Tap the Surprise button below to open your animated member card in bot DM."
)


def announcement_text(body: str) -> str:
    content = (body or "").strip() or DEFAULT_SURPRISE_ANNOUNCEMENT
    return (
        f"<b>📢 {fmt(f'{BRAND_NAME.upper()} BROADCAST')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{escape(content)}</blockquote>\n\n"
        f"<i>{fmt('Managed automatically by')} {escape(BRAND_NAME)}</i>"
    )


def announcement_keyboard(bot_username: str) -> InlineKeyboardMarkup:
    clean = (bot_username or "").strip().lstrip("@").strip()
    if not clean or clean.lower() == "yourbotusername":
        url = "https://t.me/"
    else:
        url = f"https://t.me/{clean}?start=surprise"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🎁  {fmt('Surprise')}",
                    url=url,
                )
            ]
        ]
    )


def surprise_caption(full_name: str, user_id: int, username: str | None = None) -> str:
    handle = f"@{username}" if username else "—"
    return (
        f"<b>◈ {fmt(f'{BRAND_NAME.upper()} MEMBER CARD')}</b>\n"
        f"{DIVIDER}\n"
        f"<b>◈</b>  {fmt('Name')}: <b>{escape(full_name)}</b>\n"
        f"<b>◈</b>  {fmt('User ID')}: <code>{user_id}</code>\n"
        f"<b>◈</b>  {fmt('Username')}: {escape(handle)}\n"
        f"<blockquote>We do not display advertisements here. This space is dedicated to sharing updates and useful information with you.\n\n"
        f"- ✨ Your support means everything to us.\n"
        f"- ❤️ Thank you for being a part of our journey.\n"
        f"- 🤝 We value your trust and support.\n"
        f"- 🔔 Stay connected for future updates.\n"
        f"- 💜 A community built on trust, not advertisements.\n"
        f"- ❤️ Dear Friends,\n\n"
        f"  Thank you for being part of our community! ❤️\n\n"
        f"  — Team @multivoxbot</blockquote>\n"
        f"<i>{fmt('Tap Start below to explore')} {escape(BRAND_NAME)}.</i>"
    )


def surprise_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"✦  {fmt('Start')}",
                    callback_data="menu:home",
                )
            ]
        ]
    )


def thanks_farewell_caption() -> str:
    return f"<i>“{fmt('We hope to see you again. Thank you so much for your support!')}” ❤️</i>"


def start_keyboard(bot_username: str) -> InlineKeyboardMarkup:
    add_url = f"https://t.me/{bot_username}?startgroup=true" if bot_username else "https://t.me/"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"＋  {fmt('Add Me To Group')}",
                    url=add_url,
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"◈  {fmt('Help')}",
                    callback_data="menu:help",
                ),
                InlineKeyboardButton(
                    text=f"⚙  {fmt('Settings')}",
                    callback_data="dm:groups",
                ),
            ],
        ]
    )


def back_keyboard(show_settings: bool = True) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(text=f"←  {fmt('Back')}", callback_data="menu:home")]
    if show_settings:
        row.append(InlineKeyboardButton(text=f"⚙  {fmt('Settings')}", callback_data="dm:groups"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def select_group_keyboard(groups: list[dict], purpose: str = "panel", bot_username: str = "") -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for g in groups:
        title = (g.get("title") or f"Group {g['chat_id']}")[:34]
        cb = f"ann:set:{g['chat_id']}" if purpose == "announce" else f"grp:open:{g['chat_id']}"
        rows.append([InlineKeyboardButton(text=f"🎬  {title}", callback_data=cb)])

    if not groups and bot_username:
        rows.append([
            InlineKeyboardButton(
                text=f"＋  {fmt('Add Me To Group')}",
                url=f"https://t.me/{bot_username}?startgroup=true",
            )
        ])

    rows.append([
        InlineKeyboardButton(text=f"↻  {fmt('Refresh')}", callback_data=f"dm:groups:{purpose}"),
        InlineKeyboardButton(text=f"←  {fmt('Back')}", callback_data="menu:home"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cancel_announce_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"✕  {fmt('Cancel')}",
                    callback_data=f"ann:cancel:{chat_id}",
                )
            ]
        ]
    )


def settings_keyboard(settings: dict) -> InlineKeyboardMarkup:
    cid = settings["chat_id"]
    clean_lbl = "ON" if settings.get("clean_enabled") else "OFF"
    ann_lbl = "ON" if settings.get("announce_enabled") else "OFF"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"📢  {fmt('Set Announcement')}",
                    callback_data=f"ann:set:{cid}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"{fmt('Announce')}: {ann_lbl}",
                    callback_data=f"cfg:toggle_announce:{cid}",
                ),
                InlineKeyboardButton(
                    text=f"{fmt('Every')} {settings['announce_interval']}m",
                    callback_data=f"cfg:cycle_announce:{cid}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"{fmt('Auto Clean')}: {clean_lbl}",
                    callback_data=f"cfg:toggle_clean:{cid}",
                ),
                InlineKeyboardButton(
                    text=f"{fmt('Every')} {settings['clean_interval']}m",
                    callback_data=f"cfg:cycle_clean:{cid}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"↗  {fmt('Send Now')}",
                    callback_data=f"ann:send:{cid}",
                ),
                InlineKeyboardButton(
                    text=f"🗑  {fmt('Clear Notice')}",
                    callback_data=f"ann:clear:{cid}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"⇄  {fmt('Switch Group')}",
                    callback_data="dm:groups:panel",
                ),
            ],
        ]
    )
