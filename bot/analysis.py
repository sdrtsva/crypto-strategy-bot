"""Ринкова аналітика для ранкового звіту.

Основне джерело — короткий аналіз, який щоранку пише Claude (запланована задача в проєкті)
і кладе в гілку `analysis` цього репозиторію, файл latest.md. Перший рядок файлу:
<!-- generated: 2026-12-15T07:20:00Z -->

Якщо свіжого аналізу немає, бот складає простий автоматичний знімок ринку сам.
"""
from __future__ import annotations

import logging
import re
import subprocess
from datetime import datetime, timedelta, timezone

log = logging.getLogger("analysis")
MAX_AGE = timedelta(hours=30)


def claude_analysis(repo_dir, now: datetime | None = None) -> str | None:
    now = now or datetime.now(timezone.utc)
    try:
        subprocess.run(["git", "-C", str(repo_dir), "fetch", "-q", "origin", "analysis"],
                       check=True, timeout=60, capture_output=True)
        text = subprocess.run(["git", "-C", str(repo_dir), "show", "origin/analysis:latest.md"],
                              check=True, timeout=30, capture_output=True, text=True).stdout
    except Exception as e:
        log.info("аналізу Claude немає: %s", e)
        return None
    return parse_fresh(text, now)


def parse_fresh(text: str, now: datetime) -> str | None:
    m = re.search(r"generated:\s*([0-9T:\-]+Z?)", text)
    if not m:
        return None
    ts = datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    if now - ts > MAX_AGE:
        return None
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()
    return body[:2500] or None


def fear_greed() -> tuple[int, str] | None:
    import requests
    try:
        d = requests.get("https://api.alternative.me/fng/?limit=1", timeout=15).json()["data"][0]
        return int(d["value"]), d["value_classification"]
    except Exception:
        return None


FNG_UA = {"Extreme Fear": "сильний страх", "Fear": "страх", "Neutral": "нейтрально",
          "Greed": "жадібність", "Extreme Greed": "сильна жадібність"}


def auto_snapshot(engine) -> str:
    """Простий знімок без Claude: зміни цін і індекс страху/жадібності."""
    lines = ["(Сьогодні аналізу від Claude немає, тому коротко за цифрами.)"]
    for c in engine.coins:
        try:
            closes = engine.ex.daily_closes(c, 7)
            now_p = engine.prices[c]
            d1 = now_p / closes[-1] - 1
            d7 = now_p / closes[0] - 1
            lines.append(f"{c}: ${now_p:,.0f}".replace(",", " ") + f", за добу {d1:+.1%}, за тиждень {d7:+.1%}")
        except Exception:
            pass
    fg = fear_greed()
    if fg:
        lines.append(f"Індекс страху і жадібності: {fg[0]} ({FNG_UA.get(fg[1], fg[1])})")
    return "\n".join(lines)
