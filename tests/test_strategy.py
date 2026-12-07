from datetime import date

from bot import strategy as S
from bot.config import load_config


def test_config_valid():
    cfg = load_config()
    assert cfg["crypto_budget"] + cfg["reserve_budget"] == 4400


def test_due_tranches():
    tr = load_config()["tranches"]
    assert [t["name"] for t in S.due_tranches(tr, {}, 48000)] == ["Транш 1"]
    assert len(S.due_tranches(tr, {"Транш 1": "x"}, 37000)) == 2


def test_pump_after_flat():
    flat = [100 + (i % 5) for i in range(30)]
    assert S.pump_after_flat(flat + [110, 120, 135, 140, 138, 136, 135], 30, 0.15, 7, 0.30)
    assert not S.pump_after_flat(flat + [101, 105, 110, 112, 115, 118, 120], 30, 0.15, 7, 0.30)
    noisy = [100, 130] * 15
    assert not S.pump_after_flat(noisy + [200] * 7, 30, 0.15, 7, 0.30)


def test_accelerator():
    assert S.accelerator_triggered([56000, 57000, 55500], 55000, 3)
    assert not S.accelerator_triggered([56000, 54000, 55500], 55000, 3)


def test_rebalance_and_underweight():
    vals = {"BTC": 500, "ETH": 330, "SOL": 100, "BNB": 70}
    assert S.out_of_band(vals, {"BTC": [.45, .65], "ETH": [.13, .27], "SOL": [.08, .22], "BNB": [.05, .15]}) == ["ETH"]
    plan = S.rebalance_plan(vals, {"BTC": .55, "ETH": .20, "SOL": .15, "BNB": .10}, 10)
    assert plan["ETH"] < 0 and abs(sum(plan.values())) < 1e-6
    assert S.most_underweight(vals, {"BTC": .55, "ETH": .20, "SOL": .15, "BNB": .10}) == "SOL"


def test_split_core():
    core, sat = S.split_core({"BTC": 1.0}, {"BTC": 0.3})
    assert core["BTC"] == 0.7 and sat["BTC"] == 0.3


def test_weekly():
    assert S.next_weekly(date(2027, 1, 15), date(2027, 1, 22))
    assert not S.next_weekly(date(2027, 1, 15), date(2027, 1, 20))
