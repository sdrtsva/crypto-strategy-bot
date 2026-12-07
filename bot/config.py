"""Завантаження правил (config.yaml) і секретів (змінні середовища / .env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_config(path: Path | str = ROOT / "config.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    t = cfg["targets"]
    if abs(sum(t.values()) - 1.0) > 1e-6:
        raise ValueError(f"Цільові частки мають давати 100%, зараз {sum(t.values()):.2%}")
    for coin, (lo, hi) in cfg["bands"].items():
        if not lo <= t[coin] <= hi:
            raise ValueError(f"Ціль {coin} поза коридором")
    total = sum(x["amount"] for x in cfg["tranches"])
    if abs(total - cfg["crypto_budget"]) > 1:
        raise ValueError("Сума траншів не дорівнює crypto_budget")
    rtotal = sum(x["amount"] for x in cfg["reserve_tranches"])
    if rtotal > cfg["reserve_budget"] + 1:
        raise ValueError("Резервні транші більші за резерв")
    if not 0 < cfg["core_share"] <= 1:
        raise ValueError("core_share має бути між 0 і 1")


@dataclass
class Secrets:
    mode: str
    okx_key: str
    okx_secret: str
    okx_passphrase: str
    tg_token: str
    tg_chat_id: str
    paper_start_usdc: float

    @classmethod
    def from_env(cls) -> "Secrets":
        mode = os.environ.get("BOT_MODE", "paper").strip().lower()
        if mode not in {"paper", "readonly", "live"}:
            raise ValueError("BOT_MODE має бути paper, readonly або live")
        if mode == "live" and os.environ.get("LIVE_CONFIRM", "") != "yes-i-understand":
            raise SystemExit("BOT_MODE=live, але LIVE_CONFIRM не дорівнює yes-i-understand. Зупиняюсь.")
        return cls(
            mode=mode,
            okx_key=os.environ.get("OKX_API_KEY", ""),
            okx_secret=os.environ.get("OKX_API_SECRET", ""),
            okx_passphrase=os.environ.get("OKX_API_PASSPHRASE", ""),
            tg_token=os.environ.get("TELEGRAM_TOKEN", ""),
            tg_chat_id=os.environ.get("TELEGRAM_CHAT_ID", ""),
            paper_start_usdc=float(os.environ.get("PAPER_START_USDC", "4400")),
        )
