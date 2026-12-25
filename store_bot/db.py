"""SQLite storage for packs (price list) and orders."""

import json
import os
import random
import secrets
import sqlite3
from contextlib import contextmanager
import time
from contextlib import closing

# Example price list, seeded on first run only. Edit it from the bot with
# /setprice, /addpack and /delpack (admins only).
DEFAULT_PACKS = [
    ("110 💎", 110, 12000),
    ("341 💎", 341, 35000),
    ("572 💎 🔥 Ommabop", 572, 56000),
    ("1166 💎", 1166, 110000),
    ("2398 💎", 2398, 218000),
    ("6160 💎 👑 Eng foydali", 6160, 545000),
    ("🎟 Level Up Pass 6 LVL", 0, 5000),
    ("🎟 Level Up Pass 10 LVL", 0, 8000),
    ("🎟 Level Up Pass 15 LVL", 0, 8000),
    ("🎟 Level Up Pass 20 LVL", 0, 8000),
    ("🎟 Level Up Pass 25 LVL", 0, 8000),
    ("🎟 Level Up Pass 30 LVL", 0, 11500),
    ("📅 Haftalik (Weekly Lite)", 0, 6000),
    ("📅 Haftalik a'zolik (Weekly Membership)", 0, 23000),
    ("🗓 Oylik a'zolik (Monthly Membership)", 0, 80000),
    ("🎫 Evo Access 3 kun", 0, 7000),
    ("🎫 Evo Access 7 kun", 0, 12000),
    ("🎫 Evo Access 30 kun", 0, 34000),
]

STATUS_LABELS = {
    "pending": "⏳ To'lov tekshirilmoqda",
    "paid": "✅ To'lov tasdiqlandi, almaz yuborilmoqda",
    "done": "🎁 Yetkazildi",
    "rejected": "❌ Rad etildi",
}

TOPUP_LABELS = {
    "pending": "⏳ Tekshirilmoqda",
    "approved": "✅ Hisobga tushdi",
    "rejected": "❌ Rad etildi",
}


class DB:
    def __init__(self, path: str):
        self.path = path
        with closing(self._conn()) as c, c:
            c.execute("PRAGMA journal_mode = WAL")
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS packs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    diamonds INTEGER NOT NULL DEFAULT 0,
                    price INTEGER NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_seen INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    amount INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    ref INTEGER,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ledger_user ON ledger(user_id);
                CREATE TABLE IF NOT EXISTS topups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    amount INTEGER NOT NULL,
                    receipt_file_id TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    pack_id INTEGER NOT NULL,
                    pack_title TEXT NOT NULL,
                    price INTEGER NOT NULL,
                    ff_id TEXT NOT NULL,
                    receipt_file_id TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            # Columns added later: link packs to YuPay SKUs, track auto-delivery.
            for table, col, decl in [
                ("packs", "yupay_sku_id", "TEXT"),
                ("packs", "yupay_price", "TEXT"),
                ("packs", "yupay_brand", "TEXT"),
                ("packs", "yupay_field", "TEXT"),
                ("packs", "yupay_name", "TEXT"),
                ("packs", "game", "TEXT"),        # NULL = Free Fire (the original packs)
                ("packs", "fields", "TEXT"),      # JSON [[key, label], ...] the order needs
                ("orders", "extra", "TEXT"),      # JSON fulfillment data for multi-field games
                ("packs", "img", "TEXT"),         # game picture URL from the YuPay catalog
                ("packs", "product", "TEXT"),     # YuPay product name, e.g. "UC" or "Packs"
                ("packs", "hero", "TEXT"),        # wide game picture for the game page
                ("packs", "sku_img", "TEXT"),     # picture of this pack
                ("orders", "yupay_state", "TEXT"),
                ("orders", "yupay_attempt", "INTEGER NOT NULL DEFAULT 0"),
                ("orders", "player_name", "TEXT"),
                ("orders", "paid_with", "TEXT NOT NULL DEFAULT 'card'"),
                ("orders", "codes", "TEXT"),      # JSON list: promo codes YuPay delivered
            ]:
                cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
                if col not in cols:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            # Automatic card payments: each card payment gets a unique amount; a bank SMS
            # with that amount confirms it (sms_pay.py).
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    kind TEXT NOT NULL,              -- 'order' or 'topup'
                    amount INTEGER NOT NULL,         -- exact sum the customer must send
                    base INTEGER NOT NULL,           -- price or top-up before the unique tail
                    payload TEXT,                    -- JSON: pack_id, ff_id, player_name, extra
                    status TEXT NOT NULL DEFAULT 'waiting',  -- waiting / matched / closed
                    ref INTEGER,                     -- order or top-up created for it
                    sms_key TEXT,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS payments_amount ON payments(amount, status);
                CREATE TABLE IF NOT EXISTS sms_seen (
                    key TEXT PRIMARY KEY,
                    seen_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS kv (
                    k TEXT PRIMARY KEY,
                    v TEXT
                );
                """
            )
            # Telegram Stars (XTR): one row per invoice. charge_id is UNIQUE, so one Telegram
            # payment can never create two orders, however often its update is delivered.
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS star_payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    pack_id INTEGER NOT NULL,
                    pack_title TEXT NOT NULL,
                    price INTEGER NOT NULL,          -- so'm price of the pack at invoice time
                    stars INTEGER NOT NULL,          -- amount the invoice asks, in Stars
                    ff_id TEXT NOT NULL,
                    player_name TEXT,
                    extra TEXT,
                    nonce TEXT NOT NULL,             -- random part of the invoice payload
                    status TEXT NOT NULL DEFAULT 'invoiced',
                        -- invoiced / paid / refunding / refunded
                    charge_id TEXT UNIQUE,           -- telegram_payment_charge_id
                    order_id INTEGER,
                    card_payment_id INTEGER,         -- the card checkout shown alongside it
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS star_payments_order ON star_payments(order_id);
                """
            )
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS click_payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    pack_id INTEGER NOT NULL,
                    pack_title TEXT NOT NULL,
                    price INTEGER NOT NULL,          -- so'm the invoice asks
                    ff_id TEXT NOT NULL,
                    player_name TEXT,
                    extra TEXT,
                    nonce TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'invoiced',
                        -- invoiced / paid / expired / orphan
                    charge_id TEXT UNIQUE,           -- telegram_payment_charge_id
                    provider_charge_id TEXT,         -- Click's own payment id, for refunds
                    order_id INTEGER,
                    card_payment_id INTEGER,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            if "topup_id" not in [r[1] for r in c.execute("PRAGMA table_info(click_payments)")]:
                c.execute("ALTER TABLE click_payments ADD COLUMN topup_id INTEGER")
            if "stars" not in [r[1] for r in c.execute("PRAGMA table_info(packs)")]:
                c.execute("ALTER TABLE packs ADD COLUMN stars INTEGER")  # manual Stars price
            c.execute("CREATE INDEX IF NOT EXISTS packs_game ON packs(active, game)")
            c.execute("CREATE INDEX IF NOT EXISTS packs_sku ON packs(yupay_sku_id)")
            if c.execute("SELECT COUNT(*) FROM packs").fetchone()[0] == 0:
                c.executemany(
                    "INSERT INTO packs (title, diamonds, price) VALUES (?, ?, ?)",
                    DEFAULT_PACKS,
                )

    def _conn(self) -> sqlite3.Connection:
        if getattr(self, "_shared", None) is not None:
            return self._shared
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous = NORMAL")  # with WAL: safe and much faster on phones
        return conn

    @contextmanager
    def batch(self):
        """Run many writes in ONE transaction (one disk sync instead of thousands)."""
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        self._shared = _Shared(conn)
        try:
            yield
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._shared = None
            conn.close()

    # ---- users (for broadcasts) ----
    def touch_user(self, user_id: int, username) -> None:
        with closing(self._conn()) as c, c:
            c.execute(
                "INSERT INTO users (id, username, first_seen) VALUES (?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET username = excluded.username",
                (user_id, username, int(time.time())),
            )

    def username(self, user_id: int):
        with closing(self._conn()) as c:
            row = c.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
            return row[0] if row else None

    def user_ids(self):
        with closing(self._conn()) as c:
            return [r[0] for r in c.execute("SELECT id FROM users")]

    def user_count(self) -> int:
        with closing(self._conn()) as c:
            return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    # ---- packs ----
    def packs(self, game: str | None = "*"):
        """Active packs. game="*": all; None: Free Fire only; "PUBG Mobile": that game."""
        with closing(self._conn()) as c:
            if game == "*":
                return c.execute("SELECT * FROM packs WHERE active = 1 ORDER BY id").fetchall()
            if game is None:
                return c.execute("SELECT * FROM packs WHERE active = 1 AND game IS NULL "
                                 "ORDER BY id").fetchall()
            return c.execute("SELECT * FROM packs WHERE active = 1 AND game = ? "
                             "ORDER BY price, id", (game,)).fetchall()

    def game_images(self, col: str = "img") -> dict:
        """{game name: picture URL} ("" = Free Fire). col: img (logo) or hero."""
        assert col in ("img", "hero")
        with closing(self._conn()) as c:
            return {r[0] or "": r[1] for r in c.execute(
                f"SELECT game, MAX({col}) FROM packs WHERE active = 1 AND {col} IS NOT NULL "
                f"AND {col} != '' GROUP BY game")}

    def set_game_hero(self, game, url: str) -> None:
        with closing(self._conn()) as c, c:
            if game is None:
                c.execute("UPDATE packs SET hero = ? WHERE game IS NULL", (url,))
            else:
                c.execute("UPDATE packs SET hero = ? WHERE game = ?", (url, game))

    def set_sku_image(self, sku_id, url: str) -> None:
        with closing(self._conn()) as c, c:
            c.execute("UPDATE packs SET sku_img = ? WHERE yupay_sku_id = ?", (url, sku_id))

    def set_game_image(self, game, url: str) -> None:
        """Picture for one game (None = Free Fire packs)."""
        with closing(self._conn()) as c, c:
            if game is None:
                c.execute("UPDATE packs SET img = ? WHERE game IS NULL", (url,))
            else:
                c.execute("UPDATE packs SET img = ? WHERE game = ?", (url, game))

    def games(self) -> list[str]:
        with closing(self._conn()) as c:
            return [r[0] for r in c.execute(
                "SELECT game FROM packs WHERE active = 1 AND game IS NOT NULL "
                "GROUP BY game ORDER BY MIN(id)")]

    def import_sku(self, sku_id, title, price, cost, brand, game, fields_json, field,
                   sku_name, reprice: bool, product: str = "") -> str:
        """Insert or refresh a pack imported from YuPay. Returns 'new', 'repriced' or 'kept'.

        An existing pack keeps the admin's price unless reprice is set.
        """
        with closing(self._conn()) as c, c:
            row = c.execute("SELECT id FROM packs WHERE yupay_sku_id = ? AND game IS NOT NULL",
                            (sku_id,)).fetchone()
            if row is None:
                c.execute(
                    "INSERT INTO packs (title, diamonds, price, active, yupay_sku_id, yupay_price, "
                    "yupay_brand, yupay_field, yupay_name, game, fields, product) "
                    "VALUES (?, 0, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (title, price, sku_id, cost, brand, field, sku_name, game, fields_json, product))
                return "new"
            c.execute(
                "UPDATE packs SET yupay_price = ?, yupay_brand = ?, yupay_field = ?, "
                "yupay_name = ?, game = ?, fields = ?, product = ?, title = ?, active = 1"
                + (", price = ?" if reprice else "") + " WHERE id = ?",
                (cost, brand, field, sku_name, game, fields_json, product, title,
                 *((price,) if reprice else ()), row[0]))
            return "repriced" if reprice else "kept"

    def hide_missing_imports(self, seen_sku_ids) -> int:
        """Hide imported packs whose SKU is no longer in the YuPay catalog."""
        seen = list(seen_sku_ids)
        marks = ",".join("?" * len(seen)) or "''"
        with closing(self._conn()) as c, c:
            return c.execute(
                f"UPDATE packs SET active = 0 WHERE game IS NOT NULL AND active = 1 "
                f"AND yupay_sku_id NOT IN ({marks})", seen).rowcount

    def pack(self, pack_id: int):
        with closing(self._conn()) as c:
            return c.execute(
                "SELECT * FROM packs WHERE id = ? AND active = 1", (pack_id,)
            ).fetchone()

    def any_pack(self, pack_id: int):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM packs WHERE id = ?", (pack_id,)).fetchone()

    def set_price(self, pack_id: int, price: int) -> bool:
        with closing(self._conn()) as c, c:
            cur = c.execute(
                "UPDATE packs SET price = ? WHERE id = ? AND active = 1",
                (price, pack_id),
            )
            return cur.rowcount > 0

    def add_pack(self, title: str, diamonds: int, price: int) -> int:
        with closing(self._conn()) as c, c:
            cur = c.execute(
                "INSERT INTO packs (title, diamonds, price) VALUES (?, ?, ?)",
                (title, diamonds, price),
            )
            return cur.lastrowid

    def add_game_pack(self, game: str, title: str, price: int, field_label: str) -> int:
        """A pack for a game YuPay does not sell: the admin delivers it by hand.

        The customer is asked for one field (player ID by default).
        """
        fields = json.dumps([["player_id", field_label]], ensure_ascii=False)
        with closing(self._conn()) as c, c:
            cur = c.execute(
                "INSERT INTO packs (title, diamonds, price, active, game, fields, yupay_field) "
                "VALUES (?, 0, ?, 1, ?, ?, 'player_id')",
                (title, price, game, fields),
            )
            return cur.lastrowid

    def replace_packs(self, packs) -> None:
        """Hide every current pack and insert `packs` (title, diamonds, price)."""
        with closing(self._conn()) as c, c:
            c.execute("UPDATE packs SET active = 0")
            c.executemany(
                "INSERT INTO packs (title, diamonds, price) VALUES (?, ?, ?)", packs
            )

    def link_pack(self, pack_id: int, sku_id, price, brand, field, name) -> bool:
        with closing(self._conn()) as c, c:
            cur = c.execute(
                "UPDATE packs SET yupay_sku_id = ?, yupay_price = ?, yupay_brand = ?, "
                "yupay_field = ?, yupay_name = ? WHERE id = ?",
                (sku_id, price, brand, field, name, pack_id),
            )
            return cur.rowcount > 0

    def delete_pack(self, pack_id: int) -> bool:
        with closing(self._conn()) as c, c:
            cur = c.execute(
                "UPDATE packs SET active = 0 WHERE id = ? AND active = 1", (pack_id,)
            )
            return cur.rowcount > 0

    # ---- orders ----
    def create_order(self, user_id, username, pack, ff_id, receipt_file_id,
                     player_name=None, extra=None) -> int:
        now = int(time.time())
        with closing(self._conn()) as c, c:
            cur = c.execute(
                """INSERT INTO orders (user_id, username, pack_id, pack_title, price,
                       ff_id, receipt_file_id, status, created_at, updated_at, player_name, extra)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)""",
                (user_id, username, pack["id"], pack["title"], pack["price"],
                 ff_id, receipt_file_id, now, now, player_name, extra),
            )
            return cur.lastrowid

    def order(self, order_id: int):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()

    def set_status(self, order_id: int, new: str, expected: tuple) -> bool:
        """Change status only if the order is currently in one of `expected`.

        Guards against two admins pressing buttons on the same order.
        """
        marks = ",".join("?" * len(expected))
        with closing(self._conn()) as c, c:
            cur = c.execute(
                f"UPDATE orders SET status = ?, updated_at = ? "
                f"WHERE id = ? AND status IN ({marks})",
                (new, int(time.time()), order_id, *expected),
            )
            return cur.rowcount > 0

    def set_yupay(self, order_id: int, state, attempt: int | None = None) -> None:
        with closing(self._conn()) as c, c:
            if attempt is None:
                c.execute("UPDATE orders SET yupay_state = ? WHERE id = ?", (state, order_id))
            else:
                c.execute("UPDATE orders SET yupay_state = ?, yupay_attempt = ? WHERE id = ?",
                          (state, attempt, order_id))

    def done_orders_with_cost(self, since: int = 0):
        """Delivered orders with their pack's YuPay cost (NULL for hand-delivered packs)."""
        with closing(self._conn()) as c:
            return c.execute(
                "SELECT o.price, p.yupay_price, p.game FROM orders o "
                "LEFT JOIN packs p ON p.id = o.pack_id "
                "WHERE o.status = 'done' AND o.created_at >= ?", (since,)).fetchall()

    def set_codes(self, order_id: int, codes: list[str]) -> None:
        with closing(self._conn()) as c, c:
            c.execute("UPDATE orders SET codes = ? WHERE id = ?",
                      (json.dumps(codes, ensure_ascii=False), order_id))

    def yupay_inflight(self):
        with closing(self._conn()) as c:
            return c.execute(
                "SELECT * FROM orders WHERE yupay_state IN ('sent', 'sending') AND status = 'paid'"
            ).fetchall()

    def user_orders(self, user_id: int, limit: int = 10):
        with closing(self._conn()) as c:
            return c.execute(
                "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()

    # ---- balance (ledger: every movement is a signed row; balance = sum) ----
    def balance(self, user_id: int) -> int:
        with closing(self._conn()) as c:
            return c.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE user_id = ?",
                             (user_id,)).fetchone()[0]

    def ledger_add(self, user_id: int, amount: int, kind: str, ref=None) -> int:
        with closing(self._conn()) as c, c:
            c.execute("INSERT INTO ledger (user_id, amount, kind, ref, created_at) "
                      "VALUES (?, ?, ?, ?, ?)", (user_id, amount, kind, ref, int(time.time())))
            return c.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE user_id = ?",
                             (user_id,)).fetchone()[0]

    def user_ledger(self, user_id: int, limit: int = 10):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM ledger WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                             (user_id, limit)).fetchall()

    def total_balances(self) -> int:
        with closing(self._conn()) as c:
            return c.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger").fetchone()[0]

    def buy_with_balance(self, user_id, username, pack, ff_id, player_name=None, extra=None):
        """Atomically charge the balance and create a paid order. None if too little."""
        now = int(time.time())
        conn = self._conn()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            bal = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE user_id = ?",
                               (user_id,)).fetchone()[0]
            if bal < pack["price"]:
                conn.execute("ROLLBACK")
                return None
            cur = conn.execute(
                """INSERT INTO orders (user_id, username, pack_id, pack_title, price, ff_id,
                       receipt_file_id, status, created_at, updated_at, player_name, paid_with,
                       extra)
                   VALUES (?, ?, ?, ?, ?, ?, NULL, 'paid', ?, ?, ?, 'balance', ?)""",
                (user_id, username, pack["id"], pack["title"], pack["price"], ff_id,
                 now, now, player_name, extra))
            order_id = cur.lastrowid
            conn.execute("INSERT INTO ledger (user_id, amount, kind, ref, created_at) "
                         "VALUES (?, ?, 'order', ?, ?)", (user_id, -pack["price"], order_id, now))
            conn.execute("COMMIT")
            return order_id
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def refund_order(self, order_id: int) -> bool:
        """Cancel a paid order and return its price to the buyer's balance (once)."""
        now = int(time.time())
        conn = self._conn()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not o or o["status"] != "paid":
                conn.execute("ROLLBACK")
                return False
            conn.execute("UPDATE orders SET status = 'rejected', updated_at = ? WHERE id = ?",
                         (now, order_id))
            conn.execute("INSERT INTO ledger (user_id, amount, kind, ref, created_at) "
                         "VALUES (?, ?, 'refund', ?, ?)", (o["user_id"], o["price"], order_id, now))
            conn.execute("COMMIT")
            return True
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    # ---- top-ups ----
    def create_topup(self, user_id, username, amount, receipt_file_id) -> int:
        now = int(time.time())
        with closing(self._conn()) as c, c:
            return c.execute(
                "INSERT INTO topups (user_id, username, amount, receipt_file_id, status, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, 'pending', ?, ?)",
                (user_id, username, amount, receipt_file_id, now, now)).lastrowid

    def topup(self, topup_id: int):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM topups WHERE id = ?", (topup_id,)).fetchone()

    def user_topups(self, user_id: int, limit: int = 5):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM topups WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                             (user_id, limit)).fetchall()

    def approve_topup(self, topup_id: int, amount: int | None = None) -> bool:
        """pending -> approved and credit the balance, atomically and only once."""
        now = int(time.time())
        conn = self._conn()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            t = conn.execute("SELECT * FROM topups WHERE id = ?", (topup_id,)).fetchone()
            if not t or t["status"] != "pending":
                conn.execute("ROLLBACK")
                return False
            amt = amount if amount is not None else t["amount"]
            conn.execute("UPDATE topups SET status = 'approved', amount = ?, updated_at = ? "
                         "WHERE id = ?", (amt, now, topup_id))
            conn.execute("INSERT INTO ledger (user_id, amount, kind, ref, created_at) "
                         "VALUES (?, ?, 'topup', ?, ?)", (t["user_id"], amt, topup_id, now))
            conn.execute("COMMIT")
            return True
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def reject_topup(self, topup_id: int) -> bool:
        with closing(self._conn()) as c, c:
            return c.execute("UPDATE topups SET status = 'rejected', updated_at = ? "
                             "WHERE id = ? AND status = 'pending'",
                             (int(time.time()), topup_id)).rowcount > 0

    def open_topups(self):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM topups WHERE status = 'pending' ORDER BY id").fetchall()

    def open_orders(self):
        with closing(self._conn()) as c:
            return c.execute(
                "SELECT * FROM orders WHERE status IN ('pending', 'paid') ORDER BY id"
            ).fetchall()

    # ---- automatic card payments (bank SMS) ----
    def new_payment(self, user_id, username, kind: str, base: int, payload: dict,
                    tail_max: int, unique_for: int) -> tuple[int, int]:
        """Reserve an amount `base + tail` that no payment of the last `unique_for`
        seconds uses, so one SMS amount can only ever mean one payment."""
        now = int(time.time())
        conn = self._conn()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            used = {r[0] for r in conn.execute(
                "SELECT amount FROM payments WHERE created_at >= ?", (now - unique_for,))}
            free = [t for t in range(1, tail_max + 1) if base + t not in used]
            if not free:
                conn.execute("ROLLBACK")
                raise RuntimeError("no free payment amount")
            amount = base + random.choice(free[:max(50, len(free) // 4)])
            pid = conn.execute(
                "INSERT INTO payments (user_id, username, kind, amount, base, payload, "
                "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'waiting', ?, ?)",
                (user_id, username, kind, amount, base, json.dumps(payload, ensure_ascii=False),
                 now, now)).lastrowid
            conn.execute("COMMIT")
            return pid, amount
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def payment(self, pid: int):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM payments WHERE id = ?", (pid,)).fetchone()

    def waiting_payment(self, amount: int, since: int):
        with closing(self._conn()) as c:
            return c.execute(
                "SELECT * FROM payments WHERE amount = ? AND status = 'waiting' "
                "AND created_at >= ? ORDER BY id DESC LIMIT 1", (amount, since)).fetchone()

    def link_payment(self, pid: int, ref: int) -> None:
        """The customer also sent a receipt: remember the order/top-up it created."""
        with closing(self._conn()) as c, c:
            c.execute("UPDATE payments SET ref = ?, updated_at = ? WHERE id = ? "
                      "AND status = 'waiting'", (ref, int(time.time()), pid))

    def settle_payment(self, pid: int, sms_key: str):
        """Money for payment `pid` arrived: mark the order paid / credit the top-up.

        Atomic and once only. Returns None if the payment was already settled, else
        {"kind", "ref", "changed"}; changed=False means an admin had already done it."""
        now = int(time.time())
        conn = self._conn()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            p = conn.execute("SELECT * FROM payments WHERE id = ?", (pid,)).fetchone()
            if not p or p["status"] != "waiting":
                conn.execute("ROLLBACK")
                return None
            data = json.loads(p["payload"] or "{}")
            ref, changed = p["ref"], True
            if p["kind"] == "order":
                if ref:
                    changed = conn.execute(
                        "UPDATE orders SET status = 'paid', updated_at = ? WHERE id = ? "
                        "AND status IN ('pending', 'rejected')", (now, ref)).rowcount > 0
                else:
                    ref = conn.execute(
                        """INSERT INTO orders (user_id, username, pack_id, pack_title, price,
                               ff_id, receipt_file_id, status, created_at, updated_at,
                               player_name, extra, paid_with)
                           VALUES (?, ?, ?, ?, ?, ?, NULL, 'paid', ?, ?, ?, ?, 'card')""",
                        (p["user_id"], p["username"], data["pack_id"], data["pack_title"],
                         p["base"], data["ff_id"], now, now, data.get("player_name"),
                         data.get("extra"))).lastrowid
            else:
                if ref:
                    t = conn.execute("SELECT status FROM topups WHERE id = ?", (ref,)).fetchone()
                    changed = bool(t) and t["status"] in ("pending", "rejected")
                    if changed:
                        conn.execute("UPDATE topups SET status = 'approved', amount = ?, "
                                     "updated_at = ? WHERE id = ?", (p["amount"], now, ref))
                else:
                    ref = conn.execute(
                        "INSERT INTO topups (user_id, username, amount, receipt_file_id, status, "
                        "created_at, updated_at) VALUES (?, ?, ?, NULL, 'approved', ?, ?)",
                        (p["user_id"], p["username"], p["amount"], now, now)).lastrowid
                if changed:
                    conn.execute("INSERT INTO ledger (user_id, amount, kind, ref, created_at) "
                                 "VALUES (?, ?, 'topup', ?, ?)",
                                 (p["user_id"], p["amount"], ref, now))
            conn.execute("UPDATE payments SET status = 'matched', ref = ?, sms_key = ?, "
                         "updated_at = ? WHERE id = ?", (ref, sms_key, now, pid))
            conn.execute("COMMIT")
            return {"kind": p["kind"], "ref": ref, "changed": changed}
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def sms_new(self, key: str) -> bool:
        """Record an SMS as handled. False if it was handled before."""
        with closing(self._conn()) as c, c:
            return c.execute("INSERT OR IGNORE INTO sms_seen (key, seen_at) VALUES (?, ?)",
                             (key, int(time.time()))).rowcount > 0

    def kv_get(self, k: str, default=None):
        with closing(self._conn()) as c:
            r = c.execute("SELECT v FROM kv WHERE k = ?", (k,)).fetchone()
            return r[0] if r else default

    def kv_set(self, k: str, v) -> None:
        with closing(self._conn()) as c, c:
            c.execute("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = "
                      "excluded.v", (k, None if v is None else str(v)))

    # ---- Telegram Stars ----
    def new_star_invoice(self, user_id, username, pack, stars: int, ff_id, player_name=None,
                         extra=None, card_payment_id=None) -> tuple[int, str]:
        now, nonce = int(time.time()), secrets.token_hex(8)
        with closing(self._conn()) as c, c:
            cur = c.execute(
                """INSERT INTO star_payments (user_id, username, pack_id, pack_title, price,
                       stars, ff_id, player_name, extra, nonce, card_payment_id, created_at,
                       updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, username, pack["id"], pack["title"], pack["price"], stars, ff_id,
                 player_name, extra, nonce, card_payment_id, now, now))
            return cur.lastrowid, nonce

    def star_payment(self, sp_id: int):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM star_payments WHERE id = ?", (sp_id,)).fetchone()

    def star_by_order(self, order_id: int):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM star_payments WHERE order_id = ?",
                             (order_id,)).fetchone()

    def settle_star_payment(self, sp_id: int, nonce: str, user_id: int, stars: int,
                            charge_id: str):
        """Turn a paid invoice into a paid order, once. Returns (order_id, new) or None.

        None: the payment does not match its invoice (wrong user, amount or payload) —
        the caller tells an admin, who refunds it. (existing_order_id, False): Telegram
        sent the same payment again.
        """
        now = int(time.time())
        conn = self._conn()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            dup = conn.execute("SELECT order_id FROM star_payments WHERE charge_id = ?",
                               (charge_id,)).fetchone()
            if dup:
                conn.execute("ROLLBACK")
                return dup[0], False
            sp = conn.execute("SELECT * FROM star_payments WHERE id = ?", (sp_id,)).fetchone()
            if (not sp or sp["status"] != "invoiced" or sp["nonce"] != nonce
                    or sp["user_id"] != user_id or sp["stars"] != stars):
                conn.execute("ROLLBACK")
                return None
            if sp["card_payment_id"]:
                # The same checkout must not be paid twice: card first means no Stars order,
                # Stars first closes the card amount so a later bank SMS settles nothing.
                cp = conn.execute("SELECT status FROM payments WHERE id = ?",
                                  (sp["card_payment_id"],)).fetchone()
                if cp and cp["status"] == "matched":
                    conn.execute("ROLLBACK")
                    return None
                conn.execute("UPDATE payments SET status = 'closed', updated_at = ? "
                             "WHERE id = ? AND status = 'waiting'", (now, sp["card_payment_id"]))
            cur = conn.execute(
                """INSERT INTO orders (user_id, username, pack_id, pack_title, price, ff_id,
                       receipt_file_id, status, created_at, updated_at, player_name, paid_with,
                       extra)
                   VALUES (?, ?, ?, ?, ?, ?, NULL, 'paid', ?, ?, ?, 'stars', ?)""",
                (sp["user_id"], sp["username"], sp["pack_id"], sp["pack_title"], sp["price"],
                 sp["ff_id"], now, now, sp["player_name"], sp["extra"]))
            order_id = cur.lastrowid
            conn.execute("UPDATE star_payments SET status = 'paid', charge_id = ?, order_id = ?, "
                         "updated_at = ? WHERE id = ?", (charge_id, order_id, now, sp_id))
            # Other open invoices for the same checkout can no longer be paid.
            conn.execute("UPDATE star_payments SET status = 'expired', updated_at = ? "
                         "WHERE user_id = ? AND status = 'invoiced' AND pack_id = ? AND ff_id = ?",
                         (now, sp["user_id"], sp["pack_id"], sp["ff_id"]))
            conn.execute("UPDATE click_payments SET status = 'expired', updated_at = ? "
                         "WHERE user_id = ? AND status = 'invoiced' AND pack_id = ? AND ff_id = ?",
                         (now, sp["user_id"], sp["pack_id"], sp["ff_id"]))
            conn.execute("COMMIT")
            return order_id, True
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def log_orphan_star_payment(self, user_id, username, stars: int, charge_id: str,
                                payload: str) -> bool:
        """Record a Stars payment that matched no invoice, so it is never lost. False if
        this charge was already recorded."""
        now = int(time.time())
        with closing(self._conn()) as c, c:
            cur = c.execute(
                """INSERT OR IGNORE INTO star_payments (user_id, username, pack_id, pack_title,
                       price, stars, ff_id, nonce, status, charge_id, created_at, updated_at)
                   VALUES (?, ?, 0, ?, 0, ?, '', '', 'paid', ?, ?, ?)""",
                (user_id, username, "Mos kelmagan to'lov: " + payload[:60], stars, charge_id,
                 now, now))
            return cur.rowcount > 0

    def star_by_charge(self, charge_id: str):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM star_payments WHERE charge_id = ?",
                             (charge_id,)).fetchone()

    def star_refund_begin(self, sp_id: int) -> bool:
        """paid -> refunding, only if its order was not delivered. One refund at a time."""
        with closing(self._conn()) as c, c:
            row = c.execute("SELECT s.status, o.status AS ostatus FROM star_payments s "
                            "LEFT JOIN orders o ON o.id = s.order_id WHERE s.id = ?",
                            (sp_id,)).fetchone()
            if not row or row["status"] != "paid" or row["ostatus"] == "done":
                return False
            return c.execute("UPDATE star_payments SET status = 'refunding', updated_at = ? "
                             "WHERE id = ? AND status = 'paid'",
                             (int(time.time()), sp_id)).rowcount > 0

    def star_refund_end(self, sp_id: int, ok: bool) -> None:
        now = int(time.time())
        with closing(self._conn()) as c, c:
            c.execute("UPDATE star_payments SET status = ?, updated_at = ? WHERE id = ?",
                      ("refunded" if ok else "paid", now, sp_id))
            if ok:
                c.execute("UPDATE orders SET status = 'rejected', updated_at = ? WHERE id = "
                          "(SELECT order_id FROM star_payments WHERE id = ?) AND status != 'done'",
                          (now, sp_id))

    def star_history(self, limit: int = 15):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM star_payments WHERE status != 'invoiced' "
                             "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def set_pack_stars(self, pack_id: int, stars: int | None) -> bool:
        with closing(self._conn()) as c, c:
            return c.execute("UPDATE packs SET stars = ? WHERE id = ?",
                             (stars, pack_id)).rowcount > 0

    def new_click_invoice(self, user_id, username, pack, ff_id, player_name=None,
                          extra=None, card_payment_id=None) -> int:
        now, nonce = int(time.time()), secrets.token_hex(8)
        with closing(self._conn()) as c, c:
            return c.execute(
                """INSERT INTO click_payments (user_id, username, pack_id, pack_title, price,
                       ff_id, player_name, extra, nonce, card_payment_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, username, pack["id"], pack["title"], pack["price"], ff_id,
                 player_name, extra, nonce, card_payment_id, now, now)).lastrowid

    def click_payment(self, cp_id: int):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM click_payments WHERE id = ?", (cp_id,)).fetchone()

    def click_by_order(self, order_id: int):
        with closing(self._conn()) as c:
            return c.execute("SELECT * FROM click_payments WHERE order_id = ?",
                             (order_id,)).fetchone()

    def settle_click_payment(self, cp_id: int, nonce: str, user_id: int, price: int,
                             charge_id: str, provider_charge_id: str):
        """Same contract as settle_star_payment: (order_id, new) or None on a mismatch.

        pack_id 0 is a balance top-up: the id returned is then the top-up's."""
        now = int(time.time())
        conn = self._conn()
        conn.isolation_level = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            dup = conn.execute("SELECT COALESCE(order_id, topup_id) FROM click_payments "
                               "WHERE charge_id = ?",
                               (charge_id,)).fetchone()
            if dup:
                conn.execute("ROLLBACK")
                return dup[0], False
            cp = conn.execute("SELECT * FROM click_payments WHERE id = ?", (cp_id,)).fetchone()
            if (not cp or cp["status"] != "invoiced" or cp["nonce"] != nonce
                    or cp["user_id"] != user_id or cp["price"] != price):
                conn.execute("ROLLBACK")
                return None
            if cp["card_payment_id"]:
                card = conn.execute("SELECT status FROM payments WHERE id = ?",
                                    (cp["card_payment_id"],)).fetchone()
                if card and card["status"] == "matched":
                    conn.execute("ROLLBACK")
                    return None
                conn.execute("UPDATE payments SET status = 'closed', updated_at = ? "
                             "WHERE id = ? AND status = 'waiting'", (now, cp["card_payment_id"]))
            order_id = topup_id = None
            if cp["pack_id"]:
                order_id = conn.execute(
                    """INSERT INTO orders (user_id, username, pack_id, pack_title, price, ff_id,
                           receipt_file_id, status, created_at, updated_at, player_name, paid_with,
                           extra)
                       VALUES (?, ?, ?, ?, ?, ?, NULL, 'paid', ?, ?, ?, 'click', ?)""",
                    (cp["user_id"], cp["username"], cp["pack_id"], cp["pack_title"], cp["price"],
                     cp["ff_id"], now, now, cp["player_name"], cp["extra"])).lastrowid
            else:
                topup_id = conn.execute(
                    "INSERT INTO topups (user_id, username, amount, receipt_file_id, status, "
                    "created_at, updated_at) VALUES (?, ?, ?, NULL, 'approved', ?, ?)",
                    (cp["user_id"], cp["username"], cp["price"], now, now)).lastrowid
                conn.execute("INSERT INTO ledger (user_id, amount, kind, ref, created_at) "
                             "VALUES (?, ?, 'topup', ?, ?)",
                             (cp["user_id"], cp["price"], topup_id, now))
            conn.execute("UPDATE click_payments SET status = 'paid', charge_id = ?, "
                         "provider_charge_id = ?, order_id = ?, topup_id = ?, updated_at = ? "
                         "WHERE id = ?",
                         (charge_id, provider_charge_id, order_id, topup_id, now, cp_id))
            for table in ("click_payments", "star_payments"):
                conn.execute(f"UPDATE {table} SET status = 'expired', updated_at = ? "
                             "WHERE user_id = ? AND status = 'invoiced' AND pack_id = ? "
                             "AND ff_id = ?", (now, cp["user_id"], cp["pack_id"], cp["ff_id"]))
            conn.execute("COMMIT")
            return order_id or topup_id, True
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def log_orphan_click_payment(self, user_id, username, price: int, charge_id: str,
                                 provider_charge_id: str, payload: str) -> None:
        now = int(time.time())
        with closing(self._conn()) as c, c:
            c.execute(
                """INSERT OR IGNORE INTO click_payments (user_id, username, pack_id, pack_title,
                       price, ff_id, nonce, status, charge_id, provider_charge_id, created_at,
                       updated_at)
                   VALUES (?, ?, 0, ?, ?, '', '', 'orphan', ?, ?, ?, ?)""",
                (user_id, username, "Mos kelmagan to'lov: " + payload[:60], price, charge_id,
                 provider_charge_id, now, now))

    def user_payments(self, user_id: int, limit: int = 15):
        """Card, balance and Stars payments of one customer, newest first."""
        with closing(self._conn()) as c:
            return c.execute(
                """SELECT * FROM (
                     SELECT 'order' AS kind, id, pack_title AS title, price AS amount,
                            paid_with AS method, status, created_at FROM orders
                       WHERE user_id = ? AND paid_with != 'stars'
                     UNION ALL
                     SELECT 'topup', id, 'Balansni to''ldirish', amount,
                            CASE WHEN id IN (SELECT topup_id FROM click_payments
                                             WHERE topup_id IS NOT NULL)
                                 THEN 'click' ELSE 'card' END, status,
                            created_at FROM topups WHERE user_id = ?
                     UNION ALL
                     SELECT 'stars', order_id, pack_title, stars, 'stars', status, created_at
                       FROM star_payments WHERE user_id = ? AND status != 'invoiced')
                   ORDER BY created_at DESC LIMIT ?""",
                (user_id, user_id, user_id, limit)).fetchall()

    def stats_by_method(self, since: int):
        """Delivered orders since `since`: {method: (count, so'm)} plus Stars received."""
        with closing(self._conn()) as c:
            rows = c.execute(
                "SELECT paid_with, COUNT(*), COALESCE(SUM(price), 0) FROM orders "
                "WHERE status = 'done' AND updated_at >= ? GROUP BY paid_with",
                (since,)).fetchall()
            stars = c.execute(
                "SELECT COALESCE(SUM(stars), 0) FROM star_payments WHERE status = 'paid' "
                "AND updated_at >= ?", (since,)).fetchone()[0]
            return {r[0]: (r[1], r[2]) for r in rows}, stars

    def backup(self, folder: str, keep: int = 14) -> str:
        """Consistent copy of the live database (SQLite backup API); keeps the last `keep`."""
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, time.strftime("store-%Y%m%d.db"))
        src, dst = sqlite3.connect(self.path), sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        old = sorted(f for f in os.listdir(folder) if f.startswith("store-") and f.endswith(".db"))
        for f in old[:-keep]:
            os.remove(os.path.join(folder, f))
        return dest

    def stats(self, since: int):
        with closing(self._conn()) as c:
            return c.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(price), 0) AS total "
                "FROM orders WHERE status = 'done' AND updated_at >= ?",
                (since,),
            ).fetchone()


class _Shared:
    """A connection used by DB.batch(): `closing()` and `with` must not end it early."""

    def __init__(self, conn):
        self._c = conn

    def __getattr__(self, name):
        return getattr(self._c, name)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False
