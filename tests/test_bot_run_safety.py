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

class TestBlockedRun(RunHarness):
        def test_non_dry_run_is_blocked_without_post_and_persists_halt(self):
            with tempfile.TemporaryDirectory() as state_dir:
                env = BASE_ENV | {"T212_DRY_RUN": "false", "T212_STATE_DIR": state_dir}
                session = FakeSession([], [])
                result, _, stderr = self.run_quietly(session, env)
                self.assertEqual(result, 2)
                self.assertIn("no broker POST was sent", stderr)
                self.assertEqual(session.post_calls, [])
                state = SafetyState(state_dir).load()
                self.assertTrue(state["halted"])
                self.assertEqual(state["intents"][0]["quantity"], "1.0000")
                self.assertEqual(state["intents"][0]["status"], "blocked_before_submission")
                self.assertTrue(state["intents"][0]["created_at"].endswith("Z"))
                self.assertEqual(stat.S_IMODE(os.stat(SafetyState(state_dir).path).st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(os.stat(state_dir).st_mode), 0o700)

                # A later dry run also stops before any API call until manually reconciled.
                followup = FakeSession([], [])
                result, _, stderr = self.run_quietly(followup, BASE_ENV | {"T212_STATE_DIR": state_dir})
                self.assertEqual(result, 1)
                self.assertIn("manual halt is latched", stderr)
                self.assertEqual(followup.get_calls, [])
                self.assertEqual(followup.post_calls, [])

        def test_non_dry_run_quantity_is_rounded_and_live_is_rejected(self):
            with tempfile.TemporaryDirectory() as state_dir:
                env = BASE_ENV | {"T212_DRY_RUN": "false", "T212_STATE_DIR": state_dir}
                session = FakeSession([position(quantity="0.123456")], [])
                result, _, _ = self.run_quietly(session, env)
                self.assertEqual(result, 2)
                self.assertEqual(session.post_calls, [])
                self.assertEqual(SafetyState(state_dir).load()["intents"][0]["quantity"], "0.8765")
            live = FakeSession([], [])
            result, _, stderr = self.run_quietly(live, BASE_ENV | {"T212_ENV": "live"})
            self.assertEqual(result, 1)
            self.assertIn("demo-only", stderr)
            self.assertEqual(live.get_calls, [])
            self.assertEqual(live.post_calls, [])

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

        def test_order_submission_responses_are_never_touched(self):
            env = BASE_ENV | {"T212_DRY_RUN": "false"}
            session = FakeSession([], [], post_error=requests.Timeout("must not be called"))
            result, _, _ = self.run_quietly(session, env)
            self.assertEqual(result, 2)
            self.assertEqual(session.post_calls, [])

        def test_failed_get_request_and_invalid_json_stop_safely(self):
            failed = FakeSession()
            failed.responses = [Response([], error=requests.Timeout("timed out"))]
            self.assertEqual(self.run_quietly(failed)[0], 1)
            invalid = FakeSession()
            invalid.responses = [Response(ValueError("bad json"))]
            result, _, _ = self.run_quietly(invalid)
            self.assertEqual(result, 1)
            self.assertEqual(invalid.post_calls, [])
