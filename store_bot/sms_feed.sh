#!/data/data/com.termux/files/usr/bin/bash
# Runs in TERMUX (not inside Ubuntu): copies the bank's SMS into sms.json next to this
# script every few seconds, so the bot (inside Ubuntu) can confirm card payments itself.
# Only SMS from SMS_SENDER (default 13131, HUMO) are copied; the file stays on the phone.
#
# Two sources, the first that works:
#  1. termux-sms-list (Termux:API app, same source as Termux: F-Droid or GitHub);
#  2. a text file another app writes, one SMS per line "SENDER|TEXT" — e.g. MacroDroid
#     (Play Market) "SMS received" -> "Write to file" Download/tezdonat_sms.txt, append.
#     Needed when Termux comes from Play Market, which has no Termux:API.
# Started by termux_start.sh.

DIR="$(cd "$(dirname "$0")" && pwd)"
SENDER="${SMS_SENDER:-13131}"
OUT="$DIR/sms.json"
TXT="${SMS_TEXT_FILE:-/sdcard/Download/tezdonat_sms.txt}"

termux-wake-lock 2>/dev/null   # keep running while the screen is off
while true; do
  ok=""
  if command -v termux-sms-list >/dev/null && timeout 15 termux-sms-list -n -t inbox -l 50 2>/dev/null \
      | jq -c --arg s "$SENDER" '[.[] | select(.number == $s)]' > "$OUT.tmp" 2>/dev/null \
      && [ -s "$OUT.tmp" ] && [ "$(cat "$OUT.tmp")" != "[]" ]; then
    ok=1
  elif [ -r "$TXT" ]; then
    # line number keeps the order; the bot only needs number + body
    tail -n 50 "$TXT" | tr -d '\r' | jq -R -s -c --arg s "$SENDER" '
      split("\n") | to_entries
      | map(select(.value | contains("|")))
      | map({_id: .key, number: (.value | split("|")[0] | gsub("^\\s+|\\s+$"; "")),
             body: (.value | split("|")[1:] | join("|")), received: ""})
      | map(select(.number == $s))' > "$OUT.tmp" 2>/dev/null && ok=1
  fi
  if [ -n "$ok" ] && [ -s "$OUT.tmp" ]; then
    mv -f "$OUT.tmp" "$OUT"
  else
    echo "$(date '+%F %T') SMS o'qilmadi: Termux:API yo'q va $TXT topilmadi"
  fi
  sleep "${SMS_FEED_SECONDS:-8}"
done
