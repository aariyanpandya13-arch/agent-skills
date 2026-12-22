import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from unittest.mock import Mock

import requests

import bot


BASE_ENV = {
    "T212_API_KEY": "test-key",
    "T212_API_SECRET": "test-secret",
}


def position(ticker="AAPL_US_EQ", quantity=0):
    return {"instrument": {"ticker": ticker}, "quantity": quantity}


def order(ticker="AAPL_US_EQ", status="NEW", side="BUY"):
    return {"ticker": ticker, "status": status, "side": side}


class Response:
    def __init__(self, payload, status_code=200, error=None):
        self.payload = payload
        self.status_code = status_code
        self.error = error

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class FakeSession:
    def __init__(self, positions=None, orders=None, post_response=None, post_error=None):
        self.responses = [Response(positions if positions is not None else []),
                          Response(orders if orders is not None else [])]
        self.post_response = post_response or Response({"id": 123})
        self.post_error = post_error
        self.get_calls = []
        self.post_calls = []

    def get(self, url, **kwargs):
        self.get_calls.append((url, kwargs))
        if not self.responses:
            raise AssertionError("unexpected GET")
        return self.responses.pop(0)

    def post(self, url, **kwargs):
        self.post_calls.append((url, kwargs))
        if self.post_error:
            raise self.post_error
        return self.post_response


class SettingsTests(unittest.TestCase):
    def test_default_environment_is_demo_and_dry_run(self):
        settings = bot.load_settings(BASE_ENV)
        self.assertEqual(settings.environment, "demo")
        self.assertTrue(settings.dry_run)
        self.assertEqual(settings.base_url, bot.DEMO_BASE_URL)

    def test_credentials_required(self):
        with self.assertRaisesRegex(ValueError, "required"):
            bot.load_settings({})

    def test_invalid_environment_and_dry_run_fail_closed(self):
        for overrides in ({"T212_ENV": "prod"}, {"T212_DRY_RUN": "sometimes"}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                bot.load_settings(BASE_ENV | overrides)

    def test_live_submission_requires_explicit_confirmation(self):
        with self.assertRaisesRegex(ValueError, "explicitly"):
            bot.load_settings(BASE_ENV | {"T212_ENV": "live", "T212_DRY_RUN": "false"})
        settings = bot.load_settings(BASE_ENV | {
            "T212_ENV": "live", "T212_DRY_RUN": "false",
            "T212_ENABLE_LIVE_TRADING": "I_UNDERSTAND_REAL_ORDERS",
        })
        self.assertTrue(settings.live_submission_enabled)
        self.assertEqual(settings.base_url, bot.LIVE_BASE_URL)


class ParsingTests(unittest.TestCase):
    def test_positions_use_nested_ticker_and_aggregate(self):
        self.assertEqual(bot.current_quantity([
            position(quantity="0.4"), position(quantity=0.2),
            position("OTHER", quantity=99),
        ], "AAPL_US_EQ"), Decimal("0.6"))

    def test_positions_fail_closed_for_invalid_schema_or_quantities(self):
        bad_payloads = [
            ["not an object"], [{}], [{"instrument": {"ticker": ""}, "quantity": 1}],
            [{"instrument": {"ticker": "OTHER"}}],
            [position(quantity=True)], [position(quantity="NaN")],
            [position(quantity=float("inf"))], [position(quantity=-1)],
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload), self.assertRaises(bot.UnsafeResponseError):
                bot.current_quantity(payload, "AAPL_US_EQ")

    def test_order_detection_covers_buy_and_sell_active_statuses(self):
        for side in ("BUY", "SELL"):
            self.assertTrue(bot.has_active_order([order(side=side)], "AAPL_US_EQ"))
        self.assertFalse(bot.has_active_order([order("OTHER")], "AAPL_US_EQ"))
        self.assertFalse(bot.has_active_order([order(status="FILLED")], "AAPL_US_EQ"))

    def test_order_schema_is_validated_across_entire_list(self):
        with self.assertRaises(bot.UnsafeResponseError):
            bot.has_active_order([order(), {"ticker": "AAPL_US_EQ", "status": "MYSTERY", "side": "BUY"}], "AAPL_US_EQ")
        with self.assertRaises(bot.UnsafeResponseError):
            bot.has_active_order([order(), {"ticker": "AAPL_US_EQ", "status": "NEW"}], "AAPL_US_EQ")


class RunTests(unittest.TestCase):
    def run_quietly(self, session, environ=None):
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            result = bot.run(environ or BASE_ENV, session=session)
        return result, output.getvalue(), errors.getvalue()

    def test_urls_auth_and_timeout_use_documented_demo_endpoints(self):
        session = FakeSession([], [])
        result, _, _ = self.run_quietly(session)
        self.assertEqual(result, 0)
        self.assertEqual([c[0] for c in session.get_calls], [
            f"{bot.DEMO_BASE_URL}/equity/positions",
            f"{bot.DEMO_BASE_URL}/equity/orders",
        ])
        for _, kwargs in session.get_calls:
            self.assertEqual(kwargs["timeout"], bot.REQUEST_TIMEOUT_SECONDS)
            self.assertIsInstance(kwargs["auth"], requests.auth.HTTPBasicAuth)
            self.assertEqual(kwargs["auth"].username, "test-key")
            self.assertEqual(kwargs["auth"].password, "test-secret")

    def test_demo_dry_run_reports_would_submit_without_post(self):
        session = FakeSession([], [])
        result, stdout, _ = self.run_quietly(session)
        self.assertEqual(result, 0)
        self.assertIn("DRY RUN (demo)", stdout)
        self.assertEqual(session.post_calls, [])

    def test_any_same_ticker_active_buy_or_sell_blocks_order(self):
        for side in ("BUY", "SELL"):
            session = FakeSession([], [order(side=side)])
            result, stdout, _ = self.run_quietly(session)
            with self.subTest(side=side):
                self.assertEqual(result, 0)
                self.assertIn("active order", stdout)
                self.assertEqual(session.post_calls, [])

    def test_holdings_at_or_above_target_do_not_fetch_orders_or_submit(self):
        session = FakeSession([position(quantity=1)], [])
        result, _, _ = self.run_quietly(session)
        self.assertEqual(result, 0)
        self.assertEqual(len(session.get_calls), 1)
        self.assertEqual(session.post_calls, [])

    def test_quantity_rounds_down_to_four_decimal_places(self):
        env = BASE_ENV | {"T212_DRY_RUN": "false"}
        session = FakeSession([position(quantity="0.123456")], [])
        result, _, _ = self.run_quietly(session, env)
        self.assertEqual(result, 0)
        self.assertEqual(session.post_calls[0][1]["json"], {
            "ticker": "AAPL_US_EQ", "quantity": 0.8765,
        })
        self.assertEqual(session.post_calls[0][0], f"{bot.DEMO_BASE_URL}/equity/orders/market")
        self.assertEqual(session.post_calls[0][1]["timeout"], bot.REQUEST_TIMEOUT_SECONDS)

    def test_live_mock_submission_only_with_all_explicit_flags(self):
        env = BASE_ENV | {
            "T212_ENV": "live", "T212_DRY_RUN": "false",
            "T212_ENABLE_LIVE_TRADING": "I_UNDERSTAND_REAL_ORDERS",
        }
        session = FakeSession([], [])
        result, _, _ = self.run_quietly(session, env)
        self.assertEqual(result, 0)
        self.assertEqual(len(session.post_calls), 1)
        self.assertEqual(session.post_calls[0][0], f"{bot.LIVE_BASE_URL}/equity/orders/market")

    def test_failed_position_or_orders_http_response_never_posts(self):
        for first, second in ((Response([], error=requests.HTTPError("403")), None),
                              (Response([]), Response([], error=requests.Timeout("timeout")))):
            session = FakeSession()
            session.responses = [first] if second is None else [first, second]
            result, _, stderr = self.run_quietly(session)
            self.assertEqual(result, 1)
            self.assertIn("SAFE STOP", stderr)
            self.assertEqual(session.post_calls, [])

    def test_malformed_api_payloads_never_post(self):
        for position_payload, order_payload in [
            ({"unexpected": "object"}, []), ([], {"unexpected": "object"}),
            ([position("AAPL_US_EQ", 0), {}], []),
            ([], [order(), {"ticker": "AAPL_US_EQ", "status": "WHAT", "side": "BUY"}]),
        ]:
            session = FakeSession()
            session.responses = [Response(position_payload), Response(order_payload)]
            result, _, _ = self.run_quietly(session)
            with self.subTest(position_payload=position_payload, order_payload=order_payload):
                self.assertEqual(result, 1)
                self.assertEqual(session.post_calls, [])

    def test_post_http_error_is_checked_and_reported(self):
        session = FakeSession([], [], Response({}, error=requests.HTTPError("403")))
        env = BASE_ENV | {"T212_DRY_RUN": "false"}
        result, _, stderr = self.run_quietly(session, env)
        self.assertEqual(result, 1)
        self.assertIn("SAFE STOP", stderr)
        self.assertEqual(len(session.post_calls), 1)

    def test_malformed_post_response_is_marked_uncertain_without_retry(self):
        env = BASE_ENV | {"T212_DRY_RUN": "false"}
        session = FakeSession([], [], post_response=Response(ValueError("invalid JSON")))
        result, _, stderr = self.run_quietly(session, env)
        self.assertEqual(result, 1)
        self.assertIn("outcome is uncertain", stderr)
        self.assertIn("Reconcile manually", stderr)
        self.assertEqual(len(session.post_calls), 1)

    def test_post_timeout_is_bounded_and_stops_safely(self):
        env = BASE_ENV | {"T212_DRY_RUN": "false"}
        session = FakeSession([], [], post_error=requests.Timeout("uncertain response"))
        result, _, stderr = self.run_quietly(session, env)
        self.assertEqual(result, 1)
        self.assertIn("SAFE STOP", stderr)
        self.assertEqual(len(session.post_calls), 1)
        self.assertEqual(session.post_calls[0][1]["timeout"], bot.REQUEST_TIMEOUT_SECONDS)

    def test_failed_get_request_and_invalid_json_stop_safely(self):
        failed = FakeSession()
        failed.responses = [Response([], error=requests.Timeout("timed out"))]
        self.assertEqual(self.run_quietly(failed)[0], 1)
        invalid = FakeSession()
        invalid.responses = [Response(ValueError("bad json"))]
        result, _, _ = self.run_quietly(invalid)
        self.assertEqual(result, 1)
        self.assertEqual(invalid.post_calls, [])


if __name__ == "__main__":
    unittest.main()
