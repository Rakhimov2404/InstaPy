"""Tests for CLICK payments (Telegram Payments). Run:  venv/bin/python test_click.py"""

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
                  STARS_RATE="150", CLICK_PROVIDER_TOKEN="1:LIVE:x")

import bot as B  # noqa: E402

USER = 555


class Bot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))


class Query:
    def __init__(self, payload, amount, user=USER):
        self.invoice_payload, self.total_amount, self.currency = payload, amount, "UZS"
        self.from_user, self.ok = NS(id=user), None

    async def answer(self, ok, error_message=None):
        self.ok = ok


class Msg:
    def __init__(self, payload, amount, charge):
        self.from_user = NS(id=USER, username="buyer")
        self.successful_payment = NS(currency="UZS", total_amount=amount, invoice_payload=payload,
                                     telegram_payment_charge_id=charge,
                                     provider_payment_charge_id="click-" + charge)
        self.answers = []

    async def answer(self, text, **kw):
        self.answers.append(text)


async def main():
    pack = B.db.packs(None)[0]
    pid, _ = B.db.new_payment(USER, "buyer", "order", pack["price"], {}, 300, 3600)
    cp = B.db.click_payment(B.db.new_click_invoice(USER, "buyer", pack, "123456",
                                                   card_payment_id=pid))
    sp_id, _ = B.db.new_star_invoice(USER, "buyer", pack, 10, "123456", card_payment_id=pid)
    payload, amount = f"tc:{cp['id']}:{cp['nonce']}", pack["price"] * 100

    for q, ok in ((Query(payload, amount), True), (Query(payload, amount - 100), False),
                  (Query(payload, amount, user=9), False), (Query("tc:1:bad", amount), False)):
        await B.click_pre_checkout(q)
        assert q.ok is ok, (q.invoice_payload, q.total_amount, q.from_user.id)

    bot = Bot()
    await B.click_paid(Msg(payload, amount, "c1"), bot)
    await B.click_paid(Msg(payload, amount, "c1"), bot)  # Telegram delivers it twice
    orders = B.db.user_orders(USER)
    assert len(orders) == 1 and orders[0]["paid_with"] == "click" and orders[0]["status"] == "paid"
    assert B.db.payment(pid)["status"] == "closed"            # card SMS can't pay it again
    assert B.db.star_payment(sp_id)["status"] == "expired"    # neither can Stars
    assert "click-c1" in B.order_text(orders[0])
    q = Query(payload, amount)
    await B.click_pre_checkout(q)
    assert q.ok is False

    m = Msg(payload, amount, "c2")  # second charge for a paid invoice: no order, admin told
    await B.click_paid(m, bot)
    assert len(B.db.user_orders(USER)) == 1 and "mos kelmadi" in m.answers[0]
    assert any("click-c2" in t for _, t in bot.sent)
    top = B.db.click_payment(B.db.new_click_invoice(
        USER, "buyer", {"id": 0, "title": "Balans", "price": 20000}, ""))
    tp, ta = f"tc:{top['id']}:{top['nonce']}", 2000000
    q = Query(tp, ta)
    await B.click_pre_checkout(q)
    assert q.ok is True
    await B.click_paid(Msg(tp, ta, "c3"), bot)
    await B.click_paid(Msg(tp, ta, "c3"), bot)
    assert B.db.balance(USER) == 20000 and len(B.db.user_orders(USER)) == 1
    assert [r["method"] for r in B.db.user_payments(USER) if r["kind"] == "topup"] == ["click"]

    B.CLICK_TEST = True  # a test token: admins only, no real delivery
    assert not B.click_allowed(USER) and B.click_allowed(111)
    q = Query(payload, amount)
    await B.click_pre_checkout(q)
    assert q.ok is False
    top = B.db.click_payment(B.db.new_click_invoice(
        111, "admin", {"id": 0, "title": "Balans", "price": 20000}, ""))
    m = Msg(f"tc:{top['id']}:{top['nonce']}", 2000000, "c4")
    m.from_user = NS(id=111, username="admin")
    await B.click_paid(m, bot)
    assert B.db.balance(111) == 0 and "Sinov" in m.answers[0]
    print("CLICK testlari o'tdi ✅")


asyncio.run(main())
