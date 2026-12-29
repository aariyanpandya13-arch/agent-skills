"""Abstract offline inputs, explicitly not broker API DTOs."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Tuple

@dataclass(frozen=True)
class Position:
    ticker: str
    quantity: Decimal
@dataclass(frozen=True)
class Order:
    order_id: str
    ticker: str
    side: str
    quantity: Decimal
    filled: Decimal
    remaining: Decimal
    cancelled: Decimal
    status: str
@dataclass(frozen=True)
class Intent:
    order_id: str
    ticker: str
    side: str
    quantity: Decimal
    filled: Decimal
    remaining: Decimal
    cancelled: Decimal
    status: str
    baseline_position: Decimal
    certainty: str = "CERTAIN"
@dataclass(frozen=True)
class PositionSnapshot:
    captured_at: datetime
    complete: bool
    positions: Tuple[Position, ...]
@dataclass(frozen=True)
class OrderSnapshot:
    captured_at: datetime
    complete: bool
    orders: Tuple[Order, ...]
@dataclass(frozen=True)
class HistorySnapshot:
    captured_at: datetime
    records: Tuple[Order, ...]
    pages_seen: int
    all_pages_complete: bool
@dataclass(frozen=True)
class IntentSnapshot:
    captured_at: datetime
    complete: bool
    intents: Tuple[Intent, ...]
@dataclass(frozen=True)
class ReconcileInput:
    environment: str
    account_scope: str
    evaluated_at: datetime
    max_age: timedelta
    positions: PositionSnapshot
    active_orders: OrderSnapshot
    history: HistorySnapshot
    intents: IntentSnapshot
    prior_unresolved_latch: bool = False
@dataclass(frozen=True)
class Discrepancy:
    code: str
    detail: str
@dataclass(frozen=True)
class Report:
    discrepancies: Tuple[Discrepancy, ...]
    unresolved_latched: bool
    trade_permission: bool = False
    label: str = "SYNTHETIC/UNVERIFIED"
    broker_verified: bool = False
    warning: str = ("Caller-supplied data and flags only: account identity/source, provenance, "
                    "and snapshot completeness cannot be independently established. "
                    "Consistency is not evidence or broker verification; never authorization.")
