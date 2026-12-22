"""Pure offline discrepancy report, not a broker adapter or trade authorization.

Caller flags are synthetic claims only; they cannot establish account identity/source,
provenance, or completeness. Every report is SYNTHETIC/UNVERIFIED (broker_verified=False),
even if consistent; no assertion is independently proven and no result permits trading.
Inputs are abstract typed records, not broker DTOs or API semantics. No network, credentials,
orders, cancellation, or authorization. Terminal history without intent may be unrelated
manual activity; active unknown orders block. Position baseline includes non-bot holdings.
One intent per ticker only. Caller completeness flags are checked, not independently verified.
"""
from datetime import timedelta
from decimal import Decimal
from .types import (Position, Intent, PositionSnapshot, OrderSnapshot,
                    HistorySnapshot, IntentSnapshot, ReconcileInput, Discrepancy, Report)
from .validation import ACTIVE, dec, orders


def reconcile(data: ReconcileInput) -> Report:
    """Synthetic consistency only; any unexpected input error fails closed."""
    try:
        return _reconcile(data)
    except Exception:
        return Report((Discrepancy("invalid_or_unsafe_input", "Input could not be safely evaluated."),), True)


def _reconcile(data: ReconcileInput) -> Report:
    """Compare explicitly supplied data only; never verify the broker."""
    issues = []
    def add(code, detail): issues.append(Discrepancy(code, detail))
    if not isinstance(data, ReconcileInput):
        return Report((Discrepancy("invalid_input", "Expected ReconcileInput."),), True)
    snaps = (data.positions, data.active_orders, data.history, data.intents)
    expected_types = (PositionSnapshot, OrderSnapshot, HistorySnapshot, IntentSnapshot)
    collections = ("positions", "orders", "records", "intents")
    if any(not isinstance(s, t) or not isinstance(getattr(s, c, None), tuple)
           for s, t, c in zip(snaps, expected_types, collections)):
        return Report((Discrepancy("invalid_snapshot", "Snapshot type or record collection is invalid."),), True)
    if data.environment != "DEMO": add("wrong_environment", "Environment must be explicitly DEMO.")
    if not isinstance(data.account_scope, str) or not data.account_scope.strip():
        add("missing_account_scope", "Explicit non-empty account scope is required.")
    if type(data.prior_unresolved_latch) is not bool:
        add("invalid_latch", "Prior latch must be boolean.")
    elif data.prior_unresolved_latch:
        add("prior_unresolved_latch", "Prior unresolved state remains latched.")
    def utc(t):
        try: return t.tzinfo is not None and t.utcoffset() == timedelta(0)
        except Exception: return False
    times = [s.captured_at for s in snaps]
    if not utc(data.evaluated_at) or not all(utc(t) for t in times):
        add("invalid_timestamp", "All captures and evaluation must be UTC-aware.")
    else:
        if len(set(times)) != 1: add("timestamp_misalignment", "Snapshot capture timestamps must match exactly.")
        if not isinstance(data.max_age, timedelta) or data.max_age < timedelta(0):
            add("invalid_max_age", "Maximum age must be a non-negative timedelta.")
        else:
            age = data.evaluated_at - max(times)
            if age < timedelta(0): add("future_snapshot", "A capture is later than evaluation.")
            elif age > data.max_age: add("stale_snapshot", "Snapshot set exceeds maximum age.")
    for snap, field, label in ((data.positions, "complete", "positions"),
                               (data.active_orders, "complete", "active_orders"),
                               (data.intents, "complete", "intents")):
        if type(getattr(snap, field)) is not bool or not getattr(snap, field):
            add("incomplete_" + label, f"{label} require explicit completeness, even when empty.")
    h = data.history
    if (type(h.all_pages_complete) is not bool or not h.all_pages_complete or
            type(h.pages_seen) is not int or h.pages_seen < 1):
        add("incomplete_history", "History requires fetched page(s) and explicit all-pages-complete evidence, even when empty.")

    pos = {}
    for p in data.positions.positions:
        if not isinstance(p, Position) or not isinstance(p.ticker, str) or not p.ticker.strip() or not dec(p.quantity):
            add("invalid_position", "Position needs a ticker and finite non-negative Decimal quantity."); continue
        if p.ticker in pos: add("duplicate_position", f"Duplicate position ticker {p.ticker}.")
        pos[p.ticker] = p.quantity
    intents, ticker_intents = {}, {}
    for i in data.intents.intents:
        if (not isinstance(i, Intent) or not isinstance(i.order_id, str) or not i.order_id.strip()
            or not isinstance(i.ticker, str) or not i.ticker.strip() or i.side not in ("BUY", "SELL")
            or i.certainty not in ("CERTAIN", "UNCERTAIN") or not dec(i.quantity, True)
            or not dec(i.filled) or not dec(i.remaining) or not dec(i.baseline_position)):
            add("invalid_intent", "Intent has invalid identity, side, certainty, or quantities."); continue
        if i.certainty != "CERTAIN": add("uncertain_intent", f"Intent {i.order_id} is uncertain.")
        from .validation import check_order
        check_order(i.order_id, i.side, i.quantity, i.filled, i.remaining,
                    i.cancelled, i.status, add, "intent")
        if i.order_id in intents: add("duplicate_intent", f"Duplicate intent ID {i.order_id}.")
        if i.ticker in ticker_intents: add("ambiguous_ticker_intents", f"Multiple intents for {i.ticker} make attribution ambiguous.")
        intents[i.order_id] = i; ticker_intents[i.ticker] = i
    active = orders(data.active_orders.orders, "active", add)
    history = orders(h.records, "history", add)
    for oid, o in active.items():
        if o.status not in ACTIVE or not dec(o.remaining, True):
            add("invalid_active_status", f"Active order {oid} must be open/partial with quantity remaining.")
    for oid, o in history.items():
        if o.status in ACTIVE: add("history_active_order", f"History record {oid} remains active; it must be in active snapshot.")
    for oid in sorted(set(active) & set(history)):
        add("duplicate_order_record", f"Order {oid} appears in active and history.")
    for oid in active:
        if oid not in intents: add("unknown_active_order", f"Active order {oid} has no local intent.")
    for oid, i in intents.items():
        o = active.get(oid) or history.get(oid)
        if o is None:
            add("missing_order_record", f"Intent {oid} has no active or historical record."); continue
        for field in ("order_id", "ticker", "side", "quantity", "filled", "remaining", "cancelled", "status"):
            if getattr(o, field) != getattr(i, field):
                add("order_mismatch", f"Intent {oid} differs from snapshot field {field}.")
    for ticker, i in ticker_intents.items():
        expected = i.baseline_position + (i.filled if i.side == "BUY" else -i.filled)
        if expected < 0: add("invalid_expected_position", f"Intent {i.order_id} implies negative {ticker} position.")
        elif pos.get(ticker, Decimal(0)) != expected:
            add("position_mismatch", f"Position {ticker} differs from baseline plus reconciled fills.")
    return Report(tuple(issues), bool(issues), False)
