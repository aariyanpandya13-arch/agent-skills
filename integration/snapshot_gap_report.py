"""Offline gap-only bridge from a mock/read-only demo snapshot to research/risk.

This module never authenticates, fetches data, asserts completeness, or produces
an input accepted by the trading/risk pipeline. It reports what the current
snapshot does and does not contain, while preserving its UNVERIFIED status.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from broker_mapping.mapping import AccountSummary, Position, PositionSnapshot
from reader.demo_snapshot import INTERVAL, Snapshot, snapshot_orders_are_well_formed


# These are requirements of research.hypothetical_decision.NormalizedAccountSnapshot
# and its composed risk/budget guards. Snapshot fields cannot manufacture them.
RISK_STATE_GAPS = (
    "authoritative account identity, DEMO provenance, and verified same-account scope",
    "daily opening equity for the UTC trading day",
    "durable peak equity/high-water mark and drawdown-halt latch/reset state",
    "daily realized P&L and a complete, attributed fill ledger",
    "consecutive-loss count from an attributable, complete trade history",
    "confirmed GBP equity scope and any required FX conversion evidence",
    "complete holdings and working-order scope, including broker/manual activity attribution",
    "fresh independent quote for the selected symbol, aligned with account-state capture",
)
RESEARCH_INPUT_GAPS = (
    "locally supplied, validated historical series and benchmark on which to run the offline research pipeline",
    "a frozen, reviewed parameter set and a separately sourced current quote for any hypothetical assessment",
)


@dataclass(frozen=True)
class Finding:
    code: str
    detail: str


@dataclass(frozen=True)
class SnapshotGapReport:
    """Descriptive checklist only; both downstream readiness flags are always false."""

    status: str
    snapshot_shape_accepted: bool
    snapshot_remains_unverified: bool
    capture_locally_plausible: bool
    summary_value_present: bool
    position_values_present: bool
    open_orders_present: bool
    findings: tuple[Finding, ...]
    missing_risk_state: tuple[str, ...]
    missing_research_inputs: tuple[str, ...]
    may_feed_risk_pipeline: bool = False
    may_feed_hypothetical_assessment: bool = False


def _utc(value: Any) -> bool:
    if type(value) is not datetime or value.tzinfo is None:
        return False
    try:
        return value.utcoffset() == timedelta(0)
    except Exception:
        return False


def _finite_decimal(value: Any, *, nonnegative: bool = False) -> bool:
    if type(value) is not Decimal or not value.is_finite():
        return False
    return not nonnegative or value >= 0


def build_gap_report(snapshot: Any, *, now_utc: datetime) -> SnapshotGapReport:
    """Inspect a supplied snapshot without upgrading its evidence or creating state.

    ``now_utc`` is supplied by the caller (not sourced or trusted here). Its use
    supports only a local capture-age sanity check. No IDs, prices, holdings, order
    details, credentials, or raw payloads are copied into the returned report.
    """
    findings: list[Finding] = []
    if type(snapshot) is not Snapshot:
        return SnapshotGapReport(
            status="BLOCKED_INVALID_INPUT", snapshot_shape_accepted=False,
            snapshot_remains_unverified=True, capture_locally_plausible=False,
            summary_value_present=False, position_values_present=False,
            open_orders_present=False,
            findings=(Finding("invalid_snapshot_type", "Expected the read-only Snapshot record; no input was accepted."),),
            missing_risk_state=RISK_STATE_GAPS,
            missing_research_inputs=RESEARCH_INPUT_GAPS,
        )

    orders_shape_ok = snapshot_orders_are_well_formed(snapshot.open_orders)
    shape_ok = (
        type(snapshot.account) is AccountSummary
        and type(snapshot.positions) is PositionSnapshot
        and type(snapshot.positions.positions) is tuple
        and orders_shape_ok
        and type(snapshot.captured_at) is tuple
    )
    if not shape_ok:
        findings.append(Finding("invalid_snapshot_shape", "Snapshot fields do not match the expected immutable record shapes."))

    # The reader intentionally never raises any of these claims. Treat any such
    # value as suspicious caller mutation/construction, not as evidence.
    account_flags_ok = (
        type(snapshot.account) is not AccountSummary
        or (snapshot.account.verified is False and snapshot.account.authorized is False)
    )
    position_flags_ok = (
        type(snapshot.positions) is not PositionSnapshot
        or (snapshot.positions.verified is False and snapshot.positions.authorized is False)
    )
    rows_well_typed = (
        type(snapshot.positions) is not PositionSnapshot
        or all(type(p) is Position for p in snapshot.positions.positions)
    )
    unverified_markers_ok = (
        snapshot.status == "UNVERIFIED"
        and snapshot.schema_verified is False
        and snapshot.freshness_verified is False
        and snapshot.demo_identity_verified is False
        and snapshot.history_complete is False
        and snapshot.orders_authorized is False
        and account_flags_ok and position_flags_ok and rows_well_typed
    )
    if not unverified_markers_ok:
        findings.append(Finding("unexpected_verification_marker", "Unexpected verification/authorization marker; refusing to rely on it."))
    if type(snapshot.changed_during_capture) is not bool:
        findings.append(Finding("invalid_change_marker", "Capture-change marker is not a plain boolean."))
    elif snapshot.changed_during_capture:
        findings.append(Finding("changed_during_capture", "Repeated reads differed; snapshot is not a stable even at the structural level."))

    times = snapshot.captured_at if type(snapshot.captured_at) is tuple else ()
    # Reader timestamps are grouped by endpoint: first-pass summary/positions/
    # orders, then second-pass summary/positions/orders. Check each endpoint's
    # own second observation against its first; the grouped tuple is not globally
    # chronological when endpoint polling intervals differ.
    time_ok = (
        _utc(now_utc) and len(times) == 6 and all(_utc(t) for t in times)
        and all(
            times[index] + INTERVAL[endpoint] <= times[index + 3]
            for index, endpoint in enumerate(("summary", "positions", "orders"))
        )
    )
    if time_ok:
        age = now_utc - max(times)
        span = max(times) - min(times)
        time_ok = timedelta(0) <= age <= timedelta(seconds=15) and span <= timedelta(seconds=12)
    if not time_ok:
        findings.append(Finding("capture_time_not_locally_plausible", "Six UTC observations with each endpoint meeting its configured repeat interval, a non-future capture, age ≤15s, and span ≤12s are required for this limited sanity check."))

    account = snapshot.account if type(snapshot.account) is AccountSummary else None
    positions = snapshot.positions if type(snapshot.positions) is PositionSnapshot else None
    summary_present = bool(
        account is not None and account.currency == "GBP"
        and _finite_decimal(account.total_value, nonnegative=True)
        and _finite_decimal(account.investments_current_value, nonnegative=True)
    )
    if not summary_present:
        findings.append(Finding("account_value_unavailable", "A GBP summary with finite non-negative total and investment values is absent."))
    position_values = bool(
        positions is not None and type(positions.positions) is tuple and all(
            type(p) is Position
            and _finite_decimal(p.wallet_current_value, nonnegative=True)
            and p.wallet_currency == "GBP"
            for p in positions.positions
        )
    )
    if not position_values:
        findings.append(Finding("position_valuation_unavailable", "One or more position values are missing, invalid, or not in the account wallet currency."))
    orders_present = orders_shape_ok
    if not orders_present:
        findings.append(Finding("open_orders_unavailable", "An immutable, schema-checked open-order collection is absent or malformed."))

    # Keep the positive observations explicitly descriptive: they are payload
    # presence, never verified valuation, freshness, identity, or risk state.
    findings.extend((
        Finding("not_connected_to_risk_state", "The snapshot does not contain the historical and durable risk fields needed by the existing risk guard."),
        Finding("research_is_separate", "The offline research pipeline consumes local market-history inputs; this broker snapshot supplies neither history nor a validated signal."),
        Finding("no_downstream_authorization", "This report does not construct NormalizedAccountSnapshot, a risk approval, a trade plan, or permission to place orders."),
    ))
    return SnapshotGapReport(
        status="GAPS_FOUND", snapshot_shape_accepted=shape_ok,
        snapshot_remains_unverified=True,
        capture_locally_plausible=bool(shape_ok and time_ok and snapshot.changed_during_capture is False and unverified_markers_ok),
        summary_value_present=summary_present,
        position_values_present=position_values,
        open_orders_present=orders_present,
        findings=tuple(findings),
        missing_risk_state=RISK_STATE_GAPS,
        missing_research_inputs=RESEARCH_INPUT_GAPS,
    )


__all__ = ["Finding", "SnapshotGapReport", "RISK_STATE_GAPS", "RESEARCH_INPUT_GAPS", "build_gap_report"]
