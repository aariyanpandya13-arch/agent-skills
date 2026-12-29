import ast
import json
import os
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest.mock import patch

import requests
import bot
from safety_state import MAX_STATE_BYTES, SafetyState, StateError
from test_support import BASE_ENV, FakeSession, Response, RunHarness, order, position, start_network_guards, stop_network_guards

def setUpModule():
    start_network_guards()

def tearDownModule():
    stop_network_guards()

class SafetyStateTests(unittest.TestCase):
        def test_missing_state_directory_remains_distinct_from_invalid_symlink(self):
            with tempfile.TemporaryDirectory() as root:
                missing = os.path.join(root, "not-created")
                self.assertEqual(SafetyState(missing).load(), {
                    "version": 1, "halted": False, "reason": None, "intents": []
                })

        def test_dangling_state_directory_symlink_fails_closed(self):
            with tempfile.TemporaryDirectory() as root:
                directory = os.path.join(root, "dangling")
                os.symlink(os.path.join(root, "missing-target"), directory)
                with self.assertRaisesRegex(StateError, "real directory"):
                    SafetyState(directory).load()

        def test_unsafe_intent_lock_fails_closed(self):
            with tempfile.TemporaryDirectory() as state_dir:
                state = SafetyState(state_dir)
                state._check_directory(create=True)
                lock_path = state.directory / ".state.lock"
                lock_path.write_text("", encoding="utf-8")
                os.chmod(lock_path, 0o644)
                with self.assertRaisesRegex(StateError, "lock owner or permissions"):
                    state.record_intent("AAPL_US_EQ", "1", "unknown", "reconcile")

        def test_concurrent_intent_writers_preserve_every_ledger_entry(self):
            with tempfile.TemporaryDirectory() as state_dir:
                def write(index):
                    SafetyState(state_dir).record_intent(
                        "AAPL_US_EQ", str(index + 1), "unknown", "manual reconcile"
                    )

                with ThreadPoolExecutor(max_workers=12) as pool:
                    list(pool.map(write, range(48)))
                stored = SafetyState(state_dir).load()
                self.assertTrue(stored["halted"])
                self.assertEqual(len(stored["intents"]), 48)
                self.assertEqual(len({item["id"] for item in stored["intents"]}), 48)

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

        def test_state_version_requires_an_exact_integer(self):
            for version in (True, 1.0, "1", None):
                with self.subTest(version=version), tempfile.TemporaryDirectory() as state_dir:
                    state = SafetyState(state_dir)
                    state._write({"version": version, "halted": False,
                                  "reason": None, "intents": []})
                    with self.assertRaisesRegex(StateError, "schema is invalid"):
                        state.load()

        def test_duplicate_json_keys_at_any_depth_fail_closed(self):
            ambiguous_states = (
                # Last-key-wins parsing would erase the existing stop marker.
                '{"version":1,"halted":true,"halted":false,"reason":null,"intents":[]}',
                # Duplicate nested ledger fields are ambiguous too.
                '{"version":1,"halted":true,"reason":"reconcile","intents":[{"id":"x",'
                '"created_at":"2026-01-01T00:00:00Z","ticker":"AAPL_US_EQ","quantity":"1",'
                '"status":"unknown","status":"blocked_before_submission"}]}',
            )
            for raw in ambiguous_states:
                with self.subTest(raw=raw), tempfile.TemporaryDirectory() as state_dir:
                    state = SafetyState(state_dir)
                    state.path.write_text(raw, encoding="utf-8")
                    os.chmod(state.path, 0o600)
                    with self.assertRaisesRegex(StateError, "duplicate JSON keys"):
                        state.load()

        def test_oversized_state_fails_closed(self):
            with tempfile.TemporaryDirectory() as state_dir:
                state = SafetyState(state_dir)
                state._write({"version": 1, "halted": False,
                              "reason": "x" * (MAX_STATE_BYTES + 1), "intents": []})
                with self.assertRaisesRegex(StateError, "size limit"):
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
