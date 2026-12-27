import time
from html import escape

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import BOT_USERNAME, OWNER_ID
from database.db import (
    ensure_group,
    get_all_groups,
    get_group,
    update_group_field,
)
from utils.fonts import (
    announce_prompt_text,
    announcement_text,
    cancel_announce_keyboard,
    fmt,
    select_group_keyboard,
    select_group_text,
    settings_keyboard,
    settings_text,
)

router = Router()

INTERVAL_STEPS = [15, 30, 60, 120, 360]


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
    if call.message.animation or call.message.photo:
        await call.message.edit_caption(caption=text, reply_markup=kb)
    else:
        await call.message.edit_text(text=text, reply_markup=kb)


async def open_group_selector(target, user_id: int, purpose: str = "panel") -> None:
    bot = target.bot
    me = await bot.get_me()
    username = BOT_USERNAME or me.username or ""
    groups = await _admin_groups_for_user(bot, user_id)
    text = select_group_text(has_groups=bool(groups))
    kb = select_group_keyboard(groups, purpose=purpose, bot_username=username)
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
    text = settings_text(group.get("title") or f"Group {chat_id}", group)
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

    if action == "toggle_clean":
        await update_group_field(chat_id, "clean_enabled", 0 if group["clean_enabled"] else 1)
    elif action == "cycle_clean":
        await update_group_field(chat_id, "clean_interval", _next_interval(int(group["clean_interval"])))
    elif action == "toggle_announce":
        await update_group_field(chat_id, "announce_enabled", 0 if group["announce_enabled"] else 1)
    elif action == "cycle_announce":
        await update_group_field(chat_id, "announce_interval", _next_interval(int(group["announce_interval"])))
    elif action == "toggle_del_prev":
        await update_group_field(chat_id, "delete_prev_announce", 0 if group["delete_prev_announce"] else 1)

    await _render_group_panel(call, chat_id)
    await call.answer("Updated")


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
    if not body:
        await call.answer("Set an announcement message first.", show_alert=True)
        return
    try:
        me = await call.bot.get_me()
        from utils.fonts import announcement_keyboard
        sent = await call.bot.send_message(
            chat_id=chat_id,
            text=announcement_text(body),
            reply_markup=announcement_keyboard(me.username or BOT_USERNAME),
        )
        from database.db import protect_message
        await protect_message(chat_id, sent.message_id)
        await update_group_field(chat_id, "last_announce_msg_id", sent.message_id)
        await update_group_field(chat_id, "last_announce_at", int(time.time()))
        await call.answer("Sent to group with Surprise button!", show_alert=True)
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
