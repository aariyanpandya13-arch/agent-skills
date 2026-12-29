"""Offline, fail-closed evidence join for demo preflight review.

This module evaluates only caller-supplied evidence envelopes. It does not
inspect a process, plugin, broker, account, strategy, or deployment and cannot
authorize trading. Even a complete set of positive claims yields REVIEW_ONLY.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any


REVIEW_ONLY = "REVIEW_ONLY"
TRADING_ENABLED = False  # Deliberately constant; no evidence can change this.

# Each evidence item must be bound to the relevant immutable review subjects.
# Values are supplied by the caller and remain unverified labels, not identity proof.
GATE_BINDINGS: dict[str, tuple[str, ...]] = {
    "demo_identity": ("environment", "account_ref"),
    "runtime_plugin_isolation": ("runtime_build", "plugin_hash"),
    "broker_snapshot": ("account_ref", "snapshot_id"),
    "position_protection": ("account_ref", "snapshot_id"),
    "order_protection_semantics": ("broker_api_version", "protection_model"),
    "strategy_evidence": ("strategy_version", "dataset_ref"),
    "audit_recovery": ("audit_checkpoint", "recovery_plan_version"),
    "approvals": ("approval_scope", "approval_ref"),
}

GATE_DESCRIPTIONS: dict[str, str] = {
    "demo_identity": "Demo environment/account identity evidence",
    "runtime_plugin_isolation": "Independent runtime and plugin isolation evidence",
    "broker_snapshot": "Complete and consistent broker snapshot evidence",
    "position_protection": "Evidence that no position is unprotected",
    "order_protection_semantics": "Safe order and protection semantics evidence",
    "strategy_evidence": "Reviewed strategy/evaluation evidence",
    "audit_recovery": "Audit, durable witness, and recovery evidence",
    "approvals": "Scoped, current human/independent approvals",
}

_REQUIRED_EVIDENCE_KEYS = {
    "gate", "claim", "observed_at", "expires_at", "provenance", "binding"
}
_REQUIRED_PROVENANCE_KEYS = {"source", "collector", "reference"}
_ALLOWED_CLAIMS = {"pass", "fail"}


def _parse_time(value: Any) -> datetime | None:
    """Parse an ISO-8601 timestamp only when it carries an explicit UTC offset."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _nonempty_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _envelope_error(item: Any) -> str | None:
    if not isinstance(item, Mapping) or set(item) != _REQUIRED_EVIDENCE_KEYS:
        return "Evidence must be an object with exactly the documented fields."
    claim = item.get("claim")
    if not _nonempty_text(claim) or claim not in _ALLOWED_CLAIMS:
        return "Claim must be the literal 'pass' or 'fail'."
    provenance = item.get("provenance")
    if (not isinstance(provenance, Mapping)
            or set(provenance) != _REQUIRED_PROVENANCE_KEYS
            or not all(_nonempty_text(provenance.get(k)) for k in _REQUIRED_PROVENANCE_KEYS)):
        return "Provenance must contain non-empty source, collector, and reference strings."
    binding = item.get("binding")
    if not isinstance(binding, Mapping) or not all(
            _nonempty_text(k) and _nonempty_text(v) for k, v in binding.items()):
        return "Binding must be an object of non-empty string keys and values."
    if _parse_time(item.get("observed_at")) is None or _parse_time(item.get("expires_at")) is None:
        return "Observed and expiry timestamps must be ISO-8601 with an explicit offset."
    return None


def _validate_gate(gate: str, records: list[Any], expected: Mapping[str, Any],
                   as_of: datetime | None) -> dict[str, Any]:
    base: dict[str, Any] = {
        "gate": gate,
        "description": GATE_DESCRIPTIONS[gate],
        "status": "missing",
        "claim": None,
        "verified": False,
        "reason": "No evidence supplied.",
        "provenance": None,
        "binding": None,
        "observed_at": None,
        "expires_at": None,
    }
    if not records:
        return base
    if len(records) != 1:
        base.update(status="malformed", reason="Exactly one evidence envelope per gate is required.")
        return base

    item = records[0]
    error = _envelope_error(item)
    if error:
        base.update(status="malformed", reason=error)
        return base

    # Safe after _envelope_error has checked the structure and timestamp syntax.
    claim = item["claim"]
    observed = _parse_time(item["observed_at"])
    expires = _parse_time(item["expires_at"])
    binding = item["binding"]
    base.update(
        claim=claim,
        provenance=dict(item["provenance"]),
        binding=dict(binding),
        observed_at=observed.isoformat(),
        expires_at=expires.isoformat(),
    )

    required = GATE_BINDINGS[gate]
    if any(not _nonempty_text(expected.get(key)) for key in required):
        base.update(status="malformed", reason="Assessment is missing a non-empty expected binding.")
        return base
    if any(binding.get(key) != expected.get(key) for key in required):
        base.update(status="binding_mismatch", reason="Evidence binding does not match the assessment context.")
        return base
    if observed > as_of:
        base.update(status="malformed", reason="Evidence observation is later than the assessment time.")
        return base
    if expires <= observed:
        base.update(status="malformed", reason="Evidence expiry must be later than its observation time.")
        return base
    if expires <= as_of:
        base.update(status="expired", reason="Evidence has expired by the assessment time.")
        return base
    if claim == "fail":
        base.update(status="claimed_fail", reason="The supplied evidence explicitly claims failure; claim is unverified.")
        return base
    if gate == "runtime_plugin_isolation":
        base.update(
            status="external_review_required",
            reason=("A caller claim cannot inspect or prove the independent runtime/plugin boundary; "
                    "external deployment review is required."),
        )
        return base
    base.update(
        status="claimed_pass_unverified",
        reason="Fresh, bound positive claim received; its truth and source have not been verified.",
    )
    return base


def assess_preflight(
    evidence: Iterable[Mapping[str, Any]] | None,
    *,
    assessment_id: str,
    as_of: str | datetime,
    expected_bindings: Mapping[str, Any],
) -> dict[str, Any]:
    """Join one evidence envelope per gate into a review-only assessment.

    ``expected_bindings`` and each evidence envelope are caller input. The
    function validates shape, freshness, and matching labels only; it does not
    authenticate provenance or establish real-world facts. No network, broker,
    filesystem, account, or plugin access is performed.
    """
    if isinstance(as_of, datetime):
        effective_time = as_of.astimezone(timezone.utc) if as_of.tzinfo else None
    else:
        effective_time = _parse_time(as_of)
    if effective_time is not None:
        effective_time = effective_time.astimezone(timezone.utc)

    context_ok = _nonempty_text(assessment_id) and isinstance(expected_bindings, Mapping)
    context = expected_bindings if isinstance(expected_bindings, Mapping) else {}
    buckets: dict[str, list[Any]] = {name: [] for name in GATE_BINDINGS}
    input_errors: list[str] = []
    if evidence is not None:
        try:
            for item in evidence:
                if not isinstance(item, Mapping) or not _nonempty_text(item.get("gate")):
                    input_errors.append("Ignored an evidence item without a recognized gate name.")
                    continue
                gate = item.get("gate")
                if not _nonempty_text(gate):
                    input_errors.append("Ignored an evidence item without a recognized gate name.")
                    continue
                if gate not in buckets:
                    input_errors.append("Ignored evidence for an unknown gate.")
                    continue
                buckets[gate].append(item)
        except TypeError:
            input_errors.append("Evidence collection is not iterable.")

    results = []
    for gate in GATE_BINDINGS:
        if effective_time is None or not context_ok:
            result = {
                "gate": gate,
                "description": GATE_DESCRIPTIONS[gate],
                "status": "malformed",
                "claim": None,
                "verified": False,
                "reason": "Assessment time, ID, or expected-binding object is invalid.",
                "provenance": None,
                "binding": None,
                "observed_at": None,
                "expires_at": None,
            }
        else:
            result = _validate_gate(gate, buckets[gate], context, effective_time)
        results.append(result)

    all_claims_present_and_positive = all(
        row["status"] in {"claimed_pass_unverified", "external_review_required"}
        for row in results
    )
    return {
        "assessment_id": assessment_id if _nonempty_text(assessment_id) else None,
        "as_of": effective_time.isoformat() if effective_time else None,
        "mode": REVIEW_ONLY,
        "readiness": REVIEW_ONLY,
        "actual_state_verified": False,
        "evidence_claims_verified": False,
        "claims_cover_all_gates": all_claims_present_and_positive,
        "trading_enabled": False,
        "orders_allowed": False,
        "gates": results,
        "input_errors": input_errors,
        "limitations": [
            "Evidence and provenance are caller-supplied and unauthenticated.",
            "This assessment checks envelopes, expiry, and binding labels only; it does not inspect real state.",
            "Runtime/plugin isolation cannot be introspected here and requires independent external review.",
            "This output is review material, not authorization; trading is hard-disabled by construction.",
        ],
    }
