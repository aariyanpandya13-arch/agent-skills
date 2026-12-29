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


    def test_holdout_changes_do_not_change_training_or_validation_metrics(self):
        original = self.run_eval()
        changed = list(self.strategy)
        changed[8] = Observation(self.times[8], changed[8].equity * D("1.5"))
        altered = evaluate_equity_series(changed, self.benchmark, self.windows)
        self.assertEqual(original.windows[:2], altered.windows[:2])
        self.assertNotEqual(original.windows[2].gross_return,
                            altered.windows[2].gross_return)


    def test_missing_benchmark_or_timestamp_alignment_rejected(self):
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(self.strategy, None, self.windows)
        shifted = list(self.benchmark)
        shifted[4] = Observation(self.times[4] + timedelta(hours=1), shifted[4].equity)
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(self.strategy, shifted, self.windows)


    def test_non_utc_duplicate_and_unsorted_timestamps_rejected(self):
        non_utc = list(self.strategy)
        non_utc[0] = Observation(datetime(2026, 1, 1), non_utc[0].equity)
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(non_utc, self.benchmark, self.windows)
        offset = list(self.strategy)
        offset[0] = Observation(datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=1))),
                                offset[0].equity)
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(offset, self.benchmark, self.windows)
        duplicate = list(self.strategy)
        duplicate[1] = Observation(self.times[0], duplicate[1].equity)
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(duplicate, self.benchmark, self.windows)
        unsorted = list(self.strategy)
        unsorted[1], unsorted[2] = unsorted[2], unsorted[1]
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(unsorted, self.benchmark, self.windows)


    def test_missing_values_and_bad_decimals_rejected(self):
        missing = list(self.strategy)
        missing[2] = Observation(self.times[2], None)
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(missing, self.benchmark, self.windows)
        for invalid in (100.0, True, D("NaN"), D("Infinity"), D("0"), D("-1")):
            bad = list(self.strategy)
            bad[0] = Observation(self.times[0], invalid)
            with self.subTest(invalid=invalid), self.assertRaises(EvaluationError):
                evaluate_equity_series(bad, self.benchmark, self.windows)
        bad_benchmark = list(self.benchmark)
        bad_benchmark[3] = Observation(self.times[3], None)
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(self.strategy, bad_benchmark, self.windows)


    def test_stale_gap_is_rejected_when_caller_sets_limit(self):
        with self.assertRaisesRegex(EvaluationError, "stale/missing"):
            self.run_eval(max_gap=timedelta(hours=12))
        # Exact one-day gaps pass; a larger configured allowance is explicit.
        self.run_eval(max_gap=timedelta(days=2))


    def test_cost_validation_and_exhaustion(self):
        for bad_costs in ([D("1")], [D("-1")] * 8, [D("NaN")] * 8,
                          [1.0] * 8, [D("0")] * 7):
            with self.subTest(costs=bad_costs), self.assertRaises(EvaluationError):
                self.run_eval(costs_per_interval=bad_costs)
        costs = [D("0")] * 8
        costs[0] = D("1000")
        with self.assertRaisesRegex(EvaluationError, "exhaust net equity"):
            self.run_eval(costs_per_interval=costs)


    def test_overlapping_unordered_or_incomplete_windows_rejected(self):
        overlap = (self.windows[0],
                   Window("validation", self.times[2], self.times[5]),
                   self.windows[2])
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(self.strategy, self.benchmark, overlap)
        unordered = (self.windows[0], self.windows[2], self.windows[1])
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(self.strategy, self.benchmark, unordered)
        missing_observation = (Window("training", self.times[0], self.times[1]),
                              self.windows[1], self.windows[2])
        with self.assertRaises(EvaluationError):
            evaluate_equity_series(self.strategy, self.benchmark, missing_observation)


    def test_cherry_picking_is_explicitly_not_verifiable(self):
        report = self.run_eval()
        self.assertEqual(report.holdout_selection_audit,
                         "not_verifiable_from_supplied_series")
        self.assertTrue(any("cherry-picking" in note for note in report.limitations))
        # No omitted-candidate count or acceptance default is inferred.
        self.assertEqual(report.criteria_status, "not_evaluated")


