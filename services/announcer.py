import asyncio
import aiosqlite

from config import DATABASE_PATH


async def get_movies(chat_id: int):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            """
            SELECT id, title, link, poster, description
            FROM movies
            WHERE chat_id = ?
            ORDER BY id
            """,
            (chat_id,)
        )
        return await cursor.fetchall()


async def send_announcement(bot, chat_id: int, movie):
    movie_id, title, link, poster, description = movie

    text = f"🎬 {title}\n\n"

    if description:
        text += f"📝 {description}\n\n"

    if link:
        text += f"🔗 {link}"

    if poster:
        sent = await bot.send_photo(
            chat_id,
            photo=poster,
            caption=text
        )
    else:
        sent = await bot.send_message(chat_id, text)

    return sent.message_id