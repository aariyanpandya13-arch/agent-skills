"""Offline synthetic stop fault model; not broker behavior."""
from decimal import Decimal
from typing import Dict, List
from .events import *
from .events import _Request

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
        # Reject ints, strings, floats, NaN, and infinities: callers must make
        # exact Decimal intent explicit rather than inherit binary rounding.
        if type(value) is not Decimal or not value.is_finite() or value <= 0:
            raise EventError(f"{name} must be a finite, positive Decimal")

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
        """Validate then apply one event; rejected input leaves state unchanged."""
        self._validate_envelope(event)

        if isinstance(event, EntryFill):
            self._positive_decimal(event.quantity, "quantity")
            self._positive_decimal(event.hypothetical_price, "hypothetical_price")
            # Stage every calculation before committing: Decimal context traps
            # (or arithmetic failures) must not leave a half-applied event.
            new_position = self._position + event.quantity
            new_cost_basis = self._cost_basis + event.quantity * event.hypothetical_price
            new_planned_risk = self._planned_risk + event.quantity * self._planned_risk_per_unit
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
        unresolved = any(
            req.duplicate_possible or req.status in ("submitted", "delayed", "ambiguous")
            for req in self._requests.values()
        )
        if unresolved:
            status = ExposureStatus.UNCERTAIN
        elif self._position == 0:
            status = ExposureStatus.FLAT
        elif self._covered >= self._position:
            status = ExposureStatus.COVERAGE_MATCHED
        else:
            status = ExposureStatus.UNPROTECTED
        return Snapshot(
            sequence=self._last_sequence,
            position_quantity=self._position,
            stop_covered_quantity=self._covered,
            exposure_status=status,
            realized_pnl=self._realized_pnl,
            realized_loss=self._realized_loss,
            planned_risk=self._planned_risk,
            realized_loss_exceeds_planned_risk=self._realized_loss > self._planned_risk,
            authorized=False,
        )

    @property
    def history(self) -> tuple[Snapshot, ...]:
        return tuple(self._history)
