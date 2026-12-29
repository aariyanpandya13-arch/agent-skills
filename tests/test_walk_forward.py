import copy
import unittest
from unittest.mock import patch

from research.models import Candidate, ResearchError
from research.walk_forward import WalkForwardFold, run_walk_forward
from research_test_support import synthetic_bars


class WalkForwardTests(unittest.TestCase):
    def setUp(self):
        self.assets, self.benchmark = synthetic_bars(100)
        self.grid = (Candidate(5, 0.05), Candidate(8, 0.08))
        self.folds = (WalkForwardFold(50, 50, 65), WalkForwardFold(65, 65, 80))

    def run_it(self, assets=None, benchmark=None, folds=None, candidates=None, **kwargs):
        return run_walk_forward(
            self.assets if assets is None else assets,
            self.benchmark if benchmark is None else benchmark,
            folds=self.folds if folds is None else folds,
            candidates=self.grid if candidates is None else candidates,
            **kwargs,
        )

    def test_results_include_every_training_score_and_chronological_ranges(self):
        result = self.run_it()
        self.assertEqual(result.trials_run, 4)
        self.assertEqual([fold.fold_number for fold in result.folds], [1, 2])
        for fold in result.folds:
            self.assertEqual(len(fold.candidate_scores), len(self.grid))
            self.assertEqual(sum(score.selected for score in fold.candidate_scores), 1)
            self.assertLess(fold.training_end, fold.test_start)
        self.assertEqual(result.folds[0].test_end, result.folds[1].training_end)

    def test_future_perturbations_cannot_change_earlier_fold_selection(self):
        baseline = self.run_it()
        changed_assets = copy.deepcopy(self.assets)
        # Keep all OHLC bars valid, but radically change data strictly after
        # the first fold's test period; fold one's training/selection is prior.
        for bars in changed_assets.values():
            for bar in bars[65:]:
                bar.update(open=bar["open"] * 1.7, high=bar["high"] * 1.7,
                           low=bar["low"] * 1.7, close=bar["close"] * 1.7)
        changed = self.run_it(assets=changed_assets)
        self.assertEqual(baseline.folds[0].selected, changed.folds[0].selected)
        self.assertEqual(baseline.folds[0].candidate_scores,
                         changed.folds[0].candidate_scores)
        self.assertEqual(baseline.folds[0].test_return,
                         changed.folds[0].test_return)

    def test_test_period_data_cannot_change_that_folds_selection(self):
        baseline = self.run_it()
        changed_assets = copy.deepcopy(self.assets)
        for bars in changed_assets.values():
            for bar in bars[50:65]:
                bar.update(open=bar["open"] * 1.2, high=bar["high"] * 1.2,
                           low=bar["low"] * 1.2, close=bar["close"] * 1.2)
        changed = self.run_it(assets=changed_assets)
        self.assertEqual(baseline.folds[0].selected, changed.folds[0].selected)
        self.assertEqual(baseline.folds[0].candidate_scores,
                         changed.folds[0].candidate_scores)

    def test_ties_choose_deterministic_smallest_parameters(self):
        flat = copy.deepcopy(self.assets)
        # Constant prices produce no positive leader and equal zero scores.
        for bars in flat.values():
            for bar in bars:
                bar.update(open=100.0, high=101.0, low=99.0, close=100.0)
        result = self.run_it(assets=flat)
        self.assertEqual(result.folds[0].selected, Candidate(5, 0.05))

    def test_rejects_duplicate_candidates(self):
        with self.assertRaises(ResearchError):
            self.run_it(candidates=(Candidate(5, 0.05), Candidate(5, 0.05)))

    def test_rejects_nonchronological_overlapping_or_malformed_folds(self):
        invalid = (
            (WalkForwardFold(50, 50, 65), WalkForwardFold(65, 60, 80)),
            (WalkForwardFold(50, 50, 65), WalkForwardFold(50, 65, 80)),
            (WalkForwardFold(50, 50, 101),),
            (WalkForwardFold(50, 50, 51),),
            (WalkForwardFold(50.0, 50, 65),),
        )
        for folds in invalid:
            with self.subTest(folds=folds), self.assertRaises(ResearchError):
                self.run_it(folds=folds)

    def test_rejects_trial_budget_exceeded_across_all_folds(self):
        with self.assertRaises(ResearchError):
            self.run_it(trial_cap=3)

    def test_rejects_nonfinite_simulation_results(self):
        with patch("research.walk_forward._simulate", return_value={
                "return": float("nan"), "final_equity": 1000.0}):
            with self.assertRaises(ResearchError):
                self.run_it()

    def test_rejects_incomplete_or_malformed_ohlc(self):
        broken = copy.deepcopy(self.assets)
        del broken["ALPHA"][70]["close"]
        with self.assertRaises(ResearchError):
            self.run_it(assets=broken)

    def test_rejects_insufficient_lookback(self):
        with self.assertRaises(ResearchError):
            self.run_it(folds=(WalkForwardFold(10, 10, 20),))


if __name__ == "__main__":
    unittest.main()
