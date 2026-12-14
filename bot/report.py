"""Ранковий звіт: ринок, що зробив бот, наступні рівні, порівняння стратегій. Плюс тижневий підсумок."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta

from . import analysis
from .engine import usd


def trades_since(state, since: datetime) -> list[dict]:
    if not state.trades_path.exists():
        return []
    out = []
    with open(state.trades_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                if datetime.fromisoformat(r["time"]) > since:
                    out.append(r)
            except Exception:
                pass
    return out


def next_levels(engine) -> list[str]:
    btc = engine.prices.get("BTC", 0)
    out = []
    for group, done in ((engine.cfg["tranches"], engine.st["tranches_done"]),
                        (engine.cfg["reserve_tranches"], engine.st["reserve_done"])):
        for t in group:
            lvl = t.get("btc_at_or_below")
            if t["name"] in done or not lvl:
                continue
            on_exchange = engine.resting and f"{'t' if group is engine.cfg['tranches'] else 'r'}:{t['name']}" \
                in engine.st["resting"]
            mark = " (ордер уже стоїть на біржі)" if on_exchange else ""
            out.append(f"• {t['name']}: BTC ≤ {usd(lvl)}, треба впасти ще на {1 - lvl / btc:.0%}{mark}")
    return out


def work_section(engine, since: datetime) -> str:
    rows = trades_since(engine.st, since)
    lines = ["🤖 Що зробив бот"]
    if rows:
        for r in rows:
            side = "купив" if r["side"] == "buy" else "продав"
            lines.append(f"• {side} {float(r['qty']):.6f} {r['coin']} на {usd(float(r['usd']))} ({r['reason']})")
    else:
        lines.append("• Покупок не було: ціна між рівнями, бот чекає. Це нормально.")
    lines.append(engine.status_text())
    lv = next_levels(engine)
    if lv:
        lines.append("Наступні рівні:")
        lines += lv
    d = engine.st["dca"]
    if d["mode"] in ("fallback", "accelerated"):
        lines.append(f"Щотижневі покупки: ще {d['weeks_left']} тижнів, наступна {d['next_date']}")
    elif not engine.accumulation_complete():
        lines.append(f"Якщо дна не буде, щотижневі покупки почнуться {engine.cfg['fallback_dca']['start']}")
    return "\n".join(lines)


def morning(engine, compare, repo_dir, since: datetime) -> str:
    market = analysis.claude_analysis(repo_dir) or analysis.auto_snapshot(engine)
    parts = ["☀️ Ранковий звіт", "📊 Ринок\n" + market, work_section(engine, since)]
    if compare:
        parts.append("🧪 " + compare.table())
    return "\n\n".join(parts)


def week_summary(engine, now: datetime) -> str:
    since = now - timedelta(days=7)
    rows = trades_since(engine.st, since)
    return "\n".join([f"Операції за 7 днів: {len(rows)}", work_section(engine, since)])
