import ast
import json
import os
from pathlib import Path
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

class TestDemoRun(RunHarness):
        def test_real_requests_session_cannot_submit_and_source_has_no_order_route(self):
            class MemoryAdapter(requests.adapters.BaseAdapter):
                def __init__(self):
                    self.methods = []

                def send(self, request, **kwargs):
                    self.methods.append(request.method)
                    if request.method != "GET":
                        raise AssertionError(f"blocked request method: {request.method}")
                    response = requests.Response()
                    response.status_code = 200
                    response.headers["Content-Type"] = "application/json"
                    response.url = request.url
                    response.request = request
                    payload = []
                    response._content = json.dumps(payload).encode("utf-8")
                    return response

                def close(self):
                    pass

            with tempfile.TemporaryDirectory() as state_dir:
                session = requests.Session()
                adapter = MemoryAdapter()
                session.mount(bot.DEMO_BASE_URL, adapter)
                original_send = requests.sessions.Session.send

                def deny_non_get(instance, request, **kwargs):
                    if request.method != "GET":
                        raise AssertionError(f"global network guard blocked {request.method}")
                    return original_send(instance, request, **kwargs)

                env = BASE_ENV | {"T212_DRY_RUN": "false", "T212_STATE_DIR": state_dir}
                with patch.object(requests.sessions.Session, "send", autospec=True,
                                  side_effect=deny_non_get), \
                     patch.object(requests.sessions.Session, "post", autospec=True,
                                  side_effect=AssertionError("Session.post forbidden")), \
                     patch("requests.post", side_effect=AssertionError("requests.post forbidden")):
                    result, _, _ = self.run_quietly(session, env)
                session.close()
                self.assertEqual(result, 2)
                self.assertEqual(adapter.methods, ["GET", "GET"])

            source = Path(bot.__file__).read_text(encoding="utf-8")
            self.assertNotIn("/equity/orders/market", source)
            self.assertNotIn("session.post", source)
            tree = ast.parse(source)
            post_calls = [node for node in ast.walk(tree)
                          if isinstance(node, ast.Call)
                          and isinstance(node.func, ast.Attribute)
                          and node.func.attr.lower() == "post"]
            self.assertEqual(post_calls, [])

        def test_api_credentials_are_hidden_from_repr_and_captured_streams(self):
            key, secret = "key-SENTINEL-private", "secret-SENTINEL-private"
            env = BASE_ENV | {"T212_API_KEY": key, "T212_API_SECRET": secret}
            settings = bot.load_settings(env)
            self.assertNotIn(key, repr(settings))
            self.assertNotIn(secret, repr(settings))
            result, stdout, stderr = self.run_quietly(FakeSession([], []), env)
            self.assertEqual(result, 0)
            self.assertNotIn(key, stdout + stderr)
            self.assertNotIn(secret, stdout + stderr)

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
