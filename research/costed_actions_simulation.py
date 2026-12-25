"""Synthetic-only, costed single-position simulator with corporate actions.

This deliberately does not integrate with the existing costed_holdout model.
It consumes caller-supplied GBP OHLC scenarios and close-time target signals,
then models next-session-open fills with explicit adverse cost assumptions.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from .corporate_actions import CashDividend, Split
from .costed_holdout import TradingCosts
from .models import MAX_STALE_GAP_DAYS
from ._costed_actions_support import (
    ActionTrade, ActionEquityPoint, CostedActionsResult,
    _finite_positive, _validate_bars,
)
from ._costed_actions_engine import _run_costed_actions_simulation

def run_costed_actions_simulation(
    series: Mapping[str, Sequence[Mapping[str, object]]],
    signals: Mapping[str, str | None],
    actions: Sequence[Split | CashDividend] = (),
    *,
    costs: TradingCosts,
    initial_cash_gbp: float = 500.0,
    currency: str = "GBP",
    max_gap_days: int = MAX_STALE_GAP_DAYS,
) -> CostedActionsResult:
    """Replay deterministic synthetic data with explicit action accounting.

    ``signals`` maps a close date to a desired single asset (or ``None`` for
    cash). That signal is acted on only at the *following* session's open.
    The first bar is cash-only. Quantities may be fractional; share splits
    multiply shares without rounding. Dividends belong to shares held at the
    previous close on ex-date, become receivables then, and become cash at the
    first session on/after pay-date. They are included in equity while unpaid.

    Prices are caller-supplied, raw, unadjusted synthetic GBP OHLC scenarios.
    Only the open is used as the order reference (never represented as a
    guaranteed executable fill); the modeled fill debits/credits configured
    costs. The simulator cannot prove that input prices or signals are raw,
    complete, GBP-denominated, or free of future-data contamination.
    """

    return _run_costed_actions_simulation(
        series, signals, actions, costs=costs,
        initial_cash_gbp=initial_cash_gbp, currency=currency,
        max_gap_days=max_gap_days,
    )
