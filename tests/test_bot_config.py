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
            self.assertEqual(settings.base_url, bot.DEMO_BASE_URL)

        def test_credentials_required(self):
            with self.assertRaisesRegex(ValueError, "required"):
                bot.load_settings({})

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
