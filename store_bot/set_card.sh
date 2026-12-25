#!/usr/bin/env bash
# Change the card customers pay to. Run inside store_bot:  bash set_card.sh
cd "$(dirname "$0")" || exit 1
[ -f .env ] || { echo "❌ .env topilmadi"; exit 1; }
read -r -p "Karta raqami (16 ta raqam): " num
num=$(printf '%s' "$num" | tr -cd '0-9')
[ ${#num} -eq 16 ] || { echo "❌ 16 ta raqam bo'lishi kerak. Hech narsa o'zgarmadi."; exit 1; }
read -r -p "Bank nomi (masalan: HUMO, Hamkorbank): " bank
read -r -p "Karta egasi (o'zgarmasa Enter): " owner
set_env() {  # replace the line, or add it
  grep -v "^$1=" .env > .env.tmp
  printf '%s=%s\n' "$1" "$2" >> .env.tmp
  cat .env.tmp > .env && rm -f .env.tmp
}
cp .env .env.bak
[ -z "$(tail -c1 .env)" ] || echo >> .env
set_env CARD_NUMBER "$(printf '%s' "$num" | sed 's/.\{4\}/& /g; s/ $//')"
[ -n "$bank" ] && set_env CARD_BANK "$bank"
[ -n "$owner" ] && set_env CARD_OWNER "$owner"
set_env SMS_CARD_LAST4 "${num: -4}"
echo "✅ Karta o'zgardi: *${num: -4}. Endi botni qayta ishga tushiring."
