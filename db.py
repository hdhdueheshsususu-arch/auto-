import os
import time
import aiosqlite

from config import DATABASE_PATH, DEFAULT_ANNOUNCE_INTERVAL, DEFAULT_CLEAN_INTERVAL
from database.mongo import (
    get_mongo_info,
    get_mongo_user_ids,
    init_mongo,
    upsert_mongo_user,
)


async def _ensure_columns(db: aiosqlite.Connection, table: str, columns: dict[str, str]) -> None:
    """Safely add new columns to an existing SQLite table without losing old data."""
    cur = await db.execute(f"PRAGMA table_info({table})")
    existing = {row[1] for row in await cur.fetchall()}
    for col_name, col_def in columns.items():
        if col_name not in existing:
            await db.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


async def init_db() -> None:
    os.makedirs(os.path.dirname(DATABASE_PATH) or ".", exist_ok=True)
    clean_default = int(DEFAULT_CLEAN_INTERVAL or 60)
    announce_default = int(DEFAULT_ANNOUNCE_INTERVAL or 1)

    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute("PRAGMA journal_mode=WAL;")

        # Preserved legacy movies table from your original db.py
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS movies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER,
                title TEXT NOT NULL,
                link TEXT,
                poster TEXT,
                description TEXT
            )
            """
        )

        # Users table for /stats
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

        # Groups table (backward-compatible with original db.py + upgraded DM controls)
        await db.execute(
            f"""
            CREATE TABLE IF NOT EXISTS groups (
                chat_id INTEGER PRIMARY KEY,
                title TEXT,
                clean_enabled INTEGER DEFAULT 0,
                clean_interval INTEGER DEFAULT {clean_default},
                announce_enabled INTEGER DEFAULT 0,
                announce_interval INTEGER DEFAULT {announce_default},
                announce_text TEXT DEFAULT '',
                delete_prev_announce INTEGER DEFAULT 0,
                last_announcement_id INTEGER,
                last_announce_msg_id INTEGER DEFAULT 0,
                last_announce_at INTEGER DEFAULT 0
            )
            """
        )

        # Protected broadcast / announcement messages (NEVER auto-deleted)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS protected_messages (
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                PRIMARY KEY (chat_id, message_id)
            )
            """
        )

        # Auto-migrate existing movie_bot.db files from your old db.py
        await _ensure_columns(
            db,
            "groups",
            {
                "clean_interval": f"INTEGER DEFAULT {clean_default}",
                "announce_text": "TEXT DEFAULT ''",
                "delete_prev_announce": "INTEGER DEFAULT 0",
                "last_announcement_id": "INTEGER",
                "last_announce_msg_id": "INTEGER DEFAULT 0",
                "last_announce_at": "INTEGER DEFAULT 0",
            },
        )

        # Copy legacy last_announcement_id into last_announce_msg_id if present
        await db.execute(
            """
            UPDATE groups
            SET last_announce_msg_id = last_announcement_id
            WHERE (last_announce_msg_id IS NULL OR last_announce_msg_id = 0)
              AND last_announcement_id IS NOT NULL
            """
        )

        # Auto Clean delete queue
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

        # 10-minute Surprise DM clean + animated Thanks banner queue
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS dm_farewells (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                delete_msg_ids TEXT NOT NULL,
                run_after INTEGER NOT NULL
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_farewells_due ON dm_farewells(run_after)"
        )
        await db.commit()

    await init_mongo()


async def save_group(chat_id: int, title: str = "Group") -> None:
    """Backward-compatible helper from your original db.py."""
    await ensure_group(chat_id, title)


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
    await upsert_mongo_user(user_id, first_name, username)


async def ensure_group(chat_id: int, title: str = "Group") -> dict:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            """
            INSERT INTO groups (chat_id, title, clean_interval, announce_interval)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET title = excluded.title
            """,
            (chat_id, title, int(DEFAULT_CLEAN_INTERVAL or 60), int(DEFAULT_ANNOUNCE_INTERVAL or 1)),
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
        "last_announcement_id",
        "last_announce_msg_id",
        "last_announce_at",
    }
    if field not in allowed:
        raise ValueError(f"Unsupported field: {field}")
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(f"UPDATE groups SET {field} = ? WHERE chat_id = ?", (value, chat_id))
        if field == "last_announce_msg_id":
            await db.execute(
                "UPDATE groups SET last_announcement_id = ? WHERE chat_id = ?",
                (value, chat_id),
            )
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


async def protect_message(chat_id: int, message_id: int) -> None:
    """Mark a broadcast/announcement message so Auto Clean NEVER deletes it."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO protected_messages (chat_id, message_id) VALUES (?, ?)",
            (chat_id, message_id),
        )
        await db.execute(
            "DELETE FROM tracked_messages WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        )
        await db.commit()


async def unprotect_message(chat_id: int, message_id: int) -> None:
    """Remove protection when a newer group broadcast replaces an older one."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "DELETE FROM protected_messages WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        )
        await db.commit()


async def is_message_protected(chat_id: int, message_id: int) -> bool:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "SELECT 1 FROM protected_messages WHERE chat_id = ? AND message_id = ? LIMIT 1",
            (chat_id, message_id),
        )
        return (await cur.fetchone()) is not None


async def track_message(chat_id: int, message_id: int, delay_minutes: int) -> None:
    if await is_message_protected(chat_id, message_id):
        return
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


async def _get_sqlite_user_ids() -> set[int]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute("SELECT user_id FROM users")
        rows = await cur.fetchall()
        return {int(r[0]) for r in rows if r and r[0]}


async def get_all_user_ids() -> list[int]:
    """Merge unique user IDs from BOTH local SQLite and old MongoDB members."""
    sqlite_ids = await _get_sqlite_user_ids()
    mongo_ids = await get_mongo_user_ids()
    return sorted(sqlite_ids | mongo_ids)


async def schedule_dm_farewell(chat_id: int, message_ids: list[int], delay_minutes: int = 10) -> None:
    run_after = int(time.time()) + max(1, delay_minutes) * 60
    ids_csv = ",".join(str(int(mid)) for mid in message_ids if mid)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "INSERT INTO dm_farewells (chat_id, delete_msg_ids, run_after) VALUES (?, ?, ?)",
            (chat_id, ids_csv, run_after),
        )
        await db.commit()


async def fetch_due_farewells(limit: int = 40) -> list[dict]:
    now = int(time.time())
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id, chat_id, delete_msg_ids FROM dm_farewells WHERE run_after <= ? LIMIT ?",
            (now, limit),
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def delete_farewell_ids(ids: list[int]) -> None:
    if not ids:
        return
    placeholders = ",".join("?" for _ in ids)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(f"DELETE FROM dm_farewells WHERE id IN ({placeholders})", ids)
        await db.commit()


async def get_stats() -> dict:
    sqlite_ids = await _get_sqlite_user_ids()
    mongo_ids = await get_mongo_user_ids()
    mongo_info = await get_mongo_info()
    total_unique = len(sqlite_ids | mongo_ids)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        g = await (await db.execute("SELECT COUNT(*) FROM groups")).fetchone()
        m = await (await db.execute("SELECT COUNT(*) FROM movies")).fetchone()
        q = await (await db.execute("SELECT COUNT(*) FROM tracked_messages")).fetchone()
        return {
            "users": total_unique,
            "sqlite_users": len(sqlite_ids),
            "mongo_users": len(mongo_ids),
            "mongo_connected": mongo_info["connected"],
            "mongo_source": f"{mongo_info['db']}.{mongo_info['collection']}" if mongo_info["connected"] else "",
            "groups": g[0] if g else 0,
            "movies": m[0] if m else 0,
            "queued_deletes": q[0] if q else 0,
        }
