from aiogram import F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from config import OMDB_API_KEY, OWNER_ID
from database.db import ensure_group, update_group_field
from utils.fonts import settings_keyboard, settings_text

router = Router()

INTERVAL_STEPS = [15, 30, 60, 120, 360]


async def _is_admin(message_or_call) -> bool:
    chat = message_or_call.chat if isinstance(message_or_call, Message) else message_or_call.message.chat
    user = message_or_call.from_user
    if not user:
        return False
    if OWNER_ID and user.id == OWNER_ID:
        return True
    if chat.type == "private":
        return True
    try:
        member = await message_or_call.bot.get_chat_member(chat.id, user.id)
        return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR)
    except Exception:
        return False


def _next_interval(current: int) -> int:
    if current in INTERVAL_STEPS:
        return INTERVAL_STEPS[(INTERVAL_STEPS.index(current) + 1) % len(INTERVAL_STEPS)]
    return 60


@router.message(Command("settings"))
async def cmd_settings(message: Message) -> None:
    if not await _is_admin(message):
        await message.reply("Only group admins can manage settings.")
        return
    group = await ensure_group(message.chat.id, message.chat.title or "Private Chat")
    group["omdb_active"] = bool(OMDB_API_KEY)
    await message.answer(
        settings_text(message.chat.title or "Private Chat", group),
        reply_markup=settings_keyboard(group),
    )


@router.callback_query(F.data.startswith("cfg:"))
async def cb_config_action(call: CallbackQuery) -> None:
    if not await _is_admin(call):
        await call.answer("Admins only.", show_alert=True)
        return

    chat_id = call.message.chat.id
    group = await ensure_group(chat_id, call.message.chat.title or "Private Chat")
    action = call.data.split(":", 1)[1]

    if action == "toggle_clean":
        new_val = 0 if group["clean_enabled"] else 1
        await update_group_field(chat_id, "clean_enabled", new_val)
    elif action == "cycle_clean":
        await update_group_field(chat_id, "clean_interval", _next_interval(int(group["clean_interval"])))
    elif action == "toggle_announce":
        new_val = 0 if group["announce_enabled"] else 1
        await update_group_field(chat_id, "announce_enabled", new_val)
    elif action == "cycle_announce":
        await update_group_field(chat_id, "announce_interval", _next_interval(int(group["announce_interval"])))
    elif action == "toggle_del_prev":
        new_val = 0 if group["delete_prev_announce"] else 1
        await update_group_field(chat_id, "delete_prev_announce", new_val)

    updated = await ensure_group(chat_id, call.message.chat.title or "Private Chat")
    updated["omdb_active"] = bool(OMDB_API_KEY)
    text = settings_text(call.message.chat.title or "Private Chat", updated)
    kb = settings_keyboard(updated)
    if call.message.animation or call.message.photo:
        await call.message.edit_caption(caption=text, reply_markup=kb)
    else:
        await call.message.edit_text(text=text, reply_markup=kb)
    await call.answer("Updated")
