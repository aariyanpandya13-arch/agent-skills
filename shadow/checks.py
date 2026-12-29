from collections import Counter
from decimal import Decimal
from typing import Tuple
from budget import guard
from reconcile.types import ReconcileInput

def _semantic_adapter_check(account: guard.Account, rec: ReconcileInput) -> Tuple[str, ...]:
    """Check only declared synthetic field meanings; never parse raw broker data."""
    problems = []
    if type(account) is not guard.Account or type(rec) is not ReconcileInput:
        return ("typed_synthetic_records_required",)
    if type(rec.environment) is not str or rec.environment != "DEMO":
        problems.append("synthetic_environment_not_demo")
    if account.scope != rec.account_scope:
        problems.append("synthetic_account_scope_mismatch")
    # The reconciliation module uses Decimal arithmetic too. Bound every value it
    # will add/subtract to the budget guard's supported Decimal domain so even a
    # hostile caller Decimal context cannot round malformed ledgers into agreement.
    try:
        decimal_values = [getattr(p, "quantity", None) for p in rec.positions.positions]
        for order in rec.active_orders.orders + rec.history.records:
            decimal_values.extend(getattr(order, name, None) for name in
                                  ("quantity", "filled", "remaining", "cancelled"))
        for intent in rec.intents.intents:
            decimal_values.extend(getattr(intent, name, None) for name in
                                  ("quantity", "filled", "remaining", "cancelled", "baseline_position"))
        if any(not guard._dec(value) for value in decimal_values):
            problems.append("synthetic_reconciliation_decimal_out_of_bounds")
    except Exception:
        problems.append("synthetic_reconciliation_decimal_out_of_bounds")
    if account.captured_at != rec.positions.captured_at:
        problems.append("synthetic_capture_time_mismatch")
    if account.complete is not True or account.holdings_complete is not True:
        problems.append("all_account_holdings_claim_missing")
    if account.holdings is None or type(account.holdings) is not tuple:
        problems.append("holdings_missing_or_unsupported")
    else:
        mapped = {}
        for h in account.holdings:
            if type(h) is not guard.Holding or h.asset in mapped:
                problems.append("invalid_or_duplicate_typed_holding")
                continue
            mapped[h.asset] = h.quantity
        positions = {}
        for p in rec.positions.positions:
            if p.ticker in positions:
                problems.append("duplicate_reconciliation_position")
            positions[p.ticker] = p.quantity
        if mapped != positions:
            problems.append("typed_holdings_position_mismatch")
    # No shadow-only replay/provenance contract proves terminal fills are already
    # reflected in today's holdings. Block every executed history record, even if
    # a local intent appears linked; reject malformed fill quantities as well.
    try:
        for order in rec.history.records:
            filled = getattr(order, "filled", None)
            if not guard._dec(filled):
                problems.append("history_filled_quantity_invalid")
            elif filled > 0:
                problems.append("executed_history_chronology_unverified")
    except Exception:
        problems.append("history_filled_quantity_invalid")
    if account.orders is None or type(account.orders) is not tuple or account.orders_complete is not True:
        problems.append("orders_missing_or_unsupported")
    else:
        # Explicit synthetic semantic translation: active + historical Order.status
        # labels are carried unchanged into budget.guard's status-only order list.
        expected = [o.status for o in rec.active_orders.orders] + [o.status for o in rec.history.records]
        if Counter(account.orders) != Counter(expected):
            problems.append("typed_orders_snapshot_mismatch")
    return tuple(dict.fromkeys(problems))

