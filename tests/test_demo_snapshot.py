import json
import threading
import time
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from reader.demo_snapshot import DemoSnapshotCollector, SnapshotError
from reader.demo_https import DemoHTTPSReader

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
SUMMARY = {"id": 42, "currency": "GBP",
           "cash": {"availableToTrade": Decimal("25"), "inPies": 0, "reservedForOrders": 0},
           "investments": {"currentValue": 475, "realizedProfitLoss": 0,
                           "totalCost": 470, "unrealizedProfitLoss": 5}, "totalValue": 475}
ORDER = {"id": 7, "createdAt": "2026-01-01T00:00:00Z", "ticker": "ABC", "currency": "GBP",
         "side": "BUY", "type": "LIMIT", "status": "NEW", "strategy": "LONG_ONLY",
         "timeInForce": "DAY", "initiatedFrom": "API", "quantity": Decimal("1"),
         "filledQuantity": 0, "filledValue": 0, "value": 100, "extendedHours": False,
         "instrument": {"currency": "GBP", "isin": "GB0000000000", "name": "Synthetic", "ticker": "ABC"},
         "limitPrice": 100}


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class FakeTransport:
    def __init__(self, summary=None, positions=None, orders=None):
        self.summary = summary or SUMMARY
        self.positions = [] if positions is None else positions
        self.orders = [] if orders is None else orders
        self.calls = []

    def get_summary(self):
        self.calls.append("summary")
        return self.summary

    def get_positions(self):
        self.calls.append("positions")
        return self.positions

    def get_orders(self):
        self.calls.append("orders")
        return self.orders


class DemoSnapshotTests(unittest.TestCase):
    def test_two_pass_waits_without_sleep_then_returns_unverified_snapshot(self):
        clock, transport = Clock(), FakeTransport(orders=[ORDER.copy()])
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
        waiting = collector.collect()
        self.assertEqual(waiting.status, "WAITING")
        self.assertEqual(waiting.wait_until, T0 + timedelta(seconds=1))
        self.assertEqual(transport.calls, ["summary", "positions", "orders"])
        clock.advance(5)
        done = collector.collect()
        self.assertEqual(done.status, "UNVERIFIED")
        snap = done.snapshot
        self.assertIsNotNone(snap)
        self.assertEqual(snap.account.currency, "GBP")
        self.assertEqual(len(snap.open_orders), 1)
        self.assertFalse(snap.changed_during_capture)
        self.assertFalse(snap.schema_verified)
        self.assertFalse(snap.freshness_verified)
        self.assertFalse(snap.demo_identity_verified)
        self.assertFalse(snap.history_complete)
        self.assertFalse(snap.orders_authorized)
        self.assertEqual(transport.calls, ["summary", "positions", "orders"] * 2)
        self.assertIs(collector.collect().snapshot, snap)
        self.assertEqual(len(transport.calls), 6)

    def test_waiting_does_not_reread_or_sleep_before_each_endpoint_quota(self):
        clock, transport = Clock(), FakeTransport()
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
        collector.collect()
        clock.advance(2)
        result = collector.collect()
        self.assertEqual(result.status, "WAITING")
        self.assertEqual(transport.calls.count("positions"), 2)
        self.assertEqual(transport.calls.count("summary"), 1)
        self.assertEqual(transport.calls.count("orders"), 1)
        self.assertEqual(result.wait_until, T0 + timedelta(seconds=5))

    def test_changed_payload_is_reported_not_called_consistent(self):
        clock, transport = Clock(), FakeTransport()
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
        collector.collect()
        transport.positions = [{"changed": True}]
        clock.advance(5)
        # Invalid documented position shape blocks output instead of asserting change.
        with self.assertRaises(SnapshotError) as caught:
            collector.collect()
        self.assertEqual(caught.exception.code, "invalid_account_or_positions")

    def test_changed_valid_order_data_is_flagged(self):
        clock, transport = Clock(), FakeTransport(orders=[ORDER.copy()])
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
        collector.collect()
        transport.orders = []
        clock.advance(5)
        result = collector.collect()
        self.assertTrue(result.snapshot.changed_during_capture)
        self.assertEqual(result.snapshot.status, "UNVERIFIED")

    def test_bad_gbp_account_or_changing_account_id_fails_closed(self):
        for changed in ("EUR", 99):
            clock = Clock()
            first = SUMMARY.copy()
            if changed == "EUR":
                first["currency"] = changed
            else:
                first["id"] = changed
            collector = DemoSnapshotCollector(FakeTransport(summary=first), expected_account_id=42, clock=clock)
            collector.collect()
            clock.advance(5)
            with self.assertRaises(SnapshotError):
                collector.collect()

    def test_boolean_numeric_and_unexpected_order_status_rejected(self):
        bad = ORDER.copy()
        bad["filledQuantity"] = True
        collector = DemoSnapshotCollector(FakeTransport(orders=[bad]), expected_account_id=42, clock=Clock())
        collector.collect()
        collector._clock.advance(5)
        with self.assertRaises(SnapshotError) as caught:
            collector.collect()
        self.assertEqual(caught.exception.code, "invalid_order_quantity")

        bad = ORDER.copy()
        bad["status"] = "CANCELLED"
        collector = DemoSnapshotCollector(FakeTransport(orders=[bad]), expected_account_id=42, clock=Clock())
        collector.collect()
        collector._clock.advance(5)
        with self.assertRaises(SnapshotError) as caught:
            collector.collect()
        self.assertEqual(caught.exception.code, "unexpected_order_status")

    def test_transport_exception_text_is_not_exposed(self):
        class Broken(FakeTransport):
            def get_summary(self):
                raise RuntimeError("SECRET token and account payload")
        with self.assertRaises(SnapshotError) as caught:
            DemoSnapshotCollector(Broken(), expected_account_id=42, clock=Clock()).collect()
        self.assertEqual(str(caught.exception), "transport_failure")
        self.assertIsNone(caught.exception.__cause__)
        self.assertNotIn("SECRET", str(caught.exception))

    def test_size_limit_and_missing_unknown_summary_fields_fail(self):
        huge = SUMMARY.copy()
        huge["unexpected"] = "x" * 2049
        with self.assertRaises(SnapshotError):
            DemoSnapshotCollector(FakeTransport(summary=huge), expected_account_id=42, clock=Clock()).collect()
        huge_key = SUMMARY.copy()
        huge_key["x" * 2049] = 1
        with self.assertRaises(SnapshotError):
            DemoSnapshotCollector(FakeTransport(summary=huge_key), expected_account_id=42, clock=Clock()).collect()
        unknown = SUMMARY.copy()
        unknown["extra"] = 1
        collector = DemoSnapshotCollector(FakeTransport(summary=unknown), expected_account_id=42, clock=Clock())
        collector.collect()
        collector._clock.advance(5)
        with self.assertRaises(SnapshotError):
            collector.collect()

    def test_capture_span_and_stale_pass_are_bounded(self):
        for seconds, expected in ((13, "capture_span_exceeded"), (16, "stale_capture")):
            clock, transport = Clock(), FakeTransport()
            collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
            collector.collect()
            clock.advance(seconds)
            with self.assertRaises(SnapshotError) as caught:
                collector.collect()
            self.assertEqual(caught.exception.code, expected)
            self.assertEqual(len(transport.calls), 3)
            self.assertEqual(collector._first, {})

    def test_capture_span_includes_time_inside_transport_call(self):
        clock = Clock()
        class Slow(FakeTransport):
            def get_summary(self):
                self.calls.append("summary")
                clock.advance(13)
                return self.summary
        transport = Slow()
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
        with self.assertRaises(SnapshotError) as caught:
            collector.collect()
        self.assertEqual(caught.exception.code, "capture_span_exceeded")
        self.assertEqual(transport.calls, ["summary"])
        self.assertEqual(collector._first, {})




if __name__ == "__main__":
    unittest.main()
