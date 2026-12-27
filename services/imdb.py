import aiohttp

from config import OMDB_API_KEY


async def get_movie_info(movie_name: str):
    if not OMDB_API_KEY:
        return None

    url = "https://www.omdbapi.com/"

    params = {
        "apikey": OMDB_API_KEY,
        "t": movie_name,
        "plot": "short"
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                url,
                params=params,
                timeout=aiohttp.ClientTimeout(total=15)
            ) as response:

                if response.status != 200:
                    return None

                data = await response.json()

        if data.get("Response") != "True":
            return None

        return {
            "name": data.get("Title", "N/A"),
            "rating": data.get("imdbRating", "N/A"),
            "poster": data.get("Poster", "N/A"),
            "year": data.get("Year", "N/A"),
            "genre": data.get("Genre", "N/A"),
            "description": data.get("Plot", "N/A")
        }

    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None