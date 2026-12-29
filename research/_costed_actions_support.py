"""Data models and input validation for costed corporate-action simulations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Mapping, Sequence

from .costed_holdout import _number
from .models import MAX_STALE_GAP_DAYS, ResearchError

@dataclass(frozen=True)
class ActionTrade:
    date: str
    symbol: str
    side: str
    quantity: float
    reference_open_gbp: float
    reference_notional_gbp: float
    impact_cost_gbp: float
    commission_gbp: float


@dataclass(frozen=True)
class ActionEquityPoint:
    date: str
    cash_gbp: float
    receivable_gbp: float
    symbol: str | None
    shares: float
    close_value_gbp: float
    equity_gbp: float


@dataclass(frozen=True)
class CostedActionsResult:
    initial_cash_gbp: float
    ending_equity_gbp: float
    net_return: float
    ending_cash_gbp: float
    ending_receivable_gbp: float
    ending_symbol: str | None
    ending_shares: float
    buy_turnover_gbp: float
    sell_turnover_gbp: float
    total_turnover_gbp: float
    impact_cost_gbp: float
    commission_gbp: float
    dividends_entitled_gbp: float
    dividends_paid_gbp: float
    trades: tuple[ActionTrade, ...]
    equity_curve: tuple[ActionEquityPoint, ...]
    actions: tuple[Split | CashDividend, ...]
    costs: TradingCosts
    caveats: tuple[str, ...]


def _finite_positive(value: object, name: str) -> float:
    number = _number(value, name)
    if number <= 0:
        raise ResearchError(f"{name} must be positive")
    return number


def _validate_bars(
    series: Mapping[str, Sequence[Mapping[str, object]]], max_gap_days: int,
) -> tuple[list[str], dict[str, tuple[Mapping[str, object], ...]]]:
    if not isinstance(series, Mapping) or not series:
        raise ResearchError("at least one GBP asset series is required")
    if isinstance(max_gap_days, bool) or not isinstance(max_gap_days, int) or max_gap_days < 1:
        raise ResearchError("max_gap_days must be a positive integer")
    normalized: dict[str, tuple[Mapping[str, object], ...]] = {}
    dates: list[str] | None = None
    for symbol, bars in series.items():
        if not isinstance(symbol, str) or not symbol.strip():
            raise ResearchError("asset symbols must be non-empty strings")
        if not isinstance(bars, Sequence) or isinstance(bars, (str, bytes)) or len(bars) < 2:
            raise ResearchError(f"{symbol}: at least two bars are required")
        rows = tuple(bars)
        row_dates: list[str] = []
        previous: date | None = None
        for index, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise ResearchError(f"{symbol}: bar {index} must be a mapping")
            raw_day = row.get("date")
            if not isinstance(raw_day, str):
                raise ResearchError(f"{symbol}: bar {index} date must be ISO YYYY-MM-DD")
            try:
                day = date.fromisoformat(raw_day)
            except ValueError as exc:
                raise ResearchError(f"{symbol}: invalid bar date") from exc
            if day.isoformat() != raw_day:
                raise ResearchError(f"{symbol}: bar dates must use canonical YYYY-MM-DD")
            if previous is not None:
                gap = (day - previous).days
                if gap <= 0:
                    raise ResearchError(f"{symbol}: dates must be strictly increasing")
                if gap > max_gap_days:
                    raise ResearchError(f"{symbol}: missing/stale data gap of {gap} days")
            previous = day
            row_dates.append(raw_day)
            vals = {field: _finite_positive(row.get(field), f"{symbol} bar {index} {field}")
                    for field in ("open", "high", "low", "close")}
            if (vals["low"] > min(vals["open"], vals["close"])
                    or vals["high"] < max(vals["open"], vals["close"])
                    or vals["low"] > vals["high"]):
                raise ResearchError(f"{symbol}: bar {index} has inconsistent OHLC values")
        if dates is None:
            dates = row_dates
        elif row_dates != dates:
            raise ResearchError(f"{symbol}: dates must align exactly across assets")
        normalized[symbol] = rows
    assert dates is not None
    return dates, normalized
