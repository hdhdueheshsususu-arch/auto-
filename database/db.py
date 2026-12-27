import aiosqlite
from config import DATABASE_PATH


async def init_db():
    async with aiosqlite.connect(DATABASE_PATH) as db:

        await db.execute("""
            CREATE TABLE IF NOT EXISTS groups (
                chat_id INTEGER PRIMARY KEY,
                title TEXT,
                clean_enabled INTEGER DEFAULT 0,
                announce_enabled INTEGER DEFAULT 0,
                announce_interval INTEGER DEFAULT 1,
                last_announcement_id INTEGER
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS movies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER,
                title TEXT NOT NULL,
                link TEXT,
                poster TEXT,
                description TEXT
            )
        """)

        await db.commit()


async def save_group(chat_id, title):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("""
            INSERT OR IGNORE INTO groups (chat_id, title)
            VALUES (?, ?)
        """, (chat_id, title))
        await db.commit()


async def get_group(chat_id):
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cursor = await db.execute(
            "SELECT * FROM groups WHERE chat_id = ?",
            (chat_id,)
        )
        return await cursor.fetchone()