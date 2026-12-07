#!/bin/bash
# Встановлення бота на Mac: Python-середовище + автозапуск при вході + без сну.
# Запуск із папки бота: bash scripts/install_mac.sh
set -euo pipefail
BOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LABEL="ua.cryptostrategy.bot"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
cd "$BOT_DIR"

# 1) uv — менеджер Python (ставить потрібну версію Python сам, без адмін-прав)
if ! command -v uv >/dev/null 2>&1 && [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"

# 2) середовище і бібліотеки
"$UV" venv --python 3.12 .venv
"$UV" pip install --python .venv/bin/python -r requirements.txt

# 3) файл із секретами (лише на цьому комп'ютері, у GitHub не потрапляє)
mkdir -p data
if [ ! -f .env ]; then cp .env.example .env; fi
chmod 600 .env

# 4) автозапуск: launchd стартує бота при вході і перезапускає, якщо він впаде.
#    caffeinate не дає Mac засинати, поки бот працює (кришку не закривати!)
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/caffeinate</string><string>-i</string><string>-m</string><string>-s</string>
    <string>$BOT_DIR/.venv/bin/python</string><string>-m</string><string>bot.main</string>
  </array>
  <key>WorkingDirectory</key><string>$BOT_DIR</string>
  <key>EnvironmentVariables</key><dict>
    <key>BOT_LOG_FILE</key><string>$BOT_DIR/data/bot.log</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>60</integer>
  <key>StandardErrorPath</key><string>$BOT_DIR/data/launchd.err</string>
</dict></plist>
PL

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "Бот встановлено і запущено. Журнал: $BOT_DIR/data/bot.log"
