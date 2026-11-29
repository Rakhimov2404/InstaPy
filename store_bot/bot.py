"""Rakhimov Store: Telegram bot for selling Free Fire diamonds.

Flow: customer picks a pack -> sends Free Fire ID -> pays to the card ->
sends a receipt photo -> admins approve/reject -> admin tops up and marks
the order delivered -> customer is notified at every step.
"""

import asyncio
import base64
import html
import json
import logging
import os
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from dotenv import load_dotenv

from db import DB, STATUS_LABELS
from yupay import Yupay, YupayError, fixed_skus, match_key, pick_brand, player_field

load_dotenv()

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x) for x in os.environ["ADMIN_IDS"].replace(" ", "").split(",") if x}
CARD_NUMBER = os.environ.get("CARD_NUMBER", "0000 0000 0000 0000")
CARD_OWNER = os.environ.get("CARD_OWNER", "")
CARD_BANK = os.environ.get("CARD_BANK", "")
CARD_PHONE = os.environ.get("CARD_PHONE", "")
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

db = DB(DB_PATH)
yp = Yupay(YUPAY_KEY, YUPAY_URL) if YUPAY_KEY else None
router = Router()

BTN_BUY = "💎 Almaz sotib olish"
BTN_ORDERS = "📦 Buyurtmalarim"
BTN_PRICES = "💰 Narxlar"
BTN_HELP = "📞 Aloqa"
BTN_CANCEL = "❌ Bekor qilish"
BTN_ADMIN = "🛠 Admin panel"

_MAIN_ROWS = [
    [KeyboardButton(text=BTN_BUY)],
    [KeyboardButton(text=BTN_PRICES), KeyboardButton(text=BTN_ORDERS)],
    [KeyboardButton(text=BTN_HELP)],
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


def webapp_url(user_id: int) -> str:
    """Mini App URL carrying the live price list and this user's last orders."""
    data = {"s": SHOP_NAME, "c": SUPPORT, "ig": INSTAGRAM,
            "p": [[p["id"], p["title"], p["price"], p["diamonds"]] for p in db.packs()],
            "o": [[o["id"], o["pack_title"], o["price"], o["status"], o["created_at"]]
                  for o in db.user_orders(user_id, 5)]}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    # Query string, not #fragment: Telegram puts its own launch params in the fragment.
    sep = "&" if "?" in WEBAPP_URL else "?"
    return WEBAPP_URL + sep + "d=" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def main_kb(user_id: int) -> ReplyKeyboardMarkup:
    rows = list(_MAIN_ROWS)
    if WEBAPP_URL:
        # Rebuilt on every send so the Mini App always shows current prices.
        rows = [[KeyboardButton(text=BTN_WEBAPP, web_app=WebAppInfo(url=webapp_url(user_id)))]] + rows
    if is_admin(user_id):
        rows = rows + [[KeyboardButton(text=BTN_ADMIN)]]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def packs_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"{p['title']} — {som(p['price'])}",
                              callback_data=f"pack:{p['id']}")]
        for p in db.packs()
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_kb(order_id: int, status: str) -> InlineKeyboardMarkup | None:
    if status == "pending":
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ To'lov keldi", callback_data=f"ok:{order_id}"),
            InlineKeyboardButton(text="❌ Rad etish", callback_data=f"no:{order_id}"),
        ]])
    if status == "paid":
        rows = [[InlineKeyboardButton(text="🎁 Almaz yuborildi (qo'lda)", callback_data=f"done:{order_id}")]]
        if yp:
            rows.append([InlineKeyboardButton(text="🤖 YuPay orqali yuborish / tekshirish",
                                              callback_data=f"yp:go:{order_id}")])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    return None


def order_text(o) -> str:
    who = f"@{esc(o['username'])}" if o["username"] else f"id {o['user_id']}"
    return (
        f"🧾 <b>Buyurtma #{o['id']}</b>\n"
        f"👤 Mijoz: {who} (<code>{o['user_id']}</code>)\n"
        f"💎 Paket: {esc(o['pack_title'])}\n"
        f"💰 Summa: {som(o['price'])}\n"
        f"🎮 Free Fire ID: <code>{esc(o['ff_id'])}</code>"
        + (f" ({esc(o['player_name'])})" if o["player_name"] else "") + "\n"
        f"📌 Holat: {STATUS_LABELS[o['status']]}"
        + (f"\n🤖 YuPay: {YP_LABELS.get(o['yupay_state'], o['yupay_state'])}"
           if o["yupay_state"] else "")
    )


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
        "⚡ Free Fire olmoslarini ID orqali tez to'ldiramiz\n"
        "🌍 Server: Free Fire (CIS)\n"
        "🔥 Katta paket — har bir olmos arzonroq!\n\n"
        "Pastdagi tugmalardan foydalaning 👇",
        reply_markup=main_kb(msg.from_user.id),
    )


@router.message(F.text == BTN_CANCEL)
async def cancel(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("Bekor qilindi.", reply_markup=main_kb(msg.from_user.id))


@router.message(F.text == BTN_PRICES)
async def prices(msg: Message):
    lines = [f"• {esc(p['title'])} — <b>{som(p['price'])}</b>" for p in db.packs()]
    await msg.answer("💰 <b>Narxlar:</b>\n\n" + "\n".join(lines))


@router.message(F.text == BTN_HELP)
async def help_(msg: Message):
    contact = f"@{esc(SUPPORT)}" if SUPPORT else "shu bot orqali"
    insta = f"\n📲 Instagram: @{esc(INSTAGRAM)}" if INSTAGRAM else ""
    await msg.answer(
        "📩 Savollar bo'yicha: " + contact + insta + "\n\n"
        "Qanday ishlaydi:\n"
        "1. Paketni tanlang\n"
        "2. Free Fire ID'ingizni yuboring\n"
        "3. Kartaga to'lang va chek rasmini yuboring\n"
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
        for o in rows
    ]
    await msg.answer("📦 <b>Buyurtmalaringiz:</b>\n\n" + "\n\n".join(lines))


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
    await cb.message.answer(
        f"Tanlandi: <b>{esc(pack['title'])}</b> — {som(pack['price'])}\n\n"
        "🎮 Free Fire <b>ID</b> raqamingizni yuboring (profilingizdagi raqam):",
        reply_markup=CANCEL_KB,
    )
    await cb.answer()


@router.message(Buy.ff_id)
async def got_ff_id(msg: Message, state: FSMContext):
    ff_id = (msg.text or "").strip().replace(" ", "")
    data = await state.get_data()
    await process_ff_id(msg, state, data["pack_id"], ff_id)


@router.message(F.web_app_data)
async def from_webapp(msg: Message, state: FSMContext):
    """Order sent from the Mini App: {"pack_id": int, "ff_id": "digits"}."""
    try:
        d = json.loads(msg.web_app_data.data)
        pack_id, ff_id = int(d.get("pack_id") or 0), str(d["ff_id"]).strip()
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
    await process_ff_id(msg, state, pack_id, ff_id)


async def process_ff_id(msg: Message, state: FSMContext, pack_id: int, ff_id: str):
    if not (ff_id.isdigit() and 6 <= len(ff_id) <= 13):
        await msg.answer("ID faqat raqamlardan iborat bo'lishi kerak (6–13 ta). Qaytadan yuboring:",
                         reply_markup=CANCEL_KB)
        return
    pack = db.pack(pack_id)
    if not pack:
        await state.clear()
        await msg.answer("Paket topilmadi, qaytadan tanlang.", reply_markup=main_kb(msg.from_user.id))
        return
    player_name = None
    if yp and pack["yupay_brand"]:
        try:
            await msg.bot.send_chat_action(msg.chat.id, "typing")
        except Exception:
            pass
        try:
            v = await asyncio.wait_for(yp.validate_player(pack["yupay_brand"], ff_id), 8)
        except Exception as e:  # checker down: never block the sale on it
            logging.warning("YuPay validate failed: %s", e)
            v = {"status": "error"}
        if v.get("status") == "invalid":
            if v.get("reason") == "wrong_region":
                await msg.answer("❌ Bu akkaunt boshqa server (region)da. Biz faqat "
                                 "<b>Free Fire (CIS)</b> serveriga to'ldiramiz.\n"
                                 "ID'ni tekshirib, qaytadan yuboring:")
            else:
                await msg.answer("❌ Bunday Free Fire ID topilmadi. Tekshirib, qaytadan yuboring:")
            return
        if v.get("status") == "valid":
            player_name = v.get("name")
    await state.update_data(ff_id=ff_id, player_name=player_name)
    await state.set_state(Buy.receipt)
    bank = f" ({esc(CARD_BANK)})" if CARD_BANK else ""
    owner = f"\n👤 {esc(CARD_OWNER)}" if CARD_OWNER else ""
    phone = f"\n📱 Ulangan raqam: {esc(CARD_PHONE)}" if CARD_PHONE else ""
    await msg.answer(
        f"🧾 <b>Buyurtma:</b> {esc(pack['title'])}\n"
        f"🎮 ID: <code>{ff_id}</code>"
        + (f"\n👤 Akkaunt: <b>{esc(player_name)}</b>" if player_name else "") + "\n"
        f"💰 To'lov: <b>{som(pack['price'])}</b>\n\n"
        f"💳 Karta{bank}: <code>{esc(CARD_NUMBER)}</code>{owner}{phone}\n\n"
        "To'lovni amalga oshirib, <b>chek rasmini (skrinshot)</b> shu yerga yuboring 📸\n"
        "⚠️ Cheksiz to'lov qabul qilinmaydi. Pul o'tkazayotganda chek yoki video "
        "olganingizga ishonch hosil qiling.",
        reply_markup=CANCEL_KB,
    )


@router.message(Buy.receipt, F.photo | F.document)
async def got_receipt(msg: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    pack = db.pack(data["pack_id"])
    if not pack:
        await state.clear()
        await msg.answer("Paket topilmadi, qaytadan tanlang.", reply_markup=main_kb(msg.from_user.id))
        return
    is_photo = bool(msg.photo)
    file_id = msg.photo[-1].file_id if is_photo else msg.document.file_id
    db.touch_user(msg.from_user.id, msg.from_user.username)
    order_id = db.create_order(
        msg.from_user.id, msg.from_user.username, pack, data["ff_id"], file_id,
        data.get("player_name"),
    )
    await state.clear()
    await msg.answer(
        f"✅ Buyurtma <b>#{order_id}</b> qabul qilindi!\n"
        "To'lov tekshirilgach almaz akkauntingizga tushadi. Odatda 5–30 daqiqa.",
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


@router.message(Buy.receipt)
async def receipt_not_photo(msg: Message):
    await msg.answer("Iltimos, to'lov chekini <b>rasm</b> ko'rinishida yuboring 📸")


# ---------------- admin side ----------------

async def _change(cb: CallbackQuery, bot: Bot, new: str, expected: tuple, user_msg: str):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return
    order_id = int(cb.data.split(":")[1])
    if not db.set_status(order_id, new, expected):
        await cb.answer("Bu buyurtma allaqachon o'zgartirilgan", show_alert=True)
        return False
    o = db.order(order_id)
    await cb.message.edit_caption(caption=order_text(o), reply_markup=admin_kb(order_id, new))
    try:
        await bot.send_message(o["user_id"], user_msg.format(id=order_id))
    except Exception as e:
        logging.warning("Could not notify user %s: %s", o["user_id"], e)
    await cb.answer("Saqlandi")
    return True


@router.callback_query(F.data.startswith("ok:"))
async def approve(cb: CallbackQuery, bot: Bot):
    ok = await _change(cb, bot, "paid", ("pending",),
                       "✅ Buyurtma #{id}: to'lovingiz tasdiqlandi. Almaz tez orada tushadi!")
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
    await _change(cb, bot, "done", ("paid",),
                  "🎁 Buyurtma #{id}: almaz akkauntingizga yuborildi! Xaridingiz uchun rahmat 💎")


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


@router.message(Command("stats"))
async def admin_stats(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    now = time.time()
    lt = time.localtime(now)
    day_start = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    month_start = int(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))
    d, m, a = db.stats(day_start), db.stats(month_start), db.stats(0)
    await msg.answer(
        "📊 <b>Savdo (yetkazilgan buyurtmalar)</b>\n\n"
        f"Bugun: {d['n']} ta — {som(d['total'])}\n"
        f"Shu oy: {m['n']} ta — {som(m['total'])}\n"
        f"Jami: {a['n']} ta — {som(a['total'])}"
    )


@router.message(Command("packs"))
async def admin_packs(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    lines = [f"<code>{p['id']}</code> · {esc(p['title'])} — {som(p['price'])}" for p in db.packs()]
    await msg.answer(
        "📋 <b>Paketlar</b> (chapdagi raqam — ID):\n\n" + "\n".join(lines) + "\n\n"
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
    await msg.answer(f"✅ Narx yangilandi: {som(price)}" if ok else "Bunday paket yo'q")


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
    await msg.answer(f"✅ Qo'shildi: <code>{pack_id}</code> · {esc(title)} — {som(price)}")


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


@router.message(Command("admin"))
async def admin_help(msg: Message):
    if not is_admin(msg.from_user.id):
        return
    await msg.answer(
        "🛠 <b>Admin buyruqlari</b>\n"
        "(qulayroq: pastdagi «🛠 Admin panel» tugmasi)\n\n"
        "/orders — ochiq buyurtmalar\n"
        "/stats — savdo statistikasi\n"
        "/packs — paketlar va narxlar\n"
        "/setprice ID NARX — narxni o'zgartirish\n"
        "/addpack ALMAZ NARX [Nomi] — paket qo'shish\n"
        "/delpack ID — paketni o'chirish\n\n"
        "🤖 /yupay — YuPay balansi va avtomatik yetkazish"
    )


# ---------------- admin panel (buttons) ----------------

PANEL_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="📋 Ochiq buyurtmalar", callback_data="ap:orders")],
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
        f"⏳ Ochiq buyurtmalar: {len(db.open_orders())} ta"
    )


def prices_kb() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"{p['title']} — {som(p['price'])}",
                                  callback_data=f"ap:pk:{p['id']}")] for p in db.packs()]
    return InlineKeyboardMarkup(inline_keyboard=rows + [BACK_ROW])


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


# ---------------- YuPay auto-delivery ----------------

_running: set[int] = set()


async def notify_admins(bot: Bot, text: str, order_id: int | None = None):
    kb = None
    if order_id is not None:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🔁 Qayta urinish", callback_data=f"yp:go:{order_id}"),
            InlineKeyboardButton(text="🎁 Qo'lda yuborildi", callback_data=f"done:{order_id}"),
        ]])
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
                await yp.place_order(moid, pack["yupay_sku_id"], pack["yupay_price"],
                                     {pack["yupay_field"]: o["ff_id"]})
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
            if status == "delivered":
                db.set_yupay(order_id, "delivered")
                if db.set_status(order_id, "done", ("paid",)):
                    try:
                        await bot.send_message(o["user_id"], (
                            f"🎁 Buyurtma #{order_id}: almaz akkauntingizga yuborildi! "
                            "Xaridingiz uchun rahmat 💎"))
                    except Exception as e:
                        logging.warning("Could not notify user %s: %s", o["user_id"], e)
                await notify_admins(bot, (
                    f"✅ #{order_id}: YuPay yetkazdi ({esc(o['pack_title'])}, "
                    f"${st.get('price_usd', '?')})."))
                return
            if status == "failed":
                db.set_yupay(order_id, "failed")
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
        "/yupay_skus — YuPay paketlari ro'yxati\n"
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
    for p in db.packs():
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


async def _resume_deliveries(bot: Bot):
    if not yp:
        return
    for o in db.yupay_inflight():
        start_delivery(bot, o["id"])


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=False)
    await _resume_deliveries(bot)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
