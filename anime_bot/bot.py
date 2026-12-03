"""AniSensei: send a code, get an anime card (poster, genre, episodes, rating, story,
official trailer, where to watch legally). Users must join the required channels first.

The bot shares information about anime; it does not host or send episodes.
"""

import asyncio
import html
import logging
import os
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatMemberStatus, ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, LinkPreviewOptions, Message, ReplyKeyboardMarkup)
from dotenv import load_dotenv

from db import DB
from lookup import find
import live
import publish as site

load_dotenv()
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x) for x in os.environ["ADMIN_IDS"].replace(" ", "").split(",") if x}
SUPPORT = os.environ.get("SUPPORT", "RAKHIMOV_24_04").lstrip("@")
PROMO = os.environ.get("PROMO", "💎 Genshin, Honkai va boshqa o'yinlarga donat — @TezDonatUz_bot")
db = DB(os.environ.get("DB_PATH", "anime.db"))
SITE_DIRTY = asyncio.Event()
router = Router()

BTN_ADMIN = "🛠 Admin panel"
BTN_CANCEL = "❌ Bekor qilish"
BTN_SEARCH = "🔍 Anime izlash"
BTN_VIP = "💎 VIP"
BTN_HELP = "📚 Qo'llanma"
BTN_ADS = "💰 Reklama va homiylik"
BTN_NEW = "📅 Bugungi yangi qismlar"
BTN_QUIZ = "🎯 Viktorina"
CANCEL_KB = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_CANCEL)]], resize_keyboard=True)
SEARCH_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="🏷 Anime nomi orqali", callback_data="s:name"),
     InlineKeyboardButton(text="⏱ So'nggi qo'shilganlar", callback_data="s:new")],
    [InlineKeyboardButton(text="💬 Janr orqali qidirish", callback_data="s:genre")],
    [InlineKeyboardButton(text="📌 Kod orqali", callback_data="s:code"),
     InlineKeyboardButton(text="👁 Eng ko'p ko'rilgan", callback_data="s:top")],
    [InlineKeyboardButton(text="📚 Barcha animelar", callback_data="s:all:0")],
])


def esc(t) -> str:
    return html.escape(str(t or ""))


def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS


def main_kb(uid: int):
    rows = [[KeyboardButton(text=BTN_SEARCH)],
            [KeyboardButton(text=BTN_NEW), KeyboardButton(text=BTN_QUIZ)],
            [KeyboardButton(text=BTN_VIP), KeyboardButton(text=BTN_HELP)],
            [KeyboardButton(text=BTN_ADS)]]
    if is_admin(uid):
        rows.append([KeyboardButton(text=BTN_ADMIN)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def is_vip(uid: int) -> bool:
    return db.vip_until(uid) > time.time()


class Find(StatesGroup):
    name = State()


class Add(StatesGroup):
    code = State()
    photo = State()
    title = State()
    genre = State()
    episodes = State()
    rating = State()
    about = State()
    trailer = State()
    watch = State()


CLIP_MAX_SECONDS = 300  # own reviews / recommendations, not episodes


class Clip(StatesGroup):
    code = State()
    video = State()


class Quick(StatesGroup):
    code = State()
    title = State()


class Broadcast(StatesGroup):
    text = State()


# ---------- required channels ----------

async def missing_channels(bot: Bot, uid: int):
    """Channels the user has not joined. A channel the bot cannot check is skipped."""
    out = []
    for ch in db.channels():
        try:
            m = await bot.get_chat_member(ch["chat"], uid)
            if m.status in (ChatMemberStatus.LEFT, ChatMemberStatus.KICKED):
                out.append(ch)
        except Exception as e:
            logging.warning("Can't check %s: %s", ch["chat"], e)
    return out


def join_kb(chs):
    rows = [[InlineKeyboardButton(text=f"➕ {c['title'] or c['chat']}", url=c["link"])] for c in chs]
    rows.append([InlineKeyboardButton(text="✅ Tekshirish", callback_data="check")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def gate(msg_or_cb, bot: Bot, uid: int) -> bool:
    """True if the user may continue; otherwise asks them to join."""
    if is_admin(uid) or is_vip(uid):
        return True
    miss = await missing_channels(bot, uid)
    if not miss:
        return True
    text = ("🔒 Botdan foydalanish uchun quyidagi kanallarga obuna bo'ling, "
            "keyin <b>✅ Tekshirish</b> ni bosing:")
    target = msg_or_cb.message if isinstance(msg_or_cb, CallbackQuery) else msg_or_cb
    await target.answer(text, reply_markup=join_kb(miss))
    return False


# ---------- users ----------

@router.message(CommandStart())
async def start(msg: Message, state: FSMContext, bot: Bot, command: CommandObject):
    await state.clear()
    db.touch(msg.from_user.id, msg.from_user.username)
    if not await gate(msg, bot, msg.from_user.id):
        return
    if command.args:  # t.me/AniSenseiBot?start=125 opens that code directly
        await send_card(msg, command.args.strip())
        return
    await msg.answer(
        f"🎌 Salom, <b>{esc(msg.from_user.first_name)}</b>! <b>AniSensei</b>ga xush kelibsiz 🌸\n\n"
        "🔢 Anime <b>kodini</b> yuboring yoki <b>🔍 Anime izlash</b> ni bosing.\n"
        "Poster, janr, qismlar, reyting, treyler va qayerda ko'rish mumkinligini aytaman.",
        reply_markup=main_kb(msg.from_user.id))


@router.callback_query(F.data == "check")
async def check(cb: CallbackQuery, bot: Bot):
    miss = await missing_channels(bot, cb.from_user.id)
    if miss:
        await cb.answer("❌ Hali hamma kanalga obuna bo'lmadingiz", show_alert=True)
        try:
            await cb.message.edit_reply_markup(reply_markup=join_kb(miss))
        except Exception:
            pass
        return
    await cb.answer("✅ Rahmat!")
    try:
        await cb.message.delete()
    except Exception:
        pass
    await cb.message.answer("✅ Obuna tasdiqlandi! Endi anime <b>kodini</b> yuboring 🔢",
                            reply_markup=main_kb(cb.from_user.id))


def card_text(a, promo=True) -> str:
    lines = [f"🎬 <b>{esc(a['title'])}</b>", ""]
    if a["genre"]:
        lines.append(f"🎭 Janr: {esc(a['genre'])}")
    if a["episodes"]:
        lines.append(f"📺 Qismlar: {esc(a['episodes'])}")
    if a["rating"]:
        lines.append(f"⭐ Reyting: {esc(a['rating'])}")
    if a["about"]:
        lines += ["", f"📝 {esc(a['about'])}"]
    lines += ["", f"🔢 Kod: <code>{esc(a['code'])}</code>"]
    if PROMO and promo:
        lines += ["", esc(PROMO)]
    return "\n".join(lines)[:1024]


def card_kb(a):
    from urllib.parse import quote
    q = quote(a["title"] or "")
    rows = []
    if a["trailer"]:
        rows.append([InlineKeyboardButton(text="▶️ Rasmiy treyler", url=a["trailer"])])
    if a["watch"]:
        rows.append([InlineKeyboardButton(text="📺 Qayerda ko'rish (rasmiy)", url=a["watch"])])
    # Licensed places to watch, searched by title: official YouTube anime channels
    # (free, legal) and Crunchyroll.
    rows.append([
        InlineKeyboardButton(text="🆓 Muse Asia", url=f"https://www.youtube.com/@MuseAsia/search?query={q}"),
        InlineKeyboardButton(text="🆓 Ani-One", url=f"https://www.youtube.com/@AniOneAsia/search?query={q}"),
    ])
    rows.append([InlineKeyboardButton(text="🍥 Crunchyroll", url=f"https://www.crunchyroll.com/search?q={q}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_card(msg: Message, code: str, uid: int | None = None):
    a = db.get(code)
    if not a:
        await msg.answer(f"😔 <code>{esc(code)}</code> kodli anime topilmadi. Kodni tekshirib qayta yuboring.")
        return
    db.seen(code)
    promo = not is_vip(uid or msg.chat.id)
    if a["photo"]:
        await msg.answer_photo(a["photo"], caption=card_text(a, promo), reply_markup=card_kb(a))
    else:
        await msg.answer(card_text(a, promo), reply_markup=card_kb(a))
    clip = db.clip(code)
    if clip:
        await msg.answer_video(clip["file_id"], caption=("🎙 <b>AniSensei sharhi</b>"
                               + (f"\n\n{esc(clip['caption'])}" if clip["caption"] else "")))
    if a["trailer"]:
        # The link preview plays the official trailer inside Telegram.
        await msg.answer(f"▶️ <b>Treyler</b> — shu yerda ko'ring 👇\n{a['trailer']}",
                         link_preview_options=LinkPreviewOptions(url=a["trailer"],
                                                                 prefer_large_media=True))


def list_kb(rows, extra=None):
    kb = [[InlineKeyboardButton(text=f"{r['title']}"[:60], callback_data=f"a:{r['code']}")]
          for r in rows]
    return InlineKeyboardMarkup(inline_keyboard=kb + (extra or []))


@router.message(F.text == BTN_SEARCH)
async def search_menu(msg: Message, state: FSMContext, bot: Bot):
    await state.clear()
    if await gate(msg, bot, msg.from_user.id):
        await msg.answer("🔍 Qidiruv turini tanlang:", reply_markup=SEARCH_KB)


@router.callback_query(F.data.startswith("s:"))
async def search_cb(cb: CallbackQuery, state: FSMContext, bot: Bot):
    if not await gate(cb, bot, cb.from_user.id):
        await cb.answer()
        return
    await cb.answer()
    kind = cb.data.split(":")[1]
    if kind == "name":
        await state.set_state(Find.name)
        await cb.message.answer("🏷 Anime nomini yozing:", reply_markup=CANCEL_KB)
    elif kind == "code":
        await cb.message.answer("📌 Anime kodini yuboring, masalan <code>1</code>")
    elif kind in ("new", "top"):
        rows = db.latest() if kind == "new" else db.popular()
        head = "⏱ So'nggi qo'shilganlar:" if kind == "new" else "👁 Eng ko'p ko'rilganlar:"
        await cb.message.answer(head if rows else "Hali anime yo'q.", reply_markup=list_kb(rows))
    elif kind == "genre":
        gs = db.genres()
        if not gs:
            await cb.message.answer("Hali janrlar yo'q.")
            return
        kb = [[InlineKeyboardButton(text=g, callback_data=f"g:{g}"[:64])] for g in gs[:40]]
        await cb.message.answer("💬 Janrni tanlang:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    elif kind == "all":
        page = int(cb.data.split(":")[2])
        rows, total = db.page(page)
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"s:all:{page - 1}"))
        if (page + 1) * 10 < total:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=f"s:all:{page + 1}"))
        text = f"📚 Barcha animelar ({total} ta) — {page + 1}-sahifa:" if rows else "Hali anime yo'q."
        markup = list_kb(rows, [nav] if nav else None)
        if page and cb.message.reply_markup:
            try:
                await cb.message.edit_text(text, reply_markup=markup)
                return
            except Exception:
                pass
        await cb.message.answer(text, reply_markup=markup)


@router.callback_query(F.data.startswith("g:"))
async def genre_cb(cb: CallbackQuery, bot: Bot):
    await cb.answer()
    if not await gate(cb, bot, cb.from_user.id):
        return
    g = cb.data[2:]
    rows = db.by_genre(g)
    await cb.message.answer(f"💬 <b>{esc(g)}</b>:" if rows else "Topilmadi.", reply_markup=list_kb(rows))


@router.callback_query(F.data.startswith("a:"))
async def anime_cb(cb: CallbackQuery, bot: Bot):
    await cb.answer()
    if await gate(cb, bot, cb.from_user.id):
        await send_card(cb.message, cb.data[2:], cb.from_user.id)


@router.message(Find.name)
async def find_name(msg: Message, state: FSMContext):
    if msg.text == BTN_CANCEL:
        await state.clear()
        await msg.answer("Bekor qilindi.", reply_markup=main_kb(msg.from_user.id))
        return
    q = (msg.text or "").strip()
    if len(q) < 2:
        await msg.answer("Kamida 2 ta harf yozing.")
        return
    await state.clear()
    rows = db.search(q)
    await msg.answer("🔍 Topildi:" if rows else "😔 Topilmadi. Boshqacha yozib ko'ring.",
                     reply_markup=list_kb(rows) if rows else main_kb(msg.from_user.id))
    if rows:
        await msg.answer("⬆️ Animeni tanlang", reply_markup=main_kb(msg.from_user.id))


@router.message(F.text == BTN_VIP)
async def vip(msg: Message):
    until = db.vip_until(msg.from_user.id)
    if until > time.time():
        await msg.answer(f"💎 Siz VIP'siz! Muddati: {time.strftime('%d.%m.%Y', time.localtime(until))}")
        return
    await msg.answer(
        "💎 <b>VIP imkoniyatlari</b>\n\n"
        "✅ Kanallarga obunasiz foydalanish\n✅ Reklamasiz\n✅ Yangi animelar birinchi bo'lib\n\n"
        f"Olish uchun yozing: @{esc(SUPPORT)}\nID'ingiz: <code>{msg.from_user.id}</code>")


@router.message(F.text == BTN_HELP)
async def help_(msg: Message):
    await msg.answer(
        "📚 <b>Qo'llanma</b>\n\n"
        "1️⃣ Kanaldagi postdan anime <b>kodini</b> oling\n"
        "2️⃣ Kodni shu botga yuboring, masalan <code>12</code>\n"
        "3️⃣ Bot anime haqida ma'lumot, treyler va rasmiy ko'rish joyini beradi\n\n"
        "🔍 <b>Anime izlash</b> — nomi, janri yoki ro'yxatdan topish\n"
        "📅 <b>Bugungi yangi qismlar</b> — bugun qaysi animelarning yangi qismi chiqadi. "
        "🔔 bosing — yangi qism chiqqanda bot sizga xabar beradi\n"
        "🎯 <b>Viktorina</b> — personajni toping, ochko yig'ing, haftalik reytingda birinchi bo'ling\n"
        "💎 <b>VIP</b> — obunasiz va reklamasiz foydalanish")


@router.message(F.text == BTN_ADS)
async def ads(msg: Message):
    await msg.answer(f"💰 <b>Reklama va homiylik</b>\n\n👥 Foydalanuvchilar: {db.counts()['users']}\n"
                     f"Reklama joylash uchun: @{esc(SUPPORT)}")


@router.message(Command("vip"))
async def give_vip(msg: Message, command: CommandObject):
    if not is_admin(msg.from_user.id):
        return
    try:
        uid, days = (int(x) for x in (command.args or "").split())
    except ValueError:
        await msg.answer("Format: <code>/vip USER_ID KUN</code>, masalan <code>/vip 12345 30</code>")
        return
    until = db.set_vip(uid, days)
    await msg.answer(f"💎 VIP berildi: {uid}, {time.strftime('%d.%m.%Y', time.localtime(until))} gacha")
    try:
        await msg.bot.send_message(uid, f"💎 Sizga VIP berildi! {days} kun. Rahmat 🌸")
    except Exception:
        pass


@router.message(Command("top"))
async def search(msg: Message, command: CommandObject, bot: Bot):
    if not await gate(msg, bot, msg.from_user.id):
        return
    q = (command.args or "").strip()
    if len(q) < 2:
        await msg.answer("Format: <code>/top nomi</code>, masalan <code>/top one piece</code>")
        return
    rows = db.search(q)
    if not rows:
        await msg.answer("😔 Topilmadi.")
        return
    await msg.answer("🔍 Topildi:\n\n" + "\n".join(
        f"<code>{esc(r['code'])}</code> — {esc(r['title'])}" for r in rows))


# ---------- today's new episodes + reminders ----------

def watch_rows(title: str):
    from urllib.parse import quote
    q = quote(title or "")
    return [[InlineKeyboardButton(text="🆓 Muse Asia", url=f"https://www.youtube.com/@MuseAsia/search?query={q}"),
             InlineKeyboardButton(text="🆓 Ani-One", url=f"https://www.youtube.com/@AniOneAsia/search?query={q}")],
            [InlineKeyboardButton(text="🍥 Crunchyroll", url=f"https://www.crunchyroll.com/search?q={q}")]]


def hm(at) -> str:
    return at.strftime("%H:%M") if at else "—"


@router.message(F.text == BTN_NEW)
async def new_eps(msg: Message, state: FSMContext, bot: Bot):
    await state.clear()
    db.touch(msg.from_user.id, msg.from_user.username)
    if not await gate(msg, bot, msg.from_user.id):
        return
    wait = await msg.answer("⏳ Bugungi jadval yuklanmoqda...")
    try:
        shows = await live.today()
    except Exception as e:
        logging.warning("schedule: %s", e)
        await wait.edit_text("😔 Jadvalni hozir olib bo'lmadi. Birozdan keyin qayta urining.")
        return
    if not shows:
        await wait.edit_text("📅 Bugun yangi qism chiqadigan anime topilmadi.")
        return
    now = live.datetime.now(live.LOCAL)
    shows = sorted(shows, key=lambda s: -s["members"])[:30]
    shows.sort(key=lambda s: s["at"])
    kb = [[InlineKeyboardButton(text=f"{'✅' if s['at'] <= now else '🕐'} {hm(s['at'])} · {s['title']}"[:60],
                                callback_data=f"ep:{s['id']}")] for s in shows]
    kb.append([InlineKeyboardButton(text="🔔 Mening eslatmalarim", callback_data="subs")])
    day = live.DAYS_UZ[now.weekday()]
    await wait.edit_text(
        f"📅 <b>Bugun, {day} — yangi qismlar</b>\n\n"
        "Vaqtlar Toshkent vaqtida, Yaponiyada efirga chiqish vaqti.\n"
        "✅ — chiqdi, 🕐 — hali chiqmagan\n\n"
        "Animeni bosing va 🔔 <b>Eslatma</b> qo'ying: har hafta yangi qism chiqqanda xabar beraman.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))


def show_kb(s, uid):
    on = db.is_sub(uid, s["id"])
    rows = [[InlineKeyboardButton(text="🔕 Eslatmani o'chirish" if on else "🔔 Eslatma qo'yish",
                                  callback_data=f"sub:{s['id']}")]]
    return InlineKeyboardMarkup(inline_keyboard=rows + watch_rows(s["title"]))


def show_text(s) -> str:
    lines = [f"🎬 <b>{esc(s['title'])}</b>", ""]
    if s.get("at"):
        lines.append(f"🗓 Har {live.DAYS_UZ[s['at'].weekday()].lower()}, {hm(s['at'])} (Toshkent vaqti)")
    if s.get("episodes"):
        lines.append(f"📺 Qismlar: {s['episodes']} ta")
    if s.get("score"):
        lines.append(f"⭐ Reyting: {s['score']}/10")
    lines += ["", "Rasmiy joyda ko'ring 👇"]
    return "\n".join(lines)


@router.callback_query(F.data.startswith("ep:"))
async def ep_cb(cb: CallbackQuery, bot: Bot):
    await cb.answer()
    if not await gate(cb, bot, cb.from_user.id):
        return
    s = await live.show(int(cb.data[3:]))
    if not s:
        await cb.message.answer("😔 Ma'lumot topilmadi.")
        return
    if s["photo"]:
        try:
            await cb.message.answer_photo(s["photo"], caption=show_text(s),
                                          reply_markup=show_kb(s, cb.from_user.id))
            return
        except Exception as e:
            logging.warning("photo %s: %s", s["photo"], e)
    await cb.message.answer(show_text(s), reply_markup=show_kb(s, cb.from_user.id))


@router.callback_query(F.data.startswith("sub:"))
async def sub_cb(cb: CallbackQuery):
    mal_id = int(cb.data[4:])
    s = await live.show(mal_id)
    title = s["title"] if s else "Anime"
    on = db.subscribe(cb.from_user.id, mal_id, title)
    await cb.answer("🔔 Eslatma qo'yildi! Yangi qism chiqqanda xabar beraman." if on
                    else "🔕 Eslatma o'chirildi.", show_alert=on)
    if s:
        try:
            await cb.message.edit_reply_markup(reply_markup=show_kb(s, cb.from_user.id))
        except Exception:
            pass


@router.callback_query(F.data == "subs")
async def subs_cb(cb: CallbackQuery):
    await cb.answer()
    rows = db.my_subs(cb.from_user.id)
    if not rows:
        await cb.message.answer("🔔 Sizda hali eslatma yo'q.\n📅 Bugungi yangi qismlar ro'yxatidan "
                                "animeni tanlab, 🔔 Eslatma qo'yish ni bosing.")
        return
    kb = [[InlineKeyboardButton(text=f"🔕 {r['title']}"[:60], callback_data=f"sub:{r['mal_id']}")]
          for r in rows]
    await cb.message.answer("🔔 <b>Mening eslatmalarim</b>\nO'chirish uchun bosing:",
                            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))


async def reminder_loop(bot: Bot):
    """Every 10 minutes: tell subscribers when a show they follow has just aired."""
    while True:
        await asyncio.sleep(600)
        try:
            watched = db.watched_ids()
            if not watched:
                continue
            now = live.datetime.now(live.LOCAL)
            for s in await live.today(now):
                if s["id"] not in watched or not s["at"] or not (
                        now - live.timedelta(hours=6) <= s["at"] <= now):
                    continue
                if not db.mark_notified(s["id"], s["at"].strftime("%Y-%m-%d")):
                    continue
                text = (f"🔔 <b>{esc(s['title'])}</b> — yangi qism chiqdi!\n\n"
                        "Yaponiyada efirga uzatildi. Rasmiy saytlarda odatda bir necha soat ichida "
                        "paydo bo'ladi 👇")
                kb = InlineKeyboardMarkup(inline_keyboard=watch_rows(s["title"]) + [[
                    InlineKeyboardButton(text="🔕 Eslatmani o'chirish", callback_data=f"sub:{s['id']}")]])
                for uid in db.subscribers(s["id"]):
                    try:
                        await bot.send_message(uid, text, reply_markup=kb)
                    except Exception:
                        pass
                    await asyncio.sleep(0.05)
        except Exception as e:
            logging.warning("reminder loop: %s", e)


# ---------- quiz ----------

def week_key() -> str:
    y, w, _ = live.datetime.now(live.LOCAL).isocalendar()
    return f"{y}-{w:02d}"


QUIZ_KB = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="▶️ Boshlash", callback_data="qz:next")],
    [InlineKeyboardButton(text="🏆 Haftalik reyting", callback_data="qz:top")],
])


@router.message(F.text == BTN_QUIZ)
async def quiz_menu(msg: Message, state: FSMContext, bot: Bot):
    await state.clear()
    db.touch(msg.from_user.id, msg.from_user.username)
    if not await gate(msg, bot, msg.from_user.id):
        return
    await msg.answer(
        "🎯 <b>Anime viktorina</b>\n\n"
        "Rasmda personaj chiqadi — u qaysi animedan ekanini toping!\n"
        "✅ To'g'ri javob — 1 ochko.\n"
        "🏆 Haftalik reyting har dushanba yangidan boshlanadi.",
        reply_markup=QUIZ_KB)


async def ask(msg: Message, uid: int):
    try:
        q = await live.question()
    except Exception as e:
        logging.warning("quiz: %s", e)
        await msg.answer("😔 Savolni hozir tayyorlab bo'lmadi. Birozdan keyin urining.",
                         reply_markup=QUIZ_KB)
        return
    db.quiz_open(uid, q["answer"], q["options"][q["answer"]])
    kb = [[InlineKeyboardButton(text=o[:60], callback_data=f"qa:{i}")] for i, o in enumerate(q["options"])]
    caption = "❓ <b>Bu personaj qaysi animedan?</b>"
    try:
        await msg.answer_photo(q["photo"], caption=caption,
                               reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    except Exception as e:  # the image could not be fetched: try another question
        logging.warning("quiz photo: %s", e)
        db.quiz_take(uid)
        await msg.answer("🔄 Boshqa savol tayyorlanmoqda...")
        await ask(msg, uid)


@router.callback_query(F.data.startswith("qz:"))
async def quiz_cb(cb: CallbackQuery, bot: Bot):
    await cb.answer()
    if not await gate(cb, bot, cb.from_user.id):
        return
    if cb.data == "qz:next":
        await ask(cb.message, cb.from_user.id)
        return
    week = week_key()
    top = db.quiz_top(week)
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{medals[i] if i < 3 else f'{i + 1}.'} {esc(r['name'] or 'Foydalanuvchi')} — "
             f"{r['ok']} ochko" for i, r in enumerate(top)]
    me = db.quiz_rank(cb.from_user.id, week)
    mine = (f"\n\nSiz: {me[0]}-o'rin, {me[1]} ochko ({me[2]} ta savoldan)" if me
            else "\n\nSiz bu hafta hali o'ynamadingiz.")
    await cb.message.answer("🏆 <b>Haftalik reyting</b>\n\n" + ("\n".join(lines) or "Hali hech kim o'ynamadi.")
                            + mine, reply_markup=QUIZ_KB)


@router.callback_query(F.data.startswith("qa:"))
async def answer_cb(cb: CallbackQuery):
    open_q = db.quiz_take(cb.from_user.id)
    if not open_q:
        await cb.answer("Bu savol yopilgan. Yangisini oling 👇")
        return
    pick = int(cb.data[3:])
    ok = pick == open_q["answer"]
    name = cb.from_user.first_name or cb.from_user.username or "Foydalanuvchi"
    score = db.quiz_score(cb.from_user.id, name[:40], week_key(), ok)
    await cb.answer("✅ To'g'ri!" if ok else "❌ Noto'g'ri")
    result = ("✅ <b>To'g'ri!</b> +1 ochko" if ok else "❌ <b>Noto'g'ri.</b>")
    result += f"\nJavob: <b>{esc(open_q['title'])}</b>\n\n📊 Bu hafta: {score['ok']} ochko ({score['total']} ta savol)"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➡️ Keyingi savol", callback_data="qz:next")],
        [InlineKeyboardButton(text="🏆 Reyting", callback_data="qz:top")]])
    try:
        await cb.message.edit_caption(caption=f"❓ Bu personaj qaysi animedan?\n\n{result}", reply_markup=kb)
    except Exception:
        await cb.message.answer(result, reply_markup=kb)


# ---------- admin ----------

PANEL = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="⚡ Tez qo'shish (avtomatik)", callback_data="ad:quick")],
    [InlineKeyboardButton(text="➕ Anime qo'shish (qo'lda)", callback_data="ad:add")],
    [InlineKeyboardButton(text="🎙 Mening videom (sharh)", callback_data="ad:clip")],
    [InlineKeyboardButton(text="📋 Kodlar ro'yxati", callback_data="ad:list")],
    [InlineKeyboardButton(text="📢 Kanallar", callback_data="ad:ch")],
    [InlineKeyboardButton(text="📊 Statistika", callback_data="ad:stats")],
    [InlineKeyboardButton(text="✉️ Hammaga xabar", callback_data="ad:bc")],
])
HELP = ("🛠 <b>Admin</b>\n\n"
        "/add — anime qo'shish (bosqichma-bosqich)\n"
        "/del KOD — o'chirish\n"
        "/list — barcha kodlar\n"
        "/addchannel @kanal [havola] — majburiy kanal qo'shish\n"
        "/delchannel @kanal — kanalni olib tashlash\n"
        "/stats — statistika\n"
        "/vip USER_ID KUN — VIP berish\n"
        "/sayt — saytni hozir yangilash\n"
        "🎙 Mening videom — animega o'z sharh videongiz (5 daqiqagacha)\n\n"
        "⚠️ Kanal tekshirilishi uchun botni o'sha kanalga <b>admin</b> qiling.")


@router.message(F.text == BTN_ADMIN)
@router.message(Command("admin"))
async def panel(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    await state.clear()
    await msg.answer(HELP, reply_markup=PANEL)


@router.message(F.text == BTN_CANCEL)
async def cancel(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("Bekor qilindi.", reply_markup=main_kb(msg.from_user.id))


@router.callback_query(F.data.startswith("ad:"))
async def panel_cb(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    act = cb.data[3:]
    await cb.answer()
    if act == "add":
        await start_add(cb.message, state)
    elif act == "clip":
        await state.set_state(Clip.code)
        await cb.message.answer(
            "🎙 <b>O'z videongiz</b> — sharh yoki tavsiya, 5 daqiqagacha.\n"
            "Anime kartochkasi bilan birga ko'rsatiladi.\n\n🔢 Qaysi anime kodiga?",
            reply_markup=CANCEL_KB)
    elif act == "quick":
        await state.set_state(Quick.code)
        await cb.message.answer("⚡ <b>Tez qo'shish</b>\n\n🔢 Kod yozing (masalan <code>1</code>):",
                                reply_markup=CANCEL_KB)
    elif act == "list":
        await list_codes(cb.message)
    elif act == "ch":
        chs = db.channels()
        await cb.message.answer(
            "📢 <b>Majburiy kanallar</b>\n\n"
            + ("\n".join(f"• {esc(c['chat'])} — {esc(c['link'])}" for c in chs) or "Hali yo'q")
            + "\n\nQo'shish: <code>/addchannel @kanal</code>\nO'chirish: <code>/delchannel @kanal</code>")
    elif act == "stats":
        await stats(cb.message)
    elif act == "bc":
        await state.set_state(Broadcast.text)
        await cb.message.answer(f"✉️ Xabarni yuboring. U {db.counts()['users']} ta foydalanuvchiga boradi.",
                                reply_markup=CANCEL_KB)


@router.message(Clip.code)
async def clip_code(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id) or msg.text == BTN_CANCEL:
        return await cancel(msg, state)
    code = (msg.text or "").strip()
    if not db.get(code):
        await msg.answer("Bunday kodli anime yo'q. Avval animeni qo'shing yoki boshqa kod yozing:")
        return
    await state.update_data(code=code)
    await state.set_state(Clip.video)
    await msg.answer("📹 Videoni yuboring (5 daqiqagacha). Izoh (caption) yozsangiz, u ham chiqadi.\n"
                     "O'chirish: <code>-</code>")


@router.message(Clip.video)
async def clip_video(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id) or msg.text == BTN_CANCEL:
        return await cancel(msg, state)
    data = await state.get_data()
    if (msg.text or "").strip() == "-":
        await state.clear()
        await msg.answer("🗑 Video olib tashlandi" if db.del_clip(data["code"]) else "Video yo'q edi",
                         reply_markup=main_kb(msg.from_user.id))
        return
    v = msg.video
    if not v:
        await msg.answer("Video yuboring (fayl emas, video sifatida) yoki <code>-</code>.")
        return
    if (v.duration or 0) > CLIP_MAX_SECONDS:
        await msg.answer("⏱ Video 5 daqiqadan uzun. Bu joy qisqa sharh va tavsiyalar uchun — "
                         "qisqartirib qayta yuboring.")
        return
    await state.clear()
    db.set_clip(data["code"], v.file_id, (msg.caption or "")[:900] or None)
    SITE_DIRTY.set()
    await msg.answer("✅ Video qo'shildi! Foydalanuvchilar shunday ko'radi:",
                     reply_markup=main_kb(msg.from_user.id))
    await send_card(msg, data["code"], msg.from_user.id)


@router.message(Quick.code)
async def quick_code(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id) or msg.text == BTN_CANCEL:
        return await cancel(msg, state)
    code = (msg.text or "").strip()
    if not code or len(code) > 20:
        await msg.answer("Qisqa kod yozing, masalan <code>12</code>")
        return
    await state.update_data(code=code)
    await state.set_state(Quick.title)
    await msg.answer("🎬 Anime <b>nomini</b> yozing (inglizcha yoki yaponcha, masalan "
                     "<code>Jujutsu Kaisen</code>):")


@router.message(Quick.title)
async def quick_title(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id) or msg.text == BTN_CANCEL:
        return await cancel(msg, state)
    q = (msg.text or "").strip()
    await msg.answer("🔎 Qidirilmoqda...")
    try:
        found = await find(q)
    except Exception as e:
        await msg.answer(f"❌ Ma'lumot olib bo'lmadi ({esc(e)}). Keyinroq urining yoki qo'lda qo'shing.")
        return
    if not found:
        await msg.answer("😔 Topilmadi. Nomini boshqacha yozing:")
        return
    data = await state.get_data()
    await state.update_data(found=found)
    kb = [[InlineKeyboardButton(text=f"{f['title']}"[:60], callback_data=f"qp:{i}")]
          for i, f in enumerate(found)]
    await msg.answer(f"Qaysi biri? (kod: <code>{esc(data['code'])}</code>)",
                     reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))


@router.callback_query(F.data.startswith("qp:"))
async def quick_pick(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer()
        return
    data = await state.get_data()
    found = data.get("found") or []
    i = int(cb.data[3:])
    if i >= len(found) or "code" not in data:
        await cb.answer("Eskirgan, qaytadan boshlang", show_alert=True)
        return
    await cb.answer("Saqlandi ✅")
    card = dict(found[i], code=data["code"])
    await state.clear()
    db.save(card)
    SITE_DIRTY.set()
    await cb.message.answer("✅ Saqlandi! Foydalanuvchilar shunday ko'radi:",
                            reply_markup=main_kb(cb.from_user.id))
    await send_card(cb.message, card["code"], cb.from_user.id)
    await cb.message.answer("⚡ Yana qo'shish: 🛠 Admin panel → Tez qo'shish")


@router.message(Command("add"))
async def add_cmd(msg: Message, state: FSMContext):
    if is_admin(msg.from_user.id):
        await start_add(msg, state)


async def start_add(msg: Message, state: FSMContext):
    await state.clear()
    await state.set_state(Add.code)
    await msg.answer("🔢 Anime uchun <b>kod</b> yozing (masalan <code>1</code>):", reply_markup=CANCEL_KB)


STEPS = [
    (Add.code, "code", "🖼 Poster <b>rasmini</b> yuboring (yoki <code>-</code>):"),
    (Add.photo, "photo", "🎬 Anime <b>nomi</b>:"),
    (Add.title, "title", "🎭 <b>Janr</b> (masalan: Jangari, Fantastika) yoki <code>-</code>:"),
    (Add.genre, "genre", "📺 <b>Qismlar soni</b> (masalan: 24 qism) yoki <code>-</code>:"),
    (Add.episodes, "episodes", "⭐ <b>Reyting</b> (masalan: 8.9/10) yoki <code>-</code>:"),
    (Add.rating, "rating", "📝 Qisqacha <b>syujet</b> yoki <code>-</code>:"),
    (Add.about, "about", "▶️ Rasmiy <b>treyler</b> havolasi (YouTube) yoki <code>-</code>:"),
    (Add.trailer, "trailer", "📺 Rasmiy ko'rish joyi havolasi (Crunchyroll, Netflix...) yoki <code>-</code>:"),
    (Add.watch, "watch", None),
]


def _register(state_obj, key, next_prompt, idx):
    @router.message(state_obj)
    async def step(msg: Message, state: FSMContext):
        if not is_admin(msg.from_user.id):
            return
        if key == "photo":
            if msg.photo:
                val = msg.photo[-1].file_id
            elif (msg.text or "").strip() == "-":
                val = None
            else:
                await msg.answer("Rasm yuboring yoki <code>-</code> yozing.")
                return
        else:
            val = (msg.text or "").strip()
            if not val:
                await msg.answer("Matn yozing.")
                return
            if val == "-":
                if key in ("code", "title"):
                    await msg.answer("Bu maydon majburiy.")
                    return
                val = None
            elif key in ("trailer", "watch") and not val.startswith(("https://", "http://")):
                await msg.answer("Havola <code>https://</code> bilan boshlansin yoki <code>-</code> yozing.")
                return
        if key == "code" and db.get(val):
            await msg.answer(f"ℹ️ <code>{esc(val)}</code> kodi bor — yangi ma'lumot bilan almashtiriladi.")
        await state.update_data(**{key: val})
        if next_prompt:
            await state.set_state(STEPS[idx + 1][0])
            await msg.answer(next_prompt)
            return
        data = await state.get_data()
        await state.clear()
        db.save(data)
        SITE_DIRTY.set()
        await msg.answer("✅ Saqlandi! Foydalanuvchilar shunday ko'radi:",
                         reply_markup=main_kb(msg.from_user.id))
        await send_card(msg, data["code"])
    return step


for _i, (_s, _k, _p) in enumerate(STEPS):
    _register(_s, _k, _p, _i)


@router.message(Command("del"))
async def delete(msg: Message, command: CommandObject):
    if not is_admin(msg.from_user.id):
        return
    code = (command.args or "").strip()
    await msg.answer("🗑 O'chirildi" if code and db.delete(code) else "Format: <code>/del KOD</code>")
    SITE_DIRTY.set()


@router.message(Command("list"))
async def list_cmd(msg: Message):
    if is_admin(msg.from_user.id):
        await list_codes(msg)


async def list_codes(msg: Message):
    rows = db.all()
    if not rows:
        await msg.answer("Hali anime qo'shilmagan. /add")
        return
    lines = [f"<code>{esc(r['code'])}</code> — {esc(r['title'])} · 👁 {r['views']}" for r in rows]
    chunk = "📋 <b>Kodlar</b>\n"
    for line in lines:
        if len(chunk) + len(line) > 3800:
            await msg.answer(chunk)
            chunk = ""
        chunk += "\n" + line
    await msg.answer(chunk)


@router.message(Command("addchannel"))
async def add_channel(msg: Message, command: CommandObject, bot: Bot):
    if not is_admin(msg.from_user.id):
        return
    parts = (command.args or "").split()
    if not parts:
        await msg.answer("Format: <code>/addchannel @kanal</code> (yopiq kanal: "
                         "<code>/addchannel -100123... https://t.me/+havola</code>)")
        return
    chat = parts[0]
    try:
        info = await bot.get_chat(chat)
        me = await bot.get_chat_member(chat, bot.id)
    except Exception as e:
        await msg.answer(f"❌ Kanal topilmadi yoki bot unda yo'q: {esc(e)}")
        return
    if me.status != ChatMemberStatus.ADMINISTRATOR:
        await msg.answer("❌ Avval botni shu kanalga <b>admin</b> qiling.")
        return
    link = parts[1] if len(parts) > 1 else (f"https://t.me/{info.username}" if info.username
                                            else info.invite_link)
    if not link:
        await msg.answer("Yopiq kanal uchun havolani ham yozing: <code>/addchannel -100... https://t.me/+...</code>")
        return
    db.add_channel(str(info.id) if not info.username else f"@{info.username}", info.title, link)
    await msg.answer(f"✅ Qo'shildi: {esc(info.title)}")


@router.message(Command("delchannel"))
async def del_channel(msg: Message, command: CommandObject):
    if not is_admin(msg.from_user.id):
        return
    chat = (command.args or "").strip()
    await msg.answer("🗑 Olib tashlandi" if chat and db.del_channel(chat)
                     else "Format: <code>/delchannel @kanal</code>")


@router.message(Command("sayt"))
async def site_cmd(msg: Message, bot: Bot):
    if not is_admin(msg.from_user.id):
        return
    try:
        st = await site.publish(bot, db, force=True)
    except Exception as e:
        st = f"xato: {e}"
    await msg.answer(f"🌐 Sayt: <b>{esc(st)}</b>\nhttps://rakhimov2404.github.io/InstaPy/anime/\n"
                     "(yangilanish 1–2 daqiqada ko'rinadi)")


@router.message(Command("stats"))
async def stats_cmd(msg: Message):
    if is_admin(msg.from_user.id):
        await stats(msg)


async def stats(msg: Message):
    s = db.counts()
    await msg.answer(f"📊 <b>Statistika</b>\n\n👥 Foydalanuvchilar: {s['users']} (bugun +{s['new']})\n"
                     f"🎬 Animelar: {s['anime']}\n👁 Ko'rishlar: {s['views']}\n"
                     f"📢 Majburiy kanallar: {len(db.channels())}")


@router.message(Broadcast.text)
async def broadcast(msg: Message, state: FSMContext, bot: Bot):
    if not is_admin(msg.from_user.id):
        return
    await state.clear()
    ok = bad = 0
    for uid in db.user_ids():
        try:
            await bot.copy_message(uid, msg.chat.id, msg.message_id)
            ok += 1
        except Exception:
            bad += 1
        await asyncio.sleep(0.05)
    await msg.answer(f"✅ Yuborildi: {ok}\n❌ Yetmadi: {bad}", reply_markup=main_kb(msg.from_user.id))


# ---------- codes ----------

@router.message(F.text)
async def code_msg(msg: Message, bot: Bot):
    db.touch(msg.from_user.id, msg.from_user.username)
    if not await gate(msg, bot, msg.from_user.id):
        return
    text = msg.text.strip()
    if len(text) > 20:
        await msg.answer("🔢 Anime <b>kodini</b> yuboring. Nomi bo'yicha: <code>/top nomi</code>")
        return
    await send_card(msg, text)


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=False)
    asyncio.create_task(site.loop(bot, db, SITE_DIRTY))
    asyncio.create_task(reminder_loop(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
