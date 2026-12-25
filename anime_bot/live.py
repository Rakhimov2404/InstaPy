""""What should I watch?" helper: random, by mood and similar-to picks from the public
Jikan API (MyAnimeList). Responses are cached and requests spaced out, because Jikan
allows about 3 requests a second and 60 a minute.
"""

import asyncio
import random
import time

import aiohttp

from lookup import GENRES_UZ

API = "https://api.jikan.moe/v4"

# mood -> (button text, MyAnimeList genre id)
MOODS = {
    "kul": ("😂 Kuldirsin", 4),        # Comedy
    "yig": ("😢 Yig'latsin", 8),       # Drama
    "jang": ("⚔️ Jangovar", 1),        # Action
    "rom": ("💕 Romantik", 22),        # Romance
    "sir": ("🕵️ Sirli", 7),            # Mystery
    "fan": ("🐉 Fantastik", 10),       # Fantasy
    "qor": ("👻 Qo'rqinchli", 14),     # Horror
    "sport": ("⚽ Sport", 30),          # Sports
}

_cache: dict[str, tuple[float, object]] = {}
_lock = asyncio.Lock()
_last = 0.0


async def _get(path: str, params: dict, ttl: int):
    key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    global _last
    async with _lock:
        for attempt in range(3):
            wait = 0.5 - (time.monotonic() - _last)
            if wait > 0:
                await asyncio.sleep(wait)
            _last = time.monotonic()
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
                async with s.get(API + path, params=params) as r:
                    if r.status == 429:  # rate limited: back off and retry
                        await asyncio.sleep(2 + attempt * 2)
                        continue
                    if r.status != 200:
                        raise RuntimeError(f"HTTP {r.status}")
                    data = await r.json()
            _cache[key] = (time.time(), data)
            return data
    raise RuntimeError("Jikan band")


def card(a: dict) -> dict:
    """A Jikan anime as a short card. No synopsis: it is English only."""
    year = a.get("year") or ((a.get("aired") or {}).get("prop") or {}).get("from", {}).get("year")
    return {
        "id": a["mal_id"],
        "title": a.get("title_english") or a.get("title") or "?",
        "photo": ((a.get("images") or {}).get("jpg") or {}).get("large_image_url"),
        "genre": ", ".join(GENRES_UZ.get(g["name"], g["name"]) for g in (a.get("genres") or [])[:4]),
        "episodes": a.get("episodes"),
        "score": a.get("score"),
        "year": year,
    }


async def _list(params: dict, pages: int) -> list[dict]:
    """Popular SFW TV/movie anime matching params, from a random one of the first pages."""
    page = random.randint(1, pages)
    data = await _get("/anime", {"sfw": "true", "order_by": "members", "sort": "desc",
                                 "limit": 25, "page": page, **params}, ttl=7 * 86400)
    return [a for a in data.get("data") or [] if a.get("type") in ("TV", "Movie")]


async def random_pick() -> dict:
    pool = await _list({}, pages=8)  # the 200 most watched: well-known, good picks
    return card(random.choice(pool))


async def mood_pick(mood: str) -> dict:
    pool = await _list({"genres": MOODS[mood][1]}, pages=4)
    return card(random.choice(pool))


async def search(title: str) -> list[dict]:
    data = await _get("/anime", {"q": title, "sfw": "true", "order_by": "members",
                                 "sort": "desc", "limit": 5}, ttl=86400)
    return [card(a) for a in data.get("data") or []]


async def similar(mal_id: int, n: int = 6) -> list[dict]:
    """Anime MyAnimeList users recommend for fans of mal_id: [{id, title}]."""
    data = await _get(f"/anime/{mal_id}/recommendations", {}, ttl=7 * 86400)
    return [{"id": r["entry"]["mal_id"], "title": r["entry"].get("title") or "?"}
            for r in (data.get("data") or [])[:n]]


async def get(mal_id: int) -> dict:
    data = await _get(f"/anime/{mal_id}", {}, ttl=7 * 86400)
    return card(data["data"])
