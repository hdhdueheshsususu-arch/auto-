import re
from html import escape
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
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"↗  {fmt('Open On IMDb')}", url=imdb_url)]
        ]
    )
    return "\n".join(lines), kb
