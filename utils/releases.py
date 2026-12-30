import asyncio
import datetime
import hashlib
import logging
import re
import time
import xml.etree.ElementTree as ET
from html import escape, unescape
from urllib.parse import quote

import aiohttp
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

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
        "https://news.google.com/rss/search?q=upcoming+OTT+release+date+OR+pending+OTT+release+Netflix+OR+Prime+Video+OR+JioHotstar+OR+Hotstar+OR+SonyLIV+OR+ZEE5+OR+Aha+OR+Sun+NXT+OR+ManoramaMAX&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "ott",
        "https://news.google.com/rss/search?q=upcoming+streaming+release+date+movie+Netflix+OR+Max+OR+Apple+TV+OR+Hulu+OR+Prime+Video+OR+Disney&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "upcoming",
        "https://news.google.com/rss/search?q=upcoming+movie+release+date+announced+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood+OR+Korean+OR+Anime&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "postponed",
        "https://news.google.com/rss/search?q=movie+OR+OTT+release+postponed+OR+delayed+OR+rescheduled+OR+pushed+back+OR+new+release+date+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "pending",
        "https://news.google.com/rss/search?q=movie+OTT+release+pending+OR+awaited+OR+awaiting+date+OR+yet+to+release+OR+delayed+OTT+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "teaser",
        "https://news.google.com/rss/search?q=upcoming+movie+official+teaser+OR+glimpse+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "trailer",
        "https://news.google.com/rss/search?q=upcoming+movie+official+trailer+worldwide+OR+Hollywood+OR+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada&hl=en-US&gl=US&ceid=US:en",
    ),
    (
        "song",
        "https://news.google.com/rss/search?q=upcoming+movie+first+single+OR+promo+song+OR+soundtrack+OR+music+album+OR+OST+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "rumour",
        "https://news.google.com/rss/search?q=upcoming+movie+OR+OTT+release+rumour+OR+rumor+OR+buzz+OR+reportedly+OR+tentative+OR+in+talks&hl=en-IN&gl=IN&ceid=IN:en",
    ),
]

_RUMOUR_PATTERNS = re.compile(
    r"\b(rumou?r|rumou?rs|buzz|speculat\w*|reportedly|allegedly|unconfirmed|leak(?:ed|s)?|sources say|grapevine|likely to|expected to|may release|might release|tentative|eyeing|in talks|whispers?|said to|could star|could release|reported)\b",
    re.IGNORECASE,
)

_POSTPONED_RE = re.compile(
    r"\b(postponed?|delay(?:ed|s)?|pushed\s+back|reschedul(?:ed|e|es)|deferred|put\s+on\s+hold|release\s+(?:shifted|pushed|moved|deferred)|new\s+release\s+date|revised\s+release\s+date|moved\s+to|shifted\s+to|stalled|indefinitely\s+delayed)\b",
    re.IGNORECASE,
)

_PENDING_RE = re.compile(
    r"\b(pending|await(?:ed|ing)|long[-\s]?awaited|long[-\s]?delayed|yet\s+to\s+(?:release|stream|arrive|hit)|no\s+release\s+date|(?:ott|release)\s+date\s+(?:tba|awaited|pending|not\s+announced)|digital\s+rights|streaming\s+rights|censor\s+cleared|cleared\s+censor|finally\s+(?:releasing|hitting|coming)|overdue|shelved.*reviv\w*|still\s+waiting)\b",
    re.IGNORECASE,
)

_HARD_RELEASED_RE = re.compile(
    r"\b("
    r"now\s+streaming|streaming\s+now|is\s+streaming|currently\s+streaming|available\s+to\s+stream|"
    r"out\s+now|in\s+theatr(?:e|es)\s+now|in\s+cinemas\s+now|hits\s+theatr(?:e|es)\s+today|"
    r"box\s+office\s+(?:collection|collections|verdict|report|numbers?|hit|flop|clash|day)|"
    r"bo\s+collection|day\s*\d+\s+collection|opening\s+day\s+collection|opening\s+weekend\s+(?:collection|gross)|"
    r"worldwide\s+gross|grosses?\s+rs|grossed\s+rs|crore\s+club|cross(?:es|ed)\s+rs\s*\d+|"
    r"mints\s+rs|earns\s+rs|movie\s+review|film\s+review|ott\s+review|review:|hit\s+or\s+flop|"
    r"ending\s+explained|climax\s+explained|spoiler[s]?|recap|throwback|anniversary|"
    r"years\s+ago|months\s+ago|completed\s+\d+\s+days|\d+\s+days\s+in\s+theatr(?:e|es)|\d+\s+years\s+of|"
    r"trivia|behind\s+the\s+scenes|bloopers|deleted\s+scene|full\s+movie\s+out"
    r")\b",
    re.IGNORECASE,
)

_SOFT_PAST_RE = re.compile(
    r"\b(already\s+released|released\s+last\s+(?:week|month|year|friday)|released\s+yesterday|box\s+office)\b",
    re.IGNORECASE,
)

_FUTURE_OVERRIDE_RE = re.compile(
    r"\b(upcoming|postponed?|delay(?:ed|s)?|pending|reschedul(?:ed|e)|pushed\s+back|new\s+release\s+date|await(?:ed|ing)|yet\s+to|ott\s+(?:release|debut|premiere|streaming|date))\b",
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
    return bool(_RUMOUR_PATTERNS.search(text or ""))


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


def _is_already_released(headline: str, release_date_str: str = "") -> bool:
    """Return True if an item is already released, a box office report, review, or past recap."""
    text = (headline or "").strip()
    if not text:
        return True
    if _HARD_RELEASED_RE.search(text):
        return True

    has_future_or_pending = bool(_FUTURE_OVERRIDE_RE.search(text)) or bool(_POSTPONED_RE.search(text)) or bool(_PENDING_RE.search(text))
    if _SOFT_PAST_RE.search(text) and not has_future_or_pending:
        return True

    today = datetime.date.today()
    # Check explicit full date extracted from headline/release_date_str
    parsed, has_year = _parse_release_date_obj(release_date_str)
    if parsed and has_year and parsed < today and not has_future_or_pending:
        return True

    # Catch "released on <Month Day, Year>" / "released on <Month Day>" inside headline
    rel_on = re.search(
        r"\breleased\s+on\s+((?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+20\d{2})?|\d{1,2}(?:st|nd|rd|th)?\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:,?\s+20\d{2})?)",
        text,
        re.IGNORECASE,
    )
    if rel_on and not has_future_or_pending:
        cand = rel_on.group(1)
        p_dt, p_has_year = _parse_release_date_obj(cand)
        if p_dt and p_has_year and p_dt < today:
            return True
        if not p_has_year:
            p_dt_yr, _ = _parse_release_date_obj(f"{cand} {today.year}")
            if p_dt_yr and p_dt_yr < today:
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
    r"apple\s+tv|hulu|disney|hbo|max|mubi|peacock|paramount|lionsgate|bollywood|mollywood|kollywood|tollywood|sandalwood|hollywood|k-?drama|anime"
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
        cur_year = datetime.date.today().year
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
            headline = _strip_source_suffix(unescape(raw_title))
            if not _CINEMA_RELEVANCE_RE.search(headline):
                continue
            platform = _detect_platforms(headline)
            release_date = _extract_release_date(headline)
            if _is_already_released(headline, release_date):
                continue
            movie_query = _extract_movie_query(headline)
            key = _make_update_key(category, movie_query or headline[:80])
            if key in seen_local:
                continue
            seen_local.add(key)
            is_rumour = _is_rumour_text(headline, category)
            is_postponed = category == "postponed" or bool(_POSTPONED_RE.search(headline))
            is_pending = category == "pending" or bool(_PENDING_RE.search(headline))
            resolved_cat = (
                "rumour"
                if category == "rumour"
                else "postponed"
                if is_postponed
                else "pending"
                if (category == "pending" or (is_pending and not platform and category != "ott"))
                else "ott"
                if (category == "ott" or platform)
                else category if category in ("teaser", "trailer", "song", "upcoming") else "upcoming"
            )
            default_plat = (
                "Postponed / New Date"
                if resolved_cat == "postponed"
                else "Pending / Awaited"
                if resolved_cat == "pending"
                else "OTT"
                if resolved_cat == "ott"
                else "Official Teaser"
                if resolved_cat == "teaser"
                else "Official Trailer"
                if resolved_cat == "trailer"
                else "Song / Album / OST"
                if resolved_cat == "song"
                else "Industry Buzz"
                if resolved_cat == "rumour"
                else "Theatres / TBA"
            )
            langs_str, og_lang, country_flag = _infer_meta_lang_and_country(headline, platform=platform)
            items.append({
                "update_key": key,
                "category": resolved_cat,
                "is_rumour": is_rumour,
                "is_postponed": is_postponed,
                "is_pending": is_pending,
                "headline": headline,
                "title": movie_query or headline[:72],
                "movie_query": movie_query,
                "platform": platform or default_plat,
                "release_date": release_date or ("TBA / Pending" if (is_pending or is_postponed) else (pub_date[:16] if pub_date else "TBA")),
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
    if not TMDB_API_KEY:
        return []
    today = datetime.date.today()
    today_iso = today.isoformat()
    next_window = (today + datetime.timedelta(days=90)).isoformat()
    endpoints = [
        (
            "upcoming",
            f"https://api.themoviedb.org/3/movie/upcoming?api_key={TMDB_API_KEY}&page=1",
        ),
        (
            "upcoming",
            f"https://api.themoviedb.org/3/discover/movie?api_key={TMDB_API_KEY}"
            f"&sort_by=popularity.desc&primary_release_date.gte={today_iso}"
            f"&primary_release_date.lte={next_window}",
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
        for m in (data.get("results") or [])[:10]:
            tid = m.get("id")
            if not tid or tid in seen_ids:
                continue
            rel = str(m.get("release_date") or "").strip()
            # Strictly upcoming only — skip movies already released before today!
            if rel and rel < today_iso:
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
            out.append({
                "update_key": _make_update_key(category, f"tmdb_{tid}"),
                "category": category,
                "is_rumour": False,
                "is_postponed": False,
                "is_pending": not bool(rel),
                "headline": f"{title} ({year})" if year else title,
                "title": title,
                "movie_query": f"{title} {year}".strip(),
                "platform": platform,
                "release_date": rel or "TBA",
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
    combined = tmdb_items + rss_items
    seen: set[str] = set()
    unique: list[dict] = []
    for item in combined:
        uk = item["update_key"]
        if uk in seen:
            continue
        seen.add(uk)
        unique.append(item)
        if len(unique) >= limit:
            break
    return unique


async def _enrich_with_imdb(item: dict) -> dict:
    enriched = dict(item)
    # Validate any pre-existing poster (e.g. TMDB) before keeping it
    if enriched.get("poster") and not _is_valid_poster_url(str(enriched.get("poster"))):
        enriched["poster"] = ""
    headline = str(enriched.get("headline") or "")
    is_tmdb = str(enriched.get("url") or "").startswith("https://www.themoviedb.org/")
    query = (enriched.get("movie_query") or "").strip()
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


def format_channel_update_caption(item: dict) -> tuple[str, InlineKeyboardMarkup]:
    cat = str(item.get("category") or "upcoming")
    combined_txt = f"{item.get('headline') or ''} {item.get('overview') or ''}"
    is_rumour = bool(item.get("is_rumour")) or _is_rumour_text(combined_txt, cat)
    is_postponed = bool(item.get("is_postponed")) or cat == "postponed" or bool(_POSTPONED_RE.search(combined_txt))
    is_pending = bool(item.get("is_pending")) or cat == "pending" or bool(_PENDING_RE.search(combined_txt))
    header_map = {
        "ott": f"<b>🍿 {fmt('UPCOMING OTT RELEASE')}</b>",
        "upcoming": f"<b>📅 {fmt('UPCOMING RELEASE')}</b>",
        "postponed": f"<b>⏳ {fmt('POSTPONED / NEW DATE')}</b>",
        "pending": f"<b>🕒 {fmt('PENDING / AWAITED')}</b>",
        "teaser": f"<b>⚡ {fmt('OFFICIAL TEASER')}</b>",
        "trailer": f"<b>🎞 {fmt('OFFICIAL TRAILER')}</b>",
        "song": f"<b>🎵 {fmt('SONG / ALBUM / OST')}</b>",
        "rumour": f"<b>⚠️ {fmt('RUMOUR / BUZZ')}</b>",
        "news": f"<b>🔥 {fmt('UPCOMING UPDATE')}</b>",
    }
    header = header_map.get(cat, f"<b>🎬 {fmt('UPCOMING UPDATE')}</b>")
    if is_rumour:
        status_badge = f"<b>⚠️ {fmt('RUMOUR')}</b>"
    elif is_postponed:
        status_badge = f"<b>⏳ {fmt('POSTPONED')}</b>"
    elif is_pending:
        status_badge = f"<b>🕒 {fmt('PENDING')}</b>"
    else:
        status_badge = f"<b>✅ {fmt('CONFIRMED')}</b>"
    title = escape(str(item.get("title") or "Movie Update"))
    year = escape(str(item.get("year") or ""))
    platform = escape(str(item.get("platform") or "TBA"))
    rel_date = escape(str(item.get("release_date") or "TBA"))
    rating_val = item.get("rating")
    imdb_line = f"<b>{rating_val} / 10</b>" if rating_val else f"<i>{fmt('Check IMDb')}</i>"

    langs_val = str(item.get("languages") or "").strip()
    og_val = str(item.get("og_language") or "").strip()
    c_flag_val = str(item.get("country_flag") or "").strip()
    if not c_flag_val or not langs_val or not og_val:
        inf_l, inf_og, inf_cf = _infer_meta_lang_and_country(
            f"{item.get('headline') or ''} {item.get('overview') or ''} {item.get('title') or ''}",
            platform=str(item.get("platform") or ""),
            raw_languages=langs_val if langs_val != "TBA" else "",
        )
        langs_val = langs_val or inf_l
        og_val = og_val or inf_og
        c_flag_val = c_flag_val or inf_cf
    flag_only = c_flag_val.split(" ", 1)[0] if c_flag_val else "🌐"
    title_line = f"{flag_only} <b>{title}</b> ({year})" if year else f"{flag_only} <b>{title}</b>"

    lang_lines = f"<b>◈</b>  {fmt('OG Language')}: <b>{escape(og_val)}</b>\n"
    if cat == "ott":
        lang_lines += f"<b>◈</b>  {fmt('OTT Languages')}: <b>{escape(langs_val)}</b>\n"
    else:
        lang_lines += f"<b>◈</b>  {fmt('Release Language')}: <b>{escape(langs_val)}</b>\n"

    raw_note = (item.get("overview") or item.get("headline") or "").strip()
    if len(raw_note) > 220:
        raw_note = raw_note[:217].rsplit(" ", 1)[0] + "…"
    note_block = f"\n<blockquote>{escape(raw_note)}</blockquote>" if raw_note else ""

    caption = (
        f"{header}\n"
        f"{DIVIDER}\n"
        f"{title_line}\n\n"
        f"<b>◈</b>  {fmt('Status')}: {status_badge}\n"
        f"<b>◈</b>  {fmt('Country')}: <b>{escape(c_flag_val)}</b>\n"
        f"{lang_lines}"
        f"<b>◈</b>  {fmt('Type / Platform')}: <b>{platform}</b>\n"
        f"<b>◈</b>  {fmt('Date')}: <b>{rel_date}</b>\n"
        f"<b>◈</b>  {fmt('IMDb')}: {imdb_line}\n"
        f"<b>◈</b>  {fmt('Letterboxd')}: <b>{fmt('Ready Below')}</b>"
        f"{note_block}\n\n"
        f"<i>— {escape(BRAND_NAME)} · @{escape(BOT_USERNAME or 'multivoxbot')}</i>"
    )[:1020]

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
    dm_txt = f"{title} {overview}"
    is_rumour = _is_rumour_text(dm_txt, dm_cat)
    is_postponed = dm_cat == "postponed" or bool(_POSTPONED_RE.search(dm_txt))
    is_pending = dm_cat == "pending" or bool(_PENDING_RE.search(dm_txt))
    if is_rumour:
        status_badge = f"<b>⚠️ {fmt('RUMOUR')}</b>"
    elif is_postponed:
        status_badge = f"<b>⏳ {fmt('POSTPONED')}</b>"
    elif is_pending:
        status_badge = f"<b>🕒 {fmt('PENDING')}</b>"
    else:
        status_badge = f"<b>✅ {fmt('CONFIRMED')}</b>"
    langs_val = str(item.get("languages") or "").strip()
    og_val = str(item.get("og_language") or "").strip()
    c_flag_val = str(item.get("country_flag") or "").strip()
    if not c_flag_val or not langs_val or not og_val:
        inf_l, inf_og, inf_cf = _infer_meta_lang_and_country(
            f"{title} {overview}",
            platform=platform,
            raw_languages=langs_val if langs_val != "TBA" else "",
        )
        langs_val = langs_val or inf_l
        og_val = og_val or inf_og
        c_flag_val = c_flag_val or inf_cf
    flag_only = c_flag_val.split(" ", 1)[0] if c_flag_val else "🌐"
    lang_lbl = fmt("OTT Languages") if str(item.get("category") or "") == "ott" else fmt("Release Language")
    # mode == "src" (or any other release detail tap)
    title_line = f"{flag_only} <b>{escape(title)}</b> ({escape(year)})" if year else f"{flag_only} <b>{escape(title)}</b>"
    note_block = f"\n<blockquote>{escape(overview[:520])}</blockquote>" if overview else ""
    rating_line = f"<b>{escape(str(rating))} / 10</b>" if rating else f"<i>{fmt('Check IMDb')}</i>"
    caption = (
        f"<b>📰 {fmt('RELEASE UPDATE DETAILS')}</b>\n"
        f"{DIVIDER}\n"
        f"{title_line}\n\n"
        f"<b>◈</b>  {fmt('Status')}: {status_badge}\n"
        f"<b>◈</b>  {fmt('Country')}: <b>{escape(c_flag_val)}</b>\n"
        f"<b>◈</b>  {fmt('OG Language')}: <b>{escape(og_val)}</b>\n"
        f"<b>◈</b>  {lang_lbl}: <b>{escape(langs_val)}</b>\n"
        f"<b>◈</b>  {fmt('Type / Platform')}: <b>{escape(platform)}</b>\n"
        f"<b>◈</b>  {fmt('Date')}: <b>{escape(rel_date)}</b>\n"
        f"<b>◈</b>  {fmt('IMDb')}: {rating_line}"
        f"{note_block}"
    )[:1020]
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
    if _is_valid_poster_url(poster):
        try:
            await message.answer_photo(photo=poster, caption=caption, reply_markup=kb)
            return True
        except Exception:
            pass
    await message.answer(caption, reply_markup=kb, disable_web_page_preview=False)
    return True


def format_latest_ott_list(items: list[dict]) -> tuple[str, InlineKeyboardMarkup]:
    month_lbl = datetime.date.today().strftime("%B %Y")
    if not items:
        text = (
            f"<b>🍿 {fmt('UPCOMING & PENDING')} · {fmt(month_lbl.upper())}</b>\n"
            f"{DIVIDER}\n"
            f"<blockquote>{fmt('Could not fetch live upcoming updates right now. Please try again in a moment!')}</blockquote>"
        )
    else:
        lines: list[str] = []
        for idx, it in enumerate(items[:8], start=1):
            t = escape(str(it.get("title") or "Movie")[:44])
            plat = escape(str(it.get("platform") or "OTT"))
            dt = escape(str(it.get("release_date") or "TBA"))
            badge_map = {
                "ott": "🍿",
                "postponed": "⏳",
                "pending": "🕒",
                "teaser": "⚡",
                "trailer": "🎞",
                "song": "🎵",
                "rumour": "⚠️",
                "news": "🔥",
                "upcoming": "📅",
            }
            cat_str = str(it.get("category") or "upcoming")
            comb = str(it.get("headline") or "")
            badge = badge_map.get(cat_str, "🎬")
            if it.get("is_rumour") or _is_rumour_text(comb, cat_str):
                st_tag = "⚠️ RUMOUR"
            elif it.get("is_postponed") or cat_str == "postponed" or _POSTPONED_RE.search(comb):
                st_tag = "⏳ POSTPONED"
            elif it.get("is_pending") or cat_str == "pending" or _PENDING_RE.search(comb):
                st_tag = "🕒 PENDING"
            else:
                st_tag = "✅ CONFIRMED"
            lines.append(f"{idx}. {badge} <b>{t}</b>\n    <i>{plat}</i> · <code>{dt}</code> · {st_tag}")
        body = "\n\n".join(lines)
        text = (
            f"<b>🍿 {fmt('UPCOMING & PENDING RELEASES')} · {fmt(month_lbl.upper())}</b>\n"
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
    poster = str(item.get("poster") or "").strip()
    if poster.startswith("http"):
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

    fresh: list[dict] = []
    for it in items:
        if not await is_update_posted(it["update_key"]):
            fresh.append(it)

    if not fresh:
        return 0, "All caught up — no new releases"

    posted = 0
    to_post = fresh[:max_posts]
    for it in to_post:
        enriched = await _enrich_with_imdb(it)
        try:
            await mark_update_posted(
                enriched["update_key"],
                enriched.get("category", "ott"),
                enriched.get("title", ""),
                enriched.get("platform", ""),
                enriched.get("release_date", ""),
                enriched.get("url", ""),
                poster=str(enriched.get("poster") or ""),
                overview=str(enriched.get("overview") or enriched.get("headline") or ""),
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

    today = datetime.date.today()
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
    up_list = [r for r in recent if r.get("category") != "ott"]
    month_label = today.strftime("%B %Y").upper()

    lines: list[str] = [
        f"<b>📅 {fmt(f'{month_label} · MOVIE & OTT ROUNDUP')}</b>",
        DIVIDER,
        f"<blockquote><b>◈</b>  {fmt('Total Releases Tracked')}: <code>{len(recent)}</code>\n"
        f"<b>◈</b>  {fmt('OTT Confirmed')}: <code>{len(ott_list)}</code>  ·  "
        f"{fmt('Upcoming / Theatres')}: <code>{len(up_list)}</code></blockquote>",
    ]
    if ott_list:
        lines.append(f"\n<b>🍿 {fmt('TOP OTT RELEASES')}</b>")
        for r in ott_list[:8]:
            t = escape(str(r.get("title") or "")[:40])
            p = escape(str(r.get("platform") or "OTT"))
            d = escape(str(r.get("release_date") or "TBA"))
            lines.append(f"• <b>{t}</b> — <i>{p}</i> ({d})")
    if up_list:
        lines.append(f"\n<b>🎬 {fmt('UPCOMING / NEW RELEASES')}</b>")
        for r in up_list[:6]:
            t = escape(str(r.get("title") or "")[:40])
            d = escape(str(r.get("release_date") or "TBA"))
            lines.append(f"• <b>{t}</b> — <code>{d}</code>")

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
    today = datetime.date.today()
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

    since_ts = int((datetime.datetime.now() - datetime.timedelta(days=7)).timestamp())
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
