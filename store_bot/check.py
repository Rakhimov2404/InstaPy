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

    # Automatic card payments (bank SMS)
    if not B.SMS_AUTO:
        print("ℹ️ Avto-to'lov (SMS): o'chiq — yoqish uchun .env ga SMS_AUTO=1")
    else:
        import time
        import sms_pay
        rows = sms_pay.read_feed(B.SMS_FILE, B.SMS_SENDER)
        age = sms_pay.feed_age(B.SMS_FILE)
        if rows is None:
            line(False, f"Avto-to'lov: {B.SMS_FILE} topilmadi — Termux'da sms_feed.sh ishlamayapti")
        elif time.time() - age > 300:
            line(False, f"Avto-to'lov: SMS fayli {int((time.time() - age) // 60)} daqiqadan "
                        "beri yangilanmagan — sms_feed.sh to'xtagan")
        else:
            for card, _ in B.SMS_CARDS:
                mine = [r for r in rows if sms_pay.parse(str(r["body"])).card == card]
                line(bool(mine), f"Avto-to'lov: karta *{card}, {B.SMS_SENDER} dan "
                     f"{len(mine)} ta SMS o'qildi" + ("" if mine else
                     " — bu kartaning bank SMS'i hali kelmagan"))
    # Telegram Stars
    if B.STARS_RATE > 0:
        p = next(iter(B.db.packs(None)), None)
        line(True, f"Stars: yoqilgan, 1 ⭐ = {B.STARS_RATE:g} so'm"
             + (f" ({p['title']} = {B.stars_price(p)} ⭐)" if p else ""))
    else:
        print("ℹ️ Stars: o'chiq — yoqish uchun .env ga STARS_RATE=... (1 Star necha so'm)")
    print("\nTayyor. Do'konni ochish uchun botga /start yozing.")


if __name__ == "__main__":
    asyncio.run(main())
