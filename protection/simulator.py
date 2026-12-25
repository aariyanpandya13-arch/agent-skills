"""Offline synthetic stop fault model; not broker behavior."""
from decimal import Decimal
from typing import Dict, List
from .events import *
from .events import _Request
from .arithmetic import MAX_VALUE as _MAX_VALUE
from .arithmetic import bounded_context as _bounded_context
from .arithmetic import supported_positive_decimal as _supported_positive_decimal
from .snapshot import build_snapshot as _build_snapshot

class ProtectionModel:
    """Apply validated synthetic events in strict sequence, without I/O.

    COVERAGE_MATCHED means accepted synthetic quantity equals modeled position
    quantity only; it does not assess stop validity, trigger behavior, execution,
    broker state, or guaranteed loss protection.
    """

    def __init__(self, planned_risk_per_unit: Decimal):
        self._positive_decimal(planned_risk_per_unit, "planned_risk_per_unit")
        self._planned_risk_per_unit = planned_risk_per_unit
        self._position = Decimal("0")
        self._cost_basis = Decimal("0")
        self._covered = Decimal("0")
        self._realized_pnl = Decimal("0")
        self._realized_loss = Decimal("0")
        self._planned_risk = Decimal("0")
        self._last_sequence = 0
        self._event_ids = set()
        self._requests: Dict[str, _Request] = {}
        self._history: List[Snapshot] = []

    @staticmethod
    def _positive_decimal(value: object, name: str) -> None:
        if not _supported_positive_decimal(value):
            raise EventError(f"{name} must be a positive Decimal in the supported domain")

    @staticmethod
    def _nonempty_text(value: object, name: str) -> None:
        if type(value) is not str or not value.strip():
            raise EventError(f"{name} must be a non-empty string")

    def _validate_envelope(self, event: Event) -> None:
        if type(event) not in (
            EntryFill, StopRequest, StopAccepted, StopRejected,
            StopDelayed, StopTimeout, DuplicateStopRequest, StopFill,
        ):
            raise EventError("unsupported or corrupt event type")
        self._nonempty_text(event.event_id, "event_id")
        if type(event.sequence) is not int or event.sequence <= self._last_sequence:
            raise EventError("stale or invalid event sequence")
        if event.event_id in self._event_ids:
            raise EventError("duplicate event_id")

    def apply(self, event: Event) -> Snapshot:
        """Apply under a bounded precision, independent of ambient context."""
        with _bounded_context():
            return self._apply(event)

    def _apply(self, event: Event) -> Snapshot:
        """Validate then apply one event; rejected input leaves state unchanged."""
        self._validate_envelope(event)

        if isinstance(event, EntryFill):
            self._positive_decimal(event.quantity, "quantity")
            self._positive_decimal(event.hypothetical_price, "hypothetical_price")
            # Stage every calculation before committing: Decimal context traps
            # (or arithmetic failures) must not leave a half-applied event.
            new_position = self._position + event.quantity
            if new_position > _MAX_VALUE:
                raise EventError("position exceeds the supported Decimal domain")
            new_cost_basis = self._cost_basis + event.quantity * event.hypothetical_price
            new_planned_risk = self._planned_risk + event.quantity * self._planned_risk_per_unit
            max_ledger = new_position * _MAX_VALUE
            if (not new_cost_basis.is_finite() or not new_planned_risk.is_finite()
                    or new_cost_basis > max_ledger or new_planned_risk > max_ledger):
                raise EventError("synthetic ledger exceeds the supported Decimal domain")
            self._position = new_position
            self._cost_basis = new_cost_basis
            self._planned_risk = new_planned_risk

        elif isinstance(event, StopRequest):
            self._nonempty_text(event.request_id, "request_id")
            self._positive_decimal(event.quantity, "quantity")
            self._positive_decimal(event.hypothetical_trigger_price, "hypothetical_trigger_price")
            if event.request_id in self._requests:
                raise EventError("duplicate request_id")
            self._requests[event.request_id] = _Request(
                event.quantity, event.hypothetical_trigger_price
            )

        elif isinstance(event, (StopAccepted, StopRejected, StopDelayed, StopTimeout)):
            self._nonempty_text(event.request_id, "request_id")
            request = self._requests.get(event.request_id)
            if request is None:
                raise EventError("event references unknown request_id")
            if isinstance(event, StopAccepted):
                self._positive_decimal(event.quantity, "quantity")
                if request.status not in ("submitted", "delayed", "ambiguous"):
                    raise EventError("request cannot transition to accepted")
                if event.quantity > request.quantity:
                    raise EventError("accepted quantity exceeds requested quantity")
                if self._covered + event.quantity > self._position:
                    raise EventError("accepted stop coverage exceeds open position")
                request.remaining_accepted = event.quantity
                request.status = "accepted"
                self._covered += event.quantity
            elif isinstance(event, StopRejected):
                # A timeout records an unknown outcome, not a terminal broker
                # rejection; a later rejection observation resolves it.
                if request.status not in ("submitted", "delayed", "ambiguous"):
                    raise EventError("request cannot transition to rejected")
                request.status = "rejected"
            elif isinstance(event, StopDelayed):
                if request.status != "submitted":
                    raise EventError("request cannot transition to delayed")
                request.status = "delayed"
            else:  # StopTimeout
                if request.status not in ("submitted", "delayed"):
                    raise EventError("request cannot transition to ambiguous timeout")
                request.status = "ambiguous"

        elif isinstance(event, DuplicateStopRequest):
            self._nonempty_text(event.original_request_id, "original_request_id")
            request = self._requests.get(event.original_request_id)
            if request is None:
                raise EventError("duplicate references unknown request_id")
            if request.duplicate_possible:
                raise EventError("duplicate request already recorded")
            request.duplicate_possible = True

        elif isinstance(event, StopFill):
            self._nonempty_text(event.request_id, "request_id")
            self._positive_decimal(event.quantity, "quantity")
            self._positive_decimal(event.hypothetical_execution_price, "hypothetical_execution_price")
            request = self._requests.get(event.request_id)
            if request is None or request.status != "accepted":
                raise EventError("fill requires modeled accepted stop quantity")
            if event.quantity > request.remaining_accepted:
                raise EventError("fill exceeds remaining accepted quantity")
            if event.quantity > self._position:
                raise EventError("fill exceeds open position")
            if event.quantity == self._position:
                # On a full close, allocate the exact remaining ledger basis;
                # dividing a weighted basis first can leave rounding dust.
                pnl = event.hypothetical_execution_price * event.quantity - self._cost_basis
                cost_reduction = self._cost_basis
            else:
                average_cost = self._cost_basis / self._position
                pnl = (event.hypothetical_execution_price - average_cost) * event.quantity
                cost_reduction = average_cost * event.quantity
            # Compute the complete new ledger first so a Decimal exception
            # cannot partially apply a synthetic fill.
            new_realized_pnl = self._realized_pnl + pnl
            new_realized_loss = self._realized_loss + (-pnl if pnl < 0 else Decimal("0"))
            new_position = self._position - event.quantity
            new_cost_basis = self._cost_basis - cost_reduction
            new_remaining_accepted = request.remaining_accepted - event.quantity
            new_covered = self._covered - event.quantity
            self._realized_pnl = new_realized_pnl
            self._realized_loss = new_realized_loss
            self._position = new_position
            self._cost_basis = new_cost_basis
            request.remaining_accepted = new_remaining_accepted
            self._covered = new_covered
            if request.remaining_accepted == 0:
                request.status = "filled"

        self._last_sequence = event.sequence
        self._event_ids.add(event.event_id)
        snapshot = self.snapshot()
        self._history.append(snapshot)
        return snapshot

    def snapshot(self) -> Snapshot:
        """Classify the ledger under the same bounded Decimal context."""
        with _bounded_context():
            return self._snapshot()

    def _snapshot(self) -> Snapshot:
        return _build_snapshot(
            self._last_sequence, self._position, self._covered,
            self._realized_pnl, self._realized_loss, self._planned_risk,
            self._requests,
        )

    @property
    def history(self) -> tuple[Snapshot, ...]:
        return tuple(self._history)
