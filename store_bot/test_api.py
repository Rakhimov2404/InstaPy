"""Tests for the Mini App API. Run:  venv/bin/python test_api.py"""

import asyncio
import os
import sys
import tempfile
from types import SimpleNamespace as NS

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
os.chdir(TMP)
sys.path.insert(0, HERE)
os.environ.update(BOT_TOKEN="1:test", ADMIN_IDS="111", CARD_NUMBER="9860 0000 0000 9640",
                  SMS_AUTO="1", DB_PATH=os.path.join(TMP, "t.db"), YUPAY_KEY="",
                  STARS_RATE="0", CLICK_PROVIDER_TOKEN="1:LIVE:x",
                  WEBAPP_URL="https://x.github.io/shop/")

import aiohttp  # noqa: E402
from aiohttp import web  # noqa: E402

import api  # noqa: E402
import bot as B  # noqa: E402

USER = 555


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))

    async def send_photo(self, chat_id, photo, **kw):
        self.sent.append((chat_id, kw.get("caption")))
        return NS(photo=[NS(file_id="file1")])

    async def create_invoice_link(self, **kw):
        return "https://t.me/$invoice"


async def main():
    bot = Bot()
    runner = web.AppRunner(api.Api(B, bot).app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/api/"
    key = api.make_token(B.BOT_TOKEN, USER)
    pack = B.db.packs(None)[0]
    order = {"pack_id": pack["id"], "ff_id": "123456789", "k": key}

    async with aiohttp.ClientSession() as s:
        async def post(path, body):
            async with s.post(url + path, json=body) as r:
                return await r.json()

        for bad in ("", "555.99999.abc", api.make_token("2:other", USER)):
            assert not (await post("me", {"k": bad}))["ok"]
        assert api.read_token(B.BOT_TOKEN, api.make_token(B.BOT_TOKEN, USER, now=0)) is None
        assert (await post("check", order))["ok"]
        assert not (await post("check", {**order, "ff_id": "12ab"}))["ok"]

        # not enough balance, then pay from it once even if the request repeats
        assert not (await post("order", {**order, "pay": "balance", "r": "a"}))["ok"]
        B.db.ledger_add(USER, pack["price"] * 3, "test")
        a = await post("order", {**order, "pay": "balance", "r": "b"})
        again = await post("order", {**order, "pay": "balance", "r": "b"})
        assert a["ok"] and again == a and len(B.db.user_orders(USER)) == 1
        assert a["balance"] == pack["price"] * 2

        stale = await post("order", {**order, "pay": "balance", "price": pack["price"] - 1})
        assert not stale["ok"] and len(B.db.user_orders(USER)) == 1  # shown price must match

        # card: exact amount, status, receipt once
        c = await post("order", {**order, "pay": "card"})
        assert c["ok"] and pack["price"] < c["amount"] <= pack["price"] + B.PAY_TAIL_MAX
        assert (await post("order", {**order, "pay": "card"}))["pay_id"] == c["pay_id"]
        st = {"k": key, "pay_id": c["pay_id"]}
        assert (await post("status", st))["status"] == "waiting"
        other = api.make_token(B.BOT_TOKEN, 999)
        assert not (await post("status", {**st, "k": other}))["ok"]  # not their payment

        def form(kind="image/jpeg", k=key):
            f = aiohttp.FormData()
            f.add_field("k", k)
            f.add_field("pay_id", str(c["pay_id"]))
            f.add_field("file", b"img", filename="x.jpg", content_type=kind)
            return f

        async def upload(**kw):
            async with s.post(url + "receipt", data=form(**kw)) as r:
                return await r.json()

        assert not (await upload(kind="text/html"))["ok"]
        assert not (await upload(k=other))["ok"]
        assert (await upload())["ok"]
        assert not (await upload())["ok"]
        assert len(B.db.user_orders(USER)) == 2
        assert (await post("status", st))["status"] == "review"

        # top-up: the SMS match shows as paid
        t = await post("topup", {"k": key, "amount": 20000, "pay": "card"})
        before = B.db.balance(USER)
        await B.settle(bot, t["pay_id"], "sms1", "test")
        assert (await post("status", {"k": key, "pay_id": t["pay_id"]}))["status"] == "paid"
        assert B.db.balance(USER) == before + t["amount"]
        assert not (await post("topup", {"k": key, "amount": 10, "pay": "card"}))["ok"]
        assert (await post("topup", {"k": key, "amount": 20000, "pay": "click"}))["link"]

        async with s.options(url + "me") as r:
            assert r.headers["Access-Control-Allow-Origin"] == "https://x.github.io"
    await runner.cleanup()
    assert "&x=" not in B.webapp_url(USER)  # no tunnel file: nothing is added
    with open(api.URL_FILE, "w") as f:
        f.write("https://abc.trycloudflare.com\n")
    data = B._unpack_url(B.webapp_url(USER))
    assert data["a"] == "https://abc.trycloudflare.com"
    assert api.read_token(B.BOT_TOKEN, data["x"]) == USER
    print("API testlari o'tdi ✅")


asyncio.run(main())
