from bot.config import load_config
from bot.engine import Engine
from bot.exchange import PaperExchange
from bot.notifier import Notifier
from bot.state import State


class FakeClient:
    """Підміна біржі: ціни задаємо вручну, денні свічки — списком."""

    def __init__(self, prices):
        self.p = dict(prices)
        self.closes = {}

    def fetch_ticker(self, sym):
        c = sym.split("/")[0]
        return {"last": self.p[c], "bid": self.p[c], "ask": self.p[c]}

    def fetch_ohlcv(self, sym, tf, limit):
        c = sym.split("/")[0]
        closes = self.closes.get(c, [self.p[c]] * limit)
        rows = [[0, 0, 0, 0, x, 0] for x in closes[-(limit - 1):]]
        return rows + [[0, 0, 0, 0, self.p[c], 0]]  # остання — незавершена


PRICES = {"BTC": 48000.0, "ETH": 1500.0, "SOL": 90.0, "BNB": 500.0}


def make(tmp_path, usdc=4400.0, prices=PRICES, resting=True):
    cfg = load_config()
    cfg["news"]["enabled"] = False
    cfg["resting_orders"] = resting
    client = FakeClient(prices)
    ex = PaperExchange(client, usdc)
    st = State(tmp_path)
    n = Notifier()
    return cfg, client, ex, st, n, Engine(cfg, st, ex, n, "paper")
