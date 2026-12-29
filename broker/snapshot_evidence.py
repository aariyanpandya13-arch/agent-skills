"""Offline-only structural evidence checks for caller-supplied DEMO-shaped data.

This module has no transport, credential, filesystem, network, broker, order, or
execution capability. A consistent result is never identity verification, an
atomic broker snapshot, or permission to trade. See docs/SNAPSHOT_EVIDENCE.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from broker_mapping import (
    AccountSummary,
    MappingContext,
    MappingError,
    PositionSnapshot,
    map_account_summary,
    map_open_positions,
)


SUMMARY_ROUTE = "/api/v0/equity/account/summary"
POSITIONS_ROUTE = "/api/v0/equity/positions"
ACTIVE_ORDERS_ROUTE = "/api/v0/equity/orders"
HISTORY_ROUTE = "/api/v0/equity/history/orders"
EXPECTED_ROUTES = (SUMMARY_ROUTE, POSITIONS_ROUTE, ACTIVE_ORDERS_ROUTE, HISTORY_ROUTE)

EVIDENCE_GAPS = (
    "All payloads, route labels, completeness flags, capture times, and manual assertions are caller-supplied; authenticity and DEMO provenance are unverified.",
    "Endpoint reads are non-atomic; matching or closely spaced caller timestamps cannot prove a coherent broker state.",
    "The positions endpoint has no account ID; same-account scope is only a manual assertion, not identity proof.",
    "History pagination completion and historical retention/completeness are not independently verified here.",
    "Order/fill ownership, fill cardinality, event ordering, and manual-versus-bot attribution are not established by structural checks.",
    "No protective-stop, atomic-entry, execution, broker-permission, or runtime-isolation evidence is produced.",
)


@dataclass(frozen=True)
class EndpointCapture:
    """One manually supplied endpoint payload and its asserted acquisition metadata."""

    route: str
    captured_at: datetime
    complete: bool
    payload: Any
    pages_seen: int = 1


@dataclass(frozen=True)
class ManualAssertions:
    """Explicit operator claims required for review; none are independently verified."""

    demo_environment_confirmed: bool
    account_identity_checked: bool
    same_account_for_all_endpoints: bool
    capture_times_are_acquisition_times: bool
    manual_activity_reviewed: bool


@dataclass(frozen=True)
class SnapshotEvidence:
    account: AccountSummary | None
    positions: PositionSnapshot | None
    active_order_count: int | None
    history_item_count: int | None
    capture_skew: timedelta | None
    issues: tuple[str, ...]
    evidence_gaps: tuple[str, ...] = EVIDENCE_GAPS
    status: str = "BLOCKED"
    verified: bool = False
    broker_verified: bool = False
    authorized: bool = False
    trade_permission: bool = False


def _is_utc(value: Any) -> bool:
    if type(value) is not datetime or value.tzinfo is None:
        return False
    try:
        return value.utcoffset() == timedelta(0)
    except Exception:
        return False


def _capture(value: Any, route: str, issues: list[str]) -> EndpointCapture | None:
    if type(value) is not EndpointCapture:
        issues.append("invalid_capture")
        return None
    if type(value.route) is not str or value.route != route:
        issues.append("route_mismatch")
    if type(value.complete) is not bool or value.complete is not True:
        issues.append("incomplete_" + route.rsplit("/", 1)[-1])
    if not _is_utc(value.captured_at):
        issues.append("invalid_capture_time")
    if type(value.pages_seen) is not int or value.pages_seen < 1:
        issues.append("invalid_page_count")
    if route != HISTORY_ROUTE and type(value.pages_seen) is int and value.pages_seen != 1:
        issues.append("unexpected_page_count")
    return value


def _valid_id(value: Any) -> bool:
    return type(value) is int and 0 < value <= 2**63 - 1


def _check_active_orders(payload: Any, issues: list[str]) -> int | None:
    if type(payload) is not list:
        issues.append("active_orders_not_array")
        return None
    seen: set[int] = set()
    for item in payload:
        if type(item) is not dict or not _valid_id(item.get("id")):
            issues.append("invalid_active_order_id")
            continue
        order_id = item["id"]
        if order_id in seen:
            issues.append("duplicate_active_order_id")
        seen.add(order_id)
    return len(payload)


def _check_history(payload: Any, issues: list[str]) -> int | None:
    if type(payload) is not list:
        issues.append("history_not_array")
        return None
    seen_fill_ids: set[int] = set()
    for item in payload:
        if type(item) is not dict or "order" not in item or "fill" not in item:
            issues.append("invalid_history_record")
            continue
        order, fill = item["order"], item["fill"]
        if (type(order) is not dict or not _valid_id(order.get("id")) or
                type(fill) is not dict or not _valid_id(fill.get("id"))):
            issues.append("invalid_history_order_or_fill_id")
            continue
        fill_id = fill["id"]
        if fill_id in seen_fill_ids:
            issues.append("duplicate_history_fill_id")
        seen_fill_ids.add(fill_id)
    return len(payload)


def evaluate_snapshot(
    *,
    context: MappingContext,
    assertions: ManualAssertions,
    summary: EndpointCapture,
    positions: EndpointCapture,
    active_orders: EndpointCapture,
    history: EndpointCapture,
    evaluated_at: datetime,
    max_age: timedelta,
    max_capture_skew: timedelta,
) -> SnapshotEvidence:
    """Check only caller data; never reads the broker or grants operational permission.

    The return value named ``CONSISTENT_UNVERIFIED`` means only that this bounded
    structural/freshness checklist found no issue in supplied data and assertions.
    It does not mean a broker snapshot is authentic, complete, atomic, or safe to trade.
    """
    issues: list[str] = []
    account = None
    mapped_positions = None
    active_count = None
    history_count = None
    skew = None

    if type(context) is not MappingContext:
        issues.append("invalid_mapping_context")
    if type(assertions) is not ManualAssertions:
        issues.append("missing_manual_assertions")
    else:
        if assertions.demo_environment_confirmed is not True:
            issues.append("demo_environment_not_manually_confirmed")
        if assertions.account_identity_checked is not True:
            issues.append("account_identity_not_manually_checked")
        if assertions.same_account_for_all_endpoints is not True:
            issues.append("account_scope_not_manually_confirmed")
        if assertions.capture_times_are_acquisition_times is not True:
            issues.append("capture_time_not_manually_confirmed")
        if assertions.manual_activity_reviewed is not True:
            issues.append("manual_activity_not_reviewed")

    summary_capture, positions_capture, active_orders_capture, history_capture = (
        _capture(summary, SUMMARY_ROUTE, issues),
        _capture(positions, POSITIONS_ROUTE, issues),
        _capture(active_orders, ACTIVE_ORDERS_ROUTE, issues),
        _capture(history, HISTORY_ROUTE, issues),
    )
    captures = (summary_capture, positions_capture, active_orders_capture, history_capture)
    if not _is_utc(evaluated_at):
        issues.append("invalid_evaluation_time")
    for label, duration in (("max_age", max_age), ("max_capture_skew", max_capture_skew)):
        if type(duration) is not timedelta or duration < timedelta(0):
            issues.append("invalid_" + label)

    good_times = [c.captured_at for c in captures
                  if c is not None and _is_utc(c.captured_at)]
    if len(good_times) == len(captures) and _is_utc(evaluated_at):
        skew = max(good_times) - min(good_times)
        if type(max_capture_skew) is timedelta and max_capture_skew >= timedelta(0):
            if skew > max_capture_skew:
                issues.append("capture_skew_exceeded")
        if type(max_age) is timedelta and max_age >= timedelta(0):
            for captured in good_times:
                age = evaluated_at - captured
                if age < timedelta(0):
                    issues.append("future_capture")
                elif age > max_age:
                    issues.append("stale_capture")

    if context is not None and type(context) is MappingContext and summary_capture is not None:
        try:
            account = map_account_summary(summary_capture.payload, context)
        except (MappingError, AttributeError, TypeError, ValueError):
            issues.append("account_summary_mapping_failed")
    if context is not None and type(context) is MappingContext and positions_capture is not None:
        try:
            account_currency = account.currency if account is not None else ""
            mapped_positions = map_open_positions(positions_capture.payload, context, account_currency)
        except (MappingError, AttributeError, TypeError, ValueError):
            issues.append("positions_mapping_failed")

    if active_orders_capture is not None:
        active_count = _check_active_orders(active_orders_capture.payload, issues)
    if history_capture is not None:
        history_count = _check_history(history_capture.payload, issues)

    unique_issues = tuple(dict.fromkeys(issues))
    status = "CONSISTENT_UNVERIFIED" if not unique_issues else "BLOCKED"
    return SnapshotEvidence(
        account=account,
        positions=mapped_positions,
        active_order_count=active_count,
        history_item_count=history_count,
        capture_skew=skew,
        issues=unique_issues,
        status=status,
    )
