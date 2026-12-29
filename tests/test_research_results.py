from datetime import date, timedelta
import math
from research.prototype import Candidate, ResearchError, _simulate, default_candidates
from research_test_support import ResearchTestCase, synthetic_bars


class ResearchResultsTests(ResearchTestCase):
        def test_repeatable_research_and_default_grid_size(self):
            first = self.run_fixture()
            second = self.run_fixture()
            self.assertEqual(first.selected, second.selected)
            self.assertEqual(first.training_return, second.training_return)
            self.assertEqual(first.trial_budget_used, 2)
            self.assertEqual(second.trial_budget_used, 4)
            self.assertEqual(first.budget_gbp, 500.0)
            self.assertEqual(len(default_candidates()), 20)
            self.assertIn("idealized", " ".join(first.caveats))

        def test_position_cap_caveat_reflects_nondefault_setting(self):
            result = self.run_fixture(max_position_fraction=0.12)
            sizing_caveat = next(line for line in result.caveats
                                 if line.startswith("Long-only cash sizing;"))
            self.assertIn("12.0%", sizing_caveat)
            self.assertNotIn("20%", sizing_caveat)

        def test_training_selection_does_not_peek_at_holdout(self):
            original = self.run_fixture()
            split = int(len(self.benchmark) * 0.70)
            changed_assets = {name: [dict(bar) for bar in bars]
                              for name, bars in self.assets.items()}
            changed_benchmark = [dict(bar) for bar in self.benchmark]
            for bars in [*changed_assets.values(), changed_benchmark]:
                for bar in bars[split:]:
                    for field in ("open", "high", "low", "close"):
                        bar[field] *= 1.4
            altered = self.run_fixture(changed_assets, changed_benchmark)
            self.assertEqual(original.selected, altered.selected)
            self.assertEqual(original.training_return, altered.training_return)

        def test_holdout_benchmark_alignment_and_risk_limits(self):
            result = self.run_fixture()
            split = int(len(self.benchmark) * 0.70)
            expected_benchmark = (self.benchmark[-1]["close"] /
                                  self.benchmark[split]["open"] - 1)
            self.assertAlmostEqual(result.holdout_benchmark_return, expected_benchmark)
            self.assertAlmostEqual(result.holdout_excess_return,
                                   result.holdout_return - expected_benchmark)
            self.assertEqual(result.holdout_start, self.benchmark[split]["date"])
            self.assertGreaterEqual(result.max_exposure_fraction, 0.0)
            self.assertLessEqual(result.max_exposure_fraction, 1.0 + 1e-12)
            self.assertLessEqual(result.max_position_gbp, 500.0 + 1e-12)
            self.assertLessEqual(result.max_planned_risk_fraction, 0.005 + 1e-12)
            # Holdout starts afresh with the full £500, not training's ending equity.
            fresh_holdout = _simulate(
                self.assets, result.selected, split, len(self.benchmark) - 1,
                500.0, 0.005, 0.20)
            self.assertEqual(result.budget_gbp, 500.0)
            self.assertAlmostEqual(result.holdout_return, fresh_holdout["return"])
