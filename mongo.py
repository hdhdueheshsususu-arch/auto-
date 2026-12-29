import logging
import time
from typing import Any

from config import MONGO_DB_NAME, MONGO_URI, MONGO_USERS_COLLECTION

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
        logger.info("MongoDB connected: db=%s collection=%s", db.name, col.name)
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
