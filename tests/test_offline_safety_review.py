"""Fail-closed integration checks use fabricated local fixtures only."""
import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from broker.snapshot_evidence import (  # noqa: E402
    ACTIVE_ORDERS_ROUTE, HISTORY_ROUTE, POSITIONS_ROUTE, SUMMARY_ROUTE,
    EndpointCapture, ManualAssertions,
)
from safety.preflight_evidence import GATE_BINDINGS  # noqa: E402
from broker_mapping import MappingContext  # noqa: E402
from broker_mapping.fixtures import (  # noqa: E402
    SYNTHETIC_ACCOUNT_SUMMARY, SYNTHETIC_OPEN_POSITIONS,
)
from integration.offline_safety_review import review_offline_safety  # noqa: E402
from reader.demo_snapshot import DemoSnapshotCollector  # noqa: E402

NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
ACCOUNT_ID = 987654321


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class SyntheticReadOnlyTransport:
    """Only returns deep-copied, invented fixture payloads; has no I/O methods."""
    def __init__(self):
        self.calls = []

    def get_summary(self):
        self.calls.append("summary")
        return copy.deepcopy(SYNTHETIC_ACCOUNT_SUMMARY)

    def get_positions(self):
        self.calls.append("positions")
        return copy.deepcopy(SYNTHETIC_OPEN_POSITIONS)

    def get_orders(self):
        self.calls.append("orders")
        return []


def snapshot_validation_bundle():
    return {
        "context": MappingContext("demo", ACCOUNT_ID, True),
        "assertions": ManualAssertions(True, True, True, True, True),
        "summary": EndpointCapture(SUMMARY_ROUTE, NOW, True,
                                   copy.deepcopy(SYNTHETIC_ACCOUNT_SUMMARY)),
        "positions": EndpointCapture(POSITIONS_ROUTE, NOW, True,
                                      copy.deepcopy(SYNTHETIC_OPEN_POSITIONS)),
        "active_orders": EndpointCapture(ACTIVE_ORDERS_ROUTE, NOW, True, []),
        "history": EndpointCapture(HISTORY_ROUTE, NOW, True, [], pages_seen=1),
        "evaluated_at": NOW,
        "max_age": timedelta(minutes=1),
        "max_capture_skew": timedelta(seconds=10),
    }


def review(snapshot, **overrides):
    args = {
        "snapshot": snapshot,
        "snapshot_validation": snapshot_validation_bundle(),
        "preflight_evidence": [],
        "assessment_id": "synthetic-review",
        "as_of": NOW,
        "expected_bindings": {},
        "now_utc": NOW,
    }
    args.update(overrides)
    return review_offline_safety(**args)


class OfflineSafetyReviewTests(unittest.TestCase):
    def collect(self):
        clock = Clock()
        transport = SyntheticReadOnlyTransport()
        collector = DemoSnapshotCollector(transport, expected_account_id=ACCOUNT_ID, clock=clock)
        result = collector.collect()
        while result.status == "WAITING":
            self.assertIsNotNone(result.wait_until)
            clock.now = result.wait_until
            result = collector.collect()
        self.assertEqual(result.status, "UNVERIFIED")
        self.assertIsNotNone(result.snapshot)
        return result.snapshot, transport

    def test_synthetic_collector_composes_three_review_only_checks(self):
        snapshot, transport = self.collect()
        result = review(snapshot)
        self.assertEqual(transport.calls.count("summary"), 2)
        self.assertEqual(transport.calls.count("positions"), 2)
        self.assertEqual(transport.calls.count("orders"), 2)
        self.assertEqual(result.status, "REVIEW_ONLY")
        self.assertTrue(result.snapshot_shape_accepted)
        self.assertTrue(result.snapshot_remains_unverified)
        self.assertEqual(result.snapshot_evidence_status, "CONSISTENT_UNVERIFIED")
        self.assertFalse(result.actual_state_verified)
        self.assertFalse(result.evidence_claims_verified)
        self.assertFalse(result.trading_enabled)
        self.assertFalse(result.orders_allowed)
        self.assertIn("snapshot_is_unverified", result.blockers)
        self.assertIn("preflight_gates_incomplete_or_nonpositive", result.blockers)

    def test_malformed_or_missing_snapshot_validator_input_blocks(self):
        snapshot, _ = self.collect()
        bad = review(snapshot, snapshot_validation={"summary": "not validated"})
        missing = review(snapshot, snapshot_validation=None)
        for result in (bad, missing):
            self.assertEqual(result.snapshot_evidence_status, "BLOCKED")
            self.assertIn("missing_or_malformed_snapshot_validation_input",
                          result.snapshot_evidence_issues)
            self.assertFalse(result.trading_enabled)
            self.assertFalse(result.orders_allowed)

    def test_mutated_capture_claim_and_false_assertion_do_not_authorize(self):
        snapshot, _ = self.collect()
        bundle = snapshot_validation_bundle()
        bundle["assertions"] = ManualAssertions(False, True, True, True, True)
        bundle["summary"] = EndpointCapture(SUMMARY_ROUTE, NOW, False,
                                             copy.deepcopy(SYNTHETIC_ACCOUNT_SUMMARY))
        result = review(snapshot, snapshot_validation=bundle)
        self.assertEqual(result.snapshot_evidence_status, "BLOCKED")
        self.assertIn("incomplete_summary", result.snapshot_evidence_issues)
        self.assertIn("demo_environment_not_manually_confirmed",
                      result.snapshot_evidence_issues)
        self.assertFalse(result.trading_enabled)

    def test_preflight_non_list_is_rejected_and_no_claim_becomes_verified(self):
        snapshot, _ = self.collect()
        result = review(snapshot, preflight_evidence={"gate": "approvals", "claim": "pass"})
        self.assertIn("invalid_preflight_evidence_collection", result.preflight_input_errors)
        self.assertFalse(result.preflight_claims_cover_all_gates)
        self.assertFalse(result.evidence_claims_verified)
        self.assertEqual(result.status, "REVIEW_ONLY")

    def test_positive_preflight_claims_still_yield_review_only(self):
        snapshot, _ = self.collect()
        expected = {}
        evidence = []
        for index, (gate, required) in enumerate(GATE_BINDINGS.items()):
            binding = {key: f"synthetic-{key}" for key in required}
            expected.update(binding)
            evidence.append({
                "gate": gate,
                "claim": "pass",
                "observed_at": (NOW - timedelta(minutes=1)).isoformat(),
                "expires_at": (NOW + timedelta(hours=1)).isoformat(),
                "provenance": {
                    "source": "synthetic-fixture",
                    "collector": "offline-test",
                    "reference": f"fabricated-{index}",
                },
                "binding": binding,
            })
        result = review(snapshot, preflight_evidence=evidence, expected_bindings=expected)
        self.assertTrue(result.preflight_claims_cover_all_gates)
        self.assertIn("preflight_claims_are_unverified", result.blockers)
        self.assertEqual(result.status, "REVIEW_ONLY")
        self.assertFalse(result.actual_state_verified)
        self.assertFalse(result.evidence_claims_verified)
        self.assertFalse(result.trading_enabled)
        self.assertFalse(result.orders_allowed)

    def test_non_snapshot_input_and_future_clock_fail_closed(self):
        bad = review(object())
        self.assertFalse(bad.snapshot_shape_accepted)
        self.assertFalse(bad.trading_enabled)
        snapshot, _ = self.collect()
        future = review(snapshot, now_utc=NOW - timedelta(days=1))
        self.assertFalse(future.snapshot_capture_locally_plausible)
        self.assertTrue(future.snapshot_remains_unverified)
        self.assertEqual(future.status, "REVIEW_ONLY")


if __name__ == "__main__":
    unittest.main()
