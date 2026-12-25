import ast
import inspect
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reader import (  # noqa: E402
    ACTIVE_ORDERS, CURRENT_POSITIONS, HISTORICAL_ORDERS, IncompleteRead,
    SyntheticReader,
)
from reader import reader as implementation  # noqa: E402
from reader.reader import StubResponse as Response  # noqa: E402
from reader.reader import StubTransport, StubTransportFailure  # noqa: E402


def page(items, next_path=None):
    return Response(200, {"items": items, "nextPagePath": next_path})


class ReaderTests(unittest.TestCase):
    def test_only_allowed_get_route_ids_and_explicit_no_redirects(self):
        for route, path in ((CURRENT_POSITIONS, CURRENT_POSITIONS.value),
                            (ACTIVE_ORDERS, ACTIVE_ORDERS.value)):
            transport = StubTransport([Response(200, [{"opaque": True}])])
            result = SyntheticReader(transport).read(route)
            self.assertTrue(result.complete)
            self.assertEqual(transport.calls, [(route, path, False)])
            self.assertFalse(result.trade_permission)
        transport = StubTransport([])
        result = SyntheticReader(transport).read("/api/v0/equity/orders")
        self.assertEqual(result.failure, "route_not_allowed")
        self.assertEqual(transport.calls, [])

    def test_valid_cursor_chain_and_opaque_items(self):
        next_path = HISTORICAL_ORDERS.value + "?cursor=abc%2F123"
        transport = StubTransport([
            page([{"uninterpreted": 7}], next_path),
            page([{"opaque": "item"}], None),
        ])
        result = SyntheticReader(transport).read(HISTORICAL_ORDERS)
        self.assertTrue(result.complete)
        self.assertEqual(result.items, ({"uninterpreted": 7}, {"opaque": "item"}))
        self.assertEqual([call[1] for call in transport.calls],
                         [HISTORICAL_ORDERS.value,
                          HISTORICAL_ORDERS.value + "?cursor=abc%2F123"])
        self.assertTrue(all(call[2] is False for call in transport.calls))

    def test_malicious_next_paths_fail_closed_without_followup_call(self):
        bad_paths = [
            "https://evil.example/api/v0/equity/history/orders?cursor=x",
            "https://demo.trading212.com/api/v0/equity/history/orders?cursor=x",
            "//evil.example/api/v0/equity/history/orders?cursor=x",
            "https://user:pass@demo.trading212.com/api/v0/equity/history/orders?cursor=x",
            "/api/v0/equity/history/orders/../orders?cursor=x",
            "/api/v0/equity/history/orders%2F..?cursor=x",
            HISTORICAL_ORDERS.value + "?cursor=x#frag",
            HISTORICAL_ORDERS.value + "?cursor=x&cursor=y",
            HISTORICAL_ORDERS.value + "?cursor=x&ticker=AAPL",
            HISTORICAL_ORDERS.value + "?cursor=x&limit=51",
            HISTORICAL_ORDERS.value + "?limit=10",
            "\\\\evil.example\\api/v0/equity/history/orders?cursor=x",
            HISTORICAL_ORDERS.value + "?%63ursor=x",
            HISTORICAL_ORDERS.value + "?cursor=%ZZ",
        ]
        for path in bad_paths:
            with self.subTest(path=path):
                transport = StubTransport([page([{"n": 1}], path)])
                result = SyntheticReader(transport).read(HISTORICAL_ORDERS)
                self.assertFalse(result.complete)
                self.assertEqual(result.failure, "unsafe_next_page_path")
                self.assertEqual(len(transport.calls), 1)
                self.assertFalse(result.trade_permission)

    def test_documented_limit_cursor_path_is_supported_and_canonicalized(self):
        raw = HISTORICAL_ORDERS.value + "?cursor=abc%2F123&limit=2"
        canonical = HISTORICAL_ORDERS.value + "?limit=2&cursor=abc%2F123"
        transport = StubTransport([page([{"n": 1}], raw), page([{"n": 2}], None)])
        result = SyntheticReader(transport).read(HISTORICAL_ORDERS)
        self.assertTrue(result.complete)
        self.assertEqual([call[1] for call in transport.calls], [
            HISTORICAL_ORDERS.value, canonical,
        ])

    def test_stub_reply_queue_is_bounded_and_eager(self):
        with self.assertRaises(ValueError):
            StubTransport([None] * 21)
        with self.assertRaises(ValueError):
            StubTransport(iter([Response(200, [])]))
        class SideEffectResponse:
            called = False

            def json(self):
                self.called = True
                raise AssertionError("must not be invoked")

        response = SideEffectResponse()
        with self.assertRaises(ValueError):
            StubTransport([response])
        self.assertFalse(response.called)

    def test_only_builtin_stub_transport_is_accepted(self):
        class NetworkLookingAdapter:
            called = False

            def get_demo(self, route_id, path, *, follow_redirects):
                self.called = True
                raise AssertionError("must not be invoked")

        adapter = NetworkLookingAdapter()
        with self.assertRaises(TypeError):
            SyntheticReader(adapter)
        self.assertFalse(adapter.called)

    def test_path_parser_handles_surrogates_and_encoded_path_blowup(self):
        paths = [
            HISTORICAL_ORDERS.value + "?cursor=\ud800",
            HISTORICAL_ORDERS.value + "?cursor=" + "😀" * 1024,
        ]
        for path in paths:
            with self.subTest(length=len(path)):
                result = SyntheticReader(StubTransport([page([{"n": 1}], path)])).read(HISTORICAL_ORDERS)
                self.assertFalse(result.complete)
                self.assertEqual(result.failure, "unsafe_next_page_path")

    def test_unrecognized_item_and_envelope_schemas_are_not_success(self):
        for route, payload in (
            (CURRENT_POSITIONS, ["not-an-object"]),
            (ACTIVE_ORDERS, [None]),
        ):
            result = SyntheticReader(StubTransport([Response(200, payload)])).read(route)
            self.assertFalse(result.complete)
            self.assertEqual(result.failure, "response_schema")
        extra = Response(200, {"items": [{"n": 1}], "nextPagePath": None, "unexpected": True})
        result = SyntheticReader(StubTransport([extra])).read(HISTORICAL_ORDERS)
        self.assertFalse(result.complete)
        self.assertEqual(result.failure, "response_schema")
        malformed_item = page(["not-an-object"], None)
        result = SyntheticReader(StubTransport([malformed_item])).read(HISTORICAL_ORDERS)
        self.assertFalse(result.complete)
        self.assertEqual(result.failure, "response_schema")

    def test_repeated_cursor_is_loop_failure_with_partial_marked_incomplete(self):
        p = HISTORICAL_ORDERS.value + "?cursor=stale"
        transport = StubTransport([page([{"n": 1}], p), page([{"n": 2}], p)])
        result = SyntheticReader(transport).read(HISTORICAL_ORDERS)
        self.assertFalse(result.complete)
        self.assertEqual(result.failure, "pagination_loop")
        self.assertEqual(result.items, ({"n": 1}, {"n": 2}))
        self.assertFalse(result.trade_permission)
        with self.assertRaises(IncompleteRead):
            result.require_complete()

    def test_empty_nonterminal_and_truncated_envelope_fail(self):
        p = HISTORICAL_ORDERS.value + "?cursor=next"
        empty = SyntheticReader(StubTransport([page([], p)])).read(HISTORICAL_ORDERS)
        self.assertEqual(empty.failure, "empty_nonterminal_page")
        truncated = SyntheticReader(StubTransport([Response(200, {"items": [1]})])).read(HISTORICAL_ORDERS)
        self.assertEqual(truncated.failure, "response_schema")
        self.assertFalse(truncated.complete)

    def test_bad_schema_status_redirect_and_json_failures(self):
        samples = [Response(200, {"items": {}, "nextPagePath": None}),
                   Response(302, {"items": [], "nextPagePath": None}),
                   StubTransportFailure("secret-bearing transport error")]
        expected = ["response_schema", "http_status", "transport_or_json_error"]
        for sample, code in zip(samples, expected):
            result = SyntheticReader(StubTransport([sample])).read(HISTORICAL_ORDERS)
            self.assertEqual(result.failure, code)
            self.assertFalse(result.complete)

    def test_page_and_item_bounds_fail_closed(self):
        path = HISTORICAL_ORDERS.value + "?cursor=n"
        too_many = page([{"n": n} for n in range(501)], None)
        result = SyntheticReader(StubTransport([too_many])).read(HISTORICAL_ORDERS)
        self.assertEqual(result.failure, "item_limit")
        self.assertEqual(result.items, ())
        limited = SyntheticReader(StubTransport([page([{"n": 1}], path)]), max_pages=1).read(HISTORICAL_ORDERS)
        self.assertEqual(limited.failure, "page_limit")
        self.assertFalse(limited.complete)

    def test_source_has_no_network_or_client_imports(self):
        tree = ast.parse(inspect.getsource(implementation))
        modules = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.append(node.module or "")
        forbidden = {"requests", "httpx", "urllib.request", "http.client", "socket"}
        self.assertFalse(forbidden.intersection(modules))


if __name__ == "__main__":
    unittest.main()
