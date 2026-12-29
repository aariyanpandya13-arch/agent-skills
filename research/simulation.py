"""Deterministic, offline next-open strategy simulation."""
from __future__ import annotations
import math
from typing import Mapping, Sequence
from .models import Candidate, ResearchError
from .validation import _validate_candidate


def _leader(series: Mapping[str, Sequence[Mapping[str, object]]], asof: int,
            lookback: int) -> str | None:
    """Strongest positive trailing close return using only closes through asof."""
    if asof < lookback:
        return None
    ranked = []
    for symbol, bars in series.items():
        start = float(bars[asof - lookback]["close"])
        finish = float(bars[asof]["close"])
        relative_price = finish / start
        if not math.isfinite(relative_price) or relative_price <= 0.0:
            raise ResearchError("momentum calculation produced an invalid relative price")
        ranked.append((-(relative_price - 1.0), symbol))
    ranked.sort()  # deterministic lexical tie-break
    return ranked[0][1] if ranked and -ranked[0][0] > 0 else None


def _simulate(
    series: Mapping[str, Sequence[Mapping[str, object]]], candidate: Candidate,
    start: int, end: int, budget: float, risk_fraction: float,
    max_position_fraction: float,
) -> dict[str, object]:
    """Simulate one long-only position, using next-open fills and close marks.

    ``start`` and ``end`` are inclusive execution/valuation bar indexes. A
    signal for bar i uses data only through i-1, then trades at i's open. A
    stop exit bars that symbol from re-entry at the following open. Open
    positions are marked at the final close rather than fabricated into cash.
    """
    _validate_candidate(candidate)
    if (isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int)
            or not isinstance(end, int) or start <= candidate.lookback or end <= start):
        raise ResearchError("insufficient history or interval for candidate simulation")
    if not math.isfinite(budget) or budget <= 0:
        raise ResearchError("budget must be finite and positive")
    if not math.isfinite(risk_fraction) or not 0 < risk_fraction <= 0.02:
        raise ResearchError("risk_fraction must be in (0, 0.02]")
    if not math.isfinite(max_position_fraction) or not 0 < max_position_fraction <= 1:
        raise ResearchError("max_position_fraction must be in (0, 1]")
    if any(end >= len(bars) for bars in series.values()):
        raise ResearchError("simulation end is outside the supplied data")

    cash = float(budget)
    symbol: str | None = None
    quantity = 0.0
    entry_price = 0.0
    stop_price = 0.0
    max_exposure = 0.0
    max_position_value = 0.0
    max_planned_risk = 0.0
    entries: list[tuple[str, str, float]] = []
    exits: list[tuple[str, str, float, str]] = []
    final_equity = float(budget)
    blocked_next: str | None = None
    first_symbol = next(iter(series))

    for i in range(start, end + 1):
        day = str(series[first_symbol][i]["date"])
        target = _leader(series, i - 1, candidate.lookback)
        blocked_current = blocked_next
        blocked_next = None

        def mark_position(mark_price: float) -> None:
            nonlocal max_exposure, max_position_value
            value = quantity * mark_price
            equity = cash + value
            max_position_value = max(max_position_value, value)
            max_exposure = max(max_exposure, value / max(equity, 1e-15))

        # If a gap stop executes at the open, count the held position at its
        # actual exit mark before converting it to cash; no later bar prices
        # are attributed to a position already stopped out.
        if symbol is not None and float(series[symbol][i]["open"]) <= stop_price:
            stopped_symbol = symbol
            fill = float(series[stopped_symbol][i]["open"])
            mark_position(fill)
            cash += quantity * fill
            exits.append((day, stopped_symbol, fill, "stop_gap"))
            # Suppress the stale prior-close target at this same open.
            blocked_current = stopped_symbol
            symbol = None
            quantity = entry_price = stop_price = 0.0

        if target == blocked_current:
            target = None

        # Signal changes are acted on at this open. Record the old position's
        # mark before exit and the new position's marks even if it stops today.
        if symbol != target:
            if symbol is not None:
                fill = float(series[symbol][i]["open"])
                mark_position(fill)
                cash += quantity * fill
                exits.append((day, symbol, fill, "signal"))
                symbol = None
                quantity = entry_price = stop_price = 0.0
            if target is not None:
                fill = float(series[target][i]["open"])
                stop_distance = fill * candidate.stop_fraction
                stop_price = fill * (1.0 - candidate.stop_fraction)
                if (not math.isfinite(stop_distance) or stop_distance <= 0.0
                        or not math.isfinite(stop_price) or not 0.0 < stop_price < fill):
                    raise ResearchError("candidate stop is not representable at execution price")
                equity_at_entry = cash
                risk_cash = equity_at_entry * risk_fraction
                max_value = min(equity_at_entry * max_position_fraction, budget)
                quantity = min(risk_cash / stop_distance, max_value / fill)
                quantity = max(0.0, quantity)
                if quantity > 0.0:
                    symbol = target
                    entry_price = fill
                    stop_price = entry_price * (1.0 - candidate.stop_fraction)
                    cash -= quantity * fill
                    entries.append((day, symbol, fill))
                    max_planned_risk = max(max_planned_risk,
                                           quantity * (entry_price - stop_price) /
                                           max(equity_at_entry, 1e-15))

        # Track open and intraday high marks before checking the stop so a
        # position entered and stopped within this bar still contributes to
        # historical exposure/value metrics. Daily OHLC does not reveal whether
        # the high came before or after a touched stop, so this is conservative.
        if symbol is not None:
            mark_position(float(series[symbol][i]["open"]))
            mark_position(float(series[symbol][i]["high"]))

        # Intraday stop: open gaps are handled above; otherwise a touched stop
        # fills at the stop price. There is no same-bar re-entry path.
        if symbol is not None and float(series[symbol][i]["low"]) <= stop_price:
            fill = stop_price
            mark_position(fill)
            stopped_symbol = symbol
            cash += quantity * fill
            exits.append((day, stopped_symbol, fill, "stop_touch"))
            blocked_next = stopped_symbol
            symbol = None
            quantity = entry_price = stop_price = 0.0

        close_equity = cash
        if symbol is not None:
            close = float(series[symbol][i]["close"])
            close_equity += quantity * close
            mark_position(close)
        final_equity = close_equity

    result_return = final_equity / float(budget) - 1.0
    if not all(math.isfinite(value) for value in (
            final_equity, result_return, max_exposure, max_position_value,
            max_planned_risk)):
        raise ResearchError("simulation produced non-finite results")

    return {
        "return": result_return,
        "final_equity": final_equity,
        "max_exposure_fraction": max_exposure,
        "max_position_gbp": max_position_value,
        "max_planned_risk_fraction": max_planned_risk,
        "entries": tuple(entries),
        "exits": tuple(exits),
    }
