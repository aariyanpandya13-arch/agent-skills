import unittest

from test_support import BASE_ENV, RunHarness, start_network_guards, stop_network_guards


def setUpModule():
    start_network_guards()


def tearDownModule():
    stop_network_guards()


class ForbiddenBroker:
    def __getattr__(self, name):
        raise AssertionError(f"unexpected broker access: {name}")


class TestDemoRun(RunHarness):
    def test_all_run_modes_make_no_broker_calls(self):
        cases = [("dry", BASE_ENV | {"T212_DRY_RUN": "true"}, 0),
                 ("blocked", BASE_ENV | {"T212_DRY_RUN": "false"}, 2)]
        for label, env, expected in cases:
            with self.subTest(mode=label):
                result, stdout, stderr = self.run_quietly(ForbiddenBroker(), env)
                self.assertEqual(result, expected)
                self.assertNotIn("would submit", stdout + stderr)
                self.assertNotIn("order ready", (stdout + stderr).lower())

    def test_stdout_never_claims_account_wide_reconciliation_or_clean_state(self):
        result, stdout, _ = self.run_quietly(ForbiddenBroker())
        self.assertEqual(result, 0)
        self.assertIn("SAFE OFFLINE STOP", stdout)
        self.assertIn("no broker calls were made", stdout)
        self.assertIn("were not reconciled", stdout)
        self.assertIn("No order was prepared or submitted", stdout)
        for unsupported_claim in ("holdings were verified", "orders were verified",
                                  "account-wide reconciliation complete", "no holdings found",
                                  "no open orders found", "would submit"):
            self.assertNotIn(unsupported_claim, stdout.lower())

    def test_live_and_malformed_configuration_stop_without_broker_access(self):
        for env in (BASE_ENV | {"T212_ENV": "live"},
                    BASE_ENV | {"T212_DRY_RUN": "sometimes"}):
            with self.subTest(env=env):
                result, _, stderr = self.run_quietly(ForbiddenBroker(), env)
                self.assertEqual(result, 1)
                self.assertIn("SAFE STOP", stderr)

    def test_run_never_reads_credentials_even_when_access_raises(self):
        class CredentialReadTrap(dict):
            def get(self, key, *args, **kwargs):
                if key in {"T212_API_KEY", "T212_API_SECRET"}:
                    raise AssertionError(f"credential access attempted: {key}")
                return super().get(key, *args, **kwargs)

            def __getitem__(self, key):
                if key in {"T212_API_KEY", "T212_API_SECRET"}:
                    raise AssertionError(f"credential access attempted: {key}")
                return super().__getitem__(key)

        env = CredentialReadTrap({"T212_ENV": "demo", "T212_DRY_RUN": "true"})
        result, stdout, stderr = self.run_quietly(ForbiddenBroker(), env)
        self.assertEqual(result, 0)
        self.assertIn("SAFE OFFLINE STOP", stdout)
        self.assertEqual(stderr, "")
