"""Лімітні ордери, що заздалегідь стоять на OKX на рівнях траншів.

Навіщо: бот працює на ноутбуці, який може заснути. Ордер на біржі спрацює сам.
- BTC-частина траншу стоїть рівно на рівні (напр. $42 000).
- Частини ETH/SOL/BNB стоять на "еквівалентних" цінах: поточна ціна × (рівень / поточний BTC).
  Їх бот підправляє раз на годину, поки він онлайн.
- Транш вважається спрацьованим, коли виконався BTC-ордер або бот сам побачив BTC ≤ рівня.
  Тоді невиконані частини скасовуються і докуповуються за ринком.
"""
from __future__ import annotations

import logging
from datetime import datetime

from .exchange import Fill

log = logging.getLogger("resting")
REPRICE_SECONDS = 3600
DRIFT = 0.03


class Resting:
    def __init__(self, engine):
        self.e = engine

    @property
    def st(self):
        return self.e.st

    def groups(self):
        e = self.e
        yield "t", [t for t in e.cfg["tranches"] if t.get("btc_at_or_below")], \
            self.st["tranches_done"], e.crypto_left, "crypto_spent"
        yield "r", e.cfg["reserve_tranches"], self.st["reserve_done"], e.reserve_left, "reserve_spent"

    # ----- облік виконання одного ордера -----
    def settle(self, coin, leg, spent_key, reason, now) -> str:
        if not leg.get("id"):
            return "none"
        status, f = self.e.ex.order_fill(coin, leg["id"])
        if f and f.usd > leg.get("rec_usd", 0.0) + 0.01:
            share = (f.usd - leg.get("rec_usd", 0.0)) / f.usd
            delta = Fill("buy", coin, f.qty - leg.get("rec_qty", 0.0), f.price,
                         f.usd - leg.get("rec_usd", 0.0), f.fee * share, f.fee_ccy)
            self.e._record(delta, reason, now)
            self.st[spent_key] += delta.usd
            leg["rec_usd"], leg["rec_qty"] = f.usd, f.qty
        return status

    def cancel_entry(self, key, entry, spent_key, now):
        for coin, leg in entry["legs"].items():
            if leg.get("id") and not leg.get("done"):
                self.e.ex.cancel(coin, leg["id"])
                self.settle(coin, leg, spent_key, entry["name"], now)
        self.st["resting"].pop(key, None)

    def cancel_all(self, now, group: str | None = None):
        for g, _, _, _, spent_key in list(self.groups()):
            if group and g != group:
                continue
            for key, entry in list(self.st["resting"].items()):
                if key.startswith(g + ":"):
                    self.cancel_entry(key, entry, spent_key, now)
        self.st["resting_checked"] = None

    # ----- головний крок -----
    def sizes(self, tranches, done, left):
        """Бюджет ділимо зверху вниз: вищі рівні отримують повний транш першими."""
        out = {}
        for t in sorted([t for t in tranches if t["name"] not in done], key=lambda t: -t["btc_at_or_below"]):
            out[t["name"]] = min(t["amount"], max(left, 0.0))
            left -= out[t["name"]]
        return out

    def step(self, now: datetime):
        e = self.e
        btc = e.prices["BTC"]
        reprice = self._due_reprice(now)
        immediate_pending = any(t.get("btc_at_or_below") is None and t["name"] not in self.st["tranches_done"]
                                for t in e.cfg["tranches"])
        for g, tranches, done, left_fn, spent_key in list(self.groups()):
            if g == "t" and (e.accumulation_complete() or immediate_pending):
                if e.accumulation_complete():
                    self.cancel_all(now, "t")
                continue
            sizes = self.sizes(tranches, done, left_fn())
            for t in tranches:
                if t["name"] in done:
                    continue
                key = f"{g}:{t['name']}"
                entry = self.st["resting"].get(key)
                if entry:  # 1) облік виконаних ордерів
                    for coin, leg in entry["legs"].items():
                        if not leg.get("done") and self.settle(coin, leg, spent_key, t["name"], now) == "closed":
                            leg["done"] = True
                triggered = btc <= t["btc_at_or_below"] or \
                    (entry and entry["legs"].get("BTC", {}).get("done"))
                if triggered:
                    if not entry:
                        size = sizes.get(t["name"], 0.0)
                        if size < 5:
                            done[t["name"]] = now.date().isoformat()
                            continue
                        entry = {"name": t["name"], "legs": {
                            c: {"id": None, "usd": size * w, "price": 0, "rec_usd": 0.0, "rec_qty": 0.0}
                            for c, w in e.cfg["targets"].items()}}
                    self._complete(g, t, entry, spent_key, now, btc)
                elif reprice:  # 2) розставити / підправити ордер
                    self._place(g, t, sizes.get(t["name"], 0.0), spent_key, now, btc)
        e._check_complete(now)
        if reprice:
            self.st["resting_checked"] = now.isoformat()

    def _due_reprice(self, now):
        last = self.st.d.get("resting_checked")
        return not last or (now - datetime.fromisoformat(last)).total_seconds() >= REPRICE_SECONDS

    def _complete(self, g, t, entry, spent_key, now, btc):
        e = self.e
        lines = []
        for coin, leg in entry["legs"].items():
            if not leg.get("done") and leg.get("id"):
                e.ex.cancel(coin, leg["id"])
                self.settle(coin, leg, spent_key, t["name"], now)
            rest = leg["usd"] - leg.get("rec_usd", 0.0)
            if rest >= 5:
                f = e.ex.buy(coin, rest)
                if f:
                    e._record(f, t["name"], now)
                    self.st[spent_key] += f.usd
                    leg["rec_usd"] = leg.get("rec_usd", 0.0) + f.usd
            lines.append(f"{coin}: на {leg.get('rec_usd', 0):.0f}$")
        done = self.st["tranches_done"] if g == "t" else self.st["reserve_done"]
        done[t["name"]] = now.date().isoformat()
        self.st["resting"].pop(f"{g}:{t['name']}", None)
        icon = "✅" if g == "t" else "🛟"
        e.n.send(f"{icon} {t['name']} куплено: BTC дійшов до {t['btc_at_or_below']:,.0f} "
                 f"(зараз {btc:,.0f}).\n" + "\n".join(lines) +
                 f"\nЛишилось на закупівлю: ${e.crypto_left():,.0f}; резерв: ${e.reserve_left():,.0f}")

    def _place(self, g, t, size, spent_key, now, btc):
        e = self.e
        key = f"{g}:{t['name']}"
        entry = self.st["resting"].get(key)
        if size < 5:
            if entry:
                self.cancel_entry(key, entry, spent_key, now)
            return
        ratio = t["btc_at_or_below"] / btc
        entry = entry or {"name": t["name"], "legs": {}}
        for coin, w in e.cfg["targets"].items():
            want_usd = size * w
            want_price = t["btc_at_or_below"] if coin == "BTC" else e.prices[coin] * ratio
            leg = entry["legs"].get(coin)
            if leg and leg.get("id"):
                if leg.get("done") or leg.get("rec_usd", 0) > 0:
                    continue  # уже (частково) виконаний — не чіпаємо
                if abs(leg["price"] / want_price - 1) <= DRIFT and abs(leg["usd"] / want_usd - 1) <= 0.02:
                    continue
                e.ex.cancel(coin, leg["id"])
                self.settle(coin, leg, spent_key, t["name"], now)
            try:
                oid = e.ex.place_limit_buy(coin, want_usd, want_price)
            except Exception as ex:
                log.warning("не вдалося виставити ордер %s: %s", coin, ex)
                oid = None
            entry["legs"][coin] = {"id": oid, "usd": want_usd, "price": want_price,
                                   "rec_usd": 0.0, "rec_qty": 0.0}
        self.st["resting"][key] = entry
