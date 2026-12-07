"""Робота з біржею OKX (версія для ЄЕЗ, eea.okx.com) через бібліотеку ccxt.

Три режими:
  paper    — справжні ціни OKX, але віртуальний баланс; ордерів немає.
  readonly — справжній баланс, ордери лише записуються в журнал ("купив би").
  live     — справжні ордери.
Бот вміє лише купувати/продавати на споті за USDC. Виведення коштів у коді немає взагалі.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger("exchange")


@dataclass
class Fill:
    side: str
    coin: str
    qty: float      # чиста кількість монети (після комісії)
    price: float
    usd: float      # скільки USDC витрачено/отримано
    fee: float
    fee_ccy: str


def make_ccxt(key: str = "", secret: str = "", passphrase: str = ""):
    import ccxt
    params = {"enableRateLimit": True, "options": {"defaultType": "spot"}}
    if key:
        params.update(apiKey=key, secret=secret, password=passphrase)
    return ccxt.myokx(params)


class Exchange:
    """Спільна частина: ціни і свічки."""

    def __init__(self, client, quote: str = "USDC", slippage: float = 0.003):
        self.c = client
        self.quote = quote
        self.slippage = slippage

    def sym(self, coin: str) -> str:
        return f"{coin}/{self.quote}"

    def prices(self, coins) -> dict[str, float]:
        return {c: float(self.c.fetch_ticker(self.sym(c))["last"]) for c in coins}

    def daily_closes(self, coin: str, days: int) -> list[float]:
        """Закриття завершених денних свічок, від старих до нових."""
        rows = self.c.fetch_ohlcv(self.sym(coin), "1d", limit=days + 1)
        return [float(r[4]) for r in rows[:-1]][-days:]

    # перевизначається нижче
    def balances(self) -> dict[str, float]: ...
    def buy(self, coin: str, usd: float) -> Fill | None: ...
    def sell(self, coin: str, qty: float) -> Fill | None: ...
    def prepare(self, asset: str, amount: float) -> None: ...
    def park_idle(self, earn_cfg: dict, keep: dict[str, float] | None = None) -> None: ...

    # Ордери, що чекають на біржі (спрацюють, навіть коли ноутбук спить)
    def place_limit_buy(self, coin: str, usd: float, price: float) -> str | None: ...
    def order_fill(self, coin: str, order_id: str) -> tuple[str, Fill | None]: ...
    def cancel(self, coin: str, order_id: str) -> None: ...


class PaperExchange(Exchange):
    FEE = 0.001

    def __init__(self, client, start_usdc: float, quote="USDC", slippage=0.003, wallet=None, orders=None):
        super().__init__(client, quote, slippage)
        self.wallet = wallet if wallet is not None else {quote: start_usdc}
        self.orders = orders if orders is not None else {}

    def prices(self, coins):
        p = super().prices(coins)
        for oid, o in self.orders.items():   # імітуємо виконання лімітних ордерів
            if o["status"] == "open" and o["coin"] in p and p[o["coin"]] <= o["price"]:
                o["status"] = "closed"
                self.wallet[o["coin"]] = self.wallet.get(o["coin"], 0.0) + o["qty"] * (1 - self.FEE)
        return p

    def locked(self) -> float:
        return sum(o["usd"] for o in self.orders.values() if o["status"] == "open")

    def balances(self):
        b = {k: v for k, v in self.wallet.items() if v > 1e-12}
        b[self.quote] = b.get(self.quote, 0.0) + self.locked()
        return b

    def place_limit_buy(self, coin, usd, price):
        if usd > self.wallet.get(self.quote, 0.0) + 1e-9 or usd < 1:
            return None
        self.wallet[self.quote] -= usd
        oid = f"p{len(self.orders) + 1}"
        self.orders[oid] = {"coin": coin, "qty": usd / price, "price": price, "usd": usd, "status": "open"}
        return oid

    def order_fill(self, coin, order_id):
        o = self.orders.get(order_id)
        if not o:
            return "canceled", None
        if o["status"] == "closed":
            fee = o["qty"] * self.FEE
            return "closed", Fill("buy", coin, o["qty"] - fee, o["price"], o["usd"], fee, coin)
        return o["status"], None

    def cancel(self, coin, order_id):
        o = self.orders.get(order_id)
        if o and o["status"] == "open":
            o["status"] = "canceled"
            self.wallet[self.quote] = self.wallet.get(self.quote, 0.0) + o["usd"]

    def buy(self, coin, usd):
        usd = min(usd, self.wallet.get(self.quote, 0.0))
        if usd < 1:
            return None
        price = float(self.c.fetch_ticker(self.sym(coin))["last"])
        gross = usd / price
        fee = gross * self.FEE
        self.wallet[self.quote] -= usd
        self.wallet[coin] = self.wallet.get(coin, 0.0) + gross - fee
        return Fill("buy", coin, gross - fee, price, usd, fee, coin)

    def sell(self, coin, qty):
        qty = min(qty, self.wallet.get(coin, 0.0))
        if qty <= 0:
            return None
        price = float(self.c.fetch_ticker(self.sym(coin))["last"])
        usd = qty * price
        fee = usd * self.FEE
        self.wallet[coin] -= qty
        self.wallet[self.quote] = self.wallet.get(self.quote, 0.0) + usd - fee
        return Fill("sell", coin, qty, price, usd - fee, fee, self.quote)

    def prepare(self, asset, amount):
        pass

    def park_idle(self, earn_cfg, keep=None):
        pass


class OkxExchange(Exchange):
    def __init__(self, client, quote="USDC", slippage=0.003, readonly=True):
        super().__init__(client, quote, slippage)
        self.readonly = readonly

    # --- баланси: торговий + фінансовий рахунок + Simple Earn ---
    def _savings(self) -> dict[str, float]:
        try:
            r = self.c.privateGetFinanceSavingsBalance({})
            return {x["ccy"]: float(x["amt"]) for x in r.get("data", [])}
        except Exception as e:  # Earn може бути недоступний у ЄЕЗ
            log.debug("savings balance unavailable: %s", e)
            return {}

    def _funding(self) -> dict[str, float]:
        b = self.c.fetch_balance({"type": "funding"})
        return {k: float(v) for k, v in b.get("total", {}).items() if v}

    def _trading(self) -> dict[str, float]:
        b = self.c.fetch_balance()
        return {k: float(v) for k, v in b.get("total", {}).items() if v}

    def free_trading(self, asset: str) -> float:
        b = self.c.fetch_balance()
        return float(b.get("free", {}).get(asset, 0.0) or 0.0)

    def balances(self):
        out: dict[str, float] = {}
        for part in (self._trading(), self._funding(), self._savings()):
            for k, v in part.items():
                out[k] = out.get(k, 0.0) + v
        return out

    def prepare(self, asset, amount):
        """Перед ордером: перекласти кошти з фінансового рахунку і з Earn на торговий."""
        if self.readonly:
            return
        need = amount - self.free_trading(asset)
        if need <= 0:
            return
        fund = self._funding().get(asset, 0.0)
        if fund > 0:
            amt = min(fund, need)
            self.c.transfer(asset, amt, "funding", "trading")
            need -= amt
        if need > 0:
            sav = self._savings().get(asset, 0.0)
            if sav > 0:
                amt = min(sav, need * 1.001)
                self.c.privatePostFinanceSavingsPurchaseRedempt(
                    {"ccy": asset, "amt": self.c.number_to_string(amt), "side": "redempt"})
                # кошти повертаються на фінансовий рахунок
                self.c.transfer(asset, amt, "funding", "trading")

    def _order(self, side, coin, amount, limit_price):
        sym = self.sym(coin)
        amount = float(self.c.amount_to_precision(sym, amount))
        limit_price = float(self.c.price_to_precision(sym, limit_price))
        if self.readonly:
            # Нічого не надсилаємо на біржу, лише повертаємо "уявне" виконання для журналу
            log.info("[readonly] %s %s %.8f @ %.4f", side, sym, amount, limit_price)
            return Fill(side, coin, amount, limit_price, amount * limit_price, 0.0, "")
        o = self.c.create_order(sym, "limit", side, amount, limit_price, {"timeInForce": "IOC"})
        f = self._parse_fill(self.c.fetch_order(o["id"], sym), side, coin)
        if not f:
            log.warning("ордер %s %s не виконався", side, sym)
        return f

    def _parse_fill(self, o, side, coin) -> Fill | None:
        filled = float(o.get("filled") or 0)
        if filled <= 0:
            return None
        cost = float(o.get("cost") or filled * float(o.get("average") or o.get("price") or 0))
        fee = o.get("fee") or {}
        fee_amt = abs(float(fee.get("cost") or 0))
        fee_ccy = fee.get("currency") or ""
        avg = float(o.get("average") or cost / filled)
        if side == "buy":
            net = filled - (fee_amt if fee_ccy == coin else 0)
            return Fill("buy", coin, net, avg, cost, fee_amt, fee_ccy)
        usd = cost - (fee_amt if fee_ccy == self.quote else 0)
        return Fill("sell", coin, filled, avg, usd, fee_amt, fee_ccy)

    def place_limit_buy(self, coin, usd, price):
        sym = self.sym(coin)
        price = float(self.c.price_to_precision(sym, price))
        amount = float(self.c.amount_to_precision(sym, usd / price))
        if self.readonly:
            log.info("[readonly] would place limit buy %s %.8f @ %.4f", sym, amount, price)
            return None
        self.prepare(self.quote, usd)
        o = self.c.create_order(sym, "limit", "buy", amount, price)
        return str(o["id"])

    def order_fill(self, coin, order_id):
        """Стан ордера: open / closed / canceled і (часткове) виконання."""
        o = self.c.fetch_order(order_id, self.sym(coin))
        return o.get("status") or "open", self._parse_fill(o, "buy", coin)

    def cancel(self, coin, order_id):
        try:
            self.c.cancel_order(order_id, self.sym(coin))
        except Exception as e:  # уже виконаний або скасований
            log.info("cancel %s: %s", order_id, e)

    def buy(self, coin, usd):
        t = self.c.fetch_ticker(self.sym(coin))
        price = float(t.get("ask") or t["last"]) * (1 + self.slippage)
        self.prepare(self.quote, usd)
        return self._order("buy", coin, usd / price, price)

    def sell(self, coin, qty):
        t = self.c.fetch_ticker(self.sym(coin))
        price = float(t.get("bid") or t["last"]) * (1 - self.slippage)
        self.prepare(coin, qty)
        return self._order("sell", coin, qty, price)

    def park_idle(self, earn_cfg, keep=None):
        """Вільні монети з торгового рахунку -> Simple Earn (гнучкий)."""
        if self.readonly or not earn_cfg.get("enabled"):
            return
        keep = keep or {}
        bal = self.c.fetch_balance()
        for ccy in earn_cfg.get("coins", []):
            free = float(bal.get("free", {}).get(ccy, 0) or 0) - keep.get(ccy, 0.0)
            if free <= 0:
                continue
            try:
                self.c.transfer(ccy, free, "trading", "funding")
                self.c.privatePostFinanceSavingsPurchaseRedempt({
                    "ccy": ccy, "amt": self.c.number_to_string(free), "side": "purchase",
                    "rate": str(earn_cfg.get("min_rate", 0.01))})
            except Exception as e:
                log.warning("Earn для %s не вдався: %s", ccy, e)
