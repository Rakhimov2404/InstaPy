"""Fill an anime card from the public Jikan API (MyAnimeList data)."""

import aiohttp

API = "https://api.jikan.moe/v4/anime"

GENRES_UZ = {
    "Action": "Jangari", "Adventure": "Sarguzasht", "Comedy": "Komediya", "Drama": "Drama",
    "Fantasy": "Fantastika", "Romance": "Romantika", "Sci-Fi": "Ilmiy-fantastika",
    "Slice of Life": "Hayotiy", "Sports": "Sport", "Supernatural": "G'ayritabiiy",
    "Mystery": "Sirli", "Horror": "Qo'rqinchli", "Suspense": "Hayajonli",
    "Award Winning": "Mukofotli", "Ecchi": "Ecchi", "Gourmet": "Taomlar",
    "Avant Garde": "Avangard", "Boys Love": "Yaoi", "Girls Love": "Yuri",
}


async def find(title: str, api: str = API) -> list[dict]:
    """Best matches for a title, as card dicts (without a code)."""
    params = {"q": title, "limit": 5, "sfw": "true", "order_by": "members", "sort": "desc"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
        async with s.get(api, params=params) as r:
            if r.status != 200:
                raise RuntimeError(f"HTTP {r.status}")
            data = (await r.json()).get("data") or []
    out = []
    for a in data:
        genres = [GENRES_UZ.get(g["name"], g["name"]) for g in (a.get("genres") or [])][:4]
        trailer = (a.get("trailer") or {})
        yt = trailer.get("youtube_id")
        about = (a.get("synopsis") or "").replace("[Written by MAL Rewrite]", "").strip()
        out.append({
            "title": a.get("title_english") or a.get("title") or title,
            "photo": ((a.get("images") or {}).get("jpg") or {}).get("large_image_url"),
            "genre": ", ".join(genres) or None,
            "episodes": f"{a['episodes']} qism" if a.get("episodes") else None,
            "rating": f"{a['score']}/10" if a.get("score") else None,
            "about": (about[:400] + "…") if len(about) > 400 else (about or None),
            "trailer": f"https://www.youtube.com/watch?v={yt}" if yt else trailer.get("url"),
            "watch": a.get("url"),  # its MyAnimeList page lists the licensed streams
        })
    return out
