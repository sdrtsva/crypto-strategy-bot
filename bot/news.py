"""Новини: RSS-стрічки, фільтр за ключовими словами, термінові сповіщення і щоденний дайджест."""
from __future__ import annotations

import logging
import re

log = logging.getLogger("news")


def fetch_items(feeds: list[str]) -> list[dict]:
    import feedparser
    import requests
    items = []
    for url in feeds:
        try:
            r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0 (rss reader)"})
            parsed = feedparser.parse(r.content)
            for e in parsed.entries[:40]:
                items.append({"id": e.get("id") or e.get("link"), "title": e.get("title", ""),
                              "link": e.get("link", ""), "summary": e.get("summary", "")[:400]})
        except Exception as e:
            log.warning("feed %s failed: %s", url, e)
    return items


def classify(items: list[dict], keywords: list[str], urgent: list[str]) -> tuple[list, list]:
    """Повертає (термінові, релевантні). Пошук за словами без урахування регістру."""
    kw = re.compile(r"\b(" + "|".join(re.escape(k) for k in keywords) + r")\b", re.I) if keywords else None
    urg = [re.compile(p, re.I) for p in urgent]
    hot, rel = [], []
    for it in items:
        text = f"{it['title']} {it['summary']}"
        if any(p.search(text) for p in urg):
            hot.append(it)
        elif kw and kw.search(it["title"]):
            rel.append(it)
    return hot, rel


class NewsWatcher:
    def __init__(self, cfg: dict, state, notifier, fetch=fetch_items):
        self.cfg, self.state, self.n, self.fetch = cfg, state, notifier, fetch

    def _new(self, items):
        seen = set(self.state["news_seen"])
        fresh = [i for i in items if i["id"] and i["id"] not in seen]
        return fresh

    def _remember(self, items):
        seen = self.state["news_seen"] + [i["id"] for i in items]
        self.state["news_seen"] = seen[-1000:]

    def check_urgent(self) -> None:
        if not self.cfg.get("enabled"):
            return
        items = self._new(self.fetch(self.cfg["feeds"]))
        hot, _ = classify(items, self.cfg["keywords"], self.cfg.get("urgent", []))
        for it in hot:
            self.n.send(f"⚠️ Важлива новина: {it['title']}\n{it['link']}\n"
                        "Це лише інформація. Бот нічого не продає через новини.")
        self._remember(hot)

    def digest(self) -> None:
        if not self.cfg.get("enabled"):
            return
        items = self._new(self.fetch(self.cfg["feeds"]))
        hot, rel = classify(items, self.cfg["keywords"], self.cfg.get("urgent", []))
        pick = (hot + rel)[: self.cfg.get("max_items", 6)]
        self._remember(items)
        if not pick:
            return
        lines = ["📰 Новини за добу (англійською, коротко):"]
        lines += [f"• {i['title']}\n  {i['link']}" for i in pick]
        self.n.send("\n".join(lines))
