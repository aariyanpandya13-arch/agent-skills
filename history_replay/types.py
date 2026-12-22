"""Typed synthetic inputs and permanently non-authorizing replay result."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Tuple


@dataclass(frozen=True)
class OpeningPosition:
    ticker: str
    quantity: Decimal


@dataclass(frozen=True)
class LedgerFill:
    trade_id: str
    sequence: int
    occurred_at: datetime
    ticker: str
    action: str
    quantity: Decimal


@dataclass(frozen=True)
class ReplayInput:
    opening_at: datetime
    opening_anchor: str
    opening_inventory_complete: bool
    opening_inventory: Tuple[OpeningPosition, ...]
    fills: Tuple[LedgerFill, ...]
    pages_seen: int
    all_pages_complete: bool
    sequence_complete: bool
    sequence_first: int | None
    sequence_last: int | None
    ending_at: datetime
    ending_inventory_complete: bool
    ending_inventory: Tuple[OpeningPosition, ...]
    captured_at: datetime
    evaluated_at: datetime
    max_age: timedelta


@dataclass(frozen=True)
class Discrepancy:
    code: str
    detail: str


@dataclass(frozen=True)
class ReplayReport:
    discrepancies: Tuple[Discrepancy, ...]
    computed_ending: Tuple[OpeningPosition, ...]
    consistent: bool
    broker_verified: bool = False
    order_authorized: bool = False
    trade_permission: bool = False
    label: str = "SYNTHETIC/UNVERIFIED"
    warning: str = ("Caller-supplied claims only; no source, provenance, or chronology proof. "
                    "Fees, currency, splits, and transfers are not modeled. "
                    "Consistency is never broker verification or authorization.")
