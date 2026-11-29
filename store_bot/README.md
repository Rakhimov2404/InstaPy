# Rakhimov Store bot (Free Fire almaz)

Telegram'da Free Fire almazlarini sotish uchun bot.

## Mijoz uchun qanday ishlaydi
1. **💎 Almaz sotib olish** tugmasini bosadi va paketni tanlaydi.
2. Free Fire ID raqamini yuboradi.
3. Bot karta raqami va summani ko'rsatadi. Mijoz to'lab, chek rasmini yuboradi.
4. Admin to'lovni tasdiqlaydi, almazni yuboradi va **🎁 Almaz yuborildi** tugmasini bosadi.
   Mijozga har bir bosqichda xabar boradi.

Mijoz yana **💰 Narxlar**, **📦 Buyurtmalarim** va **📞 Aloqa** tugmalaridan foydalana oladi.

## Admin uchun
Har bir yangi buyurtma chek rasmi bilan adminga keladi. Rasm ostida tugmalar bo'ladi:
- **✅ To'lov keldi** yoki **❌ Rad etish**
- keyin **🎁 Almaz yuborildi**

**🛠 Admin panel** tugmasi (faqat adminlarga ko'rinadi):
- 📋 Ochiq buyurtmalar
- 📊 Statistika (savdo, foydalanuvchilar soni)
- 💰 Narxlarni boshqarish — paketni bosib narxini o'zgartirish yoki o'chirish
- ➕ Yangi paket
- 📢 Hammaga xabar yuborish (aksiya, yangilik)

Xuddi shu ishlar buyruqlar bilan ham bajariladi:

| Buyruq | Vazifasi |
|---|---|
| `/admin` | buyruqlar ro'yxati |
| `/orders` | ochiq (tugallanmagan) buyurtmalar |
| `/stats` | bugungi, oylik va jami savdo |
| `/packs` | paketlar va ularning ID raqamlari |
| `/setprice ID NARX` | narxni o'zgartirish |
| `/addpack ALMAZ NARX [Nomi]` | yangi paket qo'shish |
| `/delpack ID` | paketni o'chirish |

Boshlang'ich narxlar faqat **namuna**. Ishga tushirgach, ularni `/setprice` bilan o'zingiznikiga moslang.

## O'rnatish (Termux ichidagi Ubuntu yoki istalgan Linux server)
```
apt install -y python3 python3-venv git
git clone -b claude/rc-configuration-u04hmr https://github.com/rakhimov2404/InstaPy.git
cd InstaPy/store_bot
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
nano .env        # BOT_TOKEN, ADMIN_IDS, CARD_NUMBER ni to'ldiring
python bot.py
```

**Muhim:** bitta bot tokeni bilan bir vaqtda faqat bitta dastur ishlay oladi. Agar Claude'ning
Telegram kanali shu tokenda ishlayotgan bo'lsa, Claude'ni boshqa botga o'tkazing.

## YuPay avtomatik yetkazish

`.env` faylida `YUPAY_KEY=ypk_...` bo'lsa:
1. Botga `/yupay` yozing: balans ko'rinadi.
2. `/yupay_sync` — paketlaringiz YuPay paketlariga avtomatik bog'lanadi.
   Bog'lanmaganlarini `/yupay_skus` va `/yupay_link PAKET_ID SKU_KOD` bilan bog'lang.
3. Shundan keyin:
   - mijoz ID yuborganda bot uni YuPay orqali tekshiradi (noto'g'ri ID / boshqa region rad etiladi, akkaunt nomi ko'rsatiladi);
   - siz **✅ To'lov keldi** ni bossangiz, buyurtma YuPay'ga ketadi, almaz tushgach mijozga avtomatik xabar boradi;
   - balans yetmasa yoki xato bo'lsa, sizga **🔁 Qayta urinish** tugmasi bilan xabar keladi. Qayta urinish bir buyurtmani ikki marta to'lamaydi.

## Mini ilova (Telegram Web App)

`docs/index.html` — to'q ko'k va oltin rangli do'kon sahifasi. Server kerak emas:
bot narxlarni sahifa manziliga qo'shib yuboradi, sahifa buyurtmani (`pack_id`, `ff_id`)
botga qaytaradi va bot odatdagidek davom etadi.

1. GitHub → Settings → Pages → Branch: `claude/rc-configuration-u04hmr`, folder: `/docs` → Save.
2. `.env` ga `WEBAPP_URL=https://<login>.github.io/InstaPy/` yozing va botni qayta ishga tushiring.
3. Pastki menyuda **🛍 Do'konni ochish** tugmasi paydo bo'ladi.

## Mijoz balansi

- **💰 Balans** tugmasi (botda va mini ilovada): balans, hisobni to'ldirish, tarix.
- To'ldirish: mijoz summani tanlaydi → kartaga o'tkazadi → chek yuboradi → admin **✅ Pul keldi** ni bosadi → summa balansga tushadi.
- Xarid: balans yetsa, **💰 Balansdan to'lash** — chek kutilmaydi, YuPay ulangan bo'lsa almaz darhol avtomatik ketadi.
- YuPay yetkaza olmasa, admin **↩️ Balansga qaytarish** bilan pulni qaytaradi.
- Admin: `/topups` (kutilayotganlar), `/addbal USER_ID SUMMA` (tuzatish), statistika jami balanslarni ko'rsatadi.

## Every game in the YuPay catalog

`/yupay_import [markup%]` adds every other game YuPay sells (PUBG Mobile, Mobile Legends,
Genshin, Roblox, ...) as packs with automatic prices: cost x `USD_RATE` x (1 + markup),
rounded up to 500 so'm. Run it again any time: new items are added, removed ones hidden,
your own prices kept. `/yupay_import 20 qayta` reprices every imported pack at 20 %.
The Mini App shows a game picker and asks for exactly the fields each game needs
(for example Mobile Legends: player ID and zone ID).
