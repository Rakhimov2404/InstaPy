"""Replace the bot's price list with DEFAULT_PACKS from db.py.

Run once after updating:  venv/bin/python reset_packs.py
Past orders are kept; old packs are only hidden.
"""
import os

from dotenv import load_dotenv

from db import DB, DEFAULT_PACKS

load_dotenv()
db = DB(os.environ.get("DB_PATH", "store.db"))
db.replace_packs(DEFAULT_PACKS)
for p in db.packs():
    print(p["id"], p["title"], p["price"])
