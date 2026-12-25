"""Profit report: revenue from delivered orders minus their YuPay cost.

Usage:  venv/bin/python profit.py [usd_rate]     (default rate 12180 so'm per $)
"""

import os
import sqlite3
import sys
import time

from dotenv import load_dotenv

load_dotenv()
RATE = float(sys.argv[1]) if len(sys.argv) > 1 else 12180.0
db = sqlite3.connect(os.getenv("DB_PATH", "store.db"))
db.row_factory = sqlite3.Row

rows = db.execute(
    "SELECT o.price, o.created_at, p.yupay_price FROM orders o "
    "LEFT JOIN packs p ON p.id = o.pack_id WHERE o.status = 'done'"
).fetchall()

now = time.localtime()
day0 = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, -1))
mon0 = time.mktime((now.tm_year, now.tm_mon, 1, 0, 0, 0, 0, 0, -1))


def report(name, since):
    sel = [r for r in rows if r["created_at"] >= since]
    revenue = sum(r["price"] for r in sel)
    known = [r for r in sel if r["yupay_price"]]
    cost = sum(float(r["yupay_price"]) * RATE for r in known)
    profit = sum(r["price"] for r in known) - cost
    print(f"\n== {name} ==")
    print(f"Yetkazilgan buyurtmalar: {len(sel)}")
    print(f"Tushum:   {revenue:>12,.0f} so'm".replace(",", " "))
    print(f"Xarajat:  {cost:>12,.0f} so'm (YuPay)".replace(",", " "))
    print(f"FOYDA:    {profit:>12,.0f} so'm".replace(",", " "))
    if len(known) < len(sel):
        print(f"({len(sel) - len(known)} ta buyurtmaning tannarxi noma'lum, foydaga kiritilmadi)")


print(f"Kurs: 1$ = {RATE:,.0f} so'm".replace(",", " "))
report("Bugun", day0)
report("Shu oy", mon0)
report("Jami", 0)

bal = db.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger").fetchone()[0]
print(f"\nMijozlar balansida (sizning qarzingiz): {bal:,} so'm".replace(",", " "))
