import logging
import os
import time
from typing import Any
import aiosqlite

from config import (
    DATABASE_PATH,
    DEFAULT_ANNOUNCE_INTERVAL,
    DEFAULT_CLEAN_INTERVAL,
    MONGO_DB_NAME,
    MONGO_URI,
    MONGO_USERS_COLLECTION,
)

logger = logging.getLogger("versora.mongo")

_client: Any = None
_db: Any = None
_users_col: Any = None

_FALLBACK_COLLECTIONS = ("users", "user", "members", "col", "subscribers")
_ID_FIELDS = ("user_id", "id", "tg_id", "telegram_id", "chat_id", "_id")


def _extract_user_id(doc: dict) -> int | None:
    for field in _ID_FIELDS:
        val = doc.get(field)
        if val is None or isinstance(val, bool):
            continue
        if isinstance(val, int) and val > 0:
            return val
        if isinstance(val, str) and val.isdigit():
            parsed = int(val)
            if parsed > 0:
                return parsed
    return None


async def _pick_users_collection(db) -> Any:
    """Use MONGO_USERS_COLLECTION if populated, otherwise scan common Telegram bot collection names."""
    try:
        names = await db.list_collection_names()
    except Exception:
        return db[MONGO_USERS_COLLECTION]

    if MONGO_USERS_COLLECTION in names:
        col = db[MONGO_USERS_COLLECTION]
        try:
            if await col.estimated_document_count() > 0:
                return col
        except Exception:
            return col

    for candidate in _FALLBACK_COLLECTIONS:
        if candidate in names:
            col = db[candidate]
            try:
                if await col.estimated_document_count() > 0:
                    return col
            except Exception:
                continue

    return db[MONGO_USERS_COLLECTION]


async def init_mongo() -> bool:
    global _client, _db, _users_col
    if not MONGO_URI:
        logger.info("MONGO_URI not set — using local SQLite only.")
        return False

    try:
        from motor.motor_asyncio import AsyncIOMotorClient
    except ImportError:
        logger.warning("motor package missing — run: pip install motor dnspython")
        return False

    try:
        client = AsyncIOMotorClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        await client.admin.command("ping")

        db = None
        if MONGO_DB_NAME:
            db = client[MONGO_DB_NAME]
        else:
            try:
                db = client.get_default_database()
            except Exception:
                db = None

        if db is None:
            # Scan non-system databases to locate your existing users collection automatically
            all_dbs = await client.list_database_names()
            for name in all_dbs:
                if name in ("admin", "local", "config"):
                    continue
                candidate_db = client[name]
                cols = await candidate_db.list_collection_names()
                if MONGO_USERS_COLLECTION in cols or any(c in cols for c in _FALLBACK_COLLECTIONS):
                    db = candidate_db
                    break
            if db is None:
                db = client["versora"]

        col = await _pick_users_collection(db)
        _client = client
        _db = db
        _users_col = col
        try:
            est_count = await col.estimated_document_count()
        except Exception:
            est_count = 0
        logger.info("MongoDB connected: db=%s collection=%s (%d members)", db.name, col.name, est_count)
        return True
    except Exception as exc:
        logger.warning("MongoDB connection failed (falling back to SQLite): %s", exc)
        _client = None
        _db = None
        _users_col = None
        return False


def is_mongo_connected() -> bool:
    return _users_col is not None


async def get_mongo_info() -> dict:
    if _users_col is None or _db is None:
        return {"connected": False, "db": "", "collection": ""}
    return {"connected": True, "db": _db.name, "collection": _users_col.name}


async def upsert_mongo_user(user_id: int, first_name: str, username: str | None) -> None:
    if _users_col is None:
        return
    try:
        uid = int(user_id)
        now = int(time.time())
        existing = await _users_col.find_one(
            {"$or": [{"user_id": uid}, {"id": uid}, {"_id": uid}, {"tg_id": uid}]},
            {"_id": 1},
        )
        if existing:
            await _users_col.update_one(
                {"_id": existing["_id"]},
                {
                    "$set": {
                        "first_name": first_name or "",
                        "username": username or "",
                        "last_seen": now,
                    }
                },
            )
        else:
            await _users_col.insert_one(
                {
                    "user_id": uid,
                    "first_name": first_name or "",
                    "username": username or "",
                    "joined_at": now,
                    "last_seen": now,
                }
            )
    except Exception as exc:
        logger.debug("Mongo upsert skipped for %s: %s", user_id, exc)


async def get_mongo_user_ids() -> set[int]:
    if _users_col is None:
        return set()
    ids: set[int] = set()
    projection = {field: 1 for field in _ID_FIELDS}
    try:
        cursor = _users_col.find({}, projection)
        async for doc in cursor:
            uid = _extract_user_id(doc)
            if uid:
                ids.add(uid)
    except Exception as exc:
        logger.warning("Mongo read users failed: %s", exc)
    return ids


async def close_mongo() -> None:
    global _client, _db, _users_col
    if _client is not None:
        try:
            _client.close()
        except Exception:
            pass
    _client = None
    _db = None
    _users_col = None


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
