#!/data/data/com.termux/files/usr/bin/bash
# Runs in TERMUX (not inside Ubuntu): copies the bank's SMS into sms.json next to this
# script every few seconds, so the bot (inside Ubuntu) can confirm card payments itself.
# Only SMS from SMS_SENDER (default 13131, HUMO) are copied; nothing else leaves the phone's
# SMS app, and the file stays on the phone.
# Needs: the Termux:API app (F-Droid, with the SMS permission) and  pkg install termux-api jq
# Started by termux_start.sh.

DIR="$(cd "$(dirname "$0")" && pwd)"
SENDER="${SMS_SENDER:-13131}"
OUT="$DIR/sms.json"

termux-wake-lock 2>/dev/null   # keep running while the screen is off
while true; do
  if termux-sms-list -n -t inbox -l 50 2>/dev/null \
      | jq -c --arg s "$SENDER" '[.[] | select(.number == $s)]' > "$OUT.tmp" 2>/dev/null \
      && [ -s "$OUT.tmp" ]; then
    mv -f "$OUT.tmp" "$OUT"
  else
    echo "$(date '+%F %T') termux-sms-list failed (Termux:API app installed? SMS permission?)"
  fi
  sleep "${SMS_FEED_SECONDS:-8}"
done
