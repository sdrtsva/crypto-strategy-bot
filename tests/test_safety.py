from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "bot"


def test_no_withdrawals_or_leverage_in_code():
    code = "\n".join(p.read_text(encoding="utf-8") for p in SRC.glob("*.py")).lower()
    for bad in ("withdraw(", "privatepostassetwithdrawal", "set_leverage", "margin", "swap", "futures"):
        assert bad not in code, bad


def test_env_not_committed():
    gi = (SRC.parent / ".gitignore").read_text()
    assert ".env" in gi and "data/" in gi
