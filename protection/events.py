"""Deterministic, offline illustration of separate entry/protection messages.

This is a synthetic education/testing model, not broker code. It makes no
claims about any broker's API, ordering, retries, idempotency, stop triggers,
fill behavior, or guarantees. Every price is hypothetical; there is no network
or broker connectivity. A stop is not a guaranteed loss limit.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Dict, List, Union


class EventError(ValueError):
    """An invalid, stale, duplicate, or inconsistent synthetic event."""


class ExposureStatus(str, Enum):
    FLAT = "flat"
    COVERAGE_MATCHED = "covered_by_modeled_accepted_quantity"
    UNPROTECTED = "open_quantity_exceeds_modeled_stop_coverage"
    UNCERTAIN = "unresolved_or_duplicate_request_possible"


@dataclass(frozen=True)
class EntryFill:
    event_id: str
    sequence: int
    quantity: Decimal
    hypothetical_price: Decimal


@dataclass(frozen=True)
class StopRequest:
    event_id: str
    sequence: int
    request_id: str
    quantity: Decimal
    hypothetical_trigger_price: Decimal


@dataclass(frozen=True)
class StopAccepted:
    event_id: str
    sequence: int
    request_id: str
    quantity: Decimal


@dataclass(frozen=True)
class StopRejected:
    event_id: str
    sequence: int
    request_id: str


@dataclass(frozen=True)
class StopDelayed:
    event_id: str
    sequence: int
    request_id: str


@dataclass(frozen=True)
class StopTimeout:
    event_id: str
    sequence: int
    request_id: str


@dataclass(frozen=True)
class DuplicateStopRequest:
    """Synthetic observation that a request was duplicated.

    It adds uncertainty only. The model does not assume whether any real
    service deduplicates, accepts, rejects, or executes a repeated request.
    """

    event_id: str
    sequence: int
    original_request_id: str


@dataclass(frozen=True)
class StopFill:
    event_id: str
    sequence: int
    request_id: str
    quantity: Decimal
    hypothetical_execution_price: Decimal


Event = Union[
    EntryFill, StopRequest, StopAccepted, StopRejected, StopDelayed,
    StopTimeout, DuplicateStopRequest, StopFill,
]


@dataclass(frozen=True)
class Snapshot:
    sequence: int
    position_quantity: Decimal
    stop_covered_quantity: Decimal
    exposure_status: ExposureStatus
    realized_pnl: Decimal
    realized_loss: Decimal
    planned_risk: Decimal
    realized_loss_exceeds_planned_risk: bool
    authorized: bool


@dataclass
class _Request:
    quantity: Decimal
    trigger_price: Decimal
    status: str = "submitted"
    remaining_accepted: Decimal = Decimal("0")
    duplicate_possible: bool = False

