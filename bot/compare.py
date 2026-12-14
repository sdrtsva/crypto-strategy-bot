"""Кілька віртуальних стратегій паралельно, на тих самих справжніх цінах.

Кожна стратегія — окремий тестовий портфель на $4400 зі своїми правилами.
Вони нічого не надсилають у Telegram, лише потрапляють у ранковий звіт.
"""
from __future__ import annotations

import copy
import logging
import time

from .config import validate
from .engine import Engine, usd
from .exchange import PaperExchange
from .notifier import Notifier
from .state import State

log = logging.getLogger("compare")


class SilentNotifier(Notifier):
    def send(self, text: str) -> None:
        self.sent.append(text)
        del self.sent[:-50]

    def send_file(self, path, caption: str = "") -> None:
        pass


class CachedClient:
    """Одна копія цін на всіх: щоб не смикати біржу вчетверо частіше."""

    def __init__(self, client, ttl: float = 60):
        self.c, self.ttl, self.cache = client, ttl, {}

    def _get(self, key, ttl, fn):
        hit = self.cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        val = fn()
        self.cache[key] = (time.time(), val)
        return val

    def fetch_ticker(self, sym):
        return self._get(("t", sym), self.ttl, lambda: self.c.fetch_ticker(sym))

    def fetch_ohlcv(self, sym, tf, limit=None):
        return self._get(("o", sym, tf, limit), 3600, lambda: self.c.fetch_ohlcv(sym, tf, limit=limit))


def variants(base: dict, start_date: str) -> list[tuple[str, str, dict]]:
    """(ключ, назва, конфіг) для кожної стратегії."""
    out = []
    a = copy.deepcopy(base)
    out.append(("plan", "Наш план (транші за рівнями)", a))

    b = copy.deepcopy(base)
    b["tranches"] = [{"name": "Щотижня", "btc_at_or_below": 0, "amount": base["crypto_budget"]}]
    b["resting_orders"] = False
    b["fallback_dca"] = {"start": start_date, "weeks": 16}
    b["accelerator"] = {**base["accelerator"], "btc_close_above": 10 ** 9}
    out.append(("weekly", "Рівно щотижня 16 тижнів", b))

    c = copy.deepcopy(base)
    c["tranches"] = [{"name": "Усе одразу", "btc_at_or_below": None, "amount": base["crypto_budget"]}]
    c["max_buy_per_day"] = base["crypto_budget"] + base["reserve_budget"]
    out.append(("lump", "Усе одразу", c))

    d = copy.deepcopy(base)
    d["targets"] = {"BTC": 1.0}
    d["bands"] = {"BTC": [0.0, 1.0]}
    d["pump_alert"] = {**base["pump_alert"], "coins": ["BTC"]}
    out.append(("btc", "Наш план, але лише BTC", d))

    for _, _, cfg in out:
        cfg["news"] = {**cfg.get("news", {}), "enabled": False}
        cfg["reminders"] = []
        validate(cfg)
    return out


BASE = {"BTC": 0.55, "ETH": 0.20, "SOL": 0.15, "BNB": 0.10}


class SignalPortfolio:
    """Стратегія з дослідження: щопонеділка рахує цільові частки за сигналами і перебалансовує.

    kind = "trend": монета тримається, поки ціна вище середньої за 140 днів, інакше її частка в USDC.
    kind = "mom":   2 монети з найбільшим ростом за 30 днів (ріст > 0 і ціна вище MA140), порівну.
    kind = "mix":   50% «купив і тримай» (55/20/15/10) + 50% "mom".
    Весь капітал ($4400) у грі, окремого резерву немає.
    """

    MA, LOOKBACK, TOP = 140, 30, 2

    def __init__(self, kind, ex, state):
        self.kind, self.ex, self.st = kind, ex, state
        self.coins = list(BASE)
        self.prices: dict[str, float] = {}

    def total_value(self):
        b = self.ex.balances()
        return b.get("USDC", 0.0) + sum(b.get(c, 0.0) * self.prices.get(c, 0.0) for c in self.coins)

    def crypto_share(self):
        v = self.total_value()
        b = self.ex.balances()
        return sum(b.get(c, 0.0) * self.prices.get(c, 0.0) for c in self.coins) / v if v else 0.0

    def targets(self) -> dict[str, float]:
        closes = {c: self.ex.daily_closes(c, self.MA) for c in self.coins}
        above = {c: len(x) >= self.MA and self.prices[c] > sum(x) / len(x) for c, x in closes.items()}
        if self.kind == "trend":
            return {c: (BASE[c] if above[c] else 0.0) for c in self.coins}
        mom = {c: self.prices[c] / x[-self.LOOKBACK] - 1 for c, x in closes.items() if len(x) >= self.LOOKBACK}
        pick = [c for c in sorted(mom, key=mom.get, reverse=True) if mom[c] > 0 and above[c]][: self.TOP]
        rot = {c: (1 / self.TOP if c in pick else 0.0) for c in self.coins}
        if self.kind == "mom":
            return rot
        return {c: 0.5 * BASE[c] + 0.5 * rot[c] for c in self.coins}

    def tick(self, now):
        self.prices = self.ex.prices(self.coins)
        week = now.strftime("%G-W%V")
        if self.st.d.get("last_week") == week or (now.weekday() != 0 and self.st.d.get("last_week")):
            return  # перебалансування лише щопонеділка (і одразу на старті)
        w = self.targets()
        total = self.total_value()
        bal = self.ex.balances()
        diffs = {c: total * w[c] - bal.get(c, 0.0) * self.prices[c] for c in self.coins}
        for c, d in diffs.items():
            if d < -10:
                self.ex.sell(c, -d / self.prices[c])
        for c, d in diffs.items():
            if d > 10:
                self.ex.buy(c, min(d, self.ex.wallet.get("USDC", 0.0)))
        self.st.d["last_week"] = week
        self.st.d["weights"] = {c: round(x, 3) for c, x in w.items()}
        self.st.save()


class Comparison:
    def __init__(self, base_cfg: dict, client, data_dir, start_usdc: float, today: str):
        import json
        self.items = []
        data_dir.mkdir(parents=True, exist_ok=True)
        meta = data_dir / "meta.json"
        if meta.exists():
            today = json.loads(meta.read_text())["started"]  # дата старту фіксується назавжди
        else:
            meta.write_text(json.dumps({"started": today}))
        self.started = today
        for key, title, cfg in variants(base_cfg, today):
            st = State(data_dir / key)
            ex = PaperExchange(client, start_usdc, cfg["quote"], cfg["order"]["slippage"],
                               wallet=st.d.get("paper_wallet"), orders=st.d.get("paper_orders"))
            st["paper_wallet"], st["paper_orders"] = ex.wallet, ex.orders
            eng = Engine(cfg, st, ex, SilentNotifier(), "paper")
            self.items.append((key, title, eng))
        for key, title in (("trend", "Тренд: монета вище середньої за 140 днів"),
                           ("mom", "Ротація: 2 найсильніші монети за 30 днів"),
                           ("mix", "Половина тримаємо, половина ротація")):
            st = State(data_dir / key)
            ex = PaperExchange(client, start_usdc, "USDC", base_cfg["order"]["slippage"],
                               wallet=st.d.get("paper_wallet"), orders=st.d.get("paper_orders"))
            st["paper_wallet"], st["paper_orders"] = ex.wallet, ex.orders
            self.items.append((key, title, SignalPortfolio(key, ex, st)))
        self.start_usdc = start_usdc

    def tick(self, now):
        for key, _, eng in self.items:
            try:
                eng.tick(now)
            except Exception as e:
                log.warning("стратегія %s: %s", key, e)

    def table(self) -> str:
        rows = []
        for key, title, eng in self.items:
            try:
                if not eng.prices:
                    eng.prices = eng.ex.prices(eng.coins)
                v = eng.total_value()
                b = eng.ex.balances()
                crypto = sum(b.get(c, 0.0) * eng.prices.get(c, 0.0) for c in eng.coins)
            except Exception:
                continue
            rows.append((v, f"• {title}: {usd(v)} ({v / self.start_usdc - 1:+.1%}), "
                            f"зараз у крипті {crypto / v:.0%}"))
        head = (f"Порівняння стратегій (віртуальні $4 400 кожна, старт {self.started}; "
                "дивимось на результат через 2–3 місяці, а не щодня):")
        return "\n".join([head] + [r for _, r in sorted(rows, key=lambda x: -x[0])])
