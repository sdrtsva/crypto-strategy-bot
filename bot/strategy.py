"""Чисті правила стратегії: без мережі і без біржі, тому їх легко перевірити тестами."""
from __future__ import annotations

from datetime import date


def split_by_targets(usd: float, targets: dict[str, float]) -> dict[str, float]:
    return {c: usd * w for c, w in targets.items()}


def due_tranches(tranches: list[dict], done: dict, btc_price: float) -> list[dict]:
    """Транші, чий рівень досягнуто і які ще не куплено (від верхнього до нижнього)."""
    out = []
    for t in tranches:
        if t["name"] in done:
            continue
        lvl = t.get("btc_at_or_below")
        if lvl is None or btc_price <= lvl:
            out.append(t)
    return out


def accelerator_triggered(btc_closes: list[float], above: float, days: int) -> bool:
    return len(btc_closes) >= days and all(c > above for c in btc_closes[-days:])


def dca_amount(remaining_budget: float, weeks_left: int) -> float:
    if weeks_left <= 0 or remaining_budget <= 0:
        return 0.0
    return remaining_budget / weeks_left


def pump_after_flat(closes: list[float], flat_days: int, flat_range: float,
                    pump_days: int, pump_rise: float) -> bool:
    """30 днів у межах 15%, потім +30% за 7 днів. closes — від старих до нових."""
    if len(closes) < flat_days + pump_days:
        return False
    flat = closes[-(flat_days + pump_days):-pump_days]
    lo, hi = min(flat), max(flat)
    if (hi - lo) / lo > flat_range:
        return False
    base = flat[-1]
    return max(closes[-pump_days:]) >= base * (1 + pump_rise)


def split_core(balances: dict[str, float], sat_qty: dict[str, float]) -> tuple[dict, dict]:
    """Ядро = фактичний баланс мінус супутник (супутник не може бути більшим за баланс)."""
    core, sat = {}, {}
    for c, q in balances.items():
        s = min(sat_qty.get(c, 0.0), q)
        sat[c] = s
        core[c] = q - s
    return core, sat


def weights(values: dict[str, float]) -> dict[str, float]:
    total = sum(values.values())
    return {c: (v / total if total > 0 else 0.0) for c, v in values.items()}


def out_of_band(core_values: dict[str, float], bands: dict[str, list]) -> list[str]:
    w = weights(core_values)
    return [c for c, (lo, hi) in bands.items() if not lo <= w.get(c, 0.0) <= hi]


def rebalance_plan(core_values: dict[str, float], targets: dict[str, float],
                   min_trade: float) -> dict[str, float]:
    """Скільки USD купити (+) або продати (−) кожної монети, щоб повернути ядро до цілі."""
    total = sum(core_values.values())
    plan = {}
    for c, w in targets.items():
        diff = total * w - core_values.get(c, 0.0)
        if abs(diff) >= min_trade:
            plan[c] = diff
    return plan


def most_underweight(values: dict[str, float], targets: dict[str, float]) -> str:
    """Монета з найменшим відношенням фактичної частки до цільової."""
    w = weights(values)
    return min(targets, key=lambda c: w.get(c, 0.0) / targets[c])


def next_weekly(start: date, today: date) -> bool:
    """Чи сьогодні день тижневої покупки (кожні 7 днів від start)."""
    return today >= start and (today - start).days % 7 == 0
