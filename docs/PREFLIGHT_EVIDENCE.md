# Offline demo preflight evidence join

**Status: review material only. This component never enables trading.** It consumes caller-supplied envelopes and checks their shape, freshness, and binding labels. It cannot authenticate the source, verify a claim, access an account, inspect the deployed runtime/plugin, or determine that a broker state is true. Even if every supplied claim is positive, the result is always `REVIEW_ONLY`, `trading_enabled: false`, and `orders_allowed: false`.

This is an offline review aid, not a control plane, authorization, broker integration, or substitute for the blockers in [SAFETY_GATES.md](SAFETY_GATES.md). It makes no network calls and does not read credentials, user data, or local runtime state.

## Gates joined

Exactly one evidence envelope is required for each of these gates:

| Gate | Minimum context binding labels | What a positive claim says (not proves) |
|---|---|---|
| `demo_identity` | `environment`, `account_ref` | Review evidence concerns the named demo context |
| `runtime_plugin_isolation` | `runtime_build`, `plugin_hash` | Isolation evidence concerns the named build/artifact |
| `broker_snapshot` | `account_ref`, `snapshot_id` | Snapshot completeness/consistency was assessed |
| `position_protection` | `account_ref`, `snapshot_id` | No unprotected position was reported for that snapshot |
| `order_protection_semantics` | `broker_api_version`, `protection_model` | Order/protection behavior was reviewed for the named model |
| `strategy_evidence` | `strategy_version`, `dataset_ref` | Strategy evaluation evidence was reviewed |
| `audit_recovery` | `audit_checkpoint`, `recovery_plan_version` | Audit and recovery evidence was reviewed |
| `approvals` | `approval_scope`, `approval_ref` | A scoped approval record was supplied |

The two expected context labels for each gate must be present in `expected_bindings`. Evidence must carry those same labels and values. Use opaque, non-sensitive references; do not include credentials, keys, personal data, or large broker payloads. Labels prevent accidental cross-assessment joins; they do **not** prove identity or data integrity.

## Evidence envelope

Call `safety.preflight_evidence.assess_preflight(evidence, assessment_id=..., as_of=..., expected_bindings=...)` from an offline caller. `as_of` must be an ISO-8601 timestamp with an explicit offset (or a timezone-aware `datetime`). Each item has exactly this structure:

```python
{
    "gate": "broker_snapshot",
    "claim": "pass",  # only the literal "pass" or "fail"
    "observed_at": "2026-12-24T20:00:00Z",
    "expires_at": "2026-12-24T22:00:00Z",
    "provenance": {
        "source": "sanitized-review-record",
        "collector": "reviewer-reference",
        "reference": "evidence-record-reference"
    },
    "binding": {
        "account_ref": "opaque-demo-account-ref",
        "snapshot_id": "snapshot-reference"
    }
}
```

Both timestamps need an explicit timezone; expiry must be after observation and after assessment time, and observation may not be in the future. Provenance strings and binding values are recorded as supplied—not authenticated. An absent, duplicate, malformed, stale, future, or mismatched envelope fails closed for its gate. Unknown gates are ignored and reported in `input_errors`; they never satisfy a required gate. A `fail` claim remains a failure claim.

## Reading the result

- `claimed_pass_unverified` means only that a structurally valid, fresh, context-matching positive claim was received. It does not mean the gate passed in reality.
- `external_review_required` is always the result for a fresh positive `runtime_plugin_isolation` claim. Python cannot introspect or attest the independent deployed host, plugin, credentials, egress policy, or alternate routes. Independent deployment verification remains mandatory; a caller flag cannot override it.
- `missing`, `malformed`, `expired`, `binding_mismatch`, or `claimed_fail` must not be treated as ready.
- `claims_cover_all_gates` means only that each gate got a fresh, bound, positive-shaped claim (including the external-review-required gate). It is deliberately not a readiness result.
- `actual_state_verified`, `evidence_claims_verified`, and each gate's `verified` are always false. `mode` and `readiness` are always `REVIEW_ONLY`. Trading/order booleans are hard-coded false and are not derived from evidence.

No evidence assertion here upgrades source-level tests into runtime enforcement, makes a snapshot atomic, establishes safe stop/order behavior, proves an append-only external witness or rollback drill, validates strategy quality, or grants user approval. Stop evidence, independent review, actual deployed-boundary attestation, complete reconciliation, durable audit/recovery controls, and all other release criteria remain separate. Never connect a broker or submit/cancel/modify an order based on this assessment.

## Test

From repository root:

```sh
python -m unittest discover -s tests -p 'test_preflight_evidence.py' -v
```
