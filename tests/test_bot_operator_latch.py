"""The bot consumes the supplemental local stop latch only as a veto."""
import os
import tempfile
import unittest
from pathlib import Path

from operator_latch import OperatorLatch
from safety_state import SafetyState
from test_support import BASE_ENV, RunHarness


class ForbiddenBroker:
    def __getattr__(self, name):
        raise AssertionError(f"unexpected broker access: {name}")


class OperatorLatchBotTests(RunHarness):
    def test_latched_veto_stops_dry_run_before_any_broker_access(self):
        with tempfile.TemporaryDirectory() as state_dir:
            OperatorLatch(state_dir).latch("operator requested stop")
            result, stdout, stderr = self.run_quietly(
                ForbiddenBroker(), BASE_ENV | {"T212_STATE_DIR": state_dir}
            )
            self.assertEqual(result, 1)
            self.assertEqual(stdout, "")
            self.assertIn("operator stop veto is latched", stderr)
            self.assertIn("no broker call or order submission was made", stderr)

    def test_corrupt_latch_fails_closed_instead_of_falling_through(self):
        with tempfile.TemporaryDirectory() as state_dir:
            latch_path = Path(state_dir) / "operator-latch.json"
            latch_path.write_text("{corrupt", encoding="utf-8")
            os.chmod(latch_path, 0o600)
            result, stdout, stderr = self.run_quietly(
                ForbiddenBroker(), BASE_ENV | {"T212_STATE_DIR": state_dir}
            )
            self.assertEqual(result, 1)
            self.assertEqual(stdout, "")
            self.assertIn("operator stop veto", stderr)

    def test_unsafe_latch_lock_fails_closed(self):
        with tempfile.TemporaryDirectory() as state_dir:
            lock_path = Path(state_dir) / ".operator-latch.lock"
            lock_path.write_text("", encoding="utf-8")
            os.chmod(lock_path, 0o644)
            result, stdout, stderr = self.run_quietly(
                ForbiddenBroker(), BASE_ENV | {"T212_STATE_DIR": state_dir}
            )
            self.assertEqual(result, 1)
            self.assertEqual(stdout, "")
            self.assertIn("operator stop veto", stderr)
            self.assertIn("no broker call or order submission was made", stderr)

    def test_missing_veto_does_not_authorize_even_non_dry_mode(self):
        with tempfile.TemporaryDirectory() as state_dir:
            result, stdout, stderr = self.run_quietly(
                ForbiddenBroker(), BASE_ENV | {
                    "T212_STATE_DIR": state_dir,
                    "T212_DRY_RUN": "false",
                }
            )
            self.assertEqual(result, 2)
            self.assertIn("SAFE STOP", stderr)
            self.assertNotIn("operator stop veto", stderr)
            self.assertNotIn("would submit", stdout + stderr)
            self.assertEqual(OperatorLatch(state_dir).must_stop(), False)
            state = SafetyState(state_dir).load()
            self.assertTrue(state["halted"])
            self.assertEqual(state["intents"][0]["status"], "blocked_before_submission")
            self.assertEqual(state["intents"][0]["quantity"], "0")

    def test_missing_veto_keeps_ordinary_run_offline_only(self):
        with tempfile.TemporaryDirectory() as state_dir:
            result, stdout, stderr = self.run_quietly(
                ForbiddenBroker(), BASE_ENV | {"T212_STATE_DIR": state_dir}
            )
            self.assertEqual(result, 0)
            self.assertIn("SAFE OFFLINE STOP", stdout)
            self.assertIn("were not reconciled", stdout)
            self.assertEqual(stderr, "")
            self.assertFalse(OperatorLatch(state_dir).must_stop())


if __name__ == "__main__":
    unittest.main()
