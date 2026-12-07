from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from tests.fakes import make

TZ = ZoneInfo("Europe/Warsaw")
D0 = datetime(2026, 12, 8, 12, 0, tzinfo=TZ)


def coins_value(ex, client):
    return sum(q * client.p[c] for c, q in ex.wallet.items() if c != "USDC")


def usdc(ex):
    return ex.balances()["USDC"]


def test_tranches_by_levels_one_per_day(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path, resting=False)
    e.tick(D0)
    assert "Транш 1" in st["tranches_done"]
    assert st["crypto_spent"] == pytest.approx(935, abs=1)
    # 70/30 ядро/супутник
    assert st["sat_qty"]["BTC"] == pytest.approx(ex.wallet["BTC"] * 0.3)
    client.p["BTC"] = 32000
    e.tick(D0 + timedelta(hours=1))
    assert "Транш 2" not in st["tranches_done"]          # ліміт: один транш на день
    e.tick(D0 + timedelta(days=1))
    e.tick(D0 + timedelta(days=2))
    e.tick(D0 + timedelta(days=3))
    assert len(st["tranches_done"]) == 4
    assert st["crypto_spent"] == pytest.approx(3740, abs=2)
    assert ex.wallet["USDC"] == pytest.approx(660, abs=2)  # резерв цілий: BTC ще вище 30k
    client.p["BTC"] = 24000
    e.tick(D0 + timedelta(days=4))
    e.tick(D0 + timedelta(days=5))
    assert len(st["reserve_done"]) == 2
    assert ex.wallet["USDC"] < 5


def test_reserve_not_used_for_tranches(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path, usdc=1000)
    e.tick(D0)
    # 1000 - 660 резерву = 340 < 935 -> чекаємо поповнення
    assert "Транш 1" not in st["tranches_done"]
    assert usdc(ex) == pytest.approx(1000)
    assert not any(c in ex.wallet and ex.wallet[c] > 0 for c in ("BTC", "ETH"))
    assert any("Чекаю на поповнення" in m for m in n.sent)


def test_fallback_dca(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    day = datetime(2027, 1, 15, 12, tzinfo=TZ)
    for w in range(12):
        e.tick(day + timedelta(days=7 * w))
    assert st["dca"]["mode"] == "done"
    assert st["crypto_spent"] == pytest.approx(3740, abs=3)
    assert usdc(ex) == pytest.approx(660, abs=3)
    assert not any(k.startswith("t:") for k in st["resting"])   # ордери траншів прибрано


def test_accelerator(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    client.p["BTC"] = 56000
    client.closes["BTC"] = [56000, 56500, 57000]
    e.tick(D0 + timedelta(days=1))
    assert st["dca"]["mode"] == "accelerated"
    for w in range(1, 6):
        e.tick(D0 + timedelta(days=1 + 7 * w))
    assert st["dca"]["mode"] == "done"


def _complete(e, client):
    e.tick(D0)
    client.p["BTC"] = 32000
    for d in range(1, 4):
        e.tick(D0 + timedelta(days=d))
    client.p["BTC"] = 48000


def test_monthly_rebalance_keeps_satellite(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    _complete(e, client)
    assert e.accumulation_complete()
    sat_eth = st["sat_qty"]["ETH"]
    client.p["ETH"] *= 2.5                      # памп ETH
    e.tick(datetime(2027, 1, 1, 10, tzinfo=TZ))
    assert any("Ребаланс:" in m for m in n.sent)
    assert ex.wallet["ETH"] >= sat_eth - 1e-9    # супутник не чіпали
    assert st["sat_qty"]["ETH"] == pytest.approx(sat_eth)
    # повторно в тому ж місяці — ні
    k = len([m for m in n.sent if "Ребаланс" in m])
    e.tick(datetime(2027, 1, 1, 11, tzinfo=TZ))
    assert len([m for m in n.sent if "Ребаланс" in m]) == k


def test_no_rebalance_inside_bands(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    _complete(e, client)
    e.tick(datetime(2027, 1, 1, 10, tzinfo=TZ))
    assert any("Ребаланс не потрібен" in m for m in n.sent)


def test_topup_goes_to_most_underweight(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    _complete(e, client)
    client.p["SOL"] /= 2                        # SOL став найменшим відносно цілі
    sol = ex.wallet["SOL"]
    ex.wallet["USDC"] += 300
    e.tick(D0 + timedelta(days=5))
    assert ex.wallet["SOL"] > sol
    assert st["topup_total"] == pytest.approx(300, abs=1)


def test_72h_rule(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    eth = ex.wallet["ETH"]
    e.handle_command("/sell ETH 50", D0)
    e.handle_command("/confirm 1", D0 + timedelta(hours=1))
    assert ex.wallet["ETH"] == eth
    assert "Ще рано" in n.sent[-1]
    e.tick(D0 + timedelta(hours=73))
    assert "Минуло 72 години" in n.sent[-1] or any("Минуло 72" in m for m in n.sent)
    e.handle_command("/confirm 1", D0 + timedelta(hours=74))
    assert ex.wallet["ETH"] < eth


def test_pause_via_72h(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.handle_command("/pause", D0)
    e.tick(D0 + timedelta(hours=73))
    e.handle_command("/confirm 1", D0 + timedelta(hours=73))
    assert st["paused"]
    client.p["BTC"] = 40000
    e.tick(D0 + timedelta(days=5))
    assert "Транш 2" not in st["tranches_done"]


def test_reminders_once(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(datetime(2027, 3, 31, 9, tzinfo=TZ))
    e.tick(datetime(2027, 4, 1, 9, tzinfo=TZ))
    assert len([m for m in n.sent if "PIT-38" in m]) == 1


def test_pump_alert_only(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    sol = ex.wallet["SOL"]
    client.closes["SOL"] = [90 + (i % 4) for i in range(30)] + [100, 110, 125, 130, 128, 126, 125]
    e.tick(D0 + timedelta(days=1))
    assert any("SOL: після 30 днів" in m for m in n.sent)
    assert ex.wallet["SOL"] == sol


def test_status_and_plan(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    e.handle_command("/status", D0)
    e.handle_command("/plan", D0)
    assert "Усього" in n.sent[-2] and "Транш 2" in n.sent[-1]


def test_resting_orders_fill_while_laptop_sleeps(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    # після траншу 1 на біржі стоять ордери на 3 рівні + 2 резервні
    assert len([k for k in st["resting"] if k.startswith("t:")]) == 3
    assert len([k for k in st["resting"] if k.startswith("r:")]) == 2
    assert ex.wallet["USDC"] < 5                  # усе розставлено в ордери
    # ноутбук спить: BTC торкнувся 41 000 і повернувся до 46 000
    client.p["BTC"] = 41000
    ex.prices(["BTC"])                            # біржа виконала BTC-ордер сама
    client.p["BTC"] = 46000
    e.tick(D0 + timedelta(hours=8))               # ноутбук прокинувся
    assert "Транш 2" in st["tranches_done"]
    assert "Транш 3" not in st["tranches_done"]
    assert st["crypto_spent"] == pytest.approx(935 * 2, abs=3)
    assert any("Транш 2 куплено" in m for m in n.sent)


def test_resting_crash_buys_all_levels(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    client.p.update(BTC=24000, ETH=700, SOL=40, BNB=250)
    e.tick(D0 + timedelta(minutes=5))
    assert len(st["tranches_done"]) == 4 and len(st["reserve_done"]) == 2
    assert usdc(ex) < 5
    assert st["dca"]["mode"] == "done"


def test_alt_orders_reprice_hourly(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    old = st["resting"]["t:Транш 2"]["legs"]["ETH"]["price"]
    client.p["ETH"] = 1800                        # ETH виріс без BTC
    e.tick(D0 + timedelta(minutes=5))
    assert st["resting"]["t:Транш 2"]["legs"]["ETH"]["price"] == old
    e.tick(D0 + timedelta(hours=1, minutes=5))
    assert st["resting"]["t:Транш 2"]["legs"]["ETH"]["price"] > old


def test_pause_cancels_resting(tmp_path):
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    st["paused"] = True
    e.tick(D0 + timedelta(minutes=5))
    assert not st["resting"]
    assert usdc(ex) == pytest.approx(4400 - 935, abs=2)
