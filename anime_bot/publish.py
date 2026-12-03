"""Publish the anime list to the website (docs/anime/ on GitHub Pages).

Uses the same GitHub token as the store bot (GITHUB_TOKEN in this .env or in
../store_bot/.env). Posters stored as Telegram file ids are downloaded once and
uploaded as docs/anime/img/<hash>.jpg so browsers can show them.
"""

import base64
import hashlib
import json
import logging
import os

import aiohttp
from dotenv import dotenv_values

STORE_ENV = dotenv_values(os.path.join(os.path.dirname(__file__), "..", "store_bot", ".env"))
TOKEN = os.environ.get("GITHUB_TOKEN") or STORE_ENV.get("GITHUB_TOKEN", "")
REPO = os.environ.get("GITHUB_REPO") or STORE_ENV.get("GITHUB_REPO") or "Rakhimov2404/InstaPy"
BRANCH = os.environ.get("GITHUB_BRANCH") or STORE_ENV.get("GITHUB_BRANCH", "")
API = os.environ.get("GITHUB_API", "https://api.github.com")
STATE = {"hash": "", "branch": BRANCH, "error": ""}


def _headers():
    return {"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
            "User-Agent": "anisensei-bot"}


async def _branch(s):
    if STATE["branch"]:
        return STATE["branch"]
    async with s.get(f"{API}/repos/{REPO}/pages") as r:
        if r.status == 200:
            STATE["branch"] = (await r.json()).get("source", {}).get("branch", "")
    return STATE["branch"]


async def _put(s, path, content: bytes, message):
    br = await _branch(s)
    url = f"{API}/repos/{REPO}/contents/{path}"
    sha = None
    async with s.get(url, params={"ref": br}) as r:
        if r.status == 200:
            sha = (await r.json()).get("sha")
    body = {"message": message, "branch": br, "content": base64.b64encode(content).decode()}
    if sha:
        body["sha"] = sha
    async with s.put(url, json=body) as r:
        if r.status not in (200, 201):
            raise RuntimeError(f"HTTP {r.status}: {(await r.text())[:150]}")


async def publish(bot, db, force=False) -> str:
    if not TOKEN:
        return "GITHUB_TOKEN yo'q"
    me = await bot.get_me()
    items = []
    for code, *_ in [(r["code"],) for r in db.all()]:
        a = db.get(code)
        photo = a["photo"] or ""
        if photo and not photo.startswith("http"):
            photo = "img/" + hashlib.sha1(photo.encode()).hexdigest()[:16] + ".jpg"
        clip = db.clip(code)
        items.append({k: a[k] for k in ("code", "title", "genre", "episodes", "rating", "about",
                                        "trailer", "watch", "views")} | {"photo": photo,
                                                                         "clip": bool(clip)})
    cat = {"bot": me.username, "items": items}
    raw = json.dumps(cat, ensure_ascii=False, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    if digest == STATE["hash"] and not force:
        return "o'zgarmagan"
    async with aiohttp.ClientSession(headers=_headers(),
                                     timeout=aiohttp.ClientTimeout(total=60)) as s:
        if not await _branch(s):
            return "branch aniqlanmadi"
        # posters kept as Telegram file ids: upload each one once
        for code in [i["code"] for i in items]:
            fid = db.get(code)["photo"]
            if fid and not fid.startswith("http"):
                name = hashlib.sha1(fid.encode()).hexdigest()[:16] + ".jpg"
                if db_kv_has(db, "img:" + name):
                    continue
                buf = await bot.download(fid)
                await _put(s, f"docs/anime/img/{name}", buf.read(), "Anime poster")
                db_kv_set(db, "img:" + name)
        await _put(s, "docs/anime/catalog.json", raw, "Update anime catalog")
    STATE.update(hash=digest, error="")
    return "yangilandi"


def db_kv_has(db, key):
    import sqlite3
    with sqlite3.connect(db.path) as c:
        c.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY)")
        return c.execute("SELECT 1 FROM kv WHERE k = ?", (key,)).fetchone() is not None


def db_kv_set(db, key):
    import sqlite3
    with sqlite3.connect(db.path) as c:
        c.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY)")
        c.execute("INSERT OR IGNORE INTO kv VALUES (?)", (key,))


async def loop(bot, db, event):
    import asyncio
    while True:
        event.clear()
        try:
            st = await publish(bot, db)
            logging.info("Site: %s", st)
        except Exception as e:
            STATE["error"] = str(e)[:200]
            logging.warning("Site publish failed: %s", e)
        try:
            await asyncio.wait_for(event.wait(), 600)
            await asyncio.sleep(5)
        except asyncio.TimeoutError:
            pass
