import re
import xml.etree.ElementTree as ET
from html import escape, unescape
from urllib.parse import quote

import aiohttp
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import OMDB_API_KEY
from utils.fonts import DIVIDER, fmt

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; VersoraBot/1.0)"}


def _norm_title(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _extract_query_and_year(raw: str) -> tuple[str, str]:
    s = (raw or "").strip()
    m = re.search(r"\b(19\d{2}|20\d{2})\b", s)
    year = m.group(1) if m else ""
    if m:
        s = (s[: m.start()] + " " + s[m.end() :]).strip()
    return re.sub(r"\s+", " ", s).strip(), year


def _score_movie_match(query: str, q_year: str, title: str, year: str, item_type: str = "", has_poster: bool = False) -> float:
    nq = _norm_title(query)
    nt = _norm_title(title)
    if not nq or not nt:
        return 0.0
    score = 0.0
    if nt == nq:
        score += 120.0
    elif nt.startswith(nq):
        score += 48.0
    elif nq in nt:
        score += 24.0

    q_words = set(nq.split())
    t_words = set(nt.split())
    if q_words:
        overlap = len(q_words & t_words) / len(q_words)
        score += overlap * 35.0
        # Penalize extra unrelated words slightly so exact titles always win
        extra = max(0, len(t_words - q_words))
        score -= min(18.0, extra * 2.5)

    if q_year and year and str(year).startswith(q_year):
        score += 50.0

    tl = (item_type or "").lower()
    if "feature" in tl or tl == "movie":
        score += 22.0
    elif "tv series" in tl or "mini" in tl:
        score += 8.0
    elif "video game" in tl or "episode" in tl or "short" in tl:
        score -= 18.0

    if has_poster:
        score += 8.0
    return score


async def _fetch_omdb(session: aiohttp.ClientSession, query: str) -> dict | None:
    if not OMDB_API_KEY:
        return None
    clean_q, q_year = _extract_query_and_year(query)
    url = f"https://www.omdbapi.com/?apikey={quote(OMDB_API_KEY)}&t={quote(clean_q or query)}&plot=short"
    if q_year:
        url += f"&y={q_year}"
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
        if resp.status != 200:
            return None
        data = await resp.json()
        if data.get("Response") != "True":
            return None
        imdb_id = data.get("imdbID", "")
        return {
            "title": data.get("Title", query),
            "year": data.get("Year", "N/A"),
            "type": str(data.get("Type") or "Movie").title(),
            "rating": data.get("imdbRating", "N/A"),
            "genre": data.get("Genre", "N/A"),
            "runtime": data.get("Runtime", "N/A"),
            "cast": data.get("Actors", "N/A"),
            "plot": data.get("Plot", ""),
            "language": data.get("Language", ""),
            "country": data.get("Country", ""),
            "director": "" if str(data.get("Director") or "N/A").strip() == "N/A" else str(data.get("Director") or "").strip(),
            "writer": "" if str(data.get("Writer") or "N/A").strip() == "N/A" else str(data.get("Writer") or "").strip(),
            "imdb_id": imdb_id,
            "lb_url": f"https://letterboxd.com/imdb/{imdb_id}/" if imdb_id.startswith("tt") else f"https://letterboxd.com/search/{quote(data.get('Title', query))}/",
            "poster": data.get("Poster") if str(data.get("Poster", "")).startswith("http") else None,
            "source": "OMDb + Letterboxd",
        }


async def _fetch_itunes_candidates(session: aiohttp.ClientSession, query: str) -> list[dict]:
    clean_q, q_year = _extract_query_and_year(query)
    search_term = clean_q or query
    url = f"https://itunes.apple.com/search?term={quote(search_term)}&entity=movie&limit=8"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return []
            data = await resp.json(content_type=None)
    except Exception:
        return []

    out: list[dict] = []
    for hit in data.get("results", []):
        title = str(hit.get("trackName") or "").strip()
        if not title:
            continue
        rel = str(hit.get("releaseDate") or "")
        year = rel[:4] if len(rel) >= 4 and rel[:4].isdigit() else "N/A"
        art = str(hit.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
        plot = str(hit.get("longDescription") or hit.get("shortDescription") or "").strip()
        if len(plot) > 280:
            plot = plot[:277].rstrip() + "…"
        score = _score_movie_match(search_term, q_year, title, year, "feature", bool(art))
        out.append(
            {
                "score": score,
                "title": title,
                "year": year,
                "type": "Feature Film",
                "rating": None,
                "genre": hit.get("primaryGenreName") or "Film",
                "runtime": None,
                "cast": hit.get("artistName") or "N/A",
                "plot": plot,
                "imdb_id": "",
                "lb_url": f"https://letterboxd.com/search/{quote(title + (' ' + year if year != 'N/A' else ''))}/",
                "poster": art if art.startswith("http") else None,
                "source": "iTunes + Letterboxd",
            }
        )
    return out


async def _fetch_wiki_plot(session: aiohttp.ClientSession, title: str, year: str) -> str:
    candidates = [f"{title} ({year} film)", f"{title} (film)", title] if year and year != "N/A" else [f"{title} (film)", title]
    for cand in candidates:
        url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(cand.replace(' ', '_'))}"
        try:
            async with session.get(url, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json(content_type=None)
                extract = str(data.get("extract") or "").strip()
                if extract and ("film" in extract.lower() or "movie" in extract.lower() or "directed" in extract.lower() or "series" in extract.lower()):
                    return extract[:270].rstrip() + ("…" if len(extract) > 270 else "")
        except Exception:
            continue
    return ""


async def _fetch_keyless_imdb(session: aiohttp.ClientSession, query: str) -> dict | None:
    clean_q, q_year = _extract_query_and_year(query)
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", (clean_q or query).strip().lower()).strip("_")
    if not slug:
        return None
    url = f"https://v3.sg.media-imdb.com/suggestion/{slug[0]}/{quote(slug)}.json"
    imdb_items: list[dict] = []
    try:
        async with session.get(url, headers=HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status == 200:
                data = await resp.json(content_type=None)
                imdb_items = [item for item in data.get("d", []) if str(item.get("id", "")).startswith("tt")]
    except Exception:
        imdb_items = []

    best_imdb = None
    best_score = -999.0
    for item in imdb_items:
        title = str(item.get("l") or "").strip()
        year = str(item.get("y") or "N/A")
        itype = str(item.get("q") or "Feature")
        poster = (item.get("i") or {}).get("imageUrl")
        sc = _score_movie_match(clean_q or query, q_year, title, year, itype, bool(poster))
        if sc > best_score:
            best_score = sc
            best_imdb = item

    itunes_hits = await _fetch_itunes_candidates(session, query)
    itunes_hits.sort(key=lambda x: x["score"], reverse=True)

    if best_imdb is not None:
        imdb_id = str(best_imdb.get("id") or "")
        title = str(best_imdb.get("l") or query)
        year = str(best_imdb.get("y") or "N/A")
        result = {
            "title": title,
            "year": year,
            "type": str(best_imdb.get("q") or "Feature Film").title(),
            "rating": None,
            "genre": "Film / Series",
            "runtime": None,
            "cast": best_imdb.get("s") or "N/A",
            "plot": "",
            "imdb_id": imdb_id,
            "lb_url": f"https://letterboxd.com/imdb/{imdb_id}/" if imdb_id.startswith("tt") else f"https://letterboxd.com/search/{quote(title)}/",
            "poster": (best_imdb.get("i") or {}).get("imageUrl"),
            "source": "IMDb + Letterboxd",
        }
        # Match iTunes synopsis only when the title closely matches (prevents wrong plot!)
        target_norm = _norm_title(title)
        for hit in itunes_hits:
            if _norm_title(hit["title"]) == target_norm and (year == "N/A" or hit["year"] == "N/A" or hit["year"] == year):
                if hit.get("genre"):
                    result["genre"] = hit["genre"]
                if hit.get("plot"):
                    result["plot"] = hit["plot"]
                if not result.get("poster") and hit.get("poster"):
                    result["poster"] = hit["poster"]
                break
        if not result.get("plot"):
            result["plot"] = await _fetch_wiki_plot(session, title, year)
        return result

    if itunes_hits:
        top = dict(itunes_hits[0])
        top.pop("score", None)
        return top

    return None


async def lookup_movie(query: str) -> dict | None:
    async with aiohttp.ClientSession() as session:
        data = await _fetch_omdb(session, query)
        if data:
            return data
        return await _fetch_keyless_imdb(session, query)


def build_movie_keyboard(
    movie: dict,
    movie_key: str,
    selected_stars: int = 0,
    in_nextwatch: bool = False,
) -> InlineKeyboardMarkup:
    """Interactive 4-star Watched row + Watch Later (/nextwatch) toggle + IMDb/Letterboxd/List buttons."""
    imdb_id = str(movie.get("imdb_id") or "")
    imdb_url = f"https://www.imdb.com/title/{imdb_id}/" if imdb_id.startswith("tt") else "https://www.imdb.com/"
    lb_url = str(movie.get("lb_url") or "")
    if not lb_url:
        lb_url = f"https://letterboxd.com/imdb/{imdb_id}/" if imdb_id.startswith("tt") else f"https://letterboxd.com/search/{quote(str(movie.get('title') or ''))}/"

    star_row = []
    for n in (1, 2, 3, 4):
        mark = " ✓" if selected_stars == n else ""
        label = f"{'★' * n} {n}{mark}"
        star_row.append(InlineKeyboardButton(text=label, callback_data=f"wl:r:{movie_key}:{n}"))

    wl_btn_label = f"🕒  {fmt('Saved ✓')}" if in_nextwatch else f"🕒  {fmt('Watch Later')}"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            star_row,
            [
                InlineKeyboardButton(text=wl_btn_label, callback_data=f"nw:t:{movie_key}"),
                InlineKeyboardButton(text=f"↗  {fmt('IMDb')}", url=imdb_url),
                InlineKeyboardButton(text=f"◉  {fmt('Letterboxd')}", url=lb_url),
            ],
            [
                InlineKeyboardButton(text=f"🎬  {fmt('Watchlist')}", callback_data="wl:open"),
                InlineKeyboardButton(text=f"🕒  {fmt('Next Watch')}", callback_data="nw:open"),
            ],
        ]
    )


def format_movie_card(
    movie: dict,
    movie_key: str = "",
    selected_stars: int = 0,
    in_nextwatch: bool = False,
) -> tuple[str, InlineKeyboardMarkup]:
    lines = [
        f"<b>◉ {fmt(str(movie['title']).upper())} ({escape(str(movie['year']))})</b>",
        DIVIDER,
    ]
    if selected_stars > 0:
        stars_bar = "★" * selected_stars + "☆" * (4 - selected_stars)
        lines.append(f"<b>◈</b>  {fmt('Your Rating')}: <b>{stars_bar} ({selected_stars}/4) · {fmt('Watchlisted')}</b>")
    if in_nextwatch:
        lines.append(f"<b>◈</b>  {fmt('Queue')}: <b>🕒 {fmt('Saved in /nextwatch')}</b>")
    if movie.get("rating") and movie["rating"] != "N/A":
        lines.append(f"<b>◈</b>  {fmt('IMDb Rating')}: <b>{escape(str(movie['rating']))} / 10</b>")
    if movie.get("type"):
        lines.append(f"<b>◈</b>  {fmt('Type')}: {escape(str(movie['type']))}")
    lines.append(f"<b>◈</b>  {fmt('Genre')}: {escape(str(movie.get('genre', 'N/A')))}")
    if movie.get("runtime") and movie["runtime"] != "N/A":
        lines.append(f"<b>◈</b>  {fmt('Runtime')}: {escape(str(movie['runtime']))}")
    if movie.get("cast") and movie["cast"] != "N/A":
        lines.append(f"<b>◈</b>  {fmt('Cast')}: {escape(str(movie['cast']))}")
    if movie.get("imdb_id"):
        lines.append(f"<b>◈</b>  {fmt('IMDb ID')}: <code>{escape(str(movie['imdb_id']))}</code>")
    if movie.get("plot"):
        lines.append(f"<blockquote>{escape(str(movie['plot']))}</blockquote>")
    lines.append(f"<i>{fmt('Tap 1–4★ for /watchlist · 🕒 Watch Later for /nextwatch')}</i>")

    kb = build_movie_keyboard(movie, movie_key or str(movie.get("imdb_id") or "tmp"), selected_stars, in_nextwatch)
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
