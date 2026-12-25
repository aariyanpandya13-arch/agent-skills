"""Strict primitive validators; meanings are synthetic, not broker semantics."""
from decimal import Decimal
from .types import Order

STATUSES = {"OPEN", "PARTIALLY_FILLED", "FILLED", "CANCELLED", "REJECTED", "EXPIRED"}
ACTIVE = {"OPEN", "PARTIALLY_FILLED"}
SIDES = {"BUY", "SELL"}

def dec(x, positive=False):
    return isinstance(x, Decimal) and x.is_finite() and (x > 0 if positive else x >= 0)

def check_order(oid, side, qty, filled, remaining, cancelled, status, add, source):
    if not isinstance(side, str) or side not in SIDES:
        add("invalid_side", f"{source} {oid} side must be BUY or SELL.")
    if not isinstance(status, str) or status not in STATUSES:
        add("invalid_status", f"{source} {oid} has unknown status."); return
    if not all(dec(x) for x in (qty, filled, remaining, cancelled)) or not dec(qty, True):
        add("invalid_order_quantity", f"{source} {oid} has invalid/non-finite Decimal quantities."); return
    if filled + remaining + cancelled != qty:
        add("quantity_conservation", f"{source} {oid}: filled + open remaining + cancelled must equal quantity.")
    if status == "OPEN" and (filled != 0 or remaining <= 0 or cancelled != 0):
        add("invalid_status_quantities", f"{source} {oid}: OPEN needs zero fill/cancel and positive remaining.")
    if status == "PARTIALLY_FILLED" and (filled <= 0 or remaining <= 0 or cancelled != 0):
        add("invalid_status_quantities", f"{source} {oid}: partial needs positive fill/remaining and zero cancelled.")
    if status == "FILLED" and (filled != qty or remaining != 0 or cancelled != 0):
        add("invalid_status_quantities", f"{source} {oid}: FILLED needs full fill, zero remaining/cancelled.")
    if status in {"CANCELLED", "EXPIRED"} and (remaining != 0 or cancelled != qty - filled):
        add("invalid_status_quantities", f"{source} {oid}: cancelled/expired needs zero open quantity and unfilled quantity cancelled.")
    if status == "REJECTED" and (filled != 0 or remaining != 0 or cancelled != qty):
        add("invalid_status_quantities", f"{source} {oid}: REJECTED needs all quantity cancelled and none filled.")

def orders(records, source, add):
    found = {}
    for o in records:
        if (not isinstance(o, Order) or not isinstance(o.order_id, str) or not o.order_id.strip()
                or not isinstance(o.ticker, str) or not o.ticker.strip()):
            add("invalid_order", f"{source} record has invalid ID or ticker."); continue
        check_order(o.order_id, o.side, o.quantity, o.filled, o.remaining,
                    o.cancelled, o.status, add, source)
        if o.order_id in found: add("duplicate_order_id", f"Duplicate {source} order ID {o.order_id}.")
        found[o.order_id] = o
    return found
