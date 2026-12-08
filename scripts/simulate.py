"""Прогін бота «в прискореному часі» на вигаданих цінах: перевірка календарних правил.

Запуск: python scripts/simulate.py  -> друкує журнал подій.
Нічого не надсилає і не торгує: віртуальна біржа + підставні ціни.
"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.fakes import make  # noqa: E402

TZ = ZoneInfo("Europe/Warsaw")


def run(name, price_fn, start, days, closes_fn=None):
    print(f"\n===== Сценарій: {name} =====")
    with tempfile.TemporaryDirectory() as tmp:
        cfg, client, ex, st, n, e = make(Path(tmp))
        seen = 0
        for d in range(days):
            day = start + timedelta(days=d)
            client.p.update(price_fn(d))
            if closes_fn:
                client.closes.update(closes_fn(d))
            for hour in (10, 16):
                e.tick(day.replace(hour=hour))
            for m in n.sent[seen:]:
                first = m.splitlines()[0]
                print(f"{day:%Y-%m-%d}  {first}")
            seen = len(n.sent)
        bal = ex.balances()
        print(f"Підсумок: витрачено на транші ${st['crypto_spent']:.0f} з $3740, "
              f"резерв використано ${st['reserve_spent']:.0f}, USDC лишилось ${bal['USDC']:.0f}, "
              f"режим докупівлі: {st['dca']['mode']}, ребаланси: {st['last_rebalance']}")
        return st, ex, n


base = {"BTC": 48000.0, "ETH": 1500.0, "SOL": 90.0, "BNB": 500.0}
start = datetime(2026, 12, 8, tzinfo=TZ)

# 1. Дна немає: ціна стоїть. Очікування: транш 1 одразу, 15.01 старт 12 щотижневих покупок,
#    завершення на початку квітня, перший ребаланс 1 травня.
run("ціна стоїть на місці", lambda d: base, start, 180)

# 2. Падіння до $40k у січні, далі відскок. Очікування: транш 2 при 42k, решта через щотижневі.
def dip(d):
    btc = 48000 - 8000 * min(d, 40) / 40 if d < 60 else 40000 + 150 * (d - 60)
    k = btc / 48000
    return {"BTC": btc, "ETH": 1500 * k, "SOL": 90 * k, "BNB": 500 * k}
run("падіння до $40k і відскок", dip, start, 200)

# 3. Обвал до $24k за тиждень. Очікування: усі транші і резерв, без запасного графіка.
def crash(d):
    btc = max(24000, 48000 - 4000 * d)
    k = btc / 48000
    return {"BTC": btc, "ETH": 1500 * k, "SOL": 90 * k, "BNB": 500 * k}
run("обвал до $24k", crash, start, 40)

# 4. Ріст: BTC вище $55k 3 дні поспіль. Очікування: прискорювач, залишок за 6 тижнів.
def rally(d):
    btc = min(60000, 48000 + 400 * d)
    return {**base, "BTC": btc}
run("ріст вище $55k", rally, start, 70,
    closes_fn=lambda d: {"BTC": [min(60000, 48000 + 400 * x) for x in range(max(0, d - 3), d)] or [48000]})

# 5. Памп SOL після затишшя після завершення закупівлі. Очікування: сповіщення, а 1-го числа — ребаланс ядра.
def sol_pump(d):
    p = dict(crash(d)) if d < 10 else {"BTC": 30000.0, "ETH": 900.0, "SOL": 55.0, "BNB": 300.0}
    if d >= 50:
        p["SOL"] = 55.0 * (1 + 0.12 * min(d - 49, 10))
    return p
def sol_closes(d):
    hist = [55.0 + (i % 3) * 0.5 for i in range(30)]
    if d >= 50:
        hist += [55.0 * (1 + 0.12 * min(x, 10)) for x in range(1, min(d - 49, 10) + 1)]
    return {"SOL": hist}
run("памп SOL після затишшя + ребаланс", sol_pump, start, 95, closes_fn=sol_closes)
