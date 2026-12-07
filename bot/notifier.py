"""Telegram: надсилає повідомлення і читає команди лише з вашого чату."""
from __future__ import annotations

import logging

import requests

log = logging.getLogger("telegram")


class Notifier:
    def __init__(self, token: str = "", chat_id: str = "", prefix: str = ""):
        self.token, self.chat_id, self.prefix = token, str(chat_id), prefix
        self.offset = 0
        self.sent: list[str] = []   # для тестів і журналу

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def _url(self, method: str) -> str:
        return f"https://api.telegram.org/bot{self.token}/{method}"

    def send(self, text: str) -> None:
        text = self.prefix + text
        self.sent.append(text)
        log.info("MSG: %s", text.replace("\n", " | "))
        if not self.enabled:
            return
        for i in range(0, len(text), 4000):
            try:
                requests.post(self._url("sendMessage"), timeout=20, data={
                    "chat_id": self.chat_id, "text": text[i:i + 4000],
                    "disable_web_page_preview": "true"})
            except Exception as e:
                log.warning("Telegram send failed: %s", e)

    def send_file(self, path, caption: str = "") -> None:
        if not self.enabled:
            log.info("FILE: %s", path)
            return
        try:
            with open(path, "rb") as f:
                requests.post(self._url("sendDocument"), timeout=60,
                              data={"chat_id": self.chat_id, "caption": caption},
                              files={"document": f})
        except Exception as e:
            log.warning("Telegram file failed: %s", e)

    def poll(self, timeout: int = 25) -> list[str]:
        """Нові текстові повідомлення з вашого чату. Чужі чати ігноруються."""
        if not self.enabled:
            return []
        try:
            r = requests.get(self._url("getUpdates"), timeout=timeout + 10,
                             params={"offset": self.offset, "timeout": timeout})
            updates = r.json().get("result", [])
        except Exception as e:
            log.warning("Telegram poll failed: %s", e)
            return []
        out = []
        for u in updates:
            self.offset = u["update_id"] + 1
            msg = u.get("message") or {}
            if str(msg.get("chat", {}).get("id")) == self.chat_id and msg.get("text"):
                out.append(msg["text"].strip())
        return out
