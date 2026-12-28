"""Offline-only tests for the snapshot-to-research/risk gap report."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest

from broker_mapping.mapping import AccountSummary, PositionSnapshot
from integration.snapshot_gap_report import (
    RISK_STATE_GAPS,
    RESEARCH_INPUT_GAPS,
    build_gap_report,
)
from reader.demo_snapshot import DemoSnapshotCollector, Snapshot


T0 = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
SUMMARY = {
    "id": 42,
    "currency": "GBP",
    "cash": {"availableToTrade": Decimal("25"), "inPies": Decimal("0"),
             "reservedForOrders": Decimal("0")},
    "investments": {"currentValue": Decimal("475"),
                     "realizedProfitLoss": Decimal("0"),
                     "totalCost": Decimal("470"),
                     "unrealizedProfitLoss": Decimal("5")},
    "totalValue": Decimal("500"),
}


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class MockReadOnlyTransport:
    """In-memory fixture; methods only return static values and count calls."""
    def __init__(self):
        self.calls = []

    def get_account_summary(self):
        self.calls.append("summary")
        return SUMMARY

    def get_positions(self):
        self.calls.append("positions")
        return []

    def get_open_orders(self):
        self.calls.append("orders")
        return []


def mocked_snapshot():
    clock = Clock()
    transport = MockReadOnlyTransport()
    collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
    first = collector.collect()
    if first.status != "WAITING":
        raise AssertionError("fixture should wait for repeated reads")
    clock.advance(5)
    result = collector.collect()
    if result.snapshot is None:
        raise AssertionError("fixture should produce a mock snapshot")
    return result.snapshot, clock, transport


class SnapshotGapReportTests(unittest.TestCase):
    def test_mock_snapshot_reports_gaps_without_upgrade_or_io(self):
        snapshot, clock, transport = mocked_snapshot()
        calls_before = tuple(transport.calls)
        report = build_gap_report(snapshot, now_utc=clock.now + timedelta(seconds=1))

        self.assertEqual(report.status, "GAPS_FOUND")
        self.assertTrue(report.snapshot_shape_accepted)
        self.assertTrue(report.snapshot_remains_unverified)
        self.assertTrue(report.capture_locally_plausible)
        self.assertTrue(report.summary_value_present)
        self.assertTrue(report.position_values_present)
        self.assertTrue(report.open_orders_present)
        self.assertFalse(report.may_feed_risk_pipeline)
        self.assertFalse(report.may_feed_hypothetical_assessment)
        self.assertEqual(report.missing_risk_state, RISK_STATE_GAPS)
        self.assertEqual(report.missing_research_inputs, RESEARCH_INPUT_GAPS)
        self.assertEqual(tuple(transport.calls), calls_before)
        self.assertEqual(snapshot.status, "UNVERIFIED")
        self.assertFalse(snapshot.demo_identity_verified)

    def test_changed_snapshot_cannot_pass_capture_sanity(self):
        snapshot, clock, _ = mocked_snapshot()
        changed = Snapshot(
            account=snapshot.account,
            positions=snapshot.positions,
            open_orders=snapshot.open_orders,
            captured_at=snapshot.captured_at,
            changed_during_capture=True,
        )
        report = build_gap_report(changed, now_utc=clock.now + timedelta(seconds=1))
        self.assertFalse(report.capture_locally_plausible)
        self.assertIn("changed_during_capture", {f.code for f in report.findings})
        self.assertFalse(report.may_feed_risk_pipeline)

    def test_invalid_record_shape_cannot_be_reported_as_capture_plausible(self):
        snapshot, clock, _ = mocked_snapshot()
        malformed = Snapshot(
            account=snapshot.account,
            positions=snapshot.positions,
            open_orders=list(snapshot.open_orders),
            captured_at=snapshot.captured_at,
            changed_during_capture=False,
        )
        report = build_gap_report(malformed, now_utc=clock.now + timedelta(seconds=1))
        self.assertFalse(report.snapshot_shape_accepted)
        self.assertFalse(report.capture_locally_plausible)
        self.assertIn("invalid_snapshot_shape", {f.code for f in report.findings})

    def test_malformed_or_partial_open_order_rows_are_not_accepted(self):
        from types import MappingProxyType

        snapshot, clock, _ = mocked_snapshot()
        candidates = (
            (object(),),
            (MappingProxyType({"id": 42}),),
        )
        for rows in candidates:
            with self.subTest(rows=rows):
                report = build_gap_report(
                    Snapshot(snapshot.account, snapshot.positions, rows,
                             snapshot.captured_at, False),
                    now_utc=clock.now + timedelta(seconds=1),
                )
                self.assertFalse(report.snapshot_shape_accepted)
                self.assertFalse(report.capture_locally_plausible)
                self.assertFalse(report.open_orders_present)
                self.assertIn("invalid_snapshot_shape", {f.code for f in report.findings})
                self.assertIn("open_orders_unavailable", {f.code for f in report.findings})

    def test_oversized_order_tuple_is_rejected(self):
        from reader.demo_snapshot import MAX_ROWS

        snapshot, clock, _ = mocked_snapshot()
        oversized = Snapshot(
            snapshot.account, snapshot.positions,
            tuple(None for _ in range(MAX_ROWS + 1)),
            snapshot.captured_at, False,
        )
        report = build_gap_report(oversized, now_utc=clock.now + timedelta(seconds=1))
        self.assertFalse(report.snapshot_shape_accepted)
        self.assertFalse(report.open_orders_present)
        self.assertIn("open_orders_unavailable", {f.code for f in report.findings})

    def test_fabricated_verification_markers_are_flagged_not_trusted(self):
        snapshot, clock, _ = mocked_snapshot()
        forged = Snapshot(
            account=snapshot.account,
            positions=snapshot.positions,
            open_orders=snapshot.open_orders,
            captured_at=snapshot.captured_at,
            changed_during_capture=False,
            status="VERIFIED",
            demo_identity_verified=True,
            history_complete=True,
            orders_authorized=True,
        )
        report = build_gap_report(forged, now_utc=clock.now + timedelta(seconds=1))
        self.assertTrue(report.snapshot_remains_unverified)
        self.assertFalse(report.capture_locally_plausible)
        self.assertIn("unexpected_verification_marker", {f.code for f in report.findings})
        self.assertFalse(report.may_feed_hypothetical_assessment)

    def test_untrusted_time_and_wrong_input_fail_closed_without_payload_echo(self):
        snapshot, clock, _ = mocked_snapshot()
        future = build_gap_report(snapshot, now_utc=clock.now - timedelta(days=1))
        self.assertFalse(future.capture_locally_plausible)
        self.assertIn("capture_time_not_locally_plausible", {f.code for f in future.findings})

        invalid = build_gap_report({"secret_account_id": 987654321}, now_utc=clock.now)
        self.assertEqual(invalid.status, "BLOCKED_INVALID_INPUT")
        self.assertFalse(invalid.snapshot_shape_accepted)
        self.assertNotIn("987654321", repr(invalid))
        self.assertFalse(invalid.may_feed_risk_pipeline)

    def test_nested_authorization_flags_are_never_accepted(self):
        snapshot, clock, _ = mocked_snapshot()
        # Frozen records can still be directly constructed by a caller; the report
        # treats any such caller-set trust bit as suspicious rather than proof.
        trusted_account = AccountSummary(
            account_id=snapshot.account.account_id,
            currency=snapshot.account.currency,
            cash_available_to_trade=snapshot.account.cash_available_to_trade,
            cash_in_pies=snapshot.account.cash_in_pies,
            cash_reserved_for_orders=snapshot.account.cash_reserved_for_orders,
            investments_current_value=snapshot.account.investments_current_value,
            investments_realized_profit_loss=snapshot.account.investments_realized_profit_loss,
            investments_total_cost=snapshot.account.investments_total_cost,
            investments_unrealized_profit_loss=snapshot.account.investments_unrealized_profit_loss,
            total_value=snapshot.account.total_value,
            verified=True,
            authorized=True,
        )
        tampered = Snapshot(trusted_account, snapshot.positions, snapshot.open_orders,
                            snapshot.captured_at, False)
        report = build_gap_report(tampered, now_utc=clock.now + timedelta(seconds=1))
        self.assertFalse(report.capture_locally_plausible)
        self.assertIn("unexpected_verification_marker", {f.code for f in report.findings})


if __name__ == "__main__":
    unittest.main()
