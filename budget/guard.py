"""Synthetic-only account guard. No broker I/O or order authority; stops can gap."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
import re
from typing import Optional, Tuple

BUDGET_GBP = Decimal("500")
RISK_FRACTION = Decimal("0.005")
MAX_AGE, QUOTE_AGE, CLOCK_DRIFT = (timedelta(seconds=x) for x in (30, 5, 2))
SUPPORTED_CURRENCIES = frozenset({"GBP", "USD", "EUR"})
_ASSET_RE = re.compile(r"[A-Z0-9][A-Z0-9._-]{0,31}", re.ASCII)
_SCOPE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)

@dataclass(frozen=True)
class Holding:
    asset: str
    quantity: Decimal
    market_value_gbp: Decimal
    source_currency: str
    fx_to_gbp: Decimal
    valued_at: datetime
    conversion_confirmed: bool

@dataclass(frozen=True)
class Account:
    scope: str
    account_scope_confirmed: bool
    complete: bool
    captured_at: datetime
    clock_trusted: bool
    equity_gbp: Decimal
    equity_scope_confirmed: bool
    fx_conversion_confirmed: bool
    holdings_complete: bool
    holdings: Optional[Tuple[Holding, ...]]
    orders_complete: bool
    orders: Optional[Tuple[str, ...]]
    state_consistent: bool

@dataclass(frozen=True)
class Plan:
    asset: str
    entry_gbp: Decimal
    stop_gbp: Decimal
    quantity: Decimal
    quote_at: datetime

@dataclass(frozen=True)
class Result:
    allowed_for_hypothetical_analysis: bool
    reasons: Tuple[str, ...]
    holdings_value_gbp: Optional[Decimal]
    budget_used_gbp: Optional[Decimal]
    proposed_notional_gbp: Optional[Decimal]
    planned_stop_risk_gbp: Optional[Decimal]
    risk_limit_gbp: Optional[Decimal]
    broker_verified: bool = False
    order_authorized: bool = False

def _utc(t):
    return type(t) is datetime and t.tzinfo is not None and t.utcoffset() == timedelta(0)

def _dec(v, positive=False):
    if type(v) is not Decimal:
        return False
    try:
        mag = v.copy_abs()
        return (v.is_finite() and len(v.as_tuple().digits) <= 28
                and mag <= Decimal("1e12")
                and (v.is_zero() or mag >= Decimal("1e-12"))
                and (not positive or v > 0))
    except Exception:
        return False

def _asset(value):
    return type(value) is str and _ASSET_RE.fullmatch(value) is not None

def _scope(value):
    return type(value) is str and _SCOPE_RE.fullmatch(value) is not None

def _fresh(t, now, age):
    return _utc(t) and t <= now + CLOCK_DRIFT and now - t <= age

def assess(account: Account, plan: Plan, *, now_utc: datetime, trusted_utc: datetime) -> Result:
    """Assess hypothetical numbers only; caller-provided flags/data are unverified."""
    deny, hv, used, notional, risk, limit = [], None, None, None, None, None
    try:
        with localcontext() as ctx:
            # Bounded inputs (28 significant digits, magnitude <= 1e12) need
            # up to 96 digits for exact stop-distance × quantity arithmetic.
            ctx.prec = 120
            ctx.Emax = 999999999
            ctx.Emin = -999999999
            if type(account) is not Account or type(plan) is not Plan:
                return Result(False, ("invalid_input_types",), None, None, None, None, None)
            now_ok = _utc(now_utc)
            if not now_ok or not _utc(trusted_utc): deny.append("invalid_utc_clock")
            elif abs(now_utc - trusted_utc) > CLOCK_DRIFT: deny.append("untrusted_clock_drift")
            if account.clock_trusted is not True: deny.append("clock_not_trusted")
            if not (_scope(account.scope) and account.account_scope_confirmed is True):
                deny.append("account_scope_unconfirmed")
            if account.complete is not True: deny.append("account_snapshot_incomplete")
            if account.state_consistent is not True: deny.append("account_state_inconsistent_or_unknown")
            if not now_ok or not _fresh(account.captured_at, now_utc, MAX_AGE):
                deny.append("account_snapshot_stale_or_invalid_time")
            if account.equity_scope_confirmed is not True: deny.append("equity_scope_unconfirmed")
            if account.fx_conversion_confirmed is not True: deny.append("equity_currency_conversion_unconfirmed")
            eq_ok = _dec(account.equity_gbp, positive=True)
            if not eq_ok: deny.append("invalid_gbp_equity")

            hs = account.holdings
            if account.holdings_complete is not True or type(hs) is not tuple:
                deny.append("holdings_missing_or_incomplete")
            else:
                vals = []
                for h in hs:
                    if type(h) is not Holding:
                        deny.append("invalid_holding_record"); continue
                    if not (_asset(h.asset) and type(h.source_currency) is str
                            and h.source_currency in SUPPORTED_CURRENCIES):
                        deny.append("ambiguous_holding_identity_or_currency")
                    if h.source_currency == "GBP" and h.fx_to_gbp != Decimal("1"):
                        deny.append("invalid_gbp_holding_fx_rate")
                    if not _dec(h.quantity, True) or not _dec(h.market_value_gbp, True):
                        deny.append("invalid_holding_quantity_or_gbp_value")
                    if not _dec(h.fx_to_gbp, True): deny.append("invalid_holding_fx_rate")
                    if h.conversion_confirmed is not True: deny.append("holding_conversion_unconfirmed")
                    if not _fresh(h.valued_at, now_utc, MAX_AGE): deny.append("holding_market_value_stale_or_invalid_time")
                    if _dec(h.market_value_gbp, True): vals.append(h.market_value_gbp)
                    if (_utc(h.valued_at) and _utc(account.captured_at) and
                            abs(h.valued_at - account.captured_at) > QUOTE_AGE):
                        deny.append("holding_snapshot_skew")
                if len(vals) == len(hs): hv = sum(vals, Decimal(0))
                if hs: deny.append("existing_position_blocks_new_position")

            orders = account.orders
            if account.orders_complete is not True or type(orders) is not tuple:
                deny.append("orders_missing_or_incomplete")
            elif any(type(s) is not str or s.upper() not in {"FILLED", "CANCELLED", "REJECTED", "EXPIRED"} for s in orders):
                deny.append("pending_or_unknown_order_blocks_new_position")

            if not _asset(plan.asset): deny.append("missing_or_invalid_plan_asset")
            ep, sp, qty = (_dec(v, True) for v in (plan.entry_gbp, plan.stop_gbp, plan.quantity))
            if not (ep and sp and qty): deny.append("invalid_plan_decimal")
            elif plan.stop_gbp >= plan.entry_gbp: deny.append("stop_must_be_below_entry")
            if not now_ok or not _fresh(plan.quote_at, now_utc, QUOTE_AGE):
                deny.append("plan_quote_stale_or_invalid_time")
            if (_utc(account.captured_at) and _utc(plan.quote_at) and
                    abs(account.captured_at - plan.quote_at) > QUOTE_AGE):
                deny.append("account_quote_snapshot_skew")
            if ep and qty: notional = plan.entry_gbp * plan.quantity
            if ep and sp and qty and plan.stop_gbp < plan.entry_gbp:
                risk = (plan.entry_gbp - plan.stop_gbp) * plan.quantity
            if eq_ok:
                limit = account.equity_gbp * RISK_FRACTION
                if risk is not None and risk > limit: deny.append("planned_stop_risk_exceeds_0_5pct_equity")
            if hv is not None and notional is not None:
                used = hv + notional
                if used > BUDGET_GBP: deny.append("account_wide_notional_budget_exceeded")
            if notional is not None and notional > BUDGET_GBP: deny.append("proposed_notional_exceeds_500_gbp")
            return Result(not deny, tuple(dict.fromkeys(deny)), hv, used, notional, risk, limit)
    except Exception:
        # Malformed dataclass fields and custom tzinfo/string implementations
        # must not escape validation or expose partial calculations.
        return Result(False, ("arithmetic_or_validation_error_fail_closed",), None, None, None, None, None)
