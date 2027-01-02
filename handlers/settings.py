import time
from html import escape

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import BOT_USERNAME, OWNER_ID
from database.db import (
    ensure_group,
    get_all_groups,
    get_group,
    get_stats,
    list_mongo_collections,
    set_all_groups_instant_delete,
    update_group_field,
)
from utils.fonts import (
    DIVIDER,
    announce_prompt_text,
    announcement_text,
    cancel_announce_keyboard,
    fmt,
    owner_panel_keyboard,
    owner_panel_text,
    select_group_keyboard,
    select_group_text,
    settings_keyboard,
    settings_text,
)

router = Router()

INTERVAL_STEPS = [1, 5, 15, 30, 60, 120, 360]
INSTANT_DEL_STEPS = [2, 3, 5, 10, 1]


def _next_instant_delay(current: int) -> int:
    if current in INSTANT_DEL_STEPS:
        return INSTANT_DEL_STEPS[(INSTANT_DEL_STEPS.index(current) + 1) % len(INSTANT_DEL_STEPS)]
    return 2


def _is_owner(user_id: int | None) -> bool:
    return bool(OWNER_ID and user_id and user_id == OWNER_ID)


class AnnouncementStates(StatesGroup):
    waiting_text = State()


async def _is_admin(bot, chat_id: int, user_id: int) -> bool:
    if OWNER_ID and user_id == OWNER_ID:
        return True
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR)
    except Exception:
        return False


async def _admin_groups_for_user(bot, user_id: int) -> list[dict]:
    groups = await get_all_groups()
    if OWNER_ID and user_id == OWNER_ID:
        return groups
    allowed: list[dict] = []
    for g in groups:
        if await _is_admin(bot, g["chat_id"], user_id):
            allowed.append(g)
    return allowed


def _next_interval(current: int) -> int:
    if current in INTERVAL_STEPS:
        return INTERVAL_STEPS[(INTERVAL_STEPS.index(current) + 1) % len(INTERVAL_STEPS)]
    return 60


async def _edit_or_send(call: CallbackQuery, text: str, kb) -> None:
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


async def open_group_selector(target, user_id: int, purpose: str = "panel") -> None:
    bot = target.bot
    me = await bot.get_me()
    username = BOT_USERNAME or me.username or ""
    groups = await _admin_groups_for_user(bot, user_id)
    text = select_group_text(has_groups=bool(groups))
    kb = select_group_keyboard(
        groups,
        purpose=purpose,
        bot_username=username,
        is_owner=_is_owner(user_id),
    )
    if isinstance(target, CallbackQuery):
        await _edit_or_send(target, text, kb)
    else:
        await target.answer(text, reply_markup=kb)


async def _render_owner_panel(target) -> None:
    from database.db import get_bot_setting
    from utils.releases import get_active_updates_channel, is_autopost_enabled
    groups = await get_all_groups()
    stats = await get_stats()
    ch = await get_active_updates_channel()
    ap = await is_autopost_enabled()
    jr_on = (await get_bot_setting("joinreq_auto_approve", "1")).strip() != "0"
    dm_on = (await get_bot_setting("joinreq_mandatory_dm", "1")).strip() != "0"
    jr_app = int((await get_bot_setting("joinreq_approved_count", "0")) or "0")
    jr_dm = int((await get_bot_setting("joinreq_dm_sent_count", "0")) or "0")
    af_on = (await get_bot_setting("autoforward_enabled", "0")).strip() == "1"
    af_hs = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
    af_src_id = (await get_bot_setting("autoforward_source_id", "")).strip()
    af_src_title = (await get_bot_setting("autoforward_source_title", "")).strip()
    af_tgt_id = (await get_bot_setting("autoforward_target_id", "")).strip()
    af_tgt_title = (await get_bot_setting("autoforward_target_title", "")).strip()
    af_cnt = int((await get_bot_setting("autoforward_count", "0")) or "0")
    af_src_lbl = af_src_title or af_src_id
    af_tgt_lbl = af_tgt_title or af_tgt_id
    try:
        text = owner_panel_text(
            groups,
            stats,
            updates_channel=ch,
            autopost_enabled=ap,
            joinreq_enabled=jr_on,
            mandatory_dm_enabled=dm_on,
            jr_approved=jr_app,
            jr_dm_sent=jr_dm,
            af_enabled=af_on,
            af_hide_sender=af_hs,
            af_source_label=af_src_lbl,
            af_target_label=af_tgt_lbl,
            af_count=af_cnt,
        )
    except TypeError:
        text = owner_panel_text(groups, stats)
    try:
        kb = owner_panel_keyboard(
            groups,
            autopost_enabled=ap,
            joinreq_enabled=jr_on,
            mandatory_dm_enabled=dm_on,
            af_enabled=af_on,
            af_hide_sender=af_hs,
        )
    except TypeError:
        kb = owner_panel_keyboard(groups)
    if isinstance(target, CallbackQuery):
        await _edit_or_send(target, text, kb)
    else:
        await target.answer(text, reply_markup=kb)


async def _render_group_panel(target, chat_id: int) -> None:
    group = await get_group(chat_id)
    if not group:
        if isinstance(target, CallbackQuery):
            await target.answer("Group not found. Tap Refresh.", show_alert=True)
        return
    from utils.scheduler import bot_can_delete_in_chat
    can_del = await bot_can_delete_in_chat(target.bot, chat_id)
    text = settings_text(group.get("title") or f"Group {chat_id}", group, bot_can_delete=can_del)
    kb = settings_keyboard(group)
    if isinstance(target, CallbackQuery):
        await _edit_or_send(target, text, kb)
    else:
        await target.answer(text, reply_markup=kb)


@router.message(Command("settings"))
async def cmd_settings(message: Message) -> None:
    if message.chat.type == "private":
        await open_group_selector(message, message.from_user.id, purpose="panel")
        return
    if not await _is_admin(message.bot, message.chat.id, message.from_user.id):
        await message.reply("Only group admins can manage settings.")
        return
    await ensure_group(message.chat.id, message.chat.title or "Group")
    await _render_group_panel(message, message.chat.id)


@router.callback_query(F.data.startswith("dm:groups"))
async def cb_dm_groups(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    parts = call.data.split(":")
    purpose = parts[2] if len(parts) >= 3 else "panel"
    await open_group_selector(call, call.from_user.id, purpose=purpose)
    await call.answer()


@router.callback_query(F.data.startswith("grp:open:"))
async def cb_open_group(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    chat_id = int(call.data.split(":", 2)[2])
    if not await _is_admin(call.bot, chat_id, call.from_user.id):
        await call.answer("Admins only.", show_alert=True)
        return
    await _render_group_panel(call, chat_id)
    await call.answer()


@router.callback_query(F.data.startswith("cfg:"))
async def cb_config_action(call: CallbackQuery) -> None:
    parts = call.data.split(":")
    if len(parts) < 3:
        await call.answer("Please reopen /settings.", show_alert=True)
        return
    action, chat_id_str = parts[1], parts[2]
    chat_id = int(chat_id_str)
    if not await _is_admin(call.bot, chat_id, call.from_user.id):
        await call.answer("Admins only.", show_alert=True)
        return

    group = await get_group(chat_id)
    if not group:
        await call.answer("Group not found.", show_alert=True)
        return

    alert_msg = "Updated"
    show_alert = False
    if action == "toggle_clean":
        await update_group_field(chat_id, "clean_enabled", 0 if group.get("clean_enabled") else 1)
    elif action == "cycle_clean":
        await update_group_field(chat_id, "clean_interval", _next_interval(int(group.get("clean_interval") or 60)))
    elif action == "toggle_announce":
        await update_group_field(chat_id, "announce_enabled", 0 if group.get("announce_enabled") else 1)
    elif action == "cycle_announce":
        await update_group_field(chat_id, "announce_interval", _next_interval(int(group.get("announce_interval") or 1)))
    elif action == "toggle_instant_del":
        new_val = 0 if group.get("instant_delete_enabled") else 1
        await update_group_field(chat_id, "instant_delete_enabled", new_val)
        if new_val:
            from utils.scheduler import bot_can_delete_in_chat
            if not await bot_can_delete_in_chat(call.bot, chat_id):
                alert_msg = "⚠️ Make bot Admin with 'Delete Messages' permission so 2s delete works!"
                show_alert = True
    elif action == "cycle_instant_del":
        cur_sec = int(group.get("instant_delete_seconds") or 2)
        await update_group_field(chat_id, "instant_delete_seconds", _next_instant_delay(cur_sec))
    elif action == "toggle_instant_scope":
        new_scope = 0 if group.get("instant_delete_all") else 1
        await update_group_field(chat_id, "instant_delete_all", new_scope)
        alert_msg = (
            "Scope: EVERYONE (deletes Admin/Owner non-command msgs too!)"
            if new_scope
            else "Scope: MEMBERS ONLY (Admins & Owner spared)"
        )
        show_alert = True

    await _render_group_panel(call, chat_id)
    await call.answer(alert_msg, show_alert=show_alert)


@router.message(Command("owner", "panel", ignore_case=True))
async def cmd_owner_panel(message: Message) -> None:
    if not message.from_user or not _is_owner(message.from_user.id):
        return
    await _render_owner_panel(message)


@router.callback_query(F.data.startswith("own:"))
async def cb_owner_panel(call: CallbackQuery, state: FSMContext) -> None:
    if not call.from_user or not _is_owner(call.from_user.id):
        await call.answer("Owner only.", show_alert=True)
        return
    await state.clear()
    parts = call.data.split(":")
    action = parts[1] if len(parts) >= 2 else "panel"

    if action == "panel":
        await _render_owner_panel(call)
        await call.answer()
        return

    if action == "idel_all" and len(parts) >= 3:
        enabled = 1 if parts[2] == "1" else 0
        count = await set_all_groups_instant_delete(enabled, seconds=2)
        await _render_owner_panel(call)
        label = "ENABLED" if enabled else "DISABLED"
        await call.answer(f"2s Member Delete {label} on {count} group(s)!", show_alert=True)
        return

    if action == "idel_grp" and len(parts) >= 3:
        chat_id = int(parts[2])
        group = await get_group(chat_id)
        if not group:
            await call.answer("Group not found.", show_alert=True)
            return
        new_val = 0 if group.get("instant_delete_enabled") else 1
        await update_group_field(chat_id, "instant_delete_enabled", new_val)
        await _render_owner_panel(call)
        state_lbl = "ON" if new_val else "OFF"
        await call.answer(f"2s Member Delete {state_lbl} for {(group.get('title') or 'Group')[:24]}")
        return

    if action == "stats":
        s = await get_stats()
        mongo_line = (
            f"<code>{s['mongo_users']}</code> ({s['mongo_source']})"
            if s.get("mongo_connected")
            else "<i>Not connected</i>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"←  {fmt('Owner Panel')}", callback_data="own:panel")]
        ])
        await _edit_or_send(
            call,
            f"<b>📊 {fmt('BOT STATISTICS')}</b>\n{DIVIDER}\n"
            f"<b>◈</b>  {fmt('Total Members')}: <code>{s['users']}</code>\n"
            f"<b>◈</b>  {fmt('MongoDB Members')}: {mongo_line}\n"
            f"<b>◈</b>  {fmt('Local SQLite Users')}: <code>{s['sqlite_users']}</code>\n"
            f"<b>◈</b>  {fmt('Groups')}: <code>{s['groups']}</code>\n"
            f"<b>◈</b>  {fmt('Queued Deletes')}: <code>{s['queued_deletes']}</code>",
            kb,
        )
        await call.answer()
        return

    if action == "mongo":
        cols = await list_mongo_collections()
        body = "\n".join(f"• <code>{escape(c)}</code>" for c in cols[:20]) if cols else "<i>No collections found / disconnected.</i>"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"←  {fmt('Owner Panel')}", callback_data="own:panel")]
        ])
        await _edit_or_send(
            call,
            f"<b>🗄 {fmt('MONGODB COLLECTIONS')}</b>\n{DIVIDER}\n{body}",
            kb,
        )
        await call.answer()
        return

    if action == "joinreq_toggle":
        from database.db import get_bot_setting, set_bot_setting
        cur = (await get_bot_setting("joinreq_auto_approve", "1")).strip() != "0"
        new_val = not cur
        await set_bot_setting("joinreq_auto_approve", "1" if new_val else "0")
        await _render_owner_panel(call)
        await call.answer(f"Auto Join Request Accept {'ENABLED' if new_val else 'DISABLED'}!", show_alert=True)
        return

    if action == "joinreq_dm_toggle":
        from database.db import get_bot_setting, set_bot_setting
        cur = (await get_bot_setting("joinreq_mandatory_dm", "1")).strip() != "0"
        new_val = not cur
        await set_bot_setting("joinreq_mandatory_dm", "1" if new_val else "0")
        await _render_owner_panel(call)
        await call.answer(f"Mandatory DM Mode {'ENABLED' if new_val else 'DISABLED'}!", show_alert=True)
        return

    if action == "af_toggle":
        from database.db import get_bot_setting, set_bot_setting
        cur = (await get_bot_setting("autoforward_enabled", "0")).strip() == "1"
        src_id = (await get_bot_setting("autoforward_source_id", "")).strip()
        tgt_id = (await get_bot_setting("autoforward_target_id", "")).strip()
        if not cur and (not src_id or not tgt_id):
            await call.answer("Connect BOTH Source (1st) and Target (2nd) channels first! Use /setsource & /settarget.", show_alert=True)
            return
        new_val = not cur
        await set_bot_setting("autoforward_enabled", "1" if new_val else "0")
        await _render_owner_panel(call)
        await call.answer(f"Auto Forward {'ENABLED' if new_val else 'DISABLED'}!", show_alert=True)
        return

    if action == "af_hidesender_toggle":
        from database.db import get_bot_setting, set_bot_setting
        cur = (await get_bot_setting("autoforward_hide_sender", "1")).strip() != "0"
        new_val = not cur
        await set_bot_setting("autoforward_hide_sender", "1" if new_val else "0")
        await _render_owner_panel(call)
        await call.answer(f"Hide Sender Name {'ENABLED (Copy Mode)' if new_val else 'DISABLED (Forward Tag)'}!", show_alert=True)
        return

    if action == "af_info":
        from handlers.admin import render_autoforward_status
        text, kb = await render_autoforward_status()
        await _edit_or_send(call, text, kb)
        await call.answer()
        return

    if action == "af_swap":
        from database.db import get_bot_setting, set_bot_setting
        from handlers.admin import render_autoforward_status
        s_id = (await get_bot_setting("autoforward_source_id", "")).strip()
        s_title = (await get_bot_setting("autoforward_source_title", "")).strip()
        s_uname = (await get_bot_setting("autoforward_source_uname", "")).strip()
        t_id = (await get_bot_setting("autoforward_target_id", "")).strip()
        t_title = (await get_bot_setting("autoforward_target_title", "")).strip()
        t_uname = (await get_bot_setting("autoforward_target_uname", "")).strip()
        if not s_id and not t_id:
            await call.answer("No channels connected yet.", show_alert=True)
            return
        await set_bot_setting("autoforward_source_id", t_id)
        await set_bot_setting("autoforward_source_title", t_title)
        await set_bot_setting("autoforward_source_uname", t_uname)
        await set_bot_setting("autoforward_target_id", s_id)
        await set_bot_setting("autoforward_target_title", s_title)
        await set_bot_setting("autoforward_target_uname", s_uname)
        text, kb = await render_autoforward_status()
        await _edit_or_send(call, text, kb)
        await call.answer("Swapped Source 1st <-> Target 2nd!", show_alert=True)
        return

    if action in ("af_clear_src", "af_clear_tgt", "af_clear_all"):
        from database.db import set_bot_setting
        from handlers.admin import render_autoforward_status
        await set_bot_setting("autoforward_enabled", "0")
        if action in ("af_clear_src", "af_clear_all"):
            await set_bot_setting("autoforward_source_id", "")
            await set_bot_setting("autoforward_source_title", "")
            await set_bot_setting("autoforward_source_uname", "")
        if action in ("af_clear_tgt", "af_clear_all"):
            await set_bot_setting("autoforward_target_id", "")
            await set_bot_setting("autoforward_target_title", "")
            await set_bot_setting("autoforward_target_uname", "")
        text, kb = await render_autoforward_status()
        await _edit_or_send(call, text, kb)
        msg = "Cleared Source (1st)!" if action == "af_clear_src" else ("Cleared Target (2nd)!" if action == "af_clear_tgt" else "Reset both channels!")
        await call.answer(f"{msg} Auto Forward paused.", show_alert=True)
        return

    if action == "autopost_toggle":
        from database.db import set_bot_setting
        from utils.releases import is_autopost_enabled
        new_ap = not await is_autopost_enabled()
        await set_bot_setting("autopost_enabled", "1" if new_ap else "0")
        await _render_owner_panel(call)
        await call.answer(f"OTT Auto-Post {'ENABLED' if new_ap else 'DISABLED'}!", show_alert=True)
        return

    if action == "ott_post_now":
        from utils.releases import post_new_updates_to_channel
        await call.answer("Checking live OTT & movie releases...")
        count, msg = await post_new_updates_to_channel(call.bot, force=True, max_posts=3)
        await _render_owner_panel(call)
        await call.message.answer(f"<b>📡 {fmt('CHANNEL UPDATE RESULT')}</b>\n{escape(msg)}")
        return

    if action == "ott_monthly":
        from utils.releases import post_monthly_roundup_to_channel
        await call.answer("Building monthly roundup...")
        ok, msg = await post_monthly_roundup_to_channel(call.bot, force=True)
        await call.message.answer(f"<b>📅 {fmt('MONTHLY ROUNDUP')}</b>\n{escape(msg)}")
        return

    await call.answer()


@router.callback_query(F.data.startswith("ann:set:"))
async def cb_ann_set_prompt(call: CallbackQuery, state: FSMContext) -> None:
    chat_id = int(call.data.split(":", 2)[2])
    if not await _is_admin(call.bot, chat_id, call.from_user.id):
        await call.answer("Admins only.", show_alert=True)
        return
    group = await get_group(chat_id)
    if not group:
        await call.answer("Group not found.", show_alert=True)
        return
    await state.set_state(AnnouncementStates.waiting_text)
    await state.update_data(target_chat_id=chat_id, target_title=group.get("title") or "Group")
    await _edit_or_send(
        call,
        announce_prompt_text(group.get("title") or "Group"),
        cancel_announce_keyboard(chat_id),
    )
    await call.answer()


@router.callback_query(F.data.startswith("ann:cancel:"))
async def cb_ann_cancel(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    chat_id = int(call.data.split(":", 2)[2])
    await _render_group_panel(call, chat_id)
    await call.answer("Cancelled")


@router.message(Command("cancel"), AnnouncementStates.waiting_text)
async def cmd_cancel_ann(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    chat_id = data.get("target_chat_id")
    await message.answer(f"<b>{fmt('Cancelled')}</b>")
    if chat_id:
        await _render_group_panel(message, int(chat_id))


@router.message(AnnouncementStates.waiting_text, F.chat.type == "private")
async def receive_announcement_dm(message: Message, state: FSMContext) -> None:
    body = (message.text or message.caption or "").strip()
    if not body:
        await message.reply("Please send a text announcement message, or /cancel.")
        return
    data = await state.get_data()
    chat_id = int(data["target_chat_id"])
    title = data.get("target_title") or "Group"
    await state.clear()

    await update_group_field(chat_id, "announce_text", body)
    await update_group_field(chat_id, "announce_enabled", 1)

    me = await message.bot.get_me()
    from utils.fonts import announcement_keyboard
    await message.answer(
        f"<b>✓ {fmt('Announcement Saved For')} {escape(title)}</b>\n\n"
        + announcement_text(body),
        reply_markup=announcement_keyboard(me.username or BOT_USERNAME),
    )
    await _render_group_panel(message, chat_id)


@router.callback_query(F.data.startswith("ann:send:"))
async def cb_ann_send_now(call: CallbackQuery) -> None:
    chat_id = int(call.data.split(":", 2)[2])
    if not await _is_admin(call.bot, chat_id, call.from_user.id):
        await call.answer("Admins only.", show_alert=True)
        return
    group = await get_group(chat_id)
    body = (group.get("announce_text") or "").strip() if group else ""
    prev_msg_id = int(group.get("last_announce_msg_id") or group.get("last_announcement_id") or 0) if group else 0
    try:
        me = await call.bot.get_me()
        from utils.fonts import announcement_keyboard
        from utils.scheduler import post_group_announcement_replace_old
        await post_group_announcement_replace_old(
            bot=call.bot,
            chat_id=chat_id,
            caption=announcement_text(body),
            reply_markup=announcement_keyboard(me.username or BOT_USERNAME),
            prev_msg_id=prev_msg_id,
        )
        await call.answer("Sent & old broadcast replaced!", show_alert=True)
    except Exception as exc:
        await call.answer(f"Send failed: {str(exc)[:60]}", show_alert=True)


@router.callback_query(F.data.startswith("ann:clear:"))
async def cb_ann_clear(call: CallbackQuery) -> None:
    chat_id = int(call.data.split(":", 2)[2])
    if not await _is_admin(call.bot, chat_id, call.from_user.id):
        await call.answer("Admins only.", show_alert=True)
        return
    await update_group_field(chat_id, "announce_enabled", 0)
    await update_group_field(chat_id, "announce_text", "")
    await _render_group_panel(call, chat_id)
    await call.answer("Announcement cleared")
