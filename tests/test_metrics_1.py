from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal, Inexact, localcontext
import unittest

from evaluation.metrics import (
    EvaluationCriteria,
    EvaluationError,
    Observation,
    Window,
    evaluate_equity_series,
)

D = Decimal
UTC = timezone.utc


class EvaluationMetricsTests(unittest.TestCase):
    def setUp(self):
        self.times = tuple(datetime(2026, 1, 1, tzinfo=UTC) + timedelta(days=i)
                           for i in range(9))
        self.windows = (
            Window("training", self.times[0], self.times[2]),
            Window("validation", self.times[3], self.times[5]),
            Window("holdout", self.times[6], self.times[8]),
        )
        self.strategy = self.series([100, 110, 90, 90, 100, 95, 95, 105, 100])
        self.benchmark = self.series([100, 102, 104, 104, 105, 106, 106, 107, 108])


    def series(self, values):
        return tuple(Observation(t, D(str(v))) for t, v in zip(self.times, values))


    def run_eval(self, **kwargs):
        return evaluate_equity_series(self.strategy, self.benchmark, self.windows, **kwargs)


    def test_metrics_for_downturn_and_separate_windows(self):
        report = self.run_eval()
        train = report.windows[0]
        self.assertEqual(tuple(m.name for m in report.windows),
                         ("training", "validation", "holdout"))
        self.assertEqual(train.gross_return, D("-0.1"))
        self.assertEqual(train.net_return, D("-0.1"))
        self.assertAlmostEqual(float(train.gross_max_drawdown), 2 / 11, places=15)
        self.assertEqual(train.net_max_drawdown, train.gross_max_drawdown)
        self.assertEqual(train.benchmark_return, D("0.04"))
        self.assertEqual(train.net_excess_return, D("-0.14"))
        self.assertEqual(report.criteria_status, "not_evaluated")
        self.assertEqual(report.holdout_selection_audit,
                         "not_verifiable_from_supplied_series")
        self.assertFalse(hasattr(report, "trade_permission"))


    def test_explicit_costs_deducted_once_from_net_path(self):
        strategy = self.series([100, 110, 121, 90, 100, 95, 95, 105, 100])
        costs = [D("0")] * 8
        costs[0], costs[1] = D("1"), D("1")
        report = evaluate_equity_series(strategy, self.benchmark, self.windows,
                                        costs_per_interval=costs)
        train = report.windows[0]
        self.assertEqual(train.gross_return, D("0.21"))
        self.assertEqual(train.net_return, D("0.189"))
        self.assertEqual(train.explicit_cost_total, D("2"))


    def test_nonzero_cross_window_costs_are_rejected_even_at_holdout_boundary(self):
        for boundary_index in (2, 5):  # training→validation and validation→holdout
            costs = [D("0")] * 8
            costs[boundary_index] = D("10000")
            with self.subTest(boundary_index=boundary_index), self.assertRaisesRegex(
                    EvaluationError, "crossing a window boundary"):
                self.run_eval(costs_per_interval=costs)

        # Zero boundary costs are harmless; internal costs are attributed once
        # to the window containing both endpoints of that interval.
        costs = [D("0")] * 8
        costs[1] = D("1")
        report = self.run_eval(costs_per_interval=costs)
        self.assertEqual(report.windows[0].explicit_cost_total, D("1"))
        self.assertEqual(report.windows[1].explicit_cost_total, D("0"))
        self.assertEqual(report.windows[2].explicit_cost_total, D("0"))
        self.assertTrue(any("Strategy equity must be pre-cost" in note
                            for note in report.limitations))


    def test_cost_sequencing_and_gross_vs_net_drawdown(self):
        costs = [D("0")] * 8
        costs[1] = D("10")
        train = evaluate_equity_series(self.strategy, self.benchmark, self.windows,
                                       costs_per_interval=costs).windows[0]
        self.assertEqual(train.gross_return, D("-0.1"))
        self.assertEqual(train.net_return, D("-0.2"))
        self.assertAlmostEqual(float(train.gross_max_drawdown), 2 / 11, places=15)
        self.assertAlmostEqual(float(train.net_max_drawdown), 3 / 11, places=15)
        self.assertEqual(train.explicit_cost_total, D("10"))

        # A separate path distinguishes gross from net peak-to-trough risk.
        rising = self.series([100, 110, 110, 100, 100, 100, 100, 100, 100])
        costs = [D("0")] * 8
        costs[1] = D("10")
        train = evaluate_equity_series(rising, self.benchmark, self.windows,
                                       costs_per_interval=costs).windows[0]
        self.assertEqual(train.gross_max_drawdown, D("0"))
        self.assertAlmostEqual(float(train.net_max_drawdown), 1 / 11, places=15)
        self.assertEqual(train.net_return, D("0"))


    def test_decimal_arithmetic_ignores_mutated_global_context(self):
        expected = self.run_eval(periods_per_year=365)
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            actual = self.run_eval(periods_per_year=365)
        self.assertEqual(actual, expected)


    def test_malformed_timezone_and_unrepresentable_annualization_fail_closed(self):
        class BrokenTZ(tzinfo):
            def utcoffset(self, dt):
                raise RuntimeError("broken timezone")

            def dst(self, dt):
                return None

            def tzname(self, dt):
                return "UTC"

        malformed = list(self.strategy)
        malformed[0] = Observation(datetime(2026, 1, 1, tzinfo=BrokenTZ()), D("100"))
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(malformed, self.benchmark, self.windows)
        with self.assertRaises(EvaluationError):
            self.run_eval(periods_per_year=10 ** 1000)


    def test_annualization_requires_explicit_supported_basis(self):
        no_basis = self.run_eval()
        self.assertIsNone(no_basis.windows[0].annualized_gross_return)
        self.assertIsNone(no_basis.windows[0].annualized_net_return)
        with_basis = self.run_eval(periods_per_year=365)
        self.assertAlmostEqual(float(with_basis.windows[0].annualized_gross_return),
                               (0.9 ** (365 / 2)) - 1, places=10)
        self.assertAlmostEqual(float(with_basis.windows[0].annualized_net_return),
                               (0.9 ** (365 / 2)) - 1, places=10)
        irregular = list(self.strategy)
        irregular[1] = Observation(self.times[1] + timedelta(hours=1), irregular[1].equity)
        irregular_windows = (
            Window("training", self.times[0], self.times[2]),
            Window("validation", self.times[3], self.times[5]),
            Window("holdout", self.times[6], self.times[8]),
        )
        irregular_benchmark = list(self.benchmark)
        irregular_benchmark[1] = Observation(irregular[1].timestamp, irregular_benchmark[1].equity)
        report = evaluate_equity_series(irregular, irregular_benchmark, irregular_windows,
                                        periods_per_year=365)
        self.assertIsNone(report.windows[0].annualized_gross_return)
        self.assertIsNone(report.windows[0].annualized_net_return)


    def test_criteria_are_opt_in_and_not_trade_authorization(self):
        criteria = EvaluationCriteria(min_net_return=D("-0.5"),
                                      max_net_drawdown=D("0.5"),
                                      min_excess_return=D("-0.5"))
        report = self.run_eval(criteria=criteria)
        self.assertEqual(report.criteria_status, "criteria_met")
        self.assertFalse(hasattr(report, "trade_permission"))
        failed = self.run_eval(criteria=EvaluationCriteria(min_net_return=D("0.1")))
        self.assertEqual(failed.criteria_status, "criteria_not_met")


