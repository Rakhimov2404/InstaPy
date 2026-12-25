"""Tests for Telegram Stars payments. Run:  venv/bin/python test_stars.py"""

import asyncio
import os
import sys
import tempfile
from types import SimpleNamespace as NS

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
os.chdir(TMP)  # no .env from the bot folder: the test sets everything itself
sys.path.insert(0, HERE)
os.environ.update(BOT_TOKEN="1:test", ADMIN_IDS="111", CARD_NUMBER="9860 0000 0000 9640",
                  SMS_AUTO="1", DB_PATH=os.path.join(TMP, "t.db"), YUPAY_KEY="",
                  STARS_RATE="150")

import bot as B  # noqa: E402

USER = 555


class FakeBot:
    def __init__(self):
        self.sent, self.refunds, self.refund_fails = [], [], False

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))

    async def refund_star_payment(self, user_id, telegram_payment_charge_id):
        if self.refund_fails:
            raise RuntimeError("CHARGE_NOT_FOUND")
        self.refunds.append((user_id, telegram_payment_charge_id))


class FakeQuery:
    def __init__(self, payload, amount, user=USER, currency="XTR"):
        self.invoice_payload, self.total_amount, self.currency = payload, amount, currency
        self.from_user = NS(id=user)
        self.result = None

    async def answer(self, ok, error_message=None):
        self.result = (ok, error_message)


class FakeMsg:
    def __init__(self, payload, amount, charge, user=USER, currency="XTR"):
        self.from_user = NS(id=user, username="buyer", first_name="B")
        self.successful_payment = NS(currency=currency, total_amount=amount,
                                     invoice_payload=payload, telegram_payment_charge_id=charge)
        self.answers = []

    async def answer(self, text, **kw):
        self.answers.append(text)


class FakeCb:
    def __init__(self, data, user=111):
        self.data, self.from_user = data, NS(id=user)
        self.message = NS(edit_reply_markup=self._noop)
        self.alerts = []

    async def _noop(self, **kw):
        pass

    async def answer(self, text=None, show_alert=False):
        self.alerts.append(text)


def pack():
    return B.db.packs(None)[0]  # 110 💎, 12 000 so'm in the seed list


def invoice(card_pid=None):
    p = pack()
    stars = B.stars_price(p)
    sp_id, nonce = B.db.new_star_invoice(USER, "buyer", p, stars, "123456789", None, None, card_pid)
    return sp_id, f"tz:{sp_id}:{nonce}", stars


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def test_price():
    p = pack()
    assert B.stars_price(p) == -(-p["price"] // 150), B.stars_price(p)
    B.db.set_pack_stars(p["id"], 70)
    assert B.stars_price(B.db.pack(p["id"])) == 70
    B.db.set_pack_stars(p["id"], None)


def test_pre_checkout():
    sp_id, payload, stars = invoice()
    q = FakeQuery(payload, stars)
    run(B.stars_pre_checkout(q))
    assert q.result == (True, None), q.result
    for bad in (FakeQuery(payload, stars + 1),            # wrong amount
                FakeQuery(payload, stars, user=777),      # someone else
                FakeQuery(payload[:-1] + "x", stars),     # forged nonce
                FakeQuery(payload, stars, currency="USD"),
                FakeQuery("tz:99999:abc", stars)):        # no such invoice
        run(B.stars_pre_checkout(bad))
        assert bad.result[0] is False and bad.result[1], bad.result


def test_pay_once():
    bot = FakeBot()
    sp_id, payload, stars = invoice()
    msg = FakeMsg(payload, stars, "charge-1")
    run(B.stars_paid(msg, bot))
    sp = B.db.star_payment(sp_id)
    assert sp["status"] == "paid" and sp["order_id"], dict(sp)
    o = B.db.order(sp["order_id"])
    assert (o["status"], o["paid_with"], o["user_id"]) == ("paid", "stars", USER)
    n = len(B.db.user_orders(USER, 100))
    run(B.stars_paid(FakeMsg(payload, stars, "charge-1"), bot))  # same update again
    assert len(B.db.user_orders(USER, 100)) == n, "duplicate update made a 2nd order"
    # the paid invoice can't be paid again under a new charge either
    q = FakeQuery(payload, stars)
    run(B.stars_pre_checkout(q))
    assert q.result[0] is False


def test_mismatch_is_kept_not_ordered():
    bot = FakeBot()
    sp_id, payload, stars = invoice()
    n = len(B.db.user_orders(USER, 100))
    run(B.stars_paid(FakeMsg(payload, stars - 1, "charge-bad"), bot))
    assert len(B.db.user_orders(USER, 100)) == n
    row = B.db.star_by_charge("charge-bad")
    assert row and row["status"] == "paid" and not row["order_id"]
    assert any("Mos kelmagan" in t for _, t in bot.sent)


def test_card_and_stars_not_both():
    B.db  # card checkout already settled by the bank SMS: Stars must not make an order too
    pid, amount = B.db.new_payment(USER, "buyer", "order", pack()["price"],
                                   {"pack_id": pack()["id"], "pack_title": "x", "ff_id": "123456789"},
                                   300, 3600)
    B.db.settle_payment(pid, "sms-key-1")
    sp_id, payload, stars = invoice(card_pid=pid)
    q = FakeQuery(payload, stars)
    run(B.stars_pre_checkout(q))
    assert q.result[0] is False
    run(B.stars_paid(FakeMsg(payload, stars, "charge-2"), FakeBot()))
    assert not B.db.star_payment(sp_id)["order_id"]
    # Stars first: the card amount is closed, so a later SMS settles nothing
    pid2, _ = B.db.new_payment(USER, "buyer", "order", pack()["price"],
                               {"pack_id": pack()["id"], "pack_title": "x", "ff_id": "123456789"},
                               300, 3600)
    sp_id, payload, stars = invoice(card_pid=pid2)
    run(B.stars_paid(FakeMsg(payload, stars, "charge-3"), FakeBot()))
    assert B.db.payment(pid2)["status"] == "closed"
    assert B.db.settle_payment(pid2, "sms-key-2") is None


def test_refund():
    bot = FakeBot()
    sp_id, payload, stars = invoice()
    run(B.stars_paid(FakeMsg(payload, stars, "charge-r"), bot))
    bot.refund_fails = True
    run(B.stars_refund(FakeCb(f"srf:{sp_id}"), bot))
    assert B.db.star_payment(sp_id)["status"] == "paid"  # failed refund: still refundable
    bot.refund_fails = False
    run(B.stars_refund(FakeCb(f"srf:{sp_id}"), bot))
    assert bot.refunds == [(USER, "charge-r")]
    sp = B.db.star_payment(sp_id)
    assert sp["status"] == "refunded"
    assert B.db.order(sp["order_id"])["status"] == "rejected"
    run(B.stars_refund(FakeCb(f"srf:{sp_id}"), bot))  # second press does nothing
    assert len(bot.refunds) == 1
    run(B.stars_refund(FakeCb(f"srf:{sp_id}", user=777), bot))  # not an admin
    assert len(bot.refunds) == 1


def test_no_refund_after_delivery():
    bot = FakeBot()
    sp_id, payload, stars = invoice()
    run(B.stars_paid(FakeMsg(payload, stars, "charge-d"), bot))
    B.db.set_status(B.db.star_payment(sp_id)["order_id"], "done", ("paid",))
    run(B.stars_refund(FakeCb(f"srf:{sp_id}"), bot))
    assert bot.refunds == [] and B.db.star_payment(sp_id)["status"] == "paid"


def test_history_and_backup():
    rows = B.db.user_payments(USER)
    assert any(r["kind"] == "stars" for r in rows)
    by, stars = B.db.stats_by_method(0)
    assert stars > 0
    path = B.db.backup(os.path.join(TMP, "bk"), keep=2)
    assert os.path.getsize(path) > 0


if __name__ == "__main__":
    asyncio.set_event_loop(asyncio.new_event_loop())
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("Hammasi o'tdi ✅")
