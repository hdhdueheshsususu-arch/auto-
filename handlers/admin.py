from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from aiogram.enums import ChatMemberStatus

router = Router()


async def is_group_admin(message: Message) -> bool:
    if message.chat.type == "private":
        return False

    member = await message.bot.get_chat_member(
        message.chat.id,
        message.from_user.id
    )

    return member.status in (
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.CREATOR
    )


@router.message(Command("status"))
async def status_command(message: Message):
    if not await is_group_admin(message):
        await message.answer("❌ Only group admins can use this command.")
        return

    await message.answer(
        "📊 VERSORA GROUP STATUS\n\n"
        "🧹 Auto Clean: Configuration pending\n"
        "📢 Announcements: Configuration pending\n"
        "🎬 Movie Management: Ready for setup\n"
    )


@router.message(Command("startclean"))
async def start_clean_command(message: Message):
    if not await is_group_admin(message):
        await message.answer("❌ Only group admins can use this command.")
        return

    await message.answer(
        "🧹 Auto Clean activation will be connected to the cleaner service."
    )


@router.message(Command("stopclean"))
async def stop_clean_command(message: Message):
    if not await is_group_admin(message):
        await message.answer("❌ Only group admins can use this command.")
        return

    await message.answer(
        "🧹 Auto Clean deactivation will be connected to the cleaner service."
    )


@router.message(Command("setannounce"))
async def set_announce_command(message: Message):
    if not await is_group_admin(message):
        await message.answer("❌ Only group admins can use this command.")
        return

    parts = (message.text or "").split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer(
            "Usage: /setannounce 1\n"
            "Example: /setannounce 5"
        )
        return

    minutes = int(parts[1])

    if not 1 <= minutes <= 1440:
        await message.answer("❌ Enter a value between 1 and 1440 minutes.")
        return

    await message.answer(
        f"📢 Announcement interval received: {minutes} minute(s).\n"
        "Persistent scheduling will be connected next."
    )