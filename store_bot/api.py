"""HTTP API for the Mini App, so a whole purchase happens inside it.

Listens on 127.0.0.1 only; a tunnel (cloudflared, see termux_start.sh) gives it a public
https address. Every request carries a token the bot signed into the Mini App's button URL
(keyboard-button Mini Apps get no initData), so a caller can only act as that customer.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from urllib.parse import urlsplit

from aiohttp import web
from aiogram.types import BufferedInputFile, LabeledPrice

PORT = int(os.environ.get("API_PORT", "8765") or 0)  # 0 switches the API off
URL_FILE = os.environ.get("API_URL_FILE", "tunnel.url")
TOKEN_DAYS = 30
MAX_UPLOAD = 10 * 1024 * 1024


def public_url() -> str:
    """The https address customers reach the API at; "" while there is none."""
    url = os.environ.get("API_URL", "").strip()
    if not url:
        try:
            with open(URL_FILE) as f:
                url = f.read().strip()
        except OSError:
            return ""
    return url.rstrip("/") if PORT and url.startswith("https://") else ""


def _sign(bot_token: str, text: str) -> str:
    key = hashlib.sha256(("webapp-api:" + bot_token).encode()).digest()
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()[:32]


def make_token(bot_token: str, user_id: int, now: float | None = None) -> str:
    day = int((time.time() if now is None else now) // 86400) + TOKEN_DAYS
    body = f"{user_id}.{day}"
    return f"{body}.{_sign(bot_token, body)}"


def read_token(bot_token: str, token: str) -> int | None:
    try:
        uid, day, sig = str(token).split(".")
        if not hmac.compare_digest(sig, _sign(bot_token, f"{uid}.{day}")):
            return None
        return int(uid) if int(day) >= time.time() // 86400 else None
    except (ValueError, TypeError):
        return None


class ApiError(Exception):
    pass


class Api:
    def __init__(self, B, bot):
        """B is the bot module (its config, database and helpers)."""
        self.B, self.bot = B, bot
        self.hits: dict[tuple, list] = {}
        self.done: dict[tuple, dict] = {}       # (user, request id) -> answer: no double buys
        self.checkouts: dict[tuple, tuple] = {}  # same checkout again -> same card amount

    # ---------------- plumbing ----------------
    def limit(self, uid: int, what: str, count: int, seconds: int):
        now = time.time()
        seen = [t for t in self.hits.get((uid, what), []) if now - t < seconds]
        if len(seen) >= count:
            raise ApiError("Juda ko'p urinish. Birozdan keyin qayta urinib ko'ring.")
        self.hits[(uid, what)] = seen + [now]

    def app(self) -> web.Application:
        parts = urlsplit(self.B.WEBAPP_URL)
        origin = f"{parts.scheme}://{parts.netloc}"

        @web.middleware
        async def wrap(request, handler):
            if request.method == "OPTIONS":
                resp = web.Response()
            else:
                try:
                    resp = web.json_response(await handler(request))
                except ApiError as e:
                    resp = web.json_response({"ok": False, "error": str(e)})
                except web.HTTPException:
                    raise
                except Exception:
                    logging.exception("API %s failed", request.path)
                    resp = web.json_response({"ok": False, "error": "Server xatosi."}, status=500)
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
            resp.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
            return resp

        app = web.Application(middlewares=[wrap], client_max_size=MAX_UPLOAD)
        for name in ("me", "check", "order", "topup", "status", "receipt"):
            app.router.add_post(f"/api/{name}", getattr(self, name))
            app.router.add_route("OPTIONS", f"/api/{name}", getattr(self, name))
        return app

    def auth(self, key) -> int:
        uid = read_token(self.B.BOT_TOKEN, key)
        if uid is None:
            raise ApiError("Sessiya eskirgan. Botga /start yozib, do'konni qayta oching.")
        self.limit(uid, "any", 90, 60)
        return uid

    async def body(self, request) -> tuple[int, dict]:
        try:
            d = await request.json()
            assert isinstance(d, dict)
        except Exception:
            raise ApiError("So'rov noto'g'ri.")
        return self.auth(d.get("k")), d

    def username(self, uid: int):
        return self.B.db.username(uid)

    async def pack_and_player(self, uid: int, d: dict):
        B = self.B
        try:
            pack = B.db.pack(int(d.get("pack_id") or 0))
        except (ValueError, TypeError):
            pack = None
        if not pack:
            raise ApiError("Bu paket endi mavjud emas. Do'konni qayta oching.")
        extra = d.get("f") if isinstance(d.get("f"), dict) else None
        self.limit(uid, "check", 20, 60)
        res = await B.check_player(pack, str(d.get("ff_id") or "").strip(), extra)
        if res["error"]:
            raise ApiError(res["error"])
        return pack, res

    # ---------------- endpoints ----------------
    async def me(self, request):
        uid, _ = await self.body(request)
        B = self.B
        return {"ok": True, "balance": B.db.balance(uid), "click": B.click_allowed(uid),
                "orders": [[o["id"], o["pack_title"], o["price"], o["status"], o["created_at"],
                            o["paid_with"]] for o in B.db.user_orders(uid, 10)]}

    async def check(self, request):
        uid, d = await self.body(request)
        _, res = await self.pack_and_player(uid, d)
        return {"ok": True, "name": res["player_name"]}

    async def order(self, request):
        uid, d = await self.body(request)
        B, pay = self.B, d.get("pay")
        rid = (uid, str(d.get("r") or ""))
        if rid[1] and rid in self.done:
            return self.done[rid]
        pack, res = await self.pack_and_player(uid, d)
        if d.get("price") is not None and d["price"] != pack["price"]:
            # never charge an amount other than the one the customer was shown
            raise ApiError(f"Narx o'zgargan: {B.som(pack['price'])}. Do'konni yopib, qayta oching.")
        ff_id, name = res["ff_id"], res["player_name"]
        extra = json.dumps(res["extra"], ensure_ascii=False) if res["extra"] else None
        if pay == "balance":
            if rid[1] and rid in self.done:  # a twin request finished while we checked
                return self.done[rid]
            order_id = B.db.buy_with_balance(uid, self.username(uid), pack, ff_id, name, extra)
            if order_id is None:
                raise ApiError("Balans yetarli emas.")
            answer = {"ok": True, "order_id": order_id, "balance": B.db.balance(uid)}
            if rid[1]:
                self.done[rid] = answer
            await B.announce_balance_order(self.bot, uid, uid, order_id, pack)
            return answer
        self.limit(uid, "pay", 15, 600)
        if pay == "click":
            if not B.click_allowed(uid):
                raise ApiError("CLICK hozircha ishlamaydi.")
            cp = B.db.click_payment(B.db.new_click_invoice(
                uid, self.username(uid), pack, ff_id, name, extra))
            return {"ok": True, "link": await self.invoice(cp, pack["title"],
                                                          f"ID: {ff_id}. {pack['title']}")}
        if pay == "card":
            return self.card(uid, "order", pack["price"], {
                "pack_id": pack["id"], "pack_title": pack["title"], "ff_id": ff_id,
                "player_name": name, "extra": extra})
        raise ApiError("To'lov turi noma'lum.")

    async def topup(self, request):
        uid, d = await self.body(request)
        B = self.B
        try:
            amount = int(d.get("amount") or 0)
        except (ValueError, TypeError):
            amount = 0
        if not B.MIN_TOPUP <= amount <= 50_000_000:
            raise ApiError(f"Summa kamida {B.som(B.MIN_TOPUP)} bo'lishi kerak.")
        self.limit(uid, "pay", 15, 600)
        if d.get("pay") == "click":
            if not B.click_allowed(uid):
                raise ApiError("CLICK hozircha ishlamaydi.")
            cp = B.db.click_payment(B.db.new_click_invoice(
                uid, self.username(uid),
                {"id": 0, "title": "Balansni to'ldirish", "price": amount}, ""))
            return {"ok": True, "link": await self.invoice(
                cp, "Balansni to'ldirish", f"Hisobingizga {B.som(amount)} tushadi.")}
        return self.card(uid, "topup", amount, {})

    async def invoice(self, cp, title: str, description: str) -> str:
        B = self.B
        try:
            return await self.bot.create_invoice_link(
                title=title[:32], description=description[:255],
                payload=f"{B.CLICK_PAYLOAD}:{cp['id']}:{cp['nonce']}",
                provider_token=B.CLICK_TOKEN, currency="UZS",
                prices=[LabeledPrice(label=title[:32], amount=cp["price"] * 100)])
        except Exception as e:
            logging.warning("CLICK invoice link refused: %s", e)
            raise ApiError("CLICK hisobi ochilmadi. Kartaga to'lang.")

    def card(self, uid: int, kind: str, base: int, payload: dict) -> dict:
        """A payment row is the checkout: the SMS matcher and the receipt both use it."""
        B = self.B
        key = (uid, kind, base, json.dumps(payload, sort_keys=True))
        pid, amount, made = self.checkouts.get(key, (None, None, 0))
        p = B.db.payment(pid) if pid else None
        if not p or p["status"] != "waiting" or p["ref"] or time.time() - made > 1800:
            pid, amount = B.db.new_payment(uid, self.username(uid), kind, base, payload,
                                           B.PAY_TAIL_MAX, B.PAY_UNIQUE_HOURS * 3600)
            self.checkouts[key] = (pid, amount, time.time())
        return {"ok": True, "pay_id": pid, "amount": amount if B.SMS_AUTO else base,
                "auto": B.SMS_AUTO,
                "card": {"number": B.CARD_NUMBER, "owner": B.CARD_OWNER, "bank": B.CARD_BANK,
                         "phone": B.CARD_PHONE}}

    def own_payment(self, uid: int, pid):
        try:
            p = self.B.db.payment(int(pid))
        except (ValueError, TypeError):
            p = None
        if not p or p["user_id"] != uid:
            raise ApiError("To'lov topilmadi.")
        return p

    async def status(self, request):
        uid, d = await self.body(request)
        B = self.B
        p = self.own_payment(uid, d.get("pay_id"))
        state = "waiting"
        if p["status"] == "matched":
            state = "paid"
        elif p["ref"]:  # a receipt was sent: an admin decides
            row = (B.db.order if p["kind"] == "order" else B.db.topup)(p["ref"])
            status = row["status"] if row else "pending"
            state = {"pending": "review", "rejected": "rejected"}.get(status, "paid")
        return {"ok": True, "status": state, "balance": B.db.balance(uid)}

    async def receipt(self, request):
        try:
            form = await request.post()
        except web.HTTPRequestEntityTooLarge:
            raise ApiError("Rasm juda katta (10 MB gacha).")
        uid = self.auth(form.get("k"))
        self.limit(uid, "receipt", 5, 600)
        B, upload = self.B, form.get("file")
        p = self.own_payment(uid, form.get("pay_id"))
        if p["status"] != "waiting" or p["ref"]:
            raise ApiError("Bu to'lov uchun chek allaqachon qabul qilingan.")
        kind = getattr(upload, "content_type", "") or ""
        if not (kind.startswith("image/") or kind == "application/pdf"):
            raise ApiError("Chek rasm yoki PDF bo'lishi kerak.")
        data = upload.file.read()
        name = "chek.pdf" if kind == "application/pdf" else "chek.jpg"
        photo = kind in ("image/jpeg", "image/png")
        payload = json.loads(p["payload"] or "{}")
        if p["kind"] == "order":
            pack = B.db.pack(payload.get("pack_id") or 0)
            if not pack:
                raise ApiError("Bu paket endi mavjud emas. Admin bilan bog'laning.")
        # Keep the file in Telegram first: no order without a receipt an admin can open.
        admins, file_id = list(B.ADMIN_IDS), None
        for admin in admins:
            try:
                send = self.bot.send_photo if photo else self.bot.send_document
                msg = await send(admin, BufferedInputFile(data, name),
                                 caption="🧾 Mini App'dan chek")
                file_id = msg.photo[-1].file_id if photo else msg.document.file_id
                break
            except Exception as e:
                logging.warning("Could not send a receipt to %s: %s", admin, e)
        if not file_id:
            raise ApiError("Chek yuborilmadi. Birozdan keyin qayta urinib ko'ring.")
        if self.own_payment(uid, p["id"])["ref"]:  # a second upload got here first
            raise ApiError("Bu to'lov uchun chek allaqachon qabul qilingan.")
        if p["kind"] == "order":
            ref = B.db.create_order(uid, self.username(uid), pack, payload["ff_id"], file_id,
                                    payload.get("player_name"), payload.get("extra"))
            text, kb = B.order_text(B.db.order(ref)), B.admin_kb(ref, "pending")
        else:
            ref = B.db.create_topup(uid, self.username(uid), p["amount"], file_id)
            text, kb = B.topup_admin_text(B.db.topup(ref)), B.topup_kb(ref)
        B.db.link_payment(p["id"], ref)
        await B._to_admins(self.bot, text, kb)
        return {"ok": True}


async def start(B, bot):
    if not PORT or not B.WEBAPP_URL:
        return None
    runner = web.AppRunner(Api(B, bot).app(), access_log=None)  # tokens stay out of logs
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", PORT).start()
    except OSError as e:  # the chat flow keeps working without the API
        logging.warning("Mini App API not started: %s", e)
        return None
    logging.info("Mini App API on 127.0.0.1:%s", PORT)
    return runner
