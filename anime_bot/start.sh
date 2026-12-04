#!/usr/bin/env bash
# (Re)start AniSensei on its own, separately from the Tez Donat store bot.
# Run inside Ubuntu:  proot-distro login --no-kill-on-exit ubuntu -- bash -lc 'cd ~/InstaPy/anime_bot && git pull -q; bash start.sh'
# Has its own Python venv, so updating or restarting the store does not touch it.
# No tmux: the store bot's tmux server is already running and refuses a second client.
cd "$(dirname "$0")"

if [ ! -x venv/bin/python ]; then
  echo "AniSensei uchun Python muhiti o'rnatilmoqda (bir marta, 1-2 daqiqa)..."
  python3 -m venv venv && venv/bin/pip install -q -r requirements.txt || {
    echo "❌ O'rnatib bo'lmadi. Ubuntu ichida:  apt install -y python3-venv"; rm -rf venv; exit 1; }
fi

# The website publisher used to read the store's .env; keep its own copy instead.
if [ -f ../store_bot/.env ] && [ -f .env ]; then
  for k in GITHUB_TOKEN GITHUB_REPO GITHUB_BRANCH; do
    grep -q "^$k=" .env || grep "^$k=" ../store_bot/.env >> .env
  done
fi

pkill -f 'anime_bot/bot[.]py' 2>/dev/null
sleep 1
touch bot.log
nohup setsid venv/bin/python "$(pwd)/bot.py" >> bot.log 2>&1 < /dev/null &
sleep 8
if pgrep -f 'anime_bot/bot[.]py' >/dev/null; then echo "✅ AniSensei ishlayapti"
else echo "❌ Ishga tushmadi:"; tail -15 bot.log; fi
