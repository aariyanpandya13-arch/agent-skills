"""Offline cost-aware simulated execution."""
from __future__ import annotations
import math
from typing import Mapping, Sequence
from .models import Candidate, ResearchError


def _simulate_costed(
    series: Mapping[str, Sequence[Mapping[str, object]]], candidate: Candidate,
    start: int, end: int, budget: float, risk_fraction: float,
    max_position_fraction: float, impact_rate: float, commission_rate: float,
) -> tuple[float, float]:
    """Run the existing next-open momentum/stop rules with adverse fills.

    Stops trigger on observed OHLC mid-prices, then sell at the stop/open less
    configured impact and commission. Remaining holdings are liquidated at the
    final close with the same sell costs. Returns net return and total modeled
    cost in GBP; no external data or execution is used.
    """
    cash = budget
    symbol: str | None = None
    quantity = stop_price = 0.0
    total_cost = 0.0
    blocked_next: str | None = None
    first_symbol = next(iter(series))

    def sell(mid: float, qty: float) -> None:
        nonlocal cash, total_cost
        impact = qty * mid * impact_rate
        commission = qty * mid * commission_rate
        cash += qty * mid - impact - commission
        total_cost += impact + commission

    def buy(mid: float, qty: float) -> None:
        nonlocal cash, total_cost
        impact = qty * mid * impact_rate
        commission = qty * mid * commission_rate
        cash -= qty * mid + impact + commission
        total_cost += impact + commission

    def leader(asof: int) -> str | None:
        if asof < candidate.lookback:
            return None
        ranked: list[tuple[float, str]] = []
        for asset, bars in series.items():
            beginning = float(bars[asof - candidate.lookback]["close"])
            finish = float(bars[asof]["close"])
            ranked.append((-(finish / beginning - 1.0), asset))
        ranked.sort()
        return ranked[0][1] if ranked and -ranked[0][0] > 0 else None

    for i in range(start, end + 1):
        target = leader(i - 1)
        blocked_current = blocked_next
        blocked_next = None

        # Existing stop-gap behavior: exit at this day's open and do not
        # immediately re-enter the same stopped symbol on stale signal data.
        if symbol is not None and float(series[symbol][i]["open"]) <= stop_price:
            stopped = symbol
            sell(float(series[stopped][i]["open"]), quantity)
            blocked_current = stopped
            symbol = None
            quantity = stop_price = 0.0
        if target == blocked_current:
            target = None

        if symbol != target:
            if symbol is not None:
                sell(float(series[symbol][i]["open"]), quantity)
                symbol = None
                quantity = stop_price = 0.0
            if target is not None:
                mid = float(series[target][i]["open"])
                per_share = mid * (1.0 + impact_rate + commission_rate)
                risk_cash = cash * risk_fraction
                position_cash = min(cash * max_position_fraction, budget)
                # Bound the planned loss at the modeled stop, including both
                # entry and exit costs. A gap through the stop can still lose
                # more than this amount.
                planned_stop = mid * (1.0 - candidate.stop_fraction)
                stop_proceeds = planned_stop * (1.0 - impact_rate - commission_rate)
                risk_per_share = per_share - stop_proceeds
                if not math.isfinite(risk_per_share) or risk_per_share <= 0.0:
                    raise ResearchError("simulation produced invalid per-share stop risk")
                quantity = min(risk_cash / risk_per_share,
                               position_cash / per_share, cash / per_share)
                if quantity > 0.0:
                    symbol = target
                    stop_price = planned_stop
                    buy(mid, quantity)

        # Daily OHLC cannot establish the intraday order of high and low; use
        # low only for stop triggering, without fabricating a better fill.
        if symbol is not None and float(series[symbol][i]["low"]) <= stop_price:
            stopped = symbol
            sell(stop_price, quantity)
            symbol = None
            quantity = stop_price = 0.0
            blocked_next = stopped

    if symbol is not None:
        sell(float(series[symbol][end]["close"]), quantity)
    final_equity = cash
    if not math.isfinite(final_equity) or final_equity < 0:
        raise ResearchError("simulation produced invalid ending equity")
    result = final_equity / budget - 1.0
    if not math.isfinite(result) or not math.isfinite(total_cost):
        raise ResearchError("simulation produced non-finite results")
    return result, total_cost
