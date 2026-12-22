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

class SafetyStateTests(unittest.TestCase):
        def test_submitted_and_unknown_intents_latch_manual_halt(self):
            for outcome in ("submitted", "unknown"):
                with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as state_dir:
                    state = SafetyState(state_dir)
                    state.record_intent("AAPL_US_EQ", "1", outcome, "manual reconcile")
                    stored = state.load()
                    self.assertTrue(stored["halted"])
                    self.assertEqual(stored["reason"], "manual reconcile")
                    self.assertEqual(stored["intents"][0]["status"], outcome)

        def test_corrupt_or_insecure_state_fails_closed(self):
            with tempfile.TemporaryDirectory() as state_dir:
                state = SafetyState(state_dir)
                state.path.write_text("{broken", encoding="utf-8")
                os.chmod(state.path, 0o600)
                with self.assertRaises(StateError):
                    state.load()
            with tempfile.TemporaryDirectory() as state_dir:
                state = SafetyState(state_dir)
                state.path.write_text(json.dumps({"version": 1, "halted": False, "reason": None, "intents": []}), encoding="utf-8")
                os.chmod(state.path, 0o644)
                with self.assertRaisesRegex(StateError, "permissions"):
                    state.load()

        def test_intent_ledger_cannot_be_cleared_by_editing_halted_flag(self):
            with tempfile.TemporaryDirectory() as state_dir:
                state = SafetyState(state_dir)
                state._write({"version": 1, "halted": False, "reason": None, "intents": [
                    {"id": "x", "created_at": "2026-01-01T00:00:00Z", "ticker": "AAPL_US_EQ",
                     "quantity": "1", "status": "unknown"},
                ]})
                with self.assertRaisesRegex(StateError, "without a halt"):
                    state.load()
