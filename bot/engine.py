"""Мозок бота: щокілька хвилин дивиться на ціни й баланс і виконує правила стратегії."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from . import strategy as S
from .exchange import Fill
from .resting import Resting

log = logging.getLogger("engine")

COOLING_HOURS = 72
HELP = (
    "Команди:\n"
    "/status — портфель зараз\n"
    "/plan — що бот зробить далі\n"
    "/export — файл з усіма операціями\n"
    "/requests — ваші запити, що чекають 72 години\n"
    "\nЗміни поза планом (виконуються не раніше ніж через 72 години і після повторного «так»):\n"
    "/buy BTC 100 — купити монету на $100\n"
    "/sell ETH 50 — продати монету на $50\n"
    "/pause, /resume — зупинити або відновити автоматичні покупки\n"
    "/request <текст> — будь-яка інша зміна правил\n"
    "/confirm N, /cancel N — підтвердити або скасувати запит N"
)


def usd(x: float) -> str:
    return f"${x:,.0f}".replace(",", " ")


class Engine:
    def __init__(self, cfg, state, ex, notifier, mode: str, news=None):
        self.cfg, self.st, self.ex, self.n, self.mode, self.news = cfg, state, ex, notifier, mode, news
        self.coins = list(cfg["targets"])
        self.quote = cfg["quote"]
        self.prices: dict[str, float] = {}
        self.resting = Resting(self) if cfg.get("resting_orders") else None

    # ---------------- допоміжне ----------------
    def _reset_day(self, today: date):
        if self.st["buys_today"]["date"] != today.isoformat():
            self.st["buys_today"] = {"date": today.isoformat(), "usd": 0.0}

    def cap_left(self) -> float:
        return max(0.0, self.cfg["max_buy_per_day"] - self.st["buys_today"]["usd"])

    def crypto_left(self) -> float:
        return max(0.0, self.cfg["crypto_budget"] - self.st["crypto_spent"])

    def reserve_left(self) -> float:
        return max(0.0, self.cfg["reserve_budget"] - self.st["reserve_spent"])

    def accumulation_complete(self) -> bool:
        return self.crypto_left() < 1.0

    def coin_balances(self, bal=None) -> dict[str, float]:
        bal = bal if bal is not None else self.ex.balances()
        return {c: bal.get(c, 0.0) for c in self.coins}

    def _record(self, f: Fill, reason: str, now: datetime, core_share: float | None = None):
        cs = self.cfg["core_share"] if core_share is None else core_share
        if f.side == "buy":
            self.st["sat_qty"][f.coin] = self.st["sat_qty"].get(f.coin, 0.0) + f.qty * (1 - cs)
            self.st["core_qty"][f.coin] = self.st["core_qty"].get(f.coin, 0.0) + f.qty * cs
        else:
            core = self.st["core_qty"].get(f.coin, 0.0)
            from_core = min(core, f.qty)
            self.st["core_qty"][f.coin] = core - from_core
            if f.qty > from_core:  # лише ручний продаж після 72 годин може зачепити супутник
                self.st["sat_qty"][f.coin] = max(0.0, self.st["sat_qty"].get(f.coin, 0.0) - (f.qty - from_core))
        self.st.log_trade({"time": now.isoformat(timespec="seconds"), "mode": self.mode, "side": f.side,
                           "coin": f.coin, "qty": f"{f.qty:.8f}", "price": f"{f.price:.6f}",
                           "usd": f"{f.usd:.2f}", "fee": f"{f.fee:.8f}", "fee_ccy": f.fee_ccy,
                           "reason": reason})

    def buy_split(self, amount: float, reason: str, now: datetime) -> tuple[float, list[str]]:
        spent, lines = 0.0, []
        for coin, part in S.split_by_targets(amount, self.cfg["targets"]).items():
            if part < 1:
                continue
            f = self.ex.buy(coin, part)
            if f:
                self._record(f, reason, now)
                spent += f.usd
                lines.append(f"{coin}: {f.qty:.6f} за {usd(f.usd)} (ціна {f.price:,.2f})")
        self.st["buys_today"]["usd"] += spent
        return spent, lines

    def spendable_usdc(self, bal) -> float:
        """USDC, які можна витратити на криптотранші, не чіпаючи резерв."""
        return max(0.0, bal.get(self.quote, 0.0) - self.reserve_left())

    # ---------------- головний цикл ----------------
    def tick(self, now: datetime) -> None:
        today = now.date()
        self._reset_day(today)
        self.prices = self.ex.prices(self.coins)
        if self.st["paused"]:
            if self.resting and self.st["resting"]:
                self.resting.cancel_all(now)
        else:
            self.step_tranches(now)
            if self.resting:
                self.resting.step(now)
            self.step_dca(now)
            if not self.resting:
                self.step_reserve(now)
            self.step_topup(now)
        if self.st["last_daily"] != today.isoformat():
            self.step_daily(now)
            self.st["last_daily"] = today.isoformat()
        if self.news and now.minute < 10:           # термінові новини — щогодини
            self.news.check_urgent()
        if self.news and now.hour >= self.cfg["news"].get("digest_hour", 9) \
                and self.st["last_digest"] != today.isoformat():
            self.st["last_digest"] = today.isoformat()
            self.news.digest()
        month = today.strftime("%Y-%m")
        if today.day >= self.cfg["rebalance"]["day_of_month"]:
            if self.accumulation_complete() and self.st["last_rebalance"] != month:
                self.st["last_rebalance"] = month
                self.step_rebalance(now)
            if self.st["last_summary"] != month:
                self.st["last_summary"] = month
                self.n.send("🗓 Місячний підсумок\n" + self.status_text())
        self.step_requests(now)
        try:
            self.ex.park_idle(self.cfg.get("earn", {}))
        except Exception as e:
            log.warning("park_idle: %s", e)
        self.st.save()

    # ---------------- транші ----------------
    def step_tranches(self, now):
        if self.accumulation_complete():
            return
        btc = self.prices["BTC"]
        for t in S.due_tranches(self.cfg["tranches"], self.st["tranches_done"], btc):
            if self.resting and t.get("btc_at_or_below") is not None:
                continue  # рівні обслуговують ордери на біржі
            amount = min(t["amount"], self.crypto_left())
            if amount < 1:
                self.st["tranches_done"][t["name"]] = now.date().isoformat()
                continue
            bal = self.ex.balances()
            if self.spendable_usdc(bal) < amount * 0.98:
                self._waiting_for_deposit(now, amount)
                return
            if self.cap_left() < amount * 0.98:
                return  # ліміт на день: решта завтра
            amount = min(amount, self.spendable_usdc(bal))
            spent, lines = self.buy_split(amount, t["name"], now)
            self.st["crypto_spent"] += spent
            self.st["tranches_done"][t["name"]] = now.date().isoformat()
            lvl = t.get("btc_at_or_below")
            why = "одразу після поповнення" if lvl is None else f"BTC {btc:,.0f} ≤ {lvl:,.0f}"
            self.n.send(f"✅ {t['name']} куплено ({why}).\n" + "\n".join(lines) +
                        f"\nЛишилось на закупівлю: {usd(self.crypto_left())}")
            self._check_complete(now)
            return  # не більше одного траншу на день

    def _waiting_for_deposit(self, now, amount):
        key = f"wait-{now.date().isoformat()}"
        if key not in self.st["reminders_sent"]:
            self.st["reminders_sent"].append(key)
            self.n.send(f"⏳ Пора купувати ({usd(amount)}), але на OKX недостатньо USDC "
                        f"(резерв {usd(self.reserve_left())} не чіпаю). Чекаю на поповнення.")

    def _check_complete(self, now):
        if self.accumulation_complete() and self.st["dca"]["mode"] != "done":
            self.st["dca"]["mode"] = "done"
            if self.resting:
                self.resting.cancel_all(now, "t")
            self.st["last_rebalance"] = now.strftime("%Y-%m")  # перший ребаланс — з наступного місяця
            for t in self.cfg["tranches"]:
                self.st["tranches_done"].setdefault(t["name"], now.date().isoformat())
            self.n.send("🎯 Закупівлю завершено. Далі: щомісячна перевірка коридорів 1-го числа. "
                        "Супутник (30% кожної монети) не продається ніколи.")

    # ---------------- запасний графік і прискорювач ----------------
    def step_dca(self, now):
        if self.accumulation_complete():
            return
        today = now.date()
        dca = self.st["dca"]
        acc = self.cfg["accelerator"]
        if dca["mode"] in ("none", "fallback") and self.st["accel_streak_checked"] != today.isoformat():
            self.st["accel_streak_checked"] = today.isoformat()
            closes = self.ex.daily_closes("BTC", acc["days"])
            if S.accelerator_triggered(closes, acc["btc_close_above"], acc["days"]):
                weeks = acc["weeks"] if dca["mode"] == "none" else min(acc["weeks"], dca["weeks_left"])
                self.st["dca"] = dca = {"mode": "accelerated", "weeks_left": weeks, "next_date": today.isoformat()}
                self.n.send(f"🚀 BTC {acc['days']} дні поспіль закривається вище {usd(acc['btc_close_above'])}. "
                            f"Залишок {usd(self.crypto_left())} докуплю за {weeks} тижнів.")
        fb = self.cfg["fallback_dca"]
        start = date.fromisoformat(fb["start"])
        if dca["mode"] == "none" and today >= start:
            self.st["dca"] = dca = {"mode": "fallback", "weeks_left": fb["weeks"], "next_date": today.isoformat()}
            self.n.send(f"📅 Дна поки немає. Стартує запасний графік: щотижня {fb['weeks']} тижнів, "
                        f"залишок {usd(self.crypto_left())}.")
        if dca["mode"] in ("fallback", "accelerated") and dca["next_date"] and \
                today >= date.fromisoformat(dca["next_date"]) and dca["weeks_left"] > 0:
            if self.resting:
                self.resting.cancel_all(now, "t")  # звільнити USDC; ордери перевиставляться
            amount = S.dca_amount(self.crypto_left(), dca["weeks_left"])
            bal = self.ex.balances()
            amount = min(amount, self.spendable_usdc(bal), self.cap_left())
            if amount < 5:
                self._waiting_for_deposit(now, S.dca_amount(self.crypto_left(), dca["weeks_left"]))
                return
            spent, lines = self.buy_split(amount, f"Щотижнева покупка ({dca['mode']})", now)
            self.st["crypto_spent"] += spent
            dca["weeks_left"] -= 1
            dca["next_date"] = (today + timedelta(days=7)).isoformat()
            self.n.send(f"🛒 Щотижнева покупка на {usd(spent)}.\n" + "\n".join(lines) +
                        f"\nЛишилось тижнів: {dca['weeks_left']}, суми: {usd(self.crypto_left())}")
            self._check_complete(now)

    # ---------------- резерв ----------------
    def step_reserve(self, now):
        btc = self.prices["BTC"]
        for t in S.due_tranches(self.cfg["reserve_tranches"], self.st["reserve_done"], btc):
            amount = min(t["amount"], self.reserve_left())
            usdc = self.ex.balances().get(self.quote, 0.0)
            amount = min(amount, usdc)
            if amount < 5 or self.cap_left() < amount * 0.98:
                return
            spent, lines = self.buy_split(amount, t["name"], now)
            self.st["reserve_spent"] += spent
            self.st["reserve_done"][t["name"]] = now.date().isoformat()
            self.n.send(f"🛟 {t['name']}: BTC {btc:,.0f} ≤ {t['btc_at_or_below']:,.0f}. Куплено на {usd(spent)}.\n"
                        + "\n".join(lines) + f"\nРезерву лишилось: {usd(self.reserve_left())}")
            return

    # ---------------- поповнення ----------------
    def step_topup(self, now):
        bal = self.ex.balances()
        extra = bal.get(self.quote, 0.0) - self.crypto_left() - self.reserve_left()
        if extra < self.cfg["topup_min_usd"]:
            return
        amount = min(extra, self.cap_left())
        if amount < self.cfg["topup_min_usd"]:
            return
        values = {c: q * self.prices[c] for c, q in self.coin_balances(bal).items()}
        coin = S.most_underweight(values, self.cfg["targets"])
        f = self.ex.buy(coin, amount)
        if not f:
            return
        self._record(f, "Поповнення", now)
        self.st["buys_today"]["usd"] += f.usd
        self.st["topup_total"] += f.usd
        self.n.send(f"➕ Нове поповнення: {usd(f.usd)} → {coin} (його найменше відносно цілі). "
                    f"{f.qty:.6f} {coin} за ціною {f.price:,.2f}.")

    # ---------------- ребаланс ----------------
    def step_rebalance(self, now):
        bal = self.coin_balances()
        core, _ = S.split_core(bal, self.st["sat_qty"])
        values = {c: core[c] * self.prices[c] for c in self.coins}
        oob = S.out_of_band(values, self.cfg["bands"])
        w = S.weights(values)
        shares = ", ".join(f"{c} {w[c]:.0%}" for c in self.coins)
        if not oob:
            self.n.send(f"⚖️ Ребаланс не потрібен: частки ядра в межах коридорів ({shares}).")
            return
        plan = S.rebalance_plan(values, self.cfg["targets"], self.cfg["rebalance"]["min_trade_usd"])
        lines, proceeds = [], 0.0
        for c, d in plan.items():
            if d < 0:
                qty = min(-d / self.prices[c], core[c])
                f = self.ex.sell(c, qty)
                if f:
                    self._record(f, "Ребаланс", now)
                    proceeds += f.usd
                    lines.append(f"продано {f.qty:.6f} {c} на {usd(f.usd)}")
        buys = {c: d for c, d in plan.items() if d > 0}
        need = sum(buys.values())
        scale = min(1.0, proceeds * 0.995 / need) if need else 0
        for c, d in buys.items():
            f = self.ex.buy(c, d * scale)
            if f:
                self._record(f, "Ребаланс", now, core_share=1.0)  # докупка йде лише в ядро
                lines.append(f"куплено {f.qty:.6f} {c} на {usd(f.usd)}")
        self.n.send(f"⚖️ Ребаланс: {', '.join(oob)} вийшли за коридор ({shares}).\n" + "\n".join(lines))

    # ---------------- щоденні перевірки ----------------
    def step_daily(self, now):
        pc = self.cfg["pump_alert"]
        for c in pc["coins"]:
            try:
                closes = self.ex.daily_closes(c, pc["flat_days"] + pc["pump_days"])
            except Exception as e:
                log.warning("closes %s: %s", c, e)
                continue
            last = self.st["pump_alerted"].get(c)
            recent = last and (now.date() - date.fromisoformat(last)).days < 14
            if not recent and S.pump_after_flat(closes, pc["flat_days"], pc["flat_range"],
                                                pc["pump_days"], pc["pump_rise"]):
                self.st["pump_alerted"][c] = now.date().isoformat()
                self.n.send(f"📈 {c}: після {pc['flat_days']} днів затишшя виріс на {pc['pump_rise']:.0%}+ "
                            f"за {pc['pump_days']} днів. Це лише сповіщення: бот нічого не продає. "
                            "Якщо хочете щось змінити — /sell з затримкою 72 години.")
        total = self.total_value()
        self.st["peak_value"] = max(self.st["peak_value"], total)
        peak = self.st["peak_value"]
        if peak > 0 and total <= peak * (1 - self.cfg["drawdown_alert"]) and not self.st["drawdown_alerted"]:
            self.st["drawdown_alerted"] = True
            self.n.send(f"🧘 Портфель на {1 - total / peak:.0%} нижче за максимум ({usd(total)} проти {usd(peak)}). "
                        f"Це частина плану: бот нічого не продає. Резерву на нижчі рівні: {usd(self.reserve_left())}.")
        elif peak > 0 and total > peak * 0.75:
            self.st["drawdown_alerted"] = False
        self.step_reminders(now)

    def step_reminders(self, now):
        today = now.date()
        for r in self.cfg.get("reminders", []):
            if "date" in r:
                d = date.fromisoformat(str(r["date"]))
                key = str(r["date"])
            else:
                mm, dd = map(int, str(r["every_year"]).split("-"))
                d = date(today.year, mm, dd)
                key = f"{today.year}-{r['every_year']}"
            if r.get("only_if") == "fallback_pending" and \
                    (self.accumulation_complete() or self.st["dca"]["mode"] != "none"):
                continue
            if d <= today <= d + timedelta(days=7) and key not in self.st["reminders_sent"]:
                self.st["reminders_sent"].append(key)
                self.n.send("🔔 " + r["text"])
                if r.get("export_csv") and self.st.trades_path.exists():
                    self.n.send_file(self.st.trades_path, "Усі операції бота (CSV)")

    # ---------------- звіти ----------------
    def total_value(self, bal=None) -> float:
        bal = bal if bal is not None else self.ex.balances()
        return bal.get(self.quote, 0.0) + sum(bal.get(c, 0.0) * self.prices.get(c, 0.0) for c in self.coins)

    def status_text(self) -> str:
        bal = self.ex.balances()
        coins = self.coin_balances(bal)
        core, sat = S.split_core(coins, self.st["sat_qty"])
        values = {c: coins[c] * self.prices[c] for c in self.coins}
        crypto = sum(values.values())
        w = S.weights(values)
        lines = [f"Режим: {self.mode}" + (" (ПАУЗА)" if self.st["paused"] else ""),
                 f"Усього: {usd(self.total_value(bal))}  (крипта {usd(crypto)}, USDC {usd(bal.get(self.quote, 0))})"]
        for c in self.coins:
            lines.append(f"{c}: {coins[c]:.6f} ≈ {usd(values[c])} ({w[c]:.0%}, ціль {self.cfg['targets'][c]:.0%}); "
                         f"супутник {sat[c]:.6f}")
        invested = self.st["crypto_spent"] + self.st["reserve_spent"] + self.st["topup_total"]
        if invested > 0:
            lines.append(f"Вкладено в крипту: {usd(invested)}, зараз вона коштує {usd(crypto)} "
                         f"({crypto / invested - 1:+.1%})")
        lines.append(f"Лишилось на закупівлю: {usd(self.crypto_left())}; резерв: {usd(self.reserve_left())}")
        return "\n".join(lines)

    def plan_text(self) -> str:
        if self.accumulation_complete():
            out = ["Закупівлю завершено. Наступна перевірка коридорів: 1-го числа."]
        else:
            todo = [t for t in self.cfg["tranches"] if t["name"] not in self.st["tranches_done"]]
            out = ["Чекають на ціну BTC:"] + [f"• {t['name']}: BTC ≤ {usd(t['btc_at_or_below'])}"
                                             for t in todo if t.get("btc_at_or_below")]
            d = self.st["dca"]
            if d["mode"] in ("fallback", "accelerated"):
                out.append(f"Щотижневі покупки: ще {d['weeks_left']} тижнів, наступна {d['next_date']}")
            else:
                out.append(f"Якщо дна не буде: щотижневі покупки з {self.cfg['fallback_dca']['start']}")
        rtodo = [t for t in self.cfg["reserve_tranches"] if t["name"] not in self.st["reserve_done"]]
        out += [f"• {t['name']}: BTC ≤ {usd(t['btc_at_or_below'])}" for t in rtodo]
        out.append(f"BTC зараз: {usd(self.prices.get('BTC', 0))}")
        return "\n".join(out)

    # ---------------- команди і правило 72 годин ----------------
    def handle_command(self, text: str, now: datetime) -> None:
        parts = text.split()
        cmd = parts[0].lower().split("@")[0] if parts else ""
        if not self.prices:
            self.prices = self.ex.prices(self.coins)
        if cmd in ("/start", "/help"):
            self.n.send(HELP)
        elif cmd == "/status":
            self.n.send(self.status_text())
        elif cmd == "/plan":
            self.n.send(self.plan_text())
        elif cmd == "/export":
            if self.st.trades_path.exists():
                self.n.send_file(self.st.trades_path, "Усі операції бота (CSV)")
            else:
                self.n.send("Операцій ще не було.")
        elif cmd == "/requests":
            act = [r for r in self.st["requests"] if r["status"] in ("pending", "asked")]
            self.n.send("\n".join(f"#{r['id']}: {r['text']} — після {r['due'][:16]}" for r in act)
                        or "Запитів немає.")
        elif cmd in ("/buy", "/sell"):
            try:
                coin, amount = parts[1].upper(), float(parts[2])
                assert coin in self.coins and amount > 0
            except Exception:
                self.n.send(f"Формат: {cmd} BTC 100 (монета з {', '.join(self.coins)}, сума в $)")
                return
            self._new_request(now, f"{cmd[1:]} {coin} {amount:g}", {"action": cmd[1:], "coin": coin, "usd": amount})
        elif cmd in ("/pause", "/resume"):
            self._new_request(now, cmd[1:], {"action": cmd[1:]})
        elif cmd == "/request":
            body = text.partition(" ")[2].strip()
            if not body:
                self.n.send("Напишіть, що саме змінити і чому: /request <текст>")
                return
            self._new_request(now, body, {"action": "note"})
        elif cmd in ("/confirm", "/cancel"):
            self._resolve(cmd, parts, now)
        else:
            self.n.send("Не зрозумів команду. /help — список команд.")

    def _new_request(self, now, text, payload):
        rid = self.st["next_request_id"]
        self.st["next_request_id"] = rid + 1
        due = now + timedelta(hours=COOLING_HOURS)
        self.st["requests"].append({"id": rid, "text": text, "payload": payload, "status": "pending",
                                    "created": now.isoformat(), "due": due.isoformat()})
        self.n.send(f"📝 Запит #{rid} записано: «{text}».\nПравило 72 годин: я перепитаю {due:%d.%m о %H:%M}. "
                    f"Скасувати будь-коли: /cancel {rid}")
        self.st.save()

    def step_requests(self, now):
        for r in self.st["requests"]:
            if r["status"] == "pending" and now >= datetime.fromisoformat(r["due"]):
                r["status"] = "asked"
                self.n.send(f"⏰ Минуло 72 години. Ви досі хочете: «{r['text']}»?\n"
                            f"Так: /confirm {r['id']}   Ні: /cancel {r['id']}")

    def _resolve(self, cmd, parts, now):
        try:
            rid = int(parts[1].lstrip("#"))
            r = next(x for x in self.st["requests"] if x["id"] == rid)
        except Exception:
            self.n.send("Вкажіть номер запиту, напр. /confirm 3")
            return
        if r["status"] in ("done", "cancelled"):
            self.n.send(f"Запит #{rid} уже закрито.")
            return
        if cmd == "/cancel":
            r["status"] = "cancelled"
            self.n.send(f"Запит #{rid} скасовано. Стратегія без змін.")
            self.st.save()
            return
        if r["status"] != "asked":
            self.n.send(f"Ще рано: запит #{rid} можна підтвердити після {r['due'][:16]}.")
            return
        r["status"] = "done"
        p = r["payload"]
        if p["action"] == "buy":
            f = self.ex.buy(p["coin"], p["usd"])
            if f:
                self._record(f, f"Ручна покупка #{rid}", now)
            self.n.send(f"Виконано: куплено {f.qty:.6f} {p['coin']} на {usd(f.usd)}." if f else "Покупка не вдалася.")
        elif p["action"] == "sell":
            qty = p["usd"] / self.prices[p["coin"]]
            f = self.ex.sell(p["coin"], qty)
            if f:
                self._record(f, f"Ручний продаж #{rid}", now)
            self.n.send(f"Виконано: продано {f.qty:.6f} {p['coin']} на {usd(f.usd)}." if f else "Продаж не вдався.")
        elif p["action"] in ("pause", "resume"):
            self.st["paused"] = p["action"] == "pause"
            self.n.send("Автоматичні покупки на паузі." if self.st["paused"] else "Автоматичні покупки відновлено.")
        else:
            self.n.send(f"Підтверджено: «{r['text']}». Перешліть це Claude в проєкті «Крипта», "
                        "і він змінить правила в коді.")
        self.st.save()
