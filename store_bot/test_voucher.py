"""Tests for promo-code (voucher) packs, e.g. Standoff 2. Run:  venv/bin/python test_voucher.py"""

import asyncio
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp()
os.chdir(TMP)
sys.path.insert(0, HERE)
os.environ.update(BOT_TOKEN="1:test", ADMIN_IDS="111", CARD_NUMBER="9860 0000 0000 9640",
                  DB_PATH=os.path.join(TMP, "t.db"), YUPAY_KEY="", YUPAY_VOUCHERS="standoff",
                  YUPAY_POLL_SECONDS="0")

import bot as B  # noqa: E402
import yupay as Y  # noqa: E402

USER = 555
CAT = {"brands": [
    {"slug": "standoff-2", "name": "Standoff 2", "category_slug": "gift-cards", "products": [
        {"name": "Gold (промокод)", "required_fields": [], "skus": [
            {"sku_id": "so-100", "sku_code": "so2-100", "name": "100 Gold", "kind": "fixed",
             "price_usd": "1.71"}]}]},
    {"slug": "steam-cards", "name": "Steam", "products": [
        {"name": "Card", "required_fields": [], "skus": [
            {"sku_id": "st-5", "sku_code": "st5", "name": "$5", "kind": "fixed",
             "price_usd": "5.20"}]}]},
    {"slug": "pubgm", "name": "PUBG Mobile", "products": [
        {"name": "UC", "required_fields": [{"key": "player_id", "required": True}], "skus": [
            {"sku_id": "pu-60", "sku_code": "pubgm-60", "name": "60 UC", "kind": "fixed",
             "price_usd": "0.90"}]}]},
]}


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))


class FakeYP:
    def __init__(self, status):
        self.status, self.placed = status, []

    async def place_order(self, moid, sku_id, price, data):
        self.placed.append((moid, sku_id, price, data))
        return {"status": "paid"}

    async def get_order(self, moid):
        return self.status


def check(cond, what):
    print(("✅ " if cond else "❌ ") + what)
    if not cond:
        sys.exit(1)


# --- import picks promo codes only for the listed brands ---
got = [(b["name"], s["sku_id"]) for b, p, s in Y.other_game_skus(CAT, "", B.YUPAY_VOUCHERS)]
check(("Standoff 2", "so-100") in got, "Standoff 2 promokodi import qilinadi")
check(("Steam", "st-5") not in got, "ro'yxatda yo'q promokod brendi (Steam) import qilinmaydi")
check(("PUBG Mobile", "pu-60") in got, "ID orqali o'yinlar avvalgidek import qilinadi")

B.db.import_sku("so-100", "100 Gold", 25000, "1.71", "standoff-2", "Standoff 2", "[]",
                Y.VOUCHER_FIELD, "100 Gold", False, "")
pack = next(p for p in B.db.packs("Standoff 2"))
check(B.is_voucher(pack) and B.pack_fields(pack) == [], "paket promokod deb taniladi, maydon yo'q")
check(B.db.hide_missing_imports({"so-100"}) == 0, "import qayta yurganda promokod paketi yashirilmaydi")

# --- the code is read only from delivery.artifact ---
check(Y.voucher_codes({"delivery": {"artifact_kind": "voucher_code",
                                    "artifact": {"code": "AB12-CD34"}}}) == ["AB12-CD34"], "code")
check(Y.voucher_codes({"delivery": {"artifact_kind": "voucher_code",
                                    "artifact": {"codes": ["A1", "B2"]}}}) == ["A1", "B2"], "codes")
check(Y.voucher_codes({"delivery": {"artifact_kind": "topup_receipt",
                                    "artifact": {"status": "completed"}}}) == [], "top-up: kod yo'q")
check(Y.voucher_codes({"delivery": None}) == [], "delivery yo'q: kod yo'q")


def new_order():
    B.db.ledger_add(USER, 100000, "test")
    return B.db.buy_with_balance(USER, "u", pack, B.VOUCHER_ID)


async def run(status):
    oid = new_order()
    B.yp, bot = FakeYP(status), FakeBot()
    B.YUPAY_POLL_MINUTES = 1
    await B._deliver(bot, oid)
    return oid, B.yp, bot


# delivered with a code -> customer gets it, order done, code saved
oid, yp, bot = asyncio.run(run({"status": "delivered", "price_usd": "1.71", "delivery": {
    "artifact_kind": "voucher_code", "artifact": {"code": "SO2-XYZ-777"}}}))
check(yp.placed[0][3] == {}, "YuPay'ga bo'sh fulfillment_data yuboriladi")
o = B.db.order(oid)
check(o["status"] == "done" and json.loads(o["codes"]) == ["SO2-XYZ-777"], "buyurtma bajarildi, kod saqlandi")
to_user = [t for c, t in bot.sent if c == USER]
check(any("SO2-XYZ-777" in t for t in to_user), "mijozga kod yuborildi")
check("SO2-XYZ-777" in B.order_ids_text(o), "admin kartasida kod ko'rinadi")

# "delivered" but no code -> NOT done, admin told, customer gets nothing
oid, yp, bot = asyncio.run(run({"status": "delivered", "delivery": None}))
o = B.db.order(oid)
check(o["status"] == "paid" and not o["codes"], "kodsiz «delivered»: buyurtma yopilmaydi")
check(not [t for c, t in bot.sent if c == USER], "kodsiz holatda mijozga hech narsa yuborilmaydi")
check(any("promokod yo'q" in t for c, t in bot.sent if c == 111), "adminga ogohlantirish ketdi")

# failed -> customer told, not done
oid, yp, bot = asyncio.run(run({"status": "failed", "failure_reason": "fulfillment_failed_refunded",
                                "refunded_usd": "1.71"}))
check(B.db.order(oid)["status"] == "paid", "muvaffaqiyatsiz: buyurtma ochiq qoladi")

print("\nHammasi o'tdi ✅")
