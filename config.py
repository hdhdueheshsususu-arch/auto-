import os
from dotenv import load_dotenv

load_dotenv()


def _parse_int_env(name: str, default: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "multivoxbot").strip().lstrip("@")
OMDB_API_KEY = os.getenv("OMDB_API_KEY", "").strip()  # Optional: keyless IMDb works without this
OWNER_ID = _parse_int_env("OWNER_ID", 0)

# Animated banner shown on /start (use BANNER_FILE_ID after running /fileid for instant sending)
BANNER_FILE_ID = os.getenv("BANNER_FILE_ID", "").strip()
BANNER_PATH = os.getenv("BANNER_PATH", "assets/versora_banner.gif").strip()
THANKS_BANNER_PATH = os.getenv("THANKS_BANNER_PATH", "assets/versora_thanks.gif").strip()
THANKS_BANNER_FILE_ID = os.getenv("THANKS_BANNER_FILE_ID", "").strip()
BOT_DP_PATH = os.getenv("BOT_DP_PATH", "assets/versora_bot_dp.jpg").strip()

SURPRISE_CLEAN_MINUTES = _parse_int_env("SURPRISE_CLEAN_MINUTES", 10)
DEFAULT_CLEAN_INTERVAL = _parse_int_env("DEFAULT_CLEAN_INTERVAL", 60)       # minutes
DEFAULT_ANNOUNCE_INTERVAL = _parse_int_env("DEFAULT_ANNOUNCE_INTERVAL", 1)  # minutes (every 1 min)
SCHEDULER_TICK_SECONDS = _parse_int_env("SCHEDULER_TICK_SECONDS", 15)

FONT_STYLE = os.getenv("FONT_STYLE", "small_caps").strip()
BRAND_NAME = os.getenv("BRAND_NAME", "Versora").strip()
BRAND_SUBTITLE = os.getenv("BRAND_SUBTITLE", "All-in-One Group Management System").strip()

DATABASE_PATH = os.getenv("DATABASE_PATH", "database/movie_bot.db").strip()

# Optional MongoDB connection (syncs old members for /stats & /broadcast)
MONGO_URI = os.getenv("MONGO_URI", "").strip()
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "").strip()
MONGO_USERS_COLLECTION = os.getenv("MONGO_USERS_COLLECTION", "users").strip() or "users"

# Auto OTT & New Movie Releases Channel Updater (optional; also configurable live via /setchannel)
UPDATES_CHANNEL_ID = os.getenv("UPDATES_CHANNEL_ID", "").strip()
AUTO_POST_ENABLED = os.getenv("AUTO_POST_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")
AUTO_POST_INTERVAL_MINUTES = max(1, _parse_int_env("AUTO_POST_INTERVAL_MINUTES", 2))
# Optional free key from https://www.themoviedb.org/settings/api (enhances OTT watch providers & posters)
TMDB_API_KEY = os.getenv("TMDB_API_KEY", "").strip()
# Optional key from https://api.watchmode.com/ (adds Watchmode OTT streaming sources; never hardcode!)
WATCHMODE_API_KEY = os.getenv("WATCHMODE_API_KEY", "").strip()
