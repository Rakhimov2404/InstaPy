"""Automatic card payments from bank SMS (HUMO sender 13131, Uzcard sender CARDINFO).

Every card payment gets a unique amount (price + a small tail). Termux on the same phone
copies the bank's SMS into a JSON file (sms_feed.sh); this module reads it, and a credit
SMS of exactly that amount on our card settles the payment. No receipt, no admin click.

Safety:
- only SMS from SMS_SENDER (comma-separated list), only a credit ("popolnenie" / "Kirim")
  for our card's last 4 digits;
- each SMS is handled once (sms_seen), each payment is settled once (db.settle_payment);
- the card balance must add up: previous "Dostupno" + amount == new "Dostupno". A fake
  SMS would need the real balance; anything that does not add up goes to the admin.
"""

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass

AMOUNT = r"(\d[\d ]*(?:[.,]\d{1,2})?)"
# HUMOCARD *9640: popolnenie 1000.00 UZS; HAMKOR P2P UZCARD2HU; 26-12-03 07:10; Dostupno: 4135.00 UZS
# HUMOCARD *0169: oplata 150000.00 UZS; ZORIN 1>Toshkent sha; 26-10-05 22:36;  Dostupno: 1087.04 UZS
OP_RE = re.compile(
    r"\*(\d{4})\s*:\s*([A-Za-z]+)\s+" + AMOUNT + r"\s*UZS\s*;(.*?);.*?Dostupno\s*:\s*"
    + AMOUNT + r"\s*UZS", re.I | re.S)
# Uzcard / Hamkorbank, sender CARDINFO:
# Kirim: AHDIJAH KHAMKORBAHK, UZ,15.12.26 16:14,karta ***7253. Miqdor:1148630.40 UZS. Qoldiq:1152175.63 UZS
# To'lov: HAMKORBANK ATB, UZ,17.12.26 12:03,karta ***7253. Miqdor:36180.00 UZS Qoldiq:1115995.63 UZS
# Online to'lov: HAMKORMOBILE TOLOVLARI, UZ,13.12.26 19:23,karta ***7253. Miqdor:5000.00 UZS. Qoldiq:3545.23 UZS
CARDINFO_RE = re.compile(
    r"^\W*([^:]{3,30}?)\s*:\s*(.*?),\s*UZ\s*,.*?karta\s*\*+(\d{4})\s*\.\s*Miqdor\s*:\s*"
    + AMOUNT + r"\s*UZS\s*\.?\s*Qoldiq\s*:\s*" + AMOUNT + r"\s*UZS", re.I | re.S)


def _tiyin(text: str) -> int:
    """'1 000.50' -> 100050 (amounts in tiyin, so no float rounding)."""
    text = text.replace(" ", "").replace(",", ".")
    whole, _, frac = text.partition(".")
    return int(whole) * 100 + int((frac + "00")[:2])


@dataclass
class Sms:
    key: str
    card: str | None
    balance: int | None      # tiyin, None if the SMS does not state it
    credit: int | None       # tiyin, only for "popolnenie" (money in)
    change: int | None = None  # tiyin, the amount of any other operation
    source: str = ""         # who paid, e.g. "HAMKOR P2P UZCARD2HU"


def parse(body: str) -> Sms:
    key = hashlib.sha256(body.encode()).hexdigest()[:24]
    m = OP_RE.search(body)
    if not m:
        u = CARDINFO_RE.search(body.strip())
        if not u:
            return Sms(key, None, None, None)
        amount, balance = _tiyin(u.group(4)), _tiyin(u.group(5))
        if u.group(1).strip().lower() == "kirim":  # money in; "To'lov" etc. are money out
            return Sms(key, u.group(3), balance, amount, None, " ".join(u.group(2).split())[:60])
        return Sms(key, u.group(3), balance, None, amount)
    amount, balance = _tiyin(m.group(3)), _tiyin(m.group(5))
    if m.group(2).lower() == "popolnenie":
        return Sms(key, m.group(1), balance, amount, None, " ".join(m.group(4).split())[:60])
    return Sms(key, m.group(1), balance, None, amount)


def read_feed(path: str, sender: str) -> list[dict] | None:
    """SMS written by sms_feed.sh, oldest first. None if the feed is missing or broken."""
    try:
        with open(path, encoding="utf-8") as f:
            rows = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        logging.warning("SMS feed unreadable: %s", e)
        return None
    senders = {x.strip().lower() for x in sender.split(",") if x.strip()}  # "13131,CARDINFO"
    rows = [r for r in rows if isinstance(r, dict)
            and str(r.get("number", "")).strip().lower() in senders and r.get("body")]
    rows.sort(key=lambda r: (str(r.get("received", "")), r.get("_id", 0)))
    return rows


def feed_age(path: str) -> float | None:
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


@dataclass
class Credit:
    sms: Sms
    amount: int          # so'm
    trusted: bool        # balance adds up and the amount is whole so'm
    reason: str = ""


def scan(db, rows: list[dict], card: str, ns: str = "") -> list[Credit]:
    """Walk new SMS in order, keep the verified card balance, return new credits.

    The first scan only learns the balance and marks everything seen, so old SMS
    never pay for new orders. A message whose numbers do not add up never moves the
    verified balance (else one fake SMS would make the next fake one look right);
    an admin confirming the newest such credit re-syncs it (resync())."""
    first = db.kv_get("sms_ready" + ns) is None
    last = db.kv_get("sms_balance" + ns)
    last = int(last) if last is not None else None
    out = []
    for r in rows:
        s = parse(str(r["body"]))
        if s.card != card or not db.sms_new(s.key):
            continue
        db.kv_set("sms_last_key" + ns, s.key)
        db.kv_set("sms_last_balance" + ns, s.balance)
        if first or last is None:
            last = s.balance
            if s.credit is not None and not first:
                out.append(Credit(s, s.credit // 100, False, "avvalgi qoldiq noma'lum"))
            continue
        if s.credit is not None:
            if last + s.credit != s.balance:
                out.append(Credit(s, s.credit // 100, False,
                                  f"qoldiq mos emas: {last / 100:.2f} + {s.credit / 100:.2f} "
                                  f"≠ {s.balance / 100:.2f}"))
                continue
            last = s.balance
            if s.credit % 100:
                out.append(Credit(s, s.credit // 100, False, "summada tiyin bor"))
            else:
                out.append(Credit(s, s.credit // 100, True))
        elif s.balance in (last - s.change, last + s.change):  # payment out, or a refund
            last = s.balance
    if last is not None:
        db.kv_set("sms_balance" + ns, last)
    if first:
        db.kv_set("sms_ready" + ns, "1")
    return out


def resync(db, sms_key: str) -> bool:
    """An admin confirmed the credit in `sms_key`: if it is the newest SMS of its card,
    trust its balance from now on (re-syncs after a missed bank SMS)."""
    for ns in ("", ":2"):  # first and second card
        if (db.kv_get("sms_last_key" + ns) == sms_key
                and db.kv_get("sms_last_balance" + ns) is not None):
            db.kv_set("sms_balance" + ns, db.kv_get("sms_last_balance" + ns))
            return True
    return False
