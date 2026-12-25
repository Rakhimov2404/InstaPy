"""Rakhimov Store: Telegram bot for selling Free Fire diamonds.

Flow: customer picks a pack -> sends Free Fire ID -> pays to the card ->
sends a receipt photo -> admins approve/reject -> admin tops up and marks
the order delivered -> customer is notified at every step.
"""

import asyncio
import base64
import hashlib
import html
import json
import logging
import math
import os
import sys
import time
import zlib

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from dotenv import load_dotenv
import aiohttp

import api
import api
from db import DB, STATUS_LABELS, TOPUP_LABELS
import sms_pay
from yupay import (VOUCHER_FIELD, Yupay, YupayError, brand_hero, brand_image, fixed_skus,
                   game_fields, match_key, other_game_skus, pick_brand,
                   player_field, sku_image, voucher_codes, voucher_wanted)

load_dotenv()

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x) for x in os.environ["ADMIN_IDS"].replace(" ", "").split(",") if x}
CARD_NUMBER = os.environ.get("CARD_NUMBER", "0000 0000 0000 0000")
CARD_OWNER = os.environ.get("CARD_OWNER", "")
CARD_BANK = os.environ.get("CARD_BANK", "")
CARD_PHONE = os.environ.get("CARD_PHONE", "")
CARD2_NUMBER = os.environ.get("CARD2_NUMBER", "").strip()  # optional second card
CARD2_OWNER = os.environ.get("CARD2_OWNER", "").strip() or CARD_OWNER
CARD2_BANK = os.environ.get("CARD2_BANK", "").strip()
SUPPORT = os.environ.get("SUPPORT_USERNAME", "")
INSTAGRAM = os.environ.get("INSTAGRAM", "")
SHOP_NAME = os.environ.get("SHOP_NAME", "Rakhimov Store")
DB_PATH = os.environ.get("DB_PATH", "store.db")
WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
YUPAY_KEY = os.environ.get("YUPAY_KEY", "").strip()
YUPAY_BRAND = os.environ.get("YUPAY_BRAND", "").strip()
YUPAY_URL = os.environ.get("YUPAY_URL", "https://api.yupay.uz")
YUPAY_POLL_SECONDS = int(os.environ.get("YUPAY_POLL_SECONDS", "15"))
YUPAY_POLL_MINUTES = int(os.environ.get("YUPAY_POLL_MINUTES", "45"))
# Pricing for games imported from YuPay: cost in $ x rate x (1 + markup), rounded up to 500.
USD_RATE = float(os.environ.get("USD_RATE", "12180"))
MARKUP_PCT = float(os.environ.get("MARKUP_PCT", "15"))
# Promo-code (voucher) brands /yupay_import adds, by words in the name; "all" = every one.
YUPAY_VOUCHERS = [w.strip().lower() for w in
                  os.environ.get("YUPAY_VOUCHERS", "standoff").split(",") if w.strip()]

# Automatic card payments from the bank's SMS (sms_pay.py, sms_feed.sh).
SMS_AUTO = os.environ.get("SMS_AUTO", "").strip().lower() in ("1", "true", "yes", "on")
SMS_SENDER = os.environ.get("SMS_SENDER", "13131,CARDINFO").strip()
SMS_FILE = os.environ.get("SMS_FILE", "sms.json").strip()
SMS_CARD = (os.environ.get("SMS_CARD_LAST4", "").strip()
            or "".join(ch for ch in CARD_NUMBER if ch.isdigit())[-4:])
SMS_CARD2 = "".join(ch for ch in CARD2_NUMBER if ch.isdigit())[-4:]
# (last 4 digits, suffix of that card's verified-balance keys in the database)
SMS_CARDS = [(c, ns) for c, ns in ((SMS_CARD, ""), (SMS_CARD2, ":2")) if len(c) == 4]
SMS_POLL_SECONDS = int(os.environ.get("SMS_POLL_SECONDS", "10"))
PAY_TAIL_MAX = int(os.environ.get("PAY_TAIL_MAX", "300"))     # unique tail: 1..300 so'm
PAY_UNIQUE_HOURS = int(os.environ.get("PAY_UNIQUE_HOURS", "24"))

# Telegram Stars (XTR). STARS_RATE = so'm per Star; a pack costs ceil(price / STARS_RATE)
# Stars unless an admin set its own with /setstars. Unset or 0: no Stars button at all.
STARS_RATE = float(os.environ.get("STARS_RATE", "0") or 0)
STARS_INVOICE_HOURS = int(os.environ.get("STARS_INVOICE_HOURS", "24"))
# CLICK through Telegram Payments: the token @BotFather gives under Payments -> CLICK.
# Empty: no CLICK button at all. Secret, .env only.
CLICK_TOKEN = os.environ.get("CLICK_PROVIDER_TOKEN", "").strip()
# A TEST token takes no real money: only admins see the button and nothing is bought at YuPay.
CLICK_TEST = ":TEST:" in CLICK_TOKEN
BACKUP_DIR = os.environ.get("BACKUP_DIR", "backups").strip()
BACKUP_KEEP = int(os.environ.get("BACKUP_KEEP", "14"))

db = DB(DB_PATH)
yp = Yupay(YUPAY_KEY, YUPAY_URL) if YUPAY_KEY else None
DP: "Dispatcher | None" = None  # set in main(); used to end a customer's checkout
router = Router()
# Payment updates go first: a customer still on the "send the receipt" step must not have
# Telegram's successful_payment message swallowed by that step's handlers.
pay_router = Router()
NAMES: dict[int, str] = {}  # first names for the Mini App greeting (memory only)


@router.message.outer_middleware()
async def _remember_name(handler, event, data):
    if event.from_user and event.from_user.first_name:
        NAMES[event.from_user.id] = event.from_user.first_name[:24]
    return await handler(event, data)

BTN_BUY = "💎 Almaz sotib olish"
BTN_ORDERS = "📦 Buyurtmalarim"
BTN_PRICES = "💰 Narxlar"
BTN_HELP = "📞 Aloqa"
BTN_CANCEL = "❌ Bekor qilish"
BTN_BALANCE = "💰 Balans"
MIN_TOPUP = int(os.environ.get("MIN_TOPUP", "5000"))
BTN_ADMIN = "🛠 Admin panel"

_MAIN_ROWS = [
    [KeyboardButton(text=BTN_BUY)],
    [KeyboardButton(text=BTN_BALANCE), KeyboardButton(text=BTN_ORDERS)],
    [KeyboardButton(text=BTN_PRICES), KeyboardButton(text=BTN_HELP)],
]
MAIN_KB = ReplyKeyboardMarkup(keyboard=_MAIN_ROWS, resize_keyboard=True)
ADMIN_MAIN_KB = ReplyKeyboardMarkup(
    keyboard=_MAIN_ROWS + [[KeyboardButton(text=BTN_ADMIN)]], resize_keyboard=True
)
CANCEL_KB = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=BTN_CANCEL)]], resize_keyboard=True
)


class Buy(StatesGroup):
    ff_id = State()
    receipt = State()


class Topup(StatesGroup):
    amount = State()
    receipt = State()


class Admin(StatesGroup):
    price = State()
    new_title = State()
    new_price = State()
    broadcast = State()


def som(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " so'm"


def esc(text) -> str:
    return html.escape(str(text or ""))


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


BTN_WEBAPP = "🛍 Do'konni ochish"


# Telegram rejects a keyboard whose button URL is too long ("reply markup is too long"),
# so one button carries one game's packs at most, and we stay well under this size.
# ---- full catalog for the Mini App (docs/catalog.json on GitHub Pages) ----
# With a GitHub token the bot publishes every game, price and picture as one file next to
# the Mini App, so the app shows all games itself; the button URL then only carries the
# customer's balance and orders. Without a token the app falls back to the URL data.
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_REPO = os.environ.get("GITHUB_REPO", "").strip()
GITHUB_BRANCH = os.environ.get("GITHUB_BRANCH", "").strip()
GITHUB_API = os.environ.get("GITHUB_API", "https://api.github.com")
CATALOG = {"v": 0, "hash": "", "error": ""}  # what is live on the site


def build_catalog() -> dict:
    games = db.games()
    fsets, prods, rows, pics = [], [], [], {}
    for p in db.packs():
        row = [p["id"], p["title"], p["price"], p["diamonds"]]
        if p["game"]:
            fs = p["fields"] or "[]"
            if fs not in fsets:
                fsets.append(fs)
            row += [games.index(p["game"]) if p["game"] in games else 0, fsets.index(fs)]
            if p["product"]:
                if p["product"] not in prods:
                    prods.append(p["product"])
                row.append(prods.index(p["product"]))
        rows.append(row)
        if p["sku_img"]:
            pics[str(p["id"])] = p["sku_img"]
    imgs, heroes = db.game_images(), db.game_images("hero")
    pre = os.path.commonprefix(list(pics.values())) if pics else ""
    pre = pre[:pre.rfind("/") + 1]
    return {"g": games, "p": rows, "f": [json.loads(f) for f in fsets], "pn": prods,
            "gi": [imgs.get("", "")] + [imgs.get(g, "") for g in games],
            "gh": [heroes.get("", "")] + [heroes.get(g, "") for g in games],
            "sp": pre, "si": {k: v[len(pre):] for k, v in pics.items()}}


def _github_target() -> tuple[str, str]:
    repo = GITHUB_REPO
    if not repo and ".github.io/" in WEBAPP_URL:  # https://owner.github.io/repo/
        owner = WEBAPP_URL.split("//", 1)[1].split(".github.io", 1)[0]
        repo = owner + "/" + WEBAPP_URL.split(".github.io/", 1)[1].strip("/").split("/")[0]
    return repo, GITHUB_BRANCH


def _catalog_with_digest():
    cat = build_catalog()
    return cat, hashlib.sha256(json.dumps(cat, sort_keys=True).encode()).hexdigest()


_catalog_dirty = asyncio.Event()


def catalog_changed():
    """Prices or packs changed: publish soon (the loop also checks every few minutes)."""
    _catalog_dirty.set()


async def publish_catalog(force: bool = False) -> str:
    """Upload docs/catalog.json if the catalog changed. Returns a status line."""
    if not GITHUB_TOKEN:
        return "GITHUB_TOKEN yo'q"
    # Thousands of packs: build in a thread so the bot keeps answering meanwhile.
    cat, digest = await asyncio.to_thread(_catalog_with_digest)
    if digest == CATALOG["hash"] and not force:
        return "o'zgarmagan"
    repo, branch = _github_target()
    if not repo:
        return "GITHUB_REPO yo'q"
    headers = {"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json",
               "User-Agent": "store-bot"}
    api = f"{GITHUB_API}/repos/{repo}"
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=40)) as s:
        if not branch:  # the branch GitHub Pages serves
            async with s.get(api + "/pages") as r:
                if r.status == 200:
                    branch = (await r.json()).get("source", {}).get("branch", "")
        if not branch:
            return "GITHUB_BRANCH aniqlanmadi"
        path = f"{api}/contents/docs/catalog.json"
        sha = None
        async with s.get(path, params={"ref": branch}) as r:
            if r.status == 200:
                remote = await r.json()
                sha = remote.get("sha")
                try:  # already on the site (e.g. after a restart): don't commit again
                    old = json.loads(base64.b64decode(remote.get("content") or ""))
                    v = old.pop("v", 0)
                    if hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest() == digest:
                        CATALOG.update(v=v, hash=digest, error="")
                        return "o'zgarmagan"
                except Exception:
                    pass
        version = int(time.time())
        cat["v"] = version
        body = {"message": "Update store catalog", "branch": branch,
                "content": base64.b64encode(
                    json.dumps(cat, ensure_ascii=False, separators=(",", ":")).encode()).decode()}
        if sha:
            body["sha"] = sha
        async with s.put(path, json=body) as r:
            if r.status not in (200, 201):
                CATALOG["error"] = f"HTTP {r.status}: {(await r.text())[:200]}"
                return CATALOG["error"]
    CATALOG.update(v=version, hash=digest, error="")
    return "yangilandi"


async def catalog_loop():
    """Publish at start, right after a change, and otherwise check every 10 minutes."""
    while True:
        _catalog_dirty.clear()
        try:
            await publish_catalog()
        except Exception as e:
            CATALOG["error"] = str(e)[:200]
            logging.warning("Catalog publish failed: %s", e)
        try:
            await asyncio.wait_for(_catalog_dirty.wait(), 600)
            await asyncio.sleep(3)  # let a burst of edits finish first
        except asyncio.TimeoutError:
            pass


# Starts generous; lowered for good the first time Telegram says a keyboard is too long.
URL_BUDGET = int(os.environ.get("WEBAPP_URL_BUDGET", "4000"))


def _pack_url(data: dict) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    # Query string, not #fragment: Telegram puts its own launch params in the fragment.
    sep = "&" if "?" in WEBAPP_URL else "?"
    key = "d"
    z = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = z.compress(raw) + z.flush()
    if len(packed) < len(raw) * 0.8:  # raw deflate when it pays off
        raw, key = packed, "z"
    return WEBAPP_URL + sep + key + "=" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def webapp_url(user_id: int, game: str | None = None) -> str:
    """Mini App URL with the prices of ONE game (None = Free Fire), the names of the
    other games, and this user's balance and last orders.

    Picking another game in the app asks the bot for that game's button.
    """
    games = db.games()
    fsets, prods, rows = [], [], []
    for p in db.packs(game):
        row = [p["id"], p["title"], p["price"], p["diamonds"]]
        if p["game"]:
            fs = p["fields"] or "[]"
            if fs not in fsets:
                fsets.append(fs)
            row += [games.index(p["game"]) if p["game"] in games else 0, fsets.index(fs)]
            if p["product"]:
                if p["product"] not in prods:
                    prods.append(p["product"])
                row.append(prods.index(p["product"]))
        rows.append(row)
    data = {"s": SHOP_NAME, "c": SUPPORT, "ig": INSTAGRAM, "p": rows, "n": NAMES.get(user_id, ""),
            "g": games, "f": [json.loads(f) for f in fsets], "pn": prods,
            "o": [[o["id"], o["pack_title"][:40], o["price"], o["status"], o["created_at"],
                   o["paid_with"]] for o in db.user_orders(user_id, 5)],
            "b": db.balance(user_id), "m": MIN_TOPUP,
            "k": [CARD_NUMBER, CARD_OWNER, CARD_BANK, CARD_PHONE],
            "t": [[t["id"], t["amount"], t["status"], t["created_at"]]
                  for t in db.user_topups(user_id, 5)]}
    if CARD2_NUMBER:
        data["k2"] = [CARD2_NUMBER, CARD2_OWNER, CARD2_BANK]
    if api.public_url():  # lets the Mini App check IDs and take payment by itself
        data["a"] = api.public_url()
        data["x"] = api.make_token(BOT_TOKEN, user_id)
    if game is not None:
        data["sel"] = games.index(game) if game in games else -1
    if CATALOG["v"]:
        # The app loads every game from catalog.json; the URL only needs the customer's data,
        # the open game's name and Free Fire's packs as a fallback.
        data["cv"] = CATALOG["v"]
        data["g"] = [game] if game else []
        data["p"] = [[p["id"], p["title"], p["price"], p["diamonds"]] for p in db.packs(None)]
        data["f"], data["pn"] = [], []
        if game:
            data["sel"] = 0
        return _fit(data, URL_BUDGET)
    imgs, heroes = db.game_images(), db.game_images("hero")
    sel = data.get("sel", -1)
    if imgs:  # [Free Fire, game 0, game 1, ...]; "" = no picture
        data["gi"] = [imgs.get("", "")] + [imgs.get(g, "") for g in games]
    # The wide picture is only shown on the open game's page.
    hero = heroes.get("" if game is None else game, "")
    if hero:
        data["gh"] = [""] * (len(games) + 1)
        data["gh"][sel + 1] = hero
    # Pack pictures: {pack id: url without the shared prefix} + the prefix once.
    pics = {p["id"]: p["sku_img"] for p in db.packs(game) if p["sku_img"]}
    if pics:
        pre = os.path.commonprefix(list(pics.values()))
        pre = pre[:pre.rfind("/") + 1]
        data["sp"], data["si"] = pre, {str(k): v[len(pre):] for k, v in pics.items()}
    return _fit(data, URL_BUDGET)


def _fit(data: dict, budget: int) -> str:
    """Encode data, dropping the least important parts until the URL fits the budget."""
    url = _pack_url(data)
    if len(url) <= budget:
        return url
    sel = data.get("sel", -1)
    for drop in ("t", "o"):
        data[drop] = []
        url = _pack_url(data)
        if len(url) <= budget:
            return url
    # Other games' logos, from the end of the list (Free Fire and the open game stay).
    gi = data.get("gi") or []
    keep = {0, sel + 1}
    idx = [i for i in range(len(gi) - 1, 0, -1) if gi[i] and i not in keep]
    while idx and len(url) > budget:
        for i in idx[:max(1, len(idx) // 5)]:
            gi[i] = ""
        idx = idx[max(1, len(idx) // 5):]
        url = _pack_url(data)
    for drop in ("si", "gh", "gi"):
        if len(url) <= budget:
            return url
        data[drop] = {} if drop == "si" else []
        url = _pack_url(data)
    # Without the catalog: other games' names can go before any pack does (the app asks
    # the bot for a game's button by name; rows only point at the open game).
    if len(url) > budget and len(data.get("g") or []) > 1 and all(len(r) <= 4 for r in data["p"]):
        data["g"], data["gi"] = [], []
        url = _pack_url(data)
    while len(url) > budget and len(data["p"]) > 1:
        data["p"] = sorted(data["p"], key=lambda r: r[2])[:max(1, len(data["p"]) * 4 // 5)]
        url = _pack_url(data)
    return url


def _unpack_url(url: str) -> dict | None:
    q = url.split("?", 1)[1] if "?" in url else ""
    for part in q.split("&"):
        k, _, v = part.partition("=")
        if k in ("d", "z"):
            raw = base64.urlsafe_b64decode(v + "=" * (-len(v) % 4))
            return json.loads(zlib.decompress(raw, -15) if k == "z" else raw)
    return None


def shrink_markup(markup, ratio: float = 0.7) -> bool:
    """Re-encode every store button smaller. Remembers the lower size for next time."""
    global URL_BUDGET
    changed = False
    for row in getattr(markup, "keyboard", None) or []:
        for i, b in enumerate(row):
            if b.web_app and b.web_app.url.startswith(WEBAPP_URL):
                data = _unpack_url(b.web_app.url)
                if data is None:
                    continue
                limit = int(len(b.web_app.url) * ratio)
                URL_BUDGET = min(URL_BUDGET, limit)
                # Buttons are frozen: put a new one in the (mutable) row.
                row[i] = b.model_copy(update={"web_app": WebAppInfo(url=_fit(data, limit))})
                changed = True
    return changed


def main_kb(user_id: int, game: str | None = None) -> ReplyKeyboardMarkup:
    rows = list(_MAIN_ROWS)
    if WEBAPP_URL:
        # The Mini App is the whole store: rebuilt on every send so it always carries
        # current prices, balance and orders. Must stay a reply-keyboard button —
        # only those can send the order back to the bot (web_app_data).
        if game is None:
            rows = [[KeyboardButton(text=BTN_WEBAPP, web_app=WebAppInfo(url=webapp_url(user_id)))]]
        else:
            # One button: the game's store. Free Fire / other games are picked inside it.
            rows = [[KeyboardButton(text=f"🛍 {game}"[:40],
                                    web_app=WebAppInfo(url=webapp_url(user_id, game)))]]
    if is_admin(user_id):
        rows = rows + [[KeyboardButton(text=BTN_ADMIN)]]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def packs_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"{p['title']} — {som(p['price'])}",
                              callback_data=f"pack:{p['id']}")]
        for p in db.packs(None)
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_kb(order_id: int, status: str) -> InlineKeyboardMarkup | None:
    o = db.order(order_id)
    if status == "pending":
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ To'lov keldi", callback_data=f"ok:{order_id}"),
            InlineKeyboardButton(text="❌ Rad etish", callback_data=f"no:{order_id}"),
        ]])
    if status == "paid":
        pack = db.any_pack(o["pack_id"]) if o else None
        rows = [[InlineKeyboardButton(text="🎁 Yuborildi (qo'lda)", callback_data=f"done:{order_id}")]]
        if yp and not (pack and pack["game"] and not pack["yupay_sku_id"]):  # hand-only games
            rows.append([InlineKeyboardButton(text="🤖 YuPay orqali yuborish / tekshirish",
                                              callback_data=f"yp:go:{order_id}")])
        if o and o["paid_with"] == "balance":
            rows.append([InlineKeyboardButton(text="↩️ Bekor qilish va balansga qaytarish",
                                              callback_data=f"rf:{order_id}")])
        rows += stars_refund_rows(o)
        return InlineKeyboardMarkup(inline_keyboard=rows)
    return None


def order_text(o) -> str:
    who = f"@{esc(o['username'])}" if o["username"] else f"id {o['user_id']}"
    return (
        f"🧾 <b>Buyurtma #{o['id']}</b>\n"
        f"👤 Mijoz: {who} (<code>{o['user_id']}</code>)\n"
        f"💎 Paket: {esc(o['pack_title'])}\n"
        f"💰 Summa: {som(o['price'])}"
        + (" (💰 balansdan)" if o["paid_with"] == "balance" else "")
        + (stars_note(o) if o["paid_with"] == "stars" else "")
        + (click_note(o) if o["paid_with"] == "click" else "") + "\n"
        + order_ids_text(o) + "\n"
        f"📌 Holat: {STATUS_LABELS[o['status']]}"
        + (f"\n🤖 YuPay: {YP_LABELS.get(o['yupay_state'], o['yupay_state'])}"
           if o["yupay_state"] else "")
    )


def order_ids_text(o) -> str:
    pack = db.any_pack(o["pack_id"])
    name = f" ({esc(o['player_name'])})" if o["player_name"] else ""
    if not (pack and pack["game"]):
        return f"🎮 Free Fire ID: <code>{esc(o['ff_id'])}</code>{name}"
    if is_voucher(pack):
        codes = json.loads(o["codes"]) if o["codes"] else []
        return (f"🎮 {esc(pack['game'])} · 🎟 Promokod"
                + (": " + ", ".join(f"<code>{esc(c)}</code>" for c in codes) if codes
                   else " (to'lovdan keyin yuboriladi)"))
    extra = json.loads(o["extra"]) if o["extra"] else {}
    labels = dict(json.loads(pack["fields"] or "[]"))
    vals = extra or {pack["yupay_field"] or "id": o["ff_id"]}
    parts = [f"{esc(labels.get(k, k))}: <code>{esc(v)}</code>" for k, v in vals.items()]
    return f"🎮 {esc(pack['game'])} · " + " · ".join(parts) + name


VOUCHER_ID = "promokod"  # orders.ff_id of a promo-code order (there is no player id)


def is_voucher(pack) -> bool:
    """A promo-code pack: the customer fills in nothing and gets a code in the chat."""
    return bool(pack and pack["game"] and pack["yupay_field"] == VOUCHER_FIELD)


def pack_fields(pack) -> list:
    """[[key, label], ...] the customer fills in; [] for Free Fire packs (just the ID)."""
    return json.loads(pack["fields"]) if pack and pack["game"] and pack["fields"] else []


def item_word(pack) -> str:
    return "buyurtma" if pack and pack["game"] else "almaz"


YP_LABELS = {
    "sending": "yuborilmoqda",
    "sent": "buyurtma berildi, yetkazilishi kutilmoqda",
    "delivered": "✅ yetkazildi",
    "failed": "❌ bajarilmadi",
    "nofunds": "⚠️ balans yetarli emas",
    "error": "⚠️ xato",
}


# ---------------- customer side ----------------

@router.message(CommandStart())
async def start(msg: Message, state: FSMContext):
    await state.clear()
    db.touch_user(msg.from_user.id, msg.from_user.username)
    await msg.answer(
        f"💎 Assalomu alaykum! <b>{esc(SHOP_NAME)}</b>ga xush kelibsiz 👋\n\n"
        + (("⚡ O'yinlarga ID orqali tez donat qilamiz:\n"
            "💎 Free Fire" + "".join(f" · {esc(g)}" for g in db.games()[:6])
            + (" va boshqalar" if len(db.games()) > 6 else "") + "\n"
            "🤖 Avtomatik yetkazish · 🔒 Faqat ID kerak\n\n") if db.games() else
           ("⚡ Free Fire olmoslarini ID orqali tez to'ldiramiz\n"
            "🌍 Server: Free Fire (CIS)\n"
            "🔥 Katta paket — har bir olmos arzonroq!\n\n"))
        + ("Pastdagi <b>🛍 Do'konni ochish</b> tugmasini bosing 👇" if WEBAPP_URL
           else "Pastdagi tugmalardan foydalaning 👇"),
        reply_markup=main_kb(msg.from_user.id),
    )


@router.message(F.text == BTN_CANCEL)
async def cancel(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("Bekor qilindi.", reply_markup=main_kb(msg.from_user.id))


@router.message(F.text == BTN_PRICES)
async def prices(msg: Message):
    lines = [f"• {esc(p['title'])} — <b>{som(p['price'])}</b>" for p in db.packs(None)]
    more = ("\n\n🎮 Boshqa o'yinlar: " + ", ".join(db.games())) if db.games() else ""
    await msg.answer("💰 <b>Narxlar:</b>\n\n" + "\n".join(lines) + more)


@router.message(F.text == BTN_HELP)
async def help_(msg: Message):
    contact = f"@{esc(SUPPORT)}" if SUPPORT else "shu bot orqali"
    insta = f"\n📲 Instagram: @{esc(INSTAGRAM)}" if INSTAGRAM else ""
    await msg.answer(
        "📩 Savollar bo'yicha: " + contact + insta + "\n\n"
        "Qanday ishlaydi:\n"
        "1. Paketni tanlang\n"
        "2. Free Fire ID'ingizni yuboring\n"
        "3. Kartaga to'lang va chek rasmini yuboring"
        + (" yoki ⭐ Telegram Stars bilan to'lang" if STARS_RATE > 0 else "") + "\n"
        "4. To'lov tasdiqlangach almaz akkauntingizga tushadi"
    )


@router.message(F.text == BTN_ORDERS)
async def my_orders(msg: Message):
    rows = db.user_orders(msg.from_user.id)
    if not rows:
        await msg.answer("Sizda hali buyurtmalar yo'q.")
        return
    lines = [
        f"#{o['id']} · {esc(o['pack_title'])} · {som(o['price'])}\n   {STATUS_LABELS[o['status']]}"
        + ("".join(f"\n   🎟 <code>{esc(c)}</code>" for c in json.loads(o["codes"]))
           if o["codes"] else "")
        for o in rows
    ]
    await msg.answer("📦 <b>Buyurtmalaringiz:</b>\n\n" + "\n\n".join(lines)
                     + f"\n\n👛 Balans: {som(db.balance(msg.from_user.id))}")


@router.message(F.text == BTN_BUY)
async def buy(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("Kerakli paketni tanlang 👇", reply_markup=packs_kb())


@router.callback_query(F.data.startswith("pack:"))
async def pick_pack(cb: CallbackQuery, state: FSMContext):
    pack = db.pack(int(cb.data.split(":")[1]))
    if not pack:
        await cb.answer("Bu paket endi mavjud emas", show_alert=True)
        return
    await state.set_state(Buy.ff_id)
    await state.update_data(pack_id=pack["id"])
    await cb.answer()
    if is_voucher(pack):  # nothing to ask: go straight to payment
        await process_ff_id(cb.message, state, pack["id"], VOUCHER_ID, user=cb.from_user)
        return
    fields = pack_fields(pack)
    ask = ("🎮 Free Fire <b>ID</b> raqamingizni yuboring (profilingizdagi raqam):" if not fields
           else "Yuboring (bo'sh joy bilan ajratib): " + ", ".join(f"<b>{esc(f[1])}</b>" for f in fields))
    await cb.message.answer(f"Tanlandi: <b>{esc(pack['title'])}</b> — {som(pack['price'])}\n\n" + ask,
                            reply_markup=CANCEL_KB)


@router.message(Buy.ff_id)
async def got_ff_id(msg: Message, state: FSMContext):
    data = await state.get_data()
    fields = pack_fields(db.pack(data["pack_id"]))
    if len(fields) > 1:
        vals = (msg.text or "").split()
        if len(vals) != len(fields):
            await msg.answer("Kerak: " + ", ".join(esc(f[1]) for f in fields)
                             + " — bo'sh joy bilan ajratib yuboring.", reply_markup=CANCEL_KB)
            return
        extra = {f[0]: v for f, v in zip(fields, vals)}
        await process_ff_id(msg, state, data["pack_id"], vals[0], extra=extra)
        return
    ff_id = (msg.text or "").strip().replace(" ", "")
    await process_ff_id(msg, state, data["pack_id"], ff_id)


@router.message(F.web_app_data)
async def from_webapp(msg: Message, state: FSMContext):
    """Order sent from the Mini App: {"pack_id": int, "ff_id": "digits"}."""
    try:
        d = json.loads(msg.web_app_data.data)
        if d.get("action") == "game":
            await state.clear()
            name = str(d.get("name") or "")
            game = name if name in db.games() else None
            await msg.answer(
                (f"🎮 <b>{esc(game)}</b> do'koni tayyor — pastdagi tugmani bosing 👇" if game
                 else "💎 Free Fire do'koni — pastdagi tugmani bosing 👇"),
                reply_markup=main_kb(msg.from_user.id, game))
            return
        if d.get("action") == "topup":
            await state.clear()
            db.touch_user(msg.from_user.id, msg.from_user.username)
            await ask_topup_receipt(msg, state, int(d.get("amount") or 0))
            return
        pack_id, ff_id = int(d.get("pack_id") or 0), str(d.get("ff_id") or "").strip()
        extra = {str(k): str(v).strip() for k, v in (d.get("f") or {}).items()} or None
    except (ValueError, KeyError, TypeError):
        await msg.answer("Buyurtma ma'lumoti noto'g'ri. Qaytadan urinib ko'ring.")
        return
    await state.clear()
    db.touch_user(msg.from_user.id, msg.from_user.username)
    if not db.pack(pack_id) and d.get("title"):
        # Page used its built-in price list: match by title, charge today's price.
        pack_id = next((p["id"] for p in db.packs() if p["title"] == d["title"]), 0)
    if not db.pack(pack_id):
        await msg.answer("Bu paket endi mavjud emas. Do'konni qayta oching.",
                         reply_markup=main_kb(msg.from_user.id))
        return
    await state.set_state(Buy.ff_id)
    await state.update_data(pack_id=pack_id)
    await process_ff_id(msg, state, pack_id, ff_id, auto_balance=d.get("pay") == "balance",
                        extra=extra)


async def check_player(pack, ff_id: str, extra: dict | None = None) -> dict:
    """Validate what the customer typed and look the player up.

    {"error": str | None, "kind", "ff_id", "extra", "player_name"}"""
    out = {"error": None, "kind": None, "ff_id": ff_id, "extra": None, "player_name": None}
    fields = pack_fields(pack)
    if is_voucher(pack):
        out["ff_id"] = VOUCHER_ID
        return out
    if fields:
        given = extra if extra is not None else {fields[0][0]: ff_id}
        out["extra"] = {f[0]: str(given.get(f[0], "")).strip() for f in fields}
        missing = [f[1] for f in fields
                   if not out["extra"][f[0]] or len(out["extra"][f[0]]) > 64]
        if missing:
            return {**out, "kind": "missing",
                    "error": "❌ To'ldirilmagan: " + ", ".join(esc(m) for m in missing) + "."}
        ff_id = out["ff_id"] = out["extra"][fields[0][0]]
    elif not (ff_id.isdigit() and 6 <= len(ff_id) <= 13):
        return {**out, "kind": "format",
                "error": "ID faqat raqamlardan iborat bo'lishi kerak (6–13 ta)."}
    # The checker takes one id; skip it for games that need more (e.g. id + server).
    if yp and pack["yupay_brand"] and len(fields) <= 1:
        try:
            v = await asyncio.wait_for(yp.validate_player(pack["yupay_brand"], ff_id), 8)
        except Exception as e:  # checker down: never block the sale on it
            logging.warning("YuPay validate failed: %s", e)
            v = {"status": "error"}
        if v.get("status") == "invalid":
            game = pack["game"] or "Free Fire (CIS)"
            out["kind"] = "invalid"
            out["error"] = (f"❌ Bu akkaunt boshqa server (region)da. Biz faqat {game} uchun "
                            "to'ldiramiz." if v.get("reason") == "wrong_region"
                            else f"❌ Bunday {game} ID topilmadi. Tekshiring.")
        elif v.get("status") == "valid":
            out["player_name"] = v.get("name")
    return out


async def process_ff_id(msg: Message, state: FSMContext, pack_id: int, ff_id: str,
                        auto_balance: bool = False, extra: dict | None = None, user=None):
    user = user or msg.from_user  # from a button press msg is the bot's own message
    pack = db.pack(pack_id)
    if not pack:
        await state.clear()
        await msg.answer("Paket topilmadi, qaytadan tanlang.", reply_markup=main_kb(user.id))
        return
    fields = pack_fields(pack)
    voucher = is_voucher(pack)
    if yp and pack["yupay_brand"] and len(fields) <= 1 and not voucher:
        try:
            await msg.bot.send_chat_action(msg.chat.id, "typing")
        except Exception:
            pass
    res = await check_player(pack, ff_id, extra)
    if res["error"]:
        if res["kind"] == "missing":
            await msg.answer(res["error"], reply_markup=main_kb(user.id))
            await state.clear()
        elif res["kind"] == "format":
            await msg.answer(res["error"] + " Qaytadan yuboring:", reply_markup=CANCEL_KB)
        else:
            await msg.answer(res["error"] + " Qaytadan yuboring:")
            if fields:  # came from the Mini App form: start over there
                await state.clear()
                await msg.answer("Do'konni qayta oching 👇", reply_markup=main_kb(user.id))
        return
    ff_id, extra, player_name = res["ff_id"], res["extra"], res["player_name"]
    await state.update_data(ff_id=ff_id, player_name=player_name,
                            extra=json.dumps(extra, ensure_ascii=False) if extra else None)
    await state.set_state(Buy.receipt)
    bal = db.balance(user.id)
    if auto_balance and bal >= pack["price"]:
        await pay_with_balance(msg.bot, user, msg.chat.id, state)
        return
    head = (
        f"🧾 <b>Buyurtma:</b> {esc(pack['title'])}\n"
        + ("🎟 Promokod to'lovdan keyin shu chatga yuboriladi — ID kerak emas." if voucher
           else " · ".join(f"{esc(f[1])}: <code>{esc(extra[f[0]])}</code>" for f in fields) if fields
           else f"🎮 ID: <code>{esc(ff_id)}</code>")
        + (f"\n👤 Akkaunt: <b>{esc(player_name)}</b>" if player_name else "") + "\n"
        f"💰 Narxi: <b>{som(pack['price'])}</b>\n"
        f"👛 Balansingiz: {som(bal)}\n\n"
    )
    pay_amount = await reserve_payment(user, state, "order", pack["price"], {
        "pack_id": pack["id"], "pack_title": pack["title"], "ff_id": ff_id,
        "player_name": player_name,
        "extra": json.dumps(extra, ensure_ascii=False) if extra else None})
    stars = stars_price(pack)
    star_row = ([[InlineKeyboardButton(text=f"⭐ Stars bilan to'lash · {stars} ⭐",
                                       callback_data="stars")]] if stars else [])
    click_row = ([[InlineKeyboardButton(text=f"🔵 CLICK bilan to'lash · {som(pack['price'])}",
                                        callback_data="click")]] if click_allowed(user.id) else [])
    if bal >= pack["price"]:
        await msg.answer(
            head + f"Balansdan bir bosishda to'lang — {item_word(pack)} darhol yuboriladi 👇\n"
            + ("Yoki kartaga to'lang:\n\n" + card_text() + auto_pay_text(pay_amount)
               if pay_amount else "Yoki kartaga to'lab, chek rasmini yuboring."),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text=f"💰 Balansdan to'lash · {som(pack['price'])}", callback_data="paybal")]]
                + click_row + star_row),
        )
        if not pay_amount:
            await msg.answer("Chek yuborish uchun rasmni shu yerga tashlang 📸",
                             reply_markup=CANCEL_KB)
        return
    if pay_amount:
        await msg.answer(head + card_text() + auto_pay_text(pay_amount), reply_markup=CANCEL_KB)
    else:
        await msg.answer(
            head + card_text() + "\n\nTo'lovni amalga oshirib, <b>chek rasmini (skrinshot)</b> "
            "shu yerga yuboring 📸\n"
            "⚠️ Cheksiz to'lov qabul qilinmaydi. Pul o'tkazayotganda chek yoki video "
            "olganingizga ishonch hosil qiling.",
            reply_markup=CANCEL_KB,
        )
    if click_row:
        await msg.answer("🔵 Yoki <b>CLICK</b> bilan to'lang — chek kerak emas, "
                         f"{item_word(pack)} to'lovdan so'ng avtomatik yuboriladi.",
                         reply_markup=InlineKeyboardMarkup(inline_keyboard=click_row))
    if star_row:
        await msg.answer("⭐ Yoki <b>Telegram Stars</b> bilan to'lang — karta va chek kerak emas, "
                         f"{item_word(pack)} to'lovdan so'ng avtomatik yuboriladi.",
                         reply_markup=InlineKeyboardMarkup(inline_keyboard=star_row))


async def reserve_payment(user, state: FSMContext, kind: str, base: int, payload: dict):
    """With SMS_AUTO on, give this checkout its own exact amount. None when off."""
    if not SMS_AUTO:
        return None
    try:
        pid, amount = db.new_payment(user.id, user.username, kind, base, payload,
                                     PAY_TAIL_MAX, PAY_UNIQUE_HOURS * 3600)
    except Exception as e:  # never block a sale: fall back to the receipt flow
        logging.warning("Could not reserve a payment amount: %s", e)
        return None
    await state.update_data(payment_id=pid)
    return amount


def auto_pay_text(amount: int) -> str:
    return (
        f"\n\n💵 O'tkaziladigan summa: <b><code>{amount}</code> so'm</b>\n"
        "❗️ Aynan shu summani o'tkazing (oxirgi raqamlari bilan) — to'lov shu summa "
        "orqali taniladi.\n"
        "⚡ Pul kelgach, 1–2 daqiqada <b>avtomatik</b> tasdiqlanadi. Chek yuborish shart emas.\n"
        "Muammo bo'lsa, chek rasmini shu yerga yuboring 📸"
    )


def cards() -> list[dict]:
    """The cards customers can pay to."""
    out = [{"number": CARD_NUMBER, "owner": CARD_OWNER, "bank": CARD_BANK, "phone": CARD_PHONE}]
    if CARD2_NUMBER:
        out.append({"number": CARD2_NUMBER, "owner": CARD2_OWNER, "bank": CARD2_BANK, "phone": ""})
    return out


def card_text() -> str:
    parts = []
    for c in cards():
        bank = f" ({esc(c['bank'])})" if c["bank"] else ""
        owner = f"\n👤 {esc(c['owner'])}" if c["owner"] else ""
        phone = f"\n📱 Ulangan raqam: {esc(c['phone'])}" if c["phone"] else ""
        parts.append(f"💳 Karta{bank}: <code>{esc(c['number'])}</code>{owner}{phone}")
    head = "Istalgan bitta kartaga to'lang:\n\n" if len(parts) > 1 else ""
    return head + "\n\n".join(parts)


async def pay_with_balance(bot: Bot, user, chat_id: int, state: FSMContext) -> bool:
    data = await state.get_data()
    pack = db.pack(data.get("pack_id") or 0)
    if not pack or not data.get("ff_id"):
        await bot.send_message(chat_id, "Buyurtma eskirgan. Qaytadan tanlang.",
                               reply_markup=main_kb(user.id))
        await state.clear()
        return False
    order_id = db.buy_with_balance(user.id, user.username, pack, data["ff_id"],
                                   data.get("player_name"), data.get("extra"))
    if order_id is None:
        await bot.send_message(chat_id, (
            f"❌ Balans yetarli emas. Balansingiz: {som(db.balance(user.id))}.\n"
            "Hisobni to'ldiring yoki kartaga to'lab chek yuboring."))
        return False
    await state.clear()
    await announce_balance_order(bot, chat_id, user.id, order_id, pack)
    return True


async def announce_balance_order(bot: Bot, chat_id: int, user_id: int, order_id: int, pack):
    auto = bool(yp and pack["yupay_sku_id"])
    try:
        await bot.send_message(chat_id, (
            f"✅ Buyurtma <b>#{order_id}</b> balansdan to'landi!\n"
            f"👛 Qolgan balans: {som(db.balance(user_id))}\n"
            + (f"⚡ {item_word(pack).capitalize()} yuborilmoqda, 1–5 daqiqada tushadi." if auto
               else f"{item_word(pack).capitalize()} tez orada yuboriladi.")),
            reply_markup=main_kb(user_id))
    except Exception as e:  # the order is paid: deliver it even if this message fails
        logging.warning("Could not notify user %s: %s", user_id, e)
    await _to_admins(bot, "🆕 " + order_text(db.order(order_id)), admin_kb(order_id, "paid"))
    if auto:
        start_delivery(bot, order_id)


@router.callback_query(F.data == "paybal")
async def paybal_cb(cb: CallbackQuery, state: FSMContext, bot: Bot):
    if await state.get_state() != Buy.receipt.state:
        await cb.answer("Buyurtma eskirgan, qaytadan tanlang", show_alert=True)
        return
    await cb.answer()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await pay_with_balance(bot, cb.from_user, cb.message.chat.id, state)


@router.message(Buy.receipt, F.photo | F.document)
async def got_receipt(msg: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    pack = db.pack(data["pack_id"])
    if not pack:
        await state.clear()
        await msg.answer("Paket topilmadi, qaytadan tanlang.", reply_markup=main_kb(msg.from_user.id))
        return
    if await already_settled(msg, state, data):
        return
    is_photo = bool(msg.photo)
    file_id = msg.photo[-1].file_id if is_photo else msg.document.file_id
    db.touch_user(msg.from_user.id, msg.from_user.username)
    order_id = db.create_order(
        msg.from_user.id, msg.from_user.username, pack, data["ff_id"], file_id,
        data.get("player_name"), data.get("extra"),
    )
    if data.get("payment_id"):  # the bank SMS can still confirm this order by itself
        db.link_payment(data["payment_id"], order_id)
    await state.clear()
    await msg.answer(
        f"✅ Buyurtma <b>#{order_id}</b> qabul qilindi!\n"
        f"To'lov tekshirilgach {item_word(pack)} akkauntingizga tushadi. Odatda 5–30 daqiqa.",
        reply_markup=main_kb(msg.from_user.id),
    )
    o = db.order(order_id)
    for admin in ADMIN_IDS:
        try:
            send = bot.send_photo if is_photo else bot.send_document
            await send(admin, file_id, caption=order_text(o),
                       reply_markup=admin_kb(order_id, "pending"))
        except Exception as e:  # admin blocked the bot, etc.
            logging.warning("Could not notify admin %s: %s", admin, e)


async def already_settled(msg: Message, state: FSMContext, data: dict) -> bool:
    """The SMS confirmed this checkout before the receipt arrived: don't make a 2nd order."""
    p = db.payment(data["payment_id"]) if data.get("payment_id") else None
    if not p or p["status"] != "matched":
        return False
    await state.clear()
    what = "Buyurtma" if p["kind"] == "order" else "To'ldirish"
    await msg.answer(f"✅ {what} <b>#{p['ref']}</b> to'lovi allaqachon avtomatik tasdiqlangan. "
                     "Chek kerak emas.", reply_markup=main_kb(msg.from_user.id))
    return True


@router.message(Buy.receipt)
async def receipt_not_photo(msg: Message):
    await msg.answer("Iltimos, to'lov chekini <b>rasm</b> ko'rinishida yuboring 📸")


# ---------------- admin side ----------------

async def _edit(cb: CallbackQuery, text: str, kb):
    """Edit an admin card whether it is a photo (receipt) or a plain text message."""
    try:
        if cb.message.photo or cb.message.document:
            await cb.message.edit_caption(caption=text, reply_markup=kb)
        else:
            await cb.message.edit_text(text, reply_markup=kb)
    except Exception as e:
        logging.warning("Could not edit admin message: %s", e)


async def _change(cb: CallbackQuery, bot: Bot, new: str, expected: tuple, user_msg: str):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    order_id = int(cb.data.split(":")[1])
    if not db.set_status(order_id, new, expected):
        await cb.answer("Bu buyurtma allaqachon o'zgartirilgan", show_alert=True)
        return False
    o = db.order(order_id)
    await _edit(cb, order_text(o), admin_kb(order_id, new))
    try:
        await bot.send_message(o["user_id"], user_msg.format(id=order_id))
    except Exception as e:
        logging.warning("Could not notify user %s: %s", o["user_id"], e)
    await cb.answer("Saqlandi")
    return True


@router.callback_query(F.data.startswith("ok:"))
async def approve(cb: CallbackQuery, bot: Bot):
    ok = await _change(cb, bot, "paid", ("pending",),
                       "✅ Buyurtma #{id}: to'lovingiz tasdiqlandi. Tez orada akkauntingizga tushadi!")
    if ok and yp:
        order_id = int(cb.data.split(":")[1])
        pack = db.any_pack(db.order(order_id)["pack_id"])
        if pack and pack["yupay_sku_id"]:
            start_delivery(bot, order_id)


@router.callback_query(F.data.startswith("no:"))
async def reject(cb: CallbackQuery, bot: Bot):
    contact = f" @{SUPPORT}" if SUPPORT else ""
    await _change(cb, bot, "rejected", ("pending",),
                  "❌ Buyurtma #{id}: to'lov topilmadi. Savol bo'lsa yozing:" + contact)


@router.callback_query(F.data.startswith("done:"))
async def delivered(cb: CallbackQuery, bot: Bot):
    o = db.order(int(cb.data.split(":")[1]))
    voucher = is_voucher(db.any_pack(o["pack_id"])) if o else False
    await _change(cb, bot, "done", ("paid",),
                  "🎟 Buyurtma #{id} bajarildi — promokodni admin shu chatga yuboradi."
                  if voucher else
                  "🎁 Buyurtma #{id} akkauntingizga yuborildi! Xaridingiz uchun rahmat 💎")


@router.message(Command("orders"))
async def admin_orders(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    rows = db.open_orders()
    if not rows:
        await msg.answer("Ochiq buyurtmalar yo'q ✅")
        return
    for o in rows:
        await msg.answer(order_text(o), reply_markup=admin_kb(o["id"], o["status"]))


def profit_rows(since: int = 0):
    """Delivered orders with their pack's YuPay cost (NULL for hand-delivered packs)."""
    return db.done_orders_with_cost(since)


def profit_block(name: str, since: int) -> str:
    rows = profit_rows(since)
    known = [r for r in rows if r["yupay_price"]]
    revenue = sum(r["price"] for r in rows)
    cost = sum(float(r["yupay_price"]) * USD_RATE for r in known)
    profit = sum(r["price"] for r in known) - cost
    pct = f" ({profit / cost * 100:.0f}%)" if cost else ""
    games: dict = {}
    for r in known:
        g = games.setdefault(r["game"] or "Free Fire", [0, 0.0])
        g[0] += 1
        g[1] += r["price"] - float(r["yupay_price"]) * USD_RATE
    top = sorted(games.items(), key=lambda kv: -kv[1][1])[:5]
    return (f"<b>{name}</b>\n"
            f"📦 Yetkazilgan: {len(rows)} ta\n"
            f"💵 Tushum: {som(revenue)}\n"
            f"🏷 YuPay xarajati: {som(round(cost))}\n"
            f"💰 <b>Foyda: {som(round(profit))}</b>{pct}"
            + (f"\n⚠️ {len(rows) - len(known)} ta qo'lda yetkazilgan buyurtmaning tannarxi "
               "noma'lum — foydaga kiritilmadi" if len(known) < len(rows) else "")
            + "".join(f"\n   • {esc(g)}: {n} ta → {som(round(v))}" for g, (n, v) in top))


@router.message(Command("foyda"))
async def foyda(msg: Message, command: CommandObject):
    """/foyda — profit today / this month / all time.
    /foyda O'YIN — how much each pack of a game earns at today's price and cost."""
    if not is_admin(msg.from_user.id):
        return
    q = (command.args or "").strip()
    if q:
        name = next((g for g in db.games() if g.lower() == q.lower()), None)
        name = name or next((g for g in db.games() if q.lower() in g.lower()), None)
        packs = db.packs(name) if name else (db.packs(None) if q.lower() in ("ff", "free fire") else [])
        if not packs:
            await msg.answer(f"«{esc(q)}» topilmadi. Masalan: <code>/foyda Standoff</code>")
            return
        lines = []
        for p in packs:
            if not p["yupay_price"]:
                lines.append(f"• <code>{p['id']}</code> {esc(p['title'])}: {som(p['price'])} "
                             "— tannarx noma'lum (qo'lda)")
                continue
            cost = float(p["yupay_price"]) * USD_RATE
            gain = p["price"] - cost
            mark = "🟢" if gain > 0 else "🔴"
            lines.append(f"{mark} <code>{p['id']}</code> {esc(p['title'])}: {som(p['price'])} − "
                         f"{som(round(cost))} = <b>{som(round(gain))}</b> ({gain / cost * 100:.0f}%)")
        text = (f"💰 <b>{esc(name or 'Free Fire')}</b> — har bir sotuvdan foyda\n"
                f"(narx − YuPay tannarxi × {USD_RATE:g})\n\n" + "\n".join(lines)
                + "\n\nNarxni o'zgartirish: <code>/setprice ID NARX</code>")
        for i in range(0, len(text), 4000):
            await msg.answer(text[i:i + 4000])
        return
    now = time.time()
    lt = time.localtime(now)
    day0 = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    mon0 = int(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))
    await msg.answer(
        "📊 <b>Foyda hisoboti</b>\n\n" + profit_block("Bugun", day0) + "\n\n"
        + profit_block("Shu oy", mon0) + "\n\n" + profit_block("Hammasi", 0)
        + f"\n\nℹ️ Tannarx = paketning hozirgi YuPay narxi × {USD_RATE:g} so'm "
          "(.env: USD_RATE). Bekor qilingan/qaytarilgan buyurtmalar kirmaydi.\n"
          "Paketlar bo'yicha: <code>/foyda Standoff</code>, <code>/foyda ff</code>")


@router.message(Command("stats"))
async def admin_stats(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    now = time.time()
    lt = time.localtime(now)
    day_start = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    month_start = int(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))
    d, m, a = db.stats(day_start), db.stats(month_start), db.stats(0)
    names = {"card": "💳 karta", "balance": "💰 balans", "stars": "⭐ Stars",
             "click": "🔵 CLICK"}

    def split(since):
        by, stars = db.stats_by_method(since)
        parts = [f"{names.get(k, k)}: {n} ta — {som(t)}" for k, (n, t) in sorted(by.items())]
        if stars:
            parts.append(f"⭐ olingan: {stars} Stars")
        return ("\n   " + "\n   ".join(parts)) if parts else ""

    await msg.answer(
        "📊 <b>Savdo (yetkazilgan buyurtmalar)</b>\n\n"
        f"Bugun: {d['n']} ta — {som(d['total'])}{split(day_start)}\n"
        f"Shu oy: {m['n']} ta — {som(m['total'])}{split(month_start)}\n"
        f"Jami: {a['n']} ta — {som(a['total'])}"
    )


@router.message(Command("packs"))
async def admin_packs(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    lines = [f"<code>{p['id']}</code> · {esc(p['title'])} — {som(p['price'])}" for p in db.packs(None)]
    for game in db.games():
        lines.append(f"\n🎮 <b>{esc(game)}</b>")
        lines += [f"<code>{p['id']}</code> · {esc(p['title'])} — {som(p['price'])}"
                  for p in db.packs(game)]
    chunk = "📋 <b>Paketlar</b> (chapdagi raqam — ID):\n"
    for line in lines:
        if len(chunk) + len(line) > 3800:
            await msg.answer(chunk)
            chunk = ""
        chunk += "\n" + line
    await msg.answer(
        chunk + "\n\n"
        "Narxni o'zgartirish: <code>/setprice ID NARX</code>\n"
        "Qo'shish: <code>/addpack ALMAZ NARX</code> yoki <code>/addpack ALMAZ NARX Nomi</code>\n"
        "O'chirish: <code>/delpack ID</code>"
    )


@router.message(Command("setprice"))
async def admin_setprice(msg: Message, command: CommandObject):
    if not is_admin(msg.from_user.id):
        return
    try:
        pack_id, price = (int(x) for x in (command.args or "").split())
    except ValueError:
        await msg.answer("Format: <code>/setprice ID NARX</code>, masalan <code>/setprice 1 13000</code>")
        return
    ok = db.set_price(pack_id, price)
    catalog_changed()
    await msg.answer(f"✅ Narx yangilandi: {som(price)}" if ok else "Bunday paket yo'q")


@router.message(Command("ustama"))
async def admin_markup(msg: Message, command: CommandObject):
    """/ustama Standoff 3 — reprice ONE game's YuPay-linked packs at 3 % over cost."""
    if not is_admin(msg.from_user.id):
        return
    parts = (command.args or "").rsplit(maxsplit=1)
    try:
        q, pct = parts[0].strip(), float(parts[1].rstrip("%"))
        assert 0 <= pct <= 100
    except (IndexError, ValueError, AssertionError):
        await msg.answer("Format: <code>/ustama O'YIN FOIZ</code>, masalan "
                         "<code>/ustama Standoff 3</code> (tannarxdan 3% yuqori)")
        return
    name = next((g for g in db.games() if g.lower() == q.lower()), None) \
        or next((g for g in db.games() if q.lower() in g.lower()), None)
    if not name:
        await msg.answer(f"«{esc(q)}» topilmadi.")
        return
    lines = []
    for p in db.packs(name):
        if not p["yupay_price"]:
            continue
        new = auto_price(p["yupay_price"], pct)
        db.set_price(p["id"], new)
        lines.append(f"• {esc(p['title'])}: {som(p['price'])} → <b>{som(new)}</b>")
    catalog_changed()
    await msg.answer(f"✅ <b>{esc(name)}</b>: tannarx + {pct:g}%\n" + "\n".join(lines)
                     + "\n\nFoyda: <code>/foyda " + esc(name) + "</code>" if lines
                     else "Bu o'yinda YuPay'ga ulangan paket yo'q.")


@router.message(Command("addpack"))
async def admin_addpack(msg: Message, command: CommandObject):
    if not is_admin(msg.from_user.id):
        return
    parts = (command.args or "").split(maxsplit=2)
    try:
        diamonds, price = int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        await msg.answer("Format: <code>/addpack ALMAZ NARX [Nomi]</code>, masalan <code>/addpack 210 25000</code>")
        return
    title = parts[2] if len(parts) > 2 else f"{diamonds} 💎"
    pack_id = db.add_pack(title, diamonds, price)
    catalog_changed()
    await msg.answer(f"✅ Qo'shildi: <code>{pack_id}</code> · {esc(title)} — {som(price)}")


@router.message(Command("addgame"))
async def admin_addgame(msg: Message, command: CommandObject):
    """/addgame O'yin | Paket nomi | NARX [| So'raladigan maydon]

    A pack for a game YuPay does not sell (e.g. Standoff 2). Orders for it are
    delivered by hand: the admin gets the order with the player ID and marks it done.
    """
    if not is_admin(msg.from_user.id):
        return
    parts = [x.strip() for x in (command.args or "").split("|")]
    try:
        game, title, price = parts[0], parts[1], int(parts[2].replace(" ", ""))
        if not game or not title or price <= 0:
            raise ValueError
    except (IndexError, ValueError):
        await msg.answer(
            "Format: <code>/addgame O'yin | Paket nomi | NARX</code>\n"
            "Masalan: <code>/addgame Standoff 2 | 100 Gold | 15000</code>\n"
            "Boshqa maydon so'rash: <code>/addgame Standoff 2 | 100 Gold | 15000 | Player ID</code>")
        return
    if game.lower() in ("free fire", "ff"):
        await msg.answer("Free Fire uchun <code>/addpack</code> dan foydalaning.")
        return
    label = parts[3] if len(parts) > 3 and parts[3] else "Player ID"
    known = next((g for g in db.games() if g.lower() == game.lower()), None)
    pack_id = db.add_game_pack(known or game, title, price, label)
    catalog_changed()
    await msg.answer(
        f"✅ Qo'shildi: <code>{pack_id}</code> · 🎮 {esc(known or game)} · {esc(title)} — {som(price)}\n"
        f"Mijozdan so'raladi: {esc(label)}\n\n"
        "⚠️ Bu paket YuPay'ga ulanmagan: buyurtma kelganda uni o'zingiz yetkazib, "
        "✅ Bajarildi ni bosasiz.\n"
        f"Rasm qo'yish: <code>/rasm {esc(known or game)} | https://...png</code>")


@router.message(Command("delpack"))
async def admin_delpack(msg: Message, command: CommandObject):
    if not is_admin(msg.from_user.id):
        return
    try:
        pack_id = int((command.args or "").strip())
    except ValueError:
        await msg.answer("Format: <code>/delpack ID</code>")
        return
    await msg.answer("🗑 O'chirildi" if db.delete_pack(pack_id) else "Bunday paket yo'q")
    catalog_changed()


@router.message(Command("admin"))
async def admin_help(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    await msg.answer(
        "🛠 <b>Admin buyruqlari</b>\n"
        "(qulayroq: pastdagi «🛠 Admin panel» tugmasi)\n\n"
        "/orders — ochiq buyurtmalar\n"
        "/stats — savdo statistikasi\n"
        "/foyda — foyda hisoboti; /foyda O'YIN — har paketdan foyda\n"
        "/ustama O'YIN FOIZ — bitta o'yin narxini tannarx + FOIZ qilish\n"
        "/packs — paketlar va narxlar\n"
        "/setprice ID NARX — narxni o'zgartirish\n"
        "/addpack ALMAZ NARX [Nomi] — paket qo'shish\n"
        "/addgame O'yin | Paket | NARX — YuPay'da yo'q o'yin (qo'lda yetkaziladi)\n"
        "/delpack ID — paketni o'chirish\n\n"
        "🤖 /yupay — YuPay balansi va avtomatik yetkazish\n"
        "🎮 /yupay_import [ustama%] — barcha o'yinlarni qo'shish\n"
        "💰 /topups — kutilayotgan to'ldirishlar\n"
        "✍️ /addbal USER_ID SUMMA — mijoz balansini tuzatish"
    )


# ---------------- admin panel (buttons) ----------------

PANEL_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="📋 Ochiq buyurtmalar", callback_data="ap:orders")],
    [InlineKeyboardButton(text="💰 Kutilayotgan to'ldirishlar", callback_data="ap:topups")],
    [InlineKeyboardButton(text="📊 Statistika", callback_data="ap:stats")],
    [InlineKeyboardButton(text="💰 Narxlarni boshqarish", callback_data="ap:prices")],
    [InlineKeyboardButton(text="➕ Yangi paket", callback_data="ap:add")],
    [InlineKeyboardButton(text="📢 Hammaga xabar yuborish", callback_data="ap:bc")],
])
BACK_ROW = [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="ap:menu")]


def stats_text() -> str:
    lt = time.localtime()
    day_start = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    month_start = int(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))
    d, m, a = db.stats(day_start), db.stats(month_start), db.stats(0)
    return (
        "📊 <b>Savdo (yetkazilgan buyurtmalar)</b>\n\n"
        f"Bugun: {d['n']} ta — {som(d['total'])}\n"
        f"Shu oy: {m['n']} ta — {som(m['total'])}\n"
        f"Jami: {a['n']} ta — {som(a['total'])}\n\n"
        f"👥 Bot foydalanuvchilari: {db.user_count()} ta\n"
        f"⏳ Ochiq buyurtmalar: {len(db.open_orders())} ta\n"
        f"💰 Kutilayotgan to'ldirishlar: {len(db.open_topups())} ta\n"
        f"👛 Mijozlar balanslari jami: {som(db.total_balances())}"
    )


def prices_kb(game_idx: int | None = None) -> InlineKeyboardMarkup:
    """Packs of one game (index into db.games(); None = Free Fire). With other games
    imported, the Free Fire list also offers buttons to open each game's list."""
    games = db.games()
    game = games[game_idx] if game_idx is not None and game_idx < len(games) else None
    rows = [[InlineKeyboardButton(text=f"{p['title']} — {som(p['price'])}"[:60],
                                  callback_data=f"ap:pk:{p['id']}")] for p in db.packs(game)][:90]
    if game is None:
        rows += [[InlineKeyboardButton(text=f"🎮 {g}", callback_data=f"ap:pg:{i}")]
                 for i, g in enumerate(games)]
        return InlineKeyboardMarkup(inline_keyboard=rows + [BACK_ROW])
    return InlineKeyboardMarkup(inline_keyboard=rows + [[InlineKeyboardButton(
        text="⬅️ Orqaga", callback_data="ap:prices")]])


@router.message(F.text == BTN_ADMIN)
@router.message(Command("panel"))
async def panel(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    await state.clear()
    await msg.answer("🛠 <b>Admin panel</b>", reply_markup=PANEL_KB)


@router.callback_query(F.data.startswith("ap:"))
async def panel_cb(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    parts = cb.data.split(":")
    action = parts[1]
    if action == "menu":
        await state.clear()
        await cb.message.edit_text("🛠 <b>Admin panel</b>", reply_markup=PANEL_KB)
    elif action == "topups":
        rows = db.open_topups()
        if not rows:
            await cb.answer("Kutilayotgan to'ldirishlar yo'q ✅", show_alert=True)
            return
        for t in rows:
            await cb.message.answer(topup_admin_text(t), reply_markup=topup_kb(t["id"]))
    elif action == "stats":
        await cb.message.edit_text(stats_text(), reply_markup=InlineKeyboardMarkup(inline_keyboard=[BACK_ROW]))
    elif action == "orders":
        rows = db.open_orders()
        if not rows:
            await cb.answer("Ochiq buyurtmalar yo'q ✅", show_alert=True)
            return
        for o in rows:
            await cb.message.answer(order_text(o), reply_markup=admin_kb(o["id"], o["status"]))
    elif action == "prices":
        await state.clear()
        await cb.message.edit_text("💰 Qaysi paketni o'zgartirasiz?", reply_markup=prices_kb())
    elif action == "pg":
        games = db.games()
        i = int(parts[2])
        name = games[i] if i < len(games) else "?"
        await cb.message.edit_text(f"🎮 <b>{esc(name)}</b> — qaysi paket?", reply_markup=prices_kb(i))
    elif action == "pk":
        p = db.pack(int(parts[2]))
        if not p:
            await cb.answer("Paket topilmadi", show_alert=True)
            return
        await cb.message.edit_text(
            f"📦 <b>{esc(p['title'])}</b>\n💰 Narx: {som(p['price'])}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="✏️ Narxni o'zgartirish", callback_data=f"ap:ep:{p['id']}")],
                [InlineKeyboardButton(text="🗑 O'chirish", callback_data=f"ap:dp:{p['id']}")],
                [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="ap:prices")],
            ]),
        )
    elif action == "ep":
        await state.set_state(Admin.price)
        await state.update_data(pack_id=int(parts[2]))
        await cb.message.answer("Yangi narxni so'mda yozing (faqat raqam), masalan: <code>13000</code>",
                                reply_markup=CANCEL_KB)
    elif action == "dp":
        await cb.message.edit_text(
            "Rostdan o'chirilsinmi?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🗑 Ha, o'chir", callback_data=f"ap:dy:{parts[2]}"),
                InlineKeyboardButton(text="⬅️ Yo'q", callback_data=f"ap:pk:{parts[2]}"),
            ]]),
        )
    elif action == "dy":
        db.delete_pack(int(parts[2]))
        catalog_changed()
        await cb.message.edit_text("🗑 O'chirildi. Qaysi paketni o'zgartirasiz?", reply_markup=prices_kb())
    elif action == "add":
        await state.set_state(Admin.new_title)
        await cb.message.answer("Yangi paket nomini yozing, masalan: <code>210 💎</code>",
                                reply_markup=CANCEL_KB)
    elif action == "bc":
        await state.set_state(Admin.broadcast)
        await cb.message.answer(
            f"📢 Xabarni yuboring (matn, rasm yoki video). U {db.user_count()} ta foydalanuvchiga boradi.",
            reply_markup=CANCEL_KB)
    await cb.answer()


def _parse_price(text) -> int | None:
    t = (text or "").replace(" ", "").replace("so'm", "").replace("som", "")
    return int(t) if t.isdigit() and int(t) > 0 else None


@router.message(Admin.price)
async def admin_price(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    price = _parse_price(msg.text)
    if price is None:
        await msg.answer("Faqat raqam yozing, masalan: <code>13000</code>")
        return
    data = await state.get_data()
    await state.clear()
    ok = db.set_price(data["pack_id"], price)
    catalog_changed()
    await msg.answer(f"✅ Narx yangilandi: {som(price)}" if ok else "Paket topilmadi",
                     reply_markup=main_kb(msg.from_user.id))
    await msg.answer("💰 Qaysi paketni o'zgartirasiz?", reply_markup=prices_kb())


@router.message(Admin.new_title)
async def admin_new_title(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    title = (msg.text or "").strip()
    if not title:
        await msg.answer("Nomini matn ko'rinishida yozing")
        return
    await state.update_data(title=title)
    await state.set_state(Admin.new_price)
    await msg.answer("Narxini so'mda yozing, masalan: <code>25000</code>")


@router.message(Admin.new_price)
async def admin_new_price(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    price = _parse_price(msg.text)
    if price is None:
        await msg.answer("Faqat raqam yozing, masalan: <code>25000</code>")
        return
    data = await state.get_data()
    await state.clear()
    title = data["title"]
    digits = "".join(ch for ch in title.split()[0] if ch.isdigit()) if title.split() else ""
    db.add_pack(title, int(digits) if digits else 0, price)
    catalog_changed()
    await msg.answer(f"✅ Qo'shildi: {esc(title)} — {som(price)}", reply_markup=main_kb(msg.from_user.id))


@router.message(Admin.broadcast)
async def admin_broadcast(msg: Message, state: FSMContext, bot: Bot):
    if not is_admin(msg.from_user.id):
        return
    await state.clear()
    ids = db.user_ids()
    await msg.answer(f"📤 Yuborilmoqda... ({len(ids)} ta)", reply_markup=main_kb(msg.from_user.id))
    sent = failed = 0
    for uid in ids:
        try:
            await bot.copy_message(uid, msg.chat.id, msg.message_id)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)  # stay under Telegram's rate limit
    await msg.answer(f"✅ Yuborildi: {sent} ta\n❌ Yetmadi: {failed} ta (botni bloklaganlar)")


# ---------------- balance & top-ups ----------------

def _parse_amount(text) -> int | None:
    t = (text or "").lower().replace(" ", "").replace("so'm", "").replace("som", "").replace("sum", "")
    t = t.replace("k", "000") if t.endswith("k") and t[:-1].isdigit() else t
    return int(t) if t.isdigit() else None


def balance_text(user_id: int) -> str:
    lines = [f"👛 <b>Balansingiz: {som(db.balance(user_id))}</b>\n",
             "Balansni to'ldirib, keyin istalgan paketni bir bosishda sotib olasiz — "
             "chek kutilmaydi, almaz darhol yuboriladi ⚡"]
    lines.append("\n💳 To'lovlar tarixi do'kon ilovasida: «🛍 Do'konni ochish» → Balans.")
    return "\n".join(lines)


BAL_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="➕ Hisobni to'ldirish", callback_data="bal:top")],
])
AMOUNTS = [20000, 50000, 100000, 200000, 500000]


@router.message(F.text == BTN_BALANCE)
@router.message(Command("balance"))
async def balance_menu(msg: Message, state: FSMContext):
    await state.clear()
    db.touch_user(msg.from_user.id, msg.from_user.username)
    await msg.answer(balance_text(msg.from_user.id), reply_markup=BAL_KB)


@router.callback_query(F.data == "bal:top")
async def topup_start(cb: CallbackQuery, state: FSMContext):
    await state.set_state(Topup.amount)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=som(a), callback_data=f"bal:amt:{a}") for a in AMOUNTS[:3]],
        [InlineKeyboardButton(text=som(a), callback_data=f"bal:amt:{a}") for a in AMOUNTS[3:]],
    ])
    await cb.message.answer(
        f"Qancha so'm to'ldirasiz? Tugmani tanlang yoki summani yozing "
        f"(kamida {som(MIN_TOPUP)}):", reply_markup=kb)
    await cb.message.answer("Masalan: <code>75000</code>", reply_markup=CANCEL_KB)
    await cb.answer()


async def ask_topup_receipt(msg: Message, state: FSMContext, amount: int):
    if amount < MIN_TOPUP or amount > 50_000_000:
        await state.set_state(Topup.amount)
        await msg.answer(f"Summa kamida {som(MIN_TOPUP)} bo'lishi kerak. Qaytadan yozing:",
                         reply_markup=CANCEL_KB)
        return
    await state.set_state(Topup.receipt)
    await state.update_data(topup_amount=amount)
    pay_amount = await reserve_payment(msg.chat, state, "topup", amount, {})
    if pay_amount:
        await msg.answer(
            f"➕ <b>Hisobni to'ldirish</b>\n\n{card_text()}" + auto_pay_text(pay_amount)
            + f"\n\nBalansingizga o'tkazgan summangiz to'liq ({som(pay_amount)}) tushadi.",
            reply_markup=CANCEL_KB)
        await offer_click_topup(msg, amount)
        return
    await msg.answer(
        f"➕ <b>Hisobni to'ldirish: {som(amount)}</b>\n\n{card_text()}\n\n"
        f"Aynan <b>{som(amount)}</b> o'tkazing va <b>chek rasmini</b> shu yerga yuboring 📸\n"
        "Tekshirilgach summa balansingizga tushadi.", reply_markup=CANCEL_KB)
    await offer_click_topup(msg, amount)


async def offer_click_topup(msg: Message, amount: int):
    if click_allowed(msg.chat.id):
        await msg.answer("🔵 Yoki <b>CLICK</b> bilan to'lang — chek kerak emas, summa darhol "
                         "balansingizga tushadi.",
                         reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                             text=f"🔵 CLICK bilan to'ldirish · {som(amount)}",
                             callback_data="clicktu")]]))


@router.callback_query(F.data.startswith("bal:amt:"))
async def topup_amount_btn(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await ask_topup_receipt(cb.message, state, int(cb.data.split(":")[2]))


@router.message(Topup.amount)
async def topup_amount_text(msg: Message, state: FSMContext):
    amount = _parse_amount(msg.text)
    if amount is None:
        await msg.answer("Faqat raqam yozing, masalan: <code>50000</code>")
        return
    await ask_topup_receipt(msg, state, amount)


def topup_admin_text(t) -> str:
    who = f"@{esc(t['username'])}" if t["username"] else f"id {t['user_id']}"
    return (f"💰 <b>Hisob to'ldirish #{t['id']}</b>\n👤 {who} (<code>{t['user_id']}</code>)\n"
            f"💵 Summa: <b>{som(t['amount'])}</b>\n"
            f"📌 Holat: {TOPUP_LABELS.get(t['status'], t['status'])}\n"
            f"👛 Joriy balans: {som(db.balance(t['user_id']))}")


def topup_kb(topup_id: int):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Pul keldi", callback_data=f"tu:ok:{topup_id}"),
        InlineKeyboardButton(text="❌ Rad etish", callback_data=f"tu:no:{topup_id}"),
    ]])


@router.message(Topup.receipt, F.photo | F.document)
async def topup_receipt(msg: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    amount = data.get("topup_amount")
    if not amount:
        await state.clear()
        await msg.answer("Qaytadan boshlang.", reply_markup=main_kb(msg.from_user.id))
        return
    if await already_settled(msg, state, data):
        return
    is_photo = bool(msg.photo)
    file_id = msg.photo[-1].file_id if is_photo else msg.document.file_id
    tid = db.create_topup(msg.from_user.id, msg.from_user.username, amount, file_id)
    if data.get("payment_id"):
        db.link_payment(data["payment_id"], tid)
    await state.clear()
    await msg.answer(f"✅ So'rov <b>#{tid}</b> qabul qilindi. To'lov tekshirilgach "
                     f"{som(amount)} balansingizga tushadi.", reply_markup=main_kb(msg.from_user.id))
    t = db.topup(tid)
    for admin in ADMIN_IDS:
        try:
            send = bot.send_photo if is_photo else bot.send_document
            await send(admin, file_id, caption=topup_admin_text(t), reply_markup=topup_kb(tid))
        except Exception as e:
            logging.warning("Could not notify admin %s: %s", admin, e)


@router.message(Topup.receipt)
async def topup_receipt_not_photo(msg: Message):
    await msg.answer("Iltimos, to'lov chekini <b>rasm</b> ko'rinishida yuboring 📸")


@router.callback_query(F.data.startswith("tu:"))
async def topup_decide(cb: CallbackQuery, bot: Bot):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    _, action, tid = cb.data.split(":")
    tid = int(tid)
    ok = db.approve_topup(tid) if action == "ok" else db.reject_topup(tid)
    if not ok:
        await cb.answer("Bu so'rov allaqachon ko'rib chiqilgan", show_alert=True)
        return
    t = db.topup(tid)
    await _edit(cb, topup_admin_text(t), None)
    if action == "ok":
        text = (f"✅ Balansingizga <b>{som(t['amount'])}</b> tushdi!\n"
                f"👛 Balans: <b>{som(db.balance(t['user_id']))}</b>\n\n"
                "Endi paketni tanlab, balansdan bir bosishda to'lashingiz mumkin 💎")
    else:
        contact = f" @{SUPPORT}" if SUPPORT else ""
        text = f"❌ To'ldirish #{tid}: to'lov topilmadi. Savol bo'lsa yozing:{contact}"
    try:
        await bot.send_message(t["user_id"], text, reply_markup=main_kb(t["user_id"]))
    except Exception as e:
        logging.warning("Could not notify user %s: %s", t["user_id"], e)
    await cb.answer("Saqlandi")


@router.callback_query(F.data.startswith("rf:"))
async def refund_cb(cb: CallbackQuery, bot: Bot):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    order_id = int(cb.data.split(":")[1])
    o = db.order(order_id)
    if not o or o["paid_with"] != "balance" or not db.refund_order(order_id):
        await cb.answer("Qaytarib bo'lmaydi (holati o'zgargan)", show_alert=True)
        return
    o = db.order(order_id)
    await _edit(cb, order_text(o), None)
    try:
        await bot.send_message(o["user_id"], (
            f"↩️ Buyurtma #{order_id} bekor qilindi, {som(o['price'])} balansingizga qaytarildi.\n"
            f"👛 Balans: {som(db.balance(o['user_id']))}"), reply_markup=main_kb(o["user_id"]))
    except Exception as e:
        logging.warning("Could not notify user %s: %s", o["user_id"], e)
    await cb.answer("Balansga qaytarildi")


@router.message(Command("addbal"))
async def admin_addbal(msg: Message, command: CommandObject, bot: Bot):
    if not is_admin(msg.from_user.id):
        return
    try:
        uid, amount = (int(x) for x in (command.args or "").split())
    except ValueError:
        await msg.answer("Format: <code>/addbal USER_ID SUMMA</code> (ayirish uchun minus: -5000)")
        return
    bal = db.ledger_add(uid, amount, "admin")
    await msg.answer(f"✅ {uid}: {'+' if amount > 0 else ''}{som(amount)}. Yangi balans: {som(bal)}")
    try:
        await bot.send_message(uid, f"👛 Balansingiz o'zgardi: {'+' if amount > 0 else ''}{som(amount)}. "
                                    f"Joriy balans: <b>{som(bal)}</b>")
    except Exception:
        pass


@router.message(Command("topups"))
async def admin_topups(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    rows = db.open_topups()
    if not rows:
        await msg.answer("Kutilayotgan to'ldirishlar yo'q ✅")
        return
    for t in rows:
        await msg.answer(topup_admin_text(t), reply_markup=topup_kb(t["id"]))


# ---------------- CLICK (Telegram Payments, UZS) ----------------
# Same checks as Stars below: the invoice is stored first, pre_checkout re-checks it and only
# Telegram's successful_payment settles it, once. Refunds are made in the CLICK cabinet.

CLICK_PAYLOAD = "tc"
CLICK_INVOICE_HOURS = 24


def click_allowed(user_id: int) -> bool:
    return bool(CLICK_TOKEN) and (not CLICK_TEST or is_admin(user_id))


def click_note(o) -> str:
    cp = db.click_by_order(o["id"])
    return f" (🔵 CLICK {esc(cp['provider_charge_id'])})" if cp else " (🔵 CLICK)"


def _parse_click(payload: str):
    try:
        tag, cp_id, nonce = (payload or "").split(":")
        if tag == CLICK_PAYLOAD:
            return int(cp_id), nonce
    except ValueError:
        pass
    return None, None


@router.callback_query(F.data == "click")
async def click_cb(cb: CallbackQuery, state: FSMContext, bot: Bot):
    if await state.get_state() != Buy.receipt.state:
        await cb.answer("Buyurtma eskirgan, qaytadan tanlang", show_alert=True)
        return
    data = await state.get_data()
    pack = db.pack(data.get("pack_id") or 0)
    if not click_allowed(cb.from_user.id) or not pack or not data.get("ff_id"):
        await cb.answer("CLICK bilan to'lab bo'lmaydi", show_alert=True)
        return
    card = db.payment(data["payment_id"]) if data.get("payment_id") else None
    if card and card["status"] == "matched":
        await cb.answer("Bu buyurtma karta orqali allaqachon to'langan ✅", show_alert=True)
        return
    await cb.answer()
    cp = db.click_payment(data["click_id"]) if data.get("click_id") else None
    if not (cp and cp["status"] == "invoiced" and cp["price"] == pack["price"]
            and cp["pack_id"] == pack["id"] and cp["ff_id"] == data["ff_id"]):
        cp = db.click_payment(db.new_click_invoice(
            cb.from_user.id, cb.from_user.username, pack, data["ff_id"],
            data.get("player_name"), data.get("extra"), data.get("payment_id")))
        await state.update_data(click_id=cp["id"])
    who = data["ff_id"] + (f" ({data['player_name']})" if data.get("player_name") else "")
    await send_click_invoice(
        bot, cb.message.chat.id, cp, pack["title"],
        f"{pack['game'] or 'Free Fire'} · ID: {who}. To'lovdan so'ng avtomatik yuboriladi.")


async def send_click_invoice(bot: Bot, chat_id: int, cp, title: str, description: str):
    try:
        await bot.send_invoice(
            chat_id,
            title=title[:32],
            description=description[:255],
            payload=f"{CLICK_PAYLOAD}:{cp['id']}:{cp['nonce']}",
            provider_token=CLICK_TOKEN,
            currency="UZS",
            prices=[LabeledPrice(label=title[:32], amount=cp["price"] * 100)],
        )
    except TelegramBadRequest as e:  # e.g. below Telegram's minimum amount, or a bad token
        logging.warning("CLICK invoice refused: %s", e)
        why = f"\n\n🛠 Sabab (faqat adminga): <code>{esc(e.message)}</code>" if is_admin(chat_id) else ""
        await bot.send_message(chat_id, "❌ Bu summaga CLICK hisobi ochilmadi. "
                                        "Kartaga o'tkazib to'lang." + why)


@router.callback_query(F.data == "clicktu")
async def click_topup_cb(cb: CallbackQuery, state: FSMContext, bot: Bot):
    if await state.get_state() != Topup.receipt.state:
        await cb.answer("So'rov eskirgan, summani qaytadan tanlang", show_alert=True)
        return
    data = await state.get_data()
    amount = data.get("topup_amount")
    if not click_allowed(cb.from_user.id) or not amount:
        await cb.answer("CLICK bilan to'lab bo'lmaydi", show_alert=True)
        return
    card = db.payment(data["payment_id"]) if data.get("payment_id") else None
    if card and card["status"] == "matched":
        await cb.answer("Bu summa karta orqali allaqachon tushgan ✅", show_alert=True)
        return
    await cb.answer()
    cp = db.click_payment(data["click_id"]) if data.get("click_id") else None
    if not (cp and cp["status"] == "invoiced" and cp["pack_id"] == 0 and cp["price"] == amount):
        cp = db.click_payment(db.new_click_invoice(
            cb.from_user.id, cb.from_user.username,
            {"id": 0, "title": "Balansni to'ldirish", "price": amount}, "",
            card_payment_id=data.get("payment_id")))
        await state.update_data(click_id=cp["id"])
    await send_click_invoice(bot, cb.message.chat.id, cp, "Balansni to'ldirish",
                             f"Hisobingizga {som(amount)} tushadi.")


@pay_router.pre_checkout_query(F.invoice_payload.startswith(CLICK_PAYLOAD + ":"))
async def click_pre_checkout(q: PreCheckoutQuery):
    cp_id, nonce = _parse_click(q.invoice_payload)
    cp = db.click_payment(cp_id) if cp_id else None
    error = None
    if not click_allowed(q.from_user.id):
        error = "CLICK bilan to'lov o'chirilgan."
    elif q.currency != "UZS" or not cp or cp["nonce"] != nonce or cp["user_id"] != q.from_user.id:
        error = "Hisob-faktura topilmadi. Buyurtmani qaytadan bering."
    elif cp["status"] != "invoiced":
        error = "Bu buyurtma allaqachon to'langan yoki bekor qilingan."
    elif q.total_amount != cp["price"] * 100:
        error = "Summa mos kelmadi. Buyurtmani qaytadan bering."
    elif time.time() - cp["created_at"] > CLICK_INVOICE_HOURS * 3600:
        error = "Hisob-faktura eskirgan. Buyurtmani qaytadan bering."
    else:
        pack = db.pack(cp["pack_id"])
        card = db.payment(cp["card_payment_id"]) if cp["card_payment_id"] else None
        if cp["pack_id"] and (not pack or pack["price"] != cp["price"]):
            error = "Paket narxi o'zgargan yoki sotilmayapti. Qaytadan tanlang."
        elif card and card["status"] == "matched":
            error = "Bu buyurtma karta orqali allaqachon to'langan."
    if error:
        await q.answer(ok=False, error_message=error)
    else:
        await q.answer(ok=True)


@pay_router.message(F.successful_payment.currency == "UZS")
async def click_paid(msg: Message, bot: Bot):
    pay = msg.successful_payment
    uid = msg.from_user.id
    charge, provider = pay.telegram_payment_charge_id, pay.provider_payment_charge_id
    if CLICK_TEST:  # no real money: write nothing, or it could later buy real goods
        await msg.answer(f"🧪 Sinov to'lovi o'tdi ({som(pay.total_amount // 100)}). Haqiqiy pul "
                         "olinmadi: balans o'zgarmaydi va tovar yuborilmaydi.",
                         reply_markup=main_kb(uid))
        return
    cp_id, nonce = _parse_click(pay.invoice_payload)
    price = pay.total_amount // 100
    res = (db.settle_click_payment(cp_id, nonce, uid, price, charge, provider)
           if cp_id and pay.total_amount % 100 == 0 else None)
    if res is None:
        db.log_orphan_click_payment(uid, msg.from_user.username, price, charge, provider,
                                    pay.invoice_payload)
        await msg.answer("⚠️ To'lov qabul qilindi, lekin buyurtmaga mos kelmadi. Admin "
                         "tekshirib, pulni qaytaradi.", reply_markup=main_kb(uid))
        await _to_admins(bot, (
            f"⚠️ Mos kelmagan CLICK to'lovi: {som(price)} — "
            + (f"@{esc(msg.from_user.username)}" if msg.from_user.username else f"id {uid}")
            + f"\nCLICK ID: <code>{esc(provider)}</code>\n"
            "Buyurtma yaratilmadi. CLICK kabinetidan qaytaring."))
        return
    order_id, new = res  # for a top-up this is the top-up's id
    if not new:
        return
    if DP is not None:
        try:
            ctx = DP.fsm.get_context(bot=bot, chat_id=uid, user_id=uid)
            if (await ctx.get_data()).get("click_id") == cp_id:
                await ctx.clear()
        except Exception as e:
            logging.warning("Could not clear checkout of %s: %s", uid, e)
    if not db.click_payment(cp_id)["pack_id"]:
        await msg.answer(f"✅ Hisobingizga {som(price)} tushdi.\n"
                         f"👛 Balans: {som(db.balance(uid))}", reply_markup=main_kb(uid))
        await _to_admins(bot, f"🔵 CLICK bilan balans to'ldirildi: {som(price)} — id {uid}")
        return
    o = db.order(order_id)
    pack = db.any_pack(o["pack_id"])
    auto = bool(yp and pack and pack["yupay_sku_id"])
    await msg.answer(
        f"✅ {som(price)} qabul qilindi! Buyurtma <b>#{order_id}</b> to'landi.\n"
        + (f"⚡ {item_word(pack).capitalize()} yuborilmoqda, 1–5 daqiqada tushadi."
           if auto else f"{item_word(pack).capitalize()} tez orada yuboriladi."),
        reply_markup=main_kb(uid))
    await _to_admins(bot, "🔵 CLICK bilan to'landi\n\n" + order_text(o), admin_kb(order_id, "paid"))
    if auto:
        start_delivery(bot, order_id)


# ---------------- Telegram Stars (XTR) ----------------
# Flow: "⭐ Stars bilan to'lash" -> invoice (one row in star_payments, payload carries its id
# and a random nonce) -> pre_checkout_query re-checks everything within 10 s ->
# successful_payment is checked again and settled once (charge_id is UNIQUE) -> the order
# becomes 'paid' and goes to YuPay like any other; 'done' only when YuPay says delivered.
# A screenshot is never proof here: only Telegram's own successful_payment update is.

STAR_PAYLOAD = "tz"


def stars_price(pack) -> int | None:
    """Stars this pack costs, or None when Stars are off for it."""
    if not pack or STARS_RATE <= 0:
        return None
    if pack["stars"]:
        return int(pack["stars"])
    return max(1, math.ceil(pack["price"] / STARS_RATE))


def stars_note(o) -> str:
    sp = db.star_by_order(o["id"])
    if not sp:
        return " (⭐ Stars)"
    return f" (⭐ {sp['stars']} Stars" + (", qaytarilgan" if sp["status"] == "refunded" else "") + ")"


def stars_refund_rows(o) -> list:
    if not o or o["paid_with"] != "stars" or o["status"] != "paid":
        return []
    sp = db.star_by_order(o["id"])
    if not sp or sp["status"] != "paid":
        return []
    return [[InlineKeyboardButton(text=f"↩️ {sp['stars']} Stars'ni qaytarish",
                                  callback_data=f"srf:{sp['id']}")]]


def _parse_payload(payload: str):
    try:
        tag, sp_id, nonce = (payload or "").split(":")
        if tag == STAR_PAYLOAD:
            return int(sp_id), nonce
    except ValueError:
        pass
    return None, None


@router.callback_query(F.data == "stars")
async def stars_cb(cb: CallbackQuery, state: FSMContext, bot: Bot):
    if await state.get_state() != Buy.receipt.state:
        await cb.answer("Buyurtma eskirgan, qaytadan tanlang", show_alert=True)
        return
    data = await state.get_data()
    pack = db.pack(data.get("pack_id") or 0)
    stars = stars_price(pack)
    if not pack or not data.get("ff_id") or not stars:
        await cb.answer("Bu paketni Stars bilan to'lab bo'lmaydi", show_alert=True)
        return
    cp = db.payment(data["payment_id"]) if data.get("payment_id") else None
    if cp and cp["status"] == "matched":
        await cb.answer("Bu buyurtma karta orqali allaqachon to'langan ✅", show_alert=True)
        return
    await cb.answer()
    # Pressing twice re-sends the same invoice instead of opening a second one.
    sp = db.star_payment(data["star_id"]) if data.get("star_id") else None
    if not (sp and sp["status"] == "invoiced" and sp["stars"] == stars
            and sp["pack_id"] == pack["id"] and sp["ff_id"] == data["ff_id"]):
        sp_id, _ = db.new_star_invoice(cb.from_user.id, cb.from_user.username, pack, stars,
                                       data["ff_id"], data.get("player_name"), data.get("extra"),
                                       data.get("payment_id"))
        await state.update_data(star_id=sp_id)
        sp = db.star_payment(sp_id)
    who = data["ff_id"] + (f" ({data['player_name']})" if data.get("player_name") else "")
    await bot.send_invoice(
        cb.message.chat.id,
        title=pack["title"][:32],
        description=(f"{pack['game'] or 'Free Fire'} · ID: {who}. "
                     "To'lovdan so'ng avtomatik yuboriladi.")[:255],
        payload=f"{STAR_PAYLOAD}:{sp['id']}:{sp['nonce']}",
        currency="XTR",
        prices=[LabeledPrice(label=pack["title"][:32], amount=stars)],
    )


@pay_router.pre_checkout_query()
async def stars_pre_checkout(q: PreCheckoutQuery):
    """Last check before Telegram takes the Stars. Must answer within 10 seconds."""
    sp_id, nonce = _parse_payload(q.invoice_payload)
    sp = db.star_payment(sp_id) if sp_id else None
    error = None
    if q.currency != "XTR" or not sp or sp["nonce"] != nonce:
        error = "Hisob-faktura topilmadi. Buyurtmani qaytadan bering."
    elif sp["user_id"] != q.from_user.id:
        error = "Bu hisob-faktura boshqa foydalanuvchiniki."
    elif sp["status"] != "invoiced":
        error = "Bu buyurtma allaqachon to'langan yoki bekor qilingan."
    elif q.total_amount != sp["stars"]:
        error = "Summa mos kelmadi. Buyurtmani qaytadan bering."
    elif time.time() - sp["created_at"] > STARS_INVOICE_HOURS * 3600:
        error = "Hisob-faktura eskirgan. Buyurtmani qaytadan bering."
    elif not db.pack(sp["pack_id"]):
        error = "Bu paket endi sotilmayapti."
    else:
        cp = db.payment(sp["card_payment_id"]) if sp["card_payment_id"] else None
        if cp and cp["status"] == "matched":
            error = "Bu buyurtma karta orqali allaqachon to'langan."
    if error:
        await q.answer(ok=False, error_message=error)
    else:
        await q.answer(ok=True)


@pay_router.message(F.successful_payment)
async def stars_paid(msg: Message, bot: Bot):
    pay = msg.successful_payment
    uid = msg.from_user.id
    if pay.currency != "XTR":
        logging.warning("Ignoring non-Stars payment %s", pay.currency)
        return
    charge = pay.telegram_payment_charge_id
    sp_id, nonce = _parse_payload(pay.invoice_payload)
    res = (db.settle_star_payment(sp_id, nonce, uid, pay.total_amount, charge)
           if sp_id else None)
    if res is None:
        # Paid, but not for a live invoice of this user/amount: keep it and let an admin refund.
        db.log_orphan_star_payment(uid, msg.from_user.username, pay.total_amount, charge,
                                   pay.invoice_payload)
        row = db.star_by_charge(charge)
        await msg.answer("⚠️ To'lov qabul qilindi, lekin buyurtmaga mos kelmadi. Admin "
                         "tekshirib, Stars'ni qaytaradi.", reply_markup=main_kb(uid))
        await _to_admins(bot, (
            f"⚠️ Mos kelmagan Stars to'lovi: {pay.total_amount} ⭐ — "
            + (f"@{esc(msg.from_user.username)}" if msg.from_user.username else f"id {uid}")
            + f"\nPayload: <code>{esc(pay.invoice_payload)}</code>\n"
            "Buyurtma yaratilmadi. Qaytarishingiz kerak."),
            InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text=f"↩️ {pay.total_amount} Stars'ni qaytarish",
                callback_data=f"srf:{row['id']}")]]) if row else None)
        return
    order_id, new = res
    if not new:
        return  # Telegram delivered the same payment twice: already handled
    if DP is not None:
        try:
            ctx = DP.fsm.get_context(bot=bot, chat_id=uid, user_id=uid)
            if (await ctx.get_data()).get("star_id") == sp_id:
                await ctx.clear()
        except Exception as e:
            logging.warning("Could not clear checkout of %s: %s", uid, e)
    o = db.order(order_id)
    pack = db.any_pack(o["pack_id"])
    auto = bool(yp and pack and pack["yupay_sku_id"])
    await msg.answer(
        f"✅ {pay.total_amount} ⭐ qabul qilindi! Buyurtma <b>#{order_id}</b> to'landi.\n"
        + (f"⚡ {item_word(pack).capitalize()} yuborilmoqda, 1–5 daqiqada tushadi."
           if auto else f"{item_word(pack).capitalize()} tez orada yuboriladi."),
        reply_markup=main_kb(uid))
    await _to_admins(bot, "⭐ Stars bilan to'landi\n\n" + order_text(o), admin_kb(order_id, "paid"))
    if auto:
        start_delivery(bot, order_id)


@router.callback_query(F.data.startswith("srf:"))
async def stars_refund(cb: CallbackQuery, bot: Bot):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    sp_id = int(cb.data.split(":")[1])
    if not db.star_refund_begin(sp_id):
        await cb.answer("Qaytarib bo'lmaydi: allaqachon qaytarilgan yoki yetkazilgan",
                        show_alert=True)
        return
    sp = db.star_payment(sp_id)
    try:
        await bot.refund_star_payment(user_id=sp["user_id"],
                                      telegram_payment_charge_id=sp["charge_id"])
    except Exception as e:
        db.star_refund_end(sp_id, False)
        await cb.answer(f"Telegram rad etdi: {e}"[:190], show_alert=True)
        return
    db.star_refund_end(sp_id, True)
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    what = f"Buyurtma #{sp['order_id']}" if sp["order_id"] else "To'lov"
    try:
        await bot.send_message(sp["user_id"], f"↩️ {what}: {sp['stars']} ⭐ hisobingizga qaytarildi.",
                               reply_markup=main_kb(sp["user_id"]))
    except Exception as e:
        logging.warning("Could not notify user %s: %s", sp["user_id"], e)
    await cb.answer("Stars qaytarildi")


@router.message(Command("stars"))
async def admin_stars(msg: Message, bot: Bot):
    if not is_admin(msg.from_user.id):
        return
    try:
        bal = await bot.get_my_star_balance()
        bal_text = f"{bal.amount} ⭐"
    except Exception as e:
        bal_text = f"olinmadi ({esc(e)})"
    labels = {"paid": "✅", "refunding": "⏳", "refunded": "↩️"}
    lines = [f"{labels.get(r['status'], r['status'])} {r['stars']} ⭐ · "
             + (f"#{r['order_id']}" if r["order_id"] else "buyurtmasiz")
             + f" · {esc(r['pack_title'][:30])}" for r in db.star_history()]
    await msg.answer(
        "⭐ <b>Telegram Stars</b>\n\n"
        f"Bot balansi: <b>{bal_text}</b>\n"
        + (f"Kurs: 1 ⭐ = {STARS_RATE:g} so'm (STARS_RATE)\n" if STARS_RATE > 0
           else "⚠️ O'chiq: .env ga STARS_RATE qo'ying\n")
        + "Paket narxini o'zgartirish: <code>/setstars ID STARS</code> (0 — avtomatik)\n\n"
        + ("<b>Oxirgi to'lovlar:</b>\n" + "\n".join(lines) if lines else "Hali to'lov yo'q."))


@router.message(Command("setstars"))
async def admin_setstars(msg: Message, command: CommandObject):
    if not is_admin(msg.from_user.id):
        return
    try:
        pack_id, stars = (int(x) for x in (command.args or "").split())
        if stars < 0 or stars > 100000:
            raise ValueError
    except ValueError:
        await msg.answer("Format: <code>/setstars ID STARS</code>, masalan <code>/setstars 9 70</code>"
                         "\n0 — narx yana so'mdan avtomatik hisoblanadi.")
        return
    if not db.set_pack_stars(pack_id, stars or None):
        await msg.answer("Bunday paket yo'q")
        return
    p = db.any_pack(pack_id)
    await msg.answer(f"✅ {esc(p['title'])}: {stars_price(p) or '—'} ⭐"
                     + (" (avtomatik)" if not stars else ""))


async def backup_loop():
    """A consistent copy of the database once a day, the last BACKUP_KEEP kept."""
    while True:
        try:
            path = await asyncio.to_thread(db.backup, BACKUP_DIR, BACKUP_KEEP)
            logging.info("Database backup: %s", path)
        except Exception:
            logging.exception("Database backup failed")
        await asyncio.sleep(24 * 3600)


# ---------------- YuPay auto-delivery ----------------

_running: set[int] = set()


async def notify_admins(bot: Bot, text: str, order_id: int | None = None):
    kb = None
    if order_id is not None:
        rows = [[
            InlineKeyboardButton(text="🔁 Qayta urinish", callback_data=f"yp:go:{order_id}"),
            InlineKeyboardButton(text="🎁 Qo'lda yuborildi", callback_data=f"done:{order_id}"),
        ]]
        o = db.order(order_id)
        if o and o["paid_with"] == "balance" and o["status"] == "paid":
            rows.append([InlineKeyboardButton(text="↩️ Balansga qaytarish", callback_data=f"rf:{order_id}")])
        rows += stars_refund_rows(o)
        kb = InlineKeyboardMarkup(inline_keyboard=rows)
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(admin, text, reply_markup=kb)
        except Exception as e:
            logging.warning("Could not notify admin %s: %s", admin, e)


def start_delivery(bot: Bot, order_id: int):
    if order_id in _running:
        return
    _running.add(order_id)
    task = asyncio.create_task(_deliver(bot, order_id))
    task.add_done_callback(lambda _: _running.discard(order_id))


def _moid(order_id: int, attempt: int) -> str:
    return f"rk-{order_id}-{attempt}"


async def _deliver(bot: Bot, order_id: int):
    """Place the order on YuPay (unless already placed) and poll until it ends."""
    try:
        o = db.order(order_id)
        pack = db.any_pack(o["pack_id"])
        if not (pack and pack["yupay_sku_id"] and pack["yupay_field"]):
            await notify_admins(bot, f"⚠️ #{order_id}: paket YuPay'ga bog'lanmagan. "
                                     "/yupay_sync qiling yoki qo'lda yuboring.")
            return
        attempt = o["yupay_attempt"] or 1
        if o["yupay_state"] == "failed":
            attempt += 1  # a failed YuPay order is final; retry under a new id
        moid = _moid(order_id, attempt)
        if o["yupay_state"] != "sent":
            db.set_yupay(order_id, "sending", attempt)
            try:
                data = ({} if is_voucher(pack)  # a promo code takes no input
                        else json.loads(o["extra"]) if o["extra"]
                        else {pack["yupay_field"]: o["ff_id"]})
                await yp.place_order(moid, pack["yupay_sku_id"], pack["yupay_price"], data)
            except YupayError as e:
                body = e.body if isinstance(e.body, dict) else {}
                if e.code == "order_id_reused":
                    # Placed earlier under this id (e.g. a lost response): just follow it.
                    db.set_yupay(order_id, "sent")
                elif e.code == "insufficient_deposit":
                    db.set_yupay(order_id, "nofunds")
                    await notify_admins(bot, (
                        f"⚠️ #{order_id}: YuPay balansi yetarli emas.\n"
                        f"Balans: ${body.get('balance_usd', '?')}, kerak: "
                        f"${body.get('required_usd', '?')}.\n"
                        "Balansni to'ldirib, «Qayta urinish»ni bosing."), order_id)
                elif e.code == "price_changed":
                    db.set_yupay(order_id, "error")
                    await notify_admins(bot, (
                        f"⚠️ #{order_id}: YuPay narxi o'zgardi. /yupay_sync qilib, "
                        "keyin «Qayta urinish»ni bosing."), order_id)
                elif e.code == "item_unavailable":
                    db.set_yupay(order_id, "error")
                    await notify_admins(bot, (
                        f"⚠️ #{order_id}: YuPay'da bu paket hozir yo'q "
                        f"({body.get('reason', '')}). Qo'lda yuboring."), order_id)
                else:
                    db.set_yupay(order_id, "error")
                    await notify_admins(bot, f"⚠️ #{order_id}: YuPay xatosi: {esc(e)}", order_id)
                if e.code != "order_id_reused":
                    return
            except Exception as e:  # network: the order may or may not exist
                db.set_yupay(order_id, "error")
                await notify_admins(bot, (
                    f"⚠️ #{order_id}: YuPay'ga ulanib bo'lmadi ({esc(type(e).__name__)}). "
                    "«Qayta urinish» xavfsiz: bir buyurtma ikki marta to'lanmaydi."), order_id)
                return
            else:
                db.set_yupay(order_id, "sent")

        delayed_told = False
        deadline = time.time() + YUPAY_POLL_MINUTES * 60
        while time.time() < deadline:
            await asyncio.sleep(YUPAY_POLL_SECONDS)
            try:
                st = await yp.get_order(moid)
            except YupayError as e:
                if e.code == "order_not_found":
                    db.set_yupay(order_id, "error")
                    await notify_admins(bot, f"⚠️ #{order_id}: YuPay buyurtmani topmadi.", order_id)
                    return
                logging.warning("YuPay poll #%s: %s", order_id, e)
                continue
            except Exception as e:
                logging.warning("YuPay poll #%s: %s", order_id, e)
                continue
            status = st.get("status")
            reason = st.get("failure_reason")
            if status == "delivered" and is_voucher(pack):
                await _deliver_codes(bot, o, st)
                return
            if status == "delivered":
                db.set_yupay(order_id, "delivered")
                if db.set_status(order_id, "done", ("paid",)):
                    try:
                        await bot.send_message(o["user_id"], (
                            f"🎁 Buyurtma #{order_id} ({esc(o['pack_title'])}) akkauntingizga "
                            "yuborildi! Xaridingiz uchun rahmat 💎"))
                    except Exception as e:
                        logging.warning("Could not notify user %s: %s", o["user_id"], e)
                await notify_admins(bot, (
                    f"✅ #{order_id}: YuPay yetkazdi ({esc(o['pack_title'])}, "
                    f"${st.get('price_usd', '?')})."))
                return
            if status == "failed":
                db.set_yupay(order_id, "failed")
                try:
                    await bot.send_message(o["user_id"], (
                        f"⏳ Buyurtma #{order_id}: avtomatik yetkazishda muammo chiqdi. "
                        "Admin tekshirib, qo'lda yuboradi yoki pulingizni qaytaradi."))
                except Exception as e:
                    logging.warning("Could not notify user %s: %s", o["user_id"], e)
                refunded = st.get("refunded_usd", "0.00")
                await notify_admins(bot, (
                    f"❌ #{order_id}: YuPay yetkaza olmadi ({esc(reason)}). "
                    f"Qaytarilgan: ${refunded}.\n"
                    "Qayta urining yoki qo'lda yuboring."), order_id)
                return
            if reason == "fulfillment_delayed" and not delayed_told:
                delayed_told = True
                await notify_admins(bot, f"⏳ #{order_id}: YuPay yetkazishni kechiktiryapti, kutyapman.")
        await notify_admins(bot, (
            f"⏳ #{order_id}: {YUPAY_POLL_MINUTES} daqiqada yetkazilmadi. "
            "«Qayta urinish» holatni qayta tekshiradi (qayta to'lamaydi)."), order_id)
    except Exception:
        logging.exception("YuPay delivery #%s crashed", order_id)
        await notify_admins(bot, f"⚠️ #{order_id}: YuPay jarayonida kutilmagan xato.", order_id)


async def _deliver_codes(bot: Bot, o, st: dict):
    """A promo-code order YuPay reports delivered: hand the code to the customer.

    The code comes only from delivery.artifact of GET /orders/{id}. Without one the
    order is NOT marked done: the admin is told to look in the YuPay cabinet.
    """
    order_id = o["id"]
    db.set_yupay(order_id, "delivered")
    codes = voucher_codes(st)
    if not codes:
        await notify_admins(bot, (
            f"⚠️ #{order_id}: YuPay «yetkazildi» dedi, lekin javobda promokod yo'q. "
            f"YuPay kabinetida buyurtma {esc(st.get('order_id', ''))} ni ochib, kodni mijozga "
            "o'zingiz yuboring va «Yuborildi»ni bosing."), order_id)
        return
    db.set_codes(order_id, codes)
    if db.set_status(order_id, "done", ("paid",)):
        lines = "\n".join(f"<code>{esc(c)}</code>" for c in codes)
        try:
            await bot.send_message(o["user_id"], (
                f"🎟 Buyurtma #{order_id} ({esc(o['pack_title'])}) tayyor!\n\n"
                f"Promokod{'lar' if len(codes) > 1 else ''}:\n{lines}\n\n"
                "Kodni bosib nusxalang va o'yindagi promokod bo'limida faollashtiring.\n"
                "⚠️ Kodni hech kimga bermang — u bir marta ishlaydi.\n"
                f"Kod «{BTN_ORDERS}» bo'limida ham saqlanadi."))
        except Exception as e:
            logging.warning("Could not send codes to user %s: %s", o["user_id"], e)
            await notify_admins(bot, f"⚠️ #{order_id}: promokodni mijozga yuborib bo'lmadi "
                                     "(botni bloklagan bo'lishi mumkin). Kod buyurtma kartasida.",
                                order_id)
    await notify_admins(bot, (
        f"✅ #{order_id}: YuPay promokod berdi ({esc(o['pack_title'])}, "
        f"${st.get('price_usd', '?')}), mijozga yuborildi."))


@router.callback_query(F.data.startswith("yp:go:"))
async def yp_go(cb: CallbackQuery, bot: Bot):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    if not yp:
        await cb.answer("YUPAY_KEY sozlanmagan", show_alert=True)
        return
    order_id = int(cb.data.split(":")[2])
    o = db.order(order_id)
    if not o or o["status"] != "paid":
        await cb.answer("Buyurtma 'to'lov tasdiqlangan' holatida emas", show_alert=True)
        return
    if order_id in _running:
        await cb.answer("Allaqachon jarayonda", show_alert=True)
        return
    start_delivery(bot, order_id)
    await cb.answer("YuPay'ga yuborildi / tekshirilmoqda")


async def _yupay_brand():
    cat = await yp.catalog()
    return pick_brand(cat, YUPAY_BRAND), cat


@router.message(Command("yupay"))
async def yupay_info(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    if not yp:
        await msg.answer("YuPay ulanmagan: .env faylida YUPAY_KEY yo'q.")
        return
    try:
        me = await yp.me()
    except Exception as e:
        await msg.answer(f"❌ YuPay'ga ulanib bo'lmadi: {esc(e)}")
        return
    linked = sum(1 for p in db.packs() if p["yupay_sku_id"])
    await msg.answer(
        f"🤖 <b>YuPay</b>\n"
        f"Hisob: {esc(me.get('title'))} ({esc(me.get('status'))})\n"
        f"💵 Balans: <b>${esc(me.get('balance_usd'))}</b>\n"
        f"🔗 Bog'langan paketlar: {linked} / {len(db.packs())}\n\n"
        "/yupay_sync — paketlarni YuPay bilan bog'lash va narxlarni yangilash\n"
        "/yupay_import [ustama%] — YuPay'dagi BARCHA o'yinlarni do'konga qo'shish\n"
        "/yupay_skus — YuPay paketlari ro'yxati\n"
        "/yupay_find SO'Z — butun katalogdan qidirish (masalan standoff)\n"
        "/yupay_find all — API bergan barcha brendlar ro'yxati\n"
        "/yupay_spec — YuPay API hujjatini fayl qilib yuborish\n"
        "/yupay_link PAKET_ID SKU_KOD — qo'lda bog'lash"
    )


@router.message(Command("yupay_sync"))
async def yupay_sync(msg: Message):
    if not is_admin(msg.from_user.id) or not yp:
        return
    try:
        brand, _ = await _yupay_brand()
    except Exception as e:
        await msg.answer(f"❌ Katalogni olib bo'lmadi: {esc(e)}")
        return
    if not brand:
        await msg.answer("❌ YuPay katalogida Free Fire topilmadi. .env ga YUPAY_BRAND=slug yozing.")
        return
    by_key = {}
    for prod, sku in fixed_skus(brand):
        k = match_key(sku["name"])
        if k and k not in by_key:
            by_key[k] = (prod, sku)
    lines, missing = [], []
    for p in db.packs(None):  # Free Fire packs; other games come from /yupay_import
        k = f"dia{p['diamonds']}" if p["diamonds"] else match_key(p["title"])
        hit = by_key.get(k)
        if not hit:
            missing.append(f"• <code>{p['id']}</code> {esc(p['title'])}")
            continue
        prod, sku = hit
        field = player_field(prod)
        if not field:
            missing.append(f"• <code>{p['id']}</code> {esc(p['title'])} (o'yinchi maydoni aniqlanmadi)")
            continue
        db.link_pack(p["id"], sku["sku_id"], sku["price_usd"], brand["slug"], field, sku["name"])
        lines.append(f"✅ {esc(p['title'])} → {esc(sku['name'])} — ${sku['price_usd']}")
    text = f"🔗 <b>YuPay: {esc(brand['name'])}</b> (<code>{esc(brand['slug'])}</code>)\n\n" + "\n".join(lines)
    if missing:
        text += "\n\n⚠️ Bog'lanmadi (qo'lda yuboriladi yoki /yupay_link):\n" + "\n".join(missing)
    await msg.answer(text)


def auto_price(cost_usd, markup_pct: float) -> int:
    """Our price in so'm: cost x rate x (1 + markup), rounded up to 500, at least 1 000."""
    return max(1000, math.ceil(float(cost_usd) * USD_RATE * (1 + markup_pct / 100) / 500) * 500)


@router.message(Command("yupay_import"))
async def yupay_import(msg: Message, command: CommandObject):
    """Add every other game in the YuPay catalog as packs with auto prices.

    /yupay_import            new packs at MARKUP_PCT; existing ones keep your prices
    /yupay_import 20         new packs at 20 %
    /yupay_import 20 qayta   every imported pack repriced at 20 %
    """
    if not is_admin(msg.from_user.id) or not yp:
        return
    args = (command.args or "").split()
    try:
        markup = float(args[0].rstrip("%")) if args else MARKUP_PCT
    except ValueError:
        await msg.answer("Format: <code>/yupay_import [USTAMA_%] [qayta]</code>, "
                         "masalan <code>/yupay_import 15</code>")
        return
    reprice = len(args) > 1 and args[1].lower() in ("qayta", "re", "all", "hammasi")
    try:
        ff, cat = await _yupay_brand()
    except Exception as e:
        await msg.answer(f"❌ Katalogni olib bo'lmadi: {esc(e)}")
        return
    counts, seen = {}, set()
    if ff:
        if brand_image(ff):
            db.set_game_image(None, brand_image(ff))
        if brand_hero(ff):
            db.set_game_hero(None, brand_hero(ff))
        for _, s in fixed_skus(ff):  # pictures for the Free Fire packs linked by /yupay_sync
            if sku_image(s):
                db.set_sku_image(s["sku_id"], sku_image(s))
    pictured = set()
    with db.batch():  # one transaction: thousands of packs in seconds, not minutes
        for brand, prod, sku in other_game_skus(cat, ff["slug"] if ff else "", YUPAY_VOUCHERS):
            fields = game_fields(prod)
            field = fields[0][0] if fields else VOUCHER_FIELD  # no fields: a promo code
            game = brand["name"]
            # The Mini App groups a game's packs into tabs by product ("UC", "Packs", ...).
            product = (prod.get("name") or "")[:24] if len(brand.get("products", [])) > 1 else ""
            res = db.import_sku(sku["sku_id"], sku["name"][:80], auto_price(sku["price_usd"], markup),
                                sku["price_usd"], brand["slug"], game,
                                json.dumps(fields, ensure_ascii=False), field,
                                sku["name"], reprice, product)
            seen.add(sku["sku_id"])
            if sku_image(sku):
                db.set_sku_image(sku["sku_id"], sku_image(sku))
            c = counts.setdefault(game, {"new": 0, "repriced": 0, "kept": 0})
            c[res] += 1
        for brand in cat.get("brands", []):  # game pictures: once per game
            if brand["name"] in counts and brand["name"] not in pictured:
                pictured.add(brand["name"])
                if brand_image(brand):
                    db.set_game_image(brand["name"], brand_image(brand))
                if brand_hero(brand):
                    db.set_game_hero(brand["name"], brand_hero(brand))
    hidden = db.hide_missing_imports(seen)
    catalog_changed()
    if not counts:
        await msg.answer("YuPay katalogida boshqa o'yin topilmadi.")
        return
    pics = db.game_images()
    lines = [f"🎮 {esc(g)}: {c['new'] + c['repriced'] + c['kept']} ta" + (" 🖼" if pics.get(g) else "")
             + (f" (yangi: {c['new']})" if c["new"] else "") for g, c in counts.items()]
    await msg.answer(
        "✅ <b>O'yinlar ulandi</b>\n\n" + "\n".join(lines)
        + (f"\n\n🙈 Katalogdan yo'qolgan {hidden} ta paket yashirildi." if hidden else "")
        + f"\n\n💰 Narx: tannarx × {som(int(USD_RATE))[:-5]} × {1 + markup / 100:.2f}, "
          "500 ga yaxlitlangan."
        + ("\n♻️ Hamma import qilingan paketlar qayta narxlandi." if reprice
           else "\nMavjud paketlarning narxi o'zgarmadi (qayta narxlash: "
                f"<code>/yupay_import {markup:g} qayta</code>).")
        + "\n\nNarxlar: 🛠 Admin panel → 💰 Narxlarni boshqarish. "
          "Mijozlar do'konni qayta ochganda yangi o'yinlarni ko'radi.")


@router.message(Command("katalog"))
async def catalog_cmd(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    status = await publish_catalog(force=True)
    live = time.strftime("%H:%M", time.localtime(CATALOG["v"])) if CATALOG["v"] else "—"
    await msg.answer(f"🗂 Katalog: <b>{esc(status)}</b>\nSaytdagi versiya: {live}\n"
                     "Mijozlar do'konni qayta ochganda barcha o'yinlar bitta ilovada ko'rinadi."
                     + (f"\n⚠️ {esc(CATALOG['error'])}" if CATALOG["error"] else ""))


@router.message(Command("yupay_find"))
async def yupay_find(msg: Message, command: CommandObject):
    """/yupay_find standoff — search the WHOLE YuPay catalog, including what
    /yupay_import skips (codes/vouchers, variable prices, products without a player field)."""
    if not is_admin(msg.from_user.id) or not yp:
        return
    # Several lines / several "/yupay_find X" in one message → search each word.
    raw = (command.args or "").replace("/yupay_find", "\n").lower()
    terms = [t.strip() for t in raw.splitlines() if len(t.strip()) >= 2]
    if not terms:
        await msg.answer("Format: <code>/yupay_find standoff</code>")
        return
    q = " | ".join(terms)

    def hit(text) -> bool:
        text = (text or "").lower()
        return any(t in text for t in terms)
    try:
        cat = await yp.catalog()
    except Exception as e:
        await msg.answer(f"❌ Katalogni olib bo'lmadi: {esc(e)}")
        return
    if terms == ["all"]:  # /yupay_find all — just the brand names the API gives us
        names = sorted({esc(b.get("name") or b.get("slug") or "?") for b in cat.get("brands", [])})
        text = f"📚 YuPay API'dagi brendlar ({len(names)} ta):\n" + ", ".join(names)
        for i in range(0, len(text), 4000):
            await msg.answer(text[i:i + 4000])
        return
    lines = []
    for b in cat.get("brands", []):
        b_hit = hit(f"{b.get('name', '')} {b.get('slug', '')}")
        for p in b.get("products", []):
            p_hit = b_hit or hit(p.get("name"))
            fields = [f.get("key") for f in (p.get("required_fields") or []) if f.get("required")]
            for s in p.get("skus", []):
                if not (p_hit or hit(s.get("name"))):
                    continue
                kind = s.get("kind") or "?"
                if not (kind == "fixed" and s.get("price_usd")):
                    why = f" ⚠️ import qilinmaydi: turi {kind}"
                elif fields:
                    why = ""
                elif voucher_wanted(b, YUPAY_VOUCHERS):
                    why = " 🎟 promokod (import qilinadi)"
                else:
                    why = " 🎟 promokod — import uchun .env: YUPAY_VOUCHERS"
                lines.append(f"• {esc(b.get('name'))} › {esc(p.get('name'))} › {esc(s.get('name'))}"
                             f" — ${esc(s.get('price_usd'))} [{esc(kind)}]"
                             f" maydon: {esc(', '.join(fields) or '—')}{why}")
    if not lines:
        await msg.answer(f"🔍 YuPay katalogida «{esc(q)}» topilmadi.")
        return
    text = f"🔍 «{esc(q)}» — {len(lines)} ta:\n" + "\n".join(lines[:40])
    await msg.answer(text[:4000])


@router.message(Command("yupay_spec"))
async def yupay_spec(msg: Message):
    """Send YuPay's own OpenAPI document as a file, so voucher (promo-code) orders can be
    wired to what the API really returns instead of a guess."""
    if not is_admin(msg.from_user.id) or not yp:
        return
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as s:
            async with s.get(yp.base_url + "/merchant/openapi.json",
                             headers={"Authorization": f"Bearer {yp.api_key}"}) as r:
                body = await r.read()
                status = r.status
    except Exception as e:
        await msg.answer(f"❌ Hujjatni olib bo'lmadi: {esc(type(e).__name__)}")
        return
    if status >= 400 or not body:
        await msg.answer(f"❌ YuPay HTTP {status} qaytardi.")
        return
    await msg.answer_document(BufferedInputFile(body, filename="yupay_openapi.json"),
                              caption="YuPay API hujjati (kalit yo'q, ulashish xavfsiz).")


@router.message(Command("yupay_keys"))
async def yupay_keys(msg: Message):
    """Show how the YuPay catalog describes one brand (to find where pictures are)."""
    if not is_admin(msg.from_user.id) or not yp:
        return
    try:
        cat = await yp.catalog()
    except Exception as e:
        await msg.answer(f"❌ {esc(e)}")
        return
    b = next(iter(cat.get("brands") or []), {})
    prod = next(iter(b.get("products") or []), {})
    sku = next(iter(prod.get("skus") or []), {})
    short = lambda d: {k: (v if not isinstance(v, (list, dict)) else type(v).__name__)
                       for k, v in d.items()}
    text = json.dumps({"brand": short(b), "product": short(prod), "sku": short(sku)},
                      ensure_ascii=False, indent=1)
    await msg.answer(f"<pre>{esc(text[:3800])}</pre>")


@router.message(Command("rasm"))
async def set_picture(msg: Message, command: CommandObject):
    """/rasm O'yin nomi | https://...png  — set or replace a game's picture."""
    if not is_admin(msg.from_user.id):
        return
    try:
        name, url = [x.strip() for x in (command.args or "").rsplit("|", 1)]
    except ValueError:
        name, url = "", ""
    games = db.games()
    target = None if name.lower() in ("free fire", "ff") else next(
        (g for g in games if g.lower() == name.lower()), "")
    if not url.startswith("https://") or target == "":
        await msg.answer("Format: <code>/rasm O'yin nomi | https://rasm-manzili.png</code>\n"
                         "O'yinlar: Free Fire, " + ", ".join(esc(g) for g in games))
        return
    db.set_game_image(target, url[:300])
    await msg.answer("✅ Rasm qo'yildi. Mijozlar do'konni qayta ochganda ko'radi.")


@router.message(Command("yupay_skus"))
async def yupay_skus(msg: Message):
    if not is_admin(msg.from_user.id) or not yp:
        return
    try:
        brand, _ = await _yupay_brand()
    except Exception as e:
        await msg.answer(f"❌ Katalogni olib bo'lmadi: {esc(e)}")
        return
    if not brand:
        await msg.answer("Free Fire topilmadi.")
        return
    rows = [f"<code>{esc(s['sku_code'])}</code> · {esc(s['name'])} — ${s['price_usd']}"
            for _, s in fixed_skus(brand)]
    await msg.answer(f"<b>{esc(brand['name'])}</b>\n\n" + "\n".join(rows)
                     + "\n\nBog'lash: <code>/yupay_link PAKET_ID SKU_KOD</code>")


@router.message(Command("yupay_link"))
async def yupay_link(msg: Message, command: CommandObject):
    if not is_admin(msg.from_user.id) or not yp:
        return
    try:
        pack_id, code = (command.args or "").split()
        pack_id = int(pack_id)
    except ValueError:
        await msg.answer("Format: <code>/yupay_link PAKET_ID SKU_KOD</code> (kodlar: /yupay_skus)")
        return
    brand, _ = await _yupay_brand()
    hit = next(((p, s) for p, s in fixed_skus(brand or {}) if s["sku_code"] == code), None)
    if not hit or not db.any_pack(pack_id):
        await msg.answer("Paket yoki SKU topilmadi.")
        return
    prod, sku = hit
    field = player_field(prod)
    if not field:
        await msg.answer("Bu mahsulotda o'yinchi ID maydoni aniqlanmadi.")
        return
    db.link_pack(pack_id, sku["sku_id"], sku["price_usd"], brand["slug"], field, sku["name"])
    await msg.answer(f"✅ Bog'landi: {esc(sku['name'])} — ${sku['price_usd']}")


# ---------------- automatic card payments (bank SMS) ----------------

async def _to_admins(bot: Bot, text: str, kb=None):
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(admin, text, reply_markup=kb)
        except Exception as e:
            logging.warning("Could not notify admin %s: %s", admin, e)


async def _end_checkout(bot: Bot, user_id: int, pid: int):
    """Leave the 'send the receipt' step if the customer is still on this payment."""
    if DP is None:
        return
    try:
        ctx = DP.fsm.get_context(bot=bot, chat_id=user_id, user_id=user_id)
        if (await ctx.get_data()).get("payment_id") == pid:
            await ctx.clear()
    except Exception as e:
        logging.warning("Could not clear checkout of %s: %s", user_id, e)


async def settle(bot: Bot, pid: int, sms_key: str, how: str) -> bool:
    """Confirm payment `pid` and tell everyone. False if it was already settled."""
    res = db.settle_payment(pid, sms_key)
    if res is None:
        return False
    p = db.payment(pid)
    uid = p["user_id"]
    await _end_checkout(bot, uid, pid)
    if res["kind"] == "order":
        o = db.order(res["ref"])
        if res["changed"]:
            pack = db.any_pack(o["pack_id"])
            auto = bool(yp and pack and pack["yupay_sku_id"])
            try:
                await bot.send_message(uid, (
                    f"✅ To'lov qabul qilindi! Buyurtma <b>#{o['id']}</b>\n"
                    + (f"⚡ {item_word(pack).capitalize()} yuborilmoqda, 1–5 daqiqada tushadi."
                       if auto else "Tez orada akkauntingizga tushadi.")),
                    reply_markup=main_kb(uid))
            except Exception as e:
                logging.warning("Could not notify user %s: %s", uid, e)
            await _to_admins(bot, f"🤖 {how}: {som(p['amount'])} keldi\n\n" + order_text(o),
                             admin_kb(o["id"], "paid"))
            if auto:
                start_delivery(bot, o["id"])
        else:
            await _to_admins(bot, f"ℹ️ #{o['id']} uchun {som(p['amount'])} bankdan keldi "
                                  "(buyurtma oldinroq qo'lda tasdiqlangan).")
    else:
        if res["changed"]:
            try:
                await bot.send_message(uid, (
                    f"✅ Balansingizga <b>{som(p['amount'])}</b> tushdi!\n"
                    f"👛 Balans: <b>{som(db.balance(uid))}</b>\n\n"
                    "Endi paketni tanlab, balansdan bir bosishda to'lashingiz mumkin 💎"),
                    reply_markup=main_kb(uid))
            except Exception as e:
                logging.warning("Could not notify user %s: %s", uid, e)
            who = f"@{esc(p['username'])}" if p["username"] else f"id {uid}"
            await _to_admins(bot, f"🤖 {how}: to'ldirish #{res['ref']} — {who}, "
                                  f"{som(p['amount'])} balansga tushdi.")
        else:
            await _to_admins(bot, f"ℹ️ To'ldirish #{res['ref']} uchun {som(p['amount'])} "
                                  "bankdan keldi (oldinroq qo'lda tasdiqlangan).")
    return True


async def handle_credit(bot: Bot, c: sms_pay.Credit):
    since = int(time.time()) - PAY_UNIQUE_HOURS * 3600
    p = db.waiting_payment(c.amount, since)
    src = f" ({esc(c.sms.source)})" if c.sms.source else ""
    if p and c.trusted:
        await settle(bot, p["id"], c.sms.key, "Avto-tasdiqlandi")
        return
    if p:  # matches a checkout, but the balance check failed: an admin decides
        what = "buyurtma" if p["kind"] == "order" else "to'ldirish"
        who = f"@{esc(p['username'])}" if p["username"] else f"id {p['user_id']}"
        await _to_admins(bot, (
            f"⚠️ Kartaga {som(c.amount)} keldi{src}, {who} ning {what}iga mos.\n"
            f"Avtomatik tasdiqlanmadi: {esc(c.reason)}.\n"
            "Bank ilovasida pul tushganini tekshirib, tasdiqlang."),
            InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text="✅ Pul keldi, tasdiqlash",
                callback_data=f"sp:{p['id']}:{c.sms.key}")]]))
        return
    await _to_admins(bot, f"💳 Kartaga {som(c.amount)} keldi{src}. Mos keladigan buyurtma "
                          "topilmadi (mijoz boshqa summa o'tkazgan bo'lishi mumkin). "
                          "Chek kelsa, odatdagidek tasdiqlang.")


@router.callback_query(F.data.startswith("sp:"))
async def settle_by_admin(cb: CallbackQuery, bot: Bot):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    _, pid, key = cb.data.split(":")
    ok = await settle(bot, int(pid), key, "Admin tasdiqladi")
    if ok:
        sms_pay.resync(db, key)
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await cb.answer("Tasdiqlandi" if ok else "Allaqachon tasdiqlangan", show_alert=not ok)


async def sms_loop(bot: Bot):
    warned = False
    while True:
        try:
            rows = sms_pay.read_feed(SMS_FILE, SMS_SENDER)
            age = sms_pay.feed_age(SMS_FILE)
            stale = age is not None and time.time() - age > 300
            if rows is None or stale:
                if not warned:
                    warned = True
                    await _to_admins(bot, (
                        "⚠️ Bank SMS'lari o'qilmayapti, avto-to'lov to'xtadi "
                        f"({'fayl topilmadi' if rows is None else 'fayl 5 daqiqadan beri yangilanmagan'}"
                        f": {esc(SMS_FILE)}). Termux'da sms_feed.sh ishlayotganini tekshiring. "
                        "Hozircha cheklarni qo'lda tasdiqlang."))
            else:
                if warned:
                    warned = False
                    await _to_admins(bot, "✅ Bank SMS'lari yana o'qilyapti, avto-to'lov ishlayapti.")
                for credit in [c for card, ns in SMS_CARDS
                               for c in sms_pay.scan(db, rows, card, ns)]:
                    await handle_credit(bot, credit)
        except Exception:
            logging.exception("SMS loop error")
        await asyncio.sleep(SMS_POLL_SECONDS)


async def _resume_deliveries(bot: Bot):
    if not yp:
        return
    for o in db.yupay_inflight():
        start_delivery(bot, o["id"])


class ShrinkTooLongMarkup(BaseRequestMiddleware):
    """Telegram caps keyboard size; when it says "reply markup is too long",
    shrink the store button's URL and send again (a few times at most)."""

    async def __call__(self, make_request, bot, method):
        for _ in range(4):
            try:
                return await make_request(bot, method)
            except TelegramBadRequest as e:
                markup = getattr(method, "reply_markup", None)
                if "too long" not in str(e).lower() or not markup or not shrink_markup(markup):
                    raise
                logging.warning("Store button too long; budget now %s", URL_BUDGET)
        return await make_request(bot, method)


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware(ShrinkTooLongMarkup())
    global DP
    dp = DP = Dispatcher()
    dp.include_router(pay_router)
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=False)
    await _resume_deliveries(bot)
    asyncio.create_task(catalog_loop())
    asyncio.create_task(backup_loop())
    if SMS_AUTO:
        if SMS_CARDS:
            asyncio.create_task(sms_loop(bot))
        else:
            logging.warning("SMS_AUTO is on but the card's last 4 digits are unknown")
    await api.start(sys.modules[__name__], bot)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
