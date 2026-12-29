"""Tests for the synthetic-only research/safety adapter; no external services."""
from datetime import date, timedelta
import tempfile
import unittest

from integration.offline_research_safety import run_synthetic_research_review
from operator_latch import OperatorLatch
from research.corporate_actions import CashDividend
from research.costed_holdout import TradingCosts


class OfflineResearchSafetyTests(unittest.TestCase):
    @staticmethod
    def bars():
        start = date(2024, 1, 1)
        return {"SYN": [
            {"date": (start + timedelta(days=i)).isoformat(),
             "open": price, "high": price + 0.1, "low": price - 0.1, "close": price}
            for i, price in enumerate((10.0, 10.2, 10.1, 10.4, 10.3))
        ]}

    def run_report(self, latch):
        bars = self.bars()
        return run_synthetic_research_review(
            scenario_id="fixture-001",
            data_provenance={"source": "unit-test fixture", "dataset_ref": "synthetic-bars-v1", "synthetic_only": True},
            bars=bars,
            signals={"2024-01-01": "SYN", "2024-01-03": None},
            actions=(CashDividend("SYN", "2024-01-04", "2024-02-01", 0.1),),
            costs=TradingCosts(spread_bps=8, slippage_bps=5, commission_bps=2),
            assessment_at="2024-02-02T12:00:00Z",
            operator_latch=latch,
        )

    def test_integrates_costed_replay_and_missing_preflight_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = self.run_report(OperatorLatch(tmp))
        self.assertEqual(report["simulation_status"], "completed_research_only")
        self.assertEqual(report["simulation"]["history"]["sessions"], 5)
        self.assertEqual(report["simulation"]["corporate_actions_count"], 1)
        self.assertTrue(report["simulation"]["simulated_trades"])
        self.assertEqual(report["safety"]["risk_status"]["status"], "missing_unverified")
        self.assertEqual(report["safety"]["risk_status"]["gate_status"], "missing")
        self.assertTrue(report["safety"]["risk_status"]["blocks_action"])
        self.assertFalse(report["safety"]["risk_status"]["verified"])
        self.assertFalse(report["safety"]["actionable"])
        self.assertFalse(report["safety"]["orders_allowed"])
        self.assertFalse(report["safety"]["preflight"]["trading_enabled"])
        self.assertTrue(all(gate["status"] == "missing" for gate in report["safety"]["preflight"]["gates"]))
        self.assertFalse(report["data_provenance"]["independently_verified"])

    def test_latched_stop_blocks_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            latch = OperatorLatch(tmp)
            latch.latch("test stop")
            report = self.run_report(latch)
        self.assertEqual(report["simulation_status"], "blocked_by_operator_stop")
        self.assertIsNone(report["simulation"])
        self.assertTrue(report["safety"]["operator_stop"]["stop_required"])

    def test_absent_latch_fails_closed_for_simulation(self):
        report = self.run_report(None)
        self.assertEqual(report["simulation_status"], "blocked_by_operator_stop")
        self.assertEqual(report["safety"]["operator_stop"]["state"], "not_supplied")

    def test_injected_latch_object_is_rejected_without_calling_it(self):
        class InjectedLatch:
            called = False

            def must_stop(self):
                self.called = True
                return False

        injected = InjectedLatch()
        report = self.run_report(injected)
        self.assertFalse(injected.called)
        self.assertEqual(report["simulation_status"], "blocked_by_operator_stop")
        self.assertEqual(report["safety"]["operator_stop"]["state"],
                         "unreadable_stop_required")

    def test_non_synthetic_provenance_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                run_synthetic_research_review(
                    scenario_id="fixture-001",
                    data_provenance={"source": "unknown", "dataset_ref": "x", "synthetic_only": False},
                    bars=self.bars(), signals={}, costs=TradingCosts(),
                    assessment_at="2024-02-02T12:00:00Z", operator_latch=OperatorLatch(tmp),
                )

    def test_invalid_preflight_time_is_malformed_and_still_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = run_synthetic_research_review(
                scenario_id="fixture-001",
                data_provenance={"source": "unit-test", "dataset_ref": "x", "synthetic_only": True},
                bars=self.bars(), signals={}, costs=TradingCosts(),
                assessment_at="not-a-date", operator_latch=OperatorLatch(tmp),
            )
        self.assertEqual(report["safety"]["risk_status"]["status"], "unverified_blocked")
        self.assertEqual(report["safety"]["risk_status"]["gate_status"], "malformed")
        self.assertFalse(report["safety"]["actionable"])


if __name__ == "__main__":
    unittest.main()
