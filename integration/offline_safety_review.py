"""Offline, read-only join of local safety-review components.

This is descriptive review glue, not an authorization or readiness signal. The
snapshot may come from the bounded DemoSnapshotCollector, but remains
UNVERIFIED. Endpoint payloads and all preflight envelopes are caller-supplied;
no broker, filesystem, network, account, order, or execution access occurs.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from broker.snapshot_evidence import SnapshotEvidence, evaluate_snapshot
from integration.snapshot_gap_report import SnapshotGapReport, build_gap_report
from safety.preflight_evidence import assess_preflight


SNAPSHOT_VALIDATION_FIELDS = frozenset({
    "context", "assertions", "summary", "positions", "active_orders", "history",
    "evaluated_at", "max_age", "max_capture_skew",
})


@dataclass(frozen=True)
class OfflineSafetyReview:
    """Compact status-only join; never carries account or order payloads."""

    status: str
    snapshot_gap_status: str
    snapshot_shape_accepted: bool
    snapshot_remains_unverified: bool
    snapshot_capture_locally_plausible: bool
    snapshot_evidence_status: str
    snapshot_evidence_issues: tuple[str, ...]
    preflight_gate_statuses: tuple[str, ...]
    preflight_claims_cover_all_gates: bool
    preflight_input_errors: tuple[str, ...]
    blockers: tuple[str, ...]
    actual_state_verified: bool = False
    evidence_claims_verified: bool = False
    trading_enabled: bool = False
    orders_allowed: bool = False


def _blocked_snapshot_evidence(issue: str) -> SnapshotEvidence:
    # The imported type itself defaults to non-authorization. Values are absent;
    # the stable issue code avoids leaking malformed caller payloads.
    return SnapshotEvidence(
        account=None, positions=None, active_order_count=None, history_item_count=None,
        capture_skew=None, issues=(issue,), status="BLOCKED", verified=False,
        broker_verified=False, authorized=False, trade_permission=False,
    )


def review_offline_safety(
    snapshot: Any,
    *,
    snapshot_validation: Mapping[str, Any] | None,
    preflight_evidence: Any,
    assessment_id: str,
    as_of: str | datetime,
    expected_bindings: Mapping[str, Any],
    now_utc: datetime,
) -> OfflineSafetyReview:
    """Join three local checks without upgrading any claim to a verified fact.

    ``snapshot`` is ordinarily a ``DemoSnapshotCollector`` result, possibly from
    a synthetic transport. ``snapshot_validation`` must be the exact argument
    bundle for ``broker.snapshot_evidence.evaluate_snapshot``. The two sources
    are kept separate on purpose: collector output is not proof of authenticated
    endpoint acquisition, history completeness, or broker identity.

    Bad or missing component input is converted into a blocked component result;
    unexpected exceptions are fail-closed and exposed only as stable issue codes.
    The top-level status is deliberately always ``REVIEW_ONLY`` and both trading
    permission flags are immutable false defaults.
    """
    try:
        gap: SnapshotGapReport = build_gap_report(snapshot, now_utc=now_utc)
    except Exception:
        # Do not include exception text: it may contain caller-owned data. The
        # invalid-input sentinel forces the existing gap reporter's early exit.
        try:
            gap = build_gap_report(None, now_utc=datetime(1970, 1, 1, tzinfo=timezone.utc))
        except Exception:
            # Last-resort stable report for a broken dependency or clock type.
            gap = SnapshotGapReport(
                status="BLOCKED_INVALID_SNAPSHOT", snapshot_shape_accepted=False,
                snapshot_remains_unverified=True, capture_locally_plausible=False,
                summary_value_present=False, position_values_present=False,
                open_orders_present=False, findings=(), missing_risk_state=(),
                missing_research_inputs=(),
            )

    if type(snapshot_validation) is dict and set(snapshot_validation) == SNAPSHOT_VALIDATION_FIELDS:
        try:
            checked = evaluate_snapshot(**snapshot_validation)
            if type(checked) is not SnapshotEvidence:
                checked = _blocked_snapshot_evidence("invalid_snapshot_evidence_result")
        except Exception:
            checked = _blocked_snapshot_evidence("snapshot_evidence_evaluation_failed")
    else:
        checked = _blocked_snapshot_evidence("missing_or_malformed_snapshot_validation_input")

    # Restrict this integration's accepted collection types. The underlying
    # gate remains responsible for all envelope, expiry, binding and claim checks.
    if preflight_evidence is not None and type(preflight_evidence) not in (list, tuple):
        safe_evidence = None
        preflight_collection_error = "invalid_preflight_evidence_collection"
    else:
        safe_evidence = preflight_evidence
        preflight_collection_error = None
    try:
        preflight = assess_preflight(
            safe_evidence,
            assessment_id=assessment_id,
            as_of=as_of,
            expected_bindings=expected_bindings,
        )
        gate_statuses = tuple(
            f"{row.get('gate', 'unknown')}={row.get('status', 'malformed')}"
            for row in preflight.get("gates", ())
            if isinstance(row, Mapping)
        )
        input_errors = tuple(str(error) for error in preflight.get("input_errors", ()))
        preflight_covers = preflight.get("claims_cover_all_gates") is True
    except Exception:
        gate_statuses = ()
        input_errors = ("preflight_assessment_failed",)
        preflight_covers = False
    if preflight_collection_error:
        input_errors += (preflight_collection_error,)

    blockers: list[str] = []
    # ``GAPS_FOUND`` is the normal status even for a structurally accepted
    # snapshot: the gap report always lists absent risk/research state. Only a
    # malformed shape or implausible capture makes the snapshot unavailable to
    # this descriptive review. The snapshot remains unverified either way.
    if (
        not gap.snapshot_shape_accepted
        or not gap.capture_locally_plausible
        or not gap.summary_value_present
        or not gap.position_values_present
        or not gap.open_orders_present
    ):
        blockers.append("snapshot_unavailable_or_invalid")
    if gap.snapshot_remains_unverified:
        blockers.append("snapshot_is_unverified")
    if checked.status != "CONSISTENT_UNVERIFIED":
        blockers.extend("snapshot_evidence:" + issue for issue in checked.issues)
    if not preflight_covers:
        blockers.append("preflight_gates_incomplete_or_nonpositive")
    if any("=claimed_pass_unverified" in status or "=external_review_required" in status
           for status in gate_statuses):
        blockers.append("preflight_claims_are_unverified")
    if input_errors:
        blockers.extend("preflight_input:" + error for error in input_errors)

    return OfflineSafetyReview(
        status="REVIEW_ONLY",
        snapshot_gap_status=gap.status,
        snapshot_shape_accepted=gap.snapshot_shape_accepted,
        snapshot_remains_unverified=gap.snapshot_remains_unverified,
        snapshot_capture_locally_plausible=gap.capture_locally_plausible,
        snapshot_evidence_status=checked.status,
        snapshot_evidence_issues=tuple(checked.issues),
        preflight_gate_statuses=gate_statuses,
        preflight_claims_cover_all_gates=preflight_covers,
        preflight_input_errors=input_errors,
        blockers=tuple(dict.fromkeys(blockers)),
    )
