"""Offline hypothetical only; no broker/trading integration.
Caller snapshots unverified; £500/one-position planning limit.
No orders, stop enforcement/execution or durable halt; gaps exceed risk.
No averaging down/martingale/stop widening. Decimal GBP.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN, localcontext
from typing import Optional, Tuple

BUDGET_GBP = Decimal("500")
RISK_FRACTION = Decimal("0.005")
DAILY_LOSS_FRACTION = Decimal("0.02")
PEAK_DRAWDOWN_FRACTION = Decimal("0.10")
MAX_CONSECUTIVE_LOSSES = 3
QTY_STEP = Decimal("0.001")
MAX_ABS_INPUT = Decimal("1000000000000")
MIN_INPUT = Decimal("0.000000000001")
MAX_QUOTE_AGE = timedelta(seconds=5)
MAX_ACCOUNT_AGE = timedelta(seconds=30)
MAX_SNAPSHOT_SKEW = timedelta(seconds=5)
MAX_CLOCK_DRIFT = timedelta(seconds=2)


@dataclass(frozen=True)
class Intent:
    symbol: str
    entry: Decimal
    stop: Decimal
    quote_at: datetime
    demo_only: bool = True


@dataclass(frozen=True)
class AccountState:
    equity: Optional[Decimal]
    day_open_equity: Optional[Decimal]
    peak_equity: Optional[Decimal]
    daily_realized_pnl: Optional[Decimal]
    consecutive_losses: Optional[int]
    positions: Optional[Tuple[str, ...]]
    captured_at: Optional[datetime]
    trading_day_utc: Optional[date]
    account_scope_confirmed: Optional[bool]
    holdings_scope_confirmed: Optional[bool]
    broker_state_matches: Optional[bool]
    drawdown_halt_latched: Optional[bool] = None
    manual_reset_approved: Optional[bool] = False


@dataclass(frozen=True)
class Plan:
    approved: bool
    quantity: Optional[Decimal]
    notional_gbp: Optional[Decimal]
    planned_stop_risk_gbp: Optional[Decimal]
    risk_limit_gbp: Optional[Decimal]
    reasons: Tuple[str, ...]

def _money(value: object, *, positive: bool = False, nonnegative: bool = False) -> bool:
    if not isinstance(value, Decimal) or not value.is_finite():
        return False
    if abs(value) > MAX_ABS_INPUT or (value and abs(value) < MIN_INPUT):
        return False
    if len(value.as_tuple().digits) > 28:
        return False
    if positive and value <= 0:
        return False
    if nonnegative and value < 0:
        return False
    return True

def _utc(value: object) -> bool:
    return (isinstance(value, datetime) and value.tzinfo is not None and
            value.utcoffset() == timedelta(0))

def _assess(intent: Intent, account: AccountState, *, now_utc: datetime,
             trusted_utc: datetime) -> Plan:
    deny = []
    if not isinstance(intent, Intent) or not isinstance(account, AccountState):
        return Plan(False, None, None, None, None, ("invalid_input_types",))

    if not isinstance(intent.symbol, str) or not intent.symbol.strip():
        deny.append("missing_symbol")
    if intent.demo_only is not True:
        deny.append("not_demo_only")
    if not _money(intent.entry, positive=True) or not _money(intent.stop, positive=True):
        deny.append("invalid_price")
    elif intent.stop >= intent.entry:
        deny.append("stop_must_be_below_entry")

    if not _utc(now_utc) or not _utc(trusted_utc):
        deny.append("invalid_utc_clock")
    else:
        if abs(now_utc - trusted_utc) > MAX_CLOCK_DRIFT:
            deny.append("implausible_clock_drift")
        if not _utc(intent.quote_at):
            deny.append("missing_or_non_utc_quote_time")
        elif intent.quote_at - now_utc > MAX_CLOCK_DRIFT or now_utc - intent.quote_at > MAX_QUOTE_AGE:
            deny.append("stale_or_future_quote")
        if not _utc(account.captured_at):
            deny.append("missing_or_non_utc_account_time")
        elif account.captured_at - now_utc > MAX_CLOCK_DRIFT or now_utc - account.captured_at > MAX_ACCOUNT_AGE:
            deny.append("stale_or_future_account_state")
        if _utc(intent.quote_at) and _utc(account.captured_at):
            if abs(intent.quote_at - account.captured_at) > MAX_SNAPSHOT_SKEW:
                deny.append("misaligned_snapshots")
        if account.trading_day_utc != now_utc.date():
            deny.append("trading_day_mismatch")

    if account.equity is None or account.day_open_equity is None or account.peak_equity is None:
        deny.append("missing_equity_scope")
    for val in (account.equity, account.day_open_equity, account.peak_equity):
        if val is not None and not _money(val, positive=True):
            deny.append("invalid_equity")
            break
    if all(_money(v, positive=True) for v in (account.equity, account.day_open_equity, account.peak_equity)):
        if account.peak_equity < account.equity or account.peak_equity < account.day_open_equity:
            deny.append("inconsistent_peak_equity")
    if account.daily_realized_pnl is None or not _money(account.daily_realized_pnl):
        deny.append("missing_or_invalid_daily_pnl")
    if not isinstance(account.consecutive_losses, int) or isinstance(account.consecutive_losses, bool) or account.consecutive_losses < 0:
        deny.append("missing_or_invalid_loss_count")
    if account.positions is None:
        deny.append("holdings_scope_unknown")
    elif not isinstance(account.positions, tuple) or any(not isinstance(p, str) or not p.strip() for p in account.positions):
        deny.append("invalid_holdings")
    elif account.positions:
        deny.append("position_limit_reached")
    if account.account_scope_confirmed is not True:
        deny.append("account_scope_unconfirmed")
    if account.holdings_scope_confirmed is not True:
        deny.append("holdings_scope_unconfirmed")
    if account.broker_state_matches is not True:
        deny.append("broker_state_mismatch_or_unknown")

    if all(_money(v, positive=True) for v in (account.equity, account.day_open_equity)) and _money(account.daily_realized_pnl):
        realized_loss = max(Decimal("0"), -account.daily_realized_pnl)
        equity_loss = max(Decimal("0"), account.day_open_equity - account.equity)
        if max(realized_loss, equity_loss) >= account.day_open_equity * DAILY_LOSS_FRACTION:
            deny.append("daily_loss_limit_reached")
    if isinstance(account.consecutive_losses, int) and not isinstance(account.consecutive_losses, bool) and account.consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
        deny.append("consecutive_loss_limit_reached")
    valid_eq = all(_money(v, positive=True) for v in (account.equity, account.peak_equity))
    if valid_eq and account.equity <= account.peak_equity * (Decimal("1") - PEAK_DRAWDOWN_FRACTION):
        deny.append("hard_peak_drawdown_reached")
    if account.drawdown_halt_latched is not False and account.drawdown_halt_latched is not True:
        deny.append("invalid_drawdown_latch")
    elif account.drawdown_halt_latched and account.manual_reset_approved is not True:
        deny.append("manual_reset_required")
    elif type(account.manual_reset_approved) is not bool:
        deny.append("invalid_manual_reset_flag")

    if not _money(intent.entry, positive=True) or not _money(intent.stop, positive=True) or intent.stop >= intent.entry:
        return Plan(False, None, None, None, None, tuple(dict.fromkeys(deny)))
    if not valid_eq:
        return Plan(False, None, None, None, None, tuple(dict.fromkeys(deny)))
    risk_limit = min(BUDGET_GBP * RISK_FRACTION, account.equity * RISK_FRACTION)
    distance = intent.entry - intent.stop
    qty_by_risk = (risk_limit / distance).quantize(QTY_STEP, rounding=ROUND_DOWN)
    qty_by_budget = (BUDGET_GBP / intent.entry).quantize(QTY_STEP, rounding=ROUND_DOWN)
    qty = min(qty_by_risk, qty_by_budget)
    if qty <= 0:
        deny.append("no_positive_feasible_quantity")
        return Plan(False, None, None, None, risk_limit, tuple(dict.fromkeys(deny)))
    notional = qty * intent.entry
    planned_risk = qty * distance
    if notional > BUDGET_GBP or planned_risk > risk_limit:
        deny.append("sizing_invariant_failed")
    if deny:
        return Plan(False, None, None, None, risk_limit, tuple(dict.fromkeys(deny)))
    return Plan(True, qty, notional, planned_risk, risk_limit, ())

def assess(intent: Intent, account: AccountState, *, now_utc: datetime,
            trusted_utc: datetime) -> Plan:
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            return _assess(intent, account, now_utc=now_utc, trusted_utc=trusted_utc)
    except ArithmeticError:
        return Plan(False, None, None, None, None, ("arithmetic_error_fail_closed",))
