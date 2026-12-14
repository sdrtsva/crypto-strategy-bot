"""Запуск: python -m bot.main"""
from __future__ import annotations

import logging
import os
import time
from logging.handlers import RotatingFileHandler
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import report
from .compare import CachedClient, Comparison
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
    public = CachedClient(make_ccxt())
    if sec.mode == "paper":
        ex = PaperExchange(public, sec.paper_start_usdc, cfg["quote"], slip,
                           wallet=state.d.get("paper_wallet"), orders=state.d.get("paper_orders"))
        # віртуальний гаманець і ордери зберігаються разом зі станом
        state["paper_wallet"], state["paper_orders"] = ex.wallet, ex.orders
    else:
        if not sec.okx_key:
            raise SystemExit("Немає OKX_API_KEY у .env")
        ex = OkxExchange(make_ccxt(sec.okx_key, sec.okx_secret, sec.okx_passphrase),
                         cfg["quote"], slip, readonly=(sec.mode == "readonly"))
    news = NewsWatcher(cfg["news"], state, notifier)
    compare = None
    if cfg.get("compare", {}).get("enabled", True):
        today = datetime.now(ZoneInfo(cfg["timezone"])).date().isoformat()
        compare = Comparison(cfg, public, ROOT / "data" / "compare", sec.paper_start_usdc, today)
    return cfg, sec, state, Engine(cfg, state, ex, notifier, sec.mode, news), compare


def send_report(engine, compare, now):
    last = engine.st.d.get("last_report_time")
    since = datetime.fromisoformat(last) if last else now - timedelta(days=1)
    engine.n.send(report.morning(engine, compare, ROOT, since))
    engine.st["last_report_time"] = now.isoformat()
    engine.st.save()


def main():
    handlers = [logging.StreamHandler()]
    if os.environ.get("BOT_LOG_FILE"):
        handlers = [RotatingFileHandler(os.environ["BOT_LOG_FILE"], maxBytes=5_000_000, backupCount=3,
                                        encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg, sec, state, engine, compare = build()
    report_hour = cfg.get("report_hour", 9)
    tz = ZoneInfo(cfg["timezone"])
    now = datetime.now(tz)
    if state["last_summary"] is None:  # перший запуск
        state["last_summary"] = now.strftime("%Y-%m")
        engine.n.send("👋 Бот запущено в режимі " + sec.mode + ".\n" +
                      ("Це тестовий режим: віртуальні гроші, справжні ціни.\n" if sec.mode == "paper" else "") +
                      "/help — команди.")
    last_tick, fails, alerted = 0.0, 0, False
    while True:
        now = datetime.now(tz)
        if time.time() - last_tick >= TICK_SECONDS:
            last_tick = time.time()
            try:
                engine.tick(now)
                if compare:
                    compare.tick(now)
                if now.hour >= report_hour and state.d.get("last_report") != now.date().isoformat():
                    state["last_report"] = now.date().isoformat()
                    send_report(engine, compare, now)
                if alerted:
                    engine.n.send("✅ Зв'язок відновився, бот знову працює.")
                fails, alerted = 0, False
            except Exception as e:
                logging.exception("tick failed")
                fails += 1
                # Короткі збої (сон ноутбука, Wi-Fi) не турбують: пишемо, лише якщо бот
                # не може працювати понад годину поспіль, і лише один раз.
                if fails >= 12 and not alerted:
                    alerted = True
                    engine.n.send("⚠️ Бот уже годину не може зв'язатися з біржею або інтернетом "
                                  f"({type(e).__name__}). Ордери на біржі діють і без нього. "
                                  "Напишу, коли зв'язок відновиться.")
        for text in engine.n.poll(timeout=25):
            try:
                cmd = text.split()[0].lower().split("@")[0] if text.split() else ""
                if cmd == "/report":
                    if not engine.prices:
                        engine.prices = engine.ex.prices(engine.coins)
                    send_report(engine, compare, datetime.now(tz))
                    continue
                engine.handle_command(text, datetime.now(tz))
            except Exception as e:
                logging.exception("command failed")
                engine.n.send(f"Не вдалося виконати команду: {e}")
        if not engine.n.enabled:
            time.sleep(5)


def week():
    """python -m bot.main week — тижневий підсумок у консоль (для звіту)."""
    load_dotenv()
    cfg, sec, state, engine, compare = build()
    now = datetime.now(ZoneInfo(cfg["timezone"]))
    engine.prices = engine.ex.prices(engine.coins)
    print(report.week_summary(engine, now))
    if compare:
        compare.tick(now)
        print()
        print(compare.table())


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "week":
        week()
        raise SystemExit
    main()
