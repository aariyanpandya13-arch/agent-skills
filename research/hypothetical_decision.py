"""Offline-only composition of frozen historical selection and two guards.
Caller data are unverified; no network, broker, order, or persistence interface.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
import re
from typing import Mapping, Sequence
from budget import guard as budget_guard
from research.validation import _validate_inputs
from risk import engine as risk_engine

MAX_HISTORY_AGE_DAYS = 4
MAX_LOOKBACK = 2500
_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9._-]{0,31}", re.ASCII)
_SCOPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)

@dataclass(frozen=True)
class FrozenParameters:
    """Explicit settings frozen before evaluation; never tuned here."""
    parameter_set_id: str
    lookback: int
    stop_fraction: Decimal

@dataclass(frozen=True)
class Quote:
    """Independent caller-supplied quote; never synthesized from daily OHLC."""
    symbol: str
    price_gbp: Decimal
    quoted_at: datetime

@dataclass(frozen=True)
class NormalizedAccountSnapshot:
    """One caller snapshot mapped into both guards from these same fields."""
    scope: str
    captured_at: datetime
    equity_gbp: Decimal
    day_open_equity_gbp: Decimal
    peak_equity_gbp: Decimal
    daily_realized_pnl_gbp: Decimal
    consecutive_losses: int
    trading_day_utc: date
    account_scope_confirmed: bool
    complete: bool
    clock_trusted: bool
    equity_scope_confirmed: bool
    fx_conversion_confirmed: bool
    holdings_scope_confirmed: bool
    holdings_complete: bool
    holdings: tuple[budget_guard.Holding, ...] | None
    orders_complete: bool
    orders: tuple[str, ...] | None
    state_consistent: bool
    drawdown_halt_latched: bool
    manual_reset_approved: bool

@dataclass(frozen=True)
class HypotheticalAssessment:
    """Descriptive only; intentionally omits quantity, notional, and order fields."""
    status: str
    symbol: str | None
    momentum_fraction: Decimal | None
    history_as_of: date | None
    quote_price_gbp: Decimal | None
    quote_at: datetime | None
    risk_guard_approved: bool
    budget_guard_approved: bool
    hypothetical_only: bool = True
    non_actionable: bool = True
    broker_verified: bool = False
    order_authorized: bool = False
    reasons: tuple[str, ...] = ()

def _utc(v: object) -> bool:
    try:
        return type(v) is datetime and v.tzinfo is not None and v.utcoffset() == timedelta(0)
    except Exception:
        return False

def _decimal(v: object, positive: bool = False) -> bool:
    if type(v) is not Decimal:
        return False
    try:
        return (v.is_finite() and len(v.as_tuple().digits) <= 28 and abs(v) <= Decimal("1e12")
                and (v.is_zero() or abs(v) >= Decimal("1e-12")) and (not positive or v > 0))
    except Exception:
        return False

def _blocked(*reasons: str, history_as_of: date | None = None, symbol: str | None = None,
             momentum: Decimal | None = None, quote: Quote | None = None,
             risk_ok: bool = False, budget_ok: bool = False) -> HypotheticalAssessment:
    q = quote if type(quote) is Quote else None
    return HypotheticalAssessment("BLOCKED", symbol, momentum, history_as_of,
        q.price_gbp if q else None, q.quoted_at if q else None, risk_ok, budget_ok,
        reasons=tuple(dict.fromkeys(reasons)) or ("blocked",))

def _valid_snapshot(s: object) -> bool:
    if type(s) is not NormalizedAccountSnapshot:
        return False
    if type(s.scope) is not str or _SCOPE.fullmatch(s.scope) is None:
        return False
    if not _utc(s.captured_at) or type(s.trading_day_utc) is not date:
        return False
    if not all(_decimal(v, True) for v in (s.equity_gbp, s.day_open_equity_gbp, s.peak_equity_gbp)):
        return False
    if not _decimal(s.daily_realized_pnl_gbp) or type(s.consecutive_losses) is not int or s.consecutive_losses < 0:
        return False
    flags = (s.account_scope_confirmed, s.complete, s.clock_trusted, s.equity_scope_confirmed,
             s.fx_conversion_confirmed, s.holdings_scope_confirmed, s.holdings_complete,
             s.orders_complete, s.state_consistent, s.drawdown_halt_latched, s.manual_reset_approved)
    if any(type(v) is not bool for v in flags) or type(s.holdings) is not tuple or type(s.orders) is not tuple:
        return False
    seen: set[str] = set()
    for h in s.holdings:
        if type(h) is not budget_guard.Holding or type(h.asset) is not str or _SYMBOL.fullmatch(h.asset) is None:
            return False
        if h.asset in seen:
            return False
        seen.add(h.asset)
        if (not _decimal(h.quantity, True) or not _decimal(h.market_value_gbp, True)
            or not _decimal(h.fx_to_gbp, True) or type(h.source_currency) is not str
            or h.source_currency not in budget_guard.SUPPORTED_CURRENCIES or not _utc(h.valued_at)
            or type(h.conversion_confirmed) is not bool):
            return False
    return all(type(o) is str for o in s.orders)

def _select(series: Mapping[str, Sequence[Mapping[str, object]]], benchmark: Sequence[Mapping[str, object]],
            p: object, now: datetime) -> tuple[str | None, Decimal | None, date]:
    if type(p) is not FrozenParameters or type(p.parameter_set_id) is not str or not p.parameter_set_id.strip():
        raise ValueError("invalid_frozen_parameters")
    if (type(p.lookback) is not int or not 2 <= p.lookback <= MAX_LOOKBACK
        or not _decimal(p.stop_fraction) or not Decimal(0) < p.stop_fraction < Decimal(1)):
        raise ValueError("invalid_frozen_parameters")
    dates = _validate_inputs(series, benchmark)
    as_of = date.fromisoformat(dates[-1])
    age = (now.date() - as_of).days
    if age < 1 or age > MAX_HISTORY_AGE_DAYS:
        raise ValueError("history_stale_or_not_completed")
    scores = []
    for symbol, bars in series.items():
        if type(symbol) is not str or _SYMBOL.fullmatch(symbol) is None or len(bars) <= p.lookback:
            raise ValueError("invalid_symbol_or_insufficient_history")
        with localcontext() as ctx:
            ctx.prec = 60
            latest = Decimal(str(bars[-1]["close"]))
            prior = Decimal(str(bars[-1 - p.lookback]["close"]))
            scores.append((symbol, latest / prior - Decimal(1)))
    positive = [x for x in scores if x[1] > 0]
    if not positive:
        return None, None, as_of
    # Max positive lookback return, deterministic lexical tie-break.
    symbol, score = min(positive, key=lambda x: (-x[1], x[0]))
    return symbol, score, as_of

def assess_hypothetical(series: Mapping[str, Sequence[Mapping[str, object]]],
                        benchmark: Sequence[Mapping[str, object]], parameters: FrozenParameters,
                        account: NormalizedAccountSnapshot, quote: Quote, *, now_utc: datetime,
                        trusted_utc: datetime) -> HypotheticalAssessment:
    """Compose frozen selection and both offline guards; fail closed on any ambiguity."""
    try:
        if not (_utc(now_utc) and _utc(trusted_utc)):
            return _blocked("invalid_utc_clock")
        if abs(now_utc - trusted_utc) > risk_engine.MAX_CLOCK_DRIFT:
            return _blocked("untrusted_clock_drift")
        if not _valid_snapshot(account):
            return _blocked("invalid_or_ambiguous_account_snapshot")
        if account.captured_at > now_utc + risk_engine.MAX_CLOCK_DRIFT:
            return _blocked("future_account_snapshot")
        if not (account.complete and account.holdings_complete and account.orders_complete):
            return _blocked("incomplete_account_state")
        if not (account.account_scope_confirmed and account.holdings_scope_confirmed and account.state_consistent):
            return _blocked("account_scope_or_state_unconfirmed")
        if account.trading_day_utc != now_utc.date():
            return _blocked("trading_day_mismatch")

        symbol, momentum, as_of = _select(series, benchmark, parameters, now_utc)
        if symbol is None:
            return _blocked("no_positive_momentum", history_as_of=as_of)
        if type(quote) is not Quote or type(quote.symbol) is not str:
            return _blocked("missing_or_invalid_separate_quote", history_as_of=as_of, symbol=symbol, momentum=momentum)
        if quote.symbol != symbol:
            return _blocked("quote_symbol_mismatch", history_as_of=as_of, symbol=symbol, momentum=momentum, quote=quote)
        if (not _decimal(quote.price_gbp, True) or not _utc(quote.quoted_at)
            or quote.quoted_at > now_utc + risk_engine.MAX_CLOCK_DRIFT
            or now_utc - quote.quoted_at > risk_engine.MAX_QUOTE_AGE
            or abs(account.captured_at - quote.quoted_at) > risk_engine.MAX_SNAPSHOT_SKEW):
            return _blocked("missing_stale_or_misaligned_quote", history_as_of=as_of,
                            symbol=symbol, momentum=momentum, quote=quote)

        with localcontext() as ctx:
            ctx.prec = 60
            stop = quote.price_gbp * (Decimal(1) - parameters.stop_fraction)
        risk_account = risk_engine.AccountState(
            equity=account.equity_gbp, day_open_equity=account.day_open_equity_gbp,
            peak_equity=account.peak_equity_gbp, daily_realized_pnl=account.daily_realized_pnl_gbp,
            consecutive_losses=account.consecutive_losses,
            positions=tuple(h.asset for h in account.holdings), captured_at=account.captured_at,
            trading_day_utc=account.trading_day_utc,
            account_scope_confirmed=account.account_scope_confirmed,
            holdings_scope_confirmed=account.holdings_scope_confirmed,
            broker_state_matches=account.state_consistent,
            drawdown_halt_latched=account.drawdown_halt_latched,
            manual_reset_approved=account.manual_reset_approved)
        risk_intent = risk_engine.Intent(symbol, quote.price_gbp, stop, quote.quoted_at, demo_only=True)
        risk_plan = risk_engine.assess(risk_intent, risk_account, now_utc=now_utc, trusted_utc=trusted_utc)

        # The budget guard gets the same scope/equity/time/holding records. If
        # risk sizing denies, zero quantity intentionally makes budget fail too.
        qty = risk_plan.quantity if risk_plan.approved and risk_plan.quantity is not None else Decimal(0)
        budget_account = budget_guard.Account(
            scope=account.scope, account_scope_confirmed=account.account_scope_confirmed,
            complete=account.complete, captured_at=account.captured_at, clock_trusted=account.clock_trusted,
            equity_gbp=account.equity_gbp, equity_scope_confirmed=account.equity_scope_confirmed,
            fx_conversion_confirmed=account.fx_conversion_confirmed,
            holdings_complete=account.holdings_complete, holdings=account.holdings,
            orders_complete=account.orders_complete, orders=account.orders,
            state_consistent=account.state_consistent)
        budget_plan = budget_guard.Plan(symbol, quote.price_gbp, stop, qty, quote.quoted_at)
        budget_result = budget_guard.assess(budget_account, budget_plan,
                                             now_utc=now_utc, trusted_utc=trusted_utc)

        # Explicitly verify duplicated guard projections before combining them.
        projection_ok = (
            risk_account.equity == account.equity_gbp == budget_account.equity_gbp
            and risk_account.captured_at == account.captured_at == budget_account.captured_at
            and risk_account.trading_day_utc == account.trading_day_utc
            and risk_account.account_scope_confirmed == budget_account.account_scope_confirmed == account.account_scope_confirmed
            and risk_account.holdings_scope_confirmed == budget_account.holdings_complete == account.holdings_scope_confirmed
            and risk_account.positions == tuple(h.asset for h in budget_account.holdings)
            and risk_account.positions == tuple(h.asset for h in account.holdings)
            and budget_account.scope == account.scope and budget_account.holdings == account.holdings
            and risk_intent.symbol == budget_plan.asset == quote.symbol == symbol
            and risk_intent.entry == budget_plan.entry_gbp == quote.price_gbp
            and risk_intent.stop == budget_plan.stop_gbp == stop
            and budget_plan.quote_at == risk_intent.quote_at == quote.quoted_at
            and (not risk_plan.approved or
                 (budget_result.proposed_notional_gbp == risk_plan.notional_gbp
                  and budget_result.planned_stop_risk_gbp == risk_plan.planned_stop_risk_gbp))
            and budget_result.broker_verified is False and budget_result.order_authorized is False)
        if not projection_ok:
            return _blocked("guard_projection_mismatch", history_as_of=as_of, symbol=symbol,
                            momentum=momentum, quote=quote)
        risk_ok = risk_plan.approved is True
        budget_ok = budget_result.allowed_for_hypothetical_analysis is True
        reasons = tuple(dict.fromkeys(tuple(risk_plan.reasons) + tuple(budget_result.reasons)))
        if risk_ok and budget_ok:
            return HypotheticalAssessment("ASSESSED_HYPOTHETICALLY", symbol, momentum, as_of,
                quote.price_gbp, quote.quoted_at, True, True, reasons=())
        return _blocked(*(reasons or ("one_or_more_guards_denied",)), history_as_of=as_of,
                        symbol=symbol, momentum=momentum, quote=quote,
                        risk_ok=risk_ok, budget_ok=budget_ok)
    except Exception:
        return _blocked("validation_or_guard_exception_fail_closed")
