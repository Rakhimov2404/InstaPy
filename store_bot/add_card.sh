#!/usr/bin/env bash
# Add a second card customers can pay to (the first one stays). Run:  bash add_card.sh
cd "$(dirname "$0")" || exit 1
[ -f .env ] || { echo "❌ .env topilmadi"; exit 1; }
read -r -p "Ikkinchi karta raqami (16 ta raqam): " num
num=$(printf '%s' "$num" | tr -cd '0-9')
[ ${#num} -eq 16 ] || { echo "❌ 16 ta raqam bo'lishi kerak. Hech narsa o'zgarmadi."; exit 1; }
read -r -p "Bank nomi (masalan: HUMO, Hamkorbank): " bank
read -r -p "Karta egasi (birinchi karta egasi bo'lsa, Enter): " owner
set_env() {  # replace the line, or add it
  grep -v "^$1=" .env > .env.tmp
  printf '%s=%s\n' "$1" "$2" >> .env.tmp
  cat .env.tmp > .env && rm -f .env.tmp
}
cp .env .env.bak
[ -z "$(tail -c1 .env)" ] || echo >> .env
set_env CARD2_NUMBER "$(printf '%s' "$num" | sed 's/.\{4\}/& /g; s/ $//')"
set_env CARD2_BANK "$bank"
set_env CARD2_OWNER "$owner"
echo "✅ Ikkinchi karta qo'shildi: *${num: -4}. Endi botni qayta ishga tushiring."
