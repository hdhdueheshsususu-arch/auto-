import asyncio
import datetime
import hashlib
import io
import logging
import re
import time
import xml.etree.ElementTree as ET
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
        "https://news.google.com/rss/search?q=upcoming+OTT+release+date+OR+official+OTT+release+coming+soon+Netflix+OR+Prime+Video+OR+JioHotstar+OR+Hotstar+OR+SonyLIV+OR+ZEE5+OR+Aha+OR+Sun+NXT+OR+ManoramaMAX&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "ott",
        "https://news.google.com/rss/search?q=OTT+rights+acquired+OR+OTT+release+date+pending+OR+OTT+release+postponed+Netflix+OR+Prime+Video+OR+JioHotstar+OR+SonyLIV+OR+ZEE5&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "ott",
        "https://news.google.com/rss/search?q=upcoming+streaming+release+date+movie+Netflix+OR+Max+OR+Apple+TV+OR+Hulu+OR+Prime+Video+OR+Disney&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "upcoming",
        "https://news.google.com/rss/search?q=upcoming+movie+release+date+announced+OR+newly+announced+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood+OR+Korean+OR+Anime&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "upcoming",
        "https://news.google.com/rss/search?q=upcoming+movie+2027+OR+2028+OR+2029+OR+2030+announced+OR+release+date+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "postponed",
        "https://news.google.com/rss/search?q=movie+release+postponed+OR+delayed+OR+rescheduled+OR+pushed+back+2027+OR+2028+OR+2029+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "pending",
        "https://news.google.com/rss/search?q=movie+release+pending+OR+yet+to+release+OR+unreleased+OR+no+release+date+OR+censor+pending+2027+OR+2028+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "production",
        "https://news.google.com/rss/search?q=upcoming+movie+in+production+OR+filming+now+OR+shooting+to+start+OR+next+schedule+OR+pre-production+OR+goes+on+floors+2027+OR+2028&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "teaser",
        "https://news.google.com/rss/search?q=upcoming+movie+teaser+date+OR+teaser+launch+OR+first+look+launch+OR+teaser+postponed+2027+OR+2028+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "trailer",
        "https://news.google.com/rss/search?q=upcoming+movie+trailer+date+OR+trailer+launch+OR+trailer+postponed+2027+OR+2028+Hollywood+OR+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "song",
        "https://news.google.com/rss/search?q=upcoming+song+OR+first+single+release+date+OR+music+album+announced+OR+soundtrack+2027+OR+2028+movie&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "rumour",
        "https://news.google.com/rss/search?q=upcoming+movie+rumour+OR+rumor+OR+in+talks+OR+reportedly+OR+planning+to+2027+OR+2028+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "director",
        "https://news.google.com/rss/search?q=director+next+movie+OR+next+film+teams+up+with+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "director",
        "https://news.google.com/rss/search?q=director+next+movie+OR+next+film+starring+OR+teams+up+with+Hollywood+OR+Korean+OR+upcoming&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "director",
        "https://news.google.com/rss/search?q=to+direct+next+film+OR+to+helm+next+movie+starring+OR+in+talks+with&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "events",
        "https://news.google.com/rss/search?q=upcoming+audio+launch+OR+music+launch+date+OR+movie+launch+date+OR+pre-release+event+OR+special+screening+2027+OR+2028&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "celebrations",
        "https://news.google.com/rss/search?q=upcoming+50+days+celebration+OR+100+days+celebration+OR+silver+jubilee+OR+movie+anniversary+OR+success+celebration+2027+OR+2028&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "awards",
        "https://news.google.com/rss/search?q=upcoming+National+Film+Awards+OR+Filmfare+OR+SIIMA+OR+IIFA+OR+Oscars+OR+Golden+Globes+OR+BAFTA+date+announced+2027+OR+2028&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "festivals",
        "https://news.google.com/rss/search?q=upcoming+Cannes+OR+IFFI+OR+IFFK+OR+Venice+Film+Festival+OR+TIFF+OR+Sundance+OR+Berlinale+dates+announced+2027+OR+2028+OR+2029&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "promotions",
        "https://news.google.com/rss/search?q=upcoming+movie+promotions+OR+promotional+tour+date+OR+fan+meet+OR+cast+crew+meetup+OR+press+meet+scheduled+2027+OR+2028&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "breaking",
        "https://news.google.com/rss/search?q=breaking+news+upcoming+movie+OR+cinema+official+announcement+2027+OR+2028+OR+2029+OR+2030+worldwide+OR+Bollywood+OR+Mollywood+OR+Kollywood+OR+Tollywood+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "actors",
        "https://news.google.com/rss/search?q=actor+next+movie+OR+next+film+OR+upcoming+movies+OR+signs+next+film+2027+OR+2028+Vijay+OR+Mohanlal+OR+Mammootty+OR+SRK+OR+Prabhas+OR+Ajith+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
]

BOT_CATEGORIES: dict[str, tuple[str, str]] = {
    "upcoming": ("🎬", "Movies"),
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
    r"\b(now\s+streaming|streaming\s+now|is\s+streaming|currently\s+streaming|available\s+to\s+stream|ott\s+released|out\s+now\s+on\s+(?:netflix|prime|hotstar|jiohotstar|sonyliv|zee5|aha|apple\s*tv|hulu|max|disney)|begins?\s+streaming\s+today|now\s+available\s+on)\b",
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
    if re.search(r"\b(song|single|track|promo\s+song|music)\b", t, re.I):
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
    return details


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
    r"out\s+now\s+on|now\s+available\s+on|begins?\s+streaming\s+today|"
    r"hits?\s+theatr(?:e|es)\s+today|releases?\s+today|released\s+today|released\s+yesterday|released\s+this\s+week|"
    r"in\s+theatr(?:e|es)\s+(?:now|today)|in\s+cinemas\s+(?:now|today)|out\s+now\s+in\s+(?:theatr(?:e|es)|cinemas)|"
    r"song\s+out\s+now|lyric(?:al)?\s+video\s+out|full\s+album\s+out|album\s+out\s+now|single\s+out\s+now|"
    r"teaser\s+out\s+now|trailer\s+out\s+now|official\s+(?:teaser|trailer|song|video)\s+(?:is\s+)?out(?:\s+now)?|watch\s+now|dropped\s+now|"
    r"shooting\s+completed|wraps?\s+(?:up\s+)?(?:shoot|filming)|filming\s+wraps?|wrapped\s+up|pack\s+up|"
    r"(?:first|1st|second|2nd|third|3rd|final)?\s*schedule\s+(?:completed|wrapped)|"
    r"(?:was\s+|were\s+)?held\s+(?:yesterday|last\s+night|on)|took\s+place|concluded|winners?\s+announced|gala\s+held|awards?\s+held|festival\s+concluded|audio\s+launch\s+held|press\s+meet\s+held|wrapped\s+up\s+promotions?|"
    r"(?:event|key|show|launch|gala|awards?|festival|celebration|success\s+meet|pre[-\s]?release|press\s+meet)\s+highlights?|highlights?\s+out(?:\s+now)?|best\s+moments?|(?:event\s+)?(?:photos?|pics?|pictures?|clips?)\s+(?:out|released|viral|surface)|"
    r"celebrated\s+(?:yesterday|last\s+night|in)|already\s+released|already\s+held|already\s+completed|already\s+out|"
    r"graced\s+the|attended\s+the"
    r")\b",
    re.IGNORECASE,
)

# Non-update noise (box office collections, reviews, trivia, flashbacks) — ALWAYS skip!
_JUNK_CONTENT_RE = re.compile(
    r"\b("
    r"box\s+office\s+(?:collection|collections|verdict|report|numbers?|hit|flop|clash|day)|"
    r"bo\s+collection|day\s*\d+\s+collection|opening\s+day\s+collection|opening\s+weekend\s+(?:collection|gross)|"
    r"worldwide\s+gross|grosses?\s+rs|grossed\s+rs|crore\s+club|cross(?:es|ed)\s+rs\s*\d+|"
    r"mints\s+rs|earns\s+rs|movie\s+review|film\s+review|ott\s+review|review:|hit\s+or\s+flop|"
    r"ending\s+explained|climax\s+explained|spoiler[s]?|recap|throwback|"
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
    r"film\s+companion|pinkvilla|bollywood\s+hungama|cinema\s+express|ottplay|mathrubhumi|manorama|onmanorama|"
    r"news18|mint|india\s+today|koimoi|sacnilk|galatta|123telugu|gulte|greatandhra|tmdb|official|"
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
    ("Apple TV+", ("apple tv+", "apple tv plus", "apple tv")),
    ("Max", ("hbo max", " max ")),
    ("Hulu", ("hulu",)),
    ("Aha", ("aha video", "aha")),
    ("Sun NXT", ("sun nxt", "sunnxt")),
    ("ManoramaMAX", ("manoramamax", "manorama max")),
    ("Lionsgate Play", ("lionsgate play",)),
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
    for pat in _DATE_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(1).strip().title()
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

_CINEMA_RELEVANCE_RE = re.compile(
    r"\b("
    r"movie|film|cinema|ott|netflix|prime\s+video|amazon\s+prime|jiohotstar|hotstar|jiocinema|sonyliv|zee5|aha|sun\s*nxt|manoramamax|"
    r"streaming|theatr(?:e|es)|release(?:d|s|ing)?|teaser|trailer|song|songs|soundtrack|ost|album|single|"
    r"box\s+office|first\s+look|poster|director|actor|actress|cast|sequel|remake|biopic|series|season|web\s+series|"
    r"apple\s+tv|hulu|disney|hbo|max|mubi|peacock|paramount|lionsgate|bollywood|mollywood|kollywood|tollywood|sandalwood|hollywood|k-?drama|anime|"
    r"audio\s+launch|music\s+launch|movie\s+launch|pre[-\s]?release|press\s+meet|fan\s+meet|promotions?|"
    r"silver\s+jubilee|celebration|anniversary|success\s+meet|award|oscars?|filmfare|siima|iifa|bafta|golden\s+globe|festival|cannes|iffi|iffk|sundance|tiff|venice|berlinale|breaking"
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


def _is_verified_movie_match(query: str, headline: str, movie: dict | None) -> bool:
    """Strictly verify title similarity + release year sanity before trusting any IMDb poster/data."""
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
    """Count distinct independent outlets covering the same (entity, bucket) across fetched batch."""
    sig_sources: dict[str, set[str]] = {}
    for it in items:
        sig = _canonical_dedup_sig(it)
        src = str(it.get("source_name") or "").strip().lower() or "unknown"
        sig_sources.setdefault(sig, set()).add(src)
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

    # 1. Source-supported non-empty title & headline
    if not title or len(title) < 2 or not headline:
        return False, "empty_title_or_headline", v
    if _JUNK_CONTENT_RE.search(headline):
        return False, "junk_non_update_content", v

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
        # Downgrade unverified / rumoured postponement (NEVER publish as POSTPONED!)
        v["is_postponed"] = False
        if _has_confirmed_date(rel_date) and not _POSTPONEMENT_RUMOUR_RE.search(headline):
            v["is_pending"] = False
            v["global_state"] = "upcoming"
            if raw_cat == "postponed":
                v["category"] = "upcoming"
        else:
            v["is_pending"] = True
            v["global_state"] = "pending"
            if raw_cat == "postponed":
                v["category"] = "pending"
            if not _has_confirmed_date(rel_date):
                v["release_date"] = "Date Pending / TBA"
    elif ev_ok:
        if new_dt:
            p_new, _ = _infer_date_with_year(new_dt, headline)
            if p_new and p_new < _ist_today():
                return False, "postponed_new_date_past", v
            v["release_date"] = new_dt
        v["is_postponed"] = True
        v["is_pending"] = False
        v["global_state"] = "postponed"
        v["original_date"] = orig_dt
        v["new_date"] = new_dt
    else:
        v["is_postponed"] = False
        v["global_state"] = _classify_global_state(False, rel_date, conf_tier, headline)
        v["is_pending"] = (v["global_state"] == "pending")

    # 8. Dynamic Asia/Kolkata date sanity for dated UPCOMING items
    if v["global_state"] == "upcoming" and _has_confirmed_date(str(v.get("release_date") or "")):
        d_obj, d_has_yr = _infer_date_with_year(str(v.get("release_date") or ""), headline)
        if d_obj and d_obj < _ist_today():
            if domain == "ott":
                _, ott_why = _verify_ott_independent(headline, str(v.get("release_date") or ""))
                if ott_why not in ("theatrical_date_separate_from_ott", "ott_date_future", "ott_pending_or_rights", "ott_postponed_verified"):
                    return False, f"upcoming_date_past:{d_obj.isoformat()}", v
            elif d_has_yr or not bool(_PENDING_RE.search(headline)):
                return False, f"upcoming_date_past:{d_obj.isoformat()}", v

    # 9. Valid final status strictly in ('upcoming', 'pending', 'postponed')
    if v.get("global_state") not in ("upcoming", "pending", "postponed"):
        return False, "invalid_global_state", v

    # 10. Cross-outlet & cross-category duplicate check (allows distinct new developments!)
    dedup_sig = _canonical_dedup_sig(v)
    v["dedup_sig"] = dedup_sig
    if batch_sigs is not None and dedup_sig in batch_sigs:
        return False, "duplicate_in_batch", v
    if recent_posted:
        for rec in recent_posted:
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

    # Mandatory 8-status mapping: separate release lifecycle_status vs production_status!
    v["lifecycle_status"] = (
        "POSTPONED"
        if v["global_state"] == "postponed"
        else ("UPCOMING" if v["global_state"] == "upcoming" else "PENDING / TBA")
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


async def _fetch_tmdb_credits(session: aiohttp.ClientSession, tmdb_id: int) -> tuple[str, list[str]]:
    if not TMDB_API_KEY:
        return "", []
    url = f"https://api.themoviedb.org/3/movie/{tmdb_id}/credits?api_key={TMDB_API_KEY}"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return "", []
            data = await resp.json()
    except Exception:
        return "", []
    director = ""
    for c in (data.get("crew") or []):
        if str(c.get("job") or "") == "Director":
            director = str(c.get("name") or "").strip()
            break
    cast_names: list[str] = []
    for a in (data.get("cast") or [])[:2]:
        nm = str(a.get("name") or "").strip()
        if nm:
            cast_names.append(nm)
    return director, cast_names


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
            if not _CINEMA_RELEVANCE_RE.search(headline):
                continue
            platform = _detect_platforms(headline)
            release_date = _extract_release_date(headline)
            is_ott_hint = (category == "ott") or bool(platform) or bool(_OTT_CONFIRMED_RE.search(headline))
            if _is_already_released(headline, release_date, category=category, is_ott=is_ott_hint):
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
            music_sub = _detect_music_subtype(headline) if (category == "song" or re.search(r"\b(song|single|lyric(?:al)?\s+video|music\s+album|full\s+album|ost|bgm|music\s+rights|music\s+director|singer)\b", headline, re.I)) else ""
            event_sub = _detect_event_subtype(headline)
            event_status = _detect_event_status(headline) if (event_sub or category in ("events", "celebrations", "awards", "festivals")) else ""
            event_info = _extract_event_details(headline) if (event_sub or category in ("events", "celebrations", "awards", "festivals")) else {"venue": "", "chief_guest": "", "event_date": ""}
            is_award = category == "awards" or bool(_AWARD_RE.search(headline))
            is_festival = category == "festivals" or bool(_FESTIVAL_RE.search(headline))
            is_celebration = category == "celebrations" or bool(_CELEBRATION_RE.search(headline))
            is_promotion = category == "promotions" or bool(_PROMOTIONS_RE.search(headline))
            is_event = category == "events" or (bool(_EVENT_LAUNCH_RE.search(headline)) and not is_promotion)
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
                else category if category in ("teaser", "trailer", "upcoming", "breaking", "actors", "promotions") else "upcoming"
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
        "ott", "upcoming", "director", "actors", "postponed", "pending",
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

    # For TMDB upcoming movies, fetch real Director & lead Actor(s) from credits when posting fresh items
    if is_tmdb and TMDB_API_KEY and not enriched.get("director_name"):
        tid_m = re.search(r"/movie/(\d+)", item_url)
        if tid_m:
            try:
                async with aiohttp.ClientSession() as session:
                    t_dir, t_cast = await _fetch_tmdb_credits(session, int(tid_m.group(1)))
                if t_dir:
                    enriched["director_name"] = t_dir
                if t_cast and not enriched.get("actor_names"):
                    enriched["actor_names"] = t_cast
            except Exception:
                pass

    if query and not is_tmdb:
        hint_year = _extract_year_hint(headline)
        search_q = f"{query} {hint_year}" if (hint_year and str(hint_year) not in query) else query
        try:
            movie = await lookup_movie(search_q)
        except Exception:
            movie = None
        if movie and _is_verified_movie_match(query, headline, movie):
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
    prod_stage = str(item.get("production_stage") or "").strip() or _meta_val(r"Stage:\s*([^\n|]+)") or _detect_production_stage(combined_txt)
    shoot_plan = str(item.get("shoot_plan") or "").strip() or _meta_val(r"Shooting Plan:\s*([^\n|]+)") or _extract_shoot_plan(headline_raw or overview_raw)
    expected_shoot = str(item.get("expected_shoot_date") or "").strip() or _meta_val(r"Expected Shoot:\s*([^\n|]+)") or _extract_expected_shoot_date(combined_txt)
    music_sub = str(item.get("music_subtype") or "").strip() or _meta_val(r"Music:\s*([^\n|]+)") or (_detect_music_subtype(combined_txt) if cat == "song" else "")
    event_sub = str(item.get("event_subtype") or "").strip() or _meta_val(r"Event:\s*([^\n|]+)") or (_detect_event_subtype(combined_txt) if cat in ("events", "celebrations", "awards", "festivals") else "")
    event_status = str(item.get("event_status") or "").strip() or _meta_val(r"Event Status:\s*([^\n|]+)") or (_detect_event_status(combined_txt) if (event_sub or cat in ("events", "celebrations", "awards", "festivals")) else "")
    event_venue = str(item.get("event_venue") or "").strip() or _meta_val(r"Venue:\s*([^\n|]+)")
    chief_guest = str(item.get("chief_guest") or "").strip() or _meta_val(r"Chief Guest:\s*([^\n|]+)")
    if (event_sub or cat in ("events", "celebrations", "awards", "festivals")) and (not event_venue or not chief_guest):
        ev_det = _extract_event_details(combined_txt)
        event_venue = event_venue or ev_det.get("venue", "")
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

    if cat in ("events", "celebrations", "awards", "festivals", "promotions", "breaking", "actors", "director", "production", "song", "teaser", "trailer"):
        eff_cat = cat
    elif is_ott:
        eff_cat = "ott"
    elif is_postponed:
        eff_cat = "postponed"
    elif is_pending:
        eff_cat = "pending"
    else:
        eff_cat = cat if cat in BOT_CATEGORIES else "upcoming"

    cat_emoji, cat_name = BOT_CATEGORIES.get(eff_cat, ("🎬", "Movies"))
    # Uniform Global Header across ALL categories: {Category} · {UPCOMING | PENDING | POSTPONED}
    if eff_cat in ("postponed", "pending"):
        header = f"<b>{state_icon} {fmt(f'MOVIES · {state_label}')}</b>"
    else:
        header = f"<b>{cat_emoji} {fmt(f'{cat_name.upper()} · {state_label}')}</b>"

    # Confirmation status badge (strictly separates Rumour / Discussion / Plan / Report / Officially Confirmed)
    if event_status in ("Event Cancelled", "Event Postponed"):
        ev_emoji = "❌" if event_status == "Event Cancelled" else "🔄"
        status_badge = f"<b>{ev_emoji} {fmt(event_status.upper())}</b>"
    elif conf_tier in ("rumour", "discussion", "plan", "report"):
        status_badge = f"<b>{conf_badge}</b>"
    elif global_state == "postponed":
        if is_ott and ott_key == "ott_postponed" and ott_badge:
            status_badge = f"<b>{ott_badge}</b>"
        else:
            status_badge = f"<b>🔄 {fmt('POSTPONED')}</b>"
    elif global_state == "pending":
        if is_ott and ott_badge:
            status_badge = f"<b>{ott_badge}</b>"
        else:
            status_badge = f"<b>⏳ {fmt('PENDING / DATE TBA')}</b>"
    else:
        status_badge = f"<b>✅ {fmt('OFFICIALLY CONFIRMED')}</b>"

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
    is_project_card = cat in ("director", "actors")
    is_unconfirmed_project = is_project_card and conf_tier in ("rumour", "discussion", "plan", "report")
    title_label = fmt("Project") if (is_project_card and not item.get("movie_query")) else fmt("Movie")
    title_line = f"<b>{title_label}:</b> {flag_only} <b>{escape(title_raw)}</b> ({year})" if year else f"<b>{title_label}:</b> {flag_only} <b>{escape(title_raw)}</b>"

    status_label = fmt("Official Confirmation") if is_project_card else fmt("Status")
    lines = [
        header,
        DIVIDER,
    ]
    if is_unconfirmed_project:
        lines.append(f"<i>⚠️ {fmt('NOT A CONFIRMED PROJECT')}</i>")
    lines.extend([
        title_line,
        "",
        f"<b>◈</b>  {fmt('Category')}: <b>{cat_emoji} {escape(cat_name)}</b>",
        f"<b>◈</b>  {fmt('Update Type')}: <b>{state_icon} {fmt(state_label)}</b>",
        f"<b>◈</b>  {status_label}: {status_badge}",
        f"<b>◈</b>  {fmt('Industry')}: <b>{escape(industry_label)}</b>",
    ])
    if is_project_card:
        ann_status = "Officially Announced" if conf_tier == "confirmed" else "Planned / Not Officially Announced"
        lines.append(f"<b>◈</b>  {fmt('Announcement')}: <b>{escape(ann_status)}</b>")
    if director_name:
        lines.append(f"<b>◈</b>  {fmt('Director')}: <b>{escape(director_name)}</b>")
    if raw_actors:
        actor_lbl = fmt("Planned Actor") if is_unconfirmed_project else fmt("Cast")
        lines.append(f"<b>◈</b>  {actor_lbl}: <b>{escape(raw_actors[0])}</b>")
        if len(raw_actors) > 1:
            other_lbl = fmt("Other Planned Actors") if is_unconfirmed_project else fmt("Other Cast")
            lines.append(f"<b>◈</b>  {other_lbl}: <b>{escape(', '.join(raw_actors[1:3]))}</b>")
    if prod_house:
        lines.append(f"<b>◈</b>  {fmt('Production House')}: <b>{escape(prod_house)}</b>")

    is_event_card = cat in ("events", "celebrations", "awards", "festivals", "promotions")
    is_media_subcard = cat in ("song", "teaser", "trailer", "production")
    if is_event_card:
        if event_sub:
            lines.append(f"<b>◈</b>  {fmt('Event')}: <b>{escape(event_sub)}</b>")
        ev_date_val = rel_date_raw if _has_confirmed_date(rel_date_raw) else "TBA"
        lines.append(f"<b>◈</b>  {fmt('Event Date')}: <b>{escape(ev_date_val)}</b>")
        if event_venue:
            lines.append(f"<b>◈</b>  {fmt('Venue')}: <b>{escape(event_venue)}</b>")
        if chief_guest:
            lines.append(f"<b>◈</b>  {fmt('Chief Guest')}: <b>{escape(chief_guest)}</b>")
        if event_status:
            lines.append(f"<b>◈</b>  {fmt('Event Update')}: <b>{escape(event_status)}</b>")
    elif is_media_subcard:
        if _has_confirmed_date(rel_date_raw):
            date_lbl = fmt("Scheduled Date") if cat == "production" else fmt("Release Date")
            lines.append(f"<b>◈</b>  {date_lbl}: <b>{escape(rel_date_raw)}</b>")
        else:
            date_lbl = fmt("Scheduled Date") if cat == "production" else fmt("Release Date")
            lines.append(f"<b>◈</b>  {date_lbl}: <b>TBA</b>")
    else:
        # Separate Theatre Release vs Expected Release vs OTT cleanly (never blend or emit filler labels!)
        rel_lbl = fmt("Expected Release") if is_unconfirmed_project else fmt("Theatre Release")
        if not is_ott:
            theatre_val = rel_date_raw
            if is_postponed and not _has_confirmed_date(rel_date_raw):
                theatre_val = "Postponed (New Date TBA)"
            elif is_pending or not _has_confirmed_date(rel_date_raw):
                theatre_val = "Unconfirmed / TBA"
            lines.append(f"<b>◈</b>  {rel_lbl}: <b>{escape(theatre_val)}</b>")
            if is_postponed and str(item.get("original_date") or "").strip():
                lines.append(f"<b>◈</b>  {fmt('Original Date')}: <b>{escape(str(item['original_date']).strip())}</b>")

        if is_ott:
            ott_plat_clean = _detect_platforms(platform_raw) or (platform_raw if platform_raw.lower() not in ("", "official ott", "ott") else "Unconfirmed")
            ott_state_txt = ott_key.replace("ott_", "").replace("_", " ").title() if ott_key else ("Postponed" if is_postponed else ("Confirmed" if _has_confirmed_date(rel_date_raw) else "Pending"))
            ott_line = f"{ott_plat_clean} ({ott_state_txt})"
            if _has_confirmed_date(rel_date_raw):
                ott_line += f" · {rel_date_raw}"
            else:
                ott_line += " · Date TBA"
            lines.append(f"<b>◈</b>  {fmt('OTT')}: <b>{escape(ott_line)}</b>")
            if is_postponed and str(item.get("original_date") or "").strip():
                lines.append(f"<b>◈</b>  {fmt('Original OTT Date')}: <b>{escape(str(item['original_date']).strip())}</b>")
        elif not is_project_card:
            lines.append(f"<b>◈</b>  {fmt('OTT')}: <i>{fmt('Unconfirmed / TBA')}</i>")

    prod_status_val = str(item.get("production_status") or "").strip() or _meta_val(r"Production Status:\s*([^\n|]+)") or _detect_production_status(combined_txt, cat)
    if prod_status_val == "IN PRODUCTION":
        lines.append(f"<b>◈</b>  {fmt('Production Status')}: <b>🎬 IN PRODUCTION</b>")
    if prod_stage and prod_stage.upper() != "IN PRODUCTION":
        lines.append(f"<b>◈</b>  {fmt('Production')}: <b>{escape(prod_stage)}</b>")
    if shoot_plan:
        lines.append(f"<b>◈</b>  {fmt('Shooting Plan')}: <b>{escape(shoot_plan)}</b>")
    if expected_shoot and expected_shoot.lower() not in shoot_plan.lower():
        lines.append(f"<b>◈</b>  {fmt('Expected Shoot')}: <b>{escape(expected_shoot)}</b>")
    if music_sub:
        lines.append(f"<b>◈</b>  {fmt('Music')}: <b>{escape(music_sub)}</b>")

    og_clean = "Unconfirmed / TBA" if (not og_val or og_val.upper() == "TBA") else og_val
    langs_clean = "Unconfirmed / TBA" if (not langs_val or langs_val.upper() == "TBA") else langs_val
    lines.append(f"<b>◈</b>  {fmt('OG Language')}: <b>{escape(og_clean)}</b>")
    lang_field = fmt("OTT Languages") if is_ott else fmt("Release Language")
    lines.append(f"<b>◈</b>  {lang_field}: <b>{escape(langs_clean)}</b>")

    rating_val = item.get("rating")
    if rating_val and not is_event_card and not is_media_subcard and not is_unconfirmed_project:
        lines.append(f"<b>◈</b>  {fmt('IMDb')}: <b>{rating_val} / 10</b>")
    if source_name:
        lines.append(f"<b>◈</b>  {fmt('Source')}: <b>{escape(source_name)}</b>")

    footer = f"\n\n<i>— {escape(BRAND_NAME)} · @{escape(BOT_USERNAME or 'multivoxbot')}</i>" if not is_dm else ""
    body = "\n".join(lines)

    # Clean summary note (strip internal meta prefix lines if coming from stored overview)
    clean_note = re.sub(
        r"^(?:(?:Director|Actor\(s\)|Production House|Production Status|Status|Confirmation|Stage|Shooting Plan|Expected Shoot|Music|Event|Event Status|Venue|Chief Guest|Source|Source Tier|Verified|Original Date|Published|Sources):[^\n]+\n?)+",
        "",
        overview_raw or headline_raw,
    ).strip()
    max_cap = 1020
    # Guarantee footer tags are never sliced — trim body lines only if strictly needed
    while len(body) + len(footer) > max_cap and len(lines) > 6:
        lines.pop()
        body = "\n".join(lines)
    if clean_note:
        prefix = f"\n\n<blockquote><b>{fmt('Update')}:</b> "
        suffix = "</blockquote>"
        raw_budget = max_cap - len(body) - len(footer) - len(prefix) - len(suffix)
        if raw_budget > 45:
            # Account for potential HTML escaping expansion (& < >)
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


async def get_active_updates_channel() -> str:
    stored = (await get_bot_setting("updates_channel_id", "")).strip()
    return stored or UPDATES_CHANNEL_ID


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


async def _send_channel_item(bot: Bot, target: int | str, item: dict) -> None:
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
                    await bot.send_photo(
                        chat_id=target,
                        photo=BufferedInputFile(card_bytes, filename="director_update.jpg"),
                        caption=caption,
                        reply_markup=kb,
                    )
                    return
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
                    await bot.send_photo(
                        chat_id=target,
                        photo=BufferedInputFile(card_bytes, filename="director_movie.jpg"),
                        caption=caption,
                        reply_markup=kb,
                    )
                    return
        except Exception:
            pass

    # Single verified portrait fallback for director updates
    if cat == "director" and (dir_photo or actor_photos):
        single_photo = dir_photo or str(actor_photos[0].get("photo") or "")
        if _is_valid_person_photo_url(single_photo):
            try:
                await bot.send_photo(chat_id=target, photo=single_photo, caption=caption, reply_markup=kb)
                return
            except TelegramBadRequest:
                pass

    if _is_valid_poster_url(poster):
        try:
            await bot.send_photo(chat_id=target, photo=poster, caption=caption, reply_markup=kb)
            return
        except TelegramBadRequest:
            pass
    await bot.send_message(chat_id=target, text=caption, reply_markup=kb, disable_web_page_preview=False)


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
    to_post = fresh[:max_posts]
    for it in to_post:
        enriched = await _enrich_with_imdb(it)
        store_overview = str(enriched.get("overview") or enriched.get("headline") or "")
        meta_lines: list[str] = []
        d_nm = str(enriched.get("director_name") or "").strip()
        a_nms = [str(a).strip() for a in (enriched.get("actor_names") or []) if str(a).strip()]
        if d_nm and "Director:" not in store_overview:
            meta_lines.append(f"Director: {d_nm}")
        if a_nms and "Actor(s):" not in store_overview:
            meta_lines.append(f"Actor(s): {', '.join(a_nms[:3])}")
        if enriched.get("production_house") and "Production House:" not in store_overview:
            meta_lines.append(f"Production House: {enriched['production_house']}")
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
            await _send_channel_item(bot, target, enriched)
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
