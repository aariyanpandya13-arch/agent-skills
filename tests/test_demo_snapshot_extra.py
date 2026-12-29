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


class DemoSnapshotExtraTests(unittest.TestCase):
    def test_partial_first_pass_failure_invalidates_and_never_retries(self):
        class FailsOnce(FakeTransport):
            def get_positions(self):
                self.calls.append("positions")
                raise RuntimeError("private payload")

        transport = FailsOnce()
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=Clock())
        with self.assertRaises(SnapshotError) as caught:
            collector.collect()
        self.assertEqual(caught.exception.code, "transport_failure")
        self.assertEqual(collector._first, {})
        self.assertEqual(collector._first_at, {})
        self.assertTrue(collector._failed)
        calls_after_failure = list(transport.calls)
        with self.assertRaises(SnapshotError) as caught:
            collector.collect()
        self.assertEqual(caught.exception.code, "collector_invalidated")
        self.assertEqual(transport.calls, calls_after_failure)

    def test_partial_second_pass_failure_clears_both_passes(self):
        class FailsSecondPositions(FakeTransport):
            position_reads = 0
            def get_positions(self):
                self.calls.append("positions")
                self.position_reads += 1
                if self.position_reads == 2:
                    raise RuntimeError("private payload")
                return self.positions

        clock, transport = Clock(), FailsSecondPositions()
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
        self.assertEqual(collector.collect().status, "WAITING")
        clock.advance(5)
        with self.assertRaises(SnapshotError) as caught:
            collector.collect()
        self.assertEqual(caught.exception.code, "transport_failure")
        self.assertEqual((collector._first, collector._second), ({}, {}))
        calls_after_failure = list(transport.calls)
        with self.assertRaises(SnapshotError):
            collector.collect()
        self.assertEqual(transport.calls, calls_after_failure)

    def test_snapshot_orders_are_deeply_immutable_and_raw_passes_released(self):
        source_order = ORDER.copy()
        source_order["instrument"] = ORDER["instrument"].copy()
        clock, transport = Clock(), FakeTransport(orders=[source_order])
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
        collector.collect()
        clock.advance(5)
        snap = collector.collect().snapshot
        self.assertEqual((collector._first, collector._second), ({}, {}))
        with self.assertRaises(TypeError):
            snap.open_orders[0]["status"] = "CANCELLED"
        with self.assertRaises(TypeError):
            snap.open_orders[0]["instrument"]["ticker"] = "MUTATED"
        source_order["status"] = "CANCELLED"
        source_order["instrument"]["ticker"] = "MUTATED"
        self.assertEqual(snap.open_orders[0]["status"], "NEW")
        self.assertEqual(snap.open_orders[0]["instrument"]["ticker"], "ABC")

    def test_concurrent_collect_calls_are_serialized(self):
        entered, release = threading.Event(), threading.Event()
        class Blocking(FakeTransport):
            def get_summary(self):
                self.calls.append("summary")
                entered.set()
                if not release.wait(2):
                    raise RuntimeError("test timeout")
                return self.summary

        transport = Blocking()
        collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=Clock())
        results, errors = [], []
        def run():
            try:
                results.append(collector.collect())
            except Exception as exc:
                errors.append(exc)
        first = threading.Thread(target=run)
        second = threading.Thread(target=run)
        first.start()
        self.assertTrue(entered.wait(2))
        second.start()
        time.sleep(0.02)
        release.set()
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual([result.status for result in results], ["WAITING", "WAITING"])
        self.assertEqual(transport.calls, ["summary", "positions", "orders"])

    def test_demo_https_reader_integrates_through_fake_http_only(self):
        # The reader uses its public endpoint methods and stdlib JSON decoding;
        # all HTTP is replaced with an in-memory response and no socket is opened.
        summary = {
            "id": 42, "currency": "GBP",
            "cash": {"availableToTrade": 25.0, "inPies": 0, "reservedForOrders": 0},
            "investments": {"currentValue": 475.0, "realizedProfitLoss": 0,
                            "totalCost": 470.0, "unrealizedProfitLoss": 5.0},
            "totalValue": 475.0,
        }
        bodies = {
            "/api/v0/equity/account/summary": json.dumps(summary).encode(),
            "/api/v0/equity/positions": b"[]",
            "/api/v0/equity/orders": b"[]",
        }
        requested = []

        class FakeResponse:
            status = 200
            def __init__(self, body): self.body = body
            def getheaders(self): return [("Content-Type", "application/json; charset=utf-8")]
            def read(self, size): return self.body[:size]

        class FakeHTTPSConnection:
            def __init__(self, host, **kwargs):
                self.host = host
                self.path = None
            def request(self, method, path, headers):
                self.path = path
                requested.append((self.host, method, path, headers))
            def getresponse(self): return FakeResponse(bodies[self.path])
            def close(self): pass

        class Mono:
            now = 0.0
            def __call__(self): return self.now

        mono = Mono()
        clock, transport = Clock(), DemoHTTPSReader("synthetic-key", "synthetic-secret")
        with patch("reader.demo_https.http.client.HTTPSConnection", FakeHTTPSConnection), \
             patch("reader.demo_https.time.monotonic", mono):
            collector = DemoSnapshotCollector(transport, expected_account_id=42, clock=clock)
            waiting = collector.collect()
            self.assertEqual(waiting.status, "WAITING")
            clock.advance(5)
            mono.now = 5.0
            result = collector.collect()

        self.assertEqual(result.status, "UNVERIFIED")
        self.assertIsNotNone(result.snapshot)
        self.assertEqual(result.snapshot.account.currency, "GBP")
        self.assertFalse(result.snapshot.demo_identity_verified)
        self.assertFalse(result.snapshot.orders_authorized)
        self.assertEqual(len(requested), 6)
        self.assertEqual([call[2] for call in requested],
                         ["/api/v0/equity/account/summary", "/api/v0/equity/positions",
                          "/api/v0/equity/orders"] * 2)
        self.assertTrue(all(host == "demo.trading212.com" and method == "GET"
                            for host, method, _, _ in requested))

    def test_transport_requires_only_three_read_methods(self):
        class Tiny:
            def get_summary(self): return SUMMARY
            def get_positions(self): return []
            def get_orders(self): return []
        self.assertEqual(DemoSnapshotCollector(Tiny(), expected_account_id=42, clock=Clock()).collect().status,
                         "WAITING")




if __name__ == "__main__":
    unittest.main()
