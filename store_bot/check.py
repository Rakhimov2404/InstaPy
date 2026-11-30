"""Health check: is every connection the store needs working? Prints a short report.

Usage (in the bot folder):  venv/bin/python check.py
Also publishes the Mini App catalog if it changed.
"""

import asyncio
import json
import os

import aiohttp
from dotenv import load_dotenv

load_dotenv()


def line(ok, text):
    print(("✅ " if ok else "❌ ") + text)


async def main():
    token = os.environ.get("BOT_TOKEN", "")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
        # Telegram
        try:
            async with s.get(f"https://api.telegram.org/bot{token}/getMe") as r:
                me = await r.json()
            line(me.get("ok"), "Telegram bot: @" + me.get("result", {}).get("username", "?")
                 if me.get("ok") else "Telegram: BOT_TOKEN noto'g'ri")
        except Exception as e:
            line(False, f"Telegram: {e}")

    import bot as B  # after .env is loaded

    # YuPay
    if B.yp:
        try:
            me = await B.yp.me()
            line(True, f"YuPay: balans ${me.get('balance_usd')}")
        except Exception as e:
            line(False, f"YuPay: {e}")
    else:
        line(False, "YuPay: YUPAY_KEY yo'q")

    # GitHub token + catalog
    if not B.GITHUB_TOKEN:
        line(False, "GitHub: GITHUB_TOKEN yo'q (.env)")
    else:
        repo, _ = B._github_target()
        headers = {"Authorization": f"Bearer {B.GITHUB_TOKEN}", "User-Agent": "store-bot",
                   "Accept": "application/vnd.github+json"}
        async with aiohttp.ClientSession(headers=headers,
                                         timeout=aiohttp.ClientTimeout(total=30)) as s:
            async with s.get(f"{B.GITHUB_API}/repos/{repo}") as r:
                info = await r.json(content_type=None)
                if r.status == 401:
                    line(False, "GitHub: token noto'g'ri yoki muddati tugagan")
                elif r.status == 404:
                    line(False, f"GitHub: tokenda {repo} ga ruxsat yo'q")
                else:
                    can = (info.get("permissions") or {}).get("push")
                    line(bool(can), f"GitHub: {repo} — "
                         + ("yozish ruxsati bor" if can else "Contents: Read and write YO'Q"))
        try:
            status = await B.publish_catalog(force=True)
            line(status in ("yangilandi", "o'zgarmagan"), f"Katalog: {status}"
                 + (f" ({B.CATALOG['error']})" if B.CATALOG["error"] else ""))
        except Exception as e:
            line(False, f"Katalog: {e}")

    games = B.db.games()
    line(bool(games), f"Do'kon: {len(B.db.packs())} ta paket, {len(games)} ta o'yin")
    print("\nTayyor. Do'konni ochish uchun botga /start yozing.")


if __name__ == "__main__":
    asyncio.run(main())
