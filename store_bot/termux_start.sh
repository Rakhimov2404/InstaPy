#!/data/data/com.termux/files/usr/bin/bash
# One command in TERMUX: start the SMS feed (automatic card payments), then update and
# restart the bot inside Ubuntu with the usual health check.
#
#   bash "$(find $PREFIX/var/lib/proot-distro -name termux_start.sh -path "*store_bot*" | head -1)"
# (the Ubuntu folder is .../proot-distro/containers/ubuntu/rootfs on newer proot-distro,
#  .../installed-rootfs/ubuntu on older ones)

DIR="$(cd "$(dirname "$0")" && pwd)"

if ! command -v jq >/dev/null; then
  echo "Avval o'rnating:  pkg install -y jq"
  exit 1
fi
# Play Market Termux has no Termux:API: SMS then come from a file MacroDroid writes
# in Download/, which Termux reads after  termux-setup-storage  (once).
[ -r /sdcard/Download ] || echo "ℹ️ Fayldan o'qish uchun bir marta:  termux-setup-storage"

pkill -f 'sms_feed[.]sh' 2>/dev/null
nohup bash "$DIR/sms_feed.sh" >> "$DIR/sms_feed.log" 2>&1 &
sleep 3
if [ -s "$DIR/sms.json" ]; then
  echo "✅ SMS o'qilyapti"
else
  echo "⏳ Bank SMS hali yo'q. Bank'dan (13131 yoki CARDINFO) birinchi SMS kelgach avto-to'lov ishlaydi."
  echo "   (MacroDroid SMS'ni Download/tezdonat/tezdonat_sms.txt ga yozishi kerak)"
  tail -1 "$DIR/sms_feed.log" 2>/dev/null
fi

proot-distro login --no-kill-on-exit ubuntu -- bash -lc 'cd ~/InstaPy/store_bot && git pull -q; bash restart.sh'
