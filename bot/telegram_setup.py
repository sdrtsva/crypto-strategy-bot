"""Одноразове підключення Telegram: чекає на ваше повідомлення боту і записує chat id у .env.

Запуск: python -m bot.telegram_setup
"""
from __future__ import annotations

import re
import sys
import time

import requests

from .config import ROOT


def read_token() -> str:
    m = re.search(r"(?m)^TELEGRAM_TOKEN=(.*)$", (ROOT / ".env").read_text(encoding="utf-8"))
    return m.group(1).strip().strip('"').strip("'") if m else ""


def main() -> None:
    token = read_token()
    if not token:
        print("Чекаю, поки ви впишете TELEGRAM_TOKEN у .env і збережете файл (до 15 хвилин)...")
        until = time.time() + 900
        while not token and time.time() < until:
            time.sleep(5)
            token = read_token()
    if not token:
        sys.exit("У файлі .env немає TELEGRAM_TOKEN")
    base = f"https://api.telegram.org/bot{token}"
    me = requests.get(f"{base}/getMe", timeout=20).json()
    if not me.get("ok"):
        sys.exit("Telegram не прийняв токен. Перевірте TELEGRAM_TOKEN у .env")
    print(f"Напишіть боту @{me['result']['username']} команду /start (чекаю 15 хвилин)...")
    deadline = time.time() + 900
    offset = 0
    while time.time() < deadline:
        upd = requests.get(f"{base}/getUpdates", params={"timeout": 25, "offset": offset}, timeout=40).json()
        for u in upd.get("result", []):
            offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if msg.get("text", "").startswith("/start") and msg.get("chat", {}).get("type") == "private":
                chat_id = str(msg["chat"]["id"])
                env = ROOT / ".env"
                text = env.read_text(encoding="utf-8")
                text = re.sub(r"(?m)^TELEGRAM_CHAT_ID=.*$", f"TELEGRAM_CHAT_ID={chat_id}", text)
                env.write_text(text, encoding="utf-8")
                requests.post(f"{base}/sendMessage", timeout=20, data={
                    "chat_id": chat_id, "text": "✅ Telegram підключено. Бот писатиме сюди."})
                # підтверджуємо отримані оновлення, щоб бот не обробив /start ще раз
                requests.get(f"{base}/getUpdates", params={"offset": offset, "timeout": 0}, timeout=20)
                print(f"Готово: chat id {chat_id} записано в .env")
                return
    sys.exit("Не дочекався повідомлення /start. Запустіть ще раз.")


if __name__ == "__main__":
    main()
