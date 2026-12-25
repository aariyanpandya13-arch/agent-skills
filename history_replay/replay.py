"""Offline synthetic replay only, never broker reconciliation or order authority.
Caller claims of identity, source, provenance, completeness, and sequence integrity
are not proved. Identifiers are matched as exact strings; aliases are not canonicalized.
No API/network/credentials; no fees, currency, splits, or transfers.
"""
from datetime import datetime, timedelta, timezone
from decimal import Context, Decimal, localcontext
from .types import OpeningPosition, LedgerFill, ReplayInput, Discrepancy, ReplayReport

_MAX_RECORDS, _MAX_DIGITS, _MAX_EXP = 10000, 100, 100


def _fail(code, detail):
    return ReplayReport((Discrepancy(code, detail),), (), False)


def _aware(t):
    if type(t) is not datetime or t.tzinfo is None:
        return False
    try:
        return t.utcoffset() is not None
    except Exception:
        return False


def _valid_qty(q):
    if type(q) is not Decimal or not q.is_finite() or q < 0:
        return False
    t = q.as_tuple()
    return len(t.digits) <= _MAX_DIGITS and abs(t.exponent) <= _MAX_EXP


def _valid_ticker(ticker):
    # Outer whitespace can alias a real symbol after a source/parser trims it.
    return type(ticker) is str and bool(ticker.strip()) and ticker == ticker.strip()


def replay(data: ReplayInput) -> ReplayReport:
    """Check caller-supplied ledger arithmetic in a bounded private Decimal context."""
    try:
        with localcontext(Context(prec=512, Emin=-999, Emax=999, traps=[])):
            return _replay(data)
    except Exception:
        return _fail("invalid_or_unsafe_input", "Input could not be safely evaluated.")


def _replay(data):
    if type(data) is not ReplayInput:
        return _fail("invalid_input", "Expected exact ReplayInput record.")
    collections = (data.opening_inventory, data.fills, data.ending_inventory)
    if any(type(x) is not tuple for x in collections):
        return _fail("invalid_collection", "Inventories and history must be tuples.")
    if len(data.fills) > _MAX_RECORDS:
        return _fail("history_too_large", "Replay is limited to 10000 fills.")
    issues = []
    def add(code, detail): issues.append(Discrepancy(code, detail))

    if type(data.opening_anchor) is not str or not data.opening_anchor.strip() or data.opening_inventory_complete is not True or type(data.opening_inventory_complete) is not bool:
        add("unanchored_inventory", "A named, caller-claimed complete opening inventory is required.")
    if type(data.ending_inventory_complete) is not bool or data.ending_inventory_complete is not True:
        add("incomplete_ending_inventory", "Ending inventory must be caller-claimed complete.")
    if (type(data.all_pages_complete) is not bool or data.all_pages_complete is not True or
            type(data.pages_seen) is not int or data.pages_seen < 1):
        add("incomplete_history_pages", "Require at least one page and caller-claimed complete pagination.")
    if type(data.sequence_complete) is not bool or data.sequence_complete is not True:
        add("incomplete_sequence", "History sequence must be caller-claimed complete.")
    if type(data.max_age) is not timedelta or data.max_age < timedelta(0):
        add("invalid_max_age", "Maximum age must be a non-negative timedelta.")

    dates = (data.opening_at, data.ending_at, data.captured_at, data.evaluated_at)
    if not all(_aware(t) for t in dates):
        add("invalid_timestamp", "Opening, ending, capture, and evaluation times must be aware.")
    else:
        opened, ended, captured, evaluated = (t.astimezone(timezone.utc) for t in dates)
        if ended < opened or captured < ended or evaluated < captured:
            add("invalid_time_order", "Opening, ending, capture, and evaluation times are out of order.")
        elif type(data.max_age) is timedelta and data.max_age >= timedelta(0) and evaluated - captured > data.max_age:
            add("stale_snapshot", "Captured ending inventory exceeds the allowed age.")

    start, end = {}, {}
    for records, dest, label in ((data.opening_inventory, start, "opening"), (data.ending_inventory, end, "ending")):
        for p in records:
            if type(p) is not OpeningPosition or not _valid_ticker(p.ticker) or not _valid_qty(p.quantity):
                add("invalid_" + label + "_position", label.title() + " positions need ticker and bounded non-negative Decimal quantity.")
                continue
            if p.ticker in dest:
                add("duplicate_" + label + "_ticker", label.title() + " inventory has duplicate ticker.")
            if label == "ending" and p.ticker not in start:
                add("unanchored_inventory", "Every ending ticker needs an explicit opening holding, including zero.")
            dest[p.ticker] = p.quantity

    if data.fills:
        if type(data.sequence_first) is not int or type(data.sequence_last) is not int or data.sequence_first < 1 or data.sequence_last < data.sequence_first:
            add("invalid_sequence_bounds", "Non-empty history requires positive inclusive sequence bounds.")
    elif data.sequence_first is not None or data.sequence_last is not None:
        add("invalid_sequence_bounds", "Empty history requires absent sequence bounds.")
    ids, prev_seq, prev_time = set(), None, None
    for f in data.fills:
        if type(f) is not LedgerFill:
            add("invalid_fill", "Every history record must be an exact LedgerFill.")
            continue
        if (type(f.trade_id) is not str or not f.trade_id.strip() or
                f.trade_id != f.trade_id.strip()):
            add("invalid_trade_id", "Every fill requires a non-empty, unpadded trade ID.")
        else:
            if f.trade_id in ids:
                add("duplicate_trade_id", "History contains a duplicate trade ID.")
            ids.add(f.trade_id)
        if type(f.sequence) is not int or f.sequence < 1:
            add("invalid_sequence", "Fill sequence must be a positive integer.")
        else:
            if prev_seq is not None and f.sequence != prev_seq + 1:
                add("sequence_gap_or_order", "Fill sequence is not contiguous and ordered.")
            prev_seq = f.sequence
        if not _valid_ticker(f.ticker):
            add("invalid_fill_ticker", "Every fill requires a ticker.")
        elif f.ticker not in start:
            add("unanchored_inventory", "Every traded ticker needs an explicit opening holding, including zero.")
        if type(f.action) is not str or f.action not in ("BUY", "SELL"):
            add("unsupported_action", "Only BUY and SELL are modeled; splits/transfers are unsupported.")
        if not _valid_qty(f.quantity) or f.quantity == 0:
            add("invalid_fill_quantity", "Fill quantity must be positive, finite, and bounded.")
        if not _aware(f.occurred_at):
            add("invalid_fill_timestamp", "Fill timestamps must be timezone-aware.")
        else:
            ft = f.occurred_at.astimezone(timezone.utc)
            if _aware(data.opening_at) and ft < data.opening_at.astimezone(timezone.utc):
                add("fill_before_opening", "A fill precedes the declared opening inventory.")
            if _aware(data.ending_at) and ft > data.ending_at.astimezone(timezone.utc):
                add("fill_after_ending", "A fill follows the ending inventory time.")
            if prev_time is not None and ft < prev_time:
                add("timestamp_order_mismatch", "Fill timestamps move backward in sequence order.")
            prev_time = ft

    if data.fills and type(data.sequence_first) is int and type(data.sequence_last) is int:
        got = [f.sequence for f in data.fills if type(f) is LedgerFill and type(f.sequence) is int]
        span = data.sequence_last - data.sequence_first + 1
        if span != len(data.fills) or got != list(range(data.sequence_first, data.sequence_last + 1)):
            add("sequence_gap_or_order", "Records do not exactly cover claimed inclusive sequence bounds.")
    if issues:
        return ReplayReport(tuple(issues), (), False)

    holdings = dict(start)
    for f in data.fills:
        q = holdings[f.ticker]
        if f.action == "BUY":
            holdings[f.ticker] = q + f.quantity
        elif f.quantity > q:
            add("negative_holding", "A sell would make the synthetic holding negative.")
            break
        else:
            holdings[f.ticker] = q - f.quantity
    computed = tuple(OpeningPosition(t, holdings[t]) for t in sorted(holdings))
    if not issues:
        for ticker in sorted(set(holdings) | set(end)):
            if holdings.get(ticker, Decimal(0)) != end.get(ticker, Decimal(0)):
                add("ending_inventory_mismatch", "Replayed quantity differs from supplied ending inventory.")
    return ReplayReport(tuple(issues), computed, not issues)
