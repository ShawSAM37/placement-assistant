#!/data/data/com.termux/files/usr/bin/bash
# Keeps the placement bot running in Termux: restarts it 15 s after any exit or crash.
export TZ=Asia/Kolkata PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
cd "$HOME/placement-assistant"
termux-wake-lock 2>/dev/null || true
while true; do
  python -m pa run >> data/bot.log 2>&1
  echo "$(date) bot exited with code $?, restarting in 15s" >> data/bot.log
  sleep 15
done
