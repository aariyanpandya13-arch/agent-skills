import base64
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from reader.demo_https import (
    DemoHTTPSReadError, DemoHTTPSReader, _LAST_STARTED_BY_ENDPOINT,
    _MAX_RESPONSE_BYTES, _RATE_LIMIT_LOCK,
)
from broker.snapshot_evidence import (
    ACTIVE_ORDERS_ROUTE, HISTORY_ROUTE, POSITIONS_ROUTE, SUMMARY_ROUTE,
    EndpointCapture, ManualAssertions, evaluate_snapshot,
)
from broker_mapping import MappingContext


class FakeResponse:
    def __init__(self, body=b"[]", status=200, headers=None):
        self.status = status
        self._body = body
        self._headers = headers if headers is not None else [("Content-Type", "application/json")]
        self.read_limit = None

    def getheaders(self):
        return self._headers

    def read(self, limit):
        self.read_limit = limit
        return self._body


class FakeConnection:
    def __init__(self, response=None, error=None):
        self.response = response or FakeResponse()
        self.error = error
        self.requests = []
        self.closed = False

    def request(self, method, path, headers):
        self.requests.append((method, path, headers))
        if self.error:
            raise self.error

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class DemoHTTPSReaderExtraTests(unittest.TestCase):
    def setUp(self):
        # Process-global limiter state is reset between isolated test cases.
        with _RATE_LIMIT_LOCK:
            _LAST_STARTED_BY_ENDPOINT.clear()
        self.reader = DemoHTTPSReader("demo-key", "demo-secret")

    def tearDown(self):
        # Do not leak patched monotonic timestamps into unrelated integration tests.
        with _RATE_LIMIT_LOCK:
            _LAST_STARTED_BY_ENDPOINT.clear()

    def test_per_endpoint_rate_limits_count_failures_and_do_not_retry(self):
        conn = FakeConnection(error=OSError("private demo-secret detail"))
        with patch("reader.demo_https.http.client.HTTPSConnection", return_value=conn) as factory:
            with patch("reader.demo_https.time.monotonic", return_value=50):
                with self.assertRaises(DemoHTTPSReadError) as first:
                    self.reader.get_positions()
            self.assertEqual(first.exception.code, "transport_error")
            self.assertNotIn("demo-secret", str(first.exception))
            self.assertNotIn("demo-secret", repr(first.exception))
            with patch("reader.demo_https.time.monotonic", return_value=50.5):
                with self.assertRaises(DemoHTTPSReadError) as second:
                    self.reader.get_positions()
            self.assertEqual(second.exception.code, "rate_limited")
            self.assertEqual(factory.call_count, 1)
            # Independent endpoint has a separate limiter.
            factory.return_value = FakeConnection(FakeResponse(b"{}"))
            with patch("reader.demo_https.time.monotonic", return_value=50.5):
                self.assertEqual(self.reader.get_account_summary(), {})
            self.assertEqual(factory.call_count, 2)

    def test_concurrent_calls_reserve_rate_limit_atomically(self):
        workers = 8
        gate = threading.Barrier(workers)
        conn = FakeConnection(FakeResponse(b"[]"))

        def call():
            gate.wait()
            try:
                self.reader.get_positions()
                return "ok"
            except DemoHTTPSReadError as exc:
                return exc.code

        with patch("reader.demo_https.http.client.HTTPSConnection", return_value=conn) as factory:
            with patch("reader.demo_https.time.monotonic", return_value=300):
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    outcomes = list(pool.map(lambda _n: call(), range(workers)))
        self.assertEqual(outcomes.count("ok"), 1)
        self.assertEqual(outcomes.count("rate_limited"), workers - 1)
        self.assertEqual(factory.call_count, 1)

    def test_rate_limit_is_shared_across_reader_instances_without_identity_keys(self):
        other = DemoHTTPSReader("other-key", "other-secret")
        first = FakeConnection(FakeResponse(b"[]"))
        second = FakeConnection(FakeResponse(b"[]"))
        with patch("reader.demo_https.http.client.HTTPSConnection", side_effect=[first, second]) as factory:
            with patch("reader.demo_https.time.monotonic", side_effect=[500.0, 500.5, 501.0]):
                self.assertEqual(self.reader.get_positions(), [])
                with self.assertRaises(DemoHTTPSReadError) as caught:
                    other.get_positions()
                self.assertEqual(caught.exception.code, "rate_limited")
                self.assertEqual(other.get_positions(), [])
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(set(_LAST_STARTED_BY_ENDPOINT), {"positions"})

    def test_fraction_and_exponent_json_numbers_are_exact_bounded_decimals(self):
        response = FakeResponse(b'{"fraction":0.100000000000000001,"exp":1.25e-7,"whole":123}')
        conn = FakeConnection(response)
        with patch("reader.demo_https.http.client.HTTPSConnection", return_value=conn):
            with patch("reader.demo_https.time.monotonic", return_value=600):
                payload = DemoHTTPSReader("k", "s").get_account_summary()
        self.assertEqual(payload["fraction"], Decimal("0.100000000000000001"))
        self.assertIs(type(payload["fraction"]), Decimal)
        self.assertEqual(payload["exp"], Decimal("1.25e-7"))
        self.assertIs(type(payload["whole"]), int)
        self.assertEqual(payload["whole"], 123)

    def test_decimal_payload_integrates_with_snapshot_evidence_mapping(self):
        summary = b'{"id":987654321,"currency":"GBP","cash":{"availableToTrade":100.123456789012345678,"inPies":0,"reservedForOrders":0},"investments":{"currentValue":0,"realizedProfitLoss":0,"totalCost":0,"unrealizedProfitLoss":0},"totalValue":100.123456789012345678}'
        conn = FakeConnection(FakeResponse(summary))
        with patch("reader.demo_https.http.client.HTTPSConnection", return_value=conn):
            with patch("reader.demo_https.time.monotonic", return_value=700):
                decoded_summary = DemoHTTPSReader("k", "s").get_account_summary()
        captured = datetime(2026, 12, 25, tzinfo=timezone.utc)
        report = evaluate_snapshot(
            context=MappingContext("demo", 987654321, True),
            assertions=ManualAssertions(True, True, True, True, True),
            summary=EndpointCapture(SUMMARY_ROUTE, captured, True, decoded_summary),
            positions=EndpointCapture(POSITIONS_ROUTE, captured, True, []),
            active_orders=EndpointCapture(ACTIVE_ORDERS_ROUTE, captured, True, []),
            history=EndpointCapture(HISTORY_ROUTE, captured, True, []),
            evaluated_at=captured, max_age=timedelta(seconds=1),
            max_capture_skew=timedelta(seconds=1),
        )
        self.assertEqual(report.status, "CONSISTENT_UNVERIFIED")
        self.assertEqual(report.account.cash_available_to_trade, Decimal("100.123456789012345678"))
        self.assertIs(type(report.account.cash_available_to_trade), Decimal)
        self.assertEqual(report.account.account_id, 987654321)

    def test_numeric_tokens_with_oversized_coefficient_or_exponent_fail_closed(self):
        cases = [
            b'{"n":' + (b"1" * 39) + b'}',
            b'{"n":1e309}',
            b'{"n":1e-309}',
            b'{"n":' + (b"1" * 129) + b'}',
        ]
        for index, body in enumerate(cases):
            conn = FakeConnection(FakeResponse(body))
            with self.subTest(body=body[:24]), patch("reader.demo_https.http.client.HTTPSConnection", return_value=conn):
                with patch("reader.demo_https.time.monotonic", return_value=800 + index * 6):
                    with self.assertRaises(DemoHTTPSReadError) as caught:
                        DemoHTTPSReader("k", "s").get_account_summary()
            self.assertEqual(caught.exception.code, "invalid_json")

    def test_repr_does_not_expose_credentials(self):
        reader = DemoHTTPSReader("private-key", "private-secret")
        self.assertNotIn("private-key", repr(reader))
        self.assertNotIn("private-secret", repr(reader))




if __name__ == "__main__":
    unittest.main()
