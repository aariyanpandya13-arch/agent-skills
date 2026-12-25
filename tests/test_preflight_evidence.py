import unittest
from datetime import datetime, timezone

import safety.preflight_evidence as preflight_module

from safety.preflight_evidence import (
    GATE_BINDINGS,
    GATE_DESCRIPTIONS,
    REVIEW_ONLY,
    TRADING_ENABLED,
    assess_preflight,
)


AS_OF = "2026-12-24T21:00:00Z"
EXPECTED = {
    "environment": "demo",
    "account_ref": "acct-demo-opaque",
    "runtime_build": "build-123",
    "plugin_hash": "sha256:plugin",
    "snapshot_id": "snapshot-7",
    "broker_api_version": "api-v0",
    "protection_model": "separate-stop-review",
    "strategy_version": "strat-4",
    "dataset_ref": "dataset-9",
    "audit_checkpoint": "audit-22",
    "recovery_plan_version": "recovery-2",
    "approval_scope": "offline-review",
    "approval_ref": "approval-3",
}


def evidence_for(gate, **overrides):
    item = {
        "gate": gate,
        "claim": "pass",
        "observed_at": "2026-12-24T20:00:00Z",
        "expires_at": "2026-12-25T20:00:00Z",
        "provenance": {
            "source": "offline-review-record",
            "collector": "reviewer-opaque",
            "reference": "evidence-ref-" + gate,
        },
        "binding": {key: EXPECTED[key] for key in GATE_BINDINGS[gate]},
    }
    item.update(overrides)
    return item


def all_evidence():
    return [evidence_for(gate) for gate in GATE_BINDINGS]


class PreflightEvidenceTests(unittest.TestCase):
    def assess(self, evidence=None, **kwargs):
        return assess_preflight(
            all_evidence() if evidence is None else evidence,
            assessment_id="assessment-1",
            as_of=AS_OF,
            expected_bindings=EXPECTED,
            **kwargs,
        )

    def by_gate(self, result):
        return {gate["gate"]: gate for gate in result["gates"]}

    def test_all_positive_claims_still_are_review_only_and_non_trading(self):
        result = self.assess()
        gates = self.by_gate(result)
        self.assertEqual(result["mode"], REVIEW_ONLY)
        self.assertEqual(result["readiness"], "REVIEW_ONLY")
        self.assertFalse(result["actual_state_verified"])
        self.assertFalse(result["evidence_claims_verified"])
        self.assertTrue(result["claims_cover_all_gates"])
        self.assertFalse(result["trading_enabled"])
        self.assertFalse(result["orders_allowed"])
        self.assertFalse(TRADING_ENABLED)
        self.assertEqual(gates["runtime_plugin_isolation"]["status"], "external_review_required")
        self.assertTrue(all(gate["verified"] is False for gate in gates.values()))

    def test_every_required_gate_is_present_and_named(self):
        result = self.assess([])
        self.assertEqual(set(self.by_gate(result)), set(GATE_DESCRIPTIONS))
        self.assertTrue(all(row["status"] == "missing" for row in result["gates"]))
        self.assertFalse(result["claims_cover_all_gates"])

    def test_absent_evidence_fails_closed(self):
        result = self.assess([evidence_for("demo_identity")])
        gates = self.by_gate(result)
        self.assertEqual(gates["demo_identity"]["status"], "claimed_pass_unverified")
        self.assertEqual(gates["approvals"]["status"], "missing")
        self.assertFalse(result["trading_enabled"])

    def test_expired_evidence_fails_closed(self):
        item = evidence_for("demo_identity", expires_at="2026-12-24T20:59:59Z")
        result = self.assess([item])
        self.assertEqual(self.by_gate(result)["demo_identity"]["status"], "expired")

    def test_future_observation_fails_closed(self):
        item = evidence_for("demo_identity", observed_at="2026-12-24T21:00:01Z")
        result = self.assess([item])
        self.assertEqual(self.by_gate(result)["demo_identity"]["status"], "malformed")

    def test_mismatched_binding_fails_closed(self):
        item = evidence_for("broker_snapshot")
        item["binding"]["snapshot_id"] = "different-snapshot"
        result = self.assess([item])
        self.assertEqual(self.by_gate(result)["broker_snapshot"]["status"], "binding_mismatch")

    def test_missing_expected_binding_fails_closed(self):
        expected = dict(EXPECTED)
        del expected["account_ref"]
        result = assess_preflight(
            [evidence_for("demo_identity")], assessment_id="id", as_of=AS_OF,
            expected_bindings=expected,
        )
        self.assertEqual(self.by_gate(result)["demo_identity"]["status"], "malformed")

    def test_malformed_provenance_and_naive_timestamps_fail_closed(self):
        item = evidence_for("strategy_evidence")
        item["provenance"] = {"source": "x", "collector": "y"}
        item["observed_at"] = "2026-12-24T20:00:00"
        result = self.assess([item])
        self.assertEqual(self.by_gate(result)["strategy_evidence"]["status"], "malformed")

    def test_duplicate_evidence_for_same_gate_is_ambiguous(self):
        result = self.assess([evidence_for("approvals"), evidence_for("approvals")])
        self.assertEqual(self.by_gate(result)["approvals"]["status"], "malformed")

    def test_claimed_failure_is_not_promoted_to_pass(self):
        result = self.assess([evidence_for("position_protection", claim="fail")])
        self.assertEqual(self.by_gate(result)["position_protection"]["status"], "claimed_fail")
        self.assertFalse(result["claims_cover_all_gates"])

    def test_runtime_isolation_cannot_be_passed_by_a_caller_flag(self):
        result = self.assess([evidence_for("runtime_plugin_isolation")])
        gate = self.by_gate(result)["runtime_plugin_isolation"]
        self.assertEqual(gate["status"], "external_review_required")
        self.assertFalse(gate["verified"])
        self.assertIn("cannot inspect or prove", gate["reason"])

    def test_invalid_assessment_time_is_review_only_and_malformed(self):
        result = assess_preflight(
            all_evidence(), assessment_id="assessment-1", as_of="not-a-time",
            expected_bindings=EXPECTED,
        )
        self.assertEqual(result["readiness"], "REVIEW_ONLY")
        self.assertFalse(result["trading_enabled"])
        self.assertTrue(all(row["status"] == "malformed" for row in result["gates"]))

    def test_datetime_with_offset_is_supported_and_normalized(self):
        result = assess_preflight(
            [], assessment_id="assessment-1",
            as_of=datetime(2026, 12, 24, 21, tzinfo=timezone.utc),
            expected_bindings=EXPECTED,
        )
        self.assertEqual(result["as_of"], "2026-12-24T21:00:00+00:00")

    def test_boolean_claim_is_malformed_not_a_positive_claim(self):
        result = self.assess([evidence_for("demo_identity", claim=True)])
        self.assertEqual(self.by_gate(result)["demo_identity"]["status"], "malformed")
        self.assertFalse(result["claims_cover_all_gates"])
        self.assertFalse(result["trading_enabled"])

    def test_unhashable_gate_and_claim_fail_closed_without_crashing(self):
        result = self.assess([["not", "a", "gate"], evidence_for("demo_identity", claim=[])])
        gates = self.by_gate(result)
        self.assertTrue(result["input_errors"])
        self.assertEqual(gates["demo_identity"]["status"], "malformed")
        self.assertFalse(result["trading_enabled"])

    def test_trading_output_stays_false_even_if_module_flag_is_modified(self):
        original = preflight_module.TRADING_ENABLED
        try:
            preflight_module.TRADING_ENABLED = True
            result = self.assess()
        finally:
            preflight_module.TRADING_ENABLED = original
        self.assertFalse(result["trading_enabled"])
        self.assertFalse(result["orders_allowed"])

    def test_unknown_gate_does_not_affect_or_satisfy_required_gates(self):
        result = self.assess([{"gate": "invented", "claim": "pass"}])
        self.assertTrue(result["input_errors"])
        self.assertTrue(all(row["status"] == "missing" for row in result["gates"]))
        self.assertFalse(result["trading_enabled"])


if __name__ == "__main__":
    unittest.main()
