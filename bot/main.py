"""Запуск: python -m bot.main"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import ROOT, Secrets, load_config, load_dotenv
from .engine import Engine
from .exchange import OkxExchange, PaperExchange, make_ccxt
from .news import NewsWatcher
from .notifier import Notifier
from .state import State

TICK_SECONDS = 300


def build():
    load_dotenv()
    cfg = load_config()
    sec = Secrets.from_env()
    state = State(ROOT / "data" / sec.mode)
    prefix = {"paper": "[ТЕСТ] ", "readonly": "[ЛИШЕ ПЕРЕГЛЯД] ", "live": ""}[sec.mode]
    notifier = Notifier(sec.tg_token, sec.tg_chat_id, prefix)
    slip = cfg["order"]["slippage"]
    if sec.mode == "paper":
        ex = PaperExchange(make_ccxt(), sec.paper_start_usdc, cfg["quote"], slip,
                           wallet=state.d.setdefault("paper_wallet", None))
        state["paper_wallet"] = ex.wallet  # віртуальний гаманець зберігається разом зі станом
    else:
        if not sec.okx_key:
            raise SystemExit("Немає OKX_API_KEY у .env")
        ex = OkxExchange(make_ccxt(sec.okx_key, sec.okx_secret, sec.okx_passphrase),
                         cfg["quote"], slip, readonly=(sec.mode == "readonly"))
    news = NewsWatcher(cfg["news"], state, notifier)
    return cfg, sec, state, Engine(cfg, state, ex, notifier, sec.mode, news)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg, sec, state, engine = build()
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(tz)
    if state["last_summary"] is None:  # перший запуск
        state["last_summary"] = now.strftime("%Y-%m")
        engine.n.send("👋 Бот запущено в режимі " + sec.mode + ".\n" +
                      ("Це тестовий режим: віртуальні гроші, справжні ціни.\n" if sec.mode == "paper" else "") +
                      "/help — команди.")
    last_tick, last_err = 0.0, 0.0
    while True:
        now = datetime.now(tz)
        if time.time() - last_tick >= TICK_SECONDS:
            last_tick = time.time()
            try:
                engine.tick(now)
            except Exception as e:
                logging.exception("tick failed")
                if time.time() - last_err > 3600:
                    last_err = time.time()
                    engine.n.send(f"⚠️ Помилка бота: {e}. Спробую знову за 5 хвилин.")
        for text in engine.n.poll(timeout=25):
            try:
                engine.handle_command(text, datetime.now(tz))
            except Exception as e:
                logging.exception("command failed")
                engine.n.send(f"Не вдалося виконати команду: {e}")
        if not engine.n.enabled:
            time.sleep(5)


if __name__ == "__main__":
    main()
