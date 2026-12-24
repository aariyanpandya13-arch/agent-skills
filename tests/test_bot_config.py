import ast
import json
import os
import stat
import tempfile
import unittest
from decimal import Decimal
from unittest.mock import patch

import requests
import bot
from safety_state import SafetyState, StateError
from test_support import BASE_ENV, FakeSession, Response, RunHarness, order, position, start_network_guards, stop_network_guards

def setUpModule():
    start_network_guards()

def tearDownModule():
    stop_network_guards()

class SettingsTests(unittest.TestCase):
        def test_default_environment_is_demo_and_dry_run(self):
            settings = bot.load_settings(BASE_ENV)
            self.assertEqual(settings.environment, "demo")
            self.assertTrue(settings.dry_run)

        def test_no_credentials_are_required_or_read(self):
            class CredentialReadTrap(dict):
                def get(self, key, *args, **kwargs):
                    if key in {"T212_API_KEY", "T212_API_SECRET"}:
                        raise AssertionError(f"credential access attempted: {key}")
                    return super().get(key, *args, **kwargs)

                def __getitem__(self, key):
                    if key in {"T212_API_KEY", "T212_API_SECRET"}:
                        raise AssertionError(f"credential access attempted: {key}")
                    return super().__getitem__(key)

            settings = bot.load_settings(CredentialReadTrap({"T212_ENV": "demo"}))
            self.assertEqual(settings.environment, "demo")
            self.assertTrue(settings.dry_run)

        def test_invalid_environment_and_dry_run_fail_closed(self):
            for overrides in ({"T212_ENV": "prod"}, {"T212_DRY_RUN": "sometimes"}):
                with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                    bot.load_settings(BASE_ENV | overrides)

        def test_live_environment_is_rejected_even_with_old_opt_in_flags(self):
            env = BASE_ENV | {
                "T212_ENV": "live", "T212_DRY_RUN": "false",
                "T212_ENABLE_LIVE_TRADING": "I_UNDERSTAND_REAL_ORDERS",
            }
            with self.assertRaisesRegex(ValueError, "demo-only"):
                bot.load_settings(env)

class ParsingTests(unittest.TestCase):
        def test_positions_use_nested_ticker_and_aggregate(self):
            positions = [position(quantity="0.4"), position(quantity=0.2),
                         position("OTHER", quantity=99)]
            self.assertEqual(bot.current_quantity(positions, "AAPL_US_EQ"), Decimal("0.6"))
            self.assertTrue(bot.has_any_holding(positions))
            self.assertFalse(bot.has_any_holding([position(quantity=0.0), position("OTHER", 0)]))
            duplicate_rows = [position(quantity="0.1"), position(quantity="0.1"),
                              position("OTHER", quantity="0.01")]
            self.assertEqual(bot.current_quantity(duplicate_rows, "AAPL_US_EQ"), Decimal("0.2"))
            self.assertTrue(bot.has_any_holding(duplicate_rows))

        def test_positions_fail_closed_for_invalid_schema_or_quantities(self):
            bad_payloads = [
                ["not an object"], [{}], [{"instrument": {"ticker": ""}, "quantity": 1}],
                [{"instrument": {"ticker": "OTHER"}}],
                [position(quantity=True)], [position(quantity="NaN")],
                [position(quantity=float("nan"))], [position(quantity=float("inf"))],
                [position(quantity=-1)], [position(quantity=-0.01)],
                [position(quantity="not-a-number")], [position(quantity=[])],
            ]
            for payload in bad_payloads:
                with self.subTest(payload=payload), self.assertRaises(bot.UnsafeResponseError):
                    bot.current_quantity(payload, "AAPL_US_EQ")

        def test_order_detection_is_account_wide_and_covers_pending(self):
            for side in ("BUY", "SELL"):
                self.assertTrue(bot.has_active_order([order("OTHER", side=side)]))
            self.assertTrue(bot.has_active_order([order("OTHER", status="PENDING")]))
            self.assertFalse(bot.has_active_order([order(status="FILLED")]))

        def test_order_schema_is_validated_across_entire_list(self):
            with self.assertRaises(bot.UnsafeResponseError):
                bot.has_active_order([order(), {"ticker": "AAPL_US_EQ", "status": "MYSTERY", "side": "BUY"}])
            malformed = [
                {}, {"ticker": "", "status": "NEW", "side": "BUY"},
                {"ticker": "OTHER", "status": "UNKNOWN", "side": "BUY"},
                {"ticker": "OTHER", "status": "NEW", "side": []},
                {"instrument": {"ticker": "OTHER"}, "status": "NEW", "side": "BUY"},
            ]
            for bad in malformed:
                with self.subTest(order=bad), self.assertRaises(bot.UnsafeResponseError):
                    bot.has_active_order([order(), bad])
            self.assertTrue(bot.has_active_order([order("OTHER"), order("OTHER")]))
