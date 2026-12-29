"""Offline-only tests use response-shaped synthetic fixtures, never account data."""
import copy
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from broker.snapshot_evidence import (  # noqa: E402
    ACTIVE_ORDERS_ROUTE,
    HISTORY_ROUTE,
    POSITIONS_ROUTE,
    SUMMARY_ROUTE,
    EndpointCapture,
    ManualAssertions,
    evaluate_snapshot,
)
from broker_mapping import MappingContext  # noqa: E402
from broker_mapping.fixtures import (  # noqa: E402
    SYNTHETIC_ACCOUNT_SUMMARY,
    SYNTHETIC_OPEN_POSITIONS,
)

NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)
CTX = MappingContext("demo", 987654321, True)
ASSERTIONS = ManualAssertions(True, True, True, True, True)


def bundle():
    return {
        "context": CTX,
        "assertions": ASSERTIONS,
        "summary": EndpointCapture(SUMMARY_ROUTE, NOW, True,
                                   copy.deepcopy(SYNTHETIC_ACCOUNT_SUMMARY)),
        "positions": EndpointCapture(POSITIONS_ROUTE, NOW, True,
                                     copy.deepcopy(SYNTHETIC_OPEN_POSITIONS)),
        "active_orders": EndpointCapture(ACTIVE_ORDERS_ROUTE, NOW, True, []),
        "history": EndpointCapture(HISTORY_ROUTE, NOW, True, [], pages_seen=1),
        "evaluated_at": NOW + timedelta(seconds=1),
        "max_age": timedelta(minutes=1),
        "max_capture_skew": timedelta(seconds=10),
    }


class SnapshotEvidenceTests(unittest.TestCase):
    def evaluate(self, **changes):
        args = bundle()
        args.update(changes)
        return evaluate_snapshot(**args)

    def test_synthetic_consistent_bundle_stays_unverified_and_never_authorizes(self):
        report = self.evaluate()
        self.assertEqual(report.status, "CONSISTENT_UNVERIFIED")
        self.assertEqual(report.issues, ())
        self.assertEqual(report.account.account_id, 987654321)
        self.assertEqual(len(report.positions.positions), 1)
        self.assertEqual(report.active_order_count, 0)
        self.assertEqual(report.history_item_count, 0)
        self.assertFalse(report.verified)
        self.assertFalse(report.broker_verified)
        self.assertFalse(report.authorized)
        self.assertFalse(report.trade_permission)
        self.assertGreaterEqual(len(report.evidence_gaps), 5)

    def test_mismatched_account_demo_assertion_and_manual_activity_block(self):
        bad_ctx = MappingContext("demo", 987654322, True)
        report = self.evaluate(context=bad_ctx)
        self.assertEqual(report.status, "BLOCKED")
        self.assertIn("account_summary_mapping_failed", report.issues)
        incomplete_manual = replace(ASSERTIONS, demo_environment_confirmed=False,
                                    manual_activity_reviewed=False)
        report = self.evaluate(assertions=incomplete_manual)
        self.assertIn("demo_environment_not_manually_confirmed", report.issues)
        self.assertIn("manual_activity_not_reviewed", report.issues)
        self.assertFalse(report.trade_permission)

    def test_missing_incomplete_and_wrong_route_captures_block_even_when_empty(self):
        args = bundle()
        args["active_orders"] = replace(args["active_orders"], complete=False)
        args["history"] = replace(args["history"], route=ACTIVE_ORDERS_ROUTE)
        report = evaluate_snapshot(**args)
        self.assertIn("incomplete_orders", report.issues)
        self.assertIn("route_mismatch", report.issues)
        self.assertFalse(report.broker_verified)

    def test_truthy_non_boolean_capture_and_assertions_are_rejected(self):
        args = bundle()
        args["active_orders"] = replace(args["active_orders"], complete=1)
        args["assertions"] = replace(ASSERTIONS, demo_environment_confirmed=1)
        report = evaluate_snapshot(**args)
        self.assertEqual(report.status, "BLOCKED")
        self.assertIn("incomplete_orders", report.issues)
        self.assertIn("demo_environment_not_manually_confirmed", report.issues)
        self.assertFalse(report.trade_permission)

    def test_freshness_and_snapshot_skew_fail_closed(self):
        args = bundle()
        args["positions"] = replace(args["positions"], captured_at=NOW - timedelta(minutes=2))
        args["evaluated_at"] = NOW + timedelta(seconds=1)
        args["max_capture_skew"] = timedelta(seconds=5)
        report = evaluate_snapshot(**args)
        self.assertIn("capture_skew_exceeded", report.issues)
        self.assertIn("stale_capture", report.issues)
        args = bundle()
        args["summary"] = replace(args["summary"], captured_at=NOW + timedelta(minutes=1))
        report = evaluate_snapshot(**args)
        self.assertIn("future_capture", report.issues)

    def test_duplicate_or_malformed_ids_in_active_and_history_block(self):
        report = self.evaluate(active_orders=EndpointCapture(
            ACTIVE_ORDERS_ROUTE, NOW, True, [{"id": 4}, {"id": 4}]))
        self.assertIn("duplicate_active_order_id", report.issues)
        report = self.evaluate(history=EndpointCapture(
            HISTORY_ROUTE, NOW, True, [{"order": {"id": True}, "fill": {"id": 8}}]))
        self.assertIn("invalid_history_order_or_fill_id", report.issues)

    def test_wrong_capture_types_fail_closed_without_crashing(self):
        report = self.evaluate(summary=object(), active_orders=object(), history=object())
        self.assertEqual(report.status, "BLOCKED")
        self.assertIn("invalid_capture", report.issues)
        self.assertIsNone(report.active_order_count)
        self.assertIsNone(report.history_item_count)
        self.assertFalse(report.trade_permission)

    def test_duplicate_history_fill_id_blocks_but_repeated_order_id_is_valid(self):
        rows = [
            {"order": {"id": 12}, "fill": {"id": 31}},
            {"order": {"id": 12}, "fill": {"id": 31}},
        ]
        report = self.evaluate(history=EndpointCapture(HISTORY_ROUTE, NOW, True, rows))
        self.assertEqual(report.status, "BLOCKED")
        self.assertIn("duplicate_history_fill_id", report.issues)

    def test_malformed_summary_or_positions_fail_without_fabricating_defaults(self):
        summary = copy.deepcopy(SYNTHETIC_ACCOUNT_SUMMARY)
        summary.pop("totalValue")
        report = self.evaluate(summary=EndpointCapture(SUMMARY_ROUTE, NOW, True, summary))
        self.assertIsNone(report.account)
        self.assertIn("account_summary_mapping_failed", report.issues)
        report = self.evaluate(positions=EndpointCapture(POSITIONS_ROUTE, NOW, True, None))
        self.assertIsNone(report.positions)
        self.assertIn("positions_mapping_failed", report.issues)


if __name__ == "__main__":
    unittest.main()
