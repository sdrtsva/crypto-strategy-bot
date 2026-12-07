"""Пам'ять бота: що вже куплено, ядро/супутник, нагадування тощо. Зберігається в data/state.json."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

DEFAULT_STATE = {
    "tranches_done": {},          # назва -> дата
    "reserve_done": {},
    "crypto_spent": 0.0,          # скільки USDC уже вкладено з crypto_budget
    "reserve_spent": 0.0,
    "dca": {"mode": "none", "weeks_left": 0, "next_date": None},
    "accel_streak_checked": None,
    "core_qty": {},               # монета -> кількість у ядрі (довідково)
    "sat_qty": {},                # монета -> кількість у супутнику (ніколи не продаємо)
    "topup_total": 0.0,
    "last_rebalance": None,       # "YYYY-MM"
    "last_summary": None,
    "last_daily": None,           # дата щоденних перевірок
    "last_digest": None,
    "buys_today": {"date": None, "usd": 0.0},
    "pump_alerted": {},
    "peak_value": 0.0,
    "drawdown_alerted": False,
    "reminders_sent": [],
    "news_seen": [],
    "requests": [],               # запити за правилом 72 годин
    "next_request_id": 1,
    "paused": False,
    "resting": {},                # ордери, що чекають на біржі
    "resting_checked": None,
}


class State:
    def __init__(self, data_dir: Path | str):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "state.json"
        self.trades_path = self.dir / "trades.csv"
        self.d = json.loads(json.dumps(DEFAULT_STATE))
        if self.path.exists():
            self.d.update(json.loads(self.path.read_text(encoding="utf-8")))

    def __getitem__(self, k):
        return self.d[k]

    def __setitem__(self, k, v):
        self.d[k] = v

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    TRADE_FIELDS = ["time", "mode", "side", "coin", "qty", "price", "usd", "fee", "fee_ccy", "reason"]

    def log_trade(self, row: dict) -> None:
        new = not self.trades_path.exists()
        with open(self.trades_path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=self.TRADE_FIELDS)
            if new:
                w.writeheader()
            w.writerow({k: row.get(k, "") for k in self.TRADE_FIELDS})
