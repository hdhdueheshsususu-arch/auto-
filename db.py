import os
import time
import aiosqlite

from config import DATABASE_PATH, DEFAULT_ANNOUNCE_INTERVAL, DEFAULT_CLEAN_INTERVAL


async def init_db() -> None:
    os.makedirs(os.path.dirname(DATABASE_PATH) or ".", exist_ok=True)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                first_name TEXT,
                username TEXT,
                joined_at INTEGER
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS groups (
                chat_id INTEGER PRIMARY KEY,
                title TEXT,
                clean_enabled INTEGER DEFAULT 0,
                clean_interval INTEGER DEFAULT ?,
                announce_enabled INTEGER DEFAULT 0,
                announce_interval INTEGER DEFAULT ?,
                announce_text TEXT DEFAULT '',
                delete_prev_announce INTEGER DEFAULT 1,
                last_announce_msg_id INTEGER DEFAULT 0,
                last_announce_at INTEGER DEFAULT 0
            )
            """,
            (DEFAULT_CLEAN_INTERVAL, DEFAULT_ANNOUNCE_INTERVAL),
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS tracked_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                delete_after INTEGER NOT NULL
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tracked_due ON tracked_messages(delete_after)"
        )
        await db.commit()


async def upsert_user(user_id: int, first_name: str, username: str | None) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT INTO users (user_id, first_name, username, joined_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                first_name = excluded.first_name,
                username = excluded.username
            """,
            (user_id, first_name, username or "", int(time.time())),
        )
        await db.commit()


async def ensure_group(chat_id: int, title: str = "Group") -> dict:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            """
            INSERT INTO groups (chat_id, title, clean_interval, announce_interval)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title
            """,
            (chat_id, title, DEFAULT_CLEAN_INTERVAL, DEFAULT_ANNOUNCE_INTERVAL),
        )
        await db.commit()
        cur = await db.execute("SELECT * FROM groups WHERE chat_id = ?", (chat_id,))
        row = await cur.fetchone()
        return dict(row) if row else {}


async def update_group_field(chat_id: int, field: str, value) -> None:
    allowed = {
        "clean_enabled",
        "clean_interval",
        "announce_enabled",
        "announce_interval",
        "announce_text",
        "delete_prev_announce",
        "last_announce_msg_id",
        "last_announce_at",
    }
    if field not in allowed:
        raise ValueError(f"Unsupported field: {field}")
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(f"UPDATE groups SET {field} = ? WHERE chat_id = ?", (value, chat_id))
        await db.commit()


async def get_group(chat_id: int) -> dict | None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM groups WHERE chat_id = ?", (chat_id,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def delete_group(chat_id: int) -> None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("DELETE FROM groups WHERE chat_id = ?", (chat_id,))
        await db.commit()


async def get_all_groups() -> list[dict]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM groups ORDER BY title COLLATE NOCASE ASC")
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def track_message(chat_id: int, message_id: int, delay_minutes: int) -> None:
    delete_after = int(time.time()) + max(1, delay_minutes) * 60
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "INSERT INTO tracked_messages (chat_id, message_id, delete_after) VALUES (?, ?, ?)",
            (chat_id, message_id, delete_after),
        )
        await db.commit()


async def fetch_due_messages(limit: int = 80) -> list[dict]:
    now = int(time.time())
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id, chat_id, message_id FROM tracked_messages WHERE delete_after <= ? LIMIT ?",
            (now, limit),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def delete_tracked_ids(ids: list[int]) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(f"DELETE FROM tracked_messages WHERE id IN ({placeholders})", ids)
        await db.commit()


async def get_stats() -> dict:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        u = await (await db.execute("SELECT COUNT(*) FROM users")).fetchone()
        g = await (await db.execute("SELECT COUNT(*) FROM groups")).fetchone()
        q = await (await db.execute("SELECT COUNT(*) FROM tracked_messages")).fetchone()
        return {
            "users": u[0] if u else 0,
            "groups": g[0] if g else 0,
            "queued_deletes": q[0] if q else 0,
        }
