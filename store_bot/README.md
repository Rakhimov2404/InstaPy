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

## Avto-to'lov (bank SMS orqali, YaTT kerak emas)

Bot telefonda (Termux) ishlagani uchun kartaga kelgan pulni bankning SMS'idan o'zi taniydi:

1. Mijoz kartaga to'lashni tanlasa, bot unga **o'ziga xos summa** beradi: `56 000` emas, `56 037` so'm.
2. Mijoz aynan shu summani o'tkazadi. Bankdan SMS keladi. HUMO (`13131`):
   `HUMOCARD *9640: popolnenie 56037.00 UZS; ...; Dostupno: ... UZS`
   Uzcard (`CARDINFO`):
   `Kirim: ISM, UZ,15.12.26 16:14,karta ***7253. Miqdor:56037.00 UZS. Qoldiq:... UZS`
3. Bot summani taniydi: buyurtma o'zi tasdiqlanadi, YuPay almazni yuboradi, mijozga xabar boradi.
   Hisob to'ldirishda ham xuddi shunday: o'tkazilgan summa to'liq balansga tushadi.

Xavfsizlik:
- faqat `SMS_SENDER` (`13131,CARDINFO`, vergul bilan bir nechta bo'ladi) dan kelgan va faqat sizning kartangizga **popolnenie / Kirim** SMS'lari o'qiladi; 3D kodlar va boshqa SMS'lar o'qilmaydi;
- har bir SMS bir marta, har bir to'lov bir marta hisoblanadi; bitta summa 24 soat ichida qayta berilmaydi;
- **qoldiq tekshiruvi**: oldingi `Dostupno` + summa = yangi `Dostupno` bo'lishi shart. Mos kelmasa (soxta SMS yoki bank SMS'i kelmay qolgan bo'lsa) sizga **✅ Pul keldi, tasdiqlash** tugmasi bilan xabar keladi;
- mijoz boshqa summa o'tkazsa yoki chek yuborsa, avvalgidek qo'lda tasdiqlaysiz.

Yoqish:
1. F-Droid'dan **Termux:API** ilovasini o'rnating. Termux'da: `pkg install -y termux-api jq`
2. Ubuntu ichidagi `.env` ga: `SMS_AUTO=1` (karta oxirgi 4 raqami `CARD_NUMBER` dan olinadi).
3. Endi botni Termux'da shu bitta buyruq bilan ishga tushiring (SMS o'quvchi + bot + tekshiruv):
   ```
   bash $PREFIX/var/lib/proot-distro/installed-rootfs/ubuntu/root/InstaPy/store_bot/termux_start.sh
   ```
   Birinchi marta Termux:API SMS ruxsatini so'raydi — **Ruxsat berish**.
4. Tekshiruvda `✅ Avto-to'lov: karta *9640 ...` chiqsa, tayyor.

SMS o'quvchi to'xtasa, bot 5 daqiqada sizga xabar beradi va cheklar avvalgidek qo'lda tasdiqlanadi.
Sinov: `venv/bin/python test_sms_pay.py` → `OK`.

## Telegram Stars (⭐ XTR)

Karta va balans bilan birga mijoz **Telegram Stars** bilan ham to'lay oladi. Karta, chek va
hosting kerak emas, bot odatdagidek polling'da ishlaydi.

1. Ubuntu ichidagi `.env` ga qo'shing: `STARS_RATE=150` (1 Star necha so'm turadi).
   Paket narxi = so'mdagi narx ÷ STARS_RATE, yuqoriga yaxlitlanadi. 0 yoki bo'sh — Stars o'chiq.
2. Botni qayta ishga tushiring. Mijoz ID'ni yuborgach "⭐ Stars bilan to'lash" tugmasi chiqadi.
3. Bitta paketga o'z narxi: `/setstars ID STARS` (`0` — yana avtomatik).

Xavfsizlik:
- har bir buyurtmaga alohida hisob-faktura;
- to'lovdan oldin (`pre_checkout_query`) va keyin (`successful_payment`) foydalanuvchi,
  summa va payload qayta tekshiriladi;
- `telegram_payment_charge_id` bazada UNIQUE, shuning uchun bitta to'lov ikki marta hisoblanmaydi;
- karta orqali to'langan buyurtmani Stars bilan qayta to'lab bo'lmaydi (va aksincha).

To'lovdan keyin buyurtma **paid** bo'ladi va YuPay'ga yuboriladi. **done** faqat YuPay
`delivered` deganda qo'yiladi. YuPay ulanmagan paket adminga qo'lda yuborish uchun keladi.

Admin:
- `/stars` — botning Stars balansi va oxirgi to'lovlar;
- "↩️ Stars'ni qaytarish" tugmasi (`refundStarPayment`) — faqat yetkazilmagan buyurtmaga;
- `/stats` — kunlik va oylik savdo, karta, balans va Stars bo'yicha.

Mijoz to'lovlar tarixini faqat do'kon ilovasida ko'radi (Balans bo'limi → "💳 To'lovlar tarixi"); botda alohida tugma yo'q.

Stars'ni pulga aylantirish (Fragment, TON) va uning shartlari: @BotFather → botingiz →
Balance. Kurs va kutish muddatini o'sha yerdan tekshiring.

Testlar: `venv/bin/python test_stars.py`

Baza har kuni `backups/` papkasiga nusxalanadi, oxirgi 14 kunlik nusxa saqlanadi
(`BACKUP_DIR`, `BACKUP_KEEP`).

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

## Promokod bilan sotiladigan o'yinlar (Standoff 2)

YuPay ba'zi o'yinlarni ID orqali emas, **promokod** bilan sotadi (Standoff 2 Gold).
Bunday paketda mijoz hech narsa kiritmaydi: to'lovdan keyin bot YuPay'dan kod sotib
oladi va YuPay «yetkazildi» deb javob berib, javobda kod bo'lgandagina uni mijozga
yuboradi. Kod «Buyurtmalarim» bo'limida va admin kartasida saqlanadi.

Qaysi brendlarning promokodlari import qilinishi `.env` da:

```
YUPAY_VOUCHERS=standoff          # vergul bilan bir nechta so'z; all = hammasi
```

Keyin `/yupay_import`. Tekshirish: `/yupay_find standoff`.

## YuPay'da yo'q o'yinlar (masalan Standoff 2)

`/addgame O'yin | Paket nomi | NARX` — qo'lda yetkaziladigan paket qo'shadi, masalan:

```
/addgame Standoff 2 | 100 Gold | 15000
/addgame Standoff 2 | 500 Gold | 65000
```

Mijoz o'yinni tanlaydi, Player ID kiritadi va to'laydi. Admin buyurtmani oladi,
goldni o'zi yetkazadi va **🎁 Yuborildi (qo'lda)** ni bosadi. Bunday paketlarga YuPay
tugmasi chiqmaydi. Rasm: `/rasm Standoff 2 | https://...png`. O'chirish: `/delpack ID`.

## Every game in the YuPay catalog

`/yupay_import [markup%]` adds every other game YuPay sells (PUBG Mobile, Mobile Legends,
Genshin, Roblox, ...) as packs with automatic prices: cost x `USD_RATE` x (1 + markup),
rounded up to 500 so'm. Run it again any time: new items are added, removed ones hidden,
your own prices kept. `/yupay_import 20 qayta` reprices every imported pack at 20 %.
The Mini App shows a game picker and asks for exactly the fields each game needs
(for example Mobile Legends: player ID and zone ID).

## CLICK (Telegram Payments)

1. @BotFather -> /mybots -> bot -> Payments -> CLICK. Avval TEST tokenni oling: tugma faqat adminga chiqadi, tovar yuborilmaydi va balansga yozilmaydi.
2. `.env` ga: `CLICK_PROVIDER_TOKEN=...` (maxfiy) va botni qayta ishga tushiring.
3. Pul qaytarish CLICK kabinetidan qilinadi (bot qaytara olmaydi).

Eslatma: Telegram raqamli tovarlarni faqat Stars bilan sotishga ruxsat beradi; CLICK yoqilsa bot cheklanishi mumkin.

## Mini App ichida to'lov (ID tekshirish, balans, karta, CLICK, chek)

Mini App botga `api.py` orqali ulanadi. Bot faqat telefonning o'zida (127.0.0.1:8765) tinglaydi,
`termux_start.sh` esa bepul Cloudflare tunnel ochib, manzilni `tunnel.url` ga yozadi.

Bir marta:  `pkg install -y cloudflared`  keyin `termux_start.sh` ni ishga tushiring va botga
/start yozing. Tunnel ishlamasa, do'kon eski usulda (chat orqali) ishlayveradi.
O'chirish: `.env` da `API_PORT=0`.
