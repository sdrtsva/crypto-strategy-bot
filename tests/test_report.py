from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from bot import analysis, report
from bot.compare import Comparison
from bot.config import load_config
from tests.fakes import FakeClient, PRICES, make

TZ = ZoneInfo("Europe/Warsaw")
D0 = datetime(2026, 12, 15, 10, tzinfo=TZ)


def test_comparison_runs_four_strategies(tmp_path):
    client = FakeClient(PRICES)
    cmp = Comparison(load_config(), client, tmp_path, 4400, "2026-12-15")
    cmp.tick(D0)
    spent = {k: e.st["crypto_spent"] for k, _, e in cmp.items}
    assert spent["lump"] > 3700 and 900 < spent["plan"] < 950 and spent["weekly"] > 200
    assert spent["btc"] > 900 and set(cmp.items[3][2].ex.wallet) <= {"USDC", "BTC"}
    client.p.update(BTC=30000, ETH=900, SOL=55, BNB=300)
    cmp.tick(D0 + timedelta(days=1))
    t = cmp.table()
    assert "Усе одразу" in t and "Рівно щотижня" in t and "Тренд" in t and "Ротація" in t
    assert len(cmp.items) == 7
    # дата старту не змінюється після перезапуску
    cmp2 = Comparison(load_config(), client, tmp_path, 4400, "2027-02-01")
    assert cmp2.started == "2026-12-15"


def test_morning_report_without_claude(tmp_path, monkeypatch):
    monkeypatch.setattr(analysis, "claude_analysis", lambda repo: None)
    monkeypatch.setattr(analysis, "fear_greed", lambda: (25, "Fear"))
    cfg, client, ex, st, n, e = make(tmp_path)
    e.tick(D0)
    text = report.morning(e, None, tmp_path, D0 - timedelta(hours=1))
    assert "Ринок" in text and "страх" in text
    assert "купив" in text and "Транш 2: BTC ≤ $42 000, треба впасти ще на 12%" in text and "ордер уже стоїть" in text
    text2 = report.morning(e, None, tmp_path, D0 + timedelta(hours=1))
    assert "Покупок не було" in text2


def test_parse_fresh():
    now = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    txt = "<!-- generated: 2026-12-15T07:20:00Z -->\nРинок спокійний."
    assert analysis.parse_fresh(txt, now) == "Ринок спокійний."
    assert analysis.parse_fresh(txt, now + timedelta(days=2)) is None


def test_signal_strategies(tmp_path):
    from bot.compare import SignalPortfolio
    from bot.exchange import PaperExchange
    from bot.state import State
    client = FakeClient(PRICES)
    # BTC і SOL ростуть (вище MA140), ETH і BNB падають
    up = [100 + i for i in range(140)]
    down = [300 - i for i in range(140)]
    client.closes = {"BTC": [x * 400 for x in up], "SOL": [x * 0.8 for x in up],
                     "ETH": [x * 6 for x in down], "BNB": [x * 2 for x in down]}
    client.p.update(BTC=240 * 400 * 1.0, SOL=240 * 0.8, ETH=161 * 6, BNB=161 * 2)
    res = {}
    for kind in ("trend", "mom", "mix"):
        ex = PaperExchange(client, 4400)
        sp = SignalPortfolio(kind, ex, State(tmp_path / kind))
        sp.tick(datetime(2026, 12, 14, 10, tzinfo=TZ))  # понеділок
        res[kind] = {c: q * client.p[c] / sp.total_value() for c, q in ex.wallet.items() if c != "USDC"}
    assert set(res["trend"]) == {"BTC", "SOL"} and abs(res["trend"]["BTC"] - 0.55) < 0.01
    assert set(res["mom"]) == {"BTC", "SOL"} and abs(res["mom"]["SOL"] - 0.5) < 0.01
    assert abs(res["mix"]["ETH"] - 0.10) < 0.01 and abs(res["mix"]["BTC"] - 0.525) < 0.01
