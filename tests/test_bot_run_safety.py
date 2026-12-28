import os
import stat
import tempfile
import unittest

from safety_state import SafetyState
from test_support import BASE_ENV, FakeSession, RunHarness


class ForbiddenBroker:
    def __getattr__(self, name):
        raise AssertionError(f"unexpected broker access: {name}")


class TestBlockedRun(RunHarness):
    def test_non_dry_run_is_blocked_and_persists_manual_halt(self):
        with tempfile.TemporaryDirectory() as state_dir:
            env = BASE_ENV | {"T212_DRY_RUN": "false", "T212_STATE_DIR": state_dir}
            result, stdout, stderr = self.run_quietly(ForbiddenBroker(), env)
            self.assertEqual(result, 2)
            self.assertIn("broker access and order execution are disabled", stderr)
            self.assertIn("no broker call or order submission was made", stderr)

            state = SafetyState(state_dir).load()
            self.assertTrue(state["halted"])
            self.assertEqual(state["intents"][0]["quantity"], "0")
            self.assertEqual(state["intents"][0]["status"], "blocked_before_submission")
            self.assertTrue(state["intents"][0]["created_at"].endswith("Z"))
            self.assertEqual(stat.S_IMODE(os.stat(SafetyState(state_dir).path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(state_dir).st_mode), 0o700)

            # Once latched, even dry-run exits before touching the broker adapter.
            followup = ForbiddenBroker()
            result, _, stderr = self.run_quietly(followup, BASE_ENV | {"T212_STATE_DIR": state_dir})
            self.assertEqual(result, 1)
            self.assertIn("manual halt is latched", stderr)

    def test_non_dry_run_never_calls_adapter_even_if_it_would_fail(self):
        env = BASE_ENV | {"T212_DRY_RUN": "false"}
        session = FakeSession(post_error=RuntimeError("must never be called"))
        result, _, stderr = self.run_quietly(session, env)
        self.assertEqual(result, 2)
        self.assertIn("SAFE STOP", stderr)
        self.assertEqual(session.get_calls, [])
        self.assertEqual(session.post_calls, [])

    def test_live_environment_is_rejected_before_adapter_access(self):
        session = FakeSession([], [])
        result, _, stderr = self.run_quietly(session, BASE_ENV | {"T212_ENV": "live"})
        self.assertEqual(result, 1)
        self.assertIn("demo-only", stderr)
        self.assertEqual(session.get_calls, [])
        self.assertEqual(session.post_calls, [])

    def test_duplicate_safety_state_json_stops_before_broker_access(self):
        with tempfile.TemporaryDirectory() as state_dir:
            state = SafetyState(state_dir)
            state._check_directory(create=True)
            state.path.write_text(
                '{"version":1,"halted":true,"halted":false,"reason":null,"intents":[]}',
                encoding="utf-8",
            )
            os.chmod(state.path, 0o600)
            result, _, stderr = self.run_quietly(
                ForbiddenBroker(), BASE_ENV | {"T212_STATE_DIR": state_dir}
            )
            self.assertEqual(result, 1)
            self.assertIn("duplicate JSON keys", stderr)

    def test_dry_run_does_not_consult_untrusted_or_malformed_adapter_responses(self):
        session = FakeSession()
        session.responses = [RuntimeError("unexpected response access")]
        result, stdout, _ = self.run_quietly(session)
        self.assertEqual(result, 0)
        self.assertIn("were not reconciled", stdout)
        self.assertEqual(session.get_calls, [])
        self.assertEqual(session.post_calls, [])


if __name__ == "__main__":
    unittest.main()
