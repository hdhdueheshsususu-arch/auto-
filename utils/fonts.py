from html import escape
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import BOT_USERNAME, BRAND_NAME, BRAND_SUBTITLE, FONT_STYLE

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


def welcome_caption(
    first_name: str = "",
    watched: int = 0,
    queued: int = 0,
    rank: str = "New Member",
) -> str:
    brand_upper = BRAND_NAME.upper()
    clean_first = (first_name or "").strip()[:22]
    greeting = f"WELCOME, {clean_first.upper()}" if clean_first else f"WELCOME TO {brand_upper}"
    stats_line = (
        f"<b>◈</b>  {fmt('Watched')}: <b>{watched}</b>   ·   "
        f"{fmt('Next Watch')}: <b>{queued}</b>   ·   "
        f"{fmt('Rank')}: <b>{fmt(rank)}</b>"
    )
    return (
        f"<b>🎬 {fmt(greeting)}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt(f'{BRAND_NAME} — Your Private Cinema Lounge.')}\n"
        f"<i>{escape(BRAND_SUBTITLE)}</i></blockquote>\n\n"
        f"{stats_line}\n\n"
        f"<b>✦</b>  {fmt('Search any film & rate 1–4★ to earn ranks')}\n"
        f"<b>✦</b>  {fmt('Build your animated Watchlist & Next Watch cards')}\n"
        f"<b>✦</b>  {fmt('Spin Tonight’s Pick or pick a film by Mood')}\n"
        f"<b>✦</b>  {fmt('Compete on the Top Cinephiles leaderboard')}\n\n"
        f"{DIVIDER}\n"
        f"<i>{fmt('Tap any feature below to begin your movie night.')}</i>"
    )


def help_text() -> str:
    brand_upper = BRAND_NAME.upper()
    return (
        f"<b>📖 {fmt(f'{brand_upper} COMMAND GUIDE')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote><b>{fmt('Cinema Discovery & Profile')}</b>\n"
        f"/profile — {fmt('Animated DP Cinema Passport & rank')}\n"
        f"/ottreleases — {fmt('Verified 2027 OTT releases & platforms')}\n"
        f"/pick — {fmt('Tonight’s surprise movie roulette')}\n"
        f"/mood — {fmt('Discover films by mood')}\n"
        f"/top — {fmt('Top Cinephiles leaderboard')}</blockquote>\n\n"
        f"<blockquote><b>{fmt('Movie, IMDb & Letterboxd')}</b>\n"
        f"/letterboxd <code>movie</code> — {fmt('Exact film card + 4★ + Watch Later')}\n"
        f"/lb <code>@username</code> — {fmt('Public Letterboxd diary (RSS)')}\n"
        f"/imdb <code>movie</code> — {fmt('IMDb details + 4★ + Watch Later')}\n"
        f"/watchlist — {fmt('Animated DP card + starred movies')}\n"
        f"/nextwatch — {fmt('Animated DP card + Watch Later queue')}</blockquote>\n\n"
        f"<blockquote><b>{fmt('DM & Group Controls')}</b>\n"
        f"/clean — {fmt('Clean bot DM chat (broadcasts stay safe)')}\n"
        f"/settings — {fmt('Open interactive group panel')}\n"
        f"/instantdel <code>on | off | 2</code> — {fmt('Group-only 2s auto delete')}\n"
        f"/autoclean <code>on | off | 60</code> — {fmt('Delete old group noise')}\n"
        f"/setannouncement <code>text</code> — {fmt('Save recurring notice')}\n"
        f"/announce — {fmt('Broadcast right now')}\n"
        f"/clearannounce — {fmt('Disable scheduled notice')}</blockquote>"
    )


def favourites_text() -> str:
    return (
        f"<b>⭐ {fmt('UR FAVOURITE · ALL FEATURES')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt('Everything inside')} <b>{escape(BRAND_NAME)}</b> {fmt('in one place — search movies, rate 1–4★, track Next Watch, spin Tonight’s Pick & more.')}</blockquote>\n\n"
        f"<i>{fmt('Choose an option below to explore.')}</i>"
    )


def about_text() -> str:
    handle = f"@{(BOT_USERNAME or 'multivoxbot').lstrip('@')}"
    return (
        f"<b>ⓘ {fmt(f'ABOUT {BRAND_NAME.upper()}')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote><b>{escape(BRAND_NAME)}</b> ({handle}) — {escape(BRAND_SUBTITLE)}\n\n"
        f"<b>◈</b>  {fmt('Keyless IMDb & Letterboxd film cards')}\n"
        f"<b>◈</b>  {fmt('4★ Watchlist & Next Watch animated DP cards')}\n"
        f"<b>◈</b>  {fmt('Animated Cinema Passport, Ranks & Top Critics')}\n"
        f"<b>◈</b>  {fmt('Group 2s Auto Delete & Auto-Replace Broadcasts')}\n"
        f"<b>◈</b>  {fmt('DM /clean command (broadcasts always safe)')}</blockquote>\n\n"
        f"<i>{fmt('Built for cinephiles & clean communities.')} · {handle}</i>"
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


def settings_text(group_title: str, settings: dict, bot_can_delete: bool | None = None) -> str:
    clean_state = "Enabled" if settings.get("clean_enabled") else "Disabled"
    ann_state = "Enabled" if settings.get("announce_enabled") else "Disabled"
    idel_state = "Enabled" if settings.get("instant_delete_enabled") else "Disabled"
    idel_sec = int(settings.get("instant_delete_seconds") or 2)
    scope_lbl = "Everyone" if settings.get("instant_delete_all") else "Members Only"
    saved_preview = (settings.get("announce_text") or "").strip()
    saved_label = (saved_preview[:48] + "…") if len(saved_preview) > 48 else (saved_preview or "Default Surprise Banner")
    if bot_can_delete is True:
        perm_line = f"<b>◈</b>  {fmt('Delete Rights')}: <b>✅ {fmt('Ready')}</b>\n"
    elif bot_can_delete is False:
        perm_line = f"<b>◈</b>  {fmt('Delete Rights')}: <b>❌ {fmt('Missing — Make Bot Admin!')}</b>\n"
    else:
        perm_line = ""
    return (
        f"<b>⚙ {fmt(f'{BRAND_NAME.upper()} GROUP CONTROL')}</b>\n"
        f"{DIVIDER}\n"
        f"<blockquote>{fmt('Selected Group')}: <b>{escape(group_title)}</b>\n"
        f"{fmt('All changes apply directly to this group.')}</blockquote>\n\n"
        f"<b>◈</b>  {fmt('2s Auto Delete')}: <b>{fmt(idel_state)}</b> · <code>{idel_sec}s</code> · <i>{fmt(scope_lbl)}</i>\n"
        f"{perm_line}"
        f"<b>◈</b>  {fmt('Auto Clean')}: <b>{fmt(clean_state)}</b> · <code>{settings['clean_interval']} min</code>\n"
        f"<b>◈</b>  {fmt('Auto Announcement')}: <b>{fmt(ann_state)}</b> · <code>{settings['announce_interval']} min</code>\n"
        f"<b>◈</b>  {fmt('Broadcast Mode')}: <b>{fmt('Auto-Replace Old On New')}</b>\n"
        f"<b>◈</b>  {fmt('Saved Notice')}: <i>{escape(saved_label)}</i>\n\n"
        f"<i>{fmt('Tip: Set Scope to Everyone to also test with Admin/Owner msgs.')}</i>"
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
                    text=f"＋  {fmt('Add Me')}",
                    url=add_url,
                ),
                InlineKeyboardButton(
                    text=f"⭐  {fmt('Ur Favourite')}",
                    callback_data="menu:fav",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"◈  {fmt('Help')}",
                    callback_data="menu:help",
                ),
                InlineKeyboardButton(
                    text=f"ⓘ  {fmt('About')}",
                    callback_data="menu:about",
                ),
            ],
        ]
    )


def favourites_keyboard(is_owner: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text=f"🎬  {fmt('Search Movie')}", callback_data="hub:search"),
            InlineKeyboardButton(text=f"🎲  {fmt('Tonight Pick')}", callback_data="hub:pick"),
        ],
        [
            InlineKeyboardButton(text=f"⭐  {fmt('My Watchlist')}", callback_data="wl:open"),
            InlineKeyboardButton(text=f"🕒  {fmt('Next Watch')}", callback_data="nw:open"),
        ],
        [
            InlineKeyboardButton(text=f"🎭  {fmt('Mood Picker')}", callback_data="hub:mood"),
            InlineKeyboardButton(text=f"🪪  {fmt('Cinema Card')}", callback_data="hub:card"),
        ],
        [
            InlineKeyboardButton(text=f"🍿  {fmt('OTT Releases')}", callback_data="hub:ott"),
            InlineKeyboardButton(text=f"🏆  {fmt('Top Critics')}", callback_data="hub:board"),
        ],
        [
            InlineKeyboardButton(text=f"⚙  {fmt('Settings')}", callback_data="dm:groups"),
        ],
    ]
    if is_owner:
        rows.append([
            InlineKeyboardButton(text=f"👑  {fmt('Owner Panel')}", callback_data="own:panel"),
        ])
    rows.append([
        InlineKeyboardButton(text=f"←  {fmt('Back')}", callback_data="menu:home"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def about_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"⭐  {fmt('Ur Favourite')}", callback_data="menu:fav"),
                InlineKeyboardButton(text=f"←  {fmt('Back')}", callback_data="menu:home"),
            ]
        ]
    )


def mood_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"🔥  {fmt('Action')}", callback_data="hub:m:action"),
                InlineKeyboardButton(text=f"😭  {fmt('Emotional')}", callback_data="hub:m:emotional"),
            ],
            [
                InlineKeyboardButton(text=f"🧠  {fmt('Mind-Bending')}", callback_data="hub:m:mind"),
                InlineKeyboardButton(text=f"😂  {fmt('Feel-Good')}", callback_data="hub:m:feelgood"),
            ],
            [
                InlineKeyboardButton(text=f"😱  {fmt('Thriller')}", callback_data="hub:m:thriller"),
                InlineKeyboardButton(text=f"🌌  {fmt('Sci-Fi')}", callback_data="hub:m:scifi"),
            ],
            [
                InlineKeyboardButton(text=f"🎲  {fmt('Surprise Me')}", callback_data="hub:pick"),
                InlineKeyboardButton(text=f"←  {fmt('Home')}", callback_data="menu:home"),
            ],
        ]
    )


def back_keyboard(show_settings: bool = True) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton(text=f"←  {fmt('Back')}", callback_data="menu:home")]
    if show_settings:
        row.append(InlineKeyboardButton(text=f"⚙  {fmt('Settings')}", callback_data="dm:groups"))
    return InlineKeyboardMarkup(inline_keyboard=[row])


def select_group_keyboard(
    groups: list[dict],
    purpose: str = "panel",
    bot_username: str = "",
    is_owner: bool = False,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for g in groups:
        title = (g.get("title") or f"Group {g['chat_id']}")[:30]
        badge = " ⚡2s" if g.get("instant_delete_enabled") else ""
        cb = f"ann:set:{g['chat_id']}" if purpose == "announce" else f"grp:open:{g['chat_id']}"
        rows.append([InlineKeyboardButton(text=f"🎬  {title}{badge}", callback_data=cb)])

    if not groups and bot_username:
        rows.append([
            InlineKeyboardButton(
                text=f"＋  {fmt('Add Me To Group')}",
                url=f"https://t.me/{bot_username}?startgroup=true",
            )
        ])

    if is_owner:
        rows.append([
            InlineKeyboardButton(
                text=f"👑  {fmt('Owner Panel')}",
                callback_data="own:panel",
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
    idel_lbl = "ON" if settings.get("instant_delete_enabled") else "OFF"
    idel_sec = int(settings.get("instant_delete_seconds") or 2)
    scope_lbl = "Everyone" if settings.get("instant_delete_all") else "Members"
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
                    text=f"⚡  {fmt('2s Delete')}: {idel_lbl}",
                    callback_data=f"cfg:toggle_instant_del:{cid}",
                ),
                InlineKeyboardButton(
                    text=f"{fmt('Delay')}: {idel_sec}s",
                    callback_data=f"cfg:cycle_instant_del:{cid}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=f"👥  {fmt('Delete Scope')}: {fmt(scope_lbl)}",
                    callback_data=f"cfg:toggle_instant_scope:{cid}",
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


def owner_panel_text(
    groups: list[dict],
    stats: dict,
    updates_channel: str = "",
    autopost_enabled: bool = False,
    joinreq_enabled: bool = True,
    mandatory_dm_enabled: bool = True,
    jr_approved: int = 0,
    jr_dm_sent: int = 0,
    af_enabled: bool = False,
    af_hide_sender: bool = True,
    af_source_label: str = "",
    af_target_label: str = "",
    af_count: int = 0,
) -> str:
    total_groups = len(groups)
    active_idel = sum(1 for g in groups if g.get("instant_delete_enabled"))
    mongo_status = "Connected" if stats.get("mongo_connected") else "Disconnected"
    ch_label = escape(updates_channel) if updates_channel else "Not Set (/setchannel)"
    ap_label = "ON" if autopost_enabled else "OFF"
    jr_label = "ON" if joinreq_enabled else "OFF"
    dm_label = "ON" if mandatory_dm_enabled else "OFF"
    af_label = "ON" if af_enabled else "OFF"
    hs_label = "ON" if af_hide_sender else "OFF"
    src_lbl = escape(af_source_label) if af_source_label else "Not Set (/setsource)"
    tgt_lbl = escape(af_target_label) if af_target_label else "Not Set (/settarget)"
    return (
        f"<b>👑 {fmt(f'{BRAND_NAME.upper()} OWNER PANEL')}</b>\n"
        f"{DIVIDER}\n"
        f"<b>◈</b>  {fmt('Total Members')}: <code>{stats.get('users', 0)}</code>\n"
        f"<b>◈</b>  {fmt('Connected Groups')}: <code>{total_groups}</code>\n"
        f"<b>◈</b>  {fmt('2s Member Delete ON')}: <code>{active_idel} / {total_groups}</code>\n"
        f"<b>◈</b>  {fmt('Updates Channel')}: <code>{ch_label}</code> · <b>{ap_label}</b>\n"
        f"<b>◈</b>  {fmt('Auto Join Request')}: <b>{jr_label}</b> · {fmt('Mandatory DM')}: <b>{dm_label}</b>\n"
        f"<b>◈</b>  {fmt('Join Stats')}: <code>{jr_approved}</code> approved · <code>{jr_dm_sent}</code> DM sent\n"
        f"<b>◈</b>  {fmt('Auto Forward')}: <b>{af_label}</b> · {fmt('Hide Sender')}: <b>{hs_label}</b> (<code>{af_count}</code>)\n"
        f"<b>◈</b>  {fmt('Connector')}: <code>{src_lbl}</code> ➜ <code>{tgt_lbl}</code>\n"
        f"<b>◈</b>  {fmt('MongoDB')}: <b>{fmt(mongo_status)}</b>\n\n"
        f"<blockquote>{fmt('Toggle 2-second auto delete, Auto Join Request + Mandatory DM, Auto Forward (Hide Sender), or OTT auto-posts below.')}\n"
        f"<i>{fmt('Admins, Bot Owner & protected broadcasts are never deleted.')}</i></blockquote>"
    )


def owner_panel_keyboard(
    groups: list[dict],
    autopost_enabled: bool = False,
    joinreq_enabled: bool = True,
    mandatory_dm_enabled: bool = True,
    af_enabled: bool = False,
    af_hide_sender: bool = True,
) -> InlineKeyboardMarkup:
    ap_icon = "🟢" if autopost_enabled else "🔴"
    ap_lbl = "ON" if autopost_enabled else "OFF"
    jr_icon = "🟢" if joinreq_enabled else "🔴"
    jr_lbl = "ON" if joinreq_enabled else "OFF"
    dm_icon = "🟢" if mandatory_dm_enabled else "🔴"
    dm_lbl = "ON" if mandatory_dm_enabled else "OFF"
    af_icon = "🟢" if af_enabled else "🔴"
    af_lbl = "ON" if af_enabled else "OFF"
    hs_icon = "🟢" if af_hide_sender else "🔴"
    hs_lbl = "ON" if af_hide_sender else "OFF"
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"{jr_icon}  {fmt('Auto Join Accept')}: {jr_lbl}",
                callback_data="own:joinreq_toggle",
            ),
            InlineKeyboardButton(
                text=f"{dm_icon}  {fmt('Mandatory DM')}: {dm_lbl}",
                callback_data="own:joinreq_dm_toggle",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"{af_icon}  {fmt('Auto Forward')}: {af_lbl}",
                callback_data="own:af_toggle",
            ),
            InlineKeyboardButton(
                text=f"{hs_icon}  {fmt('Hide Sender')}: {hs_lbl}",
                callback_data="own:af_hidesender_toggle",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"🔀  {fmt('Forward Connector Info')}",
                callback_data="own:af_info",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"⚡  {fmt('All 2s Del')}: ON",
                callback_data="own:idel_all:1",
            ),
            InlineKeyboardButton(
                text=f"🚫  {fmt('All 2s Del')}: OFF",
                callback_data="own:idel_all:0",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"{ap_icon}  {fmt('OTT Auto-Post')}: {ap_lbl}",
                callback_data="own:autopost_toggle",
            ),
            InlineKeyboardButton(
                text=f"📡  {fmt('Post Updates Now')}",
                callback_data="own:ott_post_now",
            ),
        ],
        [
            InlineKeyboardButton(
                text=f"📅  {fmt('Monthly Roundup')}",
                callback_data="own:ott_monthly",
            ),
        ],
    ]
    for g in groups[:10]:
        cid = g["chat_id"]
        title = (g.get("title") or f"Group {cid}")[:22]
        is_on = bool(g.get("instant_delete_enabled"))
        sec = int(g.get("instant_delete_seconds") or 2)
        icon = "🟢" if is_on else "⚪"
        state = f"ON ({sec}s)" if is_on else "OFF"
        rows.append([
            InlineKeyboardButton(
                text=f"{icon}  {title} · {state}",
                callback_data=f"own:idel_grp:{cid}",
            )
        ])
    rows.append([
        InlineKeyboardButton(text=f"⚙  {fmt('Group Settings')}", callback_data="dm:groups:panel"),
        InlineKeyboardButton(text=f"📊  {fmt('Stats')}", callback_data="own:stats"),
    ])
    rows.append([
        InlineKeyboardButton(text=f"🗄  {fmt('Check Mongo')}", callback_data="own:mongo"),
        InlineKeyboardButton(text=f"↻  {fmt('Refresh')}", callback_data="own:panel"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)
