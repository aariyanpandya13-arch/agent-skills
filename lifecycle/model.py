"""Pure synthetic event validator for order lifecycle and reported protection.

This module intentionally has no broker, network, filesystem, credential, or order
submission/cancellation interface. Inputs are caller-authored normalized test events;
validation cannot establish that an event happened, that a feed is complete, or that a
reported protective quantity is active/effective. Every evaluation denies trading.
"""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Optional, Tuple


@dataclass(frozen=True)
class Event:
    """One synthetic event. sequence must be contiguous from 1 within this event tuple.

    Kinds: ORDER_OPENED(quantity=requested), ENTRY_FILL(quantity=fill delta),
    ENTRY_REJECTED(quantity=None), ENTRY_TIMEOUT(quantity=None), and
    PROTECTION_COVERAGE(quantity=absolute reported protected quantity). Optional
    event_id values provide source identity and must be unique within the tuple.
    """
    sequence: int
    order_id: str
    kind: str
    quantity: Optional[Decimal] = None
    # Optional source identity lets repeated reports be distinguished from separate events.
    # Without one, identical semantic events in one tuple are treated as ambiguous duplicates.
    event_id: Optional[str] = None


@dataclass(frozen=True)
class Issue:
    code: str
    detail: str


@dataclass(frozen=True)
class Evaluation:
    order_id: Optional[str]
    entry_state: str
    requested_quantity: Optional[Decimal]
    filled_quantity: Decimal
    remaining_quantity: Optional[Decimal]
    reported_protected_quantity: Optional[Decimal]
    coverage_gap: Optional[Decimal]
    protection_status: str
    issues: Tuple[Issue, ...]
    halt_latched: bool
    trade_permission: bool = False
    broker_verified: bool = False
    label: str = "SYNTHETIC/UNVERIFIED"


def _valid_decimal(value: object, *, positive: bool = False) -> bool:
    if type(value) is not Decimal or not value.is_finite():
        return False
    parts = value.as_tuple()
    # Bound scale/precision so arithmetic remains exact in a private context.
    if len(parts.digits) > 28 or parts.exponent < -100 or value.adjusted() > 100:
        return False
    return value > 0 if positive else value >= 0


def _failed(detail: str) -> Evaluation:
    return Evaluation(None, "UNKNOWN", None, Decimal(0), None, None, None,
                      "UNVERIFIABLE", (Issue("invalid_input", detail),), True)


def evaluate(events: Tuple[Event, ...], *, prior_halt: bool = False) -> Evaluation:
    """Evaluate a finite synthetic event tuple; malformed/ambiguous input latches halt.

    A latched halt is never cleared by later events or by passing a false prior_halt.
    In particular, a timeout remains ambiguous even if later synthetic events arrive.
    This is a consistency exercise only, not a readiness check or execution policy.
    """
    if type(prior_halt) is not bool:
        return _failed("prior_halt must be a boolean.")
    if type(events) is not tuple:
        return _failed("events must be an exact finite tuple; generators and live feeds are refused.")
    if any(type(event) is not Event for event in events):
        return _failed("every event must be an exact lifecycle.Event value.")

    issues = []
    halt = prior_halt
    order_id = None
    state = "NOT_SEEN"
    requested = None
    filled = Decimal(0)
    protected = None
    saw_protection = False

    def add(code: str, detail: str) -> None:
        nonlocal halt
        issues.append(Issue(code, detail))
        halt = True

    def quantity_required(event: Event, *, positive: bool) -> bool:
        if not _valid_decimal(event.quantity, positive=positive):
            add("invalid_quantity", f"Sequence {event.sequence}: {event.kind} quantity is invalid.")
            return False
        return True

    # A caller-provided prior halt means this evaluation cannot advance the lifecycle.
    # Also reject indistinguishable repeated reports up front: sequence numbers alone do
    # not prove that a fill/report was not replayed. Distinct event IDs disambiguate them.
    seen_event_ids = set()
    seen_legacy_events = set()
    if not prior_halt:
        for expected, event in enumerate(events, start=1):
            if type(event.sequence) is not int or event.sequence != expected:
                add("sequence_gap_or_conflict", f"Expected synthetic sequence {expected}.")
                break
        for event in events:
            if type(event.event_id) is str and event.event_id:
                if event.event_id in seen_event_ids:
                    add("duplicate_event", "A source event ID was repeated; replay is ambiguous.")
                    break
                seen_event_ids.add(event.event_id)
            elif (event.event_id is None and type(event.kind) is str
                  and event.kind in {"ENTRY_FILL", "PROTECTION_COVERAGE"}
                  and type(event.order_id) is str):
                quantity_key = event.quantity if type(event.quantity) is Decimal else (type(event.quantity), id(event.quantity))
                fingerprint = (event.order_id, event.kind, quantity_key)
                if fingerprint in seen_legacy_events:
                    add("ambiguous_duplicate_event", "Identical events without source IDs cannot be distinguished from replay.")
                    break
                seen_legacy_events.add(fingerprint)

    for index, event in enumerate(events, start=1):
        # Once any safety issue latches, subsequent observations cannot mutate this result.
        if halt:
            if index <= len(events):
                issues.append(Issue("events_ignored_after_halt", "Later events were ignored after the safety halt latched."))
            break
        # The caller's sequence is only a synthetic ordering claim; gaps are ambiguous.
        if type(event.sequence) is not int or event.sequence != index:
            add("sequence_gap_or_conflict", f"Expected synthetic sequence {index}.")
            break
        if type(event.kind) is not str:
            add("invalid_event_kind", f"Sequence {index}: event kind must be plain text.")
            break
        if event.event_id is not None and (type(event.event_id) is not str or not event.event_id.strip()):
            add("invalid_event_id", f"Sequence {index}: event ID must be nonempty plain text when supplied.")
            break
        if type(event.order_id) is not str or not event.order_id.strip():
            add("invalid_order_id", f"Sequence {index}: order ID is empty or invalid.")
            break
        if order_id is None:
            if event.kind != "ORDER_OPENED":
                add("event_before_open", "The first event must be ORDER_OPENED.")
                break
            order_id = event.order_id
        elif event.order_id != order_id:
            add("multiple_order_ids", "This evaluator accepts one synthetic entry order only.")
            break

        if event.kind not in {"ORDER_OPENED", "ENTRY_FILL", "ENTRY_REJECTED",
                              "ENTRY_TIMEOUT", "PROTECTION_COVERAGE"}:
            add("unknown_event", f"Sequence {index}: unknown lifecycle event kind.")
            break

        if event.kind == "ORDER_OPENED":
            if state != "NOT_SEEN":
                add("duplicate_open", "ORDER_OPENED was repeated or contradicted an existing state.")
                break
            if not quantity_required(event, positive=True):
                break
            requested = event.quantity
            state = "OPEN"
            continue

        if state == "NOT_SEEN":
            add("event_before_open", f"{event.kind} appeared before ORDER_OPENED.")
            break

        if event.kind == "ENTRY_FILL":
            if state not in {"OPEN", "PARTIALLY_FILLED"}:
                add("fill_after_terminal_or_timeout", "A fill after terminal/unknown state is contradictory or unresolved.")
                break
            if not quantity_required(event, positive=True):
                break
            assert requested is not None
            with localcontext() as context:
                context.prec = 256
                new_filled = filled + event.quantity
            if new_filled > requested:
                add("overfill", "Cumulative synthetic fills exceed requested quantity.")
                break
            filled = new_filled
            state = "FILLED" if filled == requested else "PARTIALLY_FILLED"
            if not saw_protection or protected is None or protected < filled:
                add("uncovered_fill", "A reported fill is not covered by an already reported equal-or-greater protective quantity; later coverage cannot clear this halt.")
            continue

        if event.kind == "ENTRY_REJECTED":
            if event.quantity is not None:
                add("unexpected_quantity", "ENTRY_REJECTED must not carry a quantity.")
                break
            if state != "OPEN" or filled != 0:
                add("reject_after_fill_or_terminal", "Rejection after a fill or terminal state has unresolved semantics.")
                break
            state = "REJECTED"
            continue

        if event.kind == "ENTRY_TIMEOUT":
            if event.quantity is not None:
                add("unexpected_quantity", "ENTRY_TIMEOUT must not carry a quantity.")
                break
            if state not in {"OPEN", "PARTIALLY_FILLED"}:
                add("timeout_after_terminal", "Timeout after a terminal state is contradictory.")
                break
            state = "TIMED_OUT_UNKNOWN"
            add("timeout_ambiguous", "Timeout does not establish whether, when, or how much filled; state remains unknown and latched.")
            continue

        # A protective report is a separate observation, never an execution event.
        if event.kind == "PROTECTION_COVERAGE":
            if not quantity_required(event, positive=False):
                break
            if state == "REJECTED" and event.quantity != 0:
                add("protection_without_entry_fill", "Positive protection report conflicts with a zero-fill rejection in this single-order model.")
                break
            if state != "TIMED_OUT_UNKNOWN" and event.quantity > filled:
                add("protection_exceeds_known_fill", "Reported protection exceeds known filled quantity; do not infer attached-order semantics.")
                break
            protected = event.quantity
            saw_protection = True
            if state == "TIMED_OUT_UNKNOWN":
                # A later report cannot bound fills potentially hidden by the timeout.
                add("coverage_unverifiable_after_timeout", "Reported protection cannot resolve the unknown execution outcome after timeout.")
            elif protected < filled:
                add("coverage_shortfall", "Reported protective quantity is below known filled quantity.")
            continue

    if state in {"OPEN", "PARTIALLY_FILLED"}:
        add("entry_still_open", "The synthetic entry remains open or partially filled; its future outcome is unresolved.")

    remaining = None
    if requested is not None and state in {"OPEN", "PARTIALLY_FILLED"}:
        with localcontext() as context:
            context.prec = 256
            remaining = requested - filled
    elif state in {"FILLED", "REJECTED"}:
        remaining = Decimal(0)
    # A timed-out order's remaining quantity is intentionally unknown.

    if state == "TIMED_OUT_UNKNOWN":
        gap = None
        protection_status = "UNVERIFIABLE_AFTER_TIMEOUT"
    elif not saw_protection:
        gap = filled if filled > 0 else None
        protection_status = "NOT_REPORTED"
    else:
        with localcontext() as context:
            context.prec = 256
            gap = max(Decimal(0), filled - protected)
        protection_status = "REPORTED_MATCH" if gap == 0 else "REPORTED_SHORTFALL"

    return Evaluation(order_id, state, requested, filled, remaining, protected, gap,
                      protection_status, tuple(issues), halt, False, False,
                      "SYNTHETIC/UNVERIFIED")
