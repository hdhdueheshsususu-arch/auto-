import asyncio
import calendar
import datetime
import hashlib
import io
import logging
import re
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from html import escape, unescape
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo

try:
    _IST_TZ = ZoneInfo("Asia/Kolkata")
except Exception:
    _IST_TZ = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def _ist_now() -> datetime.datetime:
    """Dynamic current timestamp in Asia/Kolkata (never hardcoded)."""
    return datetime.datetime.now(tz=_IST_TZ)


def _ist_today() -> datetime.date:
    """Dynamic current calendar date in Asia/Kolkata (never UTC or hardcoded)."""
    return _ist_now().date()


import aiohttp
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from config import (
    AUTO_POST_ENABLED,
    AUTO_POST_INTERVAL_MINUTES,
    BOT_USERNAME,
    BRAND_NAME,
    TMDB_API_KEY,
    UPDATES_CHANNEL_ID,
    WATCHMODE_API_KEY,
)
from database.db import (
    count_all_posted_updates,
    get_bot_setting,
    get_posted_update,
    get_recent_posted_updates,
    is_update_posted,
    mark_update_posted,
    set_bot_setting,
)
try:
    from database.db import (
        is_entity_released,
        mark_entity_released,
        record_verification_event,
    )
except ImportError:
    async def is_entity_released(entity_key: str, domain: str) -> str:  # type: ignore[misc]
        return ""

    async def mark_entity_released(entity_key: str, domain: str, title: str = "", status: str = "RELEASED", evidence_url: str = "") -> None:  # type: ignore[misc]
        return None

    async def record_verification_event(update_key: str, title: str, category: str, decision: str, reason: str, source_name: str = "", url: str = "", release_date: str = "", lifecycle_status: str = "") -> None:  # type: ignore[misc]
        return None
try:
    from database.db import (
        get_monthly_report,
        get_old_regular_posts_before_month,
        get_regular_posts_for_month,
        get_verified_ott_releases_for_month,
        mark_channel_post_deleted,
        record_channel_post,
        record_cleanup_log,
        record_verified_ott_release,
        save_monthly_report,
    )
except ImportError:
    async def record_channel_post(chat_id, message_id: int, update_key: str, post_kind: str = "regular", post_month: str = "") -> None:  # type: ignore[misc]
        return None

    async def get_regular_posts_for_month(chat_id, post_month: str) -> list[dict]:  # type: ignore[misc]
        return []

    async def get_old_regular_posts_before_month(chat_id, min_month: str) -> list[dict]:  # type: ignore[misc]
        return []

    async def mark_channel_post_deleted(row_id: int) -> None:  # type: ignore[misc]
        return None

    async def record_verified_ott_release(entity_key: str, release_month: str, title: str, platform: str, ott_release_date: str = "", og_language: str = "", source_name: str = "", evidence_url: str = "", verified_status: str = "RELEASED") -> None:  # type: ignore[misc]
        return None

    async def get_verified_ott_releases_for_month(release_month: str) -> list[dict]:  # type: ignore[misc]
        return []

    async def save_monthly_report(report_month: str, chat_id, message_id: int, item_count: int, pinned: bool = False) -> None:  # type: ignore[misc]
        return None

    async def get_monthly_report(report_month: str) -> dict | None:  # type: ignore[misc]
        return None

    async def record_cleanup_log(cleanup_month: str, chat_id, attempted: int, deleted_count: int, failed_count: int) -> None:  # type: ignore[misc]
        return None

# PERMANENT STRICT NEWS & RELEASE DATE CUTOFF:
# Accept ONLY updates & releases from 1 January 2027 (2027-01-01) onwards!
_MIN_NEWS_DATE = datetime.date(2027, 1, 1)
_MIN_RELEASE_DATE = datetime.date(2027, 1, 1)
from utils.fonts import DIVIDER, fmt
from utils.imdb import lookup_movie

logger = logging.getLogger("versora.releases")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, application/json;q=0.9, */*;q=0.8",
}

RSS_FEEDS: list[tuple[str, str]] = [
    (
        "ott",
        "https://news.google.com/rss/search?q=upcoming+OTT+release+date+OR+official+OTT+release+coming+soon+Netflix+OR+Prime+Video+OR+JioHotstar+OR+Hotstar+OR+SonyLIV+OR+ZEE5+OR+Aha+OR+Sun+NXT+OR+ManoramaMAX+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo+-PlayStation+-Steam&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "ott",
        "https://news.google.com/rss/search?q=OTT+rights+acquired+OR+OTT+release+date+pending+OR+OTT+release+postponed+Netflix+OR+Prime+Video+OR+JioHotstar+OR+SonyLIV+OR+ZEE5+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "ott",
        "https://news.google.com/rss/search?q=upcoming+streaming+release+date+movie+Netflix+OR+Max+OR+Apple+TV+OR+Hulu+OR+Prime+Video+OR+Disney+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo+-Steam&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "series",
        "https://news.google.com/rss/search?q=upcoming+web+series+OR+TV+series+OR+new+season+OR+season+announced+2027+OR+2028+OR+2029+Netflix+OR+Prime+Video+OR+Apple+TV+OR+HBO+OR+Max+OR+Disney+OR+JioHotstar+OR+K-drama+OR+anime+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "upcoming",
        "https://news.google.com/rss/search?q=upcoming+movie+release+date+announced+OR+newly+announced+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood+OR+Korean+OR+Anime+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo+-PlayStation+-Steam&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "upcoming",
        "https://news.google.com/rss/search?q=upcoming+movie+2027+OR+2028+OR+2029+OR+2030+announced+OR+release+date+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo+-PlayStation+-Steam&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "upcoming",
        "https://news.google.com/rss/search?q=upcoming+Korean+OR+Japanese+OR+Chinese+OR+French+OR+Spanish+OR+European+film+OR+movie+2027+OR+2028+OR+2029+release+date+OR+announced+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo+-Steam&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "postponed",
        "https://news.google.com/rss/search?q=movie+release+postponed+OR+delayed+OR+rescheduled+OR+pushed+back+2027+OR+2028+OR+2029+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "pending",
        "https://news.google.com/rss/search?q=movie+release+pending+OR+yet+to+release+OR+unreleased+OR+no+release+date+OR+censor+pending+2027+OR+2028+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+-game+-gaming+-GTA&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "production",
        "https://news.google.com/rss/search?q=upcoming+movie+in+production+OR+filming+now+OR+shooting+to+start+OR+next+schedule+OR+pre-production+OR+goes+on+floors+2027+OR+2028+-game+-gaming+-GTA&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "teaser",
        "https://news.google.com/rss/search?q=upcoming+movie+teaser+date+OR+teaser+launch+OR+first+look+launch+OR+teaser+postponed+2027+OR+2028+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Hollywood+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "trailer",
        "https://news.google.com/rss/search?q=upcoming+movie+trailer+date+OR+trailer+launch+OR+trailer+postponed+2027+OR+2028+Hollywood+OR+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "song",
        "https://news.google.com/rss/search?q=upcoming+movie+song+OR+first+single+release+date+OR+movie+music+album+announced+OR+film+soundtrack+2027+OR+2028+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "rumour",
        "https://news.google.com/rss/search?q=upcoming+movie+rumour+OR+rumor+OR+in+talks+OR+reportedly+OR+planning+to+2027+OR+2028+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Hollywood+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "director",
        "https://news.google.com/rss/search?q=director+next+movie+OR+next+film+teams+up+with+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+-game+-GTA&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "director",
        "https://news.google.com/rss/search?q=director+next+movie+OR+next+film+starring+OR+teams+up+with+Hollywood+OR+Korean+OR+upcoming+-game+-GTA+-PS5&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "director",
        "https://news.google.com/rss/search?q=to+direct+next+film+OR+to+helm+next+movie+starring+OR+in+talks+with+-game+-GTA&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "events",
        "https://news.google.com/rss/search?q=upcoming+audio+launch+OR+music+launch+date+OR+movie+launch+date+OR+pre-release+event+OR+special+screening+2027+OR+2028+-game+-GTA&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "celebrations",
        "https://news.google.com/rss/search?q=upcoming+50+days+celebration+OR+100+days+celebration+OR+silver+jubilee+OR+movie+anniversary+OR+success+celebration+2027+OR+2028+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "awards",
        "https://news.google.com/rss/search?q=upcoming+National+Film+Awards+OR+Filmfare+OR+SIIMA+OR+IIFA+OR+Oscars+OR+Golden+Globes+OR+BAFTA+date+announced+2027+OR+2028+-game+-gaming+-GTA+-PS5&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "awards",
        "https://news.google.com/rss/search?q=nominations+announced+Oscars+OR+Golden+Globes+OR+BAFTA+OR+Emmy+OR+Filmfare+OR+SIIMA+OR+National+Film+Awards+2027+OR+2028+-game+-gaming+-GTA+-PS5&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "festivals",
        "https://news.google.com/rss/search?q=upcoming+Cannes+OR+IFFI+OR+IFFK+OR+Venice+Film+Festival+OR+TIFF+OR+Sundance+OR+Berlinale+OR+music+festival+dates+announced+2027+OR+2028+OR+2029+-game+-gaming+-GTA+-PS5&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "promotions",
        "https://news.google.com/rss/search?q=upcoming+movie+promotions+OR+promotional+tour+date+OR+fan+meet+OR+cast+crew+meetup+OR+press+meet+scheduled+2027+OR+2028+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "breaking",
        "https://news.google.com/rss/search?q=breaking+news+upcoming+movie+OR+cinema+official+announcement+2027+OR+2028+OR+2029+OR+2030+worldwide+OR+Bollywood+OR+Mollywood+OR+Kollywood+OR+Tollywood+OR+Hollywood+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "actors",
        "https://news.google.com/rss/search?q=actor+next+movie+OR+next+film+OR+upcoming+movies+OR+signs+next+film+2027+OR+2028+Vijay+OR+Mohanlal+OR+Mammootty+OR+SRK+OR+Prabhas+OR+Ajith+OR+Hollywood+-game+-GTA&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "upcoming",
        "https://news.google.com/rss/search?q=(%22official+announcement%22+OR+%22officially+announces%22+OR+%22production+house%22+OR+Instagram+OR+Twitter+OR+%22X+post%22)+(movie+OR+film+OR+series+OR+OTT)+(2027+OR+2028+OR+2029+OR+2030)+-game+-gaming+-GTA+-PS5+-Xbox+-Nintendo&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "upcoming",
        "https://news.google.com/rss/search?q=(Netflix+OR+%22Prime+Video%22+OR+JioHotstar+OR+Disney+OR+%22Warner+Bros%22+OR+Sony+OR+YRF+OR+Hombale+OR+Dharma)+(%22official%22+OR+%22announces%22+OR+%22release+date%22)+(2027+OR+2028+OR+2029)+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-US&gl=US&ceid=US:en",
    ),
]

BOT_CATEGORIES: dict[str, tuple[str, str]] = {
    "upcoming": ("🎬", "Movies"),
    "series": ("📺", "Series"),
    "ott": ("📺", "OTT"),
    "song": ("🎵", "Music"),
    "events": ("🎤", "Audio Launch & Events"),
    "celebrations": ("🎉", "Celebrations"),
    "director": ("🎥", "Directors"),
    "actors": ("⭐", "Actors"),
    "production": ("🎬", "Shooting"),
    "release": ("📅", "Release"),
    "pending": ("⏳", "Pending"),
    "postponed": ("🔄", "Postponed"),
    "awards": ("🏆", "Awards"),
    "festivals": ("🎭", "Festivals"),
    "promotions": ("📸", "Promotions"),
    "breaking": ("📢", "Breaking"),
    "teaser": ("🎞️", "Teaser"),
    "trailer": ("🎞️", "Trailer"),
    "rumour": ("⚠️", "Rumour"),
}

_RUMOUR_PATTERNS = re.compile(
    r"\b(rumou?r|rumou?rs|speculat\w*|unconfirmed|leak(?:ed|s)?|grapevine|whispers?|could\s+star|could\s+release|allegedly)\b",
    re.IGNORECASE,
)

_PLAN_PATTERNS = re.compile(
    r"\b(plans?\s+to|planning\s+to|being\s+planned|planned\s+(?:project|film|movie|venture)|in\s+the\s+pipeline|tentatively\s+planned|likely\s+to|expected\s+to\s+(?:team\s+up|direct|star|begin))\b",
    re.IGNORECASE,
)

_DISCUSSION_PATTERNS = re.compile(
    r"\b(in\s+talks|in\s+discussions?|discussions?\s+(?:underway|on)|approached|eyed|eyeing|considering|negotiat\w*|may\s+(?:team\s+up|star|direct|release)|might\s+(?:team\s+up|star|direct|release))\b",
    re.IGNORECASE,
)

_REPORT_PATTERNS = re.compile(
    r"\b(reportedly|sources?\s+say|according\s+to\s+reports?|reports?\s+(?:claim|suggest|state)|buzz|said\s+to\s+be|tentative|reported|claimed)\b",
    re.IGNORECASE,
)

_CONFIRMED_STRONG_RE = re.compile(
    r"\b(officially\s+(?:confirmed|announced|locked|signed|boards?)|official\s+(?:announcement|release\s+date|ott)|release\s+date\s+(?:confirmed|announced|locked)|goes\s+on\s+floors|shooting\s+(?:started|begins?|completed)|wrapped|pooja\s+ceremony|first\s+single\s+out|lyric\s+video\s+out|official\s+(?:teaser|trailer))\b",
    re.IGNORECASE,
)

_POSTPONED_RE = re.compile(
    r"\b(postponed?|delay(?:ed|s)?|pushed\s+back|reschedul(?:ed|e|es)|deferred|put\s+on\s+hold|release\s+(?:shifted|pushed|moved|deferred)|moved\s+from\s+.+?\s+to|shifted\s+from\s+.+?\s+to|indefinitely\s+(?:delayed|postponed))\b",
    re.IGNORECASE,
)

# Postponement rumours/speculation MUST NEVER be classified as POSTPONED!
_POSTPONEMENT_RUMOUR_RE = re.compile(
    r"\b("
    r"(?:likely|expected|rumou?red|reportedly|might|may|could)\s+(?:to\s+)?be\s+(?:postponed|delayed|pushed\s+back|deferred|rescheduled)|"
    r"postponement\s+rumou?rs?|delay\s+rumou?rs?|speculat\w*\s+(?:of|about|over)\s+(?:a\s+)?(?:delay|postponement)|"
    r"buzz\s+(?:around|about|over)\s+(?:a\s+)?(?:delay|postponement)|"
    r"talks?\s+of\s+(?:delaying|postponing|pushing\s+back)|"
    r"likely\s+(?:postponement|delay)|no\s+official\s+(?:word|confirmation)\s+on\s+(?:postponement|delay)|"
    r"may\s+(?:skip|miss)\s+(?:its\s+)?release|rumou?rs?\s+of\s+(?:delay|postponement)"
    r")\b",
    re.IGNORECASE,
)

# Explicit verified postponement evidence (must show actual delay/shift, not generic "new release date")
_VERIFIED_POSTPONED_RE = re.compile(
    r"\b("
    r"(?:officially\s+)?postponed(?:\s+(?:from|to|indefinitely|again|due\s+to|until|to\s+a))?|"
    r"official\s+postponement|"
    r"(?:release|movie|film|series|ott\s+release|event|launch|audio\s+launch|teaser|trailer|song|album)\s+(?:is\s+|has\s+been\s+|gets?\s+)?(?:postponed|delayed|deferred|pushed\s+back|rescheduled|shifted|moved)|"
    r"(?:delayed|deferred|pushed\s+back|rescheduled)\s+(?:from|to|indefinitely|again|due\s+to|until)|"
    r"(?:moved|shifted|pushed)\s+from\s+[^.;|]{2,28}?\s+to\s+[^.;|]{2,28}|"
    r"put\s+on\s+hold|indefinitely\s+(?:delayed|postponed)|delayed\s+release"
    r")\b",
    re.IGNORECASE,
)

# Mandatory distinct terminal lifecycle statuses (NEVER used interchangeably or treated as UPCOMING/PENDING!)
_CANCELLED_ONLY_RE = re.compile(
    r"\b("
    r"cancell?ed|called\s+off|"
    r"(?:production|release|launch|event|show|movie|film|series|ott\s+deal)\s+cancell?ed"
    r")\b",
    re.IGNORECASE,
)

_SHELVED_ONLY_RE = re.compile(
    r"\b("
    r"shelved|put\s+on\s+hold\s+indefinitely|indefinitely\s+shelved|"
    r"indefinitely\s+halted|permanently\s+halted|on\s+indefinite\s+hold"
    r")\b",
    re.IGNORECASE,
)

_ABANDONED_ONLY_RE = re.compile(
    r"\b("
    r"abandoned|scrapped|officially\s+dropped|development\s+dropped|"
    r"project\s+dropped|movie\s+dropped|film\s+dropped|event\s+dropped|show\s+dropped|"
    r"dropped\s+from\s+production|walked\s+away\s+from\s+project"
    r")\b",
    re.IGNORECASE,
)

_CANCELLED_RE = re.compile(
    r"\b("
    r"cancell?ed|shelved|abandoned|scrapped|called\s+off|permanently\s+halted|indefinitely\s+halted|"
    r"on\s+indefinite\s+hold|officially\s+dropped|development\s+dropped|"
    r"project\s+dropped|movie\s+dropped|film\s+dropped|event\s+dropped|show\s+dropped|"
    r"production\s+cancelled|release\s+cancelled|launch\s+cancelled|ott\s+deal\s+cancelled"
    r")\b",
    re.IGNORECASE,
)

_CANCELLED_NEGATION_RE = re.compile(
    r"\b(not\s+(?:cancell?ed|shelved|abandoned|scrapped|dropped)|isn'?t\s+(?:cancell?ed|shelved|abandoned)|never\s+(?:cancell?ed|shelved|abandoned)|dismiss(?:es|ed)\s+(?:cancellation|shelving|abandonment)|denies?\s+(?:cancellation|shelving|abandonment|rumou?rs?\s+of\s+being\s+shelved))\b",
    re.IGNORECASE,
)

# Active production status (SEPARATE field from release status!)
_ACTIVE_PRODUCTION_RE = re.compile(
    r"\b("
    r"in\s+production|currently\s+(?:filming|shooting)|now\s+filming|shooting\s+(?:underway|in\s+progress|ongoing)|"
    r"filming\s+(?:underway|in\s+progress|begins?|started)|goes\s+on\s+floors|on\s+floors|"
    r"principal\s+photography|under\s+production|in\s+post[-\s]?production|in\s+pre[-\s]?production|"
    r"dubbing\s+(?:underway|in\s+progress)|vfx\s+(?:underway|work\s+in\s+progress)|editing\s+(?:underway|in\s+progress)|"
    r"first\s+schedule\s+(?:underway|begins?|started)|second\s+schedule\s+(?:underway|begins?|started)|third\s+schedule\s+(?:underway|begins?|started)"
    r")\b",
    re.IGNORECASE,
)


def _detect_terminal_status(text: str) -> str:
    """Return distinct terminal status: 'CANCELLED', 'SHELVED', 'ABANDONED', or ''."""
    t = text or ""
    if _CANCELLED_NEGATION_RE.search(t):
        return ""
    if _ABANDONED_ONLY_RE.search(t):
        return "ABANDONED"
    if _SHELVED_ONLY_RE.search(t):
        return "SHELVED"
    if _CANCELLED_ONLY_RE.search(t):
        return "CANCELLED"
    return ""


def _detect_production_status(text: str, category: str = "") -> str:
    """Separate production status field (NEVER confused with release status!).
    Returns 'IN PRODUCTION', 'PENDING', or ''."""
    t = text or ""
    if _detect_terminal_status(t):
        return ""
    if _ACTIVE_PRODUCTION_RE.search(t):
        return "IN PRODUCTION"
    if (category or "").strip().lower() == "production":
        if re.search(r"\b(yet\s+to\s+(?:start|begin|go\s+on\s+floors)|schedule\s+(?:tba|pending|not\s+confirmed)|to\s+start\s+shooting|announced)\b", t, re.I):
            return "PENDING"
        return "IN PRODUCTION"
    return ""

_PENDING_RE = re.compile(
    r"\b(pending\s+release|release\s+(?:is\s+)?pending|still\s+pending|yet\s+to\s+release|yet\s+to\s+hit\s+theatr(?:e|es)|no\s+release\s+date|release\s+date\s+(?:tba|not\s+announced|awaited|pending|still\s+awaited)|long[-\s]?delayed|unreleased|stuck\s+in\s+(?:post[-\s]?production|censor|limbo)|overdue\s+release|awaiting\s+(?:theatrical\s+)?release|censor\s+pending)\b",
    re.IGNORECASE,
)

_OTT_CONFIRMED_RE = re.compile(
    r"\b(official\s+ott|ott\s+(?:release|premiere|debut|date|streaming|rights)|streaming\s+from|streaming\s+on|streams?\s+on|now\s+streaming|streaming\s+now|is\s+streaming|currently\s+streaming|available\s+to\s+stream|premieres?\s+on|digital\s+(?:release|premiere|debut|rights)|to\s+stream\s+on|coming\s+to\s+(?:netflix|prime|hotstar|jiohotstar|sonyliv|zee5|aha|sun\s*nxt|manoramamax|apple\s*tv|hulu|max|disney)|hits\s+(?:netflix|prime|hotstar|jiohotstar|sonyliv|zee5|aha))\b",
    re.IGNORECASE,
)

_OTT_RELEASED_RE = re.compile(
    r"\b(now\s+streaming|streaming\s+now|is\s+streaming|currently\s+streaming|available\s+to\s+stream|ott\s+released|out\s+now\s+on\s+(?:netflix|prime|hotstar|jiohotstar|sonyliv|zee5|aha|apple\s*tv|hulu|max|disney)|begins?\s+streaming\s+today|now\s+available\s+on|all\s+episodes?\s+(?:now\s+)?streaming|season\s+\d+\s+(?:is\s+)?now\s+streaming|new\s+episodes?\s+streaming\s+now)\b",
    re.IGNORECASE,
)

_OTT_RIGHTS_RE = re.compile(
    r"\b((?:ott|digital|streaming)\s+rights|rights\s+(?:acquired|sold|bagged|bought|locked)|bags?\s+(?:digital|ott|streaming)\s+rights|acquires?\s+(?:digital|ott|streaming)\s+rights)\b",
    re.IGNORECASE,
)

_OTT_DATE_PENDING_RE = re.compile(
    r"\b((?:ott|streaming|digital)\s+(?:release\s+)?date\s+(?:tba|pending|awaited|not\s+announced|yet\s+to\s+be\s+announced)|yet\s+to\s+announce\s+(?:ott|streaming)\s+date|no\s+ott\s+(?:release\s+)?date|ott\s+release\s+(?:date\s+)?awaited)\b",
    re.IGNORECASE,
)

_THEATRE_TODAY_RE = re.compile(
    r"\b(hits?\s+theatr(?:e|es)\s+today|releases?\s+(?:in\s+theatr(?:e|es)\s+)?today|released\s+today|in\s+theatr(?:e|es)\s+today|in\s+cinemas\s+today|out\s+in\s+theatr(?:e|es)\s+today)\b",
    re.IGNORECASE,
)

_THEATRE_WEEK_RE = re.compile(
    r"\b(releases?\s+this\s+week|released\s+this\s+week|in\s+theatr(?:e|es)\s+now|in\s+cinemas\s+now|out\s+now\s+in\s+(?:theatr(?:e|es)|cinemas)|new\s+releases?\s+this\s+(?:week|friday))\b",
    re.IGNORECASE,
)

_PRODUCTION_SIGNAL_RE = re.compile(
    r"\b(shooting\s+(?:started|begins?|kicks?\s+off|underway|completed|wraps?|wrapped)|goes\s+on\s+floors|on\s+floors|first\s+schedule|second\s+schedule|third\s+schedule|schedule\s+(?:started|begins?|completed|wrapped)|wraps?\s+(?:up\s+)?shoot|pack\s+up|pre[-\s]?production|post[-\s]?production|principal\s+photography|location\s+update|dubbing|vfx|editing\s+underway|pooja\s+ceremony)\b",
    re.IGNORECASE,
)

_PRODUCTION_HOUSES = (
    "Hombale Films", "Lyca Productions", "Sun Pictures", "Mythri Movie Makers",
    "Dharma Productions", "Yash Raj Films", "Red Chillies Entertainment", "Aashirvad Cinemas",
    "Wayfarer Films", "Friday Film House", "Geetha Arts", "UV Creations",
    "Sri Venkateswara Creations", "Vyjayanthi Movies", "DVV Entertainment", "Maddock Films",
    "T-Series Films", "Studio Green", "Raaj Kamal Films", "AGS Entertainment",
    "KVN Productions", "Sithara Entertainments", "Suresh Productions", "Wunderbar Films",
    "Seven Screen Studio", "Bhadrakali Pictures", "Prithviraj Productions", "Mammootty Kampany",
    "E4 Entertainment", "Weekend Blockbusters", "Gokulam Movies", "Nadiadwala Grandson",
    "A24", "Warner Bros.", "Sony Pictures", "Universal Pictures", "Paramount Pictures",
    "Walt Disney Pictures", "Marvel Studios", "DC Studios", "Lionsgate", "Searchlight Pictures",
    "Focus Features", "Blumhouse", "DreamWorks", "Pixar", "Neon", "Studio Ghibli", "Toho",
    "CJ Entertainment", "Amazon MGM Studios", "Apple Original Films", "Netflix Studios",
    "20th Century Studios", "Columbia Pictures", "New Line Cinema",
)

_PROD_HOUSE_ALIASES = [
    ("Yash Raj Films", ("yash raj", "yrf")),
    ("Red Chillies Entertainment", ("red chillies",)),
    ("Warner Bros.", ("warner bros", "wb pictures")),
    ("Walt Disney Pictures", ("walt disney", "disney studios")),
    ("20th Century Studios", ("20th century",)),
    ("Sri Venkateswara Creations", ("dil raju", "sri venkateswara creations")),
    ("Raaj Kamal Films", ("raaj kamal", "rkfi")),
    ("Gokulam Movies", ("sree gokulam", "gokulam movies")),
    ("T-Series Films", ("t-series", "t series")),
]


def _extract_source_name(raw_title: str) -> str:
    parts = re.split(r"\s+-\s+", unescape(raw_title or "").strip())
    if len(parts) > 1 and 2 <= len(parts[-1]) <= 40:
        return parts[-1].strip()
    return ""


def _extract_production_house(text: str) -> str:
    low = (text or "").lower()
    for studio in _PRODUCTION_HOUSES:
        if studio.lower() in low:
            return studio
    for studio, needles in _PROD_HOUSE_ALIASES:
        if any(n in low for n in needles):
            return studio
    return ""


def _detect_production_stage(text: str) -> str:
    t = text or ""
    if re.search(r"\b(first|1st)\s+schedule\s+(?:completed|wrapped|ends?)\b", t, re.I):
        return "First Schedule Completed"
    if re.search(r"\b(second|2nd)\s+schedule\s+(?:started|begins?|kicks?\s+off)\b", t, re.I):
        return "Second Schedule Started"
    if re.search(r"\b(third|3rd|final|last)\s+schedule\s+(?:started|begins?|completed|wrapped)\b", t, re.I):
        m = re.search(r"\b((?:third|3rd|final|last)\s+schedule\s+(?:started|begins?|completed|wrapped))\b", t, re.I)
        return m.group(1).title() if m else "Schedule Update"
    if re.search(r"\b(schedule\s+(?:completed|wrapped))\b", t, re.I):
        return "Schedule Completed"
    if re.search(r"\b(schedule\s+(?:started|begins?|kicks?\s+off))\b", t, re.I):
        return "Schedule Started"
    if re.search(r"\b(shooting\s+(?:completed|wraps?|wrapped)|wraps?\s+(?:up\s+)?(?:shoot|filming)|filming\s+wraps?|pack\s+up)\b", t, re.I):
        return "Shooting Completed"
    if re.search(r"\b(shooting\s+(?:started|begins?|kicks?\s+off)|goes\s+on\s+floors|filming\s+(?:starts?|begins?|kicks?\s+off)|pooja\s+ceremony|principal\s+photography\s+(?:begins?|starts?))\b", t, re.I):
        return "Shooting Started"
    if re.search(r"\b(currently\s+shooting|shooting\s+underway|currently\s+filming|filming\s+underway|shoot\s+in\s+progress)\b", t, re.I):
        return "Currently Shooting"
    if re.search(r"\b(post[-\s]?production|dubbing\s+(?:starts?|begins?|completed)|editing\s+underway|vfx\s+work|di\s+work|censor\s+(?:cleared|completed))\b", t, re.I):
        return "Post-Production"
    if re.search(r"\b(pre[-\s]?production|scripting|location\s+recce|script\s+lock(?:ed)?)\b", t, re.I):
        return "Pre-Production"
    if re.search(r"\b(location\s+update|shooting\s+location|next\s+schedule\s+in)\b", t, re.I):
        return "Location Update"
    if re.search(r"\b(joins?\s+cast|casting\s+update|officially\s+on\s+board|cast\s+announced)\b", t, re.I):
        return "Casting Update"
    if re.search(r"\b(bankrolled\s+by|production\s+house\s+announc\w*|produced\s+by)\b", t, re.I):
        return "Production House Announcement"
    if re.search(r"\b(upcoming\s+collaboration|teams?\s+up\s+again|reunites?\s+with|duo\s+reunites?|first[-\s]?time\s+collaboration|join\s+hands)\b", t, re.I):
        return "Upcoming Collaboration"
    return ""


def _extract_shoot_plan(text: str) -> str:
    m = re.search(
        r"\b((?:shoot(?:ing)?|filming|goes\s+on\s+floors)\s+(?:expected\s+to\s+)?(?:starts?|begins?|from|in)\s+[A-Za-z0-9 ,]{3,28}?)(?=\s+(?:in\s+the\b|and\b|with\b|for\b|under\b|backed\b|amid\b|while\b|after\b|before\b|as\b|to\b)|[.;,|\n]|$)",
        text or "",
        re.IGNORECASE,
    )
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip(" ,.-")
    return ""


def _extract_expected_shoot_date(text: str) -> str:
    m = re.search(
        r"\b(?:shoot(?:ing)?|filming|goes\s+on\s+floors|expected\s+shoot(?:ing)?\s+date)\s*(?:starts?|begins?|from|on|in|[:\-])\s*((?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:\s+\d{1,2}(?:st|nd|rd|th)?)?(?:,?\s+20\d{2})?|\d{1,2}\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:,?\s+20\d{2})?|20\d{2}|early\s+20\d{2}|mid[-\s]20\d{2}|late\s+20\d{2}|summer\s+20\d{2}|winter\s+20\d{2}|monsoon\s+20\d{2}|q[1-4]\s+20\d{2})\b",
        text or "",
        re.IGNORECASE,
    )
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip(" ,.-")
    return ""


_ACTOR_NEXT_SIGNAL_RE = re.compile(
    r"\b(next\s+(?:movie|film|project)|upcoming\s+(?:movie|film|films|movies)|signs?\s+(?:next|new)\s+(?:movie|film)|boards?\s+(?:next|new)\s+(?:movie|film)|leads?\s+next|to\s+star\s+in)\b",
    re.IGNORECASE,
)


def _detect_music_subtype(text: str) -> str:
    t = text or ""
    if re.search(r"\blyric(?:al)?\s+video\b", t, re.I):
        return "Lyric Video Release"
    if re.search(r"\bfirst\s+single\b", t, re.I):
        return "First Single Update"
    if re.search(r"\bfull\s+album\b", t, re.I):
        return "Full Album Release"
    if re.search(r"\bmusic\s+album\b|\balbum\s+(?:announced|announcement)\b|\bsoundtrack\s+announced\b", t, re.I):
        return "Music Album Announcement"
    if re.search(r"\b(?:music|audio)\s+rights\b", t, re.I):
        return "Music Rights Update"
    if re.search(r"\b(background\s+score|bgm|original\s+score|ost)\b", t, re.I):
        return "Background Score / OST Update"
    if re.search(r"\b(music\s+director|composer|composed\s+by)\b", t, re.I):
        return "Music Director Update"
    if re.search(r"\b(singer|playback\s+singer|sung\s+by|croons?)\b", t, re.I):
        return "Singer Update"
    if re.search(r"\bsong\s+release\s+date\b", t, re.I):
        return "Song Release Date"
    if re.search(r"\b(movie\s+song|film\s+song|promo\s+song|first\s+single|second\s+single|title\s+track|new\s+song|song\s+(?:announced|announcement|teaser|promo|update)|(?:soundtrack|ost)\s+(?:of|from|for)\s+the\s+(?:movie|film|series))\b", t, re.I):
        return "New Song Announcement"
    return ""


def _detect_confirmation_tier(text: str, category: str = "") -> tuple[str, str]:
    """Strictly separate Rumour / Discussion / Plan / Report / Officially Confirmed."""
    t = text or ""
    if _RUMOUR_PATTERNS.search(t):
        return "rumour", f"⚠️ {fmt('RUMOUR')}"
    if _DISCUSSION_PATTERNS.search(t):
        return "discussion", f"💬 {fmt('DISCUSSION')}"
    if _PLAN_PATTERNS.search(t):
        return "plan", f"📝 {fmt('PLAN')}"
    if _REPORT_PATTERNS.search(t):
        return "report", f"📰 {fmt('REPORT')}"
    if category == "rumour":
        return "rumour", f"⚠️ {fmt('RUMOUR')}"
    return "confirmed", f"✅ {fmt('OFFICIALLY CONFIRMED')}"


def _detect_ott_status(
    text: str,
    platform: str,
    is_postponed: bool,
    conf_tier: str,
    rel_date: str,
) -> tuple[str, str]:
    """Strict UPCOMING / PENDING / POSTPONED OTT classification (already released filtered out globally)."""
    t = text or ""
    if is_postponed:
        return "ott_postponed", f"🔄 {fmt('OTT POSTPONED')}"
    if _OTT_RIGHTS_RE.search(t) and not _has_confirmed_date(rel_date):
        return "ott_rights", f"🤝 {fmt('OTT RIGHTS ACQUIRED · PENDING')}"
    if _OTT_DATE_PENDING_RE.search(t) and not _has_confirmed_date(rel_date):
        return "ott_date_pending", f"⏳ {fmt('OTT PENDING')}"
    if conf_tier in ("rumour", "discussion", "plan", "report") and not _has_confirmed_date(rel_date):
        icon = "⚠️" if conf_tier == "rumour" else ("💬" if conf_tier == "discussion" else ("📝" if conf_tier == "plan" else "📰"))
        return "ott_rumour", f"{icon} {fmt(conf_tier.upper())}"
    if (platform or _OTT_CONFIRMED_RE.search(t)) and _has_confirmed_date(rel_date):
        return "ott_confirmed", f"📅 {fmt('OTT UPCOMING')}"
    if platform or _OTT_CONFIRMED_RE.search(t):
        return "ott_date_pending", f"⏳ {fmt('OTT PENDING')}"
    return "", ""


def _has_confirmed_date(rel_date: str) -> bool:
    s = (rel_date or "").strip().lower()
    if not s:
        return False
    return not any(tok in s for tok in ("tba", "pending", "unknown", "awaited"))


def _detect_release_state(text: str) -> str:
    """Return 'ott_released', 'released_today', 'released_week', or ''."""
    t = text or ""
    if _OTT_RELEASED_RE.search(t):
        return "ott_released"
    if _THEATRE_TODAY_RE.search(t):
        return "released_today"
    if _THEATRE_WEEK_RE.search(t):
        return "released_week"
    return ""


def _detect_event_subtype(text: str) -> str:
    """Detect all 18 Movie Events & Celebrations subtypes."""
    t = text or ""
    if re.search(r"\baudio\s+launch\b", t, re.I):
        return "Audio Launch Event"
    if re.search(r"\bmusic\s+launch\b", t, re.I):
        return "Music Launch Event"
    if re.search(r"\bmovie\s+launch\b|\bfilm\s+launch\b|\bpooja\s+(?:launch|ceremony)\b", t, re.I):
        return "Movie Launch Event"
    if re.search(r"\bfirst\s+look\s+launch\b", t, re.I):
        return "First Look Launch"
    if re.search(r"\bteaser\s+launch\b", t, re.I):
        return "Teaser Launch Event"
    if re.search(r"\btrailer\s+launch\b", t, re.I):
        return "Trailer Launch Event"
    if re.search(r"\bpre[-\s]?release\s+(?:event|function|bash)\b", t, re.I):
        return "Pre-Release Event"
    if re.search(r"\bpress\s+(?:meet|conference)\b|\bmedia\s+interaction\b", t, re.I):
        return "Press Meet"
    if re.search(r"\bmovie\s+promotions?\b|\bpromotional\s+(?:event|tour)\b|\bpromotions?\s+(?:begin|start|in)\b", t, re.I):
        return "Movie Promotions"
    if re.search(r"\bfan\s+(?:meet|event|interaction)\b", t, re.I):
        return "Fan Meet"
    if re.search(r"\bcast\s+(?:and|&)\s+crew\s+(?:meet(?:up)?|reunion|party)\b", t, re.I):
        return "Cast & Crew Meetup"
    if re.search(r"\bsilver\s+jubilee\b|\b25\s+years\s+celebration\b", t, re.I):
        return "Silver Jubilee Celebration"
    if re.search(r"\b100\s*days?\s+(?:celebration|event|bash|meet|function)\b", t, re.I):
        return "100 Days Celebration"
    if re.search(r"\b50\s*days?\s+(?:celebration|event|bash|meet|function)\b", t, re.I):
        return "50 Days Celebration"
    if re.search(r"\bsuccess\s+(?:celebration|meet|bash|party|event)\b", t, re.I):
        return "Movie Success Celebration"
    if re.search(r"\b(?:movie|film)?\s*anniversary\b|\b\d+\s+years?\s+of\b", t, re.I):
        return "Movie Anniversary"
    if re.search(r"\b(award(?:s)?\s+(?:function|ceremony|show|night|gala)|national\s+film\s+awards?|filmfare|siima|iifa|oscars?|academy\s+awards?|golden\s+globes?|bafta|emmy|critics\s+choice|kerala\s+state\s+film\s+awards?)\b", t, re.I):
        return "Award Function"
    if re.search(r"\b(film\s+festival|cannes|iffi|iffk|tiff|venice\s+film|berlinale|sundance|busan\s+international|mami\s+film)\b", t, re.I):
        return "Film Festival"
    return ""


def _detect_event_status(text: str) -> str:
    """Detect all 10 Special Event Update statuses."""
    t = text or ""
    if re.search(r"\bevent\s+cancelled|cancelled\s+event|launch\s+cancelled|show\s+cancelled\b", t, re.I):
        return "Event Cancelled"
    if re.search(r"\bevent\s+postponed|postponed\s+event|launch\s+postponed|rescheduled\s+event\b", t, re.I):
        return "Event Postponed"
    if re.search(r"\blive\s+updates?|live\s+event|happening\s+now|live\s+from\b", t, re.I):
        return "Live Event Updates"
    if re.search(r"\b(?:event\s+)?(?:photos?|pics?|pictures?|videos?|clips?)\s+(?:out|released|viral|surface)\b", t, re.I):
        return "Event Photos & Videos"
    if re.search(r"\bevent\s+highlights?|key\s+highlights?|best\s+moments?\b", t, re.I):
        return "Event Highlights"
    if re.search(r"\bchief\s+guest\b", t, re.I):
        return "Chief Guest Announced"
    if re.search(r"\bvenue\s+(?:announced|revealed|confirmed|locked|finalised|finalized)\b|\bto\s+be\s+held\s+at\b", t, re.I):
        return "Event Venue Announced"
    if re.search(r"\bevent\s+date\s+(?:announced|confirmed|locked|revealed)\b|\bscheduled\s+(?:for|on)\b", t, re.I):
        return "Event Date Announced"
    if re.search(r"\bdirector[s]?\s+(?:to\s+attend|attending|graces?|arrives?)\b", t, re.I):
        return "Directors Attending"
    if re.search(r"\bactor[s]?\s+(?:to\s+attend|attending|graces?|arrives?)\b|\bstars?\s+(?:to\s+attend|attending)\b", t, re.I):
        return "Actors Attending"
    return ""


def _extract_event_details(text: str) -> dict[str, str]:
    """Extract venue, chief guest, and date hints for event cards."""
    t = text or ""
    details: dict[str, str] = {"venue": "", "chief_guest": "", "event_date": ""}
    vm = re.search(r"\b(?:venue\s*[:\-]\s*|held\s+at\s+|set\s+at\s+|happening\s+at\s+)([A-Z][A-Za-z0-9 ,.&'-]{2,44}?)(?=\s+(?:on|for|with|in\s+20\d{2})\b|[.;,|]|$)", t)
    if vm:
        details["venue"] = vm.group(1).strip(" ,.-")
    cgm = re.search(r"\bchief\s+guest\s*(?:is|[:\-])?\s*([A-Z][A-Za-z .'-]{2,36}?)(?=\s+(?:for|at|on|in|and)\b|[.;,|]|$)", t, re.IGNORECASE)
    if cgm:
        val = cgm.group(1).strip(" ,.-")
        if val.lower() not in ("announced", "revealed", "confirmed", "tba", "for", "at"):
            details["chief_guest"] = val
    details["event_date"] = _extract_release_date(t)
    details["location"] = ""
    loc_m = re.search(
        r"\bin\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?(?:,\s*[A-Z][A-Za-z ]{2,22})?)(?=\s+(?:on|for|from|in\s+20\d{2}|this|next)\b|[.;,|]|$)",
        t,
    )
    if loc_m:
        loc_val = loc_m.group(1).strip(" ,.-")
        if loc_val.lower() not in ("the", "this", "next", "india", "theatres", "theaters", "cinemas", "production", "talks", "development", "post", "pre"):
            if re.search(r"\b(mumbai|chennai|kochi|hyderabad|bengaluru|bangalore|delhi|kolkata|thiruvananthapuram|trivandrum|los\s+angeles|hollywood|new\s+york|london|paris|cannes|venice|berlin|toronto|busan|tokyo|seoul|dubai|abu\s+dhabi|singapore|goa|usa|uk|france|italy|germany|canada|japan|south\s+korea|uae|india)\b", loc_val, re.I):
                details["location"] = loc_val
    return details


_SERIES_RE = re.compile(
    r"\b(web\s+series|tv\s+series|television\s+series|miniseries|mini[-\s]series|k[-\s]?drama|j[-\s]?drama|c[-\s]?drama|anime\s+series|new\s+season|season\s+\d+|episode\s+\d+|series\s+finale|season\s+finale|renewed\s+for\s+season)\b",
    re.IGNORECASE,
)


def _detect_award_classification(text: str) -> tuple[str, str, bool]:
    """CRITICAL Awards Rule:
    - Winners Announced / Award Won / Ceremony Completed => block as completed (blocked=True)
    - Nominations Announced / Nominated => NOT generic 'Pending'; use 'Award Result Pending'
    - Ceremony Upcoming => allowed
    Returns (update_type, status_label, should_block)."""
    t = text or ""
    if re.search(r"\b(winners?\s+(?:announced|revealed|list|full\s+list)|wins?\s+(?:best|the|big|award|oscar|filmfare|national)|won\s+(?:best|the|award|oscar|filmfare|national)|award\s+won|ceremony\s+concluded|awards?\s+(?:held|concluded|wrapped))\b", t, re.I):
        if not re.search(r"\b(nominations?|upcoming|scheduled\s+for|2027|2028|2029|2030)\b", t, re.I):
            return "Winners Announced", "Award Ceremony Completed", True
        if re.search(r"\b(winners?\s+(?:announced|revealed|list)|full\s+list\s+of\s+winners?|won\s+best)\b", t, re.I):
            return "Winners Announced", "Award Ceremony Completed", True
    if re.search(r"\b(nominations?\s+(?:announced|revealed|out|released)|nominated\s+for|earns?\s+nomination|bags?\s+nomination|shortlisted\s+for|nominees?\s+announced)\b", t, re.I):
        return "Nominations Announced", "Award Result Pending", False
    if re.search(r"\b(upcoming|scheduled|set\s+for|date\s+announced|ceremony\s+date|to\s+be\s+held)\b", t, re.I):
        return "Award Ceremony Upcoming", "Confirmed Event", False
    return "Award Ceremony Upcoming", "Pending / Date TBA", False


def _detect_series_classification(text: str, rel_date: str, is_postponed: bool) -> str:
    """Classify Web/TV Series into exact update types."""
    t = text or ""
    if is_postponed:
        return "Postponed"
    if re.search(r"\b(season\s+\d+\s+announced|renewed\s+for\s+season\s+\d+|new\s+season\s+announced)\b", t, re.I):
        return "Season Announced"
    if re.search(r"\b(new\s+season|season\s+\d+)\b", t, re.I) and _has_confirmed_date(rel_date):
        return "New Season Upcoming"
    if re.search(r"\b(episode\s+\d+|next\s+episode|upcoming\s+episode)\b", t, re.I):
        return "Episode Upcoming"
    if _has_confirmed_date(rel_date):
        return "Release Date Confirmed"
    return "Pending"


def _classify_date_precision(rel_date: str, headline: str, conf_tier: str, is_postponed: bool) -> str:
    """Strict release date precision labels — NEVER invent dates or label rumours as Confirmed."""
    t = headline or ""
    rd = (rel_date or "").strip()
    if is_postponed:
        return "Postponed" if _has_confirmed_date(rd) else "Postponed / New Date TBA"
    if not _has_confirmed_date(rd):
        return "Pending / Date TBA"
    if conf_tier in ("rumour", "discussion", "plan", "report") or re.search(r"\b(tentative|expected|likely|estimated|targeting|eyeing|aiming)\b", t, re.I):
        return "Tentative Date" if re.search(r"\b(tentative|targeting|eyeing|aiming)\b", t, re.I) else "Expected Date"
    if re.search(r"\b(date\s+tba|tba)\b", rd, re.I):
        return "Pending / Date TBA"
    return "Officially Confirmed Date"


def _content_similarity(a: str, b: str) -> float:
    """Jaccard token overlap for duplicate detection across rewritten headlines."""
    stop = {
        "the", "and", "for", "with", "from", "that", "this", "into", "over", "after", "before",
        "will", "has", "have", "are", "was", "new", "movie", "film", "official", "release", "date",
        "announced", "confirmed", "update", "news", "says", "report", "reports",
    }
    ta = {w for w in _norm_cmp(a).split() if len(w) >= 3 and w not in stop}
    tb = {w for w in _norm_cmp(b).split() if len(w) >= 3 and w not in stop}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / float(len(ta | tb))


_EVENT_LAUNCH_RE = re.compile(
    r"\b(audio\s+launch|music\s+launch|movie\s+launch|film\s+launch|first\s+look\s+launch|teaser\s+launch|trailer\s+launch|pre[-\s]?release\s+(?:event|function)|press\s+(?:meet|conference)|movie\s+promotions?|promotional\s+(?:event|tour)|fan\s+(?:meet|event)|cast\s+(?:and|&)\s+crew\s+meet(?:up)?)\b",
    re.IGNORECASE,
)

_CELEBRATION_RE = re.compile(
    r"\b(50\s*days?\s+(?:celebration|event|bash|meet|function)|100\s*days?\s+(?:celebration|event|bash|meet|function)|silver\s+jubilee|success\s+(?:celebration|meet|bash|party|event)|movie\s+anniversary|film\s+anniversary)\b",
    re.IGNORECASE,
)

_AWARD_RE = re.compile(
    r"\b(award(?:s)?\s+(?:function|ceremony|show|night|gala)|national\s+film\s+awards?|filmfare|siima|iifa|oscars?|academy\s+awards?|golden\s+globes?|bafta|emmy|critics\s+choice|kerala\s+state\s+film\s+awards?)\b",
    re.IGNORECASE,
)

_FESTIVAL_RE = re.compile(
    r"\b(film\s+festival|cannes|iffi|iffk|tiff|venice\s+film|berlinale|sundance|busan\s+international|mami\s+film)\b",
    re.IGNORECASE,
)

_BREAKING_RE = re.compile(
    r"\b(breaking|just\s+in|major\s+announcement|massive\s+announcement|big\s+announcement|huge\s+update|official\s+announcement\s+out)\b",
    re.IGNORECASE,
)


_PROMOTIONS_RE = re.compile(
    r"\b(movie\s+promotions?|promotional\s+(?:event|tour)|fan\s+(?:meet|event|interaction)|press\s+(?:meet|conference)\s+(?:scheduled|announced|date|postponed))\b",
    re.IGNORECASE,
)


def _is_cancelled_text(text: str) -> bool:
    """Return True if project/release/event is cancelled, shelved, or scrapped (unless negated)."""
    t = text or ""
    if not _CANCELLED_RE.search(t):
        return False
    if _CANCELLED_NEGATION_RE.search(t):
        return False
    return True


def _extract_postponement_evidence(text: str) -> tuple[bool, str, str]:
    """Verify explicit postponement evidence and extract (verified, original_date, new_date).
    Rumours, speculation, or generic 'new release date' alone NEVER pass as verified postponement."""
    t = text or ""
    if not t:
        return False, "", ""
    if _POSTPONEMENT_RUMOUR_RE.search(t):
        return False, "", ""
    if not _VERIFIED_POSTPONED_RE.search(t):
        return False, "", ""
    date_tok = r"(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+20\d{2})?|\d{1,2}(?:st|nd|rd|th)?\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:,?\s+20\d{2})?|(?:early|mid|late)\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:\s+20\d{2})?|20[2-3]\d)"
    orig_dt = ""
    new_dt = ""
    m_pair = re.search(
        rf"\b(?:postponed|delayed|pushed\s+back|rescheduled|moved|shifted|deferred)\s+from\s+({date_tok})\s+to\s+({date_tok})\b",
        t,
        re.IGNORECASE,
    )
    if m_pair:
        orig_dt = m_pair.group(1).strip().title()
        new_dt = m_pair.group(2).strip().title()
    else:
        m_to = re.search(
            rf"\b(?:postponed|delayed|pushed\s+back|rescheduled|moved|shifted|deferred)\s+(?:to|until)\s+({date_tok})\b",
            t,
            re.IGNORECASE,
        )
        if m_to:
            new_dt = m_to.group(1).strip().title()
        m_from = re.search(
            rf"\b(?:postponed|delayed|pushed\s+back|rescheduled|moved|shifted|deferred)\s+from\s+({date_tok})\b",
            t,
            re.IGNORECASE,
        )
        if m_from and not orig_dt:
            orig_dt = m_from.group(1).strip().title()
    # Guard: if explicit 'new date' is clearly in the past, reject postponement verification
    if new_dt:
        parsed_new, _ = _infer_date_with_year(new_dt, t)
        if parsed_new and parsed_new < _ist_today():
            return False, orig_dt, new_dt
    return True, orig_dt, new_dt


def _classify_global_state(
    is_postponed: bool,
    rel_date: str,
    conf_tier: str,
    text: str = "",
) -> str:
    """Global 3-state rule for ALL categories: 'postponed', 'pending', or 'upcoming'.
    STRICT: Only verified postponement (not rumours or generic 'new release date') becomes 'postponed'."""
    t = text or ""
    if _POSTPONEMENT_RUMOUR_RE.search(t):
        return "pending"
    ev_ok, _, _ = _extract_postponement_evidence(t)
    if ev_ok or (is_postponed and not _POSTPONEMENT_RUMOUR_RE.search(t) and _VERIFIED_POSTPONED_RE.search(t)):
        return "postponed"
    if _has_confirmed_date(rel_date) and conf_tier not in ("rumour", "discussion", "plan", "report"):
        return "upcoming"
    if _has_confirmed_date(rel_date):
        return "upcoming"
    return "pending"


def _resolve_update_status(
    item: dict,
    text: str,
    cat: str,
    platform: str = "",
    rel_date: str = "",
) -> tuple[bool, bool, bool, bool]:
    """Return (is_ott, is_rumour, is_postponed, is_pending) under the Global 3-State Rule:
    EVERY category is strictly UPCOMING (confirmed future date), PENDING (no confirmed date), or POSTPONED."""
    has_ott_plat = bool(_detect_platforms(platform or "")) or (platform or "").strip().upper() in ("OTT", "OFFICIAL OTT")
    is_ott = (cat == "ott") or has_ott_plat or bool(_OTT_CONFIRMED_RE.search(text or "")) or bool(item.get("ott_status"))
    conf_tier, _ = _detect_confirmation_tier(text, cat)
    is_rumour = bool(item.get("is_rumour")) or (conf_tier in ("rumour", "discussion", "plan", "report"))
    t = text or ""
    if _POSTPONEMENT_RUMOUR_RE.search(t):
        is_postponed = False
    else:
        ev_ok, _, _ = _extract_postponement_evidence(t)
        is_postponed = ev_ok or (bool(item.get("is_postponed")) and bool(_VERIFIED_POSTPONED_RE.search(t)))
    has_date = _has_confirmed_date(rel_date or str(item.get("release_date") or ""))
    if is_postponed:
        is_pending = False
    elif has_date:
        is_pending = False
    else:
        is_pending = True
    return is_ott, is_rumour, is_postponed, is_pending


# STRICT GLOBAL RULE 1: Already released / completed / past items MUST NEVER appear in ANY category!
_ALREADY_DONE_OR_RELEASED_RE = re.compile(
    r"\b("
    r"now\s+streaming|streaming\s+now|is\s+streaming|currently\s+streaming|available\s+to\s+stream|ott\s+released|"
    r"out\s+now\s+on|now\s+available\s+on|begins?\s+streaming\s+today|all\s+episodes?\s+(?:now\s+)?streaming|"
    r"season\s+\d+\s+(?:is\s+)?now\s+streaming|new\s+episodes?\s+streaming\s+now|episode\s+\d+\s+(?:is\s+)?(?:out\s+now|aired|released)|finale\s+(?:aired|out\s+now|released)|"
    r"hits?\s+(?:theat(?:re|res|er|ers)|cinemas)\s+(?:now|today)|releases?\s+today|released\s+today|released\s+yesterday|released\s+this\s+week|"
    r"in\s+theat(?:re|res|er|ers)\s+(?:now|today)|now\s+in\s+(?:theat(?:re|res|er|ers)|cinemas)|now\s+playing\s+in\s+(?:theat(?:re|res|er|ers)|cinemas)|in\s+cinemas\s+(?:now|today)|out\s+(?:now\s+)?in\s+(?:theat(?:re|res|er|ers)|cinemas)|"
    r"song\s+out\s+now|lyric(?:al)?\s+video\s+out|full\s+album\s+out|album\s+out\s+now|single\s+out\s+now|soundtrack\s+out\s+now|ost\s+out\s+now|"
    r"teaser\s+out\s+now|trailer\s+out\s+now|official\s+(?:teaser|trailer|song|video)\s+(?:is\s+)?out(?:\s+now)?|watch\s+now|dropped\s+now|"
    r"shooting\s+completed|wraps?\s+(?:up\s+)?(?:shoot|filming)|filming\s+wraps?|wrapped\s+up|pack\s+up|"
    r"(?:first|1st|second|2nd|third|3rd|final)?\s*schedule\s+(?:completed|wrapped)|"
    r"(?:was\s+|were\s+)?held\s+(?:yesterday|last\s+night|on)|took\s+place|concluded|winners?\s+(?:announced|revealed|list)|award\s+ceremony\s+concluded|gala\s+held|awards?\s+held|festival\s+concluded|audio\s+launch\s+held|press\s+meet\s+held|wrapped\s+up\s+promotions?|"
    r"(?:event|key|show|launch|gala|awards?|festival|celebration|success\s+meet|pre[-\s]?release|press\s+meet)\s+highlights?|highlights?\s+out(?:\s+now)?|best\s+moments?|(?:event\s+)?(?:photos?|pics?|pictures?|clips?)\s+(?:out|released|viral|surface)|"
    r"celebrated\s+(?:yesterday|last\s+night|in)|already\s+released|already\s+held|already\s+completed|already\s+out|"
    r"graced\s+the|attended\s+the"
    r")\b",
    re.IGNORECASE,
)

# Non-update noise (box office collections, reviews, trivia, flashbacks, rankings/lists, biographies) — ALWAYS skip!
_JUNK_CONTENT_RE = re.compile(
    r"\b("
    r"box\s+office\s+(?:collection|collections|verdict|report|numbers?|hit|flop|clash|day)|"
    r"bo\s+collection|day\s*\d+\s+collection|opening\s+day\s+collection|opening\s+weekend\s+(?:collection|gross)|"
    r"worldwide\s+gross|grosses?\s+rs|grossed\s+rs|crore\s+club|cross(?:es|ed)\s+rs\s*\d+|"
    r"mints\s+rs|earns\s+rs|movie\s+review|film\s+review|ott\s+review|series\s+review|episode\s+recap|review:|hit\s+or\s+flop|"
    r"ending\s+explained|climax\s+explained|spoiler[s]?|recap|throwback|ranking|ranked|"
    r"top\s+\d+\s+(?:movies?|films?|series|shows|songs|albums)|best\s+(?:movies?|films?|series|shows)\s+of|net\s+worth|biography|interview\s+with|"
    r"years\s+ago|months\s+ago|trivia|behind\s+the\s+scenes|bloopers|deleted\s+scene|full\s+movie\s+out"
    r")\b",
    re.IGNORECASE,
)

_SOFT_PAST_RE = re.compile(
    r"\b(released\s+last\s+(?:month|year|week)|box\s+office)\b",
    re.IGNORECASE,
)

# Keep older announced-but-unreleased projects + ALL 2027, 2028, 2029, 2030, and beyond future projects!
_FUTURE_OVERRIDE_RE = re.compile(
    r"\b(upcoming|postponed?|delay(?:ed|s)?|pending|reschedul(?:ed|e)|pushed\s+back|new\s+release\s+date|await(?:ed|ing)|yet\s+to|unreleased|no\s+release\s+date|release\s+date\s+(?:tba|awaited|pending)|coming\s+soon|to\s+start|scheduled\s+for|in\s+production|20(?:2[7-9]|3\d)|plans?\s+to|planning\s+to|in\s+talks|announced\s+for|next\s+(?:movie|film|project|schedule)|ott\s+rights|digital\s+rights)\b",
    re.IGNORECASE,
)

_EXPLICIT_DATE_FORMATS = (
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %d %Y",
    "%b %d %Y",
    "%d %B %Y",
    "%d %b %Y",
    "%Y-%m-%d",
)


def _is_rumour_text(text: str, category: str = "") -> bool:
    if category == "rumour":
        return True
    return bool(_RUMOUR_PATTERNS.search(text or "") or _DISCUSSION_PATTERNS.search(text or "") or _PLAN_PATTERNS.search(text or "") or _REPORT_PATTERNS.search(text or ""))


def _parse_release_date_obj(raw_date: str) -> tuple[datetime.date | None, bool]:
    s = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", (raw_date or "").strip(), flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s)
    if not s:
        return None, False
    for fmt_str in _EXPLICIT_DATE_FORMATS:
        try:
            return datetime.datetime.strptime(s, fmt_str).date(), True
        except ValueError:
            continue
    return None, False


_RELIABLE_SOURCE_RE = re.compile(
    r"\b("
    r"variety|deadline|hollywood\s+reporter|indiewire|screen\s+daily|collider|ign|empire|bbc|reuters|associated\s+press|"
    r"the\s+guardian|new\s+york\s+times|the\s+hindu|indian\s+express|times\s+of\s+india|hindustan\s+times|ndtv|"
    r"film\s+companion|pinkvilla|bollywood\s+hungama|cinema\s+express|ottplay|binged|what's\s+on\s+netflix|whats-on-netflix|tudum|justwatch|mathrubhumi|manorama|onmanorama|"
    r"news18|mint|india\s+today|koimoi|sacnilk|galatta|123telugu|gulte|greatandhra|tmdb|official|"
    r"economic\s+times|the\s+week|esquire\s+india|moneycontrol|hans\s+india|medianews4u|mediabrief|adgully|news9live|"
    r"telegraph\s+india|deccan\s+herald|indian\s+television|the\s+news\s+mill|new\s+indian\s+express|"
    r"netflix|prime\s+video|amazon|jiohotstar|hotstar|disney|sonyliv|zee5|apple\s+tv|warner\s+bros|sony\s+pictures|"
    r"universal|paramount|a24|hombale|lyca|mythri|sun\s+pictures|dharma|yash\s+raj"
    r")\b",
    re.IGNORECASE,
)

_FORBIDDEN_GENERIC_VALUES = (
    "released / check source",
    "date tba / check source",
    "check source",
    "released/check source",
)

_EVENT_CATEGORIES = ("events", "celebrations", "awards", "festivals", "promotions")
_MUSIC_CATEGORIES = ("song", "teaser", "trailer")
_PROJECT_CATEGORIES = ("director", "actors", "production")

_EXPLICIT_DAY_MONTH_FORMATS = ("%B %d", "%b %d", "%d %B", "%d %b")


def _extract_source_tier(source_name: str, url: str = "") -> str:
    src = f"{source_name or ''} {url or ''}".strip()
    if not src:
        return "unverified"
    if re.search(r"\b(official|tmdb|netflix|prime\s+video|jiohotstar|sonyliv|zee5|apple\s+tv|hombale|lyca|mythri|sun\s+pictures|dharma|yash\s+raj|warner\s+bros|disney|universal|paramount|sony\s+pictures|a24)\b", src, re.I):
        return "official"
    if _RELIABLE_SOURCE_RE.search(src):
        return "reliable"
    if url.lower().startswith("http://") or url.lower().startswith("https://"):
        return "standard"
    return "unverified"


def _classify_domain(category: str = "", headline: str = "", is_ott: bool = False) -> str:
    """Separate validation domain: 'ott', 'music', 'events', 'projects', or 'theatrical'."""
    c = (category or "").strip().lower()
    if c == "ott" or is_ott:
        return "ott"
    if c in _MUSIC_CATEGORIES:
        return "music"
    if c in _EVENT_CATEGORIES:
        return "events"
    if c in _PROJECT_CATEGORIES:
        return "projects"
    h = headline or ""
    if bool(_OTT_CONFIRMED_RE.search(h)) and not re.search(r"\b(in\s+theatr(?:e|es)\s+(?:now|today|on)|theatrical\s+release\s+date)\b", h, re.I):
        return "ott"
    return "theatrical"


def _infer_date_with_year(raw_date: str, headline: str = "") -> tuple[datetime.date | None, bool]:
    """Parse date using dynamic Asia/Kolkata year.
    When only day+month are given (no year), infer current IST year if >= today;
    infer next year ONLY if headline shows explicit future intent and no past release verb."""
    parsed, has_year = _parse_release_date_obj(raw_date)
    if parsed and has_year:
        return parsed, True
    s = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", (raw_date or "").strip(), flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s)
    if not s:
        return None, False
    today = _ist_today()
    for fmt_str in _EXPLICIT_DAY_MONTH_FORMATS:
        try:
            dt_no_yr = datetime.datetime.strptime(s, fmt_str).date()
            cand = datetime.date(today.year, dt_no_yr.month, dt_no_yr.day)
            if cand < today:
                has_future_intent = bool(re.search(
                    r"\b(upcoming|will\s+release|to\s+release|to\s+stream|will\s+stream|premieres?\s+on|scheduled\s+(?:for|on)|releasing\s+on|coming\s+on|hits?\s+(?:theatr(?:e|es)|netflix|prime|hotstar|jiohotstar|sonyliv|zee5)|postponed\s+to|delayed\s+to|moved\s+to|shifted\s+to|next\s+year)\b",
                    headline or "",
                    re.I,
                ))
                has_past_verb = bool(re.search(
                    r"\b(released\s+on|held\s+on|concluded\s+on|premiered\s+on|dropped\s+on|out\s+on|streaming\s+since)\b",
                    headline or "",
                    re.I,
                ))
                if has_future_intent and not has_past_verb:
                    return datetime.date(today.year + 1, dt_no_yr.month, dt_no_yr.day), True
            return cand, False
        except ValueError:
            continue
    return None, False


def _extract_ott_future_date(headline: str) -> str:
    """Extract the OTT-specific streaming date clause from a headline, ignoring past theatrical dates."""
    date_tok = r"(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+20\d{2})?|\d{1,2}(?:st|nd|rd|th)?\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:,?\s+20\d{2})?)"
    m = re.search(
        rf"\b(?:will\s+stream|to\s+stream|streaming\s+(?:from|starts?|begins?|on)|ott\s+(?:release|premiere|debut)(?:\s+date)?(?:\s+is|\s+on|\s+from)?|premieres?\s+on|hits?\s+(?:netflix|prime(?:\s+video)?|jiohotstar|hotstar|sonyliv|zee5|aha|apple\s*tv\+?|max|hulu|disney\+?))[^.;|]{{0,35}}?({date_tok})",
        headline or "",
        re.IGNORECASE,
    )
    return m.group(1).strip().title() if m else ""


def _verify_ott_independent(headline: str, rel_date_str: str = "") -> tuple[bool, str]:
    """Verify OTT status INDEPENDENTLY from theatrical release!
    A movie already released in theatres CAN still be accepted if its OTT release is genuinely future or TBA.
    Returns (is_already_released_on_ott, reason)."""
    text = (headline or "").strip()
    if _OTT_RELEASED_RE.search(text):
        return True, "already_streaming_on_ott"
    today = _ist_today()
    ott_cand = _extract_ott_future_date(text)
    if ott_cand:
        ott_dt, _ = _infer_date_with_year(ott_cand, text)
        if ott_dt and ott_dt < today:
            return True, f"ott_date_past:{ott_dt.isoformat()}"
        if ott_dt and ott_dt >= today:
            return False, "ott_date_future"
    # Check OTT rights acquired / date pending / OTT postponed (still future/pending!)
    if _OTT_RIGHTS_RE.search(text) or _OTT_DATE_PENDING_RE.search(text):
        return False, "ott_pending_or_rights"
    ev_ok, _, new_dt = _extract_postponement_evidence(text)
    if ev_ok:
        if new_dt:
            p_new, _ = _infer_date_with_year(new_dt, text)
            if p_new and p_new < today:
                return True, f"ott_postponed_new_date_past:{p_new.isoformat()}"
        return False, "ott_postponed_verified"
    # If rel_date_str was extracted from the headline, check if it was attached to a past theatrical mention
    if rel_date_str and _has_confirmed_date(rel_date_str):
        theat_past = re.search(
            rf"\b(?:released|hit|came\s+out)\s+in\s+theatr(?:e|es)\s+(?:on\s+)?{re.escape(rel_date_str)}\b",
            text,
            re.IGNORECASE,
        )
        if theat_past:
            # The date refers to theatrical release, NOT OTT — allow if headline has OTT intent!
            return False, "theatrical_date_separate_from_ott"
        parsed_rel, has_yr = _infer_date_with_year(rel_date_str, text)
        if parsed_rel and has_yr and parsed_rel < today:
            return True, f"ott_release_date_past:{parsed_rel.isoformat()}"
    return False, "ott_valid"


def _is_already_released(
    headline: str,
    release_date_str: str = "",
    category: str = "",
    is_ott: bool = False,
) -> bool:
    """STRICT GLOBAL RULE: Skip anything ALREADY released, completed, held, cancelled, or dated before IST today.
    Theatrical and OTT are checked INDEPENDENTLY so future OTT releases of theatrical films are ALLOWED."""
    text = (headline or "").strip()
    if not text:
        return True
    if _JUNK_CONTENT_RE.search(text):
        return True
    if _is_cancelled_text(text):
        return True

    domain = _classify_domain(category, text, is_ott=is_ott)
    if domain == "ott":
        ott_blocked, _ = _verify_ott_independent(text, release_date_str)
        return ott_blocked

    today = _ist_today()
    has_future_or_pending = (
        bool(_FUTURE_OVERRIDE_RE.search(text))
        or bool(_VERIFIED_POSTPONED_RE.search(text))
        or bool(_PENDING_RE.search(text))
    )

    # Check postponement new date: if explicitly postponed to a date already in the past, block it
    ev_ok, _, new_dt = _extract_postponement_evidence(text)
    if ev_ok and new_dt:
        p_new, _ = _infer_date_with_year(new_dt, text)
        if p_new and p_new < today:
            return True
    elif not ev_ok and _VERIFIED_POSTPONED_RE.search(text) and new_dt:
        p_new, _ = _infer_date_with_year(new_dt, text)
        if p_new and p_new < today:
            return True

    # Block already-released / already-held / already-completed across theatrical, music, events, projects
    if _ALREADY_DONE_OR_RELEASED_RE.search(text):
        if not (
            ev_ok
            or bool(_PENDING_RE.search(text))
            or bool(re.search(r"\b(yet\s+to|still\s+pending|2027|2028|2029)\b", text, re.I))
        ):
            return True

    if _SOFT_PAST_RE.search(text) and not has_future_or_pending:
        return True

    parsed, has_year = _infer_date_with_year(release_date_str, text)
    if parsed and has_year and parsed < today and not (ev_ok or bool(_PENDING_RE.search(text))):
        return True
    if parsed and not has_year and parsed < today and not has_future_or_pending:
        return True

    rel_on = re.search(
        r"\b(?:released|held|concluded|premiered)\s+on\s+((?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+20\d{2})?|\d{1,2}(?:st|nd|rd|th)?\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:,?\s+20\d{2})?)",
        text,
        re.IGNORECASE,
    )
    if rel_on and not (ev_ok or bool(_PENDING_RE.search(text))):
        cand = rel_on.group(1)
        p_dt, _ = _infer_date_with_year(cand, text)
        if p_dt and p_dt < today:
            return True
    return False

_OTT_PLATFORMS = [
    ("JioHotstar", ("jiohotstar", "jio hotstar", "disney+ hotstar", "hotstar", "jiocinema", "jio cinema")),
    ("Netflix", ("netflix",)),
    ("Prime Video", ("prime video", "amazon prime", "amazon prime video")),
    ("SonyLIV", ("sonyliv", "sony liv")),
    ("ZEE5", ("zee5", "zee 5")),
    ("Sun NXT", ("sun nxt", "sunnxt")),
    ("ManoramaMAX", ("manoramamax", "manorama max")),
    ("Aha", ("aha video", " aha ", "on aha", "aha telugu", "aha tamil")),
    ("Apple TV+", ("apple tv+", "apple tv plus", "apple tv")),
    ("Disney+", ("disney+", "disney plus")),
    ("Max", ("hbo max", " max ")),
    ("Hulu", ("hulu",)),
    ("Lionsgate Play", ("lionsgate play",)),
    ("Saina Play", ("saina play",)),
    ("Simply South", ("simply south",)),
    ("ETV Win", ("etv win",)),
    ("Hoichoi", ("hoichoi",)),
    ("Chaupal", ("chaupal",)),
    ("Stage", (" stage ott", "on stage app")),
    ("Crunchyroll", ("crunchyroll",)),
    ("Viki", ("rakuten viki", " on viki", " viki ")),
    ("TVING", ("tving",)),
    ("MUBI", ("mubi",)),
    ("Peacock", ("peacock",)),
    ("Paramount+", ("paramount+", "paramount plus")),
]

_DATE_PATTERNS = [
    re.compile(
        r"\b((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2}(?:,?\s*20\d{2})?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*(?:,?\s*20\d{2})?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(this weekend|this friday|this week|next week|tomorrow|today|now streaming)\b", re.IGNORECASE),
]

_NOISE_TAIL = re.compile(
    r"\s*(?:-|\||:|–|—)\s*(?:ott|netflix|prime|hotstar|jiohotstar|sonyliv|zee5|when|where|to watch|release date|announced|confirmed|streaming|box office|review|trailer).*$",
    re.IGNORECASE,
)


def _detect_platforms(text: str) -> str:
    low = f" {text.lower()} "
    found: list[str] = []
    for label, needles in _OTT_PLATFORMS:
        if any(n in low for n in needles) and label not in found:
            found.append(label)
    return " / ".join(found[:3]) if found else ""


_LANG_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("Malayalam", ("malayalam", "mollywood")),
    ("Tamil", ("tamil", "kollywood")),
    ("Telugu", ("telugu", "tollywood")),
    ("Hindi", ("hindi", "bollywood")),
    ("Kannada", ("kannada", "sandalwood")),
    ("Bengali", ("bengali", "bangla")),
    ("Marathi", ("marathi",)),
    ("Punjabi", ("punjabi",)),
    ("Gujarati", ("gujarati",)),
    ("Odia", ("odia", "oriya")),
    ("Assamese", ("assamese",)),
    ("Korean", ("korean", "k-drama", "kdrama")),
    ("Japanese", ("japanese", "anime", "j-drama", "jdrama")),
    ("Spanish", ("spanish",)),
    ("French", ("french",)),
    ("German", ("german",)),
    ("Italian", ("italian",)),
    ("Chinese", ("chinese", "mandarin")),
    ("Cantonese", ("cantonese",)),
    ("Thai", ("thai",)),
    ("Indonesian", ("indonesian",)),
    ("Turkish", ("turkish",)),
    ("Arabic", ("arabic",)),
    ("Persian", ("persian", "farsi")),
    ("Russian", ("russian",)),
    ("Portuguese", ("portuguese",)),
    ("Polish", ("polish",)),
    ("Swedish", ("swedish",)),
    ("Danish", ("danish",)),
    ("Norwegian", ("norwegian",)),
    ("Dutch", ("dutch",)),
    ("English", ("english", "hollywood")),
]

_TMDB_LANG_MAP: dict[str, str] = {
    "ml": "Malayalam", "ta": "Tamil", "te": "Telugu", "hi": "Hindi",
    "kn": "Kannada", "bn": "Bengali", "mr": "Marathi", "pa": "Punjabi",
    "gu": "Gujarati", "or": "Odia", "as": "Assamese", "en": "English",
    "ko": "Korean", "ja": "Japanese", "es": "Spanish", "fr": "French",
    "de": "German", "it": "Italian", "zh": "Chinese", "cn": "Cantonese",
    "th": "Thai", "id": "Indonesian", "tr": "Turkish", "ar": "Arabic",
    "fa": "Persian", "ru": "Russian", "pt": "Portuguese", "pl": "Polish",
    "sv": "Swedish", "da": "Danish", "no": "Norwegian", "nl": "Dutch",
}

_INDIAN_LANGS = {
    "Malayalam", "Tamil", "Telugu", "Hindi", "Kannada",
    "Bengali", "Marathi", "Punjabi", "Gujarati", "Odia", "Assamese",
}

_COUNTRY_FLAGS: list[tuple[str, str, tuple[str, ...]]] = [
    ("🇮🇳", "India", ("india", "indian", "bollywood", "mollywood", "kollywood", "tollywood", "sandalwood", "pan-india", "pan india", "kerala", "chennai", "hyderabad", "mumbai")),
    ("🇰🇷", "South Korea", ("south korea", "korea", "korean", "k-drama", "kdrama")),
    ("🇯🇵", "Japan", ("japan", "japanese", "anime", "j-drama", "jdrama")),
    ("🇬🇧", "UK", ("united kingdom", "british", "uk film", "england")),
    ("🇺🇸", "USA", ("united states", "usa", "hollywood", "american")),
    ("🇫🇷", "France", ("france", "french")),
    ("🇪🇸", "Spain", ("spain", "spanish")),
    ("🇩🇪", "Germany", ("germany", "german")),
    ("🇮🇹", "Italy", ("italy", "italian")),
    ("🇨🇳", "China", ("china", "chinese", "mandarin")),
    ("🇭🇰", "Hong Kong", ("hong kong", "cantonese")),
    ("🇹🇭", "Thailand", ("thailand", "thai")),
    ("🇮🇩", "Indonesia", ("indonesia", "indonesian")),
    ("🇹🇷", "Turkey", ("turkey", "turkish")),
    ("🇮🇷", "Iran", ("iran", "iranian", "persian", "farsi")),
    ("🇧🇷", "Brazil", ("brazil", "brazilian")),
    ("🇲🇽", "Mexico", ("mexico", "mexican")),
    ("🇵🇹", "Portugal", ("portugal", "portuguese")),
    ("🇷🇺", "Russia", ("russia", "russian")),
    ("🇵🇱", "Poland", ("poland", "polish")),
    ("🇨🇦", "Canada", ("canada", "canadian")),
    ("🇦🇺", "Australia", ("australia", "australian")),
    ("🇸🇪", "Sweden", ("sweden", "swedish")),
    ("🇩🇰", "Denmark", ("denmark", "danish")),
    ("🇳🇴", "Norway", ("norway", "norwegian")),
    ("🇳🇱", "Netherlands", ("netherlands", "dutch")),
    ("🇪🇬", "Egypt", ("egypt", "arabic")),
]

_ISO_COUNTRY_FLAG: dict[str, tuple[str, str]] = {
    "IN": ("🇮🇳", "India"), "US": ("🇺🇸", "USA"), "GB": ("🇬🇧", "UK"),
    "KR": ("🇰🇷", "South Korea"), "JP": ("🇯🇵", "Japan"), "FR": ("🇫🇷", "France"),
    "ES": ("🇪🇸", "Spain"), "DE": ("🇩🇪", "Germany"), "IT": ("🇮🇹", "Italy"),
    "CN": ("🇨🇳", "China"), "HK": ("🇭🇰", "Hong Kong"), "TH": ("🇹🇭", "Thailand"),
    "ID": ("🇮🇩", "Indonesia"), "TR": ("🇹🇷", "Turkey"), "IR": ("🇮🇷", "Iran"),
    "BR": ("🇧🇷", "Brazil"), "MX": ("🇲🇽", "Mexico"), "PT": ("🇵🇹", "Portugal"),
    "RU": ("🇷🇺", "Russia"), "PL": ("🇵🇱", "Poland"), "CA": ("🇨🇦", "Canada"),
    "AU": ("🇦🇺", "Australia"), "SE": ("🇸🇪", "Sweden"), "DK": ("🇩🇰", "Denmark"),
    "NO": ("🇳🇴", "Norway"), "NL": ("🇳🇱", "Netherlands"), "EG": ("🇪🇬", "Egypt"),
}

_LANG_DEFAULT_COUNTRY: dict[str, tuple[str, str]] = {
    "Korean": ("🇰🇷", "South Korea"), "Japanese": ("🇯🇵", "Japan"),
    "Spanish": ("🇪🇸", "Spain"), "French": ("🇫🇷", "France"),
    "German": ("🇩🇪", "Germany"), "Italian": ("🇮🇹", "Italy"),
    "Chinese": ("🇨🇳", "China"), "Cantonese": ("🇭🇰", "Hong Kong"),
    "Thai": ("🇹🇭", "Thailand"), "Indonesian": ("🇮🇩", "Indonesia"),
    "Turkish": ("🇹🇷", "Turkey"), "Arabic": ("🇪🇬", "Arabic World"),
    "Persian": ("🇮🇷", "Iran"), "Russian": ("🇷🇺", "Russia"),
    "Portuguese": ("🇧🇷", "Brazil"), "Polish": ("🇵🇱", "Poland"),
    "Swedish": ("🇸🇪", "Sweden"), "Danish": ("🇩🇰", "Denmark"),
    "Norwegian": ("🇳🇴", "Norway"), "Dutch": ("🇳🇱", "Netherlands"),
    "English": ("🇺🇸", "USA"),
}

_INDIAN_PLATFORMS = {"JioHotstar", "SonyLIV", "ZEE5", "Aha", "Sun NXT", "ManoramaMAX"}


def _detect_languages_list(text: str) -> list[str]:
    low = (text or "").lower()
    found: list[str] = []
    for label, needles in _LANG_RULES:
        for n in needles:
            if re.search(rf"\b{re.escape(n)}\b", low):
                if label not in found:
                    found.append(label)
                break
    return found


def _infer_meta_lang_and_country(
    text: str,
    platform: str = "",
    raw_languages: str = "",
    raw_country: str = "",
    tmdb_orig_lang: str = "",
) -> tuple[str, str, str]:
    """Returns (release_languages_str, og_language_str, country_flag_label)."""
    detected = _detect_languages_list(f"{raw_languages} {text}")
    og_lang = ""
    if tmdb_orig_lang:
        og_lang = _TMDB_LANG_MAP.get(tmdb_orig_lang.lower().strip(), tmdb_orig_lang.upper())
    elif raw_languages:
        first_part = raw_languages.split(",")[0].strip()
        if first_part and first_part.upper() != "N/A":
            og_lang = first_part
    if not og_lang and detected:
        og_lang = detected[0]
    if og_lang and og_lang not in detected:
        detected.insert(0, og_lang)

    if detected:
        langs_str = ", ".join(detected[:6])
    elif re.search(r"\b(pan[-\s]?india|multi[-\s]?lang\w*)\b", (text or "").lower()):
        langs_str = "Multi-Language (Pan-India)"
        if not og_lang:
            og_lang = "Indian"
    else:
        langs_str = "TBA"
    if not og_lang:
        og_lang = langs_str if langs_str != "TBA" else "TBA"

    # Country & flag resolution (prioritize India explicitly!)
    low_country = (raw_country or "").lower()
    low_text = (text or "").lower()
    flag, country_name = "", ""
    # Check ISO country code first (e.g. "IN", "US")
    if raw_country and raw_country.strip().upper() in _ISO_COUNTRY_FLAG:
        flag, country_name = _ISO_COUNTRY_FLAG[raw_country.strip().upper()]
    if not flag and low_country:
        for fl, nm, needles in _COUNTRY_FLAGS:
            if any(re.search(rf"\b{re.escape(n)}\b", low_country) for n in needles):
                flag, country_name = fl, nm
                break
    if not flag and og_lang in _INDIAN_LANGS:
        flag, country_name = "🇮🇳", "India"
    if not flag and any(l in _INDIAN_LANGS for l in detected):
        flag, country_name = "🇮🇳", "India"
    if not flag and any(p in (platform or "") for p in _INDIAN_PLATFORMS):
        flag, country_name = "🇮🇳", "India"
    if not flag:
        for fl, nm, needles in _COUNTRY_FLAGS:
            if any(re.search(rf"\b{re.escape(n)}\b", low_text) for n in needles):
                flag, country_name = fl, nm
                break
    if not flag and og_lang in _LANG_DEFAULT_COUNTRY:
        flag, country_name = _LANG_DEFAULT_COUNTRY[og_lang]
    if not flag:
        flag, country_name = "🌐", "International"

    return langs_str, og_lang, f"{flag} {country_name}"


def _extract_release_date(text: str) -> str:
    t = text or ""
    for pat in _DATE_PATTERNS:
        m = pat.search(t)
        if m:
            return m.group(1).strip().title()
    # Preserve quarter/season/festival window + future year WITHOUT inventing a fake exact date!
    win_m = re.search(
        r"\b((?:summer|winter|spring|fall|autumn|early|mid|late|q[1-4]|diwali|onam|eid|pongal|christmas|sankranti|vishu|new\s+year)\s+20(?:2[7-9]|3\d))\b",
        t,
        re.IGNORECASE,
    )
    if win_m:
        return f"{win_m.group(1).strip().title()} (Tentative)"
    # Preserve bare future year (2027+) explicitly as Date TBA — never fabricate month/day!
    yr_m = re.search(r"\b(?:in|for|release\s+in|releasing\s+in|slated\s+for|set\s+for|coming\s+in|scheduled\s+for)\s+(20(?:2[7-9]|3\d))\b", t, re.IGNORECASE)
    if yr_m:
        return f"{yr_m.group(1)} (Date TBA)"
    return ""


def _strip_source_suffix(title: str) -> str:
    parts = re.split(r"\s+-\s+", title)
    if len(parts) > 1 and len(parts[-1]) <= 40:
        return " - ".join(parts[:-1]).strip()
    return title.strip()


_GENERIC_QUERY_RE = re.compile(
    r"\b("
    r"top\s*\d+|best\s+\w+|worst\s+\w+|list\s+of|what\s+to\s+watch|roundup|"
    r"ott\s+releases?|new\s+releases?|this\s+(?:week|friday|weekend|month)|next\s+(?:week|friday|month)|"
    r"movies?\s+releasing|releasing\s+(?:this|today|tomorrow)|streaming\s+now|now\s+streaming|"
    r"box\s+office|upcoming\s+(?:movies?|films?|releases?)|watch\s+online|full\s+movie|"
    r"(?:malayalam|tamil|telugu|hindi|kannada|english|hollywood|bollywood|mollywood|kollywood|tollywood|sandalwood|korean|indian|south)\s+(?:movies?|films?|releases?|cinema|songs?|trailers?|teasers?)|"
    r"netflix|prime\s+video|amazon\s+prime|jiohotstar|hotstar|jiocinema|sonyliv|zee5|apple\s+tv|hulu|disney\+?|"
    r"trailer\s+review|teaser\s+review|movie\s+review|first\s+look\s+poster|release\s+date"
    r")\b",
    re.IGNORECASE,
)

_VIDEO_GAME_RE = re.compile(
    r"\b("
    r"gta\s*(?:6|vi|5|v|4|iv|online|san\s+andreas|vice\s+city)?|grand\s+theft\s+auto|rockstar\s+games?|"
    r"video\s+games?|gaming|gamer[s]?|playstation|ps5|ps4|xbox|nintendo|switch\s*2|steam(?:\s+deck)?|"
    r"epic\s+games|ubisoft|ea\s+sports|activision|blizzard|capcom|bethesda|square\s+enix|sega|bandai\s+namco|"
    r"call\s+of\s+duty|fortnite|minecraft|elden\s+ring|cyberpunk\s*2077|red\s+dead|assassin'?s\s+creed|"
    r"zelda|mario\s+(?:kart|party|bros\s+game)|pokemon\s+(?:go|scarlet|violet|legends|game)|valorant|league\s+of\s+legends|"
    r"hollow\s+knight|silksong|the\s+witcher\s*4|metal\s+gear|resident\s+evil\s+game|god\s+of\s+war\s+game|"
    r"esports|e-sports|dlc|patch\s+notes|gameplay|console\s+(?:release|launch|version|exclusive)|pc\s+(?:release|version|port)|"
    r"open[-\s]?world\s+game|single[-\s]?player|multiplayer|co[-\s]?op|battle\s+royale|game\s+pass|game\s+awards|goty|"
    r"unreal\s+engine|ray\s+tracing|60\s*fps|30\s*fps|preorder\s+game|pre-order\s+bonus|fifa\s*2[4-9]|ea\s+fc\s*2[4-9]"
    r")\b",
    re.IGNORECASE,
)

_NON_CINEMA_TOPIC_RE = re.compile(
    r"\b("
    r"iphone|ipad|macbook|samsung\s+galaxy|android\s+update|ios\s+\d+|"
    r"cricket|ipl\b|t20\s+world\s+cup|premier\s+league|nfl\b|nba\b|formula\s*1|\bf1\s+race|wwe\b|ufc\b|"
    r"election[s]?|parliament|congress\s+party|stock\s+market|crypto|bitcoin|ethereum|"
    r"manga\s+chapter|comic\s+issue|graphic\s+novel|podcast\s+episode"
    r")\b",
    re.IGNORECASE,
)

_EXPLICIT_SCREEN_ADAPT_RE = re.compile(
    r"\b(movie|film|cinema|live[-\s]?action\s+(?:movie|film|series|adaptation)|animated\s+(?:movie|film)|web\s+series|tv\s+series|ott|netflix|prime\s+video|jiohotstar|disney\+|hbo|max|apple\s+tv\+|theatr(?:e|es))\b",
    re.IGNORECASE,
)

_HARD_GAMING_ONLY_RE = re.compile(
    r"\b(gta\s*(?:6|vi|5|v|online)|grand\s+theft\s+auto|rockstar\s+games?|ps5|ps4|xbox|nintendo|switch\s*2|steam(?:\s+deck)?|gameplay|dlc|patch\s+notes|console\s+release|single[-\s]?player|multiplayer|game\s+pass|esports|goty)\b",
    re.IGNORECASE,
)


def _is_non_cinema_item(text: str) -> bool:
    """Strictly block video games (e.g. GTA 6, PS5, Xbox, DLC) and non-cinema news.
    Allow a game franchise ONLY when explicitly announcing a movie/film/series adaptation
    with ZERO gameplay/console/Rockstar/DLC keywords."""
    t = text or ""
    if _HARD_GAMING_ONLY_RE.search(t):
        # Block GTA 6 / consoles / gameplay unless unmistakably a movie adaptation with NO game-launch words
        if re.search(r"\b(movie\s+adaptation|film\s+adaptation|live[-\s]?action\s+(?:movie|film|series)|animated\s+movie)\b", t, re.I) and not re.search(r"\b(gameplay|dlc|patch|console|ps5|ps4|xbox|steam|single[-\s]?player|multiplayer|game\s+pass)\b", t, re.I):
            return False
        return True
    if _VIDEO_GAME_RE.search(t):
        if _EXPLICIT_SCREEN_ADAPT_RE.search(t) and re.search(r"\b(adaptation|movie|film|series|directed\s+by|starring|cast\s+in)\b", t, re.I):
            return False
        return True
    if _NON_CINEMA_TOPIC_RE.search(t):
        if _EXPLICIT_SCREEN_ADAPT_RE.search(t) and re.search(r"\b(biopic|movie|film|series|documentary)\b", t, re.I):
            return False
        return True
    return False


def _parse_pub_date(pub_date_str: str) -> datetime.date | None:
    """Parse RFC-2822 RSS pubDate or ISO date/timestamp into an Asia/Kolkata calendar date."""
    raw = (pub_date_str or "").strip()
    if not raw:
        return None
    # Try ISO date / datetime first (e.g. 2026-12-31 or 2026-12-31T10:20:00Z)
    iso_m = re.match(r"^(20\d{2}-\d{2}-\d{2})(?:[T\s](\d{2}:\d{2}(?::\d{2})?)(Z|[+\-]\d{2}:?\d{2})?)?", raw)
    if iso_m:
        try:
            if iso_m.group(2):
                norm_iso = raw.replace("Z", "+00:00")
                dt = datetime.datetime.fromisoformat(norm_iso)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=datetime.timezone.utc)
                return dt.astimezone(_IST_TZ).date()
            return datetime.date.fromisoformat(iso_m.group(1))
        except Exception:
            pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(_IST_TZ).date()
    except Exception:
        return None


def _validate_news_pub_date(pub_date_str: str) -> tuple[bool, str, str]:
    """STRICT NEWS DATE CUTOFF:
    - Minimum eligible original publication date: 2027-01-01 (_MIN_NEWS_DATE).
    - Maximum eligible original publication date: dynamic _ist_today().
    - Unparseable / missing date => REJECT/HOLD (unverified_pub_date).
    Returns (allowed, reason, iso_date_str)."""
    p_dt = _parse_pub_date(pub_date_str)
    if p_dt is None:
        return False, "unverified_pub_date", ""
    iso = p_dt.isoformat()
    if p_dt < _MIN_NEWS_DATE:
        return False, f"before_cutoff_2026_12_31:{iso}", iso
    if p_dt > _ist_today():
        return False, f"future_pub_date:{iso}", iso
    return True, "ok", iso


def _is_stale_pub_date(pub_date_str: str, headline: str = "") -> bool:
    """Reject ANY article published before 2026-12-31, in the future, or without a verifiable pubDate."""
    ok, _, _ = _validate_news_pub_date(pub_date_str)
    return not ok


_CINEMA_RELEVANCE_RE = re.compile(
    r"\b("
    r"movie|film|cinema|ott|netflix|prime\s+video|amazon\s+prime|jiohotstar|hotstar|jiocinema|sonyliv|zee5|aha|sun\s*nxt|manoramamax|"
    r"streaming\s+(?:on|from|date|rights)|theatr(?:e|es|ical)|(?:movie|film|ott|song|teaser|trailer)\s+(?:release|teaser|trailer|album|soundtrack|ost|date)|"
    r"box\s+office|first\s+look|poster|director|actor|actress|cast|sequel|remake|biopic|web\s+series|tv\s+series|season\s+\d+|"
    r"apple\s+tv|hulu|disney\+?|hbo\s+max|mubi|peacock|paramount\+?|lionsgate|bollywood|mollywood|kollywood|tollywood|sandalwood|hollywood|k-?drama|anime|"
    r"audio\s+launch|music\s+launch|movie\s+launch|pre[-\s]?release|press\s+meet|fan\s+meet|movie\s+promotions?|promotional\s+tour|"
    r"silver\s+jubilee|success\s+(?:celebration|meet)|(?:50|100)\s*days?\s+celebration|movie\s+anniversary|"
    r"national\s+film\s+awards?|oscars?|filmfare|siima|iifa|bafta|golden\s+globes?|film\s+festival|cannes|iffi|iffk|sundance|tiff|venice\s+film|berlinale|"
    r"in\s+production|goes\s+on\s+floors|principal\s+photography|shooting\s+(?:begins?|starts?|underway|schedule)|first\s+single|lyric(?:al)?\s+video"
    r")\b",
    re.IGNORECASE,
)

_BAD_POSTER_MARKERS = ("nopicture", "no-image", "no_image", "placeholder", "default_avatar", "missing_poster")


def _norm_cmp(text: str) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    s = re.sub(r"^(?:the|a|an)\s+", "", s.strip())
    return re.sub(r"\s+", " ", s).strip()


def _extract_year_hint(text: str) -> int | None:
    m = re.search(r"\b(19\d{2}|20[0-3]\d)\b", text or "")
    if m:
        return int(m.group(1))
    return None


def _is_valid_poster_url(url: str) -> bool:
    u = (url or "").strip().lower()
    if not (u.startswith("https://") or u.startswith("http://")):
        return False
    return not any(bad in u for bad in _BAD_POSTER_MARKERS)


def _is_verified_movie_match(
    query: str,
    headline: str,
    movie: dict | None,
    expected_director: str = "",
) -> bool:
    """Strictly verify title similarity + release year + director cross-check before trusting any IMDb/OMDb data."""
    if not movie or not query:
        return False
    movie_title = str(movie.get("title") or "").strip()
    nq = _norm_cmp(query)
    nm = _norm_cmp(movie_title)
    if not nq or not nm or len(nq) < 2:
        return False

    # Title similarity gate (no fuzzy unrelated matches!)
    if nq != nm:
        q_tokens = [t for t in nq.split() if len(t) >= 2]
        m_tokens = set(t for t in nm.split() if len(t) >= 2)
        if not q_tokens or not m_tokens:
            return False
        matched = sum(1 for t in q_tokens if t in m_tokens)
        overlap = matched / max(1, len(q_tokens))
        if overlap < 0.85 or len(nm) > len(nq) + 12:
            return False
        # Avoid matching a 1-word query against a totally different multi-word title
        if len(q_tokens) == 1 and len(m_tokens) > 2:
            return False

    # Director disambiguation gate: never confuse two different films with the same title!
    exp_d = _norm_cmp(expected_director)
    mov_d = _norm_cmp(str(movie.get("director") or ""))
    if exp_d and mov_d:
        exp_toks = {t for t in exp_d.split() if len(t) >= 3}
        mov_toks = {t for t in mov_d.split() if len(t) >= 3}
        if exp_toks and mov_toks and not (exp_toks & mov_toks):
            return False

    # Year sanity gate: prevent old 1980s/2010s movie posters attaching to 2026/2027 news!
    hint_year = _extract_year_hint(headline)
    raw_my = str(movie.get("year") or "").strip()
    my_match = re.search(r"(\d{4})", raw_my)
    if my_match:
        movie_year = int(my_match.group(1))
        cur_year = _ist_today().year
        if hint_year is not None:
            if abs(movie_year - hint_year) > 1:
                return False
        else:
            if movie_year < cur_year - 2:
                return False
    return True


_CONTENT_CATEGORIES = frozenset({
    "series", "ott", "song", "events", "celebrations", "director", "actors",
    "production", "awards", "festivals", "promotions", "teaser", "trailer",
})


def _resolve_content_category(raw_cat: str, is_ott: bool = False, headline: str = "") -> str:
    """PERMANENT RULE: Category is content type ONLY.
    'pending' and 'postponed' MUST NEVER be returned as Category."""
    rc = (raw_cat or "").strip().lower()
    if rc in _CONTENT_CATEGORIES:
        return rc
    if is_ott:
        return "ott"
    # Detect explicit content category if raw_cat was 'pending'/'postponed'/'release'/'breaking'/'rumour'
    hl = headline or ""
    if rc in ("pending", "postponed", "release", "breaking", "rumour", ""):
        if re.search(r"\b(web\s+series|tv\s+series|season\s+\d+|mini[-\s]?series)\b", hl, re.I):
            return "series"
        if re.search(r"\b(official\s+trailer|trailer\s+(?:release|date|out|launch))\b", hl, re.I):
            return "trailer"
        if re.search(r"\b(official\s+teaser|teaser\s+(?:release|date|out|launch))\b", hl, re.I):
            return "teaser"
        if re.search(r"\b(audio\s+launch|pre[-\s]?release\s+event|music\s+launch)\b", hl, re.I):
            return "events"
        if re.search(r"\b(film\s+festival|cannes|iffi|iffk|sundance|venice|tiff|berlinale)\b", hl, re.I):
            return "festivals"
        if re.search(r"\b(oscars?|national\s+awards?|filmfare|bafta|emmys?|grammys?|nominations?)\b", hl, re.I):
            return "awards"
        if re.search(r"\b(album|single|soundtrack|bgm|music\s+director|composer)\b", hl, re.I) and not re.search(r"\b(movie\s+release|in\s+theatres)\b", hl, re.I):
            return "song"
    return "upcoming"  # BOT_CATEGORIES['upcoming'] => ('🎬', 'Movies')


def _resolve_update_type(
    cat: str,
    global_state: str,
    headline: str,
    rel_date: str,
    conf_tier: str,
    is_postponed: bool,
    aw_type: str = "",
    series_type: str = "",
) -> str:
    """Strictly separate Update Type (Announcement / Postponed / Delayed / Confirmed / Pending / etc.)
    from Category and Status."""
    if aw_type:
        return aw_type
    if series_type:
        return series_type
    hl = headline or ""
    if is_postponed or global_state == "postponed":
        return "Delayed" if re.search(r"\bdelayed?\b", hl, re.I) else "Postponed"
    if _has_confirmed_date(rel_date):
        if conf_tier == "confirmed":
            return "Confirmed"
        return "Release Date"
    if re.search(r"\b(announc(?:es?|ed|ement)|official|first\s+look|title\s+reveal|joins?|on\s+board|to\s+direct|to\s+star|pooja|goes\s+on\s+floors|teaser|trailer)\b", hl, re.I):
        return "Announcement"
    return "Pending"


_GENRE_LIST = (
    "Horror", "Thriller", "Action", "Comedy", "Drama", "Sci-Fi", "Science Fiction",
    "Romance", "Romantic", "Crime", "Mystery", "Fantasy", "Adventure", "Animation",
    "Animated", "Documentary", "Biopic", "Biography", "Musical", "Historical",
    "Period", "War", "Sports", "Family", "Survival", "Psychological", "Supernatural",
)
_GENRE_MATCH_RE = re.compile(
    r"\b(" + "|".join(re.escape(g) for g in _GENRE_LIST) + r")\b",
    re.IGNORECASE,
)


def _extract_crew_from_text(text: str) -> dict[str, str]:
    """Conservatively extract explicitly-stated crew roles and genres from verified source text.
    Never guesses or copies names from unrelated movies."""
    t = unescape(text or "")
    out: dict[str, str] = {
        "director": "",
        "producer": "",
        "music_director": "",
        "writer": "",
        "genre": "",
    }
    if not t:
        return out

    def _grab(patterns: list[str]) -> str:
        for pat in patterns:
            mm = re.search(pat, t, re.IGNORECASE)
            if mm:
                raw_nm = re.split(r"\b(?:and|with|for|under|to|in|on|from|while|who|which)\b|[,;.|\-–—]", mm.group(1), maxsplit=1)[0]
                cl = _clean_person_name(raw_nm)
                if cl:
                    return cl
        return ""

    out["director"] = _grab([
        r"\b(?:directed\s+by|helmed\s+by|director)\s+([A-Z][A-Za-z.\u2019'\-]+(?:\s+[A-Z][A-Za-z.\u2019'\-]+){0,3})",
    ])
    out["producer"] = _grab([
        r"\b(?:produced\s+by|bankrolled\s+by|producer)\s+([A-Z][A-Za-z.\u2019'\-]+(?:\s+[A-Z][A-Za-z.\u2019'\-]+){0,3})",
    ])
    out["music_director"] = _grab([
        r"\b(?:music\s+(?:composed\s+)?by|music\s+director|composer|score\s+by|soundtrack\s+by)\s+([A-Z][A-Za-z.\u2019'\-]+(?:\s+[A-Z][A-Za-z.\u2019'\-]+){0,3})",
    ])
    out["writer"] = _grab([
        r"\b(?:written\s+by|screenplay\s+by|story\s+by|writer|script\s+by)\s+([A-Z][A-Za-z.\u2019'\-]+(?:\s+[A-Z][A-Za-z.\u2019'\-]+){0,3})",
    ])

    found_genres: list[str] = []
    seen_g: set[str] = set()
    # Require genre word to appear near cinema context (e.g. 'horror thriller', 'action film', 'comedy drama')
    if re.search(r"\b(film|movie|cinema|series|drama|thriller|horror|comedy|action|sci[-\s]?fi|biopic|genre)\b", t, re.I):
        for gm in _GENRE_MATCH_RE.finditer(t):
            g_norm = gm.group(1).title()
            if g_norm == "Science Fiction":
                g_norm = "Sci-Fi"
            elif g_norm == "Romantic":
                g_norm = "Romance"
            elif g_norm == "Animated":
                g_norm = "Animation"
            elif g_norm == "Biography":
                g_norm = "Biopic"
            if g_norm.lower() not in seen_g:
                seen_g.add(g_norm.lower())
                found_genres.append(g_norm)
            if len(found_genres) >= 3:
                break
    out["genre"] = " / ".join(found_genres)
    return out


def _is_clean_movie_candidate(cand: str) -> bool:
    c = (cand or "").strip(" :,-–—|'")
    if len(c) < 2 or len(c) > 44:
        return False
    if re.fullmatch(r"[\d\s\W]+", c):
        return False
    if "'s " in c.lower() or "’s " in c.lower():
        return False
    if _GENERIC_QUERY_RE.search(c):
        return False
    return len(c.split()) <= 6


def _extract_movie_query(headline: str) -> str:
    clean = _strip_source_suffix(unescape(headline))
    # 1. Prefer explicitly quoted movie titles (highest accuracy in cinema/OTT headlines!)
    q_match = re.search(r"['\u2018\u2019\u201c\u201d\"]([A-Za-z0-9][A-Za-z0-9 :&'\-]{1,42})['\u2018\u2019\u201c\u201d\"]", clean)
    if q_match:
        cand = q_match.group(1).strip(" :-–—")
        if _is_clean_movie_candidate(cand):
            return cand
    # 2. Only extract unquoted titles when the headline uses clear structured patterns
    cand = re.sub(
        r"^(?:confirmed|official|breaking|exclusive|watch|review|update)[:\s\-]+",
        "",
        clean,
        flags=re.IGNORECASE,
    )
    cand = _NOISE_TAIL.sub("", cand)
    cand = re.sub(r"\s+(?:ott|movie|film|series|web series|season \d+|teaser|trailer|song|album|postponed?|delayed?|rescheduled?|pushed back|pending|awaited|release date).*$", "", cand, flags=re.IGNORECASE)
    cand = cand.strip(" :,-–—|'")
    if _is_clean_movie_candidate(cand) and len(cand.split()) <= 5:
        return cand
    return ""


def _make_update_key(category: str, unique_str: str) -> str:
    norm = re.sub(r"\s+", " ", unique_str.lower()).strip()
    return hashlib.sha1(f"{category}:{norm}".encode("utf-8")).hexdigest()[:24]


_DEDUP_NOISE_RE = re.compile(
    r"\b(official|confirmed|breaking|exclusive|update|news|report|reports|announces?|announced|announcement|movie|film|upcoming|next|release|date|releases|postponed|delayed|pending|tba|official\s+ott|streaming|netflix|prime\s+video|jiohotstar|hotstar|sonyliv|zee5|theatr(?:e|es))\b",
    re.IGNORECASE,
)


def _canonical_entity_key(title: str, item: dict | None = None) -> str:
    """Normalize headline/title into a stable entity key for cross-outlet deduplication."""
    if item:
        mq = str(item.get("movie_query") or "").strip()
        if mq and len(_norm_cmp(mq)) >= 3:
            return _norm_cmp(mq)
        dn = str(item.get("director_name") or "").strip()
        ans = [str(a).strip() for a in (item.get("actor_names") or []) if str(a).strip()]
        if dn and ans:
            return _norm_cmp(f"{dn} {' '.join(sorted(a.lower() for a in ans[:2]))}")
    s = _strip_source_suffix(unescape(title or ""))
    s = re.sub(r"\b20\d{2}\b", " ", s)
    s = _DEDUP_NOISE_RE.sub(" ", s)
    s = _norm_cmp(s)
    tokens = [t for t in s.split() if len(t) >= 2 or t.isdigit()]
    return " ".join(tokens[:5])


_GENERIC_RSS_SKIP_TITLES: frozenset[str] = frozenset({
    "here", "root", "there", "this", "that", "time", "home", "life", "love",
    "next", "last", "live", "news", "star", "hero", "king", "play", "game",
    "part", "full", "best", "back", "more", "good", "open", "free", "real",
    "true", "make", "take", "look", "show", "film", "movie", "song", "date",
    "year", "week", "days", "name", "plan", "talk", "wait", "over", "only",
    "just", "even", "both", "very", "much", "also", "such", "down", "into",
    "from", "with", "when", "what", "your", "them", "they", "will", "have",
    "been", "said", "says", "told", "after", "first", "world",
})

_OLD_YEAR_MENTION_RE = re.compile(r"\b(19\d{2}|20(?:0\d|1\d|2[0-5]))\b")


def _is_safe_entity_for_registry_or_rss(ent_key: str) -> bool:
    """Return False for empty, ultra-short, or generic single-word English titles (e.g. 'Here', 'Root')
    that match unrelated Google News headlines and falsely poison released_registry."""
    norm = _norm_cmp(ent_key)
    if not norm or len(norm) < 4:
        return False
    words = norm.split()
    if len(words) == 1 and words[0] in _GENERIC_RSS_SKIP_TITLES:
        return False
    return True


def _dedup_bucket(category: str = "", global_state: str = "", domain: str = "", has_date: bool = False) -> str:
    """Bucket updates so duplicate announcements collide across outlets/categories, while genuinely
    new developments (e.g. OTT after theatrical, verified postponement, or a new confirmed release-date
    announcement after an earlier undated project announcement) remain ALLOWED."""
    c = (category or "").strip().lower()
    st = (global_state or "").strip().lower()
    if st == "postponed":
        return "postponed"
    if c == "ott" or domain == "ott":
        return "ott_dated" if has_date else "ott_pending"
    if c == "teaser":
        return "teaser"
    if c == "trailer":
        return "trailer"
    if c == "song":
        return "music"
    if c == "series":
        return "series_dated" if has_date else "series_pending"
    if c in _EVENT_CATEGORIES:
        return "events_dated" if has_date else "events_pending"
    if c == "production":
        return "shooting"
    if c in ("director", "actors"):
        return "projects"
    return "theatrical_dated" if has_date else "theatrical_pending"


def _canonical_dedup_sig(item: dict) -> str:
    cat = str(item.get("category") or "upcoming")
    headline = str(item.get("headline") or item.get("title") or "")
    is_ott_item = (cat == "ott") or bool(item.get("ott_status")) or bool(_detect_platforms(str(item.get("platform") or "")))
    domain = _classify_domain(cat, headline, is_ott=is_ott_item)
    g_state = str(item.get("global_state") or "")
    if not g_state:
        ev_ok, _, _ = _extract_postponement_evidence(headline)
        g_state = "postponed" if ev_ok else ("pending" if not _has_confirmed_date(str(item.get("release_date") or "")) else "upcoming")
    entity = _canonical_entity_key(str(item.get("title") or headline), item=item)
    if not entity:
        entity = _norm_cmp(headline)[:32]
    rel_str = str(item.get("release_date") or "")
    has_dt = _has_confirmed_date(rel_str)
    return f"{entity}::{_dedup_bucket(cat, g_state, domain, has_date=has_dt)}"


def _corroborate_sources(items: list[dict]) -> None:
    """Count distinct independent outlets covering the same (entity, bucket) across fetched batch,
    AND detect genuine cross-source conflicts (different confirmed dates or postponed vs confirmed).
    Conflicting items are marked verification_conflict=True so the bot HOLDS them instead of guessing!"""
    sig_sources: dict[str, set[str]] = {}
    ed_records: dict[str, list[dict]] = {}
    for it in items:
        sig = _canonical_dedup_sig(it)
        src = str(it.get("source_name") or "").strip().lower() or "unknown"
        sig_sources.setdefault(sig, set()).add(src)
        ent = _canonical_entity_key(str(it.get("title") or it.get("headline") or ""), item=it)
        dom = _classify_domain(str(it.get("category") or "upcoming"), str(it.get("headline") or ""), is_ott=(str(it.get("category") or "") == "ott"))
        if ent and dom in ("theatrical", "ott", "series", "events"):
            ed_records.setdefault(f"{ent}::{dom}", []).append(it)
    for ed_key, group in ed_records.items():
        if len(group) < 2:
            continue
        dated_months: dict[str, set[str]] = {}
        states_seen: set[str] = set()
        for g in group:
            g_tier = _extract_source_tier(str(g.get("source_name") or ""), str(g.get("url") or ""))
            if g_tier not in ("official", "reliable"):
                continue
            g_st = str(g.get("global_state") or "")
            if g_st in ("upcoming", "postponed"):
                states_seen.add(g_st)
            rd = str(g.get("release_date") or "")
            if _has_confirmed_date(rd) and "tba" not in rd.lower():
                dt_obj, has_yr = _infer_date_with_year(rd, str(g.get("headline") or ""))
                if dt_obj and has_yr:
                    ym_key = f"{dt_obj.year}-{dt_obj.month:02d}"
                    dated_months.setdefault(ym_key, set()).add(str(g.get("source_name") or "").lower())
        # Conflict if reliable/official outlets report DIFFERENT release months/years (without one clearly postponed!)
        has_conflict = (len(dated_months) >= 2 and "postponed" not in states_seen)
        if has_conflict:
            for g in group:
                g["verification_conflict"] = True
                g["conflict_reason"] = f"conflicting_dates:{','.join(sorted(dated_months.keys()))}"
    for it in items:
        sig = _canonical_dedup_sig(it)
        srcs = sig_sources.get(sig) or set()
        it["corroborated_sources"] = max(1, len(srcs))


def verify_update_before_publish(
    item: dict,
    recent_posted: list[dict] | None = None,
    batch_sigs: set[str] | None = None,
) -> tuple[bool, str, dict]:
    """Final 10-Point Publishing Validation Gate executed BEFORE Telegram publishing.
    Returns (allowed, reason, verified_item_copy)."""
    v = dict(item or {})
    headline = str(v.get("headline") or v.get("title") or "").strip()
    title = str(v.get("title") or "").strip()
    url = str(v.get("url") or "").strip()
    raw_cat = str(v.get("category") or "upcoming").strip().lower()
    platform = str(v.get("platform") or "").strip()
    rel_date = str(v.get("release_date") or "").strip()
    src_name = str(v.get("source_name") or "").strip()

    # 1. Source-supported non-empty title & headline + strict cinema-only gate (NO video games like GTA 6!)
    if not title or len(title) < 2 or not headline:
        return False, "empty_title_or_headline", v
    if _is_non_cinema_item(f"{title} {headline} {v.get('overview') or ''}"):
        return False, "non_cinema_or_game", v
    if _JUNK_CONTENT_RE.search(headline):
        return False, "junk_non_update_content", v
    # Strict original news publication date check: 2026-12-31 <= pub_date <= today (IST)
    # Structured TMDB future release catalog items bypass news pub_date ONLY when release_date > today!
    is_catalog = (str(v.get("source_kind") or "") == "catalog") or url.startswith("https://www.themoviedb.org/")
    if not is_catalog:
        pd_ok, pd_why, pd_iso = _validate_news_pub_date(str(v.get("source_pub_date") or ""))
        if not pd_ok:
            if pd_why == "unverified_pub_date":
                return False, "held_unverified_pub_date", v
            return False, pd_why, v
        v["source_pub_date"] = pd_iso

    # 2. Valid source URL (must be http/https) and verified source tier
    parsed_url = urlparse(url)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
        return False, "invalid_source_url", v
    src_tier = _extract_source_tier(src_name, url)
    if src_tier == "unverified":
        return False, "unverified_source", v
    v["source_tier"] = src_tier

    # 3. Block distinct terminal statuses: CANCELLED, SHELVED, ABANDONED (never treated as UPCOMING/PENDING!)
    terminal = _detect_terminal_status(f"{headline} {v.get('overview') or ''}")
    if terminal:
        v["lifecycle_status"] = terminal
        return False, terminal.lower(), v

    # 4. Reject forbidden generic unverifiable placeholder strings
    if rel_date.lower() in _FORBIDDEN_GENERIC_VALUES or platform.lower() in _FORBIDDEN_GENERIC_VALUES:
        return False, "forbidden_generic_value", v

    # 5. Category & domain mapping (all 12 global categories supported)
    is_ott_item = (raw_cat == "ott") or bool(_detect_platforms(platform)) or bool(_OTT_CONFIRMED_RE.search(headline)) or bool(v.get("ott_status"))
    domain = _classify_domain(raw_cat, headline, is_ott=is_ott_item)
    v["validation_domain"] = domain

    # 6. Independent per-domain release/completion verification (theatrical vs OTT vs music vs events vs projects)
    if domain == "ott":
        ott_blocked, ott_reason = _verify_ott_independent(headline, rel_date)
        if ott_blocked:
            v["lifecycle_status"] = "RELEASED"
            return False, f"released:{ott_reason}", v
        ott_cand = _extract_ott_future_date(headline)
        if ott_cand:
            rel_date = ott_cand
            v["release_date"] = ott_cand
        elif ott_reason in ("theatrical_date_separate_from_ott", "ott_pending_or_rights"):
            rel_date = "Date Pending / TBA"
            v["release_date"] = rel_date
    else:
        if _is_already_released(headline, rel_date, category=raw_cat, is_ott=False):
            v["lifecycle_status"] = "RELEASED"
            return False, f"released:{domain}", v

    # 7. Strict postponement verification (never publish postponement rumours or past new dates as POSTPONED)
    conf_tier, _ = _detect_confirmation_tier(headline, raw_cat)
    v["conf_tier"] = conf_tier
    v["is_rumour"] = conf_tier in ("rumour", "discussion", "plan", "report")
    ev_ok, orig_dt, new_dt = _extract_postponement_evidence(headline)
    claimed_postponed = (raw_cat == "postponed") or (str(v.get("global_state") or "") == "postponed") or bool(v.get("is_postponed"))
    if claimed_postponed and not ev_ok:
        # Downgrade unverified / rumoured postponement (NEVER publish as POSTPONED, and NEVER set Category='pending'!)
        v["is_postponed"] = False
        eff_content_cat = _resolve_content_category(raw_cat, is_ott=is_ott_item, headline=headline)
        v["category"] = eff_content_cat
        if _has_confirmed_date(rel_date) and not _POSTPONEMENT_RUMOUR_RE.search(headline):
            v["is_pending"] = False
            v["global_state"] = "upcoming"
        else:
            v["is_pending"] = True
            v["global_state"] = "pending"
            if not _has_confirmed_date(rel_date):
                v["release_date"] = "Date Pending / TBA"
    elif ev_ok:
        if new_dt:
            p_new, _ = _infer_date_with_year(new_dt, headline)
            if p_new and (p_new < _MIN_RELEASE_DATE or p_new < _ist_today()):
                return False, "postponed_new_date_past", v
            v["release_date"] = new_dt
        v["is_postponed"] = True
        v["is_pending"] = False
        v["global_state"] = "postponed"
        v["category"] = _resolve_content_category(raw_cat, is_ott=is_ott_item, headline=headline)
        v["original_date"] = orig_dt
        v["new_date"] = new_dt
    else:
        v["is_postponed"] = False
        v["global_state"] = _classify_global_state(False, rel_date, conf_tier, headline)
        v["is_pending"] = (v["global_state"] == "pending")
        v["category"] = _resolve_content_category(raw_cat, is_ott=is_ott_item, headline=headline)

    # 8. STRICT RELEASE DATE FILTER: Minimum eligible release date is 01-01-2027 (_MIN_RELEASE_DATE) AND >= today (IST)
    # 01-01-2027 onwards => ALLOWED; 31-12-2026 or earlier => REJECTED; past date => NEVER Upcoming!
    eff_rel_check = str(v.get("release_date") or "")
    if _has_confirmed_date(eff_rel_check):
        d_obj, d_has_yr = _infer_date_with_year(eff_rel_check, headline)
        if d_obj:
            ott_separate = False
            if domain == "ott":
                _, ott_why = _verify_ott_independent(headline, eff_rel_check)
                ott_separate = ott_why in ("theatrical_date_separate_from_ott", "ott_pending_or_rights")
            if not ott_separate and d_obj < _MIN_RELEASE_DATE:
                return False, f"release_date_before_cutoff:{d_obj.isoformat()}", v
            if v["global_state"] == "upcoming" and d_obj < _ist_today():
                if domain == "ott":
                    _, ott_why = _verify_ott_independent(headline, eff_rel_check)
                    if ott_why not in ("theatrical_date_separate_from_ott", "ott_date_future", "ott_pending_or_rights", "ott_postponed_verified"):
                        return False, f"upcoming_date_past:{d_obj.isoformat()}", v
                elif d_has_yr or not bool(_PENDING_RE.search(headline)):
                    return False, f"upcoming_date_past:{d_obj.isoformat()}", v

    # 9. Valid final status strictly in ('upcoming', 'pending', 'postponed') + cross-source conflict HOLD
    if v.get("verification_conflict"):
        return False, f"held_conflict:{v.get('conflict_reason') or 'source_mismatch'}", v
    if v.get("global_state") not in ("upcoming", "pending", "postponed"):
        return False, "invalid_global_state", v

    # 9b. Strict Category / Update Type / Status separation:
    # Winners Announced => BLOCK! Nominations Announced => 'Award Result Pending'
    aw_type = ""
    series_type = ""
    if v["category"] == "awards":
        aw_type, aw_status, aw_block = _detect_award_classification(headline)
        if aw_block:
            v["lifecycle_status"] = "COMPLETED"
            return False, "released:awards_winners_announced", v
        v["award_status"] = aw_status
    elif v["category"] == "series":
        series_type = _detect_series_classification(headline, str(v.get("release_date") or ""), v["global_state"] == "postponed")

    v["update_type"] = _resolve_update_type(
        v["category"],
        v["global_state"],
        headline,
        str(v.get("release_date") or ""),
        conf_tier,
        bool(v.get("is_postponed")),
        aw_type=aw_type,
        series_type=series_type,
    )
    v["release_type"] = (
        "OTT"
        if is_ott_item
        else ("Theatrical" if v["category"] in ("upcoming", "production", "teaser", "trailer", "director", "actors") else "Unconfirmed")
    )

    # 10. Cross-outlet, URL & Content-Similarity duplicate check (allows distinct new developments!)
    dedup_sig = _canonical_dedup_sig(v)
    v["dedup_sig"] = dedup_sig
    if batch_sigs is not None and dedup_sig in batch_sigs:
        return False, "duplicate_in_batch", v
    norm_url = url.split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()
    if recent_posted:
        for rec in recent_posted:
            rec_url = str(rec.get("url") or "").split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()
            if norm_url and rec_url and norm_url == rec_url:
                return False, "duplicate_same_url", v
            rec_cat = str(rec.get("category") or "upcoming")
            rec_title = str(rec.get("title") or "")
            rec_overview = str(rec.get("overview") or "")
            rec_date = str(rec.get("release_date") or "")
            rec_plat = str(rec.get("platform") or "")
            rec_is_ott = (rec_cat == "ott") or bool(_detect_platforms(rec_plat))
            rec_state = "postponed" if rec_cat == "postponed" else ("pending" if not _has_confirmed_date(rec_date) else "upcoming")
            if rec_overview:
                ev_r, _, _ = _extract_postponement_evidence(rec_overview)
                if ev_r:
                    rec_state = "postponed"
            rec_dom = _classify_domain(rec_cat, rec_title, is_ott=rec_is_ott)
            rec_entity = _canonical_entity_key(rec_title)
            rec_has_dt = _has_confirmed_date(rec_date)
            rec_sig = f"{rec_entity}::{_dedup_bucket(rec_cat, rec_state, rec_dom, has_date=rec_has_dt)}" if rec_entity else ""
            if rec_sig and rec_sig == dedup_sig:
                return False, "duplicate_recent_posted", v
            # Content-similarity check for same domain/rewritten headlines
            if rec_dom == domain and rec_title and _content_similarity(headline, f"{rec_title} {rec_overview[:160]}") >= 0.72:
                return False, "duplicate_similar_content", v

    # Mandatory 8-status mapping: separate release lifecycle_status vs production_status!
    v["lifecycle_status"] = (
        "POSTPONED"
        if v["global_state"] == "postponed"
        else ("UPCOMING" if v["global_state"] == "upcoming" else "PENDING / TBA")
    )
    v["date_precision"] = _classify_date_precision(
        str(v.get("release_date") or ""), headline, conf_tier, v["global_state"] == "postponed"
    )
    prod_st = _detect_production_status(f"{headline} {v.get('overview') or ''}", raw_cat)
    if prod_st:
        v["production_status"] = prod_st
    v["confirmation_level"] = (
        "RUMOURED"
        if conf_tier == "rumour"
        else ("REPORTED" if conf_tier == "report" else ("DISCUSSION" if conf_tier == "discussion" else ("PLAN" if conf_tier == "plan" else "OFFICIALLY CONFIRMED")))
    )
    # Priority year tag (2027, 2028, 2029, 2030, and beyond)
    yr_hint = _extract_year_hint(f"{v.get('release_date') or ''} {headline}")
    v["target_year"] = yr_hint or 0
    v["verified_at"] = _ist_today().isoformat()
    v["verification_result"] = f"PASSED ({domain})"
    v.setdefault("corroborated_sources", 1)
    return True, "ok", v


_DIRECTOR_SIGNAL_RE = re.compile(
    r"\b(director|filmmaker|directorial|to\s+direct|to\s+helm|directing|teams?\s+up\s+with|joins?\s+hands\s+with|reunites?\s+with|collaborat(?:es?|ing)\s+with|ropes?\s+in|next\s+(?:movie|film|project|venture))\b",
    re.IGNORECASE,
)

_HONORIFIC_PREFIX_RE = re.compile(
    r"^(?:(?:ace|hit|star|veteran|renowned|acclaimed|oscar[-\s]winning|national\s+award[-\s]winning|sensational|mollywood|kollywood|tollywood|bollywood|hollywood|sandalwood|korean|japanese|malayalam|tamil|telugu|hindi|kannada|indian|south|young|senior|legendary|noted|popular|director|filmmaker|actor|actress|superstar|megastar|thalapathy|thala|ulaganayagan|power\s+star|icon\s+star|rebel\s+star|stylish\s+star|universal\s+star|natural\s+star|rocking\s+star|mega\s+power\s+star|young\s+tiger|complete\s+actor|action\s+hero|golden\s+star|real\s+star|makkal\s+selvan|lady\s+superstar|global\s+star|pan[-\s]india\s+star)\s+)+",
    re.IGNORECASE,
)

_PERSON_STOPWORDS = {
    "movie", "movies", "film", "films", "cinema", "next", "upcoming", "project", "venture",
    "release", "releases", "date", "ott", "netflix", "prime", "video", "hotstar", "jiohotstar",
    "jiocinema", "sonyliv", "zee5", "aha", "disney", "apple", "hbo", "max", "hulu",
    "trailer", "teaser", "song", "songs", "album", "ost", "poster", "first", "look",
    "update", "updates", "report", "reports", "sources", "makers", "team", "fans",
    "official", "confirmed", "breaking", "exclusive", "rumour", "rumor", "buzz", "news",
    "new", "big", "major", "huge", "mass", "pan", "india", "indian", "worldwide", "global",
    "malayalam", "tamil", "telugu", "hindi", "kannada", "english", "korean", "japanese",
    "hollywood", "bollywood", "mollywood", "kollywood", "tollywood", "sandalwood",
    "box", "office", "actor", "actress", "director", "filmmaker", "writer", "producer",
    "music", "composer", "superstar", "megastar", "hero", "heroine", "star", "stars", "cast",
    "untitled", "titled", "part", "sequel", "remake", "biopic", "action", "thriller",
    "drama", "comedy", "horror", "anime", "series", "season", "web", "show", "studio",
    "studios", "pictures", "productions", "entertainment", "directorial", "theatres", "theaters",
    "summer", "winter", "spring", "fall", "diwali", "onam", "eid", "pongal", "christmas",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "watch", "read", "know", "here", "details", "all",
    "this", "that", "after", "before", "with", "from", "into", "over", "under", "about",
    "they", "their", "his", "her", "its", "who", "what", "when", "where", "why", "how",
}

_TRAILING_CONN_RE = re.compile(
    r"\s+(?:to|in|on|at|for|with|from|and|or|of|as|by|is|are|was|will|may|might|has|have|next|untitled|titled|film|movie|project|directorial|sets?|begins?|starts?|wraps?|joins?|teams?|reunites?|ropes?|announces?|confirms?|eyes?|signs?|locks?|reportedly|allegedly).*$",
    re.IGNORECASE,
)

_NAME_TOKEN = r"(?:(?:[A-Z]\.\s*){0,3}[A-Z][a-zA-Z\u2019'\-]+(?:\s+(?:[A-Z]\.|[A-Z][a-zA-Z\u2019'\-]+|Jr\.?)){0,3})"

_BAD_PERSON_IMG_MARKERS = (
    ".svg", "logo", "flag", "coat_of_arms", "icon", "placeholder",
    "nopicture", "no-image", "no_image", "default_avatar", "missing", "emblem", "signature",
)


def _clean_person_name(raw: str) -> str:
    s = unescape(raw or "").strip(" :,-–—|'\"“”‘’()[]")
    if not s:
        return ""
    s = re.sub(r"[\u2019']s$", "", s).strip()
    s = _HONORIFIC_PREFIX_RE.sub("", s).strip()
    s = _TRAILING_CONN_RE.sub("", s).strip(" :,-–—|'\"“”‘’()[]")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) < 3 or len(s) > 36:
        return ""
    if re.search(r"\d", s):
        return ""
    words = [w.strip(".") for w in s.split() if w.strip(".")]
    if not words or len(words) > 4:
        return ""
    if any(w.lower() in _PERSON_STOPWORDS for w in words):
        return ""
    # Require proper capitalization on meaningful tokens (allow lowercase hyphenated tail like Joon-ho)
    non_initial = [w for w in words if len(w) > 1]
    if not non_initial:
        return ""
    if any(not w[0].isupper() for w in non_initial):
        return ""
    return s


def _split_actor_names(raw: str) -> list[str]:
    cleaned_raw = re.split(
        r"\b(?:in|for|on|to\s+play|as|titled|called|which|after|before|reportedly|during|under|produced\s+by)\b|[:|\-–—]",
        raw or "",
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    parts = re.split(r"\s*(?:,|\band\b|&)\s*", cleaned_raw)
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        nm = _clean_person_name(p)
        if nm and nm.lower() not in seen:
            seen.add(nm.lower())
            out.append(nm)
        if len(out) >= 2:
            break
    return out


def _extract_director_actor_from_headline(headline: str) -> tuple[str, list[str]]:
    """Extract (director_name, [actor_names]) conservatively from worldwide/Indian cinema headlines."""
    clean = _strip_source_suffix(unescape(headline or "")).strip()
    if not clean:
        return "", []
    # Remove bracketed noise or leading BREAKING/EXCLUSIVE tags
    clean = re.sub(
        r"^(?:confirmed|official|breaking|exclusive|update|rumou?r|watch|report)[:\s\-]+",
        "",
        clean,
        flags=re.IGNORECASE,
    ).strip()

    director = ""
    actors: list[str] = []

    # 1. "<Actor> to star in / joins / cast in / in talks for <Director>'s next"
    m = re.search(
        rf"^(?P<actors>.{{3,52}}?)\s+(?:to\s+star\s+in|to\s+lead|joins?|cast\s+in|boards?|in\s+talks\s+(?:for|to\s+join)|confirmed\s+for|roped\s+in\s+for|signs?)\s+(?:(?:ace|hit|star|veteran|director|filmmaker)\s+)*(?P<dir>{_NAME_TOKEN})['\u2019]s\s+(?:next|upcoming)",
        clean,
        re.IGNORECASE,
    )
    if m:
        director = _clean_person_name(m.group("dir"))
        actors = _split_actor_names(m.group("actors"))
        if director:
            return director, [a for a in actors if a.lower() != director.lower()]

    # 2. "<Director> to direct / to helm / directing <Actor>"
    m = re.search(
        rf"^(?:(?:ace|hit|star|veteran|oscar[-\s]winning|mollywood|kollywood|tollywood|bollywood|hollywood|korean|director|filmmaker)\s+)*(?P<dir>{_NAME_TOKEN})\s+(?:to\s+direct|to\s+helm|directing|helming)\s+(?P<actors>.{{3,64}})",
        clean,
        re.IGNORECASE,
    )
    if m:
        director = _clean_person_name(m.group("dir"))
        actors = _split_actor_names(m.group("actors"))
        if director:
            return director, [a for a in actors if a.lower() != director.lower()]

    # 3. "<Director> teams up with / joins hands with / reunites with / collaborates with / ropes in / signs / locks <Actor>"
    m = re.search(
        rf"^(?:(?:ace|hit|star|veteran|oscar[-\s]winning|mollywood|kollywood|tollywood|bollywood|hollywood|korean|director|filmmaker)\s+)*(?P<dir>{_NAME_TOKEN})\s+(?:teams?\s+up\s+with|joins?\s+hands\s+with|reunites?\s+with|collaborat(?:es?|ing)\s+with|ropes?\s+in|signs?|locks?|in\s+talks\s+with|to\s+team\s+up\s+with|to\s+reunite\s+with|reportedly\s+teams?\s+up\s+with)\s+(?P<actors>.{{3,64}})",
        clean,
        re.IGNORECASE,
    )
    if m:
        director = _clean_person_name(m.group("dir"))
        actors = _split_actor_names(m.group("actors"))
        if director:
            return director, [a for a in actors if a.lower() != director.lower()]

    # 4. "<Director>'s next (movie/film/project/venture) ... (with|starring|featuring) <Actor>"
    m = re.search(
        rf"(?:(?:ace|hit|star|veteran|oscar[-\s]winning|mollywood|kollywood|tollywood|bollywood|hollywood|korean|director|filmmaker)\s+)*(?P<dir>{_NAME_TOKEN})['\u2019]s\s+(?:next|upcoming)\s+(?:movie|film|project|venture|directorial|feature)(?:\s+[^,:;\-–—]{{0,32}}?)?\s+(?:with|starring|featuring|headlined\s+by)\s+(?P<actors>.{{3,64}})",
        clean,
        re.IGNORECASE,
    )
    if m:
        director = _clean_person_name(m.group("dir"))
        actors = _split_actor_names(m.group("actors"))
        if director:
            return director, [a for a in actors if a.lower() != director.lower()]

    # 5. "<Director>'s next (movie/film/project/directorial) ..." (director only)
    m = re.search(
        rf"^(?:(?:ace|hit|star|veteran|oscar[-\s]winning|mollywood|kollywood|tollywood|bollywood|hollywood|korean|director|filmmaker)\s+)*(?P<dir>{_NAME_TOKEN})(?:['\u2019]s)?\s+(?:next|upcoming)\s+(?:movie|film|project|venture|directorial|feature)\b",
        clean,
        re.IGNORECASE,
    )
    if m:
        director = _clean_person_name(m.group("dir"))
        if director:
            return director, []

    # 6. Explicit "Director <Name> announces next film/movie"
    m = re.search(
        rf"\b(?:director|filmmaker)\s+(?P<dir>{_NAME_TOKEN})\s+(?:announces?|confirms?|reveals?|sets?|lines?\s+up)\s+(?:his|her|their|a)?\s*(?:next|upcoming|new)\s+(?:movie|film|project|directorial)\b",
        clean,
        re.IGNORECASE,
    )
    if m:
        director = _clean_person_name(m.group("dir"))
        if director:
            return director, []

    return "", []


def _norm_person_cmp(name: str) -> str:
    s = re.sub(r"[\.\u2019'\-]", " ", (name or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def _is_verified_person_name_match(query: str, found: str) -> bool:
    nq = _norm_person_cmp(query)
    nf = _norm_person_cmp(found)
    if not nq or not nf:
        return False
    if nq == nf:
        return True
    # Remove single-letter initials for comparison (e.g. "S S Rajamouli" vs "SS Rajamouli")
    if nq.replace(" ", "") == nf.replace(" ", ""):
        return True
    q_toks = [t for t in nq.split() if len(t) >= 2]
    f_toks = set(t for t in nf.split() if len(t) >= 2)
    if not q_toks or not f_toks:
        return False
    matched = sum(1 for t in q_toks if t in f_toks)
    if len(q_toks) == 1:
        # Strict accuracy: never confuse single-word names (e.g. Vijay vs Vijay Sethupathi)
        return nq == nf
    return (matched / len(q_toks)) >= 0.85 and len(nf) <= len(nq) + 12


def _is_valid_person_photo_url(url: str) -> bool:
    u = (url or "").strip().lower()
    if not (u.startswith("https://") or u.startswith("http://")):
        return False
    return not any(bad in u for bad in _BAD_PERSON_IMG_MARKERS)


async def _lookup_verified_person_photo(
    session: aiohttp.ClientSession,
    name: str,
    role: str = "director",
) -> tuple[str, str]:
    """Return (verified_exact_name, photo_url) using TMDB Person API + Wikipedia REST API."""
    clean_name = _clean_person_name(name)
    if not clean_name:
        return "", ""

    role_kw = (
        re.compile(r"\b(director|filmmaker|screenwriter|writer|producer|film|cinema|movie|movies|hollywood|bollywood|mollywood|kollywood|tollywood|sandalwood|television)\b", re.I)
        if role == "director"
        else re.compile(r"\b(actor|actress|film|cinema|movie|movies|star|hollywood|bollywood|mollywood|kollywood|tollywood|sandalwood|television|performer)\b", re.I)
    )
    wiki_headers = {
        "User-Agent": f"{BRAND_NAME}MovieBot/1.0 (https://t.me/{(BOT_USERNAME or 'multivoxbot').lstrip('@')})",
        "Accept": "application/json",
    }

    # 1. TMDB Person Search (highest accuracy when TMDB_API_KEY is configured)
    if TMDB_API_KEY:
        try:
            url = f"https://api.themoviedb.org/3/search/person?api_key={TMDB_API_KEY}&query={quote(clean_name)}&include_adult=false"
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results = data.get("results") or []
                    preferred_depts = {"Directing", "Writing", "Production"} if role == "director" else {"Acting"}
                    best_exact: tuple[str, str] | None = None
                    fallback_exact: tuple[str, str] | None = None
                    for p in results[:6]:
                        cand_name = str(p.get("name") or "").strip()
                        profile = str(p.get("profile_path") or "").strip()
                        if not profile or not _is_verified_person_name_match(clean_name, cand_name):
                            continue
                        p_url = f"https://image.tmdb.org/t/p/w500{profile}"
                        if not _is_valid_person_photo_url(p_url):
                            continue
                        dept = str(p.get("known_for_department") or "")
                        if dept in preferred_depts:
                            best_exact = (cand_name, p_url)
                            break
                        if not fallback_exact and (p.get("known_for") or []):
                            fallback_exact = (cand_name, p_url)
                    if best_exact:
                        return best_exact
                    if fallback_exact:
                        return fallback_exact
        except Exception as exc:
            logger.debug("TMDB person lookup skip (%s): %s", clean_name, exc)

    # 2. Wikipedia REST Summary (free, no API key needed!)
    async def _check_wiki_title(title_candidate: str) -> tuple[str, str]:
        try:
            s_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title_candidate.replace(' ', '_'))}"
            async with session.get(s_url, headers=wiki_headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status != 200:
                    return "", ""
                data = await resp.json()
            if str(data.get("type") or "") != "standard":
                return "", ""
            page_title = str(data.get("title") or "").strip()
            # Strip disambiguation suffix like "Vijay (actor)" for name matching
            bare_title = re.sub(r"\s*\([^)]+\)\s*$", "", page_title).strip()
            if not _is_verified_person_name_match(clean_name, bare_title):
                return "", ""
            desc = f"{data.get('description') or ''} {data.get('extract') or ''}"
            if not role_kw.search(desc):
                return "", ""
            img_url = str(
                (data.get("originalimage") or {}).get("source")
                or (data.get("thumbnail") or {}).get("source")
                or ""
            ).strip()
            if img_url and _is_valid_person_photo_url(img_url):
                return bare_title, img_url
            # Even if photo missing, don't override with wrong person
            return "", ""
        except Exception:
            return "", ""

    hit_name, hit_url = await _check_wiki_title(clean_name)
    if hit_url:
        return hit_name, hit_url

    # 3. Wikipedia Search API (handles initials / disambiguation like "Vijay actor" or "Atlee director")
    try:
        q_str = f"{clean_name} film {role}"
        search_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={quote(q_str)}&srlimit=3&format=json"
        async with session.get(search_url, headers=wiki_headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status == 200:
                data = await resp.json()
                for row in ((data.get("query") or {}).get("search") or [])[:3]:
                    cand_title = str(row.get("title") or "").strip()
                    if not cand_title:
                        continue
                    hit_name, hit_url = await _check_wiki_title(cand_title)
                    if hit_url:
                        return hit_name, hit_url
    except Exception as exc:
        logger.debug("Wiki person search skip (%s): %s", clean_name, exc)

    return "", ""


async def _fetch_tmdb_credits(session: aiohttp.ClientSession, tmdb_id: int, media_type: str = "movie") -> dict:
    """Fetch verified full credits & details (Director, Actors, Producer, Production House,
    Music Director, Writer, Genre) from TMDB for both /movie and /tv entries."""
    empty = {
        "director": "",
        "actors": [],
        "producers": [],
        "music_directors": [],
        "writers": [],
        "production_houses": [],
        "genres": [],
    }
    if not TMDB_API_KEY:
        return empty
    kind = "tv" if media_type == "tv" else "movie"
    url = f"https://api.themoviedb.org/3/{kind}/{tmdb_id}?api_key={TMDB_API_KEY}&append_to_response=credits"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return empty
            data = await resp.json()
    except Exception:
        return empty
    credits = data.get("credits") or {}
    crew = credits.get("crew") or []
    director = ""
    producers: list[str] = []
    music_directors: list[str] = []
    writers: list[str] = []
    for c in crew:
        job = str(c.get("job") or "").strip()
        nm = str(c.get("name") or "").strip()
        if not nm:
            continue
        if not director and job == "Director":
            director = nm
        elif job == "Producer" and nm not in producers and len(producers) < 2:
            producers.append(nm)
        elif job in ("Original Music Composer", "Music", "Music Director", "Composer") and nm not in music_directors and len(music_directors) < 2:
            music_directors.append(nm)
        elif job in ("Writer", "Screenplay", "Story") and nm not in writers and len(writers) < 2:
            writers.append(nm)
    if kind == "tv":
        creators = [str(x.get("name") or "").strip() for x in (data.get("created_by") or []) if str(x.get("name") or "").strip()]
        if not director and creators:
            director = creators[0]
        if not writers and creators:
            writers = creators[:2]
    actors: list[str] = []
    for a in (credits.get("cast") or [])[:4]:
        nm = str(a.get("name") or "").strip()
        if nm:
            actors.append(nm)
    prod_houses = [str(p.get("name") or "").strip() for p in (data.get("production_companies") or [])[:2] if str(p.get("name") or "").strip()]
    genres = [str(g.get("name") or "").strip() for g in (data.get("genres") or [])[:3] if str(g.get("name") or "").strip()]
    return {
        "director": director,
        "actors": actors,
        "producers": producers,
        "music_directors": music_directors,
        "writers": writers,
        "production_houses": prod_houses,
        "genres": genres,
    }


def _card_font(size: int, bold: bool = False):
    from PIL import ImageFont
    candidates = (
        [
            "assets/font_bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "arialbd.ttf",
        ]
        if bold
        else [
            "assets/font_regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "arial.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _build_director_actor_card(entries: list[tuple[str, str, bytes]]) -> bytes | None:
    """Create a crisp 1080x720 side-by-side portrait card for Director + Actor(s) / Movie."""
    if len(entries) < 2:
        return None
    try:
        from PIL import Image, ImageDraw, ImageOps

        panels = entries[:3]
        n = len(panels)
        width, height = 1080, 720
        canvas = Image.new("RGB", (width, height), (13, 17, 23))
        draw = ImageDraw.Draw(canvas, "RGBA")
        div_w = 4
        total_div = div_w * (n - 1)
        panel_w = (width - total_div) // n

        x = 0
        seams: list[int] = []
        for idx, (role_lbl, person_name, raw_bytes) in enumerate(panels):
            pw = panel_w if idx < n - 1 else (width - x)
            img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
            # Focus near top-third so portraits never crop heads
            fitted = ImageOps.fit(img, (pw, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.22))
            canvas.paste(fitted, (x, 0))

            # Subtle dark gradient at bottom for sharp white name readability
            grad_h = 200
            for gy in range(grad_h):
                alpha = int(225 * ((gy / grad_h) ** 1.45))
                draw.rectangle([x, height - grad_h + gy, x + pw, height - grad_h + gy + 1], fill=(10, 12, 18, alpha))

            # Role label + auto-fitted person name
            role_font = _card_font(20 if n == 2 else 17, bold=True)
            name_size = 34 if n == 2 else 25
            clean_lbl = (person_name or "").strip()
            name_font = _card_font(name_size, bold=True)
            max_tw = pw - 44
            while name_size > 18:
                bbox = draw.textbbox((0, 0), clean_lbl, font=name_font)
                if (bbox[2] - bbox[0]) <= max_tw:
                    break
                name_size -= 2
                name_font = _card_font(name_size, bold=True)

            pad_x = x + 22
            draw.text((pad_x, height - 98), role_lbl.upper(), font=role_font, fill=(245, 211, 122, 255))
            draw.text((pad_x, height - 68), clean_lbl, font=name_font, fill=(255, 255, 255, 255))

            x += pw
            if idx < n - 1:
                seams.append(x + div_w // 2)
                draw.rectangle([x, 0, x + div_w, height], fill=(229, 193, 88, 255))
                x += div_w

        # Sleek circular collaboration emblem on the seam between Director & Actor
        badge_font = _card_font(28, bold=True)
        for sx in seams[:1]:
            cy = height // 2
            r = 26
            draw.ellipse([sx - r, cy - r, sx + r, cy + r], fill=(13, 17, 23, 240), outline=(229, 193, 88, 255), width=3)
            bb = draw.textbbox((0, 0), "×", font=badge_font)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            draw.text((sx - tw // 2, cy - th // 2 - 4), "×", font=badge_font, fill=(245, 211, 122, 255))

        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=92)
        return buf.getvalue()
    except Exception as exc:
        logger.debug("Director/actor card build skip: %s", exc)
        return None


async def _download_image_bytes(session: aiohttp.ClientSession, url: str) -> bytes | None:
    if not url or not url.startswith("http"):
        return None
    headers = {
        "User-Agent": f"{BRAND_NAME}MovieBot/1.0 (https://t.me/{(BOT_USERNAME or 'multivoxbot').lstrip('@')})",
    }
    try:
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if "svg" in ctype or (ctype and "image" not in ctype):
                return None
            data = await resp.read()
            if len(data) < 2048 or len(data) > 8 * 1024 * 1024:
                return None
            return data
    except Exception:
        return None


async def _fetch_rss_updates(session: aiohttp.ClientSession, limit_per_feed: int = 12) -> list[dict]:
    items: list[dict] = []
    seen_local: set[str] = set()
    for category, url in RSS_FEEDS:
        try:
            async with session.get(url, headers=_HEADERS, timeout=aiohttp.ClientTimeout(total=12)) as resp:
                if resp.status != 200:
                    continue
                xml_bytes = await resp.read()
        except Exception as exc:
            logger.debug("RSS fetch skip (%s): %s", category, exc)
            continue

        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError:
            continue

        count = 0
        for item in root.findall(".//item"):
            raw_title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            if not raw_title or not link:
                continue
            source_name = _extract_source_name(raw_title)
            headline = _strip_source_suffix(unescape(raw_title))
            if _is_non_cinema_item(headline):
                continue
            if not _CINEMA_RELEVANCE_RE.search(headline):
                continue
            pd_ok, _, pd_iso = _validate_news_pub_date(pub_date)
            if not pd_ok:
                continue
            pub_date = pd_iso
            platform = _detect_platforms(headline)
            release_date = _extract_release_date(headline)
            is_ott_hint = (category == "ott") or bool(platform) or bool(_OTT_CONFIRMED_RE.search(headline))
            if _is_already_released(headline, release_date, category=category, is_ott=is_ott_hint):
                # Capture verified ACTUAL OTT releases into monthly_ott_releases for pinned New OTT Releases table!
                if is_ott_hint and platform and _OTT_RELEASED_RE.search(headline) and _extract_source_tier(source_name, link) in ("official", "reliable"):
                    ott_ttl = _extract_movie_query(headline)
                    ott_ek = _canonical_entity_key(ott_ttl) if ott_ttl else ""
                    if ott_ttl and ott_ek and _is_safe_entity_for_registry_or_rss(ott_ek):
                        try:
                            await record_verified_ott_release(
                                ott_ek,
                                pd_iso[:7],
                                ott_ttl,
                                platform,
                                ott_release_date=pd_iso,
                                source_name=source_name,
                                evidence_url=link,
                                verified_status="RELEASED",
                            )
                        except Exception:
                            pass
                continue
            dir_name, act_names = _extract_director_actor_from_headline(headline)
            is_dir_update = category == "director" or (bool(dir_name) and bool(_DIRECTOR_SIGNAL_RE.search(headline)))
            movie_query = _extract_movie_query(headline)
            key_seed = (
                f"{dir_name}|{'|'.join(act_names)}|{movie_query}"
                if (is_dir_update and dir_name)
                else (movie_query or headline[:80])
            )
            key = _make_update_key(category, key_seed)
            if key in seen_local:
                continue
            seen_local.add(key)

            conf_tier, _ = _detect_confirmation_tier(headline, category)
            is_ott_item = is_ott_hint
            is_rumour = conf_tier in ("rumour", "discussion", "plan", "report")
            ev_ok, orig_dt, new_dt = _extract_postponement_evidence(headline)
            is_postponed = ev_ok
            prod_house = _extract_production_house(headline)
            prod_stage = _detect_production_stage(headline)
            shoot_plan = _extract_shoot_plan(headline)
            music_sub = _detect_music_subtype(headline) if (category == "song" or re.search(r"\b(movie\s+song|first\s+single|second\s+single|lyric(?:al)?\s+video|music\s+album|full\s+album|soundtrack|ost|bgm|music\s+rights|music\s+director|playback\s+singer)\b", headline, re.I)) else ""
            event_sub = _detect_event_subtype(headline)
            event_status = _detect_event_status(headline) if (event_sub or category in ("events", "celebrations", "awards", "festivals")) else ""
            event_info = _extract_event_details(headline) if (event_sub or category in ("events", "celebrations", "awards", "festivals")) else {"venue": "", "chief_guest": "", "event_date": ""}
            is_award = category == "awards" or bool(_AWARD_RE.search(headline))
            is_festival = category == "festivals" or bool(_FESTIVAL_RE.search(headline))
            is_celebration = category == "celebrations" or bool(_CELEBRATION_RE.search(headline))
            is_promotion = category == "promotions" or bool(_PROMOTIONS_RE.search(headline))
            is_event = category == "events" or (bool(_EVENT_LAUNCH_RE.search(headline)) and not is_promotion)
            is_series = category == "series" or (bool(_SERIES_RE.search(headline)) and not is_award and not is_festival)
            if is_award:
                _, _, aw_block = _detect_award_classification(headline)
                if aw_block:
                    continue
            is_breaking = category == "breaking" or bool(_BREAKING_RE.search(headline))
            is_actor_next = category == "actors" or (bool(act_names) and bool(_ACTOR_NEXT_SIGNAL_RE.search(headline)) and not is_dir_update)
            expected_shoot = _extract_expected_shoot_date(headline)
            global_state = _classify_global_state(is_postponed, new_dt or release_date, conf_tier, headline)
            is_pending = (global_state == "pending")
            is_postponed = (global_state == "postponed")
            ott_key, _ = _detect_ott_status(headline, platform, is_postponed, conf_tier, new_dt or release_date) if is_ott_item else ("", "")

            resolved_cat = (
                "awards"
                if is_award
                else "festivals"
                if is_festival
                else "celebrations"
                if is_celebration
                else "promotions"
                if is_promotion
                else "events"
                if is_event
                else "series"
                if (is_series and not is_ott_item)
                else "director"
                if (is_dir_update and dir_name)
                else "actors"
                if is_actor_next
                else "ott"
                if is_ott_item
                else "production"
                if (category == "production" or (prod_stage and category == "upcoming" and not _has_confirmed_date(release_date)))
                else "song"
                if (category == "song" or (music_sub and category not in ("teaser", "trailer", "rumour")))
                else "breaking"
                if is_breaking and category == "breaking"
                else "rumour"
                if (category == "rumour")
                else "postponed"
                if is_postponed
                else "pending"
                if is_pending
                else category if category in ("teaser", "trailer", "upcoming", "series", "breaking", "actors", "promotions") else "upcoming"
            )
            default_plat = (
                event_sub or "Award Function"
                if resolved_cat == "awards"
                else event_sub or "Film Festival"
                if resolved_cat == "festivals"
                else event_sub or "Movie Celebration"
                if resolved_cat == "celebrations"
                else "Movie Promotions"
                if resolved_cat == "promotions"
                else event_sub or "Audio Launch / Event"
                if resolved_cat == "events"
                else "Director Next Movie"
                if resolved_cat == "director"
                else "Actor Next Movie"
                if resolved_cat == "actors"
                else "Postponed / New Date"
                if resolved_cat == "postponed"
                else "Pending / Date TBA"
                if resolved_cat == "pending"
                else "Official OTT"
                if resolved_cat == "ott"
                else prod_stage or "Shooting Schedule"
                if resolved_cat == "production"
                else "Official Teaser"
                if resolved_cat == "teaser"
                else "Official Trailer"
                if resolved_cat == "trailer"
                else music_sub or "Music / Song Update"
                if resolved_cat == "song"
                else "Breaking News"
                if resolved_cat == "breaking"
                else "Industry Buzz"
                if resolved_cat == "rumour"
                else "Theatres / Upcoming"
            )
            display_title = movie_query or headline[:72]
            if resolved_cat == "director" and dir_name and not movie_query:
                if act_names:
                    display_title = f"{dir_name} × {' & '.join(act_names[:2])}"
                else:
                    display_title = f"{dir_name}'s Next Movie"
            elif resolved_cat == "actors" and act_names and not movie_query:
                display_title = f"{act_names[0]}'s Next Movie"
            langs_str, og_lang, country_flag = _infer_meta_lang_and_country(headline, platform=platform)
            fallback_date = (
                "New Date TBA"
                if global_state == "postponed"
                else "Date Pending / TBA"
            )
            items.append({
                "update_key": key,
                "category": resolved_cat,
                "global_state": global_state,
                "is_rumour": is_rumour,
                "is_postponed": is_postponed,
                "is_pending": is_pending,
                "conf_tier": conf_tier,
                "ott_status": ott_key,
                "release_state": "",
                "production_house": prod_house,
                "production_stage": prod_stage,
                "shoot_plan": shoot_plan,
                "expected_shoot_date": expected_shoot,
                "music_subtype": music_sub,
                "event_subtype": event_sub,
                "event_status": event_status,
                "event_venue": event_info.get("venue", ""),
                "event_location": event_info.get("location", ""),
                "chief_guest": event_info.get("chief_guest", ""),
                "source_name": source_name,
                "headline": headline,
                "title": display_title,
                "movie_query": movie_query,
                "platform": platform or default_plat,
                "release_date": (new_dt if is_postponed and new_dt else release_date) or event_info.get("event_date") or fallback_date,
                "original_date": orig_dt if is_postponed else "",
                "new_date": new_dt if is_postponed else "",
                "source_pub_date": pub_date,
                "url": link,
                "poster": "",
                "overview": "",
                "rating": None,
                "imdb_id": "",
                "lb_url": "",
                "year": "",
                "languages": langs_str,
                "og_language": og_lang,
                "country_flag": country_flag,
                "director_name": dir_name,
                "actor_names": act_names,
                "director_photo": "",
                "actor_photos": [],
            })
            count += 1
            if count >= limit_per_feed:
                break
    return items


async def _fetch_tmdb_providers(session: aiohttp.ClientSession, tmdb_id: int) -> str:
    if not TMDB_API_KEY:
        return ""
    url = f"https://api.themoviedb.org/3/movie/{tmdb_id}/watch/providers?api_key={TMDB_API_KEY}"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return ""
            data = await resp.json()
    except Exception:
        return ""
    results = data.get("results") or {}
    names: list[str] = []
    for region in ("IN", "US"):
        flat = (results.get(region) or {}).get("flatrate") or []
        for p in flat:
            pname = str(p.get("provider_name") or "").strip()
            if pname and pname not in names:
                names.append(pname)
        if names:
            break
    return " / ".join(names[:3])


async def _fetch_tmdb_updates(session: aiohttp.ClientSession) -> list[dict]:
    """STRICT FUTURE ONLY: Fetch strictly upcoming movies from tomorrow through 2032-12-31 (2027–2030+ included).
    ZERO already-released movies allowed!"""
    if not TMDB_API_KEY:
        return []
    today = _ist_today()
    tomorrow_iso = (today + datetime.timedelta(days=1)).isoformat()
    end_future_iso = "2032-12-31"
    near_window = (today + datetime.timedelta(days=180)).isoformat()
    endpoints = [
        (
            "upcoming",
            f"https://api.themoviedb.org/3/discover/movie?api_key={TMDB_API_KEY}"
            f"&sort_by=popularity.desc&primary_release_date.gte={tomorrow_iso}"
            f"&primary_release_date.lte={near_window}",
        ),
        (
            "upcoming",
            f"https://api.themoviedb.org/3/discover/movie?api_key={TMDB_API_KEY}"
            f"&sort_by=popularity.desc&primary_release_date.gte={near_window}"
            f"&primary_release_date.lte={end_future_iso}",
        ),
    ]
    out: list[dict] = []
    seen_ids: set[int] = set()
    for category, url in endpoints:
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json()
        except Exception:
            continue
        for m in (data.get("results") or [])[:12]:
            tid = m.get("id")
            if not tid or tid in seen_ids:
                continue
            rel = str(m.get("release_date") or "").strip()
            # STRICT RULE 1: Skip any movie already released (<= today)!
            if rel and rel < tomorrow_iso:
                continue
            seen_ids.add(int(tid))
            title = str(m.get("title") or "").strip()
            if not title:
                continue
            year = rel[:4] if len(rel) >= 4 else ""
            poster_path = m.get("poster_path") or ""
            poster = f"https://image.tmdb.org/t/p/w500{poster_path}" if poster_path else ""
            platform = await _fetch_tmdb_providers(session, int(tid)) or "Theatres / Upcoming"
            orig_lang_code = str(m.get("original_language") or "").strip()
            origin_countries = m.get("origin_country") or []
            raw_cc = str(origin_countries[0]) if origin_countries else ""
            langs_str, og_lang, country_flag = _infer_meta_lang_and_country(
                f"{title} {m.get('overview') or ''}",
                platform=platform,
                raw_country=raw_cc,
                tmdb_orig_lang=orig_lang_code,
            )
            tmdb_has_ott = platform != "Theatres / Upcoming"
            tmdb_cat = "ott" if tmdb_has_ott else "upcoming"
            g_state = "upcoming" if bool(rel) else "pending"
            out.append({
                "update_key": _make_update_key(tmdb_cat, f"tmdb_{tid}"),
                "category": tmdb_cat,
                "global_state": g_state,
                "is_rumour": False,
                "is_postponed": False,
                "is_pending": g_state == "pending",
                "conf_tier": "confirmed",
                "ott_status": ("ott_confirmed" if (tmdb_has_ott and rel) else ("ott_date_pending" if tmdb_has_ott else "")),
                "release_state": "",
                "production_house": "",
                "production_stage": "",
                "shoot_plan": "",
                "expected_shoot_date": "",
                "music_subtype": "",
                "source_name": "TMDB",
                "source_kind": "catalog",
                "headline": f"{title} ({year})" if year else title,
                "title": title,
                "movie_query": f"{title} {year}".strip(),
                "platform": platform,
                "release_date": rel or "Date Pending / TBA",
                "url": f"https://www.themoviedb.org/movie/{tid}",
                "poster": poster,
                "overview": str(m.get("overview") or "").strip(),
                "rating": round(float(m.get("vote_average") or 0), 1) or None,
                "imdb_id": "",
                "lb_url": f"https://letterboxd.com/tmdb/{tid}/",
                "year": year,
                "languages": langs_str,
                "og_language": og_lang,
                "country_flag": country_flag,
            })

    # Also discover strictly future Worldwide Web/TV Series (2027–2032) via TMDB /discover/tv
    tv_url = (
        f"https://api.themoviedb.org/3/discover/tv?api_key={TMDB_API_KEY}"
        f"&sort_by=popularity.desc&first_air_date.gte={tomorrow_iso}"
        f"&first_air_date.lte={end_future_iso}"
    )
    try:
        async with session.get(tv_url, timeout=aiohttp.ClientTimeout(total=10)) as tv_resp:
            if tv_resp.status == 200:
                tv_data = await tv_resp.json()
                for s in (tv_data.get("results") or [])[:10]:
                    sid = s.get("id")
                    if not sid:
                        continue
                    air = str(s.get("first_air_date") or "").strip()
                    if air and air < tomorrow_iso:
                        continue
                    stitle = str(s.get("name") or "").strip()
                    if not stitle:
                        continue
                    syear = air[:4] if len(air) >= 4 else ""
                    pp = s.get("poster_path") or ""
                    sposter = f"https://image.tmdb.org/t/p/w500{pp}" if pp else ""
                    orig_lang = str(s.get("original_language") or "en").strip().lower()
                    slang_name = _TMDB_LANG_NAMES.get(orig_lang, "English")
                    s_flag = _TMDB_LANG_COUNTRY.get(orig_lang, "🌐 International")
                    out.append({
                        "update_key": _make_update_key("series", f"tmdb_tv_{sid}"),
                        "category": "series",
                        "global_state": "upcoming" if bool(air) else "pending",
                        "update_type": "Release Date Confirmed" if bool(air) else "Pending",
                        "is_rumour": False,
                        "is_postponed": False,
                        "is_pending": not bool(air),
                        "conf_tier": "confirmed",
                        "ott_status": "",
                        "release_state": "",
                        "production_house": "",
                        "production_stage": "",
                        "shoot_plan": "",
                        "expected_shoot_date": "",
                        "music_subtype": "",
                        "source_name": "TMDB",
                        "source_kind": "catalog",
                        "headline": f"{stitle} Series ({syear})" if syear else f"{stitle} Series",
                        "title": stitle,
                        "movie_query": f"{stitle} {syear}".strip(),
                        "platform": "TV / Web Series",
                        "release_date": air or "Date Pending / TBA",
                        "url": f"https://www.themoviedb.org/tv/{sid}",
                        "poster": sposter,
                        "overview": str(s.get("overview") or "").strip(),
                        "rating": round(float(s.get("vote_average") or 0), 1) or None,
                        "imdb_id": "",
                        "lb_url": "",
                        "year": syear,
                        "languages": slang_name,
                        "og_language": slang_name,
                        "country_flag": s_flag,
                    })
    except Exception:
        pass
    return out


async def fetch_live_release_updates(limit: int = 24) -> list[dict]:
    async with aiohttp.ClientSession() as session:
        tmdb_items = await _fetch_tmdb_updates(session)
        rss_items = await _fetch_rss_updates(session, limit_per_feed=10)
    # Round-robin interleave across ALL categories (strictly UPCOMING / PENDING / POSTPONED)
    buckets: dict[str, list[dict]] = {}
    for item in tmdb_items + rss_items:
        cat_k = str(item.get("category") or "upcoming")
        buckets.setdefault(cat_k, []).append(item)
    ordered_cats = [
        "ott", "series", "upcoming", "director", "actors", "postponed", "pending",
        "production", "song", "events", "celebrations", "awards", "festivals",
        "promotions", "breaking", "teaser", "trailer", "rumour",
    ]
    for ck in list(buckets.keys()):
        if ck not in ordered_cats:
            ordered_cats.append(ck)
    seen: set[str] = set()
    unique: list[dict] = []
    idx = 0
    while len(unique) < limit:
        progressed = False
        for ck in ordered_cats:
            bl = buckets.get(ck)
            if not bl or idx >= len(bl):
                continue
            item = bl[idx]
            uk = item["update_key"]
            if uk not in seen:
                seen.add(uk)
                unique.append(item)
                progressed = True
                if len(unique) >= limit:
                    break
        if not progressed:
            break
        idx += 1
    return unique


async def _enrich_with_imdb(item: dict) -> dict:
    enriched = dict(item)
    # Validate any pre-existing poster (e.g. TMDB) before keeping it
    if enriched.get("poster") and not _is_valid_poster_url(str(enriched.get("poster"))):
        enriched["poster"] = ""
    headline = str(enriched.get("headline") or "")
    item_url = str(enriched.get("url") or "")
    is_tmdb = item_url.startswith("https://www.themoviedb.org/")
    query = (enriched.get("movie_query") or "").strip()

    # Extract explicitly-stated crew & genre from verified source headline/overview/opened article description
    src_crew_blob = f"{headline} {enriched.get('overview') or ''} {enriched.get('article_desc') or ''}"
    txt_crew = _extract_crew_from_text(src_crew_blob)
    if txt_crew.get("director") and not enriched.get("director_name"):
        enriched["director_name"] = txt_crew["director"]
    if txt_crew.get("producer") and not enriched.get("producer_name"):
        enriched["producer_name"] = txt_crew["producer"]
    if txt_crew.get("music_director") and not enriched.get("music_director"):
        enriched["music_director"] = txt_crew["music_director"]
    if txt_crew.get("writer") and not enriched.get("writer_name"):
        enriched["writer_name"] = txt_crew["writer"]
    if txt_crew.get("genre") and not enriched.get("genre"):
        enriched["genre"] = txt_crew["genre"]

    # For TMDB upcoming movies & TV series, fetch verified Director, Actors, Producer, Music Director, Writer, Production House, Genre
    if is_tmdb and TMDB_API_KEY:
        tid_m = re.search(r"/(movie|tv)/(\d+)", item_url)
        if tid_m:
            try:
                media_kind = tid_m.group(1)
                async with aiohttp.ClientSession() as session:
                    tc = await _fetch_tmdb_credits(session, int(tid_m.group(2)), media_type=media_kind)
                if tc.get("director") and not enriched.get("director_name"):
                    enriched["director_name"] = tc["director"]
                if tc.get("actors") and not enriched.get("actor_names"):
                    enriched["actor_names"] = tc["actors"]
                if tc.get("producers") and not enriched.get("producer_name"):
                    enriched["producer_name"] = ", ".join(tc["producers"])
                if tc.get("music_directors") and not enriched.get("music_director"):
                    enriched["music_director"] = ", ".join(tc["music_directors"])
                if tc.get("writers") and not enriched.get("writer_name"):
                    enriched["writer_name"] = ", ".join(tc["writers"])
                if tc.get("production_houses") and not enriched.get("production_house"):
                    enriched["production_house"] = ", ".join(tc["production_houses"])
                if tc.get("genres") and not enriched.get("genre"):
                    enriched["genre"] = " / ".join(tc["genres"])
            except Exception:
                pass

    if query and not is_tmdb:
        hint_year = _extract_year_hint(headline)
        search_q = f"{query} {hint_year}" if (hint_year and str(hint_year) not in query) else query
        try:
            movie = await lookup_movie(search_q)
        except Exception:
            movie = None
        if movie and _is_verified_movie_match(query, headline, movie, expected_director=str(enriched.get("director_name") or "")):
            enriched["title"] = str(movie.get("title") or enriched["title"])
            if movie.get("year") and str(movie.get("year")) != "N/A":
                enriched["year"] = str(movie.get("year"))
            cand_poster = str(movie.get("poster") or "")
            if _is_valid_poster_url(cand_poster) and not enriched.get("poster"):
                enriched["poster"] = cand_poster
            if movie.get("rating"):
                enriched["rating"] = movie.get("rating")
            if movie.get("imdb_id"):
                enriched["imdb_id"] = str(movie.get("imdb_id"))
            if movie.get("lb_url"):
                enriched["lb_url"] = str(movie.get("lb_url"))
            if movie.get("plot") and not enriched.get("overview"):
                enriched["overview"] = str(movie.get("plot"))
            if movie.get("director") and not enriched.get("director_name"):
                enriched["director_name"] = str(movie["director"])
            if movie.get("writer") and not enriched.get("writer_name"):
                enriched["writer_name"] = str(movie["writer"])
            if movie.get("genre") and str(movie.get("genre")) not in ("N/A", "Film / Series") and not enriched.get("genre"):
                enriched["genre"] = str(movie["genre"]).replace(", ", " / ")
            if movie.get("cast") and str(movie.get("cast")) != "N/A" and not enriched.get("actor_names"):
                enriched["actor_names"] = [x.strip() for x in str(movie["cast"]).split(",") if x.strip()][:4]
            raw_omdb_lang = str(movie.get("language") or "")
            raw_omdb_country = str(movie.get("country") or "")
            l_str, og_l, c_flag = _infer_meta_lang_and_country(
                f"{headline} {enriched.get('overview') or ''}",
                platform=str(enriched.get("platform") or ""),
                raw_languages=raw_omdb_lang or str(enriched.get("languages") if enriched.get("languages") != "TBA" else ""),
                raw_country=raw_omdb_country,
                tmdb_orig_lang="",
            )
            if l_str and (enriched.get("languages") in ("", "TBA") or raw_omdb_lang):
                enriched["languages"] = l_str
            if og_l and (enriched.get("og_language") in ("", "TBA") or raw_omdb_lang):
                enriched["og_language"] = og_l
            if c_flag and (enriched.get("country_flag") in ("", "🌐 International") or raw_omdb_country):
                enriched["country_flag"] = c_flag
        else:
            # Strict accuracy: never attach an unverified/wrong movie poster!
            enriched["poster"] = ""
            enriched["imdb_id"] = ""
            enriched["rating"] = None

    # Fetch strictly verified Director & Actor portrait photos (worldwide + Indian cinema!)
    dir_raw = str(enriched.get("director_name") or "").strip()
    act_raw_list = [str(a).strip() for a in (enriched.get("actor_names") or []) if str(a).strip()]
    if dir_raw or (enriched.get("category") == "director" and act_raw_list):
        try:
            async with aiohttp.ClientSession() as p_session:
                if dir_raw:
                    v_dir_name, v_dir_photo = await _lookup_verified_person_photo(p_session, dir_raw, role="director")
                    if v_dir_name:
                        enriched["director_name"] = v_dir_name
                    if v_dir_photo:
                        enriched["director_photo"] = v_dir_photo
                verified_actors: list[str] = []
                verified_actor_photos: list[dict] = []
                for a_nm in act_raw_list[:2]:
                    v_act_name, v_act_photo = await _lookup_verified_person_photo(p_session, a_nm, role="actor")
                    final_act = v_act_name or a_nm
                    verified_actors.append(final_act)
                    if v_act_photo:
                        verified_actor_photos.append({"name": final_act, "photo": v_act_photo})
                if verified_actors:
                    enriched["actor_names"] = verified_actors
                if verified_actor_photos:
                    enriched["actor_photos"] = verified_actor_photos
        except Exception as exc:
            logger.debug("Director/actor photo enrich skip: %s", exc)

    # Refresh clean headline title for director-collab cards after verifying exact names
    if enriched.get("category") == "director" and enriched.get("director_name") and not enriched.get("imdb_id"):
        d_nm = str(enriched["director_name"])
        a_list = [str(a) for a in (enriched.get("actor_names") or []) if str(a).strip()]
        if not enriched.get("movie_query"):
            enriched["title"] = f"{d_nm} × {' & '.join(a_list[:2])}" if a_list else f"{d_nm}'s Next Movie"

    if not enriched.get("country_flag"):
        l_str, og_l, c_flag = _infer_meta_lang_and_country(
            f"{enriched.get('headline') or ''} {enriched.get('overview') or ''}",
            platform=str(enriched.get("platform") or ""),
        )
        enriched["languages"] = enriched.get("languages") or l_str
        enriched["og_language"] = enriched.get("og_language") or og_l
        enriched["country_flag"] = c_flag
    if not enriched.get("lb_url"):
        enriched["lb_url"] = f"https://letterboxd.com/search/{quote(enriched['title'])}/"
    return enriched


def _build_professional_card_text(item: dict, is_dm: bool = False) -> tuple[str, str, bool]:
    """Return (caption_html, eff_category, is_ott) with Telegram-safe <=1020 char limit."""
    cat = str(item.get("category") or "upcoming")
    title_raw = str(item.get("title") or "Movie Update").strip()
    overview_raw = str(item.get("overview") or "").strip()
    headline_raw = str(item.get("headline") or "").strip()
    combined_txt = f"{headline_raw} {overview_raw} {title_raw}"
    platform_raw = str(item.get("platform") or "").strip()
    rel_date_raw = str(item.get("release_date") or "TBA").strip()

    # Recover structured metadata stored inside overview for DM cards
    def _meta_val(pattern: str) -> str:
        mm = re.search(pattern, overview_raw)
        return mm.group(1).strip() if mm else ""

    director_name = str(item.get("director_name") or "").strip() or _meta_val(r"Director:\s*([^\n|]+)")
    raw_actors = [str(a).strip() for a in (item.get("actor_names") or []) if str(a).strip()]
    if not raw_actors:
        parsed_a = _meta_val(r"Actor(?:\(s\))?:\s*([^\n|]+)")
        if parsed_a:
            raw_actors = [x.strip() for x in parsed_a.split(",") if x.strip()]
    if not director_name and not raw_actors and (cat == "director" or _DIRECTOR_SIGNAL_RE.search(combined_txt)):
        director_name, raw_actors = _extract_director_actor_from_headline(headline_raw or overview_raw or title_raw)

    prod_house = str(item.get("production_house") or "").strip() or _meta_val(r"Production House:\s*([^\n|]+)") or _extract_production_house(combined_txt)
    producer_name = str(item.get("producer_name") or "").strip() or _meta_val(r"Producer:\s*([^\n|]+)")
    music_director = str(item.get("music_director") or "").strip() or _meta_val(r"Music Director:\s*([^\n|]+)")
    writer_name = str(item.get("writer_name") or "").strip() or _meta_val(r"Writer:\s*([^\n|]+)")
    genre_val = str(item.get("genre") or "").strip() or _meta_val(r"Genre:\s*([^\n|]+)")
    release_type_val = str(item.get("release_type") or "").strip() or _meta_val(r"Release Type:\s*([^\n|]+)")
    if not (producer_name and music_director and writer_name and genre_val):
        _tc = _extract_crew_from_text(combined_txt)
        producer_name = producer_name or _tc.get("producer", "")
        music_director = music_director or _tc.get("music_director", "")
        writer_name = writer_name or _tc.get("writer", "")
        genre_val = genre_val or _tc.get("genre", "")
    prod_stage = str(item.get("production_stage") or "").strip() or _meta_val(r"Stage:\s*([^\n|]+)") or _detect_production_stage(combined_txt)
    shoot_plan = str(item.get("shoot_plan") or "").strip() or _meta_val(r"Shooting Plan:\s*([^\n|]+)") or _extract_shoot_plan(headline_raw or overview_raw)
    expected_shoot = str(item.get("expected_shoot_date") or "").strip() or _meta_val(r"Expected Shoot:\s*([^\n|]+)") or _extract_expected_shoot_date(combined_txt)
    music_sub = str(item.get("music_subtype") or "").strip() or _meta_val(r"Music:\s*([^\n|]+)") or (_detect_music_subtype(combined_txt) if cat == "song" else "")
    event_sub = str(item.get("event_subtype") or "").strip() or _meta_val(r"Event:\s*([^\n|]+)") or (_detect_event_subtype(combined_txt) if cat in ("events", "celebrations", "awards", "festivals") else "")
    event_status = str(item.get("event_status") or "").strip() or _meta_val(r"Event Status:\s*([^\n|]+)") or (_detect_event_status(combined_txt) if (event_sub or cat in ("events", "celebrations", "awards", "festivals")) else "")
    event_venue = str(item.get("event_venue") or "").strip() or _meta_val(r"Venue:\s*([^\n|]+)")
    event_location = str(item.get("event_location") or "").strip() or _meta_val(r"Location:\s*([^\n|]+)")
    chief_guest = str(item.get("chief_guest") or "").strip() or _meta_val(r"Chief Guest:\s*([^\n|]+)")
    if (event_sub or cat in ("events", "celebrations", "awards", "festivals")) and (not event_venue or not chief_guest or not event_location):
        ev_det = _extract_event_details(combined_txt)
        event_venue = event_venue or ev_det.get("venue", "")
        event_location = event_location or ev_det.get("location", "")
        chief_guest = chief_guest or ev_det.get("chief_guest", "")
    source_name = str(item.get("source_name") or "").strip() or _meta_val(r"Source:\s*([^\n|]+)")

    rel_state = ""
    conf_tier = str(item.get("conf_tier") or "").strip()
    if not conf_tier:
        conf_tier, conf_badge = _detect_confirmation_tier(combined_txt, cat)
    else:
        conf_badge = (
            f"⚠️ {fmt('RUMOUR')}"
            if conf_tier == "rumour"
            else f"💬 {fmt('DISCUSSION')}"
            if conf_tier == "discussion"
            else f"📝 {fmt('PLAN')}"
            if conf_tier == "plan"
            else f"📰 {fmt('REPORT')}"
            if conf_tier == "report"
            else f"✅ {fmt('OFFICIALLY CONFIRMED')}"
        )

    is_ott, _, is_postponed, is_pending = _resolve_update_status(
        item, combined_txt, cat, platform=platform_raw, rel_date=rel_date_raw
    )
    global_state = str(item.get("global_state") or "").strip() or _classify_global_state(
        is_postponed, rel_date_raw, conf_tier, combined_txt
    )
    state_label = global_state.upper()
    state_icon = "🔄" if global_state == "postponed" else ("⏳" if global_state == "pending" else "📅")
    ott_key = str(item.get("ott_status") or "").strip()
    ott_badge = ""
    if is_ott:
        ott_key, ott_badge = _detect_ott_status(combined_txt, platform_raw if platform_raw.lower() not in ("official ott", "ott") else "", is_postponed, conf_tier, rel_date_raw)

    # PERMANENT RULE: Category is content type ONLY — NEVER 'pending' or 'postponed'!
    eff_cat = _resolve_content_category(cat, is_ott=is_ott, headline=combined_txt)
    cat_emoji, cat_name = BOT_CATEGORIES.get(eff_cat, ("🎬", "Movies"))
    # Uniform Global Header across ALL categories: {Category} · {UPCOMING | PENDING | POSTPONED}
    header = f"<b>{cat_emoji} {fmt(f'{cat_name.upper()} · {state_label}')}</b>"

    # Confirmation status badge (strictly obeys Awards Nomination rule & never says 'Upcoming Release Date' when TBA!)
    stored_utype = str(item.get("update_type") or "").strip() or _meta_val(r"Update Type:\s*([^\n|]+)")
    aw_status = str(item.get("award_status") or "").strip()
    date_prec = str(item.get("date_precision") or "").strip()
    if eff_cat == "awards" and aw_status == "Award Result Pending":
        status_badge = f"<b>🏅 {fmt('AWARD RESULT PENDING')}</b>"
    elif event_status in ("Event Cancelled", "Event Postponed"):
        ev_emoji = "❌" if event_status == "Event Cancelled" else "🔄"
        status_badge = f"<b>{ev_emoji} {fmt(event_status.upper())}</b>"
    elif global_state == "postponed":
        if is_ott and ott_key == "ott_postponed" and ott_badge:
            status_badge = f"<b>{ott_badge}</b>"
        else:
            status_badge = f"<b>🔄 {fmt('POSTPONED')}</b>"
    elif global_state == "pending" or not _has_confirmed_date(rel_date_raw):
        if conf_tier in ("rumour", "discussion", "plan", "report"):
            status_badge = f"<b>{conf_badge}</b>"
        elif is_ott and ott_badge:
            status_badge = f"<b>{ott_badge}</b>"
        else:
            status_badge = f"<b>⏳ {fmt('PENDING / DATE TBA')}</b>"
    elif conf_tier in ("rumour", "discussion", "plan", "report"):
        status_badge = f"<b>{conf_badge}</b>"
    else:
        status_badge = f"<b>✅ {fmt(date_prec.upper() if date_prec else 'UPCOMING')}</b>"

    langs_val = str(item.get("languages") or "").strip()
    og_val = str(item.get("og_language") or "").strip()
    c_flag_val = str(item.get("country_flag") or "").strip()
    if not c_flag_val or not langs_val or not og_val:
        inf_l, inf_og, inf_cf = _infer_meta_lang_and_country(
            combined_txt,
            platform=platform_raw,
            raw_languages=langs_val if langs_val != "TBA" else "",
        )
        langs_val = langs_val or inf_l
        og_val = og_val or inf_og
        c_flag_val = c_flag_val or inf_cf
    flag_only = c_flag_val.split(" ", 1)[0] if c_flag_val else "🌐"
    industry_label = "🇮🇳 Indian Cinema" if "India" in c_flag_val else c_flag_val
    year = escape(str(item.get("year") or ""))
    is_project_card = eff_cat in ("director", "actors")
    is_unconfirmed_project = is_project_card and conf_tier in ("rumour", "discussion", "plan", "report")
    title_label = fmt("Project") if (is_project_card and not item.get("movie_query")) else fmt("Movie")
    title_line = f"<b>{title_label}:</b> {flag_only} <b>{escape(title_raw)}</b> ({year})" if year else f"<b>{title_label}:</b> {flag_only} <b>{escape(title_raw)}</b>"

    # Strict Update Type separation (Announcement / Postponed / Delayed / Confirmed / Pending / etc.)
    display_utype = stored_utype or _resolve_update_type(
        eff_cat, global_state, combined_txt, rel_date_raw, conf_tier, is_postponed,
    )
    eff_rel_type = release_type_val or (
        "OTT" if is_ott else ("Theatrical" if eff_cat in ("upcoming", "production", "teaser", "trailer", "director", "actors") else "Unconfirmed")
    )

    core_lines = [
        header,
        DIVIDER,
    ]
    if is_unconfirmed_project:
        core_lines.append(f"<i>⚠️ {fmt('NOT A CONFIRMED PROJECT')}</i>")
    core_lines.append(title_line)

    # Crew & metadata section (never guess; show Unconfirmed when missing and caption budget allows)
    crew_verified: list[str] = []
    crew_unconfirmed: list[str] = []
    actor_lbl = fmt("Planned Actors") if is_unconfirmed_project else fmt("Actors")
    if raw_actors:
        crew_verified.append(f"<b>◈</b>  {actor_lbl}: <b>{escape(', '.join(raw_actors[:4]))}</b>")
    elif eff_cat not in ("events", "celebrations", "awards", "festivals", "promotions"):
        crew_unconfirmed.append(f"<b>◈</b>  {actor_lbl}: <i>Unconfirmed</i>")

    if director_name:
        crew_verified.append(f"<b>◈</b>  {fmt('Director')}: <b>{escape(director_name)}</b>")
    elif eff_cat in ("upcoming", "series", "ott", "production", "teaser", "trailer"):
        crew_unconfirmed.append(f"<b>◈</b>  {fmt('Director')}: <i>Unconfirmed</i>")

    if producer_name:
        crew_verified.append(f"<b>◈</b>  {fmt('Producer')}: <b>{escape(producer_name)}</b>")
    elif eff_cat in ("upcoming", "series", "production"):
        crew_unconfirmed.append(f"<b>◈</b>  {fmt('Producer')}: <i>Unconfirmed</i>")

    if prod_house:
        crew_verified.append(f"<b>◈</b>  {fmt('Production House')}: <b>{escape(prod_house)}</b>")

    if music_director:
        crew_verified.append(f"<b>◈</b>  {fmt('Music Director')}: <b>{escape(music_director)}</b>")
    elif music_sub:
        crew_verified.append(f"<b>◈</b>  {fmt('Music')}: <b>{escape(music_sub)}</b>")

    if writer_name:
        crew_verified.append(f"<b>◈</b>  {fmt('Writer')}: <b>{escape(writer_name)}</b>")

    if genre_val:
        crew_verified.append(f"<b>◈</b>  {fmt('Genre')}: <b>{escape(genre_val)}</b>")

    crew_verified.append(f"<b>◈</b>  {fmt('Industry')}: <b>{escape(industry_label)}</b>")

    # Mandatory Update Information block (strictly separated Category / Update Type / Status / Release Type / Dates)
    status_label = fmt("Official Confirmation") if is_project_card else fmt("Status")
    update_lines = [
        "",
        f"<b>◈</b>  {fmt('Category')}: <b>{cat_emoji} {escape(cat_name)}</b>",
        f"<b>◈</b>  {fmt('Update Type')}: <b>{state_icon} {escape(display_utype)}</b>",
        f"<b>◈</b>  {status_label}: {status_badge}",
        f"<b>◈</b>  {fmt('Release Type')}: <b>{escape(eff_rel_type)}</b>",
    ]
    if is_project_card:
        ann_status = "Officially Announced" if conf_tier == "confirmed" else "Planned / Not Officially Announced"
        update_lines.append(f"<b>◈</b>  {fmt('Announcement')}: <b>{escape(ann_status)}</b>")

    is_event_card = eff_cat in ("events", "celebrations", "awards", "festivals", "promotions")
    is_media_subcard = eff_cat in ("song", "teaser", "trailer", "production")
    if is_event_card:
        if event_sub:
            update_lines.append(f"<b>◈</b>  {fmt('Event')}: <b>{escape(event_sub)}</b>")
        ev_date_val = rel_date_raw if _has_confirmed_date(rel_date_raw) else "Unconfirmed / TBA"
        update_lines.append(f"<b>◈</b>  {fmt('Event Date')}: <b>{escape(ev_date_val)}</b>")
        if event_venue:
            update_lines.append(f"<b>◈</b>  {fmt('Venue')}: <b>{escape(event_venue)}</b>")
        if event_location and event_location.lower() not in event_venue.lower():
            update_lines.append(f"<b>◈</b>  {fmt('Location')}: <b>{escape(event_location)}</b>")
        if chief_guest:
            update_lines.append(f"<b>◈</b>  {fmt('Chief Guest')}: <b>{escape(chief_guest)}</b>")
        if event_status:
            update_lines.append(f"<b>◈</b>  {fmt('Event Update')}: <b>{escape(event_status)}</b>")
    elif is_media_subcard:
        date_lbl = fmt("Scheduled Date") if eff_cat == "production" else fmt("Release Date")
        dt_disp = rel_date_raw if _has_confirmed_date(rel_date_raw) else "Unconfirmed / TBA"
        update_lines.append(f"<b>◈</b>  {date_lbl}: <b>{escape(dt_disp)}</b>")
    else:
        if is_ott:
            ott_plat_clean = _detect_platforms(platform_raw) or (platform_raw if platform_raw.lower() not in ("", "official ott", "ott") else "Unconfirmed")
            update_lines.append(f"<b>◈</b>  {fmt('Platform')}: <b>{escape(ott_plat_clean)}</b>")
            rel_disp = rel_date_raw if _has_confirmed_date(rel_date_raw) else ("Postponed (New Date TBA)" if is_postponed else "Unconfirmed / TBA")
            update_lines.append(f"<b>◈</b>  {fmt('Release Date')}: <b>{escape(rel_disp)}</b>")
            if is_postponed and str(item.get("original_date") or "").strip():
                update_lines.append(f"<b>◈</b>  {fmt('Original OTT Date')}: <b>{escape(str(item['original_date']).strip())}</b>")
        else:
            rel_lbl = fmt("Expected Release") if is_unconfirmed_project else fmt("Release Date")
            if _has_confirmed_date(rel_date_raw):
                theatre_val = rel_date_raw
            elif is_postponed:
                theatre_val = "Postponed (New Date TBA)"
            else:
                theatre_val = "Unconfirmed / TBA"
            update_lines.append(f"<b>◈</b>  {rel_lbl}: <b>{escape(theatre_val)}</b>")
            if is_postponed and str(item.get("original_date") or "").strip():
                update_lines.append(f"<b>◈</b>  {fmt('Original Date')}: <b>{escape(str(item['original_date']).strip())}</b>")

    prod_status_val = str(item.get("production_status") or "").strip() or _meta_val(r"Production Status:\s*([^\n|]+)") or _detect_production_status(combined_txt, eff_cat)
    if prod_status_val == "IN PRODUCTION":
        update_lines.append(f"<b>◈</b>  {fmt('Production Status')}: <b>🎬 IN PRODUCTION</b>")
    if prod_stage and prod_stage.upper() != "IN PRODUCTION":
        update_lines.append(f"<b>◈</b>  {fmt('Production')}: <b>{escape(prod_stage)}</b>")
    if shoot_plan:
        update_lines.append(f"<b>◈</b>  {fmt('Shooting Plan')}: <b>{escape(shoot_plan)}</b>")
    if expected_shoot and expected_shoot.lower() not in shoot_plan.lower():
        update_lines.append(f"<b>◈</b>  {fmt('Expected Shoot')}: <b>{escape(expected_shoot)}</b>")

    og_clean = "Unconfirmed / TBA" if (not og_val or og_val.upper() == "TBA") else og_val
    langs_clean = "Unconfirmed / TBA" if (not langs_val or langs_val.upper() == "TBA") else langs_val
    update_lines.append(f"<b>◈</b>  {fmt('OG Language')}: <b>{escape(og_clean)}</b>")
    lang_field = fmt("OTT Languages") if is_ott else fmt("Release Language")
    update_lines.append(f"<b>◈</b>  {lang_field}: <b>{escape(langs_clean)}</b>")

    rating_val = item.get("rating")
    if rating_val and not is_event_card and not is_media_subcard and not is_unconfirmed_project:
        update_lines.append(f"<b>◈</b>  {fmt('IMDb')}: <b>{rating_val} / 10</b>")
    if source_name:
        update_lines.append(f"<b>◈</b>  {fmt('Source')}: <b>{escape(source_name)}</b>")
    pub_date_disp = str(item.get("source_pub_date") or "").strip() or _meta_val(r"Published:\s*([^\n|]+)")
    if pub_date_disp:
        update_lines.append(f"<b>◈</b>  {fmt('News Date')}: <b>{escape(pub_date_disp[:22])}</b>")
    ver_date_disp = str(item.get("verified_at") or "").strip()
    if ver_date_disp:
        update_lines.append(f"<b>◈</b>  {fmt('Verified')}: <b>{escape(ver_date_disp[:12])}</b>")

    footer = f"\n\n<i>— {escape(BRAND_NAME)} · @{escape(BOT_USERNAME or 'multivoxbot')}</i>" if not is_dm else ""
    max_cap = 1020

    # Assemble caption respecting Telegram 1024-char limit: drop optional Unconfirmed crew placeholders first!
    lines = core_lines + crew_verified + crew_unconfirmed + update_lines
    body = "\n".join(lines)
    while len(body) + len(footer) > max_cap and crew_unconfirmed:
        crew_unconfirmed.pop()
        lines = core_lines + crew_verified + crew_unconfirmed + update_lines
        body = "\n".join(lines)
    while len(body) + len(footer) > max_cap and len(lines) > 8:
        lines.pop()
        body = "\n".join(lines)

    # Clean summary note (strip internal meta prefix lines if coming from stored overview)
    clean_note = re.sub(
        r"^(?:(?:Director|Actor\(s\)|Producer|Production House|Music Director|Writer|Genre|Release Type|Update Type|Category|Production Status|Status|Confirmation|Stage|Shooting Plan|Expected Shoot|Music|Event|Event Status|Venue|Location|Chief Guest|Source|Source Tier|Verified|Original Date|Published|Sources):[^\n]+\n?)+",
        "",
        overview_raw or headline_raw,
    ).strip()
    if clean_note:
        prefix = f"\n\n<blockquote><b>{fmt('Update')}:</b> "
        suffix = "</blockquote>"
        raw_budget = max_cap - len(body) - len(footer) - len(prefix) - len(suffix)
        if raw_budget > 45:
            cand = clean_note if len(clean_note) <= raw_budget else clean_note[:raw_budget - 3].rsplit(" ", 1)[0] + "…"
            esc_cand = escape(cand)
            while len(esc_cand) > raw_budget and len(cand) > 10:
                cand = cand[:-6].rsplit(" ", 1)[0] + "…"
                esc_cand = escape(cand)
            if len(esc_cand) <= raw_budget:
                body += prefix + esc_cand + suffix
    return body + footer, eff_cat, is_ott


def format_channel_update_caption(item: dict) -> tuple[str, InlineKeyboardMarkup]:
    caption, _, _ = _build_professional_card_text(item, is_dm=False)
    bot_uname = (BOT_USERNAME or "multivoxbot").lstrip("@")
    uk = str(item.get("update_key") or "").strip()
    if uk:
        imdb_btn_url = f"https://t.me/{bot_uname}?start=rel_imdb_{uk}"
        lb_btn_url = f"https://t.me/{bot_uname}?start=rel_lb_{uk}"
        src_btn_url = f"https://t.me/{bot_uname}?start=rel_src_{uk}"
    else:
        imdb_btn_url = f"https://t.me/{bot_uname}?start=start"
        lb_btn_url = f"https://t.me/{bot_uname}?start=start"
        src_btn_url = f"https://t.me/{bot_uname}?start=start"
    row1 = [
        InlineKeyboardButton(text="⭐  IMDb", url=imdb_btn_url),
        InlineKeyboardButton(text="🟢  Letterboxd", url=lb_btn_url),
    ]
    row2 = [
        InlineKeyboardButton(text=f"📰  {fmt('Source')}", url=src_btn_url),
        InlineKeyboardButton(text=f"🤖  {fmt('Open Bot')}", url=f"https://t.me/{bot_uname}?start=start"),
    ]
    return caption, InlineKeyboardMarkup(inline_keyboard=[row1, row2])


async def send_release_in_dm(message, mode: str, update_key: str) -> bool:
    """Open a channel release button directly inside the bot DM with rich interactive cards."""
    item = await get_posted_update(update_key)
    if not item:
        return False

    title = str(item.get("title") or "Movie Update")
    year = str(item.get("year") or "")
    platform = str(item.get("platform") or "TBA")
    rel_date = str(item.get("release_date") or "TBA")
    src_url = str(item.get("url") or "")
    poster = str(item.get("poster") or "")
    overview = str(item.get("overview") or "")
    imdb_id = str(item.get("imdb_id") or "")
    rating = item.get("rating") or None
    lb_url = str(item.get("lb_url") or f"https://letterboxd.com/search/{quote(title)}/")
    imdb_url = (
        f"https://www.imdb.com/title/{imdb_id}/"
        if imdb_id.startswith("tt")
        else f"https://www.imdb.com/find/?q={quote(title)}"
    )

    if mode in ("imdb", "lb"):
        status = await message.answer(f"<i>{fmt('Loading movie card...')}</i>")
        movie = None
        if _is_clean_movie_candidate(title):
            try:
                cand_m = await lookup_movie(f"{title} {year}".strip())
                if cand_m and _is_verified_movie_match(title, f"{title} {year} {overview}", cand_m):
                    movie = cand_m
            except Exception:
                movie = None
        if not movie:
            movie = {
                "title": title,
                "year": year or "N/A",
                "type": "Feature Film",
                "rating": rating or None,
                "genre": platform,
                "runtime": None,
                "cast": "N/A",
                "plot": overview or f"Platform: {platform} · Release Date: {rel_date}",
                "imdb_id": imdb_id,
                "lb_url": lb_url,
                "poster": poster if _is_valid_poster_url(poster) else None,
                "source": "IMDb + Letterboxd",
            }
        from handlers.admin import _send_movie_result
        await _send_movie_result(message, status, movie)
        meta_row = [
            InlineKeyboardButton(text="⭐  Open IMDb", url=imdb_url),
            InlineKeyboardButton(text="🟢  Open Letterboxd", url=lb_url),
        ]
        rows = [meta_row]
        if src_url.startswith("http"):
            rows.append([InlineKeyboardButton(text=f"📰  {fmt('Read Full Source')}", url=src_url)])
        rows.append([InlineKeyboardButton(text=f"←  {fmt('Menu')}", callback_data="menu:home")])
        await message.answer(
            f"<b>◈</b>  {fmt('Platform')}: <b>{escape(platform)}</b>  ·  "
            f"<b>◈</b>  {fmt('Release')}: <b>{escape(rel_date)}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return True

    dm_cat = str(item.get("category") or "")
    caption, _, _ = _build_professional_card_text(item, is_dm=True)
    dm_dir = ""
    dm_actors: list[str] = []
    dir_line_m = re.search(r"Director:\s*([^\n|]+)", overview)
    act_line_m = re.search(r"Actor(?:\(s\))?:\s*([^\n|]+)", overview)
    if dir_line_m:
        dm_dir = dir_line_m.group(1).strip()
    if act_line_m:
        dm_actors = [a.strip() for a in act_line_m.group(1).split(",") if a.strip()][:2]
    if not dm_dir and not dm_actors and (dm_cat == "director" or _DIRECTOR_SIGNAL_RE.search(f"{title} {overview}")):
        dm_dir, dm_actors = _extract_director_actor_from_headline(f"{overview or title}")

    rows = [
        [
            InlineKeyboardButton(text="⭐  IMDb", url=imdb_url),
            InlineKeyboardButton(text="🟢  Letterboxd", url=lb_url),
        ]
    ]
    if src_url.startswith("http"):
        rows.append([InlineKeyboardButton(text=f"🔗  {fmt('Open Original Article')}", url=src_url)])
    rows.append([
        InlineKeyboardButton(text=f"🍿  {fmt('More OTT Releases')}", callback_data="hub:ott"),
        InlineKeyboardButton(text=f"←  {fmt('Menu')}", callback_data="menu:home"),
    ])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)

    if dm_cat == "director" and (dm_dir or dm_actors):
        try:
            async with aiohttp.ClientSession() as p_sess:
                card_entries: list[tuple[str, str, bytes]] = []
                single_url = ""
                if dm_dir:
                    vdn, vdu = await _lookup_verified_person_photo(p_sess, dm_dir, role="director")
                    if vdu:
                        single_url = vdu
                        db = await _download_image_bytes(p_sess, vdu)
                        if db:
                            card_entries.append(("DIRECTOR", vdn or dm_dir, db))
                for an in dm_actors[:2]:
                    van, vau = await _lookup_verified_person_photo(p_sess, an, role="actor")
                    if vau:
                        single_url = single_url or vau
                        ab = await _download_image_bytes(p_sess, vau)
                        if ab:
                            card_entries.append(("ACTOR", van or an, ab))
                if len(card_entries) >= 2:
                    card_bytes = _build_director_actor_card(card_entries)
                    if card_bytes:
                        await message.answer_photo(
                            photo=BufferedInputFile(card_bytes, filename="director_update.jpg"),
                            caption=caption,
                            reply_markup=kb,
                        )
                        return True
                if single_url:
                    await message.answer_photo(photo=single_url, caption=caption, reply_markup=kb)
                    return True
        except Exception:
            pass

    if _is_valid_poster_url(poster):
        try:
            await message.answer_photo(photo=poster, caption=caption, reply_markup=kb)
            return True
        except Exception:
            pass
    await message.answer(caption, reply_markup=kb, disable_web_page_preview=False)
    return True


def format_latest_ott_list(items: list[dict]) -> tuple[str, InlineKeyboardMarkup]:
    month_lbl = _ist_today().strftime("%B %Y")
    if not items:
        text = (
            f"<b>🍿 {fmt('MOVIE & OTT UPDATES')} · {fmt(month_lbl.upper())}</b>\n"
            f"{DIVIDER}\n"
            f"<blockquote>{fmt('Could not fetch live updates right now. Please try again in a moment!')}</blockquote>"
        )
    else:
        lines: list[str] = []
        for idx, it in enumerate(items[:8], start=1):
            t = escape(str(it.get("title") or "Movie")[:44])
            plat = escape(str(it.get("platform") or "OTT"))
            dt = escape(str(it.get("release_date") or "TBA"))
            badge_map = {
                "ott": "📺",
                "released": "✅",
                "director": "🎥",
                "actors": "⭐",
                "production": "🎞️",
                "postponed": "🔄",
                "pending": "⏳",
                "teaser": "⚡",
                "trailer": "🎞",
                "song": "🎵",
                "events": "🎤",
                "celebrations": "🎉",
                "awards": "🏆",
                "festivals": "🎭",
                "promotions": "📸",
                "breaking": "📢",
                "rumour": "⚠️",
                "upcoming": "🎬",
            }
            cat_str = str(it.get("category") or "upcoming")
            comb = f"{it.get('headline') or ''} {it.get('overview') or ''}"
            is_ott_l, _, is_post_l, is_pend_l = _resolve_update_status(
                it, comb, cat_str, platform=str(it.get("platform") or ""), rel_date=str(it.get("release_date") or "")
            )
            conf_t, conf_b = _detect_confirmation_tier(comb, cat_str)
            g_st_l = str(it.get("global_state") or "") or _classify_global_state(is_post_l, str(it.get("release_date") or ""), conf_t, comb)
            eff_cat_l = "ott" if (is_ott_l and cat_str not in ("director", "actors", "rumour", "teaser", "trailer", "song", "events", "celebrations", "awards", "festivals", "promotions", "breaking")) else cat_str
            badge = badge_map.get(eff_cat_l, "🎬")
            if conf_t in ("rumour", "discussion", "plan", "report"):
                st_tag = f"{conf_b} · {g_st_l.upper()}"
            elif g_st_l == "postponed":
                st_tag = "🔄 POSTPONED"
            elif g_st_l == "pending":
                st_tag = "⏳ PENDING"
            else:
                st_tag = "📅 UPCOMING"
            lines.append(f"{idx}. {badge} <b>{t}</b>\n    <i>{plat}</i> · <code>{dt}</code> · {st_tag}")
        body = "\n\n".join(lines)
        text = (
            f"<b>🍿 {fmt('LIVE MOVIE & OTT UPDATES')} · {fmt(month_lbl.upper())}</b>\n"
            f"{DIVIDER}\n"
            f"{body}\n\n"
            f"<i>{fmt('Use /imdb or /letterboxd + movie name for full poster, 4★ rating & Watch Later!')}</i>"
        )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"🎬  {fmt('Search Movie')}", callback_data="hub:search"),
                InlineKeyboardButton(text=f"↻  {fmt('Refresh')}", callback_data="hub:ott"),
            ],
            [
                InlineKeyboardButton(text=f"←  {fmt('Home')}", callback_data="menu:home"),
            ],
        ]
    )
    return text, kb


async def _get_autoforward_blocked_refs() -> set[str]:
    blocked: set[str] = set()
    for key in (
        "autoforward_source_id",
        "autoforward_target_id",
        "autoforward_source_uname",
        "autoforward_target_uname",
    ):
        val = (await get_bot_setting(key, "")).strip().lower()
        if val:
            blocked.add(val)
    return blocked


async def is_autoforward_channel(channel_ref: str) -> bool:
    ref = (channel_ref or "").strip().lower()
    if not ref:
        return False
    blocked = await _get_autoforward_blocked_refs()
    return ref in blocked


async def get_active_updates_channel() -> str:
    stored = (await get_bot_setting("updates_channel_id", "")).strip()
    ch = stored or UPDATES_CHANNEL_ID
    if ch and await is_autoforward_channel(ch):
        logger.warning("Blocked updates/news post to Auto Forward channel: %s", ch)
        return ""
    return ch


async def is_autopost_enabled() -> bool:
    raw = (await get_bot_setting("autopost_enabled", "")).strip()
    if raw == "":
        return AUTO_POST_ENABLED
    return raw == "1"


def _normalize_chat_target(raw: str) -> int | str:
    s = raw.strip()
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if not s.startswith("@"):
        return f"@{s}"
    return s


async def _send_channel_item(bot: Bot, target: int | str, item: dict) -> int | None:
    caption, kb = format_channel_update_caption(item)
    cat = str(item.get("category") or "")
    poster = str(item.get("poster") or "").strip()
    dir_name = str(item.get("director_name") or "").strip()
    dir_photo = str(item.get("director_photo") or "").strip()
    actor_photos = [p for p in (item.get("actor_photos") or []) if isinstance(p, dict) and p.get("photo")]

    # Prioritize verified Director + Actor split-portrait card on director next-movie & collab updates!
    if dir_photo and actor_photos and (cat == "director" or not _is_valid_poster_url(poster)):
        try:
            async with aiohttp.ClientSession() as img_sess:
                card_entries: list[tuple[str, str, bytes]] = []
                d_bytes = await _download_image_bytes(img_sess, dir_photo)
                if d_bytes:
                    card_entries.append(("DIRECTOR", dir_name or "Director", d_bytes))
                for ap in actor_photos[:2]:
                    a_bytes = await _download_image_bytes(img_sess, str(ap.get("photo") or ""))
                    if a_bytes:
                        card_entries.append(("ACTOR", str(ap.get("name") or "Actor"), a_bytes))
            if len(card_entries) >= 2:
                card_bytes = _build_director_actor_card(card_entries)
                if card_bytes:
                    sent = await bot.send_photo(
                        chat_id=target,
                        photo=BufferedInputFile(card_bytes, filename="director_update.jpg"),
                        caption=caption,
                        reply_markup=kb,
                    )
                    return getattr(sent, "message_id", None)
        except TelegramBadRequest:
            pass
        except Exception as exc:
            logger.debug("Split card send fallback: %s", exc)

    # Director photo + verified movie poster side-by-side when no actor photo is present
    if cat == "director" and dir_photo and _is_valid_poster_url(poster):
        try:
            async with aiohttp.ClientSession() as img_sess:
                d_bytes = await _download_image_bytes(img_sess, dir_photo)
                p_bytes = await _download_image_bytes(img_sess, poster)
            if d_bytes and p_bytes:
                card_bytes = _build_director_actor_card([
                    ("DIRECTOR", dir_name or "Director", d_bytes),
                    ("MOVIE", str(item.get("title") or "Next Film"), p_bytes),
                ])
                if card_bytes:
                    sent = await bot.send_photo(
                        chat_id=target,
                        photo=BufferedInputFile(card_bytes, filename="director_movie.jpg"),
                        caption=caption,
                        reply_markup=kb,
                    )
                    return getattr(sent, "message_id", None)
        except Exception:
            pass

    # Single verified portrait fallback for director updates
    if cat == "director" and (dir_photo or actor_photos):
        single_photo = dir_photo or str(actor_photos[0].get("photo") or "")
        if _is_valid_person_photo_url(single_photo):
            try:
                sent = await bot.send_photo(chat_id=target, photo=single_photo, caption=caption, reply_markup=kb)
                return getattr(sent, "message_id", None)
            except TelegramBadRequest:
                pass

    if _is_valid_poster_url(poster):
        try:
            sent = await bot.send_photo(chat_id=target, photo=poster, caption=caption, reply_markup=kb)
            return getattr(sent, "message_id", None)
        except TelegramBadRequest:
            pass
    sent = await bot.send_message(chat_id=target, text=caption, reply_markup=kb, disable_web_page_preview=False)
    return getattr(sent, "message_id", None)


async def _fetch_article_context(session: aiohttp.ClientSession, url: str) -> dict:
    """Open original news article URL to inspect full body text, meta tags & JSON-LD datePublished
    (never relying on Google News RSS headline alone!). Returns safely on timeouts or paywalls."""
    out = {"opened": False, "final_url": url, "body": "", "pub_date": "", "desc": ""}
    if not url or not url.startswith(("http://", "https://")):
        return out
    try:
        async with session.get(
            url,
            headers={**_HEADERS, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"},
            allow_redirects=True,
            timeout=aiohttp.ClientTimeout(total=7),
        ) as resp:
            if resp.status != 200:
                return out
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if "html" not in ctype and "text" not in ctype:
                return out
            raw = await resp.content.read(250_000)
            html_txt = raw.decode("utf-8", errors="ignore")
            out["final_url"] = str(resp.url)
            out["opened"] = True
            # Extract publication date from JSON-LD or OpenGraph meta tags
            pd_m = re.search(
                r'(?:"datePublished"|property=["\']article:published_time["\']\s+content=)[^0-9]{0,20}(20\d{2}-\d{2}-\d{2})',
                html_txt,
                re.IGNORECASE,
            )
            if pd_m:
                out["pub_date"] = pd_m.group(1)
            # Extract meta description
            md_m = re.search(
                r'<meta[^>]+(?:name=["\']description["\']|property=["\']og:description["\'])[^>]+content=["\']([^"\']{15,400})["\']',
                html_txt,
                re.IGNORECASE,
            )
            if md_m:
                out["desc"] = unescape(md_m.group(1)).strip()
            # Strip script/style/noscript tags and extract readable body excerpt
            cleaned = re.sub(r"<(?:script|style|noscript|svg|nav|footer)[^>]*>.*?</(?:script|style|noscript|svg|nav|footer)>", " ", html_txt, flags=re.I | re.S)
            cleaned = re.sub(r"<[^>]+>", " ", cleaned)
            cleaned = re.sub(r"\s+", " ", unescape(cleaned)).strip()
            out["body"] = cleaned[:2500]
    except Exception as exc:
        logger.debug("Article fetch skip (%s): %s", url[:60], exc)
    return out


async def _live_verify_before_post(session: aiohttp.ClientSession, item: dict) -> tuple[bool, str]:
    """BOT SELF-CHECK before Telegram publishing:
    1) Rejects video games / non-cinema items immediately.
    2) Checks permanent released_registry so already-released/cancelled items NEVER re-appear.
    3) Opens the ORIGINAL ARTICLE URL (never relying on RSS headline alone!) to verify full body text,
       publication date, terminal statuses, and hidden 'already released/streaming' clues.
    4) If TMDB_API_KEY is configured, checks exact TMDB release date & watch/providers availability.
    5) Always runs a live Google News RSS cross-check on the exact title."""
    title = str(item.get("title") or "").strip()
    mq = str(item.get("movie_query") or title).strip()
    cat = str(item.get("category") or "upcoming").lower()
    domain = str(item.get("validation_domain") or _classify_domain(cat, str(item.get("headline") or ""), is_ott=(cat == "ott")))
    headline = str(item.get("headline") or "")
    item_url = str(item.get("url") or "").strip()
    target_plat = _detect_platforms(str(item.get("platform") or "")).lower()
    today = _ist_today()
    ent_key = _canonical_entity_key(title or headline, item=item)

    if _is_non_cinema_item(f"{title} {headline}"):
        return False, "non_cinema_or_game"

    # 0) Check permanent released_registry first (independent domain: theatrical vs ott vs series vs music vs events)
    # Skip generic single-word stopwords so any historically poisoned rows (e.g. 'here', 'root') are auto-ignored.
    if ent_key and _is_safe_entity_for_registry_or_rss(ent_key):
        try:
            reg_st = await is_entity_released(ent_key, domain)
            if reg_st:
                return False, f"already_in_released_registry:{reg_st.lower()}"
        except Exception:
            pass

    # 1) Open original article (skip TMDB canonical URLs) to inspect body text & datePublished
    if item_url and not item_url.startswith("https://www.themoviedb.org/"):
        art = await _fetch_article_context(session, item_url)
        if art.get("opened"):
            item["article_verified"] = True
            if art.get("final_url"):
                item["final_source_url"] = art["final_url"]
            if art.get("desc"):
                item["article_desc"] = str(art["desc"])[:600]
            art_pub = str(art.get("pub_date") or "")
            if art_pub:
                pd_ok_art, pd_why_art, pd_iso_art = _validate_news_pub_date(art_pub)
                if not pd_ok_art:
                    return False, f"article_{pd_why_art}"
                item["source_pub_date"] = pd_iso_art
            check_blob = f"{art.get('desc') or ''} {art.get('body') or ''}"[:1800]
            if check_blob:
                # Only reject on article body if it strongly concerns THIS item (title tokens appear in body)
                norm_t = _norm_cmp(title or mq)
                norm_b = _norm_cmp(check_blob)
                if norm_t and (norm_t in norm_b or any(len(w) >= 5 and w in norm_b for w in norm_t.split()[:2])):
                    if _HARD_GAMING_ONLY_RE.search(f"{title} {art.get('desc') or ''}") and _is_non_cinema_item(f"{title} {art.get('desc') or ''}"):
                        return False, "article_body_game_or_non_cinema"
                    term_body = _detect_terminal_status(art.get("desc") or "")
                    if term_body:
                        return False, f"article_{term_body.lower()}"
                    if domain == "ott" and _OTT_RELEASED_RE.search(art.get("desc") or ""):
                        return False, "article_already_streaming"
                    if domain == "events" and not item.get("event_venue"):
                        ev_det = _extract_event_details(check_blob)
                        if ev_det.get("venue"):
                            item["event_venue"] = ev_det["venue"]
                        if ev_det.get("location") and not item.get("event_location"):
                            item["event_location"] = ev_det["location"]
                    if cat == "awards":
                        _, _, aw_blk = _detect_award_classification(f"{headline} {art.get('desc') or ''}")
                        if aw_blk:
                            return False, "article_awards_winners_announced"
                    if domain not in ("ott", "projects") and _ALREADY_DONE_OR_RELEASED_RE.search(art.get("desc") or ""):
                        if not _extract_postponement_evidence(f"{headline} {art.get('desc') or ''}")[0]:
                            return False, "article_already_released_or_completed"

    # Skip heavy live movie-release query only for pure director/actor collaboration announcements without movie title
    is_collab_only = cat in ("director", "actors") and not item.get("movie_query")

    # A) Live TMDB check (when API key is set and item is a movie/OTT/project with a title)
    if TMDB_API_KEY and mq and not is_collab_only and cat not in ("awards", "festivals"):
        try:
            s_url = f"https://api.themoviedb.org/3/search/movie?api_key={TMDB_API_KEY}&query={quote(mq)}"
            async with session.get(s_url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    for m in (data.get("results") or [])[:3]:
                        m_title = str(m.get("title") or "")
                        if _norm_cmp(m_title) != _norm_cmp(mq):
                            continue
                        tid = m.get("id")
                        m_rel = str(m.get("release_date") or "").strip()
                        if m_rel and domain in ("theatrical", "music"):
                            try:
                                m_dt = datetime.date.fromisoformat(m_rel)
                                if m_dt <= today:
                                    return False, f"tmdb_already_released:{m_rel}"
                            except ValueError:
                                pass
                        if tid and domain == "ott":
                            prov = await _fetch_tmdb_providers(session, int(tid))
                            if prov:
                                prov_low = prov.lower()
                                if (not target_plat) or any(tok.strip() in prov_low for tok in target_plat.split("/") if tok.strip()):
                                    return False, f"tmdb_already_streaming:{prov}"
                        if tid:
                            d_url = f"https://api.themoviedb.org/3/movie/{tid}?api_key={TMDB_API_KEY}"
                            async with session.get(d_url, timeout=aiohttp.ClientTimeout(total=6)) as d_resp:
                                if d_resp.status == 200:
                                    det = await d_resp.json()
                                    st_val = str(det.get("status") or "").lower()
                                    if st_val in ("canceled", "cancelled"):
                                        return False, "tmdb_cancelled"
                                    if st_val == "released" and domain == "theatrical":
                                        return False, "tmdb_status_released"
                        break
        except Exception as exc:
            logger.debug("Live TMDB verify skip: %s", exc)

    # B) Live Google News RSS cross-check (works even without TMDB_API_KEY!)
    norm_ent = _norm_cmp(mq)
    item_yr = int(item.get("target_year") or 0)
    if norm_ent and _is_safe_entity_for_registry_or_rss(norm_ent) and not is_collab_only:
        try:
            if domain == "ott":
                q = f'"{mq}" (OTT OR streaming OR Netflix OR "Prime Video" OR Hotstar) ("now streaming" OR "streaming now" OR "available to stream" OR "out now on" OR "OTT released")'
            elif domain == "events":
                q = f'"{mq}" (event OR festival OR awards OR ceremony) ("held yesterday" OR "concluded" OR "took place" OR "highlights out" OR "event cancelled")'
            elif domain == "music":
                q = f'"{mq}" (song OR album OR music OR teaser OR trailer) ("song out now" OR "teaser out now" OR "trailer out now" OR "watch now" OR "already released")'
            elif domain == "series":
                q = f'"{mq}" (series OR season OR show) ("now streaming" OR "released on" OR "cancelled" OR "shelved" OR "abandoned")'
            else:
                q = f'"{mq}" (movie OR film) ("in theatres now" OR "hits theatres today" OR "box office collection" OR "movie review" OR "released on" OR "cancelled" OR "shelved" OR "abandoned")'
            ent_boundary_re = re.compile(rf"\b{re.escape(norm_ent)}\b")
            rss_url = f"https://news.google.com/rss/search?q={quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
            async with session.get(rss_url, headers=_HEADERS, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    xml_bytes = await resp.read()
                    root = ET.fromstring(xml_bytes)
                    for r_item in root.findall(".//item")[:6]:
                        r_title = _strip_source_suffix(unescape((r_item.findtext("title") or "").strip()))
                        r_pub = (r_item.findtext("pubDate") or "").strip()
                        r_title_norm = _norm_cmp(r_title)
                        if not ent_boundary_re.search(r_title_norm):
                            continue
                        # Skip very old unrelated articles from prior movies/remakes with the same name (>180 days old)
                        if r_pub:
                            try:
                                r_dt = parsedate_to_datetime(r_pub)
                                if r_dt.tzinfo is None:
                                    r_dt = r_dt.replace(tzinfo=datetime.timezone.utc)
                                if (_ist_now() - r_dt.astimezone(_IST_TZ)).days > 180:
                                    continue
                            except Exception:
                                pass
                        # For 2027+ projects/remakes/series (e.g. Harry Potter 2027), skip headlines referencing an older release year (1900-2025)
                        if item_yr >= 2027 and str(item_yr) not in r_title and _OLD_YEAR_MENTION_RE.search(r_title):
                            continue
                        if _HARD_GAMING_ONLY_RE.search(r_title) and _is_non_cinema_item(r_title):
                            return False, "live_rss_non_cinema_or_game"
                        term_st = _detect_terminal_status(r_title)
                        if term_st:
                            return False, f"live_rss_{term_st.lower()}"
                        if domain == "ott" and _OTT_RELEASED_RE.search(r_title):
                            return False, "live_rss_already_streaming"
                        if domain != "ott" and (_ALREADY_DONE_OR_RELEASED_RE.search(r_title) or _JUNK_CONTENT_RE.search(r_title)):
                            # Ignore future-dated postponement headlines
                            if not _extract_postponement_evidence(r_title)[0]:
                                return False, "live_rss_already_released_or_completed"
        except Exception as exc:
            logger.debug("Live RSS verify skip: %s", exc)

    return True, "ok"


async def post_new_updates_to_channel(
    bot: Bot,
    force: bool = False,
    max_posts: int = 6,
) -> tuple[int, str]:
    channel = await get_active_updates_channel()
    if not channel:
        return 0, "No channel set. Make bot Admin in your channel or use /setchannel @yourchannel"

    if not force:
        if not await is_autopost_enabled():
            return 0, "Auto-post is OFF"
        now = int(time.time())
        last_at = int((await get_bot_setting("last_autopost_at", "0")) or "0")
        interval_sec = max(1, AUTO_POST_INTERVAL_MINUTES) * 60
        if now - last_at < interval_sec:
            return 0, "Interval not reached"

    await set_bot_setting("last_autopost_at", str(int(time.time())))
    target = _normalize_chat_target(channel)
    was_empty = (await count_all_posted_updates()) == 0
    items = await fetch_live_release_updates(limit=60)
    if not items:
        return 0, "No live release items fetched"

    # Cross-outlet corroboration count before final validation gate
    _corroborate_sources(items)
    recent_posted = await get_recent_posted_updates(limit=120)
    batch_sigs: set[str] = set()

    fresh: list[dict] = []
    for it in items:
        if await is_update_posted(it["update_key"]):
            continue
        ok, skip_reason, verified_it = verify_update_before_publish(
            it,
            recent_posted=recent_posted,
            batch_sigs=batch_sigs,
        )
        if not ok:
            logger.debug("Skipped update (%s): %s", skip_reason, str(it.get("title") or "")[:60])
            dec = "held" if skip_reason.startswith("held_") else ("duplicate" if skip_reason.startswith("duplicate_") else "rejected")
            try:
                await record_verification_event(
                    str(it.get("update_key") or ""),
                    str(it.get("title") or ""),
                    str(it.get("category") or ""),
                    dec,
                    skip_reason,
                    source_name=str(it.get("source_name") or ""),
                    url=str(it.get("url") or ""),
                    release_date=str(it.get("release_date") or ""),
                    lifecycle_status=str(verified_it.get("lifecycle_status") or ""),
                )
                if skip_reason.startswith(("released:", "cancelled", "shelved", "abandoned")):
                    ek = _canonical_entity_key(str(it.get("title") or ""), item=it)
                    dom = str(verified_it.get("validation_domain") or _classify_domain(str(it.get("category") or ""), str(it.get("headline") or "")))
                    if ek and _is_safe_entity_for_registry_or_rss(ek):
                        await mark_entity_released(ek, dom, str(it.get("title") or ""), str(verified_it.get("lifecycle_status") or "RELEASED"), str(it.get("url") or ""))
            except Exception:
                pass
            continue
        sig = str(verified_it.get("dedup_sig") or "")
        if sig:
            batch_sigs.add(sig)
        fresh.append(verified_it)

    if not fresh:
        return 0, "All caught up — no new verified future updates"

    # Prioritize trust & 2027+ relevance: official > reliable > standard, corroborated outlets, 2027+ dated first
    _tier_rank = {"official": 0, "reliable": 1, "standard": 2}
    _state_rank = {"upcoming": 0, "postponed": 1, "pending": 2}
    fresh.sort(
        key=lambda x: (
            _tier_rank.get(str(x.get("source_tier") or "standard"), 3),
            -int(x.get("corroborated_sources") or 1),
            0 if int(x.get("target_year") or 0) >= 2027 else 1,
            _state_rank.get(str(x.get("global_state") or "pending"), 2),
        )
    )

    posted = 0
    async with aiohttp.ClientSession() as verify_sess:
        for it in fresh:
            if posted >= max_posts:
                break
            # LIVE PRE-PUBLISH CROSS-CHECK: Bot independently opens original article + queries TMDB + Google News RSS
            # for this exact title to confirm it is NOT a game, NOT cancelled, and NOT already released!
            live_ok, live_why = await _live_verify_before_post(verify_sess, it)
            if not live_ok:
                logger.info("Live check BLOCKED (%s): %s", live_why, str(it.get("title") or "")[:60])
                try:
                    await record_verification_event(
                        str(it.get("update_key") or ""),
                        str(it.get("title") or ""),
                        str(it.get("category") or ""),
                        "held" if live_why.startswith("held_") else "rejected",
                        live_why,
                        source_name=str(it.get("source_name") or ""),
                        url=str(it.get("url") or ""),
                        release_date=str(it.get("release_date") or ""),
                        lifecycle_status="RELEASED" if "released" in live_why or "streaming" in live_why else "",
                    )
                    if any(k in live_why for k in ("already_released", "already_streaming", "cancelled", "shelved", "abandoned", "winners_announced")):
                        ek = _canonical_entity_key(str(it.get("title") or ""), item=it)
                        dom = str(it.get("validation_domain") or _classify_domain(str(it.get("category") or ""), str(it.get("headline") or "")))
                        if ek and _is_safe_entity_for_registry_or_rss(ek):
                            st_tag = "CANCELLED" if "cancelled" in live_why else ("SHELVED" if "shelved" in live_why else ("ABANDONED" if "abandoned" in live_why else "RELEASED"))
                            await mark_entity_released(ek, dom, str(it.get("title") or ""), st_tag, str(it.get("url") or ""))
                except Exception:
                    pass
                continue
            it["verification_result"] = f"LIVE_VERIFIED ({it.get('validation_domain') or 'theatrical'})"
            enriched = await _enrich_with_imdb(it)
            store_overview = str(enriched.get("overview") or enriched.get("headline") or "")
            meta_lines: list[str] = []
            d_nm = str(enriched.get("director_name") or "").strip()
            a_nms = [str(a).strip() for a in (enriched.get("actor_names") or []) if str(a).strip()]
            if d_nm and "Director:" not in store_overview:
                meta_lines.append(f"Director: {d_nm}")
            if a_nms and "Actor(s):" not in store_overview:
                meta_lines.append(f"Actor(s): {', '.join(a_nms[:4])}")
            if enriched.get("producer_name") and "Producer:" not in store_overview:
                meta_lines.append(f"Producer: {enriched['producer_name']}")
            if enriched.get("production_house") and "Production House:" not in store_overview:
                meta_lines.append(f"Production House: {enriched['production_house']}")
            if enriched.get("music_director") and "Music Director:" not in store_overview:
                meta_lines.append(f"Music Director: {enriched['music_director']}")
            if enriched.get("writer_name") and "Writer:" not in store_overview:
                meta_lines.append(f"Writer: {enriched['writer_name']}")
            if enriched.get("genre") and "Genre:" not in store_overview:
                meta_lines.append(f"Genre: {enriched['genre']}")
            if enriched.get("release_type") and "Release Type:" not in store_overview:
                meta_lines.append(f"Release Type: {enriched['release_type']}")
            if enriched.get("update_type") and "Update Type:" not in store_overview:
                meta_lines.append(f"Update Type: {enriched['update_type']}")
            if enriched.get("category") and "Category:" not in store_overview:
                meta_lines.append(f"Category: {BOT_CATEGORIES.get(str(enriched['category']), ('', 'Movies'))[1]}")
            if enriched.get("production_stage") and "Stage:" not in store_overview:
                meta_lines.append(f"Stage: {enriched['production_stage']}")
            if enriched.get("shoot_plan") and "Shooting Plan:" not in store_overview:
                meta_lines.append(f"Shooting Plan: {enriched['shoot_plan']}")
            if enriched.get("expected_shoot_date") and "Expected Shoot:" not in store_overview:
                meta_lines.append(f"Expected Shoot: {enriched['expected_shoot_date']}")
            if enriched.get("music_subtype") and "Music:" not in store_overview:
                meta_lines.append(f"Music: {enriched['music_subtype']}")
            if enriched.get("event_subtype") and "Event:" not in store_overview:
                meta_lines.append(f"Event: {enriched['event_subtype']}")
            if enriched.get("event_status") and "Event Status:" not in store_overview:
                meta_lines.append(f"Event Status: {enriched['event_status']}")
            if enriched.get("event_venue") and "Venue:" not in store_overview:
                meta_lines.append(f"Venue: {enriched['event_venue']}")
            if enriched.get("event_location") and "Location:" not in store_overview:
                meta_lines.append(f"Location: {enriched['event_location']}")
            if enriched.get("chief_guest") and "Chief Guest:" not in store_overview:
                meta_lines.append(f"Chief Guest: {enriched['chief_guest']}")
            if enriched.get("source_name") and "Source:" not in store_overview:
                meta_lines.append(f"Source: {enriched['source_name']}")
            if enriched.get("lifecycle_status") and "Status:" not in store_overview:
                meta_lines.append(f"Status: {enriched['lifecycle_status']}")
            if enriched.get("production_status") and "Production Status:" not in store_overview:
                meta_lines.append(f"Production Status: {enriched['production_status']}")
            if enriched.get("confirmation_level") and "Confirmation:" not in store_overview:
                meta_lines.append(f"Confirmation: {enriched['confirmation_level']}")
            if enriched.get("source_tier") and "Source Tier:" not in store_overview:
                meta_lines.append(f"Source Tier: {enriched['source_tier']}")
            if enriched.get("original_date") and "Original Date:" not in store_overview:
                meta_lines.append(f"Original Date: {enriched['original_date']}")
            if enriched.get("source_pub_date") and "Published:" not in store_overview:
                meta_lines.append(f"Published: {enriched['source_pub_date']}")
            if enriched.get("corroborated_sources") and "Sources:" not in store_overview:
                meta_lines.append(f"Sources: {enriched['corroborated_sources']}")
            if enriched.get("verification_result") and "Verified:" not in store_overview:
                meta_lines.append(f"Verified: {enriched['verification_result']} ({enriched.get('verified_at') or _ist_today().isoformat()})")
            if meta_lines:
                store_overview = "\n".join(meta_lines) + "\n" + store_overview.strip()
            try:
                await mark_update_posted(
                    enriched["update_key"],
                    enriched.get("category", "ott"),
                    enriched.get("title", ""),
                    enriched.get("platform", ""),
                    enriched.get("release_date", ""),
                    enriched.get("url", ""),
                    poster=str(enriched.get("poster") or enriched.get("director_photo") or ""),
                    overview=store_overview,
                    imdb_id=str(enriched.get("imdb_id") or ""),
                    lb_url=str(enriched.get("lb_url") or ""),
                    year=str(enriched.get("year") or ""),
                    rating="" if enriched.get("rating") is None else str(enriched.get("rating")),
                    languages=str(enriched.get("languages") or ""),
                    og_language=str(enriched.get("og_language") or ""),
                    country_flag=str(enriched.get("country_flag") or ""),
                )
                msg_id = await _send_channel_item(bot, target, enriched)
                if msg_id:
                    try:
                        await record_channel_post(
                            target,
                            int(msg_id),
                            str(enriched.get("update_key") or ""),
                            post_kind="regular",
                            post_month=_ist_today().strftime("%Y-%m"),
                        )
                    except Exception:
                        pass
                try:
                    await record_verification_event(
                        str(enriched.get("update_key") or ""),
                        str(enriched.get("title") or ""),
                        str(enriched.get("category") or ""),
                        "posted",
                        str(enriched.get("verification_result") or "verified"),
                        source_name=str(enriched.get("source_name") or ""),
                        url=str(enriched.get("url") or ""),
                        release_date=str(enriched.get("release_date") or ""),
                        lifecycle_status=str(enriched.get("lifecycle_status") or ""),
                    )
                except Exception:
                    pass
                posted += 1
                await asyncio.sleep(1.5)
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
            except (TelegramForbiddenError, TelegramBadRequest) as exc:
                logger.warning("Channel post failed (%s): %s", channel, exc)
                return posted, f"Channel error: {exc}"
            except Exception as exc:
                logger.warning("Channel post skip: %s", exc)

    # On first-ever run, silently mark the rest of the initial backlog as seen to avoid spam bursts!
    if was_empty and len(fresh) > max_posts:
        for old_it in fresh[max_posts:]:
            await mark_update_posted(
                old_it["update_key"],
                old_it.get("category", "ott"),
                old_it.get("title", ""),
                old_it.get("platform", ""),
                old_it.get("release_date", ""),
                old_it.get("url", ""),
            )

    return posted, f"Posted {posted} fresh update(s) to {channel}"


async def _delete_tg_rows(bot: Bot, target: str | int, rows: list[dict]) -> tuple[int, int]:
    deleted_cnt = 0
    failed_cnt = 0
    for r in rows:
        row_id = int(r["id"])
        mid = int(r["message_id"])
        try:
            await bot.delete_message(chat_id=target, message_id=mid)
            await mark_channel_post_deleted(row_id)
            deleted_cnt += 1
            await asyncio.sleep(0.08)
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                await bot.delete_message(chat_id=target, message_id=mid)
                await mark_channel_post_deleted(row_id)
                deleted_cnt += 1
            except Exception:
                failed_cnt += 1
        except TelegramBadRequest as exc:
            if "not found" in str(exc).lower() or "delete" in str(exc).lower():
                await mark_channel_post_deleted(row_id)
            else:
                failed_cnt += 1
        except Exception:
            failed_cnt += 1
    return deleted_cnt, failed_cnt


async def _unpin_old_report(bot: Bot, target: str | int, report_ym: str) -> None:
    try:
        old_rep = await get_monthly_report(report_ym)
        if old_rep and int(old_rep.get("message_id") or 0) > 0 and old_rep.get("pinned"):
            await bot.unpin_chat_message(chat_id=target, message_id=int(old_rep["message_id"]))
    except Exception:
        pass


_OTT_TABLE_RELEASED_RE = re.compile(
    r"\b("
    r"now\s+streaming|streaming\s+now|is\s+streaming|currently\s+streaming|available\s+to\s+stream|"
    r"ott\s+released|now\s+available\s+on|begins?\s+streaming\s+today|hits?\s+ott\s+(?:now|today)?|"
    r"(?:out|released|releasing\s+today|streaming|now\s+live)\s+(?:now\s+)?on\s+(?:netflix|prime(?:\s+video)?|jiohotstar|hotstar|sonyliv|zee5|aha|sun\s+nxt|manoramamax|saina\s+play|apple\s*tv\+?|disney\+?|max|hulu|paramount\+?|peacock|crunchyroll|viki|mubi)|"
    r"digital\s+premiere\s+(?:out|today|now)|all\s+episodes?\s+(?:now\s+)?streaming"
    r")\b",
    re.IGNORECASE,
)

_OTT_TABLE_NOT_RELEASED_RE = re.compile(
    r"\b(will\s+stream|will\s+release|set\s+to\s+stream|to\s+stream|to\s+release|release\s+date|coming\s+soon|upcoming|expected\s+to|likely\s+to|rumou?r|leak|trailer|teaser|rights\s+sold|rights\s+bagged|rights\s+acquired|review|ending\s+explained|post[-\s]?credit|box\s+office)\b",
    re.IGNORECASE,
)


def _format_ott_title_with_year(title: str, year: str = "", max_len: int = 28) -> str:
    """Keep verified (YYYY) year and trailing S<num> season tag always visible even when long titles are clipped."""
    clean_t = re.sub(r"\s+", " ", (title or "").strip())
    # If title already ends with (YYYY), separate it cleanly first
    m_yr = re.search(r"\s*\(((?:19|20)\d{2})\)\s*$", clean_t)
    if m_yr:
        clean_t = clean_t[: m_yr.start()].strip()
        if not year:
            year = m_yr.group(1)
    # Preserve trailing season marker (e.g. 'S1', 'S12') so series badges stay readable
    season_tag = ""
    m_sn = re.search(r"\s+(S\d{1,2})\s*$", clean_t)
    if m_sn:
        season_tag = f" {m_sn.group(1)}"
        clean_t = clean_t[: m_sn.start()].strip()
    yr_s = str(year or "").strip()
    yr_suffix = ""
    if re.fullmatch(r"(?:19|20)\d{2}", yr_s) and not clean_t.endswith(f" {yr_s}") and clean_t != yr_s:
        yr_suffix = f" ({yr_s})"
    suffix = f"{season_tag}{yr_suffix}"
    if suffix:
        keep = max(6, max_len - len(suffix))
        base = clean_t if len(clean_t) <= keep else clean_t[: keep - 1].rstrip() + "…"
        return f"{base}{suffix}"
    return clean_t if len(clean_t) <= max_len else clean_t[: max_len - 1].rstrip() + "…"


async def _resolve_verified_ott_year(title: str, headline: str) -> str:
    """Verify the movie's real release year from the headline or IMDb/OMDb lookup.
    Never guesses a year if neither source confirms it."""
    max_yr = _ist_today().year + 1
    # 1. Explicit 4-digit year in headline (e.g. 'Hail Mary (2026)')
    m_hl = re.search(r"\(((?:19|20)\d{2})\)", headline or "")
    if m_hl:
        y = int(m_hl.group(1))
        if 1990 <= y <= max_yr:
            return str(y)
    # 2. Cross-check IMDb/OMDb for exact title match (allows 2025/2026 theatrical films hitting OTT in 2027!)
    try:
        mv = await lookup_movie(title)
    except Exception:
        mv = None
    if mv:
        mv_t = _norm_cmp(str(mv.get("title") or ""))
        qt = _norm_cmp(title)
        if mv_t and qt and (mv_t == qt or (len(qt) >= 4 and qt in mv_t and len(mv_t) <= len(qt) + 8)):
            my_m = re.search(r"((?:19|20)\d{2})", str(mv.get("year") or ""))
            if my_m:
                y = int(my_m.group(1))
                if 1990 <= y <= max_yr:
                    return str(y)
    return ""


_OTT_MONTH_MAP: dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_OTT_MONTH_PHRASE_RE = re.compile(
    r"\b(?:in|on|since|from|released\s+(?:in|on)|streaming\s+(?:since|from))\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:\s+\d{1,2}(?:st|nd|rd|th)?)?(?:,?\s*(20\d{2}))?\b",
    re.IGNORECASE,
)


def _matches_target_ott_month(headline: str, pub_iso: str, target_ym: str) -> bool:
    """Verify Name+Year+Month alignment: pub_iso must belong to target_ym AND if the headline
    explicitly names a release/streaming month (e.g. 'released in December 2026'), it must match target_ym."""
    if not pub_iso or not pub_iso.startswith(target_ym):
        return False
    try:
        t_yr, t_mo = int(target_ym[:4]), int(target_ym[5:7])
    except Exception:
        return False
    for m in _OTT_MONTH_PHRASE_RE.finditer(headline or ""):
        m_num = _OTT_MONTH_MAP.get(m.group(1).lower())
        y_str = m.group(2)
        if m_num and m_num != t_mo:
            return False
        if y_str and int(y_str) != t_yr:
            return False
    return True


_OTT_PRIORITY_PLATFORMS: tuple[str, ...] = (
    "netflix", "prime video", "jiohotstar", "hotstar", "disney+", "apple tv+",
    "sonyliv", "zee5", "sun nxt", "manoramamax", "aha", "saina play",
    "max", "hulu", "paramount+", "peacock", "crunchyroll", "lionsgate play",
    "hoichoi", "mubi", "viki", "u-next", "wavve", "watcha",
)


def _format_ott_short_date(iso_date: str) -> str:
    """Format YYYY-MM-DD as DD/MM for compact mobile-friendly pinned table."""
    m = re.match(r"^(20\d{2})-(\d{2})-(\d{2})", str(iso_date or "").strip())
    if m:
        return f"{m.group(3)}/{m.group(2)}"
    return "--/--"


def _ott_platform_rank(platform: str) -> int:
    pl = (platform or "").strip().lower()
    for idx, key in enumerate(_OTT_PRIORITY_PLATFORMS):
        if key in pl:
            return idx
    return len(_OTT_PRIORITY_PLATFORMS)


_OTT_LANG_SECTIONS: tuple[tuple[str, str], ...] = (
    ("ml", "1. Malayalam"),
    ("ta", "2. Tamil"),
    ("te", "3. Telugu"),
    ("kn", "4. Kannada"),
    ("hi", "5. Hindi"),
    ("en", "6. English"),
    ("ko", "7. Korean"),
    ("series", "8. Series (Web/TV)"),
    ("other", "9. International"),
)

_OTT_LANG_ALIASES: dict[str, str] = {
    "ml": "ml", "mal": "ml", "malayalam": "ml", "mollywood": "ml",
    "ta": "ta", "tam": "ta", "tamil": "ta", "kollywood": "ta",
    "te": "te", "tel": "te", "telugu": "te", "tollywood": "te",
    "kn": "kn", "kan": "kn", "kannada": "kn", "sandalwood": "kn",
    "hi": "hi", "hin": "hi", "hindi": "hi", "bollywood": "hi",
    "en": "en", "eng": "en", "english": "en", "hollywood": "en",
    "ko": "ko", "kor": "ko", "korean": "ko", "k-drama": "ko", "kdrama": "ko",
}

_OTT_HEADLINE_LANG_RE = re.compile(
    r"\b(malayalam|tamil|telugu|kannada|hindi|english|korean|k-drama|kdrama)\b",
    re.IGNORECASE,
)


def _normalize_ott_lang_key(raw_lang: str) -> str:
    """Return canonical bucket key ('ml','ta','te','kn','hi','en','ko','series') or 'other' (never guesses)."""
    tok = re.split(r"[,;/|]", str(raw_lang or "").strip().lower())[0].strip()
    tok = tok.split("-")[0].strip()
    if tok == "series":
        return "series"
    return _OTT_LANG_ALIASES.get(tok, "other")


def _extract_jw_language_code(prod_countries: list[str], audio_langs: list[str]) -> str:
    """Conservatively confirm movie/series language from JustWatch productionCountries + offer audioLanguages.
    Returns 'ml'|'ta'|'te'|'kn'|'hi'|'en'|'ko' ONLY when unambiguous; otherwise '' (goes to International/Series)."""
    countries = {str(c).upper() for c in (prod_countries or []) if c}
    base_langs = []
    seen = set()
    for l in (audio_langs or []):
        code = str(l or "").split("-")[0].strip().lower()
        if code and code not in seen:
            seen.add(code)
            base_langs.append(code)
    if "KR" in countries and ("ko" in base_langs or not base_langs):
        return "ko"
    if not base_langs:
        return ""
    if base_langs == ["ko"]:
        return "ko"
    indian_codes = [c for c in base_langs if c in ("ml", "ta", "hi", "kn", "te")]
    if "IN" in countries:
        if len(indian_codes) == 1:
            return indian_codes[0]
        if base_langs == ["en"]:
            return "en"
        return ""
    if "en" in base_langs:
        return "en"
    if len(base_langs) == 1 and base_langs[0] in ("ml", "ta", "te", "kn", "hi", "en", "ko"):
        return base_langs[0]
    return ""


def _clean_jw_platform_label(clear_name: str, short_name: str = "") -> tuple[str, int]:
    """Normalize JustWatch provider names (incl. Amazon Channels) and return (clean_label, priority_rank).
    Lower rank = preferred primary platform when a title streams on multiple services."""
    raw = re.sub(r"\s+", " ", (clear_name or "").strip())
    low = raw.lower()
    sn = (short_name or "").strip().lower()
    # Skip noisy ad/live bundle channels when better services exist
    skip_tokens = ("docustream", "howdy", "philo", "fubotv", "anime times", "danime", "my theater plus", "with ads", "standard with ads", "roku premium channel", "apple tv channel")
    mapping: tuple[tuple[tuple[str, ...], str, int], ...] = (
        (("netflix",), "Netflix", 0),
        (("amazon prime video", "prime video"), "Prime Video", 1),
        (("jiohotstar", "hotstar"), "JioHotstar", 2),
        (("manoramamax",), "ManoramaMAX", 3),
        (("sun nxt",), "Sun NXT", 4),
        (("sonyliv", "sony liv"), "SonyLIV", 5),
        (("zee5",), "ZEE5", 6),
        (("aha",), "Aha", 7),
        (("saina play",), "Saina Play", 8),
        (("disney plus", "disney+", "disneynow"), "Disney+", 9),
        (("hbo max", "max"), "Max", 10),
        (("paramount plus", "paramount+"), "Paramount+", 11),
        (("peacock",), "Peacock", 12),
        (("hulu",), "Hulu", 13),
        (("lionsgate play",), "Lionsgate Play", 14),
        (("hoichoi",), "Hoichoi", 15),
        (("crunchyroll",), "Crunchyroll", 16),
        (("shudder",), "Shudder", 17),
        (("starz",), "Starz", 18),
        (("apple tv",), "Apple TV+", 19),
        (("mubi",), "MUBI", 20),
        (("u-next",), "U-NEXT", 21),
        (("wavve",), "wavve", 22),
        (("watcha",), "Watcha", 23),
        (("viki",), "Viki", 24),
        (("tving",), "TVING", 25),
    )
    if sn in ("pva", "nfa") or "apple tv channel" in low or "roku premium channel" in low:
        return "", 99
    for keys, label, rank in mapping:
        if any(k in low for k in keys):
            # Slight penalty for Amazon Channel reseller vs direct app
            pen = 1 if ("amazon channel" in low and label not in ("ManoramaMAX", "Sun NXT", "Lionsgate Play")) else 0
            return label, rank + pen
    if any(t in low for t in skip_tokens) or "amazon channel" in low or "plus channel" in low:
        return "", 99
    return raw[:18], 50


def _pick_best_jw_offer(offers: list[dict]) -> tuple[str, list[str]]:
    """Pick the single cleanest verified FLATRATE platform and collect all unique audioLanguages."""
    best_label = ""
    best_rank = 999
    audio_langs: list[str] = []
    seen_l: set[str] = set()
    for off in (offers or []):
        if str(off.get("monetizationType") or "").upper() != "FLATRATE":
            continue
        for al in (off.get("audioLanguages") or []):
            s = str(al or "").strip()
            if s and s not in seen_l:
                seen_l.add(s)
                audio_langs.append(s)
        pkg = off.get("package") or {}
        lbl, rnk = _clean_jw_platform_label(str(pkg.get("clearName") or ""), str(pkg.get("shortName") or ""))
        if lbl and rnk < best_rank:
            best_rank = rnk
            best_label = lbl
    return best_label, audio_langs


_OTT_DIRECT_RE = re.compile(
    r"\b(direct[-\s]+(?:to[-\s]+)?ott|direct[-\s]+digital|skipping\s+theat(?:er|re)s?|"
    r"netflix\s+original|prime\s+video\s+original|jiohotstar\s+original|disney\+?\s+original|"
    r"apple\s+tv\+?\s+original|streaming\s+original)\b",
    re.IGNORECASE,
)
_OTT_THEATRICAL_RE = re.compile(
    r"\b(post[-\s]?theatrical|after\s+(?:its\s+)?theatrical\s+run|after\s+hitting\s+(?:theat(?:er|re)s?|cinemas)|"
    r"theatrical\s+run|from\s+theat(?:er|re)s?\s+to\s+ott)\b",
    re.IGNORECASE,
)


def _is_valid_ott_iso_date(iso_date: str) -> bool:
    s = str(iso_date or "").strip()[:10]
    if not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", s):
        return False
    try:
        dt = datetime.date.fromisoformat(s)
        return dt >= _MIN_NEWS_DATE
    except ValueError:
        return False


def _classify_ott_release_type(orig_date: str, ott_date: str, headline: str = "") -> str:
    """Return 'Theatrical→OTT', 'Direct OTT', or '' (never guesses when unconfirmed)."""
    hl = headline or ""
    if _OTT_DIRECT_RE.search(hl):
        return "Direct OTT"
    if _OTT_THEATRICAL_RE.search(hl):
        return "Theatrical→OTT"
    if re.fullmatch(r"20\d{2}-\d{2}-\d{2}", str(orig_date or "")[:10]) and re.fullmatch(r"20\d{2}-\d{2}-\d{2}", str(ott_date or "")[:10]):
        try:
            o_dt = datetime.date.fromisoformat(orig_date[:10])
            s_dt = datetime.date.fromisoformat(ott_date[:10])
            gap = (s_dt - o_dt).days
            if gap >= 14:
                return "Theatrical→OTT"
            if -7 <= gap <= 3:
                return "Direct OTT"
        except ValueError:
            pass
    return ""


def _ott_type_badge_from_source(source_name: str) -> str:
    sn = str(source_name or "")
    badges = []
    if "[Series]" in sn or "SHOW_SEASON" in sn:
        badges.append("[Series]")
    if "Theatrical→OTT" in sn:
        badges.append("[T→OTT]")
    elif "Direct OTT" in sn:
        badges.append("[Direct]")
    return (" " + " ".join(badges)) if badges else ""


def _build_monthly_ott_pages(month_label: str, releases: list[dict], updated_date: str, is_final: bool = False) -> list[str]:
    """Build 1 or more clean Telegram HTML messages (Part 1 pinned, Part 2+ continuation ONLY when needed)
    so 100% of verified 2027+ releases are shown with ZERO silent omissions.
    Exact order: 1. Malayalam, 2. Tamil, 3. Telugu, 4. Kannada, 5. Hindi, 6. English, 7. Korean, 8. Series, 9. International."""
    verified = [r for r in releases if _is_valid_ott_iso_date(str(r.get("ott_release_date") or ""))]
    total_all = len(verified)
    buckets: dict[str, list[dict]] = {k: [] for k, _ in _OTT_LANG_SECTIONS}
    for r in verified:
        raw_l = str(r.get("og_language") or "")
        sn = str(r.get("source_name") or "")
        lk = _normalize_ott_lang_key(raw_l)
        # Put un-languaged series cleanly under 8. Series (Web/TV); Indian/Korean/English series stay in their language!
        if lk == "other" and ("[Series]" in sn or "SHOW_SEASON" in sn):
            lk = "series"
        buckets[lk].append(r)

    for lk in buckets:
        buckets[lk].sort(
            key=lambda r: (
                str(r.get("ott_release_date") or ""),
                _ott_platform_rank(str(r.get("platform") or "")),
                str(r.get("title") or "").lower(),
            )
        )

    heading_title = f"✅ Final OTT Releases – {month_label}" if is_final else f"📺 New OTT Releases – {month_label}"
    # Build ordered section blocks (pure monospace lines for crisp <pre> rendering in Telegram)
    section_blocks: list[list[str]] = []
    for key, heading in _OTT_LANG_SECTIONS:
        items = buckets[key]
        blk = [f"{heading} ({len(items)})"]
        if not items:
            blk.append("• Waiting for verified releases…")
        else:
            for r in items:
                dt_s = _format_ott_short_date(str(r.get("ott_release_date") or ""))
                ttl = _format_ott_title_with_year(str(r.get("title") or "").strip(), max_len=28)
                plat = str(r.get("platform") or "").strip()
                badge = _ott_type_badge_from_source(str(r.get("source_name") or ""))
                blk.append(f"• {dt_s} | {ttl} - {plat}{badge}")
        blk.append("")
        section_blocks.append(blk)

    header_lines = [
        heading_title,
        "[T→OTT] Theatrical→OTT · [Direct] Direct OTT · [Series] Web/TV",
        DIVIDER,
    ]
    footer_base = f"Total: {total_all} verified worldwide · Updated: {updated_date} · {BRAND_NAME}"

    def _wrap_pre(lines: list[str]) -> str:
        # Telegram HTML <pre> renders the entire pinned list cleanly in monospace
        return "<pre>" + escape("\n".join(lines)) + "</pre>"

    pages: list[str] = []
    cur_lines: list[str] = list(header_lines)
    max_chunk = 3850
    for blk in section_blocks:
        if len(_wrap_pre(cur_lines + blk + [footer_base])) <= max_chunk:
            cur_lines.extend(blk)
            continue
        # Line-by-line split when a single section is very long
        for idx, ln in enumerate(blk):
            if len(_wrap_pre(cur_lines + [ln])) > max_chunk and len(cur_lines) > 3:
                pages.append(_wrap_pre(cur_lines))
                cur_lines = [f"{heading_title} (Cont.)", DIVIDER]
                if idx > 0 and ln.startswith("•"):
                    cur_lines.append(blk[0])
            cur_lines.append(ln)
    if cur_lines:
        cur_lines.append(footer_base)
        pages.append(_wrap_pre(cur_lines))
    return pages[:3]  # Safety cap: at most 3 linked messages


def _build_monthly_ott_table_text(month_label: str, releases: list[dict], updated_date: str, is_final: bool = False) -> str:
    """Return Part 1 (pinned message) from _build_monthly_ott_pages."""
    return _build_monthly_ott_pages(month_label, releases, updated_date, is_final=is_final)[0]


_JUSTWATCH_GRAPHQL_URL = "https://apis.justwatch.com/graphql"
# Scan worldwide regions without hardcoded package filter so ALL OTTs (incl. Amazon Channels & regional apps) are caught!
# IN first so Indian catalog labels & languages always take priority on deduplication.
_JUSTWATCH_REGIONS: tuple[str, ...] = ("IN", "US", "GB", "KR", "JP", "AE", "SG")

_JUSTWATCH_NEW_TITLES_QUERY = """
query GetNewMovies($country: Country!, $date: Date!, $first: Int!, $language: Language!, $filter: TitleFilter) {
  newTitles(country: $country, date: $date, first: $first, filter: $filter) {
    edges {
      node {
        id
        objectType
        ... on Season {
          show {
            content(country: $country, language: $language) {
              title
              originalReleaseYear
              productionCountries
              fullPath
            }
          }
        }
        content(country: $country, language: $language) {
          title
          originalReleaseYear
          fullPath
          ... on MovieOrShowContent {
            originalReleaseDate
            productionCountries
            externalIds {
              imdbId
              tmdbId
            }
          }
          ... on SeasonContent {
            seasonNumber
          }
        }
        offers(country: $country, platform: WEB) {
          monetizationType
          audioLanguages
          package {
            clearName
            shortName
          }
        }
      }
    }
  }
}
"""


async def _scan_justwatch_monthly_ott_releases(
    sess: aiohttp.ClientSession,
    ym: str,
    today: datetime.date,
    full_month: bool = False,
) -> int:
    """100% keyless worldwide OTT release scanner powered by JustWatch's public GraphQL endpoint.
    Queries ALL FLATRATE MOVIE + SHOW_SEASON drops day-by-day across IN, US, GB, KR, JP, AE, SG (>= 2027-01-01),
    including Amazon Channels, regional Indian OTTs, K-Dramas, and international series."""
    if today < _MIN_NEWS_DATE:
        return 0
    month_start = datetime.date(today.year, today.month, 1)
    if month_start < _MIN_NEWS_DATE:
        month_start = _MIN_NEWS_DATE
    start_day = month_start if full_month else max(month_start, today - datetime.timedelta(days=3))
    dates: list[str] = []
    cur = start_day
    while cur <= today:
        dates.append(cur.isoformat())
        cur += datetime.timedelta(days=1)
    if not dates:
        return 0

    min_release_year = max(2025, today.year - 2)
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    }
    added = 0
    seen_ek: set[str] = set()
    rate_limited = False
    for reg in _JUSTWATCH_REGIONS:
        if rate_limited:
            break
        first_n = 50 if reg == "IN" else 25
        for d_iso in dates:
            if rate_limited:
                break
            for obj_type in ("MOVIE", "SHOW_SEASON"):
                if rate_limited:
                    break
                payload = {
                    "query": _JUSTWATCH_NEW_TITLES_QUERY,
                    "variables": {
                        "country": reg,
                        "date": d_iso,
                        "first": first_n,
                        "language": "en",
                        "filter": {
                            "objectTypes": [obj_type],
                            "monetizationTypes": ["FLATRATE"],
                            "releaseYear": {"min": min_release_year},
                        },
                    },
                }
                try:
                    async with sess.post(
                        _JUSTWATCH_GRAPHQL_URL,
                        json=payload,
                        headers=headers,
                        timeout=aiohttp.ClientTimeout(total=12),
                    ) as resp:
                        if resp.status == 429:
                            logger.debug("JustWatch rate limited (429), stopping scan gracefully.")
                            rate_limited = True
                            break
                        if resp.status != 200:
                            continue
                        data = await resp.json()
                    if data.get("errors"):
                        continue
                    edges = ((data.get("data") or {}).get("newTitles") or {}).get("edges") or []
                    for edge in edges:
                        node = (edge or {}).get("node") or {}
                        n_type = str(node.get("objectType") or obj_type).upper()
                        ct = node.get("content") or {}
                        if n_type == "SHOW_SEASON":
                            show_ct = ((node.get("show") or {}).get("content") or {})
                            s_title = str(show_ct.get("title") or "").strip()
                            sn_num = ct.get("seasonNumber")
                            if not s_title:
                                continue
                            ttl = f"{s_title} S{sn_num}" if sn_num else s_title
                            ry = str(ct.get("originalReleaseYear") or show_ct.get("originalReleaseYear") or "").strip()
                            fp = str(show_ct.get("fullPath") or ct.get("fullPath") or "").strip()
                            prod_c = list(show_ct.get("productionCountries") or [])
                            orig_dt = ""
                        else:
                            ttl = str(ct.get("title") or "").strip()
                            ry = str(ct.get("originalReleaseYear") or "").strip()
                            fp = str(ct.get("fullPath") or "").strip()
                            prod_c = list(ct.get("productionCountries") or [])
                            orig_dt = str(ct.get("originalReleaseDate") or "").strip()[:10]
                        if not ttl or _is_non_cinema_item(ttl):
                            continue
                        if ry and not re.fullmatch(r"(?:19|20)\d{2}", ry):
                            ry = ""
                        if ry and int(ry) < min_release_year:
                            continue
                        plat_label, audio_langs = _pick_best_jw_offer(node.get("offers") or [])
                        if not plat_label:
                            continue
                        ek = _canonical_entity_key(ttl)
                        if not ek or not _is_safe_entity_for_registry_or_rss(ek) or ek in seen_ek:
                            continue
                        seen_ek.add(ek)
                        og_lang = _extract_jw_language_code(prod_c, audio_langs)
                        if not og_lang and n_type == "MOVIE" and TMDB_API_KEY:
                            tmdb_id = str(((ct.get("externalIds") or {}).get("tmdbId")) or "").strip()
                            if tmdb_id.isdigit():
                                try:
                                    async with sess.get(
                                        f"https://api.themoviedb.org/3/movie/{tmdb_id}?api_key={TMDB_API_KEY}",
                                        timeout=aiohttp.ClientTimeout(total=6),
                                    ) as tr:
                                        if tr.status == 200:
                                            tdata = await tr.json()
                                            tl = str(tdata.get("original_language") or "").strip().lower()
                                            if tl in ("ml", "ta", "te", "kn", "hi", "en", "ko"):
                                                og_lang = tl
                                except Exception:
                                    pass
                        if n_type == "SHOW_SEASON":
                            src_tag = f"JustWatch ({reg}) · [Series]"
                        else:
                            rel_type = _classify_ott_release_type(orig_dt, d_iso)
                            src_tag = f"JustWatch ({reg}) · {rel_type}" if rel_type else f"JustWatch ({reg})"
                        display_ttl = _format_ott_title_with_year(ttl, ry, max_len=28)
                        ev_url = f"https://www.justwatch.com{fp}" if fp.startswith("/") else ""
                        await record_verified_ott_release(
                            ek, ym, display_ttl, plat_label,
                            ott_release_date=d_iso,
                            og_language=og_lang,
                            source_name=src_tag,
                            evidence_url=ev_url,
                            verified_status="RELEASED",
                        )
                        added += 1
                except Exception as exc:
                    logger.debug("JustWatch scan skip (%s/%s/%s): %s", reg, d_iso, obj_type, exc)
    logger.info("JustWatch keyless OTT scan (%s, %s days, MOVIE+SERIES): recorded=%s", ym, len(dates), added)
    return added



_WORLDWIDE_OTT_SCAN_URLS: tuple[str, ...] = (
    # 1. India (Malayalam, Tamil, Telugu, Hindi, Kannada, Pan-India)
    "https://news.google.com/rss/search?q=(%22now+streaming%22+OR+%22streaming+now%22+OR+%22OTT+released%22+OR+%22available+to+stream%22+OR+%22now+available+on%22+OR+%22out+now+on%22)+(Netflix+OR+%22Prime+Video%22+OR+JioHotstar+OR+Hotstar+OR+SonyLIV+OR+ZEE5+OR+Aha+OR+%22Sun+NXT%22+OR+ManoramaMAX+OR+%22Saina+Play%22)+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-IN&gl=IN&ceid=IN:en",
    # 2. India released-on-platform phrasing
    "https://news.google.com/rss/search?q=(%22released+on+Netflix%22+OR+%22released+on+Prime+Video%22+OR+%22streaming+on+Netflix%22+OR+%22streaming+on+JioHotstar%22+OR+%22streaming+on+ZEE5%22+OR+%22streaming+on+SonyLIV%22+OR+%22hits+OTT%22)+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-IN&gl=IN&ceid=IN:en",
    # 3. Global / Hollywood / US / UK
    "https://news.google.com/rss/search?q=(%22now+streaming%22+OR+%22streaming+now%22+OR+%22available+to+stream%22+OR+%22now+available+on%22+OR+%22released+on+Netflix%22+OR+%22now+on+Apple+TV%22)+(Netflix+OR+%22Prime+Video%22+OR+%22Apple+TV%2B%22+OR+%22Disney%2B%22+OR+Max+OR+Hulu+OR+%22Paramount%2B%22+OR+Peacock)+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-US&gl=US&ceid=US:en",
    # 4. Korean / Japanese / European / International
    "https://news.google.com/rss/search?q=(%22now+streaming%22+OR+%22streaming+now%22+OR+%22available+to+stream%22)+(Netflix+OR+%22Prime+Video%22+OR+%22Disney%2B%22+OR+%22Apple+TV%2B%22+OR+Crunchyroll+OR+Viki+OR+MUBI)+(Korean+OR+Japanese+OR+Spanish+OR+French+OR+European+OR+international)+-game+-gaming+-GTA+-PS5+-Xbox&hl=en-US&gl=US&ceid=US:en",
    # 5. Dedicated India OTT Outlets (OTTplay, Binged)
    "https://news.google.com/rss/search?q=(site:ottplay.com+OR+site:binged.com)+(%22now+streaming%22+OR+%22streaming+on%22+OR+%22OTT+released%22+OR+%22out+now%22+OR+%22available+to+stream%22)+-game+-gaming+-GTA&hl=en-IN&gl=IN&ceid=IN:en",
    # 6. Dedicated Global OTT Outlets (What's on Netflix, Tudum, Variety, Deadline)
    "https://news.google.com/rss/search?q=(site:whats-on-netflix.com+OR+site:netflix.com/tudum+OR+site:variety.com+OR+site:deadline.com)+(%22now+streaming%22+OR+%22streaming+now%22+OR+%22available+to+stream%22+OR+%22released+on+Netflix%22+OR+%22now+available+on%22)+-game+-gaming+-GTA&hl=en-US&gl=US&ceid=US:en",
    # 7. Fast Day-1 Indian regional OTT drops (Malayalam, Tamil, Telugu, Kannada, Hindi — catches JioHotstar/Aha/ManoramaMAX ahead of JustWatch lag!)
    "https://news.google.com/rss/search?q=when:7d+(%22to+premiere+on%22+OR+%22to+stream+on%22+OR+%22streaming+from%22+OR+%22now+streaming+on%22)+(JioHotstar+OR+Hotstar+OR+Netflix+OR+%22Prime+Video%22+OR+SonyLIV+OR+ZEE5+OR+Aha+OR+%22Sun+NXT%22+OR+ManoramaMAX+OR+%22Saina+Play%22)+-game+-gaming+-GTA+-week+-weekend&hl=en-IN&gl=IN&ceid=IN:en",
    # 8. Fast Day-1 Indian language-explicit OTT headlines (enriches exact ml/ta/te/kn/hi language labels!)
    "https://news.google.com/rss/search?q=when:7d+(Malayalam+OR+Tamil+OR+Telugu+OR+Kannada+OR+Hindi)+(%22OTT+release%22+OR+%22now+streaming%22+OR+%22streaming+on%22+OR+%22to+stream+on%22)+-game+-gaming+-GTA+-week+-weekend&hl=en-IN&gl=IN&ceid=IN:en",
    # 9. Deep Korean movies & K-dramas OTT releases
    "https://news.google.com/rss/search?q=when:7d+(Korean+OR+%22K-drama%22+OR+Kdrama)+(%22now+streaming%22+OR+%22streaming+on%22+OR+%22to+stream+on%22+OR+%22to+premiere+on%22)+(Netflix+OR+%22Prime+Video%22+OR+%22Disney%2B%22+OR+Viki+OR+TVING+OR+JioHotstar)+-game+-gaming+-GTA&hl=en-US&gl=US&ceid=US:en",
    # 10. Deep Web Series / TV Seasons (India + Global)
    "https://news.google.com/rss/search?q=when:7d+(%22web+series%22+OR+%22season+1%22+OR+%22season+2%22+OR+%22season+3%22)+(%22now+streaming%22+OR+%22streaming+on%22+OR+%22to+stream+on%22+OR+%22to+premiere+on%22)+(Netflix+OR+%22Prime+Video%22+OR+JioHotstar+OR+ZEE5+OR+SonyLIV+OR+%22Apple+TV%2B%22+OR+%22Disney%2B%22)+-game+-gaming+-GTA+-week+-weekend&hl=en-IN&gl=IN&ceid=IN:en",
)

_OTT_PREMIERE_DATE_RE = re.compile(
    r"\b(?:from|on|starting|begins?(?:\s+streaming)?\s+(?:on|from))\s+"
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(20\d{2}))?\b",
    re.IGNORECASE,
)
_OTT_PREMIERE_VERB_RE = re.compile(
    r"\b(?:to\s+(?:premiere|stream|release)|streaming|now\s+streaming|begins?\s+streaming|releases?|arrives?)\s+(?:on|from)\s+",
    re.IGNORECASE,
)


def _extract_explicit_ott_release_date(headline: str, today: datetime.date) -> str:
    """Extract an explicit OTT release date (YYYY-MM-DD) from a premiere headline ONLY when
    _MIN_NEWS_DATE <= release_date <= today and in the same target month (never future or pre-2027!)."""
    ym = today.strftime("%Y-%m")
    for m in _OTT_PREMIERE_DATE_RE.finditer(headline or ""):
        mo = _OTT_MONTH_MAP.get(m.group(1).lower(), 0)
        dy = int(m.group(2))
        yr = int(m.group(3)) if m.group(3) else today.year
        if not mo:
            continue
        try:
            dt = datetime.date(yr, mo, dy)
        except ValueError:
            continue
        if _MIN_NEWS_DATE <= dt <= today and dt.strftime("%Y-%m") == ym:
            return dt.isoformat()
    return ""


def _extract_ott_title_from_premiere(headline: str) -> str:
    """Extract clean movie title from quoted or leading premiere headlines like
    "Jayasurya-starrer Malayalam thriller 'Mayan: Chapter 1' to stream on JioHotstar from January 1"."""
    hl = re.sub(r"\s+", " ", (headline or "").strip())
    # 1. Prefer explicitly quoted movie title (skip possessive apostrophes like "Tanwar's 'Baawri'")
    m_q = re.search(r"(?<![A-Za-z])['‘’“”\x22]([A-Za-z0-9][A-Za-z0-9 :&.,!?\-]{1,55})['‘’“”\x22]", hl)
    if m_q:
        cand = m_q.group(1).strip(" -–—:,.!?")
        if len(cand) >= 2 and not re.search(r"\b(ott|january|february|netflix|hotstar|prime|video)\b", cand, re.I):
            return cand
    # 2. Direct '<TITLE> Now Streaming on <Platform>' / '<TITLE> Streaming Now' phrasing (e.g. BALA 369)
    m_ns = re.match(r"^([A-Za-z0-9][A-Za-z0-9 :&.,!?'-]{1,50}?)(?:\s*\([^)]{1,30}\))?\s+(?:is\s+)?(?:now\s+streaming|streaming\s+now|out\s+now|releases?\s+on|to\s+(?:stream|premiere)\s+on)\b", hl, re.I)
    if m_ns:
        cand = m_ns.group(1).strip(" -–—:,.!?")
        if len(cand) >= 2 and not re.search(r"\b(ott|movies?|shows?|releases?|week|weekend|friday|latest|new)\b", cand, re.I):
            return cand
    # 3. Fallback to existing _extract_movie_query
    return _extract_movie_query(hl)

_TMDB_OTT_REGIONS: tuple[str, ...] = ("IN", "US", "GB", "KR", "JP")


async def _scan_tmdb_monthly_ott_releases(
    sess: aiohttp.ClientSession,
    ym: str,
    today: datetime.date,
) -> int:
    """When TMDB_API_KEY is configured, query verified worldwide streaming releases inside the
    current month (with_watch_monetization_types=flatrate across IN, US, GB, KR, JP) and verify
    the exact streaming provider via /movie/{id}/watch/providers."""
    if not TMDB_API_KEY or today < _MIN_NEWS_DATE:
        return 0
    month_start = f"{ym}-01"
    today_iso = today.isoformat()
    added = 0
    seen_ids: set[int] = set()
    for reg in _TMDB_OTT_REGIONS:
        disc_url = (
            f"https://api.themoviedb.org/3/discover/movie?api_key={TMDB_API_KEY}"
            f"&watch_region={reg}&with_watch_monetization_types=flatrate"
            f"&primary_release_date.gte={month_start}&primary_release_date.lte={today_iso}"
            f"&sort_by=popularity.desc&page=1"
        )
        try:
            async with sess.get(disc_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json()
            for mv in (data.get("results") or [])[:12]:
                tid = int(mv.get("id") or 0)
                if not tid or tid in seen_ids:
                    continue
                ttl = str(mv.get("title") or "").strip()
                rel_dt = str(mv.get("release_date") or "").strip()
                if not ttl or not rel_dt.startswith(ym):
                    continue
                if _is_non_cinema_item(ttl):
                    continue
                ek = _canonical_entity_key(ttl)
                if not ek or not _is_safe_entity_for_registry_or_rss(ek):
                    continue
                # Fetch exact verified flatrate provider in this region
                prov_url = f"https://api.themoviedb.org/3/movie/{tid}/watch/providers?api_key={TMDB_API_KEY}"
                plat = ""
                try:
                    async with sess.get(prov_url, timeout=aiohttp.ClientTimeout(total=8)) as p_resp:
                        if p_resp.status == 200:
                            p_data = await p_resp.json()
                            reg_info = (p_data.get("results") or {}).get(reg) or {}
                            flat = reg_info.get("flatrate") or []
                            if flat:
                                raw_names = [str(x.get("provider_name") or "").strip() for x in flat[:3] if x.get("provider_name")]
                                plat = _detect_platforms(" ".join(raw_names)) or (raw_names[0] if raw_names else "")
                except Exception:
                    plat = ""
                if not plat:
                    continue
                seen_ids.add(tid)
                yr_s = rel_dt[:4]
                display_ttl = _format_ott_title_with_year(ttl, yr_s, max_len=28)
                await record_verified_ott_release(
                    ek, ym, display_ttl, plat,
                    ott_release_date=rel_dt,
                    og_language=str(mv.get("original_language") or "").upper(),
                    source_name="TMDB",
                    evidence_url=f"https://www.themoviedb.org/movie/{tid}",
                    verified_status="RELEASED",
                )
                added += 1
        except Exception as exc:
            logger.debug("TMDB OTT scan (%s) skip: %s", reg, exc)
    return added


_WATCHMODE_BASE_URL = "https://api.watchmode.com/v1"
_WATCHMODE_REGIONS = "IN,US,GB"


def _normalize_watchmode_platform(source_name: str) -> str:
    raw = re.sub(r"\s+", " ", (source_name or "").strip())
    if not raw:
        return ""
    detected = _detect_platforms(raw)
    if detected:
        return detected.split(" / ")[0]
    cleaned, _ = _clean_jw_platform_label(raw)
    return cleaned or raw[:30]


async def _scan_watchmode_monthly_ott_releases(
    sess: aiohttp.ClientSession,
    ym: str,
    today: datetime.date,
    force: bool = False,
) -> int:
    """Optional Watchmode API OTT scanner (enabled only when WATCHMODE_API_KEY env var is set).
    - Respects a 1-hour quota guard so free Developer keys stay safely within monthly credits.
    - Tries /v1/releases/ first (paid plans); automatically falls back to free-tier
      /v1/list-titles/ + /v1/title/{id}/details/?append_to_response=sources on HTTP 402/403/404.
    - Strictly keeps only verified streaming (sub/free) releases with date >= 2027-01-01.
    - Never logs or leaks the API key."""
    if not WATCHMODE_API_KEY or today < _MIN_NEWS_DATE:
        return 0
    now_ts = int(time.time())
    last_wm = int((await get_bot_setting("last_watchmode_scan_at", "0")) or "0")
    if not force and (now_ts - last_wm < 3600):
        return 0
    await set_bot_setting("last_watchmode_scan_at", str(now_ts))

    month_start = datetime.date(today.year, today.month, 1)
    if month_start < _MIN_NEWS_DATE:
        month_start = _MIN_NEWS_DATE
    start_iso = month_start.isoformat()
    end_iso = today.isoformat()
    start_compact = month_start.strftime("%Y%m%d")
    end_compact = today.strftime("%Y%m%d")

    existing_rows = await get_verified_ott_releases_for_month(ym)
    existing_eks = {str(r.get("entity_key") or "") for r in existing_rows}
    added = 0
    use_free_fallback = False

    # 1. Try /v1/releases/ (full release calendar on paid Watchmode plans)
    try:
        rel_url = (
            f"{_WATCHMODE_BASE_URL}/releases/"
            f"?apiKey={quote(WATCHMODE_API_KEY)}"
            f"&start_date={start_iso}&end_date={end_iso}"
            f"&regions={_WATCHMODE_REGIONS}&types=movie,tv_series&limit=50"
        )
        async with sess.get(rel_url, timeout=aiohttp.ClientTimeout(total=12)) as resp:
            if resp.status == 200:
                data = await resp.json()
                for item in (data.get("releases") or []):
                    ttl = str((item or {}).get("title") or "").strip()
                    src_dt = str((item or {}).get("source_release_date") or "").strip()[:10]
                    src_nm = str((item or {}).get("source_name") or "").strip()
                    t_type = str((item or {}).get("type") or (item or {}).get("title_type") or "").lower()
                    sn_num = (item or {}).get("season_number") or (item or {}).get("season")
                    if not ttl or _is_non_cinema_item(ttl):
                        continue
                    if not _is_valid_ott_iso_date(src_dt) or src_dt > end_iso or not src_dt.startswith(ym):
                        continue
                    plat = _normalize_watchmode_platform(src_nm)
                    if not plat:
                        continue
                    is_series = t_type in ("tv_series", "tv_miniseries", "tv_special", "tv_movie")
                    if is_series and sn_num:
                        ttl = f"{ttl} S{sn_num}"
                    ek = _canonical_entity_key(ttl)
                    if not ek or not _is_safe_entity_for_registry_or_rss(ek):
                        continue
                    display_ttl = _format_ott_title_with_year(ttl, src_dt[:4], max_len=28)
                    src_tag = "Watchmode · [Series]" if is_series else "Watchmode"
                    await record_verified_ott_release(
                        ek, ym, display_ttl, plat,
                        ott_release_date=src_dt,
                        og_language="",
                        source_name=src_tag,
                        evidence_url=f"https://www.watchmode.com/title/{(item or {}).get('id') or ''}",
                        verified_status="RELEASED",
                    )
                    added += 1
                logger.info("Watchmode /v1/releases scan (%s): recorded=%s", ym, added)
                return added
            if resp.status in (402, 403, 404):
                logger.info("Watchmode /v1/releases unavailable on current plan (HTTP %s); using free-tier /v1/list-titles fallback.", resp.status)
                use_free_fallback = True
            elif resp.status == 401:
                logger.warning("Watchmode API key rejected (HTTP 401). Check WATCHMODE_API_KEY in Render Environment Variables.")
                return 0
            elif resp.status == 429:
                logger.warning("Watchmode rate limit (HTTP 429); will retry on next hourly cycle.")
                return 0
            else:
                logger.debug("Watchmode /v1/releases HTTP %s", resp.status)
                return 0
    except Exception as exc:
        logger.debug("Watchmode /v1/releases error: %s", type(exc).__name__)
        return 0

    if not use_free_fallback:
        return added

    # 2. Free-tier fallback: /v1/list-titles/ (1 credit) + up to 5 uncached title detail/source calls
    try:
        list_url = (
            f"{_WATCHMODE_BASE_URL}/list-titles/"
            f"?apiKey={quote(WATCHMODE_API_KEY)}"
            f"&types=movie,tv_series"
            f"&release_date_start={start_compact}&release_date_end={end_compact}"
            f"&regions={_WATCHMODE_REGIONS}&sort_by=release_date_desc&limit=12"
        )
        async with sess.get(list_url, timeout=aiohttp.ClientTimeout(total=12)) as resp:
            if resp.status != 200:
                if resp.status == 401:
                    logger.warning("Watchmode API key rejected (HTTP 401). Check WATCHMODE_API_KEY.")
                elif resp.status == 429:
                    logger.warning("Watchmode rate limit (HTTP 429) on /v1/list-titles.")
                return 0
            ldata = await resp.json()
        titles = ldata.get("titles") or []
        detail_calls = 0
        for row in titles:
            if detail_calls >= 5:
                break
            wid = (row or {}).get("id")
            ttl = str((row or {}).get("title") or "").strip()
            t_type = str((row or {}).get("type") or "").lower()
            ry = str((row or {}).get("year") or "").strip()
            if not wid or not ttl or _is_non_cinema_item(ttl):
                continue
            ek = _canonical_entity_key(ttl)
            if not ek or not _is_safe_entity_for_registry_or_rss(ek) or ek in existing_eks:
                continue
            detail_calls += 1
            det_url = (
                f"{_WATCHMODE_BASE_URL}/title/{wid}/details/"
                f"?apiKey={quote(WATCHMODE_API_KEY)}"
                f"&append_to_response=sources&regions={_WATCHMODE_REGIONS}"
            )
            async with sess.get(det_url, timeout=aiohttp.ClientTimeout(total=10)) as dresp:
                if dresp.status != 200:
                    continue
                det = await dresp.json()
            rel_dt = str(det.get("release_date") or "").strip()[:10]
            if not _is_valid_ott_iso_date(rel_dt) or rel_dt > end_iso or not rel_dt.startswith(ym):
                continue
            sources = det.get("sources") or []
            # Require actual streaming offer (sub/free); skip rent/buy-only titles
            stream_offers = [s for s in sources if str((s or {}).get("type") or "").lower() in ("sub", "free")]
            if not stream_offers:
                continue
            best_plat = ""
            best_rank = 999
            for so in stream_offers:
                cand_plat = _normalize_watchmode_platform(str((so or {}).get("name") or ""))
                if not cand_plat:
                    continue
                rk = _ott_platform_rank(cand_plat)
                if rk < best_rank:
                    best_rank = rk
                    best_plat = cand_plat
            if not best_plat:
                continue
            orig_lang = str(det.get("original_language") or "").strip().lower()
            if orig_lang not in ("ml", "ta", "te", "kn", "hi", "en", "ko"):
                orig_lang = ""
            is_series = t_type in ("tv_series", "tv_miniseries", "tv_special", "tv_movie")
            yr_s = ry if re.fullmatch(r"(?:19|20)\d{2}", ry) else rel_dt[:4]
            display_ttl = _format_ott_title_with_year(ttl, yr_s, max_len=28)
            src_tag = "Watchmode · [Series]" if is_series else "Watchmode"
            await record_verified_ott_release(
                ek, ym, display_ttl, best_plat,
                ott_release_date=rel_dt,
                og_language=orig_lang,
                source_name=src_tag,
                evidence_url=f"https://www.watchmode.com/title/{wid}",
                verified_status="RELEASED",
            )
            existing_eks.add(ek)
            added += 1
        logger.info("Watchmode free-tier OTT scan (%s): recorded=%s (details=%s)", ym, added, detail_calls)
    except Exception as exc:
        logger.debug("Watchmode free-tier fallback error: %s", type(exc).__name__)
    return added


async def run_monthly_news_cleanup(bot: Bot, force: bool = False) -> tuple[bool, str]:
    """1) One-time automatic cleanup on redeploy when today >= 2027-01-01: remove ALL tracked
    pre-2027 regular news posts from Telegram and unpin any old pre-2027 report.
    2) On the 1st day of every month: delete previous month's regular bot news posts and unpin
    previous month's pinned OTT list. Preserves permanent DB history & admin messages forever."""
    channel = await get_active_updates_channel()
    if not channel:
        return False, "No channel set"
    today = _ist_today()
    ym = today.strftime("%Y-%m")
    target = _normalize_chat_target(channel)

    # One-time redeploy cleanup of ALL pre-2027-01 regular posts
    if today >= _MIN_NEWS_DATE and (await get_bot_setting("cleanup_pre_2027_done", "")).strip() != "1":
        old_rows = await get_old_regular_posts_before_month(target, "2027-01")
        del_old, fail_old = await _delete_tg_rows(bot, target, old_rows)
        await _unpin_old_report(bot, target, "2026-12")
        await record_cleanup_log("pre-2027", target, len(old_rows), del_old, fail_old)
        await set_bot_setting("cleanup_pre_2027_done", "1")
        logger.info("Pre-2027 redeploy cleanup: attempted=%s deleted=%s failed=%s", len(old_rows), del_old, fail_old)
        if today.day != 1 and not force:
            return True, f"Pre-2027 cleanup done: deleted {del_old}/{len(old_rows)} (failed {fail_old})"

    if not force:
        if today.day != 1:
            return False, "Not 1st of month"
        if (await get_bot_setting("last_monthly_cleanup_ym", "")).strip() == ym:
            return False, "Already cleaned up this month"

    # Compute previous calendar month YYYY-MM dynamically
    first_of_this_month = datetime.date(today.year, today.month, 1)
    prev_month_end = first_of_this_month - datetime.timedelta(days=1)
    prev_ym = prev_month_end.strftime("%Y-%m")

    # Finalize previous calendar month's complete OTT collection on the 1st before unpinning (Point 8)
    if prev_ym >= "2027-01" and (await get_bot_setting("last_finalized_ym", "")).strip() != prev_ym:
        try:
            async with aiohttp.ClientSession() as sess:
                await _scan_justwatch_monthly_ott_releases(sess, prev_ym, prev_month_end, full_month=True)
            prev_releases = await get_verified_ott_releases_for_month(prev_ym)
            prev_rep = await get_monthly_report(prev_ym)
            if prev_releases and prev_rep and int(prev_rep.get("message_id") or 0) > 0:
                prev_label = prev_month_end.strftime("%B %Y").upper()
                final_txt = _build_monthly_ott_table_text(prev_label, prev_releases, today.isoformat(), is_final=True)
                try:
                    await bot.edit_message_text(chat_id=target, message_id=int(prev_rep["message_id"]), text=final_txt, disable_web_page_preview=True)
                    logger.info("Finalized previous month OTT list (%s): %s verified", prev_ym, len(prev_releases))
                except Exception as fin_exc:
                    logger.debug("Finalize prev month edit skip (%s): %s", prev_ym, fin_exc)
            await set_bot_setting("last_finalized_ym", prev_ym)
        except Exception as fin_outer:
            logger.debug("Finalize prev month skip (%s): %s", prev_ym, fin_outer)

    rows = await get_regular_posts_for_month(target, prev_ym)
    attempted = len(rows)
    deleted_cnt, failed_cnt = await _delete_tg_rows(bot, target, rows)
    await _unpin_old_report(bot, target, prev_ym)

    await record_cleanup_log(prev_ym, target, attempted, deleted_cnt, failed_cnt)
    await set_bot_setting("last_monthly_cleanup_ym", ym)
    logger.info("Monthly cleanup (%s): attempted=%s deleted=%s failed=%s", prev_ym, attempted, deleted_cnt, failed_cnt)
    return True, f"Cleanup for {prev_ym}: deleted {deleted_cnt}/{attempted} (failed {failed_cnt})"


_OTT_BOOT_SCAN_DONE = False


async def post_monthly_ott_release_report(bot: Bot, force: bool = False) -> tuple[bool, str]:
    """Maintain ONE live pinned 'New OTT Releases' (Date | Movie (Year) | Platform) table for the current
    month from Day 1 through Month End:
    - Always runs ONE immediate scan on startup/redeploy (bypassing stale cooldowns from prior containers).
    - Scans keyless JustWatch GraphQL + optional TMDB + 6 Google News/OTT feeds (>= 2027-01-01).
    - Posts & automatically PINS the table on the 1st (or immediately on redeploy when verified releases exist).
    - Edits the SAME pinned message in place whenever newly-verified worldwide OTT releases arrive.
    - NEVER invents fake movies, platforms, or dates."""
    global _OTT_BOOT_SCAN_DONE
    channel = await get_active_updates_channel()
    if not channel:
        if not _OTT_BOOT_SCAN_DONE or force:
            _OTT_BOOT_SCAN_DONE = True
            logger.info("Monthly OTT list skipped: no updates channel set (use /setchannel).")
        return False, "No channel set"
    today = _ist_today()
    ym = today.strftime("%Y-%m")
    existing = await get_monthly_report(ym)
    if not force:
        if not await is_autopost_enabled():
            if not _OTT_BOOT_SCAN_DONE:
                _OTT_BOOT_SCAN_DONE = True
                logger.info("Monthly OTT list (%s) skipped: Auto-post is OFF (use /autopost on).", ym)
            return False, "Auto-post OFF"
        now_ts = int(time.time())
        last_scan = int((await get_bot_setting("last_monthly_ott_scan_at", "0")) or "0")
        cooldown_sec = 60  # Check every 1 minute and live-edit the pinned OTT post whenever new releases appear
        if _OTT_BOOT_SCAN_DONE and (now_ts - last_scan < cooldown_sec):
            logger.debug("Monthly OTT list (%s): scan throttled (%ss cooldown).", ym, cooldown_sec)
            return False, f"Throttled ({cooldown_sec}s cooldown)"
        if not _OTT_BOOT_SCAN_DONE:
            logger.info("Monthly OTT list (%s): running immediate startup scan for %s...", ym, channel)
        await set_bot_setting("last_monthly_ott_scan_at", str(now_ts))
    _OTT_BOOT_SCAN_DONE = True

    # Worldwide keyless JustWatch + optional TMDB + Google News RSS & Dedicated OTT outlets scan (all strictly >= 2027-01-01!)
    try:
        jw_backfill_ym = (await get_bot_setting("last_jw_backfill_ym", "")).strip()
        need_jw_full = (jw_backfill_ym != f"{ym}:v6") or force or (not existing)
        now_jw = int(time.time())
        last_jw = int((await get_bot_setting("last_jw_scan_at", "0")) or "0")
        # Poll fast RSS feeds + DB every 60s; poll JustWatch GraphQL every 180s (or immediately on boot/force) to avoid HTTP 429
        run_jw_now = need_jw_full or (now_jw - last_jw >= 180)
        async with aiohttp.ClientSession() as sess:
            if run_jw_now:
                await _scan_justwatch_monthly_ott_releases(sess, ym, today, full_month=need_jw_full)
                await set_bot_setting("last_jw_scan_at", str(now_jw))
                if need_jw_full:
                    await set_bot_setting("last_jw_backfill_ym", f"{ym}:v6")
            await _scan_watchmode_monthly_ott_releases(sess, ym, today, force=force)
            await _scan_tmdb_monthly_ott_releases(sess, ym, today)
            # Build lookup of already-recorded releases this month so RSS can enrich missing language tags cleanly
            existing_rows = await get_verified_ott_releases_for_month(ym)
            existing_by_ek: dict[str, dict] = {str(r.get("entity_key") or ""): r for r in existing_rows}
            for scan_url in _WORLDWIDE_OTT_SCAN_URLS:
                try:
                    async with sess.get(scan_url, headers=_HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                        if resp.status != 200:
                            continue
                        root = ET.fromstring(await resp.read())
                        for item in root.findall(".//item")[:40]:
                            raw_t = (item.findtext("title") or "").strip()
                            lnk = (item.findtext("link") or "").strip()
                            pdt = (item.findtext("pubDate") or "").strip()
                            if not raw_t or not lnk:
                                continue
                            src = _extract_source_name(raw_t)
                            if _extract_source_tier(src, lnk) not in ("official", "reliable"):
                                continue
                            hl = _strip_source_suffix(unescape(raw_t))
                            if _is_non_cinema_item(hl):
                                continue
                            m_hl_lang = _OTT_HEADLINE_LANG_RE.search(hl)
                            hl_lang = _OTT_LANG_ALIASES.get(m_hl_lang.group(1).lower(), "") if m_hl_lang else ""
                            # Parse article pubDate AND explicit Day-1 premiere date in headline
                            pd_ok, _, pd_iso = _validate_news_pub_date(pdt)
                            explicit_dt = _extract_explicit_ott_release_date(hl, today)
                            # Allow language enrichment for an already-verified release this month (e.g. Alias Rukmini -> Telugu)
                            if hl_lang:
                                cand_t = _extract_ott_title_from_premiere(hl)
                                if cand_t:
                                    cand_ek = _canonical_entity_key(cand_t)
                                    prev = existing_by_ek.get(cand_ek)
                                    if prev and not str(prev.get("og_language") or "").strip():
                                        await record_verified_ott_release(
                                            cand_ek, ym, str(prev.get("title") or ""), str(prev.get("platform") or ""),
                                            ott_release_date=str(prev.get("ott_release_date") or ""),
                                            og_language=hl_lang,
                                            source_name=str(prev.get("source_name") or src),
                                            evidence_url=str(prev.get("evidence_url") or lnk),
                                            verified_status="RELEASED",
                                        )
                                        prev["og_language"] = hl_lang
                            # Determine verified OTT release date:
                            # (A) Explicit release date inside headline with 2027-01-01 <= dt <= today (catches Day-1 releases even if announced Dec 28-31!)
                            # (B) Otherwise strictly require article pubDate >= 2027-01-01 in this month + released phrasing.
                            is_now_rel = bool(_OTT_RELEASED_RE.search(hl) or _OTT_TABLE_RELEASED_RE.search(hl))
                            is_confirmed_day1 = bool(explicit_dt and _OTT_PREMIERE_VERB_RE.search(hl))
                            if is_confirmed_day1:
                                use_dt = explicit_dt
                            elif is_now_rel and pd_ok and pd_iso.startswith(ym) and _matches_target_ott_month(hl, pd_iso, ym):
                                use_dt = pd_iso
                            else:
                                continue
                            if not is_confirmed_day1 and _OTT_TABLE_NOT_RELEASED_RE.search(hl):
                                continue
                            if re.search(r"\b(week|weekend|top\s+\d+|best\s+\w+\s+ott|pending|upcoming)\b", hl, re.I):
                                continue
                            plat = _detect_platforms(hl)
                            ttl = _extract_ott_title_from_premiere(hl)
                            if not plat or not ttl:
                                continue
                            ek = _canonical_entity_key(ttl)
                            if not ek or not _is_safe_entity_for_registry_or_rss(ek):
                                continue
                            ver_yr = await _resolve_verified_ott_year(ttl, hl)
                            if not _is_valid_ott_iso_date(use_dt):
                                continue
                            display_ttl = _format_ott_title_with_year(ttl, ver_yr, max_len=28)
                            rss_rel_type = _classify_ott_release_type("", use_dt, hl)
                            rss_src_tag = f"{src} · {rss_rel_type}" if rss_rel_type else src
                            await record_verified_ott_release(
                                ek, ym, display_ttl, plat,
                                ott_release_date=use_dt,
                                og_language=hl_lang,
                                source_name=rss_src_tag,
                                evidence_url=lnk,
                                verified_status="RELEASED",
                            )
                            existing_by_ek[ek] = {"entity_key": ek, "title": display_ttl, "platform": plat, "ott_release_date": use_dt, "og_language": hl_lang}
                except Exception as inner_exc:
                    logger.debug("Worldwide OTT feed skip: %s", inner_exc)
    except Exception as exc:
        logger.debug("Monthly OTT live scan skip: %s", exc)

    releases = await get_verified_ott_releases_for_month(ym)
    if not releases:
        logger.info("Monthly OTT list (%s): no verified worldwide OTT releases yet.", ym)
        return False, f"No verified OTT releases for {ym}"

    month_label = today.strftime("%B %Y").upper()
    pages = _build_monthly_ott_pages(month_label, releases, today.isoformat())
    text = pages[0]
    joined_sig = "\n---\n".join(pages)
    sig = f"{ym}:{len(releases)}:{len(pages)}:" + hashlib.sha1(joined_sig.encode("utf-8", "ignore")).hexdigest()[:12]
    last_sig = (await get_bot_setting("last_monthly_ott_sig", "")).strip()
    saved_mid = int((existing or {}).get("message_id") or 0)
    if not force and existing and saved_mid > 0 and sig == last_sig:
        return False, f"Monthly OTT list ({ym}) already up to date ({len(releases)})"

    target = _normalize_chat_target(channel)

    async def _sync_extra_pages(main_mid: int) -> None:
        # Keep Part 2/3 live-edited right under the pinned message ONLY when overflow exists (zero hidden titles!)
        for p_idx in (2, 3):
            key = f"monthly_ott_p{p_idx}_mid_{ym}"
            old_pid = int((await get_bot_setting(key, "0")) or "0")
            if len(pages) >= p_idx:
                p_txt = pages[p_idx - 1]
                if old_pid > 0:
                    try:
                        await bot.edit_message_text(chat_id=target, message_id=old_pid, text=p_txt, disable_web_page_preview=True)
                        continue
                    except TelegramBadRequest as pe:
                        if "not modified" in str(pe).lower():
                            continue
                    except Exception:
                        pass
                try:
                    sent_p = await bot.send_message(chat_id=target, text=p_txt, disable_web_page_preview=True, reply_to_message_id=main_mid or None)
                    new_pid = int(getattr(sent_p, "message_id", 0) or 0)
                    if new_pid > 0:
                        await set_bot_setting(key, str(new_pid))
                        await record_channel_post(target, new_pid, f"monthly_ott_{ym}_p{p_idx}", post_kind="monthly_ott_report", post_month=ym)
                except Exception as pe2:
                    logger.debug("Monthly OTT Part %s send skip: %s", p_idx, pe2)
            elif old_pid > 0:
                try:
                    await bot.delete_message(chat_id=target, message_id=old_pid)
                except Exception:
                    pass
                await set_bot_setting(key, "0")

    # Edit existing pinned message in place when new verified OTT releases arrive during the month
    if existing and saved_mid > 0:
        try:
            await bot.edit_message_text(chat_id=target, message_id=saved_mid, text=text, disable_web_page_preview=True)
            await _sync_extra_pages(saved_mid)
            await save_monthly_report(ym, target, saved_mid, len(releases), pinned=bool(existing.get("pinned")))
            await set_bot_setting("last_monthly_ott_sig", sig)
            logger.info("Monthly OTT list (%s) updated in place: count=%s pages=%s mid=%s", ym, len(releases), len(pages), saved_mid)
            return True, f"Updated pinned New OTT Releases ({month_label}): {len(releases)} verified ({len(pages)} part(s))"
        except TelegramBadRequest as edit_exc:
            if "not modified" in str(edit_exc).lower():
                await _sync_extra_pages(saved_mid)
                await save_monthly_report(ym, target, saved_mid, len(releases), pinned=bool(existing.get("pinned")))
                await set_bot_setting("last_monthly_ott_sig", sig)
                return False, f"Monthly OTT list ({ym}) unchanged"
            logger.info("Existing pinned OTT message gone (%s), posting fresh...", edit_exc)
        except Exception as edit_exc:
            logger.warning("Monthly OTT list edit failed: %s", edit_exc)

    try:
        sent = await bot.send_message(chat_id=target, text=text, disable_web_page_preview=True)
        mid = int(getattr(sent, "message_id", 0) or 0)
        pinned_ok = False
        if mid > 0:
            try:
                await bot.pin_chat_message(chat_id=target, message_id=mid, disable_notification=True)
                pinned_ok = True
            except Exception as pin_exc:
                logger.warning("Pin monthly OTT list failed (%s): %s", target, pin_exc)
            await record_channel_post(target, mid, f"monthly_ott_{ym}", post_kind="monthly_ott_report", post_month=ym)
            await _sync_extra_pages(mid)
            await save_monthly_report(ym, target, mid, len(releases), pinned=pinned_ok)
            await set_bot_setting("last_monthly_ott_sig", sig)
        logger.info("Monthly OTT list (%s) posted: count=%s pages=%s pinned=%s", ym, len(releases), len(pages), pinned_ok)
        return True, f"New OTT Releases ({month_label}) posted ({len(releases)} verified, {len(pages)} part(s), pinned={pinned_ok})"
    except Exception as exc:
        logger.warning("Monthly OTT list send failed: %s", exc)
        return False, f"Failed: {exc}"


_UPCOMING_OTT_2027_SCAN_URLS: tuple[str, ...] = (
    # Confirmed upcoming 2027 OTT announcements across ALL major Indian & global official platforms
    "https://news.google.com/rss/search?q=when:14d+(Netflix+OR+%22Prime+Video%22+OR+JioHotstar+OR+Hotstar+OR+SonyLIV+OR+ZEE5+OR+%22Sun+NXT%22+OR+ManoramaMAX+OR+aha)+(%22to+premiere+on%22+OR+%22to+stream+on%22+OR+%22to+stream+from%22+OR+%22OTT+release+date%22+OR+%22releases+on%22)+(January+OR+February+OR+March+OR+2027)+-game+-gaming+-week+-weekend&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=when:14d+(Malayalam+OR+Tamil+OR+Telugu+OR+Kannada+OR+Hindi)+(%22OTT+release+date%22+OR+%22to+premiere+on%22+OR+%22to+stream+on%22+OR+%22streaming+from%22)+(Netflix+OR+%22Prime+Video%22+OR+JioHotstar+OR+SonyLIV+OR+ZEE5+OR+%22Sun+NXT%22+OR+ManoramaMAX+OR+aha+OR+%22Saina+Play%22)+-game+-gaming+-week+-weekend&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=when:14d+(%22to+premiere+on%22+OR+%22to+stream+on%22+OR+%22releases+on%22+OR+%22streaming+date%22)+(Netflix+OR+%22Prime+Video%22+OR+%22Apple+TV%2B%22+OR+%22Disney%2B%22+OR+Hulu+OR+Max+OR+%22Paramount%2B%22+OR+Peacock)+(January+OR+February+OR+March+OR+2027)+-game+-gaming+-week+-weekend&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=when:14d+(Korean+OR+%22K-drama%22+OR+Kdrama+OR+%22web+series%22)+(%22to+premiere+on%22+OR+%22to+stream+on%22+OR+%22releases+on%22)+(Netflix+OR+%22Prime+Video%22+OR+%22Disney%2B%22+OR+JioHotstar+OR+Viki+OR+TVING+OR+SonyLIV+OR+ZEE5)+-game+-gaming+-week+-weekend&hl=en-IN&gl=IN&ceid=IN:en",
)

_UPCOMING_OTT_DATE_RE = re.compile(
    r"\b(?:on|from|starting|releases?\s+on|premieres?\s+on|streams?\s+(?:on|from))\s+"
    r"(?:"
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(20\d{2}))?"
    r"|"
    r"(\d{1,2})(?:st|nd|rd|th)?\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:,?\s*(20\d{2}))?"
    r")\b",
    re.IGNORECASE,
)

_UPCOMING_OTT_CACHE: dict[str, object] = {"ts": 0, "items": []}


def _extract_upcoming_2027_ott_date(
    headline: str,
    today: datetime.date,
    pub_dt: datetime.date | None = None,
) -> str:
    """Strictly extract a CONFIRMED upcoming OTT release date (YYYY-MM-DD) ONLY when
    dt > today and dt.year >= 2027. Uses article pub_dt to reject undated Dec 2026 drops
    (e.g. 'from December 25' published Dec 22, 2026) instead of shifting them to Dec 2027!"""
    hl = headline or ""
    if re.search(r"\b(rumou?r|expected|likely|reportedly|might|may\s+release|could\s+release|speculat|tentative|tba|soon|soon\s+on|in\s+talks)\b", hl, re.I):
        return ""
    for m in _UPCOMING_OTT_DATE_RE.finditer(hl):
        if m.group(1):
            mo = _OTT_MONTH_MAP.get(m.group(1).lower(), 0)
            dy = int(m.group(2))
            yr_raw = m.group(3)
        else:
            dy = int(m.group(4))
            mo = _OTT_MONTH_MAP.get(m.group(5).lower(), 0)
            yr_raw = m.group(6)
        if not mo:
            continue
        if yr_raw:
            yr = int(yr_raw)
        elif pub_dt is not None:
            # Anchor undated month/day to the article's real publication date:
            # Dec 2026 article saying "Dec 25" => 2026 (reject!); "Jan 8" => 2027 (accept!).
            yr = pub_dt.year
            if pub_dt.month >= 10 and mo <= 6:
                yr = pub_dt.year + 1
        else:
            # No explicit year and no article pubDate => reject (never guess!)
            continue
        if yr < 2027:
            continue
        try:
            dt = datetime.date(yr, mo, dy)
        except ValueError:
            continue
        if dt > today and dt.year >= 2027:
            return dt.isoformat()
    return ""


async def _scan_upcoming_2027_ott_releases(today: datetime.date) -> list[dict]:
    """Research confirmed upcoming 2027 OTT release announcements across Netflix, Prime Video,
    JioHotstar / Disney+ Hotstar, SonyLIV, ZEE5, Sun NXT, ManoramaMAX, aha & other official OTTs.
    Cached for 5 minutes so DM spam never hits RSS rate limits."""
    now_ts = int(time.time())
    cached_ts = int(_UPCOMING_OTT_CACHE.get("ts") or 0)
    cached_items = _UPCOMING_OTT_CACHE.get("items") or []
    if cached_items and (now_ts - cached_ts < 300):
        return [dict(x) for x in cached_items if isinstance(x, dict)]

    found: list[dict] = []
    seen_ek: set[str] = set()
    try:
        async with aiohttp.ClientSession() as sess:
            for url in _UPCOMING_OTT_2027_SCAN_URLS:
                try:
                    async with sess.get(url, headers=_HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                        if resp.status != 200:
                            continue
                        root = ET.fromstring(await resp.read())
                        for item in root.findall(".//item")[:35]:
                            raw_t = (item.findtext("title") or "").strip()
                            lnk = (item.findtext("link") or "").strip()
                            pdt_raw = (item.findtext("pubDate") or "").strip()
                            if not raw_t or not lnk:
                                continue
                            src = _extract_source_name(raw_t)
                            if _extract_source_tier(src, lnk) not in ("official", "reliable"):
                                continue
                            hl = _strip_source_suffix(unescape(raw_t))
                            if _is_non_cinema_item(hl):
                                continue
                            if re.search(r"\b(week|weekend|top\s+\d+|best\s+\w+|watchlist|picks?|roundup|what\s+to\s+watch|new\s+ott\s+releases|check\s+when|where\s+to\s+watch\s+.*\?)\b", hl, re.I):
                                continue
                            if not _OTT_PREMIERE_VERB_RE.search(hl) and not re.search(r"\b(ott\s+release\s+date|releases?\s+on|to\s+premiere|to\s+stream|streams?\s+from|streaming\s+from)\b", hl, re.I):
                                continue
                            pub_dt = _parse_pub_date(pdt_raw)
                            up_dt = _extract_upcoming_2027_ott_date(hl, today, pub_dt=pub_dt)
                            if not up_dt:
                                continue
                            plat = _detect_platforms(hl)
                            if not plat:
                                continue
                            ttl = _extract_ott_title_from_premiere(hl)
                            if not ttl or len(ttl) < 2:
                                continue
                            if re.search(r"\b(when|where|how|why|here\s+is|list\s+of|these|movies|shows|films)\b", ttl.lower()) and len(ttl.split()) > 3:
                                continue
                            ek = _canonical_entity_key(ttl)
                            if not ek or not _is_safe_entity_for_registry_or_rss(ek) or ek in seen_ek:
                                continue
                            seen_ek.add(ek)
                            m_hl_lang = _OTT_HEADLINE_LANG_RE.search(hl)
                            hl_lang = _OTT_LANG_ALIASES.get(m_hl_lang.group(1).lower(), "") if m_hl_lang else ""
                            display_ttl = _format_ott_title_with_year(ttl, "", max_len=28)
                            found.append({
                                "entity_key": ek,
                                "title": display_ttl,
                                "ott_release_date": up_dt,
                                "platform": plat,
                                "og_language": hl_lang,
                                "source_name": src,
                            })
                except Exception as inner_exc:
                    logger.debug("Upcoming 2027 OTT RSS skip: %s", inner_exc)
    except Exception as exc:
        logger.debug("Upcoming 2027 OTT scan error: %s", exc)

    found.sort(key=lambda r: (str(r.get("ott_release_date") or ""), _ott_platform_rank(str(r.get("platform") or "")), str(r.get("title") or "").lower()))
    _UPCOMING_OTT_CACHE["ts"] = now_ts
    _UPCOMING_OTT_CACHE["items"] = found
    return found


async def get_ott_releases_dm_pages(force_refresh: bool = False) -> list[str]:
    """Build pure Telegram <pre> monospace pages for the DM /ottrelases (/ottreleases) command.
    Includes BOTH:
    1) All verified RELEASED OTT titles (2027-01-01 -> today) grouped across the 9 ordered sections
    2) All verified UPCOMING CONFIRMED 2027 OTT titles (> today, exact date + official platform)
    Never includes pre-2027, old, undated, or guessed titles."""
    today = _ist_today()
    ym = today.strftime("%Y-%m")
    released = await get_verified_ott_releases_for_month(ym)
    now_jw = int(time.time())
    last_jw = int((await get_bot_setting("last_jw_scan_at", "0")) or "0")
    if force_refresh or not released or (now_jw - last_jw >= 180):
        try:
            async with aiohttp.ClientSession() as sess:
                await _scan_justwatch_monthly_ott_releases(sess, ym, today, full_month=(not released or force_refresh))
                await set_bot_setting("last_jw_scan_at", str(now_jw))
                await _scan_watchmode_monthly_ott_releases(sess, ym, today, force=force_refresh)
        except Exception as exc:
            logger.debug("DM /ottreleases refresh skip: %s", exc)
        released = await get_verified_ott_releases_for_month(ym)

    verified_rel = [r for r in released if _is_valid_ott_iso_date(str(r.get("ott_release_date") or ""))]
    rel_eks = {str(r.get("entity_key") or "") for r in verified_rel}
    upcoming_raw = await _scan_upcoming_2027_ott_releases(today)
    upcoming = [u for u in upcoming_raw if str(u.get("entity_key") or "") not in rel_eks]

    buckets: dict[str, list[dict]] = {k: [] for k, _ in _OTT_LANG_SECTIONS}
    for r in verified_rel:
        raw_l = str(r.get("og_language") or "")
        sn = str(r.get("source_name") or "")
        lk = _normalize_ott_lang_key(raw_l)
        if lk == "other" and ("[Series]" in sn or "SHOW_SEASON" in sn):
            lk = "series"
        buckets[lk].append(r)
    for lk in buckets:
        buckets[lk].sort(key=lambda r: (str(r.get("ott_release_date") or ""), _ott_platform_rank(str(r.get("platform") or "")), str(r.get("title") or "").lower()))

    lang_short = {"ml": "Malayalam", "ta": "Tamil", "te": "Telugu", "kn": "Kannada", "hi": "Hindi", "en": "English", "ko": "Korean"}
    header_title = "📺 OTT Releases 2027 (Verified)"
    header_lines = [
        header_title,
        f"From 2027-01-01 · Updated: {today.isoformat()}",
        DIVIDER,
    ]
    blocks: list[list[str]] = []

    up_blk = [f"UPCOMING CONFIRMED 2027 ({len(upcoming)})"]
    if not upcoming:
        up_blk.append("• No newly-confirmed future dates yet…")
    else:
        for u in upcoming:
            dt_s = _format_ott_short_date(str(u.get("ott_release_date") or ""))
            ttl = _format_ott_title_with_year(str(u.get("title") or "").strip(), max_len=28)
            plat = str(u.get("platform") or "").strip()
            lang_s = lang_short.get(str(u.get("og_language") or "").lower(), "")
            l_tag = f" [{lang_s}]" if lang_s else ""
            up_blk.append(f"• {dt_s} | {ttl} - {plat}{l_tag}")
    up_blk.append("")
    blocks.append(up_blk)

    blocks.append([f"RELEASED 2027 ({len(verified_rel)})", DIVIDER])
    for key, heading in _OTT_LANG_SECTIONS:
        items = buckets[key]
        blk = [f"{heading} ({len(items)})"]
        if not items:
            blk.append("• Waiting for verified releases…")
        else:
            for r in items:
                dt_s = _format_ott_short_date(str(r.get("ott_release_date") or ""))
                ttl = _format_ott_title_with_year(str(r.get("title") or "").strip(), max_len=28)
                plat = str(r.get("platform") or "").strip()
                badge = _ott_type_badge_from_source(str(r.get("source_name") or ""))
                blk.append(f"• {dt_s} | {ttl} - {plat}{badge}")
        blk.append("")
        blocks.append(blk)

    footer_lines = [
        f"Total: {len(verified_rel)} released + {len(upcoming)} upcoming · {BRAND_NAME}",
        "Platforms: Netflix · Prime Video · JioHotstar · SonyLIV · ZEE5 · Sun NXT · ManoramaMAX · aha & more",
    ]

    def _wrap_pre(lines: list[str]) -> str:
        return "<pre>" + escape("\n".join(lines)) + "</pre>"

    pages: list[str] = []
    cur_lines: list[str] = list(header_lines)
    max_chunk = 3850
    for blk in blocks:
        if len(_wrap_pre(cur_lines + blk + footer_lines)) <= max_chunk:
            cur_lines.extend(blk)
            continue
        for idx, ln in enumerate(blk):
            if len(_wrap_pre(cur_lines + [ln])) > max_chunk and len(cur_lines) > 3:
                pages.append(_wrap_pre(cur_lines))
                cur_lines = [f"{header_title} (Cont.)", DIVIDER]
                if idx > 0 and ln.startswith("•"):
                    cur_lines.append(blk[0])
            cur_lines.append(ln)
    if cur_lines:
        cur_lines.extend(footer_lines)
        pages.append(_wrap_pre(cur_lines))
    return pages[:4]


async def post_monthly_roundup_to_channel(bot: Bot, force: bool = False) -> tuple[bool, str]:
    channel = await get_active_updates_channel()
    if not channel:
        return False, "No channel set. Use /setchannel @yourchannel"

    today = _ist_today()
    ym = today.strftime("%Y-%m")
    if not force:
        if not await is_autopost_enabled():
            return False, "Auto-post OFF"
        last_ym = (await get_bot_setting("last_monthly_roundup", "")).strip()
        if last_ym == ym:
            return False, "Already posted this month"

    month_start_ts = int(datetime.datetime(today.year, today.month, 1).timestamp())
    recent = await get_recent_posted_updates(limit=40, since_ts=month_start_ts)
    if not recent:
        live = await fetch_live_release_updates(limit=12)
        recent = live
    if not recent:
        return False, "No release data available for roundup"

    ott_list = [r for r in recent if r.get("category") == "ott"]
    proj_list = [r for r in recent if r.get("category") in ("director", "actors", "production")]
    event_list = [r for r in recent if r.get("category") in ("events", "celebrations", "awards", "festivals")]
    music_list = [r for r in recent if r.get("category") == "song"]
    pend_list = [r for r in recent if r.get("category") == "pending"]
    post_list = [r for r in recent if r.get("category") == "postponed"]
    up_list = [r for r in recent if r.get("category") in ("upcoming", "released", "teaser", "trailer", "breaking")]
    month_label = today.strftime("%B %Y").upper()

    lines: list[str] = [
        f"<b>📅 {fmt(f'{month_label} · WORLDWIDE CINEMA ROUNDUP')}</b>",
        DIVIDER,
        f"<blockquote><b>◈</b>  {fmt('Total Tracked')}: <code>{len(recent)}</code>\n"
        f"<b>◈</b>  📺 OTT: <code>{len(ott_list)}</code>  ·  🎬 Movies: <code>{len(up_list)}</code>  ·  🎵 Music: <code>{len(music_list)}</code>\n"
        f"<b>◈</b>  🎥 Projects: <code>{len(proj_list)}</code>  ·  🎤 Events/Awards: <code>{len(event_list)}</code>\n"
        f"<b>◈</b>  🔄 Postponed: <code>{len(post_list)}</code>  ·  ⏳ Pending: <code>{len(pend_list)}</code></blockquote>",
    ]
    if ott_list:
        lines.append(f"\n<b>📺 {fmt('TOP OTT RELEASES')}</b>")
        for r in ott_list[:6]:
            t = escape(str(r.get("title") or "")[:40])
            p = escape(str(r.get("platform") or "OTT"))
            d = escape(str(r.get("release_date") or "TBA"))
            lines.append(f"• <b>{t}</b> — <i>{p}</i> ({d})")
    if up_list:
        lines.append(f"\n<b>🎬 {fmt('UPCOMING / NEW RELEASES')}</b>")
        for r in up_list[:5]:
            t = escape(str(r.get("title") or "")[:40])
            d = escape(str(r.get("release_date") or "TBA"))
            lines.append(f"• <b>{t}</b> — <code>{d}</code>")
    if proj_list:
        lines.append(f"\n<b>🎥 {fmt('DIRECTORS, ACTORS & SHOOTING')}</b>")
        for r in proj_list[:4]:
            t = escape(str(r.get("title") or "")[:42])
            lines.append(f"• <b>{t}</b>")
    if event_list:
        lines.append(f"\n<b>🎤 {fmt('EVENTS, CELEBRATIONS & AWARDS')}</b>")
        for r in event_list[:4]:
            t = escape(str(r.get("title") or "")[:42])
            lines.append(f"• <b>{t}</b>")

    lines.append(f"\n<i>— {escape(BRAND_NAME)} · @{escape(BOT_USERNAME or 'multivoxbot')}</i>")
    text = "\n".join(lines)[:4000]
    bot_uname = (BOT_USERNAME or "multivoxbot").lstrip("@")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"🤖  {fmt('Search Any Movie in Bot')}", url=f"https://t.me/{bot_uname}?start=start")]
        ]
    )
    target = _normalize_chat_target(channel)
    try:
        await bot.send_message(chat_id=target, text=text, reply_markup=kb, disable_web_page_preview=True)
        await set_bot_setting("last_monthly_roundup", ym)
        return True, f"Monthly roundup posted to {channel}"
    except Exception as exc:
        logger.warning("Monthly roundup failed: %s", exc)
        return False, f"Failed: {exc}"


async def post_weekly_ott_digest_to_channel(bot: Bot, force: bool = False) -> tuple[bool, str]:
    """Automatically posts a Friday OTT Release Digest every week."""
    channel = await get_active_updates_channel()
    if not channel:
        return False, "No channel set"
    today = _ist_today()
    iso_year, iso_week, _ = today.isocalendar()
    week_key = f"{iso_year}-W{iso_week:02d}"
    if not force:
        if not await is_autopost_enabled():
            return False, "Auto-post OFF"
        # Run automatically on Fridays (weekday == 4) once per ISO week
        if today.weekday() != 4:
            return False, "Not Friday"
        if (await get_bot_setting("last_weekly_digest", "")).strip() == week_key:
            return False, "Already posted this week"

    since_ts = int((_ist_now() - datetime.timedelta(days=7)).timestamp())
    recent = await get_recent_posted_updates(limit=25, since_ts=since_ts)
    ott_items = [r for r in recent if r.get("category") == "ott"]
    if not ott_items:
        live = await fetch_live_release_updates(limit=20)
        ott_items = [r for r in live if r.get("category") == "ott"]
    if not ott_items:
        return False, "No OTT items for weekly digest"

    lines = [
        f"<b>🍿 {fmt('FRIDAY OTT DIGEST')} · {fmt(today.strftime('%d %b %Y').upper())}</b>",
        DIVIDER,
    ]
    for idx, r in enumerate(ott_items[:10], start=1):
        t = escape(str(r.get("title") or "")[:44])
        p = escape(str(r.get("platform") or "OTT"))
        d = escape(str(r.get("release_date") or "TBA"))
        lines.append(f"{idx}. <b>{t}</b>\n    <i>{p}</i> · <code>{d}</code>")
    lines.append(f"\n<i>— {escape(BRAND_NAME)} · @{escape(BOT_USERNAME or 'multivoxbot')}</i>")
    bot_uname = (BOT_USERNAME or "multivoxbot").lstrip("@")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"🤖  {fmt('Search Any Movie in Bot')}", url=f"https://t.me/{bot_uname}?start=start")]
        ]
    )
    target = _normalize_chat_target(channel)
    try:
        await bot.send_message(chat_id=target, text="\n".join(lines)[:4000], reply_markup=kb, disable_web_page_preview=True)
        await set_bot_setting("last_weekly_digest", week_key)
        return True, f"Weekly OTT digest posted to {channel}"
    except Exception as exc:
        logger.warning("Weekly OTT digest failed: %s", exc)
        return False, f"Failed: {exc}"
