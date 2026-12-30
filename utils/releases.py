import asyncio
import datetime
import hashlib
import io
import logging
import re
import time
import xml.etree.ElementTree as ET
from html import escape, unescape
from urllib.parse import quote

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
        "https://news.google.com/rss/search?q=official+OTT+release+OR+upcoming+OTT+release+date+Netflix+OR+Prime+Video+OR+JioHotstar+OR+Hotstar+OR+SonyLIV+OR+ZEE5+OR+Aha+OR+Sun+NXT+OR+ManoramaMAX&hl=en-IN&gl=IN&ceid=IN:en",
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
        "https://news.google.com/rss/search?q=movie+release+postponed+OR+delayed+OR+rescheduled+OR+pushed+back+OR+new+release+date+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
    ),
    (
        "pending",
        "https://news.google.com/rss/search?q=movie+release+pending+OR+yet+to+release+OR+unreleased+OR+no+release+date+OR+censor+pending+Malayalam+OR+Tamil+OR+Hindi+OR+Telugu+OR+Kannada+OR+Hollywood&hl=en-IN&gl=IN&ceid=IN:en",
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
    r"\b(pending\s+release|release\s+(?:is\s+)?pending|still\s+pending|yet\s+to\s+release|yet\s+to\s+hit\s+theatr(?:e|es)|no\s+release\s+date|release\s+date\s+(?:tba|not\s+announced|awaited|pending|still\s+awaited)|long[-\s]?delayed|unreleased|shelved|stuck\s+in\s+(?:post[-\s]?production|censor|limbo)|overdue\s+release|awaiting\s+(?:theatrical\s+)?release|censor\s+pending)\b",
    re.IGNORECASE,
)

_OTT_CONFIRMED_RE = re.compile(
    r"\b(official\s+ott|ott\s+(?:release|premiere|debut|date|streaming)\b|streaming\s+from|streaming\s+on|streams?\s+on|premieres?\s+on|digital\s+(?:release|premiere|debut)|to\s+stream\s+on|coming\s+to\s+(?:netflix|prime|hotstar|jiohotstar|sonyliv|zee5|aha|sun\s*nxt|manoramamax|apple\s*tv|hulu|max|disney)|hits\s+(?:netflix|prime|hotstar|jiohotstar|sonyliv|zee5|aha))\b",
    re.IGNORECASE,
)


def _has_confirmed_date(rel_date: str) -> bool:
    s = (rel_date or "").strip().lower()
    if not s:
        return False
    return not any(tok in s for tok in ("tba", "pending", "unknown", "awaited"))


def _resolve_update_status(
    item: dict,
    text: str,
    cat: str,
    platform: str = "",
    rel_date: str = "",
) -> tuple[bool, bool, bool, bool]:
    """Return (is_ott, is_rumour, is_postponed, is_pending) with strict rule:
    OTT releases (upcoming or announced) are NEVER marked PENDING."""
    has_ott_plat = bool(_detect_platforms(platform or "")) or (platform or "").strip().upper() == "OTT"
    is_ott = (cat == "ott") or has_ott_plat or bool(_OTT_CONFIRMED_RE.search(text or ""))
    is_rumour = bool(item.get("is_rumour")) or _is_rumour_text(text, cat)
    is_postponed = bool(item.get("is_postponed")) or (cat == "postponed") or bool(_POSTPONED_RE.search(text or ""))
    has_date = _has_confirmed_date(rel_date or str(item.get("release_date") or ""))
    if is_ott:
        # Strict rule: Official/Upcoming/Released OTT must NEVER show as PENDING!
        is_pending = False
    elif has_date:
        # Has an actual release date -> CONFIRMED / POSTPONED / RUMOUR, not PENDING
        is_pending = False
    else:
        is_pending = bool(item.get("is_pending")) or (cat == "pending") or bool(_PENDING_RE.search(text or ""))
    return is_ott, is_rumour, is_postponed, is_pending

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
            headline = _strip_source_suffix(unescape(raw_title))
            if not _CINEMA_RELEVANCE_RE.search(headline):
                continue
            platform = _detect_platforms(headline)
            release_date = _extract_release_date(headline)
            if _is_already_released(headline, release_date):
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
            is_ott_item = (category == "ott") or bool(platform) or bool(_OTT_CONFIRMED_RE.search(headline))
            is_rumour = _is_rumour_text(headline, category)
            is_postponed = category == "postponed" or bool(_POSTPONED_RE.search(headline))
            # Strict rule: OTT releases or items with an actual release date are NEVER marked PENDING!
            is_pending = (
                False
                if (is_ott_item or _has_confirmed_date(release_date))
                else (category == "pending" or bool(_PENDING_RE.search(headline)))
            )
            resolved_cat = (
                "director"
                if is_dir_update and dir_name
                else "rumour"
                if category == "rumour"
                else "postponed"
                if is_postponed
                else "ott"
                if is_ott_item
                else "pending"
                if is_pending
                else category if category in ("teaser", "trailer", "song", "upcoming") else "upcoming"
            )
            default_plat = (
                "Director Next Movie"
                if resolved_cat == "director"
                else "Postponed / New Date"
                if resolved_cat == "postponed"
                else "Pending / Unreleased"
                if resolved_cat == "pending"
                else "Official OTT"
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
            display_title = movie_query or headline[:72]
            if resolved_cat == "director" and dir_name and not movie_query:
                if act_names:
                    display_title = f"{dir_name} × {' & '.join(act_names[:2])}"
                else:
                    display_title = f"{dir_name}'s Next Movie"
            langs_str, og_lang, country_flag = _infer_meta_lang_and_country(headline, platform=platform)
            fallback_date = (
                "TBA / Pending"
                if resolved_cat == "pending"
                else "New Date TBA"
                if resolved_cat == "postponed"
                else "TBA"
                if resolved_cat == "director"
                else (pub_date[:16] if pub_date else "TBA")
            )
            items.append({
                "update_key": key,
                "category": resolved_cat,
                "is_rumour": is_rumour,
                "is_postponed": is_postponed,
                "is_pending": is_pending,
                "headline": headline,
                "title": display_title,
                "movie_query": movie_query,
                "platform": platform or default_plat,
                "release_date": release_date or fallback_date,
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
            tmdb_has_ott = platform != "Theatres / Upcoming"
            tmdb_cat = "ott" if tmdb_has_ott else category
            out.append({
                "update_key": _make_update_key(category, f"tmdb_{tid}"),
                "category": tmdb_cat,
                "is_rumour": False,
                "is_postponed": False,
                "is_pending": (not tmdb_has_ott) and (not bool(rel)),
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


def format_channel_update_caption(item: dict) -> tuple[str, InlineKeyboardMarkup]:
    cat = str(item.get("category") or "upcoming")
    combined_txt = f"{item.get('headline') or ''} {item.get('overview') or ''}"
    is_ott, is_rumour, is_postponed, is_pending = _resolve_update_status(
        item,
        combined_txt,
        cat,
        platform=str(item.get("platform") or ""),
        rel_date=str(item.get("release_date") or ""),
    )
    header_map = {
        "ott": f"<b>🍿 {fmt('OFFICIAL OTT')}</b>",
        "upcoming": f"<b>📅 {fmt('UPCOMING RELEASE')}</b>",
        "director": f"<b>🎬 {fmt('DIRECTOR NEXT MOVIE')}</b>",
        "postponed": f"<b>⏳ {fmt('POSTPONED / NEW DATE')}</b>",
        "pending": f"<b>🕒 {fmt('PENDING RELEASE')}</b>",
        "teaser": f"<b>⚡ {fmt('OFFICIAL TEASER')}</b>",
        "trailer": f"<b>🎞 {fmt('OFFICIAL TRAILER')}</b>",
        "song": f"<b>🎵 {fmt('SONG / ALBUM / OST')}</b>",
        "rumour": f"<b>⚠️ {fmt('RUMOUR / BUZZ')}</b>",
        "news": f"<b>🔥 {fmt('UPCOMING UPDATE')}</b>",
    }
    # If an item is OTT and wasn't explicitly categorized as director/postponed/rumour, show OFFICIAL OTT header!
    eff_cat = "ott" if (is_ott and cat not in ("director", "postponed", "rumour", "teaser", "trailer", "song")) else ("upcoming" if (cat == "pending" and not is_pending) else cat)
    header = header_map.get(eff_cat, f"<b>🎬 {fmt('UPCOMING UPDATE')}</b>")
    if is_rumour:
        status_badge = f"<b>⚠️ {fmt('RUMOUR')}</b>"
    elif is_postponed:
        status_badge = f"<b>⏳ {fmt('POSTPONED')}</b>"
    elif is_pending:
        status_badge = f"<b>🕒 {fmt('PENDING')}</b>"
    elif is_ott:
        status_badge = f"<b>✅ {fmt('OFFICIAL OTT')}</b>"
    else:
        status_badge = f"<b>✅ {fmt('CONFIRMED')}</b>"
    title = escape(str(item.get("title") or "Movie Update"))
    year = escape(str(item.get("year") or ""))
    platform = escape(str(item.get("platform") or "TBA"))
    rel_date = escape(str(item.get("release_date") or "TBA"))
    rating_val = item.get("rating")
    imdb_line = f"<b>{rating_val} / 10</b>" if rating_val else f"<i>{fmt('Check IMDb')}</i>"

    director_name = str(item.get("director_name") or "").strip()
    actor_names = [str(a).strip() for a in (item.get("actor_names") or []) if str(a).strip()]
    crew_lines = ""
    if director_name:
        crew_lines += f"<b>◈</b>  {fmt('Director')}: <b>{escape(director_name)}</b>\n"
    if actor_names:
        crew_lines += f"<b>◈</b>  {fmt('Actor(s)')}: <b>{escape(', '.join(actor_names[:2]))}</b>\n"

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
        f"{crew_lines}"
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
    is_ott, is_rumour, is_postponed, is_pending = _resolve_update_status(
        item,
        dm_txt,
        dm_cat,
        platform=platform,
        rel_date=rel_date,
    )
    if is_rumour:
        status_badge = f"<b>⚠️ {fmt('RUMOUR')}</b>"
    elif is_postponed:
        status_badge = f"<b>⏳ {fmt('POSTPONED')}</b>"
    elif is_pending:
        status_badge = f"<b>🕒 {fmt('PENDING')}</b>"
    elif is_ott:
        status_badge = f"<b>✅ {fmt('OFFICIAL OTT')}</b>"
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
    lang_lbl = fmt("OTT Languages") if is_ott else fmt("Release Language")
    # Parse stored verified Director / Actor metadata from overview (no DB schema change required!)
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

    crew_dm_lines = ""
    if dm_dir:
        crew_dm_lines += f"<b>◈</b>  {fmt('Director')}: <b>{escape(dm_dir)}</b>\n"
    if dm_actors:
        crew_dm_lines += f"<b>◈</b>  {fmt('Actor(s)')}: <b>{escape(', '.join(dm_actors))}</b>\n"

    # mode == "src" (or any other release detail tap)
    title_line = f"{flag_only} <b>{escape(title)}</b> ({escape(year)})" if year else f"{flag_only} <b>{escape(title)}</b>"
    note_block = f"\n<blockquote>{escape(overview[:520])}</blockquote>" if overview else ""
    rating_line = f"<b>{escape(str(rating))} / 10</b>" if rating else f"<i>{fmt('Check IMDb')}</i>"
    if dm_cat == "director":
        dm_header = f"<b>🎬 {fmt('DIRECTOR NEXT MOVIE')}</b>"
    elif is_ott:
        dm_header = f"<b>🍿 {fmt('OFFICIAL OTT')}</b>"
    elif is_pending:
        dm_header = f"<b>🕒 {fmt('PENDING RELEASE')}</b>"
    else:
        dm_header = f"<b>📰 {fmt('RELEASE UPDATE DETAILS')}</b>"
    caption = (
        f"{dm_header}\n"
        f"{DIVIDER}\n"
        f"{title_line}\n\n"
        f"<b>◈</b>  {fmt('Status')}: {status_badge}\n"
        f"{crew_dm_lines}"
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

    # For director/actor updates, build verified split-portrait card on the fly in DM!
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
                "director": "🎬",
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
            is_ott_l, is_rum_l, is_post_l, is_pend_l = _resolve_update_status(
                it,
                comb,
                cat_str,
                platform=str(it.get("platform") or ""),
                rel_date=str(it.get("release_date") or ""),
            )
            eff_cat_l = "ott" if (is_ott_l and cat_str not in ("director", "postponed", "rumour", "teaser", "trailer", "song")) else ("upcoming" if (cat_str == "pending" and not is_pend_l) else cat_str)
            badge = badge_map.get(eff_cat_l, "🎬")
            if is_rum_l:
                st_tag = "⚠️ RUMOUR"
            elif is_post_l:
                st_tag = "⏳ POSTPONED"
            elif is_pend_l:
                st_tag = "🕒 PENDING"
            elif is_ott_l:
                st_tag = "✅ OFFICIAL OTT"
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
        store_overview = str(enriched.get("overview") or enriched.get("headline") or "")
        d_nm = str(enriched.get("director_name") or "").strip()
        a_nms = [str(a).strip() for a in (enriched.get("actor_names") or []) if str(a).strip()]
        if d_nm and "Director:" not in store_overview:
            crew_tag = f"Director: {d_nm}"
            if a_nms:
                crew_tag += f" | Actor(s): {', '.join(a_nms[:2])}"
            store_overview = f"{crew_tag}\n{store_overview}".strip()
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
