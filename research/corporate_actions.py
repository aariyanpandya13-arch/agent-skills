"""Strict synthetic corporate-action records for offline GBP research.

No provider, broker, account, or trading interface lives in this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import math
from typing import Sequence

from .models import ResearchError


@dataclass(frozen=True)
class Split:
    """Share multiplier effective before the named session's open.

    For example, ``ratio=2`` means each old share becomes two new shares.
    Prices in the caller's bars are never adjusted by this record.
    """

    symbol: str
    effective_date: str
    ratio: float


@dataclass(frozen=True)
class CashDividend:
    """GBP cash per share, entitled on ex-date and payable on pay-date."""

    symbol: str
    ex_date: str
    pay_date: str
    cash_per_share_gbp: float


def _iso(value: object, name: str) -> date:
    if not isinstance(value, str):
        raise ResearchError(f"{name} must be an ISO YYYY-MM-DD date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ResearchError(f"{name} must be an ISO YYYY-MM-DD date") from exc
    if parsed.isoformat() != value:
        raise ResearchError(f"{name} must use canonical YYYY-MM-DD")
    return parsed


def _positive(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ResearchError(f"{name} must be a finite positive number")
    try:
        number = float(value)
    except (OverflowError, ValueError) as exc:
        raise ResearchError(f"{name} must be a finite positive number") from exc
    if not math.isfinite(number) or number <= 0:
        raise ResearchError(f"{name} must be a finite positive number")
    return number


def validate_corporate_actions(
    actions: Sequence[Split | CashDividend],
    *,
    symbols: Sequence[str],
    session_dates: Sequence[str],
) -> tuple[Split | CashDividend, ...]:
    """Validate and deterministically order a complete supplied action set.

    At most one action per symbol per effective/ex-date is accepted. This
    deliberately rejects a split and dividend on the same symbol/date because
    their share-basis ordering cannot be inferred safely from this compact
    input contract. Dividend payment may be later than the simulated horizon.
    """
    if not isinstance(actions, Sequence) or isinstance(actions, (str, bytes)):
        raise ResearchError("corporate actions must be a sequence")
    known = set(symbols)
    if not known:
        raise ResearchError("corporate actions require known symbols")
    timeline: list[date] = []
    for day in session_dates:
        timeline.append(_iso(day, "session date"))
    if not timeline or any(a >= b for a, b in zip(timeline, timeline[1:])):
        raise ResearchError("session dates must be non-empty and strictly increasing")
    session_set = set(session_dates)
    seen: set[tuple[str, str]] = set()
    normalized: list[Split | CashDividend] = []
    for action in actions:
        if isinstance(action, Split):
            symbol = action.symbol
            action_day = action.effective_date
            if not isinstance(symbol, str) or symbol not in known:
                raise ResearchError("split symbol must identify a supplied asset")
            ratio = _positive(action.ratio, "split ratio")
            if ratio == 1.0:
                raise ResearchError("split ratio must not be 1")
            _iso(action_day, "split effective_date")
            if action_day not in session_set:
                raise ResearchError("split effective_date must match a supplied session")
            normalized.append(Split(symbol, action_day, ratio))
        elif isinstance(action, CashDividend):
            symbol = action.symbol
            action_day = action.ex_date
            if not isinstance(symbol, str) or symbol not in known:
                raise ResearchError("dividend symbol must identify a supplied asset")
            ex_day = _iso(action.ex_date, "dividend ex_date")
            pay_day = _iso(action.pay_date, "dividend pay_date")
            if pay_day <= ex_day:
                raise ResearchError("dividend pay_date must be after ex_date")
            if action.ex_date not in session_set:
                raise ResearchError("dividend ex_date must match a supplied session")
            amount = _positive(action.cash_per_share_gbp, "cash_per_share_gbp")
            normalized.append(CashDividend(symbol, action.ex_date, action.pay_date, amount))
        else:
            raise ResearchError("unsupported corporate-action type")
        key = (symbol, action_day)
        if key in seen:
            raise ResearchError("duplicate/same-day corporate actions for one symbol are rejected")
        seen.add(key)
    # Sorting by date/symbol/type/value avoids input-order dependence. Same
    # symbol/day conflicts have already failed closed.
    normalized.sort(key=lambda item: (
        item.effective_date if isinstance(item, Split) else item.ex_date,
        item.symbol,
        0 if isinstance(item, Split) else 1,
        item.ratio if isinstance(item, Split) else item.cash_per_share_gbp,
        "" if isinstance(item, Split) else item.pay_date,
    ))
    return tuple(normalized)
