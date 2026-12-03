"""AniSensei: send a code, get an anime card (poster, genre, episodes, rating, story,
official trailer, where to watch legally). Users must join the required channels first.

The bot shares information about anime; it does not host or send episodes.
"""

import asyncio
import html
import logging
import os

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatMemberStatus, ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup)
from dotenv import load_dotenv

from db import DB

load_dotenv()
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x) for x in os.environ["ADMIN_IDS"].replace(" ", "").split(",") if x}
PROMO = os.environ.get("PROMO", "💎 Genshin, Honkai va boshqa o'yinlarga donat — @TezDonatUz_bot")
db = DB(os.environ.get("DB_PATH", "anime.db"))
router = Router()

BTN_ADMIN = "🛠 Admin panel"
BTN_CANCEL = "❌ Bekor qilish"
CANCEL_KB = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_CANCEL)]], resize_keyboard=True)


def esc(t) -> str:
    return html.escape(str(t or ""))


def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS


def main_kb(uid: int):
    if is_admin(uid):
        return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN_ADMIN)]], resize_keyboard=True)
    return None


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
    if is_admin(uid):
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
        "🔢 Anime <b>kodini</b> yuboring — men u haqida hammasini aytaman:\n"
        "poster, janr, qismlar, reyting, treyler va qayerda ko'rish mumkinligi.\n\n"
        "Masalan: <code>1</code>\n"
        "🔍 Nomi bo'yicha qidirish: <code>/top naruto</code>",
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


def card_text(a) -> str:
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
    if PROMO:
        lines += ["", esc(PROMO)]
    return "\n".join(lines)[:1024]


def card_kb(a):
    rows = []
    if a["trailer"]:
        rows.append([InlineKeyboardButton(text="▶️ Rasmiy treyler", url=a["trailer"])])
    if a["watch"]:
        rows.append([InlineKeyboardButton(text="📺 Qayerda ko'rish (rasmiy)", url=a["watch"])])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def send_card(msg: Message, code: str):
    a = db.get(code)
    if not a:
        await msg.answer(f"😔 <code>{esc(code)}</code> kodli anime topilmadi. Kodni tekshirib qayta yuboring.")
        return
    db.seen(code)
    if a["photo"]:
        await msg.answer_photo(a["photo"], caption=card_text(a), reply_markup=card_kb(a))
    else:
        await msg.answer(card_text(a), reply_markup=card_kb(a))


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


# ---------- admin ----------

PANEL = InlineKeyboardMarkup(inline_keyboard=[
    [InlineKeyboardButton(text="➕ Anime qo'shish", callback_data="ad:add")],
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
        "/stats — statistika\n\n"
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
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
