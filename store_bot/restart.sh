#!/usr/bin/env bash
# Restart the bot in tmux and run the health check.
# Run inside Ubuntu:  proot-distro login --no-kill-on-exit ubuntu -- bash -lc 'cd ~/InstaPy/store_bot && git pull -q; bash restart.sh'
# (A script, so "pkill -f" can't match the command that started it.)
cd "$(dirname "$0")"
pkill -f 'store_bot/bot[.]py|venv/bin/python bot[.]py' 2>/dev/null
sleep 2
rm -rf /tmp/tmux-*
tmux new -d -s almaz 'venv/bin/python bot.py 2>&1 | tee -a bot.log'
echo "Bot ishga tushirilmoqda..."
sleep 12
if pgrep -f 'python bot[.]py' >/dev/null; then echo "✅ Bot ishlayapti"; else echo "❌ Bot ishga tushmadi:"; tail -20 bot.log; fi
echo
echo "===== TEKSHIRUV ====="
venv/bin/python check.py
# AniSensei is separate now: it starts with ../anime_bot/start.sh, not with the store.
