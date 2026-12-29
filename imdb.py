import re
import xml.etree.ElementTree as ET
from html import escape, unescape
from urllib.parse import quote

import aiohttp
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import OMDB_API_KEY
from utils.fonts import DIVIDER, fmt

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; VersoraBot/1.0)"}


async def _fetch_omdb(session: aiohttp.ClientSession, query: str) -> dict | None:
    if not OMDB_API_KEY:
        return None
    url = f"https://www.omdbapi.com/?apikey={quote(OMDB_API_KEY)}&t={quote(query)}&plot=short"
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
        if resp.status != 200:
            return None
        data = await resp.json()
        if data.get("Response") != "True":
            return None
        return {
            "title": data.get("Title", query),
            "year": data.get("Year", "N/A"),
            "rating": data.get("imdbRating", "N/A"),
            "genre": data.get("Genre", "N/A"),
            "runtime": data.get("Runtime", "N/A"),
            "cast": data.get("Actors", "N/A"),
            "plot": data.get("Plot", ""),
            "imdb_id": data.get("imdbID", ""),
            "poster": data.get("Poster") if data.get("Poster", "").startswith("http") else None,
            "source": "OMDb API",
        }


async def _fetch_keyless_imdb(session: aiohttp.ClientSession, query: str) -> dict | None:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", query.strip().lower()).strip("_")
    if not cleaned:
        return None
    url = f"https://v3.sg.media-imdb.com/suggestion/{cleaned[0]}/{quote(cleaned)}.json"
    async with session.get(url, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
        if resp.status != 200:
            return None
        data = await resp.json(content_type=None)
    items = [item for item in data.get("d", []) if item.get("id", "").startswith("tt")]
    if not items:
        return None
    top = items[0]
    result = {
        "title": top.get("l", query),
        "year": str(top.get("y", "N/A")),
        "type": top.get("q", "Feature Film").title(),
        "rating": None,
        "genre": "Film / Series",
        "runtime": None,
        "cast": top.get("s", "N/A"),
        "plot": "",
        "imdb_id": top.get("id", ""),
        "poster": top.get("i", {}).get("imageUrl"),
        "source": "Keyless IMDb + iTunes",
    }

    # Optional synopsis & genre enrichment from Apple's free keyless iTunes Search API
    try:
        itunes_url = f"https://itunes.apple.com/search?term={quote(result['title'])}&entity=movie&limit=1"
        async with session.get(itunes_url, timeout=aiohttp.ClientTimeout(total=6)) as resp2:
            if resp2.status == 200:
                itunes_data = await resp2.json(content_type=None)
                hits = itunes_data.get("results", [])
                if hits:
                    hit = hits[0]
                    if hit.get("primaryGenreName"):
                        result["genre"] = hit["primaryGenreName"]
                    if hit.get("shortDescription") or hit.get("longDescription"):
                        plot = hit.get("shortDescription") or hit.get("longDescription", "")
                        result["plot"] = plot[:260].strip() + ("…" if len(plot) > 260 else "")
    except Exception:
        pass

    return result


async def lookup_movie(query: str) -> dict | None:
    async with aiohttp.ClientSession() as session:
        data = await _fetch_omdb(session, query)
        if data:
            return data
        return await _fetch_keyless_imdb(session, query)


def format_movie_card(movie: dict) -> tuple[str, InlineKeyboardMarkup]:
    lines = [
        f"<b>⭐️ {fmt(movie['title'].upper())} ({escape(str(movie['year']))})</b>",
        DIVIDER,
    ]
    if movie.get("rating") and movie["rating"] != "N/A":
        lines.append(f"<b>◈</b>  {fmt('IMDb Rating')}: <b>{escape(movie['rating'])} / 10</b>")
    if movie.get("type"):
        lines.append(f"<b>◈</b>  {fmt('Type')}: {escape(movie['type'])}")
    lines.append(f"<b>◈</b>  {fmt('Genre')}: {escape(movie.get('genre', 'N/A'))}")
    if movie.get("runtime") and movie["runtime"] != "N/A":
        lines.append(f"<b>◈</b>  {fmt('Runtime')}: {escape(movie['runtime'])}")
    if movie.get("cast") and movie["cast"] != "N/A":
        lines.append(f"<b>◈</b>  {fmt('Cast')}: {escape(movie['cast'])}")
    if movie.get("imdb_id"):
        lines.append(f"<b>◈</b>  {fmt('IMDb ID')}: <code>{escape(movie['imdb_id'])}</code>")
    if movie.get("plot"):
        lines.append(f"<blockquote>{escape(movie['plot'])}</blockquote>")
    lines.append(f"<i>{fmt('Source')}: {escape(movie.get('source', 'IMDb'))}</i>")

    imdb_url = f"https://www.imdb.com/title/{movie['imdb_id']}/" if movie.get("imdb_id") else "https://www.imdb.com/"
    lb_url = f"https://letterboxd.com/search/{quote(str(movie.get('title') or ''))}/"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"↗  {fmt('Open On IMDb')}", url=imdb_url),
                InlineKeyboardButton(text=f"◉  {fmt('Letterboxd')}", url=lb_url),
            ]
        ]
    )
    return "\n".join(lines), kb


def _strip_tags(raw: str) -> str:
    return re.sub(r"<[^>]+>", " ", unescape(raw or "")).strip()


async def lookup_letterboxd_user(username: str, limit: int = 5) -> dict | None:
    """Fetch a public Letterboxd user's latest watched/rated films via RSS (no API key needed)."""
    clean = re.sub(r"[^a-zA-Z0-9_]", "", (username or "").strip().lstrip("@"))
    if not clean:
        return None
    url = f"https://letterboxd.com/{clean}/rss/"
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            xml_text = await resp.text()
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None

    channel = root.find("channel")
    if channel is None:
        return None

    ns = {"lb": "https://letterboxd.com"}
    entries: list[dict] = []
    first_poster: str | None = None

    for item in channel.findall("item")[: max(1, min(limit, 8))]:
        raw_title = (item.findtext("title") or "").strip()
        film_title = (item.findtext("lb:filmTitle", namespaces=ns) or "").strip()
        film_year = (item.findtext("lb:filmYear", namespaces=ns) or "").strip()
        rating_raw = (item.findtext("lb:memberRating", namespaces=ns) or "").strip()
        link = (item.findtext("link") or f"https://letterboxd.com/{clean}/").strip()
        desc = item.findtext("description") or ""

        if not first_poster:
            m = re.search(r'<img[^>]+src="([^"]+)"', desc)
            if m and m.group(1).startswith("http"):
                first_poster = m.group(1)

        stars = ""
        if rating_raw:
            try:
                val = float(rating_raw)
                full = int(val)
                half = "½" if (val - full) >= 0.4 else ""
                stars = ("★" * full) + half
            except ValueError:
                stars = ""

        display_title = f"{film_title} ({film_year})" if (film_title and film_year) else (film_title or raw_title)
        clean_desc = re.sub(r"\s+", " ", _strip_tags(desc))
        entries.append(
            {
                "title": display_title[:64],
                "rating": stars,
                "link": link,
                "snippet": clean_desc[:100] + ("…" if len(clean_desc) > 100 else ""),
            }
        )

    return {
        "username": clean,
        "profile_url": f"https://letterboxd.com/{clean}/",
        "poster": first_poster,
        "entries": entries,
    }


def format_letterboxd_card(profile: dict) -> tuple[str, InlineKeyboardMarkup]:
    uname = profile["username"]
    lines = [
        f"<b>◉ {fmt('LETTERBOXD DIARY')} · @{escape(uname)}</b>",
        DIVIDER,
    ]
    entries = profile.get("entries") or []
    if not entries:
        lines.append(f"<i>{fmt('No public diary entries found yet.')}</i>")
    else:
        for e in entries:
            rate_part = f"  <b>{e['rating']}</b>" if e.get("rating") else ""
            lines.append(f"<b>◈</b>  <a href=\"{escape(e['link'])}\">{escape(e['title'])}</a>{rate_part}")
    lines.append("")
    lines.append(f"<i>{fmt('Source: Public Letterboxd RSS · No API key needed')}</i>")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"↗  {fmt('Open Letterboxd Profile')}", url=profile["profile_url"])]
        ]
    )
    return "\n".join(lines), kb
