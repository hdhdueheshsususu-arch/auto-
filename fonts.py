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
        f"<blockquote><b>{fmt('Movie & IMDb')}</b>\n"
        f"/imdb <code>title</code> — {fmt('Instant film details & poster')}\n"
        f"<i>{fmt('Works with or without an OMDb API key.')}</i></blockquote>\n\n"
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


def settings_text(group_title: str, settings: dict) -> str:
    clean_state = "Enabled" if settings.get("clean_enabled") else "Disabled"
    ann_state = "Enabled" if settings.get("announce_enabled") else "Disabled"
    del_old = "Enabled" if settings.get("delete_prev_announce") else "Disabled"
    imdb_mode = "OMDb + IMDb" if settings.get("omdb_active") else "Auto (Keyless)"
    return (
        f"<b>⚙ {fmt(f'{BRAND_NAME.upper()} GROUP SETTINGS')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt('Group')}: <b>{escape(group_title)}</b>\n"
        f"{fmt('Configure cleanup cadence, notices, and IMDb replies.')}</blockquote>\n\n"
        f"<b>◈</b>  {fmt('Auto Clean')}: <b>{fmt(clean_state)}</b> · <code>{settings['clean_interval']} min</code>\n"
        f"<b>◈</b>  {fmt('Auto Announcement')}: <b>{fmt(ann_state)}</b> · <code>{settings['announce_interval']} min</code>\n"
        f"<b>◈</b>  {fmt('Replace Previous Notice')}: <b>{fmt(del_old)}</b>\n"
        f"<b>◈</b>  {fmt('IMDb Lookup Mode')}: <b>{fmt(imdb_mode)}</b>\n\n"
        f"<i>{fmt('Tap any control below to adjust.')}</i>"
    )


def announcement_text(body: str) -> str:
    return (
        f"<b>📢 {fmt(f'{BRAND_NAME.upper()} BROADCAST')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{escape(body)}</blockquote>\n\n"
        f"<i>{fmt('Managed automatically by')} {escape(BRAND_NAME)}</i>"
    )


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
                    callback_data="menu:settings",
                ),
            ],
        ]
    )


def back_keyboard(show_settings: bool = True) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(text=f"←  {fmt('Back')}", callback_data="menu:home")]
    if show_settings:
        row.append(InlineKeyboardButton(text=f"⚙  {fmt('Settings')}", callback_data="menu:settings"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def settings_keyboard(settings: dict) -> InlineKeyboardMarkup:
    clean_lbl = "ON" if settings.get("clean_enabled") else "OFF"
    ann_lbl = "ON" if settings.get("announce_enabled") else "OFF"
    del_lbl = "ON" if settings.get("delete_prev_announce") else "OFF"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"{fmt('Auto Clean')}: {clean_lbl}",
                    callback_data="cfg:toggle_clean",
                ),
                InlineKeyboardButton(
                    text=f"{fmt('Every')} {settings['clean_interval']}m",
                    callback_data="cfg:cycle_clean",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"{fmt('Announce')}: {ann_lbl}",
                    callback_data="cfg:toggle_announce",
                ),
                InlineKeyboardButton(
                    text=f"{fmt('Every')} {settings['announce_interval']}m",
                    callback_data="cfg:cycle_announce",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"{fmt('Replace Old')}: {del_lbl}",
                    callback_data="cfg:toggle_del_prev",
                ),
                InlineKeyboardButton(
                    text=f"←  {fmt('Back')}",
                    callback_data="menu:home",
                ),
            ],
        ]
    )
