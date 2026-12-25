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


class DemoHTTPSReaderTests(unittest.TestCase):
    def setUp(self):
        # Process-global limiter state is reset between isolated test cases.
        with _RATE_LIMIT_LOCK:
            _LAST_STARTED_BY_ENDPOINT.clear()
        self.reader = DemoHTTPSReader("demo-key", "demo-secret")

    def tearDown(self):
        # Do not leak patched monotonic timestamps into unrelated integration tests.
        with _RATE_LIMIT_LOCK:
            _LAST_STARTED_BY_ENDPOINT.clear()

    def test_constructs_without_io_and_only_uses_fixed_get_routes(self):
        with patch("reader.demo_https.http.client.HTTPSConnection") as factory:
            reader = DemoHTTPSReader("demo-key", "demo-secret")
            factory.assert_not_called()
            routes = [
                (reader.get_account_summary, "/api/v0/equity/account/summary", b"{}"),
                (reader.get_positions, "/api/v0/equity/positions", b"[]"),
                (reader.get_open_orders, "/api/v0/equity/orders", b"[]"),
            ]
            for method, path, body in routes:
                response = FakeResponse(body)
                conn = FakeConnection(response)
                factory.return_value = conn
                with patch("reader.demo_https.time.monotonic", side_effect=[10, 10.2, 15.2]):
                    result = method()
                self.assertEqual(conn.requests[0][0:2], ("GET", path))
                self.assertEqual(conn.requests[0][2]["Accept"], "application/json")
                self.assertEqual(
                    conn.requests[0][2]["Authorization"],
                    "Basic " + base64.b64encode(b"demo-key:demo-secret").decode("ascii"),
                )
                self.assertTrue(conn.closed)
                self.assertEqual(result, json.loads(body))

    def test_fixed_host_default_certificate_validation_bounded_timeout(self):
        conn = FakeConnection()
        with patch("reader.demo_https.http.client.HTTPSConnection", return_value=conn) as factory:
            DemoHTTPSReader("k", "s", timeout=3).get_positions()
        args, kwargs = factory.call_args
        self.assertEqual(args, ("demo.trading212.com",))
        self.assertEqual(kwargs["timeout"], 3.0)
        context = kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, 2)  # ssl.CERT_REQUIRED

    def test_rejects_status_redirect_content_type_duplicate_keys_and_constants(self):
        cases = [
            (FakeResponse(b"{}", status=302), "http_status", "get_account_summary"),
            (FakeResponse(b"{}", status=401), "http_status", "get_account_summary"),
            (FakeResponse(b"{}", headers=[("Content-Type", "text/plain")]), "content_type", "get_account_summary"),
            (FakeResponse(b'{"a":1,"a":2}'), "invalid_json", "get_account_summary"),
            (FakeResponse(b'{"nested":{"x":1,"x":2}}'), "invalid_json", "get_account_summary"),
            (FakeResponse(b'{"a":NaN}'), "invalid_json", "get_account_summary"),
            (FakeResponse(b'{"a":Infinity}'), "invalid_json", "get_account_summary"),
            (FakeResponse(b'{"a":1e999}'), "invalid_json", "get_account_summary"),
            (FakeResponse(b'{"a":-1e999}'), "invalid_json", "get_account_summary"),
        ]
        for index, (response, code, method_name) in enumerate(cases):
            with self.subTest(code=code, response=response.status):
                conn = FakeConnection(response)
                with patch("reader.demo_https.http.client.HTTPSConnection", return_value=conn):
                    with patch("reader.demo_https.time.monotonic", return_value=100 + index * 6):
                        with self.assertRaises(DemoHTTPSReadError) as caught:
                            getattr(DemoHTTPSReader("k", "s"), method_name)()
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("demo-secret", str(caught.exception))
            self.assertNotIn("demo-secret", repr(caught.exception))

    def test_schema_utf8_and_size_are_fail_closed(self):
        cases = [
            (FakeResponse(b"[]"), "response_schema", "get_account_summary"),
            (FakeResponse(b"{}"), "response_schema", "get_positions"),
            (FakeResponse(b"\xff"), "invalid_json", "get_positions"),
            (FakeResponse(b"x" * (_MAX_RESPONSE_BYTES + 1)), "response_too_large", "get_positions"),
        ]
        for index, (response, code, method_name) in enumerate(cases):
            conn = FakeConnection(response)
            with patch("reader.demo_https.http.client.HTTPSConnection", return_value=conn):
                with patch("reader.demo_https.time.monotonic", return_value=200 + index * 2):
                    with self.assertRaises(DemoHTTPSReadError) as caught:
                        getattr(DemoHTTPSReader("k", "s"), method_name)()
            self.assertEqual(caught.exception.code, code)
            if code == "response_too_large":
                self.assertEqual(response.read_limit, _MAX_RESPONSE_BYTES + 1)

    def test_bad_credentials_and_timeouts_rejected_without_network(self):
        for key, secret in [("bad\rkey", "s"), ("k", "bad\nsecret"), ("k:x", "s"), ("", "s"), ("k", "")]:
            with self.subTest(key=key):
                with self.assertRaises(DemoHTTPSReadError) as caught:
                    DemoHTTPSReader(key, secret)
                self.assertEqual(caught.exception.code, "invalid_credentials")
        for timeout in [0, -1, 10.1, float("inf"), float("nan"), True]:
            with self.subTest(timeout=timeout):
                with self.assertRaises(DemoHTTPSReadError) as caught:
                    DemoHTTPSReader("k", "s", timeout=timeout)
                self.assertEqual(caught.exception.code, "invalid_timeout")




if __name__ == "__main__":
    unittest.main()
