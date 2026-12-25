"""Tests for automatic card payments. Run:  venv/bin/python test_sms_pay.py"""

import asyncio
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
os.chdir(TMP)  # no .env from the bot folder: the test sets everything itself
sys.path.insert(0, HERE)
os.environ.update(BOT_TOKEN="1:test", ADMIN_IDS="111", CARD_NUMBER="9860 0000 0000 9640",
                  SMS_AUTO="1", DB_PATH=os.path.join(TMP, "t.db"),
                  SMS_FILE=os.path.join(TMP, "sms.json"), YUPAY_KEY="")

import sms_pay  # noqa: E402

REAL = ("HUMOCARD *9640: popolnenie 1000.00 UZS; HAMKOR P2P UZCARD2HU; 26-12-03 07:10; "
        "Dostupno: 4135.00 UZS")


def sms(body, received, number="13131"):
    return {"number": number, "received": received, "body": body, "type": "inbox"}


def credit(amount, balance, t, card="9640"):
    return sms(f"HUMOCARD *{card}: popolnenie {amount:.2f} UZS; CLICK P2P U2H ER>TAS; "
               f"26-12-03 07:{t:02d}; Dostupno: {balance:.2f} UZS", f"2026-12-03 07:{t:02d}:00")


CI = [
    "Online to'lov: HAMKORMOBILE TOLOVLARI, UZ,13.12.26 19:23,karta ***7253. Miqdor:5000.00 UZS. Qoldiq:3545.23 UZS",
    "Kirim: AHDIJAH KHAMKORBAHK, UZ,15.12.26 16:14,karta ***7253. Miqdor:1148630.40 UZS. Qoldiq:1152175.63 UZS",
    "To'lov: HAMKORBANK ATB, UZ,17.12.26 12:03,karta ***7253. Miqdor:36180.00 UZS Qoldiq:1115995.63 UZS",
]


def test_two_cards():
    """Each card keeps its own verified balance, so a second card never breaks the first."""
    from db import DB
    db = DB(os.path.join(TMP, "two.db"))
    other = lambda n, bal, t: sms(
        f"Kirim: X, UZ,15.12.26 16:{t:02d},karta ***7253. Miqdor:{n:.2f} UZS. "
        f"Qoldiq:{bal:.2f} UZS", f"2026-12-15 16:{t:02d}:00", "CARDINFO")
    first = [credit(100, 1000, 1), other(100, 5000, 2)]
    for card, ns in (("9640", ""), ("7253", ":2")):
        assert sms_pay.scan(db, first, card, ns) == []  # old SMS never pay
    rows = first + [credit(200, 1200, 3), other(300, 5300, 4)]
    a = sms_pay.scan(db, rows, "9640", "")
    b = sms_pay.scan(db, rows, "7253", ":2")
    assert [(c.amount, c.trusted) for c in a] == [(200, True)]
    assert [(c.amount, c.trusted) for c in b] == [(300, True)]
    assert sms_pay.resync(db, b[0].sms.key) and sms_pay.resync(db, a[0].sms.key)


def test_cardinfo():
    s = sms_pay.parse(CI[1])
    assert (s.card, s.credit, s.balance, s.change) == ("7253", 114863040, 115217563, None), s
    assert s.source == "AHDIJAH KHAMKORBAHK"
    s = sms_pay.parse(CI[2])
    assert (s.card, s.credit, s.balance, s.change) == ("7253", None, 111599563, 3618000), s
    s = sms_pay.parse(CI[0])
    assert (s.card, s.credit, s.change) == ("7253", None, 500000), s
    # sender list, case-insensitive
    d = tempfile.mkdtemp()
    f = os.path.join(d, "f.json")
    json.dump([sms(CI[1], "2026-12-15 16:14:00", "CARDINFO"), sms("x", "a", "SPAM"),
               sms(REAL, "2026-12-03 07:10:00")], open(f, "w"))
    assert len(sms_pay.read_feed(f, "13131,cardinfo")) == 2
    assert len(sms_pay.read_feed(f, "13131")) == 1

    class Db:  # the balance walk on real Uzcard SMS: debit, credit, debit all add up
        kv = {}
        seen = set()

        def kv_get(self, k):
            return self.kv.get(k)

        def kv_set(self, k, v):
            self.kv[k] = v

        def sms_new(self, key):
            if key in self.seen:
                return False
            self.seen.add(key)
            return True

    db = Db()
    rows = [sms(CI[0], "1", "CARDINFO")]
    assert sms_pay.scan(db, rows, "7253") == []           # first scan learns the balance
    rows += [sms(CI[1], "2", "CARDINFO"), sms(CI[2], "3", "CARDINFO")]
    got = sms_pay.scan(db, rows, "7253")
    assert len(got) == 1 and got[0].trusted is False and got[0].amount == 1148630  # kopecks
    assert db.kv["sms_balance"] == 111599563, db.kv     # debit afterwards still adds up
    # whole-so'm credit that adds up is trusted
    db.kv["sms_balance"] = 111599563
    ok = sms("Kirim: X, UZ,22.12.26 07:23,karta ***7253. Miqdor:56037.00 UZS. Qoldiq:1115995.63 UZS".replace(
        "1115995.63", "1172032.63"), "4", "CARDINFO")
    got = sms_pay.scan(db, rows + [ok], "7253")
    assert len(got) == 1 and got[0].trusted and got[0].amount == 56037, got


def test_parse():
    s = sms_pay.parse(REAL)
    assert (s.card, s.credit, s.balance) == ("9640", 100000, 413500), s
    assert s.source == "HAMKOR P2P UZCARD2HU"
    s = sms_pay.parse("HUMOCARD *0169: oplata 150000.00 UZS; ZORIN 1>Toshkent sha; "
                      "26-10-05 22:36;  Dostupno: 1087.04 UZS")
    assert (s.card, s.credit, s.balance) == ("0169", None, 108704), s
    assert (s.change, s.source) == (15000000, "")
    assert sms_pay.parse("3D Code: 479440").card is None


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, reply_markup=None, **_):
        self.sent.append((chat_id, text, reply_markup))


def write_feed(rows):
    with open(os.environ["SMS_FILE"], "w") as f:
        json.dump(rows, f)


async def test_flow():
    import bot as B
    fb = FakeBot()
    pack = B.db.packs(None)[0]

    class U:
        id, username = 555, "mijoz"

    class St:
        data = {}

        async def update_data(self, **kw):
            self.data.update(kw)

    rows = [credit(1000, 4135, 10), sms("HUMOCARD *9640: oplata 135.00 UZS; X; 26-12-03 07:11; "
                                        "Dostupno: 4000.00 UZS", "2026-12-03 07:11:00")]
    write_feed(rows)
    # First scan only learns the balance: an old credit never pays a new order.
    assert sms_pay.scan(B.db, sms_pay.read_feed(B.SMS_FILE, "13131"), "9640") == []

    st = St()
    amount = await B.reserve_payment(U, st, "order", pack["price"], {
        "pack_id": pack["id"], "pack_title": pack["title"], "ff_id": "123456789",
        "player_name": None, "extra": None})
    assert pack["price"] < amount <= pack["price"] + B.PAY_TAIL_MAX
    pid = st.data["payment_id"]

    # Wrong card, other sender, fake balance: none settles the order.
    rows += [credit(amount, 4000 + amount, 12, card="0169"),
             sms(credit(amount, 4000 + amount, 13)["body"], "2026-12-03 07:13:00", "SPAM"),
             credit(amount, 999999, 14)]
    write_feed(rows)
    for c in sms_pay.scan(B.db, sms_pay.read_feed(B.SMS_FILE, "13131"), "9640"):
        await B.handle_credit(fb, c)
    assert B.db.payment(pid)["status"] == "waiting"
    assert any("sp:" in str(m[2]) for m in fb.sent), "admin gets a confirm button"

    # A 2nd fake that agrees with the 1st fake's balance must not pass either.
    rows.append(credit(amount, 999999 + amount, 15))
    write_feed(rows)
    for c in sms_pay.scan(B.db, sms_pay.read_feed(B.SMS_FILE, "13131"), "9640"):
        assert not c.trusted
    assert B.db.payment(pid)["status"] == "waiting"

    # The real one adds up from the last real balance (4000). Settles once, even if seen twice.
    rows.append(credit(amount, 4000 + amount, 16))
    write_feed(rows)
    for _ in range(2):
        for c in sms_pay.scan(B.db, sms_pay.read_feed(B.SMS_FILE, "13131"), "9640"):
            await B.handle_credit(fb, c)
    p = B.db.payment(pid)
    assert p["status"] == "matched", p["status"]
    o = B.db.order(p["ref"])
    assert (o["status"], o["price"], o["ff_id"], o["user_id"]) == ("paid", pack["price"],
                                                                   "123456789", 555)
    assert sum("To'lov qabul qilindi" in m[1] for m in fb.sent if m[0] == 555) == 1
    # The admin's button after the fact does nothing.
    assert await B.settle(fb, pid, "admin", "x") is False

    # Top-up: receipt first, then SMS; the balance is credited once with the full sum.
    st = St()
    amount2 = await B.reserve_payment(U, st, "topup", 20000, {})
    tid = B.db.create_topup(555, "mijoz", 20000, "file")
    B.db.link_payment(st.data["payment_id"], tid)
    rows.append(credit(amount2, 4000 + amount + amount2, 17))
    write_feed(rows)
    for c in sms_pay.scan(B.db, sms_pay.read_feed(B.SMS_FILE, "13131"), "9640"):
        await B.handle_credit(fb, c)
    assert B.db.topup(tid)["status"] == "approved"
    assert B.db.balance(555) == amount2
    assert B.db.approve_topup(tid) is False  # admin pressing later can't double it

    # Amounts are never reused within the window.
    seen = {amount, amount2}
    for _ in range(40):
        a = await B.reserve_payment(U, St(), "order", pack["price"], {"pack_id": pack["id"]})
        assert a not in seen
        seen.add(a)


if __name__ == "__main__":
    test_parse()
    test_two_cards()
    test_cardinfo()
    asyncio.run(test_flow())
    print("OK")
