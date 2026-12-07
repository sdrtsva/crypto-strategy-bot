#!/bin/bash
# Перезапуск бота (після зміни .env або оновлення коду)
launchctl kickstart -k "gui/$(id -u)/ua.cryptostrategy.bot" && echo "Перезапущено"
