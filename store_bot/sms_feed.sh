#!/data/data/com.termux/files/usr/bin/bash
# Runs in TERMUX (not inside Ubuntu): copies the bank's SMS into sms.json next to this
# script every few seconds, so the bot (inside Ubuntu) can confirm card payments itself.
# Only SMS from SMS_SENDER (comma-separated, default 13131 = HUMO, CARDINFO = Uzcard) are copied;
# the file stays on the phone.
#
# Two sources, the first that works:
#  1. termux-sms-list (Termux:API app, same source as Termux: F-Droid or GitHub);
#  2. a text file another app writes, one SMS per line "SENDER|TEXT" — e.g. MacroDroid
#     (Play Market) "SMS received" -> "Write to file" Download/tezdonat_sms.txt, append.
#     Needed when Termux comes from Play Market, which has no Termux:API.
# Started by termux_start.sh.

DIR="$(cd "$(dirname "$0")" && pwd)"
SENDER="${SMS_SENDER:-13131,CARDINFO}"
OUT="$DIR/sms.json"
TXT="${SMS_TEXT_FILE:-}"

termux-wake-lock 2>/dev/null   # keep running while the screen is off
while true; do
  ok=""
  if command -v termux-sms-list >/dev/null && timeout 15 termux-sms-list -n -t inbox -l 50 2>/dev/null \
      | jq -c --arg s "$SENDER" '($s | ascii_downcase | split(",")) as $ok | [.[] | select(.number | ascii_downcase | IN($ok[]))]' > "$OUT.tmp" 2>/dev/null \
      && [ -s "$OUT.tmp" ] && [ "$(cat "$OUT.tmp")" != "[]" ]; then
    ok=1
  else
    # the app may name it tezdonat_sms, tezdonat_sms.txt or tezdonat_sms.txt.txt
    [ -n "${SMS_TEXT_FILE:-}" ] || TXT="$(ls -t /sdcard/Download/tezdonat_sms* /sdcard/Download/*/tezdonat_sms* 2>/dev/null | head -1)"
  fi
  if [ -z "$ok" ] && [ -n "$TXT" ] && [ -r "$TXT" ]; then
    # line number keeps the order; the bot only needs number + body
    # a new SMS also starts wherever "SENDER|" appears, in case no newline was written
    tail -c 20000 "$TXT" | tr -d '\r' | jq -R -s -c --arg s "$SENDER" '
      ($s | ascii_downcase | split(",")) as $ok
      | gsub("(?<n>" + ($s | split(",") | join("|")) + ")\\s*\\|"; "\n" + .n + "|") | split("\n") | to_entries
      | map(select(.value | contains("|")))
      | map({_id: .key, number: (.value | split("|")[0] | gsub("^\\s+|\\s+$"; "")),
             body: (.value | split("|")[1:] | join("|")), received: ""})
      | map(select(.number | ascii_downcase | IN($ok[])))' > "$OUT.tmp" 2>/dev/null && ok=1
  fi
  if [ -n "$ok" ] && [ -s "$OUT.tmp" ]; then
    mv -f "$OUT.tmp" "$OUT"
  else
    echo "$(date '+%F %T') SMS o'qilmadi: Termux:API yo'q va $TXT topilmadi"
  fi
  sleep "${SMS_FEED_SECONDS:-8}"
done
