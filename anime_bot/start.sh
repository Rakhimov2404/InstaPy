#!/usr/bin/env bash
# (Re)start AniSensei in the background; uses the store bot's Python venv.
# No tmux: the store bot's tmux server is already running and refuses a second client.
cd "$(dirname "$0")"
PY=../store_bot/venv/bin/python
pkill -f 'anime_bot/bot[.]py' 2>/dev/null
sleep 1
touch bot.log
nohup setsid "$PY" "$(pwd)/bot.py" >> bot.log 2>&1 < /dev/null &
sleep 8
if pgrep -f 'anime_bot/bot[.]py' >/dev/null; then echo "✅ AniSensei ishlayapti"
else echo "❌ Ishga tushmadi:"; tail -15 bot.log; fi
