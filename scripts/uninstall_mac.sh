#!/bin/bash
# Зупинити і прибрати автозапуск (файли бота і data/ лишаються)
LABEL="ua.cryptostrategy.bot"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "Автозапуск прибрано"
