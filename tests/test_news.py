from bot.news import classify


def test_classify():
    items = [
        {"id": 1, "title": "OKX suspends withdrawals after exploit", "summary": ""},
        {"id": 2, "title": "Bitcoin ETF sees inflows", "summary": ""},
        {"id": 3, "title": "Celebrity buys a yacht", "summary": ""},
    ]
    hot, rel = classify(items, ["bitcoin", "etf"], ["okx.*(exploit|suspend)"])
    assert [i["id"] for i in hot] == [1]
    assert [i["id"] for i in rel] == [2]


def test_digest_is_translated(tmp_path):
    from bot.news import NewsWatcher
    from bot.notifier import Notifier
    from bot.state import State
    items = [{"id": "a", "title": "Bitcoin ETF sees inflows", "link": "x", "summary": ""}]
    n = Notifier()
    w = NewsWatcher({"enabled": True, "feeds": [], "keywords": ["bitcoin"], "urgent": [], "max_items": 5},
                    State(tmp_path), n, fetch=lambda f: items, translate=lambda t: "UA:" + t)
    w.digest()
    assert "UA:Bitcoin ETF sees inflows" in n.sent[-1]
