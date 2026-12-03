"""Live anime data from the public Jikan API (MyAnimeList): this week's airing schedule
and quiz questions (which anime is this character from?). Responses are cached and
requests spaced out, because Jikan allows about 3 requests a second and 60 a minute.
"""

import asyncio
import random
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp

API = "https://api.jikan.moe/v4"
TOKYO = ZoneInfo("Asia/Tokyo")
LOCAL = ZoneInfo("Asia/Tashkent")
DAYS = ["mondays", "tuesdays", "wednesdays", "thursdays", "fridays", "saturdays", "sundays"]
DAYS_UZ = ["Dushanba", "Seshanba", "Chorshanba", "Payshanba", "Juma", "Shanba", "Yakshanba"]

_cache: dict[str, tuple[float, object]] = {}
_lock = asyncio.Lock()
_last = 0.0
SHOWS: dict[int, dict] = {}  # mal_id -> show, filled from schedules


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
    raise RuntimeError("Jikan band, keyinroq urining")


def _title(a) -> str:
    return a.get("title_english") or a.get("title") or "?"


def _air_local(broadcast, ref: datetime):
    """The air moment of a weekly broadcast nearest to ref, in Tashkent time, or None."""
    b = broadcast or {}
    day, hm = (b.get("day") or "").lower(), b.get("time")
    if day not in DAYS or not hm:
        return None
    try:
        h, m = (int(x) for x in hm.split(":"))
        tz = ZoneInfo(b.get("timezone") or "Asia/Tokyo")
    except Exception:
        return None
    now = ref.astimezone(tz)
    monday = (now - timedelta(days=now.weekday())).date()
    best = None
    for week in (-1, 0, 1):
        d = monday + timedelta(days=DAYS.index(day) + 7 * week)
        at = datetime(d.year, d.month, d.day, h, m, tzinfo=tz)
        if best is None or abs(at - now) < abs(best - now):
            best = at
    return best.astimezone(LOCAL)


async def _day(day: str) -> list[dict]:
    out, page = [], 1
    while page <= 3:
        data = await _get("/schedules", {"filter": day, "sfw": "true", "kids": "false",
                                         "limit": 25, "page": page}, ttl=3 * 3600)
        out += data.get("data") or []
        if not (data.get("pagination") or {}).get("has_next_page"):
            break
        page += 1
    return out


async def today(now: datetime | None = None) -> list[dict]:
    """Shows whose new episode airs today (Tashkent date), sorted by time."""
    now = (now or datetime.now(LOCAL)).astimezone(LOCAL)
    # A Tashkent day spans two Japanese weekdays (Japan is 4 hours ahead).
    days = {DAYS[now.weekday()], DAYS[(now.weekday() + 1) % 7]}
    seen, shows = set(), []
    for day in days:
        for a in await _day(day):
            if a["mal_id"] in seen:
                continue
            seen.add(a["mal_id"])
            at = _air_local(a.get("broadcast"), now)
            if not at or at.date() != now.date():
                continue
            show = {
                "id": a["mal_id"], "title": _title(a), "at": at,
                "photo": ((a.get("images") or {}).get("jpg") or {}).get("large_image_url"),
                "episodes": a.get("episodes"), "score": a.get("score"),
                "members": a.get("members") or 0, "url": a.get("url"),
            }
            SHOWS[show["id"]] = show
            shows.append(show)
    shows.sort(key=lambda s: (s["at"], -s["members"]))
    return shows


async def show(mal_id: int) -> dict | None:
    if mal_id in SHOWS:
        return SHOWS[mal_id]
    try:
        a = (await _get(f"/anime/{mal_id}", {}, ttl=24 * 3600)).get("data") or {}
    except Exception:
        return None
    if not a:
        return None
    s = {"id": mal_id, "title": _title(a), "at": _air_local(a.get("broadcast"), datetime.now(LOCAL)),
         "photo": ((a.get("images") or {}).get("jpg") or {}).get("large_image_url"),
         "episodes": a.get("episodes"), "score": a.get("score"), "members": a.get("members") or 0,
         "url": a.get("url")}
    SHOWS[mal_id] = s
    return s


# ---------- quiz ----------

async def _popular() -> list[dict]:
    out = []
    for page in (1, 2, 3, 4):
        data = await _get("/top/anime", {"filter": "bypopularity", "sfw": "true", "page": page},
                          ttl=7 * 86400)
        out += [{"id": a["mal_id"], "title": _title(a)} for a in data.get("data") or []
                if a.get("type") in ("TV", "Movie", "ONA")]
    # one entry per franchise name, so options never repeat ("Attack on Titan" seasons)
    uniq, names = [], set()
    for a in out:
        base = a["title"].split(":")[0].split(" Season")[0].strip().lower()
        if base not in names:
            names.add(base)
            uniq.append(a)
    return uniq


async def question() -> dict:
    """{photo, name, options[4], answer} — a main character and four anime titles."""
    pool = await _popular()
    if len(pool) < 4:
        raise RuntimeError("ma'lumot yetarli emas")
    for _ in range(4):
        right = random.choice(pool)
        chars = (await _get(f"/anime/{right['id']}/characters", {}, ttl=7 * 86400)).get("data") or []
        mains = [c["character"] for c in chars if c.get("role") == "Main"
                 and ((c["character"].get("images") or {}).get("jpg") or {}).get("image_url")
                 and "questionmark" not in c["character"]["images"]["jpg"]["image_url"]]
        if not mains:
            continue
        ch = random.choice(mains)
        wrong = random.sample([a for a in pool if a["id"] != right["id"]], 3)
        options = [a["title"] for a in wrong] + [right["title"]]
        random.shuffle(options)
        name = ch.get("name") or ""
        if "," in name:  # "Uzumaki, Naruto" -> "Naruto Uzumaki"
            last, first = (x.strip() for x in name.split(",", 1))
            name = f"{first} {last}"
        return {"photo": ch["images"]["jpg"]["image_url"], "name": name,
                "options": options, "answer": options.index(right["title"])}
    raise RuntimeError("savol tuzib bo'lmadi")
