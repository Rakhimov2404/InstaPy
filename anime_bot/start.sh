#!/usr/bin/env bash
# (Re)start AniSensei in tmux session "anime"; uses the store bot's Python venv.
cd "$(dirname "$0")"
PY=../store_bot/venv/bin/python
pkill -f 'anime_bot/bot[.]py' 2>/dev/null; tmux kill-session -t anime 2>/dev/null
sleep 1
tmux new -d -s anime "cd $(pwd) && $PY $(pwd)/bot.py 2>&1 | tee -a bot.log"
sleep 8
pgrep -f 'anime_bot/bot[.]py' >/dev/null && echo "✅ AniSensei ishlayapti" || { echo "❌ Ishga tushmadi:"; tail -15 bot.log; }
