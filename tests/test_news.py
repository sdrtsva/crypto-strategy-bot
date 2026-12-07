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
