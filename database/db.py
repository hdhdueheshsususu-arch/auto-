import asyncio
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
_groups_col: Any = None
_watchlists_col: Any = None
_nextwatch_col: Any = None
_protected_col: Any = None
_settings_col: Any = None
_posted_updates_col: Any = None
_verification_history_col: Any = None
_released_registry_col: Any = None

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
    global _client, _db, _users_col, _groups_col, _watchlists_col, _nextwatch_col, _protected_col, _settings_col, _posted_updates_col, _verification_history_col, _released_registry_col
    if not MONGO_URI:
        logger.info("MONGO_URI not set — using local SQLite only.")
        return False

    try:
        from motor.motor_asyncio import AsyncIOMotorClient
    except ImportError:
        logger.warning("motor package missing — run: pip install motor dnspython certifi")
        return False

    client_kwargs: dict[str, Any] = {
        "serverSelectionTimeoutMS": 20000,
        "connectTimeoutMS": 20000,
        "socketTimeoutMS": 20000,
        "retryWrites": True,
    }
    try:
        import certifi
        client_kwargs["tlsCAFile"] = certifi.where()
    except ImportError:
        pass

    client = None
    last_exc: Exception | None = None
    for attempt in (1, 2):
        try:
            client = AsyncIOMotorClient(MONGO_URI, **client_kwargs)
            await client.admin.command("ping")
            last_exc = None
            break
        except Exception as exc:
            last_exc = exc
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
                client = None
            if attempt == 1:
                logger.warning("MongoDB ping attempt 1 timed out — retrying in 3s...")
                await asyncio.sleep(3)

    if last_exc is not None or client is None:
        logger.warning(
            "MongoDB connection failed (falling back to SQLite): %s — "
            "Check Atlas Cluster status (Resume if Paused) and Network Access 0.0.0.0/0 Active.",
            last_exc,
        )
        _client = None
        _db = None
        _users_col = None
        _groups_col = None
        _watchlists_col = None
        _nextwatch_col = None
        _protected_col = None
        _settings_col = None
        _posted_updates_col = None
        _verification_history_col = None
        _released_registry_col = None
        return False

    try:

        db = None
        if MONGO_DB_NAME:
            db = client[MONGO_DB_NAME]
        else:
            try:
                db = client.get_default_database()
            except Exception:
                db = None

        if db is None:
            # Scan ALL non-system databases to pick the populated users collection automatically
            best_db = None
            best_count = -1
            all_dbs = await client.list_database_names()
            for name in all_dbs:
                if name in ("admin", "local", "config"):
                    continue
                candidate_db = client[name]
                cols = await candidate_db.list_collection_names()
                for c in cols:
                    if c == MONGO_USERS_COLLECTION or c in _FALLBACK_COLLECTIONS:
                        try:
                            cnt = await candidate_db[c].estimated_document_count()
                        except Exception:
                            cnt = 0
                        if cnt > best_count:
                            best_count = cnt
                            best_db = candidate_db
            db = best_db if best_db is not None else client["versora"]

        col = await _pick_users_collection(db)
        _client = client
        _db = db
        _users_col = col
        _groups_col = db["groups"]
        _watchlists_col = db["watchlists"]
        _nextwatch_col = db["nextwatch"]
        _protected_col = db["protected_messages"]
        _settings_col = db["bot_settings"]
        _posted_updates_col = db["posted_updates"]
        _verification_history_col = db["verification_history"]
        _released_registry_col = db["released_registry"]
        try:
            est_count = await col.estimated_document_count()
        except Exception:
            est_count = 0
        await _restore_groups_from_mongo()
        await _restore_watchlists_from_mongo()
        await _restore_nextwatch_from_mongo()
        await _restore_protected_from_mongo()
        await _restore_settings_from_mongo()
        await _restore_posted_updates_from_mongo()
        try:
            grp_count = await _groups_col.estimated_document_count()
        except Exception:
            grp_count = 0
        logger.info(
            "MongoDB connected: db=%s collection=%s (%d members, %d groups)",
            db.name,
            col.name,
            est_count,
            grp_count,
        )
        if est_count == 0:
            summary = await list_mongo_collections()
            if summary:
                logger.info("MongoDB collections found: %s", ", ".join(summary))
        return True
    except Exception as exc:
        logger.warning("MongoDB connection failed (falling back to SQLite): %s", exc)
        _client = None
        _db = None
        _users_col = None
        _groups_col = None
        _watchlists_col = None
        _nextwatch_col = None
        _protected_col = None
        _settings_col = None
        _posted_updates_col = None
        _verification_history_col = None
        _released_registry_col = None
        return False


async def _restore_groups_from_mongo() -> None:
    """Restore saved groups and their settings from MongoDB into local SQLite on startup."""
    if _groups_col is None:
        return
    try:
        rows = []
        async for doc in _groups_col.find({}):
            cid = doc.get("chat_id")
            if not cid:
                continue
            rows.append(
                (
                    int(cid),
                    str(doc.get("title") or "Group"),
                    int(doc.get("clean_enabled") or 0),
                    int(doc.get("clean_interval") or DEFAULT_CLEAN_INTERVAL or 60),
                    int(doc.get("announce_enabled") or 0),
                    int(doc.get("announce_interval") or DEFAULT_ANNOUNCE_INTERVAL or 1),
                    str(doc.get("announce_text") or ""),
                    int(doc.get("delete_prev_announce") or 0),
                    int(doc.get("last_announce_msg_id") or 0),
                    int(doc.get("last_announce_at") or 0),
                    int(doc.get("instant_delete_enabled") or 0),
                    max(1, int(doc.get("instant_delete_seconds") or 2)),
                    int(doc.get("instant_delete_all") or 0),
                )
            )
        if rows:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                await db.executemany(
                    """
                    INSERT OR IGNORE INTO groups (
                        chat_id, title, clean_enabled, clean_interval,
                        announce_enabled, announce_interval, announce_text,
                        delete_prev_announce, last_announce_msg_id, last_announce_at,
                        instant_delete_enabled, instant_delete_seconds, instant_delete_all
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                await db.commit()
    except Exception as exc:
        logger.debug("Restore groups from Mongo skipped: %s", exc)


async def _sync_group_to_mongo(group: dict) -> None:
    if _groups_col is None or not group.get("chat_id"):
        return
    try:
        payload = dict(group)
        payload.pop("_id", None)
        await _groups_col.update_one(
            {"chat_id": int(group["chat_id"])},
            {"$set": payload},
            upsert=True,
        )
    except Exception as exc:
        logger.debug("Sync group to Mongo skipped: %s", exc)


async def list_mongo_collections() -> list[str]:
    if _client is None:
        return []
    out: list[str] = []
    try:
        all_dbs = await _client.list_database_names()
        for name in all_dbs:
            if name in ("admin", "local", "config"):
                continue
            cdb = _client[name]
            for cname in await cdb.list_collection_names():
                try:
                    cnt = await cdb[cname].estimated_document_count()
                except Exception:
                    cnt = 0
                out.append(f"{name}.{cname} ({cnt})")
    except Exception as exc:
        logger.debug("list_mongo_collections error: %s", exc)
    return out


async def import_user_ids_bulk(user_ids: list[int]) -> int:
    """Save a batch of old Telegram user IDs permanently into SQLite AND MongoDB."""
    clean_ids = sorted({int(uid) for uid in user_ids if int(uid) > 0})
    if not clean_ids:
        return 0
    now = int(time.time())
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.executemany(
            """
            INSERT OR IGNORE INTO users (user_id, first_name, username, joined_at)
            VALUES (?, '', '', ?)
            """,
            [(uid, now) for uid in clean_ids],
        )
        await db.commit()
    if _users_col is not None:
        for uid in clean_ids:
            await upsert_mongo_user(uid, "", "")
    return len(clean_ids)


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


_USER_COL_KEYWORDS = ("user", "member", "sub", "client", "col")


async def _read_ids_from_col(col, projection: dict) -> set[int]:
    ids: set[int] = set()
    try:
        cursor = col.find({}, projection)
        async for doc in cursor:
            uid = _extract_user_id(doc)
            if uid:
                ids.add(uid)
    except Exception as exc:
        logger.debug("Mongo read skip on %s: %s", getattr(col, "name", "?"), exc)
    return ids


async def get_mongo_user_ids() -> set[int]:
    """Merge unique user IDs from the active users collection AND any old user/member collections in the cluster."""
    if _users_col is None:
        return set()
    projection = {field: 1 for field in _ID_FIELDS}
    ids = await _read_ids_from_col(_users_col, projection)

    if _client is not None and not MONGO_DB_NAME:
        try:
            active_db = _db.name if _db is not None else ""
            active_col = _users_col.name
            for db_name in await _client.list_database_names():
                if db_name in ("admin", "local", "config"):
                    continue
                cdb = _client[db_name]
                for cname in await cdb.list_collection_names():
                    if db_name == active_db and cname == active_col:
                        continue
                    low = cname.lower()
                    if cname == MONGO_USERS_COLLECTION or any(k in low for k in _USER_COL_KEYWORDS):
                        ids |= await _read_ids_from_col(cdb[cname], projection)
        except Exception as exc:
            logger.debug("Mongo cluster merge skip: %s", exc)
    return ids


async def close_mongo() -> None:
    global _client, _db, _users_col, _groups_col, _watchlists_col, _nextwatch_col, _protected_col, _settings_col, _posted_updates_col, _verification_history_col, _released_registry_col
    if _client is not None:
        try:
            _client.close()
        except Exception:
            pass
    _client = None
    _db = None
    _users_col = None
    _groups_col = None
    _watchlists_col = None
    _nextwatch_col = None
    _protected_col = None
    _settings_col = None
    _posted_updates_col = None
    _verification_history_col = None
    _released_registry_col = None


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
                last_announce_at INTEGER DEFAULT 0,
                instant_delete_enabled INTEGER DEFAULT 0,
                instant_delete_seconds INTEGER DEFAULT 2,
                instant_delete_all INTEGER DEFAULT 0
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

        # Cached movie lookups for compact <=64-byte Telegram callback_data
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS movie_cache (
                movie_key TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                year TEXT,
                genre TEXT,
                plot TEXT,
                poster TEXT,
                imdb_id TEXT,
                lb_url TEXT,
                updated_at INTEGER
            )
            """
        )

        # User personal Watched / Watchlist (synced permanently to MongoDB watchlists)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS watchlists (
                user_id INTEGER NOT NULL,
                movie_key TEXT NOT NULL,
                title TEXT NOT NULL,
                year TEXT,
                genre TEXT,
                plot TEXT,
                poster TEXT,
                imdb_id TEXT,
                lb_url TEXT,
                stars INTEGER NOT NULL,
                rated_at INTEGER NOT NULL,
                PRIMARY KEY (user_id, movie_key)
            )
            """
        )

        # User personal Next Watch / Watch Later queue (synced permanently to MongoDB nextwatch)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS nextwatch (
                user_id INTEGER NOT NULL,
                movie_key TEXT NOT NULL,
                title TEXT NOT NULL,
                year TEXT,
                genre TEXT,
                plot TEXT,
                poster TEXT,
                imdb_id TEXT,
                lb_url TEXT,
                added_at INTEGER NOT NULL,
                PRIMARY KEY (user_id, movie_key)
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
                "instant_delete_enabled": "INTEGER DEFAULT 0",
                "instant_delete_seconds": "INTEGER DEFAULT 2",
                "instant_delete_all": "INTEGER DEFAULT 0",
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

        # Persistent bot key-value settings (updates channel, autopost toggle, monthly tracker)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )

        # Deduplicated OTT & movie release updates posted to the updates channel
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS posted_updates (
                update_key TEXT PRIMARY KEY,
                category TEXT,
                title TEXT,
                platform TEXT DEFAULT '',
                release_date TEXT DEFAULT '',
                url TEXT DEFAULT '',
                poster TEXT DEFAULT '',
                overview TEXT DEFAULT '',
                imdb_id TEXT DEFAULT '',
                lb_url TEXT DEFAULT '',
                year TEXT DEFAULT '',
                rating TEXT DEFAULT '',
                languages TEXT DEFAULT '',
                og_language TEXT DEFAULT '',
                country_flag TEXT DEFAULT '',
                posted_at INTEGER NOT NULL
            )
            """
        )
        await _ensure_columns(
            db,
            "posted_updates",
            {
                "poster": "TEXT DEFAULT ''",
                "overview": "TEXT DEFAULT ''",
                "imdb_id": "TEXT DEFAULT ''",
                "lb_url": "TEXT DEFAULT ''",
                "year": "TEXT DEFAULT ''",
                "rating": "TEXT DEFAULT ''",
                "languages": "TEXT DEFAULT ''",
                "og_language": "TEXT DEFAULT ''",
                "country_flag": "TEXT DEFAULT ''",
            },
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_posted_updates_at ON posted_updates(posted_at)"
        )
        # Verification audit trail & held-update log (purely additive — never alters existing data)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                update_key TEXT,
                title TEXT,
                category TEXT,
                decision TEXT,
                reason TEXT,
                source_name TEXT DEFAULT '',
                url TEXT DEFAULT '',
                release_date TEXT DEFAULT '',
                lifecycle_status TEXT DEFAULT '',
                checked_at INTEGER NOT NULL
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_verification_history_at ON verification_history(checked_at)"
        )
        # Permanent registry of already-released / cancelled / shelved / completed items per domain
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS released_registry (
                entity_key TEXT NOT NULL,
                domain TEXT NOT NULL,
                title TEXT DEFAULT '',
                status TEXT NOT NULL,
                evidence_url TEXT DEFAULT '',
                recorded_at INTEGER NOT NULL,
                PRIMARY KEY (entity_key, domain)
            )
            """
        )
        # Tracks Telegram message IDs separately so monthly cleanup deletes ONLY regular bot news posts
        # while permanent posted_updates history remains untouched forever!
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS channel_posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                update_key TEXT DEFAULT '',
                post_kind TEXT NOT NULL DEFAULT 'regular',
                post_month TEXT NOT NULL,
                deleted_from_tg INTEGER NOT NULL DEFAULT 0,
                posted_at INTEGER NOT NULL
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_channel_posts_month ON channel_posts(post_month, post_kind, deleted_from_tg)"
        )
        # Verified ACTUALLY-RELEASED OTT movies per month (never upcoming, never theatrical-only!)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS monthly_ott_releases (
                entity_key TEXT NOT NULL,
                release_month TEXT NOT NULL,
                title TEXT NOT NULL,
                og_language TEXT DEFAULT '',
                ott_release_date TEXT DEFAULT '',
                platform TEXT NOT NULL,
                verified_status TEXT NOT NULL DEFAULT 'RELEASED',
                source_name TEXT DEFAULT '',
                evidence_url TEXT DEFAULT '',
                recorded_at INTEGER NOT NULL,
                PRIMARY KEY (entity_key, release_month)
            )
            """
        )
        # Permanent log of published & pinned monthly OTT reports (prevents duplicate reports)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS monthly_reports (
                report_month TEXT PRIMARY KEY,
                chat_id TEXT NOT NULL,
                message_id INTEGER NOT NULL,
                item_count INTEGER NOT NULL DEFAULT 0,
                pinned INTEGER NOT NULL DEFAULT 0,
                posted_at INTEGER NOT NULL
            )
            """
        )
        # Audit log of automatic monthly Telegram cleanup runs
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS cleanup_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cleanup_month TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                attempted INTEGER NOT NULL DEFAULT 0,
                deleted_count INTEGER NOT NULL DEFAULT 0,
                failed_count INTEGER NOT NULL DEFAULT 0,
                run_at INTEGER NOT NULL
            )
            """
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
        group = dict(row) if row else {}
    if group:
        await _sync_group_to_mongo(group)
    return group


_GROUP_CACHE_VERSION: int = 0


def get_groups_cache_version() -> int:
    return _GROUP_CACHE_VERSION


def _bump_group_cache_version() -> None:
    global _GROUP_CACHE_VERSION
    _GROUP_CACHE_VERSION += 1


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
        "instant_delete_enabled",
        "instant_delete_seconds",
        "instant_delete_all",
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
    _bump_group_cache_version()
    if _groups_col is not None:
        try:
            await _groups_col.update_one(
                {"chat_id": int(chat_id)},
                {"$set": {field: value, "chat_id": int(chat_id)}},
                upsert=True,
            )
        except Exception:
            pass


async def set_all_groups_instant_delete(enabled: int, seconds: int = 2) -> int:
    """Enable or disable 2-second member auto-delete across ALL connected groups (Owner Panel)."""
    val = 1 if enabled else 0
    sec = max(1, min(60, int(seconds or 2)))
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "UPDATE groups SET instant_delete_enabled = ?, instant_delete_seconds = ?",
            (val, sec),
        )
        await db.commit()
        changed = cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else 0
    _bump_group_cache_version()
    if _groups_col is not None:
        try:
            await _groups_col.update_many(
                {},
                {"$set": {"instant_delete_enabled": val, "instant_delete_seconds": sec}},
            )
        except Exception as exc:
            logger.debug("Sync set_all_groups_instant_delete to Mongo skipped: %s", exc)
    return changed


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
    _bump_group_cache_version()
    if _groups_col is not None:
        try:
            await _groups_col.delete_one({"chat_id": int(chat_id)})
        except Exception:
            pass


async def get_all_groups() -> list[dict]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM groups ORDER BY title COLLATE NOCASE ASC")
        rows = await cur.fetchall()
        return [dict(r) for r in rows]


async def _restore_protected_from_mongo() -> None:
    """Restore protected broadcast message IDs from MongoDB so /clean never deletes broadcasts."""
    if _protected_col is None:
        return
    try:
        rows = []
        async for doc in _protected_col.find({}):
            cid = doc.get("chat_id")
            mid = doc.get("message_id")
            if cid and mid:
                rows.append((int(cid), int(mid)))
        if rows:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                await db.executemany(
                    "INSERT OR IGNORE INTO protected_messages (chat_id, message_id) VALUES (?, ?)",
                    rows,
                )
                await db.commit()
    except Exception as exc:
        logger.debug("Restore protected_messages from Mongo skipped: %s", exc)


async def protect_message(chat_id: int, message_id: int) -> None:
    """Mark a broadcast/announcement message so Auto Clean and DM /clean NEVER delete it."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO protected_messages (chat_id, message_id) VALUES (?, ?)",
            (int(chat_id), int(message_id)),
        )
        await db.execute(
            "DELETE FROM tracked_messages WHERE chat_id = ? AND message_id = ?",
            (int(chat_id), int(message_id)),
        )
        await db.commit()
    if _protected_col is not None:
        try:
            await _protected_col.update_one(
                {"chat_id": int(chat_id), "message_id": int(message_id)},
                {"$set": {"chat_id": int(chat_id), "message_id": int(message_id)}},
                upsert=True,
            )
        except Exception:
            pass


async def unprotect_message(chat_id: int, message_id: int) -> None:
    """Remove protection when a newer group broadcast replaces an older one."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "DELETE FROM protected_messages WHERE chat_id = ? AND message_id = ?",
            (int(chat_id), int(message_id)),
        )
        await db.commit()
    if _protected_col is not None:
        try:
            await _protected_col.delete_one({"chat_id": int(chat_id), "message_id": int(message_id)})
        except Exception:
            pass


async def is_message_protected(chat_id: int, message_id: int) -> bool:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "SELECT 1 FROM protected_messages WHERE chat_id = ? AND message_id = ? LIMIT 1",
            (int(chat_id), int(message_id)),
        )
        return (await cur.fetchone()) is not None


async def get_protected_message_ids(chat_id: int) -> set[int]:
    """Return every protected broadcast message_id for a chat (never deleted by /clean)."""
    ids: set[int] = set()
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "SELECT message_id FROM protected_messages WHERE chat_id = ?",
            (int(chat_id),),
        )
        for row in await cur.fetchall():
            if row and row[0]:
                ids.add(int(row[0]))
    return ids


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


async def _restore_watchlists_from_mongo() -> None:
    """Restore users' starred Watchlist entries from MongoDB on startup."""
    if _watchlists_col is None:
        return
    try:
        rows = []
        async for doc in _watchlists_col.find({}):
            uid = doc.get("user_id")
            mkey = doc.get("movie_key")
            title = doc.get("title")
            stars = doc.get("stars")
            if not uid or not mkey or not title:
                continue
            rows.append(
                (
                    int(uid),
                    str(mkey),
                    str(title),
                    str(doc.get("year") or "N/A"),
                    str(doc.get("genre") or "Film"),
                    str(doc.get("plot") or ""),
                    str(doc.get("poster") or ""),
                    str(doc.get("imdb_id") or ""),
                    str(doc.get("lb_url") or ""),
                    max(1, min(4, int(stars or 1))),
                    int(doc.get("rated_at") or int(time.time())),
                )
            )
        if rows:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                await db.executemany(
                    """
                    INSERT OR REPLACE INTO watchlists (
                        user_id, movie_key, title, year, genre, plot, poster,
                        imdb_id, lb_url, stars, rated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                await db.commit()
    except Exception as exc:
        logger.debug("Restore watchlists from Mongo skipped: %s", exc)


async def cache_movie(movie: dict) -> str:
    """Cache searched movie metadata so star-button callback_data stays tiny (< 24 bytes)."""
    import hashlib

    raw_id = str(movie.get("imdb_id") or "").strip()
    if raw_id.startswith("tt"):
        movie_key = raw_id
    else:
        sig = f"{movie.get('title', '')}|{movie.get('year', '')}".lower().encode("utf-8", "ignore")
        movie_key = "m_" + hashlib.md5(sig).hexdigest()[:10]

    lb_url = str(movie.get("lb_url") or "").strip()
    if not lb_url:
        if raw_id.startswith("tt"):
            lb_url = f"https://letterboxd.com/imdb/{raw_id}/"
        else:
            from urllib.parse import quote
            lb_url = f"https://letterboxd.com/search/{quote(str(movie.get('title') or ''))}/"

    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO movie_cache (
                movie_key, title, year, genre, plot, poster, imdb_id, lb_url, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                movie_key,
                str(movie.get("title") or "Movie"),
                str(movie.get("year") or "N/A"),
                str(movie.get("genre") or "Film"),
                str(movie.get("plot") or ""),
                str(movie.get("poster") or ""),
                raw_id,
                lb_url,
                int(time.time()),
            ),
        )
        await db.commit()
    return movie_key


async def get_cached_movie(movie_key: str) -> dict | None:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM movie_cache WHERE movie_key = ?", (movie_key,))
        row = await cur.fetchone()
        if row:
            return dict(row)
        # Fallback: maybe already saved in watchlists table
        cur2 = await db.execute("SELECT * FROM watchlists WHERE movie_key = ? LIMIT 1", (movie_key,))
        row2 = await cur2.fetchone()
        return dict(row2) if row2 else None


async def get_user_movie_rating(user_id: int, movie_key: str) -> int:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "SELECT stars FROM watchlists WHERE user_id = ? AND movie_key = ?",
            (int(user_id), str(movie_key)),
        )
        row = await cur.fetchone()
        return int(row[0]) if row else 0


async def save_watchlist_entry(user_id: int, movie: dict, stars: int) -> int:
    """Save or update a movie in the user's Watched / Watchlist (SQLite + MongoDB)."""
    stars_clamped = max(1, min(4, int(stars)))
    movie_key = str(movie.get("movie_key") or "").strip()
    if not movie_key:
        movie_key = await cache_movie(movie)
    now = int(time.time())
    payload = {
        "user_id": int(user_id),
        "movie_key": movie_key,
        "title": str(movie.get("title") or "Movie"),
        "year": str(movie.get("year") or "N/A"),
        "genre": str(movie.get("genre") or "Film"),
        "plot": str(movie.get("plot") or ""),
        "poster": str(movie.get("poster") or ""),
        "imdb_id": str(movie.get("imdb_id") or ""),
        "lb_url": str(movie.get("lb_url") or ""),
        "stars": stars_clamped,
        "rated_at": now,
    }

    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO watchlists (
                user_id, movie_key, title, year, genre, plot, poster,
                imdb_id, lb_url, stars, rated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["user_id"],
                payload["movie_key"],
                payload["title"],
                payload["year"],
                payload["genre"],
                payload["plot"],
                payload["poster"],
                payload["imdb_id"],
                payload["lb_url"],
                payload["stars"],
                payload["rated_at"],
            ),
        )
        await db.commit()
        cur = await db.execute("SELECT COUNT(*) FROM watchlists WHERE user_id = ?", (int(user_id),))
        row = await cur.fetchone()
        total = int(row[0]) if row else 1

    if _watchlists_col is not None:
        try:
            await _watchlists_col.update_one(
                {"user_id": payload["user_id"], "movie_key": payload["movie_key"]},
                {"$set": payload},
                upsert=True,
            )
        except Exception as exc:
            logger.debug("Sync watchlist to Mongo skipped: %s", exc)

    return total


async def get_user_watchlist(user_id: int) -> list[dict]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM watchlists WHERE user_id = ? ORDER BY rated_at DESC",
            (int(user_id),),
        )
        rows = [dict(r) for r in await cur.fetchall()]
    if rows:
        return rows
    # If SQLite was wiped on redeploy, pull live from MongoDB
    if _watchlists_col is not None:
        try:
            docs = []
            async for doc in _watchlists_col.find({"user_id": int(user_id)}).sort("rated_at", -1):
                doc.pop("_id", None)
                docs.append(doc)
            if docs:
                return docs
        except Exception as exc:
            logger.debug("Fetch watchlist from Mongo skipped: %s", exc)
    return []


async def _restore_nextwatch_from_mongo() -> None:
    """Restore users' Watch Later (/nextwatch) queues from MongoDB on startup."""
    if _nextwatch_col is None:
        return
    try:
        rows = []
        async for doc in _nextwatch_col.find({}):
            uid = doc.get("user_id")
            mkey = doc.get("movie_key")
            title = doc.get("title")
            if not uid or not mkey or not title:
                continue
            rows.append(
                (
                    int(uid),
                    str(mkey),
                    str(title),
                    str(doc.get("year") or "N/A"),
                    str(doc.get("genre") or "Film"),
                    str(doc.get("plot") or ""),
                    str(doc.get("poster") or ""),
                    str(doc.get("imdb_id") or ""),
                    str(doc.get("lb_url") or ""),
                    int(doc.get("added_at") or int(time.time())),
                )
            )
        if rows:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                await db.executemany(
                    """
                    INSERT OR REPLACE INTO nextwatch (
                        user_id, movie_key, title, year, genre, plot, poster,
                        imdb_id, lb_url, added_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                await db.commit()
    except Exception as exc:
        logger.debug("Restore nextwatch from Mongo skipped: %s", exc)


async def is_in_nextwatch(user_id: int, movie_key: str) -> bool:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute(
            "SELECT 1 FROM nextwatch WHERE user_id = ? AND movie_key = ?",
            (int(user_id), str(movie_key)),
        )
        return (await cur.fetchone()) is not None


async def toggle_nextwatch_entry(user_id: int, movie: dict) -> tuple[bool, int]:
    """Toggle a movie inside the user's Watch Later (/nextwatch) list. Returns (is_saved_now, total_count)."""
    movie_key = str(movie.get("movie_key") or "").strip()
    if not movie_key:
        movie_key = await cache_movie(movie)

    already = await is_in_nextwatch(user_id, movie_key)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        if already:
            await db.execute(
                "DELETE FROM nextwatch WHERE user_id = ? AND movie_key = ?",
                (int(user_id), movie_key),
            )
            saved_now = False
        else:
            now = int(time.time())
            payload = {
                "user_id": int(user_id),
                "movie_key": movie_key,
                "title": str(movie.get("title") or "Movie"),
                "year": str(movie.get("year") or "N/A"),
                "genre": str(movie.get("genre") or "Film"),
                "plot": str(movie.get("plot") or ""),
                "poster": str(movie.get("poster") or ""),
                "imdb_id": str(movie.get("imdb_id") or ""),
                "lb_url": str(movie.get("lb_url") or ""),
                "added_at": now,
            }
            await db.execute(
                """
                INSERT OR REPLACE INTO nextwatch (
                    user_id, movie_key, title, year, genre, plot, poster,
                    imdb_id, lb_url, added_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["user_id"],
                    payload["movie_key"],
                    payload["title"],
                    payload["year"],
                    payload["genre"],
                    payload["plot"],
                    payload["poster"],
                    payload["imdb_id"],
                    payload["lb_url"],
                    payload["added_at"],
                ),
            )
            saved_now = True
        await db.commit()
        cur = await db.execute("SELECT COUNT(*) FROM nextwatch WHERE user_id = ?", (int(user_id),))
        row = await cur.fetchone()
        total = int(row[0]) if row else 0

    if _nextwatch_col is not None:
        try:
            if saved_now:
                await _nextwatch_col.update_one(
                    {"user_id": int(user_id), "movie_key": movie_key},
                    {"$set": payload},
                    upsert=True,
                )
            else:
                await _nextwatch_col.delete_one({"user_id": int(user_id), "movie_key": movie_key})
        except Exception as exc:
            logger.debug("Sync nextwatch to Mongo skipped: %s", exc)

    return saved_now, total


async def get_user_nextwatch(user_id: int) -> list[dict]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM nextwatch WHERE user_id = ? ORDER BY added_at DESC",
            (int(user_id),),
        )
        rows = [dict(r) for r in await cur.fetchall()]
    if rows:
        return rows
    if _nextwatch_col is not None:
        try:
            docs = []
            async for doc in _nextwatch_col.find({"user_id": int(user_id)}).sort("added_at", -1):
                doc.pop("_id", None)
                docs.append(doc)
            if docs:
                return docs
        except Exception as exc:
            logger.debug("Fetch nextwatch from Mongo skipped: %s", exc)
    return []


def get_cinema_rank(watched_count: int) -> str:
    n = int(watched_count or 0)
    if n >= 25:
        return "Versora Legend"
    if n >= 12:
        return "Master Critic"
    if n >= 6:
        return "Cinephile"
    if n >= 3:
        return "Film Lover"
    if n >= 1:
        return "Movie Fan"
    return "New Member"


async def get_user_cinema_stats(user_id: int) -> dict:
    """Live stats for the personalized /start hub & animated Cinema Passport card."""
    uid = int(user_id)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur_w = await db.execute(
            "SELECT COUNT(*), AVG(stars) FROM watchlists WHERE user_id = ?",
            (uid,),
        )
        rw = await cur_w.fetchone()
        watched = int(rw[0] or 0) if rw else 0
        avg_stars = round(float(rw[1] or 0.0), 1) if rw and rw[1] is not None else 0.0

        cur_n = await db.execute("SELECT COUNT(*) FROM nextwatch WHERE user_id = ?", (uid,))
        rn = await cur_n.fetchone()
        queued = int(rn[0] or 0) if rn else 0

        cur_top = await db.execute(
            "SELECT title, year, stars FROM watchlists WHERE user_id = ? ORDER BY stars DESC, rated_at DESC LIMIT 1",
            (uid,),
        )
        rt = await cur_top.fetchone()
        fav_title = str(rt[0]) if rt else ""
        fav_year = str(rt[1]) if rt and rt[1] else ""
        fav_stars = int(rt[2]) if rt else 0

    return {
        "watched": watched,
        "queued": queued,
        "avg_stars": avg_stars,
        "rank": get_cinema_rank(watched),
        "fav_title": fav_title,
        "fav_year": fav_year,
        "fav_stars": fav_stars,
    }


async def get_top_cinephiles(limit: int = 10) -> list[dict]:
    """Top members ranked by total movies rated in /watchlist."""
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT w.user_id,
                   COUNT(*) AS watched_count,
                   ROUND(AVG(w.stars), 1) AS avg_stars,
                   COALESCE(NULLIF(u.first_name, ''), NULLIF(u.username, ''), 'Member') AS display_name,
                   COALESCE(u.username, '') AS username
            FROM watchlists w
            LEFT JOIN users u ON u.user_id = w.user_id
            GROUP BY w.user_id
            ORDER BY watched_count DESC, avg_stars DESC
            LIMIT ?
            """,
            (max(1, min(25, int(limit))),),
        )
        rows = [dict(r) for r in await cur.fetchall()]
    for r in rows:
        r["rank"] = get_cinema_rank(int(r.get("watched_count") or 0))
    return rows


async def _restore_settings_from_mongo() -> None:
    if _settings_col is None:
        return
    try:
        rows = []
        async for doc in _settings_col.find({}):
            k = str(doc.get("key") or "").strip()
            if not k:
                continue
            rows.append((k, str(doc.get("value") if doc.get("value") is not None else "")))
        if rows:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                await db.executemany(
                    "INSERT INTO bot_settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    rows,
                )
                await db.commit()
    except Exception as exc:
        logger.debug("Mongo settings restore skip: %s", exc)


async def _restore_posted_updates_from_mongo() -> None:
    if _posted_updates_col is None:
        return
    try:
        rows = []
        async for doc in _posted_updates_col.find({}).sort("posted_at", -1).limit(500):
            uk = str(doc.get("update_key") or "").strip()
            if not uk:
                continue
            rows.append((
                uk,
                str(doc.get("category") or "ott"),
                str(doc.get("title") or ""),
                str(doc.get("platform") or ""),
                str(doc.get("release_date") or ""),
                str(doc.get("url") or ""),
                str(doc.get("poster") or ""),
                str(doc.get("overview") or ""),
                str(doc.get("imdb_id") or ""),
                str(doc.get("lb_url") or ""),
                str(doc.get("year") or ""),
                str(doc.get("rating") or ""),
                str(doc.get("languages") or ""),
                str(doc.get("og_language") or ""),
                str(doc.get("country_flag") or ""),
                int(doc.get("posted_at") or 0),
            ))
        if rows:
            async with aiosqlite.connect(DATABASE_PATH) as db:
                await db.executemany(
                    "INSERT OR IGNORE INTO posted_updates "
                    "(update_key, category, title, platform, release_date, url, poster, overview, imdb_id, lb_url, year, rating, languages, og_language, country_flag, posted_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
                await db.commit()
    except Exception as exc:
        logger.debug("Mongo posted_updates restore skip: %s", exc)


async def get_bot_setting(key: str, default: str = "") -> str:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute("SELECT value FROM bot_settings WHERE key=?", (key,))
        row = await cur.fetchone()
    if row is None or row[0] is None:
        return default
    return str(row[0])


async def set_bot_setting(key: str, value: str) -> None:
    val = str(value)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "INSERT INTO bot_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, val),
        )
        await db.commit()
    if _settings_col is not None:
        try:
            await _settings_col.update_one(
                {"key": key},
                {"$set": {"key": key, "value": val, "updated_at": int(time.time())}},
                upsert=True,
            )
        except Exception as exc:
            logger.debug("Mongo settings sync skip: %s", exc)


async def is_update_posted(update_key: str) -> bool:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute("SELECT 1 FROM posted_updates WHERE update_key=?", (update_key,))
        return (await cur.fetchone()) is not None


async def count_all_posted_updates() -> int:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        cur = await db.execute("SELECT COUNT(*) FROM posted_updates")
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def mark_update_posted(
    update_key: str,
    category: str,
    title: str,
    platform: str = "",
    release_date: str = "",
    url: str = "",
    poster: str = "",
    overview: str = "",
    imdb_id: str = "",
    lb_url: str = "",
    year: str = "",
    rating: str = "",
    languages: str = "",
    og_language: str = "",
    country_flag: str = "",
) -> None:
    now = int(time.time())
    r_str = "" if rating is None else str(rating)
    async with aiosqlite.connect(DATABASE_PATH) as db:
        await db.execute(
            "INSERT INTO posted_updates "
            "(update_key, category, title, platform, release_date, url, poster, overview, imdb_id, lb_url, year, rating, languages, og_language, country_flag, posted_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(update_key) DO UPDATE SET "
            "title=excluded.title, platform=excluded.platform, release_date=excluded.release_date, "
            "url=excluded.url, poster=excluded.poster, overview=excluded.overview, "
            "imdb_id=excluded.imdb_id, lb_url=excluded.lb_url, year=excluded.year, rating=excluded.rating, "
            "languages=excluded.languages, og_language=excluded.og_language, country_flag=excluded.country_flag",
            (
                update_key,
                category,
                title[:200],
                platform[:80],
                release_date[:80],
                url[:500],
                poster[:500],
                overview[:900],
                imdb_id[:40],
                lb_url[:300],
                year[:16],
                r_str[:16],
                languages[:200],
                og_language[:60],
                country_flag[:60],
                now,
            ),
        )
        await db.commit()
    if _posted_updates_col is not None:
        try:
            await _posted_updates_col.update_one(
                {"update_key": update_key},
                {
                    "$set": {
                        "update_key": update_key,
                        "category": category,
                        "title": title[:200],
                        "platform": platform[:80],
                        "release_date": release_date[:80],
                        "url": url[:500],
                        "poster": poster[:500],
                        "overview": overview[:900],
                        "imdb_id": imdb_id[:40],
                        "lb_url": lb_url[:300],
                        "year": year[:16],
                        "rating": r_str[:16],
                        "languages": languages[:200],
                        "og_language": og_language[:60],
                        "country_flag": country_flag[:60],
                        "posted_at": now,
                    }
                },
                upsert=True,
            )
        except Exception as exc:
            logger.debug("Mongo posted_updates sync skip: %s", exc)


async def get_posted_update(update_key: str) -> dict | None:
    uk = (update_key or "").strip()
    if not uk:
        return None
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM posted_updates WHERE update_key=?", (uk,))
        row = await cur.fetchone()
    if row is not None:
        return dict(row)
    if _posted_updates_col is not None:
        try:
            doc = await _posted_updates_col.find_one({"update_key": uk})
            if doc:
                doc.pop("_id", None)
                return dict(doc)
        except Exception:
            pass
    return None


async def get_recent_posted_updates(limit: int = 12, since_ts: int = 0) -> list[dict]:
    async with aiosqlite.connect(DATABASE_PATH) as db:
        db.row_factory = aiosqlite.Row
        if since_ts > 0:
            cur = await db.execute(
                "SELECT * FROM posted_updates WHERE posted_at >= ? ORDER BY posted_at DESC LIMIT ?",
                (int(since_ts), max(1, min(100, int(limit)))),
            )
        else:
            cur = await db.execute(
                "SELECT * FROM posted_updates ORDER BY posted_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            )
        return [dict(r) for r in await cur.fetchall()]


async def record_verification_event(
    update_key: str,
    title: str,
    category: str,
    decision: str,
    reason: str,
    source_name: str = "",
    url: str = "",
    release_date: str = "",
    lifecycle_status: str = "",
) -> None:
    """Persist audit trail for posted, held, and rejected updates."""
    now = int(time.time())
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute(
                "INSERT INTO verification_history "
                "(update_key, title, category, decision, reason, source_name, url, release_date, lifecycle_status, checked_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(update_key or "")[:120],
                    str(title or "")[:200],
                    str(category or "")[:40],
                    str(decision or "")[:40],
                    str(reason or "")[:120],
                    str(source_name or "")[:100],
                    str(url or "")[:500],
                    str(release_date or "")[:80],
                    str(lifecycle_status or "")[:40],
                    now,
                ),
            )
            # Keep audit table compact (latest 3000 rows)
            await db.execute(
                "DELETE FROM verification_history WHERE id NOT IN ("
                "SELECT id FROM verification_history ORDER BY checked_at DESC LIMIT 3000)"
            )
            await db.commit()
    except Exception as exc:
        logger.debug("verification_history sqlite skip: %s", exc)
    if _verification_history_col is not None:
        try:
            await _verification_history_col.insert_one(
                {
                    "update_key": str(update_key or "")[:120],
                    "title": str(title or "")[:200],
                    "category": str(category or "")[:40],
                    "decision": str(decision or "")[:40],
                    "reason": str(reason or "")[:120],
                    "source_name": str(source_name or "")[:100],
                    "url": str(url or "")[:500],
                    "release_date": str(release_date or "")[:80],
                    "lifecycle_status": str(lifecycle_status or "")[:40],
                    "checked_at": now,
                }
            )
        except Exception as exc:
            logger.debug("verification_history mongo skip: %s", exc)


async def mark_entity_released(
    entity_key: str,
    domain: str,
    title: str = "",
    status: str = "RELEASED",
    evidence_url: str = "",
) -> None:
    """Remember permanently that an entity is already released/completed/cancelled in a domain."""
    ek = str(entity_key or "").strip().lower()[:120]
    dom = str(domain or "").strip().lower()[:40]
    if not ek or not dom:
        return
    now = int(time.time())
    st = str(status or "RELEASED").strip().upper()[:32]
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute(
                "INSERT INTO released_registry (entity_key, domain, title, status, evidence_url, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(entity_key, domain) DO UPDATE SET "
                "status=excluded.status, evidence_url=excluded.evidence_url, recorded_at=excluded.recorded_at",
                (ek, dom, str(title or "")[:200], st, str(evidence_url or "")[:500], now),
            )
            await db.commit()
    except Exception as exc:
        logger.debug("released_registry sqlite skip: %s", exc)
    if _released_registry_col is not None:
        try:
            await _released_registry_col.update_one(
                {"entity_key": ek, "domain": dom},
                {
                    "$set": {
                        "entity_key": ek,
                        "domain": dom,
                        "title": str(title or "")[:200],
                        "status": st,
                        "evidence_url": str(evidence_url or "")[:500],
                        "recorded_at": now,
                    }
                },
                upsert=True,
            )
        except Exception as exc:
            logger.debug("released_registry mongo skip: %s", exc)


async def is_entity_released(entity_key: str, domain: str) -> str:
    """Return stored terminal status ('RELEASED'/'CANCELLED'/etc.) if known, else ''."""
    ek = str(entity_key or "").strip().lower()[:120]
    dom = str(domain or "").strip().lower()[:40]
    if not ek or not dom:
        return ""
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            cur = await db.execute(
                "SELECT status FROM released_registry WHERE entity_key=? AND domain=?",
                (ek, dom),
            )
            row = await cur.fetchone()
            if row and row[0]:
                return str(row[0])
    except Exception:
        pass
    if _released_registry_col is not None:
        try:
            doc = await _released_registry_col.find_one({"entity_key": ek, "domain": dom})
            if doc and doc.get("status"):
                return str(doc["status"])
        except Exception:
            pass
    return ""


async def get_held_updates(limit: int = 25) -> list[dict]:
    """Return recently held updates (failed/conflicting verification) for inspection."""
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM verification_history WHERE decision='held' ORDER BY checked_at DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            )
            return [dict(r) for r in await cur.fetchall()]
    except Exception:
        return []


async def record_channel_post(
    chat_id: str | int,
    message_id: int,
    update_key: str,
    post_kind: str = "regular",
    post_month: str = "",
) -> None:
    """Track Telegram message ID separately from permanent posted_updates duplicate history."""
    if not message_id or message_id <= 0:
        return
    now = int(time.time())
    pm = (post_month or "").strip() or time.strftime("%Y-%m", time.gmtime(now))
    kind = "monthly_ott_report" if post_kind == "monthly_ott_report" else "regular"
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute(
                "INSERT INTO channel_posts (chat_id, message_id, update_key, post_kind, post_month, deleted_from_tg, posted_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?)",
                (str(chat_id), int(message_id), str(update_key or "")[:120], kind, pm[:7], now),
            )
            await db.commit()
    except Exception as exc:
        logger.debug("record_channel_post skip: %s", exc)


async def get_regular_posts_for_month(chat_id: str | int, post_month: str) -> list[dict]:
    """Return ONLY non-deleted regular news posts for a target month (never monthly reports or admin posts)."""
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT id, chat_id, message_id, update_key, post_month FROM channel_posts "
                "WHERE chat_id=? AND post_month=? AND post_kind='regular' AND deleted_from_tg=0 "
                "ORDER BY message_id ASC",
                (str(chat_id), str(post_month)[:7]),
            )
            return [dict(r) for r in await cur.fetchall()]
    except Exception:
        return []


async def get_old_regular_posts_before_month(chat_id: str | int, min_month: str) -> list[dict]:
    """Return ONLY non-deleted regular news posts strictly older than min_month (e.g. '2027-01').
    Preserves monthly reports, admin messages, and permanent posted_updates history."""
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT id, chat_id, message_id, update_key, post_month FROM channel_posts "
                "WHERE chat_id=? AND post_month<? AND post_kind='regular' AND deleted_from_tg=0 "
                "ORDER BY message_id ASC",
                (str(chat_id), str(min_month)[:7]),
            )
            return [dict(r) for r in await cur.fetchall()]
    except Exception:
        return []


async def mark_channel_post_deleted(row_id: int) -> None:
    """Mark a channel_posts row deleted from Telegram while keeping permanent posted_updates forever."""
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute("UPDATE channel_posts SET deleted_from_tg=1 WHERE id=?", (int(row_id),))
            await db.commit()
    except Exception as exc:
        logger.debug("mark_channel_post_deleted skip: %s", exc)


async def record_verified_ott_release(
    entity_key: str,
    release_month: str,
    title: str,
    platform: str,
    ott_release_date: str = "",
    og_language: str = "",
    source_name: str = "",
    evidence_url: str = "",
    verified_status: str = "RELEASED",
) -> None:
    """Record a verified ACTUALLY-RELEASED OTT movie for month-end OTT reporting."""
    ek = str(entity_key or "").strip().lower()[:120]
    rm = str(release_month or "").strip()[:7]
    plat = str(platform or "").strip()[:80]
    ttl = str(title or "").strip()[:180]
    if not ek or not rm or not plat or not ttl:
        return
    now = int(time.time())
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute(
                "INSERT INTO monthly_ott_releases "
                "(entity_key, release_month, title, og_language, ott_release_date, platform, verified_status, source_name, evidence_url, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(entity_key, release_month) DO UPDATE SET "
                "platform=excluded.platform, ott_release_date=excluded.ott_release_date, "
                "og_language=COALESCE(NULLIF(excluded.og_language, ''), monthly_ott_releases.og_language), "
                "source_name=excluded.source_name, evidence_url=excluded.evidence_url, recorded_at=excluded.recorded_at",
                (
                    ek, rm, ttl, str(og_language or "")[:60], str(ott_release_date or "")[:40],
                    plat, str(verified_status or "RELEASED")[:24], str(source_name or "")[:100],
                    str(evidence_url or "")[:500], now,
                ),
            )
            await db.commit()
    except Exception as exc:
        logger.debug("record_verified_ott_release skip: %s", exc)


async def get_verified_ott_releases_for_month(release_month: str) -> list[dict]:
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM monthly_ott_releases WHERE release_month=? ORDER BY ott_release_date ASC, title ASC",
                (str(release_month)[:7],),
            )
            return [dict(r) for r in await cur.fetchall()]
    except Exception:
        return []


async def save_monthly_report(
    report_month: str,
    chat_id: str | int,
    message_id: int,
    item_count: int,
    pinned: bool = False,
) -> None:
    now = int(time.time())
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute(
                "INSERT INTO monthly_reports (report_month, chat_id, message_id, item_count, pinned, posted_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(report_month) DO UPDATE SET "
                "chat_id=excluded.chat_id, message_id=excluded.message_id, item_count=excluded.item_count, "
                "pinned=excluded.pinned, posted_at=excluded.posted_at",
                (str(report_month)[:7], str(chat_id), int(message_id), int(item_count), 1 if pinned else 0, now),
            )
            await db.commit()
    except Exception as exc:
        logger.debug("save_monthly_report skip: %s", exc)


async def get_monthly_report(report_month: str) -> dict | None:
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM monthly_reports WHERE report_month=?", (str(report_month)[:7],))
            row = await cur.fetchone()
            return dict(row) if row is not None else None
    except Exception:
        return None


async def record_cleanup_log(
    cleanup_month: str,
    chat_id: str | int,
    attempted: int,
    deleted_count: int,
    failed_count: int,
) -> None:
    now = int(time.time())
    try:
        async with aiosqlite.connect(DATABASE_PATH) as db:
            await db.execute(
                "INSERT INTO cleanup_logs (cleanup_month, chat_id, attempted, deleted_count, failed_count, run_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (str(cleanup_month)[:7], str(chat_id), int(attempted), int(deleted_count), int(failed_count), now),
            )
            await db.commit()
    except Exception as exc:
        logger.debug("record_cleanup_log skip: %s", exc)
