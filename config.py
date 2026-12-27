import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OMDB_API_KEY = os.getenv("OMDB_API_KEY", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))

DEFAULT_CLEAN_INTERVAL = 60
DEFAULT_ANNOUNCE_INTERVAL = 60

DATABASE_PATH = "database/movie_bot.db"