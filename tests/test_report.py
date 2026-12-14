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
    assert "Усе одразу" in t and "Рівно щотижня" in t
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
